# ThemeFlow Development Log

## 2026-11-27 Cycle V4.2 系统性/认知性缺陷全面整改（连同 V4.1 交由 Claude Code 联合 Review）

背景：在 V4.1 中军提纯后开展全系统认知审计，确认除原 1.1/1.2 外共有 6 项根本性缺陷（成长股 CapEx 方向颠倒与金融会计误用、F10 等权中位数被尾部扭曲、裸成交额拥挤度与 3 年绝对价格牛市失明/底部放量误报过热、横截面基准重复计入重叠概念且历史评估沿用最新成分股、E1 噪声与预期阶梯脑裂/spread 死锁/细分链别名污染、高频期货覆盖窄且缺失机构筹码维度），现已完成全链路修复与实盘只读验证。

- 财务与行业认知分治（`f10_gauge.py`, `state_v4.py`）：
  - `f10_endorsement` 对 `SECULAR` 与 `CYCLICAL` 执行 CapEx 反向判定（成长扩产 `>=+20%` 正向、周期去化 `<=-10%` 正向）；`v3_overheat` 的 `supply_top` 严格限定仅对 `CYCLICAL` 生效，消除对 `光通信`/`人工智能` 等成长扩产赛道的误报过热；
  - 隔离 `银行/保险/证券/多元金融`（禁用毛利率与 CapEx）与 `创新药/生物制药/减肥药`（禁用 CapEx）；
  - `F10Gauge` 原生缓存升至 `v42sq1` 并提取 PIT 每股净资产 `bvps`（`indicators.csv` + 历史 `balance.csv` 回填），`evaluate_sector` 新增行业整体法（`agg_*`）与核心中军前 5 法（`leader_*`），K 型分化（如 `软件服务` 整体下滑而中军高增）精准归入 `EARLY_STABILIZING`。
- 市场结构、拥挤度、估值与基准纯净度（`market_structure.py`, `state_v4.py`, `engine.py`）：
  - 拥挤度升级为市值调整相对换手率（`turnover_share / mcap_share`）3Y 分位，并增加 `rel_turnover < 0.80` 冰冷保护（解封如 `白酒 0.29x` 低位冰冷板块）；
  - 新增 5 年相对位置 `rel_px_pct_5y` 与 110/110 赛道全覆盖 PIT 5 年 PB 估值分位 `pb_pct_5y`，纳入 `position_gate`（`PB>=85%` 阻断、`<=25%` 宽容），并在 `certainty_overheat` 增加非底部护栏（消除 `塑料 0%底`/`专用机械 9%底` 误报过热）；
  - Pass 2 横截面基准 `bm_cap_lead_idx`/`bm_ew_idx` 严格限定由 84 个互斥标准行业构建；逐评估日记录 PIT `member_codes_by_t` 与 `leader_codes_by_t`，消除历史预热与回测的未来成分泄漏。
- 预期证据与细分链纯净度（`evidence.py`, `universe.py`, `v4_glue.py`, `state_v4.py`）：
  - E1 增加公司治理/AI 蹭概念 PR 噪声与无基本面催化盘面复盘过滤（实盘拦截 1,576 条），并增设行业实质底线 `min_industry_events=2`；
  - 新增 `derive_unified_rung` 由干净去重 E1 + F10 + HF 统一推导预期阶梯，修复 E1/E3 脑裂及 `EARLY_INFLECTION -> EXPECTATION_EXPANSION` 的 `spread` 饱和死锁悖论；
  - `universe.py` 新增 20 条 `CHAIN_SPECIFIC_ALIASES`，阻断细分产业链（`存储芯片/先进封装/液冷服务` 等）继承 `sector_clusters.json` 宽泛父行业别名。
- 高频数据扩容与公募机构筹码（`configs/cycle_indicators.json`, `positioning.py`, `cycle_cli.py`, `:8765/:8766` UI）：
  - 高频新浪主力期货由 6 个扩至 20 个（覆盖 23 条周期/资源/化工/农牧/航运赛道，22/22 全部同步成功）；
  - 新增 `themeflow/cycle/positioning.py` 与 `sync-positioning` 命令，按法定季报披露期 PIT 缓存 12 个季度（2023Q4–2026Q3）公募重仓数据（`data/cycle/fund_holdings_cache.json`），输出全市场 110/110 赛道公募仓位、超低配倍数与 3Y 分位；前后端 UI 同步透出全部新指标。
