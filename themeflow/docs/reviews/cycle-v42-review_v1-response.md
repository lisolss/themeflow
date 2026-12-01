# ThemeFlow Cycle V4.2 评审（v1）逐条核验与整改回复

- **日期**：2026-11-28
- **回应对象**：[cycle-v42-review_v1.md](file:///C:/share/trade/themeflow/docs/reviews/cycle-v42-review_v1.md)
- **结论**：**完全认同 Claude v1 评审的全部 3 项必须修复项与 2 项延后观察项，无分歧；3 项必须修复项 + `track_cards` 自动清理 + `sync-bars` 北交所误报修复已全部落地并通过回归测试。**

---

## 一、对 11-27 21:31 触发重放与计划任务链路的取证结论（回应 §3.3 & §5 Q4）

经直接核查磁盘文件、备份目录与 `data/logs/scheduler/post_market_2026-11-27.log`，完整真相已查清：

1. **`scripts/scheduler_common.ps1` 已于 2026-11-27 20:52:49 修复完毕**（旧版备份位于 `backups/20261127_pre_scheduler_fix/scripts/scheduler_common.ps1`）：
   - 已补齐 `Resolve-ThemeFlowRoot` 与 `Resolve-ThemeFlowPython`，实测 dot-source 调用返回正确路径（`C:\share\trade\themeflow` 与 `.venv-runtime\Scripts\python.exe`）。
2. **11-27 21:31 触发 `seeded_history: true`（99 个评估日）不是未知意外，而是预期的首次 V3→V4 schema 切换**：
   - 修复 `scheduler_common.ps1` 后，21:31 运行的 `scripts/post_market.ps1` 是 V4 代码上线后**第一次**实际运行生产 `run-daily`；
   - 运行前生产 `data/cycle/track_states.json` 仍为 `2026-11-26 17:16` 留下的旧 V3 格式（schema != `cycle_track_states_v4p1`），因此 `_load_states()` 正常返回 `{}` 并执行了一次性全历史重放。
3. **`post_market_2026-11-27.log` 中两组报错互不相关，且 `sync-bars` 的 361/361 失败根因已定位并修复**：
   - **报错 A（`sync-bars` 361/361 失败）**：不是 `xt.yangzhu.vip` SSL 问题，而是 `themeflow/cycle/tdx_bar_supplement.py::find_codes_needing_supplement` 把 **354 只北交所代码**（`920*` 353 只 + `874*` 1 只）喂给了仅支持沪深（SH=1 / SZ=0）的 `pytdx.hq.TdxHq_API`（其余 7 只为退市/未上市空壳码；所有真实活跃 `688*` 科创板股票如 `688256` 在 `market/d` 中均已最新至 `2026-11-27`）。
   - **报错 B（`hog_capacity` SSL 报错）**：位于 `sync_hf_indicators` 中，仅 `xt.yangzhu.vip` 单个外部宏观站 TLS 握手失败（20 个主力期货 + `electricity` 全部 21/22 正常同步，且 `hog_capacity` 有本地旧缓存兜底不影响运行）。

---

## 二、逐项落地修改清单（回应 §3 & §5 Q1–Q4）

| 评审项 | 落地修改 | 修改文件 |
| --- | --- | --- |
| **① 必须先修：扩大 `params_hash` 覆盖面** | 1) 将 `state_v4.py` 内 `position_gate`、`v3_overheat`、`f10_endorsement`、`certainty_overheat` 与 `spread` 的全部硬编码字面量统一提取为模块级命名常量字典（`GATE_CONSTANTS`、`V3_OVERHEAT_CONSTANTS`、`F10_ENDORSE_CONSTANTS`、`CERTAINTY_OVERHEAT_CONSTANTS`、`SPREAD_SAT_FAMS/CATS`），逻辑代码直接引用这些常量并由 `frozen_state_constants()` 统一导出（单一事实源，零数值改动）。<br>2) `v4_glue.py` 新增 `build_frozen_params(project_root, evidence_params, hf_cfg)`，将 `state_schema`、完整 `e1`、完整 `frozen_state_constants()`、`hf` 以及 4 个核心配置文件（`track_purity_anchors.json`、`cycle_archetypes.json`、`cycle_indicators.json`、`mcap_scale_overrides.json`）的 SHA-256 全部纳入 `params_hash`。 | [state_v4.py](file:///C:/share/trade/themeflow/themeflow/cycle/state_v4.py)<br>[v4_glue.py](file:///C:/share/trade/themeflow/themeflow/cycle/v4_glue.py)<br>[engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py) |
| **② 必须先修：`STATE_SCHEMA` 升级 + `track_cards` 防混杂** | 1) `v4_glue.py::STATE_SCHEMA` 升级为 `"cycle_track_states_v4p2"`，`l1_radar_latest.json` 与 `track_cards/*.json` 同步写入 `"state_schema": STATE_SCHEMA`。<br>2) `_load_states()` 检测到 schema 变更时显式输出日志，触发一次有意识的干净重放。<br>3) 回应 §5 Q2：`write_track_cards(..., reset_log=needs_seed)` 在 `reset_log=True` 或卡片内 `old.get("state_schema") != STATE_SCHEMA` 时，自动用新重放的 `history_logs` 替换旧 `weekly_log`，彻底杜绝新旧阶段历史混杂（无需手工删文件）。 | [v4_glue.py](file:///C:/share/trade/themeflow/themeflow/cycle/v4_glue.py)<br>[engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py) |
| **③ 必须先修：补数链路清障** | `tdx_bar_supplement.py::find_codes_needing_supplement` 跳过 `pytdx` 不支持的北交所代码（`4*/8*/92*`），`_market_flag` 不再将 `9*` 误判为上交所，消除每晚 `post_market.ps1` 的 354 条必然假报错。 | [tdx_bar_supplement.py](file:///C:/share/trade/themeflow/themeflow/cycle/tdx_bar_supplement.py) |
| **④ 文档口径对齐（延后项）** | 更新 [2026-11-27-cycle-v42-cognitive-fixes-handoff.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v42-cognitive-fixes-handoff.md)，明确标注 `positioning.py`（公募机构持仓筹码）当前仅用于看板展示与前瞻审计，暂未接入 `position_gate` / `certainty_overheat` / `step_track` 判定。 | [2026-11-27-cycle-v42-cognitive-fixes-handoff.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v42-cognitive-fixes-handoff.md) |
| **⑤ 13 周前瞻起点（认同结论二）** | 保持 `data/cycle/forward_log/2026-W48.json` 不可变但不计入 13 周评估；待下周一/周二（11-30、12-01）计划任务连续 2 个交易日干净跑通（首次运行自动完成 `v4p1 -> v4p2` 干净 reseed 与卡片刷新）后，由周五 `2026-12-04` 产出的 `2026-W49.json`（携带完整 V4.2 冻结指纹）作为 13 周前瞻第 1 周起点。 | 运维执行约定 |

---

## 三、关于 §5 Q3（2018–2026 全周期结构检查）

- 注意 E1 新闻信号（`F:\share\trade_data\info\signals`）起算日为 `2026-04-10`（`v4_ready = 2026-07-03`），因此 `2018–2026-07-02` 区间内 V4 状态机实际处于 `v4_pending`（无 E1 新闻数据），仅有 `2026-07-03` 之后的 ~22 周能够检验完整 V4（E1+E2+M+B）结构；2018–2026 历史回测只能验证市场结构（相对 5Y 位置、PB 估值分位、相对换手拥挤度、基准纯净度）和 V3 兜底规则。
- 建议不花额外时间对无新闻历史的 2018–2025 跑 V4 状态机重放，直接以 `2026-W49` 开启 13 周严格前瞻验证，并按评审意见重点追踪“相对 5Y 位置通过但绝对 3Y 位置在 55%–78%”的新进入周期案例（如 `医药商业/化纤/农药化肥` 类）。
