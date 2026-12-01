from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from themeflow.core.archive import atomic_write_json
from themeflow.opportunity.models import SourceWatermark, WatchStatus
from themeflow.opportunity.watch_registry import WatchRecord, WatchRegistry


@dataclass(slots=True)
class SourceFetchResult:
    source_id: str
    cursor: str | None = None
    last_item_id: str | None = None
    last_seen_at: str | None = None
    item_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_value(cls, source_id: str, value: Any) -> "SourceFetchResult":
        if isinstance(value, cls):
            if value.source_id != source_id:
                raise ValueError(f"fetch result source mismatch: {value.source_id} != {source_id}")
            return value
        if isinstance(value, dict):
            payload = dict(value)
            payload.setdefault("source_id", source_id)
            allowed = {name for name in cls.__dataclass_fields__}
            return cls(**{key: payload.get(key) for key in allowed})
        raise TypeError("source fetcher must return SourceFetchResult or dict")


class SourceWatermarkStore:
    """Persistent source-level cursor store, independent of the registry file."""

    SCHEMA_VERSION = "source_watermarks_v1"

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._records: dict[tuple[str, str], SourceWatermark] = {}
        self._load()

    def get(self, industry_id: str, source_id: str) -> SourceWatermark:
        value = self._records.get((industry_id, source_id))
        if value is None:
            return SourceWatermark(source_id=source_id)
        return SourceWatermark.from_dict(value.to_dict())

    def put(self, industry_id: str, watermark: SourceWatermark) -> SourceWatermark:
        if not str(industry_id).strip():
            raise ValueError("industry_id cannot be empty")
        if not str(watermark.source_id).strip():
            raise ValueError("source_id cannot be empty")
        self._records[(industry_id, watermark.source_id)] = SourceWatermark.from_dict(watermark.to_dict())
        self._save()
        return watermark

    def put_many(self, industry_id: str, watermarks: dict[str, SourceWatermark]) -> None:
        for source_id, watermark in watermarks.items():
            if source_id != watermark.source_id:
                raise ValueError(f"watermark key/source mismatch: {source_id} != {watermark.source_id}")
            self._records[(industry_id, source_id)] = SourceWatermark.from_dict(watermark.to_dict())
        self._save()

    def list_for_industry(self, industry_id: str) -> dict[str, SourceWatermark]:
        return {
            source_id: SourceWatermark.from_dict(value.to_dict())
            for (stored_industry_id, source_id), value in self._records.items()
            if stored_industry_id == industry_id
        }

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            import json
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        records = payload.get("records", {}) if isinstance(payload, dict) else {}
        if not isinstance(records, dict):
            return
        for industry_id, source_rows in records.items():
            if not isinstance(source_rows, dict):
                continue
            for source_id, row in source_rows.items():
                if not isinstance(row, dict):
                    continue
                row = dict(row)
                row.setdefault("source_id", source_id)
                try:
                    self._records[(str(industry_id), str(source_id))] = SourceWatermark.from_dict(row)
                except (TypeError, ValueError):
                    continue

    def _save(self) -> None:
        records: dict[str, dict[str, dict[str, Any]]] = {}
        for (industry_id, source_id), watermark in sorted(self._records.items()):
            records.setdefault(industry_id, {})[source_id] = watermark.to_dict()
        atomic_write_json(self.path, {"schema_version": self.SCHEMA_VERSION, "records": records})


class WatchScheduler:
    """Run source fetches with independent cursors and failure isolation."""

    def __init__(self, registry: WatchRegistry, watermark_store: SourceWatermarkStore, *, default_interval_minutes: int = 30):
        if default_interval_minutes <= 0:
            raise ValueError("default_interval_minutes must be positive")
        self.registry = registry
        self.watermark_store = watermark_store
        self.default_interval_minutes = default_interval_minutes

    def is_due(self, record: WatchRecord, *, as_of: str) -> bool:
        if not record.next_run_at:
            return True
        return datetime.fromisoformat(as_of) >= datetime.fromisoformat(record.next_run_at)

    def run_once(
        self,
        industry_id_or_name: str,
        source_ids: list[str],
        fetcher: Callable[[str, dict[str, Any]], SourceFetchResult | dict[str, Any]],
        *,
        as_of: str,
        interval_minutes: int | None = None,
    ) -> dict[str, Any]:
        record = self.registry.get(industry_id_or_name)
        if record is None:
            raise KeyError(f"unknown industry watch: {industry_id_or_name}")
        if record.status != WatchStatus.ACTIVE or not record.playbook_version:
            return {"status": "skipped", "industry_id": record.industry_id, "reason": f"watch status is {record.status.value}"}
        unique_sources = list(dict.fromkeys(str(source_id).strip() for source_id in source_ids if str(source_id).strip()))
        if not unique_sources:
            raise ValueError("source_ids cannot be empty")
        if interval_minutes is not None and interval_minutes <= 0:
            raise ValueError("interval_minutes must be positive")

        states = self._states_for(record, unique_sources)
        updated_sources: list[str] = []
        failed_sources: list[str] = []
        errors: dict[str, str] = {}
        for source_id in unique_sources:
            state = states[source_id]
            state.last_attempt_at = as_of
            try:
                result = SourceFetchResult.from_value(source_id, fetcher(source_id, state.to_dict()))
                state.cursor = result.cursor if result.cursor is not None else state.cursor
                state.last_item_id = result.last_item_id if result.last_item_id is not None else state.last_item_id
                state.last_seen_at = result.last_seen_at if result.last_seen_at is not None else state.last_seen_at
                state.item_count = int(result.item_count or 0)
                state.last_success_at = as_of
                state.last_error = None
                state.status = "ready"
                updated_sources.append(source_id)
            except Exception as exc:  # source isolation is intentional
                state.status = "stale"
                state.last_error = str(exc)
                failed_sources.append(source_id)
                errors[source_id] = str(exc)

        self.watermark_store.put_many(record.industry_id, states)
        status = "ready" if updated_sources and not failed_sources else ("partial" if updated_sources else "stale")
        record.source_watermarks = {source_id: state.to_dict() for source_id, state in states.items()}
        record.health_status = status
        record.last_run_at = as_of
        if updated_sources:
            record.last_success_at = as_of
        if errors:
            record.last_error = "; ".join(f"{source_id}: {error}" for source_id, error in errors.items())
        else:
            record.last_error = None
        minutes = interval_minutes or self.default_interval_minutes
        record.next_run_at = (datetime.fromisoformat(as_of) + timedelta(minutes=minutes)).isoformat()
        self.registry.save_record(record)
        return {
            "status": status,
            "industry_id": record.industry_id,
            "updated_sources": updated_sources,
            "failed_sources": failed_sources,
            "errors": errors,
            "last_success_at": record.last_success_at,
            "next_run_at": record.next_run_at,
            "source_watermarks": record.source_watermarks,
        }

    def _states_for(self, record: WatchRecord, source_ids: list[str]) -> dict[str, SourceWatermark]:
        states: dict[str, SourceWatermark] = {}
        for source_id in source_ids:
            persisted = self.watermark_store.get(record.industry_id, source_id)
            registry_row = record.source_watermarks.get(source_id)
            if persisted.status == "pending" and isinstance(registry_row, dict):
                try:
                    persisted = SourceWatermark.from_dict({"source_id": source_id, **registry_row})
                except (TypeError, ValueError):
                    pass
            states[source_id] = persisted
        return states
