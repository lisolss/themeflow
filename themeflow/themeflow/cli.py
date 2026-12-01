from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from themeflow.adaptive.engine import run_adaptive_backtest
from themeflow.adaptive.prepare import run_adaptive_backtest_auto
from themeflow.calibration.engine import calibrate_parameters
from themeflow.calibration.registry import apply_adaptive_profile, apply_parameter_version, propose_parameter_version
from themeflow.backtest.metrics import summarize_outcomes
from themeflow.backtest.replay import replay_outcomes_from_market
from themeflow.backfill.candidates import extract_theme_candidates
from themeflow.backfill.local import backfill_local_signals
from themeflow.backfill.report import build_historical_backfill_report, render_historical_backfill_markdown
from themeflow.backfill.telegram import fetch_telegram_history, probe_from_existing_json
from themeflow.core.archive import atomic_write_json, atomic_write_jsonl, read_jsonl
from themeflow.core.storage import SQLiteStore
from themeflow.evaluator.attention import build_attention_snapshot
from themeflow.evaluator.pipeline import EvaluationPipeline
from themeflow.evaluator.naming import subtheme_signature as build_subtheme_signature
from themeflow.evaluator.naming import theme_display_name
from themeflow.discovery.engine import ThemeDiscoveryEngine
from themeflow.discovery.events import EventMemoryStore, FastNewsFetchCoordinator
from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.human.control import HumanControlPlane
from themeflow.ingest.cold_start import cold_start_from_signals
from themeflow.ingest.data_quality import audit_all_sources, audit_signal_files, render_audit_markdown
from themeflow.ingest.full_import import cold_start_all
from themeflow.llm.config_loader import load_llm_router
from themeflow.market.benchmark import benchmark_candidates_from_config, benchmark_min_rows_from_config, resolve_benchmark_status
from themeflow.market.capital_snapshot import write_capital_snapshot
from themeflow.market.quote_pool import build_quote_code_plan, normalize_security_code
from themeflow.market.tdx_live import PYTDX_QUOTE_BATCH_SIZE, TdxLive
from themeflow.market.tdx_server_pool import refresh_server_pool
from themeflow.market.qeyes_reader import QeyesReader
from themeflow.market.sector_map import SectorMap
from themeflow.notify.telegram_bot import TelegramBot
from themeflow.report.render import render_daily_report, render_signal_message
from themeflow.second_wave.engine import run_second_wave_backtest
from themeflow.second_wave.materialized import SecondWaveMaterializer
from themeflow.second_wave.data_health import audit_shadow_data_readiness
from themeflow.second_wave.decision import load_active_second_wave_params
from themeflow.second_wave.sentiment_shadow import run_sentiment_shadow_backtest
from themeflow.state.store import ThemeStateStore
from themeflow.system.doctor import run_doctor, run_opportunity_doctor
from themeflow.opportunity.playbook import load_playbook, validate_playbook
from themeflow.opportunity.playbook_gate import validate_draft_payload
from themeflow.opportunity.playbook_generator import DraftGenerationError, generate_playbook_draft
from themeflow.opportunity.playbook_versions import PlaybookVersionStore, PublishError
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.telegram_tracker import LLMObservationAnalyzer, TelegramIndustryTracker
from themeflow.market.universe import MarketUniverse


def cmd_audit(args: argparse.Namespace) -> int:
    report = audit_signal_files(Path(args.signals_root), args.start, args.end, tiny_threshold=args.tiny_threshold)
    atomic_write_json(Path(args.output), report.to_dict())
    print(json.dumps(report.to_dict(), ensure_ascii=False))
    return 0


def cmd_audit_all(args: argparse.Namespace) -> int:
    report = audit_all_sources(
        Path(args.signals_root),
        Path(args.raw_root) if args.raw_root else None,
        Path(args.telegram_path) if args.telegram_path else None,
        Path(args.rss_root) if args.rss_root else None,
        args.start,
        args.end,
        tiny_threshold=args.tiny_threshold,
    )
    atomic_write_json(Path(args.output), report)
    if args.report_md:
        Path(args.report_md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_md).write_text(render_audit_markdown(report), encoding="utf-8")
    if args.regenerate_plan:
        atomic_write_json(Path(args.regenerate_plan), report["regenerate_plan"])
    print(json.dumps({"output": args.output, "action_count": report["regenerate_plan"]["action_count"]}, ensure_ascii=False))
    return 0


