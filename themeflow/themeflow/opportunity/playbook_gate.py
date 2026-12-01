from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from themeflow.opportunity.playbook import ValidationResult, validate_playbook


@dataclass(slots=True)
class GateResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)


def validate_draft_payload(
    payload: dict[str, Any],
    *,
    input_industry_name: str,
    expected_industry_id: str | None = None,
    company_resolver: Callable[[str], bool] | None = None,
) -> GateResult:
    result: ValidationResult = validate_playbook(payload, expected_industry_id=expected_industry_id, company_resolver=company_resolver)
    errors = list(result.errors)
    warnings = list(result.warnings)
    if str(payload.get("name") or "").strip() and input_industry_name.strip() not in {str(payload.get("name")).strip(), *[str(item).strip() for item in payload.get("aliases") or []]}:
        warnings.append("LLM canonical name differs from input industry name")
    terms = [str(item.get("term") or "").strip() for item in payload.get("keywords") or [] if isinstance(item, dict)]
    if any(len(term) <= 1 for term in terms) and not payload.get("exclusions"):
        errors.append("ambiguous keyword requires exclusions")
    return GateResult(not errors, errors, warnings, result.counts)
