import json
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.telegram_backfill import TelegramHistoryBackfill
from themeflow.opportunity.watch_registry import WatchRegistry
from themeflow.opportunity.watermarks import SourceWatermarkStore


class BackfillAnalyzer:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    def analyze(self, industry_name, message, playbook):
        self.calls.append(str(message["id"]))
        if self.fail:
            return {"analysis_status": "unavailable", "research_gap": "temporary LLM failure"}
        return {
            "subject": "行业公司",
            "action": "披露",
            "object": "订单",
            "value": "100",
            "unit": "万元",
            "evidence_class": "sample_signal",
            "source_tier": "B",
            "direction": "positive",
            "claim": "行业订单改善待确认",
            "next_verification": "等待公司公告确认订单",
            "invalidator": "后续公告未确认订单",
        }


class TelegramHistoryBackfillTests(unittest.TestCase):
    def _setup(self, tmp):
        root = Path(tmp)
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.playbook_version = "industry_demo.v1.hash"
        record.status = record.status.ACTIVE
        registry.save_record(record)

        playbook_path = root / "data" / "opportunity" / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        playbook_path.parent.mkdir(parents=True, exist_ok=True)
        playbook_path.write_text(
            json.dumps(
                {
                    "version_id": record.playbook_version,
                    "playbook": {
                        "industry_id": record.industry_id,
                        "name": "创新药",
                        "claim_templates": [],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        messages_path = root / "data" / "telegram" / "messages" / "Financial_Express.json"
        messages_path.parent.mkdir(parents=True, exist_ok=True)
        messages_path.write_text(
            json.dumps(
                [
                    {"id": 101, "date": "2026-08-10 10:00:00", "text": "创新药订单进展一"},
                    {"id": 102, "date": "2026-08-10 10:01:00", "text": "创新药订单进展二"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json").put(
            record.industry_id,
            SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json").get(record.industry_id, "telegram:financial_express"),
        )
        watermark_store = SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json")
        watermark = watermark_store.get(record.industry_id, "telegram:financial_express")
        watermark.last_item_id = "999"
        watermark.last_seen_at = "2026-08-10 10:02:00"
        watermark_store.put(record.industry_id, watermark)

        observation_path = root / "data" / "opportunity" / "industry_observations.jsonl"
        failed = {
            "observation_id": "obs_old_101",
            "industry_id": record.industry_id,
            "message_id": "101",
            "source_id": "telegram:financial_express",
            "playbook_version": record.playbook_version,
            "matched_terms": ["创新药"],
            "evidence_id": "ev_old_101",
            "analysis_status": "unavailable",
            "analysis": {},
            "published_at": "2026-08-10 10:00:00",
            "first_seen_at": "2026-08-10T10:30:00+08:00",
            "available_at": "2026-08-10T10:30:00+08:00",
            "evaluation_as_of": "2026-08-10T10:30:00+08:00",
        }
        failed_duplicate = dict(failed)
        failed_duplicate["observation_id"] = failed["observation_id"]
        failed_second = dict(failed)
        failed_second.update({
            "observation_id": "obs_old_102",
            "message_id": "102",
            "evidence_id": "ev_old_102",
        })
        observation_path.parent.mkdir(parents=True, exist_ok=True)
        observation_path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in [failed, failed_duplicate, failed_second]),
            encoding="utf-8",
        )
        return root, record

    def test_backfill_selects_deduplicated_failed_targets_with_a_per_run_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            analyzer = BackfillAnalyzer()
            result = TelegramHistoryBackfill(root, analyzer=analyzer, max_items_per_run=1).run_once(
                as_of="2026-09-01T12:00:00+08:00"
            )
            self.assertEqual(1, result["attempted_count"])
            self.assertEqual(1, result["completed_count"])
            self.assertEqual(1, result["deferred_count"])
            self.assertEqual(["101"], analyzer.calls)
            self.assertEqual("999", SourceWatermarkStore(root / "data" / "opportunity" / "source_watermarks.json").get(record.industry_id, "telegram:financial_express").last_item_id)

    def test_success_is_append_only_does_not_notify_and_enqueues_one_verification_per_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            analyzer = BackfillAnalyzer()
            first = TelegramHistoryBackfill(root, analyzer=analyzer, max_items_per_run=2).run_once(
                as_of="2026-09-01T12:00:00+08:00"
            )
            second = TelegramHistoryBackfill(root, analyzer=analyzer, max_items_per_run=2).run_once(
                as_of="2026-09-01T12:30:00+08:00"
            )
            observations = [json.loads(line) for line in (root / "data" / "opportunity" / "industry_observations.jsonl").read_text(encoding="utf-8").splitlines()]
            evidence = [json.loads(line) for line in (root / "data" / "opportunity" / "evidence_units.jsonl").read_text(encoding="utf-8").splitlines()]
            snapshots = [json.loads(line) for line in (root / "data" / "opportunity" / "industry_snapshots.jsonl").read_text(encoding="utf-8").splitlines()]
            pending = [json.loads(line) for line in (root / "data" / "opportunity" / "pending_verifications.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual("completed", first["items"][0]["retry_status"])
            self.assertEqual(0, second["attempted_count"])
            self.assertEqual(1, len([row for row in observations if row.get("backfill_of_observation_id") == "obs_old_101"]))
            self.assertEqual(1, len([row for row in evidence if row.get("backfill_of_observation_id") == "obs_old_101"]))
            self.assertEqual(1, len([row for row in snapshots if row.get("backfill_of_observation_id") == "obs_old_101"]))
            self.assertEqual(2, len(pending))
            self.assertFalse((root / "data" / "opportunity" / "notifications.jsonl").exists())
            self.assertEqual(5, len(observations))
            self.assertEqual("analyzed", observations[-1]["analysis_status"])
            self.assertEqual(record.playbook_version, observations[-1]["playbook_version"])

    def test_previously_failed_target_is_deprioritized_behind_unattempted_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = self._setup(tmp)
            TelegramHistoryBackfill(root, analyzer=BackfillAnalyzer(fail=True), max_items_per_run=1).run_once(
                as_of="2026-09-01T12:00:00+08:00"
            )
            analyzer = BackfillAnalyzer()
            result = TelegramHistoryBackfill(root, analyzer=analyzer, max_items_per_run=1).run_once(
                as_of="2026-09-01T12:30:00+08:00"
            )
            self.assertEqual(["102"], analyzer.calls)
            self.assertEqual(1, result["completed_count"])
            self.assertEqual(1, result["deferred_count"])

    def test_failed_attempt_is_recorded_and_can_be_retried_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = self._setup(tmp)
            failed = TelegramHistoryBackfill(root, analyzer=BackfillAnalyzer(fail=True), max_items_per_run=1).run_once(
                as_of="2026-09-01T12:00:00+08:00"
            )
            self.assertEqual(0, failed["completed_count"])
            self.assertEqual("failed", failed["items"][0]["retry_status"])
            unattempted = TelegramHistoryBackfill(root, analyzer=BackfillAnalyzer(), max_items_per_run=1).run_once(
                as_of="2026-09-01T12:30:00+08:00"
            )
            recovered = TelegramHistoryBackfill(root, analyzer=BackfillAnalyzer(), max_items_per_run=1).run_once(
                as_of="2026-09-01T13:00:00+08:00"
            )
            self.assertEqual("102", unattempted["items"][0]["message_id"])
            self.assertEqual(1, recovered["completed_count"])
            self.assertEqual(2, recovered["items"][0]["attempt_count"])
            history = [json.loads(line) for line in (root / "data" / "opportunity" / "telegram_backfill_items.jsonl").read_text(encoding="utf-8").splitlines()]
            target_history = [row for row in history if row["target_key"].endswith("|101")]
            self.assertEqual(["failed", "completed"], [row["retry_status"] for row in target_history])


if __name__ == "__main__":
    unittest.main()

