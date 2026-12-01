from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class OpportunityStage(str, Enum):
    BASELINE = "baseline"
    ANOMALY = "anomaly"
    THESIS_CANDIDATE = "thesis_candidate"
    ACCUMULATING_EVIDENCE = "accumulating_evidence"
    FUNDAMENTALLY_VALIDATED = "fundamentally_validated"
    MARKET_CONFIRMED = "market_confirmed"
    CROWDED = "crowded"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"


class WatchStatus(str, Enum):
    PLAYBOOK_PENDING = "playbook_pending"
    DRAFT_READY = "draft_ready"
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


class EvidenceClass(str, Enum):
    CONFIRMED_FACT = "confirmed_fact"
    SAMPLE_SIGNAL = "sample_signal"
    INFERENCE = "inference"
    FORECAST = "forecast"
    RUMOR = "rumor"


class SourceTier(str, Enum):
    S = "S"
    A = "A"
    B = "B"
    C = "C"
    D = "D"


MAX_SNAPSHOT_EVIDENCE_IDS = 100
MAX_SNAPSHOT_COUNTER_IDS = 50
MAX_SNAPSHOT_PENDING_IDS = 100


def _primitive(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, list):
        return [_primitive(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _primitive(item) for key, item in value.items()}
    return value


def _require(payload: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    missing = [field for field in fields if field not in payload]
    if missing:
        raise ValueError(f"{label} missing required fields: {', '.join(missing)}")


@dataclass(slots=True)
class SourceWatermark:
    source_id: str
    cursor: str | None = None
    last_item_id: str | None = None
    last_seen_at: str | None = None
    last_success_at: str | None = None
    last_error: str | None = None
    status: str = "pending"
    last_attempt_at: str | None = None
    item_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _primitive(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SourceWatermark":
        _require(payload, ("source_id",), "SourceWatermark")
        return cls(**{key: payload[key] for key in cls.__dataclass_fields__ if key in payload})


@dataclass(slots=True)
class EvidenceUnit:
    evidence_id: str
    industry_id: str
    subject: str
    action: str
    object: str
    value: str
    unit: str
    evidence_class: EvidenceClass
    source_tier: SourceTier
    source_id: str
    source_family: str
    published_at: str
    first_seen_at: str
    available_at: str
    excerpt: str
    playbook_version: str
    conflict_group_id: str | None = None
    direction: str = "unknown"
    comparison_basis: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _primitive(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EvidenceUnit":
        required = tuple(
            name
            for name in (
                "evidence_id", "industry_id", "subject", "action", "object", "value", "unit",
                "evidence_class", "source_tier", "source_id", "source_family", "published_at",
                "first_seen_at", "available_at", "excerpt", "playbook_version",
            )
        )
        _require(payload, required, "EvidenceUnit")
        values = dict(payload)
        values["evidence_class"] = EvidenceClass(values["evidence_class"])
        values["source_tier"] = SourceTier(values["source_tier"])
        return cls(**{key: values.get(key) for key in cls.__dataclass_fields__})


@dataclass(slots=True)
class CanonicalEvent:
    event_id: str
    industry_id: str
    fingerprint: str
    event_type: str
    source_family_ids: list[str]
    evidence_ids: list[str]
    novelty: str
    occurred_at: str
    available_at: str
    playbook_version: str
    supersedes_event_id: str | None = None
    revision: int = 1

    def to_dict(self) -> dict[str, Any]:
        return _primitive(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CanonicalEvent":
        _require(
            payload,
            ("event_id", "industry_id", "fingerprint", "event_type", "source_family_ids", "evidence_ids", "novelty", "occurred_at", "available_at", "playbook_version"),
            "CanonicalEvent",
        )
        return cls(**{key: payload.get(key) for key in cls.__dataclass_fields__})


@dataclass(slots=True)
class Claim:
    claim_id: str
    industry_id: str
    statement: str
    supporting_evidence_ids: list[str]
    counter_evidence_ids: list[str]
    invalidators: list[str]
    next_verification_id: str | None
    playbook_version: str
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _primitive(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Claim":
        _require(
            payload,
            ("claim_id", "industry_id", "statement", "supporting_evidence_ids", "counter_evidence_ids", "invalidators", "next_verification_id", "playbook_version"),
            "Claim",
        )
        return cls(**{key: payload.get(key) for key in cls.__dataclass_fields__})


@dataclass(slots=True)
class OpportunitySnapshot:
    snapshot_id: str
    industry_id: str
    evaluation_as_of: str
    config_version: str
    opportunity_stage: OpportunityStage
    theme_state: str
    evidence_ids: list[str]
    counter_evidence_ids: list[str]
    pending_verification_ids: list[str]
    scores: dict[str, float]
    change_reason: str
    notification_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _primitive(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "OpportunitySnapshot":
        _require(
            payload,
            ("snapshot_id", "industry_id", "evaluation_as_of", "config_version", "opportunity_stage", "theme_state", "evidence_ids", "counter_evidence_ids", "pending_verification_ids", "scores", "change_reason"),
            "OpportunitySnapshot",
        )
        values = dict(payload)
        values["opportunity_stage"] = OpportunityStage(values["opportunity_stage"])
        return cls(**{key: values.get(key) for key in cls.__dataclass_fields__})

@dataclass(slots=True)
class IndustryPlaybookDraft:
    input_industry_name: str
    industry_id: str
    generated_at: str
    model: str
    prompt_version: str
    draft_payload: dict[str, Any] | None
    research_gaps: list[str]
    generation_status: str = "generated"
    dry_run: bool = False
    gate_status: str = "not_checked"
    gate_errors: list[str] | None = None
    draft_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustryPlaybookDraft":
        required = ("input_industry_name", "industry_id", "generated_at", "model", "prompt_version", "draft_payload", "research_gaps")
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"IndustryPlaybookDraft missing required fields: {', '.join(missing)}")
        return cls(**{key: payload.get(key) for key in cls.__dataclass_fields__})

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat()
