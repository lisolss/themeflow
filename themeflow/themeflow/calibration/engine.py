from __future__ import annotations

from typing import Any


def calibrate_parameters(outcomes: list[dict[str, Any]], current_parameters: dict[str, Any], min_sample: int = 2) -> dict[str, Any]:
    complete_outcomes = [row for row in outcomes if row.get("data_status", "complete") == "complete"]
    skipped_incomplete = len(outcomes) - len(complete_outcomes)
    sample_size = len(complete_outcomes)
    proposed = dict(current_parameters)
    if sample_size < min_sample:
        return {
            "action": "hold",
            "sample_size": sample_size,
            "skipped_incomplete": skipped_incomplete,
            "requires_human_approval": True,
            "current_parameters": current_parameters,
            "proposed_parameters": proposed,
            "metrics": _metrics(complete_outcomes),
            "reasons": ["sample_too_small"],
        }
    metrics = _metrics(complete_outcomes)
    reasons: list[str] = []
    action = "hold"
    if metrics["hit_rate"] < 0.5:
        reasons.append("low_hit_rate")
    if metrics["avg_excess_return_leader"] < 0 or metrics["avg_excess_return_sector"] < 0:
        reasons.append("negative_excess_return")
    if reasons:
        action = "tighten"
        proposed["min_leader_rs"] = round(float(proposed.get("min_leader_rs", 0.03)) + 0.01, 4)
        proposed["min_breadth"] = round(min(0.9, float(proposed.get("min_breadth", 0.5)) + 0.05), 4)
    elif metrics["hit_rate"] >= 0.7 and metrics["avg_excess_return_leader"] > 0.03:
        action = "slightly_relax"
        reasons.append("strong_positive_sample")
        proposed["min_leader_rs"] = round(max(0.0, float(proposed.get("min_leader_rs", 0.03)) - 0.005), 4)
    else:
        reasons.append("no_change_needed")
    return {
        "action": action,
        "sample_size": sample_size,
        "skipped_incomplete": skipped_incomplete,
        "requires_human_approval": True,
        "current_parameters": current_parameters,
        "proposed_parameters": proposed,
        "metrics": metrics,
        "reasons": reasons,
    }


def _metrics(outcomes: list[dict[str, Any]]) -> dict[str, float]:
    if not outcomes:
        return {"hit_rate": 0.0, "avg_excess_return_leader": 0.0, "avg_excess_return_sector": 0.0}
    return {
        "hit_rate": sum(1 for row in outcomes if row.get("hit")) / len(outcomes),
        "avg_excess_return_leader": _avg(float(row.get("excess_return_leader") or 0.0) for row in outcomes),
        "avg_excess_return_sector": _avg(float(row.get("excess_return_sector") or 0.0) for row in outcomes),
    }


def _avg(values) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0
