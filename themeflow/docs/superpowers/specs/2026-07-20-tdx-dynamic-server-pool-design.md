# ThemeFlow 文件型动态 TDX 服务器池设计

日期：2026-07-20
状态：方案 B 已于 2026-07-27 获用户批准并实施；当前 source of truth 为 `themeflow/market/tdx_server_pool.py`、`data/runtime/tdx_server_pool.json` 和计划任务 `ThemeFlow-TdxServerRefresh`。

## 1. 背景

ThemeFlow 当前在 `themeflow/market/tdx_live.py` 内硬编码 8 个 TDX 行情节点。2026-07-19 实测，这些节点可以完成 TCP 连接和 pytdx 初始化，但实时报价及历史 K 线返回空数据；同一环境中的 `pytdx 1.72` 连接其他公开节点仍可正常返回沪深报价。因此当前故障的直接原因是固定服务器池过期或节点访问行为变化，而不是 `pytdx` 在所有节点上统一失效。

现有盘中行情流程已经具备：

- `capital_snapshot.py` 按 80 个代码分批；
- `ThreadPoolExecutor` 支持最多 8 个批次并发；
- `TdxLive` 能依次尝试多个服务器；
- 报价失败会产生明确的 `empty_quotes` 或连接错误；
- JSON 产物已有原子写入能力；
- Windows 计划任务已有固定时点调度框架。

本次采用“文件型动态服务器池”：定时探测并发布活动服务器 JSON，运行时读取该文件并利用现有批次并发分散到多个节点。当前阶段不引入常驻进程、跨系统网关或跨任务长连接。

## 2. 目标

- 自动发现当前能真实返回沪深报价和 K 线的 TDX 节点。
- 工作日盘前执行一次全量扫描，交易时段每小时复检活动池。
- 探测成功结果以原子 JSON 形式发布，供后续行情任务读取。
- 保留最后一次成功活动池；探测失败不能将活动池覆盖为空。
- `TdxLive` 保持现有公开调用方式，默认自动读取活动池。
- 现有最多 8 个批量工作线程轮转使用不同服务器，避免集中压到首个节点。
- 单个节点在运行时返回空报价、超时或断线时，立即尝试活动池中的下一个节点。
- 不修改 Qeyes，不让 ThemeFlow 依赖 Qeyes 的进程、配置或运行状态。
- 为未来本机行情网关保留清晰迁移边界，但当前实现不依赖网关。

## 3. 非目标

- 不建立 ThemeFlow 常驻行情进程。
- 不在不同 CLI 任务之间维持 Socket 长连接。
- 不共享 `TdxHq_API` 对象；每次批次查询仍使用独立 API 实例。
- 不修改 `C:/share/trade/Qeyes` 的连接池和服务器配置。
- 不自动安装、升级或替换 `pytdx`、`mootdx`、`tdxpy`。
- 不保证所有通达信扩展市场、Level-2 或交易接口可用；本设计只覆盖标准沪深行情。
- 不把 TCP 可连接、初始化成功或证券数量非零单独视为健康。

## 4. 方案选择

### 4.1 未选择：静态替换 IP

只把当前 8 个地址替换为当天可用地址，代码改动最小，但服务器再次变化时仍需人工处理，不能满足持续探查。

### 4.2 已选择：文件型动态服务器池

独立扫描任务生成活动池文件，行情任务按需读取；不保存跨进程连接。该方案复用现有并发路径，改动集中且故障边界清晰。

### 4.3 暂缓：进程内长连接池

在一次 CLI 运行期间建立多条长期连接可减少重复握手，但需要连接租借、线程隔离、心跳、重连和回收。本次不扩大到这一层。

### 4.4 未来：本机行情网关

网关设计单独记录在 `docs/architecture/tdx-local-market-gateway.md`，当前代码不得形成对未来网关的硬依赖。

## 5. 总体架构

```text
候选服务器来源
    -> 并发真实协议探测
    -> 评分、去重和角色分配
    -> 原子发布 tdx_server_pool.json
    -> TdxLive 每次任务启动时读取
    -> 现有批次线程按服务器轮转
    -> 失败时在同一批次内顺序切换
```

服务器池是“活动服务器清单和健康状态”，不是 Socket 对象池。运行时查询仍创建短连接并在请求完成后关闭。

## 6. 文件与模块

### 6.1 新增生产文件

```text
themeflow/market/tdx_server_pool.py
scripts/tdx_server_refresh.ps1
```

### 6.2 新增测试

