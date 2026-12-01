"""ThemeFlow Cycle V4.2 unit tests: cognitive & systemic architecture fixes.

Covers all 6 confirmed systemic remediations:
1. Archetype-aware CapEx sign inversion (secular expansion = positive, cyclical contraction = positive;
   supply_top overheat never penalizes secular tracks) + financial-sector accounting isolation (银行/保险/证券).
2. F10 Sector Aggregate (整体法) + Core Leaders (中军法) overriding tail-distorted equal-weight median + PIT BVPS.
3. Market-cap-adjusted relative turnover crowding (`rel_crowd_pct_3y`), 5Y relative price position (`rel_px_pct_5y`),
   and 5Y PIT PB valuation (`pb_pct_5y`) in `position_gate` and `MarketStructureEngine`.
4. Mutually exclusive standard-industry-only benchmark (`bm_cap_lead_idx`) + per-eval-date PIT `member_codes_by_t`
   & `leader_codes_by_t` eliminating historical constituent look-ahead leakage.
5. E1 noise filtering (corporate governance/PR wrapper & tape-recap circularity), industry substance floor,
   unified `derive_unified_rung`, `spread` deadlock fix, and sub-chain alias isolation (`universe.py`).
6. PIT public-fund institutional positioning (`FundPositioningGauge`: statutory availability dates & overweight ratio).
"""
from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from themeflow.cycle.evidence import ExpectationEvidence, derive_unified_rung
from themeflow.cycle.f10_gauge import F10Gauge
from themeflow.cycle.market_structure import MarketStructureEngine
from themeflow.cycle.models import CycleArchetype, CycleStage, TrackDefinition, TrackStateRecord
from themeflow.cycle.positioning import FundPositioningGauge, quarter_available_date
from themeflow.cycle.state_v4 import (
    evaluate_cycle_step_v4,
    f10_endorsement,
    position_gate,
    v3_overheat,
)
from themeflow.cycle.universe import _aliases_for


def _write_csv(fp: Path, header: list[str], rows: list[list[object]]) -> None:
    fp.parent.mkdir(parents=True, exist_ok=True)
    with fp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _bdays(n: int, start: date = date(2023, 1, 3)) -> list[str]:
    out: list[str] = []
    d = start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ 1. CapEx & Financial Isolation
def test_capex_sign_inversion_secular_vs_cyclical_and_no_supply_top_for_secular() -> None:
    f10_expanding = {
        "has_capex_sample": True,
        "capex_applicable": True,
        "gm_applicable": True,
        "agg_capex_yoy": 0.45,
        "median_capex_yoy": 0.45,
    }
    f10_shrinking = {
        "has_capex_sample": True,
        "capex_applicable": True,
        "gm_applicable": True,
        "agg_capex_yoy": -0.22,
        "median_capex_yoy": -0.22,
    }

    # Secular growth (e.g. 光通信): CapEx +45% is bullish demand validation; -22% is warning
    sec_up = f10_endorsement(f10_expanding, archetype=CycleArchetype.SECULAR)
    sec_dn = f10_endorsement(f10_shrinking, archetype=CycleArchetype.SECULAR)
    assert any("成长扩产" in x for x in sec_up["up"]) and not sec_up["down"]
    assert any("放缓" in x for x in sec_dn["down"]) and not sec_dn["up"]

    # Cyclical commodity (e.g. 猪肉/化工): CapEx -22% is bullish supply clearing; +45% is oversupply warning
    cyc_up = f10_endorsement(f10_shrinking, archetype=CycleArchetype.CYCLICAL)
    cyc_dn = f10_endorsement(f10_expanding, archetype=CycleArchetype.CYCLICAL)
    assert any("供给去化" in x for x in cyc_up["up"]) and not cyc_up["down"]
    assert any("扩产过快" in x for x in cyc_dn["down"]) and not cyc_dn["up"]

    # v3_overheat supply_top must NOT trigger for SECULAR even at px=0.68, crowd=0.82, capex=+45%
    mkt = {"px_pct_3y": 0.68, "crowd_pct_3y": 0.82, "rs60_vs_lead": 0.03, "rs120_vs_lead": 0.05}
    oh_sec = v3_overheat(mkt, f10_expanding, archetype=CycleArchetype.SECULAR)
    oh_cyc = v3_overheat(mkt, f10_expanding, archetype=CycleArchetype.CYCLICAL)
    assert oh_sec["triggered"] is False
    assert oh_cyc["triggered"] is True
    assert any("产能扩张" in x for x in oh_cyc["why"])


