from __future__ import annotations

import hashlib
import itertools
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Iterable, Sequence

from themeflow.schemas import LimitUpStructure
from themeflow.second_wave.parameters import SecondWaveParameterSpace


STRATEGY_NAME = "sentiment_shadow"
PHASE_LABEL = "1.5"
PARALLEL_BACKENDS = {"process", "thread", "serial"}
PROFILE_NAMES = (
    "best_shadow",
    "best_precision_hold",
    "best_recall_lift",
    "best_low_drawdown",
    "best_balanced",
)
DEFAULT_PERCENTILE_LOOKBACK_DAYS = 60
BASELINE_RELAXABLE_FIELDS = {
    "dormancy_days_min": "sentiment_dormancy_relax_days",
    "min_event_breadth": "sentiment_breadth_relax",
    "chip_cooling_min": "sentiment_chip_relax",
    "effective_min": "sentiment_effective_relax",
    "second_wave_score_threshold": "sentiment_second_wave_score_relax",
}
_PROCESS_WORKER_CONTEXT: dict[str, Any] | None = None


_WORKER_SAMPLE_FIELDS: tuple[str, ...] = (
    "signal_id",
    "theme_id",
    "triggered_at",
    "horizon",
    "sample_scope",
    "dormancy_days",
    "dormancy_days_missing",
    "event_breadth",
    "chip_cooling",
    "effective_score",
    "second_wave_score",
    "attention_release",
    "blocked",
    "excess_return_leader",
    "excess_return_sector",
    "max_drawdown",
    "entry_theme_limit_ups",
    "entry_sentiment_by_lookback",
)


def _project_sample_slim(sample: dict[str, Any]) -> dict[str, Any]:
    return {key: sample[key] for key in _WORKER_SAMPLE_FIELDS if key in sample}


def build_sentiment_feature_index(
    structures: Sequence[LimitUpStructure],
    lookbacks: Sequence[int] = (3, 5, 10),
) -> dict[str, dict[str, Any]]:
    ordered = sorted(structures, key=lambda item: str(item.date))
    date_to_index: dict[str, int] = {}
    for index, item in enumerate(ordered):
        date_key = str(item.date)
        if not date_key:
            continue
        date_to_index[date_key] = index
    percentile_history: dict[int, list[tuple[str, float]]] = {int(L): [] for L in lookbacks}
    feature_index: dict[str, dict[str, Any]] = {}
    for index, structure in enumerate(ordered):
        date_key = str(structure.date)
        if not date_key:
            continue
        entry: dict[str, Any] = {
            "date": date_key,
            "limit_up_count": int(structure.limit_up_count),
            "limit_up_codes": list(structure.limit_up_codes),
            "data_quality": str(structure.data_quality or "missing"),
            "is_proxy": bool(structure.is_proxy),
            "entry_sentiment_by_lookback": {},
        }
        for L_int in [int(L) for L in lookbacks]:
            lookback_payload = _compute_lookback_features(
                ordered,
                index,
                L_int,
                percentile_history[L_int],
            )
            entry["entry_sentiment_by_lookback"][str(L_int)] = lookback_payload
            score = lookback_payload.get("sentiment_score")
            if score is not None:
                percentile_history[L_int].append((date_key, float(score)))
        feature_index[date_key] = entry
    return feature_index


def _compute_lookback_features(
    ordered: Sequence[LimitUpStructure],
    index: int,
    L: int,
    percentile_history: list[tuple[str, float]],
) -> dict[str, Any]:
    latest_window = ordered[max(0, index - L + 1) : index + 1]
    prior_window = ordered[max(0, index - 2 * L + 1) : max(0, index - L + 1)]
    if not latest_window:
        return _empty_lookback_payload()
    latest_valid = [item for item in latest_window if item.data_quality in {"partial", "complete"} and item.tradable_count > 0]
    if not latest_valid:
        return _empty_lookback_payload()
    latest_score = _sentiment_score(latest_valid)
    prior_valid = [item for item in prior_window if item.data_quality in {"partial", "complete"} and item.tradable_count > 0]
    prior_score = _sentiment_score(prior_valid) if prior_valid else 0.0
    warming_delta = latest_score - prior_score if prior_valid else 0.0
    limit_up_delta = _avg_limit_up_count(latest_valid) - _avg_limit_up_count(prior_valid) if prior_valid else _avg_limit_up_count(latest_valid)
    explode_rate = _avg([item.exploded_count / max(1, item.limit_up_count) for item in latest_valid])
    board_height = max((item.board_height for item in latest_valid), default=0)
    money_effect_delta = _avg([
        (item.limit_up_count - item.limit_down_count) / max(1, item.tradable_count) for item in latest_valid
    ]) - (
        _avg([
            (item.limit_up_count - item.limit_down_count) / max(1, item.tradable_count) for item in prior_valid
        ]) if prior_valid else 0.0
    )
    percentile = _rolling_percentile(percentile_history, latest_score)
    if any(item.data_quality == "partial" for item in latest_valid) or any(item.is_proxy for item in latest_valid):
        quality = "partial"
    else:
        quality = "complete"
    return {
        "data_quality": quality,
        "sentiment_score": round(float(latest_score), 6),
        "sentiment_percentile": round(float(percentile), 6),
        "warming_delta": round(float(warming_delta), 6),
        "limit_up_delta": round(float(limit_up_delta), 6),
        "explode_rate": round(float(explode_rate), 6),
        "board_height": int(board_height),
        "money_effect_delta": round(float(money_effect_delta), 6),
    }


def _empty_lookback_payload() -> dict[str, Any]:
    return {
        "data_quality": "insufficient",
        "sentiment_score": 0.0,
        "sentiment_percentile": 0.0,
        "warming_delta": 0.0,
        "limit_up_delta": 0.0,
        "explode_rate": 0.0,
        "board_height": 0,
        "money_effect_delta": 0.0,
    }


def _sentiment_score(items: Sequence[LimitUpStructure]) -> float:
    if not items:
        return 0.0
    limit_up_rate_score = min(_avg([item.limit_up_count for item in items]) / 250.0, 1.0)
    explode_rate = _avg([item.exploded_count / max(1, item.limit_up_count) for item in items])
    board_premium = min(_avg([item.board_height for item in items]) / 10.0, 1.0)
    money_effect = _avg([
        (item.limit_up_count - item.limit_down_count) / max(1, item.tradable_count) for item in items
    ])
    return (
        limit_up_rate_score * 0.35
        + (1.0 - min(explode_rate, 1.0)) * 0.25
        + board_premium * 0.20
        + max(min((money_effect + 0.02) / 0.08, 1.0), 0.0) * 0.20
    )


def _avg_limit_up_count(items: Sequence[LimitUpStructure]) -> float:
    return _avg([float(item.limit_up_count) for item in items])


def _rolling_percentile(history: list[tuple[str, float]], score: float, window: int = DEFAULT_PERCENTILE_LOOKBACK_DAYS) -> float:
    tail = [value for _, value in history[-window:]]
    if not tail:
        return 50.0
    below_or_equal = sum(1 for v in tail if v <= score)
    return 100.0 * below_or_equal / max(1, len(tail))