```text
tests/test_tdx_server_pool.py
```

### 6.3 修改文件

```text
themeflow/market/tdx_live.py
themeflow/cli.py
configs/scheduler.json
scripts/scheduler_common.ps1
themeflow/scheduler/windows_tasks.py
tests/test_integrations.py
tests/test_doctor_scripts.py
README.md
```

### 6.4 运行时文件

```text
data/runtime/tdx_server_pool.json
data/runtime/tdx_server_health.jsonl
```

`tdx_server_pool.json` 是运行时读取的最后成功状态；`tdx_server_health.jsonl` 是每次扫描的追加审计摘要。

## 7. 候选服务器来源

全量扫描按以下顺序合并并以 `(ip, port)` 去重：

1. 上一次活动池中的服务器；
2. `mootdx.consts.HQ_HOSTS`；
3. `tdxpy.constants.hq_hosts`；
4. `tdx_live.DEFAULT_TDX_SERVERS`；
5. 模块内 bootstrap 地址：`180.153.18.170:7709`、`117.34.114.20:7709`、`117.34.114.27:7709`、`115.238.56.198:7709`。这些地址仅用于第三方列表无法导入且没有历史状态的首次启动，仍必须通过当次真实探测才能入选。

候选加载必须允许 `mootdx` 或 `tdxpy` 缺失：单个来源导入失败只记录来源错误，不中断其他来源。候选列表中不保存账户、Token 或其他认证信息。

活动池扫描只复检当前 `active_servers`。如果活动池文件不存在、损坏、为空，或当天尚未完成全量扫描，`auto` 模式必须改做全量扫描。

## 8. 探测协议

### 8.1 测试标的

标准探测使用：

- 深市：`(0, "000001")`；
- 沪市：`(1, "600519")`。

测试标的必须覆盖两个市场，且在非交易时段仍应能返回最近行情和历史 K 线。

### 8.2 全量扫描成功条件

服务器只有同时满足以下条件才记为健康：

1. `TdxHq_API.connect()` 成功；
2. `get_security_quotes()` 返回两条记录；
3. 返回代码集合正好包含 `000001`、`600519`；
4. 每条记录的 `price` 和 `last_close` 均大于零；
5. `get_security_bars(4, 0, "000001", 0, 1)` 至少返回一条有效日 K；
6. 整个调用未发生协议解析错误、Socket 超时或断线。

TCP 成功、初始化成功、`get_security_count()` 非零但报价为空，均判定为失败。

### 8.3 每小时活动池复检

轻量复检执行连接和双市场实时报价验证，不查询 K 线。这样每个活动节点每小时只承受一次小请求。

### 8.4 超时和并发

默认值：

- 连接/协议超时：2 秒；
- 全量扫描最大工作线程：16；
- 活动池复检最大工作线程：8；
- 活动池目标大小：8；
- 最小健康节点数：3。

并发限制只作用于不同服务器；同一次探测不会向同一 `(ip, port)` 发起重复任务。

## 9. 评分与活动池选择

健康服务器按以下稳定顺序评分：

1. 本次完整报价和 K 线验证成功；
2. 连续成功次数更多；
3. 最近失败次数更少；
4. 本次总延迟更低；
5. `(ip, port)` 字典序，用于保证分数相同时输出稳定。

角色分配：

- 第 1 名：`primary`；
- 第 2–3 名：`hot_standby`；
- 第 4–8 名：`reserve`。

全量扫描只从本次真实健康节点生成活动池。每小时复检时，失败节点立即移到本轮活动顺序末尾并标记 `unhealthy`；只要还有成功节点，就用成功节点发布新的活动顺序。

如果本轮健康节点少于 3 个，状态为 `degraded`。如果本轮一个健康节点也没有，不覆盖最后成功 `active_servers`，只更新审计历史和 `last_attempt` 信息。

## 10. 活动池数据结构

`tdx_server_pool.json` 顶层字段：

```json
{
  "schema_version": 1,
  "status": "ready",
  "generated_at": "2026-07-20T08:20:00+08:00",
  "last_attempt_at": "2026-07-20T08:20:00+08:00",
  "last_full_scan_at": "2026-07-20T08:20:00+08:00",
  "scan_mode": "full",
  "candidate_count": 142,
  "healthy_count": 21,
  "active_limit": 8,
  "active_servers": [],
  "scan_summary": {},
  "source_errors": []
}
```

单个活动服务器字段：

