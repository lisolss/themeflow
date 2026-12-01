import json
import tempfile
import unittest
from pathlib import Path

from themeflow.ingest.data_quality import audit_signal_files
from themeflow.ingest.signals_importer import load_signal_file, signal_to_event


class IngestTests(unittest.TestCase):
    def test_audit_detects_tiny_invalid_and_missing_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "2026-04-10.json").write_text("[]", encoding="utf-8")
            (root / "2026-04-12.json").write_text("not-json", encoding="utf-8")
            report = audit_signal_files(root, start="2026-04-10", end="2026-04-12", tiny_threshold=10)
            self.assertIn("2026-04-11", report.missing_dates)
            self.assertIn("2026-04-10", report.tiny_files)
            self.assertIn("2026-04-12", report.invalid_json)

    def test_signal_importer_maps_signal_to_event(self):
        signal = {
            "date": "2026-04-11 11:20:59",
            "source": "rss:test",
            "id": "abc",
            "industries": ["元器件"],
            "concepts": ["MLCC概念"],
            "signal_type": "industry_trend",
            "signal_direction": "bullish",
            "importance": 4,
            "summary_cn": "MLCC 厂商涨价",
            "keywords": ["MLCC", "涨价"],
        }
        event = signal_to_event(signal)
        self.assertEqual(event["event_id"], "abc")
        self.assertEqual(event["affected_concepts"], ["MLCC概念"])
        self.assertEqual(event["event_type"], "industry_trend")
        self.assertEqual(event["direction_hint"], "bullish")

    def test_load_signal_file_returns_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-04-11.json"
            path.write_text(json.dumps([{"id": "abc"}]), encoding="utf-8")
            self.assertEqual(load_signal_file(path), [{"id": "abc"}])


if __name__ == "__main__":
    unittest.main()
