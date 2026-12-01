from __future__ import annotations

from statistics import pstdev
from typing import Any

from themeflow.adaptive.parameters import expand_parameter_grid


def evaluate_parameter_grid(
    rows: list[dict[str, Any]],
    grid: dict[str, list[Any]] | None = None,
    current_parameters: dict[str, Any] | None = None,
    windows: tuple[int, ...] = (20, 10, 5),
) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for params in expand_parameter_grid(grid, base=current_parameters):
        window_scores = {f"{window}d": score_window(rows, params, window) for window in windows}
        penalties = _adaptive_penalties(window_scores, params, rows)
        adaptive_score = (
            0.25 * float(window_scores.get("20d", {}).get("window_score", 0.0))
            + 0.35 * float(window_scores.get("10d", {}).get("window_score", 0.0))
            + 0.40 * float(window_scores.get("5d", {}).get("window_score", 0.0))
            - sum(float(value) for value in penalties.values())
        )
        candidates.append({
            "params_hash": params["params_hash"],
            "params": {key: value for key, value in params.items() if key != "params_hash"},
            "window_scores": window_scores,
            "score_20d": window_scores.get("20d", {}).get("window_score", 0.0),
            "score_10d": window_scores.get("10d", {}).get("window_score", 0.0),
            "score_5d": window_scores.get("5d", {}).get("window_score", 0.0),
            "adaptive_score": round(max(0.0, adaptive_score), 6),
            "penalties": penalties,
        })
    ranked = sorted(candidates, key=lambda item: (float(item["adaptive_score"]), _strictness_key(item["params"]), str(item["params_hash"])), reverse=True)
    for index, item in enumerate(ranked, start=1):
        item["recommendation_rank"] = index
    optimization = _optimization_status(rows, ranked)
    profiles = _profiles(ranked, invalid_flags=optimization["blockers"], global_risk_flags=optimization["risk_flags"])
    return {
        "candidate_count": len(ranked),
        "current_parameters": dict(current_parameters or {}),
        "optimization_status": optimization["status"],
        "optimization_blockers": optimization["blockers"],
        "optimization_risk_flags": optimization["risk_flags"],
        "scoring_rows_count": optimization["scoring_rows_count"],
        "complete_rows_count": optimization["complete_rows_count"],
        "valid_candidate_count": optimization["valid_candidate_count"],
        "profiles": profiles,
        "top_candidates": ranked[:20],
        "candidates": ranked,
    }


def score_window(rows: list[dict[str, Any]], params: dict[str, Any], window_days: int) -> dict[str, Any]:
    complete_rows = [row for row in rows if str(row.get("data_status", "complete")) == "complete"]
    window_rows = _recent_rows(rows, window_days)
    selected, rejected_by = _selected_rows_with_waterfall(window_rows, params)
    prioritized, cap_rejected = _prioritize_with_stats(selected, params)
    if cap_rejected:
        rejected_by["daily_cap"] = rejected_by.get("daily_cap", 0) + cap_rejected
    waterfall = _filter_waterfall(rows, complete_rows, window_rows, selected, prioritized, rejected_by)
    if not prioritized:
        return {
            "window_days": window_days,
            "rows_count": len(window_rows),
            "signals_count": 0,
            "p0_count": 0,
            "p1_count": 0,
            "hit_rate": 0.0,
            "avg_excess_return": 0.0,
            "profit_factor": 0.0,
            "top_signal_precision": 0.0,
            "capture_rate": 0.0,
            "earlyness_score": 0.0,
            "stability_score": 0.0,
            "risk_adjusted_return": 0.0,
            "max_drawdown": 0.0,
            "false_positive_rate": 0.0,
            "late_signal_penalty": 0.0,
            "window_score": 0.0,
            "filter_waterfall": waterfall,
        }
    returns = [_primary_excess(row) for row in prioritized]
    positives = [value for value in returns if value > 0]
    negatives = [value for value in returns if value < 0]
    hits = [bool(row.get("hit", _primary_excess(row) > 0)) for row in prioritized]
    top_rows = [row for row in prioritized if row.get("_adaptive_priority") in {"P0", "P1"}]
    top_hits = [bool(row.get("hit", _primary_excess(row) > 0)) for row in top_rows]
    max_drawdown = min([float(row.get("max_drawdown") or 0.0) for row in prioritized] + [0.0])
    avg_return = _avg(returns)
    hit_rate = sum(1 for hit in hits if hit) / len(hits)
    profit_factor = sum(positives) / abs(sum(negatives)) if negatives else (sum(positives) if positives else 0.0)
    top_precision = sum(1 for hit in top_hits if hit) / len(top_hits) if top_hits else 0.0
    capture_rate = _capture_rate(window_rows, prioritized)
    earlyness = _avg([float(row.get("earlyness_score", 0.5)) for row in prioritized])
    stability = _stability(prioritized)
    risk_adjusted = avg_return / max(abs(max_drawdown), 0.01)
    false_positive = sum(1 for hit in top_hits if not hit) / len(top_hits) if top_hits else 0.0
    late_penalty = _avg([float(row.get("late_signal_penalty", 0.0)) for row in prioritized])
    window_score = (
        _bounded(avg_return / 0.10) * 0.30
        + _bounded(hit_rate) * 0.20
        + _bounded(profit_factor / 3.0) * 0.15
        + _bounded(top_precision) * 0.10
        + _bounded(capture_rate) * 0.10
        + _bounded(earlyness) * 0.05
        + _bounded(stability) * 0.05
        + _bounded(risk_adjusted / 5.0) * 0.05
        - _bounded(abs(max_drawdown) / 0.15) * 0.15
        - _bounded(false_positive) * 0.10
        - _bounded(late_penalty) * 0.10
    )
    return {
        "window_days": window_days,
        "rows_count": len(window_rows),
        "signals_count": len(prioritized),
        "p0_count": sum(1 for row in prioritized if row.get("_adaptive_priority") == "P0"),
        "p1_count": sum(1 for row in prioritized if row.get("_adaptive_priority") == "P1"),
        "hit_rate": round(hit_rate, 6),
        "avg_excess_return": round(avg_return, 6),
        "profit_factor": round(profit_factor, 6),
        "top_signal_precision": round(top_precision, 6),
        "capture_rate": round(capture_rate, 6),
        "earlyness_score": round(earlyness, 6),
        "stability_score": round(stability, 6),
        "risk_adjusted_return": round(risk_adjusted, 6),
        "max_drawdown": round(max_drawdown, 6),
        "false_positive_rate": round(false_positive, 6),
        "late_signal_penalty": round(late_penalty, 6),
        "window_score": round(max(0.0, min(1.0, window_score)), 6),
        "filter_waterfall": waterfall,
    }


