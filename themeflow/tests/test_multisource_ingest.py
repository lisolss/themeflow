import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.ingest.messages import load_messages_from_path, message_to_event
from themeflow.ingest.full_import import cold_start_all
from themeflow.market.sector_map import SectorMap


class MultiSourceIngestTests(unittest.TestCase):
    def test_load_messages_normalizes_raw_rss_and_telegram_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw.json"
            rss = root / "rss.json"
            telegram = root / "telegram.json"
            raw.write_text(json.dumps([{"id": "r1", "date": "2026-04-10 09:00:00", "source": "rss:test", "title": "AI order", "text": "AI server order grows", "link": "https://x"}]), encoding="utf-8")
            rss.write_text(json.dumps([{"id": "rss1", "date": "2026-04-11 09:00:00", "title": "Robot demand", "text": "Robot demand expands", "source": "36kr"}]), encoding="utf-8")
            telegram.write_text(json.dumps([{"id": 100, "date": "2026-04-12 09:00:00", "text": "**Gold price rises**\nGold price hits high"}]), encoding="utf-8")

            raw_msg = load_messages_from_path(raw, default_source="raw")[0]
            rss_msg = load_messages_from_path(rss, default_source="rss")[0]
            telegram_msg = load_messages_from_path(telegram, default_source="telegram")[0]

            self.assertEqual(raw_msg.source, "rss:test")
            self.assertEqual(rss_msg.source, "36kr")
            self.assertEqual(telegram_msg.source, "telegram")
            self.assertIn("Gold price", telegram_msg.text)
            self.assertTrue(raw_msg.text_hash)

    def test_message_to_event_maps_sector_names_from_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp) / "market"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nrobotics,300001,concept\nmachinery,300001,industry\n",
                encoding="utf-8",
            )
            msg = load_messages_from_path(
                _write_json(Path(tmp) / "raw.json", [{"id": "m1", "date": "2026-06-01 10:00:00", "title": "robotics order", "text": "robotics order accelerates"}]),
                default_source="raw",
            )[0]

            event = message_to_event(msg, SectorMap.from_market_root(market))

            self.assertEqual(event["event_id"], msg.message_id)
            self.assertEqual(event["affected_concepts"], ["robotics"])
            self.assertEqual(event["affected_industries"], ["machinery"])
            self.assertEqual(event["direction_hint"], "bullish")

    def test_cold_start_all_includes_signals_raw_rss_and_telegram_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\nrobotics,300001,concept\n", encoding="utf-8")
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(signals / "2026-06-01.json", [{"id": "s1", "date": "2026-06-01 09:30:00", "concepts": ["robotics"], "keywords": ["robotics", "order"], "signal_direction": "bullish"}])
            _write_json(raw / "2026-06-01.json", [{"id": "r1", "date": "2026-06-01 10:00:00", "title": "robotics order", "text": "robotics order grows"}])
            _write_json(rss / "robotics.json", [{"id": "rss1", "date": "2026-06-01 11:00:00", "title": "robotics demand", "text": "robotics demand grows", "source": "rss:test"}])
            _write_json(telegram, [{"id": 1, "date": "2026-06-01 12:00:00", "text": "robotics order accelerates"}])

            summary = cold_start_all(signals, raw, telegram, rss, market)

            self.assertEqual(summary["signals_events_count"], 1)
            self.assertEqual(summary["messages_count"], 3)
            self.assertEqual(summary["message_events_count"], 3)
            self.assertGreaterEqual(summary["events_count"], 4)
            self.assertGreaterEqual(summary["actionable_storylines_count"], 1)

    def test_cold_start_all_dedupes_cross_source_messages_before_event_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\nrobotics,300001,concept\n", encoding="utf-8")
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(raw / "2026-06-01.json", [{"id": "r1", "date": "2026-06-01 10:00:00", "title": "robotics order", "text": "robotics order grows"}])
            _write_json(rss / "robotics.json", [{"id": "rss1", "date": "2026-06-01 10:01:00", "title": "robotics order", "text": "robotics order grows", "source": "rss:test"}])
            _write_json(telegram, [{"id": 1, "date": "2026-06-01 10:02:00", "text": "robotics order grows"}])

            summary = cold_start_all(signals, raw, telegram, rss, market)

            self.assertEqual(summary["raw_messages_count"], 3)
            self.assertEqual(summary["messages_count"], 1)
            self.assertEqual(summary["duplicate_messages_dropped"], 2)
            self.assertEqual(summary["message_events_count"], 1)
            self.assertEqual(summary["message_source_confirmations"], 3)
            self.assertEqual(summary["storylines"][0]["events_count"], 1)

    def test_cli_cold_start_all_writes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("c_name,code,type\nrobotics,300001,concept\n", encoding="utf-8")
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(signals / "2026-06-01.json", [{"id": "s1", "concepts": ["robotics"], "keywords": ["robotics"], "signal_direction": "bullish"}])
            _write_json(raw / "2026-06-01.json", [])
            _write_json(rss / "robotics.json", [])
            _write_json(telegram, [])
            output = root / "summary.json"

            code = main([
                "cold-start-all",
                "--signals-root",
                str(signals),
                "--raw-root",
                str(raw),
                "--telegram-path",
                str(telegram),
                "--rss-root",
                str(rss),
                "--market-root",
                str(market),
                "--output",
                str(output),
            ])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["signals_events_count"], 1)


def _write_json(path: Path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    unittest.main()
