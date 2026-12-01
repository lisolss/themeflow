# Industry Opportunity GUI v1 Implementation Plan

> **For agentic workers:** Implement this plan task-by-task with TDD and verify the existing ThemeFlow GUI remains unchanged.

**Goal:** Build an independent local GUI on `127.0.0.1:8766` for viewing and managing persistent industry watches without changing the existing `8765` GUI or trading pipeline.

**Architecture:** Add a separate `themeflow/opportunity_gui` package with its own HTTP server, service layer, and static assets. The service reads the existing WatchRegistry, published playbooks, observations, verification queue, Telegram state, and backfill state; write operations call existing registry, draft generator, Gate, and immutable PlaybookVersionStore APIs. The existing `themeflow.gui` package and port `8765` are not modified.

**Tech Stack:** Python stdlib `ThreadingHTTPServer`, existing ThemeFlow opportunity modules, JSON/JSONL persistence, vanilla HTML/CSS/JavaScript, pytest.

---

### Task 1: Read-only sidecar service and API

**Files:**
- Create: `themeflow/opportunity_gui/__init__.py`
- Create: `themeflow/opportunity_gui/service.py`
- Create: `themeflow/opportunity_gui/server.py`
- Test: `tests/test_opportunity_gui.py`

- [x] **Step 1: Write failing tests** for listing active/archived watches, returning detail data without changing files, and serving API version on port 8766.
- [x] **Step 2: Run the focused tests and verify failure because the sidecar package does not exist.**
- [x] **Step 3: Implement a service that reads only the existing opportunity files and a server with GET endpoints `/api/version`, `/api/industries`, `/api/industries/{id}`, and `/api/health`.
- [x] **Step 4: Run focused tests and verify they pass.**

### Task 2: Industry watch write operations

**Files:**
- Modify: `themeflow/opportunity_gui/service.py`
- Modify: `themeflow/opportunity_gui/server.py`
- Test: `tests/test_opportunity_gui.py`

- [x] **Step 1: Add failing tests** for add-by-name, archive, resume, and rejection of rename or manual playbook payloads.
- [x] **Step 2: Run the tests and verify failure.**
- [x] **Step 3: Implement POST endpoints `/api/industries`, `/api/industries/{id}/archive`, and `/api/industries/{id}/resume`; use only the industry name for creation and archive rather than delete.
- [x] **Step 4: Run focused tests and verify they pass.**

### Task 3: Draft generation, validation, and explicit publish

**Files:**
- Modify: `themeflow/opportunity_gui/service.py`
- Modify: `themeflow/opportunity_gui/server.py`
- Test: `tests/test_opportunity_gui.py`

- [x] **Step 1: Add failing tests** for generation, validation, explicit confirmation requirement, immutable publish, and model route selection.
- [x] **Step 2: Run the tests and verify failure.**
- [x] **Step 3: Implement POST endpoints `/api/industries/{id}/draft`, `/api/industries/{id}/validate`, and `/api/industries/{id}/publish`; publish must require `{confirmed: true, operator}` and must run the existing Gate before PlaybookVersionStore.
- [x] **Step 4: Run focused tests and verify they pass.**

### Task 4: Frontend and launch entry point

**Files:**
- Create: `themeflow/opportunity_gui/static/index.html`
- Create: `themeflow/opportunity_gui/static/app.js`
- Create: `themeflow/opportunity_gui/static/style.css`
- Create: `themeflow/opportunity_gui_cli.py`
- Create: `scripts/opportunity_gui.ps1`
- Test: `tests/test_opportunity_gui.py`

- [x] **Step 1: Add failing tests** for static file serving, path traversal rejection, and CLI default port 8766.
- [x] **Step 2: Run the tests and verify failure.**
- [x] **Step 3: Implement a compact UI with dashboard, industry table, archived toggle, add form, detail drawer, draft/validate/publish buttons, archive/resume actions, and read-only health panels.
- [x] **Step 4: Implement `python -m themeflow.opportunity_gui_cli --port 8766` and PowerShell launcher.
- [x] **Step 5: Run focused tests and verify they pass.**

### Task 5: Regression and non-interference verification

**Files:**
- Test: `tests/test_opportunity_gui.py`

- [x] **Step 1: Run GUI-focused tests, existing GUI tests, opportunity tests, and Telegram tests.
- [x] **Step 2: Run Python compile checks and static path traversal checks.
- [x] **Step 3: Start the sidecar on an ephemeral port and query `/api/version`, `/api/industries`, and `/api/health`; stop it.
- [x] **Step 4: Confirm the existing `ThemeFlow-TelegramFetch` task and `8765` GUI source are unchanged.

## Implementation Verification (2026-09-04)

- Completed as an isolated sidecar: `themeflow.opportunity_gui` on `127.0.0.1:8766`; no files under `themeflow/gui` or the existing `8765` server were modified.
- Registry reads are refreshed from disk for every service request, so external Telegram/runtime updates become visible without restarting the sidecar.
- GUI shows Gate pass/fail status together with individual errors and warnings; it does not offer manual Playbook edits, industry renaming, OpportunityStage/ThemeState changes, or BUY actions.
- Regression commands passed: sidecar GUI tests (10), opportunity/industry/registry/playbook/Telegram/scheduler tests (79), existing GUI service tests (70), and Node UI-state tests (7). Python compilation, Node syntax, PowerShell syntax, static traversal checks, and ephemeral-port HTTP checks also passed.
- Whole-repository regression excluding the two existing large-scale second-wave optimizer tests completed with `474 passed, 1 deselected` in 25.87 seconds. The excluded tests are `tests/test_second_wave_backtest.py` (including a 20,000-combination optimizer) and `test_shadow_optimizer_does_not_change_formal_second_wave_optimizer`; neither is part of this GUI change and neither was modified.
- Git's repository root is `C:\share\trade`, while this project directory contains pre-existing untracked legacy GUI files. This implementation did not write `themeflow/gui` or `scripts/gui.ps1`; the sidecar is isolated under `themeflow/opportunity_gui`, `themeflow/opportunity_gui_cli.py`, and `scripts/opportunity_gui.ps1`.

