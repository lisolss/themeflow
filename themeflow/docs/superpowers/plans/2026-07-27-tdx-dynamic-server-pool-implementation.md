# ThemeFlow Dynamic TDX Server Pool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace ThemeFlow's fixed pytdx endpoint dependency with a file-backed, continuously refreshed TDX server pool that validates real quotes, fans concurrent batches across healthy nodes, and preserves a last-known-good pool.

**Architecture:** A new `tdx_server_pool` module collects candidate endpoints, probes them with real pytdx quote/K-line requests, ranks healthy endpoints, and atomically publishes runtime state. A new CLI and fixed-time Windows task refresh the state at 08:20 and hourly through 15:20. `TdxLive` consumes the state per invocation, rotates the server order for each batch, and retains existing short-lived per-batch connections and immediate failover.

**Tech Stack:** Python 3.11, `pytdx`, `mootdx`/`tdxpy` candidate lists, `ThreadPoolExecutor`, existing `atomic_write_json`, argparse CLI, PowerShell Scheduled Tasks, unittest.

---

## File structure

| Path | Responsibility |
|---|---|
| `themeflow/market/tdx_server_pool.py` | Candidate collection, real-protocol probes, scoring, state/history I/O, refresh orchestration, active-pool loading and stable rotation. |
| `themeflow/market/tdx_live.py` | Reads active server state unless a caller explicitly injects `tdx_servers`; rotates default pool by batch; retains existing per-attempt pytdx connections and failover. |
| `themeflow/cli.py` | Adds `tdx-server-refresh` and serializable refresh summary output. |
| `scripts/tdx_server_refresh.ps1` | Invokes the new CLI with the project runtime Python. |
| `configs/scheduler.json` | Adds fixed weekday refresh times `08:20` through `15:20`. |
| `scripts/scheduler_common.ps1` | Registers the extra task with the install script. |
| `themeflow/scheduler/windows_tasks.py` | Exposes the task in GUI/scheduler status and default config. |
| `tests/test_tdx_server_pool.py` | Unit tests for candidate collection, probe semantics, ranking, last-good behavior, and state/rotation helpers. |
| `tests/test_integrations.py` | `TdxLive` state loading, explicit injection priority, rotation, and runtime fallback tests. |
| `tests/test_doctor_scripts.py` | New script and scheduled task contract checks. |
| `README.md` | Documents operations commands, cadence, runtime files, and failure semantics. |
| `docs/superpowers/specs/2026-07-20-tdx-dynamic-server-pool-design.md` | Marks the approved design as implemented after verification. |

## Task 1: Define the runtime-state and candidate-loading boundary

**Files:**
- Create: `themeflow/market/tdx_server_pool.py`
- Create: `tests/test_tdx_server_pool.py`

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path

from themeflow.market.tdx_server_pool import collect_candidates, load_active_servers


def test_collect_candidates_deduplicates_prior_pool_sources_and_bootstrap():
    prior = [("10.0.0.1", 7709), ("10.0.0.2", 7709)]
    sources = [
        [("10.0.0.2", 7709), ("10.0.0.3", 7709)],
        [("10.0.0.3", 7709), ("10.0.0.4", 7709)],
    ]

    assert collect_candidates(prior=prior, sources=sources, bootstrap=[("10.0.0.4", 7709)]) == [
        ("10.0.0.1", 7709),
        ("10.0.0.2", 7709),
        ("10.0.0.3", 7709),
        ("10.0.0.4", 7709),
    ]


