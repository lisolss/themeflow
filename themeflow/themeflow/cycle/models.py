from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from themeflow.opportunity.models import OpportunityStage


class CycleStage(str, Enum):
    """Seven-stage reversible industry expectation cycle."""

    BOTTOM_CLEARANCE = "bottom_clearance"
    EARLY_INFLECTION = "early_inflection"
    EXPECTATION_EXPANSION = "expectation_expansion"
    TREND_SUSTAINING = "trend_sustaining"
    TREND_COOLING = "trend_cooling"
    EXPECTATION_PRICED_IN = "expectation_priced_in"
    FALSIFIED = "falsified"


class ExpectationRung(str, Enum):
    """Four-rung expectation verification ladder."""

    L0_NONE = "L0_none"
    L1_NARRATIVE_POLICY = "L1_narrative_policy"
    L2_CHANNEL_PRICE = "L2_channel_price"
    L3_ORDER_FORECAST = "L3_order_forecast"
    L4_EARNINGS_REALIZED = "L4_earnings_realized"


class CycleArchetype(str, Enum):
    """Industry cycle archetype separating mean-reversion vs secular penetration."""

    CYCLICAL = "cyclical"
    SECULAR = "secular"
    DEFENSIVE = "defensive"


CYCLE_STAGE_LABELS: dict[str, str] = {
    # V4 D5: display names only; internal enum values unchanged for compatibility
    CycleStage.BOTTOM_CLEARANCE.value: "观察池",
    CycleStage.EARLY_INFLECTION.value: "反转预期",
    CycleStage.EXPECTATION_EXPANSION.value: "反转确认",
    CycleStage.TREND_SUSTAINING.value: "景气延续",
    CycleStage.TREND_COOLING.value: "休整",
    CycleStage.EXPECTATION_PRICED_IN.value: "过热预警",
    CycleStage.FALSIFIED.value: "已剔除(冷却中)",
}

EXPECTATION_RUNG_LABELS: dict[str, str] = {
    ExpectationRung.L0_NONE.value: "L0 无明确边际",
    ExpectationRung.L1_NARRATIVE_POLICY.value: "L1 政策/供给/叙事破冰",
    ExpectationRung.L2_CHANNEL_PRICE.value: "L2 价格/排产/研报验证",
    ExpectationRung.L3_ORDER_FORECAST.value: "L3 订单/CapEx/预告印证",
    ExpectationRung.L4_EARNINGS_REALIZED.value: "L4 F10业绩全面兑现",
}

_CYCLE_TO_OPPORTUNITY: dict[CycleStage, OpportunityStage] = {
    CycleStage.BOTTOM_CLEARANCE: OpportunityStage.BASELINE,
    CycleStage.EARLY_INFLECTION: OpportunityStage.THESIS_CANDIDATE,
    CycleStage.EXPECTATION_EXPANSION: OpportunityStage.FUNDAMENTALLY_VALIDATED,
    CycleStage.TREND_SUSTAINING: OpportunityStage.MARKET_CONFIRMED,
    CycleStage.TREND_COOLING: OpportunityStage.ACCUMULATING_EVIDENCE,
    CycleStage.EXPECTATION_PRICED_IN: OpportunityStage.CROWDED,
    CycleStage.FALSIFIED: OpportunityStage.INVALIDATED,
}


def cycle_to_opportunity_stage(stage: CycleStage | str) -> OpportunityStage:
    """Map CycleStage onto legacy OpportunityStage for downstream compatibility."""
    resolved = stage if isinstance(stage, CycleStage) else CycleStage(str(stage))
    return _CYCLE_TO_OPPORTUNITY[resolved]


@dataclass(slots=True)
class TrackDefinition:
    """Normalized L1/L2 track definition."""

    name: str
    codes: list[str]
    archetype: CycleArchetype
    is_watched: bool = False
    industry_id: str = ""
    priority_leader_codes: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    source_kind: str = "industry"
    # V4 D7: always-included core constituents (e.g. Playbook companies) and an optional
    # cap on total constituents, applied per-day by lagged float market cap.
    core_codes: list[str] = field(default_factory=list)
    max_codes: int = 0
    # V4.1 Leader Purity Engine metadata (optional, backward-compatible defaults)
    has_purity_model: bool = False
    excluded_codes: list[str] = field(default_factory=list)
    purity_scores: dict[str, float] = field(default_factory=dict)
    csi_weights: dict[str, float] = field(default_factory=dict)
    zygc_ratios: dict[str, float] = field(default_factory=dict)
    purity_tags: dict[str, str] = field(default_factory=dict)
    playbook_drift: list[dict[str, Any]] = field(default_factory=list)
    raw_pool_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["archetype"] = self.archetype.value
        return payload


@dataclass(slots=True)
class TrackStateRecord:
    """Persisted state machine tracking record for a single track."""

    name: str
    stage: CycleStage = CycleStage.BOTTOM_CLEARANCE
    weeks_in_stage: int = 0
    stage_anchor_low: float | None = None
    leader_anchor_low: float | None = None
    early_triggered_at: str | None = None
    last_eval_week: str | None = None
    last_eval_date: str | None = None
    falsification_reason: str | None = None
    prev_stage: CycleStage | None = None
    memo: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stage": self.stage.value,
            "weeks_in_stage": self.weeks_in_stage,
            "stage_anchor_low": self.stage_anchor_low,
            "leader_anchor_low": self.leader_anchor_low,
            "early_triggered_at": self.early_triggered_at,
            "last_eval_week": self.last_eval_week,
            "last_eval_date": self.last_eval_date,
            "falsification_reason": self.falsification_reason,
            "prev_stage": self.prev_stage.value if self.prev_stage else None,
            "memo": self.memo,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TrackStateRecord":
        prev_raw = payload.get("prev_stage")
        return cls(
            name=str(payload.get("name") or ""),
            stage=CycleStage(str(payload.get("stage") or CycleStage.BOTTOM_CLEARANCE.value)),
            weeks_in_stage=int(payload.get("weeks_in_stage") or 0),
            stage_anchor_low=float(payload["stage_anchor_low"]) if payload.get("stage_anchor_low") is not None else None,
            leader_anchor_low=float(payload["leader_anchor_low"]) if payload.get("leader_anchor_low") is not None else None,
            early_triggered_at=payload.get("early_triggered_at"),
            last_eval_week=payload.get("last_eval_week"),
            last_eval_date=payload.get("last_eval_date"),
            falsification_reason=payload.get("falsification_reason"),
            prev_stage=CycleStage(str(prev_raw)) if prev_raw else None,
            memo=dict(payload.get("memo") or {}) if isinstance(payload.get("memo"), dict) else {},
        )
