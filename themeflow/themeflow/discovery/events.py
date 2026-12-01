from __future__ import annotations

import hashlib
import heapq
import json
import subprocess
from array import array
from datetime import datetime, timedelta, timezone
from operator import itemgetter
from pathlib import Path
from typing import Any, Iterable

from themeflow.core.archive import atomic_write_json
from themeflow.second_wave.trading_calendar import trading_days_from_market


LOCAL_TZ = timezone(timedelta(hours=8))
_RANK_KEY = itemgetter(0, 1)
_THEME_ROWS_CACHE_MAX = 8192


class EventMemoryStore:
    def __init__(
        self,
        root: Path | str,
        info_root: Path | str,
        market_root: Path | str,
        *,
        benchmark_codes: list[str] | None = None,
        retention_trading_days: int = 10,
    ) -> None:
        self.root = Path(root)
        self.info_root = Path(info_root)
        self.market_root = Path(market_root)
        self.benchmark_codes = list(benchmark_codes or ["000905"])
        self.retention_trading_days = max(1, int(retention_trading_days))
        self.events_path = self.root / "events.json"
        self.status_path = self.root / "status.json"
        self._events: dict[str, dict[str, Any]] = {}
        self._index: _EventIndex | None = None
        self._load()

    def sync(self, as_of: datetime | str | None = None) -> dict[str, Any]:
        reference = _as_local_datetime(as_of)
        visible_days = self._visible_trading_days(reference)
        existing = dict(self._events)
        events: dict[str, dict[str, Any]] = {}
        source_files: list[str] = []
        start_day = visible_days[0] if visible_days else (reference.date() - timedelta(days=max(30, self.retention_trading_days * 4))).isoformat()
        end_day = reference.date().isoformat()
        signal_root = self.info_root / "signals"
        source_paths = sorted(
            path for path in signal_root.glob("????-??-??.json")
            if start_day <= path.stem <= end_day
        ) if signal_root.exists() else []
        live_path = self.root / "live_messages.jsonl"
        for path in source_paths:
            source_files.append(str(path))
            for raw in _read_event_rows(path):
                _merge_visible_event(events, existing, raw, reference)
        if live_path.exists():
            source_files.append(str(live_path))
            for raw in _read_jsonl_rows(live_path):
                _merge_visible_event(events, existing, raw, reference, live=True)
        self._events = events
        self._index = None
        payload = {
            "generated_at": reference.isoformat(),
            "retention_trading_days": self.retention_trading_days,
            "visible_trading_days": visible_days,
            "events": events,
        }
        atomic_write_json(self.events_path, payload)
        summary = {
            "generated_at": reference.isoformat(),
            "visible_events_count": len(events),
            "source_files_count": len(source_files),
            "source_files": source_files,
            "retention_trading_days": self.retention_trading_days,
            "latest_event_at": max((str(row.get("published_at") or "") for row in events.values()), default=""),
        }
        atomic_write_json(self.status_path, summary)
        return summary

    def events_for_theme(self, theme: Any, as_of: datetime | str | None = None, limit: int = 8) -> list[dict[str, Any]]:
        reference = _as_local_datetime(as_of)
        index = self._event_index()
        wanted = max(1, int(limit))
        signature = _theme_signature(theme)
        cache = index.theme_rows_cache
        cache_key = (signature, reference, wanted)
        cached = cache.get(cache_key)
        if cached is not None:
            return [dict(row) for row in cached]
        rows = index.score_theme(signature, reference, wanted)
        if len(cache) >= _THEME_ROWS_CACHE_MAX:
            cache.clear()
        cache[cache_key] = tuple(dict(row) for row in rows)
        return rows

    def seed_theme_items(
        self,
        as_of: datetime | str | None = None,
        *,
        valid_names: set[str] | None = None,
        max_items: int = 200,
    ) -> list[dict[str, Any]]:
        reference = _as_local_datetime(as_of)
        allowed = {str(value).strip() for value in (valid_names or set()) if str(value).strip()}
        grouped: dict[str, dict[str, Any]] = {}
        for event in self._events.values():
            published = _parse_event_time(event.get("published_at"))
            first_seen = _parse_event_time(event.get("first_seen_at"))
            if not published or published > reference or (first_seen and first_seen > reference):
                continue
            for concept in _strings(event.get("concepts")):
                if allowed and concept not in allowed:
                    continue
                row = grouped.setdefault(concept, {
                    "theme_id": "event_theme_" + hashlib.sha1(concept.casefold().encode("utf-8")).hexdigest()[:16],
                    "name": concept,
                    "state": "seedling",
                    "dormancy_days": 0,
                    "catalyst_count": 0,
                    "concepts": [concept],
                    "industries": [],
                    "keywords": [],
                    "event_ids": [],
                    "event_times": [],
                    "leader_pool": [],
                    "discovery_source": "event_memory",
                    "event_seed_score": 0.0,
                })
                event_id = str(event.get("event_id") or "")
                if event_id and event_id not in row["event_ids"]:
                    row["event_ids"].append(event_id)
                    row["event_times"].append(str(event.get("published_at") or ""))
                    row["catalyst_count"] += 1
                row["industries"] = list(dict.fromkeys([*row["industries"], *_strings(event.get("industries"))]))
                row["keywords"] = list(dict.fromkeys([*row["keywords"], *_strings(event.get("keywords"))]))
                row["event_seed_score"] = max(float(row["event_seed_score"]), _event_strength(event))
        rows = list(grouped.values())
        rows.sort(
            key=lambda row: (
                float(row.get("event_seed_score") or 0.0),
                int(row.get("catalyst_count") or 0),
                max(row.get("event_times") or [""]),
            ),
            reverse=True,
        )
        return rows[: max(1, int(max_items))]

    def _visible_trading_days(self, reference: datetime) -> list[str]:
        end = reference.date().isoformat()
        start = (reference.date() - timedelta(days=max(30, self.retention_trading_days * 4))).isoformat()
        days = sorted(trading_days_from_market(self.market_root, start, end, benchmark_codes=self.benchmark_codes))
        if not days:
            days = sorted(
                path.stem
                for path in (self.info_root / "signals").glob("????-??-??.json")
                if path.stem <= end
            )
        return days[-self.retention_trading_days :]

    def _load(self) -> None:
        if not self.events_path.exists():
            return
        try:
            payload = json.loads(self.events_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        rows = payload.get("events") if isinstance(payload, dict) else {}
        if isinstance(rows, dict):
            self._events = {str(key): dict(value) for key, value in rows.items() if isinstance(value, dict)}
            self._index = None

    def _event_index(self) -> "_EventIndex":
        index = self._index
        if index is None or index.source is not self._events:
            index = _build_event_index(self._events)
            self._index = index
        return index


class _EventIndex:
    """Per-event precomputed features plus inverted postings for one ``_events`` mapping.

    The index is a pure function of the mapping it was built from; ``source`` keeps a
    reference to that mapping so the store can detect a replaced ``_events`` dict.
    """

    __slots__ = (
        "source",
        "events",
        "published",
        "first_seen",
        "strength",
        "published_text",
        "concepts",
        "industries",
        "keywords",
        "texts",
        "concept_postings",
        "industry_postings",
        "keyword_postings",
        "char_postings",
        "_text_hits",
        "theme_rows_cache",
    )

    def __init__(self) -> None:
        self.source: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.published: list[datetime | None] = []
        self.first_seen: list[datetime | None] = []
        self.strength: list[float] = []
        self.published_text: list[str] = []
        self.concepts: list[frozenset[str]] = []
        self.industries: list[frozenset[str]] = []
        self.keywords: list[frozenset[str]] = []
        self.texts: list[str] = []
        self.concept_postings: dict[str, array] = {}
        self.industry_postings: dict[str, array] = {}
        self.keyword_postings: dict[str, array] = {}
        self.char_postings: dict[str, array] = {}
        self._text_hits: dict[str, tuple[int, ...]] = {}
        self.theme_rows_cache: dict[tuple[Any, datetime, int], tuple[dict[str, Any], ...]] = {}

    def score_theme(
        self,
        signature: tuple[str, str, frozenset[str], frozenset[str], frozenset[str]],
        reference: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        name, name_cf, theme_concepts, theme_industries, theme_keywords = signature
        has_name = bool(name)
        published = self.published
        first_seen = self.first_seen
        event_concepts = self.concepts
        event_industries = self.industries
        event_keywords = self.keywords
        texts = self.texts
        strengths = self.strength
        published_text = self.published_text
        scored: list[tuple[float, str, int, float, float]] = []
        for position in self.candidate_positions(name, name_cf, theme_concepts, theme_industries, theme_keywords):
            published_at = published[position]
            if published_at is None or published_at > reference:
                continue
            seen_at = first_seen[position]
            if seen_at is not None and seen_at > reference:
                continue
            # IMPORTANT: weights, caps and add order must stay identical to
            # _association_score() (kept below as the reference implementation).
            association = 0.0
            if has_name and (name in event_concepts[position] or name_cf in texts[position]):
                association += 0.50
            if theme_concepts:
                association += min(0.30, len(theme_concepts & event_concepts[position]) * 0.15)
            if theme_industries:
                association += min(0.20, len(theme_industries & event_industries[position]) * 0.10)
            if theme_keywords:
                association += min(0.15, len(theme_keywords & event_keywords[position]) * 0.05)
            association = min(1.0, association)
            if association < 0.20:
                continue
            event_score = strengths[position]
            scored.append((
                association * 0.7 + event_score * 0.3,
                published_text[position],
                position,
                association,
                event_score,
            ))
        # Same ranking as sorted(scored, key=(score, published_at), reverse=True)[:limit],
        # nlargest is documented as equivalent to that slice (stable, earlier wins ties).
        if len(scored) > limit:
            scored = heapq.nlargest(limit, scored, key=_RANK_KEY)
        else:
            scored.sort(key=_RANK_KEY, reverse=True)
        events = self.events
        rows: list[dict[str, Any]] = []
        for _, _, position, association, event_score in scored[:limit]:
            rows.append({**events[position], "association_score": round(association, 6), "event_score": round(event_score, 6)})
        return rows

    def candidate_positions(
        self,
        name: str,
        name_cf: str,
        concepts: frozenset[str],
        industries: frozenset[str],
        keywords: frozenset[str],
    ) -> list[int]:
        """Every position whose association score can reach the 0.20 threshold.

        A score above the threshold needs at least one positive term, and every
        positive term implies the position appears in one of the postings lists
        (or in the casefolded-text hits for the theme name).
        """
        picked: set[int] = set()
        postings = self.concept_postings
        for value in concepts:
            bucket = postings.get(value)
            if bucket:
                picked.update(bucket)
        if name:
            bucket = postings.get(name)
            if bucket:
                picked.update(bucket)
            picked.update(self.text_hits(name_cf))
        postings = self.industry_postings
        for value in industries:
            bucket = postings.get(value)
            if bucket:
                picked.update(bucket)
        postings = self.keyword_postings
        for value in keywords:
            bucket = postings.get(value)
            if bucket:
                picked.update(bucket)
        if not picked:
            return []
        return sorted(picked)

    def text_hits(self, name_cf: str) -> tuple[int, ...]:
        cached = self._text_hits.get(name_cf)
        if cached is None:
            cached = self._scan_text_hits(name_cf)
            self._text_hits[name_cf] = cached
        return cached

    def _scan_text_hits(self, name_cf: str) -> tuple[int, ...]:
        """Positions whose casefolded text contains the casefolded theme name.

        A character from the name that occurs in no text rules the name out entirely;
        otherwise the rarest character of the name selects a small candidate list that
        is then verified with a plain substring test, so the result is exact.
        """
        texts = self.texts
        postings = self.char_postings
        best: array | None = None
        for char in set(name_cf):
            bucket = postings.get(char)
            if bucket is None:
                return ()
            if best is None or len(bucket) < len(best):
                best = bucket
        if not best:
            return ()
        return tuple(position for position in best if name_cf in texts[position])


def _build_event_index(events: dict[str, dict[str, Any]]) -> _EventIndex:
    index = _EventIndex()
    index.source = events
    event_rows = list(events.values())
    index.events = event_rows
    published: list[datetime | None] = []
    first_seen: list[datetime | None] = []
    strength: list[float] = []
    published_text: list[str] = []
    concepts: list[frozenset[str]] = []
    industries: list[frozenset[str]] = []
    keywords: list[frozenset[str]] = []
    texts: list[str] = []
    concept_postings: dict[str, array] = {}
    industry_postings: dict[str, array] = {}
    keyword_postings: dict[str, array] = {}
    char_postings: dict[str, array] = {}
    for position, event in enumerate(event_rows):
        published.append(_parse_event_time(event.get("published_at")))
        first_seen.append(_parse_event_time(event.get("first_seen_at")))
        strength.append(_event_strength(event))
        published_text.append(str(event.get("published_at") or ""))
        keyword_values = _strings(event.get("keywords"))
        event_concepts = frozenset(_strings(event.get("concepts")))
        event_industries = frozenset(_strings(event.get("industries")))
        event_keywords = frozenset(keyword_values)
        concepts.append(event_concepts)
        industries.append(event_industries)
        keywords.append(event_keywords)
        text = " ".join([str(event.get("title") or ""), str(event.get("summary") or ""), *set(keyword_values)]).casefold()
        texts.append(text)
        _extend_postings(concept_postings, event_concepts, position)
        _extend_postings(industry_postings, event_industries, position)
        _extend_postings(keyword_postings, event_keywords, position)
        _extend_postings(char_postings, set(text), position)
    index.published = published
    index.first_seen = first_seen
    index.strength = strength
    index.published_text = published_text
    index.concepts = concepts
    index.industries = industries
    index.keywords = keywords
    index.texts = texts
    index.concept_postings = concept_postings
    index.industry_postings = industry_postings
    index.keyword_postings = keyword_postings
    index.char_postings = char_postings
    return index


def _append_posting(postings: dict[str, array], key: str, position: int) -> None:
    bucket = postings.get(key)
    if bucket is None:
        postings[key] = array("I", (position,))
    else:
        bucket.append(position)


def _extend_postings(postings: dict[str, array], values: frozenset[str], position: int) -> None:
    for value in values:
        _append_posting(postings, value, position)


class FastNewsFetchCoordinator:
    def __init__(self, project_root: Path | str, config: dict[str, Any] | None = None) -> None:
        self.project_root = Path(project_root)
        self.config = dict(config or {})
        section = self.config.get("live_news") if isinstance(self.config.get("live_news"), dict) else {}
        self.enabled = bool(section.get("fast_fetch_enabled", False))
        self.tools_root = Path(section.get("tools_root") or "C:/share/tools")
        self.python_executable = str(section.get("python_executable") or "C:/Users/lisol/AppData/Local/Microsoft/WindowsApps/python.exe")
        self.fetch_script = Path(section.get("fetch_script") or self.tools_root / "fetch_tg.py")
        self.min_interval_seconds = max(30, int(section.get("min_fetch_interval_seconds") or 90))
        self.timeout_seconds = max(10, int(section.get("fetch_timeout_seconds") or 45))
        self.root = self.project_root / "data" / "event_memory"
        self.watermark_path = self.root / "fetch_watermarks.json"
        self.live_messages_path = self.root / "live_messages.jsonl"

    def maybe_fetch(self, triggered: bool, as_of: datetime | str | None = None) -> dict[str, Any]:
        reference = _as_local_datetime(as_of)
        if not triggered:
            return {"status": "not_triggered", "enabled": self.enabled}
        if not self.enabled:
            return {"status": "disabled", "enabled": False}
        watermark = _read_json(self.watermark_path)
        last_success = _parse_event_time(watermark.get("global_last_success_at") or watermark.get("last_success_at"))
        if last_success and (reference - last_success).total_seconds() < self.min_interval_seconds:
            return {"status": "fresh", "enabled": True, "last_success_at": last_success.isoformat()}
        start = last_success or (reference - timedelta(minutes=10))
        start -= timedelta(minutes=5)
        result = self._run_fetch(start, reference)
        if result.get("status") == "ok":
            atomic_write_json(self.watermark_path, {"global_last_success_at": reference.isoformat(), "last_success_at": reference.isoformat(), "last_window_start": start.isoformat(), "last_window_end": reference.isoformat(), **result})
        return result

    def _run_fetch(self, start: datetime, end: datetime) -> dict[str, Any]:
        if not self.fetch_script.exists():
            return {"status": "missing_fetch_script", "path": str(self.fetch_script)}
        external_cursor = self.tools_root / "last_run_info.json"
        message_dir = self.tools_root / "telegram_messages"
        cursor_backup = external_cursor.read_bytes() if external_cursor.exists() else None
        backups: dict[Path, bytes] = {}
        for path in message_dir.glob("*.json") if message_dir.exists() else []:
            try:
                backups[path] = path.read_bytes()
            except OSError:
                continue
        command = [
            self.python_executable,
            str(self.fetch_script),
            "--start",
            start.strftime("%Y-%m-%d %H:%M:%S"),
            "--end",
            end.strftime("%Y-%m-%d %H:%M:%S"),
        ]
        try:
            completed = subprocess.run(command, cwd=self.tools_root, capture_output=True, text=True, timeout=self.timeout_seconds, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if completed.returncode != 0:
                return {"status": "fetch_failed", "returncode": completed.returncode, "stderr": completed.stderr[-500:]}
            rows = []
            for path in message_dir.glob("*.json") if message_dir.exists() else []:
                source = f"tg:{path.stem}"
                for item in _read_event_rows(path):
                    text = str(item.get("text") or "").strip()
                    if not text:
                        continue
                    rows.append({"event_id": f"{source}:{item.get('id')}", "published_at": str(item.get("date") or ""), "first_seen_at": end.isoformat(), "source": source, "title": _first_line(text), "summary": text, "concepts": [], "industries": [], "keywords": [], "importance": 1, "confidence": 1})
            self.root.mkdir(parents=True, exist_ok=True)
            existing_ids = set()
            if self.live_messages_path.exists():
                with self.live_messages_path.open("r", encoding="utf-8-sig") as handle:
                    for line in handle:
                        try:
                            existing_ids.add(str(json.loads(line).get("event_id") or ""))
                        except json.JSONDecodeError:
                            continue
            added = 0
            with self.live_messages_path.open("a", encoding="utf-8") as handle:
                for row in rows:
                    if row["event_id"] in existing_ids:
                        continue
                    handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                    added += 1
            return {"status": "ok", "messages_count": len(rows), "added_count": added}
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"status": "fetch_error", "error": str(exc)}
        finally:
            try:
                if cursor_backup is None:
                    external_cursor.unlink(missing_ok=True)
                else:
                    external_cursor.write_bytes(cursor_backup)
            except OSError:
                pass
            for path, content in backups.items():
                try:
                    path.write_bytes(content)
                except OSError:
                    pass


def _merge_visible_event(
    events: dict[str, dict[str, Any]],
    existing: dict[str, dict[str, Any]],
    raw: dict[str, Any],
    reference: datetime,
    *,
    live: bool = False,
) -> None:
    published = _parse_event_time(raw.get("observed_at") or raw.get("date") or raw.get("published_at"))
    if not published or published > reference:
        return
    explicit_first_seen = _parse_event_time(raw.get("first_seen_at") or raw.get("fetched_at"))
    first_seen = explicit_first_seen or (reference if live else published)
    if first_seen > reference:
        return
    normalized = _normalize_event(raw, published, first_seen, existing.get(_event_id(raw)))
    event_id = normalized["event_id"]
    events[event_id] = _merge_event(events[event_id], normalized) if event_id in events else normalized


def _read_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    rows.append(value)
    except OSError:
        return []
    return rows

def _read_event_rows(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("events", "signals", "messages", "items", "data", "rows"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def _normalize_event(raw: dict[str, Any], published: datetime, first_seen: datetime, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    event_id = _event_id(raw)
    summary = str(raw.get("summary_cn") or raw.get("summary") or raw.get("text") or raw.get("title") or "").strip()
    source = str(raw.get("source") or "unknown")
    sources = list(dict.fromkeys([*(previous.get("sources") or [] if previous else []), source]))
    return {
        "event_id": event_id,
        "published_at": published.isoformat(),
        "first_seen_at": _earliest_time_text((previous or {}).get("first_seen_at"), first_seen),
        "last_seen_at": first_seen.isoformat(),
        "source": source,
        "sources": sources,
        "title": str(raw.get("title") or _first_line(summary)),
        "summary": summary,
        "concepts": _strings(raw.get("concepts")),
        "industries": _strings(raw.get("industries")),
        "keywords": _strings(raw.get("keywords")),
        "signal_type": str(raw.get("signal_type") or ""),
        "direction": str(raw.get("signal_direction") or raw.get("direction") or ""),
        "importance": _number(raw.get("importance")),
        "confidence": _number(raw.get("confidence")),
        "status": "active",
    }


def _earliest_time_text(previous: Any, current: datetime) -> str:
    parsed = _parse_event_time(previous)
    if parsed and parsed < current:
        return parsed.isoformat()
    return current.isoformat()

def _merge_event(current: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(current)
    merged["sources"] = list(dict.fromkeys([*current.get("sources", []), *incoming.get("sources", [])]))
    merged["concepts"] = list(dict.fromkeys([*current.get("concepts", []), *incoming.get("concepts", [])]))
    merged["industries"] = list(dict.fromkeys([*current.get("industries", []), *incoming.get("industries", [])]))
    merged["keywords"] = list(dict.fromkeys([*current.get("keywords", []), *incoming.get("keywords", [])]))
    merged["importance"] = max(_number(current.get("importance")), _number(incoming.get("importance")))
    merged["confidence"] = max(_number(current.get("confidence")), _number(incoming.get("confidence")))
    merged["last_seen_at"] = max(str(current.get("last_seen_at") or ""), str(incoming.get("last_seen_at") or ""))
    return merged


def _theme_signature(theme: Any) -> tuple[str, str, frozenset[str], frozenset[str], frozenset[str]]:
    name = str(getattr(theme, "name", "") or "").strip()
    return (
        name,
        name.casefold(),
        frozenset(_strings(getattr(theme, "concepts", []))),
        frozenset(_strings(getattr(theme, "industries", []))),
        frozenset(_strings(getattr(theme, "keywords", []))),
    )


def _score_event(
    name: str,
    name_cf: str,
    concepts: frozenset[str],
    industries: frozenset[str],
    keywords: frozenset[str],
    event_concepts: frozenset[str],
    event_industries: frozenset[str],
    event_keywords: frozenset[str],
    text: str,
) -> float:
    score = 0.0
    if name and (name in event_concepts or name_cf in text):
        score += 0.50
    score += min(0.30, len(concepts & event_concepts) * 0.15)
    score += min(0.20, len(industries & event_industries) * 0.10)
    score += min(0.15, len(keywords & event_keywords) * 0.05)
    return min(1.0, score)


def _association_score(theme: Any, event: dict[str, Any]) -> float:
    """Reference implementation of the association score (same numbers as the fast path)."""
    name, name_cf, concepts, industries, keywords = _theme_signature(theme)
    keyword_values = _strings(event.get("keywords"))
    text = " ".join([str(event.get("title") or ""), str(event.get("summary") or ""), *set(keyword_values)]).casefold()
    return _score_event(
        name,
        name_cf,
        concepts,
        industries,
        keywords,
        frozenset(_strings(event.get("concepts"))),
        frozenset(_strings(event.get("industries"))),
        frozenset(keyword_values),
        text,
    )


def _event_strength(event: dict[str, Any]) -> float:
    importance = min(1.0, _number(event.get("importance")) / 3.0)
    confidence = min(1.0, _number(event.get("confidence")) / 3.0)
    source_bonus = min(1.0, len(event.get("sources") or []) / 2.0)
    direction = 1.0 if str(event.get("direction") or "").lower() in {"bullish", "positive", "long"} else 0.5
    return min(1.0, importance * 0.40 + confidence * 0.30 + source_bonus * 0.15 + direction * 0.15)


def _event_id(raw: dict[str, Any]) -> str:
    explicit = str(raw.get("event_id") or raw.get("id") or "").strip()
    if explicit:
        return explicit
    fingerprint = "|".join([str(raw.get("date") or raw.get("published_at") or ""), str(raw.get("source") or ""), str(raw.get("title") or raw.get("summary_cn") or raw.get("text") or "")])
    return "event_" + hashlib.sha1(fingerprint.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _as_local_datetime(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = _parse_event_time(value) or datetime.now(LOCAL_TZ)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.astimezone(LOCAL_TZ)


def _parse_event_time(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    for candidate in (raw, raw.replace("Z", "+00:00")):
        try:
            parsed = datetime.fromisoformat(candidate)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=LOCAL_TZ)
            return parsed.astimezone(LOCAL_TZ)
        except ValueError:
            continue
    return None


def _strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item or "").strip()]
    text = str(value).strip()
    return [text] if text else []


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _first_line(value: str) -> str:
    return next((line.strip().strip("*") for line in str(value or "").splitlines() if line.strip()), "")[:120]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}
