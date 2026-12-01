# Market Structure Enhancement: 涨停/连板/情绪周期接入计划 (安全闸版本)

日期: 2026-07-03 (v2, 经 Codex 评审后重构)
定位: **召回增强候选方向**,不是当前系统唯一优先级 (系统同时还有性能、盘中 quote、GUI 读模型等问题)

---

## 0. 本计划的核心原则 (v2 重构说明)

第一版计划被 Codex 评审指出关键风险: **过早把"低召回归因于缺情绪窗口"当成定论,并要求直接改 Market Attention 和二波状态机**。这会让执行 agent 为达到 recall 指标去调松规则,造成过拟合,还可能带偏正式信号、轮动雷达和 GUI 性能。

因此本版遵循 **"先验证、再接入、最后影响决策"** 的安全闸结构:

```
Phase 1   : 纯数据探索,不改任何代码
Phase 1.5 : 假设验证 —— 涨停/连板/情绪能否解释被漏掉的二波?
Phase 2   : 只实现 reader 和 schema,必须有缺失/异常数据测试
Phase 3   : 只做 GUI/报告可观测,不影响正式信号
Phase 4   : 影子回测 —— 模拟情绪窗口的收益/召回/精度/稳定性
Phase 5   : 只有影子回测证明有效,才接入二波回测参数空间
Phase 6   : 只有用户应用某 profile,才真正影响正式信号
Phase 7   : 文档、性能约束与监控
```

**硬约束**:
- **不承诺** recall 一定提升。假设可能被证伪,证伪也是有效结论。
- 任何情绪权重都是**待校准参数**,不是硬编码常数。
- 情绪结构进入 GUI 前**必须走缓存/读模型**,不允许每次刷新全量扫 JSONL；缓存必须记录 `source_path`、`size`、`mtime_ns`、`computed_at`、`data_quality`、`session`。
- 盘后情绪/盘中情绪/数据不足三种边界必须显式区分。
- Reader 可以 fail-open 保护 GUI 不崩溃,但缺失/坏数据必须标注为 `missing` 或 `insufficient`,不能在假设验证/回测里被当成真实冰点。
- 每个 Phase 完成后**停下来复核**,不允许一口气冲到改状态机。

---

## 1. 背景与目标

### 当前状态 (代码层已核实)

- **二波系统现状**: 高精度低召回 (precision=1.0, recall=2.89%, avg_leader_excess=16.97%)
- **Market Attention 现状**: `evaluator/attention.py:31` 只有涨停代理 (日线涨幅≥9.5% 计数),无真实连板结构、炸板率、情绪周期
- **二波打分现状**: `evaluator/pipeline.py:237` 的 `_second_wave_score` 已含 chip_cooling/event_reaction/breadth/attention_release,但无情绪周期维度
- **股池现状**: `pipeline.py` 中所有信号是 `leader_pool` + `sector_equal_pool=core_pool` 平铺,无分层

### 待验证假设 (不是定论)

**假设**: A 股二波最佳买点在"情绪冰点→回暖"窗口。系统当前缺这个坐标系,可能是低召回的原因之一。

**这个假设需要 Phase 1.5 用真实历史样本验证,验证通过才继续。**

### 目标 (改为"验证目标",非"承诺指标")

- Phase 1-1.5: 确认数据可用 + 验证假设是否成立
- Phase 2-4: 在**不影响正式信号**的前提下,量化情绪窗口对二波召回/精度的影响
- Phase 5-6: 若有效,通过参数空间安全接入,由用户决定是否应用

### 数据源确认 (Phase 1 需核实)

Qeyes 已有:
- `monitor_limit_up.py` — 实时涨停监控 (含连板价计算 `calc_limit_up_price`)
- `limit_up_enricher.py` — 涨停多维度关联,写入 `data/limit_up_alerts/YYYYMMDD.jsonl`
- `backtest_limit_up.py` — 涨停回测

**待 Phase 1 核实**:
- [ ] 历史涨停数据存储位置和格式
- [ ] 是否已有连板高度、炸板记录、封单强度
- [ ] 历史覆盖区间和缺失情况

---

## 2. 数据模型 (修正版)

第一版有数据模型错误 (board_distribution 语义混乱、exploded_count 类型错误),此处给出**修正后的正确定义**。这些字段最终以 Phase 1 探索真实数据后写入的 schema 为准。

