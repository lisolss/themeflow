# 行业机会持续跟踪与独立 Telegram 采集设计

**日期：** 2026-08-08

## 目标

用户只输入行业名称，系统由 LLM 生成可审计的 IndustryPlaybookDraft，经确定性 Gate 校验和一次性确认后发布不可变 Playbook 版本；已发布行业进入持久化 WatchRegistry，并由独立 Telegram 采集任务每 30 分钟增量抓取、匹配 active Playbook、沉淀行业观察和待验证引用。

## 边界

- Telegram 采集使用项目自己的 `tools/telegram/fetch_tg.py`、配置、session、输出目录和 watermark，不修改 `C:/share/tools` 或 `F:/share/trade_data/info`。
- LLM 只生成 Draft、证据解释和验证候选，不直接改变 OpportunityStage、ThemeState、BUY 或正式交易信号。
- 本轮只实现最小增量观察闭环：采集、去重、行业匹配、观察持久化、PendingVerification 引用和通知指纹；不实现正式 BUY、二波 profile、完整市场确认和复杂 CanonicalEvent 引擎。
- 失败按频道和行业隔离，保留 last-good 数据；任务重入时跳过本轮。

## 数据流

```text
Telegram 每30分钟增量抓取
-> 项目独立消息落盘
-> 每频道 watermark
-> 去重与 available_at
-> active Playbook 关键词/同义词/排除词匹配
-> LLM 生成证据/验证候选（可 dry-run，明确标记）
-> append-only observations/evidence/pending refs
-> 物化 IndustrySnapshot
-> material_change_hash 去重通知
```

## 持久化

- `data/telegram/messages.jsonl`
- `data/telegram/fetch_status.json`
- `data/telegram/last_run_info.json`
- `data/opportunity/watch_registry.json`
- `data/opportunity/drafts/`
- `data/opportunity/playbooks/<industry_id>/versions/`
- `data/opportunity/evidence_units.jsonl`
- `data/opportunity/industry_observations.jsonl`
- `data/opportunity/pending_verifications.jsonl`
- `data/opportunity/industry_snapshots.jsonl`
- `data/opportunity/notifications.jsonl`

## 保护规则

- 失败来源不推进 watermark；其他来源继续处理。
- 转载/相同 Telegram message 不重复写观察或通知。
- Draft 中出现 `OpportunityStage`、`ThemeState`、`BUY` 等控制字段时 Gate 拒绝。
- WatchRegistry 预留 `source_watermarks`、`next_run_at`、`pending_verification_ids`、`playbook_version`、`evaluation_as_of`。
- Published Playbook 版本文件只追加不覆盖，历史内容不可变。
