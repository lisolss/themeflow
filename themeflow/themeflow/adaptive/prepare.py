from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.adaptive.engine import run_adaptive_backtest
from themeflow.backtest.replay import replay_outcomes_from_market
from themeflow.core.archive import atomic_write_json, read_jsonl
from themeflow.market.benchmark import benchmark_candidates_from_config, benchmark_min_rows_from_config, resolve_benchmark_status


def prepare_adaptive_backtest_data(
    project_root: Path | str,
    config_path: Path | str,
    output_dir: Path | str | None = None,
    horizon_days: int = 5,
    include_candidates: bool = True,
    auto_fill: bool = True,
) -> dict[str, Any]:
    root = Path(project_root)
    config = _read_json(Path(config_path))
    reports_root = Path(config.get("reports_root") or root / "reports")
    market_root = Path(config.get("market_root") or "")
    output = Path(output_dir) if output_dir else reports_root / "backtest" / "adaptive" / "prepared_latest"
    output.mkdir(parents=True, exist_ok=True)
    source_signals_path = output / f"source_signals_T{horizon_days}.jsonl"
    outcomes_path = output / f"outcomes_T{horizon_days}.jsonl"
    samples_path = output / f"adaptive_samples_T{horizon_days}.jsonl"

    discovered = _discover_signals(reports_root, include_candidates=include_candidates)
    _write_jsonl(source_signals_path, discovered)

    missing: list[str] = []
    if not reports_root.exists():
        missing.append("reports_root_missing")
    if not discovered:
        missing.append("signals_missing")
    benchmark_status: dict[str, Any] = {}
    if not market_root.exists():
        missing.append("market_root_missing")
    else:
        candidates = benchmark_candidates_from_config(config)
        benchmark_status = resolve_benchmark_status(market_root, candidates, min_rows=benchmark_min_rows_from_config(config))
        if not benchmark_status.get("ok"):
            missing.append("benchmark_invalid")
        if auto_fill and discovered:
            replay_outcomes_from_market(
                source_signals_path,
                market_root,
                outcomes_path,
                benchmark_code=str(benchmark_status.get("code") or candidates[0]),
                horizon_days=horizon_days,
            )

    outcomes = [row for row in read_jsonl(outcomes_path) if isinstance(row, dict)]
    samples = _build_samples(discovered, outcomes)
    _write_jsonl(samples_path, samples)
    complete_count = sum(1 for row in samples if str(row.get("data_status") or "") == "complete")
    quality = _sample_quality(samples)
    if samples and complete_count == 0:
        missing.append("complete_samples_missing")
    if samples and not quality["can_optimize_parameters"]:
        missing.append("scoring_samples_missing")

    audit = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizon": f"T+{horizon_days}",
        "include_candidates": include_candidates,
        "auto_fill": auto_fill,
        "paths": {
            "reports_root": str(reports_root),
            "market_root": str(market_root),
            "source_signals_path": str(source_signals_path),
            "outcomes_path": str(outcomes_path),
            "samples_path": str(samples_path),
        },
        "benchmark_status": benchmark_status,
        "source_signal_files_count": len({str(row.get("_source_path") or "") for row in discovered if row.get("_source_path")}),
        "source_signals_count": len(discovered),
        "outcomes_count": len(outcomes),
        "samples_count": len(samples),
        "complete_samples_count": complete_count,
        "outcome_complete_count": complete_count,
        "incomplete_samples_count": len(samples) - complete_count,
        "outcome_incomplete_count": len(samples) - complete_count,
        "feature_complete_count": quality["feature_complete_count"],
        "legacy_feature_fallback_count": quality["legacy_feature_fallback_count"],
        "tradable_samples_count": quality["tradable_samples_count"],
        "usable_samples_count": quality["usable_samples_count"],
        "unusable_samples_count": quality["unusable_samples_count"],
        "sample_quality_status": quality["sample_quality_status"],
        "quality_warnings": quality["quality_warnings"],
        "missing": sorted(set(missing)),
        "can_run_backtest": complete_count > 0,
        "can_optimize_parameters": quality["can_optimize_parameters"],
    }
    atomic_write_json(output / "data_audit.json", audit)
    return {
        **audit,
        "source_signals_path": str(source_signals_path),
        "outcomes_path": str(outcomes_path),
        "samples_path": str(samples_path),
    }


