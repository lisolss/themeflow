"""ThemeFlow Cycle V4 P0 data-fix regression tests (D1 / D2 / D3 / D4 / D6 / D7 / D8)."""
from __future__ import annotations

import csv
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from themeflow.cycle.f10_gauge import F10Gauge
from themeflow.cycle.market_structure import MarketStructureEngine, _member_mask
from themeflow.cycle.models import CycleArchetype, CycleStage, TrackDefinition, TrackStateRecord
from themeflow.cycle.state_machine import evaluate_cycle_step
from themeflow.cycle.universe import _archetype_for, load_archetype_config


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def _weekdays(n: int, start: date = date(2026, 7, 1)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


HDR8 = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
HDR9 = ["date", "open", "high", "low", "close", "volume", "amount", "outstanding_share", "turnover"]


class CycleV4DataFixTests(unittest.TestCase):
    def _build_price_fixture(self, tmp: Path) -> tuple[Path, Path, Path, list[str]]:
        root = tmp / "themeflow"
        mkt = tmp / "market"
        f10 = tmp / "f10"
        days = _weekdays(75)
        _write_csv(mkt / "d" / "399300.csv", ["datetime", "open", "close", "high", "low", "vol", "amount"],
                   [[d, 3800, 3800, 3800, 3800, 1e8, 1e11] for d in days])
        px = {"600519": 100.0, "000333": 40.0, "688001": 60.0, "300999": 20.0, "601398": 5.0, "601999": 8.0}
        rows: dict[str, list[list[object]]] = {k: [] for k in px}
        for d in days:
            for k in px:
                px[k] *= 1.001
            rows["600519"].append([d, 0, 0, 0, round(px["600519"], 4), 5e6, 5e8, 0.005])        # decimal, 1000亿
            rows["000333"].append([d, 0, 0, 0, round(px["000333"], 4), 1.5e7, 6e8, 1.2])         # percent, 500亿
            rows["688001"].append([d, 0, 0, 0, round(px["688001"] / 2, 4), 5e6, 3e8, 5e8, 0.01])  # 9-col, QFQ close != vwap
            rows["300999"].append([d, 0, 0, 0, round(px["300999"], 4), 7e7, 15e8, 15.0])         # percent junk, 100亿
            rows["601398"].append([d, 0, 0, 0, round(px["601398"], 4), 5e8, 25e8, 0.185])        # percent but max < 1.0
            rows["601999"].append([d, 0, 0, 0, round(px["601999"], 4), 1e7, 8e7, 0.07])          # ambiguous
        for k in ("600519", "000333", "300999", "601398", "601999"):
            _write_csv(f10 / "price" / k / "price_history.csv", HDR8, rows[k])
        _write_csv(f10 / "price" / "688001" / "price_history.csv", HDR9, rows["688001"])
        _write_csv(f10 / "2026_Q1" / "601398" / "balance.csv", ["报告日", "实收资本(或股本)", "公告日期"],
                   [["20260331", 3.56e11, "2026-04-29"]])
        return root, mkt, f10, days

    def test_d2_float_mcap_units_vwap_and_overrides(self):
        with TemporaryDirectory() as tmp_s:
            root, mkt, f10, days = self._build_price_fixture(Path(tmp_s))
            track = TrackDefinition(name="T", codes=["600519", "000333", "688001", "300999", "601398", "601999"],
                                    archetype=CycleArchetype.SECULAR)
            res = MarketStructureEngine(project_root=root, market_root=mkt, f10_root=f10).compute_all(
                {"T": track}, as_of_date=days[-1], eval_dates=[days[-1]])
            caps = {x["code"]: x["mcap_yi"] for x in res["tracks"]["T"]["latest"]["core_leaders"]}
            self.assertAlmostEqual(1000.0, caps["600519"], delta=30.0)
            self.assertAlmostEqual(500.0, caps["000333"], delta=20.0)
            self.assertAlmostEqual(300.0, caps["688001"], delta=10.0)   # vwap(60) x 5e8 shares, not QFQ close(30)
            self.assertAlmostEqual(100.0, caps["300999"], delta=5.0)
            self.assertAlmostEqual(25e8 / 0.00185 / 1e8, caps["601398"], delta=200.0)  # percent file with max < 1
            self.assertIn("601999", res["mcap_scale_flags"])

            (root / "configs").mkdir(parents=True, exist_ok=True)
            (root / "configs" / "mcap_scale_overrides.json").write_text(
                json.dumps({"overrides": {"601999": {"scale": 1}}}), encoding="utf-8")
            res2 = MarketStructureEngine(project_root=root, market_root=mkt, f10_root=f10).compute_all(
                {"T": track}, as_of_date=days[-1], eval_dates=[days[-1]])
            self.assertNotIn("601999", res2["mcap_scale_flags"])
            self.assertEqual(1, res2["mcap_scale_methods"].get("override"))

    def test_d7_member_cap_is_point_in_time(self):
        with TemporaryDirectory() as tmp_s:
            root, mkt, f10, days = self._build_price_fixture(Path(tmp_s))
            track = TrackDefinition(name="W", codes=["600519", "000333", "688001", "300999", "601398", "601999"],
                                    archetype=CycleArchetype.SECULAR, core_codes=["300999"], max_codes=3)
            res = MarketStructureEngine(project_root=root, market_root=mkt, f10_root=f10).compute_all(
                {"W": track}, as_of_date=days[-1], eval_dates=[days[-1]])
            members = res["tracks"]["W"]["member_codes"]
            self.assertEqual({"300999", "601398", "600519"}, set(members))
            leaders = {x["code"] for x in res["tracks"]["W"]["latest"]["core_leaders"]}
            self.assertTrue(leaders <= set(members))

        sub = np.array([
            [np.nan, 1, 1, 1, 1],
            [np.nan, 5, 5, 1, 1],
            [np.nan, 3, 3, 9, 9],
            [np.nan, 2, 2, 2, 2],
            [np.nan, 4, 4, 4, 4],
            [np.nan, .5, .5, .5, .5],
        ])
        c2r = {c: i for i, c in enumerate("abcdef")}
        tdef = TrackDefinition(name="x", codes=list("abcdef"), archetype=CycleArchetype.CYCLICAL, core_codes=["a"], max_codes=3)
        mm = _member_mask(list(range(6)), tdef, c2r, sub)
        self.assertEqual([True, False, False, False, False, False], mm[:, 1].tolist())  # no lagged cap yet
        self.assertEqual([True, True, False, False, True, False], mm[:, 2].tolist())    # uses day-1 caps
        self.assertEqual([True, False, True, False, True, False], mm[:, 4].tolist())    # uses day-3 caps

    def test_d4_d6_single_quarter_and_consistent_np_basis(self):
        with TemporaryDirectory() as tmp_s:
            f10 = Path(tmp_s) / "f10"
            codes = ["600200", "600201", "600202"]
            for code in codes:
                # 2025: 83-col style income (has cost, total and parent net profit)
                _write_csv(f10 / "2025_Q1" / code / "income.csv",
                           ["报告日", "营业总收入", "营业成本", "净利润", "归属于母公司所有者的净利润", "公告日期"],
                           [["20250331", 10e8, 8e8, 2.0e8, 1.0e8, "2025-04-25"]])
                # 2026: 7-col style income (no cost, only total net profit) + indicators GM
                _write_csv(f10 / "2026_Q1" / code / "income.csv",
                           ["报告日", "营业总收入", "营业收入", "净利润", "每股收益", "每股经营现金流量", "最新公告日期"],
                           [["20260331", 10e8, 10e8, 2.2e8, 0.1, 0.1, "2026-04-25"]])
                _write_csv(f10 / "2026_Q1" / code / "indicators.csv",
                           ["报告日", "净资产收益率(%)", "毛利率(%)", "每股收益", "每股净资产", "每股经营现金流量", "营业总收入同比增长(%)", "净利润同比增长(%)"],
                           [["20260331", 5, 22.0, 0.1, 1, 0.1, 0.0, 10.0]])
            gauge = F10Gauge(f10, cache_dir=Path(tmp_s) / "cache")
            res = gauge.evaluate_sector(codes, "2026-05-10", include_forecasts=False)
            self.assertAlmostEqual(0.10, res["median_np_yoy"], places=3)   # total vs total, not total vs parent
            self.assertAlmostEqual(2.0, res["median_gm_change"], places=2)  # cost-based 20% -> indicators 22%

            empty = gauge.evaluate_sector(["999999"], "2026-05-10", include_forecasts=False)
            self.assertIsNone(empty["median_gm_change"])
            self.assertIsNone(empty["diff_chg"])
            self.assertEqual("NO_DATA", empty["f10_role"])

    def test_d3_missing_data_never_satisfies_conditions(self):
        mkt = {"px_pct_3y": 0.22, "crowd_pct_3y": 0.28, "rs20_vs_lead": 0.025, "rs60_vs_lead": 0.03,
               "win_weeks_8w": 3, "breadth_ma60": 0.45, "ew_val": 1.05, "ld_val": 1.08,
               "base_low_60d": 1.0, "leader_low_60d": 1.02}
        rec = TrackStateRecord(name="x")
        step = evaluate_cycle_step(rec, archetype=CycleArchetype.CYCLICAL, market=mkt, f10={}, info={},
                                   week_key="2026-W40", as_of_date="2026-10-02")
        self.assertEqual(CycleStage.BOTTOM_CLEARANCE.value, step["stage"])

        rec2 = TrackStateRecord(name="y", stage=CycleStage.EARLY_INFLECTION, weeks_in_stage=2)
        step2 = evaluate_cycle_step(rec2, archetype=CycleArchetype.CYCLICAL, market=mkt, f10={}, info={},
                                    week_key="2026-W41", as_of_date="2026-10-09")
        self.assertEqual(CycleStage.EARLY_INFLECTION.value, step2["stage"])

    def test_d1_defensive_gate_and_config(self):
        mkt = {"px_pct_3y": 0.45, "crowd_pct_3y": 0.28, "rs20_vs_lead": 0.025, "rs60_vs_lead": 0.01,
               "win_weeks_8w": 3, "ew_val": 1.05, "ld_val": 1.08, "base_low_60d": 1.0, "leader_low_60d": 1.02}
        blocked = evaluate_cycle_step(TrackStateRecord(name="d"), archetype=CycleArchetype.DEFENSIVE, market=mkt,
                                      f10={"median_gm_change": 1.0}, info={}, week_key="W1", as_of_date="2026-10-02")
        self.assertEqual(CycleStage.BOTTOM_CLEARANCE.value, blocked["stage"])
        allowed = evaluate_cycle_step(TrackStateRecord(name="d2"), archetype=CycleArchetype.DEFENSIVE,
                                      market={**mkt, "px_pct_3y": 0.35}, f10={"median_gm_change": 1.0}, info={},
                                      week_key="W1", as_of_date="2026-10-02")
        self.assertEqual(CycleStage.EARLY_INFLECTION.value, allowed["stage"])

        fallback = load_archetype_config(None)
        self.assertEqual("secular", fallback["影视音像"])
        self.assertEqual("defensive", fallback["银行"])
        self.assertEqual(CycleArchetype.CYCLICAL, _archetype_for("电气设备", fallback))

        with TemporaryDirectory() as tmp_s:
            proj = Path(tmp_s)
            (proj / "configs").mkdir()
            (proj / "configs" / "cycle_archetypes.json").write_text(
                json.dumps({"_comment": "x", "tracks": {"港口": "defensive", "出版业": "secular"}}, ensure_ascii=False),
                encoding="utf-8")
            cfg = load_archetype_config(proj)
            self.assertEqual("defensive", cfg["港口"])
            self.assertNotIn("_comment", cfg)
            self.assertEqual(CycleArchetype.CYCLICAL, _archetype_for("未列出行业", cfg))

    def test_d8_llm_alone_cannot_falsify(self):
        mkt = {"px_pct_3y": 0.22, "crowd_pct_3y": 0.28, "rs20_vs_lead": 0.025, "rs60_vs_lead": 0.01,
               "win_weeks_8w": 3, "ew_val": 1.05, "ld_val": 1.08, "base_low_60d": 1.0, "leader_low_60d": 1.02}
        rec = TrackStateRecord(name="l", stage=CycleStage.EARLY_INFLECTION, weeks_in_stage=3)
        step = evaluate_cycle_step(
            rec, archetype=CycleArchetype.SECULAR, market=mkt,
            f10={"median_gm_change": 1.5, "median_rev_yoy": 0.1}, info={},
            week_key="2026-W44", as_of_date="2026-10-30",
            weekly_delta={"source": "llm", "falsification_triggered": True, "delta_direction": "falsified"},
        )
        self.assertNotEqual(CycleStage.FALSIFIED.value, step["stage"])


if __name__ == "__main__":
    unittest.main()
