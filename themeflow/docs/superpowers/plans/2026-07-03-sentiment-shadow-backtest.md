# Phase 1.5 Sentiment Shadow Backtest Plan

Date: 2026-07-03
Updated: 2026-07-04 (aligned semantics + brutal performance + full-data mandate)

## Goal

Build an independent Phase 1.5 shadow backtest to judge whether the "ice point to warming" sentiment direction has a stable, usable parameter window for second-wave opportunities.

This is not a search for any parameter set that makes the hypothesis look true. If no stable window exists, the correct conclusion is "this direction should not enter the system yet".

Two accepted outcomes:

- **Stable window exists**: Phase 1.5 upgrades from "fixed threshold not supported" to "parameterized window supported". Report which candidate, which stability evidence, which constraints are met.
- **No stable window**: Report what is missing, why it is unstable. Phase 1.5 conclusion: "此方向暂不入系".

## Hard Boundaries

- Add only independent `sentiment_shadow` / shadow validation logic.
- Do not change the default behavior of `second-wave-backtest`.
- Do not change Signal Center, Workbench today signals, or formal screening results.
- Do not change currently applied second-wave parameters.
- Do not let GUI parameter application use sentiment-window parameters.
- **This round: CLI + report artifacts only. No GUI changes.** GUI display is deferred to a follow-up round, conditional on the backtest actually finding a stable window.
- Output is Phase 1.5 validation and research only.
- Every shadow profile/result must be marked `shadow_only=true` and `can_apply=false`.
- Shadow reports never reuse the formal `Signal` schema fields (`similar_past`, `historical_hit_rate`, `ranking_score`, `evidence_details`, etc.). Shadow uses only its own new fields.

## Shadow Selection Semantics

**The parameter candidate itself carries the relaxed thresholds.** Relaxation is part of the search space, not a rescue triggered by sentiment matches. Sentiment window conditions are an additional selection dimension inside the same candidate.

For each candidate `params` and each attached sample:

1. Apply the candidate's own thresholds. Effective threshold = `baseline_value - relax_amount`, clamped at the parameter's `min_value` where defined. Relaxable fields: `dormancy_days_min` (via `sentiment_dormancy_relax_days`), `min_event_breadth` (via `sentiment_breadth_relax`), `chip_cooling_min` (via `sentiment_chip_relax`), `effective_min` (via `sentiment_effective_relax`), `second_wave_score_threshold` (via `sentiment_second_wave_score_relax`).
2. Apply the candidate's sentiment window conditions using the lookback the candidate points at (`sentiment_lookback_days`): `sentiment_percentile <= sentiment_percentile_max`, `warming_delta >= warming_delta_min`, `limit_up_delta >= limit_up_delta_min`, `explode_rate <= explode_rate_max`, `board_height >= board_height_min`, `money_effect_delta >= money_effect_delta_min`, `require_theme_limit_up implies entry_theme_limit_ups >= min_theme_limit_ups`, `require_mainline_release` (see step 3).
3. Preserve hard exclusions regardless of sentiment: `sample_scope == "fake_rebound"`, `dormancy_days_missing == true`, `blocked == true`, `require_mainline_release && attention_release != true`.
4. A sample is selected only if it passes both step 1 and step 2 and step 3.
5. Rejection counters:
    - Threshold failures use their normal names (`dormancy_days_min`, `min_event_breadth`, etc.) — the *relaxed* thresholds are the ones being checked, so these counters describe failures in the relaxed regime.
    - Sentiment-window failures use a single key `sentiment_window`.

**Baseline is report-only comparison, not a filter.** Baseline metrics are computed **once globally** on the same enriched sample set using un-relaxed thresholds and no sentiment condition. They live in the report so a reader can see the delta. Baseline is never recomputed per candidate; per-candidate delta reads the shared baseline.

**`shadow_rescued_count` is a descriptive counter, not a mechanism**: it is `selected_count` under the candidate minus `baseline_selected_count`. Positive means the shadow candidate opens more trades than baseline.

## Sentiment Feature Semantics

### `entry_sentiment_date`

**Uses `triggered_at`'s trading day (T-day).** For a sample triggered on 2026-06-10 (any time on that day), `entry_sentiment_date = "2026-06-10"` and features are the ones computed from the daily structure of 2026-06-10.

