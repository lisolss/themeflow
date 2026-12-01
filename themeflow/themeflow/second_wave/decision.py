from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from themeflow.schemas import Evidence, Theme, ThemeState
from themeflow.second_wave.parameters import params_hash


LEGACY_LIFECYCLE_PARAMS: dict[str, Any] = {
    "dormancy_days_min": 30,
    "chip_cooling_min": 0.5,
    "effective_min": 0.65,
    "historical_hit_min": 0.5,
    "history_sample_min": 0,
    "require_attention_release": True,
    "second_wave_score_threshold": 0.0,
    "attention_block_mode": "hard",
    "blocked_penalty": 0.10,
}

ACTIVE_PROFILE_MIN_RECALL = 0.15
ACTIVE_PROFILE_MIN_SAMPLE_COUNT = 50
ACTIVE_PROFILE_MIN_TRADE_COUNT = 10
DEFAULT_ACTIVE_PROFILE_QUALITY_GATE = {
    "min_recall": ACTIVE_PROFILE_MIN_RECALL,
    "min_sample_count": ACTIVE_PROFILE_MIN_SAMPLE_COUNT,
    "min_trade_count": ACTIVE_PROFILE_MIN_TRADE_COUNT,
}


@dataclass(slots=True)
class SecondWaveDecision:
    passed: bool
    score: float
    classification: str = "dormant"
    reasons: list[str] = field(default_factory=list)
    reject_reasons: list[str] = field(default_factory=list)
    hard_blockers: list[str] = field(default_factory=list)
    risk_flags: list[str] = field(default_factory=list)
    priority_hint: str = "WATCH"
    features: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    params_hash: str = ""
    profile_source: str = "legacy_lifecycle"

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "score": self.score,
            "classification": self.classification,
            "reasons": list(self.reasons),
            "reject_reasons": list(self.reject_reasons),
            "hard_blockers": list(self.hard_blockers),
            "risk_flags": list(self.risk_flags),
            "priority_hint": self.priority_hint,
            "features": dict(self.features),
            "params": dict(self.params),
            "params_hash": self.params_hash,
            "profile_source": self.profile_source,
        }


class SecondWaveDecisionEngine:
    def __init__(self, params: dict[str, Any] | None = None, profile_source: str = "legacy_lifecycle") -> None:
        self.params = {**LEGACY_LIFECYCLE_PARAMS, **(params or {})}
        self.profile_source = profile_source

    def evaluate(self, theme: Theme, evidence: list[Evidence], market_attention: dict | None = None) -> SecondWaveDecision:
        market_attention = market_attention or {}
        features = second_wave_features(theme, evidence, market_attention)
        reject_reasons: list[str] = []
        hard_blockers: list[str] = []
        available = set(features["available_evidence"])
        fake_rebound_available = set(features["fake_rebound_evidence"])
        attention_blocked = theme.name in set(market_attention.get("blocked_themes") or [])
        attention_block_mode = _attention_block_mode(self.params.get("attention_block_mode"))

        if features["dormancy_days"] < int(float(self.params.get("dormancy_days_min", 30))):
            reject_reasons.append("dormancy_days_min")
        if features["dormancy_days"] > int(float(self.params.get("dormancy_days_max", 9999))):
            reject_reasons.append("dormancy_days_max")
        if attention_blocked and attention_block_mode == "hard":
            hard_blockers.append("blocked_by_attention")
        if "history" not in available:
            reject_reasons.append("missing_history")
        if "news" not in available:
            reject_reasons.append("missing_news")
        if "leader" not in available:
            reject_reasons.append("missing_leader")
        if "competition" not in available:
            reject_reasons.append("missing_competition")
        if "effectiveness" not in available:
            reject_reasons.append("missing_effectiveness")
        if "chip_cooling" not in available:
            reject_reasons.append("missing_chip_cooling")

        if bool(self.params.get("require_attention_release", True)) and not features["attention_released"] and not features["competition_released"]:
            reject_reasons.append("attention_release_required")
        if features["effective_score"] < float(self.params.get("effective_min", 0.65)):
            reject_reasons.append("effective_min")
        if features["historical_hit_rate"] < float(self.params.get("historical_hit_min", 0.5)):
            reject_reasons.append("historical_hit_min")
        if features["history_sample_size"] < int(float(self.params.get("history_sample_min", 0) or 0)):
            reject_reasons.append("history_sample_min")
        if features["chip_cooling"] < float(self.params.get("chip_cooling_min", 0.5)):
            reject_reasons.append("chip_cooling_min")
        if features["event_reaction"] < float(self.params.get("min_event_reaction_rs", 0.0)):
            reject_reasons.append("min_event_reaction_rs")
        if features["breadth"] < float(self.params.get("min_event_breadth", 0.0)):
            reject_reasons.append("min_event_breadth")
        if features["event_confirmed_count"] < int(float(self.params.get("min_event_confirmed_count", 0) or 0)):
            reject_reasons.append("min_event_confirmed_count")
        if features["pre_runup_risk"] > float(self.params.get("pre_runup_max", 1.0)):
            reject_reasons.append("pre_runup_max")
        if features["theme_rank"] is not None and features["theme_rank"] > int(float(self.params.get("theme_rank_max", 9999) or 9999)):
            reject_reasons.append("theme_rank_max")
        if features["capital_share"] is not None and features["capital_share"] < float(self.params.get("capital_share_min", 0.0)):
            reject_reasons.append("capital_share_min")

        score = second_wave_score(features)
        if attention_blocked and attention_block_mode == "penalty":
            penalty = max(0.0, float(self.params.get("blocked_penalty", 0.10) or 0.0))
            score = round(max(0.0, score - penalty), 6)
        if score < float(self.params.get("second_wave_score_threshold", 0.0)):
            reject_reasons.append("second_wave_score_threshold")
        passed = not reject_reasons and not hard_blockers
        classification = _classification(passed, features, available, fake_rebound_available, reject_reasons)

        return SecondWaveDecision(
            passed=passed,
            score=score,
            classification=classification,
            reasons=_passed_reasons(features, score),
            reject_reasons=reject_reasons,
            hard_blockers=hard_blockers,
            risk_flags=_risk_flags(features, self.params, attention_blocked, attention_block_mode),
            priority_hint=_priority_hint(score),
            features=features,
            params=dict(self.params),
            params_hash=params_hash(self.params),
            profile_source=self.profile_source,
        )


