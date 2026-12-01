import json
import socket
import threading
from threading import Event
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from themeflow.opportunity_gui.server import OpportunityGuiServer
from themeflow.opportunity_gui.service import OpportunityGuiService
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.watch_registry import WatchRegistry


class _FakeDraft:
    def __init__(self, industry_id):
        self.input_industry_name = "人工智能"
        self.industry_id = industry_id
        self.generated_at = "2026-09-03T01:00:00+08:00"
        self.model = "gpt-5.6-sol"
        self.prompt_version = "test"
        self.draft_payload = {
            "industry_id": industry_id,
            "name": "人工智能",
            "aliases": [],
            "exclusions": [],
            "keywords": [{"term": "AI", "confidence": 0.9, "discovery_reason": "test"}],
            "synonyms": [],
            "supply_chain": [{"stage": "software", "entities": ["AI"]}],
            "drivers": [{"driver_id": "d1", "name": "需求", "description": "test", "confidence": 0.9, "discovery_reason": "test"}],
            "indicators": [{"indicator_id": "i1", "name": "订单", "unit": "event", "frequency": "daily", "lag_days": 0, "confidence": 0.9, "discovery_reason": "test", "source_ids": ["src1"]}],
            "event_taxonomy": {"demand_change": {"description": "test"}},
            "transmission_graph": [{"from": "需求", "to": "收入", "lag": "short"}],
            "companies": [],
            "claim_templates": [{"claim_id": "c1", "claim": "test", "next_verification": "官方确认"}],
            "invalidators": ["官方否认"],
            "sources": [{"source_id": "src1", "source_family": "官方", "source_type": "official", "tier": "S", "frequency": "daily", "query_template": "AI 订单"}],
            "support_paths": [{"path_id": "sp1", "nodes": ["需求", "收入"]}],
            "counter_paths": [{"path_id": "cp1", "nodes": ["需求下降", "收入下降"]}],
            "tracking_policy": {"base_frequency": "daily"},
            "alert_policy": {"new": {"frequency": "daily"}},
        }
        self.research_gaps = []
        self.generation_status = "generated"
        self.dry_run = False
        self.gate_status = "not_checked"
        self.gate_errors = None
        self.draft_id = ""

    def to_dict(self):
        return self.__dict__.copy()


