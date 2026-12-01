# Claude Handoff: Phase 1.5 Sentiment Shadow Backtest

Date: 2026-07-04
Project: `C:\share\trade\themeflow`

## Purpose

This handoff is for continuing development in Claude after repeated Codex session stalls.

The current task is to complete a dedicated Phase 1.5 sentiment shadow backtest for the second-wave system.

## Core Product Boundary

Do **not** interpret "solve Phase 1.5 through backtesting" as "find parameters that prove the hypothesis at any cost".

Correct objective:

> Use broader, faster, more stable backtesting to judge whether the "ice point -> warming" sentiment direction has a stable and usable parameter window.

Accepted outcomes:

- If a stable window exists, Phase 1.5 can be upgraded from "fixed threshold not supported" to "parameterized window supported".
- If no stable window exists, the correct conclusion is "this direction should not enter the system yet".
- Do not keep tuning until it merely looks valid.

## Hard Constraints

- Add only independent `sentiment_shadow_backtest` / shadow validation logic.
- Do not change default behavior of existing `second-wave-backtest`.
- Do not modify formal Signal Center results.
- Do not modify Workbench today signals.
- Do not modify current formal screening results.
- Do not modify currently applied second-wave parameters.
- Do not let GUI "apply profile" use sentiment-window parameters.
- Output can be shown as a research report or shadow validation result only.
- Every shadow result/profile must be marked:
  - `shadow_only=true`
  - `can_apply=false`

## Current True State

Completed:

- Plan file exists:
  - `docs/superpowers/plans/2026-07-03-sentiment-shadow-backtest.md`
- Red test file exists:
  - `tests/test_sentiment_shadow_backtest.py`
- Existing formal second-wave backtest exists:
  - `themeflow/second_wave/engine.py`
  - `themeflow/second_wave/optimizer.py`
  - `themeflow/second_wave/parameters.py`
  - `themeflow/second_wave/samples.py`
- Existing CLI command exists:
  - `second-wave-backtest` in `themeflow/cli.py`
- Existing GUI second-wave service exists:
  - `themeflow/gui/service.py`, class `GuiSecondWaveBacktestService`

Not completed:

- `themeflow/second_wave/sentiment_shadow.py` does **not** exist.
- Independent CLI command does **not** exist yet.
- Real-data shadow smoke has not run.
- GUI display for shadow result has not been implemented.

Current red test failure is expected:

```text
ModuleNotFoundError: No module named 'themeflow.second_wave.sentiment_shadow'
```

## Files To Read First

Read these before coding:

- `tests/test_sentiment_shadow_backtest.py`
- `docs/superpowers/plans/2026-07-03-sentiment-shadow-backtest.md`
- `themeflow/second_wave/optimizer.py`
- `themeflow/second_wave/engine.py`
- `themeflow/second_wave/parameters.py`
- `themeflow/second_wave/samples.py`
- `themeflow/market/limit_structure.py`
- `themeflow/schemas.py`
- `themeflow/cli.py`
- `themeflow/core/archive.py`

Ignore this previous document for development decisions because the user rejected it:

- `docs/analysis/phase-1-5-sentiment-shadow-issues-for-claude.md`

It can be deleted later if desired.

## Existing Formal Second-Wave Architecture

Formal backtest entry:

- `themeflow.second_wave.engine.run_second_wave_backtest`

Formal optimizer:

- `themeflow.second_wave.optimizer.optimize_second_wave_parameters`

Important reusable internal functions in `optimizer.py`:

- `_metrics`
- `_trade_stats`
- `_trade_rows`
- `_primary_excess`
- `_primary_rejections`
- `_candidate_chunksize`
- `_worker_count`
- `_effective_backend`
- `_parallel_backend`

Use these carefully if helpful, but do not change formal optimizer behavior.

Formal parameter space:

- `themeflow.second_wave.parameters.SecondWaveParameterSpace`

Do not add sentiment params to this formal parameter space for Phase 1.5.

## Required New Module

Create:

- `themeflow/second_wave/sentiment_shadow.py`

Required public functions/classes from current tests:

- `build_sentiment_feature_index(structures, lookbacks)`
- `attach_sentiment_features(samples, feature_index)`
- `SentimentShadowParameterSpace`
- `select_sentiment_shadow_rows(rows, params)`
- `optimize_sentiment_shadow_parameters(...)`

Later in the same module, or an adjacent module, add a runner:

- `run_sentiment_shadow_backtest(...)`

## Expected Behavior

### `build_sentiment_feature_index`

Input:

- list of `LimitUpStructure`
- tuple/list of lookbacks

Output:

- dict indexed by date.

Each date should include:

- `date`
- `limit_up_count`
- `limit_up_codes`
- `entry_sentiment_by_lookback`

Each lookback payload should include:

- `data_quality`
- `sentiment_score`
- `sentiment_percentile`
- `warming_delta`
- `limit_up_delta`
- `explode_rate`
- `board_height`
- `money_effect_delta`

