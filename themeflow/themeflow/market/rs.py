from __future__ import annotations


def _return(rows: list[dict]) -> float:
    if len(rows) < 2:
        return 0.0
    start = float(rows[0].get("close") or 0)
    end = float(rows[-1].get("close") or 0)
    if start == 0:
        return 0.0
    return end / start - 1.0


def relative_strength(asset_rows: list[dict], benchmark_rows: list[dict]) -> float:
    return _return(asset_rows) - _return(benchmark_rows)
