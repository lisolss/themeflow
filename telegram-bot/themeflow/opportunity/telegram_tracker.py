from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.opportunity.models import EvidenceClass, EvidenceUnit, OpportunitySnapshot, OpportunityStage, SourceTier, SourceWatermark
from themeflow.opportunity.notification import NotificationLedger
from themeflow.opportunity.stage_shadow import EvidenceIndex, StageShadowLedger
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.watermarks import SourceWatermarkStore
from themeflow.opportunity.verification_queue import PendingVerification, PendingVerificationQueue


# 旧版 _build_records 在 LLM 与 playbook 都给不出 next_verification 时塞入的占位文案。
# 现在不再用它兜底入队（那是队列只进不出的主因）；保留常量是为了让
# telegram_backfill 仍能按 verification_id 的哈希口径认出并归档历史脏数据。
DEFAULT_NEXT_VERIFICATION_TEXT = "需要官方来源、公司公告或下一期指标确认该行业机会假设"

# LLM 约定的「不确定」哨兵值：这些值等价于「没有可用内容」，不应据此入队。
_PLACEHOLDER_LLM_VALUES = frozenset({"unknown", "未知"})

# 纯 ASCII 字母/数字组成的短词条（如 AI / GPU / AIGC）需要词边界匹配，
# 否则 AI 会命中 Renaissance / said / daily 等英文单词内部的 "ai"。
_SHORT_ASCII_TERM_MAX_LEN = 4
_ASCII_ALNUM_TERM_RE = re.compile(r"[A-Za-z0-9]+")


def _meaningful_text(value: Any) -> str:
    """把 LLM 输出规整成「可用内容」：空白与 unknown 类哨兵一律视为空串。"""
    text = str(value if value is not None else "").strip()
    if not text or text.casefold() in _PLACEHOLDER_LLM_VALUES:
        return ""
    return text


def _short_ascii_term_pattern(term: str) -> re.Pattern[str] | None:
    """短 ASCII 词条返回大小写不敏感的词边界正则；其余词条返回 None（沿用裸子串匹配）。"""
    if len(term) > _SHORT_ASCII_TERM_MAX_LEN or not _ASCII_ALNUM_TERM_RE.fullmatch(term):
        return None
    return re.compile(rf"(?<![a-z0-9]){re.escape(term.casefold())}(?![a-z0-9])")


def _term_matches(term: str, text: str) -> bool:
    """在已 casefold 的 ``text`` 中判断词条是否命中。

    前后紧邻中文字符/标点/空白允许命中（"【AI】龙头"、"AI算力"），
    紧邻 ASCII 字母数字则不允许（"AIDC"/"AIGC" 由各自独立词条负责）。
    """
    pattern = _short_ascii_term_pattern(term)
    if pattern is None:
        return term.casefold() in text
    return pattern.search(text) is not None


class LLMObservationAnalyzer:
    def __init__(self, router: Any | None = None):
        self.router = router

    def analyze(self, industry_name: str, message: dict[str, Any], playbook: dict[str, Any]) -> dict[str, Any]:
        if self.router is None:
            return {"analysis_status": "dry_run", "research_gap": "opportunity_evidence_extract router not configured"}
        prompt = json.dumps(
            {
                "instruction": (
                    "只输出一个JSON对象，不得输出Markdown、标题、解释或代码块。"
                    "只能提取消息中可核验的事实、预测或传闻；不确定时填unknown。"
                    "不得修改OpportunityStage、ThemeState，不得触发BUY。"
                ),
                "expected_output": {
                    "subject": "string",
                    "action": "string",
                    "object": "string",
                    "value": "string",
                    "unit": "string",
                    "evidence_class": "confirmed_fact|sample_signal|inference|forecast|rumor",
                    "source_tier": "S|A|B|C|D",
                    "direction": "positive|negative|neutral|unknown",
                    "claim": "string",
                    "next_verification": "string",
                    "invalidator": "string",
                },
                "industry_name": industry_name,
                "message": message,
                "playbook": playbook,
            },
            ensure_ascii=False,
        )
        response = self.router.call("opportunity_evidence_extract", prompt)
        if isinstance(response, dict) and response.get("dry_run"):
            return {"analysis_status": "dry_run", "research_gap": "LLM provider is dry-run"}
        content = response.get("choices", [{}])[0].get("message", {}).get("content") if isinstance(response, dict) else None
        if not isinstance(content, str):
            return {"analysis_status": "unavailable", "research_gap": "LLM response has no content"}
        payload = _json_object_from_content(content)
        if payload is None:
            return {"analysis_status": "unavailable", "research_gap": "LLM response is not valid JSON"}
        return payload


