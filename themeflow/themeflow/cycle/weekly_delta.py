from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from themeflow.core.archive import append_jsonl, atomic_write_json, read_jsonl
from themeflow.cycle.models import CycleStage, ExpectationRung, TrackDefinition

HIGH_THRESHOLD_CATALYST_KEYWORDS: tuple[str, ...] = (
    "涨价",
    "提价",
    "调价",
    "报价上调",
    "订单",
    "中标",
    "排产",
    "加单",
    "满产",
    "资本开支",
    "capex",
    "减产",
    "停产",
    "出清",
    "反内卷",
    "产能去化",
    "断供",
    "获批",
    "临床",
    "license",
    "bd",
    "专项",
    "补贴",
    "预增",
    "扭亏",
    "自建电厂",
    "燃气轮机",
    "变压器",
    "猪价",
    "能繁",
)

COUNTER_KEYWORDS: tuple[str, ...] = (
    "产能过剩",
    "跌价",
    "降价",
    "取消",
    "暂停",
    "终止",
    "失败",
    "砍单",
    "退市",
    "处罚",
    "低于预期",
    "大幅下滑",
    "扩产过快",
)


def _week_key(as_of_date: str) -> str:
    d = date.fromisoformat(as_of_date)
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def load_playbook_for_industry(project_root: Path, industry_id: str, playbook_version: str | None) -> dict[str, Any]:
    """Load latest/active playbook payload for a watched industry."""
    if not industry_id:
        return {}
    base = project_root / "data" / "opportunity" / "playbooks" / industry_id
    if playbook_version:
        fp = base / "versions" / f"{playbook_version}.json"
        if fp.exists():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8-sig"))
                return raw.get("playbook", raw) if isinstance(raw, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}
    versions_dir = base / "versions"
    if versions_dir.exists():
        candidates = sorted(versions_dir.glob("*.json"))
        if candidates:
            try:
                raw = json.loads(candidates[-1].read_text(encoding="utf-8-sig"))
                return raw.get("playbook", raw) if isinstance(raw, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}
    return {}


