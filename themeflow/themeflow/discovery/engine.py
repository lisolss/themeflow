from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import atomic_write_json
from themeflow.schemas import Evidence, Theme, ThemeState


class ThemeDiscoveryEngine:
    def __init__(self, state_root: Path | str, config: dict[str, Any] | None = None) -> None:
        self.state_root = Path(state_root)
        self.config = dict(config or {})
        section = self.config.get("theme_discovery") if isinstance(self.config.get("theme_discovery"), dict) else {}
        self.event_min = float(section.get("event_score_min") or 0.45)
        self.capital_min = float(section.get("capital_score_min") or 0.45)
        self.p2_min = float(section.get("p2_score_min") or 0.75)
        self.p4_min = float(section.get("p4_score_min") or 0.55)
        self.persistence_path = self.state_root / "capital_persistence.json"

    def evaluate(
        self,
        themes: list[Theme],
        evidence_by_theme: dict[str, list[Evidence]],
        market_attention: dict[str, Any],
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        reference = as_of or datetime.now(timezone.utc)
        rank_by_name = {
            str(row.get("name") or ""): row
            for row in market_attention.get("theme_rank") or []
            if isinstance(row, dict) and row.get("name")
        }
        groups: dict[str, list[Theme]] = {}
        for theme in themes:
            groups.setdefault(theme.name, []).append(theme)
        persistence = self._load_persistence()
        candidates: list[dict[str, Any]] = []
        for name, group in groups.items():
            row = rank_by_name.get(name, {})
            metrics = row.get("intraday_metrics") if isinstance(row.get("intraday_metrics"), dict) else {}
            capital_score = _capital_score(metrics, float(row.get("share") or 0.0))
            event_score, events = _event_score(group, evidence_by_theme)
            capital_strong = bool(metrics.get("available")) and capital_score >= self.capital_min
            event_strong = event_score >= self.event_min
            persistence_days = self._update_persistence(persistence, name, reference.date().isoformat(), capital_strong)
            wave_type = _wave_type(group)
            driver_type = _driver_type(event_strong, capital_strong)
            resonance_bonus = min(event_score, capital_score) * 0.15 if event_strong and capital_strong else 0.0
            structure_score = 0.8 if wave_type == "second_wave" else (0.55 if wave_type == "first_wave_continuation" else 0.45)
            impact_score = _impact_score(metrics, float(row.get("share") or 0.0))
            score = min(1.0, capital_score * 0.38 + event_score * 0.27 + structure_score * 0.15 + impact_score * 0.20 + resonance_bonus)
            priority = ""
            if event_strong and capital_strong and score >= self.p4_min:
                priority = "P2" if score >= self.p2_min else "P4"
            elif driver_type == "capital_only" and persistence_days >= 2 and score >= self.p4_min:
                priority = "P2" if score >= self.p2_min else "P4"
            elif driver_type == "event_only" and score >= self.p4_min:
                priority = "P4"
            representative = _representative_theme(group)
            candidate = {
                "theme_id": representative.theme_id,
                "theme_name": name,
                "display_name": name,
                "wave_type": wave_type,
                "driver_type": driver_type,
                "signal_type": "WATCH",
                "priority_hint": priority,
                "score": round(score, 6),
                "event_score": round(event_score, 6),
                "capital_score": round(capital_score, 6),
                "resonance_bonus": round(resonance_bonus, 6),
                "impact_score": round(impact_score, 6),
                "theme_size": _theme_size(metrics),
                "capital_persistence_days": persistence_days,
                "news_coverage_gap": bool(driver_type == "capital_only" and persistence_days >= 2),
                "event_count": len(events),
                "events": events[:8],
                "intraday_metrics": dict(metrics),
                "rank": int(row.get("rank") or 9999),
                "share": float(row.get("share") or 0.0),
                "source_state": representative.state.value,
                "reason": _reason(driver_type, wave_type, persistence_days),
            }
            if event_strong or capital_strong:
                candidates.append(candidate)
        candidates.sort(key=lambda item: (float(item.get("score") or 0.0), -int(item.get("rank") or 9999)), reverse=True)
        self.state_root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.persistence_path, persistence)
        return {
            "generated_at": reference.isoformat(),
            "candidates": candidates,
            "new_theme_candidates": [row for row in candidates if row["wave_type"] == "new_theme"],
            "second_wave_candidates": [row for row in candidates if row["wave_type"] == "second_wave"],
            "first_wave_candidates": [row for row in candidates if row["wave_type"] == "first_wave_continuation"],
            "event_capital_candidates": [row for row in candidates if row["driver_type"] == "event_capital_resonance"],
            "capital_only_candidates": [row for row in candidates if row["driver_type"] == "capital_only"],
            "event_only_candidates": [row for row in candidates if row["driver_type"] == "event_only"],
        }

    def _load_persistence(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.persistence_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return {"themes": {}}
        if not isinstance(payload, dict):
            return {"themes": {}}
        payload.setdefault("themes", {})
        return payload

    @staticmethod
    def _update_persistence(payload: dict[str, Any], name: str, day: str, capital_strong: bool) -> int:
        themes = payload.setdefault("themes", {})
        row = themes.setdefault(name, {"dates": [], "last_seen_date": "", "last_evaluated_date": ""})
        dates = [str(value) for value in row.get("dates") or []]
        last_evaluated = str(row.get("last_evaluated_date") or "")
        if day != last_evaluated and not capital_strong:
            dates = []
        if capital_strong and day not in dates:
            dates.append(day)
            dates = sorted(dates)[-10:]
        row["dates"] = dates
        row["last_seen_date"] = day if capital_strong else str(row.get("last_seen_date") or "")
        row["last_evaluated_date"] = day
        row["persistence_days"] = len(dates)
        return len(dates)


def _event_score(group: list[Theme], evidence_by_theme: dict[str, list[Evidence]]) -> tuple[float, list[dict[str, Any]]]:
    best = 0.0
    events: dict[str, dict[str, Any]] = {}
    for theme in group:
        for item in evidence_by_theme.get(theme.theme_id, []):
            if item.evidence_type != "news" or not isinstance(item.value, dict):
                continue
            best = max(best, _number(item.value.get("event_score")))
            for event in item.value.get("events") or []:
                if not isinstance(event, dict):
                    continue
                event_id = str(event.get("event_id") or event.get("id") or len(events))
                events[event_id] = dict(event)
                best = max(best, _number(event.get("event_score")) * 0.7 + _number(event.get("association_score")) * 0.3)
    return min(1.0, best), list(events.values())


def _capital_score(metrics: dict[str, Any], share: float) -> float:
    if not metrics or not metrics.get("available"):
        return 0.0
    sample_size = max(1, int(_number(metrics.get("sample_size"))))
    confirmed = int(_number(metrics.get("confirmed_count")))
    size = _theme_size(metrics)
    count_target = 3 if size == "small" else (6 if size == "medium" else 10)
    breadth_target = 0.35 if size == "small" else (0.22 if size == "medium" else 0.12)
    breadth = min(1.0, _number(metrics.get("confirmed_breadth")) / breadth_target)
    count_score = min(1.0, confirmed / max(1, count_target))
    capital = min(1.0, _number(metrics.get("capital_intensity")))
    positive = min(1.0, _number(metrics.get("positive_ratio")) / 0.65)
    avg_change = min(1.0, max(0.0, _number(metrics.get("avg_change_pct"))) / 0.05)
    leader = min(1.0, max(0.0, _number(metrics.get("leader_change_pct"))) / 0.10)
    share_score = min(1.0, max(0.0, share) / 0.02)
    return min(1.0, breadth * 0.20 + count_score * 0.20 + capital * 0.18 + positive * 0.12 + avg_change * 0.12 + leader * 0.10 + share_score * 0.08)


def _impact_score(metrics: dict[str, Any], share: float) -> float:
    size = _theme_size(metrics)
    size_score = {"small": 0.35, "medium": 0.65, "large": 0.85}[size]
    confirmed = min(1.0, _number(metrics.get("confirmed_count")) / 12.0)
    share_score = min(1.0, max(0.0, share) / 0.025)
    return min(1.0, size_score * 0.35 + confirmed * 0.35 + share_score * 0.30)


def _theme_size(metrics: dict[str, Any]) -> str:
    sample_size = int(_number(metrics.get("sample_size")))
    if sample_size <= 20:
        return "small"
    if sample_size <= 60:
        return "medium"
    return "large"


def _wave_type(group: list[Theme]) -> str:
    states = {theme.state for theme in group}
    if states & {ThemeState.DORMANT, ThemeState.RESURRECTION, ThemeState.FAKE_REBOUND}:
        return "second_wave"
    if states <= {ThemeState.UNKNOWN, ThemeState.NOISE, ThemeState.SEEDLING, ThemeState.WATCHING}:
        return "new_theme"
    return "first_wave_continuation"


def _driver_type(event_strong: bool, capital_strong: bool) -> str:
    if event_strong and capital_strong:
        return "event_capital_resonance"
    if capital_strong:
        return "capital_only"
    if event_strong:
        return "event_only"
    return "unconfirmed"


def _representative_theme(group: list[Theme]) -> Theme:
    return sorted(group, key=lambda item: (len(item.core_pool), len(item.leader_pool), item.theme_id), reverse=True)[0]


def _reason(driver_type: str, wave_type: str, persistence_days: int) -> str:
    driver = {
        "event_capital_resonance": "新闻事件与资金反馈同时支撑",
        "capital_only": f"纯资金反馈，已持续 {persistence_days} 个交易日",
        "event_only": "存在有效事件但资金尚未形成共鸣",
    }.get(driver_type, "尚未形成有效驱动")
    wave = {"new_theme": "新题材启动", "second_wave": "题材二波", "first_wave_continuation": "第一波延续"}.get(wave_type, "历史类型未知")
    return f"{wave}；{driver}。"


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