def test_financial_track_isolates_gm_and_capex_in_f10_and_endorsement(tmp_path: Path) -> None:
    f10_root = tmp_path / "f10"
    for yr in (2025, 2026):
        for code in ("600001", "600002", "600003"):
            pdir = f10_root / f"{yr}_Q1" / code
            _write_csv(
                pdir / "income.csv",
                ["公告日期", "营业总收入", "营业成本", "归属于母公司所有者的净利润"],
                [[f"{yr}-04-25", 1000e8, 0.0, (200e8 if yr == 2025 else 210e8)]],
            )
            _write_csv(
                pdir / "cashflow.csv",
                ["公告日期", "购建固定资产、无形资产和其他长期资产支付的现金"],
                [[f"{yr}-04-25", (10e8 if yr == 2025 else 25e8)]],
            )
            _write_csv(
                pdir / "balance.csv",
                ["公告日期", "归属于母公司股东权益合计", "实收资本(或股本)"],
                [[f"{yr}-04-25", 1000e8, 100e8]],
            )

    gauge = F10Gauge(f10_root, cache_dir=tmp_path / "cache")
    res = gauge.evaluate_sector(["600001", "600002", "600003"], "2026-05-10", track_name="银行", archetype="defensive")
    assert res["accounting_profile"] == "financial"
    assert res["gm_applicable"] is False
    assert res["capex_applicable"] is False
    assert res["median_gm_change"] is None
    assert res["agg_gm_change"] is None
    assert res["median_capex_yoy"] is None
    assert res["agg_capex_yoy"] is None
    assert res["has_capex_sample"] is False

    end = f10_endorsement(res, archetype=CycleArchetype.DEFENSIVE)
    assert not any("毛利率" in x or "CapEx" in x for x in end["up"] + end["down"])


# ------------------------------------------------------------------ 2. F10 Aggregate + Leaders + PIT BVPS
def test_f10_aggregate_and_leaders_override_tail_distorted_median_plus_bvps_pit(tmp_path: Path) -> None:
    f10_root = tmp_path / "f10"
    # 2 giant core leaders booming (+100% NP, huge profit pool) + 4 tiny tail stocks shrinking (-30% NP)
    specs = [
        ("300308", 100e8, 180e8, 20e8, 40e8, 10.0, 12.0),   # leader 1: +100%
        ("300502", 80e8, 150e8, 15e8, 30e8, 8.0, 10.0),     # leader 2: +100%
        ("000001", 5e8, 4.5e8, 0.5e8, 0.35e8, 4.0, 4.1),    # tail: -30%
        ("000002", 4e8, 3.6e8, 0.4e8, 0.28e8, 3.0, 3.1),    # tail: -30%
        ("000003", 3e8, 2.7e8, 0.3e8, 0.21e8, 2.5, 2.6),    # tail: -30%
        ("000004", 2e8, 1.8e8, 0.2e8, 0.14e8, 2.0, 2.1),    # tail: -30%
    ]
    for code, r25, r26, n25, n26, bv25, bv26 in specs:
        for yr, rev, npv, bv in ((2025, r25, n25, bv25), (2026, r26, n26, bv26)):
            pdir = f10_root / f"{yr}_Q1" / code
            _write_csv(
                pdir / "income.csv",
                ["公告日期", "营业总收入", "营业成本", "归属于母公司所有者的净利润"],
                [[f"{yr}-04-20", rev, rev * 0.65, npv]],
            )
            _write_csv(
                pdir / "balance.csv",
                ["公告日期", "归属于母公司股东权益合计", "实收资本(或股本)"],
                [[f"{yr}-04-20", bv * 1e8, 1e8]],
            )

    gauge = F10Gauge(f10_root, cache_dir=tmp_path / "cache")
    all_codes = [s[0] for s in specs]
    res = gauge.evaluate_sector(
        all_codes,
        "2026-05-01",
        leader_codes=["300308", "300502"],
        track_name="光通信",
        archetype="secular",
    )
    # Equal-weight median is dragged down to -30% by the 4 tiny tail stocks!
    assert res["median_np_yoy"] < 0.0
    # Aggregate & Top leaders capture the real sector boom (~+95% / +100%)
    assert res["agg_np_yoy"] is not None and res["agg_np_yoy"] > 0.80
    assert res["leader_median_np_yoy"] is not None and res["leader_median_np_yoy"] >= 0.95
    # Must NOT be misclassified as BOTTOM_CLEARANCE_BACKING when aggregate & leaders are booming
    assert res["f10_role"] == "HIGH_REALIZATION_WARNING"

    # PIT BVPS check
    bv_map = gauge.bvps_pit_series(["300308"])
    assert len(bv_map["300308"]) == 2
    assert bv_map["300308"][0] == ("2025-04-20", 10.0)
    assert bv_map["300308"][1] == ("2026-04-20", 12.0)


