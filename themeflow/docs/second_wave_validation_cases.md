# 题材二波固定验收案例集

生成日期：2026-07-07

本文档用于约束题材二波参数、`attention_block_mode`（注意力阻断模式）和 active profile 应用前的回测验收。目标不是为某个单一案例调参，而是判断一组参数是否在多种真实二波结构上稳定有效。

## 核心边界

- 验收对象只覆盖 `dormant -> resurrection`（沉寂到复燃）、`dormant_candidate`（沉寂候选）和 `fake_rebound`（假反弹）相关判断。
- `ignition`（点火）代表首次启动，暂不纳入 second-wave active profile 参数化，也不作为本案例集的调参目标。
- sentiment shadow / Phase 1.5 是研究验证，不得混入正式 second-wave active profile 验收。
- 单个案例不能决定参数。任何参数窗口都必须同时看 precision（精确率）、recall（召回率）、max_drawdown（最大回撤）、trade_count（交易笔数）、missed attribution（漏判归因）和稳定性。
- 修复前旧回测产物如果缺少 `effectiveness_as_of_audit`，只能作为参考，不能作为严格可信基线。

## 案例集

| 编号 | 方向 | 案例定位 | 预期覆盖的问题 | 当前状态 |
|------|------|----------|----------------|----------|
| SW-01 | MLCC / 元器件涨价 | 早期一波后沉寂，再由涨价和资金反馈触发二波 | 典型 `dormant -> resurrection`，检验沉寂天数、涨价催化、龙头反馈和 attention release | 待用本地 signals/outcome 核实日期 |
| SW-02 | 铜 / 小金属 / 稀缺资源 | 商品涨价或资源逻辑反复发酵 | 非 AI 链二波，检验大宗涨价题材在不同资金环境下是否被识别 | 待用本地 signals/outcome 核实日期 |
| SW-03 | 稀土 / 小金属政策或涨价 | 政策、供给扰动和涨价共振 | 检验 news、history、chip_cooling 和 breadth 对资源题材的适配性 | 待用本地 signals/outcome 核实日期 |
| SW-04 | 创新药 / 医药 | 催化复燃但资金扩散可能较慢 | 检验低相关行业、弱主线环境下的二波召回，避免只适配科技线 | 待用本地 signals/outcome 核实日期 |
| SW-05 | 光模块 / 算力链 | 强主线内部二波或分歧后修复 | 检验拥挤、前置涨幅、主线资金卡位下的 precision 和回撤 | 待用本地 signals/outcome 核实日期 |
| SW-06 | 机器人 / 物理 AI | 高关注度主线反复活跃 | 检验 crowding、pre_runup 和 P0/P1 cap 是否避免追高 | 待用本地 signals/outcome 核实日期 |
| SW-07 | 黄金 / 贵金属 | 主线科技退潮时支线反馈 | 检验小盘子或低资金份额题材是否因 `blocked` 静态规则被误杀 | 待用本地 signals/outcome 核实日期 |
| SW-08 | 银行 / 防御或红利 | 低波动、低弹性、资金避险反馈 | 作为反例或弱弹性样本，检验系统是否过度放宽导致假二波 | 待用本地 signals/outcome 核实日期 |

## 每个案例必须固化的字段

正式验收前，每个案例都要从本地数据补齐以下字段：

- `case_id`：固定编号，例如 `SW-01`。
- `theme_names`：题材名、同义名、GUI 展示名。
- `expected_window`：人工认定的观察窗口，使用交易日日期范围。
- `first_wave_window`：第一波窗口。
- `dormant_window`：沉寂窗口。
- `second_wave_window`：二波窗口。
- `positive_outcome_horizon`：T+3、T+5、T+10 中主要验证周期。
- `expected_label`：`resurrection`（复燃）、`dormant_candidate`（沉寂候选）、`fake_rebound`（假反弹）或 `negative_control`（反例）。
- `source_artifacts`：对应 daily/intraday snapshot、signals、outcomes、market data 和 news/event 来源路径。
- `data_quality`：是否有 as-of 审计、是否使用 historical backfill proxy、是否缺行情或缺 outcome。

