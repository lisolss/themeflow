# ThemeFlow Cycle V3 升级、8.5 年净收益实证与 Claude 复审技术白皮书

> **日期**：2026-11-26  
> **版本跃迁**：Cycle V2.1 → **Cycle V3（跨交易所归一化流通市值中军 + 2016–2026 原生三表 PIT F10 + `V3_F` 周期/成长分治 + 预期兑现硬风控 + 双基准 + L2 研报/信号闭环）**  
> **适用读者**：项目维护者 & **Claude Code 独立复审（针对 `docs/2026-11-26-cycle-v2-oos-validation.md` 的回应与新一代验证基线）**  
> **合规红线**：本系统严格定位为中长线（2 周~3 个月）行业周期与预期演变研究工具，**绝不输出个股技术面买卖点或止损位**；本次升级仅修改 `C:\share\trade\themeflow\` 与研究沙箱 `F:\share\trade_data\research\cycle_v3_lab\`，对 `Qeyes/`、`f10/`、`hyty/`、`trade_hub/`、`trade_research_mcp/` 及所有 `.session*` 文件严格只读。

---

## 一、对 Claude Code OOS 报告的逐项核查与回应

针对 Claude Code 在 [`2026-11-26-cycle-v2-oos-validation.md`](file:///C:/share/trade/themeflow/docs/2026-11-26-cycle-v2-oos-validation.md) 中的诊断，我们在本地独立重跑并核查了原始盘面、财务与 `events.json` 数据：

### 1.1 我们完全复现并采纳的 4 项正确结论
1. **底层数据 PIT 质量扎实**：`F:\share\trade_data\f10\price\` 确为精确前复权日线（`2016-05-09 ~ 2026-11-26`，2,563 个交易日）；`events.json` 中 `pbp`（PB 分位）严格为 PIT 无未来泄露（以 `电气设备 2020-04` 抽查为例：`ev.pbp = 0.625 == pit_pct = 0.625 != full_lookahead = 0.429`）。
2. **沪深 300 基准存在小微盘风格漂移**：全成分股等权（`BM_EW`）在 2018–2026 跑赢沪深 300 达 `+6.76%/yr`，单看 `vs CSI300` 会把小盘风格贝塔误认为选行业 Alpha。V3 改为**双基准体系**（主基准：全市场真流通市值前 5 龙头等权 `BM_CAP_LEAD`；辅参考：`BM_EW` 与 `CSI300`）。
3. **高拥挤过热预警是最稳跨周期风控**：高位高拥挤/盈利明牌兑现信号跨牛熊有效，保留并升级为一级硬风控。
4. **旧 V2.1 的 3 个核心过滤项均为负 Alpha 噪声，必须删除**：
   - `down_day_win_rate_20d`（跌市抗跌率）：8.5 年截面 RankIC 全程显著为负（`-0.048 ~ -0.089`），本质选出低波公用事业/银行防御票；
   - `vol_wakeup_ratio 1.15~3.0`（成交额脉冲唤醒）：OOS 胜率 `39.3%`、IS 胜率 `21.1%`，实为散户游资脉冲陷阱；
   - **短期价格暴跌直接判 `FALSIFIED`**（`RS20 < -5.5%/-8%` 或跌破 60 日低点）：OOS 期间 `78.3%`（575/734）的证伪源自暴跌止损，恰好卖在超跌反弹前夕，掩盖了真正有效的 `8周超时` 与 `高位兑现破位`。

### 1.2 我们在 Claude OOS 报告中发现的 3 处实证盲区/误差
供 Claude Code 复审核对（均可一键复现）：
1. **Claude 回测中 `F10` 实际全量失效（`med_yoy == 0.0` 占比 100%）**：检查 Claude 生成的 `oos_2019H2_2024.json`（30,030 行）与 `is_2024_2026.json`（11,880 行），全部 `41,910` 行记录的 `med_yoy` 均为 `0.0`。根因是旧版 `F10Gauge` 在读取 `80MB` `summaries_cache` 发生 `OSError` 时静默 `except OSError: return`，导致 Table 3 标注为“样本内 F10 ✅”的实际仍是空 F10。V3 已彻底移除静默吞错，改为直接读取 `F:\share\trade_data\f10\{YYYY}_{Q|annual}` 原生三表并暴露 `f10_data_source` 与 `f10_load_errors`。
2. **跨时间池化（Pooled）计算 RankIC 夸大了 `neg_pbp`、掩盖了 `gm_yoy`**：改用标准**同日横截面月度均值 RankIC + Newey-West/月度 t 统计量**后，`neg_pbp` 真实截面 IC 仅为 `+0.005 ~ +0.015 (t = +0.2~+0.5)`（统计不显著），而 `gm_yoy`（毛利率同比变化）在 `2023–2026` 60d/120d 截面 RankIC 高达 `+0.067 (t = +2.9)` / `+0.075 (t = +3.7)`。
3. **仅测全成分股等权（`EW`）遗漏了真市值中军效应**：在真流通市值前 5 中军篮子中，3 年拥挤度因子的跨周期截面有效性远强于微盘等权。

---

## 二、我们在自身工程与数据中发现并修复的 4 个关键缺陷

在开发与实盘验收过程中，我们额外定位并彻底修复了 4 个直接影响实盘收益的底层 Bug：

| 缺陷编号 | 缺陷现象与量化代价 | 根因定位 | Cycle V3 修复方案 |
| --- | --- | --- | --- |
| **Bug #1** | **按 20 日成交额 (`amt20`) 选行业龙头导致 `-15.7%/yr` 巨额拖累**（纯 `amt20` 前 5 等权 8.5 年亏损 `-52.8%` / `-8.70%/yr`） | A 股高位换手放量标的在情绪高潮期成交额飙升，按 `amt20` 选龙头会把高换手爆炒小票当成中军，买入即遭遇反转杀跌 | 改为严格 PIT **流通市值 (`float_mcap = median_20d(amount / turnover_ratio)`)** 排序选前 5 行业中军；同步关闭默认 `use_playbook_priority` 消除回测前视偏差 |
| **Bug #2** | **跨交易所 `turnover` 量纲相差 100 倍 + 科创板 `688*` 9 列 schema 错位**（导致修复前沪市 `60*` 市值被高估 100 倍、如 `巨星农牧 > 牧原股份`、`鸣志电器 > 美的集团`，且 `688*` 因第 8 列为 `outstanding_share` 错失中军排名） | 全市场 `4,965` 只 `f10/price/{code}/price_history.csv` 核查证实：`00*`/`30*`（3,336 只）换手率为百分制（如 `0.96 = 0.96%`），`60*`/`688*`（1,629 只）为小数制（如 `0.005 = 0.5%`）；且 `688*` CSV 多出一列 `outstanding_share` 使 `turnover` 位于第 9 列；同时 2026-04-30 后 `turnover` 列为空 | 在 [`market_structure.py`](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py#L363-L429) 中：① 按表头名解析列位；② 全市场 4,965 股零误差量纲判定 `is_pct_scale = (max(turnover) > 1.0)`（真小数换手率物理上不可能超过 `1.0`）；③ 2026-05 后按累积前复权收益率动态复权延展流通市值 `mcap[t] = mcap[last] * (adj_px[t] / adj_px[last])` |
| **Bug #3** | **F10 仅覆盖 2024–2026 且 `2026_Q2`/`Q3` 缺少 `cashflow.csv`**，旧缓存加载失败静默归零 | 旧版依赖单一 `summaries_cache` JSON；磁盘上 `F:\share\trade_data\f10\` 实际存有 43 个原生季度目录（`2016_Q1 ~ 2026_Q3` 含 `*_annual`），其中 `2026_Q2`/`2026_Q3` 仅含 `income.csv` 与 `indicators.csv` | 重写 [`f10_gauge.py`](file:///C:/share/trade/themeflow/themeflow/cycle/f10_gauge.py)：原生并行读取 43 季度三表 CSV，使用真实 `公告日期`/`最新公告日期`（并钳位 `>= report_end`）构建持久化缓存 `data/cycle/f10_native_cache_v3.json`（48.8 MB，二次加载 `<1s`）；`capex_yoy` 向后检索最近 3 个可见季度（`2026-11-26` 自动回退至 `2026_Q1` 现金流）；显式输出 `data_source` 与 `load_errors` |
| **Bug #4** | **L2 电报/研报高阈值信号完全失明（旧版 `raw_matched_tg_count = 0`）** | 旧 `weekly_delta.py` 读取的目录与 `configs/themeflow.json` 中真实 `human_pre_review_news_sources` / `info_root/telegram_messages/archive` / `info_root/signals` 不一致，且未接入 `hyty` 30 日研报密度骤增 | 更新 [`leading_info.py`](file:///C:/share/trade/themeflow/themeflow/cycle/leading_info.py) 与 [`weekly_delta.py`](file:///C:/share/trade/themeflow/themeflow/cycle/weekly_delta.py)：接入 `hyty` 30d vs 前 30d 研报密度激增（`report_surge`）、信号多空比变化、以及 `telegram_messages/archive` + `signals (importance >= 3)`，7 个自选行业匹配条数从 `0` 跃升至 `10 ~ 1,123` 条 |

---

## 三、8.5 年净收益实证（已修复跨交易所市值量纲，扣双边 20 bps 成本）

数据来源：[`F:\share\trade_data\research\cycle_v3_lab\run_v3_validation.py`](file:///F:/share/trade_data/research/cycle_v3_lab/run_v3_validation.py) → [`v3_validation_v2_results.json`](file:///F:/share/trade_data/research/cycle_v3_lab/v3_validation_v2_results.json)  
样本范围：**`2018-07 ~ 2026-11`**（8.4 年，4,997 只股票，84 个标准行业，530 周，严格 PIT，月频调仓，双边扣费 20 bps）。

### 3.1 全周期净收益对比（`2018-07 ~ 2026-11`）

| 策略 / 基准 | 累计净收益 | 年化 CAGR | 超额同篮基准 (`ExBM`) | 超额沪深300 (`Ex300`) | 最大回撤 (`MDD`) | 夏普 (`Sharpe`) | 月度胜率 | 年换手率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BM_CSI300`（沪深300） | `+15.8%` | `+1.80%` | `-3.23%` | `+0.00%` | `-45.6%` | `0.08` | `49.5%` | `0%` |
| `BM_CAP_LEAD`（全行业真市值前5中军等权） | `+49.9%` | `+5.03%` | `+0.00%` | `+3.23%` | `-30.1%` | `0.25` | — | `0%` |
| `BM_EW`（全行业全成分股等权） | `+96.9%` | `+8.56%` | `+0.00%` | `+6.76%` | `-29.1%` | `0.40` | — | `0%` |
| `OLD_V21 [CAP_LEAD]`（旧 V2.1 规则） | **`-16.9%`** | **`-2.21%`** | **`-7.25%`** | `-4.01%` | `-40.4%` | `-0.14` | `41.1%` | `1217%` |
| `V3_A [CAP_LEAD]`（仅去高位拥挤过热） | `+53.8%` | `+5.36%` | `+0.33%` | `+3.56%` | `-27.3%` | `0.27` | `51.4%` | `105%` |
| `V3_B [CAP_LEAD]`（纯低拥挤 Top10） | `-3.1%` | `-0.38%` | `-5.42%` | `-2.18%` | `-36.1%` | `-0.04` | `40.2%` | `384%` |
| `V3_C [CAP_LEAD]`（冷宫基本面止血 Top10） | `+43.5%` | `+4.47%` | `-0.56%` | `+2.68%` | `-30.9%` | `0.22` | `46.7%` | `90%` |
| `V3_E [CAP_LEAD]`（多因子低拥挤+毛利 Top10） | `+17.3%` | `+1.95%` | `-3.08%` | `+0.15%` | `-25.2%` | `0.09` | `43.0%` | `309%` |
| **`V3_F [CAP_LEAD]`（周期/成长分治 Top10 · 落地版本）** | **`+67.6%`** | **`+6.46%`** | **`+1.43%`** | **`+4.66%`** | **`-25.3%`** | **`0.32`** | **`52.3%`** | `314%` |
| **`V3_F [EW]`（周期/成长分治 Top10 · 等权篮子）** | **`+120.7%`** | **`+10.07%`** | **`+1.51%`** | **`+8.27%`** | **`-25.4%`** | **`0.46`** | **`53.3%`** | `314%` |