# ------------------------------------------------------------------ 3. Relative Crowding, Position Gate & Benchmark Isolation
def test_position_gate_uses_rel_px_5y_and_pb_pct_5y() -> None:
    # Cyclical laggard in a bull market: absolute 3Y price drifted to 62%, but relative 5Y is 25% & PB is 20%
    assert position_gate(CycleArchetype.CYCLICAL, 0.62, 0.45) is False
    assert position_gate(CycleArchetype.CYCLICAL, 0.62, 0.45, rel_px=0.25, pb_pct=0.20) is True
    # Valuation guard: PB >= 85%ile blocks reversal entry even if price looks mid-range
    assert position_gate(CycleArchetype.CYCLICAL, 0.45, 0.40, rel_px=0.30, pb_pct=0.88) is False
    assert position_gate(CycleArchetype.SECULAR, 0.55, 0.50, rel_px=0.40, pb_pct=0.90) is False
    # Deep value PB <= 25%ile gives +0.05 relative position tolerance for cyclical (0.55 -> 0.60)
    assert position_gate(CycleArchetype.CYCLICAL, 0.60, 0.50, rel_px=0.58, pb_pct=0.50) is False
    assert position_gate(CycleArchetype.CYCLICAL, 0.60, 0.50, rel_px=0.58, pb_pct=0.20) is True
    # Ice-cold relative turnover (<0.80x market average, e.g. 白酒 at 0.29x) is not rejected as crowded
    assert position_gate(CycleArchetype.CYCLICAL, 0.15, 0.75, rel_px=0.18, pb_pct=0.04, rel_turnover=0.29) is True
    # Bottom safety floor in certainty_overheat: 0%-percentile rock bottom with high turnover is NEVER overheat!
    from themeflow.cycle.state_v4 import certainty_overheat
    e1_hot = {"bull_share_4w": 0.95, "neg_corroborated": False, "lagged_bull_10_28d": 3}
    bottom_oh = certainty_overheat(
        px=0.05, crowd=0.91, e1=e1_hot, heat_pct=0.95, rung="L4_earnings_realized",
        f10={"agg_np_yoy": 0.30}, market={"rel_px_pct_5y": 0.02, "rs20_vs_lead": -0.05, "rel_turnover_ratio": 2.2},
    )
    assert bottom_oh["gate"] is False and bottom_oh["triggered"] is False


