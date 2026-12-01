from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from themeflow.market.benchmark import benchmark_candidates_from_config
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.second_wave.historical import build_historical_second_wave_signals
from themeflow.second_wave.samples import discover_second_wave_signals, normalize_second_wave_signal, write_jsonl


def prepare_second_wave_backtest_data(
    project_root: Path | str,
    config: dict[str, Any],
    reports_root: Path | str,
    market_root: Path | str,
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    root = Path(project_root)
    reports = Path(reports_root)
    market = Path(market_root)
    calendar = _expected_trading_dates(market, config, start_date, end_date)
    expected_dates = list(calendar.get("dates") or [])
    coverage_before = _coverage(reports, start_date, end_date, expected_dates)
    actions: list[str] = []
    warnings: list[str] = []
    blockers: list[str] = []
    unresolved_gaps: list[str] = []
    conclusions: list[str] = []
    backfill = _empty_backfill_summary(root, config, market)

    native_reports_available = int(coverage_before.get("native_report_dates_count") or 0) > 0
    native_report_gap = int(coverage_before.get("native_missing_report_dates_count") or 0) > 0
    needs_backfill = not native_reports_available or native_report_gap
    if native_reports_available:
        conclusions.append("native_second_wave_sources_available")
    if native_report_gap:
        warnings.append("partial_native_source_coverage" if native_reports_available else "native_source_coverage_missing")
        unresolved_gaps.append("native_report_dates_missing")
        conclusions.append("native_report_coverage_incomplete_historical_backfill_attempted")

    if needs_backfill:
        backfill = _build_historical_backfill(root, config, reports, market, start_date, end_date)
        if backfill.get("enabled") and int(backfill.get("signals_count") or 0) > 0:
            actions.append("historical_backfill_generated")
            warnings.append("historical_backfill_proxy")
            if native_reports_available:
                conclusions.append("partial_native_sources_historical_proxy_added")
            else:
                conclusions.append("native_sources_missing_historical_proxy_used")
        else:
            reason = str(backfill.get("reason") or "historical_backfill_empty")
            warnings.append("historical_backfill_failed")
            unresolved_gaps.append(reason)
            if native_reports_available:
                conclusions.append("native_sources_available_but_gap_backfill_failed")
            else:
                blockers.append("second_wave_source_unavailable")
                conclusions.append("no_native_or_backfilled_second_wave_source")

    if not market.exists():
        unresolved_gaps.append("market_root_missing")
        blockers.append("market_root_missing")
    effectiveness_path = Path(config.get("effectiveness_history") or root / "data" / "memory" / "effectiveness_history.jsonl")
    if needs_backfill and not effectiveness_path.exists():
        unresolved_gaps.append("effectiveness_history_missing")
    coverage_after = _coverage(reports, start_date, end_date, expected_dates)
    if coverage_after["total_source_count"] <= 0 and "second_wave_source_unavailable" not in blockers:
        blockers.append("second_wave_source_unavailable")
    if blockers:
        status = "blocked"
    elif warnings:
        status = "ready_with_warnings"
    else:
        status = "ready"
    return {
        "status": status,
        "start_date": start_date,
        "end_date": end_date,
        "calendar": {key: value for key, value in calendar.items() if key != "dates"},
        "coverage": coverage_after,
        "coverage_before": coverage_before,
        "actions": sorted(set(actions)),
        "warnings": sorted(set(warnings)),
        "blockers": sorted(set(blockers)),
        "unresolved_gaps": sorted(set(unresolved_gaps)),
        "conclusions": conclusions,
        "historical_backfill": backfill,
    }


def _build_historical_backfill(
    root: Path,
    config: dict[str, Any],
    reports: Path,
    market: Path,
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    if not start_date or not end_date:
        return {"enabled": False, "reason": "date_range_required"}
    effectiveness_path = Path(config.get("effectiveness_history") or root / "data" / "memory" / "effectiveness_history.jsonl")
    if not effectiveness_path.exists():
        return {"enabled": False, "reason": "effectiveness_history_missing", "path": str(effectiveness_path)}
    if not market.exists():
        return {"enabled": False, "reason": "market_root_missing", "path": str(market)}
    output_path = reports / "backfill" / "second_wave" / f"second_wave_signals_{start_date}_{end_date}.jsonl"
    result = build_historical_second_wave_signals(
        effectiveness_history_path=effectiveness_path,
        market_root=market,
        start_date=start_date,
        end_date=end_date,
    )
    write_jsonl(output_path, list(result.get("signals") or []))
    return {
        "enabled": True,
        "source": "effectiveness_history",
        "data_quality": "historical_backfill_proxy",
        "output_path": str(output_path),
        "signals_count": int(result.get("signals_count") or 0),
        "history_rows_count": int(result.get("history_rows_count") or 0),
        "start_date": start_date,
        "end_date": end_date,
        "skipped": result.get("skipped", {}),
    }


def _empty_backfill_summary(root: Path, config: dict[str, Any], market: Path) -> dict[str, Any]:
    effectiveness_path = Path(config.get("effectiveness_history") or root / "data" / "memory" / "effectiveness_history.jsonl")
    return {
        "enabled": False,
        "reason": "not_needed",
        "effectiveness_history_path": str(effectiveness_path),
        "market_root": str(market),
    }


def _coverage(reports: Path, start_date: str, end_date: str, expected_dates: list[str] | None = None) -> dict[str, Any]:
    native_dates: Counter[str] = Counter()
    native_report_dates = _native_report_dates(reports, start_date, end_date)
    backfill_dates: Counter[str] = Counter()
    source_types: Counter[str] = Counter()
    native_count = 0
    backfill_count = 0
    for row in discover_second_wave_signals(reports, start_date=start_date, end_date=end_date, sample_scope="all"):
        source_type = str(row.get("_source_type") or "")
        day = _source_day(row)
        if source_type == "historical_backfill":
            backfill_count += 1
            if day:
                backfill_dates[day] += 1
        else:
            native_count += 1
            if day:
                native_dates[day] += 1
        source_types[source_type] += 1
    expected = sorted(set(expected_dates or []))
    source_dates = sorted(set(native_dates) | set(backfill_dates))
    native_report_date_values = sorted(day for day in native_report_dates if day)
    missing_native_report_dates = [day for day in expected if day not in native_report_dates]
    missing_source_dates = [day for day in expected if day not in set(source_dates)]
    return {
        "expected_trading_dates_count": len(expected),
        "expected_trading_dates": expected,
        "native_source_count": native_count,
        "backfill_source_count": backfill_count,
        "total_source_count": native_count + backfill_count,
        "native_source_dates_count": len(native_dates),
        "backfill_source_dates_count": len(backfill_dates),
        "native_source_dates": sorted(day for day in native_dates if day),
        "backfill_source_dates": sorted(day for day in backfill_dates if day),
        "source_dates": source_dates,
        "source_dates_count": len(source_dates),
        "missing_source_dates": missing_source_dates,
        "missing_source_dates_count": len(missing_source_dates),
        "native_report_dates": native_report_date_values,
        "native_report_dates_count": len(native_report_date_values),
        "native_report_file_count": sum(native_report_dates.values()),
        "native_missing_report_dates": missing_native_report_dates,
        "native_missing_report_dates_count": len(missing_native_report_dates),
        "native_report_coverage_ratio": _coverage_ratio(len(native_report_date_values), len(expected)),
        "source_date_coverage_ratio": _coverage_ratio(len(source_dates), len(expected)),
        "source_types": dict(source_types),
    }


def _source_day(row: dict[str, Any]) -> str:
    for key in ("triggered_at", "timestamp", "event_time"):
        day = str(row.get(key) or "")[:10]
        if _date_allowed(day, "", ""):
            return day
    normalized = normalize_second_wave_signal(row)
    if normalized:
        day = str(normalized.get("triggered_at") or normalized.get("timestamp") or "")[:10]
        if _date_allowed(day, "", ""):
            return day
    source_path = str(row.get("_source_path") or row.get("source_path") or "")
    for part in Path(source_path).parts:
        if _date_allowed(part, "", ""):
            return part
    return ""


def _native_report_dates(reports: Path, start_date: str, end_date: str) -> Counter[str]:
    dates: Counter[str] = Counter()
    patterns = (
        ("daily/*/signals.jsonl", 1),
        ("daily/*/snapshot_pre_market.json", 1),
        ("intraday/*/*/signals.jsonl", 2),
        ("intraday/*/*/snapshot.json", 2),
    )
    for pattern, parent_offset in patterns:
        for path in sorted(reports.glob(pattern)):
            parent = path
            for _ in range(parent_offset):
                parent = parent.parent
            day = parent.name
            if _date_allowed(day, start_date, end_date):
                dates[day] += 1
    return dates


def _expected_trading_dates(market: Path, config: dict[str, Any], start_date: str, end_date: str) -> dict[str, Any]:
    if not start_date or not end_date:
        return {"source": "date_range_required", "dates": []}
    if market.exists():
        reader = QeyesReader(market)
        for code in benchmark_candidates_from_config(config):
            rows = reader.daily_bars(code)
            dates = sorted({str(row.get("date") or "")[:10] for row in rows if _date_allowed(str(row.get("date") or "")[:10], start_date, end_date)})
            if dates:
                return {"source": "benchmark_daily_bars", "benchmark_code": code, "dates_count": len(dates), "dates": dates}
    dates = _weekdays_between(start_date, end_date)
    return {"source": "weekday_calendar_fallback", "dates_count": len(dates), "dates": dates}


def _weekdays_between(start_date: str, end_date: str) -> list[str]:
    try:
        current = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        return []
    if end < current:
        return []
    values: list[str] = []
    while current <= end:
        if current.weekday() < 5:
            values.append(current.isoformat())
        current += timedelta(days=1)
    return values


def _date_allowed(value: str, start_date: str, end_date: str) -> bool:
    if len(value) != 10:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    if start_date and value < start_date:
        return False
    if end_date and value > end_date:
        return False
    return True


def _coverage_ratio(covered_count: int, expected_count: int) -> float:
    if expected_count <= 0:
        return 1.0 if covered_count > 0 else 0.0
    return round(max(0.0, min(1.0, covered_count / expected_count)), 6)
