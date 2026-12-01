import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from themeflow.backfill.telegram import _collect_message_rows, _date_windows, probe_from_existing_json, summarize_telegram_file, write_probe_result
from themeflow.cli import main


class TelegramBackfillTests(unittest.TestCase):
    def test_probe_from_existing_json_filters_date_range_and_writes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.json"
            output = root / "probe.json"
            source.write_text(
                json.dumps(
                    [
                        {"id": 1, "date": "2026-01-31 23:59:00", "text": "old"},
                        {"id": 2, "date": "2026-02-01 09:00:00", "text": "MLCC 涨价"},
                        {"id": 3, "date": "2026-02-03 15:00:00", "text": "人形机器人"},
                        {"id": 4, "date": "2026-02-04 00:01:00", "text": "new"},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            summary = probe_from_existing_json(source, output, "2026-02-01 00:00:00", "2026-02-03 23:59:59")

            self.assertEqual(summary["messages_count"], 2)
            self.assertEqual(summary["date_min"], "2026-02-01")
            self.assertEqual(summary["date_max"], "2026-02-03")
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual([row["id"] for row in payload], [2, 3])

    def test_cli_telegram_history_probe_supports_input_json_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.json"
            output = root / "probe.json"
            report = root / "report.json"
            source.write_text(
                json.dumps([{"id": 2, "date": "2026-02-01 09:00:00", "text": "MLCC 涨价"}], ensure_ascii=False),
                encoding="utf-8",
            )

            code = main([
                "telegram-history-probe",
                "--input-json",
                str(source),
                "--output",
                str(output),
                "--start",
                "2026-02-01 00:00:00",
                "--end",
                "2026-02-03 23:59:59",
                "--report",
                str(report),
            ])

            self.assertEqual(code, 0)
            self.assertEqual(summarize_telegram_file(output)["messages_count"], 1)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["messages_count"], 1)

    def test_collect_message_rows_returns_partial_rows_when_iterator_raises(self):
        class FakeMessage:
            def __init__(self, message_id, date, text):
                self.id = message_id
                self.date = date
                self.text = text

        class FailingIterator:
            def __init__(self):
                self.calls = 0

            def __aiter__(self):
                return self

            async def __anext__(self):
                self.calls += 1
                if self.calls == 1:
                    return FakeMessage(10, datetime(2026, 4, 11, 10, 0, tzinfo=timezone(timedelta(hours=8))), "MLCC 涨价")
                raise RuntimeError("telegram constructor mismatch")

        rows, error = self.run_async(
            _collect_message_rows(
                FailingIterator(),
                start_dt=datetime(2026, 4, 10, 0, 0, tzinfo=timezone(timedelta(hours=8))),
                end_dt=datetime(2026, 4, 11, 23, 59, 59, tzinfo=timezone(timedelta(hours=8))),
                tz=timezone(timedelta(hours=8)),
                channel="@Financial_Express",
            )
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], 10)
        self.assertEqual(error["error_type"], "RuntimeError")
        self.assertIn("constructor mismatch", error["error_message"])

    def test_date_windows_split_range_by_chunk_days(self):
        tz = timezone(timedelta(hours=8))
        windows = _date_windows(
            datetime(2026, 1, 1, 0, 0, tzinfo=tz),
            datetime(2026, 1, 5, 23, 59, 59, tzinfo=tz),
            2,
        )

        self.assertEqual([(item[0].strftime("%Y-%m-%d"), item[1].strftime("%Y-%m-%d")) for item in windows], [
            ("2026-01-01", "2026-01-02"),
            ("2026-01-03", "2026-01-04"),
            ("2026-01-05", "2026-01-05"),
        ])

    def test_write_probe_result_keeps_status_errors_and_chinese_keyword_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "probe.json"

            summary = write_probe_result(
                [{"id": 1, "date": "2026-04-12 09:00:00", "text": "人形机器人和具身智能继续发酵"}],
                output,
                status="partial",
                errors=[{"window": "2026-04-11", "error_type": "RuntimeError", "error_message": "boom"}],
            )

            self.assertEqual(summary["status"], "partial")
            self.assertEqual(summary["messages_count"], 1)
            self.assertEqual(summary["keyword_hits"]["人形机器人"], 1)
            self.assertEqual(summary["keyword_hits"]["具身智能"], 1)
            self.assertEqual(summary["errors"][0]["error_type"], "RuntimeError")

    def run_async(self, coroutine):
        import asyncio

        return asyncio.run(coroutine)


if __name__ == "__main__":
    unittest.main()
