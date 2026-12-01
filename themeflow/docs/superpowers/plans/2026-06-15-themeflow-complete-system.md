# ThemeFlow Complete System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the full ThemeFlow system in `C:\share\trade\themeflow`: full-market theme lifecycle, evidence ledger, human control, market attention, signals, reports, and backtesting.

**Architecture:** The system is a Python package using dependency-light standard-library foundations first: `sqlite3`, `csv`, `json`, `unittest`, and optional provider adapters for future LLM/TDX integrations. Business state flows through schemas, repositories, evidence ledgers, signal generation, reports, and replayable outcomes.

**Tech Stack:** Python 3.11, standard library, optional OpenAI-compatible HTTP providers, Qeyes read-only CSV data, JSONL reports, SQLite-compatible storage with adapter boundary for future DuckDB.

---

## Status Update 2026-06-16

This historical plan has been implemented and extended. The current system now includes the original skeleton plus multi-source ingest, cold start, Qeyes market evidence, benchmark fail-closed policy, lifecycle states, signal ranking, LLM routing, human decisions, backfill, outcome replay, calibration, realtime capital snapshot, quote pool generation, and persistent state ledgers.

Current documentation has moved into:

- `README.md` for the operator runbook and current state.
- `docs\architecture.md` for system architecture and module boundaries.
- `docs\algorithms.md` for implemented scoring and state rules.
- `docs\implementation_path.md` for trial and production path.
- `docs\legacy_issues.md` for unresolved gaps and risk tracking.
- `docs\specs\2026-06-15-themeflow-design.md` for full product design.

The remaining work is no longer basic scaffolding. It is mainly production hardening: live quote reliability, semantic theme merging, richer attention modelling, outcome attribution, human workflow, and database-backed domain storage.

### Task 1: Core Schemas And Package Skeleton

**Files:**
- Create: `C:\share\trade\themeflow\themeflow\schemas.py`
- Create: `C:\share\trade\themeflow\themeflow\__init__.py`
- Test: `C:\share\trade\themeflow\tests\test_schemas.py`

- [ ] **Step 1: Write failing tests**

```python
from datetime import datetime, timezone
from themeflow.schemas import Theme, ThemeState, Evidence, Signal

def test_theme_defaults_to_unknown_state():
    theme = Theme(theme_id="theme_mlcc", name="MLCC涨价")
    assert theme.state is ThemeState.UNKNOWN
    assert theme.core_pool == []

def test_signal_requires_why_now_and_failure_condition():
    signal = Signal(
        signal_id="sig1",
        theme_id="theme_mlcc",
        signal_type="STRONG_BUY",
        priority="P0",
        from_state=ThemeState.DORMANT,
        to_state=ThemeState.RESURRECTION,
        triggered_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        why_now="资金重新确认，前强主线退潮",
        failure_condition=["leader 放量回落"],
    )
    assert signal.why_now
    assert signal.failure_condition
```

- [ ] **Step 2: Run test to verify it fails**

Run: `D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe -m unittest tests.test_schemas -v`
Expected: FAIL or import error because `themeflow.schemas` is missing.

- [ ] **Step 3: Implement schemas**

Create dataclasses and enums for `ThemeState`, `Theme`, `Evidence`, `StateTransition`, `Signal`, `HumanDecision`, `Outcome`, and `AttentionSnapshot`.

- [ ] **Step 4: Run test to verify it passes**

Run the same command. Expected: PASS.

### Task 2: Config, Archive, And Storage Foundation

**Files:**
- Create: `themeflow/core/config.py`
- Create: `themeflow/core/archive.py`
- Create: `themeflow/core/storage.py`
- Test: `tests/test_core.py`

- [ ] **Step 1: Write failing tests** for loading defaults, atomic JSON/JSONL writes, and SQLite schema initialization.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement minimal config/archive/storage.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 3: Qeyes Read-Only Market Layer

**Files:**
- Create: `themeflow/market/qeyes_reader.py`
- Create: `themeflow/market/sector_map.py`
- Create: `themeflow/market/rs.py`
- Test: `tests/test_market.py`

- [ ] **Step 1: Write failing tests** for filtering dirty daily rows, reading `big_table.csv`, and computing relative strength.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement readers with standard `csv`.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 4: Data Quality And Cold Start Import

**Files:**
- Create: `themeflow/ingest/data_quality.py`
- Create: `themeflow/ingest/signals_importer.py`
- Test: `tests/test_ingest.py`

- [ ] **Step 1: Write failing tests** for detecting missing dates, tiny files, invalid JSON, and mapping signal rows into CatalystEvent-like dicts.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement audit and importer.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 5: Theme Repository And Pool Builder

**Files:**
- Create: `themeflow/theme/repository.py`
- Create: `themeflow/theme/pool_builder.py`
- Test: `tests/test_theme.py`

- [ ] **Step 1: Write failing tests** for creating themes, merging repeated concepts, assigning pool reasons, and selecting leaders by RS/volume evidence.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement repository and pool builder.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 6: Market Attention And Lifecycle Engine

**Files:**
- Create: `themeflow/attention/router.py`
- Create: `themeflow/lifecycle/engine.py`
- Test: `tests/test_lifecycle.py`

- [ ] **Step 1: Write failing tests** for `seedling -> ignition`, `dormant -> resurrection`, `main_wave -> divergence`, and attention states.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement deterministic evidence-based rules.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 7: Signals, Human Control, Reports, And Outcomes

**Files:**
- Create: `themeflow/signals/emitter.py`
- Create: `themeflow/human/control.py`
- Create: `themeflow/report/archive.py`
- Create: `themeflow/outcome/collector.py`
- Test: `tests/test_signals_reports.py`

- [ ] **Step 1: Write failing tests** for signal requirements, human decisions being append-only, report snapshots, and both sector/leader returns.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement modules.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 8: LLM Router And CLI

**Files:**
- Create: `themeflow/llm/router.py`
- Create: `themeflow/llm/providers/openai_compatible.py`
- Create: `themeflow/cli.py`
- Test: `tests/test_llm_cli.py`

- [ ] **Step 1: Write failing tests** for task routing, dry-run provider calls, and CLI commands `audit`, `market-verify`, `evaluate`, `backtest`.
- [ ] **Step 2: Run tests and verify failures.**
- [ ] **Step 3: Implement provider abstraction and CLI.**
- [ ] **Step 4: Run tests and verify pass.**

### Task 9: Full Verification

**Files:**
- Modify as needed only when tests reveal gaps.

- [ ] **Step 1: Run full test suite**

Run: `D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe -m unittest discover -s tests -v`
Expected: PASS.

- [ ] **Step 2: Run smoke commands**

Run: `D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe -m themeflow.cli audit --signals-root F:\share\trade_data\info\signals --output C:\share\trade\themeflow\reports\data_quality\audit.json`
Expected: audit JSON written.

Run: `D:\Hermes\python\cpython-3.11.15-windows-x86_64-none\python.exe -m themeflow.cli market-verify --market-root F:\share\trade_data\market --code 000001`
Expected: valid rows and sector mappings reported.
