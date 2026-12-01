from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from themeflow.ingest.cold_start import cold_start_from_events
from themeflow.ingest.signals_importer import load_signal_file, signal_to_event
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.market.sector_map import SectorMap
from themeflow.memory.store import ThemeMemoryStore


def backfill_local_signals(
    signals_root: Path | str,
    market_root: Path | str,
    memory_root: Path | str,
    start: str,
    end: str,
    benchmark_code: str = "000905",
    horizons: list[int] | None = None,
    reset: bool = True,
) -> dict[str, Any]:
    events = _load_events(Path(signals_root), start, end)
    return backfill_events_to_memory(
        events=events,
        market_root=market_root,
        memory_root=memory_root,
        benchmark_code=benchmark_code,
        horizons=horizons or [1, 3, 5, 10],
        source_label="local_signals",
        reset=reset,
    )


def backfill_events_to_memory(
    events: list[dict[str, Any]],
    market_root: Path | str,
    memory_root: Path | str,
    benchmark_code: str = "000905",
    horizons: list[int] | None = None,
    source_label: str = "events",
    reset: bool = True,
) -> dict[str, Any]:
    horizons = horizons or [1, 3, 5, 10]
    memory = ThemeMemoryStore(memory_root)
    memory_path = Path(memory_root)
    memory_path.mkdir(parents=True, exist_ok=True)
    effectiveness_path = memory_path / "effectiveness_history.jsonl"
    if reset:
        for path in (memory.ledger_path, effectiveness_path, memory_path / "backfill_report.json"):
            if path.exists():
                path.unlink()
    summary = cold_start_from_events(events, source_label=source_label)
    reader = QeyesReader(market_root)
    sector_map = SectorMap.from_market_root(market_root)
    bars_cache: dict[str, list[dict[str, Any]]] = {}
    index_cache: dict[str, dict[str, int]] = {}
    return_cache: dict[tuple[str, str, int], float | None] = {}
    outcomes_count = 0
    catalysts_count = 0
    for storyline in summary.get("storylines") or []:
        theme_id = str(storyline.get("storyline_id") or "")
        theme_name = str(storyline.get("name") or theme_id)
        storyline_events = [event for event in events if str(event.get("event_id") or "") in set(storyline.get("event_ids") or [])]
        for event in storyline_events:
            event_time = str(event.get("event_time") or "")[:10]
            memory.append_catalyst(
                theme_id,
                theme_name,
                event_time,
                {
                    "event_id": event.get("event_id"),
                    "event_type": event.get("event_type"),
                    "summary": event.get("subject") or event.get("object") or "",
                    "concepts": list(event.get("affected_concepts") or []),
                    "industries": list(event.get("affected_industries") or []),
                    "keywords": list(event.get("keywords") or []),
                    "source": event.get("source", ""),
                },
            )
            catalysts_count += 1
        first_date = str(storyline.get("first_event_time") or "")[:10]
        if not first_date:
            continue
        pool = _pool_for_storyline(storyline, sector_map)
        if not pool:
            continue
        event_type = _first_event_type(storyline_events)
        for horizon in horizons:
            outcome = _outcome_for_pool(reader, bars_cache, index_cache, return_cache, pool, benchmark_code, first_date, horizon)
            payload = {
                "timestamp": first_date,
                "event_type": event_type,
                "concepts": list(storyline.get("concepts") or []),
                "industries": list(storyline.get("industries") or []),
                **outcome,
            }
            signal_id = f"hist_{theme_id}_{first_date}_T{horizon}"
            memory.append_outcome(theme_id, signal_id, f"T+{horizon}", payload)
            _append_jsonl(effectiveness_path, {
                "theme_id": theme_id,
                "theme_name": theme_name,
                "event_type": event_type,
                "concepts": list(storyline.get("concepts") or []),
                "industries": list(storyline.get("industries") or []),
                "attention_state": "historical_backfill",
                "horizon": f"T+{horizon}",
                "sector_equal_return": outcome["sector_equal_return"],
                "leader_equal_return": outcome["leader_equal_return"],
                "benchmark_return": outcome["benchmark_return"],
                "excess_return_sector": outcome["excess_return_sector"],
                "excess_return_leader": outcome["excess_return_leader"],
                "hit": outcome["hit"],
                "sample_date": first_date,
                "pool_method": "current_membership_proxy",
                "pool_size": len(pool),
            })
            outcomes_count += 1
    report = {
        "source_label": source_label,
        "events_count": len(events),
        "catalysts_count": catalysts_count,
        "themes_count": int(summary.get("themes_count") or 0),
        "storylines_count": int(summary.get("storylines_count") or 0),
        "outcomes_count": outcomes_count,
        "memory_root": str(memory_path),
        "effectiveness_history": str(effectiveness_path),
        "benchmark_code": benchmark_code,
        "horizons": [f"T+{item}" for item in horizons],
    }
    (memory_path / "backfill_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _load_events(signals_root: Path, start: str, end: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in sorted(signals_root.glob("*.json")):
        date = path.stem
        if date < start or date > end:
            continue
        try:
            rows = load_signal_file(path)
        except Exception:
            continue
        for row in rows:
            event = signal_to_event(row)
            if not str(event.get("event_id") or ""):
                event["event_id"] = f"{date}_{len(events)}"
            events.append(event)
    return events


def _pool_for_storyline(storyline: dict[str, Any], sector_map: SectorMap) -> list[str]:
    codes: list[str] = []
    for name in list(storyline.get("concepts") or []) + list(storyline.get("industries") or []):
        codes.extend(sector_map.codes_for(str(name)))
    result: list[str] = []
    seen: set[str] = set()
    for code in codes:
        text = str(code)
        if text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result[:300]


def _outcome_for_pool(
    reader: QeyesReader,
    bars_cache: dict[str, list[dict[str, Any]]],
    index_cache: dict[str, dict[str, int]],
    return_cache: dict[tuple[str, str, int], float | None],
    pool: list[str],
    benchmark_code: str,
    start_date: str,
    horizon: int,
) -> dict[str, Any]:
    benchmark_return = _forward_return_cached(reader, bars_cache, index_cache, return_cache, benchmark_code, start_date, horizon)
    returns = [_forward_return_cached(reader, bars_cache, index_cache, return_cache, code, start_date, horizon) for code in pool]
    valid = [value for value in returns if value is not None]
    benchmark = benchmark_return if benchmark_return is not None else 0.0
    sector = sum(valid) / len(valid) if valid else 0.0
    leader_sample = valid[:5]
    leader = sum(leader_sample) / len(leader_sample) if leader_sample else sector
    data_status = "complete" if valid and benchmark_return is not None else "insufficient_future_data"
    return {
        "sector_equal_return": sector,
        "leader_equal_return": leader,
        "benchmark_return": benchmark,
        "excess_return_sector": sector - benchmark,
        "excess_return_leader": leader - benchmark,
        "hit": bool(data_status == "complete" and (sector > benchmark or leader > benchmark)),
        "data_status": data_status,
    }


def _daily_bars(reader: QeyesReader, bars_cache: dict[str, list[dict[str, Any]]], code: str) -> list[dict[str, Any]]:
    if code not in bars_cache:
        bars_cache[code] = reader.daily_bars(code)
    return bars_cache[code]


def _forward_return_cached(
    reader: QeyesReader,
    bars_cache: dict[str, list[dict[str, Any]]],
    index_cache: dict[str, dict[str, int]],
    return_cache: dict[tuple[str, str, int], float | None],
    code: str,
    start_date: str,
    horizon: int,
) -> float | None:
    key = (code, start_date, horizon)
    if key not in return_cache:
        rows = _daily_bars(reader, bars_cache, code)
        index = _first_index_on_or_after(rows, index_cache, code, start_date)
        return_cache[key] = _forward_return_from_index(rows, index, horizon)
    return return_cache[key]


def _forward_return(rows: list[dict[str, Any]], start_date: str, horizon: int) -> float | None:
    start_index = None
    for index, row in enumerate(rows):
        if str(row.get("date") or "") >= start_date:
            start_index = index
            break
    if start_index is None:
        return None
    end_index = start_index + max(0, horizon)
    if end_index >= len(rows):
        return None
    start_close = float(rows[start_index].get("close") or 0.0)
    end_close = float(rows[end_index].get("close") or 0.0)
    if start_close == 0:
        return None
    return end_close / start_close - 1.0


def _first_index_on_or_after(rows: list[dict[str, Any]], index_cache: dict[str, dict[str, int]], code: str, start_date: str) -> int | None:
    if code not in index_cache:
        index_cache[code] = {str(row.get("date") or ""): index for index, row in enumerate(rows)}
    exact = index_cache[code].get(start_date)
    if exact is not None:
        return exact
    # There are only about 300 bars per code; this fallback runs once per new date/code pair.
    for index, row in enumerate(rows):
        if str(row.get("date") or "") >= start_date:
            index_cache[code][start_date] = index
            return index
    index_cache[code][start_date] = -1
    return None


def _forward_return_from_index(rows: list[dict[str, Any]], start_index: int | None, horizon: int) -> float | None:
    if start_index is None or start_index < 0:
        return None
    end_index = start_index + max(0, horizon)
    if end_index >= len(rows):
        return None
    start_close = float(rows[start_index].get("close") or 0.0)
    end_close = float(rows[end_index].get("close") or 0.0)
    if start_close == 0:
        return None
    return end_close / start_close - 1.0


def _first_event_type(events: list[dict[str, Any]]) -> str:
    for event in events:
        event_type = str(event.get("event_type") or "")
        if event_type:
            return event_type
    return "unknown"


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
