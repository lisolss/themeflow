# Second Wave Backtest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the complete dedicated second-wave backtest, optimization, profile application, and GUI selection workflow.

**Architecture:** Add a focused `themeflow.second_wave` package for core behavior and keep existing adaptive backtest intact. Integrate at edges through CLI, strategy-aware parameter registry, GUI service/API/task registry, and static frontend.

**Tech Stack:** Python standard library, existing ThemeFlow JSON/JSONL archive helpers, existing market replay helpers, stdlib HTTP GUI server, static HTML/CSS/JavaScript, unittest/pytest-compatible tests.

---

### Task 1: Core Parameter Space

**Files:**
- Create: `themeflow/second_wave/__init__.py`
- Create: `themeflow/second_wave/parameters.py`
- Test: `tests/test_second_wave_backtest.py`

- [ ] **Step 1: Write failing tests**

```python
from themeflow.second_wave.parameters import SecondWaveParameterSpace

def test_parameter_space_exposes_chinese_labels_and_full_grid_guard():
    space = SecondWaveParameterSpace()
    groups = space.groups()
    assert "event_reaction" in groups
    assert groups["event_reaction"][0]["label_zh"]
    preview = space.expand(mode="full_grid", max_combinations=2)
    assert preview["blocked"] is True
    assert preview["combinations_count"] > 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv-runtime\Scripts\python.exe -m pytest tests/test_second_wave_backtest.py -q`

Expected: import failure for `themeflow.second_wave`.

- [ ] **Step 3: Implement parameter metadata and expansion**

Create `ParameterDefinition`, defaults, coarse/fine values, hash generation, and `SecondWaveParameterSpace.expand()`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv-runtime\Scripts\python.exe -m pytest tests/test_second_wave_backtest.py -q`

Expected: PASS for parameter tests.

### Task 2: Samples and Data Audit

**Files:**
- Create: `themeflow/second_wave/samples.py`
- Test: `tests/test_second_wave_backtest.py`

- [ ] **Step 1: Write failing tests**

```python
from themeflow.second_wave.samples import build_second_wave_samples, audit_second_wave_data

def test_samples_classify_resurrection_fake_rebound_and_missing_inputs():
    samples = build_second_wave_samples(signals, outcomes_by_horizon={3: outcomes})
    assert {row["sample_scope"] for row in samples} == {"resurrection", "fake_rebound"}
    audit = audit_second_wave_data(samples, horizons=(3, 5))
    assert audit["missing_counts"]["missing_effectiveness"] == 1
    assert audit["missing_details"][0]["theme_id"]
```

- [ ] **Step 2: Run test to verify it fails**

Expected: missing functions.

- [ ] **Step 3: Implement discovery-normalization helpers**

Normalize `event_reaction`, `chip_cooling`, `effectiveness`, `dormancy_days`, pools, and outcomes. Emit exact missing reason details.

- [ ] **Step 4: Run focused tests**

Expected: sample and audit tests pass.

### Task 3: Scoring and Optimizer

**Files:**
- Create: `themeflow/second_wave/scoring.py`
- Create: `themeflow/second_wave/optimizer.py`
- Test: `tests/test_second_wave_backtest.py`

- [ ] **Step 1: Write failing tests**

```python
from themeflow.second_wave.optimizer import optimize_second_wave_parameters

def test_optimizer_returns_profiles_and_pareto_rows():
    result = optimize_second_wave_parameters(samples, optimizer_mode="coarse_to_fine")
    assert result["profiles"]["best_second_wave"]["strategy"] == "second_wave"
    assert result["pareto"]
    assert result["top_candidates"][0]["resurrection_precision"] >= 0
```

- [ ] **Step 2: Run test to verify it fails**

Expected: missing optimizer.

- [ ] **Step 3: Implement scoring, walk-forward, Pareto, profiles, and blockers**

Compute returns, precision, recall, fake rebound filtering, drawdown, missed count, stability, score, risk flags, and profile selectors.

- [ ] **Step 4: Run focused tests**

Expected: optimizer tests pass.

### Task 4: Engine and CLI

**Files:**
- Create: `themeflow/second_wave/engine.py`
- Modify: `themeflow/cli.py`
- Test: `tests/test_second_wave_backtest.py`

- [ ] **Step 1: Write failing tests**

```python
from themeflow.second_wave.engine import run_second_wave_backtest

