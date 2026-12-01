# ThemeFlow Cycle V4.1 交付审阅 & 系统根本性认知问题联合讨论包（给 Claude Code）

- **日期**: 2026-11-27
- **发起**: Gemini + 用户共同确认范围
- **目标**: 请 Claude Code 完成两件事：
  1. **Part A（已开发待 Review）**：审阅 Gemini 已实现的 **Cycle V4.1 核心纯正股与板块中军提纯引擎**（完整代码、单测 46/46、缓存 20 CSI + 740 ZYGC 已就绪，**尚未覆盖线上看板**）；
  2. **Part B（联合架构讨论）**：围绕用户已确认的 **6 项系统根本性与认知问题**（注：已按用户意见排除新闻来源占比与研报看多偏误两项），对齐修改优先级、量化口径与回测验收标准，形成下一轮（V4.2）实施方案。

---

## Part A：Cycle V4.1 核心中军提纯交付审阅清单

- **设计规格书**：[docs/2026-11-27-cycle-v41-leader-purity-design.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v41-leader-purity-design.md)
- **完整交付与 26 赛道 2026-11-26 实盘对比表**：[docs/2026-11-27-cycle-v41-leader-purity-handoff.md](file:///C:/share/trade/themeflow/docs/2026-11-27-cycle-v41-leader-purity-handoff.md)

### A.1 核心改动总览
1. **单一配置源** [configs/track_purity_anchors.json](file:///C:/share/trade/themeflow/configs/track_purity_anchors.json)：26 条主题/自选赛道（7 自选 + 19 非自选 `CORE_HIGH_PURITY_CHAINS`）的 20 条中证官方指数映射、核验后 A 股核心白名单/黑名单、主营业务正/负向关键词及四因子参数。
2. **离线纯度与缓存模块** [themeflow/cycle/purity.py](file:///C:/share/trade/themeflow/themeflow/cycle/purity.py)：
   - `sync_csi_constituents`（已同步 20/20 中证指数权重至 `data/cycle/csi_cons/*.json`）；
   - `sync_zygc_cache`（已同步 740/740 优先核心股多期东财主营构成至 `data/cycle/zygc_cache.json`，按法定披露期 `available_date <= as_of_date` 做 PIT 过滤，支持北交所 `920*` 前缀）；
   - `TrackPurityResolver` + `is_st_or_delisting_name` + Playbook 漂移检测。
3. **四层提纯引擎落地**：[models.py](file:///C:/share/trade/themeflow/themeflow/cycle/models.py)、[universe.py](file:///C:/share/trade/themeflow/themeflow/cycle/universe.py)、[market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py)、[engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py)、[radar_service.py](file:///C:/share/trade/themeflow/themeflow/cycle/radar_service.py)、[cycle_cli.py](file:///C:/share/trade/themeflow/themeflow/cycle_cli.py)：
   - **Layer 2**：Pre-Pass 全市场与标准行业收益汇总 + 向量化严格滞后（`< t`）120D 市场中性留一法超额相关性 $\rho_{\text{self}}$ vs $\rho_{\text{home}}$，拦截原主业支配的擦边大票；
   - **Layer 3**：升级 `_member_mask`（保持旧 4 参数签名向后兼容 V4 D7，纯度模式下按滞后有效主题市值截断并净化 `EW`/`turnover_share`/`breadth60`/`F10`）；中军评选加入 ST 硬剔除、负相关硬底线（$\rho_{\text{self}} \ge 0.15$）、流动性分级与四因子综合分（有效市值 35% + 20D成交额 25% + $\rho_{\text{self}}$ 25% + 纯度/指数锚 15%）；
   - **边界修复**：`mcap_ff` 10 日前向填充修复盘中超前 benchmark 日或临时停牌导致展示 `mcap_yi=0` 的问题；
   - **PIT 回测隔离**：`engine.run_backtest_pit` 显式传 `as_of_date=start_date, is_backtest=True`，禁止将 2026 中证指数权重或未来年份主营构成带入历史回测。
4. **前端透明化**：[gui/static/app.js](file:///C:/share/trade/themeflow/themeflow/gui/static/app.js#L3201-L3225)（`:8765`）与 [opportunity_gui/static/app.js](file:///C:/share/trade/themeflow/themeflow/opportunity_gui/static/app.js#L350-L398)（`:8766`）新增纯度/指数权重、板块相关性 $\rho$、来源锚与被拦截擦边大票展示。
5. **自动化验证**：[tests/test_cycle_v41_purity.py](file:///C:/share/trade/themeflow/tests/test_cycle_v41_purity.py)（7 项新单测），全套 Cycle 单测 **46/46 PASSED**，Opportunity GUI 集成 **20/20 PASSED**，JS 语法与状态测试 **7/7 PASSED**。

### A.2 请 Claude Code 重点 Review 的 4 个点
1. [market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L34-L72) `_rolling_corr_lagged` 与 `_rank_leaders_at_day` 是否存在任何 PIT 边界泄漏或极端停牌/小池退化风险。
2. [universe.py](file:///C:/share/trade/themeflow/themeflow/cycle/universe.py#L165-L345) 与 [purity.py](file:///C:/share/trade/themeflow/themeflow/cycle/purity.py) 在 `is_backtest=True` 时，静态 `core_whitelist` 仍保留用于锚定种子，是否需要在多年 OOS 回测中进一步收紧（例如回测关闭 `core_whitelist` 仅留 `exclude_blacklist` + Layer 2 动态相关检验）。
3. [configs/track_purity_anchors.json](file:///C:/share/trade/themeflow/configs/track_purity_anchors.json) 26 条赛道白/黑名单与关键词在 2026-11-26 实盘对比中的代表性（完整对比见 handoff 文档第 3 节）。
4. 确认无误后，是否直接随 16:25 盘后任务（或手动 `cycle_cli run-daily`）切换生效。

---

## Part B：系统 6 项根本性与认知问题深度诊断（V4.2 联合讨论议题）

以下 6 项问题均基于代码审查 + **2026-11-26 真实生产数据** 实测确认，且已按用户指示剔除非问题项（新闻源构成与研报看多偏误）。

---

### 问题 1（P0）：科技成长股的 CapEx 方向写反，且 F10 等权中位数与龙头盈利严重撕裂
- **代码位置**：[state_v4.py](file:///C:/share/trade/themeflow/themeflow/cycle/state_v4.py#L81-L109)、[f10_gauge.py](file:///C:/share/trade/themeflow/themeflow/cycle/f10_gauge.py#L413-L449)
- **真实数据实证（2026-11-26）**：
  1. **CapEx 方向对成长股彻底倒置**：`f10_endorsement()` 与 `v3_overheat()` 未区分 `archetype`，对全部赛道统一执行「CapEx $\le -10\%$ 加分（供给收缩）、CapEx $\ge +25\%$ 扣分并触发供给见顶预警」：
     - **`光通信` (`secular`, CapEx `+30.4%`)** 因 AI 算力爆发扩产，被系统记为 **B 层恶化项** 并推向 `supply_top` 过热预警；
     - **`人工智能` (`-12.0%`)、`创新药` (`-11.5%`)、`算力租赁` (`-13.6%`)、`IT设备` (`-13.4%`)、`软件服务` (`-16.1%`)** 等 5 条成长赛道反而因 **CapEx 收缩** 被系统当成“供给侧出清利好”加分！
  2. **全池等权中位数被尾部亏损小票绑架（41 / 110 赛道严重撕裂）**：
     - `软件服务`：全池等权中位数 **-15.8%** vs Top-5 中军利润 **+68.9%**（差 85pct）；
     - `IT设备`：全池 **-0.4%** vs Top-5 中军 **+97.5%**（差 98pct）；
     - `互联网`：全池 **+1.3%** vs Top-5 中军 **+100.4%**（差 99pct）；
     - `算力租赁`：全池 **+0.9%** vs Top-5 中军 **+78.5%**（差 78pct）；
     - `通信设备`：全池 **+8.8%** vs Top-5 中军 **+79.5%**（差 71pct）；
     - `人工智能`：全池中位数 **-7.0%、亏损率 35.7%**，被判 `低谷出清背书`（寒武纪/中际旭创/海光业绩暴增被尾部亏损小票淹没）。
  3. **金融与 Biotech 会计口径错配**：`银行` 无毛利率概念（`gm_chg` 恒 0），`证券` 毛利率变动无业务意义，`创新药` 商业化前看管线/研发而非制造业 CapEx 与净利润 YoY。
- **建议整改方向（待与 Claude 对齐）**：
  - CapEx 规则按 `archetype` 分治：`CYCLICAL` 逆向看供给（收缩加分、暴增预警）；`SECULAR` 正向看景气扩产（扩产加速加分、剧烈收缩预警，且不触发 `supply_top`）；金融行业（银行/保险/证券/多元金融）跳过毛利率与制造 CapEx 评判。
  - `F10Gauge` 引入 **双口径**：① **行业整体法**（加总营收/加总归母净利/加总毛利算同比与毛利率变动，代表行业真实利润池）；② **Top-5 核心中军中位数**（提前捕捉赢家通吃型反转）；同时保留 `profit_diff` 衡量景气扩散广度。

---

### 问题 2（P0）：拥挤度 `crowd_pct_3y` 用原始成交额占比，把“市值扩容”误判为“交易过热”
- **代码位置**：[market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L854-L856)、[market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L975-L977)
- **核心数学缺陷**：
  $$\text{成交额占比} = \text{流通市值占比} \times \frac{\text{板块换手率}}{\text{全市场换手率}}$$
  原始 `turnover_share_pct` 混杂了「市值长大/新股 IPO 扩容」与「交易过热」。基本面景气驱动市值从全市场 1% 涨到 3% 时，即使换手率完全正常，成交额占比也会永久停在 3 年 85%~95% 分位，进而卡死 `position_gate` 并误触过热预警。
- **真实数据实证（2026-11-26，跌到地板却被判“高拥挤”）**：
  - `塑料`：`px_pct_3y = 0%`（地板）、`rs120 = -19.4%`，但 `crowd_pct_3y = 79%` → 被拦；
  - `专用机械`：`px_pct_3y = 9%`、`rs120 = -37.6%`，但 `crowd_pct_3y = 73%` → 被拦；
  - `机械基件`：`px_pct_3y = 30%`、`rs120 = -24.2%`，但 `crowd_pct_3y = 92%` → 被拦；
  - `元器件`：`px_pct_3y = 37%`、`rs120 = -34.0%`，但 `crowd_pct_3y = 85%` → 被拦；
  - `光通信 / PCB概念`：`rs120 = -35%`，但 `crowd_pct_3y = 81%~83%` → 被拦。
- **建议整改方向（待与 Claude 对齐）**：
  - 将拥挤度核心口径改为 **相对换手率倍数（`rel_turnover = 板块成交额占比 / 板块流通市值占比`）** 的历史分位（`rel_crowd_pct_3y`），完全剥离市值膨胀与成分扩容干扰；原 `turnover_share_pct` 退为辅助展示字段。

---

### 问题 3（P0）：E1 证据层未区分“行业供需反转”与“个股杂毛/串台/涨后媒体复盘”
- **代码位置**：[evidence.py](file:///C:/share/trade/themeflow/themeflow/cycle/evidence.py#L208-L235)、[evidence.py](file:///C:/share/trade/themeflow/themeflow/cycle/evidence.py#L337-L340)
- **真实数据实证（2026-11-26 当天实测触发 `bull_corroborated` 的案例）**：
  - **`乳制品`（`persist=True, heat_ratio=2.25`）**：核心利好竟是 *“新希望乳业接入千问办公（AI 降本叙事）”*，而同期行业真正大事是利空（*“2027年禁用‘零添加’标签，渠道库存承压”*）；
  - **`特种钢`（`persist=True, heat_ratio=2.34`）**：利好竟是 *“永兴材料 1-2 亿小额回购”*，同期行业真大事是利空（*“韩国对华镀锌冷轧钢反倾销五年终裁”*）；
  - **`鸡肉`（`persist=True, heat_ratio=1.56`）**：触发“利好”竟是 *“全国生猪价格环比涨 1.4%”*（生猪新闻跨赛道串台）；
  - **`食品`**：触发事件包含 *“\*ST春天摘帽”* 等与行业周期毫无关系的个股事件。
  - 同时，板块大涨后媒体扎堆复盘点评会推高 `heat_ratio` 且此时 `market_acceptance` 天然为 `accept`，容易把“涨后追热点”与“预期先行反转”混淆。
- **建议整改方向（待与 Claude 对齐）**：
  - 将 `company_event` 细化或降权：个股回购、摘帽、小额股权激励、跨界接入 AI 等不构成行业级景气反转事件（要求 `min_events` 中至少包含 $\ge 2$ 条非 `company_event` 的行业/政策/业绩类事件，或对 `company_event` 设数量上限与题材噪音过滤）。
  - 区分**前瞻催化**与**涨后复盘**：在信号文本或事件归类中过滤“掀起涨停潮/板块大涨/概念股拉升”等纯盘面复盘型快讯，不计入 E1 基本面预期事件。

---

### 问题 4（P1）：`px_pct_3y` 存在“牛市失明 + 3 年滑窗错觉”，且缺失估值与机构筹码锚
- **代码位置**：[market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L969-L971)、[state_v4.py](file:///C:/share/trade/themeflow/themeflow/cycle/state_v4.py#L56-L65)
- **核心认知问题**：
  1. **绝对价格分位导致牛市失明**：`px_pct_3y` 算的是绝对价格分位，不是相对全市场位置。在市场整体抬升阶段，即使显著滞涨的周期板块（如 2026-11-26 的 `铅锌 rs120=-29.2%`、`稀土永磁 -12.4%`、`铝 -10.8%`、`铜 -10.1%`、`农药化肥 -10.2%`），因跟随大盘名义上涨，绝对 `px_pct_3y` 站上 `57%~63%`，全部被 `cyclical <= 50%` 一刀切拦在反转门外。
  2. **3 年窗口短于 A 股完整行业周期（5~7 年）**：2021 年顶 → 2024 年底的行业到 2026 年底已将主跌段滑出 3 年窗口，导致仍在历史大底半山腰的行业被误判为 80%+ 高位。
  3. **零估值（PB/PE 分位）与零公募筹码锚（超/低配）**：只看价格无法分辨“盈利崩塌的高 PE 价值陷阱”与“PB 10 年低位 + 机构极致低配的高赔率底”。
- **建议整改方向（待与 Claude 对齐）**：
  - `position_gate` 升级为 **相对位置分位（`cap_lead_idx / bm_cap_lead_idx` 的 5 年分位）为主、绝对位置为辅**；
  - 接入 **行业整体法 PB/PE 5~10 年分位**（可用本地 F10 净资产/净利润 + 市值算出，无需外网）以及 **公募基金季报重仓股超低配分位**（本地 `akshare` 已有 `fund_report_stock_cninfo`）。

---

### 问题 5（P1）：全市场基准 `bm_cap_lead_idx` 重复计权污染 + 历史回测 `member_codes` 未来截面泄漏
- **代码位置**：[market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L862-L872)、[engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py#L334) & [engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py#L923)
- **真实数据实证**：
  1. **基准重复计权**：Pass 2 对全部 110 条赛道（85 互斥标准行业 + 26 重叠概念/自选赛道）直接等权平均，实测 `国电南瑞` 在基准中被重复计算 **5 次**，`寒武纪 / 工业富联 / 立讯精密 / 恒瑞医药 / 海康威视 / 中国核电 / 京东方A / 深南电路` 各被重复计算 **4 次**，导致基准向 TMT/电力倾斜，扭曲全部赛道的 `RS20/RS60` 与 `market_acceptance`。
  2. **回测/Warm-up 未来截面泄漏**：`ms_track["member_codes"]` 仅保存了最后一个评估日（`member[:, last_eval_t]`）的成分池，但在 `run_daily` 历史 warm-up（[engine.py:334](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py#L334)）与 `run_backtest_pit`（[engine.py:923](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py#L923)）中，对 2019–2026 每一个历史评估日 `hd` 都传入该 2026 截面列表去算 `F10` 与 `E1`，引入幸存/未来成分偏差。
- **建议整改方向（待与 Claude 对齐）**：
  - `bm_cap_lead_ret` / `bm_ew_ret` **仅由互斥标准行业（`source_kind == "industry"`）合成**（当无 `industry` 类型如单元测试单赛道时自动回退全部赛道）。
  - `MarketStructureEngine` 按 `eval_indices` 输出每个评估日 `t` 当日对应的 `member_codes_by_t[t]`，历史 warm-up 与 `run_backtest_pit` 严格按当日 `hd` 取当日 PIT 成分池。

---

### 问题 6（P2）：三处规则悖论与架构割裂（`spread` 强者卡死、词簇串台、双新闻引擎与高频缺口）
1. **“越强越难晋级”的 `spread` 悖论**（[state_v4.py](file:///C:/share/trade/themeflow/themeflow/cycle/state_v4.py#L273-L281)）：
   - 晋级 `反转确认` 要求 `families > entry_families` 或 `categories > entry_categories`。若极强反转赛道首周就 4 家族、4 类别全满，反而因无法再严格大于 4 被卡死在 `反转预期` 直至 12 周超时踢出。
   - **修复**：改为「较进入时扩散 **OR** 已达到高覆盖门槛（如 `families >= 3 and categories >= 3` 且连续 2 周市场认可）」。
2. **细分赛道新闻大串台**（[universe.py](file:///C:/share/trade/themeflow/themeflow/cycle/universe.py#L157-L160) + `F:\share\trade_data\info\sector_clusters.json`）：
   - `_aliases_for` 把整个 cluster 的大词注入每个子成员，实测 `半导体`、`存储芯片`、`先进封装` 三条赛道完全共享 10 个大词（含 4,535 条 `半导体`、3,535 条 `芯片`），`液冷服务` 吃进全量 `数据中心/服务器`，`鸡肉` 吃进 `猪肉` 信号，细分赛道丧失独立画像。
   - **修复**：细分概念链（`source_kind == "chain"`）只保留**专属细分同义词**，禁止反向继承父级大行业 cluster 词簇。
3. **两套新闻引擎“精神分裂” + 高频行业硬数据覆盖仅 10.9%**：
   - V4 状态机主线用 `evidence.py`（严格去重 + `rel=2`），但 `expectation_rung (L0~L4)` 仍由旧的 [leading_info.py](file:///C:/share/trade/themeflow/themeflow/cycle/leading_info.py#L89-L91) 算出（不过滤 `rel=2`、不去重、单条关键词命中即跳 L3），而 `rung` 又反过来影响 `state_v4.py` 的 `spread`、`overheat` 和 `second_accel`。
   - [cycle_indicators.json](file:///C:/share/trade/themeflow/configs/cycle_indicators.json) 仅覆盖 **12 / 110 赛道（10.9%）**，其余 98 条无行业价/量/排产硬数据。
   - **修复**：用 `evidence.py` 的统一去重事件流派生 `L0~L4` 阶梯（淘汰 `leading_info` 的重复扫描与口径漂移）；并基于 `akshare` 现有免费接口分批将高频期货/现货/宏观指标扩展至 30~40 条核心赛道（碳酸锂、多晶硅、焦煤/铁矿、PTA/甲醇/纯碱、原油/成品油、面板/存储现货价等）。

---

## Part C：建议协作推进节奏

| 阶段 | 内容 | 目标与验证门槛 |
|---|---|---|
| **Step 1（当前）** | Claude Code Review **Part A（Cycle V4.1 中军提纯）** | 确认代码、PIT 与 26 赛道中军名单无误后生效（16:25 盘后或手动 `run-daily`） |
| **Step 2（V4.2-A 快速纠偏）** | 一次性修完 **零外部依赖的 5 处逻辑硬伤**：① `secular` CapEx 方向修正 + 金融会计隔离；② 相对换手率拥挤度；③ 互斥标准行业基准 `bm_cap_lead_idx` + `member_codes_by_t` 回测 PIT；④ `spread` 强者卡死悖论；⑤ 取消概念链反向继承 `sector_clusters` 大词 | 全套单测 + 2019–2026 OOS 回测对比验证收益与胜率变化 |
| **Step 3（V4.2-B 深度升级）** | ① F10 升级为「行业整体法 + Top-5 中军盈利」；② E1 剔除个股杂毛与涨后复盘快讯；③ 位置门槛升级为「5 年相对位置 + PB/PE 历史分位」；④ 统一 `evidence.py` 与 `expectation_rung` 口径 | 2026 实盘抽查 + 历史回测对照 |
| **Step 4（V4.3 机构护城河）** | ① 接入公募季报重仓股（`fund_report_stock_cninfo`）计算行业机构超低配；② 高频行业景气指标从 12 条扩充至 30~40 条核心赛道 | 对标买方完整行业反转研究框架 |
