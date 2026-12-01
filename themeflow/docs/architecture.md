# ThemeFlow Architecture

本文档说明 ThemeFlow 的系统设计思想、模块边界、数据流和持久化策略。实现必须服务于赚钱目标，而不是服务于新闻摘要本身。

## 1. 系统定位

ThemeFlow 是全市场题材生命周期和事件驱动交易信号系统。它的输入是多源信息、行情、资金和人工判断；输出是结构化信号、状态账本、资金证据、人工决策和 outcome 样本。

核心假设：

- 新闻本身不产生收益，新闻只有在资金确认后才可能成为交易机会。
- 同一题材会经历多次波段，第一次催化未必是最佳买点。
- 市场存在注意力卡位。一个逻辑正确的题材，在更强主线抽血时也可能失败。
- 真正重要的是状态切换：`seedling -> ignition`、`main_wave -> divergence`、`dormant -> resurrection`。
- 系统必须有记忆，否则无法区分旧闻重复、边际加强和真正复活。

## 2. 总体架构

```text
Source Data
  signals / raw / telegram / rss
  Qeyes daily bars / sector map / stock universe
  TDX realtime quote
        |
        v
Ingest And Cold Start
  data quality audit
  message normalization
  event extraction
  storyline/actionable storyline
        |
        v
Theme Layer
  Theme
  Thesis
  ResurrectionProfile
  ThemeMemory
  DriverEffectiveness
        |
        v
Market Evidence
  benchmark guard
  tradable manifest
  leader selection
  relative strength
  breadth
  intraday capital
        |
        v
Attention And Lifecycle
  MarketAttentionRouter
  LifecycleEngine
  state transitions
        |
        v
Signal Layer
  signal emitter
  ranking score
  P0/P1/P2 caps
  WATCH demotion
        |
        v
Persistence And Feedback
  themes_current.json
  state_transitions.jsonl
  state_snapshots.jsonl
  pool_changes.jsonl
  signals.jsonl
  outcomes.jsonl
  backtest/calibration
```

## 2.1 盘中事件记忆与题材发现主链

2026-07-11 起，盘中主链不再把固定 cold-start 摘要当作唯一资讯和题材来源。正式数据流为：

```text
已有 cold-start / state 题材
+ 最近 10 个交易日事件记忆
+ 当前全市场 quote
        |
        v
恢复持久状态 -> 构建市场证据 -> 事件关联 -> Market Attention
        |
        +-> 正式生命周期/second-wave（只处理原有正式题材）
        |
        +-> Theme Discovery（可包含 event_theme_* 动态题材）
                |
                +-> new_theme / second_wave / first_wave_continuation
                +-> event_capital_resonance / capital_only / event_only
                +-> P2/P4 WATCH reminder
```

边界要求：

- `event_theme_*` 是动态发现候选，不写入正式生命周期状态账本，不触发正式 BUY，不修改 second-wave active profile。
- 原有正式题材先恢复 `ThemeStateStore`，再构建证据；新 quote 更新出的 core/leader pool 优先于旧 state 中的旧池。
- 事件池按 `as_of` 过滤未来消息，历史回放使用消息观察时间；实时补抓消息另外记录 `first_seen_at`，防止回看时提前使用。
- 快速上涨只触发全局新闻时间缺口检查，不为每个题材分别抓取。
- 新闻补抓失败只形成健康告警，不阻断 quote、attention、正式信号和 discovery 计算。

新增持久化：

```text
data/event_memory/events.json
data/event_memory/status.json
data/event_memory/live_messages.jsonl
data/event_memory/fetch_watermarks.json
data/theme_discovery/capital_persistence.json
```

其中 `capital_persistence.json` 只记录题材发现层的纯资金连续性，不替代 `data/state/themes_current.json`。
## 3. 模块边界

### 3.1 Ingest

职责：

- 读取 signals/raw/telegram/rss。
- 统一消息字段。
- 做跨源去重。
- 生成 cold start summary。
- 输出 storylines、themes、actionable_storylines。

实现位置：

- `themeflow\ingest\messages.py`
- `themeflow\ingest\cold_start.py`
- `themeflow\ingest\full_import.py`
- `themeflow\ingest\data_quality.py`

当前边界：

- 已具备多源导入和数据审计。
- 事件原子化仍偏轻量，尚未形成完整 Message/Event/Storyline 数据库。
- 语义 embedding 聚类尚未接入。

### 3.2 Market

职责：

