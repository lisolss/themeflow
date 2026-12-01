# 行业机会持续跟踪 Phase 1 + Telegram Implementation Plan

> **For agentic workers:** 按任务执行；每个任务先写失败测试，再实现最小代码，再运行目标测试和相关回归。

**Goal:** 完成行业名输入、LLM PlaybookDraft、Gate、不可变发布、WatchRegistry，并以独立每30分钟 Telegram 增量链路沉淀行业观察和验证引用。

**Architecture:** 新增 `themeflow/opportunity` 领域包和项目隔离的 `tools/telegram` 采集脚本。现有 ThemeFlow 交易链保持旁路；Telegram 只进入机会账本，不能改变现有 BUY、ThemeState 或二波 profile。

**Tech Stack:** Python 3.11、标准库 dataclasses/json/jsonl/argparse、现有 unittest、Windows Task Scheduler/PowerShell、可选 Telethon、现有 LLMRouter。

---

### Task 0.5：独立 Telegram 采集与每30分钟调度

**Files:**
- Create: `tools/telegram/fetch_tg.py`
- Create: `configs/telegram_fetch.ini.example`
- Create: `configs/telegram_fetch.local.ini`（本地私密，不提交）
- Create: `scripts/telegram_fetch.ps1`
- Modify: `configs/scheduler.json`
- Modify: `.gitignore`
- Test: `tests/test_telegram_fetch_isolation.py`

- [ ] 测试独立配置、独立 session/output/last-run 路径和项目目录不写入外部工具目录。
- [ ] 测试每频道 watermark、失败不推进、任务锁防重入。
- [ ] 实现复制版脚本的显式 `--config/--output-dir/--session/--state` 参数。
- [ ] 增加 `telegram_fetch` scheduler 任务，每30分钟运行 `scripts/telegram_fetch.ps1`。
- [ ] 使用 `.venv-telegram` 优先，缺少 Telethon 时返回明确不可用状态，不影响主链。

### Task 0：WatchRegistry

**Files:**
- Create: `themeflow/opportunity/watch_registry.py`
- Test: `tests/test_watch_registry.py`

- [ ] 测试只输入行业名即可创建 pending 记录并重启恢复。
- [ ] 测试 stable industry_id、pause/resume/archive。
- [ ] 测试 `playbook_version/source_watermarks/next_run_at/pending_verification_ids/evaluation_as_of` round-trip。
- [ ] 实现 JSON 原子物化注册表和状态操作。

### Task 1/2/5：Playbook Draft、Schema、Gate、不可变版本

**Files:**
- Create: `themeflow/opportunity/models.py`
- Create: `themeflow/opportunity/playbook_prompt.py`
- Create: `themeflow/opportunity/playbook_generator.py`
- Create: `themeflow/opportunity/playbook_gate.py`
- Create: `themeflow/opportunity/playbook.py`
- Create: `themeflow/opportunity/playbook_versions.py`
- Create: `configs/industries/schema.json`
- Modify: `configs/llm_routes.json`
- Test: `tests/test_opportunity_models.py`
- Test: `tests/test_playbook_generator.py`
- Test: `tests/test_playbook_gate.py`
- Test: `tests/test_industry_playbook.py`

- [ ] 测试模型 JSON round-trip、枚举、PIT 字段、缺字段失败。
- [ ] 测试真实 response、FakeRouter response、dry-run、非法 JSON、缺字段。
- [ ] 测试关键词歧义、来源、公司代码、指标频率、支持/反证路径和禁止控制字段。
- [ ] 实现 LLM task `playbook_generation`，只产生 Draft envelope。
- [ ] 实现标准库 Schema loader 和深度 Gate。
- [ ] 实现不可变版本哈希、发布账本和旧版本不可覆盖。

### Task 3/6：CLI 与 Doctor

**Files:**
- Modify: `themeflow/cli.py`
- Modify: `themeflow/system/doctor.py`
- Test: `tests/test_industry_cli.py`

- [ ] 测试 `industry-watch add` 只需要行业名。
- [ ] 测试 generate/show/validate/publish/list/pause/resume/remove。
- [ ] 测试 Gate 失败和 LLM dry-run 返回非零且不发布。
- [ ] 实现一次确认发布闭环和 `industry-doctor --all`。

### Task 7A/8A/9A/10A：Telegram 增量分析、沉淀和通知抑制

**Files:**
- Create: `themeflow/opportunity/telegram_tracker.py`
- Create: `themeflow/opportunity/notification.py`
- Test: `tests/test_telegram_tracker.py`
- Test: `tests/test_opportunity_notifications.py`

- [ ] 测试相同消息第二次运行不重复观察、不重复通知。
- [ ] 测试 active Playbook 匹配关键词/同义词并排除误匹配。
- [ ] 测试新增消息保存 `playbook_version/source_id/available_at/evaluation_as_of`。
- [ ] 测试每条观察可以关联 `pending_verification_ids`，但 LLM 不得直接改阶段。
- [ ] 实现 append-only 消息、观察、证据、PendingVerification 引用、快照和 material-change 通知账本。
- [ ] LLM 只对命中消息生成结构化分析；失败则保留 observation，标记 analysis unavailable。

### 最终验证

- [ ] 运行所有目标测试。
- [ ] 运行 53 个已知可完成的既有测试模块；记录两个重型回测超时。
- [ ] 实测：行业名 -> Draft -> Gate -> publish -> WatchRegistry。
- [ ] 实测 Telegram dry-run/fixture 增量：同一消息第二次运行不重复通知。
- [ ] 检查现有 BUY、ThemeState、二波 active profile 文件无改动。
- [ ] 不推送远程仓库。
