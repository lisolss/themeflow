# 行业机会持续跟踪 Implementation Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** 用户只输入行业名称，由LLM自动生成可审计的行业研究剧本，并通过持久化WatchRegistry、增量证据、验证队列和双状态机持续跟踪行业机会，在板块全面大涨前识别基本面变化并与现有资金确认闭环。

**Architecture:** 保留现有采集、去重、EventMemory、Theme、市场证据、Attention、Lifecycle和Signal链路，不推倒重建。在Ingest与Theme之间增加领域证据层，在ThemeState旁增加独立的OpportunityStage，基本面成熟度只输出L1-L3观察信号；只有现有市场证据确认后，才允许进入L4并交给现有信号层。所有状态、配置和结果保持point-in-time、append-only和可回放。

**Tech Stack:** Python 3.11、dataclasses、JSON/JSONL、SQLite、pytest、现有ThemeFlow CLI/GUI、Qeyes市场数据。

**方法论依据:** `docs/industry_opportunity_detection_methodology.md`

---

## 0. 现状审计与设计决策

### 已有可复用能力

- `themeflow/ingest/messages.py`：多源消息标准化和轻量事件抽取；
- `themeflow/discovery/events.py`：10交易日EventMemory、严格as-of和资金异动补新闻；
- `themeflow/theme/storyline.py`：事件故事线聚类；
- `themeflow/theme/thesis.py`：初版逻辑链、假设、风险和失效条件；
- `themeflow/evaluator/summary.py`：Theme/Evidence构建及历史有效性；
- `themeflow/discovery/engine.py`：事件与资金共振、纯资金先行分类；
- `themeflow/market/*`：RS、breadth、leader、实时资金；
- `themeflow/state/*`、`memory/*`、`outcome/*`：状态和结果账本；
- `themeflow/signals/ranker.py`：资金确认后的排序和拥挤惩罚；
- GUI和CLI已有审计、报告、回放、回测入口。

### 关键缺口

1. 当前Event结构过轻，`event_type`基本只有涨价、需求和风险；
2. 同一事件的转载去重与“独立来源家族”未显式建模；
3. Thesis仍是关键词模板，缺少行业驱动、盈利传导、证伪和验证日程；
4. 没有用户可配置的行业Playbook；
5. 基本面成熟度和市场交易生命周期混在ThemeState语境中；
6. 没有行业基线、边际变化、预期差和公司暴露度；
7. 缺少“只报新增变化”的机会卡片；
8. 现有回测重市场信号命中，未衡量提前量、机会召回和重复告警。

### 强制边界

- 不修改现有BUY资金确认硬门槛；
- 不允许LLM直接改OpportunityStage或ThemeState；
- 首版使用规则和结构化抽取，LLM只做候选提取、解释和质疑；
- 不先做embedding/vector DB；先把原子事件、时间、来源家族和阶段规则做正确；
- 不用创新药一个案例调参，至少覆盖创新药、生猪、算力涨价、铜/有色、机器人五类案例。

---

## Phase 1：行业名称输入与LLM剧本生成（P0）

### Task 0：增加最小行业关注入口

**Objective:** 用户只输入行业名称即可创建一个待生成的行业关注任务。

**Files:**
- Create: `themeflow/opportunity/watch_registry.py`
- Modify: `themeflow/cli.py`
- Create: `tests/test_watch_registry.py`

**Commands:**

```text
industry-watch add "创新药"
industry-watch list
industry-watch pause innovation_drug
industry-watch resume innovation_drug
industry-watch remove innovation_drug
```

**要求：**

- `add`只要求行业名称；
- 自动生成稳定`industry_id`，防止重复添加；
- 初始状态为`playbook_pending`或`draft`；
- 保存`created_at`、`updated_at`、`status`、`playbook_version`、`next_run_at`、通知偏好；
- 删除必须显式指定，暂停不能丢失历史账本；
- 持久化到`data/opportunity/watch_registry.json`；
- 不能因为没有Playbook而丢失用户关注项。

**验收：** 一个只含行业名字的命令即可创建可恢复的关注记录，重启后`list`仍可看到。

### Task 1：LLM生成IndustryPlaybookDraft