def cmd_market_verify(args: argparse.Namespace) -> int:
    root = Path(args.market_root)
    rows = QeyesReader(root).daily_bars(args.code)
    smap = SectorMap.from_market_root(root)
    payload = {"code": args.code, "valid_daily_rows": len(rows), "industry": smap.industry_of(args.code), "concepts": smap.concepts_of(args.code)}
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_capital_snapshot(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    market_root = _market_root_from_args(args, config)
    plan = _quote_code_plan_from_args(args, market_root)
    codes = plan["codes"]
    if not getattr(args, "codes", None) and not getattr(args, "codes_file", None):
        benchmark_codes = benchmark_candidates_from_config(config)
        codes = _unique_codes([*benchmark_codes, *codes])
        plan["benchmark_codes"] = benchmark_codes
    result = write_capital_snapshot(
        codes,
        Path(args.output),
        live=TdxLive(provider=args.quote_provider),
        batch_size=args.batch_size,
        max_workers=args.max_workers,
    )
    result["code_plan"] = plan
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_tdx_server_refresh(args: argparse.Namespace) -> int:
    result = refresh_server_pool(
        mode=args.mode,
        state_path=Path(args.state_path) if args.state_path else None,
        history_path=Path(args.history_path) if args.history_path else None,
        active_limit=args.active_limit,
        max_workers=args.max_workers or None,
        timeout_seconds=args.timeout_seconds,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_quote_codes(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    market_root = _market_root_from_args(args, config)
    plan = _quote_code_plan_from_args(args, market_root)
    atomic_write_json(Path(args.output), plan)
    print(json.dumps({"codes_count": plan["codes_count"], "output": args.output}, ensure_ascii=False))
    return 0


def cmd_cold_start(args: argparse.Namespace) -> int:
    summary = cold_start_from_signals(Path(args.signals_root))
    atomic_write_json(Path(args.output), summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in {"themes", "storylines", "actionable_storylines"}}, ensure_ascii=False))
    return 0


def cmd_cold_start_all(args: argparse.Namespace) -> int:
    summary = cold_start_all(
        Path(args.signals_root),
        Path(args.raw_root) if args.raw_root else None,
        Path(args.telegram_path) if args.telegram_path else None,
        Path(args.rss_root) if args.rss_root else None,
        Path(args.market_root) if args.market_root else None,
    )
    atomic_write_json(Path(args.output), summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in {"themes", "storylines", "actionable_storylines", "source_breakdown"}}, ensure_ascii=False))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    market_root = _market_root_from_args(args, config)
    second_wave_params, second_wave_profile_source = _active_second_wave_profile_from_config(config)
    benchmark_candidates = _benchmark_candidates_from_args(args, config)
    benchmark_min_rows = benchmark_min_rows_from_config(config)
    if args.input_summary:
        summary = json.loads(Path(args.input_summary).read_text(encoding="utf-8-sig"))
        intraday_quotes = _load_intraday_quotes(args.intraday_quotes_json)
        state_store = ThemeStateStore(Path(args.state_root)) if args.state_root else None
        persisted_state = state_store.load_current() if state_store else {}
        info_root = _info_root_from_args(args, config)
        project_root = Path(config.get("project_root") or Path.cwd())
        evaluation_as_of = _intraday_quotes_timestamp(args.intraday_quotes_json) or next(
            (summary.get(key) for key in ("as_of", "timestamp", "generated_at", "evaluated_at") if summary.get(key)),
            None,
        )
        event_memory_store = None
        event_memory_summary = None
        if market_root and info_root:
            event_config = config.get("event_memory") if isinstance(config.get("event_memory"), dict) else {}
            event_memory_store = EventMemoryStore(
                project_root / "data" / "event_memory",
                info_root,
                market_root,
                benchmark_codes=benchmark_candidates,
                retention_trading_days=int(event_config.get("retention_trading_days") or 10),
            )
            event_memory_summary = event_memory_store.sync(evaluation_as_of)
        themes, evidence_by_theme = themes_and_evidence_from_summary(
            summary,
            market_root=market_root,
            benchmark_code=benchmark_candidates[0],
            benchmark_candidates=benchmark_candidates,
            benchmark_min_rows=benchmark_min_rows,
            intraday_quotes=intraday_quotes,
            info_root=info_root,
            effectiveness_history_path=_effectiveness_history_from_args(args, config),
            second_wave_params=second_wave_params,
            persisted_state=persisted_state,
            event_memory_store=event_memory_store,
            evaluation_as_of=evaluation_as_of,
        )
        state_store_summary = None
        if state_store:
            by_name = {str(row.get("name") or "") for row in persisted_state.values() if isinstance(row, dict) and row.get("name")}
            applied = sum(1 for theme in themes if theme.theme_id in persisted_state or theme.name in by_name)
            state_store_summary = {"state_root": args.state_root, "applied_themes_count": applied}
        attention = build_attention_snapshot(themes, evidence_by_theme)
        discovery_as_of = None
        if evaluation_as_of:
            try:
                discovery_as_of = datetime.fromisoformat(str(evaluation_as_of).replace("Z", "+00:00"))
            except ValueError:
                discovery_as_of = None
        news_fetch = FastNewsFetchCoordinator(project_root, config).maybe_fetch(
            _fast_news_triggered(attention.to_dict(), config),
            discovery_as_of,
        )
        if event_memory_store and news_fetch.get("status") == "ok" and int(news_fetch.get("added_count") or 0) > 0:
            event_memory_summary = event_memory_store.sync(evaluation_as_of)
            themes, evidence_by_theme = themes_and_evidence_from_summary(
                summary,
                market_root=market_root,
                benchmark_code=benchmark_candidates[0],
                benchmark_candidates=benchmark_candidates,
                benchmark_min_rows=benchmark_min_rows,
                intraday_quotes=intraday_quotes,
                info_root=info_root,
                effectiveness_history_path=_effectiveness_history_from_args(args, config),
                second_wave_params=second_wave_params,
                persisted_state=persisted_state,
                event_memory_store=event_memory_store,
                evaluation_as_of=evaluation_as_of,
            )
            attention = build_attention_snapshot(themes, evidence_by_theme)
        theme_discovery = ThemeDiscoveryEngine(
            project_root / "data" / "theme_discovery",
            config=config,
        ).evaluate(themes, evidence_by_theme, attention.to_dict(), discovery_as_of)
        formal_themes = [theme for theme in themes if not theme.theme_id.startswith("event_theme_")]
        formal_theme_ids = {theme.theme_id for theme in formal_themes}
        formal_evidence = {theme_id: rows for theme_id, rows in evidence_by_theme.items() if theme_id in formal_theme_ids}
        result = EvaluationPipeline(
            second_wave_params=second_wave_params,
            second_wave_profile_source=second_wave_profile_source,
        ).evaluate(formal_themes, formal_evidence, attention.to_dict())
        if args.state_root:
            persisted = ThemeStateStore(Path(args.state_root)).record_evaluation(
                formal_themes,
                result.transitions,
                result.signals,
                args.phase,
                attention.to_dict(),
            )
            state_store_summary = {**(state_store_summary or {}), **persisted}
        theme_meta = {
            theme.theme_id: {
                "theme_name": theme.name,
                "display_name": theme_display_name(theme.name, theme.industries, theme.concepts, theme.keywords),
                "concepts": list(theme.concepts),
                "industries": list(theme.industries),
                "subtheme_signature": _theme_subtheme_signature(theme),
            }
            for theme in themes
        }
        signals = [_signal_payload(signal.to_dict(), theme_meta) for signal in result.signals]
        discovery_reminders = _discovery_reminders(theme_discovery, theme_meta)
        signal_candidates = list(result.signal_candidates) + discovery_reminders
        signal_diagnostics = {
            **result.signal_diagnostics,
            "discovery_reminders_count": len(discovery_reminders),
        }
        payload = {
            "phase": args.phase,
            "status": "evaluated",
            "market_attention": attention.to_dict(),
            "transitions": [t.to_dict() for t in result.transitions],
            "signals": signals,
            "signal_candidates": signal_candidates,
            "signal_diagnostics": signal_diagnostics,
            "theme_diagnostics": result.theme_diagnostics,
            "theme_discovery": theme_discovery,
            "news_fetch": news_fetch,
        }
        if state_store_summary:
            payload["state_store"] = state_store_summary
        if event_memory_summary:
            payload["event_memory"] = event_memory_summary
        if market_root:
            payload["benchmark_status"] = resolve_benchmark_status(market_root, benchmark_candidates, min_rows=benchmark_min_rows)
    else:
        payload = {"phase": args.phase, "status": "dry_run", "signals": [], "notes": ["evaluation pipeline scaffold is ready"]}
    atomic_write_json(Path(args.output), payload)
    if args.report_md:
        Path(args.report_md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_md).write_text(render_daily_report(payload), encoding="utf-8")
    if args.telegram_dry_run_output:
        _write_telegram_dry_run(Path(args.telegram_dry_run_output), payload)
    if args.signals_jsonl:
        _write_signals_jsonl(Path(args.signals_jsonl), payload)
    print(json.dumps(_evaluation_cli_summary(payload, args.output), ensure_ascii=False))
    return 0


