# ThemeFlow GUI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Redesign the local GUI into a multi-page trading workbench with clear feature purposes, confirmed task execution, configuration and development log subpages, and a theme evolution timeline.

**Architecture:** Keep the current zero-dependency local B/S architecture: Python standard-library HTTP server, static HTML/CSS/JS, and existing ThemeFlow CLI/modules. Add service-layer APIs for system status and theme timeline so the frontend stays thin and the data contract is testable.

**Tech Stack:** Python `unittest`, `http.server`, static HTML/CSS/JavaScript, existing ThemeFlow JSON/JSONL reports.

---

### Task 1: Service-Layer Timeline And Status

**Files:**
- Modify: `C:\share\trade\themeflow\tests\test_gui_service.py`
- Modify: `C:\share\trade\themeflow\themeflow\gui\service.py`
- Modify: `C:\share\trade\themeflow\themeflow\gui\server.py`

- [x] Add failing tests for `theme_detail(theme_id)` timeline events from signals, state transitions, pool changes, and human decisions.
- [x] Add failing tests for `system_status()` showing config paths, latest reports, benchmark, quote status, and task descriptions.
- [x] Implement minimal service code and API endpoints.

### Task 2: Multi-Page Frontend

**Files:**
- Modify: `C:\share\trade\themeflow\themeflow\gui\static\index.html`
- Modify: `C:\share\trade\themeflow\themeflow\gui\static\app.js`
- Modify: `C:\share\trade\themeflow\themeflow\gui\static\style.css`

- [x] Replace single-page stacked layout with sidebar navigation.
- [x] Move config and development log into subpages.
- [x] Add run center with task purpose, output, risk, and confirmation modal.
- [x] Add theme detail page with overview, timeline, evidence-oriented rows, and manual-decision placeholders.

### Task 3: Documentation And Validation

**Files:**
- Modify: `C:\share\trade\themeflow\README.md`
- Modify: `C:\share\trade\themeflow\docs\development_log.md`
- Modify: `C:\share\trade\themeflow\tests\test_readme_coverage.py`

- [x] Document redesigned GUI pages and confirmation behavior.
- [x] Record the local development iteration.
- [x] Run targeted tests, full tests, API smoke, and browser DOM verification.
