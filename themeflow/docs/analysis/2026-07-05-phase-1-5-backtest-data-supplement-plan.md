# 2026-07-05 Phase 1.5 回测结论与补充数据方案

## 目标边界

本文件保存 Phase 1.5 情绪影子回测的当前结论，并给出补充数据方案。目标不是调出一组参数证明“冰点到回暖”一定成立，而是用更充分、更干净的数据判断这个方向是否存在稳定可用的参数窗口。

执行边界保持不变：

- 只作为 `sentiment_shadow_backtest` / 情绪影子验证使用。
- 不影响现有 `second-wave-backtest` 默认行为。
- 不改正式信号中心、工作台今日信号、筛选结果。
- 不改当前已应用的二波参数。
- 不让 GUI 的“应用参数”使用情绪窗口参数。
- 报告和 GUI 展示可以出现，但必须标记为“影子验证，不可应用”。

## 当前回测结论

当前 `shadow_20260704_130732` 的 `no_stable_window` 结论不能解释为“情绪冰点到回暖方向被证伪”。更准确的结论是：当前验证框架和数据窗口不足以支持有效判断。

核心证据：

- `baseline_source=defaults`，没有传入当前实际应用的二波参数。默认基线在本窗口 `selected_count=0`，导致 baseline precision/recall 的对照意义不足。
- baseline 为 0 不是唯一问题。5,668,704 个 shadow candidate 中 `any_selected_count=0`，说明参数空间和样本分布存在硬错配。
- `sentiment_percentile_max` 当前最大值为 60，但本批有效情绪样本 L=10 的 `sentiment_percentile` 基本在 78-83，`<=60` 覆盖率为 0。
- `warming_delta_min` 当前最小值为 0.02，只有约 27% 样本能通过最松条件。
- 样本高度集中：4023 个样本中，2026-06-19 有 2712 个，2026-06-15 有 954 个，2026-06-16 有 315 个，前三天约占 99%。这种分布下 walk-forward 稳定性没有统计意义。
- 结果回放 bug 已由 Claude 修复：第二轮已能 replay T+3/T+5/T+10 outcome，`resurrection_positive_count=1133`，说明问题不再是 outcome 全缺失。
- 当前情绪结构 `proxy_ratio=1.0`，即全部来自日线涨停代理，不是真实 Qeyes 盘中涨停/封板过程。
- `data_status == complete` 尚未作为所有指标的硬口径，未成熟样本会污染 precision、recall、收益和回撤解释。

因此，当前推荐结论是：

1. Phase 1.5 仍应保留为独立研究，不进入正式系统。
2. 先修数据审计、基线和样本口径，再考虑扩展参数空间。
3. 不能直接采用“把 `sentiment_percentile_max` 放到 100 后重跑”的简单方案。高 percentile 成功如果存在，更可能是“高热延续”而不是“冰点回暖”。
4. 后续应分层诊断 `<=60`、`60-80`、`80-100` 等情绪区间，明确每层代表的市场语义。

## 已遍历项目和可复用能力

已核查 `C:\share\trade` 下的相关项目，重点结论如下。

| 项目 | 可复用能力 | 对 Phase 1.5 的意义 |
|---|---|---|
| `C:\share\trade\themeflow` | 二波回测、情绪影子回测、日线 outcome replay、GUI 数据健康、历史二波 backfill | 当前 Phase 1.5 主系统，但情绪结构只读 `market\d` 日线代理 |
| `C:\share\trade\Qeyes` | pytdx 多服务器、日 K/分笔下载、盘中 quote、涨停监控、Qeyes review、limit_up_alerts | 可补实时/历史 tick、盘中涨停报警、复盘情绪数据 |
| `C:\share\trade\qtfw` | candidate tick sidecar、AkShare 竞价 sidecar、Eastmoney 涨停池 real sidecar、全策略回测数据审计 | 已经有大量真实 sidecar，优先复用，避免重复采集 |
| `C:\share\trade\market_regime` | 指数多周期 K 线缓存、pytdx 指数补齐 | 可补指数/benchmark 数据，尤其比 themeflow 当前指数候选更稳 |
| `C:\share\trade\hyty` / `infolib` | 信息面信号、行业信念、Telegram/RSS 报告解析 | 可补题材/催化信号来源，但历史 PIT 质量需单独标注 |
| `C:\share\trade\invest` | 行业/个股评分、sector history、daily report | 可补行业评分和题材上下文，覆盖从 2026-05-10 到 2026-07-03 |

