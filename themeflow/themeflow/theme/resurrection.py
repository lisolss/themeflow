from __future__ import annotations

import math
from datetime import datetime

from themeflow.schemas import ResurrectionProfile


def build_resurrection_profile(storyline: dict, as_of_date: str | None = None) -> ResurrectionProfile:
    theme_id = str(storyline.get("storyline_id") or storyline.get("theme_id") or "")
    dates = sorted(_parse_date(value) for value in storyline.get("event_times") or [] if _parse_date(value))
    as_of = _parse_date(as_of_date or "") or (dates[-1] if dates else None)
    previous_wave_start = dates[0].date().isoformat() if dates else ""
    current_wave_start = dates[-1].date().isoformat() if dates else ""
    dormancy_days = _max_gap_days(dates)
    first_wave_duration = (dates[1] - dates[0]).days if len(dates) >= 2 else 0
    memory = _memory_score(int(storyline.get("events_count") or len(dates)), dormancy_days)
    chip_cooling = min(1.0, dormancy_days / 90.0) if dormancy_days else 0.0
    if as_of and dates:
        dormancy_days = max(dormancy_days, (as_of - dates[-1]).days if len(dates) == 1 else dormancy_days)
    return ResurrectionProfile(
        theme_id=theme_id,
        previous_wave_start=previous_wave_start,
        current_wave_start=current_wave_start,
        first_wave_duration=max(first_wave_duration, 0),
        dormancy_days=max(dormancy_days, 0),
        chip_cooling_score=round(chip_cooling, 3),
        memory_recognition_score=memory,
    )


def _parse_date(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt)], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _max_gap_days(dates: list[datetime]) -> int:
    if len(dates) < 2:
        return 0
    return max((dates[index] - dates[index - 1]).days for index in range(1, len(dates)))


def _memory_score(events_count: int, dormancy_days: int) -> float:
    if events_count <= 0:
        return 0.0
    return round(min(1.0, math.log1p(events_count) / 3.0 + min(dormancy_days, 180) / 360.0), 3)