This is a **mild look-ahead bias**: at 10:30 on 2026-06-10, the day's close-based limit-up count is not yet observable. We accept this bias because:
- Data source is daily-close CSV proxy, not real intraday Qeyes alerts.
- Shadow is research-only, not tradeable. Findings are subject to a re-run on real intraday data before any promotion.
- The alternative (T-1) would silently pass 0 signals near session opens and would not answer the Phase 1.5 question with our current data.

Look-ahead disclosure lives in `sentiment_shadow_data_audit.json` under `known_biases.look_ahead_reason`, and in the attribution Markdown.

### `entry_sentiment_score`, `entry_warming_delta`, `entry_limit_up_delta`, `entry_explode_rate`, `entry_board_height`, `entry_money_effect_delta`

Computed per sample per lookback L in `sentiment_lookback_days`. Store as nested dict on the sample: `entry_sentiment_by_lookback = {str(L): {...}}`. The top-level flat fields (`entry_sentiment_score` etc.) mirror the "default" lookback (largest L in candidate space) for backward-compatibility with the red test.

Definitions:
- `sentiment_score` — reuses `SentimentCycleCalculator` weights, computed on `structures[entry_date - L + 1 .. entry_date]` (inclusive of T-day, per look-ahead policy above).
- `limit_up_delta` — mean daily limit-up count of `structures[entry_date - L + 1 .. entry_date]` minus mean of `structures[entry_date - 2L + 1 .. entry_date - L]`.
- `warming_delta` — `sentiment_score` of the latest L-window minus that of the prior L-window. Non-negative implies warming.
- `explode_rate`, `board_height`, `money_effect_delta` — averaged the same way as the reader does (mean over the latest L-window).
- `data_quality` — `"partial"` if all latest-window structures are `partial`/`complete` and at least one prior-window structure exists; `"insufficient"` otherwise.

### `sentiment_percentile`

Rolling. For each date D and each lookback L, compute `sentiment_score` at D. Then `sentiment_percentile[D, L] = (rank of sentiment_score[D, L] within sentiment_score[D - 60d .. D, L]) / 60`. Ranks handle ties by average.

Warmup: to give the earliest test-period date a full 60-day trailing distribution, `LimitStructureReader.read_range(start - 90 calendar days, end)` (see Data Completeness).

### `entry_theme_limit_ups`

Explicit formula: `|(sample.leader_pool ∪ sample.sector_equal_pool) ∩ structure[entry_date].limit_up_codes|`. Empty pool → 0.

## Baseline Definition (B3, CLI-passed)

The baseline parameter set used for report-only comparison is provided via the CLI:

- `--baseline-params <path-to-json>` — a JSON file with a flat dict of parameter overrides.
- If not passed, fall back to `SecondWaveParameterSpace.defaults()` (`themeflow/second_wave/parameters.py`).
- The baseline is echoed in `sentiment_shadow_data_audit.json` under `baseline_params` and its `source` (`cli_file` | `defaults`).
- The baseline is never mutated by the shadow run and never written back to the parameter registry.
- Baseline evaluation runs **once** on the enriched sample list before candidate evaluation starts. Result is cached in a small dict, broadcast to workers as part of `initargs`.

## Data Flow

1. Discover second-wave source signals via existing `discover_second_wave_signals` (uses `reports/`). Reads `reports/daily/*/signals.jsonl`, `reports/intraday/*/*/signals.jsonl`, `reports/backfill/second_wave/*.jsonl`, and both snapshot variants. No cap on signal count.
2. Load `feature_context` via `load_second_wave_feature_context` for full-population dormancy/effectiveness rescue.
3. Normalize signals via `normalize_second_wave_signal` (do not fork this).
4. Read `LimitStructureReader.read_range(effective_start, effective_end)` **once**, where `effective_start = start_date - 90 calendar days` (warmup) and `effective_end = end_date`.
5. Build in-memory `feature_index` once via `build_sentiment_feature_index(structures, lookbacks)`.
6. Build formal second-wave samples via `build_second_wave_samples` (do not fork).
7. Copy those samples via `attach_sentiment_features(samples, feature_index)` — adds `entry_sentiment_date`, `entry_sentiment_quality`, `entry_sentiment_score`, `entry_sentiment_percentile`, `entry_warming_delta`, `entry_sentiment_by_lookback`, `entry_theme_limit_ups`. Never mutate the original samples list.
8. Materialize samples into columnar numpy arrays (see Performance).
9. Compute baseline metrics once from those arrays. Cache result.
10. Evaluate all candidate parameter combinations against the numpy arrays.
11. Rank candidates by the constrained score defined below.
12. Compute walk-forward and neighborhood stability **only for top-N candidates** (see Performance).
13. Write reports to `reports/backtest/sentiment_shadow/shadow_YYYYMMDD_HHMMSS/`.

