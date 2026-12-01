# ThemeFlow 完整设计 Spec

创建日期：2026-06-15
根目录：`C:\share\trade\themeflow`
状态：v3，已对齐当前实现和后续遗留问题；目标仍是完整系统，不把核心能力降级为新闻摘要工具

## 当前实现补充 2026-07-15：GUI 一致性与二波读模型

- 本地 Web GUI 已成为正式的人机操作层，包含工作台、三源信号中心、轮动雷达、人工复核、题材详情、参数回测、运行中心和系统状态。
- 信号中心通过 `/api/signals` 对完整当前源做服务端筛选和分页；dashboard 只负责首页预览。
- 页面刷新以 dashboard source revision 为基准，对 signal/radar/review/status/theme detail/second-wave 做两阶段校验和 stale/last-good 提交。
- 正式 `signals.jsonl` 使用原子替换；读取当前源时严格解析并校验读取前后 revision。
- 二波在线筛选使用后台物化快照 `data/runtime/second_wave/latest.json`，SQLite 仅作为标准化特征缓存，不替代 JSON/JSONL 事实账本。
- `/api/version` capability 当前包含 `signal_query_v1`、`refresh_revision_v1`、`panel_stale_status_v1`、`second_wave_materialized_v1`。

以上属于原始完整设计的工程化落地补充，不改变“新闻不能直接触发 BUY、LLM 不能直接触发状态、历史 ledger 不回写”的核心不变量。

## 当前实现对齐摘要 2026-06-16

ThemeFlow 当前已经进入可试运行状态，但不是最终生产形态。系统已经实现独立项目、全量 cold start、Qeyes 只读行情、benchmark fail-closed、生命周期状态机、Market Attention Router、信号排序、历史回填、outcome/backtest/calibrate、人机 ledger、LLM 路由、盘中 quote 池、实时资金快照和状态持久化。

当前关键产物：

- `reports\cold_start\all_summary_deduped.json`
- `reports\daily\YYYY-MM-DD\snapshot_pre_market.json`
- `reports\intraday\YYYY-MM-DD\HH-mm\intraday_quotes.json`
- `reports\intraday\YYYY-MM-DD\HH-mm\snapshot.json`
- `reports\daily\YYYY-MM-DD\signals.jsonl`
- `data\state\themes_current.json`
- `data\state\state_transitions.jsonl`
- `data\state\state_snapshots.jsonl`
- `data\state\pool_changes.jsonl`
- `data\memory\theme_memory.jsonl`
- `data\memory\effectiveness_history.jsonl`

当前核心差距集中在：

- 实时行情 adapter 需要盘中可用性验证。
- 语义级题材合并和别名体系还不完整。
- Market Attention 仍是简化资金注意力模型。
- Human Control Plane 仍是 CLI ledger。
- LLM 深度推理尚未进入生产决策链。
- JSON/JSONL 适合试运行，但长期需要 domain tables。

更细的算法和遗留问题分别记录在：

- `docs\algorithms.md`
- `docs\architecture.md`
- `docs\implementation_path.md`
- `docs\legacy_issues.md`

## 0. 本版修正

用户反馈后，本版做出根本调整：

- 不再采用“先做 MVP、后续分期”的思路。ThemeFlow 的设计目标是一次性覆盖完整能力：全量采集、全量题材发现、行情确认、状态机、卡位判断、人机协同、推送、归档、回测、校准。
- 不再把 MLCC、物理 AI、人形机器人、光模块、CPU 当作首版范围。它们只是验收案例。系统必须面向全市场、全题材、全行业、全时间线。
- 不再把系统定位为“几个关键题材的验证器”。ThemeFlow 是全市场题材流动、资金注意力迁移和事件驱动波段机会的完整研究与信号引擎。
- 保留“LLM 不能单独触发交易状态”的硬约束，但新增人机结合控制层：人可以确认、否决、改权重、补证据、标注结果，系统必须记录并把这些反馈纳入后续判断。
- 回测指标同时计算板块等权收益和 leader_pool 等权收益，不二选一。

一句话目标：

```text
ThemeFlow 要成为全市场题材生命周期、资金卡位、复活机会和交易信号的完整操作系统。
```

