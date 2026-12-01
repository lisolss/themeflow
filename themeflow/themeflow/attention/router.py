from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from themeflow.schemas import AttentionSnapshot


ATTENTION_POSITIVE_TREND_MIN = 0.05


class MarketAttentionRouter:
    def build_snapshot(self, theme_metrics: list[dict]) -> AttentionSnapshot:
        base_scored: list[tuple[float, dict]] = []
        for item in theme_metrics:
            base_score = (
                float(item.get("turnover") or 0)
                + float(item.get("limit_ups") or 0) * 10
                + float(item.get("leaders") or 0) * 5
                + max(0.0, float(item.get("leader_rs") or 0.0)) * 100
                + max(0.0, float(item.get("breadth") or 0.0)) * 20
            )
            base_scored.append((base_score, item))
        reference_score = max((score for score, _ in base_scored), default=0.0)
        reference_score = max(reference_score, 100.0)
        scored = []
        for base_score, item in base_scored:
            intraday_strength = self._intraday_attention_strength(item)
            enriched = dict(item)
            enriched["intraday_attention_strength"] = intraday_strength
            score = base_score + reference_score * intraday_strength * 1.35
            scored.append((score, enriched))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        total = sum(score for score, _ in scored) or 1.0
        top_score = scored[0][0] if scored else 0.0
        leading = [scored[0][1].get("name", "")] if scored and top_score > 0 else []
        state = "vacuum"
        if top_score / total >= 0.6:
            state = "concentrated"
        elif len([s for s, _ in scored if s > 0]) >= 3:
            state = "rotating"
        blocked = [
            item.get("name", "")
            for score, item in scored[1:]
            if self._is_blocked(score, item, top_score)
        ]
        distribution = {item.get("name", ""): score / total for score, item in scored}
        score_by_name = {str(item.get("name") or ""): score for score, item in scored}
        released = []
        for score, item in scored:
            name = str(item.get("name") or "")
            blocker = str(item.get("previous_blocker_theme") or "")
            if not name:
                continue
            if blocker and score >= score_by_name.get(blocker, 0.0) * 1.2:
                released.append(name)
            elif name in leading:
                released.append(name)
        rank = [
            {
                "rank": index + 1,
                "name": str(item.get("name") or ""),
                "theme_id": str(item.get("theme_id") or ""),
                "score": round(score, 6),
                "share": round(score / total, 6),
                "intraday_attention_strength": round(float(item.get("intraday_attention_strength") or 0.0), 6),
                **self._trend_fields(item),
                **({"intraday_metrics": item.get("intraday_metrics")} if isinstance(item.get("intraday_metrics"), dict) and item.get("intraday_metrics") else {}),
            }
            for index, (score, item) in enumerate(scored)
        ]
        return AttentionSnapshot(
            snapshot_id=f"att_{uuid4().hex}",
            timestamp=datetime.now(timezone.utc),
            market_attention_state=state,
            leading_themes=[name for name in leading if name],
            blocked_themes=[name for name in blocked if name],
            released_themes=list(dict.fromkeys(released)),
            vacuum_score=1.0 if state == "vacuum" else 0.0,
            risk_appetite=0.5,
            theme_capital_distribution=distribution,
            strongest_theme=leading[0] if leading else "",
            theme_rank=rank,
        )

    def _intraday_attention_strength(self, item: dict) -> float:
        intraday = item.get("intraday_metrics")
        if not isinstance(intraday, dict) or not intraday.get("available"):
            return 0.0
        leader = min(1.0, max(0.0, _safe_float(intraday.get("leader_change_pct"))) / 0.10)
        average = min(1.0, max(0.0, _safe_float(intraday.get("avg_change_pct"))) / 0.05)
        breadth = min(1.0, max(0.0, _safe_float(intraday.get("confirmed_breadth"))) / 0.35)
        capital = min(1.0, max(0.0, _safe_float(intraday.get("capital_intensity"))))
        positive = min(1.0, max(0.0, _safe_float(intraday.get("positive_ratio"))))
        confirmed = min(1.0, max(0.0, _safe_float(intraday.get("confirmed_count"))) / 10.0)
        coverage = min(1.0, max(0.0, _safe_float(intraday.get("quote_coverage"))) / 0.60)
        strength = leader * 0.25 + average * 0.20 + breadth * 0.20 + capital * 0.20 + positive * 0.10 + confirmed * 0.05
        return min(1.0, strength * coverage)
    def _is_blocked(self, score: float, item: dict, top_score: float) -> bool:
        if top_score <= 0 or score >= top_score * 0.25:
            return False
        return not self._has_positive_attention_trend(item)

    def _has_positive_attention_trend(self, item: dict) -> bool:
        for key in ("capital_share_trend_5d", "score_growth_5d", "share_growth_5d"):
            if _safe_float(item.get(key)) >= ATTENTION_POSITIVE_TREND_MIN:
                return True
        intraday = item.get("intraday_metrics")
        if isinstance(intraday, dict):
            for key in ("capital_share_trend_5d", "score_growth_5d", "share_growth_5d"):
                if _safe_float(intraday.get(key)) >= ATTENTION_POSITIVE_TREND_MIN:
                    return True
        return False

    def _trend_fields(self, item: dict) -> dict:
        fields: dict[str, float] = {}
        for key in ("capital_share_trend_5d", "score_growth_5d", "share_growth_5d"):
            if key in item:
                fields[key] = round(_safe_float(item.get(key)), 6)
        return fields


def _safe_float(value) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