def test_relative_crowding_benchmark_isolation_and_pit_members(tmp_path: Path) -> None:
    # Build synthetic market with 5 standard industries + 1 overlapping hot chain
    # Industry 0 grows 3x in market cap AND 3x in turnover -> raw share spikes, relative turnover ratio stays constant!
    days = _bdays(200)
    mroot = tmp_path / "market"
    froot = tmp_path / "f10"
    mr_dir = tmp_path / "market_regime" / "index_bars" / "daily"
    _write_csv(mr_dir / "sh000300.csv", ["datetime", "close"], [[d, 3500.0] for d in days])

    tracks: dict[str, TrackDefinition] = {}
    bvps_pit: dict[str, list[tuple[str, float]]] = {}
    all_stock_codes: list[str] = []

    for ind_i in range(5):
        codes = [f"{ind_i + 1:02d}{j:04d}" for j in range(4)]
        tracks[f"标准行业{ind_i}"] = TrackDefinition(
            name=f"标准行业{ind_i}",
            codes=codes,
            archetype=CycleArchetype.CYCLICAL,
            source_kind="industry",
        )
        all_stock_codes.extend(codes)
        for c in codes:
            rows = []
            px = 10.0
            for t, d in enumerate(days):
                # Industry 0 rises steadily (3x market cap & ~3x turnover -> constant turnover intensity,
                # with a tiny 5% volume cool-off in last 25d so relative crowding drops while raw share is still near ATH!)
                if ind_i == 0:
                    px *= 1.006
                    vol = 950_000.0 if t >= 175 else 1_000_000.0
                    amt = px * vol
                    os_shares = 100_000_000.0
                else:
                    px *= 1.0005
                    vol = 1_000_000.0
                    amt = px * vol
                    os_shares = 100_000_000.0
                rows.append([d, px, px, px, px, vol, amt, os_shares, 1.0])
            _write_csv(
                froot / "price" / c / "price_history.csv",
                ["date", "open", "high", "low", "close", "volume", "amount", "outstanding_share", "turnover"],
                rows,
            )
            bvps_pit[c] = [(days[0], 5.0)]

    # Add an overlapping hot chain that surges +1.5%/day -> must NOT pollute standard-industry benchmark!
    hot_codes = ["900001", "900002", "900003", "900004"]
    for c in hot_codes:
        rows = []
        px = 10.0
        for d in days:
            px *= 1.015
            rows.append([d, px, px, px, px, 10_000.0, px * 10_000.0, 1_000_000.0, 1.0])
        _write_csv(
            froot / "price" / c / "price_history.csv",
            ["date", "open", "high", "low", "close", "volume", "amount", "outstanding_share", "turnover"],
            rows,
        )
        bvps_pit[c] = [(days[0], 4.0)]
    tracks["过热概念链"] = TrackDefinition(
        name="过热概念链",
        codes=hot_codes,
        archetype=CycleArchetype.SECULAR,
        source_kind="chain",
        max_codes=3,
    )

    eng = MarketStructureEngine(project_root=tmp_path, market_root=mroot, f10_root=froot, min_date=days[0])
    res = eng.compute_all(tracks, as_of_date=days[-1], eval_dates=[days[120], days[-1]], bvps_pit=bvps_pit)

    # 1) Benchmark uses ONLY the 5 standard industries, never the hot overlapping chain
    assert res["benchmark_mode"] == "standard_industries_only"
    assert res["benchmark_track_count"] == 5

    # 2) Industry 0 grew 3x in price -> raw turnover share stays near ATH (>90%ile),
    #    while market-cap-adjusted relative turnover crowding detects the volume cool-off (<30%ile)!
    m0 = res["tracks"]["标准行业0"]["latest"]
    assert m0["raw_crowd_pct_3y"] >= 0.90
    assert m0["rel_crowd_pct_3y"] is not None and m0["rel_crowd_pct_3y"] <= 0.30
    assert m0["crowd_pct_3y"] == m0["rel_crowd_pct_3y"]
    assert m0["rel_turnover_ratio"] is not None and 0.90 <= m0["rel_turnover_ratio"] <= 1.05
    # PIT PB computed cleanly
    assert m0["pb_median"] is not None and m0["pb_median"] > 3.0
    assert m0["pb_pct_5y"] is not None and m0["pb_pct_5y"] >= 0.95
    assert m0["rel_px_pct_5y"] is not None

    # 3) Per-eval-date PIT member_codes_by_t & leader_codes_by_t recorded for every eval index
    ch_tr = res["tracks"]["过热概念链"]
    assert len(ch_tr["member_codes_by_t"]) == 2
    assert len(ch_tr["leader_codes_by_t"]) == 2
    for t_e, mems in ch_tr["member_codes_by_t"].items():
        assert len(mems) == 3  # capped by max_codes=3 on every eval date


