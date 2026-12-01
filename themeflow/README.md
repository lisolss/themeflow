# ThemeFlow

ThemeFlow 是独立于 `C:\share\trade\catalyst` 的全市场题材生命周期、资金注意力迁移和事件驱动交易信号系统。

目标不是判断新闻重要性，而是把全量信息、题材逻辑、资金确认、卡位关系、人机复核和 outcome 回灌组织成可持续赚钱的工作流。

## 文档导航

- `README.md`：运行入口、当前能力、核心思想和日常使用方式。
- `docs\architecture.md`：系统架构、数据流、模块边界、状态持久化和 point-in-time 设计。
- `docs\algorithms.md`：题材发现、股池构建、市场证据、实时资金、生命周期、排序、回测和校准算法。
- `docs\implementation_path.md`：已实现路径、试运行路径、后续增强顺序和验收方法。
- `docs\industry_opportunity_detection_methodology.md`：行业机会提前发现方法论，定义行业剧本、证据累积、因果链、双状态机与评价指标。
- `docs\plans\2026-08-07-industry-opportunity-tracking.md`：基于现有ThemeFlow的行业持续跟踪开发计划、文件清单、测试与分阶段验收。
- `docs\legacy_issues.md`：单独记录遗留问题、风险、优先级和解决方向。
- `docs\specs\2026-06-15-themeflow-design.md`：完整设计 Spec 和当前实现对齐说明。
- `docs\superpowers\plans\2026-06-15-themeflow-complete-system.md`：历史实现计划和后续执行备注。

## 设计思想

ThemeFlow 的核心判断是：市场不为“新闻重要”付费，市场为“题材逻辑 + 资金确认 + 大盘环境 + 卡位格局 + 状态转换”付费。

系统围绕三个问题设计：

1. 这是不是一个可持续跟踪的题材，而不是一条孤立新闻？
2. 资金现在是否真的在买，还是只有信息热度？
3. 当前状态是萌芽、启动、主升、退潮，还是沉寂后的复活？

因此 ThemeFlow 不追求持续喷信号。多数题材应该处于 `seedling`、`watching`、`dormant` 或 `main_wave`，只有状态切换到 `ignition` 或 `resurrection` 时才输出 BUY 类信号。这个约束是为了把注意力集中到真正有赚钱概率的时点。

## 核心闭环

```text
全量信息输入
-> 事件和故事线聚合
-> 题材和 thesis 构建
-> 股池映射和动态维护
-> 日线/盘中资金证据确认
-> Market Attention 判断卡位和释放
-> 生命周期状态机
-> 稀缺信号排序和限额
-> 人工标注和复核
-> outcome 回灌
-> effective_score 和参数校准
```

这个闭环服务于一个最终目标：让系统越来越能判断“同样的催化在当前市场环境下是否有效”。MLCC 涨价、物理 AI、人形机器人这类案例的关键不是新闻第一次出现，而是资金何时开始确认、前强主线何时让位、沉寂题材何时复活。

## 当前状态

已实现：

