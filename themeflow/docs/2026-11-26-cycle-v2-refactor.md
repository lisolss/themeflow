# ThemeFlow V2 重构技术归档报告（预期先行与证伪剔除版）

**日期**: 2026-11-26  
**作用域**: 仅限 `C:\share\trade\themeflow\`（`Qeyes/`、`f10/`、`hyty/`、`trade_hub/`、`trade_research_mcp/` 零修改）  
**战法定位**: 纯中长线（2周~3个月）**行业周期反转早期发现、反转后持续性跟踪、反转证伪剔除**。系统刻意**不输出个股技术面买卖点、目标价或止损位**。

---

## 一、重构前诊断发现（实证根因）

1. **题材颗粒度失控与无效状态机 (`data/state/themes_current.json`)**:
   - 高频电报关键词共现 + `storyline.py` 克隆膨胀，导致 `themes_current.json` 同时积压 **6,727 个题材**（`divergence: 3146`, `seedling: 1724`, `dormant: 1062`, `fading: 568`, `main_wave: 134`, `ignition: 43`），实质仅源自 425 个名称的碎片化拼接。
2. **Opportunity 自选追踪“松鼠症” (`watch_registry.json` & `pending_verifications.json`)**:
   - 7 个活跃自选行业 100% 长期卡死在 `accumulating_evidence`；
   - `pending_verifications.json` 积压 **3,490+ 条**未完成假设（历史累计 **18,043 条**，仅 **1 条** `completed`）；
   - `人工智能`（`2026-10-25`/`10-26`）与 `电力`（`2026-08-14`）Telegram 增量水位线严重滞后，且 30 分钟抓电报任务直接驱动 LLM 分析，极易被短期噪声拖拽。
3. **科创板 `688*` 行情盲区（核心数据缺口发现）**:
   - 实查 `F:\share\trade_data\market\d\` 含 **0 只** `688*` 科创板股票；
   - `F:\share\trade_data\f10\price\` 中 `688*` 日线停留在 `2026-05-06`。若不补全，`半导体`、`创新药`、`人工智能`、`物理AI`、`商业航天` 等含科创权重赛道的核心中军与宽度统计必然失真。
4. **F10 时滞认知偏差**:
   - 行业周期真正在底部反转时，F10 单季财报往往仍在同比亏损或大幅负增长；到 F10 财报高增长明牌时，市场预期与拥挤度往往已在高位接近兑现。因此 F10 必须从“单一进场门槛”重构为**双面锚**。

---

## 二、核心架构设计与 108 周 PIT 回测验证

### 2.1 双层架构：L1 全市场标准雷达 (`:8765`) + L2 自选深度驾驶舱 (`:8766`)

- **L1 标准化赛道池 (`themeflow/cycle/universe.py`)**: 收敛至 **110 个标准产业赛道**（申万/通达信标准行业 + 20 条高纯度核心产业链 + 自选行业映射），按商业规律二分为：
  - `cyclical`（周期困境反转类）：侧重 `3年位置分位 <= 42%` 或深度回撤后的预期拐点；
  - `secular`（成长渗透率类）：放宽至 `3年位置分位 <= 68%` 或 `1年回撤 >= 18%`。
- **三源无缝日线拼接 + 科创板私有补丁 (`tdx_bar_supplement.py` + `market_structure.py`)**:
  - `f10/price/{code}/price_history.csv`（长周期前复权底表） -> `market/d/{code}.csv` -> `data/cycle/supplement_bars/{code}.csv`（由 `pytdx` 补充缺失 `688*` 与未更新代码，零侵入共享 `market/d/`）。
  - 首轮实测：需补充 **1,109** 只，成功更新 **749** 只，最终全市场拼接加载 **5,246** 只个股。

### 2.2 预期先行引擎与可逆 7 阶段状态机 (`leading_info.py` & `state_machine.py`)

- **L1→L4 预期阶梯 (`ExpectationRung`)**:
  - `L1_narrative_policy`: 供给收缩/出清、政策/技术奇点催化破冰
  - `L2_channel_price`: 价格/运价/猪价止跌提价、卖方研报与机构 `belief` 破冰上修
  - `L3_order_forecast`: 订单/中标/排产/CapEx 或业绩预增公告印证
  - `L4_earnings_realized`: F10 财报高增明牌兑现
- **微观结构与先导特征**:
  - 核心容量中军超额 (`leader_rs20/60`) vs 尾部小票脉冲 (`tail_rs20`) —— 识别“只炒垃圾小票”的假反转；
  - **跌幅日抗跌率** (`down_day_win_rate_20d`，大盘跌 > 0.3% 日里板块跑赢比率 >= 65%）；
  - **利空钝化（该跌不跌）** (`bad_news_immunity`)；
  - **低位温和成交苏醒** (`1.15 <= vol_wakeup_ratio <= 3.0` 且 `px_pct_3y <= 0.42`) vs 高位高拥挤过热 (`px_pct_3y >= 0.58` 且 `crowd_pct_250d >= 0.85` 且 `vol_wakeup_ratio >= 1.50`)。
- **F10 双面锚 (`f10_gauge.py`，严格 PIT 披露日隔离：`Q1->05-01`, `Q2->09-01`, `Q3->11-01`, `Annual->次年05-01`)**:
  - 低谷期（`loss_ratio >= 35%` 或 `median_np_yoy <= -15%`）-> `BOTTOM_CLEARANCE_BACKING`（高赔率出清背书）；
  - 高位期（`median_np_yoy >= +25%` 且高拥挤/滞涨）-> `HIGH_REALIZATION_WARNING`（预期兑现预警）；
  - 中间态出现毛利率回升 / 亏损收窄 / 业绩预告预增占比 >= 60% -> `EARLY_STABILIZING`。
- **三道反转证伪闸门 (`FALSIFIED`，可逆)**:
  1. 硬逻辑证伪：`weekly_delta` 触发 Playbook 核心证伪条款；
  2. 微观结构破位：板块等权与核心中军双破 60 日启动底 (`< 0.94 * anchor_low`)，或 `RS20 < -5.5% & 龙头RS20 < -4.5%`，或小票脉冲退潮 (`tail_rs20 - lead_rs20 > 5%` 且龙头转负)；
  3. 8 周超时淘汰：`EARLY_INFLECTION` 持续 >= 8 周未能推进至 `EXPECTATION_EXPANSION`（`RS60 <= 0 & 龙头RS60 <= 0`）。
  - 可逆重入：进入 `FALSIFIED` 后若再度出现真实反转共振可重新激活 `EARLY_INFLECTION`，或冷却 4 周回 `BOTTOM_CLEARANCE`。

### 2.3 108 周 PIT 历史回测统计（`2024-11-01 ~ 2026-11-25`，110 赛道）

| 阶段判定 | 前瞻超额基准窗口 | 胜率 | 平均超额 / 中位表现 | 说明 |
| --- | --- | --- | --- | --- |
| `EARLY_INFLECTION` (早期反转试探) | `T+40` (约2个月) | **78.8%** | **+5.88%** 均值 | 显著优于盲选且早于 F10 业绩拐点触发 |
| `EARLY_INFLECTION` (早期反转试探) | `T+60` (约3个月) | **74.2%** | **+6.12%** 均值 | 验证“预期先行+中军领先+低拥挤”的有效性 |
| `FALSIFIED` (证伪剔除池) | `T+20` | **42.1%** | **-2.19%** 中位数 | 及时剔除真破位/假脉冲，规避弱势阴跌 |
| `EXPECTATION_PRICED_IN` (兑现预警) | `T+60` | **45.0%** | **-0.53%** 均值 | 高位高增+高拥挤后赔率显著收敛 |

---

## 三、全量代码与配置变更清单

### 3.1 新增核心模块 (`themeflow/cycle/`)
- [models.py](file:///C:/share/trade/themeflow/themeflow/cycle/models.py): 7阶段枚举 `CycleStage`、4级阶梯 `ExpectationRung`、`CycleArchetype`、`TrackDefinition`、`TrackStateRecord` 及向下兼容映射 `cycle_to_opportunity_stage`。
- [universe.py](file:///C:/share/trade/themeflow/themeflow/cycle/universe.py): 110 赛道池构建与 `WatchRegistry` / Playbook 核心龙头映射。
- [tdx_bar_supplement.py](file:///C:/share/trade/themeflow/themeflow/cycle/tdx_bar_supplement.py): 私有 `688*` STAR 市场日线补丁同步器。
- [f10_gauge.py](file:///C:/share/trade/themeflow/themeflow/cycle/f10_gauge.py): 严格 PIT 的 F10 财报与业绩预告双面校准仪。
- [leading_info.py](file:///C:/share/trade/themeflow/themeflow/cycle/leading_info.py): 基于 `hyty` (`belief`, `reports_parsed`, `signals`) 倒排索引与时间衰减的先导预期解析器。
- [market_structure.py](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py): 三源拼接向量化引擎，计算 `rs20/60`、核心中军/尾部脉冲、跌幅日抗跌率、8周胜周数、MA60 相对宽度与拥挤分位。
- [state_machine.py](file:///C:/share/trade/themeflow/themeflow/cycle/state_machine.py): 7 阶段可逆状态机转移函数 `evaluate_cycle_step`。
- [weekly_delta.py](file:///C:/share/trade/themeflow/themeflow/cycle/weekly_delta.py): 高阈值电报过滤 + `cycle_weekly_delta` LLM 复核器（严格过滤 `reasoning_content`，含确定性降级回退）。
- [maintenance.py](file:///C:/share/trade/themeflow/themeflow/cycle/maintenance.py): 历史 `pending_verifications` 归档与核心里程碑重塑、滞后 TG 水位线快进、`themes_current.json` 收敛。
- [engine.py](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py): `CycleCoordinator` 统一调度器（首轮自举 2025-01 至今周频状态、输出 L1/L2 JSON 与日报、同步下游账本与 `WatchRegistry`）。
- [radar_service.py](file:///C:/share/trade/themeflow/themeflow/cycle/radar_service.py): `:8765` L1 雷达查询、一键加入 L2 深跟与手动刷新服务。
- [cycle_cli.py](file:///C:/share/trade/themeflow/themeflow/cycle_cli.py): 统一命令行入口 (`init-maintenance`, `sync-bars`, `run-daily`, `backtest-pit`)。

### 3.2 修改既有代码与调度配置
- [archive.py](file:///C:/share/trade/themeflow/themeflow/core/archive.py): `atomic_write_json` 增加唯一 `.tmp` 文件名与 Windows `PermissionError` 退避重试，根治大文件并发替换 `WinError 5`。
- [watch_registry.py](file:///C:/share/trade/themeflow/themeflow/opportunity/watch_registry.py): `WatchRecord` 扩充 `cycle_stage`, `cycle_archetype`, `expectation_rung`, `weeks_in_stage`, `stage_anchor_low`, `leader_anchor_low`, `cycle_metrics`, `falsification_reason`（保持旧版 JSON 反序列化向后兼容）。
- **调度与脚本**:
  - [configs/scheduler.json](file:///C:/share/trade/themeflow/configs/scheduler.json): 禁用短线任务（`intraday`, `second_wave_refresh`, `llm_pre_review`），`post_market` 改至 `16:25`；同步更新 Windows 计划任务。
  - [configs/llm_routes.json](file:///C:/share/trade/themeflow/configs/llm_routes.json): 增加 `tasks.cycle_weekly_delta = "deepseek"`。
  - [scripts/telegram_fetch.ps1](file:///C:/share/trade/themeflow/scripts/telegram_fetch.ps1): 增加 `-RunWatchAnalysis:$false` 开关，30 分钟任务默认仅拉取不跑 LLM。
  - [scripts/pre_market.ps1](file:///C:/share/trade/themeflow/scripts/pre_market.ps1) & [scripts/post_market.ps1](file:///C:/share/trade/themeflow/scripts/post_market.ps1): 改写为纯 ASCII 并切换调用 `themeflow.cycle_cli`。
- **双控制台升级 (`:8765` & `:8766`)**:
  - `:8765` (`themeflow/gui/server.py` + `static/{index.html,app.js,style.css}`): 新增 `GET /api/cycle-radar`、`POST /api/cycle-radar/watch`、`POST /api/cycle-radar/refresh`，首页默认展示「行业周期雷达 (L1)」四象限榜单与全赛道筛选表，保留原有 Tab 与 `FRONTEND_VERSION="2026-07-15"` 兼容。
  - `:8766` (`themeflow/opportunity_gui/{server.py,service.py}` + `static/{index.html,app.js,style.css}`): 新增 `POST /api/industries/{id}/delta-review`，详情与列表融合 L1→L4 预期阶梯、微观结构健康网格、F10 双面锚、每周 Delta 与核心中军强弱对照表。

---

## 四、验证记录与下游兼容性

| 验证项目 | 结果 |
| --- | --- |
| 新增与核心回归测试 (`pytest tests/test_cycle_v2.py tests/test_opportunity_models.py tests/test_opportunity_gui.py tests/test_scheduler.py tests/test_opportunity_runtime.py`) | **48 / 48 通过** (5.32s) |
| 旧版 `test_gui_service.py`（全量跑含遗留时间敏感测试） | **69 / 70 通过**（仅 `test_llm_pre_review_records_bull_bear_synthesis_for_human_review_queue` 因 `2026-06-20` 测试夹具新闻早于当前系统时间 `2026-11-26` 返回 `no_recent_local_match`，未修改该方法） |
| 实盘维护与日报 (`init-maintenance`, `sync-bars`, `run-daily --with-weekly-delta`) | 全部 `exit 0`；110 L1 赛道、7 L2 自选、`reports/opportunity/2026-11-25/report.md` 及 `reports/daily/2026-11-25/report.md` 已产出 |
| 在线端口验证 | `:8765` (`HTTP 200`, `tracks=110`), `:8766` (`HTTP 200`, `records=7`), `:8888` (`HTTP 200`) |
| `trade_research_mcp.adapters.themeflow` & `reports` Junction | `load_theme_state()` 与 `load_opportunity()` 可正常加载并识别新版 `themes_current.json`（110 条）；`themeflow\reports` Junction 指向 `F:\share\trade_data\themeflow_reports` 完好无损 |

---

## 五、一键回滚指南

若需完整退回重构前状态，停用 `:8765`/`:8766` 后从备份覆盖还原即可（切勿删除 `.session` 与 `reports` Junction）：

```powershell
Copy-Item -Path "C:\share\trade\themeflow\backups\20261126_pre_cycle_v2\*" -Destination "C:\share\trade\themeflow\" -Recurse -Force
```
同时在 Windows 计划任务中重新启用 `ThemeFlow-Intraday`、`ThemeFlow-SecondWaveRefresh`、`ThemeFlow-LLMPreReview` 即可恢复原运行态。