def test_load_active_servers_ignores_invalid_rows_and_keeps_valid_rows(tmp_path: Path):
    state_path = tmp_path / "tdx_server_pool.json"
    state_path.write_text(
        '{"active_servers":[{"ip":"1.2.3.4","port":7709,"quote_ok":true},'
        '{"ip":"bad","port":"x","quote_ok":true},'
        '{"ip":"1.2.3.5","port":7709,"quote_ok":false}]}',
        encoding="utf-8",
    )

    assert load_active_servers(state_path) == [("1.2.3.4", 7709)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool -v`

Expected: import failure because `themeflow.market.tdx_server_pool` does not exist.

- [ ] **Step 3: Write the minimal state implementation**

Create `themeflow/market/tdx_server_pool.py` exporting `BOOTSTRAP_TDX_SERVERS`, `collect_candidates`, and `load_active_servers`. Set `BOOTSTRAP_TDX_SERVERS` to `180.153.18.170:7709`, `117.34.114.20:7709`, `117.34.114.27:7709`, and `115.238.56.198:7709`. `collect_candidates` accepts keyword-only `prior`, `sources`, and optional `bootstrap`; `load_active_servers` accepts a file path and keyword-only `max_age_days=7`.

Normalize all endpoints to `(str(ip), int(port))`, preserve first-seen order, reject bad endpoints, read JSON using `utf-8-sig`, and return `[]` for missing or malformed state. Only accept `quote_ok is True`; when a valid generated timestamp exists, reject state older than seven days. Do not import external server-list packages during module import.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool -v`

Expected: both tests pass.

- [ ] **Step 5: Commit checkpoint when a safe project worktree exists**

```powershell
& 'C:\Program Files\Git\cmd\git.exe' add themeflow/themeflow/market/tdx_server_pool.py themeflow/tests/test_tdx_server_pool.py
& 'C:\Program Files\Git\cmd\git.exe' commit -m "feat: add TDX server-pool state helpers"
```

Do not run this commit while `C:\share\trade\themeflow` remains an untracked directory of the parent repository; record the repository-boundary condition instead.

## Task 2: Implement real-protocol probes, scoring, and last-good refresh behavior

**Files:**
- Modify: `themeflow/market/tdx_server_pool.py`
- Modify: `tests/test_tdx_server_pool.py`

- [ ] **Step 1: Write failing probe and refresh tests**

```python
class QuoteOnlyApi:
    def connect(self, ip, port, time_out):
        return True

    def get_security_quotes(self, symbols):
        return [
            {"code": "000001", "price": 10.0, "last_close": 9.9},
            {"code": "600519", "price": 1500.0, "last_close": 1490.0},
        ]

    def get_security_bars(self, category, market, code, start, count):
        return []

    def disconnect(self):
        pass


def test_full_probe_rejects_valid_quotes_when_daily_bar_is_empty():
    row = probe_server(("10.0.0.1", 7709), mode="full", api_factory=QuoteOnlyApi, timeout_seconds=0.1)
    assert row["healthy"] is False
    assert row["error"] == "empty_bars"


def test_active_probe_does_not_call_bars_and_accepts_valid_quotes():
    row = probe_server(("10.0.0.1", 7709), mode="active", api_factory=QuoteOnlyApi, timeout_seconds=0.1)
    assert row["healthy"] is True
    assert row["bars_ok"] is None


def test_refresh_keeps_last_good_active_servers_when_no_endpoint_is_healthy(tmp_path: Path):
    state_path = tmp_path / "pool.json"
    atomic_write_json(state_path, {
        "schema_version": 1,
        "generated_at": "2026-07-27T00:00:00+00:00",
        "active_servers": [{"ip": "1.2.3.4", "port": 7709, "quote_ok": True}],
    })

    result = refresh_server_pool(
        mode="full",
        state_path=state_path,
        history_path=tmp_path / "history.jsonl",
        candidates=[("10.0.0.1", 7709)],
        probe=lambda endpoint, mode: {"ip": endpoint[0], "port": endpoint[1], "healthy": False, "error": "empty_quotes"},
    )

    assert result["status"] == "failed"
    assert load_active_servers(state_path) == [("1.2.3.4", 7709)]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool -v`

Expected: import failures for `probe_server` and `refresh_server_pool`.

- [ ] **Step 3: Write probe implementation**

Implement `probe_server(endpoint, *, mode, api_factory=None, timeout_seconds=2.0) -> dict[str, Any]`.

Import `pytdx.hq.TdxHq_API` inside the default factory. Connect with the timeout, request exactly `[(0, "000001"), (1, "600519")]`, require both codes with positive `price` and `last_close`, and in `full` mode require a nonempty `get_security_bars(4, 0, "000001", 0, 1)` result. Return structured error rows rather than raise, record timing, and disconnect after successful connection.

- [ ] **Step 4: Write refresh, scoring, and history implementation**

Implement `refresh_server_pool(*, mode, state_path, history_path, candidates=None, active_limit=8, max_workers=None, timeout_seconds=2.0, probe=None) -> dict[str, Any]`.

`auto` performs full when the local China date has no full success, otherwise active. Full scans merge prior state, mootdx HQ hosts, tdxpy HQ hosts, current defaults, and bootstrap endpoints. Active scans only the active list, falling back to full when it is missing. Use 16 full-scan workers and 8 active-scan workers by default. Merge prior counters, rank by success count descending, failures ascending, latency ascending, endpoint, assign `primary`, two `hot_standby`, and `reserve`, atomically publish only a nonempty active pool, and append one JSONL summary for every attempt.

- [ ] **Step 5: Run test to verify it passes**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool -v`

Expected: candidate, probe, ranking, history, and last-good tests pass.

- [ ] **Step 6: Add and pass regressions for partial quotes and roles**

Add `test_probe_rejects_partial_quote_payload`, using a fake API that returns only `000001`, and assert `error == "partial_quotes"`. Add `test_refresh_assigns_primary_hot_standby_and_reserve_in_rank_order`, using four deterministic successful probe rows with different latency/counters, and assert roles are `primary`, `hot_standby`, `hot_standby`, `reserve` in the persisted state.

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool -v`

Expected: all tests pass without network access.

## Task 3: Integrate active state and deterministic rotation into TdxLive

**Files:**
- Modify: `themeflow/market/tdx_live.py`
- Modify: `tests/test_integrations.py`

- [ ] **Step 1: Write failing integration tests**

```python
def test_tdx_live_prefers_active_pool_when_no_explicit_servers(tmp_path: Path):
    state_path = tmp_path / "pool.json"
    atomic_write_json(state_path, {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "active_servers": [{"ip": "10.0.0.11", "port": 7709, "quote_ok": True}],
    })
    assert TdxLive(server_pool_path=state_path)._tdx_servers()[:1] == (("10.0.0.11", 7709),)


def test_tdx_live_explicit_servers_bypass_runtime_pool(tmp_path: Path):
    live = TdxLive(tdx_servers=[("10.0.0.99", 7709)], server_pool_path=tmp_path / "missing.json")
    assert live._tdx_servers() == (("10.0.0.99", 7709),)


def test_tdx_live_rotates_first_server_by_batch_codes(tmp_path: Path):
    live = TdxLive(tdx_servers=[("10.0.0.1", 7709), ("10.0.0.2", 7709), ("10.0.0.3", 7709)])
    assert live._rotated_tdx_servers(["000001"]) != live._rotated_tdx_servers(["600519"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_integrations -v`

Expected: unknown constructor keyword and missing rotation helper.

- [ ] **Step 3: Write minimal TdxLive integration**

Add `server_pool_path: Path | str | None = None`, make explicit `tdx_servers` bypass the runtime file, otherwise append active state servers before nonduplicates from `DEFAULT_TDX_SERVERS`, and add `_rotated_tdx_servers(codes)`. Compute a stable integer offset from normalized first/last code and batch length without `hash()`. Iterate rotated servers in `_quote_with_pytdx` while retaining existing recursive batch splitting and reasons.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_integrations -v`

Expected: all existing TdxLive fallback/error tests plus new state/rotation tests pass.

- [ ] **Step 5: Add and pass a fake-API empty-first-server failover regression**

Patch fake `pytdx.hq.TdxHq_API` so `10.0.0.1` returns an empty quote list and `10.0.0.2` returns valid quotes. Assert the final result is available and both endpoint attempts occurred.

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_integrations -v`

Expected: pass.

## Task 4: Add CLI and weekday fixed-time refresh task

**Files:**
- Modify: `themeflow/cli.py`
- Create: `scripts/tdx_server_refresh.ps1`
- Modify: `configs/scheduler.json`
- Modify: `scripts/scheduler_common.ps1`
- Modify: `scripts/install_scheduler.ps1`
- Modify: `themeflow/scheduler/windows_tasks.py`
- Modify: `tests/test_doctor_scripts.py`

- [ ] **Step 1: Write failing CLI and scheduler tests**

```python
def test_tdx_server_refresh_cli_writes_summary(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("themeflow.cli.refresh_server_pool", lambda **kwargs: {
        "status": "ready", "mode": "full", "active_count": 3, "state_path": str(tmp_path / "pool.json")
    })
    assert main(["tdx-server-refresh", "--mode", "full", "--state-path", str(tmp_path / "pool.json")]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ready"
```

Add scheduler assertions for the exact times `08:20`, `09:20`, `10:20`, `11:20`, `12:20`, `13:20`, `14:20`, `15:20`, and static script assertions for `tdx-server-refresh` and `.venv-runtime\Scripts\python.exe`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_doctor_scripts tests.test_integrations -v`

Expected: missing CLI command, script, and scheduler task failures.

- [ ] **Step 3: Write CLI and PowerShell entry point**

Add `cmd_tdx_server_refresh(args)` and parser registration with `--mode`, `--state-path`, `--history-path`, `--active-limit`, `--max-workers`, and `--timeout-seconds`. Resolve default state/history under `project_root/data/runtime` and print JSON summary.

Create `scripts/tdx_server_refresh.ps1` following `scripts/intraday.ps1`: use `$ErrorActionPreference = "Stop"`, select `.venv-runtime\Scripts\python.exe`, `Push-Location $Root`, run `tdx-server-refresh --mode auto`, then restore location in `finally`.

- [ ] **Step 4: Register the fixed-time task**

Add `tdx_server_refresh` to `configs/scheduler.json`, `Get-ThemeFlowTaskSpecs`, `DEFAULT_SCHEDULER_CONFIG`, and `TASK_NAMES`. Use fixed weekday times only and ordinary `IgnoreNew`/`StartWhenAvailable` settings. Do not create a looping script or a resident process.

- [ ] **Step 5: Run test to verify it passes**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_doctor_scripts tests.test_integrations -v`

Expected: pass.

## Task 5: Document operation, validate, and review

**Files:**
- Modify: `README.md`
- Modify: `docs/superpowers/specs/2026-07-20-tdx-dynamic-server-pool-design.md`

- [ ] **Step 1: Add operations documentation**

Document these commands and semantics:

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli tdx-server-refresh --mode full
.\.venv-runtime\Scripts\python.exe -m themeflow.cli tdx-server-refresh --mode active
Get-Content .\data\runtime\tdx_server_pool.json
```

Explain the 08:20 full scan, hourly active probe, last-known-good preservation, `degraded` state, runtime failover, short-lived connections, and Qeyes isolation.

- [ ] **Step 2: Run affected automated tests**

Run: `.\.venv-runtime\Scripts\python.exe -m unittest tests.test_tdx_server_pool tests.test_integrations tests.test_doctor_scripts -v`

Expected: pass.

- [ ] **Step 3: Run live smoke tests**

Run:

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli tdx-server-refresh --mode full --timeout-seconds 2.0
.\.venv-runtime\Scripts\python.exe -m themeflow.cli tdx-server-refresh --mode active --timeout-seconds 2.0
```

Then run a two-code pytdx quote through `TdxLive(provider="pytdx")`. Expected: an active pool is published with `quote_ok=true` endpoints and both rows are available when public endpoints are reachable; if none are reachable, the last-good pool remains intact and errors are explicit.

- [ ] **Step 4: Mark the design implemented only after validation and request review**

Update the design status with the actual test and smoke result. Review the diff against approved scope: no Qeyes files, no persistent process, no gateway dependency, fixed-time scheduler only, and real quote validation. Report the parent-repository boundary instead of committing unrelated untracked files.
