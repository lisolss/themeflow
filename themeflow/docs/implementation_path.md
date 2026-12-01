# ThemeFlow Implementation Path

本文档记录 ThemeFlow 的实现路径、当前可用闭环、试运行顺序、后续增强优先级和验收方法。

## 1. 当前已完成路径

### 1.1 工程和配置

已完成：

- Python package skeleton。
- CLI 命令入口。
- JSON/JSONL archive。
- SQLite storage foundation。
- 配置文件 `configs\themeflow.json`。
- LLM 路由配置 `configs\llm_routes.json`。
- Windows 脚本：`pre_market.ps1`、`intraday.ps1`、`post_market.ps1`。

### 1.2 数据输入和冷启动

已完成：

- signals/raw/telegram/rss 多源读取。
- 数据质量审计。
- cold-start-all。
- 跨源去重。
- storyline/actionable storyline。
- thesis 和 resurrection profile。

### 1.3 市场证据

已完成：

- Qeyes 日线读取。
- sector map。
- market universe。
- tradable manifest。
- benchmark fallback/fail-closed。
- relative strength。
- leader selection。
- breadth。
- intraday quote pool。
- realtime capital snapshot。

### 1.4 状态和信号

已完成：

- lifecycle engine。
- evaluation pipeline。
- market attention router。
- signal emitter。
- signal ranker。
- P0/P1/P2 cap。
- fake_rebound WATCH filter。
- state persistence。
- pool_changes ledger。

### 1.5 反馈闭环

已完成：

- replay-outcomes。
- backtest。
- calibrate。
- parameter registry。
- historical backfill。
- historical backfill report。
- theme memory。
- driver effectiveness。
- adaptive-backtest 参数组合遍历。
- 多窗口推荐 profile 和 parameter registry 一键应用。

### 1.6 人机结合和 LLM

已完成：

- human-record CLI。
- HumanDecision append-only ledger。
- LLM router。
- OpenAI-compatible provider。
- Gemini provider。
- LLM evidence rule: cannot trigger state independently。
- GUI LLM system status：展示 provider/model、任务路由、configured/dry-run 和缺失环境变量。
- GUI LLM config：配置页可读取/保存 `configs\llm_routes.json`，保存前确认并生成备份。
- GUI `llm_check` 白名单任务：通过 `themeflow.cli llm-check` 验证路由和 provider 响应。
- 题材详情 LLM review：`state_explain` 和 `resurrection_review` 写入 `reports\daily\llm_reviews.jsonl`，并在 GUI 展示历史复核。

当前状态：

- 人机结合已有本地 GUI 工作台和人工复核中心；approve/reject/downgrade/upgrade/add_evidence/force_watch 等交易复核动作会写入 HumanDecision。后续仍需把人工决策收益差纳入 outcome 归因。
- 人工复核已改为控制模式开关，默认 `full_auto`；人工中心保留为覆盖、标注和收益归因入口。
- LLM 已成为正常功能入口，但仍是非触发推理层；缺少真实 provider 环境变量时保持 dry-run，真实调用不作为状态切换前置条件。

### 1.7 本地 GUI 操作台

已完成：