def _write_telegram_dry_run(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bot = TelegramBot(bot_token="dry-run", chat_id="dry-run", dry_run=True)
    attention = payload.get("market_attention") or {}
    rows = []
    for signal in payload.get("signals") or []:
        if signal.get("priority") not in {"P0", "P1", "P2"}:
            continue
        rows.append(bot.send(render_signal_message(signal, attention)))
        if len(rows) >= 20:
            break
    if len(rows) < 20:
        for reminder in payload.get("signal_candidates") or []:
            if not isinstance(reminder, dict) or reminder.get("candidate_type") != "theme_discovery":
                continue
            if reminder.get("priority") not in {"P2", "P4"}:
                continue
            rows.append(bot.send(render_signal_message(reminder, attention)))
            if len(rows) >= 20:
                break
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _write_signals_jsonl(path: Path, payload: dict) -> None:
    atomic_write_jsonl(path, payload.get("signals") or [])


def _signal_payload(signal: dict, theme_meta: dict[str, dict]) -> dict:
    payload = dict(signal)
    meta = theme_meta.get(str(signal.get("theme_id") or ""), {})
    payload["theme_name"] = meta.get("theme_name", "")
    payload["display_name"] = payload.get("display_name") or meta.get("display_name", "")
    payload["concepts"] = list(meta.get("concepts") or [])
    payload["industries"] = list(meta.get("industries") or [])
    payload["subtheme_signature"] = meta.get("subtheme_signature", "generic")
    return payload


def _theme_subtheme_signature(theme) -> str:
    return build_subtheme_signature(theme.name, theme.industries, theme.concepts)


def _unique_sorted(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return sorted(result)


def _evaluation_cli_summary(payload: dict, output: str) -> dict:
    attention = payload.get("market_attention") or {}
    benchmark = payload.get("benchmark_status") or {}
    return {
        "phase": payload.get("phase"),
        "status": payload.get("status"),
        "signals_count": len(payload.get("signals") or []),
        "candidate_signals_count": (payload.get("signal_diagnostics") or {}).get("candidate_signals_count", 0),
        "deduped_signals_count": (payload.get("signal_diagnostics") or {}).get("deduped_signals_count", 0),
        "transitions_count": len(payload.get("transitions") or []),
        "attention_state": attention.get("market_attention_state", ""),
        "leading_themes": (attention.get("leading_themes") or [])[:10],
        "blocked_themes_count": len(attention.get("blocked_themes") or []),
        "benchmark_code": benchmark.get("code", ""),
        "benchmark_ok": benchmark.get("ok", None),
        "output": output,
    }


def cmd_backtest(args: argparse.Namespace) -> int:
    rows = read_jsonl(Path(args.outcomes))
    summary = summarize_outcomes(rows)
    atomic_write_json(Path(args.output), summary)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def cmd_adaptive_backtest(args: argparse.Namespace) -> int:
    grid = json.loads(Path(args.grid).read_text(encoding="utf-8-sig")) if args.grid else None
    current_parameters = json.loads(Path(args.current_params).read_text(encoding="utf-8-sig")) if args.current_params else None
    windows = tuple(int(item.strip()) for item in str(args.windows).split(",") if item.strip())
    result = run_adaptive_backtest(
        Path(args.samples),
        Path(args.output_dir),
        grid=grid,
        current_parameters=current_parameters,
        windows=windows or (20, 10, 5),
    )
    print(json.dumps({key: value for key, value in result.items() if key != "profiles"}, ensure_ascii=False))
    return 0


def cmd_adaptive_backtest_auto(args: argparse.Namespace) -> int:
    grid = json.loads(Path(args.grid).read_text(encoding="utf-8-sig")) if args.grid else None
    current_parameters = json.loads(Path(args.current_params).read_text(encoding="utf-8-sig")) if args.current_params else None
    windows = tuple(int(item.strip()) for item in str(args.windows).split(",") if item.strip())
    result = run_adaptive_backtest_auto(
        Path(args.project_root),
        Path(args.config),
        horizon_days=args.horizon_days,
        grid=grid,
        current_parameters=current_parameters,
        windows=windows or (20, 10, 5),
    )
    print(json.dumps({key: value for key, value in result.items() if key != "profiles"}, ensure_ascii=False))
    return 0


def cmd_second_wave_refresh(args: argparse.Namespace) -> int:
    result = SecondWaveMaterializer(Path(args.project_root), Path(args.config)).refresh(force=bool(args.force))
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result.get("status") == "failed" else 0

def cmd_second_wave_backtest(args: argparse.Namespace) -> int:
    horizons = tuple(int(item.strip()) for item in str(args.horizons).split(",") if item.strip())
    def progress(event: dict[str, object]) -> None:
        print("THEMEFLOW_PROGRESS " + json.dumps(event, ensure_ascii=False), flush=True)

    result = run_second_wave_backtest(
        Path(args.project_root),
        Path(args.config),
        start_date=str(args.start_date or ""),
        end_date=str(args.end_date or ""),
        horizons=horizons or (3, 5),
        sample_scope=str(args.sample_scope or "all"),
        optimizer_mode=str(args.optimizer_mode or "coarse_to_fine"),
        max_combinations=int(args.max_combinations),
        allow_excessive=bool(args.allow_excessive),
        progress=progress,
        max_workers=int(args.max_workers),
        parallel_backend=str(args.parallel_backend or "process"),
        profile_quality_gate={
            "min_recall": float(args.profile_min_recall),
            "min_sample_count": int(args.profile_min_sample_count),
            "min_trade_count": int(args.profile_min_trade_count),
        },
    )
    print(json.dumps(_compact_second_wave_result(result), ensure_ascii=False))
    return 0


def _compact_second_wave_result(result: dict) -> dict:
    audit = result.get("data_audit") if isinstance(result.get("data_audit"), dict) else {}
    return {
        key: value
        for key, value in result.items()
        if key not in {"profiles", "data_audit"}
    } | {
        "data_audit_summary": {
            "samples_count": audit.get("samples_count", 0),
            "complete_samples_count": audit.get("complete_samples_count", 0),
            "usable_samples_count": audit.get("usable_samples_count", 0),
            "incomplete_samples_count": audit.get("incomplete_samples_count", 0),
            "immature_outcomes_count": audit.get("immature_outcomes_count", 0),
            "missing_counts": audit.get("missing_counts", {}),
            "quality_warnings": audit.get("quality_warnings", []),
            "missing": audit.get("missing", []),
            "benchmark_status": audit.get("benchmark_status", {}),
            "source_signals_count": audit.get("source_signals_count", 0),
            "source_signal_files_count": audit.get("source_signal_files_count", 0),
            "trading_day_filter": audit.get("trading_day_filter", {}),
        }
    }


def cmd_second_wave_sentiment_shadow(args: argparse.Namespace) -> int:
    horizons = tuple(int(item.strip()) for item in str(args.horizons).split(",") if item.strip())

    def progress(event: dict[str, object]) -> None:
        print("THEMEFLOW_PROGRESS " + json.dumps(event, ensure_ascii=False), flush=True)

    result = run_sentiment_shadow_backtest(
        Path(args.project_root),
        Path(args.config),
        start_date=str(args.start_date or ""),
        end_date=str(args.end_date or ""),
        horizons=horizons or (3, 5, 10),
        sample_scope=str(args.sample_scope or "all"),
        optimizer_mode=str(args.optimizer_mode or "coarse_to_fine"),
        max_combinations=int(args.max_combinations),
        stage_a_samples=int(args.stage_a_samples),
        top_n_walk_forward=int(args.top_n_walk_forward),
        top_n_neighborhood=int(args.top_n_neighborhood),
        max_workers=int(args.max_workers),
        parallel_backend=str(args.parallel_backend or "process"),
        allow_excessive=bool(args.allow_excessive),
        baseline_params_path=Path(args.baseline_params) if args.baseline_params else None,
        seed=int(args.seed),
        auto_fill_data=bool(args.auto_fill_data),
        fill_daily=not bool(args.no_fill_daily),
        fill_real_limit_pool=not bool(args.no_fill_real_limit_pool),
        fill_review=bool(args.fill_review),
        fill_candidate_ticks=bool(args.fill_candidate_ticks),
        trade_root=Path(args.trade_root) if args.trade_root else None,
        progress=progress,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_second_wave_sentiment_data_audit(args: argparse.Namespace) -> int:
    audit = audit_shadow_data_readiness(
        data_root=Path(args.data_root),
        market_root=Path(args.market_root) if args.market_root else None,
        reports_root=Path(args.reports_root),
        start_date=str(args.start_date or ""),
        end_date=str(args.end_date or ""),
        trade_root=Path(args.trade_root),
        project_root=Path(args.project_root) if args.project_root else None,
        auto_fill=bool(args.auto_fill),
        fill_daily=not bool(args.no_fill_daily),
        fill_real_limit_pool=not bool(args.no_fill_real_limit_pool),
        fill_review=bool(args.fill_review),
        fill_candidate_ticks=bool(args.fill_candidate_ticks),
        python_executable=str(args.python_executable or ""),
        output_path=Path(args.output) if args.output else None,
    )
    print(json.dumps({
        "status": audit.get("status"),
        "auto_backfillable": audit.get("auto_backfillable", []),
        "blockers": audit.get("blockers", []),
        "warnings": audit.get("warnings", []),
        "output": args.output,
    }, ensure_ascii=False))
    return 0


def cmd_replay_outcomes(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    market_root = _market_root_from_args(args, config)
    benchmark_candidates = _benchmark_candidates_from_args(args, config)
    benchmark_status = resolve_benchmark_status(market_root, benchmark_candidates, min_rows=benchmark_min_rows_from_config(config))
    count = replay_outcomes_from_market(
        Path(args.signals),
        market_root,
        Path(args.output),
        benchmark_code=str(benchmark_status.get("code") or benchmark_candidates[0]),
        horizon_days=args.horizon_days,
    )
    payload = {"signals_count": count, "output": args.output, "horizon": f"T+{args.horizon_days}", "benchmark_status": benchmark_status}
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_human_record(args: argparse.Namespace) -> int:
    decision = HumanControlPlane(Path(args.ledger)).record(args.action, args.theme_id, args.signal_id, args.reason, args.operator, confidence=args.confidence)
    print(json.dumps(decision.to_dict(), ensure_ascii=False))
    return 0


def cmd_llm_check(args: argparse.Namespace) -> int:
    router = load_llm_router(Path(args.routes_config))
    response = router.call(args.task, args.prompt)
    payload = {"task": args.task, "response": response}
    atomic_write_json(Path(args.output), payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_llm_auto_review(args: argparse.Namespace) -> int:
    from themeflow.gui.service import GuiLLMReviewService

    result = GuiLLMReviewService(Path(args.project_root), Path(args.config)).auto_review(
        limit=int(args.limit),
        source=str(args.source or "cli"),
    )
    atomic_write_json(Path(args.output), result)
    print(json.dumps({
        "status": result.get("status"),
        "created_count": result.get("created_count", 0),
        "targets_count": len(result.get("targets") or []),
        "output": args.output,
    }, ensure_ascii=False))
    return 0


def cmd_llm_pre_review(args: argparse.Namespace) -> int:
    from themeflow.gui.service import GuiLLMReviewService

    def progress(event: dict[str, object]) -> None:
        print("THEMEFLOW_PROGRESS " + json.dumps(event, ensure_ascii=False), flush=True)

    result = GuiLLMReviewService(Path(args.project_root), Path(args.config)).auto_pre_review(
        limit=int(args.limit),
        source=str(args.source or "cli"),
        external_news=not bool(args.no_external_news),
        progress=progress,
    )
    atomic_write_json(Path(args.output), result)
    print(json.dumps({
        "status": result.get("status"),
        "created_count": result.get("created_count", 0),
        "targets_count": len(result.get("targets") or []),
        "external_news_enabled": result.get("external_news_enabled", False),
        "output": args.output,
    }, ensure_ascii=False))
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    outcomes = read_jsonl(Path(args.outcomes))
    params = json.loads(Path(args.params).read_text(encoding="utf-8-sig"))
    result = calibrate_parameters(outcomes, params)
    if args.registry_root:
        result["parameter_version"] = propose_parameter_version(Path(args.registry_root), result)
    atomic_write_json(Path(args.output), result)
    print(json.dumps({"action": result["action"], "sample_size": result["sample_size"], "requires_human_approval": result["requires_human_approval"]}, ensure_ascii=False))
    return 0


def cmd_apply_parameters(args: argparse.Namespace) -> int:
    applied = apply_parameter_version(
        Path(args.registry_root),
        args.version_id,
        {"action": "approve_parameter_change", "operator": args.operator, "reason": args.reason},
    )
    print(json.dumps({"version_id": applied["version_id"], "status": applied["status"]}, ensure_ascii=False))
    return 0


def cmd_apply_adaptive_profile(args: argparse.Namespace) -> int:
    recommendation = json.loads(Path(args.recommendation).read_text(encoding="utf-8-sig"))
    applied = apply_adaptive_profile(
        Path(args.registry_root),
        recommendation,
        args.profile,
        operator=args.operator,
        reason=args.reason,
    )
    print(json.dumps({"version_id": applied["version_id"], "status": applied["status"], "profile_name": applied.get("profile_name", "")}, ensure_ascii=False))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor(Path(args.config))
    atomic_write_json(Path(args.output), report)
    print(json.dumps({"ok": report["ok"], "output": args.output}, ensure_ascii=False))
    return 0


def cmd_sync_store(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    project_root = Path(args.project_root or config.get("project_root") or Path(args.config).parent.parent)
    reports_root = Path(config.get("reports_root") or project_root / "reports")
    storage = config.get("storage") if isinstance(config.get("storage"), dict) else {}
    db_path = Path(args.output or storage.get("path") or project_root / "data" / "themeflow.db")
    summary = SQLiteStore(db_path).sync_from_reports(project_root, reports_root=reports_root)
    payload = {"db_path": str(db_path), "reports_root": str(reports_root), **summary}
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from themeflow.gui.server import main as gui_main

    return gui_main([
        "--project-root",
        args.project_root,
        "--config",
        args.config,
        "--host",
        args.host,
        "--port",
        str(args.port),
    ])


def cmd_backfill_local_memory(args: argparse.Namespace) -> int:
    result = backfill_local_signals(
        signals_root=Path(args.signals_root),
        market_root=Path(args.market_root),
        memory_root=Path(args.memory_root),
        start=args.start,
        end=args.end,
        benchmark_code=args.benchmark_code,
        horizons=[int(item.strip()) for item in str(args.horizons).split(",") if item.strip()],
        reset=not args.append,
    )
    atomic_write_json(Path(args.output), result)
    print(json.dumps({
        "events_count": result["events_count"],
        "storylines_count": result["storylines_count"],
        "outcomes_count": result["outcomes_count"],
        "output": args.output,
    }, ensure_ascii=False))
    return 0


def cmd_telegram_history_probe(args: argparse.Namespace) -> int:
    if args.input_json:
        result = probe_from_existing_json(Path(args.input_json), Path(args.output), args.start, args.end)
    else:
        result = asyncio.run(fetch_telegram_history(args))
    if args.report:
        atomic_write_json(Path(args.report), result)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_backfill_candidates(args: argparse.Namespace) -> int:
    result = extract_theme_candidates(
        message_paths=[Path(item) for item in args.message_path or []],
        signals_root=Path(args.signals_root) if args.signals_root else None,
        market_root=Path(args.market_root) if args.market_root else None,
        start=args.start,
        end=args.end,
        top_n=args.top_n,
    )
    atomic_write_json(Path(args.output), result)
    print(json.dumps({
        "raw_items_count": result["summary"]["raw_items_count"],
        "deduped_items_count": result["summary"]["deduped_items_count"],
        "candidates_count": result["summary"]["candidates_count"],
        "output": args.output,
    }, ensure_ascii=False))
    return 0


def cmd_historical_backfill_report(args: argparse.Namespace) -> int:
    result = build_historical_backfill_report(
        candidates_path=Path(args.candidates),
        effectiveness_history_path=Path(args.effectiveness_history),
        source_report_paths=[Path(item) for item in args.source_report or []],
        local_report_path=Path(args.local_report) if args.local_report else None,
        start=args.start,
        end=args.end,
    )
    atomic_write_json(Path(args.output_json), result)
    Path(args.output_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output_md).write_text(render_historical_backfill_markdown(result), encoding="utf-8")
    print(json.dumps({
        "scored_candidates_count": result["summary"]["scored_candidates_count"],
        "history_rows_count": result["summary"]["history_rows_count"],
        "output_json": args.output_json,
        "output_md": args.output_md,
    }, ensure_ascii=False))
    return 0


def _load_json_config(path: str | None) -> dict:
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _intraday_quotes_timestamp(path: str | None) -> str | None:
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    for key in ("as_of", "timestamp", "generated_at", "captured_at"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    return None

def _load_intraday_quotes(path: str | None) -> list[dict] | None:
    if not path:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("quotes", "rows", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        return [payload]
    return None


def _quote_code_plan_from_args(args: argparse.Namespace, market_root: Path | None) -> dict:
    direct_codes = [item.strip() for item in str(getattr(args, "codes", "") or "").split(",") if item.strip()]
    if getattr(args, "codes_file", None):
        payload = json.loads(Path(args.codes_file).read_text(encoding="utf-8-sig"))
        if isinstance(payload, dict):
            direct_codes.extend(str(item) for item in payload.get("codes") or [])
        elif isinstance(payload, list):
            direct_codes.extend(str(item) for item in payload)
    if direct_codes:
        path = None
        state_root = None
    else:
        path = Path(args.input_summary) if getattr(args, "input_summary", None) else None
        state_root = Path(args.state_root) if getattr(args, "state_root", None) else None
    if direct_codes:
        unique = _unique_codes(direct_codes)
        limited = unique if args.max_codes == 0 else unique[: args.max_codes]
        return {
            "codes": limited,
            "codes_count": len(limited),
            "raw_candidates_count": len(direct_codes),
            "deduped_codes_count": len(unique),
            "max_codes": args.max_codes,
            "truncated": len(unique) > len(limited),
            "source_counts": {"direct": len(direct_codes)},
        }
    return build_quote_code_plan(
        state_root=state_root,
        input_summary=path,
        market_root=market_root,
        max_codes=args.max_codes,
    )


def _unique_codes(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = normalize_security_code(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _discovery_reminders(discovery: dict, theme_meta: dict[str, dict]) -> list[dict]:
    reminders: list[dict] = []
    for candidate in discovery.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        priority = str(candidate.get("priority_hint") or "").upper()
        if priority not in {"P2", "P4"}:
            continue
        theme_id = str(candidate.get("theme_id") or "")
        meta = theme_meta.get(theme_id) or {}
        events = [item for item in candidate.get("events") or [] if isinstance(item, dict)]
        evidence_types: list[str] = []
        if events:
            evidence_types.append("event_memory")
        if float(candidate.get("capital_score") or 0.0) > 0:
            evidence_types.append("intraday_capital")
        reminders.append({
            **candidate,
            "candidate_type": "theme_discovery",
            "signal_source": "theme_discovery",
            "priority": priority,
            "signal_type": "WATCH",
            "from_state": str(candidate.get("source_state") or ""),
            "to_state": str(candidate.get("source_state") or "watching"),
            "trigger_type": str(candidate.get("driver_type") or "theme_discovery"),
            "emitted": False,
            "deduped": False,
            "dedupe_reason": "",
            "evidence_types": evidence_types,
            "evidence_count": len(events) + (1 if "intraday_capital" in evidence_types else 0),
            "missing_evidence": ["news_coverage"] if candidate.get("news_coverage_gap") else [],
            "concepts": list(meta.get("concepts") or []),
            "industries": list(meta.get("industries") or []),
            "subtheme_signature": str(meta.get("subtheme_signature") or candidate.get("wave_type") or "generic"),
            "display_name": str(meta.get("display_name") or candidate.get("display_name") or candidate.get("theme_name") or theme_id),
            "why_now": str(candidate.get("reason") or ""),
        })
    return reminders

def _fast_news_triggered(attention: dict, config: dict) -> bool:
    section = config.get("live_news") if isinstance(config.get("live_news"), dict) else {}
    leader_min = float(section.get("trigger_leader_change_pct") or 0.05)
    average_min = float(section.get("trigger_avg_change_pct") or 0.03)
    confirmed_min = int(section.get("trigger_confirmed_count") or 3)
    breadth_min = float(section.get("trigger_confirmed_breadth") or 0.20)
    capital_min = float(section.get("trigger_capital_intensity") or 0.45)
    for row in attention.get("theme_rank") or []:
        if not isinstance(row, dict):
            continue
        metrics = row.get("intraday_metrics") if isinstance(row.get("intraday_metrics"), dict) else {}
        if not metrics.get("available"):
            continue
        price_triggered = (
            float(metrics.get("leader_change_pct") or 0.0) >= leader_min
            or float(metrics.get("avg_change_pct") or 0.0) >= average_min
        )
        participation_triggered = (
            int(metrics.get("confirmed_count") or 0) >= confirmed_min
            or float(metrics.get("confirmed_breadth") or 0.0) >= breadth_min
        )
        if price_triggered and participation_triggered and float(metrics.get("capital_intensity") or 0.0) >= capital_min:
            return True
    return False

def _market_root_from_args(args: argparse.Namespace, config: dict) -> Path | None:
    raw = getattr(args, "market_root", None) or config.get("market_root")
    return Path(raw) if raw else None


def _info_root_from_args(args: argparse.Namespace, config: dict) -> Path | None:
    raw = getattr(args, "info_root", None) or config.get("info_root")
    return Path(raw) if raw else None


def _effectiveness_history_from_args(args: argparse.Namespace, config: dict) -> Path | None:
    raw = getattr(args, "effectiveness_history", None) or config.get("effectiveness_history")
    if raw:
        return Path(raw)
    project_root = Path(config.get("project_root") or Path.cwd())
    candidate = project_root / "data" / "memory" / "effectiveness_history.jsonl"
    return candidate if candidate.exists() else None


def _active_second_wave_profile_from_config(config: dict) -> tuple[dict, str]:
    explicit = str(config.get("parameter_registry_root") or "").strip()
    project_root = Path(config.get("project_root") or Path.cwd())
    registry_root = Path(explicit) if explicit else project_root / "data" / "parameter_registry"
    return load_active_second_wave_params(registry_root)


def _benchmark_candidates_from_args(args: argparse.Namespace, config: dict) -> list[str]:
    code = getattr(args, "benchmark_code", None)
    if code:
        return [code]
    return benchmark_candidates_from_config(config)



def _opportunity_root(project_root: str | Path) -> Path:
    return Path(project_root) / "data" / "opportunity"


def _opportunity_registry(project_root: str | Path) -> WatchRegistry:
    return WatchRegistry(_opportunity_root(project_root) / "watch_registry.json")


def _resolve_industry_record(project_root: str | Path, value: str):
    record = _opportunity_registry(project_root).get(value)
    if not record:
        raise KeyError(f"unknown industry watch: {value}")
    return record


def _draft_path(project_root: str | Path, industry_id: str, draft_id: str) -> Path:
    return _opportunity_root(project_root) / "drafts" / industry_id / f"{draft_id}.json"


def _latest_draft(project_root: str | Path, record):
    if not record.draft_id:
        raise ValueError("no draft generated for industry")
    path = _draft_path(project_root, record.industry_id, record.draft_id)
    if not path.exists():
        raise FileNotFoundError(f"draft file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    return path, payload


def _print_opportunity_error(error: Exception) -> int:
    print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
    return 1


def _company_resolver_for(project_root: str | Path):
    config_path = Path(project_root) / "configs" / "themeflow.json"
    market_root = None
    if config_path.exists():
        try:
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
            market_root = Path(str(config.get("market_root") or "")) if config.get("market_root") else None
        except (OSError, json.JSONDecodeError):
            market_root = None
    if not market_root or not market_root.exists():
        return None
    universe = MarketUniverse.from_market_root(market_root)
    return lambda code: universe.get(code) is not None


def cmd_industry_watch(args: argparse.Namespace) -> int:
    root = Path(args.project_root)
    registry = _opportunity_registry(root)
    action = args.industry_action
    try:
        if action == "add":
            record = registry.add(args.industry_name)
            print(json.dumps(record.to_dict(), ensure_ascii=False))
            return 0
        if action == "list":
            print(json.dumps({"records": [record.to_dict() for record in registry.list(include_archived=args.all)]}, ensure_ascii=False))
            return 0
        if action == "analyze-telegram":
            routes_config = Path(args.routes_config) if args.routes_config else root / "configs" / "llm_routes.json"
            router = load_llm_router(routes_config) if routes_config.exists() else None
            result = TelegramIndustryTracker(root, analyzer=LLMObservationAnalyzer(router)).run_once(as_of=args.as_of or None)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if not result.get("errors") else 1
        record = _resolve_industry_record(root, args.industry)
        if action == "pause":
            print(json.dumps(registry.pause(record.industry_id).to_dict(), ensure_ascii=False))
            return 0
        if action == "resume":
            print(json.dumps(registry.resume(record.industry_id).to_dict(), ensure_ascii=False))
            return 0
        if action == "remove":
            print(json.dumps(registry.archive(record.industry_id).to_dict(), ensure_ascii=False))
            return 0
        if action == "show":
            if args.draft:
                _, payload = _latest_draft(root, record)
                print(json.dumps(payload, ensure_ascii=False))
            else:
                print(json.dumps(record.to_dict(), ensure_ascii=False))
            return 0
        if action == "generate":
            routes_config = Path(args.routes_config) if args.routes_config else root / "configs" / "industry_playbook_llm_routes.json"
            router = load_llm_router(routes_config)
            draft = generate_playbook_draft(record.industry_name, router=router, industry_id=record.industry_id)
            draft_id = f"draft_{datetime.now().strftime('%Y%m%d%H%M%S')}_{record.industry_id}"
            payload = draft.to_dict()
            payload["draft_id"] = draft_id
            draft.draft_id = draft_id
            draft_path = _draft_path(root, record.industry_id, draft_id)
            atomic_write_json(draft_path, payload)
            if draft.draft_payload:
                record.draft_id = draft_id
                record.status = WatchStatus.DRAFT_READY
                registry.save_record(record)
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        if action == "validate":
            _, envelope = _latest_draft(root, record)
            payload = envelope.get("draft_payload")
            if not isinstance(payload, dict):
                print(json.dumps({"ok": False, "errors": ["draft has no publishable payload"], "generation_status": envelope.get("generation_status")}, ensure_ascii=False))
                return 1
            result = validate_draft_payload(
                payload,
                input_industry_name=record.industry_name,
                expected_industry_id=record.industry_id,
                company_resolver=_company_resolver_for(root),
            )
            print(json.dumps({"ok": result.ok, "errors": result.errors, "warnings": result.warnings, "counts": result.counts}, ensure_ascii=False))
            return 0 if result.ok else 1
        if action == "publish":
            if not args.confirm:
                raise ValueError("publish requires --confirm for the one-time confirmation")
            _, envelope = _latest_draft(root, record)
            payload = envelope.get("draft_payload")
            if not isinstance(payload, dict):
                raise PublishError("draft has no publishable payload")
            result = validate_draft_payload(
                payload,
                input_industry_name=record.industry_name,
                expected_industry_id=record.industry_id,
                company_resolver=_company_resolver_for(root),
            )
            if not result.ok:
                raise PublishError("draft failed Gate: " + "; ".join(result.errors))
            from themeflow.opportunity.models import IndustryPlaybookDraft
            draft = IndustryPlaybookDraft.from_dict(envelope)
            version = PlaybookVersionStore(_opportunity_root(root)).publish(
                draft,
                confirmation={"operator": args.operator, "confirmed": True},
            )
            record.playbook_version = version["version_id"]
            record.playbook_version_hash = version["version_hash"]
            record.status = WatchStatus.ACTIVE
            registry.save_record(record)
            print(json.dumps({"status": record.status.value, "industry_id": record.industry_id, "playbook_version": record.playbook_version}, ensure_ascii=False))
            return 0
        raise ValueError(f"unknown industry-watch action: {action}")
    except (KeyError, ValueError, FileNotFoundError, DraftGenerationError, PublishError) as exc:
        return _print_opportunity_error(exc)


def cmd_industry_doctor(args: argparse.Namespace) -> int:
    result = run_opportunity_doctor(args.project_root, include_archived=args.all)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="themeflow")
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit")
    audit.add_argument("--signals-root", required=True)
    audit.add_argument("--output", required=True)
    audit.add_argument("--start", default="2026-04-10")
    audit.add_argument("--end", default="2026-06-15")
    audit.add_argument("--tiny-threshold", type=int, default=1024)
    audit.set_defaults(func=cmd_audit)
    audit_all = sub.add_parser("audit-all")
    audit_all.add_argument("--signals-root", required=True)
    audit_all.add_argument("--raw-root", default=None)
    audit_all.add_argument("--telegram-path", default=None)
    audit_all.add_argument("--rss-root", default=None)
    audit_all.add_argument("--output", required=True)
    audit_all.add_argument("--report-md", default=None)
    audit_all.add_argument("--regenerate-plan", default=None)
    audit_all.add_argument("--start", default="2026-04-10")
    audit_all.add_argument("--end", default="2026-06-15")
    audit_all.add_argument("--tiny-threshold", type=int, default=1024)
    audit_all.set_defaults(func=cmd_audit_all)
    verify = sub.add_parser("market-verify")
    verify.add_argument("--market-root", required=True)
    verify.add_argument("--code", required=True)
    verify.set_defaults(func=cmd_market_verify)
    capital = sub.add_parser("capital-snapshot")
    capital.add_argument("--codes", default="")
    capital.add_argument("--codes-file", default=None)
    capital.add_argument("--config", default=None)
    capital.add_argument("--market-root", default=None)
    capital.add_argument("--state-root", default=None)
    capital.add_argument("--input-summary", default=None)
    capital.add_argument("--max-codes", type=int, default=0)
    capital.add_argument("--batch-size", type=int, default=PYTDX_QUOTE_BATCH_SIZE)
    capital.add_argument("--max-workers", type=int, default=1)
    capital.add_argument("--quote-provider", choices=["auto", "pytdx"], default="pytdx")
    capital.add_argument("--output", required=True)
    capital.set_defaults(func=cmd_capital_snapshot)
    refresh = sub.add_parser("tdx-server-refresh")
    refresh.add_argument("--mode", choices=["auto", "full", "active"], default="auto")
    refresh.add_argument("--state-path", default=None)
    refresh.add_argument("--history-path", default=None)
    refresh.add_argument("--active-limit", type=int, default=8)
    refresh.add_argument("--max-workers", type=int, default=0)
    refresh.add_argument("--timeout-seconds", type=float, default=2.0)
    refresh.set_defaults(func=cmd_tdx_server_refresh)
    quote_codes = sub.add_parser("quote-codes")
    quote_codes.add_argument("--codes", default="")
    quote_codes.add_argument("--codes-file", default=None)
    quote_codes.add_argument("--config", default=None)
    quote_codes.add_argument("--market-root", default=None)
    quote_codes.add_argument("--state-root", default=None)
    quote_codes.add_argument("--input-summary", default=None)
    quote_codes.add_argument("--max-codes", type=int, default=0)
    quote_codes.add_argument("--output", required=True)
    quote_codes.set_defaults(func=cmd_quote_codes)
    cold = sub.add_parser("cold-start")
    cold.add_argument("--signals-root", required=True)
    cold.add_argument("--output", required=True)
    cold.set_defaults(func=cmd_cold_start)
    cold_all = sub.add_parser("cold-start-all")
    cold_all.add_argument("--signals-root", required=True)
    cold_all.add_argument("--raw-root", default=None)
    cold_all.add_argument("--telegram-path", default=None)
    cold_all.add_argument("--rss-root", default=None)
    cold_all.add_argument("--market-root", default=None)
    cold_all.add_argument("--output", required=True)
    cold_all.set_defaults(func=cmd_cold_start_all)
    evaluate = sub.add_parser("evaluate")
    evaluate.add_argument("--phase", required=True, choices=["pre_market", "intraday", "post_market"])
    evaluate.add_argument("--output", required=True)
    evaluate.add_argument("--config", default=None)
    evaluate.add_argument("--input-summary", default=None)
    evaluate.add_argument("--market-root", default=None)
    evaluate.add_argument("--info-root", default=None)
    evaluate.add_argument("--effectiveness-history", default=None)
    evaluate.add_argument("--benchmark-code", default=None)
    evaluate.add_argument("--intraday-quotes-json", default=None)
    evaluate.add_argument("--state-root", default=None)
    evaluate.add_argument("--report-md", default=None)
    evaluate.add_argument("--telegram-dry-run-output", default=None)
    evaluate.add_argument("--signals-jsonl", default=None)
    evaluate.set_defaults(func=cmd_evaluate)
    backtest = sub.add_parser("backtest")
    backtest.add_argument("--outcomes", required=True)
    backtest.add_argument("--output", required=True)
    backtest.set_defaults(func=cmd_backtest)
    adaptive = sub.add_parser("adaptive-backtest")
    adaptive.add_argument("--samples", required=True)
    adaptive.add_argument("--output-dir", required=True)
    adaptive.add_argument("--grid", default=None)
    adaptive.add_argument("--current-params", default=None)
    adaptive.add_argument("--windows", default="20,10,5")
    adaptive.set_defaults(func=cmd_adaptive_backtest)
    adaptive_auto = sub.add_parser("adaptive-backtest-auto")
    adaptive_auto.add_argument("--project-root", default="C:/share/trade/themeflow")
    adaptive_auto.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    adaptive_auto.add_argument("--horizon-days", type=int, default=5)
    adaptive_auto.add_argument("--grid", default=None)
    adaptive_auto.add_argument("--current-params", default=None)
    adaptive_auto.add_argument("--windows", default="20,10,5")
    adaptive_auto.set_defaults(func=cmd_adaptive_backtest_auto)
    second_wave = sub.add_parser("second-wave-backtest")
    second_wave.add_argument("--project-root", default="C:/share/trade/themeflow")
    second_wave.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    second_wave.add_argument("--start-date", default="")
    second_wave.add_argument("--end-date", default="")
    second_wave.add_argument("--horizons", default="3,5")
    second_wave.add_argument("--sample-scope", default="all", choices=["resurrection", "fake_rebound", "dormant_candidate", "all"])
    second_wave.add_argument("--optimizer-mode", default="coarse_to_fine", choices=["coarse_to_fine", "full_grid", "successive_halving", "walk_forward"])
    second_wave.add_argument("--max-combinations", type=int, default=20000)
    second_wave.add_argument("--max-workers", type=int, default=4)
    second_wave.add_argument("--parallel-backend", default="process", choices=["process", "thread", "serial"])
    second_wave.add_argument("--profile-min-recall", type=float, default=0.15)
    second_wave.add_argument("--profile-min-sample-count", type=int, default=50)
    second_wave.add_argument("--profile-min-trade-count", type=int, default=10)
    second_wave.add_argument("--allow-excessive", action="store_true")
    second_wave.set_defaults(func=cmd_second_wave_backtest)
    second_wave_refresh = sub.add_parser("second-wave-refresh")
    second_wave_refresh.add_argument("--project-root", default="C:/share/trade/themeflow")
    second_wave_refresh.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    second_wave_refresh.add_argument("--force", action="store_true")
    second_wave_refresh.set_defaults(func=cmd_second_wave_refresh)
    shadow = sub.add_parser("second-wave-sentiment-shadow")
    shadow.add_argument("--project-root", default="C:/share/trade/themeflow")
    shadow.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    shadow.add_argument("--start-date", default="")
    shadow.add_argument("--end-date", default="")
    shadow.add_argument("--horizons", default="3,5,10")
    shadow.add_argument("--sample-scope", default="all", choices=["resurrection", "fake_rebound", "dormant_candidate", "all"])
    shadow.add_argument("--optimizer-mode", default="coarse_to_fine", choices=["coarse_to_fine", "full_grid", "successive_halving"])
    shadow.add_argument("--max-combinations", type=int, default=80000)
    shadow.add_argument("--stage-a-samples", type=int, default=20000)
    shadow.add_argument("--top-n-walk-forward", type=int, default=200)
    shadow.add_argument("--top-n-neighborhood", type=int, default=50)
    shadow.add_argument("--max-workers", type=int, default=10)
    shadow.add_argument("--parallel-backend", default="process", choices=["process", "thread", "serial"])
    shadow.add_argument("--allow-excessive", action="store_true")
    shadow.add_argument("--baseline-params", default="")
    shadow.add_argument("--seed", type=int, default=20260703)
    shadow.add_argument("--auto-fill-data", action="store_true")
    shadow.add_argument("--no-fill-daily", action="store_true")
    shadow.add_argument("--no-fill-real-limit-pool", action="store_true")
    shadow.add_argument("--fill-review", action="store_true")
    shadow.add_argument("--fill-candidate-ticks", action="store_true")
    shadow.add_argument("--trade-root", default="C:/share/trade")
    shadow.set_defaults(func=cmd_second_wave_sentiment_shadow)
    shadow_audit = sub.add_parser("second-wave-sentiment-data-audit")
    shadow_audit.add_argument("--data-root", default="F:/share/trade_data")
    shadow_audit.add_argument("--market-root", default="")
    shadow_audit.add_argument("--reports-root", default="C:/share/trade/themeflow/reports")
    shadow_audit.add_argument("--project-root", default="C:/share/trade/themeflow")
    shadow_audit.add_argument("--trade-root", default="C:/share/trade")
    shadow_audit.add_argument("--start-date", required=True)
    shadow_audit.add_argument("--end-date", required=True)
    shadow_audit.add_argument("--output", required=True)
    shadow_audit.add_argument("--python-executable", default=sys.executable)
    shadow_audit.add_argument("--auto-fill", action="store_true")
    shadow_audit.add_argument("--no-fill-daily", action="store_true")
    shadow_audit.add_argument("--no-fill-real-limit-pool", action="store_true")
    shadow_audit.add_argument("--fill-review", action="store_true")
    shadow_audit.add_argument("--fill-candidate-ticks", action="store_true")
    shadow_audit.set_defaults(func=cmd_second_wave_sentiment_data_audit)
    replay = sub.add_parser("replay-outcomes")
    replay.add_argument("--signals", required=True)
    replay.add_argument("--market-root", default=None)
    replay.add_argument("--output", required=True)
    replay.add_argument("--config", default=None)
    replay.add_argument("--benchmark-code", default=None)
    replay.add_argument("--horizon-days", type=int, default=5)
    replay.set_defaults(func=cmd_replay_outcomes)
    llm = sub.add_parser("llm-check")
    llm.add_argument("--routes-config", required=True)
    llm.add_argument("--task", required=True)
    llm.add_argument("--prompt", default="ping")
    llm.add_argument("--output", required=True)
    llm.set_defaults(func=cmd_llm_check)
    llm_auto = sub.add_parser("llm-auto-review")
    llm_auto.add_argument("--project-root", required=True)
    llm_auto.add_argument("--config", required=True)
    llm_auto.add_argument("--limit", type=int, default=5)
    llm_auto.add_argument("--source", default="cli")
    llm_auto.add_argument("--output", required=True)
    llm_auto.set_defaults(func=cmd_llm_auto_review)
    llm_pre = sub.add_parser("llm-pre-review")
    llm_pre.add_argument("--project-root", required=True)
    llm_pre.add_argument("--config", required=True)
    llm_pre.add_argument("--limit", type=int, default=20)
    llm_pre.add_argument("--source", default="cli")
    llm_pre.add_argument("--no-external-news", action="store_true")
    llm_pre.add_argument("--output", required=True)
    llm_pre.set_defaults(func=cmd_llm_pre_review)
    calibrate = sub.add_parser("calibrate")
    calibrate.add_argument("--outcomes", required=True)
    calibrate.add_argument("--params", required=True)
    calibrate.add_argument("--output", required=True)
    calibrate.add_argument("--registry-root", default=None)
    calibrate.set_defaults(func=cmd_calibrate)
    apply_params = sub.add_parser("apply-parameters")
    apply_params.add_argument("--registry-root", required=True)
    apply_params.add_argument("--version-id", required=True)
    apply_params.add_argument("--operator", required=True)
    apply_params.add_argument("--reason", required=True)
    apply_params.set_defaults(func=cmd_apply_parameters)
    apply_adaptive = sub.add_parser("apply-adaptive-profile")
    apply_adaptive.add_argument("--recommendation", required=True)
    apply_adaptive.add_argument("--profile", required=True)
    apply_adaptive.add_argument("--registry-root", required=True)
    apply_adaptive.add_argument("--operator", required=True)
    apply_adaptive.add_argument("--reason", required=True)
    apply_adaptive.set_defaults(func=cmd_apply_adaptive_profile)
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--config", required=True)
    doctor.add_argument("--output", required=True)
    doctor.set_defaults(func=cmd_doctor)
    sync_store = sub.add_parser("sync-store")
    sync_store.add_argument("--project-root", default="")
    sync_store.add_argument("--config", required=True)
    sync_store.add_argument("--output", default="")
    sync_store.set_defaults(func=cmd_sync_store)
    gui = sub.add_parser("gui")
    gui.add_argument("--project-root", default="C:/share/trade/themeflow")
    gui.add_argument("--config", default="C:/share/trade/themeflow/configs/themeflow.json")
    gui.add_argument("--host", default="127.0.0.1")
    gui.add_argument("--port", type=int, default=8765)
    gui.set_defaults(func=cmd_gui)
    backfill_local = sub.add_parser("backfill-local-memory")
    backfill_local.add_argument("--signals-root", required=True)
    backfill_local.add_argument("--market-root", required=True)
    backfill_local.add_argument("--memory-root", required=True)
    backfill_local.add_argument("--start", required=True)
    backfill_local.add_argument("--end", required=True)
    backfill_local.add_argument("--benchmark-code", default="000905")
    backfill_local.add_argument("--horizons", default="1,3,5,10")
    backfill_local.add_argument("--append", action="store_true")
    backfill_local.add_argument("--output", required=True)
    backfill_local.set_defaults(func=cmd_backfill_local_memory)
    tg_probe = sub.add_parser("telegram-history-probe")
    tg_probe.add_argument("--input-json", default=None)
    tg_probe.add_argument("--config", default=None)
    tg_probe.add_argument("--channel", default=None)
    tg_probe.add_argument("--api-id", default=None)
    tg_probe.add_argument("--api-hash", default=None)
    tg_probe.add_argument("--phone", default=None)
    tg_probe.add_argument("--proxy", default=None)
    tg_probe.add_argument("--session-base", default="C:/share/trade/themeflow/data/telegram_session/themeflow_backfill")
    tg_probe.add_argument("--copy-session-from", default=None)
    tg_probe.add_argument("--start", required=True)
    tg_probe.add_argument("--end", required=True)
    tg_probe.add_argument("--chunk-days", type=int, default=0)
    tg_probe.add_argument("--max-messages", type=int, default=0)
    tg_probe.add_argument("--output", required=True)
    tg_probe.add_argument("--report", default=None)
    tg_probe.set_defaults(func=cmd_telegram_history_probe)
    candidates = sub.add_parser("backfill-candidates")
    candidates.add_argument("--message-path", action="append", default=[])
    candidates.add_argument("--signals-root", default=None)
    candidates.add_argument("--market-root", default=None)
    candidates.add_argument("--start", required=True)
    candidates.add_argument("--end", required=True)
    candidates.add_argument("--top-n", type=int, default=100)
    candidates.add_argument("--output", required=True)
    candidates.set_defaults(func=cmd_backfill_candidates)
    hist_report = sub.add_parser("historical-backfill-report")
    hist_report.add_argument("--candidates", required=True)
    hist_report.add_argument("--effectiveness-history", required=True)
    hist_report.add_argument("--source-report", action="append", default=[])
    hist_report.add_argument("--local-report", default=None)
    hist_report.add_argument("--start", required=True)
    hist_report.add_argument("--end", required=True)
    hist_report.add_argument("--output-json", required=True)
    hist_report.add_argument("--output-md", required=True)
    hist_report.set_defaults(func=cmd_historical_backfill_report)
    industry_watch = sub.add_parser("industry-watch")
    industry_sub = industry_watch.add_subparsers(dest="industry_action", required=True)
    industry_add = industry_sub.add_parser("add")
    industry_add.add_argument("industry_name")
    industry_add.add_argument("--project-root", default="C:/share/trade/themeflow")
    industry_add.set_defaults(func=cmd_industry_watch)
    industry_list = industry_sub.add_parser("list")
    industry_list.add_argument("--project-root", default="C:/share/trade/themeflow")
    industry_list.add_argument("--all", action="store_true")
    industry_list.set_defaults(func=cmd_industry_watch)
    industry_analyze = industry_sub.add_parser("analyze-telegram")
    industry_analyze.add_argument("--project-root", default="C:/share/trade/themeflow")
    industry_analyze.add_argument("--routes-config", default=None)
    industry_analyze.add_argument("--as-of", default=None)
    industry_analyze.set_defaults(func=cmd_industry_watch)
    for action in ("show", "generate", "validate", "publish", "pause", "resume", "remove"):
        command = industry_sub.add_parser(action)
        command.add_argument("industry")
        command.add_argument("--project-root", default="C:/share/trade/themeflow")
        if action == "show":
            command.add_argument("--draft", action="store_true")
        if action == "generate":
            command.add_argument("--routes-config", default=None)
        if action == "publish":
            command.add_argument("--confirm", action="store_true")
            command.add_argument("--operator", default="cli")
        command.set_defaults(func=cmd_industry_watch)
    industry_doctor = sub.add_parser("industry-doctor")
    industry_doctor.add_argument("--project-root", default="C:/share/trade/themeflow")
    industry_doctor.add_argument("--all", action="store_true")
    industry_doctor.set_defaults(func=cmd_industry_doctor)
    human = sub.add_parser("human-record")
    human.add_argument("--ledger", required=True)
    human.add_argument("--action", required=True)
    human.add_argument("--theme-id", required=True)
    human.add_argument("--signal-id", default=None)
    human.add_argument("--reason", required=True)
    human.add_argument("--operator", required=True)
    human.add_argument("--confidence", type=float, default=1.0)
    human.set_defaults(func=cmd_human_record)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())


