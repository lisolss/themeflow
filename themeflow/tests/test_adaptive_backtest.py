import json
import tempfile
import unittest
from pathlib import Path

from themeflow.adaptive.engine import run_adaptive_backtest
from themeflow.adaptive.parameters import expand_parameter_grid, params_hash
from themeflow.adaptive.prepare import prepare_adaptive_backtest_data, run_adaptive_backtest_auto
from themeflow.adaptive.scoring import evaluate_parameter_grid, score_window
from themeflow.cli import main


class AdaptiveBacktestTests(unittest.TestCase):
    def sample_rows(self):
        rows = []
        for idx, day in enumerate(range(1, 22), start=1):
            strong_recent = day >= 17
            rows.append({
                "signal_id": f"s{idx}",
                "theme_id": "robot" if idx % 2 else "mlcc",
                "triggered_at": f"2026-06-{day:02d}T10:00:00+08:00",
                "data_status": "complete",
                "ranking_score": 0.82 if strong_recent else 0.62,
                "effective_score": 0.72,
                "historical_hit_rate": 0.62,
                "excess_return_leader": 0.08 if strong_recent else 0.01,
                "excess_return_sector": 0.05 if strong_recent else 0.005,
                "max_drawdown": -0.02 if strong_recent else -0.04,
                "hit": strong_recent,
                "ranking_features": {
                    "leader_rs": 0.045 if strong_recent else 0.025,
                    "breadth": 0.62 if strong_recent else 0.45,
                    "chip_cooling": 0.65,
                    "blocked": False,
                },
            })
        return rows

    def test_expand_parameter_grid_produces_stable_hashes(self):
        params = expand_parameter_grid({"min_leader_rs": [0.02, 0.04], "min_breadth": [0.45]})

        self.assertEqual(len(params), 2)
        self.assertEqual(params[0]["min_leader_rs"], 0.02)
        self.assertEqual(params[0]["params_hash"], params_hash({key: params[0][key] for key in sorted(params[0]) if key != "params_hash"}))

    def test_score_window_filters_by_recent_trading_days_and_thresholds(self):
        rows = self.sample_rows()
        strict = {"min_leader_rs": 0.04, "min_breadth": 0.6, "p0_threshold": 0.80, "p1_threshold": 0.65, "max_p0_per_day": 3, "max_p1_per_day": 7}

        score = score_window(rows, strict, window_days=5)

        self.assertEqual(score["window_days"], 5)
        self.assertEqual(score["signals_count"], 5)
        self.assertEqual(score["p0_count"], 5)
        self.assertGreater(score["window_score"], 0.5)

    def test_score_window_reports_filter_waterfall_when_all_rows_are_rejected(self):
        rows = []
        for idx in range(3):
            rows.append({
                "signal_id": f"weak{idx}",
                "theme_id": "theme_weak",
                "triggered_at": f"2026-06-1{idx}T10:00:00+08:00",
                "data_status": "complete",
                "ranking_score": 0.82,
                "excess_return_leader": 0.06,
                "excess_return_sector": 0.03,
                "hit": True,
                "ranking_features": {"leader_rs": 0.0, "breadth": 0.6},
            })

        score = score_window(rows, {"min_leader_rs": 0.02, "min_breadth": 0.45, "p0_threshold": 0.70, "p1_threshold": 0.55}, window_days=5)

        self.assertEqual(0, score["signals_count"])
        self.assertEqual(3, score["filter_waterfall"]["input_rows"])
        self.assertEqual(3, score["filter_waterfall"]["complete_rows"])
        self.assertEqual(3, score["filter_waterfall"]["window_rows"])
        self.assertEqual(3, score["filter_waterfall"]["rejected_by"]["leader_rs"])

    def test_evaluate_parameter_grid_selects_best_adaptive_profile(self):
        rows = self.sample_rows()
        grid = {
            "min_leader_rs": [0.02, 0.04],
            "min_breadth": [0.45, 0.60],
            "p0_threshold": [0.70, 0.80],
            "p1_threshold": [0.55],
        }

        result = evaluate_parameter_grid(rows, grid, current_parameters={"min_leader_rs": 0.03, "min_breadth": 0.5})

        self.assertIn("best_adaptive", result["profiles"])
        self.assertIn("best_5d", result["profiles"])
        self.assertGreaterEqual(result["candidate_count"], 8)
        self.assertEqual(result["profiles"]["best_adaptive"]["params"]["min_leader_rs"], 0.04)
        self.assertTrue(result["profiles"]["best_adaptive"]["can_apply"])

    def test_evaluate_parameter_grid_marks_all_zero_candidates_invalid(self):
        rows = [{
            "signal_id": "no_feature",
            "theme_id": "theme_no_feature",
            "triggered_at": "2026-06-15T10:00:00+08:00",
            "data_status": "complete",
            "ranking_score": 0.0,
            "excess_return_leader": 0.08,
            "excess_return_sector": 0.04,
            "hit": True,
            "ranking_features": {},
        }]

        result = evaluate_parameter_grid(rows, {"min_leader_rs": [0.02], "min_breadth": [0.45]})

        self.assertEqual("invalid_for_optimization", result["optimization_status"])
        self.assertIn("all_candidates_zero", result["optimization_blockers"])
        self.assertFalse(result["profiles"]["best_adaptive"]["can_apply"])
        self.assertIn("all_candidates_zero", result["profiles"]["best_adaptive"]["risk_flags"])

    def test_evaluate_parameter_grid_keeps_legacy_only_results_diagnostic_not_applicable(self):
        rows = [{
            "signal_id": "legacy_only",
            "theme_id": "theme_legacy",
            "triggered_at": "2026-06-15T10:00:00+08:00",
            "data_status": "complete",
            "ranking_score": 0.58,
            "excess_return_leader": 0.08,
            "excess_return_sector": 0.04,
            "hit": True,
            "feature_quality": "legacy",
            "legacy_feature_fallback": True,
            "ranking_features": {"leader_rs": 0.031, "breadth": 0.5},
        }]

        result = evaluate_parameter_grid(rows, {"min_leader_rs": [0.03], "min_breadth": [0.5], "p1_threshold": [0.55]})

        self.assertEqual("valid", result["optimization_status"])
        self.assertEqual(1, result["profiles"]["best_adaptive"]["window_scores"]["5d"]["signals_count"])
        self.assertFalse(result["profiles"]["best_adaptive"]["can_apply"])
        self.assertIn("legacy_only_scoring_samples", result["profiles"]["best_adaptive"]["risk_flags"])

    def test_run_adaptive_backtest_writes_recommendation_and_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples.jsonl"
            output_dir = root / "adaptive"
            samples.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in self.sample_rows()), encoding="utf-8")

            result = run_adaptive_backtest(samples, output_dir, grid={"min_leader_rs": [0.02, 0.04], "min_breadth": [0.45, 0.60]})

            self.assertTrue((output_dir / "recommendation.json").exists())
            self.assertTrue((output_dir / "candidate_params.jsonl").exists())
            self.assertEqual(result["recommendation_path"], str(output_dir / "recommendation.json"))

    def test_cli_adaptive_backtest_runs_grid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples.jsonl"
            output_dir = root / "adaptive"
            samples.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in self.sample_rows()), encoding="utf-8")

            code = main(["adaptive-backtest", "--samples", str(samples), "--output-dir", str(output_dir)])

            self.assertEqual(code, 0)
            payload = json.loads((output_dir / "recommendation.json").read_text(encoding="utf-8"))
            self.assertIn("best_adaptive", payload["profiles"])

    def test_prepare_adaptive_backtest_data_autofills_outcomes_from_market(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12], "600002": [20, 22]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            signal = {
                "signal_id": "s1",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC",
                "display_name": "MLCC / 涨价",
                "triggered_at": "2026-06-11T10:00:00+08:00",
                "ranking_score": 0.82,
                "sector_equal_pool": ["600001", "600002"],
                "leader_pool": ["600001"],
                "ranking_features": {"leader_rs": 0.06, "breadth": 0.7, "chip_cooling": 0.6},
            }
            (daily / "signals.jsonl").write_text(json.dumps(signal, ensure_ascii=False) + "\n", encoding="utf-8")

            prepared = prepare_adaptive_backtest_data(root, config_path, horizon_days=1)

            self.assertTrue(prepared["can_run_backtest"])
            self.assertEqual(1, prepared["source_signals_count"])
            self.assertEqual(1, prepared["complete_samples_count"])
            self.assertTrue(Path(prepared["samples_path"]).exists())
            sample = json.loads(Path(prepared["samples_path"]).read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual("s1", sample["signal_id"])
            self.assertEqual("complete", sample["data_status"])
            self.assertGreater(sample["excess_return_leader"], 0)
            self.assertEqual(0.06, sample["ranking_features"]["leader_rs"])

    def test_prepare_adaptive_backtest_data_adds_legacy_feature_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12], "600002": [20, 21]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "legacy_p1",
                    "theme_id": "theme_mlcc",
                    "theme_name": "MLCC",
                    "display_name": "MLCC / price_up",
                    "triggered_at": "2026-06-11T10:00:00+08:00",
                    "priority": "P1",
                    "sector_equal_pool": ["600001", "600002"],
                    "leader_pool": ["600001"],
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            prepared = prepare_adaptive_backtest_data(root, config_path, horizon_days=1)

            self.assertTrue(prepared["can_run_backtest"])
            self.assertTrue(prepared["can_optimize_parameters"])
            self.assertEqual(1, prepared["complete_samples_count"])
            self.assertEqual(0, prepared["feature_complete_count"])
            self.assertEqual(1, prepared["legacy_feature_fallback_count"])
            self.assertEqual(1, prepared["usable_samples_count"])
            sample = json.loads(Path(prepared["samples_path"]).read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(sample["legacy_feature_fallback"])
            self.assertEqual("legacy", sample["feature_quality"])
            self.assertGreater(sample["ranking_score"], 0.5)
            self.assertGreaterEqual(sample["ranking_features"]["leader_rs"], 0.03)
            self.assertGreaterEqual(sample["ranking_features"]["breadth"], 0.5)

    def test_prepare_adaptive_backtest_data_derives_candidate_fields_from_evidence_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "signal_candidates": [{
                        "theme_id": "theme_chip",
                        "theme_name": "芯片",
                        "confidence": 0.78,
                        "from_state": "seedling",
                        "to_state": "ignition",
                        "evidence_details": [
                            {
                                "timestamp": "2026-06-11T10:00:00+08:00",
                                "evidence_type": "leader",
                                "value": {
                                    "leaders": ["600001"],
                                    "scores": [{"code": "600001", "rs": 0.18}],
                                },
                            },
                            {
                                "evidence_type": "breadth",
                                "value": {"breadth": 0.72},
                            },
                        ],
                    }]
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            prepared = prepare_adaptive_backtest_data(root, config_path, horizon_days=1)

            self.assertTrue(prepared["can_run_backtest"])
            sample = json.loads(Path(prepared["samples_path"]).read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(sample["signal_id"].startswith("adaptive_"))
            self.assertEqual("2026-06-11T10:00:00+08:00", sample["triggered_at"])
            self.assertEqual(0.18, sample["ranking_features"]["leader_rs"])
            self.assertEqual(0.72, sample["ranking_features"]["breadth"])
            self.assertGreater(sample["excess_return_leader"], 0)

    def test_prepare_adaptive_backtest_data_uses_event_reaction_scores_as_native_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "signal_candidates": [{
                        "theme_id": "theme_mlcc",
                        "theme_name": "MLCC",
                        "confidence": 0.81,
                        "from_state": "dormant",
                        "to_state": "resurrection",
                        "sector_equal_pool": ["600001"],
                        "evidence_details": [
                            {
                                "timestamp": "2026-06-11T10:00:00+08:00",
                                "evidence_type": "event_reaction",
                                "value": {
                                    "avg_abnormal_return": 0.11,
                                    "breadth": 0.67,
                                    "scores": [{"code": "600001", "rs": 0.11, "return": 0.12, "benchmark_return": 0.01}],
                                },
                            }
                        ],
                    }]
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            prepared = prepare_adaptive_backtest_data(root, config_path, horizon_days=1)

            self.assertTrue(prepared["can_optimize_parameters"])
            self.assertEqual(1, prepared["feature_complete_count"])
            self.assertEqual(0, prepared["legacy_feature_fallback_count"])
            sample = json.loads(Path(prepared["samples_path"]).read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual("complete", sample["feature_quality"])
            self.assertFalse(sample["legacy_feature_fallback"])
            self.assertEqual(["600001"], sample["leader_pool"])
            self.assertEqual(0.11, sample["ranking_features"]["leader_rs"])
            self.assertEqual(0.67, sample["ranking_features"]["breadth"])

    def test_run_adaptive_backtest_auto_writes_recommendation_with_data_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101, 102], "600001": [10, 11, 12]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "signal_candidates": [{
                        "signal_id": "c1",
                        "theme_id": "theme_robot",
                        "theme_name": "机器人",
                        "triggered_at": "2026-06-11T10:00:00+08:00",
                        "ranking_score": 0.84,
                        "sector_equal_pool": ["600001"],
                        "leader_pool": ["600001"],
                        "ranking_features": {"leader_rs": 0.08, "breadth": 0.8, "chip_cooling": 0.7},
                    }]
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            result = run_adaptive_backtest_auto(
                root,
                config_path,
                horizon_days=1,
                grid={"min_leader_rs": [0.02], "min_breadth": [0.5]},
            )

            recommendation_path = Path(result["recommendation_path"])
            recommendation = json.loads(recommendation_path.read_text(encoding="utf-8"))
            self.assertIn("data_audit", recommendation)
            self.assertEqual(1, recommendation["data_audit"]["complete_samples_count"])
            self.assertEqual(str(Path(recommendation["samples_path"])), result["samples_path"])
            self.assertTrue((recommendation_path.parent / "candidate_params.jsonl").exists())

    def test_run_adaptive_backtest_auto_falls_back_to_shorter_horizon_when_t5_is_not_mature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "theme_mlcc",
                    "triggered_at": "2026-06-11T10:00:00+08:00",
                    "ranking_score": 0.82,
                    "sector_equal_pool": ["600001"],
                    "leader_pool": ["600001"],
                    "ranking_features": {"leader_rs": 0.06, "breadth": 0.7},
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            result = run_adaptive_backtest_auto(
                root,
                config_path,
                horizon_days=5,
                grid={"min_leader_rs": [0.02], "min_breadth": [0.5]},
            )

            self.assertEqual("completed", result["status"])
            self.assertEqual("T+1", result["data_audit"]["horizon"])
            self.assertEqual([5, 3, 1], [item["horizon_days"] for item in result["data_audit"]["attempted_horizons"]])
            recommendation = json.loads(Path(result["recommendation_path"]).read_text(encoding="utf-8"))
            self.assertEqual("T+1", recommendation["data_audit"]["horizon"])

    def test_run_adaptive_backtest_auto_blocks_when_outcomes_exist_but_no_scoring_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            market_root = root / "market"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "benchmark": {"candidates": ["000001"]},
                }),
                encoding="utf-8",
            )
            self._write_market_bars(market_root, {"000001": [100, 101], "600001": [10, 12]})
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "unusable",
                    "theme_id": "theme_empty",
                    "triggered_at": "2026-06-11T10:00:00+08:00",
                    "sector_equal_pool": ["600001"],
                    "leader_pool": ["600001"],
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            result = run_adaptive_backtest_auto(
                root,
                config_path,
                horizon_days=1,
                grid={"min_leader_rs": [0.02], "min_breadth": [0.45]},
            )

            self.assertEqual("data_quality_blocked", result["status"])
            self.assertTrue(result["data_audit"]["can_run_backtest"])
            self.assertFalse(result["data_audit"]["can_optimize_parameters"])
            self.assertIn("no_scoring_samples", result["data_audit"]["quality_warnings"])

    def test_prepare_adaptive_backtest_data_reports_unfillable_missing_market(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root), "market_root": str(root / "missing_market")}), encoding="utf-8")
            daily = reports_root / "daily" / "2026-06-11"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(json.dumps({"signal_id": "s1", "theme_id": "t1"}) + "\n", encoding="utf-8")

            prepared = prepare_adaptive_backtest_data(root, config_path)

            self.assertFalse(prepared["can_run_backtest"])
            self.assertIn("market_root_missing", prepared["missing"])

    @staticmethod
    def _write_market_bars(market_root: Path, closes_by_code: dict[str, list[float]]) -> None:
        (market_root / "d").mkdir(parents=True)
        for code, closes in closes_by_code.items():
            rows = ["datetime,open,close,high,low,vol,amount"]
            for index, close in enumerate(closes):
                day = 11 + index
                rows.append(f"2026-06-{day:02d} 15:00,{close},{close},{close},{close},100,1000")
            (market_root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
