# ThemeFlow Performance Read Model Design

日期：2026-07-03
状态：部分实施。2026-07-13 已落地 GUI revision/stale、服务端信号分页和严格文件读取；2026-07-15 已落地二波专用物化快照。完整 SQLite GUI 读模型、首屏分层提交和系统状态缓存仍待实施。

## 2026-07-15 实现对齐

已完成：

- `/api/signals` 对 official/discovery/second_wave 做服务端全量去重、优先级筛选和分页，修复 dashboard 前 30/50 条截断后再筛选的问题。
- GUI 刷新使用 generation、request id、source revision 和 stale/last-good 面板状态；旧后端通过 capability handshake 阻断。
- 当前正式 `signals.jsonl` 原子替换，GUI 当前源严格稳定读取。
- 二波在线筛选采用 `data/runtime/second_wave/latest.json` + `cache.sqlite3` 的专用派生读模型，GET 不再执行特征标准化和行情扫描。

尚未完成：

- dashboard、market radar、system status、task artifacts 的统一 SQLite 读模型。
- 核心 dashboard/radar 先提交、慢面板后加载的真正首屏分层。
- 二波回测候选/交易流水的大明细独立分页 API。
- system health 慢检查缓存和长期 task_runs ledger。


## 1. 背景

当前 ThemeFlow 的性能瓶颈已经不只是计算逻辑本身，也包括大 JSON/JSONL 文件的反复扫描和反复解析。

当前粗略体量：

- `reports/cold_start`：约 `1.2GB`，其中 `all_summary.json` 和 `all_summary_deduped.json` 都超过 `550MB`。
- `reports/backtest/second_wave`：约 `642MB`，二波候选参数文件单个可接近 `50MB`。
- `reports/intraday`：约 `631MB`，多个盘中 `snapshot.json` 接近或超过数十 MB。
- `reports/daily`：约 `447MB`，部分 `snapshot_pre_market.json` 达到 `40MB-80MB`。
- `data/memory`：约 `133MB`。
- 现有 `data/themeflow.db`：约 `66MB`，但目前更像粗同步库，不是完整 GUI 读模型。

已观察到的慢接口：

- `/api/second-wave-backtest`：约 `6s`，响应约 `7.2MB`。
- `/api/system-status`：约 `10.5s`。
- `/api/dashboard` 和 `/api/market-radar` 相对较快，但仍会被整页并发加载中的慢接口拖累用户感知。

## 2. 目标

本方案目标是降低 GUI 刷新、信号中心、轮动雷达、系统状态、二波回测结果页的读取延迟，同时保持当前 JSON/JSONL 的可审计性。

目标：

- 首屏优先展示核心 dashboard 和轮动雷达，不被二波回测大响应和系统状态阻塞。
- 大 JSON/JSONL 不再在每次页面刷新时全量 parse。
- 二波回测结果页优先读 summary/index，用户展开细节时再读取大明细。
- 信号中心“正式信号 / 二波筛选”切换从结构化读模型读取，而不是每次扫描最新 report。
- 系统状态分为快速状态和慢健康检查，慢检查可缓存或后台刷新。
- 任何加速层出错时，都能 fallback 到原始 JSON/JSONL，并明确展示读模型过期或不可用。

非目标：

- 不删除原始 JSON/JSONL。
- 不把 SQLite 变成唯一事实源。
- 不让数据库参与正式交易状态判定。
- 不在第一阶段引入服务端数据库、远程数据库或复杂部署。
- 不在第一阶段把全量回测计算迁移到 SQL。

## 3. 推荐架构

推荐采用三层读模型：

```text
JSON/JSONL source of truth
  -> SQLite derived read model
  -> GUI process in-memory hot cache
```

### 3.1 JSON/JSONL：原始事实和审计账本

JSON/JSONL 继续承担原始产物、审计、回放、排错职责。

保留原因：

- 易人工打开和比对。
- 与现有任务产物、报告、ledger 兼容。
- 避免数据库 bug 影响原始事实。
- 保持 point-in-time 回放能力。

### 3.2 SQLite：本地派生读模型

SQLite 用于 GUI 和日常查询加速，不替代原始文件。

适合当前阶段的原因：

- Python 标准库自带。
- 本地单用户读多写少场景匹配。
- 支持索引、增量同步、事务和轻量迁移。
- 当前项目已有 `SQLiteStore` 和 `sync-store` 入口，可在现有基础上扩展。

SQLite 应从“粗 payload 同步库”升级为“GUI 读模型库”。

建议新增或扩展的表：