**Objective:** 根据行业名称自动补齐关键词、事件类型、指标、来源、传导链、公司候选和跟踪节奏。

**Files:**
- Create: `themeflow/opportunity/playbook_generator.py`
- Create: `themeflow/opportunity/playbook_prompt.py`
- Create: `themeflow/opportunity/playbook_gate.py`
- Modify: `themeflow/llm/router.py`
- Create: `tests/test_playbook_generator.py`

**LLM任务边界：**

- LLM输出严格JSON，不直接写正式配置；
- 任务名：`playbook_generation`；
- 输出必须包含`input_industry_name`、`generated_at`、`model`、`prompt_version`、`draft_payload`、`research_gaps`；
- 关键词、公司和指标都必须带`confidence`及`discovery_reason`；
- 对无法确认的内容输出`unknown`，不得猜测为事实；
- 来源只生成来源类型和查询模板，实际来源可用性由Gate检查；
- 不允许LLM触发OpportunityStage、ThemeState、BUY或正式通知。

**验收：** 用“创新药”和“生猪”调用真实或dry-run路由，都能得到结构化Draft；非法JSON、缺字段、把“初审”写成“正式纳入”等结果被Gate拒绝。

### Task 2：Playbook草稿审核、发布和版本化

**Objective:** 将LLM草稿经过结构、来源、股票映射和反证检查后，发布为正式版本。

**Files:**
- Modify: `themeflow/opportunity/playbook.py`
- Create: `themeflow/opportunity/playbook_versions.py`
- Modify: `themeflow/cli.py`
- Create: `tests/test_playbook_gate.py`

**Commands:**

```text
industry-watch generate innovation_drug
industry-watch show innovation_drug --draft
industry-watch validate innovation_drug
industry-watch publish innovation_drug
industry-watch regenerate innovation_drug
```

**版本规则：**

- Draft和Published分开保存；
- `publish`写入不可变版本，不能静默覆盖；
- 保存模型、prompt版本、输入行业名、生成时间、审核人/动作和变更摘要；
- 历史回放按当时Playbook版本；
- 不通过Gate不得进入正式持续跟踪。

**验收：** 发布后的Playbook具备版本ID和完整来源；修改关键词只生成新版本，不改写旧版本。

### Task 3：行业配置CLI与健康检查

**Objective:** 提供行业关注、LLM生成、草稿审核、发布和诊断入口。

**Files:**
- Modify: `themeflow/cli.py`
- Modify: `themeflow/system/doctor.py`
- Create: `tests/test_industry_cli.py`

**Commands:**

```text
industry-watch add "创新药"
industry-watch generate innovation_drug
industry-watch list
industry-watch show innovation_drug --draft
industry-watch validate innovation_drug
industry-watch publish innovation_drug
industry-doctor --all
```

**验收：** CLI实测完成“只输入行业名→生成草稿→校验→发布→进入watch registry”闭环；缺少LLM配置时进入明确dry-run，不伪造已生成结果；错误配置返回非0退出码。

### Task 4：新增行业机会领域模型

**Objective:** 定义可序列化、可回放的行业剧本、原子证据、规范事件、主张和机会状态。

**Files:**
- Modify: `themeflow/schemas.py`
- Create: `themeflow/opportunity/__init__.py`
- Create: `themeflow/opportunity/models.py`
- Test: `tests/test_opportunity_models.py`

**新增模型：**

- `OpportunityStage`：`baseline/anomaly/thesis_candidate/accumulating_evidence/fundamentally_validated/market_confirmed/crowded/invalidated/expired`；
- `EvidenceClass`：`confirmed_fact/sample_signal/inference/forecast/rumor`；
- `SourceTier`：`S/A/B/C/D`；
- `EvidenceUnit`：主体、动作、对象、数值、单位、时间、原文片段、来源等级、可用时间、冲突组；
- `CanonicalEvent`：事件指纹、事件类型、独立来源家族、证据列表、新颖度；
- `Claim`：主张、支持、反证、假设、失效条件、下一验证点；
- `OpportunitySnapshot`：六维分数、惩罚项、阶段、变更原因和版本。

**TDD步骤：**

