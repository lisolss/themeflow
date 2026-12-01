# Event Memory And Theme Discovery Integration Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复盘中重大事件题材漏检，让固定 cold-start 缺失的题材也能通过 10 交易日事件记忆和全市场 quote 产生独立的 P2/P4 WATCH 提醒，同时不破坏正式生命周期和二波系统。

**Architecture:** `evaluate` 先恢复正式 state，再同步事件记忆并构建行情/事件证据；Market Attention 同时读取旧日证据和盘中强度；正式 `EvaluationPipeline` 只处理原有题材，`ThemeDiscoveryEngine` 处理包括 `event_theme_*` 在内的候选。全局新闻补抓通过一个时间游标补齐缺失区间，失败只进入健康状态。

**Tech Stack:** Python 3.11、标准库 JSON/JSONL、unittest、PowerShell 计划任务、原生 HTML/CSS/JavaScript GUI。

---

### Task 1: Event Memory And Point-In-Time Safety

**Files:**
- Create: `themeflow/discovery/events.py`
- Create: `tests/test_event_memory.py`
- Modify: `themeflow/evaluator/summary.py`

- [x] 写入未来消息过滤、event_id 去重、周末事件保留、live JSONL 和 replay first_seen 测试。
- [x] 运行：`.venv-runtime\Scripts\python.exe -m unittest tests.test_event_memory`
- [x] 实现 `EventMemoryStore.sync()`、`events_for_theme()`、`seed_theme_items()`。
- [x] 确认动态题材只使用市场映射中存在的 concept。

### Task 2: State Order And Market Evidence

**Files:**
- Modify: `themeflow/cli.py`
- Modify: `themeflow/evaluator/summary.py`
- Modify: `themeflow/evaluator/market_evidence.py`
- Create: `tests/test_state_evidence_order.py`
- Modify: `tests/test_market_evidence.py`

- [x] 写入“旧 state 在证据之前恢复、新 quote 股票池不能被旧池覆盖”的红测。
- [x] 写入“精确题材名称股票池优先于污染 story labels”的红测。
- [x] 实现 CLI 顺序修复和精确名称池优先。
- [x] 运行：`.venv-runtime\Scripts\python.exe -m unittest tests.test_state_evidence_order tests.test_state_persistence tests.test_market_evidence`

### Task 3: Intraday Attention And Discovery Classification

**Files:**
- Modify: `themeflow/attention/router.py`
- Create: `themeflow/discovery/engine.py`
- Create: `tests/test_theme_discovery.py`
- Modify: `tests/test_evaluate_attention.py`

- [x] 写入强盘中题材超过旧日高成交额题材的红测。
- [x] 写入事件资金共振 P2/P4、纯资金连续两交易日、弱日重置测试。
- [x] 实现 `intraday_attention_strength` 和规模感知 capital score。
- [x] 实现 `new_theme/second_wave/first_wave_continuation` 与 `event_capital_resonance/capital_only/event_only`。

### Task 4: Formal Signal Isolation And Output Surfaces

**Files:**
- Modify: `themeflow/cli.py`
- Modify: `themeflow/report/render.py`
- Modify: `themeflow/gui/service.py`
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/index.html`
- Modify: `tests/test_report_rendering.py`
- Modify: `tests/test_gui_service.py`

- [x] 写入 `event_theme_*` 不得产生正式 BUY 的测试。
- [x] 把 discovery P2/P4 作为 `candidate_type=theme_discovery` 合入候选池。
- [x] Markdown、Telegram dry-run、GUI 和 dashboard 显示 wave/driver/事件池/新闻补抓状态。
- [x] 运行 `node --check`（从可访问临时路径执行）。

### Task 5: Health, Configuration And Scheduling

**Files:**
- Modify: `themeflow/system/doctor.py`
- Modify: `configs/themeflow.json`
- Modify: `configs/scheduler.json`
- Modify: `tests/test_doctor_scripts.py`

- [x] doctor 显示事件池初始化状态、保留天数、快速抓取脚本/Python/游标状态。
- [x] 主配置新增 `event_memory`、`live_news`、`theme_discovery`。
- [x] 保留原 intraday 计划任务，不新增并存任务。
- [ ] Telethon 可用 Python 确认后，把 `fast_fetch_enabled` 从 `false` 显式切换为 `true`，并运行一次真实补抓探针。

### Task 6: Real Replay And Regression

**Files:**
- Create: `reports/validation/commercial_space_20260710_1305/`
- Create: `reports/validation/commercial_space_20260710_1330/`
- Modify: `docs/development_log.md`
- Modify: `docs/architecture.md`
- Modify: `docs/algorithms.md`
- Modify: `docs/implementation_path.md`
- Modify: `docs/legacy_issues.md`
- Modify: `README.md`

- [x] 用 2026-07-10 13:05 真实 quote 和当时可见新闻回放，确认商业航天进入 `new_theme + event_capital_resonance + P4` 且未 blocked。
- [x] 用 13:30 真实 quote 复验事件资金共振仍存在。
- [x] 以分模块方式完成回归：非二波 307 tests OK，二波关键 6 tests OK；单次 discover 的超长优化用例改为目标套件。
- [x] 运行 `py_compile` 覆盖所有本轮修改 Python 文件。
- [x] 最终代码审查：检查 point-in-time、正式信号隔离、配置默认值、性能和文档一致性。