# ------------------------------------------------------------------ 4. E1 Noise, Substance, Unified Rung, Spread & Aliases
def _sig(stype: str, direction: str, imp: int, src: str, kws: list[str], summary: str, ind: str = "乳制品") -> dict:
    return {
        "relevance": 2, "importance": imp, "confidence": 3, "signal_type": stype,
        "signal_direction": direction, "source": src, "keywords": kws,
        "industries": [ind], "concepts": [], "summary_cn": summary,
    }


def test_e1_filters_company_noise_and_tape_recap_and_requires_industry_substance(tmp_path: Path) -> None:
    start = date(2026, 1, 2)
    sd = tmp_path / "signals"
    sd.mkdir(parents=True, exist_ok=True)
    for w in range(14):
        d = (start + timedelta(days=7 * w)).isoformat()
        items = [
            _sig("company_event", "bullish", 2, "tg:a", [f"bg{w}"], f"乳企常态经营{w}"),
            _sig("company_event", "bullish", 2, "tg:a", [f"m{w}"], f"其他行业{w}", ind="其他"),
            _sig("company_event", "bullish", 2, "tg:a", [f"m2{w}"], f"其他行业B{w}", ind="其他"),
        ]
        (sd / f"{d}.json").write_text(json.dumps({"signals": items}, ensure_ascii=False), encoding="utf-8")

    burst = (start + timedelta(days=7 * 14)).isoformat()
    # 6 noisy items (摘帽, 回购股份, 股权激励, 接入千问, 掀起涨停潮, 龙虎榜) -> MUST all be filtered out!
    noisy_items = [
        _sig("company_event", "bullish", 3, "tg:a", ["天润", "摘帽"], "ST天润申请撤销退市风险警示成功摘帽"),
        _sig("company_event", "bullish", 3, "rss:b", ["伊利", "回购"], "某乳企拟回购股份3亿元用于注销回购"),
        _sig("company_event", "bullish", 3, "tg:c", ["妙可", "激励"], "公司发布2026年股权激励计划草案"),
        _sig("company_event", "bullish", 3, "rss:d", ["皇氏", "AI"], "皇氏集团宣布接入千问大模型赋能营销"),
        _sig("industry_trend", "bullish", 3, "tg:e", ["乳业", "拉升"], "乳制品概念股盘中拉升掀起涨停潮多股封板"),
        _sig("industry_trend", "bullish", 3, "rss:f", ["食品", "异动"], "板块多股连续涨停触发股票交易异常波动"),
    ]
    (sd / f"{burst}.json").write_text(json.dumps({"signals": noisy_items}, ensure_ascii=False), encoding="utf-8")

    ev = ExpectationEvidence(tmp_path, None)
    res = ev.evaluate(name="乳制品", aliases=[], codes=[], as_of=burst)
    assert res["corroborated"] is False
    assert ev.filtered_noise_counts["company_noise"] == 4
    assert ev.filtered_noise_counts["tape_recap"] == 2

    # Next week: 5 clean non-noise events, but 4 are company_event and only 1 is industry_trend -> blocked by min_industry_events=2!
    burst2 = (start + timedelta(days=7 * 15)).isoformat()
    comp_only = [
        _sig("company_event", "bullish", 3, "tg:a", ["甲乳企", "新品"], "甲乳企推出高端低温鲜奶新品"),
        _sig("company_event", "bullish", 3, "rss:b", ["乙乳企", "渠道"], "乙乳企拓展东南亚商超渠道"),
        _sig("company_event", "bullish", 2, "tg:c", ["丙乳企", "工厂"], "丙乳企华南新建液态奶车间投产"),
        _sig("company_event", "bullish", 2, "rss:d", ["丁乳企", "合作"], "丁乳企与连锁咖啡达成原料直供合作"),
        _sig("industry_trend", "bullish", 3, "tg:e", ["原奶", "去化"], "原奶产能持续去化奶价企稳"),
    ]
    (sd / f"{burst2}.json").write_text(json.dumps({"signals": comp_only}, ensure_ascii=False), encoding="utf-8")
    ev2 = ExpectationEvidence(tmp_path, None)
    res2 = ev2.evaluate(name="乳制品", aliases=[], codes=[], as_of=burst2)
    assert res2["bull"]["industry_events"] == 1
    assert res2["bull"]["abs_ok"] is False
    assert res2["corroborated"] is False


