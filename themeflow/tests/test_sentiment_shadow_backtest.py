import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from themeflow.schemas import LimitUpStructure
from themeflow.cli import main
from themeflow.second_wave.data_health import audit_shadow_data_readiness
from themeflow.market.limit_structure import LimitStructureReader
from themeflow.second_wave.optimizer import optimize_second_wave_parameters
from themeflow.second_wave.sentiment_shadow import (
    SentimentShadowParameterSpace,
    _filter_non_trading_source_signals,
    attach_sentiment_features,
    build_sentiment_feature_index,
    optimize_sentiment_shadow_parameters,
    select_sentiment_shadow_rows,
)


class SentimentShadowBacktestTests(unittest.TestCase):
    def test_sentiment_features_are_precomputed_once_and_joined_to_samples(self):
        structures = [
            self.structure("2026-06-08", ["600001"], board_heights={"600001": 1}),
            self.structure("2026-06-09", ["600001", "600002"], board_heights={"600001": 2, "600002": 1}),
            self.structure("2026-06-10", ["600001", "600003", "600004"], board_heights={"600001": 3, "600003": 1, "600004": 1}),
        ]

        feature_index = build_sentiment_feature_index(structures, lookbacks=(2,))
        rows = attach_sentiment_features([self.sample("matched", "2026-06-10T10:00:00+08:00")], feature_index)

        self.assertEqual("2026-06-10", rows[0]["entry_sentiment_date"])
        self.assertEqual("partial", rows[0]["entry_sentiment_quality"])
        self.assertEqual(1, rows[0]["entry_theme_limit_ups"])
        self.assertIn("2", rows[0]["entry_sentiment_by_lookback"])
        self.assertGreaterEqual(rows[0]["entry_sentiment_by_lookback"]["2"]["warming_delta"], 0.0)

    def test_shadow_window_relaxes_only_when_sentiment_window_matches(self):
        matching = self.sample("fn_match", "2026-06-10T10:00:00+08:00")
        matching["entry_sentiment_by_lookback"] = {
            "3": {
                "data_quality": "partial",
                "sentiment_percentile": 20.0,
                "warming_delta": 0.08,
                "limit_up_delta": 60,
                "explode_rate": 0.15,
                "board_height": 3,
                "money_effect_delta": 0.02,
            }
        }
        matching["entry_theme_limit_ups"] = 1
        non_matching = {**self.sample("fn_cold_only", "2026-06-11T10:00:00+08:00"), "entry_theme_limit_ups": 1}
        non_matching["entry_sentiment_by_lookback"] = {
            "3": {
                "data_quality": "partial",
                "sentiment_percentile": 20.0,
                "warming_delta": 0.00,
                "limit_up_delta": 60,
                "explode_rate": 0.15,
                "board_height": 3,
                "money_effect_delta": 0.02,
            }
        }
        params = {
            "sentiment_lookback_days": 3,
            "sentiment_percentile_max": 30,
            "warming_delta_min": 0.04,
            "limit_up_delta_min": 20,
            "explode_rate_max": 0.35,
            "board_height_min": 2,
            "money_effect_delta_min": 0.005,
            "sentiment_dormancy_relax_days": 25,
            "sentiment_breadth_relax": 0.20,
            "sentiment_chip_relax": 0.20,
            "sentiment_effective_relax": 0.15,
            "sentiment_second_wave_score_relax": 0.25,
            "require_theme_limit_up": True,
            "min_theme_limit_ups": 1,
            "require_mainline_release": True,
        }

        result = select_sentiment_shadow_rows([matching, non_matching], params)

        self.assertEqual(1, result["selected_count"])
        self.assertEqual("fn_match", result["selected_rows"][0]["signal_id"])
        self.assertEqual(1, result["shadow_rescued_count"])
        self.assertIn("sentiment_window", result["rejected_by"])

    def test_shadow_optimizer_does_not_change_formal_second_wave_optimizer(self):
        formal = optimize_second_wave_parameters(
            [self.sample("formal", "2026-06-10T10:00:00+08:00", strong=True)],
            horizons=(3,),
            optimizer_mode="coarse_to_fine",
            max_workers=1,
            parallel_backend="serial",
        )

        self.assertEqual("second_wave", formal["strategy"])
        self.assertTrue(formal["candidates"])
        formal_param_names = set(formal["candidates"][0]["params"])
        self.assertFalse(any(name.startswith("sentiment_") for name in formal_param_names))
        self.assertNotIn("require_theme_limit_up", formal_param_names)

    def test_shadow_result_marks_profiles_not_applicable(self):
        sample = self.sample("shadow_only", "2026-06-10T10:00:00+08:00", strong=True)
        sample["entry_sentiment_by_lookback"] = {
            "3": {
                "data_quality": "partial",
                "sentiment_percentile": 10.0,
                "warming_delta": 0.10,
                "limit_up_delta": 80,
                "explode_rate": 0.10,
                "board_height": 4,
                "money_effect_delta": 0.03,
            }
        }
        sample["entry_theme_limit_ups"] = 1
        result = optimize_sentiment_shadow_parameters(
            [sample],
            horizons=(3,),
            parameter_space=SentimentShadowParameterSpace.small_for_tests(),
            max_workers=1,
            parallel_backend="serial",
        )

        self.assertEqual("sentiment_shadow", result["strategy"])
        self.assertTrue(result["shadow_only"])
        self.assertFalse(result["profiles"]["best_shadow"]["can_apply"])
        self.assertTrue(result["profiles"]["best_shadow"]["shadow_only"])

    def test_shadow_parallel_execution_reports_backend_workers_and_candidate_rate(self):
        sample = self.sample("parallel", "2026-06-10T10:00:00+08:00", strong=True)
        sample["entry_sentiment_by_lookback"] = {
            "3": {
                "data_quality": "partial",
                "sentiment_percentile": 10.0,
                "warming_delta": 0.10,
                "limit_up_delta": 80,
                "explode_rate": 0.10,
                "board_height": 4,
                "money_effect_delta": 0.03,
            }
        }
        sample["entry_theme_limit_ups"] = 1
        result = optimize_sentiment_shadow_parameters(
            [sample],
            horizons=(3,),
            parameter_space=SentimentShadowParameterSpace.small_for_tests(),
            max_workers=2,
            parallel_backend="thread",
        )

        self.assertEqual("thread", result["execution"]["backend"])
        self.assertEqual(2, result["execution"]["max_workers"])
        self.assertEqual(result["candidate_count"], result["execution"]["candidate_count"])
        self.assertGreater(result["execution"]["candidate_per_second"], 0.0)

    def test_data_readiness_marks_level2_unavailable_without_blocking(self):
        with TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "trade_data"
            market_root = data_root / "market"
            reports_root = Path(tmp) / "reports"
            (market_root / "d").mkdir(parents=True)
            (reports_root / "daily" / "2026-06-10").mkdir(parents=True)

            audit = audit_shadow_data_readiness(
                data_root=data_root,
                market_root=market_root,
                reports_root=reports_root,
                start_date="2026-06-10",
                end_date="2026-06-10",
            )

            unavailable = {item["name"]: item for item in audit["unavailable_data"]}
            self.assertIn("historical_level2_order_book", unavailable)
            self.assertFalse(unavailable["historical_level2_order_book"]["auto_backfillable"])
            self.assertFalse(unavailable["historical_level2_order_book"]["blocks_phase_1_5"])
            self.assertIn("real_limit_pool", audit["auto_backfillable"])

    def test_data_readiness_auto_fill_invokes_enabled_existing_system_commands(self):
        commands = []

        def runner(command, cwd):
            commands.append((command, cwd))
            return {"returncode": 0, "output": "ok"}

        with TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "trade_data"
            market_root = data_root / "market"
            reports_root = Path(tmp) / "reports"
            trade_root = Path(tmp) / "trade"
            (market_root / "d").mkdir(parents=True)
            (reports_root / "daily" / "2026-06-10").mkdir(parents=True)
            (trade_root / "Qeyes").mkdir(parents=True)
            (trade_root / "qtfw").mkdir(parents=True)

            audit = audit_shadow_data_readiness(
                data_root=data_root,
                market_root=market_root,
                reports_root=reports_root,
                trade_root=trade_root,
                start_date="2026-06-10",
                end_date="2026-06-10",
                auto_fill=True,
                python_executable="python",
                command_runner=runner,
            )

            action_names = [item["name"] for item in audit["fill_actions"] if item["status"] == "completed"]
            self.assertIn("daily_market", action_names)
            self.assertIn("real_limit_pool", action_names)
            self.assertTrue(any("main.py" in " ".join(command) for command, _ in commands))
            self.assertTrue(any("qtfw.data.real_sidecar" in " ".join(command) for command, _ in commands))

    def test_cli_sentiment_shadow_data_audit_writes_report(self):
        with TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "trade_data"
            market_root = data_root / "market"
            reports_root = Path(tmp) / "reports"
            output = Path(tmp) / "audit.json"
            (market_root / "d").mkdir(parents=True)
            (reports_root / "daily" / "2026-06-10").mkdir(parents=True)

            code = main(
                [
                    "second-wave-sentiment-data-audit",
                    "--data-root",
                    str(data_root),
                    "--market-root",
                    str(market_root),
                    "--reports-root",
                    str(reports_root),
                    "--start-date",
                    "2026-06-10",
                    "--end-date",
                    "2026-06-10",
                    "--output",
                    str(output),
                ]
            )

            self.assertEqual(0, code)
            payload = __import__("json").loads(output.read_text(encoding="utf-8"))
            self.assertIn("historical_level2_unavailable_non_blocking", payload["warnings"])
            self.assertIn("real_limit_pool", payload["auto_backfillable"])

    def test_limit_structure_prefers_real_limit_pool_sidecar(self):
        with TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "trade_data"
            market_root = data_root / "market"
            sidecar = data_root / "qtfw" / "sidecar" / "real" / "limit_pool"
            sidecar.mkdir(parents=True)
            sidecar.joinpath("20260610.csv").write_text(
                "\n".join(
                    [
                        "序号,代码,名称,涨跌幅,最新价,成交额,流通市值,总市值,换手率,封板资金,首次封板时间,最后封板时间,炸板次数,涨停统计,连板数,所属行业",
                        "1,600001,测试A,10.0,11.0,100000000,1,1,3,50000000,093000,093000,0,2/2,2,测试行业",
                        "2,600002,测试B,10.0,22.0,200000000,1,1,4,1000000,094000,100000,2,1/1,1,测试行业",
                    ]
                ),
                encoding="utf-8",
            )

            structure = LimitStructureReader(market_root, real_sidecar_root=sidecar).read_daily_structure("2026-06-10")

            self.assertEqual(["600001", "600002"], structure.limit_up_codes)
            self.assertEqual(["600001"], structure.sealed_codes)
            self.assertEqual(["600002"], structure.exploded_codes)
            self.assertEqual({"600001": 2, "600002": 1}, structure.board_height_by_code)
            self.assertEqual("complete", structure.data_quality)
            self.assertFalse(structure.is_proxy)

    def test_preflight_and_limit_structure_source_are_reportable_without_full_backtest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / "trade_data"
            market_root = data_root / "market"
            reports_root = root / "reports"
            daily_root = market_root / "d"
            daily_root.mkdir(parents=True)
            self.write_daily(daily_root / "000001.csv", "000001")
            self.write_daily(daily_root / "600001.csv", "600001", limited=True)
            report_day = reports_root / "daily" / "2026-06-10"
            report_day.mkdir(parents=True)
            report_day.joinpath("signals.jsonl").write_text(
                __import__("json").dumps(self.sample("sig1", "2026-06-10T10:00:00+08:00", strong=True), ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            sidecar = data_root / "qtfw" / "sidecar" / "real" / "limit_pool"
            sidecar.mkdir(parents=True)
            sidecar.joinpath("20260610.csv").write_text(
                "\n".join(
                    [
                        "序号,代码,名称,涨跌幅,最新价,成交额,流通市值,总市值,换手率,封板资金,首次封板时间,最后封板时间,炸板次数,涨停统计,连板数,所属行业",
                        "1,600001,测试A,10.0,11.0,100000000,1,1,3,50000000,093000,093000,0,1/1,1,测试行业",
                    ]
                ),
                encoding="utf-8",
            )

            preflight = audit_shadow_data_readiness(
                data_root=data_root,
                market_root=market_root,
                reports_root=reports_root,
                start_date="2026-06-10",
                end_date="2026-06-10",
            )
            structures = LimitStructureReader(market_root, real_sidecar_root=sidecar).read_range("2026-06-10", "2026-06-10")
            proxy_ratio = sum(1 for item in structures if item.is_proxy) / max(1, len(structures))

            self.assertIn("real_limit_pool", preflight)
            self.assertEqual([], preflight["real_limit_pool"]["missing_days"])
            self.assertLess(proxy_ratio, 1.0)

    def test_shadow_filters_non_trading_source_signals(self):
        with TemporaryDirectory() as tmp:
            market_root = Path(tmp) / "market"
            daily_root = market_root / "d"
            daily_root.mkdir(parents=True)
            self.write_daily(daily_root / "600001.csv", "600001")
            signals = [
                {"signal_id": "holiday", "triggered_at": "2026-06-19T09:30:00+08:00"},
                {"signal_id": "trading", "triggered_at": "2026-06-10T09:30:00+08:00"},
            ]

            filtered, audit = _filter_non_trading_source_signals(signals, market_root, "2026-06-10", "2026-06-19")

            self.assertEqual(["trading"], [row["signal_id"] for row in filtered])
            self.assertEqual(1, audit["excluded_count"])
            self.assertEqual({"2026-06-19": 1}, audit["excluded_by_date"])

    def structure(self, date, limit_up_codes, board_heights=None):
        return LimitUpStructure(
            date=date,
            limit_up_codes=list(limit_up_codes),
            board_height_by_code=board_heights or {code: 1 for code in limit_up_codes},
            sealed_codes=list(limit_up_codes),
            exploded_codes=[],
            limit_down_codes=[],
            tradable_count=4000,
            data_quality="partial",
            is_proxy=True,
        )

    def sample(self, signal_id, triggered_at, strong=False):
        return {
            "signal_id": signal_id,
            "theme_id": "theme_test",
            "theme_name": "Test Theme",
            "triggered_at": triggered_at,
            "sample_scope": "resurrection",
            "data_status": "complete",
            "dormancy_days": 60 if strong else 10,
            "dormancy_days_missing": False,
            "event_reaction": 0.08,
            "event_breadth": 0.60 if strong else 0.30,
            "event_confirmed_count": 2,
            "pre_runup": 0.02,
            "chip_cooling": 0.70 if strong else 0.42,
            "effective_score": 0.80 if strong else 0.56,
            "historical_hit_rate": 0.70,
            "history_sample_size": 3,
            "attention_release": True,
            "blocked": False,
            "theme_rank": 5,
            "capital_share": 0.06,
            "second_wave_score": 0.75 if strong else 0.42,
            "leader_pool": ["600001"],
            "sector_equal_pool": ["600001", "600002"],
            "horizon": "T+3",
            "horizon_days": 3,
            "excess_return_leader": 0.10,
            "excess_return_sector": 0.06,
            "max_drawdown": -0.03,
            "entry_date": triggered_at[:10],
            "exit_date": "2026-06-13",
            "hit": True,
        }

    def write_daily(self, path, code, limited=False):
        close = 11.0 if limited else 10.0
        high = 11.0 if limited else 10.2
        path.write_text(
            "\n".join(
                [
                    "datetime,open,close,high,low,vol,amount,pre_close,grow,limited",
                    f"2026-06-10,10,{close},{high},9.8,1000,1000000,10,0.1,{str(limited)}",
                    f"2026-06-11,10,10.5,10.8,9.9,1000,1000000,{close},0.05,False",
                ]
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    unittest.main()
