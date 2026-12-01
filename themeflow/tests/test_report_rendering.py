import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from themeflow.cli import _write_telegram_dry_run, main
from themeflow.report.render import render_daily_report, render_signal_message


class ReportRenderingTests(unittest.TestCase):
    def test_render_daily_report_includes_attention_and_signals(self):
        payload = {
            "phase": "pre_market",
            "market_attention": {
                "market_attention_state": "concentrated",
                "leading_themes": ["光模块"],
                "blocked_themes": ["MLCC涨价"],
            },
            "signals": [
                {
                    "priority": "P1",
                    "signal_type": "BUY",
                    "theme_id": "theme_mlcc",
                    "leader_pool": ["600001"],
                    "sector_equal_pool": ["600001", "600002"],
                    "ranking_score": 0.75,
                    "effective_score": 0.62,
                    "confidence": 0.78,
                    "historical_hit_rate": 0.66,
                    "why_now": "资金确认",
                    "failure_condition": ["龙头回落"],
                }
            ],
        }

        report = render_daily_report(payload)

        self.assertIn("# ThemeFlow pre_market", report)
        self.assertIn("concentrated", report)
        self.assertIn("光模块", report)
        self.assertIn("P1", report)
        self.assertIn("Score: rank=0.7500", report)
        self.assertIn("effective=0.6200", report)
        self.assertIn("资金确认", report)

    def test_render_signal_message_is_short_and_actionable(self):
        text = render_signal_message(
            {
                "priority": "P0",
                "signal_type": "STRONG_BUY",
                "theme_id": "theme_robot",
                "leader_pool": ["300001", "300002"],
                "why_now": "复活确认",
                "failure_condition": ["扩散率回落"],
            },
            {"leading_themes": ["机器人"], "blocked_themes": []},
        )

        self.assertIn("P0 STRONG_BUY", text)
        self.assertIn("theme_robot", text)
        self.assertIn("复活确认", text)
        self.assertIn("扩散率回落", text)

    def test_render_daily_report_limits_long_signal_lists_and_pools(self):
        signals = []
        for index in range(25):
            signals.append({
                "priority": "P0",
                "signal_type": "STRONG_BUY",
                "theme_name": f"theme_{index:02d}",
                "leader_pool": [f"60{code:04d}" for code in range(8)],
                "sector_equal_pool": [f"30{code:04d}" for code in range(35)],
                "why_now": "funds confirmed",
                "failure_condition": ["breadth faded"],
            })
        report = render_daily_report({
            "phase": "pre_market",
            "market_attention": {
                "market_attention_state": "rotating",
                "leading_themes": ["leader"],
                "blocked_themes": [f"blocked_{index:02d}" for index in range(40)],
            },
            "signals": signals,
        })

        self.assertIn("Signals shown: 20/25", report)
        self.assertIn("theme_19", report)
        self.assertNotIn("theme_20", report)
        self.assertIn("35 total, showing first 20", report)
        self.assertIn("blocked_19", report)
        self.assertNotIn("blocked_20", report)

    def test_report_and_telegram_include_theme_discovery_p2_p4_reminders(self):
        payload = {
            "phase": "intraday",
            "market_attention": {"leading_themes": ["商业航天"], "blocked_themes": []},
            "signals": [],
            "signal_candidates": [
                {
                    "candidate_type": "theme_discovery",
                    "theme_id": "theme_space",
                    "theme_name": "商业航天",
                    "display_name": "商业航天",
                    "signal_type": "WATCH",
                    "priority": "P2",
                    "wave_type": "new_theme",
                    "driver_type": "event_capital_resonance",
                    "why_now": "火箭回收事件与盘中资金共振",
                    "reason": "新题材启动；新闻事件与资金反馈同时支撑。",
                    "capital_persistence_days": 1,
                    "news_coverage_gap": False,
                },
                {
                    "candidate_type": "theme_discovery",
                    "theme_id": "theme_bank",
                    "theme_name": "银行",
                    "display_name": "银行",
                    "signal_type": "WATCH",
                    "priority": "P4",
                    "wave_type": "first_wave_continuation",
                    "driver_type": "capital_only",
                    "why_now": "纯资金持续两个交易日",
                    "reason": "第一波延续；纯资金反馈，已持续 2 个交易日。",
                    "capital_persistence_days": 2,
                    "news_coverage_gap": True,
                },
            ],
            "theme_discovery": {
                "new_theme_candidates": [{"theme_id": "theme_space"}],
                "second_wave_candidates": [],
            },
            "event_memory": {"visible_events_count": 88, "latest_event_at": "2026-07-10T12:25:37+08:00"},
            "news_fetch": {"status": "fresh"},
        }
        report = render_daily_report(payload)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "telegram.jsonl"
            _write_telegram_dry_run(output, payload)
            rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

        self.assertIn("Theme Discovery", report)
        self.assertIn("P2 WATCH 商业航天", report)
        self.assertIn("P4 WATCH 银行", report)
        self.assertIn("Event Memory: 88", report)
        self.assertEqual(2, len(rows))
        self.assertIn("P2 WATCH 商业航天", rows[0]["text"])
        self.assertIn("P4 WATCH 银行", rows[1]["text"])
    def test_telegram_dry_run_limits_delivery_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telegram.jsonl"
            payload = {
                "market_attention": {
                    "leading_themes": ["leader"],
                    "blocked_themes": [f"blocked_{index:02d}" for index in range(25)],
                },
                "signals": [
                    {
                        "priority": "P0",
                        "signal_type": "STRONG_BUY",
                        "theme_name": f"theme_{index:02d}",
                        "leader_pool": [f"60{code:04d}" for code in range(8)],
                        "why_now": "funds confirmed",
                        "failure_condition": ["breadth faded"],
                    }
                    for index in range(25)
                ],
            }

            _write_telegram_dry_run(path, payload)

            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 20)
            self.assertIn("theme_19", rows[-1]["text"])
            self.assertNotIn("blocked_10", rows[0]["text"])

    def test_cli_evaluate_writes_markdown_and_telegram_dry_run_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\n机器人,300001,concept\n", encoding="utf-8")
            (root / "d" / "000001.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-11 15:00,100,100,100,100,100,1000\n"
                "2026-06-12 15:00,100,100,100,100,100,1000\n",
                encoding="utf-8",
            )
            (root / "d" / "300001.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-11 15:00,10,10,10,10,100,1000\n"
                "2026-06-12 15:00,12,12,12,12,100,2000\n",
                encoding="utf-8",
            )
            summary = Path(tmp) / "summary.json"
            output = Path(tmp) / "eval.json"
            markdown = Path(tmp) / "report.md"
            telegram = Path(tmp) / "telegram.jsonl"
            signals_jsonl = Path(tmp) / "signals.jsonl"
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "theme_robot", "name": "机器人", "state": "seedling", "catalyst_count": 3, "concepts": ["机器人"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            code = main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--market-root",
                str(root),
                "--output",
                str(output),
                "--report-md",
                str(markdown),
                "--telegram-dry-run-output",
                str(telegram),
                "--signals-jsonl",
                str(signals_jsonl),
            ])

            self.assertEqual(code, 0)
            self.assertIn("ThemeFlow pre_market", markdown.read_text(encoding="utf-8"))
            rows = [json.loads(line) for line in telegram.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[0]["dry_run"], True)
            self.assertIn("P1 BUY", rows[0]["text"])
            signals = [json.loads(line) for line in signals_jsonl.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(signals[0]["theme_name"], "机器人")

    def test_cli_evaluate_prints_compact_stdout_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "eval.json"
            stdout = StringIO()

            with redirect_stdout(stdout):
                code = main(["evaluate", "--phase", "pre_market", "--output", str(output)])

            self.assertEqual(code, 0)
            printed = json.loads(stdout.getvalue())
            self.assertEqual(printed["signals_count"], 0)
            self.assertNotIn("signals", printed)


if __name__ == "__main__":
    unittest.main()
