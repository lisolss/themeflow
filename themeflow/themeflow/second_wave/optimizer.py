from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timedelta
from statistics import mean, pstdev
from typing import Any

from themeflow.second_wave.parameters import SecondWaveParameterSpace, params_hash


PROFILE_NAMES = (
    "best_second_wave",
    "best_precision",
    "best_recall",
    "best_fake_rebound_filter",
    "best_low_drawdown",
    "best_balanced",
    "best_strict",
)
TRADE_DETAIL_LIMIT = 50
MISSED_ATTRIBUTION_EXAMPLE_LIMIT = 20
PARALLEL_BACKENDS = {"process", "thread", "serial"}
_PROCESS_WORKER_CONTEXT: tuple[list[dict[str, Any]], list[dict[str, Any]], tuple[int, ...], str, int] | None = None


def select_second_wave_rows(rows: list[dict[str, Any]], params: dict[str, Any]) -> dict[str, Any]:
    selected, rejected_by = _select_rows(rows, params)
    return {
        "input_count": len(rows),
        "selected_count": len(selected),
        "selected_rows": selected,
        "rejected_by": {key: int(value) for key, value in rejected_by.items() if value},
        "rejected_by_primary": _primary_rejections(rejected_by),
    }


def optimize_second_wave_parameters(
    samples: list[dict[str, Any]],
    horizons: tuple[int, ...] = (3, 5, 10),
    optimizer_mode: str = "coarse_to_fine",
    max_combinations: int = 20000,
    walk_forward_splits: int = 3,
    parameter_space: SecondWaveParameterSpace | None = None,
    allow_excessive: bool = False,
    max_workers: int = 0,
    parallel_backend: str = "process",
) -> dict[str, Any]:
    space = parameter_space or SecondWaveParameterSpace()
    expansion = space.expand(mode=optimizer_mode, max_combinations=max_combinations, allow_excessive=allow_excessive)
    complete_samples = [row for row in samples if str(row.get("data_status") or "") == "complete"]
    requested_backend = _parallel_backend(parallel_backend)
    if expansion["blocked"]:
        return {
            "strategy": "second_wave",
            "optimizer_mode": optimizer_mode,
            "candidate_count": 0,
            "optimization_status": "invalid_for_optimization",
            "optimization_blockers": list(expansion["blockers"]),
            "optimization_risk_flags": [],
            "scoring_rows_count": 0,
            "complete_rows_count": len(complete_samples),
            "valid_candidate_count": 0,
            "parameter_groups": expansion["parameter_groups"],
            "parameter_search": expansion["parameter_search"],
            "top_candidates": [],
            "candidates": [],
            "profiles": {},
            "pareto": [],
            "execution": _execution_info(1, 0, "serial", 0),
            "search_stages": [],
        }
    if not complete_samples:
        return {
            "strategy": "second_wave",
            "optimizer_mode": optimizer_mode,
            "candidate_count": 0,
            "optimization_status": "invalid_for_optimization",
            "optimization_blockers": ["insufficient_complete_samples"],
            "optimization_risk_flags": [],
            "scoring_rows_count": 0,
            "complete_rows_count": 0,
            "valid_candidate_count": 0,
            "parameter_groups": expansion["parameter_groups"],
            "parameter_search": expansion["parameter_search"],
            "top_candidates": [],
            "candidates": [],
            "profiles": {},
            "pareto": [],
            "execution": _execution_info(1, 0, "serial", 0),
            "search_stages": [],
        }

    worker_count = _worker_count(max_workers, len(expansion["candidates"]), requested_backend)
    effective_backend = _effective_backend(requested_backend, worker_count, len(expansion["candidates"]))
    chunksize = _candidate_chunksize(len(expansion["candidates"]), worker_count, effective_backend)
    search_stages: list[dict[str, Any]] = []
    if optimizer_mode == "successive_halving":
        coarse_candidates = _evaluate_candidate_params(
            expansion["candidates"],
            samples,
            complete_samples,
            horizons,
            optimizer_mode,
            walk_forward_splits,
            worker_count,
            effective_backend,
        )
        coarse_candidates = _sort_candidates(coarse_candidates)
        keep_count = min(len(coarse_candidates), max(3, len(coarse_candidates) // 3))
        kept = coarse_candidates[:keep_count]
        search_stages.append({
            "stage": "coarse",
            "candidate_count": len(coarse_candidates),
            "kept_count": keep_count,
            "backend": effective_backend,
            "max_workers": worker_count,
            "chunksize": chunksize,
        })
        fine_params = _successive_halving_fine_params(kept, space, expansion["candidates"], max_combinations)
        fine_worker_count = _worker_count(max_workers, len(fine_params), requested_backend)
        fine_backend = _effective_backend(requested_backend, fine_worker_count, len(fine_params))
        fine_chunksize = _candidate_chunksize(len(fine_params), fine_worker_count, fine_backend)
        fine_candidates = _evaluate_candidate_params(
            fine_params,
            samples,
            complete_samples,
            horizons,
            optimizer_mode,
            walk_forward_splits,
            fine_worker_count,
            fine_backend,
        )
        worker_count = max(worker_count, fine_worker_count)
        if effective_backend == "serial" and fine_backend != "serial":
            effective_backend = fine_backend
            chunksize = fine_chunksize
        search_stages.append({
            "stage": "fine",
            "candidate_count": len(fine_params),
            "kept_from_previous": keep_count,
            "backend": fine_backend,
            "max_workers": fine_worker_count,
            "chunksize": fine_chunksize,
        })
        candidates = _dedupe_candidate_results([*coarse_candidates, *fine_candidates])
    else:
        candidates = _evaluate_candidate_params(
            expansion["candidates"],
            samples,
            complete_samples,
            horizons,
            optimizer_mode,
            walk_forward_splits,
            worker_count,
            effective_backend,
        )
        search_stages.append({
            "stage": "full_grid" if optimizer_mode == "full_grid" else "coarse",
            "candidate_count": len(candidates),
            "backend": effective_backend,
            "max_workers": worker_count,
            "chunksize": chunksize,
        })
    candidates = _sort_candidates(candidates)
    for index, item in enumerate(candidates, start=1):
        item["rank"] = index
        item["recommendation_rank"] = index
    audit = _optimization_audit(samples, candidates, horizons)
    global_flags = list(audit["blockers"])
    profiles = _profiles(candidates, global_flags)
    pareto = _pareto(candidates)
    return {
        "strategy": "second_wave",
        "optimizer_mode": optimizer_mode,
        "candidate_count": len(candidates),
        "optimization_status": "valid" if not audit["blockers"] else "invalid_for_optimization",
        "optimization_blockers": audit["blockers"],
        "optimization_risk_flags": audit["risk_flags"],
        "scoring_rows_count": audit["scoring_rows_count"],
        "complete_rows_count": audit["complete_rows_count"],
        "valid_candidate_count": audit["valid_candidate_count"],
        "parameter_groups": expansion["parameter_groups"],
        "parameter_search": expansion["parameter_search"],
        "top_candidates": candidates[:50],
        "candidates": candidates,
        "profiles": profiles,
        "pareto": pareto,
        "execution": _execution_info(worker_count, len(candidates), effective_backend, chunksize),
        "search_stages": search_stages,
    }


def _evaluate_candidate_params(
    candidate_params: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    complete_samples: list[dict[str, Any]],
    horizons: tuple[int, ...],
    optimizer_mode: str,
    walk_forward_splits: int,
    max_workers: int,
    parallel_backend: str,
) -> list[dict[str, Any]]:
    effective_backend = _effective_backend(parallel_backend, max_workers, len(candidate_params))
    if effective_backend == "process":
        chunksize = _candidate_chunksize(len(candidate_params), max_workers, effective_backend)
        with ProcessPoolExecutor(
            max_workers=max_workers,
            initializer=_init_candidate_worker,
            initargs=(samples, complete_samples, horizons, optimizer_mode, walk_forward_splits),
        ) as executor:
            return list(executor.map(_candidate_result_from_process, candidate_params, chunksize=chunksize))
    args = [(params, samples, complete_samples, horizons, optimizer_mode, walk_forward_splits) for params in candidate_params]
    if effective_backend == "thread":
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            return list(executor.map(_candidate_result_from_args, args))
    return [_candidate_result(*item) for item in args]


def _candidate_result_from_args(
    item: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], tuple[int, ...], str, int],
) -> dict[str, Any]:
    return _candidate_result(*item)


