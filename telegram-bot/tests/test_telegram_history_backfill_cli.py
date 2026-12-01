from pathlib import Path
from unittest.mock import patch

from themeflow.telegram_backfill_cli import build_parser, main


def test_cli_exposes_and_passes_bounded_backfill_budget():
    args = build_parser().parse_args(["--max-items-per-run", "5", "--industry-id", "industry_demo"])
    assert args.max_items_per_run == 5
    assert args.industry_id == "industry_demo"

    with patch("themeflow.telegram_backfill_cli.load_llm_router", return_value=None), patch(
        "themeflow.telegram_backfill_cli.TelegramHistoryBackfill"
    ) as backfill_cls:
        backfill_cls.return_value.run_once.return_value = {
            "attempted_count": 1,
            "completed_count": 1,
            "failed_count": 0,
            "errors": [],
        }
        assert main([
            "--project-root", "C:/tmp/themeflow",
            "--max-items-per-run", "5",
            "--industry-id", "industry_demo",
        ]) == 0
        assert backfill_cls.call_args.kwargs["max_items_per_run"] == 5
        assert backfill_cls.return_value.run_once.call_args.kwargs["industry_id"] == "industry_demo"


def test_cli_all_mode_passes_no_item_limit():
    args = build_parser().parse_args(["--all"])
    assert args.all is True

    with patch("themeflow.telegram_backfill_cli.load_llm_router", return_value=None), patch(
        "themeflow.telegram_backfill_cli.TelegramHistoryBackfill"
    ) as backfill_cls:
        backfill_cls.return_value.run_once.return_value = {
            "attempted_count": 12,
            "completed_count": 12,
            "failed_count": 0,
            "errors": [],
        }
        assert main(["--project-root", "C:/tmp/themeflow", "--all"]) == 0
        assert backfill_cls.call_args.kwargs["max_items_per_run"] is None


def test_full_backfill_wrapper_runs_bounded_batches_until_the_queue_is_empty():
    text = Path("scripts/telegram_backfill_all.ps1").read_text(encoding="utf-8")
    assert "[int]$BatchSize = 25" in text
    assert "--max-items-per-run $BatchSize" in text
    assert "while ($true)" in text
    assert "deferred_count" in text
    assert "if (($attempted -eq 0) -or (($deferred -eq 0) -and ($failed -eq 0)))" in text
    assert 'Write-BackfillState "running"' in text
    assert "telegram_fetch.lock" in text
    assert "telegram_backfill_last_run.json" in text


def test_one_time_backfill_scheduler_has_midnight_one_shot_and_long_timeout():
    text = Path("scripts/install_telegram_backfill_once_scheduler.ps1").read_text(encoding="utf-8")
    assert "ThemeFlow-TelegramBackfillOnce" in text
    assert "New-ScheduledTaskTrigger -Once" in text
    assert "New-TimeSpan -Hours 12" in text
    assert "[int]$BatchSize = 25" in text