统一数据根目录已确认是 `F:\share\trade_data`，Qeyes 的 `configure.yaml` 也指向 `F:/share/trade_data/market/`。

## 当前数据覆盖摘要

### 行情日线

路径：`F:\share\trade_data\market\d`

- 文件数：4893。
- 2026-03-02 到 2026-07-03 覆盖 85 个有效交易日。
- 2026-05-06 到 2026-07-03 覆盖 42 个有效交易日。
- 每日有效股票数约 4424 到 4467。
- 关键异常：2026-06-19 在日线有效行数为 0，但 `themeflow/reports` 里有 2026-06-19 信号。该日期是周五且疑似端午休市日，应先用交易日历确认。若确认为非交易日，不应补行情，而应把该日信号过滤或映射到下一交易日，避免把非交易日信号当成行情缺失。

### 分笔 / tick

原始路径：`F:\share\trade_data\market\t`

- 总覆盖 127 个日期目录，最新到 2026-05-29。
- 2026-05-06、05-07、05-08 有约 4154-4155 个文件。
- 2026-05-29 原始 tick 只有 1 个文件。
- 2026-06-01 到 2026-07-03 基本没有原始 tick 覆盖。

QTFW sidecar 路径：`F:\share\trade_data\qtfw\sidecar\ticks`

- 2026-03-02 到 2026-05-29 覆盖 61 个交易日。
- 2026-05-11 到 2026-05-29 每日约 215-295 个候选 tick 文件。
- 2026-06-01 到 2026-07-03 尚未补。

### 真实涨停/封板过程

Qeyes 盘中涨停报警路径：`F:\share\trade_data\qeyes\data\limit_up_alerts`

- 覆盖 21 天：2026-05-13 到 2026-07-03。
- 有明显日期缺口，例如 2026-06-17 到 2026-07-02 只有 2026-07-03 有报警文件。
- 这是盘中真实报警数据，但不是连续完整历史。

QTFW Eastmoney 涨停池 sidecar：`F:\share\trade_data\qtfw\sidecar\real\limit_pool`

- 2026-03-02 到 2026-05-29 覆盖 61 个交易日。
- 包含首次封板时间、最后封板时间、炸板次数、封板资金、连板高度、行业等字段。
- 2026-06-01 到 2026-07-03 尚未补。

### 竞价数据

路径：`F:\share\trade_data\qtfw\sidecar\auction`

- 当前只有 2026-05-12 到 2026-05-29 的少量候选文件。
- 该数据对 Phase 1.5 不是第一优先级，但对“买点是否能真实成交”和一进二/封板策略很重要。

### 复盘/情绪/题材上下文

Qeyes review：`F:\share\trade_data\qeyes\outputs\review`

- 2026-04-16 到 2026-07-03 有 57 天 review 输出。
- 2026-05-01 到 2026-07-03 交易日基本覆盖，可用于盘后市场情绪、板块流、连板结构和候选池。

信息面信号：`F:\share\trade_data\info\signals`

- 2026-04-10 到 2026-07-05 覆盖 75 天。
- 这比 `themeflow/reports/daily` 的 2026-06-15 起始范围更长，应优先用于扩展历史二波样本来源。

Telegram 报告：`F:\share\trade_data\info\telegram_messages\reports`

- 2026-05-14 到 2026-07-04 覆盖 48 天。

Invest 行业/个股上下文：

- `F:\share\trade_data\invest\daily`：2026-05-10 到 2026-07-03，37 天。
- `F:\share\trade_data\invest\history\sector_*.json`：2026-05-10 到 2026-07-03，37 天。
- `F:\share\trade_data\invest\history\performance_*.json`：2026-05-10 到 2026-07-03，37 天。
- `F:\share\trade_data\info\belief` 当前约 548 个板块信念文件。

### Themeflow 自身二波源信号

路径：`C:\share\trade\themeflow\reports`

- `reports/daily`：2026-06-15 到 2026-07-03，15 天。
- `reports/intraday`：2026-06-16 到 2026-07-03，14 天。
- 这解释了当前 Phase 1.5 样本短、集中、walk-forward 不可靠的主要原因。
- `data/memory/effectiveness_history.jsonl` 已存在，约 46 MB，`theme_memory.jsonl` 约 93 MB，可用于历史二波 backfill。

