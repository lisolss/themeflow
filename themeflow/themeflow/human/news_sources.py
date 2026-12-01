from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


LOCAL_TZ = timezone(timedelta(hours=8))
DEFAULT_NEWS_SOURCE_PATHS = (
    Path("F:/share/trade_data/info/telegram_messages"),
    Path("C:/share/tools/telegram_messages"),
)

_TITLE_RE = re.compile(r"^\s*\*\*(?P<title>[^*]{2,120})\*\*")
_SPACE_RE = re.compile(r"\s+")

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "黄金": ("黄金", "金价", "贵金属", "COMEX黄金", "伦敦金", "现货黄金", "赤峰黄金", "山东黄金", "紫金矿业"),
    "猪肉": ("猪肉", "生猪", "猪价", "能繁母猪", "养殖", "牧原", "温氏", "新希望"),
    "养殖": ("养殖", "生猪", "猪价", "鸡苗", "白羽鸡", "牧原", "温氏", "新希望"),
    "银行": ("银行", "息差", "净息差", "拨备", "分红", "工行", "农行", "中行", "建行"),
    "英伟达": ("英伟达", "NVIDIA", "Nvidia", "NVDA", "黄仁勋"),
    "存储芯片": ("存储芯片", "DRAM", "NAND", "HBM", "美光", "Micron", "三星存储", "海力士"),
    "半导体": ("半导体", "芯片", "晶圆", "光刻", "封测", "先进制程", "半导体设备"),
    "芯片": ("芯片", "半导体", "晶圆", "光刻", "封测", "先进制程", "HBM", "AI芯片"),
    "光模块": ("光模块", "CPO", "NPO", "800G", "1.6T", "硅光", "光通信"),
    "人工智能": ("人工智能", "AI", "大模型", "算力", "GPU", "智能体"),
    "机器人": ("机器人", "人形机器人", "具身智能", "减速器", "丝杠", "灵巧手"),
    "稀土": ("稀土", "磁材", "钕铁硼", "氧化镨钕", "重稀土"),
    "有色": ("有色", "铜", "铝", "锂", "钴", "镍", "金属"),
    "石油": ("石油", "原油", "油价", "欧佩克", "OPEC", "霍尔木兹"),
}
_MESSAGE_CACHE: dict[str, tuple[float, int, list[dict[str, Any]]]] = {}


@dataclass(frozen=True)
class LocalNewsItem:
    source: str
    title: str
    published_at: str
    summary: str
    relevance: str
    matched_terms: tuple[str, ...]
    source_path: str
    message_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "title": self.title,
            "published_at": self.published_at,
            "summary": self.summary,
            "relevance": self.relevance,
            "matched_terms": list(self.matched_terms),
            "source_path": self.source_path,
            "message_id": self.message_id,
        }


def local_news_evidence_for_signal(
    signal: dict[str, Any],
    source_paths: list[str | Path] | None = None,
    *,
    now: datetime | None = None,
    lookback_hours: int = 48,
    limit: int = 8,
) -> dict[str, Any]:
    paths = _resolve_source_paths(source_paths)
    terms = _terms_for_signal(signal)
    if not terms:
        return {
            "enabled": True,
            "source": "local_news",
            "status": "no_terms",
            "items": [],
            "source_paths": [str(path) for path in paths],
            "lookback_hours": lookback_hours,
            "terms": [],
        }
    reference = now or datetime.now(LOCAL_TZ)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=LOCAL_TZ)
    cutoff = reference.astimezone(LOCAL_TZ) - timedelta(hours=max(1, int(lookback_hours or 48)))
    items = find_local_news_items(terms, paths, cutoff=cutoff, reference=reference, limit=limit)
    status = "ok" if items else "no_recent_local_match"
    return {
        "enabled": True,
        "source": "local_news",
        "status": status,
        "items": [item.to_dict() for item in items],
        "source_paths": [str(path) for path in paths],
        "lookback_hours": max(1, int(lookback_hours or 48)),
        "terms": terms[:30],
    }


def find_local_news_items(
    terms: list[str],
    source_paths: list[Path],
    *,
    cutoff: datetime,
    reference: datetime,
    limit: int = 8,
) -> list[LocalNewsItem]:
    scored: list[tuple[tuple[int, datetime, str], LocalNewsItem]] = []
    normalized_terms = _dedupe([term for term in terms if term.strip()])
    for path in source_paths:
        for source_file in _iter_source_files(path):
            for raw in _read_json_messages(source_file):
                text = str(raw.get("text") or raw.get("summary") or raw.get("title") or "").strip()
                if not text:
                    continue
                published = _parse_news_time(raw.get("date") or raw.get("published_at") or raw.get("time"))
                if not published or published < cutoff or published > reference + timedelta(minutes=10):
                    continue
                matched = _matched_terms(text, normalized_terms)
                if not matched:
                    continue
                source = str(raw.get("source") or f"tg:{source_file.stem}")
                title = str(raw.get("title") or "").strip() or _extract_title(text)
                summary = _compact_text(text, 220)
                relevance_score = _relevance_score(matched, text, title)
                item = LocalNewsItem(
                    source=source,
                    title=title or summary[:36],
                    published_at=published.isoformat(),
                    summary=summary,
                    relevance="high" if relevance_score >= 3 else ("medium" if relevance_score >= 2 else "low"),
                    matched_terms=tuple(matched[:12]),
                    source_path=str(source_file),
                    message_id=str(raw.get("id") or ""),
                )
                scored.append(((relevance_score, published, item.message_id), item))
    scored.sort(key=lambda row: row[0], reverse=True)
    unique: list[LocalNewsItem] = []
    seen: set[tuple[str, str]] = set()
    for _, item in scored:
        key = (item.source, item.message_id or item.summary[:80])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= max(1, int(limit or 8)):
            break
    return unique


