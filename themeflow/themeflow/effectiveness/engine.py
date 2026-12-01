from __future__ import annotations

from collections import defaultdict
from typing import Any


class DriverEffectivenessEngine:
    def score_driver(self, current: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
        matches = [row for row in history if _similarity(current, row) > 0.0]
        if not matches:
            return {
                "effective_score": 0.35,
                "historical_hit_rate": 0.0,
                "avg_excess_return_leader": 0.0,
                "best_horizon": "",
                "sample_size": 0,
                "similar_past": [],
            }
        hit_rate = sum(1 for row in matches if bool(row.get("hit"))) / len(matches)
        avg_excess = _avg(float(row.get("excess_return_leader") or row.get("excess_return_sector") or 0.0) for row in matches)
        effective_score = 0.25 + hit_rate * 0.45 + _bounded(avg_excess / 0.15) * 0.30
        similar = sorted(matches, key=lambda row: (_similarity(current, row), float(row.get("excess_return_leader") or 0.0)), reverse=True)
        return {
            "effective_score": round(_bounded(effective_score), 4),
            "historical_hit_rate": round(hit_rate, 4),
            "avg_excess_return_leader": round(avg_excess, 4),
            "best_horizon": _best_horizon(matches),
            "sample_size": len(matches),
            "similar_past": [_label(row) for row in similar[:5]],
        }


def _similarity(current: dict[str, Any], row: dict[str, Any]) -> float:
    score = 0.0
    if str(current.get("theme_name") or "") and str(current.get("theme_name") or "") == str(row.get("theme_name") or ""):
        score += 0.45
    if str(current.get("event_type") or "") and str(current.get("event_type") or "") == str(row.get("event_type") or ""):
        score += 0.25
    current_concepts = {str(item) for item in current.get("concepts") or []}
    row_concepts = {str(item) for item in row.get("concepts") or []}
    if current_concepts and row_concepts:
        score += 0.25 * (len(current_concepts & row_concepts) / len(current_concepts | row_concepts))
    if str(current.get("attention_state") or "") and str(current.get("attention_state") or "") == str(row.get("attention_state") or ""):
        score += 0.05
    return score


def _best_horizon(matches: list[dict[str, Any]]) -> str:
    returns_by_horizon: dict[str, list[float]] = defaultdict(list)
    for row in matches:
        horizon = str(row.get("horizon") or "")
        if not horizon:
            continue
        returns_by_horizon[horizon].append(float(row.get("excess_return_leader") or row.get("excess_return_sector") or 0.0))
    if not returns_by_horizon:
        return ""
    return max(returns_by_horizon, key=lambda key: _avg(returns_by_horizon[key]))


def _label(row: dict[str, Any]) -> str:
    theme = str(row.get("theme_name") or "unknown")
    horizon = str(row.get("horizon") or "")
    excess = float(row.get("excess_return_leader") or row.get("excess_return_sector") or 0.0)
    return f"{theme}|{horizon}|excess={excess:.4f}"


def _avg(values) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))
