# ThemeFlow V2（预期先行与证伪剔除版）跨会话快速交接手册

> **[已升级至 Cycle V3]** 本文档记录 Cycle V2.1 历史基线。最新实盘系统与 8.5 年净收益实证、Claude Code 复审指南请以 [`THEMEFLOW_CYCLE_V3_HANDOFF.md`](file:///C:/share/trade/themeflow/THEMEFLOW_CYCLE_V3_HANDOFF.md) 及 [`docs/2026-11-26-cycle-v3-upgrade.md`](file:///C:/share/trade/themeflow/docs/2026-11-26-cycle-v3-upgrade.md) 为准。
>
> 更新时间：2026-11-26  
> 本次改造将 `C:\share\trade\themeflow\` 从“电报短线高频拼词 + 松鼠症剪报流水线”彻底重构为**纯中长线（2周~3个月）行业周期追踪与预期演变系统**。**严禁且绝不输出任何个股技术面买卖点或止损位**。

---

## 一、快速状态总览（2026-11-26 实测通过）

| 检查项 | 实测结果 |
| --- | --- |
| **L1 全市场雷达服务 (`:8765`)** | 在线 (`http://127.0.0.1:8765/`)，默认首页为「行业周期雷达 (L1)」，覆盖 **110** 个标准赛道、**5,246** 只无缝拼接个股 |
| **L2 自选深度驾驶舱 (`:8766`)** | 在线 (`http://127.0.0.1:8766/`)，深度追踪 **7** 个自选行业，展示 L1→L4 预期阶梯、F10 双面锚、每周 Delta 与核心中军 RS/YoY |
| **Trade Hub (`:8888`)** | 原进程 untouched，在线 (`HTTP 200`) |
| **科创板 `688*` 行情补丁** | 已落地 `data/cycle/supplement_bars/`，首轮 TDX 回补成功 **749** 只（1,109 候选中），彻底修复 `market/d/` 无 `688*` 盲区 |
| **历史噪声治理** | `pending_verifications.json` 已归档旧积压假设为 `unverified`，每行业收敛为 **2~4** 条核心里程碑；`themes_current.json` 已收敛为 **110** 条纯净赛道（旧 6,727 条备份于 `themes_current.legacy_backup.json`） |
| **后台调度调整** | 启用 `ThemeFlow-PreMarket`、`ThemeFlow-PostMarket (16:25)`、`ThemeFlow-TelegramFetch (每30分钟仅拉取不跑LLM)`；停用短线任务 `ThemeFlow-Intraday`、`ThemeFlow-SecondWaveRefresh`、`ThemeFlow-LLMPreReview` |
| **备份与回滚基线** | `C:\share\trade\themeflow\backups\20261126_pre_cycle_v2\`（193 个核心文件，不含 `.session*`） |

---

## 二、7 个活跃自选行业首轮实测快照 (`as_of = 2026-11-25`)

> 全市场 MA60 宽度：**8.0%** | 110 赛道分布：`bottom_clearance=62`, `early_inflection=7`, `expectation_expansion=0`, `trend_sustaining=6`, `trend_cooling=9`, `expectation_priced_in=0`, `falsified=26`

| 自选行业 | 周期类型 | 当前阶段 | 连续周 | 预期阶梯 | RS20 / RS60 | 核心中军 RS20 | F10 双面锚 | 周度 Delta |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **猪肉** | cyclical | `trend_sustaining` (趋势持续) | 12w | L3 订单/预告 | +5.2% / +9.2% | +12.1% | 低谷出清背书 | `strengthening` |
| **电力** | cyclical | `trend_sustaining` (趋势持续) | 1w | L3 订单/预告 | -1.6% / +1.4% | +2.5% | 低谷出清背书 | `stable` |
| **AI电力缺口，自建电厂** | secular | `early_inflection` (早期反转试探) | 4w | L3 订单/预告 | -6.9% / -5.4% | -1.6% | 低谷出清背书 | `stable` |
| **创新药** | secular | `falsified` (反转证伪/破位) | 2w | L3 订单/预告 | -7.1% / -5.2% | -2.7% | 边际企稳初现 | `stable` |
| **物理AI** | secular | `falsified` (反转证伪/破位) | 2w | L3 订单/预告 | -7.6% / +1.6% | -7.0% | 边际企稳初现 | `stable` |
| **人工智能** | secular | `falsified` (反转证伪/破位) | 2w | L3 订单/预告 | -10.6% / -4.7% | -12.9% | 低谷出清背书 | `stable` |
| **商业航天** | secular | `falsified` (反转证伪/破位) | 2w | L3 订单/预告 | -12.5% / -9.3% | -13.2% | 低谷出清背书 | `stable` |

> 注：科技/高贝塔自选行业当前处于弱市回调破位后的 `falsified` 观察位；状态机为**可逆设计**，后续只要满足龙头率先走强/跌市抗跌/信念突破，将自动重新触发 `early_inflection`。

---

## 三、常用运维命令（统一入口 `themeflow.cycle_cli`）

请在 `C:\share\trade\themeflow` 目录下使用专用运行环境 `C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe -X utf8`：

```powershell
# 1. 手动补全科创板 688* 日K线
.\.venv-runtime\Scripts\python.exe -X utf8 -m themeflow.cycle_cli sync-bars --project-root .

# 2. 日常跑批（L1雷达 + L2深跟 + 报告生成；周一~周四自动跳过LLM周度Delta）
.\.venv-runtime\Scripts\python.exe -X utf8 -m themeflow.cycle_cli run-daily --project-root . --phase post_market --with-weekly-delta-auto

# 3. 强制执行一次含周度 Delta 复核的全量刷新
.\.venv-runtime\Scripts\python.exe -X utf8 -m themeflow.cycle_cli run-daily --project-root . --phase post_market --with-weekly-delta

# 4. 历史 PIT 回测验证
.\.venv-runtime\Scripts\python.exe -X utf8 -m themeflow.cycle_cli backtest-pit --project-root . --start-date 2024-11-01
```

---

## 四、已知可继续打磨的小点（供下个会话优先跟进）

1. **周度 Delta 的电报输入路径与 LLM 密钥显式配置**：
   - `configs/themeflow.json` 中历史电报根目录位于 `F:/share/trade_data/info/telegram_messages`（以及 `C:/share/tools/telegram_messages`），而当前 `weekly_delta.py` 的 `collect_high_threshold_tg_items()` 默认仅读取 `data/telegram/*.jsonl` 和 `data/opportunity/evidence_units.jsonl`，导致首轮 `raw_matched_tg_count = 0`；
   - 此外本次运行未检测到 `configs/llm_secrets.local.json` 或环境变量 `TRADE_DEEPSEEK_BASE_URL` / `TTTTTT_API_KEY`，故自动平稳回退至 `deterministic_fallback`。后续只需读取 `configs/themeflow.json` 的 `human_pre_review_news_sources` 并补齐本地 LLM 密钥即可激活每日/每周高阈值电报摘要。
2. **科创板之外少量失败代码（360 只）诊断**：`sync-bars` 的 1,109 个候选中 749 只成功、360 只失败（主要为北交所 `4*/8*/920*` 或已退市代码在 pytdx 的市场标志/无日线所致），不影响主板/创业板/科创板主线计算。

---

## 五、新会话一键交接 Prompt（可直接复制给下一个对话）

> 请先阅读以下两份文档恢复 ThemeFlow V2 的完整设计、工程约束与运行基线：
> 1. `@C:\share\trade\themeflow\THEMEFLOW_CYCLE_V2_HANDOFF.md`
> 2. `@C:\share\trade\themeflow\docs\2026-11-26-cycle-v2-refactor.md`
>
> 请严格遵守双会话与共享底座红线：绝不修改 `Qeyes/`、`f10/`、`hyty/`、`trade_hub/`，绝不触碰 Telegram `.session` 文件，绝不破坏 `themeflow\reports` NTFS Junction，且绝不向系统添加个股技术面买卖点或止损价格。
> 当前 `:8765` (L1 全市场行业周期雷达) 与 `:8766` (L2 自选深度驾驶舱) 均已上线。本轮请优先核查并推进：1) 打通 `weekly_delta.py` 对 `F:\share\trade_data\info\telegram_messages` 的高阈值筛选与 Magpie LLM 密钥接入验证；2) 连续追踪当前 L1 `early_inflection` 候选（家用电器、水力发电、AI电力缺口等）与 L2 `falsified` 行业后续反转重入表现。
