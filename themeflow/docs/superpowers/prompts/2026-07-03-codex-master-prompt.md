# Codex 总提示词: 涨停/连板/情绪周期接入 (安全闸版本 v2)

**定位**: ThemeFlow 二波系统的**召回增强候选方向**  
**核心原则**: **先验证、再接入、最后影响决策**。假设可能被证伪,证伪也是有效结论。

---

## 安全闸结构

```
Phase 1   → 纯数据探索,不改代码
Phase 1.5 → 假设验证 (情绪能否解释漏掉的二波?) ← 关键安全闸
Phase 2   → Reader 实现 + 边界测试,不接入决策
Phase 3   → GUI/报告只读展示,正式信号零变化
Phase 4   → 影子回测,不改正式信号 ← 让数据说话
Phase 5   → 参数空间接入 (默认 relax=0,不变)
Phase 6   → 仅用户应用 profile 时生效
Phase 7   → 文档、性能、监控
```

**每个 Phase 结束后停下复核。Phase 1.5 假设证伪则后面全部不做。**

---

## 开发计划文件位置

完整计划 (含数据模型修正、安全闸说明):
```
C:\share\trade\themeflow\docs\superpowers\plans\2026-07-03-market-structure-enhancement.md
```

讨论笔记 (系统认知 + 方向):
```
C:\share\trade\themeflow\docs\discussion\2026-07-02-themeflow-second-wave-iteration-notes.md
```

---

## 硬约束 (每个 Phase 都适用)

1. **CLI 风格**: 现有 CLI 是 `argparse` 子命令,禁止使用 Click
2. **数据缺失**: Reader 必须 fail-open (返回空结构 + warning),不崩溃；但空结构必须带 `data_quality="missing"` 或 `insufficient`,不能在假设验证/回测里被当成真实冰点
3. **性能**: 情绪数据进 GUI 必须走缓存/读模型,不全量扫 JSONL；缓存必须记录 `source_path`、`size`、`mtime_ns`、`computed_at`、`data_quality`、`session`
4. **权重**: 所有情绪权重/加成是**回测参数空间**,不是硬编码常数
5. **数据边界**: 盘后 (complete) / 盘中 (partial) / 不足 (insufficient) 显式区分
6. **正式信号隔离**: Phase 5 之前正式 P0/P1/P2 信号必须零变化
7. **测试**: 必须覆盖缺失数据、坏 JSONL、节假日、路径不存在、旧逻辑回退

---

## Phase 1: 数据探索 (纯只读)

**提示词**:

```
我正在做 ThemeFlow 二波系统的"涨停/连板/情绪周期接入"迭代 (安全闸版本)。

当前是 Phase 1: 数据探索。要求纯只读,不改任何代码。

请阅读完整计划:
C:\share\trade\themeflow\docs\superpowers\plans\2026-07-03-market-structure-enhancement.md

然后按计划执行 Phase 1 任务:
1. 探索 Qeyes 涨停数据存储 (检查 C:\share\trade\Qeyes\data\limit_up_alerts\*.jsonl 或数据库)
2. 读取真实样本,展示实际字段结构
3. 评估历史覆盖 (最早/最新日期、缺失天数、对照交易日历)
4. 基于真实字段设计 schema (写入 docs/specs/limit-structure-data-schema.md)
5. 生成数据覆盖报告 (写入 reports/data_quality/)

注意:
- 如果 limit_up_alerts 目录不存在,搜索 Qeyes 其他位置 (Qbase.data_path, 配置文件)
- 如果缺少连板高度字段,记录缺失,并设计"从日线推算连板代理"的方案
- schema 必须基于你看到的真实字段,不要照搬计划里的推测
- 对照 Qeyes 的 monitor_limit_up.py 和 limit_up_enricher.py 确认写入格式

完成后输出:
- docs/specs/limit-structure-data-schema.md
- reports/data_quality/qeyes_limit_up_coverage_YYYY-MM-DD.md
```

