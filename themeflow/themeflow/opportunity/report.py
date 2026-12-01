from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from themeflow.core.archive import atomic_write_json
from themeflow.opportunity.models import EvidenceUnit, OpportunitySnapshot
from themeflow.opportunity.verification_queue import PendingVerification, VerificationStatus

MAX_REPORT_VERIFICATIONS = 25
_TERMINAL_VERIFICATION_STATUSES = {
    VerificationStatus.COMPLETED,
    VerificationStatus.FAILED,
    VerificationStatus.UNVERIFIED,
}


def build_opportunity_report(
    snapshot: OpportunitySnapshot,
    new_evidence: Iterable[EvidenceUnit],
    pending_verifications: Iterable[PendingVerification],
    playbook: dict[str, Any] | None = None,
    *,
    previous_snapshot: OpportunitySnapshot | None = None,
    data_gaps: Iterable[str] | None = None,
) -> dict[str, Any]:
    evidence = list(new_evidence)
    active_pending = [
        item
        for item in pending_verifications
        if getattr(item, "status", None) not in _TERMINAL_VERIFICATION_STATUSES
    ]
    active_pending.sort(
        key=lambda item: (
            item.due_at is None,
            str(item.due_at or ""),
            str(item.created_at or ""),
            str(item.verification_id or ""),
        )
    )
    pending = active_pending[:MAX_REPORT_VERIFICATIONS]
    playbook = playbook if isinstance(playbook, dict) else {}
    previous_evidence_ids = set(previous_snapshot.evidence_ids if previous_snapshot else [])
    new_evidence_ids = [item.evidence_id for item in evidence if item.evidence_id not in previous_evidence_ids]
    stage_change = None
    if previous_snapshot and previous_snapshot.opportunity_stage != snapshot.opportunity_stage:
        stage_change = {
            "from": previous_snapshot.opportunity_stage.value,
            "to": snapshot.opportunity_stage.value,
        }
    supporting = [item.to_dict() for item in evidence if item.direction.casefold() not in {"negative", "counter", "bearish", "refutation"}]
    counter = [item.to_dict() for item in evidence if item.direction.casefold() in {"negative", "counter", "bearish", "refutation"}]
    invalidators = _invalidators(playbook)
    gaps = [str(item) for item in (data_gaps or []) if str(item).strip()]
    why_now = _why_now(snapshot, stage_change, evidence, gaps)
    return {
        "report_version": "opportunity_report_v1",
        "industry_id": snapshot.industry_id,
        "as_of": snapshot.evaluation_as_of,
        "playbook_version": snapshot.config_version,
        "opportunity_stage": snapshot.opportunity_stage.value,
        "theme_state": snapshot.theme_state,
        "why_now": why_now,
        "delta": {
            "new_evidence_ids": new_evidence_ids,
            "supporting_count": len(supporting),
            "counter_count": len(counter),
            "stage_change": stage_change,
            "change_reason": snapshot.change_reason,
        },
        "supporting_evidence": supporting,
        "counter_evidence": counter,
        "next_verification": [item.to_dict() for item in pending],
        "next_verification_total": len(active_pending),
        "invalidators": invalidators,
        "data_gaps": gaps,
        "pending_verification_ids": list(snapshot.pending_verification_ids),
        "scores": dict(snapshot.scores),
    }


def render_opportunity_report(report: dict[str, Any]) -> str:
    delta = report.get("delta") or {}
    stage_change = delta.get("stage_change") or {}
    lines = [
        f"# 行业机会跟踪：{report.get('industry_id', '')}",
        "",
        f"- as_of: {report.get('as_of', '-')}",
        f"- OpportunityStage: {report.get('opportunity_stage', '-')}",
        f"- ThemeState: {report.get('theme_state', '-')}",
        f"- why_now: {report.get('why_now', '-')}",
        "",
        "## 增量变化",
        "",
        f"- 新增证据: {', '.join(delta.get('new_evidence_ids') or []) or '-'}",
        f"- 阶段变化: {stage_change.get('from', '-')} -> {stage_change.get('to', '-')}",
        f"- 原因: {delta.get('change_reason', '-')}",
        "",
        "## 支持证据",
        "",
    ]
    lines.extend(_evidence_lines(report.get("supporting_evidence") or []))
    lines.extend(["", "## 反证", ""])
    lines.extend(_evidence_lines(report.get("counter_evidence") or []))
    lines.extend(["", "## 下一验证", ""])
    pending = (report.get("next_verification") or [])[:MAX_REPORT_VERIFICATIONS]
    total_pending = int(report.get("next_verification_total") or len(report.get("next_verification") or []))
    if total_pending > len(pending):
        lines.append(f"- 活跃待验证总数: {total_pending}（仅展示前 {len(pending)} 条）")
    if pending:
        for item in pending:
            lines.append(f"- {item.get('verification_id', '-')}: {item.get('claim', '-')}；通过条件：{', '.join(item.get('pass_conditions') or []) or '-'}")
    else:
        lines.append("- -")
    lines.extend(["", "## 失效条件", ""])
    lines.extend([f"- {item}" for item in (report.get("invalidators") or [])] or ["- -"])
    lines.extend(["", "## 数据缺口", ""])
    lines.extend([f"- {item}" for item in (report.get("data_gaps") or [])] or ["- -"])
    return "\n".join(lines) + "\n"


