# Second Wave Backtest Design

## Goal

Build a dedicated backtest and parameter optimization system for ThemeFlow second-wave setups (`dormant -> resurrection` and `dormant -> fake_rebound`). The system must optimize second-wave parameters independently from generic ignition/adaptive parameters, audit data completeness, publish reproducible artifacts, and let the GUI sort, inspect, apply, and immediately use recommended profiles for live screening.

## Scope

- Add a `themeflow.second_wave` package for parameter metadata, sample preparation, scoring, optimization, reporting, and engine orchestration.
- Support configurable backtest date range, horizons `T+3/T+5/T+10`, sample scope, optimizer mode, and full tunable parameter traversal.
- Persist artifacts under `reports/backtest/second_wave/second_wave_YYYYMMDD_HHMMSS/`.
- Add strategy-aware parameter application with `strategy = "second_wave"` so second-wave profiles do not overwrite generic adaptive parameters.
- Add GUI API/service/task/frontend support for running, sorting, applying, and "apply then screen current market".

## Parameter Space

All tunable parameters live in `SecondWaveParameterSpace` with English keys and Chinese labels:

- Candidate and dormancy: `dormancy_days_min`（最短沉寂天数）, `dormancy_days_max`（最长沉寂天数）, `catalyst_count_min`（最少催化数量）, `event_freshness_days`（事件新鲜度天数）, `old_news_repeat_penalty`（旧闻重复惩罚）
- Event reaction: `event_reaction_window`（事件反应窗口）, `pre_runup_window`（前置涨幅窗口）, `min_event_reaction_rs`（最小事件相对强度）, `min_event_breadth`（最小事件广度）, `min_event_confirmed_count`（最少确认个股数）, `pre_runup_max`（前置涨幅上限）
- Chip cooling: `chip_cooling_min`（最小筹码冷却分）, `time_cooling_weight`（时间冷却权重）, `drawdown_cooling_weight`（回撤冷却权重）, `leader_drawdown_min`（龙头最小回撤）, `leader_drawdown_max`（龙头最大回撤）
- History effectiveness: `effective_min`（最小历史有效分）, `historical_hit_min`（最小历史命中率）, `history_sample_min`（最小历史样本数）, `same_theme_weight`（同题材权重）, `same_event_type_weight`（同事件类型权重）, `concept_jaccard_weight`（概念相似权重）, `attention_state_weight`（注意力状态权重）
- Attention and blocking: `require_attention_release`（要求注意力释放）, `blocked_penalty`（阻塞惩罚）, `strongest_theme_gap_min`（最强题材差距下限）, `theme_rank_max`（题材排名上限）, `capital_share_min`（资金占比下限）
- Output priority: `second_wave_score_threshold`（二波确认阈值）, `fake_rebound_threshold`（假反弹过滤阈值）, `p0_threshold`（P0阈值）, `p1_threshold`（P1阈值）, `max_p0_per_day`（每日P0上限）, `max_second_wave_per_day`（每日二波上限）
- Scoring weights: `leader_excess_weight`（龙头超额权重）, `sector_excess_weight`（板块超额权重）, `precision_weight`（精确率权重）, `fake_rebound_filter_weight`（假反弹过滤权重）, `missed_penalty_weight`（漏判惩罚权重）, `drawdown_penalty_weight`（回撤惩罚权重）, `late_signal_penalty_weight`（滞后惩罚权重）

The default optimizer is `coarse_to_fine + walk_forward + pareto_rank`. `full_grid` remains available for audit and reproducibility, but reports `combinations_count` and refuses excessive runs unless explicitly allowed.

## Data Flow

1. Discover signals and candidates from `reports/daily/*` and `reports/intraday/*/*`.
2. Keep second-wave relevant rows: `to_state=resurrection`, `to_state=fake_rebound`, `from_state=dormant`, or evidence/features with second-wave markers.
3. Normalize features from `ranking_features` and `evidence_details`, including event reaction, effectiveness, chip cooling, dormancy, catalyst count, attention release, blocking, breadth, and pools.
4. Replay outcomes per requested horizon when market data is present.
5. Write per-horizon samples and outcomes, then build a combined scoring set.
6. Audit missing outcome, market data, event time, effectiveness, chip cooling, and legacy-only samples with exact theme/date/reason rows.
7. Evaluate candidates, walk-forward stability, Pareto ranking, blocking rules, and profile selection.
8. Write recommendation, candidate params, Pareto set, data audit, and attribution markdown.

## Scoring

Each parameter candidate filters sample rows through second-wave gates:

- Dormancy/catalyst gates
- Event reaction and breadth gates
- Effectiveness/history gates
- Chip cooling gates
- Attention release/blocking/capital gates
- Priority threshold and per-day caps

Metrics include average leader excess, average sector excess, hit rate, resurrection precision, resurrection recall, fake rebound filter rate, missed count, max drawdown, usable sample count, selected sample count, and walk-forward stability. Composite score uses tunable scoring weights from the parameter set, then Pareto rank favors candidates that balance return, precision, recall, fake-rebound filtering, and drawdown.

## Blocking Rules

The engine blocks or marks profiles non-applicable when it detects:

- insufficient scoring samples
- too many immature `T+5/T+10` outcomes
- only legacy fallback samples
- almost all samples are fake rebound
- high return but poor fake rebound filter
- walk-forward instability
- missing data concentrated in one theme, likely merge or naming issue
- full-grid combination count above the configured maximum without explicit override

## GUI

The GUI gets a second tab inside 参数回测:

- 普通信号回测
- 板块二波专项回测

The second-wave view shows date range controls, horizons, sample scope, optimizer mode, run status, data audit, sortable result rows, and application cards. Cards display run id, run time, backtest period, horizons, sample counts, hit/precision/recall, `T+5/T+10` returns, drawdown, fake rebound filter rate, parameter summary, risk flags, and buttons to apply parameters or apply and screen current market.

## Artifacts

Each run writes:

- `second_wave_samples_T3.jsonl`
- `second_wave_samples_T5.jsonl`
- `second_wave_samples_T10.jsonl`
- `second_wave_outcomes_T3.jsonl`
- `second_wave_outcomes_T5.jsonl`
- `second_wave_outcomes_T10.jsonl`
- `second_wave_data_audit.json`
- `second_wave_candidate_params.jsonl`
- `second_wave_recommendation.json`
- `second_wave_pareto.json`
- `second_wave_attribution.md`

## Profiles

The recommendation includes:

- `best_second_wave`
- `best_precision`
- `best_recall`
- `best_fake_rebound_filter`
- `best_low_drawdown`
- `best_balanced`
- `best_strict`

Each profile has `can_apply`, `strategy`, `metrics`, `params`, `risk_flags`, `backtest_started_at`, `backtest_finished_at`, `backtest_start_date`, `backtest_end_date`, `horizons`, and sortable summary fields for GUI use.

## Testing

Tests cover parameter expansion and full-grid guards, sample classification, data completeness audit, scoring metrics, optimizer modes, artifact writing, strategy-aware registry application, CLI commands, GUI service/API exposure, task wiring, and static frontend hooks.
