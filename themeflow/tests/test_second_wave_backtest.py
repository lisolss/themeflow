import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.calibration.registry import apply_strategy_profile
from themeflow.cli import main
from themeflow.gui.service import GuiSecondWaveBacktestService, GuiTaskRegistry
from themeflow.second_wave.data_prep import prepare_second_wave_backtest_data
from themeflow.second_wave.engine import run_second_wave_backtest
from themeflow.second_wave.optimizer import optimize_second_wave_parameters
from themeflow.second_wave.parameters import ParameterDefinition, SecondWaveParameterSpace, params_hash
from themeflow.second_wave.historical import build_historical_second_wave_signals
from themeflow.second_wave.samples import audit_second_wave_data, build_second_wave_samples, discover_second_wave_signals, load_second_wave_feature_context, normalize_second_wave_signal


class SecondWaveBacktestTests(unittest.TestCase):
    def sample_signals(self):
        return [
            {
                "signal_id": "res_1",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC涨价",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-10T10:00:00+08:00",
                "ranking_score": 0.84,
                "effective_score": 0.82,
                "historical_hit_rate": 0.67,
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "ranking_features": {
                    "second_wave_score": 0.82,
                    "event_reaction": 0.09,
                    "breadth": 0.62,
                    "chip_cooling": 0.74,
                    "dormancy_days": 90,
                    "attention_release": 1.0,
                    "capital_share": 0.12,
                    "theme_rank": 3,
                    "blocked": False,
                },
                "evidence_details": [
                    {
                        "evidence_type": "event_reaction",
                        "value": {
                            "event_time": "2026-06-09 10:00:00",
                            "avg_abnormal_return": 0.09,
                            "breadth": 0.62,
                            "confirmed_count": 2,
                            "scores": [{"code": "600001", "rs": 0.09, "return": 0.11, "benchmark_return": 0.02}],
                        },
                    },
                    {
                        "evidence_type": "effectiveness",
                        "value": {"effective_score": 0.82, "historical_hit_rate": 0.67, "sample_size": 4},
                    },
                    {
                        "evidence_type": "chip_cooling",
                        "value": {"chip_cooling_score": 0.74, "dormancy_days": 90, "leader_drawdown": -0.22},
                    },
                ],
            },
            {
                "signal_id": "fake_1",
                "theme_id": "theme_property",
                "theme_name": "房产服务",
                "from_state": "dormant",
                "to_state": "fake_rebound",
                "triggered_at": "2026-06-11T10:00:00+08:00",
                "ranking_score": 0.42,
                "leader_pool": ["600003"],
                "sector_equal_pool": ["600003"],
                "ranking_features": {
                    "second_wave_score": 0.38,
                    "event_reaction": -0.01,
                    "breadth": 0.20,
                    "chip_cooling": 0.65,
                    "dormancy_days": 80,
                    "attention_release": 0.0,
                    "capital_share": 0.02,
                    "theme_rank": 20,
                    "blocked": False,
                },
                "evidence_details": [
                    {
                        "evidence_type": "weak_price",
                        "value": {"event_time": "2026-06-10 10:00:00", "avg_abnormal_return": -0.01, "breadth": 0.2},
                    },
                    {"evidence_type": "chip_cooling", "value": {"chip_cooling_score": 0.65, "dormancy_days": 80}},
                ],
            },
            {
                "signal_id": "cand_1",
                "theme_id": "theme_robot",
                "theme_name": "机器人",
                "from_state": "dormant",
                "to_state": "watching",
                "triggered_at": "2026-06-12T10:00:00+08:00",
                "ranking_score": 0.69,
                "effective_score": 0.70,
                "historical_hit_rate": 0.58,
                "leader_pool": ["600004"],
                "sector_equal_pool": ["600004"],
                "ranking_features": {
                    "second_wave_score": 0.68,
                    "event_reaction": 0.05,
                    "breadth": 0.54,
                    "chip_cooling": 0.66,
                    "dormancy_days": 45,
                    "attention_release": 1.0,
                    "capital_share": 0.08,
                    "theme_rank": 8,
                    "blocked": False,
                },
                "evidence_details": [
                    {"evidence_type": "event_reaction", "value": {"event_time": "2026-06-12", "avg_abnormal_return": 0.05, "breadth": 0.54, "confirmed_count": 1}},
                    {"evidence_type": "effectiveness", "value": {"effective_score": 0.70, "historical_hit_rate": 0.58, "sample_size": 2}},
                    {"evidence_type": "chip_cooling", "value": {"chip_cooling_score": 0.66, "dormancy_days": 45}},
                ],
            },
        ]

    def sample_outcomes(self):
        return {
            3: [
                {
                    "signal_id": "res_1",
                    "theme_id": "theme_mlcc",
                    "horizon": "T+3",
                    "data_status": "complete",
                    "leader_equal_return": 0.12,
                    "sector_equal_return": 0.07,
                    "benchmark_return": 0.01,
                    "excess_return_leader": 0.11,
                    "excess_return_sector": 0.06,
                    "max_drawdown": -0.02,
                    "hit": True,
                },
                {
                    "signal_id": "fake_1",
                    "theme_id": "theme_property",
                    "horizon": "T+3",
                    "data_status": "complete",
                    "leader_equal_return": -0.02,
                    "sector_equal_return": -0.01,
                    "benchmark_return": 0.01,
                    "excess_return_leader": -0.03,
                    "excess_return_sector": -0.02,
                    "max_drawdown": -0.06,
                    "hit": False,
                },
                {
                    "signal_id": "cand_1",
                    "theme_id": "theme_robot",
                    "horizon": "T+3",
                    "data_status": "complete",
                    "leader_equal_return": 0.05,
                    "sector_equal_return": 0.03,
                    "benchmark_return": 0.01,
                    "excess_return_leader": 0.04,
                    "excess_return_sector": 0.02,
                    "max_drawdown": -0.03,
                    "hit": True,
                },
            ],
            5: [
                {
                    "signal_id": "res_1",
                    "theme_id": "theme_mlcc",
                    "horizon": "T+5",
                    "data_status": "complete",
                    "leader_equal_return": 0.15,
                    "sector_equal_return": 0.09,
                    "benchmark_return": 0.02,
                    "excess_return_leader": 0.13,
                    "excess_return_sector": 0.07,
                    "max_drawdown": -0.03,
                    "hit": True,
                },
                {
                    "signal_id": "fake_1",
                    "theme_id": "theme_property",
                    "horizon": "T+5",
                    "data_status": "complete",
                    "leader_equal_return": -0.03,
                    "sector_equal_return": -0.02,
                    "benchmark_return": 0.02,
                    "excess_return_leader": -0.05,
                    "excess_return_sector": -0.04,
                    "max_drawdown": -0.08,
                    "hit": False,
                },
                {
                    "signal_id": "cand_1",
                    "theme_id": "theme_robot",
                    "horizon": "T+5",
                    "data_status": "insufficient_future_data",
                    "failure_reason": "future market data unavailable",
                },
            ],
        }

    def test_build_historical_second_wave_signals_from_effectiveness_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            memory = root / "memory"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            memory.mkdir()
            history = memory / "effectiveness_history.jsonl"
            rows = [
                {
                    "theme_id": "old_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "industries": [],
                    "sample_date": "2026-01-01",
                    "horizon": "T+3",
                    "hit": False,
                    "excess_return_leader": -0.02,
                    "excess_return_sector": -0.01,
                },
                {
                    "theme_id": "new_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "industries": [],
                    "sample_date": "2026-04-10",
                    "horizon": "T+3",
                    "hit": True,
                    "excess_return_leader": 0.10,
                    "excess_return_sector": 0.06,
                },
            ]
            history.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")

            result = build_historical_second_wave_signals(
                effectiveness_history_path=history,
                market_root=market,
                start_date="2026-04-01",
                end_date="2026-04-30",
                min_dormancy_days=30,
            )

            self.assertEqual(1, result["signals_count"])
            signal = result["signals"][0]
            self.assertEqual("resurrection", signal["to_state"])
            self.assertEqual("2026-04-10T09:30:00+08:00", signal["triggered_at"])
            self.assertGreaterEqual(signal["ranking_features"]["dormancy_days"], 90)
            self.assertGreater(signal["ranking_features"]["effective_score"], 0.0)
            self.assertEqual(0.0, signal["ranking_features"]["historical_hit_rate"])
            self.assertEqual(0.0, signal["ranking_features"]["event_reaction"])
            self.assertEqual(0.0, signal["ranking_features"]["event_breadth"])
            self.assertEqual(0.0, signal["ranking_features"]["second_wave_score"])
            self.assertEqual(["600001", "600002"], signal["sector_equal_pool"])
            self.assertIn("historical_backfill_proxy", signal["feature_context_sources"])

    def test_discover_second_wave_signals_reads_historical_backfill_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp) / "reports"
            backfill = reports / "backfill" / "second_wave"
            backfill.mkdir(parents=True)
            signal = {
                "signal_id": "hist_mlcc_20260410",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-04-10T09:30:00+08:00",
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "ranking_features": {
                    "dormancy_days": 90,
                    "chip_cooling": 1.0,
                    "effective_score": 0.75,
                    "historical_hit_rate": 1.0,
                    "event_reaction": 0.05,
                    "breadth": 0.5,
                    "second_wave_score": 0.75,
                },
            }
            (backfill / "second_wave_signals_2026-04-01_2026-04-30.jsonl").write_text(
                json.dumps(signal, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            rows = discover_second_wave_signals(reports, start_date="2026-04-01", end_date="2026-04-30")

            self.assertEqual(1, len(rows))
            self.assertEqual("hist_mlcc_20260410", rows[0]["signal_id"])
            self.assertEqual("historical_backfill", rows[0]["_source_type"])

    def test_engine_auto_builds_historical_backfill_source_when_daily_reports_are_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            market_root = root / "market"
            memory_root = root / "data" / "memory"
            config_path.parent.mkdir(parents=True)
            memory_root.mkdir(parents=True)
            (market_root / "classified").mkdir(parents=True)
            (market_root / "d").mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "project_root": str(root),
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "effectiveness_history": str(memory_root / "effectiveness_history.jsonl"),
                    "benchmark": {"candidates": ["000001"], "min_rows": 2},
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (market_root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            self._write_market_bars(
                market_root,
                {
                    "000001": [100, 100, 100, 100, 100, 100, 100, 100],
                    "600001": [10, 10, 10, 11, 11.5, 12, 12.2, 12.4],
                    "600002": [20, 20, 20, 21, 21.5, 22, 22.2, 22.4],
                },
                month="2026-04",
                start_day=1,
            )
            history_rows = [
                {
                    "theme_id": "old_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "sample_date": "2026-01-01",
                    "horizon": "T+3",
                    "hit": True,
                    "excess_return_leader": 0.10,
                    "excess_return_sector": 0.08,
                },
                {
                    "theme_id": "new_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "sample_date": "2026-04-01",
                    "horizon": "T+3",
                    "hit": True,
                    "excess_return_leader": 0.12,
                    "excess_return_sector": 0.10,
                },
            ]
            (memory_root / "effectiveness_history.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in history_rows) + "\n",
                encoding="utf-8",
            )

            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-04-01",
                end_date="2026-04-03",
                horizons=(1, 3),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )

            run_dir = Path(result["run_dir"])
            source_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_source_signals.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual("completed", result["status"])
            self.assertTrue((reports_root / "backfill" / "second_wave" / "second_wave_signals_2026-04-01_2026-04-03.jsonl").exists())
            self.assertEqual(1, len(source_rows))
            self.assertEqual("historical_backfill", source_rows[0]["source_type"])
            self.assertIn("market_reaction", source_rows[0]["feature_context_sources"])
            self.assertGreaterEqual(source_rows[0]["event_breadth"], 0.5)
            self.assertEqual("ready_with_warnings", result["data_audit"]["data_preparation"]["status"])
            self.assertIn("historical_backfill_generated", result["data_audit"]["data_preparation"]["actions"])
            self.assertIn("historical_backfill_proxy", result["data_audit"]["data_preparation"]["warnings"])
            self.assertIn("native_source_coverage_missing", result["data_audit"]["quality_warnings"])
            self.assertIn("historical_backfill_proxy", result["data_audit"]["missing"])

    def test_prepare_second_wave_backtest_data_reports_blockers_when_sources_cannot_be_filled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports_root = root / "reports"
            market_root = root / "missing_market"

            result = prepare_second_wave_backtest_data(
                project_root=root,
                config={"effectiveness_history": str(root / "missing_effectiveness.jsonl")},
                reports_root=reports_root,
                market_root=market_root,
                start_date="2026-04-01",
                end_date="2026-04-30",
            )

            self.assertEqual("blocked", result["status"])
            self.assertIn("second_wave_source_unavailable", result["blockers"])
            self.assertIn("effectiveness_history_missing", result["unresolved_gaps"])
            self.assertIn("market_root_missing", result["unresolved_gaps"])
            self.assertTrue(result["conclusions"])

    def test_prepare_second_wave_backtest_data_reports_existing_native_coverage_without_backfill(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports_root = root / "reports"
            market_root = root / "market"
            daily = reports_root / "daily" / "2026-06-10"
            daily.mkdir(parents=True)
            (market_root / "d").mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "native_resurrection",
                    "theme_id": "theme_native",
                    "theme_name": "Native",
                    "from_state": "dormant",
                    "to_state": "resurrection",
                    "triggered_at": "2026-06-10T10:00:00+08:00",
                    "leader_pool": ["600001"],
                    "sector_equal_pool": ["600001"],
                    "ranking_features": {"dormancy_days": 60, "chip_cooling": 0.7, "event_reaction": 0.08, "breadth": 0.6},
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            result = prepare_second_wave_backtest_data(
                project_root=root,
                config={},
                reports_root=reports_root,
                market_root=market_root,
                start_date="2026-06-10",
                end_date="2026-06-10",
            )

            self.assertEqual("ready", result["status"])
            self.assertEqual(1, result["coverage"]["native_source_dates_count"])
            self.assertNotIn("second_wave_source_unavailable", result["blockers"])

    def test_prepare_second_wave_backtest_data_backfills_partial_native_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports_root = root / "reports"
            market_root = root / "market"
            memory_root = root / "data" / "memory"
            daily = reports_root / "daily" / "2026-06-10"
            daily.mkdir(parents=True)
            memory_root.mkdir(parents=True)
            (market_root / "classified").mkdir(parents=True)
            (market_root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "native_resurrection",
                    "theme_id": "theme_native",
                    "theme_name": "Native",
                    "from_state": "dormant",
                    "to_state": "resurrection",
                    "triggered_at": "2026-06-10T10:00:00+08:00",
                    "leader_pool": ["600001"],
                    "sector_equal_pool": ["600001"],
                    "ranking_features": {"dormancy_days": 60, "chip_cooling": 0.7, "event_reaction": 0.08, "breadth": 0.6},
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            history_rows = [
                {
                    "theme_id": "old_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "sample_date": "2026-01-01",
                    "horizon": "T+3",
                    "hit": True,
                    "excess_return_leader": 0.10,
                    "excess_return_sector": 0.08,
                },
                {
                    "theme_id": "new_story",
                    "theme_name": "MLCC",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "sample_date": "2026-04-10",
                    "horizon": "T+3",
                    "hit": True,
                    "excess_return_leader": 0.12,
                    "excess_return_sector": 0.10,
                },
            ]
            (memory_root / "effectiveness_history.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in history_rows) + "\n",
                encoding="utf-8",
            )

            result = prepare_second_wave_backtest_data(
                project_root=root,
                config={"effectiveness_history": str(memory_root / "effectiveness_history.jsonl")},
                reports_root=reports_root,
                market_root=market_root,
                start_date="2026-04-01",
                end_date="2026-06-10",
            )

            self.assertEqual("ready_with_warnings", result["status"])
            self.assertIn("historical_backfill_generated", result["actions"])
            self.assertIn("historical_backfill_proxy", result["warnings"])
            self.assertIn("partial_native_source_coverage", result["warnings"])
            self.assertIn("2026-04-10", result["coverage"]["backfill_source_dates"])
            self.assertIn("2026-06-10", result["coverage"]["native_source_dates"])

    def test_parameter_space_has_full_metadata_and_guarded_full_grid(self):
        space = SecondWaveParameterSpace()

        groups = space.groups()
        self.assertIn("event_reaction", groups)
        self.assertIn("scoring_weights", groups)
        self.assertGreaterEqual(len(space.definitions), 30)
        self.assertEqual("最小事件相对强度", space.definition("min_event_reaction_rs").label_zh)
        coarse = space.expand(mode="coarse_to_fine", max_combinations=20000)
        self.assertFalse(coarse["blocked"])
        self.assertGreater(coarse["combinations_count"], 0)
        coarse_grid = space.grid("coarse_to_fine")
        self.assertIn("dormancy_days_min", coarse_grid)
        self.assertEqual([5, 10, 15, 20, 30, 45], coarse_grid["dormancy_days_min"])
        self.assertIn("require_attention_release", coarse_grid)
        self.assertIn("theme_rank_max", coarse_grid)
        self.assertIn("capital_share_min", coarse_grid)
        self.assertIn(999, coarse_grid["theme_rank_max"])
        self.assertIn(0.0, coarse_grid["capital_share_min"])
        search = coarse["parameter_search"]
        traversed_names = {item["name"] for item in search["traversed_parameters"]}
        fixed_names = {item["name"] for item in search["fixed_parameters"]}
        self.assertIn("dormancy_days_min", traversed_names)
        self.assertIn("dormancy_days_max", fixed_names)
        self.assertIn("leader_excess_weight", fixed_names)
        self.assertGreater(search["fixed_count"], 0)
        self.assertIn("params_hash", coarse["candidates"][0])
        self.assertEqual(
            coarse["candidates"][0]["params_hash"],
            params_hash({key: coarse["candidates"][0][key] for key in sorted(coarse["candidates"][0]) if key != "params_hash"}),
        )
        guarded = space.expand(mode="full_grid", max_combinations=2)
        self.assertTrue(guarded["blocked"])
        self.assertIn("full_grid_combination_limit_exceeded", guarded["blockers"])
        self.assertGreater(guarded["combinations_count"], 2)

    def test_coarse_search_covers_reconstructed_real_world_second_wave_distribution(self):
        samples = [
            {
                "signal_id": "realistic_res_1",
                "theme_id": "theme_realistic",
                "sample_scope": "resurrection",
                "triggered_at": "2026-06-10T10:00:00+08:00",
                "horizon": "T+3",
                "horizon_days": 3,
                "data_status": "complete",
                "dormancy_days": 39,
                "dormancy_days_missing": False,
                "event_reaction": 0.08,
                "event_breadth": 0.20,
                "event_confirmed_count": 1,
                "pre_runup": 0.30,
                "chip_cooling": 0.42,
                "effective_score": 0.70,
                "historical_hit_rate": 0.75,
                "history_sample_size": 4,
                "attention_release": False,
                "blocked": False,
                "theme_rank": 999,
                "capital_share": 0.0,
                "second_wave_score": 0.40,
                "excess_return_leader": 0.10,
                "excess_return_sector": 0.06,
                "max_drawdown": -0.02,
            }
        ]

        result = optimize_second_wave_parameters(
            samples,
            horizons=(3,),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
        )

        self.assertEqual("valid", result["optimization_status"])
        self.assertGreater(result["valid_candidate_count"], 0)
        best = result["profiles"]["best_second_wave"]
        self.assertGreater(best["selected_count"], 0)
        self.assertGreater(best["mean_excess_return"], 0.0)
        self.assertLessEqual(best["params"]["min_event_breadth"], 0.20)
        self.assertGreaterEqual(best["params"]["pre_runup_max"], 0.30)
        self.assertLessEqual(best["params"]["chip_cooling_min"], 0.42)
        self.assertLessEqual(best["params"]["second_wave_score_threshold"], 0.40)

    def test_samples_classify_scopes_and_audit_missing_inputs_by_horizon(self):
        samples = build_second_wave_samples(self.sample_signals(), self.sample_outcomes(), horizons=(3, 5), sample_scope="all")

        scopes = {row["sample_scope"] for row in samples}
        self.assertEqual({"resurrection", "fake_rebound", "dormant_candidate"}, scopes)
        resurrection = next(row for row in samples if row["signal_id"] == "res_1" and row["horizon"] == "T+5")
        self.assertEqual(0.09, resurrection["event_reaction"])
        self.assertEqual("2026-06-09 10:00:00", resurrection["event_time"])
        self.assertEqual(0.74, resurrection["chip_cooling"])
        fake = next(row for row in samples if row["signal_id"] == "fake_1" and row["horizon"] == "T+5")
        self.assertEqual("fake_rebound", fake["sample_scope"])

        audit = audit_second_wave_data(samples, horizons=(3, 5))

        self.assertEqual(6, audit["samples_count"])
        self.assertEqual(5, audit["complete_samples_count"])
        self.assertEqual(1, audit["missing_counts"]["missing_outcome"])
        self.assertEqual(2, audit["missing_counts"]["missing_effectiveness"])
        self.assertEqual(0, audit["missing_counts"]["missing_event_time"])
        self.assertEqual(1, audit["immature_outcomes_count"])
        self.assertTrue(any(item["signal_id"] == "cand_1" and item["reason"] == "missing_outcome" for item in audit["missing_details"]))

    def test_samples_keep_outcome_pool_coverage_diagnostics(self):
        signals = [
            {
                "signal_id": "res_coverage",
                "theme_id": "theme_coverage",
                "theme_name": "覆盖诊断",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-10T10:00:00+08:00",
                "ranking_features": {
                    "dormancy_days": 30,
                    "chip_cooling": 0.7,
                    "event_reaction": 0.08,
                    "breadth": 0.5,
                    "effective_score": 0.8,
                    "historical_hit_rate": 0.7,
                    "history_sample_size": 4,
                },
            }
        ]
        outcomes = {
            3: [
                {
                    "signal_id": "res_coverage",
                    "theme_id": "theme_coverage",
                    "horizon": "T+3",
                    "data_status": "complete",
                    "leader_equal_return": 0.10,
                    "sector_equal_return": 0.05,
                    "benchmark_return": 0.01,
                    "excess_return_leader": 0.09,
                    "excess_return_sector": 0.04,
                    "sector_coverage": 0.75,
                    "leader_coverage": 1.0,
                    "sector_valid_count": 3,
                    "sector_total_count": 4,
                    "leader_valid_count": 2,
                    "leader_total_count": 2,
                    "failure_reason": "partial_pool_coverage: future market data unavailable",
                }
            ]
        }

        samples = build_second_wave_samples(signals, outcomes, horizons=(3,), sample_scope="all")

        self.assertEqual(0.75, samples[0]["sector_coverage"])
        self.assertEqual(1.0, samples[0]["leader_coverage"])
        self.assertEqual(3, samples[0]["sector_valid_count"])
        self.assertEqual(4, samples[0]["sector_total_count"])
        self.assertIn("partial_pool_coverage", samples[0]["failure_reason"])

    def test_normalize_uses_second_wave_decision_classification_for_dormant_candidates(self):
        signal = {
            "signal_id": "diag_candidate",
            "theme_id": "theme_robot",
            "theme_name": "机器人",
            "from_state": "dormant",
            "to_state": "dormant",
            "triggered_at": "2026-06-12T10:00:00+08:00",
            "ranking_features": {
                "second_wave_decision": {
                    "classification": "dormant_candidate",
                    "score": 0.52,
                    "reject_reasons": ["min_event_breadth"],
                    "features": {
                        "event_reaction": 0.05,
                        "breadth": 0.42,
                        "chip_cooling": 0.66,
                        "dormancy_days": 45,
                        "effective_score": 0.70,
                        "historical_hit_rate": 0.58,
                        "history_sample_size": 2,
                    },
                }
            },
        }

        normalized = normalize_second_wave_signal(signal)

        self.assertIsNotNone(normalized)
        self.assertEqual("dormant_candidate", normalized["sample_scope"])
        self.assertEqual(0.52, normalized["second_wave_score"])
        self.assertEqual(0.42, normalized["event_breadth"])
        self.assertEqual(0.66, normalized["chip_cooling"])
        self.assertEqual(45, normalized["dormancy_days"])
        self.assertEqual(0.70, normalized["effective_score"])
        self.assertEqual(0.58, normalized["historical_hit_rate"])

    def test_normalize_preserves_feature_values_when_top_level_defaults_are_zero(self):
        signal = {
            "theme_id": "theme_no_id",
            "theme_name": "测试二波候选",
            "from_state": "dormant",
            "to_state": "fake_rebound",
            "triggered_at": "2026-06-17T09:30:00+08:00",
            "effective_score": 0.0,
            "historical_hit_rate": 0.0,
            "ranking_features": {
                "second_wave_score": 0.41,
                "event_reaction": 0.0,
                "breadth": 0.0,
                "chip_cooling": 0.58,
                "historical_hit_rate": 0.67,
                "attention_release": 1.0,
            },
            "evidence_details": [
                {
                    "evidence_type": "news",
                    "value": {"event_time": "2026-06-12 10:00:00", "count": 3},
                },
                {
                    "evidence_type": "weak_price",
                    "value": {
                        "event_time": "2026-06-12 10:00:00",
                        "avg_abnormal_return": 0.0,
                        "breadth": 0.0,
                        "sample_size": 12,
                    },
                },
            ],
        }

        normalized = normalize_second_wave_signal(signal)

        self.assertIsNotNone(normalized)
        self.assertTrue(normalized["signal_id"].startswith("second_wave_"))
        self.assertEqual("2026-06-12 10:00:00", normalized["event_time"])
        self.assertEqual(0.67, normalized["historical_hit_rate"])
        self.assertEqual(12, normalized["history_sample_size"])
        self.assertTrue(normalized["dormancy_days_missing"])

    def test_build_samples_preserves_missing_dormancy_after_source_normalization(self):
        raw_signal = {
            "signal_id": "missing_dormancy_twice",
            "theme_id": "theme_missing_dormancy_twice",
            "theme_name": "缺沉寂二次归一化",
            "from_state": "dormant",
            "to_state": "resurrection",
            "triggered_at": "2026-06-10T10:00:00+08:00",
            "effective_score": 0.78,
            "historical_hit_rate": 0.66,
            "leader_pool": ["600001"],
            "sector_equal_pool": ["600001"],
            "ranking_features": {
                "second_wave_score": 0.76,
                "event_reaction": 0.08,
                "breadth": 0.60,
                "chip_cooling": 0.70,
            },
        }
        normalized_source = normalize_second_wave_signal(raw_signal)

        samples = build_second_wave_samples(
            [normalized_source],
            {
                3: [{
                    "signal_id": "missing_dormancy_twice",
                    "data_status": "complete",
                    "excess_return_leader": 0.09,
                    "excess_return_sector": 0.07,
                }]
            },
            horizons=(3,),
        )

        self.assertTrue(samples[0]["dormancy_days_missing"])

    def test_build_samples_backfills_missing_dormancy_and_chip_cooling_from_state_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_root = root / "data" / "state"
            state_root.mkdir(parents=True)
            (state_root / "themes_current.json").write_text(
                json.dumps({
                    "theme_context": {
                        "theme_id": "theme_context",
                        "name": "Context Backfill",
                        "state": "dormant",
                        "dormancy_days": 90,
                        "leader_pool": ["600001"],
                        "core_pool": ["600001", "600002"],
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            context = load_second_wave_feature_context(root, {})
            raw_signal = {
                "signal_id": "context_backfill",
                "theme_id": "theme_context",
                "theme_name": "Context Backfill",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-10T10:00:00+08:00",
                "effective_score": 0.78,
                "historical_hit_rate": 0.66,
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001"],
                "ranking_features": {
                    "second_wave_score": 0.76,
                    "event_reaction": 0.08,
                    "breadth": 0.60,
                    "history_sample_size": 3,
                    "attention_release": 1.0,
                    "capital_share": 0.10,
                    "theme_rank": 4,
                },
                "evidence_details": [
                    {
                        "evidence_type": "event_reaction",
                        "value": {
                            "event_time": "2026-06-10 10:00:00",
                            "avg_abnormal_return": 0.08,
                            "breadth": 0.60,
                            "confirmed_count": 2,
                        },
                    }
                ],
            }

            samples = build_second_wave_samples(
                [raw_signal],
                {
                    3: [{
                        "signal_id": "context_backfill",
                        "data_status": "complete",
                        "excess_return_leader": 0.09,
                        "excess_return_sector": 0.07,
                        "max_drawdown": -0.02,
                    }]
                },
                horizons=(3,),
                feature_context=context,
            )
            audit = audit_second_wave_data(samples, horizons=(3,))
            result = optimize_second_wave_parameters(samples, horizons=(3,), optimizer_mode="coarse_to_fine", max_combinations=20000)

            self.assertFalse(samples[0]["dormancy_days_missing"])
            self.assertEqual(90, samples[0]["dormancy_days"])
            self.assertGreaterEqual(samples[0]["chip_cooling"], 0.9)
            self.assertIn("state_current", samples[0]["feature_context_sources"])
            self.assertEqual(0, audit["missing_counts"]["missing_dormancy_days"])
            self.assertGreater(result["valid_candidate_count"], 0)
            self.assertGreater(result["profiles"]["best_second_wave"]["selected_count"], 0)

    def test_engine_writes_normalized_source_signals_before_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            snapshot = root / "reports" / "daily" / "2026-06-10" / "snapshot_pre_market.json"
            snapshot.write_text(
                json.dumps({
                    "signal_candidates": [
                        {
                            "theme_id": "theme_no_id",
                            "theme_name": "测试二波候选",
                            "from_state": "dormant",
                            "to_state": "resurrection",
                            "leader_pool": ["600004"],
                            "sector_equal_pool": ["600004"],
                            "effective_score": 0.72,
                            "historical_hit_rate": 0.61,
                            "ranking_features": {
                                "second_wave_score": 0.69,
                                "event_reaction": 0.06,
                                "breadth": 0.55,
                                "chip_cooling": 0.62,
                                "dormancy_days": 45,
                                "attention_release": 1.0,
                                "capital_share": 0.07,
                                "theme_rank": 6,
                            },
                            "evidence_details": [
                                {
                                    "evidence_type": "event_reaction",
                                    "value": {
                                        "event_time": "2026-06-10 09:30:00",
                                        "avg_abnormal_return": 0.06,
                                        "breadth": 0.55,
                                        "confirmed_count": 1,
                                    },
                                }
                            ],
                        }
                    ]
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-12",
                horizons=(3,),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )

            run_dir = Path(result["run_dir"])
            source_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_source_signals.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            no_id_source = next(row for row in source_rows if row["theme_id"] == "theme_no_id")
            self.assertTrue(no_id_source["signal_id"].startswith("second_wave_"))
            outcome_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_outcomes_T3.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            no_id_outcome = next(row for row in outcome_rows if row["theme_id"] == "theme_no_id")
            self.assertEqual(no_id_source["signal_id"], no_id_outcome["signal_id"])
            sample_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_samples_T3.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            no_id_sample = next(row for row in sample_rows if row["theme_id"] == "theme_no_id")
            self.assertEqual("complete", no_id_sample["data_status"])
            self.assertEqual(no_id_source["signal_id"], no_id_sample["signal_id"])

    def test_engine_reconstructs_missing_second_wave_features_for_thin_resurrection_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            market_root = root / "market"
            memory_root = root / "data" / "memory"
            config_path.parent.mkdir(parents=True)
            memory_root.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "project_root": str(root),
                    "reports_root": str(reports_root),
                    "market_root": str(market_root),
                    "effectiveness_history": str(memory_root / "effectiveness_history.jsonl"),
                    "benchmark": {"candidates": ["000001"], "min_rows": 2},
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            self._write_market_bars(
                market_root,
                {
                    "000001": [100, 100, 100, 100, 100, 100],
                    "600001": [10, 10, 9, 10, 10.2, 10.4],
                    "600002": [20, 20, 18, 20, 20.4, 20.8],
                },
            )
            (memory_root / "effectiveness_history.jsonl").write_text(
                "\n".join([
                    json.dumps({
                        "theme_id": "theme_thin",
                        "theme_name": "Thin Theme",
                        "event_type": "industry_trend",
                        "sample_date": "2026-05-01",
                        "horizon": "T+5",
                        "excess_return_leader": 0.12,
                        "hit": True,
                    }, ensure_ascii=False),
                    json.dumps({
                        "theme_id": "theme_thin",
                        "theme_name": "Thin Theme",
                        "event_type": "industry_trend",
                        "sample_date": "2026-05-15",
                        "horizon": "T+3",
                        "excess_return_leader": 0.08,
                        "hit": True,
                    }, ensure_ascii=False),
                ]) + "\n",
                encoding="utf-8",
            )
            state_root = root / "data" / "state"
            state_root.mkdir(parents=True)
            (state_root / "themes_current.json").write_text(
                json.dumps({
                    "theme_thin": {
                        "theme_id": "theme_thin",
                        "name": "Thin Theme",
                        "dormancy_days": 90,
                        "leader_pool": ["600001", "600002"],
                        "core_pool": ["600001", "600002"],
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            daily = reports_root / "daily" / "2026-06-13"
            daily.mkdir(parents=True)
            thin_signal = {
                "signal_id": "thin_resurrection",
                "theme_id": "theme_thin",
                "theme_name": "Thin Theme",
                "signal_type": "STRONG_BUY",
                "priority": "P0",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-13T10:00:00+08:00",
                "leader_pool": ["600001", "600002"],
                "sector_equal_pool": ["600001", "600002"],
                "evidence_ids": ["ev_theme_thin_news", "ev_theme_thin_history"],
            }
            (daily / "signals.jsonl").write_text(json.dumps(thin_signal, ensure_ascii=False) + "\n", encoding="utf-8")

            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-13",
                end_date="2026-06-13",
                horizons=(1, 2),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )

            run_dir = Path(result["run_dir"])
            sample_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_samples_T1.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            sample = next(row for row in sample_rows if row["signal_id"] == "thin_resurrection")
            audit = json.loads((run_dir / "second_wave_data_audit.json").read_text(encoding="utf-8"))
            recommendation = json.loads((run_dir / "second_wave_recommendation.json").read_text(encoding="utf-8"))

            self.assertGreaterEqual(sample["event_reaction"], 0.03)
            self.assertGreaterEqual(sample["event_breadth"], 0.5)
            self.assertGreaterEqual(sample["effective_score"], 0.65)
            self.assertGreaterEqual(sample["historical_hit_rate"], 0.5)
            self.assertGreaterEqual(sample["second_wave_score"], 0.55)
            self.assertIn("market_reaction", sample["feature_context_sources"])
            self.assertIn("effectiveness_history", sample["feature_context_sources"])
            self.assertEqual(0, audit["missing_counts"]["missing_event_time"])
            self.assertEqual(0, audit["missing_counts"]["missing_effectiveness"])
            self.assertGreater(recommendation["valid_candidate_count"], 0)
            self.assertGreater(recommendation["profiles"]["best_second_wave"]["selected_count"], 0)

    def test_audit_and_optimizer_report_missing_dormancy_as_data_gap(self):
        samples = build_second_wave_samples(
            [
                {
                    "signal_id": "res_missing_dormancy",
                    "theme_id": "theme_missing_dormancy",
                    "theme_name": "缺沉寂天数",
                    "from_state": "dormant",
                    "to_state": "resurrection",
                    "triggered_at": "2026-06-10T10:00:00+08:00",
                    "effective_score": 0.78,
                    "historical_hit_rate": 0.66,
                    "leader_pool": ["600001"],
                    "sector_equal_pool": ["600001"],
                    "ranking_features": {
                        "second_wave_score": 0.76,
                        "event_reaction": 0.08,
                        "breadth": 0.60,
                        "chip_cooling": 0.70,
                        "attention_release": 1.0,
                        "capital_share": 0.10,
                        "theme_rank": 4,
                    },
                    "evidence_details": [
                        {
                            "evidence_type": "event_reaction",
                            "value": {
                                "event_time": "2026-06-10 10:00:00",
                                "avg_abnormal_return": 0.08,
                                "breadth": 0.60,
                                "confirmed_count": 2,
                            },
                        }
                    ],
                }
            ],
            {
                3: [
                    {
                        "signal_id": "res_missing_dormancy",
                        "theme_id": "theme_missing_dormancy",
                        "horizon": "T+3",
                        "data_status": "complete",
                        "leader_equal_return": 0.10,
                        "sector_equal_return": 0.08,
                        "benchmark_return": 0.01,
                        "excess_return_leader": 0.09,
                        "excess_return_sector": 0.07,
                        "max_drawdown": -0.02,
                        "hit": True,
                    }
                ]
            },
            horizons=(3,),
            sample_scope="all",
        )

        audit = audit_second_wave_data(samples, horizons=(3,))
        result = optimize_second_wave_parameters(samples, horizons=(3,), optimizer_mode="coarse_to_fine", max_combinations=20000)

        self.assertEqual(1, audit["missing_counts"]["missing_dormancy_days"])
        self.assertIn("missing_dormancy_days", audit["quality_warnings"])
        self.assertIn("missing_dormancy_days", result["optimization_blockers"])
        self.assertEqual("missing_dormancy_days", result["top_candidates"][0]["filter_waterfall"]["rejected_by_primary"][0]["reason"])

    def test_audit_caps_missing_details_and_reports_total_for_gui_performance(self):
        samples = []
        for index in range(750):
            samples.extend(build_second_wave_samples(
                [{
                    "signal_id": f"missing_detail_{index}",
                    "theme_id": f"theme_{index}",
                    "theme_name": "Missing Detail",
                    "from_state": "dormant",
                    "to_state": "resurrection",
                    "triggered_at": "2026-06-10T10:00:00+08:00",
                    "leader_pool": ["600001"],
                    "sector_equal_pool": ["600001"],
                    "ranking_features": {"event_reaction": 0.08, "second_wave_score": 0.70},
                }],
                {},
                horizons=(3,),
            ))

        audit = audit_second_wave_data(samples, horizons=(3,))

        self.assertEqual(750, audit["missing_counts"]["missing_outcome"])
        self.assertEqual(750, audit["missing_counts"]["missing_dormancy_days"])
        self.assertGreater(audit["missing_details_total_count"], len(audit["missing_details"]))
        self.assertLessEqual(len(audit["missing_details"]), 500)
        self.assertTrue(audit["missing_details_truncated"])

    def test_optimizer_returns_second_wave_profiles_pareto_and_blockers(self):
        samples = build_second_wave_samples(self.sample_signals(), self.sample_outcomes(), horizons=(3, 5), sample_scope="all")

        result = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
            walk_forward_splits=2,
        )

        self.assertEqual("valid", result["optimization_status"])
        self.assertGreater(result["candidate_count"], 0)
        self.assertGreater(len(result["pareto"]), 0)
        self.assertIn("best_second_wave", result["profiles"])
        self.assertIn("best_fake_rebound_filter", result["profiles"])
        best = result["profiles"]["best_second_wave"]
        self.assertEqual("second_wave", best["strategy"])
        self.assertTrue(best["can_apply"])
        self.assertGreater(best["metrics"]["resurrection_precision"], 0.0)
        self.assertGreaterEqual(best["metrics"]["fake_rebound_filter_rate"], 0.5)
        self.assertIn("walk_forward", best)
        self.assertIn("horizon_metrics", best["metrics"])
        self.assertGreater(best["selected_count"], 0)
        self.assertGreater(best["mean_excess_return"], 0.0)
        self.assertGreater(best["win_rate"], 0.0)
        self.assertIn("filter_waterfall", best)
        self.assertGreater(best["filter_waterfall"]["selected_rows"], 0)
        self.assertGreater(best["trade_stats"]["trade_count"], 0)
        self.assertGreater(best["selected_count"], best["trade_stats"]["trade_count"])
        self.assertEqual(best["selected_count"], best["trade_stats"]["horizon_result_count"])
        self.assertIn("trades", best)
        first_trade = best["trades"][0]
        self.assertEqual("res_1", first_trade["signal_id"])
        self.assertEqual("theme_mlcc", first_trade["theme_id"])
        self.assertEqual("leader_equal_basket", first_trade["target_type"])
        self.assertEqual("stock_equal_weight_basket", first_trade["target_kind"])
        self.assertEqual(["600001"], first_trade["components"])
        self.assertEqual(["600001", "600002"], first_trade["sector_components"])
        self.assertEqual("2026-06-10", first_trade["entry_date"])
        self.assertEqual("buy", first_trade["entry_action"])
        self.assertEqual("exit_scenarios", first_trade["exit_action"])
        self.assertEqual(2, len(first_trade["exits"]))
        self.assertEqual(["T+3", "T+5"], [row["horizon"] for row in first_trade["exits"]])
        self.assertEqual("2026-06-13", first_trade["exits"][0]["exit_date"])
        self.assertEqual("2026-06-15", first_trade["exits"][1]["exit_date"])
        self.assertGreater(first_trade["exits"][0]["primary_excess_return"], 0.0)
        self.assertGreater(first_trade["exits"][0]["leader_excess_return"], 0.0)

    def test_optimizer_attributes_missed_positive_second_wave_opportunities(self):
        samples = [
            self._optimizer_sample(
                "selected_positive",
                "theme_selected",
                "已选中机会",
                dormancy_days=80,
                event_breadth=0.70,
                leader_excess=0.10,
                sector_excess=0.08,
            ),
            self._optimizer_sample(
                "missed_breadth",
                "theme_breadth",
                "扩散不足但赚钱",
                dormancy_days=80,
                event_breadth=0.20,
                leader_excess=0.09,
                sector_excess=0.06,
            ),
            self._optimizer_sample(
                "missed_dormancy",
                "theme_dormancy",
                "沉寂不足但赚钱",
                dormancy_days=10,
                event_breadth=0.70,
                leader_excess=0.08,
                sector_excess=0.05,
            ),
        ]
        space = SecondWaveParameterSpace(definitions=[
            ParameterDefinition("dormancy_days_min", "最短沉寂天数", "dormancy_candidate", 30, (30,), (30,)),
            ParameterDefinition("dormancy_days_max", "最长沉寂天数", "dormancy_candidate", 9999, (9999,), (9999,)),
            ParameterDefinition("min_event_reaction_rs", "最小事件相对强度", "event_reaction", 0.03, (0.03,), (0.03,)),
            ParameterDefinition("min_event_breadth", "最小事件广度", "event_reaction", 0.50, (0.50,), (0.50,)),
            ParameterDefinition("min_event_confirmed_count", "最少确认个股数", "event_reaction", 1, (1,), (1,)),
            ParameterDefinition("pre_runup_max", "前置涨幅上限", "event_reaction", 1.0, (1.0,), (1.0,)),
            ParameterDefinition("chip_cooling_min", "最小筹码冷却分", "chip_cooling", 0.60, (0.60,), (0.60,)),
            ParameterDefinition("effective_min", "最小历史有效分", "history_effectiveness", 0.60, (0.60,), (0.60,)),
            ParameterDefinition("historical_hit_min", "最小历史命中率", "history_effectiveness", 0.50, (0.50,), (0.50,)),
            ParameterDefinition("history_sample_min", "最小历史样本数", "history_effectiveness", 1, (1,), (1,)),
            ParameterDefinition("theme_rank_max", "题材排名上限", "attention_blocking", 999, (999,), (999,)),
            ParameterDefinition("capital_share_min", "资金占比下限", "attention_blocking", 0.0, (0.0,), (0.0,)),
            ParameterDefinition("second_wave_score_threshold", "二波确认阈值", "output_priority", 0.0, (0.0,), (0.0,)),
            ParameterDefinition("max_second_wave_per_day", "每日二波上限", "output_priority", 999, (999,), (999,)),
            ParameterDefinition("max_p0_per_day", "每日P0上限", "output_priority", 999, (999,), (999,)),
        ])

        result = optimize_second_wave_parameters(
            samples,
            horizons=(3,),
            optimizer_mode="full_grid",
            max_combinations=10,
            parameter_space=space,
        )

        candidate = result["top_candidates"][0]
        attribution = candidate["missed_attribution"]
        self.assertEqual(2, attribution["missed_count"])
        self.assertEqual(2, candidate["filter_waterfall"]["missed_count"])
        self.assertEqual("event_breadth", attribution["rejected_by_primary"][0]["reason"])
        self.assertEqual(1, attribution["rejected_by"]["event_breadth"])
        self.assertEqual(1, attribution["rejected_by"]["dormancy_days_min"])
        self.assertEqual("missed_breadth", attribution["examples"][0]["signal_id"])
        self.assertEqual("event_breadth", attribution["examples"][0]["reject_reason"])
        self.assertEqual("missed_breadth", candidate["metrics"]["missed_examples"][0]["signal_id"])
        self.assertEqual(attribution, result["profiles"]["best_second_wave"]["missed_attribution"])

    def test_trade_ledger_dedupes_duplicate_signals_for_same_execution(self):
        signals = self.sample_signals()
        duplicate = dict(signals[0])
        duplicate["signal_id"] = "res_1_duplicate"
        signals.append(duplicate)
        outcomes = self.sample_outcomes()
        outcomes[3].append({**outcomes[3][0], "signal_id": "res_1_duplicate"})
        outcomes[5].append({**outcomes[5][0], "signal_id": "res_1_duplicate"})
        samples = build_second_wave_samples(signals, outcomes, horizons=(3, 5), sample_scope="all")

        result = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
            walk_forward_splits=2,
        )

        best = result["profiles"]["best_second_wave"]
        duplicate_trades = [
            row for row in best["trades"]
            if row["theme_id"] == "theme_mlcc" and row["entry_date"] == "2026-06-10"
        ]
        self.assertEqual(1, len(duplicate_trades))
        self.assertEqual(2, len(duplicate_trades[0]["source_signal_ids"]))
        self.assertEqual(["res_1", "res_1_duplicate"], duplicate_trades[0]["source_signal_ids"])
        self.assertEqual(["T+3", "T+5"], [row["horizon"] for row in duplicate_trades[0]["exits"]])

    def test_optimizer_treats_immature_long_horizon_outcomes_as_warning_when_candidates_score(self):
        samples = [
            {
                "signal_id": "mature_t3",
                "theme_id": "theme_mature_t3",
                "sample_scope": "resurrection",
                "triggered_at": "2026-06-10T10:00:00+08:00",
                "horizon": "T+3",
                "horizon_days": 3,
                "data_status": "complete",
                "dormancy_days": 39,
                "dormancy_days_missing": False,
                "event_reaction": 0.08,
                "event_breadth": 0.45,
                "event_confirmed_count": 1,
                "pre_runup": 0.20,
                "chip_cooling": 0.50,
                "effective_score": 0.70,
                "historical_hit_rate": 0.75,
                "history_sample_size": 4,
                "attention_release": False,
                "blocked": False,
                "theme_rank": 999,
                "capital_share": 0.0,
                "second_wave_score": 0.40,
                "excess_return_leader": 0.10,
                "excess_return_sector": 0.06,
                "max_drawdown": -0.02,
            }
        ]
        for horizon in (5, 10):
            for index in range(4):
                samples.append({
                    "signal_id": f"immature_t{horizon}_{index}",
                    "theme_id": "theme_mature_t3",
                    "sample_scope": "resurrection",
                    "triggered_at": "2026-06-10T10:00:00+08:00",
                    "horizon": f"T+{horizon}",
                    "horizon_days": horizon,
                    "data_status": "insufficient_future_data",
                    "event_reaction": 0.08,
                    "second_wave_score": 0.40,
                })

        result = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5, 10),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
        )

        self.assertEqual("valid", result["optimization_status"])
        self.assertNotIn("too_many_immature_outcomes", result["optimization_blockers"])
        self.assertIn("too_many_immature_outcomes", result["optimization_risk_flags"])
        self.assertGreater(result["valid_candidate_count"], 0)
        self.assertTrue(result["profiles"]["best_second_wave"]["can_apply"])

    def test_optimizer_parallel_workers_keep_deterministic_ranking(self):
        samples = build_second_wave_samples(self.sample_signals(), self.sample_outcomes(), horizons=(3, 5), sample_scope="all")
        parameter_space = SecondWaveParameterSpace([
            ParameterDefinition("dormancy_days_min", "最短沉寂天数", "dormancy_candidate", 30, (5, 30), (5, 30), coarse_search=True),
        ])

        serial = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
            walk_forward_splits=2,
            max_workers=1,
            parameter_space=parameter_space,
        )
        parallel = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
            walk_forward_splits=2,
            max_workers=2,
            parameter_space=parameter_space,
        )

        self.assertEqual([item["params_hash"] for item in serial["top_candidates"]], [item["params_hash"] for item in parallel["top_candidates"]])
        self.assertEqual(serial["profiles"]["best_second_wave"]["params_hash"], parallel["profiles"]["best_second_wave"]["params_hash"])
        self.assertEqual(2, parallel["execution"]["max_workers"])
        self.assertTrue(parallel["execution"]["parallel"])
        self.assertEqual("process", parallel["execution"]["backend"])

    def test_optimizer_uses_process_backend_for_parallel_cpu_work(self):
        samples = build_second_wave_samples(self.sample_signals(), self.sample_outcomes(), horizons=(3,), sample_scope="all")
        parameter_space = SecondWaveParameterSpace([
            ParameterDefinition("dormancy_days_min", "最短沉寂天数", "dormancy_candidate", 30, (5, 10, 30), (5, 10, 30), coarse_search=True),
        ])
        used_executors: list[tuple[str, int]] = []

        class RecordingExecutor:
            def __init__(self, max_workers: int, initializer=None, initargs=()):
                self.max_workers = max_workers
                used_executors.append(("process", max_workers))
                if initializer:
                    initializer(*initargs)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def map(self, func, iterable, chunksize=1):
                return [func(item) for item in iterable]

        with patch("themeflow.second_wave.optimizer.ProcessPoolExecutor", RecordingExecutor):
            result = optimize_second_wave_parameters(
                samples,
                horizons=(3,),
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
                max_workers=3,
                parameter_space=parameter_space,
            )

        self.assertEqual([("process", 3)], used_executors)
        self.assertEqual("process", result["execution"]["backend"])
        self.assertEqual(3, result["execution"]["max_workers"])
        self.assertTrue(result["execution"]["parallel"])

    def test_optimizer_skips_candidate_grid_when_no_complete_samples(self):
        parameter_space = SecondWaveParameterSpace([
            ParameterDefinition("dormancy_days_min", "最短沉寂天数", "dormancy_candidate", 30, (5, 10, 30), (5, 10, 30), coarse_search=True),
        ])

        result = optimize_second_wave_parameters(
            [],
            horizons=(3,),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
            max_workers=3,
            parameter_space=parameter_space,
        )

        self.assertEqual(0, result["candidate_count"])
        self.assertEqual("invalid_for_optimization", result["optimization_status"])
        self.assertIn("insufficient_complete_samples", result["optimization_blockers"])
        self.assertEqual("serial", result["execution"]["backend"])
        self.assertEqual(0, result["execution"]["candidate_count"])
        self.assertEqual(0, result["valid_candidate_count"])

    def test_successive_halving_search_evaluates_broader_parameter_space(self):
        samples = build_second_wave_samples(self.sample_signals(), self.sample_outcomes(), horizons=(3, 5), sample_scope="all")

        coarse = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="coarse_to_fine",
            max_combinations=20000,
        )
        halving = optimize_second_wave_parameters(
            samples,
            horizons=(3, 5),
            optimizer_mode="successive_halving",
            max_combinations=20000,
            max_workers=2,
        )

        self.assertGreater(halving["candidate_count"], coarse["candidate_count"])
        self.assertGreater(len(halving["search_stages"]), 1)
        self.assertEqual("fine", halving["search_stages"][-1]["stage"])
        self.assertGreater(halving["search_stages"][-1]["candidate_count"], 0)

    def test_engine_writes_complete_artifact_set_and_cli_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            progress_events: list[dict[str, object]] = []

            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-12",
                horizons=(3, 5, 10),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
                progress=progress_events.append,
            )

            run_dir = Path(result["run_dir"])
            self.assertEqual("completed", result["status"])
            self.assertEqual(run_dir / "second_wave_recommendation.json", Path(result["recommendation_path"]))
            for name in (
                "second_wave_samples_T3.jsonl",
                "second_wave_samples_T5.jsonl",
                "second_wave_samples_T10.jsonl",
                "second_wave_outcomes_T3.jsonl",
                "second_wave_outcomes_T5.jsonl",
                "second_wave_outcomes_T10.jsonl",
                "second_wave_data_audit.json",
                "second_wave_candidate_params.jsonl",
                "second_wave_recommendation.json",
                "second_wave_pareto.json",
                "second_wave_attribution.md",
            ):
                self.assertTrue((run_dir / name).exists(), name)
            recommendation = json.loads((run_dir / "second_wave_recommendation.json").read_text(encoding="utf-8"))
            self.assertEqual("second_wave", recommendation["strategy"])
            self.assertEqual("2026-06-10", recommendation["backtest_start_date"])
            self.assertEqual(["T+3", "T+5", "T+10"], recommendation["horizons"])
            stages = [str(item.get("stage") or "") for item in progress_events]
            self.assertIn("discover_signals", stages)
            self.assertIn("replay_outcomes", stages)
            self.assertIn("optimize_parameters", stages)
            self.assertEqual("completed", stages[-1])

            code = main([
                "second-wave-backtest",
                "--project-root",
                str(root),
                "--config",
                str(config_path),
                "--start-date",
                "2026-06-10",
                "--end-date",
                "2026-06-12",
                "--horizons",
                "3,5",
                "--sample-scope",
                "all",
                "--optimizer-mode",
                "coarse_to_fine",
                "--max-combinations",
                "5000",
            ])
            self.assertEqual(0, code)

    def test_engine_filters_non_trading_day_source_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            benchmark_path = root / "market" / "d" / "000001.csv"
            benchmark_lines = [
                line
                for line in benchmark_path.read_text(encoding="utf-8").splitlines()
                if not line.startswith("2026-06-19 ")
            ]
            benchmark_path.write_text("\n".join(benchmark_lines) + "\n", encoding="utf-8")
            friday = dict(self.sample_signals()[0])
            friday["signal_id"] = "non_trading_619"
            friday["triggered_at"] = "2026-06-19T10:00:00+08:00"
            friday["theme_id"] = "theme_non_trading"
            friday["theme_name"] = "非交易日污染"
            daily = root / "reports" / "daily" / "2026-06-19"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(json.dumps(friday, ensure_ascii=False) + "\n", encoding="utf-8")

            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-21",
                horizons=(3, 5),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=5000,
            )

            run_dir = Path(result["run_dir"])
            audit = json.loads((run_dir / "second_wave_data_audit.json").read_text(encoding="utf-8"))
            source_rows = [
                json.loads(line)
                for line in (run_dir / "second_wave_source_signals.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

            self.assertEqual(1, audit["trading_day_filter"]["excluded_count"])
            self.assertEqual({"2026-06-19": 1}, audit["trading_day_filter"]["excluded_by_date"])
            self.assertNotIn("non_trading_619", {row["signal_id"] for row in source_rows})

    def test_cli_second_wave_backtest_defaults_to_t3_t5(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                code = main([
                    "second-wave-backtest",
                    "--project-root",
                    str(root),
                    "--config",
                    str(config_path),
                    "--start-date",
                    "2026-06-10",
                    "--end-date",
                    "2026-06-12",
                    "--sample-scope",
                    "all",
                    "--optimizer-mode",
                    "coarse_to_fine",
                    "--max-combinations",
                    "5000",
                ])

            self.assertEqual(0, code)
            summary = json.loads([line for line in output.getvalue().splitlines() if line.strip()][-1])
            self.assertEqual(["T+3", "T+5"], summary["requested_horizons"])

    def test_cli_second_wave_backtest_prints_compact_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            output = io.StringIO()

            with contextlib.redirect_stdout(output):
                code = main([
                    "second-wave-backtest",
                    "--project-root",
                    str(root),
                    "--config",
                    str(config_path),
                    "--start-date",
                    "2026-06-10",
                    "--end-date",
                    "2026-06-12",
                    "--horizons",
                    "3,5",
                    "--sample-scope",
                    "all",
                    "--optimizer-mode",
                    "coarse_to_fine",
                    "--max-combinations",
                    "5000",
                ])

            self.assertEqual(0, code)
            lines = [line for line in output.getvalue().splitlines() if line.strip()]
            summary = json.loads(lines[-1])
            self.assertIn("data_audit_summary", summary)
            self.assertNotIn("data_audit", summary)
            self.assertNotIn("missing_details", json.dumps(summary, ensure_ascii=False))
            self.assertLess(len(lines[-1]), 5000)

    def test_strategy_profile_application_uses_second_wave_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "registry"
            recommendation = {
                "run_id": "second_wave_20260701_100000",
                "strategy": "second_wave",
                "profiles": {
                    "best_second_wave": {
                        "strategy": "second_wave",
                        "params": {"dormancy_days_min": 45, "min_event_reaction_rs": 0.04},
                        "metrics": {
                            "avg_leader_excess": 0.08,
                            "resurrection_precision": 0.75,
                            "resurrection_recall": 0.2,
                            "sample_count": 120,
                            "trade_count": 12,
                        },
                        "risk_flags": [],
                        "can_apply": True,
                        "score": 0.88,
                    }
                },
            }

            applied = apply_strategy_profile(
                registry,
                recommendation,
                "best_second_wave",
                strategy="second_wave",
                operator="me",
                reason="validated",
            )

            self.assertEqual("applied", applied["status"])
            self.assertEqual("second_wave", applied["strategy"])
            active = json.loads((registry / "strategies" / "second_wave" / "active.json").read_text(encoding="utf-8"))
            self.assertEqual(45, active["params"]["dormancy_days_min"])
            self.assertEqual("second_wave_20260701_100000", active["source_run_id"])
            self.assertEqual("me", active["applied_by"])
            self.assertEqual(0.75, active["backtest_metrics"]["resurrection_precision"])
            self.assertFalse((registry / "active.json").exists())

    def test_gui_second_wave_latest_explains_zero_selection_and_deduplicates_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False),
                encoding="utf-8",
            )
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_20260701_093304"
            run_dir.mkdir(parents=True)
            recommendation = {
                "run_id": "second_wave_20260701_093304",
                "strategy": "second_wave",
                "backtest_started_at": "2026-07-01T09:33:04+00:00",
                "backtest_finished_at": "2026-07-01T09:34:04+00:00",
                "backtest_start_date": "2026-01-01",
                "backtest_end_date": "2026-06-30",
                "horizons": ["T+3", "T+5", "T+10"],
                "candidate_count": 27,
                "optimization_status": "invalid_for_optimization",
                "optimization_blockers": ["missing_dormancy_days"],
                "data_audit": {
                    "samples_count": 1297,
                    "complete_samples_count": 1297,
                    "missing_counts": {"missing_dormancy_days": 635},
                    "quality_warnings": ["missing_dormancy_days"],
                },
                "top_candidates": [
                    {
                        "rank": 1,
                        "params_hash": "same_hash",
                        "score": 0.0,
                        "avg_leader_excess": 0.0,
                        "avg_sector_excess": 0.0,
                        "resurrection_precision": 0.0,
                        "resurrection_recall": 0.0,
                        "fake_rebound_filter_rate": 1.0,
                        "max_drawdown": 0.0,
                        "sample_count": 1297,
                        "usable_count": 1297,
                        "selected_count": 0,
                        "risk_flags": ["missing_dormancy_days", "insufficient_scoring_samples"],
                        "can_apply": False,
                        "params": {"dormancy_days_min": 30, "min_event_reaction_rs": 0.03},
                        "filter_waterfall": {
                            "input_rows": 1297,
                            "complete_rows": 1297,
                            "selected_rows": 0,
                            "missed_count": 2,
                            "missed_rejected_by": {"event_breadth": 2},
                            "missed_rejected_by_primary": [{"reason": "event_breadth", "count": 2}],
                            "rejected_by": {"missing_dormancy_days": 635, "fake_rebound_scope": 662},
                            "rejected_by_primary": [
                                {"reason": "fake_rebound_scope", "count": 662},
                                {"reason": "missing_dormancy_days", "count": 635},
                            ],
                        },
                        "missed_attribution": {
                            "missed_count": 2,
                            "rejected_by": {"event_breadth": 2},
                            "rejected_by_primary": [{"reason": "event_breadth", "count": 2}],
                            "examples": [{"signal_id": "missed_gold", "theme_name": "黄金", "reject_reason": "event_breadth"}],
                        },
                    }
                ],
                "profiles": {
                    "best_second_wave": {
                        "profile_name": "best_second_wave",
                        "strategy": "second_wave",
                        "params_hash": "same_hash",
                        "score": 0.0,
                        "metrics": {"selected_count": 0, "avg_leader_excess": 0.0},
                        "risk_flags": ["missing_dormancy_days", "insufficient_scoring_samples"],
                        "can_apply": False,
                        "params": {"dormancy_days_min": 30, "min_event_reaction_rs": 0.03},
                        "missed_attribution": {
                            "missed_count": 2,
                            "rejected_by": {"event_breadth": 2},
                            "rejected_by_primary": [{"reason": "event_breadth", "count": 2}],
                            "examples": [{"signal_id": "missed_gold", "theme_name": "黄金", "reject_reason": "event_breadth"}],
                        },
                    },
                    "best_precision": {
                        "profile_name": "best_precision",
                        "strategy": "second_wave",
                        "params_hash": "same_hash",
                        "score": 0.0,
                        "metrics": {"selected_count": 0, "avg_leader_excess": 0.0},
                        "risk_flags": ["missing_dormancy_days", "insufficient_scoring_samples"],
                        "can_apply": False,
                        "params": {"dormancy_days_min": 30, "min_event_reaction_rs": 0.03},
                    },
                },
            }
            (run_dir / "second_wave_recommendation.json").write_text(
                json.dumps(recommendation, ensure_ascii=False),
                encoding="utf-8",
            )

            latest = GuiSecondWaveBacktestService(root, config_path).latest()

            self.assertEqual(1, len(latest["result_rows"]))
            row = latest["result_rows"][0]
            self.assertEqual(0, row["selected_count"])
            self.assertEqual("missing_dormancy_days", row["primary_rejection"]["reason"])
            self.assertEqual(635, row["primary_rejection"]["count"])
            self.assertEqual(635, row["filter_waterfall"]["rejected_by"]["missing_dormancy_days"])
            self.assertEqual(2, row["missed_attribution"]["missed_count"])
            self.assertEqual("event_breadth", row["missed_attribution"]["rejected_by_primary"][0]["reason"])
            cards = latest["profile_cards"]
            self.assertEqual(1, len(cards))
            self.assertEqual("same_hash", cards[0]["params_hash"])
            self.assertEqual("best_second_wave", cards[0]["profile_name"])
            self.assertEqual(["best_second_wave", "best_precision"], cards[0]["profile_names"])
            self.assertIn("二波综合最优", cards[0]["profile_labels"])
            self.assertEqual(0, cards[0]["selected_count"])
            self.assertEqual("missing_dormancy_days", cards[0]["primary_rejection"]["reason"])
            self.assertEqual(2, cards[0]["missed_attribution"]["missed_count"])

        html = (Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html").read_text(encoding="utf-8")
        adaptive_section = html[html.index('id="page-adaptive"'):html.index('id="page-status"')]
        workbench_section = html[html.index('id="page-workbench"'):html.index('id="page-signals"')]
        self.assertIn("secondWaveProfilesBody", adaptive_section)
        self.assertNotIn("secondWaveProfilesBody", workbench_section)

    def test_gui_second_wave_blocks_low_quality_profile_application(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_low_quality"
            run_dir.mkdir(parents=True)
            recommendation = {
                "run_id": "second_wave_low_quality",
                "strategy": "second_wave",
                "optimization_status": "valid",
                "optimization_blockers": [],
                "top_candidates": [
                    {
                        "rank": 1,
                        "params_hash": "low_quality_hash",
                        "strategy": "second_wave",
                        "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                        "metrics": {
                            "resurrection_recall": 0.05,
                            "resurrection_precision": 1.0,
                            "sample_count": 120,
                            "selected_count": 7,
                        },
                        "score": 0.8,
                        "resurrection_recall": 0.05,
                        "resurrection_precision": 1.0,
                        "sample_count": 120,
                        "selected_count": 7,
                        "trade_count": 7,
                        "risk_flags": [],
                        "can_apply": True,
                    }
                ],
                "profiles": {
                    "best_second_wave": {
                        "profile_name": "best_second_wave",
                        "strategy": "second_wave",
                        "params_hash": "low_quality_hash",
                        "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                        "metrics": {
                            "resurrection_recall": 0.05,
                            "resurrection_precision": 1.0,
                            "sample_count": 120,
                            "selected_count": 7,
                        },
                        "score": 0.8,
                        "resurrection_recall": 0.05,
                        "resurrection_precision": 1.0,
                        "sample_count": 120,
                        "selected_count": 7,
                        "trade_count": 7,
                        "risk_flags": [],
                        "can_apply": True,
                    }
                },
            }
            (run_dir / "second_wave_recommendation.json").write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")
            service = GuiSecondWaveBacktestService(root, config_path)

            latest = service.latest()
            card = latest["profile_cards"][0]

            self.assertFalse(card["can_apply"])
            self.assertIn("low_resurrection_recall", card["risk_flags"])
            with self.assertRaisesRegex(ValueError, "quality gate"):
                service.apply_profile({"profile": "best_second_wave", "operator": "me", "reason": "too good to be true"})
            self.assertFalse((root / "data" / "parameter_registry" / "strategies" / "second_wave" / "active.json").exists())

    def test_gui_second_wave_uses_recommendation_quality_gate_for_application(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_short_window"
            run_dir.mkdir(parents=True)
            profile = {
                "profile_name": "best_second_wave",
                "strategy": "second_wave",
                "params_hash": "short_window_hash",
                "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                "metrics": {
                    "resurrection_recall": 0.05,
                    "resurrection_precision": 1.0,
                    "sample_count": 20,
                    "selected_count": 7,
                    "trade_count": 7,
                },
                "score": 0.8,
                "resurrection_recall": 0.05,
                "sample_count": 20,
                "selected_count": 7,
                "trade_count": 7,
                "risk_flags": [],
                "can_apply": True,
            }
            recommendation = {
                "run_id": "second_wave_short_window",
                "strategy": "second_wave",
                "optimization_status": "valid",
                "optimization_blockers": [],
                "profile_quality_gate": {
                    "min_recall": 0.01,
                    "min_sample_count": 10,
                    "min_trade_count": 5,
                },
                "top_candidates": [dict(profile, rank=1)],
                "profiles": {"best_second_wave": profile},
            }
            (run_dir / "second_wave_recommendation.json").write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")
            service = GuiSecondWaveBacktestService(root, config_path)

            latest = service.latest()
            card = latest["profile_cards"][0]
            applied = service.apply_profile({"profile": "best_second_wave", "operator": "me", "reason": "short window"})

            self.assertTrue(card["can_apply"])
            self.assertEqual([], card["risk_flags"])
            self.assertEqual("second_wave", applied["applied"]["strategy"])
            active = json.loads((root / "data" / "parameter_registry" / "strategies" / "second_wave" / "active.json").read_text(encoding="utf-8"))
            self.assertEqual(0.01, active["profile_quality_gate"]["min_recall"])
            self.assertEqual(5, active["profile_quality_gate"]["min_trade_count"])

    def test_gui_second_wave_latest_accepts_quality_gate_override_for_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_gate_override"
            run_dir.mkdir(parents=True)
            profile = {
                "profile_name": "best_recall",
                "strategy": "second_wave",
                "params_hash": "gate_override_hash",
                "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                "metrics": {
                    "resurrection_recall": 0.032459,
                    "resurrection_precision": 0.76,
                    "sample_count": 1180,
                    "selected_count": 34,
                    "trade_count": 15,
                },
                "score": 0.8,
                "resurrection_recall": 0.032459,
                "sample_count": 1180,
                "selected_count": 34,
                "trade_count": 15,
                "risk_flags": [],
                "can_apply": True,
            }
            recommendation = {
                "run_id": "second_wave_gate_override",
                "strategy": "second_wave",
                "optimization_status": "valid",
                "optimization_blockers": [],
                "profile_quality_gate": {
                    "min_recall": 0.15,
                    "min_sample_count": 50,
                    "min_trade_count": 10,
                },
                "top_candidates": [dict(profile, rank=1)],
                "profiles": {"best_recall": profile},
            }
            (run_dir / "second_wave_recommendation.json").write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")
            service = GuiSecondWaveBacktestService(root, config_path)

            default_card = service.latest()["profile_cards"][0]
            override_card = service.latest({"profile_min_recall": 0.03})["profile_cards"][0]

            self.assertFalse(default_card["can_apply"])
            self.assertIn("low_resurrection_recall", default_card["risk_flags"])
            self.assertTrue(override_card["can_apply"])
            self.assertEqual([], override_card["risk_flags"])

    def test_gui_second_wave_apply_accepts_quality_gate_override_from_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_gate_apply_override"
            run_dir.mkdir(parents=True)
            profile = {
                "profile_name": "best_recall",
                "strategy": "second_wave",
                "params_hash": "gate_apply_override_hash",
                "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                "metrics": {
                    "resurrection_recall": 0.032459,
                    "resurrection_precision": 0.76,
                    "sample_count": 1180,
                    "selected_count": 34,
                    "trade_count": 15,
                },
                "score": 0.8,
                "resurrection_recall": 0.032459,
                "sample_count": 1180,
                "selected_count": 34,
                "trade_count": 15,
                "risk_flags": [],
                "can_apply": True,
            }
            recommendation = {
                "run_id": "second_wave_gate_apply_override",
                "strategy": "second_wave",
                "optimization_status": "valid",
                "optimization_blockers": [],
                "profile_quality_gate": {
                    "min_recall": 0.15,
                    "min_sample_count": 50,
                    "min_trade_count": 10,
                },
                "top_candidates": [dict(profile, rank=1)],
                "profiles": {"best_recall": profile},
            }
            (run_dir / "second_wave_recommendation.json").write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")
            service = GuiSecondWaveBacktestService(root, config_path)

            applied = service.apply_profile({
                "profile": "best_recall",
                "operator": "me",
                "reason": "apply with gui gate override",
                "profile_min_recall": 0.03,
                "profile_min_sample_count": 50,
                "profile_min_trade_count": 10,
            })

            self.assertEqual("second_wave", applied["applied"]["strategy"])
            active = json.loads((root / "data" / "parameter_registry" / "strategies" / "second_wave" / "active.json").read_text(encoding="utf-8"))
            self.assertEqual(0.03, active["profile_quality_gate"]["min_recall"])
            self.assertEqual("second_wave_gate_apply_override", active["source_run_id"])

    def test_gui_second_wave_latest_uses_active_profile_quality_gate_as_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            run_dir = reports_root / "backtest" / "second_wave" / "second_wave_active_gate_default"
            run_dir.mkdir(parents=True)
            profile = {
                "profile_name": "best_recall",
                "strategy": "second_wave",
                "params_hash": "active_gate_default_hash",
                "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                "metrics": {
                    "resurrection_recall": 0.032459,
                    "resurrection_precision": 0.76,
                    "sample_count": 1180,
                    "selected_count": 34,
                    "trade_count": 15,
                },
                "score": 0.8,
                "resurrection_recall": 0.032459,
                "sample_count": 1180,
                "selected_count": 34,
                "trade_count": 15,
                "risk_flags": [],
                "can_apply": True,
            }
            recommendation = {
                "run_id": "second_wave_active_gate_default",
                "strategy": "second_wave",
                "optimization_status": "valid",
                "optimization_blockers": [],
                "profile_quality_gate": {
                    "min_recall": 0.15,
                    "min_sample_count": 50,
                    "min_trade_count": 10,
                },
                "top_candidates": [dict(profile, rank=1)],
                "profiles": {"best_recall": profile},
            }
            (run_dir / "second_wave_recommendation.json").write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")
            service = GuiSecondWaveBacktestService(root, config_path)

            service.apply_profile({
                "profile": "best_recall",
                "operator": "me",
                "reason": "apply with lower gui gate",
                "profile_min_recall": 0.03,
                "profile_min_sample_count": 50,
                "profile_min_trade_count": 10,
            })
            latest = service.latest()
            blank_query_latest = service.latest({
                "profile_min_recall": "",
                "profile_min_sample_count": "",
                "profile_min_trade_count": "",
            })

            self.assertEqual(0.03, latest["profile_quality_gate"]["min_recall"])
            self.assertEqual(0.03, blank_query_latest["profile_quality_gate"]["min_recall"])
            self.assertTrue(latest["profile_cards"][0]["can_apply"])
            self.assertEqual([], latest["profile_cards"][0]["risk_flags"])

    def test_gui_second_wave_marks_legacy_active_profile_rejected_without_screening(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            reports_root = root / "reports"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports_root)}, ensure_ascii=False), encoding="utf-8")
            registry = root / "data" / "parameter_registry" / "strategies" / "second_wave"
            registry.mkdir(parents=True)
            (registry / "active.json").write_text(
                json.dumps({"dormancy_days_min": 5, "second_wave_score_threshold": 0.35}, ensure_ascii=False),
                encoding="utf-8",
            )
            daily = root / "reports" / "daily" / "2026-06-13"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps(
                    {
                        "signal_id": "would_pass_if_legacy_loaded",
                        "theme_id": "theme_legacy",
                        "theme_name": "legacy active",
                        "from_state": "dormant",
                        "to_state": "resurrection",
                        "triggered_at": "2026-06-13T10:30:00+08:00",
                        "priority": "P1",
                        "ranking_features": {
                            "second_wave_score": 0.91,
                            "event_reaction": 0.11,
                            "breadth": 0.76,
                            "event_confirmed_count": 3,
                            "chip_cooling": 0.88,
                            "dormancy_days": 120,
                            "effective_score": 0.90,
                            "historical_hit_rate": 0.80,
                            "history_sample_size": 6,
                            "attention_release": 1.0,
                            "blocked": False,
                            "pre_runup": 0.02,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            latest = GuiSecondWaveBacktestService(root, config_path).latest()

            self.assertIsNone(latest["active_screening"])
            self.assertFalse(latest["active_profile"]["accepted"])
            self.assertEqual("legacy_lifecycle", latest["active_profile"]["fallback"])
            self.assertIn("active_profile_not_audited", latest["active_profile"]["reject_reasons"])
            self.assertEqual("参数未审计，正式系统已回退生命周期默认值", latest["active_profile"]["status_label"])

    def test_gui_service_task_and_static_frontend_expose_second_wave_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-12",
                horizons=(3, 5),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )
            self._mark_second_wave_recommendation_quality_fixture(Path(result["recommendation_path"]))

            service = GuiSecondWaveBacktestService(root, config_path)
            latest = service.latest()

            self.assertTrue(latest["exists"])
            self.assertEqual("second_wave", latest["strategy"])
            self.assertGreater(len(latest["result_rows"]), 0)
            self.assertGreater(len(latest["profile_cards"]), 0)
            row = latest["result_rows"][0]
            card = latest["profile_cards"][0]
            self.assertGreater(row["trade_count"], 0)
            self.assertGreater(len(row["trades"]), 0)
            self.assertEqual(row["trade_count"], row["trade_stats"]["trade_count"])
            self.assertGreaterEqual(row["trade_stats"]["horizon_result_count"], row["trade_count"])
            self.assertEqual(row["trades"][0]["entry_date"], "2026-06-10")
            self.assertEqual(row["trades"][0]["target_type"], "leader_equal_basket")
            self.assertGreater(len(row["trades"][0]["exits"]), 0)
            self.assertEqual(row["trades"][0]["exits"][0]["exit_date"], "2026-06-13")
            self.assertIn("missed_attribution", row)
            self.assertIn("missed_attribution", card)
            self.assertGreater(card["trade_count"], 0)
            self.assertGreater(len(card["trades"]), 0)
            applied = service.apply_profile({"profile": "best_second_wave", "operator": "me", "reason": "gui apply", "screen": True})
            self.assertEqual("second_wave", applied["applied"]["strategy"])
            self.assertIn("screening", applied)
            self.assertIn("selected_signals", applied["screening"])
            self.assertGreater(applied["screening"]["selected_count"], 0)
            self.assertLessEqual(applied["screening"]["selected_count"], applied["screening"]["input_count"])
            self.assertIn("signal_id", applied["screening"]["selected_signals"][0])
            candidate = latest["result_rows"][0]
            candidate_applied = service.apply_profile({
                "params_hash": candidate["params_hash"],
                "operator": "me",
                "reason": "gui apply candidate",
                "screen": True,
            })
            self.assertEqual("second_wave", candidate_applied["applied"]["strategy"])
            self.assertTrue(candidate_applied["applied"]["profile_name"].startswith("candidate_"))
            self.assertEqual(candidate["params"]["dormancy_days_min"], candidate_applied["applied"]["proposed_parameters"]["dormancy_days_min"])
            self.assertIn("screening", candidate_applied)
            self.assertIn("selected_signals", candidate_applied["screening"])

            registry = GuiTaskRegistry(root, config_path)
            self.assertIn("second-wave-backtest", " ".join(registry.command_for("second_wave_backtest")))
            task = next(item for item in registry.tasks() if item["name"] == "second_wave_backtest")
            self.assertIn("板块二波", task["label"])

        app_js = (Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js").read_text(encoding="utf-8")
        helper_js = (Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "gui_state.js").read_text(encoding="utf-8")
        html = (Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/api/second-wave-backtest", helper_js)
        self.assertIn("guiState.secondWaveBacktestUrl", app_js)
        self.assertIn("/api/second-wave-apply", app_js)
        self.assertIn("second_wave_backtest", app_js)
        self.assertIn("secondWaveSort", app_js)
        self.assertIn("applySecondWaveAndScreen", app_js)
        self.assertIn("secondWaveScreening", app_js)
        self.assertIn("snapshot_selected_count", app_js)
        self.assertIn("second_wave_screening", app_js)
        self.assertIn("data-second-wave-candidate", app_js)
        self.assertIn("data-second-wave-candidate-screen", app_js)
        self.assertIn("primaryRejectionLabel", app_js)
        self.assertIn("renderSecondWaveTrades", app_js)
        self.assertIn("trade_count", app_js)
        self.assertIn("entry_date", app_js)
        self.assertIn("exit_scenarios", app_js)
        self.assertIn("target_type", app_js)
        self.assertIn("horizon_result_count", app_js)
        self.assertIn("missedAttributionLabel", app_js)
        self.assertIn("renderMissedAttribution", app_js)
        self.assertIn("missed_attribution", app_js)
        self.assertIn("active_screening", app_js)
        self.assertIn("app.secondWaveScreening = secondWave?.active_screening || null", app_js)
        self.assertIn("app.secondWaveScreening = payload?.active_screening || null", app_js)
        self.assertIn('app.selectedSignalSource = "second_wave";', app_js)
        self.assertIn("signalQuery:", app_js)
        self.assertIn("signalPage:", app_js)
        self.assertNotIn("function signalSourceRows()", app_js)
        self.assertIn("const topSignals = (app.dashboard?.signals || []).slice(0, 6);", app_js)
        self.assertIn("const rows = page.rows || [];", app_js)
        self.assertIn("signalQueryUrl(app.signalQuery)", app_js)
        self.assertIn("data_preparation", app_js)
        self.assertIn("native_report_coverage_ratio", app_js)
        self.assertIn("historical_backfill_proxy", app_js)
        self.assertIn("partial_native_source_coverage", app_js)
        self.assertIn("native_report_dates_missing", app_js)
        self.assertIn("selected_count", app_js)
        self.assertIn("mean_excess_return", app_js)
        self.assertIn("renderSecondWaveActiveProfile", app_js)
        self.assertIn("active_profile_not_audited", app_js)
        self.assertIn("profile_quality_gate", app_js)
        self.assertIn("secondWaveQualityGateDirty", app_js)
        self.assertIn("secondWaveQualityGateRefreshTimer", app_js)
        self.assertIn("window.setTimeout", app_js)
        self.assertIn("function secondWaveBacktestUrl()", app_js)
        self.assertIn("profile_min_recall", helper_js)
        self.assertIn("if (app.secondWaveQualityGateDirty) return;", app_js)
        self.assertIn("themeflow_signal_source", app_js)
        self.assertIn("persistSelectedSignalSource", app_js)
        self.assertIn('["secondWaveProfileMinRecall", "secondWaveProfileMinSampleCount", "secondWaveProfileMinTradeCount"]', app_js)
        self.assertIn("secondWaveActiveProfile", html)
        self.assertIn("secondWaveProfileMinRecall", html)
        self.assertIn("secondWaveProfileMinSampleCount", html)
        self.assertIn("secondWaveProfileMinTradeCount", html)
        self.assertIn("missing_dormancy_days", app_js)
        self.assertIn("profile_labels", app_js)
        self.assertIn("secondWaveStartDate", html)
        self.assertIn("secondWaveProfilesBody", html)
        self.assertIn("板块二波专项回测", html)

    def test_static_frontend_splits_workbench_current_signals_and_signal_center_source_switch(self):
        app_js = (Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js").read_text(encoding="utf-8")

        self.assertIn("const topSignals = (app.dashboard?.signals || []).slice(0, 6);", app_js)
        self.assertIn("const rows = page.rows || [];", app_js)
        self.assertIn("refreshSignals()", app_js)
        self.assertIn("signalQueryUrl(app.signalQuery)", app_js)
        self.assertNotIn("const signals = signalSourceRows();", app_js)

    def test_gui_apply_and_screen_uses_live_signal_center_second_wave_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-12",
                horizons=(3, 5),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )
            self._mark_second_wave_recommendation_quality_fixture(Path(result["recommendation_path"]))
            live_signal = {
                "signal_id": "live_second_wave_probe",
                "theme_id": "theme_live_ai",
                "theme_name": "AI app",
                "from_state": "seedling",
                "to_state": "ignition",
                "triggered_at": "2026-06-13T10:30:00+08:00",
                "signal_type": "buy_candidate",
                "priority": "P1",
                "ranking_score": 0.88,
                "effective_score": 0.90,
                "historical_hit_rate": 0.80,
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "why_now": "live signal carries second-wave features",
                "ranking_features": {
                    "second_wave_score": 0.91,
                    "event_reaction": 0.11,
                    "breadth": 0.76,
                    "event_confirmed_count": 3,
                    "chip_cooling": 0.88,
                    "dormancy_days": 120,
                    "effective_score": 0.90,
                    "historical_hit_rate": 0.80,
                    "history_sample_size": 6,
                    "attention_release": 1.0,
                    "capital_share": 0.20,
                    "theme_rank": 2,
                    "blocked": False,
                    "pre_runup": 0.02,
                },
            }
            daily = root / "reports" / "daily" / "2026-06-13"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"ok": True, "code": "000001"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(json.dumps(live_signal, ensure_ascii=False) + "\n", encoding="utf-8")

            service = GuiSecondWaveBacktestService(root, config_path)
            applied = service.apply_profile({"profile": "best_second_wave", "operator": "me", "reason": "screen live", "screen": True})
            screening = applied["screening"]

            self.assertEqual(1, screening["input_count"])
            self.assertEqual(1, screening["selected_count"])
            self.assertEqual("ready", screening["status"])
            self.assertEqual("live_second_wave_probe", screening["selected_signals"][0]["signal_id"])
            self.assertEqual("live_signal", screening["selected_signals"][0]["ranking_features"]["source_type"])

    def test_gui_apply_and_screen_backfills_live_dormancy_from_state_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            result = run_second_wave_backtest(
                root,
                config_path,
                start_date="2026-06-10",
                end_date="2026-06-12",
                horizons=(3, 5),
                sample_scope="all",
                optimizer_mode="coarse_to_fine",
                max_combinations=20000,
            )
            self._mark_second_wave_recommendation_quality_fixture(Path(result["recommendation_path"]))
            state_root = root / "data" / "state"
            state_root.mkdir(parents=True)
            (state_root / "themes_current.json").write_text(
                json.dumps({
                    "theme_live_storage": {
                        "theme_id": "theme_live_storage",
                        "name": "live storage",
                        "state": "ignition",
                        "dormancy_days": 120,
                        "leader_pool": ["600001"],
                        "core_pool": ["600001", "600002"],
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            live_signal = {
                "signal_id": "live_second_wave_state_backfill",
                "theme_id": "theme_live_storage",
                "theme_name": "live storage",
                "from_state": "seedling",
                "to_state": "ignition",
                "triggered_at": "2026-06-13T10:30:00+08:00",
                "priority": "P1",
                "ranking_score": 0.88,
                "effective_score": 0.90,
                "historical_hit_rate": 0.80,
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "ranking_features": {
                    "second_wave_score": 0.91,
                    "event_reaction": 0.11,
                    "breadth": 0.76,
                    "event_confirmed_count": 3,
                    "chip_cooling": 0.0,
                    "effective_score": 0.90,
                    "historical_hit_rate": 0.80,
                    "history_sample_size": 6,
                    "attention_release": 1.0,
                    "capital_share": 0.20,
                    "theme_rank": 2,
                    "blocked": False,
                    "pre_runup": 0.02,
                },
            }
            daily = root / "reports" / "daily" / "2026-06-13"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"ok": True, "code": "000001"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(json.dumps(live_signal, ensure_ascii=False) + "\n", encoding="utf-8")

            service = GuiSecondWaveBacktestService(root, config_path)
            screening = service.apply_profile({"profile": "best_second_wave", "operator": "me", "reason": "screen live", "screen": True})["screening"]

            self.assertEqual(1, screening["input_count"])
            self.assertEqual(1, screening["selected_count"])
            self.assertEqual(120, screening["selected_signals"][0]["ranking_features"]["dormancy_days"])
            self.assertGreaterEqual(screening["selected_signals"][0]["ranking_features"]["chip_cooling"], 1.0)
            self.assertNotIn("missing_dormancy_days", screening["rejected_by"])

    def test_gui_latest_exposes_persisted_second_wave_screening_for_signal_center(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self._write_fixture_project(root)
            registry = root / "data" / "parameter_registry" / "strategies" / "second_wave"
            registry.mkdir(parents=True)
            active_profile = {
                "params": {
                    "dormancy_days_min": 5,
                    "min_event_reaction_rs": 0.05,
                    "min_event_breadth": 0.45,
                    "min_event_confirmed_count": 1,
                    "chip_cooling_min": 0.4,
                    "effective_min": 0.65,
                    "historical_hit_min": 0.5,
                    "history_sample_min": 1,
                    "second_wave_score_threshold": 0.35,
                    "pre_runup_max": 0.35,
                    "require_attention_release": False,
                },
                "source_run_id": "second_wave_qualified_fixture",
                "backtest_metrics": {
                    "resurrection_recall": 0.2,
                    "resurrection_precision": 0.75,
                    "sample_count": 120,
                    "trade_count": 12,
                },
                "risk_flags": [],
                "applied_by": "test",
                "applied_at": "2026-07-06T12:00:00+00:00",
                "previous_active": {},
            }
            (registry / "active.json").write_text(json.dumps(active_profile, ensure_ascii=False), encoding="utf-8")
            live_signal = {
                "signal_id": "live_second_wave_persisted",
                "theme_id": "theme_live_persisted",
                "theme_name": "live persisted",
                "from_state": "seedling",
                "to_state": "ignition",
                "triggered_at": "2026-06-13T10:30:00+08:00",
                "priority": "P1",
                "ranking_score": 0.88,
                "effective_score": 0.90,
                "historical_hit_rate": 0.80,
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "ranking_features": {
                    "second_wave_score": 0.91,
                    "event_reaction": 0.11,
                    "breadth": 0.76,
                    "event_confirmed_count": 3,
                    "chip_cooling": 0.88,
                    "dormancy_days": 120,
                    "effective_score": 0.90,
                    "historical_hit_rate": 0.80,
                    "history_sample_size": 6,
                    "attention_release": 1.0,
                    "capital_share": 0.20,
                    "theme_rank": 2,
                    "blocked": False,
                    "pre_runup": 0.02,
                },
            }
            daily = root / "reports" / "daily" / "2026-06-13"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"ok": True, "code": "000001"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(json.dumps(live_signal, ensure_ascii=False) + "\n", encoding="utf-8")
            runtime = root / "data" / "runtime" / "second_wave"
            runtime.mkdir(parents=True)
            (runtime / "latest.json").write_text(json.dumps({
                "status": "ready",
                "generated_at": "2026-06-13T10:31:00+08:00",
                "source_as_of": "2026-06-13T10:30:00+08:00",
                "next_refresh_at": "2026-06-13T10:35:00+08:00",
                "source_revision": {"date": "2026-06-13", "slot": "", "path": str(daily), "revision": "fixture-r1"},
                "profile_name": "active_registry",
                "params_hash": "fixture-params",
                "input_count": 1,
                "selected_count": 1,
                "rejected_by": {},
                "rejected_by_primary": {},
                "rows": [live_signal],
            }, ensure_ascii=False), encoding="utf-8")

            service = GuiSecondWaveBacktestService(root, config_path)
            latest = service.latest()

            self.assertTrue(latest["active_profile"]["accepted"])
            self.assertIn("active_screening", latest)
            self.assertEqual("active_registry", latest["active_screening"]["profile_name"])
            self.assertEqual(1, latest["active_screening"]["input_count"])
            self.assertEqual(1, latest["active_screening"]["selected_count"])
            self.assertEqual("live_second_wave_persisted", latest["active_screening"]["selected_signals"][0]["signal_id"])

    def test_second_wave_gui_task_command_uses_run_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            registry = GuiTaskRegistry(root, config_path)

            command = registry.command_for(
                "second_wave_backtest",
                {
                    "start_date": "2026-01-01",
                    "end_date": "2026-06-30",
                    "horizons": ["3", "5"],
                    "sample_scope": "resurrection",
                    "optimizer_mode": "full_grid",
                    "max_combinations": 20000,
                    "max_workers": 6,
                    "parallel_backend": "process",
                    "profile_min_recall": 0.02,
                    "profile_min_sample_count": 20,
                    "profile_min_trade_count": 4,
                    "allow_excessive": True,
                },
            )

            joined = " ".join(command)
            self.assertIn("--start-date 2026-01-01", joined)
            self.assertIn("--end-date 2026-06-30", joined)
            self.assertIn("--horizons 3,5", joined)
            self.assertIn("--sample-scope resurrection", joined)
            self.assertIn("--optimizer-mode full_grid", joined)
            self.assertIn("--max-combinations 20000", joined)
            self.assertIn("--max-workers 6", joined)
            self.assertIn("--parallel-backend process", joined)
            self.assertIn("--profile-min-recall 0.02", joined)
            self.assertIn("--profile-min-sample-count 20", joined)
            self.assertIn("--profile-min-trade-count 4", joined)
            self.assertIn("--allow-excessive", joined)

    def _write_fixture_project(self, root: Path) -> Path:
        config_path = root / "configs" / "themeflow.json"
        reports_root = root / "reports"
        market_root = root / "market"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            json.dumps({
                "project_root": str(root),
                "reports_root": str(reports_root),
                "market_root": str(market_root),
                "benchmark": {"candidates": ["000001"], "min_rows": 2},
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        self._write_market_bars(
            market_root,
            {
                "000001": [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111],
                "600001": [10, 11, 12, 12.5, 13, 14, 15, 15.5, 16, 16.5, 17, 18],
                "600002": [20, 21, 22, 22.2, 22.5, 23, 24, 24.5, 25, 25.5, 26, 26.5],
                "600003": [30, 29.8, 29.4, 29.0, 28.5, 28.0, 27.8, 27.6, 27.5, 27.3, 27.0, 26.8],
                "600004": [40, 40.5, 41, 42, 42.5, 43, 43.2, 43.5, 44, 44.2, 44.5, 45],
            },
        )
        daily = reports_root / "daily" / "2026-06-10"
        daily.mkdir(parents=True)
        (daily / "signals.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in self.sample_signals()),
            encoding="utf-8",
        )
        return config_path

    @staticmethod
    def _mark_second_wave_recommendation_quality_fixture(recommendation_path: Path) -> None:
        recommendation = json.loads(recommendation_path.read_text(encoding="utf-8"))

        def mark(item: dict) -> None:
            metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
            metrics.update({
                "resurrection_recall": max(float(metrics.get("resurrection_recall") or 0.0), 0.2),
                "sample_count": max(int(float(metrics.get("sample_count") or 0)), 120),
                "trade_count": max(int(float(metrics.get("trade_count") or item.get("trade_count") or 0)), 12),
            })
            item["metrics"] = metrics
            item["resurrection_recall"] = metrics["resurrection_recall"]
            item["sample_count"] = metrics["sample_count"]
            item["risk_flags"] = []
            item["can_apply"] = True

        profiles = recommendation.get("profiles") if isinstance(recommendation.get("profiles"), dict) else {}
        for profile in profiles.values():
            if isinstance(profile, dict):
                mark(profile)
        rows = recommendation.get("top_candidates") if isinstance(recommendation.get("top_candidates"), list) else []
        for row in rows:
            if isinstance(row, dict):
                mark(row)
        recommendation_path.write_text(json.dumps(recommendation, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _write_market_bars(market_root: Path, closes_by_code: dict[str, list[float]], month: str = "2026-06", start_day: int = 10) -> None:
        (market_root / "d").mkdir(parents=True, exist_ok=True)
        for code, closes in closes_by_code.items():
            rows = ["datetime,open,close,high,low,vol,amount"]
            for index, close in enumerate(closes):
                day = start_day + index
                rows.append(f"{month}-{day:02d} 15:00,{close},{close},{close},{close},100,1000")
            (market_root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

    @staticmethod
    def _optimizer_sample(
        signal_id: str,
        theme_id: str,
        theme_name: str,
        dormancy_days: int,
        event_breadth: float,
        leader_excess: float,
        sector_excess: float,
    ) -> dict:
        return {
            "signal_id": signal_id,
            "theme_id": theme_id,
            "theme_name": theme_name,
            "triggered_at": "2026-06-10T10:00:00+08:00",
            "entry_date": "2026-06-10",
            "horizon": "T+3",
            "horizon_days": 3,
            "data_status": "complete",
            "sample_scope": "dormant_candidate",
            "dormancy_days": dormancy_days,
            "event_reaction": 0.08,
            "event_breadth": event_breadth,
            "event_confirmed_count": 2,
            "pre_runup": 0.02,
            "chip_cooling": 0.70,
            "effective_score": 0.80,
            "historical_hit_rate": 0.70,
            "history_sample_size": 3,
            "attention_release": True,
            "blocked": False,
            "theme_rank": 3,
            "capital_share": 0.10,
            "second_wave_score": 0.75,
            "leader_pool": ["600001"],
            "sector_equal_pool": ["600001", "600002"],
            "excess_return_leader": leader_excess,
            "excess_return_sector": sector_excess,
            "max_drawdown": -0.02,
            "hit": True,
        }


if __name__ == "__main__":
    unittest.main()