def load_active_second_wave_params(registry_root: Path | str) -> tuple[dict[str, Any], str]:
    root = Path(registry_root) / "strategies" / "second_wave"
    for name in ("active.json", "current.json"):
        path = root / name
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            params = audit_active_second_wave_profile(payload)["params"]
            if params:
                return params, str(path)
    return {}, "legacy_lifecycle"


def _active_profile_params(payload: Any) -> dict[str, Any]:
    return audit_active_second_wave_profile(payload)["params"]


def audit_active_second_wave_profile(payload: Any) -> dict[str, Any]:
    audit = {
        "accepted": False,
        "params": {},
        "reject_reasons": [],
        "quality_flags": [],
        "fallback": "legacy_lifecycle",
    }
    if not isinstance(payload, dict):
        audit["reject_reasons"].append("active_profile_missing")
        return audit
    if not payload:
        audit["reject_reasons"].append("active_profile_missing")
        return audit
    if "params" not in payload or "backtest_metrics" not in payload:
        audit["reject_reasons"].append("active_profile_not_audited")
        return audit

    params = payload.get("params")
    metrics = payload.get("backtest_metrics")
    if not isinstance(params, dict) or not params:
        audit["reject_reasons"].append("active_profile_missing_params")
    if not str(payload.get("source_run_id") or "").strip():
        audit["reject_reasons"].append("active_profile_missing_source_run_id")
    if not isinstance(metrics, dict) or not metrics:
        audit["reject_reasons"].append("active_profile_missing_backtest_metrics")
    if not str(payload.get("applied_by") or "").strip():
        audit["reject_reasons"].append("active_profile_missing_applied_by")
    if not str(payload.get("applied_at") or "").strip():
        audit["reject_reasons"].append("active_profile_missing_applied_at")

    quality_flags = active_second_wave_profile_quality_flags(payload)
    audit["quality_flags"] = quality_flags
    for flag in quality_flags:
        if flag not in audit["reject_reasons"]:
            audit["reject_reasons"].append(flag)
    if audit["reject_reasons"]:
        return audit
    audit["accepted"] = True
    audit["fallback"] = ""
    audit["params"] = dict(params)
    return audit


