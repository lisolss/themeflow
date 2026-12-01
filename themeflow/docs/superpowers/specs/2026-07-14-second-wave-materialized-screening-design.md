# ThemeFlow 二波筛选物化与五分钟刷新设计

日期：2026-07-14
状态：已实施并在 2026-07-15 真实运行；当前 source of truth 为 `themeflow/second_wave/materialized.py`、`data/runtime/second_wave/latest.json` 和调度任务 `second_wave_refresh`。

实现结果：GUI `source=second_wave` 只读取快照；后台任务支持 lock、input fingerprint、SQLite normalized cache、source 二次校验、原子发布和 noop。页面已展示数据时间/生成时间/下一轮以及 fresh/delayed/stale。


## 1. 目标

将 GUI 中“正式信号/二波筛选”切换从请求内全量计算改为读取后台物化快照，同时保证 GUI 关闭时仍由系统任务在工作日 08:30–16:00 每 5 分钟更新。

验收目标：

- `/api/signals?source=second_wave` 本地 P95 响应小于 300ms，不调用行情 CSV 读取和二波特征全量标准化。
- 后台每 5 分钟检查一次输入版本；输入未变化时快速退出，输入变化时生成新快照。
- 后台失败时继续提供最后一次成功快照，并明确展示 stale/failed 状态。
- 快照只在输入、参数和上下文版本一致时原子发布，避免混用不同 source revision。
- 调度窗口为工作日 08:30–16:00；非交易日由交易日历跳过。

## 2. 实施前问题（已解决）

实施前 `GuiSignalService._rows("second_wave")` 在每次页面请求中重新执行：

1. 读取当前正式信号；
2. 加载约 20MB 状态和约 46MB effectiveness history；
3. 对全部正式信号调用 `normalize_second_wave_signal`；
4. 读取数千个股票日线 CSV 并计算市场反应；
5. 执行参数筛选。

实测正式信号请求约 0.34–0.63 秒，二波请求约 12.37–13.71 秒。真正的参数筛选接近 0 秒，主要时间花在重复构建上下文和行情特征。

## 3. 总体架构

采用“版本感知的增量物化快照”：

- 新增独立的二波物化服务和 CLI 命令；
- 后台任务每 5 分钟调用一次；
- 以输入指纹判断是否需要重算；
- 以 SQLite 保存信号标准化结果，复用未变化信号；
- 生成轻量、原子发布的 `latest.json`；
- GUI 只读取 `latest.json`，再做优先级过滤和分页；
- 前端立即切换来源，并展示更新时间、下一次刷新和 stale 状态。

## 4. 文件与数据布局

运行时目录：

```text
data/runtime/second_wave/
  cache.sqlite3
  latest.json
  refresh_status.json
  refresh.lock
```

`latest.json` 是最后一次成功快照；`refresh_status.json` 记录最近任务状态，失败不会覆盖 `latest.json`。

## 5. 输入指纹

输入指纹包含：

- 当前正式信号 source identity：path/date/slot/revision/mtime/size；
- 活跃二波参数 hash；
- `themes_current.json` 的 mtime_ns 与 size；
- effectiveness history 的 mtime_ns 与 size；
- 配置中影响二波标准化和筛选的参数；
- 相关行情 CSV 的 mtime_ns 与 size，通过信号股票池代码集合计算聚合 revision。

任务开始和发布前各计算一次 source identity。若正式信号源在任务中途变化，本轮不发布结果，状态记为 `source_changed`，下一轮重试。

## 6. 增量缓存

SQLite 表 `normalized_signal_cache`：

- `signal_id`：主键组成部分；
- `signal_fingerprint`：信号结构、证据、股票池和触发时间的稳定 hash；
- `context_revision`：状态、effectiveness、行情相关版本 hash；
- `normalized_json`：标准化后二波行；
- `updated_at`。

复用条件：`signal_fingerprint` 和 `context_revision` 都相同。参数 hash 不进入标准化缓存，因此参数改变时只重新执行 `select_second_wave_rows`。

首个版本允许按“全局 context revision”失效缓存，保证正确性；后续可再细化到股票代码级 revision。即便全局失效，计算发生在后台，不阻塞 GUI。

## 7. 物化流程

