# 2026-07-06 题材二波截至时间审计

## 背景

本次审计对应 07-06 改进计划里的缺口 B：历史有效性样本必须遵守统一的“截至时间”合约，避免回测或历史评估消费信号触发之后的样本。

修复前风险点：

- 正式评估路径的 `EffectivenessHistoryIndex.candidates_for()` 只按题材名、事件类型、概念匹配历史样本，没有传入截至时间。
- 二波样本路径已有局部日期过滤，但没有统一合约，也没有常驻审计字段证明过滤结果。

## 已完成改动

- 新增 `themeflow/effectiveness/as_of.py`，统一处理有效性历史样本的截至时间过滤。
- 正式评估路径 `themeflow/evaluator/summary.py` 已接入 `as_of`：
  - 题材条目优先使用 `as_of`、`triggered_at`、`timestamp`、`event_time`、`event_times`。
  - 否则使用摘要级 `as_of`、`timestamp`、`generated_at`、`evaluated_at`。
- 二波样本路径 `themeflow/second_wave/samples.py` 已接入同一过滤函数，并在样本和数据审计里写入：
  - `effectiveness_as_of`
  - `effectiveness_history_total_count`
  - `effectiveness_history_used_count`
  - `effectiveness_history_excluded_count`
  - `effectiveness_history_future_or_same_day_count`
  - `effectiveness_history_as_of_violations_count`
  - `effectiveness_as_of_audit`

## 测试

已通过：

```powershell
.\.venv-runtime\Scripts\python.exe -m unittest tests.test_effectiveness_as_of tests.test_theme_memory_effectiveness tests.test_second_wave_backtest.SecondWaveBacktestTests.test_engine_reconstructs_missing_second_wave_features_for_thin_resurrection_signals -v
```

结果：8 个测试通过。

覆盖点：

- 正式评估路径会排除等于或晚于信号触发日的有效性历史样本。
- 二波样本路径会排除等于或晚于信号触发日的有效性历史样本。
- 二波数据审计会汇总未来/当天历史样本过滤数量和违规数量。
- 既有二波特征重建回归测试通过。

## 修复后诊断回测

新诊断 run：

- `reports/backtest/second_wave/second_wave_20260706_111629`
- 时间段：2026-06-15 至 2026-06-16
- horizon：T+3
- 样本范围：all
- 参数组合：11664

关键审计结果：

```json
{
  "effectiveness_as_of_audit": {
    "history_total_count": 876,
    "history_used_count": 876,
    "history_excluded_count": 0,
    "future_or_same_day_excluded_count": 0,
    "missing_date_count": 0,
    "violations_count": 0
  }
}
```

结论：这次修复后诊断跑没有发现有效性历史样本的前视污染。

## 与修复前同周期结果对照

修复前 run：

- `reports/backtest/second_wave/second_wave_20260702_080713`
- 时间段：2026-06-15 至 2026-06-16
- `effectiveness_as_of_audit`：无字段，属于修复前产物，无法证明是否无前视污染。

修复后 run：

- `reports/backtest/second_wave/second_wave_20260706_111629`
- `future_or_same_day_excluded_count=0`
- `violations_count=0`

指标对照：

| 指标 | 修复前 20260702_080713 | 修复后 20260706_111629 |
|------|------------------------|------------------------|
| 完整样本数 | 243 | 285 |
| 可用样本数 | 243 | 285 |
| 命中选中数 | 11 | 11 |
| 胜率 | 1.0 | 1.0 |
| 复燃精确率 | 1.0 | 1.0 |
| 复燃召回率 | 0.051643 | 0.044715 |
| 漏判数 | 202 | 235 |
| 平均主收益 | 0.122476 | 0.122468 |

说明：

- 修复后完整样本数增加，主要是本地行情数据已更新，不能把样本数变化简单归因为截至时间修复。
- 同周期内未发现有效性历史前视污染，因此这次高胜率不是由已检测到的有效性历史前视样本造成。
- 但召回率仍然很低，系统仍表现为“高精度、低召回”。这会进入缺口 A：假反弹 / 沉寂候选收编和漏判归因。

## 当前结论

缺口 B 的代码防护已完成，可以进入缺口 A。

需要注意：

- 修复前旧回测产物没有 `effectiveness_as_of_audit`，只能标记为“不可证明无前视污染”，不能继续作为严格可信基线。
- 新回测产物开始具备常驻审计字段，后续正式对比应优先使用 2026-07-06 之后生成的结果。
- Phase 1.5 情绪影子回测里记录的 T 日情绪代理前视偏差不属于本次正式二波有效性历史污染修复范围，仍需按影子验证边界单独看待。
