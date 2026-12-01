from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from themeflow.backtest.replay import replay_outcomes_from_market
from themeflow.core.archive import atomic_write_json, read_jsonl
from themeflow.market.benchmark import benchmark_candidates_from_config, benchmark_min_rows_from_config, resolve_benchmark_status
from themeflow.second_wave.data_prep import prepare_second_wave_backtest_data
from themeflow.second_wave.decision import second_wave_profile_quality_gate
from themeflow.second_wave.optimizer import optimize_second_wave_parameters
from themeflow.second_wave.samples import audit_second_wave_data, build_second_wave_samples, discover_second_wave_signals, load_second_wave_feature_context, normalize_second_wave_signal, write_jsonl
from themeflow.second_wave.trading_calendar import filter_non_trading_source_signals


def run_second_wave_backtest(
    project_root: Path | str,
    config_path: Path | str,
    start_date: str = "",
    end_date: str = "",
    horizons: tuple[int, ...] = (3, 5, 10),
    sample_scope: str = "all",
    optimizer_mode: str = "coarse_to_fine",
    max_combinations: int = 20000,
    allow_excessive: bool = False,
    progress: Callable[[dict[str, Any]], None] | None = None,
    max_workers: int = 1,
    parallel_backend: str = "process",
    profile_quality_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    def emit(stage: str, percent: int, message: str = "", **extra: Any) -> None:
        if progress is None:
            return
        progress({
            "stage": stage,
            "percent": max(0, min(100, int(percent))),
            "message": message,
            **extra,
        })

    started_at = datetime.now(timezone.utc).isoformat()
    root = Path(project_root)
    config = _read_json(Path(config_path))
    reports_root = Path(config.get("reports_root") or root / "reports")
    market_root = Path(config.get("market_root") or "")
    feature_context = load_second_wave_feature_context(root, config)
    run_id = "second_wave_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = reports_root / "backtest" / "second_wave" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    profile_quality_gate = second_wave_profile_quality_gate(profile_quality_gate)
    emit("start", 1, "初始化板块二波回测", run_id=run_id, run_dir=str(run_dir))

    data_preparation = prepare_second_wave_backtest_data(root, config, reports_root, market_root, start_date, end_date)
    historical_backfill = data_preparation.get("historical_backfill", {})
    if historical_backfill.get("signals_count"):
        emit(
            "historical_backfill",
            8,
            "historical second-wave backfill source generated",
            signals_count=historical_backfill.get("signals_count", 0),
            output=str(historical_backfill.get("output_path") or ""),
        )

    source_signals = [
        normalized
        for signal in discover_second_wave_signals(reports_root, start_date=start_date, end_date=end_date, sample_scope=sample_scope)
        for normalized in [normalize_second_wave_signal(signal, feature_context=feature_context)]
        if normalized
    ]
    source_signals, trading_day_filter = filter_non_trading_source_signals(
        source_signals,
        market_root,
        start_date,
        end_date,
        benchmark_codes=benchmark_candidates_from_config(config),
    )
    source_signals_path = run_dir / "second_wave_source_signals.jsonl"
    write_jsonl(source_signals_path, source_signals)
    emit(
        "discover_signals",
        15,
        "发现并归一化二波源信号",
        source_signals_count=len(source_signals),
        non_trading_excluded_count=trading_day_filter.get("excluded_count", 0),
    )

    benchmark_status: dict[str, Any] = {}
    outcomes_by_horizon: dict[int, list[dict[str, Any]]] = {}
    missing: list[str] = []
    if not reports_root.exists():
        missing.append("reports_root_missing")
    if not source_signals:
        missing.append("second_wave_signals_missing")
    if not market_root.exists():
        missing.append("market_root_missing")
    else:
        candidates = benchmark_candidates_from_config(config)
        benchmark_status = resolve_benchmark_status(market_root, candidates, min_rows=benchmark_min_rows_from_config(config))
        if not benchmark_status.get("ok"):
            missing.append("benchmark_invalid")
        bars_cache: dict[str, list[dict[str, Any]]] = {}
        for index, horizon in enumerate(horizons, start=1):
            outcome_path = run_dir / f"second_wave_outcomes_T{int(horizon)}.jsonl"
            emit(
                "replay_outcomes",
                15 + int(35 * (index - 1) / max(1, len(horizons))),
                f"回放 T+{int(horizon)} outcome",
                horizon=f"T+{int(horizon)}",
            )
            if source_signals:
                replay_outcomes_from_market(
                    source_signals_path,
                    market_root,
                    outcome_path,
                    benchmark_code=str(benchmark_status.get("code") or candidates[0]),
                    horizon_days=int(horizon),
                    signals=source_signals,
                    bars_cache=bars_cache,
                )
            else:
                outcome_path.write_text("", encoding="utf-8")
            outcomes_by_horizon[int(horizon)] = [row for row in read_jsonl(outcome_path) if isinstance(row, dict)]

    if not market_root.exists():
        for horizon in horizons:
            outcome_path = run_dir / f"second_wave_outcomes_T{int(horizon)}.jsonl"
            outcome_path.write_text("", encoding="utf-8")
            outcomes_by_horizon[int(horizon)] = []
    emit("replay_outcomes", 50, "outcome 回放完成", horizons=[f"T+{int(item)}" for item in horizons])

    emit("build_samples", 55, "构建二波回测样本")
    all_samples = build_second_wave_samples(source_signals, outcomes_by_horizon, horizons=horizons, sample_scope=sample_scope, feature_context=feature_context)
    for horizon in horizons:
        horizon_samples = [row for row in all_samples if int(row.get("horizon_days") or 0) == int(horizon)]
        write_jsonl(run_dir / f"second_wave_samples_T{int(horizon)}.jsonl", horizon_samples)

    emit("audit_data", 65, "审计样本完整性", samples_count=len(all_samples))
    data_audit = audit_second_wave_data(all_samples, horizons=horizons)
    data_audit["missing"] = sorted(set(missing + data_audit.get("quality_warnings", [])))
    data_audit["paths"] = {
        "reports_root": str(reports_root),
        "market_root": str(market_root),
        "source_signals_path": str(source_signals_path),
        "run_dir": str(run_dir),
    }
    data_audit["benchmark_status"] = benchmark_status
    data_audit["historical_backfill"] = historical_backfill
    data_audit["data_preparation"] = data_preparation
    data_audit["trading_day_filter"] = trading_day_filter
    preparation_warnings = list(data_preparation.get("warnings") or [])
    preparation_gaps = list(data_preparation.get("unresolved_gaps") or [])
    preparation_blockers = list(data_preparation.get("blockers") or [])
    if int(historical_backfill.get("signals_count") or 0) > 0:
        preparation_warnings.append("historical_backfill_proxy")
    if preparation_warnings:
        data_audit["quality_warnings"] = sorted(set(data_audit.get("quality_warnings", []) + preparation_warnings))
    if preparation_warnings or preparation_gaps or preparation_blockers:
        data_audit["missing"] = sorted(set(data_audit.get("missing", []) + preparation_warnings + preparation_gaps + preparation_blockers))
    data_audit["source_signals_count"] = len(source_signals)
    data_audit["source_signal_files_count"] = len({str(row.get("_source_path") or row.get("source_path") or "") for row in source_signals if row.get("_source_path") or row.get("source_path")})
    atomic_write_json(run_dir / "second_wave_data_audit.json", data_audit)

    emit(
        "optimize_parameters",
        75,
        "遍历二波参数组合",
        complete_samples_count=data_audit.get("complete_samples_count", 0),
        max_combinations=max_combinations,
        optimizer_mode=optimizer_mode,
        max_workers=max_workers,
        parallel_backend=parallel_backend,
    )
    optimization = optimize_second_wave_parameters(
        all_samples,
        horizons=horizons,
        optimizer_mode=optimizer_mode,
        max_combinations=max_combinations,
        allow_excessive=allow_excessive,
        max_workers=max_workers,
        parallel_backend=parallel_backend,
    )
    finished_at = datetime.now(timezone.utc).isoformat()
    emit("write_artifacts", 90, "写入二波推荐产物", candidate_count=optimization["candidate_count"])
    recommendation = {
        "run_id": run_id,
        "strategy": "second_wave",
        "generated_at": finished_at,
        "backtest_started_at": started_at,
        "backtest_finished_at": finished_at,
        "backtest_start_date": start_date,
        "backtest_end_date": end_date,
        "horizons": [f"T+{int(item)}" for item in horizons],
        "sample_scope": sample_scope,
        "optimizer_mode": optimizer_mode,
        "candidate_count": optimization["candidate_count"],
        "optimization_status": optimization["optimization_status"],
        "optimization_blockers": optimization["optimization_blockers"],
        "optimization_risk_flags": optimization["optimization_risk_flags"],
        "scoring_rows_count": optimization["scoring_rows_count"],
        "complete_rows_count": optimization["complete_rows_count"],
        "valid_candidate_count": optimization["valid_candidate_count"],
        "execution": optimization.get("execution", {}),
        "search_stages": optimization.get("search_stages", []),
        "data_audit": data_audit,
        "profiles": _stamp_profiles(optimization["profiles"], started_at, finished_at, start_date, end_date, horizons, profile_quality_gate),
        "top_candidates": optimization["top_candidates"],
        "parameter_groups": optimization["parameter_groups"],
        "parameter_search": optimization.get("parameter_search", {}),
        "profile_quality_gate": profile_quality_gate,
    }
    candidates_path = run_dir / "second_wave_candidate_params.jsonl"
    candidates_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in optimization["candidates"]),
        encoding="utf-8",
    )
    atomic_write_json(run_dir / "second_wave_pareto.json", {"run_id": run_id, "strategy": "second_wave", "pareto": optimization["pareto"]})
    recommendation_path = atomic_write_json(run_dir / "second_wave_recommendation.json", recommendation)
    (run_dir / "second_wave_attribution.md").write_text(_attribution_markdown(recommendation), encoding="utf-8")
    status = "completed" if data_audit.get("can_run_backtest") else "data_missing"
    if optimization["optimization_status"] == "invalid_for_optimization" and status == "completed":
        status = "data_quality_blocked"
    emit("completed", 100, "板块二波回测完成", status=status, candidate_count=optimization["candidate_count"])
    return {
        "run_id": run_id,
        "strategy": "second_wave",
        "status": status,
        "run_dir": str(run_dir),
        "recommendation_path": str(recommendation_path),
        "candidate_params_path": str(candidates_path),
        "data_audit_path": str(run_dir / "second_wave_data_audit.json"),
        "pareto_path": str(run_dir / "second_wave_pareto.json"),
        "attribution_path": str(run_dir / "second_wave_attribution.md"),
        "samples_count": len(all_samples),
        "candidate_count": optimization["candidate_count"],
        "requested_horizons": [f"T+{int(item)}" for item in horizons],
        "profiles": recommendation["profiles"],
        "profile_quality_gate": profile_quality_gate,
        "data_audit": data_audit,
    }


