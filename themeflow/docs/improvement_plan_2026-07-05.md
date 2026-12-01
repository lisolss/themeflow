# ThemeFlow 正式生命周期与题材二波融合改进计划

生成日期：2026-07-05  
修订日期：2026-07-06  
修订来源：Codex 与用户讨论后，对 Claude 原改进计划进行架构边界校准。

## 0. 修订结论

【修改】本计划不再把问题定义为“直接修 5 个 Bug 并硬改阈值”。新的主线是：

正式生命周期系统继续负责“题材处于什么阶段”，题材二波系统负责“dormant/resurrection 机会是否值得进入正式信号”。

最终结构：

```text
题材证据 / 行情 / 新闻 / 龙头 / 扩散
        ↓
正式生命周期状态机
        ↓
遇到 dormant -> resurrection / dormant_candidate / fake_rebound
        ↓
调用 SecondWaveDecisionEngine
        ↓
输出正式信号 + 二波决策字段 + 过滤原因 + active profile hash + 交易计划
```

【保留】Claude 原计划对系统“过严、漏掉机会多”的诊断方向是有价值的。  
【修改】但 dormancy、chip cooling、blocked、effective score、ranker 权重等不应直接硬改为固定值，而应进入二波参数体系、回测体系或影子验证体系。  
【新增】只有 GUI 明确应用后的 active second-wave profile 可以影响正式 resurrection 判断；Phase 1.5 / sentiment shadow / 研究参数不进入正式信号。

## 1. 当前实现状态

### 已实现

1. `LifecycleEngine._can_resurrect()` 已经调用 `SecondWaveDecisionEngine.evaluate()`。
2. `themeflow.cli evaluate` 已能从 `data/parameter_registry/strategies/second_wave/active.json` 读取 active 二波参数。
3. 二波回测、参数卡片、GUI 应用参数、active screening 已有实现。
4. resurrection 信号的 `ranking_features` 中已经能包含 `second_wave_decision`、`second_wave_profile_source`、`second_wave_params_hash`。

### 仍未完成

1. 【新增】缺少“正式生命周期结论 vs active 二波结论”的并排诊断视图。
2. 【新增】`fake_rebound` / `dormant_candidate` 还没有完全进入二波 active profile 决策体系。
3. 【修改】Market Attention `blocked` 仍是二波决策中的绝对 reject，不符合“评分项而非硬阻断”的目标。
4. 【新增】`SecondWaveDecision` 还缺少 `priority_hint`、`trade_plan` 等正式信号需要的解释字段。
5. 【新增】正式信号缺少顶层标准字段：`second_wave_profile_hash`、`second_wave_score`、`second_wave_passed`、`second_wave_reject_reasons`、`second_wave_trade_plan`。
6. 【新增】工作台今日信号、信号中心正式信号、二波筛选视图仍有双轨痕迹，需要统一读取同一套融合结果。
7. 【新增】GUI 需要清楚显示当前正式系统正在使用哪个 active 二波 profile，以及来源回测、收益、胜率、交易次数、应用时间。
8. 【保留但清理】`LifecycleEngine` 中旧的 `_competition_released()`、`_effective_enough()`、`_chips_cooled()` 函数如已无调用，应删除或标注为 legacy，避免后续误用。

## 2. 核心原则

### 原则 1：二波 active profile 是 resurrection 正式判断依据

【新增】所有 `dormant -> resurrection` 相关判断必须读取当前 active second-wave profile，而不是在生命周期里写死：

- `dormancy_days_min`
- `dormancy_days_max`
- `chip_cooling_min`
- `effective_min`
- `historical_hit_min`
- `history_sample_min`
- `min_event_reaction_rs`
- `min_event_breadth`
- `pre_runup_max`
- `theme_rank_max`
- `capital_share_min`
- `second_wave_score_threshold`

### 原则 2：影子回测不进入正式系统

【新增】Phase 1.5、sentiment shadow、情绪窗口参数只做验证报告。  
只有 GUI 明确“应用”的 second-wave profile 才能写入 `data/parameter_registry/strategies/second_wave/active.json` 并影响正式生命周期。

### 原则 3：生命周期不是被弱化，而是参数化增强

【修改】生命周期仍然负责状态语言和状态账本：

- `watching`
- `ignition`
- `main_wave`
- `dormant`
- `resurrection`
- `fake_rebound`
- `fading`