def test_unified_rung_and_spread_deadlock_fixed() -> None:
    # Unified rung derives cleanly from E1 + F10 + HF
    assert derive_unified_rung({"corroborated": False, "bull_4w": 0}, {}) == "L0_none"
    assert derive_unified_rung({"corroborated": True, "expansion": {"categories": ["政策"]}}, {}) == "L1_narrative_policy"
    assert derive_unified_rung({"corroborated": True}, {}, hf_up=True) == "L2_channel_price"
    assert derive_unified_rung({"corroborated": True, "bull_cat_counts_28d": {"业绩": 2}}, {}) == "L3_order_forecast"
    assert derive_unified_rung({"corroborated": True}, {"agg_np_yoy": 0.32}) == "L4_earnings_realized"

    # Spread deadlock fix: entering EARLY_INFLECTION already saturated at 3 families x 3 categories must STILL confirm!
    rec = TrackStateRecord(name="光通信")
    sat_e1 = {
        "corroborated": True,
        "persistent": True,
        "corroborated_hist": [True, True, True],
        "neg_corroborated": False,
        "neg_corroborated_2w": False,
        "heat_below_baseline": False,
        "unified_rung": "L2_channel_price",
        "expansion": {"families": ["rss", "telegram", "report"], "categories": ["景气", "政策", "业绩"], "companies": []},
        "bull": {"heat_ratio": 2.2},
        "bull_share_4w": 0.75,
        "lagged_bull_10_28d": 0,
    }
    mkt = {"px_pct_3y": 0.35, "rel_px_pct_5y": 0.30, "crowd_pct_3y": 0.40, "rs60_vs_lead": 0.05, "rs20_vs_lead": 0.03, "ld_val": 1.0, "ew_val": 1.0, "bm_ld_val": 1.0}
    r1 = evaluate_cycle_step_v4(rec, archetype=CycleArchetype.SECULAR, market=mkt, f10={}, info={"expectation_rung": "L4_earnings_realized"}, e1=sat_e1, e2={"persistent": True}, m_state="accept", week_key="2026-W40", as_of_date="2026-10-02")
    assert r1["stage"] == CycleStage.EARLY_INFLECTION.value
    # Unified rung overrides stale leading_info rung
    assert r1["expectation_rung"] == "L2_channel_price"
    # Week 2: exact same 3 families x 3 categories -> previously deadlocked; now promotes cleanly to EXPECTATION_EXPANSION!
    r2 = evaluate_cycle_step_v4(rec, archetype=CycleArchetype.SECULAR, market=mkt, f10={}, info={}, e1=sat_e1, e2={"persistent": True}, m_state="accept", week_key="2026-W41", as_of_date="2026-10-09")
    assert r2["stage"] == CycleStage.EXPECTATION_EXPANSION.value


def test_chain_alias_isolation_blocks_broad_parent_clusters() -> None:
    clusters = {
        "半导体产业链": ["半导体", "半导体产业链", "AI芯片", "HBM", "先进封装", "晶圆厂扩产", "大基金", "存储芯片", "芯片"],
        "数据基础设施": ["数据中心", "液冷服务器", "液冷服务", "服务器", "铜缆高速连接"],
    }
    mem_aliases = _aliases_for("存储芯片", clusters, source_kind="chain")
    assert "HBM" in mem_aliases and "DRAM" in mem_aliases
    assert "半导体" not in mem_aliases and "芯片" not in mem_aliases and "先进封装" not in mem_aliases

    liq_aliases = _aliases_for("液冷服务", clusters, source_kind="chain")
    assert "液冷" in liq_aliases and "液冷服务器" in liq_aliases
    assert "服务器" not in liq_aliases and "铜缆高速连接" not in liq_aliases

    # Broad parent industry '半导体' still aggregates its cluster terms
    semi_aliases = _aliases_for("半导体", clusters, source_kind="industry")
    assert "半导体" in semi_aliases and "半导体产业链" in semi_aliases and "芯片" in semi_aliases


