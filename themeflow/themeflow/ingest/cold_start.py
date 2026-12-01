from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from themeflow.ingest.signals_importer import load_signal_file, signal_to_event
from themeflow.theme.repository import ThemeRepository
from themeflow.theme.resurrection import build_resurrection_profile
from themeflow.theme.storyline import StorylineClusterer
from themeflow.theme.thesis import build_thesis


def cold_start_from_signals(signals_root: Path | str) -> dict[str, Any]:
    root = Path(signals_root)
    repo = ThemeRepository()
    catalyst_counts: dict[str, int] = defaultdict(int)
    events_by_theme: dict[str, list[dict[str, Any]]] = defaultdict(list)
    event_theme_ids: dict[str, str] = {}
    events: list[dict[str, Any]] = []
    source_files: list[str] = []
    events_count = 0
    for path in sorted(root.glob("*.json")):
        try:
            rows = load_signal_file(path)
        except Exception:
            continue
        source_files.append(path.name)
        for row in rows:
            event = signal_to_event(row)
            theme = repo.upsert_from_event(event)
            catalyst_counts[theme.theme_id] += 1
            event_id = str(event.get("event_id") or "")
            event_theme_ids[event_id] = theme.theme_id
            events_by_theme[theme.theme_id].append(event)
            events.append(event)
            events_count += 1
    storylines = _storyline_summaries(events, event_theme_ids)
    actionable_storylines = [item for item in storylines if item.get("is_actionable")]
    storyline_by_theme = {
        theme_id: storyline["storyline_id"]
        for storyline in storylines
        for theme_id in storyline["theme_ids"]
    }
    themes = []
    for theme in sorted(repo.list_themes(), key=lambda item: item.name):
        item = theme.to_dict()
        item["catalyst_count"] = catalyst_counts.get(theme.theme_id, 0)
        item["storyline_id"] = storyline_by_theme.get(theme.theme_id, "")
        theme_events = events_by_theme.get(theme.theme_id, [])
        item["event_ids"] = [str(event.get("event_id") or "") for event in theme_events if event.get("event_id")]
        item["concepts"] = _unique_values(theme_events, "affected_concepts")
        item["industries"] = _unique_values(theme_events, "affected_industries")
        item["keywords"] = _unique_values(theme_events, "keywords")
        themes.append(item)
    return {
        "signals_root": str(root),
        "source_files_count": len(source_files),
        "events_count": events_count,
        "themes_count": len(themes),
        "storylines_count": len(storylines),
        "actionable_storylines_count": len(actionable_storylines),
        "actionable_storylines": actionable_storylines,
        "storylines": storylines,
        "themes": themes,
    }


def cold_start_from_events(events: list[dict[str, Any]], source_label: str = "") -> dict[str, Any]:
    repo = ThemeRepository()
    catalyst_counts: dict[str, int] = defaultdict(int)
    events_by_theme: dict[str, list[dict[str, Any]]] = defaultdict(list)
    event_theme_ids: dict[str, str] = {}
    for event in events:
        theme = repo.upsert_from_event(event)
        catalyst_counts[theme.theme_id] += 1
        event_id = str(event.get("event_id") or "")
        event_theme_ids[event_id] = theme.theme_id
        events_by_theme[theme.theme_id].append(event)
    storylines = _storyline_summaries(events, event_theme_ids)
    actionable_storylines = [item for item in storylines if item.get("is_actionable")]
    storyline_by_theme = {
        theme_id: storyline["storyline_id"]
        for storyline in storylines
        for theme_id in storyline["theme_ids"]
    }
    themes = []
    for theme in sorted(repo.list_themes(), key=lambda item: item.name):
        item = theme.to_dict()
        item["catalyst_count"] = catalyst_counts.get(theme.theme_id, 0)
        item["storyline_id"] = storyline_by_theme.get(theme.theme_id, "")
        theme_events = events_by_theme.get(theme.theme_id, [])
        item["event_ids"] = [str(event.get("event_id") or "") for event in theme_events if event.get("event_id")]
        item["concepts"] = _unique_values(theme_events, "affected_concepts")
        item["industries"] = _unique_values(theme_events, "affected_industries")
        item["keywords"] = _unique_values(theme_events, "keywords")
        themes.append(item)
    return {
        "source_label": source_label,
        "events_count": len(events),
        "themes_count": len(themes),
        "storylines_count": len(storylines),
        "actionable_storylines_count": len(actionable_storylines),
        "actionable_storylines": actionable_storylines,
        "storylines": storylines,
        "themes": themes,
    }


def _storyline_summaries(events: list[dict[str, Any]], event_theme_ids: dict[str, str]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for storyline in StorylineClusterer().cluster(events):
        theme_ids = _unique_list(
            event_theme_ids.get(str(event.get("event_id") or ""), "")
            for event in storyline.events
        )
        event_times = sorted(str(event.get("event_time") or "") for event in storyline.events if event.get("event_time"))
        concepts = _unique_values(storyline.events, "affected_concepts")
        industries = _unique_values(storyline.events, "affected_industries")
        keywords = _unique_values(storyline.events, "keywords")
        score = _actionability_score(len(storyline.events), concepts, industries, keywords, storyline.storyline_key)
        item = {
            "storyline_id": storyline.storyline_id,
            "storyline_key": storyline.storyline_key,
            "name": _storyline_name(storyline.events),
            "events_count": len(storyline.events),
            "themes_count": len(theme_ids),
            "theme_ids": theme_ids,
            "event_ids": [event_id for event_id in storyline.event_ids if event_id],
            "concepts": concepts,
            "industries": industries,
            "keywords": keywords,
            "actionability_score": score,
            "is_actionable": bool((concepts or industries) and len(storyline.events) >= 2 and score >= 4.0),
            "event_times": event_times,
            "first_event_time": event_times[0] if event_times else "",
            "last_event_time": event_times[-1] if event_times else "",
        }
        item["thesis"] = build_thesis(item).to_dict()
        item["resurrection_profile"] = build_resurrection_profile(item).to_dict()
        summaries.append(item)
    return sorted(summaries, key=lambda item: (-int(item["events_count"]), str(item["name"])))


def _storyline_name(events: list[dict[str, Any]]) -> str:
    concepts = _unique_values(events, "affected_concepts")
    keywords = _unique_values(events, "keywords")
    if concepts and any(word in keywords for word in ("涨价", "提价", "调价", "涨价潮")):
        return f"{concepts[0]}涨价"
    if concepts:
        return concepts[0]
    industries = _unique_values(events, "affected_industries")
    if industries:
        return industries[0]
    for event in events:
        subject = str(event.get("subject") or "").strip()
        if subject:
            return subject[:30]
    return "未命名题材"


def _unique_values(events: list[dict[str, Any]], key: str) -> list[str]:
    return _unique_list(
        str(value).strip()
        for event in events
        for value in event.get(key) or []
    )


def _unique_list(values) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _actionability_score(events_count: int, concepts: list[str], industries: list[str], keywords: list[str], storyline_key: str) -> float:
    score = 0.0
    if concepts:
        score += 2.0
    if industries:
        score += 1.5
    if events_count >= 2:
        score += min(3.0, 1.0 + events_count / 10.0)
    if "bullish" in storyline_key:
        score += 1.0
    catalyst_terms = {"涨价", "提价", "订单", "供给", "需求", "突破", "robot", "order", "price_up", "ai", "robotics"}
    if set(keywords) & catalyst_terms or any(term in storyline_key for term in ("price_up", "ai", "robotics")):
        score += 1.0
    return round(score, 3)