## 可自动补齐的数据

### 1. 日线 OHLCV

可自动补齐。

来源：

- `C:\share\trade\Qeyes\multi_server_data_fetcher.py --type k`
- `Qeyes.main.py rk`
- `F:\share\trade_data\market\d` 已有大部分数据，可做增量校验和缺口补齐。

补齐策略：

- 先做逐日逐代码有效行审计，不只看文件是否存在。
- 对 2026-06-19 这类“报告有信号但日线无有效行”的日期优先回补。
- 对指数候选 `000001`、`399300`、`399001`、`399006` 当前 stale 的问题，优先使用 `market_regime` 的 pytdx 指数缓存能力或补齐 `market\d` 指数文件；当前系统 fallback 到 `000905` 是可运行，但不是最完整状态。

### 2. outcome replay

可自动补齐。

来源：

- `themeflow.backtest.replay.replay_outcomes_from_market`
- 当前 Claude 已把 shadow 回测改成运行时 replay T+3/T+5/T+10。

补齐策略：

- 每次 shadow 回测前自动检查 horizon 所需未来交易日是否存在。
- 只把 `data_status == complete` 的样本纳入核心指标。
- 未成熟样本单独列出，不参与 precision、recall、收益率、回撤排名。

### 3. 历史二波源信号扩展

可部分自动补齐。

来源：

- `F:\share\trade_data\info\signals`，从 2026-04-10 起。
- `C:\share\trade\themeflow\data\memory\effectiveness_history.jsonl`
- `themeflow.backfill.local.backfill_local_signals`
- `themeflow.second_wave.data_prep.prepare_second_wave_backtest_data`
- `themeflow.second_wave.historical.build_historical_second_wave_signals`

补齐策略：

- 对 2026-05-01 到 2026-06-14 先从 `info\signals` 和 memory 生成 historical backfill 二波样本。
- 标记为 `historical_backfill_proxy`，不能与原生 `reports/daily`、`reports/intraday` 混为同一质量。
- 回测报告按 source type 分层统计：native、historical_backfill_proxy、legacy。

### 4. Qeyes review 情绪/复盘结构

可自动接入已有数据，必要时可自动补当日/近端。

来源：

- `F:\share\trade_data\qeyes\outputs\review`
- `C:\share\trade\qtfw\backtest\review_provider.py`
- `C:\share\trade\Qeyes\review_collector_cli.py`

补齐策略：

- 优先读取已有 review，不重复采集。
- 对同日盘后生成的 review 标记为 `real_after_close`。
- 对非同日生成或历史重跑生成的 review 标记为 `reconstructed_review`。
- 可用于替代一部分日线代理情绪：涨停家数、跌停家数、封板率、最高板、板块流。

### 5. 真实涨停池 sidecar

可自动补齐到较高质量，但需要网络接口可用。

来源：

- `C:\share\trade\qtfw\data\real_sidecar.py`
- AkShare / Eastmoney `stock_zt_pool_em`
- 已有 `F:\share\trade_data\qtfw\sidecar\real\limit_pool` 到 2026-05-29。

补齐策略：

- 对 2026-06-01 到 2026-07-03 运行 real sidecar 增量补齐。
- 补齐后优先让 Phase 1.5 的情绪结构读取 real limit_pool，日线结构只作为 fallback。
- 数据质量分层：`real_limit_pool` > `qeyes_intraday_alerts` > `qeyes_review_after_close` > `daily_proxy`。

### 6. 候选 tick sidecar

可自动补齐候选集，不建议全市场暴力补。

来源：

- `C:\share\trade\qtfw\data\completion.py`
- `C:\share\trade\qtfw\data\tick_backfill.py`
- `C:\share\trade\Qeyes\tdx_connection_pool.py`

补齐策略：

- 对二波候选、当日涨停/昨日涨停、review flow candidates、top amount/top mover 做候选 tick 回补。
- 写入 `F:\share\trade_data\qtfw\sidecar\ticks`，不改 raw market 数据。
- 用于验证真实触发时间、首次封板附近量价，而不是 Phase 1.5 的第一优先情绪指标。

### 7. 竞价 sidecar

可对候选股自动补齐，覆盖率有限。

