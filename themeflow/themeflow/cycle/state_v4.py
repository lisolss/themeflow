"""ThemeFlow Cycle V4 P1 state machine: expectation-first reversal tracking.

Plan r3 section 4.2. Entry does NOT require F10; F10 is endorsement only (B layer).
Layers consumed per weekly checkpoint:
  E1  evidence.ExpectationEvidence.evaluate()   news corroboration / persistence / negative corroboration
  E2  evidence.ExpectationEvidence.belief_persistent()
  E3  expectation rung (leading_info)
  M   evidence.market_acceptance()             accept / neutral / reject
  B   F10 single-quarter endorsement count
Stages keep the V3 enum values; display names come from CYCLE_STAGE_LABELS.
"""
from __future__ import annotations

from typing import Any

from themeflow.cycle.models import (
    CYCLE_STAGE_LABELS,
    CycleArchetype,
    CycleStage,
    ExpectationRung,
    TrackStateRecord,
)

RUNG_ORDER = {
    ExpectationRung.L0_NONE.value: 0,
    ExpectationRung.L1_NARRATIVE_POLICY.value: 1,
    ExpectationRung.L2_CHANNEL_PRICE.value: 2,
    ExpectationRung.L3_ORDER_FORECAST.value: 3,
    ExpectationRung.L4_EARNINGS_REALIZED.value: 4,
}
M_LABEL = {"accept": "市场认可", "neutral": "市场未反应", "reject": "市场拒绝"}
ACTIVE = {
    CycleStage.EARLY_INFLECTION,
    CycleStage.EXPECTATION_EXPANSION,
    CycleStage.TREND_SUSTAINING,
    CycleStage.TREND_COOLING,
}
# plan r3 4.3: removal cool-down 8 weeks, early / cooling timeout 12 weeks, relative breakdown 12% vs entry
COOLDOWN_WEEKS = 8
EARLY_TIMEOUT_WEEKS = 12
COOLING_TIMEOUT_WEEKS = 12
REL_DRAWDOWN_EXIT = 0.12
SUSTAIN_ACCEPT_WEEKS = 4
SPREAD_SAT_FAMS = 3
SPREAD_SAT_CATS = 3

# V4.2 freeze integrity: single source of truth for all rule thresholds included in params_hash
GATE_CONSTANTS: dict[str, float] = {
    "cyclical_px": 0.50,
    "cyclical_crowd": 0.60,
    "cyclical_rel_px": 0.55,
    "cyclical_abs_px_cap": 0.78,
    "cyclical_rel_crowd": 0.65,
    "secular_px": 0.65,
    "secular_crowd": 0.78,
    "secular_rel_px": 0.68,
    "secular_abs_px_cap": 0.82,
    "defensive_px": 0.40,
    "defensive_crowd": 0.60,
    "defensive_rel_px": 0.55,
    "pb_block": 0.85,
    "pb_bonus_thr": 0.25,
    "pb_bonus": 0.05,
    "rel_turn_floor": 0.80,
    "rel_turn_cap": 0.50,
}

V3_OVERHEAT_CONSTANTS: dict[str, float] = {
    "exhaust_px": 0.70,
    "exhaust_crowd": 0.85,
    "exhaust_rs60": 0.10,
    "exhaust_rs120": 0.20,
    "exhaust_np_yoy": 0.25,
    "exhaust_rs20_max": 0.005,
    "supply_top_px": 0.65,
    "supply_top_crowd": 0.80,
    "supply_top_capex": 0.25,
}

F10_ENDORSE_CONSTANTS: dict[str, float] = {
    "diff_thr": 0.05,
    "secular_capex_up": 0.20,
    "secular_capex_down": -0.15,
    "cyclical_capex_up": -0.10,
    "cyclical_capex_down": 0.25,
    "leader_yoy_thr": 0.25,
    "agg_yoy_thr": 0.15,
    "fc_min_cnt": 2,
    "fc_pos_ratio": 0.60,
    "fc_neg_ratio": 0.30,
}

