# ThemeFlow 题材二波系统改进计划（修正版）

生成日期：2026-07-06
状态：**本文档取代 `improvement_plan_2026-07-05.md`。旧文档第二章"直接硬改阈值"的方案作废。**

---

## 0. 为什么推翻旧计划

旧计划（2026-07-05）是在**未看到 `themeflow/second_wave/` 模块**的情况下写的，误以为 resurrection 判定仍是 `lifecycle/engine.py` 里的硬编码逻辑，因此提出"把 dormancy_days_min 改成 15、全局改 ranker 权重"。

复核代码后确认，融合架构**已经落地大半**：

- `SecondWaveDecisionEngine.evaluate()`（`second_wave/decision.py`）已是参数化判定引擎。
- `LifecycleEngine._can_resurrect()`（`lifecycle/engine.py:71-74`）已**完全委托**给它；旧的 `_effective_enough / _chips_cooled` 只是遗留静态方法，未被主路径调用。
- active profile 加载链路干净：`cli.py:132` → `_active_second_wave_profile_from_config` → `load_active_second_wave_params`，只读 `data/parameter_registry/strategies/second_wave/active.json|current.json`，缺失则回退 `LEGACY_LIFECYCLE_PARAMS`。
- `sentiment_shadow.py` 标记 `PHASE_LABEL="1.5"`，是独立 profile 空间，未进入 `_can_resurrect` 读取路径。
- pipeline 已把 `second_wave_decision.to_dict()` 挂进 `theme_diagnostics` 和 signal 的 `ranking_features`（`pipeline.py:38-39, 69-73`）。

**结论**：阈值不再走代码硬改，而是走 profile 参数 + GUI 应用。本计划围绕融合架构的**实现缺口**展开，不再动阈值常量。

---

## 1. 核心边界（不可违反）

1. 正式生命周期负责题材阶段（seedling/ignition/main_wave/.../dormant）。
2. 题材二波系统负责判断 dormant/resurrection 机会是否值得进入正式信号。
3. active second-wave profile 是正式 resurrection 判定的唯一参数来源。
4. sentiment shadow / Phase 1.5 / 回测研究参数**不能**进入正式系统。
5. 只有 GUI 明确应用后的 second-wave profile 才能写入 `active.json` 并影响正式信号。
6. 不直接硬改 `dormancy_days_min` 等阈值常量，不全局硬改 ranker，不用 MLCC 单一案例验收。

---

## 2. 已确认的实现缺口（按优先级）

### 缺口 A（P0，最高）：fake_rebound / dormant_candidate 与二波体系脱节

**问题**：
`_can_mark_fake_rebound`（`engine.py:76-79`）仍是独立硬编码（`"news" + weak_price/weak_funds/weak_breadth`），未走 `SecondWaveDecisionEngine`。

**后果（逻辑空洞）**：
一个 dormant 题材若 decision engine 判 `passed=False`（例如 `second_wave_score` 差 0.02），它**既不是 resurrection，也不会被标记 fake_rebound**（因 fake_rebound 用另一套 weak_* 证据），于是静默消失，进不了任何解释体系。回测里的 202 个 missed 机会，很可能大量藏在此洞。

**方案**：
让 decision engine 对每个 dormant 题材输出统一的 `classification` 字段，fake_rebound/dormant_candidate 成为其**输出分类**而非平行判定：

- `resurrection`：passed，进正式信号。
- `dormant_candidate`：接近但未达标（软性 reject），进观察/诊断，记录差哪几个 reject_reason。**这是复核时最该看的池子。**
- `fake_rebound`：有催化但资金明确不认（weak 证据占主导）。
- `dormant`：无催化，静默。

`_can_mark_fake_rebound` 的 weak_* 判定收编为 decision engine 内部的一个分类分支，不再独立。

**验收**：
- 每个 dormant 题材在 `theme_diagnostics` 中都有明确 `classification` 和归因。
- 回测中 `dormant_candidate` 数量可统计，missed 机会可逐条追溯到具体 reject_reason。

---

### 缺口 B（P0）：effectiveness as-of 合约不统一，正式路径缺 look-ahead 防护

**问题（分路径确认，表述已校准）**：