- `source_files`：记录已同步文件的路径、大小、mtime、hash、同步状态和错误。
- `latest_artifacts`：记录最新日报、最新盘中、最新二波回测、最新 adaptive 回测、最新任务日志。
- `dashboard_summary`：工作台首屏所需 summary。
- `signals_current`：当前正式信号。
- `signal_candidates_current`：候选信号池。
- `second_wave_active_screening`：当前 active second-wave 参数筛选结果。
- `market_radar_themes`：轮动雷达热度、支线反馈、交易信号映射和状态摘要。
- `theme_state_transitions`：题材生命周期变更摘要。
- `second_wave_runs`：二波回测 run summary。
- `second_wave_candidates`：二波候选参数 top rows 和排序字段。
- `second_wave_profiles`：二波 profile cards。
- `second_wave_trades`：二波交易流水。
- `system_health_snapshots`：系统状态快照和慢检查结果。

### 3.3 In-memory：GUI 进程热点缓存

in-memory 缓存用于同一个 GUI 进程内的高频刷新。

适合缓存：

- 最新 dashboard summary。
- 最新 market radar。
- 最新 system status 快速层。
- 最新 second-wave summary。
- 最新 source file metadata。

缓存 key 不能只用时间，应至少包含：

```text
source_path + size + mtime
```

对于由多个文件组成的视图，缓存 key 使用相关文件 fingerprint 聚合。

## 4. 数据同步策略

### 4.1 增量同步

不能每次全量扫描并重建 SQLite，否则只是把慢从页面刷新转移到同步任务。

`source_files` 表记录：

- `path`
- `kind`
- `size`
- `mtime_ns`
- `sha1` 或快速 hash
- `last_synced_at`
- `sync_status`
- `error`

同步规则：

```text
if path not in source_files:
  sync file
elif size or mtime changed:
  resync file
else:
  skip
```

大文件 hash 可延后：

- 第一阶段用 `path + size + mtime_ns`。
- 对关键文件或 mtime 不可靠场景再计算 hash。

### 4.2 写入方式

SQLite 写入应集中在同步任务中，GUI 默认读。

建议写入来源：

- `sync-store` 手动触发。
- 盘前/盘中/盘后任务结束后自动触发轻量增量 sync。
- 二波回测任务成功后只同步该 run 目录。
- GUI 启动时执行快速元数据检查，不做全量重建。

### 4.3 事务和失败恢复

每个文件或每个 run 目录作为一个同步事务。

失败处理：

- 失败文件写入 `source_files.sync_status=failed`。
- 保留旧的已同步读模型。
- GUI 展示“读模型可能过期”，并提供 fallback 到原始 JSON 的路径。
- 下次 sync 继续重试失败文件。

## 5. GUI 读取策略

### 5.1 首屏拆分

当前整页加载容易被慢接口拖住。建议把 GUI 初始化拆成两层：

快速层：

- `/api/dashboard`
- `/api/market-radar`
- `/api/version`

慢层：

- `/api/second-wave-backtest`
- `/api/system-status`
- 任务历史和大体积 artifact 列表

页面策略：

```text
先渲染快速层
慢层显示局部 loading
慢层完成后局部刷新对应面板
失败不影响首屏
```

### 5.2 二波回测页

默认返回 summary：

- run id
- 时间段
- optimizer mode
- candidate_count
- profile cards
- top N candidates
- data audit summary
- execution summary

明细延迟加载：

- candidate 参数完整列表。
- 交易流水完整列表。
- sample/outcome 明细。
- attribution 文本。

### 5.3 系统状态页

拆成：

- 快速健康：读取最近任务状态、最新产物、quote 最近文件、scheduler 最近结果。
- 慢健康：全市场日线 freshness、较重的文件扫描、历史完整性检查。

慢健康可用 `system_health_snapshots` 缓存，页面展示缓存时间。

## 6. SQLite 与 DuckDB 的边界

第一阶段只用 SQLite。

DuckDB 适合后续场景：

- 大规模参数回测横向分析。
- 多 GB 历史 outcome 聚合。
- 按列扫描大量样本。
- 复杂收益归因报表。

不建议第一阶段引入 DuckDB 的原因：

- 多一个依赖和运行时风险。
- 当前最痛的是 GUI 刷新和 JSON parse，不是列式分析。
- SQLite 已足够支持本地读模型和索引查询。

## 7. 风险和坏处

### 7.1 一致性风险

SQLite 是派生读模型，可能落后于 JSON/JSONL。

缓解：

- 每个 API 返回 `read_model_status`。
- 返回 `source_fingerprint` 和 `synced_at`。
- GUI 显示读模型过期或 fallback 状态。

### 7.2 调试复杂度上升

排查链路会从“看 JSON”变成“看 JSON、SQLite、cache”。

