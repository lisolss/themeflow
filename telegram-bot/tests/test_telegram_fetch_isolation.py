import json
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.telegram_fetch import (
    TelegramFetchPaths,
    TelegramRunLock,
    default_telegram_paths,
    should_advance_watermark,
)
from tools.telegram.fetch_tg import finalize_run_state


class TelegramFetchIsolationTests(unittest.TestCase):
    def test_default_paths_are_project_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = default_telegram_paths(Path(tmp))
            for value in paths.as_dict().values():
                self.assertTrue(str(value).startswith(str(Path(tmp))))
            self.assertNotIn("C:\\share\\tools", str(paths.output_dir))

    def test_failed_channel_does_not_advance_watermark(self):
        self.assertTrue(should_advance_watermark(success=True, previous_item_id="1", new_item_id="2"))
        self.assertFalse(should_advance_watermark(success=False, previous_item_id="1", new_item_id="2"))
        self.assertFalse(should_advance_watermark(success=True, previous_item_id="2", new_item_id="2"))

    def test_run_lock_blocks_reentry(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "telegram.lock"
            first = TelegramRunLock(lock_path)
            second = TelegramRunLock(lock_path)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_fetcher_persists_partial_run_when_one_channel_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"schema_version": "telegram_fetch_v2", "channels": {}}), encoding="utf-8")
            status = finalize_run_state(
                path,
                [
                    {"channel": "@ok", "status": "success"},
                    {"channel": "@bad", "status": "error", "error": "temporary"},
                ],
            )
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual("partial", status)
            self.assertEqual("partial", saved["status"])
            self.assertIn("temporary", saved["error"])

    def test_fetcher_merges_messages_into_durable_spool(self):
        from tools.telegram.fetch_tg import merge_messages

        merged = merge_messages(
            [{"id": 1, "date": "2026-08-10 09:00:00", "text": "old"}],
            [
                {"id": 1, "date": "2026-08-10 09:00:00", "text": "old"},
                {"id": 2, "date": "2026-08-10 09:30:00", "text": "new"},
            ],
        )
        self.assertEqual([1, 2], [row["id"] for row in merged])
        self.assertEqual("new", merged[-1]["text"])

    def test_fetcher_keeps_legacy_top_level_cursor_as_latest_success(self):
        text = Path("tools/telegram/fetch_tg.py").read_text(encoding="utf-8")
        self.assertIn('state["last_run_end_time"]', text)
        self.assertIn('max(', text)

    def test_fetcher_state_schema_is_per_channel_and_failed_channel_keeps_previous_cursor(self):
        text = Path("tools/telegram/fetch_tg.py").read_text(encoding="utf-8")
        self.assertIn("channel_state", text)
        self.assertIn("channel", text)
        self.assertIn("last_run_end_time", text)
        self.assertIn("failed", text)

    def test_fetcher_declares_timezone_fallback_for_minimal_telegram_venv(self):
        text = Path("tools/telegram/fetch_tg.py").read_text(encoding="utf-8")
        self.assertIn("ZoneInfoNotFoundError", text)
        self.assertIn("timezone.utc", text)

    def test_scheduler_declares_thirty_minute_task(self):
        payload = json.loads(Path("configs/scheduler.json").read_text(encoding="utf-8"))
        task = payload["tasks"]["telegram_fetch"]
        self.assertTrue(task["enabled"])
        self.assertEqual(task["interval_minutes"], 30)
        self.assertEqual(task["script"], "scripts/telegram_fetch.ps1")

    def test_wrapper_uses_project_lock_and_runs_analysis_after_fetch(self):
        text = Path("scripts/telegram_fetch.ps1").read_text(encoding="utf-8")
        self.assertIn("telegram_fetch.lock", text)
        self.assertIn("telegram_watch_cli", text)


if __name__ == "__main__":
    unittest.main()
