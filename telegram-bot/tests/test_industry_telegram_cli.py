import contextlib
import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from themeflow.cli import main


class IndustryTelegramCliTests(unittest.TestCase):

    def test_lightweight_telegram_entrypoint_does_not_import_full_market_cli(self):
        text = Path("scripts/telegram_fetch.ps1").read_text(encoding="utf-8")
        self.assertIn("telegram_watch_cli", text)
        self.assertIn("PYTHONPATH", text)
        self.assertIn("-m themeflow.telegram_watch_cli", text)
        self.assertNotIn("themeflow.cli industry-watch analyze-telegram", text)

    def test_analyze_telegram_runs_independent_tracker(self):
        with tempfile.TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with patch("themeflow.cli.TelegramIndustryTracker") as tracker_cls, contextlib.redirect_stdout(stream):
                tracker_cls.return_value.run_once.return_value = {"processed_count": 1, "notified_count": 1}
                code = main(["industry-watch", "analyze-telegram", "--project-root", tmp, "--as-of", "2026-08-08T10:30:00+08:00"])
            self.assertEqual(0, code)
            self.assertEqual(1, json.loads(stream.getvalue())["processed_count"])
            tracker_cls.return_value.run_once.assert_called_once_with(as_of="2026-08-08T10:30:00+08:00")


if __name__ == "__main__":
    unittest.main()