CERTAINTY_OVERHEAT_CONSTANTS: dict[str, float] = {
    "not_bottom_px": 0.40,
    "not_bottom_rel_px": 0.45,
    "gate_px": 0.65,
    "gate_crowd": 0.75,
    "heat_pct": 0.90,
    "bull_share": 0.90,
    "np_yoy": 0.25,
    "profit_diff": 0.70,
    "sym_crowd": 0.80,
    "sym_px": 0.70,
    "lagged_bull_min": 2,
    "lagged_rs20_max": -0.03,
    "min_symptoms": 3,
}


def frozen_state_constants() -> dict[str, Any]:
    """Return every state-machine & threshold constant so params_hash catches any silent rule edit."""
    return {
        "cooldown_weeks": COOLDOWN_WEEKS,
        "early_timeout_weeks": EARLY_TIMEOUT_WEEKS,
        "cooling_timeout_weeks": COOLING_TIMEOUT_WEEKS,
        "rel_drawdown_exit": REL_DRAWDOWN_EXIT,
        "sustain_accept_weeks": SUSTAIN_ACCEPT_WEEKS,
        "spread_sat_fams": SPREAD_SAT_FAMS,
        "spread_sat_cats": SPREAD_SAT_CATS,
        "gate": dict(GATE_CONSTANTS),
        "v3_overheat": dict(V3_OVERHEAT_CONSTANTS),
        "f10_endorse": dict(F10_ENDORSE_CONSTANTS),
        "certainty_overheat": dict(CERTAINTY_OVERHEAT_CONSTANTS),
    }


def _opt(val: Any) -> float | None:
    if val is None:
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if fv == fv else None


def position_gate(
    archetype: CycleArchetype,
    px: float | None,
    crowd: float | None,
    *,
    rel_px: float | None = None,
    pb_pct: float | None = None,
    rel_turnover: float | None = None,
) -> bool:
    """Reversal candidates must start from a low/unloved position (otherwise -> strength board).

    V4.2 upgrade:
    - When 5Y relative price percentile (`rel_px`) is provided, cyclical & secular tracks are
      evaluated on relative unlovedness (preventing bull-market blindness where lagging sectors
      drift above absolute 50%ile purely from market beta), while capping extreme absolute highs.
    - When `rel_turnover` (turnover_share / mcap_share) is < 0.80, the sector is objectively
      turning over below market-average intensity (ice cold, e.g. 白酒 at 0.29x), so its own-3Y
      crowding percentile is capped at 0.50 rather than falsely rejecting a cold bottom.
    - When PIT PB valuation percentile (`pb_pct`) is available, stretched valuations (>= 85%ile)
      are blocked and deep-value bottoms (<= 25%ile) grant a +0.05 relative position allowance.
    - Backward compatible: when `rel_px is None` and `pb_pct is None`, matches exact V4 rules.
    """
    if px is None or crowd is None:
        return False
    g = GATE_CONSTANTS
    if pb_pct is not None and pb_pct >= g["pb_block"]:
        return False
    eff_crowd = min(crowd, g["rel_turn_cap"]) if (rel_turnover is not None and rel_turnover < g["rel_turn_floor"]) else crowd
    val_bonus = g["pb_bonus"] if (pb_pct is not None and pb_pct <= g["pb_bonus_thr"]) else 0.0
    if archetype == CycleArchetype.CYCLICAL:
        if rel_px is not None:
            return (rel_px <= g["cyclical_rel_px"] + val_bonus) and (px <= g["cyclical_abs_px_cap"]) and (eff_crowd <= g["cyclical_rel_crowd"])
        return px <= g["cyclical_px"] and eff_crowd <= g["cyclical_crowd"]
    if archetype == CycleArchetype.DEFENSIVE:
        if rel_px is not None:
            return px <= g["defensive_px"] and rel_px <= g["defensive_rel_px"] and eff_crowd <= g["defensive_crowd"]
        return px <= g["defensive_px"] and eff_crowd <= g["defensive_crowd"]
    # SECULAR
    if rel_px is not None:
        return (rel_px <= g["secular_rel_px"] + val_bonus) and (px <= g["secular_abs_px_cap"]) and (eff_crowd <= g["secular_crowd"])
    return px <= g["secular_px"] and eff_crowd <= g["secular_crowd"]