1. 获取非阻塞锁；已有任务运行则返回 `already_running`。
2. 校验当前时间和交易日；手动调用可通过参数绕过时间窗口。
3. 加载配置、正式信号源和 active second-wave 参数。
4. 生成输入与上下文 revision。
5. 若输入指纹与成功快照相同，写 `noop` 状态并退出。
6. 对每条正式信号计算 signal fingerprint。
7. 从 SQLite 复用有效 normalized row；仅对 miss 调用 `normalize_second_wave_signal`，必要时调用 live candidate fallback。
8. 对全部 normalized rows 调用 `select_second_wave_rows`。
9. 构建仅包含页面需要字段的 selected rows、计数和筛选元数据。
10. 再次校验正式信号 source identity。
11. 先写临时 JSON，fsync/replace 原子发布 `latest.json`。
12. 更新 `refresh_status.json`，清理不再存在的缓存信号。

## 8. 快照结构

`latest.json` 至少包含：

- `schema_version`；
- `status=ready`；
- `generated_at`、`source_as_of`、`next_refresh_at`；
- `input_fingerprint`；
- `source_revision`；
- `params_hash`、`profile_name`；
- `input_count`、`selected_count`；
- `rejected_by`、`rejected_by_primary`；
- `rows`，使用 GUI 所需的 signal summary；
- `cache_stats`，包括 hit/miss/evicted；
- `duration_ms`。

## 9. API 行为

`GuiSignalService._rows("second_wave")`：

- 只读取物化快照；
- 不调用 `_current_screening_source`；
- 对 snapshot rows 去重后返回；
- source revision 来自 snapshot；
- 如果没有成功快照，返回空结果并携带 unavailable/stale 元数据，而不是现场计算。

`/api/second-wave-backtest` 保留回测展示能力，但 `active_screening` 优先读取同一物化快照，不再为页面刷新重算。

## 10. 前端行为

点击来源按钮时：

- 立即更新 active 状态并渲染加载提示；
- 异步请求 `/api/signals`；
- 展示 `generated_at/source_as_of/next_refresh_at`；
- 数据年龄不超过 7 分钟为 fresh；7–15 分钟为 delayed；超过 15 分钟为 stale；
- 请求或后台更新失败时保留上一份成功页面数据；
- 手动“刷新”只重新读取快照，不触发二波计算。

## 11. 调度

新增 `scripts/second_wave_refresh.ps1` 和调度任务 `second_wave_refresh`：

- Windows 任务从 08:30 开始；
- 每 5 分钟重复；
- 重复持续至 16:00；
- 工作日启用，并在命令内部调用交易日历再次校验；
- 禁止并发实例；
- 错过开始时间时尽快执行；
- GUI 不负责创建定时器。

现有 `intraday` 固定时点任务继续保留。二波刷新消费最新正式信号；如果上游信号 revision 没变化则 no-op。若后续要求正式信号本身也严格五分钟级刷新，应另行评估 `capital-snapshot + evaluate` 的资源开销，不在本次性能修复中隐式扩大范围。

## 12. 故障与一致性

- 计算失败不覆盖最后成功快照；
- JSON 原子替换；
- SQLite 使用事务；
- 任务重叠时跳过；
- source revision 中途变化时丢弃本轮；
- API 返回 stale 状态但仍提供最后成功结果；
- 状态页显示最近成功时间、最近错误和下次计划时间。

## 13. 测试

必须覆盖：

- API 二波查询不会调用特征构建或行情读取；
- 首次物化产生快照；
- 相同输入第二次为 no-op；
- 相同 context 下缓存命中；
- 信号变化只重算变化信号；
- 参数变化不重算标准化特征；
- context 变化使缓存失效；
- 失败保留 last-good；
- source 中途变化不发布；
- 原子快照可被并发读取；
- 前端立即更新 source 状态并展示 freshness；
- 调度配置为 08:30–16:00 每 5 分钟。

## 14. 非目标

- 不在本次改造中重写全部行情存储；
- 不把 GUI 改成长驻计算服务；
- 不改变二波筛选参数和业务判定；
- 不自动运行 LLM、回测或参数优化；
- 不保证上游正式信号每五分钟变化，只保证二波物化任务每五分钟检查并消费最新版本。