- 左侧导航的本地 B/S 操作台。
- 工作台、信号中心、人工复核、轮动雷达、题材详情、参数回测、运行中心、系统状态、配置、开发日志。
- 轮动雷达页面用于旁路观察主线退潮后的支线反馈：顶部展示市场状态、主导题材、轮动候选和可交易信号数量；中部展示独立计算的支线反馈前 7；底部展示市场热度对照。
- 运行中心任务确认和白名单任务启动。
- 当前任务日志和磁盘最新产物索引。
- `打开`/`下载` 入口，覆盖 `report.md`、任务日志、`snapshot*.json`、`signals.jsonl`、`intraday_quotes.json`、Telegram dry-run 等产物。
- `sync_store` 白名单任务，调用 `themeflow.cli sync-store` 生成/更新 `data\themeflow.db`，并在运行中心作为可下载产物展示。
- `/api/version` 后端能力探针，当前要求 `signal_query_v1`、`refresh_revision_v1`、`panel_stale_status_v1`、`second_wave_materialized_v1`；静态资源和后端 capability 不一致时页面明确要求重启 GUI。
- `/api/market-radar` 同时返回 `hot_themes`、`side_feedback_themes`、`rotation_candidate_details`、正式可交易信号和卡位/观察题材。支线反馈不要求进入热门前 30，而是从完整题材排名和诊断里独立评分，默认取前 7。
- 轮动雷达的题材卡片可点击进入题材详情；市场热度卡片同时展示“轮动”状态和“生命周期”状态两层变化，各自带变更日期和依据。轮动状态会回扫历史快照，只在前后状态不同的时候显示 `from -> to`，避免展示 `释放 -> 释放`。
- 盘中 quote 汇总会进入轮动雷达的 `intraday_metrics`，包括 quote 覆盖率、盘中扩散、上涨占比和平均涨跌幅；这些指标只作为支线反馈的轻权重修正，不直接放行正式 P0/P1/P2。
- 信号中心支持“正式信号 / 二波筛选 / 题材发现”切换。`/api/signals` 对完整当前源做服务端去重、优先级筛选和分页，返回 total/filtered/page/source revision；前端只渲染当前页。
- 二波筛选读取 `data\runtime\second_wave\latest.json`，不在 GET 中现场标准化和扫描行情；页面展示 source_as_of、snapshot_generated_at、next_refresh_at 和 fresh/delayed/stale。
- `second-wave-refresh` 使用输入 fingerprint、SQLite normalized cache、非阻塞锁和原子快照发布；Windows 任务在交易日 08:30–16:00 每 5 分钟检查，输入未变化时 no-op。
- 顶部刷新先读取 dashboard，再并行暂存其他面板；关键 revision 一致后整体提交，不一致重试一次，失败面板保留 last-good/stale。题材详情会随顶部刷新重新获取。
- 当前正式 `signals.jsonl` 原子替换；GUI 当前源严格稳定读取，解析失败或读取中变化返回结构化 503。
- 题材详情证据明细，展开 `evidence_id`、证据类型、来源信号、指标、`raw_payload` 和 `raw_signal`。
- 人工复核负荷和队列，支持将确认、否决、降级、升级、补证据、强制观察等动作追加到 `reports\daily\human_decisions.jsonl`。
- 参数回测页可触发 `adaptive-backtest-auto`。系统会扫描正式信号和候选信号，自动补全 forward outcome；默认优先 T+5，若未来行情未到期导致完整样本为 0，会自动降到 T+3、T+1。随后生成 `adaptive_samples_T*.jsonl` 和 `data_audit.json`，再输出 `best_adaptive`、`best_5d`、`best_10d`、`best_20d`、`best_low_drawdown`、`best_precision`、`best_capture`。页面必须直接展示本轮回测任务状态、任务 ID、开始/结束时间、日志路径、产物链接、完整 outcome 样本、可评分样本、原生特征完整数、legacy 兜底数、筛选瀑布和无效推荐提示；任务成功后自动刷新 recommendation，不能只依赖运行中心查看反馈。
- 参数回测页也可触发 `second-wave-backtest`。二波回测运行前会评估回测日期范围内原生日报/盘中 source 覆盖、expected trading dates、market root、benchmark 和 effectiveness history；必要时尝试从历史 effectiveness 构造 `reports\backfill\second_wave` 代理源。GUI 展示 run id、回测时间段、horizon、optimizer mode、并行工作器、数据审计、参数组合、收益指标、交易次数、交易流水、应用卡片、按 `params_hash` 应用和“应用并筛选当前行情”。

当前边界：

- GUI 是本地人工操作层，不自动产生买卖指令。
- 轮动雷达是观察和归因层，不是正式交易放行层；正式买卖候选仍以信号中心的 P0/P1/P2 和二波筛选结果为准。
- 二波参数应用不会改写正式信号，只会固化到 `data\parameter_registry\strategies\second_wave` 并影响后续正式判断和下一次物化快照；GUI 手动刷新只读取最后成功快照。
- 产物索引按最新目录扫描，不等价于长期任务历史数据库。
- 证据明细用于审计和人工判断，不允许绕过资金证据和生命周期状态机。
- 人工复核结果当前能进入题材时间线，但收益差归因仍需要后续 outcome attribution report。
- 参数回测自动补全只能补已有信号/候选信号的 forward outcome；如果历史信号缺失、市场日线缺失或未来行情未到期，会在 `data_audit.json` 中明确记录，未到期样本不会参与评分。若 T+5 不成熟，系统会选择仍有可评分样本的较短 horizon；若只有完整 outcome 但不可评分，会返回数据质量阻断而不是生成可应用参数。
- 二波历史补齐可能生成 `historical_backfill_proxy`，该源只能用于扩大诊断覆盖和参数压力测试，不能等同于原生 point-in-time 信号；审计中带该标记时需要谨慎解释。
- 当前旧格式历史信号可通过 `legacy_feature_fallback` 做保守诊断，但长期方向仍是让所有正式信号原生写入 `ranking_score`、`ranking_features.leader_rs`、`ranking_features.breadth`、`effective_score` 和 `historical_hit_rate`。
- `event_reaction.value.scores` 现在也可作为原生启动/二次发酵特征来源，补 leader pool、`leader_rs` 和 `breadth`，减少有效事件后强度样本被误判为 legacy。
- 页面初始化性能仍有遗留：二波信号切换已经使用轻量物化快照，但 `/api/second-wave-backtest` 回测展示、`/api/system-status`、任务历史和大体积 artifact 仍可能慢于核心 dashboard；后续应拆成局部懒加载、摘要缓存或独立分页。