- signals/raw/telegram/rss 多源导入与 `cold-start-all`
- storyline/actionable storyline 聚类
- thesis 和 resurrection profile
- MarketUniverse 全市场股票/ETF/指数归一化与 doctor 覆盖摘要
- 全源数据质量审计 `audit-all`，输出 audit、Markdown 和 regenerate plan
- Qeyes 只读行情、板块映射、真实 RS/扩散率证据
- MarketDataManifest 行情可信清单，leader/breadth 证据会排除 stale、big_table-only、非可交易资产
- benchmark guard：基准代码日线缺失或 stale 时，市场证据 fail closed，不输出 BUY/STRONG_BUY
- Market Attention Router
- 生命周期状态机，包含 ignition/resurrection/crowded/divergence/fading/fake_rebound
- 信号稀缺排序层：P0/P1/P2 在生成层按 `ranking_score` 限量，溢出的候选降级为 WATCH，完整候选仍保留在 JSON/JSONL
- 信号字段新增 `ranking_score`、`effective_score`、`confidence`、`expires_at`、`similar_past`、`historical_hit_rate`、`ranking_features`
- 复活检测收紧：dormant 题材必须同时具备历史有效性、筹码冷却、资金回流和注意力释放，不能只靠旧新闻重复触发 P0
- Theme Memory append-only 记忆层和 Driver Effectiveness 评分引擎，用于沉淀题材波段、卡位者、outcome 和同类历史驱动
- Market Attention Router 新增 `strongest_theme`、`theme_rank`、`released_themes`，用于判断卡位和注意力释放
- GUI 热门题材雷达：把 `theme_rank`、资金份额、leading/released/blocked 状态和可交易信号分开展示，避免把“当前热门”误读成“可以买”
- GUI 题材详情增强：演进时间线显示北京时间、source path/source id 和事件细节；证据分组展开催化、资金、强度、扩散、卡位和反证据；二次发酵卡片汇总事件锚点、催化新闻、涨跌/资金样本和历史相似样本；证据明细可展开查看 `raw_payload`、`raw_signal`、来源 signal 和指标；中文股池显示代码、名称、行业和概念
- GUI 运行中心产物闭环：当前任务和磁盘最新产物都提供 `打开` 与 `下载` 链接，报告、日志、JSON、JSONL 统一通过 `/api/report` 预览和 `/api/download` 下载
- GUI 人工复核中心：按待复核、P0/P1、已复核、过期信号展示负荷；支持确认、否决、降级、升级、补证据、强制观察等动作，并写入 append-only `HumanDecision`
- GUI 自动计划展示：读取 `configs\scheduler.json`，展示盘前、盘中、盘后 Windows 计划任务配置，并显示 Windows Task Scheduler 的安装状态、任务状态、上次/下次运行时间和上次结果；配套 `install_scheduler.ps1`、`uninstall_scheduler.ps1`、`scheduler_status.ps1`
- GUI 数据质量防污染：最新日报快照不可解析或 `benchmark_status.expected_latest_date` 指向不可能的未来日期时，首页和题材详情会自动跳过该产物、回退到最近有效日报，并在 `skipped_reports` 中暴露跳过原因
- SQLite 状态库同步：`sync-store` 可把 append-only reports 同步到 `data\themeflow.db`，保留 JSON/JSONL 事实账本的同时提供可查询的 `themes/evidence/signals/outcomes/human_decisions` 表
- 信号显示名：正式信号和候选信号都新增 `display_name`，按“大板块 / 小板块”展示，例如 `稀缺资源 / 小金属+铜+铜价`，避免多个同名大主题看起来完全重复
- 可追溯证据链：信号和候选信号新增 `evidence_details`，保留 `Evidence.value`；新闻证据可通过 `event_id` 回查 `info_root` 下 raw/signals 消息标题、摘要、来源和时间，强度证据可展示代码、区间涨跌、基准涨跌、超额和成交额
- 证据有效驱动分类：题材详情证据明细返回 `driver_class`、`driver_effectiveness`、`scores_count`、`positive_scores_count` 和 `max_abnormal_return`，用于区分有效驱动、噪音和反证据
- GUI 中文状态层：候选状态、生命周期状态、Market Attention 状态、任务状态、benchmark/quote 状态和人工复核动作在页面上统一显示中文
- LLM 分级推理和复核：`configs\llm_routes.json` 当前把全部 15 个任务统一路由到 `deepseek` provider（底层模型 `deepseek-flash`，即 DeepSeek-V4.1-Flash）；GUI 可查看 provider 状态、运行 `llm_check`，并在题材详情中写入非触发型 LLM 复核账本
- P0/P1/P2/P4 信号去重，`fake_rebound` 只输出 WATCH，不触发 BUY
- Markdown 报告、Telegram dry-run、signals JSONL
- `replay-outcomes`、`backtest`、`calibrate`
- outcome 会标记 `insufficient_future_data`，回测和参数校准会跳过未到期样本，避免把未来数据缺失误记成失败
- 生命周期和题材二波融合：生命周期仍负责状态框架；`ignition`（点火）路径暂不纳入二波参数化；`dormant -> resurrection`（沉寂到复燃）由 `SecondWaveDecisionEngine` 读取合格 active second-wave profile 判断
- 二波 active profile 使用审计信封格式，必须包含来源回测、指标、应用人、应用时间和质量门槛；旧裸参数或低质量 profile 会被拒绝加载并回退默认生命周期参数
- LLM 路由配置默认全量使用 `deepseek-flash`；LLM 输出只做解释、质疑、归因、股池建议和人工简报，不能直接触发 BUY/P0/P1 或状态切换
- 人工复核控制模式：默认 `full_auto`，信号不再默认等待人工确认；人工复核改为标注、覆盖和事后归因入口
- 近期自适应回测：`adaptive-backtest` 支持参数组合遍历，按 20/10/5 个交易日窗口评分，输出 best_adaptive、best_5d、best_10d、best_20d、best_low_drawdown、best_precision、best_capture 等 profile；回测会区分 outcome 完整样本和真正可评分样本，展示筛选瀑布，并在候选组合全 0 时阻止一键应用
- 参数一键应用：推荐 profile 可通过 CLI 或 GUI 写入 parameter registry 并立即设为 `active/current`，保留来源回测 run、profile、操作者、理由和 previous active 参数
- doctor 环境检查和 Windows 运行脚本
- 自动 quote 池：优先从持久化状态里的活跃题材抽代码，状态为空时从 cold start 摘要、概念/行业映射补充；`max_codes=0` 表示全量不截断
- 盘中实时资金闭环：`capital-snapshot -> intraday_quotes.json -> evaluate --intraday-quotes-json -> state_root`
- 10 交易日事件记忆：每次 evaluate 按 `as_of` 同步 `info_root/signals`，包含周末事件、去重独立来源，并把事件持续关联到当前题材。
- 动态题材发现：cold-start 缺失的有效 concept 可生成 `event_theme_*`，结合全市场 quote 输出新题材/二波/第一波延续与事件资金/纯资金/事件观察分类。动态题材只产生 P2/P4 WATCH，不触发正式 BUY。
- 全局新闻缺口补抓：题材快速上涨时检查统一时间游标，只补抓上次成功时间到当前时刻的缺失区间；抓取失败不阻断盘中行情主流程。
- Market Attention 盘中增益：实时综合龙头涨幅、平均涨幅、确认扩散、资金强度、上涨占比和 quote 覆盖率，避免旧日成交额长期冻结题材排名。
- 状态持久化：`themes_current.json`、`state_transitions.jsonl`、`state_snapshots.jsonl`、`pool_changes.jsonl`

当前建议：先连续跑 3-5 个交易日，人工标注稀缺信号质量，重点看 P0/P1 是否真的具备资金确认、历史有效驱动和卡位释放；同时验证实时行情 adapter 是否在盘中能稳定返回可用 quote。遗留问题统一维护在 `docs\legacy_issues.md`。

## 当前完整性判断

ThemeFlow 现在是可试运行系统，不是最终自动交易系统。

- 工程可运行性：较高；2026-07-11 分模块回归为非二波 `307 tests OK`，二波 GUI/active profile 关键 `6 tests OK`，核心新增套件 `46 tests OK`。完整二波优化套件耗时较长，继续采用目标测试与真实回放双重验证。
- 全市场覆盖：已有 universe、概念/行业映射、全量 cold start 和 quote 池，但语义级题材合并仍需增强。
- 资金闭环：日线证据可用，盘中 quote 链路已接通；真实实时行情可用性仍需盘中验证。
- 状态闭环：已能持久化状态和池子变化，可防重复 BUY，可追踪题材状态延续。
- 赚钱闭环：已有 outcome、backtest、calibrate 和 effective_score，但还需要多交易日真实试运行来校准阈值。
- 人机结合：已有 CLI ledger 和本地 GUI 人工复核中心；人工确认/否决/降级会写入 HumanDecision。Telegram 仍是 dry-run/人工阅读层，尚未形成带权限控制的远程操作闭环。

## Python

```powershell
D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe
```

所有命令默认在项目根目录运行：

```powershell
cd C:\share\trade\themeflow
```

## 配置

主配置文件是 `C:\share\trade\themeflow\configs\themeflow.json`。当前必须重点确认：