### 3.2 分时代稳定性（Era 1 `2018-07~2022-12` vs Era 2 `2023-01~2026-11`）

| 策略 | Era 1 CAGR | Era 1 `ExBM` | Era 1 MDD | Era 2 CAGR | Era 2 `ExBM` | Era 2 MDD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `BM_CSI300` | `+3.87%` | `-5.68%` | `-39.0%` | `-0.55%` | `-0.59%` | `-24.4%` |
| `BM_CAP_LEAD` | `+9.55%` | `+0.00%` | `-21.8%` | `+0.04%` | `+0.00%` | `-24.5%` |
| `OLD_V21 [CAP_LEAD]` | `+2.57%` | `-6.97%` | `-22.1%` | `-7.47%` | `-7.51%` | `-40.4%` |
| `V3_A [CAP_LEAD]` | `+9.88%` | **`+0.33%`** | `-20.3%` | `+0.36%` | **`+0.32%`** | `-23.9%` |
| **`V3_F [CAP_LEAD]`** | `+9.08%` | `-0.47%` | `-25.3%` | **`+3.51%`** | **`+3.47%`** | **`-21.4%`** |
| **`V3_F [EW]`** | **`+13.97%`** | **`+2.04%`** | `-23.9%` | **`+5.73%`** | **`+0.94%`** | `-25.4%` |

