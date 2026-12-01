# ThemeFlow Legacy Issues

## 2026-07-11 事件发现主链已修复，仍需处理实时抓取运行时和大概念核心池

已解决：
- 盘中不再只依赖 2026-06-16 的固定 cold-start 新闻摘要；最近 10 个交易日 info signals 会进入事件记忆并按当前时点关联。
- cold-start 完全没有的 concept 可以生成动态 `event_theme_*` 候选。
- 动态新题材与正式 BUY 隔离，只输出 P2/P4 WATCH。
- 强盘中资金可以改变 Market Attention 排名，商业航天不再因旧日 AIGC 成交额长期被 blocked。
- 纯资金 P2/P4 改为连续两个强交易日，中间弱交易日会重置。

仍需观察：
- `fast_fetch_enabled` 当前保持关闭。项目 `.venv-runtime` 没有 Telethon，WindowsApps Python 在当前受控环境不能启动；启用前必须修复独立抓取 Python，并用 `doctor.live_news` 验证。该缺口不影响读取已经生成的 info signals。
- 市场基础概念“商业航天”本身仍可能映射 300 只股票。精确题材名优先已经去掉 story 附带的无关标签，但基础概念映射仍偏宽。当前 discovery 用规模感知确认数量、平均涨幅、龙头涨幅、资金强度和上涨占比降低大分母伤害；后续仍应建立基于历史共振和实时资金的 core/watch 分层，而不是直接手工缩小概念池。
- 空 cold-start + 200 个动态事件题材的真实 13:05 回放耗时约 4 分钟，和现有全市场盘前/盘中运行同一数量级。后续性能优化应缓存 concept pool 的日线聚合和 quote 索引，不应减少 point-in-time 审计字段。
- 13:05 商业航天真实回放得到 P4 WATCH，综合分 0.740206，距离默认 P2 0.75 很近。不能为了单个案例下调阈值；应继续用 13:30/14:00 及多行业案例验证持续资金确认后是否自然升级。

验收标准：
- 交易时点之后的新闻不进入历史 snapshot。
- 商业航天等事件资金共振题材出现在 discovery、GUI、Markdown 和 Telegram dry-run。
- `event_theme_*` 永远不出现在正式 BUY 和 `themes_current.json`。
- `news_fetch` 失败只告警，不使 intraday evaluate 失败。
- 大概念核心池优化必须通过商业航天之外的多行业回归集，不能按单案例调参。
## 2026-06-17 新增：二次发酵强确认真实样本仍不足

现象：
- 2026-06-17 真实 `pre_market.ps1` 产物中，`signals_count=298`，其中 `seedling -> ignition=296`，`dormant -> fake_rebound=2`，暂未出现 `resurrection` 强确认信号。
- `event_reaction` 证据已覆盖多数启动信号，但这只是事件后价格反应，不等同于老逻辑二次发酵。
- 真实 dormant 样本里已有历史有效性、冷却或弱价格反证，但资金确认不足时只能进入 `fake_rebound` 或观察。

风险：
- 如果为了“看到二次发酵”而降低 resurrection 阈值，会把旧新闻重复、弱反弹或低流动性上涨误报为 P0。
- 如果 GUI 把普通启动的 `event_reaction` 当成二次发酵，会误导人工复核。

解决方向：
- 继续跑盘前/盘中，等待真实出现“老逻辑 + 冷却 + 历史有效性 + 事件后资金确认”的样本。
- 对 dormant 假反弹样本做人工复核，标注是旧逻辑无效、资金不足、卡位未释放、还是题材映射问题。
- 在 outcome attribution 里单独统计 `resurrection`、`fake_rebound`、`seedling ignition with event_reaction` 三类结果。

验收：
- GUI 中普通启动不展示二次发酵卡片，只在证据明细中展示事件反应。
- dormant 复燃失败显示 `failed_resurgence`，并带具体新闻标题和弱价格证据。
- 真实交易日出现 resurrection 时，详情页能同时展示事件锚点、催化新闻、涨跌资金样本、历史相似样本和冷却指标。

本文档单独记录遗留问题、风险和后续解决方向。它不是失败清单，而是系统从可试运行走向可赚钱必须逐个闭环的工程台账。

## 2026-07-03 性能读模型方案已部分实施，完整 GUI 读模型仍待推进

