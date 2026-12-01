from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.effectiveness.as_of import filter_effectiveness_history_before_as_of, iso_now
from themeflow.effectiveness.engine import DriverEffectivenessEngine
from themeflow.evaluator.event_resolver import EventEvidenceResolver
from themeflow.evaluator.market_evidence import MarketEvidenceBuilder
from themeflow.schemas import Evidence, Theme, ThemeState
from themeflow.second_wave.decision import LEGACY_LIFECYCLE_PARAMS


class EffectivenessHistoryIndex:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.by_theme_name: dict[str, list[int]] = defaultdict(list)
        self.by_event_type: dict[str, list[int]] = defaultdict(list)
        self.by_concept: dict[str, list[int]] = defaultdict(list)
        for index, row in enumerate(rows):
            theme_name = _index_key(row.get("theme_name"))
            if theme_name:
                self.by_theme_name[theme_name].append(index)
            event_type = _index_key(row.get("event_type"))
            if event_type:
                self.by_event_type[event_type].append(index)
            for concept in row.get("concepts") or []:
                concept_key = _index_key(concept)
                if concept_key:
                    self.by_concept[concept_key].append(index)

    def __bool__(self) -> bool:
        return bool(self.rows)

    def candidates_for(self, current: dict[str, Any], as_of: str | None = None) -> list[dict[str, Any]]:
        candidate_indexes: set[int] = set()
        theme_name = _index_key(current.get("theme_name"))
        if theme_name:
            candidate_indexes.update(self.by_theme_name.get(theme_name, []))
        event_type = _index_key(current.get("event_type"))
        if event_type:
            candidate_indexes.update(self.by_event_type.get(event_type, []))
        for concept in current.get("concepts") or []:
            concept_key = _index_key(concept)
            if concept_key:
                candidate_indexes.update(self.by_concept.get(concept_key, []))
        candidates = [self.rows[index] for index in sorted(candidate_indexes)]
        filtered, _ = filter_effectiveness_history_before_as_of(candidates, as_of)
        return filtered


