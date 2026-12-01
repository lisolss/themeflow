# ThemeFlow V4 验证清单（给 Gemini，2026-11-27）

**分工**：Gemini 只运行、只读、只汇报，**不改任何代码、配置、数据**。发现问题把原始输出贴回来，由 Claude 修。
**输出目录**：`F:\share\trade_data\research\cycle_v4\gemini_run\`（脚本会自动创建）。
**汇报文件**：`gemini_run\report_2026-11-27.md`，按第 D 节的格式填写。

**禁止事项**
- 不要手动运行 `cycle_cli run-daily`（会提前替换在线看板，用户还没同意）。如果 16:25 计划任务失败，只汇报，不要用 `--reseed` 或其他参数重跑。
- 不要改 `C:\share\trade\Qeyes\`、`f10`、`hyty`、`trade_hub`、`trade_research_mcp`；不要碰 Telegram `.session` 文件；不要动 `themeflow\reports` 链接。

所有命令都在这个目录下运行：

```
cd C:\share\trade\themeflow
```

---

## A. 现在就可以做（16:25 之前）

### A1 单元测试（必须全部通过）

```
.\.venv-runtime\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp="C:\share\trade\.pytest_tmp_run" tests\test_cycle_v4_p2.py tests\test_cycle_v4_p1.py tests\test_cycle_v4.py tests\test_cycle_v2.py
```

预期（2026-11-27 10:30 修复后更新）：`test_cycle_v4_p2.py` 6 项、`test_cycle_v4_p1.py` 19 项、`test_cycle_v4.py` 6 项、`test_cycle_v2.py` 8 项，共 39 项全部通过。有失败的，把失败用例名和完整报错贴回来。**A1 需要按修复后的代码重跑一次。**

### A2 全量测试（只汇报，不要求全过）

```
.\.venv-runtime\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp="C:\share\trade\.pytest_tmp_run" tests
```

记录通过数/失败数和失败用例名。重点看 `test_gui_servers*`、`test_maintenance*` 有没有因为看板改动而失败。

### A3 期货与月度数据联网取数

```
.\.venv-runtime\Scripts\python.exe -X utf8 -c "from themeflow.cycle.hf_indicators import sync_hf_indicators; import json; print(json.dumps(sync_hf_indicators('.'), ensure_ascii=False))"
```

预期：`ok` 里 8 项（LH0、RB0、CU0、AL0、FG0、EC0、hog_capacity、electricity），`errors` 为空。会在 `data\cycle\hf\` 写入 CSV（盘后任务本来也会写，不算改动）。有错误的，把 `errors` 原样贴回来。

### A4 新闻去重抽查材料

```
.\.venv-runtime\Scripts\python.exe -X utf8 F:\share\trade_data\research\cycle_v4\gemini\dedup_dump.py 2026-11-26
```

生成 `gemini_run\dedup_check_2026-11-26.md`，列出猪肉、商业航天、人工智能、特种钢、鸡肉近 4 周的每个"事件"和合并进去的原始消息。请逐个阅读并统计：

| 赛道 | 事件数 | 合并错（不同的事被合成一个） | 漏合并（同一件事被拆成多个） | 备注 |
|---|---|---|---|---|

判断标准：同一政策、同一数据发布、同一公司公告的多篇转载算"同一件事"；同一方向但不同的事实（比如"猪价上涨"和"能繁母猪去化"）算不同的事。

---

## B. 16:25 盘后任务跑完之后

今天的盘后任务比平时慢：要重建 F10 缓存（几分钟）、所有赛道按新规则重算一次（约 3 分钟）、联网取数（最多约 5 分钟），周五还会跑周度复核。**预计 17:00 前完成。**

### B1 看日志

日志：`data\logs\scheduler\post_market_2026-11-27.log`

检查：
- 有 `[cycle_v4] E1 data_start=2026-04-10 v4_ready=2026-07-03`
- 有 `[cycle_v4] hf sync ok=[...] errors=[...]`，记下 errors 内容
- 没有 `Traceback`；最后输出的 JSON 里有 `track_cards_written: 110`、`params_hash`、`forward_log`

### B2 自动检查

```
.\.venv-runtime\Scripts\python.exe -X utf8 F:\share\trade_data\research\cycle_v4\gemini\check_post_market.py
```

逐项打印 PASS/FAIL，并写 `gemini_run\check_post_market_<日期>.json`。"必须"项应全部 PASS，包括：110 个赛道、全部用 V4 规则、新闻层起判日 2026-07-03、参数为冻结版、周快照已写入、6 个期货有数据、状态文件版本、F10 缓存签名 `v4sq2`、110 张跟踪卡、没有"维持当前周期阶段"。

说明：
- 周快照按"本周五或之后的第一次运行"写入；即使 16:25 时最新行情还是周四的，也会写（日期标为周四）。
- 阶段分布和镜像演练（观察池 95 / 反转预期 7 / 确认 1 / 景气延续 3 / 休整 1 / 过热 3）会有差别，因为线上有科创板补充行情和新的期货数据。差别本身不算失败，把实际分布记下来即可。

### B3 看板（浏览器）

- **:8765**：标题是"ThemeFlow V4 · 行业反转跟踪"；四个面板依次为"反转榜""景气延续 / 休整""强势榜（非反转）& 已剔除""过热榜"；顶部信息行有"新闻数据自 2026-04-10，2026-07-03 起判断"。截图保存到 `gemini_run\`。
- **:8766**：能正常打开；7 个自选行业的阶段会和昨天不同（比如创新药不再是"景气延续"），这是预期内的，记下每个自选行业的新阶段。
- 两个看板如果打不开或控制台报错，把报错贴回来。

---

## C. 已知、不需要汇报的情况

- `test_cycle_v2.py` 里 F10 原生三表用例的 Q3 期望值已改为单季口径（毛利 4.97、营收 0.70），这是 P0 的有意改动。
- 商业航天不在反转榜：已知的规则取舍（常年高热的行业升温不明显），在前瞻期观察。
- `backtest-pit` 仍是旧规则，不用运行。

---

## D. 汇报格式（`gemini_run\report_2026-11-27.md`）

```
## A1 单元测试：通过 x / 失败 y（失败用例：...）
## A2 全量测试：通过 x / 失败 y（失败用例：...）
## A3 取数：ok = [...]；errors = {...}
## A4 去重抽查：（表格）
## B1 日志：起判日行 有/无；hf sync errors = ...；Traceback 有/无
## B2 自动检查：必须项失败 n 个（逐条列出）；阶段分布 = {...}
## B3 看板：8765 标题/面板/信息行 正常/异常；8766 正常/异常；自选行业新阶段 = {...}
## 其他异常：
```