```json
{
  "ip": "180.153.18.170",
  "port": 7709,
  "role": "primary",
  "latency_ms": 215.8,
  "quote_ok": true,
  "bars_ok": true,
  "checked_at": "2026-07-20T08:20:00+08:00",
  "consecutive_successes": 3,
  "consecutive_failures": 0
}
```

失败服务器详细列表不写入主活动池，以免文件无限膨胀；审计 JSONL 保存总数、错误分类计数、入选节点和持续时间。

## 11. 原子发布和并发控制

- 使用 `themeflow.core.archive.atomic_write_json` 发布主状态。
- 扫描成功并完成评分后才替换主文件。
- 扫描异常不得删除或截断最后成功状态。
- 审计历史每次追加一行 JSON；写入失败不影响主活动池发布。
- Windows 任务配置使用 `MultipleInstances IgnoreNew`，避免同一刷新任务重叠。
- CLI 内增加轻量锁文件；发现有效锁时返回 `already_running`，不并行扫描公开服务器。
- 锁必须在 `finally` 中释放；超过两倍扫描超时预算的陈旧锁可被下一次任务接管。

## 12. 调度

新增调度任务 `tdx_server_refresh`，只使用固定触发时间，不运行全天驻留循环：

```text
08:20 09:20 10:20 11:20 12:20 13:20 14:20 15:20
```

工作日执行。`08:20` 的 `auto` 模式在当天没有全量成功记录时执行全量扫描；其余时点复检活动池。如果 08:20 任务失败，09:20 仍会因为当天没有全量成功记录而再次执行全量扫描。

脚本只启动一次 Python 命令，扫描结束后进程退出，不构成常驻服务。

## 13. CLI

新增命令：

```text
python -m themeflow.cli tdx-server-refresh
```

参数：

```text
--mode auto|full|active       默认 auto
--state-path PATH             默认 data/runtime/tdx_server_pool.json
--history-path PATH           默认 data/runtime/tdx_server_health.jsonl
--active-limit N              默认 8
--max-workers N               full 默认 16，active 默认 8
--timeout-seconds FLOAT       默认 2.0
```

CLI 标准输出只打印摘要：模式、候选数、健康数、活动数、状态、持续时间和状态文件路径。单节点错误写入结构化扫描结果，不向控制台打印数百行堆栈。

## 14. TdxLive 运行时消费

`TdxLive` 新增可注入字段：

```text
server_pool_path: Path | str | None
```

`_tdx_servers()` 的顺序：

1. 如果调用方显式传入 `tdx_servers`，只使用该列表，保持现有测试和定向调用的可预测行为；
2. 否则读取活动池中 `quote_ok=true` 且最近成功不超过 7 天的节点；
3. 补充 `DEFAULT_TDX_SERVERS` 中未重复的节点；
4. 如果活动池最近成功已超过 7 天，把其中未重复的节点降到内置列表之后，作为最终 last-good 备用。

测试可通过显式 `tdx_servers` 或临时 `server_pool_path` 完全隔离本机状态。

活动池文件损坏时返回内置/显式列表，并把原因体现在最终失败信息中，但不让行情流程因 JSON 解析异常崩溃。

## 15. 多服务器并发分配

`capital_snapshot.py` 当前会让多个线程并发调用同一个无状态 `TdxLive` 适配器。每次 `_quote_with_pytdx()` 都创建局部 `TdxHq_API`，因此不共享 Socket。

为了避免所有线程从活动池第一个节点开始，服务器列表针对每个代码批次做稳定轮转：

```text
rotation = stable_batch_key(codes) % len(active_servers)
servers = active_servers[rotation:] + active_servers[:rotation]
```

`stable_batch_key` 不使用 Python 进程随机化的 `hash()`，而使用规范化首尾代码和批次长度构造稳定整数。

每个批次先访问自己的首选节点；失败后沿轮转列表顺序尝试其他节点。这样最多 8 个现有工作线程能够自然分散到 8 个活动节点，而不新增连接共享或线程同步。

## 16. 最后成功状态与过期策略

- 最近一次成功活动池不因单次失败被清空。
- 最近成功池 7 天内均可作为 last-good 使用，同时在状态中标记是否超过 2 小时未刷新。
- 超过 7 天后仍可作为最终备用，但必须排在当前内置节点之后，并在失败原因中包含 `server_pool_stale`。
- `generated_at` 超过 2 小时为 `stale`，不阻断行情读取；运行时仍通过真实报价结果判断并自动切换。
- 全量扫描结果不足 3 个时发布 `degraded`，但允许系统继续使用已有健康节点。

