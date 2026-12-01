# ThemeFlow Algorithms

本文档记录 ThemeFlow 当前实现的核心算法、规则、输入输出和失败保护。算法目标不是让每条新闻都被解释，而是把资金愿意确认的题材状态转换识别出来。

## 1. 多源去重和 cold start

输入：

- `signals`
- `raw`
- `telegram`
- `rss`
- `market_root`

输出：

- `themes`
- `storylines`
- `actionable_storylines`
- `source_breakdown`

当前实现思路：

1. 标准化不同来源的消息字段。
2. 使用文本 hash 和近似字段做跨源去重。
3. 将消息映射为事件线索。
4. 根据概念、行业、关键词、方向聚合成 storyline。
5. 为 storyline 构建 thesis 和 resurrection_profile。

局限：

- 目前不是 embedding 语义聚类。
- 事件原子结构仍偏粗。
- 同义题材和父子题材仍可能重复。

## 2. 题材股池构建

输入：

- theme 或 storyline 中的 `concepts`
- `industries`
- `leader_pool`
- Qeyes `classified\big_table.csv`
- MarketDataManifest

输出：

- `core_pool`
- `leader_pool`
- `watch_pool`
- quote pool codes

日线候选生成：

```text
candidate_codes =
  explicit leader_pool
  + concept mapped codes
  + industry mapped codes
  - benchmark code
  - stale or non-tradable assets
```

盘中 quote 池生成：

```text
state pool priority:
  resurrection > ignition > acceleration > main_wave > watching > seedling > dormant > divergence > crowded > fading

field weight:
  state.leader_pool      100000
  state.core_pool         90000
  state.watch_pool        80000
  state.beneficiary_pool  70000
  summary.leader_pool     50000 + item_weight
  summary.core_pool       40000 + item_weight
  summary.watch_pool      30000 + item_weight
  summary.beneficiary_pool 20000 + item_weight
  summary.codes            15000 + item_weight
  summary.stock_codes      15000 + item_weight
  summary.symbols          15000 + item_weight
  summary.concepts         1000 + item_weight
  summary.industries        700 + item_weight
```

`item_weight` 取 `events_count`、`catalyst_count`、`event_ids` 数量、attention/resurrection score 中的最大值，并封顶到 10000。

`max_codes=0` 表示不截断。这样做是为了防止全市场系统只抓到按代码自然顺序排在前面的股票。

## 3. MarketDataManifest

作用：

- 避免把 `big_table.csv` 中存在但没有有效行情的代码用于资金证据。
- 排除 stale、invalid date、big_table-only 和非可交易资产。

设计原则：

- 概念映射可以提供候选。
- 真实交易判断必须依赖有效行情。
- 没有足够行情时，不应因为信息热度输出 BUY。

## 4. Benchmark Guard

输入：

- benchmark candidates: `000001, 399300, 399001, 399006, 000905`
- market daily bars
- `min_rows`

算法：

1. 按配置顺序检查 benchmark。
2. 选择第一个日线完整、最新日期不 stale、有效行数足够的基准。
3. 如果全部不可用，market evidence fail closed。

影响：

- benchmark invalid 时写 `benchmark_invalid` evidence。
- BUY/STRONG_BUY 不应被新闻单独触发。

## 5. 日线市场证据

输入：

- candidate pool
- benchmark bars
- recent bars
- lookback

指标：

```text
period_return = close[-1] / close[0] - 1
benchmark_return = benchmark_close[-1] / benchmark_close[0] - 1
rs = period_return - benchmark_return
breadth = confirmed_count / scored_count
```

leader 条件：

- `rs >= min_leader_rs`
- `return > benchmark_return`
- 按 RS 和成交额排序取前 `leader_limit`

默认阈值：

- `min_leader_rs = 0.03`
- `min_breadth = 0.5`

输出 evidence：

- `news`
- `leader`
- `relative_strength`
- `breadth`
- `benchmark_invalid`

## 6. 盘中实时资金算法

输入：

- quote pool
- realtime quotes
- recent average amount by code

单股指标：