def v3_overheat(
    market: dict[str, Any],
    f10: dict[str, Any],
    *,
    archetype: CycleArchetype | None = None,
) -> dict[str, Any]:
    """Plan r3 4.3 overheat path 1: exhaustion + cyclical supply-top (V4.2: supply_top restricted to CYCLICAL)."""
    c = V3_OVERHEAT_CONSTANTS
    px = _opt(market.get("px_pct_3y")) or 0.0
    crowd = _opt(market.get("crowd_pct_3y"))
    crowd = crowd if crowd is not None else (_opt(market.get("crowd_pct_250d")) or 0.0)
    rs20 = _opt(market.get("rs20_vs_lead")) or 0.0
    rs60 = _opt(market.get("rs60_vs_lead")) or 0.0
    rs120 = _opt(market.get("rs120_vs_lead")) or 0.0
    med_yoy = _opt(f10.get("agg_np_yoy"))
    if med_yoy is None:
        med_yoy = _opt(f10.get("median_np_yoy"))
    capex = _opt(f10.get("agg_capex_yoy")) if f10.get("has_capex_sample") else None
    if capex is None and f10.get("has_capex_sample"):
        capex = _opt(f10.get("median_capex_yoy"))
    exhaust = px >= c["exhaust_px"] and crowd >= c["exhaust_crowd"] and (
        rs60 >= c["exhaust_rs60"]
        or rs120 >= c["exhaust_rs120"]
        or (med_yoy is not None and med_yoy >= c["exhaust_np_yoy"] and rs20 <= c["exhaust_rs20_max"])
    )
    # V4.2 cognitive fix: CapEx expansion is a supply-glut top warning ONLY for cyclical industries,
    # NEVER for secular growth tracks (e.g. 光通信/AI expanding capacity for booming demand).
    is_cyclical_capex = archetype in (None, CycleArchetype.CYCLICAL) and f10.get("capex_applicable", True)
    supply_top = bool(
        is_cyclical_capex
        and px >= c["supply_top_px"]
        and crowd >= c["supply_top_crowd"]
        and capex is not None
        and capex >= c["supply_top_capex"]
    )
    why = []
    if exhaust:
        why.append(f"3年位置{px*100:.0f}%+相对拥挤{crowd*100:.0f}%+前期大涨")
    if supply_top:
        why.append(f"周期高位高拥挤+产能扩张CapEx{capex*100:+.0f}%")
    return {"triggered": bool(exhaust or supply_top), "why": why}


def f10_endorsement(
    f10: dict[str, Any],
    *,
    archetype: CycleArchetype = CycleArchetype.CYCLICAL,
) -> dict[str, Any]:
    """B-layer F10 endorsement with V4.2 archetype-aware CapEx, financial isolation & aggregate/leader basis."""
    fc = F10_ENDORSE_CONSTANTS
    gm_ok = bool(f10.get("gm_applicable", True))
    capex_ok = bool(f10.get("capex_applicable", True))
    gm = (_opt(f10.get("agg_gm_change")) if _opt(f10.get("agg_gm_change")) is not None else _opt(f10.get("median_gm_change"))) if gm_ok else None
    diff = _opt(f10.get("diff_chg"))
    capex = None
    if capex_ok and f10.get("has_capex_sample"):
        capex = _opt(f10.get("agg_capex_yoy"))
        if capex is None:
            capex = _opt(f10.get("median_capex_yoy"))
    ld_yoy = _opt(f10.get("leader_median_np_yoy"))
    agg_yoy = _opt(f10.get("agg_np_yoy"))
    fc_cnt = int(f10.get("forecast_count") or 0)
    pos_fc = _opt(f10.get("positive_forecast_ratio"))
    up, down = [], []
    if gm is not None:
        (up if gm > 0 else down if gm < 0 else []).append(f"毛利率{gm:+.1f}pct")
    if diff is not None:
        if diff >= fc["diff_thr"]:
            up.append(f"盈利扩散+{diff*100:.0f}pct")
        elif diff <= -fc["diff_thr"]:
            down.append(f"盈利扩散{diff*100:.0f}pct")
    if capex is not None:
        if archetype == CycleArchetype.SECULAR:
            # Secular growth: CapEx expansion validates demand visibility; sharp contraction warns demand slowdown
            if capex >= fc["secular_capex_up"]:
                up.append(f"成长扩产CapEx{capex*100:+.0f}%")
            elif capex <= fc["secular_capex_down"]:
                down.append(f"成长扩产放缓CapEx{capex*100:.0f}%")
        elif archetype == CycleArchetype.CYCLICAL:
            # Cyclical commodities: CapEx contraction = supply clearing; surge = future oversupply
            if capex <= fc["cyclical_capex_up"]:
                up.append(f"周期供给去化CapEx{capex*100:.0f}%")
            elif capex >= fc["cyclical_capex_down"]:
                down.append(f"周期扩产过快CapEx{capex*100:+.0f}%")
    if ld_yoy is not None and agg_yoy is not None:
        if ld_yoy >= fc["leader_yoy_thr"] and agg_yoy >= fc["agg_yoy_thr"]:
            up.append(f"中军与整体盈利同增({ld_yoy*100:+.0f}%)")
        elif ld_yoy <= -fc["leader_yoy_thr"] and agg_yoy <= -fc["agg_yoy_thr"]:
            down.append(f"中军与整体盈利双降({ld_yoy*100:.0f}%)")
    if fc_cnt >= int(fc["fc_min_cnt"]) and pos_fc is not None:
        if pos_fc >= fc["fc_pos_ratio"]:
            up.append(f"预告正面{pos_fc*100:.0f}%")
        elif pos_fc <= fc["fc_neg_ratio"]:
            down.append(f"预告负面{(1-pos_fc)*100:.0f}%")
    return {"up": up, "down": down, "score": len(up) - len(down)}