def configured_local_news_paths(config: dict[str, Any]) -> list[Path]:
    explicit = config.get("human_pre_review_news_sources")
    if explicit is None:
        explicit = config.get("local_news_sources")
    if isinstance(explicit, (str, Path)):
        paths = [Path(explicit)]
    elif isinstance(explicit, list):
        paths = [Path(str(item)) for item in explicit if str(item or "").strip()]
    else:
        paths = []
    return _resolve_source_paths(paths if paths else None)


def _resolve_source_paths(source_paths: list[str | Path] | None) -> list[Path]:
    raw_paths = [Path(path) for path in source_paths] if source_paths else list(DEFAULT_NEWS_SOURCE_PATHS)
    result: list[Path] = []
    seen: set[str] = set()
    for path in raw_paths:
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _iter_source_files(path: Path) -> list[Path]:
    if path.is_file() and path.suffix.lower() == ".json":
        return [path]
    if not path.is_dir():
        return []
    return sorted(item for item in path.glob("*.json") if item.is_file())


def _read_json_messages(path: Path) -> list[dict[str, Any]]:
    try:
        stat = path.stat()
    except OSError:
        return []
    cache_key = str(path)
    cached = _MESSAGE_CACHE.get(cache_key)
    if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
        return cached[2]
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    if isinstance(payload, list):
        rows = [item for item in payload if isinstance(item, dict)]
        _MESSAGE_CACHE[cache_key] = (stat.st_mtime, stat.st_size, rows)
        return rows
    if isinstance(payload, dict):
        for key in ("messages", "items", "data", "rows"):
            rows = payload.get(key)
            if isinstance(rows, list):
                normalized = [item for item in rows if isinstance(item, dict)]
                _MESSAGE_CACHE[cache_key] = (stat.st_mtime, stat.st_size, normalized)
                return normalized
    return []


def _parse_news_time(value: Any) -> datetime | None:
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
            pass
    return None


def _terms_for_signal(signal: dict[str, Any]) -> list[str]:
    seeds: list[str] = []
    for key in ("theme_name", "display_name", "theme_id", "why_now", "signal_type"):
        seeds.extend(_split_terms(signal.get(key)))
    for key in ("concepts", "industries", "leader_pool"):
        seeds.extend(_split_terms(signal.get(key)))
    for detail in signal.get("evidence_details") or []:
        if isinstance(detail, dict):
            seeds.extend(_split_terms(detail.get("title") or detail.get("summary") or detail.get("name")))
    expanded = list(seeds)
    for seed in seeds:
        compact = seed.strip()
        if compact in _SYNONYMS:
            expanded.extend(_SYNONYMS[compact])
        for key, values in _SYNONYMS.items():
            if key in compact:
                expanded.extend(values)
    return _dedupe([_clean_term(term) for term in expanded if _clean_term(term)])


def _split_terms(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [str(item) for item in value.values() if str(item or "").strip()]
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            result.extend(_split_terms(item))
        return result
    text = str(value or "").strip()
    if not text:
        return []
    parts = re.split(r"[/+|,，、;；\s]+", text)
    result = [part.strip() for part in parts if len(part.strip()) >= 2]
    if 2 <= len(text) <= 16:
        result.append(text)
    return result


def _clean_term(value: str) -> str:
    return value.strip().strip("[]()（）【】「」:：")


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _matched_terms(text: str, terms: list[str]) -> list[str]:
    lowered = text.casefold()
    return [term for term in terms if term.casefold() in lowered]


def _extract_title(text: str) -> str:
    match = _TITLE_RE.search(text)
    if match:
        return _compact_text(match.group("title"), 80)
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return _compact_text(first_line, 80)


def _compact_text(text: str, max_chars: int) -> str:
    compact = _SPACE_RE.sub(" ", text.replace("**", "")).strip()
    if len(compact) <= max_chars:
        return compact
    return compact[: max(0, max_chars - 1)].rstrip() + "..."


def _relevance_score(matched: list[str], text: str, title: str) -> int:
    score = min(3, len(matched))
    title_lower = title.casefold()
    if any(term.casefold() in title_lower for term in matched):
        score += 1
    if len(text) <= 120:
        score += 1
    return score