- 读取 Qeyes 日线行情和概念/行业映射。
- 构建可交易资产 manifest。
- 选择有效 benchmark。
- 计算 RS、breadth、leader。
- 生成盘中 quote 池和资金快照。

实现位置：

- `themeflow\market\qeyes_reader.py`
- `themeflow\market\sector_map.py`
- `themeflow\market\quality.py`
- `themeflow\market\benchmark.py`
- `themeflow\market\capital.py`
- `themeflow\market\capital_snapshot.py`
- `themeflow\market\quote_pool.py`
- `themeflow\market\tdx_live.py`

重要原则：

- 只读 `F:\share\trade_data`。
- benchmark 不可信时 fail closed，不允许靠新闻输出 BUY。
- `big_table.csv` 只有映射价值，不能单独证明可交易。
- 盘中 quote 获取失败时写 unavailable 行，流程继续，但不会伪造资金确认。

### 3.3 Evaluator

职责：

- 把 summary 转为 Theme 和 Evidence。
- 用市场证据补充 leader、RS、breadth、intraday capital。
- 构造 attention snapshot。
- 执行 lifecycle 状态转换。

实现位置：

- `themeflow\evaluator\summary.py`
- `themeflow\evaluator\market_evidence.py`
- `themeflow\evaluator\attention.py`
- `themeflow\evaluator\pipeline.py`

关键边界：

- LLM evidence 可以解释，但不能独立触发状态。
- BUY 类状态必须有资金和扩散证据。
- state persistence 在 CLI 层接入，不嵌入 evaluator 内部，方便重放和测试。

### 3.4 Lifecycle

职责：

- 根据证据和 attention 判断状态转换。
- 生成 StateTransition。
- 统一 failure_condition 和 expected_horizon。

实现位置：

- `themeflow\lifecycle\engine.py`

状态机原则：

- `seedling/watching -> ignition` 需要 news、leader、relative_strength、breadth。
- `seedling/watching -> ignition` 仍由生命周期状态机自身管理，暂不纳入 second-wave active profile 参数化；这条路径代表首次启动，不属于题材二波优化范围。
- `dormant -> resurrection` 由生命周期状态机识别候选状态，再委托 `SecondWaveDecisionEngine` 使用当前合格的 second-wave active profile 判断是否复燃。active profile 参数可影响沉寂天数、筹码冷却、有效性、扩散、龙头反馈、注意力阻断模式等二波门槛。
- `dormant -> fake_rebound` 和 `dormant_candidate` 归入二波决策分类，用于解释旧闻重提、资金不认或接近但未达标的沉寂题材。
- crowded/divergence/fading 用于卖点或风险提示。

second-wave active profile 的边界：

- 只有写入 `data\parameter_registry\strategies\second_wave\active.json` 且通过信封与质量审计的 profile，才会影响后续正式 `dormant -> resurrection` 判断。
- 旧裸参数、低召回、样本过少或交易次数过少的 profile 会被拒绝加载，正式系统回退 `legacy_lifecycle` 默认值。
- sentiment shadow / Phase 1.5 / LLM 预复核输出只作为研究或人工复核材料，不能进入正式复燃参数读取路径。
- active profile 不回改历史 state ledger，不覆盖普通 adaptive 参数，也不改变 `ignition` 点火规则。

### 3.5 Signal

职责：

- 把状态转换转为交易信号。
- 填充 why_now、failure_condition、leader_pool、sector_equal_pool。
- 计算 ranking_score。
- 控制 P0/P1/P2 稀缺性。

实现位置：

- `themeflow\signals\emitter.py`
- `themeflow\signals\ranker.py`

排序理念：

- P0/P1 不能泛滥。
- 没有排名优势的候选降级为 WATCH，而不是丢弃。
- 泛题材惩罚用于降低“芯片/人工智能/机器人”等过宽题材的虚高排名。

### 3.6 State

职责：

- 加载上一轮题材状态。
- 在 evaluate 前把持久化状态应用到当前 Theme。
- 在 evaluate 后写当前状态、状态迁移、快照和池子变化。

实现位置：

- `themeflow\state\store.py`

产物：

- `data\state\themes_current.json`
- `data\state\state_transitions.jsonl`
- `data\state\state_snapshots.jsonl`
- `data\state\pool_changes.jsonl`

意义：

- 防止同一题材每次从 cold summary 重新 seedling 而重复 BUY。
- 支持盘中持续跟踪。
- 支持资金是否持续加强、退潮、换龙头的后续分析。

### 3.7 Memory And Effectiveness

职责：