def _recent_rows(rows: list[dict[str, Any]], window_days: int) -> list[dict[str, Any]]:
    complete = [row for row in rows if str(row.get("data_status", "complete")) == "complete"]
    dates = sorted({str(row.get("triggered_at") or row.get("date") or "")[:10] for row in complete if str(row.get("triggered_at") or row.get("date") or "")[:10]})
    if not dates:
        return complete
    keep = set(dates[-max(1, window_days):])
    return [row for row in complete if str(row.get("triggered_at") or row.get("date") or "")[:10] in keep]


def _selected_rows(rows: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
    selected, _ = _selected_rows_with_waterfall(rows, params)
    return selected


def _selected_rows_with_waterfall(rows: list[dict[str, Any]], params: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    selected: list[dict[str, Any]] = []
    rejected_by = {
        "leader_rs": 0,
        "breadth": 0,
        "effective_score": 0,
        "historical_hit_rate": 0,
        "chip_cooling": 0,
        "priority_watch": 0,
        "daily_cap": 0,
    }
    for row in rows:
        features = row.get("ranking_features") if isinstance(row.get("ranking_features"), dict) else {}
        if _feature(row, features, "leader_rs") < float(params.get("min_leader_rs", 0.0)):
            rejected_by["leader_rs"] += 1
            continue
        if _feature(row, features, "breadth") < float(params.get("min_breadth", 0.0)):
            rejected_by["breadth"] += 1
            continue
        if str(row.get("to_state") or "") == "resurrection":
            if float(row.get("effective_score") or 0.0) < float(params.get("effective_min", 0.0)):
                rejected_by["effective_score"] += 1
                continue
            if float(row.get("historical_hit_rate") or features.get("historical_hit_rate") or 0.0) < float(params.get("historical_hit_min", 0.0)):
                rejected_by["historical_hit_rate"] += 1
                continue
            if float(features.get("chip_cooling") or features.get("chip_cooling_score") or 0.0) < float(params.get("chip_cooling_min", 0.0)):
                rejected_by["chip_cooling"] += 1
                continue
        score = float(row.get("ranking_score") or 0.0)
        if features.get("blocked"):
            score -= float(params.get("blocked_penalty", 0.0))
        score -= _bounded(float(features.get("crowding") or 0.0)) * float(params.get("crowded_penalty", 0.0))
        priority = _priority(score, params)
        if priority == "WATCH":
            rejected_by["priority_watch"] += 1
            continue
        selected.append({**row, "_adaptive_score": round(max(0.0, score), 6), "_adaptive_priority": priority})
    return selected, rejected_by


def _prioritize(rows: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
    kept, _ = _prioritize_with_stats(rows, params)
    return kept


def _prioritize_with_stats(rows: list[dict[str, Any]], params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    sorted_rows = sorted(rows, key=lambda row: (float(row.get("_adaptive_score") or 0.0), _primary_excess(row)), reverse=True)
    caps = {"P0": int(params.get("max_p0_per_day", 9999)), "P1": int(params.get("max_p1_per_day", 9999)), "P2": int(params.get("max_p2_per_day", 9999))}
    counts_by_date: dict[tuple[str, str], int] = {}
    kept: list[dict[str, Any]] = []
    rejected = 0
    for row in sorted_rows:
        day = str(row.get("triggered_at") or row.get("date") or "")[:10]
        priority = str(row.get("_adaptive_priority") or "")
        key = (day, priority)
        count = counts_by_date.get(key, 0)
        if count >= caps.get(priority, 9999):
            rejected += 1
            continue
        counts_by_date[key] = count + 1
        kept.append(row)
    return kept, rejected


def _filter_waterfall(
    rows: list[dict[str, Any]],
    complete_rows: list[dict[str, Any]],
    window_rows: list[dict[str, Any]],
    selected: list[dict[str, Any]],
    prioritized: list[dict[str, Any]],
    rejected_by: dict[str, int],
) -> dict[str, Any]:
    clean_rejections = {key: int(value) for key, value in rejected_by.items() if int(value)}
    return {
        "input_rows": len(rows),
        "complete_rows": len(complete_rows),
        "incomplete_rows": max(0, len(rows) - len(complete_rows)),
        "window_rows": len(window_rows),
        "outside_window_rows": max(0, len(complete_rows) - len(window_rows)),
        "selected_before_caps": len(selected),
        "final_signals": len(prioritized),
        "rejected_by": clean_rejections,
    }


def _priority(score: float, params: dict[str, Any]) -> str:
    if score >= float(params.get("p0_threshold", 0.70)):
        return "P0"
    if score >= float(params.get("p1_threshold", 0.55)):
        return "P1"
    if score >= float(params.get("p2_threshold", 0.40)):
        return "P2"
    return "WATCH"


def _adaptive_penalties(window_scores: dict[str, dict[str, Any]], params: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, float]:
    score_5 = float(window_scores.get("5d", {}).get("window_score", 0.0))
    score_10 = float(window_scores.get("10d", {}).get("window_score", 0.0))
    score_20 = float(window_scores.get("20d", {}).get("window_score", 0.0))
    signals_5 = int(window_scores.get("5d", {}).get("signals_count", 0))
    all_5 = len(_recent_rows(rows, 5))
    penalties = {
        "overfit_penalty": 0.12 if score_5 > score_10 + 0.20 and score_20 < score_10 else 0.0,
        "sparse_sample_penalty": 0.10 if signals_5 < 3 else 0.0,
        "drawdown_penalty": _bounded(abs(float(window_scores.get("5d", {}).get("max_drawdown", 0.0))) / 0.20) * 0.05,
        "signal_explosion_penalty": 0.08 if all_5 and signals_5 > all_5 * 0.9 else 0.0,
        "turnover_penalty": 0.0,
        "data_quality_penalty": 0.0,
    }
    return {key: round(value, 6) for key, value in penalties.items()}


def _profiles(
    ranked: list[dict[str, Any]],
    invalid_flags: list[str] | None = None,
    global_risk_flags: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    if not ranked:
        return {}
    selectors = {
        "best_adaptive": lambda item: float(item["adaptive_score"]),
        "best_5d": lambda item: float(item["score_5d"]),
        "best_10d": lambda item: float(item["score_10d"]),
        "best_20d": lambda item: float(item["score_20d"]),
        "best_low_drawdown": lambda item: -abs(float(item["window_scores"].get("5d", {}).get("max_drawdown", 0.0))),
        "best_precision": lambda item: float(item["window_scores"].get("5d", {}).get("top_signal_precision", 0.0)),
        "best_capture": lambda item: float(item["window_scores"].get("5d", {}).get("capture_rate", 0.0)),
    }
    profiles: dict[str, dict[str, Any]] = {}
    global_flags = list(invalid_flags or []) + list(global_risk_flags or [])
    for name, selector in selectors.items():
        item = max(ranked, key=lambda candidate: (selector(candidate), float(candidate["adaptive_score"]), _strictness_key(candidate["params"]), str(candidate["params_hash"])))
        risk_flags = _risk_flags(item)
        for flag in global_flags:
            if flag not in risk_flags:
                risk_flags.append(flag)
        profiles[name] = {
            "profile_name": name,
            "params_hash": item["params_hash"],
            "params": item["params"],
            "adaptive_score": item["adaptive_score"],
            "score_5d": item["score_5d"],
            "score_10d": item["score_10d"],
            "score_20d": item["score_20d"],
            "window_scores": item["window_scores"],
            "penalties": item["penalties"],
            "risk_flags": risk_flags,
            "can_apply": not risk_flags,
        }
    return profiles


def _risk_flags(item: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    if float(item["score_5d"]) > float(item["score_10d"]) + 0.20 and float(item["score_20d"]) < float(item["score_10d"]):
        flags.append("short_term_overfit_risk")
    if int(item["window_scores"].get("5d", {}).get("signals_count", 0)) < 3:
        flags.append("sample_too_small")
    return flags


def _optimization_status(rows: list[dict[str, Any]], ranked: list[dict[str, Any]]) -> dict[str, Any]:
    complete_rows = [row for row in rows if str(row.get("data_status", "complete")) == "complete"]
    scoring_rows = [row for row in complete_rows if _row_has_scoring_inputs(row)]
    valid_candidates = [item for item in ranked if _candidate_signals_count(item) > 0]
    positive_candidates = [item for item in valid_candidates if float(item.get("adaptive_score") or 0.0) > 0.0]
    blockers: list[str] = []
    risk_flags: list[str] = []
    if not complete_rows:
        blockers.append("no_complete_outcomes")
    if not scoring_rows:
        blockers.append("no_scoring_samples")
    if ranked and not valid_candidates:
        blockers.append("all_candidates_zero")
    elif ranked and not positive_candidates:
        blockers.append("all_scores_zero")
    if scoring_rows and all(bool(row.get("legacy_feature_fallback")) or str(row.get("feature_quality") or "") == "legacy" for row in scoring_rows):
        risk_flags.append("legacy_only_scoring_samples")
    return {
        "status": "valid" if not blockers else "invalid_for_optimization",
        "blockers": blockers,
        "risk_flags": risk_flags,
        "complete_rows_count": len(complete_rows),
        "scoring_rows_count": len(scoring_rows),
        "valid_candidate_count": len(positive_candidates),
    }


def _row_has_scoring_inputs(row: dict[str, Any]) -> bool:
    features = row.get("ranking_features") if isinstance(row.get("ranking_features"), dict) else {}
    if float(row.get("ranking_score") or 0.0) <= 0.0:
        return False
    return _feature(row, features, "leader_rs") > 0.0 and _feature(row, features, "breadth") > 0.0


def _candidate_signals_count(item: dict[str, Any]) -> int:
    return max(
        [int(score.get("signals_count") or 0) for score in (item.get("window_scores") or {}).values() if isinstance(score, dict)] + [0]
    )


def _strictness_key(params: dict[str, Any]) -> tuple[float, float, float, float]:
    return (
        float(params.get("min_leader_rs") or 0.0),
        float(params.get("min_breadth") or 0.0),
        float(params.get("p0_threshold") or 0.0),
        float(params.get("p1_threshold") or 0.0),
    )


def _feature(row: dict[str, Any], features: dict[str, Any], key: str) -> float:
    if key in features:
        return float(features.get(key) or 0.0)
    return float(row.get(key) or 0.0)


def _primary_excess(row: dict[str, Any]) -> float:
    leader = float(row.get("excess_return_leader") or 0.0)
    sector = float(row.get("excess_return_sector") or 0.0)
    return leader * 0.6 + sector * 0.4


def _capture_rate(all_rows: list[dict[str, Any]], selected: list[dict[str, Any]]) -> float:
    winners = {str(row.get("signal_id") or row.get("theme_id") or index) for index, row in enumerate(all_rows) if _primary_excess(row) > 0.03}
    if not winners:
        return 0.0
    selected_ids = {str(row.get("signal_id") or row.get("theme_id") or index) for index, row in enumerate(selected)}
    return len(winners & selected_ids) / len(winners)


def _stability(rows: list[dict[str, Any]]) -> float:
    theme_ids = {str(row.get("theme_id") or "") for row in rows if str(row.get("theme_id") or "")}
    returns = [_primary_excess(row) for row in rows]
    diversity = min(1.0, len(theme_ids) / 5.0)
    dispersion_penalty = min(0.5, pstdev(returns) if len(returns) > 1 else 0.0)
    return max(0.0, diversity - dispersion_penalty)


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _bounded(value: float) -> float:
    return max(0.0, min(1.0, value))