## Data Completeness (mandate: "数据要充分")

- **Signal scope**: no `--sample-scope` cap by default; include `resurrection`, `dormant_candidate`, `fake_rebound`. Fake-rebound is hard-excluded from selection but retained in reports for filter-rate calculation.
- **Horizon scope**: default `--horizons 3,5,10` (matches formal). Extra horizons (`1`, `20`) available via CLI arg. Every sample is built for every horizon.
- **Date range**: if `--start-date` and `--end-date` are empty, auto-detect from `reports/` (scan `reports/daily/*/` and `reports/intraday/*/*/` directory names for the earliest and latest `YYYY-MM-DD` present). Detected range is echoed in stdout and in the audit file.
- **Limit-structure range**: always load `[start - 90 calendar days, end]` so trailing 60-day percentile has full warmup.
- **Backfill signals**: `reports/backfill/second_wave/*.jsonl` is included by `discover_second_wave_signals`. No exclusion here.
- **No proxy exclusion**: samples land in the sample set even if the underlying limit-structure day is `is_proxy=true`. Every structure in current data IS proxy — excluding them would empty the sample set. `proxy_ratio` is surfaced in audit for transparency.
- **No sample cap**: process every signal discovered.

## Parameter Search

Shadow-only tunable parameters (all live only inside `SentimentShadowParameterSpace`, never in `SecondWaveParameterSpace`).

Explicit coarse-value ladders for `coarse_to_fine` mode:

| Field | Coarse values | Combinations contribution |
|---|---|---|
| `sentiment_lookback_days` | `(3, 5, 10)` | 3 |
| `sentiment_percentile_max` | `(20, 30, 40, 60)` | 4 |
| `warming_delta_min` | `(0.02, 0.05, 0.08)` | 3 |
| `limit_up_delta_min` | `(10, 30, 60)` | 3 |
| `explode_rate_max` | `(0.30, 0.40, 0.50)` | 3 |
| `board_height_min` | `(1, 2, 3)` | 3 |
| `money_effect_delta_min` | `(0.00, 0.01, 0.02)` | 3 |
| `sentiment_dormancy_relax_days` | `(0, 15, 25)` | 3 |
| `sentiment_breadth_relax` | `(0.0, 0.15, 0.30)` | 3 |
| `sentiment_chip_relax` | `(0.0, 0.15, 0.25)` | 3 |
| `sentiment_effective_relax` | `(0.0, 0.15, 0.25)` | 3 |
| `sentiment_second_wave_score_relax` | `(0.0, 0.15, 0.25)` | 3 |
| `require_theme_limit_up` | `(True, False)` | 2 |
| `min_theme_limit_ups` | `(1, 2)` | 2 |
| `require_mainline_release` | `(True, False)` | 2 |

Total coarse combinations: 3 × 4 × 3^10 × 2^3 = 6,298,560. Too many for full enumeration.

**Coarse-to-fine strategy** (default mode):

1. **Stage A — Latin hypercube sample**: draw 20,000 candidates deterministically covering the coarse grid (Sobol-like stratified sample using a fixed seed so runs are reproducible). This is the outer sweep.
2. **Stage B — Top 500 refinement**: for each Stage-A candidate that passes hard constraints, evaluate neighborhood ±1 grid step. Cap at 20,000 additional candidates.
3. **Stage C — Walk-forward stability**: 3-split walk-forward runs only on the top 200 candidates by Stage-B rank.
4. **Stage D — Neighborhood stability**: only on the top 50 candidates.

Full-grid mode is available via `--optimizer-mode full_grid --allow-excessive`, but the CLI stdout will warn about scale.

`max_combinations` default is raised to `80000` (was 40000). `--allow-excessive` still required for anything above.

Report must disclose whether search was exhaustive or capped, along with `combinations_count`, `evaluated_count` per stage, `max_combinations`, and seed.

## Ranking Rules

Ranking must not be driven by single-point maximum return. Each candidate is scored against constraints:

- **Precision must not materially deteriorate vs baseline**: `resurrection_precision >= baseline_precision - precision_slack` (default slack 0.05).
- **Recall must improve vs baseline**: `resurrection_recall > baseline_recall`. A candidate that ties baseline recall gets no credit.
- **Max drawdown must not materially worsen**: `abs(max_drawdown) <= abs(baseline_max_drawdown) + drawdown_slack` (default 0.03).
- **Trade count must not explode**: `trade_count <= trade_count_ceiling` (default `max(30, 3 * baseline_trade_count)`).
- **Walk-forward stability**: `walk_forward_stability >= walk_forward_min` (default 0.45); at least 3 splits when sample size allows.
- **Parameter neighborhood stability** (top-50 only): perturb ±1 grid step around candidate and check score standard deviation; require `score_std <= 0.15`.
- Return metrics (`avg_leader_excess`, `total_excess_return`) are secondary; they influence tiebreakers, not the primary sort.

Composite score:

```
score = 0.30 * bounded(recall_delta / 0.10)
      + 0.20 * bounded(precision_hold)                 # 1 if precision within slack, 0 otherwise
      + 0.15 * bounded(walk_forward_stability)
      + 0.10 * bounded(neighborhood_stability)
      + 0.10 * bounded(avg_leader_excess / 0.10)
      + 0.10 * bounded(fake_rebound_filter_rate)
      + 0.05 * bounded(1 - abs(max_drawdown) / 0.20)
      - penalty_trade_count_explosion
```

Profiles emitted:

- `best_shadow` — top by composite score satisfying all hard constraints; `null` if none satisfy.
- `best_precision_hold` — top score with `precision_delta >= 0`.
- `best_recall_lift` — top score with maximal `recall_delta`.
- `best_low_drawdown` — top score with minimal `abs(max_drawdown)`.
- `best_balanced` — soft-constrained variant if no candidate satisfies the hard constraints.

Every profile carries `shadow_only=true` and `can_apply=false`. When constraints are unmet across the board, `recommendation.optimization_status="no_stable_window"` and no profile qualifies for further use.

## Performance Targets

Environment: 24 GB RAM, 10-core CPU dedicated to the backtest.

### Columnar / numpy vectorization

- Materialize samples into columnar numpy arrays before candidate loop:
    - Scalar float columns per lookback: `pct[L]`, `warming[L]`, `limit_up_delta[L]`, `explode_rate[L]`, `board_h[L]`, `money_delta[L]` (one dtype-`float32` array of length N per L in `sentiment_lookback_days`).
    - Scalar float columns global: `theme_limit_ups`, `dormancy_days`, `event_breadth`, `chip_cooling`, `effective_score`, `second_wave_score`, `excess_return_leader`, `excess_return_sector`, `max_drawdown`.
    - Boolean columns: `is_fake_rebound`, `dormancy_missing`, `blocked`, `attention_release`.
    - Int columns: `horizon_days` (int8).
    - String-keyed columns for grouping (`triggered_date` for walk-forward splits): pre-encode to `int32` day indices.
- Per candidate: build 12–15 boolean masks with numpy comparison, AND them, then compute metrics from the resulting selection mask. No per-sample Python loop inside the candidate hot path.
- Expected throughput target: `>= 500 candidates/second/worker` on this hardware for N ≈ 100k samples. 40k candidates × 10 workers → **under 90 seconds** for Stage A evaluation.

### Process pool

- `ProcessPoolExecutor(max_workers=10)` with an `initializer` that pins large read-only arrays in each worker's globals via a module-level dict. Pattern mirrors `optimizer._init_candidate_worker` / `_PROCESS_WORKER_CONTEXT`.
- Arrays are shared via **`multiprocessing.shared_memory`** where beneficial. Numpy views point at shared segments. For N ≤ 500k samples this is probably not needed (initializer pickle covers it), but code will support it as a fallback if pickling latency dominates.
- Chunksize: `max(1, min(500, candidate_count // (max_workers * 8)))`. For 20,000 candidates × 10 workers this yields chunksize 250.
- Backend selection defaults to `process`. Same `_effective_backend` / `_worker_count` helpers as the formal optimizer.
- Candidate dedup: `params_hash` set-based dedup before dispatch.

### Two-tier evaluation (cut expensive stages)

