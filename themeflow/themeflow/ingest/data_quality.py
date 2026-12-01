from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class SignalAuditReport:
    root: Path
    checked_dates: list[str] = field(default_factory=list)
    missing_dates: list[str] = field(default_factory=list)
    tiny_files: list[str] = field(default_factory=list)
    invalid_json: list[str] = field(default_factory=list)
    valid_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "checked_dates": self.checked_dates,
            "missing_dates": self.missing_dates,
            "tiny_files": self.tiny_files,
            "invalid_json": self.invalid_json,
            "valid_files": self.valid_files,
        }


def _date_range(start: str, end: str) -> list[str]:
    cur = datetime.strptime(start, "%Y-%m-%d").date()
    last = datetime.strptime(end, "%Y-%m-%d").date()
    out = []
    while cur <= last:
        out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def audit_signal_files(root: Path | str, start: str, end: str, tiny_threshold: int = 1024) -> SignalAuditReport:
    base = Path(root)
    report = SignalAuditReport(root=base)
    for day in _date_range(start, end):
        report.checked_dates.append(day)
        path = base / f"{day}.json"
        if not path.exists():
            report.missing_dates.append(day)
            continue
        if path.stat().st_size < tiny_threshold:
            report.tiny_files.append(day)
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            report.invalid_json.append(day)
            continue
        report.valid_files.append(day)
    return report


def audit_all_sources(
    signals_root: Path | str,
    raw_root: Path | str | None,
    telegram_path: Path | str | None,
    rss_root: Path | str | None,
    start: str,
    end: str,
    tiny_threshold: int = 1024,
) -> dict[str, Any]:
    signals_root_path = Path(signals_root)
    raw_root_path = Path(raw_root) if raw_root else None
    sources = {
        "signals": _audit_json_collection("signals", _date_paths(signals_root_path, start, end), tiny_threshold, require_date_files=True),
        "raw": _audit_json_collection("raw", _date_paths(raw_root_path, start, end) if raw_root_path else [], tiny_threshold, require_date_files=True),
        "rss": _audit_json_collection("rss", sorted(Path(rss_root).glob("*.json")) if rss_root else [], tiny_threshold),
        "telegram": _audit_json_collection("telegram", [Path(telegram_path)] if telegram_path else [], tiny_threshold),
    }
    sources["signals"]["outside_date_window_files"] = _outside_date_window_files(signals_root_path, start, end)
    sources["raw"]["outside_date_window_files"] = _outside_date_window_files(raw_root_path, start, end) if raw_root_path else []
    cross_source_duplicates = _cross_source_duplicates(sources)
    actions = _regenerate_actions(sources)
    actions.extend(_outside_window_actions(sources))
    actions.extend(_cross_source_actions(cross_source_duplicates))
    outside_files = sum(len(source.get("outside_date_window_files") or []) for source in sources.values())
    outside_messages = sum(sum(int(item.get("messages_count") or 0) for item in source.get("outside_date_window_files") or []) for source in sources.values())
    totals = {
        "files_count": sum(source["files_count"] for source in sources.values()),
        "valid_files_count": sum(source["valid_files_count"] for source in sources.values()),
        "messages_count": sum(source["messages_count"] for source in sources.values()),
        "invalid_json_count": sum(len(source["invalid_json"]) for source in sources.values()),
        "missing_dates_count": sum(len(source["missing_dates"]) for source in sources.values()),
        "duplicate_messages": sum(source["duplicate_messages"] for source in sources.values()),
        "cross_source_duplicate_messages": sum(item["duplicate_messages"] for item in cross_source_duplicates),
        "cross_source_duplicate_hashes": len(cross_source_duplicates),
        "outside_date_window_files_count": outside_files,
        "outside_date_window_messages_count": outside_messages,
    }
    for source in sources.values():
        source.pop("_text_hash_counts", None)
    return {
        "start": start,
        "end": end,
        "sources": sources,
        "totals": totals,
        "regenerate_plan": {
            "action_count": len(actions),
            "actions": actions,
        },
    }


def render_audit_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# ThemeFlow Data Quality Audit",
        "",
        "| source | files | valid | invalid_json | messages | duplicates | missing_dates |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for source, payload in (report.get("sources") or {}).items():
        lines.append(
            f"| {source} | {payload.get('files_count', 0)} | {payload.get('valid_files_count', 0)} | "
            f"{len(payload.get('invalid_json') or [])} | {payload.get('messages_count', 0)} | "
            f"{payload.get('duplicate_messages', 0)} | {len(payload.get('missing_dates') or [])} |"
        )
    lines.extend([
        "",
        f"cross_source_duplicate_messages: {(report.get('totals') or {}).get('cross_source_duplicate_messages', 0)}",
        f"outside_date_window_messages: {(report.get('totals') or {}).get('outside_date_window_messages_count', 0)}",
        f"action_count: {(report.get('regenerate_plan') or {}).get('action_count', 0)}",
    ])
    return "\n".join(lines) + "\n"


def _date_paths(root: Path, start: str, end: str) -> list[Path]:
    return [root / f"{day}.json" for day in _date_range(start, end)]


def _outside_date_window_files(root: Path | None, start: str, end: str) -> list[dict[str, Any]]:
    if not root or not root.exists():
        return []
    window = set(_date_range(start, end))
    result: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        if path.stem in window:
            continue
        payload = _load_json(path)
        messages_count = 0 if payload is _INVALID_JSON else sum(1 for row in _rows(payload) if isinstance(row, dict))
        result.append({"file": path.name, "messages_count": messages_count})
    return result


