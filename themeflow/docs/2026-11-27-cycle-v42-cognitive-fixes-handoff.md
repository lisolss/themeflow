# ThemeFlow Cycle V4.2 系统性/认知性缺陷整改交接文档（供 Claude Code 合并 Review V4.1 + V4.2）

- **日期**：2026-11-27
- **实施方**：Antigravity
- **审核方**：Claude Code
- **关联前置文档**：
  - 根因诊断与讨论稿：`docs/2026-11-27-cycle-v41-review-and-cognitive-audit.md`（用户已确认原清单 `1.1` 与 `1.2` **不是问题**，其余 **6 项均为必须立即整改的真实根本性问题**）
  - V4.1 中军提纯交接稿：`docs/2026-11-27-cycle-v41-leader-purity-handoff.md`
  - V4.1 设计方案：`docs/2026-11-27-cycle-v41-leader-purity-design.md`
- **边界声明**：
  - 所有改动严格限定在 `C:\share\trade\themeflow\` 内，未修改 `F:\share\trade_data\`、`Qeyes`、`f10/`、`hyty/`、`trade_hub/`、`trade_research_mcp/` 或 `themeflow\reports` 软链接。
  - **未运行 `cycle_cli run-daily`**，线上看板 `data/cycle/l1_radar_latest.json`、`l2_watched_latest.json`、`track_states.json` 与 `forward_log` 保持原状，待 Claude Code 完成 V4.1 + V4.2 联合 Review 后再决定是否重刷与 reseed。
  - 已完成全部离线只读数据缓存同步：`data/cycle/f10_native_cache_v4.json`（含 PIT BVPS）、`data/cycle/hf/futures/*.csv`（20 个主力期货）、`data/cycle/fund_holdings_cache.json`（12 个季度公募持仓，2023Q4–2026Q3），并通过 `2026-11-26` 全市场只读干跑脚本获取了逐赛道实证对比。

---

## 一、6 项核心整改清单与实现映射

| # | 确认的认知/系统性缺陷 | 核心整改方案 | 涉及文件 |
| --- | --- | --- | --- |
| **1** | **成长股 CapEx 方向颠倒 + 金融/生物医药财务会计误用** | 1) `f10_endorsement` 按 `archetype` 分治：`SECULAR` 扩产 `>= +20%` 为正向需求验证、`<= -15%` 为放缓警示；`CYCLICAL` 收缩 `<= -10%` 为供给去化、`>= +25%` 为扩产过快。<br>2) `v3_overheat` 的 `supply_top`（产能扩张过热）严格限定仅对 `CYCLICAL` 且 `capex_applicable=True` 生效，彻底禁止误伤成长主线。<br>3) `f10_gauge.py` 显式隔离 `FINANCIAL_TRACKS`（`银行/保险/证券/多元金融`，`gm_applicable=False, capex_applicable=False`）与 `BIOTECH_TRACKS`（`创新药/生物制药/减肥药`，`capex_applicable=False`）。 | `themeflow/cycle/f10_gauge.py`<br>`themeflow/cycle/state_v4.py` |
| **2** | **F10 等权中位数被尾部亏损微盘股扭曲 + 缺估值水位** | 1) `F10Gauge._compile_single_quarter` 与原生缓存（`v42sq1`）保存可比基数对（`rev_c/p`, `gp_c/p`, `np_c/p`, `cap_c/p`）以及严格 PIT 的 `bvps`（优先 `indicators.csv` `每股净资产`，2016–2025 历史缺失时由 `balance.csv` `归母权益 / 实收资本` 无缝回填）。<br>2) `evaluate_sector(..., leader_codes, track_name, archetype)` 同时产出 **行业整体法**（`agg_np_yoy`, `agg_rev_yoy`, `agg_gm_change`, `agg_capex_yoy`）与 **核心中军前5法**（`leader_median_np_yoy`, `leader_agg_np_yoy`, `leader_median_rev_yoy`, `leader_median_gm_change`）。<br>3) `f10_role` 与 `f10_endorsement` 优先采信整体法/中军法；若中军高增而整体净利润仍大幅下滑（如 `软件服务` K型分化），精确归类为 `EARLY_STABILIZING` 而非误判 `HIGH_REALIZATION_WARNING`。 | `themeflow/cycle/f10_gauge.py`<br>`themeflow/cycle/state_v4.py`<br>`themeflow/cycle/engine.py` |
| **3** | **成交额绝对占比在市值扩张期虚报拥挤 + 3年绝对价格门禁在牛市盲区/估值失明 + 底部放量误报过热** | 1) **市值调整相对换手拥挤度**：`MarketStructureEngine` 计算 `mcap_share_20d = sec_mcap_20d / mkt_mcap_20d` 与 `rel_turnover_20d = share_20d / mcap_share_20d`，以其 3Y 分位 `rel_crowd_pct_3y` 取代裸成交额占比作为主 `crowd_pct_3y`（同时保留 `raw_crowd_pct_3y`、`rel_turnover_ratio`、`mcap_share_pct` 供对比）。<br>2) **冰冷成交强度保护**：当 `rel_turnover_ratio < 0.80`（换手强度低于全市场均值 80%，如 `白酒 0.287x`），有效拥挤度封顶 `min(crowd, 0.50)`，不再因自身极冷历史窄区间波动而被误判拥挤。<br>3) **5年相对位置 + 5年 PIT PB 估值**：新增 `rel_px_pct_5y`（中军指数 / 行业中军基准的 1250D 分位）与全市场 PIT `pb_median / pb_pct_5y`（未复权日均价 `amount/volume` ÷ PIT `bvps`，`avail <= dates[t]`，1250D 分位）。`position_gate` 启用相对 5Y 位置与 PB 估值护栏（`pb_pct >= 0.85` 禁止进入反转，`<= 0.25` 给予 `+0.05` 相对位置宽容）。<br>4) **底部过热底线**：`certainty_overheat` 增加 `not_at_bottom` 保护（`px >= 0.40 or rel_px >= 0.45`），杜绝 0%–10% 绝对底部的放量换手（如 `塑料`、`专用机械`）被误报为“高位过热”。 | `themeflow/cycle/market_structure.py`<br>`themeflow/cycle/state_v4.py`<br>`themeflow/cycle/engine.py` |
| **4** | **基准重复计入重叠主题池 + 历史预热/回测使用最新成分股的前视泄漏** | 1) **互斥标准行业基准**：Pass 2 构建 `bm_cap_lead_idx` 与 `bm_ew_idx` 时，严格限定仅聚合 `source_kind == "industry"` 的 84 个互斥标准行业（当标准行业不足 5 个时才回退全池兼容合成单测），消除 26 条科技/AI/主题链对横截面基准的重复加权。<br>2) **逐评估日 PIT 成分与中军**：Pass 1 为每个 `eval_indices` 记录严格时点 `member_codes_by_t[t]` 与 `leader_codes_by_t[t]`；`engine.py` 的历史预热、当日评估与 `run_backtest_pit` 全部按 `t_idx` 取当日 PIT 成分与当日 PIT 中军喂给 `F10Gauge` 与 `step_track`，消除未来成分泄漏。 | `themeflow/cycle/market_structure.py`<br>`themeflow/cycle/engine.py` |
| **5** | **E1 公司杂音/盘面复盘自循环 + `expectation_rung` 脑裂 + `spread` 死锁 + 细分链别名污染** | 1) **E1 两级噪声过滤**：跨分类拦截公司治理与 AI 蹭概念 PR 噪声（`撤销退市风险警示/摘帽/回购股份/股权激励/员工持股/接入千问/接入DeepSeek` 等）及纯盘面复盘无基本面催化新闻（`掀起涨停潮/概念股拉升/龙虎榜/股票交易异常波动` 等，若含 `涨价/订单/排产/业绩/政策` 等真实基本面词则保留）。<br>2) **行业实质底线**：`_corroboration` 新增 `min_industry_events = 2`（至少 2 条非纯个股的 `景气/政策/业绩` 独立事件）。<br>3) **统一预期阶梯**：新增 `derive_unified_rung(e1, f10, belief_persistent, hf_up)`，在 `v4_glue.step_track` 注入 `e1["unified_rung"]`，取代 `leading_info.py` 独立扫描 `relevance >= 1` 导致的 E1/E3 脑裂。<br>4) **修复 `spread` 死锁悖论**：`state_v4.py` 中 `EARLY_INFLECTION -> EXPECTATION_EXPANSION` 允许已达饱和广度（`cur_fams >= 3 and cur_cats >= 3`）的强反转赛道正常晋级，不再反过来卡死最强信号。<br>5) **细分链别名隔离**：`universe.py` 新增 20 条 `CHAIN_SPECIFIC_ALIASES`，禁止 `source_kind == "chain"` 从 `sector_clusters.json` 继承宽泛父行业标签（如 `存储芯片/先进封装` 不再继承 `半导体/芯片`，`液冷服务` 不再继承 `服务器/铜缆`）。 | `themeflow/cycle/evidence.py`<br>`themeflow/cycle/universe.py`<br>`themeflow/cycle/v4_glue.py`<br>`themeflow/cycle/state_v4.py` |
| **6** | **高频商品覆盖极窄（仅 6 个）+ 缺失机构仓位/筹码结构维度** | 1) **高频期货扩容至 20 个主力合约**：`configs/cycle_indicators.json` 从 6 个扩至 20 个经实盘验证的新浪连续主力期货（`LH0, JD0, RB0, HC0, CU0, AL0, ZN0, NI0, AU0, LC0, FG0, SA0, TA0, L0, RU0, SC0, JM0, SP0, MA0, EC0`），单赛道无重复映射，覆盖 **23 条**周期/资源/化工/农牧/航运赛道（连同 2 条宏观月度指标共 22 条全部同步成功，0 报错）。<br>2) **新增 PIT 公募机构持仓筹码维度（当前仅展示与审计，暂未接入状态机判断）**：新增 `themeflow/cycle/positioning.py`（`sync_fund_holdings_cache` + 离线 `FundPositioningGauge`），基于巨潮公募季报重仓股（`ak.fund_report_stock_cninfo`），严格按法定披露窗口（季末后 15 交易日：`04-25 / 07-25 / 10-25 / 次年 01-25`）过滤 PIT 可见性，计算赛道公募仓位占比 `fund_weight_pct`、环比变动 `fund_weight_qoq_pct`、超低配倍数 `fund_overweight_ratio`（公募仓位 ÷ 流通市值占比）、3 年仓位分位 `fund_pct_3y` 及筹码标签（`机构极致低配 / 机构低配 / 机构标配 / 机构重仓拥挤`）。**注：本维度目前作为看板与前瞻审计展示字段输出，不参与 `position_gate` / `certainty_overheat` / `step_track` 状态转移决策**。<br>3) CLI 新增 `sync-positioning` 与 `sync-hf`；前端 `:8765` 与 `:8766` 同步展示相对 5Y 位置、PB 估值分位、相对换手倍数、整体/中军 F10 及公募机构超低配定位。 | `configs/cycle_indicators.json`<br>`themeflow/cycle/positioning.py`<br>`themeflow/cycle/engine.py`<br>`themeflow/cycle/v4_glue.py`<br>`themeflow/cycle_cli.py`<br>`themeflow/gui/static/app.js`<br>`themeflow/opportunity_gui/static/app.js` |

---

## 二、未触碰项确认（按用户明确指示保留）

- **原诊断 1.1（TG/RSS 信息源权重）与 1.2（券商研报结构性看多占比）**：用户已明确裁定这两项**不属于需要修改的问题**，本次 V4.2 **未改动** `report` 来源家族资格、未改动 TG/RSS 家族权重，也未更改 `corroboration` 的 `min_families=2` 与 `min_categories=2` 原始框架。
- **V4.1 纯度引擎零回退**：全部 V4.1 资产（`track_purity_anchors.json`, `purity.py`, 20 个中证指数缓存, 740 只优先股 ZYGC 缓存）保持完好并全部通过回归测试。

---

## 三、2026-11-26 全市场只读实盘干跑实证（不覆盖线上文件）

运行只读审计脚本验证 110 条赛道（5,246 只股票，2025-07-01 至 2026-11-26 周度状态演进，**未写入任何线上生产 JSON/MD**）：

- **缓存与性能**：`f10_native_cache_v4.json` 首次冷构建完成后，热加载 **5,561 只股票三表 + PIT BVPS 仅需 1.4 秒**；全市场 `MarketStructureEngine` 耗时 68.4 秒。
- **数据覆盖率**：
  - 互斥标准行业基准：`benchmark_mode = standard_industries_only`（**84 条**标准行业，0 条概念/自选重复计入）；
  - PIT 5 年 PB 估值覆盖：**110 / 110** 条赛道；
  - PIT 公募机构持仓（12 个季度，2023Q4–2026Q3）覆盖：**110 / 110** 条赛道；
  - 高频期货 + 宏观指标：**22 / 22** 全部最新至 `2026-11-26`，覆盖 **23 条**赛道；
  - E1 噪声过滤拦截：**1,576 条**（`company_noise = 1,245` + `tape_recap = 331`）。

### 3.1 重点赛道整改前后实证对照

#### (1) F10 整体法/中军法 + CapEx 分治 + 金融隔离

| 赛道 | 类型 | F10 等权中位净利 YoY | **V4.2 行业整体净利 YoY** | **V4.2 中军前5净利 YoY** | **整体 CapEx YoY** | **F10 角色与 B 层背书** | **V3 Supply-Top 过热误报** |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `光通信` | secular | +78.8% | **+93.6%** | **+158.1%** | +35.5% | `业绩明牌高增` · 得分 **+4**（含 `成长扩产CapEx+36%`、`中军与整体盈利同增`） | **已消除**（`oh_v3=[]`） |
| `人工智能` | secular | +33.6% | **+71.0%** | **+61.2%** | +68.6% | `业绩明牌高增` · 得分 **+3**（含 `成长扩产CapEx+69%`） | **已消除**（`oh_v3=[]`） |
| `IT设备` | secular | +2.9%（尾部拖累） | **+35.5%** | **+41.9%** | +160.6% | `业绩明牌高增` · 得分 **+3**（纠正等权失真） | **已消除** |
| `创新药` | secular | +6.5%（研发亏损拖累） | **+72.5%** | **+88.3%** | `None`（隔离） | `业绩明牌高增` · 得分 **+4**（纠正等权失真） | **已消除** |
| `软件服务` | secular | -12.6% | **-81.9%** | **+51.7%** | +22.0% | **`基本面边际改善`**（精准识别 K 型分化，不误报明牌高增） | **已消除** |
| `银行` | defensive | +2.5% | +3.7% | +4.3% | **`None`（隔离）** | `基本面平稳` · `aggGM=None, aggCapEx=None` | 无 |
| `证券` | cyclical | -36.9% | -19.8% | -21.4% | **`None`（隔离）** | `低谷出清背书` · `aggGM=None, aggCapEx=None` | 无 |

#### (2) 相对 5Y 位置 + PIT PB 估值 + 相对换手拥挤 + 公募持仓筹码

| 赛道 | 位置门禁 | 绝 3Y 位 | **相对 5Y 位** | **PIT PB (5Y分位)** | 裸拥挤 -> **相对拥挤 (换手倍)** | **公募机构持仓定位 (2026Q3)** | 核验结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `光通信` | False | 68% | **87%** | 5.32 (**75.8%**) | 83% -> **96% (3.32x)** | **机构重仓拥挤 (7.05x, 仓位 17.80%, 3Y 100%)** | 精准识别拥挤与明牌 |
| `PCB概念` | False | 60% | **82%** | 4.45 (**75.8%**) | 86% -> **100% (3.11x)** | **机构重仓拥挤 (3.45x, 仓位 5.76%, 3Y 92%)** | 精准识别拥挤 |
| `半导体` | False | 68% | **91%** | 3.81 (20.1%) | 90% -> **97% (2.46x)** | **机构重仓拥挤 (4.36x, 仓位 24.16%, 3Y 100%)** | 精准识别拥挤 |
| `白酒` | **True** | 15% | **18%** | **2.26 (3.8%)** | 50% -> 75% (**0.29x 冰冷保护**) | **机构极致低配 (仓位 3.07%, 3Y 17%)** | **解封低位冰冷赛道** |
| `化工原料` | **True** | 11% | **1%** | **1.86 (11.6%)** | 40% -> **31% (1.09x)** | **机构极致低配 (0.54x, 仓位 1.48%, 3Y 25%)** | 赔率与筹码高度吻合 |
| `猪肉` | **True** | 8% | **18%** | **1.84 (6.1%)** | 42% -> **35% (0.57x)** | 机构标配 (0.98x, 3Y 50%) | 低位门禁畅通 |
| `塑料` | False | **0%** | **0%** | **2.05 (16.7%)** | 79% -> 91% (2.25x) | **机构极致低配 (0.26x, 0.09%)** | **已移出过热预警**（底部放量不再误报过热） |
| `专用机械` | False | **9%** | **0%** | **2.47 (13.6%)** | 73% -> 91% (2.21x) | 机构标配 (1.01x) | **已移出过热预警** |

#### (3) E1 噪声过滤 + 别名隔离 + 过热榜净变化

- **过热榜净化**：通过增加“非底部护栏”，过热预警榜从初步干跑的 **20 条收敛至 14 条**，剔除了 `塑料`（0%底）、`专用机械`（9%底）、`元器件`（37%位）等低位放量板块，保留真正高位/高拥挤板块（`港口/CXO概念/人工智能/通信设备/工业母机/光通信/半导体/先进封装/玻璃/电器仪表/PCB概念/减速器/装修装饰/石油加工`）。
- **细分链别名隔离**：
  - `存储芯片`：`['存储芯片', '存储', 'DRAM', 'NAND', 'HBM', '闪存', '内存', '存储模组']`（不再继承 `半导体/芯片/先进封装/大基金`）
  - `先进封装`：`['先进封装', 'CoWoS', 'Chiplet', '封测', '半导体封测', '2.5D封装', '3D封装']`
  - `液冷服务`：`['液冷服务', '液冷', '液冷服务器', '浸没式液冷', '冷板式液冷', '数据中心液冷']`（不再继承 `服务器/铜缆`）
- **预期阶梯收敛**：如 `乳制品` 与 `特种钢` 在旧 `leading_info` 均被虚高评为 `L3_order_forecast`，经统一 `derive_unified_rung` 后均准确回落至 `L2_channel_price`，与 E1/F10 证据完全一致。

---

## 四、测试与代码检查汇总

| 检查项 | 命令 / 范围 | 结果 |
| --- | --- | --- |
| Python 语法编译 | `py_compile` 全部 9 个改动/新增周期模块 | **PASS** |
| 全量 Cycle + Opportunity 单测 | `pytest tests/test_cycle_v2.py test_cycle_v4.py test_cycle_v4_p1.py test_cycle_v4_p2.py test_cycle_v41_purity.py test_cycle_v42_cognitive.py test_opportunity_gui.py` | **67 / 67 PASSED** (4.38s) |
| 新增 V4.2 专项单测 | `tests/test_cycle_v42_cognitive.py`（9 项独立测试覆盖全部 6 大缺陷 + 4 项实盘打磨边界） | **9 / 9 PASSED** |
| 前端 JS 语法检查 | `node --check themeflow/gui/static/app.js` & `opportunity_gui/static/app.js` | **PASS** |
| 前端状态单测 | `node tests/test_gui_state.js` | **7 / 7 PASSED** |
| 数据缓存同步 | `sync-hf` (20 期货 + 2 宏观) & `sync-positioning --quarters 12` (2023Q4–2026Q3) | **100% 成功（0 报错）** |

---

## 五、建议 Claude Code 重点 Review 项

1. **PIT 严密性复核**：
   - `f10_gauge.py`：`balance.csv` 回填 `bvps` 的 `avail` 日期（沿用 `_norm_ann_date` 法定最晚披露保护）及 `market_structure.py` `bisect_left(dates, av_d)` 构造 `pb_mat` 时是否杜绝前视。
   - `positioning.py`：季报 `quarter_available_date`（`04-25 / 07-25 / 10-25 / 次年 01-25`）与 `evaluate_track` 过滤边界。
   - `engine.py`：`member_codes_by_t[t_idx]` 与 `leader_codes_by_t[t_idx]` 在历史预热与 `run_backtest_pit` 中的逐日隔离。
2. **状态机参数与门禁边界复核**：
   - `state_v4.py::position_gate` 的 5Y 相对位置上限（周期 `0.55+0.05` / 成长 `0.68+0.05`）、PB 护栏（`>= 0.85` 阻断、`<= 0.25` 宽容）及 `rel_turnover < 0.80` 冰冷拥挤封顶是否合理。
   - `state_v4.py::certainty_overheat` 的非底部护栏（`px >= 0.40 or rel_px >= 0.45`）是否兼顾防止低位误报与及时预警高位拥挤。
   - `state_v4.py` 是否需要在上线后把 `v4_glue.py::STATE_SCHEMA` 从 `cycle_track_states_v4p1` 升级为 `cycle_track_states_v4p2` 以触发一次干净的线上状态重算（当前保持 `cycle_track_states_v4p1` 未动，避免未经 Review 意外重置线上状态）。
3. **上线执行建议（待 Review 通过后）**：
   - 若确认无异议，可把 `STATE_SCHEMA` 升至 `cycle_track_states_v4p2` 后执行一次 `python -m themeflow.cycle_cli run-daily --reseed --no-llm` 刷新线上 L1/L2 看板并重启 `:8765 / :8766`。
