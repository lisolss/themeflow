from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from themeflow.core.archive import atomic_write_json


DEFAULT_DATA_ROOT = Path(r"F:\share\trade_data")
DEFAULT_TRADE_ROOT = Path(r"C:\share\trade")


@dataclass(slots=True)
class DataHealthConfig:
    data_root: Path
    market_root: Path
    reports_root: Path
    start_date: str
    end_date: str
    trade_root: Path = DEFAULT_TRADE_ROOT
    project_root: Path | None = None
    qeyes_root: Path | None = None
    qtfw_root: Path | None = None
    python_executable: str = sys.executable
    auto_fill: bool = False
    fill_daily: bool = True
    fill_real_limit_pool: bool = True
    fill_review: bool = False
    fill_candidate_ticks: bool = False
    min_daily_valid_codes: int = 3000
    command_runner: Callable[[list[str], Path | None], dict[str, Any]] | None = None

    def __post_init__(self) -> None:
        self.data_root = Path(self.data_root)
        self.market_root = Path(self.market_root)
        self.reports_root = Path(self.reports_root)
        self.trade_root = Path(self.trade_root)
        self.qeyes_root = Path(self.qeyes_root or self.trade_root / "Qeyes")
        self.qtfw_root = Path(self.qtfw_root or self.trade_root / "qtfw")
        if self.project_root is not None:
            self.project_root = Path(self.project_root)


@dataclass(slots=True)
class DataFillAction:
    name: str
    status: str
    command: list[str] = field(default_factory=list)
    reason: str = ""
    output: str = ""
    returncode: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "command": self.command,
            "reason": self.reason,
            "output": self.output,
            "returncode": self.returncode,
        }


