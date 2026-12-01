# ThemeFlow GUI Refresh Data Consistency Implementation Plan

**Status:** Completed and validated. Second-wave request-time screening was later superseded by the materialized snapshot design dated 2026-07-14.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development for every behavior change. Execute inline because this workspace exposes no subagent execution tool. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 修复 ThemeFlow GUI 的刷新、筛选、数据版本、文件写入和旧数据提示问题，同时保持现有信号生成、排序、二波策略、人工复核和报告逻辑不变。

**Architecture:** 新增轻量 `GuiSignalService` 负责服务端全量筛选分页；前端提取无 DOM 状态函数，用 generation/request-id/AbortController 保证最后请求生效，并在整轮刷新通过 revision 校验后一次性提交。当前正式信号 JSONL 改为原子写入，GUI 当前源使用稳定严格读取；现有 dashboard、radar、review、backtest 业务计算保持原样。

**Tech Stack:** Python 3.11、stdlib `unittest`、stdlib `ThreadingHTTPServer`、原生 JavaScript、Node `node:test`。

---

## Compatibility Guardrails

- 不修改 `themeflow/evaluator`、`themeflow/lifecycle`、`themeflow/signals`、`themeflow/second_wave` 的策略算法。
- 不改变 P0/P1/P2/P4 定义、排序字段或信号写出顺序。
- Dashboard 首页继续只展示精简预览，但计数改为全量准确值。
- 人工复核队列业务范围不变，只增加当前信号源 revision 元数据。
- 每个任务先运行原测试确认基线，再写一个会因缺失行为而失败的测试。
- 当前父 Git 仓库没有任何基线 commit；本计划不创建误导性的初始 commit，只保留逐任务测试检查点和最终 diff 清单。

### Task 1: Atomic JSONL Write and Stable Strict Read

**Files:**
- Modify: `themeflow/core/archive.py`
- Modify: `themeflow/cli.py`
- Modify: `themeflow/gui/service.py`
- Modify: `tests/test_core.py`
- Modify: `tests/test_gui_service.py`

- [x] **Step 1: Add failing atomic-write tests**

在 `tests/test_core.py` 增加：

```python
from unittest.mock import patch

from themeflow.core.archive import atomic_write_jsonl, read_jsonl


def test_atomic_write_jsonl_replaces_complete_file(self):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "signals.jsonl"
        path.write_text('{"old":true}\n', encoding="utf-8")
        atomic_write_jsonl(path, [{"signal_id": "s1"}, {"signal_id": "s2"}])
        self.assertEqual([{"signal_id": "s1"}, {"signal_id": "s2"}], read_jsonl(path))
        self.assertFalse(path.with_name(path.name + ".tmp").exists())


def test_atomic_write_jsonl_keeps_original_when_replace_fails(self):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "signals.jsonl"
        path.write_text('{"old":true}\n', encoding="utf-8")
        with patch("themeflow.core.archive.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                atomic_write_jsonl(path, [{"signal_id": "new"}])
        self.assertEqual([{"old": True}], read_jsonl(path))
```

在 `tests/test_gui_service.py` 增加稳定读取测试：

```python
def test_gui_strict_jsonl_rejects_partial_rows(self):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "signals.jsonl"
        path.write_text('{"signal_id":"s1"}\n{"signal_id":', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "signals_jsonl_unreadable"):
            _read_jsonl_stable(path)
```

- [x] **Step 2: Run tests and verify RED**