- `market_root`: 行情根目录，当前为 `F:/share/trade_data/market`
- `info_root`: 信息源根目录，当前为 `F:/share/trade_data/info`
- `reports_root`: 输出目录，当前为 `C:/share/trade/themeflow/reports`
- `benchmark.candidates`: 基准候选列表，按顺序选择第一个日线完整且不 stale 的代码
- `event_memory`: 事件记忆配置，默认保留 10 个交易日。
- `live_news`: 全局新闻时间游标、快速上涨触发阈值和 `fetch_tg.py` 运行环境。当前默认 `fast_fetch_enabled=false`，启用前先用 `doctor` 确认 Python/Telethon 可用。
- `theme_discovery`: 事件分、资金分和 P2/P4 阈值。
- `configs\scheduler.json`: 自动计划配置，控制盘前、盘中、盘后任务是否启用、运行时间、脚本路径和工作日
- `configs\llm_routes.json`: 分级 LLM 路由配置。`tasks` 定义任务到 provider 的映射，`providers` 定义模型、OpenAI-compatible adapter、环境变量名和额外参数。当前全部 15 个任务统一路由到 `deepseek` provider，实际请求模型为 `deepseek-flash`（DeepSeek-V4.1-Flash，1M 上下文）。缺少环境变量或本地密钥时会进入 dry-run，不影响本地试运行。
- `configs\industry_playbook_llm_routes.json`: 行业 Playbook 专用路由文件（由 `industry-watch generate` 与行业机会 GUI 加载）。它与 `llm_routes.json` **共用同一个 `deepseek` provider 名**，因此两个文件可以任意互换加载而不会出现 provider 未注册错误。若要让 Playbook 单独走别的模型，请**同时**改这里的 `model_id` 与 provider 名，并同步 `llm_routes.json` 的 provider 名，否则 `load_llm_router` 会直接抛 `KeyError`（它不会回退到 `fallback_provider`）。
- `configs\llm_secrets.local.json`: 本地私有 LLM 密钥文件，已加入 `.gitignore`。GUI 配置页可写入该文件，系统只展示 `configured/dry-run`、来源和缺口，不回显 API Key。
- `control_mode`: 运行控制模式。当前默认 `signal_execution=full_auto`、`human_review_default=false`、`review_required_for=[]`、`parameter_apply=review_required`。含义是信号默认全自动放行，参数应用仍需要明确的一键应用动作。

当前默认 benchmark 候选为 `000001, 399300, 399001, 399006, 000905`。系统会按顺序选择第一个日线完整且不 stale 的代码；如果所有候选都不可用，doctor 会失败，evaluate 会 fail closed，不输出 BUY/STRONG_BUY。

`report.md` 和 Telegram dry-run 是人工阅读层：默认只展示前 20 条信号、池子前 20 个代码、blocked themes 前 20 个。完整信号仍保留在 `snapshot_*.json` 和 `signals.jsonl`，不会因为报告限量丢数据。

`evaluate` 会从 `themeflow.json` 的 `info_root` 自动解析事件证据。只要 cold-start 摘要里保留了 `event_ids/event_times`，信号的 `evidence_details` 就会尝试从 `info_root\signals`、`info_root\raw`、`info_root\rss_messages`、`info_root\telegram_messages` 回填事件标题、摘要、来源、时间和原始文件路径。

LLM 环境变量只在需要真实调用模型时配置。当前默认路由只检查 **`TRADE_DEEPSEEK_BASE_URL`** 和 **`DEEPSEEK_API_KEY`**（官方端点 `https://api.deepseek.com/v1`）；也可以在 GUI 配置页写入本地 `configs\llm_secrets.local.json`（当前密钥即来自该文件，`base_url_source`/`api_key_source` 会显示为 `local_secret`）。未配置时 `llm-check` 和手动复核会返回 dry-run 响应，`llm-auto-review` 会直接跳过且不写假复核账本。

> **变量名说明（2026-10-09 变更）**：base_url 的变量名由 `DEEPSEEK_BASE_URL` 改为 `TRADE_DEEPSEEK_BASE_URL`。原因是 `DEEPSEEK_BASE_URL` 被 DSH 的 `dsh-llm-deepseek` 适配器当作 **Anthropic Messages 根**（官方默认 `https://api.deepseek.com/anthropic`），而本系统是 **OpenAI 兼容协议**、需要 `https://api.deepseek.com/v1` —— 同一个变量名承载两个协议的取值，任一方改动都会打断另一方。旧键在 `configs\.env` 与 `llm_secrets.local.json` 中作为兼容保留，但**路由已不再读取它**。

`deepseek-flash`（DeepSeek-V4.1-Flash）默认开启 thinking 模式，`reasoning_content` 会先消耗 `max_completion_tokens`；provider 在未显式配置时会给足 8000 的上限，且当推理耗尽导致 `content` 为空时会抛 `CompletionTruncatedError` 让上层重试，而**不会**把 `reasoning_content` 当正文回填。如需调低推理开销，可在 provider 的 `extra` 里加 `"thinking": {"type": "disabled"}`（实测可将 completion_tokens 从 ~18 降到 1），但这会改变输出质量，建议先做对比评估。

## 首次运行

首次运行或需要刷新全量历史信息时，按下面顺序跑。

1. 环境检查

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli doctor `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --output C:\share\trade\themeflow\reports\daily\doctor.json
```

重点看：

- `ok` 是否为 `true`
- `universe.total_assets` 是否正常
- `optional_adapters` 里 TDX/Telegram/LLM 如果是 dry-run，不影响本地试运行

2. 全源数据质量审计

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli audit-all `
  --signals-root F:\share\trade_data\info\signals `
  --raw-root F:\share\trade_data\info\raw `
  --telegram-path F:\share\trade_data\info\telegram_messages\Financial_Express.json `
  --rss-root F:\share\trade_data\info\rss_messages `
  --start 2026-04-10 `
  --end 2026-06-15 `
  --output C:\share\trade\themeflow\reports\data_quality\cold_start_audit.json `
  --report-md C:\share\trade\themeflow\reports\data_quality\cold_start_audit.md `
  --regenerate-plan C:\share\trade\themeflow\reports\data_quality\regenerate_plan.json
```

重点看：

- `reports\data_quality\cold_start_audit.md`
- `cross_source_duplicate_messages`
- `outside_date_window_messages`
- `regenerate_plan.json` 里的缺口、重复、字段异常

3. 全量冷启动

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli cold-start-all `
  --signals-root F:\share\trade_data\info\signals `
  --raw-root F:\share\trade_data\info\raw `
  --telegram-path F:\share\trade_data\info\telegram_messages\Financial_Express.json `
  --rss-root F:\share\trade_data\info\rss_messages `
  --market-root F:\share\trade_data\market `
  --output C:\share\trade\themeflow\reports\cold_start\all_summary_deduped.json
