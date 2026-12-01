import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.models import (
    EvidenceClass, EvidenceUnit, OpportunitySnapshot, OpportunityStage, SourceTier,
)
from themeflow.opportunity.report import (
    build_opportunity_report, render_opportunity_report, write_opportunity_report,
)
from themeflow.report.render import render_opportunity_markdown
from themeflow.opportunity.verification_queue import PendingVerification, VerificationStatus


class OpportunityReportTests(unittest.TestCase):
    def _evidence(self, evidence_id, direction="positive"):
        return EvidenceUnit(
            evidence_id=evidence_id, industry_id="industry_demo", subject="创新药公司",
            action="披露", object="license-out首付款", value="500", unit="USD",
            evidence_class=EvidenceClass.CONFIRMED_FACT, source_tier=SourceTier.A,
            source_id="source:company", source_family="company",
            published_at="2026-08-26T09:00:00+08:00", first_seen_at="2026-08-26T09:01:00+08:00",
            available_at="2026-08-26T09:01:00+08:00", excerpt="公司公告披露首付款",
            playbook_version="industry_demo.v1.hash", direction=direction,
        )

    def _snapshot(self, stage, evidence_ids, pending_ids, reason):
        return OpportunitySnapshot(
            snapshot_id="snap_" + stage.value, industry_id="industry_demo",
            evaluation_as_of="2026-08-26T09:05:00+08:00",
            config_version="industry_demo.v1.hash", opportunity_stage=stage,
            theme_state="unknown", evidence_ids=evidence_ids, counter_evidence_ids=[],
            pending_verification_ids=pending_ids, scores={"industry_validation": 0.5},
            change_reason=reason,
        )

    def _pending(self):
        return PendingVerification(
            verification_id="verify_1", industry_id="industry_demo", claim_id="claim_1",
            claim="BD兑现正在改善", expected_at=None, due_at="2026-08-30T09:00:00+08:00",
            source_refs=["source:company"], pass_conditions=["下一期公告确认"],
            fail_conditions=["公司公告否认"], playbook_version="industry_demo.v1.hash",
            created_at="2026-08-26T09:01:00+08:00", available_at="2026-08-26T09:01:00+08:00",
            status=VerificationStatus.PENDING,
        )

    def test_report_contains_incremental_delta_evidence_verification_and_gaps(self):
        previous = self._snapshot(OpportunityStage.ANOMALY, ["ev_old"], [], "old")
        current = self._snapshot(OpportunityStage.ACCUMULATING_EVIDENCE, ["ev_old", "ev_new"], ["verify_1"], "stage changed")
        report = build_opportunity_report(
            current, [self._evidence("ev_new")], [self._pending()],
            {"invalidators": ["公司公告否认首付款"], "sources": [{"source_id": "source:company"}]},
            previous_snapshot=previous, data_gaps=["source:official stale"],
        )
        self.assertEqual(report["opportunity_stage"], "accumulating_evidence")
        self.assertEqual(report["delta"]["new_evidence_ids"], ["ev_new"])
        self.assertEqual(report["delta"]["stage_change"]["from"], "anomaly")
        self.assertEqual(report["supporting_evidence"][0]["evidence_id"], "ev_new")
        self.assertEqual(report["next_verification"][0]["verification_id"], "verify_1")
        self.assertEqual(report["invalidators"], ["公司公告否认首付款"])
        self.assertEqual(report["data_gaps"], ["source:official stale"])
        self.assertTrue(report["why_now"])

    def test_report_is_renderable_and_writable_as_json_and_markdown(self):
        current = self._snapshot(OpportunityStage.ANOMALY, ["ev_new"], ["verify_1"], "new evidence")
        report = build_opportunity_report(current, [self._evidence("ev_new")], [self._pending()], {})
        markdown = render_opportunity_report(report)
        self.assertEqual(markdown, render_opportunity_markdown(report))
        self.assertIn("why_now", markdown)
        self.assertIn("下一验证", markdown)
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_opportunity_report(report, Path(tmp) / "reports", as_of="2026-08-26T09:05:00+08:00")
            self.assertTrue(paths["json"].exists())
            self.assertTrue(paths["markdown"].exists())
            self.assertEqual(paths["markdown"].name, "report.md")
            self.assertTrue(paths["industry_markdown"].exists())

    def test_multi_industry_reports_aggregate_into_summary_without_overwriting(self):
        snap1 = OpportunitySnapshot(
            snapshot_id="snap_1", industry_id="industry_ai",
            evaluation_as_of="2026-08-26T09:05:00+08:00",
            config_version="v1", opportunity_stage=OpportunityStage.ACCUMULATING_EVIDENCE,
            theme_state="ignition", evidence_ids=["ev_1"], counter_evidence_ids=[],
            pending_verification_ids=["verify_1"], scores={"industry_validation": 1.0},
            change_reason="2 families confirmed",
        )
        snap2 = OpportunitySnapshot(
            snapshot_id="snap_2", industry_id="industry_drug",
            evaluation_as_of="2026-08-26T09:05:00+08:00",
            config_version="v1", opportunity_stage=OpportunityStage.MARKET_CONFIRMED,
            theme_state="main_wave", evidence_ids=["ev_2"], counter_evidence_ids=[],
            pending_verification_ids=[], scores={"market_breadth": 0.65},
            change_reason="market breadth confirmed",
        )
        archived_item = self._pending()
        archived_item.verification_id = "verify_archived"
        archived_item.status = VerificationStatus.UNVERIFIED
        rep1 = build_opportunity_report(snap1, [self._evidence("ev_1")], [self._pending(), archived_item], {})
        rep2 = build_opportunity_report(snap2, [self._evidence("ev_2")], [], {})
        self.assertEqual(len(rep1["next_verification"]), 1)
        self.assertEqual(rep1["next_verification"][0]["verification_id"], "verify_1")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reports"
            write_opportunity_report(rep1, root, as_of="2026-08-26T09:05:00+08:00")
            paths = write_opportunity_report(rep2, root, as_of="2026-08-26T09:05:00+08:00")
            summary_md = paths["markdown"].read_text(encoding="utf-8")
            self.assertIn("行业机会跟踪总览", summary_md)
            self.assertIn("industry_ai", summary_md)
            self.assertIn("industry_drug", summary_md)


if __name__ == "__main__":
    unittest.main()