class TelegramIndustryTracker:
    def __init__(
        self,
        project_root: Path | str,
        *,
        analyzer: Any | None = None,
        max_messages_per_run: int = 3,
    ):
        self.project_root = Path(project_root)
        self.messages_root = self.project_root / "data" / "telegram" / "messages"
        self.opportunity_root = self.project_root / "data" / "opportunity"
        self.registry = WatchRegistry(self.opportunity_root / "watch_registry.json")
        self.watermark_store = SourceWatermarkStore(self.opportunity_root / "source_watermarks.json")
        self.analyzer = analyzer or LLMObservationAnalyzer()
        self.max_messages_per_run = max(1, int(max_messages_per_run))
        self.notification_ledger = NotificationLedger(self.opportunity_root / "notifications.jsonl")
        self.verification_queue = PendingVerificationQueue(
            self.opportunity_root / "pending_verifications.json",
            history_path=self.opportunity_root / "pending_verifications.jsonl",
        )
        self._processed = {
            (str(row.get("industry_id")), str(row.get("source_id")), str(row.get("message_id")))
            for row in read_jsonl(self.opportunity_root / "industry_observations.jsonl")
            if isinstance(row, dict)
        }
        # 阶段二：OpportunityStage 影子推导。
        # 生产路径此前把 opportunity_stage 硬编码为 baseline，导致 7,697 条快照
        # 100% 停留在 baseline。这里按 sentiment_shadow 的范式先"只算不写状态"：
        # 快照中的 opportunity_stage 保持原值（下游通知/信号行为不变），
        # 影子结论写入 stage_shadow.jsonl 并附在快照上供 GUI 与人工核对。
        self.shadow_ledger = StageShadowLedger(self.opportunity_root)
        self.evidence_index = EvidenceIndex.from_path(self.opportunity_root / "evidence_units.jsonl")

    def run_once(self, *, as_of: str | None = None) -> dict[str, Any]:
        evaluation_as_of = as_of or datetime.now(timezone.utc).astimezone().isoformat()
        processed = 0
        matched = 0
        deferred = 0
        notified = 0
        errors: list[dict[str, str]] = []
        active_records = [record for record in self.registry.list() if record.status.value == "active" and record.playbook_version]
        for path in sorted(self.messages_root.glob("*.json")):
            source_id = f"telegram:{path.stem.casefold()}"
            try:
                rows = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append({"source_id": source_id, "error": str(exc)})
                continue
            if not isinstance(rows, list):
                continue
            valid_rows = [row for row in rows if isinstance(row, dict) and str(row.get("id") or "").strip()]
            ordered_rows = sorted(valid_rows, key=_row_sort_key)
            source_failures: set[str] = set()
            source_deferred: set[str] = set()
            consumed_rows: dict[str, dict[str, Any]] = {}
            budgets = {record.industry_id: self.max_messages_per_run for record in active_records}
            for message in ordered_rows:
                for record in active_records:
                    industry_id = record.industry_id
                    if industry_id in source_failures:
                        continue
                    key = (industry_id, source_id, str(message["id"]))
                    if key in self._processed:
                        consumed_rows[industry_id] = message
                        continue
                    watermark = self.watermark_store.get(industry_id, source_id).to_dict()
                    if not watermark.get("last_item_id"):
                        watermark = record.source_watermarks.get(source_id) or watermark
                    if _is_at_or_before_watermark(message, watermark):
                        self._processed.add(key)
                        consumed_rows[industry_id] = message
                        continue
                    try:
                        playbook = self._load_published_playbook(record)
                        terms = _matched_terms(message, playbook)
                        if not terms:
                            if industry_id not in source_deferred:
                                consumed_rows[industry_id] = message
                            continue
                        matched += 1
                        if budgets[industry_id] <= 0:
                            deferred += 1
                            source_deferred.add(industry_id)
                            continue
                        observation, snapshot, pending = self._build_records(
                            record, source_id, message, terms, evaluation_as_of, playbook
                        )
                        append_jsonl(self.opportunity_root / "industry_observations.jsonl", observation)
                        if snapshot["evidence_ids"]:
                            append_jsonl(self.opportunity_root / "evidence_units.jsonl", snapshot["evidence_payload"])
                        # 阶段二：把本条证据并入索引后做影子推导（不改变真实 stage）
                        shadow = self._record_stage_shadow(record, evaluation_as_of, snapshot.get("evidence_payload"))
                        if shadow:
                            snapshot["shadow_stage"] = shadow["shadow_stage"]
                            snapshot["shadow_stage_reason"] = shadow["shadow_reason"]
                            snapshot["shadow_scores"] = shadow["shadow_scores"]
                            snapshot["shadow_would_change_stage"] = shadow["would_change_stage"]
                        if pending:
                            queued = self.verification_queue.enqueue(
                                PendingVerification.from_dict(pending),
                                dedup_similar=True,
                            )
                            pending = queued.to_dict()
                            snapshot["pending_verification_ids"] = [pending["verification_id"]]
                            if pending["verification_id"] not in record.pending_verification_ids:
                                record.pending_verification_ids.append(pending["verification_id"])
                        append_jsonl(
                            self.opportunity_root / "industry_snapshots.jsonl",
                            {key: value for key, value in snapshot.items() if key != "evidence_payload"},
                        )
                        record.evaluation_as_of = evaluation_as_of
                        record.last_success_at = evaluation_as_of
                        record.health_status = "ready"
                        self.registry.save_record(record)
                        self._processed.add(key)
                        consumed_rows[industry_id] = message
                        budgets[industry_id] -= 1
                        processed += 1
                        if self.notification_ledger.record_if_new({
                            "industry_id": industry_id,
                            "playbook_version": record.playbook_version,
                            "message_id": str(message["id"]),
                            "source_id": source_id,
                            "evidence_ids": snapshot["evidence_ids"],
                            "pending_verification_ids": [pending["verification_id"]] if pending else [],
                            "delta": ["new Telegram industry observation"],
                            "material_change_payload": {
                                "industry_id": industry_id,
                                "playbook_version": record.playbook_version,
                                "matched_terms": terms,
                                "analysis": observation["analysis"],
                                "excerpt": str(message.get("text") or "").strip(),
                            },
                        }):
                            notified += 1
                    except Exception as exc:
                        source_failures.add(industry_id)
                        errors.append({
                            "industry_id": industry_id,
                            "source_id": source_id,
                            "message_id": str(message["id"]),
                            "error": str(exc),
                        })
            if ordered_rows:
                for record in active_records:
                    industry_id = record.industry_id
                    watermark = self.watermark_store.get(industry_id, source_id)
                    if watermark.status == "pending" and source_id in record.source_watermarks:
                        watermark = SourceWatermark.from_dict({"source_id": source_id, **record.source_watermarks[source_id]})
                    watermark.last_attempt_at = evaluation_as_of
                    if industry_id in source_failures:
                        watermark.last_error = "source processing failed; watermark not advanced"
                        watermark.status = "stale"
                        record.source_watermarks[source_id] = watermark.to_dict()
                        self.watermark_store.put(industry_id, watermark)
                        record.last_error = watermark.last_error
                        record.health_status = "degraded"
                    else:
                        cursor_row = ordered_rows[-1] if industry_id not in source_deferred else consumed_rows.get(industry_id)
                        if cursor_row is None:
                            continue
                        watermark.cursor = str(cursor_row.get("date") or evaluation_as_of)
                        watermark.last_item_id = str(cursor_row.get("id"))
                        watermark.last_seen_at = str(cursor_row.get("date") or evaluation_as_of)
                        watermark.last_success_at = evaluation_as_of
                        watermark.last_error = None
                        watermark.status = "ready"
                        watermark.item_count = len(valid_rows)
                        record.source_watermarks[source_id] = watermark.to_dict()
                        self.watermark_store.put(industry_id, watermark)
                        record.last_success_at = evaluation_as_of
                        record.last_error = None
                        record.health_status = "ready"
                    self.registry.save_record(record)
        for record in active_records:
            record.last_run_at = evaluation_as_of
            record.next_run_at = (datetime.fromisoformat(evaluation_as_of) + timedelta(minutes=30)).isoformat()
            self.registry.save_record(record)
        return {
            "processed_count": processed,
            "matched_count": matched,
            "deferred_count": deferred,
            "notified_count": notified,
            "errors": errors,
            "evaluation_as_of": evaluation_as_of,
            "max_messages_per_run": self.max_messages_per_run,
        }

    def _record_stage_shadow(self, record, evaluation_as_of: str, evidence_row: dict[str, Any] | None) -> dict[str, Any] | None:
        """把刚写入的证据并入索引，做一次影子推导并落账本。

        任何异常都不应影响主采集链路 —— 影子只是旁路观察，失败时返回 None。
        """
        try:
            if evidence_row:
                self.evidence_index.add_row(evidence_row)
            decision = self.evidence_index.decision_for(
                industry_id=record.industry_id,
                current_stage=record.opportunity_stage,
            )
            payload = self.shadow_ledger.record(
                industry_id=record.industry_id,
                industry_name=record.industry_name,
                evaluation_as_of=evaluation_as_of,
                observed_stage=record.opportunity_stage,
                decision=decision,
                playbook_version=record.playbook_version,
            )
            if (
                decision.stage is OpportunityStage.ACCUMULATING_EVIDENCE
                and record.opportunity_stage in {OpportunityStage.BASELINE, OpportunityStage.ANOMALY}
            ) or decision.stage is OpportunityStage.INVALIDATED:
                record.opportunity_stage = decision.stage
                self.registry.save_record(record)
            return payload
        except Exception:
            return None

    def _load_published_playbook(self, record) -> dict[str, Any]:
        path = self.opportunity_root / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        playbook = payload.get("playbook") if isinstance(payload, dict) else None
        if not isinstance(playbook, dict):
            raise ValueError(f"published playbook missing payload: {path}")
        return playbook

    def _build_records(self, record, source_id: str, message: dict[str, Any], terms: list[str], evaluation_as_of: str, playbook: dict[str, Any]):
        analysis = self.analyzer.analyze(record.industry_name, message, playbook)
        if str(analysis.get("analysis_status") or "").casefold() in {"unavailable", "dry_run"}:
            raise ValueError(str(analysis.get("research_gap") or "LLM analysis unavailable"))
        evidence_id = "ev_" + hashlib.sha1(f"{record.industry_id}|{source_id}|{message['id']}|{record.playbook_version}".encode("utf-8")).hexdigest()[:16]
        published_at = str(message.get("date") or evaluation_as_of)
        evidence = EvidenceUnit(
            evidence_id=evidence_id,
            industry_id=record.industry_id,
            subject=str(analysis.get("subject") or message.get("text") or ""),
            action=str(analysis.get("action") or "telegram_observation"),
            object=str(analysis.get("object") or "industry information"),
            value=str(analysis.get("value") or "unknown"),
            unit=str(analysis.get("unit") or "unknown"),
            evidence_class=_enum_or_default(EvidenceClass, analysis.get("evidence_class"), EvidenceClass.SAMPLE_SIGNAL),
            source_tier=_enum_or_default(SourceTier, analysis.get("source_tier"), SourceTier.B),
            source_id=source_id,
            source_family=source_id,
            published_at=published_at,
            first_seen_at=evaluation_as_of,
            available_at=evaluation_as_of,
            excerpt=str(message.get("text") or "")[:1000],
            playbook_version=str(record.playbook_version),
            direction=str(analysis.get("direction") or "unknown"),
        )
        # 入队门槛：claim 与 next_verification 都必须是真的内容。
        # 旧版在两者缺失时回退塞固定占位文案，而 verification_id 的哈希里含
        # evidence_id（即含 message id），于是每条命中消息都会生成一条永不收敛的
        # PendingVerification。现在缺失就 pending=None：Observation / EvidenceUnit
        # 照常记录，只是不再往待核验队列灌无效条目。
        claim = _meaningful_text(analysis.get("claim"))
        next_verification = _meaningful_text(analysis.get("next_verification"))
        if not next_verification:
            claim_templates = playbook.get("claim_templates") or []
            claim_template = (
                claim_templates[0]
                if claim_templates and isinstance(claim_templates[0], dict)
                else {}
            )
            next_verification = _meaningful_text(claim_template.get("next_verification"))
        verification_id = ""
        pending = None
        if claim and next_verification:
            verification_id = "verify_" + hashlib.sha1(f"{record.industry_id}|{evidence_id}|{next_verification}".encode("utf-8")).hexdigest()[:16]
            # due_at 原本恒为 None，导致 mark_due 永远跳过这些条目（队列只进不出）。
            # 入队即给出默认核验窗口：evaluation_as_of + 14 天。
            due_at = (datetime.fromisoformat(evaluation_as_of) + timedelta(days=14)).isoformat()
            pending = {
                "verification_id": verification_id,
                "industry_id": record.industry_id,
                "claim_id": "claim_" + hashlib.sha1(f"{record.industry_id}|{claim}".encode("utf-8")).hexdigest()[:16],
                "claim": claim,
                "expected_at": None,
                "due_at": due_at,
                "source_refs": [source_id],
                "pass_conditions": [next_verification],
                "fail_conditions": [str(analysis.get("invalidator") or "")] if str(analysis.get("invalidator") or "").strip() else [],
                "playbook_version": str(record.playbook_version),
                "created_at": evaluation_as_of,
                "available_at": evaluation_as_of,
                "status": "pending",
                "last_checked_at": None,
                "result_evidence_ids": [],
                "note": "",
                "revision": 1,
                "updated_at": evaluation_as_of,
            }
        observation = {
            "observation_id": "obs_" + evidence_id,
            "industry_id": record.industry_id,
            "message_id": str(message["id"]),
            "source_id": source_id,
            "playbook_version": record.playbook_version,
            "matched_terms": terms,
            "evidence_id": evidence_id,
            "analysis_status": str(analysis.get("analysis_status") or "analyzed"),
            "analysis": {key: analysis[key] for key in ("claim", "next_verification", "invalidator", "direction") if key in analysis},
            "published_at": published_at,
            "first_seen_at": evaluation_as_of,
            "available_at": evaluation_as_of,
            "evaluation_as_of": evaluation_as_of,
        }
        snapshot = {
            "snapshot_id": "snap_" + evidence_id,
            "industry_id": record.industry_id,
            "evaluation_as_of": evaluation_as_of,
            "config_version": record.playbook_version,
            "opportunity_stage": OpportunityStage.BASELINE.value,
            "theme_state": "unknown",
            "evidence_ids": [evidence_id],
            "counter_evidence_ids": [],
            "pending_verification_ids": [verification_id] if verification_id else [],
            "scores": {},
            "change_reason": "new Telegram observation; stage remains baseline",
            "evidence_payload": evidence.to_dict(),
        }
        return observation, snapshot, pending


