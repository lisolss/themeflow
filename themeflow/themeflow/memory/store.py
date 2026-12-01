from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


class ThemeMemoryStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.root / "theme_memory.jsonl"

    def append_catalyst(self, theme_id: str, theme_name: str, timestamp: str, payload: dict[str, Any]) -> None:
        row = {
            "record_type": "catalyst",
            "theme_id": theme_id,
            "theme_name": theme_name,
            "timestamp": timestamp,
            "payload": dict(payload),
        }
        self._append(row)

    def append_transition(self, theme_id: str, timestamp: str, from_state: str, to_state: str, payload: dict[str, Any] | None = None) -> None:
        row = {
            "record_type": "transition",
            "theme_id": theme_id,
            "timestamp": timestamp,
            "from_state": from_state,
            "to_state": to_state,
            "payload": dict(payload or {}),
        }
        self._append(row)

    def append_outcome(self, theme_id: str, signal_id: str, horizon: str, payload: dict[str, Any]) -> None:
        row = {
            "record_type": "outcome",
            "theme_id": theme_id,
            "timestamp": str(payload.get("timestamp") or ""),
            "signal_id": signal_id,
            "horizon": horizon,
            "payload": dict(payload),
        }
        self._append(row)

    def load_profile(self, theme_id: str) -> dict[str, Any]:
        rows = [row for row in self._read_all() if row.get("theme_id") == theme_id]
        catalysts = [row for row in rows if row.get("record_type") == "catalyst"]
        transitions = [row for row in rows if row.get("record_type") == "transition"]
        outcomes = [row for row in rows if row.get("record_type") == "outcome"]
        theme_name = _first_text([row.get("theme_name") for row in catalysts]) or theme_id
        latest_catalyst_at = max((str(row.get("timestamp") or "") for row in catalysts), default="")
        last_exit_at = _last_exit_at(transitions)
        previous_blocker = _last_blocker(transitions)
        has_prior_effective_wave = any(_is_effective_outcome(row) for row in outcomes)
        latest_state = transitions[-1].get("to_state") if transitions else ""
        dormancy_days = _days_between(last_exit_at, latest_catalyst_at) if last_exit_at and latest_catalyst_at else 0
        return {
            "theme_id": theme_id,
            "theme_name": theme_name,
            "latest_state": latest_state,
            "latest_catalyst_at": latest_catalyst_at,
            "previous_blocker_theme": previous_blocker,
            "has_prior_effective_wave": has_prior_effective_wave,
            "dormancy_days": max(0, dormancy_days),
            "catalysts_count": len(catalysts),
            "transitions_count": len(transitions),
            "outcomes_count": len(outcomes),
        }

    def _append(self, row: dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    def _read_all(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rows.append(json.loads(line))
        rows.sort(key=lambda item: str(item.get("timestamp") or ""))
        return rows


def _last_blocker(transitions: list[dict[str, Any]]) -> str:
    for row in reversed(transitions):
        payload = row.get("payload") or {}
        blocker = str(payload.get("blocker_theme") or payload.get("previous_blocker_theme") or "")
        if blocker:
            return blocker
    return ""


def _last_exit_at(transitions: list[dict[str, Any]]) -> str:
    exit_states = {"fading", "dormant", "invalidated", "archived"}
    for row in reversed(transitions):
        if str(row.get("to_state") or "") in exit_states:
            return str(row.get("timestamp") or "")
    return ""


def _is_effective_outcome(row: dict[str, Any]) -> bool:
    payload = row.get("payload") or {}
    if bool(payload.get("hit")):
        return True
    return float(payload.get("excess_return_leader") or payload.get("excess_return_sector") or 0.0) >= 0.08


def _first_text(values) -> str:
    for value in values:
        text = str(value or "")
        if text:
            return text
    return ""


def _days_between(start: str, end: str) -> int:
    start_date = _parse_date(start)
    end_date = _parse_date(end)
    if not start_date or not end_date:
        return 0
    return (end_date - start_date).days


def _parse_date(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[: len(fmt)], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None
