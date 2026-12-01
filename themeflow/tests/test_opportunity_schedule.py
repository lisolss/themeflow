import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import OpportunityStage, WatchStatus
from themeflow.opportunity.watch_registry import WatchRegistry


class OpportunityScheduleTests(unittest.TestCase):
    def _setup_watch(self, root: Path) -> str:
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.status = WatchStatus.ACTIVE
        record.playbook_version = "industry_demo.v1.hash"
        record.opportunity_stage = OpportunityStage.ACCUMULATING_EVIDENCE
        registry.save_record(record)
        playbook = {"industry_id": record.industry_id, "name": "创新药", "companies": []}
        path = root / "data" / "opportunity" / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version_id": record.playbook_version, "playbook": playbook}, ensure_ascii=False), encoding="utf-8")
        return record.industry_id

    def test_runtime_cli_executes_one_slot_and_writes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_watch(root)
            output = root / "runtime.json"
            completed = subprocess.run(
                [sys.executable, "-m", "themeflow.opportunity_runtime_cli",
                 "--project-root", str(root), "--phase", "pre_market",
                 "--as-of", "2026-08-16T10:00:00+08:00", "--output", str(output)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["phase"], "pre_market")

    def test_main_chain_scripts_call_opportunity_runtime_non_blocking(self):
        root = Path(__file__).resolve().parents[1]
        for name, phase in (("pre_market.ps1", "pre_market"), ("intraday.ps1", "intraday"), ("post_market.ps1", "post_market")):
            text = (root / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn("opportunity_runtime_cli", text, name)
            self.assertIn(f"--phase {phase}", text, name)
            self.assertIn("LASTEXITCODE", text, name)
            expected_dir = "$SlotDir" if name == "intraday.ps1" else "$DayDir"
            expected_output = f'Join-Path {expected_dir} "opportunity_runtime_{phase}.json"'
            self.assertIn(expected_output, text, name)
            if name == "intraday.ps1":
                self.assertIn("--intraday-quotes $IntradayQuotes", text, name)

    def test_runtime_cli_reports_bad_intraday_payload_without_uncaught_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_watch(root)
            quotes = root / "broken_quotes.json"
            quotes.write_text("not-json", encoding="utf-8")
            output = root / "runtime.json"
            completed = subprocess.run(
                [sys.executable, "-m", "themeflow.opportunity_runtime_cli",
                 "--project-root", str(root), "--phase", "intraday",
                 "--intraday-quotes", str(quotes), "--output", str(output)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(completed.returncode, 1)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "stale")
            self.assertIn("JSON", payload["error"].upper())

    def test_runtime_cli_dry_run_does_not_write_project_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_watch(root)
            output = root / "dry_run.json"
            completed = subprocess.run(
                [sys.executable, "-m", "themeflow.opportunity_runtime_cli",
                 "--project-root", str(root), "--phase", "pre_market",
                 "--as-of", "2026-08-29T08:30:00+08:00",
                 "--dry-run", "--output", str(output)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(output.exists())
            self.assertFalse((root / "data" / "opportunity" / "opportunity_snapshots.jsonl").exists())
            self.assertFalse((root / "data" / "opportunity" / "evidence_units.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