---

## Phase 1.5: 假设验证 (关键安全闸)

**提示词**:

```
我正在做 ThemeFlow 二波系统的"涨停/连板/情绪周期接入"迭代。

Phase 1 已完成,数据 schema 已落地在:
docs/specs/limit-structure-data-schema.md

当前是 Phase 1.5: 假设验证。这是关键安全闸。

待验证假设: "系统漏掉的二波 (false negative) 集中发生在市场情绪冰点→回暖窗口"。
如果假设证伪,后面全部不做,这也是有效结论。

请执行:
1. 从最新二波回测产物 reports/backtest/second_wave/ 中找到 false negative 样本
   (即系统没选中,但事后 leader_excess > 0.05 的 dormant 样本)
2. 对这些样本,按 Phase 1 确认的数据路径和 schema,用临时分析脚本读取入场日的原始涨停结构 (正式 Reader 到 Phase 2 才实现)
3. 用简单移动窗口计算入场日的情绪分 (涨停数/100 + (1-炸板率) + 连板高度/10 + 赚钱效应)
4. 统计: 被漏掉的二波中,有多大比例入场日情绪分 < 0.4 (冰点) 或 < 0.55 且上升 (回暖)?
5. 对照: 全体可交易样本/全体交易日中情绪窗口占比是多少,用相对富集判断,不能只看 false negative 的绝对占比
6. 对照: 系统已捕捉的二波,情绪分布如何?
7. 用肉眼 sanity check 5-10 个日期,看情绪算法输出是否符合你的直觉

输出:
- docs/analysis/sentiment-hypothesis-validation.md

判定 (在文档结尾明确写):
- 如果 false negative 相对全体样本/交易日显著富集在情绪窗口,且数据质量充足 → "假设成立,继续 Phase 2"
- 如果无明显集中 (<30%) → "假设证伪,停止本方向"
- 如果情绪算法与直觉明显不符 → "需要修算法,暂停"

注意: 如果历史涨停数据覆盖不足 (Phase 1 报告标注缺失>5天),
先说明数据限制,再给出能给出的结论。不要因为数据不足就硬凑"假设成立"。
```

---

## Phase 2: Reader 实现

**前置**: Phase 1.5 结论为"假设成立"

**提示词**:

```
我正在做 ThemeFlow 二波系统的"涨停/连板/情绪周期接入"迭代。

Phase 1.5 已验证假设成立。

当前是 Phase 2: Reader 实现。

请阅读:
- 完整计划: docs/superpowers/plans/2026-07-03-market-structure-enhancement.md (第2-3节)
- Phase 1 产物: docs/specs/limit-structure-data-schema.md

然后实现:
1. themeflow/market/limit_structure.py
   - LimitStructureReader: read_daily_structure(date), read_range(start, end)
   - SentimentCycleCalculator: calculate(recent_structures)
   - 必须 fail-open (缺失/坏数据返回空结构,不崩溃)
   - 空结构必须携带 `data_quality` 和 `missing_reason`,假设验证/影子回测默认排除 missing/insufficient 样本或单独统计
   - SentimentCycle 含 data_quality 字段 ('complete'/'partial'/'insufficient'/'missing')

2. themeflow/schemas.py 新增 LimitUpStructure, SentimentCycle
   - 使用 Phase 1 schema 里确认的字段,不是计划里的推测

3. tests/test_limit_structure.py 必须覆盖:
   - 文件不存在 → 空结构
   - 坏 JSONL (半行/非法 JSON) → 空结构 + error log
   - 节假日/非交易日 → 空结构 (不是错误)
   - 部分交易日缺失 → 覆盖天数正确计算
   - Qeyes 路径不存在 → 空结构
   - 字段缺失 (无连板高度) → 默认值 1
   - data_quality 正确标注
   - 旧逻辑不变: 现有评估流水线不受影响

参考现有 reader 模式: themeflow/market/qeyes_reader.py
CLI 风格: argparse (不是 Click), 参考现有 cmd_xxx 和 add_parser 模式

完成后运行测试:
python -m unittest tests.test_limit_structure -v
```