- **正式 evaluate 路径确认缺 as-of 过滤**：`EffectivenessHistoryIndex.candidates_for()`（`summary.py:37-49`）只按 theme_name/event_type/concept 匹配历史样本，**没有按信号触发时间过滤**。实盘评估时因为消费的是"当下"，天然不取未来样本；但一旦复用该索引做任何历史评估/对照，就会取到信号日期之后的样本。
- **second_wave samples 与 historical backfill 已有局部时间过滤**：回测样本构建（`second_wave/samples.py`、`historical.py`、`data_prep.py`）已存在时间边界处理，并非"完全没有过滤"。
- **真正缺的是**：一份**统一的 as-of 合约**（所有消费 effectiveness 的路径都以同一语义传入截止时间）+ 一个**常驻断言**去验证是否仍有残留污染。当前局部过滤各写各的，无法保证 evaluate 路径与回测路径口径一致，也无法证明"确实没有样本晚于其消费信号"。

**后果**：
`effective_score / historical_hit_rate` 是二波 decision 的核心输入。只要有一条消费路径口径不一致，回测指标（当前显示"胜率 100%、超额 15%"）就可能被 look-ahead 部分污染。**在证明口径干净之前，这些指标不能作为调参依据。**

**这是地基缺口——先审计、先证明，再谈任何参数窗口。**

**方案**：
1. 定义统一 `as_of` 合约：`candidates_for(current, as_of)` 显式接收截止时间，过滤 `sample_date >= as_of` 的历史样本；`as_of` 语义在正式路径 = 当前评估时间，在回测路径 = 该样本信号触发时间。
2. 正式 evaluate 路径（`summary.py` 消费点）接入 `as_of`，补齐当前缺失的过滤。
3. 回测路径（`samples.py` / `historical.py` / `data_prep.py`）把已有的局部时间过滤**收敛到同一合约**，去掉各自为政的实现，避免口径分叉。
4. 加**常驻断言**（测试 + 回测自检双落点）：任何 effectiveness 样本的来源日期不得晚于其消费信号的触发日期，违反即失败。

**执行顺序（本缺口内部，按你的修正固定）**：
1. **先做审计**：扫描现有回测产物，统计是否存在样本日期 ≥ 消费信号日期的情况，量化污染范围。
2. **再做前后对比回测**：接入统一 as-of 后重跑，对比修复前后指标。
3. 若胜率/超额明显下降，说明原先确有污染，**新结果才是可信基线**；若基本不变，说明局部过滤已基本覆盖，但断言仍需常驻防回归。
4. **不在本步做任何参数调整**。

**验收**：
- 审计报告输出污染样本数（可能为 0）。
- 修复前后回测指标对比留档，作为可信基线转折点。
- as-of 断言在 CI/测试中常驻，回归可捕获。

---

### 缺口 C（P1）：三视图正式信号数据源未统一

**问题（已定位代码）**：
- `_all_signals()`（`service.py:1156-1165`）从 `reports/daily/*/signals.jsonl` + `reports/intraday/*/*/signals.jsonl` 聚合（题材详情时间线用）。
- `dashboard()`（`service.py:333`）、`radar()`（`service.py:448-459`）走 `latest_daily/latest_intraday` snapshot 路径，`_radar_source` 又是另一套。

**后果**：
工作台、信号中心、题材详情的"正式信号"来自不同读取路径和不同时间切片，同一信号可能因读取时刻/去重差异在三页显示不一致——最容易出线上不一致 bug 的地方。

**方案**：
1. 抽单一数据服务方法 `active_signals()`，明确定义"正式信号" = 最新一轮 evaluate 产出的 `snapshot.signals`（已过 ranker cap 和去重）。
2. 工作台今日信号、信号中心正式信号、题材详情**当前信号**三处全部调 `active_signals()`。
3. `signals.jsonl`（append-only 账本）只用于题材详情的**历史时间线回溯**，不用于"当前正式信号"展示。
4. 代码层彻底分离"当前视图数据源"与"历史账本数据源"。

**验收**：
- 三视图对同一 `signal_id` 的优先级、状态、display_name 完全一致。
- 单测覆盖"当前信号"与"历史时间线"两条路径的边界。

---

### 缺口 D（P1）：active profile 无来源元数据，可能误应用坏参数

**问题（已定位代码）**：
`load_active_second_wave_params`（`decision.py:116-124`）直接 `json.loads` 当参数用，无任何来源/质量校验。当前 pareto 中存在 `resurrection_recall=0.051`（漏掉 95%）、`trade_count=7` 的 profile，precision=1.0 好看但严重过拟合，却无机制拦截其被应用为 active。