```

这个文件较大。当前系统会在 cold-start 阶段合并 raw/rss/telegram 的跨源重复消息，避免把转载次数误判成催化次数。日常脚本会优先使用 `reports\cold_start\all_summary_deduped.json`，如果不存在才 fallback 到 `reports\cold_start\all_summary.json`。平时不用每天重跑，只有 raw/rss/telegram/signals 大幅更新、规则变更、或需要重建题材库时再跑。

## 每日运行

日常试运行优先用脚本，不要手敲长命令。

## 自动定时运行

自动计划配置文件：

```text
C:\share\trade\themeflow\configs\scheduler.json
```

默认计划：

- 盘前：交易日 `08:50` 运行 `scripts\pre_market.ps1`
- 盘中：交易日 `09:35`、`09:45`、`10:00`、`10:30`、`11:10`、`13:05`、`13:30`、`14:00`、`14:30`、`14:50` 运行 `scripts\intraday.ps1`
- 盘后：交易日 `15:40` 运行 `scripts\post_market.ps1`
- Telegram：每天 `00:00` 至 `23:30` 每 30 分钟运行 `scripts\telegram_fetch.ps1`，独立采集并分析已发布行业 Playbook。

Telegram 行业机会跟踪使用独立目录，不读取或覆盖其他系统：

```text
配置：C:\share\trade\themeflow\configs\telegram_fetch.local.ini
消息 spool：C:\share\trade\themeflow\data\telegram\messages
每频道状态：C:\share\trade\themeflow\data\telegram\last_run_info.json
独立 session：C:\share\trade\themeflow\data\telegram\session
```

抓取器按频道保存 `last_run_end_time` 和 `last_item_id`，频道消息采用按 ID 合并的 durable spool；单频道失败不会推进该频道 cursor，也不会覆盖既有消息。`data\telegram\last_run_info.json` 的 `schema_version` 为 `telegram_fetch_v2`。

手动安装或只更新 Telegram 任务：

```powershell
.\scripts\install_telegram_scheduler.ps1
```

手动执行一次采集和分析：

```powershell
.\scripts\telegram_fetch.ps1
```

如果 `industry-watch list` 没有 `active` 行业，采集仍会成功，但行业分析会返回 `processed_count=0`，这是正常状态。

安装到 Windows 计划任务：

```powershell
cd C:\share\trade\themeflow
.\scripts\install_scheduler.ps1
```

查看计划任务状态：

```powershell
.\scripts\scheduler_status.ps1
```

卸载计划任务：

```powershell
.\scripts\uninstall_scheduler.ps1
```

GUI 的“运行中心”和“系统状态”会读取同一份 `scheduler.json`，展示自动计划、时间、脚本路径、Windows 计划任务安装状态、任务状态、上次/下次运行时间和上次结果。安装/卸载计划任务属于系统级变更，不会在 GUI 启动时自动执行；需要人工确认后运行脚本。

## GUI 操作台

ThemeFlow 提供本地 Web GUI，用于盘前/盘中/盘后任务操作、信号查看、配置维护和开发日志记录。默认只监听本机地址：

```powershell
cd C:\share\trade\themeflow
.\scripts\gui.ps1
```

打开：

```text
http://127.0.0.1:8765
```

如果页面提示“前后端版本不一致，请重启 GUI”，说明浏览器已经读取到新版静态文件，但 8765 仍由旧 Python 后端进程占用。新版前端会先检查 `/api/version` 的 `signal_query_v1`、`refresh_revision_v1`、`panel_stale_status_v1` 和 `second_wave_materialized_v1` capability；不满足时会禁用刷新和筛选，避免新前端静默混用旧接口。处理方式是关闭旧 GUI 终端窗口，再从 `C:\share\trade\themeflow` 重新运行 `.\scripts\gui.ps1`。若只有某个面板请求失败或 source revision 不一致，该面板会明确标为“旧数据”，其余已验证数据仍可查看。

顶部“刷新”采用整轮 generation 和 source revision 校验：dashboard、轮动雷达、正式信号页、二波物化快照、人工复核、系统状态和当前题材详情先暂存，关键 revision 一致后才统一提交。首次不一致会自动重试一次；仍不一致时只保留相应面板的上次成功数据并显示 stale 提示。二波回测页的质量门槛仍随刷新请求一并发送；信号中心的“二波筛选”只重新读取后台物化快照，不在页面请求中现场重算。


### 二波筛选后台物化

二波筛选不再在点击“二波筛选”时读取数千个日线文件并现场重算。后台任务把结果原子写入：

- `data/runtime/second_wave/latest.json`：最后一次成功快照；
- `data/runtime/second_wave/refresh_status.json`：最近一次后台任务状态；
- `data/runtime/second_wave/cache.sqlite3`：按信号和上下文 revision 复用的标准化特征缓存。

GUI 的 `/api/signals?source=second_wave` 只读取快照、过滤和分页。页面会显示数据时间、生成时间、下一轮时间以及 fresh/delayed/stale 状态；后台失败时继续展示最后一次成功结果。

手动单次刷新：

```powershell
.\scripts\second_wave_refresh.ps1 -Once
```

或直接调用 CLI：

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli second-wave-refresh `
  --project-root C:\share\trade\themeflow `
  --config C:\share\trade\themeflow\configs\themeflow.json
```

`ThemeFlow-SecondWaveRefresh` Windows 任务在工作日 08:30 启动，脚本每 5 分钟检查一次，16:00 退出；输入 revision 未变化时快速 no-op。安装或更新任务：

```powershell
.\scripts\install_scheduler.ps1
```

也可以直接通过 CLI 启动：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli gui `
  --project-root C:\share\trade\themeflow `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --host 127.0.0.1 `
  --port 8765
```

当前 GUI 页面：