```text
change_pct = price / last_close - 1
amount_ratio = intraday_amount / avg_daily_amount
price_position = (price - low) / (high - low)

capital_score =
  bounded(change_pct / 0.10) * 0.45
  + bounded(amount_ratio / 5.0) * 0.35
  + bounded(price_position) * 0.20
```

确认条件：

```text
change_pct >= 0.03
amount_ratio >= 2.0
price_position >= 0.55
```

题材级证据：

- 至少有 confirmed code 才生成 `intraday_capital`。
- confirmed codes 会补入 leader_pool。
- `capital_intensity` 为 confirmed capital_score 平均值。
- `breadth = confirmed_count / scored_count`。

失败保护：

- quote adapter 不可用时写 unavailable 行。
- unavailable 不会形成资金确认。
- 直接代码会归一化到 6 位，避免 PowerShell 丢前导零。
- GUI 汇总 `intraday_quotes.json` 时按行统计失败原因，输出 `unavailable_count`、`primary_failure_reason` 和 `failure_reasons`。当全部 quote 不可用且原因为 `mootdx/pytdx not installed` 时，状态为 `unavailable`，不会被误读成弱资金或空数据。

## 7. Market Attention Router

输入 theme metrics：

- turnover
- limit_ups
- leaders
- leader_rs
- breadth
- previous_blocker_theme

主题注意力分数：

```text
attention_score =
  turnover
  + limit_ups * 10
  + leaders * 5
  + max(leader_rs, 0) * 100
  + max(breadth, 0) * 20
```

市场状态：

- top_score / total >= 0.6 -> `concentrated`
- positive themes >= 3 -> `rotating`
- otherwise -> `vacuum`

输出：

- `leading_themes`
- `blocked_themes`
- `released_themes`
- `strongest_theme`
- `theme_rank`
- `theme_capital_distribution`
- `rotation_candidate_details`
- `intraday_metrics`

用途：

- 判断强主线是否卡位弱题材。
- 判断 dormant 题材复活时是否有注意力释放。
- 判断市场是否存在题材真空。
- 为轮动雷达提供旁路支线反馈候选。

### 7.1 轮动雷达和支线反馈

轮动雷达不是正式交易放行器，而是观察主线转弱、支线开始反馈的旁路层。正式 P0/P1/P2 仍由生命周期状态机、信号发射和排序层决定。

支线反馈候选有两条来源：

1. `rotation_candidate_details`：当当前主线出现退潮特征时，寻找相对强度、扩散率和成交额确认的低位题材。
2. GUI `side_feedback_themes`：从完整 `theme_rank` 和 `theme_diagnostics` 独立评分，取支线反馈前 7，不要求题材先进入热门前 30。

`rotation_candidate_details` 规则：

```text
main theme fading:
  leader_return < 0
  and (breadth <= 0.35 or breadth_delta <= -0.10)
  or crowding >= 0.75 and breadth_delta <= -0.05

side candidate:
  leader_rs >= 0.03
  and breadth >= 0.50
  and amount_confirmation >= 0.50
  and (blocked_before or score_ratio <= 0.45)
```

支线反馈评分：

```text
side_feedback_score =
  low_position * 0.24
  + evidence_quality * 0.36
  + funds_quality * 0.20
  + blocked_bonus
  + rotation_bonus
  + intraday_adjustment
  - missing_penalty
```

其中：

- `low_position` 偏向非头部、低位反馈题材，避免只重复主线大票。
- `evidence_quality` 来自 event_reaction、intraday_capital、leader、news、relative_strength、breadth、breadth_delta。
- `funds_quality` 来自资金热度份额和相对主线 score ratio。
- `blocked_bonus` 用于提示原先被主线卡位、现在可能释放的题材。
- `rotation_bonus` 来自 `rotation_candidate_details`。
- `intraday_adjustment` 是轻权重盘中修正，不足以单独放行交易信号。

盘中指标：

```text
intraday_metrics:
  sample_size
  confirmed_count
  positive_ratio
  avg_change_pct
  confirmed_breadth
  capital_intensity
  leader_change_pct
  quote_coverage
```

