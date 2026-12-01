from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from uuid import uuid4

from themeflow.core.archive import atomic_write_json
from themeflow.control.mode import resolve_control_mode
from themeflow.calibration.registry import apply_adaptive_profile, apply_strategy_profile
from themeflow.human.control import HumanControlPlane
from themeflow.human.news_sources import configured_local_news_paths, local_news_evidence_for_signal
from themeflow.llm.config_loader import load_llm_router, llm_secrets_path, summarize_llm_config
from themeflow.market.quality import MarketDataManifest
from themeflow.market.universe import MarketUniverse
from themeflow.scheduler.windows_tasks import load_scheduler_config, scheduled_task_specs
from themeflow.second_wave.optimizer import select_second_wave_rows
from themeflow.second_wave.parameters import params_hash as second_wave_params_hash
from themeflow.second_wave.decision import (
    ACTIVE_PROFILE_MIN_RECALL,
    ACTIVE_PROFILE_MIN_SAMPLE_COUNT,
    ACTIVE_PROFILE_MIN_TRADE_COUNT,
    active_second_wave_profile_quality_flags,
    audit_active_second_wave_profile,
    second_wave_profile_quality_gate,
)
from themeflow.second_wave.samples import load_second_wave_feature_context, normalize_second_wave_signal


LOCAL_TZ = timezone(timedelta(hours=8))
REVIEW_ACTIONS = {
    "approve_signal",
    "reject_signal",
    "downgrade_priority",
    "upgrade_priority",
    "mark_false_positive",
    "mark_missed_opportunity",
    "add_evidence",
    "force_watch",
}
_MARKET_DAILY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_RADAR_HISTORY_CACHE: dict[str, tuple[str, list[dict[str, Any]]]] = {}


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _read_jsonl(path: Path, limit: int = 50) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
            if len(rows) >= limit:
                break
    return rows


def _read_jsonl_stable(path: Path, retries: int = 1) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    attempts = max(1, int(retries) + 1)
    for attempt in range(attempts):
        try:
            before = path.stat()
            rows: list[dict[str, Any]] = []
            with path.open("r", encoding="utf-8-sig") as fh:
                for line_number, line in enumerate(fh, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"signals_jsonl_unreadable: {path}:{line_number}: {exc.msg}") from exc
                    if not isinstance(value, dict):
                        raise ValueError(f"signals_jsonl_unreadable: {path}:{line_number}: row must be object")
                    rows.append(value)
            after = path.stat()
        except OSError as exc:
            if attempt + 1 < attempts:
                continue
            raise ValueError(f"signals_jsonl_unreadable: {path}: {exc}") from exc
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            return rows
    raise ValueError(f"source_changed_during_read: {path}")


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    return _read_jsonl(path, limit=100000)


def _latest_child(path: Path) -> Path | None:
    if not path.exists():
        return None
    children = [item for item in path.iterdir() if item.is_dir()]
    return sorted(children, key=lambda item: item.name)[-1] if children else None


def _read_json_with_reason(path: Path) -> tuple[Any, str]:
    if not path.exists():
        return None, "snapshot_missing"
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), ""
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "snapshot_unreadable"


def _latest_daily_report(reports_root: Path) -> dict[str, Any]:
    daily_root = reports_root / "daily"
    if not daily_root.exists():
        return {"exists": False}
    days = sorted([item for item in daily_root.iterdir() if item.is_dir()], key=lambda item: item.name, reverse=True)
    skipped: list[dict[str, Any]] = []
    fallback: dict[str, Any] | None = None
    for day in days:
        report = _daily_report(day)
        if fallback is None:
            fallback = report
        if report["data_quality"]["valid"]:
            report["skipped_reports"] = skipped
            return report
        skipped.append(_skipped_daily_report(report))
    if fallback is None:
        return {"exists": False}
    fallback["skipped_reports"] = skipped[1:] if skipped else []
    return fallback


def _daily_report(day: Path) -> dict[str, Any]:
    snapshot_path = day / "snapshot_pre_market.json"
    signals_path = day / "signals.jsonl"
    report_path = day / "report.md"
    snapshot, read_reason = _read_json_with_reason(snapshot_path)
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    quality = _daily_report_quality(day.name, snapshot, read_reason)
    return {
        "exists": True,
        "date": day.name,
        "path": str(day),
        "report": _file_summary(report_path),
        "snapshot_file": _file_summary(snapshot_path),
        "signals_file": _file_summary(signals_path),
        "snapshot": snapshot,
        "signals": _read_jsonl(signals_path),
        "data_quality": quality,
        "skipped_reports": [],
    }


def _daily_report_quality(day_name: str, snapshot: dict[str, Any], read_reason: str) -> dict[str, Any]:
    reasons: list[str] = []
    if read_reason:
        reasons.append(read_reason)
    benchmark = snapshot.get("benchmark_status") if isinstance(snapshot.get("benchmark_status"), dict) else {}
    expected = str(benchmark.get("expected_latest_date") or "")
    if _is_far_future_date(expected):
        reasons.append("future_expected_latest_date")
    return {
        "valid": not reasons,
        "reasons": reasons,
        "date": day_name,
        "benchmark_ok": benchmark.get("ok"),
        "benchmark_code": benchmark.get("code", ""),
        "expected_latest_date": expected,
    }


def _is_far_future_date(value: str) -> bool:
    if len(value) < 10:
        return False
    try:
        expected = datetime.fromisoformat(value[:10]).date()
    except ValueError:
        return False
    return expected > (datetime.now(LOCAL_TZ).date() + timedelta(days=1))


def _skipped_daily_report(report: dict[str, Any]) -> dict[str, Any]:
    quality = report.get("data_quality") if isinstance(report.get("data_quality"), dict) else {}
    return {
        "date": report.get("date", ""),
        "path": report.get("path", ""),
        "reasons": list(quality.get("reasons") or []),
        "expected_latest_date": quality.get("expected_latest_date", ""),
        "benchmark_ok": quality.get("benchmark_ok"),
    }


