from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from themeflow.schemas import Signal


@dataclass(slots=True)
class RankingPolicy:
    max_p0: int = 3
    max_p1: int = 7
    max_p2: int = 10
    generic_theme_penalty: float = 0.25
    blocked_penalty: float = 0.25
    crowded_penalty: float = 0.15


class SignalRanker:
    def __init__(self, policy: RankingPolicy | None = None) -> None:
        self.policy = policy or RankingPolicy()

    def rank(self, signals: list[Signal], theme_names: dict[str, str] | None = None) -> list[Signal]:
        theme_names = theme_names or {}
        ranked = list(signals)
        for signal in ranked:
            signal.original_priority = signal.original_priority or signal.priority
            signal.ranking_score = round(self._score(signal, theme_names.get(signal.theme_id, "")), 6)
        ranked.sort(key=lambda item: (item.ranking_score, _priority_value(item.original_priority)), reverse=True)
        self._cap_priority(ranked, "P0", self.policy.max_p0)
        self._cap_priority(ranked, "P1", self.policy.max_p1)
        self._cap_priority(ranked, "P2", self.policy.max_p2)
        return ranked

    def _score(self, signal: Signal, theme_name: str) -> float:
        features = signal.ranking_features or {}
        score = 0.0
        score += _bounded(signal.effective_score) * 0.28
        score += _bounded(signal.confidence) * 0.18
        score += _feature(features, "leader_rs", scale=0.25) * 0.20
        score += _feature(features, "event_reaction", scale=0.10) * 0.08
        score += _bounded(float(features.get("breadth") or 0.0)) * 0.14
        score += _bounded(float(features.get("attention_release") or 0.0)) * 0.10
        score += _bounded(float(features.get("catalyst_freshness") or 0.0)) * 0.05
        score += _bounded(float(features.get("amount_confirmation") or 0.0)) * 0.05
        score += _bounded(float(features.get("capital_intensity") or 0.0)) * 0.05
        score += _bounded(float(features.get("second_wave_score") or 0.0)) * 0.06
        score -= _bounded(float(features.get("pre_runup_risk") or 0.0) / 0.20) * 0.06
        if features.get("blocked"):
            score -= self.policy.blocked_penalty
        score -= _bounded(float(features.get("crowding") or 0.0)) * self.policy.crowded_penalty
        if _is_generic_theme(theme_name):
            score -= self.policy.generic_theme_penalty
        return max(0.0, score)

    @staticmethod
    def _cap_priority(signals: list[Signal], priority: str, limit: int) -> None:
        if limit < 0:
            return
        kept = 0
        for signal in signals:
            if signal.priority != priority:
                continue
            kept += 1
            if kept <= limit:
                continue
            signal.priority = "P4"
            signal.signal_type = "WATCH"
            if f"demoted_from_{priority}_by_rank_cap" not in signal.decision_notes:
                signal.decision_notes.append(f"demoted_from_{priority}_by_rank_cap")


def _feature(features: dict[str, Any], key: str, scale: float = 1.0) -> float:
    raw = float(features.get(key) or 0.0)
    if scale <= 0:
        return _bounded(raw)
    return _bounded(raw / scale)


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))


def _priority_value(priority: str) -> int:
    return {"P0": 5, "P1": 4, "P2": 3, "P3": 2, "P4": 1}.get(priority, 0)


def _is_generic_theme(name: str) -> bool:
    generic = {"芯片", "人工智能", "新能源车", "机器人", "国产替代", "5G概念"}
    return name.strip() in generic
