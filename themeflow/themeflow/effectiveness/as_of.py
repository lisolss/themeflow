from __future__ import annotations

from datetime import date, datetime
from typing import Any


def filter_effectiveness_history_before_as_of(
    rows: list[dict[str, Any]],
    as_of: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    as_of_date = date_part(as_of or "")
    used: list[dict[str, Any]] = []
    excluded_count = 0
    missing_date_count = 0
    latest_used_date = ""
    for row in rows:
        row_date = effectiveness_row_date(row)
        if not row_date:
            missing_date_count += 1
            used.append(row)
            continue
        if as_of_date and row_date >= as_of_date:
            excluded_count += 1
            continue
        used.append(row)
        if row_date > latest_used_date:
            latest_used_date = row_date
    return used, {
        "as_of": as_of or "",
        "as_of_date": as_of_date,
        "total_count": len(rows),
        "used_count": len(used),
        "excluded_count": excluded_count,
        "future_or_same_day_count": excluded_count,
        "missing_date_count": missing_date_count,
        "used_latest_date": latest_used_date,
        "violations_count": _violation_count(used, as_of_date),
    }


def effectiveness_history_before_as_of(row: dict[str, Any], as_of: str | None) -> bool:
    row_date = effectiveness_row_date(row)
    as_of_date = date_part(as_of or "")
    if not row_date or not as_of_date:
        return True
    return row_date < as_of_date


def effectiveness_row_date(row: dict[str, Any]) -> str:
    for key in ("sample_date", "timestamp", "triggered_at", "event_time", "date"):
        value = date_part(str(row.get(key) or ""))
        if value:
            return value
    return ""


def date_part(value: str | None) -> str:
    text = str(value or "").strip()
    if len(text) < 10:
        return ""
    candidate = text[:10]
    try:
        date.fromisoformat(candidate)
    except ValueError:
        return ""
    return candidate


def iso_now() -> str:
    return datetime.now().astimezone().isoformat()


def _violation_count(rows: list[dict[str, Any]], as_of_date: str) -> int:
    if not as_of_date:
        return 0
    count = 0
    for row in rows:
        row_date = effectiveness_row_date(row)
        if row_date and row_date >= as_of_date:
            count += 1
    return count