def _file_summary(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {"exists": False}
    stat = path.stat()
    return {
        "exists": True,
        "path": str(path),
        "size": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
    }


def _path_status(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "exists": path.exists(),
        "is_dir": path.is_dir(),
        "is_file": path.is_file(),
    }


def _parse_time(value: object) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _local_time(value: object) -> str:
    parsed = _parse_time(value)
    if not parsed:
        return ""
    return parsed.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _signal_sort_key(signal: dict[str, Any]) -> tuple[datetime, str, str]:
    parsed = _parse_time(signal.get("triggered_at") or signal.get("timestamp"))
    fallback = datetime.min.replace(tzinfo=timezone.utc)
    return (
        parsed or fallback,
        str(signal.get("_source_path") or ""),
        str(signal.get("signal_id") or ""),
    )


def _jsonl_with_source(path: Path, limit: int = 100000) -> list[dict[str, Any]]:
    rows = _read_jsonl(path, limit=limit)
    return [{**row, "_source_path": str(path)} for row in rows]


def _latest_intraday_report(reports_root: Path) -> dict[str, Any]:
    day = _latest_child(reports_root / "intraday")
    slot = _latest_child(day) if day else None
    if not day or not slot:
        return {"exists": False}
    snapshot_path = slot / "snapshot.json"
    signals_path = slot / "signals.jsonl"
    quotes_path = slot / "intraday_quotes.json"
    quote_payload = _read_json(quotes_path) or {}
    return {
        "exists": True,
        "date": day.name,
        "slot": slot.name,
        "path": str(slot),
        "snapshot_file": _file_summary(snapshot_path),
        "signals_file": _file_summary(signals_path),
        "quotes_file": _file_summary(quotes_path),
        "snapshot": _read_json(snapshot_path) or {},
        "signals": _read_jsonl(signals_path),
        "quote_status": _quote_status(quote_payload),
    }


def _current_formal_signal_source(reports_root: Path) -> dict[str, Any]:
    latest_daily = _latest_daily_report(reports_root)
    latest_intraday = _latest_intraday_report(reports_root)
    selected_source = _select_current_signal_source(latest_daily, latest_intraday)
    source = dict(selected_source)
    source_path = Path(str(source.get("path") or "")) if source.get("path") else None
    signals_path = source_path / "signals.jsonl" if source_path else None
    if signals_path and signals_path.exists():
        raw_signals = _read_jsonl_stable(signals_path)
        source["signals_file"] = _file_summary(signals_path)
        source["signals"] = raw_signals
    else:
        raw_signals = [item for item in source.get("signals") or [] if isinstance(item, dict)]
    signals = _dedupe_current_signals(raw_signals)
    snapshot = source.get("snapshot") if isinstance(source.get("snapshot"), dict) else {}
    return {
        "source": source,
        "signals": signals,
        "snapshot": snapshot,
        "view_snapshot": _merge_snapshot_fallbacks(snapshot, latest_daily, latest_intraday),
        "latest_daily": latest_daily,
        "latest_intraday": latest_intraday,
    }


def _merge_snapshot_fallbacks(snapshot: dict[str, Any], latest_daily: dict[str, Any], latest_intraday: dict[str, Any]) -> dict[str, Any]:
    merged = dict(snapshot)
    daily_snapshot = latest_daily.get("snapshot") if isinstance(latest_daily.get("snapshot"), dict) else {}
    intraday_snapshot = latest_intraday.get("snapshot") if isinstance(latest_intraday.get("snapshot"), dict) else {}
    for candidate in (intraday_snapshot, daily_snapshot):
        for key in ("market_attention", "benchmark_status", "signal_diagnostics", "signal_candidates", "theme_diagnostics", "theme_discovery", "event_memory", "news_fetch"):
            if _has_snapshot_value(merged.get(key)):
                continue
            if _has_snapshot_value(candidate.get(key)):
                merged[key] = candidate.get(key)
    if intraday_snapshot:
        for key in ("market_attention", "benchmark_status", "theme_diagnostics", "theme_discovery", "event_memory", "news_fetch"):
            if _has_snapshot_value(intraday_snapshot.get(key)):
                merged[key] = intraday_snapshot.get(key)
        if isinstance(intraday_snapshot.get("signal_diagnostics"), dict):
            merged["signal_diagnostics"] = {
                **(merged.get("signal_diagnostics") if isinstance(merged.get("signal_diagnostics"), dict) else {}),
                **intraday_snapshot["signal_diagnostics"],
            }
        merged["signal_candidates"] = _merge_snapshot_candidates(
            merged.get("signal_candidates"),
            intraday_snapshot.get("signal_candidates"),
        )
    return merged


def _merge_snapshot_candidates(current: Any, intraday: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    positions: dict[tuple[str, str, str, str], int] = {}
    for source in (current, intraday):
        for item in source if isinstance(source, list) else []:
            if not isinstance(item, dict):
                continue
            key = (
                str(item.get("theme_id") or item.get("theme_name") or ""),
                str(item.get("candidate_type") or "formal"),
                str(item.get("signal_type") or ""),
                str(item.get("priority") or ""),
            )
            if key in positions:
                rows[positions[key]] = dict(item)
            else:
                positions[key] = len(rows)
                rows.append(dict(item))
    return rows


def _source_identity(source: dict[str, Any]) -> dict[str, str]:
    snapshot_file = source.get("snapshot_file") if isinstance(source.get("snapshot_file"), dict) else {}
    signals_file = source.get("signals_file") if isinstance(source.get("signals_file"), dict) else {}
    date_value = str(source.get("date") or "")
    slot_value = str(source.get("slot") or "")
    path_value = str(source.get("path") or "")
    modified_at = str(snapshot_file.get("modified_at") or "")
    size = str(snapshot_file.get("size") or "")
    signals_modified_at = str(signals_file.get("modified_at") or "")
    signals_size = str(signals_file.get("size") or "")
    revision = "|".join((date_value, slot_value, path_value, modified_at, size, signals_modified_at, signals_size))
    return {
        "date": date_value,
        "slot": slot_value,
        "path": path_value,
        "revision": revision,
    }

def _has_snapshot_value(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, list):
        return bool(value)
    return value not in (None, "")


def _select_current_signal_source(latest_daily: dict[str, Any], latest_intraday: dict[str, Any]) -> dict[str, Any]:
    if latest_intraday.get("signals") and _source_sort_key(latest_intraday) >= _source_sort_key(latest_daily):
        return latest_intraday
    if latest_daily.get("signals"):
        return latest_daily
    if latest_daily.get("snapshot"):
        return latest_daily
    return latest_intraday


def _source_sort_key(source: dict[str, Any]) -> tuple[str, str]:
    return (str(source.get("date") or ""), str(source.get("slot") or ""))


def _dedupe_current_signals(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for signal in signals:
        key = str(signal.get("signal_id") or "")
        if not key:
            key = "|".join([
                str(signal.get("theme_id") or ""),
                str(signal.get("subtheme_signature") or ""),
                str(signal.get("signal_type") or ""),
                str(signal.get("to_state") or ""),
            ])
        current = by_key.get(key)
        if current is None or _signal_sort_key(signal) >= _signal_sort_key(current):
            by_key[key] = signal
    return sorted(by_key.values(), key=_signal_sort_key, reverse=True)


class GuiConfigStore:
    def __init__(self, config_path: Path | str) -> None:
        self.config_path = Path(config_path)

    def load(self) -> dict[str, Any]:
        payload = _read_json(self.config_path)
        return payload if isinstance(payload, dict) else {}

    def save(self, config: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(config, dict) or not config:
            raise ValueError("config must be a non-empty object")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if self.config_path.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = self.config_path.with_name(f"{self.config_path.name}.{stamp}.bak")
            backup.write_text(self.config_path.read_text(encoding="utf-8-sig"), encoding="utf-8")
            backup_path = str(backup)
        atomic_write_json(self.config_path, config)
        return {"config": config, "path": str(self.config_path), "backup_path": backup_path}


class GuiLLMConfigStore:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def path(self) -> Path:
        config = GuiConfigStore(self.config_path).load()
        return _llm_routes_path(self.project_root, self.config_path, config)

    def load(self) -> dict[str, Any]:
        path = self.path()
        payload = _read_json(path)
        config = payload if isinstance(payload, dict) else {}
        summary = summarize_llm_config(path, llm_can_trigger_state=False)
        return {
            "path": str(path),
            "config": config,
            "summary": summary,
            "secrets_path": summary.get("secrets_path", str(llm_secrets_path(path, config))),
            "secrets_exists": bool(summary.get("secrets_exists")),
        }

    def save(self, config: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(config, dict) or not config:
            raise ValueError("llm config must be a non-empty object")
        if not isinstance(config.get("tasks"), dict) or not isinstance(config.get("providers"), dict):
            raise ValueError("llm config must include object fields: tasks, providers")
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if path.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = path.with_name(f"{path.name}.{stamp}.bak")
            backup.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
            backup_path = str(backup)
        atomic_write_json(path, config)
        return {**self.load(), "backup_path": backup_path}

    def save_secrets(self, secrets: dict[str, Any]) -> dict[str, Any]:
        path = self.path()
        config = _read_json(path)
        config = config if isinstance(config, dict) else {}
        target = llm_secrets_path(path, config)
        existing = _read_json(target)
        payload = existing if isinstance(existing, dict) else {}
        allowed = _llm_secret_keys(config)
        for key in allowed:
            if key not in secrets:
                continue
            value = str(secrets.get(key) or "").strip()
            if value:
                payload[key] = value
        if not payload:
            raise ValueError("llm secrets payload does not contain configured provider keys")
        target.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if target.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = target.with_name(f"{target.name}.{stamp}.bak")
            backup.write_text(target.read_text(encoding="utf-8-sig"), encoding="utf-8")
            backup_path = str(backup)
        atomic_write_json(target, payload)
        loaded = self.load()
        return {
            "path": loaded["path"],
            "summary": loaded["summary"],
            "secrets_path": str(target),
            "secrets_exists": True,
            "saved_keys": sorted(key for key in allowed if key in payload),
            "backup_path": backup_path,
        }


class GuiDashboardService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def dashboard(self) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        current = _current_formal_signal_source(reports_root)
        latest_daily = current["latest_daily"]
        latest_intraday = current["latest_intraday"]
        source = current["source"]
        snapshot = current["view_snapshot"]
        attention = snapshot.get("market_attention") if isinstance(snapshot, dict) else {}
        benchmark = snapshot.get("benchmark_status") if isinstance(snapshot, dict) else {}
        attention = attention if isinstance(attention, dict) else {}
        benchmark = benchmark if isinstance(benchmark, dict) else {}
        signal_diagnostics = snapshot.get("signal_diagnostics") if isinstance(snapshot, dict) else {}
        signal_candidates = snapshot.get("signal_candidates") if isinstance(snapshot, dict) else []
        theme_diagnostics = snapshot.get("theme_diagnostics") if isinstance(snapshot, dict) else []
        theme_discovery = snapshot.get("theme_discovery") if isinstance(snapshot, dict) else {}
        event_memory = snapshot.get("event_memory") if isinstance(snapshot, dict) else {}
        news_fetch = snapshot.get("news_fetch") if isinstance(snapshot, dict) else {}
        signal_diagnostics = signal_diagnostics if isinstance(signal_diagnostics, dict) else {}
        signal_candidates = signal_candidates if isinstance(signal_candidates, list) else []
        theme_diagnostics = theme_diagnostics if isinstance(theme_diagnostics, list) else []
        theme_discovery = theme_discovery if isinstance(theme_discovery, dict) else {}
        event_memory = event_memory if isinstance(event_memory, dict) else {}
        news_fetch = news_fetch if isinstance(news_fetch, dict) else {}
        signals = current["signals"]
        quote_status = latest_intraday.get("quote_status") or {}
        return {
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "reports_root": str(reports_root),
            "active_signal_source": {
                **_source_identity(source),
                "signals_count": len(signals),
            },
            "market_state_source": _source_identity(
                latest_intraday if latest_intraday.get("snapshot") else source
            ),
            "latest_daily": {key: value for key, value in latest_daily.items() if key not in {"snapshot", "signals"}},
            "latest_intraday": {key: value for key, value in latest_intraday.items() if key not in {"snapshot", "signals"}},
            "attention": {
                "state": attention.get("market_attention_state", ""),
                "leading_themes": attention.get("leading_themes", [])[:10],
                "blocked_themes": attention.get("blocked_themes", [])[:20],
                "blocked_count": len(attention.get("blocked_themes", []) or []),
            },
            "benchmark": {
                "code": benchmark.get("code", ""),
                "ok": benchmark.get("ok"),
                "latest_daily_date": benchmark.get("latest_daily_date", ""),
                "reasons": benchmark.get("reasons", []),
            },
            "quote_status": quote_status,
            "signal_diagnostics": _signal_diagnostics_summary(signal_diagnostics),
            "signal_candidates": [_candidate_summary(item) for item in signal_candidates if isinstance(item, dict)][:80],
            "theme_diagnostics": [item for item in theme_diagnostics if isinstance(item, dict)][:200],
            "theme_discovery": _theme_discovery_summary(theme_discovery),
            "event_memory": dict(event_memory),
            "news_fetch": dict(news_fetch),
            "signals_count": len(signals),
            "signals": [_signal_summary(item) for item in signals[:30]],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _latest_daily(self, reports_root: Path) -> dict[str, Any]:
        return _latest_daily_report(reports_root)

    def _latest_intraday(self, reports_root: Path) -> dict[str, Any]:
        return _latest_intraday_report(reports_root)


class GuiSystemStatusService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def status(self) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        market_root = Path(config.get("market_root") or "")
        info_root = Path(config.get("info_root") or "")
        dashboard = GuiDashboardService(self.project_root, self.config_path).dashboard()
        scheduler = _scheduler_status(self.project_root)
        llm_can_trigger_state = bool(
            config.get("llm_can_trigger_state")
            or (config.get("evaluation") if isinstance(config.get("evaluation"), dict) else {}).get("llm_can_trigger_state")
        )
        return {
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "paths": {
                "project_root": _path_status(self.project_root),
                "config_path": _path_status(self.config_path),
                "reports_root": _path_status(reports_root),
                "market_root": _path_status(market_root),
                "info_root": _path_status(info_root),
            },
            "active_signal_source": dashboard["active_signal_source"],
            "market_state_source": dashboard["market_state_source"],
            "benchmark": dashboard["benchmark"],
            "quote_status": dashboard["quote_status"],
            "latest_daily": dashboard["latest_daily"],
            "latest_intraday": dashboard["latest_intraday"],
            "data_health": _data_health_summary(market_root, info_root, reports_root, dashboard, scheduler),
            "tasks": GuiTaskRegistry(self.project_root, self.config_path).tasks(),
            "scheduler": scheduler,
            "control_mode": resolve_control_mode(config),
            "llm": summarize_llm_config(_llm_routes_path(self.project_root, self.config_path, config), llm_can_trigger_state=llm_can_trigger_state),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }


class GuiMarketRadarService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def radar(self, limit: int = 30) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        dashboard_service = GuiDashboardService(self.project_root, self.config_path)
        current = _current_formal_signal_source(reports_root)
        latest_daily = current["latest_daily"]
        latest_intraday = current["latest_intraday"]
        source = self._radar_source(latest_daily, latest_intraday)
        snapshot = source.get("snapshot") if isinstance(source.get("snapshot"), dict) else {}
        if not snapshot:
            snapshot = current["view_snapshot"]
        attention = snapshot.get("market_attention") if isinstance(snapshot, dict) else {}
        attention = attention if isinstance(attention, dict) else {}
        theme_diagnostics = snapshot.get("theme_diagnostics") if isinstance(snapshot.get("theme_diagnostics"), list) else []
        signals = current["signals"] or snapshot.get("signals") or []
        signals = [item for item in signals if isinstance(item, dict)]
        executable = [
            _signal_summary(item)
            for item in signals
            if str(item.get("priority") or "").upper() in {"P0", "P1", "P2"}
        ]
        previous_sources = _previous_radar_sources(reports_root, source)
        lifecycle_transitions = _lifecycle_transitions_by_key(self.project_root)
        hot_themes = self._hot_themes(
            attention,
            executable,
            limit=limit,
            source=source,
            previous_sources=previous_sources,
            lifecycle_transitions=lifecycle_transitions,
            theme_diagnostics=theme_diagnostics,
        )
        side_feedback_themes = self._side_feedback_themes(attention, theme_diagnostics, executable, limit=7)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": {
                **_source_identity(source),
                "snapshot_file": source.get("snapshot_file", {}),
            },
            "attention_state": attention.get("market_attention_state", ""),
            "executable_signals_count": len(executable),
            "executable_signals": executable,
            "rotation_candidate_details": list(attention.get("rotation_candidate_details") or []),
            "side_feedback_themes": side_feedback_themes,
            "hot_themes": hot_themes,
            "blocked_or_watch_themes": [
                item for item in hot_themes if not item.get("trade_signal_priority") or item.get("status") == "blocked"
            ],
        }

    def _radar_source(self, latest_daily: dict[str, Any], latest_intraday: dict[str, Any]) -> dict[str, Any]:
        if latest_intraday.get("snapshot") and _report_date(latest_intraday) >= _report_date(latest_daily):
            return latest_intraday
        if latest_daily.get("snapshot"):
            return latest_daily
        return latest_intraday

    def _hot_themes(
        self,
        attention: dict[str, Any],
        executable: list[dict[str, Any]],
        limit: int,
        source: dict[str, Any] | None = None,
        previous_sources: list[dict[str, Any]] | None = None,
        lifecycle_transitions: dict[str, dict[str, Any]] | None = None,
        theme_diagnostics: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        distribution = attention.get("theme_capital_distribution") if isinstance(attention.get("theme_capital_distribution"), dict) else {}
        rank_rows = attention.get("theme_rank") if isinstance(attention.get("theme_rank"), list) else []
        if not rank_rows and distribution:
            rank_rows = [
                {"rank": index + 1, "name": name, "score": score, "share": score}
                for index, (name, score) in enumerate(sorted(distribution.items(), key=lambda item: float(item[1] or 0), reverse=True))
            ]
        leading = set(map(str, attention.get("leading_themes") or []))
        blocked = set(map(str, attention.get("blocked_themes") or []))
        released = set(map(str, attention.get("released_themes") or []))
        crowded = set(map(str, attention.get("crowded_themes") or []))
        fading = set(map(str, attention.get("fading_themes") or []))
        signal_by_name = {str(item.get("theme_name") or ""): item for item in executable}
        rotation_by_name = _rotation_candidates_by_name(attention)
        diagnostics_by_name = _theme_diagnostics_by_name(theme_diagnostics or [])
        lifecycle_transitions = lifecycle_transitions or {}
        previous_sources = previous_sources or []
        source = source or {}
        result: list[dict[str, Any]] = []
        for row in rank_rows[:limit]:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            if not name:
                continue
            signal = signal_by_name.get(name) or {}
            status = _theme_radar_status(name, leading, blocked, released, crowded, fading)
            rotation_detail = rotation_by_name.get(name, {})
            if rotation_detail:
                status = "rotation_watch"
            intraday_metrics = _intraday_metrics(row)
            trade_priority = str(signal.get("priority") or "")
            theme_id = str(signal.get("theme_id") or row.get("theme_id") or diagnostics_by_name.get(name, {}).get("theme_id") or "")
            result.append({
                "rank": int(row.get("rank") or len(result) + 1),
                "name": name,
                "theme_id": theme_id,
                "score": float(row.get("score") or 0.0),
                "share": float(row.get("share") or distribution.get(name) or 0.0),
                "capital_share": float(distribution.get(name) or row.get("share") or 0.0),
                "status": status,
                "rotation_score": float(rotation_detail.get("score") or 0.0),
                "rotation_confidence": float(rotation_detail.get("confidence") or 0.0),
                "main_theme": rotation_detail.get("main_theme", ""),
                "relative_strength": float(rotation_detail.get("relative_strength") or 0.0),
                "breadth": float(rotation_detail.get("breadth") or 0.0),
                "amount_confirmation": float(rotation_detail.get("amount_confirmation") or 0.0),
                "intraday_metrics": intraday_metrics,
                "intraday_score": _intraday_feedback_score(intraday_metrics),
                "blocked_before": bool(rotation_detail.get("blocked_before", False)) or name in blocked,
                "trade_signal_priority": trade_priority,
                "trade_signal_id": signal.get("signal_id", ""),
                "radar_transition": _radar_transition_summary(name, status, attention, source, previous_sources, rotation_detail),
                "lifecycle_transition": _lifecycle_transition_for(theme_id, name, lifecycle_transitions),
                "diagnosis": _theme_diagnosis(name, int(row.get("rank") or len(result) + 1), status, signal, rotation_detail),
            })
        return result

    def _side_feedback_themes(
        self,
        attention: dict[str, Any],
        theme_diagnostics: list[Any],
        executable: list[dict[str, Any]],
        limit: int,
    ) -> list[dict[str, Any]]:
        distribution = attention.get("theme_capital_distribution") if isinstance(attention.get("theme_capital_distribution"), dict) else {}
        rank_rows = attention.get("theme_rank") if isinstance(attention.get("theme_rank"), list) else []
        if not rank_rows and distribution:
            rank_rows = [
                {"rank": index + 1, "name": name, "score": score, "share": score}
                for index, (name, score) in enumerate(sorted(distribution.items(), key=lambda item: float(item[1] or 0), reverse=True))
            ]
        if not rank_rows:
            return []
        leading = set(map(str, attention.get("leading_themes") or []))
        blocked = set(map(str, attention.get("blocked_themes") or []))
        released = set(map(str, attention.get("released_themes") or []))
        crowded = set(map(str, attention.get("crowded_themes") or []))
        fading = set(map(str, attention.get("fading_themes") or []))
        signal_by_name = {str(item.get("theme_name") or ""): item for item in executable}
        rotation_by_name = _rotation_candidates_by_name(attention)
        diagnostics_by_name = _theme_diagnostics_by_name(theme_diagnostics)
        top_score = max(float(row.get("score") or 0.0) for row in rank_rows if isinstance(row, dict)) or 1.0
        result: list[dict[str, Any]] = []
        for row in rank_rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            if not name or _is_main_theme_extension(name, leading):
                continue
            rank = int(row.get("rank") or len(result) + 1)
            score = float(row.get("score") or 0.0)
            status = _theme_radar_status(name, leading, blocked, released, crowded, fading)
            rotation_detail = rotation_by_name.get(name, {})
            if rotation_detail:
                status = "rotation_watch"
            diagnostics = diagnostics_by_name.get(name, {})
            intraday_metrics = _intraday_metrics(row)
            intraday_score = _intraday_feedback_score(intraday_metrics)
            feedback_score = _side_feedback_score(row, diagnostics, status, top_score, name in blocked, rotation_detail, intraday_metrics)
            if feedback_score <= 0:
                continue
            signal = signal_by_name.get(name) or {}
            available = list(diagnostics.get("available_evidence") or [])
            missing = list(diagnostics.get("missing_evidence") or [])
            trade_priority = str(signal.get("priority") or "")
            result.append({
                "group": "side_feedback",
                "rank": rank,
                "name": name,
                "theme_id": signal.get("theme_id") or row.get("theme_id", "") or diagnostics.get("theme_id", ""),
                "score": score,
                "share": float(row.get("share") or distribution.get(name) or 0.0),
                "capital_share": float(distribution.get(name) or row.get("share") or 0.0),
                "status": "side_feedback",
                "source_status": status,
                "side_feedback_score": round(feedback_score, 6),
                "rotation_score": float(rotation_detail.get("score") or 0.0),
                "main_theme": rotation_detail.get("main_theme", next(iter(leading), "")),
                "relative_strength": float(rotation_detail.get("relative_strength") or 0.0),
                "breadth": float(rotation_detail.get("breadth") or (1.0 if "breadth" in available else 0.0)),
                "amount_confirmation": float(rotation_detail.get("amount_confirmation") or (1.0 if "intraday_capital" in available else 0.0)),
                "intraday_metrics": intraday_metrics,
                "intraday_score": intraday_score,
                "intraday_reason": _intraday_reason(intraday_metrics),
                "blocked_before": bool(rotation_detail.get("blocked_before", False)) or name in blocked or bool(diagnostics.get("blocked")),
                "available_evidence": available,
                "missing_evidence": missing,
                "evidence_count": int(diagnostics.get("evidence_count") or 0),
                "trade_signal_priority": trade_priority,
                "trade_signal_id": signal.get("signal_id", ""),
                "side_feedback_reason": _side_feedback_reason(name, rank, feedback_score, diagnostics, status),
                "diagnosis": _side_feedback_reason(name, rank, feedback_score, diagnostics, status),
            })
        result.sort(key=lambda item: (float(item.get("side_feedback_score") or 0.0), -int(item.get("rank") or 9999)), reverse=True)
        return result[:limit]


class GuiAdaptiveBacktestService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def latest(self) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        recommendation_path = self._latest_recommendation(reports_root)
        recommendation = _read_json(recommendation_path) if recommendation_path else None
        return {
            "exists": bool(recommendation_path and recommendation),
            "path": str(recommendation_path) if recommendation_path else "",
            "recommendation": recommendation if isinstance(recommendation, dict) else {},
            "data_audit": (recommendation or {}).get("data_audit", {}) if isinstance(recommendation, dict) else {},
            "registry_root": str(self._registry_root(config)),
        }

    def apply_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        latest = self.latest()
        recommendation = latest.get("recommendation")
        if not isinstance(recommendation, dict) or not recommendation:
            raise ValueError("adaptive recommendation not found")
        profile = str(payload.get("profile") or "best_adaptive")
        operator = str(payload.get("operator") or "gui")
        reason = str(payload.get("reason") or f"apply adaptive profile {profile}")
        config = GuiConfigStore(self.config_path).load()
        applied = apply_adaptive_profile(self._registry_root(config), recommendation, profile, operator=operator, reason=reason)
        return {"applied": applied, "latest": self.latest()}

    def _registry_root(self, config: dict[str, Any]) -> Path:
        explicit = str(config.get("parameter_registry_root") or "").strip()
        return Path(explicit) if explicit else self.project_root / "data" / "parameter_registry"

    @staticmethod
    def _latest_recommendation(reports_root: Path) -> Path | None:
        root = reports_root / "backtest" / "adaptive"
        if not root.exists():
            return None
        candidates = sorted(root.glob("*/recommendation.json"))
        if not candidates:
            direct = root / "recommendation.json"
            return direct if direct.exists() else None
        return candidates[-1]


class GuiSecondWaveBacktestService:
    QUALITY_MIN_RECALL = ACTIVE_PROFILE_MIN_RECALL
    QUALITY_MIN_SAMPLE_COUNT = ACTIVE_PROFILE_MIN_SAMPLE_COUNT
    QUALITY_MIN_TRADE_COUNT = ACTIVE_PROFILE_MIN_TRADE_COUNT

    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def latest(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        recommendation_path = self._latest_recommendation(reports_root)
        recommendation = _read_json(recommendation_path) if recommendation_path else None
        recommendation = recommendation if isinstance(recommendation, dict) else {}
        active_profile = self._active_profile(config)
        quality_source = recommendation
        if not _second_wave_payload_has_quality_gate_override(payload) and active_profile.get("accepted"):
            active_quality_gate = active_profile.get("profile_quality_gate")
            if isinstance(active_quality_gate, dict) and active_quality_gate:
                quality_source = {"profile_quality_gate": active_quality_gate}
        quality_gate = _second_wave_quality_gate(quality_source, payload)
        active_screening = self._active_screening(config, recommendation)
        return {
            "exists": bool(recommendation_path and recommendation),
            "strategy": "second_wave",
            "path": str(recommendation_path) if recommendation_path else "",
            "recommendation": recommendation,
            "data_audit": recommendation.get("data_audit", {}) if isinstance(recommendation, dict) else {},
            "registry_root": str(self._registry_root(config)),
            "active_profile": active_profile,
            "active_screening": active_screening,
            "profile_quality_gate": quality_gate,
            "result_rows": self._result_rows(recommendation, quality_gate),
            "profile_cards": self._profile_cards(recommendation, quality_gate),
            "defaults": {
                "horizons": ["3", "5"],
                "sample_scope": "all",
                "optimizer_mode": "coarse_to_fine",
                "profile_quality_gate": quality_gate,
            },
        }

    def apply_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        latest = self.latest()
        recommendation = latest.get("recommendation")
        if not isinstance(recommendation, dict) or not recommendation:
            raise ValueError("second-wave recommendation not found")
        recommendation = self._recommendation_with_candidate_profile(recommendation, payload)
        profile = str(payload.get("profile") or "")
        if not profile:
            params_hash_value = str(payload.get("params_hash") or "").strip()
            profile = f"candidate_{params_hash_value}" if params_hash_value else "best_second_wave"
        self._assert_profile_quality(recommendation, profile, payload)
        operator = str(payload.get("operator") or "gui")
        reason = str(payload.get("reason") or f"apply second-wave profile {profile}")
        config = GuiConfigStore(self.config_path).load()
        applied = apply_strategy_profile(
            self._registry_root(config),
            recommendation,
            profile,
            strategy="second_wave",
            operator=operator,
            reason=reason,
            quality_gate=_second_wave_quality_gate(recommendation, payload),
        )
        result = {"applied": applied, "latest": self.latest()}
        if bool(payload.get("screen")):
            result["screening"] = self._screening_preview(recommendation, profile)
        return result

    def _registry_root(self, config: dict[str, Any]) -> Path:
        explicit = str(config.get("parameter_registry_root") or "").strip()
        return Path(explicit) if explicit else self.project_root / "data" / "parameter_registry"

    def _assert_profile_quality(self, recommendation: dict[str, Any], profile_name: str, payload: dict[str, Any] | None = None) -> None:
        profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
        profile = profiles.get(profile_name)
        if not isinstance(profile, dict):
            raise ValueError(f"unknown second_wave profile: {profile_name}")
        flags = _second_wave_quality_flags(profile, _second_wave_quality_gate(recommendation, payload))
        if flags:
            raise ValueError(f"second_wave profile failed quality gate: {', '.join(flags)}")

    def _active_profile(self, config: dict[str, Any]) -> dict[str, Any]:
        active = self._active_params(config)
        params = active["params"]
        payload = active.get("payload") if isinstance(active.get("payload"), dict) else {}
        metrics = payload.get("backtest_metrics") if isinstance(payload.get("backtest_metrics"), dict) else {}
        if not params:
            return {
                "profile_name": "active_registry",
                "strategy": "second_wave",
                "accepted": False,
                "fallback": "legacy_lifecycle",
                "status_label": _active_second_wave_status_label(active["reject_reasons"]),
                "reject_reasons": list(active["reject_reasons"]),
                "quality_flags": list(active["quality_flags"]),
                "source_path": str(active["source_path"]) if active["source_path"] else "",
            }
        return {
            "profile_name": "active_registry",
            "strategy": "second_wave",
            "accepted": True,
            "fallback": "",
            "status_label": "当前二波参数已通过审计",
            "reject_reasons": [],
            "quality_flags": [],
            "params_hash": second_wave_params_hash(params),
            "params": params,
            "source_path": str(active["source_path"]) if active["source_path"] else "",
            "source_run_id": str(payload.get("source_run_id") or ""),
            "profile_name_applied": str(payload.get("profile_name") or ""),
            "version_id": str(payload.get("version_id") or ""),
            "applied_by": str(payload.get("applied_by") or ""),
            "applied_at": str(payload.get("applied_at") or ""),
            "backtest_metrics": dict(metrics),
            "profile_quality_gate": dict(payload.get("profile_quality_gate") or {}),
            "risk_flags": list(payload.get("risk_flags") or []),
        }

    def _active_screening(self, config: dict[str, Any], recommendation: dict[str, Any]) -> dict[str, Any] | None:
        active = self._active_params(config)
        params = active["params"]
        if not params:
            return None
        from themeflow.second_wave.materialized import read_second_wave_snapshot

        snapshot = read_second_wave_snapshot(self.project_root)
        if str(snapshot.get("status") or "") != "ready":
            return None
        return {
            "status": "ready",
            "strategy": "second_wave",
            "profile_name": str(snapshot.get("profile_name") or "active_registry"),
            "run_id": str(recommendation.get("run_id") or ""),
            "applied_params_hash": str(snapshot.get("params_hash") or ""),
            "active_params_path": str(active.get("source_path") or ""),
            "source": dict(snapshot.get("source_revision") or {}),
            "input_count": int(snapshot.get("input_count") or 0),
            "selected_count": int(snapshot.get("selected_count") or 0),
            "rejected_by": dict(snapshot.get("rejected_by") or {}),
            "rejected_by_primary": dict(snapshot.get("rejected_by_primary") or {}),
            "selected_signals": [item for item in snapshot.get("rows") or [] if isinstance(item, dict)],
            "screening_filters": {
                "dormancy_days_min": params.get("dormancy_days_min"),
                "min_event_reaction_rs": params.get("min_event_reaction_rs"),
                "chip_cooling_min": params.get("chip_cooling_min"),
                "effective_min": params.get("effective_min"),
                "historical_hit_min": params.get("historical_hit_min"),
                "second_wave_score_threshold": params.get("second_wave_score_threshold"),
            },
            "generated_at": str(snapshot.get("generated_at") or ""),
            "source_as_of": str(snapshot.get("source_as_of") or ""),
            "next_refresh_at": str(snapshot.get("next_refresh_at") or ""),
        }


    def _active_params(self, config: dict[str, Any]) -> dict[str, Any]:
        root = self._registry_root(config) / "strategies" / "second_wave"
        first_rejected: dict[str, Any] | None = None
        for name in ("active.json", "current.json"):
            path = root / name
            payload = _read_json(path)
            if isinstance(payload, dict) and payload:
                audit = audit_active_second_wave_profile(payload)
                result = {
                    "params": dict(audit.get("params") or {}),
                    "source_path": path,
                    "payload": payload,
                    "reject_reasons": list(audit.get("reject_reasons") or []),
                    "quality_flags": list(audit.get("quality_flags") or []),
                    "accepted": bool(audit.get("accepted")),
                }
                if result["accepted"]:
                    return result
                if first_rejected is None:
                    first_rejected = result
        if first_rejected is not None:
            return first_rejected
        return {
            "params": {},
            "source_path": None,
            "payload": {},
            "reject_reasons": ["active_profile_missing"],
            "quality_flags": [],
            "accepted": False,
        }

    @staticmethod
    def _latest_recommendation(reports_root: Path) -> Path | None:
        root = reports_root / "backtest" / "second_wave"
        if not root.exists():
            return None
        candidates = sorted(root.glob("*/second_wave_recommendation.json"))
        if not candidates:
            direct = root / "second_wave_recommendation.json"
            return direct if direct.exists() else None
        return candidates[-1]

    @staticmethod
    def _result_rows(recommendation: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        rows = recommendation.get("top_candidates") if isinstance(recommendation.get("top_candidates"), list) else []
        result: list[dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
            result.append({
                "rank": int(item.get("rank") or item.get("recommendation_rank") or len(result) + 1),
                "params_hash": item.get("params_hash", ""),
                "score": item.get("score", 0),
                "avg_leader_excess": item.get("avg_leader_excess", metrics.get("avg_leader_excess", 0)),
                "avg_sector_excess": item.get("avg_sector_excess", metrics.get("avg_sector_excess", 0)),
                "mean_excess_return": item.get("mean_excess_return", metrics.get("mean_excess_return", metrics.get("avg_primary_excess", 0))),
                "avg_excess_return": item.get("avg_excess_return", metrics.get("avg_excess_return", metrics.get("avg_primary_excess", 0))),
                "total_excess_return": item.get("total_excess_return", metrics.get("total_excess_return", 0)),
                "win_rate": item.get("win_rate", metrics.get("win_rate", metrics.get("hit_rate", 0))),
                "resurrection_precision": item.get("resurrection_precision", metrics.get("resurrection_precision", 0)),
                "resurrection_recall": item.get("resurrection_recall", metrics.get("resurrection_recall", 0)),
                "fake_rebound_filter_rate": item.get("fake_rebound_filter_rate", metrics.get("fake_rebound_filter_rate", 0)),
                "missed_count": item.get("missed_count", metrics.get("missed_count", 0)),
                "max_drawdown": item.get("max_drawdown", metrics.get("max_drawdown", 0)),
                "sample_count": item.get("sample_count", metrics.get("sample_count", 0)),
                "usable_count": item.get("usable_count", metrics.get("usable_count", 0)),
                "selected_count": item.get("selected_count", metrics.get("selected_count", 0)),
                "trade_count": item.get("trade_count", _second_wave_trade_stats(item).get("trade_count", 0)),
                "trade_stats": _second_wave_trade_stats(item),
                "trades": _second_wave_trades(item),
                "risk_flags": _second_wave_risk_flags(item, quality_gate or _second_wave_quality_gate(recommendation)),
                "can_apply": _second_wave_can_apply(item, quality_gate or _second_wave_quality_gate(recommendation)),
                "params": dict(item.get("params") or {}),
                "missed_attribution": _second_wave_missed_attribution(item),
                "filter_waterfall": _second_wave_filter_waterfall(item),
                "primary_rejection": _second_wave_primary_rejection(item),
            })
        return result

    @staticmethod
    def _profile_cards(recommendation: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
        candidate_by_hash = _second_wave_candidates_by_hash(recommendation)
        cards: list[dict[str, Any]] = []
        card_by_hash: dict[str, dict[str, Any]] = {}
        for name, profile in profiles.items():
            if not isinstance(profile, dict):
                continue
            metrics = profile.get("metrics") if isinstance(profile.get("metrics"), dict) else {}
            params_hash_value = str(profile.get("params_hash") or "")
            candidate = candidate_by_hash.get(params_hash_value, {})
            card = {
                "profile_name": name,
                "profile_names": [name],
                "label": _second_wave_profile_label(name),
                "profile_labels": [_second_wave_profile_label(name)],
                "params_hash": params_hash_value,
                "run_id": recommendation.get("run_id", ""),
                "backtest_started_at": profile.get("backtest_started_at") or recommendation.get("backtest_started_at", ""),
                "backtest_finished_at": profile.get("backtest_finished_at") or recommendation.get("backtest_finished_at", ""),
                "backtest_start_date": profile.get("backtest_start_date") or recommendation.get("backtest_start_date", ""),
                "backtest_end_date": profile.get("backtest_end_date") or recommendation.get("backtest_end_date", ""),
                "horizons": list(profile.get("horizons") or recommendation.get("horizons") or []),
                "score": profile.get("score", 0),
                "avg_leader_excess": profile.get("avg_leader_excess", metrics.get("avg_leader_excess", 0)),
                "avg_sector_excess": profile.get("avg_sector_excess", metrics.get("avg_sector_excess", 0)),
                "mean_excess_return": profile.get("mean_excess_return", metrics.get("mean_excess_return", candidate.get("mean_excess_return", 0))),
                "avg_excess_return": profile.get("avg_excess_return", metrics.get("avg_excess_return", candidate.get("avg_excess_return", 0))),
                "total_excess_return": profile.get("total_excess_return", metrics.get("total_excess_return", candidate.get("total_excess_return", 0))),
                "win_rate": profile.get("win_rate", metrics.get("win_rate", candidate.get("win_rate", 0))),
                "resurrection_precision": profile.get("resurrection_precision", metrics.get("resurrection_precision", 0)),
                "resurrection_recall": profile.get("resurrection_recall", metrics.get("resurrection_recall", 0)),
                "fake_rebound_filter_rate": profile.get("fake_rebound_filter_rate", metrics.get("fake_rebound_filter_rate", 0)),
                "max_drawdown": profile.get("max_drawdown", metrics.get("max_drawdown", 0)),
                "sample_count": profile.get("sample_count", metrics.get("sample_count", 0)),
                "usable_count": profile.get("usable_count", metrics.get("usable_count", 0)),
                "selected_count": profile.get("selected_count", metrics.get("selected_count", candidate.get("selected_count", 0))),
                "trade_count": profile.get("trade_count", _second_wave_trade_stats(profile or candidate).get("trade_count", 0)),
                "trade_stats": _second_wave_trade_stats(profile) or _second_wave_trade_stats(candidate),
                "trades": _second_wave_trades(profile) or _second_wave_trades(candidate),
                "risk_flags": _second_wave_risk_flags(profile, quality_gate or _second_wave_quality_gate(recommendation)),
                "can_apply": _second_wave_can_apply(profile, quality_gate or _second_wave_quality_gate(recommendation)),
                "params": dict(profile.get("params") or {}),
                "missed_attribution": _second_wave_missed_attribution(profile) or _second_wave_missed_attribution(candidate),
                "filter_waterfall": _second_wave_filter_waterfall(profile) or _second_wave_filter_waterfall(candidate),
                "primary_rejection": _second_wave_primary_rejection(profile) or _second_wave_primary_rejection(candidate),
            }
            if params_hash_value and params_hash_value in card_by_hash:
                existing = card_by_hash[params_hash_value]
                existing["profile_names"].append(name)
                existing["profile_labels"].append(_second_wave_profile_label(name))
                existing["label"] = " / ".join(existing["profile_labels"])
                existing["can_apply"] = bool(existing.get("can_apply")) and bool(card.get("can_apply"))
                for flag in card.get("risk_flags") or []:
                    if flag not in existing["risk_flags"]:
                        existing["risk_flags"].append(flag)
                continue
            cards.append(card)
            if params_hash_value:
                card_by_hash[params_hash_value] = card
        return cards

    def _screening_preview(self, recommendation: dict[str, Any], profile_name: str) -> dict[str, Any]:
        profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
        profile = profiles.get(profile_name) if isinstance(profiles.get(profile_name), dict) else {}
        params = profile.get("params") if isinstance(profile.get("params"), dict) else {}
        return self._screening_preview_for_params(
            params,
            profile_name=profile_name,
            run_id=str(recommendation.get("run_id") or ""),
            applied_params_hash=str(profile.get("params_hash") or ""),
        )

    def _screening_preview_for_params(
        self,
        params: dict[str, Any],
        profile_name: str,
        run_id: str = "",
        applied_params_hash: str = "",
        source_path: str = "",
    ) -> dict[str, Any]:
        source = self._current_screening_source()
        selected = select_second_wave_rows(source["signals"], params)
        status = "ready"
        if selected["input_count"] <= 0:
            status = "no_live_second_wave_inputs"
        elif selected["selected_count"] <= 0:
            status = "ready_no_selection"
        return {
            "status": status,
            "strategy": "second_wave",
            "profile_name": profile_name,
            "run_id": run_id,
            "applied_params_hash": applied_params_hash,
            "active_params_path": source_path,
            "source": source["source"],
            "input_count": selected["input_count"],
            "selected_count": selected["selected_count"],
            "rejected_by": selected["rejected_by"],
            "rejected_by_primary": selected["rejected_by_primary"],
            "selected_signals": [_signal_summary(row) for row in selected["selected_rows"][:80]],
            "screening_filters": {
                "dormancy_days_min": params.get("dormancy_days_min"),
                "min_event_reaction_rs": params.get("min_event_reaction_rs"),
                "chip_cooling_min": params.get("chip_cooling_min"),
                "effective_min": params.get("effective_min"),
                "historical_hit_min": params.get("historical_hit_min"),
                "second_wave_score_threshold": params.get("second_wave_score_threshold"),
            },
        }

    def _current_screening_source(self) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        current = _current_formal_signal_source(reports_root)
        source = current["source"]
        raw_signals = [row for row in source.get("signals") or [] if isinstance(row, dict)]
        feature_context = load_second_wave_feature_context(self.project_root, config)
        normalized: list[dict[str, Any]] = []
        for row in raw_signals:
            item = normalize_second_wave_signal(row, feature_context=feature_context)
            if not item:
                item = self._live_second_wave_candidate(row, feature_context)
            if item:
                normalized.append(item)
        return {
            "source": {
                **_source_identity(source),
                "signals_count": len(raw_signals),
                "candidate_input_count": len(normalized),
            },
            "signals": normalized,
        }

    def _live_second_wave_candidate(self, signal: dict[str, Any], feature_context: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
        features = dict(signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {})
        details = [item for item in signal.get("evidence_details") or [] if isinstance(item, dict)]
        context = _second_wave_context_for_signal(signal, feature_context)
        event_reaction = _max_metric(features, "event_reaction", _detail_number(details, "event_reaction", "avg_abnormal_return"))
        event_breadth = _max_metric(features, "event_breadth", features.get("breadth"), _detail_number(details, "event_reaction", "breadth"))
        second_wave_score = _max_metric(features, "second_wave_score")
        chip_cooling = _max_metric(features, "chip_cooling", features.get("chip_cooling_score"), _detail_number(details, "chip_cooling", "chip_cooling_score"))
        effective_score = _max_metric(signal, "effective_score", features.get("effective_score"), _detail_number(details, "effectiveness", "effective_score"))
        historical_hit_rate = _max_metric(signal, "historical_hit_rate", features.get("historical_hit_rate"), _detail_number(details, "effectiveness", "historical_hit_rate"))
        if max(second_wave_score, event_reaction, chip_cooling, effective_score, historical_hit_rate) <= 0.0:
            return None
        dormancy_raw = features.get("dormancy_days") if features.get("dormancy_days") not in (None, "") else signal.get("dormancy_days")
        if dormancy_raw in (None, "") and context.get("dormancy_days") not in (None, ""):
            dormancy_raw = context.get("dormancy_days")
        dormancy_missing = bool(signal.get("dormancy_days_missing")) or dormancy_raw in (None, "")
        if chip_cooling <= 0.0 and not dormancy_missing and _to_float(dormancy_raw) > 0.0:
            chip_cooling = min(1.0, max(0.0, _to_float(dormancy_raw) / 90.0))
        context_sources = _string_list(signal.get("feature_context_sources"))
        if context and str(context.get("source") or "") not in context_sources:
            context_sources.append(str(context.get("source") or "feature_context"))
        event_time = str(features.get("event_time") or _detail_event_time(details) or signal.get("triggered_at") or signal.get("timestamp") or "").strip()
        sample_scope = "fake_rebound" if str(signal.get("to_state") or "") == "fake_rebound" else "dormant_candidate"
        live_features = {
            **features,
            "source_type": "live_signal",
            "second_wave_score": second_wave_score,
            "event_reaction": event_reaction,
            "event_breadth": event_breadth,
            "breadth": event_breadth,
            "chip_cooling": chip_cooling,
            "effective_score": effective_score,
            "historical_hit_rate": historical_hit_rate,
            "dormancy_days": int(_to_float(dormancy_raw)),
        }
        return {
            "signal_id": str(signal.get("signal_id") or ""),
            "theme_id": str(signal.get("theme_id") or ""),
            "theme_name": str(signal.get("theme_name") or ""),
            "display_name": _display_name_from_payload(signal),
            "concepts": list(signal.get("concepts") or []),
            "industries": list(signal.get("industries") or []),
            "subtheme_signature": str(signal.get("subtheme_signature") or "generic"),
            "signal_type": str(signal.get("signal_type") or ""),
            "priority": str(signal.get("priority") or ""),
            "from_state": str(signal.get("from_state") or ""),
            "to_state": str(signal.get("to_state") or ""),
            "sample_scope": sample_scope,
            "triggered_at": str(signal.get("triggered_at") or signal.get("timestamp") or ""),
            "ranking_score": _to_float(signal.get("ranking_score")),
            "confidence": _to_float(signal.get("confidence")),
            "expected_horizon": str(signal.get("expected_horizon") or ""),
            "why_now": str(signal.get("why_now") or ""),
            "leader_pool": _string_list(signal.get("leader_pool")) or _string_list(context.get("leader_pool")),
            "sector_equal_pool": _string_list(signal.get("sector_equal_pool")) or _string_list(context.get("sector_equal_pool")),
            "evidence_ids": list(signal.get("evidence_ids") or []),
            "counter_evidence_ids": list(signal.get("counter_evidence_ids") or []),
            "evidence_details": details,
            "failure_condition": list(signal.get("failure_condition") or []),
            "second_wave_score": second_wave_score,
            "event_reaction": event_reaction,
            "event_breadth": event_breadth,
            "event_confirmed_count": int(_max_metric(features, "event_confirmed_count", features.get("confirmed_count"))),
            "event_time": event_time,
            "chip_cooling": chip_cooling,
            "dormancy_days": int(_to_float(dormancy_raw)),
            "dormancy_days_missing": dormancy_missing,
            "effective_score": effective_score,
            "historical_hit_rate": historical_hit_rate,
            "history_sample_size": int(_max_metric(features, "history_sample_size", features.get("sample_size"), _detail_number(details, "effectiveness", "sample_size"))),
            "attention_release": _boolish_metric(features.get("attention_release") if features.get("attention_release") is not None else features.get("competition_release")),
            "blocked": bool(features.get("blocked", False)),
            "capital_share": _to_float(features.get("capital_share")),
            "theme_rank": int(_to_float(features.get("theme_rank")) or 999),
            "pre_runup": _max_metric(features, "pre_runup", features.get("max_pre_runup"), _detail_number(details, "event_reaction", "max_pre_runup")),
            "leader_drawdown": _to_float(features.get("leader_drawdown")),
            "feature_quality": str(signal.get("feature_quality") or "live"),
            "feature_context_sources": context_sources,
            "legacy_feature_fallback": bool(signal.get("legacy_feature_fallback")),
            "ranking_features": live_features,
            "source_path": str(signal.get("_source_path") or signal.get("source_path") or ""),
            "source_type": "live_signal",
        }

    @staticmethod
    def _recommendation_with_candidate_profile(recommendation: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        params_hash_value = str(payload.get("params_hash") or "").strip()
        if not params_hash_value:
            return recommendation
        candidate = _second_wave_candidates_by_hash(recommendation).get(params_hash_value)
        if not isinstance(candidate, dict):
            raise ValueError(f"unknown second-wave candidate params_hash: {params_hash_value}")
        cloned = dict(recommendation)
        profiles = dict(cloned.get("profiles") if isinstance(cloned.get("profiles"), dict) else {})
        profile_name = f"candidate_{params_hash_value}"
        metrics = candidate.get("metrics") if isinstance(candidate.get("metrics"), dict) else {}
        profiles[profile_name] = {
            "profile_name": profile_name,
            "strategy": "second_wave",
            "params_hash": params_hash_value,
            "params": dict(candidate.get("params") or {}),
            "score": candidate.get("score", 0),
            "second_wave_score": candidate.get("second_wave_score", candidate.get("score", 0)),
            "metrics": metrics,
            "walk_forward": dict(candidate.get("walk_forward") or {}),
            "risk_flags": _second_wave_risk_flags(candidate, _second_wave_quality_gate(recommendation, payload)),
            "can_apply": _second_wave_can_apply(candidate, _second_wave_quality_gate(recommendation, payload)),
            "rank": candidate.get("rank", candidate.get("recommendation_rank", 0)),
            "avg_leader_excess": candidate.get("avg_leader_excess", metrics.get("avg_leader_excess", 0)),
            "avg_sector_excess": candidate.get("avg_sector_excess", metrics.get("avg_sector_excess", 0)),
            "mean_excess_return": candidate.get("mean_excess_return", metrics.get("mean_excess_return", metrics.get("avg_primary_excess", 0))),
            "avg_excess_return": candidate.get("avg_excess_return", metrics.get("avg_excess_return", metrics.get("avg_primary_excess", 0))),
            "total_excess_return": candidate.get("total_excess_return", metrics.get("total_excess_return", 0)),
            "win_rate": candidate.get("win_rate", metrics.get("win_rate", metrics.get("hit_rate", 0))),
            "resurrection_precision": candidate.get("resurrection_precision", metrics.get("resurrection_precision", 0)),
            "resurrection_recall": candidate.get("resurrection_recall", metrics.get("resurrection_recall", 0)),
            "fake_rebound_filter_rate": candidate.get("fake_rebound_filter_rate", metrics.get("fake_rebound_filter_rate", 0)),
            "missed_count": candidate.get("missed_count", metrics.get("missed_count", 0)),
            "max_drawdown": candidate.get("max_drawdown", metrics.get("max_drawdown", 0)),
            "sample_count": candidate.get("sample_count", metrics.get("sample_count", 0)),
            "usable_count": candidate.get("usable_count", metrics.get("usable_count", 0)),
            "selected_count": candidate.get("selected_count", metrics.get("selected_count", 0)),
            "trade_count": candidate.get("trade_count", _second_wave_trade_stats(candidate).get("trade_count", 0)),
            "trade_stats": _second_wave_trade_stats(candidate),
            "trades": _second_wave_trades(candidate),
            "missed_attribution": _second_wave_missed_attribution(candidate),
            "filter_waterfall": _second_wave_filter_waterfall(candidate),
            "primary_rejection": _second_wave_primary_rejection(candidate),
            "profile_quality_gate": _second_wave_quality_gate(recommendation, payload),
        }
        cloned["profiles"] = profiles
        return cloned


class GuiSignalService:
    ALLOWED_SOURCES = {"official", "discovery", "second_wave"}
    ALLOWED_PRIORITIES = {"ALL", "P0", "P1", "P2", "P4"}
    MAX_PAGE_SIZE = 200

    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def query(
        self,
        source: str = "official",
        priority: str = "ALL",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        selected_source = str(source or "official").strip().lower()
        selected_priority = str(priority or "ALL").strip().upper()
        try:
            selected_page = int(page)
            selected_page_size = int(page_size)
        except (TypeError, ValueError) as exc:
            raise ValueError("page and page_size must be integers") from exc
        if selected_source not in self.ALLOWED_SOURCES:
            raise ValueError(f"unknown signal source: {selected_source}")
        if selected_priority not in self.ALLOWED_PRIORITIES:
            raise ValueError(f"unknown signal priority: {selected_priority}")
        if selected_page < 1:
            raise ValueError("page must be >= 1")
        if selected_page_size < 1 or selected_page_size > self.MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {self.MAX_PAGE_SIZE}")

        rows, source_revision, summarizer, source_meta = self._rows(selected_source)
        total_count = len(rows)
        filtered = rows if selected_priority == "ALL" else [
            row for row in rows if str(row.get("priority") or "").upper() == selected_priority
        ]
        start = (selected_page - 1) * selected_page_size
        page_rows = filtered[start:start + selected_page_size]
        return {
            "source": selected_source,
            "priority": selected_priority,
            "page": selected_page,
            "page_size": selected_page_size,
            "total_count": total_count,
            "filtered_count": len(filtered),
            "rows": [summarizer(row) for row in page_rows],
            "source_revision": source_revision,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **source_meta,
        }

    def _rows(self, source: str) -> tuple[list[dict[str, Any]], dict[str, Any], Callable[[dict[str, Any]], dict[str, Any]], dict[str, Any]]:
        if source == "second_wave":
            from themeflow.second_wave.materialized import read_second_wave_refresh_status, read_second_wave_snapshot

            snapshot = read_second_wave_snapshot(self.project_root)
            refresh_status = read_second_wave_refresh_status(self.project_root)
            snapshot_rows = [item for item in snapshot.get("rows") or [] if isinstance(item, dict)]
            rows = _dedupe_current_signals(snapshot_rows)
            source_revision = snapshot.get("source_revision") if isinstance(snapshot.get("source_revision"), dict) else {}
            source_meta = {
                "snapshot_status": str(snapshot.get("status") or "unavailable"),
                "snapshot_input_count": int(snapshot.get("input_count") or 0),
                "snapshot_selected_count": int(snapshot.get("selected_count") or 0),
                "snapshot_generated_at": str(snapshot.get("generated_at") or ""),
                "source_as_of": str(snapshot.get("source_as_of") or ""),
                "next_refresh_at": str(snapshot.get("next_refresh_at") or ""),
                "refresh_status": refresh_status,
            }
            return rows, dict(source_revision), _signal_summary, source_meta

        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        current = _current_formal_signal_source(reports_root)
        if source == "official":
            return list(current["signals"]), _source_identity(current["source"]), _signal_summary, {}
        snapshot = current["view_snapshot"] if isinstance(current.get("view_snapshot"), dict) else {}
        candidates = [
            item for item in snapshot.get("signal_candidates") or []
            if isinstance(item, dict) and item.get("candidate_type") == "theme_discovery"
        ]
        market_source = current["latest_intraday"] if current["latest_intraday"].get("snapshot") else current["source"]
        return _dedupe_current_signals(candidates), _source_identity(market_source), _candidate_summary, {}



class GuiThemeDetailService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def theme_detail(self, theme_id: str) -> dict[str, Any]:
        signals = sorted(
            [item for item in self._all_signals() if str(item.get("theme_id") or "") == theme_id],
            key=_signal_sort_key,
        )
        latest_signal = self._current_signal(theme_id) or (signals[-1] if signals else {})
        theme_meta = self._theme_meta(theme_id)
        theme_name = latest_signal.get("theme_name") or theme_meta.get("theme_name") or theme_id
        display_name = latest_signal.get("display_name") or theme_meta.get("display_name") or theme_name
        timeline = []
        timeline.extend(self._signal_events(signals))
        timeline.extend(self._state_events(theme_id))
        timeline.extend(self._pool_events(theme_id))
        timeline.extend(self._human_events(theme_id))
        timeline.sort(key=lambda item: item.get("timestamp") or "")
        return {
            "theme_id": theme_id,
            "theme_name": theme_name,
            "active_signal_source": self._active_signal_source(),
            "display_name": display_name,
            "latest_signal": _signal_summary(latest_signal) if latest_signal else {},
            "second_wave": _second_wave_summary(latest_signal),
            "timeline": timeline,
            "timeline_count": len(timeline),
            "evidence_groups": _evidence_groups(latest_signal),
            "evidence_details": _evidence_details(latest_signal),
            "pools": self._pools(latest_signal),
            "llm_reviews": _llm_reviews_for_theme(self.project_root, self.config_path, theme_id),
        }

    def _active_signal_source(self) -> dict[str, str]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        return _source_identity(_current_formal_signal_source(reports_root)["source"])

    def _current_signal(self, theme_id: str) -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        current = _current_formal_signal_source(reports_root)
        signals = [item for item in current["signals"] if str(item.get("theme_id") or "") == theme_id]
        return signals[0] if signals else {}

    def _theme_meta(self, theme_id: str) -> dict[str, str]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        dashboard_service = GuiDashboardService(self.project_root, self.config_path)
        current = _current_formal_signal_source(reports_root)
        sources = [current["source"], dashboard_service._latest_intraday(reports_root), dashboard_service._latest_daily(reports_root)]
        for source in sources:
            snapshot = source.get("snapshot") if isinstance(source.get("snapshot"), dict) else {}
            meta = _theme_meta_from_snapshot(snapshot, theme_id)
            if meta:
                return meta
        return {}

    def _all_signals(self) -> list[dict[str, Any]]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        files = []
        files.extend(sorted((reports_root / "daily").glob("*/signals.jsonl")))
        files.extend(sorted((reports_root / "intraday").glob("*/*/signals.jsonl")))
        rows: list[dict[str, Any]] = []
        for path in files:
            rows.extend(_jsonl_with_source(path))
        return rows

    @staticmethod
    def _signal_events(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        events = []
        for signal in signals:
            timestamp = str(signal.get("triggered_at") or "")
            events.append({
                "type": "signal",
                "layer": "状态层",
                "timestamp": timestamp,
                "event_time": timestamp,
                "observed_at": timestamp,
                "generated_at": "",
                "display_time_local": _local_time(timestamp),
                "source_path": str(signal.get("_source_path") or ""),
                "source_id": str(signal.get("signal_id") or ""),
                "title": f"{signal.get('priority', '')} {signal.get('signal_type', '')} {signal.get('theme_name') or signal.get('theme_id')}",
                "description": str(signal.get("why_now") or ""),
                "details": _timeline_signal_details(signal),
                "payload": _signal_summary(signal),
            })
        return events

    def _state_events(self, theme_id: str) -> list[dict[str, Any]]:
        path = self.project_root / "data" / "state" / "state_transitions.jsonl"
        events = []
        for row in _iter_jsonl(path):
            if str(row.get("theme_id") or "") != theme_id:
                continue
            from_state = row.get("from_state") or ""
            to_state = row.get("to_state") or ""
            timestamp = str(row.get("triggered_at") or row.get("timestamp") or "")
            transition = row.get("transition") if isinstance(row.get("transition"), dict) else {}
            events.append({
                "type": "state",
                "layer": "生命周期",
                "timestamp": timestamp,
                "event_time": timestamp,
                "observed_at": timestamp,
                "generated_at": "",
                "display_time_local": _local_time(timestamp),
                "source_path": str(path),
                "source_id": str(transition.get("transition_id") or row.get("signal_id") or ""),
                "title": f"{from_state} -> {to_state}",
                "description": str(row.get("trigger_type") or "state transition"),
                "details": {
                    "confidence": row.get("confidence", transition.get("confidence", 0)),
                    "evidence_count": len(transition.get("evidence_ids") or row.get("evidence_ids") or []),
                    "counter_evidence_count": len(transition.get("counter_evidence_ids") or row.get("counter_evidence_ids") or []),
                    "expected_horizon": transition.get("expected_horizon", row.get("expected_horizon", "")),
                },
                "payload": row,
            })
        return events

    def _pool_events(self, theme_id: str) -> list[dict[str, Any]]:
        path = self.project_root / "data" / "state" / "pool_changes.jsonl"
        events = []
        for row in _iter_jsonl(path):
            if str(row.get("theme_id") or "") != theme_id:
                continue
            changes = row.get("changes") if isinstance(row.get("changes"), dict) else {}
            pool = row.get("pool") or row.get("pool_name") or ("; ".join(changes.keys()) if changes else "pool")
            added = row.get("added") or _flatten_pool_changes(changes, "added")
            removed = row.get("removed") or _flatten_pool_changes(changes, "removed")
            timestamp = str(row.get("timestamp") or row.get("recorded_at") or "")
            events.append({
                "type": "pool",
                "layer": "股池层",
                "timestamp": timestamp,
                "event_time": timestamp,
                "observed_at": timestamp,
                "generated_at": "",
                "display_time_local": _local_time(timestamp),
                "source_path": str(path),
                "source_id": f"{theme_id}:{timestamp}:pool",
                "title": f"{pool} changed",
                "description": f"added: {', '.join(map(str, added[:8]))}; removed: {', '.join(map(str, removed[:8]))}",
                "details": {
                    "added_count": len(added),
                    "removed_count": len(removed),
                    "pool_names": list(changes.keys()) if changes else [pool],
                },
                "payload": row,
            })
        return events

    def _human_events(self, theme_id: str) -> list[dict[str, Any]]:
        files = list((self.project_root / "reports").glob("**/human_decisions.jsonl"))
        events = []
        for path in files:
            for row in _iter_jsonl(path):
                if str(row.get("theme_id") or "") != theme_id:
                    continue
                timestamp = str(row.get("timestamp") or "")
                events.append({
                    "type": "human",
                    "layer": "人工层",
                    "timestamp": timestamp,
                    "event_time": timestamp,
                    "observed_at": timestamp,
                    "generated_at": "",
                    "display_time_local": _local_time(timestamp),
                    "source_path": str(path),
                    "source_id": str(row.get("decision_id") or row.get("signal_id") or ""),
                    "title": str(row.get("action") or "human decision"),
                    "description": str(row.get("reason") or ""),
                    "details": {"confidence": row.get("confidence", 0), "operator": row.get("operator", "")},
                    "payload": row,
                })
        return events

    def _pools(self, latest_signal: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        config = GuiConfigStore(self.config_path).load()
        universe = MarketUniverse.from_market_root(Path(config.get("market_root") or ""))
        return {
            "leader_pool": _enrich_codes(latest_signal.get("leader_pool") or [], universe, "leader_pool"),
            "sector_equal_pool": _enrich_codes(latest_signal.get("sector_equal_pool") or [], universe, "sector_equal_pool"),
            "core_pool": _enrich_codes(latest_signal.get("core_pool") or [], universe, "core_pool"),
            "watch_pool": _enrich_codes(latest_signal.get("watch_pool") or [], universe, "watch_pool"),
        }

    def _latest_daily(self, reports_root: Path) -> dict[str, Any]:
        return _latest_daily_report(reports_root)

    def _latest_intraday(self, reports_root: Path) -> dict[str, Any]:
        return _latest_intraday_report(reports_root)


class GuiHumanReviewService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def review_queue(self) -> dict[str, Any]:
        signals = self._current_signals()
        decisions = self._decisions()
        latest_by_signal = self._latest_decision_by_signal(decisions)
        pre_reviews = _latest_llm_pre_reviews(self._reports_root())
        rows = []
        for signal in signals:
            summary = _signal_summary(signal)
            decision = latest_by_signal.get(str(summary.get("signal_id") or ""))
            signal_id = str(summary.get("signal_id") or "")
            rows.append({
                **summary,
                "source_path": str(signal.get("_source_path") or ""),
                "expires_at": signal.get("expires_at", ""),
                "review_status": "reviewed" if decision else "pending",
                "latest_decision": decision or {},
                "llm_pre_review": pre_reviews.get(signal_id) or pre_reviews.get(str(summary.get("theme_id") or "")) or {},
            })
        current = _current_formal_signal_source(self._reports_root())
        return {
            "ledger_path": str(self.ledger_path()),
            "current_signal_source": _source_identity(current["source"]),
            "actions": sorted(REVIEW_ACTIONS),
            "workload": self._workload(rows),
            "signals": rows,
            "decisions": decisions[-100:],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def record_decision(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "").strip()
        theme_id = str(payload.get("theme_id") or "").strip()
        signal_id = str(payload.get("signal_id") or "").strip() or None
        reason = str(payload.get("reason") or "").strip()
        operator = str(payload.get("operator") or "gui").strip() or "gui"
        if action not in REVIEW_ACTIONS:
            raise ValueError(f"unsupported human action: {action}")
        if not theme_id:
            raise ValueError("theme_id is required")
        if not reason:
            raise ValueError("reason is required")
        override_fields = payload.get("override_fields") if isinstance(payload.get("override_fields"), dict) else {}
        linked = payload.get("linked_evidence_ids")
        linked_evidence_ids = [str(item) for item in linked] if isinstance(linked, list) else []
        decision = HumanControlPlane(self.ledger_path()).record(
            action=action,
            theme_id=theme_id,
            signal_id=signal_id,
            reason=reason,
            operator=operator,
            confidence=float(payload.get("confidence", 1.0)),
            size_hint=str(payload.get("size_hint") or ""),
            override_fields=override_fields,
            linked_evidence_ids=linked_evidence_ids,
        )
        return {"decision": decision.to_dict(), "ledger_path": str(self.ledger_path())}

    def ledger_path(self) -> Path:
        reports_root = self._reports_root()
        return reports_root / "daily" / "human_decisions.jsonl"

    def _reports_root(self) -> Path:
        config = GuiConfigStore(self.config_path).load()
        return Path(config.get("reports_root") or self.project_root / "reports")

    def _current_signals(self) -> list[dict[str, Any]]:
        reports_root = self._reports_root()
        files: list[Path] = []
        day = _latest_child(reports_root / "daily")
        if day:
            files.append(day / "signals.jsonl")
        intraday_day = _latest_child(reports_root / "intraday")
        intraday_slot = _latest_child(intraday_day) if intraday_day else None
        if intraday_slot:
            files.append(intraday_slot / "signals.jsonl")
        by_id: dict[str, dict[str, Any]] = {}
        ordered: list[str] = []
        for path in files:
            if not path.exists():
                continue
            for row in _jsonl_with_source(path):
                signal_id = str(row.get("signal_id") or "")
                if not signal_id:
                    signal_id = f"{row.get('theme_id', '')}:{row.get('priority', '')}:{len(ordered)}"
                if signal_id not in by_id:
                    ordered.append(signal_id)
                by_id[signal_id] = row
        return [by_id[signal_id] for signal_id in ordered]

    def _decisions(self) -> list[dict[str, Any]]:
        reports_root = self._reports_root()
        paths = sorted(reports_root.glob("**/human_decisions.jsonl"))
        ledger = self.ledger_path()
        if ledger.exists() and ledger not in paths:
            paths.append(ledger)
        rows: list[dict[str, Any]] = []
        for path in paths:
            for row in _read_jsonl(path, limit=100000):
                if isinstance(row, dict):
                    rows.append({**row, "_source_path": str(path)})
        rows.sort(key=lambda item: str(item.get("timestamp") or ""))
        return rows

    @staticmethod
    def _latest_decision_by_signal(decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        latest: dict[str, dict[str, Any]] = {}
        for decision in decisions:
            signal_id = str(decision.get("signal_id") or "")
            if signal_id:
                latest[signal_id] = decision
        return latest

    @staticmethod
    def _workload(rows: list[dict[str, Any]]) -> dict[str, Any]:
        pending = [row for row in rows if row.get("review_status") == "pending"]
        reviewed = [row for row in rows if row.get("review_status") == "reviewed"]
        priority_pending = {"P0": 0, "P1": 0, "P2": 0, "P4": 0, "WATCH": 0}
        for row in pending:
            priority = str(row.get("priority") or "WATCH")
            priority_pending[priority] = priority_pending.get(priority, 0) + 1
        now = datetime.now(timezone.utc)
        expired_pending = 0
        for row in pending:
            expires_at = _parse_time(row.get("expires_at"))
            if expires_at and expires_at < now:
                expired_pending += 1
        approved_actions = {"approve_signal", "upgrade_priority"}
        rejected_actions = {"reject_signal", "downgrade_priority", "force_watch", "mark_false_positive"}
        return {
            "total_signals": len(rows),
            "pending_count": len(pending),
            "reviewed_count": len(reviewed),
            "approved_count": sum(1 for row in reviewed if row.get("latest_decision", {}).get("action") in approved_actions),
            "rejected_count": sum(1 for row in reviewed if row.get("latest_decision", {}).get("action") in rejected_actions),
            "expired_pending_count": expired_pending,
            "priority_pending": priority_pending,
        }


class GuiLLMReviewService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def record_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        theme_id = str(payload.get("theme_id") or "").strip()
        if not theme_id:
            raise ValueError("theme_id is required")
        config = GuiConfigStore(self.config_path).load()
        routes_path = _llm_routes_path(self.project_root, self.config_path, config)
        if not routes_path.exists():
            raise ValueError(f"llm routes config not found: {routes_path}")
        detail = GuiThemeDetailService(self.project_root, self.config_path).theme_detail(theme_id)
        task = self._select_task(payload, detail, routes_path)
        prompt_payload = self._prompt_payload(detail)
        prompt = (
            "You are reviewing a ThemeFlow theme as a non-triggering analyst. "
            "Explain the state, challenge weak evidence, and identify what a human should verify. "
            "You must not output direct BUY/P0/P1 instructions or trigger state changes.\n"
            + json.dumps(prompt_payload, ensure_ascii=False, indent=2)
        )
        response = load_llm_router(routes_path).call(task, prompt)
        structured = _structured_llm_review(response)
        latest_signal = detail.get("latest_signal") if isinstance(detail.get("latest_signal"), dict) else {}
        review = {
            "review_id": f"llm_{uuid4().hex[:12]}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "theme_id": theme_id,
            "theme_name": detail.get("theme_name") or theme_id,
            "display_name": (latest_signal or {}).get("display_name") or detail.get("theme_name") or theme_id,
            "task": task,
            "source_signal_id": (latest_signal or {}).get("signal_id", ""),
            "prompt_summary": {
                "latest_state": {
                    "from_state": (latest_signal or {}).get("from_state", ""),
                    "to_state": (latest_signal or {}).get("to_state", ""),
                    "priority": (latest_signal or {}).get("priority", ""),
                },
                "second_wave_stage": (detail.get("second_wave") or {}).get("stage", ""),
                "evidence_count": len(detail.get("evidence_details") or []),
                "timeline_count": detail.get("timeline_count", 0),
            },
            "prompt": prompt,
            "response": response,
            "structured": structured,
            "can_trigger_state": False,
            "notes": "LLM review is evidence/explanation only; state changes remain controlled by market evidence and human review.",
        }
        ledger = self.ledger_path()
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(review, ensure_ascii=False) + "\n")
        return {"review": review, "ledger_path": str(ledger)}

    def auto_review(self, limit: int = 5, source: str = "auto") -> dict[str, Any]:
        config = GuiConfigStore(self.config_path).load()
        routes_path = _llm_routes_path(self.project_root, self.config_path, config)
        summary = summarize_llm_config(routes_path, llm_can_trigger_state=False)
        if summary.get("status") == "dry_run":
            return {
                "status": "provider_not_configured",
                "created_count": 0,
                "targets": [],
                "llm_status": summary,
                "ledger_path": str(self.ledger_path()),
            }
        targets = self._auto_review_targets(max(1, int(limit or 1)))
        reviews = []
        for target in targets:
            try:
                reviews.append(self.record_review({"theme_id": target["theme_id"], "task": target["task"], "source": source})["review"])
            except Exception as exc:  # noqa: BLE001 - batch review should preserve per-target errors
                reviews.append({"theme_id": target["theme_id"], "task": target["task"], "error": str(exc), "can_trigger_state": False})
        created_count = sum(1 for item in reviews if item.get("review_id"))
        return {
            "status": "reviewed" if created_count else "no_reviews_created",
            "created_count": created_count,
            "targets": targets,
            "reviews": reviews,
            "ledger_path": str(self.ledger_path()),
        }

    def auto_pre_review(
        self,
        limit: int = 20,
        source: str = "auto",
        external_news: bool | None = None,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        def emit(stage: str, percent: float, message: str, **extra: Any) -> None:
            if progress is None:
                return
            payload = {
                "stage": stage,
                "percent": max(0, min(100, int(round(percent)))),
                "message": message,
                **extra,
            }
            try:
                progress(payload)
            except Exception:
                pass

        def provider_error(exc: Exception, failed_task: str) -> dict[str, Any]:
            emit("provider_error", 100, f"LLM 预复核失败：{failed_task}", failed_task=failed_task, error=str(exc))
            return _llm_pre_review_provider_error(exc, failed_task, reviews, targets, summary, self.ledger_path(), news_enabled)

        emit("discover", 0, "检查 LLM 预复核配置", source=source)
        config = GuiConfigStore(self.config_path).load()
        routes_path = _llm_routes_path(self.project_root, self.config_path, config)
        summary = summarize_llm_config(routes_path, llm_can_trigger_state=False)
        if summary.get("status") == "dry_run":
            emit("done", 100, "LLM provider 未配置，预复核未执行", status="provider_not_configured")
            return {
                "status": "provider_not_configured",
                "created_count": 0,
                "targets": [],
                "llm_status": summary,
                "ledger_path": str(self.ledger_path()),
            }
        features = summary.get("features") if isinstance(summary.get("features"), dict) else {}
        if features.get("human_pre_review_enabled") is False:
            emit("done", 100, "人工预复核功能未启用", status="feature_disabled")
            return {
                "status": "feature_disabled",
                "created_count": 0,
                "targets": [],
                "llm_status": summary,
                "ledger_path": str(self.ledger_path()),
            }
        routes = summary.get("task_routes") if isinstance(summary.get("task_routes"), dict) else {}
        required = {"human_pre_review_bull", "human_pre_review_bear", "human_pre_review_synthesis"}
        missing = sorted(required - set(routes))
        if missing:
            emit("done", 100, "LLM 预复核路由缺失", status="routes_missing", missing_tasks=missing)
            return {
                "status": "routes_missing",
                "created_count": 0,
                "missing_tasks": missing,
                "targets": [],
                "llm_status": summary,
                "ledger_path": str(self.ledger_path()),
            }
        news_enabled = bool(features.get("external_news_agent_enabled", False)) if external_news is None else bool(external_news)
        local_news_paths = configured_local_news_paths(config)
        review_queue = GuiHumanReviewService(self.project_root, self.config_path).review_queue()
        limit_count = max(1, int(limit or 1))
        queue_rows = [row for row in review_queue.get("signals") or [] if isinstance(row, dict)]
        scheduler_source = str(source or "").strip().lower() == "scheduler"
        existing_keys = self._existing_pre_review_keys_for_date(datetime.now(LOCAL_TZ).date()) if scheduler_source else set()
        targets = self._pre_review_targets(review_queue, limit_count, existing_keys=existing_keys)
        emit(
            "discover",
            10,
            f"发现 {len(targets)} 个待预复核目标",
            queued_count=len(queue_rows),
            targets_count=len(targets),
            source=source,
        )
        if not targets:
            status = "already_reviewed_today" if scheduler_source and queue_rows else "no_pending_review_targets"
            stage = "skip" if status == "already_reviewed_today" else "done"
            message = "今日自动预复核已完成，暂无新增题材/信号" if status == "already_reviewed_today" else "暂无待预复核目标"
            emit(stage, 100, message, status=status, reviewed_today_count=len(existing_keys or set()))
            return {
                "status": status,
                "created_count": 0,
                "targets": [],
                "reviews": [],
                "ledger_path": str(self.ledger_path()),
                "external_news_enabled": news_enabled,
            }
        router = load_llm_router(routes_path)
        reviews = []
        total_targets = len(targets)
        for index, target in enumerate(targets, start=1):
            signal = target["signal"]
            theme_name = str(target.get("theme_name") or target.get("theme_id") or "")
            signal_id = str(target.get("signal_id") or "")

            def target_percent(fraction: float) -> float:
                return 10 + ((index - 1 + fraction) / max(1, total_targets)) * 80

            facts = _human_pre_review_fact_pack(signal)
            prompt_payload = {
                "source": source,
                "review_boundary": "Human review enhancement only. can_trigger_state must remain false.",
                "objective_facts": facts,
            }
            if news_enabled:
                emit("external_news", target_percent(0.15), f"检索本地新闻证据：{theme_name}", current=index, total=total_targets, theme_name=theme_name, signal_id=signal_id)
                reference_time = _parse_time(signal.get("triggered_at") or signal.get("timestamp")) or datetime.now(LOCAL_TZ)
                news = local_news_evidence_for_signal(
                    signal,
                    local_news_paths,
                    now=reference_time,
                    lookback_hours=48,
                    limit=8,
                )
            else:
                news = {"enabled": False, "status": "disabled", "items": []}
            prompt_payload["external_news"] = news
            emit("bull", target_percent(0.35), f"生成正方论据：{theme_name}", current=index, total=total_targets, theme_name=theme_name, signal_id=signal_id)
            try:
                bull_response = router.call("human_pre_review_bull", _human_pre_review_prompt("bull", prompt_payload))
            except Exception as exc:  # pragma: no cover - provider/network boundary
                return provider_error(exc, "human_pre_review_bull")
            bull = _structured_json_payload(bull_response, default={"arguments": []})
            emit("bear", target_percent(0.55), f"生成反方论据：{theme_name}", current=index, total=total_targets, theme_name=theme_name, signal_id=signal_id)
            try:
                bear_response = router.call("human_pre_review_bear", _human_pre_review_prompt("bear", prompt_payload))
            except Exception as exc:  # pragma: no cover - provider/network boundary
                return provider_error(exc, "human_pre_review_bear")
            bear = _structured_json_payload(bear_response, default={"arguments": []})
            prompt_payload["bull_case"] = _as_text_list(bull.get("arguments") if isinstance(bull, dict) else [])
            prompt_payload["bear_case"] = _as_text_list(bear.get("arguments") if isinstance(bear, dict) else [])
            emit("synthesis", target_percent(0.78), f"综合预复核结论：{theme_name}", current=index, total=total_targets, theme_name=theme_name, signal_id=signal_id)
            try:
                synthesis_response = router.call("human_pre_review_synthesis", _human_pre_review_prompt("synthesis", prompt_payload))
            except Exception as exc:  # pragma: no cover - provider/network boundary
                return provider_error(exc, "human_pre_review_synthesis")
            synthesis = _structured_json_payload(synthesis_response, default={"conclusion": "证据不足", "confidence": "低", "data_gaps": [], "human_checklist": []})
            structured = _human_pre_review_structured(facts, news, bull, bear, synthesis)
            review = {
                "review_id": f"pre_{uuid4().hex[:12]}",
                "review_kind": "human_pre_review",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "theme_id": str(signal.get("theme_id") or ""),
                "theme_name": str(signal.get("theme_name") or signal.get("theme_id") or ""),
                "display_name": str(signal.get("display_name") or signal.get("theme_name") or signal.get("theme_id") or ""),
                "signal_id": str(signal.get("signal_id") or ""),
                "task": "human_pre_review_synthesis",
                "source_signal_id": str(signal.get("signal_id") or ""),
                "source": source,
                "prompt_summary": {
                    "priority": signal.get("priority", ""),
        "triggered_at": signal.get("triggered_at") or signal.get("timestamp") or "",
                    "ranking_score": signal.get("ranking_score", 0),
                    "external_news_enabled": news_enabled,
                    "external_news_source": "local_news" if news_enabled else "disabled",
                    "external_news_status": news.get("status", ""),
                    "external_news_count": len(news.get("items") or []),
                    "bull_count": len(structured["bull_case"]),
                    "bear_count": len(structured["bear_case"]),
                },
                "response": {
                    "external_news": news,
                    "bull": bull,
                    "bear": bear,
                    "synthesis": synthesis,
                },
                "structured": structured,
                "can_trigger_state": False,
                "notes": "LLM pre-review belongs to Human Review. It cannot change signals, states, or parameters.",
            }
            reviews.append(review)
        if reviews:
            emit("write", 95, f"写入 {len(reviews)} 条 LLM 预复核结果", created_count=len(reviews))
            ledger = self.ledger_path()
            ledger.parent.mkdir(parents=True, exist_ok=True)
            with ledger.open("a", encoding="utf-8") as fh:
                for review in reviews:
                    fh.write(json.dumps(review, ensure_ascii=False) + "\n")
        emit("done", 100, f"LLM 预复核完成：{len(reviews)} 条", created_count=len(reviews), status="reviewed" if reviews else "no_pending_review_targets")
        return {
            "status": "reviewed" if reviews else "no_pending_review_targets",
            "created_count": len(reviews),
            "targets": [{key: value for key, value in item.items() if key != "signal"} for item in targets],
            "reviews": reviews,
            "ledger_path": str(self.ledger_path()),
            "external_news_enabled": news_enabled,
        }

    def ledger_path(self) -> Path:
        return _reports_root(self.project_root, self.config_path) / "daily" / "llm_reviews.jsonl"

    def _auto_review_targets(self, limit: int) -> list[dict[str, Any]]:
        detail_service = GuiThemeDetailService(self.project_root, self.config_path)
        latest_by_theme: dict[str, dict[str, Any]] = {}
        for signal in detail_service._all_signals():
            theme_id = str(signal.get("theme_id") or "").strip()
            if not theme_id:
                continue
            current = latest_by_theme.get(theme_id)
            if current is None or _signal_sort_key(signal) > _signal_sort_key(current):
                latest_by_theme[theme_id] = signal
        existing = self._existing_review_keys()
        scored = []
        for signal in latest_by_theme.values():
            theme_id = str(signal.get("theme_id") or "")
            detail = detail_service.theme_detail(theme_id)
            task = "resurrection_review" if _needs_resurrection_review(detail) else "state_explain"
            if (theme_id, task) in existing:
                continue
            score, reasons = _llm_auto_review_score(signal, detail)
            if score <= 0:
                continue
            scored.append({
                "theme_id": theme_id,
                "theme_name": signal.get("theme_name") or theme_id,
                "display_name": _display_name_from_payload(signal),
                "signal_id": signal.get("signal_id", ""),
                "task": task,
                "score": round(score, 6),
                "reasons": reasons,
            })
        scored.sort(key=lambda item: (float(item["score"]), str(item["theme_id"])), reverse=True)
        return scored[:limit]

    def _pre_review_targets(self, review_queue: dict[str, Any], limit: int, existing_keys: set[str] | None = None) -> list[dict[str, Any]]:
        rows = [row for row in review_queue.get("signals") or [] if isinstance(row, dict)]
        existing = self._existing_pre_review_keys() if existing_keys is None else existing_keys
        scored = []
        for row in rows:
            signal_id = str(row.get("signal_id") or "")
            theme_id = str(row.get("theme_id") or "")
            key = _human_pre_review_target_key(row)
            if key and key in existing:
                continue
            score = _human_pre_review_priority_score(row)
            scored.append({
                "theme_id": theme_id,
                "theme_name": row.get("theme_name") or theme_id,
                "display_name": _display_name_from_payload(row),
                "signal_id": signal_id,
                "score": round(score, 6),
                "priority": row.get("priority", ""),
                "signal": row,
            })
        scored.sort(key=lambda item: (float(item["score"]), str(item["signal_id"] or item["theme_id"])), reverse=True)
        return scored[:limit]

    def _existing_pre_review_keys(self) -> set[str]:
        keys: set[str] = set()
        for row in _read_jsonl(self.ledger_path(), limit=100000):
            if str(row.get("review_kind") or "") != "human_pre_review":
                continue
            key = _human_pre_review_target_key(row)
            if key:
                keys.add(key)
        return keys

    def _existing_pre_review_keys_for_date(self, local_date: date) -> set[str]:
        keys: set[str] = set()
        for row in _read_jsonl(self.ledger_path(), limit=100000):
            if str(row.get("review_kind") or "") != "human_pre_review":
                continue
            parsed = _parse_time(row.get("created_at") or row.get("timestamp"))
            if not parsed or parsed.astimezone(LOCAL_TZ).date() != local_date:
                continue
            key = _human_pre_review_target_key(row)
            if key:
                keys.add(key)
        return keys

    def _existing_review_keys(self) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        for row in _read_jsonl(self.ledger_path(), limit=100000):
            theme_id = str(row.get("theme_id") or "")
            task = str(row.get("task") or "")
            if theme_id and task:
                keys.add((theme_id, task))
        return keys

    def _select_task(self, payload: dict[str, Any], detail: dict[str, Any], routes_path: Path) -> str:
        routes = _llm_task_routes(routes_path)
        requested = str(payload.get("task") or "").strip()
        if requested:
            if requested not in routes:
                raise ValueError(f"llm task is not configured: {requested}")
            return requested
        preferred = "resurrection_review" if _needs_resurrection_review(detail) else "state_explain"
        if preferred in routes:
            return preferred
        if "state_explain" in routes:
            return "state_explain"
        if routes:
            return sorted(routes.keys())[0]
        raise ValueError("llm routes config has no tasks")

    @staticmethod
    def _prompt_payload(detail: dict[str, Any]) -> dict[str, Any]:
        timeline = detail.get("timeline") if isinstance(detail.get("timeline"), list) else []
        evidence = detail.get("evidence_details") if isinstance(detail.get("evidence_details"), list) else []
        return {
            "theme_id": detail.get("theme_id", ""),
            "theme_name": detail.get("theme_name", ""),
            "latest_signal": detail.get("latest_signal") or {},
            "second_wave": detail.get("second_wave") or {},
            "evidence_details": evidence[:30],
            "timeline": timeline[-30:],
            "pools": detail.get("pools") or {},
            "required_output": {
                "format": "Return one JSON object only.",
                "state_explanation": "Explain whether current state is justified by evidence.",
                "logic_strength": "Number from 0 to 1. Evidence-based, not a trade instruction.",
                "positive_evidence": "List concrete catalyst or price/volume evidence.",
                "counter_evidence": "List weaknesses, stale evidence, crowding, and invalidation risks.",
                "evidence_gaps": "List missing data required before trusting the signal.",
                "catalyst_effectiveness": "Judge whether news is actually driving price/volume.",
                "capital_confirmation": "Judge whether leaders/breadth/amount confirm the theme.",
                "position_risk": "Describe chase risk, crowding, card-position risk, or invalidation.",
                "watch_triggers": "List concrete follow-up triggers to watch.",
                "human_checklist": "List concise items for manual confirmation.",
                "safety_boundary": "Do not trigger state, priority, or trade action.",
            },
        }


def _theme_discovery_summary(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "generated_at": str(payload.get("generated_at") or ""),
        "new_theme_count": len(payload.get("new_theme_candidates") or []),
        "second_wave_count": len(payload.get("second_wave_candidates") or []),
        "first_wave_count": len(payload.get("first_wave_candidates") or []),
        "event_capital_count": len(payload.get("event_capital_candidates") or []),
        "capital_only_count": len(payload.get("capital_only_candidates") or []),
        "event_only_count": len(payload.get("event_only_candidates") or []),
    }

def _signal_diagnostics_summary(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "total_themes_count": int(payload.get("total_themes_count") or 0),
        "transitions_count": int(payload.get("transitions_count") or 0),
        "state_changes_count": int(payload.get("state_changes_count") or 0),
        "candidate_signals_count": int(payload.get("candidate_signals_count") or 0),
        "emitted_signals_count": int(payload.get("emitted_signals_count") or 0),
        "deduped_signals_count": int(payload.get("deduped_signals_count") or 0),
        "discovery_reminders_count": int(payload.get("discovery_reminders_count") or 0),
        "missing_evidence_themes_count": int(payload.get("missing_evidence_themes_count") or 0),
        "missing_evidence_unblocked_count": int(payload.get("missing_evidence_unblocked_count") or 0),
        "blocked_with_missing_evidence_count": int(payload.get("blocked_with_missing_evidence_count") or 0),
        "blocked_themes_count": int(payload.get("blocked_themes_count") or 0),
        "deduped_groups": list(payload.get("deduped_groups") or [])[:30],
    }


def _signal_summary(signal: dict[str, Any]) -> dict[str, Any]:
    return {
        "signal_id": signal.get("signal_id", ""),
        "theme_id": signal.get("theme_id", ""),
        "theme_name": signal.get("theme_name") or signal.get("theme_id", ""),
        "display_name": _display_name_from_payload(signal),
        "concepts": signal.get("concepts", []),
        "industries": signal.get("industries", []),
        "subtheme_signature": signal.get("subtheme_signature", "generic"),
        "signal_type": signal.get("signal_type", ""),
        "priority": signal.get("priority", ""),
        "triggered_at": signal.get("triggered_at") or signal.get("timestamp") or "",
        "from_state": signal.get("from_state", ""),
        "to_state": signal.get("to_state", ""),
        "ranking_score": signal.get("ranking_score", 0),
        "effective_score": signal.get("effective_score", 0),
        "confidence": signal.get("confidence", 0),
        "expected_horizon": signal.get("expected_horizon", ""),
        "why_now": signal.get("why_now", ""),
        "leader_pool": (signal.get("leader_pool") or [])[:10],
        "sector_equal_pool": (signal.get("sector_equal_pool") or [])[:30],
        "evidence_ids": signal.get("evidence_ids", []),
        "counter_evidence_ids": signal.get("counter_evidence_ids", []),
        "evidence_details": list(signal.get("evidence_details") or []),
        "ranking_features": signal.get("ranking_features", {}),
        "failure_condition": signal.get("failure_condition", []),
    }


def _candidate_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    row = dict(candidate)
    row["display_name"] = _display_name_from_payload(row)
    return row


def _display_name_from_payload(payload: dict[str, Any]) -> str:
    existing = str(payload.get("display_name") or "").strip()
    if existing:
        return existing
    name = str(payload.get("theme_name") or payload.get("theme_id") or "").strip()
    labels: list[str] = []
    for value in list(payload.get("industries") or []) + list(payload.get("concepts") or []):
        text = str(value or "").strip()
        if not text or text.casefold() == name.casefold() or text in labels:
            continue
        labels.append(text)
    return f"{name} / {'+'.join(labels[:3])}" if name and labels else name


def _reports_root(project_root: Path, config_path: Path) -> Path:
    config = GuiConfigStore(config_path).load()
    return Path(config.get("reports_root") or project_root / "reports")


def _llm_routes_path(project_root: Path, config_path: Path, config: dict[str, Any]) -> Path:
    explicit = str(config.get("llm_routes_path") or "").strip()
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else project_root / path
    return config_path.parent / "llm_routes.json"


def _llm_task_routes(config_path: Path) -> dict[str, str]:
    payload = _read_json(config_path)
    if not isinstance(payload, dict):
        return {}
    return {str(task): str(provider) for task, provider in (payload.get("tasks") or {}).items()}


def _llm_secret_keys(config: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for spec in (config.get("providers") or {}).values():
        if not isinstance(spec, dict):
            continue
        for field in ("base_url_env", "api_key_env"):
            key = str(spec.get(field) or "").strip()
            if key:
                keys.add(key)
    return keys


def _structured_llm_review(response: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "llm_review_v1",
        "state_explanation": "",
        "logic_strength": 0.0,
        "positive_evidence": [],
        "counter_evidence": [],
        "evidence_gaps": [],
        "catalyst_effectiveness": "",
        "capital_confirmation": "",
        "position_risk": "",
        "watch_triggers": [],
        "human_checklist": [],
        "safety_boundary": "non_triggering",
        "parse_status": "empty",
    }
    if isinstance(response, dict) and response.get("dry_run"):
        return {
            **base,
            "state_explanation": "LLM provider is not configured; this is a dry-run route check, not a real review.",
            "evidence_gaps": ["provider_not_configured"],
            "parse_status": "dry_run",
        }
    text = _llm_response_text(response)
    parsed: Any = None
    if text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
    if isinstance(parsed, dict):
        base["parse_status"] = "json"
        for key in (
            "state_explanation",
            "catalyst_effectiveness",
            "capital_confirmation",
            "position_risk",
            "safety_boundary",
        ):
            if key in parsed:
                base[key] = str(parsed.get(key) or "")
        for key in ("positive_evidence", "counter_evidence", "evidence_gaps", "watch_triggers", "human_checklist"):
            base[key] = _as_text_list(parsed.get(key))
        try:
            base["logic_strength"] = round(max(0.0, min(1.0, float(parsed.get("logic_strength") or 0.0))), 6)
        except (TypeError, ValueError):
            base["logic_strength"] = 0.0
        return base
    return {
        **base,
        "state_explanation": text[:1000] if text else "",
        "raw_text": text[:4000] if text else "",
        "parse_status": "text" if text else "empty",
    }


def _llm_response_text(response: Any) -> str:
    if isinstance(response, dict):
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else {}
            if isinstance(message, dict):
                return str(message.get("content") or "")
        if isinstance(response.get("content"), str):
            return str(response.get("content") or "")
        if isinstance(response.get("text"), str):
            return str(response.get("text") or "")
    return str(response or "")


def _as_text_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()][:20]
    if value is None or value == "":
        return []
    return [str(value)]


def _structured_json_payload(response: Any, default: dict[str, Any]) -> dict[str, Any]:
    if isinstance(response, dict) and response.get("dry_run"):
        return {**default, "status": "dry_run", "dry_run": True}
    text = _llm_response_text(response)
    if text:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    return {**default, "raw_text": text[:2000] if text else "", "status": default.get("status", "unparsed")}


def _human_pre_review_fact_pack(signal: dict[str, Any]) -> dict[str, Any]:
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    facts = {
        "signal_id": str(signal.get("signal_id") or ""),
        "theme_id": str(signal.get("theme_id") or ""),
        "theme_name": str(signal.get("theme_name") or signal.get("theme_id") or ""),
        "display_name": _display_name_from_payload(signal),
        "priority": str(signal.get("priority") or ""),
        "signal_type": str(signal.get("signal_type") or ""),
        "review_status": str(signal.get("review_status") or ""),
        "ranking_score": _to_float(signal.get("ranking_score")),
        "effective_score": _to_float(signal.get("effective_score")),
        "confidence": _to_float(signal.get("confidence")),
        "why_now": str(signal.get("why_now") or ""),
        "leader_pool": _string_list(signal.get("leader_pool")),
        "sector_equal_pool_count": len(signal.get("sector_equal_pool") or []),
        "objective_metrics": {
            "leader_rs": _to_float(features.get("leader_rs")),
            "breadth": _to_float(features.get("breadth")),
            "breadth_delta": _to_float(features.get("breadth_delta")),
            "capital_intensity": _to_float(features.get("capital_intensity")),
            "amount_confirmation": _to_float(features.get("amount_confirmation")),
            "event_reaction": _to_float(features.get("event_reaction")),
            "event_breadth": _to_float(features.get("event_breadth")),
            "chip_cooling": _to_float(features.get("chip_cooling")),
            "historical_hit_rate": _to_float(features.get("historical_hit_rate")),
            "second_wave_score": _to_float(features.get("second_wave_score")),
            "quote_coverage": _to_float(features.get("quote_coverage")),
            "intraday_change": _to_float(features.get("intraday_change")),
            "amount_ratio": _to_float(features.get("amount_ratio")),
        },
        "evidence_ids": _string_list(signal.get("evidence_ids")),
        "counter_evidence_ids": _string_list(signal.get("counter_evidence_ids")),
        "data_gaps": [],
        "can_trigger_state": False,
    }
    metrics = facts["objective_metrics"]
    if metrics["quote_coverage"] < 0.7:
        facts["data_gaps"].append("quote_coverage_low")
    if metrics["capital_intensity"] <= 0 and metrics["amount_confirmation"] <= 0:
        facts["data_gaps"].append("capital_confirmation_missing")
    if metrics["capital_intensity"] <= 0 and metrics["amount_confirmation"] > 0:
        facts["data_gaps"].append("capital_metric_inconsistent")
    if not metrics["breadth"]:
        facts["data_gaps"].append("breadth_missing")
    if not facts["why_now"]:
        facts["data_gaps"].append("catalyst_summary_missing")
    return facts


def _human_pre_review_prompt(kind: str, payload: dict[str, Any]) -> str:
    instructions = {
        "external_news": "Use only supplied local news evidence. Return JSON with status and items. Do not browse or invent sources.",
        "bull": "Argue the supportive case for human confirmation using only objective facts and supplied local news. Return JSON: {\"arguments\": [..]}.",
        "bear": "Argue the skeptical case for waiting, rejecting, or requiring more evidence. Return JSON: {\"arguments\": [..]}.",
        "synthesis": "Synthesize bull and bear cases for a human reviewer. Use these guardrails: 建议确认 requires supportive objective metrics, recent relevant local_news items, and no critical data gaps; 证据不足 when local news is missing or quote/capital/breadth data gaps block judgment; 建议否决 when counter evidence or metric conflict dominates; 建议观察 when evidence is mixed but not blocked. Return JSON with conclusion one of 建议确认/建议观察/建议否决/证据不足, confidence 高/中/低, data_gaps, human_checklist.",
    }
    return (
        "You are assisting ThemeFlow Human Review. You cannot trigger trades, states, priorities, or parameters. "
        + instructions.get(kind, instructions["synthesis"])
        + "\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def _human_pre_review_structured(
    facts: dict[str, Any],
    news: dict[str, Any],
    bull: dict[str, Any],
    bear: dict[str, Any],
    synthesis: dict[str, Any],
) -> dict[str, Any]:
    conclusion = str(synthesis.get("conclusion") or "证据不足")
    if conclusion not in {"建议确认", "建议观察", "建议否决", "证据不足"}:
        conclusion = "证据不足"
    confidence = str(synthesis.get("confidence") or "低")
    if confidence not in {"高", "中", "低"}:
        confidence = "低"
    data_gaps = _as_text_list(synthesis.get("data_gaps")) or _as_text_list(facts.get("data_gaps"))
    return {
        "schema_version": "human_pre_review_v1",
        "conclusion": conclusion,
        "confidence": confidence,
        "objective_facts": facts,
        "bull_case": _as_text_list(bull.get("arguments") if isinstance(bull, dict) else []),
        "bear_case": _as_text_list(bear.get("arguments") if isinstance(bear, dict) else []),
        "external_news": {
            "enabled": bool(news.get("enabled")),
            "source": str(news.get("source") or ("local_news" if news.get("enabled") else "")),
            "status": str(news.get("status") or ("ok" if news.get("items") else "empty")),
            "items": list(news.get("items") or [])[:10],
            "source_paths": list(news.get("source_paths") or [])[:10],
            "terms": list(news.get("terms") or [])[:30],
        },
        "data_gaps": data_gaps,
        "human_checklist": _as_text_list(synthesis.get("human_checklist")),
        "can_trigger_state": False,
        "safety_boundary": "human_review_assist_only",
    }


def _human_pre_review_priority_score(signal: dict[str, Any]) -> float:
    priority_weight = {"P0": 100.0, "P1": 80.0, "P2": 50.0, "P4": 20.0}.get(str(signal.get("priority") or "").upper(), 10.0)
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    return (
        priority_weight
        + _to_float(signal.get("ranking_score")) * 20.0
        + _to_float(signal.get("effective_score")) * 10.0
        + _to_float(features.get("capital_intensity")) * 8.0
        + _to_float(features.get("breadth")) * 5.0
    )


def _human_pre_review_target_key(signal: dict[str, Any]) -> str:
    signal_id = str(signal.get("signal_id") or signal.get("source_signal_id") or "").strip()
    if signal_id:
        return signal_id
    return str(signal.get("theme_id") or "").strip()


def _llm_pre_review_provider_error(
    exc: Exception,
    failed_task: str,
    reviews: list[dict[str, Any]],
    targets: list[dict[str, Any]],
    llm_status: dict[str, Any],
    ledger_path: Path,
    external_news_enabled: bool,
) -> dict[str, Any]:
    return {
        "status": "provider_error",
        "created_count": 0,
        "targets": [{key: value for key, value in item.items() if key != "signal"} for item in targets],
        "reviews": [],
        "partial_reviews_discarded": len(reviews),
        "failed_task": failed_task,
        "error": str(exc),
        "llm_status": llm_status,
        "ledger_path": str(ledger_path),
        "external_news_enabled": external_news_enabled,
    }


def _latest_llm_pre_reviews(reports_root: Path) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    paths = sorted(reports_root.glob("**/llm_reviews.jsonl"))
    ledger = reports_root / "daily" / "llm_reviews.jsonl"
    if ledger.exists() and ledger not in paths:
        paths.append(ledger)
    for path in paths:
        for row in _read_jsonl(path, limit=100000):
            if str(row.get("review_kind") or "") != "human_pre_review":
                continue
            structured = row.get("structured") if isinstance(row.get("structured"), dict) else {}
            payload = {
                **structured,
                "review_id": row.get("review_id", ""),
                "task": row.get("task", ""),
                "timestamp": row.get("timestamp") or row.get("created_at") or "",
                "created_at": row.get("created_at") or row.get("timestamp") or "",
                "can_trigger_state": bool(row.get("can_trigger_state", False)),
                "_source_path": str(path),
            }
            for key in (str(row.get("signal_id") or row.get("source_signal_id") or ""), str(row.get("theme_id") or "")):
                if not key:
                    continue
                current = latest.get(key)
                if current is None or str(payload.get("timestamp") or "") >= str(current.get("timestamp") or ""):
                    latest[key] = payload
    return latest


def _llm_auto_review_score(signal: dict[str, Any], detail: dict[str, Any]) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []
    priority = str(signal.get("priority") or "").upper()
    if priority == "P0":
        score += 100.0
        reasons.append("P0")
    elif priority == "P1":
        score += 80.0
        reasons.append("P1")
    elif priority == "P2":
        score += 40.0
        reasons.append("P2")
    second_wave = detail.get("second_wave") if isinstance(detail.get("second_wave"), dict) else {}
    if _needs_resurrection_review(detail):
        score += 35.0
        reasons.append("resurrection_or_second_wave")
    if str(second_wave.get("stage") or "none") not in {"", "none"}:
        score += float(second_wave.get("score") or 0.0) * 20.0
        reasons.append(str(second_wave.get("stage") or "second_wave"))
    ranking_score = float(signal.get("ranking_score") or 0.0)
    effective_score = float(signal.get("effective_score") or 0.0)
    if ranking_score:
        score += ranking_score * 15.0
        reasons.append("ranking_score")
    if effective_score:
        score += effective_score * 15.0
        reasons.append("effective_score")
    if signal.get("why_now"):
        score += 5.0
        reasons.append("why_now")
    return score, reasons


def _needs_resurrection_review(detail: dict[str, Any]) -> bool:
    latest_signal = detail.get("latest_signal") if isinstance(detail.get("latest_signal"), dict) else {}
    second_wave = detail.get("second_wave") if isinstance(detail.get("second_wave"), dict) else {}
    return (
        str(latest_signal.get("from_state") or "") == "dormant"
        or str(latest_signal.get("to_state") or "") in {"resurrection", "fake_rebound"}
        or str(second_wave.get("stage") or "none") != "none"
    )


def _llm_reviews_for_theme(project_root: Path, config_path: Path, theme_id: str) -> list[dict[str, Any]]:
    reports_root = _reports_root(project_root, config_path)
    paths = sorted(reports_root.glob("**/llm_reviews.jsonl"))
    ledger = reports_root / "daily" / "llm_reviews.jsonl"
    if ledger.exists() and ledger not in paths:
        paths.append(ledger)
    rows: list[dict[str, Any]] = []
    for path in paths:
        for row in _read_jsonl(path, limit=100000):
            if str(row.get("theme_id") or "") == theme_id:
                rows.append({**row, "_source_path": str(path)})
    rows.sort(key=lambda item: str(item.get("timestamp") or ""))
    return rows[-100:]


def _scheduler_status(project_root: Path) -> dict[str, Any]:
    config = load_scheduler_config(project_root)
    specs = scheduled_task_specs(project_root, config)
    installed_by_name, status_error, queried_by = _scheduler_installation_status(project_root)
    for spec in specs:
        install = installed_by_name.get(str(spec.get("name") or ""), {})
        if install:
            spec.update(install)
        else:
            spec.update({"installed": None, "install_status": "unknown"})
    enabled_specs = [item for item in specs if bool(item.get("enabled", True))]
    core_specs = [item for item in enabled_specs if not bool(item.get("optional", False))]
    optional_specs = [item for item in enabled_specs if bool(item.get("optional", False))]
    summary = {
        "installed": sum(1 for item in core_specs if item.get("installed") is True),
        "missing": sum(1 for item in core_specs if item.get("installed") is False),
        "unknown": sum(1 for item in core_specs if item.get("installed") is None),
    }
    optional_summary = {
        "installed": sum(1 for item in optional_specs if item.get("installed") is True),
        "missing": sum(1 for item in optional_specs if item.get("installed") is False),
        "unknown": sum(1 for item in optional_specs if item.get("installed") is None),
    }
    return {
        "config_path": str(config.get("config_path") or project_root / "configs" / "scheduler.json"),
        "timezone": config.get("timezone", "Asia/Shanghai"),
        "tasks": specs,
        "installation_summary": summary,
        "optional_installation_summary": optional_summary,
        "queried_by": queried_by,
        "status_error": status_error,
        "install_script": str(project_root / "scripts" / "install_scheduler.ps1"),
        "uninstall_script": str(project_root / "scripts" / "uninstall_scheduler.ps1"),
        "status_script": str(project_root / "scripts" / "scheduler_status.ps1"),
    }


def _scheduler_installation_status(project_root: Path) -> tuple[dict[str, dict[str, Any]], str, str]:
    status_script = project_root / "scripts" / "scheduler_status.ps1"
    if not status_script.exists():
        return {}, "status_script_missing", ""
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(status_script), "-Root", str(project_root)],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, str(exc), ""
    if completed.returncode != 0:
        return {}, (completed.stderr or completed.stdout or f"exit_{completed.returncode}").strip(), ""
    try:
        payload = json.loads(completed.stdout or "[]")
    except json.JSONDecodeError:
        return {}, "status_json_unreadable", ""
    queried_by = ""
    payload_error = ""
    if isinstance(payload, dict) and isinstance(payload.get("tasks"), list):
        queried_by = str(payload.get("queried_by") or "")
        payload_error = str(payload.get("error") or "")
        rows = payload["tasks"]
    elif isinstance(payload, list):
        rows = payload
        queried_by = next((str(row.get("queried_by") or "") for row in rows if isinstance(row, dict) and row.get("queried_by")), "")
    elif isinstance(payload, dict):
        rows = [payload]
    else:
        rows = []
    result: dict[str, dict[str, Any]] = {}
    row_errors: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        if not name:
            continue
        installed = row.get("installed")
        error = str(row.get("error") or "")
        if error:
            row_errors.append(f"{name}: {error}")
        result[name] = {
            "installed": bool(installed) if installed is not None else None,
            "install_status": "installed" if installed is True else ("missing" if installed is False else "unknown"),
            "state": str(row.get("state") or ""),
            "last_run_time": str(row.get("last_run_time") or ""),
            "next_run_time": str(row.get("next_run_time") or ""),
            "last_task_result": row.get("last_task_result"),
            "status_error": error,
        }
    status_error = "; ".join(item for item in [payload_error, *row_errors] if item)
    return result, status_error, queried_by


def _data_health_summary(
    market_root: Path,
    info_root: Path,
    reports_root: Path,
    dashboard: dict[str, Any],
    scheduler: dict[str, Any],
) -> dict[str, Any]:
    items = [
        _market_daily_health(market_root),
        _info_signals_health(info_root),
        _daily_outputs_health(dashboard.get("latest_daily", {})),
        _intraday_outputs_health(dashboard.get("latest_intraday", {}), scheduler),
        _quote_health(dashboard.get("quote_status", {})),
        _benchmark_health(dashboard.get("benchmark", {})),
        _scheduler_health(scheduler),
    ]
    blocking = [item for item in items if not item.get("optional")]
    if any(item["status"] == "bad" for item in blocking):
        overall = "bad"
    elif any(item["status"] == "warn" for item in blocking):
        overall = "warn"
    else:
        overall = "ok"
    return {
        "overall_status": overall,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "reports_root": str(reports_root),
        "items": items,
    }


def _health_item(
    key: str,
    label: str,
    status: str,
    summary: str,
    *,
    path: str = "",
    detail: str = "",
    latest_date: str = "",
    optional: bool = False,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "status": status,
        "summary": summary,
        "detail": detail,
        "path": path,
        "latest_date": latest_date,
        "optional": optional,
        "metrics": metrics or {},
    }


def _market_daily_health(market_root: Path) -> dict[str, Any]:
    if not market_root.exists():
        return _health_item("market_daily", "外部日线行情", "bad", "market_root 不存在", path=str(market_root))
    daily_root = market_root / "d"
    if not daily_root.exists():
        return _health_item("market_daily", "外部日线行情", "bad", "日线目录缺失", path=str(daily_root))
    summary = _market_daily_summary(market_root)
    latest = str(summary.get("latest_date") or "")
    fresh = int(summary.get("fresh_assets") or 0)
    stale = int(summary.get("stale_assets") or 0)
    total = int(summary.get("assets_with_daily_bars") or 0)
    status = "ok" if latest and fresh > 0 else "bad"
    if status == "ok" and total and fresh / max(total, 1) < 0.5:
        status = "warn"
    return _health_item(
        "market_daily",
        "外部日线行情",
        status,
        f"{latest or '-'} | 最新 {fresh}/{total}",
        path=str(daily_root),
        latest_date=latest,
        detail=f"stale={stale}, invalid_date_rows={summary.get('invalid_date_rows_total', 0)}",
        metrics=summary,
    ) | {
        "fresh_assets": fresh,
        "assets_with_daily_bars": total,
        "stale_assets": stale,
    }


def _market_daily_summary(market_root: Path) -> dict[str, Any]:
    cache_key = str(market_root.resolve()) if market_root.exists() else str(market_root)
    cached = _MARKET_DAILY_CACHE.get(cache_key)
    now_ts = datetime.now(timezone.utc).timestamp()
    if cached and now_ts - cached[0] < 60:
        return dict(cached[1])
    try:
        manifest = MarketDataManifest.from_market_root(market_root)
        assets = getattr(manifest, "_assets", {})
    except Exception as exc:  # pragma: no cover - defensive for corrupted external data
        return {"latest_date": "", "error": str(exc), "assets_with_daily_bars": 0, "fresh_assets": 0, "stale_assets": 0}
    dates: Counter[str] = Counter()
    invalid_rows = 0
    total_with_bars = 0
    stale = 0
    for item in assets.values():
        if not getattr(item, "has_daily_bars", False):
            continue
        total_with_bars += 1
        latest = str(getattr(item, "latest_daily_date", "") or "")
        if latest:
            dates[latest] += 1
        if getattr(item, "stale", False):
            stale += 1
        invalid_rows += int(getattr(item, "invalid_date_rows", 0) or 0)
    latest_date = max(dates, default="")
    summary = {
        "latest_date": latest_date,
        "expected_latest_date": getattr(manifest, "expected_latest_date", ""),
        "assets_total": len(assets),
        "assets_with_daily_bars": total_with_bars,
        "fresh_assets": dates.get(latest_date, 0) if latest_date else 0,
        "stale_assets": stale,
        "invalid_date_rows_total": invalid_rows,
        "top_latest_dates": [{"date": day, "count": count} for day, count in sorted(dates.items(), reverse=True)[:8]],
    }
    _MARKET_DAILY_CACHE[cache_key] = (now_ts, summary)
    return dict(summary)


def _info_signals_health(info_root: Path) -> dict[str, Any]:
    signals_root = info_root / "signals"
    if not signals_root.exists():
        return _health_item("info_signals", "外部资讯信号", "bad", "signals 目录缺失", path=str(signals_root))
    files = sorted([item for item in signals_root.glob("*.json") if item.is_file()], key=lambda item: item.name)
    if not files:
        return _health_item("info_signals", "外部资讯信号", "bad", "没有 JSON 信号文件", path=str(signals_root))
    latest = files[-1]
    status = "ok" if latest.name[:10] >= (datetime.now(LOCAL_TZ).date() - timedelta(days=1)).isoformat() else "warn"
    summary = f"{latest.name} | {latest.stat().st_size} bytes"
    return _health_item(
        "info_signals",
        "外部资讯信号",
        status,
        summary,
        path=str(latest),
        latest_date=latest.name[:10],
        metrics={"files_count": len(files), "latest_size": latest.stat().st_size},
    )


def _daily_outputs_health(latest_daily: dict[str, Any]) -> dict[str, Any]:
    if not latest_daily.get("exists"):
        return _health_item("daily_outputs", "盘前产物", "bad", "没有日报产物")
    snapshot = latest_daily.get("snapshot_file") if isinstance(latest_daily.get("snapshot_file"), dict) else {}
    signals = latest_daily.get("signals_file") if isinstance(latest_daily.get("signals_file"), dict) else {}
    report = latest_daily.get("report") if isinstance(latest_daily.get("report"), dict) else {}
    quality = latest_daily.get("data_quality") if isinstance(latest_daily.get("data_quality"), dict) else {}
    ok = bool(snapshot.get("exists") and signals.get("exists") and report.get("exists") and quality.get("valid") is not False)
    status = "ok" if ok else "bad"
    return _health_item(
        "daily_outputs",
        "盘前产物",
        status,
        f"{latest_daily.get('date', '-')}",
        path=str(latest_daily.get("path") or ""),
        latest_date=str(latest_daily.get("date") or ""),
        detail="snapshot/signals/report complete" if ok else "snapshot、signals 或质量校验缺失",
        metrics={
            "snapshot_exists": bool(snapshot.get("exists")),
            "signals_exists": bool(signals.get("exists")),
            "report_exists": bool(report.get("exists")),
            "data_quality_valid": quality.get("valid"),
        },
    )


def _intraday_outputs_health(latest_intraday: dict[str, Any], scheduler: dict[str, Any] | None = None) -> dict[str, Any]:
    if not latest_intraday.get("exists"):
        return _health_item("intraday_outputs", "盘中产物", "warn", "没有盘中产物")
    snapshot = latest_intraday.get("snapshot_file") if isinstance(latest_intraday.get("snapshot_file"), dict) else {}
    signals = latest_intraday.get("signals_file") if isinstance(latest_intraday.get("signals_file"), dict) else {}
    quotes = latest_intraday.get("quotes_file") if isinstance(latest_intraday.get("quotes_file"), dict) else {}
    missing = [
        label
        for label, exists in (
            ("snapshot", snapshot.get("exists")),
            ("signals", signals.get("exists")),
            ("quotes", quotes.get("exists")),
        )
        if not exists
    ]
    scheduler_tasks = scheduler.get("tasks") if isinstance(scheduler, dict) and isinstance(scheduler.get("tasks"), list) else []
    intraday_task = next((item for item in scheduler_tasks if isinstance(item, dict) and item.get("key") == "intraday"), {})
    generating = bool(
        missing == ["snapshot", "signals"]
        and quotes.get("exists")
        and str(intraday_task.get("state") or "").lower() == "running"
    )
    status = "ok" if not missing or generating else ("warn" if missing == ["snapshot", "signals"] and quotes.get("exists") else "bad")
    detail = "完整" if not missing else ("任务运行中，snapshot/signals 生成中" if generating else "缺少 " + ", ".join(missing))
    return _health_item(
        "intraday_outputs",
        "盘中产物",
        status,
        f"{latest_intraday.get('date', '-')} {latest_intraday.get('slot', '-')}",
        path=str(latest_intraday.get("path") or ""),
        latest_date=str(latest_intraday.get("date") or ""),
        detail=detail,
        metrics={
            "snapshot_exists": bool(snapshot.get("exists")),
            "signals_exists": bool(signals.get("exists")),
            "quotes_exists": bool(quotes.get("exists")),
            "generating": generating,
        },
    )


def _quote_health(quote_status: dict[str, Any]) -> dict[str, Any]:
    requested = int(quote_status.get("requested_count") or 0)
    available = int(quote_status.get("available_count") or 0)
    ratio = available / requested if requested else 0.0
    quote_config = quote_status.get("quote_config") if isinstance(quote_status.get("quote_config"), dict) else {}
    if requested <= 0:
        status = "warn"
    elif available <= 0:
        status = "bad"
    elif ratio < 0.5:
        status = "warn"
    else:
        status = "ok"
    primary = str(quote_status.get("primary_failure_reason") or "")
    return _health_item(
        "quote",
        "盘中实时 Quote",
        status,
        f"{available}/{requested}",
        detail=primary[:240],
        metrics={
            "available_count": available,
            "requested_count": requested,
            "available_ratio": ratio,
            "provider": quote_config.get("provider", ""),
            "batch_size": quote_config.get("batch_size", 0),
            "max_workers": quote_config.get("max_workers", 0),
        },
    )


def _benchmark_health(benchmark: dict[str, Any]) -> dict[str, Any]:
    ok = benchmark.get("ok")
    status = "ok" if ok is True else ("bad" if ok is False else "warn")
    reasons = ", ".join(str(item) for item in benchmark.get("reasons") or [])
    return _health_item(
        "benchmark",
        "Benchmark",
        status,
        f"{benchmark.get('code') or '-'} | {benchmark.get('latest_daily_date') or '-'}",
        latest_date=str(benchmark.get("latest_daily_date") or ""),
        detail=reasons,
        metrics={"ok": ok, "code": benchmark.get("code", "")},
    )


def _scheduler_health(scheduler: dict[str, Any]) -> dict[str, Any]:
    summary = scheduler.get("installation_summary") if isinstance(scheduler.get("installation_summary"), dict) else {}
    enabled_tasks = [item for item in (scheduler.get("tasks") or []) if isinstance(item, dict) and bool(item.get("enabled", True)) and not bool(item.get("optional", False))]
    total = len(enabled_tasks)
    installed = int(summary.get("installed") or 0)
    missing = int(summary.get("missing") or 0)
    unknown = int(summary.get("unknown") or 0)
    if installed == total and missing == 0 and unknown == 0:
        status = "ok"
    elif missing > 0 and installed == 0 and unknown == 0:
        status = "bad"
    else:
        status = "warn"
    detail_parts = []
    if scheduler.get("queried_by"):
        detail_parts.append(f"查询账户：{scheduler['queried_by']}")
    if scheduler.get("status_error"):
        detail_parts.append(str(scheduler["status_error"]))
    return _health_item(
        "scheduler",
        "Windows 计划任务",
        status,
        f"已安装 {installed}/{total}",
        path=str(scheduler.get("status_script") or ""),
        detail="；".join(detail_parts),
        metrics={"installed": installed, "missing": missing, "unknown": unknown, "total": total},
    )


def _quote_status(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {
            "available_count": 0,
            "requested_count": 0,
            "unavailable_count": 0,
            "status": "missing",
            "primary_failure_reason": "",
            "failure_reasons": [],
            "quote_config": {},
        }
    available = payload.get("available_count")
    requested = payload.get("requested_count") or payload.get("codes_count")
    rows = payload.get("quotes") if isinstance(payload.get("quotes"), list) else []
    codes = payload.get("codes") if isinstance(payload.get("codes"), list) else []
    if available is None and rows:
        available = sum(1 for item in rows if isinstance(item, dict) and item.get("available", True) is not False)
    requested_count = int(requested or len(codes) or len(rows) or 0)
    available_count = int(available or 0)
    unavailable_count = sum(1 for item in rows if isinstance(item, dict) and item.get("available", True) is False)
    if not unavailable_count and requested_count:
        unavailable_count = max(0, requested_count - available_count)
    reason_counts: Counter[str] = Counter()
    for item in rows:
        if not isinstance(item, dict) or item.get("available", True) is not False:
            continue
        reason = str(item.get("reason") or item.get("error") or "").strip()
        if reason:
            reason_counts[reason] += 1
    failure_reasons = [
        {"reason": reason, "count": count}
        for reason, count in sorted(reason_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]
    status = payload.get("status") or payload.get("adapter_status")
    if not status:
        if requested_count == 0:
            status = "missing"
        elif available_count == 0:
            status = "unavailable"
        elif available_count < requested_count:
            status = "partial"
        else:
            status = "available"
    return {
        "available_count": available_count,
        "requested_count": requested_count,
        "unavailable_count": unavailable_count,
        "status": status,
        "primary_failure_reason": failure_reasons[0]["reason"] if failure_reasons else "",
        "failure_reasons": failure_reasons,
        "quote_config": payload.get("quote_config") if isinstance(payload.get("quote_config"), dict) else {},
    }


def _theme_radar_status(name: str, leading: set[str], blocked: set[str], released: set[str], crowded: set[str], fading: set[str]) -> str:
    if name in leading:
        return "leading"
    if name in released:
        return "released"
    if name in blocked:
        return "blocked"
    if name in crowded:
        return "crowded"
    if name in fading:
        return "fading"
    return "hot"


def _source_attention(source: dict[str, Any] | None) -> dict[str, Any]:
    snapshot = source.get("snapshot") if isinstance(source, dict) and isinstance(source.get("snapshot"), dict) else {}
    attention = snapshot.get("market_attention") if isinstance(snapshot, dict) else {}
    return attention if isinstance(attention, dict) else {}


def _previous_radar_sources(reports_root: Path, current_source: dict[str, Any], limit: int = 40) -> list[dict[str, Any]]:
    current_path = str(current_source.get("path") or "")
    current_key = _radar_source_sort_key(current_source)
    cache_key = f"{reports_root.resolve()}|{current_key[0]}|{current_key[1]}|{current_path}"
    cached = _RADAR_HISTORY_CACHE.get(cache_key)
    if cached and cached[0] == current_path:
        return cached[1]
    candidates: list[tuple[tuple[str, str], str, Path, Path | None]] = []
    daily_root = reports_root / "daily"
    if daily_root.exists():
        for day in daily_root.iterdir():
            if day.is_dir():
                candidates.append(((day.name, ""), "daily", day, None))
    intraday_root = reports_root / "intraday"
    if intraday_root.exists():
        for day in intraday_root.iterdir():
            if not day.is_dir():
                continue
            for slot in day.iterdir():
                if slot.is_dir():
                    candidates.append(((day.name, slot.name), "intraday", day, slot))
    before_current = [
        item for item in candidates
        if str(item[2] if item[1] == "daily" else item[3]) != current_path and (not current_key[0] or item[0] < current_key)
    ]
    before_current.sort(key=lambda item: item[0], reverse=True)
    sources: list[dict[str, Any]] = []
    for _, kind, day, slot in before_current:
        source = _daily_report(day) if kind == "daily" else _radar_intraday_report(day, slot or day)
        if source.get("snapshot"):
            sources.append(source)
            if len(sources) >= limit:
                break
    _RADAR_HISTORY_CACHE[cache_key] = (current_path, sources)
    return sources


def _radar_intraday_report(day: Path, slot: Path) -> dict[str, Any]:
    snapshot_path = slot / "snapshot.json"
    signals_path = slot / "signals.jsonl"
    return {
        "exists": True,
        "date": day.name,
        "slot": slot.name,
        "path": str(slot),
        "snapshot_file": _file_summary(snapshot_path),
        "signals_file": _file_summary(signals_path),
        "snapshot": _read_json(snapshot_path) or {},
        "signals": _read_jsonl(signals_path),
    }


def _radar_source_sort_key(source: dict[str, Any]) -> tuple[str, str]:
    return (str(source.get("date") or ""), str(source.get("slot") or ""))


def _radar_transition_summary(
    name: str,
    status: str,
    attention: dict[str, Any],
    source: dict[str, Any],
    previous_sources: list[dict[str, Any]],
    rotation_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    previous, changed_at = _latest_different_radar_status(name, status, source, previous_sources)
    basis = _radar_status_basis(status, rotation_detail or {})
    return {
        "layer": "radar",
        "from_status": previous,
        "to_status": status,
        "changed_at": changed_at,
        "changed_at_display": _local_time(changed_at),
        "basis": basis,
        "reason": _radar_status_reason(status, basis),
        "changed": bool(previous and previous != status),
    }


def _latest_different_radar_status(
    name: str,
    current_status: str,
    current_source: dict[str, Any],
    previous_sources: list[dict[str, Any]],
) -> tuple[str, str]:
    candidate_change_time = _attention_timestamp(_source_attention(current_source), current_source)
    for history_source in previous_sources:
        history_attention = _source_attention(history_source)
        history_status = _theme_status_from_attention(name, history_attention)
        if not history_status:
            continue
        if history_status != current_status:
            return history_status, candidate_change_time
        candidate_change_time = _attention_timestamp(history_attention, history_source) or candidate_change_time
    return "", _attention_timestamp(_source_attention(current_source), current_source)


def _theme_status_from_attention(name: str, attention: dict[str, Any]) -> str:
    if not attention:
        return ""
    rotation_by_name = _rotation_candidates_by_name(attention)
    if name in rotation_by_name:
        return "rotation_watch"
    return _theme_radar_status(
        name,
        set(map(str, attention.get("leading_themes") or [])),
        set(map(str, attention.get("blocked_themes") or [])),
        set(map(str, attention.get("released_themes") or [])),
        set(map(str, attention.get("crowded_themes") or [])),
        set(map(str, attention.get("fading_themes") or [])),
    )


def _attention_timestamp(attention: dict[str, Any], source: dict[str, Any]) -> str:
    for key in ("timestamp", "generated_at", "evaluated_at", "as_of"):
        value = str(attention.get(key) or "")
        if value:
            return value
    snapshot = source.get("snapshot") if isinstance(source.get("snapshot"), dict) else {}
    for key in ("timestamp", "generated_at", "evaluated_at", "as_of"):
        value = str(snapshot.get(key) or "")
        if value:
            return value
    summary = source.get("snapshot_file") if isinstance(source.get("snapshot_file"), dict) else {}
    return str(summary.get("modified_at") or "")


def _radar_status_basis(status: str, rotation_detail: dict[str, Any]) -> str:
    if status == "rotation_watch":
        return str(rotation_detail.get("reason") or rotation_detail.get("stage") or "rotation_candidate_details")
    return {
        "leading": "leading_themes",
        "released": "released_themes",
        "blocked": "blocked_themes",
        "crowded": "crowded_themes",
        "fading": "fading_themes",
        "hot": "theme_rank",
    }.get(status, "theme_rank")


def _radar_status_reason(status: str, basis: str) -> str:
    if status == "released":
        return "attention released from prior blocker or main-theme pressure"
    if status == "blocked":
        return "theme is hot but currently blocked by stronger main theme"
    if status == "leading":
        return "theme is current leading attention cluster"
    if status == "rotation_watch":
        return basis
    if status == "crowded":
        return "theme heat is crowded and chase risk is elevated"
    if status == "fading":
        return "theme attention and capital are fading"
    return "ranked in market attention heat list"


def _lifecycle_transitions_by_key(project_root: Path) -> dict[str, dict[str, Any]]:
    path = project_root / "data" / "state" / "state_transitions.jsonl"
    result: dict[str, dict[str, Any]] = {}
    for row in _iter_jsonl(path):
        if not isinstance(row, dict):
            continue
        summary = _lifecycle_transition_summary(row, path)
        keys = [str(row.get("theme_id") or ""), str(row.get("theme_name") or "")]
        for key in keys:
            if not key:
                continue
            current = result.get(key)
            summary_time = _parse_time(summary.get("changed_at")) or datetime.min.replace(tzinfo=timezone.utc)
            current_time = _parse_time(current.get("changed_at")) if current else None
            current_time = current_time or datetime.min.replace(tzinfo=timezone.utc)
            if current is None or summary_time >= current_time:
                result[key] = summary
    return result


def _lifecycle_transition_summary(row: dict[str, Any], path: Path) -> dict[str, Any]:
    transition = row.get("transition") if isinstance(row.get("transition"), dict) else {}
    changed_at = str(row.get("triggered_at") or row.get("timestamp") or transition.get("triggered_at") or "")
    evidence_ids = transition.get("evidence_ids") or row.get("evidence_ids") or []
    counter_ids = transition.get("counter_evidence_ids") or row.get("counter_evidence_ids") or []
    return {
        "layer": "lifecycle",
        "from_state": str(row.get("from_state") or transition.get("from_state") or ""),
        "to_state": str(row.get("to_state") or transition.get("to_state") or ""),
        "changed_at": changed_at,
        "changed_at_display": _local_time(changed_at),
        "basis": str(row.get("trigger_type") or transition.get("trigger_type") or "state_transition"),
        "confidence": float(row.get("confidence") or transition.get("confidence") or 0.0),
        "evidence_count": len(evidence_ids),
        "counter_evidence_count": len(counter_ids),
        "expected_horizon": str(transition.get("expected_horizon") or row.get("expected_horizon") or ""),
        "source_path": str(path),
    }


def _lifecycle_transition_for(theme_id: str, name: str, transitions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return transitions.get(theme_id) or transitions.get(name) or {
        "layer": "lifecycle",
        "from_state": "",
        "to_state": "",
        "changed_at": "",
        "changed_at_display": "",
        "basis": "",
        "confidence": 0.0,
        "evidence_count": 0,
        "counter_evidence_count": 0,
        "expected_horizon": "",
        "source_path": "",
    }


def _rotation_candidates_by_name(attention: dict[str, Any]) -> dict[str, dict[str, Any]]:
    details = attention.get("rotation_candidate_details") if isinstance(attention.get("rotation_candidate_details"), list) else []
    result: dict[str, dict[str, Any]] = {}
    for item in details:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name:
            result[name] = item
    for name in attention.get("rotation_candidates") or []:
        text = str(name or "")
        if text:
            result.setdefault(text, {"name": text, "stage": "rotation_watch"})
    return result


def _report_date(report: dict[str, Any]) -> str:
    return str(report.get("date") or "")


def _theme_diagnostics_by_name(theme_diagnostics: list[Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in theme_diagnostics:
        if not isinstance(item, dict):
            continue
        name = str(item.get("theme_name") or item.get("name") or "").strip()
        if not name:
            continue
        current = result.setdefault(
            name,
            {
                "theme_name": name,
                "theme_id": item.get("theme_id") or "",
                "display_name": item.get("display_name") or name,
                "status": item.get("status") or "",
                "blocked": bool(item.get("blocked")),
                "available_evidence": [],
                "missing_evidence": [],
                "evidence_count": 0,
            },
        )
        current["blocked"] = bool(current.get("blocked")) or bool(item.get("blocked"))
        if str(item.get("status") or "") == "blocked":
            current["status"] = "blocked"
        elif not current.get("status"):
            current["status"] = item.get("status") or ""
        if not current.get("theme_id") and item.get("theme_id"):
            current["theme_id"] = item.get("theme_id")
        current["evidence_count"] = max(int(current.get("evidence_count") or 0), int(item.get("evidence_count") or 0))
        current["available_evidence"] = _dedupe_texts([*current.get("available_evidence", []), *(item.get("available_evidence") or [])])
        current["missing_evidence"] = _dedupe_texts([*current.get("missing_evidence", []), *(item.get("missing_evidence") or [])])
    return result


def _theme_meta_from_snapshot(snapshot: dict[str, Any], theme_id: str) -> dict[str, str]:
    if not isinstance(snapshot, dict) or not theme_id:
        return {}
    for item in snapshot.get("theme_diagnostics") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("theme_id") or "") != theme_id:
            continue
        name = str(item.get("theme_name") or item.get("name") or "").strip()
        display_name = str(item.get("display_name") or name).strip()
        if name:
            return {"theme_name": name, "display_name": display_name or name}
    attention = snapshot.get("market_attention") if isinstance(snapshot.get("market_attention"), dict) else {}
    for row in attention.get("theme_rank") or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("theme_id") or "") != theme_id:
            continue
        name = str(row.get("theme_name") or row.get("name") or "").strip()
        display_name = str(row.get("display_name") or name).strip()
        if name:
            return {"theme_name": name, "display_name": display_name or name}
    return {}


def _side_feedback_score(
    row: dict[str, Any],
    diagnostics: dict[str, Any],
    status: str,
    top_score: float,
    blocked: bool,
    rotation_detail: dict[str, Any],
    intraday_metrics: dict[str, Any] | None = None,
) -> float:
    available = set(map(str, diagnostics.get("available_evidence") or []))
    missing = set(map(str, diagnostics.get("missing_evidence") or []))
    evidence_count = int(diagnostics.get("evidence_count") or 0)
    has_feedback = bool({"event_reaction", "intraday_capital", "relative_strength", "leader"} & available)
    if not has_feedback and not rotation_detail:
        return 0.0
    if evidence_count < 3 and not rotation_detail:
        return 0.0
    rank = max(1, int(row.get("rank") or 9999))
    score = float(row.get("score") or 0.0)
    share = float(row.get("share") or 0.0)
    score_ratio = score / top_score if top_score > 0 else 0.0
    low_position = max(0.0, min(1.0, (rank - 10) / 90))
    evidence_quality = min(1.0, len(available & {"event_reaction", "intraday_capital", "leader", "news", "relative_strength", "breadth", "breadth_delta"}) / 6.0)
    funds_quality = min(1.0, max(share / 0.012, score_ratio / 0.08))
    blocked_bonus = 0.15 if blocked or bool(diagnostics.get("blocked")) or status == "blocked" else 0.0
    rotation_bonus = 0.20 if rotation_detail else 0.0
    missing_penalty = 0.10 if "breadth" in missing else 0.0
    intraday_score = _intraday_feedback_score(intraday_metrics or {})
    intraday_adjustment = 0.0
    if (intraday_metrics or {}).get("available"):
        intraday_adjustment = (intraday_score - 0.45) * 0.22
    score_value = low_position * 0.24 + evidence_quality * 0.36 + funds_quality * 0.20 + blocked_bonus + rotation_bonus + intraday_adjustment - missing_penalty
    return max(0.0, min(1.0, score_value))


def _intraday_metrics(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("intraday_metrics") if isinstance(row.get("intraday_metrics"), dict) else {}
    if not raw:
        return {}
    return {
        "available": bool(raw.get("available", True)),
        "confirmed_breadth": _bounded_float(raw.get("confirmed_breadth")),
        "capital_intensity": _bounded_float(raw.get("capital_intensity")),
        "leader_change_pct": _safe_float(raw.get("leader_change_pct")),
        "positive_ratio": _bounded_float(raw.get("positive_ratio")),
        "avg_change_pct": _safe_float(raw.get("avg_change_pct")),
        "sample_size": int(_safe_float(raw.get("sample_size"))),
        "confirmed_count": int(_safe_float(raw.get("confirmed_count"))),
        "quote_coverage": _bounded_float(raw.get("quote_coverage"), default=1.0),
    }


def _intraday_feedback_score(metrics: dict[str, Any]) -> float:
    if not metrics or not metrics.get("available"):
        return 0.0
    breadth = _bounded_float(metrics.get("confirmed_breadth"))
    capital = _bounded_float(metrics.get("capital_intensity"))
    positive = _bounded_float(metrics.get("positive_ratio"))
    avg_change = _safe_float(metrics.get("avg_change_pct"))
    leader_change = _safe_float(metrics.get("leader_change_pct"))
    coverage = _bounded_float(metrics.get("quote_coverage"), default=1.0)
    breadth_score = min(1.0, breadth / 0.50)
    positive_score = min(1.0, positive / 0.65)
    avg_score = _bounded_float((avg_change + 0.01) / 0.05)
    leader_score = min(1.0, max(0.0, leader_change) / 0.08)
    raw = breadth_score * 0.34 + positive_score * 0.24 + avg_score * 0.18 + capital * 0.14 + leader_score * 0.10
    if breadth < 0.08 and positive < 0.35:
        raw *= 0.55
    if avg_change < -0.005 and positive < 0.45:
        raw *= 0.72
    if coverage < 0.80:
        raw *= 0.70 + coverage * 0.30
    return max(0.0, min(1.0, raw))


def _intraday_reason(metrics: dict[str, Any]) -> str:
    if not metrics or not metrics.get("available"):
        return ""
    breadth = _bounded_float(metrics.get("confirmed_breadth"))
    positive = _bounded_float(metrics.get("positive_ratio"))
    avg_change = _safe_float(metrics.get("avg_change_pct"))
    if breadth < 0.08 and positive < 0.35:
        return "weak_intraday_breadth"
    if avg_change < -0.005 and positive < 0.45:
        return "weak_intraday_avg_change"
    if breadth >= 0.30 and positive >= 0.55 and avg_change > 0:
        return "intraday_breadth_confirmed"
    return ""


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _bounded_float(value: Any, default: float = 0.0) -> float:
    return max(0.0, min(1.0, _safe_float(value, default=default)))


def _is_main_theme_extension(name: str, leading: set[str]) -> bool:
    if name in leading:
        return True
    return any(main and (main in name or name in main) for main in leading)


def _side_feedback_reason(name: str, rank: int, feedback_score: float, diagnostics: dict[str, Any], source_status: str) -> str:
    available = set(map(str, diagnostics.get("available_evidence") or []))
    missing = set(map(str, diagnostics.get("missing_evidence") or []))
    proof = []
    if "intraday_capital" in available:
        proof.append("盘中资金")
    if "event_reaction" in available:
        proof.append("事件反馈")
    if "relative_strength" in available:
        proof.append("相对强度")
    if "breadth" in available or "breadth_delta" in available:
        proof.append("扩散")
    if not proof:
        proof.append("低位反馈")
    caution = "，扩散率仍需确认" if "breadth" in missing else ""
    blocked = "，原状态受主线卡位" if diagnostics.get("blocked") or source_status == "blocked" else ""
    return f"{name} 支线反馈评分 {feedback_score:.2f}，资金排名第 {rank}，证据包含{'、'.join(proof)}{blocked}{caution}。"


def _dedupe_texts(values: list[Any]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = str(value or "")
        if text and text not in result:
            result.append(text)
    return result


def _theme_diagnosis(name: str, rank: int, status: str, signal: dict[str, Any], rotation_detail: dict[str, Any] | None = None) -> str:
    priority = signal.get("priority")
    if priority:
        return f"已有 {priority} 交易信号：{signal.get('why_now') or '等待人工复核'}"
    if status == "rotation_watch":
        detail = rotation_detail or {}
        main_theme = str(detail.get("main_theme") or "主线")
        return f"{name} 轮动观察：{main_theme} 转弱时出现支线反馈，排名第 {rank}；尚未形成 P0/P1/P2 交易信号，需继续等待扩散率和成交额确认。"
    status_text = {
        "leading": "当前主导题材",
        "blocked": "当前热门但被更强主线卡位",
        "released": "注意力出现释放，值得跟踪是否二次加强",
        "crowded": "热度拥挤，追高风险上升",
        "fading": "资金边际退潮",
        "hot": "资金注意力靠前",
    }.get(status, "资金注意力靠前")
    return f"{name} {status_text}，资金注意力排名第 {rank}，但尚未形成 P0/P1/P2 交易信号；需要继续等待资金确认、状态切换和可执行失败条件。"


def _timeline_signal_details(signal: dict[str, Any]) -> dict[str, Any]:
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    return {
        "ranking_score": signal.get("ranking_score", 0),
        "effective_score": signal.get("effective_score", 0),
        "confidence": signal.get("confidence", 0),
        "evidence_count": len(signal.get("evidence_ids") or []),
        "counter_evidence_count": len(signal.get("counter_evidence_ids") or []),
        "leader_count": len(signal.get("leader_pool") or []),
        "pool_count": len(signal.get("sector_equal_pool") or []),
        "features": features,
    }


def _second_wave_summary(signal: dict[str, Any]) -> dict[str, Any]:
    if not signal:
        return {
            "stage": "none",
            "stage_label": "暂无二次发酵证据",
            "score": 0.0,
            "event_reaction": 0.0,
            "chip_cooling": 0.0,
            "historical_hit_rate": 0.0,
            "pre_runup_risk": 0.0,
        }
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    details = signal.get("evidence_details") if isinstance(signal.get("evidence_details"), list) else []
    event_value = _detail_value(details, "event_reaction")
    effectiveness_value = _detail_value(details, "effectiveness")
    score = float(features.get("second_wave_score") or 0.0)
    event_reaction = max(float(features.get("event_reaction") or 0.0), _detail_number(details, "event_reaction", "avg_abnormal_return"))
    chip_cooling = max(float(features.get("chip_cooling") or 0.0), _detail_number(details, "chip_cooling", "chip_cooling_score"))
    historical_hit_rate = max(float(features.get("historical_hit_rate") or 0.0), _detail_number(details, "effectiveness", "historical_hit_rate"))
    pre_runup_risk = max(float(features.get("pre_runup_risk") or 0.0), _detail_number(details, "event_reaction", "max_pre_runup"))
    evidence_types = {str(item.get("evidence_type") or "") for item in details if isinstance(item, dict)}
    from_state = str(signal.get("from_state") or "")
    to_state = str(signal.get("to_state") or "")
    old_logic_context = (
        from_state == "dormant"
        or to_state in {"resurrection", "fake_rebound"}
        or bool(evidence_types.intersection({"effectiveness", "chip_cooling", "weak_price"}))
        or chip_cooling > 0
        or historical_hit_rate > 0
    )
    if not old_logic_context:
        stage = "none"
    elif to_state == "fake_rebound" or "weak_price" in evidence_types:
        stage = "failed_resurgence"
    elif to_state == "resurrection" and score >= 0.65 and event_reaction > 0 and chip_cooling >= 0.5:
        stage = "second_wave_confirm"
    elif event_reaction > 0:
        stage = "funds_probe"
    elif to_state == "resurrection" or evidence_types.intersection({"effectiveness", "chip_cooling"}):
        stage = "resurgence_watch"
    else:
        stage = "none"
    labels = {
        "none": "暂无二次发酵证据",
        "resurgence_watch": "旧逻辑复燃观察",
        "funds_probe": "资金试探",
        "second_wave_confirm": "二次发酵确认",
        "failed_resurgence": "复燃失败/假反弹",
    }
    return {
        "stage": stage,
        "stage_label": labels.get(stage, stage),
        "score": score,
        "event_reaction": event_reaction,
        "chip_cooling": chip_cooling,
        "historical_hit_rate": historical_hit_rate,
        "pre_runup_risk": pre_runup_risk,
        "event_time": str(event_value.get("event_time") or ""),
        "news_events": _detail_events(details, "news"),
        "price_scores": _detail_scores(details, {"event_reaction", "leader", "intraday_capital"}),
        "history_samples": list(effectiveness_value.get("similar_past") or [])[:8],
    }


def _detail_value(details: list[Any], evidence_type: str) -> dict[str, Any]:
    for item in details:
        if not isinstance(item, dict) or str(item.get("evidence_type") or "") != evidence_type:
            continue
        value = item.get("value")
        return value if isinstance(value, dict) else {}
    return {}


def _detail_events(details: list[Any], evidence_type: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for item in details:
        if not isinstance(item, dict) or str(item.get("evidence_type") or "") != evidence_type:
            continue
        value = item.get("value") if isinstance(item.get("value"), dict) else {}
        for event in value.get("events") or []:
            if not isinstance(event, dict):
                continue
            events.append({
                "title": str(event.get("title") or event.get("summary") or event.get("text") or ""),
                "date": str(event.get("date") or event.get("event_time") or event.get("timestamp") or ""),
                "source": str(event.get("source") or ""),
                "summary": str(event.get("summary") or event.get("text") or ""),
            })
    return events[:12]


def _detail_scores(details: list[Any], evidence_types: set[str]) -> list[dict[str, Any]]:
    scores: list[dict[str, Any]] = []
    for item in details:
        if not isinstance(item, dict) or str(item.get("evidence_type") or "") not in evidence_types:
            continue
        value = item.get("value") if isinstance(item.get("value"), dict) else {}
        for score in value.get("scores") or []:
            if not isinstance(score, dict):
                continue
            scores.append({**score, "evidence_type": str(item.get("evidence_type") or "")})
    return scores[:20]


def _detail_number(details: list[Any], evidence_type: str, key: str) -> float:
    for item in details:
        if not isinstance(item, dict) or str(item.get("evidence_type") or "") != evidence_type:
            continue
        value = item.get("value") if isinstance(item.get("value"), dict) else {}
        try:
            return float(value.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _detail_event_time(details: list[Any]) -> str:
    for evidence_type in ("event_reaction", "news", "weak_price", "weak_funds"):
        for item in details:
            if not isinstance(item, dict) or str(item.get("evidence_type") or "") != evidence_type:
                continue
            value = item.get("value") if isinstance(item.get("value"), dict) else {}
            for key in ("event_time", "event_date", "timestamp"):
                text = str(value.get(key) or item.get(key) or "").strip()
                if text:
                    return text
    return ""


def _max_metric(source: dict[str, Any], *keys_or_values: Any) -> float:
    values: list[float] = []
    for item in keys_or_values:
        if isinstance(item, str):
            values.append(_to_float(source.get(item)))
        else:
            values.append(_to_float(item))
    return max(values) if values else 0.0


def _boolish_metric(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value) > 0
    return str(value or "").strip().lower() in {"true", "yes", "1", "release", "released"}


def _second_wave_context_for_signal(signal: dict[str, Any], feature_context: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    if not feature_context:
        return {}
    for key in (
        str(signal.get("theme_id") or ""),
        str(signal.get("theme_name") or ""),
        str(signal.get("display_name") or ""),
    ):
        key = key.strip()
        row = feature_context.get(key)
        if isinstance(row, dict):
            return row
    return {}


def _evidence_groups(signal: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {
        "催化证据": [],
        "资金证据": [],
        "强度证据": [],
        "扩散证据": [],
        "卡位证据": [],
        "反证据": [],
    }
    if not signal:
        return groups
    groups["二次发酵证据"] = []
    evidence_ids = list(signal.get("evidence_ids") or [])
    counter_ids = list(signal.get("counter_evidence_ids") or [])
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    second_wave = _second_wave_summary(signal)
    if second_wave["stage"] != "none":
        groups["二次发酵证据"].append({
            "title": second_wave["stage_label"],
            "claim": "历史有效性、筹码冷却、事件后反应和注意力释放共同用于判断旧逻辑是否进入二次发酵。",
            "metrics": {
                "second_wave_score": second_wave["score"],
                "event_reaction": second_wave["event_reaction"],
                "chip_cooling": second_wave["chip_cooling"],
                "historical_hit_rate": second_wave["historical_hit_rate"],
                "pre_runup_risk": second_wave["pre_runup_risk"],
            },
            "confidence": signal.get("confidence", 0),
        })
    if any("news" in str(eid) for eid in evidence_ids) or signal.get("why_now"):
        groups["催化证据"].append({
            "title": "题材催化",
            "claim": signal.get("why_now") or "信号携带催化证据",
            "metrics": {"evidence_ids": [eid for eid in evidence_ids if "news" in str(eid)]},
            "confidence": signal.get("confidence", 0),
        })
    if features.get("amount_confirmation") or features.get("capital_intensity") or any("capital" in str(eid) for eid in evidence_ids):
        groups["资金证据"].append({
            "title": "资金确认",
            "claim": "成交额或盘中资金扩张支持题材进入可交易状态。",
            "metrics": {
                "amount_confirmation": features.get("amount_confirmation", 0),
                "capital_intensity": features.get("capital_intensity", 0),
            },
            "confidence": signal.get("confidence", 0),
        })
    if "leader_rs" in features or any("leader" in str(eid) or "rs" in str(eid) for eid in evidence_ids):
        groups["强度证据"].append({
            "title": "龙头和相对强度",
            "claim": "龙头池和相对强度支持状态切换。",
            "metrics": {
                "leader_rs": features.get("leader_rs", 0),
                "leaders": signal.get("leader_pool") or [],
            },
            "confidence": signal.get("confidence", 0),
        })
    if "breadth" in features or any("breadth" in str(eid) for eid in evidence_ids):
        groups["扩散证据"].append({
            "title": "题材扩散",
            "claim": "题材池内扩散率达到确认要求。",
            "metrics": {
                "breadth": features.get("breadth", 0),
                "sample_size": len(signal.get("sector_equal_pool") or []),
            },
            "confidence": signal.get("confidence", 0),
        })
    if "attention_release" in features or "blocked" in features:
        groups["卡位证据"].append({
            "title": "注意力和卡位",
            "claim": "当前信号结合了注意力释放与卡位状态。",
            "metrics": {
                "attention_release": features.get("attention_release", 0),
                "blocked": features.get("blocked", False),
                "crowding": features.get("crowding", 0),
            },
            "confidence": signal.get("confidence", 0),
        })
    failure = signal.get("failure_condition") or []
    if failure or counter_ids:
        groups["反证据"].append({
            "title": "失效条件",
            "claim": "；".join(map(str, failure)) or "存在反证据",
            "metrics": {"counter_evidence_ids": counter_ids},
            "confidence": 1.0,
        })
    return groups


def _evidence_details(signal: dict[str, Any]) -> list[dict[str, Any]]:
    if not signal:
        return []
    persisted = signal.get("evidence_details")
    if isinstance(persisted, list) and persisted:
        return [_persisted_evidence_detail(item, signal) for item in persisted if isinstance(item, dict)]
    evidence_ids = list(signal.get("evidence_ids") or [])
    counter_ids = list(signal.get("counter_evidence_ids") or [])
    features = signal.get("ranking_features") if isinstance(signal.get("ranking_features"), dict) else {}
    details = [_evidence_detail_for_id(str(eid), signal, features, counter=False) for eid in evidence_ids]
    details.extend(_evidence_detail_for_id(str(eid), signal, features, counter=True) for eid in counter_ids)
    if not details and features:
        details.append(_evidence_detail_for_id("ranking_features", signal, features, counter=False))
    return details


def _persisted_evidence_detail(item: dict[str, Any], signal: dict[str, Any]) -> dict[str, Any]:
    evidence_type = str(item.get("evidence_type") or _infer_evidence_type(str(item.get("evidence_id") or "")))
    group = {
        "news": "催化证据",
        "leader": "强度证据",
        "relative_strength": "强度证据",
        "breadth": "扩散证据",
        "intraday_capital": "资金证据",
        "benchmark_invalid": "反证据",
        "counter": "反证据",
    }.get("counter" if item.get("counter") else evidence_type, "资金证据")
    if evidence_type in {"event_reaction", "effectiveness", "chip_cooling"}:
        group = "二次发酵证据"
    elif evidence_type == "breadth_delta":
        group = "扩散证据"
    elif evidence_type == "weak_price":
        group = "反证据"
    value = item.get("value") if isinstance(item.get("value"), dict) else {}
    metrics = _persisted_evidence_metrics(evidence_type, value)
    driver = _driver_assessment(evidence_type, value, metrics, counter=bool(item.get("counter")))
    return {
        "evidence_id": item.get("evidence_id", ""),
        "evidence_type": "counter" if item.get("counter") else evidence_type,
        "group": group,
        "claim": _claim_text(str(item.get("claim") or "")),
        "metrics": metrics,
        **driver,
        "value": value,
        "confidence": item.get("confidence", signal.get("confidence", 0)),
        "timestamp": item.get("timestamp", ""),
        "source_ref": item.get("source_ref", ""),
        "source_signal_id": signal.get("signal_id", ""),
        "source_theme_id": signal.get("theme_id", ""),
        "source_path": signal.get("_source_path", ""),
        "supports_state": item.get("supports_state", signal.get("to_state", "")),
        "opposes_state": item.get("opposes_state", ""),
        "raw_signal": {key: value for key, value in signal.items() if not str(key).startswith("_")},
        "raw_payload": item,
    }


def _persisted_evidence_metrics(evidence_type: str, value: dict[str, Any]) -> dict[str, Any]:
    if evidence_type == "news":
        return {
            "events_count": len(value.get("events") or []),
            "catalyst_count": value.get("count", 0),
        }
    if evidence_type in {"leader", "intraday_capital"}:
        return {
            "leaders": value.get("leaders", []),
            "scores_count": len(value.get("scores") or []),
            "breadth": value.get("breadth", 0),
            "capital_intensity": value.get("capital_intensity", 0),
        }
    if evidence_type == "relative_strength":
        return {"best_code": value.get("best_code", ""), "best_rs": value.get("best_rs", 0)}
    if evidence_type == "breadth":
        return {"breadth": value.get("breadth", 0), "sample_size": value.get("sample_size", 0)}
    if evidence_type == "breadth_delta":
        return {
            "breadth": value.get("breadth", 0),
            "sample_size": value.get("sample_size", 0),
            "confirmed_count": value.get("confirmed_count", 0),
        }
    if evidence_type == "event_reaction":
        scores = [score for score in value.get("scores") or [] if isinstance(score, dict)]
        abnormal_returns = [_score_abnormal_return(score) for score in scores]
        positive_scores = [item for item in abnormal_returns if item > 0]
        return {
            "avg_abnormal_return": value.get("avg_abnormal_return", 0),
            "breadth": value.get("breadth", 0),
            "confirmed_count": value.get("confirmed_count", len(positive_scores)),
            "sample_size": value.get("sample_size", len(scores)),
            "max_pre_runup": value.get("max_pre_runup", 0),
            "event_time": value.get("event_time", ""),
            "scores_count": len(scores),
            "positive_scores_count": len(positive_scores),
            "max_abnormal_return": max(abnormal_returns) if abnormal_returns else value.get("avg_abnormal_return", 0),
        }
    if evidence_type == "effectiveness":
        return {
            "effective_score": value.get("effective_score", 0),
            "historical_hit_rate": value.get("historical_hit_rate", 0),
            "avg_excess_return_leader": value.get("avg_excess_return_leader", 0),
            "sample_size": value.get("sample_size", 0),
            "best_horizon": value.get("best_horizon", ""),
        }
    if evidence_type == "chip_cooling":
        return {
            "chip_cooling_score": value.get("chip_cooling_score", 0),
            "dormancy_days": value.get("dormancy_days", 0),
            "time_cooling_score": value.get("time_cooling_score", 0),
            "leader_drawdown_score": value.get("leader_drawdown_score", 0),
        }
    if evidence_type == "weak_price":
        return {
            "avg_abnormal_return": value.get("avg_abnormal_return", 0),
            "breadth": value.get("breadth", 0),
            "sample_size": value.get("sample_size", 0),
        }
    return dict(value)


def _driver_assessment(evidence_type: str, value: dict[str, Any], metrics: dict[str, Any], counter: bool = False) -> dict[str, Any]:
    if counter or evidence_type in {"weak_price", "benchmark_invalid"}:
        return {"driver_class": "counter_evidence", "driver_effectiveness": abs(_float_metric(metrics, "avg_abnormal_return"))}
    if evidence_type == "event_reaction":
        avg_return = _float_metric(metrics, "avg_abnormal_return")
        max_return = _float_metric(metrics, "max_abnormal_return")
        breadth = _float_metric(metrics, "breadth")
        positive = int(metrics.get("positive_scores_count") or 0)
        effectiveness = max(avg_return, max_return, 0.0)
        if avg_return < 0 and max_return <= 0:
            driver_class = "counter_evidence"
        elif effectiveness > 0 and (breadth > 0 or positive > 0):
            driver_class = "effective_driver"
        elif metrics.get("scores_count") or metrics.get("sample_size"):
            driver_class = "noise"
        else:
            driver_class = "unknown"
        return {"driver_class": driver_class, "driver_effectiveness": effectiveness}
    if evidence_type == "effectiveness":
        effectiveness = max(_float_metric(metrics, "effective_score"), _float_metric(metrics, "historical_hit_rate"))
        return {"driver_class": "effective_driver" if effectiveness > 0 else "unknown", "driver_effectiveness": effectiveness}
    if evidence_type == "chip_cooling":
        effectiveness = _float_metric(metrics, "chip_cooling_score")
        return {"driver_class": "setup_filter" if effectiveness > 0 else "unknown", "driver_effectiveness": effectiveness}
    if evidence_type in {"leader", "relative_strength", "breadth", "breadth_delta", "intraday_capital"}:
        effectiveness = max(
            _float_metric(metrics, "leader_rs"),
            _float_metric(metrics, "best_rs"),
            _float_metric(metrics, "breadth"),
            _float_metric(metrics, "capital_intensity"),
            _float_metric(metrics, "amount_confirmation"),
        )
        return {"driver_class": "effective_driver" if effectiveness > 0 else "unknown", "driver_effectiveness": effectiveness}
    if evidence_type == "news":
        count = int(metrics.get("events_count") or metrics.get("catalyst_count") or 0)
        return {"driver_class": "potential_driver" if count else "unknown", "driver_effectiveness": float(count)}
    return {"driver_class": "unknown", "driver_effectiveness": 0.0}


def _score_abnormal_return(score: dict[str, Any]) -> float:
    for key in ("abnormal_return", "excess_return", "rs"):
        if score.get(key) is not None:
            return _to_float(score.get(key))
    if score.get("return") is not None and score.get("benchmark_return") is not None:
        return _to_float(score.get("return")) - _to_float(score.get("benchmark_return"))
    return 0.0


def _float_metric(metrics: dict[str, Any], key: str) -> float:
    return _to_float(metrics.get(key))


def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _claim_text(claim: str) -> str:
    labels = {
        "catalyst density confirms the theme is active": "催化密度确认题材处于活跃状态。",
        "leader pool selected by recent relative strength": "龙头池由近期相对强度筛选确认。",
        "best candidate outperformed benchmark over the lookback window": "观察窗口内最佳候选股跑赢基准。",
        "theme pool showed broad benchmark-relative confirmation": "题材池相对基准形成较广泛确认。",
        "intraday price and amount expansion confirms capital is entering the theme": "盘中价格和成交额扩张确认资金正在进入题材。",
        "leader pool confirmed by intraday capital expansion": "龙头池由盘中资金扩张进一步确认。",
        "best intraday leader is outperforming with capital expansion": "盘中最强龙头伴随资金扩张跑赢。",
        "intraday capital confirmation is broad enough across the theme pool": "盘中资金确认在题材池内具备足够扩散。",
        "benchmark data is unavailable or stale; market evidence is disabled": "基准数据缺失或陈旧，市场证据被关闭。",
        "multiple catalysts": "多个催化同时出现。",
        "leader available": "龙头池可用。",
        "summary-level rs placeholder": "摘要级相对强度占位证据。",
        "summary-level breadth placeholder": "摘要级扩散占位证据。",
    }
    return labels.get(claim, claim)


def _evidence_detail_for_id(evidence_id: str, signal: dict[str, Any], features: dict[str, Any], counter: bool) -> dict[str, Any]:
    evidence_type = _infer_evidence_type(evidence_id)
    group = {
        "news": "催化证据",
        "leader": "强度证据",
        "relative_strength": "强度证据",
        "breadth": "扩散证据",
        "intraday_capital": "资金证据",
        "ranking_features": "资金证据",
        "counter": "反证据",
    }.get("counter" if counter else evidence_type, "资金证据")
    metrics = _evidence_metrics(evidence_type, signal, features)
    driver = _driver_assessment(evidence_type, {}, metrics, counter=counter)
    return {
        "evidence_id": evidence_id,
        "evidence_type": "counter" if counter else evidence_type,
        "group": group,
        "claim": _evidence_claim(evidence_type, signal),
        "metrics": metrics,
        **driver,
        "confidence": signal.get("confidence", 0),
        "source_signal_id": signal.get("signal_id", ""),
        "source_theme_id": signal.get("theme_id", ""),
        "source_path": signal.get("_source_path", ""),
        "supports_state": signal.get("to_state", ""),
        "opposes_state": signal.get("from_state", "") if counter else "",
        "raw_signal": {key: value for key, value in signal.items() if not str(key).startswith("_")},
        "raw_payload": {
            "evidence_id": evidence_id,
            "evidence_ids": signal.get("evidence_ids", []),
            "counter_evidence_ids": signal.get("counter_evidence_ids", []),
            "ranking_features": features,
            "leader_pool": signal.get("leader_pool", []),
            "sector_equal_pool": signal.get("sector_equal_pool", []),
            "failure_condition": signal.get("failure_condition", []),
        },
    }


def _infer_evidence_type(evidence_id: str) -> str:
    lowered = evidence_id.lower()
    if "event_reaction" in lowered:
        return "event_reaction"
    if "effectiveness" in lowered:
        return "effectiveness"
    if "chip_cooling" in lowered:
        return "chip_cooling"
    if "weak_price" in lowered:
        return "weak_price"
    if "news" in lowered:
        return "news"
    if "breadth_delta" in lowered:
        return "breadth_delta"
    if "intraday_capital" in lowered or "capital" in lowered:
        return "intraday_capital"
    if "leader" in lowered:
        return "leader"
    if "breadth" in lowered:
        return "breadth"
    if "rs" in lowered or "relative" in lowered:
        return "relative_strength"
    if "ranking" in lowered:
        return "ranking_features"
    return "ranking_features"


def _evidence_claim(evidence_type: str, signal: dict[str, Any]) -> str:
    if evidence_type == "news":
        return signal.get("why_now") or "题材催化支持信号。"
    if evidence_type == "leader":
        return "龙头池由相对强度或资金扩张确认。"
    if evidence_type == "relative_strength":
        return "相对强度跑赢 benchmark。"
    if evidence_type == "breadth":
        return "题材池扩散率达到状态切换要求。"
    if evidence_type == "intraday_capital":
        return "盘中资金扩张支持题材。"
    return "ranking features 支持当前排序。"


def _evidence_metrics(evidence_type: str, signal: dict[str, Any], features: dict[str, Any]) -> dict[str, Any]:
    if evidence_type == "news":
        return {"why_now": signal.get("why_now", ""), "catalyst_freshness": features.get("catalyst_freshness", "")}
    if evidence_type == "leader":
        return {"leaders": signal.get("leader_pool", []), "leader_rs": features.get("leader_rs", 0)}
    if evidence_type == "relative_strength":
        return {"leader_rs": features.get("leader_rs", 0), "ranking_score": signal.get("ranking_score", 0)}
    if evidence_type == "breadth":
        return {"breadth": features.get("breadth", 0), "sample_size": len(signal.get("sector_equal_pool") or [])}
    if evidence_type == "intraday_capital":
        return {
            "amount_confirmation": features.get("amount_confirmation", 0),
            "capital_intensity": features.get("capital_intensity", 0),
        }
    return dict(features)


def _flatten_pool_changes(changes: dict[str, Any], key: str) -> list[str]:
    result: list[str] = []
    for value in changes.values():
        if not isinstance(value, dict):
            continue
        for code in value.get(key) or []:
            code_str = str(code)
            if code_str and code_str not in result:
                result.append(code_str)
    return result


def _enrich_codes(codes: list[Any], universe: MarketUniverse, pool_type: str) -> list[dict[str, Any]]:
    rows = []
    seen: set[str] = set()
    for raw in codes:
        code = str(raw).strip()
        if not code or code in seen:
            continue
        seen.add(code)
        asset = universe.get(code)
        rows.append({
            "code": code,
            "name": asset.name if asset else code,
            "display_name": f"{code} {asset.name}" if asset else code,
            "industry": asset.industry if asset else "",
            "concepts": asset.concepts[:8] if asset else [],
            "pool_type": pool_type,
            "asset_type": asset.asset_type if asset else "",
            "exchange": asset.exchange if asset else "",
            "risk_flags": asset.risk_flags if asset else [],
        })
    return rows


def _artifact_summary(label: str, kind: str, path: Path, project_root: Path) -> dict[str, Any]:
    summary = _file_summary(path)
    encoded = quote(str(path), safe="")
    return {
        "label": label,
        "kind": kind,
        "path": str(path),
        "name": path.name,
        "size": summary.get("size", 0),
        "modified_at": summary.get("modified_at", ""),
        "preview_url": f"/api/report?path={encoded}",
        "download_url": f"/api/download?path={encoded}",
        "relative_path": _relative_path(path, project_root),
    }


def _relative_path(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _second_wave_profile_label(name: str) -> str:
    labels = {
        "best_second_wave": "二波综合最优",
        "best_precision": "高精确率",
        "best_recall": "高召回",
        "best_fake_rebound_filter": "假反弹过滤",
        "best_low_drawdown": "低回撤",
        "best_balanced": "均衡",
        "best_strict": "严格",
    }
    return labels.get(name, name)


def _second_wave_can_apply(item: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> bool:
    return bool(item.get("can_apply", False)) and not _second_wave_quality_flags(item, quality_gate)


def _second_wave_risk_flags(item: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> list[str]:
    flags = list(item.get("risk_flags") or [])
    for flag in _second_wave_quality_flags(item, quality_gate):
        if flag not in flags:
            flags.append(flag)
    return flags


def _second_wave_quality_flags(item: dict[str, Any], quality_gate: dict[str, Any] | None = None) -> list[str]:
    return active_second_wave_profile_quality_flags(item, quality_gate)


def _second_wave_quality_gate(recommendation: dict[str, Any] | None = None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    source: dict[str, Any] = {}
    recommendation = recommendation if isinstance(recommendation, dict) else {}
    payload = payload if isinstance(payload, dict) else {}
    if isinstance(recommendation.get("profile_quality_gate"), dict):
        source.update(recommendation["profile_quality_gate"])
    for payload_key, gate_key in (
        ("profile_min_recall", "min_recall"),
        ("profile_min_sample_count", "min_sample_count"),
        ("profile_min_trade_count", "min_trade_count"),
    ):
        if payload_key in payload and str(payload.get(payload_key) or "").strip() != "":
            source[gate_key] = payload.get(payload_key)
    return second_wave_profile_quality_gate(source)


def _second_wave_payload_has_quality_gate_override(payload: dict[str, Any] | None) -> bool:
    if not isinstance(payload, dict):
        return False
    return any(
        key in payload and str(payload.get(key) or "").strip() != ""
        for key in ("profile_min_recall", "profile_min_sample_count", "profile_min_trade_count")
    )


def _active_second_wave_status_label(reject_reasons: list[str]) -> str:
    reasons = set(reject_reasons)
    if "active_profile_missing" in reasons:
        return "尚未应用二波参数，正式系统使用生命周期默认值"
    if "active_profile_not_audited" in reasons:
        return "参数未审计，正式系统已回退生命周期默认值"
    if {"low_resurrection_recall", "low_sample_count", "low_trade_count"}.intersection(reasons):
        return "参数未通过质量门槛，正式系统已回退生命周期默认值"
    if reasons:
        return "参数审计不完整，正式系统已回退生命周期默认值"
    return "尚未应用二波参数，正式系统使用生命周期默认值"


def _second_wave_candidates_by_hash(recommendation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = recommendation.get("top_candidates") if isinstance(recommendation.get("top_candidates"), list) else []
    result: dict[str, dict[str, Any]] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        params_hash_value = str(item.get("params_hash") or "")
        if params_hash_value and params_hash_value not in result:
            result[params_hash_value] = item
    return result


def _second_wave_filter_waterfall(item: dict[str, Any]) -> dict[str, Any]:
    waterfall = item.get("filter_waterfall") if isinstance(item.get("filter_waterfall"), dict) else {}
    return dict(waterfall)


def _second_wave_missed_attribution(item: dict[str, Any]) -> dict[str, Any]:
    attribution = item.get("missed_attribution") if isinstance(item.get("missed_attribution"), dict) else {}
    if attribution:
        return dict(attribution)
    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    attribution = metrics.get("missed_attribution") if isinstance(metrics.get("missed_attribution"), dict) else {}
    return dict(attribution)


def _second_wave_primary_rejection(item: dict[str, Any]) -> dict[str, Any]:
    waterfall = _second_wave_filter_waterfall(item)
    primary = waterfall.get("rejected_by_primary") if isinstance(waterfall.get("rejected_by_primary"), list) else []
    for row in primary:
        if isinstance(row, dict) and row.get("reason") and str(row.get("reason")) != "fake_rebound_scope":
            return {"reason": row.get("reason", ""), "count": int(row.get("count") or 0)}
    for row in primary:
        if isinstance(row, dict) and row.get("reason"):
            return {"reason": row.get("reason", ""), "count": int(row.get("count") or 0)}
    rejected = waterfall.get("rejected_by") if isinstance(waterfall.get("rejected_by"), dict) else {}
    if not rejected:
        return {}
    meaningful = {key: value for key, value in rejected.items() if key != "fake_rebound_scope"}
    values = meaningful or rejected
    reason, count = sorted(values.items(), key=lambda entry: int(entry[1] or 0), reverse=True)[0]
    return {"reason": reason, "count": int(count or 0)}


def _second_wave_trade_stats(item: dict[str, Any]) -> dict[str, Any]:
    stats = item.get("trade_stats") if isinstance(item.get("trade_stats"), dict) else {}
    if stats:
        return dict(stats)
    selected_count = int(item.get("trade_count") or item.get("selected_count") or 0)
    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    return {
        "trade_count": selected_count,
        "horizon_result_count": selected_count,
        "exit_scenario_count": selected_count,
        "win_count": int(metrics.get("positive_selected_count") or 0),
        "loss_count": int(metrics.get("false_positive_count") or 0),
        "win_rate": item.get("win_rate", metrics.get("win_rate", metrics.get("hit_rate", 0))),
        "mean_excess_return": item.get("mean_excess_return", metrics.get("mean_excess_return", metrics.get("avg_primary_excess", 0))),
        "avg_excess_return": item.get("avg_excess_return", metrics.get("avg_excess_return", metrics.get("avg_primary_excess", 0))),
        "total_excess_return": item.get("total_excess_return", metrics.get("total_excess_return", 0)),
        "max_drawdown": item.get("max_drawdown", metrics.get("max_drawdown", 0)),
        "truncated": False,
    }


def _second_wave_trades(item: dict[str, Any]) -> list[dict[str, Any]]:
    trades = item.get("trades") if isinstance(item.get("trades"), list) else []
    result: list[dict[str, Any]] = []
    for row in trades:
        if not isinstance(row, dict):
            continue
        exits = _second_wave_trade_exits(row)
        result.append({
            "trade_index": int(row.get("trade_index") or len(result) + 1),
            "trade_id": str(row.get("trade_id") or row.get("signal_id") or ""),
            "signal_id": str(row.get("signal_id") or ""),
            "source_signal_ids": _string_list(row.get("source_signal_ids")),
            "theme_id": str(row.get("theme_id") or ""),
            "theme_name": str(row.get("theme_name") or ""),
            "triggered_at": str(row.get("triggered_at") or ""),
            "entry_action": str(row.get("entry_action") or "buy"),
            "exit_action": str(row.get("exit_action") or "exit_scenarios"),
            "target_type": str(row.get("target_type") or "leader_equal_basket"),
            "target_kind": str(row.get("target_kind") or "stock_equal_weight_basket"),
            "target_name": str(row.get("target_name") or row.get("target_type") or "leader_equal_basket"),
            "weighting": str(row.get("weighting") or "equal_weight"),
            "components": _string_list(row.get("components")),
            "component_count": int(row.get("component_count") or len(_string_list(row.get("components")))),
            "sector_components": _string_list(row.get("sector_components")),
            "sector_component_count": int(row.get("sector_component_count") or len(_string_list(row.get("sector_components")))),
            "horizon": str(row.get("horizon") or ""),
            "horizon_count": int(row.get("horizon_count") or len(exits)),
            "horizon_days": int(row.get("horizon_days") or 0),
            "entry_date": str(row.get("entry_date") or ""),
            "exit_date": str(row.get("exit_date") or ""),
            "sample_scope": str(row.get("sample_scope") or ""),
            "leader_equal_return": row.get("leader_equal_return", 0),
            "sector_equal_return": row.get("sector_equal_return", 0),
            "benchmark_return": row.get("benchmark_return", 0),
            "leader_excess_return": row.get("leader_excess_return", 0),
            "sector_excess_return": row.get("sector_excess_return", 0),
            "primary_excess_return": row.get("primary_excess_return", 0),
            "max_drawdown": row.get("max_drawdown", 0),
            "hit": bool(row.get("hit", False)),
            "second_wave_score": row.get("second_wave_score", 0),
            "best_exit_horizon": str(row.get("best_exit_horizon") or ""),
            "best_exit_return": row.get("best_exit_return", 0),
            "worst_exit_horizon": str(row.get("worst_exit_horizon") or ""),
            "worst_exit_return": row.get("worst_exit_return", 0),
            "exits": exits,
        })
    return result


def _second_wave_trade_exits(row: dict[str, Any]) -> list[dict[str, Any]]:
    raw = row.get("exits") if isinstance(row.get("exits"), list) else []
    result: list[dict[str, Any]] = []
    for exit_row in raw:
        if isinstance(exit_row, dict):
            result.append({
                "horizon": str(exit_row.get("horizon") or ""),
                "horizon_days": int(exit_row.get("horizon_days") or 0),
                "entry_date": str(exit_row.get("entry_date") or row.get("entry_date") or ""),
                "exit_date": str(exit_row.get("exit_date") or ""),
                "exit_action": str(exit_row.get("exit_action") or "sell_at_horizon_close"),
                "data_status": str(exit_row.get("data_status") or ""),
                "leader_equal_return": exit_row.get("leader_equal_return", 0),
                "sector_equal_return": exit_row.get("sector_equal_return", 0),
                "benchmark_return": exit_row.get("benchmark_return", 0),
                "leader_excess_return": exit_row.get("leader_excess_return", 0),
                "sector_excess_return": exit_row.get("sector_excess_return", 0),
                "primary_excess_return": exit_row.get("primary_excess_return", 0),
                "max_drawdown": exit_row.get("max_drawdown", 0),
                "hit": bool(exit_row.get("hit", False)),
            })
    if result:
        return result
    return [{
        "horizon": str(row.get("horizon") or ""),
        "horizon_days": int(row.get("horizon_days") or 0),
        "entry_date": str(row.get("entry_date") or ""),
        "exit_date": str(row.get("exit_date") or ""),
        "exit_action": "sell_at_horizon_close",
        "data_status": str(row.get("data_status") or ""),
        "leader_equal_return": row.get("leader_equal_return", 0),
        "sector_equal_return": row.get("sector_equal_return", 0),
        "benchmark_return": row.get("benchmark_return", 0),
        "leader_excess_return": row.get("leader_excess_return", 0),
        "sector_excess_return": row.get("sector_excess_return", 0),
        "primary_excess_return": row.get("primary_excess_return", 0),
        "max_drawdown": row.get("max_drawdown", 0),
        "hit": bool(row.get("hit", False)),
    }]


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if isinstance(value, tuple):
        return [str(item) for item in value if str(item or "").strip()]
    text = str(value or "").strip()
    if not text:
        return []
    return [item.strip() for item in text.split(",") if item.strip()]


def _date_option(value: object) -> str:
    text = str(value or "").strip()
    if len(text) == 10:
        try:
            datetime.fromisoformat(text)
        except ValueError:
            return ""
        return text
    return ""


def _option_choice(value: object, allowed: set[str], default: str) -> str:
    text = str(value or "").strip()
    return text if text in allowed else default


def _positive_int(value: object, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _non_negative_int(value: object, default: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return number if number >= 0 else default


def _non_negative_float(value: object, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 0 else default


def _second_wave_task_horizons(options: dict[str, Any]) -> str:
    raw = options.get("horizons")
    values = raw if isinstance(raw, list) else str(raw or "").split(",")
    result: list[str] = []
    for item in values:
        text = str(item).strip()
        if text in {"3", "5", "10"} and text not in result:
            result.append(text)
    return ",".join(result or ["3", "5"])


class GuiTaskArtifactService:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def latest_artifacts(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for task_name in ("doctor", "pre_market", "intraday", "post_market", "adaptive_backtest", "second_wave_backtest", "sync_store", "llm_check", "llm_auto_review", "llm_pre_review"):
            for item in self.artifacts_for_task(task_name):
                key = (str(item.get("label", "")), str(item.get("path", "")))
                if key in seen:
                    continue
                seen.add(key)
                rows.append({**item, "task": task_name})
        return rows

    def artifacts_for_task(self, task_name: str, log_path: str = "") -> list[dict[str, Any]]:
        config = GuiConfigStore(self.config_path).load()
        reports_root = Path(config.get("reports_root") or self.project_root / "reports")
        task = str(task_name or "").strip().lower()
        candidates: list[tuple[str, str, Path]] = []
        if log_path:
            candidates.append(("任务日志", "log", Path(log_path)))
        if task == "doctor":
            candidates.append(("环境检查 JSON", "json", self.project_root / "reports" / "gui" / "doctor_latest.json"))
        elif task == "llm_check":
            candidates.append(("LLM connectivity check", "json", self.project_root / "reports" / "gui" / "llm_check_latest.json"))
        elif task == "llm_auto_review":
            candidates.append(("LLM 自动复核", "json", self.project_root / "reports" / "gui" / "llm_auto_review_latest.json"))
            candidates.append(("LLM 复核账本", "jsonl", reports_root / "daily" / "llm_reviews.jsonl"))
        elif task == "llm_pre_review":
            candidates.append(("LLM 预复核", "json", self.project_root / "reports" / "gui" / "llm_pre_review_latest.json"))
            candidates.append(("LLM 复核账本", "jsonl", reports_root / "daily" / "llm_reviews.jsonl"))
        elif task == "pre_market":
            day = _latest_child(reports_root / "daily")
            if day:
                candidates.extend([
                    ("盘前报告", "markdown", day / "report.md"),
                    ("盘前快照", "json", day / "snapshot_pre_market.json"),
                    ("盘前信号", "jsonl", day / "signals.jsonl"),
                    ("Telegram dry-run", "jsonl", day / "telegram_pre_market.jsonl"),
                    ("盘前 doctor", "json", day / "doctor_pre_market.json"),
                ])
        elif task == "intraday":
            day = _latest_child(reports_root / "intraday")
            slot = _latest_child(day) if day else None
            if slot:
                candidates.extend([
                    ("盘中报告", "markdown", slot / "report.md"),
                    ("盘中快照", "json", slot / "snapshot.json"),
                    ("盘中信号", "jsonl", slot / "signals.jsonl"),
                    ("盘中行情快照", "json", slot / "intraday_quotes.json"),
                    ("Telegram dry-run", "jsonl", slot / "telegram.jsonl"),
                ])
        elif task == "post_market":
            day = _latest_child(reports_root / "daily")
            if day:
                candidates.extend([
                    ("T+1 Outcome", "jsonl", day / "outcomes_T1.jsonl"),
                    ("T+1 回测", "json", day / "backtest_T1.json"),
                    ("盘后报告", "markdown", day / "report.md"),
                ])
        elif task == "adaptive_backtest":
            recommendation = GuiAdaptiveBacktestService._latest_recommendation(reports_root)
            if recommendation:
                run_dir = recommendation.parent
                candidates.extend([
                    ("参数回测推荐", "json", run_dir / "recommendation.json"),
                    ("参数候选组合", "jsonl", run_dir / "candidate_params.jsonl"),
                    ("回测样本", "jsonl", next(iter(sorted(run_dir.glob("adaptive_samples_T*.jsonl"))), run_dir / "adaptive_samples_T5.jsonl")),
                    ("回测数据审计", "json", run_dir / "data_audit.json"),
                    ("回测源信号", "jsonl", next(iter(sorted(run_dir.glob("source_signals_T*.jsonl"))), run_dir / "source_signals_T5.jsonl")),
                    ("回测 outcome", "jsonl", next(iter(sorted(run_dir.glob("outcomes_T*.jsonl"))), run_dir / "outcomes_T5.jsonl")),
                ])
        elif task == "second_wave_backtest":
            recommendation = GuiSecondWaveBacktestService._latest_recommendation(reports_root)
            if recommendation:
                run_dir = recommendation.parent
                candidates.extend([
                    ("板块二波推荐", "json", run_dir / "second_wave_recommendation.json"),
                    ("板块二波候选参数", "jsonl", run_dir / "second_wave_candidate_params.jsonl"),
                    ("板块二波数据审计", "json", run_dir / "second_wave_data_audit.json"),
                    ("板块二波 Pareto", "json", run_dir / "second_wave_pareto.json"),
                    ("板块二波归因", "markdown", run_dir / "second_wave_attribution.md"),
                    ("二波样本 T+5", "jsonl", run_dir / "second_wave_samples_T5.jsonl"),
                    ("二波 outcome T+5", "jsonl", run_dir / "second_wave_outcomes_T5.jsonl"),
                ])
        elif task == "sync_store":
            storage = config.get("storage") if isinstance(config.get("storage"), dict) else {}
            candidates.append(("SQLite 状态库", "sqlite", Path(storage.get("path") or self.project_root / "data" / "themeflow.db")))
        return [_artifact_summary(label, kind, path, self.project_root) for label, kind, path in candidates if path.exists()]


class GuiTaskRegistry:
    def __init__(self, project_root: Path | str, config_path: Path | str) -> None:
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)

    def command_for(self, task_name: str, options: dict[str, Any] | None = None) -> list[str]:
        task = task_name.strip().lower()
        options = options if isinstance(options, dict) else {}
        if task == "doctor":
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "doctor",
                "--config",
                str(self.config_path),
                "--output",
                str(self.project_root / "reports" / "gui" / "doctor_latest.json"),
            ]
        if task == "llm_check":
            config = GuiConfigStore(self.config_path).load()
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "llm-check",
                "--routes-config",
                str(_llm_routes_path(self.project_root, self.config_path, config)),
                "--task",
                "resurrection_review",
                "--prompt",
                "ping",
                "--output",
                str(self.project_root / "reports" / "gui" / "llm_check_latest.json"),
            ]
        if task == "llm_auto_review":
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "llm-auto-review",
                "--project-root",
                str(self.project_root),
                "--config",
                str(self.config_path),
                "--limit",
                "8",
                "--source",
                "gui",
                "--output",
                str(self.project_root / "reports" / "gui" / "llm_auto_review_latest.json"),
            ]
        if task == "llm_pre_review":
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "llm-pre-review",
                "--project-root",
                str(self.project_root),
                "--config",
                str(self.config_path),
                "--limit",
                str(_positive_int(options.get("limit"), 20)),
                "--source",
                "gui",
                "--output",
                str(self.project_root / "reports" / "gui" / "llm_pre_review_latest.json"),
            ] + (["--no-external-news"] if bool(options.get("no_external_news")) else [])
        if task == "adaptive_backtest":
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "adaptive-backtest-auto",
                "--project-root",
                str(self.project_root),
                "--config",
                str(self.config_path),
                "--horizon-days",
                "5",
            ]
        if task == "second_wave_backtest":
            command = [
                sys.executable,
                "-m",
                "themeflow.cli",
                "second-wave-backtest",
                "--project-root",
                str(self.project_root),
                "--config",
                str(self.config_path),
                "--horizons",
                _second_wave_task_horizons(options),
                "--sample-scope",
                _option_choice(options.get("sample_scope"), {"resurrection", "fake_rebound", "dormant_candidate", "all"}, "all"),
                "--optimizer-mode",
                _option_choice(options.get("optimizer_mode"), {"coarse_to_fine", "full_grid", "successive_halving", "walk_forward"}, "coarse_to_fine"),
                "--max-combinations",
                str(_positive_int(options.get("max_combinations"), 20000)),
                "--max-workers",
                str(_positive_int(options.get("max_workers"), 4)),
                "--parallel-backend",
                _option_choice(options.get("parallel_backend"), {"process", "thread", "serial"}, "process"),
                "--profile-min-recall",
                str(_non_negative_float(options.get("profile_min_recall"), ACTIVE_PROFILE_MIN_RECALL)),
                "--profile-min-sample-count",
                str(_non_negative_int(options.get("profile_min_sample_count"), ACTIVE_PROFILE_MIN_SAMPLE_COUNT)),
                "--profile-min-trade-count",
                str(_non_negative_int(options.get("profile_min_trade_count"), ACTIVE_PROFILE_MIN_TRADE_COUNT)),
            ]
            start_date = _date_option(options.get("start_date"))
            end_date = _date_option(options.get("end_date"))
            if start_date:
                command.extend(["--start-date", start_date])
            if end_date:
                command.extend(["--end-date", end_date])
            if bool(options.get("allow_excessive")):
                command.append("--allow-excessive")
            return command
        if task == "sync_store":
            return [
                sys.executable,
                "-m",
                "themeflow.cli",
                "sync-store",
                "--project-root",
                str(self.project_root),
                "--config",
                str(self.config_path),
            ]
        scripts = {
            "pre_market": self.project_root / "scripts" / "pre_market.ps1",
            "intraday": self.project_root / "scripts" / "intraday.ps1",
            "post_market": self.project_root / "scripts" / "post_market.ps1",
        }
        if task not in scripts:
            raise ValueError(f"unknown gui task: {task_name}")
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(scripts[task])]

    def tasks(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "doctor",
                "label": "环境检查",
                "purpose": "检查配置、路径、benchmark 和可选 adapter 是否可用。",
                "when_to_use": "每日首次启动、配置变更后、数据异常时。",
                "outputs": "reports\\gui\\doctor_latest.json",
                "risk": "只读检查，不改交易状态。",
                "confirm_required": True,
            },
            {
                "name": "pre_market",
                "label": "盘前生成",
                "purpose": "生成当天盘前题材信号、报告和人工阅读材料。",
                "when_to_use": "开盘前或数据更新后。",
                "outputs": "reports\\daily\\YYYY-MM-DD",
                "risk": "会刷新当天日报和信号产物。",
                "confirm_required": True,
            },
            {
                "name": "intraday",
                "label": "盘中刷新",
                "purpose": "拉取实时行情，补充资金确认，更新盘中报告和状态。",
                "when_to_use": "10:30、13:30、14:30 或关键行情变化后。",
                "outputs": "reports\\intraday\\YYYY-MM-DD\\HH-mm 和 data\\state",
                "risk": "会写入盘中报告、状态快照和池子变化。",
                "confirm_required": True,
            },
            {
                "name": "post_market",
                "label": "盘后回灌",
                "purpose": "回灌 outcome，生成 backtest 和校准样本。",
                "when_to_use": "收盘后或行情数据更新后。",
                "outputs": "reports\\daily\\YYYY-MM-DD\\outcomes_T1.jsonl 和 backtest_T1.json",
                "risk": "会追加 outcome/backtest 产物。",
                "confirm_required": True,
            },
            {
                "name": "adaptive_backtest",
                "label": "参数回测",
                "purpose": "扫描正式信号和候选信号，自动补全 T+5 outcome，生成样本并遍历参数组合。",
                "when_to_use": "盘后 outcome 更新后、参数应用前、近期市场风格变化后。",
                "outputs": "reports\\backtest\\adaptive\\adaptive_*\\recommendation.json、candidate_params.jsonl、adaptive_samples_T5.jsonl 和 data_audit.json",
                "risk": "会读取行情并生成回测产物；不会自动应用参数，应用仍需一键确认。",
                "confirm_required": True,
            },
            {
                "name": "second_wave_backtest",
                "label": "板块二波专项回测",
                "purpose": "专门扫描 resurrection、fake_rebound 和 dormant candidate 样本，默认回放 T+3/T+5 outcome，并优化板块二波参数；T+10 仅在手动勾选时参与。",
                "when_to_use": "复盘板块二波策略、应用二波参数前、或者需要检查假反弹过滤效果时。",
                "outputs": "reports\\backtest\\second_wave\\second_wave_*\\second_wave_recommendation.json、second_wave_candidate_params.jsonl、second_wave_data_audit.json、second_wave_pareto.json",
                "risk": "只生成回测产物；不会自动应用参数，应用仍需在 GUI 卡片中确认。",
                "confirm_required": True,
            },
            {
                "name": "sync_store",
                "label": "SQLite sync",
                "purpose": "Sync append-only reports into the local queryable SQLite store.",
                "when_to_use": "After pre-market, intraday, post-market, backtest, or manual review writes new reports.",
                "outputs": "data\\themeflow.db",
                "risk": "Local persistence only; does not change trading signals or parameters.",
                "confirm_required": True,
            },
            {
                "name": "llm_check",
                "label": "LLM 连通性检查",
                "purpose": "检查分级 LLM 路由、provider 环境变量和 dry-run 响应是否可用。",
                "when_to_use": "配置 LLM 后、模型切换后、人工复核前。",
                "outputs": "reports\\gui\\llm_check_latest.json",
                "risk": "只检查 LLM 调用链，不触发交易状态或信号。",
                "confirm_required": True,
            },
            {
                "name": "llm_auto_review",
                "label": "LLM 自动复核",
                "purpose": "自动挑选高优先级、二次发酵或复燃相关题材，写入结构化非触发复核账本。",
                "when_to_use": "盘前/盘中信号生成后、人工复核前、市场主线切换时。",
                "outputs": "reports\\gui\\llm_auto_review_latest.json 和 reports\\daily\\llm_reviews.jsonl",
                "risk": "需要真实 LLM provider；未配置时只输出跳过状态，不写假复核，不触发交易状态。",
                "confirm_required": True,
            },
            {
                "name": "llm_pre_review",
                "label": "人工复核 LLM 预处理",
                "purpose": "为人工复核队列生成事实优先、可选外部新闻、正反方和汇总结论的非触发预复核。",
                "when_to_use": "盘前/盘中信号生成后、你进入人工复核页最终确认前。",
                "outputs": "reports\\gui\\llm_pre_review_latest.json 和 reports\\daily\\llm_reviews.jsonl",
                "risk": "增强人工复核，不改正式信号、生命周期状态或任何参数；外部新闻 agent 可关闭。",
                "confirm_required": True,
            },
        ]


@dataclass(slots=True)
class GuiTask:
    task_id: str
    name: str
    command: list[str]
    status: str = "queued"
    started_at: str = ""
    finished_at: str = ""
    returncode: int | None = None
    log_path: str = ""
    error: str = ""
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    progress: dict[str, Any] = field(default_factory=dict)
    log_tail: str = ""
    elapsed_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "name": self.name,
            "command": self.command,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "returncode": self.returncode,
            "log_path": self.log_path,
            "error": self.error,
            "artifacts": self.artifacts,
            "progress": self.progress,
            "log_tail": self.log_tail,
            "elapsed_seconds": self.elapsed_seconds,
        }


@dataclass
class GuiTaskManager:
    project_root: Path
    registry: GuiTaskRegistry
    tasks: dict[str, GuiTask] = field(default_factory=dict)

    def start(self, task_name: str, options: dict[str, Any] | None = None) -> GuiTask:
        command = self.registry.command_for(task_name, options)
        task_id = f"gui_{uuid4().hex[:12]}"
        log_dir = self.project_root / "reports" / "gui" / "tasks"
        log_dir.mkdir(parents=True, exist_ok=True)
        task = GuiTask(task_id=task_id, name=task_name, command=command, log_path=str(log_dir / f"{task_id}.log"))
        self.tasks[task_id] = task
        thread = threading.Thread(target=self._run, args=(task,), daemon=True)
        thread.start()
        return task

    def list(self) -> list[dict[str, Any]]:
        artifact_service = GuiTaskArtifactService(self.project_root, self.registry.config_path)
        rows = []
        for item in sorted(self.tasks.values(), key=lambda task: task.started_at, reverse=True):
            item.artifacts = artifact_service.artifacts_for_task(item.name, item.log_path)
            item.log_tail = _task_log_tail(Path(item.log_path))
            item.elapsed_seconds = _task_elapsed_seconds(item)
            rows.append(item.to_dict())
        return rows

    def _run(self, task: GuiTask) -> None:
        task.status = "running"
        task.started_at = datetime.now(timezone.utc).isoformat()
        log_path = Path(task.log_path)
        final_status = "failed"
        try:
            with log_path.open("w", encoding="utf-8") as fh:
                fh.write(f"$ {' '.join(task.command)}\n\n")
                fh.flush()
                try:
                    process = subprocess.Popen(
                        task.command,
                        cwd=str(self.project_root),
                        text=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        bufsize=1,
                        encoding="utf-8",
                        errors="replace",
                    )
                    assert process.stdout is not None
                    with process.stdout:
                        for line in process.stdout:
                            fh.write(line)
                            fh.flush()
                            _task_apply_progress(task, line)
                    task.returncode = process.wait()
                    final_status = "succeeded" if task.returncode == 0 else "failed"
                except Exception as exc:  # pragma: no cover - defensive boundary around local shell
                    task.error = str(exc)
                    fh.write(f"\nERROR: {exc}\n")
        except Exception as exc:  # pragma: no cover - defensive boundary around local filesystem
            task.error = str(exc)
        finally:
            task.finished_at = datetime.now(timezone.utc).isoformat()
            task.log_tail = _task_log_tail(log_path)
            task.elapsed_seconds = _task_elapsed_seconds(task)
            task.artifacts = GuiTaskArtifactService(self.project_root, self.registry.config_path).artifacts_for_task(task.name, task.log_path)
            task.status = final_status


def _task_apply_progress(task: GuiTask, line: str) -> None:
    raw = line.strip()
    if not raw.startswith("THEMEFLOW_PROGRESS "):
        return
    try:
        payload = json.loads(raw[len("THEMEFLOW_PROGRESS "):])
    except json.JSONDecodeError:
        return
    if not isinstance(payload, dict):
        return
    task.progress = payload


def _task_log_tail(path: Path, max_chars: int = 4000) -> str:
    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""
    return text[-max_chars:]


def _task_elapsed_seconds(task: GuiTask) -> float:
    started = _parse_time(task.started_at)
    if not started:
        return 0.0
    finished = _parse_time(task.finished_at) or datetime.now(timezone.utc)
    return max(0.0, round((finished - started).total_seconds(), 3))


def append_development_log(project_root: Path | str, message: str, area: str = "general") -> dict[str, str]:
    root = Path(project_root)
    path = root / "docs" / "development_log.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("# ThemeFlow Development Log\n\n本文件记录本地开发过程、决策、验证结果和后续迭代线索。\n", encoding="utf-8")
    timestamp = datetime.now(timezone.utc).isoformat()
    line = f"\n## {timestamp} [{area}]\n\n- {message.strip()}\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return {"path": str(path), "timestamp": timestamp, "area": area, "message": message.strip()}


def read_development_log(project_root: Path | str, max_chars: int = 20000) -> dict[str, str]:
    path = Path(project_root) / "docs" / "development_log.md"
    if not path.exists():
        return {"path": str(path), "content": ""}
    content = path.read_text(encoding="utf-8")
    return {"path": str(path), "content": content[-max_chars:]}