```python
@dataclass(frozen=True, slots=True)
class LimitUpStructure:
    """全市场涨停/连板结构 (单日)"""
    date: str                          # YYYY-MM-DD
    limit_up_count: int                # 涨停家数
    limit_up_codes: list[str]          # 涨停代码列表
    board_height: int                  # 全市场最高连板高度
    board_height_by_code: dict[str, int]   # {代码: 该股连板高度} —— 修正: 明确是 code->height
    board_distribution: dict[int, int]      # {连板数: 该高度的股票家数} 例如 {1:50, 2:12, 3:3}
    sealed_codes: list[str]            # 全天封死的代码 —— 修正: 用代码列表,不是整数
    exploded_codes: list[str]          # 炸板 (盘中打开) 的代码 —— 修正: 用代码列表
    limit_down_codes: list[str]        # 跌停代码
    turnover_total: float              # 全市场成交额 (亿)
    tradable_count: int                # 可交易股票总数

    @property
    def exploded_count(self) -> int:
        return len(self.exploded_codes)

    @property
    def sealed_count(self) -> int:
        return len(self.sealed_codes)

    @property
    def limit_down_count(self) -> int:
        return len(self.limit_down_codes)


@dataclass(frozen=True, slots=True)
class SentimentCycle:
    """情绪周期指数 (基于移动窗口)"""
    date: str
    phase: str        # 'ice_point' | 'warming' | 'euphoria' | 'retreat' —— 启发式,需 sanity check
    score: float      # 0-1
    limit_up_rate: float          # 涨停率 = 涨停数 / 可交易数
    explode_rate: float           # 炸板率 = 炸板数 / (涨停数 + 炸板数)
    board_premium: float          # 连板溢价 (高度归一)
    money_effect: float           # 赚钱效应 (涨停 - 跌停) / 可交易数
    trend: str        # 'up' | 'down' | 'stable'
    data_quality: str # 'complete' | 'partial' | 'insufficient' | 'missing' —— 修正: 显式标注数据边界
    missing_reason: str | None     # 缺失或不可用原因,例如 missing_file / bad_jsonl / no_trade_day
    source_path: str | None        # 来源文件或数据库路径
    source_fingerprint: str | None # 至少由 source_path + size + mtime_ns 构成
    as_of: str | None              # 数据生成或缓存计算时间
```

**关键修正点** (对照第一版错误):
1. `board_distribution` 明确为 `{连板数: 家数}`,新增 `board_height_by_code` 表示 `{代码: 高度}`,不再混用
2. `sealed_codes` / `exploded_codes` / `limit_down_codes` 用**代码列表**,count 用 `@property` 派生,避免"code not in 整数"的类型错误
3. `SentimentCycle` 新增 `data_quality` 字段,显式标注数据是否充足；缺失数据必须单独标注,不能把 0 涨停误当成冰点

---

## 3. 实施阶段 (安全闸版本)

### Phase 1: 数据探索与对齐 (纯只读)

**目标**: 确认数据源、格式、覆盖度。**不改任何代码。**

**任务**:
1. [ ] 探索 Qeyes 涨停数据存储 (`data/limit_up_alerts/*.jsonl` 或数据库)
2. [ ] 读取真实样本,确认字段: 是否有连板高度、炸板时间、封单
3. [ ] 评估历史覆盖 (最早/最新日期、缺失交易日、对照交易日历)
4. [ ] 基于**真实字段**设计 schema (不是照搬本计划的推测字段)
5. [ ] 生成数据覆盖报告

**产物** (必须先落地,Phase 2 才能读):
- [ ] `docs/specs/limit-structure-data-schema.md` (真实字段 + 缺失字段的代理方案)
- [ ] `reports/data_quality/qeyes_limit_up_coverage_YYYY-MM-DD.md`

**停止点**: 若 Qeyes 无历史涨停数据或缺连板字段,先评估补齐方案,不进 Phase 2。

---

### Phase 1.5: 假设验证 (关键安全闸)

**目标**: 用真实历史数据验证"情绪窗口能否解释被漏掉的二波",**证伪也是有效结论**。