来源：

- `C:\share\trade\qtfw\data\auction_sidecar.py`
- AkShare Sina 历史分时接口。

补齐策略：

- 只对候选集补。
- 缺失时明确标记，不合成竞价数据。

## 需要用户或外部数据协助的部分

以下数据不能仅靠现有本地数据完整复原，或者复原质量不足以作为“真实历史”：

- 缺失日期的真实 Qeyes 盘中 limit_up_alerts。没有当时运行的报警日志时，只能用 tick/涨停池重建，不能恢复完整盘中触发序列和当时系统状态。
- 历史盘口队列、封单排队、逐档委托变化。普通 TDX 历史成交和日线不能还原完整 Level-2。
- 盘中特定刷新点的全市场 quote 快照，例如 09:35、09:45、10:00 等。如果当时没有保存，只能用分笔/分钟线近似重建。
- 新闻/催化的严格 PIT 时间戳。`info\signals` 和 Telegram 报告可用，但若历史文件是后处理生成，需要标注为 proxy。
- 人工确认的题材归因和事件标签。系统可聚类和提取，但“这个题材当时市场是否认可”仍可能需要人工复核样本。
- AkShare/Eastmoney 历史接口无法返回的日期或字段，需要用户提供商业数据源、导出文件或允许接入新的外部接口。

## 补充数据执行方案

### 阶段 1：统一数据审计，不先采集

先新增或运行一个数据审计流程，输出到 `reports/backtest/data_audit/`：

- 日线按日期统计有效股票数，列出低于 3000 的日期。
- benchmark/index 逐代码检查最新日期、有效行数和 stale 原因。
- Qeyes limit_up_alerts 覆盖日期和每日日志条数。
- qtfw real limit_pool 覆盖日期、字段完整度。
- qtfw tick sidecar 覆盖日期、候选文件数。
- Qeyes review 覆盖日期、是否同日盘后生成。
- info/invest/hyty 信号和行业上下文覆盖日期。
- themeflow native 二波源信号覆盖日期、source type、样本集中度。

审计结论应先分三类输出：`ready`、`auto_backfillable`、`needs_user_or_external_data`。

### 阶段 2：补日线和 benchmark

优先补：

- 2026-06-19 的市场日线。
- stale 的指数候选：`000001`、`399300`、`399001`、`399006`。
- 任意回测区间内 `market\d` 有文件但有效行低于阈值的日期。

补完后重新 replay outcome，确认 `missing_outcome` 只来自 horizon 未成熟，而不是日线缺失。

### 阶段 3：扩展二波样本窗口

优先用已有数据，不重复抓取：

- `F:\share\trade_data\info\signals` 从 2026-04-10 起已有。
- `F:\share\trade_data\invest` 从 2026-05-10 起已有。
- `F:\share\trade_data\qeyes\outputs\review` 从 2026-04-16 起已有。
- `themeflow\data\memory\effectiveness_history.jsonl` 已有。

建议先将 Phase 1.5 的有效窗口扩展到 2026-05-10 到 2026-07-03。更早的 2026-04-10 到 2026-05-09 可做辅助研究，但 invest 覆盖不足，需分层展示。

### 阶段 4：补真实涨停结构

对 2026-06-01 到 2026-07-03 运行 qtfw real sidecar 增量补齐。

补齐后，Phase 1.5 情绪结构应按优先级读取：

1. qtfw real limit_pool：真实涨停池字段。
2. Qeyes limit_up_alerts：真实盘中报警，但覆盖不连续。
3. Qeyes review：盘后真实复盘摘要。
4. market daily proxy：最后 fallback。

报告中必须展示每个交易日使用的数据源和 `is_proxy` 比例。

### 阶段 5：候选 tick/竞价补齐

只在候选集层面补，不做全市场重复采集：

- 二波候选池。
- 真实涨停池里的涨停股。
- Qeyes review flow candidates。
- top turnover / top move。

用于验证“买点是否可交易”和“盘中触发时间”，不作为 Phase 1.5 证明成立的核心条件。

### 阶段 6：重跑影子验证

满足以下条件后再重跑：