def _init_candidate_worker(
    samples: list[dict[str, Any]],
    complete_samples: list[dict[str, Any]],
    horizons: tuple[int, ...],
    optimizer_mode: str,
    walk_forward_splits: int,
) -> None:
    global _PROCESS_WORKER_CONTEXT
    _PROCESS_WORKER_CONTEXT = (samples, complete_samples, horizons, optimizer_mode, walk_forward_splits)


def _candidate_result_from_process(params: dict[str, Any]) -> dict[str, Any]:
    if _PROCESS_WORKER_CONTEXT is None:
        raise RuntimeError("second wave process worker is not initialized")
    samples, complete_samples, horizons, optimizer_mode, walk_forward_splits = _PROCESS_WORKER_CONTEXT
    return _candidate_result(params, samples, complete_samples, horizons, optimizer_mode, walk_forward_splits)


def _sort_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(candidates, key=lambda item: (float(item["score"]), _strictness_key(item["params"]), str(item["params_hash"])), reverse=True)


def _dedupe_candidate_results(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        key = str(item.get("params_hash") or "")
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _successive_halving_fine_params(
    kept: list[dict[str, Any]],
    space: SecondWaveParameterSpace,
    existing: list[dict[str, Any]],
    max_combinations: int,
) -> list[dict[str, Any]]:
    by_hash = {str(item.get("params_hash") or ""): item for item in existing}
    tunable = [item for item in space.definitions if len(item.fine_values) > 1 and item.can_apply]
    for candidate in kept:
        base = dict(candidate.get("params") or {})
        for definition in tunable:
            current = base.get(definition.name, definition.default)
            values = _nearby_values(current, definition.fine_values)
            for value in values:
                params = {**base, definition.name: value}
                params["params_hash"] = params_hash({key: params[key] for key in sorted(params)})
                by_hash.setdefault(str(params["params_hash"]), params)
                if len(by_hash) >= max_combinations:
                    return list(by_hash.values())
    return list(by_hash.values())


def _nearby_values(current: Any, values: tuple[Any, ...]) -> list[Any]:
    options = list(values)
    if current not in options:
        return [current, *options[:2]]
    index = options.index(current)
    start = max(0, index - 1)
    end = min(len(options), index + 2)
    return options[start:end]


def _candidate_result(
    params: dict[str, Any],
    samples: list[dict[str, Any]],
    complete: list[dict[str, Any]],
    horizons: tuple[int, ...],
    optimizer_mode: str,
    walk_forward_splits: int,
) -> dict[str, Any]:
    selection = _selection_diagnostics(complete, params)
    selected = selection["selected"]
    rejected_by = selection["rejected_by"]
    metrics = _metrics(complete, selected, horizons, params=params, rejection_by_identity=selection["rejection_by_identity"])
    trade_stats = _trade_stats(selected)
    trades = _trade_rows(selected)
    walk = _walk_forward(complete, params, horizons, walk_forward_splits)
    penalties = {
        "missed_penalty": _bounded(metrics["missed_count"] / max(1, metrics["resurrection_positive_count"])) * float(params.get("missed_penalty_weight", 0.08)),
        "drawdown_penalty": _bounded(abs(metrics["max_drawdown"]) / 0.20) * float(params.get("drawdown_penalty_weight", 0.07)),
        "late_signal_penalty": _bounded(_avg([_number(row.get("late_signal_penalty")) for row in selected])) * float(params.get("late_signal_penalty_weight", 0.04)),
        "walk_forward_penalty": 0.12 if walk["stability"] < 0.45 and len(walk["splits"]) > 1 else 0.0,
    }
    score = (
        _bounded(metrics["avg_leader_excess"] / 0.12) * float(params.get("leader_excess_weight", 0.30))
        + _bounded(metrics["avg_sector_excess"] / 0.08) * float(params.get("sector_excess_weight", 0.20))
        + _bounded(metrics["resurrection_precision"]) * float(params.get("precision_weight", 0.20))
        + _bounded(metrics["fake_rebound_filter_rate"]) * float(params.get("fake_rebound_filter_weight", 0.15))
        + _bounded(metrics["resurrection_recall"]) * 0.12
        + _bounded(walk["stability"]) * 0.08
        - sum(penalties.values())
    )
    risk_flags = _candidate_risk_flags(metrics, walk)
    return {
        "params_hash": str(params.get("params_hash") or ""),
        "params": {key: value for key, value in params.items() if key != "params_hash"},
        "strategy": "second_wave",
        "optimizer_mode": optimizer_mode,
        "search_round": "coarse" if optimizer_mode != "full_grid" else "full_grid",
        "score": round(max(0.0, min(1.0, score)), 6),
        "second_wave_score": round(max(0.0, min(1.0, score)), 6),
        "avg_leader_excess": metrics["avg_leader_excess"],
        "avg_sector_excess": metrics["avg_sector_excess"],
        "mean_excess_return": metrics["mean_excess_return"],
        "avg_excess_return": metrics["avg_excess_return"],
        "total_excess_return": metrics["total_excess_return"],
        "win_rate": metrics["win_rate"],
        "resurrection_precision": metrics["resurrection_precision"],
        "resurrection_recall": metrics["resurrection_recall"],
        "fake_rebound_filter_rate": metrics["fake_rebound_filter_rate"],
        "missed_count": metrics["missed_count"],
        "max_drawdown": metrics["max_drawdown"],
        "sample_count": len(samples),
        "usable_count": metrics["usable_count"],
        "selected_count": metrics["selected_count"],
        "trade_count": trade_stats["trade_count"],
        "trade_stats": trade_stats,
        "trades": trades,
        "metrics": metrics,
        "missed_attribution": metrics["missed_attribution"],
        "walk_forward": walk,
        "penalties": {key: round(value, 6) for key, value in penalties.items()},
        "risk_flags": risk_flags,
        "can_apply": not risk_flags,
        "filter_waterfall": {
            "input_rows": len(samples),
            "complete_rows": len(complete),
            "selected_rows": len(selected),
            "rejected_by": {key: int(value) for key, value in rejected_by.items() if value},
            "rejected_by_primary": _primary_rejections(rejected_by),
            "missed_count": metrics["missed_count"],
            "missed_rejected_by": metrics["missed_rejected_by"],
            "missed_rejected_by_primary": metrics["missed_rejected_by_primary"],
        },
    }


def _select_rows(rows: list[dict[str, Any]], params: dict[str, Any]) -> tuple[list[dict[str, Any]], Counter[str]]:
    selection = _selection_diagnostics(rows, params)
    return selection["selected"], selection["rejected_by"]


def _selection_diagnostics(rows: list[dict[str, Any]], params: dict[str, Any]) -> dict[str, Any]:
    selected: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    rejection_by_identity: dict[str, str] = {}
    for row in rows:
        reason = _row_rejection_reason(row, params)
        if reason:
            rejected[reason] += 1
            rejection_by_identity[_sample_identity(row)] = reason
            continue
        selected.append(row)
    capped, cap_rejected, cap_rejection_by_identity = _apply_daily_caps_with_rejections(selected, params)
    rejected.update(cap_rejected)
    rejection_by_identity.update(cap_rejection_by_identity)
    return {"selected": capped, "rejected_by": rejected, "rejection_by_identity": rejection_by_identity}


def _row_rejection_reason(row: dict[str, Any], params: dict[str, Any]) -> str:
    if str(row.get("sample_scope") or "") == "fake_rebound":
        return "fake_rebound_scope"
    if bool(row.get("dormancy_days_missing")):
        return "missing_dormancy_days"
    if _number(row.get("dormancy_days")) < float(params.get("dormancy_days_min", 0)):
        return "dormancy_days_min"
    max_days = float(params.get("dormancy_days_max", 9999))
    if _number(row.get("dormancy_days")) > max_days:
        return "dormancy_days_max"
    if _number(row.get("event_reaction")) < float(params.get("min_event_reaction_rs", 0.0)):
        return "event_reaction"
    if _number(row.get("event_breadth")) < float(params.get("min_event_breadth", 0.0)):
        return "event_breadth"
    if _number(row.get("event_confirmed_count")) < float(params.get("min_event_confirmed_count", 0.0)):
        return "event_confirmed_count"
    if _number(row.get("pre_runup")) > float(params.get("pre_runup_max", 1.0)):
        return "pre_runup"
    if _number(row.get("chip_cooling")) < float(params.get("chip_cooling_min", 0.0)):
        return "chip_cooling"
    if _number(row.get("effective_score")) < float(params.get("effective_min", 0.0)):
        return "effective_score"
    if _number(row.get("historical_hit_rate")) < float(params.get("historical_hit_min", 0.0)):
        return "historical_hit_rate"
    if _number(row.get("history_sample_size")) < float(params.get("history_sample_min", 0.0)):
        return "history_sample_size"
    if bool(params.get("require_attention_release", False)) and not bool(row.get("attention_release")):
        return "attention_release"
    if bool(row.get("blocked")):
        return "blocked"
    if int(_number(row.get("theme_rank")) or 999) > int(params.get("theme_rank_max", 999)):
        return "theme_rank"
    if _number(row.get("capital_share")) < float(params.get("capital_share_min", 0.0)):
        return "capital_share"
    if _number(row.get("second_wave_score")) < float(params.get("second_wave_score_threshold", 0.0)):
        return "second_wave_score"
    return ""


def _apply_daily_caps(rows: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
    return _apply_daily_caps_with_rejections(rows, params)[0]


def _apply_daily_caps_with_rejections(rows: list[dict[str, Any]], params: dict[str, Any]) -> tuple[list[dict[str, Any]], Counter[str], dict[str, str]]:
    cap = max(1, int(params.get("max_second_wave_per_day", 9999)))
    p0_cap = max(1, int(params.get("max_p0_per_day", 9999)))
    by_day: Counter[str] = Counter()
    p0_by_day: Counter[str] = Counter()
    kept: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    rejection_by_identity: dict[str, str] = {}
    for row in sorted(rows, key=lambda item: (_number(item.get("second_wave_score")), _primary_excess(item)), reverse=True):
        day = str(row.get("triggered_at") or "")[:10]
        is_p0 = _number(row.get("second_wave_score")) >= float(params.get("p0_threshold", 0.75))
        if by_day[day] >= cap:
            rejected["max_second_wave_per_day"] += 1
            rejection_by_identity[_sample_identity(row)] = "max_second_wave_per_day"
            continue
        if is_p0 and p0_by_day[day] >= p0_cap:
            rejected["max_p0_per_day"] += 1
            rejection_by_identity[_sample_identity(row)] = "max_p0_per_day"
            continue
        by_day[day] += 1
        if is_p0:
            p0_by_day[day] += 1
        kept.append(row)
    return kept, rejected, rejection_by_identity


def _metrics(
    all_rows: list[dict[str, Any]],
    selected: list[dict[str, Any]],
    horizons: tuple[int, ...],
    params: dict[str, Any] | None = None,
    rejection_by_identity: dict[str, str] | None = None,
) -> dict[str, Any]:
    positive_res = [row for row in all_rows if str(row.get("sample_scope") or "") in {"resurrection", "dormant_candidate"} and _primary_excess(row) > 0.02]
    selected_ids = {_sample_identity(row) for row in selected}
    selected_positive = [row for row in selected if _primary_excess(row) > 0.02]
    false_positive = [row for row in selected if _primary_excess(row) <= 0.0]
    fake_rows = [row for row in all_rows if str(row.get("sample_scope") or "") == "fake_rebound"]
    fake_selected = [row for row in selected if str(row.get("sample_scope") or "") == "fake_rebound"]
    missed = [row for row in positive_res if _sample_identity(row) not in selected_ids]
    missed_attribution = _missed_attribution(missed, params or {}, rejection_by_identity or {})
    returns = [_primary_excess(row) for row in selected]
    horizon_metrics: dict[str, dict[str, Any]] = {}
    for horizon in horizons:
        label = f"T+{int(horizon)}"
        h_rows = [row for row in selected if str(row.get("horizon") or "") == label]
        horizon_metrics[label] = {
            "selected_count": len(h_rows),
            "avg_leader_excess": round(_avg([_number(row.get("excess_return_leader")) for row in h_rows]), 6),
            "avg_sector_excess": round(_avg([_number(row.get("excess_return_sector")) for row in h_rows]), 6),
            "hit_rate": round(sum(1 for row in h_rows if _primary_excess(row) > 0.02) / len(h_rows), 6) if h_rows else 0.0,
            "max_drawdown": round(min([_number(row.get("max_drawdown")) for row in h_rows] + [0.0]), 6),
        }
    precision = len(selected_positive) / len(selected) if selected else 0.0
    recall = (len(positive_res) - len(missed)) / len(positive_res) if positive_res else 0.0
    fake_filter = 1.0 - (len(fake_selected) / len(fake_rows)) if fake_rows else 1.0
    return {
        "sample_count": len(all_rows),
        "usable_count": len([row for row in all_rows if str(row.get("data_status") or "") == "complete"]),
        "selected_count": len(selected),
        "positive_selected_count": len(selected_positive),
        "false_positive_count": len(false_positive),
        "resurrection_positive_count": len(positive_res),
        "resurrection_precision": round(precision, 6),
        "resurrection_recall": round(recall, 6),
        "fake_rebound_filter_rate": round(max(0.0, min(1.0, fake_filter)), 6),
        "missed_count": len(missed),
        "missed_attribution": missed_attribution,
        "missed_rejected_by": missed_attribution["rejected_by"],
        "missed_rejected_by_primary": missed_attribution["rejected_by_primary"],
        "missed_examples": missed_attribution["examples"],
        "avg_leader_excess": round(_avg([_number(row.get("excess_return_leader")) for row in selected]), 6),
        "avg_sector_excess": round(_avg([_number(row.get("excess_return_sector")) for row in selected]), 6),
        "avg_primary_excess": round(_avg(returns), 6),
        "mean_excess_return": round(_avg(returns), 6),
        "avg_excess_return": round(_avg(returns), 6),
        "total_excess_return": round(sum(returns), 6),
        "hit_rate": round(len(selected_positive) / len(selected), 6) if selected else 0.0,
        "win_rate": round(len(selected_positive) / len(selected), 6) if selected else 0.0,
        "max_drawdown": round(min([_number(row.get("max_drawdown")) for row in selected] + [0.0]), 6),
        "horizon_metrics": horizon_metrics,
    }


def _trade_rows(selected: list[dict[str, Any]], limit: int = TRADE_DETAIL_LIMIT) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, group in enumerate(_trade_groups(selected)[:limit], start=1):
        row = group[0]
        entry_date = _trade_entry_date(row)
        target = _trade_target(row)
        exits = _trade_exit_rows(group, entry_date)
        primary_returns = [float(item["primary_excess_return"]) for item in exits]
        leader_returns = [float(item["leader_excess_return"]) for item in exits]
        sector_returns = [float(item["sector_excess_return"]) for item in exits]
        drawdowns = [float(item["max_drawdown"]) for item in exits]
        best_exit = max(exits, key=lambda item: float(item["primary_excess_return"])) if exits else {}
        worst_exit = min(exits, key=lambda item: float(item["primary_excess_return"])) if exits else {}
        rows.append({
            "trade_index": index,
            "trade_id": _trade_group_key(row),
            "signal_id": str(row.get("signal_id") or ""),
            "source_signal_ids": _trade_signal_ids(group),
            "theme_id": str(row.get("theme_id") or ""),
            "theme_name": str(row.get("theme_name") or row.get("display_name") or ""),
            "triggered_at": str(row.get("triggered_at") or ""),
            "entry_date": entry_date,
            "entry_time": str(row.get("triggered_at") or ""),
            "entry_action": "buy",
            "exit_action": "exit_scenarios",
            "target_type": target["target_type"],
            "target_kind": target["target_kind"],
            "target_name": target["target_name"],
            "weighting": "equal_weight",
            "components": target["components"],
            "component_count": len(target["components"]),
            "sector_components": target["sector_components"],
            "sector_component_count": len(target["sector_components"]),
            "sample_scope": str(row.get("sample_scope") or ""),
            "horizon": "/".join(item["horizon"] for item in exits if item.get("horizon")),
            "horizon_count": len(exits),
            "exit_date": str((exits[0] if exits else {}).get("exit_date") or ""),
            "leader_excess_return": round(_avg(leader_returns), 6),
            "sector_excess_return": round(_avg(sector_returns), 6),
            "primary_excess_return": round(_avg(primary_returns), 6),
            "max_drawdown": round(min(drawdowns + [0.0]), 6),
            "hit": _avg(primary_returns) > 0.02,
            "second_wave_score": round(_number(row.get("second_wave_score")), 6),
            "best_exit_horizon": str(best_exit.get("horizon") or ""),
            "best_exit_return": round(float(best_exit.get("primary_excess_return") or 0.0), 6),
            "worst_exit_horizon": str(worst_exit.get("horizon") or ""),
            "worst_exit_return": round(float(worst_exit.get("primary_excess_return") or 0.0), 6),
            "exits": exits,
        })
    return rows


def _trade_stats(selected: list[dict[str, Any]]) -> dict[str, Any]:
    groups = _trade_groups(selected)
    returns = [_trade_group_return(group) for group in groups]
    scenario_returns = [_primary_excess(row) for row in selected]
    wins = [value for value in returns if value > 0.02]
    losses = [value for value in returns if value <= 0.0]
    return {
        "trade_count": len(groups),
        "horizon_result_count": len(selected),
        "exit_scenario_count": len(selected),
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate": round(len(wins) / len(groups), 6) if groups else 0.0,
        "mean_excess_return": round(_avg(returns), 6),
        "avg_excess_return": round(_avg(returns), 6),
        "total_excess_return": round(sum(returns), 6),
        "scenario_mean_excess_return": round(_avg(scenario_returns), 6),
        "scenario_total_excess_return": round(sum(scenario_returns), 6),
        "avg_leader_excess": round(_avg([_number(row.get("excess_return_leader")) for row in selected]), 6),
        "avg_sector_excess": round(_avg([_number(row.get("excess_return_sector")) for row in selected]), 6),
        "max_drawdown": round(min([_number(row.get("max_drawdown")) for row in selected] + [0.0]), 6),
        "best_trade_return": round(max(returns) if returns else 0.0, 6),
        "worst_trade_return": round(min(returns) if returns else 0.0, 6),
        "best_exit_return": round(max(scenario_returns) if scenario_returns else 0.0, 6),
        "worst_exit_return": round(min(scenario_returns) if scenario_returns else 0.0, 6),
        "detail_limit": TRADE_DETAIL_LIMIT,
        "truncated": len(groups) > TRADE_DETAIL_LIMIT,
    }


def _trade_groups(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in _trade_sort(rows):
        groups.setdefault(_trade_group_key(row), []).append(row)
    return sorted(
        groups.values(),
        key=lambda group: (
            _trade_entry_date(group[0]),
            str(group[0].get("signal_id") or ""),
            str(group[0].get("theme_id") or ""),
        ),
    )


def _trade_group_key(row: dict[str, Any]) -> str:
    target = _trade_target(row)
    return "|".join([
        str(row.get("theme_id") or ""),
        _trade_entry_date(row),
        target["target_type"],
        ",".join(sorted(target["components"])),
    ])


def _trade_group_return(group: list[dict[str, Any]]) -> float:
    return _avg([_primary_excess(row) for row in group])


def _trade_signal_ids(group: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for row in group:
        signal_id = str(row.get("signal_id") or "").strip()
        if not signal_id or signal_id in seen:
            continue
        seen.add(signal_id)
        result.append(signal_id)
    return result


def _trade_target(row: dict[str, Any]) -> dict[str, Any]:
    leader_components = _string_list(row.get("leader_pool"))
    sector_components = _string_list(row.get("sector_equal_pool"))
    if leader_components:
        target_type = "leader_equal_basket"
        target_name = "leader_equal_basket"
        components = leader_components
    elif sector_components:
        target_type = "sector_equal_basket"
        target_name = "sector_equal_basket"
        components = sector_components
    else:
        target_type = "empty_basket"
        target_name = "empty_basket"
        components = []
    return {
        "target_type": target_type,
        "target_kind": "stock_equal_weight_basket",
        "target_name": target_name,
        "components": components,
        "sector_components": sector_components,
    }


def _trade_exit_rows(group: list[dict[str, Any]], fallback_entry_date: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _trade_sort(group):
        exit_row = _trade_exit_row(row, fallback_entry_date)
        key = "|".join([
            str(exit_row.get("horizon") or ""),
            str(exit_row.get("entry_date") or ""),
            str(exit_row.get("exit_date") or ""),
        ])
        if key in seen:
            continue
        seen.add(key)
        result.append(exit_row)
    return result


def _trade_exit_row(row: dict[str, Any], fallback_entry_date: str) -> dict[str, Any]:
    entry_date = _trade_entry_date(row) or fallback_entry_date
    exit_date = _trade_exit_date(row, entry_date)
    primary = _primary_excess(row)
    return {
        "horizon": str(row.get("horizon") or f"T+{int(_number(row.get('horizon_days')))}"),
        "horizon_days": int(_number(row.get("horizon_days"))),
        "entry_date": entry_date,
        "exit_date": exit_date,
        "exit_action": "sell_at_horizon_close",
        "data_status": str(row.get("data_status") or ""),
        "leader_equal_return": round(_number(row.get("leader_equal_return")), 6),
        "sector_equal_return": round(_number(row.get("sector_equal_return")), 6),
        "benchmark_return": round(_number(row.get("benchmark_return")), 6),
        "leader_excess_return": round(_number(row.get("excess_return_leader")), 6),
        "sector_excess_return": round(_number(row.get("excess_return_sector")), 6),
        "primary_excess_return": round(primary, 6),
        "max_drawdown": round(_number(row.get("max_drawdown")), 6),
        "hit": bool(row.get("hit")) or primary > 0.02,
    }


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if isinstance(value, tuple):
        return [str(item) for item in value if str(item or "").strip()]
    text = str(value or "").strip()
    if not text:
        return []
    return [item.strip() for item in text.split(",") if item.strip()]


def _trade_sort(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            _trade_entry_date(row),
            str(row.get("signal_id") or ""),
            int(_number(row.get("horizon_days"))),
            str(row.get("horizon") or ""),
        ),
    )


def _trade_entry_date(row: dict[str, Any]) -> str:
    return _date_part(str(row.get("entry_date") or row.get("triggered_at") or ""))


def _trade_exit_date(row: dict[str, Any], entry_date: str) -> str:
    value = _date_part(str(row.get("exit_date") or ""))
    if value:
        return value
    if not entry_date:
        return ""
    try:
        parsed = datetime.strptime(entry_date, "%Y-%m-%d")
    except ValueError:
        return ""
    return (parsed + timedelta(days=int(_number(row.get("horizon_days"))))).strftime("%Y-%m-%d")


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


def _walk_forward(rows: list[dict[str, Any]], params: dict[str, Any], horizons: tuple[int, ...], splits: int) -> dict[str, Any]:
    if not rows or splits <= 1:
        metrics = _metrics(rows, _select_rows(rows, params)[0], horizons)
        return {"stability": 1.0 if metrics["selected_count"] else 0.0, "splits": [{"index": 1, "score": metrics["hit_rate"], "selected_count": metrics["selected_count"]}]}
    ordered = sorted(rows, key=lambda row: str(row.get("triggered_at") or ""))
    chunk_size = max(1, (len(ordered) + splits - 1) // splits)
    split_rows = [ordered[index:index + chunk_size] for index in range(0, len(ordered), chunk_size)]
    scores: list[float] = []
    payload: list[dict[str, Any]] = []
    for index, chunk in enumerate(split_rows, start=1):
        selected = _select_rows(chunk, params)[0]
        metrics = _metrics(chunk, selected, horizons)
        score = metrics["hit_rate"] * 0.5 + metrics["fake_rebound_filter_rate"] * 0.25 + _bounded(metrics["avg_primary_excess"] / 0.10) * 0.25
        scores.append(score)
        payload.append({"index": index, "score": round(score, 6), "selected_count": metrics["selected_count"], "hit_rate": metrics["hit_rate"]})
    dispersion = pstdev(scores) if len(scores) > 1 else 0.0
    stability = max(0.0, min(1.0, _avg(scores) - dispersion))
    return {"stability": round(stability, 6), "splits": payload}


def _profiles(candidates: list[dict[str, Any]], global_flags: list[str]) -> dict[str, dict[str, Any]]:
    if not candidates:
        return {}
    selectors = {
        "best_second_wave": lambda item: float(item["score"]),
        "best_precision": lambda item: float(item["resurrection_precision"]),
        "best_recall": lambda item: float(item["resurrection_recall"]),
        "best_fake_rebound_filter": lambda item: float(item["fake_rebound_filter_rate"]),
        "best_low_drawdown": lambda item: -abs(float(item["max_drawdown"])),
        "best_balanced": lambda item: float(item["score"]) + float(item["resurrection_precision"]) * 0.2 + float(item["resurrection_recall"]) * 0.2,
        "best_strict": lambda item: _strictness_key(item["params"])[0] + float(item["score"]),
    }
    profiles: dict[str, dict[str, Any]] = {}
    for name, selector in selectors.items():
        item = max(candidates, key=lambda candidate: (selector(candidate), float(candidate["score"]), _strictness_key(candidate["params"])))
        risk_flags = list(item.get("risk_flags") or [])
        for flag in global_flags:
            if flag not in risk_flags:
                risk_flags.append(flag)
        profiles[name] = {
            "profile_name": name,
            "strategy": "second_wave",
            "params_hash": item["params_hash"],
            "params": item["params"],
            "score": item["score"],
            "second_wave_score": item["second_wave_score"],
            "metrics": item["metrics"],
            "walk_forward": item["walk_forward"],
            "risk_flags": risk_flags,
            "can_apply": not risk_flags,
            "rank": item.get("rank", 0),
            "avg_leader_excess": item["avg_leader_excess"],
            "avg_sector_excess": item["avg_sector_excess"],
            "mean_excess_return": item["mean_excess_return"],
            "avg_excess_return": item["avg_excess_return"],
            "total_excess_return": item["total_excess_return"],
            "win_rate": item["win_rate"],
            "resurrection_precision": item["resurrection_precision"],
            "resurrection_recall": item["resurrection_recall"],
            "fake_rebound_filter_rate": item["fake_rebound_filter_rate"],
            "missed_count": item["missed_count"],
            "max_drawdown": item["max_drawdown"],
            "sample_count": item["sample_count"],
            "usable_count": item["usable_count"],
            "selected_count": item["selected_count"],
            "trade_count": item.get("trade_count", item["selected_count"]),
            "trade_stats": dict(item.get("trade_stats") or {}),
            "trades": list(item.get("trades") or []),
            "missed_attribution": dict(item.get("missed_attribution") or {}),
            "filter_waterfall": dict(item.get("filter_waterfall") or {}),
            "primary_rejection": _primary_rejection_from_item(item),
        }
    return profiles


def _pareto(candidates: list[dict[str, Any]], limit: int = 30) -> list[dict[str, Any]]:
    front: list[dict[str, Any]] = []
    for item in candidates:
        dominated = False
        for other in candidates:
            if other is item:
                continue
            if _dominates(other, item):
                dominated = True
                break
        if not dominated:
            front.append(item)
    return front[:limit]


def _dominates(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_values = (
        float(left["avg_leader_excess"]),
        float(left["resurrection_precision"]),
        float(left["resurrection_recall"]),
        float(left["fake_rebound_filter_rate"]),
        -abs(float(left["max_drawdown"])),
    )
    right_values = (
        float(right["avg_leader_excess"]),
        float(right["resurrection_precision"]),
        float(right["resurrection_recall"]),
        float(right["fake_rebound_filter_rate"]),
        -abs(float(right["max_drawdown"])),
    )
    return all(lv >= rv for lv, rv in zip(left_values, right_values)) and any(lv > rv for lv, rv in zip(left_values, right_values))


def _candidate_risk_flags(metrics: dict[str, Any], walk: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    if metrics["selected_count"] == 0:
        flags.append("insufficient_scoring_samples")
    if metrics["avg_primary_excess"] > 0.08 and metrics["fake_rebound_filter_rate"] < 0.5:
        flags.append("high_return_poor_fake_rebound_filter")
    if metrics["selected_count"] >= 5 and len(walk.get("splits") or []) > 1 and float(walk.get("stability") or 0.0) < 0.35:
        flags.append("walk_forward_instability")
    return flags


def _optimization_audit(samples: list[dict[str, Any]], candidates: list[dict[str, Any]], horizons: tuple[int, ...]) -> dict[str, Any]:
    complete = [row for row in samples if str(row.get("data_status") or "") == "complete"]
    scoring = [row for row in complete if _number(row.get("event_reaction")) != 0.0 or _number(row.get("second_wave_score")) > 0.0]
    positive_candidates = [item for item in candidates if float(item.get("score") or 0.0) > 0.0 and int(item.get("selected_count") or 0) > 0]
    blockers: list[str] = []
    risks: list[str] = []
    if not scoring:
        blockers.append("insufficient_scoring_samples")
    if complete and all(bool(row.get("legacy_feature_fallback")) or str(row.get("feature_quality") or "") == "legacy" for row in complete):
        blockers.append("legacy_only_samples")
    immature = len([row for row in samples if str(row.get("data_status") or "") == "insufficient_future_data"])
    long_horizon_samples = [row for row in samples if int(row.get("horizon_days") or 0) >= 5]
    if long_horizon_samples and immature / max(1, len(long_horizon_samples)) > 0.6:
        if positive_candidates:
            risks.append("too_many_immature_outcomes")
        else:
            blockers.append("too_many_immature_outcomes")
    fake_count = sum(1 for row in samples if str(row.get("sample_scope") or "") == "fake_rebound")
    if samples and fake_count / len(samples) > 0.8:
        blockers.append("mostly_fake_rebound_samples")
    if complete and any(bool(row.get("dormancy_days_missing")) for row in complete):
        blockers.append("missing_dormancy_days")
    if candidates and not positive_candidates:
        blockers.append("all_candidates_zero")
    if any("walk_forward_instability" in item.get("risk_flags", []) for item in candidates[:10]):
        risks.append("walk_forward_instability")
    return {
        "blockers": blockers,
        "risk_flags": risks,
        "complete_rows_count": len(complete),
        "scoring_rows_count": len(scoring),
        "valid_candidate_count": len(positive_candidates),
    }


def _strictness_key(params: dict[str, Any]) -> tuple[float, float, float, float, float]:
    return (
        float(params.get("min_event_reaction_rs") or 0.0),
        float(params.get("min_event_breadth") or 0.0),
        float(params.get("chip_cooling_min") or 0.0),
        float(params.get("effective_min") or 0.0),
        float(params.get("historical_hit_min") or 0.0),
    )


def _sample_identity(row: dict[str, Any]) -> str:
    return "|".join([str(row.get("signal_id") or ""), str(row.get("horizon") or "")])


def _primary_excess(row: dict[str, Any]) -> float:
    return _number(row.get("excess_return_leader")) * 0.6 + _number(row.get("excess_return_sector")) * 0.4


def _primary_rejections(rejected_by: Counter[str]) -> list[dict[str, Any]]:
    return [
        {"reason": reason, "count": int(count)}
        for reason, count in rejected_by.most_common()
        if count
    ]


def _missed_attribution(
    missed: list[dict[str, Any]],
    params: dict[str, Any],
    rejection_by_identity: dict[str, str],
    example_limit: int = MISSED_ATTRIBUTION_EXAMPLE_LIMIT,
) -> dict[str, Any]:
    rejected_by: Counter[str] = Counter()
    examples: list[dict[str, Any]] = []
    for row in missed:
        reason = rejection_by_identity.get(_sample_identity(row)) or _row_rejection_reason(row, params) or "unknown_rejection"
        rejected_by[reason] += 1
        if len(examples) < example_limit:
            examples.append({
                "signal_id": str(row.get("signal_id") or ""),
                "theme_id": str(row.get("theme_id") or ""),
                "theme_name": str(row.get("theme_name") or row.get("display_name") or ""),
                "sample_scope": str(row.get("sample_scope") or ""),
                "horizon": str(row.get("horizon") or ""),
                "triggered_at": str(row.get("triggered_at") or ""),
                "reject_reason": reason,
                "primary_excess_return": round(_primary_excess(row), 6),
                "leader_excess_return": round(_number(row.get("excess_return_leader")), 6),
                "sector_excess_return": round(_number(row.get("excess_return_sector")), 6),
                "second_wave_score": round(_number(row.get("second_wave_score")), 6),
                "dormancy_days": round(_number(row.get("dormancy_days")), 6),
                "event_breadth": round(_number(row.get("event_breadth")), 6),
            })
    return {
        "missed_count": len(missed),
        "rejected_by": {key: int(value) for key, value in rejected_by.items() if value},
        "rejected_by_primary": _primary_rejections(rejected_by),
        "examples": examples,
        "examples_total_count": len(missed),
        "examples_limit": int(example_limit),
        "examples_truncated": len(missed) > example_limit,
    }


def _primary_rejection_from_item(item: dict[str, Any]) -> dict[str, Any]:
    waterfall = item.get("filter_waterfall") if isinstance(item.get("filter_waterfall"), dict) else {}
    primary = waterfall.get("rejected_by_primary") if isinstance(waterfall.get("rejected_by_primary"), list) else []
    for row in primary:
        if isinstance(row, dict) and row.get("reason") and str(row.get("reason")) != "fake_rebound_scope":
            return {"reason": row.get("reason", ""), "count": int(row.get("count") or 0)}
    for row in primary:
        if isinstance(row, dict) and row.get("reason"):
            return {"reason": row.get("reason", ""), "count": int(row.get("count") or 0)}
    return {}


def _parallel_backend(value: str) -> str:
    backend = str(value or "process").strip().lower()
    return backend if backend in PARALLEL_BACKENDS else "process"


def _effective_backend(requested: str, max_workers: int, candidate_count: int) -> str:
    backend = _parallel_backend(requested)
    if backend == "serial" or int(max_workers or 1) <= 1 or int(candidate_count or 0) <= 1:
        return "serial"
    return backend


def _candidate_chunksize(candidate_count: int, max_workers: int, backend: str) -> int:
    if backend != "process" or int(candidate_count or 0) <= 0 or int(max_workers or 1) <= 1:
        return 0
    return max(1, min(128, int(candidate_count) // (int(max_workers) * 8) or 1))


def _worker_count(requested: int, candidate_count: int, backend: str = "process") -> int:
    try:
        value = int(requested)
    except (TypeError, ValueError):
        value = 0
    if value <= 0 or _parallel_backend(backend) == "serial":
        value = 1
    return max(1, min(value, max(1, candidate_count)))


def _execution_info(max_workers: int, candidate_count: int, backend: str = "serial", chunksize: int = 0) -> dict[str, Any]:
    effective_backend = _effective_backend(backend, max_workers, candidate_count)
    return {
        "max_workers": max(1, int(max_workers or 1)),
        "parallel": effective_backend != "serial",
        "backend": effective_backend,
        "chunksize": int(chunksize or 0),
        "candidate_count": int(candidate_count or 0),
    }


def _avg(values: list[float]) -> float:
    return mean(values) if values else 0.0


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
