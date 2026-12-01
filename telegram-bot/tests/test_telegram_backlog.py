import json
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.telegram_tracker import TelegramIndustryTracker
from themeflow.opportunity.watch_registry import WatchRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


class _Analyzer:
    def analyze(self, industry_name, message, playbook):
        return {
            "subject": "行业公司",
            "action": "披露",
            "object": "订单",
            "value": "1",
            "unit": "event",
            "evidence_class": "sample_signal",
            "source_tier": "B",
            "direction": "positive",
            "claim": "行业机会待确认",
            "next_verification": "等待官方来源确认",
        }


class TelegramBacklogTests(unittest.TestCase):
    def _setup(self, tmp):
        root = Path(tmp)
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.playbook_version = "industry_demo.v1.hash"
        record.status = record.status.ACTIVE
        registry.save_record(record)
        version_path = root / "data" / "opportunity" / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        version_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        payload["industry_id"] = record.industry_id
        version_path.write_text(json.dumps({"version_id": record.playbook_version, "playbook": payload}, ensure_ascii=False), encoding="utf-8")
        messages = root / "data" / "telegram" / "messages"
        messages.mkdir(parents=True, exist_ok=True)
        rows = [
            {"id": 101, "date": "2026-08-29 10:00:00", "text": "创新药 license-out 首付款 进展一"},
            {"id": 102, "date": "2026-08-29 10:01:00", "text": "创新药 license-out 首付款 进展二"},
            {"id": 103, "date": "2026-08-29 10:02:00", "text": "创新药 license-out 首付款 进展三"},
        ]
        (messages / "Financial_Express.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return root, record




    def test_tracker_default_analysis_budget_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = self._setup(tmp)
            tracker = TelegramIndustryTracker(root, analyzer=_Analyzer())
            self.assertEqual(3, tracker.max_messages_per_run)

    def test_dry_run_llm_result_is_not_persisted_or_advanced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)

            class DryRunAnalyzer:
                def analyze(self, industry_name, message, playbook):
                    return {"analysis_status": "dry_run", "research_gap": "LLM provider is dry-run"}

            result = TelegramIndustryTracker(
                root,
                analyzer=DryRunAnalyzer(),
                max_messages_per_run=1,
            ).run_once(as_of="2026-08-29T10:30:00+08:00")
            self.assertEqual(0, result["processed_count"])
            self.assertTrue(result["errors"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertIsNone(restored.source_watermarks["telegram:financial_express"]["last_item_id"])

    def test_unavailable_llm_result_is_retried_instead_of_advancing_watermark(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)

            class UnavailableAnalyzer:
                def analyze(self, industry_name, message, playbook):
                    return {"analysis_status": "unavailable", "research_gap": "LLM response is not valid JSON"}

            result = TelegramIndustryTracker(
                root,
                analyzer=UnavailableAnalyzer(),
                max_messages_per_run=1,
            ).run_once(as_of="2026-08-29T10:30:00+08:00")
            self.assertEqual(0, result["processed_count"])
            self.assertTrue(result["errors"])
            self.assertEqual(0, result["deferred_count"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertIsNone(restored.source_watermarks["telegram:financial_express"]["last_item_id"])

    def test_analysis_budget_defers_backlog_without_advancing_past_unprocessed_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            first = TelegramIndustryTracker(
                root,
                analyzer=_Analyzer(),
                max_messages_per_run=1,
            ).run_once(as_of="2026-08-29T10:30:00+08:00")
            self.assertEqual(1, first["processed_count"])
            self.assertEqual(2, first["deferred_count"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("101", restored.source_watermarks["telegram:financial_express"]["last_item_id"])

            second = TelegramIndustryTracker(
                root,
                analyzer=_Analyzer(),
                max_messages_per_run=1,
            ).run_once(as_of="2026-08-29T11:00:00+08:00")
            self.assertEqual(1, second["processed_count"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("102", restored.source_watermarks["telegram:financial_express"]["last_item_id"])


if __name__ == "__main__":
    unittest.main()
