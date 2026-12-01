from __future__ import annotations

from typing import Any

MAX_REPORT_SIGNALS = 20
MAX_REPORT_POOL_CODES = 20
MAX_REPORT_BLOCKED_THEMES = 20
MAX_MESSAGE_ITEMS = 10


def render_daily_report(payload: dict[str, Any]) -> str:
    attention = payload.get("market_attention") or {}
    benchmark = payload.get("benchmark_status") or {}
    signals = payload.get("signals") or []
    discovery = payload.get("theme_discovery") or {}
    reminders = [
        item for item in payload.get("signal_candidates") or []
        if isinstance(item, dict) and item.get("candidate_type") == "theme_discovery" and item.get("priority") in {"P2", "P4"}
    ]
    event_memory = payload.get("event_memory") or {}
    news_fetch = payload.get("news_fetch") or {}
    blocked = _format_limited_list(attention.get("blocked_themes") or [], MAX_REPORT_BLOCKED_THEMES)
    lines = [
        f"# ThemeFlow {payload.get('phase', '')}".rstrip(),
        "",
        "## Market Attention",
        "",
        f"- State: {attention.get('market_attention_state', '')}",
        f"- Leading: {', '.join(attention.get('leading_themes') or []) or '-'}",
        f"- Blocked: {blocked}",
        "",
        "## Benchmark",
        "",
        f"- Code: {benchmark.get('code', '-')}",
        f"- OK: {benchmark.get('ok', '-')}",
        f"- Latest: {benchmark.get('latest_daily_date', '-')}",
        f"- Expected Latest: {benchmark.get('expected_latest_date', '-')}",
        f"- Reasons: {', '.join(benchmark.get('reasons') or []) or '-'}",
        "",
        "## Event And Discovery Health",
        "",
        f"- Event Memory: {int(event_memory.get('visible_events_count') or 0)}",
        f"- Latest Event: {event_memory.get('latest_event_at', '-') or '-'}",
        f"- News Fetch: {news_fetch.get('status', '-') or '-'}",
        f"- New Themes: {len(discovery.get('new_theme_candidates') or [])}",
        f"- Second Waves: {len(discovery.get('second_wave_candidates') or [])}",
        "",
        "## Theme Discovery",
        "",
    ]
    if reminders:
        lines.append(f"- Reminders shown: {min(len(reminders), MAX_REPORT_SIGNALS)}/{len(reminders)}")
        lines.append("")
        for reminder in reminders[:MAX_REPORT_SIGNALS]:
            title = reminder.get("display_name") or reminder.get("theme_name") or reminder.get("theme_id", "")
            lines.extend([
                f"### {reminder.get('priority', '')} {reminder.get('signal_type', 'WATCH')} {title}".rstrip(),
                "",
                f"- Wave: {reminder.get('wave_type', '-')}",
                f"- Driver: {reminder.get('driver_type', '-')}",
                f"- Why Now: {reminder.get('why_now') or reminder.get('reason') or '-'}",
                f"- Capital Persistence: {int(reminder.get('capital_persistence_days') or 0)} trading days",
                f"- News Coverage Gap: {bool(reminder.get('news_coverage_gap'))}",
                "",
            ])
    else:
        lines.extend(["- No P2/P4 discovery reminders.", ""])
    lines.extend(["## Signals", ""])
    if not signals:
        lines.append("- No P0/P1/P2 signals.")
        return "\n".join(lines) + "\n"
    lines.extend([
        f"- Signals shown: {min(len(signals), MAX_REPORT_SIGNALS)}/{len(signals)}",
        "",
    ])
    for signal in signals[:MAX_REPORT_SIGNALS]:
        failure = "; ".join(signal.get("failure_condition") or [])
        leaders = _format_limited_list(signal.get("leader_pool") or [], MAX_REPORT_POOL_CODES)
        sector_pool = _format_limited_list(signal.get("sector_equal_pool") or [], MAX_REPORT_POOL_CODES)
        title = signal.get("display_name") or signal.get("theme_name") or signal.get("theme_id", "")
        score_line = _score_line(signal)
        lines.extend([
            f"### {signal.get('priority', '')} {signal.get('signal_type', '')} {title}".rstrip(),
            "",
            score_line,
            f"- Leaders: {leaders or '-'}",
            f"- Sector Pool: {sector_pool or '-'}",
            f"- Why Now: {signal.get('why_now', '')}",
            f"- Failure: {failure or '-'}",
            "",
        ])
    return "\n".join(lines)


def render_signal_message(signal: dict[str, Any], market_attention: dict[str, Any]) -> str:
    leaders = _format_limited_list(signal.get("leader_pool") or [], 5)
    failure = "; ".join(signal.get("failure_condition") or []) or "-"
    leading = _format_limited_list(market_attention.get("leading_themes") or [], MAX_MESSAGE_ITEMS)
    blocked = _format_limited_list(market_attention.get("blocked_themes") or [], MAX_MESSAGE_ITEMS)
    title = signal.get("display_name") or signal.get("theme_name") or signal.get("theme_id", "")
    return "\n".join([
        f"{signal.get('priority', '')} {signal.get('signal_type', '')} {title}".strip(),
        _score_line(signal).removeprefix("- "),
        f"leaders: {leaders}",
        f"why_now: {signal.get('why_now', '')}",
        f"failure: {failure}",
        f"attention: leading={leading}; blocked={blocked}",
    ])


def _format_limited_list(values: list[Any], limit: int) -> str:
    if not values:
        return "-"
    items = [str(value) for value in values[:limit]]
    suffix = f" ({len(values)} total, showing first {limit})" if len(values) > limit else ""
    return ", ".join(items) + suffix


def _score_line(signal: dict[str, Any]) -> str:
    return (
        "- Score: "
        f"rank={_num(signal.get('ranking_score'))}, "
        f"effective={_num(signal.get('effective_score'))}, "
        f"confidence={_num(signal.get('confidence'))}, "
        f"hit_rate={_num(signal.get('historical_hit_rate'))}"
    )


def _num(value: Any) -> str:
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return "0.0000"

def render_opportunity_markdown(report: dict[str, Any]) -> str:
    """Render an opportunity report through the shared report namespace."""
    from themeflow.opportunity.report import render_opportunity_report

    return render_opportunity_report(report)