但 resurrection 的核心判断应变成：

```text
lifecycle evidence + active second-wave profile -> SecondWaveDecision
```

### 原则 4：正式信号统一

【新增】工作台今日信号、信号中心正式信号、日报、题材详情应读取同一套正式信号结果。  
“二波筛选”可以保留，但定位是解释/调试视图，不是另一套正式结果。

## 3. 对 Claude 原 5 个方向的吸收方式

### 3.1 dormancy_days 30 -> 15

【修改】不直接硬改为 15。  
`dormancy_days_min` 已纳入 second-wave active profile，应通过回测和 GUI 应用决定。当前可遍历值应包含：

```text
5, 10, 15, 20, 30, 45
```

验收方式：回测证明某个窗口稳定，而不是单例 MLCC 成立。

### 3.2 chip_cooling 改成回撤 + 时间

【保留】方向认可。  
【修改】先作为二波特征和回测参数进入，不直接替换所有生命周期逻辑。

建议特征：

- `time_cooling_score`
- `drawdown_cooling_score`
- `leader_drawdown`
- `chip_cooling_score`

建议参数：

- `time_cooling_weight`
- `drawdown_cooling_weight`
- `leader_drawdown_min`
- `leader_drawdown_max`
- `chip_cooling_min`

### 3.3 Market Attention blocked

【保留】“静态 blocked 可能误伤上升支线”的判断。  
【修改】不能继续作为二波绝对阻断。应改为二波评分项或风险标记：

- `blocked_by_attention`: 风险标记
- `attention_released`: 加分项
- `theme_rank`
- `capital_share`
- `strongest_theme_gap`
- `rising_attention_delta`

只有缺少核心证据、数据不完整、或 fake rebound 高风险，才应硬阻断正式 BUY。

### 3.4 effective_score 时间衰减

【保留】方向认可。  
【修改】先进入二波回测特征实验，验证有效后再成为 active profile 参数或 effectiveness engine 默认逻辑。

建议参数：

- `effectiveness_half_life_days`
- `same_theme_weight`
- `same_event_type_weight`
- `concept_jaccard_weight`
- `attention_state_weight`

### 3.5 ranker 权重调整

【修改】先不要全局改 `SignalRanker` 权重。  
二波系统应先输出 `priority_hint` 和 `second_wave_score`，正式 ranker 再有限吸收。避免因为二波优化污染 ignition、rotation watch、risk reduce 等其他信号。

## 4. 分阶段落地计划

### 阶段 1：诊断融合，不改变正式输出

目标：让系统看见“当前正式生命周期结论”和“active 二波 profile 结论”的冲突。

任务：

1. 对每个 dormant/resurrection/fake_rebound/dormant_candidate 计算 `second_wave_decision_shadow`。
2. GUI 显示：
   - 生命周期当前结论
   - active profile 二波结论
   - 冲突类型
   - reject reasons
   - params hash
3. 不改变正式信号输出。

验收：

- 能列出“生命周期放行但二波拒绝”的候选。
- 能列出“生命周期拒绝但二波认为可关注”的候选。
- 不改变工作台今日信号、信号中心正式信号。

### 阶段 2：active profile 接管 resurrection 门槛

目标：`dormant -> resurrection` 正式判断由 `SecondWaveDecisionEngine` 决定。

当前状态：部分已实现。  
剩余任务：

1. 清理或标注 legacy hardcoded resurrection helper。
2. `SecondWaveDecision` 增加：
   - `priority_hint`
   - `trade_plan`
   - `risk_flags`
   - `hard_blockers`
3. 将 `blocked_by_attention` 从绝对 reject 改为可配置行为：
   - 默认作为风险项/扣分项
   - 如 active profile 显式配置 `hard_block_attention=true`，才硬阻断

验收：

- active profile 中修改 `dormancy_days_min` 后，下一次 evaluate 的 resurrection 判断随之变化。
- `blocked` 不再默认一票否决，除非 active profile 指定。

### 阶段 3：正式信号统一

目标：正式信号直接携带二波决策结果，工作台和信号中心不再割裂。

任务：

1. 正式 `Signal` 或 payload 增加顶层字段：
   - `second_wave_profile_hash`
   - `second_wave_score`
   - `second_wave_passed`
   - `second_wave_reject_reasons`
   - `second_wave_trade_plan`
   - `second_wave_priority_hint`