---

## Phase 3: 只读可观测

**前置**: Phase 2 测试通过

**提示词**:

```
我正在做 ThemeFlow 二波系统的"涨停/连板/情绪周期接入"迭代。

Phase 2 Reader 已实现并通过测试。

当前是 Phase 3: 只读可观测。核心要求: 正式信号零变化。

任务:
1. 二波回测样本补齐情绪字段 (只加字段,不改筛选逻辑):
   - themeflow/second_wave/samples.py 新增:
     entry_sentiment_phase, entry_sentiment_score, entry_limit_ups,
     entry_board_height, first_wave_limit_ups, data_quality
   - 这些字段只用于展示和后续影子回测,不参与当前评分

2. GUI 系统状态只读展示情绪:
   - /api/system-status 新增 sentiment_cycle 字段
   - 前端显示阶段/分数/趋势/涨停数/连板/炸板率

3. GUI 性能硬约束:
   - 情绪数据必须走日级缓存 (当日计算一次,存 JSON)
   - 缓存 key 至少包含 source_path + size + mtime_ns + session(intraday/post_market)
   - 缓存 payload 必须包含 computed_at、data_quality、source_fingerprint
   - 不允许每次 /api/system-status 调用都全量扫 JSONL
   - 参考: docs/superpowers/specs/2026-07-03-themeflow-performance-read-model-design.md

4. 数据边界:
   - 盘后数据: 显示 '完整'
   - 盘中数据: 显示 '盘中(部分)' + 标注 partial
   - 数据不足: 显示 '数据不足,情绪参考无效'

5. 验证: 正式信号零变化
   - 运行 pre_market.ps1 或 evaluate,对比输出是否与未改前一致
   - signals.jsonl 的 P0/P1/P2/P4 数量和内容必须不变

完成后产物:
- 更新的 second_wave/samples.py (只加字段)
- 更新的 gui/service.py + static/app.js (只读 + 缓存)
- 验证报告: "正式信号零变化确认"
```

---

## Phase 4: 影子回测

**前置**: Phase 3 完成,正式信号零变化已确认

**提示词**:

```
我正在做 ThemeFlow 二波系统的"涨停/连板/情绪周期接入"迭代。

Phase 3 完成,情绪字段已加入样本且正式信号零变化。

当前是 Phase 4: 影子回测。目标: 让数据说话,不设硬指标。

任务:
1. 在 second_wave/optimizer.py 增加影子模式:
   - 对历史样本模拟"情绪窗口放宽门槛"的效果
   - 影子不改实际正式信号

2. 三组对比:
   - Baseline: 当前默认参数
   - Shadow-A: 情绪窗口内 (ice_point/warming) 放宽 dormancy_days_min 和 historical_hit_min
   - Shadow-B: 情绪窗口 + 结构确认 (题材内涨停数 >= 1)

3. 输出对比指标:
   - recall / precision / avg_leader_excess / max_drawdown
   - walk-forward 稳定性 (前半段 vs 后半段参数是否一致)
   - 情绪窗口命中的样本收益 vs 非窗口样本收益

4. 敏感性分析:
   - sentiment_lookback_days: 3 / 5 / 7
   - 情绪分阈值: 0.3 / 0.4 / 0.5
   - dormancy_days_min: 10 / 15 / 20 / 30

产物:
- reports/backtest/sentiment_shadow/shadow_YYYYMMDD_HHMMSS/
  - shadow_baseline.json
  - shadow_A.json
  - shadow_B.json
  - comparison.json
- docs/analysis/sentiment-shadow-backtest-report.md

在报告结尾明确写判定:
- "影子回测有效,建议进入 Phase 5" (precision 未崩 + recall 提升 + walk-forward 稳)
- "影子回测无效/过拟合,建议停止接入" (precision 崩/不稳)
- "数据不足,需等待更多交易日"

不设 recall 硬指标。不能为了"看起来有效"去 cherry-pick 参数。
```

