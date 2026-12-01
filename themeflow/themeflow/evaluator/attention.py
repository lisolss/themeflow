from __future__ import annotations

from themeflow.attention.router import MarketAttentionRouter
from themeflow.rotation.radar import find_rotation_candidates
from themeflow.schemas import AttentionSnapshot, Evidence, Theme


def build_attention_snapshot(themes: list[Theme], evidence_by_theme: dict[str, list[Evidence]]) -> AttentionSnapshot:
    metrics_by_name: dict[str, dict] = {}
    seen_leaders_by_name: dict[str, set[str]] = {}
    seen_score_codes_by_name: dict[str, dict[str, dict]] = {}
    unkeyed_scores_by_name: dict[str, list[dict]] = {}
    for theme in themes:
        evidence = evidence_by_theme.get(theme.theme_id, [])
        scores = _leader_scores(evidence)
        metric = metrics_by_name.setdefault(
            theme.name,
            {
                "name": theme.name,
                "leaders": 0,
                "turnover": 0.0,
                "limit_ups": 0,
                "leader_return": 0.0,
                "leader_rs": 0.0,
                "breadth": 0.0,
                "breadth_delta": 0.0,
                "amount_confirmation": 0.0,
                "intraday_metrics": {},
                "scores": [],
            },
        )
        seen_leaders = seen_leaders_by_name.setdefault(theme.name, set())
        for code in theme.leader_pool:
            code_str = str(code).strip()
            if code_str:
                seen_leaders.add(code_str)
        score_map = seen_score_codes_by_name.setdefault(theme.name, {})
        unkeyed = unkeyed_scores_by_name.setdefault(theme.name, [])
        for item in scores:
            code_str = str(item.get("code") or "").strip()
            if code_str:
                prev = score_map.get(code_str)
                if prev is None or float(item.get("amount") or 0.0) >= float(prev.get("amount") or 0.0):
                    score_map[code_str] = item
            else:
                unkeyed.append(item)
        deduped_scores = sorted(
            list(score_map.values()) + unkeyed,
            key=lambda row: (float(row.get("rs") or 0.0), float(row.get("amount") or 0.0)),
            reverse=True,
        )[:5]
        metric["leaders"] = min(len(seen_leaders), 5) if seen_leaders else len(deduped_scores)
        metric["turnover"] = sum(float(item.get("amount") or 0.0) for item in deduped_scores)
        metric["limit_ups"] = sum(1 for item in deduped_scores if float(item.get("return") or 0.0) >= 0.095)
        metric["scores"] = deduped_scores
        if deduped_scores:
            returns = [float(item.get("return") or 0.0) for item in deduped_scores]
            metric["leader_return"] = max([float(metric.get("leader_return") or 0.0)] + returns, key=abs)
            metric["leader_rs"] = max([float(metric.get("leader_rs") or 0.0)] + [float(item.get("rs") or 0.0) for item in deduped_scores])
            metric["amount_confirmation"] = max(
                float(metric.get("amount_confirmation") or 0.0),
                min(1.0, max(float(item.get("amount") or 0.0) for item in deduped_scores) / 1_000_000_000.0),
            )
        breadth = _evidence_number(evidence, "breadth", "breadth")
        breadth_delta_value = _evidence_number(evidence, "breadth_delta", "breadth_delta")
        breadth_from_delta = _evidence_number(evidence, "breadth_delta", "breadth")
        metric["breadth"] = max(float(metric.get("breadth") or 0.0), breadth, breadth_from_delta)
        if breadth_delta_value:
            metric["breadth_delta"] = breadth_delta_value
        intraday_metrics = _intraday_metrics(evidence)
        if intraday_metrics.get("available"):
            metric["intraday_metrics"] = _merge_intraday_metrics(metric.get("intraday_metrics") or {}, intraday_metrics)
    metrics = list(metrics_by_name.values())
    snapshot = MarketAttentionRouter().build_snapshot(metrics)
    blocked = set(snapshot.blocked_themes)
    snapshot.blocked_themes = list(dict.fromkeys(snapshot.blocked_themes))
    released = list(snapshot.released_themes)
    released.extend(name for name in metrics_by_name if name not in blocked)
    snapshot.released_themes = list(dict.fromkeys(released))
    score_by_name = {str(row.get("name") or ""): float(row.get("score") or 0.0) for row in snapshot.theme_rank}
    metrics_for_rotation = []
    for metric in metrics:
        enriched = dict(metric)
        enriched["score"] = score_by_name.get(str(metric.get("name") or ""), 0.0)
        metrics_for_rotation.append(enriched)
    snapshot.rotation_candidate_details = find_rotation_candidates(metrics_for_rotation, snapshot.blocked_themes)
    snapshot.rotation_candidates = [str(item.get("name") or "") for item in snapshot.rotation_candidate_details if item.get("name")]
    return snapshot


