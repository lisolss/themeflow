# Second-Wave Materialized Screening Implementation Plan

**Status:** Completed on 2026-07-15 and running through the configured scheduler.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Replace request-time second-wave recomputation with a five-minute background materialization pipeline and a fast, versioned GUI snapshot reader.

**Architecture:** A focused `SecondWaveMaterializer` computes and atomically publishes `data/runtime/second_wave/latest.json`, while SQLite persists normalized signal rows across runs. The GUI reads only the last successful snapshot; a Windows scheduled script runs from 08:30 to 16:00 and invokes refresh every five minutes independently of the GUI.

**Tech Stack:** Python 3.11 standard library (`sqlite3`, `hashlib`, `json`, `pathlib`), existing ThemeFlow services, PowerShell Windows Task Scheduler, vanilla JavaScript, `unittest`/Node tests.

---

## File map

- Create `themeflow/second_wave/materialized.py`: runtime paths, input fingerprints, SQLite cache, lock, refresh, snapshot/status readers.
- Create `tests/test_second_wave_materialized.py`: materializer unit and integration tests.
- Modify `themeflow/cli.py`: `second-wave-refresh` command.
- Modify `themeflow/gui/service.py`: snapshot-backed second-wave signal and active-screening reads.
- Modify `themeflow/gui/static/app.js`: immediate source feedback and freshness display.
- Modify `themeflow/gui/static/index.html`: freshness/status element where needed.
- Modify `tests/test_gui_service.py`: ensure GUI never computes second-wave rows on GET.
- Modify `tests/test_gui_state.js`: freshness helpers if placed in `gui_state.js`.
- Modify `themeflow/gui/static/gui_state.js`: pure freshness-state helper.
- Create `scripts/second_wave_refresh.ps1`: 08:30–16:00 five-minute loop.
- Modify `configs/scheduler.json`, `themeflow/scheduler/windows_tasks.py`, and `scripts/scheduler_common.ps1`: register/display the new task.
- Modify `tests/test_doctor_scripts.py`: scheduler and script assertions.
- Modify `README.md`: operational behavior and installation note.

### Task 1: Materializer behavior tests

**Files:**
- Create: `tests/test_second_wave_materialized.py`

- [x] Write a fixture with temporary config, reports, active parameters, state, effectiveness and market files.
- [x] Write failing tests for `runtime_paths`, first refresh publication, same-input no-op, cache reuse, parameter-only change, last-good retention after failure, and source-change rejection.
- [x] Run `C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe -m unittest tests.test_second_wave_materialized -v` and verify failures report missing `themeflow.second_wave.materialized`.

### Task 2: Runtime paths, lock, stable hashing and SQLite cache

**Files:**
- Create: `themeflow/second_wave/materialized.py`
- Test: `tests/test_second_wave_materialized.py`

- [x] Implement `SecondWaveRuntimePaths`, `_stable_hash`, `_file_revision`, `_atomic_status`, and a non-blocking lock created with exclusive file creation.
- [x] Implement `NormalizedSignalCache` with schema:

```sql
CREATE TABLE IF NOT EXISTS normalized_signal_cache (
  signal_id TEXT NOT NULL,
  signal_fingerprint TEXT NOT NULL,
  context_revision TEXT NOT NULL,
  normalized_json TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(signal_id, signal_fingerprint, context_revision)
)
```

- [x] Add `get`, `put`, `delete_not_in`, and context-managed transaction behavior.
- [x] Run the targeted materializer tests and make cache/path tests pass.

### Task 3: Refresh pipeline and atomic snapshot

**Files:**
- Modify: `themeflow/second_wave/materialized.py`
- Test: `tests/test_second_wave_materialized.py`

- [x] Implement `SecondWaveMaterializer.refresh(force=False, now=None)` using current formal signals and accepted active second-wave parameters.
- [x] Compute source, state, effectiveness, config and relevant market-file revisions.
- [x] Return `noop` when the last successful snapshot has the same input fingerprint.
- [x] Reuse cached normalized rows; compute only misses with `normalize_second_wave_signal`, including the existing live-candidate fallback through a shared helper.
- [x] Run `select_second_wave_rows`, summarize selected rows, re-read source identity, and refuse publication when it changed.
- [x] Atomically publish `latest.json`; update `refresh_status.json`; keep last-good on exceptions.
- [x] Make all materializer tests pass.

### Task 4: CLI command