现象：
- 当前 JSON/JSONL 产物体量已经明显影响 GUI 读取和页面刷新，`reports/cold_start` 约 1.2GB，`reports/backtest/second_wave`、`reports/intraday` 均超过 600MB。
- 二波信号来源已改为后台物化快照，`/api/signals?source=second_wave` 不再现场重算；但 `/api/second-wave-backtest` 回测展示、`/api/system-status` 和大体积 artifact 扫描仍可能慢于核心 dashboard。
- 现有 `data\themeflow.db` 约 66MB，但目前主要是粗同步库，不是完整 GUI 读模型。
- 已落地 `/api/signals` 服务端分页、refresh revision/stale、严格稳定 JSONL 读取，以及 `data\runtime\second_wave` 的专用 SQLite cache + latest snapshot；这解决了当前信号截断和二波 GET 重算，但不是完整 GUI SQLite 读模型。

风险：
- 只做 in-memory cache 不能解决 GUI 重启后重新 parse 大文件的问题。
- 直接用数据库替代 JSON 会损害审计和 point-in-time 回放能力。
- 引入 SQLite 读模型后会新增一致性、schema 迁移、增量同步和缓存失效复杂度。

解决方向：
- 保留 JSON/JSONL 作为 source of truth。
- 将 SQLite 扩展为派生读模型，服务 GUI summary、二波结果、轮动雷达、信号中心和系统状态。
- GUI 进程内只做热点缓存，缓存 key 必须包含 source path、mtime 和 size。
- 继续把 `/api/system-status`、回测大明细和 artifact 索引拆成快速摘要与局部懒加载；二波信号切换已经通过物化快照完成第一步。
- 详细设计见 `docs/superpowers/specs/2026-07-03-themeflow-performance-read-model-design.md`。

验收：
- GUI 首屏不被系统状态和回测大明细慢接口阻塞；二波信号来源读取应持续保持快照级延迟。
- 二波结果页默认不再 parse 完整大候选文件，明细按需分页加载。
- 读模型不可用或过期时能 fallback 到 JSON，并在 GUI 明确提示。

## 2026-07-03 轮动雷达已可观察，仍需收益归因和性能优化

现象：
- 轮动雷达页面、支线反馈独立分组、盘中轻权重修正、双层状态卡片和题材详情跳转已落地。
- 同状态切换已修复：连续快照同为 `released` 时，GUI 不再显示 `释放 -> 释放`，而是显示当前状态。
- 支线反馈仍是旁路观察层，不会直接改变信号中心的 P0/P1/P2。
- 页面初始化仍可能受 `/api/system-status`、回测展示和 artifact 扫描影响；二波信号切换本身已改为物化快照，不再是主要阻塞源。

风险：
- 如果把支线反馈当成正式交易信号，容易在主线退潮日把弱反抽误读成可买二波。
- 如果盘中 quote 覆盖不足，盘中支线评分仍可能滞后或偏保守。
- 旧 GUI 后端进程残留现在会被 capability handshake 阻断并提示重启，不再静默混合；运维上仍需保证 8765 只保留一个当前进程。
- 尚未懒加载的慢接口仍可能延长整轮刷新；stale 面板会明确提示，但首屏分层加载仍是后续性能项。

解决方向：
- 给支线反馈建立单独 outcome 归因：统计进入轮动观察后的 T+1/T+3/T+5 表现、失败原因和是否转成正式信号。
- 系统性回测 `breadth`、`relative_strength`、`amount_confirmation`、`intraday_feedback_score` 等轮动参数，而不是按单日黄金/猪肉/银行案例手工调阈值。
- 将 GUI 初始化进一步拆成核心 dashboard/radar 先提交，系统状态、任务历史、回测展示和大体积产物局部懒加载；保留现有 revision/stale 校验。
- 保留 `/api/version` capability、任务能力探针和端口检查；当前 capability 已包含 `second_wave_materialized_v1`。

验收：
- 支线反馈候选能在多交易日 outcome 里证明有效，而不是只复盘单日案例。
- 页面刷新时核心工作台和轮动雷达先可用，慢接口不阻塞首屏。
- GUI 重启后 `/api/version`、`/api/tasks` 和页面功能一致，不再出现新静态文件配旧后端的现象。

## 2026-06-20 实时行情 Python 位置已闭环，TDX 连接仍待验证