- 工作台：只展示今日决策信息，包括 Market Attention、benchmark、quote 可用性、信号摘要和待处理事项；有待复核信号时会提示人工复核负荷。
- 信号中心：上半区通过 `/api/signals` 对当前正式信号、二波筛选或题材发现做服务端全量去重、优先级筛选和分页，不再对 dashboard 截取的前 30/50 条做客户端筛选；页面显示筛选后数量、总量、当前范围和实际 daily/intraday source revision。二波来源读取 `data/runtime/second_wave/latest.json`，额外显示数据时间、生成时间、下一轮时间以及 fresh/delayed/stale；后台失败时保留最后一次成功快照。题材名、人工复核入口、候选信号池和热门题材雷达的业务含义不变。
- 人工复核：展示待复核队列、P0/P1 负荷、已复核数量和过期未处理数量。所有操作写入 `reports\daily\human_decisions.jsonl`，不会覆盖原始信号。
- 题材详情：展示概览、演进时间线、证据和股池。时间线会合并 signal、state transition、pool change 和 human decision，并显示北京时间、source path、source id、证据数量和 ranking features，用来观察题材从催化、资金确认、状态切换、卡位释放到人工判断的路径。概览页提供 `LLM 状态解释`，二次发酵/复燃相关题材会额外提供 `LLM 复燃复核`；复核结果写入 `reports\daily\llm_reviews.jsonl`，并结构化展示逻辑强度、催化有效性、资金确认、仓位风险、证据缺口、观察触发和人工核对项，不会改交易状态。
- 参数回测：提供 `开始回测` 按钮。运行时会扫描 `reports\daily` 和 `reports\intraday` 中的正式信号与候选信号，使用 `market_root` 自动补全 forward outcome，优先尝试 T+5；如果未来行情未到期导致完整样本为 0，则自动降到 T+3、T+1。随后生成 adaptive samples 并跑参数组合遍历。页面展示本轮任务状态、任务 ID、开始/结束时间、日志路径、可打开/下载产物、数据源审计、缺口、horizon 尝试记录、outcome 完整样本、可评分样本、特征完整度、legacy 旧格式兜底数量、20/10/5 日窗口得分、筛选瀑布、风险标记和参数摘要；任务完成后会自动刷新最新 recommendation。只有 `optimization_status=valid` 且 profile 无风险标记时，才支持一键写入 parameter registry。
- 板块二波专项回测：专门评估 `dormant`（沉寂）、`resurrection`（复燃）、`dormant_candidate`（沉寂候选）和 `fake_rebound`（假反弹）。合格 profile 应用到 `data\parameter_registry\strategies\second_wave` 后，会影响后续正式 `dormant -> resurrection` 判断；它不会回改历史 signals/state ledger，不覆盖普通 adaptive 参数，也不改变 `ignition`（点火）路径。
- 证据：按证据分组展示催化证据、资金证据、强度证据、扩散证据、卡位证据和反证据；证据明细会展开每条证据的 `evidence_id`、类型、来源信号、指标、`raw_payload` 和 `raw_signal`。新闻证据会展示可回溯的事件标题/摘要、来源和时间；强度证据会展示代码、区间涨跌、基准涨跌、超额和成交额，用于判断证据是否真实支撑当前状态。
- 股池：中文股池展示代码、股票名称、行业和概念，leader_pool 和 sector_equal_pool 分开展示。
- 运行中心：展示自动计划配置，并保留 `doctor`、`pre_market`、`intraday`、`post_market`、`adaptive_backtest`、`sync_store`、`llm_check`、`llm_auto_review` 八类白名单手动任务。所有会触发程序运行的按钮都会弹出确认框，确认内容包含用途、运行时机、产物和风险；任务记录和最新产物会列出日志、`report.md`、`signals.jsonl`、`snapshot*.json`、`intraday_quotes.json`、`recommendation.json`、`candidate_params.jsonl`、`adaptive_samples_T*.jsonl`、`data_audit.json`、`data\themeflow.db`、`llm_check_latest.json`、`llm_auto_review_latest.json` 等文件，并提供 `打开` 和 `下载`。`llm_auto_review` 会挑选高优先级、复燃/二次发酵和高评分题材；provider 未真实配置时只输出跳过状态，不写假复核。
- 系统状态：展示配置路径、market/info/reports 路径、benchmark、quote、最新日报、最新盘中产物、自动计划任务配置与安装状态、分级 LLM provider 状态。LLM 区会标出 provider/model、任务列表、configured/dry-run 和缺失环境变量。
- 配置：读取和保存 `configs\themeflow.json`，保存前自动写 `.bak` 备份，保存动作也需要确认；配置摘要会显示 LLM 路由路径、状态和非触发边界。配置页还提供独立的 `configs\llm_routes.json` JSON 编辑器，可保存分级 LLM 任务路由和 provider 配置，保存时同样生成 `.bak`。`LLM 本地密钥` 区可写入 Base URL 和 API Key 到 `configs\llm_secrets.local.json`，页面不会回显密钥。
- 开发日志：追加记录到 `docs\development_log.md`，方便后续持续迭代。
- 任务日志：后台任务输出写入 `reports\gui\tasks\*.log`。预览接口只允许项目根目录内的 `.md`、`.log`、`.json`、`.jsonl`，下载接口为 `/api/download?path=...`。

当前 GUI 是本地操作台，不是公网服务。不要把 `--host` 改成 `0.0.0.0` 暴露到网络，除非后续补上认证和权限控制。

### 盘前

```powershell
cd C:\share\trade\themeflow
.\scripts\pre_market.ps1
```

产物：

- `reports\daily\YYYY-MM-DD\doctor_pre_market.json`
- `reports\daily\YYYY-MM-DD\snapshot_pre_market.json`
- `reports\daily\YYYY-MM-DD\report.md`
- `reports\daily\YYYY-MM-DD\signals.jsonl`
- `reports\daily\YYYY-MM-DD\telegram_pre_market.jsonl`

先看 `report.md` 和 `signals.jsonl`。重点判断：

- Benchmark 是否为 `OK: True`；如果是 `OK: False`，系统会关闭 BUY/STRONG_BUY，这通常代表基准行情缺失或 stale
- `ranking_score` 是否足够高，且不是单纯因为泛题材热度被推上来
- `effective_score` 和 `historical_hit_rate` 是否来自真实历史样本；没有历史样本时系统会使用保守先验
- P0/P1 是否真的有资金确认
- P0 resurrection 是否同时满足历史有效性、筹码冷却、资金回流和注意力释放
- P2 是否提示拥挤、分歧、退潮
- P4/WATCH 是否过滤了 fake_rebound
- Market Attention 是否符合盘面主线
- `display_name` 是否把大板块和小板块拆清楚
- `evidence_details` 里的新闻标题、来源、股票涨跌和超额是否真的支撑信号

### 盘中

```powershell
cd C:\share\trade\themeflow
.\scripts\intraday.ps1
```

产物：

- `reports\intraday\YYYY-MM-DD\HH-mm\snapshot.json`
- `reports\intraday\YYYY-MM-DD\HH-mm\report.md`
- `reports\intraday\YYYY-MM-DD\HH-mm\signals.jsonl`
- `reports\intraday\YYYY-MM-DD\HH-mm\telegram.jsonl`
- `reports\intraday\YYYY-MM-DD\HH-mm\intraday_quotes.json`

