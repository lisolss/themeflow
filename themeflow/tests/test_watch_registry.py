import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import OpportunityStage, WatchStatus
from themeflow.opportunity.watch_registry import WatchRegistry


class WatchRegistryTests(unittest.TestCase):
    def test_add_only_requires_industry_name_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watch_registry.json"
            first = WatchRegistry(path)
            record = first.add("创新药")
            self.assertEqual(record.status, WatchStatus.PLAYBOOK_PENDING)
            self.assertEqual(record.opportunity_stage, OpportunityStage.BASELINE)
            self.assertIsNone(record.playbook_version)
            self.assertEqual(record.source_watermarks, {})
            self.assertEqual(record.pending_verification_ids, [])

            second = WatchRegistry(path)
            restored = second.get(record.industry_id)
            self.assertIsNotNone(restored)
            self.assertEqual(restored.industry_name, "创新药")
            self.assertEqual(restored.industry_id, record.industry_id)
            self.assertIsNotNone(restored.next_run_at)

    def test_same_name_gets_stable_id_and_duplicate_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = WatchRegistry(Path(tmp) / "watch_registry.json")
            first = registry.add("  创新药 ")
            second = registry.add("创新药")
            self.assertEqual(first.industry_id, second.industry_id)
            self.assertEqual(len(registry.list()), 1)

    def test_pause_resume_archive_preserves_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = WatchRegistry(Path(tmp) / "watch_registry.json")
            record = registry.add("生猪")
            registry.pause(record.industry_id)
            self.assertEqual(registry.get(record.industry_id).status, WatchStatus.PAUSED)
            registry.resume(record.industry_id)
            self.assertEqual(registry.get(record.industry_id).status, WatchStatus.PLAYBOOK_PENDING)
            registry.archive(record.industry_id)
            self.assertEqual(registry.get(record.industry_id).status, WatchStatus.ARCHIVED)
            self.assertEqual(len(registry.list(include_archived=True)), 1)

    def test_legacy_record_uses_phase_two_defaults_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watch_registry.json"
            path.write_text(
                '{"records":[{"industry_id":"industry_demo","industry_name":"创新药","normalized_industry_name":"创新药","status":"active","created_at":"2026-08-01T10:00:00+08:00","updated_at":"2026-08-01T10:00:00+08:00","next_run_at":"2026-08-01T10:30:00+08:00"}]}',
                encoding="utf-8",
            )
            record = WatchRegistry(path).get("industry_demo")
            self.assertEqual(record.source_watermarks, {})
            self.assertEqual(record.pending_verification_ids, [])
            self.assertEqual(record.opportunity_stage, OpportunityStage.BASELINE)
            self.assertEqual(record.theme_state, "unknown")
            self.assertEqual(record.registry_revision, 1)

    def test_phase_two_fields_are_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = WatchRegistry(Path(tmp) / "watch_registry.json")
            record = registry.add("铜")
            record.playbook_version = "copper.v1.hash"
            record.next_run_at = "2026-08-08T10:00:00+08:00"
            record.source_watermarks = {"telegram:financial_express": {"last_item_id": "9"}}
            record.pending_verification_ids = ["verify_1"]
            record.evaluation_as_of = "2026-08-08T09:30:00+08:00"
            registry.save_record(record)
            restored = WatchRegistry(path=Path(tmp) / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.playbook_version, "copper.v1.hash")
            self.assertEqual(restored.source_watermarks["telegram:financial_express"]["last_item_id"], "9")
            self.assertEqual(restored.pending_verification_ids, ["verify_1"])
            self.assertEqual(restored.evaluation_as_of, "2026-08-08T09:30:00+08:00")


if __name__ == "__main__":
    unittest.main()