1. 写序列化、枚举合法值、缺失必填字段失败测试；
2. 运行：`python -m pytest tests/test_opportunity_models.py -v`，预期FAIL；
3. 实现最小模型；
4. 重跑，预期PASS；
5. 提交：`feat: add opportunity domain models`。

**验收：** 每个Snapshot可JSON round-trip，并明确保存`evaluation_as_of/config_version/evidence_ids/counter_evidence_ids`。

### Task 5：定义IndustryPlaybook JSON Schema与加载器

**Objective:** 定义LLM生成结果必须满足的IndustryPlaybook结构；用户不手工填写这些字段。

**Files:**
- Create: `configs/industries/schema.json`
- Create: `tests/fixtures/opportunity/playbooks/innovation_drug.generated.json`
- Create: `tests/fixtures/opportunity/playbooks/pig_cycle.generated.json`
- Create: `themeflow/opportunity/playbook.py`
- Test: `tests/test_industry_playbook.py`

**配置结构：**

```json
{
  "industry_id": "innovation_drug",
  "name": "创新药",
  "aliases": [],
  "exclusions": [],
  "drivers": [],
  "indicators": [],
  "event_taxonomy": {},
  "transmission_graph": [],
  "companies": [],
  "claim_templates": [],
  "invalidators": [],
  "source_policy": {},
  "alert_policy": {}
}
```

**TDD步骤：**

1. 写合法配置通过、缺driver失败、公司缺暴露度失败、未知事件类型失败测试；
2. 运行目标测试，确认失败；
3. 实现`load_playbook()`、`validate_playbook()`和版本哈希；
4. 通过LLM生成器产出创新药与猪周期测试fixture，禁止把它们当作用户手工维护模板；
5. 重跑并提交：`feat: add configurable industry playbooks`。

**验收：** 用户只输入行业名，LLM生成的Draft可通过统一Schema校验；用户无需创建或编辑行业JSON。

### Task 6：增加Playbook深度健康检查

**Objective:** 提供可操作的配置校验、列表和诊断入口。

**Files:**
- Modify: `themeflow/cli.py`
- Modify: `themeflow/system/doctor.py`
- Test: `tests/test_industry_cli.py`

**命令：**

```text
industry-list
industry-validate --industry innovation_drug
industry-doctor --all
```

**验收：** 输出配置版本、指标数量、公司映射数量、缺失数据源和歧义关键词；错误配置返回非0退出码。

---

## Phase 2：持续跟踪基础设施与增量循环（P0）

### Task 7：实现WatchRegistry、调度策略和水位

**Objective:** 让已发布行业在系统重启后持续存在，并按行业策略增量跟踪。

**Files:**
- Modify: `themeflow/opportunity/watch_registry.py`
- Create: `themeflow/opportunity/watermarks.py`
- Modify: `configs/scheduler.json`
- Create: `tests/test_watch_scheduler.py`

**要求：**

- enabled/paused/archived状态；
- 每个行业独立source watermark；
- `last_success_at`、`next_run_at`、`last_error`、`partial/stale`；
- 实时/盘前/盘后/每周/月度任务频率；
- 某来源失败时不推进该来源watermark，也不阻断其他来源；
- 失败不清空上一份last-good状态。

**验收：** 模拟中断一个来源，其他来源仍更新；重启后继续从正确watermark消费。

### Task 8：实现PendingVerificationQueue

**Objective:** 把每个机会假设转化为可追踪的下一验证节点，而不是生成一次性报告后失联。

**Files:**
- Create: `themeflow/opportunity/verification_queue.py`
- Create: `tests/test_verification_queue.py`