def run_adaptive_backtest_auto(
    project_root: Path | str,
    config_path: Path | str,
    horizon_days: int = 5,
    grid: dict[str, list[Any]] | None = None,
    current_parameters: dict[str, Any] | None = None,
    windows: tuple[int, ...] = (20, 10, 5),
) -> dict[str, Any]:
    root = Path(project_root)
    config = _read_json(Path(config_path))
    reports_root = Path(config.get("reports_root") or root / "reports")
    run_dir = reports_root / "backtest" / "adaptive" / ("adaptive_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S"))
    attempted: list[dict[str, Any]] = []
    data_audit: dict[str, Any] = {}
    quality_blocked_audit: dict[str, Any] = {}
    for horizon in _fallback_horizons(horizon_days):
        data_audit = prepare_adaptive_backtest_data(
            root,
            config_path,
            output_dir=run_dir,
            horizon_days=horizon,
            include_candidates=True,
            auto_fill=True,
        )
        attempted.append({
            "horizon_days": horizon,
            "horizon": data_audit.get("horizon", f"T+{horizon}"),
            "complete_samples_count": data_audit.get("complete_samples_count", 0),
            "usable_samples_count": data_audit.get("usable_samples_count", 0),
            "samples_count": data_audit.get("samples_count", 0),
            "missing": data_audit.get("missing", []),
            "can_run_backtest": data_audit.get("can_run_backtest", False),
            "can_optimize_parameters": data_audit.get("can_optimize_parameters", False),
        })
        if data_audit["can_optimize_parameters"]:
            break
        if data_audit.get("can_run_backtest") and not quality_blocked_audit:
            quality_blocked_audit = dict(data_audit)
    if not data_audit.get("can_optimize_parameters") and quality_blocked_audit:
        data_audit = quality_blocked_audit
    data_audit["attempted_horizons"] = attempted
    atomic_write_json(run_dir / "data_audit.json", data_audit)
    if not data_audit["can_run_backtest"]:
        result = {
            "run_id": run_dir.name,
            "status": "data_missing",
            "recommendation_path": "",
            "candidate_params_path": "",
            "samples_path": data_audit["samples_path"],
            "data_audit": data_audit,
        }
        atomic_write_json(run_dir / "data_audit.json", data_audit)
        return result
    if not data_audit.get("can_optimize_parameters"):
        result = {
            "run_id": run_dir.name,
            "status": "data_quality_blocked",
            "recommendation_path": "",
            "candidate_params_path": "",
            "samples_path": data_audit["samples_path"],
            "data_audit": data_audit,
        }
        atomic_write_json(run_dir / "data_audit.json", data_audit)
        return result

    result = run_adaptive_backtest(
        data_audit["samples_path"],
        run_dir,
        grid=grid,
        current_parameters=current_parameters,
        windows=windows,
    )
    recommendation_path = Path(result["recommendation_path"])
    recommendation = _read_json(recommendation_path)
    recommendation["samples_path"] = data_audit["samples_path"]
    recommendation["data_audit"] = data_audit
    atomic_write_json(recommendation_path, recommendation)
    return {
        **result,
        "samples_path": data_audit["samples_path"],
        "data_audit": data_audit,
        "status": "completed",
    }


def _fallback_horizons(horizon_days: int) -> list[int]:
    result: list[int] = []
    for value in (horizon_days, 3, 1):
        horizon = max(1, int(value))
        if horizon not in result:
            result.append(horizon)
    return result


def _discover_signals(reports_root: Path, include_candidates: bool) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(reports_root.glob("daily/*/signals.jsonl")):
        rows.extend(_rows_with_source(path, "signal"))
    for path in sorted(reports_root.glob("intraday/*/*/signals.jsonl")):
        rows.extend(_rows_with_source(path, "signal"))
    if include_candidates:
        for path in sorted(reports_root.glob("daily/*/snapshot_pre_market.json")):
            rows.extend(_snapshot_rows(path))
        for path in sorted(reports_root.glob("intraday/*/*/snapshot.json")):
            rows.extend(_snapshot_rows(path))
    return _dedupe_signals(rows)


def _snapshot_rows(path: Path) -> list[dict[str, Any]]:
    payload = _read_json(path)
    rows: list[dict[str, Any]] = []
    if not isinstance(payload, dict):
        return rows
    for key, source_type in (("signals", "snapshot_signal"), ("signal_candidates", "candidate")):
        values = payload.get(key) if isinstance(payload.get(key), list) else []
        for item in values:
            if isinstance(item, dict):
                rows.append(_normalize_signal({**item, "_source_path": str(path), "_source_type": source_type}))
    return rows


