# 给 Codex 的实施提示词（基于融合架构）

## 前置说明

我们已确认融合架构落地大半，**不再采用旧的"硬改阈值"方案**。请以以下文档为准：

- 主计划：`C:\share\trade\themeflow\docs\improvement_plan_2026-07-06.md`（**取代** `improvement_plan_2026-07-05.md`）

旧的 `codex_prompt_2026-07-05.md` 作废。

## 核心边界（任何改动不得违反）

1. 正式生命周期负责题材阶段。
2. 题材二波系统负责 dormant/resurrection 机会是否进入正式信号。
3. active second-wave profile 是正式 resurrection 判定的唯一参数来源。
4. sentiment shadow / Phase 1.5 / 回测研究参数不能进入正式系统的 `_can_resurrect` 读取路径。
5. 只有 GUI 明确应用后的 profile 才能写入 `active.json` 并影响正式信号。
6. 不硬改 `dormancy_days_min` 等阈值常量，不全局硬改 ranker，不用 MLCC 单一案例验收。

## 已核实的代码现状（供你确认，不要重复造轮子）

- `SecondWaveDecisionEngine.evaluate()`（`second_wave/decision.py`）已是参数化判定引擎。
- `LifecycleEngine._can_resurrect()`（`lifecycle/engine.py:71-74`）已完全委托给它。
- 活跃 profile 加载链路：`cli.py:132` → `_active_second_wave_profile_from_config` → `load_active_second_wave_params`（`decision.py:116-124`），缺失回退 `LEGACY_LIFECYCLE_PARAMS`。
- pipeline 已把 `second_wave_decision.to_dict()` 挂进 `theme_diagnostics` 与 `ranking_features`（`pipeline.py:38-39, 69-73`）。

## 你的任务

**严格按主计划第 3 节的实施顺序执行，不要跳序。** 每完成一个缺口，跑第 4 节验收框架，再进入下一个。

### 顺序与要点

**第一步 — 缺口 B（as-of 合约统一，P0 地基）**

表述已校准，分路径看：
- **正式 evaluate 路径确认缺 as-of 过滤**：`EffectivenessHistoryIndex.candidates_for()`（`summary.py:37-49`）只按 theme_name/event_type/concept 匹配，没有按信号触发时间过滤。
- **second_wave samples 与 historical backfill 已有局部时间过滤**（`second_wave/samples.py`、`historical.py`、`data_prep.py`），并非"完全没有"。
- **真正缺的是统一 as-of 合约 + 常驻断言**：各路径口径可能分叉，且无机制证明"确无样本晚于其消费信号"。

做法：
1. 定义统一 `as_of` 合约：`candidates_for(current, as_of)`，过滤 `sample_date >= as_of`；正式路径 `as_of`=当前评估时间，回测路径=样本信号触发时间。
2. 正式 evaluate 路径接入 `as_of`（补齐缺失过滤）。
3. 回测路径已有的局部过滤**收敛到同一合约**，去掉各自为政实现。
4. 加常驻断言（测试 + 回测自检双落点）。

**本步执行顺序（严格遵守，不可打乱）**：
1. **先做审计**：扫描现有回测产物，统计是否存在样本日期 ≥ 消费信号日期，量化污染范围（可能为 0）。
2. **再做前后对比回测**：接入统一 as-of 后重跑，对比修复前后指标，留档。
3. 若指标明显下降 → 原先确有污染，新结果才是可信基线；若基本不变 → 局部过滤已基本覆盖，但断言仍需常驻。
4. **本步绝不做任何参数/阈值调整。**

**第二步 — 缺口 A（fake_rebound/dormant_candidate 收编，P0 最高痛点）**
- 事实：`_can_mark_fake_rebound`（`engine.py:76-79`）仍独立硬编码，与二波体系脱节，造成"passed=False 但又不是 fake_rebound"的题材静默消失（202 个 missed 的可能藏身处）。
- 让 decision engine 对每个 dormant 题材输出统一 `classification`：`resurrection` / `dormant_candidate` / `fake_rebound` / `dormant`。
- `dormant_candidate` = 软性未达标，须记录差哪几个 reject_reason，进诊断池。
- fake_rebound 的 weak_* 判定收编为 decision 内部分类分支，不再平行。
- 验收：每个 dormant 题材在 `theme_diagnostics` 有明确 classification 与归因；missed 可逐条追溯 reject_reason。

