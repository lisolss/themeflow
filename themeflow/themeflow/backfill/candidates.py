from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from themeflow.ingest.messages import load_messages_from_path
from themeflow.ingest.signals_importer import load_signal_file
from themeflow.market.sector_map import SectorMap


_DEFAULT_THEME_RULES = [
    {
        "name": "MLCC",
        "kind": "curated",
        "aliases": ["MLCC", "被动元件", "陶瓷电容", "片式多层陶瓷电容"],
    },
    {
        "name": "人形机器人",
        "kind": "curated",
        "aliases": ["人形机器人", "物理AI", "具身智能", "执行器", "减速器", "灵巧手"],
    },
    {
        "name": "光模块",
        "kind": "curated",
        "aliases": ["光模块", "CPO", "硅光", "光通信"],
    },
    {
        "name": "算力",
        "kind": "curated",
        "aliases": ["算力", "AI服务器", "GPU", "CPU", "液冷"],
    },
]

_DRIVER_TERMS = [
    "涨价",
    "提价",
    "调价",
    "订单",
    "需求",
    "供给",
    "扩产",
    "产能",
    "突破",
    "政策",
    "中标",
    "发布",
    "涨停",
]


def extract_theme_candidates(
    message_paths: list[Path | str] | None,
    signals_root: Path | str | None,
    market_root: Path | str | None,
    start: str,
    end: str,
    top_n: int = 100,
) -> dict[str, Any]:
    items = _load_items(message_paths or [], signals_root, start, end)
    deduped = _dedupe_items(items)
    rules = _candidate_rules(market_root)
    buckets = {rule["name"]: _empty_bucket(rule) for rule in rules}
    for item in deduped:
        text = str(item.get("text") or "")
        lowered = text.lower()
        for rule in rules:
            aliases = list(rule.get("aliases") or [])
            hit_aliases = [alias for alias in aliases if alias and alias.lower() in lowered]
            if not hit_aliases:
                continue
            _record_hit(buckets[rule["name"]], item, hit_aliases)
    candidates = [_finalize_bucket(bucket) for bucket in buckets.values() if bucket["evidence_count"] > 0]
    candidates.sort(key=lambda item: (-float(item["activity_score"]), -int(item["evidence_count"]), str(item["name"])))
    if top_n > 0:
        candidates = candidates[:top_n]
    dates = [str(item.get("date") or "")[:10] for item in deduped if str(item.get("date") or "")]
    return {
        "summary": {
            "start": start,
            "end": end,
            "raw_items_count": len(items),
            "deduped_items_count": len(deduped),
            "duplicate_items_dropped": len(items) - len(deduped),
            "date_min": min(dates) if dates else "",
            "date_max": max(dates) if dates else "",
            "candidates_count": len(candidates),
            "top_n": top_n,
        },
        "candidates": candidates,
    }


