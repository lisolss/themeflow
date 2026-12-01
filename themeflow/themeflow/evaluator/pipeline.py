from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from themeflow.lifecycle.engine import LifecycleEngine
from themeflow.evaluator.naming import subtheme_signature as build_subtheme_signature
from themeflow.evaluator.naming import theme_display_name
from themeflow.schemas import Evidence, Signal, StateTransition, Theme, ThemeState
from themeflow.signals.emitter import SignalEmitter
from themeflow.signals.ranker import SignalRanker


@dataclass(slots=True)
class EvaluationResult:
    transitions: list[StateTransition] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    signal_candidates: list[dict[str, Any]] = field(default_factory=list)
    theme_diagnostics: list[dict[str, Any]] = field(default_factory=list)
    signal_diagnostics: dict[str, Any] = field(default_factory=dict)


class EvaluationPipeline:
    def __init__(self, second_wave_params: dict[str, Any] | None = None, second_wave_profile_source: str = "legacy_lifecycle") -> None:
        self.engine = LifecycleEngine(second_wave_params, second_wave_profile_source=second_wave_profile_source)
        self.emitter = SignalEmitter()
        self.ranker = SignalRanker()

    def evaluate(self, themes: list[Theme], evidence_by_theme: dict[str, list[Evidence]], market_attention: dict) -> EvaluationResult:
        result = EvaluationResult()
        emitted_signal_keys: dict[tuple, str] = {}
        rotation_by_name = _rotation_candidates_by_name(market_attention)
        for theme in themes:
            evidence = evidence_by_theme.get(theme.theme_id, [])
            transition = self.engine.evaluate(theme, evidence, market_attention)
            result.transitions.append(transition)
            second_wave_decision = self.engine.second_wave_decisions.get(theme.theme_id)
            result.theme_diagnostics.append(_theme_diagnostic(theme, evidence, market_attention, transition, second_wave_decision.to_dict() if second_wave_decision else None))
            if transition.to_state is transition.from_state:
                rotation_signal = self._signal_for_rotation_watch(theme, evidence, market_attention, rotation_by_name.get(theme.name))
                if rotation_signal:
                    _attach_signal_context(rotation_signal, theme, evidence)
                    result.signals.append(rotation_signal)
                continue
            signal = self._signal_for_transition(transition, theme, evidence, market_attention)
            if signal:
                subtheme_signature = _subtheme_signature(theme)
                key = (theme.name, subtheme_signature, signal.signal_type, signal.to_state.value)
                _attach_signal_context(signal, theme, evidence)
                candidate = _signal_candidate_payload(signal, theme, transition, key, subtheme_signature, evidence)
                if key in emitted_signal_keys:
                    candidate["deduped"] = True
                    candidate["emitted"] = False
                    candidate["dedupe_reason"] = "same_theme_subtheme_signal_state"
                    candidate["dedupe_representative_theme_id"] = emitted_signal_keys[key]
                    result.signal_candidates.append(candidate)
                    continue
                emitted_signal_keys[key] = theme.theme_id
                candidate["emitted"] = True
                result.signal_candidates.append(candidate)
                result.signals.append(signal)
        result.signals = self.ranker.rank(result.signals, {theme.theme_id: theme.name for theme in themes})
        result.signal_diagnostics = _signal_diagnostics(result, len(themes))
        return result

    def _signal_for_transition(self, transition: StateTransition, theme: Theme, evidence: list[Evidence], market_attention: dict) -> Signal | None:
        ranking = _ranking_inputs(transition, theme, evidence, market_attention)
        second_wave_decision = self.engine.second_wave_decisions.get(theme.theme_id)
        if second_wave_decision:
            ranking["features"]["second_wave_decision"] = second_wave_decision.to_dict()
            ranking["features"]["second_wave_profile_source"] = second_wave_decision.profile_source
            ranking["features"]["second_wave_params_hash"] = second_wave_decision.params_hash
        if transition.to_state is ThemeState.IGNITION:
            return self.emitter.emit(
                theme.theme_id,
                "BUY",
                "P1",
                transition.from_state,
                transition.to_state,
                transition.evidence_ids,
                transition.counter_evidence_ids,
                why_now="题材催化、龙头、相对强度和扩散率同时确认，进入启动状态。",
                failure_condition=transition.failure_condition,
                leader_pool=theme.leader_pool,
                sector_equal_pool=theme.core_pool,
                confidence=transition.confidence,
                effective_score=ranking["effective_score"],
                similar_past=ranking["similar_past"],
                best_horizon=ranking["best_horizon"],
                historical_hit_rate=ranking["historical_hit_rate"],
                ranking_features=ranking["features"],
            )
        if transition.to_state is ThemeState.MAIN_WAVE:
            return self.emitter.emit(
                theme.theme_id,
                "BUY",
                "P1",
                transition.from_state,
                transition.to_state,
                transition.evidence_ids,
                transition.counter_evidence_ids,
                why_now="题材启动后龙头强度与板块扩散度持续扩大，确认进入主升阶段。",
                failure_condition=transition.failure_condition,
                leader_pool=theme.leader_pool,
                sector_equal_pool=theme.core_pool,
                confidence=transition.confidence,
                effective_score=ranking["effective_score"],
                similar_past=ranking["similar_past"],
                best_horizon=ranking["best_horizon"],
                historical_hit_rate=ranking["historical_hit_rate"],
                ranking_features=ranking["features"],
            )
        if transition.to_state is ThemeState.RESURRECTION:
            signal_type, priority = _second_wave_signal_type_and_priority(second_wave_decision)
            return self.emitter.emit(
                theme.theme_id,
                signal_type,
                priority,
                transition.from_state,
                transition.to_state,
                transition.evidence_ids,
                transition.counter_evidence_ids,
                why_now="沉寂题材出现新催化，资金回流，前期卡位压力释放，进入复活状态。",
                failure_condition=transition.failure_condition,
                leader_pool=theme.leader_pool,
                sector_equal_pool=theme.core_pool,
                confidence=transition.confidence,
                effective_score=ranking["effective_score"],
                similar_past=ranking["similar_past"],
                best_horizon=ranking["best_horizon"],
                historical_hit_rate=ranking["historical_hit_rate"],
                ranking_features=ranking["features"],
            )
        if transition.to_state in {ThemeState.CROWDED, ThemeState.DIVERGENCE, ThemeState.FADING}:
            return self.emitter.emit(
                theme.theme_id,
                "EXIT" if transition.to_state is ThemeState.FADING else "REDUCE",
                "P2",
                transition.from_state,
                transition.to_state,
                transition.evidence_ids,
                transition.counter_evidence_ids,
                why_now="题材反馈转弱或拥挤度上升，风险收益比下降。",
                failure_condition=transition.failure_condition,
                leader_pool=theme.leader_pool,
                sector_equal_pool=theme.core_pool,
                confidence=transition.confidence,
                effective_score=ranking["effective_score"],
                ranking_features=ranking["features"],
            )
        if transition.to_state is ThemeState.FAKE_REBOUND:
            return self.emitter.emit(
                theme.theme_id,
                "WATCH",
                "P4",
                transition.from_state,
                transition.to_state,
                transition.evidence_ids,
                transition.counter_evidence_ids,
                why_now="旧逻辑被重新提及但缺少资金、龙头或扩散确认，先纳入观察过滤。",
                failure_condition=transition.failure_condition,
                leader_pool=theme.leader_pool,
                sector_equal_pool=theme.core_pool,
                confidence=transition.confidence,
                effective_score=ranking["effective_score"],
                ranking_features=ranking["features"],
            )
        return None

    def _signal_for_rotation_watch(
        self,
        theme: Theme,
        evidence: list[Evidence],
        market_attention: dict,
        rotation_detail: dict[str, Any] | None,
    ) -> Signal | None:
        if not rotation_detail or str(rotation_detail.get("stage") or "") != "rotation_watch":
            return None
        transition = StateTransition(
            transition_id="rotation_watch",
            theme_id=theme.theme_id,
            from_state=theme.state,
            to_state=theme.state,
            triggered_at=evidence[0].timestamp if evidence else datetime.now(timezone.utc),
            trigger_type="rotation_watch",
            confidence=float(rotation_detail.get("confidence") or 0.5),
            evidence_ids=[item.evidence_id for item in evidence],
            counter_evidence_ids=[],
            expected_horizon="T+1_to_T+3",
            failure_condition=["次日扩散率回落", "主线重新吸金", "候选题材成交额确认消失"],
        )
        ranking = _ranking_inputs(transition, theme, evidence, market_attention)
        ranking["features"]["rotation_watch"] = True
        ranking["features"]["rotation_score"] = float(rotation_detail.get("score") or 0.0)
        ranking["features"]["rotation_main_theme"] = str(rotation_detail.get("main_theme") or "")
        return self.emitter.emit(
            theme.theme_id,
            "WATCH",
            "P4",
            theme.state,
            theme.state,
            transition.evidence_ids,
            [],
            why_now="主线退潮时出现支线相对收益、扩散率和成交确认，进入轮动观察；尚未形成买入信号。",
            failure_condition=transition.failure_condition,
            leader_pool=theme.leader_pool,
            sector_equal_pool=theme.core_pool,
            confidence=transition.confidence,
            effective_score=ranking["effective_score"],
            similar_past=ranking["similar_past"],
            best_horizon=ranking["best_horizon"],
            historical_hit_rate=ranking["historical_hit_rate"],
            ranking_features=ranking["features"],
        )


