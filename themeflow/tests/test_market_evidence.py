import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.evaluator.pipeline import EvaluationPipeline
from themeflow.evaluator.summary import themes_and_evidence_from_summary


def _write_bar(path: Path, closes: list[float], amounts: list[float] | None = None) -> None:
    amounts = amounts or [1000.0 for _ in closes]
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, close in enumerate(closes, start=1):
        rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,{amounts[index - 1]}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _write_bar_dates(path: Path, dates_and_closes: list[tuple[str, float]]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for day, close in dates_and_closes:
        rows.append(f"{day} 15:00,{close},{close},{close},{close},100,1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class MarketEvidenceTests(unittest.TestCase):
    def test_second_wave_profile_dormancy_min_controls_resurrection_evidence_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nmlcc,600001,concept\nmlcc,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-06-10", 100),
                ("2026-06-11", 100),
                ("2026-06-12", 100),
                ("2026-06-13", 100),
                ("2026-06-14", 100),
                ("2026-06-15", 100),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-10", 10.0),
                ("2026-06-11", 10.0),
                ("2026-06-12", 9.0),
                ("2026-06-13", 9.0),
                ("2026-06-14", 9.7),
                ("2026-06-15", 10.0),
            ])
            _write_bar_dates(root / "d" / "600002.csv", [
                ("2026-06-10", 20.0),
                ("2026-06-11", 20.0),
                ("2026-06-12", 18.0),
                ("2026-06-13", 18.0),
                ("2026-06-14", 19.4),
                ("2026-06-15", 20.0),
            ])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "mlcc",
                        "state": "dormant",
                        "dormancy_days": 20,
                        "catalyst_count": 1,
                        "concepts": ["mlcc"],
                        "event_times": ["2026-06-13 10:00:00"],
                        "resurrection_profile": {"chip_cooling_score": 0.42},
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(
                summary,
                market_root=root,
                benchmark_code="000001",
                second_wave_params={"dormancy_days_min": 5, "chip_cooling_min": 0.4},
            )

            evidence_types = {item.evidence_type for item in evidence_by_theme[themes[0].theme_id]}
            self.assertTrue({"history", "competition", "chip_cooling"}.issubset(evidence_types))

    def test_market_evidence_promotes_only_when_funds_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n"
                "MLCC概念,600001,concept\n"
                "MLCC概念,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "000001.csv", [100, 100, 100, 100])
            _write_bar(root / "d" / "600001.csv", [10, 10.5, 11.0, 12.0])
            _write_bar(root / "d" / "600002.csv", [20, 20.2, 20.8, 22.0])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "MLCC涨价",
                        "state": "seedling",
                        "catalyst_count": 3,
                        "concepts": ["MLCC概念"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["MLCC涨价"]})

            self.assertEqual(themes[0].leader_pool, ["600001", "600002"])
            self.assertTrue({"news", "leader", "relative_strength", "breadth"}.issubset(evidence_types))
            self.assertEqual(result.signals[0].signal_type, "BUY")
            self.assertEqual(result.signals[0].leader_pool, ["600001", "600002"])
            self.assertEqual(result.signals[0].sector_equal_pool, ["600001", "600002"])

    def test_market_evidence_blocks_news_only_theme_without_rs_and_breadth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC概念,600001,concept\nMLCC概念,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "000001.csv", [100, 102, 104, 106])
            _write_bar(root / "d" / "600001.csv", [10, 10.0, 10.1, 10.0])
            _write_bar(root / "d" / "600002.csv", [20, 19.8, 19.7, 19.6])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "MLCC涨价",
                        "state": "seedling",
                        "catalyst_count": 5,
                        "concepts": ["MLCC概念"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["MLCC涨价"]})

            self.assertEqual(themes[0].leader_pool, [])
            self.assertNotIn("relative_strength", evidence_types)
            self.assertNotIn("breadth", evidence_types)
            self.assertEqual(result.signals, [])

    def test_event_reaction_can_confirm_start_when_five_day_rs_is_late(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nfast_theme,600001,concept\nfast_theme,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-06-10", 100),
                ("2026-06-11", 100),
                ("2026-06-12", 100),
                ("2026-06-13", 100),
                ("2026-06-14", 100),
                ("2026-06-15", 100),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-10", 10.0),
                ("2026-06-11", 10.0),
                ("2026-06-12", 9.0),
                ("2026-06-13", 9.0),
                ("2026-06-14", 9.4),
                ("2026-06-15", 9.6),
            ])
            _write_bar_dates(root / "d" / "600002.csv", [
                ("2026-06-10", 20.0),
                ("2026-06-11", 20.0),
                ("2026-06-12", 18.0),
                ("2026-06-13", 18.0),
                ("2026-06-14", 18.8),
                ("2026-06-15", 19.2),
            ])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_fast",
                        "name": "fast_theme",
                        "state": "seedling",
                        "catalyst_count": 2,
                        "concepts": ["fast_theme"],
                        "event_times": ["2026-06-13 10:00:00"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_fast"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["fast_theme"]})

            self.assertIn("event_reaction", evidence_types)
            self.assertIn("breadth_delta", evidence_types)
            self.assertNotIn("relative_strength", evidence_types)
            self.assertEqual(themes[0].leader_pool, ["600001", "600002"])
            self.assertEqual(result.signals[0].signal_type, "BUY")

    def test_dormant_theme_resurrects_when_history_cooling_and_event_reaction_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nmlcc,600001,concept\nmlcc,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar_dates(market / "d" / "000001.csv", [
                ("2026-06-10", 100),
                ("2026-06-11", 100),
                ("2026-06-12", 100),
                ("2026-06-13", 100),
                ("2026-06-14", 100),
                ("2026-06-15", 100),
            ])
            _write_bar_dates(market / "d" / "600001.csv", [
                ("2026-06-10", 10.0),
                ("2026-06-11", 10.0),
                ("2026-06-12", 9.0),
                ("2026-06-13", 9.0),
                ("2026-06-14", 9.6),
                ("2026-06-15", 9.9),
            ])
            _write_bar_dates(market / "d" / "600002.csv", [
                ("2026-06-10", 20.0),
                ("2026-06-11", 20.0),
                ("2026-06-12", 18.0),
                ("2026-06-13", 18.0),
                ("2026-06-14", 19.0),
                ("2026-06-15", 19.8),
            ])
            history = root / "effectiveness_history.jsonl"
            history.write_text(
                json.dumps(
                    {
                        "theme_name": "mlcc",
                        "event_type": "price_up",
                        "concepts": ["mlcc"],
                        "horizon": "T+5",
                        "hit": True,
                        "excess_return_leader": 0.12,
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "mlcc",
                        "state": "dormant",
                        "dormancy_days": 90,
                        "catalyst_count": 1,
                        "concepts": ["mlcc"],
                        "keywords": ["price_up"],
                        "event_times": ["2026-06-13 10:00:00"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(
                summary,
                market_root=market,
                benchmark_code="000001",
                effectiveness_history_path=history,
            )
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["mlcc"]})

            self.assertTrue({"effectiveness", "chip_cooling", "event_reaction"}.issubset(evidence_types))
            self.assertEqual(result.signals[0].signal_type, "STRONG_BUY")
            self.assertEqual(result.signals[0].to_state.value, "resurrection")

    def test_dormant_news_without_event_reaction_is_fake_rebound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nmlcc,600001,concept\nmlcc,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-06-10", 100),
                ("2026-06-11", 100),
                ("2026-06-12", 100),
                ("2026-06-13", 100),
                ("2026-06-14", 100),
                ("2026-06-15", 100),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-10", 10.0),
                ("2026-06-11", 10.0),
                ("2026-06-12", 10.0),
                ("2026-06-13", 10.0),
                ("2026-06-14", 9.9),
                ("2026-06-15", 9.8),
            ])
            _write_bar_dates(root / "d" / "600002.csv", [
                ("2026-06-10", 20.0),
                ("2026-06-11", 20.0),
                ("2026-06-12", 20.0),
                ("2026-06-13", 20.0),
                ("2026-06-14", 19.8),
                ("2026-06-15", 19.6),
            ])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "mlcc",
                        "state": "dormant",
                        "dormancy_days": 90,
                        "catalyst_count": 1,
                        "concepts": ["mlcc"],
                        "event_times": ["2026-06-13 10:00:00"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["mlcc"]})

            self.assertIn("weak_price", evidence_types)
            self.assertEqual(result.signals[0].signal_type, "WATCH")
            self.assertEqual(result.signals[0].to_state.value, "fake_rebound")

    def test_market_evidence_ignores_stale_candidates_for_leaders_and_breadth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n"
                "机器人,600001,concept\n"
                "机器人,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "000001.csv", [100, 100, 100, 100])
            (root / "d" / "600001.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-11 15:00,10,10,10,10,100,1000\n"
                "2026-06-12 15:00,10,20,20,10,100,1000\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "600002.csv", [10, 10.5, 11.0, 12.0])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_robot",
                        "name": "机器人",
                        "state": "seedling",
                        "catalyst_count": 3,
                        "concepts": ["机器人"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")

            self.assertEqual(themes[0].leader_pool, ["600002"])
            self.assertEqual(themes[0].core_pool, ["600002"])
            leader_evidence = [ev for ev in evidence_by_theme["theme_robot"] if ev.evidence_type == "leader"][0]
            self.assertEqual(leader_evidence.value["leaders"], ["600002"])

    def test_market_evidence_fails_closed_when_benchmark_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-02-01", 100),
                ("2026-02-02", 50),
                ("2026-02-03", 10),
            ])
            _write_bar(root / "d" / "600001.csv", [10, 11, 12, 13])
            _write_bar(root / "d" / "600002.csv", [10, 11, 12, 13])
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "MLCC",
                        "state": "seedling",
                        "catalyst_count": 3,
                        "concepts": ["MLCC"],
                    }
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["MLCC"]})

            self.assertEqual(themes[0].leader_pool, [])
            self.assertEqual(themes[0].core_pool, ["600001", "600002"])
            self.assertIn("benchmark_invalid", evidence_types)
            self.assertNotIn("leader", evidence_types)
            self.assertNotIn("relative_strength", evidence_types)
            self.assertNotIn("breadth", evidence_types)
            self.assertEqual(result.signals, [])

    def test_cli_evaluate_accepts_market_root_for_real_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\n机器人,300001,concept\n", encoding="utf-8")
            _write_bar(root / "d" / "000001.csv", [100, 100, 100])
            _write_bar(root / "d" / "300001.csv", [10, 11, 12])
            summary = Path(tmp) / "summary.json"
            output = Path(tmp) / "eval.json"
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "theme_robot", "name": "机器人", "state": "seedling", "catalyst_count": 2, "concepts": ["机器人"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            code = main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--market-root",
                str(root),
                "--benchmark-code",
                "000001",
                "--output",
                str(output),
            ])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["signals"][0]["leader_pool"], ["300001"])

    def test_cli_evaluate_reports_invalid_benchmark_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\nMLCC,600001,concept\n", encoding="utf-8")
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-02-01", 100),
                ("2026-02-02", 50),
                ("2026-02-03", 10),
            ])
            _write_bar(root / "d" / "600001.csv", [10, 11, 12, 13])
            summary = Path(tmp) / "summary.json"
            output = Path(tmp) / "eval.json"
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "theme_mlcc", "name": "MLCC", "state": "seedling", "catalyst_count": 3, "concepts": ["MLCC"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            code = main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--market-root",
                str(root),
                "--benchmark-code",
                "000001",
                "--output",
                str(output),
            ])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["signals"], [])
            self.assertFalse(payload["benchmark_status"]["ok"])
            self.assertIn("stale", payload["benchmark_status"]["reasons"])

    def test_exact_theme_sector_pool_wins_over_polluted_story_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n"
                "商业航天,600001,concept\n"
                "商业航天,600002,concept\n"
                "含B股,600003,concept\n"
                "智能机器,600004,concept\n"
                "世界杯,600005,concept\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "000001.csv", [100, 100, 100])
            for code in ("600001", "600002", "600003", "600004", "600005"):
                _write_bar(root / "d" / f"{code}.csv", [10, 10.2, 10.4])
            summary = {"themes": [{
                "theme_id": "theme_space",
                "name": "商业航天",
                "state": "seedling",
                "catalyst_count": 1,
                "concepts": ["商业航天", "含B股", "智能机器", "世界杯"],
            }]}

            themes, _ = themes_and_evidence_from_summary(
                summary,
                market_root=root,
                benchmark_code="000001",
            )

            self.assertEqual(["600001", "600002"], themes[0].core_pool)

    def test_large_pool_divergence_flows_to_fading_and_dormant_despite_single_outlier(self):
        from themeflow.schemas import ThemeState

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            codes = [f"6000{i:02d}" for i in range(1, 21)]
            lines = ["c_name,code,type"] + [f"算力概念,{code},concept" for code in codes]
            (root / "classified" / "big_table.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            _write_bar(root / "d" / "399300.csv", [100, 100, 100, 100, 100])
            # 1 strong outlier (rs=+0.08 > 0.05), 1 mild negative (rs=-0.04), 18 weak stocks (rs=-0.05)
            _write_bar(root / "d" / f"{codes[0]}.csv", [10.0, 10.2, 10.4, 10.6, 10.8])
            _write_bar(root / "d" / f"{codes[1]}.csv", [10.0, 9.9, 9.8, 9.7, 9.6])
            for code in codes[2:]:
                _write_bar(root / "d" / f"{code}.csv", [10.0, 9.8, 9.6, 9.5, 9.5])

            div_summary = {"themes": [{
                "theme_id": "theme_compute",
                "name": "算力概念",
                "state": "divergence",
                "catalyst_count": 2,
                "concepts": ["算力概念"],
            }]}
            _, div_ev = themes_and_evidence_from_summary(
                div_summary,
                market_root=root,
                benchmark_code="399300",
            )
            fading_evs = [ev for ev in div_ev["theme_compute"] if ev.supports_state is ThemeState.FADING]
            self.assertTrue(any(ev.evidence_type == "leader_breakdown" for ev in fading_evs))

            fade_summary = {"themes": [{
                "theme_id": "theme_compute",
                "name": "算力概念",
                "state": "fading",
                "catalyst_count": 2,
                "concepts": ["算力概念"],
            }]}
            _, fade_ev = themes_and_evidence_from_summary(
                fade_summary,
                market_root=root,
                benchmark_code="399300",
            )
            dormant_evs = [ev for ev in fade_ev["theme_compute"] if ev.supports_state is ThemeState.DORMANT]
            self.assertTrue(any(ev.evidence_type == "cooling" for ev in dormant_evs))

if __name__ == "__main__":
    unittest.main()
