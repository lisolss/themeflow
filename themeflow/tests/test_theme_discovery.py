import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from themeflow.cli import main
from themeflow.discovery.engine import ThemeDiscoveryEngine
from themeflow.schemas import Evidence, Theme, ThemeState


class ThemeDiscoveryTests(unittest.TestCase):
    def test_event_and_capital_resonance_creates_new_theme_p2_reminder(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Theme("space", "商业航天", state=ThemeState.SEEDLING, core_pool=["300065", "600118", "003009"])
            evidence = {
                "space": [
                    Evidence(
                        "event_space",
                        "space",
                        datetime(2026, 7, 10, 12, 25, tzinfo=timezone.utc),
                        "news",
                        "重大技术事件",
                        {"event_score": 0.9, "events": [{"event_id": "rocket", "association_score": 0.95}]},
                        supports_state=ThemeState.IGNITION,
                    )
                ]
            }
            attention = {
                "theme_rank": [{
                    "rank": 3,
                    "name": "商业航天",
                    "share": 0.04,
                    "intraday_metrics": {
                        "available": True,
                        "confirmed_breadth": 0.42,
                        "capital_intensity": 0.85,
                        "leader_change_pct": 0.20,
                        "positive_ratio": 0.78,
                        "avg_change_pct": 0.065,
                        "sample_size": 24,
                        "confirmed_count": 10,
                        "quote_coverage": 1.0,
                    },
                }]
            }

            result = ThemeDiscoveryEngine(Path(tmp)).evaluate(
                [theme], evidence, attention, datetime(2026, 7, 10, 13, 5, tzinfo=timezone.utc)
            )
            candidate = result["new_theme_candidates"][0]

            self.assertEqual("new_theme", candidate["wave_type"])
            self.assertEqual("event_capital_resonance", candidate["driver_type"])
            self.assertEqual("P2", candidate["priority_hint"])
            self.assertEqual("WATCH", candidate["signal_type"])

    def test_capital_only_requires_two_distinct_trading_days_for_reminder(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp)
            theme = Theme("bank", "银行", state=ThemeState.IGNITION, core_pool=["600000", "601398", "601288"])
            attention = {
                "theme_rank": [{
                    "rank": 5,
                    "name": "银行",
                    "share": 0.03,
                    "intraday_metrics": {
                        "available": True,
                        "confirmed_breadth": 0.55,
                        "capital_intensity": 0.8,
                        "leader_change_pct": 0.09,
                        "positive_ratio": 0.8,
                        "avg_change_pct": 0.045,
                        "sample_size": 20,
                        "confirmed_count": 11,
                        "quote_coverage": 1.0,
                    },
                }]
            }
            engine = ThemeDiscoveryEngine(state_root)

            first = engine.evaluate([theme], {"bank": []}, attention, datetime(2026, 7, 9, 14, 0, tzinfo=timezone.utc))
            repeated = engine.evaluate([theme], {"bank": []}, attention, datetime(2026, 7, 9, 14, 30, tzinfo=timezone.utc))
            second = engine.evaluate([theme], {"bank": []}, attention, datetime(2026, 7, 10, 10, 0, tzinfo=timezone.utc))

            self.assertEqual("", first["candidates"][0]["priority_hint"])
            self.assertEqual(1, repeated["candidates"][0]["capital_persistence_days"])
            self.assertEqual(2, second["candidates"][0]["capital_persistence_days"])
            self.assertIn(second["candidates"][0]["priority_hint"], {"P2", "P4"})
            self.assertEqual("capital_only", second["candidates"][0]["driver_type"])

    def test_capital_persistence_resets_after_a_non_strong_trading_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Theme("bank", "银行", state=ThemeState.IGNITION, core_pool=["600000"])
            strong = {
                "theme_rank": [{
                    "rank": 4,
                    "name": "银行",
                    "share": 0.03,
                    "intraday_metrics": {
                        "available": True,
                        "confirmed_breadth": 0.6,
                        "capital_intensity": 0.8,
                        "leader_change_pct": 0.08,
                        "positive_ratio": 0.8,
                        "avg_change_pct": 0.04,
                        "sample_size": 10,
                        "confirmed_count": 6,
                        "quote_coverage": 1.0,
                    },
                }]
            }
            weak = {"theme_rank": [{
                "rank": 20,
                "name": "银行",
                "share": 0.001,
                "intraday_metrics": {"available": True, "sample_size": 10, "quote_coverage": 1.0},
            }]}
            engine = ThemeDiscoveryEngine(Path(tmp))

            first = engine.evaluate([theme], {"bank": []}, strong, datetime(2026, 7, 8, 14, 0, tzinfo=timezone.utc))
            engine.evaluate([theme], {"bank": []}, weak, datetime(2026, 7, 9, 14, 0, tzinfo=timezone.utc))
            third = engine.evaluate([theme], {"bank": []}, strong, datetime(2026, 7, 10, 14, 0, tzinfo=timezone.utc))

            self.assertEqual(1, first["candidates"][0]["capital_persistence_days"])
            self.assertEqual(1, third["candidates"][0]["capital_persistence_days"])
            self.assertEqual("", third["candidates"][0]["priority_hint"])
    def test_cli_emits_separate_discovery_reminders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            info = root / "info"
            state = root / "state"
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (info / "signals").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n商业航天,600001,concept\n商业航天,600002,concept\n",
                encoding="utf-8",
            )
            rows = "datetime,open,close,high,low,vol,amount\n2026-07-09 15:00,100,100,100,100,1,1000\n2026-07-10 15:00,100,100,100,100,1,1000\n"
            (market / "d" / "000905.csv").write_text(rows, encoding="utf-8")
            (market / "d" / "600001.csv").write_text(rows.replace("100,100,100,100", "10,10,10,10"), encoding="utf-8")
            (market / "d" / "600002.csv").write_text(rows.replace("100,100,100,100", "20,20,20,20"), encoding="utf-8")
            (info / "signals" / "2026-07-10.json").write_text(json.dumps([{
                "id": "rocket_success",
                "date": "2026-07-10 12:25:37",
                "source": "tg:Financial_Express",
                "concepts": ["商业航天"],
                "signal_direction": "bullish",
                "importance": 3,
                "confidence": 3,
                "summary_cn": "长征十号乙完成可控回收。",
            }], ensure_ascii=False), encoding="utf-8")
            summary = root / "summary.json"
            quotes = root / "quotes.json"
            output = root / "output.json"
            config = root / "config.json"
            summary.write_text(json.dumps({
                "as_of": "2026-07-10T13:05:00+08:00",
                "themes": [{
                    "theme_id": "theme_space",
                    "name": "商业航天",
                    "state": "seedling",
                    "concepts": ["商业航天"],
                    "catalyst_count": 0,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            quotes.write_text(json.dumps([
                {"code": "600001", "available": True, "price": 11.0, "last_close": 10.0, "open": 10.0, "high": 11.0, "low": 10.0, "amount": 5000},
                {"code": "600002", "available": True, "price": 22.0, "last_close": 20.0, "open": 20.0, "high": 22.0, "low": 20.0, "amount": 5000},
            ]), encoding="utf-8")
            config.write_text(json.dumps({
                "project_root": str(root),
                "market_root": str(market),
                "info_root": str(info),
                "benchmark": {"candidates": ["000905"], "min_rows": 2},
            }), encoding="utf-8")

            code = main([
                "evaluate", "--phase", "intraday",
                "--config", str(config),
                "--input-summary", str(summary),
                "--intraday-quotes-json", str(quotes),
                "--state-root", str(state),
                "--output", str(output),
            ])

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(0, code)
            self.assertEqual("disabled", payload["news_fetch"]["status"])
            candidate = payload["theme_discovery"]["new_theme_candidates"][0]
            self.assertEqual("new_theme", candidate["wave_type"])
            self.assertEqual("event_capital_resonance", candidate["driver_type"])
            self.assertIn(candidate["priority_hint"], {"P2", "P4"})
            self.assertEqual("WATCH", candidate["signal_type"])
            reminder = next(row for row in payload["signal_candidates"] if row.get("candidate_type") == "theme_discovery")
            self.assertEqual(candidate["priority_hint"], reminder["priority"])
            self.assertEqual("new_theme", reminder["wave_type"])

if __name__ == "__main__":
    unittest.main()