def _ranking_inputs(transition: StateTransition, theme: Theme, evidence: list[Evidence], market_attention: dict) -> dict:
    effectiveness = _effectiveness(evidence)
    chip_cooling = _evidence_number(evidence, "chip_cooling", "chip_cooling_score")
    event_reaction = _evidence_number(evidence, "event_reaction", "avg_abnormal_return")
    breadth = max(
        _evidence_number(evidence, "breadth", "breadth"),
        _evidence_number(evidence, "breadth_delta", "breadth"),
    )
    attention_release = 1.0 if theme.name in set(market_attention.get("released_themes") or []) else 0.0
    pre_runup_risk = _evidence_number(evidence, "event_reaction", "max_pre_runup")
    features = {
        "leader_rs": _best_leader_rs(evidence),
        "breadth": breadth,
        "event_reaction": event_reaction,
        "attention_release": attention_release,
        "catalyst_freshness": min(1.0, _evidence_number(evidence, "news", "count") / 3.0),
        "amount_confirmation": _best_amount_confirmation(evidence),
        "capital_intensity": _evidence_number(evidence, "intraday_capital", "capital_intensity"),
        "chip_cooling": chip_cooling,
        "historical_hit_rate": effectiveness["historical_hit_rate"],
        "pre_runup_risk": pre_runup_risk,
        "blocked": theme.name in set(market_attention.get("blocked_themes") or []),
        "crowding": _evidence_number(evidence, "crowding", "crowding"),
    }
    features["second_wave_score"] = _second_wave_score(features, effectiveness)
    return {
        "features": features,
        "effective_score": effectiveness["effective_score"],
        "similar_past": effectiveness["similar_past"],
        "best_horizon": effectiveness["best_horizon"] or transition.expected_horizon,
        "historical_hit_rate": effectiveness["historical_hit_rate"],
    }