This must be computed once in memory and reused for all parameter candidates.

### `attach_sentiment_features`

Input:

- second-wave sample rows
- feature index

Output:

- copied sample rows with shadow-only fields:
  - `entry_sentiment_date`
  - `entry_sentiment_quality`
  - `entry_sentiment_score`
  - `entry_sentiment_percentile`
  - `entry_warming_delta`
  - `entry_sentiment_by_lookback`
  - `entry_theme_limit_ups`

Do not mutate formal sample files or formal sample generation logic by default.

### `SentimentShadowParameterSpace`

Independent parameter space. Do not modify `SecondWaveParameterSpace`.

Parameters should include:

- `sentiment_lookback_days`
- `sentiment_percentile_max`
- `warming_delta_min`
- `limit_up_delta_min`
- `explode_rate_max`
- `board_height_min`
- `money_effect_delta_min`
- `sentiment_dormancy_relax_days`
- `sentiment_breadth_relax`
- `sentiment_chip_relax`
- `sentiment_effective_relax`
- `sentiment_second_wave_score_relax`
- `require_theme_limit_up`
- `min_theme_limit_ups`
- `require_mainline_release`

Must support:

- broad default search
- capped search with `max_combinations`
- `small_for_tests()` for fast unit tests

### `select_sentiment_shadow_rows`

This is the core shadow selection.

It should:

1. Apply a baseline-like second-wave filter.
2. If a sample fails certain gates, allow a shadow rescue only when the sentiment window matches.
3. Relax only these gates in shadow mode:
   - `dormancy_days_min`
   - `min_event_breadth`
   - `chip_cooling_min`
   - `effective_min`
   - `second_wave_score_threshold`
4. Preserve hard exclusions:
   - fake rebound scope
   - missing dormancy
   - blocked rows
   - major non-shadow gates unless explicitly modeled
5. Return:
   - `input_count`
   - `selected_count`
   - `selected_rows`
   - `rejected_by`
   - `rejected_by_primary`
   - `shadow_rescued_count`

### `optimize_sentiment_shadow_parameters`

Must:

- evaluate many shadow parameter candidates;
- use in-memory samples;
- support `process`, `thread`, and `serial`;
- emit execution metadata:
  - `backend`
  - `max_workers`
  - `candidate_count`
  - `chunksize`
  - `elapsed_seconds`
  - `candidate_per_second`
- compare each candidate to baseline;
- rank by stability/risk/precision/recall/trade-count constraints, not max single return;
- output profiles with `can_apply=false`.

Candidate output should include:

- params
- params hash
- metrics
- baseline_metrics
- delta metrics
- trade_stats
- trades
- walk_forward
- risk_flags
- `shadow_only=true`
- `can_apply=false`

## CLI To Add

Add argparse command in `themeflow/cli.py`:

```text
second-wave-sentiment-shadow
```

Suggested args:

- `--project-root`
- `--config`
- `--start-date`
- `--end-date`
- `--horizons`
- `--sample-scope`
- `--optimizer-mode`
- `--max-combinations`
- `--max-workers`
- `--parallel-backend`
- `--allow-excessive`

This command must not call formal apply functions.

## Report Artifacts

Write under:

```text
reports/backtest/sentiment_shadow/shadow_YYYYMMDD_HHMMSS/
```

Suggested files:

- `sentiment_shadow_recommendation.json`
- `sentiment_shadow_candidate_params.jsonl`
- `sentiment_shadow_data_audit.json`
- `sentiment_shadow_attribution.md`

Report must clearly state:

- strategy: `sentiment_shadow`
- phase: `1.5`
- `shadow_only=true`
- `can_apply=false`
- data quality and proxy ratio
- baseline vs shadow metrics
- execution metadata

## Test Commands

Primary:

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_sentiment_shadow_backtest
```

Then run existing second-wave regression:

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_second_wave_backtest
```

Potential real-data smoke after CLI exists:

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli second-wave-sentiment-shadow --project-root C:\share\trade\themeflow --config C:\share\trade\themeflow\configs\themeflow.json --horizons 3,5,10 --sample-scope all --optimizer-mode coarse_to_fine --max-combinations 40000 --max-workers 10 --parallel-backend process --start-date 2026-05-01 --end-date 2026-07-02 --allow-excessive
```

If this is too slow, first smoke with:

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli second-wave-sentiment-shadow --project-root C:\share\trade\themeflow --config C:\share\trade\themeflow\configs\themeflow.json --horizons 3,5 --sample-scope all --optimizer-mode coarse_to_fine --max-combinations 2000 --max-workers 4 --parallel-backend thread --start-date 2026-06-01 --end-date 2026-07-02
```

## Important User Preference

The user wants full development, not MVP. However, do not force-fit the hypothesis.

If the backtest cannot find a stable parameter window, the product should report that clearly.

## Current Next Step

Start by implementing `themeflow/second_wave/sentiment_shadow.py` until `tests.test_sentiment_shadow_backtest` passes.

Then add CLI and report runner.
