from __future__ import annotations

from dataclasses import dataclass, field

from themeflow.market.sector_map import SectorMap


@dataclass(slots=True)
class ThemePool:
    core_pool: list[str] = field(default_factory=list)
    watch_pool: list[str] = field(default_factory=list)
    pool_reasons: dict[str, list[str]] = field(default_factory=dict)


class PoolBuilder:
    def __init__(self, sector_map: SectorMap):
        self.sector_map = sector_map

    def build(
        self,
        theme_name: str,
        concepts: list[str],
        industries: list[str],
        llm_candidates: list[str],
        rs_scores: dict[str, float],
    ) -> ThemePool:
        reasons: dict[str, list[str]] = {}
        concept_codes: set[str] = set()
        industry_codes: set[str] = set()
        for concept in concepts:
            for code in self.sector_map.codes_for(concept):
                concept_codes.add(code)
                reasons.setdefault(code, []).append("concept_map")
        for industry in industries:
            for code in self.sector_map.codes_for(industry):
                industry_codes.add(code)
                reasons.setdefault(code, []).append("industry_map")
        for code in llm_candidates:
            reasons.setdefault(code, []).append("llm_candidate")
        for code, score in rs_scores.items():
            if score > 0 and code in reasons:
                reasons[code].append("rs_confirmed")
        core = sorted([code for code in concept_codes if rs_scores.get(code, 0.0) >= 0.0])
        watch_candidates = set(reasons) - set(core)
        watch = sorted([code for code in watch_candidates if rs_scores.get(code, 0.0) >= 0.0 or code in llm_candidates])
        return ThemePool(core_pool=core, watch_pool=watch, pool_reasons={code: reasons[code] for code in sorted(reasons)})
