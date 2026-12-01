from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, atomic_write_json
from themeflow.schemas import Signal, StateTransition, Theme, ThemeState


MAX_POOL_CHANGES_BYTES = 20 * 1024 * 1024
MAX_POOL_DIFF_CODES = 20
MAX_STATE_SNAPSHOTS_BYTES = 20 * 1024 * 1024
MAX_SNAPSHOT_THEME_RANK = 30
MAX_SNAPSHOT_CAPITAL_DIST = 30


class ThemeStateStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.current_path = self.root / "themes_current.json"
        self.transitions_path = self.root / "state_transitions.jsonl"
        self.snapshots_path = self.root / "state_snapshots.jsonl"
        self.pool_changes_path = self.root / "pool_changes.jsonl"
        self._rotate_pool_changes_if_needed()
        self._rotate_snapshots_if_needed()

    def _rotate_if_needed(self, path: Path, archive_name: str, max_bytes: int) -> None:
        try:
            if path.exists() and path.stat().st_size > max_bytes:
                archive_path = self.root / archive_name
                path.replace(archive_path)
        except OSError:
            pass

    def _rotate_pool_changes_if_needed(self) -> None:
        self._rotate_if_needed(self.pool_changes_path, "pool_changes.prev.jsonl", MAX_POOL_CHANGES_BYTES)

    def _rotate_snapshots_if_needed(self) -> None:
        self._rotate_if_needed(self.snapshots_path, "state_snapshots.prev.jsonl", MAX_STATE_SNAPSHOTS_BYTES)

    def load_current(self) -> dict[str, dict[str, Any]]:
        if not self.current_path.exists():
            return {}
        import json

        return json.loads(self.current_path.read_text(encoding="utf-8-sig"))

    def apply_to_themes(self, themes: list[Theme]) -> int:
        current = self.load_current()
        applied = 0
        by_name = {str(row.get("name") or ""): row for row in current.values() if row.get("name")}
        for theme in themes:
            row = current.get(theme.theme_id) or by_name.get(theme.name)
            if not row:
                continue
            try:
                theme.state = ThemeState(str(row.get("state") or theme.state.value))
            except ValueError:
                continue
            theme.dormancy_days = int(row.get("dormancy_days") or theme.dormancy_days or 0)
            theme.core_pool = list(row.get("core_pool") or theme.core_pool)
            theme.watch_pool = list(row.get("watch_pool") or theme.watch_pool)
            theme.leader_pool = list(row.get("leader_pool") or theme.leader_pool)
            applied += 1
        return applied

    def record_evaluation(
        self,
        themes: list[Theme],
        transitions: list[StateTransition],
        signals: list[Signal],
        phase: str,
        market_attention: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        current = self.load_current()
        transition_by_theme = {item.theme_id: item for item in transitions}
        signal_by_theme = {item.theme_id: item for item in signals}
        changed = 0
        pool_changes = 0
        now = datetime.now(timezone.utc).isoformat()
        for theme in themes:
            transition = transition_by_theme.get(theme.theme_id)
            previous = current.get(theme.theme_id, {})
            pool_change = _pool_change(previous, theme)
            if pool_change:
                pool_changes += 1
                append_jsonl(self.pool_changes_path, {
                    "timestamp": now,
                    "phase": phase,
                    "theme_id": theme.theme_id,
                    "theme_name": theme.name,
                    "state": theme.state.value,
                    "changes": pool_change,
                })
            new_state = transition.to_state if transition else theme.state
            old_state = transition.from_state if transition else _state_from_text(previous.get("state"), theme.state)
            state_changed = bool(transition and transition.to_state is not transition.from_state)
            if state_changed:
                changed += 1
                append_jsonl(self.transitions_path, {
                    "phase": phase,
                    "theme_id": theme.theme_id,
                    "theme_name": theme.name,
                    "from_state": old_state.value,
                    "to_state": new_state.value,
                    "trigger_type": transition.trigger_type,
                    "confidence": transition.confidence,
                    "triggered_at": transition.triggered_at.isoformat(),
                    "transition": transition.to_dict(),
                    "signal_id": signal_by_theme.get(theme.theme_id).signal_id if signal_by_theme.get(theme.theme_id) else "",
                })
            state_since = str(previous.get("state_since") or "")
            if state_changed or not state_since or str(previous.get("state") or "") != new_state.value:
                state_since = transition.triggered_at.isoformat() if transition else now
            current[theme.theme_id] = {
                "theme_id": theme.theme_id,
                "name": theme.name,
                "state": new_state.value,
                "state_since": state_since,
                "last_seen_at": now,
                "dormancy_days": theme.dormancy_days,
                "core_pool": list(theme.core_pool),
                "watch_pool": list(theme.watch_pool),
                "leader_pool": list(theme.leader_pool),
                "last_trigger_type": transition.trigger_type if transition else str(previous.get("last_trigger_type") or ""),
                "last_signal_id": signal_by_theme.get(theme.theme_id).signal_id if signal_by_theme.get(theme.theme_id) else str(previous.get("last_signal_id") or ""),
            }
        atomic_write_json(self.current_path, current)
        append_jsonl(self.snapshots_path, {
            "timestamp": now,
            "phase": phase,
            "themes_count": len(themes),
            "transitions_count": changed,
            "signals_count": len(signals),
            "market_attention": _compact_market_attention(market_attention),
        })
        return {
            "state_root": str(self.root),
            "current_path": str(self.current_path),
            "transitions_path": str(self.transitions_path),
            "snapshots_path": str(self.snapshots_path),
            "pool_changes_path": str(self.pool_changes_path),
            "themes_count": len(themes),
            "loaded_themes_count": len(current),
            "changed_transitions_count": changed,
            "pool_changes_count": pool_changes,
        }


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _compact_market_attention(market_attention: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(market_attention, dict) or not market_attention:
        return {}
    payload = dict(market_attention)
    theme_rank = payload.get("theme_rank")
    if isinstance(theme_rank, list) and len(theme_rank) > MAX_SNAPSHOT_THEME_RANK:
        payload["theme_rank_total"] = len(theme_rank)
        payload["theme_rank"] = list(theme_rank[:MAX_SNAPSHOT_THEME_RANK])
    dist = payload.get("theme_capital_distribution")
    if isinstance(dist, dict) and len(dist) > MAX_SNAPSHOT_CAPITAL_DIST:
        payload["theme_capital_distribution_total"] = len(dist)
        ordered = sorted(dist.items(), key=lambda item: (-_safe_float(item[1]), str(item[0])))
        payload["theme_capital_distribution"] = dict(ordered[:MAX_SNAPSHOT_CAPITAL_DIST])
    return payload


def _state_from_text(value: object, fallback: ThemeState) -> ThemeState:
    try:
        return ThemeState(str(value or fallback.value))
    except ValueError:
        return fallback


def _pool_change(previous: dict[str, Any], theme: Theme) -> dict[str, dict[str, list[str]]]:
    changes: dict[str, dict[str, list[str]]] = {}
    for field in ("leader_pool", "core_pool", "watch_pool"):
        before = _ordered_unique(previous.get(field) or [])
        after = _ordered_unique(getattr(theme, field))
        before_set = set(before)
        after_set = set(after)
        added = [code for code in after if code not in before_set][:MAX_POOL_DIFF_CODES]
        removed = [code for code in before if code not in after_set][:MAX_POOL_DIFF_CODES]
        if added or removed:
            changes[field] = {"added": added, "removed": removed}
    return changes


def _ordered_unique(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result
