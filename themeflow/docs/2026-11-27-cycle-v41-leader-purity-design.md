# ThemeFlow Cycle V4.1：核心纯正股与板块中军提纯设计文档

- **日期**: 2026-11-27
- **版本**: `v4.1-leader-purity`
- **适用范围**: `themeflow/cycle/`（L1 全市场 110+ 赛道雷达 & L2 自选赛道深度追踪）
- **开发方**: Gemini（完成后交由 Claude Code Review）
- **约束红线**: 严格只修改 `C:\share\trade\themeflow\`，绝不触碰外部目录（`F:\share\trade_data\`、`Qeyes/`、`hyty/`、`trade_hub/`、`reports` Junction 等）；不输出个股买卖点/止损价；保持 100% 离线引擎计算与 PIT（无未来函数）合规。

---

## 1. 背景与根因诊断

### 1.1 生产暴露问题
在原有 V3 线上快照及 V4 重构代码中，主题概念链与自选赛道的“核心中军”严重失真，大量跨界巨无霸（业务擦边占比不足 1%~5%）霸占 Top-5 中军与 `CAP_LEAD` 指数：
- **商业航天（V3 快照）**: `中国电信 (5634亿)`、`立讯精密 (3158亿)`、`中国船舶 (2265亿)`、`中国联通 (1443亿)`、`中航沈飞 (1312亿)`——全员擦边巨无霸，纯商业航天/卫星中军无一上榜。
- **20 条 L1 细分概念链（V4 未治理，零 `core_codes` / 零纯度过滤）**:
  - `液冷服务`: `工业富联 / 美的集团 / 中际旭创 / 立讯精密 / 格力电器`（无英维克/申菱环境/高澜股份）
  - `存储芯片`: `海康威视 / 北方华创 / 中芯国际 / 中微公司 / 深南电路`（无澜起/兆易/江波龙/佰维）
  - `锂矿`: `比亚迪 / 洛阳钼业 / 盐湖股份 / 藏格矿业 / 亿纬锂能`（下游买锂车企与电池厂挤掉天齐/赣锋/中矿）
  - `工业母机`: `格力电器 / 汇川技术 / 上海电气 / 豪迈科技 / 中国西电`（空调巨头当工业母机第一中军）
  - `稀土永磁`: 混入 `中国铝业 / 赤峰黄金 / 领益智造`
  - `可控核变`: 混入 `中油资本 (多元金融 909亿)`
  - `光通信`: 混入 `海康威视 / 京东方A`
  - `算力租赁`: 混入 `中国电信 / 中国联通`
  - `减速器`: `蓝思科技 (36概念) / 上海电气 / 领益智造 (27概念) / 大族激光 (37概念)` 霸占前四
- **V4 D7 方案（7 条 `watched` 赛道）自身残留三大结构缺陷**:
  1. `core_inds` 同行业过滤挡不住同大类跨界巨头：`商业航天` 外部池依然放进 `中航沈飞 (航空)` 与 `中兴通讯 (通信设备)`；一旦把头号真中军 `中国卫通 (电信运营)` 补进 `core_codes`，`core_inds` 新增 `电信运营` 又会把 `中国电信/联通` 放回成分池。
  2. Playbook `core_codes` 覆盖不全或错配：`商业航天` 仅 8 股且漏掉 `中国卫通/中科星图/航天电器/北方导航/华测导航/北斗星通`；`AI电力缺口，自建电厂` 将 `宁德时代/长江电力/中国核电/中国广核` 写死进核心导致与传统 `电力` 重合；`物理AI` 混入 `歌尔股份` 却漏掉 `三花智控/拓普集团`。
  3. `_member_mask` 按总流通市值截断非核心池（取前 K 大），导致概念池中市值最大的擦边巨无霸被优先保留，持续污染 `EW`、换手率占比与 `F10` 中位数。

---

## 2. 行业方法论与四层提纯架构

遵循 A 股机构研究、中证/国证主题指数编制与基本面量化实践，严格解耦 **核心纯正池（Core Pool）** 与 **板块中军（Capacity Leaders）**，并对 **标准行业（`industry`）** 与 **主题概念/自选赛道（`chain` / `watched`）** 分治。

### 2.1 分治原则
- **标准行业（~85 条，`source_kind == "industry"`）**: 申万/通达信标准行业已按主营营收 $\ge 50\%$ 划分，天然纯度高。保留滞后流通市值排序与 V4 D7 向后兼容行为，新增 **ST / 退市硬剔除**（从 `stock_names` 识别 `ST`/`*ST`/`退`）。
- **主题概念链（19 条非自选 `chain`）+ 自选赛道（7 条 `watched`）**: 启用 **四层提纯与多因子中军评分模型（`has_purity_model = True`）**。

### 2.2 Layer 1：三源融合纯度基座（配置与离线缓存）
单一配置源：[configs/track_purity_anchors.json](file:///C:/share/trade/themeflow/configs/track_purity_anchors.json)。网络同步仅发生在显式 CLI 命令 `python -m themeflow.cycle_cli sync-purity`，核心引擎 100% 读本地缓存：

1. **官方中证主题指数成分股与权重（`data/cycle/csi_cons/{index_code}.json`）**
   - 通过 `ak.index_stock_cons_weight_csindex` 同步 21 条中证官方主题指数（含 `932720 商业航天`、`931594 卫星产业`、`932580 存储芯片臻选`、`932666 PCB`、`931723 光通信`、`931688 中证算力`、`931071 人工智能`、`H30590/932438 机器人`、`931440/931152 创新药`、`931750 CXO`、`930598 稀土产业`、`931866 中证机床`、`931994 电网设备主题`、`931855 通用航空`、`931845 生猪产业`、`930718/932536 航运`、`930642 中证核电`、`932092 数据中心`）。
   - **PIT 回测隔离**：历史回测模式（`is_backtest=True`）下，默认不使用 2026 年最新中证指数截面成分去回看 2019–2025 年（防止指数编制的未来成分泄漏），回测仅依赖 PIT 财报主营构成 + Layer 2 严格滞后 120D 相关性验真。
2. **东财定期报告主营业务构成（`data/cycle/zygc_cache.json`）**
   - 通过 `ak.stock_zygc_em` 批量缓存所有主题/自选候选股的历史多期「按产品/按行业」主营收入比例与利润比例。
   - **严格 PIT 可见日期映射**：
     - `YYYY-03-31` → `YYYY-05-01`
     - `YYYY-06-30` → `YYYY-09-01`
     - `YYYY-09-30` → `YYYY-11-01`
     - `YYYY-12-31` → `(YYYY+1)-05-01`
   - 仅读取 `available_date <= as_of_date` 的最新一期报告；按赛道配置的 `business_keywords` 与 `exclude_business_keywords` 计算 `zygc_purity` $\in [0, 1]$（同分类类型下取命中的营收占比与利润占比最大值，避免重复累加“按行业”和“按产品”两套口径）。
3. **白名单/黑名单与 Playbook 漂移审计**
   - `core_whitelist` 补齐中证未覆盖的新兴细分核心（如 `液冷服务`、`铜缆连接`、`先进封装`、`锂矿`、`可控核变`、`AI电力缺口，自建电厂`）以及 Playbook 遗漏的标杆（如 `商业航天` 补齐 `601698 中国卫通` 等）。
   - `exclude_blacklist` 显式剔除行业错配巨头（如 `AI电力缺口` 剔除传统水核火电与电池巨头；`创新药` 剥离纯 CXO）。
   - 自动产出 `playbook_drift_warnings`（提示 L2 Playbook 漏掉的中证 Top-10 核心股）。

### 2.3 Layer 2：120D 市场中性超额相关性归属验真（PIT 严格滞后）
针对每条开启 `has_purity_model` 的赛道，在 [market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py) 中向量化计算严格截至 `t-1` 日的 120 日滚动指标（零前视泄漏）：
1. **基准纯正锚收益** $r_{\text{anchor},-i,t}$：由赛道 `anchor_core_codes`（白名单 + 中证 Top-12 非黑名单 + Playbook 非黑名单，且排除高错配标的）构造等权日收益；计算某只锚内股自身时采用 **Leave-One-Out（留一法）** 扣除其自身贡献，防止自相关虚高。
2. **市场中性超额相关性**：
   $$\rho_{\text{self},i,t} = \text{Corr}_{120d}\bigl(r_{i} - r_{\text{mkt}},\ r_{\text{anchor},-i} - r_{\text{mkt}}\bigr)\Big|_{t-1}$$
   $$\rho_{\text{home},i,t} = \text{Corr}_{120d}\bigl(r_{i} - r_{\text{mkt}},\ r_{\text{home\_ind}(i),-i} - r_{\text{mkt}}\bigr)\Big|_{t-1}$$
   $$\Delta\rho_{i,t} = \rho_{\text{self},i,t} - \rho_{\text{home},i,t}$$
   其中 $r_{\text{home\_ind}(i)}$ 为该股在 `big_table.csv` 所属标准行业的等权收益（同样留一法）。
3. **擦边股动态拦截规则（`min_corr_obs >= 45` 生效）**：
   - 非核心白名单股满足以下任一条件即标记为 **Peripheral（擦边）**，禁止进入中军且在核心池截断中剔除：
     1. $\rho_{\text{self}} < 0.25$（与纯正板块走势基本无关）；
     2. $\rho_{\text{home}} > 0.35$ 且 $\Delta\rho < -0.15$（明显由自身原标准行业定价）。
   - 核心锚内股保护机制：若某只白名单/Playbook 股同时满足 `zygc_purity < 0.15`（或无财报佐证且非纯白名单）且 $\rho_{\text{self}} < 0.15$ 且 $\Delta\rho < -0.25$，同样降级拦截；否则正常保留并暴露真实 $\rho_{\text{self}}$ 供排分。
   - 最小池容安全垫：若过滤后有效样本不足 5 只，按 $\rho_{\text{self}}$ 与静态纯度降序补足至 5 只，绝不空池。

### 2.4 Layer 3：纯化成分池与四因子中军评分公式
1. **成分池截断（`_member_mask` 升级，向后兼容）**：
   - 保留原有 4 参数签名，新增可选关键字参数 `purity_scores` 与 `peripheral_mask`。
   - 对开启纯度模型的赛道，剔除 `peripheral_mask` 股票后，非核心候选股按 **有效主题市值**（$\text{LagFloatMCap} \times \text{static\_purity}$）截断至 `max_codes`（默认 50），彻底终结“市值越大的擦边票越优先留池”的倒挂。
   - 净化后的 `member_codes` 同步作用于 `EW`、`turnover_share`、`breadth60` 与上游 `F10Gauge`。
2. **板块中军（Top-5）硬门槛与四因子横截面打分**：
   - **硬门槛**：非 ST/退市 + 非 Peripheral + 流动性底线（流通市值 $\ge 50$ 亿或池内前 60%，20D 日均成交额 $\ge 1.5$ 亿或池内前 50%；若满足者不足 `k_lead` 则平滑回退至非 ST 非 Peripheral 池）。
   - **四因子横截面秩百分位综合分（0~100）**：
     $$\text{LeaderScore}_{i,t} = 100 \times \Bigl(0.35 \cdot \text{PctRank}(\text{EffMCap}_{i,t-1}) + 0.25 \cdot \text{PctRank}(\text{Amt20}_{i,t-1}) + 0.25 \cdot \text{PctRank}(\rho_{\text{self},i,t}) + 0.15 \cdot \text{PctRank}(\text{PurityAnchor}_{i})\Bigr)$$
     其中 $\text{EffMCap}_{i,t-1} = \text{FloatMCap}_{i,t-1} \times \max(0.05, \text{static\_purity}_i)$。
   - **日频 `cap_lead_idx` 与最终展示 `_build_leader_details` 完全同源**：每日均使用滞后一期（`t-1`）的 `LeaderScore` 选出 Top-`k_lead`（5 只）合成 `lead_ret`，确保回测与前端中军完全一致。

### 2.5 Layer 4：可解释性字段与 UI 呈现
- 每只 `core_leaders` 条目新增向后兼容字段：
  - `purity_pct`: 财报主营占比（%）或静态纯度估值
  - `zygc_pct`: 财报主营构成精确匹配占比（%，无数据时 `null`）
  - `csi_weight_pct`: 中证官方指数权重（%，非成分股为 `null`）
  - `corr_self`: 120D 市场中性板块超额相关性
  - `corr_home`: 120D 市场中性原行业超额相关性
  - `leader_score`: 中军综合评分（0~100）
  - `purity_tag`: 简洁来源标签（如 `CSI+财报`、`CSI锚`、`财报纯正`、`核心白名单`、`行业龙头`）
- 每条赛道新增 `purity_summary`：`mode`（`purity_v41` / `standard_industry`）、`raw_pool_count`、`purified_count`、`blocked_mega_caps`（被拦截的前 3 大市值擦边票名称，如 `["中国电信", "立讯精密", "中国船舶"]`）。
- `:8765` L1 雷达与 `:8766` L2 行业驾驶舱同步展示纯度/相关性/来源标签，方便人工一眼核验。

---

## 3. 涉及文件清单

| 类型 | 文件路径 | 变更内容 |
|---|---|---|
| 新增配置 | `configs/track_purity_anchors.json` | 26 条主题/自选赛道的中证指数映射、核心白名单、黑名单、主营关键词与算法参数 |
| 新增模块 | `themeflow/cycle/purity.py` | 配置加载、`sync_csi_constituents`、`sync_zygc_cache`（PIT）、`TrackPurityResolver`、Playbook 漂移审计 |
| 修改模型 | `themeflow/cycle/models.py` | `TrackDefinition` 增加纯度元数据可选字段（向后兼容） |
| 修改宇宙 | `themeflow/cycle/universe.py` | 接入 `TrackPurityResolver`，为 `watched` 与 `CORE_HIGH_PURITY_CHAINS` 注入三源纯度、中证池与黑名单剔除 |
| 修改结构引擎 | `themeflow/cycle/market_structure.py` | 新增行业等权基准预计算、向量化 120D 留一法超额相关性（PIT）、升级 `_member_mask`、四因子中军评分与 ST 剔除 |
| 修改编排与 CLI | `themeflow/cycle/engine.py`, `themeflow/cycle_cli.py` | 增加 `sync-purity` 子命令；透出 `purity_summary` 与 `playbook_drift_warnings`；更新日报中军表格 |
| 修改前端 | `themeflow/gui/static/app.js`, `themeflow/opportunity_gui/static/app.js` | L1 雷达与 L2 驾驶舱展示中军纯度、相关性与来源锚标签 |
| 新增测试 | `tests/test_cycle_v41_purity.py` | 单元测试覆盖：PIT 主营可见期、黑名单/ST 剔除、留一法相关性踢出擦边巨无霸、有效市值评分、回测 PIT 隔离、旧单测零回归 |
| 交付文档 | `docs/2026-11-27-cycle-v41-leader-purity-handoff.md` | 开发完成后的实盘前后对比清单、回测检验结果与 Claude Code Review 核查表 |
