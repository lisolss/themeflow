import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from themeflow.human.news_sources import local_news_evidence_for_signal


class HumanLocalNewsSourceTests(unittest.TestCase):
    def test_matches_telegram_json_with_theme_synonyms(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_dir = Path(tmp)
            (source_dir / "Financial_Express.json").write_text(
                json.dumps(
                    [
                        {
                            "id": 1,
                            "date": "2026-07-05 09:30:00",
                            "text": "**COMEX黄金刷新阶段高点**\n受避险需求推动，金价继续上涨，黄金股关注度升温。",
                        },
                        {
                            "id": 2,
                            "date": "2026-07-05 09:31:00",
                            "text": "无关体育新闻。",
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            evidence = local_news_evidence_for_signal(
                {"theme_name": "黄金", "display_name": "黄金 / 贵金属"},
                [source_dir],
                now=datetime(2026, 7, 5, 10, 0, tzinfo=timezone.utc),
                lookback_hours=48,
            )

            self.assertEqual("ok", evidence["status"])
            self.assertEqual(1, len(evidence["items"]))
            self.assertEqual("tg:Financial_Express", evidence["items"][0]["source"])
            self.assertIn("金价", evidence["items"][0]["matched_terms"])
            self.assertIn("COMEX黄金刷新阶段高点", evidence["items"][0]["title"])

    def test_no_recent_match_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_dir = Path(tmp)
            (source_dir / "Financial_Express.json").write_text(
                json.dumps([{"id": 1, "date": "2026-07-01 09:30:00", "text": "黄金上涨"}], ensure_ascii=False),
                encoding="utf-8",
            )

            evidence = local_news_evidence_for_signal(
                {"theme_name": "黄金"},
                [source_dir],
                now=datetime(2026, 7, 5, 10, 0, tzinfo=timezone.utc),
                lookback_hours=24,
            )

            self.assertEqual("no_recent_local_match", evidence["status"])
            self.assertEqual([], evidence["items"])


if __name__ == "__main__":
    unittest.main()
