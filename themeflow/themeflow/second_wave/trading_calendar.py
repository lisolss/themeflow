from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Sequence


def filter_non_trading_source_signals(
    source_signals: Sequence[dict[str, Any]],
    market_root: Path | str,
    start_date: str = "",
    end_date: str = "",
    benchmark_codes: Sequence[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    trading_days = trading_days_from_market(Path(market_root), start_date, end_date, benchmark_codes=benchmark_codes)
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


def trading_days_from_market(
    market_root: Path,
    start_date: str = "",
    end_date: str = "",
    benchmark_codes: Sequence[str] | None = None,
) -> set[str]:
    start = _parse_date_for_filter(start_date)
    end = _parse_date_for_filter(end_date)
    daily_root = market_root / "d"
    if not daily_root.exists():
        return set()
    for code in benchmark_codes or ():
        days = _days_from_daily_file(daily_root / f"{code}.csv", start, end)
        if days:
            return days
    days: set[str] = set()
    for path in daily_root.glob("*.csv"):
        days.update(_days_from_daily_file(path, start, end))
    return days


def _days_from_daily_file(path: Path, start: str, end: str) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    except OSError:
        return set()
    if not lines:
        return set()
    header = [part.strip().lower() for part in lines[0].split(",")]
    date_index = header.index("datetime") if "datetime" in header else 0
    close_index = header.index("close") if "close" in header else -1
    days: set[str] = set()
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


def _date_part(value: str) -> str:
    text = str(value or "").strip()
    return text[:10] if _is_date(text[:10]) else ""


def _is_date(value: str) -> bool:
    if len(value) != 10:
        return False
    try:
        year, month, day = value.split("-")
        return len(year) == 4 and len(month) == 2 and len(day) == 2 and int(month) > 0 and int(day) > 0
    except (ValueError, TypeError):
        return False
