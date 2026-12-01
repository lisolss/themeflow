from pathlib import Path
import json
import tempfile
import unittest
from datetime import datetime, timezone

from themeflow.core.archive import atomic_write_json
from themeflow.market.tdx_server_pool import (
    _validate_probe_quotes,
    collect_candidates,
    load_active_servers,
    probe_server,
    refresh_server_pool,
)


class QuoteOnlyApi:
    bar_calls = 0

    def connect(self, ip, port, time_out):
        return True

    def get_security_quotes(self, symbols):
        return [
            {"code": "000001", "price": 10.0, "last_close": 9.9},
            {"code": "600519", "price": 1500.0, "last_close": 1490.0},
        ]

    def get_security_bars(self, category, market, code, start, count):
        type(self).bar_calls += 1
        return []

    def disconnect(self):
        return None


class PartialQuoteApi(QuoteOnlyApi):
    def get_security_quotes(self, symbols):
        return [{"code": "000001", "price": 10.0, "last_close": 9.9}]


class ValidFullApi(QuoteOnlyApi):
    def get_security_bars(self, category, market, code, start, count):
        type(self).bar_calls += 1
        return [{"datetime": "2026-07-24", "close": 10.0}]


class TdxServerPoolTests(unittest.TestCase):
    def test_collect_candidates_deduplicates_prior_sources_and_bootstrap(self):
        candidates = collect_candidates(
            prior=[("10.0.0.1", 7709), ("10.0.0.2", 7709)],
            sources=[
                [("10.0.0.2", 7709), ("10.0.0.3", 7709)],
                [("10.0.0.3", 7709), ("10.0.0.4", 7709)],
            ],
            bootstrap=[("10.0.0.4", 7709)],
        )

        self.assertEqual(
            [("10.0.0.1", 7709), ("10.0.0.2", 7709), ("10.0.0.3", 7709), ("10.0.0.4", 7709)],
            candidates,
        )

    def test_load_active_servers_ignores_invalid_and_stale_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tdx_server_pool.json"
            atomic_write_json(
                path,
                {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "active_servers": [
                        {"ip": "1.2.3.4", "port": 7709, "quote_ok": True},
                        {"ip": "bad", "port": "x", "quote_ok": True},
                        {"ip": "1.2.3.5", "port": 7709, "quote_ok": False},
                    ],
                },
            )
            self.assertEqual([("1.2.3.4", 7709)], load_active_servers(path))

            atomic_write_json(
                path,
                {
                    "generated_at": "2000-01-01T00:00:00+00:00",
                    "active_servers": [{"ip": "1.2.3.4", "port": 7709, "quote_ok": True}],
                },
            )
            self.assertEqual([], load_active_servers(path))

    def test_full_probe_rejects_valid_quotes_when_daily_bar_is_empty(self):
        row = probe_server(("10.0.0.1", 7709), mode="full", api_factory=QuoteOnlyApi, timeout_seconds=0.1)

        self.assertFalse(row["healthy"])
        self.assertTrue(row["quote_ok"])
        self.assertFalse(row["bars_ok"])
        self.assertEqual("empty_bars", row["error"])

    def test_active_probe_does_not_call_bars_and_accepts_valid_quotes(self):
        QuoteOnlyApi.bar_calls = 0
        row = probe_server(("10.0.0.1", 7709), mode="active", api_factory=QuoteOnlyApi, timeout_seconds=0.1)

        self.assertTrue(row["healthy"])
        self.assertTrue(row["quote_ok"])
        self.assertIsNone(row["bars_ok"])
        self.assertEqual(0, QuoteOnlyApi.bar_calls)

    def test_probe_rejects_partial_quote_payload(self):
        row = probe_server(("10.0.0.1", 7709), mode="active", api_factory=PartialQuoteApi, timeout_seconds=0.1)

        self.assertFalse(row["healthy"])
        self.assertEqual("partial_quotes", row["error"])

    def test_refresh_keeps_last_good_active_servers_when_no_endpoint_is_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "pool.json"
            history_path = root / "history.jsonl"
            atomic_write_json(
                state_path,
                {
                    "schema_version": 1,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "active_servers": [{"ip": "1.2.3.4", "port": 7709, "quote_ok": True}],
                },
            )

            result = refresh_server_pool(
                mode="full",
                state_path=state_path,
                history_path=history_path,
                candidates=[("10.0.0.1", 7709)],
                probe=lambda endpoint, mode: {
                    "ip": endpoint[0],
                    "port": endpoint[1],
                    "healthy": False,
                    "quote_ok": False,
                    "bars_ok": False,
                    "error": "empty_quotes",
                    "latency_ms": 1.0,
                },
            )

            self.assertEqual("failed", result["status"])
            self.assertEqual([("1.2.3.4", 7709)], load_active_servers(state_path))
            self.assertEqual(1, len(history_path.read_text(encoding="utf-8").splitlines()))

    def test_refresh_assigns_primary_hot_standby_and_reserve_by_latency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "pool.json"
            latency_by_ip = {"10.0.0.1": 40.0, "10.0.0.2": 10.0, "10.0.0.3": 20.0, "10.0.0.4": 30.0}

            result = refresh_server_pool(
                mode="full",
                state_path=state_path,
                history_path=root / "history.jsonl",
                candidates=[(ip, 7709) for ip in latency_by_ip],
                active_limit=4,
                probe=lambda endpoint, mode: {
                    "ip": endpoint[0],
                    "port": endpoint[1],
                    "healthy": True,
                    "quote_ok": True,
                    "bars_ok": True,
                    "latency_ms": latency_by_ip[endpoint[0]],
                },
            )

            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual("ready", result["status"])
            self.assertEqual(
                ["primary", "hot_standby", "hot_standby", "reserve"],
                [row["role"] for row in state["active_servers"]],
            )
            self.assertEqual(
                ["10.0.0.2", "10.0.0.3", "10.0.0.4", "10.0.0.1"],
                [row["ip"] for row in state["active_servers"]],
            )

    def test_validate_probe_quotes_accepts_call_auction_zero_price_with_valid_last_close(self):
        auction_rows = [
            {"code": "000001", "price": 0.0, "last_close": 10.5, "bid1": 10.6, "ask1": 10.6},
            {"code": "600519", "price": 0.0, "last_close": 1500.0, "bid1": 1505.0, "ask1": 1505.0},
        ]
        self.assertEqual("", _validate_probe_quotes(auction_rows))
        pre_open_rows = [
            {"code": "000001", "price": 0.0, "last_close": 10.5},
            {"code": "600519", "price": 0.0, "last_close": 1500.0},
        ]
        self.assertEqual(
            "",
            _validate_probe_quotes(pre_open_rows, now=datetime(2026, 11, 20, 9, 20, tzinfo=timezone.utc)),
        )
        self.assertEqual(
            "invalid_quote_values",
            _validate_probe_quotes(pre_open_rows, now=datetime(2026, 11, 20, 14, 0, tzinfo=timezone.utc)),
        )


if __name__ == "__main__":
    unittest.main()