缓解：

- 所有读模型行保留 `_source_path`。
- GUI 保留打开原始 JSON/JSONL 的入口。
- sync 日志写入 `reports/gui/tasks`。

### 7.3 Schema 迁移成本

结构化字段越多，迁移成本越高。

缓解：

- 第一阶段只结构化排序、过滤和列表展示必需字段。
- 原始 payload 仍保留 JSON text。
- 使用 `schema_version` 表和幂等迁移。

### 7.4 SQLite 写入并发

SQLite 不适合多个任务高频同时写。

缓解：

- GUI 主要读。
- sync-store 或任务收尾阶段统一写。
- 启用 WAL。
- 写入失败不影响原始产物生成。

### 7.5 磁盘占用增加

短期会同时保留 JSON/JSONL 和 SQLite。

缓解：

- SQLite 只存读模型和必要 payload。
- 大明细按需同步或只索引路径。
- 后续可增加旧回测产物归档策略。

## 8. 分阶段方案

### Phase 1：GUI 快速读模型

范围：

- `latest_artifacts`
- `dashboard_summary`
- `signals_current`
- `signal_candidates_current`
- `market_radar_themes`
- `second_wave_runs`
- `second_wave_profiles`
- `second_wave_candidates` top rows
- `system_health_snapshots`

验收：

- GUI 首屏不等待 `/api/second-wave-backtest` 和 `/api/system-status`。
- `/api/second-wave-backtest` 默认响应明显变小，只返回 summary 和 top rows。
- 读模型不可用时 GUI 能 fallback 到 JSON，并明确提示。

### Phase 2：二波明细和交易流水读模型

范围：

- `second_wave_trades`
- `second_wave_filter_waterfall`
- `second_wave_data_audit`
- 按 `params_hash` 查询候选参数。

验收：

- 二波结果排序、筛选、应用参数不需要 parse 完整 candidate_params JSONL。
- 交易流水可以分页读取。
- 大候选文件只在 sync 时解析一次。

### Phase 3：慢健康检查后台化

范围：

- system status 慢检查异步写入 `system_health_snapshots`。
- GUI 读取最近一次健康快照。
- 用户手动刷新时触发后台任务，不阻塞页面。

验收：

- `/api/system-status` 快速返回。
- 页面显示健康快照时间。
- 慢检查失败不影响工作台。

### Phase 4：回测分析引擎评估 DuckDB

触发条件：

- 历史 outcome 和回测样本达到多 GB。
- SQLite 查询无法满足横向统计。
- 需要复杂列式聚合和批量参数分析。

验收：

- 先做独立分析库，不影响 GUI 核心读路径。

## 9. 第一阶段建议表设计

示例字段，不代表最终 DDL：

```text
source_files(
  path primary key,
  kind,
  size,
  mtime_ns,
  sha1,
  sync_status,
  last_synced_at,
  error
)

second_wave_runs(
  run_id primary key,
  run_dir,
  generated_at,
  backtest_start_date,
  backtest_end_date,
  optimizer_mode,
  candidate_count,
  valid_candidate_count,
  optimization_status,
  execution_backend,
  execution_max_workers,
  data_audit_json
)

second_wave_candidates(
  run_id,
  params_hash,
  rank,
  score,
  selected_count,
  trade_count,
  mean_excess_return,
  total_excess_return,
  win_rate,
  max_drawdown,
  can_apply,
  params_json,
  metrics_json,
  primary key(run_id, params_hash)
)

market_radar_themes(
  snapshot_id,
  theme_id,
  name,
  rank,
  group_name,
  status,
  side_feedback_score,
  intraday_score,
  trade_signal_priority,
  radar_transition_json,
  lifecycle_transition_json,
  primary key(snapshot_id, theme_id, group_name)
)
```

索引优先覆盖：

- `second_wave_candidates(run_id, rank)`
- `second_wave_candidates(run_id, score)`
- `second_wave_candidates(run_id, selected_count)`
- `market_radar_themes(snapshot_id, group_name, rank)`
- `signals_current(priority, ranking_score)`

## 10. 待后续讨论的问题

1. 第一阶段是否只优化 GUI 读取链路，还是同时纳入二波回测运行时的样本读取？
2. SQLite 读模型是否由盘前/盘中/盘后任务自动增量 sync，还是先只由 GUI 手动触发？
3. 二波 candidate_params 完整明细是否全部入库，还是只入 top N 和应用所需字段？
4. 系统状态慢检查的缓存有效期应设置为多少分钟？
5. 旧大型 cold_start JSON 是否需要做单独索引，还是暂时只优化 reports 和 backtest 读取？
