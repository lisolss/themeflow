import json
import tempfile
import unittest
from pathlib import Path

from themeflow.core.archive import append_jsonl
from themeflow.opportunity.models import OpportunityStage, WatchStatus
from themeflow.opportunity.runtime import OpportunityRuntime
from themeflow.opportunity.verification_queue import (
    PendingVerification,
    PendingVerificationQueue,
    VerificationStatus,
)
from themeflow.opportunity.watch_registry import WatchRegistry

FIXTURE = Path(__file__).parent / "fixtures" / "opportunity" / "playbooks" / "innovation_drug.generated.json"


def _write_bars(path: Path, closes: list[float]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, close in enumerate(closes, start=1):
        rows.append(f"2026-08-{10 + index:02d} 15:00,{close},{close},{close},{close},100,1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class OpportunityRuntimeTests(unittest.TestCase):
    def _setup_watch(self, root: Path):
        registry = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json")
        record = registry.add("创新药")
        record.status = WatchStatus.ACTIVE
        record.playbook_version = f"{record.industry_id}.v1.hash"
        registry.save_record(record)
        playbook = json.loads(FIXTURE.read_text(encoding="utf-8"))
        playbook["industry_id"] = record.industry_id
        version_path = root / "data" / "opportunity" / "playbooks" / record.industry_id / "versions" / f"{record.playbook_version}.json"
        version_path.parent.mkdir(parents=True, exist_ok=True)
        version_path.write_text(json.dumps({"version_id": record.playbook_version, "playbook": playbook}, ensure_ascii=False), encoding="utf-8")
        return registry, record

    def _verification(self, verification_id: str, claim: str, condition: str) -> PendingVerification:
        return PendingVerification(
            verification_id=verification_id,
            industry_id="",
            claim_id=f"claim_{verification_id}",
            claim=claim,
            expected_at=None,
            due_at=None,
            source_refs=[],
            pass_conditions=[condition],
            fail_conditions=["否决"],
            playbook_version="",
            created_at="2026-08-10T08:00:00+08:00",
            available_at="2026-08-10T08:00:00+08:00",
        )

    def test_post_market_confirms_only_accumulating_industry_and_never_emits_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, record = self._setup_watch(root)
            record.opportunity_stage = OpportunityStage.ACCUMULATING_EVIDENCE
            registry.save_record(record)
            market = root / "market"
            (market / "d").mkdir(parents=True)
            _write_bars(market / "d" / "000001.csv", [100, 100, 100, 100, 100, 100])
            _write_bars(market / "d" / "688235.csv", [10, 10.2, 10.5, 11, 11.5, 12])
            _write_bars(market / "d" / "603259.csv", [20, 20.5, 21, 22, 23, 24])

            result = OpportunityRuntime(root).run_once(
                phase="post_market",
                as_of="2026-08-16T16:00:00+08:00",
                market_root=market,
            )

            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(restored.opportunity_stage, OpportunityStage.MARKET_CONFIRMED)
            self.assertEqual(result["market"]["confirmed_industry_ids"], [record.industry_id])
            self.assertNotIn("buy", json.dumps(result, ensure_ascii=False).casefold())
            evidence_rows = (root / "data" / "opportunity" / "evidence_units.jsonl").read_text(encoding="utf-8")
            self.assertIn("source:market", evidence_rows)

    def test_verification_runner_resolves_policy_earnings_and_numeric_indicator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            policy = self._verification("verify_policy", "创新药政策兑现", "正式政策发布")
            earnings = self._verification("verify_earnings", "创新药订单兑现", "财报确认订单")
            indicator = self._verification("verify_indicator", "创新药价格兑现", "创新药价格>=50")
            for item in (policy, earnings, indicator):
                item.industry_id = record.industry_id
                item.playbook_version = record.playbook_version
                item.source_refs = ["source:official"]
                queue.enqueue(item)

            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "policy_1": {
                    "event_id": "policy_1", "industry_id": record.industry_id,
                    "published_at": "2026-08-16T09:00:00+08:00", "first_seen_at": "2026-08-16T09:01:00+08:00",
                    "source": "official:gov", "title": "创新药正式政策发布", "summary": "正式政策发布支持创新药",
                    "signal_type": "policy_positive", "direction": "bullish",
                },
                "earnings_1": {
                    "event_id": "earnings_1", "industry_id": record.industry_id,
                    "published_at": "2026-08-16T09:05:00+08:00", "first_seen_at": "2026-08-16T09:06:00+08:00",
                    "source": "company:report", "title": "公司财报确认订单增长", "summary": "财报确认订单增长",
                    "signal_type": "earnings_up", "direction": "bullish",
                },
            }}, ensure_ascii=False), encoding="utf-8")
            append_jsonl(root / "data" / "opportunity" / "indicator_observations.jsonl", {
                "observation_id": "indicator_1", "industry_id": record.industry_id,
                "indicator_id": "price", "name": "创新药价格", "value": 55,
                "unit": "index", "source_id": "indicator:price", "source_family": "indicator",
                "published_at": "2026-08-16T09:10:00+08:00", "available_at": "2026-08-16T09:10:00+08:00",
            })

            result = OpportunityRuntime(root).run_once(
                phase="pre_market",
                as_of="2026-08-16T10:00:00+08:00",
            )

            restored = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            self.assertEqual(result["verification"]["completed_count"], 3)
            self.assertEqual(restored.get("verify_policy").status, VerificationStatus.COMPLETED)
            self.assertEqual(restored.get("verify_earnings").status, VerificationStatus.COMPLETED)
            self.assertEqual(restored.get("verify_indicator").status, VerificationStatus.COMPLETED)
            self.assertTrue(restored.get("verify_policy").result_evidence_ids)
            watermarks = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id).source_watermarks
            self.assertIn("verification:event_memory", watermarks)
            self.assertIn("verification:indicators", watermarks)

    def test_verification_does_not_match_event_tagged_for_another_industry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            item = self._verification("verify_other", "创新药政策兑现", "正式政策发布")
            item.industry_id = record.industry_id
            item.playbook_version = record.playbook_version
            queue.enqueue(item)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "other": {
                    "event_id": "other", "industry_id": "industry_other",
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "title": "创新药正式政策发布", "summary": "正式政策发布",
                    "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            result = OpportunityRuntime(root).run_once(
                phase="pre_market",
                as_of="2026-08-16T10:00:00+08:00",
            )

            self.assertEqual(result["verification"]["completed_count"], 0)
            restored = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            self.assertEqual(restored.get("verify_other").status, VerificationStatus.PENDING)

    def test_verification_does_not_match_unidentified_event_with_other_industry_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            item = self._verification("verify_tagged_other", "创新药政策兑现", "正式政策发布")
            item.industry_id = record.industry_id
            item.playbook_version = record.playbook_version
            queue.enqueue(item)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "other": {
                    "event_id": "other", "published_at": "2026-08-16T09:00:00+08:00",
                    "industries": ["人工智能"], "title": "创新药正式政策发布",
                    "summary": "正式政策发布", "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")

            self.assertEqual(result["verification"]["completed_count"], 0)

    def test_same_market_observation_does_not_append_duplicate_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, record = self._setup_watch(root)
            record.opportunity_stage = OpportunityStage.ACCUMULATING_EVIDENCE
            registry.save_record(record)
            market = root / "market"
            (market / "d").mkdir(parents=True)
            _write_bars(market / "d" / "000001.csv", [100, 100, 100, 100, 100, 100])
            _write_bars(market / "d" / "688235.csv", [10, 10.2, 10.5, 11, 11.5, 12])
            _write_bars(market / "d" / "603259.csv", [20, 20.5, 21, 22, 23, 24])

            runtime = OpportunityRuntime(root)
            first = runtime.run_once(phase="post_market", as_of="2026-08-16T16:00:00+08:00", market_root=market)
            second = OpportunityRuntime(root).run_once(phase="post_market", as_of="2026-08-16T16:30:00+08:00", market_root=market)

            evidence_rows = [
                json.loads(line)
                for line in (root / "data" / "opportunity" / "evidence_units.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            market_rows = [row for row in evidence_rows if row.get("source_id") == "source:market"]
            self.assertEqual(first["status"], "ok")
            self.assertEqual(second["status"], "ok")
            self.assertEqual(len(market_rows), 1)
            self.assertEqual(second["industries"][0]["market"]["evidence_id"], first["industries"][0]["market"]["evidence_id"])

    def test_intraday_quotes_supply_price_rs_breadth_and_capital_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, record = self._setup_watch(root)
            record.opportunity_stage = OpportunityStage.ACCUMULATING_EVIDENCE
            registry.save_record(record)
            quotes = [
                {"code": "000001", "price": 100, "last_close": 100, "change_pct": 0.01, "amount": 1000, "available": True},
                {"code": "688235", "price": 12, "last_close": 10, "change_pct": 0.08, "amount": 300, "avg_amount": 100, "low": 10, "high": 12, "available": True},
                {"code": "603259", "price": 24, "last_close": 20, "change_pct": 0.07, "amount": 300, "avg_amount": 100, "low": 20, "high": 24, "available": True},
            ]

            result = OpportunityRuntime(root).run_once(
                phase="intraday",
                as_of="2026-08-16T10:00:00+08:00",
                intraday_quotes=quotes,
            )

            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["market"]["confirmed_industry_ids"], [record.industry_id])
            observation = result["market"]["observations"][0]
            self.assertEqual(observation["mode"], "intraday")
            self.assertEqual(observation["breadth"], 1.0)
            self.assertEqual(len(observation["leaders"]), 2)
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.opportunity_stage, OpportunityStage.MARKET_CONFIRMED)

    def test_untagged_event_must_contain_current_industry_term_before_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            item = self._verification("verify_untagged_other", "创新药政策兑现", "正式政策发布")
            item.industry_id = record.industry_id
            item.playbook_version = record.playbook_version
            queue.enqueue(item)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "other": {
                    "event_id": "other", "published_at": "2026-08-16T09:00:00+08:00",
                    "title": "人工智能正式政策发布", "summary": "正式政策发布",
                    "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")

            self.assertEqual(result["verification"]["completed_count"], 0)
            restored = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            self.assertEqual(restored.get("verify_untagged_other").status, VerificationStatus.PENDING)

    def test_pre_market_defers_daily_market_confirmation_until_intraday_or_post_market(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, record = self._setup_watch(root)
            record.opportunity_stage = OpportunityStage.ACCUMULATING_EVIDENCE
            registry.save_record(record)
            market = root / "market"
            (market / "d").mkdir(parents=True)
            _write_bars(market / "d" / "000001.csv", [100, 100, 100, 100, 100, 100])
            _write_bars(market / "d" / "688235.csv", [10, 10.2, 10.5, 11, 11.5, 12])
            _write_bars(market / "d" / "603259.csv", [20, 20.5, 21, 22, 23, 24])

            result = OpportunityRuntime(root).run_once(
                phase="pre_market",
                as_of="2026-08-16T08:30:00+08:00",
                market_root=market,
            )

            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertFalse(result["market"]["confirmed_industry_ids"])
            self.assertEqual(restored.opportunity_stage, OpportunityStage.ACCUMULATING_EVIDENCE)
            self.assertTrue(all("evidence_id" not in row for row in result["market"]["observations"]))

    def test_verification_completion_writes_incremental_report_and_notifies_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            item = self._verification("verify_report", "创新药政策兑现", "正式政策发布")
            item.industry_id = record.industry_id
            item.playbook_version = record.playbook_version
            queue.enqueue(item)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "policy_1": {
                    "event_id": "policy_1", "industry_id": record.industry_id,
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "title": "创新药正式政策发布", "summary": "正式政策发布支持创新药",
                    "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            first = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")
            second = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:30:00+08:00")

            self.assertEqual(first["verification"]["completed_count"], 1)
            self.assertTrue(first["industries"][0]["report_paths"])
            notifications = [
                json.loads(line)
                for line in (root / "data" / "opportunity" / "notifications.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(notifications), 1)
            self.assertEqual(second["verification"]["completed_count"], 0)
            self.assertEqual(second["industries"][0]["report_paths"], {})

    def test_verification_uses_only_events_after_source_watermark(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            first = self._verification("verify_first", "创新药政策兑现", "正式政策发布")
            first.industry_id = record.industry_id
            first.playbook_version = record.playbook_version
            queue.enqueue(first)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "policy_1": {
                    "event_id": "policy_1", "industry_id": record.industry_id,
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "title": "创新药正式政策发布", "summary": "正式政策发布支持创新药",
                    "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            first_result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")
            self.assertEqual(first_result["verification"]["completed_count"], 1)

            second = self._verification("verify_second", "创新药后续政策兑现", "正式政策发布")
            second.industry_id = record.industry_id
            second.playbook_version = record.playbook_version
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            queue.enqueue(second)

            second_result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:30:00+08:00")

            self.assertEqual(second_result["verification"]["completed_count"], 0)
            restored = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            self.assertEqual(restored.get("verify_second").status, VerificationStatus.PENDING)

    def test_runtime_consumes_source_batches_through_incremental_tracker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            result = OpportunityRuntime(root).run_once(
                phase="pre_market",
                as_of="2026-08-16T10:00:00+08:00",
                source_batches={"source:official": [{
                    "item_id": "official_1",
                    "industry_id": record.industry_id,
                    "subject": "创新药",
                    "action": "正式发布",
                    "object": "正式政策发布",
                    "value": "支持创新药",
                    "unit": "text",
                    "source_family": "policy",
                    "source_tier": "S",
                    "evidence_class": "confirmed_fact",
                    "event_type": "policy_change",
                    "direction": "positive",
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "available_at": "2026-08-16T09:00:00+08:00",
                    "excerpt": "正式政策发布支持创新药",
                }]},
            )

            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["industries"][0]["tracking"]["processed_count"], 1)
            evidence_rows = (root / "data" / "opportunity" / "evidence_units.jsonl").read_text(encoding="utf-8")
            self.assertIn("正式政策发布", evidence_rows)
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.source_watermarks["source:official"]["last_item_id"], "official_1")

    def test_event_published_before_first_seen_is_not_visible_before_first_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            queue = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            item = self._verification("verify_visibility", "创新药政策兑现", "正式政策发布")
            item.industry_id = record.industry_id
            item.playbook_version = record.playbook_version
            queue.enqueue(item)
            events_path = root / "data" / "event_memory" / "events.json"
            events_path.parent.mkdir(parents=True, exist_ok=True)
            events_path.write_text(json.dumps({"events": {
                "policy_late_seen": {
                    "event_id": "policy_late_seen", "industry_id": record.industry_id,
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "first_seen_at": "2026-08-16T11:00:00+08:00",
                    "title": "创新药正式政策发布", "summary": "正式政策发布支持创新药",
                    "signal_type": "policy_positive",
                }
            }}, ensure_ascii=False), encoding="utf-8")

            result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")

            self.assertEqual(result["verification"]["completed_count"], 0)
            restored = PendingVerificationQueue(
                root / "data" / "opportunity" / "pending_verifications.json",
                history_path=root / "data" / "opportunity" / "pending_verifications.jsonl",
            )
            self.assertEqual(restored.get("verify_visibility").status, VerificationStatus.PENDING)

    def test_source_failure_is_exposed_by_runtime_status_and_does_not_advance_watermark(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)

            result = OpportunityRuntime(root).run_once(
                phase="pre_market",
                as_of="2026-08-16T10:00:00+08:00",
                source_batches={"source:broken": RuntimeError("official timeout")},
            )

            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["errors"])
            self.assertEqual(result["industries"][0]["tracking"]["status"], "stale")
            restored = WatchRegistry(root / "data" / "opportunity" / "watch_registry.json").get(record.industry_id)
            self.assertEqual(restored.health_status, "partial")
            self.assertIsNone(restored.source_watermarks["source:broken"]["last_item_id"])

    def test_runtime_loads_persisted_source_batches_when_no_batches_argument_is_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, record = self._setup_watch(root)
            batches_path = root / "data" / "opportunity" / "source_batches.json"
            batches_path.parent.mkdir(parents=True, exist_ok=True)
            batches_path.write_text(json.dumps({"sources": {
                "source:official": [{
                    "item_id": "persisted_1",
                    "industry_id": record.industry_id,
                    "subject": "创新药", "action": "正式发布",
                    "object": "正式政策发布", "value": "支持创新药", "unit": "text",
                    "source_family": "policy", "source_tier": "S",
                    "evidence_class": "confirmed_fact", "event_type": "policy_change",
                    "direction": "positive",
                    "published_at": "2026-08-16T09:00:00+08:00",
                    "available_at": "2026-08-16T09:00:00+08:00",
                    "excerpt": "正式政策发布支持创新药",
                }]
            }}, ensure_ascii=False), encoding="utf-8")

            result = OpportunityRuntime(root).run_once(phase="pre_market", as_of="2026-08-16T10:00:00+08:00")

            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["industries"][0]["tracking"]["processed_count"], 1)


if __name__ == "__main__":
    unittest.main()
