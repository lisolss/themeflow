# ThemeFlow P0: 主线雷达 — 开发方案

> 目标：将 ThemeFlow 每日 100-700 条平铺 signals 压缩为 5-8 条主线级判断，输出结构化的"主线雷达"日报。

> 2026-07-02 状态注记：二波回测交易流水、二波参数应用/筛选、信号中心来源切换、自动计划任务和轮动雷达第一版已经先行落地；本方案仍聚焦“主线压缩 + 核心股分层 + 交易剧本 + 日报渲染”，尚未由轮动雷达替代。

---

## 一、现状与问题

### 当前数据流

```
冷启动/全量导入 → Theme Pool → Evidence 构建 → Lifecycle 状态机
→ Evaluator Pipeline → Signal Emitter → Signal Ranker → render_daily_report()
```

### 核心痛点

1. **信号碎片化**：芯片链的"芯片""存储芯片""先进封装""英伟达""CPO概念"是 5 条独立 signal，实际是同一条主线的不同分支
2. **why_now 泛化**：每条 P1 signal 的 why_now 都是"题材催化、龙头、RS 和扩散率同时确认，进入启动状态"，无增量决策价值
3. **缺少交易层次**：平铺 signal 列表无法回答"今天到底该关注哪条线""处于什么阶段""怎么操作"

### 不改的部分

- `evaluator/pipeline.py` — 信号生成逻辑
- `lifecycle/engine.py` — 状态机
- `signals/emitter.py` — 信号发射
- `signals/ranker.py` — 信号排序
- `second_wave/` — 二波模块
- `outcome/` — 结果回灌

**只改输出层**：在现有 signals 和报告生成之间插一层 **主题聚类 + 主线评分 + 雷达渲染**。

---

## 二、需要新建的文件

### 2.1 `themeflow/report/cluster.py` — 主题聚类器

**输入**：`list[Signal]`（已排序的信号列表）

**输出**：`list[MainLineCluster]`（聚类后的主线列表）

**聚类策略**：

```python
@dataclass
class MainLineCluster:
    name: str                          # 主线名，如"芯片/存储/英伟达链"
    themes: list[str]                  # 包含的 theme_id 列表
    signals: list[Signal]              # 包含的 signal 列表
    top_concepts: list[str]            # 覆盖最多的概念标签
    top_industries: list[str]          # 覆盖最多的行业标签
    composite_score: float             # 综合评分
    capital_strength: str              # "强" / "中" / "弱"
    diffusion_breadth: str             # 扩散率: "强" / "中" / "弱"
    lifecycle_phase: str               # 生命周期阶段
    core_stocks: CoreStockTiers        # 核心股分层
    trading_playbook: TradingPlaybook  # 交易剧本
```

**聚类算法**：

1. 提取每条 signal 对应 theme 的 `concepts`（概念标签）和 `industries`（行业标签）
2. 计算 themes 之间的 Jaccard 相似度（concept 重叠率 + industry 重叠率）
3. 相似度 > 0.3 的归为同一聚类
4. 聚类命名：取 top-3 最高频 theme name，用 "/" 连接
5. 每个聚类取包含的 signals 的 ranking_score 加权平均作为 composite_score

```python
def cluster_themes(signals, themes, threshold=0.3):
    """将 signals 按 theme 的概念/行业重叠度聚类为主线条"""
    # 1. 构建 theme_id → concepts + industries 映射
    # 2. 计算成对 Jaccard 相似度
    # 3. 贪心/连通分量聚类
    # 4. 生成 MainLineCluster 列表
    # 5. 按 composite_score 降序排序
```

### 2.2 `themeflow/report/mainline.py` — 主线评分与阶段判定

**输入**：`MainLineCluster`

**输出**：评分后的 `MainLineCluster`，含 lifecycle_phase、capital_strength、trading_playbook

**阶段判定逻辑**：

```python
def classify_phase(cluster, market_attention):
    """
    基于信号中包含的 to_state 分布 + market_attention 判断主线阶段：
    
    - 主升延续: 多条 signal to_state=MAIN_WAVE 或 IGNITION，blocked=false
    - 分歧: 有 signal 从 MAIN_WAVE→DIVERGENCE 过渡
    - 二波启动: to_state=RESURRECTION，dormancy_days 足够
    - 加速后高风险: pre_runup_risk > 0.15 且 breadth 仍高
    - 退潮: to_state=FADING 或 DORMANT
    - 启动: new IGNITION signals
    """
```

