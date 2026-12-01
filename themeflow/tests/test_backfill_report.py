import json
import tempfile
import unittest
from pathlib import Path

from themeflow.backfill.report import build_historical_backfill_report, render_historical_backfill_markdown


class HistoricalBackfillReportTests(unittest.TestCase):
    def test_build_report_scores_candidates_and_records_coverage_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "candidates.json"
            effectiveness = root / "effectiveness.jsonl"
            telegram_report = root / "telegram_report.json"
            local_report = root / "local_report.json"
            candidates.write_text(
                json.dumps(
                    {
                        "summary": {"candidates_count": 2, "date_min": "2026-03-15", "date_max": "2026-06-16"},
                        "candidates": [
                            {"name": "MLCC", "aliases": ["MLCC", "被动元件"], "evidence_count": 8, "unique_days": 4, "wave_count": 2, "resurgence_score": 0.5, "driver_hits": {"涨价": 3}},
                            {"name": "人形机器人", "aliases": ["人形机器人", "物理AI"], "evidence_count": 20, "unique_days": 10, "wave_count": 1, "resurgence_score": 0.3, "driver_hits": {"订单": 2}},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            effectiveness.write_text(
                "\n".join(
                    [
                        json.dumps({"theme_name": "MLCC涨价", "event_type": "price_up", "concepts": ["MLCC"], "attention_state": "historical_backfill", "horizon": "T+5", "hit": True, "excess_return_leader": 0.12}, ensure_ascii=False),
                        json.dumps({"theme_name": "机器人", "event_type": "demand_expansion", "concepts": ["人形机器人"], "attention_state": "historical_backfill", "horizon": "T+5", "hit": False, "excess_return_leader": -0.02}, ensure_ascii=False),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            telegram_report.write_text(json.dumps({"messages_count": 100, "date_min": "2026-03-15", "date_max": "2026-04-11", "status": "ok"}, ensure_ascii=False), encoding="utf-8")
            local_report.write_text(json.dumps({"events_count": 80, "outcomes_count": 160, "storylines_count": 20}, ensure_ascii=False), encoding="utf-8")

            report = build_historical_backfill_report(
                candidates_path=candidates,
                effectiveness_history_path=effectiveness,
                source_report_paths=[telegram_report],
                local_report_path=local_report,
                start="2026-01-01",
                end="2026-06-16",
            )
            markdown = render_historical_backfill_markdown(report)

            by_name = {item["name"]: item for item in report["scored_candidates"]}
            self.assertGreater(by_name["MLCC"]["effective_score"], 0.5)
            self.assertEqual(report["coverage"]["source_reports"][0]["date_min"], "2026-03-15")
            self.assertTrue(report["coverage"]["gaps"])
            self.assertIn("MLCC", markdown)
            self.assertIn("2026-03-15", markdown)

    def test_build_report_skips_corrupt_effectiveness_jsonl_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "candidates.json"
            effectiveness = root / "effectiveness.jsonl"
            candidates.write_text(
                json.dumps(
                    {
                        "summary": {"candidates_count": 1},
                        "candidates": [{"name": "MLCC", "aliases": ["MLCC"], "evidence_count": 1, "unique_days": 1, "driver_hits": {"涨价": 1}}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            valid = json.dumps({"event_type": "price_up", "concepts": ["MLCC"], "horizon": "T+5", "hit": True, "excess_return_leader": 0.1}, ensure_ascii=False).encode("utf-8")
            effectiveness.write_bytes(valid + b"\n\xbf\x90broken\n" + valid + b"\n")

            report = build_historical_backfill_report(
                candidates_path=candidates,
                effectiveness_history_path=effectiveness,
                source_report_paths=[],
                local_report_path=None,
                start="2026-01-01",
                end="2026-06-16",
            )

            self.assertEqual(report["summary"]["history_rows_count"], 2)
            self.assertEqual(report["summary"]["history_read_errors_count"], 1)

    def test_dominant_event_type_uses_stronger_driver_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = root / "candidates.json"
            effectiveness = root / "effectiveness.jsonl"
            candidates.write_text(
                json.dumps(
                    {
                        "summary": {"candidates_count": 1},
                        "candidates": [
                            {
                                "name": "人形机器人",
                                "aliases": ["人形机器人"],
                                "evidence_count": 10,
                                "unique_days": 5,
                                "driver_hits": {"订单": 6, "需求": 4, "涨价": 1},
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            effectiveness.write_text("", encoding="utf-8")

            report = build_historical_backfill_report(candidates, effectiveness, [], None, "2026-01-01", "2026-06-16")

            self.assertEqual(report["scored_candidates"][0]["dominant_event_type"], "demand_expansion")


if __name__ == "__main__":
    unittest.main()