现象：
- 已确认 `scripts\pre_market.ps1`、`scripts\intraday.ps1`、`scripts\post_market.ps1`、`scripts\gui.ps1` 优先使用 `C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe`。
- `.venv-runtime` 中可以正常导入 `pytdx` 和 `mootdx`，包路径分别位于项目 venv 的 `Lib\site-packages`，不再是 Hermes Python 缺包问题。
- 2026-06-20 真实探针中 `doctor --config configs\themeflow.json` 返回 `ok=true`；`capital-snapshot --codes 000001,600000` 返回 `available_count=0`。
- 最新失败原因已经分层为 `mootdx quote not returned`，随后按 Qeyes 服务器池尝试 8 个 `pytdx` 服务器均为 `connect_false`。
- 用户提到的 `C:\share\tread\qeyes` 不存在；本机实际存在 `C:\share\trade\qeyes` 和 `C:\share\trade\Qeyes`。

风险：
- 当前实时资金闭环不会崩溃，但盘中 quote 仍不可用时，系统只能退回日线资金证据，启动/二次发酵判断会降低实时性。

后续方向：
- 优先验证本机到 TDX `7709` 的网络连通性、服务器池新鲜度、防火墙/运营商限制。
- 准备备用实时行情源或可配置服务器池，避免单一 TDX 公共服务器池失效导致盘中资金证据缺失。
- GUI/报告应继续直接展示 `mootdx quote not returned`、`pytdx connect/query failed` 和逐服务器失败列表。

## 1. P0 级遗留问题

### 1.1 实时行情可用性未完成实盘验证

现象：

- `capital-snapshot` 链路已接通。
- smoke 中 `available_count=0`，说明本次环境没有拿到真实 quote。

风险：

- 盘中资金确认可能退化为日线证据。
- ignition/resurrection 的实时性下降。

解决方向：

- 在交易时段运行 `scripts\intraday.ps1`。
- 检查 mootdx/pytdx 依赖、连接方式、市场代码格式。
- 记录 adapter_status、失败原因、可用率。
- GUI 已汇总 `primary_failure_reason` 和 `failure_reasons`，后续实盘验证应直接观察是否仍为 `mootdx/pytdx not installed`、连接超时或市场代码格式问题。

验收：

- `intraday_quotes.json` 中 majority quotes available。
- `intraday_capital` evidence 出现在 snapshot。

### 1.2 语义级题材合并不足

现象：

- 规则聚类可能把“人形机器人/人形机器/物理AI/机器人”拆开。
- 泛题材如“人工智能/芯片/半导体”可能过宽。

风险：

- P0/P1 被泛主题占用。
- 同一主题重复发信号。
- outcome 样本被拆散，effective_score 失真。

解决方向：

- 建立 theme alias map。
- 引入 embedding recall + LLM 仲裁。
- 增加 parent_theme/child_theme。
- 将人工合并写入 HumanDecision 和 Evidence。

验收：

- report 中重复主题显著减少。
- 历史样本能归并到同一有效题材。

### 1.3 Outcome 归因不足

现象：

- 已有 outcome/backtest/calibrate。
- 已有 adaptive-backtest 参数组合遍历、一键应用 profile、可评分样本审计、筛选瀑布和无效推荐保护。
- 但失败原因尚未系统化拆解。

风险：

- 无法判断失败来自新闻、资金、卡位、行情、题材合并还是参数。
- 参数校准已能避免“全 0 候选仍推荐应用”的硬错误，但仍可能只能粗略收紧，不能精准解释新闻、资金、卡位和市场环境分别贡献了多少。

解决方向：

- 增加 daily outcome attribution report。
- 每条失败信号标注 failure_reason。
- 比较系统原始信号、自动放行、人类调整信号、参数版本、legacy 兜底样本和未发出候选信号。

验收：

- 每日能输出 false positive、false negative、late signal、missed opportunity。

## 2. P1 级遗留问题

### 2.1 Market Attention Router 仍偏简化

现象：

- 当前 attention scoring 使用 turnover、limit_ups、leaders、leader_rs、breadth。
- 尚未接入全市场涨停结构、连板高度、成交额占比、跌停风险、风格轮动。

风险：

- 卡位判断不够准确。
- resurrection 的 attention release 可能误判。

解决方向：

- 接入涨停/连板/炸板/跌停统计。
- 计算题材成交额占全市场比例。
- 增加 strongest_theme 与 blocked_theme 的收益差评估。

