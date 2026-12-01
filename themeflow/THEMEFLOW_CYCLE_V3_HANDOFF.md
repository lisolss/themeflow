# ThemeFlow Cycle V3 跨会话交接与 Claude Code 复审手册

> **更新时间**：2026-11-26  
> **详细技术白皮书与回测全表**：[`docs/2026-11-26-cycle-v3-upgrade.md`](file:///C:/share/trade/themeflow/docs/2026-11-26-cycle-v3-upgrade.md)  
> **前代文档**：[`THEMEFLOW_CYCLE_V2_HANDOFF.md`](file:///C:/share/trade/themeflow/THEMEFLOW_CYCLE_V2_HANDOFF.md)（已归档指向 V3）

---

## 一、实盘运行状态（2026-11-26 实测全部在线）

| 检查项 | 实测状态 |
| --- | --- |
| **L1 全市场周期雷达 (`:8765`)** | 在线 (`http://127.0.0.1:8765/`)，已升级为 **ThemeFlow V3 · 周期/成长分治雷达（双基准）**，覆盖 110 赛道 / 5,246 股 |
| **L2 自选行业驾驶舱 (`:8766`)** | 在线 (`http://127.0.0.1:8766/`)，7 个活跃自选行业，展示双基准 RS、3Y 拥挤、原生 F10、L2 研报/信号与真流通市值中军 |
| **Trade Hub (`:8888`)** | 原进程 untouched（HTTP 200） |
| **原生 F10 三表缓存** | `data/cycle/f10_native_cache_v3.json`（48.8 MB，覆盖 `2016_Q1 ~ 2026_Q3` 共 43 季度，`load_errors = []`） |
| **生产 PIT 回测快照** | `data/cycle/backtest_pit_v3_latest.json`（`2019-07-01 ~ 2026-11-26`，380 周 × 110 赛道） |
| **单元测试** | `50 passed`（`test_cycle_v2.py` + `test_opportunity_*` + `test_scheduler.py`） |
| **下游 MCP & 安全红线** | `trade_research_mcp.adapters.themeflow` 正常；`reports` NTFS Junction (`-> F:\share\trade_data\themeflow_reports`) 完整；`Qeyes/` 与 `.session*` 零改动 |
| **V2.1 回滚备份** | `C:\share\trade\themeflow\backups\20261126_pre_cycle_v3\`（269 文件） |

---

## 二、Cycle V3 核心成果一句话速览

1. **修复 `-15.7%/yr` 龙头选股 Bug + 跨交易所换手率 100× 量纲 Bug**：从 `amt20`（误选高换手爆炒票）改为跨沪深科创零误差归一化的 **PIT 真流通市值前 5 中军**（`牧原股份 1967亿`、`美的集团 6652亿`、`寒武纪 4794亿`、`宁德时代 9154亿`、`药明康德 3906亿`）。
2. **修复 F10 静默归零与截断**：原生读取 `2016–2026` 43 季度三表 CSV（真实公告日期 + CapEx 3 季回退），永不静默吞错。
3. **`V3_F` 周期/成长分治取代旧 V2.1 负 Alpha 规则**：删除 `跌市抗跌率`、`成交额脉冲唤醒` 与 `短期暴跌直接证伪`；8.5 年扣费 20bps 后 **`V3_F [CAP_LEAD]` 总收益 `+67.6%` (`+6.46%/yr`, MDD `-25.3%`)**，对比旧 V2.1 `-16.9%` (`-2.21%/yr`) 提升 **`+8.67%/yr`**，并自 **2020 年起连续 7 个自然年跑赢真市值中军基准**。
4. **生产 `backtest-pit` 价差转正**：`trend_sustaining` T+60 `+1.22%`、`early_inflection` `+0.39%` vs `falsified` `-1.20%`（中位数 `-2.46%`、胜率 `39.8%`），多空价差 `+2.42%`。
5. **L2 `hyty` 研报密度与电报催化闭环打通**：7 个自选行业电报/信号匹配条数从 V2.1 的 `0` 条恢复至 `10 ~ 1,123` 条，且实时捕获 `商业航天 (22 vs 9)`、`物理AI (88 vs 47)`、`AI电力缺口 (8 vs 1)` 研报激增。

---

## 三、常用运维命令

```powershell
Set-Location C:\share\trade\themeflow
$py = "C:\share\trade\themeflow\.venv-runtime\Scripts\python.exe"

# 1. 盘后日常运行（复用 f10_native_cache_v3.json，全流程约 30~60s）
& $py -X utf8 -m themeflow.cycle_cli run-daily --project-root C:\share\trade\themeflow --phase post_market

# 2. 含周度 Delta 复核与强制重算状态机
& $py -X utf8 -m themeflow.cycle_cli run-daily --project-root C:\share\trade\themeflow --phase post_market --reseed --with-weekly-delta

# 3. 运行生产内置三基准 PIT 回测（默认 2019-07-01 至今）
& $py -X utf8 -m themeflow.cycle_cli backtest-pit --project-root C:\share\trade\themeflow --start-date 2019-07-01
```

---

## 四、给 Claude Code 的复审 Prompt（可直接复制发送）

> 请你以独立量化研究员与系统架构师视角，对 `C:\share\trade\themeflow\` 刚刚完成的 **Cycle V3 升级** 进行严格独立复审（承接你此前的 `docs/2026-11-26-cycle-v2-oos-validation.md`）：
>
> 1. 先阅读 `C:\share\trade\themeflow\docs\2026-11-26-cycle-v3-upgrade.md`，重点核对其中对你上一份 OOS 报告指出的 3 处问题（`med_yoy == 0.0` 静默吞错、池化 RankIC vs 横截面月度 IC、微盘等权 vs 流通市值中军）是否属实；
> 2. 重点审计 `themeflow/cycle/market_structure.py`（特别是跨交易所 `turnover` 量纲归一化与 2026-05 后动态复权市值是否存在任何隐蔽前视泄露）、`themeflow/cycle/f10_gauge.py`（43 季度原生 PIT 公告日期与 CapEx 回退逻辑）、`themeflow/cycle/state_machine.py`（`V3_F` 分治规则是否存在过拟合风险）；
> 3. 直接运行 `cycle_cli backtest-pit --start-date 2019-07-01` 与 `F:\share\trade_data\research\cycle_v3_lab\run_v3_validation.py` 独立核验报告中的所有收益、超额、胜率与分年度数据，检查是否存在未暴露的漏洞、参数过拟合或可进一步提升的实证方向（如 `expectation_expansion` 短端均值回归、`expectation_priced_in` 泡沫右尾截断、自选行业成分股纯度等）；
> 4. 严格只读验证，未经确认不要直接改生产代码或重启端口，输出结构化复审报告至 `C:\share\trade\themeflow\docs\`。
