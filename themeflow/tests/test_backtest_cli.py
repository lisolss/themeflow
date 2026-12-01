import json
import tempfile
import unittest
from pathlib import Path

from themeflow.backtest.metrics import summarize_outcomes
from themeflow.cli import main
from themeflow.schemas import Outcome


class BacktestCliTests(unittest.TestCase):
    def test_summarize_outcomes_calculates_both_sector_and_leader_metrics(self):
        outcomes = [
            Outcome("o1", "s1", "t1", "T+5", 0.05, 0.10, 0.01, 0.04, 0.09, hit=True),
            Outcome("o2", "s2", "t2", "T+5", -0.02, 0.03, 0.00, -0.02, 0.03, hit=True),
        ]
        summary = summarize_outcomes(outcomes)
        self.assertAlmostEqual(summary["avg_sector_equal_return"], 0.015)
        self.assertAlmostEqual(summary["avg_leader_equal_return"], 0.065)
        self.assertEqual(summary["hit_rate"], 1.0)

    def test_cli_evaluate_writes_dry_run_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "eval.json"
            code = main(["evaluate", "--output", str(out), "--phase", "pre_market"])
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["phase"], "pre_market")
            self.assertEqual(payload["status"], "dry_run")

    def test_cli_backtest_summarizes_outcomes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "outcomes.jsonl"
            out = Path(tmp) / "summary.json"
            inp.write_text(
                json.dumps({"sector_equal_return": 0.05, "leader_equal_return": 0.1, "benchmark_return": 0.01, "excess_return_sector": 0.04, "excess_return_leader": 0.09, "hit": True}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            code = main(["backtest", "--outcomes", str(inp), "--output", str(out)])
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertAlmostEqual(payload["avg_leader_equal_return"], 0.1)

    def test_summarize_outcomes_ignores_pending_rows(self):
        outcomes = [
            {"data_status": "insufficient_future_data", "sector_equal_return": 0.0, "leader_equal_return": 0.0, "benchmark_return": 0.0, "excess_return_sector": 0.0, "excess_return_leader": 0.0, "hit": False},
            {"data_status": "complete", "sector_equal_return": 0.02, "leader_equal_return": 0.05, "benchmark_return": 0.01, "excess_return_sector": 0.01, "excess_return_leader": 0.04, "hit": True},
        ]

        summary = summarize_outcomes(outcomes)

        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["skipped_incomplete"], 1)
        self.assertAlmostEqual(summary["avg_leader_equal_return"], 0.05)


if __name__ == "__main__":
    unittest.main()