def collect_high_threshold_tg_items(
    project_root: Path,
    *,
    industry_id: str,
    aliases: list[str],
    playbook: dict[str, Any],
    as_of_date: str,
    lookback_days: int = 10,
) -> tuple[int, list[dict[str, Any]]]:
    """Extract only high-threshold industry catalysts from recent TG / evidence streams."""
    try:
        end_d = date.fromisoformat(as_of_date)
    except ValueError:
        return 0, []
    start_s = (end_d - timedelta(days=lookback_days)).isoformat()

    alias_terms: list[str] = list(aliases)
    for kw in playbook.get("keywords") or []:
        if isinstance(kw, dict) and str(kw.get("term") or "").strip():
            alias_terms.append(str(kw["term"]).strip())
    for syn in playbook.get("synonyms") or []:
        if isinstance(syn, dict) and str(syn.get("term") or "").strip():
            alias_terms.append(str(syn["term"]).strip())
    exclusions = {str(x).strip().casefold() for x in (playbook.get("exclusions") or []) if str(x).strip()}
    match_terms = [t.casefold() for t in dict.fromkeys(alias_terms) if len(t.strip()) >= 2]

    matched_raw_count = 0
    high_items: list[dict[str, Any]] = []
    seen_texts: set[str] = set()

    # 1. Check existing evidence_units.jsonl scoped to this industry_id within window
    ev_path = project_root / "data" / "opportunity" / "evidence_units.jsonl"
    if ev_path.exists():
        for row in read_jsonl(ev_path):
            if not isinstance(row, dict):
                continue
            if industry_id and str(row.get("industry_id") or "") != industry_id:
                continue
            ev_day = str(row.get("event_time") or row.get("available_at") or "")[:10]
            if not ev_day or ev_day < start_s or ev_day > as_of_date:
                continue
            text = " ".join(
                str(row.get(k) or "") for k in ("title", "summary", "claim", "text")
            ).strip()
            if not text:
                continue
            matched_raw_count += 1
            low = text.casefold()
            if any(ex in low for ex in exclusions):
                continue
            hits = [k for k in HIGH_THRESHOLD_CATALYST_KEYWORDS if k in low]
            counter_hits = [k for k in COUNTER_KEYWORDS if k in low]
            if hits or counter_hits:
                sig = text[:80]
                if sig not in seen_texts:
                    seen_texts.add(sig)
                    high_items.append({
                        "date": ev_day,
                        "source": str(row.get("source_family") or "evidence"),
                        "text": text[:220],
                        "catalysts": hits[:4],
                        "counters": counter_hits[:3],
                    })

    # 2. Check recent fetched telegram raw jsonl/json files (read-only) across data/telegram AND configured news sources
    tg_dirs: list[Path] = [project_root / "data" / "telegram"]
    cfg_fp = project_root / "configs" / "themeflow.json"
    if cfg_fp.exists():
        try:
            cfg_raw = json.loads(cfg_fp.read_text(encoding="utf-8-sig"))
            for src in cfg_raw.get("human_pre_review_news_sources") or []:
                sp = Path(str(src))
                if sp.exists() and sp not in tg_dirs:
                    tg_dirs.append(sp)
            info_r = cfg_raw.get("info_root") or (cfg_raw.get("paths") or {}).get("info_root")
            if info_r:
                ir_tg = Path(str(info_r)) / "telegram_messages"
                if ir_tg.exists() and ir_tg not in tg_dirs:
                    tg_dirs.append(ir_tg)
        except (OSError, json.JSONDecodeError):
            pass

    def _scan_msg_record(msg: dict[str, Any], source_tag: str) -> None:
        nonlocal matched_raw_count
        m_day = str(msg.get("date") or msg.get("published_at") or msg.get("created_at") or msg.get("time") or "")[:10]
        if not m_day or m_day < start_s or m_day > as_of_date:
            return
        text = str(msg.get("text") or msg.get("message") or msg.get("content") or msg.get("summary_cn") or "").strip()
        if not text:
            return
        low = text.casefold()
        if not any(term in low for term in match_terms):
            return
        if any(ex in low for ex in exclusions):
            return
        matched_raw_count += 1
        hits = [k for k in HIGH_THRESHOLD_CATALYST_KEYWORDS if k in low]
        counter_hits = [k for k in COUNTER_KEYWORDS if k in low]
        if hits or counter_hits:
            sig = text[:80]
            if sig not in seen_texts:
                seen_texts.add(sig)
                high_items.append({
                    "date": m_day,
                    "source": source_tag,
                    "text": text[:220],
                    "catalysts": hits[:4],
                    "counters": counter_hits[:3],
                })

    if match_terms:
        for tdir in tg_dirs:
            if not tdir.exists():
                continue
            for fp in sorted(tdir.rglob("*.jsonl"))[-6:]:
                if "session" in fp.name.lower():
                    continue
                try:
                    lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()[-1500:]
                except OSError:
                    continue
                for ln in lines:
                    if not ln.strip():
                        continue
                    try:
                        msg = json.loads(ln)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict):
                        _scan_msg_record(msg, f"tg:{fp.stem}")
            # Also scan monthly archive JSON files matching current/previous month (e.g. Financial_Express_YYYY-MM.json)
            ym_keys = {as_of_date[:7], start_s[:7]}
            for fp in sorted(tdir.rglob("*.json")):
                if "session" in fp.name.lower() or not any(ym in fp.name for ym in ym_keys):
                    continue
                try:
                    raw_obj = json.loads(fp.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    continue
                items_list = raw_obj if isinstance(raw_obj, list) else (raw_obj.get("messages") if isinstance(raw_obj, dict) else None)
                if isinstance(items_list, list):
                    for msg in items_list[-2000:]:
                        if isinstance(msg, dict):
                            _scan_msg_record(msg, f"tg:{fp.stem}")

        # 3. Also pull high-importance hyty daily signals within [start_s, as_of_date]
        try:
            cfg_raw = json.loads(cfg_fp.read_text(encoding="utf-8-sig")) if cfg_fp.exists() else {}
            info_root_str = cfg_raw.get("info_root") or (cfg_raw.get("paths") or {}).get("info_root")
            sig_dir = Path(str(info_root_str)) / "signals" if info_root_str else None
            if sig_dir and sig_dir.exists():
                for fp in sorted(sig_dir.glob("*.json")):
                    if len(fp.stem) != 10 or fp.stem < start_s or fp.stem > as_of_date:
                        continue
                    raw_s = json.loads(fp.read_text(encoding="utf-8-sig"))
                    s_items = raw_s.get("signals", raw_s) if isinstance(raw_s, dict) else raw_s
                    if isinstance(s_items, list):
                        for s_it in s_items:
                            if isinstance(s_it, dict) and int(s_it.get("importance") or 1) >= 3:
                                _scan_msg_record({**s_it, "date": fp.stem}, f"hyty:{fp.stem}")
        except (OSError, json.JSONDecodeError):
            pass

    high_items.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    return matched_raw_count, high_items[:12]


def build_delta_context(
    *,
    project_root: Path,
    track: TrackDefinition,
    playbook: dict[str, Any],
    market_metrics: dict[str, Any],
    f10_summary: dict[str, Any],
    info_summary: dict[str, Any],
    stage: str,
    as_of_date: str,
) -> dict[str, Any]:
    """Build compact structured expectation-delta packet for an L2 watched track."""
    raw_tg_cnt, high_tg = collect_high_threshold_tg_items(
        project_root,
        industry_id=track.industry_id,
        aliases=track.aliases,
        playbook=playbook,
        as_of_date=as_of_date,
    )
    invalidators = [
        str(x.get("condition") or x.get("description") or x) if isinstance(x, dict) else str(x)
        for x in (playbook.get("invalidators") or [])
    ][:6]
    drivers = [
        f"{x.get('name', '')}: {x.get('description', '')}".strip(": ")
        for x in (playbook.get("drivers") or [])
        if isinstance(x, dict)
    ][:5]

    return {
        "industry_id": track.industry_id,
        "industry_name": track.name,
        "archetype": track.archetype.value,
        "as_of_date": as_of_date,
        "week_key": _week_key(as_of_date),
        "current_stage": stage,
        "market_structure": {
            "px_pct_3y": market_metrics.get("px_pct_3y"),
            "crowd_pct_3y": market_metrics.get("crowd_pct_3y"),
            "crowd_pct_250d": market_metrics.get("crowd_pct_250d"),
            "rs20_vs_lead": market_metrics.get("rs20_vs_lead", market_metrics.get("rs20")),
            "rs60_vs_lead": market_metrics.get("rs60_vs_lead", market_metrics.get("rs60")),
            "rs20_vs_csi300": market_metrics.get("rs20_vs_csi300"),
            "rs60_vs_csi300": market_metrics.get("rs60_vs_csi300"),
            "breadth_ma60": market_metrics.get("breadth_ma60"),
            "win_weeks_8w": market_metrics.get("win_weeks_8w"),
        },
        "f10_gauge": f10_summary,
        "hyty_info": {
            "expectation_rung": info_summary.get("expectation_rung"),
            "belief_rating": info_summary.get("belief_rating"),
            "belief_trend": info_summary.get("belief_trend"),
            "belief_summary": info_summary.get("belief_summary"),
            "recent_30d_net": info_summary.get("recent_30d_net"),
            "delta_vs_prev_30d": info_summary.get("delta_vs_prev_30d"),
            "signal_bull_count_30d": info_summary.get("signal_bull_count_30d"),
            "signal_bear_count_30d": info_summary.get("signal_bear_count_30d"),
            "signal_bull_ratio_30d": info_summary.get("signal_bull_ratio_30d"),
            "report_count_30d": info_summary.get("report_count_30d"),
            "report_count_prev30": info_summary.get("report_count_prev30"),
            "report_bull_ratio_30d": info_summary.get("report_bull_ratio_30d"),
            "report_surge": info_summary.get("report_surge"),
            "lead_catalyst_types": info_summary.get("lead_catalyst_types"),
            "recent_high_signals": info_summary.get("recent_high_signals", [])[:5],
            "recent_reports": info_summary.get("recent_reports", [])[:4],
        },
        "playbook_drivers": drivers,
        "playbook_invalidators": invalidators,
        "raw_tg_count": raw_tg_cnt,
        "high_threshold_tg_items": high_tg,
    }


def _deterministic_delta_fallback(ctx: dict[str, Any]) -> dict[str, Any]:
    hyty = ctx.get("hyty_info") or {}
    ms = ctx.get("market_structure") or {}
    f10 = ctx.get("f10_gauge") or {}
    high_tg = ctx.get("high_threshold_tg_items") or []

    rung = str(hyty.get("expectation_rung") or ExpectationRung.L0_NONE.value)
    cat_types = list(hyty.get("lead_catalyst_types") or [])
    pos_tg = [item for item in high_tg if item.get("catalysts")]
    neg_tg = [item for item in high_tg if item.get("counters")]

    if str(f10.get("f10_role") or "") != "HIGH_REALIZATION_WARNING" and pos_tg:
        for item in pos_tg:
            for c in item.get("catalysts") or []:
                if c in {"订单", "中标", "排产", "加单", "满产", "资本开支", "capex", "预增", "扭亏"}:
                    if rung in {ExpectationRung.L0_NONE.value, ExpectationRung.L1_NARRATIVE_POLICY.value, ExpectationRung.L2_CHANNEL_PRICE.value}:
                        rung = ExpectationRung.L3_ORDER_FORECAST.value
                elif c in {"涨价", "提价", "调价", "报价上调", "猪价"} and rung in {ExpectationRung.L0_NONE.value, ExpectationRung.L1_NARRATIVE_POLICY.value}:
                    rung = ExpectationRung.L2_CHANNEL_PRICE.value

    rs20 = float(ms.get("rs20_vs_lead") if ms.get("rs20_vs_lead") is not None else (ms.get("rs20") or 0.0))
    rs60 = float(ms.get("rs60_vs_lead") if ms.get("rs60_vs_lead") is not None else (ms.get("rs60") or 0.0))
    delta_30d = float(hyty.get("delta_vs_prev_30d") or 0.0)
    belief_trend = str(hyty.get("belief_trend") or "")
    rep_cnt = int(hyty.get("report_count_30d") or 0)
    rep_prev = int(hyty.get("report_count_prev30") or 0)
    sig_bull_ratio = hyty.get("signal_bull_ratio_30d")
    report_surge = bool(hyty.get("report_surge"))

    invalidator_hits: list[str] = []
    if len(neg_tg) >= 3 and (sig_bull_ratio is not None and float(sig_bull_ratio) < 0.35):
        invalidator_hits.append(f"高阈值负向产业事件({len(neg_tg)}条)且30日信号多头占比跌至{float(sig_bull_ratio)*100:.0f}%")

    # V3: Never trigger hard falsification solely on short-term price drop; require strong negative catalyst consensus
    falsified = bool(len(neg_tg) >= 4 and (sig_bull_ratio is not None and float(sig_bull_ratio) < 0.25) and rs60 < -0.05)
    if falsified:
        delta_dir = "falsified"
    elif report_surge or delta_30d > 0.5 or belief_trend in {"reversal_up", "uptrend"} or len(pos_tg) >= 2:
        delta_dir = "strengthening"
    elif len(neg_tg) >= 2 and delta_30d < -0.5:
        delta_dir = "weakening"
    else:
        delta_dir = "stable"

    confirmed: list[str] = []
    if cat_types:
        confirmed.append("先导催化: " + "、".join(cat_types[:3]))
    if pos_tg:
        confirmed.append(f"近10日高阈值电报/信号催化 {len(pos_tg)} 条")
    if rep_cnt > 0:
        confirmed.append(f"近30日行业研报 {rep_cnt} 篇 (上月 {rep_prev} 篇{'，密度骤增' if report_surge else ''})")
    if not confirmed:
        confirmed.append("本周暂无新增高阈值边际催化")

    ratio_txt = f"{float(sig_bull_ratio)*100:.0f}%" if sig_bull_ratio is not None else "-"
    summary = (
        f"预期阶梯={rung}，方向={delta_dir}；市值龙头RS20={rs20*100:+.1f}%/RS60={rs60*100:+.1f}%，"
        f"30日研报={rep_cnt}篇(前30日{rep_prev}篇)，信号多头占比={ratio_txt}，"
        f"高阈值催化={len(high_tg)}/{ctx.get('raw_tg_count', 0)}条。"
    )

    return {
        "industry_id": ctx["industry_id"],
        "industry_name": ctx["industry_name"],
        "as_of_date": ctx["as_of_date"],
        "week_key": ctx["week_key"],
        "source": "deterministic_fallback",
        "expectation_rung": rung,
        "delta_direction": delta_dir,
        "falsification_triggered": falsified,
        "falsification_reason": invalidator_hits[0] if falsified and invalidator_hits else None,
        "delta_summary": summary,
        "confirmed_catalysts": confirmed,
        "invalidator_hits": invalidator_hits,
        "milestone_progress": [
            f"机构信念: {hyty.get('belief_rating', '-')}/{belief_trend or '-'}",
            f"F10锚: {f10.get('f10_role_label', '-')}",
        ],
        "raw_matched_tg_count": int(ctx.get("raw_tg_count") or 0),
        "high_threshold_tg_count": len(high_tg),
        "reviewed_at": datetime.now(timezone.utc).astimezone().isoformat(),
    }


def _extract_json_block(text: str) -> dict[str, Any] | None:
    stripped = str(text or "").strip()
    if not stripped:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.S)
    candidate = fenced.group(1) if fenced else stripped
    if not candidate.startswith("{"):
        m = re.search(r"\{.*\}", candidate, flags=re.S)
        if not m:
            return None
        candidate = m.group(0)
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _build_llm_prompt(ctx: dict[str, Any]) -> str:
    return (
        "你是A股中长线行业周期研究员，只追踪产业周期反转、预期阶梯升级(L1->L4)与证伪条件。\n"
        "严格禁止给出任何个股技术面买卖点、目标价或止损位。\n"
        "请基于以下结构化数据包，判断该行业过去一周的「预期Delta」，严格输出一个JSON对象，字段必须包含：\n"
        "1. expectation_rung: 必须是 'L0_none' | 'L1_narrative_policy' | 'L2_channel_price' | 'L3_order_forecast' | 'L4_earnings_realized' 之一\n"
        "2. delta_direction: 必须是 'strengthening' | 'stable' | 'weakening' | 'falsified' 之一\n"
        "3. falsification_triggered: boolean，是否触发了Playbook核心证伪条款\n"
        "4. falsification_reason: string 或 null\n"
        "5. delta_summary: 80~160字中文客观总结本周预期边际变化\n"
        "6. confirmed_catalysts: 最多4条高阈值催化事实字符串数组\n"
        "7. invalidator_hits: 触发或逼近的反证风险字符串数组\n"
        "8. milestone_progress: 1~3条核心里程碑推进评估\n\n"
        f"数据包：\n{json.dumps(ctx, ensure_ascii=False, indent=2)}"
    )


