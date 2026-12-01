from __future__ import annotations

from dataclasses import dataclass, field, is_dataclass, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class ThemeState(str, Enum):
    UNKNOWN = "unknown"
    NOISE = "noise"
    SEEDLING = "seedling"
    WATCHING = "watching"
    IGNITION = "ignition"
    MAIN_WAVE = "main_wave"
    ACCELERATION = "acceleration"
    CROWDED = "crowded"
    DIVERGENCE = "divergence"
    FADING = "fading"
    DORMANT = "dormant"
    RESURRECTION = "resurrection"
    FAKE_REBOUND = "fake_rebound"
    INVALIDATED = "invalidated"
    ARCHIVED = "archived"


@dataclass(slots=True)
class Message:
    message_id: str
    source: str
    source_msg_id: str
    published_at: str
    text: str
    title: str = ""
    link: str = ""
    text_hash: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)


def _serialize(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if is_dataclass(value):
        return {k: _serialize(v) for k, v in asdict(value).items()}
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    return value


@dataclass(slots=True)
class Serializable:
    def to_dict(self) -> dict[str, Any]:
        return {k: _serialize(v) for k, v in asdict(self).items()}


@dataclass(slots=True)
class Thesis(Serializable):
    thesis_id: str
    theme_id: str
    logic_chain: str
    key_assumptions: list[str] = field(default_factory=list)
    beneficiary_chain: list[str] = field(default_factory=list)
    risk_chain: list[str] = field(default_factory=list)
    invalid_conditions: list[str] = field(default_factory=list)
    expected_transmission_lag: int = 1
    historical_analogues: list[str] = field(default_factory=list)
    last_verified_at: datetime | None = None


@dataclass(slots=True)
class ResurrectionProfile(Serializable):
    theme_id: str
    previous_wave_start: str = ""
    current_wave_start: str = ""
    first_wave_duration: int = 0
    drawdown_after_peak: float = 0.0
    dormancy_days: int = 0
    previous_blocker_theme: str = ""
    current_blocker_strength: float = 0.0
    chip_cooling_score: float = 0.0
    memory_recognition_score: float = 0.0


@dataclass(slots=True)
class Theme(Serializable):
    theme_id: str
    name: str
    aliases: list[str] = field(default_factory=list)
    concepts: list[str] = field(default_factory=list)
    industries: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)
    theme_type: str = "unknown"
    thesis: str = ""
    state: ThemeState = ThemeState.UNKNOWN
    state_since: datetime | None = None
    core_pool: list[str] = field(default_factory=list)
    watch_pool: list[str] = field(default_factory=list)
    leader_pool: list[str] = field(default_factory=list)
    beneficiary_pool: list[str] = field(default_factory=list)
    risk_pool: list[str] = field(default_factory=list)
    last_catalyst_at: datetime | None = None
    last_active_at: datetime | None = None
    dormancy_days: int = 0
    attention_score: float = 0.0
    crowding_score: float = 0.0
    resurrection_score: float = 0.0


@dataclass(slots=True)
class Evidence(Serializable):
    evidence_id: str
    theme_id: str
    timestamp: datetime
    evidence_type: str
    claim: str
    value: Any = None
    weight: float = 1.0
    supports_state: ThemeState | None = None
    opposes_state: ThemeState | None = None
    confidence: float = 1.0
    source_ref: str = ""


@dataclass(slots=True)
class StateTransition(Serializable):
    transition_id: str
    theme_id: str
    from_state: ThemeState
    to_state: ThemeState
    triggered_at: datetime
    trigger_type: str
    confidence: float
    evidence_ids: list[str] = field(default_factory=list)
    counter_evidence_ids: list[str] = field(default_factory=list)
    expected_horizon: str = ""
    failure_condition: list[str] = field(default_factory=list)
    signal_id: str | None = None