默认计划覆盖 09:35 到 14:50 的十个盘中时点。脚本会自动从 `data\state\themes_current.json` 的活跃池子优先抽取报价代码，状态为空时再从 cold-start 摘要和概念/行业映射补充；默认 `--max-codes 0` 表示不截断，按安全 batch 获取全市场 quote。evaluate 随后同步最近 10 个交易日事件池、补充 cold-start 缺失的动态题材、计算盘中注意力增益和 P2/P4 discovery 提醒。试运行阶段重点查看 `event_memory`、`news_fetch`、`theme_discovery`、正式 signals 是否各自符合边界。

如需手动排查 quote 池，可先生成代码计划：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli quote-codes `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --input-summary C:\share\trade\themeflow\reports\cold_start\all_summary_deduped.json `
  --state-root C:\share\trade\themeflow\data\state `
  --output C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\quote_codes.json
```

`capital-snapshot` 也可以直接自动抽池子。它使用 `mootdx`，失败时回退 `pytdx`，两者不可用时会写入 unavailable 行，不会让主流程崩溃。GUI 的 quote 状态会汇总 `available_count/requested_count/unavailable_count`、`primary_failure_reason` 和 `failure_reasons`，例如直接显示 `mootdx/pytdx not installed`，避免需要展开几千行 raw quotes 才能定位问题。

运行时 Python 以项目 `.venv-runtime\Scripts\python.exe` 为优先级最高；`scripts\pre_market.ps1`、`scripts\intraday.ps1`、`scripts\post_market.ps1` 和 `scripts\gui.ps1` 只有在该 venv 不存在时才回退到 Hermes Python。实盘验证时应先确认 `pytdx`/`mootdx` 的 `__file__` 位于项目 venv。

#### 动态 TDX 服务器池

`pytdx` 不再只依赖 `themeflow\market\tdx_live.py` 的固定节点。ThemeFlow 会探测公开候选节点，以“双市场真实报价 + 日 K 线”作为全量健康条件，将最后成功的活动池原子发布到：

```text
data\runtime\tdx_server_pool.json
data\runtime\tdx_server_health.jsonl
```

盘中 `capital-snapshot --quote-provider pytdx` 会自动优先读取该活动池；多个 80 代码批次会按稳定顺序轮转首选服务器，单个服务器返回空报价、超时或断线时仍会立即尝试下一个节点。该机制使用每批短连接，不启动常驻行情服务，也不读取或修改 Qeyes 的连接池和配置。

手动运维命令：

```powershell
$Python = "C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe"
& $Python -m themeflow.cli tdx-server-refresh --mode full
& $Python -m themeflow.cli tdx-server-refresh --mode active
Get-Content C:\share\trade\themeflow\data\runtime\tdx_server_pool.json
```

安装调度后，工作日 `08:20` 会执行全量扫描，`09:20` 到 `15:20` 每小时复检活动池。扫描失败不会把最后成功的活动池覆盖为空；健康节点少于 3 个时状态标记为 `degraded`。如计划任务没有安装，可运行：

```powershell
C:\share\trade\themeflow\scripts\install_scheduler.ps1
```


```powershell
$Python = "C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe"
& $Python -m themeflow.cli capital-snapshot `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --input-summary C:\share\trade\themeflow\reports\cold_start\all_summary_deduped.json `
  --state-root C:\share\trade\themeflow\data\state `
  --batch-size 800 `
  --output C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\intraday_quotes.json
```

然后在 evaluate 时传入盘中资金快照和状态目录：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli evaluate `
  --phase intraday `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --input-summary C:\share\trade\themeflow\reports\cold_start\all_summary_deduped.json `
  --intraday-quotes-json C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\intraday_quotes.json `
  --state-root C:\share\trade\themeflow\data\state `
  --output C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\snapshot.json `
  --report-md C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\report.md `
  --signals-jsonl C:\share\trade\themeflow\reports\intraday\2026-06-16\10-30\signals.jsonl
```

状态持久化产物：
- `data\state\themes_current.json`：每个题材当前状态、leader_pool、core_pool、state_since
- `data\state\state_transitions.jsonl`：只记录真实状态变化，避免同一题材重复发 BUY
- `data\state\state_snapshots.jsonl`：每次评估的 point-in-time 摘要
- `data\state\pool_changes.jsonl`：只记录 leader/core/watch 池真实变化，用于后续判断资金是否持续加强、退潮或换龙头

同步到可查询 SQLite：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli sync-store `
  --project-root C:\share\trade\themeflow `
  --config C:\share\trade\themeflow\configs\themeflow.json
```

默认输出 `data\themeflow.db`，同步 `themes`、`evidence`、`signals`、`outcomes` 和 `human_decisions`。该命令只做本地持久化，不改变交易信号、状态或参数；GUI 运行中心的 `sync_store` 会触发同一条命令，并提供 `.db` 下载入口。

### 盘后

```powershell
cd C:\share\trade\themeflow
.\scripts\post_market.ps1
```

产物：

- `reports\daily\YYYY-MM-DD\outcomes_T1.jsonl`
- `reports\daily\YYYY-MM-DD\backtest_T1.json`

如果行情数据还没有未来 T+1 交易日，outcome 会写入 `data_status=insufficient_future_data`；`backtest` 和 `calibrate` 会跳过这些未到期样本，避免把数据边界误算成 0 收益或错误收紧参数。

## 手动单步运行

如果不用脚本，可以手动跑 evaluate：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli evaluate `
  --phase pre_market `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --input-summary C:\share\trade\themeflow\reports\cold_start\all_summary_deduped.json `
  --output C:\share\trade\themeflow\reports\daily\snapshot_pre_market.json `
  --report-md C:\share\trade\themeflow\reports\daily\report.md `
  --telegram-dry-run-output C:\share\trade\themeflow\reports\daily\telegram.jsonl `
  --signals-jsonl C:\share\trade\themeflow\reports\daily\signals.jsonl
```

回放 outcome：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli replay-outcomes `
  --signals C:\share\trade\themeflow\reports\daily\signals.jsonl `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --output C:\share\trade\themeflow\reports\daily\outcomes_T1.jsonl `
  --horizon-days 1
```

回测汇总：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli backtest `
  --outcomes C:\share\trade\themeflow\reports\daily\outcomes_T1.jsonl `
  --output C:\share\trade\themeflow\reports\daily\backtest_T1.json
```

参数校准，结果只生成 pending 建议，需要人工审批：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli calibrate `
  --outcomes C:\share\trade\themeflow\reports\daily\outcomes_T1.jsonl `
  --params C:\share\trade\themeflow\configs\themeflow.json `
  --output C:\share\trade\themeflow\reports\daily\calibration.json `
  --registry-root C:\share\trade\themeflow\data\parameter_registry
```

