from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.opportunity.telegram_tracker import DEFAULT_NEXT_VERIFICATION_TEXT, TelegramIndustryTracker
from themeflow.opportunity.verification_queue import PendingVerification, VerificationStatus


_RETRYABLE_STATUSES = {"unavailable", "dry_run"}


class TelegramHistoryBackfill:
    """Re-analyze historical Telegram observations that predate structured LLM output.

    The normal Telegram watermark is intentionally never read or written here.  A
    successful retry appends a correction record that remains available only from
    the retry time onward, preserving both the failed historical observation and
    point-in-time replay semantics.
    """

    def __init__(
        self,
        project_root: Path | str,
        *,
        analyzer: Any | None = None,
        max_items_per_run: int | None = 5,
    ):
        self.project_root = Path(project_root)
        self.opportunity_root = self.project_root / "data" / "opportunity"
        self.messages_root = self.project_root / "data" / "telegram" / "messages"
        self.max_items_per_run = None if max_items_per_run is None else max(1, int(max_items_per_run))
        self.tracker = TelegramIndustryTracker(
            self.project_root,
            analyzer=analyzer,
            max_messages_per_run=1,
        )
        self.history_path = self.opportunity_root / "telegram_backfill_items.jsonl"

    def run_once(
        self,
        *,
        as_of: str | None = None,
        industry_id: str | None = None,
    ) -> dict[str, Any]:
        evaluation_as_of = as_of or datetime.now(timezone.utc).astimezone().isoformat()
        backfill_run_id = f"tg_backfill_{uuid4().hex}"
        messages_by_source = self._messages_by_source()
        candidates = self._candidates(industry_id=industry_id)
        selected = candidates if self.max_items_per_run is None else candidates[: self.max_items_per_run]
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for target in selected:
            try:
                result = self._backfill_target(target, messages_by_source, evaluation_as_of, backfill_run_id)
            except Exception as exc:  # one historical item must not block another
                result = self._failure_result(target, evaluation_as_of, backfill_run_id, str(exc))
            append_jsonl(self.history_path, result)
            results.append(result)
            if result["retry_status"] != "completed":
                errors.append(
                    {
                        "industry_id": str(target["industry_id"]),
                        "source_id": str(target["source_id"]),
                        "message_id": str(target["message_id"]),
                        "error": str(result.get("error") or "historical retry failed"),
                    }
                )

        completed = sum(1 for item in results if item["retry_status"] == "completed")
        return {
            "backfill_run_id": backfill_run_id,
            "evaluation_as_of": evaluation_as_of,
            "attempted_count": len(selected),
            "completed_count": completed,
            "failed_count": len(selected) - completed,
            "deferred_count": max(0, len(candidates) - len(selected)),
            "max_items_per_run": self.max_items_per_run,
            "notifications_sent": 0,
            "items": results,
            "errors": errors,
        }

    def _candidates(self, *, industry_id: str | None) -> list[dict[str, Any]]:
        observations = [row for row in read_jsonl(self.opportunity_root / "industry_observations.jsonl") if isinstance(row, dict)]
        corrected_original_ids = {
            str(row.get("backfill_of_observation_id"))
            for row in observations
            if str(row.get("backfill_of_observation_id") or "").strip()
        }
        latest_attempts = self._latest_attempts()
        unique: dict[str, dict[str, Any]] = {}
        for row in observations:
            if str(row.get("analysis_status") or "").casefold() not in _RETRYABLE_STATUSES:
                continue
            if industry_id and str(row.get("industry_id")) != industry_id:
                continue
            original_observation_id = str(row.get("observation_id") or "").strip()
            source_id = str(row.get("source_id") or "").strip()
            message_id = str(row.get("message_id") or "").strip()
            if not original_observation_id or not source_id or not message_id:
                continue
            if original_observation_id in corrected_original_ids:
                continue
            target_key = _target_key(str(row.get("industry_id") or ""), source_id, message_id)
            if target_key in unique:
                continue
            if latest_attempts.get(target_key, {}).get("retry_status") == "completed":
                continue
            unique[target_key] = dict(row)
        return sorted(
            unique.values(),
            key=lambda row: (
                1 if _target_key(str(row.get("industry_id") or ""), str(row.get("source_id") or ""), str(row.get("message_id") or "")) in latest_attempts else 0,
                int(latest_attempts.get(_target_key(str(row.get("industry_id") or ""), str(row.get("source_id") or ""), str(row.get("message_id") or "")), {}).get("attempt_count") or 0),
                str(row.get("published_at") or ""),
                str(row.get("industry_id") or ""),
                str(row.get("source_id") or ""),
                _message_sort_value(row.get("message_id")),
            ),
        )

    def _latest_attempts(self) -> dict[str, dict[str, Any]]:
        latest: dict[str, dict[str, Any]] = {}
        for row in read_jsonl(self.history_path):
            if not isinstance(row, dict):
                continue
            target_key = str(row.get("target_key") or "").strip()
            if target_key:
                latest[target_key] = row
        return latest

    def _messages_by_source(self) -> dict[str, dict[str, dict[str, Any]]]:
        rows_by_source: dict[str, dict[str, dict[str, Any]]] = {}
        for path in sorted(self.messages_root.glob("*.json")):
            source_id = f"telegram:{path.stem.casefold()}"
            try:
                rows = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(rows, list):
                continue
            rows_by_source[source_id] = {
                str(row.get("id")): row
                for row in rows
                if isinstance(row, dict) and str(row.get("id") or "").strip()
            }
        return rows_by_source

    def _backfill_target(
        self,
        target: dict[str, Any],
        messages_by_source: dict[str, dict[str, dict[str, Any]]],
        evaluation_as_of: str,
        backfill_run_id: str,
    ) -> dict[str, Any]:
        industry_id = str(target["industry_id"])
        source_id = str(target["source_id"])
        message_id = str(target["message_id"])
        target_key = _target_key(industry_id, source_id, message_id)
        message = messages_by_source.get(source_id, {}).get(message_id)
        if message is None:
            raise ValueError("source message is no longer available for historical retry")
        record = self.tracker.registry.get(industry_id)
        if record is None:
            raise ValueError("industry is no longer present in WatchRegistry")
        playbook_version = str(target.get("playbook_version") or "").strip()
        if not playbook_version:
            raise ValueError("historical observation has no playbook_version")
        playbook = self._load_playbook(industry_id, playbook_version)

        record_for_version = copy.copy(record)
        record_for_version.playbook_version = playbook_version
        observation, snapshot, pending = self.tracker._build_records(
            record_for_version,
            source_id,
            message,
            list(target.get("matched_terms") or []),
            evaluation_as_of,
            playbook,
        )
        correction_id = hashlib.sha1(
            f"{target_key}|{target['observation_id']}|{playbook_version}".encode("utf-8")
        ).hexdigest()[:16]
        evidence_id = f"ev_backfill_{correction_id}"
        observation_id = f"obs_backfill_{correction_id}"
        original_observation_id = str(target["observation_id"])

        observation.update(
            {
                "observation_id": observation_id,
                "evidence_id": evidence_id,
                "backfill_of_observation_id": original_observation_id,
                "backfill_of_evidence_id": str(target.get("evidence_id") or ""),
                "backfill_run_id": backfill_run_id,
                "backfill_reason": "retry after historical LLM unavailable/dry_run result",
                "analysis_status": "analyzed",
            }
        )
        evidence_payload = dict(snapshot["evidence_payload"])
        evidence_payload.update(
            {
                "evidence_id": evidence_id,
                "backfill_of_observation_id": original_observation_id,
                "backfill_run_id": backfill_run_id,
            }
        )
        verification_id = ""
        if pending:
            verification_id = "verify_backfill_" + hashlib.sha1(
                f"{target_key}|{str(pending.get('claim') or '')}|{str(pending.get('pass_conditions') or '')}|{playbook_version}".encode("utf-8")
            ).hexdigest()[:16]
            pending.update(
                {
                    "verification_id": verification_id,
                    "source_refs": list(dict.fromkeys([*pending.get("source_refs", []), f"observation:{observation_id}"])),
                    "created_at": evaluation_as_of,
                    "available_at": evaluation_as_of,
                    "updated_at": evaluation_as_of,
                }
            )
        snapshot.update(
            {
                "snapshot_id": f"snap_backfill_{correction_id}",
                "evaluation_as_of": evaluation_as_of,
                "evidence_ids": [evidence_id],
                "pending_verification_ids": [verification_id] if verification_id else [],
                "change_reason": "historical Telegram observation backfilled; stage remains baseline",
                "evidence_payload": evidence_payload,
                "backfill_of_observation_id": original_observation_id,
                "backfill_run_id": backfill_run_id,
            }
        )

        append_jsonl(self.opportunity_root / "industry_observations.jsonl", observation)
        append_jsonl(self.opportunity_root / "evidence_units.jsonl", evidence_payload)
        # 回填也可能拿不到有效 next_verification（LLM 仍是占位输出）：此时不建待核验项，
        # 只落 Observation / EvidenceUnit / Snapshot，避免继续制造无法收敛的队列条目。
        queued = None
        if pending:
            queued = self.tracker.verification_queue.enqueue(PendingVerification.from_dict(pending))
            if queued.verification_id not in record.pending_verification_ids:
                record.pending_verification_ids.append(queued.verification_id)
                self.tracker.registry.save_record(record)
        append_jsonl(
            self.opportunity_root / "industry_snapshots.jsonl",
            {key: value for key, value in snapshot.items() if key != "evidence_payload"},
        )
        superseded_verification_id = None
        if queued is not None:
            # 新的 verify_backfill_* 已落账本，说明这条历史证据的核验口径已被替代；
            # 旧口径下由占位文案产生的 verify_* 只会永久 PENDING，这里推到终态。
            superseded_verification_id = self._supersede_legacy_verification(
                industry_id=industry_id,
                evidence_id=str(target.get("evidence_id") or ""),
                evaluation_as_of=evaluation_as_of,
            )
        previous = self._latest_attempts().get(target_key, {})
        return {
            "target_key": target_key,
            "backfill_run_id": backfill_run_id,
            "original_observation_id": original_observation_id,
            "corrected_observation_id": observation_id,
            "corrected_evidence_id": evidence_id,
            "pending_verification_id": queued.verification_id if queued else None,
            "superseded_verification_id": superseded_verification_id,
            "industry_id": industry_id,
            "source_id": source_id,
            "message_id": message_id,
            "playbook_version": playbook_version,
            "retry_status": "completed",
            "attempt_count": int(previous.get("attempt_count") or 0) + 1,
            "available_at": evaluation_as_of,
            "evaluation_as_of": evaluation_as_of,
            "notification_sent": False,
        }

    def _supersede_legacy_verification(
        self,
        *,
        industry_id: str,
        evidence_id: str,
        evaluation_as_of: str,
    ) -> str | None:
        """归档同一条历史证据上由占位文案产生的遗留 verify_*。

        旧版 tracker 在 LLM / playbook 都给不出 next_verification 时用固定占位文案
        兜底，而 verification_id 的哈希含 evidence_id（即含 message id），所以每条
        消息都会生成一条独立的 PendingVerification。回填已经按真实分析结果重建了
        verify_backfill_*，旧条目只剩噪音：这里把它推到 UNVERIFIED 终态
        （只做 PENDING -> UNVERIFIED，不改动任何其他状态机语义）。
        """
        if not evidence_id:
            return None
        legacy_verification_id = "verify_" + hashlib.sha1(
            f"{industry_id}|{evidence_id}|{DEFAULT_NEXT_VERIFICATION_TEXT}".encode("utf-8")
        ).hexdigest()[:16]
        item = self.tracker.verification_queue.get(legacy_verification_id)
        if item is None or item.status != VerificationStatus.PENDING:
            return None
        if item.claim != DEFAULT_NEXT_VERIFICATION_TEXT:
            return None
        self.tracker.verification_queue.resolve(
            legacy_verification_id,
            status=VerificationStatus.UNVERIFIED,
            evidence_ids=[],
            checked_at=evaluation_as_of,
            note="superseded by telegram_backfill",
        )
        return legacy_verification_id

    def _failure_result(
        self,
        target: dict[str, Any],
        evaluation_as_of: str,
        backfill_run_id: str,
        error: str,
    ) -> dict[str, Any]:
        target_key = _target_key(str(target["industry_id"]), str(target["source_id"]), str(target["message_id"]))
        previous = self._latest_attempts().get(target_key, {})
        return {
            "target_key": target_key,
            "backfill_run_id": backfill_run_id,
            "original_observation_id": str(target.get("observation_id") or ""),
            "industry_id": str(target["industry_id"]),
            "source_id": str(target["source_id"]),
            "message_id": str(target["message_id"]),
            "playbook_version": str(target.get("playbook_version") or ""),
            "retry_status": "failed",
            "attempt_count": int(previous.get("attempt_count") or 0) + 1,
            "available_at": evaluation_as_of,
            "evaluation_as_of": evaluation_as_of,
            "notification_sent": False,
            "error": error,
        }

    def _load_playbook(self, industry_id: str, playbook_version: str) -> dict[str, Any]:
        path = self.opportunity_root / "playbooks" / industry_id / "versions" / f"{playbook_version}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise ValueError(f"historical playbook version is unavailable: {playbook_version}") from exc
        playbook = payload.get("playbook") if isinstance(payload, dict) else None
        if not isinstance(playbook, dict):
            raise ValueError(f"historical playbook version has no playbook payload: {playbook_version}")
        return playbook


def _target_key(industry_id: str, source_id: str, message_id: str) -> str:
    return f"{industry_id}|{source_id}|{message_id}"


def _message_sort_value(value: Any) -> tuple[int, str]:
    text = str(value or "")
    try:
        return int(text), text
    except ValueError:
        return -1, text