def themes_and_evidence_from_summary(
    summary: dict,
    market_root: Path | str | None = None,
    benchmark_code: str = "000001",
    benchmark_candidates: list[str] | None = None,
    benchmark_min_rows: int = 2,
    intraday_quotes: list[dict] | None = None,
    info_root: Path | str | None = None,
    effectiveness_history_path: Path | str | None = None,
    second_wave_params: dict[str, Any] | None = None,
    persisted_state: dict[str, dict[str, Any]] | None = None,
    event_memory_store: Any | None = None,
    evaluation_as_of: datetime | str | None = None,
) -> tuple[list[Theme], dict[str, list[Evidence]]]:
    themes: list[Theme] = []
    evidence_by_theme: dict[str, list[Evidence]] = {}
    second_wave_params = {**LEGACY_LIFECYCLE_PARAMS, **(second_wave_params or {})}
    market_builder = MarketEvidenceBuilder(
        market_root,
        benchmark_code=benchmark_code,
        benchmark_candidates=benchmark_candidates,
        benchmark_min_rows=benchmark_min_rows,
        intraday_quotes=intraday_quotes,
        event_reaction_window=int(float(second_wave_params.get("event_reaction_window", 3) or 3)),
        pre_runup_window=int(float(second_wave_params.get("pre_runup_window", 3) or 3)),
        min_event_reaction_rs=float(second_wave_params.get("min_event_reaction_rs", 0.03) or 0.03),
        min_event_breadth=float(second_wave_params.get("min_event_breadth", 0.5) or 0.5),
        dormancy_days_min=int(float(second_wave_params.get("dormancy_days_min", 30) or 30)),
        chip_cooling_min=float(second_wave_params.get("chip_cooling_min", 0.5) or 0.5),
    ) if market_root else None
    event_resolver = EventEvidenceResolver(info_root) if info_root else None
    effectiveness_history = EffectivenessHistoryIndex(_read_effectiveness_history(effectiveness_history_path))
    evaluation_as_of_value = str(evaluation_as_of or _summary_as_of(summary))
    source_items = _items_for_evaluation(summary)
    if event_memory_store is not None and hasattr(event_memory_store, "seed_theme_items"):
        existing_names = {str(item.get("name") or "").strip().casefold() for item in source_items}
        valid_names = set(market_builder.sector_map.names()) if market_builder else None
        seeded = event_memory_store.seed_theme_items(
            evaluation_as_of_value,
            valid_names=valid_names,
        )
        source_items.extend(
            item for item in seeded
            if str(item.get("name") or "").strip().casefold() not in existing_names
        )
    for item in _merged_theme_items(source_items):
        state = ThemeState(item.get("state", "seedling"))
        theme = Theme(
            theme_id=str(item.get("theme_id")),
            name=str(item.get("name")),
            state=state,
            dormancy_days=int(item.get("dormancy_days") or 0),
            leader_pool=list(item.get("leader_pool") or []),
            concepts=list(item.get("concepts") or []),
            industries=list(item.get("industries") or []),
            keywords=list(item.get("keywords") or []),
            event_ids=list(item.get("event_ids") or []),
        )
        persisted = persisted_state or {}
        by_name = next((row for row in persisted.values() if isinstance(row, dict) and str(row.get("name") or "") == theme.name), None)
        _apply_persisted_state(theme, persisted.get(theme.theme_id) or by_name)
        themes.append(theme)
        catalyst_count = int(item.get("catalyst_count") or 0)
        if market_builder:
            effective_item = item
            if event_memory_store is not None:
                live_events = event_memory_store.events_for_theme(theme, as_of=evaluation_as_of_value, limit=8)
                if live_events:
                    live_times = [
                        str(ev.get("published_at") or ev.get("first_seen_at") or "")
                        for ev in live_events
                        if str(ev.get("published_at") or ev.get("first_seen_at") or "").strip()
                    ]
                    effective_item = {
                        **item,
                        "event_times": list(item.get("event_times") or []) + live_times,
                    }
                    catalyst_count = max(catalyst_count, len(live_events))
            evidence_by_theme[theme.theme_id] = market_builder.build_for_summary_item(theme, effective_item, catalyst_count)
            _attach_event_samples(evidence_by_theme[theme.theme_id], event_resolver, effective_item)
            _attach_event_memory(evidence_by_theme[theme.theme_id], theme, event_memory_store, evaluation_as_of_value)
            _attach_effectiveness_evidence(evidence_by_theme[theme.theme_id], theme, effective_item, effectiveness_history, evaluation_as_of_value)
            continue
        now = datetime.now(timezone.utc)
        evidence: list[Evidence] = []
        if state in {ThemeState.SEEDLING, ThemeState.WATCHING} and catalyst_count >= 2:
            evidence.extend([
                Evidence(f"ev_{theme.theme_id}_news", theme.theme_id, now, "news", "multiple catalysts", {"count": catalyst_count}, supports_state=ThemeState.IGNITION),
                Evidence(f"ev_{theme.theme_id}_leader", theme.theme_id, now, "leader", "leader available", {"leaders": theme.leader_pool or ["unknown"]}, supports_state=ThemeState.IGNITION),
                Evidence(f"ev_{theme.theme_id}_rs", theme.theme_id, now, "relative_strength", "summary-level rs placeholder", {"rs": 0.1}, supports_state=ThemeState.IGNITION),
                Evidence(f"ev_{theme.theme_id}_breadth", theme.theme_id, now, "breadth", "summary-level breadth placeholder", {"breadth": 0.5}, supports_state=ThemeState.IGNITION),
            ])
        if state is ThemeState.DORMANT and catalyst_count >= 1 and theme.dormancy_days >= int(float(second_wave_params.get("dormancy_days_min", 30) or 30)):
            evidence.extend([
                Evidence(f"ev_{theme.theme_id}_history", theme.theme_id, now, "history", "history worked", {}, supports_state=ThemeState.RESURRECTION),
                Evidence(f"ev_{theme.theme_id}_news", theme.theme_id, now, "news", "new catalyst", {"count": catalyst_count}, supports_state=ThemeState.RESURRECTION),
                Evidence(f"ev_{theme.theme_id}_leader", theme.theme_id, now, "leader", "leader returned", {"leaders": theme.leader_pool or ["unknown"]}, supports_state=ThemeState.RESURRECTION),
                Evidence(f"ev_{theme.theme_id}_competition", theme.theme_id, now, "competition", "attention released", {}, supports_state=ThemeState.RESURRECTION),
            ])
        _attach_event_samples(evidence, event_resolver, item)
        _attach_event_memory(evidence, theme, event_memory_store, evaluation_as_of_value)
        _attach_effectiveness_evidence(evidence, theme, item, effectiveness_history, evaluation_as_of_value)
        evidence_by_theme[theme.theme_id] = evidence
    return themes, evidence_by_theme



