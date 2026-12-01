import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.cli import main
from themeflow.opportunity.watch_registry import WatchRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


class FakeRouter:
    def call(self, task, prompt):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        payload["industry_id"] = prompt.split("系统行业ID：", 1)[1].splitlines()[0].strip()
        return {"model": "test-model", "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]}


class IndustryCliTests(unittest.TestCase):
    def _run(self, argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(argv)
        rows = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        return code, rows

    def test_only_industry_name_starts_watch_and_survives_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, rows = self._run(["industry-watch", "add", "创新药", "--project-root", tmp])
            self.assertEqual(code, 0)
            self.assertEqual(rows[-1]["status"], "playbook_pending")
            code, rows = self._run(["industry-watch", "list", "--project-root", tmp])
            self.assertEqual(code, 0)
            self.assertEqual(rows[-1]["records"][0]["industry_name"], "创新药")

    def test_generate_validate_publish_enters_active_watch_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._run(["industry-watch", "add", "创新药", "--project-root", tmp])
            config = Path(tmp) / "configs" / "llm_routes.json"
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({"tasks": {}, "providers": {}}, ensure_ascii=False), encoding="utf-8")
            with patch("themeflow.cli.load_llm_router", return_value=FakeRouter()):
                code, rows = self._run(["industry-watch", "generate", "创新药", "--project-root", tmp, "--routes-config", str(config)])
            self.assertEqual(code, 0)
            self.assertEqual(rows[-1]["generation_status"], "generated")
            code, rows = self._run(["industry-watch", "validate", "创新药", "--project-root", tmp])
            self.assertEqual(code, 0)
            self.assertTrue(rows[-1]["ok"])
            code, rows = self._run(["industry-watch", "publish", "创新药", "--project-root", tmp, "--confirm", "--operator", "test"])
            self.assertEqual(code, 0)
            self.assertEqual(rows[-1]["status"], "active")
            record = WatchRegistry(Path(tmp) / "data" / "opportunity" / "watch_registry.json").get("创新药")
            self.assertEqual(record.status.value, "active")
            self.assertTrue(record.playbook_version)

    def test_dry_run_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._run(["industry-watch", "add", "创新药", "--project-root", tmp])
            config = Path(tmp) / "configs" / "llm_routes.json"
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({"tasks": {}, "providers": {}}, ensure_ascii=False), encoding="utf-8")
            class DryRouter:
                def call(self, task, prompt):
                    return {"dry_run": True, "model": "test-model"}
            with patch("themeflow.cli.load_llm_router", return_value=DryRouter()):
                code, rows = self._run(["industry-watch", "generate", "创新药", "--project-root", tmp, "--routes-config", str(config)])
            self.assertEqual(code, 0)
            self.assertEqual(rows[-1]["generation_status"], "dry_run")
            code, rows = self._run(["industry-watch", "publish", "创新药", "--project-root", tmp, "--confirm", "--operator", "test"])
            self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.cli import main


class IndustryDoctorTests(unittest.TestCase):
    def test_doctor_reports_playbook_health_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            main(["industry-watch", "add", "创新药", "--project-root", tmp])
            config = Path(tmp) / "configs" / "llm_routes.json"
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({"tasks": {}, "providers": {}}, ensure_ascii=False), encoding="utf-8")
            payload = json.loads((Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json").read_text(encoding="utf-8"))
            class Router:
                def call(self, task, prompt):
                    industry_id = prompt.split("系统行业ID：", 1)[1].splitlines()[0].strip()
                    payload_copy = dict(payload)
                    payload_copy["industry_id"] = industry_id
                    return {"model": "test", "choices": [{"message": {"content": json.dumps(payload_copy, ensure_ascii=False)}}]}
            with patch("themeflow.cli.load_llm_router", return_value=Router()):
                main(["industry-watch", "generate", "创新药", "--project-root", tmp, "--routes-config", str(config)])
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = main(["industry-doctor", "--project-root", tmp, "--all"])
            self.assertEqual(0, code)
            result = json.loads(stream.getvalue())
            self.assertTrue(result["ok"])
            self.assertEqual(2, result["records"][0]["indicators_count"])
            self.assertEqual(2, result["records"][0]["companies_count"])


if __name__ == "__main__":
    unittest.main()
