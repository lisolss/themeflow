import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from themeflow.gui.server import ThemeFlowGuiServer
from themeflow.gui import service as gui_service
from themeflow.gui.service import (
    GuiAdaptiveBacktestService,
    GuiConfigStore,
    GuiDashboardService,
    GuiHumanReviewService,
    GuiLLMConfigStore,
    GuiLLMReviewService,
    GuiMarketRadarService,
    GuiTaskArtifactService,
    GuiTaskManager,
    GuiTaskRegistry,
    GuiSystemStatusService,
    GuiThemeDetailService,
    LOCAL_TZ,
    append_development_log,
    _scheduler_health,
    _intraday_outputs_health,
)


class GuiServiceTests(unittest.TestCase):
    def test_gui_strict_jsonl_rejects_partial_rows(self):
        reader = getattr(gui_service, "_read_jsonl_stable", None)
        self.assertIsNotNone(reader, "_read_jsonl_stable must exist")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.jsonl"
            path.write_text('{"signal_id":"s1"}\n{"signal_id":', encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "signals_jsonl_unreadable"):
                reader(path)

    def test_second_wave_signal_query_reads_materialized_snapshot_without_recomputing(self):
        service_class = getattr(gui_service, "GuiSignalService")
        runtime_paths_class = getattr(__import__("themeflow.second_wave.materialized", fromlist=["SecondWaveRuntimePaths"]), "SecondWaveRuntimePaths")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            paths = runtime_paths_class.for_project(root)
            paths.root.mkdir(parents=True)
            paths.latest.write_text(json.dumps({
                "schema_version": 1,
                "status": "ready",
                "generated_at": "2026-07-14T10:00:10+08:00",
                "source_as_of": "2026-07-14T10:00:00+08:00",
                "next_refresh_at": "2026-07-14T10:05:00+08:00",
                "source_revision": {"date": "2026-07-14", "slot": "10-00", "path": "run-1", "revision": "r1"},
                "input_count": 2,
                "selected_count": 1,
                "rows": [{"signal_id": "sw1", "theme_id": "t1", "priority": "P1", "ranking_score": 0.9}],
            }, ensure_ascii=False), encoding="utf-8")

            with patch.object(gui_service.GuiSecondWaveBacktestService, "_current_screening_source", side_effect=AssertionError("must not recompute")):
                result = service_class(root, config_path).query(source="second_wave", priority="ALL", page=1, page_size=50)

            self.assertEqual([row["signal_id"] for row in result["rows"]], ["sw1"])
            self.assertEqual(result["source_revision"]["revision"], "r1")
            self.assertEqual(result["snapshot_status"], "ready")
            self.assertEqual(result["snapshot_input_count"], 2)
            self.assertEqual(result["snapshot_selected_count"], 1)
            self.assertEqual(result["source_as_of"], "2026-07-14T10:00:00+08:00")
    def test_second_wave_backtest_latest_uses_materialized_active_screening(self):
        service_class = gui_service.GuiSecondWaveBacktestService
        runtime_paths_class = getattr(__import__("themeflow.second_wave.materialized", fromlist=["SecondWaveRuntimePaths"]), "SecondWaveRuntimePaths")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text("{}", encoding="utf-8")
            paths = runtime_paths_class.for_project(root)
            paths.root.mkdir(parents=True)
            paths.latest.write_text(json.dumps({
                "status": "ready",
                "generated_at": "2026-07-14T10:00:10+08:00",
                "source_revision": {"revision": "r1"},
                "profile_name": "active_registry",
                "params_hash": "p1",
                "input_count": 2,
                "selected_count": 1,
                "rejected_by": {"score": 1},
                "rejected_by_primary": {"score": 1},
                "rows": [{"signal_id": "sw1", "theme_id": "t1", "priority": "P1"}],
            }), encoding="utf-8")
            service = service_class(root, config_path)

            with patch.object(service, "_active_params", return_value={"accepted": True, "params": {"threshold": 1}, "payload": {}, "source_path": None}), patch.object(service, "_current_screening_source", side_effect=AssertionError("must not recompute")):
                result = service.latest()

            self.assertEqual(result["active_screening"]["selected_count"], 1)
            self.assertEqual(result["active_screening"]["source"]["revision"], "r1")
    def test_signal_service_filters_before_pagination_without_fifty_row_truncation(self):
        service_class = getattr(gui_service, "GuiSignalService", None)
        self.assertIsNotNone(service_class, "GuiSignalService must exist")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            day = reports / "daily" / "2026-07-13"
            day.mkdir(parents=True)
            (day / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"code": "000905", "ok": True}}),
                encoding="utf-8",
            )
            rows = [
                {
                    "signal_id": f"p4-{index}",
                    "theme_id": f"t4-{index}",
                    "priority": "P4",
                    "triggered_at": f"2026-07-13T09:{index % 60:02d}:00+08:00",
                }
                for index in range(50)
            ] + [
                {
                    "signal_id": f"p1-{index}",
                    "theme_id": f"t1-{index}",
                    "priority": "P1",
                    "triggered_at": f"2026-07-13T10:{index:02d}:00+08:00",
                }
                for index in range(30)
            ]
            signals_path = day / "signals.jsonl"
            signals_path.write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                encoding="utf-8",
            )

            first = service_class(root, config_path).query(
                source="official", priority="P1", page=1, page_size=20
            )
            second = service_class(root, config_path).query(
                source="official", priority="P1", page=2, page_size=20
            )

            self.assertEqual(80, first["total_count"])
            self.assertEqual(30, first["filtered_count"])
            self.assertEqual(20, len(first["rows"]))
            self.assertEqual(10, len(second["rows"]))
            self.assertTrue(all(row["priority"] == "P1" for row in first["rows"] + second["rows"]))
            dashboard = GuiDashboardService(root, config_path).dashboard()
            self.assertEqual(80, dashboard["signals_count"])
            self.assertEqual(
                dashboard["active_signal_source"]["revision"],
                first["source_revision"]["revision"],
            )

    def test_dashboard_skips_unreadable_or_future_polluted_daily_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")

            valid = reports / "daily" / "2026-06-17"
            valid.mkdir(parents=True)
            (valid / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "benchmark_status": {"code": "000905", "ok": True, "expected_latest_date": "2026-06-17"},
                    "market_attention": {"market_attention_state": "rotating"},
                    "signals": [{"signal_id": "valid", "theme_id": "t1", "theme_name": "MLCC", "priority": "P1"}],
                }),
                encoding="utf-8",
            )
            (valid / "signals.jsonl").write_text(
                json.dumps({"signal_id": "valid", "theme_id": "t1", "theme_name": "MLCC", "priority": "P1"}) + "\n",
                encoding="utf-8",
            )

            future_polluted = reports / "daily" / "2026-06-18"
            future_polluted.mkdir(parents=True)
            (future_polluted / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"code": "000905", "ok": False, "expected_latest_date": "2099-01-01"}}),
                encoding="utf-8",
            )

            unreadable = reports / "daily" / "2026-06-19"
            unreadable.mkdir(parents=True)
            (unreadable / "snapshot_pre_market.json").write_text("{not valid json", encoding="utf-8")

            dashboard = GuiDashboardService(root, config_path).dashboard()

            self.assertEqual("2026-06-17", dashboard["latest_daily"]["date"])
            self.assertEqual(1, dashboard["signals_count"])
            self.assertTrue(dashboard["latest_daily"]["data_quality"]["valid"])
            skipped = {item["date"]: item for item in dashboard["latest_daily"]["skipped_reports"]}
            self.assertIn("snapshot_unreadable", skipped["2026-06-19"]["reasons"])
            self.assertIn("future_expected_latest_date", skipped["2026-06-18"]["reasons"])

    def test_dashboard_reads_latest_daily_and_intraday_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({"reports_root": str(root / "reports"), "market_root": "F:/m", "info_root": "F:/i"}),
                encoding="utf-8",
            )
            daily = root / "reports" / "daily" / "2026-06-16"
            daily.mkdir(parents=True)
            (daily / "report.md").write_text("# daily report", encoding="utf-8")
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "phase": "pre_market",
                    "status": "evaluated",
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["MLCC"],
                        "blocked_themes": ["光模块", "CPU"],
                    },
                    "benchmark_status": {"code": "000905", "ok": True},
                    "signal_diagnostics": {
                        "candidate_signals_count": 34,
                        "emitted_signals_count": 7,
                        "deduped_signals_count": 27,
                        "missing_evidence_themes_count": 128,
                        "blocked_themes_count": 415,
                    },
                    "signal_candidates": [
                        {
                            "theme_id": "t_copper",
                            "theme_name": "scarce_resources",
                            "subtheme_signature": "industry:copper|concept:scarce_resources",
                            "emitted": True,
                        }
                    ],
                    "theme_diagnostics": [
                        {
                            "theme_id": "t_robot",
                            "theme_name": "physical_ai",
                            "status": "missing_evidence",
                            "missing_evidence": ["breadth"],
                        }
                    ],
                    "theme_discovery": {
                        "generated_at": "2026-06-16T10:30:00+08:00",
                        "new_theme_candidates": [{"theme_id": "t_space"}],
                        "second_wave_candidates": [{"theme_id": "t_mlcc"}],
                        "capital_only_candidates": [{"theme_id": "t_bank"}],
                        "event_capital_candidates": [{"theme_id": "t_space"}],
                    },
                    "event_memory": {"visible_events_count": 88, "latest_event_at": "2026-06-16T10:25:00+08:00"},
                    "news_fetch": {"status": "fresh", "last_success_at": "2026-06-16T10:29:00+08:00"},
                }),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "t1",
                    "theme_name": "MLCC",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "ranking_score": 0.82,
                    "why_now": "涨价催化且资金确认",
                    "leader_pool": ["000001"],
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            intraday = root / "reports" / "intraday" / "2026-06-16" / "10-30"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text(json.dumps({"phase": "intraday", "status": "evaluated"}), encoding="utf-8")
            (intraday / "intraday_quotes.json").write_text(json.dumps({"available_count": 88, "requested_count": 100}), encoding="utf-8")

            dashboard = GuiDashboardService(root, config_path).dashboard()

            self.assertEqual("2026-06-16", dashboard["latest_daily"]["date"])
            self.assertEqual("10-30", dashboard["latest_intraday"]["slot"])
            self.assertEqual("rotating", dashboard["attention"]["state"])
            self.assertEqual("000905", dashboard["benchmark"]["code"])
            self.assertEqual(1, dashboard["signals_count"])
            self.assertEqual("MLCC", dashboard["signals"][0]["theme_name"])
            self.assertEqual(88, dashboard["quote_status"]["available_count"])
            self.assertEqual(34, dashboard["signal_diagnostics"]["candidate_signals_count"])
            self.assertEqual(27, dashboard["signal_diagnostics"]["deduped_signals_count"])
            self.assertEqual("t_copper", dashboard["signal_candidates"][0]["theme_id"])
            self.assertEqual("t_robot", dashboard["theme_diagnostics"][0]["theme_id"])
            self.assertEqual(1, dashboard["theme_discovery"]["new_theme_count"])
            self.assertEqual(1, dashboard["theme_discovery"]["second_wave_count"])
            self.assertEqual(88, dashboard["event_memory"]["visible_events_count"])
            self.assertEqual("fresh", dashboard["news_fetch"]["status"])

    def test_dashboard_prefers_latest_intraday_market_state_while_preserving_daily_formal_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-07-10"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(json.dumps({
                "market_attention": {"leading_themes": ["AIGC概念"], "theme_rank": [{"rank": 1, "name": "AIGC概念"}]},
                "signal_candidates": [{"theme_id": "formal_daily", "theme_name": "陶瓷", "signal_type": "WATCH", "priority": "P4"}],
            }, ensure_ascii=False), encoding="utf-8")
            (daily / "signals.jsonl").write_text(json.dumps({
                "signal_id": "daily_signal", "theme_id": "formal_daily", "theme_name": "陶瓷", "signal_type": "WATCH", "priority": "P4",
            }, ensure_ascii=False) + "\n", encoding="utf-8")
            intraday = reports / "intraday" / "2026-07-10" / "14-50"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text(json.dumps({
                "market_attention": {"leading_themes": ["商业航天"], "theme_rank": [{"rank": 1, "name": "商业航天"}]},
                "signals": [],
                "signal_candidates": [{
                    "theme_id": "event_theme_space", "theme_name": "商业航天", "candidate_type": "theme_discovery",
                    "signal_source": "theme_discovery", "signal_type": "WATCH", "priority": "P4",
                }],
                "signal_diagnostics": {"discovery_reminders_count": 1},
                "theme_discovery": {"new_theme_candidates": [{"theme_id": "event_theme_space"}], "second_wave_candidates": []},
                "event_memory": {"visible_events_count": 100},
                "news_fetch": {"status": "disabled"},
            }, ensure_ascii=False), encoding="utf-8")

            dashboard = GuiDashboardService(root, config_path).dashboard()
            radar = GuiMarketRadarService(root, config_path).radar()

            self.assertEqual("daily_signal", dashboard["signals"][0]["signal_id"])
            self.assertEqual(["商业航天"], dashboard["attention"]["leading_themes"])
            self.assertEqual("14-50", dashboard["market_state_source"]["slot"])
            self.assertTrue(dashboard["market_state_source"]["revision"])
            self.assertEqual(dashboard["market_state_source"]["revision"], radar["source"]["revision"])
            self.assertEqual({"formal_daily", "event_theme_space"}, {row["theme_id"] for row in dashboard["signal_candidates"]})
            self.assertEqual(1, dashboard["theme_discovery"]["new_theme_count"])
            self.assertEqual(100, dashboard["event_memory"]["visible_events_count"])

    def test_current_formal_signals_are_shared_by_dashboard_radar_and_theme_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            daily_snapshot = {
                "phase": "pre_market",
                "status": "evaluated",
                "market_attention": {
                    "market_attention_state": "rotating",
                    "theme_rank": [{"rank": 1, "name": "机器人", "score": 0.9, "share": 0.9}],
                },
                "benchmark_status": {"code": "000905", "ok": True},
            }
            daily_signal = {
                "signal_id": "daily_p1",
                "theme_id": "theme_robot",
                "theme_name": "机器人",
                "display_name": "机器人 / 盘前",
                "priority": "P1",
                "signal_type": "BUY",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-17T09:20:00+08:00",
                "ranking_score": 0.81,
            }
            (daily / "snapshot_pre_market.json").write_text(json.dumps(daily_snapshot, ensure_ascii=False), encoding="utf-8")
            (daily / "signals.jsonl").write_text(json.dumps(daily_signal, ensure_ascii=False) + "\n", encoding="utf-8")
            slot = reports / "intraday" / "2026-06-17" / "10-30"
            slot.mkdir(parents=True)
            intraday_snapshot = {
                "phase": "intraday",
                "status": "evaluated",
                "market_attention": {
                    "market_attention_state": "rotating",
                    "theme_rank": [{"rank": 1, "name": "机器人", "score": 0.95, "share": 0.95}],
                },
                "benchmark_status": {"code": "000905", "ok": True},
            }
            intraday_signal = {
                "signal_id": "intraday_p2",
                "theme_id": "theme_robot",
                "theme_name": "机器人",
                "display_name": "机器人 / 盘中",
                "priority": "P2",
                "signal_type": "BUY",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-17T10:30:00+08:00",
                "ranking_score": 0.77,
            }
            (slot / "snapshot.json").write_text(json.dumps(intraday_snapshot, ensure_ascii=False), encoding="utf-8")
            (slot / "signals.jsonl").write_text(json.dumps(intraday_signal, ensure_ascii=False) + "\n", encoding="utf-8")
            (slot / "intraday_quotes.json").write_text(json.dumps({"available_count": 1, "requested_count": 1}), encoding="utf-8")

            dashboard = GuiDashboardService(root, config_path).dashboard()
            radar = GuiMarketRadarService(root, config_path).radar()
            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_robot")

            self.assertEqual("intraday_p2", dashboard["signals"][0]["signal_id"])
            self.assertEqual("intraday_p2", radar["executable_signals"][0]["signal_id"])
            self.assertEqual("intraday_p2", detail["latest_signal"]["signal_id"])
            self.assertEqual("P2", detail["latest_signal"]["priority"])
            self.assertEqual(2, len([item for item in detail["timeline"] if item["type"] == "signal"]))

    def test_review_status_and_theme_detail_expose_current_source_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            day = reports / "daily" / "2026-07-13"
            day.mkdir(parents=True)
            (day / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "benchmark_status": {"code": "000905", "ok": True},
                    "market_attention": {"market_attention_state": "rotating"},
                }),
                encoding="utf-8",
            )
            (day / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "theme_one",
                    "theme_name": "题材一",
                    "priority": "P1",
                    "triggered_at": "2026-07-13T09:30:00+08:00",
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            dashboard = GuiDashboardService(root, config_path).dashboard()
            review = GuiHumanReviewService(root, config_path).review_queue()
            status = GuiSystemStatusService(root, config_path).status()
            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_one")

            active_revision = dashboard["active_signal_source"]["revision"]
            market_revision = dashboard["market_state_source"]["revision"]
            self.assertIn("current_signal_source", review)
            self.assertIn("active_signal_source", status)
            self.assertIn("market_state_source", status)
            self.assertIn("active_signal_source", detail)
            self.assertEqual(active_revision, review["current_signal_source"]["revision"])
            self.assertEqual(active_revision, status["active_signal_source"]["revision"])
            self.assertEqual(market_revision, status["market_state_source"]["revision"])
            self.assertEqual(active_revision, detail["active_signal_source"]["revision"])

    def test_quote_status_exposes_intraday_adapter_failure_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            slot = reports / "intraday" / "2026-06-19" / "14-30"
            slot.mkdir(parents=True)
            (slot / "snapshot.json").write_text(json.dumps({"phase": "intraday"}), encoding="utf-8")
            (slot / "signals.jsonl").write_text("", encoding="utf-8")
            (slot / "intraday_quotes.json").write_text(
                json.dumps({
                    "quote_config": {"provider": "pytdx", "batch_size": 80, "max_workers": 8},
                    "codes": ["600001", "600002", "600003"],
                    "quotes": [
                        {"code": "600001", "available": False, "reason": "mootdx/pytdx not installed"},
                        {"code": "600002", "available": False, "reason": "mootdx/pytdx not installed"},
                        {"code": "600003", "available": False, "reason": "tdx timeout"},
                    ],
                }),
                encoding="utf-8",
            )

            status = GuiDashboardService(root, config_path).dashboard()["quote_status"]

            self.assertEqual("unavailable", status["status"])
            self.assertEqual(3, status["requested_count"])
            self.assertEqual(0, status["available_count"])
            self.assertEqual(3, status["unavailable_count"])
            self.assertEqual({"provider": "pytdx", "batch_size": 80, "max_workers": 8}, status["quote_config"])
            self.assertEqual("mootdx/pytdx not installed", status["primary_failure_reason"])
            self.assertEqual(
                [{"reason": "mootdx/pytdx not installed", "count": 2}, {"reason": "tdx timeout", "count": 1}],
                status["failure_reasons"],
            )

    def test_config_store_saves_config_and_preserves_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"project_root": str(root), "reports_root": "old"}), encoding="utf-8")

            store = GuiConfigStore(config_path)
            saved = store.save({"project_root": str(root), "reports_root": "new"})

            self.assertEqual("new", saved["config"]["reports_root"])
            self.assertTrue(Path(saved["backup_path"]).exists())
            self.assertEqual("new", json.loads(config_path.read_text(encoding="utf-8"))["reports_root"])

    def test_llm_config_api_reads_and_saves_routes_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            routes_path = root / "configs" / "llm_routes.json"
            routes_path.write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "codex-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/llm-config")
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(200, response.status)
                self.assertEqual(str(routes_path), payload["path"])
                self.assertEqual("codex-5.5", payload["config"]["tasks"]["state_explain"])
                self.assertEqual("dry_run", payload["summary"]["status"])

                updated = {
                    "tasks": {"state_explain": "claude-opus-4-7-max-ops", "resurrection_review": "codex-5.5"},
                    "providers": {
                        "codex-5.5": {
                            "type": "openai_compatible",
                            "base_url_env": "MISSING_CODEX_BASE",
                            "api_key_env": "MISSING_CODEX_KEY",
                            "model_id": "codex-5.5",
                        },
                        "claude-opus-4-7-max-ops": {
                            "type": "openai_compatible",
                            "base_url_env": "MISSING_CLAUDE_BASE",
                            "api_key_env": "MISSING_CLAUDE_KEY",
                            "model_id": "claude-opus-4-7",
                            "extra": {"ops_mode": "max"},
                        },
                    },
                }
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request(
                    "POST",
                    "/api/llm-config",
                    body=json.dumps({"config": updated}, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                response = connection.getresponse()
                saved = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(200, response.status)
                self.assertTrue(Path(saved["backup_path"]).exists())
                self.assertEqual("claude-opus-4-7-max-ops", json.loads(routes_path.read_text(encoding="utf-8"))["tasks"]["state_explain"])

                status = GuiSystemStatusService(root, config_path).status()
                self.assertEqual("claude-opus-4-7-max-ops", status["llm"]["task_routes"]["state_explain"])
                self.assertEqual("codex-5.5", status["llm"]["task_routes"]["resurrection_review"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_llm_config_store_saves_local_secrets_without_returning_secret_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            store = GuiLLMConfigStore(root, config_path)
            saved = store.save_secrets({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret-key"})

            self.assertEqual("configured", saved["summary"]["providers"][0]["status"])
            self.assertTrue(Path(saved["secrets_path"]).exists())
            self.assertNotIn("secret-key", json.dumps(saved))
            secrets = json.loads(Path(saved["secrets_path"]).read_text(encoding="utf-8"))
            self.assertEqual("secret-key", secrets["CODEX_TEST_KEY"])

    def test_append_development_log_creates_local_markdown_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            result = append_development_log(root, "完成 GUI 第一版", area="gui")

            log_path = root / "docs" / "development_log.md"
            self.assertEqual(str(log_path), result["path"])
            text = log_path.read_text(encoding="utf-8")
            self.assertIn("ThemeFlow Development Log", text)
            self.assertIn("gui", text)
            self.assertIn("完成 GUI 第一版", text)

    def test_static_app_keeps_dashboard_when_optional_apis_are_unavailable(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("async function safeApi", text)
        self.assertIn('api("/api/dashboard")', text)
        for path in (
            "/api/market-radar?limit=30",
            "/api/config",
            "/api/llm-config",
            "/api/development-log",
            "/api/tasks",
            "/api/review-queue",
            "/api/system-status",
        ):
            self.assertIn(f'safeApiResult("{path}"', text)

    def test_static_app_renders_adaptive_backtest_task_status(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        markup = html.read_text(encoding="utf-8")

        self.assertIn('id="adaptiveRunStatus"', markup)
        self.assertIn("function renderAdaptiveRunStatus", text)
        self.assertIn('name === "adaptive_backtest"', text)
        self.assertIn("renderAdaptiveRunStatus();", text)
        self.assertIn("renderTaskProgress", text)
        self.assertIn("log_tail", text)
        self.assertIn("elapsed_seconds", text)
        self.assertIn("renderAdaptive();", text)

    def test_static_app_explains_missing_adaptive_backtest_backend(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("function adaptiveBacktestAvailable", text)
        self.assertIn("当前后端未暴露 adaptive_backtest", text)
        self.assertIn("请重启 GUI", text)
        self.assertIn("任务不可用", text)

    def test_static_app_exposes_theme_discovery_and_news_health(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        markup = html.read_text(encoding="utf-8")

        self.assertIn('id="discoveryState"', markup)
        self.assertIn("function discoveryWaveLabel", text)
        self.assertIn("function discoveryDriverLabel", text)
        self.assertIn("candidate_type", text)
        self.assertIn("news_fetch", text)
        self.assertIn("事件资金共振", text)
    def test_static_app_exposes_rotation_radar_page(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        markup = html.read_text(encoding="utf-8")

        self.assertIn('data-page="rotation"', markup)
        self.assertIn("轮动雷达", markup)
        self.assertIn('id="page-rotation"', markup)
        self.assertIn('id="rotationMainTheme"', markup)
        self.assertIn('id="rotationCandidatesBody"', markup)
        self.assertIn('rotation: "轮动雷达"', text)
        self.assertIn("function renderRotationRadar", text)
        self.assertIn("renderRotationRadar();", text)
        self.assertIn("rotation_candidate_details", text)
        self.assertIn("rotation_score", text)
        self.assertIn("side_feedback_themes", text)
        self.assertIn("sideFeedbackScore", text)
        self.assertIn("sideFeedbackReason", text)
        self.assertIn('<button class="rotation-note" data-theme-id="${escapeHtml(theme.theme_id || "")}" type="button">', text)
        self.assertIn('<button class="rotation-card" data-theme-id="${escapeHtml(theme.theme_id || "")}" type="button">', text)
        self.assertIn("radar_transition", text)
        self.assertIn("lifecycle_transition", text)
        self.assertIn("function radarTransitionLine", text)
        self.assertIn("rotation-state-lines", text)

    def test_static_app_guards_refresh_against_stale_or_misaligned_data(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn('cache: "no-store"', text)
        self.assertIn("loadAllPromise", text)
        self.assertIn("function normalizeSelectedSignalSource", text)
        self.assertIn("function sourceIdentity", text)
        self.assertIn("market_state_source", text)
        self.assertIn("数据版本不一致", text)
    def test_static_app_switches_signal_source_immediately_and_renders_freshness(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("signalLoading: false", text)
        self.assertIn("guiState.signalFreshness", text)
        source_handler = text[text.index('document.querySelectorAll("[data-signal-source]")'):]
        self.assertLess(source_handler.index("renderSignals();"), source_handler.index("refreshSignals().catch"))
        self.assertIn("正在读取", text)
    def test_static_app_switches_between_official_and_second_wave_signals(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        markup = html.read_text(encoding="utf-8")

        self.assertIn('data-signal-source="official"', markup)
        self.assertIn('data-signal-source="second_wave"', markup)
        self.assertIn('data-signal-source="discovery"', markup)
        self.assertIn('id="signalSourceMeta"', markup)
        self.assertIn('id="workbenchDiscovery"', markup)
        self.assertIn('selectedSignalSource: readSelectedSignalSource()', text)
        self.assertIn('const SIGNAL_SOURCE_STORAGE_KEY = "themeflow_signal_source"', text)
        self.assertIn("signalQuery:", text)
        self.assertIn("signalPage:", text)
        self.assertNotIn("function signalSourceRows", text)
        self.assertIn("function discoverySignalRows", text)
        self.assertIn('app.selectedSignalSource === "discovery"', text)
        self.assertIn('app.selectedSignalSource === "second_wave"', text)
        self.assertIn('document.querySelectorAll("[data-signal-source]")', text)
        self.assertIn("app.selectedSignalSource = sourceButton.dataset.signalSource;", text)
        self.assertIn("renderSignalSourceControls();", text)

    def test_static_app_uses_server_side_signal_paging_and_consistent_refresh(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        helper = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "gui_state.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        helper_text = helper.read_text(encoding="utf-8")
        markup = html.read_text(encoding="utf-8")

        self.assertIn('/gui_state.js', markup)
        self.assertLess(markup.index('/gui_state.js'), markup.index('/app.js'))
        self.assertIn('id="signalsPageMeta"', markup)
        self.assertIn('id="signalsPrevBtn"', markup)
        self.assertIn('id="signalsNextBtn"', markup)
        self.assertIn('id="signalsPanelStatus"', markup)
        self.assertIn('id="rotationPanelStatus"', markup)
        self.assertIn('id="reviewPanelStatus"', markup)
        self.assertIn('id="themePanelStatus"', markup)
        self.assertIn('id="secondWavePanelStatus"', markup)
        self.assertIn('id="statusPanelStatus"', markup)
        self.assertIn('signalQuery:', text)
        self.assertIn('signalPage:', text)
        self.assertIn('/api/signals?', text)
        self.assertIn('loadAllGeneration', text)
        self.assertIn('tasksRefreshPromise', text)
        self.assertIn('if (app.loadAllPromise) return app.loadAllPromise;', text)
        self.assertIn('config: { stale: false', text)
        self.assertIn('setPanelStatus("config"', text)
        self.assertIn('setPanelStatus("tasks"', text)
        self.assertIn('setPanelStatus("adaptive"', text)
        self.assertIn('secondWaveAbortController', text)
        self.assertIn('checkBackendCompatibility', text)
        self.assertIn('前后端版本不一致，请重启 GUI', text)
        self.assertIn('revisionMismatches', helper_text)

    def test_static_app_renders_adaptive_quality_and_filter_waterfall(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("usable_samples_count", text)
        self.assertIn("feature_complete_count", text)
        self.assertIn("legacy_feature_fallback_count", text)
        self.assertIn("optimization_status", text)
        self.assertIn("invalid_for_optimization", text)
        self.assertIn("function renderAdaptiveWaterfall", text)
        self.assertIn("filter_waterfall", text)
        self.assertIn("本轮无法产生有效参数推荐", text)

    def test_task_registry_allows_only_known_gui_tasks(self):
        registry = GuiTaskRegistry(Path("C:/share/trade/themeflow"), Path("C:/share/trade/themeflow/configs/themeflow.json"))

        self.assertIn("themeflow.cli", registry.command_for("doctor"))
        self.assertIn("scripts\\intraday.ps1", " ".join(registry.command_for("intraday")))
        self.assertIn("llm-check", " ".join(registry.command_for("llm_check")))
        self.assertIn("adaptive-backtest-auto", " ".join(registry.command_for("adaptive_backtest")))
        self.assertIn("sync-store", " ".join(registry.command_for("sync_store")))
        task = next(item for item in registry.tasks() if item["name"] == "intraday")
        self.assertTrue(task["confirm_required"])
        self.assertIn("实时行情", task["purpose"])
        self.assertIn("reports\\intraday", task["outputs"])
        adaptive_task = next(item for item in registry.tasks() if item["name"] == "adaptive_backtest")
        self.assertTrue(adaptive_task["confirm_required"])
        self.assertIn("自动补全", adaptive_task["purpose"])
        self.assertIn("recommendation.json", adaptive_task["outputs"])
        llm_task = next(item for item in registry.tasks() if item["name"] == "llm_check")
        self.assertTrue(llm_task["confirm_required"])
        self.assertIn("LLM", llm_task["label"])
        sync_task = next(item for item in registry.tasks() if item["name"] == "sync_store")
        self.assertTrue(sync_task["confirm_required"])
        self.assertIn("themeflow.db", sync_task["outputs"])
        with self.assertRaises(ValueError):
            registry.command_for("format-c-drive")

    def test_task_manager_streams_progress_and_log_tail(self):
        class FakeRegistry:
            config_path: Path

            def __init__(self, root: Path) -> None:
                self.config_path = root / "configs" / "themeflow.json"

            def command_for(self, task_name: str, options: dict | None = None) -> list[str]:
                self.config_path.parent.mkdir(parents=True, exist_ok=True)
                self.config_path.write_text("{}", encoding="utf-8")
                return [
                    sys.executable,
                    "-c",
                    "import json; print('THEMEFLOW_PROGRESS '+json.dumps({'stage':'discover','percent':25,'message':'scan'}), flush=True); print('done', flush=True)",
                ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = GuiTaskManager(project_root=root, registry=FakeRegistry(root))
            task = manager.start("second_wave_backtest")
            for _ in range(50):
                row = next(item for item in manager.list() if item["task_id"] == task.task_id)
                if row["status"] == "succeeded":
                    break
                time.sleep(0.02)

            self.assertEqual("succeeded", row["status"])
            self.assertEqual("discover", row["progress"]["stage"])
            self.assertEqual(25, row["progress"]["percent"])
            self.assertIn("done", row["log_tail"])
            self.assertGreaterEqual(row["elapsed_seconds"], 0)

    def test_system_status_exposes_scheduler_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            (root / "configs" / "scheduler.json").write_text(
                json.dumps({"tasks": {"pre_market": {"enabled": True, "times": ["08:45"]}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"resurrection_review": "codex-5.5", "state_explain": "claude-opus-4-7-max-ops"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "codex-5.5",
                            },
                            "claude-opus-4-7-max-ops": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CLAUDE_BASE",
                                "api_key_env": "MISSING_CLAUDE_KEY",
                                "model_id": "claude-opus-4-7",
                                "extra": {"ops_mode": "max"},
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            with patch.dict("os.environ", {"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}, clear=False):
                status = GuiSystemStatusService(root, config_path).status()

            self.assertEqual(str(root / "configs" / "scheduler.json"), status["scheduler"]["config_path"])
            self.assertEqual(["08:45"], status["scheduler"]["tasks"][0]["times"])
            self.assertIn("ThemeFlow-PreMarket", [item["name"] for item in status["scheduler"]["tasks"]])
            self.assertEqual("partial", status["llm"]["status"])
            providers = {item["name"]: item for item in status["llm"]["providers"]}
            self.assertEqual("configured", providers["codex-5.5"]["status"])
            self.assertEqual("dry_run", providers["claude-opus-4-7-max-ops"]["status"])
            self.assertEqual("codex-5.5", status["llm"]["task_routes"]["resurrection_review"])

    def test_system_status_exposes_data_health_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            market = root / "market"
            info = root / "info"
            latest_date = (datetime.now(LOCAL_TZ).date() - timedelta(days=1)).isoformat()
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified").mkdir(parents=True)
            (info / "signals").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text("code,name\n000905,中证500\n", encoding="utf-8")
            (market / "d" / "000905.csv").write_text(
                f"datetime,open,high,low,close,volume\n{latest_date},1,1,1,1,100\n",
                encoding="utf-8",
            )
            (info / "signals" / f"{latest_date}.json").write_text("{}", encoding="utf-8")
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "scheduler_status.ps1").write_text("# mocked by unit test", encoding="utf-8")
            config_path.write_text(
                json.dumps({
                    "project_root": str(root),
                    "reports_root": str(reports),
                    "market_root": str(market),
                    "info_root": str(info),
                    "benchmark": {"candidates": ["000905"]},
                }),
                encoding="utf-8",
            )
            daily = reports / "daily" / latest_date
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(json.dumps({"benchmark_status": {"code": "000905", "ok": True}}), encoding="utf-8")
            (daily / "signals.jsonl").write_text(json.dumps({"signal_id": "s1"}) + "\n", encoding="utf-8")
            (daily / "report.md").write_text("# report\n", encoding="utf-8")
            intraday = reports / "intraday" / latest_date / "10-30"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text("{}", encoding="utf-8")
            (intraday / "signals.jsonl").write_text(json.dumps({"signal_id": "i1"}) + "\n", encoding="utf-8")
            (intraday / "intraday_quotes.json").write_text(
                json.dumps({
                    "requested_count": 2,
                    "available_count": 2,
                    "quote_config": {"provider": "pytdx", "batch_size": 80, "max_workers": 8},
                    "quotes": [{"available": True}, {"available": True}],
                }),
                encoding="utf-8",
            )

            completed = subprocess.CompletedProcess(
                args=["powershell"],
                returncode=0,
                stdout=json.dumps([
                    {"name": "ThemeFlow-PreMarket", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-Intraday", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-PostMarket", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-LLMPreReview", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-SecondWaveRefresh", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-TdxServerRefresh", "installed": True, "state": "Ready"},
                ]),
                stderr="",
            )
            with patch("themeflow.gui.service.subprocess.run", return_value=completed):
                status = GuiSystemStatusService(root, config_path).status()

            health = status["data_health"]
            self.assertEqual("ok", health["overall_status"])
            items = {item["key"]: item for item in health["items"]}
            self.assertEqual("ok", items["market_daily"]["status"])
            self.assertEqual(latest_date, items["market_daily"]["latest_date"])
            self.assertEqual(1, items["market_daily"]["fresh_assets"])
            self.assertEqual("ok", items["info_signals"]["status"])
            self.assertEqual(latest_date, items["info_signals"]["latest_date"])
            self.assertEqual("ok", items["daily_outputs"]["status"])
            self.assertEqual("ok", items["intraday_outputs"]["status"])
            self.assertEqual("ok", items["quote"]["status"])
            self.assertEqual("pytdx", items["quote"]["metrics"]["provider"])
            self.assertEqual(80, items["quote"]["metrics"]["batch_size"])
            self.assertEqual(8, items["quote"]["metrics"]["max_workers"])
            self.assertEqual("ok", items["scheduler"]["status"])

    def test_system_status_merges_scheduler_installation_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "scheduler_status.ps1").write_text("# mocked by unit test", encoding="utf-8")

            completed = subprocess.CompletedProcess(
                args=["powershell"],
                returncode=0,
                stdout=json.dumps([
                    {"name": "ThemeFlow-PreMarket", "installed": True, "state": "Ready"},
                    {"name": "ThemeFlow-Intraday", "installed": False},
                    {"name": "ThemeFlow-PostMarket", "installed": False},
                ]),
                stderr="",
            )
            with patch("themeflow.gui.service.subprocess.run", return_value=completed):
                status = GuiSystemStatusService(root, config_path).status()

            tasks = {item["name"]: item for item in status["scheduler"]["tasks"]}
            self.assertTrue(tasks["ThemeFlow-PreMarket"]["installed"])
            self.assertEqual("Ready", tasks["ThemeFlow-PreMarket"]["state"])
            self.assertFalse(tasks["ThemeFlow-Intraday"]["installed"])
            self.assertEqual({"installed": 1, "missing": 2, "unknown": 3}, status["scheduler"]["installation_summary"])

    def test_system_status_exposes_scheduler_query_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "scheduler_status.ps1").write_text("# mocked by unit test", encoding="utf-8")
            completed = subprocess.CompletedProcess(
                args=["powershell"],
                returncode=0,
                stdout=json.dumps([
                    {"name": "ThemeFlow-PreMarket", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                    {"name": "ThemeFlow-Intraday", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                    {"name": "ThemeFlow-PostMarket", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                    {"name": "ThemeFlow-LLMPreReview", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                    {"name": "ThemeFlow-SecondWaveRefresh", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                    {"name": "ThemeFlow-TdxServerRefresh", "installed": True, "state": "Ready", "queried_by": r"DESKTOP-LLJ6JNH\lisol"},
                ]),
                stderr="",
            )
            with patch("themeflow.gui.service.subprocess.run", return_value=completed):
                status = GuiSystemStatusService(root, config_path).status()

            self.assertEqual(r"DESKTOP-LLJ6JNH\lisol", status["scheduler"]["queried_by"])
            self.assertEqual({"installed": 6, "missing": 0, "unknown": 0}, status["scheduler"]["installation_summary"])

    def test_intraday_health_treats_running_generation_as_healthy(self):
        latest_intraday = {
            "exists": True,
            "date": "2026-07-13",
            "slot": "14-50",
            "path": "reports/intraday/2026-07-13/14-50",
            "snapshot_file": {"exists": False},
            "signals_file": {"exists": False},
            "quotes_file": {"exists": True},
        }
        scheduler = {"tasks": [{"key": "intraday", "state": "Running", "enabled": True}]}

        health = _intraday_outputs_health(latest_intraday, scheduler)

        self.assertEqual("ok", health["status"])
        self.assertIn("生成中", health["detail"])

    def test_scheduler_health_ignores_disabled_tasks(self):
        scheduler = {
            "tasks": [
                {"name": "ThemeFlow-PreMarket", "enabled": True, "installed": True},
                {"name": "ThemeFlow-Intraday", "enabled": False, "installed": False},
            ],
            "installation_summary": {"installed": 1, "missing": 0, "unknown": 0},
            "status_script": "scheduler_status.ps1",
        }

        health = _scheduler_health(scheduler)

        self.assertEqual("ok", health["status"])
        self.assertEqual("已安装 1/1", health["summary"])
        self.assertEqual(1, health["metrics"]["total"])

    def test_static_app_renders_scheduler_installation_state(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("task.install_status", text)
        self.assertIn("task.state", text)
        self.assertIn("task.next_run_time", text)
        self.assertIn("task.last_run_time", text)
        self.assertIn("task.last_task_result", text)
        self.assertIn("scheduler.queried_by", text)
        self.assertIn("scheduler.status_error", text)
        self.assertIn("async function refreshSystemStatus()", text)
        self.assertIn('if (page === "status")', text)

    def test_static_app_renders_data_health_summary(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        text = script.read_text(encoding="utf-8")

        self.assertIn("function renderDataHealth", text)
        self.assertIn("status.data_health", text)
        self.assertIn("data-health-grid", text)
        self.assertIn("healthStatusClass", text)

    def test_static_app_renders_human_review_llm_pre_review(self):
        script = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "app.js"
        html = Path(__file__).resolve().parents[1] / "themeflow" / "gui" / "static" / "index.html"
        text = script.read_text(encoding="utf-8")
        html_text = html.read_text(encoding="utf-8")

        self.assertIn("function renderLLMPreReview", text)
        self.assertIn("human_pre_review_v1", text)
        self.assertIn("data-run-task=\"llm_pre_review\"", html_text)
        self.assertIn("LLM 预复核", html_text)
        self.assertIn("function renderLLMPreReviewTaskStatus", text)
        self.assertIn("latestLLMPreReviewTask", text)

    def test_adaptive_backtest_service_loads_latest_recommendation_and_applies_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            run_dir = root / "reports" / "backtest" / "adaptive" / "2026-06-19"
            run_dir.mkdir(parents=True)
            recommendation = {
                "run_id": "adaptive_1",
                "profiles": {
                    "best_adaptive": {
                        "params": {"min_leader_rs": 0.04},
                        "adaptive_score": 0.8,
                        "risk_flags": [],
                        "can_apply": True,
                    }
                },
            }
            (run_dir / "recommendation.json").write_text(json.dumps(recommendation), encoding="utf-8")

            service = GuiAdaptiveBacktestService(root, config_path)
            latest = service.latest()
            applied = service.apply_profile({"profile": "best_adaptive", "operator": "me", "reason": "ok"})

            self.assertEqual(latest["recommendation"]["run_id"], "adaptive_1")
            self.assertEqual(applied["applied"]["profile_name"], "best_adaptive")
            self.assertEqual(json.loads((root / "data" / "parameter_registry" / "active.json").read_text(encoding="utf-8"))["min_leader_rs"], 0.04)

    def test_signal_summary_prefers_display_name_and_preserves_raw_theme_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "story_rare",
                    "theme_name": "稀缺资源",
                    "display_name": "稀缺资源 / 小金属",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "ranking_score": 0.8,
                    "why_now": "资金确认",
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            dashboard = GuiDashboardService(root, config_path).dashboard()

            self.assertEqual("稀缺资源", dashboard["signals"][0]["theme_name"])
            self.assertEqual("稀缺资源 / 小金属", dashboard["signals"][0]["display_name"])

    def test_task_artifacts_include_logs_and_generated_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            log_path = root / "reports" / "gui" / "tasks" / "gui_abc.log"
            log_path.parent.mkdir(parents=True)
            log_path.write_text("task log", encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "report.md").write_text("# report", encoding="utf-8")
            (daily / "snapshot_pre_market.json").write_text("{}", encoding="utf-8")
            (daily / "signals.jsonl").write_text("{}", encoding="utf-8")
            adaptive = root / "reports" / "backtest" / "adaptive" / "adaptive_20260619_120000"
            adaptive.mkdir(parents=True)
            (adaptive / "recommendation.json").write_text("{}", encoding="utf-8")
            (adaptive / "candidate_params.jsonl").write_text("{}", encoding="utf-8")
            (adaptive / "adaptive_samples_T5.jsonl").write_text("{}", encoding="utf-8")
            (adaptive / "data_audit.json").write_text("{}", encoding="utf-8")
            intraday = root / "reports" / "intraday" / "2026-06-17" / "10-30"
            intraday.mkdir(parents=True)
            (intraday / "report.md").write_text("# intraday", encoding="utf-8")
            (intraday / "intraday_quotes.json").write_text("{}", encoding="utf-8")

            service = GuiTaskArtifactService(root, config_path)
            pre_market = service.artifacts_for_task("pre_market", log_path=str(log_path))
            intraday_artifacts = service.artifacts_for_task("intraday")

            self.assertIn("任务日志", [item["label"] for item in pre_market])
            self.assertIn("盘前报告", [item["label"] for item in pre_market])
            self.assertIn("盘前信号", [item["label"] for item in pre_market])
            self.assertTrue(all(item["preview_url"].startswith("/api/report?path=") for item in pre_market))
            self.assertTrue(all(item["download_url"].startswith("/api/download?path=") for item in pre_market))
            self.assertIn("盘中报告", [item["label"] for item in intraday_artifacts])
            self.assertIn("盘中行情快照", [item["label"] for item in intraday_artifacts])
            adaptive_artifacts = service.artifacts_for_task("adaptive_backtest")
            llm_pre_review_path = root / "reports" / "gui" / "llm_pre_review_latest.json"
            llm_pre_review_path.parent.mkdir(parents=True, exist_ok=True)
            llm_pre_review_path.write_text("{}", encoding="utf-8")
            (root / "reports" / "daily" / "llm_reviews.jsonl").write_text("{}", encoding="utf-8")
            llm_pre_review_artifacts = service.artifacts_for_task("llm_pre_review")
            db_path = root / "data" / "themeflow.db"
            db_path.parent.mkdir(parents=True)
            db_path.write_bytes(b"sqlite")
            sync_artifacts = service.artifacts_for_task("sync_store")
            self.assertIn("SQLite 状态库", [item["label"] for item in sync_artifacts])
            self.assertTrue(sync_artifacts[0]["download_url"].startswith("/api/download?path="))
            self.assertIn("参数回测推荐", [item["label"] for item in adaptive_artifacts])
            self.assertIn("参数候选组合", [item["label"] for item in adaptive_artifacts])
            self.assertIn("回测样本", [item["label"] for item in adaptive_artifacts])
            self.assertIn("LLM 预复核", [item["label"] for item in llm_pre_review_artifacts])
            self.assertIn("LLM 复核账本", [item["label"] for item in llm_pre_review_artifacts])

    def test_download_endpoint_serves_project_artifact_as_attachment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            report = root / "reports" / "daily" / "2026-06-17" / "report.md"
            report.parent.mkdir(parents=True)
            report.write_text("# 可下载报告", encoding="utf-8")
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", f"/api/download?path={report}")
                response = connection.getresponse()
                report_body = response.read()
                connection.close()
                self.assertEqual(200, response.status)
                self.assertIn("attachment", response.getheader("Content-Disposition"))
                self.assertIn("report.md", response.getheader("Content-Disposition"))
                db_path = root / "data" / "themeflow.db"
                db_path.parent.mkdir(parents=True)
                db_path.write_bytes(b"sqlite")
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", f"/api/download?path={db_path}")
                response = connection.getresponse()
                body = response.read()
                connection.close()
                self.assertEqual(200, response.status)
                self.assertIn("themeflow.db", response.getheader("Content-Disposition"))
                self.assertEqual(b"sqlite", body)
                self.assertIn("# 可下载报告".encode("utf-8"), report_body)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_dashboard_endpoint_fails_closed_when_current_signals_are_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            day = reports / "daily" / "2026-07-13"
            day.mkdir(parents=True)
            (day / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"code": "000905", "ok": True}}), encoding="utf-8"
            )
            (day / "signals.jsonl").write_text('{"signal_id":"s1"}\n{"signal_id":', encoding="utf-8")
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                try:
                    connection.request("GET", "/api/dashboard")
                    response = connection.getresponse()
                    raw = response.read().decode("utf-8")
                except Exception as exc:
                    self.fail(f"dashboard must return a structured fail-closed response: {exc}")
                finally:
                    connection.close()
                self.assertEqual(503, response.status, raw)
                payload = json.loads(raw)
                self.assertIn("signals_jsonl_unreadable", payload["error"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_signals_endpoint_filters_and_validates_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            day = reports / "daily" / "2026-07-13"
            day.mkdir(parents=True)
            (day / "snapshot_pre_market.json").write_text(
                json.dumps({"benchmark_status": {"code": "000905", "ok": True}}), encoding="utf-8"
            )
            (day / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "t1", "priority": "P1"}) + "\n",
                encoding="utf-8",
            )
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/signals?source=official&priority=P1&page=1&page_size=20")
                response = connection.getresponse()
                raw = response.read().decode("utf-8")
                connection.close()
                self.assertEqual(200, response.status, raw)
                payload = json.loads(raw)
                self.assertEqual(1, payload["filtered_count"])
                self.assertEqual("s1", payload["rows"][0]["signal_id"])

                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/signals?source=unknown")
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(400, response.status)
                self.assertIn("unknown signal source", payload["error"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_version_endpoint_exposes_backend_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/version")
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(200, response.status)
                self.assertEqual("no-store, max-age=0", response.getheader("Cache-Control"))
                self.assertEqual("2026-07-15", response.getheader("X-ThemeFlow-API-Version"))
                self.assertEqual("themeflow-gui", payload["name"])
                self.assertEqual("2026-07-15", payload["api_version"])
                self.assertEqual("2026-07-15", payload["frontend_version"])
                self.assertIn("signal_query_v1", payload["capabilities"])
                self.assertIn("refresh_revision_v1", payload["capabilities"])
                self.assertIn("panel_stale_status_v1", payload["capabilities"])
                self.assertIn("second_wave_materialized_v1", payload["capabilities"])
                self.assertIn("llm_auto_review", payload["tasks"])
                self.assertIn("llm_pre_review", payload["tasks"])
                self.assertIn("sync_store", payload["tasks"])

                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/app.js")
                static_response = connection.getresponse()
                static_response.read()
                connection.close()
                self.assertEqual(200, static_response.status)
                self.assertEqual("no-cache", static_response.getheader("Cache-Control"))
                self.assertEqual("2026-07-15", static_response.getheader("X-ThemeFlow-API-Version"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_human_review_queue_tracks_pending_and_reviewed_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            signals = [
                {
                    "signal_id": "s1",
                    "theme_id": "theme_mlcc",
                    "theme_name": "MLCC涨价",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "ranking_score": 0.88,
                    "why_now": "涨价且资金确认",
                    "evidence_ids": ["ev_news", "ev_leader"],
                },
                {
                    "signal_id": "s2",
                    "theme_id": "theme_robot",
                    "theme_name": "人形机器人",
                    "signal_type": "WATCH",
                    "priority": "P2",
                    "ranking_score": 0.65,
                    "why_now": "资金扩散但拥挤",
                },
            ]
            (daily / "signals.jsonl").write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in signals) + "\n", encoding="utf-8")
            ledger = root / "reports" / "daily" / "human_decisions.jsonl"
            ledger.write_text(
                json.dumps({
                    "decision_id": "hd_existing",
                    "timestamp": "2026-06-17T01:00:00+00:00",
                    "operator": "lisol",
                    "theme_id": "theme_mlcc",
                    "signal_id": "s1",
                    "action": "approve_signal",
                    "reason": "资金确认",
                    "confidence": 0.9,
                    "size_hint": "small",
                    "override_fields": {},
                    "linked_evidence_ids": ["ev_leader"],
                    "post_review_required": True,
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            queue = GuiHumanReviewService(root, config_path).review_queue()

            self.assertEqual(2, queue["workload"]["total_signals"])
            self.assertEqual(1, queue["workload"]["pending_count"])
            self.assertEqual(1, queue["workload"]["reviewed_count"])
            self.assertEqual(0, queue["workload"]["priority_pending"]["P1"])
            self.assertEqual(1, queue["workload"]["priority_pending"]["P2"])
            by_signal = {item["signal_id"]: item for item in queue["signals"]}
            self.assertEqual("reviewed", by_signal["s1"]["review_status"])
            self.assertEqual("approve_signal", by_signal["s1"]["latest_decision"]["action"])
            self.assertEqual("pending", by_signal["s2"]["review_status"])

    def test_human_review_queue_includes_llm_pre_review_for_pending_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            reports = root / "reports"
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps(
                    {
                        "signal_id": "s1",
                        "theme_id": "theme_mlcc",
                        "theme_name": "MLCC涨价",
                        "signal_type": "BUY",
                        "priority": "P1",
                        "ranking_score": 0.88,
                        "why_now": "涨价且资金确认",
                    },
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )
            (reports / "daily" / "llm_reviews.jsonl").write_text(
                json.dumps(
                    {
                        "review_id": "pre_s1",
                        "review_kind": "human_pre_review",
                        "task": "human_pre_review_synthesis",
                        "theme_id": "theme_mlcc",
                        "signal_id": "s1",
                        "created_at": "2026-06-17T01:40:00+00:00",
                        "can_trigger_state": False,
                        "structured": {
                            "schema_version": "human_pre_review_v1",
                            "conclusion": "建议观察",
                            "confidence": "中",
                            "objective_facts": {"ranking_score": 0.88, "priority": "P1"},
                            "bull_case": ["资金确认"],
                            "bear_case": ["缺少连续资金"],
                            "external_news": {"enabled": False, "status": "disabled"},
                            "data_gaps": ["缺少连续资金"],
                            "human_checklist": ["确认涨价是否扩散"],
                        },
                    },
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )

            queue = GuiHumanReviewService(root, config_path).review_queue()

            item = queue["signals"][0]
            self.assertEqual("pending", item["review_status"])
            self.assertEqual("human_pre_review_v1", item["llm_pre_review"]["schema_version"])
            self.assertEqual("建议观察", item["llm_pre_review"]["conclusion"])
            self.assertFalse(item["llm_pre_review"]["can_trigger_state"])
            self.assertEqual("disabled", item["llm_pre_review"]["external_news"]["status"])

    def test_human_decision_api_appends_review_and_updates_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "theme_mlcc",
                    "theme_name": "MLCC涨价",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "ranking_score": 0.88,
                    "why_now": "涨价且资金确认",
                    "evidence_ids": ["ev_leader"],
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                payload = json.dumps({
                    "action": "approve_signal",
                    "theme_id": "theme_mlcc",
                    "signal_id": "s1",
                    "reason": "资金确认且主线未被卡位",
                    "operator": "lisol",
                    "confidence": 0.85,
                    "size_hint": "small",
                    "linked_evidence_ids": ["ev_leader"],
                }, ensure_ascii=False).encode("utf-8")
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("POST", "/api/human-decisions", body=payload, headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                decision = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(201, response.status)
                self.assertEqual("approve_signal", decision["decision"]["action"])
                self.assertEqual("small", decision["decision"]["size_hint"])

                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/review-queue")
                response = connection.getresponse()
                queue = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(200, response.status)
                self.assertEqual(0, queue["workload"]["pending_count"])
                self.assertEqual("reviewed", queue["signals"][0]["review_status"])
                self.assertTrue((root / "reports" / "daily" / "human_decisions.jsonl").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_tasks_endpoint_lists_latest_artifacts_without_running_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "report.md").write_text("# 盘前报告", encoding="utf-8")
            (daily / "signals.jsonl").write_text("{}\n", encoding="utf-8")
            intraday = root / "reports" / "intraday" / "2026-06-17" / "10-30"
            intraday.mkdir(parents=True)
            (intraday / "report.md").write_text("# 盘中报告", encoding="utf-8")
            (intraday / "intraday_quotes.json").write_text("{}", encoding="utf-8")
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/tasks")
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                labels = [item["label"] for item in payload["artifacts"]]
                self.assertEqual(200, response.status)
                self.assertIn("盘前报告", labels)
                self.assertIn("盘中报告", labels)
                self.assertTrue(all(item["preview_url"].startswith("/api/report?path=") for item in payload["artifacts"]))
                self.assertTrue(all(item["download_url"].startswith("/api/download?path=") for item in payload["artifacts"]))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_system_status_explains_environment_and_latest_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            market = root / "market"
            info = root / "info"
            market.mkdir()
            info.mkdir()
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({
                    "project_root": str(root),
                    "reports_root": str(reports),
                    "market_root": str(market),
                    "info_root": str(info),
                    "benchmark": {"candidates": ["000905"]},
                }),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(json.dumps({"benchmark_status": {"code": "000905", "ok": True}}), encoding="utf-8")

            status = GuiSystemStatusService(root, config_path).status()

            self.assertTrue(status["paths"]["market_root"]["exists"])
            self.assertTrue(status["paths"]["info_root"]["exists"])
            self.assertEqual("000905", status["benchmark"]["code"])
            self.assertEqual("环境检查", status["tasks"][0]["label"])
            self.assertTrue(status["tasks"][0]["confirm_required"])

    def test_market_radar_exposes_hot_themes_separate_from_trade_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-06-17T01:00:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["国防军工"],
                        "blocked_themes": ["芯片"],
                        "released_themes": ["稀缺资源"],
                        "theme_capital_distribution": {
                            "国防军工": 0.06,
                            "芯片": 0.05,
                            "稀缺资源": 0.03,
                        },
                        "theme_rank": [
                            {"rank": 1, "name": "国防军工", "score": 1000, "share": 0.06},
                            {"rank": 2, "name": "芯片", "score": 900, "share": 0.05},
                            {"rank": 3, "name": "稀缺资源", "score": 700, "share": 0.03},
                        ],
                    },
                    "signals": [{
                        "signal_id": "sig_rare",
                        "theme_id": "theme_rare",
                        "theme_name": "稀缺资源",
                        "signal_type": "BUY",
                        "priority": "P1",
                        "ranking_score": 0.75,
                        "why_now": "资金确认",
                    }],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "sig_rare",
                    "theme_id": "theme_rare",
                    "theme_name": "稀缺资源",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "ranking_score": 0.75,
                    "why_now": "资金确认",
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=3)

            self.assertEqual(1, radar["executable_signals_count"])
            self.assertEqual(["国防军工", "芯片", "稀缺资源"], [item["name"] for item in radar["hot_themes"]])
            self.assertEqual("leading", radar["hot_themes"][0]["status"])
            self.assertEqual("blocked", radar["hot_themes"][1]["status"])
            self.assertEqual("released", radar["hot_themes"][2]["status"])
            self.assertEqual("P1", radar["hot_themes"][2]["trade_signal_priority"])
            self.assertIn("尚未形成", radar["hot_themes"][0]["diagnosis"])

    def test_market_radar_hot_theme_cards_include_radar_and_lifecycle_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-07-02"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-07-02T01:00:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "blocked_themes": ["gold"],
                        "theme_rank": [
                            {"rank": 1, "name": "main_chip", "theme_id": "theme_chip", "score": 1000, "share": 0.50},
                            {"rank": 2, "name": "gold", "theme_id": "theme_gold", "score": 150, "share": 0.08},
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            intraday = reports / "intraday" / "2026-07-03" / "10-30"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-07-03T02:30:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "released_themes": ["gold"],
                        "theme_rank": [
                            {"rank": 1, "name": "main_chip", "theme_id": "theme_chip", "score": 1000, "share": 0.50},
                            {"rank": 2, "name": "gold", "theme_id": "theme_gold", "score": 520, "share": 0.16},
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            state_root = root / "data" / "state"
            state_root.mkdir(parents=True)
            (state_root / "state_transitions.jsonl").write_text(
                json.dumps({
                    "theme_id": "theme_gold",
                    "theme_name": "gold",
                    "from_state": "dormant",
                    "to_state": "resurrection",
                    "trigger_type": "attention_release",
                    "confidence": 0.66,
                    "triggered_at": "2026-07-02T06:00:00+00:00",
                    "transition": {
                        "evidence_ids": ["ev_history", "ev_news"],
                        "expected_horizon": "T+3_to_T+5",
                    },
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=5)

            gold = next(item for item in radar["hot_themes"] if item["name"] == "gold")
            self.assertEqual("theme_gold", gold["theme_id"])
            self.assertEqual("released", gold["status"])
            self.assertEqual("radar", gold["radar_transition"]["layer"])
            self.assertEqual("blocked", gold["radar_transition"]["from_status"])
            self.assertEqual("released", gold["radar_transition"]["to_status"])
            self.assertEqual("2026-07-03T02:30:00+00:00", gold["radar_transition"]["changed_at"])
            self.assertEqual("2026-07-03 10:30:00", gold["radar_transition"]["changed_at_display"])
            self.assertEqual("released_themes", gold["radar_transition"]["basis"])
            self.assertEqual("lifecycle", gold["lifecycle_transition"]["layer"])
            self.assertEqual("dormant", gold["lifecycle_transition"]["from_state"])
            self.assertEqual("resurrection", gold["lifecycle_transition"]["to_state"])
            self.assertEqual("2026-07-02 14:00:00", gold["lifecycle_transition"]["changed_at_display"])
            self.assertEqual("attention_release", gold["lifecycle_transition"]["basis"])
            self.assertEqual(2, gold["lifecycle_transition"]["evidence_count"])

    def test_market_radar_transition_uses_latest_different_radar_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-07-02"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-07-02T01:00:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "blocked_themes": ["gold"],
                        "theme_rank": [
                            {"rank": 1, "name": "main_chip", "theme_id": "theme_chip", "score": 1000, "share": 0.50},
                            {"rank": 2, "name": "gold", "theme_id": "theme_gold", "score": 150, "share": 0.08},
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            first_release = reports / "intraday" / "2026-07-03" / "10-30"
            first_release.mkdir(parents=True)
            (first_release / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-07-03T02:30:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "released_themes": ["gold"],
                        "theme_rank": [
                            {"rank": 1, "name": "main_chip", "theme_id": "theme_chip", "score": 1000, "share": 0.50},
                            {"rank": 2, "name": "gold", "theme_id": "theme_gold", "score": 520, "share": 0.16},
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            latest_release = reports / "intraday" / "2026-07-03" / "14-30"
            latest_release.mkdir(parents=True)
            (latest_release / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "timestamp": "2026-07-03T06:30:00+00:00",
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "released_themes": ["gold"],
                        "theme_rank": [
                            {"rank": 1, "name": "main_chip", "theme_id": "theme_chip", "score": 1000, "share": 0.50},
                            {"rank": 2, "name": "gold", "theme_id": "theme_gold", "score": 600, "share": 0.18},
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=5)

            gold = next(item for item in radar["hot_themes"] if item["name"] == "gold")
            self.assertEqual("blocked", gold["radar_transition"]["from_status"])
            self.assertEqual("released", gold["radar_transition"]["to_status"])
            self.assertEqual("2026-07-03T02:30:00+00:00", gold["radar_transition"]["changed_at"])
            self.assertEqual("2026-07-03 10:30:00", gold["radar_transition"]["changed_at_display"])
            self.assertTrue(gold["radar_transition"]["changed"])

    def test_market_radar_marks_rotation_watch_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_ai"],
                        "blocked_themes": ["defensive_consumption"],
                        "theme_capital_distribution": {
                            "main_ai": 0.64,
                            "defensive_consumption": 0.12,
                        },
                        "theme_rank": [
                            {"rank": 1, "name": "main_ai", "score": 1000, "share": 0.64},
                            {"rank": 2, "name": "defensive_consumption", "score": 180, "share": 0.12},
                        ],
                        "rotation_candidates": ["defensive_consumption"],
                        "rotation_candidate_details": [
                            {
                                "name": "defensive_consumption",
                                "stage": "rotation_watch",
                                "score": 0.72,
                                "confidence": 0.64,
                                "main_theme": "main_ai",
                                "relative_strength": 0.06,
                                "breadth": 0.58,
                                "amount_confirmation": 0.6,
                                "reason": "main theme is fading while side theme has broad feedback",
                            }
                        ],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=5)

            watched = radar["hot_themes"][1]
            self.assertEqual("defensive_consumption", watched["name"])
            self.assertEqual("rotation_watch", watched["status"])
            self.assertEqual(0.72, watched["rotation_score"])
            self.assertEqual("main_ai", watched["main_theme"])
            self.assertEqual(0.06, watched["relative_strength"])
            self.assertEqual(0.58, watched["breadth"])
            self.assertEqual(0.6, watched["amount_confirmation"])
            self.assertTrue(watched["blocked_before"])
            self.assertIn("轮动观察", watched["diagnosis"])
            self.assertIn(watched, radar["blocked_or_watch_themes"])

    def test_market_radar_prefers_intraday_snapshot_for_rotation_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-07-02"
            daily.mkdir(parents=True)
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["芯片"],
                        "theme_rank": [{"rank": 1, "name": "芯片", "score": 1000, "share": 0.6}],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            intraday = reports / "intraday" / "2026-07-02" / "14-30"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["银行"],
                        "theme_rank": [{"rank": 1, "name": "银行", "score": 900, "share": 0.5}],
                    },
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=30)

            self.assertEqual("14-30", radar["source"]["slot"])
            self.assertEqual(["银行"], [item["name"] for item in radar["hot_themes"]])

    def test_market_radar_builds_side_feedback_group_from_full_theme_rank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-07-02"
            daily.mkdir(parents=True)
            theme_rank = [{"rank": 1, "name": "芯片", "score": 1000, "share": 0.08}]
            theme_rank.extend(
                {"rank": index, "name": f"芯片扩展{index}", "score": 1000 - index * 10, "share": 0.03}
                for index in range(2, 35)
            )
            theme_rank.extend([
                {"rank": 35, "name": "猪肉", "score": 180, "share": 0.012},
                {"rank": 36, "name": "银行", "score": 170, "share": 0.011},
                {"rank": 37, "name": "农业综合", "score": 130, "share": 0.008},
                {"rank": 38, "name": "低证据题材", "score": 120, "share": 0.007},
                {"rank": 39, "name": "无反馈题材", "score": 110, "share": 0.006},
                {"rank": 40, "name": "支线1", "score": 100, "share": 0.005},
                {"rank": 41, "name": "支线2", "score": 90, "share": 0.004},
                {"rank": 42, "name": "支线3", "score": 80, "share": 0.003},
                {"rank": 43, "name": "支线4", "score": 70, "share": 0.002},
                {"rank": 44, "name": "支线5", "score": 60, "share": 0.001},
            ])
            diagnostics = [
                {
                    "theme_id": "story_pork",
                    "theme_name": "猪肉",
                    "display_name": "猪肉 / 农业综合+食品+饲料",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": ["breadth"],
                    "evidence_count": 8,
                },
                {
                    "theme_id": "story_bank",
                    "theme_name": "银行",
                    "display_name": "银行 / 证券+多元金融+央行",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": ["breadth"],
                    "evidence_count": 8,
                },
                {
                    "theme_id": "story_farm",
                    "theme_name": "农业综合",
                    "display_name": "农业综合 / 养殖业+板块+拉升",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["breadth", "breadth_delta", "event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": [],
                    "evidence_count": 10,
                },
                {
                    "theme_name": "低证据题材",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["news"],
                    "missing_evidence": ["leader", "relative_strength", "breadth"],
                    "evidence_count": 1,
                },
            ]
            diagnostics.extend(
                {
                    "theme_name": f"支线{index}",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": ["breadth"],
                    "evidence_count": 7,
                }
                for index in range(1, 8)
            )
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["芯片"],
                        "blocked_themes": ["猪肉", "银行", "农业综合", "低证据题材"],
                        "theme_rank": theme_rank,
                    },
                    "theme_diagnostics": diagnostics,
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=30)

            names = [item["name"] for item in radar["side_feedback_themes"]]
            self.assertEqual(7, len(names))
            self.assertIn("猪肉", names)
            self.assertIn("银行", names)
            self.assertIn("农业综合", names)
            self.assertNotIn("芯片", names)
            self.assertNotIn("低证据题材", names)
            self.assertNotIn("无反馈题材", names)
            self.assertLessEqual(len(names), 7)
            self.assertTrue(all(item["side_feedback_score"] > 0 for item in radar["side_feedback_themes"]))
            self.assertTrue(all(item["group"] == "side_feedback" for item in radar["side_feedback_themes"]))
            by_name = {item["name"]: item for item in radar["side_feedback_themes"]}
            self.assertEqual("story_pork", by_name["猪肉"]["theme_id"])
            self.assertEqual("story_bank", by_name["银行"]["theme_id"])
            self.assertEqual("story_farm", by_name["农业综合"]["theme_id"])
            self.assertEqual(["芯片"] + [f"芯片扩展{index}" for index in range(2, 31)], [item["name"] for item in radar["hot_themes"]])

    def test_market_radar_softly_penalizes_weak_intraday_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            intraday = reports / "intraday" / "2026-07-03" / "11-10"
            intraday.mkdir(parents=True)
            theme_rank = [
                {"rank": 1, "name": "main_chip", "score": 1000, "share": 0.08},
                {
                    "rank": 40,
                    "name": "weak_pharma",
                    "score": 100,
                    "share": 0.004,
                    "intraday_metrics": {
                        "available": True,
                        "confirmed_breadth": 0.01,
                        "capital_intensity": 0.72,
                        "leader_change_pct": 0.18,
                        "positive_ratio": 0.24,
                        "avg_change_pct": -0.006,
                        "sample_size": 120,
                        "confirmed_count": 1,
                        "quote_coverage": 0.98,
                    },
                },
                {
                    "rank": 41,
                    "name": "steady_gold",
                    "score": 95,
                    "share": 0.004,
                    "intraday_metrics": {
                        "available": True,
                        "confirmed_breadth": 0.36,
                        "capital_intensity": 0.58,
                        "leader_change_pct": 0.055,
                        "positive_ratio": 0.68,
                        "avg_change_pct": 0.018,
                        "sample_size": 50,
                        "confirmed_count": 18,
                        "quote_coverage": 0.96,
                    },
                },
            ]
            diagnostics = [
                {
                    "theme_id": "story_weak",
                    "theme_name": "weak_pharma",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": ["breadth"],
                    "evidence_count": 8,
                },
                {
                    "theme_id": "story_steady",
                    "theme_name": "steady_gold",
                    "status": "blocked",
                    "blocked": True,
                    "available_evidence": ["event_reaction", "intraday_capital", "leader", "news", "relative_strength"],
                    "missing_evidence": ["breadth"],
                    "evidence_count": 8,
                },
            ]
            (intraday / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "market_attention_state": "rotating",
                        "leading_themes": ["main_chip"],
                        "blocked_themes": ["weak_pharma", "steady_gold"],
                        "theme_rank": theme_rank,
                    },
                    "theme_diagnostics": diagnostics,
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            radar = GuiMarketRadarService(root, config_path).radar(limit=30)

            by_name = {item["name"]: item for item in radar["side_feedback_themes"]}
            self.assertLess(by_name["weak_pharma"]["side_feedback_score"], by_name["steady_gold"]["side_feedback_score"])
            self.assertLess(by_name["weak_pharma"]["intraday_score"], 0.35)
            self.assertGreater(by_name["steady_gold"]["intraday_score"], 0.45)
            self.assertIn("intraday_metrics", by_name["steady_gold"])

    def test_theme_detail_builds_evolution_timeline_from_ledgers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            daily = root / "reports" / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "theme_mlcc",
                    "theme_name": "MLCC涨价",
                    "signal_type": "BUY",
                    "priority": "P1",
                    "from_state": "watching",
                    "to_state": "ignition",
                    "triggered_at": "2026-06-17T01:30:00+00:00",
                    "why_now": "涨价重提且资金确认",
                    "leader_pool": ["000001"],
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            state = root / "data" / "state"
            state.mkdir(parents=True)
            (state / "state_transitions.jsonl").write_text(
                json.dumps({
                    "theme_id": "theme_mlcc",
                    "from_state": "watching",
                    "to_state": "ignition",
                    "triggered_at": "2026-06-17T01:31:00+00:00",
                    "trigger_type": "funds_confirmed",
                }) + "\n",
                encoding="utf-8",
            )
            (state / "pool_changes.jsonl").write_text(
                json.dumps({
                    "theme_id": "theme_mlcc",
                    "timestamp": "2026-06-17T01:32:00+00:00",
                    "pool": "leader_pool",
                    "added": ["000001"],
                    "removed": [],
                }) + "\n",
                encoding="utf-8",
            )
            human = root / "reports" / "daily" / "human_decisions.jsonl"
            human.write_text(
                json.dumps({
                    "theme_id": "theme_mlcc",
                    "signal_id": "s1",
                    "timestamp": "2026-06-17T01:33:00+00:00",
                    "action": "approve_signal",
                    "reason": "主线释放后资金确认",
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_mlcc")

            self.assertEqual("MLCC涨价", detail["theme_name"])
            self.assertEqual(["signal", "state", "pool", "human"], [item["type"] for item in detail["timeline"]])
            self.assertIn("涨价重提", detail["timeline"][0]["description"])
            self.assertIn("watching -> ignition", detail["timeline"][1]["title"])

    def test_theme_detail_uses_snapshot_theme_name_when_no_signal_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            intraday = reports / "intraday" / "2026-07-03" / "14-30"
            intraday.mkdir(parents=True)
            (intraday / "snapshot.json").write_text(
                json.dumps({
                    "market_attention": {
                        "theme_rank": [
                            {"rank": 12, "name": "ST板块", "theme_id": "story_st", "score": 88, "share": 0.01}
                        ],
                    },
                    "theme_diagnostics": [
                        {
                            "theme_id": "story_st",
                            "theme_name": "ST板块",
                            "display_name": "ST板块 / 风险警示",
                            "status": "rotation_watch",
                        }
                    ],
                    "signals": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            detail = GuiThemeDetailService(root, config_path).theme_detail("story_st")

            self.assertEqual("ST板块", detail["theme_name"])
            self.assertEqual("ST板块 / 风险警示", detail["display_name"])

    def test_theme_detail_enriches_timeline_evidence_and_pool_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            market = root / "market"
            (market / "classified").mkdir(parents=True)
            (market / "stock_list_tdx.cvs").write_text(
                "code,name,sse\n000001,平安银行,sz\n000002,万科A,sz\n",
                encoding="utf-8",
            )
            (market / "classified" / "big_table.csv").write_text(
                "code,c_name,type\n000001,银行,industry\n000001,金融科技,concept\n000002,地产,industry\n",
                encoding="utf-8",
            )
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({"reports_root": str(reports), "market_root": str(market)}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            signal = {
                "signal_id": "s1",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC涨价",
                "signal_type": "BUY",
                "priority": "P1",
                "from_state": "watching",
                "to_state": "ignition",
                "triggered_at": "2026-06-17T01:30:00+00:00",
                "why_now": "涨价重提且资金确认",
                "leader_pool": ["000001"],
                "sector_equal_pool": ["000001", "000002"],
                "evidence_ids": ["ev_theme_mlcc_news", "ev_theme_mlcc_leader", "ev_theme_mlcc_rs", "ev_theme_mlcc_breadth"],
                "ranking_features": {
                    "leader_rs": 0.12,
                    "breadth": 0.66,
                    "attention_release": 1.0,
                    "amount_confirmation": 1.0,
                    "capital_intensity": 0.23,
                    "blocked": False,
                },
                "failure_condition": ["资金确认信号消失", "题材扩散率回落"],
            }
            (daily / "snapshot_pre_market.json").write_text(
                json.dumps({
                    "phase": "pre_market",
                    "market_attention": {
                        "timestamp": "2026-06-17T01:29:00+00:00",
                        "leading_themes": ["MLCC涨价"],
                        "released_themes": ["MLCC涨价"],
                        "theme_rank": [{"rank": 1, "name": "MLCC涨价", "score": 100, "share": 0.1}],
                    },
                    "signals": [signal],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (daily / "signals.jsonl").write_text(json.dumps(signal, ensure_ascii=False) + "\n", encoding="utf-8")
            state = root / "data" / "state"
            state.mkdir(parents=True)
            (state / "state_transitions.jsonl").write_text(
                json.dumps({
                    "theme_id": "theme_mlcc",
                    "from_state": "watching",
                    "to_state": "ignition",
                    "triggered_at": "2026-06-17T01:31:00+00:00",
                    "trigger_type": "funds_confirmed",
                    "transition": {
                        "evidence_ids": ["ev_theme_mlcc_leader"],
                        "counter_evidence_ids": [],
                        "expected_horizon": "T+3_to_T+5",
                    },
                }) + "\n",
                encoding="utf-8",
            )

            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_mlcc")

            self.assertEqual("2026-06-17 09:30:00", detail["timeline"][0]["display_time_local"])
            self.assertEqual("signals.jsonl", Path(detail["timeline"][0]["source_path"]).name)
            self.assertEqual("s1", detail["timeline"][0]["source_id"])
            self.assertGreaterEqual(len(detail["evidence_groups"]["资金证据"]), 1)
            self.assertIn("leader_rs", detail["evidence_groups"]["强度证据"][0]["metrics"])
            evidence_detail = next(item for item in detail["evidence_details"] if item["evidence_id"] == "ev_theme_mlcc_leader")
            self.assertEqual("leader", evidence_detail["evidence_type"])
            self.assertEqual("s1", evidence_detail["source_signal_id"])
            self.assertIn("leader_pool", evidence_detail["raw_signal"])
            self.assertIn("ranking_features", evidence_detail["raw_signal"])
            self.assertIn("leader_rs", evidence_detail["metrics"])
            self.assertEqual("平安银行", detail["pools"]["leader_pool"][0]["name"])
            self.assertEqual("银行", detail["pools"]["leader_pool"][0]["industry"])
            self.assertIn("金融科技", detail["pools"]["leader_pool"][0]["concepts"])

    def test_theme_detail_summarizes_second_wave_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            signal = {
                "signal_id": "s_res",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC",
                "display_name": "MLCC / price_up",
                "signal_type": "STRONG_BUY",
                "priority": "P0",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-17T01:30:00+00:00",
                "why_now": "old logic returned with funds",
                "leader_pool": ["600001"],
                "sector_equal_pool": ["600001", "600002"],
                "evidence_ids": ["ev_theme_mlcc_news", "ev_theme_mlcc_event_reaction", "ev_theme_mlcc_effectiveness", "ev_theme_mlcc_chip_cooling"],
                "ranking_features": {
                    "second_wave_score": 0.78,
                    "event_reaction": 0.08,
                    "chip_cooling": 0.72,
                    "historical_hit_rate": 0.67,
                    "breadth": 0.5,
                    "attention_release": 1.0,
                    "pre_runup_risk": 0.02,
                },
                "evidence_details": [
                    {
                        "evidence_id": "ev_theme_mlcc_news",
                        "evidence_type": "news",
                        "claim": "multiple catalysts",
                        "value": {
                            "count": 2,
                            "events": [
                                {
                                    "title": "MLCC price increase returns",
                                    "date": "2026-06-13",
                                    "source": "telegram",
                                    "summary": "Japanese manufacturers raised prices again",
                                }
                            ],
                        },
                        "supports_state": "resurrection",
                    },
                    {
                        "evidence_id": "ev_theme_mlcc_event_reaction",
                        "evidence_type": "event_reaction",
                        "claim": "event-anchored price reaction confirmed after the catalyst",
                        "value": {
                            "avg_abnormal_return": 0.08,
                            "breadth": 0.5,
                            "event_time": "2026-06-13 10:00:00",
                            "scores": [{"code": "600001", "return": 0.09, "benchmark_return": 0.01, "rs": 0.08, "amount": 100000000}],
                        },
                        "supports_state": "resurrection",
                    },
                    {
                        "evidence_id": "ev_theme_mlcc_effectiveness",
                        "evidence_type": "effectiveness",
                        "claim": "similar historical drivers had positive forward excess return",
                        "value": {
                            "effective_score": 0.82,
                            "historical_hit_rate": 0.67,
                            "sample_size": 3,
                            "similar_past": ["MLCC price up|T+5|excess=0.1600"],
                        },
                        "supports_state": "resurrection",
                    },
                    {
                        "evidence_id": "ev_theme_mlcc_chip_cooling",
                        "evidence_type": "chip_cooling",
                        "claim": "theme has cooled enough for a second-wave setup",
                        "value": {"chip_cooling_score": 0.72, "dormancy_days": 90},
                        "supports_state": "resurrection",
                    },
                ],
            }
            (daily / "signals.jsonl").write_text(json.dumps(signal, ensure_ascii=False) + "\n", encoding="utf-8")

            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_mlcc")

            self.assertEqual("second_wave_confirm", detail["second_wave"]["stage"])
            self.assertEqual(0.78, detail["second_wave"]["score"])
            self.assertEqual(0.08, detail["second_wave"]["event_reaction"])
            self.assertEqual(0.72, detail["second_wave"]["chip_cooling"])
            self.assertEqual("2026-06-13 10:00:00", detail["second_wave"]["event_time"])
            self.assertEqual(["MLCC price increase returns"], [item["title"] for item in detail["second_wave"]["news_events"]])
            self.assertEqual("600001", detail["second_wave"]["price_scores"][0]["code"])
            self.assertEqual(["MLCC price up|T+5|excess=0.1600"], detail["second_wave"]["history_samples"])
            self.assertGreaterEqual(len(detail["evidence_groups"]["二次发酵证据"]), 1)
            event_detail = next(item for item in detail["evidence_details"] if item["evidence_type"] == "event_reaction")
            self.assertEqual(0.08, event_detail["metrics"]["avg_abnormal_return"])
            self.assertEqual("effective_driver", event_detail["driver_class"])
            self.assertGreaterEqual(event_detail["driver_effectiveness"], 0.08)
            self.assertEqual(1, event_detail["metrics"]["scores_count"])
            self.assertEqual(1, event_detail["metrics"]["positive_scores_count"])
            self.assertEqual(0.08, event_detail["metrics"]["max_abnormal_return"])

    def test_theme_detail_does_not_mark_seedling_event_reaction_as_second_wave(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            signal = {
                "signal_id": "s_start",
                "theme_id": "theme_ai",
                "theme_name": "AI startup",
                "signal_type": "BUY",
                "priority": "P1",
                "from_state": "seedling",
                "to_state": "ignition",
                "triggered_at": "2026-06-17T01:30:00+00:00",
                "why_now": "fresh event with immediate price reaction",
                "evidence_ids": ["ev_theme_ai_event_reaction"],
                "ranking_features": {
                    "second_wave_score": 0.55,
                    "event_reaction": 0.09,
                    "chip_cooling": 0.0,
                    "historical_hit_rate": 0.0,
                },
                "evidence_details": [
                    {
                        "evidence_id": "ev_theme_ai_event_reaction",
                        "evidence_type": "event_reaction",
                        "claim": "event-anchored price reaction confirmed after the catalyst",
                        "value": {"avg_abnormal_return": 0.09, "scores": [{"code": "600010", "return": 0.1}]},
                        "supports_state": "ignition",
                    }
                ],
            }
            (daily / "signals.jsonl").write_text(json.dumps(signal, ensure_ascii=False) + "\n", encoding="utf-8")

            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_ai")

            self.assertEqual("none", detail["second_wave"]["stage"])

    def test_theme_detail_uses_newest_signal_by_trigger_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            intraday = reports / "intraday" / "2026-06-16" / "14-30"
            intraday.mkdir(parents=True)
            older = {
                "signal_id": "old",
                "theme_id": "theme_property",
                "theme_name": "property services",
                "from_state": "dormant",
                "to_state": "resurrection",
                "triggered_at": "2026-06-16T06:30:00+00:00",
                "ranking_features": {"historical_hit_rate": 0.7},
            }
            newer = {
                "signal_id": "new",
                "theme_id": "theme_property",
                "theme_name": "property services",
                "from_state": "dormant",
                "to_state": "fake_rebound",
                "triggered_at": "2026-06-17T01:30:00+00:00",
                "counter_evidence_ids": ["ev_theme_property_weak_price"],
                "evidence_details": [
                    {
                        "evidence_id": "ev_theme_property_weak_price",
                        "evidence_type": "weak_price",
                        "value": {"avg_abnormal_return": -0.02},
                    }
                ],
            }
            (daily / "signals.jsonl").write_text(json.dumps(newer) + "\n", encoding="utf-8")
            (intraday / "signals.jsonl").write_text(json.dumps(older) + "\n", encoding="utf-8")

            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_property")

            self.assertEqual("new", detail["latest_signal"]["signal_id"])
            self.assertEqual("fake_rebound", detail["latest_signal"]["to_state"])
            self.assertEqual("failed_resurgence", detail["second_wave"]["stage"])

    def test_llm_review_api_records_non_triggering_theme_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "codex-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-17"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({
                    "signal_id": "s1",
                    "theme_id": "theme_mlcc",
                    "theme_name": "MLCC",
                    "display_name": "MLCC / price_up",
                    "from_state": "dormant",
                    "to_state": "fake_rebound",
                    "triggered_at": "2026-06-17T01:30:00+00:00",
                    "why_now": "old logic returned but price was weak",
                    "ranking_features": {"historical_hit_rate": 0.7},
                }, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                payload = json.dumps({"theme_id": "theme_mlcc", "task": "state_explain"}, ensure_ascii=False).encode("utf-8")
                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("POST", "/api/llm-review", body=payload, headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                review = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(201, response.status)
                self.assertEqual("state_explain", review["review"]["task"])
                self.assertTrue(review["review"]["response"]["dry_run"])
                self.assertFalse(review["review"]["can_trigger_state"])

                connection = HTTPConnection(server.server_address[0], server.server_address[1], timeout=3)
                connection.request("GET", "/api/theme-detail?theme_id=theme_mlcc")
                response = connection.getresponse()
                detail = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(200, response.status)
                self.assertEqual("state_explain", detail["llm_reviews"][0]["task"])
                self.assertTrue((reports / "daily" / "llm_reviews.jsonl").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_llm_auto_review_skips_when_provider_is_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "MISSING_CODEX_BASE",
                                "api_key_env": "MISSING_CODEX_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_mlcc", "theme_name": "MLCC", "priority": "P1"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            result = GuiLLMReviewService(root, config_path).auto_review(limit=3, source="unit")

            self.assertEqual("provider_not_configured", result["status"])
            self.assertEqual(0, result["created_count"])
            self.assertFalse((reports / "daily" / "llm_reviews.jsonl").exists())

    def test_llm_auto_review_records_structured_review_for_high_value_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "tasks": {"state_explain": "codex-5.5", "resurrection_review": "codex-5.5"},
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret-key"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps(
                    {
                        "signal_id": "s1",
                        "theme_id": "theme_mlcc",
                        "theme_name": "MLCC",
                        "display_name": "MLCC / 涨价",
                        "priority": "P1",
                        "from_state": "dormant",
                        "to_state": "resurrection",
                        "ranking_score": 0.82,
                        "effective_score": 0.76,
                        "why_now": "涨价催化再次出现且资金确认",
                    },
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                def call(self, task, prompt):
                    return {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "state_explanation": "复燃具备观察价值",
                                            "logic_strength": 0.74,
                                            "catalyst_effectiveness": "涨价新闻和盘面同步",
                                            "capital_confirmation": "龙头强于基准",
                                            "position_risk": "需防冲高回落",
                                            "evidence_gaps": ["缺少连续两日资金确认"],
                                            "watch_triggers": ["放量突破"],
                                            "human_checklist": ["核对涨价覆盖范围"],
                                        },
                                        ensure_ascii=False,
                                    )
                                }
                            }
                        ]
                    }

            with patch("themeflow.gui.service.load_llm_router", return_value=FakeRouter()):
                result = GuiLLMReviewService(root, config_path).auto_review(limit=2, source="unit")

            self.assertEqual("reviewed", result["status"])
            self.assertEqual(1, result["created_count"])
            detail = GuiThemeDetailService(root, config_path).theme_detail("theme_mlcc")
            structured = detail["llm_reviews"][0]["structured"]
            self.assertEqual("llm_review_v1", structured["schema_version"])
            self.assertEqual(0.74, structured["logic_strength"])
            self.assertIn("放量突破", structured["watch_triggers"])

    def test_llm_pre_review_records_bull_bear_synthesis_for_human_review_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": True},
                        "tasks": {
                            "human_pre_review_news": "glm-4",
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "deepseek-r1",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            },
                            "deepseek-r1": {
                                "type": "openai_compatible",
                                "base_url_env": "DEEPSEEK_TEST_BASE",
                                "api_key_env": "DEEPSEEK_TEST_KEY",
                                "model_id": "deepseek-reasoner",
                            },
                            "glm-4": {
                                "type": "openai_compatible",
                                "base_url_env": "GLM_TEST_BASE",
                                "api_key_env": "GLM_TEST_KEY",
                                "model_id": "glm-4-plus",
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps(
                    {
                        "CODEX_TEST_BASE": "https://codex.local/v1",
                        "CODEX_TEST_KEY": "secret",
                        "DEEPSEEK_TEST_BASE": "https://deepseek.local/v1",
                        "DEEPSEEK_TEST_KEY": "secret",
                        "GLM_TEST_BASE": "https://glm.local/v1",
                        "GLM_TEST_KEY": "secret",
                    }
                ),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps(
                    {
                        "signal_id": "s1",
                        "triggered_at": "2026-07-05T10:00:00+08:00",
                        "theme_id": "theme_gold",
                        "theme_name": "黄金",
                        "priority": "P1",
                        "ranking_score": 0.91,
                        "why_now": "金价上涨且资金回流",
                        "timestamp": "2026-07-05T10:00:00+08:00",
                        "ranking_features": {
                            "leader_rs": 0.12,
                            "breadth": 0.58,
                            "capital_intensity": 0.64,
                            "amount_confirmation": 0.72,
                        },
                    },
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                def call(self, task, prompt):
                    payloads = {
                        "human_pre_review_news": {
                            "status": "ok",
                            "items": [{"title": "金价刷新阶段高点", "source": "mock", "published_at": "2026-06-20T09:00:00+08:00", "relevance": "high"}],
                        },
                        "human_pre_review_bull": {"arguments": ["涨幅和资金强度同步", "外部新闻支持催化"]},
                        "human_pre_review_bear": {"arguments": ["需确认午后是否回落", "quote 覆盖不足时应降置信度"]},
                        "human_pre_review_synthesis": {
                            "conclusion": "建议确认",
                            "confidence": "中",
                            "data_gaps": ["观察午后资金延续"],
                            "human_checklist": ["确认黄金股涨幅是否扩散"],
                        },
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            with patch("themeflow.gui.service.load_llm_router", return_value=FakeRouter()):
                result = GuiLLMReviewService(root, config_path).auto_pre_review(limit=3, source="unit", external_news=True)

            self.assertEqual("reviewed", result["status"])
            self.assertEqual(1, result["created_count"])
            review = json.loads((reports / "daily" / "llm_reviews.jsonl").read_text(encoding="utf-8").strip())
            self.assertEqual("human_pre_review", review["review_kind"])
            self.assertEqual("human_pre_review_synthesis", review["task"])
            self.assertFalse(review["can_trigger_state"])
            structured = review["structured"]
            self.assertEqual("human_pre_review_v1", structured["schema_version"])
            self.assertEqual("建议确认", structured["conclusion"])
            self.assertIn("涨幅和资金强度同步", structured["bull_case"])
            self.assertIn("需确认午后是否回落", structured["bear_case"])
            self.assertEqual("ok", structured["external_news"]["status"])
            self.assertEqual(0.91, structured["objective_facts"]["ranking_score"])

    def test_llm_pre_review_external_news_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": False},
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_bank", "theme_name": "银行", "priority": "P2", "ranking_score": 0.7}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                calls = []

                def call(self, task, prompt):
                    self.calls.append(task)
                    payloads = {
                        "human_pre_review_bull": {"arguments": ["低位反弹"]},
                        "human_pre_review_bear": {"arguments": ["持续性不足"]},
                        "human_pre_review_synthesis": {"conclusion": "建议观察", "confidence": "低", "data_gaps": [], "human_checklist": []},
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            fake = FakeRouter()
            with patch("themeflow.gui.service.load_llm_router", return_value=fake):
                result = GuiLLMReviewService(root, config_path).auto_pre_review(limit=1, source="unit", external_news=False)

            self.assertEqual("reviewed", result["status"])
            self.assertNotIn("human_pre_review_news", fake.calls)
            review = json.loads((reports / "daily" / "llm_reviews.jsonl").read_text(encoding="utf-8").strip())
            self.assertEqual(False, review["structured"]["external_news"]["enabled"])
            self.assertEqual("disabled", review["structured"]["external_news"]["status"])
            self.assertEqual([], review["structured"]["external_news"]["items"])

    def test_llm_pre_review_uses_local_news_without_news_llm_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            local_news = root / "local_news"
            local_news.mkdir()
            (local_news / "Financial_Express.json").write_text(
                json.dumps(
                    [
                        {
                            "id": 100,
                            "date": "2026-07-05 09:35:00",
                            "text": "**COMEX黄金刷新阶段高点**\n避险需求推动金价走强，黄金股盘中活跃。",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                json.dumps({"reports_root": str(reports), "human_pre_review_news_sources": [str(local_news)]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": True},
                        "tasks": {
                            "human_pre_review_news": "codex-5.5",
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-07-05"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps(
                    {
                        "signal_id": "s1",
                        "triggered_at": "2026-07-05T10:00:00+08:00",
                        "theme_id": "theme_gold",
                        "theme_name": "黄金",
                        "display_name": "黄金 / 贵金属",
                        "priority": "P1",
                        "ranking_score": 0.91,
                        "why_now": "金价上涨且资金回流",
                        "ranking_features": {
                            "breadth": 0.58,
                            "capital_intensity": 0.64,
                            "amount_confirmation": 0.72,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                def __init__(self):
                    self.calls = []

                def call(self, task, prompt):
                    self.calls.append(task)
                    if task == "human_pre_review_news":
                        raise AssertionError("human_pre_review_news should not be called for local news evidence")
                    payloads = {
                        "human_pre_review_bull": {"arguments": ["本地新闻显示金价催化仍新鲜"]},
                        "human_pre_review_bear": {"arguments": ["需确认黄金股扩散是否延续"]},
                        "human_pre_review_synthesis": {
                            "conclusion": "建议确认",
                            "confidence": "中",
                            "data_gaps": [],
                            "human_checklist": ["核对盘中资金是否继续扩散"],
                        },
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            fake = FakeRouter()
            with patch("themeflow.gui.service.load_llm_router", return_value=fake):
                result = GuiLLMReviewService(root, config_path).auto_pre_review(limit=1, source="unit", external_news=True)

            self.assertEqual("reviewed", result["status"])
            self.assertEqual(["human_pre_review_bull", "human_pre_review_bear", "human_pre_review_synthesis"], fake.calls)
            review = json.loads((reports / "daily" / "llm_reviews.jsonl").read_text(encoding="utf-8").strip())
            news = review["structured"]["external_news"]
            self.assertEqual("ok", news["status"])
            self.assertEqual(1, len(news["items"]))
            self.assertIn("COMEX黄金刷新阶段高点", news["items"][0]["title"])
            self.assertEqual("local_news", review["prompt_summary"]["external_news_source"])

    def test_llm_pre_review_scheduler_skips_existing_daily_targets_until_new_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": False},
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            signals_path = daily / "signals.jsonl"
            signals_path.write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_gold", "theme_name": "黄金", "priority": "P1", "ranking_score": 0.91}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                calls: list[str] = []

                def call(self, task, prompt):
                    self.calls.append(task)
                    payloads = {
                        "human_pre_review_bull": {"arguments": ["资金回流"]},
                        "human_pre_review_bear": {"arguments": ["外部新闻缺失"]},
                        "human_pre_review_synthesis": {"conclusion": "建议观察", "confidence": "中", "data_gaps": [], "human_checklist": []},
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            fake = FakeRouter()
            progress_events: list[dict[str, object]] = []
            with patch("themeflow.gui.service.load_llm_router", return_value=fake):
                first = GuiLLMReviewService(root, config_path).auto_pre_review(limit=20, source="scheduler", external_news=False, progress=progress_events.append)
                second = GuiLLMReviewService(root, config_path).auto_pre_review(limit=20, source="scheduler", external_news=False, progress=progress_events.append)
                with signals_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"signal_id": "s2", "theme_id": "theme_bank", "theme_name": "银行", "priority": "P1", "ranking_score": 0.88}, ensure_ascii=False) + "\n")
                third = GuiLLMReviewService(root, config_path).auto_pre_review(limit=20, source="scheduler", external_news=False, progress=progress_events.append)

            self.assertEqual("reviewed", first["status"])
            self.assertEqual(1, first["created_count"])
            self.assertEqual("already_reviewed_today", second["status"])
            self.assertEqual(0, second["created_count"])
            self.assertEqual("reviewed", third["status"])
            self.assertEqual(1, third["created_count"])
            rows = [json.loads(line) for line in (reports / "daily" / "llm_reviews.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(["s1", "s2"], [row["signal_id"] for row in rows])
            self.assertIn("skip", [str(item.get("stage") or "") for item in progress_events])

    def test_llm_pre_review_gui_manual_reruns_existing_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": False},
                        "tasks": {
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-07-05"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_gold", "theme_name": "黄金", "priority": "P1", "ranking_score": 0.91}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            ledger = reports / "daily" / "llm_reviews.jsonl"
            ledger.parent.mkdir(parents=True, exist_ok=True)
            ledger.write_text(
                json.dumps(
                    {
                        "review_id": "old",
                        "review_kind": "human_pre_review",
                        "timestamp": "2026-07-05T00:00:00+00:00",
                        "created_at": "2026-07-05T00:00:00+00:00",
                        "theme_id": "theme_gold",
                        "signal_id": "s1",
                        "source_signal_id": "s1",
                        "structured": {"schema_version": "human_pre_review_v1", "external_news": {"status": "no_source"}},
                        "can_trigger_state": False,
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            class FakeRouter:
                def call(self, task, prompt):
                    payloads = {
                        "human_pre_review_bull": {"arguments": ["本地复核刷新"]},
                        "human_pre_review_bear": {"arguments": ["仍需人工确认"]},
                        "human_pre_review_synthesis": {"conclusion": "建议观察", "confidence": "中", "data_gaps": [], "human_checklist": []},
                    }
                    return {"choices": [{"message": {"content": json.dumps(payloads[task], ensure_ascii=False)}}]}

            with patch("themeflow.gui.service.load_llm_router", return_value=FakeRouter()):
                result = GuiLLMReviewService(root, config_path).auto_pre_review(limit=1, source="gui", external_news=False)

            self.assertEqual("reviewed", result["status"])
            self.assertEqual(1, result["created_count"])
            rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(2, len(rows))
            self.assertEqual("gui", rows[-1]["source"])

    def test_llm_pre_review_provider_error_fails_closed_without_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports = root / "reports"
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(reports)}), encoding="utf-8")
            (root / "configs" / "llm_routes.json").write_text(
                json.dumps(
                    {
                        "features": {"human_pre_review_enabled": True, "external_news_agent_enabled": True},
                        "tasks": {
                            "human_pre_review_news": "codex-5.5",
                            "human_pre_review_bull": "codex-5.5",
                            "human_pre_review_bear": "codex-5.5",
                            "human_pre_review_synthesis": "codex-5.5",
                        },
                        "providers": {
                            "codex-5.5": {
                                "type": "openai_compatible",
                                "base_url_env": "CODEX_TEST_BASE",
                                "api_key_env": "CODEX_TEST_KEY",
                                "model_id": "gpt-5.5",
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "configs" / "llm_secrets.local.json").write_text(
                json.dumps({"CODEX_TEST_BASE": "https://codex.local/v1", "CODEX_TEST_KEY": "secret"}),
                encoding="utf-8",
            )
            daily = reports / "daily" / "2026-06-20"
            daily.mkdir(parents=True)
            (daily / "signals.jsonl").write_text(
                json.dumps({"signal_id": "s1", "theme_id": "theme_gold", "theme_name": "黄金", "priority": "P1", "ranking_score": 0.91}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            class FailingRouter:
                def call(self, task, prompt):
                    if task == "human_pre_review_news":
                        return {"choices": [{"message": {"content": json.dumps({"status": "ok", "items": []})}}]}
                    raise RuntimeError("remote disconnected")

            with patch("themeflow.gui.service.load_llm_router", return_value=FailingRouter()):
                result = GuiLLMReviewService(root, config_path).auto_pre_review(limit=1, source="unit", external_news=True)

            self.assertEqual("provider_error", result["status"])
            self.assertEqual(0, result["created_count"])
            self.assertEqual("human_pre_review_bull", result["failed_task"])
            self.assertIn("remote disconnected", result["error"])
            self.assertFalse((reports / "daily" / "llm_reviews.jsonl").exists())

    def test_static_files_reject_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")
            server = ThemeFlowGuiServer(("127.0.0.1", 0), root, config_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with socket.create_connection(server.server_address, timeout=3) as client:
                    client.sendall(b"GET /../server.py HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                    response = b""
                    while True:
                        chunk = client.recv(4096)
                        if not chunk:
                            break
                        response += chunk
                self.assertNotIn(b"200 OK", response.splitlines()[0])
                self.assertNotIn(b"ThemeFlowGuiServer", response)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()