## 1. 为什么另起 ThemeFlow

Claude 已经在 `C:\share\trade\catalyst` 里写了一个方向正确的版本：从新闻重要性转向题材生命周期，重点捕捉启动和复活。ThemeFlow 不修改 `catalyst`，在同级新建独立项目，用于继续开发。

ThemeFlow 与 Catalyst 的共同基础是：市场不为“新闻重要”付费，市场为“题材逻辑 + 资金确认 + 大盘环境 + 卡位格局 + 状态转换”付费。

但 ThemeFlow 的目标更大：不是做一个题材生命周期雏形，而是建立全市场的题材操作系统。它必须能回答：

1. 今天全市场资金注意力在哪里？
2. 哪些新题材从噪音里冒出来？
3. 哪些老题材正在复活？
4. 哪些主线正在卡位其他题材？
5. 哪些题材已经拥挤，可能进入卖点？
6. 哪些新闻虽然重要，但资金不认，不能交易？
7. 每条信号后来到底赚没赚钱，错在哪里？
8. 人的主观判断如何被记录、验证并反哺系统？

## 2. 和 Claude 版 Catalyst 的关键差异

| 主题 | Claude 版 Catalyst | ThemeFlow v2 |
|---|---|---|
| 项目边界 | `catalyst`，Claude 已创建 | 新建 `themeflow`，不改 Claude 目录 |
| 交付方式 | 有 F1-F12 和 MVP 描述 | 一次性交付完整系统，设计上不切 MVP |
| 市场范围 | 题材生命周期为核心，但示例偏局部 | 全市场、全行业、全题材、全时间线自动发现 |
| 核心对象 | Theme + Lifecycle | Theme + Thesis + Evidence + Attention + HumanDecision + Outcome |
| 信号依据 | 题材状态转换 | 题材状态转换 + 资金注意力迁移 + 人机协同确认 |
| LLM 角色 | 多任务路由，状态推理较重 | LLM 可解释、抽取、补全、推理，但不能独立触发交易状态 |
| 人机关系 | 主要是自动推送 | 新增人工工作台：确认/否决/调权/补证据/标注结果 |
| 卡位判断 | competing themes 概念 | 独立 Market Attention Router，识别资金流向、卡位、真空、轮动 |
| 冷启动 | Tier A/B/C，部分强调关键题材 | 全量冷启动：所有历史消息、信号、板块、行情统一导入和重建 |
| 复活检测 | dormant + 新催化 + 资金异动 + LLM 复核 | 增加前次行情画像、历史卡位者、注意力释放、筹码冷却和人类复核通道 |
| 报表 | point-in-time 快照 | Evidence Ledger + Human Ledger + Outcome Ledger，三账本合一 |
| 回测目标 | T+0/T+1/T+5 命中率 | 板块等权、leader_pool 等权、卡位正确率、退潮信号规避收益全部计算 |

## 3. 系统总目标

ThemeFlow 的目标不是“找几个机会”，而是持续构建全市场题材地图。

核心能力：

```text
全量信息输入
-> 全量题材自动发现
-> 题材逻辑和关联股池构建
-> 资金注意力和卡位关系建模
-> 生命周期状态判断
-> 人机结合确认
-> 分级交易信号
-> point-in-time 归档
-> 真实收益回灌
-> 参数和判断逻辑持续校准
```

唯一最终目标：赚钱。

中间指标服务于最终目标：

- 启动信号的 T+3/T+5 超额收益。
- 复活信号的 T+5/T+10 超额收益。
- 主升信号的持有收益和回撤控制。
- 分歧/退潮信号的回撤规避能力。
- 卡位判断后，被压制题材相对最强题材的收益差。
- 人工确认与系统自动信号之间的收益差。

## 4. 全量市场对象模型

ThemeFlow 不是围绕少数题材写死规则，而是把全市场拆成以下对象。

### 4.1 MarketUniverse

全市场股票、指数、行业、概念、风格、主题、ETF、商品映射。

字段：

- `asset_id`
- `code`
- `name`
- `asset_type`
- `exchange`
- `industry`
- `concepts`
- `style_tags`
- `is_active`
- `listing_date`
- `risk_flags`