def _second_wave_signal_type_and_priority(second_wave_decision: Any) -> tuple[str, str]:
    hint = str(getattr(second_wave_decision, "priority_hint", "") or "P4").upper()
    if hint == "P0":
        return "STRONG_BUY", "P0"
    if hint in {"P1", "P2"}:
        return "BUY", hint
    return "WATCH", "P4"


def _effectiveness(evidence: list[Evidence]) -> dict:
    for item in evidence:
        if item.evidence_type == "effectiveness" and isinstance(item.value, dict):
            return {
                "effective_score": float(item.value.get("effective_score") or 0.0),
                "similar_past": list(item.value.get("similar_past") or []),
                "best_horizon": str(item.value.get("best_horizon") or ""),
                "historical_hit_rate": float(item.value.get("historical_hit_rate") or 0.0),
            }
    return {"effective_score": 0.45, "similar_past": [], "best_horizon": "", "historical_hit_rate": 0.0}


def _second_wave_score(features: dict, effectiveness: dict) -> float:
    score = (
        float(effectiveness.get("effective_score") or 0.0) * 0.25
        + float(features.get("chip_cooling") or 0.0) * 0.20
        + min(1.0, max(0.0, float(features.get("event_reaction") or 0.0) / 0.10)) * 0.25
        + float(features.get("breadth") or 0.0) * 0.15
        + float(features.get("attention_release") or 0.0) * 0.10
        - min(1.0, max(0.0, float(features.get("pre_runup_risk") or 0.0) / 0.20)) * 0.15
        - float(features.get("crowding") or 0.0) * 0.10
    )
    return round(max(0.0, min(1.0, score)), 6)