### 近期自适应回测和一键应用

GUI 使用方式：打开“参数回测”页面，点击 `开始回测` 并在确认框中确认。页面会直接显示本轮回测的排队/运行/成功/失败状态、任务 ID、开始/结束时间、日志路径和可打开/下载的产物；任务完成后会自动刷新最新 recommendation，也可以点击 `刷新结果` 手动读取。系统会先做数据准备和缺口审计：

- 扫描 `reports\daily\*\signals.jsonl` 和 `reports\intraday\*\*\signals.jsonl`。
- 同时读取 `snapshot_pre_market.json` / `snapshot.json` 中的 `signal_candidates`，避免只回测已经发出的少量信号。
- 写出 `source_signals_T*.jsonl`。
- 使用配置里的 `market_root` 和 benchmark policy 自动生成 `outcomes_T*.jsonl`。默认先尝试 T+5，若完整样本为 0 会自动尝试 T+3 和 T+1。
- 将 signal/candidate 字段与 outcome 字段合并为 `adaptive_samples_T*.jsonl`。
- 写出 `data_audit.json`，记录数据源、扫描信号数、outcome 数、完整样本数、可评分样本数、原生特征完整数、旧格式兜底数、缺口、质量提示、是否可回测和是否可优化。
- 如果未来行情未到期，会标记 `insufficient_future_data`，不当失败样本参与评分；如果 T+5/T+3/T+1 都没有完整样本，回测会停止并在页面展示阻断缺口。
- 如果只有 outcome 完整、但缺少 `ranking_score`、`ranking_features.leader_rs` 或 `ranking_features.breadth`，系统不会把样本直接当成可优化样本。旧格式 P0/P1/P2 且带有 `leader_pool` 或 `sector_equal_pool` 的信号会被打上 `feature_quality=legacy`、`legacy_feature_fallback=true`，用保守基线分数参与近期诊断；页面会明确展示 legacy 数量，不能把它误读成原生特征完整。若本轮可评分样本全部来自 legacy 兜底，profile 会标记 `legacy_only_scoring_samples` 并禁用一键应用。
- 每个窗口会写出 `filter_waterfall`，展示输入行、outcome 完整行、窗口内行、阈值后行、最终信号数，以及 `leader_rs`、`breadth`、`effective_score`、`historical_hit_rate`、`chip_cooling`、`priority_watch`、`daily_cap` 等过滤原因。
- 如果所有参数组合都没有最终信号，或所有候选得分为 0，`recommendation.json` 会标记 `optimization_status=invalid_for_optimization` 和 `optimization_blockers`；GUI 会显示“本轮无法产生有效参数推荐”，并禁用一键应用。

CLI 一键准备并回测：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli adaptive-backtest-auto `
  --project-root C:\share\trade\themeflow `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --horizon-days 5
```

自动回测输出目录为 `reports\backtest\adaptive\adaptive_YYYYMMDD_HHMMSS`，包含：

- `source_signals_T*.jsonl`
- `outcomes_T*.jsonl`
- `adaptive_samples_T*.jsonl`
- `data_audit.json`
- `recommendation.json`
- `candidate_params.jsonl`

`data_audit.json` 的关键字段：

- `complete_samples_count` / `outcome_complete_count`：forward outcome 完整的样本数。
- `usable_samples_count`：同时具备完整 outcome、可交易股池和必要评分特征的样本数。
- `feature_complete_count`：原生信号字段已经满足评分要求的样本数。
- `legacy_feature_fallback_count`：旧格式信号通过保守兜底补齐评分输入的样本数。
- `can_run_backtest`：是否有完整 outcome，可做基础回测审计。
- `can_optimize_parameters`：是否有可评分样本，可做参数组合优化。
- `quality_warnings`：例如 `legacy_feature_fallback`、`no_scoring_samples`、`feature_missing`。

`recommendation.json` 的关键字段：

- `optimization_status`：`valid` 或 `invalid_for_optimization`。
- `optimization_blockers`：阻断原因，例如 `no_scoring_samples`、`all_candidates_zero`、`all_scores_zero`。
- `scoring_rows_count` / `valid_candidate_count`：可评分样本和有效参数候选数量。
- `profiles.*.window_scores.*.filter_waterfall`：20/10/5 日窗口的筛选瀑布。

`adaptive-backtest` 仍保留为底层命令，用于对已经准备好的候选参数样本做全量遍历。输入是候选/信号 outcome 样本 JSONL，建议尽量包含完整字段：

- `triggered_at`
- `theme_id`
- `signal_id`
- `ranking_score`
- `effective_score`
- `historical_hit_rate`
- `ranking_features.leader_rs`
- `ranking_features.breadth`
- `ranking_features.chip_cooling`
- `excess_return_leader`
- `excess_return_sector`
- `max_drawdown`
- `hit`
- `data_status`

运行：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli adaptive-backtest `
  --samples C:\share\trade\themeflow\reports\daily\adaptive_samples.jsonl `
  --output-dir C:\share\trade\themeflow\reports\backtest\adaptive\2026-06-19
```

输出：

- `recommendation.json`：多 profile 推荐参数、20/10/5 日窗口得分、筛选瀑布、优化状态、风险标记、top candidates
- `candidate_params.jsonl`：所有遍历过的参数组合、窗口评分、筛选瀑布和 penalty

一键应用某个 profile：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli apply-adaptive-profile `
  --recommendation C:\share\trade\themeflow\reports\backtest\adaptive\2026-06-19\recommendation.json `
  --profile best_adaptive `
  --registry-root C:\share\trade\themeflow\data\parameter_registry `
  --operator lisol `
  --reason "应用近期自适应回测综合最优参数"
```

应用会写入：

- `data\parameter_registry\versions\params_*.json`
- `data\parameter_registry\active.json`
- `data\parameter_registry\current.json`
- `data\parameter_registry\history.jsonl`

每个版本都会记录 `source_backtest_run_id`、`profile_name`、`adaptive_score`、`risk_flags` 和 `previous_active_parameters`，便于后续参数版本与信号/outcome 归因。

## 人工标注

试运行阶段，人工标注比继续堆功能更重要。优先在 GUI 的“人工复核”页面处理信号：选择确认、否决、降级、升级、补证据、强制观察等动作，填写理由、信心和仓位提示后写入 `HumanDecision`。