`intraday_feedback_score` 综合盘中扩散、上涨占比、平均涨跌幅、资金强度、龙头涨幅和 quote 覆盖率。若盘中扩散很弱、上涨占比很低或平均涨跌幅为负，会降低支线反馈分；quote 覆盖不足时也会折减，避免缺行情被误读为确定反馈。

### 7.2 轮动状态和生命周期状态展示

轮动雷达 GUI 同时展示两层状态：

- 雷达层 `radar_transition`：来自 Market Attention 快照，状态包括 `leading`、`released`、`blocked`、`crowded`、`fading`、`rotation_watch`、`hot`。
- 生命周期层 `lifecycle_transition`：来自 `data/state/state_transitions.jsonl`，状态包括 `seedling`、`watching`、`ignition`、`main_wave`、`divergence`、`dormant`、`resurrection`、`fake_rebound` 等。

雷达层变更时间的处理：

```text
current_status = status in current attention snapshot
candidate_change_time = current snapshot timestamp

for previous snapshots from newest to oldest:
  historical_status = status in previous attention snapshot
  if historical_status is empty:
    continue
  if historical_status != current_status:
    return historical_status -> current_status at candidate_change_time
  candidate_change_time = previous snapshot timestamp

return changed=false and show current_status only
```

这样做是为了避免在连续多次快照里都处于 `released` 时展示 `释放 -> 释放`。只有历史上最近一次不同状态切到当前状态时，卡片才展示 `from -> to` 和切换时间。

## 7.3 事件记忆、盘中注意力增益与题材发现

### 事件记忆

事件有效窗口统一按最近 10 个交易日裁剪，但窗口内包含周末和节假日自然日发布的资讯。每个事件至少保存：

```text
event_id
published_at
first_seen_at
last_seen_at
source / sources
concepts / industries / keywords
importance / confidence / direction
```

事件与题材的关联不是固定因果，而是候选关联：

```text
association_score
= 0.50 * 题材名称命中
+ 0.15 * concept 交集（最多 0.30）
+ 0.10 * industry 交集（最多 0.20）
+ 0.05 * keyword 交集（最多 0.15）
```

事件强度：

```text
event_strength
= 0.40 * importance
+ 0.30 * confidence
+ 0.15 * 独立来源数
+ 0.15 * 方向确认
```

最终用于 discovery 的事件分取事件强度和关联度的组合，不把“新闻发布后多久上涨”单调解释为强弱。

### 动态题材种子

当 cold-start 摘要没有某个 concept，但该 concept 同时存在于最近事件池和市场概念映射时，生成稳定 ID：

```text
event_theme_<sha1(concept)[:16]>
```

动态题材只参加 attention 和 discovery；正式 `EvaluationPipeline` 会过滤 `event_theme_*`，因此不会直接产生 BUY。

### 盘中注意力强度

无盘中 quote 时，Market Attention 保持旧日成交额排序不变。有盘中 quote 时，先计算：

```text
intraday_attention_strength
= 0.25 * min(龙头涨幅 / 10%, 1)
+ 0.20 * min(平均涨幅 / 5%, 1)
+ 0.20 * min(确认扩散 / 35%, 1)
+ 0.20 * 资金强度
+ 0.10 * 上涨占比
+ 0.05 * min(确认数量 / 10, 1)
```

再乘 quote 覆盖率可靠度，并按当前横截面最高旧分增加盘中增益。这样旧日成交额仍是基础，但盘中突发事件资金共振可以改变排名。

### 规模感知资金分

Discovery 不再只看 `confirmed_count / sample_size`。对 small / medium / large 题材分别使用不同确认数量和扩散目标：

```text
small:  count_target=3,  breadth_target=35%
medium: count_target=6,  breadth_target=22%
large:  count_target=10, breadth_target=12%
```

资金分同时包含确认扩散、确认数量、资金强度、上涨占比、平均涨幅、龙头涨幅和市场资金份额，因此 300 只大概念不会仅因分母大而完全失去发现能力。