def _apply_persisted_state(theme: Theme, row: dict[str, Any] | None) -> None:
    if not isinstance(row, dict):
        return
    try:
        theme.state = ThemeState(str(row.get("state") or theme.state.value))
    except ValueError:
        pass
    theme.dormancy_days = int(row.get("dormancy_days") or theme.dormancy_days or 0)
    theme.core_pool = list(row.get("core_pool") or theme.core_pool)
    theme.watch_pool = list(row.get("watch_pool") or theme.watch_pool)
    theme.leader_pool = list(row.get("leader_pool") or theme.leader_pool)


def _attach_event_memory(evidence: list[Evidence], theme: Theme, store: Any | None, as_of: str) -> None:
    if store is None:
        return
    events = store.events_for_theme(theme, as_of=as_of, limit=8)
    if not events:
        return
    event_score = max(float(item.get("event_score") or 0.0) * 0.7 + float(item.get("association_score") or 0.0) * 0.3 for item in events)
    target = ThemeState.RESURRECTION if theme.state is ThemeState.DORMANT else ThemeState.IGNITION
    for row in evidence:
        if row.evidence_type != "news" or row.supports_state is not target:
            continue
        value = dict(row.value) if isinstance(row.value, dict) else {}
        existing = [item for item in value.get("events") or [] if isinstance(item, dict)]
        by_id = {str(item.get("event_id") or item.get("id") or index): item for index, item in enumerate(existing)}
        for item in events:
            by_id[str(item.get("event_id") or item.get("id") or len(by_id))] = item
        value["events"] = list(by_id.values())
        value["event_score"] = max(float(value.get("event_score") or 0.0), event_score)
        value["count"] = max(int(value.get("count") or 0), len(value["events"]))
        row.value = value
        return
    evidence.append(Evidence(
        f"ev_{theme.theme_id}_event_memory",
        theme.theme_id,
        datetime.now(timezone.utc),
        "news",
        "recent event memory is associated with current theme activity",
        {"count": len(events), "events": events, "event_score": event_score, "as_of": as_of},
        supports_state=target,
        confidence=max(float(item.get("association_score") or 0.0) for item in events),
        source_ref="event_memory",
    ))
def _attach_event_samples(evidence: list[Evidence], resolver: EventEvidenceResolver | None, item: dict) -> None:
    if not resolver:
        return
    events = resolver.resolve(list(item.get("event_ids") or []), list(item.get("event_times") or []))
    if not events:
        return
    for row in evidence:
        if row.evidence_type != "news":
            continue
        value = dict(row.value) if isinstance(row.value, dict) else {}
        value["events"] = events
        row.value = value