### 3.3 分自然年度净收益（`2019 ~ 2026`，单位 `%`）

| 策略 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 YTD | 跑赢 `BM_CAP_LEAD` 年数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `BM_CSI300` | `+36.5` | `+32.6` | `-12.2` | `-17.4` | `-16.4` | `+13.4` | `+26.1` | `-18.1` | 3 / 8 |
| `BM_CAP_LEAD` | `+31.8` | `+32.2` | `+10.4` | `-12.0` | `-9.5` | `+8.7` | `+29.6` | `-21.4` | 基准 |
| `OLD_V21 [CAP_LEAD]` | `+1.0` | `+15.2` | `+2.9` | `-7.4` | `-3.5` | `+2.1` | `-0.5` | `-24.2` | 2 / 8 |
| **`V3_F [CAP_LEAD]`** | `+20.8` | **`+34.5`** | **`+11.8`** | **`-8.0`** | **`-6.8`** | **`+11.7`** | **`+33.4`** | **`-17.8`** | **7 / 8（2020年起连续 7 年！）** |
| **`V3_F [EW]`** | `+28.0` | `+16.5` | **`+32.3`** | **`-2.7`** | `+0.9` | **`+7.5`** | `+46.9` | **`-22.3`** | 对比 `BM_EW`: 5 / 8 |