def _rows_with_source(path: Path, source_type: str) -> list[dict[str, Any]]:
    return [
        _normalize_signal({**row, "_source_path": str(path), "_source_type": source_type})
        for row in read_jsonl(path)
        if isinstance(row, dict)
    ]


def _normalize_signal(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    details = [item for item in normalized.get("evidence_details") or [] if isinstance(item, dict)]
    if not str(normalized.get("triggered_at") or normalized.get("timestamp") or "").strip():
        derived_time = _first_detail_timestamp(details) or _date_from_source_path(str(normalized.get("_source_path") or ""))
        if derived_time:
            normalized["triggered_at"] = derived_time
    if not normalized.get("leader_pool"):
        leaders = _leaders_from_details(details)
        if leaders:
            normalized["leader_pool"] = leaders
    features = normalized.get("ranking_features") if isinstance(normalized.get("ranking_features"), dict) else {}
    features = {**_features_from_details(details), **features}
    if features:
        normalized["ranking_features"] = features
    if normalized.get("ranking_score") is None and normalized.get("confidence") is not None:
        normalized["ranking_score"] = normalized.get("confidence")
    if normalized.get("effective_score") is None and features.get("effective_score") is not None:
        normalized["effective_score"] = features.get("effective_score")
    if normalized.get("historical_hit_rate") is None and features.get("historical_hit_rate") is not None:
        normalized["historical_hit_rate"] = features.get("historical_hit_rate")
    if not str(normalized.get("signal_id") or "").strip():
        normalized["signal_id"] = "adaptive_" + hashlib.sha1(_signal_fingerprint(normalized).encode("utf-8")).hexdigest()[:16]
    return normalized


def _first_detail_timestamp(details: list[dict[str, Any]]) -> str:
    for item in details:
        value = str(item.get("timestamp") or item.get("event_time") or "").strip()
        if value:
            return value
        payload = item.get("value") if isinstance(item.get("value"), dict) else {}
        value = str(payload.get("event_time") or payload.get("event_date") or "").strip()
        if value:
            return value if "T" in value or " " in value else value + "T09:30:00+08:00"
    return ""


def _date_from_source_path(path: str) -> str:
    for part in Path(path).parts:
        if len(part) == 10 and part[4] == "-" and part[7] == "-":
            return part + "T09:30:00+08:00"
    return ""


def _leaders_from_details(details: list[dict[str, Any]]) -> list[str]:
    leaders: list[str] = []
    for item in details:
        evidence_type = str(item.get("evidence_type") or "")
        if evidence_type not in {"leader", "relative_strength", "event_reaction", "intraday_capital"}:
            continue
        payload = item.get("value") if isinstance(item.get("value"), dict) else {}
        for code in payload.get("leaders") or []:
            text = str(code).strip()
            if text and text not in leaders:
                leaders.append(text)
        for score in payload.get("scores") or []:
            if isinstance(score, dict):
                text = str(score.get("code") or "").strip()
                if text and text not in leaders:
                    leaders.append(text)
    return leaders[:20]


def _features_from_details(details: list[dict[str, Any]]) -> dict[str, float]:
    features: dict[str, float] = {}
    for item in details:
        evidence_type = str(item.get("evidence_type") or "")
        payload = item.get("value") if isinstance(item.get("value"), dict) else {}
        if evidence_type in {"leader", "relative_strength", "event_reaction", "intraday_capital"}:
            scores = [score for score in payload.get("scores") or [] if isinstance(score, dict)]
            rs_values = [_score_strength(score) for score in scores if _score_strength(score) > 0.0]
            if payload.get("best_rs") is not None:
                rs_values.append(_number(payload.get("best_rs")))
            if evidence_type == "event_reaction" and payload.get("avg_abnormal_return") is not None:
                rs_values.append(_number(payload.get("avg_abnormal_return")))
            if rs_values:
                features["leader_rs"] = max(features.get("leader_rs", 0.0), max(rs_values))
        if evidence_type in {"breadth", "breadth_delta", "event_reaction"} and payload.get("breadth") is not None:
            features["breadth"] = max(features.get("breadth", 0.0), _number(payload.get("breadth")))
        if evidence_type == "effectiveness":
            if payload.get("effective_score") is not None:
                features["effective_score"] = _number(payload.get("effective_score"))
            if payload.get("historical_hit_rate") is not None:
                features["historical_hit_rate"] = _number(payload.get("historical_hit_rate"))
        if evidence_type == "chip_cooling" and payload.get("chip_cooling_score") is not None:
            features["chip_cooling"] = _number(payload.get("chip_cooling_score"))
    return features


def _signal_fingerprint(row: dict[str, Any]) -> str:
    return "|".join([
        str(row.get("theme_id") or ""),
        str(row.get("theme_name") or ""),
        str(row.get("display_name") or ""),
        str(row.get("triggered_at") or ""),
        str(row.get("from_state") or ""),
        str(row.get("to_state") or ""),
        str(row.get("_source_path") or ""),
    ])


def _dedupe_signals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = _signal_key(row)
        current = by_key.get(key)
        if current is None or _source_priority(row) > _source_priority(current):
            by_key[key] = row
    return sorted(by_key.values(), key=lambda row: (str(row.get("triggered_at") or ""), str(row.get("signal_id") or ""), str(row.get("_source_path") or "")))


def _signal_key(row: dict[str, Any]) -> str:
    signal_id = str(row.get("signal_id") or "").strip()
    if signal_id:
        return "signal:" + signal_id
    return "|".join([
        str(row.get("theme_id") or ""),
        str(row.get("theme_name") or ""),
        str(row.get("triggered_at") or ""),
        str(row.get("from_state") or ""),
        str(row.get("to_state") or ""),
    ])


def _source_priority(row: dict[str, Any]) -> int:
    return {"signal": 3, "snapshot_signal": 2, "candidate": 1}.get(str(row.get("_source_type") or ""), 0)


def _build_samples(signals: list[dict[str, Any]], outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    outcome_by_signal = {str(row.get("signal_id") or ""): row for row in outcomes if str(row.get("signal_id") or "")}
    samples: list[dict[str, Any]] = []
    for signal in signals:
        outcome = outcome_by_signal.get(str(signal.get("signal_id") or "")) or {}
        features = dict(signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {})
        ranking_score = _number(signal.get("ranking_score") or features.get("ranking_score"))
        native_feature_complete = _has_native_scoring_features(signal, features, ranking_score)
        legacy = _legacy_feature_fallback(signal, features, ranking_score) if not native_feature_complete else {}
        legacy_feature_fallback = bool(legacy)
        if legacy:
            features.update(legacy.get("ranking_features", {}))
            ranking_score = _number(legacy.get("ranking_score", ranking_score))
        feature_quality = "complete" if native_feature_complete else ("legacy" if legacy_feature_fallback else "missing")
        sample = {
            "signal_id": str(signal.get("signal_id") or ""),
            "theme_id": str(signal.get("theme_id") or ""),
            "theme_name": str(signal.get("theme_name") or ""),
            "display_name": str(signal.get("display_name") or signal.get("theme_name") or ""),
            "triggered_at": str(signal.get("triggered_at") or signal.get("timestamp") or ""),
            "from_state": str(signal.get("from_state") or ""),
            "to_state": str(signal.get("to_state") or ""),
            "priority": str(signal.get("priority") or ""),
            "signal_type": str(signal.get("signal_type") or ""),
            "data_status": str(outcome.get("data_status") or "missing_outcome"),
            "ranking_score": ranking_score,
            "effective_score": _number(signal.get("effective_score") or features.get("effective_score")),
            "historical_hit_rate": _number(signal.get("historical_hit_rate") or features.get("historical_hit_rate")),
            "sector_equal_return": _number(outcome.get("sector_equal_return")),
            "leader_equal_return": _number(outcome.get("leader_equal_return")),
            "benchmark_return": _number(outcome.get("benchmark_return")),
            "excess_return_sector": _number(outcome.get("excess_return_sector")),
            "excess_return_leader": _number(outcome.get("excess_return_leader")),
            "max_drawdown": _number(outcome.get("max_drawdown")),
            "hit": bool(outcome.get("hit", False)),
            "failure_reason": str(outcome.get("failure_reason") or ""),
            "ranking_features": features,
            "leader_pool": list(signal.get("leader_pool") or []),
            "sector_equal_pool": list(signal.get("sector_equal_pool") or []),
            "feature_quality": feature_quality,
            "native_feature_complete": native_feature_complete,
            "legacy_feature_fallback": legacy_feature_fallback,
            "legacy_feature_fallback_reason": str(legacy.get("reason") or ""),
            "source_path": str(signal.get("_source_path") or ""),
            "source_type": str(signal.get("_source_type") or ""),
        }
        samples.append(sample)
    return samples


def _sample_quality(samples: list[dict[str, Any]]) -> dict[str, Any]:
    complete = [row for row in samples if str(row.get("data_status") or "") == "complete"]
    feature_complete_count = sum(1 for row in complete if bool(row.get("native_feature_complete")))
    legacy_count = sum(1 for row in complete if bool(row.get("legacy_feature_fallback")))
    tradable_count = sum(1 for row in complete if _has_tradable_pool(row))
    usable_count = sum(1 for row in complete if _is_usable_scoring_sample(row))
    warnings: list[str] = []
    if samples and not complete:
        warnings.append("no_complete_outcomes")
    if complete and tradable_count == 0:
        warnings.append("no_tradable_samples")
    if complete and usable_count == 0:
        warnings.append("no_scoring_samples")
    if complete and feature_complete_count + legacy_count < len(complete):
        warnings.append("feature_missing")
    if legacy_count:
        warnings.append("legacy_feature_fallback")
    return {
        "feature_complete_count": feature_complete_count,
        "legacy_feature_fallback_count": legacy_count,
        "tradable_samples_count": tradable_count,
        "usable_samples_count": usable_count,
        "unusable_samples_count": max(0, len(samples) - usable_count),
        "sample_quality_status": "ok" if usable_count else ("waiting_for_outcome" if samples and not complete else "blocked"),
        "quality_warnings": warnings,
        "can_optimize_parameters": usable_count > 0,
    }


def _has_native_scoring_features(signal: dict[str, Any], features: dict[str, Any], ranking_score: float) -> bool:
    return (
        ranking_score > 0.0
        and _feature_value(signal, features, "leader_rs") > 0.0
        and _feature_value(signal, features, "breadth") > 0.0
    )


def _legacy_feature_fallback(signal: dict[str, Any], features: dict[str, Any], ranking_score: float) -> dict[str, Any]:
    priority = str(signal.get("priority") or "").strip().upper()
    score_map = {"P0": 0.72, "P1": 0.58, "P2": 0.45}
    if priority not in score_map:
        return {}
    leader_pool = [item for item in signal.get("leader_pool") or [] if str(item).strip()]
    sector_pool = [item for item in signal.get("sector_equal_pool") or [] if str(item).strip()]
    if not leader_pool and not sector_pool:
        return {}
    fallback_features: dict[str, float] = {}
    if _feature_value(signal, features, "leader_rs") <= 0.0 and leader_pool:
        fallback_features["leader_rs"] = 0.031 if priority in {"P0", "P1"} else 0.021
    if _feature_value(signal, features, "breadth") <= 0.0 and sector_pool:
        fallback_features["breadth"] = 0.50 if priority in {"P0", "P1"} and len(sector_pool) >= 2 else 0.45
    fallback_score = ranking_score if ranking_score > 0.0 else score_map[priority]
    if not fallback_features and fallback_score == ranking_score:
        return {}
    return {
        "ranking_score": fallback_score,
        "ranking_features": fallback_features,
        "reason": f"legacy_priority_{priority.lower()}_pool_baseline",
    }


def _has_tradable_pool(row: dict[str, Any]) -> bool:
    return bool(row.get("leader_pool") or row.get("sector_equal_pool"))


def _is_usable_scoring_sample(row: dict[str, Any]) -> bool:
    if str(row.get("data_status") or "") != "complete":
        return False
    if not _has_tradable_pool(row):
        return False
    features = row.get("ranking_features") if isinstance(row.get("ranking_features"), dict) else {}
    return (
        _number(row.get("ranking_score")) > 0.0
        and _feature_value(row, features, "leader_rs") > 0.0
        and _feature_value(row, features, "breadth") > 0.0
    )


def _feature_value(row: dict[str, Any], features: dict[str, Any], key: str) -> float:
    if key in features:
        return _number(features.get(key))
    return _number(row.get(key))


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    return payload if isinstance(payload, dict) else {}


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")


def _score_strength(score: dict[str, Any]) -> float:
    for key in ("rs", "abnormal_return", "excess_return"):
        if score.get(key) is not None:
            return _number(score.get(key))
    if score.get("return") is not None and score.get("benchmark_return") is not None:
        return _number(score.get("return")) - _number(score.get("benchmark_return"))
    return 0.0


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