- **Cheap pass** on every candidate: single-window metrics (precision, recall, avg_leader_excess, max_drawdown, trade_count, fake_rebound_filter_rate). No walk-forward. No neighborhood.
- **Expensive pass 1 (walk-forward)** only on top 200 by cheap-pass rank.
- **Expensive pass 2 (neighborhood stability)** only on top 50 by expensive-pass-1 rank.
- Rationale: 40k × 4 walk-forward evaluations = 160k selection passes; cutting to 200 × 4 = 800 saves >99% of the walk-forward cost, at negligible loss because non-top candidates cannot end up in profiles anyway.

### Memory budget

- Assume up to 500k samples × ~200 bytes per column set (numpy) × 3 lookbacks = 300 MB total sample arrays.
- Per-worker copy on Windows (spawn method): 300 MB × 10 workers = 3 GB peak.
- Feature-index dict of sentiment structures (~2 MB, one copy per worker via initializer) = 20 MB.
- Baseline result cache: <10 MB.
- Estimated peak RSS: 4-5 GB. Well under 24 GB.

### Execution metadata

Emit `backend`, `max_workers`, `candidate_count`, `chunksize`, `elapsed_seconds`, `candidate_per_second`, `stage_a_elapsed`, `stage_b_elapsed`, `stage_c_elapsed`, `stage_d_elapsed`. Keys consistent with existing formal optimizer where names overlap.

### Progress

Same `THEMEFLOW_PROGRESS <json>` protocol used by `run_second_wave_backtest`. Stages: `start | discover_signals | read_limit_structures | build_feature_index | attach_features | materialize_arrays | baseline | stage_a_evaluate | stage_b_refine | stage_c_walk_forward | stage_d_neighborhood | rank | write_reports | completed`.

## Deliverables

- `themeflow/second_wave/sentiment_shadow.py` — new module. No functional changes to `second_wave/optimizer.py`, `second_wave/parameters.py`, `second_wave/engine.py`, `second_wave/samples.py`.

**Single-line deviation from "no changes":** `optimize_second_wave_parameters` default `max_combinations` was raised from `10000` to `20000` in `themeflow/second_wave/optimizer.py`. Rationale: the coarse grid produces 11664 combinations at runtime, so the `10000` default forced a blocked expansion whenever a caller omitted the argument. No real caller in the codebase omitted it (`run_second_wave_backtest`, CLI, GUI, and every existing test all pass `20000` explicitly). This aligns three previously inconsistent defaults into one; formal behavior for every real call site is unchanged.
- CLI command `second-wave-sentiment-shadow` in `themeflow/cli.py` — new subparser only, no changes to existing subparsers.
- Target tests in `tests/test_sentiment_shadow_backtest.py` — already red, must go green without modification.
- Shadow report artifacts under `reports/backtest/sentiment_shadow/shadow_YYYYMMDD_HHMMSS/`:
    - `sentiment_shadow_recommendation.json`
    - `sentiment_shadow_candidate_params.jsonl`
    - `sentiment_shadow_data_audit.json`
    - `sentiment_shadow_attribution.md`

Every artifact carries top-level `strategy="sentiment_shadow"`, `phase="1.5"`, `shadow_only=true`, `can_apply=false`.

## CLI Surface

Command: `second-wave-sentiment-shadow`

Arguments:

- `--project-root` (default `C:/share/trade/themeflow`)
- `--config` (default `C:/share/trade/themeflow/configs/themeflow.json`)
- `--start-date` (default empty = auto-detect from `reports/`)
- `--end-date` (default empty = auto-detect from `reports/`)
- `--horizons` (default `3,5,10`)
- `--sample-scope` (`resurrection|fake_rebound|dormant_candidate|all`, default `all`)
- `--optimizer-mode` (`coarse_to_fine|full_grid|successive_halving`, default `coarse_to_fine`)
- `--max-combinations` (default `80000`)
- `--stage-a-samples` (default `20000` — Latin hypercube coverage)
- `--top-n-walk-forward` (default `200`)
- `--top-n-neighborhood` (default `50`)
- `--max-workers` (default `10`)
- `--parallel-backend` (`process|thread|serial`, default `process`)
- `--allow-excessive` (bool flag, default off)
- `--baseline-params` (path to JSON, default empty → `SecondWaveParameterSpace.defaults()`)
- `--seed` (int, default `20260703` for reproducible Latin hypercube)

The command must not invoke any `apply_*` function. It must not write to `data/parameter_registry`. It must not write to `data/state`.