# ------------------------------------------------------------------ 5. PIT Public Fund Positioning
def test_fund_positioning_gauge_pit_visibility_and_overweight_classification(tmp_path: Path) -> None:
    assert quarter_available_date("2026-03-31") == "2026-04-25"
    assert quarter_available_date("2026-06-30") == "2026-07-25"
    assert quarter_available_date("2026-09-30") == "2026-10-25"
    assert quarter_available_date("2025-12-31") == "2026-01-25"

    cache = tmp_path / "data" / "cycle" / "fund_holdings_cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "fund_holdings_pit_v1",
        "quarters": {
            "2025-12-31": {"quarter_end": "2025-12-31", "available_date": "2026-01-25", "total_mv_wan": 100000.0, "stocks": {"300308": {"mv_wan": 4000.0, "funds": 600}, "002714": {"mv_wan": 200.0, "funds": 30}}},
            "2026-03-31": {"quarter_end": "2026-03-31", "available_date": "2026-04-25", "total_mv_wan": 100000.0, "stocks": {"300308": {"mv_wan": 5000.0, "funds": 750}, "002714": {"mv_wan": 180.0, "funds": 25}}},
            "2026-06-30": {"quarter_end": "2026-06-30", "available_date": "2026-07-25", "total_mv_wan": 100000.0, "stocks": {"300308": {"mv_wan": 6500.0, "funds": 950}, "002714": {"mv_wan": 150.0, "funds": 20}}},
            "2026-09-30": {"quarter_end": "2026-09-30", "available_date": "2026-10-25", "total_mv_wan": 100000.0, "stocks": {"300308": {"mv_wan": 8000.0, "funds": 1150}, "002714": {"mv_wan": 100.0, "funds": 15}}},
        },
    }
    cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    gauge = FundPositioningGauge(tmp_path)

    # Strict PIT: on 2026-10-20, Q3 (avail 2026-10-25) MUST NOT be visible!
    before = gauge.evaluate_track(["300308"], "2026-10-20", track_mcap_share_pct=2.0)
    assert before["latest_quarter"] == "2026-06-30"
    assert before["fund_weight_pct"] == 6.5

    # On 2026-10-26, Q3 IS visible: 8.0% fund weight vs 2.0% mcap share = 4.0x overweight -> 机构重仓拥挤
    crowded = gauge.evaluate_track(["300308"], "2026-10-26", track_mcap_share_pct=2.0)
    assert crowded["latest_quarter"] == "2026-09-30"
    assert crowded["fund_weight_pct"] == 8.0
    assert crowded["fund_weight_qoq_pct"] == 1.5
    assert crowded["fund_overweight_ratio"] == 4.0
    assert crowded["fund_pct_3y"] == 1.0
    assert crowded["positioning_label"] == "机构重仓拥挤"

    # Under-owned track: 0.1% fund weight vs 1.0% mcap share = 0.1x -> 机构极致低配
    unloved = gauge.evaluate_track(["002714"], "2026-10-26", track_mcap_share_pct=1.0)
    assert unloved["fund_overweight_ratio"] == 0.1
    assert unloved["fund_pct_3y"] == 0.25
    assert unloved["positioning_label"] == "机构极致低配"


