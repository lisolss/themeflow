from __future__ import annotations

from typing import Any


def _get(row: Any, key: str, default: float = 0.0) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def summarize_outcomes(outcomes: list[Any]) -> dict[str, float | int]:
    complete = [row for row in outcomes if _get(row, "data_status", "complete") == "complete"]
    count = len(complete)
    sector = [float(_get(o, "sector_equal_return")) for o in complete]
    leader = [float(_get(o, "leader_equal_return")) for o in complete]
    excess_sector = [float(_get(o, "excess_return_sector")) for o in complete]
    excess_leader = [float(_get(o, "excess_return_leader")) for o in complete]
    hits = [bool(_get(o, "hit", False)) for o in complete]
    return {
        "count": count,
        "skipped_incomplete": len(outcomes) - count,
        "avg_sector_equal_return": _avg(sector),
        "avg_leader_equal_return": _avg(leader),
        "avg_excess_return_sector": _avg(excess_sector),
        "avg_excess_return_leader": _avg(excess_leader),
        "hit_rate": sum(1 for h in hits if h) / count if count else 0.0,
    }