## Report Contents

### `sentiment_shadow_recommendation.json`

Top-level:

- `strategy`, `phase`, `shadow_only`, `can_apply`
- `run_id`, `generated_at`, `start_date`, `end_date`, `date_range_source` (`cli` | `auto_detected`)
- `horizons`, `sample_scope`, `optimizer_mode`, `seed`
- `optimization_status` (`valid | no_stable_window | invalid_for_optimization`)
- `optimization_blockers` (list of strings)
- `baseline_metrics` and `baseline_params` (with `source`)
- `profiles` dict with the five profile names
- `top_candidates` (up to 50) with each candidate's `params`, `params_hash`, `metrics`, `baseline_metrics`, `delta`, `trade_stats`, `walk_forward`, `neighborhood`, `risk_flags`, `shadow_only`, `can_apply`
- `execution` with backend/workers/chunksize/elapsed/candidate_per_second/stage timings
- `known_biases` — dict describing the T-day look-ahead policy

### `sentiment_shadow_candidate_params.jsonl`

One JSON object per line for every evaluated candidate (post-dedup). Same fields as `top_candidates` entries.

### `sentiment_shadow_data_audit.json`

- `structures_count`, `partial_count`, `insufficient_count`, `proxy_ratio` (`sum(is_proxy) / len(structures)`), `date_coverage` (list of trading dates covered)
- Sample audit: reuse `audit_second_wave_data` output, plus `samples_with_sentiment_date_count`, `samples_missing_sentiment_date_count`
- `baseline_params` and `source`
- **Sample date concentration**: histogram of samples per trading day; warn if the top 3 days account for >40% of samples (matches the `sentiment-hypothesis-validation.md` finding)
- **Theme concentration**: histogram of samples per theme; warn if top 3 themes >50%
- `known_biases.look_ahead_reason`, `known_biases.proxy_data_reason`
- `warnings`: string list combining audit output and shadow-specific warnings

### `sentiment_shadow_attribution.md`

Human-readable Markdown. Sections:

1. Header with `run_id`, period, horizons.
2. Data footprint: samples count, complete count, proxy_ratio, date/theme concentration warnings.
3. Baseline metrics table.
4. Top profile metrics table with delta vs baseline.
5. Stability evidence: walk-forward splits, neighborhood std.
6. Optimization status verdict with rationale.
7. Explicit sentence in bold: **"此结果为影子验证，不可应用到正式系统。"**
8. Known biases section.

## Test Plan

1. Unit tests (already red):
    - `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_sentiment_shadow_backtest`
2. Regression:
    - `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_second_wave_backtest`
    - Full: `.\.venv-runtime\Scripts\python.exe -B -m unittest discover -s tests -v`
3. Real-data **full** backtest (not smoke — user directive):
    - `--start-date` / `--end-date` empty → auto-detect full range.
    - `--horizons 3,5,10 --sample-scope all --optimizer-mode coarse_to_fine --max-combinations 80000 --stage-a-samples 20000 --max-workers 10 --parallel-backend process --allow-excessive`.
    - Confirm all four report files exist and are marked `shadow_only=true`, `can_apply=false`.
    - Read `recommendation.json` and judge: stable window or `no_stable_window`.

## Post-Run Cleanup

- Delete `docs/analysis/phase-1-5-sentiment-shadow-issues-for-claude.md` per user directive.
- Update `docs/development_log.md` with a dated entry summarizing the run and the conclusion.
- Do not touch `docs/analysis/sentiment-hypothesis-validation.md` (prior evidence, kept for continuity).

## Acceptance

- Existing formal second-wave optimizer does not include sentiment parameters.
- Existing formal second-wave backtest default behavior is unchanged.
- Shadow results cannot be applied.
- Baseline and shadow are shown side by side.
- Execution metadata includes backend, workers, elapsed time, chunksize, candidates per second, per-stage timings.
- Real-data **full** backtest completes and writes all four report artifacts.
- `recommendation.json.optimization_status` is one of `valid | no_stable_window | invalid_for_optimization` and is defensible from the numbers in the same file.
- `tests/test_sentiment_shadow_backtest.py` passes.
- `tests/test_second_wave_backtest.py` still passes.
- Full test discover still green (currently 207 + N new sentiment tests).
- Full backtest completes in under 30 minutes wall-clock on target hardware (10-core, 24 GB).
