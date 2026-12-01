# 2026-07-07 题材二波回测就绪度修复记录

## 本轮目标

- 尽量修复系统能自行修复的数据缺口。
- 处理非交易日信号污染。
- 不做 T+10 回测，只验证 T+3/T+5。
- 跑一轮诊断型完整回测，判断当前数据是否具备较准确的二波回测条件。

## 已修复问题

### 1. 非交易日信号污染

正式 `second-wave-backtest` 已接入 benchmark 交易日历过滤。

本轮窗口 `2026-05-01` 到 `2026-07-02`：

- 原始源信号：1430
- 过滤后源信号：518
- 剔除非交易日信号：912
- 剔除日期：
  - `2026-06-19`: 904
  - `2026-05-23`: 6
  - `2026-05-24`: 1
  - `2026-06-07`: 1

### 2. T+10 不再默认参与

CLI 和 GUI 默认周期均为 `T+3/T+5`。`T+10` 仍可手动选择，但本轮没有参与诊断回测。

### 3. 股票池 outcome 判定过严

修复前，板块股票池中只要有一个股票缺少可用日线或未来数据，整条样本就会被标记为 `insufficient_future_data`，导致大板块样本被过度丢弃。

修复后规则：

- benchmark 必须完整。
- `sector_coverage`（板块等权池覆盖率）不低于 0.70。
- `leader_coverage`（龙头池覆盖率）不低于 0.60。
- 覆盖达标但存在少量缺失时，样本仍为 `complete`，并写入 `partial_pool_coverage`。
- 样本增加覆盖诊断字段：`sector_coverage`、`leader_coverage`、`sector_valid_count`、`sector_total_count`、`leader_valid_count`、`leader_total_count`。

## 修复效果对比

同一窗口：`2026-05-01` 到 `2026-07-02`，周期：`T+3/T+5`。

| 指标 | 修复前 | 修复后 |
|------|--------|--------|
| samples_count | 1036 | 1036 |
| complete_samples_count | 612 | 1022 |
| incomplete_samples_count | 424 | 14 |
| missing_outcome | 424 | 14 |
| too_many_immature_outcomes | 有 | 无 |
| 非交易日剔除 | 912 | 912 |

## 最终诊断回测

Run:

- `reports/backtest/second_wave/second_wave_20260707_025301`

命令核心参数：

```powershell
.\.venv-runtime\Scripts\python.exe -m themeflow.cli second-wave-backtest `
  --project-root C:\share\trade\themeflow `
  --config C:\share\trade\themeflow\configs\themeflow.json `
  --horizons 3,5 `
  --sample-scope all `
  --optimizer-mode coarse_to_fine `
  --max-combinations 20000 `
  --max-workers 10 `
  --parallel-backend process `
  --start-date 2026-05-01 `
  --end-date 2026-07-02
```

结果摘要：

- 状态：`completed`（完成）
- 周期：`T+3/T+5`
- 参数组合：11664
- 并行：`process`，`max_workers=10`，`chunksize=128`
- 样本：1036
- 完整样本：1022
- 缺 outcome：14
- 部分股票池覆盖但可用样本：410
- 部分覆盖样本最低 `sector_coverage`：约 0.708

当前最佳 profile 摘要：

- `params_hash`: `c7e9eba33240`
- `selected_count`: 8
- `avg_primary_excess`: 0.131095
- `avg_leader_excess`: 0.170176
- `resurrection_precision`: 1.0
- `fake_rebound_filter_rate`: 1.0
- `max_drawdown`: 0.0

注意：这只是诊断结果，不代表可以直接应用。是否应用 active profile 仍必须经过质量门槛、固定案例复核和交易流水检查。

## 当前是否具备准确回测条件

结论：基本具备诊断型 T+3/T+5 二波回测条件，但还不是“完全无保留可应用”的生产级结论。

可以支撑的部分：

- 交易日历已过滤非交易日污染。
- 000905 benchmark 可用，日线最新到 `2026-07-06`。
- T+3/T+5 outcome 完整率已达到 1022/1036。
- 并行优化可用，11664 组合完成评估。
- 回测产物有数据审计、参数组合、样本文件、推荐 profile 和归因文件。

仍需保留风险提示：

- `historical_backfill_proxy`：部分历史源信号来自 effectiveness history 代理，不等同于当日原生二波日报。
- `partial_native_source_coverage`：原生二波报告日期覆盖不足。
- `effectiveness_as_of_filtered_future_history`：系统已做截至时间过滤，这是保护性告警，不是阻断。
- 410 条完整样本使用了部分股票池覆盖，虽然覆盖率达标，但仍应在报告中作为质量字段展示。
- 固定验证案例尚未补齐，不能只依赖单次窗口最优参数。

## 验证

已通过：

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_replay
.\.venv-runtime\Scripts\python.exe -m unittest `
  tests.test_second_wave_backtest.SecondWaveBacktestTests.test_samples_keep_outcome_pool_coverage_diagnostics `
  tests.test_second_wave_backtest.SecondWaveBacktestTests.test_samples_classify_scopes_and_audit_missing_inputs_by_horizon `
  tests.test_second_wave_backtest.SecondWaveBacktestTests.test_engine_filters_non_trading_day_source_signals `
  tests.test_second_wave_backtest.SecondWaveBacktestTests.test_cli_second_wave_backtest_defaults_to_t3_t5 `
  tests.test_second_wave_backtest.SecondWaveBacktestTests.test_second_wave_gui_task_command_uses_run_options
.\.venv-runtime\Scripts\python.exe -m py_compile `
  themeflow/backtest/replay.py `
  themeflow/outcome/collector.py `
  themeflow/schemas.py `
  themeflow/second_wave/samples.py
```

