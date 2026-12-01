# Human Review LLM Pre-Review Enhancement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enhance the existing human review module with LLM pre-review: objective market facts, optional external news research, bull/bear arguments, and a non-triggering synthesis that the user confirms manually.

**Architecture:** Keep this inside the current Human Review and LLM review boundaries. The feature appends pre-review records to the existing LLM review ledger with `review_kind=human_pre_review` and `can_trigger_state=false`, enriches review queue items for GUI display, and adds a scheduled/GUI task that runs after daily signals are generated. No formal signals, lifecycle states, second-wave parameters, or applied parameters are modified.

**Tech Stack:** Python 3.11 standard library, existing `LLMRouter`, JSON/JSONL reports, current GUI service/static frontend, Windows scheduler scripts.

---

### Task 1: Tests For Human Review Pre-Review Boundaries

**Files:**
- Modify: `tests/test_gui_service.py`
- Modify: `tests/test_llm_cli.py`
- Modify: `tests/test_scheduler.py`

- [ ] Add tests proving auto pre-review writes non-triggering LLM review records tied to human review queue items.
- [ ] Add tests proving external news can be disabled and produces a skipped section instead of a network call.
- [ ] Add tests proving GUI review queue returns `llm_pre_review` per item.
- [ ] Add tests proving task registry and scheduler expose an LLM pre-review task without changing signal/parameter tasks.

### Task 2: Backend Pre-Review Service

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `themeflow/cli.py`

- [ ] Extend `GuiLLMReviewService` with `auto_pre_review`.
- [ ] Build deterministic fact packs from existing review queue/theme detail data.
- [ ] Route `human_pre_review_news`, `human_pre_review_bull`, `human_pre_review_bear`, and `human_pre_review_synthesis`.
- [ ] Append records to `reports/daily/llm_reviews.jsonl` with `review_kind=human_pre_review`, objective facts, external news result, bull case, bear case, synthesis, and `can_trigger_state=false`.
- [ ] Add CLI `llm-pre-review` with options for limit/source/external-news on/off/output.

### Task 3: Configuration And Model Routing

**Files:**
- Modify: `configs/llm_routes.json`
- Modify: `themeflow/llm/config_loader.py`

- [ ] Add routes for Codex/GLM/DeepSeek configurable providers.
- [ ] Add feature flags: `human_pre_review_enabled`, `external_news_agent_enabled`.
- [ ] Ensure missing provider secrets cause dry-run/fail-closed behavior, not fake confirmation.

### Task 4: GUI Human Review Enhancement

**Files:**
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/styles.css`
- Modify: `themeflow/gui/service.py`

- [ ] Add pre-review summary cards inside the existing Human Review page.
- [ ] Show objective facts, external news status, bull/bear arguments, synthesis conclusion, confidence, data gaps, and generated time.
- [ ] Add a review page action to run LLM pre-review through the existing task manager.
- [ ] Add the same pre-review records to theme detail LLM/history section.

### Task 5: Scheduled Daily Run

**Files:**
- Modify: `configs/scheduler.json`
- Modify: `scripts/install_scheduler.ps1`
- Modify: `themeflow/scheduler/windows_tasks.py`
- Create: `scripts/llm_pre_review.ps1`

- [ ] Add scheduled task `llm_pre_review` under the existing ThemeFlow scheduler namespace.
- [ ] Default times: after pre-market and after close, configurable in `scheduler.json`.
- [ ] Task runs CLI `llm-pre-review` and writes `reports/gui/llm_pre_review_latest.json`.
- [ ] GUI system status should show configured/installed status through existing scheduler status flow.

### Task 6: Verification

**Files:**
- Modify: `docs/development_log.md`
- Modify: `docs/architecture.md`
- Modify: `docs/algorithms.md`

- [ ] Run targeted Python tests for GUI service, LLM CLI, scheduler.
- [ ] Run frontend syntax check.
- [ ] Update docs to state this is a Human Review enhancement, not a new decision module.
- [ ] Verify no code path changes formal signals, lifecycle state, or parameter application.
