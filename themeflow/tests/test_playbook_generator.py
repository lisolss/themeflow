import json
import unittest
from pathlib import Path

from themeflow.opportunity.playbook_generator import DraftGenerationError, generate_playbook_draft


class FakeRouter:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def call(self, task, prompt):
        self.calls.append((task, prompt))
        return self.response


class PlaybookGeneratorTests(unittest.TestCase):
    def test_openai_response_is_parsed_into_draft_envelope(self):
        content = json.dumps({"industry_id": "industry_demo", "name": "创新药"}, ensure_ascii=False)
        router = FakeRouter({"choices": [{"message": {"content": content}}]})
        draft = generate_playbook_draft("创新药", router=router, industry_id="industry_demo")
        self.assertEqual("generated", draft.generation_status)
        self.assertEqual("industry_demo", draft.draft_payload["industry_id"])
        self.assertEqual("playbook_generation", router.calls[0][0])
        self.assertIn("严格 JSON", router.calls[0][1])

    def test_dry_run_is_explicit_and_has_no_publishable_payload(self):
        router = FakeRouter({"dry_run": True, "model": "gpt-5.5"})
        draft = generate_playbook_draft("创新药", router=router, industry_id="industry_demo")
        self.assertEqual("dry_run", draft.generation_status)
        self.assertTrue(draft.dry_run)
        self.assertIsNone(draft.draft_payload)

    def test_malformed_json_fails_closed(self):
        router = FakeRouter({"choices": [{"message": {"content": "not-json"}}]})
        with self.assertRaises(DraftGenerationError):
            generate_playbook_draft("创新药", router=router, industry_id="industry_demo")

    def test_provider_timeout_fails_closed_as_generation_error(self):
        class TimeoutRouter:
            def call(self, task, prompt):
                raise TimeoutError("provider timeout")
        with self.assertRaises(DraftGenerationError):
            generate_playbook_draft("创新药", router=TimeoutRouter(), industry_id="industry_demo")


if __name__ == "__main__":
    unittest.main()