def active_second_wave_profile_quality_flags(item: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> list[str]:
    gate = second_wave_profile_quality_gate(quality_gate or item.get("profile_quality_gate"))
    metrics = item.get("backtest_metrics") if isinstance(item.get("backtest_metrics"), dict) else {}
    if not metrics:
        metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    recall = _number_from_metrics_first(item, metrics, "resurrection_recall")
    sample_count = int(_number_from_metrics_first(item, metrics, "sample_count"))
    trade_count = int(_number_from_metrics_first(item, metrics, "trade_count"))
    if trade_count <= 0:
        trade_count = int(_number_from_metrics_first(item, metrics, "selected_count"))

    flags: list[str] = []
    if recall < float(gate["min_recall"]):
        flags.append("low_resurrection_recall")
    if sample_count < int(gate["min_sample_count"]):
        flags.append("low_sample_count")
    if trade_count < int(gate["min_trade_count"]):
        flags.append("low_trade_count")

    existing_flags = item.get("risk_flags")
    if isinstance(existing_flags, list):
        for flag in existing_flags:
            text = str(flag)
            if text in {"low_resurrection_recall", "low_sample_count", "low_trade_count"} and text not in flags:
                flags.append(text)
    return flags


def second_wave_profile_quality_gate(value: Any = None) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    return {
        "min_recall": _non_negative_float(source.get("min_recall"), ACTIVE_PROFILE_MIN_RECALL),
        "min_sample_count": _non_negative_int(source.get("min_sample_count"), ACTIVE_PROFILE_MIN_SAMPLE_COUNT),
        "min_trade_count": _non_negative_int(source.get("min_trade_count"), ACTIVE_PROFILE_MIN_TRADE_COUNT),
    }


def _non_negative_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return max(0.0, number)


def _non_negative_int(value: Any, default: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return int(default)
    return max(0, number)


def _number_from_item(item: dict[str, Any], metrics: dict[str, Any], key: str) -> float:
    try:
        return float(item.get(key, metrics.get(key, 0)) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _number_from_metrics_first(item: dict[str, Any], metrics: dict[str, Any], key: str) -> float:
    try:
        value = metrics[key] if key in metrics else item.get(key, 0)
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def second_wave_features(theme: Theme, evidence: list[Evidence], market_attention: dict | None = None) -> dict[str, Any]:
    market_attention = market_attention or {}
    resurrection_evidence = [item for item in evidence if item.supports_state is ThemeState.RESURRECTION]
    fake_rebound_evidence = [item for item in evidence if item.supports_state is ThemeState.FAKE_REBOUND]
    available = {item.evidence_type for item in resurrection_evidence}
    effectiveness = _effectiveness(evidence)
    competition_released = _competition_released(evidence)
    features = {
        "available_evidence": sorted(available),
        "fake_rebound_evidence": sorted({item.evidence_type for item in fake_rebound_evidence}),
        "dormancy_days": int(theme.dormancy_days or 0),
        "attention_released": theme.name in set(market_attention.get("released_themes") or []),
        "competition_released": competition_released,
        "effective_score": effectiveness["effective_score"],
        "historical_hit_rate": effectiveness["historical_hit_rate"],
        "history_sample_size": effectiveness["sample_size"],
        "chip_cooling": _evidence_number(evidence, "chip_cooling", "chip_cooling_score"),
        "event_reaction": _evidence_number(evidence, "event_reaction", "avg_abnormal_return"),
        "breadth": max(
            _evidence_number(evidence, "breadth", "breadth"),
            _evidence_number(evidence, "breadth_delta", "breadth"),
        ),
        "pre_runup_risk": _evidence_number(evidence, "event_reaction", "max_pre_runup"),
        "event_confirmed_count": max(
            _evidence_number(evidence, "event_reaction", "confirmed_count"),
            _evidence_number(evidence, "breadth_delta", "confirmed_count"),
        ),
        "crowding": _evidence_number(evidence, "crowding", "crowding"),
        "theme_rank": _theme_rank(theme.name, market_attention),
        "capital_share": _capital_share(theme.name, market_attention),
    }
    return features


def _classification(
    passed: bool,
    features: dict[str, Any],
    available: set[str],
    fake_rebound_available: set[str],
    reject_reasons: list[str],
) -> str:
    if passed:
        return "resurrection"
    if "news" in fake_rebound_available and fake_rebound_available.intersection({"weak_price", "weak_funds", "weak_breadth"}):
        if "weak_feedback" not in reject_reasons:
            reject_reasons.append("weak_feedback")
        return "fake_rebound"
    has_catalyst = "news" in available or "news" in fake_rebound_available
    has_feedback = (
        float(features.get("event_reaction") or 0.0) > 0.0
        or float(features.get("breadth") or 0.0) > 0.0
        or float(features.get("effective_score") or 0.0) > 0.0
        or float(features.get("chip_cooling") or 0.0) > 0.0
        or bool(available.intersection({"history", "leader", "competition", "effectiveness", "chip_cooling"}))
    )
    return "dormant_candidate" if has_catalyst or has_feedback else "dormant"


def second_wave_score(features: dict[str, Any]) -> float:
    score = (
        float(features.get("effective_score") or 0.0) * 0.25
        + float(features.get("chip_cooling") or 0.0) * 0.20
        + min(1.0, max(0.0, float(features.get("event_reaction") or 0.0) / 0.10)) * 0.25
        + float(features.get("breadth") or 0.0) * 0.15
        + (1.0 if features.get("attention_released") else 0.0) * 0.10
        - min(1.0, max(0.0, float(features.get("pre_runup_risk") or 0.0) / 0.20)) * 0.15
        - float(features.get("crowding") or 0.0) * 0.10
    )
    return round(max(0.0, min(1.0, score)), 6)


def _attention_block_mode(value: Any) -> str:
    mode = str(value or "hard").strip().lower()
    return mode if mode in {"hard", "penalty", "off"} else "hard"


def _passed_reasons(features: dict[str, Any], score: float) -> list[str]:
    reasons = ["required_evidence_present", "history_effective", "chips_cooled"]
    if features.get("attention_released") or features.get("competition_released"):
        reasons.append("attention_or_competition_released")
    if score > 0:
        reasons.append("second_wave_score_confirmed")
    return reasons


def _risk_flags(
    features: dict[str, Any],
    params: dict[str, Any],
    attention_blocked: bool = False,
    attention_block_mode: str = "hard",
) -> list[str]:
    flags: list[str] = []
    if attention_blocked and attention_block_mode == "penalty":
        flags.append("blocked_by_attention")
    pre_runup = float(features.get("pre_runup_risk") or 0.0)
    pre_runup_warning = float(params.get("pre_runup_warning", 0.20) or 0.20)
    if pre_runup >= pre_runup_warning:
        flags.append("pre_runup_high")
    crowding = float(features.get("crowding") or 0.0)
    crowding_warning = float(params.get("crowding_warning", 0.70) or 0.70)
    if crowding >= crowding_warning:
        flags.append("crowding_high")
    history_size = int(float(features.get("history_sample_size") or 0))
    thin_history_min = int(float(params.get("thin_history_sample_min", 3) or 3))
    if history_size < thin_history_min:
        flags.append("thin_history")
    return flags


def _priority_hint(score: float) -> str:
    if score >= 0.65:
        return "P0"
    if score >= 0.35:
        return "P1"
    if score >= 0.20:
        return "P2"
    return "P4"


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


def _effectiveness(evidence: list[Evidence]) -> dict[str, Any]:
    for item in evidence:
        if item.evidence_type != "effectiveness" or item.supports_state is not ThemeState.RESURRECTION:
            continue
        if not isinstance(item.value, dict):
            return {"effective_score": 0.0, "historical_hit_rate": 0.0, "sample_size": 0}
        return {
            "effective_score": float(item.value.get("effective_score") or 0.0),
            "historical_hit_rate": float(item.value.get("historical_hit_rate") or 0.0),
            "sample_size": int(float(item.value.get("sample_size") or item.value.get("history_sample_size") or 0)),
        }
    return {"effective_score": 0.0, "historical_hit_rate": 0.0, "sample_size": 0}


def _evidence_number(evidence: list[Evidence], evidence_type: str, key: str) -> float:
    for item in evidence:
        if item.evidence_type == evidence_type and isinstance(item.value, dict):
            return float(item.value.get(key) or 0.0)
    return 0.0


def _theme_rank(theme_name: str, market_attention: dict[str, Any]) -> int | None:
    for idx, item in enumerate(market_attention.get("theme_rank") or [], start=1):
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or item.get("theme_name") or "") == theme_name:
            return int(float(item.get("rank") or idx))
    return None


def _capital_share(theme_name: str, market_attention: dict[str, Any]) -> float | None:
    distribution = market_attention.get("theme_capital_distribution") or {}
    if isinstance(distribution, dict) and theme_name in distribution:
        return float(distribution.get(theme_name) or 0.0)
    for item in market_attention.get("theme_rank") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or item.get("theme_name") or "") == theme_name:
            return float(item.get("capital_share") or item.get("share") or 0.0)
    return None