def _matched_terms(message: dict[str, Any], playbook: dict[str, Any]) -> list[str]:
    text = f"{message.get('title') or ''}\n{message.get('text') or ''}".casefold()
    exclusions = [str(item.get("term") if isinstance(item, dict) else item).strip().casefold() for item in playbook.get("exclusions") or []]
    if any(term and term in text for term in exclusions):
        return []
    terms: list[str] = []
    for key in ("keywords", "synonyms"):
        for item in playbook.get(key) or []:
            term = str(item.get("term") if isinstance(item, dict) else item).strip()
            if term and term not in terms and _term_matches(term, text):
                terms.append(term)
    return terms


def _enum_or_default(enum_type, value: Any, default):
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return default


def _json_object_from_content(content: str) -> dict[str, Any] | None:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines:
            cleaned = "\n".join(lines[1:])
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3].rstrip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        payload = None
        for index, char in enumerate(cleaned):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                payload = candidate
                break
    return payload if isinstance(payload, dict) else None



def _row_sort_key(row: dict[str, Any]) -> tuple[str, int, str]:
    message_id = str(row.get("id") or "")
    try:
        numeric_id = int(message_id)
    except ValueError:
        numeric_id = -1
    return (str(row.get("date") or ""), numeric_id, message_id)


def _is_at_or_before_watermark(message: dict[str, Any], watermark: dict[str, Any]) -> bool:
    last_item_id = str(watermark.get("last_item_id") or "").strip()
    current_item_id = str(message.get("id") or "").strip()
    if last_item_id and current_item_id:
        try:
            # Telegram message IDs are the primary per-channel cursor. Do not
            # fall back to timestamp when IDs are comparable: multiple messages
            # may share the same second.
            return int(current_item_id) <= int(last_item_id)
        except ValueError:
            if current_item_id != last_item_id:
                return current_item_id <= last_item_id
            return True
    last_seen_at = str(watermark.get("last_seen_at") or "").strip()
    current_seen_at = str(message.get("date") or "").strip()
    return bool(last_seen_at and current_seen_at and current_seen_at <= last_seen_at)
