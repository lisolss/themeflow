from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, atomic_write_json
from themeflow.cycle.f10_gauge import F10Gauge
from themeflow.cycle.leading_info import LeadingInfoAnalyzer
from themeflow.cycle.maintenance import (
    archive_legacy_verifications_and_seed_milestones,
    compact_themes_current,
)
from themeflow.cycle.market_structure import MarketStructureEngine, load_benchmark_series
from themeflow.cycle.models import (
    CYCLE_STAGE_LABELS,
    EXPECTATION_RUNG_LABELS,
    CycleArchetype,
    CycleStage,
    TrackDefinition,
    TrackStateRecord,
    cycle_to_opportunity_stage,
)
from themeflow.cycle.state_machine import evaluate_cycle_step
from themeflow.cycle.tdx_bar_supplement import sync_supplement_bars
from themeflow.cycle.purity import (
    collect_purity_sync_codes,
    load_purity_config,
    sync_csi_constituents,
    sync_zygc_cache,
)
from themeflow.cycle.universe import build_track_universe
from themeflow.cycle.evidence import ExpectationEvidence
from themeflow.cycle.hf_indicators import HFIndicators, sync_hf_indicators
from themeflow.cycle.positioning import FundPositioningGauge, sync_fund_holdings_cache
from themeflow.cycle.state_v4 import COOLDOWN_WEEKS, COOLING_TIMEOUT_WEEKS, EARLY_TIMEOUT_WEEKS, REL_DRAWDOWN_EXIT
from themeflow.cycle.v4_glue import (
    STATE_SCHEMA,
    build_frozen_params,
    build_v4_boards,
    e1_brief,
    params_hash,
    step_track,
    write_forward_log,
    write_track_cards,
)
from themeflow.cycle.weekly_delta import (
    load_weekly_delta_latest,
    run_weekly_delta_for_track,
    save_weekly_delta_results,
)
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.verification_queue import TERMINAL_STATUSES, PendingVerificationQueue
from themeflow.opportunity.watch_registry import WatchRegistry


def _fmt_pct(val: Any, nd: int = 1) -> str:
    """Signed percent for a ratio value; '-' when missing (V4 D3)."""
    if val is None:
        return "-"
    try:
        return f"{float(val) * 100:+.{nd}f}%"
    except (TypeError, ValueError):
        return "-"


def _fmt_pts(val: Any, nd: int = 1) -> str:
    if val is None:
        return "-"
    try:
        return f"{float(val):+.{nd}f}"
    except (TypeError, ValueError):
        return "-"


def _week_key(as_of_date: str) -> str:
    d = date.fromisoformat(as_of_date)
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _sample_weekly_eval_dates(all_dates: list[str], start_date: str, end_date: str) -> list[str]:
    """Pick the last trading day of each ISO week in [start_date, end_date]."""
    by_week: dict[str, str] = {}
    for d in all_dates:
        if d < start_date or d > end_date:
            continue
        by_week[_week_key(d)] = d
    return [by_week[wk] for wk in sorted(by_week.keys())]


def _resolve_paths(project_root: Path, config_path: Path | None = None) -> dict[str, Path]:
    cfg_file = config_path or (project_root / "configs" / "themeflow.json")
    cfg: dict[str, Any] = {}
    if cfg_file.exists():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            cfg = {}
    paths_cfg = cfg.get("paths") if isinstance(cfg.get("paths"), dict) else {}

    def _p(key: str, default: str) -> Path:
        raw = str(paths_cfg.get(key) or cfg.get(key) or default)
        cand = Path(raw)
        return cand if cand.is_absolute() else (project_root / cand).resolve()

    market_root = _p("market_root", r"F:\share\trade_data\market")
    info_root = _p("info_root", r"F:\share\trade_data\info")
    reports_root = _p("reports_root", "reports")
    f10_default = str(market_root.parent / "f10")
    f10_root = _p("f10_root", f10_default)
    return {
        "config_path": cfg_file,
        "market_root": market_root,
        "info_root": info_root,
        "f10_root": f10_root,
        "reports_root": reports_root,
    }


