import json
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.telegram_tracker import TelegramIndustryTracker
from themeflow.opportunity.watch_registry import WatchRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


class FakeAnalyzer:
    def __init__(self):
        self.calls = []

    def analyze(self, industry_name, message, playbook):
        self.calls.append((industry_name, message["id"]))
        return {
            "subject": "行业公司",
            "action": "披露",
            "object": "license-out 首付款",
            "value": "500000000",
            "unit": "USD",
            "evidence_class": "sample_signal",
            "source_tier": "B",
            "direction": "positive",
            "claim": "BD兑现可能改善",
            "next_verification": "等待公司公告确认首付款",
            "invalidator": "正式公告未确认",
            "opportunity_stage": "market_confirmed",
            "buy": True,
        }


class TelegramTrackerTests(unittest.TestCase):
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
        (messages / "Financial_Express.json").write_text(json.dumps([{"id": 101, "date": "2026-08-08 10:00:00", "text": "创新药 license-out 首付款出现新进展"}], ensure_ascii=False), encoding="utf-8")
        return root, registry, record

    def test_incremental_message_is_analyzed_persisted_and_not_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, registry, record = self._setup(tmp)
            analyzer = FakeAnalyzer()
            tracker = TelegramIndustryTracker(root, analyzer=analyzer)
            first = tracker.run_once(as_of="2026-08-08T10:30:00+08:00")
            second = tracker.run_once(as_of="2026-08-08T11:00:00+08:00")
            self.assertEqual(1, first["processed_count"])
            self.assertEqual(0, second["processed_count"])
            restored_after_first = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("2026-08-08T11:30:00+08:00", restored_after_first.next_run_at)
            self.assertEqual("2026-08-08T11:00:00+08:00", restored_after_first.last_run_at)
            self.assertEqual(1, len(analyzer.calls))
            observations = (root / "data" / "opportunity" / "industry_observations.jsonl").read_text(encoding="utf-8").splitlines()
            notifications = (root / "data" / "opportunity" / "notifications.jsonl").read_text(encoding="utf-8").splitlines()
            pending = (root / "data" / "opportunity" / "pending_verifications.jsonl").read_text(encoding="utf-8").splitlines()
            pending_current = json.loads((root / "data" / "opportunity" / "pending_verifications.json").read_text(encoding="utf-8"))
            snapshots = (root / "data" / "opportunity" / "industry_snapshots.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(1, len(observations))
            self.assertEqual(1, len(notifications))
            self.assertEqual(1, len(pending))
            self.assertEqual("pending", pending_current["records"][0]["status"])
            self.assertEqual(record.playbook_version, pending_current["records"][0]["playbook_version"])
            snapshot = json.loads(snapshots[-1])
            self.assertEqual("baseline", snapshot["opportunity_stage"])
            self.assertEqual(record.playbook_version, snapshot["config_version"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("101", restored.source_watermarks["telegram:financial_express"]["last_item_id"])
            from themeflow.opportunity.watermarks import SourceWatermarkStore
            watermark_store = SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json")
            self.assertEqual("101", watermark_store.get(record.industry_id, "telegram:financial_express").last_item_id)
            self.assertEqual("ready", watermark_store.get(record.industry_id, "telegram:financial_express").status)
            self.assertFalse(any("buy" in line for line in observations))

    def test_watermark_skips_old_messages_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, record = self._setup(tmp)
            first_analyzer = FakeAnalyzer()
            TelegramIndustryTracker(root, analyzer=first_analyzer).run_once(
                as_of="2026-08-08T10:30:00+08:00"
            )
            observations_path = root / "data" / "opportunity" / "industry_observations.jsonl"
            observations_path.unlink()
            messages_path = root / "data" / "telegram" / "messages" / "Financial_Express.json"
            messages_path.write_text(
                json.dumps([
                    {"id": 101, "date": "2026-08-08 10:00:00", "text": "创新药 license-out 首付款出现新进展"},
                    {"id": 102, "date": "2026-08-08 10:20:00", "text": "创新药 license-out 首付款再次出现新进展"},
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            second_analyzer = FakeAnalyzer()
            result = TelegramIndustryTracker(root, analyzer=second_analyzer).run_once(
                as_of="2026-08-08T11:00:00+08:00"
            )
            self.assertEqual(1, result["processed_count"])
            self.assertEqual([("创新药", 102)], second_analyzer.calls)
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("102", restored.source_watermarks["telegram:financial_express"]["last_item_id"])

    def test_watermark_accepts_newer_message_with_same_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, record = self._setup(tmp)
            tracker = TelegramIndustryTracker(root, analyzer=FakeAnalyzer())
            tracker.run_once(as_of="2026-08-08T10:30:00+08:00")
            messages_path = root / "data" / "telegram" / "messages" / "Financial_Express.json"
            messages_path.write_text(
                json.dumps([
                    {"id": 101, "date": "2026-08-08 10:00:00", "text": "创新药 license-out 首付款出现新进展"},
                    {"id": 102, "date": "2026-08-08 10:00:00", "text": "创新药 license-out 首付款出现新进展2"},
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            analyzer = FakeAnalyzer()
            result = TelegramIndustryTracker(root, analyzer=analyzer).run_once(
                as_of="2026-08-08T11:00:00+08:00"
            )
            self.assertEqual(1, result["processed_count"])
            self.assertEqual([("创新药", 102)], analyzer.calls)
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual("102", restored.source_watermarks["telegram:financial_express"]["last_item_id"])

    def test_same_material_message_with_new_id_is_not_notified_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, _ = self._setup(tmp)
            tracker = TelegramIndustryTracker(root, analyzer=FakeAnalyzer())
            first = tracker.run_once(as_of="2026-08-08T10:30:00+08:00")
            self.assertEqual(1, first["notified_count"])
            messages_path = root / "data" / "telegram" / "messages" / "Financial_Express.json"
            messages_path.write_text(
                json.dumps([
                    {"id": 101, "date": "2026-08-08 10:00:00", "text": "创新药 license-out 首付款出现新进展"},
                    {"id": 102, "date": "2026-08-08 10:20:00", "text": "创新药 license-out 首付款出现新进展"},
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            second = TelegramIndustryTracker(root, analyzer=FakeAnalyzer()).run_once(
                as_of="2026-08-08T11:00:00+08:00"
            )
            self.assertEqual(1, second["processed_count"])
            self.assertEqual(0, second["notified_count"])
            self.assertEqual(1, len((root / "data" / "opportunity" / "notifications.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_analysis_failure_does_not_advance_watermark_and_can_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, record = self._setup(tmp)

            class FailingAnalyzer:
                def analyze(self, industry_name, message, playbook):
                    raise RuntimeError("temporary analyzer failure")

            failed = TelegramIndustryTracker(root, analyzer=FailingAnalyzer()).run_once(
                as_of="2026-08-08T10:30:00+08:00"
            )
            self.assertEqual(1, failed["matched_count"])
            self.assertEqual(0, failed["processed_count"])
            self.assertTrue(failed["errors"])
            restored_after_failure = WatchRegistry(
                root / "data" / "opportunity" / "watch_registry.json"
            ).get(record.industry_id)
            failed_watermark = restored_after_failure.source_watermarks.get("telegram:financial_express")
            self.assertIsNotNone(failed_watermark)
            self.assertIsNone(failed_watermark.get("last_item_id"))
            self.assertIn("not advanced", failed_watermark.get("last_error", ""))

            retried = TelegramIndustryTracker(root, analyzer=FakeAnalyzer()).run_once(
                as_of="2026-08-08T11:00:00+08:00"
            )
            self.assertEqual(1, retried["processed_count"])
            restored_after_retry = WatchRegistry(
                root / "data" / "opportunity" / "watch_registry.json"
            ).get(record.industry_id)
            self.assertEqual(
                "101",
                restored_after_retry.source_watermarks["telegram:financial_express"]["last_item_id"],
            )

    def test_missing_llm_verification_uses_playbook_claim_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, record = self._setup(tmp)

            class AnalyzerWithoutVerification:
                def analyze(self, industry_name, message, playbook):
                    return {
                        "subject": "行业公司",
                        "action": "披露",
                        "object": "license-out 首付款",
                        "value": "unknown",
                        "unit": "unknown",
                        "evidence_class": "sample_signal",
                        "source_tier": "B",
                        "direction": "positive",
                        "claim": "BD兑现可能改善",
                    }

            result = TelegramIndustryTracker(root, analyzer=AnalyzerWithoutVerification()).run_once(
                as_of="2026-08-08T10:30:00+08:00"
            )
            self.assertEqual(1, result["processed_count"])
            pending_rows = [
                json.loads(line)
                for line in (root / "data" / "opportunity" / "pending_verifications.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(1, len(pending_rows))
            self.assertTrue(pending_rows[0]["pass_conditions"])
            self.assertTrue(pending_rows[0]["verification_id"] in WatchRegistry(
                root / "data" / "opportunity" / "watch_registry.json"
            ).get(record.industry_id).pending_verification_ids)

    def test_exclusion_prevents_false_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, _ = self._setup(tmp)
            path = root / "data" / "telegram" / "messages" / "Financial_Express.json"
            path.write_text(json.dumps([{"id": 102, "date": "2026-08-08 10:00:00", "text": "传统仿制药纯消费没有相关变化"}], ensure_ascii=False), encoding="utf-8")
            result = TelegramIndustryTracker(root, analyzer=FakeAnalyzer()).run_once(as_of="2026-08-08T10:30:00+08:00")
            self.assertEqual(0, result["processed_count"])

    def test_near_duplicate_telegram_messages_merge_into_single_pending_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _, record = self._setup(tmp)
            messages = root / "data" / "telegram" / "messages"
            (messages / "Financial_Express.json").write_text(
                json.dumps([{"id": 201, "date": "2026-08-08 10:00:00", "text": "创新药企业披露重磅license-out首付款合作"}], ensure_ascii=False),
                encoding="utf-8",
            )
            (messages / "Jin10.json").write_text(
                json.dumps([{"id": 301, "date": "2026-08-08 10:05:00", "text": "金十报道创新药企业公布重磅license-out首付款合作"}], ensure_ascii=False),
                encoding="utf-8",
            )

            class RephrasingAnalyzer:
                def analyze(self, industry_name, message, playbook):
                    mid = str(message["id"])
                    if mid == "201":
                        return {
                            "subject": "创新药公司",
                            "action": "披露",
                            "object": "license-out",
                            "value": "5亿美元",
                            "unit": "USD",
                            "evidence_class": "sample_signal",
                            "source_tier": "B",
                            "direction": "positive",
                            "claim": "创新药头部公司签署五亿美元海外授权合作并将确认首付款",
                            "next_verification": "核对公司正式公告与首付款到账时间",
                        }
                    return {
                        "subject": "创新药公司",
                        "action": "宣布",
                        "object": "license-out",
                        "value": "5亿美元",
                        "unit": "USD",
                        "evidence_class": "sample_signal",
                        "source_tier": "B",
                        "direction": "positive",
                        "claim": "创新药龙头公司签订五亿美元海外授权合作并待确认首付款",
                        "next_verification": "查看公司正式披露及收款进展",
                    }

            result = TelegramIndustryTracker(root, analyzer=RephrasingAnalyzer()).run_once(as_of="2026-08-08T10:30:00+08:00")
            self.assertEqual(2, result["processed_count"])
            from themeflow.opportunity.verification_queue import PendingVerificationQueue

            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            items = queue.list(industry_id=record.industry_id)
            self.assertEqual(1, len(items))
            self.assertEqual(sorted(items[0].source_refs), ["telegram:financial_express", "telegram:jin10"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(1, len(restored.pending_verification_ids))


if __name__ == "__main__":
    unittest.main()