**任务**:
1. [ ] 从历史二波回测样本里,挑出"系统漏掉但事后走强"的样本 (false negative)
2. [ ] 人工/半自动标注这些样本的入场日情绪阶段 (基于 Phase 1 数据)
3. [ ] 统计: 被漏掉的二波中,有多大比例发生在"冰点→回暖"窗口?
4. [ ] 同时统计全体可交易样本/全体交易日中情绪窗口占比,用相对富集判断,不能只看 false negative 绝对占比
5. [ ] 对照: 系统已捕捉的二波,情绪分布如何?
6. [ ] 人工标注 5-10 个典型情绪转折日 (如某次冰点反转),对情绪算法做 sanity check

**产物**:
- [ ] `docs/analysis/sentiment-hypothesis-validation.md`

**判定**:
- 若被漏掉的二波相对全体样本/交易日**显著富集**在情绪窗口,且数据质量充足 → 假设成立,继续 Phase 2
- 若无明显关系 → **假设证伪,停止本方向**,把结论写入文档,转向其他召回增强思路
- 若情绪算法与人工标注**明显不符** → 先修算法,再验证

**这是最重要的安全闸: 假设没验证通过,后面全部不做。**

---

### Phase 2: Reader 实现 (只读,不接入决策)

**前置**: Phase 1 schema 已落地,Phase 1.5 假设成立

**目标**: 可靠读取涨停/连板/情绪数据,含完整边界测试

**任务**:
1. [ ] 实现 `themeflow/market/limit_structure.py`
   - `LimitStructureReader.read_daily_structure(date)` — fail-open,缺失返回空结构,但必须带 `data_quality` 和 `missing_reason`
   - `LimitStructureReader.read_range(start, end)`
   - `SentimentCycleCalculator.calculate(structures)` — 输出含 `data_quality`
2. [ ] 加入 `themeflow/schemas.py` (修正版 dataclass)
3. [ ] **边界测试** (Codex 要求,必须覆盖):
   - [ ] 数据文件不存在 (Qeyes 路径错误)
   - [ ] 坏 JSONL (半行、非法 JSON)
   - [ ] 节假日/非交易日
   - [ ] 部分交易日缺失
   - [ ] 字段缺失 (无连板高度时的代理)
   - [ ] 数据不足时 `data_quality='insufficient'`
   - [ ] 数据缺失/坏数据返回空结构但标注 `data_quality='missing'`,且回测默认排除或单独统计

**产物**:
- [ ] `themeflow/market/limit_structure.py`
- [ ] `tests/test_limit_structure.py` (含上述所有边界)

**停止点**: 测试不通过不进 Phase 3。**Reader 此时不接入任何评估流水线。**

---

### Phase 3: 只读可观测 (不影响正式信号)

**目标**: 在 GUI 和回测样本里**展示**情绪,但绝不改变正式 P0/P1/P2 信号

**任务**:
1. [ ] 回测样本补齐情绪特征 (只加字段,不改筛选逻辑)
   - `entry_sentiment_phase`, `entry_sentiment_score`, `entry_limit_ups` 等
   - 明确标注 `data_quality`
2. [ ] GUI 系统状态**只读展示**当日情绪 (走缓存,见性能约束)
3. [ ] GUI 二波候选**旁路标注**是否命中情绪窗口 (标注,非筛选)

**性能硬约束** (Codex 要求):
- [ ] 情绪数据进 GUI 必须走**缓存或读模型**,不允许每次刷新全量扫 JSONL
- [ ] 参考已有的读模型方案 `docs/superpowers/specs/2026-07-03-themeflow-performance-read-model-design.md`
- [ ] 情绪计算结果按日缓存 (当日盘后算一次,盘中增量)
- [ ] 缓存 key 至少包含 `source_path + size + mtime_ns + session(intraday/post_market)`
- [ ] 缓存 payload 必须包含 `computed_at`、`data_quality`、`source_fingerprint`

**数据边界** (Codex 要求,必须区分):
- [ ] **盘后情绪**: 用于复盘、次日计划、回测 (数据完整)
- [ ] **盘中情绪**: 用于观察和雷达提示 (数据部分,标注 partial)
- [ ] **数据不足**: 不能驱动任何正式信号,GUI 显示 insufficient

**产物**:
- [ ] 更新的 `second_wave/samples.py` (只加字段)
- [ ] 更新的 `gui/service.py` + `gui/static/app.js` (只读展示 + 缓存)

**停止点**: 确认正式信号**零变化**后,才进 Phase 4。

