from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from themeflow.core.archive import read_jsonl
from themeflow.effectiveness.engine import DriverEffectivenessEngine
from themeflow.market.sector_map import SectorMap


def build_historical_second_wave_signals(
    effectiveness_history_path: Path | str,
    market_root: Path | str,
    start_date: str,
    end_date: str,
    min_dormancy_days: int = 30,
    max_signals_per_day: int = 80,
) -> dict[str, Any]:
    history = [row for row in read_jsonl(effectiveness_history_path) if isinstance(row, dict)]
    sector_map = SectorMap.from_market_root(market_root)
    groups = _history_groups(history)
    signals: list[dict[str, Any]] = []
    skipped: defaultdict[str, int] = defaultdict(int)
    for key, rows in groups.items():
        rows.sort(key=lambda row: (str(row.get("sample_date") or ""), str(row.get("horizon") or "")))
        previous_day = ""
        seen_days: set[str] = set()
        for row in rows:
            sample_day = _date_part(str(row.get("sample_date") or row.get("timestamp") or ""))
            if not sample_day or sample_day in seen_days:
                continue
            seen_days.add(sample_day)
            if sample_day < start_date or sample_day > end_date:
                if sample_day < start_date:
                    previous_day = sample_day
                continue
            if not previous_day:
                skipped["no_prior_wave"] += 1
                previous_day = sample_day
                continue
            dormancy_days = _days_between(previous_day, sample_day)
            previous_day = sample_day
            if dormancy_days < min_dormancy_days:
                skipped["dormancy_too_short"] += 1
                continue
            prior_rows = [item for item in rows if _date_part(str(item.get("sample_date") or item.get("timestamp") or "")) < sample_day]
            signal = _signal_from_history_row(row, prior_rows, key, sector_map, dormancy_days)
            if signal:
                signals.append(signal)
            else:
                skipped["missing_pool"] += 1
    signals = _cap_by_day(signals, max_signals_per_day)
    return {
        "signals": signals,
        "signals_count": len(signals),
        "history_rows_count": len(history),
        "skipped": dict(skipped),
        "start_date": start_date,
        "end_date": end_date,
        "source": "effectiveness_history",
        "data_quality": "historical_backfill_proxy",
    }