def _audit_json_collection(name: str, paths: list[Path], tiny_threshold: int, require_date_files: bool = False) -> dict[str, Any]:
    missing_dates: list[str] = []
    tiny_files: list[str] = []
    invalid_json: list[str] = []
    valid_files: list[str] = []
    messages_count = 0
    rows_missing_text = 0
    rows_missing_date = 0
    text_hash_counts: dict[str, int] = {}
    existing_paths = [path for path in paths if path.exists()]
    for path in paths:
        if require_date_files and not path.exists():
            missing_dates.append(path.stem)
            continue
        if not path.exists():
            continue
        if path.stat().st_size < tiny_threshold:
            tiny_files.append(path.name)
        payload = _load_json(path)
        if payload is _INVALID_JSON:
            invalid_json.append(path.name)
            continue
        valid_files.append(path.name)
        for row in _rows(payload):
            if not isinstance(row, dict):
                continue
            messages_count += 1
            text = _message_text(row)
            if not text:
                rows_missing_text += 1
            else:
                digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
                text_hash_counts[digest] = text_hash_counts.get(digest, 0) + 1
            if not _message_date(row):
                rows_missing_date += 1
    duplicates = {digest: count for digest, count in text_hash_counts.items() if count > 1}
    duplicate_messages = sum(count - 1 for count in duplicates.values())
    return {
        "source": name,
        "files_count": len(existing_paths),
        "valid_files_count": len(valid_files),
        "missing_dates": missing_dates,
        "tiny_files": tiny_files,
        "invalid_json": invalid_json,
        "valid_files": valid_files,
        "messages_count": messages_count,
        "rows_missing_text": rows_missing_text,
        "rows_missing_date": rows_missing_date,
        "duplicate_text_hashes": dict(sorted(duplicates.items())),
        "duplicate_messages": duplicate_messages,
        "_text_hash_counts": text_hash_counts,
    }


_INVALID_JSON = object()


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return _INVALID_JSON


def _rows(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("messages", "items", "data", "rows", "articles"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return [payload]
    return []


def _message_text(row: dict[str, Any]) -> str:
    return str(row.get("text") or row.get("content") or row.get("summary") or row.get("description") or row.get("summary_cn") or row.get("title") or "").strip()


def _message_date(row: dict[str, Any]) -> str:
    return str(row.get("date") or row.get("published_at") or row.get("time") or "").strip()


def _regenerate_actions(sources: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for source, payload in sources.items():
        for day in payload["missing_dates"]:
            actions.append({"source": source, "date": day, "reason": "missing_date", "action": _missing_date_action(source)})
        for filename in payload["invalid_json"]:
            actions.append({"source": source, "file": filename, "reason": "invalid_json", "action": "repair_or_refetch_json"})
        for filename in payload["tiny_files"]:
            actions.append({"source": source, "file": filename, "reason": "tiny_file", "action": "reimport_or_verify_file"})
        if payload["rows_missing_text"]:
            actions.append({"source": source, "reason": "missing_text", "count": payload["rows_missing_text"], "action": "normalize_source_schema"})
        if payload["rows_missing_date"]:
            actions.append({"source": source, "reason": "missing_date_field", "count": payload["rows_missing_date"], "action": "normalize_source_schema"})
        for digest, count in payload["duplicate_text_hashes"].items():
            actions.append({"source": source, "reason": "duplicate_text", "text_hash": digest, "count": count, "action": "dedupe_before_event_extraction"})
    return actions


def _cross_source_duplicates(sources: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    by_hash: dict[str, dict[str, int]] = {}
    for source, payload in sources.items():
        for digest, count in payload.get("_text_hash_counts", {}).items():
            by_hash.setdefault(digest, {})[source] = count
    duplicates: list[dict[str, Any]] = []
    for digest, counts in by_hash.items():
        if len(counts) < 2:
            continue
        total = sum(counts.values())
        duplicates.append({
            "text_hash": digest,
            "source_counts": dict(sorted(counts.items())),
            "duplicate_messages": total - max(counts.values()),
        })
    duplicates.sort(key=lambda item: (item["duplicate_messages"], item["text_hash"]), reverse=True)
    return duplicates


def _cross_source_actions(duplicates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not duplicates:
        return []
    return [{
        "reason": "cross_source_duplicate_text",
        "hashes_count": len(duplicates),
        "duplicate_messages": sum(item["duplicate_messages"] for item in duplicates),
        "top_hashes": duplicates[:50],
        "action": "dedupe_across_sources_before_event_extraction",
    }]


def _outside_window_actions(sources: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for source, payload in sources.items():
        files = payload.get("outside_date_window_files") or []
        if not files:
            continue
        actions.append({
            "source": source,
            "reason": "outside_date_window_input",
            "files_count": len(files),
            "messages_count": sum(int(item.get("messages_count") or 0) for item in files),
            "files": files[:50],
            "action": "align_audit_window_or_filter_cold_start",
        })
    return actions


def _missing_date_action(source: str) -> str:
    if source == "signals":
        return "rebuild_signal_file_from_raw_rss_telegram"
    if source == "raw":
        return "refetch_or_reimport_raw_day"
    return "verify_source_coverage"
