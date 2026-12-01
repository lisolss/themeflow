from pathlib import Path
import unittest
from unittest.mock import patch

from themeflow.telegram_watch_cli import build_parser, main


class TelegramAnalysisBudgetTests(unittest.TestCase):
    def test_cli_exposes_bounded_analysis_budget(self):
        args = build_parser().parse_args(["--max-messages-per-run", "3"])
        self.assertEqual(3, args.max_messages_per_run)

    def test_cli_passes_analysis_budget_to_tracker(self):
        with patch("themeflow.telegram_watch_cli.load_llm_router", return_value=None), patch(
            "themeflow.telegram_watch_cli.TelegramIndustryTracker"
        ) as tracker_cls:
            tracker_cls.return_value.run_once.return_value = {
                "processed_count": 0,
                "matched_count": 0,
                "deferred_count": 2,
                "notified_count": 0,
                "errors": [],
            }
            code = main([
                "--project-root", "C:/tmp/themeflow",
                "--max-messages-per-run", "3",
            ])
            self.assertEqual(0, code)
            self.assertEqual(3, tracker_cls.call_args.kwargs["max_messages_per_run"])

    def test_wrapper_passes_bounded_analysis_budget(self):
        text = Path("scripts/telegram_fetch.ps1").read_text(encoding="utf-8")
        self.assertIn("MaxMessagesPerRun", text)
        self.assertIn("--max-messages-per-run", text)


if __name__ == "__main__":
    unittest.main()
