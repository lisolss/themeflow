from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass

from themeflow.core.archive import append_jsonl, read_jsonl
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.outcome.collector import compute_signal_outcome

MIN_SECTOR_COVERAGE = 0.70
MIN_LEADER_COVERAGE = 0.60


def replay_outcomes_from_returns(signals_path: Path | str, returns_by_code: dict[str, float], output_path: Path | str) -> int:
    count = 0
    for signal in read_jsonl(signals_path):
        sector_pool = signal.get("sector_equal_pool") or []
        leader_pool = signal.get("leader_pool") or []
        sector_returns = [float(returns_by_code.get(code, 0.0)) for code in sector_pool]
        leader_returns = [float(returns_by_code.get(code, 0.0)) for code in leader_pool]
        outcome = compute_signal_outcome(
            signal_id=str(signal.get("signal_id") or ""),
            theme_id=str(signal.get("theme_id") or ""),
            sector_returns=sector_returns,
            leader_returns=leader_returns,
            benchmark_return=float(returns_by_code.get("benchmark", 0.0)),
        )
        append_jsonl(output_path, outcome.to_dict())
        count += 1
    return count


def replay_outcomes_from_market(
    signals_path: Path | str,
    market_root: Path | str,
    output_path: Path | str,
    benchmark_code: str = "000001",
    horizon_days: int = 5,
    signals: list[dict] | None = None,
    bars_cache: dict[str, list[dict]] | None = None,
) -> int:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("", encoding="utf-8")
    reader = QeyesReader(market_root)
    cache = bars_cache if bars_cache is not None else {}

    def bars(code: str) -> list[dict]:
        if code not in cache:
            cache[code] = reader.daily_bars(code)
        return cache[code]

    count = 0
    source_signals = signals if signals is not None else read_jsonl(signals_path)
    for signal in source_signals:
        start_date = str(signal.get("triggered_at") or "")[:10]
        sector_results = [_forward_return(bars(str(code)), start_date, horizon_days) for code in signal.get("sector_equal_pool") or []]
        leader_results = [_forward_return(bars(str(code)), start_date, horizon_days) for code in signal.get("leader_pool") or []]
        benchmark_result = _forward_return(bars(benchmark_code), start_date, horizon_days)
        sector_complete = [item for item in sector_results if item.status == "complete"]
        leader_complete = [item for item in leader_results if item.status == "complete"]
        sector_coverage = _coverage(len(sector_complete), len(sector_results))
        leader_coverage = _coverage(len(leader_complete), len(leader_results))
        incomplete_pool_reasons = [item.reason for item in sector_results + leader_results if item.status != "complete"]
        blockers = []
        if benchmark_result.status != "complete":
            blockers.append(benchmark_result.reason)
        if sector_results and sector_coverage < MIN_SECTOR_COVERAGE:
            blockers.append("sector pool coverage below threshold")
        if leader_results and leader_coverage < MIN_LEADER_COVERAGE:
            blockers.append("leader pool coverage below threshold")
        if not sector_complete and not leader_complete:
            blockers.append("no tradable pool return")
        data_status = "complete" if not blockers else "insufficient_future_data"
        sector_returns = [item.value for item in sector_results if item.status == "complete"]
        leader_returns = [item.value for item in leader_results if item.status == "complete"]
        all_results = sector_results + leader_results + [benchmark_result]
        complete_results = [item for item in all_results if item.status == "complete"]
        entry_date = next((item.entry_date for item in complete_results if item.entry_date), "")
        exit_date = next((item.exit_date for item in complete_results if item.exit_date), "")
        failure_reason = _failure_reason(blockers, incomplete_pool_reasons, data_status)
        outcome = compute_signal_outcome(
            signal_id=str(signal.get("signal_id") or ""),
            theme_id=str(signal.get("theme_id") or ""),
            sector_returns=sector_returns,
            leader_returns=leader_returns,
            benchmark_return=benchmark_result.value if benchmark_result.status == "complete" else 0.0,
            horizon=f"T+{horizon_days}",
            data_status=data_status,
            failure_reason=failure_reason,
            entry_date=entry_date,
            exit_date=exit_date,
            sector_coverage=sector_coverage,
            leader_coverage=leader_coverage,
            sector_valid_count=len(sector_complete),
            sector_total_count=len(sector_results),
            leader_valid_count=len(leader_complete),
            leader_total_count=len(leader_results),
        )
        append_jsonl(output, outcome.to_dict())
        count += 1
    return count


@dataclass(slots=True)
class ForwardReturn:
    value: float
    status: str
    reason: str = ""
    entry_date: str = ""
    exit_date: str = ""


def _forward_return(rows: list[dict], start_date: str, horizon_days: int) -> ForwardReturn:
    if len(rows) < 2 or not start_date:
        return ForwardReturn(0.0, "insufficient_future_data", "future market data unavailable")
    start_index = _first_index_on_or_after(rows, start_date)
    if start_index is None:
        return ForwardReturn(0.0, "insufficient_future_data", "signal date not found in market data")
    end_index = start_index + max(horizon_days, 0)
    if end_index >= len(rows):
        entry_date = str(rows[start_index].get("date") or rows[start_index].get("datetime") or "")[:10]
        return ForwardReturn(0.0, "insufficient_future_data", "future market data unavailable", entry_date=entry_date)
    start_close = float(rows[start_index].get("close") or 0.0)
    end_close = float(rows[end_index].get("close") or 0.0)
    if start_close == 0:
        entry_date = str(rows[start_index].get("date") or rows[start_index].get("datetime") or "")[:10]
        exit_date = str(rows[end_index].get("date") or rows[end_index].get("datetime") or "")[:10]
        return ForwardReturn(0.0, "insufficient_future_data", "start close is zero", entry_date=entry_date, exit_date=exit_date)
    entry_date = str(rows[start_index].get("date") or rows[start_index].get("datetime") or "")[:10]
    exit_date = str(rows[end_index].get("date") or rows[end_index].get("datetime") or "")[:10]
    return ForwardReturn(end_close / start_close - 1.0, "complete", entry_date=entry_date, exit_date=exit_date)


def _first_index_on_or_after(rows: list[dict], start_date: str) -> int | None:
    for index, row in enumerate(rows):
        if str(row.get("date") or "") >= start_date:
            return index
    return None


def _coverage(valid_count: int, total_count: int) -> float:
    if total_count <= 0:
        return 1.0
    return valid_count / total_count


def _failure_reason(blockers: list[str], incomplete_pool_reasons: list[str], data_status: str) -> str:
    reasons = sorted({str(item) for item in blockers if str(item)})
    pool_reasons = sorted({str(item) for item in incomplete_pool_reasons if str(item)})
    if data_status == "complete" and pool_reasons:
        reasons.append("partial_pool_coverage: " + ", ".join(pool_reasons[:3]))
    elif pool_reasons:
        reasons.extend(pool_reasons[:3])
    return "; ".join(dict.fromkeys(reasons))