- 记录 catalyst、transition、outcome。
- 根据历史同类样本计算 effective_score。
- 生成历史候选和回填报告。

实现位置：

- `themeflow\memory\store.py`
- `themeflow\effectiveness\engine.py`
- `themeflow\backfill\local.py`
- `themeflow\backfill\candidates.py`
- `themeflow\backfill\report.py`

当前数据状态：

- 本地 signals 回填区间：2026-04-10 到 2026-06-16。
- local events/outcomes：80267 / 81968。
- effectiveness rows：81968。
- Telegram 可取历史最早到 2026-03-15，2 月 MLCC 第一波当前无法靠该源复原。

### 3.8 Human And LLM

职责：

- HumanDecision 记录人工确认、否决、升级、降级、补证据。
- LLMRouter 做任务路由和 dry-run/provider 抽象。
- LLM 作为高价值推理/复核层，负责状态解释、二次发酵复核、逻辑质疑、股池建议和人工简报。
- LLM review/evidence 进入 append-only 账本，但不直接触发交易状态、信号优先级或 BUY/P0/P1。

实现位置：

- `themeflow\human\control.py`
- `themeflow\llm\router.py`
- `themeflow\llm\evidence.py`
- `configs\llm_routes.json`
- `reports\daily\llm_reviews.jsonl`

当前边界：

- 人工工作流已有 GUI 复核中心和 CLI ledger 两个入口，统一写入 HumanDecision append-only ledger。
- 人工复核当前是控制模式开关，默认 `full_auto`；信号不再默认等待人工确认，人工决策主要用于覆盖、标注和后续收益归因。
- Telegram 仍是 dry-run。
- LLM 路由已配置；当前默认各级任务统一使用 Codex 5.5 provider，实际请求模型为 `gpt-5.5`，GUI 系统状态会展示 provider/model、任务路由、configured/dry-run 和缺失环境变量。
- `/api/llm-config` 负责读取和保存 `configs\llm_routes.json`，保存时生成 `.bak`，用于 GUI 分级 LLM 配置。
- `configs\llm_secrets.local.json` 是本地私有 provider 密钥文件，已加入 `.gitignore`；LLM router 会合并进程环境变量和该文件，环境变量优先。GUI 可保存该文件，但不回显密钥。
- `/api/llm-review` 可在题材详情中写入 `llm_reviews.jsonl`，字段包含 task、source_signal_id、prompt_summary、response、structured 和 `can_trigger_state=false`。
- `llm-auto-review` 会挑选 P0/P1、复燃/二次发酵和高评分题材做结构化复核；未配置真实 provider 时 fail closed，只输出 `provider_not_configured`，不写假账本。
- `llm-pre-review` 是人工复核增强，不是新的交易决策入口。它从人工复核队列生成 `review_kind=human_pre_review`、`schema_version=human_pre_review_v1` 的预复核记录，包含客观事实、可选外部新闻、正反方、汇总结论、数据缺口和人工核对清单。
- 人工复核预复核支持 Codex、GLM、DeepSeek 动态路由；`external_news_agent_enabled=false` 时跳过外部新闻 agent，不调用 `human_pre_review_news`。所有预复核记录必须保持 `can_trigger_state=false`，不能进入状态机、正式信号、二波筛选参数或参数应用链路。
- 真实生产调用不是状态决策前置条件；市场资金证据和人类复核仍是状态/交易边界。

### 3.9 Local GUI

职责：