def certainty_overheat(
    *, px: float | None, crowd: float | None, e1: dict[str, Any], heat_pct: float | None,
    rung: str, f10: dict[str, Any], market: dict[str, Any],
) -> dict[str, Any]:
    """'Too much certainty' warning: non-bottom floor + gate (px>=0.65 or crowd>=0.75) then >= 3 of 6 symptoms."""
    co = CERTAINTY_OVERHEAT_CONSTANTS
    g = GATE_CONSTANTS
    pxv = px or 0.0
    cv_raw = crowd or 0.0
    rel_turn = _opt(market.get("rel_turnover_ratio"))
    cv = min(cv_raw, g["rel_turn_cap"]) if (rel_turn is not None and rel_turn < g["rel_turn_floor"]) else cv_raw
    rel_px = _opt(market.get("rel_px_pct_5y"))
    if rel_px is None:
        rel_px = _opt(market.get("rel_px_pct_3y"))
    # V4.2 bottom safety floor: high volume at a 3Y/5Y price bottom (e.g. 塑料 px=0%, 专用机械 px=9%)
    # is bottom chip turnover / capitulation awakening, NEVER "高位过热 / 预期打满"!
    not_at_bottom = pxv >= co["not_bottom_px"] or (rel_px is not None and rel_px >= co["not_bottom_rel_px"])
    gate = bool(not_at_bottom and (pxv >= co["gate_px"] or cv >= co["gate_crowd"]))
    agg_yoy = _opt(f10.get("agg_np_yoy"))
    med_yoy = agg_yoy if agg_yoy is not None else _opt(f10.get("median_np_yoy"))
    pdiff = _opt(f10.get("profit_diff"))
    rs20 = _opt(market.get("rs20_vs_lead"))
    symptoms: list[str] = []
    if heat_pct is not None and heat_pct >= co["heat_pct"]:
        symptoms.append("新闻热度处于高位")
    share = e1.get("bull_share_4w")
    if share is not None and share >= co["bull_share"] and not e1.get("neg_corroborated"):
        symptoms.append("利好一边倒")
    if RUNG_ORDER.get(rung, 0) >= 4 or (med_yoy is not None and med_yoy >= co["np_yoy"]) or (pdiff is not None and pdiff >= co["profit_diff"]):
        symptoms.append("业绩已明牌")
    if cv >= co["sym_crowd"]:
        symptoms.append(f"拥挤度{cv*100:.0f}%")
    if pxv >= co["sym_px"]:
        symptoms.append(f"3年位置{pxv*100:.0f}%")
    if int(e1.get("lagged_bull_10_28d") or 0) >= int(co["lagged_bull_min"]) and rs20 is not None and rs20 < co["lagged_rs20_max"]:
        symptoms.append("利好不涨")
    return {"gate": gate, "symptoms": symptoms, "triggered": bool(gate and len(symptoms) >= int(co["min_symptoms"]))}