## 2. 日常试运行路径

### 2.1 盘前

目的：

- 检查环境和 benchmark。
- 生成日线级全市场题材信号。
- 输出人工阅读报告。

命令：

```powershell
cd C:\share\trade\themeflow
.\scripts\pre_market.ps1
```

关注：

- benchmark 是否 OK。
- P0/P1 是否过多。
- P0/P1 是否真的有 leader、RS、breadth。
- resurrection 是否满足历史有效性和筹码冷却。

### 2.2 盘中

目的：

- 用实时 quote 补足资金确认。
- 同步最近 10 个交易日事件记忆，关联当前上涨与仍有效事件。
- 题材快速上涨时检查全局新闻时间游标，只补抓缺失时间窗口。
- 输出新题材、二波、第一波延续的 P2/P4 WATCH 提醒。
- 持续更新状态。
- 防重复 BUY。
- 记录池子变化。

命令：

```powershell
cd C:\share\trade\themeflow
.\scripts\intraday.ps1
```

计划任务时间：

```text
09:35 开盘初筛，排除集合竞价噪音
09:45 第一轮资金确认
10:00 主线强弱确认
10:30 扩散/分歧第一次判断
11:10 午盘前资金归因
13:05 午后开盘修正
13:30 支线反馈确认
14:00 尾盘前趋势判断
14:30 调仓/观察重点确认
14:50 收盘前最终盘中快照
```

流程：

```text
quote-codes implicit plan
-> capital-snapshot
-> intraday_quotes.json
-> evaluate --intraday-quotes-json --state-root
   -> 恢复正式题材 state
   -> 同步 data/event_memory（10 个交易日，严格 as_of）
   -> 从事件池补充 cold-start 缺失的 event_theme_* 动态题材
   -> 构建行情/事件证据和盘中注意力增益
   -> 正式 lifecycle/second-wave（排除 event_theme_*）
   -> theme_discovery（new_theme / second_wave / first_wave）
   -> P2/P4 WATCH reminders
-> snapshot/report/signals/telegram dry-run
-> themes_current/state_transitions/state_snapshots/pool_changes
-> data/theme_discovery/capital_persistence.json
```

关注：

- `intraday_quotes.json` 中 `available_count` 是否大于 0。
- intraday capital 是否真的进入 evidence。
- 同一题材第二次运行是否避免重复 BUY。
- pool_changes 是否记录换龙头或股池收缩。
- `event_memory.visible_events_count` 是否大于 0，`latest_event_at` 是否接近当前时点。
- `news_fetch.status` 是否为 `disabled/fresh/ok`；`fetch_failed/fetch_error` 需要处理但不会阻断主流程。
- `theme_discovery` 是否把新题材和二波分开，动态 `event_theme_*` 不得出现在正式 BUY。
- 纯资金题材第一日不得给 P2/P4，第二个连续强交易日才允许提醒。

### 2.3 盘后

目的：

- 回灌 outcome。
- 更新回测。
- 生成参数校准建议。

命令：

```powershell
cd C:\share\trade\themeflow
.\scripts\post_market.ps1
```

关注：

- 未到期样本是否被标记 `insufficient_future_data`。
- hit_rate 是否来自完整样本。
- calibration 是否只生成 pending 建议。

## 3. 历史回填路径

目标：

- 构建历史 effectiveness 样本。
- 为复活检测提供历史有效性。
- 为题材候选优先级提供证据。

已验证结果：

- local events/outcomes: 80267 / 81968。
- effectiveness rows: 81968。
- Telegram history: 2026-03-15 到 2026-04-11。
- 2026-02-01 到 2026-02-03 probe 返回 0，因此无法复原 2 月 MLCC 第一波。