- 提供本地 B/S 操作台，承载工作台、信号中心、轮动雷达、题材详情、参数回测、运行中心、系统状态、配置和开发日志。
- 提供轮动雷达页：`/api/market-radar` 汇总 Market Attention、正式交易信号、支线反馈候选、历史雷达状态和生命周期状态。支线反馈候选作为旁路观察层，从完整题材排名中独立取前 7，不要求先进入热门前 30，也不直接改变 P0/P1/P2 放行。
- 轮动雷达页支持题材点击跳转到详情；市场热度卡片同时展示雷达层状态和生命周期层状态的变更日期、依据和前后状态。雷达层变更会回扫历史快照，只记录最近一次不同状态切换，避免同状态 `释放 -> 释放` 被误读成新变化。
- 信号中心通过 `/api/signals` 提供 `official`、`discovery`、`second_wave` 三个来源，先在服务端对完整当前源去重和优先级筛选，再分页返回；dashboard 只保留工作台预览，不再充当信号中心筛选数据源。
- 二波来源不在 GET 请求内加载状态/effectiveness/数千行情文件重算，而是读取 `data\runtime\second_wave\latest.json` 物化快照；`cache.sqlite3` 复用标准化行，`refresh_status.json` 记录最近后台状态，失败不覆盖最后成功快照。
- `second-wave-refresh` 和 `scripts\second_wave_refresh.ps1` 在工作日 08:30–16:00 每 5 分钟检查输入 fingerprint；正式信号 source、active 参数、状态、effectiveness、配置或相关行情 revision 变化时才重算，发布前再次校验 source identity。
- 顶部刷新采用 generation、latest-request-wins 和 source revision 两阶段提交；signal/radar/review/status/theme detail/second-wave 不一致时自动重试一次，仍不一致的面板保留 last-good 数据并标记 stale。
- 质量门槛输入使用 debounce、AbortController 和 request id；任务轮询与全局刷新互斥，旧任务响应不能覆盖新一轮页面状态。
- 提供参数回测页，触发 adaptive backtest 自动准备、数据缺口审计、多 profile 推荐，并允许对可应用 profile 一键写入 parameter registry。参数回测页自身展示任务状态、任务 ID、开始/结束时间、日志路径、产物链接、outcome 完整样本、可评分样本、旧格式兜底数量和筛选瀑布；任务成功后自动刷新最新 recommendation，运行中心只作为全局任务视图。
- 提供二波专项回测页，触发 `second-wave-backtest`，展示数据覆盖审计、历史补齐结论、参数组合、收益指标、交易次数、交易流水、profile 卡片、按候选 `params_hash` 应用和“应用并筛选当前行情”。二波参数写入 `data\parameter_registry\strategies\second_wave`，与普通 adaptive 参数隔离。
- 提供数据质量守护：读取最新日报时会跳过不可解析快照和不可能未来日期污染产物，并把跳过原因暴露给页面，避免旧坏产物覆盖有效信号。
- 提供状态库同步任务：`sync_store` 调用 CLI `sync-store`，将 reports 同步到 `data\themeflow.db`，并把 `.db` 作为可下载产物。
- 运行中心和系统状态会读取同一份 scheduler 配置，并合并 Windows Task Scheduler 的安装状态、任务状态、上次/下次运行时间和上次结果，区分“自动计划已配置”和“系统计划任务已安装”。
- 在触发 `doctor`、`pre_market`、`intraday`、`post_market` 前展示用途、时机、产物和风险，并要求确认。
- 在触发 `llm_check` 前同样展示确认框，用于检查 LLM 路由和 provider dry-run/真实连接状态。
- 在触发 `llm_auto_review` 前要求确认，因为它可能向外部 LLM provider 发送题材证据摘要；默认自动计划不会隐式外发数据。
- 在人工复核页提供 `LLM 预复核` 操作，通过 `llm_pre_review` 任务为当前复核队列生成非触发辅助判断；复核队列行内展示结论、置信度、正反方、外部新闻状态、数据缺口和人工核对项，最终确认仍由 `/api/human-decisions` 写入 HumanDecision。
- 自动计划包含 `ThemeFlow-LLMPreReview`，默认交易日 `09:05`、`15:55` 执行 `scripts\llm_pre_review.ps1`，输出 `reports\gui\llm_pre_review_latest.json` 并追加 LLM 复核账本；系统状态合并其安装状态。
- 将运行任务日志写入 `reports\gui\tasks\*.log`，并把当前会话任务产物与磁盘最新产物统一索引为可打开、可下载的 artifact。
- 提供人工复核中心，展示待复核信号、P0/P1 负荷、已复核数量和过期未处理数量，并把确认、否决、降级、升级、补证据、强制观察写入 HumanDecision。
- 在题材详情里展示演进时间线、证据分组、证据明细和中文股池，支持人工判断证据是否真实支撑状态转换。
- 在题材详情里提供 LLM 状态解释和二次发酵/复燃复核入口，并展示历史 LLM 复核记录。
- 前端启动先校验 `/api/version` 的 `signal_query_v1`、`refresh_revision_v1`、`panel_stale_status_v1`、`second_wave_materialized_v1`；静态资源使用 `no-cache`，API 使用 `no-store`，旧 Python 进程不能再与新前端静默混用。

实现位置：

- `themeflow\gui\service.py`
- `themeflow\gui\server.py`
- `themeflow\gui\static\index.html`
- `themeflow\gui\static\app.js`
- `themeflow\gui\static\gui_state.js`
- `themeflow\second_wave\materialized.py`
- `scripts\second_wave_refresh.ps1`
- `themeflow\gui\static\style.css`