- 有效交易日不低于 30 个，推荐 40-60 个以上。
- top 3 日期样本占比低于 40%，否则只输出诊断，不给稳定窗口结论。
- baseline 使用当前 applied 二波参数，并同时报告 default baseline。
- 只用 `data_status == complete` 参与主指标。
- 情绪特征质量分层：real / reconstructed / proxy。
- shadow 参数结果按情绪层分段报告：`<=60`、`60-80`、`80-100`。

排名指标以稳定性、回撤、precision、recall、交易次数约束为主，不以单点收益最高为主。

## 推荐优先级

1. 先做数据审计报告和数据质量门禁。
2. 补 2026-06-19 日线与 stale benchmark/index。
3. 用已有 `info\signals`、`invest`、`qeyes review`、`effectiveness_history` 扩展二波历史样本。
4. 补 2026-06-01 到 2026-07-03 的 qtfw real limit_pool。
5. 让 Phase 1.5 读取 real limit_pool / review / proxy 分层情绪结构。
6. 再跑 Phase 1.5 shadow，并输出“可证实 / 不可证实 / 数据仍不足”的结论。

## 当前不建议做的事

- 不建议直接把 `sentiment_percentile_max` 扩到 100 后把结果当成 Phase 1.5 成立。
- 不建议把日线代理情绪当成完整真实情绪。
- 不建议全市场补 tick，成本高且对 Phase 1.5 首轮判断收益不成比例。
- 不建议把 historical backfill proxy 和 native intraday signals 混在一起排名。
- 不建议把未成熟 horizon 样本纳入主指标。

## 2026-07-05 补充评估：哪些数据我可以自己补齐

本节按“能直接补 / 能补但需授权或依赖 / 不能完整补”重新评估，交易数据优先使用 pytdx 和 `C:\share\trade` 下已有系统功能。

### 可以由我直接补齐或修复口径

1. 交易日历口径

   - 可做：用 `market\d` 实际全市场日线、benchmark 日线和本地交易日判断生成回测交易日历。
   - 对 2026-06-19 这类异常，先判定是否为非交易日。若非交易日，不补行情，只修正回测源信号日期口径。
   - 所需功能：`themeflow.market.qeyes_reader`、`themeflow.second_wave.data_prep`、`Qeyes.tradeday`。

2. outcome replay 和完整样本过滤

   - 可做：用 `themeflow.backtest.replay.replay_outcomes_from_market` 从 `F:\share\trade_data\market\d` 自动重放 T+3/T+5/T+10。
   - 可做：把主指标限定为 `data_status == complete`，未成熟样本单独报告。
   - 不需要外部数据。

3. 二波历史样本 backfill

   - 可做：复用 `F:\share\trade_data\info\signals`、`themeflow\data\memory\effectiveness_history.jsonl` 和 `themeflow.backfill.local.backfill_local_signals` 生成历史二波 proxy 样本。
   - 可覆盖：大致从 2026-05-10 到 2026-07-03 形成更可用的研究窗口；2026-04-10 到 2026-05-09 可做低质量辅助层。
   - 限制：只能标记为 `historical_backfill_proxy`，不能伪装成当时原生盘中信号。

4. Qeyes review 接入

   - 可做：读取已有 `F:\share\trade_data\qeyes\outputs\review`，补充涨停家数、跌停家数、封板率、最高板、板块流等盘后情绪字段。
   - 所需功能：`C:\share\trade\qtfw\backtest\review_provider.py`。
   - 不需要重复采集已有日期。

### 我可以补齐，但需要联网或依赖可用

1. 全市场日 K / 个股日线

   - 首选工具：`C:\share\trade\Qeyes\main.py rk 300` 或 `C:\share\trade\Qeyes\multi_server_data_fetcher.py --type k`。
   - 数据源：pytdx。
   - 当前本机 `.venv-runtime` 里 `pytdx` 已安装，但 `PyYAML`、`requests` 不在该环境；Qeyes 脚本需要这些依赖时，应使用项目既有 `uv --with ...` 方式或安装依赖。
   - 我在沙箱内测试 `pytdx` 连接默认服务器未成功；继续联网测试需要你的显式授权。

2. 指数/benchmark 数据

   - 首选工具：`C:\share\trade\market_regime\market_regime\data_provider.py`，用 pytdx `get_index_bars` 写入 `F:\share\trade_data\market_regime` 旁路缓存。
   - 可补：`000001`、`399300`、`399001`、`399006` 这些当前 stale 的候选指数。
   - 后续可再同步到 themeflow benchmark 使用口径，或让 themeflow 直接读取 market_regime cache。