### 2.2 关联股池缺少完整 pool_reason

现象：

- `pool_changes.jsonl` 已记录池子变化。
- 但每只股票进入池子的理由仍不完整。

风险：

- 人工很难判断某只股票为什么属于题材。
- outcome 后难以淘汰错误映射。

解决方向：

- 为 code 维护 reasons: concept_map、industry_map、historical_linkage、intraday_capital、manual_add、llm_candidate。
- pool_changes 写入 reasons delta。

### 2.3 人工复核收益归因未闭环

现象：

- GUI 人工复核中心和 `human-record` 都可写入 HumanDecision。
- 题材时间线可以展示 human decision。
- 但人工确认、否决、降级、升级之后的收益差尚未系统归因。

风险：

- 只能知道人工做了什么，不能稳定知道人工是否提升赚钱结果。
- 难以区分系统原始信号错误、人工误判、行情环境变化和信号延迟成本。

解决方向：

- outcome attribution report 对比系统原始信号、自动放行、人工最终判断、参数版本和未发出的候选。
- 每条失败样本写入 failure_reason。
- 统计 approve/reject/downgrade/upgrade 的收益差和误杀/放行成本。

### 2.4 LLM 真实 provider 质量验证和收益归因仍需生产化

现象：

- `llm_routes.json` 当前已切换为全量 Codex 5.5 路由，实际请求模型为 `gpt-5.5`，`state_explain`、`report_render` 等任务不再默认走 Claude/Gemini。
- GUI 已能展示 LLM provider 状态、运行 `llm_check`，并在题材详情写入 `llm_reviews.jsonl`。
- LLM router 已支持 `configs\llm_secrets.local.json` 本地私有密钥文件，配置页可写入但不回显密钥；未配置时仍保持 dry-run 或自动复核跳过。
- LLM 复核已结构化为 `llm_review_v1`，包含逻辑强度、催化有效性、资金确认、仓位风险、证据缺口、观察触发和人工核对项。

风险：

- thesis_update、resurrection_review、pool_proposal 仍缺少真实模型下的小样本质量验证。
- LLM 复核结果尚未和后续 outcome、人工确认收益差形成统计归因。

解决方向：

- 只在低频高价值任务启用。
- 配置真实 provider 密钥后，先用 `llm_check` 和小样本题材复核验证延迟、成本、稳定性和输出质量。
- LLM 输出必须持续记录 `task`、`source_signal_id`、`prompt_summary`、`response`、`structured`、`can_trigger_state=false`。
- 将 LLM 复核建议和人工 action/outcome 做归因统计，评估它是否真的提高赚钱闭环。
- 所有 LLM 输出不能直接触发状态。

### 2.5 事件证据已可追溯，驱动分类已有第一版

现象：

- `evidence_details` 已能展示具体新闻/消息标题、摘要、来源、时间和 source path。
- 强度证据已能展示具体股票涨跌、基准涨跌、超额和成交额。
- 题材详情已新增 `driver_class`、`driver_effectiveness`、`scores_count`、`positive_scores_count` 和 `max_abnormal_return`，可把事件反应、强度、弱价格等证据初步区分为有效驱动、噪音、反证据或潜在驱动。
- 但当前 news evidence 仍主要按事件密度回填样本，尚未对新闻文本本身做正向/负向/中性 polarity、来源权重和相关性评分。

风险：

- 一组题材事件里可能同时包含利多、利空和背景噪音。
- GUI 已能基于市场反馈判断部分证据是否有效，但还不能自动判断“哪条新闻文本本身才是有效驱动”。

解决方向：

- 为 event sample 增加 polarity、driver_type、freshness、source_weight 和 relevance_score。
- 将新闻标题证据和市场反馈做时间对齐，形成 `event -> T+0/T+1/T+3 price reaction` 的驱动有效性样本。
- 人工复核时允许标注“有效驱动/无效噪音/反向证据”，写入 HumanDecision 或 Evidence ledger。

验收：

- 证据页不仅能看到标题，还能按有效驱动、反证据、噪音分组；当前已具备字段，后续需要把分组沉淀为 outcome attribution 报告。
- outcome attribution 能解释信号成功/失败是由催化质量、资金确认、卡位、大盘环境还是延迟造成。

## 3. P2 级遗留问题