### 候选分类和提醒

```text
wave_type:
  new_theme
  second_wave
  first_wave_continuation

driver_type:
  event_capital_resonance
  capital_only
  event_only
  unconfirmed
```

提醒规则：

- 事件 + 资金共振：综合分达到门槛后给 P2 或 P4 WATCH。
- 纯资金：第一个强交易日只进入雷达；连续第二个强交易日才允许 P2/P4。
- 新的弱交易日会重置纯资金连续计数；同一交易日多个盘中时点不会重复累计。
- 纯资金连续两日仍无事件时写 `news_coverage_gap=true`。
- event-only 可给 P4 观察，但不产生 BUY。
## 8. 生命周期状态机

核心规则：

```text
seedling/watching -> ignition:
  not blocked
  and supports_state=ignition evidence contains:
    news
    leader
    relative_strength
    breadth

dormant -> resurrection:
  LifecycleEngine detects dormant theme
  -> SecondWaveDecisionEngine evaluates active second-wave profile
  -> classification decides resurrection / dormant_candidate / fake_rebound / dormant

main_wave/acceleration -> crowded:
  crowded evidence exists

main_wave/acceleration/crowded -> divergence:
  divergence evidence exists

divergence -> fading:
  fading evidence exists
```

原则：

- 没有资金确认，不输出 BUY。
- `ignition`（点火）代表首次启动，仍由生命周期状态机自身规则管理，暂不纳入 second-wave active profile 参数化。
- `resurrection`（复燃）代表沉寂后的二波机会，由二波决策引擎读取合格 active profile 参数判断。
- `dormant_candidate`（沉寂候选）代表有催化或资金反馈但未达二波门槛，必须保留 reject reason 供诊断和回测归因。
- `fake_rebound`（假反弹）代表旧闻重提或催化存在但资金不认，只输出 WATCH。
- 复活不能只靠旧新闻重提，必须有历史有效性、筹码冷却、资金/扩散/龙头反馈和注意力释放等证据共同支撑。
- sentiment shadow / Phase 1.5 只做研究验证，不进入正式复燃判断。

二波决策输出：

```text
SecondWaveDecision:
  classification:
    resurrection        复燃，通过二波 active profile
    dormant_candidate   沉寂候选，软性未达标
    fake_rebound        假反弹，有催化但资金不认
    dormant             继续沉寂
  reject_reasons        软性未达标原因
  hard_blockers         硬阻断原因
  risk_flags            风险标记，不等于拒绝
  priority_hint         优先级提示，最终仍由 SignalRanker 裁决
```

注意力阻断模式：

```text
attention_block_mode:
  hard      硬阻断。blocked_by_attention 进入 hard_blockers，默认保持保守行为。
  penalty   惩罚。blocked_by_attention 不硬阻断，扣 blocked_penalty，并写入 risk_flags。
  off       关闭。忽略 Market Attention blocked 对二波决策的影响。
```

`attention_block_mode` 只有在合格 active second-wave profile 中明确配置时才改变正式复燃判断。Market Attention Router 对 `blocked`（被主线压制）加入趋势保护：若 `capital_share_trend_5d`、`score_growth_5d`、`share_growth_5d` 或盘中 `intraday_metrics` 同名字段显示 5 日改善达到阈值，小板块不会仅因绝对盘子小被机械打入 blocked。

## 9. Signal Ranking

ranking_score：

```text
score =
  effective_score * 0.28
  + confidence * 0.18
  + bounded(leader_rs / 0.25) * 0.20
  + breadth * 0.14
  + attention_release * 0.10
  + catalyst_freshness * 0.05
  + amount_confirmation * 0.05
  + capital_intensity * 0.05
  - blocked_penalty
  - crowded_penalty
  - generic_theme_penalty
```

默认限额：

- `P0 <= 3`
- `P1 <= 7`
- `P2 <= 10`

超额处理：

- 不删除信号。
- 降级为 `WATCH/P4`。
- 在 `decision_notes` 中记录 demotion。

## 10. Driver Effectiveness