**方案**：
1. second_wave active profile 改为**带元数据信封**格式：
```json
{
  "params": { "...": "实际参数" },
  "source_run_id": "second_wave_20260702_080713",
  "backtest_metrics": {
    "win_rate": 0.0, "resurrection_precision": 0.0,
    "resurrection_recall": 0.0, "sample_count": 0, "trade_count": 0
  },
  "risk_flags": [],
  "applied_by": "lisol",
  "applied_at": "2026-07-...",
  "previous_active": { "...": "上一版参数" }
}
```
2. loader 校验：缺 `source_run_id` / `backtest_metrics` 的裸参数文件**拒绝加载并回退 legacy**，不静默使用。
3. GUI 应用前设**质量门槛**：`resurrection_recall` 低于下限（建议 ≥0.15，待回测定）、`sample_count`/`trade_count` 低于下限的 profile 禁止一键应用，或强制二次确认 + 记录风险理由。
4. 兼容旧格式：loader 检测到裸参数（无信封）时，记录 warning 并回退，不报错崩溃。

**验收**：
- 裸参数文件被 loader 拒绝并回退 legacy。
- `recall=0.05` 的 profile 在 GUI 被门槛拦截。
- active.json 自带完整审计痕迹（来源 run、指标、操作者、时间、前值）。

---

### 缺口 E（P2）：SecondWaveDecision 顶层字段增强

**依赖缺口 A 先定义好分类体系。**

在 `SecondWaveDecision`（`decision.py:23-44`）增加：

- `hard_blockers`（**新增，关键**）：从当前混在 `reject_reasons` 里的硬性不可交易项（如 `blocked_by_attention` 在 hard 模式下）拆出。语义 = 无论分数多高都不能进正式信号。`reject_reasons` 保留为软性未达标。
- `risk_flags`（新增）：结构化风险（`pre_runup_high`、`crowding_high`、`thin_history`、`stale_effectiveness`）。区别于"拒绝"，表示"通过但有风险"。
- `priority_hint`（新增，弱建议）：基于 score 分档给出建议优先级。**但最终优先级仍由 ranker 统一裁决**，decision 不得直接决定 P0，避免绕过 ranker 的 cap 和惩罚。当前 pipeline 对 RESURRECTION 恒发 P0/STRONG_BUY（`pipeline.py:94-113`），应改为参考 `priority_hint` + ranker。

**不放进 decision 的**：
- `trade_plan`（入场/止损/仓位）：属信号层/执行层，decision 输入无实时价格与仓位。放到独立 `TradePlanBuilder` 或 signal emitter，decision 只输出 `priority_hint`/`risk_flags` 作其输入。

---

### 缺口 F（P2）：Market Attention blocked 硬阻断改为可配置

**问题（已定位代码）**：
- `decision.py:62-63`：`blocked_by_attention` 硬性 append 到 reject_reasons，一票否决。
- `attention/router.py:30`：blocked 判定 = `score < top×0.25`，**静态截断无趋势**，滞后。会卡掉"AI 芯片仍 leading 时边际走强的 MLCC"。

**方案（两层一起改）**：
1. **router 层**：blocked 判定引入趋势——资金份额 5 日增长率超阈值的题材不进 blocked 列表（即使绝对值仍低）。
2. **decision 层**：加参数 `attention_block_mode: "hard" | "penalty" | "off"`，默认建议 `"penalty"`（扣已有的 `blocked_penalty`）。是否 hard 交给 profile。

**默认模式必须由回测选定**，用 MLCC 之外的多个复燃案例验证 penalty 模式是否让 precision 掉太多。

---

### 缺口 G（记录项，暂不实现）：ignition 未参数化

`_can_ignite`（`engine.py:61-69`）仍硬编码四条件，未走 decision engine。当前聚焦二波复燃可不动，但**须在文档明确标注"ignition 暂不纳入 profile 参数化"**，避免误以为整个 lifecycle 已参数化。

---

## 3. 实施顺序

```
缺口 B（as-of 合约统一：先审计 → 前后回测对比 → 常驻断言）  ← 地基，最先做
  ↓  【本步不调参】
缺口 A（fake_rebound/dormant_candidate 收编 + missed attribution）  ← 堵归因空洞
  ↓
缺口 C（统一 active_signals 数据源）  ← 数据正确性
  ↓
缺口 D（profile 元数据信封 + recall 门槛）  ← 防坏参数
  ↓
缺口 E（顶层字段，含 hard_blockers 拆分）
  ↓
缺口 F（router 趋势 + blocked 可配置）
```

