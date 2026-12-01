"""ThemeFlow Cycle V4.1 unit tests: Leader Purity Engine, PIT ZYGC, Layer 2 LOO Correlation & 4-Factor Scoring."""
from __future__ import annotations

import csv
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from themeflow.cycle.market_structure import (
    MarketStructureEngine,
    _member_mask,
    _rolling_corr_lagged,
)
from themeflow.cycle.models import CycleArchetype, TrackDefinition
from themeflow.cycle.purity import (
    TrackPurityResolver,
    is_st_or_delisting_name,
    score_zygc_report,
    to_em_symbol,
    zygc_available_date,
)


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _weekdays(n: int, start: date = date(2026, 1, 5)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


class CycleV41PurityTests(unittest.TestCase):
    def test_zygc_available_date_and_pit_visibility(self) -> None:
        self.assertEqual("2026-05-01", zygc_available_date("2026-03-31"))
        self.assertEqual("2026-09-01", zygc_available_date("2026-06-30"))
        self.assertEqual("2026-11-01", zygc_available_date("2026-09-30"))
        self.assertEqual("2026-05-01", zygc_available_date("2025-12-31"))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "configs").mkdir(parents=True)
            (root / "data" / "cycle").mkdir(parents=True)
            (root / "configs" / "track_purity_anchors.json").write_text(
                json.dumps({
                    "tracks": {
                        "商业航天": {
                            "business_keywords": ["卫星", "宇航"],
                            "exclude_business_keywords": ["消费电子"],
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "data" / "cycle" / "zygc_cache.json").write_text(
                json.dumps({
                    "stocks": {
                        "600118": {
                            "updated_at": "2026-11-27",
                            "reports": [
                                {
                                    "report_date": "2025-12-31",
                                    "available_date": "2026-05-01",
                                    "items": [{"cat": "按产品分类", "name": "宇航制造", "rev": 0.80, "profit": 0.75}],
                                },
                                {
                                    "report_date": "2026-06-30",
                                    "available_date": "2026-09-01",
                                    "items": [{"cat": "按产品分类", "name": "宇航制造及卫星应用", "rev": 0.98, "profit": 0.92}],
                                },
                            ],
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            res = TrackPurityResolver(root)
            tcfg = res.track_cfgs["商业航天"]
            # Before 2025 annual is available -> None
            p0, ex0 = res.get_zygc_purity_pit("600118", tcfg, "2026-04-15")
            self.assertIsNone(p0)
            self.assertFalse(ex0)
            # Between May 1 and Aug 31 -> sees 2025 annual (0.80), NOT 2026 H1 (0.98)
            p1, ex1 = res.get_zygc_purity_pit("600118", tcfg, "2026-08-15")
            self.assertAlmostEqual(0.80, p1 or 0.0, places=3)
            self.assertFalse(ex1)
            # On/after Sep 1 -> sees 2026 H1 (0.98)
            p2, ex2 = res.get_zygc_purity_pit("600118", tcfg, "2026-09-01")
            self.assertAlmostEqual(0.98, p2 or 0.0, places=3)
            self.assertFalse(ex2)

    def test_score_zygc_report_no_double_count_and_exclude_wins(self) -> None:
        items = [
            # Both product & industry breakdown present (must NOT sum to 1.60!)
            {"cat": "按产品分类", "name": "宇航制造及卫星应用", "rev": 0.82, "profit": 0.91},
            {"cat": "按行业分类", "name": "航空航天制造", "rev": 0.80, "profit": 0.88},
            {"cat": "按地区分类", "name": "华北卫星基地", "rev": 0.95, "profit": 0.95},  # must ignore region
        ]
        pur, excl, is_ex = score_zygc_report(
            items,
            business_keywords=["卫星", "宇航", "航天"],
            exclude_business_keywords=["消费电子"],
        )
        self.assertAlmostEqual(0.91, pur, places=3)
        self.assertEqual(0.0, excl)
        self.assertFalse(is_ex)

        # Peripheral mega-cap dominated by excluded business (exclude keyword overrides positive keyword)
        lux = [
            {"cat": "按行业分类", "name": "消费电子", "rev": 0.70, "profit": 0.61},
            {"cat": "按行业分类", "name": "汽车电子", "rev": 0.19, "profit": 0.22},
            {"cat": "按行业分类", "name": "通讯及数据中心", "rev": 0.10, "profit": 0.14},
        ]
        pur2, excl2, is_ex2 = score_zygc_report(
            lux,
            business_keywords=["卫星", "航天", "电子"],
            exclude_business_keywords=["消费电子", "汽车电子"],
        )
        self.assertEqual(0.0, pur2)
        self.assertGreaterEqual(excl2, 0.70)
        self.assertTrue(is_ex2)

    def test_resolver_csi_zygc_blacklist_drift_and_backtest_pit_isolation(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "configs").mkdir(parents=True)
            (root / "data" / "cycle" / "csi_cons").mkdir(parents=True)
            (root / "configs" / "track_purity_anchors.json").write_text(
                json.dumps({
                    "tracks": {
                        "商业航天": {
                            "csi_indices": ["931594"],
                            "use_csi_pool": True,
                            "max_codes": 30,
                            "core_whitelist": ["601698", "600118"],
                            "exclude_blacklist": ["601728"],
                            "business_keywords": ["卫星", "宇航"],
                            "exclude_business_keywords": ["消费电子"],
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "data" / "cycle" / "csi_cons" / "931594.json").write_text(
                json.dumps({
                    "index_code": "931594",
                    "index_name": "卫星产业",
                    "constituents": [
                        {"code": "601698", "name": "中国卫通", "weight": 10.1},
                        {"code": "600118", "name": "中国卫星", "weight": 10.0},
                        {"code": "600879", "name": "航天电子", "weight": 8.5},
                    ],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "data" / "cycle" / "zygc_cache.json").write_text(
                json.dumps({
                    "stocks": {
                        "002475": {
                            "updated_at": "2026-11-27",
                            "reports": [{
                                "report_date": "2025-12-31",
                                "available_date": "2026-05-01",
                                "items": [{"cat": "按行业分类", "name": "消费电子", "rev": 0.72, "profit": 0.65}],
                            }],
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            resolver = TrackPurityResolver(root)
            live = resolver.resolve_track(
                "商业航天",
                raw_codes=["601728", "002475", "600118"],
                playbook_codes=["600118"],
                as_of_date="2026-11-27",
                is_backtest=False,
            )
            self.assertNotIn("601728", live["candidate_codes"])   # blacklisted
            self.assertNotIn("002475", live["candidate_codes"])   # ZYGC-excluded
            self.assertIn("601698", live["candidate_codes"])      # CSI + whitelist
            self.assertIn("600879", live["candidate_codes"])      # CSI pool
            self.assertGreater(live["csi_weights"].get("601698", 0.0), 9.0)
            # Playbook missed 中国卫通 (601698) and 航天电子 (600879) -> drift reported
            drift_codes = {d["code"] for d in live["playbook_drift"]}
            self.assertIn("601698", drift_codes)
            self.assertIn("600879", drift_codes)

            # Backtest mode: CSI weights MUST be disabled to prevent 2026 future-index leakage
            bt = resolver.resolve_track(
                "商业航天",
                raw_codes=["601728", "002475", "600118"],
                playbook_codes=["600118"],
                as_of_date="2025-01-01",
                is_backtest=True,
            )
            self.assertEqual({}, bt["csi_weights"])
            self.assertNotIn("601728", bt["candidate_codes"])
            # 2025-12-31 ZYGC not visible on 2025-01-01
            self.assertNotIn("002475", bt["zygc_ratios"])

    def test_rolling_corr_lagged_strict_pit_zero_same_day_leakage(self) -> None:
        rng = np.random.default_rng(42)
        T = 160
        x = rng.normal(0.0, 0.02, size=(2, T))
        y = x + rng.normal(0.0, 0.01, size=(2, T))
        c1 = _rolling_corr_lagged(x, y, window=60, min_obs=30)

        # Mutate ONLY day t=120 drastically; day 120 correlation MUST remain bit-for-bit identical!
        x2 = x.copy()
        y2 = y.copy()
        x2[0, 120] = 0.25
        y2[0, 120] = -0.25
        c2 = _rolling_corr_lagged(x2, y2, window=60, min_obs=30)
        self.assertAlmostEqual(float(c1[0, 120]), float(c2[0, 120]), places=12)
        # Day 121 SHOULD reflect the day-120 shock
        self.assertLess(float(c2[0, 121]), float(c1[0, 121]))
        # Early warmup (< min_obs) must be NaN
        self.assertTrue(np.isnan(c1[0, 29]))
        self.assertFalse(np.isnan(c1[0, 30]))

    def test_layer2_excess_corr_blocks_same_industry_megacap_and_st(self) -> None:
        """Mirror 中国卫通 vs 中国电信 (both in 电信运营) + ST stock exclusion."""
        rng = np.random.default_rng(7)
        days = _weekdays(160)
        T = len(days)

        # Latent factors: market, pure_sat, telecom_home, apple_home
        f_mkt = rng.normal(0.0003, 0.010, size=T)
        f_sat = rng.normal(0.0005, 0.020, size=T)
        f_tel = rng.normal(0.0001, 0.015, size=T)
        f_app = rng.normal(0.0002, 0.018, size=T)

        def _make_series(factor: np.ndarray, mcap_yi: float, amt_yi: float) -> list[list[object]]:
            px = 20.0
            rows = []
            noise = rng.normal(0.0, 0.006, size=T)
            r_arr = np.clip(f_mkt + factor + noise, -0.095, 0.095)
            to_dec = amt_yi / mcap_yi
            for d, r in zip(days, r_arr):
                px *= (1.0 + float(r))
                am = amt_yi * 1e8
                vol = am / max(px, 1e-6)
                rows.append([d, px, px, px, round(px, 4), round(vol, 2), round(am, 2), round(to_dec, 6)])
            return rows

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "themeflow"
            mkt = Path(tmp) / "market"
            f10 = Path(tmp) / "f10"
            _write_csv(
                mkt / "d" / "399300.csv",
                ["datetime", "open", "close", "high", "low", "vol", "amount"],
                [[d, 3800, 3800, 3800, 3800, 1e8, 1e11] for d in days],
            )
            hdr = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]

            # 6 pure satellite stocks (including 601698 in 电信运营 and 688270 ST臻镭!)
            specs = {
                "601698": (f_sat, 650.0, 12.0, "中国卫通", "电信运营"),
                "600118": (f_sat, 380.0, 10.0, "中国卫星", "航空"),
                "600879": (f_sat, 320.0, 9.0, "航天电子", "航空"),
                "688568": (f_sat, 260.0, 8.0, "中科星图", "软件服务"),
                "002151": (f_sat, 210.0, 7.0, "北斗星通", "通信设备"),
                "688270": (f_sat, 700.0, 15.0, "ST臻镭", "半导体"),      # ST must be blocked from leaders!
                # Peripheral mega-caps in same standard industries!
                "601728": (f_tel, 5600.0, 25.0, "中国电信", "电信运营"),   # Huge cap, pure telecom factor
                "600050": (f_tel, 1500.0, 18.0, "中国联通", "电信运营"),   # Huge cap, pure telecom factor
                "002475": (f_app, 3200.0, 30.0, "立讯精密", "元器件"),     # Huge cap, pure apple factor
                # Background peers to build home industry averages (telecom & apple)
                "600941": (f_tel, 9000.0, 22.0, "中国移动", "电信运营"),
                "601729": (f_tel, 400.0, 4.0, "电信同伴", "电信运营"),
                "002241": (f_app, 600.0, 8.0, "元器件同伴A", "元器件"),
                "300433": (f_app, 700.0, 8.0, "元器件同伴B", "元器件"),
            }
            names = {}
            c2ind = {}
            for code, (fac, mc, am, nm, ind) in specs.items():
                _write_csv(f10 / "price" / code / "price_history.csv", hdr, _make_series(fac, mc, am))
                names[code] = nm
                c2ind[code] = ind

            track = TrackDefinition(
                name="商业航天",
                codes=["601698", "600118", "600879", "688568", "002151", "688270", "601728", "600050", "002475"],
                archetype=CycleArchetype.SECULAR,
                source_kind="watched",
                core_codes=["601698", "600118", "600879", "688568", "002151"],
                max_codes=8,
                has_purity_model=True,
                purity_scores={
                    "601698": 0.95, "600118": 0.98, "600879": 0.85, "688568": 0.80,
                    "002151": 0.78, "688270": 0.80, "601728": 0.15, "600050": 0.15, "002475": 0.15,
                },
                csi_weights={"601698": 10.1, "600118": 10.0, "600879": 8.5, "688568": 4.7, "002151": 4.7},
                zygc_ratios={"601698": 0.95, "600118": 0.98, "600879": 0.75, "601728": 0.0, "600050": 0.0, "002475": 0.0},
                purity_tags={"601698": "CSI+财报", "600118": "CSI+财报", "600879": "CSI+财报", "688568": "CSI", "002151": "CSI"},
            )
            bg_track = TrackDefinition(
                name="电信运营",
                codes=["601728", "600050", "600941", "601729"],
                archetype=CycleArchetype.DEFENSIVE,
                source_kind="industry",
            )
            app_track = TrackDefinition(
                name="元器件",
                codes=["002475", "002241", "300433"],
                archetype=CycleArchetype.SECULAR,
                source_kind="industry",
            )

            engine = MarketStructureEngine(
                project_root=root,
                market_root=mkt,
                f10_root=f10,
                stock_names=names,
                code_to_industry=c2ind,
            )
            res = engine.compute_all(
                {"商业航天": track, "电信运营": bg_track, "元器件": app_track},
                as_of_date=days[-1],
                eval_dates=[days[-1]],
            )
            tr_res = res["tracks"]["商业航天"]
            members = set(tr_res["member_codes"])
            leaders = tr_res["latest"]["core_leaders"]
            leader_codes = [x["code"] for x in leaders]

            # Peripheral mega-caps MUST be eliminated from BOTH member_codes AND core_leaders!
            for bad in ("601728", "600050", "002475"):
                self.assertNotIn(bad, members)
                self.assertNotIn(bad, leader_codes)
            # ST stock MUST NOT appear in leaders despite huge cap/volume!
            self.assertNotIn("688270", leader_codes)
            # True pure leaders (including 601698 in 电信运营!) MUST occupy Top-5!
            self.assertEqual({"601698", "600118", "600879", "688568", "002151"}, set(leader_codes))
            # Diagnostics must expose corr_self and blocked mega-caps
            wt_row = next(x for x in leaders if x["code"] == "601698")
            self.assertGreater(wt_row["corr_self"], 0.60)
            self.assertEqual("CSI+财报", wt_row["purity_tag"])
            blocked_codes = {b["code"] for b in tr_res["purity_summary"]["blocked_mega_caps"]}
            self.assertIn("601728", blocked_codes)
            self.assertIn("002475", blocked_codes)

    def test_st_name_detector_and_member_mask_purity_mode(self) -> None:
        self.assertTrue(is_st_or_delisting_name("ST臻镭"))
        self.assertTrue(is_st_or_delisting_name("*ST航图"))
        self.assertTrue(is_st_or_delisting_name("退市某股"))
        self.assertFalse(is_st_or_delisting_name("中国卫通"))
        self.assertEqual("SH600118", to_em_symbol("600118"))
        self.assertEqual("SZ002475", to_em_symbol("002475"))
        self.assertEqual("BJ920808", to_em_symbol("920808"))
        self.assertEqual("BJ830799", to_em_symbol("830799"))

        # Effective market cap (mcap * purity) beats huge raw mcap peripheral stock
        sub = np.array([
            [100.0, 100.0, 100.0],   # core a
            [5000.0, 5000.0, 5000.0],  # peripheral mega-cap b (purity 0.05 -> eff 250, plus peripheral=True)
            [500.0, 500.0, 500.0],   # pure mid-cap c (purity 0.90 -> eff 450)
            [400.0, 400.0, 400.0],   # pure mid-cap d (purity 0.80 -> eff 320)
        ])
        c2r = {c: i for i, c in enumerate("abcd")}
        tdef = TrackDefinition(name="T", codes=list("abcd"), archetype=CycleArchetype.SECULAR, core_codes=["a"], max_codes=2)
        p_w = np.array([1.0, 0.05, 0.90, 0.80])
        periph = np.zeros((4, 3), dtype=bool)
        periph[1, :] = True
        mm = _member_mask(list(range(4)), tdef, c2r, sub, purity_weights=p_w, peripheral_mask=periph)
        self.assertEqual([True, False, True, False], mm[:, 2].tolist())

    def test_mcap_ff_handles_trailing_missing_bar_and_negative_corr_blocked(self) -> None:
        """If benchmark has an intraday/ahead date where stock bars end at t-1, mcap_yi must not drop to 0."""
        rng = np.random.default_rng(11)
        days = _weekdays(130)
        T = len(days)
        f_mkt = rng.normal(0.0, 0.01, size=T)
        f_sec = rng.normal(0.0, 0.02, size=T)
        f_inv = -f_sec  # negatively correlated stock

        def _series(fac: np.ndarray, mcap_yi: float, amt_yi: float, drop_last: bool = True) -> list[list[object]]:
            px = 20.0
            rows = []
            r_arr = np.clip(f_mkt + fac + rng.normal(0.0, 0.004, size=T), -0.095, 0.095)
            to_dec = amt_yi / mcap_yi
            end_i = T - 1 if drop_last else T
            for d, r in zip(days[:end_i], r_arr[:end_i]):
                px *= (1.0 + float(r))
                am = amt_yi * 1e8
                rows.append([d, px, px, px, round(px, 4), round(am / px, 2), round(am, 2), round(to_dec, 6)])
            return rows

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "themeflow"
            mkt = Path(tmp) / "market"
            f10 = Path(tmp) / "f10"
            _write_csv(
                mkt / "d" / "399300.csv",
                ["datetime", "open", "close", "high", "low", "vol", "amount"],
                [[d, 3800, 3800, 3800, 3800, 1e8, 1e11] for d in days],
            )
            hdr = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
            specs = {
                "600001": (f_sec, 400.0, 10.0),
                "600002": (f_sec, 350.0, 9.0),
                "600003": (f_sec, 300.0, 8.0),
                "600004": (f_sec, 250.0, 7.0),
                "600005": (f_sec, 200.0, 6.0),
                "600999": (f_inv, 2500.0, 25.0),  # Huge cap & core, but NEGATIVELY correlated!
            }
            for c, (fac, mc, am) in specs.items():
                _write_csv(f10 / "price" / c / "price_history.csv", hdr, _series(fac, mc, am, drop_last=True))
            # Background neutral market stocks so mkt_ew_ret reflects f_mkt rather than the single track
            bg_codes = []
            for i in range(8):
                bc = f"00090{i}"
                bg_codes.append(bc)
                _write_csv(f10 / "price" / bc / "price_history.csv", hdr, _series(rng.normal(0.0, 0.012, size=T), 300.0, 5.0, drop_last=False))

            tr = TrackDefinition(
                name="测试赛道",
                codes=list(specs.keys()),
                archetype=CycleArchetype.SECULAR,
                source_kind="chain",
                core_codes=list(specs.keys()),
                has_purity_model=True,
                purity_scores={c: 0.90 for c in specs},
                zygc_ratios={c: 0.90 for c in specs},
            )
            bg_tr = TrackDefinition(name="背景行业", codes=bg_codes, archetype=CycleArchetype.CYCLICAL, source_kind="industry")
            res = MarketStructureEngine(project_root=root, market_root=mkt, f10_root=f10).compute_all(
                {"测试赛道": tr, "背景行业": bg_tr}, as_of_date=days[-1], eval_dates=[days[-1]]
            )
            lds = res["tracks"]["测试赛道"]["latest"]["core_leaders"]
            self.assertEqual(5, len(lds))
            self.assertNotIn("600999", [x["code"] for x in lds])
            self.assertTrue(all(x["mcap_yi"] > 100.0 for x in lds))


if __name__ == "__main__":
    unittest.main()