def _best_leader_rs(evidence: list[Evidence]) -> float:
    best = 0.0
    for item in evidence:
        if item.evidence_type != "leader" or not isinstance(item.value, dict):
            continue
        for score in item.value.get("scores") or []:
            if isinstance(score, dict):
                best = max(best, float(score.get("rs") or score.get("change_pct") or 0.0))
    return best


def _best_amount_confirmation(evidence: list[Evidence]) -> float:
    best = 0.0
    for item in evidence:
        if item.evidence_type != "leader" or not isinstance(item.value, dict):
            continue
        for score in item.value.get("scores") or []:
            if isinstance(score, dict):
                best = max(best, min(1.0, float(score.get("amount") or 0.0) / 1_000_000_000.0))
    return best


def _evidence_number(evidence: list[Evidence], evidence_type: str, key: str) -> float:
    for item in evidence:
        if item.evidence_type == evidence_type and isinstance(item.value, dict):
            return float(item.value.get(key) or 0.0)
    return 0.0


def _signal_candidate_payload(
    signal: Signal,
    theme: Theme,
    transition: StateTransition,
    key: tuple,
    subtheme_signature: str,
    evidence: list[Evidence],
) -> dict[str, Any]:
    return {
        "theme_id": theme.theme_id,
        "theme_name": theme.name,
        "display_name": theme_display_name(theme.name, theme.industries, theme.concepts, theme.keywords),
        "concepts": list(theme.concepts),
        "industries": list(theme.industries),
        "subtheme_signature": subtheme_signature,
        "signal_type": signal.signal_type,
        "priority": signal.priority,
        "from_state": transition.from_state.value,
        "to_state": transition.to_state.value,
        "trigger_type": transition.trigger_type,
        "confidence": transition.confidence,
        "evidence_ids": list(signal.evidence_ids),
        "counter_evidence_ids": list(signal.counter_evidence_ids),
        "evidence_details": _linked_evidence_details(evidence, signal.evidence_ids, signal.counter_evidence_ids),
        "dedupe_key": "|".join(str(part) for part in key),
        "deduped": False,
        "emitted": False,
        "dedupe_reason": "",
    }