**字段：** `verification_id`、industry、claim、expected_at、due_at、source_refs、pass_conditions、fail_conditions、status、last_checked_at、result_evidence_ids`。

**验收：** 到期验证项被自动标记due；成功、失败、逾期和数据缺失分别有不同状态；逾期不能默认通过。

### Task 9：实现OpportunityTracker增量循环

**Objective:** 每次只消费新增信息并维护行业基线、主张、机会快照和验证队列。

**Files:**
- Create: `themeflow/opportunity/tracker.py`
- Modify: `themeflow/opportunity/store.py`
- Create: `tests/test_opportunity_tracker.py`

**流程：**

```text
WatchRegistry
-> source watermarks
-> 新增消息/公告/指标
-> EvidenceExtractor
-> CanonicalEventResolver
-> 与上一快照做delta
-> 更新Claim、反证和PendingVerification
-> 重算OpportunityStage与六维评分
-> 写snapshot/transition
-> 只有实质变化才通知
```

**验收：** 同一批数据第二次运行不重复生成事件和通知；新增独立证据能推进状态；反证能降级状态。

### Task 10：持续跟踪报告与通知抑制

**Objective:** 生成“最近发生了什么变化”的行业卡片，而不是重复发送完整摘要。

**Files:**
- Create: `themeflow/opportunity/report.py`
- Modify: `themeflow/report/render.py`
- Modify: `themeflow/notify/telegram_bot.py`
- Create: `tests/test_opportunity_notifications.py`

**只推送：** 新增高质量证据、指标越阈值、Claim确认/反证、OpportunityStage/ThemeState变化、待验证项完成/失败/逾期、数据源断流。

**验收：** 转载和措辞变化只更新传播热度，不重复通知；每条通知包含why_now、delta、证据来源、下一验证点和失效条件。

### Task 11：接入盘前/盘中/盘后/周度运行

**Objective:** 将持续跟踪加入现有Windows任务，但不阻断现有ThemeFlow交易主链。

**Files:**
- Modify: `scripts/pre_market.ps1`
- Modify: `scripts/intraday.ps1`
- Modify: `scripts/post_market.ps1`
- Modify: `configs/scheduler.json`
- Create: `tests/test_opportunity_schedule.py`

**运行策略：**

- 盘前：隔夜事件、政策、海外映射和验证队列；
- 盘中：资金先行时补抓证据缺口；
- 盘后：行情、RS、breadth、公司和行业指标；
- 周度：基线重算、跨行业排序、Playbook补丁建议；
- 月度/财报期：利润、现金流、订单和暴露度兑现。

**验收：** 单行业失败隔离；全流程有last-good产物和健康状态；不改变现有BUY路径。

## Phase 3：原子证据与规范事件（P0）

### Task 12：实现EvidenceExtractor规则层

**Objective:** 将Message拆成一个或多个可核验EvidenceUnit，而不是一个粗粒度message_event。

**Files:**
- Create: `themeflow/opportunity/extractor.py`
- Create: `themeflow/opportunity/patterns.py`
- Modify: `themeflow/ingest/messages.py`
- Test: `tests/test_evidence_extractor.py`
- Fixtures: `tests/fixtures/opportunity/innovation_drug_messages.json`

**首版必须支持：**

- 百分比、金额、数量、价格、同比/环比；
- 上调/下调业绩指引；
- 订单和合同；
- 审批、初审、正式纳入的状态区分；
- 临床阶段和读出；
- BD总金额、首付款、里程碑分开；
- 产能、库存、价格、开工率；
- 事实、预测、传闻分类。

**硬规则：** 搜索摘要或媒体概括不能自动升级为S/A级事实；“初审”不得改写成“纳入”。

**验收：** 固定样本中，数字、单位、比较基准和政策状态字段准确；一篇文章可产出多条原子证据。

### Task 13：实现CanonicalEventResolver与来源家族去重

**Objective:** 将转载合并为同一事件，同时保留传播热度与独立确认数。

**Files:**
- Create: `themeflow/opportunity/event_resolver.py`
- Create: `themeflow/opportunity/source_family.py`
- Test: `tests/test_canonical_event_resolver.py`

**指纹：**

```text
normalized subject + action + object + event_date + material numeric terms
```

**输出：**

- `article_count`；
- `independent_source_family_count`；
- `primary_source`；
- `novelty_type`：new/update/confirmation/contradiction/repeat/stale；
- `supersedes_event_id`。

**验收：** 同一公告10篇转载只生成一个事件；官方公告+客户确认计为两个独立来源家族；新增首付款金额被识别为update。

### Task 14：持久化证据与事件账本

**Objective:** 建立append-only、point-in-time证据账本，并可生成当前物化视图。

**Files:**
- Create: `themeflow/opportunity/store.py`
- Modify: `themeflow/core/storage.py`
- Test: `tests/test_opportunity_store.py`

**持久化：**

```text
data/opportunity/evidence_units.jsonl
data/opportunity/canonical_events.jsonl
data/opportunity/current_events.json
data/opportunity/source_families.json
```

SQLite新增：`evidence_units/canonical_events/event_evidence_links`。

**验收：** 重跑同一批消息不会重复追加事实；事件update保留版本链；按as-of查询不会看到未来版本。

---

## Phase 4：行业基线、主张与因果链（P0/P1）

### Task 15：建立行业指标基线与异常检测

**Objective:** 判断新闻是否真正改变行业变量，而不是只看措辞强弱。

**Files:**
- Create: `themeflow/opportunity/baseline.py`
- Create: `themeflow/opportunity/indicator_store.py`
- Test: `tests/test_industry_baseline.py`

**首版算法：**

- 最近值、同比、环比；
- 滚动均值/分位数；
- 连续方向变化；
- 数据更新时间与stale；
- 与市场一致预期比较（若有）；
- 指标异常生成`anomaly`，但不直接形成投资主张。

**验收：** 能繁母猪下降、BD首付款上升、CXO订单提速分别映射到正确行业driver；缺数据时明确unknown，不能补0。

### Task 16：实现ClaimGraph和传导链校验

**Objective:** 把事件转成可证伪的投资主张，并检查从事件到利润是否缺环。

**Files:**
- Create: `themeflow/opportunity/claims.py`
- Create: `themeflow/opportunity/transmission.py`
- Modify: `themeflow/theme/thesis.py`
- Test: `tests/test_claim_graph.py`

**规则：**

- Claim必须引用EvidenceUnit；
- 至少有一个失效条件和下一验证节点；
- 受益链必须经过playbook中的transmission graph；
- 直接/间接/主题映射分开；
- `总交易金额`不能直接推导当期利润，必须经过首付款/确认收入节点；
- `能繁母猪下降`必须经过约10个月传导和生产效率节点。

**验收：** 创新药、猪周期和DeepSeek涨价三个固定案例均产生正确传导链；错误捷径被拒绝或降置信度。

### Task 17：公司暴露度与受益映射

**Objective:** 将行业变化映射到真实业务暴露和盈利弹性，过滤伪概念股。

**Files:**
- Create: `themeflow/opportunity/exposure.py`
- Test: `tests/test_company_exposure.py`

**输出：**

- `direct/indirect/thematic`；
- 相关业务占比；
- 收入/利润/价格弹性；
- 兑现时滞；
- 证据来源和更新时间；
- 资产负债表风险。

**验收：** 只有概念关键词但无业务证据的股票最多进入watch_pool，不得进入direct beneficiary。

---

## Phase 5：机会引擎与双状态机（P1）

### Task 18：实现六维OpportunityScorer

**Objective:** 对催化、产业验证、公司兑现、因果完整度、定价缺口和市场确认分别评分。

**Files:**
- Create: `themeflow/opportunity/scoring.py`
- Create: `configs/opportunity_scoring.json`
- Test: `tests/test_opportunity_scoring.py`

**要求：**

- 分数可解释，输出每个feature的原始值、归一化值和贡献；
- 反证、拥挤和证据质量独立扣分；
- 配置带版本，历史回放保存版本；
- 初版阈值是保守默认值，不按单一案例调优。

**验收：** 同一事件增加第二个独立确认后，industry validation上升；增加10篇转载不改变该分；前期涨幅过高时pricing gap下降。

### Task 19：实现OpportunityLifecycleEngine

**Objective:** 按证据成熟度推进OpportunityStage，与ThemeState并行。

**Files:**
- Create: `themeflow/opportunity/lifecycle.py`
- Test: `tests/test_opportunity_lifecycle.py`

**硬门槛：**

- L1/anomaly：高新颖度事件或指标异常；
- L2/thesis_candidate：完整ClaimGraph；
- accumulating：两个独立来源家族或两个证据维度；
- fundamentally_validated：产业或公司至少一项硬验证；
- market_confirmed：调用现有market evidence确认；
- 强反证进入invalidated；超时无验证进入expired。

**验收：** 只有新闻热度不能越级；基本面已验证而股价未动时保持L3；纯资金先行生成“证据缺口补抓”，不伪造基本面确认。

### Task 20：把机会引擎接入现有evaluate链路

**Objective:** 将L1-L3作为研究/观察层，将L4交给现有ThemeFlow信号层。

**Files:**
- Modify: `themeflow/evaluator/pipeline.py`
- Modify: `themeflow/discovery/engine.py`
- Modify: `themeflow/signals/emitter.py`
- Test: `tests/test_opportunity_pipeline.py`

**边界：**

- OpportunityStage不能绕过现有BUY资金条件；
- 现有`event_theme_*`仍只产生WATCH；
- L3可提高研究排序和主动补抓优先级；
- L4只提供额外基本面证据，由现有ranker统一裁决。

**验收：** benchmark invalid时，即使L3高分也无BUY；市场确认后OpportunityStage和ThemeState均可追溯。

---

## Phase 6：GUI与跨行业工作台（P1）

### Task 21：生成行业机会卡片与增量摘要

**Objective:** 每次只报告相对上次新增的支持、反证、阶段变化和下一验证点。

**Files:**
- Create: `themeflow/opportunity/report.py`
- Modify: `themeflow/report/render.py`
- Test: `tests/test_opportunity_report.py`

**输出：**

```text
reports/opportunity/YYYY-MM-DD/<industry_id>.json
reports/opportunity/YYYY-MM-DD/report.md
reports/opportunity/opportunity_transitions.jsonl
```

**卡片字段：** OpportunityStage、ThemeState、why_now、delta、支持/反证、三重周期、公司分层、定价缺口、下一验证、失效条件、数据缺口。

**验收：** 没有新增信息时不重复报警；反证出现时明确标红并说明阶段降级原因。

### Task 22：增加GUI“行业机会雷达”

**Objective:** 展示关注行业的基本面成熟度与市场生命周期双视图。

**Files:**
- Modify: `themeflow/gui/service.py`
- Modify: `themeflow/gui/server.py`及对应前端资源
- Test: `tests/test_gui_opportunity_radar.py`

**页面：**

- 行业总览：L1-L4、分数、最近变化、下一验证日期；
- 证据链：原文、来源家族、冲突和版本；
- 因果链：行业变量→利润→公司；
- 双状态矩阵：基本面确认/市场确认；
- 配置健康：指标断流、公司暴露过期、歧义关键词。

**验收：** 任何高等级判断均可点击回溯到原始Message和EvidenceUnit。

### Task 23：接入GUI运行中心与调度状态展示

**Objective:** 将机会系统纳入现有Windows计划任务，但按不同频率处理不同证据。

**Files:**
- Modify: `scripts/pre_market.ps1`
- Modify: `scripts/intraday.ps1`
- Modify: `scripts/post_market.ps1`
- Modify: `configs/scheduler.json`
- Test: `tests/test_scheduler.py`

**节奏：**

- 盘前：同步公告、政策、海外事件，更新L1-L3；
- 盘中：仅增量事件+市场确认，不重建全部行业基线；
- 盘后：更新行情、公司/行业指标、阶段和机会卡片；
- 周末：全量基线、配置健康、跨行业排序和过期清理。

**验收：** 单个行业数据源失败不阻断其他行业；状态明确标记partial/stale。

---

## Phase 7：回放、回测与校准（P0，生产前必须）

### Task 24：实现严格point-in-time机会回放

**Objective:** 重建历史某日系统当时可见的事件、配置、公司映射和机会阶段。

**Files:**
- Create: `themeflow/opportunity/replay.py`
- Test: `tests/test_opportunity_replay.py`

**硬断言：**

- `available_at <= evaluation_as_of`；
- 配置使用当时版本；
- 后续修订数据不能覆盖历史快照；
- 当日收盘后数据不能用于盘中判断。

**验收：** 人为植入未来消息，测试必须失败；同一as-of重复回放结果一致。

### Task 25：实现机会发现指标

**Objective:** 不只看收益，还衡量提前量、召回、重复告警和反证响应。

**Files:**
- Create: `themeflow/opportunity/metrics.py`
- Create: `themeflow/opportunity/backtest.py`
- Test: `tests/test_opportunity_metrics.py`

**指标：**

- lead_time；
- precision@L2/L3/L4；
- capture_rate；
- false_positive_rate；
- duplicate_alert_rate；
- contradiction_latency；
- source_independence；
- T+5/T+10行业和龙头超额；
- 最大回撤和信号拥挤度。

### Task 26：建立固定跨行业案例集

**Objective:** 防止按创新药单一案例过拟合。

**Files:**
- Create: `tests/fixtures/opportunity/casebook.json`
- Create: `docs/opportunity_casebook.md`
- Test: `tests/test_opportunity_casebook.py`

**至少包含：**

1. 创新药：BD→政策→药明/百济业绩→市场扩散；
2. 生猪：能繁母猪去化但现货/期货未确认；
3. AI大模型涨价：厂商单位经济改善与算力链间接映射；
4. 铜/有色：价格、库存、供给扰动和盈利弹性；
5. 机器人：技术叙事与真实订单的区别；
6. 两个负样本：旧闻重炒、政策初审被误读为落地。

**验收：** 每次规则或阈值变更跑完整casebook，输出各案例阶段路径和误差原因。

### Task 27：影子运行与阈值校准

**Objective:** 在不影响正式信号的情况下运行至少20个交易日。

**Files:**
- Create: `configs/opportunity_mode.json`
- Create: `docs/opportunity_shadow_runbook.md`

**模式：**

```json
{
  "enabled": true,
  "mode": "shadow",
  "can_modify_theme_state": false,
  "can_emit_buy": false
}
```

**验收门槛建议：**

- 高等级机会100%有原文和因果链；
- 重复告警率低于10%；
- 强反证24小时内降级；
- L3至少有两个独立来源家族或两种证据维度；
- 无look-ahead；
- 五类行业均有可解释输出；
- 人工抽查通过后，才允许把L4作为现有ranker特征，不直接改变BUY规则。

---

## 8. 推荐实施顺序

```text
Opportunity领域模型与Playbook Schema
-> 用户输入行业名
-> LLM生成PlaybookDraft
-> Gate校验、人工确认并发布版本
-> WatchRegistry持久化关注项
-> 增量watermark + PendingVerificationQueue
-> OpportunityTracker持续运行与delta通知
-> 原子证据与CanonicalEvent
-> 基线、ClaimGraph和公司暴露
-> OpportunityScorer与双Lifecycle
-> 接入现有evaluate，但只影子输出
-> GUI、PIT回放、跨行业casebook和指标
-> 20交易日影子运行
-> 评审后仅把L4作为现有ranker特征
```

不要先做：embedding、大模型自动荐股、复杂知识图谱数据库、自动调参、更多新闻源。当前最大价值缺口是**事件原子化、独立证据、行业基线、因果链和双状态机**。

## 9. 首批行业配置建议

第一批只配置5个行业，确保数据链和方法能跨类型工作：

1. 创新药：技术/政策/BD/商业化型；
2. 生猪：供给主导周期型；
3. AI算力与大模型：技术+资本开支+价格型；
4. 铜/有色：全球商品周期型；
5. 机器人：主题向订单兑现型。

每个行业先配置10—20个核心指标、10—30家公司，不追求全市场穷尽。验证准确后再扩展。

## 10. 最终验收

系统完成后，针对任意配置行业，必须能回答：

1. 最近新增了什么，而不是重复了什么？
2. 它改变了哪个行业关键变量？
3. 变化如何传导到收入、利润和现金流？
4. 哪些公司是真受益，哪些只是概念映射？
5. 当前是异常线索、假设形成、基本面确认还是市场确认？
6. 市场已经交易了多少，是否拥挤？
7. 下一条需要等待的验证证据是什么、何时出现？
8. 什么事实出现后必须承认判断错误？
9. 该判断在当时是否真的可得、可回放、可审计？
10. 历史上同类机会提前了多久，最终是否取得超额？

只有十个问题都能给出结构化答案，这套系统才从“新闻分析”升级成“行业机会持续发现系统”。
