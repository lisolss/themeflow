# ThemeFlow 数据巡检报告（2026-11-27）

> 巡检基准时间：2026-11-27 18:13（CST） | 仅做只读盘点，未修改源码/配置。

## 一、核心异常与断更问题

### 1. 【P0】`PreMarket` / `PostMarket` 今日 `0x1` 崩溃，核心产出停在 11-26
- **计划任务现状**：
  - `ThemeFlow-PreMarket`（`08:50`）与 `ThemeFlow-PostMarket`（`16:25`）今日均以 **`0x1` 失败退出**，且 `data/logs/scheduler/` 下未生成 `pre_market_2026-11-27.log` / `post_market_2026-11-27.log`。
  - 按 `configs/scheduler.json` 重构定位，`ThemeFlow-Intraday`、`ThemeFlow-LLMPreReview`、`ThemeFlow-SecondWaveRefresh` 已处于 `Disabled` 状态（最后运行于 `2026-11-26`）。
  - `ThemeFlow-TdxServerRefresh`（`15:20`）与 `ThemeFlow-TelegramFetch`（`18:00`）正常 `0x0`。
- **直接根因**：
  - 11-26 更新的 `scripts/pre_market.ps1` 与 `scripts/post_market.ps1`（第 11–14 行）调用了 `Resolve-ThemeFlowRoot` 与 `Resolve-ThemeFlowPython`，但 `scripts/scheduler_common.ps1`（`2026-08-08`）中**不存在这两个函数**，导致 PowerShell 脚本在写日志前即抛出 `CommandNotFoundException` 退出。
- **数据停滞清单（最新均停在 `2026-11-26 17:16`）**：
  - `data/cycle/l1_radar_latest.json`、`l2_watched_latest.json`、`track_states.json`、`backtest_pit_v3_latest.json`
  - `data/state/themes_current.json`
  - `data/opportunity/stage_shadow_latest.json`
  - `reports/daily/2026-11-26/report.md`、`reports/opportunity/2026-11-26/report.md`
  - `reports/gui/llm_pre_review_latest.json`（停在 `2026-11-26 09:23`）
  - **下游连锁**：`F:\share\trade_data\hotspot\reports\latest_data\04_opportunity_report.md` 今日被迫复用 11-26 报告；`08_intraday_ignition_and_second_wave.json` 中 `themeflow_second_wave` 候选为空、`themeflow_t1_outcomes` 停在 `2026-11-25`（`valid_evaluated: 0`）。

### 2. 中观高频与缓存/存储瓶颈
- **宏观序列断档**：`data/cycle/hf/macro/hog_capacity.csv` 仅 **62 字节**（只有 `2025-07, 2025-08, 2025-10` 3 行，停更逾 1 年）；`electricity.csv` 截至 `2026-10`。
- **绕过 `market/d/` 的重复日线补采**：因 `Qeyes/Qbase.py` 漏掉科创板等号段，`themeflow` 在 `data/cycle/supplement_bars/` 自行补采了 `749` 只个股日线（截至 `2026-11-26`）。
- **大体积文件与旧库**：
  - `data/cycle/f10_native_cache_v4.json` 达 `119.2 MB`（`11-27 14:48` 刷新）、`f10_native_cache_v3.json` `48.9 MB`、`telegram/messages/Financial_Express.json` `104.3 MB`、`reports/cold_start/all_summary_deduped_sandbox.json` `253.5 MB`。
  - `data/themeflow.db`（`69.7 MB`）自 `2026-06-20` 起未再写入。
  - `reports/intraday/`（Junction 至 F 盘）累计 `3,971` 个文件，暂缺自动过期清理任务。

## 二、今日仍有刷新的模块
- `data/cycle/f10_native_cache_v4.json`（`14:48`）、`fund_holdings_cache.json`（`14:32`）、`hf/futures/*.csv`（`14:32`）、`zygc_cache.json` / `csi_cons/`（`12:41`）、`theme_discovery/capital_persistence.json`（`09:45`）、`telegram/`（`18:00`）、`runtime/tdx_server_pool.json`（`15:20`）。
- Web 控制台 `:8765` 与 `:8766` 在线。
