import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from themeflow.evaluator.pipeline import EvaluationPipeline
from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.market.capital_snapshot import write_capital_snapshot


def _write_bar(path: Path, closes: list[float], amounts: list[float] | None = None) -> None:
    amounts = amounts or [1000.0 for _ in closes]
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, close in enumerate(closes, start=1):
        rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,{amounts[index - 1]}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class RealtimeCapitalTests(unittest.TestCase):
    def test_intraday_capital_confirmation_can_promote_seedling_without_daily_rs(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp) / "market"
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(market / "d" / "000001.csv", [100, 100, 100, 100], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600001.csv", [10, 10, 10, 10], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600002.csv", [20, 20, 20, 20], [1000, 1000, 1000, 1000])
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
            quotes = [
                {"code": "600001", "available": True, "price": 10.7, "last_close": 10.0, "open": 10.1, "high": 10.8, "low": 10.0, "amount": 5000},
                {"code": "600002", "available": True, "price": 21.0, "last_close": 20.0, "open": 20.1, "high": 21.1, "low": 20.0, "amount": 3200},
            ]

            themes, evidence_by_theme = themes_and_evidence_from_summary(
                summary,
                market_root=market,
                benchmark_code="000001",
                intraday_quotes=quotes,
            )
            evidence_types = {item.evidence_type for item in evidence_by_theme["theme_mlcc"]}
            result = EvaluationPipeline().evaluate(themes, evidence_by_theme, {"blocked_themes": [], "released_themes": ["MLCC"]})

            self.assertIn("intraday_capital", evidence_types)
            self.assertTrue({"leader", "relative_strength", "breadth"}.issubset(evidence_types))
            self.assertEqual(result.signals[0].signal_type, "BUY")
            self.assertGreater(result.signals[0].ranking_features["capital_intensity"], 0.0)

    def test_write_capital_snapshot_uses_live_adapter_and_persists_quotes(self):
        class FakeLive:
            def realtime_quote(self, codes):
                return [
                    {"code": code, "available": True, "price": 10.0 + index, "amount": 1000 + index}
                    for index, code in enumerate(codes)
                ]

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "quotes.json"

            summary = write_capital_snapshot(["600001", "600002"], output, live=FakeLive())

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(summary["codes_count"], 2)
            self.assertEqual(summary["available_count"], 2)
            self.assertEqual([row["code"] for row in payload["quotes"]], ["600001", "600002"])

    def test_write_capital_snapshot_batches_large_code_lists(self):
        class FakeLive:
            def __init__(self):
                self.calls = []

            def realtime_quote(self, codes):
                self.calls.append(list(codes))
                return [{"code": code, "available": True, "price": 10.0} for code in codes]

        with tempfile.TemporaryDirectory() as tmp:
            live = FakeLive()
            output = Path(tmp) / "quotes.json"

            summary = write_capital_snapshot(["600001", "600002", "600003", "600004", "600005"], output, live=live, batch_size=2)

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(live.calls, [["600001", "600002"], ["600003", "600004"], ["600005"]])
            self.assertEqual(summary["quotes_count"], 5)
            self.assertEqual(len(payload["quotes"]), 5)

    def test_write_capital_snapshot_defaults_to_safe_tdx_quote_batch_size(self):
        class FakeLive:
            def __init__(self):
                self.calls = []

            def realtime_quote(self, codes):
                self.calls.append(list(codes))
                return [{"code": code, "available": True, "price": 10.0} for code in codes]

        with tempfile.TemporaryDirectory() as tmp:
            live = FakeLive()
            output = Path(tmp) / "quotes.json"
            codes = [f"{index:06d}" for index in range(1, 206)]

            summary = write_capital_snapshot(codes, output, live=live)

            self.assertEqual([len(call) for call in live.calls], [80, 80, 45])
            self.assertEqual(summary["batch_size"], 80)

    def test_write_capital_snapshot_can_fetch_batches_concurrently_and_preserve_order(self):
        class FakeLive:
            def __init__(self):
                self.active = 0
                self.max_active = 0
                self.lock = threading.Lock()

            def realtime_quote(self, codes):
                with self.lock:
                    self.active += 1
                    self.max_active = max(self.max_active, self.active)
                try:
                    time.sleep(0.03)
                    return [{"code": code, "available": True, "price": float(code)} for code in codes]
                finally:
                    with self.lock:
                        self.active -= 1

        with tempfile.TemporaryDirectory() as tmp:
            live = FakeLive()
            output = Path(tmp) / "quotes.json"
            codes = [f"{index:06d}" for index in range(1, 13)]

            summary = write_capital_snapshot(codes, output, live=live, batch_size=2, max_workers=4)

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertGreaterEqual(live.max_active, 2)
            self.assertEqual([row["code"] for row in payload["quotes"]], codes)
            self.assertEqual(payload["quote_config"]["batch_size"], 2)
            self.assertEqual(payload["quote_config"]["max_workers"], 4)
            self.assertEqual(summary["max_workers"], 4)

    def test_write_capital_snapshot_normalizes_short_numeric_codes(self):
        class FakeLive:
            def realtime_quote(self, codes):
                return [{"code": code, "available": True} for code in codes]

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "quotes.json"

            write_capital_snapshot(["63", "2212"], output, live=FakeLive())

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["codes"], ["000063", "002212"])


if __name__ == "__main__":
    unittest.main()