来源：

- `F:\share\trade_data\market\stock_list_tdx.cvs`
- `F:\share\trade_data\market\classified\big_table.csv`
- `F:\share\trade_data\info\sector_list.json`

### 4.2 Message

原始信息，只增不改。

字段：

- `message_id`
- `source`
- `source_msg_id`
- `published_at`
- `ingested_at`
- `text`
- `text_hash`
- `language`
- `source_credibility`
- `quality_score`
- `raw_payload`

### 4.3 CatalystEvent

从消息抽取出的事件原子。

字段：

- `event_id`
- `message_id`
- `event_time`
- `subject`
- `action`
- `object`
- `keywords`
- `event_type`
- `direction_hint`
- `affected_industries`
- `affected_concepts`
- `affected_assets`
- `novelty_score`
- `urgency_score`
- `source_credibility`

事件类型包括：

- 涨价
- 降价
- 供给冲击
- 需求扩张
- 政策支持
- 政策打压
- 技术突破
- 订单/产能
- 出海
- 并购重组
- 地缘冲突
- 商品价格
- 业绩预期
- 监管风险
- 资金行为
- 市场风格变化

### 4.4 Theme

全市场可跟踪题材。

字段：

- `theme_id`
- `name`
- `aliases`
- `theme_type`
- `parent_theme_id`
- `related_theme_ids`
- `opposing_theme_ids`
- `state`
- `state_since`
- `thesis_id`
- `core_pool`
- `watch_pool`
- `leader_pool`
- `beneficiary_pool`
- `risk_pool`
- `last_catalyst_at`
- `last_active_at`
- `dormancy_days`
- `attention_score`
- `crowding_score`
- `resurrection_score`

### 4.5 Thesis

题材为什么能赚钱的逻辑。

字段：

- `thesis_id`
- `theme_id`
- `logic_chain`
- `key_assumptions`
- `beneficiary_chain`
- `risk_chain`
- `invalid_conditions`
- `expected_transmission_lag`
- `historical_analogues`
- `last_verified_at`

### 4.6 EvidenceLedger

每次判断必须写入证据账本。

字段：

- `evidence_id`
- `theme_id`
- `timestamp`
- `evidence_type`
- `claim`
- `value`
- `weight`
- `supports_state`
- `opposes_state`
- `confidence`
- `source_ref`

证据类型：

- `news`
- `price`
- `volume`
- `relative_strength`
- `leader`
- `breadth`
- `market_regime`
- `competition`
- `history`
- `valuation`
- `human`
- `llm`

### 4.7 AttentionSnapshot

市场注意力快照。

字段：

- `snapshot_id`
- `timestamp`
- `market_attention_state`
- `leading_themes`
- `crowding_themes`
- `fading_themes`
- `rotation_candidates`
- `vacuum_score`
- `risk_appetite`
- `theme_capital_distribution`

### 4.8 HumanDecision

人工参与记录。人机结合不是口头流程，必须结构化入库。

字段：

- `decision_id`
- `timestamp`
- `operator`
- `theme_id`
- `signal_id`
- `action`
- `reason`
- `confidence`
- `size_hint`
- `override_fields`
- `linked_evidence_ids`
- `post_review_required`

人工动作：

- `approve_signal`
- `reject_signal`
- `downgrade_priority`
- `upgrade_priority`
- `add_evidence`
- `mark_false_positive`
- `mark_missed_opportunity`
- `adjust_pool`
- `adjust_thesis`
- `force_watch`

### 4.9 OutcomeLedger

每条信号和人工决策的真实结果。

字段：

- `outcome_id`
- `signal_id`
- `theme_id`
- `horizon`
- `sector_equal_return`
- `leader_equal_return`
- `benchmark_return`
- `excess_return_sector`
- `excess_return_leader`
- `max_drawdown`
- `hit`
- `failure_reason`
- `review_notes`

## 5. 生命周期状态机

ThemeFlow 使用全状态机：

