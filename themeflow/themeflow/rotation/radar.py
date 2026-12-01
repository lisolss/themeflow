from __future__ import annotations

from typing import Any


def find_rotation_candidates(
    theme_metrics: list[dict[str, Any]],
    blocked_themes: list[str] | set[str] | None = None,
    *,
    max_candidates: int = 10,
) -> list[dict[str, Any]]:
    """Find side-theme feedback while the current main theme is fading."""
    metrics = [_normalized_metric(item) for item in theme_metrics if str(item.get("name") or "").strip()]
    if len(metrics) < 2:
        return []
    metrics.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    main = metrics[0]
    if not _main_theme_is_fading(main):
        return []

    blocked = {str(name) for name in (blocked_themes or [])}
    top_score = float(main.get("score") or 0.0)
    candidates: list[dict[str, Any]] = []
    for item in metrics[1:]:
        name = str(item.get("name") or "")
        relative_strength = float(item.get("leader_rs") or 0.0)
        breadth = float(item.get("breadth") or 0.0)
        amount_confirmation = float(item.get("amount_confirmation") or 0.0)
        if relative_strength < 0.03:
            continue
        if breadth < 0.5:
            continue
        if amount_confirmation < 0.5:
            continue
        score_ratio = float(item.get("score") or 0.0) / top_score if top_score > 0 else 0.0
        if name not in blocked and score_ratio > 0.45:
            continue
        score = _bounded(
            relative_strength / 0.12 * 0.35
            + breadth * 0.30
            + amount_confirmation * 0.20
            + _bounded((0.45 - score_ratio) / 0.45) * 0.10
            + (0.05 if name in blocked else 0.0)
        )
        candidates.append(
            {
                "name": name,
                "stage": "rotation_watch",
                "score": round(score, 6),
                "reason": "主线转弱时，低位题材出现相对强度、扩散率和成交额确认。",
                "blocked_before": name in blocked,
                "main_theme": str(main.get("name") or ""),
                "main_fading": True,
                "relative_strength": round(relative_strength, 6),
                "breadth": round(breadth, 6),
                "amount_confirmation": round(amount_confirmation, 6),
                "confidence": round(max(0.5, min(0.85, score)), 6),
            }
        )
    candidates.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    return candidates[:max_candidates]


def _normalized_metric(item: dict[str, Any]) -> dict[str, Any]:
    metric = dict(item)
    scores = item.get("scores") if isinstance(item.get("scores"), list) else []
    returns = [float(score.get("return") or 0.0) for score in scores if isinstance(score, dict)]
    rs_values = [
        float(score.get("rs") or score.get("change_pct") or 0.0)
        for score in scores
        if isinstance(score, dict)
    ]
    amounts = [float(score.get("amount") or 0.0) for score in scores if isinstance(score, dict)]
    if "leader_return" not in metric and returns:
        metric["leader_return"] = max(returns, key=abs)
    if "leader_rs" not in metric and rs_values:
        metric["leader_rs"] = max(rs_values)
    if "amount_confirmation" not in metric and amounts:
        metric["amount_confirmation"] = min(1.0, max(amounts) / 1_000_000_000.0)
    metric.setdefault("breadth", 0.0)
    metric.setdefault("breadth_delta", 0.0)
    return metric


def _main_theme_is_fading(metric: dict[str, Any]) -> bool:
    has_leader_return = metric.get("leader_return") is not None and "leader_return" in metric
    has_breadth = metric.get("breadth") is not None and "breadth" in metric
    has_breadth_delta = metric.get("breadth_delta") is not None and "breadth_delta" in metric
    leader_return = float(metric.get("leader_return") or 0.0)
    breadth = float(metric.get("breadth") or 0.0)
    breadth_delta = float(metric.get("breadth_delta") or 0.0)
    crowding = float(metric.get("crowding") or 0.0)
    leader_is_down = has_leader_return and leader_return < 0.0
    breadth_is_weak = has_breadth and breadth <= 0.35
    breadth_is_falling = has_breadth_delta and breadth_delta <= -0.1
    if leader_is_down and (breadth_is_weak or breadth_is_falling):
        return True
    return crowding >= 0.75 and has_breadth_delta and breadth_delta <= -0.05


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))