**Files:**
- Modify: `themeflow/cli.py`
- Test: `tests/test_second_wave_materialized.py`

- [x] Add `cmd_second_wave_refresh(args)` that constructs the materializer, calls `refresh`, prints JSON, and exits non-zero only for failed refreshes.
- [x] Add parser arguments `--project-root`, `--config`, and `--force`.
- [x] Add a subprocess test that invokes `python -m themeflow.cli second-wave-refresh ... --force` and validates JSON output and snapshot creation.
- [x] Run the targeted tests.

### Task 5: Snapshot-backed GUI API

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `tests/test_gui_service.py`

- [x] Write a failing test that creates `latest.json`, patches `_current_screening_source` and `normalize_second_wave_signal` to raise, then verifies `GuiSignalService.query(source="second_wave")` still succeeds.
- [x] Add snapshot readers from `themeflow.second_wave.materialized`.
- [x] Change `GuiSignalService._rows("second_wave")` to use snapshot rows and source revision only.
- [x] Include `snapshot_status`, `generated_at`, `source_as_of`, `next_refresh_at`, `freshness_seconds`, and `refresh_status` in the query response.
- [x] Change `GuiSecondWaveBacktestService._active_screening` to prefer the same snapshot and only report unavailable when no snapshot exists; never compute a preview during GET.
- [x] Run GUI service tests.

### Task 6: Immediate frontend switching and freshness UI

**Files:**
- Modify: `themeflow/gui/static/gui_state.js`
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/index.html`
- Modify: `tests/test_gui_state.js`
- Modify: `tests/test_gui_service.py`

- [x] Add pure helper `signalFreshness(snapshot, now)` returning `fresh`, `delayed`, `stale`, or `unavailable` using 7/15-minute thresholds.
- [x] Add Node tests for threshold boundaries and missing timestamps.
- [x] On source click, immediately update active controls, render a loading state, then request the page.
- [x] Render “数据时间 / 生成时间 / 下一轮” and stale/failure messages without clearing last-good rows.
- [x] Ensure manual page refresh only re-fetches snapshot APIs.
- [x] Run Node and static GUI tests.

### Task 7: Five-minute background scheduler

**Files:**
- Create: `scripts/second_wave_refresh.ps1`
- Modify: `configs/scheduler.json`
- Modify: `themeflow/scheduler/windows_tasks.py`
- Modify: `scripts/scheduler_common.ps1`
- Modify: `scripts/install_scheduler.ps1`
- Modify: `tests/test_doctor_scripts.py`

- [x] Write failing tests asserting a `second_wave_refresh` task exists with start `08:30`, end `16:00`, interval `5`, and the correct script.
- [x] Add the task to Python and PowerShell scheduler spec lists.
- [x] Implement the PowerShell loop: align to five-minute boundaries, invoke CLI, continue after failures, stop after 16:00, and use hidden/background-safe behavior.
- [x] Configure Task Scheduler to start at 08:30 on weekdays, ignore overlapping instances, start when available, and allow an eight-hour execution limit.
- [x] Add `--once` to the script for tests/manual execution.
- [x] Run scheduler tests and PowerShell parser checks.

### Task 8: Regression and performance verification

**Files:**
- Modify: `README.md`
- Test: existing suites

- [x] Document snapshot paths, task installation, freshness semantics, manual CLI refresh, and failure recovery.
- [x] Run:

```powershell
C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe -m unittest tests.test_second_wave_materialized tests.test_gui_service tests.test_doctor_scripts -v
node C:\share\trade\themeflow\tests\test_gui_state.js
```

- [x] Run the full Python suite with discovery and record unrelated pre-existing failures separately.
- [x] Generate a real snapshot with `second-wave-refresh --force`.
- [x] Time five repeated official and second-wave API calls; require second-wave P95 under 300ms and verify no `QeyesReader.daily_bars` calls during GET.
- [x] Verify a second unchanged background run returns `noop` quickly.
- [x] Inspect `latest.json` and `refresh_status.json` for exact source revision and freshness metadata.
- [x] Review changed files for secrets, absolute environment leakage beyond existing project defaults, and accidental unrelated edits.

## Completion Record

- Runtime files: data/runtime/second_wave/cache.sqlite3, latest.json, efresh_status.json.
- Scheduler: second_wave_refresh, weekdays from 08:30 to 16:00 at five-minute intervals.
- GUI capability: second_wave_materialized_v1.
- A current unchanged run returns 
oop without replacing the last successful snapshot.