当前判断：

- 可以支持 2026-03 之后的部分波段学习。
- 不能完整支持 1-2 月题材复盘。

## 4. 近期最优实施顺序

### Step 1: 真实盘中行情验证

目标：

- 确认 mootdx/pytdx 在交易时段能返回可用 quote。
- 记录可用率、失败原因、缺失代码比例。

验收：

- `capital-snapshot` 的 `available_count > 0`。
- 可用 quote 能进入 `intraday_capital` evidence。

### Step 2: 题材别名和语义合并

目标：

- 合并明显重复题材。
- 降低泛题材噪声。
- 将“人形机器人/人形机器/物理AI/机器人”这类建立父子/别名关系。

验收：

- report 中重复主题明显减少。
- P0/P1 不被泛主题占用。

### Step 3: Outcome 归因报告

目标：

- 每日统计 P0/P1/P2 命中、失败、错过、滞后。
- 区分新闻错、资金错、卡位错、行情数据错、题材合并错。
- 近期自适应回测已具备参数组合遍历、多 profile 推荐、可评分样本审计、筛选瀑布、旧格式兜底和无效推荐保护；后续需要把完整 point-in-time 候选样本自动生成纳入日常任务，让参数搜索覆盖更完整的原始市场状态。

验收：

- 每个失败信号有 failure_reason。
- 能看到人工确认和系统原始信号的收益差。
- 能看到参数版本在 20/10/5 个交易日窗口中的收益、回撤、捕获率和命中质量差异。

### Step 4: 人机工作台

目标：

- 完善 GUI 人工复核后的收益归因。
- 提供可统计人工确认、否决、降级、升级之后收益差的操作面。

验收：

- 所有人工操作入 HumanDecision。
- 人工结果可被 outcome 评估。

### Step 5: LLM 深度推理接入

目标：

- 将 LLM 用于低频高价值任务；当前因 Codex 额度充足，默认全量路由到 Codex 5.5（`gpt-5.5`），后续可按成本和稳定性再拆分 provider。
- 不让 LLM 读海量原始消息。
- 让 LLM 复核直接服务人工判断：解释证据、挑战弱点、生成核对清单和股池建议，但不触发交易状态。

适合任务：

- state_explain。
- resurrection_review。
- thesis_update。
- pool_proposal。
- human_briefing。

验收：

- LLM 输出只作为 Evidence/Review。
- 状态触发仍需要资金和市场证据。
- GUI 可配置、可检查、可发起复核、可查看历史复核账本。

## 5. 完整生产化路径

### Phase A: Trial Reliable

目标：

- 系统每天稳定跑。
- 数据和报告不坏。
- 人能读懂并标注。

核心验收：

- 盘前/盘中/盘后脚本稳定。
- 148 tests OK。
- benchmark guard 正常。
- quote 可用性明确。

### Phase B: Signal Reliable

目标：

- P0/P1 数量可控。
- BUY 不被新闻热度误触发。
- P2 能提示退潮和分歧。

核心验收：

- 连续 5 个交易日人工评估。
- 每天有 false positive/false negative 记录。
- ranking cap 未隐藏关键候选。

### Phase C: Learning Reliable

目标：

- outcome 能影响参数建议。
- effective_score 能区分题材驱动质量。
- 复活检测能避免旧闻诈尸。

核心验收：

- 完整 T+1/T+3/T+5/T+10 样本。
- calibration 建议可解释。
- historical_hit_rate 不被未到期样本污染。

### Phase D: Workflow Reliable

目标：

- 人工工作台和推送闭环完成。
- 人工动作能产生可统计收益差。

核心验收：

- Telegram 或本地工作台可操作。
- approve/reject/downgrade/upgrade 可追踪。
- 人工决策 outcome 可回放。

### Phase E: Storage Reliable

目标：

- 从 JSON/JSONL 试运行形态演进到 domain tables。

核心验收：

- messages/events/themes/evidence/outcomes/human decisions 可 SQL 查询。
- 历史 point-in-time 不丢失。
- JSONL 仍保留为审计导出。

## 6. 不推荐的路径

- 不建议现在先做复杂多模型对抗。
- 不建议在真实行情未验证前继续提高实时策略复杂度。
- 不建议自动调参直接覆盖配置。
- 不建议直接输出单股交易指令。
- 不建议把泛题材热度当作 P0/P1。

当前最有价值的是让系统连续经历真实交易日，暴露它在资金确认、状态延续、题材合并和 outcome 归因上的问题。
