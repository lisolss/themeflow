import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import IndustryPlaybookDraft
from themeflow.opportunity.playbook_versions import PlaybookVersionStore, PublishError


class PlaybookVersionTests(unittest.TestCase):
    def _draft(self):
        return IndustryPlaybookDraft(
            input_industry_name="创新药",
            industry_id="industry_demo",
            generated_at="2026-08-08T10:00:00+08:00",
            model="test-model",
            prompt_version="playbook_generation_v1",
            draft_payload={"industry_id": "industry_demo", "name": "创新药", "keywords": ["创新药"]},
            research_gaps=[],
        )

    def test_dry_run_or_gate_failure_cannot_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlaybookVersionStore(Path(tmp))
            draft = self._draft()
            draft.dry_run = True
            with self.assertRaises(PublishError):
                store.publish(draft, confirmation={"operator": "test"})
            draft.dry_run = False
            with self.assertRaises(PublishError):
                store.publish(draft, confirmation={"operator": "test"}, gate_errors=["invalid"])

    def test_publish_requires_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlaybookVersionStore(Path(tmp))
            with self.assertRaises(PublishError):
                store.publish(self._draft(), confirmation={"operator": "test"})

    def test_published_version_is_immutable_and_changed_payload_gets_new_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlaybookVersionStore(Path(tmp))
            first = store.publish(self._draft(), confirmation={"operator": "test", "confirmed": True})
            first_path = Path(tmp) / "playbooks" / "industry_demo" / "versions" / f"{first['version_id']}.json"
            original = first_path.read_text(encoding="utf-8")
            changed = self._draft()
            changed.draft_payload["keywords"].append("CDE")
            second = store.publish(changed, confirmation={"operator": "test", "confirmed": True})
            self.assertNotEqual(first["version_id"], second["version_id"])
            self.assertIn(".v1.", first["version_id"])
            self.assertIn(".v2.", second["version_id"])
            self.assertEqual(original, first_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