## 验收口径

候选 profile 至少需要同时满足：

- 不依赖单案例收益最高。SW-01 到 SW-08 中至少覆盖 5 个有效案例，且不能只覆盖 AI/科技链。
- `resurrection_precision` 不得因放宽 `attention_block_mode` 明显恶化；若 precision 下降，必须由 recall、交易笔数和回撤共同证明值得。
- `resurrection_recall` 必须相对当前可信 baseline 有可解释提升，且 missed attribution 的主要原因要发生变化。
- `trade_count` 不能过低。低于 active profile 质量门槛的 profile 不能应用。
- `max_drawdown`、`pre_runup_high`、`crowding_high` 不能集中恶化。
- `fake_rebound` 过滤不能被明显削弱，尤其不能把 SW-08 这类弱弹性或避险反馈样本误升为强 BUY。

## attention_block_mode 专项对照

每次验证 `attention_block_mode` 时至少比较三组：

```text
hard:
  硬阻断。blocked_by_attention 进入 hard_blockers。

penalty:
  惩罚。blocked_by_attention 不硬阻断，扣 blocked_penalty，写入 risk_flags。

off:
  关闭。忽略 blocked 对二波决策的影响，只作为诊断字段。
```

对照结论必须回答：

- `penalty` 是否提升了 SW-01、SW-04、SW-07 这类被主线压制但边际转强题材的召回？
- `penalty` 是否让 SW-08 或其他弱反馈样本误入 BUY？
- `off` 是否明显恶化 precision 或回撤？如果是，不能进入正式 active profile。
- 趋势保护字段 `capital_share_trend_5d`、`score_growth_5d`、`share_growth_5d` 是否真实存在于回测样本，而不是只在代码中有能力。

## 在线物化链路固定验收

除历史收益案例外，active profile 上线后还必须通过以下运行时验收：

| 编号 | 场景 | 操作 | 预期 |
|------|------|------|------|
| MV-01 | 首次物化 | 删除空测试目录中的 runtime 产物后执行 `second-wave-refresh --force` | 生成 `latest.json`、`refresh_status.json`、`cache.sqlite3`；快照 `status=ready`，source revision 与正式信号一致 |
| MV-02 | 输入未变化 | 对同一 source/参数/上下文再次执行刷新 | 返回 `noop`，不替换最后成功快照，GUI 数据时间不被伪造为新信号时间 |
| MV-03 | source 中途变化 | 在标准化后、发布前切换正式信号文件 revision | 本轮状态为 `source_changed`，不得发布混合 revision 快照，下一轮重试 |
| MV-04 | 后台失败 | 模拟行情文件损坏、锁冲突或标准化异常 | `refresh_status.json` 记录失败；`latest.json` 保持最后成功内容；GUI 显示 delayed/stale/failed 而不清空 last-good rows |
| MV-05 | 空筛选结果 | active profile 对当前输入 `selected_count=0` | 快照仍为 ready；GUI 显示 0/input 和主要过滤原因，不把空结果误报为任务失败 |
| MV-06 | freshness 边界 | 构造 6、10、20 分钟数据年龄 | 分别显示 fresh、delayed、stale；日期型 `source_as_of` 使用 snapshot 生成时间算年龄 |
| MV-07 | GET 只读 | 请求 `/api/signals?source=second_wave` | 只读物化快照并分页，不调用行情 CSV、effectiveness 全量加载或 `normalize_second_wave_signal` |

物化验收只证明在线读模型正确、及时、可恢复；它不能替代 SW-01 至 SW-08 的策略收益和误判验收。

## 下一步

1. 从 `reports\daily`、`reports\intraday`、`reports\backtest\second_wave`、`data\memory` 和 `F:\share\trade_data` 中补齐每个案例的日期窗口与数据来源。
2. 生成案例集 JSON/CSV，作为二波回测的固定过滤标签。
3. 用同一时间口径跑 baseline、`attention_block_mode=hard`、`penalty`、`off` 对照。
4. 只有当候选 profile 通过本案例集和质量门槛，才允许在 GUI 中应用为正式 second-wave active profile。