**资金强度**：

```python
def capital_strength(cluster):
    # 取 cluster 中所有 signals 的 ranking_features.capital_intensity 均值
    # > 0.6 → "强", > 0.3 → "中", else "弱"
```

**扩散率**：

```python
def diffusion(cluster):
    # 取 breadth 均值
    # > 0.5 → "强", > 0.3 → "中", else "弱"
```

### 2.3 `themeflow/report/core_stocks.py` — 核心股分层

**输入**：`MainLineCluster` + Theme 的 `leader_pool` / `core_pool`

**输出**：`CoreStockTiers`

```python
@dataclass
class CoreStockTiers:
    leader: list[str]       # 龙头：最早涨停/连板/带动板块（从 leader_pool 取前 2）
    zhongjun: list[str]     # 中军：成交额最大/趋势最稳（需市场数据补充）
    tanxing: list[str]      # 弹性：20cm/次新/小市值（需市场数据补充）
    buzhang: list[str]      # 补涨：低位扩散（仅作情绪证据，不建议交易）
    diffusion_count: int    # 扩散个股总数
```

**注意**：leader 可以直接从现有 `leader_pool` 取。中军/弹性需要补充市场数据（成交额、市值、涨跌幅），第一版可以先从 Qeyes 快照中提取。

### 2.4 `themeflow/report/radar_render.py` — 主线雷达渲染

```python
def render_mainline_radar(clusters, market_attention, benchmark) -> str:
    """生成主线雷达日报的 markdown 文本"""
    # 格式参考：
    # ## 今日主线雷达
    # 
    # ### 1. 芯片/存储/英伟达链  ★★★  主升延续
    # 资金强度：强 | 扩散率：强 | 涵盖分支：存储、先进封装、CPO
    # 
    # 龙头：300489（先进封装，连板带动板块）
    # 中军：002119（存储，成交额最大）
    # 弹性：300706（20cm）
    # 补涨扩散：5 只，仅作情绪证据
    # 
    # 今日动作：不可追后排。板块已连续加速，明日重点观察核心股分歧承接。
    # 失败条件：龙头 300489 放量跌破 5 日线 | 中军 002119 缩量至前日 50%
```

### 2.5 `themeflow/report/trading_playbook.py` — 交易剧本生成

**输入**：`MainLineCluster` 的 lifecycle_phase + capital_strength + diffusion

**输出**：`TradingPlaybook`

```python
@dataclass
class TradingPlaybook:
    action: str           # "追涨禁止" / "等分歧" / "分歧低吸观察" / "弱转强确认" / "只看不做"
    reason: str           # 操作理由
    watch_points: list[str]  # 明日观察点
    failure_conditions: list[str]  # 失败条件
```

**剧本规则**（规则引擎，非 LLM）：

| 阶段 | 资金强度 | 扩散率 | 动作 | 理由 |
|------|---------|--------|------|------|
| 主升延续 | 强 | 强 | 不可追后排 | 板块连续加速，追高风险大 |
| 主升延续 | 中 | 中 | 等分歧 | 资金不够强，需等回调确认 |
| 分歧 | 强 | 中 | 分歧低吸观察 | 高位分歧，看承接力度 |
| 分歧 | 弱 | 弱 | 只看不做 | 分歧加资金弱，放弃 |
| 二波启动 | 中+ | 中+ | 弱转强确认 | 首次回流，需要次日确认 |
| 二波启动 | 强 | 强 | 可做核心 | 真正的二波启动 |
| 加速后高风险 | 任意 | 任意 | 只看不做 | 高位风险 |
| 退潮 | 任意 | 任意 | 放弃 | 不在退潮期参与 |

---

## 三、需要修改的现有文件

### 3.1 `themeflow/report/render.py`

**只新增**，不删改现有函数：

1. 新增 `render_mainline_radar()` 函数（或导入自 `radar_render.py`）
2. 修改 `render_daily_report()` 增加 `radar_first` 参数，当为 True 时优先输出主线雷达章节
3. 保留现有 signals 列表作为"附录"（用 `## 附录：完整信号列表` 包裹）

