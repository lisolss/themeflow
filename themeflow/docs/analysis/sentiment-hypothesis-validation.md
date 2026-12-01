# Sentiment Window Hypothesis Validation

Date: 2026-07-03

## Scope

This is Phase 1.5 of the market-structure enhancement plan.

Hypothesis:

> Missed second-wave opportunities are concentrated in an A-share sentiment `ice_point -> warming` window.

Important limitation:

- True historical Qeyes `limit_up_alerts/YYYYMMDD.jsonl` files are not available locally.
- This validation uses daily-bar proxy sentiment from `F:\share\trade_data\market\d\*.csv`.
- Results are therefore proxy evidence, not complete intraday/open-board evidence.

## Inputs

Second-wave backtest run:

- `reports\backtest\second_wave\second_wave_20260702_073623`

Primary sample horizon used:

- `T+5`

Reason:

- The run has complete `T+3`, `T+5`, and `T+10` files.
- `T+5` avoids counting the same signal three times across horizons.

Best profile:

- `best_second_wave`

Best profile metrics from the run:

| Metric | Value |
| --- | ---: |
| sample_count | 1,587 |
| selected_count | 19 |
| resurrection_precision | 1.0 |
| resurrection_recall | 0.032929 |
| missed_count | 558 |
| avg_leader_excess | 0.154424 |

`T+5` reconstruction with `best_second_wave` params:

| Metric | Value |
| --- | ---: |
| complete rows | 701 |
| selected rows | 16 |
| positive rows, leader excess > 5% | 196 |
| false negative rows | 180 |
| positive selected rows | 16 |

## Daily Proxy Sentiment

Daily proxy source:

- `F:\share\trade_data\market\d\*.csv`

Proxy features:

- limit-up proxy: `high >= limit_price or close >= limit_price`
- sealed proxy: `close >= limit_price`
- exploded proxy: `high >= limit_price and close < limit_price`
- board-height proxy: consecutive daily limit-up streak by code
- limit-down proxy: `low <= limit_down_price or close <= limit_down_price`

Limit-ratio proxy:

- `688*`, `300*`: 20%
- main-board prefixes: 10%

Quality:

- All sentiment rows in this validation are `data_quality=partial`.
- Missing or insufficient rows are excluded.

## Absolute-Threshold Check

Window definition:

- `score_ma5 < 0.4`, or
- `score_ma5 < 0.55 and trend == "up"`

Result:

| Set | Rows | Window rate | Avg score_ma5 |
| --- | ---: | ---: | ---: |
| false negatives | 180 | 0.000000 | 0.576021 |
| all positive rows | 196 | 0.000000 | 0.576068 |
| complete resurrection rows | 287 | 0.000000 | 0.576139 |
| positive selected rows | 16 | 0.000000 | 0.576598 |

Interpretation:

- Under the absolute score rule, this sample period is not an ice-point/warming period.
- The hypothesis is not supported by the absolute-threshold proxy.

## Relative-Percentile Check

Because absolute thresholds may be too strict for the current proxy, a second check used the sample-period distribution.

Sample-period days:

```text
2026-05-13
2026-05-22
2026-06-15
2026-06-16
2026-06-17
2026-06-18
2026-06-22
2026-06-23
```

Sample-period `score_ma5` range:

- min: `0.568789`
- max: `0.621419`

Relative windows:

- bottom30: sample-period percentile <= 30%
- bottom40_or_warming: percentile <= 40%, or percentile <= 55% and trend is up

Result:

| Set | Rows | Avg percentile | bottom30 rate | bottom40_or_warming rate |
| --- | ---: | ---: | ---: | ---: |
| false negatives | 180 | 0.295139 | 0.694444 | 0.966667 |
| all positive rows | 196 | 0.295281 | 0.683673 | 0.969388 |
| complete resurrection rows | 287 | 0.296167 | 0.672474 | 0.965157 |
| positive selected rows | 16 | 0.296875 | 0.562500 | 1.000000 |

Interpretation:

- False negatives do appear in the lower sentiment percentile.
- However, all positive rows and all complete resurrection rows have almost the same distribution.
- This is not specific enrichment of false negatives.
- It mostly reflects that the second-wave sample set is highly concentrated on a few dates.

## Date Concentration

False-negative entry dates:

| Date | Count |
| --- | ---: |
| 2026-06-15 | 122 |
| 2026-06-16 | 48 |
| 2026-06-23 | 6 |
| 2026-05-22 | 3 |
| 2026-05-13 | 1 |

All positive rows:

| Date | Count |
| --- | ---: |
| 2026-06-15 | 130 |
| 2026-06-16 | 55 |
| 2026-06-23 | 6 |
| 2026-05-22 | 4 |
| 2026-05-13 | 1 |

Positive selected rows:

| Date | Count |
| --- | ---: |
| 2026-06-15 | 8 |
| 2026-06-16 | 7 |
| 2026-05-22 | 1 |

Interpretation:

- The current validation set is dominated by 2026-06-15 and 2026-06-16.
- Any sentiment conclusion from this run is date-concentration sensitive.
- This confirms the earlier operational issue that many backtest opportunities clustered around mid-June.

## Best-Profile Rejection Waterfall

Rows rejected by the reconstructed `best_second_wave` filter on `T+5` complete samples:

| Rejection reason | Count |
| --- | ---: |
| fake_rebound_scope | 414 |
| event_breadth | 68 |
| chip_cooling | 54 |
| effective_score | 52 |
| pre_runup | 27 |
| second_wave_score | 26 |
| event_reaction | 12 |
| dormancy_days_max | 3 |

Interpretation:

- Current low recall is not explained by sentiment alone.
- The largest non-scope filters are breadth, chip cooling, effective score, pre-runup, and second-wave score.
- These should be investigated alongside sentiment, not replaced by sentiment.

## Phase 1.5 Decision

Decision:

> Proxy validation does not support proceeding directly to Phase 2 as a decision-impacting sentiment integration.

Reason:

- True historical alert data is missing.
- Absolute sentiment-window hit rate is zero.
- Relative sentiment-window hit rate is high for false negatives, but similarly high for all positive and complete resurrection rows.
- The effect is not specific to false negatives.
- The sample set is too concentrated on 2026-06-15 and 2026-06-16.

This is a valid safety-gate stop, not a failure.

## Recommended Next Steps

Recommended:

1. Do not change Market Attention or `_can_resurrect` based on this evidence.
2. Keep the data schema and coverage report as groundwork.
3. Improve second-wave sample diversity before re-running the hypothesis:
   - include a wider date range,
   - reduce mid-June concentration if it is caused by backfill mechanics,
   - compare multiple independent backtest runs.
4. Restore or start collecting true `limit_up_alerts/YYYYMMDD.jsonl` from Qeyes going forward.
5. If continuing development now, implement only a read-only daily-proxy reader and mark it as `is_proxy=true`, not as complete sentiment evidence.

Not recommended yet:

- Using sentiment to loosen formal P0/P1/P2 rules.
- Adding sentiment as a default positive boost in Market Attention.
- Treating daily proxy open-board counts as true intraday open-board data.
