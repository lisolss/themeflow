from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class EventEvidenceResolver:
    def __init__(self, info_root: Path | str | None) -> None:
        self.info_root = Path(info_root) if info_root else None
        self._file_cache: dict[Path, list[dict[str, Any]]] = {}
        self._file_index_cache: dict[Path, dict[str, list[dict[str, Any]]]] = {}
        self._date_file_cache: dict[str, list[Path]] = {}
        self._all_file_cache: list[Path] | None = None

    def resolve(self, event_ids: list[Any], event_times: list[Any] | None = None, limit: int = 8) -> list[dict[str, Any]]:
        if not self.info_root or not self.info_root.exists():
            return []
        ordered_ids = _unique_text(event_ids)
        if not ordered_ids:
            return []
        wanted = set(ordered_ids)
        resolved: dict[str, dict[str, Any]] = {}
        for path in self._candidate_files(_dates_from_times(event_times or [])):
            index = self._file_index(path)
            if index:
                for event_id in ordered_ids:
                    for row in index.get(event_id, ()):
                        resolved[event_id] = _merge_event(resolved.get(event_id), row, path)
            if len(resolved) >= len(wanted):
                break
        return [resolved[event_id] for event_id in ordered_ids if event_id in resolved][:limit]

    def _file_index(self, path: Path) -> dict[str, list[dict[str, Any]]]:
        """Rows of one file grouped by event id, in file order.

        The per-id row lists let ``resolve`` replay exactly the same ``_merge_event``
        calls (same rows, same order, same path) as the former linear scan, so the
        per-row field merging and clipping in ``_merge_event`` stay untouched, while
        rows for ids nobody asked for are never touched.
        """
        path = path.resolve()
        cached = self._file_index_cache.get(path)
        if cached is not None:
            return cached
        index: dict[str, list[dict[str, Any]]] = {}
        for row in self._read_rows(path):
            event_id = str(row.get("id") or row.get("event_id") or row.get("message_id") or "").strip()
            if not event_id:
                continue
            index.setdefault(event_id, []).append(row)
        self._file_index_cache[path] = index
        return index

    def _candidate_files(self, dates: list[str]) -> list[Path]:
        if dates:
            candidates: list[Path] = []
            for date in dates:
                candidates.extend(self._candidate_files_for_date(date))
            return _unique_paths(candidates)
        if self._all_file_cache is not None:
            return self._all_file_cache
        roots = ["signals", "raw", "rss_messages", "telegram_messages"]
        candidates: list[Path] = []
        for folder in roots:
            base = self.info_root / folder
            if not base.exists():
                continue
            candidates.extend(sorted(base.glob("**/*.json")))
            candidates.extend(sorted(base.glob("**/*.jsonl")))
        self._all_file_cache = _unique_paths(candidates)
        return self._all_file_cache

    def _candidate_files_for_date(self, date: str) -> list[Path]:
        if date in self._date_file_cache:
            return self._date_file_cache[date]
        roots = ["signals", "raw", "rss_messages", "telegram_messages"]
        candidates: list[Path] = []
        for folder in roots:
            base = self.info_root / folder
            if not base.exists():
                continue
            direct_json = base / f"{date}.json"
            direct_jsonl = base / f"{date}.jsonl"
            if direct_json.exists():
                candidates.append(direct_json)
            if direct_jsonl.exists():
                candidates.append(direct_jsonl)
            if not direct_json.exists() and not direct_jsonl.exists():
                candidates.extend(sorted(base.glob(f"**/*{date}*.json")))
                candidates.extend(sorted(base.glob(f"**/*{date}*.jsonl")))
        self._date_file_cache[date] = _unique_paths(candidates)
        return self._date_file_cache[date]

    def _read_rows(self, path: Path) -> list[dict[str, Any]]:
        path = path.resolve()
        if path in self._file_cache:
            return self._file_cache[path]
        rows: list[dict[str, Any]] = []
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            self._file_cache[path] = rows
            return rows
        if path.suffix.lower() == ".jsonl":
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    rows.append(value)
        else:
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                value = []
            if isinstance(value, list):
                rows.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                nested = value.get("items") or value.get("messages") or value.get("signals") or value.get("rows")
                if isinstance(nested, list):
                    rows.extend(item for item in nested if isinstance(item, dict))
                else:
                    rows.append(value)
        self._file_cache[path] = rows
        return rows


def _merge_event(existing: dict[str, Any] | None, row: dict[str, Any], path: Path) -> dict[str, Any]:
    current = dict(existing or {})
    event_id = str(row.get("id") or row.get("event_id") or row.get("message_id") or current.get("event_id") or "")
    summary = _first_text(row, ["summary_cn", "summary", "description"])
    text = _first_text(row, ["text", "content", "body"])
    title = _first_text(row, ["title", "headline"]) or summary or text
    merged = {
        "event_id": event_id,
        "date": _first(row.get("date"), row.get("published_at"), row.get("timestamp"), current.get("date")),
        "source": _first(row.get("source"), current.get("source")),
        "title": _clip(_first(title, current.get("title")), 180),
        "text": _clip(_first(text, current.get("text")), 400),
        "summary": _clip(_first(summary, current.get("summary")), 400),
        "link": _first(row.get("link"), row.get("url"), current.get("link")),
        "source_path": str(path),
    }
    return {key: value for key, value in merged.items() if value not in {"", None}}


def _dates_from_times(values: list[Any]) -> list[str]:
    dates: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if len(text) >= 10:
            date = text[:10]
            if date not in dates:
                dates.append(date)
    return dates


def _unique_text(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _unique_paths(paths: list[Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _first(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _first_text(row: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        value = row.get(key)
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit]