3. 候选 tick

   - 首选工具：`C:\share\trade\qtfw\data\completion.py` 和 `C:\share\trade\qtfw\data\tick_backfill.py`。
   - 数据源：通过 Qeyes 的 `QeyesHistoryTickFetcher` 走 pytdx 历史分笔。
   - 建议只补候选集：二波候选、真实涨停池、Qeyes review flow candidates、top amount/top mover。
   - 不建议全市场补 6 月到 7 月 tick，成本高，且 Phase 1.5 第一阶段不需要全市场 tick。

4. 当日或近端 Qeyes review

   - 工具：`C:\share\trade\Qeyes\review_collector_cli.py --date YYYYMMDD`。
   - 数据源：pytdx + Qeyes review collector。
   - 适合补盘后复盘摘要；历史日期如果不是当日生成，需要标记为 `reconstructed_review`。

5. qtfw real limit_pool

   - 工具：`C:\share\trade\qtfw\data\real_sidecar.py --start 2026-06-01 --end 2026-07-03`。
   - 数据源：AkShare / Eastmoney `stock_zt_pool_em`。
   - 当前 `.venv-runtime` 没有 `akshare`，需要使用 qtfw 原先的 `uv --with akshare ...` 命令或安装依赖。
   - 这不是 pytdx，但已有系统已经封装好，且能提供首次封板时间、炸板次数、封板资金等 pytdx 日线不能提供的字段。

### 不能由我完整补齐的数据

1. 缺失日期的真实 Qeyes 盘中 `limit_up_alerts`

   - 如果当日没有运行 Qeyes 涨停监控并写入日志，就不能恢复“当时系统看到的真实报警流”。
   - 可替代：用 real limit_pool、tick、review 重建近似结构，但必须标记为 reconstructed。

2. 历史盘口队列和逐档委托

   - 已确认本地没有历史 Level-2 / 封单队列 / 逐档盘口数据。
   - 该项不再列为“待补齐数据”，而是固定标记为 `unavailable_non_blocking`。
   - 对 Phase 1.5 的影响：不能验证真实排队成交、封单实时变化和逐档盘口强弱，但不阻塞“冰点到回暖情绪窗口是否稳定”的统计验证。
   - 替代口径：使用 real limit_pool 的首次封板时间、最后封板时间、炸板次数、封板资金、连板数，以及候选 tick 近似验证可交易性。

3. 固定盘中刷新点的全市场 quote 快照

   - 如果当时没有按 09:35、09:45、10:00 等时间点保存快照，后续只能用 tick/分钟线近似回放。
   - 不能恢复当时 quote API 返回的完整状态。

4. 严格 PIT 新闻/催化标签

   - 本地 `info\signals` 和 Telegram 报告可用，但如果是后处理生成，仍需标注为 proxy。
   - 人工题材归因、事件有效性标签仍建议人工抽样复核。

### 2026-07-05 实施结果

本轮已从“方案评估”推进到代码和数据层实施，边界仍然保持 Phase 1.5 影子验证，不污染正式二波系统。

已完成：

- 新增 `themeflow.second_wave.data_health.audit_shadow_data_readiness`，可输出 Phase 1.5 数据健康审计，分类为 `auto_backfillable`、`unavailable_data`、`blockers`、`warnings`。
- 新增 CLI：`second-wave-sentiment-data-audit`，支持 `--auto-fill`、`--no-fill-daily`、`--no-fill-real-limit-pool`、`--fill-review`、`--fill-candidate-ticks`。
- `run_sentiment_shadow_backtest` 增加 preflight 数据健康审计，产物写入 `sentiment_shadow_data_preflight.json`，并汇总进 `sentiment_shadow_data_audit.json`。
- `LimitStructureReader` 支持优先读取 `F:\share\trade_data\qtfw\sidecar\real\limit_pool`，缺失日期才 fallback 到 `market\d` 日线代理。
- Phase 1.5 源信号增加交易日过滤：使用 `market\d` 实际有效交易日排除非交易日信号，不映射、不伪造交易日。
- 更新 `known_biases`：不再错误声明所有涨停结构都是日线 proxy；现在口径为 `real_limit_pool -> daily_proxy`。

已补齐数据：