```text
unknown        未归类或证据不足
noise          信息噪音，无法形成题材
seedling       有催化，但资金未确认
watching       多次催化或逻辑较强，重点观察
ignition       资金确认启动，首次可交易
main_wave      主升阶段，持有或滚动
acceleration   加速一致，收益高但拥挤风险上升
crowded        高拥挤，谨慎追高
divergence     分歧阶段，降低仓位或观察
fading         退潮，退出
dormant        题材沉寂，但逻辑未完全失效
resurrection   沉寂后复活，重点机会
fake_rebound   弱反弹或骗线，过滤
invalidated    逻辑破坏，不再作为有效题材跟踪
archived       长期无效，归档但可检索
```

关键原则：

- BUY 类信号只能来自 `ignition` 或 `resurrection`。
- HOLD 类信号来自 `main_wave`。
- REDUCE 类信号来自 `acceleration`、`crowded`、`divergence`。
- EXIT 类信号来自 `fading`、`invalidated`。
- WATCH 类信号来自 `seedling`、`watching`、`dormant`。

## 6. 状态转换规则

### 6.1 unknown/noise -> seedling

条件：

- 信息能映射到行业、概念、供应链、政策链或资产池。
- 逻辑不是纯个股孤立事件。
- 至少有初步受益或受损方向。

### 6.2 seedling -> watching

条件：

- 同类催化重复出现。
- 逻辑链可解释。
- 关联股池可构建。
- 暂未出现明确资金确认。

### 6.3 watching/seedling -> ignition

必须同时满足：

- 有有效催化，不是旧闻重复。
- 题材股池中出现 leader。
- leader 相对强度、成交额、价格位置显著强于大盘。
- 题材池扩散率上升，不是单股孤立上涨。
- Market Attention Router 未显示被更强主线明显抽血。
- 大盘风险偏好不处于主跌或极端退潮。

### 6.4 ignition -> main_wave

条件：

- leader 持续走强。
- 题材扩散，跟风股增加。
- 成交额持续放大或维持高位。
- 新闻催化与行情反馈形成正循环。

### 6.5 main_wave -> acceleration/crowded

条件：

- 龙头加速，短线收益过大。
- 市场叙事高度一致。
- 题材成交额占比过高。
- 新增买盘边际下降。

这是卖点观察区，不是继续无脑追高区。

### 6.6 main_wave/acceleration/crowded -> divergence

条件：

- 龙头断板或放量滞涨。
- 题材池分化，扩散率下降。
- 新主线吸走涨停和成交额。
- 利好新闻继续出现但股价反馈变弱。

### 6.7 divergence -> fading

条件：

- leader_pool 普遍跌破短期强势结构。
- 题材扩散率继续下降。
- 成交额缩小或放量下跌。
- 催化不再产生正反馈。

### 6.8 fading -> dormant

条件：

- 题材退潮后进入沉寂。
- 核心逻辑未被证伪。
- 股票池估值和筹码完成冷却。

### 6.9 dormant -> resurrection

必须同时满足：

- 历史上有过有效波段，或产业逻辑长期未兑现。
- 沉寂时间达到阈值。
- 新催化或同类催化密度重新上升。
- 关联股池资金重新回流。
- leader_pool 重新形成。
- 前次卡位主线降温，或市场出现题材真空。
- 基本逻辑未破坏。
- 人工工作台允许推送，或无人工否决。

复活画像字段：

- `first_wave_return`
- `first_wave_duration`
- `drawdown_after_peak`
- `dormancy_days`
- `previous_blocker_theme`
- `current_blocker_strength`
- `chip_cooling_score`
- `memory_recognition_score`

## 7. Market Attention Router

Market Attention Router 是全市场卡位和轮动中枢。

输入：

- 全市场股票涨跌幅。
- 全市场成交额变化。
- 行业/概念映射。
- 题材股池。
- 涨停/大涨/跌停/大跌数量。
- 龙头高度。
- 大盘状态。
- 消息催化密度。

输出：

```json
{
  "timestamp": "2026-06-15T10:30:00+08:00",
  "market_attention_state": "concentrated|rotating|vacuum|retreating|panic|broad_risk_on",
  "leading_themes": [],
  "fading_themes": [],
  "crowded_themes": [],
  "rotation_candidates": [],
  "blocked_themes": [],
  "released_themes": [],
  "vacuum_score": 0.0,
  "risk_appetite": 0.0,
  "notes": []
}
```

