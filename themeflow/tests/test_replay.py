import json
import tempfile
import unittest
from pathlib import Path

from themeflow.backtest.replay import replay_outcomes_from_market, replay_outcomes_from_returns
from themeflow.cli import main


class ReplayTests(unittest.TestCase):
    def test_replay_outcomes_from_returns_writes_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals.jsonl"
            output = Path(tmp) / "outcomes.jsonl"
            signals.write_text(json.dumps({"signal_id": "s1", "theme_id": "t1", "sector_equal_pool": ["a", "b"], "leader_pool": ["a"]}) + "\n", encoding="utf-8")
            returns = {"a": 0.1, "b": 0.0, "benchmark": 0.02}
            count = replay_outcomes_from_returns(signals, returns, output)
            self.assertEqual(count, 1)
            row = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
            self.assertAlmostEqual(row["sector_equal_return"], 0.05)
            self.assertAlmostEqual(row["leader_equal_return"], 0.1)

    def test_cli_replay_outcomes_from_market_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            for code, closes in {
                "000001": [100, 101, 102],
                "600001": [10, 11, 12],
                "600002": [20, 21, 22],
            }.items():
                rows = ["datetime,open,close,high,low,vol,amount"]
                for index, close in enumerate(closes, start=1):
                    rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,1000")
                (root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signals = Path(tmp) / "signals.jsonl"
            output = Path(tmp) / "outcomes.jsonl"
            signals.write_text(
                json.dumps(
                    {
                        "signal_id": "s1",
                        "theme_id": "t1",
                        "triggered_at": "2026-06-11T10:00:00+08:00",
                        "sector_equal_pool": ["600001", "600002"],
                        "leader_pool": ["600001"],
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            code = main([
                "replay-outcomes",
                "--signals",
                str(signals),
                "--market-root",
                str(root),
                "--output",
                str(output),
                "--benchmark-code",
                "000001",
                "--horizon-days",
                "2",
            ])

            self.assertEqual(code, 0)
            row = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["horizon"], "T+2")
            self.assertAlmostEqual(row["leader_equal_return"], 0.2)
            self.assertAlmostEqual(row["sector_equal_return"], 0.15)
            self.assertAlmostEqual(row["benchmark_return"], 0.02)

    def test_replay_marks_pending_when_future_market_data_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            for code, closes in {"000001": [100], "600001": [10]}.items():
                rows = ["datetime,open,close,high,low,vol,amount"]
                rows.append(f"2026-06-15 15:00,{closes[0]},{closes[0]},{closes[0]},{closes[0]},100,1000")
                (root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signals = Path(tmp) / "signals.jsonl"
            output = Path(tmp) / "outcomes.jsonl"
            signals.write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "t1",
                    "triggered_at": "2026-06-15T10:00:00+08:00",
                    "sector_equal_pool": ["600001"],
                    "leader_pool": ["600001"],
                }) + "\n",
                encoding="utf-8",
            )

            code = main([
                "replay-outcomes",
                "--signals",
                str(signals),
                "--market-root",
                str(root),
                "--output",
                str(output),
                "--benchmark-code",
                "000001",
                "--horizon-days",
                "1",
            ])

            self.assertEqual(code, 0)
            row = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["data_status"], "insufficient_future_data")
            self.assertEqual(row["hit"], False)
            self.assertIn("future market data", row["failure_reason"])

    def test_replay_completes_when_large_pool_has_small_missing_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            for code, closes in {
                "000001": [100, 101, 102],
                "600001": [10, 11, 12],
                "600002": [20, 22, 24],
                "600003": [30, 33, 36],
            }.items():
                rows = ["datetime,open,close,high,low,vol,amount"]
                for index, close in enumerate(closes, start=1):
                    rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,1000")
                (root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signals = Path(tmp) / "signals.jsonl"
            output = Path(tmp) / "outcomes.jsonl"
            signals.write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "t1",
                    "triggered_at": "2026-06-11T10:00:00+08:00",
                    "sector_equal_pool": ["600001", "600002", "600003", "600099"],
                    "leader_pool": ["600001", "600002"],
                }) + "\n",
                encoding="utf-8",
            )

            count = replay_outcomes_from_market(signals, root, output, benchmark_code="000001", horizon_days=2)

            self.assertEqual(count, 1)
            row = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual("complete", row["data_status"])
            self.assertAlmostEqual(0.75, row["sector_coverage"])
            self.assertAlmostEqual(1.0, row["leader_coverage"])
            self.assertIn("partial_pool_coverage", row["failure_reason"])
            self.assertAlmostEqual(0.2, row["leader_equal_return"])
            self.assertAlmostEqual(0.2, row["sector_equal_return"])

    def test_replay_reuses_shared_inmemory_bars_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            for code, closes in {"000001": [100, 101, 102], "600001": [10, 11, 12]}.items():
                rows = ["datetime,open,close,high,low,vol,amount"]
                for index, close in enumerate(closes, start=1):
                    rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,1000")
                (root / "d" / f"{code}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            signals = [
                {
                    "signal_id": "s1",
                    "theme_id": "t1",
                    "triggered_at": "2026-06-11T10:00:00+08:00",
                    "sector_equal_pool": ["600001"],
                    "leader_pool": ["600001"],
                }
            ]
            cache: dict[str, list[dict]] = {}

            first = Path(tmp) / "outcomes_T1.jsonl"
            second = Path(tmp) / "outcomes_T2.jsonl"
            replay_outcomes_from_market("", root, first, benchmark_code="000001", horizon_days=1, signals=signals, bars_cache=cache)
            replay_outcomes_from_market("", root, second, benchmark_code="000001", horizon_days=2, signals=signals, bars_cache=cache)

            self.assertEqual({"000001", "600001"}, set(cache))
            self.assertIs(cache["600001"], cache["600001"])
            row = json.loads(first.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["horizon"], "T+1")


if __name__ == "__main__":
    unittest.main()