def _leader_scores(evidence: list[Evidence]) -> list[dict]:
    for item in evidence:
        if item.evidence_type == "leader" and isinstance(item.value, dict):
            scores = item.value.get("scores") or []
            return [score for score in scores if isinstance(score, dict)]
    return []


def _intraday_metrics(evidence: list[Evidence]) -> dict:
    for item in evidence:
        if item.evidence_type != "intraday_capital" or not isinstance(item.value, dict):
            continue
        scores = [score for score in item.value.get("scores") or [] if isinstance(score, dict)]
        change_values = [float(score.get("change_pct") or 0.0) for score in scores]
        sample_size = int(item.value.get("sample_size") or len(scores))
        confirmed_count = int(item.value.get("confirmed_count") or len(scores))
        positive_count = int(item.value.get("positive_count") or len([value for value in change_values if value > 0]))
        positive_ratio = float(item.value.get("positive_ratio") or 0.0)
        if positive_ratio <= 0.0 and sample_size > 0:
            positive_ratio = positive_count / sample_size
        avg_change_pct = float(item.value.get("avg_change_pct") or 0.0)
        if avg_change_pct == 0.0 and change_values:
            avg_change_pct = sum(change_values) / len(change_values)
        return {
            "available": True,
            "confirmed_breadth": round(float(item.value.get("breadth") or 0.0), 6),
            "capital_intensity": round(float(item.value.get("capital_intensity") or 0.0), 6),
            "leader_change_pct": round(max(change_values) if change_values else 0.0, 6),
            "positive_ratio": round(positive_ratio, 6),
            "avg_change_pct": round(avg_change_pct, 6),
            "sample_size": sample_size,
            "confirmed_count": confirmed_count,
            "quote_coverage": round(float(item.value.get("quote_coverage") or 1.0), 6),
        }
    return {}


def _merge_intraday_metrics(current: dict, incoming: dict) -> dict:
    if not current:
        return dict(incoming)
    merged = dict(current)
    merged["available"] = True
    merged["confirmed_breadth"] = max(float(current.get("confirmed_breadth") or 0.0), float(incoming.get("confirmed_breadth") or 0.0))
    merged["capital_intensity"] = max(float(current.get("capital_intensity") or 0.0), float(incoming.get("capital_intensity") or 0.0))
    merged["leader_change_pct"] = max(float(current.get("leader_change_pct") or 0.0), float(incoming.get("leader_change_pct") or 0.0))
    merged["positive_ratio"] = max(float(current.get("positive_ratio") or 0.0), float(incoming.get("positive_ratio") or 0.0))
    merged["avg_change_pct"] = max(float(current.get("avg_change_pct") or 0.0), float(incoming.get("avg_change_pct") or 0.0))
    merged["sample_size"] = max(int(current.get("sample_size") or 0), int(incoming.get("sample_size") or 0))
    merged["confirmed_count"] = max(int(current.get("confirmed_count") or 0), int(incoming.get("confirmed_count") or 0))
    merged["quote_coverage"] = max(float(current.get("quote_coverage") or 0.0), float(incoming.get("quote_coverage") or 0.0))
    return merged


def _evidence_number(evidence: list[Evidence], evidence_type: str, key: str) -> float:
    for item in evidence:
        if item.evidence_type == evidence_type and isinstance(item.value, dict):
            return float(item.value.get(key) or 0.0)
    return 0.0
