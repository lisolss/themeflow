from __future__ import annotations

from uuid import uuid4

from themeflow.schemas import Outcome


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def compute_signal_outcome(
    signal_id: str,
    theme_id: str,
    sector_returns: list[float],
    leader_returns: list[float],
    benchmark_return: float,
    horizon: str = "T+5",
    data_status: str = "complete",
    failure_reason: str = "",
    entry_date: str = "",
    exit_date: str = "",
    sector_coverage: float = 1.0,
    leader_coverage: float = 1.0,
    sector_valid_count: int = 0,
    sector_total_count: int = 0,
    leader_valid_count: int = 0,
    leader_total_count: int = 0,
) -> Outcome:
    sector_equal = _avg(sector_returns)
    leader_equal = _avg(leader_returns)
    return Outcome(
        outcome_id=f"out_{uuid4().hex}",
        signal_id=signal_id,
        theme_id=theme_id,
        horizon=horizon,
        sector_equal_return=sector_equal,
        leader_equal_return=leader_equal,
        benchmark_return=benchmark_return,
        excess_return_sector=sector_equal - benchmark_return,
        excess_return_leader=leader_equal - benchmark_return,
        hit=(sector_equal > benchmark_return or leader_equal > benchmark_return) if data_status == "complete" else False,
        failure_reason=failure_reason,
        data_status=data_status,
        entry_date=entry_date,
        exit_date=exit_date,
        sector_coverage=sector_coverage,
        leader_coverage=leader_coverage,
        sector_valid_count=sector_valid_count or len(sector_returns),
        sector_total_count=sector_total_count or len(sector_returns),
        leader_valid_count=leader_valid_count or len(leader_returns),
        leader_total_count=leader_total_count or len(leader_returns),
    )