def attach_sentiment_features(
    samples: Sequence[dict[str, Any]],
    feature_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sample in samples:
        entry_date = _date_part(str(sample.get("triggered_at") or sample.get("entry_date") or ""))
        row = dict(sample)
        row["entry_sentiment_date"] = entry_date
        feature_entry = feature_index.get(entry_date)
        if not feature_entry:
            row["entry_sentiment_quality"] = "insufficient"
            row["entry_sentiment_score"] = 0.0
            row["entry_sentiment_percentile"] = 0.0
            row["entry_warming_delta"] = 0.0
            row["entry_sentiment_by_lookback"] = {}
            row["entry_theme_limit_ups"] = 0
            rows.append(row)
            continue
        lookback_map = dict(feature_entry.get("entry_sentiment_by_lookback") or {})
        row["entry_sentiment_by_lookback"] = lookback_map
        largest_key = _largest_lookback_key(lookback_map)
        top = lookback_map.get(largest_key) or {}
        row["entry_sentiment_quality"] = str(top.get("data_quality") or "insufficient")
        row["entry_sentiment_score"] = float(top.get("sentiment_score") or 0.0)
        row["entry_sentiment_percentile"] = float(top.get("sentiment_percentile") or 0.0)
        row["entry_warming_delta"] = float(top.get("warming_delta") or 0.0)
        row["entry_theme_limit_ups"] = _theme_limit_ups(sample, feature_entry.get("limit_up_codes") or [])
        rows.append(row)
    return rows


def _theme_limit_ups(sample: dict[str, Any], limit_up_codes: Sequence[str]) -> int:
    pool = set(_string_list(sample.get("leader_pool"))) | set(_string_list(sample.get("sector_equal_pool")))
    if not pool:
        return 0
    limits = {str(code) for code in limit_up_codes if str(code)}
    return len(pool & limits)


def _largest_lookback_key(lookback_map: dict[str, Any]) -> str:
    if not lookback_map:
        return ""
    numeric = []
    for key in lookback_map:
        try:
            numeric.append((int(key), key))
        except (TypeError, ValueError):
            continue
    if numeric:
        return max(numeric, key=lambda pair: pair[0])[1]
    return next(iter(lookback_map))


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if isinstance(value, tuple):
        return [str(item) for item in value if str(item or "").strip()]
    return []


def _date_part(value: str) -> str:
    text = str(value or "").strip()
    if len(text) < 10:
        return ""
    candidate = text[:10]
    try:
        datetime.strptime(candidate, "%Y-%m-%d")
    except ValueError:
        return ""
    return candidate


@dataclass(frozen=True, slots=True)
class ShadowParameterDefinition:
    name: str
    default: Any
    values: tuple[Any, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "default": self.default, "values": list(self.values)}


class SentimentShadowParameterSpace:
    def __init__(self, definitions: list[ShadowParameterDefinition] | None = None) -> None:
        self.definitions = definitions or _default_shadow_definitions()
        self._by_name = {item.name: item for item in self.definitions}

    def definition(self, name: str) -> ShadowParameterDefinition:
        return self._by_name[name]

    def defaults(self) -> dict[str, Any]:
        return {item.name: item.default for item in self.definitions}

    def groups(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.definitions]

    def combinations_count(self) -> int:
        total = 1
        for item in self.definitions:
            total *= max(1, len(item.values))
        return total

    def expand(self, max_combinations: int = 80000, allow_excessive: bool = False) -> list[dict[str, Any]]:
        total = self.combinations_count()
        candidates: list[dict[str, Any]] = []
        if total <= max_combinations or allow_excessive:
            for values in itertools.product(*(item.values for item in self.definitions)):
                params = {item.name: value for item, value in zip(self.definitions, values)}
                params["params_hash"] = _params_hash(params)
                candidates.append(params)
            return candidates
        return _latin_hypercube_sample(self.definitions, min(max_combinations, total), seed=20260703)

    @classmethod
    def small_for_tests(cls) -> "SentimentShadowParameterSpace":
        p = ShadowParameterDefinition
        return cls([
            p("sentiment_lookback_days", 3, (3,)),
            p("sentiment_percentile_max", 30, (30, 40)),
            p("warming_delta_min", 0.05, (0.05,)),
            p("limit_up_delta_min", 20, (20,)),
            p("explode_rate_max", 0.35, (0.35,)),
            p("board_height_min", 2, (2,)),
            p("money_effect_delta_min", 0.005, (0.005,)),
            p("sentiment_dormancy_relax_days", 25, (25,)),
            p("sentiment_breadth_relax", 0.20, (0.20,)),
            p("sentiment_chip_relax", 0.20, (0.20,)),
            p("sentiment_effective_relax", 0.15, (0.15,)),
            p("sentiment_second_wave_score_relax", 0.25, (0.25,)),
            p("require_theme_limit_up", True, (True,)),
            p("min_theme_limit_ups", 1, (1,)),
            p("require_mainline_release", True, (True,)),
        ])


def _default_shadow_definitions() -> list[ShadowParameterDefinition]:
    p = ShadowParameterDefinition
    return [
        p("sentiment_lookback_days", 5, (3, 5, 10)),
        p("sentiment_percentile_max", 30, (20, 30, 40, 60)),
        p("warming_delta_min", 0.05, (0.02, 0.05, 0.08)),
        p("limit_up_delta_min", 30, (10, 30, 60)),
        p("explode_rate_max", 0.40, (0.30, 0.40, 0.50)),
        p("board_height_min", 2, (1, 2, 3)),
        p("money_effect_delta_min", 0.01, (0.0, 0.01, 0.02)),
        p("sentiment_dormancy_relax_days", 15, (0, 15, 25)),
        p("sentiment_breadth_relax", 0.15, (0.0, 0.15, 0.30)),
        p("sentiment_chip_relax", 0.15, (0.0, 0.15, 0.25)),
        p("sentiment_effective_relax", 0.15, (0.0, 0.15, 0.25)),
        p("sentiment_second_wave_score_relax", 0.15, (0.0, 0.15, 0.25)),
        p("require_theme_limit_up", True, (True, False)),
        p("min_theme_limit_ups", 1, (1, 2)),
        p("require_mainline_release", True, (True, False)),
    ]


def _latin_hypercube_sample(
    definitions: Sequence[ShadowParameterDefinition],
    sample_count: int,
    seed: int = 20260703,
) -> list[dict[str, Any]]:
    import random

    rng = random.Random(seed)
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    per_field_indices = []
    for definition in definitions:
        values = list(definition.values)
        indices = []
        while len(indices) < sample_count:
            batch = list(range(len(values)))
            rng.shuffle(batch)
            indices.extend(batch)
        indices = indices[:sample_count]
        per_field_indices.append(indices)
    for sample_index in range(sample_count):
        params: dict[str, Any] = {}
        for definition, indices in zip(definitions, per_field_indices):
            params[definition.name] = definition.values[indices[sample_index]]
        params["params_hash"] = _params_hash(params)
        key = params["params_hash"]
        if key in seen:
            continue
        seen.add(key)
        result.append(params)
    return result


def _params_hash(params: dict[str, Any]) -> str:
    payload = json.dumps({k: v for k, v in params.items() if k != "params_hash"}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def select_sentiment_shadow_rows(
    rows: Sequence[dict[str, Any]],
    params: dict[str, Any],
    baseline_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if baseline_params is None:
        baseline_params = SecondWaveParameterSpace().defaults()
    effective = _effective_thresholds(baseline_params, params)
    selected: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    for row in rows:
        reason = _shadow_reject_reason(row, effective, params)
        if reason:
            rejected[reason] += 1
            continue
        selected.append(row)
    baseline_selected = _baseline_selected_count(rows, baseline_params)
    shadow_rescued = max(0, len(selected) - baseline_selected)
    return {
        "input_count": len(rows),
        "selected_count": len(selected),
        "selected_rows": selected,
        "baseline_selected_count": baseline_selected,
        "shadow_rescued_count": shadow_rescued,
        "rejected_by": {key: int(value) for key, value in rejected.items() if value},
        "rejected_by_primary": [
            {"reason": key, "count": int(value)}
            for key, value in rejected.most_common()
            if value
        ],
        "effective_thresholds": effective,
    }


def _shadow_reject_reason(row: dict[str, Any], effective: dict[str, float], params: dict[str, Any]) -> str:
    if str(row.get("sample_scope") or "") == "fake_rebound":
        return "fake_rebound_scope"
    if bool(row.get("dormancy_days_missing")):
        return "missing_dormancy_days"
    if bool(row.get("blocked")):
        return "blocked"
    if bool(params.get("require_mainline_release")) and not _boolish(row.get("attention_release")):
        return "attention_release"
    if _num(row.get("dormancy_days")) < effective["dormancy_days_min"]:
        return "dormancy_days_min"
    if _num(row.get("event_breadth")) < effective["min_event_breadth"]:
        return "min_event_breadth"
    if _num(row.get("chip_cooling")) < effective["chip_cooling_min"]:
        return "chip_cooling_min"
    if _num(row.get("effective_score")) < effective["effective_min"]:
        return "effective_min"
    if _num(row.get("second_wave_score")) < effective["second_wave_score_threshold"]:
        return "second_wave_score_threshold"
    if not _sentiment_window_ok(row, params):
        return "sentiment_window"
    return ""


def _sentiment_window_ok(row: dict[str, Any], params: dict[str, Any]) -> bool:
    lookback = int(params.get("sentiment_lookback_days") or 0)
    payload = _lookback_payload(row, lookback)
    if not payload:
        return False
    if _num(payload.get("sentiment_percentile")) > _num(params.get("sentiment_percentile_max")):
        return False
    if _num(payload.get("warming_delta")) < _num(params.get("warming_delta_min")):
        return False
    if _num(payload.get("limit_up_delta")) < _num(params.get("limit_up_delta_min")):
        return False
    if _num(payload.get("explode_rate")) > _num(params.get("explode_rate_max")):
        return False
    if _num(payload.get("board_height")) < _num(params.get("board_height_min")):
        return False
    if _num(payload.get("money_effect_delta")) < _num(params.get("money_effect_delta_min")):
        return False
    if bool(params.get("require_theme_limit_up")):
        if int(_num(row.get("entry_theme_limit_ups"))) < int(_num(params.get("min_theme_limit_ups")) or 1):
            return False
    return True


def _lookback_payload(row: dict[str, Any], lookback: int) -> dict[str, Any]:
    lookback_map = row.get("entry_sentiment_by_lookback") if isinstance(row.get("entry_sentiment_by_lookback"), dict) else {}
    payload = lookback_map.get(str(lookback))
    if isinstance(payload, dict):
        return payload
    return {}


def _effective_thresholds(baseline_params: dict[str, Any], shadow_params: dict[str, Any]) -> dict[str, float]:
    result: dict[str, float] = {}
    for base_name, relax_name in BASELINE_RELAXABLE_FIELDS.items():
        base_value = _num(baseline_params.get(base_name))
        relax = _num(shadow_params.get(relax_name))
        result[base_name] = max(0.0, base_value - relax)
    return result


def _baseline_selected_count(rows: Sequence[dict[str, Any]], baseline_params: dict[str, Any]) -> int:
    count = 0
    for row in rows:
        if str(row.get("sample_scope") or "") == "fake_rebound":
            continue
        if bool(row.get("dormancy_days_missing")):
            continue
        if bool(row.get("blocked")):
            continue
        if bool(baseline_params.get("require_attention_release")) and not _boolish(row.get("attention_release")):
            continue
        if _num(row.get("dormancy_days")) < _num(baseline_params.get("dormancy_days_min")):
            continue
        if _num(row.get("event_breadth")) < _num(baseline_params.get("min_event_breadth")):
            continue
        if _num(row.get("chip_cooling")) < _num(baseline_params.get("chip_cooling_min")):
            continue
        if _num(row.get("effective_score")) < _num(baseline_params.get("effective_min")):
            continue
        if _num(row.get("second_wave_score")) < _num(baseline_params.get("second_wave_score_threshold")):
            continue
        count += 1
    return count


def optimize_sentiment_shadow_parameters(
    samples: Sequence[dict[str, Any]],
    horizons: tuple[int, ...] = (3, 5, 10),
    parameter_space: SentimentShadowParameterSpace | None = None,
    max_combinations: int = 80000,
    allow_excessive: bool = False,
    max_workers: int = 1,
    parallel_backend: str = "process",
    baseline_params: dict[str, Any] | None = None,
    top_n_walk_forward: int = 200,
    top_n_neighborhood: int = 50,
    walk_forward_splits: int = 3,
    candidate_output_path: Path | str | None = None,
    keep_top_k: int = 5000,
) -> dict[str, Any]:
    import heapq

    started = time.perf_counter()
    space = parameter_space or SentimentShadowParameterSpace()
    candidates_params = space.expand(max_combinations=max_combinations, allow_excessive=allow_excessive)
    if not candidates_params:
        return _empty_result(space, horizons, baseline_params, max_workers, parallel_backend, started)
    if baseline_params is None:
        baseline_params = SecondWaveParameterSpace().defaults()
    samples_list = list(samples)
    baseline_metrics = _evaluate_baseline(samples_list, baseline_params, horizons)
    backend = _parallel_backend(parallel_backend)
    worker_count = _worker_count(max_workers, len(candidates_params), backend)
    effective_backend = _effective_backend(backend, worker_count, len(candidates_params))
    chunksize = _chunksize(len(candidates_params), worker_count, effective_backend)

    top_k = max(int(keep_top_k or 0), max(1, top_n_walk_forward) * 3, max(1, top_n_neighborhood) * 6)
    heap: list[tuple[float, float, str, int, dict[str, Any]]] = []
    total_candidates = 0
    output_path = Path(candidate_output_path) if candidate_output_path else None
    summary_counters = {
        "precision_hold_count": 0,
        "recall_lift_count": 0,
        "hard_constraint_pass_count": 0,
        "any_selected_count": 0,
    }
    baseline_precision_slack = float(baseline_metrics.get("resurrection_precision") or 0.0) - 0.05
    baseline_recall_ref = float(baseline_metrics.get("resurrection_recall") or 0.0)
    for index, item in enumerate(
        _stream_candidate_results(
            candidates_params,
            samples_list,
            horizons,
            baseline_metrics,
            baseline_params,
            worker_count,
            effective_backend,
            chunksize,
        )
    ):
        total_candidates += 1
        _score_candidate_in_place(item, baseline_metrics)
        metrics_ref = item.get("metrics") or {}
        if int(metrics_ref.get("selected_count") or 0) > 0:
            summary_counters["any_selected_count"] += 1
        if float(metrics_ref.get("resurrection_precision") or 0.0) >= baseline_precision_slack:
            summary_counters["precision_hold_count"] += 1
        if float(metrics_ref.get("resurrection_recall") or 0.0) > baseline_recall_ref:
            summary_counters["recall_lift_count"] += 1
        if _passes_hard_constraints(item, baseline_metrics):
            summary_counters["hard_constraint_pass_count"] += 1
        key = _heap_key(item, index)
        if len(heap) < top_k:
            heapq.heappush(heap, key + (item,))
        else:
            heapq.heappushpop(heap, key + (item,))

    top_candidates = sorted((entry[-1] for entry in heap), key=lambda c: (float(c["score"]), _tiebreaker_key(c)), reverse=True)
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as output_fh:
            for item in top_candidates:
                output_fh.write(json.dumps(item, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
    for rank, item in enumerate(top_candidates, start=1):
        item["rank"] = rank

    top_walk = top_candidates[: max(1, top_n_walk_forward)]
    _apply_walk_forward(top_walk, samples_list, baseline_params, horizons, walk_forward_splits)
    _rerank_after_walk_forward(top_walk, baseline_metrics)
    top_walk.sort(key=lambda item: (float(item["score"]), _tiebreaker_key(item)), reverse=True)
    top_neighborhood = top_walk[: max(1, top_n_neighborhood)]
    _apply_neighborhood_stability(top_neighborhood, space, candidates_params, samples_list, horizons, baseline_metrics, baseline_params)
    top_neighborhood.sort(key=lambda item: (float(item["score"]), _tiebreaker_key(item)), reverse=True)
    for index, item in enumerate(top_neighborhood, start=1):
        item["rank"] = index

    profiles = _build_profiles(top_candidates, top_neighborhood, baseline_metrics)
    valid_candidates = sum(1 for item in top_candidates if _passes_hard_constraints(item, baseline_metrics))
    optimization_status = "valid" if any(profile.get("qualifies_hard_constraints") for profile in profiles.values() if profile) else "no_stable_window"
    if total_candidates == 0:
        optimization_status = "invalid_for_optimization"
    elapsed = max(1e-9, time.perf_counter() - started)
    execution = {
        "backend": effective_backend,
        "max_workers": worker_count,
        "candidate_count": total_candidates,
        "chunksize": int(chunksize),
        "elapsed_seconds": round(float(elapsed), 6),
        "candidate_per_second": round(float(total_candidates / elapsed), 6) if total_candidates else 0.0,
    }
    return {
        "strategy": STRATEGY_NAME,
        "phase": PHASE_LABEL,
        "shadow_only": True,
        "can_apply": False,
        "candidate_count": total_candidates,
        "valid_candidate_count": int(valid_candidates),
        "optimization_status": optimization_status,
        "baseline_metrics": baseline_metrics,
        "baseline_params": {k: v for k, v in baseline_params.items() if k != "params_hash"},
        "top_candidates": top_neighborhood,
        "candidates": top_candidates,
        "profiles": profiles,
        "execution": execution,
        "parameter_groups": space.groups(),
        "candidate_output_path": str(output_path) if output_path is not None else "",
        "keep_top_k": int(top_k),
        "candidate_summary_counters": summary_counters,
    }


def _heap_key(item: dict[str, Any], index: int) -> tuple[float, float, str, int]:
    score = float(item.get("score") or 0.0)
    tiebreak = float((item.get("metrics") or {}).get("avg_leader_excess") or 0.0)
    params_hash = str(item.get("params_hash") or "")
    return (score, tiebreak, params_hash, index)


def _score_candidate_in_place(item: dict[str, Any], baseline_metrics: dict[str, Any]) -> None:
    _apply_composite_score([item], baseline_metrics)


def _empty_result(
    space: SentimentShadowParameterSpace,
    horizons: tuple[int, ...],
    baseline_params: dict[str, Any] | None,
    max_workers: int,
    parallel_backend: str,
    started: float,
) -> dict[str, Any]:
    return {
        "strategy": STRATEGY_NAME,
        "phase": PHASE_LABEL,
        "shadow_only": True,
        "can_apply": False,
        "candidate_count": 0,
        "valid_candidate_count": 0,
        "optimization_status": "invalid_for_optimization",
        "baseline_metrics": {},
        "baseline_params": dict(baseline_params or {}),
        "top_candidates": [],
        "candidates": [],
        "profiles": {name: None for name in PROFILE_NAMES},
        "execution": {
            "backend": _parallel_backend(parallel_backend),
            "max_workers": max(1, int(max_workers or 1)),
            "candidate_count": 0,
            "chunksize": 0,
            "elapsed_seconds": round(float(max(1e-9, time.perf_counter() - started)), 6),
            "candidate_per_second": 0.0,
        },
        "parameter_groups": space.groups(),
    }


def _stream_candidate_results(
    candidates_params: Sequence[dict[str, Any]],
    samples: Sequence[dict[str, Any]],
    horizons: tuple[int, ...],
    baseline_metrics: dict[str, Any],
    baseline_params: dict[str, Any],
    max_workers: int,
    backend: str,
    chunksize: int,
) -> Iterable[dict[str, Any]]:
    slim_samples = [_project_sample_slim(row) for row in samples]
    if backend == "process":
        with ProcessPoolExecutor(
            max_workers=max_workers,
            initializer=_init_process_worker,
            initargs=(slim_samples, horizons, baseline_metrics, baseline_params),
        ) as executor:
            for result in executor.map(
                _candidate_result_from_process,
                candidates_params,
                chunksize=max(1, chunksize),
            ):
                yield result
        return
    if backend == "thread":
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            args = (
                (params, slim_samples, horizons, baseline_metrics, baseline_params)
                for params in candidates_params
            )
            for result in executor.map(_candidate_from_args, args):
                yield result
        return
    for params in candidates_params:
        yield _candidate_result(params, slim_samples, horizons, baseline_metrics, baseline_params)


def _init_process_worker(
    samples: Sequence[dict[str, Any]],
    horizons: tuple[int, ...],
    baseline_metrics: dict[str, Any],
    baseline_params: dict[str, Any],
) -> None:
    global _PROCESS_WORKER_CONTEXT
    _PROCESS_WORKER_CONTEXT = {
        "samples": list(samples),
        "horizons": tuple(horizons),
        "baseline_metrics": dict(baseline_metrics),
        "baseline_params": dict(baseline_params),
    }


def _candidate_result_from_process(params: dict[str, Any]) -> dict[str, Any]:
    if _PROCESS_WORKER_CONTEXT is None:
        raise RuntimeError("sentiment shadow process worker not initialized")
    return _candidate_result(
        params,
        _PROCESS_WORKER_CONTEXT["samples"],
        _PROCESS_WORKER_CONTEXT["horizons"],
        _PROCESS_WORKER_CONTEXT["baseline_metrics"],
        _PROCESS_WORKER_CONTEXT["baseline_params"],
    )


def _candidate_from_args(item: tuple[dict[str, Any], Sequence[dict[str, Any]], tuple[int, ...], dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    return _candidate_result(*item)


def _candidate_result(
    params: dict[str, Any],
    samples: Sequence[dict[str, Any]],
    horizons: tuple[int, ...],
    baseline_metrics: dict[str, Any],
    baseline_params: dict[str, Any],
) -> dict[str, Any]:
    selection = select_sentiment_shadow_rows(samples, params, baseline_params=baseline_params)
    metrics = _metrics(samples, selection["selected_rows"], horizons)
    trade_stats = _trade_stats(selection["selected_rows"])
    delta = _delta(metrics, baseline_metrics)
    risk_flags = _candidate_risk_flags(metrics, delta)
    return {
        "params_hash": str(params.get("params_hash") or ""),
        "params": {key: value for key, value in params.items() if key != "params_hash"},
        "strategy": STRATEGY_NAME,
        "shadow_only": True,
        "can_apply": False,
        "score": 0.0,
        "metrics": metrics,
        "baseline_metrics": baseline_metrics,
        "delta": delta,
        "trade_stats": trade_stats,
        "walk_forward": {"stability": 0.0, "splits": []},
        "neighborhood": {"score_std": 0.0, "samples": []},
        "shadow_rescued_count": int(selection["shadow_rescued_count"]),
        "baseline_selected_count": int(selection["baseline_selected_count"]),
        "risk_flags": risk_flags,
        "filter_waterfall": {
            "input_rows": int(selection["input_count"]),
            "selected_rows": int(selection["selected_count"]),
            "rejected_by": selection["rejected_by"],
            "rejected_by_primary": selection["rejected_by_primary"],
            "effective_thresholds": selection["effective_thresholds"],
        },
    }


def _metrics(all_rows: Sequence[dict[str, Any]], selected: Sequence[dict[str, Any]], horizons: tuple[int, ...]) -> dict[str, Any]:
    positive_res = [row for row in all_rows if str(row.get("sample_scope") or "") in {"resurrection", "dormant_candidate"} and _primary_excess(row) > 0.02]
    selected_ids = {_identity(row) for row in selected}
    selected_positive = [row for row in selected if _primary_excess(row) > 0.02]
    false_positive = [row for row in selected if _primary_excess(row) <= 0.0]
    fake_rows = [row for row in all_rows if str(row.get("sample_scope") or "") == "fake_rebound"]
    fake_selected = [row for row in selected if str(row.get("sample_scope") or "") == "fake_rebound"]
    missed = [row for row in positive_res if _identity(row) not in selected_ids]
    returns = [_primary_excess(row) for row in selected]
    horizon_metrics: dict[str, dict[str, Any]] = {}
    for horizon in horizons:
        label = f"T+{int(horizon)}"
        h_rows = [row for row in selected if str(row.get("horizon") or "") == label]
        horizon_metrics[label] = {
            "selected_count": len(h_rows),
            "avg_leader_excess": round(_avg([_num(row.get("excess_return_leader")) for row in h_rows]), 6),
            "hit_rate": round(sum(1 for row in h_rows if _primary_excess(row) > 0.02) / len(h_rows), 6) if h_rows else 0.0,
            "max_drawdown": round(min([_num(row.get("max_drawdown")) for row in h_rows] + [0.0]), 6),
        }
    precision = len(selected_positive) / len(selected) if selected else 0.0
    recall = (len(positive_res) - len(missed)) / len(positive_res) if positive_res else 0.0
    fake_filter = 1.0 - (len(fake_selected) / len(fake_rows)) if fake_rows else 1.0
    return {
        "sample_count": len(all_rows),
        "selected_count": len(selected),
        "positive_selected_count": len(selected_positive),
        "false_positive_count": len(false_positive),
        "resurrection_positive_count": len(positive_res),
        "resurrection_precision": round(precision, 6),
        "resurrection_recall": round(recall, 6),
        "fake_rebound_filter_rate": round(max(0.0, min(1.0, fake_filter)), 6),
        "missed_count": len(missed),
        "avg_leader_excess": round(_avg([_num(row.get("excess_return_leader")) for row in selected]), 6),
        "avg_sector_excess": round(_avg([_num(row.get("excess_return_sector")) for row in selected]), 6),
        "avg_primary_excess": round(_avg(returns), 6),
        "mean_excess_return": round(_avg(returns), 6),
        "total_excess_return": round(sum(returns), 6),
        "hit_rate": round(len(selected_positive) / len(selected), 6) if selected else 0.0,
        "win_rate": round(len(selected_positive) / len(selected), 6) if selected else 0.0,
        "max_drawdown": round(min([_num(row.get("max_drawdown")) for row in selected] + [0.0]), 6),
        "horizon_metrics": horizon_metrics,
    }


def _trade_stats(selected: Sequence[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in selected:
        key = "|".join([str(row.get("theme_id") or ""), str(row.get("triggered_at") or "")[:10]])
        groups.setdefault(key, []).append(row)
    group_returns = [_avg([_primary_excess(row) for row in group]) for group in groups.values()]
    wins = [v for v in group_returns if v > 0.02]
    return {
        "trade_count": len(groups),
        "win_count": len(wins),
        "win_rate": round(len(wins) / len(groups), 6) if groups else 0.0,
        "mean_excess_return": round(_avg(group_returns), 6),
        "total_excess_return": round(sum(group_returns), 6),
        "best_trade_return": round(max(group_returns) if group_returns else 0.0, 6),
        "worst_trade_return": round(min(group_returns) if group_returns else 0.0, 6),
    }


def _evaluate_baseline(samples: Sequence[dict[str, Any]], baseline_params: dict[str, Any], horizons: tuple[int, ...]) -> dict[str, Any]:
    baseline_selected = _baseline_selected_rows(samples, baseline_params)
    metrics = _metrics(samples, baseline_selected, horizons)
    trade_stats = _trade_stats(baseline_selected)
    return {**metrics, "trade_count": trade_stats["trade_count"]}


def _baseline_selected_rows(samples: Sequence[dict[str, Any]], baseline_params: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in samples:
        if str(row.get("sample_scope") or "") == "fake_rebound":
            continue
        if bool(row.get("dormancy_days_missing")):
            continue
        if bool(row.get("blocked")):
            continue
        if bool(baseline_params.get("require_attention_release")) and not _boolish(row.get("attention_release")):
            continue
        if _num(row.get("dormancy_days")) < _num(baseline_params.get("dormancy_days_min")):
            continue
        if _num(row.get("event_breadth")) < _num(baseline_params.get("min_event_breadth")):
            continue
        if _num(row.get("chip_cooling")) < _num(baseline_params.get("chip_cooling_min")):
            continue
        if _num(row.get("effective_score")) < _num(baseline_params.get("effective_min")):
            continue
        if _num(row.get("second_wave_score")) < _num(baseline_params.get("second_wave_score_threshold")):
            continue
        rows.append(row)
    return rows


def _apply_composite_score(candidates: list[dict[str, Any]], baseline_metrics: dict[str, Any]) -> None:
    baseline_precision = float(baseline_metrics.get("resurrection_precision") or 0.0)
    baseline_recall = float(baseline_metrics.get("resurrection_recall") or 0.0)
    baseline_drawdown = abs(float(baseline_metrics.get("max_drawdown") or 0.0))
    baseline_trades = int(baseline_metrics.get("trade_count") or 0)
    for item in candidates:
        metrics = item.get("metrics") or {}
        precision = float(metrics.get("resurrection_precision") or 0.0)
        recall = float(metrics.get("resurrection_recall") or 0.0)
        drawdown = abs(float(metrics.get("max_drawdown") or 0.0))
        avg_leader = float(metrics.get("avg_leader_excess") or 0.0)
        fake_filter = float(metrics.get("fake_rebound_filter_rate") or 0.0)
        recall_delta = recall - baseline_recall
        precision_hold = 1.0 if precision >= baseline_precision - 0.05 else 0.0
        trade_count = int(item.get("trade_stats", {}).get("trade_count") or 0)
        trade_ceiling = max(30, baseline_trades * 3)
        trade_penalty = 0.0 if trade_count <= trade_ceiling else min(0.30, (trade_count - trade_ceiling) / max(1, trade_ceiling) * 0.15)
        walk_stability = float(item.get("walk_forward", {}).get("stability") or 0.0)
        neighborhood_score = 1.0 - min(1.0, float(item.get("neighborhood", {}).get("score_std") or 0.0) / 0.15)
        score = (
            0.30 * _bounded(recall_delta / 0.10)
            + 0.20 * precision_hold
            + 0.15 * _bounded(walk_stability)
            + 0.10 * _bounded(neighborhood_score)
            + 0.10 * _bounded(avg_leader / 0.10)
            + 0.10 * _bounded(fake_filter)
            + 0.05 * _bounded(1.0 - drawdown / 0.20)
            - trade_penalty
        )
        item["score"] = round(max(0.0, min(1.0, score)), 6)
        item["delta"]["recall_delta"] = round(float(recall_delta), 6)
        item["delta"]["precision_delta"] = round(float(precision - baseline_precision), 6)
        item["delta"]["drawdown_delta"] = round(float(drawdown - baseline_drawdown), 6)
        item["delta"]["trade_count_delta"] = int(trade_count - baseline_trades)


def _delta(metrics: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    return {
        "recall_delta": round(float(metrics.get("resurrection_recall", 0.0)) - float(baseline.get("resurrection_recall", 0.0)), 6),
        "precision_delta": round(float(metrics.get("resurrection_precision", 0.0)) - float(baseline.get("resurrection_precision", 0.0)), 6),
        "drawdown_delta": round(abs(float(metrics.get("max_drawdown", 0.0))) - abs(float(baseline.get("max_drawdown", 0.0))), 6),
        "avg_leader_excess_delta": round(float(metrics.get("avg_leader_excess", 0.0)) - float(baseline.get("avg_leader_excess", 0.0)), 6),
        "trade_count_delta": int(metrics.get("selected_count", 0)) - int(baseline.get("selected_count", 0)),
    }


def _passes_hard_constraints(item: dict[str, Any], baseline_metrics: dict[str, Any]) -> bool:
    metrics = item.get("metrics") or {}
    baseline_precision = float(baseline_metrics.get("resurrection_precision") or 0.0)
    baseline_recall = float(baseline_metrics.get("resurrection_recall") or 0.0)
    baseline_drawdown = abs(float(baseline_metrics.get("max_drawdown") or 0.0))
    if float(metrics.get("resurrection_precision") or 0.0) < baseline_precision - 0.05:
        return False
    if float(metrics.get("resurrection_recall") or 0.0) <= baseline_recall:
        return False
    if abs(float(metrics.get("max_drawdown") or 0.0)) > baseline_drawdown + 0.03:
        return False
    trade_count = int(item.get("trade_stats", {}).get("trade_count") or 0)
    if trade_count > max(30, int(baseline_metrics.get("trade_count") or 0) * 3):
        return False
    walk = item.get("walk_forward") or {}
    splits = walk.get("splits") or []
    if len(splits) > 1 and float(walk.get("stability") or 0.0) < 0.45:
        return False
    return True


def _apply_walk_forward(
    candidates: list[dict[str, Any]],
    samples: Sequence[dict[str, Any]],
    baseline_params: dict[str, Any],
    horizons: tuple[int, ...],
    splits: int,
) -> None:
    if splits <= 1 or not samples:
        return
    ordered = sorted(samples, key=lambda row: str(row.get("triggered_at") or ""))
    chunk_size = max(1, (len(ordered) + splits - 1) // splits)
    chunks = [ordered[i:i + chunk_size] for i in range(0, len(ordered), chunk_size)]
    for item in candidates:
        params = dict(item["params"])
        split_payload: list[dict[str, Any]] = []
        scores: list[float] = []
        for index, chunk in enumerate(chunks, start=1):
            selection = select_sentiment_shadow_rows(chunk, params, baseline_params=baseline_params)
            metrics = _metrics(chunk, selection["selected_rows"], horizons)
            score = metrics["hit_rate"] * 0.5 + metrics["fake_rebound_filter_rate"] * 0.25 + _bounded(metrics["avg_primary_excess"] / 0.10) * 0.25
            scores.append(score)
            split_payload.append({
                "index": index,
                "score": round(float(score), 6),
                "selected_count": metrics["selected_count"],
                "hit_rate": metrics["hit_rate"],
            })
        dispersion = pstdev(scores) if len(scores) > 1 else 0.0
        stability = max(0.0, min(1.0, _avg(scores) - dispersion))
        item["walk_forward"] = {"stability": round(float(stability), 6), "splits": split_payload}


def _rerank_after_walk_forward(candidates: list[dict[str, Any]], baseline_metrics: dict[str, Any]) -> None:
    _apply_composite_score(candidates, baseline_metrics)


def _apply_neighborhood_stability(
    candidates: list[dict[str, Any]],
    space: SentimentShadowParameterSpace,
    all_candidates_params: Sequence[dict[str, Any]],
    samples: Sequence[dict[str, Any]],
    horizons: tuple[int, ...],
    baseline_metrics: dict[str, Any],
    baseline_params: dict[str, Any],
) -> None:
    if not candidates:
        return
    definitions = space.definitions
    for item in candidates:
        neighbors: list[float] = [float(item["score"])]
        params = dict(item["params"])
        for definition in definitions:
            values = list(definition.values)
            if len(values) <= 1:
                continue
            current = params.get(definition.name, definition.default)
            try:
                current_index = values.index(current)
            except ValueError:
                current_index = 0
            for offset in (-1, 1):
                target = current_index + offset
                if target < 0 or target >= len(values):
                    continue
                neighbor_params = dict(params)
                neighbor_params[definition.name] = values[target]
                neighbor_params["params_hash"] = _params_hash(neighbor_params)
                candidate_neighbor = _candidate_result(neighbor_params, samples, horizons, baseline_metrics, baseline_params)
                _apply_composite_score([candidate_neighbor], baseline_metrics)
                neighbors.append(float(candidate_neighbor["score"]))
        std = pstdev(neighbors) if len(neighbors) > 1 else 0.0
        item["neighborhood"] = {
            "score_std": round(float(std), 6),
            "sample_count": len(neighbors),
        }
    _apply_composite_score(candidates, baseline_metrics)


def _build_profiles(
    all_candidates: list[dict[str, Any]],
    top_neighborhood: list[dict[str, Any]],
    baseline_metrics: dict[str, Any],
) -> dict[str, dict[str, Any] | None]:
    if not top_neighborhood:
        return {name: None for name in PROFILE_NAMES}

    def _profile(item: dict[str, Any] | None, qualifies: bool) -> dict[str, Any] | None:
        if item is None:
            return None
        return {
            "profile_name": item.get("_profile_name") or "",
            "strategy": STRATEGY_NAME,
            "shadow_only": True,
            "can_apply": False,
            "qualifies_hard_constraints": bool(qualifies),
            "params_hash": item["params_hash"],
            "params": item["params"],
            "score": item["score"],
            "metrics": item["metrics"],
            "baseline_metrics": baseline_metrics,
            "delta": item["delta"],
            "trade_stats": item.get("trade_stats"),
            "walk_forward": item.get("walk_forward"),
            "neighborhood": item.get("neighborhood"),
            "risk_flags": item.get("risk_flags"),
            "shadow_rescued_count": int(item.get("shadow_rescued_count") or 0),
        }

    hard_pool = [item for item in top_neighborhood if _passes_hard_constraints(item, baseline_metrics)]
    profiles: dict[str, dict[str, Any] | None] = {}
    best_pool = hard_pool or top_neighborhood
    best_shadow = max(best_pool, key=lambda item: float(item["score"]), default=None)
    if best_shadow is not None:
        best_shadow["_profile_name"] = "best_shadow"
    profiles["best_shadow"] = _profile(best_shadow, qualifies=bool(hard_pool))

    def _pick_top(pool: list[dict[str, Any]], key, name: str) -> dict[str, Any] | None:
        if not pool:
            return None
        winner = max(pool, key=key)
        winner["_profile_name"] = name
        return winner

    best_precision = _pick_top([c for c in top_neighborhood if float(c["delta"].get("precision_delta") or 0.0) >= 0.0] or top_neighborhood, lambda c: float(c["score"]), "best_precision_hold")
    profiles["best_precision_hold"] = _profile(best_precision, qualifies=_passes_hard_constraints(best_precision, baseline_metrics) if best_precision else False)

    best_recall = _pick_top(top_neighborhood, lambda c: (float(c["delta"].get("recall_delta") or 0.0), float(c["score"])), "best_recall_lift")
    profiles["best_recall_lift"] = _profile(best_recall, qualifies=_passes_hard_constraints(best_recall, baseline_metrics) if best_recall else False)

    best_low_dd = _pick_top(top_neighborhood, lambda c: (-abs(float(c["metrics"].get("max_drawdown") or 0.0)), float(c["score"])), "best_low_drawdown")
    profiles["best_low_drawdown"] = _profile(best_low_dd, qualifies=_passes_hard_constraints(best_low_dd, baseline_metrics) if best_low_dd else False)

    best_balanced = _pick_top(top_neighborhood, lambda c: (float(c["score"]) + float(c["metrics"].get("resurrection_precision") or 0.0) * 0.2 + float(c["metrics"].get("resurrection_recall") or 0.0) * 0.2), "best_balanced")
    profiles["best_balanced"] = _profile(best_balanced, qualifies=_passes_hard_constraints(best_balanced, baseline_metrics) if best_balanced else False)
    return profiles


def _candidate_risk_flags(metrics: dict[str, Any], delta: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    if int(metrics.get("selected_count") or 0) == 0:
        flags.append("no_selected_samples")
    if float(delta.get("precision_delta") or 0.0) < -0.05:
        flags.append("precision_degraded")
    if float(delta.get("drawdown_delta") or 0.0) > 0.03:
        flags.append("drawdown_worsened")
    if float(delta.get("recall_delta") or 0.0) <= 0.0:
        flags.append("no_recall_lift")
    return flags


def _tiebreaker_key(item: dict[str, Any]) -> tuple[float, str]:
    metrics = item.get("metrics") or {}
    return (float(metrics.get("avg_leader_excess") or 0.0), str(item.get("params_hash") or ""))


def run_sentiment_shadow_backtest(
    project_root: Path | str,
    config_path: Path | str,
    start_date: str = "",
    end_date: str = "",
    horizons: tuple[int, ...] = (3, 5, 10),
    sample_scope: str = "all",
    optimizer_mode: str = "coarse_to_fine",
    max_combinations: int = 80000,
    stage_a_samples: int = 20000,
    top_n_walk_forward: int = 200,
    top_n_neighborhood: int = 50,
    max_workers: int = 10,
    parallel_backend: str = "process",
    allow_excessive: bool = False,
    baseline_params_path: Path | str | None = None,
    seed: int = 20260703,
    auto_fill_data: bool = False,
    fill_daily: bool = True,
    fill_real_limit_pool: bool = True,
    fill_review: bool = False,
    fill_candidate_ticks: bool = False,
    trade_root: Path | str | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    from themeflow.backtest.replay import replay_outcomes_from_market
    from themeflow.core.archive import atomic_write_json, read_jsonl
    from themeflow.market.benchmark import (
        benchmark_candidates_from_config,
        benchmark_min_rows_from_config,
        resolve_benchmark_status,
    )
    from themeflow.market.limit_structure import LimitStructureReader
    from themeflow.second_wave.data_health import audit_shadow_data_readiness
    from themeflow.second_wave.samples import (
        audit_second_wave_data,
        build_second_wave_samples,
        discover_second_wave_signals,
        load_second_wave_feature_context,
        normalize_second_wave_signal,
        write_jsonl,
    )

    def emit(stage: str, percent: int, message: str = "", **extra: Any) -> None:
        if progress is None:
            return
        try:
            progress({"stage": stage, "percent": max(0, min(100, int(percent))), "message": message, **extra})
        except Exception:  # pragma: no cover - progress is fire-and-forget
            pass

    started_iso = datetime.now(timezone.utc).isoformat()
    root = Path(project_root)
    config = _read_json_file(Path(config_path))
    reports_root = Path(config.get("reports_root") or root / "reports")
    market_root = Path(config.get("market_root") or "")
    feature_context = load_second_wave_feature_context(root, config)
    run_id = "shadow_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = reports_root / "backtest" / "sentiment_shadow" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    emit("start", 1, "初始化情绪影子回测", run_id=run_id, run_dir=str(run_dir))

    resolved_start, resolved_end, date_source = _resolve_date_range(reports_root, start_date, end_date)
    data_root = _data_root_from_market_root(market_root)
    emit("data_health", 4, "审计 Phase 1.5 数据完整性", start=resolved_start, end=resolved_end)
    preflight_audit = audit_shadow_data_readiness(
        data_root=data_root,
        market_root=market_root,
        reports_root=reports_root,
        start_date=resolved_start,
        end_date=resolved_end,
        trade_root=Path(trade_root) if trade_root else Path(r"C:\share\trade"),
        project_root=root,
        auto_fill=auto_fill_data,
        fill_daily=fill_daily,
        fill_real_limit_pool=fill_real_limit_pool,
        fill_review=fill_review,
        fill_candidate_ticks=fill_candidate_ticks,
        output_path=run_dir / "sentiment_shadow_data_preflight.json",
    )
    emit("discover_signals", 8, "发现二波信号", start=resolved_start, end=resolved_end, date_source=date_source)
    source_signals_raw = discover_second_wave_signals(reports_root, start_date=resolved_start, end_date=resolved_end, sample_scope=sample_scope)
    source_signals = [
        normalized
        for signal in source_signals_raw
        for normalized in [normalize_second_wave_signal(signal, feature_context=feature_context)]
        if normalized
    ]
    source_signals, trading_day_filter_audit = _filter_non_trading_source_signals(source_signals, market_root, resolved_start, resolved_end)
    source_signals_path = run_dir / "sentiment_shadow_source_signals.jsonl"
    write_jsonl(source_signals_path, source_signals)

    baseline_params, baseline_source = _load_baseline_params(baseline_params_path)

    benchmark_status: dict[str, Any] = {}
    outcomes_by_horizon: dict[int, list[dict[str, Any]]] = {int(h): [] for h in horizons}
    if source_signals and market_root.exists():
        emit("replay_outcomes", 12, "回放 outcome", horizons=[f"T+{int(h)}" for h in horizons])
        bench_candidates = benchmark_candidates_from_config(config)
        benchmark_status = resolve_benchmark_status(market_root, bench_candidates, min_rows=benchmark_min_rows_from_config(config))
        benchmark_code = str(benchmark_status.get("code") or (bench_candidates[0] if bench_candidates else "000001"))
        bars_cache: dict[str, list[dict[str, Any]]] = {}
        for idx, horizon in enumerate(horizons, start=1):
            outcome_path = run_dir / f"sentiment_shadow_outcomes_T{int(horizon)}.jsonl"
            emit("replay_outcomes", 12 + int(10 * idx / max(1, len(horizons))), f"回放 T+{int(horizon)}")
            replay_outcomes_from_market(
                source_signals_path,
                market_root,
                outcome_path,
                benchmark_code=benchmark_code,
                horizon_days=int(horizon),
                signals=source_signals,
                bars_cache=bars_cache,
            )
            outcomes_by_horizon[int(horizon)] = [row for row in read_jsonl(outcome_path) if isinstance(row, dict)]

    limit_end = resolved_end or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    limit_start = _shift_start_date(resolved_start, days=90) if resolved_start else limit_end
    structures: list[LimitUpStructure] = []
    if market_root.exists():
        emit("read_limit_structures", 25, "读取涨停结构", start=limit_start, end=limit_end)
        reader = LimitStructureReader(market_root, real_sidecar_root=data_root / "qtfw" / "sidecar" / "real" / "limit_pool")
        structures = reader.read_range(limit_start, limit_end)
    emit("build_feature_index", 32, "构建情绪特征索引", structures_count=len(structures))

    lookbacks = _lookbacks_from_space(SentimentShadowParameterSpace())
    feature_index = build_sentiment_feature_index(structures, lookbacks=lookbacks) if structures else {}
    emit("attach_features", 35, "样本 attach 情绪特征")
    all_samples = build_second_wave_samples(source_signals, outcomes_by_horizon, horizons=horizons, sample_scope=sample_scope, feature_context=feature_context)
    enriched_samples = attach_sentiment_features(all_samples, feature_index)

    space = SentimentShadowParameterSpace()
    combinations_total = space.combinations_count()
    if combinations_total > max_combinations and not allow_excessive:
        emit("evaluate_candidates", 40, "Latin hypercube sampling", combinations=combinations_total, cap=max_combinations)

    emit("baseline", 45, "计算基线指标")
    emit("evaluate_candidates", 50, "遍历参数组合")
    candidates_path = run_dir / "sentiment_shadow_candidate_params.jsonl"
    optimization = optimize_sentiment_shadow_parameters(
        enriched_samples,
        horizons=horizons,
        parameter_space=space,
        max_combinations=max_combinations,
        allow_excessive=allow_excessive,
        max_workers=max_workers,
        parallel_backend=parallel_backend,
        baseline_params=baseline_params,
        top_n_walk_forward=top_n_walk_forward,
        top_n_neighborhood=top_n_neighborhood,
        candidate_output_path=candidates_path,
    )

    emit("rank", 80, "排序候选参数")
    data_audit = _build_data_audit(
        structures=structures,
        enriched_samples=enriched_samples,
        source_signals=source_signals,
        baseline_params=baseline_params,
        baseline_source=baseline_source,
        horizons=horizons,
        resolved_start=resolved_start,
        resolved_end=resolved_end,
        date_source=date_source,
    )
    data_audit["formal_sample_audit"] = audit_second_wave_data(enriched_samples, horizons=horizons)
    data_audit["benchmark_status"] = benchmark_status
    data_audit["outcomes_by_horizon"] = {f"T+{int(h)}": len(rows) for h, rows in outcomes_by_horizon.items()}
    data_audit["source_signals_path"] = str(source_signals_path)
    data_audit["preflight_data_health"] = preflight_audit
    data_audit["limit_structure_source_priority"] = ["real_limit_pool", "daily_proxy"]
    data_audit["trading_day_filter"] = trading_day_filter_audit

    finished_iso = datetime.now(timezone.utc).isoformat()
    recommendation = {
        "strategy": STRATEGY_NAME,
        "phase": PHASE_LABEL,
        "shadow_only": True,
        "can_apply": False,
        "run_id": run_id,
        "generated_at": finished_iso,
        "started_at": started_iso,
        "start_date": resolved_start,
        "end_date": resolved_end,
        "date_range_source": date_source,
        "horizons": [f"T+{int(item)}" for item in horizons],
        "sample_scope": sample_scope,
        "optimizer_mode": optimizer_mode,
        "seed": int(seed),
        "optimization_status": optimization["optimization_status"],
        "optimization_blockers": _blockers_for_status(optimization, data_audit),
        "candidate_count": optimization["candidate_count"],
        "valid_candidate_count": optimization["valid_candidate_count"],
        "candidate_summary_counters": optimization.get("candidate_summary_counters") or {},
        "keep_top_k": optimization.get("keep_top_k", 0),
        "baseline_metrics": optimization["baseline_metrics"],
        "baseline_params": optimization["baseline_params"],
        "baseline_source": baseline_source,
        "profiles": optimization["profiles"],
        "top_candidates": _top_candidates_for_report(optimization["top_candidates"]),
        "execution": optimization["execution"],
        "parameter_groups": optimization["parameter_groups"],
        "data_audit": data_audit,
        "known_biases": _known_biases_summary(),
    }
    recommendation_path = atomic_write_json(run_dir / "sentiment_shadow_recommendation.json", recommendation)
    audit_path = atomic_write_json(run_dir / "sentiment_shadow_data_audit.json", data_audit)
    attribution_path = run_dir / "sentiment_shadow_attribution.md"
    attribution_path.write_text(_attribution_markdown(recommendation), encoding="utf-8")

    emit("completed", 100, "情绪影子回测完成", status=optimization["optimization_status"])
    return {
        "run_id": run_id,
        "strategy": STRATEGY_NAME,
        "shadow_only": True,
        "can_apply": False,
        "status": optimization["optimization_status"],
        "run_dir": str(run_dir),
        "recommendation_path": str(recommendation_path),
        "candidate_params_path": str(candidates_path),
        "data_audit_path": str(audit_path),
        "attribution_path": str(attribution_path),
        "candidate_count": optimization["candidate_count"],
        "valid_candidate_count": optimization["valid_candidate_count"],
    }


def _resolve_date_range(reports_root: Path, start_date: str, end_date: str) -> tuple[str, str, str]:
    if start_date and end_date:
        return start_date, end_date, "cli"
    detected_start, detected_end = _auto_detect_date_range(reports_root)
    resolved_start = start_date or detected_start
    resolved_end = end_date or detected_end
    source = "cli" if (start_date and end_date) else "auto_detected"
    return resolved_start, resolved_end, source


def _auto_detect_date_range(reports_root: Path) -> tuple[str, str]:
    dates: set[str] = set()
    if reports_root.exists():
        for base in ("daily", "intraday"):
            root = reports_root / base
            if not root.exists():
                continue
            for candidate in root.iterdir():
                name = candidate.name
                if _is_date(name):
                    dates.add(name)
                    continue
                # intraday nested one level
                if base == "intraday" and candidate.is_dir():
                    for inner in candidate.iterdir():
                        if _is_date(candidate.name):
                            dates.add(candidate.name)
    if not dates:
        return "", ""
    sorted_dates = sorted(dates)
    return sorted_dates[0], sorted_dates[-1]


def _is_date(value: str) -> bool:
    return len(value) == 10 and value[4] == "-" and value[7] == "-"


def _shift_start_date(value: str, days: int) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return value
    return (parsed - timedelta(days=days)).strftime("%Y-%m-%d")


def _lookbacks_from_space(space: SentimentShadowParameterSpace) -> tuple[int, ...]:
    for definition in space.definitions:
        if definition.name == "sentiment_lookback_days":
            return tuple(int(v) for v in definition.values)
    return (3, 5, 10)


def _load_baseline_params(path: Path | str | None) -> tuple[dict[str, Any], str]:
    if path:
        source_path = Path(path)
        if source_path.exists():
            payload = _read_json_file(source_path)
            merged = SecondWaveParameterSpace().defaults()
            merged.update({k: v for k, v in payload.items() if k in merged})
            return merged, "cli_file"
    return SecondWaveParameterSpace().defaults(), "defaults"


def _load_outcomes_by_horizon(reports_root: Path, start_date: str, end_date: str, horizons: tuple[int, ...]) -> dict[int, list[dict[str, Any]]]:
    from themeflow.core.archive import read_jsonl

    result: dict[int, list[dict[str, Any]]] = {int(h): [] for h in horizons}
    if not reports_root.exists():
        return result
    for horizon in horizons:
        pattern = f"daily/*/outcomes_T{int(horizon)}.jsonl"
        for path in sorted(reports_root.glob(pattern)):
            for row in read_jsonl(path):
                if isinstance(row, dict):
                    result[int(horizon)].append(row)
    return result


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _data_root_from_market_root(market_root: Path) -> Path:
    if market_root.name.lower() == "market":
        return market_root.parent
    if (market_root / "market").exists():
        return market_root
    return market_root.parent


def _filter_non_trading_source_signals(
    source_signals: Sequence[dict[str, Any]],
    market_root: Path | str,
    start_date: str,
    end_date: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    trading_days = _trading_days_from_market(Path(market_root), start_date, end_date)
    if not trading_days:
        return list(source_signals), {
            "enabled": False,
            "reason": "trading_calendar_unavailable",
            "excluded_count": 0,
            "excluded_by_date": {},
        }
    filtered: list[dict[str, Any]] = []
    excluded: Counter[str] = Counter()
    for row in source_signals:
        day = _date_part(str(row.get("triggered_at") or row.get("entry_date") or ""))
        if day and day not in trading_days:
            excluded[day] += 1
            continue
        filtered.append(row)
    return filtered, {
        "enabled": True,
        "calendar_source": str(Path(market_root) / "d"),
        "trading_days_count": len(trading_days),
        "excluded_count": sum(excluded.values()),
        "excluded_by_date": dict(sorted(excluded.items())),
        "policy": "exclude_non_trading_day_signals",
    }


def _trading_days_from_market(market_root: Path, start_date: str, end_date: str) -> set[str]:
    start = _parse_date_for_filter(start_date)
    end = _parse_date_for_filter(end_date)
    daily_root = market_root / "d"
    if not daily_root.exists():
        return set()
    days: set[str] = set()
    for path in daily_root.glob("*.csv"):
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
        except OSError:
            continue
        if not lines:
            continue
        header = [part.strip().lower() for part in lines[0].split(",")]
        date_index = header.index("datetime") if "datetime" in header else 0
        close_index = header.index("close") if "close" in header else -1
        for line in lines[1:]:
            parts = line.split(",")
            if len(parts) <= date_index:
                continue
            day = parts[date_index][:10]
            if not _is_date(day):
                continue
            if start and day < start:
                continue
            if end and day > end:
                continue
            if close_index >= 0 and len(parts) > close_index:
                try:
                    if float(parts[close_index]) <= 0:
                        continue
                except ValueError:
                    continue
            days.add(day)
    return days


def _parse_date_for_filter(value: str) -> str:
    text = str(value or "").strip()
    return text[:10] if _is_date(text[:10]) else ""


def _build_data_audit(
    structures: Sequence[LimitUpStructure],
    enriched_samples: Sequence[dict[str, Any]],
    source_signals: Sequence[dict[str, Any]],
    baseline_params: dict[str, Any],
    baseline_source: str,
    horizons: tuple[int, ...],
    resolved_start: str,
    resolved_end: str,
    date_source: str,
) -> dict[str, Any]:
    partial = sum(1 for item in structures if item.data_quality == "partial")
    insufficient = sum(1 for item in structures if item.data_quality in {"insufficient", "missing"})
    proxy = sum(1 for item in structures if item.is_proxy)
    proxy_ratio = round(proxy / len(structures), 6) if structures else 0.0
    date_coverage = sorted({str(item.date) for item in structures if str(item.date)})
    samples_with_sentiment = sum(1 for row in enriched_samples if row.get("entry_sentiment_date"))
    date_histogram: Counter[str] = Counter(str(row.get("triggered_at") or "")[:10] for row in enriched_samples if row.get("triggered_at"))
    theme_histogram: Counter[str] = Counter(str(row.get("theme_id") or "") for row in enriched_samples if row.get("theme_id"))
    warnings: list[str] = []
    top_days_total = sum(count for _, count in date_histogram.most_common(3))
    if enriched_samples and top_days_total / max(1, len(enriched_samples)) > 0.4:
        warnings.append("date_concentration_top3_over_40pct")
    top_themes_total = sum(count for _, count in theme_histogram.most_common(3))
    if enriched_samples and top_themes_total / max(1, len(enriched_samples)) > 0.5:
        warnings.append("theme_concentration_top3_over_50pct")
    if not structures:
        warnings.append("no_limit_structures_available")
    if not enriched_samples:
        warnings.append("no_samples_available")
    return {
        "start_date": resolved_start,
        "end_date": resolved_end,
        "date_range_source": date_source,
        "horizons": [f"T+{int(h)}" for h in horizons],
        "structures_count": len(structures),
        "partial_count": int(partial),
        "insufficient_count": int(insufficient),
        "proxy_ratio": proxy_ratio,
        "date_coverage_count": len(date_coverage),
        "date_coverage_first": date_coverage[0] if date_coverage else "",
        "date_coverage_last": date_coverage[-1] if date_coverage else "",
        "source_signals_count": len(source_signals),
        "samples_count": len(enriched_samples),
        "samples_with_sentiment_date_count": int(samples_with_sentiment),
        "samples_missing_sentiment_date_count": max(0, len(enriched_samples) - samples_with_sentiment),
        "date_histogram_top": [{"date": key, "count": int(value)} for key, value in date_histogram.most_common(10)],
        "theme_histogram_top": [{"theme_id": key, "count": int(value)} for key, value in theme_histogram.most_common(10) if key],
        "baseline_params": {k: v for k, v in baseline_params.items() if k != "params_hash"},
        "baseline_source": baseline_source,
        "known_biases": _known_biases_summary(),
        "warnings": warnings,
    }


def _known_biases_summary() -> dict[str, str]:
    return {
        "look_ahead_reason": "entry_sentiment_date uses T-day limit-up structure. Real limit_pool is still an after-the-fact daily structure, so it validates the sentiment window but not exact intraday observability at trigger time.",
        "source_priority_reason": "limit-up structure prefers qtfw real_limit_pool when available and falls back to daily CSV proxy only for dates without real sidecar coverage.",
        "level2_missing_reason": "historical Level-2/order-book queues are unavailable; exact queue position, seal queue changes, and fill probability cannot be reconstructed.",
    }


def _blockers_for_status(optimization: dict[str, Any], data_audit: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    if optimization.get("optimization_status") == "invalid_for_optimization":
        blockers.append("no_candidates_evaluated")
    if optimization.get("optimization_status") == "no_stable_window":
        blockers.append("no_candidate_passes_hard_constraints")
    warnings = data_audit.get("warnings") or []
    for warning in warnings:
        if warning not in blockers:
            blockers.append(warning)
    return blockers


def _top_candidates_for_report(top: Sequence[dict[str, Any]], limit: int = 50) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for item in list(top)[:limit]:
        payload.append({
            "params_hash": item["params_hash"],
            "params": item["params"],
            "score": item["score"],
            "metrics": item["metrics"],
            "baseline_metrics": item.get("baseline_metrics"),
            "delta": item.get("delta"),
            "trade_stats": item.get("trade_stats"),
            "walk_forward": item.get("walk_forward"),
            "neighborhood": item.get("neighborhood"),
            "risk_flags": item.get("risk_flags"),
            "shadow_only": True,
            "can_apply": False,
            "shadow_rescued_count": int(item.get("shadow_rescued_count") or 0),
        })
    return payload


def _attribution_markdown(recommendation: dict[str, Any]) -> str:
    audit = recommendation.get("data_audit") or {}
    profiles = recommendation.get("profiles") or {}
    baseline = recommendation.get("baseline_metrics") or {}
    best = profiles.get("best_shadow") or {}
    best_metrics = best.get("metrics") if isinstance(best, dict) else {}
    execution = recommendation.get("execution") or {}
    lines: list[str] = []
    lines.append(f"# Sentiment Shadow Backtest {recommendation.get('run_id', '')}")
    lines.append("")
    lines.append(f"- Phase: {recommendation.get('phase', '')}")
    lines.append(f"- Period: {recommendation.get('start_date') or '-'} to {recommendation.get('end_date') or '-'} ({recommendation.get('date_range_source', '-')})")
    lines.append(f"- Horizons: {', '.join(recommendation.get('horizons') or [])}")
    lines.append(f"- Samples: {audit.get('samples_count', 0)} (with sentiment: {audit.get('samples_with_sentiment_date_count', 0)})")
    lines.append(f"- Proxy ratio: {audit.get('proxy_ratio', 0)}")
    lines.append(f"- Optimization status: **{recommendation.get('optimization_status', '')}**")
    if recommendation.get("optimization_blockers"):
        lines.append(f"- Blockers: {', '.join(recommendation.get('optimization_blockers') or [])}")
    lines.append("")
    lines.append("## Baseline metrics")
    lines.append(f"- Precision: {baseline.get('resurrection_precision', 0)}")
    lines.append(f"- Recall: {baseline.get('resurrection_recall', 0)}")
    lines.append(f"- Avg leader excess: {baseline.get('avg_leader_excess', 0)}")
    lines.append(f"- Max drawdown: {baseline.get('max_drawdown', 0)}")
    lines.append(f"- Trade count: {baseline.get('trade_count', 0)}")
    lines.append("")
    if best_metrics:
        lines.append("## best_shadow")
        lines.append(f"- Qualifies hard constraints: {best.get('qualifies_hard_constraints', False)}")
        lines.append(f"- Score: {best.get('score', 0)}")
        lines.append(f"- Precision: {best_metrics.get('resurrection_precision', 0)}")
        lines.append(f"- Recall: {best_metrics.get('resurrection_recall', 0)}")
        lines.append(f"- Avg leader excess: {best_metrics.get('avg_leader_excess', 0)}")
        lines.append(f"- Max drawdown: {best_metrics.get('max_drawdown', 0)}")
        delta = best.get("delta") or {}
        lines.append(f"- Delta recall/precision/drawdown/trades: {delta.get('recall_delta', 0)} / {delta.get('precision_delta', 0)} / {delta.get('drawdown_delta', 0)} / {delta.get('trade_count_delta', 0)}")
        lines.append(f"- Walk-forward stability: {(best.get('walk_forward') or {}).get('stability', 0)}")
        lines.append(f"- Neighborhood std: {(best.get('neighborhood') or {}).get('score_std', 0)}")
        lines.append("")
    lines.append("## Execution")
    lines.append(f"- Backend: {execution.get('backend', '-')}")
    lines.append(f"- Max workers: {execution.get('max_workers', 0)}")
    lines.append(f"- Candidates: {execution.get('candidate_count', 0)}")
    lines.append(f"- Elapsed: {execution.get('elapsed_seconds', 0)}s")
    lines.append(f"- Candidates/sec: {execution.get('candidate_per_second', 0)}")
    lines.append("")
    lines.append("**此结果为影子验证，不可应用到正式系统。**")
    lines.append("")
    biases = recommendation.get("known_biases") or {}
    if biases:
        lines.append("## Known biases")
        for key, value in biases.items():
            lines.append(f"- {key}: {value}")
    return "\n".join(lines) + "\n"


def _parallel_backend(value: str) -> str:
    backend = str(value or "process").strip().lower()
    return backend if backend in PARALLEL_BACKENDS else "process"


def _effective_backend(requested: str, max_workers: int, candidate_count: int) -> str:
    backend = _parallel_backend(requested)
    if backend == "serial" or int(max_workers or 1) <= 1 or int(candidate_count or 0) <= 1:
        return "serial"
    return backend


def _worker_count(requested: int, candidate_count: int, backend: str) -> int:
    try:
        value = int(requested)
    except (TypeError, ValueError):
        value = 1
    if value <= 0 or _parallel_backend(backend) == "serial":
        value = 1
    return max(1, min(value, max(1, candidate_count)))


def _chunksize(candidate_count: int, max_workers: int, backend: str) -> int:
    if backend != "process" or candidate_count <= 0 or max_workers <= 1:
        return 0
    return max(1, min(500, candidate_count // (max_workers * 8) or 1))


def _identity(row: dict[str, Any]) -> str:
    return "|".join([str(row.get("signal_id") or ""), str(row.get("horizon") or "")])


def _primary_excess(row: dict[str, Any]) -> float:
    return _num(row.get("excess_return_leader")) * 0.6 + _num(row.get("excess_return_sector")) * 0.4


def _avg(values: Iterable[float]) -> float:
    values_list = [float(v) for v in values]
    return mean(values_list) if values_list else 0.0


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _num(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _boolish(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value) > 0
    if value is None:
        return False
    return str(value).strip().lower() in {"true", "yes", "1", "release", "released"}





