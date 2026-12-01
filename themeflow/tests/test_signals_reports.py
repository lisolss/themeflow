import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from themeflow.human.control import HumanControlPlane
from themeflow.outcome.collector import compute_signal_outcome
from themeflow.report.archive import ReportArchive
from themeflow.schemas import Signal, ThemeState
from themeflow.signals.emitter import SignalEmitter


class SignalReportTests(unittest.TestCase):
    def test_signal_emitter_requires_evidence_and_failure_condition(self):
        signal = SignalEmitter().emit(
            theme_id="theme_mlcc",
            signal_type="STRONG_BUY",
            priority="P0",
            from_state=ThemeState.DORMANT,
            to_state=ThemeState.RESURRECTION,
            evidence_ids=["e1"],
            counter_evidence_ids=["c1"],
            why_now="资金回流且前强主线退潮",
            failure_condition=["leader 跌破启动日低点"],
        )
        self.assertEqual(signal.priority, "P0")
        self.assertEqual(signal.evidence_ids, ["e1"])

    def test_human_decisions_are_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            plane = HumanControlPlane(Path(tmp) / "human.jsonl")
            plane.record("approve_signal", "theme_mlcc", "sig1", "证据充分", operator="me")
            plane.record("downgrade_priority", "theme_mlcc", "sig1", "大盘弱", operator="me")
            self.assertEqual(len(plane.list_decisions()), 2)

    def test_report_archive_writes_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = ReportArchive(Path(tmp))
            path = archive.write_daily_snapshot("2026-06-15", "pre_market", {"themes": []})
            self.assertTrue(path.exists())
            self.assertIn("snapshot_pre_market.json", str(path))

    def test_outcome_computes_sector_and_leader_excess(self):
        outcome = compute_signal_outcome(
            signal_id="sig1",
            theme_id="theme_mlcc",
            sector_returns=[0.10, 0.0],
            leader_returns=[0.20, 0.10],
            benchmark_return=0.02,
        )
        self.assertAlmostEqual(outcome.sector_equal_return, 0.05)
        self.assertAlmostEqual(outcome.leader_equal_return, 0.15)
        self.assertAlmostEqual(outcome.excess_return_sector, 0.03)
        self.assertAlmostEqual(outcome.excess_return_leader, 0.13)


if __name__ == "__main__":
    unittest.main()