## 17. Qeyes 隔离保证

- ThemeFlow 不读取或修改 `C:/share/trade/Qeyes/tdx_servers.yaml`。
- ThemeFlow 不导入 Qeyes 的 `tdx_connection_pool.py`。
- 两个系统不共享 Python 对象、锁文件或状态文件。
- ThemeFlow 通过服务器轮转避免自己的 8 个工作线程集中连接同一节点，降低与 Qeyes 同时运行时的单节点连接叠加。
- 若未来需要减少两个系统的重复连接，由网关项目单独解决，不在本次实现中引入隐式耦合。

## 18. 错误处理

错误分类至少包括：

```text
connect_false
connect_timeout
setup_error
empty_quotes
partial_quotes
invalid_quote_values
empty_bars
protocol_error
unexpected_error
```

运行时错误消息保留每个尝试节点及分类，但限制单条错误文本长度，避免数百个候选节点污染盘中产物。扫描任务保存聚合计数和最多若干示例。

## 19. 测试要求

必须以 TDD 覆盖：

- 候选来源合并、去重和来源缺失降级；
- TCP/初始化成功但报价为空时判定失败；
- 两条报价缺一条时判定失败；
- 报价完整但 K 线为空时全量扫描判定失败；
- 活动复检不调用 K 线接口；
- 健康节点按连续成功、失败数和延迟稳定排序；
- 一个健康节点也没有时保留最后成功池；
- 状态发布为原子写入；
- 损坏活动池文件不会导致 `TdxLive` 崩溃；
- 显式 `tdx_servers` 仍具有最高可测试优先级；
- 不同批次得到不同的服务器轮转起点；
- 首选节点返回空报价时尝试下一节点；
- scheduler 配置包含 08:20–15:20 的每小时时点；
- PowerShell 脚本使用项目 `.venv-runtime`；
- CLI `auto` 在当天无全量成功记录时执行 full，否则执行 active；
- Qeyes 路径和文件不会被生产代码引用或修改。

真实联网 smoke test 不作为单元测试默认部分；提供显式命令供人工或调度验证。

## 20. 验收标准

- 在至少 3 个公开节点可用时，全量扫描能生成 `ready` 或 `degraded` 活动池。
- 当前硬编码 8 个节点全部返回空行情时，ThemeFlow 仍能从动态活动池取得 `000001` 和 `600519` 报价。
- 800 个及以上代码的批量报价会把并发批次分布到多个活动服务器。
- 单个活动服务器失效不会让整个批次立即失败。
- 全量扫描失败后，主状态仍保留最后一次成功活动池。
- 不存在后台常驻 Python 进程。
- Qeyes 无任何文件变更或运行依赖。
- 现有测试全部通过，新增测试覆盖上述行为。

## 21. 实施边界

首期实施只完成动态服务器池、计划探测、运行时加载和批次轮转。真正的连接租借池、跨请求缓存、长连接心跳、本地 API 和多系统共享均留给未来网关项目。

## 22. 实施验证（2026-07-27）

已完成：

- 新增 `themeflow.market.tdx_server_pool`，以双市场真实报价和日 K 线进行全量健康判定；
- 新增 `tdx-server-refresh` CLI、`scripts/tdx_server_refresh.ps1` 与工作日 `08:20` 到 `15:20` 的固定小时调度；
- `TdxLive(provider="pytdx")` 会优先读取 fresh 活动池、轮转批次首选服务器，并把超过 7 天的 last-good 池保留为内置默认列表之后的最终备用；
- 扫描状态使用原子 JSON 发布，完全失败不会清空上一次成功活动池；
- ThemeFlow 未读取、修改或依赖 Qeyes 的服务器配置和连接池；
- 没有引入常驻服务、跨进程 Socket 或未来网关依赖。

验证结果：

- 离线回归：`tests.test_tdx_server_pool`、`tests.test_integrations`、`tests.test_scheduler`、`tests.test_doctor_scripts` 及受调度变更影响的 GUI 状态测试均通过；
- 2026-07-27 实时全量探测：149 个候选节点中 21 个通过“报价 + K 线”验证，发布 8 个活动节点；
- 同日活动复检：8/8 活动节点通过双市场报价验证；
- 手动启动 `ThemeFlow-TdxServerRefresh` 后任务结果为 `0`，并确认活动池文件更新时间推进；
- `TdxLive(provider="pytdx")` 已在已发布活动池上成功返回 `000001` 与 `600519` 的报价。