@dataclass(slots=True)
class Signal(Serializable):
    signal_id: str
    theme_id: str
    signal_type: str
    priority: str
    from_state: ThemeState
    to_state: ThemeState
    triggered_at: datetime
    expected_horizon: str = "T+5_to_T+10"
    leader_pool: list[str] = field(default_factory=list)
    sector_equal_pool: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    counter_evidence_ids: list[str] = field(default_factory=list)
    human_decision_id: str | None = None
    direction: str = "long"
    confidence: float = 0.0
    effective_score: float = 0.0
    expires_at: datetime | None = None
    similar_past: list[str] = field(default_factory=list)
    best_horizon: str = ""
    historical_hit_rate: float = 0.0
    ranking_score: float = 0.0
    ranking_features: dict[str, Any] = field(default_factory=dict)
    display_name: str = ""
    evidence_details: list[dict[str, Any]] = field(default_factory=list)
    original_priority: str = ""
    decision_notes: list[str] = field(default_factory=list)
    why_now: str = ""
    failure_condition: list[str] = field(default_factory=list)
    not_trade_if: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.original_priority:
            self.original_priority = self.priority
        if self.priority in {"P0", "P1", "P2"}:
            if not self.why_now:
                raise ValueError("P0/P1/P2 signals require why_now")
            if not self.failure_condition:
                raise ValueError("P0/P1/P2 signals require failure_condition")


@dataclass(slots=True)
class AttentionSnapshot(Serializable):
    snapshot_id: str
    timestamp: datetime
    market_attention_state: str
    leading_themes: list[str] = field(default_factory=list)
    fading_themes: list[str] = field(default_factory=list)
    crowded_themes: list[str] = field(default_factory=list)
    rotation_candidates: list[str] = field(default_factory=list)
    rotation_candidate_details: list[dict[str, Any]] = field(default_factory=list)
    blocked_themes: list[str] = field(default_factory=list)
    released_themes: list[str] = field(default_factory=list)
    vacuum_score: float = 0.0
    risk_appetite: float = 0.0
    theme_capital_distribution: dict[str, float] = field(default_factory=dict)
    strongest_theme: str = ""
    theme_rank: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class LimitUpStructure(Serializable):
    date: str
    limit_up_codes: list[str] = field(default_factory=list)
    board_height_by_code: dict[str, int] = field(default_factory=dict)
    board_distribution: dict[int, int] = field(default_factory=dict)
    sealed_codes: list[str] = field(default_factory=list)
    exploded_codes: list[str] = field(default_factory=list)
    limit_down_codes: list[str] = field(default_factory=list)
    turnover_total: float = 0.0
    tradable_count: int = 0
    data_quality: str = "missing"
    missing_reason: str | None = None
    source_path: str | None = None
    source_fingerprint: str | None = None
    as_of: str | None = None
    is_proxy: bool = True

    @property
    def limit_up_count(self) -> int:
        return len(self.limit_up_codes)

    @property
    def board_height(self) -> int:
        return max(self.board_height_by_code.values(), default=0)

    @property
    def sealed_count(self) -> int:
        return len(self.sealed_codes)

    @property
    def exploded_count(self) -> int:
        return len(self.exploded_codes)

    @property
    def limit_down_count(self) -> int:
        return len(self.limit_down_codes)


@dataclass(slots=True)
class SentimentCycle(Serializable):
    date: str
    phase: str = "insufficient"
    score: float = 0.0
    limit_up_rate: float = 0.0
    explode_rate: float = 0.0
    board_premium: float = 0.0
    money_effect: float = 0.0
    trend: str = "stable"
    data_quality: str = "insufficient"
    missing_reason: str | None = None
    source_fingerprint: str | None = None
    as_of: str | None = None
    is_proxy: bool = True


@dataclass(slots=True)
class HumanDecision(Serializable):
    decision_id: str
    timestamp: datetime
    operator: str
    theme_id: str
    signal_id: str | None
    action: str
    reason: str
    confidence: float = 1.0
    size_hint: str = ""
    override_fields: dict[str, Any] = field(default_factory=dict)
    linked_evidence_ids: list[str] = field(default_factory=list)
    post_review_required: bool = True


@dataclass(slots=True)
class Outcome(Serializable):
    outcome_id: str
    signal_id: str
    theme_id: str
    horizon: str
    sector_equal_return: float
    leader_equal_return: float
    benchmark_return: float
    excess_return_sector: float
    excess_return_leader: float
    max_drawdown: float = 0.0
    hit: bool = False
    failure_reason: str = ""
    review_notes: str = ""
    data_status: str = "complete"
    entry_date: str = ""
    exit_date: str = ""
    sector_coverage: float = 1.0
    leader_coverage: float = 1.0
    sector_valid_count: int = 0
    sector_total_count: int = 0
    leader_valid_count: int = 0
    leader_total_count: int = 0
