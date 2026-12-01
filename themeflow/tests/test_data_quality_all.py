import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.ingest.data_quality import audit_all_sources, render_audit_markdown


class DataQualityAllTests(unittest.TestCase):
    def test_audit_all_sources_detects_gaps_duplicates_and_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(signals / "2026-06-01.json", [{"id": "s1", "summary_cn": "robotics order"}])
            _write_json(raw / "2026-06-01.json", [
                {"id": "r1", "date": "2026-06-01 09:30:00", "text": "same catalyst"},
                {"id": "r2", "date": "2026-06-01 09:31:00", "text": "same catalyst"},
                {"id": "r3", "text": ""},
                {"id": "r4", "date": "2026-06-01 09:32:00", "text": "other catalyst"},
            ])
            (rss / "bad.json").write_text("{bad-json", encoding="utf-8")
            _write_json(telegram, [
                {"id": 1, "date": "2026-06-01 10:00:00", "text": "same catalyst"},
                {"id": 2, "date": "2026-06-01 10:01:00", "text": "other catalyst"},
            ])

            report = audit_all_sources(signals, raw, telegram, rss, start="2026-06-01", end="2026-06-02", tiny_threshold=1)

            self.assertIn("2026-06-02", report["sources"]["signals"]["missing_dates"])
            self.assertIn("2026-06-02", report["sources"]["raw"]["missing_dates"])
            self.assertEqual(report["sources"]["raw"]["duplicate_messages"], 1)
            self.assertEqual(report["totals"]["cross_source_duplicate_messages"], 2)
            self.assertEqual(report["sources"]["raw"]["rows_missing_text"], 1)
            self.assertEqual(report["sources"]["rss"]["invalid_json"], ["bad.json"])
            self.assertEqual(report["sources"]["telegram"]["messages_count"], 2)
            reasons = {item["reason"] for item in report["regenerate_plan"]["actions"]}
            self.assertIn("missing_date", reasons)
            self.assertIn("invalid_json", reasons)
            self.assertIn("duplicate_text", reasons)
            self.assertIn("cross_source_duplicate_text", reasons)
            cross_actions = [item for item in report["regenerate_plan"]["actions"] if item["reason"] == "cross_source_duplicate_text"]
            self.assertEqual(len(cross_actions), 1)
            self.assertEqual(cross_actions[0]["hashes_count"], 2)

    def test_audit_reports_files_outside_window_that_cold_start_would_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(signals / "2026-06-01.json", [])
            _write_json(raw / "2026-05-31.json", [{"id": "old", "date": "2026-05-31", "text": "old catalyst"}])
            _write_json(raw / "2026-06-01.json", [{"id": "current", "date": "2026-06-01", "text": "current catalyst"}])
            _write_json(rss / "rss.json", [])
            _write_json(telegram, [])

            report = audit_all_sources(signals, raw, telegram, rss, start="2026-06-01", end="2026-06-01", tiny_threshold=1)

            raw_scope = report["sources"]["raw"]["outside_date_window_files"]
            self.assertEqual(raw_scope, [{"file": "2026-05-31.json", "messages_count": 1}])
            self.assertEqual(report["totals"]["outside_date_window_files_count"], 1)
            self.assertEqual(report["totals"]["outside_date_window_messages_count"], 1)
            actions = report["regenerate_plan"]["actions"]
            self.assertIn("align_audit_window_or_filter_cold_start", {item["action"] for item in actions})

    def test_render_audit_markdown_summarizes_sources(self):
        report = {
            "sources": {
                "signals": {"files_count": 1, "valid_files_count": 1, "invalid_json": [], "messages_count": 2, "duplicate_messages": 0, "missing_dates": ["2026-06-02"]},
                "raw": {"files_count": 1, "valid_files_count": 1, "invalid_json": [], "messages_count": 3, "duplicate_messages": 1, "missing_dates": []},
            },
            "totals": {"cross_source_duplicate_messages": 5},
            "regenerate_plan": {"action_count": 2},
        }

        markdown = render_audit_markdown(report)

        self.assertIn("# ThemeFlow Data Quality Audit", markdown)
        self.assertIn("| signals |", markdown)
        self.assertIn("cross_source_duplicate_messages: 5", markdown)
        self.assertIn("action_count: 2", markdown)
        self.assertIn("outside_date_window_messages: 0", markdown)

    def test_cli_audit_all_writes_audit_markdown_and_regenerate_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signals = root / "signals"
            raw = root / "raw"
            rss = root / "rss"
            telegram = root / "Financial_Express.json"
            signals.mkdir()
            raw.mkdir()
            rss.mkdir()
            _write_json(signals / "2026-06-01.json", [])
            _write_json(raw / "2026-06-01.json", [])
            _write_json(rss / "rss.json", [])
            _write_json(telegram, [])
            output = root / "audit.json"
            report_md = root / "audit.md"
            regenerate_plan = root / "regenerate_plan.json"

            code = main([
                "audit-all",
                "--signals-root",
                str(signals),
                "--raw-root",
                str(raw),
                "--telegram-path",
                str(telegram),
                "--rss-root",
                str(rss),
                "--start",
                "2026-06-01",
                "--end",
                "2026-06-02",
                "--output",
                str(output),
                "--report-md",
                str(report_md),
                "--regenerate-plan",
                str(regenerate_plan),
            ])

            self.assertEqual(code, 0)
            self.assertTrue(output.exists())
            self.assertTrue(report_md.exists())
            plan = json.loads(regenerate_plan.read_text(encoding="utf-8"))
            self.assertGreaterEqual(plan["action_count"], 2)


def _write_json(path: Path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    unittest.main()
