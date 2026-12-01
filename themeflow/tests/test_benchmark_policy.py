import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.system.doctor import run_doctor


def _write_bar_dates(path: Path, dates_and_closes: list[tuple[str, float]]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for day, close in dates_and_closes:
        rows.append(f"{day} 15:00,{close},{close},{close},{close},100,1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class BenchmarkPolicyTests(unittest.TestCase):
    def test_benchmark_policy_selects_first_valid_fallback(self):
        from themeflow.market.benchmark import resolve_benchmark_status

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-02-01", 100),
                ("2026-02-02", 99),
            ])
            _write_bar_dates(root / "d" / "000905.csv", [
                ("2026-06-12", 100),
                ("2026-06-15", 101),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-12", 10),
                ("2026-06-15", 11),
            ])

            status = resolve_benchmark_status(root, ["000001", "000905"])

            self.assertTrue(status["ok"])
            self.assertEqual(status["code"], "000905")
            self.assertEqual(status["selected_from"], "fallback")
            self.assertFalse(status["candidate_statuses"][0]["ok"])
            self.assertIn("stale", status["candidate_statuses"][0]["reasons"])

    def test_benchmark_policy_ignores_corrupted_future_dates_when_resolving_latest(self):
        from themeflow.market.benchmark import resolve_benchmark_status

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            _write_bar_dates(root / "d" / "000905.csv", [
                ("2026-06-12", 100),
                ("2026-06-15", 101),
                ("2037-05-04", 1),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-12", 10),
                ("2026-06-15", 11),
            ])

            status = resolve_benchmark_status(root, ["000905"])

            self.assertTrue(status["ok"])
            self.assertEqual("2026-06-15", status["latest_daily_date"])
            self.assertEqual("2026-06-15", status["expected_latest_date"])
            self.assertEqual(1, status["invalid_date_rows"])

    def test_cli_evaluate_uses_configured_benchmark_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\nMLCC,600001,concept\n", encoding="utf-8")
            _write_bar_dates(root / "d" / "000001.csv", [
                ("2026-02-01", 100),
                ("2026-02-02", 50),
            ])
            _write_bar_dates(root / "d" / "000905.csv", [
                ("2026-06-12", 100),
                ("2026-06-15", 100),
            ])
            _write_bar_dates(root / "d" / "600001.csv", [
                ("2026-06-12", 10),
                ("2026-06-15", 12),
            ])
            summary = tmp_path / "summary.json"
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "theme_mlcc", "name": "MLCC", "state": "seedling", "catalyst_count": 3, "concepts": ["MLCC"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            config = tmp_path / "themeflow.json"
            config.write_text(
                json.dumps({"market_root": str(root), "benchmark": {"candidates": ["000001", "000905"]}}, ensure_ascii=False),
                encoding="utf-8",
            )
            output = tmp_path / "eval.json"

            code = main([
                "evaluate",
                "--phase",
                "pre_market",
                "--config",
                str(config),
                "--input-summary",
                str(summary),
                "--output",
                str(output),
            ])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["benchmark_status"]["code"], "000905")
            self.assertTrue(payload["benchmark_status"]["ok"])
            self.assertEqual(payload["signals"][0]["leader_pool"], ["600001"])

    def test_doctor_fails_when_all_benchmark_candidates_are_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            market = tmp_path / "market"
            info = tmp_path / "info"
            (market / "d").mkdir(parents=True)
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\n", encoding="utf-8")
            (info / "signals").mkdir(parents=True)
            _write_bar_dates(market / "d" / "000001.csv", [
                ("2026-02-01", 100),
                ("2026-02-02", 99),
            ])
            _write_bar_dates(market / "d" / "600001.csv", [
                ("2026-06-12", 10),
                ("2026-06-15", 11),
            ])
            config = tmp_path / "themeflow.json"
            config.write_text(
                json.dumps({"market_root": str(market), "info_root": str(info), "reports_root": str(tmp_path / "reports"), "benchmark": {"candidates": ["000001"]}}, ensure_ascii=False),
                encoding="utf-8",
            )

            report = run_doctor(config)

            self.assertFalse(report["ok"])
            self.assertFalse(report["benchmark"]["ok"])
            self.assertEqual(report["benchmark"]["code"], "000001")
            self.assertIn("stale", report["benchmark"]["reasons"])

    def test_default_benchmark_and_config_prioritize_real_index_399300(self):
        from themeflow.market.benchmark import DEFAULT_BENCHMARK_CANDIDATES

        self.assertEqual(DEFAULT_BENCHMARK_CANDIDATES[0], "399300")
        config_path = Path(__file__).resolve().parents[1] / "configs" / "themeflow.json"
        cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
        candidates = cfg["benchmark"]["candidates"]
        self.assertGreaterEqual(len(candidates), 1)
        self.assertEqual(candidates[0], "399300")
        self.assertNotIn("000001", candidates)
        self.assertNotIn("000905", candidates)

    def test_cli_capital_snapshot_includes_configured_benchmark_codes(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            config = tmp_path / "themeflow.json"
            summary = tmp_path / "summary.json"
            output = tmp_path / "quotes.json"
            config.write_text(
                json.dumps({"benchmark": {"candidates": ["399300", "399001"]}}, ensure_ascii=False),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "t1", "name": "AI", "leader_pool": ["600001"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            captured_codes = []

            class FakeLive:
                provider = "fake"

                def __init__(self, provider="pytdx"):
                    self.provider = provider

                def realtime_quote(self, codes):
                    captured_codes.extend(codes)
                    return [{"code": code, "available": True, "price": 100.0} for code in codes]

            with patch("themeflow.cli.TdxLive", FakeLive):
                code = main([
                    "capital-snapshot",
                    "--config",
                    str(config),
                    "--input-summary",
                    str(summary),
                    "--output",
                    str(output),
                ])

            self.assertEqual(code, 0)
            self.assertEqual(captured_codes, ["399300", "399001", "600001"])
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["codes"], ["399300", "399001", "600001"])


if __name__ == "__main__":
    unittest.main()
