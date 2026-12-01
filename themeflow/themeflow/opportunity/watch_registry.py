from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.opportunity.models import OpportunityStage, WatchStatus


@dataclass(slots=True)
class WatchRecord:
    industry_id: str
    industry_name: str
    normalized_industry_name: str
    status: WatchStatus
    created_at: str
    updated_at: str
    next_run_at: str
    last_run_at: str | None = None
    draft_id: str | None = None
    playbook_version: str | None = None
    playbook_version_hash: str | None = None
    last_success_at: str | None = None
    last_error: str | None = None
    health_status: str = "pending"
    source_watermarks: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_verification_ids: list[str] = field(default_factory=list)
    opportunity_stage: OpportunityStage = OpportunityStage.BASELINE
    theme_state: str = "unknown"
    registry_revision: int = 1
    evaluation_as_of: str | None = None
    cycle_stage: str | None = None
    cycle_archetype: str | None = None
    expectation_rung: str | None = None
    weeks_in_stage: int = 0
    stage_anchor_low: float | None = None
    leader_anchor_low: float | None = None
    cycle_metrics: dict[str, Any] = field(default_factory=dict)
    falsification_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        payload["opportunity_stage"] = self.opportunity_stage.value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "WatchRecord":
        required = ("industry_id", "industry_name", "normalized_industry_name", "status", "created_at", "updated_at", "next_run_at")
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"WatchRecord missing required fields: {', '.join(missing)}")
        values = dict(payload)
        values["status"] = WatchStatus(values["status"])
        values["opportunity_stage"] = OpportunityStage(values.get("opportunity_stage", OpportunityStage.BASELINE.value))
        kwargs = {key: values[key] for key in cls.__dataclass_fields__ if key in values}
        return cls(**kwargs)


class WatchRegistry:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._records: dict[str, WatchRecord] = {}
        self._load()

    def add(self, industry_name: str) -> WatchRecord:
        normalized = _normalize_name(industry_name)
        if not normalized:
            raise ValueError("industry name cannot be empty")
        industry_id = stable_industry_id(normalized)
        existing = self._records.get(industry_id)
        if existing:
            return existing
        now = _now()
        record = WatchRecord(
            industry_id=industry_id,
            industry_name=industry_name.strip(),
            normalized_industry_name=normalized,
            status=WatchStatus.PLAYBOOK_PENDING,
            created_at=now,
            updated_at=now,
            next_run_at=_plus_minutes(now, 30),
        )
        self._records[industry_id] = record
        self._save()
        return record

    def get(self, industry_id_or_name: str) -> WatchRecord | None:
        key = str(industry_id_or_name or "").strip()
        if key in self._records:
            return self._records[key]
        normalized = _normalize_name(key)
        return self._records.get(stable_industry_id(normalized)) if normalized else None

    def list(self, include_archived: bool = False) -> list[WatchRecord]:
        records = list(self._records.values())
        if not include_archived:
            records = [record for record in records if record.status != WatchStatus.ARCHIVED]
        return sorted(records, key=lambda record: (record.created_at, record.industry_id))

    def save_record(self, record: WatchRecord) -> WatchRecord:
        record.updated_at = _now()
        record.registry_revision += 1
        self._records[record.industry_id] = record
        self._save()
        return record

    def pause(self, industry_id_or_name: str) -> WatchRecord:
        record = self._require(industry_id_or_name)
        record.status = WatchStatus.PAUSED
        return self.save_record(record)

    def resume(self, industry_id_or_name: str) -> WatchRecord:
        record = self._require(industry_id_or_name)
        record.status = WatchStatus.ACTIVE if record.playbook_version else WatchStatus.PLAYBOOK_PENDING
        return self.save_record(record)

    def archive(self, industry_id_or_name: str) -> WatchRecord:
        record = self._require(industry_id_or_name)
        record.status = WatchStatus.ARCHIVED
        return self.save_record(record)

    def _require(self, industry_id_or_name: str) -> WatchRecord:
        record = self.get(industry_id_or_name)
        if not record:
            raise KeyError(f"unknown industry watch: {industry_id_or_name}")
        return record

    def _load(self) -> None:
        if not self.path.exists():
            return
        import json
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        rows = payload.get("records", []) if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    record = WatchRecord.from_dict(row)
                    self._records[record.industry_id] = record

    def _save(self) -> None:
        atomic_write_json(self.path, {"schema_version": "watch_registry_v1", "records": [record.to_dict() for record in self.list(include_archived=True)]})


def stable_industry_id(normalized_name: str) -> str:
    digest = hashlib.sha1(normalized_name.encode("utf-8")).hexdigest()[:12]
    return f"industry_{digest}"


def _normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(value.strip().split()).casefold()


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _plus_minutes(value: str, minutes: int) -> str:
    return (datetime.fromisoformat(value) + timedelta(minutes=minutes)).isoformat()