def run_weekly_delta_for_track(
    *,
    project_root: Path | str,
    config_path: Path | str,
    track: TrackDefinition,
    market_metrics: dict[str, Any],
    f10_summary: dict[str, Any],
    info_summary: dict[str, Any],
    stage: str,
    as_of_date: str,
    playbook_version: str | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Evaluate weekly Delta for one watched industry, falling back deterministically if LLM unavailable."""
    proj = Path(project_root)
    playbook = load_playbook_for_industry(proj, track.industry_id, playbook_version)
    ctx = build_delta_context(
        project_root=proj,
        track=track,
        playbook=playbook,
        market_metrics=market_metrics,
        f10_summary=f10_summary,
        info_summary=info_summary,
        stage=stage,
        as_of_date=as_of_date,
    )
    fallback = _deterministic_delta_fallback(ctx)
    if not use_llm:
        return fallback

    try:
        from themeflow.llm.config_loader import load_llm_router

        routes_file = proj / "configs" / "llm_routes.json"
        if not routes_file.exists():
            routes_file = Path(config_path).parent / "llm_routes.json"
        router = load_llm_router(routes_file)
        resp = router.call(
            "cycle_weekly_delta",
            _build_llm_prompt(ctx),
            temperature=0.2,
            max_tokens=16384,
        )
        if not isinstance(resp, dict) or resp.get("dry_run"):
            return fallback
        choices = resp.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        # Explicitly read only content, never reasoning_content
        content = str(msg.get("content") or "").strip()
        parsed = _extract_json_block(content)
        if not parsed:
            return fallback

        valid_rungs = {r.value for r in ExpectationRung}
        valid_dirs = {"strengthening", "stable", "weakening", "falsified"}
        rung = str(parsed.get("expectation_rung") or fallback["expectation_rung"])
        if rung not in valid_rungs:
            rung = fallback["expectation_rung"]
        delta_dir = str(parsed.get("delta_direction") or fallback["delta_direction"]).lower()
        if delta_dir not in valid_dirs:
            delta_dir = fallback["delta_direction"]
        # V4 D8: the LLM may only *suggest* falsification; it never changes the stage by itself.
        llm_falsified = bool(parsed.get("falsification_triggered"))
        falsified = bool(fallback.get("falsification_triggered"))
        if delta_dir == "falsified" and not falsified:
            delta_dir = "weakening"

        return {
            "industry_id": ctx["industry_id"],
            "industry_name": ctx["industry_name"],
            "as_of_date": ctx["as_of_date"],
            "week_key": ctx["week_key"],
            "source": "llm",
            "expectation_rung": rung,
            "delta_direction": delta_dir,
            "falsification_triggered": falsified,
            "falsification_reason": fallback.get("falsification_reason") if falsified else None,
            "llm_falsification_suggested": llm_falsified,
            "llm_falsification_reason": str(parsed.get("falsification_reason") or "").strip() or None,
            "delta_summary": str(parsed.get("delta_summary") or fallback["delta_summary"]).strip()[:400],
            "confirmed_catalysts": [str(x)[:160] for x in (parsed.get("confirmed_catalysts") or fallback["confirmed_catalysts"])[:5]],
            "invalidator_hits": [str(x)[:160] for x in (parsed.get("invalidator_hits") or [])[:5]],
            "milestone_progress": [str(x)[:160] for x in (parsed.get("milestone_progress") or fallback["milestone_progress"])[:4]],
            "raw_matched_tg_count": int(ctx.get("raw_tg_count") or 0),
            "high_threshold_tg_count": len(ctx.get("high_threshold_tg_items") or []),
            "reviewed_at": datetime.now(timezone.utc).astimezone().isoformat(),
        }
    except Exception:
        return fallback


def load_weekly_delta_latest(project_root: Path | str) -> dict[str, Any]:
    fp = Path(project_root) / "data" / "opportunity" / "weekly_delta_latest.json"
    if not fp.exists():
        return {"industries": {}, "by_name": {}, "generated_at": None}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {"industries": {}, "by_name": {}, "generated_at": None}
    except (OSError, json.JSONDecodeError):
        return {"industries": {}, "by_name": {}, "generated_at": None}


def save_weekly_delta_results(
    project_root: Path | str,
    results_by_id: dict[str, dict[str, Any]],
    *,
    append_history: bool = True,
) -> dict[str, Any]:
    proj = Path(project_root)
    existing = load_weekly_delta_latest(proj)
    merged = dict(existing.get("industries") or {})
    merged.update(results_by_id)
    by_name = {
        str(v.get("industry_name") or ""): v
        for v in merged.values()
        if str(v.get("industry_name") or "").strip()
    }
    payload = {
        "schema_version": "cycle_weekly_delta_v1",
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "industries": merged,
        "by_name": by_name,
    }
    atomic_write_json(proj / "data" / "opportunity" / "weekly_delta_latest.json", payload)
    if append_history:
        hist_fp = proj / "data" / "opportunity" / "weekly_delta_history.jsonl"
        for item in results_by_id.values():
            append_jsonl(hist_fp, item)
    return payload