### 3.1 存储以 JSON/JSONL 为主，SQLite 查询库已落地

现象：

- JSONL 便于审计。
- `sync-store` 已能把 reports 同步到 `data\themeflow.db` 的 `themes/evidence/signals/outcomes/human_decisions` 表。
- 但长期大规模历史查询、跨窗口统计和高性能回测仍需要更完整的 domain tables 和可能的 DuckDB。

解决方向：

- 保留 JSONL 作为审计导出。
- 扩展 SQLite domain tables，后续视数据规模增加 DuckDB。

优先表：

- messages
- events
- storylines
- themes
- evidence
- signals
- outcomes
- human_decisions

### 3.2 历史覆盖存在不可补缺口

现象：

- Telegram 源最早可取到 2026-03-15。
- 2026-02-01 到 2026-02-03 返回 0。

影响：

- 2 月 MLCC 第一波不能靠当前 Telegram 源复原。

解决方向：

- 接入其他历史源。
- 接受该缺口，避免用不完整样本做错误结论。

### 3.3 回测指标还不够完整

现状已有：

- sector_equal_return。
- leader_equal_return。
- benchmark_return。
- excess return。
- hit。
- adaptive_score。
- 20/10/5 个交易日窗口评分。
- 参数组合遍历、候选参数 JSONL 和推荐 profile。
- profile 一键写入 parameter registry。
- `data_audit.json` 已区分 outcome 完整样本和可评分样本。
- 旧格式 P0/P1/P2 信号已有 `legacy_feature_fallback` 保守兜底，并在审计和 GUI 中显式展示。
- `filter_waterfall` 已能说明候选组合被 `leader_rs`、`breadth`、`effective_score`、`historical_hit_rate`、`chip_cooling`、`priority_watch` 或 `daily_cap` 过滤的数量。
- `optimization_status=invalid_for_optimization` 时 GUI 和后端都会阻止一键应用。
- 二波专项回测已有 `trade_count`、`trade_stats` 和交易流水，能区分“入选 horizon 结果数”和“按题材/入场日/股票篮子聚合后的模拟交易笔数”。
- 二波参数应用已隔离到 `data\parameter_registry\strategies\second_wave`，并能影响信号中心的“二波筛选”视图。
- 二波回测前已有自动数据覆盖评估和 `historical_backfill_proxy` 补齐路径。

缺少：

- 相对最强主线超额。
- 卡位判断正确率。
- 退潮规避收益。
- 人工调整收益差。
- 信号延迟成本。
- 从全量原始事件、候选、状态快照和行情快照自动构造 point-in-time 回测样本。
- 更多原生新格式历史样本；当前 legacy 兜底只能用于过渡诊断，不能替代完整的 `ranking_features` 历史沉淀。
- 对 `historical_backfill_proxy` 二波样本和原生 point-in-time 二波样本分别统计收益，避免代理源扩大样本后高估稳定性。

### 3.4 GUI 任务产物索引仍是轻量层

现象：

- 运行中心已经可以打开和下载当前任务产物与磁盘最新产物。
- 但产物索引仍通过目录扫描生成，没有持久化完整任务历史元数据。

风险：

- GUI 重启后只能看到最新产物，不能完整追溯每次任务的参数、耗时、退出码、stdout/stderr 摘要和产物版本。
- 后续多人使用或远程访问时，缺少认证、权限和审计。

解决方向：

- 增加 task_runs ledger，记录 task_id、command、started_at、finished_at、exit_code、artifact_paths、config_hash。
- 保留 `/api/report` 和 `/api/download` 的项目根目录边界。
- 如需远程使用，再增加本地认证、操作权限和下载审计。

## 4. 风险控制原则

- 不因新闻重要性输出 BUY。
- 不因 LLM 判断输出 BUY。
- 不因历史样本不足输出高置信复活。
- 不在 benchmark invalid 时输出 BUY/STRONG_BUY。
- 不把 unavailable realtime quote 当作弱资金或强资金。
- 不自动覆盖参数。
- 不改写历史 ledger。

## 5. 当前建议

短期最优顺序：

1. 盘中验证 TDX quote 可用性。
2. 连续 3-5 个交易日试运行。
3. 每日人工标注 P0/P1/P2。
4. 做 outcome attribution report。
5. 做 theme alias/merge 机制。
6. 再接 LLM 深度推理和人工工作台。