相似度：

```text
similarity =
  same_theme_name * 0.45
  + same_event_type * 0.25
  + concept_jaccard * 0.25
  + same_attention_state * 0.05
```

effective_score：

```text
effective_score =
  0.25
  + hit_rate * 0.45
  + bounded(avg_excess_return / 0.15) * 0.30
```

无历史样本时：

- `effective_score = 0.35`
- `historical_hit_rate = 0`

意义：

- 没有历史证据时保守。
- 历史有效样本多、命中率高、超额收益高时提高优先级。

## 11. Backfill Candidate Tracking

tracking_score：

```text
tracking_score =
  effective_score * 0.45
  + resurgence_score * 0.20
  + min(evidence_count / 3000, 1) * 0.15
  + min(unique_days / 90, 1) * 0.10
  + min(driver_density, 1) * 0.10
```

priority：

- `>= 0.70 -> P0`
- `>= 0.55 -> P1`
- `>= 0.40 -> P2`
- otherwise `WATCH`

## 12. Outcome And Calibration

Outcome 计算：

- sector_equal_return
- leader_equal_return
- benchmark_return
- excess_return_sector
- excess_return_leader
- max_drawdown
- hit
- data_status

未到期处理：

- 如果未来行情不足，写 `insufficient_future_data`。
- backtest/calibrate 跳过未到期样本。

参数校准：

- 输出 pending recommendation。
- 需要人工 approval 后才能 apply。
- 不允许静默覆盖交易参数。

## 12.1 Adaptive Backtest Parameter Search

近期自适应回测以候选/信号 outcome 样本为输入，遍历参数组合并在 20/10/5 个交易日窗口上分别评分。核心目标不是找到单个窗口收益最高的组合，而是找到近期适配、不过拟合、可解释、可一键应用且可回滚的参数 profile。

数据质量分层：

- `complete_samples_count` 只表示 forward outcome 完整，说明可以做基础收益审计。
- `usable_samples_count` 表示同时具备完整 outcome、可交易股池、`ranking_score`、`leader_rs`、`breadth` 等必要评分输入，说明可以做参数优化。
- `feature_complete_count` 统计原生新格式信号；`legacy_feature_fallback_count` 统计旧格式 P0/P1/P2 信号的保守兜底。
- 原生特征不仅来自 `ranking_features`，也会从 `evidence_details` 中提取：`leader/relative_strength/intraday_capital/event_reaction.value.scores` 的 `rs`、`abnormal_return`、`excess_return` 或 `return - benchmark_return` 可补 `leader_rs`；`event_reaction.value.breadth` 可补 `breadth`；事件反应里的 code 可补 leader pool。
- 自动 horizon 选择优先采用 `can_optimize_parameters=true` 的窗口；如果只有 outcome 完整但不可评分，会保留该窗口的诊断并返回 `data_quality_blocked`，不继续用更差的未成熟窗口覆盖根因。

旧格式兜底：

- 旧信号缺少 `ranking_score/ranking_features` 时，不能直接把所有字段置 0，否则会让近期优化看起来没有信号。
- 对仍带有 `priority` 和 `leader_pool/sector_equal_pool` 的旧格式信号，系统使用保守基线：P0=0.72、P1=0.58、P2=0.45；带 leader_pool 时补 `leader_rs` 最低通过值，带 sector_equal_pool 时补 `breadth` 最低通过值。
- 兜底样本会写入 `feature_quality=legacy` 和 `legacy_feature_fallback=true`。它只用于近期诊断和防止全 0 误判，不能被解释为原生证据完整。
- 如果所有可评分样本都来自 legacy 兜底，推荐仍可输出窗口评分和筛选瀑布，但 profile 会增加 `legacy_only_scoring_samples` 风险并禁止一键应用。

参数组合：

```text
grid = Cartesian product(
  min_leader_rs,
  min_breadth,
  p0_threshold,
  p1_threshold,
  blocked_penalty,
  effective_min,
  ...
)
```

单窗口评分：

