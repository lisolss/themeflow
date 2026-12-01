import json
import unittest
from pathlib import Path

from themeflow.opportunity.playbook_gate import GateResult, validate_draft_payload
from themeflow.opportunity.watch_registry import stable_industry_id

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


def fixture_payload():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["industry_id"] = stable_industry_id("创新药")
    return payload


class PlaybookGateTests(unittest.TestCase):
    def test_missing_support_or_counter_path_is_rejected(self):
        payload = fixture_payload()
        payload["support_paths"] = []
        result = validate_draft_payload(payload, input_industry_name="创新药")
        self.assertFalse(result.ok)
        self.assertTrue(any("support" in error for error in result.errors))

        payload = fixture_payload()
        payload["counter_paths"] = []
        result = validate_draft_payload(payload, input_industry_name="创新药")
        self.assertFalse(result.ok)
        self.assertTrue(any("counter" in error for error in result.errors))

    def test_ambiguous_keyword_without_exclusion_is_rejected(self):
        payload = fixture_payload()
        payload["keywords"].append({"term": "铜", "confidence": 0.8, "discovery_reason": "test"})
        payload["exclusions"] = []
        result = validate_draft_payload(payload, input_industry_name="创新药")
        self.assertFalse(result.ok)
        self.assertTrue(any("ambigu" in error for error in result.errors))

    def test_llm_cannot_supply_control_state_or_buy(self):
        payload = fixture_payload()
        payload["opportunity_stage"] = "market_confirmed"
        payload["buy"] = True
        result = validate_draft_payload(payload, input_industry_name="创新药")
        self.assertFalse(result.ok)
        self.assertTrue(any("control" in error for error in result.errors))


if __name__ == "__main__":
    unittest.main()