def _load_items(message_paths: list[Path | str], signals_root: Path | str | None, start: str, end: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in message_paths:
        for message in load_messages_from_path(path, "telegram"):
            item = {
                "date": message.published_at,
                "source": message.source,
                "source_id": message.source_msg_id,
                "title": message.title,
                "text": message.text,
            }
            if _in_range(item["date"], start, end):
                items.append(item)
    if signals_root:
        for path in sorted(Path(signals_root).glob("*.json")):
            if path.stem < start or path.stem > end:
                continue
            try:
                rows = load_signal_file(path)
            except Exception:
                continue
            for row in rows:
                text = "\n".join(
                    [
                        str(row.get("summary_cn") or row.get("summary") or row.get("title") or ""),
                        " ".join(str(value) for value in row.get("concepts") or []),
                        " ".join(str(value) for value in row.get("industries") or []),
                        " ".join(str(value) for value in row.get("keywords") or []),
                    ]
                )
                item = {
                    "date": str(row.get("date") or path.stem),
                    "source": "signal",
                    "source_id": str(row.get("id") or ""),
                    "title": "",
                    "text": text,
                }
                if _in_range(item["date"], start, end):
                    items.append(item)
    return items


def _candidate_rules(market_root: Path | str | None) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for rule in _DEFAULT_THEME_RULES:
        by_name[rule["name"]] = {"name": rule["name"], "kind": rule["kind"], "aliases": list(rule["aliases"])}
    if market_root:
        sector_map = SectorMap.from_market_root(market_root)
        for _, name, typ, _codes in sector_map.match_entries():
            if len(name) < 2:
                continue
            if name in by_name:
                by_name[name]["sector_type"] = typ
                continue
            by_name[name] = {"name": name, "kind": typ or "sector", "aliases": [name], "sector_type": typ}
    return list(by_name.values())


def _dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        text = _compact_text(str(item.get("text") or ""))
        key = str(item.get("date") or "")[:10] + "|" + hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        copy = dict(item)
        copy["text"] = text
        result.append(copy)
    return result


def _empty_bucket(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": rule["name"],
        "kind": rule.get("kind") or "",
        "sector_type": rule.get("sector_type") or "",
        "aliases": list(rule.get("aliases") or []),
        "aliases_hit": Counter(),
        "driver_hits": Counter(),
        "source_counts": Counter(),
        "daily_counts": Counter(),
        "active_days": set(),
        "evidence": [],
        "evidence_count": 0,
    }


def _record_hit(bucket: dict[str, Any], item: dict[str, Any], aliases: list[str]) -> None:
    day = str(item.get("date") or "")[:10]
    bucket["evidence_count"] += 1
    bucket["active_days"].add(day)
    bucket["daily_counts"][day] += 1
    bucket["source_counts"][str(item.get("source") or "unknown")] += 1
    for alias in aliases:
        bucket["aliases_hit"][alias] += 1
    text = str(item.get("text") or "")
    for term in _DRIVER_TERMS:
        if term.lower() in text.lower():
            bucket["driver_hits"][term] += 1
    if len(bucket["evidence"]) < 8:
        bucket["evidence"].append({
            "date": str(item.get("date") or ""),
            "source": str(item.get("source") or ""),
            "source_id": str(item.get("source_id") or ""),
            "text": text[:220],
        })


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    active_days = sorted(day for day in bucket["active_days"] if day)
    wave_count = _wave_count(active_days)
    driver_total = sum(bucket["driver_hits"].values())
    activity_score = bucket["evidence_count"] + len(active_days) * 2 + wave_count * 5 + driver_total * 2
    return {
        "candidate_id": _candidate_id(str(bucket["name"])),
        "name": bucket["name"],
        "kind": bucket["kind"],
        "sector_type": bucket["sector_type"],
        "aliases": bucket["aliases"],
        "aliases_hit": dict(bucket["aliases_hit"].most_common()),
        "evidence_count": bucket["evidence_count"],
        "unique_days": len(active_days),
        "first_seen": active_days[0] if active_days else "",
        "last_seen": active_days[-1] if active_days else "",
        "wave_count": wave_count,
        "resurgence_score": _resurgence_score(bucket["evidence_count"], len(active_days), wave_count),
        "activity_score": round(float(activity_score), 4),
        "driver_hits": dict(bucket["driver_hits"].most_common()),
        "source_counts": dict(bucket["source_counts"].most_common()),
        "daily_counts": dict(sorted(bucket["daily_counts"].items())),
        "sample_evidence": list(bucket["evidence"]),
    }


def _wave_count(days: list[str]) -> int:
    if not days:
        return 0
    count = 1
    previous = _parse_day(days[0])
    for day in days[1:]:
        current = _parse_day(day)
        if previous and current and (current - previous).days >= 7:
            count += 1
        previous = current
    return count


def _resurgence_score(evidence_count: int, unique_days: int, wave_count: int) -> float:
    score = min(0.35, evidence_count / 300.0) + min(0.35, unique_days / 60.0) + min(0.30, max(0, wave_count - 1) * 0.12)
    return round(min(1.0, score), 4)


def _candidate_id(name: str) -> str:
    digest = hashlib.sha1(name.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"theme_{digest}"


def _in_range(date_text: str, start: str, end: str) -> bool:
    day = str(date_text or "")[:10]
    return bool(day) and (not start or day >= start) and (not end or day <= end)


def _compact_text(text: str) -> str:
    return " ".join(text.split())


def _parse_day(day: str) -> datetime | None:
    try:
        return datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return None