```text
window_score =
  avg_excess_return      * 0.30
  + hit_rate             * 0.20
  + profit_factor        * 0.15
  + top_signal_precision * 0.10
  + capture_rate         * 0.10
  + earlyness_score      * 0.05
  + stability_score      * 0.05
  + risk_adjusted_return * 0.05
  - max_drawdown         * 0.15
  - false_positive_rate  * 0.10
  - late_signal_penalty  * 0.10
```

综合评分：

```text
adaptive_score =
  0.25 * score_20d
  + 0.35 * score_10d
  + 0.40 * score_5d
  - overfit_penalty
  - sparse_sample_penalty
  - drawdown_penalty
  - signal_explosion_penalty
```

输出 profile：

- `best_adaptive`
- `best_5d`
- `best_10d`
- `best_20d`
- `best_low_drawdown`
- `best_precision`
- `best_capture`

筛选瀑布：

每个窗口都会输出 `filter_waterfall`，用于解释参数组合为什么留下或过滤信号：

```text
input_rows
-> complete_rows
-> window_rows
-> selected_before_caps
-> final_signals
```

同时记录 `rejected_by`：

- `leader_rs`
- `breadth`
- `effective_score`
- `historical_hit_rate`
- `chip_cooling`
- `priority_watch`
- `daily_cap`

这可以区分“市场确实没有信号”和“参数阈值把所有信号筛掉”，避免只看到 `signals_count=0` 却不知道原因。

无效推荐保护：

- 如果没有完整 outcome，标记 `no_complete_outcomes`。
- 如果有 outcome 但没有可评分样本，标记 `no_scoring_samples`。
- 如果所有候选参数组合最终信号数为 0，标记 `all_candidates_zero`。
- 如果所有候选收益评分为 0，标记 `all_scores_zero`。
- 任一阻断出现时，`optimization_status=invalid_for_optimization`，所有 profile 的 `can_apply=false`，GUI 禁用一键应用。

应用边界：

- 只有 `optimization_status=valid` 且 profile 没有风险标记时，推荐 profile 才可一键应用到 parameter registry。
- 应用必须版本化，写入 active/current 和 history。
- 参数版本必须记录来源 backtest run、profile、操作者、理由和 previous active 参数。
- 参数系统不绕过 benchmark、资金证据和 LLM 非触发边界。

## 12.2 Second Wave Backtest Parameter Search

二波专项回测独立于普通 adaptive 参数，目标是优化 `dormant -> resurrection`、`fake_rebound` 和 `dormant_candidate` 的筛选门槛，并把结果应用到 `second_wave` 策略命名空间。

回测前数据评估：

```text
prepare_second_wave_backtest_data:
  build expected trading dates from benchmark daily bars
  check native daily/intraday source coverage
  check second-wave source coverage
  check market_root and benchmark status
  check effectiveness_history
  if native source missing or partial:
    try historical backfill from effectiveness_history
  return status, warnings, blockers, unresolved_gaps, conclusions
```

`historical_backfill_proxy` 只能说明系统用历史 effectiveness 构造了代理源，用于补齐诊断和压力测试。它不是原生 point-in-time 信号，解释收益时必须保留该风险标记。

运行时可遍历参数包括：

- `dormancy_days_min`：最短沉寂天数，粗搜值为 `5, 10, 15, 20, 30, 45`。
- `min_event_reaction_rs`、`min_event_breadth`、`min_event_confirmed_count`、`pre_runup_max`。
- `chip_cooling_min`、`leader_drawdown_min`、`leader_drawdown_max`。
- `effective_min`、`historical_hit_min`、`history_sample_min`。
- `require_attention_release`、`theme_rank_max`、`capital_share_min`、`blocked_penalty`。
- `second_wave_score_threshold`、`fake_rebound_threshold`、`p0_threshold`、`p1_threshold`、`max_second_wave_per_day`。

优化器：

```text
coarse_to_fine:
  evaluate coarse candidates
  expand fine candidates around strongest regions

successive_halving:
  evaluate coarse candidates
  keep top third
  evaluate fine candidates

full_grid:
  audit full Cartesian product
  require max_combinations or allow_excessive guard
```