def render_daily_opportunity_summary(reports: list[dict[str, Any]], *, day: str = "") -> str:
    if len(reports) == 1:
        return render_opportunity_report(reports[0])
    header = [
        f"# 行业机会跟踪总览 ({day or '-'})",
        "",
        f"- 追踪行业数: {len(reports)}",
        "",
        "| 行业ID | 阶段 (OpportunityStage) | 新增支持证据 | 新增反证 | 活跃待验证 | Why Now |",
        "| :--- | :--- | :---: | :---: | :---: | :--- |",
    ]
    for rep in reports:
        delta = rep.get("delta") or {}
        total_pending = int(rep.get("next_verification_total") or len(rep.get("next_verification") or []))
        header.append(
            f"| `{rep.get('industry_id', '-')}` | `{rep.get('opportunity_stage', '-')}` | "
            f"{int(delta.get('supporting_count') or 0)} | {int(delta.get('counter_count') or 0)} | "
            f"{total_pending} | {rep.get('why_now', '-')} |"
        )
    sections = [render_opportunity_report(rep).rstrip() for rep in reports]
    return "\n".join(header) + "\n\n---\n\n" + "\n\n---\n\n".join(sections) + "\n"


def write_opportunity_report(report: dict[str, Any], reports_root: Path | str, *, as_of: str | None = None) -> dict[str, Path]:
    root = Path(reports_root)
    timestamp = as_of or str(report.get("as_of") or "")
    day = _date_part(timestamp)
    directory = root / day
    directory.mkdir(parents=True, exist_ok=True)
    industry_id = str(report.get("industry_id") or "industry_unknown")
    json_path = directory / f"{industry_id}.json"
    markdown_path = directory / "report.md"
    industry_markdown_path = directory / f"{industry_id}.md"
    atomic_write_json(json_path, report)
    markdown = render_opportunity_report(report)
    industry_markdown_path.write_text(markdown, encoding="utf-8")
    all_reports: list[dict[str, Any]] = []
    for candidate in sorted(directory.glob("*.json")):
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("industry_id"):
            all_reports.append(payload)
    summary_markdown = render_daily_opportunity_summary(all_reports or [report], day=day)
    markdown_path.write_text(summary_markdown, encoding="utf-8")
    return {"json": json_path, "markdown": markdown_path, "industry_markdown": industry_markdown_path}


def _evidence_lines(items: list[dict[str, Any]]) -> list[str]:
    if not items:
        return ["- -"]
    return [
        f"- {item.get('evidence_id', '-')}: {item.get('source_id', '-')} / {item.get('source_tier', '-')} / {item.get('excerpt', '-') }"
        for item in items
    ]


def _invalidators(playbook: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for item in playbook.get("invalidators") or playbook.get("counter_paths") or []:
        value = item.get("condition") or item.get("name") or item.get("reason") if isinstance(item, dict) else item
        if str(value or "").strip():
            values.append(str(value).strip())
    return list(dict.fromkeys(values))


def _why_now(snapshot: OpportunitySnapshot, stage_change: dict[str, str] | None, evidence: list[EvidenceUnit], gaps: list[str]) -> str:
    if stage_change:
        return f"OpportunityStage由{stage_change['from']}变为{stage_change['to']}：{snapshot.change_reason}"
    if evidence:
        return f"新增{len(evidence)}条证据：{snapshot.change_reason}"
    if gaps:
        return f"数据源状态变化：{', '.join(gaps)}"
    return snapshot.change_reason or "暂无新增实质信息"


def _date_part(value: str) -> str:
    try:
        return datetime.fromisoformat(value).date().isoformat()
    except (TypeError, ValueError):
        return "unknown-date"