关键边界：

- GUI 只监听本机地址，定位为本地操作台，不是公网服务。
- 当前正式 `signals.jsonl` 使用临时文件、fsync 和 `os.replace` 原子写入；GUI 当前源严格解析并在读取前后校验 size/mtime，坏行或读取中变化时 fail closed。
- 二波物化快照是派生读模型，不替代正式 signals/state/effectiveness JSON/JSONL 事实账本，也不参与绕过 `SecondWaveDecisionEngine` 的交易放行。
- `/api/report` 只允许预览项目根目录内的 `.md`、`.log`、`.json`、`.jsonl`；`/api/download` 额外允许下载本地 SQLite `.db` 产物。
- 证据明细展示 `raw_payload` 和 `raw_signal`，但不改变原始账本；人工修改仍必须写入 HumanDecision 或后续专门 ledger。
- `/api/human-decisions` 只追加人工判断，不回写或删除原始信号；`/api/review-queue` 是当前信号与 HumanDecision 的视图层聚合。
- `/api/llm-review` 只追加 LLM 复核，不回写或删除原始信号；LLM 响应必须标记 `can_trigger_state=false`。
- `llm-pre-review` 和 GUI `llm_pre_review` 只追加人工复核辅助账本；即使汇总结论为“建议确认”，也只能作为人工最终确认的参考，不能自动确认、升级、降级、触发生命周期状态或应用参数。
- `/api/llm-config` 只允许保存 LLM 路由 JSON，不会触发模型调用或交易状态变化。
- `adaptive_backtest` 任务会读取报告中的正式信号和候选信号，自动补全 forward outcome 并写出 `data_audit.json`；市场日线缺失、未来数据未到期或 benchmark 无效必须显式记录，不能伪造成完整样本。
- 参数回测必须区分 `can_run_backtest` 和 `can_optimize_parameters`：前者只说明有完整 outcome，后者要求样本具备评分特征。若所有候选组合全 0 或没有可评分样本，GUI 和后端都必须阻止一键应用。
- 旧格式信号的 legacy 兜底只能作为过渡诊断能力，必须在审计和 GUI 中显式标记，不能与原生 `ranking_features` 混同。
- 最新产物索引是便捷入口，不替代长期任务历史数据库；长期审计仍以 report、JSONL 和 state ledger 为准。

## 4. 数据持久化策略

当前采用 JSON/JSONL 为 append-only 主账本，SQLite 已作为本地查询库落地；DuckDB 保留为后续大规模分析演进边界。

原因：

- 系统仍处于试运行和校准阶段。
- JSONL 易于审计、追加、人工排查。
- point-in-time 和 append-only 比查询性能更重要。

后续需要转向 domain tables 的部分：

- messages/events/storylines。
- theme state history。
- evidence ledger。
- outcomes and calibration samples。
- human decisions。

## 5. Point-In-Time 原则

ThemeFlow 的历史产物必须能回答“当时系统看到了什么”。因此：

- 历史 report 和 ledger 只增不改。
- outcome 未到期时写 `insufficient_future_data`，不能当失败。
- benchmark 数据不可用时 fail closed。
- 参数校准只生成 pending 建议，不静默覆盖配置。
- adaptive profile 一键应用必须写入 parameter registry 版本，保留来源回测 run、profile、操作者、理由和 previous active 参数。
- 人工修改必须追加 HumanDecision，不能覆盖历史。
- 行业机会 Telegram 采集使用项目独立 session、配置、消息 spool 和每频道状态；不得复用或覆盖其他系统的 Telegram 文件。
- Telegram fetcher 的频道状态与行业 tracker 的 source watermark 分离：前者保证采集不丢消息，后者保证已发布 Playbook 只消费增量并支持分析失败重试。
- Telegram 频道消息 spool 按消息 ID 合并、去重并原子替换；抓取成功但分析失败时，消息仍保留在 spool 中。
- 行业分析结果只追加 Evidence、Snapshot、PendingVerification 和通知账本；LLM 不能单独改变 OpportunityStage、ThemeState 或触发 BUY。

## 6. 当前架构成熟度

- 可运行闭环：已具备。
- 日线行情证据：已具备。
- 盘中资金链路：已接入，真实可用性待盘中验证。
- 状态记忆：已具备。
- 历史有效性：已有样本，但覆盖不完整。
- 全市场语义题材库：未完整。
- 人机工作台：未完整。
- 生产级存储：未完整。
