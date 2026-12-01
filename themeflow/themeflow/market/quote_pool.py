from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from themeflow.market.sector_map import SectorMap


ACTIVE_STATE_PRIORITY = {
    "resurrection": 0,
    "ignition": 1,
    "acceleration": 2,
    "main_wave": 3,
    "watching": 4,
    "seedling": 5,
    "dormant": 6,
    "divergence": 7,
    "crowded": 8,
    "fading": 9,
}


def build_quote_code_plan(
    state_root: Path | str | None = None,
    input_summary: Path | str | None = None,
    market_root: Path | str | None = None,
    max_codes: int = 800,
) -> dict[str, Any]:
    collector = _CodeCollector(max_codes=max_codes)
    if state_root:
        _add_state_codes(collector, Path(state_root))
    if input_summary:
        summary = json.loads(Path(input_summary).read_text(encoding="utf-8-sig"))
        sector_map = SectorMap.from_market_root(market_root) if market_root else None
        _add_summary_codes(collector, summary, sector_map)
    return collector.plan()


def _add_state_codes(collector: "_CodeCollector", state_root: Path) -> None:
    path = state_root / "themes_current.json"
    if not path.exists():
        return
    current = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = [row for row in current.values() if isinstance(row, dict)]
    rows.sort(key=lambda row: (ACTIVE_STATE_PRIORITY.get(str(row.get("state") or ""), 99), str(row.get("last_seen_at") or "")), reverse=False)
    for row in rows:
        weights = {
            "leader_pool": 100_000.0,
            "core_pool": 90_000.0,
            "watch_pool": 80_000.0,
            "beneficiary_pool": 70_000.0,
        }
        for field, weight in weights.items():
            collector.add_many(row.get(field) or [], f"state.{field}", weight=weight)


def _add_summary_codes(collector: "_CodeCollector", summary: dict[str, Any], sector_map: SectorMap | None) -> None:
    for item in _summary_items(summary):
        item_weight = _item_weight(item)
        direct_weights = {
            "leader_pool": 50_000.0,
            "core_pool": 40_000.0,
            "watch_pool": 30_000.0,
            "beneficiary_pool": 20_000.0,
            "codes": 15_000.0,
            "stock_codes": 15_000.0,
            "symbols": 15_000.0,
        }
        for field, base_weight in direct_weights.items():
            collector.add_many(item.get(field) or [], f"summary.{field}", weight=base_weight + item_weight)
        if sector_map:
            for concept in item.get("concepts") or []:
                collector.add_many(sector_map.codes_for(str(concept)), "summary.concepts", weight=1_000.0 + item_weight)
            for industry in item.get("industries") or []:
                collector.add_many(sector_map.codes_for(str(industry)), "summary.industries", weight=700.0 + item_weight)


def _summary_items(summary: dict[str, Any]) -> list[dict[str, Any]]:
    actionable = summary.get("actionable_storylines") or []
    if actionable:
        return [item for item in actionable if isinstance(item, dict)]
    return [item for item in summary.get("themes") or [] if isinstance(item, dict)]


def _item_weight(item: dict[str, Any]) -> float:
    candidates = [
        item.get("events_count"),
        item.get("catalyst_count"),
        len(item.get("event_ids") or []),
        item.get("attention_score"),
        item.get("resurrection_score"),
    ]
    best = 0.0
    for value in candidates:
        try:
            best = max(best, float(value or 0.0))
        except (TypeError, ValueError):
            continue
    return min(best, 10_000.0)


class _CodeCollector:
    def __init__(self, max_codes: int) -> None:
        self.max_codes = max(0, int(max_codes))
        self.codes: list[str] = []
        self.seen: set[str] = set()
        self.scores: dict[str, float] = {}
        self.order: dict[str, int] = {}
        self.source_counts: dict[str, int] = {}
        self.raw_candidates_count = 0

    def add_many(self, values: list[Any], source: str, weight: float = 1.0) -> None:
        for value in values:
            self.add(value, source, weight=weight)

    def add(self, value: Any, source: str, weight: float = 1.0) -> None:
        code = _normalize_code(value)
        if not code:
            return
        self.raw_candidates_count += 1
        self.source_counts[source] = self.source_counts.get(source, 0) + 1
        self.scores[code] = self.scores.get(code, 0.0) + float(weight)
        if code in self.seen:
            return
        self.seen.add(code)
        self.order[code] = len(self.codes)
        self.codes.append(code)

    def plan(self) -> dict[str, Any]:
        ranked = sorted(self.codes, key=lambda code: (-self.scores.get(code, 0.0), self.order.get(code, 0), code))
        codes = ranked if self.max_codes == 0 else ranked[: self.max_codes]
        return {
            "codes": codes,
            "codes_count": len(codes),
            "raw_candidates_count": self.raw_candidates_count,
            "deduped_codes_count": len(self.codes),
            "max_codes": self.max_codes,
            "truncated": len(self.codes) > len(codes),
            "source_counts": dict(sorted(self.source_counts.items())),
            "top_scores": [{"code": code, "score": round(self.scores.get(code, 0.0), 6)} for code in codes[:20]],
        }


def _normalize_code(value: Any) -> str:
    return normalize_security_code(value)


def normalize_security_code(value: Any) -> str:
    text = str(value).strip()
    if "." in text:
        text = text.split(".")[-1] if text.lower().startswith(("sh.", "sz.")) else text.split(".")[0]
    if text.isdigit() and len(text) < 6:
        text = text.zfill(6)
    return text if len(text) == 6 and text.isdigit() else ""