2. 工作台今日信号和信号中心正式信号读取同一批 signals。
3. “二波筛选”视图保留为解释/调试，不再作为另一套正式信号结果。

验收：

- 同一条 resurrection 信号在工作台、信号中心、题材详情中的二波字段一致。
- GUI 能解释“为什么通过/为什么拒绝”。
- 无需切换视图才能知道正式信号是否受 active 二波参数影响。

### 阶段 4：回测应用闭环

目标：二波回测 -> GUI 排序 -> 应用 -> active profile -> 下一次正式评估生效。

当前状态：大部分已有。  
剩余任务：

1. GUI active profile 卡片清楚显示：
   - profile hash
   - 应用时间
   - 来源回测 run
   - 回测时间段
   - 收益
   - 胜率
   - 交易次数
   - 最大回撤
2. 应用后明确提示：“下一次盘前/盘中 evaluate 开始生效”。
3. 题材详情展示该信号使用的 active profile hash。

验收：

- 点击应用参数后，`active.json` 更新。
- 下一次 evaluate 的 snapshot/signals 能看到同一个 profile hash。

## 5. 数据与回测要求

【保留】MLCC 可以作为 case study。  
【修改】MLCC 不能作为唯一验收标准，避免过拟合。

正式验收必须包含：

1. 2026-04 至 2026-07 的全量二波回测。
2. 至少一次样本外验证。
3. 按 horizon 输出 T+3/T+5/T+10 交易流水。
4. 输出 missed attribution：
   - 被哪个参数拒绝
   - 是否数据缺失
   - 是否 fake rebound
   - 是否 blocked/attention 风险
5. 明确数据完整性：
   - 日线是否完整
   - 复权/基准是否完整
   - 新闻/研报是否完整
   - 涨停结构是否完整
   - Level-2 / 封单队列 / 逐档盘口历史不可补齐，不作为硬依赖

## 6. 成功标准

### 架构标准

- [ ] resurrection 正式判断只由 active second-wave profile 控制。
- [ ] shadow/backtest 参数不能污染正式系统。
- [ ] 工作台、信号中心、题材详情展示同一套正式信号。
- [ ] 二波筛选视图只做解释/调试。

### 交易研究标准

- [ ] 不以单点收益最高为排序第一目标。
- [ ] 排名考虑稳定性、回撤、precision、recall、交易次数。
- [ ] 找不到稳定窗口时，结论可以是“不进入正式系统”。

### GUI 标准

- [ ] 回测卡片可排序。
- [ ] 回测卡片展示时间段、收益、胜率、交易次数、最大回撤、profile hash。
- [ ] active profile 在 GUI 中可见。
- [ ] 信号详情能看到二波通过/拒绝原因和交易计划。

## 7. 风险控制

1. 不直接硬改 `dormancy_days_min=15`。
2. 不直接全局改 ranker 权重。
3. 不让 sentiment shadow 参数进入正式 active profile。
4. 不用单一 MLCC 案例证明系统成立。
5. 不把 Market Attention blocked 简化为完全无效；它应保留为风险项或可配置硬阻断。
6. 不让 GUI “应用并筛选”形成另一套与正式信号割裂的交易系统。

## 8. 关键文件

### 已相关文件

- `themeflow/lifecycle/engine.py`
- `themeflow/second_wave/decision.py`
- `themeflow/second_wave/parameters.py`
- `themeflow/second_wave/engine.py`
- `themeflow/second_wave/optimizer.py`
- `themeflow/evaluator/pipeline.py`
- `themeflow/gui/service.py`
- `themeflow/gui/static/app.js`
- `themeflow/calibration/registry.py`
- `data/parameter_registry/strategies/second_wave/active.json`

### 后续可能新增或修改

- `tests/test_second_wave_lifecycle_fusion.py`
- `tests/test_gui_second_wave_fusion.py`
- `docs/algorithms.md`
- `docs/architecture.md`

## 9. 给后续开发者的边界提醒

【新增】本计划的核心不是“把 Claude 的 5 个 bug 全部按示例代码修掉”，而是把这些观察吸收到二波 active profile、回测、正式信号解释和 GUI 应用闭环中。

如果必须改正式输出，优先级是：

1. 先补诊断和字段。
2. 再让 active profile 接管 resurrection。
3. 再统一工作台/信号中心。
4. 最后再考虑 ranker 权重、blocked 规则、effectiveness 时间衰减等全局行为。