### 3.2 `themeflow/cli.py`

修改日报命令：在生成报告时传入 `radar_first=True`。

### 3.3 `themeflow/report/__init__.py`

导入新模块。

---

## 四、数据依赖

### 4.1 现有可用数据

每个 `Signal` 对象包含：

| 字段 | 来源 | 用于 |
|------|------|------|
| `theme_id` | Theme | 聚类 |
| `priority` / `signal_type` | Emitter + Ranker | 过滤（只聚类 P0-P3） |
| `leader_pool` | Theme | 核心股 leader |
| `sector_equal_pool` | Theme | 核心股中军候选 |
| `ranking_features.effective_score` | Ranker | 综合评分 |
| `ranking_features.breadth` | Market Evidence | 扩散率 |
| `ranking_features.capital_intensity` | Market Evidence | 资金强度 |
| `ranking_features.pre_runup_risk` | Market Evidence | 追高风险 |
| `ranking_features.second_wave_score` | Second Wave | 二波判断 |
| `ranking_features.blocked` | Attention | 阻塞状态 |
| `to_state` | Lifecycle | 阶段判定 |
| `from_state` | Lifecycle | 过渡方向 |
| `why_now` | Emitter | 保留原文 |
| `failure_condition` | Lifecycle | 失败条件 |

### 4.2 Theme 概念/行业数据

每个 `Theme` 有：`concepts`（概念标签列表）和 `industries`（行业标签列表）。这些是聚类的基础。

### 4.3 需要的额外数据（第一版可暂缺）

- 个股成交额（用于中军识别）→ 从 Qeyes 快照提取
- 个股市值（用于弹性识别）→ 从 Qeyes 快照提取

---

## 五、实现步骤

### Step 1: 聚类器 (`cluster.py`)
- 读 schemes.py 获取 Theme 的 concepts/industries
- 实现 Jaccard 相似度计算
- 实现贪心聚类
- 单元测试：用 7/2 的实际 signal 数据验证聚类结果是否合理

### Step 2: 主线评分 (`mainline.py`)  
- 实现阶段判定函数
- 实现资金强度/扩散率计算
- 单元测试

### Step 3: 核心股分层 (`core_stocks.py`)
- 从 leader_pool/sector_pool 提取 leader
- 第一版中军/弹性用简化规则（如按 sector_pool 排序前几个）

### Step 4: 交易剧本 (`trading_playbook.py`)
- 实现规则引擎
- 单元测试所有阶段×强度组合

### Step 5: 雷达渲染 (`radar_render.py`)
- 实现 markdown 渲染
- 集成到 render_daily_report()

### Step 6: 集成测试
- 用 `python -m themeflow.cli report` 生成日报
- 验证输出格式和质量
- 与现有 report.md 对比

---

## 六、验证标准

1. 聚类正确性：同一大主线下的碎片 themes 被正确归入同一 MainLineCluster
2. 主线数量合理：5-8 条主线，不超过 10 条
3. 阶段判定准确：与 lifecycle 状态机输出一致
4. 交易剧本可用：动作建议与阶段+强度匹配
5. 不破坏现有功能：旧 signals 列表保留在附录中

---

## 七、文件清单

```
新建:
  themeflow/report/cluster.py          — 主题聚类
  themeflow/report/mainline.py         — 主线评分与阶段判定
  themeflow/report/core_stocks.py      — 核心股分层
  themeflow/report/trading_playbook.py — 交易剧本规则引擎
  themeflow/report/radar_render.py     — 雷达渲染

修改:
  themeflow/report/__init__.py         — 导出新模块
  themeflow/report/render.py           — 新增 render_mainline_radar()
  themeflow/cli.py                     — 命令行集成
```

---

## 八、参考

- 讨论笔记：`docs/discussion/2026-07-02-themeflow-second-wave-iteration-notes.md`
- 实际信号数据：`reports/daily/signals_all_actionable.jsonl`
- 盘中报告：`reports/intraday/2026-07-02/17-36/report.md`
- 二波回测：`reports/backtest/second_wave/second_wave_20260702_080713/`
