import io
import json
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from themeflow.cli import main
from themeflow.core.archive import atomic_write_json
from themeflow.market.tdx_live import TdxLive
from themeflow.notify.telegram_bot import TelegramBot


class IntegrationTests(unittest.TestCase):
    def test_tdx_server_refresh_cli_prints_refresh_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "pool.json"
            output = io.StringIO()
            with patch(
                "themeflow.cli.refresh_server_pool",
                return_value={"status": "ready", "mode": "full", "active_count": 3, "state_path": str(state_path)},
            ) as refresh:
                with redirect_stdout(output):
                    code = main(["tdx-server-refresh", "--mode", "full", "--state-path", str(state_path)])

        self.assertEqual(0, code)
        self.assertEqual("ready", json.loads(output.getvalue())["status"])
        self.assertEqual("full", refresh.call_args.kwargs["mode"])

    def test_tdx_live_dry_run_reports_unavailable_without_crashing(self):
        live = TdxLive(dry_run=True)
        self.assertEqual(live.realtime_quote(["000001"])[0]["code"], "000001")
        self.assertTrue(live.realtime_quote(["000001"])[0]["dry_run"])

    def test_tdx_live_normalizes_quotes_from_injected_client(self):
        class FakeClient:
            def quotes(self, symbol):
                return [
                    {"code": "000001", "price": 12.3, "last_close": 12.0, "open": 12.1, "high": 12.5, "low": 12.0, "vol": 1000, "amount": 12300}
                ]

        live = TdxLive(client_factory=lambda: FakeClient())
        quote = live.realtime_quote(["000001"])[0]

        self.assertTrue(quote["available"])
        self.assertEqual(quote["code"], "000001")
        self.assertEqual(quote["price"], 12.3)
        self.assertAlmostEqual(quote["change_pct"], 0.025)

    def test_tdx_live_falls_back_to_pytdx_when_mootdx_returns_empty(self):
        mootdx_module = types.ModuleType("mootdx")
        mootdx_quotes_module = types.ModuleType("mootdx.quotes")

        class EmptyMootdxClient:
            def quotes(self, symbol):
                return []

        class FakeQuotes:
            @staticmethod
            def factory(market="std"):
                return EmptyMootdxClient()

        mootdx_quotes_module.Quotes = FakeQuotes
        mootdx_module.quotes = mootdx_quotes_module

        pytdx_module = types.ModuleType("pytdx")
        pytdx_hq_module = types.ModuleType("pytdx.hq")

        class FakeTdxHqApi:
            def connect(self, ip, port, time_out=3):
                self.server = (ip, port, time_out)
                return True

            def get_security_quotes(self, symbols):
                self.symbols = symbols
                return [
                    {"code": "000001", "price": 12.3, "last_close": 12.0},
                    {"code": "600000", "price": 10.5, "last_close": 10.0},
                ]

            def disconnect(self):
                return None

        pytdx_hq_module.TdxHq_API = FakeTdxHqApi
        pytdx_module.hq = pytdx_hq_module

        with patch.dict(
            sys.modules,
            {
                "mootdx": mootdx_module,
                "mootdx.quotes": mootdx_quotes_module,
                "pytdx": pytdx_module,
                "pytdx.hq": pytdx_hq_module,
            },
        ):
            quotes = TdxLive(tdx_servers=[("127.0.0.1", 7709)]).realtime_quote(["000001", "600000"])

        self.assertTrue(all(row["available"] for row in quotes))
        self.assertEqual([row["code"] for row in quotes], ["000001", "600000"])
        self.assertAlmostEqual(quotes[1]["change_pct"], 0.05)

    def test_tdx_live_chunks_pytdx_quote_requests_to_protocol_limit(self):
        mootdx_module = types.ModuleType("mootdx")
        mootdx_quotes_module = types.ModuleType("mootdx.quotes")

        class EmptyMootdxClient:
            def quotes(self, symbol):
                return []

        class FakeQuotes:
            @staticmethod
            def factory(market="std"):
                return EmptyMootdxClient()

        mootdx_quotes_module.Quotes = FakeQuotes
        mootdx_module.quotes = mootdx_quotes_module

        pytdx_module = types.ModuleType("pytdx")
        pytdx_hq_module = types.ModuleType("pytdx.hq")

        class FakeTdxHqApi:
            calls = []

            def connect(self, ip, port, time_out=3):
                return True

            def get_security_quotes(self, symbols):
                FakeTdxHqApi.calls.append(list(symbols))
                if len(symbols) > 80:
                    return []
                return [{"code": code, "price": 10.0, "last_close": 9.5} for _, code in symbols]

            def disconnect(self):
                return None

        pytdx_hq_module.TdxHq_API = FakeTdxHqApi
        pytdx_module.hq = pytdx_hq_module
        codes = [f"{index:06d}" for index in range(1, 206)]

        with patch.dict(
            sys.modules,
            {
                "mootdx": mootdx_module,
                "mootdx.quotes": mootdx_quotes_module,
                "pytdx": pytdx_module,
                "pytdx.hq": pytdx_hq_module,
            },
        ):
            quotes = TdxLive(tdx_servers=[("127.0.0.1", 7709)]).realtime_quote(codes)

        self.assertEqual([len(call) for call in FakeTdxHqApi.calls], [80, 80, 45])
        self.assertEqual(len(quotes), 205)
        self.assertTrue(all(row["available"] for row in quotes))

    def test_tdx_live_pytdx_provider_skips_mootdx_client(self):
        mootdx_module = types.ModuleType("mootdx")
        mootdx_quotes_module = types.ModuleType("mootdx.quotes")

        class ExplodingQuotes:
            @staticmethod
            def factory(market="std"):
                raise AssertionError("mootdx should not be used")

        mootdx_quotes_module.Quotes = ExplodingQuotes
        mootdx_module.quotes = mootdx_quotes_module

        pytdx_module = types.ModuleType("pytdx")
        pytdx_hq_module = types.ModuleType("pytdx.hq")

        class FakeTdxHqApi:
            def connect(self, ip, port, time_out=3):
                return True

            def get_security_quotes(self, symbols):
                return [{"code": code, "price": 10.0, "last_close": 9.5} for _, code in symbols]

            def disconnect(self):
                return None

        pytdx_hq_module.TdxHq_API = FakeTdxHqApi
        pytdx_module.hq = pytdx_hq_module

        with patch.dict(
            sys.modules,
            {
                "mootdx": mootdx_module,
                "mootdx.quotes": mootdx_quotes_module,
                "pytdx": pytdx_module,
                "pytdx.hq": pytdx_hq_module,
            },
        ):
            quotes = TdxLive(tdx_servers=[("127.0.0.1", 7709)], provider="pytdx").realtime_quote(["000001"])

        self.assertTrue(quotes[0]["available"])

    def test_tdx_live_splits_empty_pytdx_batches_and_keeps_partial_quotes(self):
        mootdx_module = types.ModuleType("mootdx")
        mootdx_quotes_module = types.ModuleType("mootdx.quotes")

        class EmptyMootdxClient:
            def quotes(self, symbol):
                return []

        class FakeQuotes:
            @staticmethod
            def factory(market="std"):
                return EmptyMootdxClient()

        mootdx_quotes_module.Quotes = FakeQuotes
        mootdx_module.quotes = mootdx_quotes_module

        pytdx_module = types.ModuleType("pytdx")
        pytdx_hq_module = types.ModuleType("pytdx.hq")

        class FakeTdxHqApi:
            calls = []

            def connect(self, ip, port, time_out=3):
                return True

            def get_security_quotes(self, symbols):
                FakeTdxHqApi.calls.append(list(symbols))
                codes = [code for _, code in symbols]
                if len(symbols) == 80 or "000076" in codes:
                    return []
                return [{"code": code, "price": 10.0, "last_close": 9.5} for code in codes]

            def disconnect(self):
                return None

        pytdx_hq_module.TdxHq_API = FakeTdxHqApi
        pytdx_module.hq = pytdx_hq_module
        codes = [f"{index:06d}" for index in range(1, 81)]

        with patch.dict(
            sys.modules,
            {
                "mootdx": mootdx_module,
                "mootdx.quotes": mootdx_quotes_module,
                "pytdx": pytdx_module,
                "pytdx.hq": pytdx_hq_module,
            },
        ):
            quotes = TdxLive(tdx_servers=[("127.0.0.1", 7709)]).realtime_quote(codes)

        self.assertIn(80, [len(call) for call in FakeTdxHqApi.calls])
        self.assertIn(40, [len(call) for call in FakeTdxHqApi.calls])
        self.assertIn(1, [len(call) for call in FakeTdxHqApi.calls])
        self.assertEqual(sum(1 for row in quotes if row.get("available")), 79)
        self.assertFalse(quotes[75]["available"])

    def test_tdx_live_reports_all_pytdx_servers_when_connect_fails(self):
        mootdx_module = types.ModuleType("mootdx")
        mootdx_quotes_module = types.ModuleType("mootdx.quotes")

        class EmptyMootdxClient:
            def quotes(self, symbol):
                return []

        class FakeQuotes:
            @staticmethod
            def factory(market="std"):
                return EmptyMootdxClient()

        mootdx_quotes_module.Quotes = FakeQuotes
        mootdx_module.quotes = mootdx_quotes_module

        pytdx_module = types.ModuleType("pytdx")
        pytdx_hq_module = types.ModuleType("pytdx.hq")

        class FailingTdxHqApi:
            def connect(self, ip, port, time_out=3):
                return False

        pytdx_hq_module.TdxHq_API = FailingTdxHqApi
        pytdx_module.hq = pytdx_hq_module
        servers = [(f"10.0.0.{index}", 7709) for index in range(1, 7)]

        with patch.dict(
            sys.modules,
            {
                "mootdx": mootdx_module,
                "mootdx.quotes": mootdx_quotes_module,
                "pytdx": pytdx_module,
                "pytdx.hq": pytdx_hq_module,
            },
        ):
            quotes = TdxLive(tdx_servers=servers).realtime_quote(["000001"])

        reason = quotes[0]["reason"]
        self.assertIn("mootdx quote not returned", reason)
        self.assertIn("10.0.0.1:7709", reason)
        self.assertIn("10.0.0.6:7709", reason)

    def test_tdx_live_prefers_active_pool_when_no_explicit_servers(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "pool.json"
            atomic_write_json(
                state_path,
                {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "active_servers": [{"ip": "10.0.0.11", "port": 7709, "quote_ok": True}],
                },
            )

            servers = TdxLive(server_pool_path=state_path)._tdx_servers()

        self.assertEqual(("10.0.0.11", 7709), servers[0])

    def test_tdx_live_explicit_servers_bypass_runtime_pool(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "pool.json"
            atomic_write_json(
                state_path,
                {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "active_servers": [{"ip": "10.0.0.11", "port": 7709, "quote_ok": True}],
                },
            )

            servers = TdxLive(tdx_servers=[("10.0.0.99", 7709)], server_pool_path=state_path)._tdx_servers()

        self.assertEqual((("10.0.0.99", 7709),), servers)

    def test_tdx_live_keeps_stale_pool_as_last_resort_after_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "pool.json"
            atomic_write_json(
                state_path,
                {
                    "generated_at": "2000-01-01T00:00:00+00:00",
                    "active_servers": [{"ip": "10.0.0.11", "port": 7709, "quote_ok": True}],
                },
            )

            servers = TdxLive(server_pool_path=state_path)._tdx_servers()

        self.assertIn(("10.0.0.11", 7709), servers)
        self.assertGreater(servers.index(("10.0.0.11", 7709)), 0)

    def test_tdx_live_rotates_default_servers_by_batch_codes(self):
        live = TdxLive(tdx_servers=[("10.0.0.1", 7709), ("10.0.0.2", 7709), ("10.0.0.3", 7709)])

        first = live._rotated_tdx_servers(["000001"])
        second = live._rotated_tdx_servers(["000002"])

        self.assertNotEqual(first, second)
        self.assertEqual({("10.0.0.1", 7709), ("10.0.0.2", 7709), ("10.0.0.3", 7709)}, set(first))
        self.assertEqual({("10.0.0.1", 7709), ("10.0.0.2", 7709), ("10.0.0.3", 7709)}, set(second))

    def test_tdx_live_spreads_sequential_quote_batches_across_multiple_servers(self):
        live = TdxLive(tdx_servers=[(f"10.0.0.{index}", 7709) for index in range(1, 9)])
        first_servers = {
            live._rotated_tdx_servers([f"{code:06d}" for code in range(start, start + 80)])[0]
            for start in range(1, 641, 80)
        }

        self.assertGreaterEqual(len(first_servers), 4)

    def test_tdx_live_normalizes_minute_bars_from_injected_client(self):
        class FakeClient:
            def bars(self, symbol, count=240):
                return [
                    {"datetime": "2026-06-15 09:31", "open": 10, "close": 10.5, "high": 10.6, "low": 9.9, "vol": 100, "amount": 1050}
                ]

        live = TdxLive(client_factory=lambda: FakeClient())
        bars = live.minute_bars("000001", count=1)

        self.assertEqual(bars[0]["code"], "000001")
        self.assertEqual(bars[0]["close"], 10.5)
        self.assertTrue(bars[0]["available"])

    def test_telegram_bot_dry_run_returns_payload(self):
        bot = TelegramBot("token", "chat", dry_run=True)
        payload = bot.send("hello")
        self.assertEqual(payload["text"], "hello")
        self.assertTrue(payload["dry_run"])

    def test_cli_human_record_appends_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "human.jsonl"
            code = main(["human-record", "--ledger", str(ledger), "--action", "approve_signal", "--theme-id", "t1", "--signal-id", "s1", "--reason", "ok", "--operator", "me"])
            self.assertEqual(code, 0)
            row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["action"], "approve_signal")


if __name__ == "__main__":
    unittest.main()