LLM 复核是人工标注的辅助层，不是交易触发器。建议在以下场景使用题材详情里的 LLM 按钮或运行中心的 `LLM 自动复核`：证据很多但结论不清楚、二次发酵/复燃需要挑战旧逻辑、信号被更强主线卡位后需要解释为什么暂不执行、人工复核前需要一份核对清单。复核结果写入 `reports\daily\llm_reviews.jsonl`，字段包含 `task`、`source_signal_id`、`prompt_summary`、`response`、`structured` 和 `can_trigger_state=false`。其中 `structured` 固定为 `llm_review_v1`，用于后续统计 LLM 建议是否提升收益。

如果需要脚本化或离线记录，也可以用 `human-record`：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli human-record `
  --ledger C:\share\trade\themeflow\reports\daily\human_decisions.jsonl `
  --action approve_signal `
  --theme-id theme_xxx `
  --signal-id sig_xxx `
  --reason "资金确认，主线未被卡位" `
  --operator lisol `
  --confidence 0.8
```

常用 `--action`：

- `approve_signal`
- `reject_signal`
- `downgrade_priority`
- `upgrade_priority`
- `mark_false_positive`
- `mark_missed_opportunity`
- `add_evidence`
- `force_watch`

## 试运行看什么

每天至少记录这几类问题：

- P0/P1 是不是太少、太晚、太噪
- BUY 是否真的满足 leader、RS、breadth、attention 四类确认
- P2 是否能提前提示拥挤、分歧、退潮
- fake_rebound 是否过滤掉旧逻辑反复炒作但资金不认的题材
- Market Attention 的 `leading_themes` 和 `blocked_themes` 是否符合盘面
- 相同题材是否重复出现，重复是否来自跨源消息或 storyline 合并不足

## 关键产物

- 去重版冷启动摘要：`reports\cold_start\all_summary_deduped.json`
- 旧版冷启动摘要：`reports\cold_start\all_summary.json`
- 数据质量报告：`reports\data_quality\cold_start_audit.md`
- 再生成计划：`reports\data_quality\regenerate_plan.json`
- 每日信号：`reports\daily\YYYY-MM-DD\signals.jsonl`
- 每日报告：`reports\daily\YYYY-MM-DD\report.md`
- 盘中报告：`reports\intraday\YYYY-MM-DD\HH-mm\report.md`
- Outcome：`reports\daily\YYYY-MM-DD\outcomes_T1.jsonl`
- 回测：`reports\daily\YYYY-MM-DD\backtest_T1.json`
- 参数建议：`reports\daily\YYYY-MM-DD\calibration.json`

## 历史回填

用于重建 Theme Memory、历史 outcome、题材候选和 effective_score 报告。当前 Telegram 源 `@Financial_Express` 已验证可取历史最早到 2026-03-15；2026-02-01 到 2026-02-03 探针返回 0 条，因此 2 月 MLCC 第一波不能靠这个源复原。

1. 本地 signals 回填 memory/outcome：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli backfill-local-memory `
  --signals-root F:\share\trade_data\info\signals `
  --market-root F:\share\trade_data\market `
  --memory-root C:\share\trade\themeflow\data\memory `
  --start 2026-04-10 `
  --end 2026-06-16 `
  --benchmark-code 000905 `
  --horizons 1,3,5,10 `
  --output C:\share\trade\themeflow\reports\backfill\local_memory_2026-04-10_2026-06-16.json
```

2. Telegram 历史抓取支持分块和 partial 落盘：

```powershell
& 'C:\share\trade\themeflow\.venv-telegram\Scripts\python.exe' -m themeflow.cli telegram-history-probe `
  --config C:\share\trade\hyty\tools\config.ini `
  --channel '@Financial_Express' `
  --session-base C:\share\trade\themeflow\data\telegram_session\themeflow_backfill `
  --copy-session-from F:\share\trade_data\info\telegram_session\my_session.session `
  --start '2026-01-01 00:00:00' `
  --end '2026-04-11 23:59:59' `
  --chunk-days 3 `
  --output C:\share\trade\themeflow\data\backfill\telegram_history_2026-01-01_2026-04-11.json `
  --report C:\share\trade\themeflow\reports\backfill\telegram_history_2026-01-01_2026-04-11.json
```

3. 生成全市场候选题材：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli backfill-candidates `
  --message-path C:\share\trade\themeflow\data\backfill\telegram_history_2026-01-01_2026-04-11.json `
  --message-path C:\share\trade\themeflow\data\backfill\telegram_probe_2026-04-12.json `
  --message-path F:\share\trade_data\info\telegram_messages\Financial_Express.json `
  --signals-root F:\share\trade_data\info\signals `
  --market-root F:\share\trade_data\market `
  --start 2026-01-01 `
  --end 2026-06-16 `
  --top-n 200 `
  --output C:\share\trade\themeflow\reports\backfill\key_theme_candidates_2026-01-01_2026-06-16.json
```

4. 生成最终历史回填报告：

```powershell
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -m themeflow.cli historical-backfill-report `
  --candidates C:\share\trade\themeflow\reports\backfill\key_theme_candidates_2026-01-01_2026-06-16.json `
  --effectiveness-history C:\share\trade\themeflow\data\memory\effectiveness_history.jsonl `
  --source-report C:\share\trade\themeflow\reports\backfill\telegram_probe_2026-02-01_2026-02-03.json `
  --source-report C:\share\trade\themeflow\reports\backfill\telegram_history_2026-01-01_2026-04-11.json `
  --source-report C:\share\trade\themeflow\reports\backfill\telegram_probe_2026-04-12.json `
  --local-report C:\share\trade\themeflow\reports\backfill\local_memory_2026-04-10_2026-06-16.json `
  --start 2026-01-01 `
  --end 2026-06-16 `
  --output-json C:\share\trade\themeflow\reports\backfill\historical_backfill_summary_2026-06-16.json `
  --output-md C:\share\trade\themeflow\reports\backfill\historical_backfill_summary_2026-06-16.md
```

## 测试

```powershell
cd C:\share\trade\themeflow
& 'D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe' -B -m unittest discover -s tests -v
```

当前完整测试应为 `207 tests OK`。

## 不变量

- 不改 `C:\share\trade\catalyst`
- 不写 `F:\share\trade_data`
- LLM 不能单独触发交易状态
- BUY 必须有资金确认
- 人工干预必须入账
- 参数校准只生成建议，不静默覆盖交易参数
- 历史报告和 ledger 只增不改
