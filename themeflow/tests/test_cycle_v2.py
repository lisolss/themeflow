from __future__ import annotations

import csv
import json
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from themeflow.cycle.engine import CycleCoordinator
from themeflow.cycle.f10_gauge import F10Gauge, period_available_date
from themeflow.cycle.maintenance import (
    archive_legacy_verifications_and_seed_milestones,
    compact_themes_current,
)
from themeflow.cycle.market_structure import MarketStructureEngine
from themeflow.cycle.models import (
    CycleArchetype,
    CycleStage,
    ExpectationRung,
    TrackDefinition,
    TrackStateRecord,
)
from themeflow.cycle.state_machine import evaluate_cycle_step
from themeflow.cycle.weekly_delta import (
    run_weekly_delta_for_track,
    save_weekly_delta_results,
)
from themeflow.gui.server import ThemeFlowGuiServer
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.verification_queue import (
    PendingVerification,
    PendingVerificationQueue,
    VerificationStatus,
)
from themeflow.opportunity.watch_registry import WatchRecord, WatchRegistry
from themeflow.opportunity_gui.server import OpportunityGuiServer


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


class CycleV2Tests(unittest.TestCase):
    def test_f10_pit_availability_and_two_sided_gauge(self):
        self.assertEqual("2026-11-01", period_available_date(2026, "Q3"))
        self.assertEqual("2026-09-01", period_available_date(2026, "Q2"))

        with TemporaryDirectory() as tmp:
            f10_dir = Path(tmp) / "f10"
            f10_dir.mkdir(parents=True)
            summaries = []
            for idx in range(5):
                code = f"60000{idx}"
                summaries.append({
                    "code": code,
                    "name": f"样本{idx}",
                    "financials": [
                        {"year": 2025, "quarter": "Q2", "net_profit": 1e8, "gross_margin": 20.0},
                        {"year": 2025, "quarter": "Q3", "net_profit": 1e8, "gross_margin": 20.0},
                        {"year": 2026, "quarter": "Q2", "net_profit": -5e7, "gross_margin": 16.0},
                        # 2026_Q3 becomes visible only on/after 2026-11-01
                        {"year": 2026, "quarter": "Q3", "net_profit": 2e8, "gross_margin": 30.0},
                    ],
                })
            (f10_dir / "summaries_cache_quarterly_test.json").write_text(
                json.dumps(summaries, ensure_ascii=False),
                encoding="utf-8",
            )
            gauge = F10Gauge(f10_dir)
            codes = [f"60000{i}" for i in range(5)]

            before_q3 = gauge.evaluate_sector(codes, "2026-10-15", include_forecasts=False)
            self.assertEqual("2026_Q2", before_q3["latest_period"])
            self.assertEqual("BOTTOM_CLEARANCE_BACKING", before_q3["f10_role"])
            self.assertAlmostEqual(1.0, before_q3["loss_ratio"], places=3)

            after_q3 = gauge.evaluate_sector(codes, "2026-11-10", include_forecasts=False)
            self.assertEqual("2026_Q3", after_q3["latest_period"])
            self.assertEqual("HIGH_REALIZATION_WARNING", after_q3["f10_role"])
            self.assertGreater(after_q3["median_np_yoy"], 0.9)
            self.assertEqual("summaries_cache", gauge.data_source)
            self.assertEqual([], gauge.load_errors)

    def test_f10_native_three_statement_pit_and_capex_fallback(self):
        with TemporaryDirectory() as tmp:
            f10_dir = Path(tmp) / "f10"
            cache_dir = Path(tmp) / "cache"
            for idx in range(4):
                code = f"60010{idx}"
                # 2025_Q2, 2025_Q3, 2026_Q2 (with cashflow), 2026_Q3 (without cashflow, mirroring real disk layout)
                _write_csv(
                    f10_dir / "2025_Q2" / code / "income.csv",
                    ["公告日期", "营业总收入", "归属母公司股东的净利润"],
                    [["2025-08-20", 10e8, 1e8]],
                )
                _write_csv(
                    f10_dir / "2025_Q2" / code / "cashflow.csv",
                    ["公告日期", "购建固定资产、无形资产和其他长期资产支付的现金"],
                    [["2025-08-20", 2e8]],
                )
                _write_csv(
                    f10_dir / "2025_Q2" / code / "indicators.csv",
                    ["最新公告日期", "销售毛利率(%)", "营业总收入同比增长(%)", "归属母公司股东的净利润同比增长(%)"],
                    [["2025-08-20", 20.0, 5.0, 2.0]],
                )
                _write_csv(
                    f10_dir / "2025_Q3" / code / "income.csv",
                    ["公告日期", "营业总收入", "归属母公司股东的净利润"],
                    [["2025-10-25", 12e8, 1.1e8]],
                )
                _write_csv(
                    f10_dir / "2025_Q3" / code / "indicators.csv",
                    ["最新公告日期", "销售毛利率(%)", "营业总收入同比增长(%)", "归属母公司股东的净利润同比增长(%)"],
                    [["2025-10-25", 21.0, 6.0, 4.0]],
                )
                _write_csv(
                    f10_dir / "2026_Q2" / code / "income.csv",
                    ["公告日期", "营业总收入", "归属母公司股东的净利润"],
                    [["2026-08-22", 11e8, 1.2e8]],
                )
                _write_csv(
                    f10_dir / "2026_Q2" / code / "cashflow.csv",
                    ["公告日期", "购建固定资产、无形资产和其他长期资产支付的现金"],
                    [["2026-08-22", 1.5e8]],  # -25% CapEx contraction!
                )
                _write_csv(
                    f10_dir / "2026_Q2" / code / "indicators.csv",
                    ["最新公告日期", "销售毛利率(%)", "营业总收入同比增长(%)", "归属母公司股东的净利润同比增长(%)"],
                    [["2026-08-22", 22.5, 10.0, 20.0]],
                )
                _write_csv(
                    f10_dir / "2026_Q3" / code / "income.csv",
                    ["公告日期", "营业总收入", "归属母公司股东的净利润"],
                    [["2026-10-28", 14.4e8, 1.65e8]],
                )
                _write_csv(
                    f10_dir / "2026_Q3" / code / "indicators.csv",
                    ["最新公告日期", "销售毛利率(%)", "营业总收入同比增长(%)", "归属母公司股东的净利润同比增长(%)"],
                    [["2026-10-28", 24.5, 20.0, 50.0]],
                )
            gauge = F10Gauge(f10_dir, cache_dir=cache_dir)
            codes = [f"60010{i}" for i in range(4)]

            # Before 2026-10-28 announcement -> still sees 2026_Q2
            mid_oct = gauge.evaluate_sector(codes, "2026-10-20", include_forecasts=False)
            self.assertEqual("native_f10_3stmt", gauge.data_source)
            self.assertEqual([], gauge.load_errors)
            self.assertEqual("2026_Q2", mid_oct["latest_period"])
            self.assertAlmostEqual(2.5, mid_oct["median_gm_change"], places=2)
            self.assertAlmostEqual(-0.25, mid_oct["median_capex_yoy"], places=2)
            self.assertTrue(mid_oct["has_capex_sample"])

            # After 2026-10-28 -> sees 2026_Q3 GM/Rev/NP AND falls back to 2026_Q2 for CapEx YoY
            nov = gauge.evaluate_sector(codes, "2026-11-05", include_forecasts=False)
            self.assertEqual("2026_Q3", nov["latest_period"])
            # V4 D4: single-quarter metrics (Q3 = YTD(Q3) - YTD(Q2)) replace YTD comparisons:
            # GM_q(2026Q3) = (14.4*24.5 - 11*22.5)/3.4 = 30.97%; GM_q(2025Q3) = (12*21 - 10*20)/2 = 26.0%
            self.assertAlmostEqual(4.97, nov["median_gm_change"], places=2)
            # Rev_q: 3.4e8 vs 2.0e8 -> +70%
            self.assertAlmostEqual(0.70, nov["median_rev_yoy"], places=2)
            self.assertTrue(nov["has_capex_sample"])
            self.assertAlmostEqual(-0.25, nov["median_capex_yoy"], places=2)

    def test_float_mcap_leader_beats_high_turnover_junk(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "themeflow"
            mkt = Path(tmp) / "market"
            f10 = Path(tmp) / "f10"

            from datetime import date, timedelta
            days: list[str] = []
            cur = date(2026, 7, 1)
            while len(days) < 75:
                if cur.weekday() < 5:
                    days.append(cur.isoformat())
                cur += timedelta(days=1)

            bench_rows = [[d, 3800.0, 3800.0, 3800.0, 3800.0, 1e8, 1e11] for d in days]
            _write_csv(mkt / "d" / "399300.csv", ["datetime", "open", "close", "high", "low", "vol", "amount"], bench_rows)

            # Cross-exchange turnover unit & 9-column STAR Market normalization test:
            # 600519: Shanghai decimal turnover (amount=5e8, turnover=0.005 -> float_mcap=1000亿)
            # 000333: Shenzhen percent turnover (amount=6e8, turnover=1.2% -> float_mcap=500亿)
            # 688001: STAR 9-column with outstanding_share (amount=3e8, turnover=0.01 -> float_mcap=300亿)
            # 300999: Small-cap high-turnover junk (amount=15e8, turnover=15.0% -> float_mcap=100亿)
            px_mega, px_sz, px_star, px_junk = 100.0, 40.0, 60.0, 20.0
            mega_rows, sz_rows, star_rows, junk_rows = [], [], [], []
            for t, d in enumerate(days):
                g_mega = 0.005 if t >= 50 else 0.001
                g_sz = 0.003 if t >= 50 else 0.001
                g_star = 0.002 if t >= 50 else 0.001
                g_junk = -0.008 if t >= 50 else 0.001
                px_mega *= (1.0 + g_mega)
                px_sz *= (1.0 + g_sz)
                px_star *= (1.0 + g_star)
                px_junk *= (1.0 + g_junk)
                mega_rows.append([d, px_mega, px_mega, px_mega, round(px_mega, 4), 5e6, 5e8, 0.005])
                sz_rows.append([d, px_sz, px_sz, px_sz, round(px_sz, 4), 1.5e7, 6e8, 1.2])
                star_rows.append([d, px_star, px_star, px_star, round(px_star, 4), 5e6, 3e8, 5e8, 0.01])
                junk_rows.append([d, px_junk, px_junk, px_junk, round(px_junk, 4), 7e7, 15e8, 15.0])
            _write_csv(f10 / "price" / "600519" / "price_history.csv", ["date", "open", "high", "low", "close", "volume", "amount", "turnover"], mega_rows)
            _write_csv(f10 / "price" / "000333" / "price_history.csv", ["date", "open", "high", "low", "close", "volume", "amount", "turnover"], sz_rows)
            _write_csv(f10 / "price" / "688001" / "price_history.csv", ["date", "open", "high", "low", "close", "volume", "amount", "outstanding_share", "turnover"], star_rows)
            _write_csv(f10 / "price" / "300999" / "price_history.csv", ["date", "open", "high", "low", "close", "volume", "amount", "turnover"], junk_rows)

            track = TrackDefinition(name="龙头测试", codes=["600519", "000333", "688001", "300999"], archetype=CycleArchetype.SECULAR)
            engine = MarketStructureEngine(
                project_root=root, market_root=mkt, f10_root=f10,
                stock_names={"600519": "沪市大龙头", "000333": "深市大龙头", "688001": "科创中军", "300999": "高换手小票"},
            )
            res = engine.compute_all({"龙头测试": track}, as_of_date=days[-1], eval_dates=[days[-1]])
            latest = res["tracks"]["龙头测试"]["latest"]
            leaders = latest["core_leaders"]
            self.assertEqual(["600519", "000333", "688001", "300999"], [x["code"] for x in leaders])
            self.assertAlmostEqual(1000.0, leaders[0]["mcap_yi"], delta=20.0)
            self.assertAlmostEqual(500.0, leaders[1]["mcap_yi"], delta=20.0)
            self.assertAlmostEqual(300.0, leaders[2]["mcap_yi"], delta=20.0)
            self.assertAlmostEqual(100.0, leaders[3]["mcap_yi"], delta=20.0)
            self.assertIn("rs20_vs_lead", latest)
            self.assertIn("rs20_vs_csi300", latest)
            self.assertIn("crowd_pct_3y", latest)

    def test_supplement_bars_stitching_688_and_market_structure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "themeflow"
            mkt = Path(tmp) / "market"
            f10 = Path(tmp) / "f10"
            supp = root / "data" / "cycle" / "supplement_bars"
            f10.mkdir(parents=True)

            # Build 80 trading days starting 2026-07-01 (weekdays)
            days: list[str] = []
            from datetime import date, timedelta
            cur = date(2026, 7, 1)
            while len(days) < 85:
                if cur.weekday() < 5:
                    days.append(cur.isoformat())
                cur += timedelta(days=1)

            bench_rows = []
            b_px = 3800.0
            for d in days:
                b_px *= 1.001
                bench_rows.append([d, b_px, round(b_px, 2), b_px, b_px, 1e8, 1e11])
            _write_csv(mkt / "d" / "399300.csv", ["datetime", "open", "close", "high", "low", "vol", "amount"], bench_rows)

            # Two normal market/d stocks and two 688* STAR Market supplement stocks
            for idx, code in enumerate(["000001", "000002"]):
                px = 10.0
                rows = []
                for t, d in enumerate(days):
                    gr = 0.004 if t >= 60 else 0.0
                    px *= (1.0 + gr)
                    rows.append([d, px, round(px, 4), px, px, 1e6, 2e8 + idx * 1e7, 0, 0, 0, 0, 0, 0, round(gr, 6)])
                _write_csv(
                    mkt / "d" / f"{code}.csv",
                    ["datetime", "open", "close", "high", "low", "vol", "amount", "c7", "c8", "c9", "c10", "c11", "c12", "grow"],
                    rows,
                )

            for idx, code in enumerate(["688001", "688002"]):
                px = 50.0
                rows = []
                for t, d in enumerate(days):
                    gr = 0.012 if t >= 60 else 0.001
                    px *= (1.0 + gr)
                    rows.append([d, px, px, px, round(px, 4), 2e6, 6e8 + idx * 5e7, round(gr, 6)])
                _write_csv(
                    supp / f"{code}.csv",
                    ["date", "open", "high", "low", "close", "vol", "amount", "grow"],
                    rows,
                )

            track = TrackDefinition(
                name="半导体",
                codes=["000001", "000002", "688001", "688002"],
                archetype=CycleArchetype.SECULAR,
                priority_leader_codes=["688001", "688002", "000001"],
            )
            engine = MarketStructureEngine(
                project_root=root,
                market_root=mkt,
                f10_root=f10,
                stock_names={"688001": "科创龙头A", "688002": "科创龙头B", "000001": "平安银行", "000002": "万科A"},
            )
            res = engine.compute_all({"半导体": track}, as_of_date=days[-1], eval_dates=[days[-1]])
            latest = res["tracks"]["半导体"]["latest"]
            self.assertEqual(days[-1], latest["date"])
            self.assertGreater(latest["rs20_vs_csi300"], 0.05)
            self.assertGreater(latest["leader_rs20"], -0.05)
            leader_codes = [ld["code"] for ld in latest["core_leaders"]]
            self.assertIn("688001", leader_codes)

    def test_state_machine_v3_archetype_split_exhaust_cooling_and_falsification(self):
        rec = TrackStateRecord(name="测试周期")
        base_f10 = {
            "f10_role": "BOTTOM_CLEARANCE_BACKING",
            "median_np_yoy": -0.35,
            "median_gm_change": 1.8,
            "median_rev_yoy": 0.02,
            "diff_chg": 0.06,
            "median_capex_yoy": -0.15,
            "has_capex_sample": True,
        }
        base_info = {"expectation_rung": ExpectationRung.L1_NARRATIVE_POLICY.value, "belief_breakthrough": True, "report_surge": False}

        # 1. Overheated high crowding must block EARLY_INFLECTION
        overheat_mkt = {
            "px_pct_3y": 0.78, "dd_1y": 0.05, "crowd_pct_3y": 0.91, "crowd_pct_250d": 0.91,
            "rs20_vs_lead": 0.04, "rs60_vs_lead": 0.14, "rs120_vs_lead": 0.22,
            "rs20": 0.04, "rs60": 0.14, "leader_rs20": 0.06, "leader_rs60": 0.14,
            "tail_rs20": 0.02, "win_weeks_8w": 5, "breadth_ma60": 0.7,
            "ew_val": 1.2, "ld_val": 1.3, "base_low_60d": 1.0, "leader_low_60d": 1.05,
        }
        step1 = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=overheat_mkt, f10=base_f10, info=base_info, week_key="2026-W40", as_of_date="2026-10-09")
        self.assertEqual(CycleStage.BOTTOM_CLEARANCE.value, step1["stage"])

        # 2. Genuine low-crowding cyclical inflection -> EARLY_INFLECTION
        early_mkt = {
            "px_pct_3y": 0.22, "dd_1y": 0.35, "crowd_pct_3y": 0.28, "crowd_pct_250d": 0.28,
            "rs20_vs_lead": 0.025, "rs60_vs_lead": 0.01, "rs120_vs_lead": 0.02,
            "rs20": 0.025, "rs60": 0.01, "leader_rs20": 0.04, "leader_rs60": 0.03,
            "tail_rs20": 0.01, "win_weeks_8w": 3, "breadth_ma60": 0.45,
            "ew_val": 1.05, "ld_val": 1.08, "base_low_60d": 1.00, "leader_low_60d": 1.02,
        }
        step2 = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=early_mkt, f10=base_f10, info=base_info, week_key="2026-W41", as_of_date="2026-10-16")
        self.assertEqual(CycleStage.EARLY_INFLECTION.value, step2["stage"])

        # 2b. Secular archetype allows higher crowding (<=0.78) when margin & revenue expand (V3_F split)
        sec_rec = TrackStateRecord(name="测试成长")
        sec_mkt = {**early_mkt, "px_pct_3y": 0.62, "crowd_pct_3y": 0.60}
        sec_f10 = {"median_gm_change": 1.5, "median_rev_yoy": 0.18, "diff_chg": 0.04, "median_np_yoy": 0.25}
        sec_step = evaluate_cycle_step(sec_rec, archetype=CycleArchetype.SECULAR, market=sec_mkt, f10=sec_f10, info={"belief_breakthrough": False}, week_key="2026-W41", as_of_date="2026-10-16")
        self.assertEqual(CycleStage.EARLY_INFLECTION.value, sec_step["stage"])

        # 3. Confirmation -> EXPECTATION_EXPANSION
        exp_mkt = {**early_mkt, "rs60_vs_lead": 0.06, "rs60": 0.06, "win_weeks_8w": 6, "breadth_ma60": 0.65}
        step3 = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=exp_mkt, f10=base_f10, info=base_info, week_key="2026-W42", as_of_date="2026-10-23")
        self.assertEqual(CycleStage.EXPECTATION_EXPANSION.value, step3["stage"])

        # 3b. Short-term price pullback (rs20=-7%) moves to TREND_COOLING, NOT FALSIFIED (V3 anti-crash-stop fix)
        rec_pull = TrackStateRecord(name="回调测试", stage=CycleStage.EXPECTATION_EXPANSION, weeks_in_stage=3)
        pull_mkt = {**exp_mkt, "rs20_vs_lead": -0.07, "rs20": -0.07}
        pull_res = evaluate_cycle_step(rec_pull, archetype=CycleArchetype.SECULAR, market=pull_mkt, f10=sec_f10, info={"belief_breakthrough": False}, week_key="2026-W43", as_of_date="2026-10-30")
        self.assertEqual(CycleStage.TREND_COOLING.value, pull_res["stage"])

        # 4. Late-stage overheat -> EXPECTATION_PRICED_IN, then breakdown -> FALSIFIED
        priced_f10 = {"f10_role": "HIGH_REALIZATION_WARNING", "median_np_yoy": 0.45, "median_gm_change": 1.0}
        priced_mkt = {**exp_mkt, "px_pct_3y": 0.85, "crowd_pct_3y": 0.90, "rs60_vs_lead": 0.14}
        step4 = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=priced_mkt, f10=priced_f10, info=base_info, week_key="2026-W43", as_of_date="2026-10-30")
        self.assertEqual(CycleStage.EXPECTATION_PRICED_IN.value, step4["stage"])
        self.assertTrue(step4["is_true_overheat"])

        brk_mkt = {**priced_mkt, "rs20_vs_lead": -0.04, "rs20": -0.04}
        step4b = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=brk_mkt, f10=priced_f10, info=base_info, week_key="2026-W44", as_of_date="2026-11-06")
        self.assertEqual(CycleStage.FALSIFIED.value, step4b["stage"])

        # 4b. Supply overexpansion top (CapEx >= +25% + high crowding >= 80%) -> EXPECTATION_PRICED_IN
        rec_cap = TrackStateRecord(name="产能过热", stage=CycleStage.TREND_SUSTAINING, weeks_in_stage=5)
        cap_mkt = {**exp_mkt, "px_pct_3y": 0.70, "crowd_pct_3y": 0.84, "rs60_vs_lead": 0.04}
        cap_f10 = {"median_capex_yoy": 0.32, "has_capex_sample": True, "median_gm_change": 0.5}
        cap_res = evaluate_cycle_step(rec_cap, archetype=CycleArchetype.CYCLICAL, market=cap_mkt, f10=cap_f10, info={}, week_key="2026-W44", as_of_date="2026-11-06")
        self.assertEqual(CycleStage.EXPECTATION_PRICED_IN.value, cap_res["stage"])

        # 5. Hard falsification trigger -> FALSIFIED, then reversible re-entry later
        rec2 = TrackStateRecord(name="测试证伪", stage=CycleStage.EARLY_INFLECTION, weeks_in_stage=3, stage_anchor_low=1.0, leader_anchor_low=1.02)
        fal = evaluate_cycle_step(
            rec2, archetype=CycleArchetype.SECULAR, market=early_mkt, f10=sec_f10, info=base_info,
            week_key="2026-W44", as_of_date="2026-11-06",
            weekly_delta={"delta_direction": "falsified", "falsification_triggered": True},
        )
        self.assertEqual(CycleStage.FALSIFIED.value, fal["stage"])

        reentry = evaluate_cycle_step(rec2, archetype=CycleArchetype.SECULAR, market=early_mkt, f10=sec_f10, info=base_info, week_key="2026-W45", as_of_date="2026-11-13")
        self.assertEqual(CycleStage.EARLY_INFLECTION.value, reentry["stage"])

        # 6. 8-week timeout in EARLY_INFLECTION with deteriorating fundamentals -> FALSIFIED
        rec3 = TrackStateRecord(name="超时测试", stage=CycleStage.EARLY_INFLECTION, weeks_in_stage=8, stage_anchor_low=1.0, leader_anchor_low=1.02, last_eval_week="2026-W45")
        weak_mkt = {**early_mkt, "rs20_vs_lead": -0.01, "rs60_vs_lead": -0.02, "rs60": -0.02, "win_weeks_8w": 2}
        weak_f10 = {"median_gm_change": -1.2, "diff_chg": -0.05, "has_capex_sample": False}
        timeout_res = evaluate_cycle_step(rec3, archetype=CycleArchetype.CYCLICAL, market=weak_mkt, f10=weak_f10, info={"belief_breakthrough": False}, week_key="2026-W46", as_of_date="2026-11-20")
        self.assertEqual(CycleStage.FALSIFIED.value, timeout_res["stage"])

    def test_maintenance_cleanup_and_compaction(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            opp = root / "data" / "opportunity"
            state_dir = root / "data" / "state"
            state_dir.mkdir(parents=True)

            reg = WatchRegistry(opp / "watch_registry.json")
            reg.save_record(WatchRecord(
                industry_id="ind_test_01",
                industry_name="商业航天",
                normalized_industry_name="商业航天",
                status=WatchStatus.ACTIVE,
                created_at="2026-10-01T00:00:00+08:00",
                updated_at="2026-10-01T00:00:00+08:00",
                next_run_at="2026-11-26T00:00:00+08:00",
                pending_verification_ids=["legacy_1", "legacy_2"],
            ))
            pv = PendingVerificationQueue(opp / "pending_verifications.json")
            for idx in range(1, 3):
                pv.enqueue(PendingVerification(
                    verification_id=f"legacy_{idx}",
                    industry_id="ind_test_01",
                    claim_id=f"old_claim_{idx}",
                    claim=f"noisy telegram fragment {idx}",
                    expected_at="2026-10-15",
                    due_at="2026-10-20",
                    source_refs=["tg"],
                    pass_conditions=["p"],
                    fail_conditions=["f"],
                    playbook_version="v1",
                    created_at="2026-10-01T00:00:00+08:00",
                    available_at="2026-10-01T00:00:00+08:00",
                ))

            res = archive_legacy_verifications_and_seed_milestones(project_root=root, as_of_date="2026-11-26")
            self.assertEqual(2, res["archived_legacy_count"])
            self.assertGreaterEqual(res["seeded_milestone_count"], 3)

            pv2 = PendingVerificationQueue(opp / "pending_verifications.json")
            self.assertEqual(VerificationStatus.UNVERIFIED, pv2.get("legacy_1").status)
            active_items = [x for x in pv2.list(industry_id="ind_test_01") if x.status == VerificationStatus.PENDING]
            self.assertGreaterEqual(len(active_items), 3)
            self.assertLessEqual(len(active_items), 5)

            # Verify themes_current compaction preserves trade_research_mcp fields
            (state_dir / "themes_current.json").write_text(
                json.dumps({f"noise_{i}": {"name": f"noise_{i}"} for i in range(600)}),
                encoding="utf-8",
            )
            compact_res = compact_themes_current(
                project_root=root,
                l1_rows=[{
                    "name": "商业航天", "stage": "early_inflection", "early_triggered_at": "2026-11-20",
                    "core_leaders": [{"code": "600118"}], "sample_codes": ["600118", "002025"],
                    "expectation_rung": "L2_channel_price", "archetype": "secular", "sort_score": 78.5, "is_watched": True,
                }],
                as_of_date="2026-11-26",
            )
            self.assertEqual(1, compact_res["compacted_count"])
            compacted = json.loads((state_dir / "themes_current.json").read_text(encoding="utf-8"))
            self.assertEqual("ignition", compacted["商业航天"]["state"])
            self.assertEqual(["600118"], compacted["商业航天"]["core_pool"])
            self.assertTrue((state_dir / "themes_current.legacy_backup.json").exists())

    def test_weekly_delta_fallback_and_ignores_reasoning_content(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "configs" / "themeflow.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text("{}", encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(json.dumps({"tasks": {"cycle_weekly_delta": "deepseek"}, "providers": {}}), encoding="utf-8")

            track = TrackDefinition(
                name="创新药", codes=["688235"], archetype=CycleArchetype.SECULAR,
                is_watched=True, industry_id="ind_cx", aliases=["创新药", "BD"],
            )
            det = run_weekly_delta_for_track(
                project_root=root, config_path=cfg, track=track,
                market_metrics={"rs20": 0.03, "leader_rs20": 0.04},
                f10_summary={"f10_role_label": "低谷出清背书"},
                info_summary={"expectation_rung": "L2_channel_price", "delta_vs_prev_30d": 1.2, "belief_trend": "uptrend"},
                stage="early_inflection", as_of_date="2026-11-26", use_llm=False,
            )
            self.assertEqual("deterministic_fallback", det["source"])
            self.assertEqual("strengthening", det["delta_direction"])
            self.assertNotIn("buy_price", det)
            self.assertNotIn("stop_loss", det)

            class _FakeRouter:
                def call(self, *args, **kwargs):
                    return {
                        "choices": [{
                            "message": {
                                "reasoning_content": "NEVER_LEAK_REASONING_TEXT",
                                "content": json.dumps({
                                    "expectation_rung": "L3_order_forecast",
                                    "delta_direction": "strengthening",
                                    "falsification_triggered": False,
                                    "falsification_reason": None,
                                    "delta_summary": "出海BD订单催化持续落地，预期上台阶至L3。",
                                    "confirmed_catalysts": ["重磅BD授权落地"],
                                    "invalidator_hits": [],
                                    "milestone_progress": ["L2->L3确认"],
                                }, ensure_ascii=False),
                            }
                        }]
                    }

            with patch("themeflow.llm.config_loader.load_llm_router", return_value=_FakeRouter()):
                llm_res = run_weekly_delta_for_track(
                    project_root=root, config_path=cfg, track=track,
                    market_metrics={"rs20": 0.03, "leader_rs20": 0.04},
                    f10_summary={}, info_summary={}, stage="early_inflection", as_of_date="2026-11-26", use_llm=True,
                )
            self.assertEqual("llm", llm_res["source"])
            self.assertEqual("L3_order_forecast", llm_res["expectation_rung"])
            self.assertNotIn("NEVER_LEAK_REASONING_TEXT", json.dumps(llm_res, ensure_ascii=False))

    def test_gui_servers_cycle_radar_and_l2_cockpit_apis(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "configs" / "themeflow.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"reports_root": str(root / "reports"), "market_root": str(root / "mkt"), "info_root": str(root / "info")}), encoding="utf-8")
            (root / "data" / "cycle").mkdir(parents=True)
            (root / "data" / "opportunity").mkdir(parents=True)

            (root / "data" / "cycle" / "l1_radar_latest.json").write_text(json.dumps({
                "as_of_date": "2026-11-26",
                "total_tracks": 1,
                "stocks_loaded": 50,
                "mkt_breadth60": 0.42,
                "stage_counts": {"early_inflection": 1},
                "boards": {"early_inflection": [{"name": "光通信", "stage": "early_inflection", "stage_label": "早期反转试探", "archetype": "secular", "market": {"rs20": 0.04, "leader_rs20": 0.06}, "core_leaders": []}]},
                "tracks": [{"name": "光通信", "stage": "early_inflection", "stage_label": "早期反转试探", "archetype": "secular", "market": {"rs20": 0.04}, "core_leaders": []}],
            }, ensure_ascii=False), encoding="utf-8")

            gui_srv = ThemeFlowGuiServer(("127.0.0.1", 0), root, cfg)
            t1 = threading.Thread(target=gui_srv.serve_forever, daemon=True)
            t1.start()
            try:
                conn = HTTPConnection(*gui_srv.server_address, timeout=3)
                conn.request("GET", "/api/cycle-radar")
                resp = conn.getresponse()
                data = json.loads(resp.read())
                self.assertEqual(200, resp.status)
                self.assertTrue(data["exists"])
                self.assertEqual(1, data["total_tracks"])
                conn.close()
            finally:
                gui_srv.shutdown()
                gui_srv.server_close()
                t1.join(timeout=3)

            # Verify 8766 endpoints serve cycle_summary and weekly_delta
            reg = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
            reg.save_record(WatchRecord(
                industry_id="ind_opt", industry_name="光通信", normalized_industry_name="光通信",
                status=WatchStatus.ACTIVE, created_at="2026-11-26T00:00:00+08:00",
                updated_at="2026-11-26T00:00:00+08:00", next_run_at="2026-11-26T00:00:00+08:00",
                cycle_stage="early_inflection", cycle_archetype="secular", expectation_rung="L2_channel_price",
            ))
            (root / "data" / "cycle" / "l2_watched_latest.json").write_text(json.dumps({
                "as_of_date": "2026-11-26",
                "industries": {"ind_opt": {"name": "光通信", "stage": "early_inflection", "stage_label": "早期反转试探", "archetype": "secular", "expectation_rung": "L2_channel_price", "market": {"rs20": 0.04}, "f10": {"f10_role_label": "边际企稳初现"}}},
            }, ensure_ascii=False), encoding="utf-8")
            save_weekly_delta_results(root, {"ind_opt": {"industry_id": "ind_opt", "industry_name": "光通信", "delta_direction": "strengthening", "delta_summary": "800G需求上修"}}, append_history=False)

            opp_srv = OpportunityGuiServer(("127.0.0.1", 0), root)
            t2 = threading.Thread(target=opp_srv.serve_forever, daemon=True)
            t2.start()
            try:
                conn = HTTPConnection(*opp_srv.server_address, timeout=3)
                conn.request("GET", "/api/industries")
                resp = conn.getresponse()
                listed = json.loads(resp.read())
                self.assertEqual(200, resp.status)
                self.assertEqual("early_inflection", listed["records"][0]["cycle_summary"]["stage"])
                conn.close()

                conn = HTTPConnection(*opp_srv.server_address, timeout=3)
                conn.request("GET", "/api/industries/ind_opt")
                resp = conn.getresponse()
                detail = json.loads(resp.read())
                self.assertEqual(200, resp.status)
                self.assertEqual("strengthening", detail["weekly_delta"]["delta_direction"])
                conn.close()
            finally:
                opp_srv.shutdown()
                opp_srv.server_close()
                t2.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
