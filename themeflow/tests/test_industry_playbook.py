import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.playbook_generator import build_playbook_prompt, generate_playbook_draft
from themeflow.opportunity.playbook import load_playbook, playbook_version_hash, validate_playbook
from themeflow.opportunity.watch_registry import stable_industry_id


FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


def fixture_payload():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["industry_id"] = stable_industry_id("创新药")
    return payload


class IndustryPlaybookTests(unittest.TestCase):
    def test_generation_prompt_requires_canonical_gate_schema(self):
        prompt = build_playbook_prompt("创新药", stable_industry_id("创新药"))
        for field in (
            "industry_id", "name", "aliases", "exclusions", "keywords", "synonyms",
            "supply_chain", "drivers", "indicators", "event_taxonomy",
            "transmission_graph", "companies", "claim_templates", "invalidators",
            "sources", "support_paths", "counter_paths", "tracking_policy", "alert_policy",
        ):
            self.assertIn(f'"{field}"', prompt)
        self.assertIn("event_driven", prompt)
        self.assertIn("不得再包裹 draft_payload", prompt)
        self.assertIn("六位数字", prompt)
        self.assertIn("policy_change", prompt)
        self.assertIn("clinical_readout", prompt)
        self.assertIn("url 字段无法核验时省略", prompt)
        self.assertIn("每个 source 必须有 frequency", prompt)

    def test_generator_unwraps_nested_draft_payload_from_llm(self):
        payload = fixture_payload()

        class Router:
            def call(self, task, prompt):
                self.task = task
                return {
                    "model": "test-model",
                    "choices": [{"message": {"content": json.dumps({"draft_payload": payload}, ensure_ascii=False)}}],
                }

        draft = generate_playbook_draft(
            "创新药",
            router=Router(),
            industry_id=payload["industry_id"],
        )
        self.assertEqual(draft.draft_payload, payload)

    def test_valid_generated_playbook_passes_schema_and_deep_gate(self):
        payload = fixture_payload()
        result = validate_playbook(payload, expected_industry_id=payload["industry_id"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(2, result.counts["indicators"])
        self.assertEqual(2, result.counts["companies"])

    def test_missing_driver_fails(self):
        payload = fixture_payload()
        payload["drivers"] = []
        result = validate_playbook(payload, expected_industry_id=payload["industry_id"])
        self.assertFalse(result.ok)
        self.assertTrue(any("driver" in error for error in result.errors))

    def test_invalid_company_code_fails(self):
        payload = fixture_payload()
        payload["companies"][0]["code"] = "abc"
        result = validate_playbook(payload, expected_industry_id=payload["industry_id"])
        self.assertFalse(result.ok)
        self.assertTrue(any("company" in error or "code" in error for error in result.errors))

    def test_unknown_event_type_fails(self):
        payload = fixture_payload()
        payload["event_taxonomy"]["made_up_event"] = ["x"]
        result = validate_playbook(payload, expected_industry_id=payload["industry_id"])
        self.assertFalse(result.ok)
        self.assertTrue(any("event" in error for error in result.errors))

    def test_loader_and_content_hash_are_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "playbook.json"
            payload = fixture_payload()
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(payload, load_playbook(path))
            first = playbook_version_hash(payload)
            payload["keywords"].append({"term": "CDE", "confidence": 0.7, "discovery_reason": "监管关键词"})
            self.assertNotEqual(first, playbook_version_hash(payload))


if __name__ == "__main__":
    unittest.main()