def audit_shadow_data_readiness(
    *,
    data_root: Path | str = DEFAULT_DATA_ROOT,
    market_root: Path | str | None = None,
    reports_root: Path | str,
    start_date: str,
    end_date: str,
    trade_root: Path | str = DEFAULT_TRADE_ROOT,
    project_root: Path | str | None = None,
    auto_fill: bool = False,
    fill_daily: bool = True,
    fill_real_limit_pool: bool = True,
    fill_review: bool = False,
    fill_candidate_ticks: bool = False,
    python_executable: str = sys.executable,
    command_runner: Callable[[list[str], Path | None], dict[str, Any]] | None = None,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    root = Path(data_root)
    config = DataHealthConfig(
        data_root=root,
        market_root=Path(market_root or root / "market"),
        reports_root=Path(reports_root),
        start_date=start_date,
        end_date=end_date,
        trade_root=Path(trade_root),
        project_root=Path(project_root) if project_root else None,
        python_executable=python_executable,
        auto_fill=auto_fill,
        fill_daily=fill_daily,
        fill_real_limit_pool=fill_real_limit_pool,
        fill_review=fill_review,
        fill_candidate_ticks=fill_candidate_ticks,
        command_runner=command_runner,
    )
    audit = _build_audit(config)
    if config.auto_fill:
        audit["fill_actions"] = [action.to_dict() for action in _run_fill_actions(config, audit)]
        audit["post_fill"] = _build_audit(config, include_fill_plan=False)
    if output_path:
        atomic_write_json(Path(output_path), audit)
    return audit


def _build_audit(config: DataHealthConfig, include_fill_plan: bool = True) -> dict[str, Any]:
    expected_days = _expected_trading_days(config)
    daily = _audit_daily_market(config, expected_days)
    limit_pool = _audit_real_limit_pool(config, expected_days)
    qeyes_review = _audit_qeyes_review(config, expected_days)
    candidate_ticks = _audit_candidate_ticks(config, expected_days)
    reports = _audit_reports(config, expected_days)
    unavailable = _unavailable_data()
    auto_backfillable = _auto_backfillable(daily, limit_pool, qeyes_review, candidate_ticks, reports)
    blockers = _blockers(daily, reports)
    warnings = _warnings(daily, limit_pool, qeyes_review, candidate_ticks, reports)
    result: dict[str, Any] = {
        "status": "blocked" if blockers else ("ready_with_warnings" if warnings else "ready"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "range": {"start": config.start_date, "end": config.end_date},
        "paths": {
            "data_root": str(config.data_root),
            "market_root": str(config.market_root),
            "reports_root": str(config.reports_root),
            "qeyes_root": str(config.qeyes_root),
            "qtfw_root": str(config.qtfw_root),
        },
        "expected_trading_days": expected_days,
        "daily_market": daily,
        "real_limit_pool": limit_pool,
        "qeyes_review": qeyes_review,
        "candidate_ticks": candidate_ticks,
        "second_wave_sources": reports,
        "unavailable_data": unavailable,
        "auto_backfillable": auto_backfillable,
        "blockers": blockers,
        "warnings": warnings,
        "level2_policy": {
            "available": False,
            "decision": "not_required_for_phase_1_5",
            "impact": "limits exact queue/fill-probability validation but does not block sentiment-window research",
        },
    }
    if include_fill_plan:
        result["recommended_fill_plan"] = _recommended_fill_plan(config, auto_backfillable)
    return result


def _expected_trading_days(config: DataHealthConfig) -> list[str]:
    start = _parse_day(config.start_date)
    end = _parse_day(config.end_date)
    if start is None or end is None:
        return []
    days = _days_from_market_csv(config.market_root / "d", start, end)
    if days:
        return days
    result: list[str] = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            result.append(f"{current:%Y-%m-%d}")
        current += timedelta(days=1)
    return result


def _audit_daily_market(config: DataHealthConfig, expected_days: list[str]) -> dict[str, Any]:
    daily_root = config.market_root / "d"
    counts = {day: 0 for day in expected_days}
    if daily_root.exists():
        for path in daily_root.glob("*.csv"):
            for day in _valid_days_in_daily_csv(path):
                if day in counts:
                    counts[day] += 1
    missing = [day for day in expected_days if counts.get(day, 0) <= 0]
    low_coverage = [day for day in expected_days if 0 < counts.get(day, 0) < config.min_daily_valid_codes]
    return {
        "root": str(daily_root),
        "exists": daily_root.exists(),
        "expected_days_count": len(expected_days),
        "covered_days_count": len([day for day in expected_days if counts.get(day, 0) >= config.min_daily_valid_codes]),
        "missing_days": missing,
        "low_coverage_days": low_coverage,
        "valid_code_counts": counts,
        "auto_backfillable": bool(missing or low_coverage),
        "backfill_tool": "Qeyes main.py rk / multi_server_data_fetcher.py --type k",
    }


def _audit_real_limit_pool(config: DataHealthConfig, expected_days: list[str]) -> dict[str, Any]:
    root = config.data_root / "qtfw" / "sidecar" / "real" / "limit_pool"
    existing = _date_stems(root, suffix=".csv")
    missing = [day for day in expected_days if day.replace("-", "") not in existing and day not in existing]
    rows_by_day: dict[str, int] = {}
    if root.exists():
        for day in expected_days:
            path = root / f"{day.replace('-', '')}.csv"
            if not path.exists():
                path = root / f"{day}.csv"
            rows_by_day[day] = max(0, _line_count(path) - 1) if path.exists() else 0
    return {
        "root": str(root),
        "exists": root.exists(),
        "covered_days_count": len(expected_days) - len(missing),
        "missing_days": missing,
        "rows_by_day": rows_by_day,
        "auto_backfillable": bool(missing),
        "backfill_tool": "qtfw.data.real_sidecar via AkShare/Eastmoney",
        "quality": "real_limit_pool" if not missing and expected_days else "partial_real_limit_pool",
    }


def _audit_qeyes_review(config: DataHealthConfig, expected_days: list[str]) -> dict[str, Any]:
    root = config.data_root / "qeyes" / "outputs" / "review"
    existing = {path.name for path in root.iterdir() if path.is_dir()} if root.exists() else set()
    missing = [day for day in expected_days if day not in existing and day.replace("-", "") not in existing]
    return {
        "root": str(root),
        "exists": root.exists(),
        "covered_days_count": len(expected_days) - len(missing),
        "missing_days": missing,
        "auto_backfillable": bool(missing),
        "backfill_tool": "Qeyes review_collector_cli.py",
        "quality": "review_after_close_or_reconstructed",
    }


def _audit_candidate_ticks(config: DataHealthConfig, expected_days: list[str]) -> dict[str, Any]:
    root = config.data_root / "qtfw" / "sidecar" / "ticks"
    existing = {path.name for path in root.iterdir() if path.is_dir()} if root.exists() else set()
    missing = [day for day in expected_days if day.replace("-", "") not in existing]
    return {
        "root": str(root),
        "exists": root.exists(),
        "covered_days_count": len(expected_days) - len(missing),
        "missing_days": missing,
        "auto_backfillable": bool(missing),
        "backfill_tool": "qtfw.data.completion candidate tick sidecar",
        "scope": "candidate_only",
    }


def _audit_reports(config: DataHealthConfig, expected_days: list[str]) -> dict[str, Any]:
    dates = set()
    for base in ("daily", "intraday", "backfill/second_wave"):
        root = config.reports_root / base
        if not root.exists():
            continue
        for path in root.rglob("*"):
            for part in path.parts:
                if _parse_day(part):
                    dates.add(str(_parse_day(part)))
    missing = [day for day in expected_days if day not in dates]
    return {
        "root": str(config.reports_root),
        "exists": config.reports_root.exists(),
        "source_days_count": len([day for day in expected_days if day in dates]),
        "missing_days": missing,
        "auto_backfillable": bool(missing),
        "backfill_tool": "themeflow second_wave historical backfill",
        "quality": "native_or_historical_backfill_proxy",
    }


def _unavailable_data() -> list[dict[str, Any]]:
    return [
        {
            "name": "historical_level2_order_book",
            "label": "历史 Level-2 / 封单队列 / 逐档盘口",
            "available": False,
            "auto_backfillable": False,
            "blocks_phase_1_5": False,
            "impact": "cannot validate exact queue position, depth changes, order cancellation pressure, or fill probability",
            "fallback": "use real limit_pool first/last seal time, explode count, seal amount, candidate ticks, and outcome replay",
        },
        {
            "name": "fixed_intraday_quote_snapshots",
            "label": "历史固定时间点全市场 quote 快照",
            "available": False,
            "auto_backfillable": False,
            "blocks_phase_1_5": False,
            "impact": "intraday state can only be approximated from tick/minute/review data when snapshots were not saved",
            "fallback": "candidate tick sidecar and reconstructed review fields",
        },
        {
            "name": "strict_pit_news_labels",
            "label": "严格 PIT 新闻/催化人工标签",
            "available": False,
            "auto_backfillable": False,
            "blocks_phase_1_5": False,
            "impact": "historical catalyst quality must be marked proxy unless source timestamps are verified",
            "fallback": "info/signals and Telegram reports with proxy/reconstructed quality tags",
        },
    ]


def _auto_backfillable(
    daily: dict[str, Any],
    limit_pool: dict[str, Any],
    qeyes_review: dict[str, Any],
    candidate_ticks: dict[str, Any],
    reports: dict[str, Any],
) -> list[str]:
    result = []
    if daily.get("auto_backfillable"):
        result.append("daily_market")
    if limit_pool.get("auto_backfillable"):
        result.append("real_limit_pool")
    if qeyes_review.get("auto_backfillable"):
        result.append("qeyes_review")
    if candidate_ticks.get("auto_backfillable"):
        result.append("candidate_ticks")
    if reports.get("auto_backfillable"):
        result.append("historical_second_wave_sources")
    return result


def _blockers(daily: dict[str, Any], reports: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    if not daily.get("exists"):
        blockers.append("daily_market_root_missing")
    if not reports.get("exists"):
        blockers.append("reports_root_missing")
    return blockers


def _warnings(*sections: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    for section in sections:
        if section.get("missing_days"):
            warnings.append(f"{_section_name(section)}_missing_days")
        if section.get("low_coverage_days"):
            warnings.append(f"{_section_name(section)}_low_coverage")
    warnings.append("historical_level2_unavailable_non_blocking")
    return sorted(set(warnings))


def _section_name(section: dict[str, Any]) -> str:
    root = str(section.get("root") or "").replace("\\", "/")
    if "/market/d" in root:
        return "daily_market"
    if "/limit_pool" in root:
        return "real_limit_pool"
    if "/outputs/review" in root:
        return "qeyes_review"
    if "/sidecar/ticks" in root:
        return "candidate_ticks"
    return "second_wave_sources"


def _recommended_fill_plan(config: DataHealthConfig, auto_backfillable: list[str]) -> list[dict[str, Any]]:
    plan: list[dict[str, Any]] = []
    if "daily_market" in auto_backfillable:
        plan.append({"name": "daily_market", "command": _qeyes_daily_command(config), "enabled": config.fill_daily})
    if "real_limit_pool" in auto_backfillable:
        plan.append({"name": "real_limit_pool", "command": _real_limit_pool_command(config), "enabled": config.fill_real_limit_pool})
    if "qeyes_review" in auto_backfillable:
        plan.append({"name": "qeyes_review", "command": _qeyes_review_command(config), "enabled": config.fill_review})
    if "candidate_ticks" in auto_backfillable:
        plan.append({"name": "candidate_ticks", "command": _candidate_ticks_command(config), "enabled": config.fill_candidate_ticks})
    return plan


def _run_fill_actions(config: DataHealthConfig, audit: dict[str, Any]) -> list[DataFillAction]:
    actions: list[DataFillAction] = []
    for item in audit.get("recommended_fill_plan") or []:
        name = str(item.get("name") or "")
        command = [str(part) for part in item.get("command") or []]
        if not item.get("enabled"):
            actions.append(DataFillAction(name=name, status="skipped", command=command, reason="disabled_by_flag"))
            continue
        if not command:
            actions.append(DataFillAction(name=name, status="skipped", reason="command_unavailable"))
            continue
        result = _run_command(config, command, cwd=_command_cwd(config, name))
        returncode = int(result.get("returncode")) if result.get("returncode") is not None else 1
        actions.append(DataFillAction(
            name=name,
            status="completed" if returncode == 0 else "failed",
            command=command,
            output=str(result.get("output") or "")[-4000:],
            returncode=returncode,
        ))
    return actions


def _run_command(config: DataHealthConfig, command: list[str], cwd: Path | None) -> dict[str, Any]:
    if config.command_runner:
        return config.command_runner(command, cwd)
    completed = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60 * 30,
    )
    return {
        "returncode": completed.returncode,
        "output": (completed.stdout or "") + (completed.stderr or ""),
    }


def _command_cwd(config: DataHealthConfig, name: str) -> Path | None:
    if name in {"daily_market", "qeyes_review"}:
        return config.qeyes_root
    if name in {"real_limit_pool", "candidate_ticks"}:
        return config.trade_root
    return None


def _qeyes_daily_command(config: DataHealthConfig) -> list[str]:
    return [config.python_executable, str(config.qeyes_root / "main.py"), "rk", "300"]


def _real_limit_pool_command(config: DataHealthConfig) -> list[str]:
    return [
        config.python_executable,
        "-m",
        "qtfw.data.real_sidecar",
        "--data-root",
        str(config.data_root),
        "--start",
        config.start_date,
        "--end",
        config.end_date,
        "--max-convertibles",
        "0",
    ]


def _qeyes_review_command(config: DataHealthConfig) -> list[str]:
    return [
        config.python_executable,
        str(config.qeyes_root / "review_collector_cli.py"),
        "--config",
        str(config.qeyes_root / "review_collector_config.yaml"),
        "--date",
        config.end_date,
    ]


def _candidate_ticks_command(config: DataHealthConfig) -> list[str]:
    return [
        config.python_executable,
        "-m",
        "qtfw.data.completion",
        "--data-root",
        str(config.data_root),
        "--start",
        config.start_date,
        "--end",
        config.end_date,
    ]


def _days_from_market_csv(daily_root: Path, start: date, end: date) -> list[str]:
    days: set[str] = set()
    if not daily_root.exists():
        return []
    for path in daily_root.glob("*.csv"):
        for day in _valid_days_in_daily_csv(path):
            parsed = _parse_day(day)
            if parsed and start <= parsed <= end:
                days.add(day)
    return sorted(days)


def _valid_days_in_daily_csv(path: Path) -> list[str]:
    days: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    except OSError:
        return []
    if not text:
        return []
    header = [part.strip().lower() for part in text[0].split(",")]
    date_index = header.index("datetime") if "datetime" in header else 0
    close_index = header.index("close") if "close" in header else -1
    for line in text[1:]:
        parts = line.split(",")
        if len(parts) <= date_index:
            continue
        day = parts[date_index][:10]
        if _parse_day(day) is None:
            continue
        if close_index >= 0 and len(parts) > close_index:
            try:
                if float(parts[close_index]) <= 0:
                    continue
            except ValueError:
                continue
        days.append(day)
    return days


def _date_stems(root: Path, suffix: str = "") -> set[str]:
    if not root.exists():
        return set()
    result: set[str] = set()
    for path in root.iterdir():
        if suffix and path.suffix.lower() != suffix.lower():
            continue
        result.add(path.stem)
    return result


def _line_count(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8-sig", errors="ignore") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return 0


def _parse_day(value: object) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text[:8], fmt).date()
        except ValueError:
            continue
    return None