def _stamp_profiles(
    profiles: dict[str, dict[str, Any]],
    started_at: str,
    finished_at: str,
    start_date: str,
    end_date: str,
    horizons: tuple[int, ...],
    profile_quality_gate: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    stamped: dict[str, dict[str, Any]] = {}
    for name, profile in profiles.items():
        stamped[name] = {
            **profile,
            "profile_quality_gate": dict(profile_quality_gate),
            "backtest_started_at": started_at,
            "backtest_finished_at": finished_at,
            "backtest_start_date": start_date,
            "backtest_end_date": end_date,
            "horizons": [f"T+{int(item)}" for item in horizons],
        }
    return stamped


def _attribution_markdown(recommendation: dict[str, Any]) -> str:
    audit = recommendation.get("data_audit") if isinstance(recommendation.get("data_audit"), dict) else {}
    profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
    best = profiles.get("best_second_wave") if isinstance(profiles.get("best_second_wave"), dict) else {}
    metrics = best.get("metrics") if isinstance(best.get("metrics"), dict) else {}
    missed = best.get("missed_attribution") if isinstance(best.get("missed_attribution"), dict) else metrics.get("missed_attribution", {})
    missed = missed if isinstance(missed, dict) else {}
    missed_reasons = missed.get("rejected_by_primary") if isinstance(missed.get("rejected_by_primary"), list) else []
    missed_examples = missed.get("examples") if isinstance(missed.get("examples"), list) else []
    lines = [
        f"# Second Wave Backtest {recommendation.get('run_id', '')}",
        "",
        f"- Period: {recommendation.get('backtest_start_date') or '-'} to {recommendation.get('backtest_end_date') or '-'}",
        f"- Horizons: {', '.join(recommendation.get('horizons') or [])}",
        f"- Samples: {audit.get('complete_samples_count', 0)}/{audit.get('samples_count', 0)} complete",
        f"- Best avg leader excess: {metrics.get('avg_leader_excess', 0)}",
        f"- Resurrection precision: {metrics.get('resurrection_precision', 0)}",
        f"- Fake rebound filter rate: {metrics.get('fake_rebound_filter_rate', 0)}",
        f"- Risk flags: {', '.join(best.get('risk_flags') or []) or 'none'}",
        "",
        "## Missed Positive Attribution",
        "",
        f"- Missed count: {missed.get('missed_count', metrics.get('missed_count', 0))}",
    ]
    if missed_reasons:
        lines.append("- Rejected by: " + ", ".join(f"{item.get('reason', '')}={item.get('count', 0)}" for item in missed_reasons[:8] if isinstance(item, dict)))
    if missed_examples:
        lines.append("")
        lines.append("| signal_id | theme | horizon | reason | primary_excess |")
        lines.append("|---|---|---|---|---:|")
        for item in missed_examples[:10]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"| {item.get('signal_id', '')} | {item.get('theme_name') or item.get('theme_id', '')} | "
                f"{item.get('horizon', '')} | {item.get('reject_reason', '')} | {item.get('primary_excess_return', 0)} |"
            )
    lines.append("")
    return "\n".join(lines)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    return payload if isinstance(payload, dict) else {}
