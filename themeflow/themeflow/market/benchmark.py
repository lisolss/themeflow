from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from themeflow.market.qeyes_reader import QeyesReader
from themeflow.market.quality import MarketDataManifest

DEFAULT_BENCHMARK_CANDIDATES = ("399300", "399001", "399006", "000001", "000905")
DEFAULT_MIN_ROWS = 2


def benchmark_candidates_from_config(config: dict[str, Any]) -> list[str]:
    benchmark = config.get("benchmark") or {}
    if isinstance(benchmark, str):
        return _unique_codes([benchmark])
    if not isinstance(benchmark, dict):
        return list(DEFAULT_BENCHMARK_CANDIDATES)
    candidates = benchmark.get("candidates")
    if candidates:
        return _unique_codes(candidates)
    raw: list[Any] = []
    for key in ("primary", "primary_code", "code"):
        if benchmark.get(key):
            raw.append(benchmark[key])
            break
    raw.extend(benchmark.get("fallbacks") or benchmark.get("fallback_codes") or [])
    return _unique_codes(raw) or list(DEFAULT_BENCHMARK_CANDIDATES)


def benchmark_min_rows_from_config(config: dict[str, Any]) -> int:
    benchmark = config.get("benchmark") or {}
    if not isinstance(benchmark, dict):
        return DEFAULT_MIN_ROWS
    try:
        return max(1, int(benchmark.get("min_rows") or DEFAULT_MIN_ROWS))
    except (TypeError, ValueError):
        return DEFAULT_MIN_ROWS


def resolve_benchmark_status(market_root: Path | str, candidates: Iterable[str], min_rows: int = DEFAULT_MIN_ROWS) -> dict[str, Any]:
    codes = _unique_codes(candidates) or list(DEFAULT_BENCHMARK_CANDIDATES)
    statuses = [benchmark_status_from_market_root(market_root, code, min_rows=min_rows) for code in codes]
    for index, status in enumerate(statuses):
        if status["ok"]:
            selected = dict(status)
            selected["selected_from"] = "primary" if index == 0 else "fallback"
            selected["candidate_statuses"] = statuses
            return selected
    if statuses:
        selected = dict(statuses[0])
        selected["selected_from"] = "none"
        selected["candidate_statuses"] = statuses
        return selected
    return {
        "code": "",
        "ok": False,
        "reasons": ["missing_benchmark_candidates"],
        "latest_daily_date": "",
        "expected_latest_date": "",
        "valid_daily_rows": 0,
        "invalid_date_rows": 0,
        "selected_from": "none",
        "candidate_statuses": [],
    }


def benchmark_status_from_market_root(market_root: Path | str, benchmark_code: str, min_rows: int = DEFAULT_MIN_ROWS) -> dict[str, Any]:
    root = Path(market_root)
    manifest = MarketDataManifest.from_market_root(root)
    reader = QeyesReader(root)
    code = _normalize_code(benchmark_code)
    asset = manifest.asset(code)
    rows = reader.daily_bars(code)
    latest = rows[-1]["date"] if rows else ""
    reasons: list[str] = []
    if len(rows) < min_rows:
        reasons.append("insufficient_history")
    if not latest:
        reasons.append("missing_daily_bars")
    elif manifest.expected_latest_date and latest < manifest.expected_latest_date:
        reasons.append("stale")
    return {
        "code": code,
        "ok": not reasons,
        "reasons": reasons,
        "latest_daily_date": latest,
        "expected_latest_date": manifest.expected_latest_date,
        "valid_daily_rows": len(rows),
        "invalid_date_rows": asset.invalid_date_rows,
    }


def _unique_codes(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        code = _normalize_code(value)
        if not code or code in seen:
            continue
        seen.add(code)
        result.append(code)
    return result


def _normalize_code(value: object) -> str:
    raw = str(value or "").strip().split(".")[0]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return ""
    return digits.zfill(6)[:6] if len(digits) <= 6 else digits[:6]