def test_engine_writes_required_artifacts():
    result = run_second_wave_backtest(root, config_path, start_date="2026-06-01", end_date="2026-06-30", horizons=(3, 5, 10))
    assert Path(result["recommendation_path"]).name == "second_wave_recommendation.json"
    assert (Path(result["run_dir"]) / "second_wave_data_audit.json").exists()
```

- [ ] **Step 2: Run test to verify it fails**

Expected: missing engine/CLI command.

- [ ] **Step 3: Implement engine and `second-wave-backtest` CLI**

Use existing config, report roots, market roots, benchmark resolution, outcome replay, and artifact writes.

- [ ] **Step 4: Run CLI test**

Run the new command in a temp fixture and assert recommendation/profiles exist.

### Task 5: Strategy-Aware Registry Application

**Files:**
- Modify: `themeflow/calibration/registry.py`
- Test: `tests/test_parameter_registry.py`

- [ ] **Step 1: Write failing tests**

```python
from themeflow.calibration.registry import apply_strategy_profile

def test_apply_second_wave_profile_writes_strategy_namespace():
    applied = apply_strategy_profile(registry, recommendation, "best_second_wave", strategy="second_wave", operator="me", reason="ok")
    assert applied["strategy"] == "second_wave"
    assert json.loads((registry / "strategies" / "second_wave" / "active.json").read_text())["dormancy_days_min"] == 45
```

- [ ] **Step 2: Run test to verify it fails**

Expected: missing `apply_strategy_profile`.

- [ ] **Step 3: Implement generic strategy profile application**

Keep existing `apply_adaptive_profile` behavior unchanged and add namespaced active/current/history paths.

- [ ] **Step 4: Run registry tests**

Expected: existing adaptive tests and new strategy tests pass.

### Task 6: GUI Service, API, Task Registry, and Artifacts

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `themeflow/gui/server.py`
- Test: `tests/test_gui_service.py`

- [ ] **Step 1: Write failing tests**

```python
def test_gui_second_wave_service_exposes_latest_and_applies_profile():
    latest = GuiSecondWaveBacktestService(root, config_path).latest()
    assert latest["strategy"] == "second_wave"
    assert "result_rows" in latest
```

- [ ] **Step 2: Run test to verify it fails**

Expected: missing GUI service/API/task.

- [ ] **Step 3: Implement `GuiSecondWaveBacktestService`**

Expose latest recommendation, result rows, profile cards, config defaults, and apply/apply-and-screen actions.

- [ ] **Step 4: Wire server endpoints and task registry**

Add `GET /api/second-wave-backtest`, `POST /api/second-wave-apply`, and task `second_wave_backtest`.

- [ ] **Step 5: Run GUI tests**

Expected: GUI service tests pass.

### Task 7: Static Frontend

**Files:**
- Modify: `themeflow/gui/static/index.html`
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/style.css`
- Test: `tests/test_gui_service.py`

- [ ] **Step 1: Write failing static assertions**

Assert the HTML/JS contains second-wave tab controls, date inputs, sorting, profile cards, API calls, and apply-and-screen hooks.

- [ ] **Step 2: Run test to verify it fails**

Expected: missing static hooks.

- [ ] **Step 3: Implement UI**

Add tabbed adaptive/second-wave page, controls, status, audit details, sortable table, profile cards, and apply actions.

- [ ] **Step 4: Run static tests**

Expected: static assertions pass.

### Task 8: Final Verification

**Files:**
- Modify: `docs/development_log.md`
- Run tests

- [ ] **Step 1: Add development log entry**

Record second-wave backtest system, artifacts, GUI workflow, and remaining data completeness discussion points.

- [ ] **Step 2: Run targeted tests**

Run:

```powershell
.venv-runtime\Scripts\python.exe -m pytest tests/test_second_wave_backtest.py tests/test_parameter_registry.py tests/test_gui_service.py -q
```

- [ ] **Step 3: Run full tests**

Run:

```powershell
.venv-runtime\Scripts\python.exe -m pytest tests -q
```

- [ ] **Step 4: Review**

Perform a code-review style self-check and fix Critical/Important issues before final response.