核心用途：

- 判断某题材是否被更强主线卡位。
- 判断老题材复活是否有市场空间。
- 判断高位主线是否拥挤。
- 判断资金是否从 A 题材迁移到 B 题材。

## 8. 人机结合控制层

用户接受“LLM 不能单独触发状态变化”，但需要人机结合。ThemeFlow 设计一个 Human Control Plane。

### 8.1 人的权限

人可以：

- 确认系统信号。
- 否决系统信号。
- 将 P1 升级为 P0 或降级为 P3。
- 给题材补充外部证据。
- 修改关联股池。
- 标注错过机会。
- 标注假信号。
- 手动创建题材。
- 手动把题材加入重点观察。

### 8.2 人不能做什么

人不能静默修改历史报表。任何人工修改必须写入 HumanDecision 和 EvidenceLedger。

### 8.3 人机结合信号流程

```text
系统检测状态变化
-> 生成 machine_signal
-> 若优先级 P0/P1/P2，进入 review_queue
-> 人可以 approve / reject / adjust
-> 推送 final_signal
-> 盘后 outcome 回灌
-> 比较 machine_signal 与 human_adjusted_signal 的收益差
```

### 8.4 人工反馈的价值

每次人工判断都要被评估：

- 人工确认后收益是否更好？
- 人工否决的信号是否真的失败？
- 人工升级的信号是否超额？
- 人工加入的证据是否改善后续判断？

ThemeFlow 不是让人替系统背锅，而是让人类经验变成可统计资产。

## 9. LLM 路由

模型全部配置化，Codex 和 Claude 都通过中转站 OpenAI-compatible 协议接入。

任务分层：

| 任务 | 默认模型 | 可否独立触发交易状态 |
|---|---|---|
| message_extract | Gemini/Codex fast | 否 |
| event_normalize | Codex | 否 |
| theme_match | Codex | 否 |
| thesis_update | Codex | 否 |
| pool_proposal | Codex | 否 |
| state_explain | Claude/Codex | 否 |
| resurrection_review | Codex | 否 |
| human_briefing | Codex/Claude | 否 |
| report_render | Gemini/讯飞 | 否 |

规则：

```text
行情和资金证据触发状态，LLM 负责抽取、补全、解释和提出疑点。
```

LLM 输出必须结构化，必须入 EvidenceLedger，不能直接覆盖状态。

## 10. 关联股池构建

采用全市场混合构建：Qeyes 板块映射 + LLM 候选 + 行情响应淘汰。

流程：

1. 从 `big_table.csv` 建立全市场行业/概念图谱。
2. 每个事件根据行业、概念、关键词映射候选池。
3. LLM 根据 thesis 补充可能遗漏的独立逻辑股。
4. 池子分为 `core_pool`、`watch_pool`、`beneficiary_pool`、`risk_pool`。
5. 使用历史响应、RS、成交额、扩散率动态调整权重。
6. 每次调整写入 `pool_changes.jsonl`。

每只股票进入池子必须有 `pool_reason`：

- 板块映射
- LLM 候选
- 历史联动
- 当日资金选择
- 人工添加

## 11. 数据源与复用策略

ThemeFlow 放在 `C:\share\trade\themeflow`。

只读复用：

- `F:\share\trade_data\market\d\*.csv`
- `F:\share\trade_data\market\classified\big_table.csv`
- `F:\share\trade_data\info\signals\*.json`
- `F:\share\trade_data\info\raw\*.json`
- `F:\share\trade_data\info\telegram_messages\Financial_Express.json`
- `F:\share\trade_data\info\rss_messages\*.json`
- `F:\share\trade_data\info\sector_list.json`

ThemeFlow 自己维护：

- `data/messages.duckdb`
- `data/events.duckdb`
- `data/themes.duckdb`
- `data/attention.duckdb`
- `data/signals.duckdb`
- `data/outcomes.duckdb`
- `reports/`

原则：

