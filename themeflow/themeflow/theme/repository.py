from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from themeflow.schemas import Theme, ThemeState


class ThemeRepository:
    def __init__(self) -> None:
        self._themes: dict[str, Theme] = {}
        self._fingerprint_index: dict[str, str] = {}

    def upsert_from_event(self, event: dict[str, Any]) -> Theme:
        fingerprint = self._fingerprint(event)
        theme_id = self._fingerprint_index.get(fingerprint)
        aliases = self._aliases(event)
        name = self._name(event, aliases)
        if theme_id and theme_id in self._themes:
            theme = self._themes[theme_id]
            for alias in aliases:
                if alias not in theme.aliases:
                    theme.aliases.append(alias)
            theme.last_catalyst_at = datetime.now(timezone.utc)
            return theme
        theme_id = "theme_" + hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:12]
        theme = Theme(
            theme_id=theme_id,
            name=name,
            aliases=aliases,
            theme_type=str(event.get("event_type") or "unknown"),
            state=ThemeState.SEEDLING,
            state_since=datetime.now(timezone.utc),
            last_catalyst_at=datetime.now(timezone.utc),
        )
        self._themes[theme_id] = theme
        self._fingerprint_index[fingerprint] = theme_id
        return theme

    def list_themes(self) -> list[Theme]:
        return list(self._themes.values())

    @staticmethod
    def _aliases(event: dict[str, Any]) -> list[str]:
        aliases: list[str] = []
        for key in ("affected_concepts", "affected_industries", "keywords"):
            for item in event.get(key) or []:
                text = str(item).strip()
                if text and text not in aliases:
                    aliases.append(text)
        return aliases

    @staticmethod
    def _name(event: dict[str, Any], aliases: list[str]) -> str:
        if aliases:
            if "涨价" in aliases or "提价" in aliases:
                return f"{aliases[0]}涨价"
            return aliases[0]
        subject = str(event.get("subject") or "未命名题材").strip()
        return subject[:30] or "未命名题材"

    @staticmethod
    def _fingerprint(event: dict[str, Any]) -> str:
        concepts = sorted(str(x) for x in event.get("affected_concepts") or [])
        industries = sorted(str(x) for x in event.get("affected_industries") or [])
        raw_terms = [str(x).lower() for x in event.get("keywords") or []]
        key_terms: list[str] = []
        if any(term in {"涨价", "提价", "涨价潮", "调价"} for term in raw_terms):
            key_terms.append("price_up")
        if any(term in {"降价", "跌价"} for term in raw_terms):
            key_terms.append("price_down")
        if any(term in {"ai", "人工智能", "物理ai"} for term in raw_terms):
            key_terms.append("ai")
        if any(term == "mlcc" for term in raw_terms):
            key_terms.append("mlcc")
        basis = "|".join(concepts[:3] + industries[:2] + sorted(key_terms[:3]))
        return basis or str(event.get("subject") or event.get("event_id") or "unknown")