理由：
- B 不先证明口径干净，A/E/F 的任何调参都建立在可能被污染的回测上。**B 步只做审计与前后对比，不调任何参数。**
- A 是当前最大痛点（missed 无法归因）的直接解法：先把 missed 逐条归因到 reject_reason，再谈是否放宽。
- C 是正确性地基，不补则后续字段在三页显示不一致。
- D 防止过拟合参数被应用。
- E/F 是表达能力与灵活性增强，依赖 A 的分类体系先定型。

**贯穿原则：在缺口 A 的 missed attribution 完成、且 B 的可信基线确立之前，不进行任何阈值/参数窗口调整。**

---

## 4. 验收框架

### 4.1 固定验收案例集（取代 MLCC 单点）

选取 2026 年 2-6 月至少 5-8 个真实二波复燃案例，作为每次调参的固定回归集：

- MLCC（涨价，2 月一波 → 4-5 月二波）
- 铜 / 小金属（涨价）
- 稀土（政策 + 涨价）
- 创新药（催化复燃）
- 光模块 / 算力二波
- （补充 2-3 个非 AI 链，避免行业单一）

每次改参数跑全集，看 **precision 与 recall 的联合变化**，不看单点。

### 4.2 回测可信性自检

- 缺口 B 审计报告：污染样本数量化（可能为 0）。
- 统一 as-of 前后指标对比留档，作为可信基线转折点。
- as-of 断言常驻（测试 + 回测自检双落点）。

### 4.3 融合边界回归测试

- active.json 缺失 → 回退 legacy，行为可预测。
- sentiment shadow / Phase 1.5 参数**不出现**在 `_can_resurrect` 读取路径（单测断言）。
- 裸参数 / 低 recall profile 被拦截。

---

## 5. 风险

| 风险 | 应对 |
|------|------|
| 修 look-ahead 后胜率大跌，打击信心 | 这是**发现真相**而非退步；新基线才可用于真实决策 |
| fake_rebound 收编改动状态机，影响历史状态数据 | test 分支先行；保留旧状态备份；append-only 账本不回改 |
| 三视图统一触及 GUI 多处 | 先抽 `active_signals()` 单点，逐视图切换，每步回归 |
| profile 信封改动破坏兼容 | loader 兼容裸格式（warning + 回退），不崩溃 |
| 默认 block 模式选错 | 用验收案例集回测定，不拍脑袋 |

---

## 6. 需修改/新增文件清单

**修改**：
- `themeflow/second_wave/decision.py`（分类字段、hard_blockers/risk_flags/priority_hint、block_mode、loader 信封校验）
- `themeflow/lifecycle/engine.py`（fake_rebound 收编到 decision 分类；resurrection 分支消费分类）
- `themeflow/evaluator/summary.py`（`candidates_for` 加 `as_of` 过滤）
- `themeflow/evaluator/pipeline.py`（消费 classification 与 priority_hint；诊断补分类）
- `themeflow/attention/router.py`（blocked 趋势判定）
- `themeflow/gui/service.py`（抽 `active_signals()`，三视图统一）
- `themeflow/second_wave/historical.py` / `data_prep.py` / `samples.py`（回测传 `as_of`）

**新增**：
- `themeflow/second_wave/classification.py`（可选，分类逻辑独立）
- `tests/test_second_wave_classification.py`
- `tests/test_effectiveness_as_of.py`
- `tests/test_active_profile_envelope.py`
- `docs/second_wave_validation_cases.md`（验收案例集定义）

**文档同步**：
- `docs/architecture.md`（3.4 Lifecycle / 3.5 Signal / 3.7 边界更新）
- `docs/algorithms.md`（resurrection 分类、as_of 过滤、block_mode）
- `README.md`（active profile 信封格式、ignition 暂不参数化说明）

---

## 附：与旧计划的关系

| 旧计划（07-05，作废） | 修正版（07-06） |
|------|------|
| 硬改 dormancy_days_min=15 | 走 profile 参数，不改常量 |
| 全局改 ranker 权重 | 保留 ranker，priority 走 hint + ranker 裁决 |
| chip_cooling 重写为回撤模型 | 作为 profile 可调项，非硬编码（后续按需） |
| MLCC 单点验收 | 5-8 案例固定回归集 |
| 未察觉 look-ahead | 列为 P0 地基缺口：正式 evaluate 路径确认缺 as-of；回测路径已有局部过滤，需统一合约 + 常驻断言 |
| 未察觉三视图不一致 | 列为 P1 正确性缺口 |
| 未察觉 fake_rebound 空洞 | 列为 P0 最高优先 |

---

生成人：Claude
审核人：lisol
执行人：Codex
