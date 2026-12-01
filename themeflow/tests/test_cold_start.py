import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from themeflow.cli import main
from themeflow.ingest.cold_start import cold_start_from_signals


class ColdStartTests(unittest.TestCase):
    def test_cold_start_groups_repeated_price_catalysts_into_one_theme(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals"
            signals.mkdir()
            rows = [
                {
                    "date": "2026-04-11 10:00:00",
                    "source": "test",
                    "id": "a",
                    "industries": ["元器件"],
                    "concepts": ["MLCC概念"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "summary_cn": "MLCC 涨价",
                    "keywords": ["MLCC", "涨价"],
                },
                {
                    "date": "2026-04-12 10:00:00",
                    "source": "test",
                    "id": "b",
                    "industries": ["元器件"],
                    "concepts": ["MLCC概念"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "summary_cn": "MLCC 提价",
                    "keywords": ["MLCC", "提价"],
                },
            ]
            (signals / "2026-04-11.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            summary = cold_start_from_signals(signals)
            self.assertEqual(summary["events_count"], 2)
            self.assertEqual(summary["themes_count"], 1)
            self.assertEqual(summary["themes"][0]["catalyst_count"], 2)

    def test_cli_cold_start_writes_summary_without_printing_large_storylines(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals"
            signals.mkdir()
            (signals / "2026-04-11.json").write_text(json.dumps([{"id": "a", "concepts": ["人形机器"], "keywords": ["机器人"]}], ensure_ascii=False), encoding="utf-8")
            out = Path(tmp) / "cold_start.json"
            stdout = StringIO()

            with redirect_stdout(stdout):
                code = main(["cold-start", "--signals-root", str(signals), "--output", str(out)])

            self.assertEqual(code, 0)
            printed = json.loads(stdout.getvalue())
            self.assertEqual(printed["storylines_count"], 1)
            self.assertNotIn("storylines", printed)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["events_count"], 1)
            self.assertEqual(payload["themes_count"], 1)


if __name__ == "__main__":
    unittest.main()
