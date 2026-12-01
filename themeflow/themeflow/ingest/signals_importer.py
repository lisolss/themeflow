from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_signal_file(path: Path | str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    return []


def signal_to_event(signal: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": str(signal.get("id") or signal.get("event_id") or ""),
        "message_id": str(signal.get("id") or ""),
        "event_time": signal.get("date") or signal.get("event_time"),
        "source": signal.get("source", ""),
        "subject": signal.get("summary_cn", ""),
        "action": signal.get("signal_type", ""),
        "object": signal.get("summary_cn", ""),
        "keywords": list(signal.get("keywords") or []),
        "event_type": signal.get("signal_type", "unknown"),
        "direction_hint": signal.get("signal_direction", "neutral"),
        "affected_industries": list(signal.get("industries") or []),
        "affected_concepts": list(signal.get("concepts") or []),
        "importance": signal.get("importance", 0),
        "relevance": signal.get("relevance", 0),
    }