---

### Phase 4: 影子回测 (验证有效性,不改正式信号)

**目标**: 量化"如果用情绪窗口调整二波门槛,收益/召回/精度/稳定性会怎样",但**只在回测里模拟,不动线上**

**任务**:
1. [ ] 在 `second_wave/optimizer.py` 增加**影子模式**: 对历史样本模拟"情绪窗口放宽门槛"的效果
2. [ ] 对比三组:
   - Baseline: 当前参数 (recall=2.89%, precision=1.0)
   - Shadow-A: 情绪窗口内适度放宽 dormancy/historical_hit
   - Shadow-B: 情绪窗口 + 结构确认 (题材内涨停)
3. [ ] 输出对比指标: recall / precision / avg_leader_excess / max_drawdown / walk-forward 稳定性
4. [ ] 敏感性分析: `sentiment_lookback_days` (3/5/7)、情绪阈值、`dormancy_days_min`

**产物**:
- [ ] `reports/backtest/sentiment_shadow/shadow_YYYYMMDD_HHMMSS/` (对比报告)
- [ ] `docs/analysis/sentiment-shadow-backtest-report.md`

**判定**:
- 若 Shadow 在**不显著降低 precision** 的前提下提升 recall 且 walk-forward 稳定 → 进 Phase 5
- 若只是过拟合 (walk-forward 不稳/precision 崩) → **停止接入**,记录结论
- **不设"必须达到 recall >= 5%"的硬指标**,让数据说话

---

### Phase 5: 参数空间接入 (可调,非硬编码)

**前置**: Phase 4 影子回测证明有效

**目标**: 把情绪窗口作为**二波回测参数空间的一部分**,而不是硬编码规则

**任务**:
1. [ ] `second_wave/parameters.py` 新增情绪参数 (作为可遍历参数,含 coarse/fine 值):
   - `sentiment_ice_point_relax` (冰点门槛放宽幅度)
   - `sentiment_warming_relax` (回暖门槛放宽幅度)
   - `require_structure_confirm` (是否要求结构确认)
   - `min_theme_limit_ups` (最少题材涨停数)
   - **所有权重/加成都是参数,不是常数**
2. [ ] `second-wave-backtest` 支持遍历这些参数
3. [ ] Market Attention 的情绪加成也**参数化** (不写死 +50/-30)

**产物**:
- [ ] 更新的 `second_wave/parameters.py`
- [ ] 更新的 `second_wave/optimizer.py`

**停止点**: 参数接入后,默认值应使正式信号**保持不变** (relax=0),只有主动应用 profile 才改变。

---

### Phase 6: 决策层接入 (仅用户应用 profile 时生效)

**前置**: Phase 5 完成,用户已通过回测选出满意的 profile

**目标**: 只有用户明确应用某个情绪增强 profile,才真正影响正式二波信号

**任务**:
1. [ ] 二波状态机 `_can_resurrect` 读取 active second-wave 参数中的情绪项 (默认 relax=0 即不变)
2. [ ] Market Attention 读取参数化的情绪加成
3. [ ] 分层输出: 情绪窗口触发的二波单独标记 (如 `P1_SENTIMENT`),与严格 `P0_RESURRECTION` 区分
4. [ ] 通过 `apply_strategy_profile` 应用,写入 `data/parameter_registry/strategies/second_wave`

**产物**:
- [ ] 更新的 `lifecycle/engine.py` (读参数,默认不变)
- [ ] 更新的 `attention/router.py` (参数化加成)

**边界**:
- [ ] 数据不足 (盘中 insufficient) 时,情绪加成不生效
- [ ] LLM/情绪都不能单独触发 BUY,资金证据边界不变
- [ ] 参数应用可回滚 (registry 版本化)

---

### Phase 7: 文档、性能与监控

**任务**:
1. [ ] 更新 `docs/architecture.md` (新增 Limit Structure 模块 + 缓存策略)
2. [ ] 更新 `docs/algorithms.md` (情绪算法 + 标注为启发式待校准)
3. [ ] 更新 `README.md` (配置项 + CLI 示例,**用 argparse 风格**)
4. [ ] 更新 `docs/legacy_issues.md` (记录假设验证结论、数据边界、待优化项)
5. [ ] 监控: 情绪数据缺失率、缓存命中率、GUI 刷新耗时

