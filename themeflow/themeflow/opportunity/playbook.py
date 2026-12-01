from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from typing import Any, Callable


KNOWN_EVENT_TYPES = {
    "policy_change", "price_change", "capacity_change", "demand_change", "inventory_change",
    "order_contract", "guidance_change", "earnings_surprise", "approval_regulatory",
    "clinical_readout", "licensing_bd", "technology_breakthrough", "supply_disruption",
    "financing_balance_sheet", "competitor_action", "risk_incident",
}
ALLOWED_FREQUENCIES = {"realtime", "hourly", "daily", "weekly", "monthly", "quarterly", "event_driven", "earnings_period"}
FORBIDDEN_CONTROL_KEYS = {
    "opportunity_stage", "opportunitystage", "theme_state", "themestate", "buy", "emit_buy", "can_trigger_state", "signal_type", "priority",
}


@dataclass(slots=True)
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)


def load_playbook(path: Path | str) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("playbook must be a JSON object")
    return payload


def playbook_version_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def validate_playbook(
    payload: dict[str, Any],
    *,
    expected_industry_id: str | None = None,
    company_resolver: Callable[[str], bool] | None = None,
) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}
    if not isinstance(payload, dict):
        return ValidationResult(False, ["playbook must be an object"], [], {})
    required = [
        "industry_id", "name", "aliases", "exclusions", "keywords", "synonyms", "supply_chain", "drivers",
        "indicators", "event_taxonomy", "transmission_graph", "companies", "claim_templates", "invalidators",
        "sources", "support_paths", "counter_paths", "tracking_policy", "alert_policy",
    ]
    for key in required:
        if key not in payload:
            errors.append(f"missing required field: {key}")
    if errors:
        return ValidationResult(False, errors, warnings, counts)
    if not isinstance(payload["industry_id"], str) or not payload["industry_id"].strip():
        errors.append("industry_id must be non-empty")
    if expected_industry_id and payload["industry_id"] != expected_industry_id:
        errors.append("industry_id does not match system-derived industry_id")
    _validate_term_items(payload["keywords"], "keywords", errors, counts)
    _validate_term_items(payload["synonyms"], "synonyms", errors, counts, allow_empty=True)
    if not payload["drivers"]:
        errors.append("drivers must contain at least one driver")
    _validate_driver_items(payload["drivers"], errors)
    _validate_indicator_items(payload["indicators"], errors)
    _validate_event_taxonomy(payload["event_taxonomy"], errors)
    _validate_source_items(payload["sources"], errors, warnings)
    _validate_company_items(payload["companies"], errors, company_resolver)
    _validate_paths(payload, errors)
    _validate_control_keys(payload, errors)
    for key in ("keywords", "synonyms", "drivers", "indicators", "companies", "sources", "support_paths", "counter_paths"):
        counts[key] = len(payload.get(key) or [])
    return ValidationResult(not errors, errors, warnings, counts)


def _validate_term_items(items: Any, label: str, errors: list[str], counts: dict[str, int], allow_empty: bool = False) -> None:
    if not isinstance(items, list):
        errors.append(f"{label} must be an array")
        return
    if not items and not allow_empty:
        errors.append(f"{label} must contain at least one item")
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"{label}[{index}] must be an object")
            continue
        term = str(item.get("term") or "").strip()
        if not term:
            errors.append(f"{label}[{index}] term is required")
        if term.casefold() in seen:
            errors.append(f"duplicate keyword: {term}")
        seen.add(term.casefold())
        if not isinstance(item.get("confidence"), (int, float)):
            errors.append(f"{label}[{index}] confidence is required")
        if not str(item.get("discovery_reason") or "").strip():
            errors.append(f"{label}[{index}] discovery_reason is required")
    counts[label] = len(items)


def _validate_driver_items(items: Any, errors: list[str]) -> None:
    for index, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, dict) or not str(item.get("driver_id") or "").strip() or not str(item.get("name") or "").strip():
            errors.append(f"drivers[{index}] requires driver_id and name")
        if not isinstance(item.get("confidence"), (int, float)) or not str(item.get("discovery_reason") or "").strip():
            errors.append(f"drivers[{index}] requires confidence and discovery_reason")


