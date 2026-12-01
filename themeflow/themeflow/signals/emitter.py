from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from themeflow.schemas import Signal, ThemeState


class SignalEmitter:
    def emit(
        self,
        theme_id: str,
        signal_type: str,
        priority: str,
        from_state: ThemeState,
        to_state: ThemeState,
        evidence_ids: list[str],
        counter_evidence_ids: list[str],
        why_now: str,
        failure_condition: list[str],
        leader_pool: list[str] | None = None,
        sector_equal_pool: list[str] | None = None,
        direction: str = "long",
        confidence: float = 0.0,
        effective_score: float = 0.0,
        similar_past: list[str] | None = None,
        best_horizon: str = "",
        historical_hit_rate: float = 0.0,
        ranking_features: dict[str, Any] | None = None,
    ) -> Signal:
        now = datetime.now(timezone.utc)
        return Signal(
            signal_id=f"sig_{uuid4().hex}",
            theme_id=theme_id,
            signal_type=signal_type,
            priority=priority,
            from_state=from_state,
            to_state=to_state,
            triggered_at=now,
            expires_at=now + timedelta(days=7 if priority in {"P0", "P1"} else 3),
            leader_pool=leader_pool or [],
            sector_equal_pool=sector_equal_pool or [],
            evidence_ids=evidence_ids,
            counter_evidence_ids=counter_evidence_ids,
            direction=direction,
            confidence=confidence,
            effective_score=effective_score,
            similar_past=similar_past or [],
            best_horizon=best_horizon,
            historical_hit_rate=historical_hit_rate,
            ranking_features=ranking_features or {},
            why_now=why_now,
            failure_condition=failure_condition,
        )