- 不写 Qeyes 数据目录。
- 不修改 Claude 的 `catalyst`。
- 不依赖 Qeyes Python 模块作为运行时库，只读其数据格式。
- 可以借鉴 Qeyes 读取逻辑，但实现放在 ThemeFlow 自己代码内。

## 12. 全量冷启动

冷启动不是关键题材抽样，而是全量市场重建。

### 12.1 数据质量审计

对所有历史数据做审计：

- 日期覆盖。
- 文件大小异常。
- JSON 可解析性。
- 字段完整性。
- 重复消息。
- 缺口日期。
- 题材覆盖密度。
- 行情可用性。

产物：

```text
reports/data_quality/cold_start_audit.md
reports/data_quality/missing_dates.json
reports/data_quality/regenerate_plan.json
```

### 12.2 全量导入

导入所有可用历史 signals、raw、telegram、rss。

### 12.3 缺口重抽

缺失或异常日期必须从 raw/telegram/rss 重新抽取。

### 12.4 全量题材重建

不是按预设题材列表，而是自动聚类生成全市场题材库。

聚类维度：

- 行业。
- 概念。
- 关键词。
- 事件类型。
- 受益链条。
- 股票池响应。
- 历史同涨同跌关系。

### 12.5 验收案例

MLCC、物理 AI、人形机器人、光模块、CPU 只是验收样本，不是范围边界。

验收时必须能回答：

- MLCC 第一波何时启动，何时被卡位，何时退潮，何时复活。
- 物理 AI 早期为什么只观察不买，后期为什么升级为 ignition/main_wave。
- 光模块/CPU 何时成为卡位其他题材的主线。

## 13. 信号规范

信号只来自状态转换或人工确认后的状态转换。

```json
{
  "signal_id": "sig_20260615_theme_resurrection",
  "theme_id": "theme_xxx",
  "signal_type": "STRONG_BUY|BUY|HOLD|REDUCE|EXIT|WATCH|REJECTED",
  "priority": "P0|P1|P2|P3|P4",
  "from_state": "dormant",
  "to_state": "resurrection",
  "triggered_at": "2026-06-15T10:30:00+08:00",
  "expected_horizon": "T+5_to_T+10",
  "leader_pool": [],
  "sector_equal_pool": [],
  "evidence_ids": [],
  "counter_evidence_ids": [],
  "human_decision_id": null,
  "why_now": "说明为什么是现在，而不是上一次新闻出现时",
  "failure_condition": [],
  "not_trade_if": []
}
```

每条 P0/P1/P2 必须包含：

- `why_now`
- `evidence_ids`
- `counter_evidence_ids`
- `failure_condition`
- `expected_horizon`
- `leader_pool`

## 14. Telegram 与人机工作流

推送分级：

| 等级 | 触发 | 处理 |
|---|---|---|
| P0 | resurrection | 进入人工确认队列，同时高亮推送 |
| P1 | ignition | 进入人工确认队列，同时高亮推送 |
| P2 | divergence/fading/crowded | 立即推送风险提示 |
| P3 | 盘前/盘后全市场摘要 | 定时推送 |
| P4 | seedling/watching/dormant 微变化 | 不推送，只入库 |

Telegram 消息必须短，但链接到本地报表详情。

P0/P1 推送内容：

- 题材名。
- 当前状态变化。
- 为什么现在。
- 龙头池。
- 板块等权强度。
- leader_pool 强度。
- 卡位关系。
- 反证。
- 失效条件。
- 人工操作按钮或指令格式。

## 15. 报表与归档

目录：

```text
C:\share\trade\themeflow\reports\
  daily\YYYY-MM-DD\
    snapshot_pre_market.json
    snapshot_post_market.json
    signals.jsonl
    evidence_ledger.jsonl
    human_decisions.jsonl
    market_attention.json
    outcomes.jsonl
    report.md
  intraday\YYYY-MM-DD\HH-MM\
    snapshot.json
    signals.jsonl
    evidence_ledger.jsonl
    market_attention.json
  theme_history\<theme_id>\
    meta.json
    thesis.md
    catalysts.jsonl
    evidence_ledger.jsonl
    state_transitions.jsonl
    human_decisions.jsonl
    pool_changes.jsonl
    outcomes.jsonl
  data_quality\
    cold_start_audit.md
    regenerate_plan.json
  backtest\
    run_YYYY-MM-DD_HH-MM\
```

