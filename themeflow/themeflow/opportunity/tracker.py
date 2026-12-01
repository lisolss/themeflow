from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from themeflow.core.archive import append_jsonl
from themeflow.opportunity.models import (
    EvidenceClass,
    EvidenceUnit,
    MAX_SNAPSHOT_COUNTER_IDS,
    MAX_SNAPSHOT_EVIDENCE_IDS,
    MAX_SNAPSHOT_PENDING_IDS,
    OpportunityStage,
    OpportunitySnapshot,
    SourceTier,
    SourceWatermark,
    WatchStatus,
)
from themeflow.opportunity.notification import NotificationLedger
from themeflow.opportunity.report import build_opportunity_report, write_opportunity_report
from themeflow.opportunity.store import OpportunityStore
from themeflow.opportunity.verification_queue import PendingVerification, PendingVerificationQueue
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.watermarks import SourceWatermarkStore


class OpportunityTracker:
    """Deterministic, source-incremental opportunity loop.

    Input batches are already fetched/normalized by a source adapter. This class
    persists facts and state only; LLM control fields are intentionally ignored.
    """

    def __init__(self, project_root: Path | str):
        self.project_root = Path(project_root)
        self.opportunity_root = self.project_root / "data" / "opportunity"
        self.registry = WatchRegistry(self.opportunity_root / "watch_registry.json")
        self.watermarks = SourceWatermarkStore(self.opportunity_root / "source_watermarks.json")
        self.store = OpportunityStore(self.opportunity_root)
        self.verifications = PendingVerificationQueue(
            self.opportunity_root / "pending_verifications.json",
            history_path=self.opportunity_root / "pending_verifications.jsonl",
        )
        self.notifications = NotificationLedger(self.opportunity_root / "notifications.jsonl")

    def run_once(
        self,
        industry_id_or_name: str,
        batches: dict[str, Iterable[dict[str, Any]] | BaseException],
        *,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        evaluation_as_of = as_of or datetime.now(timezone.utc).astimezone().isoformat()
        record = self.registry.get(industry_id_or_name)
        if record is None:
            raise KeyError(f"unknown industry watch: {industry_id_or_name}")
        if record.status != WatchStatus.ACTIVE or not record.playbook_version:
            return {"status": "skipped", "industry_id": record.industry_id, "processed_count": 0, "notified_count": 0}

        playbook = self._load_published_playbook(record)
        previous = self.store.latest_snapshot(record.industry_id)
        before_evidence_ids = {item.evidence_id for item in self.store.evidence_for(record.industry_id)}
        processed = 0
        notified = 0
        failed_sources: list[str] = []
        updated_sources: list[str] = []
        errors: dict[str, str] = {}
        positive_evidence: list[EvidenceUnit] = []
        counter_evidence: list[EvidenceUnit] = []
        new_event_ids: list[str] = []

        for source_id, raw_batch in batches.items():
            source_id = str(source_id).strip()
            if not source_id:
                continue
            watermark = self.watermarks.get(record.industry_id, source_id)
            if watermark.status == "pending" and source_id in record.source_watermarks:
                try:
                    watermark = SourceWatermark.from_dict({"source_id": source_id, **record.source_watermarks[source_id]})
                except (TypeError, ValueError):
                    pass
            watermark.last_attempt_at = evaluation_as_of
            try:
                if isinstance(raw_batch, BaseException):
                    raise raw_batch
                rows = list(raw_batch or [])
                new_rows = [row for row in rows if isinstance(row, dict) and self._is_new_item(row, watermark)]
                for item in sorted(new_rows, key=lambda row: (str(row.get("available_at") or row.get("published_at") or ""), str(row.get("item_id") or ""))):
                    evidence = self._build_evidence(record, source_id, item, evaluation_as_of)
                    if not self.store.append_evidence(evidence):
                        continue
                    event_id = self._append_event(record, source_id, item, evidence, evaluation_as_of)
                    if event_id:
                        new_event_ids.append(event_id)
                    if evidence.direction.casefold() in {"negative", "counter", "bearish", "refutation"}:
                        counter_evidence.append(evidence)
                    else:
                        positive_evidence.append(evidence)
                    self._enqueue_verification(record, source_id, item, evidence, evaluation_as_of)
                    processed += 1
                if rows:
                    last_row = max(rows, key=lambda row: self._item_sort_key(row))
                    watermark.cursor = str(last_row.get("available_at") or last_row.get("published_at") or evaluation_as_of)
                    watermark.last_item_id = str(last_row.get("item_id") or "") or watermark.last_item_id
                    watermark.last_seen_at = str(last_row.get("available_at") or last_row.get("published_at") or evaluation_as_of)
                    watermark.item_count = len(rows)
                watermark.last_success_at = evaluation_as_of
                watermark.last_attempt_at = evaluation_as_of
                watermark.last_error = None
                watermark.status = "ready"
                self.watermarks.put(record.industry_id, watermark)
                record.source_watermarks[source_id] = watermark.to_dict()
                updated_sources.append(source_id)
            except Exception as exc:  # source isolation is an explicit contract
                watermark.last_attempt_at = evaluation_as_of
                watermark.last_error = str(exc)
                watermark.status = "stale"
                self.watermarks.put(record.industry_id, watermark)
                record.source_watermarks[source_id] = watermark.to_dict()
                failed_sources.append(source_id)
                errors[source_id] = str(exc)

        outage_notified = False
        if failed_sources:
            pending_items = [
                item for item in self.verifications.list(industry_id=record.industry_id)
                if item.status.value not in {"completed", "failed", "unverified"}
            ]
            outage_payload = {
                "industry_id": record.industry_id,
                "playbook_version": record.playbook_version,
                "delta": [f"source outage: {source_id}" for source_id in failed_sources],
                "evidence_ids": [],
                "evidence_sources": [],
                "why_now": "来源断流：" + ", ".join(failed_sources),
                "next_verification_ids": [item.verification_id for item in pending_items[:MAX_SNAPSHOT_PENDING_IDS]],
                "next_verification": [item.to_dict() for item in pending_items[:25]],
                "invalidators": self._invalidators(playbook),
                "material_change_payload": {
                    "industry_id": record.industry_id,
                    "playbook_version": record.playbook_version,
                    "source_outage": sorted(failed_sources),
                },
            }
            outage_notified = self.notifications.record_if_new(outage_payload)
            if outage_notified:
                notified += 1

        if processed:
            stage = self._derive_stage(record, previous, positive_evidence, counter_evidence)
            all_evidence = self.store.evidence_for(record.industry_id)
            all_evidence_ids = [item.evidence_id for item in all_evidence]
            all_counter_ids = [item.evidence_id for item in all_evidence if item.direction.casefold() in {"negative", "counter", "bearish", "refutation"}]
            active_pending_items = [
                item for item in self.verifications.list(industry_id=record.industry_id)
                if item.status.value not in {"completed", "failed", "unverified"}
            ]
            all_pending_ids = [item.verification_id for item in active_pending_items]
            kept_evidence_ids = all_evidence_ids[-MAX_SNAPSHOT_EVIDENCE_IDS:]
            kept_counter_ids = all_counter_ids[-MAX_SNAPSHOT_COUNTER_IDS:]
            kept_pending_ids = all_pending_ids[:MAX_SNAPSHOT_PENDING_IDS]
            snapshot_id = "snap_" + hashlib.sha1(f"{record.industry_id}|{record.playbook_version}|{evaluation_as_of}|{len(all_evidence_ids)}|{','.join(kept_evidence_ids)}".encode("utf-8")).hexdigest()[:16]
            snapshot = OpportunitySnapshot(
                snapshot_id=snapshot_id,
                industry_id=record.industry_id,
                evaluation_as_of=evaluation_as_of,
                config_version=str(record.playbook_version),
                opportunity_stage=stage,
                theme_state=record.theme_state,
                evidence_ids=kept_evidence_ids,
                counter_evidence_ids=kept_counter_ids,
                pending_verification_ids=kept_pending_ids,
                scores={
                    "industry_validation": self._validation_score(record.industry_id),
                    "evidence_total": float(len(all_evidence_ids)),
                    "counter_evidence_total": float(len(all_counter_ids)),
                    "pending_verification_total": float(len(all_pending_ids)),
                },
                change_reason=self._change_reason(previous, stage, positive_evidence, counter_evidence),
            )
            self.store.append_snapshot(snapshot)
            stage_changed = previous is None or previous.opportunity_stage != stage
            if stage_changed:
                self.store.append_transition({
                    "transition_id": "transition_" + snapshot.snapshot_id,
                    "industry_id": record.industry_id,
                    "from_stage": previous.opportunity_stage.value if previous else OpportunityStage.BASELINE.value,
                    "to_stage": stage.value,
                    "evaluation_as_of": evaluation_as_of,
                    "config_version": record.playbook_version,
                    "reason": snapshot.change_reason,
                })
            material_change = bool(new_event_ids or stage_changed)
            if material_change and self.notifications.record_if_new({
                "industry_id": record.industry_id,
                "playbook_version": record.playbook_version,
                "delta": [snapshot.change_reason],
                "evidence_ids": [item.evidence_id for item in positive_evidence + counter_evidence],
                "evidence_sources": [
                    {
                        "evidence_id": item.evidence_id,
                        "source_id": item.source_id,
                        "source_family": item.source_family,
                        "source_tier": item.source_tier.value,
                    }
                    for item in positive_evidence + counter_evidence
                ],
                "why_now": snapshot.change_reason,
                "next_verification_ids": kept_pending_ids,
                "next_verification": [item.to_dict() for item in active_pending_items[:25]],
                "invalidators": self._invalidators(playbook),
                "material_change_payload": {
                    "industry_id": record.industry_id,
                    "playbook_version": record.playbook_version,
                    "stage": stage.value,
                    "stage_changed": stage_changed,
                    "new_event_ids": sorted(set(new_event_ids)),
                    "counter_event": bool(counter_evidence and new_event_ids),
                },
            }):
                notified = 1
            report = build_opportunity_report(
                snapshot,
                positive_evidence + counter_evidence,
                self.verifications.list(industry_id=record.industry_id),
                playbook,
                previous_snapshot=previous,
                data_gaps=[f"{source_id}: {errors[source_id]}" for source_id in failed_sources],
            )
            report_paths = write_opportunity_report(report, self.project_root / "reports" / "opportunity", as_of=evaluation_as_of)
            record.opportunity_stage = stage
            record.evaluation_as_of = evaluation_as_of

        record.last_run_at = evaluation_as_of
        record.next_run_at = (datetime.fromisoformat(evaluation_as_of) + timedelta(minutes=30)).isoformat()
        if updated_sources:
            record.last_success_at = evaluation_as_of
        record.last_error = "; ".join(f"{source}: {message}" for source, message in errors.items()) if errors else None
        record.health_status = "ready" if updated_sources and not failed_sources else ("partial" if updated_sources else "stale")
        self.registry.save_record(record)
        return {
            "status": "ok" if not failed_sources else ("partial" if updated_sources else "stale"),
            "industry_id": record.industry_id,
            "processed_count": processed,
            "notified_count": notified,
            "updated_sources": updated_sources,
            "failed_sources": failed_sources,
            "errors": errors,
            "health_status": record.health_status,
            "opportunity_stage": record.opportunity_stage.value,
            "evaluation_as_of": evaluation_as_of,
            "report_paths": {key: str(value) for key, value in report_paths.items()} if processed else {},
        }

    def _load_published_playbook(self, record) -> dict[str, Any]:
        path = self.opportunity_root / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        playbook = payload.get("playbook") if isinstance(payload, dict) else None
        if not isinstance(playbook, dict):
            raise ValueError(f"published playbook missing payload: {path}")
        return playbook

    @staticmethod
    def _is_new_item(item: dict[str, Any], watermark: SourceWatermark) -> bool:
        item_id = str(item.get("item_id") or "").strip()
        if not item_id:
            return False
        previous = str(watermark.last_item_id or "").strip()
        if not previous:
            return True
        try:
            return int(item_id) > int(previous)
        except ValueError:
            return item_id > previous

    @staticmethod
    def _item_sort_key(item: dict[str, Any]) -> tuple[str, str]:
        return (str(item.get("available_at") or item.get("published_at") or ""), str(item.get("item_id") or ""))

    def _build_evidence(self, record, source_id: str, item: dict[str, Any], as_of: str) -> EvidenceUnit:
        item_id = str(item["item_id"])
        evidence_id = "ev_" + hashlib.sha1(f"{record.industry_id}|{source_id}|{item_id}|{record.playbook_version}".encode("utf-8")).hexdigest()[:16]
        return EvidenceUnit(
            evidence_id=evidence_id,
            industry_id=record.industry_id,
            subject=str(item.get("subject") or "unknown"),
            action=str(item.get("action") or "observation"),
            object=str(item.get("object") or "unknown"),
            value=str(item.get("value") or "unknown"),
            unit=str(item.get("unit") or "unknown"),
            evidence_class=_enum(EvidenceClass, item.get("evidence_class"), EvidenceClass.SAMPLE_SIGNAL),
            source_tier=_enum(SourceTier, item.get("source_tier"), SourceTier.B),
            source_id=source_id,
            source_family=str(item.get("source_family") or source_id),
            published_at=str(item.get("published_at") or as_of),
            first_seen_at=as_of,
            available_at=str(item.get("available_at") or as_of),
            excerpt=str(item.get("excerpt") or item.get("object") or "")[:1000],
            playbook_version=str(record.playbook_version),
            direction=str(item.get("direction") or "unknown"),
        )

    def _append_event(self, record, source_id: str, item: dict[str, Any], evidence: EvidenceUnit, as_of: str) -> str | None:
        fingerprint = hashlib.sha1(f"{record.industry_id}|{item.get('event_type') or item.get('action')}|{item.get('subject')}|{item.get('object')}|{item.get('value')}".encode("utf-8")).hexdigest()[:20]
        existing = next((event for event in self.store.events_for(record.industry_id) if event.fingerprint == fingerprint), None)
        event = {
            "event_id": "event_" + fingerprint,
            "industry_id": record.industry_id,
            "fingerprint": fingerprint,
            "event_type": str(item.get("event_type") or "risk_incident"),
            "source_family_ids": [evidence.source_family],
            "evidence_ids": [evidence.evidence_id],
            "novelty": "new",
            "occurred_at": evidence.published_at,
            "available_at": as_of,
            "playbook_version": record.playbook_version,
        }
        from themeflow.opportunity.models import CanonicalEvent
        self.store.append_event(CanonicalEvent.from_dict(event))
        # A revision for an already-known canonical event records provenance but
        # is not itself a new material event for notification purposes.
        return event["event_id"] if existing is None else None

    def _enqueue_verification(self, record, source_id: str, item: dict[str, Any], evidence: EvidenceUnit, as_of: str) -> None:
        next_verification = str(item.get("next_verification") or "").strip()
        claim = str(item.get("claim") or "").strip()
        if not next_verification or not claim:
            return
        verification_id = "verify_" + hashlib.sha1(f"{record.industry_id}|{claim}|{next_verification}".encode("utf-8")).hexdigest()[:16]
        # 必须设置 due_at：否则 mark_due() 会因 `if not item.due_at: continue` 永久跳过、
        # archive_expired() 也永远看不到它，队列重新变成"只进不出"的历史积压
        # （2026-10 曾因此堆到 11,600 条 100% 停留在 pending）。
        # 与 telegram_tracker 保持一致：默认有效期 14 天。
        due_at = (datetime.fromisoformat(as_of) + timedelta(days=14)).isoformat()
        self.verifications.enqueue(PendingVerification(
            verification_id=verification_id,
            industry_id=record.industry_id,
            claim_id="claim_" + hashlib.sha1(claim.encode("utf-8")).hexdigest()[:16],
            claim=claim,
            expected_at=None,
            due_at=due_at,
            source_refs=[source_id],
            pass_conditions=[next_verification],
            fail_conditions=[str(item.get("invalidator") or "")] if str(item.get("invalidator") or "").strip() else ["反证条件成立"],
            playbook_version=str(record.playbook_version),
            created_at=as_of,
            available_at=as_of,
        ))
        if verification_id not in record.pending_verification_ids:
            record.pending_verification_ids.append(verification_id)

    def _derive_stage(self, record, previous, positive: list[EvidenceUnit], counter: list[EvidenceUnit]) -> OpportunityStage:
        all_evidence = self.store.evidence_for(record.industry_id)
        if counter and any(item.source_tier in {SourceTier.S, SourceTier.A} for item in counter):
            return OpportunityStage.INVALIDATED
        families = {item.source_family for item in all_evidence if item.direction.casefold() not in {"negative", "counter", "bearish", "refutation"}}
        if len(families) >= 2:
            return OpportunityStage.ACCUMULATING_EVIDENCE
        if all_evidence:
            return OpportunityStage.ANOMALY
        return previous.opportunity_stage if previous else OpportunityStage.BASELINE

    def _validation_score(self, industry_id: str) -> float:
        evidence = self.store.evidence_for(industry_id)
        families = {item.source_family for item in evidence if item.direction.casefold() not in {"negative", "counter", "bearish", "refutation"}}
        return min(1.0, len(families) / 2.0)

    @staticmethod
    def _change_reason(previous, stage, positive, counter) -> str:
        if counter:
            return "strong independent counter-evidence invalidated the opportunity claim"
        if previous is None:
            return "new evidence created an industry anomaly"
        if previous.opportunity_stage != stage:
            return f"independent evidence changed stage from {previous.opportunity_stage.value} to {stage.value}"
        return "new independent evidence added without stage change"

    @staticmethod
    def _invalidators(playbook: dict[str, Any]) -> list[str]:
        values = []
        for item in playbook.get("invalidators") or []:
            if isinstance(item, dict):
                value = item.get("condition") or item.get("name") or item.get("reason")
            else:
                value = item
            if str(value or "").strip():
                values.append(str(value).strip())
        return values


def _enum(enum_type, value: Any, default):
    try:
        return enum_type(value)
    except (TypeError, ValueError):
        return default