---

## 4. 验收标准 (全部是目标,尚未完成)

### 数据层
- [ ] 能读取历史涨停结构,缺失天数已标注 (非交易日 vs 数据缺失)
- [ ] 情绪周期指数含 `data_quality` 标注

### 假设层 (Phase 1.5)
- [ ] 已用真实样本验证"漏掉的二波是否集中在情绪窗口"
- [ ] 情绪算法已用人工标注日期做 sanity check

### 功能层
- [ ] Reader 边界测试全覆盖 (缺失/坏数据/节假日/路径错误)
- [ ] GUI 只读展示情绪,正式信号零变化 (Phase 3 结束时)
- [ ] 情绪进 GUI 走缓存,不全量扫 JSONL

### 有效性层 (Phase 4,让数据说话,无硬指标)
- [ ] 影子回测输出 Baseline vs Shadow 对比
- [ ] walk-forward 稳定性已评估
- [ ] 若证伪,结论已记录

### 决策层 (Phase 6)
- [ ] 情绪增强默认不改变正式信号 (relax=0)
- [ ] 仅用户应用 profile 时生效,可回滚
- [ ] 数据不足时情绪加成不生效

---

## 5. 风险与预案

### 风险 1: 假设被证伪 (Phase 1.5)
**预案**: 这是**预期内的有效结果**,不是失败。记录结论,转向其他召回增强方向 (如放宽 event_reaction、语义题材合并)。

### 风险 2: Qeyes 涨停数据缺失/无连板字段
**预案**: 先用日线涨幅代理 + 连板高度代理,并在 `data_quality` 标注,不假装完整。

### 风险 3: 影子回测显示过拟合 (Phase 4)
**预案**: walk-forward 不稳则停止接入。分层输出隔离 P1_SENTIMENT。

### 风险 4: GUI 性能被拖慢
**预案**: 硬约束走缓存/读模型。情绪按日缓存,盘中增量。参考现有读模型 spec。

### 风险 5: TDX 实时监控不可用
**预案**: 盘中用日线代理 (标注 partial),盘后从 Qeyes alerts 补全,次日盘前刷新。

### 风险 6: 权重拍脑袋导致排序被打乱
**预案**: 所有权重都是回测参数空间,默认值保持现状不变,只有应用 profile 才改变。

---

## 6. CLI 风格约定 (Codex 修正)

themeflow CLI 是 **argparse 子命令风格** (已核实 `cli.py`),不是 Click。新增命令必须遵循现有模式:

```python
# themeflow/cli.py 现有模式
def cmd_sentiment_report(args: argparse.Namespace) -> int:
    ...

# 在 build_parser() 中注册
sr = sub.add_parser("sentiment-report")
sr.add_argument("--config", required=True)
sr.add_argument("--start", required=True)
sr.add_argument("--end", required=True)
sr.add_argument("--output", required=True)
sr.set_defaults(func=cmd_sentiment_report)
```

**禁止**使用 `@cli.command` / `click.option`。

---

## 附录: 相关文件清单

**Phase 1-2 新增**:
- `docs/specs/limit-structure-data-schema.md`
- `reports/data_quality/qeyes_limit_up_coverage_*.md`
- `docs/analysis/sentiment-hypothesis-validation.md`
- `themeflow/market/limit_structure.py`
- `tests/test_limit_structure.py`
- `themeflow/schemas.py` (扩展)

**Phase 3-4 修改/新增**:
- `themeflow/second_wave/samples.py` (只加字段)
- `themeflow/gui/service.py` + `static/app.js` (只读 + 缓存)
- `reports/backtest/sentiment_shadow/*`
- `docs/analysis/sentiment-shadow-backtest-report.md`

**Phase 5-6 修改** (仅在前置验证通过后):
- `themeflow/second_wave/parameters.py`
- `themeflow/second_wave/optimizer.py`
- `themeflow/lifecycle/engine.py`
- `themeflow/attention/router.py`
- `themeflow/evaluator/attention.py`
- `themeflow/evaluator/pipeline.py`

**Phase 7 文档**:
- `docs/architecture.md`, `docs/algorithms.md`, `README.md`, `docs/legacy_issues.md`

**配置**:
- `configs/themeflow.json` (新增 qeyes_root, sentiment_lookback_days, enable_sentiment_cycle)