def _attach_effectiveness_evidence(
    evidence: list[Evidence],
    theme: Theme,
    item: dict,
    history: EffectivenessHistoryIndex,
    evaluation_as_of: str,
) -> None:
    if theme.state is not ThemeState.DORMANT or not history:
        return
    as_of = _item_as_of(item, evaluation_as_of)
    current = {
        "theme_name": theme.name,
        "event_type": _event_type(item),
        "concepts": list(theme.concepts),
        "attention_state": item.get("attention_state") or "",
    }
    result = DriverEffectivenessEngine().score_driver(current, history.candidates_for(current, as_of=as_of))
    result = {**result, "as_of": as_of}
    evidence.append(Evidence(
        f"ev_{theme.theme_id}_effectiveness",
        theme.theme_id,
        datetime.now(timezone.utc),
        "effectiveness",
        "similar historical drivers had positive forward excess return",
        result,
        supports_state=ThemeState.RESURRECTION,
    ))


def _read_effectiveness_history(path: Path | str | None) -> list[dict]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        return []
    rows: list[dict] = []
    with source.open("r", encoding="utf-8-sig") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def _summary_as_of(summary: dict) -> str:
    for key in ("as_of", "timestamp", "generated_at", "evaluated_at"):
        text = str(summary.get(key) or "").strip()
        if text:
            return text
    return iso_now()


def _item_as_of(item: dict, evaluation_as_of: str) -> str:
    for key in ("as_of", "triggered_at", "timestamp", "event_time"):
        text = str(item.get(key) or "").strip()
        if text:
            return text
    for value in item.get("event_times") or []:
        text = str(value or "").strip()
        if text:
            return text
    return evaluation_as_of


def _index_key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _event_type(item: dict) -> str:
    explicit = str(item.get("event_type") or "").strip()
    if explicit:
        return explicit
    text = " ".join(str(value) for value in [item.get("name", "")] + list(item.get("keywords") or []))
    if any(token in text for token in ("涨价", "提价", "price_up", "price")):
        return "price_up"
    if any(token in text for token in ("订单", "demand", "订单增长")):
        return "demand_expansion"
    if any(token in text for token in ("政策", "policy")):
        return "policy"
    return ""


def _items_for_evaluation(summary: dict) -> list[dict]:
    actionable = summary.get("actionable_storylines") or []
    if actionable:
        return [_storyline_to_theme_item(item) for item in actionable]
    return list(summary.get("themes") or [])


def _storyline_to_theme_item(item: dict) -> dict:
    profile = item.get("resurrection_profile") or {}
    dormancy_days = int(profile.get("dormancy_days") or 0)
    state = "dormant" if dormancy_days >= 30 and int(item.get("events_count") or 0) >= 2 else "seedling"
    return {
        "theme_id": item.get("storyline_id"),
        "storyline_id": item.get("storyline_id"),
        "name": item.get("name"),
        "state": state,
        "dormancy_days": dormancy_days,
        "catalyst_count": item.get("events_count") or 0,
        "concepts": list(item.get("concepts") or []),
        "industries": list(item.get("industries") or []),
        "keywords": list(item.get("keywords") or []),
        "event_ids": list(item.get("event_ids") or []),
        "event_times": list(item.get("event_times") or []),
        "resurrection_profile": dict(profile),
    }


def _merged_theme_items(items: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    order: list[str] = []
    for item in items:
        key = str(item.get("storyline_id") or item.get("theme_id") or "")
        if not key:
            key = str(len(order))
        if key not in merged:
            merged[key] = dict(item)
            if item.get("storyline_id"):
                merged[key]["theme_id"] = key
            order.append(key)
            continue
        target = merged[key]
        target["catalyst_count"] = int(target.get("catalyst_count") or 0) + int(item.get("catalyst_count") or 0)
        target["dormancy_days"] = max(int(target.get("dormancy_days") or 0), int(item.get("dormancy_days") or 0))
        for field in ("leader_pool", "concepts", "industries", "keywords", "event_ids", "event_times"):
            target[field] = _unique_list(list(target.get(field) or []) + list(item.get(field) or []))
    return [merged[key] for key in order]


def _unique_list(values: list) -> list:
    result: list = []
    seen: set[str] = set()
    for value in values:
        text = str(value)
        if text in seen:
            continue
        seen.add(text)
        result.append(value)
    return result