并行：

- `max_workers <= 1` 或候选数不足时使用 `serial`。
- 默认可用 `process` 后端，通过 `ProcessPoolExecutor` 批量评估参数组合。
- 必要时可退到 `thread` 后端。
- recommendation 写入 `execution.backend`、`execution.max_workers`、`execution.chunksize` 和 `search_stages`，用于判断并行是否真正生效。

二波模拟交易：

```text
trade_key =
  theme_id
  + entry_date
  + target_type
  + sorted components

target:
  if leader_pool exists:
    leader_equal_basket
  else if sector_equal_pool exists:
    sector_equal_basket
  else:
    empty_basket

exit scenarios:
  T+3/T+5/T+10 sell_at_horizon_close
```

`selected_count` 是入选 horizon 结果数，`trade_count` 是按题材、入场日和股票篮子聚合后的模拟交易笔数。一个交易可能包含多个 T+N 退出情景，所以不能把 `T+3/T+5/T+10` 当成三笔独立交易。

交易流水字段：

- `entry_date` / `entry_time`
- `entry_action=buy`
- `target_kind=stock_equal_weight_basket`
- `target_type=leader_equal_basket` 或 `sector_equal_basket`
- `components`
- `exits[].exit_date`
- `leader_excess_return`
- `sector_excess_return`
- `primary_excess_return`
- `max_drawdown`
- `best_exit_horizon`
- `worst_exit_horizon`

应用边界：

- profile 或候选 `params_hash` 应用到 `data\parameter_registry\strategies\second_wave`。
- 应用后会成为正式 `dormant -> resurrection`（沉寂到复燃）判断的 active profile，并影响下一次盘前/盘中 evaluate 生成的正式信号。
- GUI 信号中心的“二波筛选”来源仍作为解释/调试视图，展示当前 active profile 对候选池的筛选过程和过滤原因。
- 应用不会回改历史 P0/P1/P2 signals、state ledger 或 reports，也不会覆盖普通 adaptive 参数。
- 应用不会改变 `ignition`（点火）路径；`seedling/watching -> ignition` 暂不纳入 second-wave profile 参数化。
- 裸参数、缺来源回测、低召回、样本过少或交易次数过少的 profile 必须被拒绝加载或拒绝应用。

### 二波在线筛选物化算法

在线 GUI 筛选与历史回测分离。历史 `second-wave-backtest` 仍负责参数评估；在线 `second-wave-refresh` 负责把 accepted active profile 对当前正式信号的筛选结果物化为轻量快照。

```text
input_fingerprint = hash(
  formal_signal_source_revision,
  active_second_wave_params_hash,
  themes_current_revision,
  effectiveness_revision,
  relevant_config_revision,
  relevant_market_files_revision
)

if last_success.input_fingerprint == input_fingerprint:
  write refresh_status=noop
else:
  reuse normalized rows from cache.sqlite3
  normalize cache misses
  selected = select_second_wave_rows(normalized_rows, active_params)
  recheck formal_signal_source_revision
  atomic_publish(latest.json)
```

- `signal_fingerprint + context_revision` 决定标准化缓存是否可复用；参数 hash 不进入标准化缓存，因此只改阈值时无需重新计算特征。
- 任务开始和发布前各读取一次正式信号 source identity；中途变化时本轮不发布，避免把不同盘中 slot 混入同一快照。
- `latest.json` 使用临时文件、flush/fsync 和 replace 原子发布；失败只更新 `refresh_status.json`，最后成功快照继续服务 GUI。
- GUI freshness：数据年龄不超过 7 分钟为 fresh，7–15 分钟为 delayed，超过 15 分钟为 stale；日期型 `source_as_of` 使用 snapshot 生成时间计算年龄，避免把当天零点误判为陈旧。
- `/api/signals?source=second_wave` 只读取快照、做优先级筛选和分页，不调用行情读取或 `normalize_second_wave_signal`。

## 12.3 Evidence Driver Classification