def evaluate_cycle_step_v4(
    record: TrackStateRecord,
    *,
    archetype: CycleArchetype,
    market: dict[str, Any],
    f10: dict[str, Any],
    info: dict[str, Any],
    e1: dict[str, Any],
    e2: dict[str, Any],
    m_state: str,
    week_key: str,
    as_of_date: str,
    heat_pct: float | None = None,
    weekly_delta: dict[str, Any] | None = None,
    industry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    memo = record.memo if isinstance(record.memo, dict) else {}
    record.memo = memo
    prev_stage = record.stage
    is_new_week = week_key != record.last_eval_week

    px = _opt(market.get("px_pct_3y"))
    rel_px = _opt(market.get("rel_px_pct_5y"))
    if rel_px is None:
        rel_px = _opt(market.get("rel_px_pct_3y"))
    pb_pct = _opt(market.get("pb_pct_5y"))
    rel_turn = _opt(market.get("rel_turnover_ratio"))
    crowd = _opt(market.get("crowd_pct_3y"))
    if crowd is None:
        crowd = _opt(market.get("crowd_pct_250d"))
    rung = str(e1.get("unified_rung") or info.get("expectation_rung") or ExpectationRung.L0_NONE.value)
    rung_n = RUNG_ORDER.get(rung, 0)
    endorse = f10_endorsement(f10, archetype=archetype)
    gate_ok = position_gate(archetype, px, crowd, rel_px=rel_px, pb_pct=pb_pct, rel_turnover=rel_turn)

    e1_ok = bool(e1.get("corroborated"))
    e1_persist = bool(e1.get("persistent"))
    e2_persist = bool(e2.get("persistent"))
    neg2 = bool(e1.get("neg_corroborated_2w"))
    hist = list(e1.get("corroborated_hist") or [False, False, False])
    faded = (not any(hist)) and bool(e1.get("heat_below_baseline"))
    exp_now = e1.get("expansion") or {}

    # weekly streak counters (advance once per ISO week)
    if is_new_week:
        memo["m_accept_streak"] = int(memo.get("m_accept_streak") or 0) + 1 if m_state == "accept" else 0
        memo["m_weak_streak"] = int(memo.get("m_weak_streak") or 0) + 1 if m_state != "accept" else 0
    acc_streak = int(memo.get("m_accept_streak") or 0)
    weak_streak = int(memo.get("m_weak_streak") or 0)

    if is_new_week:
        eh = list(memo.get("e1_hist4") or [])
        eh.append(bool(e1_ok))
        memo["e1_hist4"] = eh[-4:]
    e1_recent = sum(1 for x in (memo.get("e1_hist4") or []) if x)

    # relative breakdown (plan r3 4.3 removal 3): both the equal-weight basket and the leaders vs BM_CAP_LEAD,
    # measured against the levels recorded at entry
    ld = _opt(market.get("ld_val"))
    ew = _opt(market.get("ew_val"))
    bm = _opt(market.get("bm_ld_val"))
    ld_rel = (ld / bm) if (ld and bm) else None
    ew_rel = (ew / bm) if (ew and bm) else None
    rel_dd = None
    if ld_rel is not None and ew_rel is not None and memo.get("entry_ld_rel") and memo.get("entry_ew_rel"):
        rel_dd = max(ld_rel / float(memo["entry_ld_rel"]) - 1.0, ew_rel / float(memo["entry_ew_rel"]) - 1.0)

    ind = industry or {}
    b_up = len(endorse["up"]) + len(ind.get("up") or [])
    b_down = len(endorse["down"]) + len(ind.get("down") or [])
    # display tier only (plan r3 4.3): A = accepted + any B-layer improvement, B = accepted, C = not yet reacted
    entry_ok = bool((e1_persist or (e1_ok and e2_persist)) and m_state != "reject")
    tier = None
    if entry_ok:
        tier = "A" if (m_state == "accept" and b_up >= 1) else ("B" if m_state == "accept" else "C")

    delta_is_llm = str((weekly_delta or {}).get("source") or "") == "llm"
    playbook_falsified = (not delta_is_llm) and (
        bool((weekly_delta or {}).get("falsification_triggered"))
        or str((weekly_delta or {}).get("delta_direction") or "").lower() == "falsified"
    )
    overheat = certainty_overheat(px=px, crowd=crowd, e1=e1, heat_pct=heat_pct, rung=rung, f10=f10, market=market)
    v3oh = v3_overheat(market, f10, archetype=archetype)
    overheat["v3"] = v3oh["why"]
    overheat["certainty"] = bool(overheat["triggered"])
    overheat["triggered"] = bool(overheat["triggered"] or v3oh["triggered"])

    next_stage = prev_stage
    notes: list[str] = []
    falsification_reason = record.falsification_reason

    def _remove(why: str) -> None:
        nonlocal next_stage, falsification_reason
        next_stage = CycleStage.FALSIFIED
        falsification_reason = why
        memo["cooldown_weeks"] = 0
        notes.append(f"剔除：{why}")

    if prev_stage in ACTIVE or prev_stage == CycleStage.EXPECTATION_PRICED_IN:
        if playbook_falsified:
            _remove("Playbook 硬性证伪条件触发")
        elif neg2 and m_state == "reject":
            _remove("负面消息连续2周互证 + 市场拒绝")
        elif rel_dd is not None and rel_dd <= -REL_DRAWDOWN_EXIT and not hist[0] and not hist[1]:
            _remove(f"等权与龙头相对基准均较进入时回撤≥{REL_DRAWDOWN_EXIT*100:.0f}% 且连续2周无利好互证")

    if next_stage == prev_stage:
        if prev_stage in ACTIVE and overheat["triggered"]:
            next_stage = CycleStage.EXPECTATION_PRICED_IN
            notes.append("过热预警：" + "、".join(overheat["v3"] + (overheat["symptoms"] if overheat["certainty"] else [])))
        elif prev_stage == CycleStage.FALSIFIED:
            if is_new_week:
                memo["cooldown_weeks"] = int(memo.get("cooldown_weeks") or 0) + 1
            if int(memo.get("cooldown_weeks") or 0) >= COOLDOWN_WEEKS:
                next_stage = CycleStage.BOTTOM_CLEARANCE
                falsification_reason = None
                notes.append("剔除冷却期结束，回到观察池")
        elif prev_stage == CycleStage.BOTTOM_CLEARANCE:
            if entry_ok and gate_ok and not overheat["triggered"]:
                next_stage = CycleStage.EARLY_INFLECTION
                memo.update({
                    "entry_date": as_of_date,
                    "entry_families": len(exp_now.get("families") or []),
                    "entry_categories": len(exp_now.get("categories") or []),
                    "entry_companies": len(exp_now.get("companies") or []),
                    "entry_rung": rung_n,
                    "entry_ld_rel": ld_rel,
                    "entry_ew_rel": ew_rel,
                })
                record.early_triggered_at = as_of_date
                notes.append(f"进入反转预期（{tier}档）：利好互证{'持续' if e1_persist else '单周'}"
                             + ("+信念持续" if e2_persist else "") + f"，{M_LABEL[m_state]}")
        elif prev_stage == CycleStage.EARLY_INFLECTION:
            cur_fams = len(exp_now.get("families") or [])
            cur_cats = len(exp_now.get("categories") or [])
            spread = (
                cur_fams > int(memo.get("entry_families") or 0)
                or cur_cats > int(memo.get("entry_categories") or 0)
                # V4.2 fix: prevent strongest entries (already >=3 families & >=3 categories) from deadlocking
                or (cur_fams >= SPREAD_SAT_FAMS and cur_cats >= SPREAD_SAT_CATS)
                or (int(memo.get("entry_companies") or 0) > 0
                    and len(exp_now.get("companies") or []) >= 1.5 * int(memo.get("entry_companies") or 0))
                or (int(memo.get("entry_companies") or 0) == 0 and len(exp_now.get("companies") or []) >= 2)
                or rung_n > int(memo.get("entry_rung") or 0)
            )
            if acc_streak >= 2 and spread and (e1_ok or e1_persist):
                next_stage = CycleStage.EXPECTATION_EXPANSION
                notes.append("反转确认：市场连续2周认可 + 预期向更多来源/类型/公司扩散")
            elif faded:
                next_stage = CycleStage.BOTTOM_CLEARANCE
                notes.append("降级：利好互证连续3周消失且热度回落")
            elif record.weeks_in_stage >= EARLY_TIMEOUT_WEEKS and is_new_week:
                next_stage = CycleStage.BOTTOM_CLEARANCE
                notes.append(f"降级：反转预期{EARLY_TIMEOUT_WEEKS}周未获确认")
        elif prev_stage == CycleStage.EXPECTATION_EXPANSION:
            if weak_streak >= 2 and not e1.get("neg_corroborated"):
                next_stage = CycleStage.TREND_COOLING
                memo["pre_cooling"] = prev_stage.value
                notes.append("休整：市场连续2周不再认可")
            elif acc_streak >= SUSTAIN_ACCEPT_WEEKS and e1_recent >= 2:
                next_stage = CycleStage.TREND_SUSTAINING
                notes.append(f"景气延续：市场连续{acc_streak}周认可，近4周有{e1_recent}周利好互证")
        elif prev_stage == CycleStage.TREND_SUSTAINING:
            if weak_streak >= 2 and not e1.get("neg_corroborated"):
                next_stage = CycleStage.TREND_COOLING
                memo["pre_cooling"] = prev_stage.value
                notes.append("休整：市场连续2周不再认可")
            elif b_down >= 2:
                next_stage = CycleStage.TREND_COOLING
                memo["pre_cooling"] = prev_stage.value
                memo["b_warn"] = as_of_date
                notes.append("休整（黄灯）：财报/行业数据≥2项恶化：" + "、".join((endorse["down"] + list(ind.get("down") or []))[:3]))
        elif prev_stage == CycleStage.TREND_COOLING:
            if acc_streak >= 2 and e1_recent >= 1:
                back = CycleStage(str(memo.get("pre_cooling") or CycleStage.TREND_SUSTAINING.value))
                next_stage = back if back in (CycleStage.EXPECTATION_EXPANSION, CycleStage.TREND_SUSTAINING) else CycleStage.TREND_SUSTAINING
                notes.append(f"休整结束：市场重新认可且利好互证仍在，回到{CYCLE_STAGE_LABELS[next_stage.value]}")
            elif record.weeks_in_stage >= COOLING_TIMEOUT_WEEKS and is_new_week:
                next_stage = CycleStage.BOTTOM_CLEARANCE
                notes.append(f"降级：休整{COOLING_TIMEOUT_WEEKS}周未恢复，回到观察池")
        elif prev_stage == CycleStage.EXPECTATION_PRICED_IN:
            if weak_streak >= 3 and m_state == "reject":
                _remove("过热预警后市场连续3周不认可并转为拒绝")
            elif (crowd is not None and crowd < 0.60) and (px is not None and px < 0.60):
                next_stage = CycleStage.TREND_COOLING
                memo["pre_cooling"] = CycleStage.TREND_SUSTAINING.value
                notes.append("过热消化：位置与拥挤度回落")

    stage_changed = next_stage is not prev_stage
    if stage_changed:
        record.prev_stage = prev_stage
        record.stage = next_stage
        record.weeks_in_stage = 1
        if next_stage not in ACTIVE and next_stage != CycleStage.EXPECTATION_PRICED_IN:
            for k in ("entry_ld_rel", "entry_ew_rel", "pre_cooling", "b_warn"):
                memo.pop(k, None)
    elif is_new_week or record.weeks_in_stage == 0:
        record.weeks_in_stage += 1
    record.falsification_reason = falsification_reason if next_stage == CycleStage.FALSIFIED else None
    record.last_eval_week = week_key
    record.last_eval_date = as_of_date

    # weekly change log versus last week's snapshot (no "维持当前周期阶段")
    snap = {"stage": next_stage.value, "tier": tier, "e1": e1_ok, "e1p": e1_persist, "m": m_state,
            "neg": bool(e1.get("neg_corroborated")), "e2": e2_persist}
    last = memo.get("snap") or {}
    changes: list[str] = list(notes)
    if last and not stage_changed:
        if last.get("e1p") != e1_persist:
            changes.append("利好互证转为持续" if e1_persist else "利好互证不再持续")
        elif last.get("e1") != e1_ok:
            changes.append("本周出现利好互证" if e1_ok else "本周利好互证消失")
        if last.get("m") != m_state:
            changes.append(f"{M_LABEL.get(str(last.get('m')), '')}→{M_LABEL[m_state]}")
        if last.get("neg") != snap["neg"]:
            changes.append("出现负面互证" if snap["neg"] else "负面互证消失")
        if last.get("e2") != e2_persist:
            changes.append("机构信念转为持续上修" if e2_persist else "机构信念上修中断")
    if is_new_week:
        memo["snap_prev"] = last
        memo["snap"] = snap
    reason = "；".join(changes) if changes else f"本周无变化（{CYCLE_STAGE_LABELS[next_stage.value]}第{record.weeks_in_stage}周）"

    strength = bool(
        next_stage == CycleStage.BOTTOM_CLEARANCE and not gate_ok and e1_persist and m_state == "accept"
        and not overheat["triggered"]
    )
    second_accel = bool(
        strength and archetype == CycleArchetype.SECULAR and rung_n >= 3
        and (e1.get("bull", {}).get("heat_ratio") or 0) >= 1.5
    )
    sort_score = _sort_score(next_stage, tier, e1, crowd, m_state, endorse["score"])

    return {
        "name": record.name,
        "archetype": archetype.value,
        "stage": next_stage.value,
        "stage_label": CYCLE_STAGE_LABELS[next_stage.value],
        "prev_stage": prev_stage.value,
        "stage_changed": stage_changed,
        "weeks_in_stage": record.weeks_in_stage,
        "reason": reason,
        "changes": changes,
        "falsification_reason": record.falsification_reason,
        "expectation_rung": rung,
        "tier": tier,
        "b_layer": {"up": endorse["up"] + list(ind.get("up") or []), "down": endorse["down"] + list(ind.get("down") or [])},
        "b_warn": memo.get("b_warn"),
        "position_gate_ok": gate_ok,
        "market_state": m_state,
        "market_state_label": M_LABEL[m_state],
        "e1_corroborated": e1_ok,
        "e1_persistent": e1_persist,
        "e1_neg_2w": neg2,
        "e2_persistent": e2_persist,
        "f10_endorse": endorse,
        "overheat": overheat,
        "rel_drawdown": round(rel_dd, 4) if rel_dd is not None else None,
        "is_true_overheat": bool(overheat["triggered"]),
        "is_strength": strength,
        "is_second_accel": second_accel,
        "is_bottom_awakening": False,
        "junk_pulse_only": False,
        "sort_score": sort_score,
        "breadth_ma60": _opt(market.get("breadth_ma60")),
        "engine": "v4",
    }


def _sort_score(stage: CycleStage, tier: str | None, e1: dict[str, Any], crowd: float | None, m_state: str, endorse: int) -> float:
    raw = {"A": 60.0, "B": 45.0, "C": 35.0}.get(tier or "", 20.0)
    hr = (e1.get("bull") or {}).get("heat_ratio")
    if hr:
        raw += max(0.0, min(15.0, (float(hr) - 1.0) * 10.0))
    raw += len((e1.get("expansion") or {}).get("families") or []) * 2.0
    if crowd is not None:
        raw += (1.0 - crowd) * 10.0
    raw += {"accept": 6.0, "neutral": 0.0, "reject": -10.0}[m_state]
    raw += max(-4.0, min(4.0, endorse * 2.0))
    if stage == CycleStage.EXPECTATION_PRICED_IN:
        raw -= 30.0
    if stage == CycleStage.FALSIFIED:
        raw -= 40.0
    return round(max(0.0, min(100.0, raw)), 2)
