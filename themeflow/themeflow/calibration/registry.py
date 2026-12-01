from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from themeflow.core.archive import atomic_write_json
from themeflow.second_wave.decision import active_second_wave_profile_quality_flags


def propose_parameter_version(registry_root: Path | str, recommendation: dict) -> dict:
    root = Path(registry_root)
    version_id = "params_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:8]
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
        "action": recommendation.get("action"),
        "requires_human_approval": bool(recommendation.get("requires_human_approval", True)),
        "reasons": list(recommendation.get("reasons") or []),
        "proposed_parameters": dict(recommendation.get("proposed_parameters") or {}),
        "metrics": dict(recommendation.get("metrics") or {}),
        "source_backtest_run_id": recommendation.get("source_backtest_run_id", ""),
        "profile_name": recommendation.get("profile_name", ""),
        "adaptive_score": recommendation.get("adaptive_score", None),
        "risk_flags": list(recommendation.get("risk_flags") or []),
    }
    if recommendation.get("strategy"):
        version["strategy"] = recommendation.get("strategy")
    atomic_write_json(root / "versions" / f"{version_id}.json", version)
    return version


def apply_parameter_version(registry_root: Path | str, version_id: str, human_decision: dict) -> dict:
    if human_decision.get("action") != "approve_parameter_change":
        raise ValueError("Applying parameter versions requires approve_parameter_change")
    root = Path(registry_root)
    version_path = root / "versions" / f"{version_id}.json"
    version = json.loads(version_path.read_text(encoding="utf-8-sig"))
    previous = _read_active(root)
    version["status"] = "applied"
    version["applied_at"] = datetime.now(timezone.utc).isoformat()
    version["human_decision"] = dict(human_decision)
    version["previous_active_parameters"] = previous
    atomic_write_json(root / "active.json", version["proposed_parameters"])
    atomic_write_json(root / "current.json", version["proposed_parameters"])
    atomic_write_json(version_path, version)
    _append_history(root, version)
    return version


def apply_adaptive_profile(registry_root: Path | str, recommendation: dict, profile_name: str, operator: str, reason: str) -> dict:
    profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
    profile = profiles.get(profile_name)
    if not isinstance(profile, dict):
        raise ValueError(f"unknown adaptive profile: {profile_name}")
    if profile.get("can_apply") is False:
        raise ValueError(f"adaptive profile is not directly applicable: {profile_name}")
    version = propose_parameter_version(
        registry_root,
        {
            "action": "adaptive_apply",
            "requires_human_approval": False,
            "reasons": ["adaptive_backtest_profile"],
            "proposed_parameters": dict(profile.get("params") or {}),
            "metrics": dict(profile.get("window_scores") or {}),
            "source_backtest_run_id": recommendation.get("run_id", ""),
            "profile_name": profile_name,
            "adaptive_score": profile.get("adaptive_score"),
            "risk_flags": list(profile.get("risk_flags") or []),
        },
    )
    return apply_parameter_version(
        registry_root,
        version["version_id"],
        {"action": "approve_parameter_change", "operator": operator, "reason": reason, "source": "adaptive_profile"},
    )


def apply_strategy_profile(
    registry_root: Path | str,
    recommendation: dict,
    profile_name: str,
    strategy: str,
    operator: str,
    reason: str,
    quality_gate: dict | None = None,
) -> dict:
    strategy_name = str(strategy or recommendation.get("strategy") or "").strip()
    if not strategy_name:
        raise ValueError("strategy is required")
    profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
    profile = profiles.get(profile_name)
    if not isinstance(profile, dict):
        raise ValueError(f"unknown {strategy_name} profile: {profile_name}")
    if str(profile.get("strategy") or strategy_name) != strategy_name:
        raise ValueError(f"profile strategy mismatch: {profile_name}")
    if profile.get("can_apply") is False:
        raise ValueError(f"{strategy_name} profile is not directly applicable: {profile_name}")
    if strategy_name == "second_wave":
        quality_flags = active_second_wave_profile_quality_flags(profile, quality_gate or recommendation.get("profile_quality_gate"))
        if quality_flags:
            raise ValueError(f"second_wave profile failed quality gate: {', '.join(quality_flags)}")

    root = Path(registry_root) / "strategies" / strategy_name
    version = propose_parameter_version(
        root,
        {
            "action": f"{strategy_name}_apply",
            "requires_human_approval": False,
            "reasons": [f"{strategy_name}_backtest_profile"],
            "proposed_parameters": dict(profile.get("params") or {}),
            "metrics": dict(profile.get("metrics") or profile.get("window_scores") or {}),
            "source_backtest_run_id": recommendation.get("run_id", ""),
            "profile_name": profile_name,
            "strategy": strategy_name,
            "adaptive_score": profile.get("score", profile.get("adaptive_score")),
            "risk_flags": list(profile.get("risk_flags") or []),
        },
    )
    applied = apply_parameter_version(
        root,
        version["version_id"],
        {"action": "approve_parameter_change", "operator": operator, "reason": reason, "source": f"{strategy_name}_profile"},
    )
    applied["strategy"] = strategy_name
    applied["profile_name"] = profile_name
    if strategy_name == "second_wave":
        envelope = _second_wave_active_envelope(
            applied,
            profile,
            recommendation,
            operator=operator,
            quality_gate=quality_gate or recommendation.get("profile_quality_gate"),
            previous_active=applied.get("previous_active_parameters", {}),
        )
        atomic_write_json(root / "active.json", envelope)
        atomic_write_json(root / "current.json", envelope)
    atomic_write_json(root / "versions" / f"{applied['version_id']}.json", applied)
    return applied


def _read_active(root: Path) -> dict:
    for name in ("active.json", "current.json"):
        path = root / name
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    return {}


def _second_wave_active_envelope(
    applied: dict,
    profile: dict,
    recommendation: dict,
    operator: str,
    quality_gate: dict | None,
    previous_active: dict,
) -> dict:
    metrics = profile.get("metrics") if isinstance(profile.get("metrics"), dict) else {}
    return {
        "params": dict(profile.get("params") or {}),
        "source_run_id": str(recommendation.get("run_id") or applied.get("source_backtest_run_id") or ""),
        "source_backtest_run_id": str(recommendation.get("run_id") or applied.get("source_backtest_run_id") or ""),
        "profile_name": str(applied.get("profile_name") or profile.get("profile_name") or ""),
        "version_id": str(applied.get("version_id") or ""),
        "strategy": "second_wave",
        "backtest_metrics": dict(metrics),
        "profile_quality_gate": dict(quality_gate or {}),
        "risk_flags": list(profile.get("risk_flags") or []),
        "applied_by": operator,
        "applied_at": str(applied.get("applied_at") or datetime.now(timezone.utc).isoformat()),
        "apply_reason": str((applied.get("human_decision") or {}).get("reason") or ""),
        "previous_active": dict(previous_active or {}),
    }


def _append_history(root: Path, version: dict) -> None:
    path = root / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(version, ensure_ascii=False) + "\n")