def _theme_diagnostic(
    theme: Theme,
    evidence: list[Evidence],
    market_attention: dict,
    transition: StateTransition,
    second_wave_decision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    target_state = _diagnostic_target_state(theme)
    required = _required_evidence_for_state(target_state)
    available = {
        ev.evidence_type
        for ev in evidence
        if target_state is not None and ev.supports_state is target_state
    }
    missing = _missing_required_evidence(target_state, available)
    blocked = theme.name in set(market_attention.get("blocked_themes") or [])
    rotation_watch = theme.name in _rotation_candidates_by_name(market_attention)
    if transition.to_state is not transition.from_state:
        status = "state_changed"
    elif rotation_watch:
        status = "rotation_watch"
    elif blocked:
        status = "blocked"
    elif second_wave_decision and second_wave_decision.get("reject_reasons"):
        status = "second_wave_rejected"
    elif missing:
        status = "missing_evidence"
    else:
        status = "no_state_change"
    return {
        "theme_id": theme.theme_id,
        "theme_name": theme.name,
        "display_name": theme_display_name(theme.name, theme.industries, theme.concepts, theme.keywords),
        "concepts": list(theme.concepts),
        "industries": list(theme.industries),
        "subtheme_signature": _subtheme_signature(theme),
        "from_state": transition.from_state.value,
        "to_state": transition.to_state.value,
        "target_state": target_state.value if target_state else "",
        "trigger_type": transition.trigger_type,
        "status": status,
        "available_evidence": sorted(available),
        "missing_evidence": missing,
        "blocked": blocked,
        "rotation_watch": rotation_watch,
        "evidence_count": len(evidence),
        "second_wave_decision": second_wave_decision or {},
    }


def _rotation_candidates_by_name(market_attention: dict) -> dict[str, dict[str, Any]]:
    details = market_attention.get("rotation_candidate_details") if isinstance(market_attention, dict) else []
    result: dict[str, dict[str, Any]] = {}
    if isinstance(details, list):
        for item in details:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            if name:
                result[name] = item
    names = market_attention.get("rotation_candidates") if isinstance(market_attention, dict) else []
    for name in names or []:
        text = str(name or "")
        if text:
            result.setdefault(text, {"name": text, "stage": "rotation_watch"})
    return result


def _diagnostic_target_state(theme: Theme) -> ThemeState | None:
    if theme.state in {ThemeState.SEEDLING, ThemeState.WATCHING}:
        return ThemeState.IGNITION
    if theme.state is ThemeState.DORMANT:
        return ThemeState.RESURRECTION
    if theme.state in {ThemeState.MAIN_WAVE, ThemeState.ACCELERATION}:
        return ThemeState.CROWDED
    if theme.state is ThemeState.CROWDED:
        return ThemeState.DIVERGENCE
    if theme.state is ThemeState.DIVERGENCE:
        return ThemeState.FADING
    return None


def _required_evidence_for_state(state: ThemeState | None) -> set[str]:
    if state is ThemeState.IGNITION:
        return {"news", "leader", "relative_strength", "breadth"}
    if state is ThemeState.RESURRECTION:
        return {"history", "news", "leader", "competition", "effectiveness", "chip_cooling"}
    return set()


def _missing_required_evidence(state: ThemeState | None, available: set[str]) -> list[str]:
    if state is ThemeState.IGNITION:
        missing: list[str] = []
        if "news" not in available:
            missing.append("news")
        if "leader" not in available:
            missing.append("leader")
        if not available.intersection({"relative_strength", "event_reaction", "intraday_capital"}):
            missing.append("relative_strength")
        if not available.intersection({"breadth", "breadth_delta"}):
            missing.append("breadth")
        return missing
    required = _required_evidence_for_state(state)
    return sorted(required - available)


def _subtheme_signature(theme: Theme) -> str:
    return build_subtheme_signature(theme.name, theme.industries, theme.concepts)


def _attach_signal_context(signal: Signal, theme: Theme, evidence: list[Evidence]) -> None:
    signal.display_name = theme_display_name(theme.name, theme.industries, theme.concepts, theme.keywords)
    signal.evidence_details = _linked_evidence_details(evidence, signal.evidence_ids, signal.counter_evidence_ids)


def _linked_evidence_details(evidence: list[Evidence], evidence_ids: list[str], counter_ids: list[str]) -> list[dict[str, Any]]:
    by_id = {item.evidence_id: item for item in evidence}
    details: list[dict[str, Any]] = []
    for evidence_id in list(evidence_ids) + list(counter_ids):
        item = by_id.get(evidence_id)
        if not item:
            continue
        row = item.to_dict()
        row["counter"] = evidence_id in set(counter_ids)
        details.append(row)
    return details


def _normalized_values(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return sorted(result)


def _signal_diagnostics(result: EvaluationResult, total_themes: int) -> dict[str, Any]:
    deduped = [candidate for candidate in result.signal_candidates if candidate.get("deduped")]
    missing_evidence = [item for item in result.theme_diagnostics if item.get("missing_evidence")]
    blocked_with_missing = [item for item in missing_evidence if item.get("blocked")]
    groups: dict[str, dict[str, Any]] = {}
    for candidate in result.signal_candidates:
        key = str(candidate.get("dedupe_key") or "")
        group = groups.setdefault(
            key,
            {
                "dedupe_key": key,
                "theme_name": candidate.get("theme_name", ""),
                "display_name": candidate.get("display_name", ""),
                "subtheme_signature": candidate.get("subtheme_signature", ""),
                "signal_type": candidate.get("signal_type", ""),
                "to_state": candidate.get("to_state", ""),
                "candidate_count": 0,
                "emitted_count": 0,
                "deduped_count": 0,
                "theme_ids": [],
            },
        )
        group["candidate_count"] += 1
        group["emitted_count"] += 1 if candidate.get("emitted") else 0
        group["deduped_count"] += 1 if candidate.get("deduped") else 0
        group["theme_ids"].append(candidate.get("theme_id", ""))
    return {
        "total_themes_count": total_themes,
        "transitions_count": len(result.transitions),
        "state_changes_count": sum(1 for item in result.transitions if item.to_state is not item.from_state),
        "candidate_signals_count": len(result.signal_candidates),
        "emitted_signals_count": len(result.signals),
        "deduped_signals_count": len(deduped),
        "missing_evidence_themes_count": len(missing_evidence),
        "missing_evidence_unblocked_count": sum(1 for item in missing_evidence if not item.get("blocked")),
        "blocked_with_missing_evidence_count": len(blocked_with_missing),
        "blocked_themes_count": sum(1 for item in result.theme_diagnostics if item.get("blocked")),
        "deduped_groups": [group for group in groups.values() if group["deduped_count"] > 0],
    }
