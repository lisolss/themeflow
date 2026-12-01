from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

from themeflow.market.benchmark import benchmark_candidates_from_config, benchmark_min_rows_from_config, resolve_benchmark_status
from themeflow.market.universe import MarketUniverse
from themeflow.llm.config_loader import summarize_llm_config


def run_doctor(config_path: Path | str) -> dict[str, Any]:
    config = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    market_root = Path(config.get("market_root") or "")
    info_root = Path(config.get("info_root") or "")
    reports_root = Path(config.get("reports_root") or "")
    llm_config = _llm_routes_path(Path(config_path), config)
    project_root = Path(config.get("project_root") or Path(config_path).resolve().parent.parent)
    event_memory = _event_memory_status(project_root, config)
    live_news = _live_news_status(project_root, config)
    benchmark = resolve_benchmark_status(market_root, benchmark_candidates_from_config(config), benchmark_min_rows_from_config(config))
    checks = {
        "market_root": _path_check(market_root, "dir"),
        "market_daily": _path_check(market_root / "d", "dir"),
        "sector_map": _path_check(market_root / "classified" / "big_table.csv", "file"),
        "info_root": _path_check(info_root, "dir"),
        "signals_root": _path_check(info_root / "signals", "dir"),
        "reports_root_parent": _path_check(reports_root.parent, "dir"),
    }
    llm_status = summarize_llm_config(llm_config, llm_can_trigger_state=bool(config.get("llm_can_trigger_state")))
    llm_status["ok"] = any(item.get("status") == "configured" for item in llm_status.get("providers", []))
    optional = {
        "tdx_live": {
            "ok": importlib.util.find_spec("mootdx") is not None or importlib.util.find_spec("pytdx") is not None,
            "status": "available" if importlib.util.find_spec("mootdx") is not None or importlib.util.find_spec("pytdx") is not None else "dry_run",
        },
        "telegram": {
            "ok": bool(os.environ.get("THEMEFLOW_TELEGRAM_BOT_TOKEN") and os.environ.get("THEMEFLOW_TELEGRAM_CHAT_ID")),
            "status": "configured" if os.environ.get("THEMEFLOW_TELEGRAM_BOT_TOKEN") and os.environ.get("THEMEFLOW_TELEGRAM_CHAT_ID") else "dry_run",
        },
        "llm": llm_status,
    }
    return {
        "ok": all(item["ok"] for item in checks.values()) and benchmark["ok"],
        "checks": checks,
        "benchmark": benchmark,
        "universe": _universe_summary(market_root),
        "event_memory": event_memory,
        "live_news": live_news,
        "optional_adapters": optional,
    }


def _event_memory_status(project_root: Path, config: dict[str, Any]) -> dict[str, Any]:
    section = config.get("event_memory") if isinstance(config.get("event_memory"), dict) else {}
    root = project_root / "data" / "event_memory"
    payload = _read_json(root / "events.json")
    events = payload.get("events") if isinstance(payload.get("events"), dict) else {}
    return {
        "status": "ready" if payload else "not_initialized",
        "root": str(root),
        "retention_trading_days": int(section.get("retention_trading_days") or payload.get("retention_trading_days") or 10),
        "visible_events_count": len(events),
        "generated_at": str(payload.get("generated_at") or ""),
    }


def _live_news_status(project_root: Path, config: dict[str, Any]) -> dict[str, Any]:
    section = config.get("live_news") if isinstance(config.get("live_news"), dict) else {}
    enabled = bool(section.get("fast_fetch_enabled", False))
    tools_root = Path(section.get("tools_root") or "C:/share/tools")
    fetch_script = Path(section.get("fetch_script") or tools_root / "fetch_tg.py")
    python_executable = Path(section.get("python_executable") or "C:/Users/lisol/AppData/Local/Microsoft/WindowsApps/python.exe")
    watermark = _read_json(project_root / "data" / "event_memory" / "fetch_watermarks.json")
    configured = fetch_script.exists() and python_executable.exists()
    status = "disabled" if not enabled else ("configured" if configured else "degraded")
    return {
        "enabled": enabled,
        "status": status,
        "tools_root": str(tools_root),
        "fetch_script": str(fetch_script),
        "fetch_script_exists": fetch_script.exists(),
        "python_executable": str(python_executable),
        "python_executable_exists": python_executable.exists(),
        "global_last_success_at": str(watermark.get("global_last_success_at") or watermark.get("last_success_at") or ""),
        "watermark_path": str(project_root / "data" / "event_memory" / "fetch_watermarks.json"),
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}

