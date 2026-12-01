import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.backfill.local import backfill_local_signals


def _write_bar(path: Path, closes: list[float]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, close in enumerate(closes, start=1):
        rows.append(f"2026-04-{9 + index:02d} 15:00,{close},{close},{close},{close},100,1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class LocalBackfillTests(unittest.TestCase):
    def test_backfill_local_signals_writes_memory_outcomes_and_effectiveness_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            market = root / "market"
            memory = root / "memory"
            signals.mkdir()
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,000636,concept\nMLCC,300408,concept\n",
                encoding="utf-8",
            )
            _write_bar(market / "d" / "000905.csv", [100, 101, 101, 101, 101, 101])
            _write_bar(market / "d" / "000636.csv", [10, 11, 12, 12, 12, 12])
            _write_bar(market / "d" / "300408.csv", [20, 20, 21, 22, 22, 22])
            (signals / "2026-04-10.json").write_text(
                json.dumps(
                    [
                        {
                            "id": "sig_mlcc_1",
                            "date": "2026-04-10 09:30:00",
                            "summary_cn": "MLCC 厂商涨价，产业链关注度提升",
                            "signal_type": "price_up",
                            "signal_direction": "bullish",
                            "concepts": ["MLCC"],
                            "industries": ["电子元件"],
                            "keywords": ["MLCC", "涨价"],
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            summary = backfill_local_signals(
                signals_root=signals,
                market_root=market,
                memory_root=memory,
                start="2026-04-10",
                end="2026-04-10",
                benchmark_code="000905",
                horizons=[1, 3],
            )

            self.assertEqual(summary["events_count"], 1)
            self.assertGreaterEqual(summary["storylines_count"], 1)
            self.assertEqual(summary["outcomes_count"], 2)
            ledger = (memory / "theme_memory.jsonl").read_text(encoding="utf-8")
            self.assertIn("sig_mlcc_1", ledger)
            self.assertIn('"record_type": "outcome"', ledger)
            effectiveness = [json.loads(line) for line in (memory / "effectiveness_history.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual({row["horizon"] for row in effectiveness}, {"T+1", "T+3"})
            self.assertTrue(any(row["excess_return_sector"] > 0 for row in effectiveness))

    def test_cli_backfill_local_memory_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            market = root / "market"
            memory = root / "memory"
            output = root / "report.json"
            signals.mkdir()
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\nMLCC,000636,concept\n", encoding="utf-8")
            _write_bar(market / "d" / "000905.csv", [100, 100, 100])
            _write_bar(market / "d" / "000636.csv", [10, 11, 12])
            (signals / "2026-04-10.json").write_text(
                json.dumps(
                    [{
                        "id": "sig_mlcc_cli",
                        "date": "2026-04-10 09:30:00",
                        "summary_cn": "MLCC 涨价",
                        "signal_type": "price_up",
                        "signal_direction": "bullish",
                        "concepts": ["MLCC"],
                        "keywords": ["MLCC", "涨价"],
                    }],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            code = main([
                "backfill-local-memory",
                "--signals-root",
                str(signals),
                "--market-root",
                str(market),
                "--memory-root",
                str(memory),
                "--start",
                "2026-04-10",
                "--end",
                "2026-04-10",
                "--benchmark-code",
                "000905",
                "--horizons",
                "1",
                "--output",
                str(output),
            ])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["outcomes_count"], 1)

    def test_backfill_local_is_idempotent_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            market = root / "market"
            memory = root / "memory"
            signals.mkdir()
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\nMLCC,000636,concept\n", encoding="utf-8")
            _write_bar(market / "d" / "000905.csv", [100, 100, 100])
            _write_bar(market / "d" / "000636.csv", [10, 11, 12])
            (signals / "2026-04-10.json").write_text(
                json.dumps(
                    [{
                        "id": "sig_mlcc_repeat",
                        "date": "2026-04-10 09:30:00",
                        "summary_cn": "MLCC 涨价",
                        "signal_type": "price_up",
                        "signal_direction": "bullish",
                        "concepts": ["MLCC"],
                        "keywords": ["MLCC", "涨价"],
                    }],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            backfill_local_signals(signals, market, memory, "2026-04-10", "2026-04-10", horizons=[1])
            first_count = len((memory / "theme_memory.jsonl").read_text(encoding="utf-8").splitlines())
            backfill_local_signals(signals, market, memory, "2026-04-10", "2026-04-10", horizons=[1])
            second_count = len((memory / "theme_memory.jsonl").read_text(encoding="utf-8").splitlines())

            self.assertEqual(second_count, first_count)


if __name__ == "__main__":
    unittest.main()