class OpportunityGuiTests(unittest.TestCase):
    def _root(self, tmp):
        root = Path(tmp)
        (root / "configs").mkdir(parents=True)
        (root / "configs" / "llm_routes.json").write_text("{}", encoding="utf-8")
        return root

    def test_service_refreshes_registry_from_disk_after_external_runtime_update(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            service = OpportunityGuiService(root)
            external = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
            external.add("商业航天")
            self.assertEqual(["商业航天"], [row["industry_name"] for row in service.list_industries()["records"]])

    def test_service_lists_watches_and_archive_is_reversible(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            service = OpportunityGuiService(root)
            record = service.add_industry("创新药")
            self.assertEqual(record["status"], "playbook_pending")
            service.archive_industry(record["industry_id"])
            self.assertEqual(service.list_industries()["records"], [])
            self.assertEqual(len(service.list_industries(include_archived=True)["records"]), 1)
            restored = service.resume_industry(record["industry_id"])
            self.assertEqual(restored["status"], "playbook_pending")

    def test_service_rejects_duplicate_inflight_draft_generation(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            service = OpportunityGuiService(root)
            record = service.add_industry("人工智能")
            started = Event()
            release = Event()
            calls = []
            errors = []

            def fake_generate(*_args, **_kwargs):
                calls.append(1)
                if len(calls) == 1:
                    started.set()
                    release.wait(timeout=3)
                return _FakeDraft(record["industry_id"])

            def run_first():
                try:
                    service.generate_draft(record["industry_id"])
                except Exception as exc:
                    errors.append(exc)

            with patch("themeflow.opportunity_gui.service.generate_playbook_draft", side_effect=fake_generate), patch(
                "themeflow.opportunity_gui.service.load_llm_router", return_value=object()
            ):
                first = threading.Thread(target=run_first)
                first.start()
                self.assertTrue(started.wait(timeout=1))
                with self.assertRaisesRegex(ValueError, "already in progress"):
                    service.generate_draft(record["industry_id"])
                release.set()
                first.join(timeout=3)
            self.assertFalse(first.is_alive())
            self.assertEqual([], errors)
            self.assertEqual(1, len(calls))
    def test_service_rejects_rename_and_manual_playbook_payload(self):
        with TemporaryDirectory() as tmp:
            service = OpportunityGuiService(self._root(tmp))
            with self.assertRaises(ValueError):
                service.add_industry("创新药", extra={"name": "人工智能"})
            with self.assertRaises(ValueError):
                service.update_industry("missing", {"playbook": {}})

    def test_server_version_and_industry_api_use_sidecar_only(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            OpportunityGuiService(root).add_industry("创新药")
            server = OpportunityGuiServer(("127.0.0.1", 0), root)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection(*server.server_address, timeout=3)
                conn.request("GET", "/api/version")
                response = conn.getresponse()
                status, body = response.status, response.read()
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["port"], server.server_address[1])
                conn.close()
                conn = HTTPConnection(*server.server_address, timeout=3)
                conn.request("GET", "/api/industries")
                response = conn.getresponse()
                payload = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(payload["records"][0]["industry_name"], "创新药")
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_server_rejects_static_path_traversal(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            server = OpportunityGuiServer(("127.0.0.1", 0), root)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection(*server.server_address, timeout=3)
                conn.request("GET", "/../service.py")
                response = conn.getresponse()
                body = response.read()
                self.assertNotEqual(response.status, 200)
                self.assertNotIn(b"OpportunityGuiService", body)
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_generate_validate_publish_requires_explicit_confirmation(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            service = OpportunityGuiService(root)
            record = service.add_industry("人工智能")
            draft = _FakeDraft(record["industry_id"])
            with patch("themeflow.opportunity_gui.service.generate_playbook_draft", return_value=draft), patch(
                "themeflow.opportunity_gui.service.load_llm_router", return_value=object()
            ):
                generated = service.generate_draft(record["industry_id"])
            self.assertTrue(generated["draft_id"].endswith(record["industry_id"]))
            validation = service.validate_draft(record["industry_id"])
            self.assertTrue(validation["ok"])
            with self.assertRaises(ValueError):
                service.publish_draft(record["industry_id"], {"confirmed": False, "operator": "tester"})

    def test_server_api_add_archive_resume_and_rejects_extra_fields(self):
        with TemporaryDirectory() as tmp:
            root = self._root(tmp)
            server = OpportunityGuiServer(("127.0.0.1", 0), root)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def post(path, payload):
                    conn = HTTPConnection(*server.server_address, timeout=3)
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
                    response = conn.getresponse()
                    result = response.status, json.loads(response.read())
                    conn.close()
                    return result

                status, created = post("/api/industries", {"industry_name": "创新药"})
                self.assertEqual(status, 201)
                industry_id = created["industry_id"]
                status, _ = post("/api/industries", {"industry_name": "人工智能", "playbook": {}})
                self.assertEqual(status, 400)
                status, archived = post(f"/api/industries/{industry_id}/archive", {})
                self.assertEqual(status, 200)
                self.assertEqual(archived["status"], "archived")
                status, resumed = post(f"/api/industries/{industry_id}/resume", {})
                self.assertEqual(status, 200)
                self.assertEqual(resumed["status"], "playbook_pending")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_static_ui_and_launcher_are_isolated(self):
        index = Path("themeflow/opportunity_gui/static/index.html")
        app = Path("themeflow/opportunity_gui/static/app.js")
        css = Path("themeflow/opportunity_gui/static/style.css")
        launcher = Path("scripts/opportunity_gui.ps1")
        self.assertTrue(index.exists())
        self.assertTrue(app.exists())
        self.assertTrue(css.exists())
        self.assertTrue(launcher.exists())
        self.assertIn("行业管理", index.read_text(encoding="utf-8"))
        self.assertIn("/api/industries", app.read_text(encoding="utf-8"))
        launcher_text = launcher.read_text(encoding="utf-8")
        self.assertIn("8766", launcher_text)
        self.assertNotIn("themeflow.gui.server", launcher_text)
        self.assertNotIn("[string]$Host", launcher_text)
        self.assertIn("$BindHost", launcher_text)

    def test_static_ui_renders_gate_validation_details(self):
        app = Path("themeflow/opportunity_gui/static/app.js")
        css = Path("themeflow/opportunity_gui/static/style.css")
        app_text = app.read_text(encoding="utf-8")
        css_text = css.read_text(encoding="utf-8")
        self.assertIn("validation.errors", app_text)
        self.assertIn("validation.warnings", app_text)
        self.assertIn("Gate校验结果", app_text)
        self.assertIn(".validation-errors", css_text)
    def test_static_ui_exposes_draft_generation_progress_and_duplicate_guard(self):
        app = Path("themeflow/opportunity_gui/static/app.js")
        app_text = app.read_text(encoding="utf-8")
        self.assertIn("busyAction", app_text)
        self.assertIn("正在生成 Draft", app_text)
        self.assertIn("请勿重复点击", app_text)
        self.assertIn("setActionBusy", app_text)
    def test_cli_defaults_to_isolated_port(self):
        from themeflow.opportunity_gui_cli import build_parser
        args = build_parser().parse_args([])
        self.assertEqual(args.port, 8766)


if __name__ == "__main__":
    unittest.main()