def _validate_indicator_items(items: Any, errors: list[str]) -> None:
    for index, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, dict):
            errors.append(f"indicators[{index}] must be an object")
            continue
        if not str(item.get("indicator_id") or "").strip() or not str(item.get("name") or "").strip():
            errors.append(f"indicators[{index}] requires indicator_id and name")
        if item.get("frequency") not in ALLOWED_FREQUENCIES:
            errors.append(f"indicators[{index}] has invalid frequency")
        if not str(item.get("unit") or "").strip():
            errors.append(f"indicators[{index}] unit is required")
        if int(item.get("lag_days", -1)) < 0:
            errors.append(f"indicators[{index}] lag_days must be non-negative")
        if not isinstance(item.get("confidence"), (int, float)) or not str(item.get("discovery_reason") or "").strip():
            errors.append(f"indicators[{index}] requires confidence and discovery_reason")


def _validate_event_taxonomy(value: Any, errors: list[str]) -> None:
    if not isinstance(value, dict) or not value:
        errors.append("event_taxonomy must be non-empty")
        return
    for event_type in value:
        if event_type not in KNOWN_EVENT_TYPES:
            errors.append(f"unknown event type: {event_type}")


def _validate_source_items(items: Any, errors: list[str], warnings: list[str]) -> None:
    if not isinstance(items, list) or not items:
        errors.append("sources must contain at least one source")
        return
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"sources[{index}] must be an object")
            continue
        for key in ("source_id", "source_family", "source_type", "tier", "query_template", "frequency"):
            if not str(item.get(key) or "").strip():
                errors.append(f"sources[{index}] requires {key}")
        if item.get("tier") not in {"S", "A", "B", "C", "D"}:
            errors.append(f"sources[{index}] has invalid tier")
        if item.get("frequency") not in ALLOWED_FREQUENCIES:
            errors.append(f"sources[{index}] has invalid frequency")
        url = str(item.get("url") or "").strip()
        if url and urlparse(url).scheme not in {"http", "https"}:
            errors.append(f"sources[{index}] url must use http or https")
        if not url:
            warnings.append(f"sources[{index}] has no URL; runtime adapter must resolve source_id")


def _validate_company_items(items: Any, errors: list[str], resolver: Callable[[str], bool] | None) -> None:
    seen: set[str] = set()
    for index, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, dict):
            errors.append(f"companies[{index}] must be an object")
            continue
        code = str(item.get("code") or "").strip()
        if not re.fullmatch(r"\d{6}", code):
            errors.append(f"companies[{index}] code must be six digits")
        if code in seen:
            errors.append(f"duplicate company code: {code}")
        seen.add(code)
        if item.get("exposure") not in {"direct", "indirect", "thematic"}:
            errors.append(f"companies[{index}] exposure must be direct, indirect, or thematic")
        for key in ("name", "chain_stage", "discovery_reason"):
            if not str(item.get(key) or "").strip():
                errors.append(f"companies[{index}] requires {key}")
        if not isinstance(item.get("confidence"), (int, float)):
            errors.append(f"companies[{index}] confidence is required")
        if resolver and code and not resolver(code):
            errors.append(f"company code not found in resolver: {code}")


def _validate_paths(payload: dict[str, Any], errors: list[str]) -> None:
    for key, label in (("support_paths", "support"), ("counter_paths", "counter")):
        paths = payload.get(key)
        if not isinstance(paths, list) or not paths:
            errors.append(f"{label} paths must contain at least one path")
            continue
        for index, path in enumerate(paths):
            if not isinstance(path, dict) or not str(path.get("path_id") or "").strip() or len(path.get("nodes") or []) < 2:
                errors.append(f"{key}[{index}] must contain path_id and at least two nodes")


def _validate_control_keys(value: Any, errors: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in FORBIDDEN_CONTROL_KEYS:
                errors.append(f"forbidden control field from LLM: {key}")
            _validate_control_keys(item, errors)
    elif isinstance(value, list):
        for item in value:
            _validate_control_keys(item, errors)