所有历史快照只增不改，保证 point-in-time。

## 16. 回测和评估

回测必须同时计算：

1. 板块等权收益。
2. leader_pool 等权收益。
3. 相对大盘超额收益。
4. 相对最强主线超额收益。
5. 最大回撤。
6. 信号胜率。
7. 盈亏比。
8. 卡位判断正确率。
9. 退潮规避收益。
10. 人工调整收益差。

不同信号使用不同周期：

- ignition：T+1、T+3、T+5。
- resurrection：T+3、T+5、T+10。
- main_wave：持有期收益和回撤。
- divergence/fading：后续 T+1/T+3 跌幅规避。
- crowded：追高风险验证。
- fake_rebound：过滤成功率。

## 17. 一次性交付范围

ThemeFlow 不采用 MVP 分期。完整交付必须包含：

1. 工程骨架、配置、日志、CLI。
2. OpenAI-compatible 中转站 LLM provider。
3. Gemini provider。
4. LLM task router。
5. Qeyes 数据只读读取。
6. TDX 实时行情读取。
7. 全市场 Universe 构建。
8. 全量历史数据质量审计。
9. 全量冷启动导入和缺口重抽。
10. 全量题材自动发现和聚类。
11. 题材 thesis 构建和更新。
12. 关联股池混合构建。
13. Market Attention Router。
14. 生命周期状态机。
15. ignition 检测。
16. resurrection 检测。
17. crowded/divergence/fading/fake_rebound 检测。
18. Human Control Plane。
19. Telegram 分级推送。
20. point-in-time 报表归档。
21. Outcome 回灌。
22. 回测引擎。
23. 参数校准。
24. 完整文档。
25. 测试和验收脚本。

可以并行建设，但不能在设计上把核心能力降级为“以后再做”。

## 18. 验收标准

系统完成时必须通过以下验收：

### 18.1 全市场覆盖验收

- 能读取全 A 股票宇宙。
- 能读取行业/概念映射。
- 能从历史信息自动生成完整题材库。
- 能生成全市场注意力地图。

### 18.2 题材生命周期验收

- 对任意题材能展示完整状态历史。
- 每次状态变化都有证据和反证。
- 每条信号都有失效条件。

### 18.3 案例验收

- MLCC：能还原首波、卡位、退潮、沉寂、复活。
- 物理 AI/人形机器人：能解释早期不买、资金确认后升级。
- 光模块/CPU：能识别其作为强主线卡位其他题材。

### 18.4 人机结合验收

- 人工确认、否决、升级、降级都能入库。
- 人工改动不能覆盖历史，只能追加记录。
- 能比较机器信号和人工调整后的收益差。

### 18.5 回测验收

- 每条信号能计算板块等权和 leader_pool 等权收益。
- 能计算相对大盘和相对最强主线超额收益。
- 能输出卡位判断正确率。

## 19. 不变量

- 不改 `C:\share\trade\catalyst`。
- 不写 `F:\share\trade_data`。
- 不把新闻重要性当交易信号。
- 没有资金确认，不输出 BUY。
- LLM 不能单独触发交易状态。
- 人工干预必须入 HumanDecision。
- 每条信号必须有 EvidenceLedger。
- 每次状态变化必须有 failure_condition。
- 历史报表只增不改。
- 回测必须 point-in-time。
- 系统面向全市场，不以少数题材为边界。

## 20. 当前仍需确认

1. 新项目名 `themeflow` 是否保留，还是改成更大的名字。
2. Human Control Plane 首版形态：Telegram 指令、命令行、还是本地 Web 工作台。
3. 全量冷启动的历史范围：从现有最早数据开始，还是尝试向 Telegram/RSS 继续补 2026-01 之前。
4. 交易信号是否只到题材和股池层面，还是需要输出单股优先级。
5. 参数校准是否允许系统自动调权，还是所有权重调整都需要人工确认。
