from __future__ import annotations

import hashlib
import itertools
import json
from typing import Any


DEFAULT_PARAMETERS: dict[str, Any] = {
    "min_leader_rs": 0.03,
    "min_breadth": 0.5,
    "p0_threshold": 0.70,
    "p1_threshold": 0.55,
    "p2_threshold": 0.40,
    "max_p0_per_day": 3,
    "max_p1_per_day": 7,
    "max_p2_per_day": 10,
    "blocked_penalty": 0.25,
    "crowded_penalty": 0.15,
    "effective_min": 0.65,
    "historical_hit_min": 0.5,
    "chip_cooling_min": 0.5,
    "dormancy_days_min": 30,
    "intraday_change_min": 0.03,
    "amount_ratio_min": 2.0,
}


DEFAULT_GRID: dict[str, list[Any]] = {
    "min_leader_rs": [0.02, 0.03, 0.04],
    "min_breadth": [0.45, 0.5, 0.6],
    "p0_threshold": [0.70, 0.80],
    "p1_threshold": [0.55, 0.65],
    "blocked_penalty": [0.15, 0.25],
    "effective_min": [0.60, 0.65],
}


def expand_parameter_grid(grid: dict[str, list[Any]] | None = None, base: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    source = grid or DEFAULT_GRID
    defaults = {**DEFAULT_PARAMETERS, **(base or {})}
    keys = sorted(source)
    expanded: list[dict[str, Any]] = []
    for values in itertools.product(*(source[key] for key in keys)):
        params = dict(defaults)
        params.update({key: value for key, value in zip(keys, values)})
        params["params_hash"] = params_hash({key: params[key] for key in sorted(params) if key != "params_hash"})
        expanded.append(params)
    return expanded


def params_hash(params: dict[str, Any]) -> str:
    payload = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]

