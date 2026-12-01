from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Storyline:
    storyline_id: str
    storyline_key: str
    event_ids: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


class StorylineClusterer:
    def cluster(self, events: list[dict[str, Any]]) -> list[Storyline]:
        by_key: dict[str, Storyline] = {}
        for event in events:
            key = self.storyline_key(event)
            if key not in by_key:
                digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
                by_key[key] = Storyline(storyline_id=f"story_{digest}", storyline_key=key)
            by_key[key].events.append(event)
            by_key[key].event_ids.append(str(event.get("event_id") or ""))
        return list(by_key.values())

    def storyline_key(self, event: dict[str, Any]) -> str:
        concepts = sorted(str(x) for x in event.get("affected_concepts") or [])[:3]
        industries = sorted(str(x) for x in event.get("affected_industries") or [])[:2]
        direction = str(event.get("direction_hint") or "neutral")
        terms = self._terms(event.get("keywords") or [])
        if not concepts and not industries and not terms:
            terms = self._keyword_anchors(event.get("keywords") or [])
        return "|".join(concepts + industries + terms + [direction])

    @staticmethod
    def _terms(keywords: list[Any]) -> list[str]:
        raw = {str(x).lower() for x in keywords}
        terms: list[str] = []
        if raw & {"涨价", "提价", "调价", "涨价潮"}:
            terms.append("price_up")
        if raw & {"降价", "跌价"}:
            terms.append("price_down")
        if raw & {"mlcc"}:
            terms.append("mlcc")
        if raw & {"ai", "人工智能", "物理ai"}:
            terms.append("ai")
        if raw & {"机器人", "人形机器人", "人形机器"}:
            terms.append("robotics")
        return sorted(terms)

    @staticmethod
    def _keyword_anchors(keywords: list[Any]) -> list[str]:
        stopwords = {
            "stock",
            "market",
            "company",
            "news",
            "update",
            "概念",
            "板块",
            "股票",
            "市场",
            "公司",
            "美国",
            "中国",
            "a股",
        }
        anchors: list[str] = []
        seen: set[str] = set()
        for item in keywords:
            text = str(item).strip().lower()
            if not text or text in stopwords or text in seen:
                continue
            seen.add(text)
            anchors.append(text)
            if len(anchors) >= 2:
                break
        return anchors or ["unmapped"]