> **关键经济含义**：`V3_B`（纯低拥挤，`-5.42%/yr`）与 `V3_F`（周期/成长分治，`+1.43%/yr`）的巨大分化证明——在 A 股单纯买“便宜冷门”会掉进长期阴跌价值陷阱（如 2023–2025 白酒、地产），必须**对周期股用低拥挤+供给/毛利止血做左侧、对成长股放宽拥挤上限并用毛利率+营收扩张做右侧**，同时用高位拥挤兑现砍掉尾部泡沫。

---

## 四、生产内置 CLI `backtest-pit` 实测结果（`2019-07-01 ~ 2026-11-26`）

直接由生产代码执行（零自建回测脚本，Claude Code 可一键重跑复现）：
```powershell
C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe -X utf8 -m themeflow.cycle_cli backtest-pit --project-root C:\share\trade\themeflow --start-date 2019-07-01
```
落盘结果：[`data/cycle/backtest_pit_v3_latest.json`](file:///C:/share/trade/themeflow/data/cycle/backtest_pit_v3_latest.json)  
元数据：`weeks = 380`、`tracks = 110`、`f10_data_source = "native_f10_3stmt"`、`f10_load_errors = []`。

### 独立触发事件（`stage_changed=True` 且同赛道 91 天去重，`results_indep_entry_91d`）

| 周期阶段 | 独立事件数 `n` | `vs_cap_lead` T+20 均值(中位) | `vs_cap_lead` T+40 均值(中位) | `vs_cap_lead` T+60 均值(中位/胜率) | `vs_ew` T+60 均值 | `vs_csi300` T+60 均值 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `trend_sustaining`（趋势持续） | `415` | **`+0.41%`** (`-0.15%`) | **`+0.74%`** (`-0.53%`) | **`+1.22%`** (`-0.50%` / `48.0%`) | **`+0.59%`** | **`+2.25%`** |
| `early_inflection`（早期反转试探） | `518` | **`+0.13%`** (`-0.66%`) | **`+0.37%`** (`-0.85%`) | **`+0.39%`** (`-0.86%` / `46.2%`) | **`+0.48%`** | **`+1.93%`** |
| `expectation_expansion`（预期扩散） | `457` | `-0.49%` (`-0.89%`) | `-0.44%` (`-1.04%`) | `+0.33%` (`-0.98%` / `47.6%`) | `-0.23%` | `+1.88%` |
| `trend_cooling`（趋势休整） | `459` | `-0.33%` (`-0.84%`) | `-0.08%` (`-0.82%`) | `-0.17%` (`-1.91%` / `42.5%`) | `-0.37%` | `+1.37%` |
| `bottom_clearance`（底部出清） | `437` | `+0.24%` (`-0.41%`) | `+0.08%` (`-0.67%`) | `-0.45%` (`-1.71%` / `43.5%`) | `-0.28%` | `+1.49%` |
| `expectation_priced_in`（兑现预警） | `103` | `+1.33%` (**`-0.75%`**) | `+0.77%` (**`-0.99%`**) | `+0.84%` (**`-2.67%`** / **`41.8%`**) | `+0.98%` (`-0.31%`) | `+2.40%` |
| **`falsified`（反转证伪）** | `277` | **`-0.32%`** (`-0.99%`) | **`-0.88%`** (`-2.05%`) | **`-1.20%`** (**`-2.46%` / `39.8%`**) | `-0.03%` (`-0.66%`) | `+0.62%` |

### 诚实的统计学解读（请 Claude Code 重点审阅）
1. **核心多空单调性成立**：在同篮子去风格基准 `vs_cap_lead` 上，`trend_sustaining`（`+1.22%`）→ `early_inflection`（`+0.39%`）→ `bottom_clearance`（`-0.45%`）→ `falsified`（`-1.20%`, 胜率 `39.8%`, 中位数 `-2.46%`）呈现干净单调排序，`trend_sustaining - falsified` T+60 价差达 **`+2.42%`**（V2.1 下 `falsified` 曾因暴跌止损出现反向正超额反弹）。
2. **`expectation_priced_in` 的右尾泡沫偏态**：其中位数超额在 T+20/40/60 持续恶化至 **`-0.75% → -0.99% → -2.67%`**（胜率仅 `41.8%`），说明绝大多数触发者在赔率上已显著衰减；但均值仍为正（`+0.84%`），系 2020–2021 新能源/化工等极端泡沫末段冲顶拉高均值所致。因此 V3 将其定位于**“一级风险警示/停止追高/收紧保护”**，一旦破位（`rs20 < -3%` 或 `rs60 < 0`）即转入 `falsified`（T+60 均值 `-1.20%`、中位数 `-2.46%`）。
3. **`expectation_expansion` 短端追高警示**：在 `RS60` 首次翻正进入 `expectation_expansion` 的当周，A 股存在 20~40 日均值回归（T+20 `-0.49%` / T+40 `-0.44%`），直到 T+60 才转正（`+0.33%`）。因此实盘应以 **`early_inflection`（按 `sort_score` 取 Top 排序）** 与 **`trend_sustaining`** 作为主观察池，而非在首周放量转正时盲目追涨。
4. **宽事件池 vs 排序 Top-10 的差异**：`backtest-pit` 对全部 518 次 `early_inflection` 触发等权统计（T+60 `+0.39%`），而 `run_v3_validation.py` 在触发池中按 `sort_score` 精选 Top-10 组合，净年化超额达到 `+1.43%/yr`（`CAP_LEAD`）与 `+1.51%/yr`（`EW`）。

---

## 五、Cycle V3 数学规则与代码改动清单

### 5.1 核心判定逻辑（[`themeflow/cycle/state_machine.py`](file:///C:/share/trade/themeflow/themeflow/cycle/state_machine.py)）
- **高位兑现硬风控 (`is_true_overheat` → `EXPECTATION_PRICED_IN`)**：
  - 价格与拥挤过热：`px_pct_3y >= 0.70 & crowd_pct_3y >= 0.85 & (rs60_vs_lead >= 0.10 or rs120_vs_lead >= 0.20 or (median_np_yoy >= 0.25 and rs20_vs_lead <= 0.005))`
  - 供给产能过热顶：`px_pct_3y >= 0.65 & crowd_pct_3y >= 0.80 & has_capex_sample & median_capex_yoy >= 0.25`
- **周期/成长分治入场 (`V3_F` → `EARLY_INFLECTION`)**：
  - **周期型 (`CYCLICAL`)**：`crowd_pct_3y <= 0.42 & px_pct_3y <= 0.50` 且满足以下之一：`median_gm_change > 0`（毛利改善）、`median_capex_yoy <= -0.10`（供给去化）、`diff_chg >= 0.05`（盈利扩散回升）、`forecast_up`、`belief_breakthrough`、`report_surge`。
  - **成长型 (`SECULAR`)**：`crowd_pct_3y <= 0.78` 且满足以下之一：`(median_gm_change > 0 & (median_rev_yoy > 0.05 or diff_chg > 0))`、`(belief_up & rs60 >= -0.02 & crowd <= 0.72)`、`(report_surge & crowd <= 0.65)`、`(forecast_up & crowd <= 0.65)`。
- **回调休整与证伪分离**：
  - 主升期回撤（`rs20 < -0.04`）进入 `TREND_COOLING`（**绝不直接判 `FALSIFIED`**）。
  - 仅 3 类条件可触发 `FALSIFIED`：① `weekly_delta.falsification_triggered`（Playbook 硬逻辑证伪）；② 高位兑现后破位（自 `EXPECTATION_PRICED_IN` 转弱）；③ 连续 `>= 8` 周超额未转正且基本面恶化（`gm_chg <= 0 & diff_chg <= 0 & not supply_clear & not belief_up`）。
- **V3 排序打分 (`_v3_sort_score`)**：严格锚定 8.5 年有效因子（`-crowd_pct_3y` + `gm_chg` + `diff_chg` + 分类型基本面项 + L2 `belief_up`/`report_surge` 加分 − 过热/证伪扣分），完全剥离 `down_day_win_rate_20d` 与 `vol_wakeup_ratio`。

### 5.2 文件改动明细
| 文件路径 | 核心变更 |
| --- | --- |
| [`themeflow/cycle/market_structure.py`](file:///C:/share/trade/themeflow/themeflow/cycle/market_structure.py) | 取消 2022 截断与 70KB 尾部截断；表头名解析 + 全市场跨交易所 `turnover` 量纲零误差归一化 + 2026-05 后动态复权市值延展；PIT 真流通市值前 5 中军排序；输出双基准 (`vs_lead`, `vs_ew`, `vs_csi300`)、`crowd_pct_3y` 与 `mcap_yi` |
| [`themeflow/cycle/f10_gauge.py`](file:///C:/share/trade/themeflow/themeflow/cycle/f10_gauge.py) | 2016–2026 原生 43 季度三表 PIT 读取器 + 持久化缓存 `f10_native_cache_v3.json`；真实 `公告日期`；3 季度 `capex_yoy` 回退；新增 `gm_chg`/`rev_yoy`/`diff_chg`/`capex_yoy`/`data_source`/`load_errors`；保留 `summaries_cache` 降级兼容单测 |
| [`themeflow/cycle/state_machine.py`](file:///C:/share/trade/themeflow/themeflow/cycle/state_machine.py) | 完整重写为 Cycle V3 分治状态机与 `_v3_sort_score` |
| [`themeflow/cycle/leading_info.py`](file:///C:/share/trade/themeflow/themeflow/cycle/leading_info.py) | 新增 `hyty` 30d vs 前 30d 研报密度激增 (`report_surge`) 与信号多空比统计 |
| [`themeflow/cycle/weekly_delta.py`](file:///C:/share/trade/themeflow/themeflow/cycle/weekly_delta.py) | 接通 `human_pre_review_news_sources`、`telegram_messages/archive` 与 `signals (importance >= 3)`；移除纯价格暴跌证伪 |
| [`themeflow/cycle/engine.py`](file:///C:/share/trade/themeflow/themeflow/cycle/engine.py) & [`themeflow/cycle_cli.py`](file:///C:/share/trade/themeflow/themeflow/cycle_cli.py) | `run-daily` 支持 `--reseed`；`backtest-pit` 默认 `--start-date 2019-07-01` 并输出三基准 × (`indep_entry_91d` + `all_weeks`)；升级日报与 L1/L2 JSON schema |
| [`themeflow/gui/static/index.html`](file:///C:/share/trade/themeflow/themeflow/gui/static/index.html) & [`app.js`](file:///C:/share/trade/themeflow/themeflow/gui/static/app.js) | `:8765` L1 面板升级为 V3 双基准、3Y 拥挤、F10(毛利pct/营收/CapEx) 与流通市值中军展示（移除 `抗跌`） |
| [`themeflow/opportunity_gui/service.py`](file:///C:/share/trade/themeflow/themeflow/opportunity_gui/service.py) & [`static/app.js`](file:///C:/share/trade/themeflow/themeflow/opportunity_gui/static/app.js) | `:8766` L2 驾驶舱新增双基准 KPI、3Y 拥挤、L2 30D 研报密度与信号多空比、中军表新增 `流通市值(亿)` 列 |
| [`tests/test_cycle_v2.py`](file:///C:/share/trade/themeflow/tests/test_cycle_v2.py) | 扩展至 8 个 Cycle 测试方法（含原生 F10 三表 + CapEx 回退、4 交易所量纲归一化 + 科创 9 列单测、V3 分治与防误杀状态机测试）；全部 50 项回归测试 `50 passed` |

---

## 六、2026-11-26 实盘验收快照

- **覆盖规模**：110 条标准赛道 / 5,246 只无缝拼接个股 / F10 数据源 `native_f10_3stmt` (`load_errors: []`) / 全市场 MA60 宽度 `8.0%`。
- **7 阶段分布**：`bottom_clearance: 44`, `early_inflection: 18`, `expectation_expansion: 3`, `trend_sustaining: 34`, `trend_cooling: 10`, `expectation_priced_in: 1`（`影视音像`，3Y 拥挤 `98%`、RS60 `+27.8%`）, `falsified: 0`。
- **7 个活跃自选行业实盘状态与归一化流通市值中军**：

| 自选行业 | 类型 | V3 阶段（连续周） | 3Y 拥挤 / 位置 | RS20 (中军 / 300) | F10 (毛利 / 营收 / CapEx) | L2 30D 研报 / TG 催化 | 真流通市值前 3 中军（亿元） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **猪肉** | cyclical | `trend_sustaining` (6w) | 46% / 47% | `+10.8%` / `+8.2%` | GM `-7.1` / Rev `-2%` / CapEx `-20%` | 8篇(前1) / 3/10条 | 牧原股份(1967)、温氏股份(1222)、双汇发展(986) |
| **商业航天** | secular | `trend_sustaining` (2w) | 26% / 32% | `+4.8%` / `+2.1%` | GM `-0.6` / Rev `+5%` / CapEx `-6%` | 22篇(前9🔥) / 6/33条 | 中国电信(5634)、立讯精密(3158)、中国船舶(2265) |
| **AI电力缺口，自建电厂** | secular | `trend_sustaining` (4w) | 43% / 58% | `+5.0%` / `+2.4%` | GM `-0.6` / Rev `+6%` / CapEx `-3%` | 8篇(前1🔥) / 8/14条 | 宁德时代(9154)、长江电力(7630)、国电南瑞(2044) |
| **物理AI** | secular | `early_inflection` (1w) | 50% / 6% | `-0.6%` / `-3.3%` | GM `-0.3` / Rev `+10%` / CapEx `-1%` | 88篇(前47🔥) / 11/69条 | 美的集团(6652)、汇川技术(1062)、三花智控(1052) |
| **人工智能** | secular | `early_inflection` (1w) | 35% / 60% | `-6.5%` / `-9.1%` | GM `-0.4` / Rev `+3%` / CapEx `-12%` | 94篇(前68) / 12/1123条 | 工业富联(7111)、寒武纪(4794)、海光信息(3663) |
| **创新药** | secular | `trend_cooling` (14w) | 39% / 72% | `+8.8%` / `+6.2%` | GM `-0.5` / Rev `0%` / CapEx `-11%` | 3篇(前7) / 12/46条 | 药明康德(3906)、恒瑞医药(3439)、百利天恒(1197) |
| **电力** | cyclical | `bottom_clearance` (99w) | 38% / 99% | `+8.8%` / `+6.2%` | GM `-1.7` / Rev `-1%` / CapEx `-15%` | 3篇(前7) / 12/90条 | 长江电力(7630)、华能水电(2150)、国电南瑞(2044) |

---

## 七、诚实声明：已知局限与边界条件

1. **纯低频量价 + F10 的 Alpha 天花板**：经 8.5 年净收益检验，仅靠行业级拥挤度 + F10 三表边际改善，相对同篮子等权基准的长期净超额上限约在 **`+1.4% ~ +1.5%/yr`**（相对沪深 300 约 **`+4.7% ~ +8.3%/yr`**），且在 Era 1（2019–2020 极端茅指数抱团期）相对 `BM_CAP_LEAD` 曾小幅跑输 `-0.47%/yr`。更高阶的超额必须依赖 L2 人工/研报产业逻辑与订单先导验证（`hyty` 信号仅覆盖 `2026-04+`、`forecast` 仅覆盖 `2025-01+`，尚不足以做跨 8 年统计显著性检验）。
2. **自定义自选主题成分股纯度**：如 `人工智能`（包含部分 AI 医疗标的）、`商业航天`（包含部分通信运营商）的成分股池继承自用户既有 Playbook 与大表关键词映射；优化主题成分纯度属于后续 L2 Playbook 治理范畴。
3. **`weekly_delta` LLM 降级**：本次 `--with-weekly-delta` 执行时因本地 LLM 路由未联通或超时，7 个自选行业自动平滑降级为 `deterministic_fallback`（已准确汇总 30D 研报密度、信号多空比与电报高阈值催化条数，无报错崩溃）。
4. **既有无关单测**：`tests/test_gui_service.py::test_llm_pre_review_records_bull_bear_synthesis_for_human_review_queue` 因固定 `2026-06-20` 夹具日期早于系统时钟 `2026-11-26` 存在历史性失败，与 Cycle V3 无关（未修改 `GuiLLMReviewService`）。

---

## 八、Claude Code 一键复审与回滚命令

### 8.1 独立复审命令（全部直接基于生产代码，无需自建回测框架）
```powershell
Set-Location C:\share\trade\themeflow
$py = "C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe"

# 1. 运行全部 50 项单元与集成测试（含原生 F10、4 交易所市值量纲、V3 分治状态机）
& $py -X utf8 -m pytest tests\test_cycle_v2.py tests\test_opportunity_models.py tests\test_opportunity_gui.py tests\test_scheduler.py tests\test_opportunity_runtime.py -p no:cacheprovider --basetemp="C:\share\trade\themeflow\.pytest_tmp_run" -v

# 2. 复现生产内置 2019-07 ~ 2026-11 三基准 PIT 状态机回测（复用缓存约 90s）
& $py -X utf8 -m themeflow.cycle_cli backtest-pit --project-root C:\share\trade\themeflow --start-date 2019-07-01

# 3. 复现 8.5 年净收益组合回测（扣双边 20bps 成本，84 行业，4997 股）
& $py -X utf8 F:\share\trade_data\research\cycle_v3_lab\run_v3_validation.py

# 4. 检查实时服务健康与下游 MCP 兼容性
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8765/api/cycle-radar | Select-Object StatusCode
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8766/api/industries | Select-Object StatusCode
```

### 8.2 一键回滚至 Cycle V2.1 基线
完整升级前备份存放于 `C:\share\trade\themeflow\backups\20261126_pre_cycle_v3\`（269 个核心文件，不含 `.session*` 与大数据文件）：
```powershell
robocopy C:\share\trade\themeflow\backups\20261126_pre_cycle_v3 C:\share\trade\themeflow /E /XF *.session*
```
回滚后重跑 `cycle_cli run-daily --reseed` 并重启 `:8765` 与 `:8766` 即可恢复 V2.1。
