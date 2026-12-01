import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from themeflow.cli import main
from themeflow.discovery.events import EventMemoryStore, FastNewsFetchCoordinator
from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.schemas import Theme


LOCAL_TZ = timezone(timedelta(hours=8))


def _write_benchmark(path: Path, days: list[str]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    rows.extend(f"{day} 15:00,100,100,100,100,1,1" for day in days)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class EventMemoryTests(unittest.TestCase):
    def test_sync_uses_only_visible_events_and_dedupes_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            _write_benchmark(
                market / "d" / "000905.csv",
                ["2026-06-29", "2026-06-30", "2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09", "2026-07-10"],
            )
            events = [
                {
                    "id": "rocket_success",
                    "date": "2026-07-10 12:25:37",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "industries": ["航空"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "importance": 3,
                    "confidence": 3,
                    "summary_cn": "长征十号乙完成可控回收，利好商业航天。",
                    "keywords": ["长征十号乙", "可回收火箭"],
                },
                {
                    "id": "rocket_success",
                    "date": "2026-07-10 12:25:37",
                    "source": "rss:duplicate",
                    "concepts": ["商业航天"],
                    "summary_cn": "重复转载。",
                },
                {
                    "id": "future_event",
                    "date": "2026-07-10 14:00:00",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "summary_cn": "当前时点之后的消息。",
                },
            ]
            (info / "signals" / "2026-07-10.json").write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")

            store = EventMemoryStore(state, info, market, benchmark_codes=["000905"], retention_trading_days=10)
            as_of = datetime(2026, 7, 10, 13, 5, tzinfo=LOCAL_TZ)
            summary = store.sync(as_of)
            matches = store.events_for_theme(
                Theme("theme_space", "商业航天", concepts=["商业航天", "卫星导航"], industries=["航空"]),
                as_of,
            )

            self.assertEqual(1, summary["visible_events_count"])
            self.assertEqual(["rocket_success"], [row["event_id"] for row in matches])
            self.assertGreater(matches[0]["association_score"], 0.5)
            persisted = json.loads((state / "events.json").read_text(encoding="utf-8"))
            self.assertIn("rocket_success", persisted["events"])
            self.assertNotIn("future_event", persisted["events"])

    def test_sync_ingests_incremental_live_messages_without_future_leakage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            state.mkdir(parents=True)
            _write_benchmark(market / "d" / "000905.csv", ["2026-07-09", "2026-07-10"])
            rows = [
                {
                    "event_id": "live_rocket",
                    "published_at": "2026-07-10T12:30:00+08:00",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "summary": "火箭回收成功。",
                    "importance": 3,
                    "confidence": 3,
                },
                {
                    "event_id": "live_future",
                    "published_at": "2026-07-10T13:30:00+08:00",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "summary": "未来消息。",
                },
            ]
            (state / "live_messages.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                encoding="utf-8",
            )

            store = EventMemoryStore(state, info, market, benchmark_codes=["000905"])
            summary = store.sync(datetime(2026, 7, 10, 13, 5, tzinfo=LOCAL_TZ))

            self.assertEqual(1, summary["visible_events_count"])
            persisted = json.loads((state / "events.json").read_text(encoding="utf-8"))["events"]
            self.assertIn("live_rocket", persisted)
            self.assertNotIn("live_future", persisted)

    def test_ten_trading_day_window_keeps_weekend_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            _write_benchmark(
                market / "d" / "000905.csv",
                ["2026-06-29", "2026-06-30", "2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06"],
            )
            (info / "signals" / "2026-07-04.json").write_text(json.dumps([{
                "id": "weekend_policy",
                "date": "2026-07-04 10:00:00",
                "source": "rss:policy",
                "concepts": ["商业航天"],
                "summary_cn": "周末发布商业航天政策。",
            }], ensure_ascii=False), encoding="utf-8")

            store = EventMemoryStore(state, info, market, benchmark_codes=["000905"], retention_trading_days=5)
            summary = store.sync(datetime(2026, 7, 6, 10, 0, tzinfo=LOCAL_TZ))

            self.assertEqual(1, summary["visible_events_count"])
            self.assertIn("weekend_policy", json.loads((state / "events.json").read_text(encoding="utf-8"))["events"])
    def test_cli_evaluate_attaches_visible_event_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            _write_benchmark(market / "d" / "000905.csv", ["2026-07-09", "2026-07-10"])
            (info / "signals" / "2026-07-10.json").write_text(json.dumps([
                {
                    "id": "rocket_success",
                    "date": "2026-07-10 12:25:37",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "industries": ["航空"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "importance": 3,
                    "confidence": 3,
                    "summary_cn": "长征十号乙完成可控回收。",
                },
                {
                    "id": "after_quote_snapshot",
                    "date": "2026-07-10 13:06:00",
                    "source": "tg:Financial_Express",
                    "concepts": ["商业航天"],
                    "summary_cn": "行情快照之后才出现的消息。",
                },
            ], ensure_ascii=False), encoding="utf-8")
            summary_path = root / "summary.json"
            quotes_path = root / "quotes.json"
            output = root / "output.json"
            config = root / "config.json"
            quotes_path.write_text(json.dumps({"timestamp": "2026-07-10T13:05:00+08:00", "quotes": []}), encoding="utf-8")
            summary_path.write_text(json.dumps({
                "themes": [{
                    "theme_id": "theme_space",
                    "name": "商业航天",
                    "state": "seedling",
                    "concepts": ["商业航天"],
                    "industries": ["航空"],
                    "catalyst_count": 0,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            config.write_text(json.dumps({
                "project_root": str(root),
                "market_root": str(market),
                "info_root": str(info),
                "benchmark": {"candidates": ["000905"], "min_rows": 2},
            }, ensure_ascii=False), encoding="utf-8")

            code = main([
                "evaluate",
                "--phase", "intraday",
                "--config", str(config),
                "--input-summary", str(summary_path),
                "--state-root", str(state),
                "--intraday-quotes-json", str(quotes_path),
                "--output", str(output),
            ])

            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(0, code)
            self.assertEqual(1, payload["event_memory"]["visible_events_count"])
            diagnostic = next(row for row in payload["theme_diagnostics"] if row["theme_id"] == "theme_space")
            self.assertIn("news", diagnostic["available_evidence"])
    def test_replay_uses_signal_observation_time_not_later_store_sync_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            _write_benchmark(market / "d" / "000905.csv", ["2026-07-09", "2026-07-10", "2026-07-11"])
            (info / "signals" / "2026-07-10.json").write_text(json.dumps([{
                "id": "rocket_success",
                "date": "2026-07-10 12:25:37",
                "source": "tg:Financial_Express",
                "concepts": ["商业航天"],
                "summary_cn": "长征十号乙完成可控回收。",
            }], ensure_ascii=False), encoding="utf-8")
            store = EventMemoryStore(state, info, market, benchmark_codes=["000905"])
            store.sync(datetime(2026, 7, 11, 10, 0, tzinfo=LOCAL_TZ))

            store.sync(datetime(2026, 7, 10, 13, 5, tzinfo=LOCAL_TZ))
            matches = store.events_for_theme(Theme("space", "商业航天", concepts=["商业航天"]), datetime(2026, 7, 10, 13, 5, tzinfo=LOCAL_TZ))

            self.assertEqual(["rocket_success"], [item["event_id"] for item in matches])
            self.assertEqual("2026-07-10T12:25:37+08:00", matches[0]["first_seen_at"])
    def test_event_memory_can_seed_a_new_market_theme_missing_from_cold_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            state = root / "state"
            (info / "signals").mkdir(parents=True)
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n商业航天,600001,concept\n商业航天,600002,concept\n",
                encoding="utf-8",
            )
            _write_benchmark(market / "d" / "000905.csv", ["2026-07-09", "2026-07-10"])
            _write_benchmark(market / "d" / "600001.csv", ["2026-07-09", "2026-07-10"])
            _write_benchmark(market / "d" / "600002.csv", ["2026-07-09", "2026-07-10"])
            (info / "signals" / "2026-07-10.json").write_text(json.dumps([{
                "id": "rocket_success",
                "date": "2026-07-10 12:25:37",
                "source": "tg:Financial_Express",
                "concepts": ["商业航天"],
                "industries": ["航空"],
                "signal_direction": "bullish",
                "importance": 3,
                "confidence": 3,
                "summary_cn": "长征十号乙完成可控回收。",
                "keywords": ["可回收火箭"],
            }], ensure_ascii=False), encoding="utf-8")
            store = EventMemoryStore(state, info, market, benchmark_codes=["000905"])
            as_of = datetime(2026, 7, 10, 13, 5, tzinfo=LOCAL_TZ)
            store.sync(as_of)
            quotes = [
                {"code": "600001", "available": True, "price": 11.0, "last_close": 10.0, "open": 10.0, "high": 11.0, "low": 10.0, "amount": 5000},
                {"code": "600002", "available": True, "price": 22.0, "last_close": 20.0, "open": 20.0, "high": 22.0, "low": 20.0, "amount": 5000},
            ]

            themes, evidence = themes_and_evidence_from_summary(
                {"as_of": as_of.isoformat(), "themes": []},
                market_root=market,
                benchmark_code="000905",
                intraday_quotes=quotes,
                event_memory_store=store,
                evaluation_as_of=as_of,
            )

            theme = next(item for item in themes if item.name == "商业航天")
            self.assertTrue(theme.theme_id.startswith("event_theme_"))
            self.assertEqual(["600001", "600002"], theme.core_pool)
            self.assertTrue(any(item.evidence_type == "news" for item in evidence[theme.theme_id]))
            self.assertTrue(any(item.evidence_type == "intraday_capital" for item in evidence[theme.theme_id]))
    def test_cli_keeps_event_seeded_new_theme_out_of_formal_buy_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            market = root / "market"
            (info / "signals").mkdir(parents=True)
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n商业航天,600001,concept\n商业航天,600002,concept\n",
                encoding="utf-8",
            )
            _write_benchmark(market / "d" / "000905.csv", ["2026-07-09", "2026-07-10"])
            _write_benchmark(market / "d" / "600001.csv", ["2026-07-09", "2026-07-10"])
            _write_benchmark(market / "d" / "600002.csv", ["2026-07-09", "2026-07-10"])
            (info / "signals" / "2026-07-10.json").write_text(json.dumps([{
                "id": "rocket_success", "date": "2026-07-10 12:25:37", "source": "tg:test",
                "concepts": ["商业航天"], "signal_direction": "bullish", "importance": 3, "confidence": 3,
                "summary_cn": "长征十号乙完成可控回收。",
            }], ensure_ascii=False), encoding="utf-8")
            summary = root / "summary.json"
            quotes = root / "quotes.json"
            config = root / "config.json"
            output = root / "output.json"
            summary.write_text(json.dumps({"as_of": "2026-07-10T13:05:00+08:00", "themes": []}), encoding="utf-8")
            quotes.write_text(json.dumps([
                {"code": "600001", "available": True, "price": 11.0, "last_close": 10.0, "open": 10.0, "high": 11.0, "low": 10.0, "amount": 5000},
                {"code": "600002", "available": True, "price": 22.0, "last_close": 20.0, "open": 20.0, "high": 22.0, "low": 20.0, "amount": 5000},
            ]), encoding="utf-8")
            config.write_text(json.dumps({
                "project_root": str(root), "market_root": str(market), "info_root": str(info),
                "benchmark": {"candidates": ["000905"], "min_rows": 2},
            }), encoding="utf-8")

            main(["evaluate", "--phase", "intraday", "--config", str(config), "--input-summary", str(summary), "--intraday-quotes-json", str(quotes), "--output", str(output)])
            payload = json.loads(output.read_text(encoding="utf-8"))

            self.assertEqual([], payload["signals"])
            reminder = next(row for row in payload["signal_candidates"] if row.get("candidate_type") == "theme_discovery")
            self.assertTrue(reminder["theme_id"].startswith("event_theme_"))
            self.assertEqual("WATCH", reminder["signal_type"])
            self.assertIn(reminder["priority"], {"P2", "P4"})
    def test_fast_fetch_uses_one_global_watermark_and_does_not_refetch_fresh_window(self):
        class FakeCoordinator(FastNewsFetchCoordinator):
            def __init__(self, project_root):
                super().__init__(project_root, {
                    "live_news": {
                        "fast_fetch_enabled": True,
                        "min_fetch_interval_seconds": 90,
                    }
                })
                self.calls = []

            def _run_fetch(self, start, end):
                self.calls.append((start, end))
                return {"status": "ok", "messages_count": 2, "added_count": 1}

        with tempfile.TemporaryDirectory() as tmp:
            coordinator = FakeCoordinator(Path(tmp))
            first = coordinator.maybe_fetch(True, datetime(2026, 7, 10, 13, 0, tzinfo=LOCAL_TZ))
            second = coordinator.maybe_fetch(True, datetime(2026, 7, 10, 13, 1, tzinfo=LOCAL_TZ))

            watermark = json.loads(coordinator.watermark_path.read_text(encoding="utf-8"))
            self.assertEqual("ok", first["status"])
            self.assertEqual("fresh", second["status"])
            self.assertEqual(1, len(coordinator.calls))
            self.assertEqual("2026-07-10T13:00:00+08:00", watermark["global_last_success_at"])
            self.assertLess(coordinator.calls[0][0], coordinator.calls[0][1])

if __name__ == "__main__":
    unittest.main()