def _load_stock_names(f10_root: Path | None) -> dict[str, str]:
    names: dict[str, str] = {}
    if not f10_root or not f10_root.exists():
        return names
    sl_path = f10_root / "stock_list_cache.json"
    if sl_path.exists():
        try:
            raw = json.loads(sl_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and isinstance(raw.get("code"), dict) and isinstance(raw.get("name"), dict):
                codes = raw["code"]
                nm = raw["name"]
                for k, cval in codes.items():
                    code = str(cval or "").strip().zfill(6)
                    if code and k in nm:
                        names[code] = str(nm[k] or code)
                if names:
                    return names
        except (OSError, json.JSONDecodeError):
            pass
    caches = sorted(f10_root.glob("summaries_cache_quarterly_*.json"))
    if caches:
        try:
            items = json.loads(caches[-1].read_text(encoding="utf-8-sig"))
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("code"):
                        names[str(item["code"]).zfill(6)] = str(item.get("name") or item["code"])
        except (OSError, json.JSONDecodeError):
            pass
    return names


class CycleCoordinator:
    """Unified L1 market radar + L2 deep-tracking Cycle V2 orchestrator."""

    def __init__(
        self,
        project_root: Path | str,
        config_path: Path | str | None = None,
    ) -> None:
        self.project_root = Path(project_root)
        resolved = _resolve_paths(
            self.project_root,
            Path(config_path) if config_path else None,
        )
        self.config_path = resolved["config_path"]
        self.market_root = resolved["market_root"]
        self.info_root = resolved["info_root"]
        self.f10_root = resolved["f10_root"]
        self.reports_root = resolved["reports_root"]

        self.cycle_dir = self.project_root / "data" / "cycle"
        self.opp_dir = self.project_root / "data" / "opportunity"
        self.state_path = self.cycle_dir / "track_states.json"
        self.l1_radar_path = self.cycle_dir / "l1_radar_latest.json"
        self.l2_watched_path = self.cycle_dir / "l2_watched_latest.json"

    def build_universe(
        self,
        *,
        as_of_date: str | None = None,
        is_backtest: bool = False,
    ) -> dict[str, TrackDefinition]:
        return build_track_universe(
            project_root=self.project_root,
            market_root=self.market_root,
            info_root=self.info_root,
            as_of_date=as_of_date,
            is_backtest=is_backtest,
        )

    def sync_purity(
        self,
        *,
        csi_only: bool = False,
        priority_only: bool = False,
        max_age_days: int = 45,
        max_fetch: int | None = None,
    ) -> dict[str, Any]:
        """Sync official CSI thematic index weights and Eastmoney ZYGC main-business composition caches."""
        csi_res = sync_csi_constituents(self.project_root)
        zygc_res: dict[str, Any] = {"skipped": True}
        if not csi_only:
            codes = collect_purity_sync_codes(
                self.project_root,
                self.market_root,
                priority_only=priority_only,
            )
            zygc_res = sync_zygc_cache(
                self.project_root,
                codes,
                max_age_days=max_age_days,
                max_fetch=max_fetch,
            )
        return {"csi": csi_res, "zygc": zygc_res}

    def sync_positioning(
        self,
        *,
        quarters: int = 12,
        force: bool = False,
    ) -> dict[str, Any]:
        """Sync PIT quarterly mutual fund top-10 holdings cache for institutional positioning telemetry."""
        return sync_fund_holdings_cache(self.project_root, quarters=quarters, force=force)

    def sync_hf(self) -> dict[str, Any]:
        """Sync configured high-frequency futures and macro indicators into local cache."""
        return sync_hf_indicators(self.project_root)

    def sync_bars(
        self,
        *,
        target_date: str | None = None,
        allow_network: bool = True,
    ) -> dict[str, Any]:
        tracks = self.build_universe()
        dates, _, _ = load_benchmark_series(market_root=self.market_root, as_of_date=target_date)
        as_of = target_date or (dates[-1] if dates else date.today().isoformat())
        return sync_supplement_bars(
            tracks,
            project_root=self.project_root,
            market_root=self.market_root,
            target_date=as_of,
            allow_network=allow_network,
        )

    def _load_states(self) -> dict[str, TrackStateRecord]:
        if not self.state_path.exists():
            return {}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return {}
        rows = raw.get("tracks") if isinstance(raw, dict) else None
        if not isinstance(rows, dict):
            return {}
        old_schema = str(raw.get("schema_version") or "")
        if old_schema != STATE_SCHEMA:
            # Explicit one-time reseed whenever state schema bumps (e.g. V3 -> V4p1 -> V4p2)
            print(
                f"[cycle_v4.2] track_states schema mismatch ({old_schema or 'missing'} -> {STATE_SCHEMA}), "
                f"will perform one-time clean reseed",
                flush=True,
            )
            return {}
        out: dict[str, TrackStateRecord] = {}
        for name, item in rows.items():
            if isinstance(item, dict):
                try:
                    rec = TrackStateRecord.from_dict({**item, "name": name})
                    out[name] = rec
                except (ValueError, KeyError):
                    continue
        return out

    def _save_states(self, states: dict[str, TrackStateRecord], as_of_date: str) -> None:
        payload = {
            "schema_version": STATE_SCHEMA,
            "as_of_date": as_of_date,
            "updated_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "tracks": {k: v.to_dict() for k, v in sorted(states.items())},
        }
        atomic_write_json(self.state_path, payload)

    def _should_run_weekly_delta(
        self,
        *,
        as_of_date: str,
        with_weekly_delta: bool,
        with_weekly_delta_auto: bool,
        existing_delta: dict[str, Any],
    ) -> bool:
        if with_weekly_delta:
            return True
        if not with_weekly_delta_auto:
            return False
        try:
            d = date.fromisoformat(as_of_date)
        except ValueError:
            return False
        if d.weekday() == 4:
            return True
        gen = str(existing_delta.get("generated_at") or "")[:10]
        if not gen:
            return True
        try:
            return (d - date.fromisoformat(gen)).days >= 6
        except ValueError:
            return True

    def run_daily(
        self,
        *,
        as_of_date: str | None = None,
        phase: str = "post_market",
        with_weekly_delta: bool = False,
        with_weekly_delta_auto: bool = False,
        use_llm: bool = True,
        sync_missing_bars: bool = False,
        seed_from_date: str = "2025-01-01",
        force_reseed: bool = False,
        sync_hf: bool = True,
    ) -> dict[str, Any]:
        dates, _, _ = load_benchmark_series(market_root=self.market_root, as_of_date=as_of_date)
        if not dates:
            raise RuntimeError(f"Benchmark series empty under {self.market_root}")
        resolved_date = as_of_date if (as_of_date and as_of_date in dates) else dates[-1]

        tracks = self.build_universe(as_of_date=resolved_date, is_backtest=False)
        sync_summary: dict[str, Any] = {"skipped": True}
        if sync_missing_bars:
            sync_summary = sync_supplement_bars(
                tracks,
                project_root=self.project_root,
                market_root=self.market_root,
                target_date=resolved_date,
                allow_network=True,
            )

        stock_names = _load_stock_names(self.f10_root)
        states = {} if force_reseed else self._load_states()
        needs_seed = len(states) == 0

        if needs_seed:
            seed_dates = _sample_weekly_eval_dates(dates, seed_from_date, resolved_date)
            if resolved_date not in seed_dates:
                seed_dates.append(resolved_date)
            eval_dates = sorted(set(seed_dates))
        else:
            eval_dates = [resolved_date]

        f10_gauge = F10Gauge(self.f10_root, cache_dir=self.cycle_dir)
        ms_engine = MarketStructureEngine(
            project_root=self.project_root,
            market_root=self.market_root,
            f10_root=self.f10_root,
            stock_names=stock_names,
        )
        print(f"[cycle_v4.2] computing market structure for {len(tracks)} tracks over {len(eval_dates)} eval dates (as_of={resolved_date})...", flush=True)
        ms_result = ms_engine.compute_all(
            tracks,
            as_of_date=resolved_date,
            eval_dates=eval_dates,
            bvps_pit=f10_gauge.bvps_pit_series(),
        )
        print(
            f"[cycle_v4.2] market structure loaded {ms_result['stocks_loaded']} stocks "
            f"(benchmark={ms_result.get('benchmark_mode')}, n={ms_result.get('benchmark_track_count')})",
            flush=True,
        )
        date_to_idx = {d: i for i, d in enumerate(ms_result["dates"])}

        info_analyzer = LeadingInfoAnalyzer(self.info_root, project_root=self.project_root)
        hf_sync: dict[str, Any] = {"skipped": True}
        if sync_hf:
            hf_sync = sync_hf_indicators(self.project_root)
            print(f"[cycle_v4] hf sync ok={hf_sync.get('ok')} errors={list((hf_sync.get('errors') or {}).keys())}", flush=True)
        hf = HFIndicators(self.project_root)
        pos_gauge = FundPositioningGauge(self.project_root)
        evidence = ExpectationEvidence(self.info_root, self.f10_root, hf=hf)
        v4_ready = evidence.ready_date()
        print(f"[cycle_v4] E1 data_start={evidence.data_start} v4_ready={v4_ready}", flush=True)
        history_logs: dict[str, list[dict[str, Any]]] = {}

        # Historical state warm-up on first boot (no LLM calls on history)
        hist_dates = eval_dates[:-1] if needs_seed and len(eval_dates) > 1 else []
        for hd in hist_dates:
            t_idx = date_to_idx.get(hd)
            if t_idx is None:
                continue
            wk = _week_key(hd)
            for name, tdef in tracks.items():
                ms_track = ms_result["tracks"].get(name)
                if not ms_track:
                    continue
                mkt = ms_track["snapshots"].get(t_idx)
                if not mkt:
                    continue
                rec = states.setdefault(name, TrackStateRecord(name=name))
                pit_members = (ms_track.get("member_codes_by_t") or {}).get(t_idx) or ms_track.get("member_codes") or tdef.codes
                pit_leaders = (ms_track.get("leader_codes_by_t") or {}).get(t_idx)
                f10_s = f10_gauge.evaluate_sector(
                    pit_members,
                    hd,
                    include_forecasts=False,
                    leader_codes=pit_leaders,
                    track_name=name,
                    archetype=tdef.archetype.value,
                )
                info_s = info_analyzer.analyze_track(tdef, as_of_date=hd, f10_summary=f10_s, market_metrics=mkt, include_reports=False)
                h_res, _ = step_track(
                    rec,
                    tdef=tdef,
                    market=mkt,
                    f10=f10_s,
                    info=info_s,
                    member_codes=list(pit_members),
                    as_of_date=hd,
                    week_key=wk,
                    evidence=evidence,
                    v4_ready=v4_ready,
                    industry=hf.endorsement(name, hd),
                )
                if h_res.get("engine") == "v4" and (h_res.get("stage_changed") or len(h_res.get("changes") or []) > 0):
                    history_logs.setdefault(name, []).append({
                        "week": wk,
                        "date": hd,
                        "stage": h_res["stage"],
                        "stage_label": h_res["stage_label"],
                        "tier": h_res.get("tier"),
                        "market_state": h_res.get("market_state"),
                        "changes": h_res.get("changes") or [],
                    })

        # Evaluate target date across all tracks
        final_idx = date_to_idx.get(resolved_date)
        final_wk = _week_key(resolved_date)
        existing_delta = load_weekly_delta_latest(self.project_root)
        run_delta_now = self._should_run_weekly_delta(
            as_of_date=resolved_date,
            with_weekly_delta=with_weekly_delta,
            with_weekly_delta_auto=with_weekly_delta_auto,
            existing_delta=existing_delta,
        )
        registry = WatchRegistry(self.opp_dir / "watch_registry.json")
        watch_by_id = {r.industry_id: r for r in registry.list(include_archived=False) if r.status == WatchStatus.ACTIVE}

        delta_updates: dict[str, dict[str, Any]] = {}
        l1_rows: list[dict[str, Any]] = []
        l2_rows: list[dict[str, Any]] = []
        transitions_logged = 0
        now_iso = datetime.now(timezone.utc).astimezone().isoformat()

        for name, tdef in tracks.items():
            ms_track = ms_result["tracks"].get(name)
            if not ms_track or final_idx is None:
                continue
            mkt = ms_track["snapshots"].get(final_idx)
            if not mkt:
                continue
            rec = states.setdefault(name, TrackStateRecord(name=name))
            ind_data = hf.endorsement(name, resolved_date)
            final_members = (ms_track.get("member_codes_by_t") or {}).get(final_idx) or ms_track.get("member_codes") or tdef.codes
            final_leaders = (
                [str(ld.get("code") or "") for ld in (mkt.get("core_leaders") or []) if ld.get("code")]
                or (ms_track.get("leader_codes_by_t") or {}).get(final_idx)
            )
            f10_s = f10_gauge.evaluate_sector(
                final_members,
                resolved_date,
                include_forecasts=True,
                leader_codes=final_leaders,
                track_name=name,
                archetype=tdef.archetype.value,
            )
            info_s = info_analyzer.analyze_track(tdef, as_of_date=resolved_date, f10_summary=f10_s, market_metrics=mkt)

            w_delta: dict[str, Any] | None = None
            if tdef.is_watched and tdef.industry_id:
                wrec = watch_by_id.get(tdef.industry_id)
                stored_delta = (existing_delta.get("industries") or {}).get(tdef.industry_id)
                if run_delta_now or not stored_delta:
                    print(f"[cycle_v2] weekly delta ({tdef.name}, use_llm={use_llm and run_delta_now})...", flush=True)
                    w_delta = run_weekly_delta_for_track(
                        project_root=self.project_root,
                        config_path=self.config_path,
                        track=tdef,
                        market_metrics=mkt,
                        f10_summary=f10_s,
                        info_summary=info_s,
                        stage=rec.stage.value,
                        as_of_date=resolved_date,
                        playbook_version=wrec.playbook_version if wrec else None,
                        use_llm=use_llm and run_delta_now,
                    )
                    delta_updates[tdef.industry_id] = w_delta
                else:
                    w_delta = stored_delta

            step_res, e1_full = step_track(
                rec,
                tdef=tdef,
                market=mkt,
                f10=f10_s,
                info=info_s,
                member_codes=list(final_members),
                as_of_date=resolved_date,
                week_key=final_wk,
                evidence=evidence,
                v4_ready=v4_ready,
                weekly_delta=w_delta,
                industry=ind_data,
            )

            eff_rung = str((w_delta or {}).get("expectation_rung") or step_res["expectation_rung"])
            core_leaders = []
            for ld in mkt.get("core_leaders") or []:
                c = str(ld.get("code") or "")
                yoy = f10_gauge.stock_latest_yoy(c, resolved_date)
                core_leaders.append({
                    **ld,
                    "latest_np_yoy": yoy,
                })
            pos_s = pos_gauge.evaluate_track(
                final_members,
                resolved_date,
                track_mcap_share_pct=mkt.get("mcap_share_pct"),
            )

            row = {
                "name": name,
                "industry_id": tdef.industry_id,
                "is_watched": tdef.is_watched,
                "source_kind": tdef.source_kind,
                "archetype": tdef.archetype.value,
                "code_count": len(ms_track.get("member_codes") or tdef.codes),
                "code_pool_count": len(tdef.codes),
                "member_codes": list(ms_track.get("member_codes") or [])[:80],
                "sample_codes": (ms_track.get("member_codes") or tdef.codes)[:12],
                "stage": step_res["stage"],
                "stage_label": step_res["stage_label"],
                "prev_stage": step_res["prev_stage"],
                "stage_changed": step_res["stage_changed"],
                "weeks_in_stage": step_res["weeks_in_stage"],
                "early_triggered_at": rec.early_triggered_at,
                "expectation_rung": eff_rung,
                "expectation_rung_label": EXPECTATION_RUNG_LABELS.get(eff_rung, eff_rung),
                "sort_score": step_res["sort_score"],
                "reason": step_res["reason"],
                "falsification_reason": step_res["falsification_reason"],
                "is_true_overheat": step_res["is_true_overheat"],
                "is_bottom_awakening": step_res["is_bottom_awakening"],
                "junk_pulse_only": step_res["junk_pulse_only"],
                "engine": step_res.get("engine"),
                "changes": step_res.get("changes") or [],
                "tier": step_res.get("tier"),
                "position_gate_ok": step_res.get("position_gate_ok"),
                "market_state": step_res.get("market_state"),
                "market_state_label": step_res.get("market_state_label"),
                "e1_corroborated": step_res.get("e1_corroborated"),
                "e1_persistent": step_res.get("e1_persistent"),
                "e2_persistent": step_res.get("e2_persistent"),
                "f10_endorse": step_res.get("f10_endorse"),
                "overheat": step_res.get("overheat"),
                "rel_drawdown": step_res.get("rel_drawdown"),
                "is_strength": bool(step_res.get("is_strength")),
                "is_second_accel": bool(step_res.get("is_second_accel")),
                "e1": e1_brief(e1_full),
                "industry_data": ind_data,
                "b_layer": step_res.get("b_layer"),
                "b_warn": step_res.get("b_warn"),
                "market": {k: v for k, v in mkt.items() if k not in ("core_leaders", "purity_summary")},
                "f10": f10_s,
                "positioning": pos_s,
                "info": info_s,
                "core_leaders": core_leaders,
                "purity_summary": mkt.get("purity_summary") or ms_track.get("purity_summary") or {},
                "playbook_drift": list(tdef.playbook_drift or []),
            }
            l1_rows.append(row)

            if tdef.is_watched and tdef.industry_id in watch_by_id:
                wrec = watch_by_id[tdef.industry_id]
                old_opp_stage = wrec.opportunity_stage
                new_opp_stage = cycle_to_opportunity_stage(rec.stage)
                wrec.cycle_stage = rec.stage.value
                wrec.cycle_archetype = tdef.archetype.value
                wrec.expectation_rung = eff_rung
                wrec.weeks_in_stage = rec.weeks_in_stage
                wrec.stage_anchor_low = rec.stage_anchor_low
                wrec.leader_anchor_low = rec.leader_anchor_low
                wrec.falsification_reason = rec.falsification_reason
                wrec.opportunity_stage = new_opp_stage
                wrec.theme_state = rec.stage.value
                wrec.evaluation_as_of = resolved_date
                wrec.last_run_at = now_iso
                wrec.last_success_at = now_iso
                wrec.last_error = None
                wrec.health_status = "healthy"
                wrec.cycle_metrics = {
                    "rs20": mkt.get("rs20"),
                    "rs60": mkt.get("rs60"),
                    "rs20_vs_lead": mkt.get("rs20_vs_lead"),
                    "rs60_vs_lead": mkt.get("rs60_vs_lead"),
                    "rs20_vs_csi300": mkt.get("rs20_vs_csi300"),
                    "rs60_vs_csi300": mkt.get("rs60_vs_csi300"),
                    "leader_rs20": mkt.get("leader_rs20"),
                    "px_pct_3y": mkt.get("px_pct_3y"),
                    "rel_px_pct_5y": mkt.get("rel_px_pct_5y"),
                    "pb_median": mkt.get("pb_median"),
                    "pb_pct_5y": mkt.get("pb_pct_5y"),
                    "crowd_pct_3y": mkt.get("crowd_pct_3y"),
                    "raw_crowd_pct_3y": mkt.get("raw_crowd_pct_3y"),
                    "rel_turnover_ratio": mkt.get("rel_turnover_ratio"),
                    "crowd_pct_250d": mkt.get("crowd_pct_250d"),
                    "breadth_ma60": mkt.get("breadth_ma60"),
                    "f10_role": f10_s.get("f10_role"),
                    "median_np_yoy": f10_s.get("median_np_yoy"),
                    "agg_np_yoy": f10_s.get("agg_np_yoy"),
                    "leader_median_np_yoy": f10_s.get("leader_median_np_yoy"),
                    "median_gm_change": f10_s.get("median_gm_change"),
                    "agg_gm_change": f10_s.get("agg_gm_change"),
                    "median_rev_yoy": f10_s.get("median_rev_yoy"),
                    "agg_rev_yoy": f10_s.get("agg_rev_yoy"),
                    "median_capex_yoy": f10_s.get("median_capex_yoy"),
                    "agg_capex_yoy": f10_s.get("agg_capex_yoy"),
                    "fund_weight_pct": pos_s.get("fund_weight_pct"),
                    "fund_overweight_ratio": pos_s.get("fund_overweight_ratio"),
                    "fund_pct_3y": pos_s.get("fund_pct_3y"),
                    "positioning_label": pos_s.get("positioning_label"),
                    "sort_score": step_res["sort_score"],
                }
                wrec.updated_at = now_iso
                registry.save_record(wrec)

                if step_res["stage_changed"]:
                    append_jsonl(
                        self.opp_dir / "opportunity_transitions.jsonl",
                        {
                            "industry_id": wrec.industry_id,
                            "industry_name": wrec.industry_name,
                            "as_of_date": resolved_date,
                            "from_stage": old_opp_stage.value,
                            "to_stage": new_opp_stage.value,
                            "from_cycle_stage": step_res["prev_stage"],
                            "to_cycle_stage": step_res["stage"],
                            "expectation_rung": eff_rung,
                            "reason": step_res["reason"],
                            "recorded_at": now_iso,
                        },
                    )
                    transitions_logged += 1

                row_with_delta = {**row, "weekly_delta": w_delta}
                l2_rows.append(row_with_delta)

        self._save_states(states, resolved_date)
        if delta_updates:
            save_weekly_delta_results(self.project_root, delta_updates, append_history=run_delta_now)

        # Write L1 radar snapshot
        l1_payload = _build_l1_payload(
            as_of_date=resolved_date,
            phase=phase,
            mkt_breadth60=ms_result["mkt_breadth60"],
            stocks_loaded=ms_result["stocks_loaded"],
            rows=l1_rows,
        )
        l1_payload["f10_data_source"] = f10_gauge.data_source
        l1_payload["f10_load_errors"] = list(f10_gauge.load_errors)
        l1_payload["mcap_scale_flags"] = list(ms_result.get("mcap_scale_flags") or [])
        l1_payload["mcap_scale_methods"] = dict(ms_result.get("mcap_scale_methods") or {})
        l1_payload["v4_boards"] = build_v4_boards(l1_rows)
        l1_payload["v4_ready_date"] = v4_ready
        l1_payload["e1_data_start"] = evidence.data_start
        l1_payload["e1_params"] = dict(evidence.p)
        l1_payload["hf_sync"] = hf_sync
        l1_payload["hf_loaded"] = dict(hf.loaded)
        l1_payload["benchmark_mode"] = ms_result.get("benchmark_mode")
        l1_payload["benchmark_track_count"] = ms_result.get("benchmark_track_count")
        l1_payload["positioning_quarters"] = pos_gauge.loaded_quarters
        l1_payload["e1_filtered_noise"] = dict(evidence.filtered_noise_counts)
        l1_payload["purity_version"] = str(load_purity_config(self.project_root).get("_version") or "v4.1")
        l1_payload["playbook_drift_warnings"] = {
            r["name"]: r["playbook_drift"]
            for r in l1_rows
            if r.get("playbook_drift")
        }
        cards_written = write_track_cards(
            self.cycle_dir / "track_cards",
            l1_rows,
            as_of_date=resolved_date,
            week_key=final_wk,
            history_logs=history_logs,
            reset_log=needs_seed,
        )
        frozen = build_frozen_params(self.project_root, evidence.p, hf.cfg)
        l1_payload["state_schema"] = STATE_SCHEMA
        l1_payload["params_hash"] = params_hash(frozen)
        forward = write_forward_log(
            self.cycle_dir,
            l1_rows,
            as_of_date=resolved_date,
            week_key=final_wk,
            p_hash=l1_payload["params_hash"],
            params=frozen,
            now_date=date.today().isoformat(),
        )
        l1_payload["forward_log"] = forward
        atomic_write_json(self.l1_radar_path, l1_payload)

        # Attach pending milestones & write L2 watched snapshot
        pv_queue = PendingVerificationQueue(self.opp_dir / "pending_verifications.json")
        for l2_row in l2_rows:
            iid = str(l2_row.get("industry_id") or "")
            milestones = [
                it.to_dict()
                for it in pv_queue.list(industry_id=iid, limit=10)
                if it.status not in TERMINAL_STATUSES
            ]
            l2_row["milestones"] = milestones
        l2_payload = {
            "schema_version": "cycle_l2_watched_v2",
            "as_of_date": resolved_date,
            "generated_at": now_iso,
            "phase": phase,
            "count": len(l2_rows),
            "industries": {str(r["industry_id"]): r for r in l2_rows if r.get("industry_id")},
            "items": sorted(l2_rows, key=lambda x: float(x.get("sort_score") or 0), reverse=True),
        }
        atomic_write_json(self.l2_watched_path, l2_payload)

        # Update downstream compatibility ledgers cleanly
        self._sync_shadow_ledger(l2_rows, resolved_date, now_iso)
        compact_themes_current(project_root=self.project_root, l1_rows=l1_rows, as_of_date=resolved_date)
        self._write_second_wave_compat_stub(resolved_date, now_iso)
        self._write_reports(l1_payload=l1_payload, l2_payload=l2_payload, as_of_date=resolved_date)

        return {
            "as_of_date": resolved_date,
            "phase": phase,
            "seeded_history": needs_seed,
            "sync_bars": sync_summary,
            "l1_track_count": len(l1_rows),
            "l2_watched_count": len(l2_rows),
            "stage_counts": l1_payload["stage_counts"],
            "weekly_delta_refreshed": len(delta_updates),
            "transitions_logged": transitions_logged,
            "track_cards_written": cards_written,
            "v4_ready_date": v4_ready,
            "hf_sync": hf_sync,
            "params_hash": l1_payload["params_hash"],
            "forward_log": forward,
        }

    def promote_to_watch(self, track_name: str) -> dict[str, Any]:
        """Promote an L1 track into L2 WatchRegistry (or resume if archived) and refresh L1/L2 views."""
        clean_name = str(track_name or "").strip()
        if not clean_name:
            raise ValueError("track_name is required")
        registry = WatchRegistry(self.opp_dir / "watch_registry.json")
        existing = registry.get(clean_name)
        if existing is not None:
            if existing.status == WatchStatus.ARCHIVED:
                rec = registry.resume(existing.industry_id)
            else:
                rec = existing
            action = "existing_or_resumed"
        else:
            rec = registry.add(clean_name)
            action = "added"

        archive_legacy_verifications_and_seed_milestones(
            project_root=self.project_root,
            as_of_date=date.today().isoformat(),
        )
        run_res = self.run_daily(
            phase="promote_watch",
            with_weekly_delta=False,
            with_weekly_delta_auto=False,
            use_llm=False,
        )
        return {
            "action": action,
            "industry_id": rec.industry_id,
            "industry_name": rec.industry_name,
            "status": rec.status.value,
            "run": run_res,
        }

    def refresh_weekly_delta_for_industry(
        self,
        industry_id_or_name: str,
        *,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """Run on-demand weekly Delta review for a single L2 industry from :8766 cockpit."""
        registry = WatchRegistry(self.opp_dir / "watch_registry.json")
        rec = registry.get(industry_id_or_name)
        if rec is None:
            raise KeyError(f"Industry not found: {industry_id_or_name}")
        if not self.l2_watched_path.exists():
            self.run_daily(with_weekly_delta=False, use_llm=False)
        l2 = json.loads(self.l2_watched_path.read_text(encoding="utf-8-sig"))
        row = (l2.get("industries") or {}).get(rec.industry_id)
        if not row:
            self.run_daily(with_weekly_delta=False, use_llm=False)
            l2 = json.loads(self.l2_watched_path.read_text(encoding="utf-8-sig"))
            row = (l2.get("industries") or {}).get(rec.industry_id) or {}
        as_of = str(l2.get("as_of_date") or date.today().isoformat())
        tracks = self.build_universe()
        tdef = tracks.get(rec.industry_name) or TrackDefinition(
            name=rec.industry_name,
            codes=[],
            archetype=CycleArchetype.SECULAR,
            is_watched=True,
            industry_id=rec.industry_id,
            aliases=[rec.industry_name],
        )
        delta = run_weekly_delta_for_track(
            project_root=self.project_root,
            config_path=self.config_path,
            track=tdef,
            market_metrics=row.get("market") or {},
            f10_summary=row.get("f10") or {},
            info_summary=row.get("info") or {},
            stage=str(row.get("stage") or rec.cycle_stage or CycleStage.BOTTOM_CLEARANCE.value),
            as_of_date=as_of,
            playbook_version=rec.playbook_version,
            use_llm=use_llm,
        )
        save_weekly_delta_results(self.project_root, {rec.industry_id: delta}, append_history=True)
        # Re-run fast daily pass to update stage/L2 JSON if falsification or rung changed
        self.run_daily(as_of_date=as_of, phase="delta_refresh", use_llm=False)
        return delta

    def _sync_shadow_ledger(self, l2_rows: list[dict[str, Any]], as_of_date: str, now_iso: str) -> None:
        industries: dict[str, Any] = {}
        stage_counts: Counter[str] = Counter()
        for r in l2_rows:
            iid = str(r.get("industry_id") or "")
            if not iid:
                continue
            opp_s = cycle_to_opportunity_stage(r["stage"]).value
            stage_counts[opp_s] += 1
            industries[iid] = {
                "schema_version": "stage_shadow_v2_cycle",
                "industry_id": iid,
                "industry_name": r["name"],
                "evaluation_as_of": as_of_date,
                "observed_stage": opp_s,
                "shadow_stage": opp_s,
                "shadow_reason": r["reason"],
                "cycle_stage": r["stage"],
                "cycle_stage_label": r["stage_label"],
                "expectation_rung": r["expectation_rung"],
                "shadow_scores": {"cycle_sort_score": r["sort_score"]},
                "would_change_stage": False,
                "recorded_at": now_iso,
            }
        payload = {
            "schema_version": "stage_shadow_v2_cycle",
            "generated_at": now_iso,
            "industries": industries,
            "stage_counts": dict(stage_counts),
            "observed_stage_counts": dict(stage_counts),
            "would_change_count": 0,
        }
        atomic_write_json(self.opp_dir / "stage_shadow_latest.json", payload)

    def _write_second_wave_compat_stub(self, as_of_date: str, now_iso: str) -> None:
        sw_dir = self.project_root / "data" / "runtime" / "second_wave"
        sw_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            sw_dir / "latest.json",
            {
                "schema_version": "cycle_v2_compat_stub",
                "status": "retired_in_cycle_v2",
                "note": "Short-term second_wave retired; Cycle V2 writes L1/L2 outputs under data/cycle/.",
                "as_of_date": as_of_date,
                "generated_at": now_iso,
                "candidates": [],
                "profiles": {},
            },
        )

    def _write_reports(
        self,
        *,
        l1_payload: dict[str, Any],
        l2_payload: dict[str, Any],
        as_of_date: str,
    ) -> None:
        opp_day = self.reports_root / "opportunity" / as_of_date
        opp_day.mkdir(parents=True, exist_ok=True)
        daily_day = self.reports_root / "daily" / as_of_date
        daily_day.mkdir(parents=True, exist_ok=True)

        # L2 opportunity report
        lines = [
            f"# ThemeFlow Cycle V3 自选行业周期追踪日报 ({as_of_date})",
            "",
            f"- 跟踪行业数: {l2_payload['count']} | 全市场 MA60 宽度: {l1_payload['mkt_breadth60']*100:.1f}% | 主基准: 全市场真市值前5龙头等权 (辅看沪深300)",
            f"- 阶段统计: {json.dumps(l1_payload['stage_counts'], ensure_ascii=False)}",
            "",
            "| 行业 | 类型 | 周期阶段 | 连续周 | 预期阶梯 | RS20(中军/沪深300) | RS60(中军) | 3Y拥挤/位置 | F10(毛利/营收/CapEx) | 判定说明 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in l2_payload["items"]:
            mkt = row["market"]
            f10 = row["f10"]
            rs20_l = float(mkt.get("rs20_vs_lead", mkt.get("rs20") or 0.0))
            rs20_c = float(mkt.get("rs20_vs_csi300") or 0.0)
            rs60_l = float(mkt.get("rs60_vs_lead", mkt.get("rs60") or 0.0))
            cr3 = float(mkt.get("crowd_pct_3y", mkt.get("crowd_pct_250d") or 0.0))
            cap_txt = _fmt_pct(f10.get('median_capex_yoy'), 0) if f10.get("has_capex_sample") else "-"
            f10_txt = f"GM{_fmt_pts(f10.get('median_gm_change'), 1)} / Rev{_fmt_pct(f10.get('median_rev_yoy'), 0)} / CapEx{cap_txt}"
            lines.append(
                f"| {row['name']} | {row['archetype']} | {row['stage_label']} | {row['weeks_in_stage']}w | "
                f"{row['expectation_rung']} | {rs20_l*100:+.1f}% / {rs20_c*100:+.1f}% | {rs60_l*100:+.1f}% | "
                f"{cr3*100:.0f}% / {mkt['px_pct_3y']*100:.0f}% | {f10_txt} | {row['reason']} |"
            )
            delta = row.get("weekly_delta") or {}
            info = row.get("info") or {}
            ind_lines = [
                f"# {row['name']} ({row['industry_id']}) - {as_of_date}",
                "",
                f"- **周期阶段**: {row['stage_label']} (`{row['stage']}`)，已持续 {row['weeks_in_stage']} 周",
                f"- **预期阶梯**: {row['expectation_rung_label']}",
                f"- **双基准超额**: 相对真市值龙头 RS20={rs20_l*100:+.1f}% / RS60={rs60_l*100:+.1f}% | 相对沪深300 RS20={rs20_c*100:+.1f}%",
                f"- **F10 原生三表 ({f10.get('latest_period') or '-'})**: {f10['f10_role_label']} (单季毛利率同比={_fmt_pts(f10.get('median_gm_change'), 2)}pct, 单季营收YoY={_fmt_pct(f10.get('median_rev_yoy'), 1)}, 盈利扩散变动={_fmt_pct(f10.get('diff_chg'), 1)}, CapEx={cap_txt})",
                f"- **L2 信息流**: 30日研报 {info.get('report_count_30d', 0)} 篇 (前30日 {info.get('report_count_prev30', 0)} 篇), 信号多头占比 {float(info.get('signal_bull_ratio_30d') or 0)*100:.0f}%",
                f"- **周度 Delta**: {delta.get('delta_summary') or row['reason']}",
                "",
                "## 核心中军前5对照 (V4.1 纯度×容量×相关性综合甄选，不含买卖点)",
                "",
                "| 代码 | 名称 | 流通市值(亿) | 20日日均成交(亿) | 纯度/指数权重 | 板块相关性(ρ) | 来源 | RS20(vs中军) | RS60(vs中军) | 最新净利YoY |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
            for ld in row.get("core_leaders") or []:
                yoy_txt = f"{ld['latest_np_yoy']*100:+.1f}%" if ld.get("latest_np_yoy") is not None else "-"
                if ld.get("zygc_pct") is not None:
                    pur_txt = f"营{ld['zygc_pct']:.0f}%"
                elif ld.get("purity_pct") is not None:
                    pur_txt = f"纯{ld['purity_pct']:.0f}%"
                else:
                    pur_txt = "-"
                if ld.get("csi_weight_pct"):
                    pur_txt = f"{pur_txt}/CSI{ld['csi_weight_pct']:.1f}%" if pur_txt != "-" else f"CSI{ld['csi_weight_pct']:.1f}%"
                corr_txt = f"{ld['corr_self']:+.2f}" if ld.get("corr_self") is not None else "-"
                tag_txt = str(ld.get("purity_tag") or "-")
                ind_lines.append(
                    f"| {ld['code']} | {ld['name']} | {ld.get('mcap_yi', 0):.1f} | {ld['amt20_yi']:.1f} | {pur_txt} | {corr_txt} | {tag_txt} | {ld['rs20']*100:+.1f}% | {ld['rs60']*100:+.1f}% | {yoy_txt} |"
                )
            (opp_day / f"{row['industry_id']}.md").write_text("\n".join(ind_lines) + "\n", encoding="utf-8")

        (opp_day / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

        # L1 daily report
        dlines = [
            f"# ThemeFlow Cycle V3 全市场行业周期雷达 ({as_of_date})",
            "",
            f"- 覆盖标准赛道: {l1_payload['total_tracks']} | 加载个股: {l1_payload['stocks_loaded']} | 全市场MA60宽度: {l1_payload['mkt_breadth60']*100:.1f}%",
            f"- 主基准: 全市场真市值前5龙头等权 (剥离小微盘风格) | 7阶段分布: {json.dumps(l1_payload['stage_counts'], ensure_ascii=False)}",
            "",
            "## 高位预期兑现 / 拥挤离场预警（一级硬风控）",
            "| 赛道 | 类型 | 3Y拥挤 | 3Y位置 | RS60(中军) | F10毛利/CapEx | 预警理由 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in l1_payload["boards"]["priced_in"][:15]:
            mkt = row["market"]
            f10 = row["f10"]
            cr3 = float(mkt.get("crowd_pct_3y", mkt.get("crowd_pct_250d") or 0.0))
            dlines.append(
                f"| {row['name']} | {row['archetype']} | {cr3*100:.0f}% | {mkt['px_pct_3y']*100:.0f}% | "
                f"{float(mkt.get('rs60_vs_lead', mkt.get('rs60') or 0.0))*100:+.1f}% | "
                f"GM{_fmt_pts(f10.get('median_gm_change'), 1)}/CapEx{_fmt_pct(f10.get('median_capex_yoy'), 0)} | {row['reason']} |"
            )
        dlines.extend([
            "",
            "## 周期/成长分治反转观察池 TOP15",
            "| 赛道 | 类型 | 评分 | RS20(中军/300) | 3Y拥挤 | 3Y位置 | F10毛利/营收 | 触发理由 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for row in l1_payload["boards"]["early_inflection"][:15]:
            mkt = row["market"]
            f10 = row["f10"]
            cr3 = float(mkt.get("crowd_pct_3y", mkt.get("crowd_pct_250d") or 0.0))
            dlines.append(
                f"| {row['name']} | {row['archetype']} | {row['sort_score']:.1f} | "
                f"{float(mkt.get('rs20_vs_lead', mkt.get('rs20') or 0.0))*100:+.1f}% / {float(mkt.get('rs20_vs_csi300') or 0.0)*100:+.1f}% | "
                f"{cr3*100:.0f}% | {mkt['px_pct_3y']*100:.0f}% | "
                f"GM{_fmt_pts(f10.get('median_gm_change'), 1)}/Rev{_fmt_pct(f10.get('median_rev_yoy'), 0)} | {row['reason']} |"
            )
        (daily_day / "report.md").write_text("\n".join(dlines) + "\n", encoding="utf-8")

    def run_backtest_pit(
        self,
        *,
        start_date: str = "2019-07-01",
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Run full PIT historical forward-return validation with dual benchmarks & 91d independent-event dedup."""
        import numpy as np

        dates, bench_close, _ = load_benchmark_series(market_root=self.market_root, as_of_date=end_date, min_date="2016-06-01")
        resolved_end = end_date or (dates[-1] if dates else "")
        # Strict PIT backtest isolation: disable 2026 CSI snapshot & only allow ZYGC disclosed before start_date
        tracks = self.build_universe(as_of_date=start_date, is_backtest=True)
        eval_dates = _sample_weekly_eval_dates(dates, start_date, resolved_end)
        f10_g = F10Gauge(self.f10_root, cache_dir=self.cycle_dir)
        ms = MarketStructureEngine(
            project_root=self.project_root,
            market_root=self.market_root,
            f10_root=self.f10_root,
            min_date="2016-06-01",
        ).compute_all(
            tracks,
            as_of_date=resolved_end,
            eval_dates=eval_dates,
            use_playbook_priority=False,
            bvps_pit=f10_g.bvps_pit_series(),
        )
        info_a = LeadingInfoAnalyzer(self.info_root, project_root=self.project_root)

        date_to_idx = {d: i for i, d in enumerate(ms["dates"])}
        bm_cap = ms["bm_cap_lead_idx"]
        bm_ew = ms["bm_ew_idx"]
        states: dict[str, TrackStateRecord] = {}
        last_indep_date: dict[tuple[str, str], date] = {}

        # Buckets: mode ("all_weeks" | "indep_entry_91d") -> benchmark ("vs_cap_lead" | "vs_ew" | "vs_csi300") -> stage -> horizon -> list
        modes = ("all_weeks", "indep_entry_91d")
        bms = ("vs_cap_lead", "vs_ew", "vs_csi300")
        buckets = {
            m: {b: {s.value: {20: [], 40: [], 60: []} for s in CycleStage} for b in bms}
            for m in modes
        }

        for hd in eval_dates:
            t_idx = date_to_idx.get(hd)
            if t_idx is None:
                continue
            wk = _week_key(hd)
            d_obj = date.fromisoformat(hd)
            for name, tdef in tracks.items():
                tr = ms["tracks"].get(name)
                if not tr or t_idx not in tr["snapshots"]:
                    continue
                mkt = tr["snapshots"][t_idx]
                rec = states.setdefault(name, TrackStateRecord(name=name))
                bt_members = (tr.get("member_codes_by_t") or {}).get(t_idx) or tr.get("member_codes") or tdef.codes
                bt_leaders = (tr.get("leader_codes_by_t") or {}).get(t_idx)
                f10_s = f10_g.evaluate_sector(
                    bt_members,
                    hd,
                    include_forecasts=False,
                    leader_codes=bt_leaders,
                    track_name=name,
                    archetype=tdef.archetype.value,
                )
                info_s = info_a.analyze_track(tdef, as_of_date=hd, f10_summary=f10_s, market_metrics=mkt, include_reports=False)
                step = evaluate_cycle_step(rec, archetype=tdef.archetype, market=mkt, f10=f10_s, info=info_s, week_key=wk, as_of_date=hd)
                st_name = step["stage"]
                cap_idx = tr["cap_lead_idx"]
                ew_idx = tr["ew_idx"]

                is_indep = False
                if step["stage_changed"]:
                    prev_d = last_indep_date.get((name, st_name))
                    if prev_d is None or (d_obj - prev_d).days >= 91:
                        last_indep_date[(name, st_name)] = d_obj
                        is_indep = True

                for h in (20, 40, 60):
                    if t_idx + h < len(ms["dates"]):
                        ex_cap = float((cap_idx[t_idx + h] / cap_idx[t_idx] - 1.0) - (bm_cap[t_idx + h] / bm_cap[t_idx] - 1.0))
                        ex_ew = float((ew_idx[t_idx + h] / ew_idx[t_idx] - 1.0) - (bm_ew[t_idx + h] / bm_ew[t_idx] - 1.0))
                        ex_csi = float((cap_idx[t_idx + h] / cap_idx[t_idx] - 1.0) - (ms["bench_close"][t_idx + h] / ms["bench_close"][t_idx] - 1.0))
                        buckets["all_weeks"]["vs_cap_lead"][st_name][h].append(ex_cap)
                        buckets["all_weeks"]["vs_ew"][st_name][h].append(ex_ew)
                        buckets["all_weeks"]["vs_csi300"][st_name][h].append(ex_csi)
                        if is_indep:
                            buckets["indep_entry_91d"]["vs_cap_lead"][st_name][h].append(ex_cap)
                            buckets["indep_entry_91d"]["vs_ew"][st_name][h].append(ex_ew)
                            buckets["indep_entry_91d"]["vs_csi300"][st_name][h].append(ex_csi)

        def _summarize(b_map: dict[str, dict[int, list[float]]]) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for st_k, hmap in b_map.items():
                out[st_k] = {}
                for h, vals in hmap.items():
                    arr = np.array(vals, dtype=np.float64)
                    out[st_k][f"T+{h}"] = {
                        "n": int(len(arr)),
                        "win_rate": round(float(np.mean(arr > 0)) * 100.0, 2) if len(arr) else None,
                        "mean_excess_pct": round(float(np.mean(arr)) * 100.0, 2) if len(arr) else None,
                        "median_excess_pct": round(float(np.median(arr)) * 100.0, 2) if len(arr) else None,
                    }
            return out

        return {
            "schema_version": "cycle_v3_pit_backtest",
            "start_date": start_date,
            "end_date": resolved_end,
            "weeks": len(eval_dates),
            "tracks": len(ms["tracks"]),
            "f10_data_source": f10_g.data_source,
            "f10_load_errors": f10_g.load_errors,
            "results_indep_entry_91d": {b: _summarize(buckets["indep_entry_91d"][b]) for b in bms},
            "results_all_weeks": {b: _summarize(buckets["all_weeks"][b]) for b in bms},
            "results": _summarize(buckets["indep_entry_91d"]["vs_cap_lead"]),
        }


def _build_l1_payload(
    *,
    as_of_date: str,
    phase: str,
    mkt_breadth60: float,
    stocks_loaded: int,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    counts = Counter(str(r["stage"]) for r in rows)
    ordered_counts = {st.value: int(counts.get(st.value, 0)) for st in CycleStage}

    def _pick(stages: set[str]) -> list[dict[str, Any]]:
        matched = [r for r in rows if r["stage"] in stages]
        matched.sort(key=lambda x: (float(x.get("sort_score") or 0), float(x["market"].get("rs20") or 0)), reverse=True)
        return matched

    early = _pick({CycleStage.EARLY_INFLECTION.value})
    expansion = _pick({CycleStage.EXPECTATION_EXPANSION.value, CycleStage.TREND_SUSTAINING.value})
    cooling = _pick({CycleStage.TREND_COOLING.value})
    priced_in = _pick({CycleStage.EXPECTATION_PRICED_IN.value})
    falsified = _pick({CycleStage.FALSIFIED.value})
    all_sorted = sorted(rows, key=lambda x: (bool(x.get("is_watched")), float(x.get("sort_score") or 0)), reverse=True)

    return {
        "schema_version": "cycle_l1_radar_v2",
        "as_of_date": as_of_date,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "phase": phase,
        "total_tracks": len(rows),
        "stocks_loaded": stocks_loaded,
        "mkt_breadth60": round(float(mkt_breadth60), 4),
        "stage_counts": ordered_counts,
        "stage_labels": CYCLE_STAGE_LABELS,
        "boards": {
            "early_inflection": early,
            "expansion_sustaining": expansion,
            "cooling": cooling,
            "priced_in": priced_in,
            "falsified": falsified,
        },
        "tracks": all_sorted,
    }
