import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from themeflow.opportunity.models import (
    CanonicalEvent,
    Claim,
    EvidenceClass,
    EvidenceUnit,
    OpportunitySnapshot,
    OpportunityStage,
    SourceTier,
    SourceWatermark,
)


class OpportunityModelsTests(unittest.TestCase):
    def test_evidence_round_trip_serializes_enums_and_pit_fields(self):
        evidence = EvidenceUnit(
            evidence_id="ev_1",
            industry_id="industry_demo",
            subject="公司A",
            action="上调",
            object="收入指引",
            value="20%",
            unit="percent",
            evidence_class=EvidenceClass.CONFIRMED_FACT,
            source_tier=SourceTier.A,
            source_id="company:company_a",
            source_family="company_a",
            published_at="2026-08-08T09:00:00+08:00",
            first_seen_at="2026-08-08T09:05:00+08:00",
            available_at="2026-08-08T09:05:00+08:00",
            excerpt="公司公告原文",
            playbook_version="industry_demo.v1.hash",
        )
        payload = evidence.to_dict()
        restored = EvidenceUnit.from_dict(payload)
        self.assertEqual(restored.evidence_class, EvidenceClass.CONFIRMED_FACT)
        self.assertEqual(restored.source_tier, SourceTier.A)
        self.assertEqual(restored.available_at, "2026-08-08T09:05:00+08:00")
        self.assertEqual(restored.playbook_version, "industry_demo.v1.hash")

    def test_snapshot_requires_point_in_time_fields_and_round_trips(self):
        snapshot = OpportunitySnapshot(
            snapshot_id="snap_1",
            industry_id="industry_demo",
            evaluation_as_of="2026-08-08T09:30:00+08:00",
            config_version="industry_demo.v1.hash",
            opportunity_stage=OpportunityStage.BASELINE,
            theme_state="unknown",
            evidence_ids=["ev_1"],
            counter_evidence_ids=["ev_2"],
            pending_verification_ids=["verify_1"],
            scores={"industry_validation": 0.2},
            change_reason="initial snapshot",
        )
        restored = OpportunitySnapshot.from_dict(snapshot.to_dict())
        self.assertEqual(restored.evaluation_as_of, snapshot.evaluation_as_of)
        self.assertEqual(restored.config_version, snapshot.config_version)
        self.assertEqual(restored.evidence_ids, ["ev_1"])
        self.assertEqual(restored.counter_evidence_ids, ["ev_2"])
        self.assertEqual(restored.pending_verification_ids, ["verify_1"])

    def test_required_fields_are_not_silently_defaulted(self):
        with self.assertRaises(ValueError):
            EvidenceUnit.from_dict({"evidence_id": "ev_missing"})
        with self.assertRaises(ValueError):
            OpportunitySnapshot.from_dict({"snapshot_id": "snap_missing"})

    def test_canonical_event_and_claim_round_trip(self):
        event = CanonicalEvent(
            event_id="event_1",
            industry_id="industry_demo",
            fingerprint="fp_1",
            event_type="guidance_change",
            source_family_ids=["company_a"],
            evidence_ids=["ev_1"],
            novelty="new",
            occurred_at="2026-08-08T09:00:00+08:00",
            available_at="2026-08-08T09:05:00+08:00",
            playbook_version="industry_demo.v1.hash",
        )
        claim = Claim(
            claim_id="claim_1",
            industry_id="industry_demo",
            statement="盈利兑现正在改善",
            supporting_evidence_ids=["ev_1"],
            counter_evidence_ids=["ev_2"],
            invalidators=["下一季度指引下调"],
            next_verification_id="verify_1",
            playbook_version="industry_demo.v1.hash",
        )
        self.assertEqual(CanonicalEvent.from_dict(event.to_dict()).fingerprint, "fp_1")
        self.assertEqual(Claim.from_dict(claim.to_dict()).next_verification_id, "verify_1")

    def test_legacy_watermark_without_phase_two_fields_keeps_defaults(self):
        restored = SourceWatermark.from_dict({"source_id": "source:legacy", "last_item_id": "9"})
        self.assertEqual(restored.status, "pending")
        self.assertEqual(restored.item_count, 0)
        self.assertIsNone(restored.last_attempt_at)

    def test_watermark_round_trip(self):
        watermark = SourceWatermark(
            source_id="telegram:financial_express",
            cursor="2026-08-08T09:00:00+08:00",
            last_item_id="123",
            last_seen_at="2026-08-08T09:00:00+08:00",
            last_success_at="2026-08-08T09:01:00+08:00",
        )
        restored = SourceWatermark.from_dict(watermark.to_dict())
        self.assertEqual(restored.source_id, "telegram:financial_express")
        self.assertEqual(restored.last_item_id, "123")


if __name__ == "__main__":
    unittest.main()
