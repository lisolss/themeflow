from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import read_jsonl
from themeflow.effectiveness.as_of import date_part, effectiveness_history_before_as_of, filter_effectiveness_history_before_as_of
from themeflow.effectiveness.engine import DriverEffectivenessEngine
from themeflow.market.benchmark import benchmark_candidates_from_config
from themeflow.market.qeyes_reader import QeyesReader


SECOND_WAVE_STATES = {"resurrection", "fake_rebound"}
MISSING_DETAILS_LIMIT = 500


def build_second_wave_samples(
    signals: list[dict[str, Any]],
    outcomes_by_horizon: dict[int, list[dict[str, Any]]] | None = None,
    horizons: tuple[int, ...] = (3, 5, 10),
    sample_scope: str = "all",
    feature_context: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    outcomes_by_horizon = outcomes_by_horizon or {}
    outcome_index = {
        int(horizon): {str(row.get("signal_id") or ""): row for row in rows if isinstance(row, dict)}
        for horizon, rows in outcomes_by_horizon.items()
    }
    samples: list[dict[str, Any]] = []
    for signal in signals:
        normalized = normalize_second_wave_signal(signal, feature_context=feature_context)
        if not normalized:
            continue
        if not _scope_allowed(str(normalized["sample_scope"]), sample_scope):
            continue
        for horizon in horizons:
            outcome = outcome_index.get(int(horizon), {}).get(str(normalized.get("signal_id") or "")) or {}
            samples.append(_sample_for_horizon(normalized, outcome, int(horizon)))
    return sorted(samples, key=lambda row: (str(row.get("triggered_at") or ""), str(row.get("signal_id") or ""), int(row.get("horizon_days") or 0)))


def normalize_second_wave_signal(signal: dict[str, Any], feature_context: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    features = dict(signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {})
    details = [item for item in signal.get("evidence_details") or [] if isinstance(item, dict)]
    features = {**_features_from_evidence(details), **features}
    _merge_second_wave_decision_features(features)
    from_state = str(signal.get("from_state") or "").strip()
    to_state = str(signal.get("to_state") or "").strip()
    sample_scope = _sample_scope(signal, features)
    if not sample_scope:
        return None
    event_time = str(features.get("event_time") or _event_time(details) or "").strip()
    signal_id = str(signal.get("signal_id") or "").strip()
    if not signal_id:
        signal_id = "second_wave_" + hashlib.sha1(_fingerprint(signal).encode("utf-8")).hexdigest()[:16]
    leader_pool = _unique_strings(signal.get("leader_pool") or features.get("leaders") or [])
    sector_pool = _unique_strings(signal.get("sector_equal_pool") or [])
    if not leader_pool:
        leader_pool = _leaders_from_evidence(details)
    dormancy_missing = bool(signal.get("dormancy_days_missing"))
    dormancy_value = features.get("dormancy_days") if features.get("dormancy_days") is not None else signal.get("dormancy_days")
    if not dormancy_missing:
        dormancy_missing = dormancy_value in (None, "")
    context_values = _context_for_signal(signal, feature_context)
    context_sources = _unique_strings(signal.get("feature_context_sources") or [])
    if dormancy_missing and context_values.get("dormancy_days") not in (None, ""):
        dormancy_value = context_values.get("dormancy_days")
        dormancy_missing = False
        context_sources.append(str(context_values.get("source") or "feature_context"))
    chip_cooling_value = features.get("chip_cooling") if features.get("chip_cooling") is not None else features.get("chip_cooling_score")
    if _number(chip_cooling_value) <= 0.0 and context_values.get("chip_cooling") is not None:
        chip_cooling_value = context_values.get("chip_cooling")
        source = str(context_values.get("source") or "feature_context")
        if source not in context_sources:
            context_sources.append(source)
    if _number(chip_cooling_value) <= 0.0 and not dormancy_missing and _number(dormancy_value) > 0.0:
        chip_cooling_value = min(1.0, max(0.0, _number(dormancy_value) / 90.0))
        if "dormancy_derived_chip_cooling" not in context_sources:
            context_sources.append("dormancy_derived_chip_cooling")
    if not leader_pool and context_values.get("leader_pool"):
        leader_pool = _unique_strings(context_values.get("leader_pool"))
    if not sector_pool and context_values.get("sector_equal_pool"):
        sector_pool = _unique_strings(context_values.get("sector_equal_pool"))
    _merge_context_features(signal, features, context_values, feature_context, leader_pool, sector_pool, context_sources)
    event_time = str(features.get("event_time") or event_time or str(signal.get("triggered_at") or signal.get("timestamp") or "")).strip()
    return {
        "signal_id": signal_id,
        "theme_id": str(signal.get("theme_id") or ""),
        "theme_name": str(signal.get("theme_name") or ""),
        "display_name": str(signal.get("display_name") or signal.get("theme_name") or ""),
        "triggered_at": str(signal.get("triggered_at") or signal.get("timestamp") or _date_from_source_path(str(signal.get("_source_path") or ""))),
        "from_state": from_state,
        "to_state": to_state,
        "sample_scope": sample_scope,
        "ranking_score": _number(signal.get("ranking_score") if signal.get("ranking_score") is not None else features.get("ranking_score")),
        "second_wave_score": _number(features.get("second_wave_score") if features.get("second_wave_score") is not None else signal.get("resurrection_score")),
        "event_reaction": _number(features.get("event_reaction") if features.get("event_reaction") is not None else features.get("avg_abnormal_return")),
        "event_breadth": _number(features.get("event_breadth") if features.get("event_breadth") is not None else features.get("breadth")),
        "event_confirmed_count": int(_number(features.get("event_confirmed_count") if features.get("event_confirmed_count") is not None else features.get("confirmed_count"))),
        "event_time": event_time,
        "chip_cooling": _number(chip_cooling_value),
        "dormancy_days": int(_number(dormancy_value)),
        "dormancy_days_missing": dormancy_missing,
        "effective_score": _positive_number(signal.get("effective_score"), features.get("effective_score")),
        "historical_hit_rate": _positive_number(signal.get("historical_hit_rate"), features.get("historical_hit_rate")),
        "history_sample_size": int(_number(features.get("history_sample_size") if features.get("history_sample_size") is not None else features.get("sample_size"))),
        "effectiveness_as_of": str(features.get("effectiveness_as_of") or ""),
        "effectiveness_history_total_count": int(_number(features.get("effectiveness_history_total_count"))),
        "effectiveness_history_used_count": int(_number(features.get("effectiveness_history_used_count"))),
        "effectiveness_history_excluded_count": int(_number(features.get("effectiveness_history_excluded_count"))),
        "effectiveness_history_future_or_same_day_count": int(_number(features.get("effectiveness_history_future_or_same_day_count"))),
        "effectiveness_history_missing_date_count": int(_number(features.get("effectiveness_history_missing_date_count"))),
        "effectiveness_history_used_latest_date": str(features.get("effectiveness_history_used_latest_date") or ""),
        "effectiveness_history_as_of_violations_count": int(_number(features.get("effectiveness_history_as_of_violations_count"))),
        "attention_release": _boolish(features.get("attention_release") if features.get("attention_release") is not None else features.get("competition_release")),
        "blocked": bool(features.get("blocked", False)),
        "capital_share": _number(features.get("capital_share")),
        "theme_rank": int(_number(features.get("theme_rank")) or 999),
        "pre_runup": _number(features.get("pre_runup") if features.get("pre_runup") is not None else features.get("max_pre_runup")),
        "leader_drawdown": _number(features.get("leader_drawdown")),
        "leader_pool": leader_pool,
        "sector_equal_pool": sector_pool,
        "feature_quality": str(signal.get("feature_quality") or ("complete" if features else "missing")),
        "feature_context_sources": context_sources,
        "legacy_feature_fallback": bool(signal.get("legacy_feature_fallback") or str(signal.get("feature_quality") or "") == "legacy"),
        "ranking_features": features,
        "source_path": str(signal.get("_source_path") or signal.get("source_path") or ""),
        "source_type": str(signal.get("_source_type") or signal.get("source_type") or ""),
    }


def load_second_wave_feature_context(project_root: Path | str, config: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    root = Path(project_root)
    config = config or {}
    state_root = Path(config.get("state_root") or root / "data" / "state")
    context: dict[str, dict[str, Any]] = {}
    _merge_state_context(context, state_root / "themes_current.json")
    _merge_effectiveness_context(context, _effectiveness_history_path(root, config))
    _merge_market_context(context, root, config)
    return context


def audit_second_wave_data(samples: list[dict[str, Any]], horizons: tuple[int, ...] = (3, 5, 10)) -> dict[str, Any]:
    missing_details: list[dict[str, Any]] = []
    complete_count = 0
    usable_count = 0
    legacy_count = 0
    effectiveness_total_count = 0
    effectiveness_used_count = 0
    effectiveness_excluded_count = 0
    effectiveness_future_or_same_day_count = 0
    effectiveness_missing_date_count = 0
    effectiveness_violations_count = 0
    complete_by_horizon: Counter[str] = Counter()
    scope_counts: Counter[str] = Counter()
    theme_missing: Counter[str] = Counter()
    immature_count = 0
    for row in samples:
        horizon = str(row.get("horizon") or f"T+{row.get('horizon_days') or ''}")
        scope_counts[str(row.get("sample_scope") or "")] += 1
        data_status = str(row.get("data_status") or "")
        if data_status == "complete":
            complete_count += 1
            complete_by_horizon[horizon] += 1
        else:
            reason = "missing_outcome"
            if data_status == "insufficient_future_data":
                immature_count += 1
            _add_missing(missing_details, row, reason, row.get("failure_reason") or data_status)
        if not str(row.get("event_time") or "").strip():
            _add_missing(missing_details, row, "missing_event_time", "event_time is required for event anchored second-wave attribution")
        if _number(row.get("effective_score")) <= 0.0 or _number(row.get("historical_hit_rate")) <= 0.0:
            _add_missing(missing_details, row, "missing_effectiveness", "effective_score or historical_hit_rate missing")
        if bool(row.get("dormancy_days_missing")):
            _add_missing(missing_details, row, "missing_dormancy_days", "dormancy_days missing; cannot validate dormant duration filter")
        if _number(row.get("chip_cooling")) <= 0.0:
            _add_missing(missing_details, row, "missing_chip_cooling", "chip_cooling missing")
        if bool(row.get("legacy_feature_fallback")) or str(row.get("feature_quality") or "") == "legacy":
            legacy_count += 1
            _add_missing(missing_details, row, "legacy_only_sample", "legacy fallback features used")
        effectiveness_total_count += int(_number(row.get("effectiveness_history_total_count")))
        effectiveness_used_count += int(_number(row.get("effectiveness_history_used_count")))
        effectiveness_excluded_count += int(_number(row.get("effectiveness_history_excluded_count")))
        effectiveness_future_or_same_day_count += int(_number(row.get("effectiveness_history_future_or_same_day_count")))
        effectiveness_missing_date_count += int(_number(row.get("effectiveness_history_missing_date_count")))
        effectiveness_violations_count += int(_number(row.get("effectiveness_history_as_of_violations_count")))
        if _is_usable(row):
            usable_count += 1
    for item in missing_details:
        theme_missing[str(item.get("theme_id") or "")] += 1
    counts = Counter(str(item["reason"]) for item in missing_details)
    expected_horizons = [f"T+{int(item)}" for item in horizons]
    capped_missing_details = missing_details[:MISSING_DETAILS_LIMIT]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizons": expected_horizons,
        "samples_count": len(samples),
        "complete_samples_count": complete_count,
        "usable_samples_count": usable_count,
        "incomplete_samples_count": max(0, len(samples) - complete_count),
        "immature_outcomes_count": immature_count,
        "legacy_only_samples_count": legacy_count,
        "sample_scope_counts": dict(scope_counts),
        "complete_by_horizon": dict(complete_by_horizon),
        "missing_counts": {key: int(counts.get(key, 0)) for key in (
            "missing_outcome",
            "missing_market_data",
            "missing_event_time",
            "missing_effectiveness",
            "missing_dormancy_days",
            "missing_chip_cooling",
            "legacy_only_sample",
        )},
        "missing_details": capped_missing_details,
        "missing_details_total_count": len(missing_details),
        "missing_details_truncated": len(missing_details) > len(capped_missing_details),
        "missing_details_limit": MISSING_DETAILS_LIMIT,
        "effectiveness_as_of_audit": {
            "history_total_count": effectiveness_total_count,
            "history_used_count": effectiveness_used_count,
            "history_excluded_count": effectiveness_excluded_count,
            "future_or_same_day_excluded_count": effectiveness_future_or_same_day_count,
            "missing_date_count": effectiveness_missing_date_count,
            "violations_count": effectiveness_violations_count,
        },
        "missing_concentration": [
            {"theme_id": theme_id, "count": count}
            for theme_id, count in theme_missing.most_common()
            if theme_id
        ],
        "can_run_backtest": complete_count > 0,
        "can_optimize_parameters": usable_count > 0,
        "quality_warnings": _quality_warnings(
            samples,
            complete_count,
            usable_count,
            legacy_count,
            immature_count,
            scope_counts,
            theme_missing,
            effectiveness_future_or_same_day_count,
            effectiveness_violations_count,
        ),
    }


def discover_second_wave_signals(reports_root: Path, start_date: str = "", end_date: str = "", sample_scope: str = "all") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(reports_root.glob("backfill/second_wave/*.jsonl")):
        rows.extend(_rows_with_source(path, "historical_backfill", start_date, end_date, sample_scope))
    for path in sorted(reports_root.glob("daily/*/signals.jsonl")):
        rows.extend(_rows_with_source(path, "signal", start_date, end_date, sample_scope))
    for path in sorted(reports_root.glob("intraday/*/*/signals.jsonl")):
        rows.extend(_rows_with_source(path, "signal", start_date, end_date, sample_scope))
    for path in sorted(reports_root.glob("daily/*/snapshot_pre_market.json")):
        rows.extend(_snapshot_rows(path, start_date, end_date, sample_scope))
    for path in sorted(reports_root.glob("intraday/*/*/snapshot.json")):
        rows.extend(_snapshot_rows(path, start_date, end_date, sample_scope))
    return _dedupe(rows)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")


def _sample_for_horizon(signal: dict[str, Any], outcome: dict[str, Any], horizon: int) -> dict[str, Any]:
    data_status = str(outcome.get("data_status") or "missing_outcome")
    return {
        **signal,
        "horizon_days": int(horizon),
        "horizon": f"T+{int(horizon)}",
        "data_status": data_status,
        "failure_reason": str(outcome.get("failure_reason") or ""),
        "leader_equal_return": _number(outcome.get("leader_equal_return")),
        "sector_equal_return": _number(outcome.get("sector_equal_return")),
        "benchmark_return": _number(outcome.get("benchmark_return")),
        "excess_return_leader": _number(outcome.get("excess_return_leader")),
        "excess_return_sector": _number(outcome.get("excess_return_sector")),
        "max_drawdown": _number(outcome.get("max_drawdown")),
        "hit": bool(outcome.get("hit", False)),
        "entry_date": str(outcome.get("entry_date") or ""),
        "exit_date": str(outcome.get("exit_date") or ""),
        "sector_coverage": _coverage_number(outcome.get("sector_coverage")),
        "leader_coverage": _coverage_number(outcome.get("leader_coverage")),
        "sector_valid_count": int(_number(outcome.get("sector_valid_count"))),
        "sector_total_count": int(_number(outcome.get("sector_total_count"))),
        "leader_valid_count": int(_number(outcome.get("leader_valid_count"))),
        "leader_total_count": int(_number(outcome.get("leader_total_count"))),
    }


def _features_from_evidence(details: list[dict[str, Any]]) -> dict[str, Any]:
    features: dict[str, Any] = {}
    for detail in details:
        evidence_type = str(detail.get("evidence_type") or "")
        value = detail.get("value") if isinstance(detail.get("value"), dict) else {}
        if evidence_type == "event_reaction":
            if value.get("avg_abnormal_return") is not None:
                features["event_reaction"] = _number(value.get("avg_abnormal_return"))
            if value.get("breadth") is not None:
                features["breadth"] = _number(value.get("breadth"))
                features["event_breadth"] = _number(value.get("breadth"))
            if value.get("confirmed_count") is not None:
                features["event_confirmed_count"] = int(_number(value.get("confirmed_count")))
            if value.get("event_time") or value.get("event_date"):
                features["event_time"] = value.get("event_time") or value.get("event_date")
            if value.get("max_pre_runup") is not None:
                features["pre_runup"] = _number(value.get("max_pre_runup"))
            for score in value.get("scores") or []:
                if isinstance(score, dict):
                    features["event_reaction"] = max(_number(features.get("event_reaction")), _score_strength(score))
        if evidence_type in {"news", "weak_price", "weak_funds"}:
            if value.get("event_time") or value.get("event_date"):
                features.setdefault("event_time", value.get("event_time") or value.get("event_date"))
            if value.get("sample_size") is not None:
                features.setdefault("history_sample_size", int(_number(value.get("sample_size"))))
        if evidence_type == "effectiveness":
            if value.get("effective_score") is not None:
                features["effective_score"] = _number(value.get("effective_score"))
            if value.get("historical_hit_rate") is not None:
                features["historical_hit_rate"] = _number(value.get("historical_hit_rate"))
            if value.get("sample_size") is not None:
                features["history_sample_size"] = int(_number(value.get("sample_size")))
        if evidence_type == "chip_cooling":
            if value.get("chip_cooling_score") is not None:
                features["chip_cooling"] = _number(value.get("chip_cooling_score"))
            if value.get("dormancy_days") is not None:
                features["dormancy_days"] = int(_number(value.get("dormancy_days")))
            if value.get("leader_drawdown") is not None:
                features["leader_drawdown"] = _number(value.get("leader_drawdown"))
        if evidence_type in {"weak_price", "weak_funds"}:
            if value.get("avg_abnormal_return") is not None:
                features["event_reaction"] = _number(value.get("avg_abnormal_return"))
            if value.get("breadth") is not None:
                features["breadth"] = _number(value.get("breadth"))
    return features


def _event_time(details: list[dict[str, Any]]) -> str:
    for detail in details:
        if str(detail.get("evidence_type") or "") not in {"event_reaction", "news", "weak_price", "weak_funds"}:
            continue
        value = detail.get("value") if isinstance(detail.get("value"), dict) else {}
        for key in ("event_time", "event_date", "timestamp"):
            text = str(value.get(key) or detail.get(key) or "").strip()
            if text:
                return text
    return ""


def _leaders_from_evidence(details: list[dict[str, Any]]) -> list[str]:
    leaders: list[str] = []
    for detail in details:
        value = detail.get("value") if isinstance(detail.get("value"), dict) else {}
        for code in value.get("leaders") or []:
            text = str(code).strip()
            if text and text not in leaders:
                leaders.append(text)
        for score in value.get("scores") or []:
            if isinstance(score, dict):
                text = str(score.get("code") or "").strip()
                if text and text not in leaders:
                    leaders.append(text)
    return leaders[:20]


def _sample_scope(signal: dict[str, Any], features: dict[str, Any]) -> str:
    decision = features.get("second_wave_decision") if isinstance(features.get("second_wave_decision"), dict) else {}
    classification = str(decision.get("classification") or "").strip()
    if classification in {"resurrection", "fake_rebound", "dormant_candidate"}:
        return classification
    to_state = str(signal.get("to_state") or "").strip()
    from_state = str(signal.get("from_state") or "").strip()
    if to_state == "resurrection":
        return "resurrection"
    if to_state == "fake_rebound":
        return "fake_rebound"
    if from_state == "dormant" and (
        _number(features.get("second_wave_score")) > 0
        or _number(features.get("event_reaction")) > 0
        or _number(features.get("chip_cooling")) > 0
        or _number(features.get("effective_score")) > 0
    ):
        return "dormant_candidate"
    return ""


def _merge_second_wave_decision_features(features: dict[str, Any]) -> None:
    decision = features.get("second_wave_decision") if isinstance(features.get("second_wave_decision"), dict) else {}
    if not decision:
        return
    decision_features = decision.get("features") if isinstance(decision.get("features"), dict) else {}
    for source, target in (
        ("score", "second_wave_score"),
    ):
        if decision.get(source) is not None and features.get(target) is None:
            features[target] = decision.get(source)
    for source, target in (
        ("event_reaction", "event_reaction"),
        ("breadth", "event_breadth"),
        ("chip_cooling", "chip_cooling"),
        ("dormancy_days", "dormancy_days"),
        ("effective_score", "effective_score"),
        ("historical_hit_rate", "historical_hit_rate"),
        ("history_sample_size", "history_sample_size"),
        ("attention_released", "attention_release"),
        ("theme_rank", "theme_rank"),
        ("capital_share", "capital_share"),
        ("pre_runup_risk", "pre_runup"),
    ):
        if features.get(target) is None and decision_features.get(source) is not None:
            features[target] = decision_features.get(source)


def _scope_allowed(scope: str, requested: str) -> bool:
    requested = str(requested or "all").strip()
    if requested == "all":
        return True
    return scope == requested


def _merge_state_context(context: dict[str, dict[str, Any]], path: Path) -> None:
    if not path.exists():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(payload, dict):
        return
    for row in payload.values():
        if not isinstance(row, dict):
            continue
        dormancy_days = row.get("dormancy_days")
        context_row: dict[str, Any] = {"source": "state_current"}
        if dormancy_days not in (None, "") and _number(dormancy_days) > 0:
            context_row["dormancy_days"] = int(_number(dormancy_days))
        leader_pool = _unique_strings(row.get("leader_pool") or [])
        sector_pool = _unique_strings(row.get("core_pool") or row.get("sector_equal_pool") or [])
        if leader_pool:
            context_row["leader_pool"] = leader_pool
        if sector_pool:
            context_row["sector_equal_pool"] = sector_pool
        if len(context_row) <= 1:
            continue
        for key in (str(row.get("theme_id") or ""), str(row.get("name") or "")):
            key = key.strip()
            if key:
                context[key] = {**context.get(key, {}), **context_row}


def _merge_effectiveness_context(context: dict[str, dict[str, Any]], path: Path) -> None:
    rows: list[dict[str, Any]] = []
    for row in read_jsonl(path):
        if isinstance(row, dict):
            rows.append(row)
    if not rows:
        return
    by_key: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        for key in (str(row.get("theme_id") or ""), str(row.get("theme_name") or "")):
            key = key.strip()
            if key:
                by_key.setdefault(key, []).append(row)
    for key, values in by_key.items():
        existing = context.get(key, {})
        context[key] = {
            **existing,
            "effectiveness_history_rows": values,
        }


def _merge_market_context(context: dict[str, dict[str, Any]], root: Path, config: dict[str, Any]) -> None:
    market_root = Path(config.get("market_root") or "")
    if not market_root.exists():
        return
    candidates = benchmark_candidates_from_config(config)
    benchmark_code = str(candidates[0] if candidates else "000001")
    shared = {
        "market_root": str(market_root),
        "benchmark_code": benchmark_code,
        "event_reaction_window": int(_number(config.get("event_reaction_window")) or 3),
        "pre_runup_window": int(_number(config.get("pre_runup_window")) or 3),
        "bars_cache": {},
        "reader": QeyesReader(market_root),
    }
    context.setdefault("__market__", {}).update(shared)
    state_root = Path(config.get("state_root") or root / "data" / "state")
    state_path = state_root / "themes_current.json"
    if not state_path.exists():
        return
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(payload, dict):
        return
    for row in payload.values():
        if not isinstance(row, dict):
            continue
        leader_pool = _unique_strings(row.get("leader_pool") or [])
        sector_pool = _unique_strings(row.get("core_pool") or row.get("sector_equal_pool") or [])
        if not leader_pool and not sector_pool:
            continue
        market_row = {
            "market_root": str(market_root),
            "benchmark_code": benchmark_code,
            "leader_pool": leader_pool,
            "sector_equal_pool": sector_pool,
            "bars_cache": shared["bars_cache"],
            "reader": shared["reader"],
        }
        for key in (str(row.get("theme_id") or ""), str(row.get("name") or "")):
            key = key.strip()
            if key:
                context[key] = {**context.get(key, {}), **market_row}


def _context_for_signal(signal: dict[str, Any], feature_context: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    if not feature_context:
        return {}
    for key in (
        str(signal.get("theme_id") or ""),
        str(signal.get("theme_name") or ""),
        str(signal.get("display_name") or ""),
    ):
        key = key.strip()
        row = feature_context.get(key)
        if isinstance(row, dict):
            return row
    return {}


def _merge_context_features(
    signal: dict[str, Any],
    features: dict[str, Any],
    context_values: dict[str, Any],
    feature_context: dict[str, dict[str, Any]] | None,
    leader_pool: list[str],
    sector_pool: list[str],
    context_sources: list[str],
) -> None:
    if not context_values and not feature_context:
        return
    triggered_at = str(signal.get("triggered_at") or signal.get("timestamp") or "").strip()
    history = context_values.get("effectiveness_history_rows") if isinstance(context_values.get("effectiveness_history_rows"), list) else []
    if (_number(signal.get("effective_score")) <= 0.0 and _number(features.get("effective_score")) <= 0.0) or _number(features.get("historical_hit_rate")) <= 0.0:
        effectiveness = _score_effectiveness(signal, history, triggered_at)
        if effectiveness:
            _merge_effectiveness_audit_features(features, effectiveness)
            if _number(features.get("effective_score")) <= 0.0 and _number(signal.get("effective_score")) <= 0.0:
                features["effective_score"] = effectiveness.get("effective_score")
            if _number(features.get("historical_hit_rate")) <= 0.0 and _number(signal.get("historical_hit_rate")) <= 0.0:
                features["historical_hit_rate"] = effectiveness.get("historical_hit_rate")
            if _number(features.get("history_sample_size")) <= 0.0:
                features["history_sample_size"] = effectiveness.get("sample_size")
            if "effectiveness_history" not in context_sources:
                context_sources.append("effectiveness_history")
    if _number(features.get("event_reaction")) <= 0.0 or _number(features.get("event_breadth")) <= 0.0:
        market = _score_market_reaction(signal, features, context_values, feature_context, leader_pool, sector_pool)
        if market:
            if _number(features.get("event_reaction")) <= 0.0:
                features["event_reaction"] = market.get("avg_abnormal_return")
            if _number(features.get("event_breadth")) <= 0.0:
                features["event_breadth"] = market.get("breadth")
                features.setdefault("breadth", market.get("breadth"))
            if _number(features.get("event_confirmed_count")) <= 0.0:
                features["event_confirmed_count"] = market.get("confirmed_count")
            if not str(features.get("event_time") or "").strip():
                features["event_time"] = market.get("event_time")
            if _number(features.get("pre_runup")) <= 0.0:
                features["pre_runup"] = market.get("max_pre_runup")
            if "market_reaction" not in context_sources:
                context_sources.append("market_reaction")
    if _number(features.get("second_wave_score")) <= 0.0:
        features["second_wave_score"] = _second_wave_score_from_features(features)


def _score_effectiveness(signal: dict[str, Any], rows: list[dict[str, Any]], triggered_at: str) -> dict[str, Any]:
    history, audit = filter_effectiveness_history_before_as_of(rows, triggered_at)
    if not history:
        return _effectiveness_audit_payload(audit)
    current = {
        "theme_name": str(signal.get("theme_name") or signal.get("display_name") or ""),
        "event_type": "industry_trend",
        "concepts": list(signal.get("concepts") or []),
        "attention_state": str(signal.get("attention_state") or ""),
    }
    result = DriverEffectivenessEngine().score_driver(current, history)
    payload = {**result, **_effectiveness_audit_payload(audit)}
    return payload if int(result.get("sample_size") or 0) > 0 else payload


def _merge_effectiveness_audit_features(features: dict[str, Any], effectiveness: dict[str, Any]) -> None:
    for key in (
        "effectiveness_as_of",
        "effectiveness_history_total_count",
        "effectiveness_history_used_count",
        "effectiveness_history_excluded_count",
        "effectiveness_history_future_or_same_day_count",
        "effectiveness_history_missing_date_count",
        "effectiveness_history_used_latest_date",
        "effectiveness_history_as_of_violations_count",
    ):
        if key in effectiveness:
            features[key] = effectiveness.get(key)


def _score_market_reaction(
    signal: dict[str, Any],
    features: dict[str, Any],
    context_values: dict[str, Any],
    feature_context: dict[str, dict[str, Any]] | None,
    leader_pool: list[str],
    sector_pool: list[str],
) -> dict[str, Any]:
    market_context = feature_context.get("__market__", {}) if feature_context else {}
    market_root = Path(context_values.get("market_root") or market_context.get("market_root") or "")
    if not market_root.exists():
        return {}
    benchmark_code = str(context_values.get("benchmark_code") or market_context.get("benchmark_code") or "000001")
    event_time = str(features.get("event_time") or signal.get("triggered_at") or signal.get("timestamp") or "").strip()
    event_date = _date_part(event_time)
    if not event_date:
        return {}
    codes = _unique_strings(list(leader_pool or []) + list(sector_pool or []))
    if not codes:
        return {}
    reader = market_context.get("reader") if isinstance(market_context.get("reader"), QeyesReader) else QeyesReader(market_root)
    cache = market_context.get("bars_cache") if isinstance(market_context.get("bars_cache"), dict) else {}
    benchmark_rows = _cached_bars(reader, cache, benchmark_code)
    post_window = int(_number(market_context.get("event_reaction_window")) or 3)
    pre_window = int(_number(market_context.get("pre_runup_window")) or 3)
    scores: list[dict[str, Any]] = []
    for code in codes[:300]:
        rows = _cached_bars(reader, cache, code)
        window = _event_window(rows, event_date, post_window, pre_window)
        if not window:
            continue
        benchmark_return = _return_between_dates(benchmark_rows, window["start_date"], window["end_date"])
        abnormal = float(window["post_return"]) - benchmark_return
        confirmed = abnormal > 0.0 and float(window["post_return"]) > benchmark_return
        scores.append({
            "code": code,
            "event_time": event_time,
            "event_date": event_date,
            "start_date": window["start_date"],
            "end_date": window["end_date"],
            "return": window["post_return"],
            "benchmark_return": benchmark_return,
            "rs": abnormal,
            "abnormal_return": abnormal,
            "pre_runup": window["pre_runup"],
            "amount": window["amount"],
            "confirmed": confirmed,
        })
    if not scores:
        return {}
    scores.sort(key=lambda row: (bool(row["confirmed"]), float(row["abnormal_return"]), float(row["amount"])), reverse=True)
    confirmed_rows = [row for row in scores if row["confirmed"]]
    if not confirmed_rows:
        return {
            "event_time": event_time,
            "breadth": 0.0,
            "confirmed_count": 0,
            "sample_size": len(scores),
            "avg_abnormal_return": 0.0,
            "max_pre_runup": max(float(row["pre_runup"]) for row in scores),
        }
    return {
        "event_time": event_time,
        "breadth": len(confirmed_rows) / len(scores),
        "confirmed_count": len(confirmed_rows),
        "sample_size": len(scores),
        "avg_abnormal_return": sum(float(row["abnormal_return"]) for row in confirmed_rows) / len(confirmed_rows),
        "max_pre_runup": max(float(row["pre_runup"]) for row in scores),
    }


def _cached_bars(reader: QeyesReader, cache: dict[str, list[dict[str, Any]]], code: str) -> list[dict[str, Any]]:
    key = str(code)
    if key not in cache:
        cache[key] = reader.daily_bars(key)
    return cache[key]


def _effectiveness_history_path(root: Path, config: dict[str, Any]) -> Path:
    raw = str(config.get("effectiveness_history") or "").strip()
    if raw:
        return Path(raw)
    return root / "data" / "memory" / "effectiveness_history.jsonl"


def _history_before_signal(row: dict[str, Any], triggered_at: str) -> bool:
    return effectiveness_history_before_as_of(row, triggered_at)


def _date_part(value: str) -> str:
    return date_part(value)


def _effectiveness_audit_payload(audit: dict[str, Any]) -> dict[str, Any]:
    return {
        "effectiveness_as_of": str(audit.get("as_of") or ""),
        "effectiveness_history_total_count": int(_number(audit.get("total_count"))),
        "effectiveness_history_used_count": int(_number(audit.get("used_count"))),
        "effectiveness_history_excluded_count": int(_number(audit.get("excluded_count"))),
        "effectiveness_history_future_or_same_day_count": int(_number(audit.get("future_or_same_day_count"))),
        "effectiveness_history_missing_date_count": int(_number(audit.get("missing_date_count"))),
        "effectiveness_history_used_latest_date": str(audit.get("used_latest_date") or ""),
        "effectiveness_history_as_of_violations_count": int(_number(audit.get("violations_count"))),
    }


def _event_window(rows: list[dict[str, Any]], event_date: str, post_window: int, pre_window: int) -> dict[str, Any]:
    if len(rows) < 2:
        return {}
    event_index = _first_index_on_or_after(rows, event_date)
    if event_index is None:
        return {}
    start_index = max(0, event_index - 1)
    end_index = min(len(rows) - 1, event_index + max(1, post_window))
    if end_index <= start_index:
        return {}
    pre_index = max(0, start_index - max(1, pre_window))
    start = _number(rows[start_index].get("close"))
    end = _number(rows[end_index].get("close"))
    pre_start = _number(rows[pre_index].get("close"))
    if start <= 0.0 or end <= 0.0:
        return {}
    return {
        "start_date": str(rows[start_index].get("date") or "")[:10],
        "end_date": str(rows[end_index].get("date") or "")[:10],
        "post_return": end / start - 1.0,
        "pre_runup": start / pre_start - 1.0 if pre_start > 0.0 and pre_index < start_index else 0.0,
        "amount": _number(rows[end_index].get("amount")),
    }


def _first_index_on_or_after(rows: list[dict[str, Any]], target_date: str) -> int | None:
    for index, row in enumerate(rows):
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date >= target_date:
            return index
    return None


def _return_between_dates(rows: list[dict[str, Any]], start_date: str, end_date: str) -> float:
    start_row = _row_on_or_after(rows, start_date)
    end_row = _row_on_or_before(rows, end_date)
    if not start_row or not end_row:
        return 0.0
    start = _number(start_row.get("close"))
    end = _number(end_row.get("close"))
    if start <= 0.0:
        return 0.0
    return end / start - 1.0


def _row_on_or_after(rows: list[dict[str, Any]], target_date: str) -> dict[str, Any] | None:
    for row in rows:
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date >= target_date:
            return row
    return None


def _row_on_or_before(rows: list[dict[str, Any]], target_date: str) -> dict[str, Any] | None:
    result = None
    for row in rows:
        date = str(row.get("date") or row.get("datetime") or "")[:10]
        if date <= target_date:
            result = row
    return result


def _second_wave_score_from_features(features: dict[str, Any]) -> float:
    effective_score = _number(features.get("effective_score"))
    chip_cooling = _number(features.get("chip_cooling") if features.get("chip_cooling") is not None else features.get("chip_cooling_score"))
    event_reaction = _number(features.get("event_reaction"))
    breadth = _number(features.get("event_breadth") if features.get("event_breadth") is not None else features.get("breadth"))
    attention_release = 1.0 if _boolish(features.get("attention_release")) else 0.0
    pre_runup = _number(features.get("pre_runup") if features.get("pre_runup") is not None else features.get("max_pre_runup"))
    score = (
        effective_score * 0.25
        + chip_cooling * 0.20
        + min(1.0, max(0.0, event_reaction / 0.10)) * 0.25
        + breadth * 0.15
        + attention_release * 0.10
        - min(1.0, max(0.0, pre_runup / 0.20)) * 0.15
    )
    return round(max(0.0, min(1.0, score)), 6)




def _rows_with_source(path: Path, source_type: str, start_date: str, end_date: str, sample_scope: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in read_jsonl(path):
        if not isinstance(row, dict):
            continue
        normalized = normalize_second_wave_signal({**row, "_source_path": str(path), "_source_type": source_type})
        if not normalized:
            continue
        if not _date_allowed(str(normalized.get("triggered_at") or "")[:10], start_date, end_date):
            continue
        if not _scope_allowed(str(normalized.get("sample_scope") or ""), sample_scope):
            continue
        rows.append({**row, "_source_path": str(path), "_source_type": source_type})
    return rows


def _snapshot_rows(path: Path, start_date: str, end_date: str, sample_scope: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    rows: list[dict[str, Any]] = []
    for key, source_type in (("signals", "snapshot_signal"), ("signal_candidates", "candidate")):
        values = payload.get(key) if isinstance(payload.get(key), list) else []
        for item in values:
            if not isinstance(item, dict):
                continue
            row = {**item, "_source_path": str(path), "_source_type": source_type}
            normalized = normalize_second_wave_signal(row)
            if not normalized:
                continue
            if not _date_allowed(str(normalized.get("triggered_at") or "")[:10], start_date, end_date):
                continue
            if not _scope_allowed(str(normalized.get("sample_scope") or ""), sample_scope):
                continue
            rows.append(row)
    return rows


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("signal_id") or "") or _fingerprint(row)
        current = by_key.get(key)
        if current is None or _source_priority(row) > _source_priority(current):
            by_key[key] = row
    return sorted(by_key.values(), key=lambda item: (str(item.get("triggered_at") or ""), str(item.get("signal_id") or "")))


def _source_priority(row: dict[str, Any]) -> int:
    return {"signal": 4, "snapshot_signal": 3, "candidate": 2, "historical_backfill": 1}.get(str(row.get("_source_type") or ""), 0)


def _date_allowed(value: str, start_date: str, end_date: str) -> bool:
    if start_date and value and value < start_date:
        return False
    if end_date and value and value > end_date:
        return False
    return True


def _add_missing(details: list[dict[str, Any]], row: dict[str, Any], reason: str, detail: Any) -> None:
    details.append({
        "signal_id": str(row.get("signal_id") or ""),
        "theme_id": str(row.get("theme_id") or ""),
        "theme_name": str(row.get("theme_name") or ""),
        "triggered_at": str(row.get("triggered_at") or ""),
        "horizon": str(row.get("horizon") or ""),
        "sample_scope": str(row.get("sample_scope") or ""),
        "reason": reason,
        "detail": str(detail or ""),
    })


def _is_usable(row: dict[str, Any]) -> bool:
    if str(row.get("data_status") or "") != "complete":
        return False
    if not (row.get("leader_pool") or row.get("sector_equal_pool")):
        return False
    return _number(row.get("event_reaction")) != 0.0 or _number(row.get("second_wave_score")) > 0.0


def _quality_warnings(
    samples: list[dict[str, Any]],
    complete_count: int,
    usable_count: int,
    legacy_count: int,
    immature_count: int,
    scope_counts: Counter[str],
    theme_missing: Counter[str],
    effectiveness_future_or_same_day_count: int = 0,
    effectiveness_violations_count: int = 0,
) -> list[str]:
    warnings: list[str] = []
    if samples and not complete_count:
        warnings.append("insufficient_scoring_samples")
    if complete_count and not usable_count:
        warnings.append("insufficient_scoring_samples")
    if any(bool(row.get("dormancy_days_missing")) for row in samples):
        warnings.append("missing_dormancy_days")
    if immature_count and immature_count / max(1, len(samples)) > 0.3:
        warnings.append("too_many_immature_outcomes")
    if complete_count and legacy_count == complete_count:
        warnings.append("legacy_only_samples")
    if samples and int(scope_counts.get("fake_rebound", 0)) / max(1, len(samples)) > 0.8:
        warnings.append("mostly_fake_rebound_samples")
    if effectiveness_future_or_same_day_count > 0:
        warnings.append("effectiveness_as_of_filtered_future_history")
    if effectiveness_violations_count > 0:
        warnings.append("effectiveness_as_of_violation")
    if theme_missing:
        top_theme, top_count = theme_missing.most_common(1)[0]
        if top_theme and top_count / max(1, sum(theme_missing.values())) >= 0.6:
            warnings.append("missing_data_concentrated_in_theme")
    return warnings


def _score_strength(score: dict[str, Any]) -> float:
    for key in ("rs", "abnormal_return", "excess_return"):
        if score.get(key) is not None:
            return _number(score.get(key))
    if score.get("return") is not None and score.get("benchmark_return") is not None:
        return _number(score.get("return")) - _number(score.get("benchmark_return"))
    return 0.0


def _fingerprint(row: dict[str, Any]) -> str:
    return "|".join([
        str(row.get("theme_id") or ""),
        str(row.get("theme_name") or ""),
        str(row.get("triggered_at") or row.get("timestamp") or ""),
        str(row.get("from_state") or ""),
        str(row.get("to_state") or ""),
        str(row.get("_source_path") or ""),
    ])


def _date_from_source_path(path: str) -> str:
    for part in Path(path).parts:
        if len(part) == 10 and part[4] == "-" and part[7] == "-":
            return part + "T09:30:00+08:00"
    return ""


def _unique_strings(values: Any) -> list[str]:
    result: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _boolish(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value) > 0
    return str(value).strip().lower() in {"true", "yes", "1", "release", "released"}


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _coverage_number(value: Any) -> float:
    if value is None or value == "":
        return 1.0
    return _number(value)


def _positive_number(*values: Any) -> float:
    for value in values:
        number = _number(value)
        if number > 0.0:
            return number
    return 0.0