**第三步 — 缺口 C（统一 active_signals 数据源，P1 正确性）**
- 事实：`_all_signals()`（`service.py:1156-1165`）读 jsonl 聚合；`dashboard()`（333）、`radar()`（448-459）走 snapshot 另一套路径。三视图可能不一致。
- 抽单一 `active_signals()`，定义"正式信号" = 最新一轮 evaluate 的 `snapshot.signals`（已过 ranker cap 与去重）。
- 工作台今日信号、信号中心正式信号、题材详情当前信号三处全调它。
- `signals.jsonl` 只用于题材详情历史时间线回溯，不用于"当前正式信号"。

**第四步 — 缺口 D（profile 元数据信封 + recall 门槛，P1）**
- 事实：`load_active_second_wave_params` 直接把文件当参数用，无校验；pareto 中有 `recall=0.051` 的过拟合 profile。
- active profile 改为带信封格式（`params` + `source_run_id` + `backtest_metrics` + `risk_flags` + `applied_by/at` + `previous_active`）。
- loader 校验：缺 `source_run_id`/`backtest_metrics` 的裸参数**拒绝加载并回退 legacy**（记 warning，不崩溃）。
- GUI 应用前设质量门槛：`resurrection_recall` 低于下限（建议 ≥0.15，用回测定）、sample/trade_count 过低的 profile 禁止一键应用或强制二次确认。

**第五步 — 缺口 E（decision 顶层字段）**
- 加 `hard_blockers`（从 reject_reasons 拆出硬性不可交易项）、`risk_flags`（pre_runup_high/crowding_high/thin_history/stale_effectiveness）、`priority_hint`（弱建议，基于 score 分档）。
- **priority_hint 不得直接决定 P0**，最终优先级仍由 ranker 裁决。当前 pipeline 对 RESURRECTION 恒发 P0（`pipeline.py:94-113`），改为参考 hint + ranker。
- **不要把 trade_plan 放进 decision**（属信号/执行层，decision 无实时价格与仓位输入）。

**第六步 — 缺口 F（blocked 可配置 + router 趋势）**
- router 层（`attention/router.py:30`）blocked 判定引入资金份额 5 日增长率趋势，上升题材不进 blocked。
- decision 层加 `attention_block_mode: hard|penalty|off`，默认建议 `penalty`。
- 默认模式用验收案例集回测定。

**记录项 — 缺口 G**：`_can_ignite` 暂不参数化，但请在 `docs/architecture.md` / `README.md` 明确标注"ignition 暂不纳入 profile"。

## 验收（第 4 节详列）

- 固定案例集：MLCC + 铜/小金属 + 稀土 + 创新药 + 光模块/算力二波 + 2-3 个非 AI 链，共 5-8 个。看 precision 与 recall 联合变化，不看单点。
- look-ahead 断言常驻。
- 融合边界回归：active 缺失回退 legacy；Phase 1.5 参数不入正式路径（单测断言）；裸/低 recall profile 被拦截。

## 我需要你先做的（动手写代码前）

1. 通读 `improvement_plan_2026-07-06.md`。
2. 确认我对代码现状的描述与实际一致（尤其缺口 A/B/C/D 定位的行号与逻辑）。若有出入，先指出。
3. 对实施顺序和每个缺口方案提出你的意见：是否有更优实现、是否遗漏风险、`as_of` 过滤在回测路径的具体接入点是否可行。
4. 特别确认缺口 B（分路径核对，不要笼统回答）：
   - 正式 evaluate 路径（`summary.py` 的 `candidates_for`）当前确实无 as-of 过滤吗？
   - `second_wave/samples.py`、`historical.py`、`data_prep.py` 的局部时间过滤具体是怎么做的？口径是否与 evaluate 一致？
   - 两者合并到统一 as-of 合约的接入点在哪、有无难点？
   - 基于你的核查，回测产物里是否真的可能存在样本日期 ≥ 消费信号日期？给出判断依据。

**执行纪律**：先给审查意见和确认，达成一致后按顺序实施。缺口 B 只做审计 + 前后回测对比 + 常驻断言；在 B 的可信基线确立、A 的 missed attribution 完成之前，不做任何调参。
