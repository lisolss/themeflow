"""ThemeFlow Cycle V4 P1 unit tests: E1 corroboration (PIT), market acceptance, V4 state transitions."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from themeflow.cycle.evidence import ExpectationEvidence, market_acceptance
from themeflow.cycle.models import CycleArchetype, CycleStage, TrackStateRecord
from themeflow.cycle.state_v4 import certainty_overheat, evaluate_cycle_step_v4, position_gate


def _sig(stype: str, direction: str, imp: int, src: str, kws: list[str], ind: str = "猪肉") -> dict:
    return {
        "relevance": 2, "importance": imp, "confidence": 3, "signal_type": stype,
        "signal_direction": direction, "source": src, "keywords": kws,
        "industries": [ind], "concepts": [], "summary_cn": f"{stype}-{kws[0]}",
    }


def _write_info(root: Path, days: dict[str, list[dict]]) -> None:
    sd = root / "signals"
    sd.mkdir(parents=True, exist_ok=True)
    for day, items in days.items():
        (sd / f"{day}.json").write_text(json.dumps({"signals": items}, ensure_ascii=False), encoding="utf-8")


def _quiet_history(start: date, weeks: int) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for w in range(weeks):
        d = (start + timedelta(days=7 * w)).isoformat()
        # one weak neutral-ish background event per week for the track + market-wide noise
        out[d] = [
            _sig("company_event", "bullish", 2, "tg:a", [f"bg{w}"]),
            _sig("company_event", "bullish", 2, "tg:a", [f"noise{w}"], ind="其他"),
            _sig("company_event", "bullish", 2, "tg:a", [f"noise2{w}"], ind="其他"),
        ]
    return out


def test_e1_requires_independent_sources_and_relative_heat(tmp_path: Path) -> None:
    start = date(2026, 1, 2)
    days = _quiet_history(start, 14)
    burst_day = (start + timedelta(days=7 * 14)).isoformat()
    days[burst_day] = [
        _sig("industry_trend", "bullish", 3, "tg:a", ["猪价", "止跌"]),
        _sig("policy_positive", "bullish", 3, "rss:b", ["收储", "政策"]),
        _sig("earnings_up", "bullish", 2, "tg:c", ["预增", "牧原"]),
        _sig("company_event", "bullish", 2, "rss:d", ["出栏", "温氏"]),
        _sig("industry_trend", "bullish", 2, "tg:e", ["能繁", "去化"]),
        _sig("other", "bullish", 3, "tg:f", ["无关类型"]),            # not an expectation category
        {**_sig("industry_trend", "bullish", 3, "tg:g", ["低相关"]), "relevance": 1},  # relevance != 2
    ]
    _write_info(tmp_path, days)
    ev = ExpectationEvidence(tmp_path, None)
    res = ev.evaluate(name="猪肉", aliases=[], codes=[], as_of=burst_day)
    assert res["bull"]["events"] == 6          # 5 valid burst items + 1 background item inside 14d
    assert res["bull"]["families"] == ["rss", "telegram"]
    assert res["corroborated"] is True
    # PIT: the day before the burst nothing is corroborated
    prev = ev.evaluate(name="猪肉", aliases=[], codes=[], as_of=(start + timedelta(days=7 * 14 - 1)).isoformat())
    assert prev["corroborated"] is False


def test_e1_single_family_is_not_corroboration(tmp_path: Path) -> None:
    start = date(2026, 1, 2)
    days = _quiet_history(start, 14)
    burst_day = (start + timedelta(days=7 * 14)).isoformat()
    days[burst_day] = [_sig(t, "bullish", 3, "tg:x", [f"k{i}"]) for i, t in enumerate(
        ["industry_trend", "policy_positive", "earnings_up", "company_event", "industry_trend", "policy_positive"])]
    _write_info(tmp_path, days)
    res = ExpectationEvidence(tmp_path, None).evaluate(name="猪肉", aliases=[], codes=[], as_of=burst_day)
    assert res["bull"]["abs_ok"] is False
    assert res["corroborated"] is False


def test_e1_duplicate_news_is_merged(tmp_path: Path) -> None:
    start = date(2026, 1, 2)
    days = _quiet_history(start, 14)
    burst_day = (start + timedelta(days=7 * 14)).isoformat()
    days[burst_day] = [_sig("industry_trend", "bullish", 3, f"tg:{i}", ["猪价", "止跌", "反弹"]) for i in range(6)]
    _write_info(tmp_path, days)
    res = ExpectationEvidence(tmp_path, None).evaluate(name="猪肉", aliases=[], codes=[], as_of=burst_day)
    assert res["bull"]["events"] == 2          # 6 duplicates merged into 1 + 1 background item


def test_market_acceptance_levels() -> None:
    assert market_acceptance({"rs60_vs_lead": 0.05, "rs20_vs_lead": 0.0}, None) == "accept"
    assert market_acceptance({"rs60_vs_lead": -0.10, "rs20_vs_lead": 0.05}, None) == "reject"
    assert market_acceptance({"rs60_vs_lead": -0.02, "rs20_vs_lead": 0.0}, None) == "neutral"
    # good news 10~28 days ago but price lagging -> reject
    assert market_acceptance({"rs60_vs_lead": 0.01, "rs20_vs_lead": -0.05}, {"lagged_bull_10_28d": 3}) == "reject"


def _e1(ok: bool, persist: bool, *, neg2: bool = False, fams: int = 2, hist=None, below=False) -> dict:
    fam_list = ["rss", "telegram", "report"][:fams]
    return {
        "corroborated": ok, "persistent": persist, "corroborated_hist": hist or [ok, persist, persist],
        "neg_corroborated": neg2, "neg_corroborated_2w": neg2, "heat_below_baseline": below,
        "expansion": {"families": fam_list, "categories": ["景气", "政策"], "companies": []},
        "bull": {"heat_ratio": 2.0}, "bull_share_4w": 0.7, "lagged_bull_10_28d": 0,
    }


MKT_LOW = {"px_pct_3y": 0.20, "crowd_pct_3y": 0.30, "rs60_vs_lead": 0.03, "rs20_vs_lead": 0.01, "ld_val": 1.0, "bm_ld_val": 1.0}


def _step(rec, wk, day, e1, m="accept", market=None, e2=False):
    return evaluate_cycle_step_v4(
        rec, archetype=CycleArchetype.CYCLICAL, market=market or MKT_LOW, f10={}, info={},
        e1=e1, e2={"persistent": e2}, m_state=m, week_key=wk, as_of_date=day,
    )


def test_v4_entry_without_f10_then_confirm_then_remove() -> None:
    rec = TrackStateRecord(name="猪肉")
    r1 = _step(rec, "2026-W40", "2026-10-02", _e1(True, True, fams=2))
    assert r1["stage"] == CycleStage.EARLY_INFLECTION.value and r1["tier"] == "B"   # no E2/rung>=L3 -> B
    assert "进入反转预期" in r1["reason"]
    r2 = _step(rec, "2026-W41", "2026-10-09", _e1(True, True, fams=3))
    assert r2["stage"] == CycleStage.EXPECTATION_EXPANSION.value          # 2 weeks accepted + spread
    r3 = _step(rec, "2026-W42", "2026-10-16", _e1(False, False, neg2=True), m="reject")
    assert r3["stage"] == CycleStage.FALSIFIED.value
    assert "负面" in (r3["falsification_reason"] or "")


def test_v4_high_position_goes_to_strength_not_reversal() -> None:
    rec = TrackStateRecord(name="乳制品")
    hi = {**MKT_LOW, "px_pct_3y": 0.62, "crowd_pct_3y": 0.70}
    r = _step(rec, "2026-W40", "2026-10-02", _e1(True, True), market=hi)
    assert r["stage"] == CycleStage.BOTTOM_CLEARANCE.value
    assert r["is_strength"] is True
    assert position_gate(CycleArchetype.CYCLICAL, 0.62, 0.70) is False


def test_v4_fades_back_to_watch_pool() -> None:
    rec = TrackStateRecord(name="普钢")
    _step(rec, "2026-W40", "2026-10-02", _e1(True, True))
    r = _step(rec, "2026-W41", "2026-10-09", _e1(False, False, hist=[False, False, False], below=True), m="neutral")
    assert r["stage"] == CycleStage.BOTTOM_CLEARANCE.value
    assert "降级" in r["reason"]


def test_v4_no_change_reason_is_explicit() -> None:
    rec = TrackStateRecord(name="水泥")
    _step(rec, "2026-W40", "2026-10-02", _e1(False, False), m="neutral")
    r = _step(rec, "2026-W41", "2026-10-09", _e1(False, False), m="neutral")
    assert "维持当前周期阶段" not in r["reason"]
    assert r["reason"].startswith("本周无变化")


def test_certainty_overheat_needs_gate_and_three_symptoms() -> None:
    e1 = {"bull_share_4w": 0.95, "neg_corroborated": False, "lagged_bull_10_28d": 0}
    low = certainty_overheat(px=0.50, crowd=0.70, e1=e1, heat_pct=0.95, rung="L4_earnings_realized", f10={}, market={})
    assert low["triggered"] is False                                       # gate not met
    hi = certainty_overheat(px=0.72, crowd=0.82, e1=e1, heat_pct=0.50, rung="L0_none", f10={}, market={})
    assert hi["gate"] and hi["triggered"]                                  # 一边倒 + 拥挤 + 位置


def _wk(i: int) -> tuple[str, str]:
    d = date(2026, 7, 3) + timedelta(days=7 * i)
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}", d.isoformat()


def test_v4_early_stage_times_out_after_12_weeks() -> None:
    rec = TrackStateRecord(name="水泥")
    wk, day = _wk(0)
    _step(rec, wk, day, _e1(True, True))
    assert rec.stage == CycleStage.EARLY_INFLECTION
    # evidence lingers (not faded) but market never confirms -> timeout, not stuck forever
    stages = []
    for i in range(1, 14):
        wk, day = _wk(i)
        r = _step(rec, wk, day, _e1(False, False, hist=[False, True, False]), m="neutral")
        stages.append(r["stage"])
    assert CycleStage.BOTTOM_CLEARANCE.value in stages
    assert stages.index(CycleStage.BOTTOM_CLEARANCE.value) <= 12


def test_v4_no_reentry_during_cooldown() -> None:
    rec = TrackStateRecord(name="铜")
    wk, day = _wk(0)
    _step(rec, wk, day, _e1(True, True))
    wk, day = _wk(1)
    r = _step(rec, wk, day, _e1(False, False, neg2=True), m="reject")
    assert r["stage"] == CycleStage.FALSIFIED.value
    seen = []
    for i in range(2, 8):
        wk, day = _wk(i)
        seen.append(_step(rec, wk, day, _e1(True, True))["stage"])
    # 4-week cooldown: removed -> watch pool -> only then may re-enter
    assert seen[:3] == [CycleStage.FALSIFIED.value] * 3
    assert CycleStage.EARLY_INFLECTION.value not in seen[:4]


def test_v4_defensive_high_position_never_enters_reversal() -> None:
    rec = TrackStateRecord(name="水力发电")
    hi = {**MKT_LOW, "px_pct_3y": 0.95, "crowd_pct_3y": 0.55}
    for i in range(4):
        wk, day = _wk(i)
        r = evaluate_cycle_step_v4(
            rec, archetype=CycleArchetype.DEFENSIVE, market=hi, f10={}, info={},
            e1=_e1(True, True), e2={"persistent": True}, m_state="accept", week_key=wk, as_of_date=day,
        )
        assert r["stage"] == CycleStage.BOTTOM_CLEARANCE.value
    assert r["is_strength"] is True


def test_forward_log_friday_only_and_never_overwrites(tmp_path: Path) -> None:
    from themeflow.cycle.v4_glue import params_hash, write_forward_log

    rows = [{"name": "猪肉", "stage": "early_inflection", "market": {"ld_val": 1.1, "bm_ld_val": 1.0}, "e1": {"persistent": True}}]
    h = params_hash({"a": 1})
    assert h == params_hash({"a": 1}) and h != params_hash({"a": 2})
    thu = write_forward_log(tmp_path, rows, as_of_date="2026-11-26", week_key="2026-W48", p_hash=h, params={})
    assert thu["written"] is False and thu["reason"] == "not_friday"
    fri = write_forward_log(tmp_path, rows, as_of_date="2026-11-27", week_key="2026-W48", p_hash=h, params={})
    assert fri["written"] is True
    again = write_forward_log(tmp_path, [], as_of_date="2026-11-28", week_key="2026-W48", p_hash="x", params={})
    assert again["reason"] == "exists"
    saved = json.loads((tmp_path / "forward_log" / "2026-W48.json").read_text(encoding="utf-8"))
    assert saved["params_hash"] == h and saved["tracks"][0]["name"] == "猪肉"
    # Friday run whose latest bars are still Thursday's -> snapshot taken anyway (labelled 11-26)
    lag = write_forward_log(tmp_path, rows, as_of_date="2026-12-03", week_key="2026-W49", p_hash=h, params={}, now_date="2026-12-04")
    assert lag["written"] is True
    assert write_forward_log(tmp_path, rows, as_of_date="2026-12-09", week_key="2026-W50", p_hash=h, params={}, now_date="2026-12-10")["reason"] == "not_friday"


# ---------------------------------------------------------------- 2026-11-27 fixes (Gemini review)
def test_dedup_v2_anchor_merges_rewrites_but_not_other_companies(tmp_path: Path) -> None:
    start = date(2026, 1, 2)
    days = _quiet_history(start, 14)
    d0 = (start + timedelta(days=7 * 14)).isoformat()
    d1 = (start + timedelta(days=7 * 14 + 1)).isoformat()
    days[d0] = [
        {**_sig("company_event", "bearish", 2, "tg:a", ["唐人神", "生猪销售", "猪价"]), "summary_cn": "唐人神10月生猪销量49.95万头，收入4.15亿元"},
        {**_sig("company_event", "bearish", 2, "tg:b", ["唐人神", "出栏结构", "猪周期"]), "summary_cn": "唐人神10月销售收入4.15亿元同比降49.84%"},
        {**_sig("company_event", "bearish", 2, "tg:c", ["大北农", "生猪销售", "猪价"]), "summary_cn": "大北农10月生猪销量22.28万头，收入2.87亿元"},
    ]
    # 8 days after the first item: must not chain into it
    days[(start + timedelta(days=7 * 14 + 8)).isoformat()] = [
        {**_sig("company_event", "bearish", 2, "tg:d", ["唐人神", "猪周期"]), "summary_cn": "唐人神11月新闻"},
    ]
    days[d1] = [{**_sig("company_event", "bearish", 2, "tg:e", ["大北农", "饲料"]), "summary_cn": "大北农饲料销量增长12.5%"}]
    _write_info(tmp_path, days)
    ev = ExpectationEvidence(tmp_path, None)
    ev.evaluate(name="猪肉", aliases=[], codes=[], as_of=(start + timedelta(days=7 * 14 + 10)).isoformat())
    bear = [e for e in ev._events["猪肉"] if e.direction == "bear"]
    sizes = sorted(len(e.items) for e in bear)
    # 唐人神 x2 merged (shared anchor + shared number 4.15); 大北农 sales separate from 唐人神 (numbers differ);
    # 大北农 feed news separate (numbers differ); 8-day-later 唐人神 separate (span bounded)
    assert sizes == [1, 1, 1, 2]
    assert all((date.fromisoformat(e.items[-1].day) - date.fromisoformat(e.day)).days <= 7 for e in bear)


def test_plan_position_gates_and_no_blind_spot() -> None:
    # plan r3 4.2: cyclical px<=50% crowd<=60%; secular px<=65% crowd<=78%; defensive px<=40% crowd<=60%
    assert position_gate(CycleArchetype.CYCLICAL, 0.45, 0.58) is True
    assert position_gate(CycleArchetype.CYCLICAL, 0.45, 0.62) is False
    assert position_gate(CycleArchetype.SECULAR, 0.66, 0.40) is False
    assert position_gate(CycleArchetype.SECULAR, 0.60, 0.77) is True
    # secular at px 0.70 / crowd 0.70 with persistent good news & market accept -> strength board (not lost)
    rec = TrackStateRecord(name="半导体")
    r = evaluate_cycle_step_v4(
        rec, archetype=CycleArchetype.SECULAR, market={**MKT_LOW, "px_pct_3y": 0.70, "crowd_pct_3y": 0.70},
        f10={}, info={}, e1=_e1(True, True), e2={"persistent": False}, m_state="accept",
        week_key="2026-W40", as_of_date="2026-10-02",
    )
    assert r["stage"] == CycleStage.BOTTOM_CLEARANCE.value and r["is_strength"] is True
    # secular at crowd 0.76 (inside gate, above the 0.75 overheat pre-gate) still enters if overheat not triggered
    rec2 = TrackStateRecord(name="软件服务")
    r2 = evaluate_cycle_step_v4(
        rec2, archetype=CycleArchetype.SECULAR, market={**MKT_LOW, "px_pct_3y": 0.40, "crowd_pct_3y": 0.76},
        f10={}, info={}, e1=_e1(True, True), e2={"persistent": False}, m_state="accept",
        week_key="2026-W40", as_of_date="2026-10-02",
    )
    assert r2["stage"] == CycleStage.EARLY_INFLECTION.value


def test_overheat_uses_profit_diff_and_v3_exhaustion() -> None:
    e1 = {"bull_share_4w": 0.95, "neg_corroborated": False, "lagged_bull_10_28d": 0}
    oh = certainty_overheat(px=0.72, crowd=0.60, e1=e1, heat_pct=0.95, rung="L0_none",
                            f10={"profit_diff": 0.75}, market={})
    assert "业绩已明牌" in oh["symptoms"] and oh["triggered"]
    rec = TrackStateRecord(name="影视音像")
    _step(rec, "2026-W40", "2026-10-02", _e1(True, True))
    hot = {**MKT_LOW, "px_pct_3y": 0.90, "crowd_pct_3y": 0.90, "rs60_vs_lead": 0.15}
    r = _step(rec, "2026-W41", "2026-10-09", _e1(False, False, hist=[False, True, True]), market=hot)
    assert r["stage"] == CycleStage.EXPECTATION_PRICED_IN.value
    assert r["overheat"]["v3"]


def test_confirm_to_sustaining_needs_4_accept_weeks_and_recent_e1() -> None:
    rec = TrackStateRecord(name="机床制造")
    _step(rec, "2026-W40", "2026-10-02", _e1(True, True, fams=2))
    r = _step(rec, "2026-W41", "2026-10-09", _e1(True, True, fams=3))
    assert r["stage"] == CycleStage.EXPECTATION_EXPANSION.value
    r = _step(rec, "2026-W42", "2026-10-16", _e1(False, False, hist=[False, True, True]))
    assert r["stage"] == CycleStage.EXPECTATION_EXPANSION.value      # only 3 accept weeks so far
    r = _step(rec, "2026-W43", "2026-10-23", _e1(False, False, hist=[False, False, True]))
    assert r["stage"] == CycleStage.TREND_SUSTAINING.value           # 4 accept weeks, 2 of last 4 with E1


def test_relative_breakdown_measured_from_entry() -> None:
    rec = TrackStateRecord(name="铜")
    base = {**MKT_LOW, "ld_val": 1.0, "ew_val": 1.0, "bm_ld_val": 1.0}
    _step(rec, "2026-W40", "2026-10-02", _e1(True, True), market=base)
    # leaders rally first (peak), then fall back to only -5% vs entry: not removed
    _step(rec, "2026-W41", "2026-10-09", _e1(True, True), market={**base, "ld_val": 1.3, "ew_val": 1.3})
    r = _step(rec, "2026-W42", "2026-10-16", _e1(False, False, hist=[False, False, True]), m="neutral",
              market={**base, "ld_val": 0.95, "ew_val": 0.95})
    assert r["stage"] != CycleStage.FALSIFIED.value
    r = _step(rec, "2026-W43", "2026-10-23", _e1(False, False, hist=[False, False, False]), m="neutral",
              market={**base, "ld_val": 0.85, "ew_val": 0.86})
    assert r["stage"] == CycleStage.FALSIFIED.value


def test_sustaining_b_layer_deterioration_goes_to_cooling() -> None:
    rec = TrackStateRecord(name="水泥")
    rec.stage = CycleStage.TREND_SUSTAINING
    rec.memo = {"v4_since": "2026-07-03", "m_accept_streak": 5}
    bad = {"median_gm_change": -1.2, "diff_chg": -0.08}
    r = evaluate_cycle_step_v4(
        rec, archetype=CycleArchetype.CYCLICAL, market=MKT_LOW, f10=bad, info={}, e1=_e1(True, True),
        e2={"persistent": False}, m_state="accept", week_key="2026-W40", as_of_date="2026-10-02",
    )
    assert r["stage"] == CycleStage.TREND_COOLING.value and r["b_warn"] == "2026-10-02"
