from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from themeflow.effectiveness.engine import DriverEffectivenessEngine


def build_historical_backfill_report(
    candidates_path: Path | str,
    effectiveness_history_path: Path | str,
    source_report_paths: list[Path | str] | None,
    local_report_path: Path | str | None,
    start: str,
    end: str,
) -> dict[str, Any]:
    candidate_report = _read_json(candidates_path)
    candidates = list(candidate_report.get("candidates") or [])
    history, history_read_errors = _read_jsonl(effectiveness_history_path)
    source_reports = [_source_report(path) for path in source_report_paths or []]
    local_report = _read_json(local_report_path) if local_report_path else {}
    scored = [_score_candidate(candidate, history) for candidate in candidates]
    scored.sort(key=lambda item: (-float(item["tracking_score"]), -float(item["effective_score"]), -int(item.get("evidence_count") or 0), str(item["name"])))
    coverage = _coverage(candidate_report, source_reports, local_report, start, end)
    return {
        "summary": {
            "start": start,
            "end": end,
            "candidates_count": len(candidates),
            "history_rows_count": len(history),
            "history_read_errors_count": history_read_errors,
            "scored_candidates_count": len(scored),
            "local_events_count": int(local_report.get("events_count") or 0),
            "local_outcomes_count": int(local_report.get("outcomes_count") or 0),
            "top_tracking": [item["name"] for item in scored[:20]],
        },
        "coverage": coverage,
        "scored_candidates": scored,
    }


