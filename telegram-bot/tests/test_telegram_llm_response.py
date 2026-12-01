import json
import unittest
from unittest.mock import Mock

from themeflow.opportunity.telegram_tracker import LLMObservationAnalyzer


class AnalyzerResponseParsingTests(unittest.TestCase):
    def _message(self):
        return {"id": 1, "date": "2026-08-31 09:00:00", "text": "创新药订单增长20%"}

    def _playbook(self):
        return {"keywords": [{"term": "创新药"}], "synonyms": []}

    def test_analyzer_accepts_json_inside_markdown_fence(self):
        router = Mock()
        router.call.return_value = {
            "choices": [{"message": {"content": "```json\n{\"claim\":\"订单改善\",\"direction\":\"positive\"}\n```"}}]
        }
        result = LLMObservationAnalyzer(router).analyze("创新药", self._message(), self._playbook())
        self.assertEqual("订单改善", result["claim"])
        self.assertEqual("positive", result["direction"])

    def test_analyzer_extracts_json_object_when_provider_adds_short_wrapper_text(self):
        router = Mock()
        router.call.return_value = {
            "choices": [{"message": {"content": "结果如下：{\"claim\":\"订单改善\",\"direction\":\"positive\"}"}}]
        }
        result = LLMObservationAnalyzer(router).analyze("创新药", self._message(), self._playbook())
        self.assertEqual("订单改善", result["claim"])


    def test_plain_markdown_is_not_accepted_as_structured_analysis(self):
        router = Mock()
        router.call.return_value = {
            "choices": [{"message": {"content": "## 事件分析\n这是普通说明，不是结构化结果。"}}]
        }
        result = LLMObservationAnalyzer(router).analyze("创新药", self._message(), self._playbook())
        self.assertEqual("unavailable", result["analysis_status"])
        self.assertIn("valid JSON", result["research_gap"])

    def test_prompt_requires_machine_readable_json_and_forbids_control_fields(self):
        router = Mock()
        router.call.return_value = {"dry_run": True}
        LLMObservationAnalyzer(router).analyze("创新药", self._message(), self._playbook())
        prompt = router.call.call_args.args[1]
        self.assertIn("只输出一个JSON对象", prompt)
        self.assertIn("不得输出Markdown", prompt)
        self.assertIn("不得修改OpportunityStage", prompt)
        self.assertIn("不得触发BUY", prompt)


if __name__ == "__main__":
    unittest.main()
