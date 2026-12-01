from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from themeflow.schemas import Evidence, StateTransition, Theme, ThemeState
from themeflow.second_wave.decision import SecondWaveDecision, SecondWaveDecisionEngine


class LifecycleEngine:
    def __init__(self, second_wave_params: dict | None = None, second_wave_profile_source: str = "legacy_lifecycle") -> None:
        self.second_wave_engine = SecondWaveDecisionEngine(second_wave_params, profile_source=second_wave_profile_source)
        self.second_wave_decisions: dict[str, SecondWaveDecision] = {}

    def evaluate(self, theme: Theme, evidence: list[Evidence], market_attention: dict | None = None) -> StateTransition:
        market_attention = market_attention or {}
        target = theme.state
        confidence = 0.5
        trigger = "no_change"
        if theme.state in {ThemeState.SEEDLING, ThemeState.WATCHING} and self._can_ignite(theme, evidence, market_attention):
            target = ThemeState.IGNITION
            confidence = 0.78
            trigger = "funds_confirmed"
        elif theme.state is ThemeState.DORMANT:
            decision = self._second_wave_decision(theme, evidence, market_attention)
            if decision.classification == "resurrection":
                target = ThemeState.RESURRECTION
                confidence = 0.82
                trigger = "resurrection_confirmed"
            elif decision.classification == "fake_rebound":
                target = ThemeState.FAKE_REBOUND
                confidence = 0.68
                trigger = "catalyst_without_funds"
        elif theme.state in {ThemeState.IGNITION, ThemeState.RESURRECTION} and self._has_support(evidence, ThemeState.MAIN_WAVE):
            target = ThemeState.MAIN_WAVE
            confidence = 0.8
            trigger = "main_wave_confirmed"
        elif theme.state in {ThemeState.IGNITION, ThemeState.RESURRECTION} and self._has_support(evidence, ThemeState.DIVERGENCE):
            target = ThemeState.DIVERGENCE
            confidence = 0.72
            trigger = "divergence_detected"
        elif theme.state in {ThemeState.IGNITION, ThemeState.RESURRECTION} and self._has_support(evidence, ThemeState.FADING):
            target = ThemeState.FADING
            confidence = 0.74
            trigger = "ignition_failed"
        elif theme.state in {ThemeState.MAIN_WAVE, ThemeState.ACCELERATION} and self._has_support(evidence, ThemeState.CROWDED):
            target = ThemeState.CROWDED
            confidence = 0.7
            trigger = "crowding_detected"
        elif theme.state in {ThemeState.MAIN_WAVE, ThemeState.ACCELERATION, ThemeState.CROWDED} and self._has_support(evidence, ThemeState.DIVERGENCE):
            target = ThemeState.DIVERGENCE
            confidence = 0.72
            trigger = "divergence_detected"
        elif theme.state in {ThemeState.MAIN_WAVE, ThemeState.ACCELERATION, ThemeState.CROWDED, ThemeState.DIVERGENCE} and self._has_support(evidence, ThemeState.FADING):
            target = ThemeState.FADING
            confidence = 0.74
            trigger = "leader_breakdown"
        elif theme.state in {ThemeState.FADING, ThemeState.FAKE_REBOUND} and self._has_support(evidence, ThemeState.DORMANT):
            target = ThemeState.DORMANT
            confidence = 0.7
            trigger = "cooled_to_dormant"
        evidence_ids = [ev.evidence_id for ev in evidence if ev.supports_state is target]
        counter_ids = [ev.evidence_id for ev in evidence if ev.opposes_state is target]
        return StateTransition(
            transition_id=f"tr_{uuid4().hex}",
            theme_id=theme.theme_id,
            from_state=theme.state,
            to_state=target,
            triggered_at=datetime.now(timezone.utc),
            trigger_type=trigger,
            confidence=confidence,
            evidence_ids=evidence_ids,
            counter_evidence_ids=counter_ids,
            expected_horizon="T+5_to_T+10" if target is ThemeState.RESURRECTION else "T+3_to_T+5",
            failure_condition=["资金确认信号消失", "题材扩散率回落"],
        )

    def _can_ignite(self, theme: Theme, evidence: list[Evidence], market_attention: dict) -> bool:
        if theme.name in set(market_attention.get("blocked_themes", [])):
            return False
        available = {ev.evidence_type for ev in evidence if ev.supports_state is ThemeState.IGNITION}
        has_news = "news" in available
        has_leader = "leader" in available
        has_fast_reaction = bool(available.intersection({"relative_strength", "event_reaction", "intraday_capital"}))
        has_breadth = bool(available.intersection({"breadth", "breadth_delta"}))
        return has_news and has_leader and has_fast_reaction and has_breadth

    def _can_resurrect(self, theme: Theme, evidence: list[Evidence], market_attention: dict) -> bool:
        return self._second_wave_decision(theme, evidence, market_attention).passed

    def _second_wave_decision(self, theme: Theme, evidence: list[Evidence], market_attention: dict) -> SecondWaveDecision:
        decision = self.second_wave_engine.evaluate(theme, evidence, market_attention)
        self.second_wave_decisions[theme.theme_id] = decision
        return decision

    @staticmethod
    def _can_mark_fake_rebound(evidence: list[Evidence]) -> bool:
        available = {ev.evidence_type for ev in evidence if ev.supports_state is ThemeState.FAKE_REBOUND}
        return "news" in available and bool(available.intersection({"weak_price", "weak_funds", "weak_breadth"}))

    @staticmethod
    def _has_support(evidence: list[Evidence], state: ThemeState) -> bool:
        return any(ev.supports_state is state for ev in evidence)

    @staticmethod
    def _competition_released(evidence: list[Evidence]) -> bool:
        for item in evidence:
            if item.evidence_type != "competition" or item.supports_state is not ThemeState.RESURRECTION:
                continue
            if not isinstance(item.value, dict):
                return True
            if item.value.get("released") is False:
                return False
            return True
        return False

    @staticmethod
    def _effective_enough(evidence: list[Evidence]) -> bool:
        for item in evidence:
            if item.evidence_type != "effectiveness" or item.supports_state is not ThemeState.RESURRECTION:
                continue
            if not isinstance(item.value, dict):
                return False
            score = float(item.value.get("effective_score") or 0.0)
            hit_rate = float(item.value.get("historical_hit_rate") or 0.0)
            return score >= 0.65 and hit_rate >= 0.5
        return False

    @staticmethod
    def _chips_cooled(evidence: list[Evidence]) -> bool:
        for item in evidence:
            if item.evidence_type != "chip_cooling" or item.supports_state is not ThemeState.RESURRECTION:
                continue
            if not isinstance(item.value, dict):
                return False
            return float(item.value.get("chip_cooling_score") or 0.0) >= 0.5
        return False