- 验证：Cycle + Opportunity 全部 **67 项单测**（含新增 9 项 `test_cycle_v42_cognitive.py`）、**7 项 JS 单测**、`node --check` 与 `py_compile` 全绿；`2026-11-26` 全市场只读实盘干跑证实 6 项缺陷均已闭环修复且未覆盖线上看板。详见 [2026-11-27-cycle-v42-cognitive-fixes-handoff.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v42-cognitive-fixes-handoff.md)。
- 2026-11-28 响应 Claude v1 评审（[cycle-v42-review_v1.md](file:///C:/share/trade/themeflow/docs/reviews/cycle-v42-review_v1.md)）完成 3 项冻结加固：① `state_v4.py` 全部门禁/过热/F10 阈值提取为单一事实源常量字典并经 `v4_glue.build_frozen_params` 连同 4 个核心配置 JSON 的 SHA-256 纳入 `params_hash`；② `STATE_SCHEMA` 升至 `cycle_track_states_v4p2`，`write_track_cards` 在 schema 升级或 reseed 时自动重置旧 `weekly_log` 防止新旧记录混杂；③ 修复 `tdx_bar_supplement.py` 将 354 只 `pytdx` 不支持的北交所代码（`920*/8*`）纳入补数导致的每晚假报错；明确文档标注 `positioning.py` 当前仅展示未参与状态判定。详见 [cycle-v42-review_v1-response.md](file:///C:/share/trade/themeflow/docs/reviews/cycle-v42-review_v1-response.md)。

## 2026-11-27 Cycle V4.1 核心纯正股与板块中军提纯引擎（交由 Claude Code Review）

背景：在 L1 周期雷达与 L2 行业驾驶舱中，泛概念池按总流通市值裸排导致跨界巨无霸全面霸榜（如 `商业航天` Top-5 出现中国电信/立讯精密/中国船舶/中国联通/中航沈飞；`存储芯片` 出现海康威视；`锂矿` 出现比亚迪/亿纬锂能；`工业母机` 出现格力电器；`可控核变` 出现中油资本）。且 V4 D7 的 `core_inds` 宽行业过滤挡不住同大类擦边巨无霸，20 条 L1 细分产业链也无纯度治理。

- 新增单一配置源 `configs/track_purity_anchors.json`：覆盖全部 26 条主题/自选赛道的中证官方主题指数映射（20 条指数）、人工校验白/黑名单、主营业务正/负向关键词与四因子参数。
- 新增 `themeflow/cycle/purity.py`：实现离线 `TrackPurityResolver`、中证官方指数权重同步 `sync_csi_constituents`（缓存 `data/cycle/csi_cons/*.json`）、东财定期报告主营构成 PIT 同步 `sync_zygc_cache`（缓存 `data/cycle/zygc_cache.json`，按法定最晚披露期过滤 `available_date <= as_of_date`）、`ST/*ST/退` 过滤及北交所 `920*` 前缀适配。
- 升级 `themeflow/cycle/universe.py`、`models.py` 与 `market_structure.py`：
  - Layer 2：Pre-Pass 计算全市场等权与各标准行业收益，向量化计算严格滞后（`< t`）的 120D 市场中性留一法超额相关性 $\rho_{\text{self}}$（对纯正赛道锚）与 $\rho_{\text{home}}$（对自身标准行业），自动拦截走势由原主业支配的擦边大票；
  - Layer 3：升级 `_member_mask`（保持旧 4 参数签名向后兼容），纯度模式下剔除擦边股并按滞后有效主题市值截断，同步净化 `EW`/`turnover_share`/`breadth60`/`F10`；中军评选实行 ST 剔除、负相关硬底线（$\rho_{\text{self}} \ge 0.15$）、流动性分级与四因子综合打分（有效市值 35% + 20D成交额 25% + $\rho_{\text{self}}$ 25% + 纯度/指数锚 15%）；同步修复盘中 benchmark 超前一日导致展示 `mcap_yi=0` 的问题（`mcap_ff`）。
  - PIT 回测隔离：`engine.run_backtest_pit` 显式传 `as_of_date=start_date, is_backtest=True`，禁止将 2026 中证指数成分或未来年份主营构成带入历史回测。
- CLI 与 UI：`themeflow.cycle_cli` 新增 `sync-purity` 子命令；`radar_service.py` 透出 `purity_version` 与 `playbook_drift_warnings`；`:8765` 与 `:8766` 前端中军展示新增纯度/权重、板块相关性 $\rho$、来源锚与被拦截擦边大票明细。
- 验证：Cycle 全部 46 项单测（含新增 7 项 V4.1 纯度单测）与 20 项 Opportunity GUI/V2 测试、7 项 JS 状态测试及 `node --check` 全部通过；已同步 20/20 中证指数与 740/740 优先股主营构成缓存（0 失败）；2026-11-26 全市场实盘对比核验 26 条主题/自选赛道均已消除擦边巨无霸且标准行业零回归。未手动运行 `run-daily` 覆盖线上看板，详见 [2026-11-27-cycle-v41-leader-purity-handoff.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v41-leader-purity-handoff.md)。

## 2026-09-24 行业机会 GUI 修复（发布流程脱离原生对话框）+ OpportunityStage 影子推导

背景：用户报告 OPPORTUNITY SIDECAR（8766）两个问题 —— ① 点击「确认发布」页面提示 `prompt() not support`；② 页面上只有事件更新，看不到持续分析跟踪信息。

- 根因一（发布流程）：`opportunity_gui/static/app.js` 用 `window.confirm` + `window.prompt('请输入操作人标识')` 取确认与操作人。原生对话框在部分浏览器/嵌入式 WebView 中被禁用，返回空值或抛错；代码里 `if (!operator) return` 是**静默早退**，因此既没发起请求也没有任何提示。验证：后端 `publish_draft` 与 Gate 均正常，7 个行业 Draft **Gate 全部通过**，说明这不是权限或数据问题。
- 修复一：新增纯 DOM 页内模态框（`modalOverlay` / `openModal` / `closeModal`），彻底移除 `window.confirm` / `window.prompt` / `window.alert`（已静态确认 0 处调用，仅注释中保留说明）。发布改为「风险确认 + 操作人输入」同一模态框，操作人为空时表单内联报错而不是静默返回；每个操作都有对应 toast 与忙碌态文案。API 版本提升到 `2026-09-24`。
- 根因二（缺少持续跟踪）：**不是前端不显示，是后端算出来就是平的**。生产路径 `opportunity/telegram_tracker.py` 在构造快照时把 `opportunity_stage` **硬编码为 `BASELINE`**、`change_reason` 硬编码为 "stage remains baseline"，且 `scores` 恒为空；真正的推导逻辑存在于 `opportunity/tracker.py::_derive_stage`，但那条路径从未在生产上产出过快照。实测 `industry_snapshots.jsonl` 的 7,697 条快照 **100% 是 baseline**，`change_reason` 只有两种固定文案。
- 同时发现前端虽然取回了 `snapshots` 与 `evidence`，但 `renderDetail` 从未渲染它们（只渲染 observations / pending / draft），因此即使数据存在也看不到阶段演进。
- 新增 `themeflow/opportunity/stage_shadow.py`（阶段二）：按 `sentiment_shadow` 已验证的范式先「只算不写状态」。`derive_stage_from_evidence` 为纯函数，`EvidenceIndex` 提供按行业增量索引（避免每轮重新解析 11 MB 的 `evidence_units.jsonl`），`StageShadowLedger` 维护 append-only 账本 + 每行业最新视图。结论写入 `data/opportunity/stage_shadow.jsonl` 与 `stage_shadow_latest.json`，并作为 `shadow_stage` / `shadow_stage_reason` / `shadow_scores` / `shadow_would_change_stage` 附在快照上；**registry 的 `opportunity_stage` 保持不变**，下游通知与信号行为不受影响。
- 规则校准（重要）：初版沿用 `tracker._derive_stage` 的「任意 1 条 S/A 级反证即 invalidated」，在真实数据上把 **6/6 个行业全部误判为 invalidated**。核查发现 `direction=negative` 且 tier∈{S,A} 的记录**全部来自同一个家族** `telegram:financial_express`，且绝大多数是「澄清式利空」而非逻辑反驳（公司公告"不涉及人形机器人制造"、统计局生猪价格环比下跌、交易所异动风险提示、证监会处罚通报）。这类信息是风险提示，不是行业机会证伪。因此把阈值收紧为 **>=2 个独立家族**的反证才允许判 invalidated。校准后 6 个行业均为 `accumulating_evidence`（2 个家族：`telegram:financial_express` + `market`），与「已有两类独立证据持续累积」的事实一致。
- 阶段一接口瘦身：`_record_summary` 不再回传完整的 `pending_verification_ids`（单行业可达 4,426 条）——前端只用计数。实测 `GET /api/industries` 从 **197,038 字节降到 10,589 字节**。详情接口新增 `tracking` 聚合块（观测已分析/不可用拆分、证据按家族/等级/类型/方向分布、待验证项状态分布、阶段演进时间线、影子阶段对比），并对各列表加显示上限；`PendingVerificationQueue.list` 新增 `limit` 与 `count`。
- 新增只读接口 `GET /api/shadow-stages`，返回影子阶段分布、与 registry 不一致的行业数及各行业明细，供 GUI 顶部汇总条与列表「真实 → 影子」对比展示。
- GUI 改动：列表新增「阶段（真实 → 影子）」列；新增影子阶段汇总条（含"只读 · 不改变真实状态"标注）；详情页新增「持续分析跟踪」区块（registry 阶段 vs 影子阶段、验证分、独立来源家族数、观测/证据计数、证据分布条形图、待验证项状态）与「阶段演进时间线」；「已分析观察」与「未分析观察（LLM 不可用或历史回补）」分组展示，默认折叠后者（实测单行业 981 条观测中有 174 条不可用）；新增证据明细区块（tier / class / direction / 来源家族）。
- 可回滚基础设施：新增 `scripts/backup_snapshot.ps1`（归档代码 312 文件 / 3.07 MB，排除 reports 21 GB、data 877 MB、.venv）、`scripts/rollback_snapshot.ps1`（一键回滚：计划任务运行检查 + 回滚前自动安全快照 + SHA256 校验 + 删除多余文件 + 默认不动 data/reports）、`scripts/list_snapshots.ps1`。快照存 `D:\share\trade_themeflow_backups`。已用「造可检测改动 → 真实回滚 → 验证」演练通过（新增文件被删、篡改文件 SHA256 复原、无残留）。
- 验证：阶段一/二后端断言全绿（接口体积、tracking 字段、影子推导规则、纯函数入口一致性）；影子写入路径在**临时副本**上端到端验证通过，并断言「registry.opportunity_stage 仍为 baseline」这一关键不变量；生产数据未被触碰。`node --check` 通过；`test_opportunity_gui` 等 40 项测试 OK；跨模块回归 **187 tests OK**。发布流程用生产 payload 复刻校验链确认「可发布」，并验证空操作人 / 缺 confirmed / confirmed=false 三种负例均返回 HTTP 400。
- 边界不变：影子阶段**尚未**写回 registry，`opportunity_stage`、`ThemeState`、BUY、通知账本、正式信号均未改变；LLM 仍不能触发状态；账本 append-only。切换真实写入需先完成影子期人工核对。
- 已知近似（影子期需留意）：影子推导目前读取「当前已知的全部证据」，`OpportunityStore.evidence_for` 虽支持 `as_of`，影子路径未传该参数，因此**不是严格 point-in-time**。叠加 `market` 家族证据在历史文件中已存在，首次运行即会把各行业判为 `accumulating_evidence`，而不是从 baseline 逐步爬升。这只是首次启动的产物，不影响结论方向；若需严格 point-in-time 回放，应传入 `as_of=evaluation_as_of` 并改用 `available_at` 过滤。已核实 `OpportunitySnapshot.from_dict` 按 dataclass 字段过滤，附加的 `shadow_*` 键不会破坏既有 schema 读取。
- 待办（阶段二收口）：影子运行 5-10 个交易日后人工核对，再把真实写入打开；`market_breadth` 等需要实时行情的评分类目留待有行情输入时补齐，避免写出误导性的 0 分。

## 2026-07-15 二波筛选物化、五分钟刷新与文档总对齐

- 在线链路拆分：历史 `second-wave-backtest` 继续负责参数研究和应用；在线信号中心不再在 GET 请求中加载状态、effectiveness 和数千行情文件，而是读取 `data/runtime/second_wave/latest.json`。
- 新增 `SecondWaveMaterializer`：用正式信号 source、active 参数、状态、effectiveness、配置和相关行情 revision 生成 input fingerprint；任务开始和发布前二次校验 source identity，中途变化时不发布。
- 增量缓存与原子发布：`cache.sqlite3` 按 signal fingerprint/context revision 复用 normalized row；`latest.json` 原子替换，`refresh_status.json` 单独记录 running/noop/failed/source_changed，失败不覆盖最后成功快照。
- 调度闭环：新增 CLI `second-wave-refresh`、`scripts/second_wave_refresh.ps1` 和 scheduler 任务 `second_wave_refresh`，工作日 08:30 启动、每 5 分钟检查、16:00 退出；输入未变化时快速 noop。
- GUI：`/api/signals?source=second_wave` 只读取快照、按优先级过滤和分页；来源按钮立即进入 loading，页面展示数据时间、生成时间、下一轮时间和 fresh/delayed/stale。`/api/second-wave-backtest.active_screening` 读取同一快照。
- Capability：`/api/version` 新增 `second_wave_materialized_v1`；README、architecture、implementation path、algorithms、legacy issues、基础设计 Spec、性能读模型设计以及两轮实现计划已统一到当前实现。
- 当前真实运行：`data/runtime/second_wave/latest.json` 状态 ready，输入 216 条，最近调度检查为 noop；缓存和最后成功快照均存在。当前 selected_count=0 是 active profile 对当前输入的筛选结果，不代表物化任务失败。
- 边界不变：物化层是派生读模型，不替代正式 signals/state/effectiveness 账本，不改写历史，不绕过 `SecondWaveDecisionEngine`，不改变 P0/P1/P2/P4 和 ignition 路径。

## 2026-07-13 GUI 刷新、筛选与数据版本一致性修复

- 根因一：信号中心原先读取当前 JSONL 前 50 条、dashboard 再返回前 30 条，P0/P1/P2/P4 按钮只在截断子集上筛选；正式信号来自盘中时，页面来源标签仍固定显示日报。新增 `GuiSignalService` 和 `/api/signals`，按 official/discovery/second_wave 全量去重后筛选、分页，只摘要当前页；dashboard `signals_count` 改为当前正式源全量准确计数，工作台正式信号预览和策略业务规则保持不变。
- 根因二：二波门槛只在局部刷新 URL 中生效，顶部刷新固定请求无参数 endpoint；`input` 和 `change` 还会并发触发慢请求，旧响应可能覆盖新条件。现在所有入口统一从当前输入读取 quality gate，使用 AbortController 和 request id 保证最后请求生效，`change` 会清除 debounce timer；页面同时展示“当前输入门槛”和“结果门槛”。
- 根因三：一次顶部刷新跨多个独立 API、耗时可相差数十秒，旧实现边请求边回退，题材详情也不会重新获取。现在刷新采用 generation、局部暂存和 revision 校验，dashboard active/market source 会与 signal page、radar、review、status、second-wave screening 和当前 theme detail 对齐；首次不一致整轮重试一次，仍不一致的面板保留上次成功数据并显示 stale。
- 轮询竞态：5 秒 `/api/tasks` 轮询增加 promise 互斥和 refresh generation 校验；顶部全量刷新期间跳过任务轮询，旧轮询响应不能覆盖更新后的 tasks/backtest 状态。配置、LLM、日志、任务和 adaptive 接口失败时也保留上次成功值，并进入统一 stale 汇总。
- 文件安全：新增 `atomic_write_jsonl`，正式 `signals.jsonl` 使用唯一临时文件、flush/fsync 和 `os.replace` 原子替换；GUI 当前正式源使用严格稳定读取，坏行或读取期间文件变化不再静默返回部分结果，HTTP 返回结构化 503 fail-closed。历史兼容账本仍保留原宽松读取入口。
- 版本与缓存：API 返回 `Cache-Control: no-store, max-age=0`，静态资源返回 `no-cache`，统一增加 `X-ThemeFlow-API-Version`；`/api/version` 当时暴露 2026-07-13 前后端版本和三个 capability；2026-07-15 又增加 `second_wave_materialized_v1`，旧后端进程不会再与新前端静默混用。
- 兼容边界：未修改 evaluator、lifecycle、signals、second_wave 策略算法，未改变 P0/P1/P2/P4 定义、active profile、人工复核账本或报告目录结构。
- 验证：Core/GUI/二波静态受影响回归 75 tests OK；Node 纯状态测试 5 tests OK；`py_compile` 和两个 JavaScript `node --check` 通过。一次完整 discovery 实际运行 366 tests、耗时 3615.791 秒，唯一 2 个失败均为二波测试仍断言旧前端字符串，已改为新的服务端分页和 `gui_state.js` 结构；因该套件约一小时，修复后未再次整套重跑，改用受影响快速套件和 55 项二波静态工作流断言闭环。
- 真实 API：临时新后端验证 `/api/version` capability 和缓存头正确；当前正式源 dashboard/API 总数均为 37，P4 为 30，source revision 一致；以 `min_recall=0.31/min_sample_count=88/min_trade_count=12` 请求二波 endpoint，返回门槛完全一致；题材详情 source revision 与 dashboard 一致。

## 2026-07-11 商业航天漏检修复：事件记忆、动态题材发现与 P2/P4 提醒

- 问题复盘：2026-07-10 12:25:37 的长征十号乙一子级可控回收消息已经进入 `F:\share\trade_data\info\signals\2026-07-10.json`，13:05 盘中 quote 也正常，但旧盘中主链仍读取 2026-06-16 生成的 586MB cold-start 摘要，只刷新行情、不刷新事件和题材；商业航天同名 story 分支重复、股票池扩大到 300 只，导致扩散率被稀释；Market Attention 排名又被旧日成交额主导，盘中强势反馈无法及时改变排序。
- 新增 `themeflow.discovery.events.EventMemoryStore`：按 benchmark 交易日保留最近 10 个交易日事件，扫描该交易日窗口内的全部自然日资讯文件，因此周末事件不会丢失；严格过滤 `as_of` 之后的未来消息；按 `event_id` 去重并保留独立来源；支持增量 `live_messages.jsonl`；历史 replay 使用资讯自身观察时间，不会被后来同步事件池的时间覆盖。
- 盘中截至时间修复：有 `intraday_quotes.json` 时，evaluate 使用 quote 文件的 `timestamp/as_of` 作为本次事件和有效性审计截止时间，而不是任务结束时间；例如 13:05 quote 不会读到 13:06 才出现的新闻。
- 新增动态题材种子：当固定 cold-start 摘要没有某个题材时，事件池会从仍有效的资讯 concept 生成 `event_theme_*` 候选，只选择市场概念映射中真实存在的名称，再用当时 quote 构建资金证据。动态种子只进入题材发现和 P2/P4 WATCH 提醒，不进入正式 BUY、正式生命周期状态账本或 second-wave active profile。
- 新增 `FastNewsFetchCoordinator`：题材快速上涨时检查一个全局新闻时间游标，只补抓“上次成功时间到当前时刻”的缺失窗口，并向前重叠 5 分钟防止边界遗漏；多个题材共用一个游标，不按题材重复抓取；抓取失败不推进游标，不阻断 quote 和 evaluate 主流程。当前配置保守保持 `fast_fetch_enabled=false`，原因是 ThemeFlow runtime 未安装 Telethon，`doctor` 会显示脚本、Python 和游标状态；事件池仍会实时读取现有 info signals。
- 修复状态/证据顺序：`ThemeStateStore` 的旧状态现在先恢复到 Theme，再构建日线、盘中资金和二波证据；新 quote 生成的 core/leader pool 不再被旧 state 在证据生成后覆盖。按 theme id 加载失败时仍保留同名兼容回退。
- 题材股票池修复：若题材名称本身存在精确 concept/industry 映射，优先使用精确名称的股票池，不再把 story 中“含B股、智能机器、世界杯”等宽泛标签全部并入；只有精确名称不存在时才回退旧的 concepts + industries 并集。
- Market Attention 修复：保留无盘中数据时的旧排序不变；有实时 quote 时，新增 `intraday_attention_strength`，综合龙头涨幅、平均涨幅、确认扩散、资金强度、上涨占比、确认数量和 quote 覆盖率，允许商业航天这类盘中突发强题材超过旧日高成交额主线；强盘中反馈也不再被错误列入 blocked。
- 新增 `ThemeDiscoveryEngine`：统一输出 `new_theme`、`second_wave`、`first_wave_continuation`，以及 `event_capital_resonance`、`capital_only`、`event_only`。事件资金共振可直接给 P2/P4 WATCH；纯资金必须连续两个有资金确认的交易日才给 P2/P4，中间出现新的弱交易日会重置连续计数；连续两日仍无事件时标记 `news_coverage_gap`。
- 输出闭环：discovery P2/P4 提醒并入 `signal_candidates`，但带 `candidate_type=theme_discovery` 和 `signal_source=theme_discovery`，不会伪装成正式信号；Markdown 报告、Telegram dry-run、GUI 候选池、工作台待处理、dashboard API 和 doctor 均显示题材类型、驱动类型、事件池数量、新闻补缺状态和资讯覆盖告警。
- GUI 读模型修复：正式信号仍可来自有信号的盘前日报，但 Market Attention、theme discovery、event memory、news fetch 和盘中 diagnostics 始终优先使用最新盘中快照；正式候选与盘中 discovery 候选进行去重合并。信号中心新增“题材发现”独立来源，工作台新增“题材发现提醒”列表，不再把 P2/P4 只藏在候选表底部。
- 配置与计划任务：`configs/themeflow.json` 新增 `event_memory`、`live_news`、`theme_discovery`；`configs/scheduler.json` 的 intraday 说明同步为“实时行情 + 10 交易日事件记忆 + 全局新闻缺口 + 题材发现”。原有 intraday 计划时间不变，不新增并存任务。
- 真实回放：使用 2026-07-10 13:05 的真实全市场 `intraday_quotes.json`、真实 info signals 和空 cold-start 题材列表回放，系统动态生成 `event_theme_75a8f7584a2c2c57 / 商业航天`，输出 `new_theme + event_capital_resonance + P4 WATCH`；`event_score=0.9475`、`capital_score=0.588023`、综合分 `0.740206`、盘中注意力强度 `0.683403`，商业航天未被 blocked；最终回放 `formal signals=0`、`formal transitions=0`，只保留 `signal_source=theme_discovery` 的 WATCH。产物位于 `reports/validation/commercial_space_20260710_1305/`。
- 回归边界：原有正式生命周期、second-wave active profile、参数质量门槛、T+3/T+5、非交易日过滤、信号去重、LLM 非触发边界和 GUI 二波筛选来源均未被替换；动态新题材只增加候选提醒。
- 验证汇总：本轮核心新增套件 46 tests OK；按模块拆分的非二波回归 307 tests OK；二波 GUI/active profile/应用并筛选关键 6 tests OK；`py_compile` 通过；`node --check` 通过。一次性 `unittest discover` 因仓库二波/情绪优化慢用例运行超过 40 分钟而主动拆分，拆分后发现并修复了 3 个旧测试问题：adaptive fixture 缺少 outcome pool、GUI 信号来源测试仍断言旧默认值、预复核 signal summary 丢失 triggered_at。

## 2026-07-07 Second Wave Backtest Readiness Repair

- 清理运行环境：终止 2026-07-04/2026-07-05 遗留的 `multiprocessing.spawn` 回测 worker，保留 GUI 与当前 quote 进程，避免旧子进程持续占用 CPU 导致后续回测“假卡住”。
- 数据缺口修复：`replay_outcomes_from_market` 不再要求大板块股票池 100% 个股都有完整未来日线。现在基准必须完整，板块等权池有效覆盖率需不低于 70%，龙头池有效覆盖率需不低于 60%；少数停牌、损坏 CSV 或缺失个股只记录 `partial_pool_coverage`，不再让整条样本变成 `missing_outcome`。
- 诊断字段增强：`Outcome` 与二波 sample 增加 `sector_coverage`、`leader_coverage`、`sector_valid_count`、`sector_total_count`、`leader_valid_count`、`leader_total_count`，用于解释“部分池覆盖但仍可回测”的样本质量。
- 修复效果：同一窗口 `2026-05-01` 到 `2026-07-02`、只跑 `T+3/T+5`，完整样本从 612/1036 提升到 1022/1036，缺 outcome 从 424 降到 14，`too_many_immature_outcomes` 消失。
- 完整诊断回测：`reports/backtest/second_wave/second_wave_20260707_025301` 完成，状态 `completed`，候选组合 11664，`execution.parallel=true`、`backend=process`、`max_workers=10`、`chunksize=128`。仍只使用 `T+3/T+5`，没有做 T+10。
- 数据质量结论：当前市场日线和 000905 基准足以支撑诊断型二波回测；剩余风险是 `historical_backfill_proxy`、原生二波日报覆盖不足、以及 410 条完整样本带有部分股票池覆盖告警。回测结果可用于研究和诊断，但在应用 active profile 前仍应结合固定案例复核、交易流水和质量门槛。
- 验证：`tests.test_replay` 全部通过；目标二波单测覆盖样本覆盖字段透传、非交易日过滤、CLI 默认 T+3/T+5、GUI horizon 传参；`py_compile` 覆盖 `themeflow/backtest/replay.py`、`themeflow/outcome/collector.py`、`themeflow/schemas.py`、`themeflow/second_wave/samples.py`。

## 2026-07-07 Second Wave Fusion Documentation Alignment

- 文档边界同步：`docs/architecture.md` 明确生命周期仍负责状态框架，`ignition`（点火）暂不纳入 second-wave active profile 参数化；`dormant -> resurrection`（沉寂到复燃）由 `SecondWaveDecisionEngine` 使用合格 active profile 判断。
- 算法说明同步：`docs/algorithms.md` 将旧的硬编码复燃规则改为二波决策引擎口径，补充 `resurrection`（复燃）、`dormant_candidate`（沉寂候选）、`fake_rebound`（假反弹）、`hard_blockers`（硬阻断）、`risk_flags`（风险标记）和 `priority_hint`（优先级提示）的含义。
- 注意力阻断说明：`docs/algorithms.md` 补充 `attention_block_mode=hard/penalty/off` 的中文含义和生效边界，并记录 Market Attention Router 对 `capital_share_trend_5d`、`score_growth_5d`、`share_growth_5d` 的趋势保护。
- README 同步：新增二波 active profile 信封、质量门槛、正式复燃判断生效范围，以及“不回改历史账本、不覆盖普通 adaptive 参数、不改变 ignition 点火路径”的日常使用说明。
- 新增固定验收案例集：`docs/second_wave_validation_cases.md` 定义 SW-01 到 SW-08 的多行业二波案例槽位、必填字段、验收指标和 `attention_block_mode` 对照方法。具体日期窗口后续必须从本地 reports、memory 和行情数据核实后填充，避免用单一案例或未经验证的日期调参。
- 本轮只更新文档和验收边界，没有改运行代码、参数、active profile 或 GUI 行为。

## 2026-07-07 Second Wave Backtest Data Gap Fixes

- 非交易日污染修复：正式 `second-wave-backtest` 现在会用 benchmark 交易日历过滤二波源信号，并在 `second_wave_data_audit.json` 写入 `trading_day_filter`。非交易日信号不再进入 outcome 回放和参数优化样本。
- 真实数据验证：`2026-05-01` 到 `2026-07-02` 窗口中，源信号从 1430 条过滤到 518 条；`2026-06-19` 的 904 条、`2026-05-23` 的 6 条、`2026-05-24` 的 1 条和 `2026-06-07` 的 1 条被剔除，过滤后不再存在 `2026-06-19` 样本。
- T+10 默认降级：二波专项回测 CLI 和 GUI 默认 horizons 从 `3,5,10` 改为 `3,5`。GUI 仍保留 T+10 手动选项，但不再默认勾选；任务说明同步为“默认回放 T+3/T+5，T+10 仅手动勾选时参与”。
- 诊断输出增强：CLI compact summary 透传 `requested_horizons` 和 `data_audit_summary.trading_day_filter`，便于确认实际运行周期和非交易日剔除数量。
- 验证：新增目标测试覆盖正式二波过滤非交易日信号、CLI 默认只跑 T+3/T+5、GUI 任务选项仍可显式传入 horizons；目标测试、`py_compile` 和 `node --check themeflow/gui/static/app.js` 均通过。完整 `tests.test_second_wave_backtest` 套件耗时过长，已改用目标测试验证本轮改动。

## 2026-07-06 Second Wave Lifecycle Fusion Gap B/A

- 缺口 B 截至时间审计：新增 `themeflow.effectiveness.as_of`，统一有效性历史样本的截至时间过滤；正式评估路径 `EffectivenessHistoryIndex.candidates_for(current, as_of)` 和二波样本路径均改为只消费早于信号触发日的历史样本。
- 二波回测样本和 `second_wave_data_audit.json` 新增 `effectiveness_as_of_audit`，记录历史有效性样本总数、使用数、过滤数、未来/当天过滤数、缺日期数和违规数，形成常驻防前视污染自检。
- 诊断回测 `reports/backtest/second_wave/second_wave_20260706_111629` 对 2026-06-15 至 2026-06-16、T+3、11664 组参数完成验证：`future_or_same_day_excluded_count=0`、`violations_count=0`。同周期修复前 run `second_wave_20260702_080713` 无截至时间审计字段，只能标记为不可证明无前视污染。
- 诊断结论：同周期高胜率没有发现由有效性历史前视样本造成；但复燃召回率仍从 0.051643 降到 0.044715，系统仍是高精度低召回，必须继续做漏判归因。
- 缺口 A 第一步：`SecondWaveDecision` 增加 `classification`，输出 `resurrection`、`dormant_candidate`、`fake_rebound`、`dormant`；生命周期里的假反弹不再由平行硬编码路径独立决定，而是消费二波决策分类。
- 二波样本归一化增强：`normalize_second_wave_signal` 可读取 `ranking_features.second_wave_decision.classification` 和内部 features，将正式诊断中的沉寂候选纳入二波回测样本，减少复燃失败但有二波特征的题材静默消失。
- 缺口 A 第二步：二波优化器新增 `missed_attribution`，专门统计“事后正收益但未被参数组选中”的 `resurrection`（复燃）/`dormant_candidate`（沉寂候选）样本，输出 `rejected_by`、`rejected_by_primary` 和 capped examples，区分普通筛选瀑布与真正漏判机会。
- 回测产物增强：候选参数、profiles、`filter_waterfall` 和 `second_wave_attribution.md` 均透传 missed 归因；GUI 二波回测表格新增“错过归因”，参数应用卡片显示错过正收益机会数量、主要原因和样例。
- 归因覆盖：支持指标门槛归因，也支持 `max_second_wave_per_day`（每日二波上限）和 `max_p0_per_day`（每日 P0 上限）导致的机会挤出，避免过关但被日内上限丢弃的样本显示为未知原因。
- 缺口 C：新增 GUI 当前正式信号统一入口，工作台今日信号、信号中心正式信号、题材详情 `latest_signal`、二波应用筛选源统一读取同一份 active signal source；`signals.jsonl` 继续作为题材详情历史时间线账本，不再决定“当前正式信号”。
- 缺口 C 边界：轮动雷达的市场热度/轮动状态仍优先使用最新盘中 snapshot，以保留盘中实时性；其中 `executable_signals` 交易信号列表使用统一 active signal source，避免工作台、信号中心和题材详情的 P1/P2 展示分叉。
- 缺口 C 防回归：新增测试覆盖 daily=P1、intraday=P2 时三视图当前正式信号一致，同时 timeline 保留 daily/intraday 两条历史信号；补齐空盘中 snapshot 不清空盘前正式信号、盘中热度仍优先盘中 snapshot 的边界。
- 缺口 D：二波 active profile 改为审计信封格式，必须包含 `params`、`source_run_id`、`backtest_metrics`、`applied_by`、`applied_at` 和前值；`load_active_second_wave_params` 不再接受旧裸参数，也会拒绝低召回、样本过少或交易次数过少的 envelope。
- 缺口 D 质量门槛：正式 loader、GUI 应用按钮和 `apply_strategy_profile` 后端入口共用二波质量门槛，当前下限为 `resurrection_recall >= 0.15`、`sample_count >= 50`、`trade_count/selected_count >= 10`。低质量 profile 会标记 `low_resurrection_recall`、`low_sample_count`、`low_trade_count`，不能绕过 GUI 直接写入 active。
- 缺口 D GUI：板块二波专项回测页新增“当前正式二波参数”状态块，展示 active profile 是否已生效、回测来源、应用人/时间、召回/样本/交易指标和审计拒绝原因。当前真实 `data/parameter_registry/strategies/second_wave/active.json` 仍是旧裸参数，已被标记为“参数未审计，正式系统已回退生命周期默认值”，不会生成 `active_screening`。
- 缺口 E：`SecondWaveDecision` 顶层新增 `hard_blockers`（硬阻断）、`risk_flags`（风险标记）和 `priority_hint`（优先级提示）。`blocked_by_attention` 从普通 `reject_reasons` 拆出为硬阻断；`pre_runup_high`（前置涨幅风险）、`crowding_high`（拥挤风险）、`thin_history`（历史样本过薄）只做风险提示，不直接阻断通过。
- 缺口 E 信号融合：复燃 `resurrection` 不再一律输出 `P0/STRONG_BUY`；pipeline 会读取二波 `priority_hint`，高分为 `P0/STRONG_BUY`，中等为 `P1/P2 BUY`，低分为 `P4 WATCH`。最终优先级仍经过 `SignalRanker` 排序和 cap，4 个 P0 hint 只能保留 3 个 P0，其余会被降级并记录 `demoted_from_P0_by_rank_cap`。
- 缺口 F：Market Attention 的 `blocked`（被主线压制）从单一硬规则扩展为可配置二波参数 `attention_block_mode`：`hard`（硬阻断，默认，保持现有正式系统行为）、`penalty`（惩罚模式，不硬阻断但扣 `blocked_penalty` 并标记 `risk_flags=blocked_by_attention`）、`off`（关闭注意力阻断）。只有 active 二波 profile 明确写入该参数时才改变正式复燃判断。
- 缺口 F 路由：`MarketAttentionRouter` 的 blocked 判定加入趋势保护；当小板块的 `capital_share_trend_5d`、`score_growth_5d`、`share_growth_5d` 或盘中 `intraday_metrics` 内同名字段达到 `0.05` 以上时，即使绝对分数仍低于主线 `top_score × 0.25`，也不再机械打入 `blocked_themes`。没有趋势字段时行为保持不变。
- 缺口 F 边界：本步只增加参数化能力和趋势保护，不迁移旧 active 参数，不启动调参，不让 shadow/sentiment 参数进入正式系统；默认 `hard` 仍保持保守口径，是否改为 `penalty` 必须由后续回测和 GUI 应用的正式 active profile 决定。
- 文档：新增 `docs/analysis/2026-07-06-second-wave-as-of-audit.md`，保存缺口 B 审计、修复后诊断回测和修复前后指标对照。
- 验证：`py_compile` 覆盖 `themeflow/effectiveness/as_of.py`、`themeflow/evaluator/summary.py`、`themeflow/second_wave/samples.py`、`themeflow/second_wave/decision.py`、`themeflow/evaluator/pipeline.py`、`themeflow/lifecycle/engine.py`、`themeflow/calibration/registry.py`、`themeflow/gui/service.py`、`themeflow/attention/router.py`；`node --check themeflow/gui/static/app.js` 通过；目标单测覆盖截至时间过滤、生命周期分类、pipeline 诊断、二波样本归一化、薄特征重建、missed 机会归因、GUI 信号源切换契约、三视图正式信号统一、active profile 信封校验、低质量 profile 拒绝、旧裸 active 回退、decision 顶层字段、priority hint 仍受 ranker cap 约束、`attention_block_mode=penalty` 不硬阻断复燃、以及 attention router 趋势保护。

## 2026-07-05 人工复核 LLM 预复核增强

- 定位：本轮不是新增独立决策模块，而是增强现有“人工复核”流程。LLM 只做最终人工确认前的预复核材料整理，不能改正式信号、生命周期状态、二波参数或已应用参数。
- 后端：`GuiLLMReviewService.auto_pre_review()` 会从人工复核队列选取高优先级待复核项，构造客观行情事实包，并按 `human_pre_review_news`、`human_pre_review_bull`、`human_pre_review_bear`、`human_pre_review_synthesis` 路由调用外部新闻、正方、反方和汇总模型。
- 账本：预复核写入现有 `reports\daily\llm_reviews.jsonl`，字段包含 `review_kind=human_pre_review`、`schema_version=human_pre_review_v1`、`objective_facts`、`external_news`、`bull_case`、`bear_case`、`human_checklist`，并强制 `can_trigger_state=false` 和 `safety_boundary=human_review_assist_only`。
- 配置：`configs\llm_routes.json` 新增 Codex、GLM、DeepSeek 的可动态路由配置和 `human_pre_review_enabled`、`external_news_agent_enabled` 开关；外部新闻 agent 可关闭，关闭后不会调用 `human_pre_review_news`。
- CLI/GUI：新增 `llm-pre-review` CLI 和运行中心任务 `llm_pre_review`；人工复核页增加 `LLM 预复核` 按钮，复核队列直接展示结论、置信度、正反方、外部新闻状态、数据缺口和人工核对项。
- 自动计划：新增 `scripts\llm_pre_review.ps1` 和计划任务 `ThemeFlow-LLMPreReview`，默认交易日 `09:05`、`15:55` 运行，输出 `reports\gui\llm_pre_review_latest.json`，系统状态和数据健康页会展示该计划任务安装状态。
- 失败保护：真实 provider 未配置、必要路由缺失或功能开关关闭时 fail closed，只输出跳过状态，不写假复核账本；GUI 的“应用参数”不会使用这类情绪/LLM 预复核结果。
- 修正：预复核新闻层不再在 ThemeFlow 内临时联网调查，也不再调用 `human_pre_review_news` 生成“无来源新闻”。新增 `themeflow.human.news_sources`，默认复用 `F:\share\trade_data\info\telegram_messages` 和 `C:\share\tools\telegram_messages` 的本地 Telegram JSON，按题材名、展示名、概念、行业、龙头和同义词做近 48 小时匹配；可通过 `human_pre_review_news_sources` 覆盖本地来源。
- GUI：人工复核的 LLM 预复核卡片直接展示本地新闻状态、命中条数和最近新闻标题，便于判断“建议确认/观察/否决/证据不足”是否有真实催化支撑。
- 数据质量：事实包将 `quote_coverage=0` 识别为覆盖不足，并将 `capital_intensity=0` 但 `amount_confirmation>0` 标记为 `capital_metric_inconsistent`，避免 LLM 把指标缺口误判成健康确认。
- 修复：任务管理器在子进程日志文件关闭、日志尾部和 artifact 收集完成后才发布 `succeeded/failed` 终态，避免 Windows 下测试或临时目录清理看到“任务成功但日志仍被占用”的竞态。
- 验证：`python -m unittest tests.test_scheduler tests.test_llm_cli tests.test_gui_service` 通过，59 tests OK；覆盖调度任务、LLM 路由摘要、dry-run 不写假账本、人工复核队列回填、外部新闻关闭、GUI 静态渲染和任务日志竞态。

## 2026-07-05 Phase 1.5 数据补齐与真实涨停池接入

- 背景：Phase 1.5 情绪影子回测此前全部使用日线涨停代理，`proxy_ratio=1.0`，且 `2026-06-19` 非交易日信号大量进入样本，导致样本集中和情绪窗口判断失真。
- 决策：历史 Level-2 / 封单队列 / 逐档盘口本地不存在，不再作为待补数据；标记为 `unavailable_non_blocking`。它会限制真实排队成交和盘口强弱验证，但不阻塞“冰点到回暖情绪窗口是否稳定”的影子研究。
- 新增：`themeflow.second_wave.data_health`，提供 `audit_shadow_data_readiness`，按 daily market、real limit_pool、Qeyes review、candidate ticks、second-wave sources、unavailable data 输出 Phase 1.5 数据健康审计。
- 新增 CLI：`second-wave-sentiment-data-audit`，支持独立生成审计报告和可选 `--auto-fill`。默认只启用日线和 real limit_pool 补齐，Qeyes review / candidate ticks 需显式打开，避免无意中跑重任务。
- 接入：`run_sentiment_shadow_backtest` 在回测前写入 `sentiment_shadow_data_preflight.json`，并把 `preflight_data_health`、`limit_structure_source_priority`、`trading_day_filter` 合入 `sentiment_shadow_data_audit.json`。
- 接入：`LimitStructureReader` 新增 `real_sidecar_root`，优先读取 `F:\share\trade_data\qtfw\sidecar\real\limit_pool`；真实涨停池缺失日期才 fallback 到 `market\d` 日线代理。
- 修复：Phase 1.5 源信号按 `market\d` 实际有效交易日过滤，非交易日信号直接排除，不映射到下一交易日。验证中 `2026-06-19` 被排除 904 条，另有周末/非交易日共排除 8 条。
- 数据补齐：使用 qtfw real sidecar / AkShare / Eastmoney 补齐 `2026-06-01` 到 `2026-07-03` 真实涨停池，写入 24 个交易日，审计文件为 `F:\share\trade_data\qtfw\sidecar\real\audits\real_sidecar_20260601_20260703.json`。
- 候选 tick 补齐：`qtfw.data.completion --dry-run` 显示 `2026-06-01` 到 `2026-07-03` 有 6766 个候选 tick 文件需要补齐，范围来自 Qeyes review candidates + 涨停池，不是全市场补 tick；实际运行写入 6760 个 sidecar tick 文件，缺 6 个，审计文件为 `F:\share\trade_data\qtfw\sidecar\audits\data_completion_20260601_20260703.json`。
- 验证：数据审计从 `real_limit_pool_missing_days` / `candidate_ticks_missing_days` 变为仅剩 `second_wave_sources_missing_days` 和 `historical_level2_unavailable_non_blocking`；`proxy_ratio` 在 200 组合 smoke 中降到 `0.141414`。
- 验证：200 组合 smoke 回测 `shadow_20260705_031756` 完成，状态仍为 `no_stable_window`，但这是采样 smoke 不是完整参数结论；样本数从 4290 降为 1554，说明非交易日污染已移除。
- 遗留：样本仍集中在 `2026-06-15`、`2026-06-16`、`2026-05-22`，top 3 仍超过 40%；这属于源信号/历史 backfill 分布问题，不是 real limit_pool 或 6/19 数据缺口问题。完整回测前需继续诊断样本来源分布，并传入当前实际 applied 二波参数作为 baseline。
- 验证：目标单测通过，覆盖 Level-2 不可得非阻塞、自动补齐命令生成、CLI 审计、真实涨停池优先、非交易日过滤和影子参数不可应用边界。

## 2026-07-03 Performance Read Model Discussion

- 讨论结论：性能优化不应直接用数据库替代 JSON/JSONL；原始 JSON/JSONL 继续作为 source of truth 和审计账本，SQLite 作为派生 GUI 读模型，in-memory 只做当前 GUI 进程热点缓存。
- 已量化主要大文件来源：`reports/cold_start` 约 1.2GB，`reports/backtest/second_wave` 约 642MB，`reports/intraday` 约 631MB，`reports/daily` 约 447MB，`data/memory` 约 133MB，现有 `data/themeflow.db` 约 66MB。
- 风险边界：新增读模型会带来同步滞后、调试复杂度、schema 迁移、SQLite 写并发、缓存失效和磁盘占用上升；第一阶段应只服务 GUI 快速展示，不参与正式信号生成。
- 方案文档：新增 `docs/superpowers/specs/2026-07-03-themeflow-performance-read-model-design.md`，记录分层架构、增量同步、GUI 读取策略、SQLite/DuckDB 边界、风险和分阶段实施建议。

## 2026-07-03 Rotation Radar, Side Feedback, State Change Audit

- 新增轮动雷达 GUI 页面：左侧导航增加“轮动雷达”，页面分为支线反馈候选和市场热度对照；支线候选、热度卡片均可点击进入题材详情，便于继续查看证据、股池和演进时间线。
- 支线反馈独立分组：`/api/market-radar` 不再只从热门题材前 30 个里过滤支线，而是从完整 `theme_rank` 和 `theme_diagnostics` 里独立计算 `side_feedback_themes`，按支线反馈评分取前 7；该分组作为旁路观察层，不直接改变 P0/P1/P2 正式交易信号。
- 轮动雷达实时化增强：Market Attention 和 GUI 汇总 `intraday_metrics`，包含样本数、确认数、上涨占比、平均涨跌幅、quote 覆盖率、盘中扩散和资金强度；支线反馈评分会轻权重使用盘中数据，GUI 显示“盘中 score / 扩散 / 上涨 / 均”，避免只看昨日热度。
- 支线轮动信号边界：当主线转弱且支线满足相对强度、扩散率和成交额确认时，pipeline 可发出 `rotation_watch` 观察信号，优先级仍是观察性质，不等同于 BUY 或正式 P1/P2。
- 市场热度卡片新增双层状态：每张卡片同时显示“轮动”状态切换和“生命周期”状态切换，分别展示前状态、当前状态、变更时间和依据；生命周期来自 `data/state/state_transitions.jsonl`，轮动状态来自 Market Attention 历史快照。
- 修复无意义同状态切换：轮动卡片不再显示 `释放 -> 释放` 这类同状态变化。后端会向历史快照回扫最近一次不同的雷达状态；若找不到不同前态，则返回 `changed=false`，前端显示“当前：释放/主导/卡位”等当前状态。
- 运维观察：曾出现旧 GUI 后端进程仍占用端口，导致静态文件已更新但 Python 后端仍是旧能力的情况。后续遇到页面功能和 API 不一致，应优先检查 `/api/version`、任务列表和监听端口，必要时停止旧进程后重新启动 GUI。
- 性能观察：页面初始化仍会被慢接口拖累，现场测得 `/api/second-wave-backtest` 约 6 秒且响应约 7.2MB，`/api/system-status` 约 10.5 秒；这是独立性能优化项，本轮仅记录问题，尚未改为分页/缓存/懒加载。
- 验证：`python -m unittest tests.test_gui_service` 为 45 tests OK；`python -m compileall themeflow tests` 通过；API 抽样确认无 `changed=true` 的同状态轮动切换；浏览器抽样确认轮动雷达卡片可点击进入题材详情，且不再展示 `释放 -> 释放`。

## 2026-07-02 Second Wave Iteration, Scheduler, Quote, Rotation V1

- 二波专项回测从“只看推荐组合”推进到可解释交易审计：候选结果和 profile 增加 `trade_count`、`trade_stats` 和 `trades`，交易对象明确为具体股票等权篮子，优先使用 `leader_pool`，无龙头时使用 `sector_equal_pool`；每笔交易记录 `entry_date/entry_time`、买入动作、退出情景、T+3/T+5/T+10 卖出日期、超额收益、回撤、胜率和累计收益。
- 修复二波结果重复和“16 笔交易只看到 3 行”的解释问题：同一题材、同一入场日、同一股票篮子会聚合为一笔模拟交易，多个 horizon 是退出情景，不再把每个 T+N 结果误当独立交易；GUI 在候选表和 profile 卡片中展示模拟交易流水摘要和明细。
- 二波参数空间扩展：`dormancy_days_min` 正式纳入遍历，粗搜值改为 `5, 10, 15, 20, 30, 45`，运行时参数空间覆盖沉寂天数、事件反应、扩散率、前置涨幅、筹码冷却、历史有效性、注意力释放、题材排名、资金占比、二波阈值和假反弹阈值等核心门槛。
- 二波优化性能增强：`second-wave-backtest` 支持 `--max-workers` 和并行后端，优化器可用 `ProcessPoolExecutor` 或 `ThreadPoolExecutor` 批量评估候选参数，recommendation 写入 `execution.backend/max_workers/chunksize` 和 `search_stages`，GUI 显示并行工作器与搜索阶段。
- 二波回测进度可视化：CLI 输出结构化 `TF_PROGRESS`，GUI 任务中心解析进度并展示阶段、百分比和日志 tail，覆盖初始化、历史补齐、发现信号、回放 outcome、构建样本、数据审计、参数遍历和写产物。
- 回测前数据自动评估与补齐：新增 `prepare_second_wave_backtest_data`，先按回测日期范围检查 expected trading dates、native report 覆盖、source 覆盖、market root、benchmark 和 effectiveness history；原生日报/盘中信号不足时会尝试从 `effectiveness_history` 构造 `reports/backfill/second_wave` 历史代理源，成功时标记 `historical_backfill_proxy`，失败时在 `unresolved_gaps/blockers/conclusions` 中给出明确结论。
- 参数应用闭环：二波参数通过 `apply_strategy_profile` 写入 `data/parameter_registry/strategies/second_wave`，不会覆盖普通 adaptive 参数；GUI 支持按 profile 或 `params_hash` 应用，也支持“应用并筛选当前行情”，返回 `second_wave_screening` 的输入数、命中数和主要过滤原因。
- 信号中心来源切换：交易信号页新增“正式信号 / 二波筛选”分段开关。正式信号仍显示系统 P0/P1/P2/P4；二波筛选读取当前 active second-wave 参数对当前日报/盘中候选做筛选，并在空结果时显示被 `dormancy_days_min`、`min_event_reaction_rs`、`chip_cooling_min`、`effective_min`、`historical_hit_min`、`second_wave_score_threshold` 等指标过滤的数量。
- 自动计划任务安装闭环：新增/完善 `configs/scheduler.json`、`scripts/install_scheduler.ps1`、`scripts/uninstall_scheduler.ps1` 和 `scripts/scheduler_status.ps1`。计划任务包括 `ThemeFlow-PreMarket` 08:50、`ThemeFlow-Intraday` 09:35/09:45/10:00/10:30/11:10/13:05/13:30/14:00/14:30/14:50、`ThemeFlow-PostMarket` 15:40，交易日为周一至周五。
- 计划任务健康显示：GUI 系统状态和运行中心合并 scheduler 配置与 Windows Task Scheduler 实际安装状态，展示 installed/state/last_run/next_run/last_result，避免把“配置存在”误判成“计划任务已安装”。
- 盘中 quote 质量修复延伸：`scripts/intraday.ps1` 使用 `.venv-runtime` Python、`--quote-provider pytdx`、`--batch-size 80`、`--max-workers 8` 和 `--max-codes 0`；`capital_snapshot` 支持多线程批量拉 quote，`TdxLive` 的 pytdx 路径与 Qeyes 连接方式对齐，并在 `mootdx` 空返回时 fallback 到 `pytdx`。
- 工作台/信号中心一致性梳理：确认工作台今日信号、信号中心正式信号和二波筛选是不同视图；应用二波参数不会改写正式信号，而是更新 second-wave active 参数并影响信号中心的“二波筛选”来源。
- 轮动雷达方向确定：在讨论黄金、猪肉、银行等支线反馈后，明确“轮动雷达/支线反馈层”是旁路观察功能，不直接改变正式交易决策；7 月 2 日落地 GUI 轮动页和基础 `rotation_watch`/Market Attention 展示，7 月 3 日继续增强为独立支线分组、盘中轻权重和双层状态卡片。
- 设计沉淀：新增 `docs/discussion/2026-07-02-themeflow-second-wave-iteration-notes.md`，记录系统定位、二波高精度低召回现状、A 股题材/二波共识、主线雷达、二波交易剧本、核心股分层、失败归因和日内节奏方向。
- 验证：围绕二波参数空间、数据准备、并行优化、交易流水、GUI 应用/筛选、信号中心切换、计划任务状态和 quote 配置扩展了 `tests.test_second_wave_backtest`、`tests.test_gui_service`、`tests.test_realtime_capital`、`tests.test_integrations`、`tests.test_scheduler` 等覆盖。

## 2026-07-01 Second Wave Backtest System

- 新增板块二波专项回测闭环：`themeflow.second_wave` 现在包含参数空间、样本构建、数据审计、优化器和回测引擎，专门覆盖 `dormant -> resurrection`、`fake_rebound` 和 `dormant_candidate`。
- 参数空间：所有二波可调参数都有英文变量名、中文标签、默认值、粗搜值、细搜值和 full-grid 审计值；日常 `coarse_to_fine` 默认只搜索核心门槛，避免 GUI 长时间无响应，`full_grid` 仍支持全组合审计并带组合数上限保护。
- 产物：每次运行写入 `reports/backtest/second_wave/second_wave_*`，包含 `second_wave_samples_T3/T5/T10.jsonl`、`second_wave_outcomes_T3/T5/T10.jsonl`、`second_wave_data_audit.json`、`second_wave_candidate_params.jsonl`、`second_wave_recommendation.json`、`second_wave_pareto.json` 和 `second_wave_attribution.md`。
- 数据审计：单独列出缺 outcome、缺行情、缺事件锚点、缺历史有效性、缺筹码冷却、legacy-only 样本，并保留 theme/date/horizon/reason 明细；`weak_price` 不再伪装成正向 `event_reaction` 事件锚点。
- 推荐 profile：输出 `best_second_wave`、`best_precision`、`best_recall`、`best_fake_rebound_filter`、`best_low_drawdown`、`best_balanced`、`best_strict`，并包含回测时间段、horizon、样本数、收益、精确率、召回、假反弹过滤率、回撤和风险标记。
- 策略命名空间：新增 `apply_strategy_profile`，二波参数应用到 `data/parameter_registry/strategies/second_wave`，不会覆盖普通 adaptive 参数。
- CLI/GUI：新增 `second-wave-backtest` 命令、`second_wave_backtest` GUI任务、`/api/second-wave-backtest` 和 `/api/second-wave-apply`；参数回测页面新增“板块二波专项回测”区，可刷新、排序、查看应用卡片、应用参数和应用并生成当前行情筛选预览。
- 验证：`tests.test_second_wave_backtest`、`tests.test_parameter_registry`、`tests.test_gui_service`、`tests.test_adaptive_backtest`、`tests.test_backtest_cli` 共 67 tests OK；二波专项测试从约 114 秒降到约 0.4 秒。

## 2026-06-20 TDX runtime Python and fallback fix

- 背景：用户指出 `pytdx`/`mootdx` 已安装，要求参考 Qeyes 检查是否 ThemeFlow 用错 Python 版本和位置。
- 根因确认：旧脚本硬编码 Hermes Python；该解释器不能导入 `pytdx`/`mootdx`。项目 `.venv-runtime` 已建立，并能导入两个包；脚本已优先使用 `.venv-runtime\Scripts\python.exe`，不存在 venv 时才回退 Hermes。
- Qeyes 对齐：参考 `C:\share\trade\Qeyes\tdx_connection_pool.py`，`pytdx` 正确路径应为 `TdxHq_API.connect(ip, port)` 后调用 `get_security_quotes([(market, code), ...])`，其中深市为 `0`、沪市为 `1`。
- 修复：`TdxLive` 新增 Qeyes 服务器池默认值、`tdx_servers` 配置入口、市场代码映射、`pytdx` 真实连接查询路径；当 `mootdx` 可创建但返回空 quote 时，不再直接失败，而是继续 fallback 到 `pytdx`。
- 诊断增强：`capital-snapshot` 失败原因现在分层显示 `mootdx quote not returned` 与 `pytdx connect/query failed after N server attempts`，并保留逐服务器失败列表，便于区分 Python 缺包、空返回、连接失败和服务器池问题。
- 文档：README 补充运行时 Python 优先级；`legacy_issues.md` 新增 2026-06-20 实时行情遗留条目。
- 验证：新增/扩展 `tests.test_integrations` 覆盖 mootdx 空返回后的 pytdx fallback，以及连接失败时报告全部服务器。相关测试 `tests.test_integrations`、`tests.test_realtime_capital`、`tests.test_doctor_scripts` 均通过。
- 真实探针：`doctor --config configs\themeflow.json` 返回 `ok=true`；`capital-snapshot --codes 000001,600000` 仍为 `available_count=0`，最新原因是 Qeyes 8 个 TDX 服务器均 `connect_false`。因此本轮已修复 Python/适配器逻辑，剩余问题是外部 TDX 网络/服务器池可用性。

## 2026-06-20 Closure Pass: Data Quality, Evidence Drivers, SQLite Store

- 背景：上一轮审计发现运行态仍有几个实用性疏漏：最新 `2026-06-19` 日报可能被坏行情日期污染甚至无法解析，GUI 会读错最新产物；盘中 `intraday_quotes.json` 虽然逐行写了 `mootdx/pytdx not installed`，但首页 quote 汇总只显示 `unknown`；证据详情有 raw 数据但缺少“有效驱动/噪音/反证据”分类；SQLite 仍停留在建表脚手架；运行中心缺少状态库同步入口；系统状态只展示计划任务配置，没有合并实际安装状态。
- 数据质量修复：`GuiDashboardService` 和 `GuiThemeDetailService` 共用最新日报选择器。若 `snapshot_pre_market.json` 不可解析，或 `benchmark_status.expected_latest_date` 大于当前日期后一日，会跳过该日报并回退到最近有效日报，同时在 `latest_daily.skipped_reports` 中记录 `snapshot_unreadable`、`future_expected_latest_date` 等原因。
- quote 可解释性：`quote_status` 新增 `unavailable_count`、`primary_failure_reason` 和按次数排序的 `failure_reasons`。真实场景中若所有报价行都因 `mootdx/pytdx not installed` 不可用，GUI 会直接暴露该原因，不再显示空泛的 `unknown`。
- 证据驱动分类：题材详情中的 persisted evidence 和旧格式 evidence-id fallback 均返回 `driver_class` 与 `driver_effectiveness`。`event_reaction` metrics 新增 `scores_count`、`positive_scores_count`、`max_abnormal_return`，用于区分有效事件驱动、噪音和反证据。
- 回测特征补齐：`prepare_adaptive_backtest_data` 现在可从 `event_reaction.value.scores` 提取 leader code 和 `leader_rs`，并用 `avg_abnormal_return/rs/return-benchmark_return` 补齐原生评分特征，减少真实事件反应样本被误判为 legacy 或 missing feature。
- SQLite 闭环：`SQLiteStore.sync_from_reports()` 会把 reports 下的 `signals.jsonl`、`evidence_details`、`outcomes_*.jsonl`、`human_decisions.jsonl` 同步到 `data\themeflow.db`；新增 CLI `sync-store` 和 GUI 运行中心任务 `sync_store`，产物 `.db` 可下载。
- GUI 能力探针：新增 `/api/version`，返回 `api_version` 和当前后端暴露的任务名，可用于识别 8765 上是否仍是旧 GUI 进程。
- 自动计划状态：系统状态会调用 `scripts\scheduler_status.ps1` 合并 Windows Task Scheduler 的 installed/state/last_run/next_run，并给出 installed/missing/unknown 汇总；脚本缺失或查询失败时 fail-open 为 unknown，不影响核心 dashboard。运行中心和系统状态页面现在都会显示安装状态、任务状态、上次/下次运行时间和上次结果，避免把“配置存在”误读成“计划任务已安装”。
- 验证：新增/扩展 GUI、adaptive backtest、core storage 测试；目标套件 `tests.test_gui_service tests.test_adaptive_backtest tests.test_core tests.test_scheduler tests.test_realtime_capital` 已覆盖自动计划安装状态展示；全量 `unittest discover -s tests` 为 `207 tests OK`；`node --check themeflow\gui\static\app.js` 通过。

## 2026-06-20 LLM 本地密钥、自动复核和结构化账本

- 背景：LLM 路由虽然已配置到 Codex 5.5，但当前 GUI 进程显示 `dry_run`，且 `CODEX_PROXY_BASE_URL/CODEX_PROXY_KEY` 在 Process/User/Machine 环境中均未配置；同时没有 `reports\daily\llm_reviews.jsonl`，说明 LLM 没有实际进入题材复核闭环。
- 配置修复：`themeflow.llm.config_loader` 支持合并进程环境变量和 `configs\llm_secrets.local.json` 本地私有密钥文件，环境变量优先；GUI 配置页新增 `LLM 本地密钥` 区，可写入 Base URL/API Key，但不回显密钥。`.gitignore` 已排除 `configs/llm_secrets.local.json` 和备份文件。
- 复核闭环：`GuiLLMReviewService` 的每条复核新增 `structured` 字段，固定 schema 为 `llm_review_v1`，包含逻辑强度、催化有效性、资金确认、仓位风险、证据缺口、观察触发和人工核对项；题材详情页优先展示结构化摘要，再保留 raw response。
- 自动复核：新增 CLI `llm-auto-review` 和 GUI 运行中心任务 `LLM 自动复核`，自动挑选 P0/P1、复燃/二次发酵和高评分题材；未配置真实 provider 时返回 `provider_not_configured`，`created_count=0`，不写假复核账本。
- 安全边界：没有把 `llm-auto-review` 挂入盘前/盘中自动计划，因为真实 provider 会向外部 LLM 发送题材证据摘要；该任务必须在 GUI/CLI 显式确认后触发，默认自动计划不隐式外发数据。LLM 输出仍保持 `can_trigger_state=false`，不能触发 BUY/P0/P1、状态切换或参数覆盖。
- 验证：新增/扩展 `tests.test_llm_cli`、`tests.test_gui_service`，覆盖本地 secrets、自动复核 fail-closed、结构化账本和 GUI 静态渲染；目标测试 `35 tests OK`，全量 discovery `199 tests OK`，`node --check themeflow/gui/static/app.js` 通过。真实项目未配置 provider 时运行 `llm-auto-review` 返回 `provider_not_configured` 且不写账本；浏览器打开现有 GUI 配置页确认 `LLM 本地密钥` 区可见且控制台无 error。

## 2026-06-19 Adaptive Backtest Quality Gate And Waterfall

- 背景：真实参数回测虽然扫描到 3353 条信号/候选并生成 70 条 T+3 完整 outcome 样本，但推荐组合显示为全 0 或只有旧参数，用户无法判断是没有赚钱信号、数据不完整，还是评分字段缺失。
- 根因：旧格式 2026-06-15 信号缺少 `ranking_score/ranking_features`，`score_window` 首关 `leader_rs/min_breadth` 会把完整 outcome 样本全部过滤；同时系统只用 `complete_samples_count > 0` 判断可回测，没有区分 outcome 完整样本和真正可评分样本，推荐层也没有阻止全 0 候选被展示为“最佳参数”。
- 后端修复：`prepare_adaptive_backtest_data` 新增 `outcome_complete_count`、`feature_complete_count`、`legacy_feature_fallback_count`、`tradable_samples_count`、`usable_samples_count`、`sample_quality_status`、`quality_warnings`、`can_optimize_parameters`；自动 horizon 选择优先采用可优化窗口，只有 outcome 完整但不可评分时返回 `data_quality_blocked`。
- 旧格式兜底：对仍带 `priority` 和 `leader_pool/sector_equal_pool` 的旧 P0/P1/P2 信号补保守基线分数和最低通过 `leader_rs/breadth`，并写入 `feature_quality=legacy`、`legacy_feature_fallback=true`，避免把历史样本误判为全 0；GUI 和审计会显式展示 legacy 数量。
- 参数评分修复：`score_window` 新增 `filter_waterfall`，记录输入、完整 outcome、窗口内、阈值后、最终信号数，以及 `leader_rs`、`breadth`、`effective_score`、`historical_hit_rate`、`chip_cooling`、`priority_watch`、`daily_cap` 等过滤原因。
- 无效推荐保护：`evaluate_parameter_grid` 新增 `optimization_status`、`optimization_blockers`、`optimization_risk_flags`、`scoring_rows_count`、`valid_candidate_count`；当无可评分样本、所有候选无信号或所有候选得分为 0 时，profile `can_apply=false`，GUI 显示“本轮无法产生有效参数推荐”并禁用一键应用。若本轮可评分样本全部来自 legacy 兜底，系统仍输出诊断分和筛选瀑布，但 profile 标记 `legacy_only_scoring_samples` 并禁止一键应用。
- GUI：参数回测页新增可评分样本、特征完整、legacy 兜底、优化状态、质量提示和筛选瀑布展示；应用弹窗入口增加二次保护，不能绕过禁用按钮应用无效推荐。
- 真实验证：运行 `adaptive-backtest-auto --horizon-days 5`，输出 `reports\backtest\adaptive\adaptive_20260619_143946`；T+5 未成熟，T+3 采用；源信号 3353，完整 outcome 70，可评分样本 70，原生特征完整 0，legacy 兜底 70，`optimization_status=valid`，144 个候选中 64 个有效，best_adaptive 分数 0.67068，最终筛出 4 条 P1；筛选瀑布显示 66 条被 `effective_score` 过滤。
- 保护复验：增加 legacy-only 应用保护后重新跑真实回测，最新产物为 `reports\backtest\adaptive\adaptive_20260619_150026`；`optimization_status=valid` 用于保留诊断和筛选瀑布，但 `optimization_risk_flags=["legacy_only_scoring_samples"]`，所有 profile `can_apply=false`。GUI 参数回测页已显示“仅有旧格式兜底样本”，7 个“一键应用”按钮全部禁用，页面无前端错误。
- 验证：新增/扩展 `tests.test_adaptive_backtest`、`tests.test_gui_service` 和 `tests.test_parameter_registry`；目标测试 `47 tests OK`，全量 discovery `195 tests OK`，`node --check themeflow/gui/static/app.js` 通过。后端 registry 也会拒绝 `can_apply=false` 的 profile，不能绕过 GUI 直接应用。后续仍需补全更多原生新格式历史样本和 point-in-time 候选样本，legacy 兜底不能替代长期特征沉淀。

## 2026-06-19 Adaptive Backtest Backend Mismatch Fix

- 现场问题：用户点击参数回测页 `开始回测` 没有确认框、没有运行状态、没有新数据。
- 根因：8765 上运行的是旧 GUI 后端进程；静态 `index.html/app.js` 会按磁盘新文件即时返回，但 Python 后端模块仍停留在旧进程内存中，导致 `/api/tasks` 没有 `adaptive_backtest`，`/api/adaptive-backtest` 返回 404。前端 `runTask()` 找不到任务后直接返回，表现为按钮无反馈。
- 修复：前端新增 `adaptiveBacktestAvailable()`；参数回测页在后端未暴露 `adaptive_backtest` 时显示“任务不可用/请重启 GUI”，按钮点击也会 toast 明确提示，避免静默失败。
- 现场处理：停止旧 8765 GUI 进程并用当前代码重启；验证 `/api/tasks` 已包含 `adaptive_backtest`，`/api/adaptive-backtest` 返回 200。
- 真实验证：通过 GUI 点击 `开始回测 -> 确认运行`，任务 `gui_9fcbcb613eb6` 从运行中变为 `succeeded`，returncode=0，输出 `reports\backtest\adaptive\adaptive_20260619_134119\recommendation.json`、`candidate_params.jsonl`、`adaptive_samples_T3.jsonl`、`data_audit.json`、`source_signals_T3.jsonl`、`outcomes_T3.jsonl`；页面自动刷新到 run `adaptive_20260619_134345`，数据审计显示源信号 3353、outcome 3353、完整样本 70/3353，T+5 未成熟后采用 T+3。
- 验证：新增 `test_static_app_explains_missing_adaptive_backtest_backend`；`tests.test_gui_service` 25 tests OK；`node --check themeflow/gui/static/app.js` OK；浏览器控制台无 error。

## 2026-06-19 Adaptive Backtest GUI Run Status

- 背景：用户点击参数回测页 `开始回测` 后只有短暂 toast，持续状态只在“运行中心”任务列表中可见，导致页面看起来没有反馈。
- 根因：`adaptive_backtest` 已通过 `/api/tasks/run` 启动，`/api/tasks` 也返回 `task_id/status/started_at/finished_at/log_path/artifacts`，但 `refreshTasks()` 只重绘运行中心，`renderAdaptive()` 没有渲染本任务状态。
- 修复：参数回测页新增 `adaptiveRunStatus`，展示排队/运行/成功/失败、任务 ID、开始/结束时间、日志路径、错误信息和可打开/下载产物；任务轮询后同步重绘参数回测页，任务从非成功变为成功时自动刷新最新 recommendation。
- 验证：新增 `test_static_app_renders_adaptive_backtest_task_status`；`tests.test_gui_service` 24 tests OK；`node --check themeflow/gui/static/app.js` OK；全量 `187 tests OK`。

## 2026-06-19 Control Mode And Adaptive Backtest

- 决策：人工复核改为控制模式开关，默认 `full_auto`。信号默认全自动进入展示和执行链路，人工复核保留为标注、覆盖和事后收益归因入口；参数应用仍保持显式一键应用。
- 新增：`themeflow.control.mode.resolve_control_mode`，系统状态 API 返回 `control_mode`，默认 `signal_execution=full_auto`、`review_required_for=[]`、`parameter_apply=review_required`。
- 新增：`themeflow.adaptive` 模块，支持参数组合网格遍历、20/10/5 日窗口评分、adaptive score、风险 penalty、多 profile 推荐和产物落盘。
- 新增：CLI `adaptive-backtest`，输入候选/信号 outcome 样本 JSONL，输出 `recommendation.json` 和 `candidate_params.jsonl`。
- 新增：CLI `apply-adaptive-profile` 和 `apply_adaptive_profile` registry API，可把 `best_adaptive` 等 profile 一键写入 parameter registry 并立即设为 `active/current`。
- GUI：新增“参数回测”页面，读取最新 adaptive recommendation，展示各 profile 的综合/5日/10日/20日分数、风险、参数摘要，并支持一键应用。
- 验证：新增 `tests.test_adaptive_backtest`、`tests.test_control_mode`，扩展 parameter registry 和 GUI service 测试；目标测试通过。
- 收尾：补齐 README、architecture、implementation_path、algorithms、legacy_issues 中的控制模式、自适应回测和一键应用说明；全量测试 `180 tests OK`，`node --check themeflow/gui/static/app.js` 通过。
- 增强：补齐 GUI 参数回测触发按钮和 `adaptive-backtest-auto` 任务。回测前自动扫描正式信号与候选信号，使用 market_root replay forward outcome，生成 `source_signals_T*.jsonl`、`outcomes_T*.jsonl`、`adaptive_samples_T*.jsonl` 和 `data_audit.json`；页面展示数据源、自动补全、horizon 尝试、完整样本和缺口，运行中心可打开/下载回测产物。
- 修复：行情数据中存在损坏未来日期，曾导致全市场 expected_latest_date 被推到 2037 并使 benchmark 全部 stale；MarketDataManifest 和 QeyesReader 已过滤超过当前日期后一日的日期。`adaptive-backtest-auto` 还会在 T+5 样本未成熟时自动尝试 T+3、T+1，并在 `attempted_horizons` 中记录每次完整样本数。真实运行本轮选择 T+3，扫描 3353 条信号/候选，生成 70 条完整样本并产出 recommendation。
- 验证：全量测试 `186 tests OK`，`node --check themeflow/gui/static/app.js` 通过。

## 2026-06-17 LLM all-Codex routing

- 背景：Codex 额度较充足，用户要求把 LLM 各级任务统一配置成 Codex 5.5。
- 配置：`configs\llm_routes.json` 已备份为 `configs\llm_routes.json.bak_20260617_221433`，当前所有任务均路由到 `codex-5.5` provider；provider 使用 OpenAI-compatible adapter，实际请求模型为 `gpt-5.5`，`reasoning_effort=xhigh`。
- 环境：`CODEX_PROXY_BASE_URL` 和 `CODEX_PROXY_KEY` 已写入 Windows 用户环境变量。对当前 Codex 代理，ThemeFlow 需要使用 `https://gaccode.com/codex/v1` 作为 Chat Completions base URL。
- 调试：`https://gaccode.com/codex/chat/completions` 返回 `Stream must be set to true`，而 `/v1/chat/completions` 非流式请求返回 200；`disable_response_storage` 不能作为 Chat Completions payload 参数发送，因此保留在 `codex_runtime` 元数据中，不进入 `extra`。
- 验证：`llm-check --task resurrection_review --prompt ping` 已真实调用 `gpt-5.5` 并返回 `pong`；`configs\llm_routes.json` 通过 JSON 校验。

## 2026-06-17 GUI optional API fallback

- 背景：用户反馈 GUI 页面报错、没有数据。现场验证 `http://127.0.0.1:8765/api/dashboard` 返回 200，但 `/api/llm-config` 和 `/api/system-status` 返回 404，说明 8765 上运行的是旧后端进程，同时浏览器加载到了新版静态 `app.js`。
- 根因：新版前端在 `loadAll()` 中通过 `Promise.all` 同时请求 dashboard、LLM 配置、系统状态、任务和复核队列；任一可选接口 404 会让整个初始化 reject，导致核心 dashboard 数据也不渲染。
- 修复：前端新增 `safeApi(path, fallback)`，保留 `/api/dashboard` 作为核心必需接口，其它扩展接口降级为 fallback，并在页面状态中提示“部分接口不可用，可能需要重启 GUI”。
- 验证：新增回归测试覆盖旧后端缺少可选 API 时 dashboard 仍加载；`node --check themeflow/gui/static/app.js` 通过；全量单测 `169 tests OK`。
- 操作建议：出现该提示时先关闭旧 GUI 进程，并从项目根目录重新运行 `scripts\gui.ps1`，使新版后端路由和新版静态资源一致。

## 2026-06-17 二次发酵闭环与 GUI 证据增强

- 背景：真实 `pre_market.ps1` 首轮运行在有效性历史匹配处超时，原因是约 8.2 万行 `effectiveness_history.jsonl` 对约 6727 个题材逐个全量扫描，复杂度过高。
- 后端：新增 `EffectivenessHistoryIndex`，按 `theme_name`、`event_type`、`concepts` 一次性建索引；dormant 题材只把同题材、同事件类型或同概念候选传给 `DriverEffectivenessEngine.score_driver`，无相似键时走保守先验，避免全量 N*M 扫描。
- 测试：新增索引回归测试，构造 500 条无关历史 + 2 条相关历史，断言打分器只收到 2 条候选；防止后续退回全库扫描。
- GUI 服务：`second_wave` 汇总新增 `event_time`、`news_events`、`price_scores`、`history_samples`，让详情页 overview 直接看到催化新闻标题、事件锚点、涨跌/资金样本和历史相似样本。
- GUI 前端：二次发酵卡片新增“催化新闻”“涨跌与资金样本”“历史相似样本”；任务状态补充 `succeeded/evaluated/ok/partial/state_changed/no_state_change/missing_evidence/blocked_with_missing_evidence` 中文映射。
- 准确性修复：普通 `seedling -> ignition` 的事件后涨跌反应不再被误标为“二次发酵”；二次发酵判断只在 dormant、resurrection、fake_rebound 或存在 effectiveness/chip_cooling/weak_price 等老逻辑证据时显示。
- 准确性修复：题材详情页按 `triggered_at` 选择最新信号，避免旧 intraday 文件因读取顺序覆盖当天 daily 信号，导致当前状态和二次发酵判断错误。
- 真实验证：运行 `scripts\pre_market.ps1` 成功，输出 `signals_count=298`、`candidate_signals_count=367`、`deduped_signals_count=69`、`transitions_count=6727`、`benchmark_code=000905`、`benchmark_ok=true`，耗时约 4 分钟，不再卡死。
- 真实数据检查：当日产物 JSON 可由 Python 严格解析；298 条信号中有 `news=298`、`leader=591`、`relative_strength=296`、`event_reaction=295`、`breadth=257`、`breadth_delta=94`、`weak_price=2`；289 条证据带新闻事件，886 条证据带涨跌/资金样本。
- 真实 GUI 抽样：普通启动样本“英伟达 / 元器件+英伟达概念+鹏鼎控股”返回 `second_wave.stage=none`；dormant 假反弹样本“房产服务 / 上海+一人公司+营商环境”返回 `second_wave.stage=failed_resurgence`，并带 5 条新闻事件。
- 验证：`node --check themeflow/gui/static/app.js` 通过；目标套件 `tests.test_theme_memory_effectiveness tests.test_market_evidence tests.test_gui_service` 通过；全量单测 `165 tests OK`。
- 遗留观察：本轮真实盘前没有出现 `resurrection` 强确认信号，只有 2 条 dormant 被识别为 `fake_rebound`；这不是前端缺失，而是当前真实数据中“老逻辑 + 冷却 + 资金确认 + 历史有效性”同时满足的样本不足。后续应继续观察盘中资金闭环和后续交易日是否触发真正的二次发酵确认。

本文件记录本地开发过程、决策、验证结果和后续迭代线索。

## 2026-06-16 GUI 第一版

- 决策：采用本地 B/S 操作台，不引入 npm 或外部前端依赖，先用 Python 标准库 HTTP server + 静态 HTML/CSS/JS 建立最小可用闭环。
- 范围：今日信号看板、Market Attention、benchmark 状态、quote 可用性、任务按钮、配置编辑、开发日志追加。
- 后端：新增 `themeflow.gui.service` 和 `themeflow.gui.server`。
- 启动：新增 `themeflow gui` CLI 子命令和 `scripts\gui.ps1`。
- 配置：GUI 可读取和保存 `configs\themeflow.json`，保存前自动生成 `.bak` 备份。
- 任务：GUI 只允许白名单任务 `doctor`、`pre_market`、`intraday`、`post_market`，任务日志写入 `reports\gui\tasks`。
- 验证：新增 `tests\test_gui_service.py`，覆盖 dashboard 读取、配置保存、开发日志追加和任务白名单。
- 验证：全量测试 `138 tests OK`；API 冒烟 `GET /api/dashboard` 返回当前项目、1 条信号；浏览器 DOM 验证显示 ThemeFlow 标题、4 个指标、信号队列、配置编辑器和开发日志区域。

## 2026-06-17 GUI 重设计

- 决策：将 GUI 从单页堆叠改为左侧导航的多页面工作台，配置和开发日志移到子页面。
- 新增：运行中心对 `doctor`、`pre_market`、`intraday`、`post_market` 增加用途、时机、产物、风险说明，并在触发程序运行前弹出确认框。
- 新增：系统状态页展示配置路径、数据路径、benchmark、quote 和最新产物状态。
- 新增：题材详情页增加演进时间线，合并 signal、state transition、pool change 和 human decision，用于观察题材从催化到资金确认、状态切换、股池变化和人工判断的路径。
- 验证：新增服务层测试覆盖系统状态、任务确认元数据和题材演进时间线。
- 验证：本地浏览器打开 `http://127.0.0.1:8767`，确认工作台、信号中心、题材详情、运行中心、系统状态、配置、开发日志均可切换；盘中运行和配置保存均会先弹出确认框；题材详情的演进时间线展示 8 个节点；控制台无 error 日志。
- 修复：静态资源服务增加路径边界校验，拒绝 `/../server.py` 这类穿越请求；新增回归测试防止本地 GUI 暴露非 static 文件。
- 验证：使用最新代码重新启动 `http://127.0.0.1:8768`，全量测试 `141 tests OK`；API 冒烟、浏览器回归、题材时间线、运行确认弹窗和静态路径边界均通过。

## 2026-06-17 GUI 后端可信数据增强

- 决策：优先补后端数据契约，而不是只做前端展示；交易信号继续保持稀缺，热门题材雷达单独展示，避免把热门误读成买入。
- 新增：`/api/market-radar` 展示 Market Attention 的 `theme_rank`、资金份额、leading/released/blocked 状态和交易信号映射；当前 API 冒烟返回 1 条可交易 P1，同时返回国防军工、芯片、商业航天、稀缺资源、消费电子等热门题材。
- 新增：题材详情时间线增加北京时间、source path、source id、证据数量、反证据数量、ranking features 和池子变化明细。
- 新增：题材详情证据分组，覆盖催化证据、资金证据、强度证据、扩散证据、卡位证据和反证据。
- 新增：中文股池 enrichment，使用 MarketUniverse 将 leader_pool 和 sector_equal_pool 映射为代码、名称、行业、概念。
- 验证：服务层测试新增热门题材雷达、可信时间线、证据展开和中文股池覆盖；浏览器验证 `http://127.0.0.1:8769` 页面无 error，热门题材雷达、证据分组和中文股池均可见。

## 2026-06-17 GUI 产物与证据明细闭环

- 决策：运行中心不能只显示“任务跑过了”，必须把报告、日志和结构化产物变成人能立即打开、下载和复核的入口；证据展示也不能停留在摘要层，必须能看到 raw detail 来判断可信度。
- 新增：`GuiTaskArtifactService` 聚合当前任务产物和磁盘最新产物，覆盖 `doctor`、`pre_market`、`intraday`、`post_market` 的报告、日志、快照、信号、行情快照和 Telegram dry-run。
- 新增：`/api/download?path=...`，与 `/api/report?path=...` 使用同一项目根目录边界和扩展名白名单，只允许 `.md`、`.log`、`.json`、`.jsonl`。
- 新增：运行中心任务记录展示每个任务产物的 `打开`、`下载`；新增“最新产物”区，即使 GUI 重启后没有内存任务，也能从磁盘最近产物进入报告。
- 新增：题材详情返回 `evidence_details`，每条证据包含 `evidence_id`、证据类型、证据分组、claim、metrics、confidence、来源 signal、支持/反对状态、`raw_payload` 和 `raw_signal`。
- 验证：新增服务层测试覆盖任务产物链接、下载接口、无内存任务时 `/api/tasks` 返回最新产物、题材证据明细 raw 信息。
- 验证：全量测试 `146 tests OK`。
- 验证：本地 GUI `http://127.0.0.1:8770` 页面检查通过；运行中心展示 12 个最新产物且均有 `打开`/`下载`；题材 `story_2420c935ef4c` 的证据页展示 4 条证据明细，raw JSON 包含 `ranking_features`、`leader_pool`、`sector_equal_pool`；浏览器控制台无 error。

## 2026-06-17 GUI 人工复核中心

- 决策：人工复核必须进入 append-only HumanDecision，不能只在页面上标记状态；GUI 和 CLI 共用同一类人工账本，便于后续 outcome 归因。
- 新增：`GuiHumanReviewService`，聚合最新 daily/intraday signals 和所有 `human_decisions.jsonl`，生成待复核队列、P0/P1 负荷、已复核、已确认/已否决和过期未处理统计。
- 新增：`GET /api/review-queue` 返回复核队列和负荷统计；`POST /api/human-decisions` 追加确认、否决、降级、升级、补证据、强制观察等动作。
- 新增：GUI 左侧导航增加“人工复核”页面；信号中心和题材详情增加确认、否决、降级、补证据快捷操作。
- 新增：复核弹窗要求填写理由，可填写操作者、信心、仓位提示和关联证据；提交后刷新复核负荷，并让题材时间线读取最新 human decision。
- 验证：服务层测试新增复核队列和人工决策 API 覆盖。
- 验证：全量测试 `148 tests OK`。

## 2026-06-17 信号候选池与子题材去重修复

- 背景：真实快照中 `6727` 个 transitions 只有 `1` 条信号，排查发现 `34` 个 `seedling -> ignition` 全部属于“稀缺资源”，但代码按 `(theme.name, signal_type, to_state)` 去重，导致铜、铝、小金属、铅锌、矿物制品等子方向被压成一条。
- 决策：不降低 BUY/P1 阈值，不为了数量放水；改为保留子题材结构、输出候选池和诊断，让系统解释“为什么少、少在哪里、哪些被合并”。
- 后端：`Theme` 增加 `concepts`、`industries`、`keywords`、`event_ids`，`themes_and_evidence_from_summary` 从冷启动摘要透传这些元数据。
- 后端：`EvaluationResult` 增加 `signal_candidates`、`theme_diagnostics`、`signal_diagnostics`。所有主题都会生成 evidence 缺口/blocked/状态变化诊断；发生状态变化的信号先进入候选池，再按 `theme_name + subtheme_signature + signal_type + to_state` 去重。
- 后端：同名同子题材仍然合并，避免垃圾重复；同名但行业/概念簇不同会保留为独立候选和独立信号，再交给 rank cap 决定 P1/P4。
- CLI：`evaluate` 快照新增 `signal_candidates`、`signal_diagnostics`、`theme_diagnostics`；`signals.jsonl` 中每条 signal 新增 `concepts`、`industries`、`subtheme_signature`。
- GUI：dashboard API 透传诊断摘要和候选样本；信号中心新增“候选信号池”，展示 emitted/deduped 状态、子题材签名、触发状态、证据和去重原因；工作台待处理提示候选合并、缺证据、blocked、盘中 quote 缺失。
- 验证：新增/更新 `test_evaluator_pipeline.py`、`test_evaluate_attention.py`、`test_gui_service.py`，覆盖子题材去重、候选诊断、CLI 快照输出和 GUI dashboard 输出。
- 验证：完整测试 `152 tests OK`；`node --check themeflow/gui/static/app.js` 通过。
- 真实数据验证：全量 `all_summary_deduped.json` 评估输出 `signals_count=21`、`candidate_signals_count=34`、`deduped_signals_count=13`、`transitions_count=6727`、`benchmark_code=000905`、`benchmark_ok=true`，验证产物写入 `reports/validation/evaluate_signal_diagnostics_2026-06-17.json` 和 `reports/validation/signals_signal_diagnostics_2026-06-17.jsonl`。
- 当前诊断：全量市场中 `missing_evidence_themes_count=6498`，其中 `missing_evidence_unblocked_count=1443`、`blocked_with_missing_evidence_count=5055`、`blocked_themes_count=5250`；下一轮应继续修复实时 quote 可用性、breadth 解释和 resurrection 的 effectiveness/chip_cooling 覆盖。

## 2026-06-17 自动计划、显示名和证据链增强

- 决策：按“后端证据先行、GUI 只渲染”的原则实现，不通过降低 BUY 阈值增加信号数量。
- 新增：`configs\scheduler.json` 定义盘前、盘中、盘后自动计划；新增 `scripts\install_scheduler.ps1`、`scripts\uninstall_scheduler.ps1`、`scripts\scheduler_status.ps1` 管理 Windows 计划任务。
- 新增：`themeflow.scheduler.windows_tasks` 负责加载调度配置和生成任务规格，GUI 系统状态和运行中心读取同一份配置。
- 新增：`themeflow.evaluator.naming` 统一生成 `subtheme_signature` 和 `display_name`，正式信号、候选信号、报告、Telegram dry-run 和 GUI 均优先显示“大板块 / 小板块”。
- 新增：`Signal` 增加 `display_name` 和 `evidence_details`；`EvaluationPipeline` 将 linked Evidence 原样落到正式信号和候选信号。
- 新增：`themeflow.evaluator.event_resolver` 通过 `event_ids/event_times` 回查 `info_root` 下 raw/signals/rss/telegram 消息，向 news evidence 回填事件标题、摘要、来源、时间和 source path。
- GUI：候选状态、生命周期状态、Market Attention 状态、benchmark/quote、任务状态、复核动作中文化；证据详情可展开事件来源和涨跌/资金表。
- 验证：新增 `tests\test_scheduler.py`，并扩展 evaluator、evaluate CLI、GUI service 测试覆盖自动计划、显示名、事件标题回填、证据详情落盘。
- 验证：完整测试 `158 tests OK`；`node --check themeflow/gui/static/app.js` 通过；PowerShell parser 检查 3 个 scheduler 脚本通过。
- 真实数据验证：运行 `scripts\pre_market.ps1`，输出 `signals_count=21`、`candidate_signals_count=34`、`deduped_signals_count=13`、`transitions_count=6727`、`benchmark_code=000001`、`benchmark_ok=true`；首条信号显示 `稀缺资源 / 小金属+铜+铜价`，news evidence 展示 Financial_Express 事件标题，leader evidence 展示 `001257`、`601958` 等代码的区间涨跌、基准涨跌、超额和成交额。
- 浏览器验证：`http://127.0.0.1:8772` 工作台显示中文状态和 display_name；运行中心展示自动计划；系统状态展示 `ThemeFlow-PreMarket/Intraday/PostMarket`；题材详情证据 tab 展示事件来源和涨跌与资金证据，控制台无 error。

## 2026-06-17 自动计划实际注册验证

- 操作：执行 `scripts\install_scheduler.ps1`，已向 Windows Task Scheduler 注册 `ThemeFlow-PreMarket`、`ThemeFlow-Intraday`、`ThemeFlow-PostMarket`。
- 验证：提权执行 `scripts\scheduler_status.ps1` 返回 3 个任务均为 `installed=true`、`state=Ready`；下次运行时间分别为 2026-06-18 08:50、10:30、15:40。
- 说明：普通权限查询计划任务可能返回 `installed=false`，原因是当前任务由提权上下文注册；实际状态以提权查询结果为准。

## 2026-06-17 分级 LLM GUI 与非触发复核闭环

- 决策：LLM 作为一等功能接入 GUI，但严格保持非触发边界。LLM 可以解释状态、挑战证据、复核二次发酵、给人工核对清单和股池建议；不能直接触发 BUY/P0/P1、状态切换或参数覆盖。
- 后端：`GuiSystemStatusService` 接入 `summarize_llm_config`，系统状态返回 `llm` 摘要，包含 config path、provider/model、任务路由、configured/dry-run、缺失环境变量和 `llm_can_trigger_state`。
- 后端：`GuiTaskRegistry` 增加白名单任务 `llm_check`，运行 `themeflow.cli llm-check --routes-config configs\llm_routes.json --task resurrection_review --prompt ping`，产物写入 `reports\gui\llm_check_latest.json`，运行中心 artifact 可打开/下载。
- 后端：新增 `GuiLLMReviewService` 和 `/api/llm-review`，根据题材详情构造压缩 prompt，调用 LLM router 后追加写入 `reports\daily\llm_reviews.jsonl`；每条 review 包含 `review_id`、`task`、`source_signal_id`、`prompt_summary`、`response`、`can_trigger_state=false`。
- 后端：`GuiThemeDetailService` 读取所有 `llm_reviews.jsonl` 并按 `theme_id` 回填到题材详情，作为和 signal/state/human decision 并列的解释账本视图。
- 前端：系统状态页展示 LLM 分级路由和 provider 状态；配置页摘要展示 `llm_routes`、`llm_status` 和非触发边界；配置页新增 `configs\llm_routes.json` 独立 JSON 编辑器和保存确认；运行中心出现 `LLM 连通性检查` 卡片。
- 前端：题材详情概览新增 LLM 复核区。普通题材提供 `状态解释`；`dormant`、`resurrection`、`fake_rebound` 或二次发酵阶段不为 none 的题材额外提供 `复燃复核`。历史 LLM 复核以可展开卡片展示，dry-run 响应会截断长 prompt，避免页面被大段 JSON 淹没。
- 验证：新增/扩展 `tests\test_llm_cli.py`、`tests\test_doctor_scripts.py`、`tests\test_gui_service.py`，覆盖 LLM 配置摘要、doctor LLM adapter、GUI task registry、system status、`/api/llm-config` 读写备份、`/api/llm-review` 写账本和主题详情回读。
- 验证：`node --check themeflow/gui/static/app.js` 通过；目标套件 `tests.test_gui_service tests.test_llm_cli tests.test_doctor_scripts` 通过；全量 discovery `168 tests OK`。
- 浏览器验证：临时启动 `http://127.0.0.1:8766`，确认运行中心显示 `LLM 连通性检查`，系统状态列出 Codex/Claude/Gemini provider 和缺失环境变量，配置页展示 LLM 路由路径/状态和 LLM 路由 JSON 编辑器，题材详情显示 `LLM 复核` 和 `状态解释` 按钮。验证后已停止临时服务。
- 遗留：真实 provider 环境变量尚未配置，当前生产运行仍主要是 dry-run；后续需要在小样本上验证真实模型延迟、成本、输出结构稳定性，并把 LLM 复核建议与 HumanDecision/outcome 做收益归因。

## 2026-07-07 题材二波大规模诊断回测

- 回测：完成 5 个正式 `second-wave-backtest` 窗口，覆盖全窗口、五月、六月、集中窗口和过渡窗口；全部只跑 `T+3/T+5`，未跑 `T+10`。
- 性能：每轮 `11664` 个参数组合，使用 `process / max_workers=10 / chunksize=128`，单轮约 2-3 分钟完成。
- 数据：非交易日污染和 outcome 股票池覆盖问题修复后，全窗口完整样本 `1022/1036`，集中窗口 `868/874` 且 `quality_warnings=[]`。
- 结论：最稳定候选参数为 `f62162a83efa`，在 6 月窗口和集中窗口同为最优，交叉到其他窗口无风险标记；但属于高精度低召回，真实交易数偏少，不建议直接应用为正式 active profile。
- 关键修正：明确 `selected_count` 是 `T+3/T+5` 退出场景数，`trade_count` 才是真实交易数；集中窗口 `selected_count=14` 实际只对应 `trade_count=5`。
- 分析：交易数约束提高后，收益和精确率明显下降；主要漏判原因是 `event_breadth`（事件广度）、`chip_cooling`（筹码冷却）、`second_wave_score`（二波分数）、`effective_score`（历史有效分）和 `max_second_wave_per_day`（每日二波上限）。
- 文档：新增 `docs/analysis/2026-07-07-second-wave-large-scale-diagnostic.md`，记录窗口结果、稳定参数、交易流水、Top50 重叠、漏判归因和是否具备全面回测条件。


