from __future__ import annotations

from typing import Any

from themeflow.cycle.models import (
    CYCLE_STAGE_LABELS,
    CycleArchetype,
    CycleStage,
    ExpectationRung,
    TrackStateRecord,
)


def _opt(val: Any) -> float | None:
    if val is None:
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if fv == fv else None


def evaluate_cycle_step(
    record: TrackStateRecord,
    *,
    archetype: CycleArchetype,
    market: dict[str, Any],
    f10: dict[str, Any],
    info: dict[str, Any],
    week_key: str,
    as_of_date: str,
    weekly_delta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Advance or confirm V3 reversible 7-stage cycle state for a single track.

    V3 empirical upgrades (validated over 2018-2026 PIT Top-5 Float Market-Cap Leaders):
      1. Removed proven negative-alpha traps:
         - down_day_win_rate_20d (8.5y cross-sectional RankIC -0.048 to -0.089 defensive bond trap)
         - vol_wakeup_ratio 1.15-3.0 (OOS 35.9% / IS 21.1% retail pulse trap)
         - Short-term price-crash falsification (rs20 < -5.5% / -8% sells into oversold rebounds)
      2. Archetype-split entry (V3_F):
         - Cyclical: low 3Y crowding (<=42%) + low-to-mid 3Y price (<=50%) + margin/CapEx/diffusion turn
         - Secular: non-overheated crowding (<=78%) + margin & revenue/diffusion expansion
      3. Late-stage exhaustion exit (TRUE_EXHAUST_EXIT -> EXPECTATION_PRICED_IN):
         - High 3Y price (>=70%) + extreme 3Y crowding (>=85%) + prior run-up or high F10 realization
         - Or supply over-expansion (CapEx YoY >= +25%) + high crowding (>=80%)
      4. Proven falsification gates only:
         - Playbook hard invalidator (weekly_delta)
         - Post-exhaustion breakdown (coming from EXPECTATION_PRICED_IN)
         - 8-week+ stall with deteriorating fundamentals (gm_chg <= 0 & diff_chg <= 0 & rs60 <= 0)
    """
    prev_stage = record.stage
    is_new_week = week_key != record.last_eval_week

    px_pct = float(market.get("px_pct_3y") or 0.0)
    crowd_pct = float(
        market.get("crowd_pct_3y")
        if market.get("crowd_pct_3y") is not None
        else (market.get("crowd_pct_250d") or 0.0)
    )
    rs20 = float(market.get("rs20_vs_lead") if market.get("rs20_vs_lead") is not None else (market.get("rs20") or 0.0))
    rs60 = float(market.get("rs60_vs_lead") if market.get("rs60_vs_lead") is not None else (market.get("rs60") or 0.0))
    rs120 = float(market.get("rs120_vs_lead") or 0.0)
    win_weeks = int(market.get("win_weeks_8w") or 0)
    b60 = float(market.get("breadth_ma60") or 0.0)
    ew_val = float(market.get("ew_val") or 1.0)
    ld_val = float(market.get("ld_val") or 1.0)
    base_low = float(market.get("base_low_60d") or ew_val)
    ld_base_low = float(market.get("leader_low_60d") or ld_val)

    # V4 D3: missing F10 fields stay None and never satisfy a condition
    med_yoy = _opt(f10.get("median_np_yoy"))
    rev_yoy = _opt(f10.get("median_rev_yoy"))
    gm_chg = _opt(f10.get("median_gm_change"))
    capex_yoy = _opt(f10.get("median_capex_yoy"))
    has_capex = bool(f10.get("has_capex_sample")) and capex_yoy is not None
    diff_chg = _opt(f10.get("diff_chg"))
    fc_cnt = int(f10.get("forecast_count") or 0)
    pos_fc_ratio = _opt(f10.get("positive_forecast_ratio"))

    belief_up = bool(info.get("belief_breakthrough"))
    report_surge = bool(info.get("report_surge"))
    rung = str(info.get("expectation_rung") or ExpectationRung.L0_NONE.value)

    delta_dir = str((weekly_delta or {}).get("delta_direction") or "").lower()
    # V4 D8: LLM-sourced reviews can never trigger falsification on their own
    delta_is_llm = str((weekly_delta or {}).get("source") or "") == "llm"
    hard_falsified = (not delta_is_llm) and (
        bool((weekly_delta or {}).get("falsification_triggered")) or delta_dir == "falsified"
    )

    # Verified late-stage true exhaustion (NOT early breakout from a low base!)
    is_price_crowd_exhaust = (
        px_pct >= 0.70
        and crowd_pct >= 0.85
        and (rs60 >= 0.10 or rs120 >= 0.20 or (med_yoy is not None and med_yoy >= 0.25 and rs20 <= 0.005))
    )
    is_supply_top = px_pct >= 0.65 and crowd_pct >= 0.80 and has_capex and capex_yoy >= 0.25
    is_true_overheat = bool(is_price_crowd_exhaust or is_supply_top)

    # Fundamental stabilization / growth signals
    supply_clear = bool(has_capex and capex_yoy <= -0.10)
    margin_up = gm_chg is not None and gm_chg > 0.0
    diff_up = diff_chg is not None and diff_chg >= 0.05
    diff_nonneg = diff_chg is not None and diff_chg >= 0.0
    rev_up = rev_yoy is not None and rev_yoy > 0.05
    forecast_up = fc_cnt >= 2 and pos_fc_ratio is not None and pos_fc_ratio >= 0.60
    # "deteriorating" requires actual evidence; missing data is not deterioration
    fund_deteriorating = (
        gm_chg is not None and gm_chg <= 0.0
        and diff_chg is not None and diff_chg <= 0.0
        and not supply_clear and not belief_up
    )

    if archetype == CycleArchetype.CYCLICAL:
        archetype_entry = (
            crowd_pct <= 0.42
            and px_pct <= 0.50
            and (margin_up or supply_clear or diff_up or forecast_up or belief_up or report_surge)
        )
    elif archetype == CycleArchetype.DEFENSIVE:
        # V4 D1: defensive tracks enter only from a genuinely low position
        archetype_entry = (
            crowd_pct <= 0.60
            and px_pct <= 0.40
            and (margin_up or supply_clear or diff_up or forecast_up or belief_up or report_surge)
        )
    else:
        archetype_entry = (
            crowd_pct <= 0.78
            and (
                (margin_up and (rev_up or (diff_chg is not None and diff_chg > 0.0)))
                or (belief_up and rs60 >= -0.02 and crowd_pct <= 0.72)
                or (report_surge and crowd_pct <= 0.65)
                or (forecast_up and crowd_pct <= 0.65)
            )
        )

    next_stage = prev_stage
    reason = "维持当前周期阶段"
    falsification_reason = record.falsification_reason

    # Global hard-overheat guard for active stages
    if is_true_overheat and prev_stage in {
        CycleStage.EARLY_INFLECTION,
        CycleStage.EXPECTATION_EXPANSION,
        CycleStage.TREND_SUSTAINING,
        CycleStage.TREND_COOLING,
    }:
        next_stage = CycleStage.EXPECTATION_PRICED_IN
        falsification_reason = None
        if is_supply_top:
            reason = f"高位高拥挤({crowd_pct*100:.0f}%)叠加产能大幅扩张(CapEx={capex_yoy*100:+.0f}%)，触发兑现离场预警"
        else:
            reason = f"预期兑现预警：3年位置{px_pct*100:.0f}% + 拥挤度{crowd_pct*100:.0f}% + 前期大涨/明牌高增"

    elif prev_stage in {CycleStage.BOTTOM_CLEARANCE, CycleStage.FALSIFIED}:
        if not is_true_overheat and not hard_falsified and archetype_entry:
            next_stage = CycleStage.EARLY_INFLECTION
            record.stage_anchor_low = base_low
            record.leader_anchor_low = ld_base_low
            record.early_triggered_at = as_of_date
            falsification_reason = None
            reason = _v3_entry_reason(
                archetype=archetype,
                crowd_pct=crowd_pct,
                gm_chg=gm_chg if gm_chg is not None else 0.0,
                rev_yoy=rev_yoy if rev_yoy is not None else 0.0,
                capex_yoy=capex_yoy if capex_yoy is not None else 0.0,
                supply_clear=supply_clear,
                diff_chg=diff_chg if diff_chg is not None else 0.0,
                belief_up=belief_up,
                report_surge=report_surge,
            )
        elif prev_stage is CycleStage.FALSIFIED and record.weeks_in_stage >= 4 and not hard_falsified:
            next_stage = CycleStage.BOTTOM_CLEARANCE
            falsification_reason = None
            reason = "证伪冷却满4周，重新回到出清观察池"

    elif prev_stage is CycleStage.EARLY_INFLECTION:
        if hard_falsified:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = str((weekly_delta or {}).get("falsification_reason") or "触发Playbook硬逻辑证伪")
            reason = falsification_reason
        elif record.weeks_in_stage >= 8 and rs60 <= 0.0 and fund_deteriorating:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = "8周超时证伪(超额未能转正且毛利/盈利扩散未改善)"
            reason = falsification_reason
        elif (
            (margin_up or diff_nonneg or rev_up or supply_clear)
            and rs60 >= 0.0
            and crowd_pct < 0.85
        ):
            next_stage = CycleStage.EXPECTATION_EXPANSION
            falsification_reason = None
            reason = f"基本面改善与市值龙头相对强度共振(RS60={rs60*100:+.1f}%, 拥挤{crowd_pct*100:.0f}%)，进入预期扩散"

    elif prev_stage in {CycleStage.EXPECTATION_EXPANSION, CycleStage.TREND_SUSTAINING}:
        if hard_falsified:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = str((weekly_delta or {}).get("falsification_reason") or "主升期触发硬逻辑证伪")
            reason = falsification_reason
        elif rs20 < -0.04 or (rs60 < -0.02 and fund_deteriorating):
            # V3: Never misclassify normal drawdowns as FALSIFIED; move to TREND_COOLING observation!
            next_stage = CycleStage.TREND_COOLING
            reason = f"短期回调休整(RS20={rs20*100:+.1f}%)，逻辑未证伪暂不踢出，转入休整观察"
        elif (
            prev_stage is CycleStage.EXPECTATION_EXPANSION
            and record.weeks_in_stage >= 3
            and (win_weeks >= 4 or rs60 >= 0.02)
            and crowd_pct < 0.85
        ):
            next_stage = CycleStage.TREND_SUSTAINING
            reason = f"景气与市值龙头持续跑赢(8W胜{win_weeks}周, 拥挤{crowd_pct*100:.0f}%未过热)，维持趋势持续"

    elif prev_stage is CycleStage.TREND_COOLING:
        if hard_falsified:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = str((weekly_delta or {}).get("falsification_reason") or "休整期触发硬逻辑证伪")
            reason = falsification_reason
        elif record.weeks_in_stage >= 8 and rs60 <= 0.0 and fund_deteriorating:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = "休整超过8周失速且基本面恶化，确认退潮"
            reason = falsification_reason
        elif rs60 >= 0.0 and rs20 >= 0.0 and (margin_up or diff_nonneg or rev_up) and crowd_pct < 0.85:
            next_stage = CycleStage.TREND_SUSTAINING if win_weeks >= 4 else CycleStage.EXPECTATION_EXPANSION
            reason = "休整消化完毕，基本面与市值龙头重回相对强势"
        elif record.weeks_in_stage >= 10 and rs60 < -0.03:
            next_stage = CycleStage.BOTTOM_CLEARANCE
            reason = "休整超10周动能消退，平稳回归底部出清池"

    elif prev_stage is CycleStage.EXPECTATION_PRICED_IN:
        if hard_falsified or rs60 < 0.0 or rs20 < -0.03:
            next_stage = CycleStage.FALSIFIED
            falsification_reason = "高位兑现后趋势转弱破位"
            reason = falsification_reason
        elif px_pct < 0.50 and crowd_pct < 0.55:
            next_stage = CycleStage.BOTTOM_CLEARANCE
            reason = "位置与拥挤度已充分消化回落，解除高位预警"
        elif not is_true_overheat and crowd_pct < 0.78 and rs20 > 0.01 and rs60 > 0.01 and margin_up:
            next_stage = CycleStage.TREND_SUSTAINING
            reason = "拥挤度充分消化且毛利继续改善，重回景气持续"

    stage_changed = next_stage is not prev_stage
    if stage_changed:
        record.prev_stage = prev_stage
        record.stage = next_stage
        record.weeks_in_stage = 1
        record.falsification_reason = falsification_reason
    else:
        if is_new_week or record.weeks_in_stage == 0:
            record.weeks_in_stage += 1
        record.falsification_reason = falsification_reason

    record.last_eval_week = week_key
    record.last_eval_date = as_of_date

    sort_score = _v3_sort_score(
        stage=next_stage,
        archetype=archetype,
        crowd_pct=crowd_pct,
        px_pct=px_pct,
        gm_chg=gm_chg if gm_chg is not None else 0.0,
        diff_chg=diff_chg if diff_chg is not None else 0.0,
        rev_yoy=rev_yoy if rev_yoy is not None else 0.0,
        capex_yoy=capex_yoy if capex_yoy is not None else 0.0,
        has_capex=has_capex,
        is_true_overheat=is_true_overheat,
        belief_up=belief_up,
        report_surge=report_surge,
    )

    return {
        "name": record.name,
        "archetype": archetype.value,
        "stage": next_stage.value,
        "stage_label": CYCLE_STAGE_LABELS[next_stage.value],
        "prev_stage": prev_stage.value,
        "stage_changed": stage_changed,
        "weeks_in_stage": record.weeks_in_stage,
        "reason": reason,
        "falsification_reason": record.falsification_reason,
        "expectation_rung": rung,
        "is_true_overheat": is_true_overheat,
        "is_bottom_awakening": False,
        "junk_pulse_only": False,
        "sort_score": sort_score,
        "breadth_ma60": b60,
    }


def _v3_entry_reason(
    *,
    archetype: CycleArchetype,
    crowd_pct: float,
    gm_chg: float,
    rev_yoy: float,
    capex_yoy: float,
    supply_clear: bool,
    diff_chg: float,
    belief_up: bool,
    report_surge: bool,
) -> str:
    tags: list[str] = []
    if archetype == CycleArchetype.CYCLICAL:
        tags.append(f"周期低拥挤({crowd_pct*100:.0f}%)")
    elif archetype == CycleArchetype.DEFENSIVE:
        tags.append(f"防御低位({crowd_pct*100:.0f}%)")
    else:
        tags.append(f"成长非过热({crowd_pct*100:.0f}%)")
    if gm_chg > 0.0:
        tags.append(f"毛利率同比{gm_chg:+.2f}pct")
    if rev_yoy > 0.05:
        tags.append(f"营收YoY{rev_yoy*100:+.1f}%")
    if supply_clear:
        tags.append(f"CapEx收缩{capex_yoy*100:+.0f}%供给去化")
    if diff_chg >= 0.05:
        tags.append(f"盈利扩散+{diff_chg*100:.0f}pct")
    if report_surge:
        tags.append("卖方研报密度骤增")
    if belief_up:
        tags.append("机构信念破冰上修")
    return "V3分治反转信号：" + " + ".join(tags)


def _v3_sort_score(
    *,
    stage: CycleStage,
    archetype: CycleArchetype,
    crowd_pct: float,
    px_pct: float,
    gm_chg: float,
    diff_chg: float,
    rev_yoy: float,
    capex_yoy: float,
    has_capex: bool,
    is_true_overheat: bool,
    belief_up: bool,
    report_surge: bool,
) -> float:
    # Anchored strictly to 8.5-year validated drivers: low crowding + margin + profit diffusion + archetype fundamentals
    crowd_score = (1.0 - max(0.0, min(1.0, crowd_pct))) * 40.0
    gm_score = max(-15.0, min(20.0, gm_chg * 4.5))
    diff_score = max(-10.0, min(15.0, diff_chg * 60.0))
    if archetype == CycleArchetype.SECULAR:
        arch_bonus = max(-10.0, min(15.0, rev_yoy * 40.0))
    else:
        pos_bonus = (0.5 - px_pct) * 14.0
        cap_bonus = max(-8.0, min(10.0, -capex_yoy * 25.0)) if has_capex else 0.0
        arch_bonus = pos_bonus + cap_bonus

    raw = 30.0 + crowd_score + gm_score + diff_score + arch_bonus
    if belief_up:
        raw += 5.0
    if report_surge:
        raw += 6.0
    if is_true_overheat or stage is CycleStage.EXPECTATION_PRICED_IN:
        raw -= 30.0
    if stage is CycleStage.FALSIFIED:
        raw -= 25.0
    return round(max(0.0, min(100.0, raw)), 2)
