import json
import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import OpportunityStage, WatchStatus
from themeflow.opportunity.store import OpportunityStore
from themeflow.opportunity.tracker import OpportunityTracker
from themeflow.opportunity.watch_registry import WatchRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


class OpportunityTrackerTests(unittest.TestCase):
    def _setup(self, tmp):
        root = Path(tmp)
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.status = WatchStatus.ACTIVE
        record.playbook_version = f"{record.industry_id}.v1.hash"
        registry.save_record(record)
        playbook = json.loads(FIXTURE.read_text(encoding="utf-8"))
        playbook["industry_id"] = record.industry_id
        path = root / "data" / "opportunity" / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version_id": record.playbook_version, "playbook": playbook}, ensure_ascii=False), encoding="utf-8")
        return root, record

    def _support(self, item_id, source_id, source_family, available_at):
        return {
            "item_id": item_id,
            "source_id": source_id,
            "source_family": source_family,
            "published_at": available_at,
            "available_at": available_at,
            "subject": "创新药公司",
            "action": "披露",
            "object": "license-out首付款",
            "value": "500000000",
            "unit": "USD",
            "evidence_class": "confirmed_fact",
            "source_tier": "A",
            "event_type": "licensing_bd",
            "direction": "positive",
            "claim": "创新药BD兑现正在改善",
            "next_verification": "下一期公司公告确认首付款到账",
            "invalidator": "公司公告否认首付款",
            "opportunity_stage": "market_confirmed",
            "buy": True,
        }

    def test_same_batch_is_idempotent_and_llm_control_fields_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            tracker = OpportunityTracker(root)
            batch = {"source:media": [self._support("m1", "source:media", "media", "2026-08-24T09:00:00+08:00")]}
            first = tracker.run_once(record.industry_id, batch, as_of="2026-08-24T09:05:00+08:00")
            second = OpportunityTracker(root).run_once(record.industry_id, batch, as_of="2026-08-24T09:10:00+08:00")

            self.assertEqual(first["processed_count"], 1)
            self.assertEqual(second["processed_count"], 0)
            self.assertEqual(second["notified_count"], 0)
            self.assertNotEqual(first["opportunity_stage"], "market_confirmed")
            self.assertNotIn("buy", json.dumps(first, ensure_ascii=False).casefold())
            store = OpportunityStore(root / "data" / "opportunity")
            self.assertEqual(len(store.evidence_for(record.industry_id)), 1)
            self.assertEqual(len(store.snapshots_for(record.industry_id)), 1)

    def test_independent_source_advances_stage_and_strong_counter_invalidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            tracker = OpportunityTracker(root)
            first = tracker.run_once(
                record.industry_id,
                {"source:media": [self._support("m1", "source:media", "media", "2026-08-24T09:00:00+08:00")]},
                as_of="2026-08-24T09:05:00+08:00",
            )
            second = tracker.run_once(
                record.industry_id,
                {"source:company": [self._support("c1", "source:company", "company", "2026-08-24T09:30:00+08:00")]},
                as_of="2026-08-24T09:35:00+08:00",
            )
            restored_after_second = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored_after_second.last_run_at, "2026-08-24T09:35:00+08:00")
            self.assertEqual(restored_after_second.next_run_at, "2026-08-24T10:05:00+08:00")
            store = OpportunityStore(root / "data" / "opportunity")
            merged_events = store.events_for(record.industry_id)
            self.assertEqual(len(merged_events), 1)
            self.assertEqual(set(merged_events[0].source_family_ids), {"media", "company"})
            self.assertEqual(len(merged_events[0].evidence_ids), 2)
            self.assertEqual(len((root / "data" / "opportunity" / "canonical_events.jsonl").read_text(encoding="utf-8").splitlines()), 2)
            at_first = store.events_for(record.industry_id, as_of="2026-08-24T09:10:00+08:00")
            self.assertEqual(len(at_first), 1)
            self.assertEqual(at_first[0].source_family_ids, ["media"])
            repost = tracker.run_once(
                record.industry_id,
                {"source:telegram": [self._support("t1", "source:telegram", "telegram", "2026-08-24T09:40:00+08:00")]},
                as_of="2026-08-24T09:45:00+08:00",
            )
            self.assertEqual(repost["processed_count"], 1)
            self.assertEqual(repost["notified_count"], 0)
            counter = {
                "item_id": "c2",
                "source_id": "source:company",
                "source_family": "company",
                "published_at": "2026-08-24T10:00:00+08:00",
                "available_at": "2026-08-24T10:00:00+08:00",
                "subject": "创新药公司",
                "action": "否认",
                "object": "license-out首付款",
                "value": "0",
                "unit": "USD",
                "evidence_class": "confirmed_fact",
                "source_tier": "S",
                "event_type": "risk_incident",
                "direction": "negative",
                "claim": "公司公告否认首付款",
                "invalidator": "公司公告否认首付款",
            }
            third = tracker.run_once(record.industry_id, {"source:company": [counter]}, as_of="2026-08-24T10:05:00+08:00")

            self.assertIn(first["opportunity_stage"], {"anomaly", "thesis_candidate"})
            self.assertEqual(second["opportunity_stage"], "accumulating_evidence")
            self.assertEqual(third["opportunity_stage"], "invalidated")
            transitions = OpportunityStore(root / "data" / "opportunity").transitions_for(record.industry_id)
            self.assertTrue(any(row["to_stage"] == "accumulating_evidence" for row in transitions))
            self.assertTrue(any(row["to_stage"] == "invalidated" for row in transitions))

    def test_source_failure_does_not_block_other_source_or_advance_failed_watermark(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            result = OpportunityTracker(root).run_once(
                record.industry_id,
                {
                    "source:broken": RuntimeError("broken source"),
                    "source:company": [self._support("c1", "source:company", "company", "2026-08-24T09:30:00+08:00")],
                },
                as_of="2026-08-24T09:35:00+08:00",
            )
            self.assertEqual(result["processed_count"], 1)
            self.assertEqual(result["health_status"], "partial")
            self.assertIn("source:broken", result["failed_sources"])
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertIsNone(restored.source_watermarks["source:broken"]["last_item_id"])
            self.assertEqual(restored.source_watermarks["source:company"]["last_item_id"], "c1")

    def test_source_outage_notifies_once_with_required_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            tracker = OpportunityTracker(root)
            first = tracker.run_once(
                record.industry_id,
                {"source:official": RuntimeError("official timeout")},
                as_of="2026-08-24T10:00:00+08:00",
            )
            second = OpportunityTracker(root).run_once(
                record.industry_id,
                {"source:official": RuntimeError("official timeout")},
                as_of="2026-08-24T10:30:00+08:00",
            )
            self.assertEqual(first["status"], "stale")
            self.assertEqual(first["notified_count"], 1)
            self.assertEqual(second["notified_count"], 0)
            rows = [
                json.loads(line)
                for line in (root / "data" / "opportunity" / "notifications.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(rows), 1)
            self.assertIn("official", rows[0]["why_now"])
            self.assertTrue(rows[0]["delta"])
            self.assertIn("evidence_sources", rows[0])
            self.assertIn("next_verification", rows[0])
            self.assertIn("next_verification_ids", rows[0])
            self.assertIn("invalidators", rows[0])

    def test_point_in_time_store_does_not_see_future_evidence_or_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            tracker = OpportunityTracker(root)
            tracker.run_once(record.industry_id, {"source:media": [self._support("m1", "source:media", "media", "2026-08-24T09:00:00+08:00")]}, as_of="2026-08-24T09:05:00+08:00")
            tracker.run_once(record.industry_id, {"source:company": [self._support("c1", "source:company", "company", "2026-08-24T09:30:00+08:00")]}, as_of="2026-08-24T09:35:00+08:00")
            store = OpportunityStore(root / "data" / "opportunity")
            self.assertEqual(len(store.evidence_for(record.industry_id, as_of="2026-08-24T09:10:00+08:00")), 1)
            self.assertEqual(store.latest_snapshot(record.industry_id, as_of="2026-08-24T09:10:00+08:00").evaluation_as_of, "2026-08-24T09:05:00+08:00")
            self.assertEqual(store.latest_snapshot(record.industry_id).opportunity_stage, OpportunityStage.ACCUMULATING_EVIDENCE)

    def test_opportunity_snapshot_caps_evidence_and_pending_ids_while_preserving_totals(self):
        from themeflow.opportunity.runtime import OpportunityRuntime

        with tempfile.TemporaryDirectory() as tmp:
            root, record = self._setup(tmp)
            rows = []
            for idx in range(105):
                item = self._support(f"m{idx:03d}", "source:media", "media", f"2026-08-24T09:{idx // 60:02d}:{idx % 60:02d}+08:00")
                item["claim"] = f"创新药第{idx}条独立假设与临床试验进展确认"
                item["next_verification"] = f"核验第{idx}项临床数据披露"
                rows.append(item)

            OpportunityTracker(root).run_once(
                record.industry_id,
                {"source:media": rows},
                as_of="2026-08-24T10:30:00+08:00",
            )
            store = OpportunityStore(root / "data" / "opportunity")
            snap = store.latest_snapshot(record.industry_id)
            self.assertIsNotNone(snap)
            self.assertEqual(len(snap.evidence_ids), 100)
            self.assertEqual(len(snap.pending_verification_ids), 100)
            self.assertEqual(snap.scores["evidence_total"], 105.0)
            self.assertEqual(snap.scores["pending_verification_total"], 105.0)

            runtime = OpportunityRuntime(root)
            refreshed = runtime._refresh_snapshot(
                runtime.registry.get(record.industry_id),
                "2026-08-24T11:00:00+08:00",
                {"completed_count": 0, "failed_count": 0, "new_result_evidence_ids": []},
                {"breadth": 0.5},
                runtime._load_playbook(record),
            )
            self.assertIn("report_paths", refreshed)
            runtime_snap = OpportunityStore(root / "data" / "opportunity").latest_snapshot(record.industry_id)
            self.assertEqual(len(runtime_snap.evidence_ids), 100)
            self.assertEqual(len(runtime_snap.pending_verification_ids), 100)
            self.assertEqual(runtime_snap.scores["evidence_total"], 105.0)
            self.assertEqual(runtime_snap.scores["pending_verification_total"], 105.0)


if __name__ == "__main__":
    unittest.main()