# ------------------------------------------------------------------ 6. Claude V4.2 Review Fixes (Freeze, Schema, Sync-Bars)
def test_params_hash_covers_gate_constants_and_config_file_sha256(tmp_path: Path) -> None:
    from themeflow.cycle.state_v4 import GATE_CONSTANTS, frozen_state_constants
    from themeflow.cycle.v4_glue import FROZEN_CONFIG_FILES, STATE_SCHEMA, build_frozen_params, params_hash

    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    for fname in FROZEN_CONFIG_FILES:
        (cfg_dir / fname).write_text(json.dumps({"v": 1, "name": fname}), encoding="utf-8")

    f1 = build_frozen_params(tmp_path, {"version": "v4.2"}, {"futures": [], "event": {}})
    h1 = params_hash(f1)
    assert f1["state_schema"] == STATE_SCHEMA == "cycle_track_states_v4p2"
    assert set(f1["config_files_sha256"].keys()) == set(FROZEN_CONFIG_FILES)
    assert all(isinstance(v, str) and len(v) == 64 for v in f1["config_files_sha256"].values())
    assert f1["state"]["gate"]["cyclical_rel_px"] == GATE_CONSTANTS["cyclical_rel_px"]
    assert "certainty_overheat" in f1["state"] and "f10_endorse" in f1["state"] and "v3_overheat" in f1["state"]

    # Mutating any config file strictly changes params_hash
    (cfg_dir / "track_purity_anchors.json").write_text(json.dumps({"v": 2}), encoding="utf-8")
    h2 = params_hash(build_frozen_params(tmp_path, {"version": "v4.2"}, {"futures": [], "event": {}}))
    assert h2 != h1

    # Mutating any threshold in frozen_state_constants strictly changes params_hash
    f3 = build_frozen_params(tmp_path, {"version": "v4.2"}, {"futures": [], "event": {}})
    f3["state"]["gate"]["pb_block"] = 0.80
    assert params_hash(f3) != h2
    assert frozen_state_constants()["gate"]["pb_block"] == 0.85


def test_track_cards_reset_stale_log_on_schema_upgrade(tmp_path: Path) -> None:
    from themeflow.cycle.v4_glue import STATE_SCHEMA, write_track_cards

    cards_dir = tmp_path / "track_cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    # Seed a stale pre-v4p2 card without state_schema (or old v4p1 schema)
    (cards_dir / "白酒.json").write_text(json.dumps({
        "schema_version": "cycle_track_card_v4",
        "state_schema": "cycle_track_states_v4p1",
        "name": "白酒",
        "weekly_log": [{"week": "2026-W40", "stage": "early_inflection", "changes": ["old stale entry"]}],
    }, ensure_ascii=False), encoding="utf-8")

    rows = [{
        "name": "白酒", "stage": "bottom_clearance", "stage_label": "观察池",
        "weeks_in_stage": 1, "tier": None, "market_state": "accept", "changes": ["本周出现利好互证"],
    }]
    write_track_cards(
        cards_dir,
        rows,
        as_of_date="2026-12-04",
        week_key="2026-W49",
        history_logs={"白酒": [{"week": "2026-W48", "date": "2026-11-27", "stage": "bottom_clearance", "stage_label": "观察池", "tier": None, "market_state": "accept", "changes": ["clean v4p2 history"]}]},
        reset_log=False,
    )
    saved = json.loads((cards_dir / "白酒.json").read_text(encoding="utf-8"))
    assert saved["state_schema"] == STATE_SCHEMA
    weeks = [e["week"] for e in saved["weekly_log"]]
    assert "2026-W40" not in weeks
    assert weeks == ["2026-W48", "2026-W49"]


def test_sync_bars_skips_bse_codes_and_keeps_missing_688(tmp_path: Path) -> None:
    from themeflow.cycle.tdx_bar_supplement import find_codes_needing_supplement

    mroot = tmp_path / "market"
    (mroot / "d").mkdir(parents=True, exist_ok=True)
    supp = tmp_path / "supplement_bars"
    supp.mkdir(parents=True, exist_ok=True)
    # 688256 is stale in market/d; 600519 is up to date; 920001 and 874774 are BSE tickers unsupported by pytdx
    (mroot / "d" / "688256.csv").write_text("datetime,close\n2026-05-06,500.0\n", encoding="utf-8")
    (mroot / "d" / "600519.csv").write_text("datetime,close\n2026-11-27,1500.0\n", encoding="utf-8")

    tracks = {
        "半导体": TrackDefinition(
            name="半导体",
            codes=["688256", "600519", "920001", "874774", "430047"],
            archetype=CycleArchetype.SECULAR,
        )
    }
    needed = find_codes_needing_supplement(tracks, market_root=mroot, supplement_dir=supp, target_date="2026-11-27")
    assert needed == ["688256"]