def _llm_routes_path(config_path: Path, config: dict[str, Any]) -> Path:
    explicit = str(config.get("llm_routes_path") or "").strip()
    if explicit:
        return Path(explicit)
    return config_path.parent / "llm_routes.json"


def _path_check(path: Path, expected: str) -> dict[str, Any]:
    exists = path.exists()
    ok = exists and (path.is_dir() if expected == "dir" else path.is_file())
    return {"ok": ok, "path": str(path), "expected": expected}


def _universe_summary(market_root: Path) -> dict[str, Any]:
    if not market_root.exists():
        return {"total_assets": 0, "asset_types": {}, "active_assets": 0}
    universe = MarketUniverse.from_market_root(market_root)
    asset_types: dict[str, int] = {}
    active_assets = 0
    for asset in universe.assets():
        asset_types[asset.asset_type] = asset_types.get(asset.asset_type, 0) + 1
        if asset.is_active:
            active_assets += 1
    return {
        "total_assets": len(universe.assets()),
        "asset_types": dict(sorted(asset_types.items())),
        "active_assets": active_assets,
    }



def run_opportunity_doctor(project_root: Path | str, include_archived: bool = False) -> dict[str, Any]:
    from themeflow.opportunity.playbook_gate import validate_draft_payload
    from themeflow.opportunity.watch_registry import WatchRegistry

    root = Path(project_root)
    opportunity_root = root / "data" / "opportunity"
    registry = WatchRegistry(opportunity_root / "watch_registry.json")
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    for record in registry.list(include_archived=include_archived):
        item = record.to_dict()
        item.update({
            "has_playbook": bool(record.playbook_version),
            "has_next_run": bool(record.next_run_at),
            "indicators_count": 0,
            "companies_count": 0,
            "sources_count": 0,
            "gate_errors": [],
            "gate_warnings": [],
        })
        payload = None
        if record.playbook_version:
            version_path = opportunity_root / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
            try:
                version = json.loads(version_path.read_text(encoding="utf-8-sig"))
                payload = version.get("playbook") if isinstance(version, dict) else None
            except (OSError, json.JSONDecodeError) as exc:
                item["gate_errors"] = [f"published playbook unreadable: {exc}"]
        elif record.draft_id:
            draft_path = opportunity_root / "drafts" / record.industry_id / f"{record.draft_id}.json"
            try:
                draft = json.loads(draft_path.read_text(encoding="utf-8-sig"))
                payload = draft.get("draft_payload") if isinstance(draft, dict) else None
            except (OSError, json.JSONDecodeError) as exc:
                item["gate_errors"] = [f"draft unreadable: {exc}"]
        if isinstance(payload, dict):
            result = validate_draft_payload(payload, input_industry_name=record.industry_name, expected_industry_id=record.industry_id)
            item["indicators_count"] = result.counts.get("indicators", 0)
            item["companies_count"] = result.counts.get("companies", 0)
            item["sources_count"] = result.counts.get("sources", 0)
            item["gate_errors"] = result.errors
            item["gate_warnings"] = result.warnings
        if record.status.value == "active" and not record.playbook_version:
            item["gate_errors"].append("active watch has no published playbook")
        if item["gate_errors"]:
            errors.extend(f"{record.industry_id}: {error}" for error in item["gate_errors"])
        records.append(item)
    return {"ok": not errors, "watch_count": len(records), "active_count": sum(item["status"] == "active" for item in records), "errors": errors, "records": records}
