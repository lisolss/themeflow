from __future__ import annotations

from typing import Any


VALID_SIGNAL_EXECUTION_MODES = {"full_auto", "hybrid_review", "manual_gate"}
VALID_PARAMETER_APPLY_MODES = {"review_required", "auto_if_pass_guard"}


def resolve_control_mode(config: dict[str, Any] | None) -> dict[str, Any]:
    config = config if isinstance(config, dict) else {}
    control = config.get("control_mode") if isinstance(config.get("control_mode"), dict) else {}
    raw_mode = str(control.get("signal_execution") or "full_auto").strip()
    signal_execution = raw_mode if raw_mode in VALID_SIGNAL_EXECUTION_MODES else "full_auto"
    review_required = _review_required_for(control, signal_execution)
    raw_parameter_apply = str(control.get("parameter_apply") or "review_required").strip()
    parameter_apply = raw_parameter_apply if raw_parameter_apply in VALID_PARAMETER_APPLY_MODES else "review_required"
    return {
        "signal_execution": signal_execution,
        "human_review_default": signal_execution == "manual_gate",
        "review_required_for": review_required,
        "manual_override_enabled": bool(control.get("manual_override_enabled", True)),
        "parameter_apply": parameter_apply,
        "llm_can_trigger_state": False,
    }


def _review_required_for(control: dict[str, Any], signal_execution: str) -> list[str]:
    values = control.get("review_required_for")
    if signal_execution == "full_auto":
        return []
    if isinstance(values, list):
        return _clean_priorities(values)
    if signal_execution == "manual_gate":
        return ["P0", "P1"]
    return []


def _clean_priorities(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip().upper()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result
