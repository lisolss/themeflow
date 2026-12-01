from __future__ import annotations

from pathlib import Path
from typing import Any

from themeflow.ingest.cold_start import cold_start_from_events
from themeflow.ingest.messages import load_messages_from_directory, load_messages_from_path, message_to_event
from themeflow.ingest.signals_importer import load_signal_file, signal_to_event
from themeflow.market.sector_map import SectorMap
from themeflow.schemas import Message


def cold_start_all(
    signals_root: Path | str,
    raw_root: Path | str | None,
    telegram_path: Path | str | None,
    rss_root: Path | str | None,
    market_root: Path | str | None,
) -> dict[str, Any]:
    sector_map = SectorMap.from_market_root(market_root) if market_root else SectorMap()
    signal_events = _load_signal_events(Path(signals_root))
    messages = []
    if raw_root:
        messages.extend(load_messages_from_directory(raw_root, "raw"))
    if rss_root:
        messages.extend(load_messages_from_directory(rss_root, "rss"))
    if telegram_path:
        messages.extend(load_messages_from_path(telegram_path, "telegram"))
    raw_messages_count = len(messages)
    messages = _dedupe_messages(messages)
    message_events = [message_to_event(message, sector_map) for message in messages]
    summary = cold_start_from_events(signal_events + message_events, source_label="all")
    summary.update({
        "signals_root": str(signals_root),
        "raw_root": str(raw_root) if raw_root else "",
        "telegram_path": str(telegram_path) if telegram_path else "",
        "rss_root": str(rss_root) if rss_root else "",
        "market_root": str(market_root) if market_root else "",
        "signals_events_count": len(signal_events),
        "raw_messages_count": raw_messages_count,
        "messages_count": len(messages),
        "message_events_count": len(message_events),
        "duplicate_messages_dropped": raw_messages_count - len(messages),
        "message_source_confirmations": sum(int(message.raw_payload.get("source_count") or 1) for message in messages),
        "source_breakdown": _source_breakdown(messages),
    })
    return summary


def _load_signal_events(signals_root: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in sorted(signals_root.glob("*.json")):
        try:
            rows = load_signal_file(path)
        except Exception:
            continue
        events.extend(signal_to_event(row) for row in rows)
    return events


def _source_breakdown(messages) -> dict[str, int]:
    counts: dict[str, int] = {}
    for message in messages:
        counts[message.source] = counts.get(message.source, 0) + 1
    return dict(sorted(counts.items()))


def _dedupe_messages(messages: list[Message]) -> list[Message]:
    by_hash: dict[str, Message] = {}
    order: list[str] = []
    for message in messages:
        key = message.text_hash or message.message_id
        if key not in by_hash:
            message.raw_payload["source_count"] = 1
            message.raw_payload["sources"] = [message.source]
            message.raw_payload["source_msg_ids"] = [message.source_msg_id]
            by_hash[key] = message
            order.append(key)
            continue
        current = by_hash[key]
        current.raw_payload["source_count"] = int(current.raw_payload.get("source_count") or 1) + 1
        sources = list(current.raw_payload.get("sources") or [])
        if message.source not in sources:
            sources.append(message.source)
        current.raw_payload["sources"] = sources
        source_msg_ids = list(current.raw_payload.get("source_msg_ids") or [])
        if message.source_msg_id and message.source_msg_id not in source_msg_ids:
            source_msg_ids.append(message.source_msg_id)
        current.raw_payload["source_msg_ids"] = source_msg_ids
    return [by_hash[key] for key in order]
