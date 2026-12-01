import json
import tempfile
import unittest
from pathlib import Path

from themeflow.backfill.candidates import extract_theme_candidates


class BackfillCandidateTests(unittest.TestCase):
    def test_extract_theme_candidates_dedupes_aliases_and_counts_waves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            messages = root / "messages.json"
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,000636,concept\n人形机器人,300024,concept\n电子元件,000636,industry\n",
                encoding="utf-8",
            )
            messages.write_text(
                json.dumps(
                    [
                        {"id": 1, "date": "2026-02-01 09:00:00", "text": "MLCC 涨价，需求增加"},
                        {"id": 2, "date": "2026-02-01 09:05:00", "text": "MLCC 涨价，需求增加"},
                        {"id": 3, "date": "2026-02-10 10:00:00", "text": "被动元件厂商再次提价，MLCC 供给偏紧"},
                        {"id": 4, "date": "2026-02-12 11:00:00", "text": "物理AI带动人形机器人订单增长"},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            report = extract_theme_candidates(
                message_paths=[messages],
                signals_root=None,
                market_root=market,
                start="2026-02-01",
                end="2026-02-28",
                top_n=20,
            )

            by_name = {item["name"]: item for item in report["candidates"]}
            self.assertEqual(report["summary"]["raw_items_count"], 4)
            self.assertEqual(report["summary"]["deduped_items_count"], 3)
            self.assertIn("MLCC", by_name)
            self.assertEqual(by_name["MLCC"]["evidence_count"], 2)
            self.assertEqual(by_name["MLCC"]["driver_hits"]["涨价"], 1)
            self.assertEqual(by_name["MLCC"]["driver_hits"]["提价"], 1)
            self.assertEqual(by_name["MLCC"]["wave_count"], 2)
            self.assertIn("人形机器人", by_name)
            self.assertEqual(by_name["人形机器人"]["driver_hits"]["订单"], 1)


if __name__ == "__main__":
    unittest.main()