Run:

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_core tests.test_gui_service.GuiServiceTests.test_gui_strict_jsonl_rejects_partial_rows -v
```

Expected: import or attribute failure because `atomic_write_jsonl` and `_read_jsonl_stable` do not exist.

- [x] **Step 3: Implement minimal atomic writer**

在 `themeflow/core/archive.py` 增加：

```python
def atomic_write_jsonl(path: Path | str, rows: Iterable[Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        finally:
            raise
    return target
```

把 `themeflow/cli.py::_write_signals_jsonl` 改为调用该函数，不改变 rows 内容和顺序。

- [x] **Step 4: Implement stable strict GUI reader**

在 `themeflow/gui/service.py` 增加 `_read_jsonl_stable(path, retries=1)`：完整严格解析、读取前后比较 `(size, mtime_ns)`，变化时重试，坏行抛出 `ValueError("signals_jsonl_unreadable: ...")`，连续变化抛出 `ValueError("source_changed_during_read: ...")`。保留现有宽松 `_read_jsonl` 给历史账本使用。

- [x] **Step 5: Run focused tests and existing core tests**

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_core tests.test_gui_service.GuiServiceTests.test_gui_strict_jsonl_rejects_partial_rows -v
```

Expected: PASS.

### Task 2: Full Signal Query Service and Pagination

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `themeflow/gui/server.py`
- Modify: `tests/test_gui_service.py`

- [x] **Step 1: Add failing service tests**

新增测试构造 80 条正式信号，前 50 条 P4，后 30 条 P1：

```python
def test_signal_service_filters_before_pagination_without_fifty_row_truncation(self):
    with tempfile.TemporaryDirectory() as tmp:
        root, config_path, reports = self._gui_fixture(tmp)
        day = reports / "daily" / "2026-07-13"
        day.mkdir(parents=True)
        (day / "snapshot_pre_market.json").write_text(
            json.dumps({"benchmark_status": {"code": "000905", "ok": True}}), encoding="utf-8"
        )
        rows = [
            {"signal_id": f"p4-{index}", "theme_id": f"t4-{index}", "priority": "P4", "triggered_at": f"2026-07-13T09:{index % 60:02d}:00+08:00"}
            for index in range(50)
        ] + [
            {"signal_id": f"p1-{index}", "theme_id": f"t1-{index}", "priority": "P1", "triggered_at": f"2026-07-13T10:{index:02d}:00+08:00"}
            for index in range(30)
        ]
        atomic_write_jsonl(day / "signals.jsonl", rows)
        result = GuiSignalService(root, config_path).query(source="official", priority="P1", page=1, page_size=20)
        self.assertEqual(80, result["total_count"])
        self.assertEqual(30, result["filtered_count"])
        self.assertEqual(20, len(result["rows"]))
        self.assertTrue(all(row["priority"] == "P1" for row in result["rows"]))
```

同时增加：第二页 10 条、非法 source/priority/page 返回 ValueError、source revision 等于 dashboard active source、HTTP `/api/signals` 返回 200/400。

- [x] **Step 2: Run tests and verify RED**

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_gui_service.GuiServiceTests.test_signal_service_filters_before_pagination_without_fifty_row_truncation -v
```

Expected: FAIL because `GuiSignalService` does not exist.

- [x] **Step 3: Implement `GuiSignalService`**

实现：

```python
class GuiSignalService:
    ALLOWED_SOURCES = {"official", "discovery", "second_wave"}
    ALLOWED_PRIORITIES = {"ALL", "P0", "P1", "P2", "P4"}
    MAX_PAGE_SIZE = 200

    def query(self, source: str = "official", priority: str = "ALL", page: int = 1, page_size: int = 50) -> dict[str, Any]:
        # validate -> load all lightweight rows -> dedupe -> priority filter -> page -> summarize page only
```

official 使用 `_read_jsonl_stable`；discovery 使用当前 `view_snapshot.signal_candidates`；second_wave 调用 active screening，并移除 `_screening_preview_for_params` 中分页前的 `[:80]` 截断。响应包含 query、counts、source_revision 和 generated_at。

Dashboard 的正式信号数据继续保留预览，但 `_current_formal_signal_source` 对当前源使用稳定全量读取，使 `signals_count` 为全量去重值。

- [x] **Step 4: Add `/api/signals` route**

在 `server.py` 解析 query，调用 `GuiSignalService.query()`；ValueError 由现有 400 处理路径返回。

- [x] **Step 5: Run focused and full GUI service tests**

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_gui_service -v
```

Expected: existing 60 tests plus new tests PASS.

### Task 3: Revision Metadata for Review, Status, and Theme Detail

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `tests/test_gui_service.py`

- [x] **Step 1: Add failing metadata tests**

增加断言：

```python
self.assertEqual(dashboard["active_signal_source"]["revision"], review["current_signal_source"]["revision"])
self.assertEqual(dashboard["active_signal_source"]["revision"], status["active_signal_source"]["revision"])
self.assertEqual(dashboard["market_state_source"]["revision"], status["market_state_source"]["revision"])
self.assertEqual(dashboard["active_signal_source"]["revision"], detail["active_signal_source"]["revision"])
```

- [x] **Step 2: Run tests and verify RED**

Expected: missing keys.

- [x] **Step 3: Add metadata without changing business rows**

- `GuiHumanReviewService.review_queue()` 增加 `current_signal_source`，不改变 signals/workload/actions/decisions。
- `GuiSystemStatusService.status()` 透传其内部 dashboard 的两个 source。
- `GuiThemeDetailService.theme_detail()` 增加当前正式 source identity，不改变 timeline/evidence/pools/latest_signal。

- [x] **Step 4: Run GUI service tests**

Expected: PASS and existing review/theme assertions unchanged.

### Task 4: Server Cache Headers and Capability Handshake

**Files:**
- Modify: `themeflow/gui/server.py`
- Modify: `tests/test_gui_service.py`

- [x] **Step 1: Add failing response-header/version tests**

断言：

```python
self.assertEqual("no-store, max-age=0", api_response.getheader("Cache-Control"))
self.assertEqual("2026-07-13", api_response.getheader("X-ThemeFlow-API-Version"))
self.assertEqual("no-cache", js_response.getheader("Cache-Control"))
self.assertIn("signal_query_v1", version["capabilities"])
self.assertEqual("2026-07-13", version["frontend_version"])
```

- [x] **Step 2: Run and verify RED**

Expected: headers/capabilities missing.

- [x] **Step 3: Centralize response headers**

给 `_json`、`_text` 和 `_static` 增加明确缓存头和版本头。`/api/version` 返回新 api/frontend versions 和三个 capabilities，不改变 tasks 字段。

- [x] **Step 4: Run endpoint tests**

Expected: PASS.

### Task 5: Pure Frontend State Helpers with Node Tests

**Files:**
- Create: `themeflow/gui/static/gui_state.js`
- Create: `tests/test_gui_state.js`
- Modify: `themeflow/gui/static/index.html`

- [x] **Step 1: Add failing Node tests**

创建 `tests/test_gui_state.js`：

```javascript
const test = require("node:test");
const assert = require("node:assert/strict");
const state = require("../themeflow/gui/static/gui_state.js");

test("second-wave URL includes the currently displayed quality gate", () => {
  assert.equal(
    state.secondWaveBacktestUrl({ min_recall: 0.31, min_sample_count: 88, min_trade_count: 12 }),
    "/api/second-wave-backtest?profile_min_recall=0.31&profile_min_sample_count=88&profile_min_trade_count=12"
  );
});

test("only the latest request id may commit", () => {
  assert.equal(state.isLatestRequest(4, 5), false);
  assert.equal(state.isLatestRequest(5, 5), true);
});

test("changing signal source or priority resets page", () => {
  assert.deepEqual(
    state.nextSignalQuery({ source: "official", priority: "P4", page: 3, pageSize: 50 }, { source: "discovery" }),
    { source: "discovery", priority: "P4", page: 1, pageSize: 50 }
  );
});

test("revision mismatch identifies stale panels", () => {
  assert.deepEqual(
    state.revisionMismatches(
      { active: "a", market: "m" },
      { signals: "a", radar: "old", review: "a", statusActive: "a", statusMarket: "m", themeDetail: "old" }
    ),
    ["radar", "themeDetail"]
  );
});
```

- [x] **Step 2: Run and verify RED**

```powershell
node --test tests/test_gui_state.js
```

Expected: module missing.

- [x] **Step 3: Implement UMD-compatible pure helpers**

`gui_state.js` 同时设置 `module.exports` 和 `globalThis.ThemeFlowGuiState`，实现 quality gate normalization/URL、request id 判断、signal query 变更和 revision mismatch。

- [x] **Step 4: Load helper before app.js**

在 `index.html` 中先加载 `/gui_state.js`，再加载 `/app.js`。

- [x] **Step 5: Run Node tests and syntax checks**

```powershell
node --test tests/test_gui_state.js
node --check themeflow/gui/static/gui_state.js
node --check themeflow/gui/static/app.js
```

Expected: PASS.

### Task 6: Signal Center Uses Server-Side Query and Pagination

**Files:**
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/index.html`
- Modify: `tests/test_gui_service.py`
- Modify: `tests/test_gui_state.js`

- [x] **Step 1: Add failing static wiring tests**

断言 HTML 存在 `signalsPageMeta/signalsPrevBtn/signalsNextBtn`，app 使用 `/api/signals`，不再用 `signalSourceRows()` 对正式列表客户端筛选。

- [x] **Step 2: Run and verify RED**

Expected: missing elements/API usage.

- [x] **Step 3: Add signal query state and latest-wins request**

- 初始化 `signalQuery`、`signalPage`、`signalRequestId`。
- `refreshSignals()` 构造 query，递增 requestId，只有 latest response 提交。
- source/priority 切换通过 `nextSignalQuery()` 重置 page。
- Prev/Next 按 filtered_count/page_size 控制。
- `renderSignals()` 只渲染 `app.signalPage.rows`，显示全量/筛选/范围/source revision。
- 保留 `dashboard.signals` 给工作台“今日信号”预览，不改变首页业务。

- [x] **Step 4: Correct source metadata**

正式信号显示 `signalPage.source_revision`；discovery/second_wave 显示各自 source revision，不再固定使用 `latest_daily`。

- [x] **Step 5: Run frontend and GUI tests**

Expected: PASS.

### Task 7: Latest-Wins Second-Wave Gate and Global Refresh Consistency

**Files:**
- Modify: `themeflow/gui/static/app.js`
- Modify: `tests/test_gui_service.py`
- Modify: `tests/test_gui_state.js`

- [x] **Step 1: Add failing wiring tests**

验证 app：

- 全局刷新使用 helper 构造二波 URL。
- 存在 `secondWaveAbortController` 和 request id。
- `change` 先 `clearTimeout`。
- abort error 不 toast。
- 成功响应的 quality gate 与当前 gate 相同后清 dirty。

- [x] **Step 2: Run and verify RED**

Expected: missing behavior.

- [x] **Step 3: Implement controlled second-wave refresh**

新增 `readSecondWaveQualityGate()`，统一用于手动刷新、debounce、顶部刷新和应用 payload。新请求 abort 旧请求；响应只在 request id 和 gate 都匹配时提交。

- [x] **Step 4: Implement global refresh generation and staged commit**

- `loadAllGeneration` 每轮递增。
- `loadAllAttempt(generation, retry)` 先拿 dashboard，再并行拿局部 payload。
- 并行包含当前 `/api/signals`、当前 theme detail 和带当前 gate 的 second-wave URL。
- 用纯函数识别 mismatch；首次 mismatch 重跑整轮，第二次把不一致面板标 stale。
- 只有当前 generation 可以一次性写入 `app`。
- `safeApiResult()` 返回 `{ok, data, error}`，不在请求完成时直接改 app。

- [x] **Step 5: Refresh current theme detail**

如果 `selectedThemeId` 存在，纳入 staged refresh；revision 不一致时保持旧详情并 stale。

- [x] **Step 6: Run Node/static/GUI tests**

Expected: PASS.

### Task 8: Panel Stale Status and Version Mismatch UI

**Files:**
- Modify: `themeflow/gui/static/app.js`
- Modify: `themeflow/gui/static/index.html`
- Modify: `themeflow/gui/static/style.css`
- Modify: `tests/test_gui_service.py`

- [x] **Step 1: Add failing markup/wiring tests**

验证 runtime banner、signal stale、theme stale、second-wave current result gate 和 version mismatch 文本存在。

- [x] **Step 2: Run and verify RED**

- [x] **Step 3: Add panel status rendering**

- `panelStatus` 保存 stale/error/lastSuccessAt。
- runtime meta 列出 stale panel 名称。
- signals/theme/secondWave/status/review 标题区显示 stale badge。
- 二波汇总同时显示输入门槛和结果门槛。

- [x] **Step 4: Add startup capability check**

初始化先请求 `/api/version`；缺少 capabilities 时禁用刷新和筛选按钮并显示“前后端版本不一致，请重启 GUI”。版本正常后再首次 `loadAll()`。

- [x] **Step 5: Run UI static tests and syntax checks**

Expected: PASS.

### Task 9: Documentation and Regression Closure

**Files:**
- Modify: `README.md`
- Modify: `docs/development_log.md`
- Modify: `tests/test_gui_service.py` only if regression coverage reveals a missing case

- [x] **Step 1: Run focused suites**

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_core tests.test_gui_service -v
node --test tests/test_gui_state.js
node --check themeflow/gui/static/gui_state.js
node --check themeflow/gui/static/app.js
```

- [x] **Step 2: Run broader regression**

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

若完整套件耗时过长，至少运行 GUI、core、CLI、report、second-wave 决策相关套件，并记录未运行原因；不得声称未运行测试通过。

- [x] **Step 3: Validate live API without mutating strategy state**

- 查询 `/api/version` capabilities 和缓存头。
- 查询 `/api/signals?source=official&priority=P4&page=1&page_size=50`。
- 对比当前 active `signals.jsonl` 严格读取后的去重/优先级数量。
- 查询 dashboard/radar/review/status/theme revisions。
- 不运行参数应用、人工复核或策略任务。

- [x] **Step 4: Update documentation**

README 说明信号中心是服务端全量筛选分页、刷新 revision 语义、stale 标识和重启提示。development log 记录根因、变更、真实计数和测试结果。

- [x] **Step 5: Final compatibility review**

检查最终 diff，确认没有修改策略算法、配置默认值、active profile、人工决策账本或现有报告数据。列出所有修改文件和测试结果。

## Post-Implementation Evolution

- official and discovery continue to use GuiSignalService full-source filtering and pagination.
- second_wave now reads data/runtime/second_wave/latest.json; GET requests do not run _current_screening_source, normalization, or market-file scans.
- The capability set now also requires second_wave_materialized_v1.
- The five-second task poll is mutually exclusive with global refresh and rejects responses from an older refresh generation.