GUI 证据明细不只展示 raw payload，还会给每条证据生成可排序的驱动判断：

- `driver_class=effective_driver`：事件后超额收益、leader/breadth/capital、历史有效性等指标为正，说明该证据实际支撑状态转换。
- `driver_class=counter_evidence`：弱价格、benchmark invalid、负向事件反应或人工/系统反证据，说明它反对当前交易状态。
- `driver_class=noise`：存在样本但没有正向超额或扩散，说明目前只能作为噪音记录。
- `driver_class=potential_driver`：新闻催化有事件样本，但尚未和资金/涨跌强度形成闭环。
- `driver_effectiveness`：按证据类型取最大可解释强度；`event_reaction` 使用 `max(avg_abnormal_return, max_abnormal_return, 0)`，并同时展示 `scores_count`、`positive_scores_count`、`max_abnormal_return`。

## 12.4 Human Review LLM Pre-Review

人工复核 LLM 预复核是人工复核队列的辅助算法，不是交易信号算法。它不进入生命周期状态机、正式信号排序、二波筛选或参数应用。

目标样本选择：

```text
targets =
  current human review queue
  - already reviewed items if no new signal is pending
order by:
  priority weight
  + ranking_score
  + effective_score
  + capital_intensity
  + breadth
limit by CLI/GUI option
```

事实包只取系统已有客观数据：

- signal id、theme id、display name、priority、signal type、当前/前置状态。
- ranking_score、effective_score、ranking_features。
- why_now、failure_condition、leader_pool、sector_equal_pool。
- evidence_count、counter_evidence_count、source_path、triggered_at。
- 可解释的数据缺口，例如 quote 覆盖不足、缺少外部新闻或缺少资金确认。

本地新闻证据层：

```text
local_news =
  read configured local Telegram/news JSON files
  default sources:
    F:\share\trade_data\info\telegram_messages
    C:\share\tools\telegram_messages
  match theme/display/concepts/industries/leaders plus synonym terms
  keep recent local evidence only, default 48 hours
```

它复用本机新闻采集结果，不在 ThemeFlow 预复核过程中在线抓取新闻。`external_news_agent_enabled=true` 的实际含义是启用本地新闻证据层；关闭时写 `external_news.status=disabled`。

LLM 分工：

```text
human_pre_review_news:
  legacy route kept for config compatibility
  not used for online news collection in pre-review

human_pre_review_bull:
  argue why the signal may deserve human confirmation

human_pre_review_bear:
  argue why the signal may be false positive, too late, or data-poor

human_pre_review_synthesis:
  choose one of 建议确认 / 建议观察 / 建议否决 / 证据不足
  output confidence, data_gaps, human_checklist
```

输出结构：

```text
schema_version = human_pre_review_v1
review_kind = human_pre_review
can_trigger_state = false
safety_boundary = human_review_assist_only
objective_facts = deterministic fact pack
external_news = enabled/status/items
bull_case = text list
bear_case = text list
human_checklist = text list
```

失败保护：

- `human_pre_review_enabled=false` 时不运行。
- 必要路由缺失时返回 `routes_missing`。
- 所有 provider 处于 dry-run 或密钥缺失时返回 `provider_not_configured`，不写假账本。
- 本地新闻证据层关闭时写 `external_news.status=disabled`，不影响正反方和汇总。
- 本地新闻证据层启用但无命中时写 `external_news.status=no_recent_local_match`，综合模型应把它作为证据缺口，而不是编造新闻来源。
- 任何预复核结论都不能自动写 HumanDecision；最终确认必须由用户通过人工复核动作完成。

## 13. 当前算法缺口

- 语义级 topic merge 未完成。
- 涨停、连板高度、封单、龙虎榜和真实资金流未接入。
- Market Attention 和轮动雷达仍是简化 scoring，不是完整资金地图；支线反馈是观察层，不应直接替代正式交易信号。
- HumanDecision 尚未进入收益差归因。
- LLM deep reasoning 已接入人工复核预复核和非触发复核账本，但真实 provider、成本、延迟和输出稳定性仍需要长期验证。