def _signal_from_history_row(
    row: dict[str, Any],
    prior_rows: list[dict[str, Any]],
    key: str,
    sector_map: SectorMap,
    dormancy_days: int,
) -> dict[str, Any] | None:
    theme_name = str(row.get("theme_name") or key)
    concepts = _unique_strings(row.get("concepts") or [])
    industries = _unique_strings(row.get("industries") or [])
    sector_pool = _pool_for(concepts, industries, theme_name, sector_map)
    if not sector_pool:
        return None
    leader_pool = sector_pool[:5]
    sample_day = _date_part(str(row.get("sample_date") or row.get("timestamp") or ""))
    effectiveness = DriverEffectivenessEngine().score_driver(
        {
            "theme_name": theme_name,
            "event_type": str(row.get("event_type") or "historical_backfill"),
            "concepts": concepts or [theme_name],
            "attention_state": str(row.get("attention_state") or "historical_backfill"),
        },
        [item for item in prior_rows if isinstance(item, dict)],
    )
    historical_hit_rate = _hit_rate(prior_rows)
    avg_excess = max(_avg_positive([_number(item.get("excess_return_leader")) for item in prior_rows]), _avg_positive([_number(item.get("excess_return_sector")) for item in prior_rows]))
    effective_score = max(_number(effectiveness.get("effective_score")), 0.25 + historical_hit_rate * 0.45 + min(0.30, max(avg_excess, 0.0) / 0.15 * 0.30))
    chip_cooling = min(1.0, max(0.0, dormancy_days / 90.0))
    signal_id = "hist_second_wave_" + hashlib.sha1(f"{theme_name}|{sample_day}|{key}".encode("utf-8", errors="ignore")).hexdigest()[:16]
    features = {
        "second_wave_score": 0.0,
        "event_reaction": 0.0,
        "breadth": 0.0,
        "event_breadth": 0.0,
        "event_confirmed_count": 0,
        "event_time": f"{sample_day} 09:30:00",
        "chip_cooling": round(chip_cooling, 6),
        "chip_cooling_score": round(chip_cooling, 6),
        "dormancy_days": int(dormancy_days),
        "effective_score": round(effective_score, 6),
        "historical_hit_rate": round(historical_hit_rate, 6),
        "history_sample_size": len(prior_rows),
        "attention_release": True,
        "capital_share": 0.0,
        "theme_rank": 999,
        "pre_runup": 0.0,
    }
    return {
        "signal_id": signal_id,
        "theme_id": str(row.get("theme_id") or key),
        "theme_name": theme_name,
        "display_name": theme_name,
        "signal_type": "BUY",
        "priority": "WATCH",
        "from_state": "dormant",
        "to_state": "resurrection",
        "triggered_at": f"{sample_day}T09:30:00+08:00",
        "expected_horizon": "T+3_to_T+10",
        "leader_pool": leader_pool,
        "sector_equal_pool": sector_pool,
        "effective_score": round(effective_score, 6),
        "historical_hit_rate": round(historical_hit_rate, 6),
        "feature_quality": "historical_backfill_proxy",
        "feature_context_sources": ["historical_backfill_proxy", "effectiveness_history"],
        "data_quality": "historical_backfill_proxy",
        "pool_method": str(row.get("pool_method") or "current_membership_proxy"),
        "ranking_features": features,
        "evidence_details": [
            {
                "evidence_type": "event_reaction",
                "value": {
                    "event_time": f"{sample_day} 09:30:00",
                    "avg_abnormal_return": 0.0,
                    "breadth": 0.0,
                    "confirmed_count": 0,
                },
            },
            {
                "evidence_type": "effectiveness",
                "value": {
                    "effective_score": round(effective_score, 6),
                    "historical_hit_rate": round(historical_hit_rate, 6),
                    "sample_size": len(prior_rows),
                },
            },
            {
                "evidence_type": "chip_cooling",
                "value": {
                    "chip_cooling_score": round(chip_cooling, 6),
                    "dormancy_days": int(dormancy_days),
                },
            },
        ],
    }


def _history_groups(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        key = _theme_key(row)
        if key:
            groups[key].append(row)
    return groups


def _theme_key(row: dict[str, Any]) -> str:
    concepts = _unique_strings(row.get("concepts") or [])
    if concepts:
        return concepts[0]
    industries = _unique_strings(row.get("industries") or [])
    if industries:
        return industries[0]
    return str(row.get("theme_name") or "").strip()


def _pool_for(concepts: list[str], industries: list[str], theme_name: str, sector_map: SectorMap) -> list[str]:
    values = [*concepts, *industries, theme_name]
    codes: list[str] = []
    for name in values:
        codes.extend(sector_map.codes_for(name))
    return _unique_strings(codes)[:300]


def _cap_by_day(signals: list[dict[str, Any]], max_signals_per_day: int) -> list[dict[str, Any]]:
    cap = max(1, int(max_signals_per_day))
    counts: defaultdict[str, int] = defaultdict(int)
    result: list[dict[str, Any]] = []
    for signal in sorted(signals, key=lambda item: (_number((item.get("ranking_features") or {}).get("second_wave_score")), str(item.get("triggered_at") or "")), reverse=True):
        day = str(signal.get("triggered_at") or "")[:10]
        if counts[day] >= cap:
            continue
        counts[day] += 1
        result.append(signal)
    return sorted(result, key=lambda item: (str(item.get("triggered_at") or ""), str(item.get("signal_id") or "")))


def _hit_rate(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    return sum(1 for row in rows if bool(row.get("hit"))) / len(rows)


def _avg_positive(values: list[float]) -> float:
    positives = [value for value in values if value > 0.0]
    return sum(positives) / len(positives) if positives else 0.0


def _days_between(left: str, right: str) -> int:
    try:
        return (date.fromisoformat(right) - date.fromisoformat(left)).days
    except ValueError:
        return 0


def _date_part(value: str) -> str:
    text = str(value or "").strip()
    if len(text) < 10:
        return ""
    candidate = text[:10]
    try:
        date.fromisoformat(candidate)
    except ValueError:
        return ""
    return candidate


def _unique_strings(values: Any) -> list[str]:
    result: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
