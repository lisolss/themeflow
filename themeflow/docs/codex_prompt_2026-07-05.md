# 给 Claude / Codex 的开发提示词：ThemeFlow 生命周期与题材二波融合

## 背景

ThemeFlow 是一个 A 股题材生命周期与交易信号系统。系统里“正式生命周期”负责描述题材阶段，例如 `seedling / ignition / main_wave / dormant / resurrection / fake_rebound / fading`；“题材二波”是核心 alpha，负责判断一个题材在第一波后沉寂，再次复燃时是否值得进入正式信号。

我们已经讨论并确认：不能把“通过回测解决二波问题”理解成“无论如何找一组参数证明它成立”。正确目标是用充分回测判断冰点到回暖、沉寂到复燃方向是否存在稳定可用的参数窗口。找不到稳定窗口时，结论就是暂不进入正式系统。

## 当前融合目标

请按下面边界理解系统改进：

```text
正式生命周期 = 状态框架
题材二波系统 = resurrection 核心决策引擎
active 二波参数 = 正式参数
shadow/backtest 参数 = 研究参数
GUI 应用参数 = 唯一进入正式系统的入口
```

生命周期仍然负责“题材处于什么阶段”。  
二波系统负责“这个 dormant/resurrection 机会是否值得进入正式信号”。

## 必须遵守的边界

1. 不要直接把 `dormancy_days_min` 从 30 硬改成 15。
2. 不要直接全局修改 ranker 权重来放大二波。
3. 不要让 Phase 1.5 / sentiment shadow 参数影响正式信号。
4. 不要让 GUI 的“二波筛选”变成另一套独立正式信号。
5. 不要用 MLCC 单一案例作为唯一验收标准。
6. 只有 GUI 明确应用后的 `data/parameter_registry/strategies/second_wave/active.json` 可以影响正式 resurrection 判断。

## 当前代码状态

已经实现或部分实现：

1. `LifecycleEngine._can_resurrect()` 已调用 `SecondWaveDecisionEngine.evaluate()`。
2. `themeflow.cli evaluate` 已从 active second-wave profile 读取参数。
3. 二波回测、GUI 参数卡片、应用参数、active screening 已有代码。
4. resurrection 信号的 `ranking_features` 可包含 `second_wave_decision`、`second_wave_profile_source`、`second_wave_params_hash`。

仍需完成：

1. 增加正式生命周期结论 vs active 二波结论的诊断对照。
2. 让 `fake_rebound / dormant_candidate` 进入二波参数化解释体系。
3. 将 Market Attention `blocked` 从默认硬阻断调整为风险项或可配置硬阻断。
4. `SecondWaveDecision` 增加 `priority_hint`、`trade_plan`、`risk_flags`、`hard_blockers`。
5. 正式信号增加顶层字段：
   - `second_wave_profile_hash`
   - `second_wave_score`
   - `second_wave_passed`
   - `second_wave_reject_reasons`
   - `second_wave_trade_plan`
   - `second_wave_priority_hint`
6. 工作台今日信号、信号中心正式信号、题材详情读取同一套正式信号结果。
7. GUI 明确展示 active profile 的来源回测、应用时间、收益、胜率、交易次数、最大回撤、profile hash。

## 对原 Claude 5 个改进方向的处理方式

原方向可以吸收，但不要按示例硬改：

1. `dormancy_days 30 -> 15`  
   改成 active profile 参数和回测遍历。当前建议遍历 `5, 10, 15, 20, 30, 45`。

2. `chip_cooling = 时间 + 回撤`  
   认可方向。先作为二波特征和参数进入回测，例如 `leader_drawdown_min`、`drawdown_cooling_weight`、`time_cooling_weight`。

3. `Market Attention blocked`  
   认可“静态 blocked 会误伤”的问题。但不要完全移除 blocked，应作为风险项/扣分项，只有 active profile 明确配置时才硬阻断。

4. `effective_score 时间衰减`  
   认可方向。先作为二波回测特征或参数实验，验证后再进入 active profile 或 effectiveness engine。

