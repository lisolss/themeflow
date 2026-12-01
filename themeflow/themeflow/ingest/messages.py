from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from themeflow.market.sector_map import SectorMap
from themeflow.schemas import Message


_BULLISH_TERMS = {"涨价", "提价", "增长", "走强", "突破", "订单", "扩产", "需求", "accelerates", "grows", "growth", "rises", "order", "demand"}
_BEARISH_TERMS = {"下跌", "降价", "走弱", "亏损", "制裁", "调查", "暴跌", "跌", "falls", "drops", "declines", "loss"}


def load_messages_from_path(path: Path | str, default_source: str) -> list[Message]:
    source_path = Path(path)
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    rows = _rows(payload)
    messages: list[Message] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        message = _message_from_row(row, default_source)
        if message.text:
            messages.append(message)
    return messages


def message_to_event(message: Message, sector_map: SectorMap | None = None) -> dict[str, Any]:
    sector_map = sector_map or SectorMap()
    concepts, industries = _matched_sectors(message.text + "\n" + message.title, sector_map)
    keywords = _keywords(message.title + "\n" + message.text, concepts + industries)
    direction = _direction_hint(message.text)
    return {
        "event_id": message.message_id,
        "message_id": message.message_id,
        "event_time": message.published_at,
        "source": message.source,
        "subject": message.title or message.text[:80],
        "action": "message_extract",
        "object": message.title or message.text[:80],
        "keywords": keywords,
        "event_type": _event_type(keywords, direction),
        "direction_hint": direction,
        "affected_industries": industries,
        "affected_concepts": concepts,
        "importance": 0,
        "relevance": 0,
        "source_count": int(message.raw_payload.get("source_count") or 1),
        "sources": list(message.raw_payload.get("sources") or [message.source]),
        "source_ref": message.source_msg_id,
    }


def load_messages_from_directory(root: Path | str, default_source: str) -> list[Message]:
    messages: list[Message] = []
    for path in sorted(Path(root).glob("*.json")):
        messages.extend(load_messages_from_path(path, default_source))
    return messages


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


def _message_from_row(row: dict[str, Any], default_source: str) -> Message:
    source_msg_id = str(row.get("id") or row.get("message_id") or row.get("guid") or row.get("link") or "")
    title = _clean_text(str(row.get("title") or row.get("headline") or ""))
    text = _clean_text(str(row.get("text") or row.get("content") or row.get("summary") or row.get("description") or title))
    published_at = str(row.get("date") or row.get("published_at") or row.get("time") or "")
    source = str(row.get("source") or default_source)
    link = str(row.get("link") or row.get("url") or "")
    basis = "|".join([source, source_msg_id, published_at, title, text[:200]])
    message_id = "msg_" + hashlib.sha1(basis.encode("utf-8", errors="ignore")).hexdigest()[:16]
    text_hash = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
    return Message(
        message_id=message_id,
        source=source,
        source_msg_id=source_msg_id,
        published_at=published_at,
        text=text,
        title=title,
        link=link,
        text_hash=text_hash,
        raw_payload=dict(row),
    )


def _matched_sectors(text: str, sector_map: SectorMap) -> tuple[list[str], list[str]]:
    concepts: list[str] = []
    industries: list[str] = []
    lowered = text.lower()
    for lower_name, name, typ, codes in sector_map.match_entries():
        if not name:
            continue
        if lower_name not in lowered:
            continue
        target = concepts if typ == "concept" else industries
        if name not in target:
            target.append(name)
        for code in codes:
            industry = sector_map.industry_of(code)
            if industry and industry not in industries:
                industries.append(industry)
            for concept in sector_map.concepts_of(code):
                if concept not in concepts:
                    concepts.append(concept)
    return concepts[:8], industries[:8]


def _keywords(text: str, sector_terms: list[str]) -> list[str]:
    found: list[str] = []
    for term in sector_terms:
        if term and term not in found:
            found.append(term)
    for term in sorted(_BULLISH_TERMS | _BEARISH_TERMS):
        if term.lower() in text.lower() and term not in found:
            found.append(term)
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,}", text)
    for token in tokens:
        if token not in found:
            found.append(token)
        if len(found) >= 12:
            break
    return found[:12]


def _direction_hint(text: str) -> str:
    lowered = text.lower()
    bullish = sum(1 for term in _BULLISH_TERMS if term.lower() in lowered)
    bearish = sum(1 for term in _BEARISH_TERMS if term.lower() in lowered)
    if bullish > bearish:
        return "bullish"
    if bearish > bullish:
        return "bearish"
    return "neutral"


def _event_type(keywords: list[str], direction: str) -> str:
    keyset = set(keywords)
    if keyset & {"涨价", "提价", "rises"}:
        return "price_up"
    if keyset & {"订单", "order", "demand", "需求"}:
        return "demand_expansion"
    if direction == "bearish":
        return "risk"
    return "message_event"


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "")).strip()