---

## Phase 5-6-7 (仅在 Phase 4 判定"有效"后执行)

**Phase 5 提示词**:

```
Phase 4 影子回测判定为有效。

当前是 Phase 5: 参数空间接入。

核心约束:
- 情绪窗口参数的默认值必须使正式信号保持不变 (relax=0)
- 所有情绪权重是可遍历参数,不是硬编码
- CLI 用 argparse 风格

任务:
1. second_wave/parameters.py 新增:
   - sentiment_ice_point_relax (默认 0.0, 冰点窗口放宽幅度)
   - sentiment_warming_relax (默认 0.0)
   - require_structure_confirm (默认 True)
   - min_theme_limit_ups (默认 1)
   这些参数加入 coarse_to_fine 遍历

2. second-wave-backtest 支持遍历新参数

3. 验证: 默认参数下正式信号零变化
```

**Phase 6 提示词**:

```
Phase 5 完成,新参数已加入遍历空间。

当前是 Phase 6: 决策层接入 (仅用户 apply 时生效)。

核心约束:
- 默认 relax=0,不动正式信号
- 用户 apply profile 后才生效
- 数据不足 (insufficient) 时情绪加成不生效
- 区分 P1_SENTIMENT (情绪窗口触发) vs P0_RESURRECTION (严格规则)
- 资金证据边界不变

任务:
1. lifecycle/engine.py _can_resurrect 读取 active 参数中的情绪项
2. attention/router.py 参数化情绪加成 (默认加成=0)
3. 通过 apply_strategy_profile 应用
```

**Phase 7 提示词**:

```
Phase 6 完成,情绪增强可通过 profile 控制。

当前是 Phase 7: 文档、性能与监控。

任务:
1. 更新 docs/architecture.md (新增 Limit Structure 模块 + 标注启发式)
2. 更新 docs/algorithms.md (情绪周期算法 + 标注待校准)
3. 更新 README.md (配置项 + CLI 示例, argparse 风格)
4. 更新 docs/legacy_issues.md (记录假设验证结论)
5. 性能: 确认 GUI 情绪缓存策略已落地
6. 监控: 情绪数据缺失率、缓存命中率
```

---

## 如果假设被证伪怎么办

Phase 1.5 假设证伪是**有效结论,不是失败**。

此时产出:
- `docs/analysis/sentiment-hypothesis-validation.md` (含结论: 假设证伪)
- 开发计划标记为"方向已验证不成立"

建议转向的替代方向:
- 放宽 `event_reaction_rs` 或 `min_event_breadth` (降低结构门槛)
- 接入语义题材合并 (减少因命名碎片导致的 effective_score 失真)
- 补齐更多原生历史样本 (替代 legacy fallback)
- 完善"老龙反包 vs 新龙启动"区分

---

## 关于性能方向的说明

系统当前有独立的性能优化方向 (JSON/JSONL 偏大、GUI 刷新慢)。
本方案的 Phase 3 要求**情绪数据必须走缓存**,不允许加重这个问题。

如果性能读模型方案 (`docs/superpowers/specs/2026-07-03-themeflow-performance-read-model-design.md`)
已实现,情绪数据应作为其中一个域走同一缓存层。如未实现,Phase 3 需要自建日级缓存。

---

## 时间估算 (比 v1 更保守)

- Phase 1: 0.5-1 天
- Phase 1.5: 1-2 天 (含人工标注)
- Phase 2: 2-3 天 (含完整边界测试)
- Phase 3: 2 天
- Phase 4: 2-3 天
- Phase 5-7: 2-3 天

总计: 约 10-14 天 (不是 v1 的 3 天)。但如果 Phase 1.5 证伪,1-3 天就能结束。

---

祝开发顺利。记住: 假设验证 > 快速交付。证伪也是进展。