def render_historical_backfill_markdown(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    coverage = report.get("coverage") or {}
    lines = [
        "# ThemeFlow Historical Backfill Report",
        "",
        f"- Range: {summary.get('start', '')} to {summary.get('end', '')}",
        f"- Candidates scored: {summary.get('scored_candidates_count', 0)}",
        f"- Effectiveness rows: {summary.get('history_rows_count', 0)}",
        f"- Local events/outcomes: {summary.get('local_events_count', 0)} / {summary.get('local_outcomes_count', 0)}",
        f"- Candidate evidence date range: {coverage.get('candidate_date_min', '')} to {coverage.get('candidate_date_max', '')}",
        "",
        "## Coverage",
    ]
    for source in coverage.get("source_reports") or []:
        lines.append(
            f"- {Path(str(source.get('path') or '')).name}: {source.get('messages_count', 0)} messages, "
            f"{source.get('date_min', '')} to {source.get('date_max', '')}, status={source.get('status', '')}"
        )
    if coverage.get("gaps"):
        lines.append("")
        lines.append("## Gaps")
        for gap in coverage["gaps"]:
            lines.append(f"- {gap}")
    lines.append("")
    lines.append("## Top Candidates")
    lines.append("| Rank | Theme | Priority | Tracking | Effective | Hit Rate | Samples | Waves | First | Last | Best Horizon |")
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|---|---|---|")
    for index, item in enumerate(report.get("scored_candidates") or [], start=1):
        if index > 30:
            break
        lines.append(
            f"| {index} | {item.get('name', '')} | {item.get('tracking_priority', '')} | "
            f"{float(item.get('tracking_score') or 0):.3f} | {float(item.get('effective_score') or 0):.3f} | "
            f"{float(item.get('historical_hit_rate') or 0):.3f} | {int(item.get('evidence_count') or 0)} | "
            f"{int(item.get('wave_count') or 0)} | {item.get('first_seen', '')} | {item.get('last_seen', '')} | {item.get('best_horizon', '')} |"
        )
    return "\n".join(lines) + "\n"


def _score_candidate(candidate: dict[str, Any], history: list[dict[str, Any]]) -> dict[str, Any]:
    current = {
        "theme_name": str(candidate.get("name") or ""),
        "event_type": _dominant_event_type(candidate),
        "concepts": _candidate_concepts(candidate),
    }
    effectiveness = DriverEffectivenessEngine().score_driver(current, history)
    tracking_score = _tracking_score(candidate, effectiveness)
    result = dict(candidate)
    result.update(effectiveness)
    result["effective_score"] = float(effectiveness.get("effective_score") or 0.0)
    result["tracking_score"] = tracking_score
    result["tracking_priority"] = _tracking_priority(tracking_score)
    result["dominant_event_type"] = current["event_type"]
    return result


def _dominant_event_type(candidate: dict[str, Any]) -> str:
    hits = candidate.get("driver_hits") or {}
    price_hits = sum(int(hits.get(term) or 0) for term in ("涨价", "提价", "调价"))
    demand_hits = sum(int(hits.get(term) or 0) for term in ("订单", "需求", "中标"))
    policy_hits = int(hits.get("政策") or 0)
    if price_hits and price_hits >= max(3, demand_hits * 0.25):
        return "price_up"
    if demand_hits:
        return "demand_expansion"
    if policy_hits:
        return "policy"
    return "message_event"


def _candidate_concepts(candidate: dict[str, Any]) -> list[str]:
    values = [str(candidate.get("name") or "")]
    values.extend(str(item) for item in candidate.get("aliases") or [])
    values.extend(str(item) for item in (candidate.get("aliases_hit") or {}).keys())
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = value.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _tracking_score(candidate: dict[str, Any], effectiveness: dict[str, Any]) -> float:
    evidence_count = int(candidate.get("evidence_count") or 0)
    unique_days = int(candidate.get("unique_days") or 0)
    driver_hits = sum(int(value or 0) for value in (candidate.get("driver_hits") or {}).values())
    driver_density = driver_hits / max(1, evidence_count)
    score = (
        float(effectiveness.get("effective_score") or 0.0) * 0.45
        + float(candidate.get("resurgence_score") or 0.0) * 0.20
        + min(1.0, evidence_count / 3000.0) * 0.15
        + min(1.0, unique_days / 90.0) * 0.10
        + min(1.0, driver_density) * 0.10
    )
    return round(min(1.0, score), 4)


def _tracking_priority(score: float) -> str:
    if score >= 0.70:
        return "P0"
    if score >= 0.55:
        return "P1"
    if score >= 0.40:
        return "P2"
    return "WATCH"


def _coverage(
    candidate_report: dict[str, Any],
    source_reports: list[dict[str, Any]],
    local_report: dict[str, Any],
    start: str,
    end: str,
) -> dict[str, Any]:
    candidate_summary = candidate_report.get("summary") or {}
    gaps: list[str] = []
    candidate_min = str(candidate_summary.get("date_min") or "")
    if candidate_min and start and candidate_min > start:
        gaps.append(f"candidate evidence starts at {candidate_min}; {start} to {candidate_min} has no usable candidate evidence in current sources")
    source_mins = [str(item.get("date_min") or "") for item in source_reports if item.get("date_min")]
    if source_mins:
        source_min = min(source_mins)
        if start and source_min > start:
            gaps.append(f"message source earliest retrievable date is {source_min}; earlier history needs another source")
    for source in source_reports:
        if source.get("status") in {"partial", "error"}:
            gaps.append(f"{Path(str(source.get('path') or '')).name} status is {source.get('status')} with {source.get('error_count', 0)} errors")
        if int(source.get("messages_count") or 0) == 0:
            gaps.append(f"{Path(str(source.get('path') or '')).name} returned 0 messages for its requested range")
    return {
        "candidate_date_min": candidate_min,
        "candidate_date_max": str(candidate_summary.get("date_max") or ""),
        "source_reports": source_reports,
        "local_backfill": local_report,
        "gaps": gaps,
        "requested_start": start,
        "requested_end": end,
    }


def _source_report(path: Path | str) -> dict[str, Any]:
    payload = _read_json(path)
    payload["path"] = str(path)
    return payload


def _read_json(path: Path | str | None) -> dict[str, Any]:
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        return {}
    return json.loads(source.read_text(encoding="utf-8-sig"))


def _read_jsonl(path: Path | str) -> tuple[list[dict[str, Any]], int]:
    source = Path(path)
    if not source.exists():
        return [], 0
    rows: list[dict[str, Any]] = []
    errors = 0
    with source.open("rb") as handle:
        for raw_line in handle:
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError:
                errors += 1
                continue
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                errors += 1
                continue
    return rows, errors