5. `ranker 权重调整`  
   暂不全局改。先让二波 decision 输出 `priority_hint` 和 `second_wave_score`，再由正式信号有限吸收。

## 建议实施顺序

### 阶段 1：诊断融合，不改正式输出

为每个 dormant/resurrection/fake_rebound/dormant_candidate 计算 `second_wave_decision_shadow`。

GUI 展示：

- 生命周期当前结论
- active profile 二波结论
- 冲突类型
- reject reasons
- params hash

验收：不改变工作台今日信号和信号中心正式信号。

### 阶段 2：active profile 接管 resurrection 门槛

完善 `SecondWaveDecision`：

- `passed`
- `score`
- `priority_hint`
- `trade_plan`
- `reasons`
- `reject_reasons`
- `risk_flags`
- `hard_blockers`
- `params_hash`
- `profile_source`

将 `blocked_by_attention` 改为风险项或可配置硬阻断。

### 阶段 3：正式信号统一

正式信号顶层携带二波字段。  
工作台、信号中心、题材详情读取同一套正式信号。  
二波筛选视图只作为解释/调试视图。

### 阶段 4：回测应用闭环

GUI 回测卡片展示：

- 回测时间段
- 回测开始/结束时间
- 收益
- 胜率
- 交易次数
- 最大回撤
- profile hash
- 是否可应用

点击应用后写入 active profile。下一次 evaluate 使用该 profile，并在信号中展示同一个 hash。

## 验收标准

架构验收：

- resurrection 正式判断由 active second-wave profile 控制。
- shadow/backtest 参数不能污染正式系统。
- 工作台、信号中心、题材详情展示同一套正式信号。
- 二波筛选只是解释/调试视图。

回测验收：

- 不以单点收益最高排序。
- 排名考虑稳定性、回撤、precision、recall、交易次数。
- 输出 T+3/T+5/T+10 交易流水。
- 输出 missed attribution。
- 明确数据完整性和不可补齐的数据边界。

GUI 验收：

- 可以看到 active profile。
- 可以看到该 profile 来源回测与收益指标。
- 可以看到每条 resurrection 信号为什么通过/拒绝。
- 可以看到二波交易计划，而不是只看到 T+3/T+5/T+10 汇总。

## 需要重点阅读的文件

- `C:\share\trade\themeflow\docs\improvement_plan_2026-07-05.md`
- `C:\share\trade\themeflow\themeflow\lifecycle\engine.py`
- `C:\share\trade\themeflow\themeflow\second_wave\decision.py`
- `C:\share\trade\themeflow\themeflow\second_wave\parameters.py`
- `C:\share\trade\themeflow\themeflow\evaluator\pipeline.py`
- `C:\share\trade\themeflow\themeflow\gui\service.py`
- `C:\share\trade\themeflow\themeflow\gui\static\app.js`
- `C:\share\trade\themeflow\data\parameter_registry\strategies\second_wave\active.json`

## 开发要求

1. 先补测试，再改代码。
2. 每一步保持现有正式系统可运行。
3. 不要删除 shadow/backtest 研究能力。
4. 不要让 sentiment shadow 参数进入 active second-wave profile。
5. 如果发现现有实现已经完成某项，不要重复实现，改为补测试和 GUI 展示。
6. 如果遇到和本提示词冲突的旧计划，以本提示词和修订后的 improvement plan 为准。

## 给 Claude 的讨论问题

请重点帮我审查：

1. `SecondWaveDecision` 的字段设计是否足够支撑正式信号统一？
2. `blocked_by_attention` 从硬阻断改成风险项是否会放大误报？如何用参数控制？
3. `fake_rebound` 是否应该完全交给二波决策，还是保留生命周期硬过滤？
4. 工作台/信号中心/题材详情统一读取正式信号时，是否还需要保留“二波筛选”切换？
5. active profile 应该如何记录来源回测指标，才能避免误应用坏参数？

请不要直接按旧计划硬改阈值。先围绕“生命周期 + 二波 active profile 融合”评估架构和实现缺口。