- 使用 qtfw real sidecar / AkShare / Eastmoney 补齐 `2026-06-01` 到 `2026-07-03` 的真实涨停池。
- 命令：

```powershell
uv run --with akshare --with pandas --with requests --with openpyxl --with pytdx --with pyyaml --python C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe python -m qtfw.data.real_sidecar --data-root F:\share\trade_data --start 2026-06-01 --end 2026-07-03 --max-convertibles 0
```

- 结果：`written.limit_pool=24`，审计文件为 `F:\share\trade_data\qtfw\sidecar\real\audits\real_sidecar_20260601_20260703.json`。
- 重跑数据审计后，`real_limit_pool_missing_days` 已消失；剩余自动可补项主要是候选 tick 和历史二波源信号。
- 继续使用 qtfw candidate tick sidecar 补齐 `2026-06-01` 到 `2026-07-03` 候选分笔。dry-run 显示候选 6766 个，实际写入 6760 个，缺失 6 个，审计文件为 `F:\share\trade_data\qtfw\sidecar\audits\data_completion_20260601_20260703.json`。
- 重跑数据健康审计后，`candidate_ticks_missing_days` 已消失；剩余自动可补项仅为 `historical_second_wave_sources`，但该项已由回测前 `prepare_second_wave_backtest_data` 生成 historical proxy，风险在于源信号日期分布集中，而不是数据抓取缺口。

验证结果：

- 目标测试通过：

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_shadow_filters_non_trading_source_signals tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_data_readiness_marks_level2_unavailable_without_blocking tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_limit_structure_prefers_real_limit_pool_sidecar
```

- 扩展目标测试通过：

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_data_readiness_auto_fill_invokes_enabled_existing_system_commands tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_cli_sentiment_shadow_data_audit_writes_report tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_preflight_and_limit_structure_source_are_reportable_without_full_backtest tests.test_sentiment_shadow_backtest.SentimentShadowBacktestTests.test_shadow_result_marks_profiles_not_applicable
```

- 200 组合 smoke 回测命令：

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli second-wave-sentiment-shadow --project-root C:\share\trade\themeflow --config C:\share\trade\themeflow\configs\themeflow.json --horizons 3,5,10 --sample-scope all --optimizer-mode coarse_to_fine --max-combinations 200 --stage-a-samples 100 --top-n-walk-forward 20 --top-n-neighborhood 10 --max-workers 4 --parallel-backend process --start-date 2026-05-01 --end-date 2026-07-03
```

- smoke 产物：`C:\share\trade\themeflow\reports\backtest\sentiment_shadow\shadow_20260705_031756`
- 结果仍为 `no_stable_window`，但这只是 200 组合 smoke，不是完整参数结论。
- 数据质量改善明显：`proxy_ratio` 从此前的 `1.0` 降为 `0.141414`，说明真实涨停池已被 Phase 1.5 使用。
- 样本从 4290 降到 1554，因为非交易日过滤排除了 912 条源信号，其中 `2026-06-19` 排除 904 条。
- `2026-06-19` 在 `market\d` 中无有效交易行，属于非交易日/非有效交易日信号污染，不应补行情。

仍然存在的问题：

- 样本仍高度集中，top 日期为 `2026-06-15` 954 条、`2026-06-16` 315 条、`2026-05-22` 180 条，top 3 仍超过 40%。
- 这已经不是真实涨停池缺口或 6/19 非交易日问题，而是源信号构造/历史 backfill 分布集中问题。完整回测前仍应把该项作为稳定性风险。
- 当前 baseline 仍为 `defaults`，后续完整判断应传入当前实际 applied 二波参数，并同时报告 default baseline。
- 候选 tick 仍缺 `2026-06-01` 到 `2026-07-03`，但不建议全市场补；应在明确候选集合后补二波候选、涨停池、Qeyes review candidates。

### 结论

我可以自己完成第一轮补齐的主体工作：交易日历口径、日线/指数补齐、outcome replay、历史二波 proxy 样本、Qeyes review 接入、候选 tick 补齐。需要你授权或提供环境支持的部分主要是联网 pytdx 测试、AkShare/Eastmoney real limit_pool 补齐，以及必要依赖安装。

真正需要你帮助的是：确认是否允许联网抓取/安装依赖，以及是否有历史 Level-2、盘中 quote 快照、缺失日 Qeyes 报警日志或人工题材标签。
