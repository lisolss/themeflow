import tempfile
import unittest
from pathlib import Path

from themeflow.opportunity.verification_queue import PendingVerification, PendingVerificationQueue, VerificationStatus


class PendingVerificationQueueTests(unittest.TestCase):
    def _item(self, verification_id="verify_1", due_at="2026-08-24T10:00:00+08:00"):
        return PendingVerification(
            verification_id=verification_id,
            industry_id="industry_demo",
            claim_id="claim_1",
            claim="公司订单将在下一期公告确认",
            expected_at="2026-08-24T09:00:00+08:00",
            due_at=due_at,
            source_refs=["source:company"],
            pass_conditions=["公司公告确认订单"],
            fail_conditions=["公司公告否认订单"],
            playbook_version="industry_demo.v1.hash",
            created_at="2026-08-23T09:00:00+08:00",
            available_at="2026-08-23T09:00:00+08:00",
        )

    def test_due_overdue_completed_failed_and_unverified_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            queue.enqueue(self._item("verify_due", "2026-08-24T10:00:00+08:00"))
            queue.enqueue(self._item("verify_overdue", "2026-08-24T09:00:00+08:00"))
            queue.mark_due(as_of="2026-08-24T10:00:00+08:00", overdue_after_minutes=30)
            self.assertEqual(queue.get("verify_due").status, VerificationStatus.DUE)
            self.assertEqual(queue.get("verify_overdue").status, VerificationStatus.OVERDUE)

            queue.resolve("verify_due", status=VerificationStatus.COMPLETED, evidence_ids=["ev_pass"], checked_at="2026-08-24T10:05:00+08:00")
            queue.resolve("verify_overdue", status=VerificationStatus.UNVERIFIED, evidence_ids=[], checked_at="2026-08-24T10:05:00+08:00", note="source missing")
            queue.enqueue(self._item("verify_failed", "2026-08-24T11:00:00+08:00"))
            queue.resolve("verify_failed", status=VerificationStatus.FAILED, evidence_ids=["ev_fail"], checked_at="2026-08-24T10:06:00+08:00")

            self.assertEqual(queue.get("verify_due").result_evidence_ids, ["ev_pass"])
            self.assertEqual(queue.get("verify_overdue").status, VerificationStatus.UNVERIFIED)
            self.assertEqual(queue.get("verify_failed").status, VerificationStatus.FAILED)

    def test_restart_preserves_current_state_and_append_only_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pending_verifications.json"
            queue = PendingVerificationQueue(path)
            queue.enqueue(self._item())
            queue.mark_due(as_of="2026-08-24T10:00:00+08:00")
            queue.resolve("verify_1", status=VerificationStatus.COMPLETED, evidence_ids=["ev_1"], checked_at="2026-08-24T10:05:00+08:00")

            restored = PendingVerificationQueue(path)
            self.assertEqual(restored.get("verify_1").status, VerificationStatus.COMPLETED)
            history = restored.history("verify_1")
            self.assertEqual([row["status"] for row in history], ["pending", "due", "completed"])
            self.assertEqual([row["revision"] for row in history], [1, 2, 3])

    def test_point_in_time_query_cannot_see_future_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            queue.enqueue(self._item())
            queue.mark_due(as_of="2026-08-24T10:00:00+08:00")
            queue.resolve("verify_1", status=VerificationStatus.COMPLETED, evidence_ids=["ev_1"], checked_at="2026-08-24T10:05:00+08:00")

            at_due = queue.get("verify_1", as_of="2026-08-24T10:02:00+08:00")
            after_resolution = queue.get("verify_1", as_of="2026-08-24T10:06:00+08:00")
            self.assertEqual(at_due.status, VerificationStatus.DUE)
            self.assertEqual(after_resolution.status, VerificationStatus.COMPLETED)

    def test_same_hypothesis_from_new_source_merges_source_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            first = self._item("verify_merge")
            second = self._item("verify_merge")
            second.source_refs = ["source:official"]
            queue.enqueue(first)
            merged = queue.enqueue(second)
            self.assertEqual(merged.source_refs, ["source:company", "source:official"])
            self.assertEqual(merged.revision, 2)

    def test_duplicate_enqueue_is_idempotent_but_conflicting_payload_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            first = queue.enqueue(self._item())
            second = queue.enqueue(self._item())
            self.assertEqual(first.revision, second.revision)
            conflicting = self._item()
            conflicting.claim = "不同主张"
            with self.assertRaises(ValueError):
                queue.enqueue(conflicting)

    def test_archive_expired_archives_overdue_items_only_with_grace(self):
        """有 due_at 的超期项在 grace_days 之后归档；未超期的不动。"""
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            queue.enqueue(self._item("verify_old", "2026-08-01T10:00:00+08:00"))
            queue.enqueue(self._item("verify_recent", "2026-08-24T10:00:00+08:00"))

            archived = queue.archive_expired(as_of="2026-08-24T10:00:00+08:00", grace_days=7)

            self.assertEqual([item.verification_id for item in archived], ["verify_old"])
            self.assertEqual(queue.get("verify_old").status, VerificationStatus.UNVERIFIED)
            self.assertEqual(queue.get("verify_recent").status, VerificationStatus.PENDING)
            plain = queue.get("verify_old")
            self.assertIn("grace_days", plain.note)
            self.assertEqual(plain.result_evidence_ids, [])

    def test_archive_expired_is_idempotent_and_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pending_verifications.json"
            queue = PendingVerificationQueue(path)
            queue.enqueue(self._item("verify_old", "2026-08-01T10:00:00+08:00"))

            first = queue.archive_expired(as_of="2026-08-24T10:00:00+08:00", grace_days=7)
            second = queue.archive_expired(as_of="2026-08-24T10:00:00+08:00", grace_days=7)

            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])
            # append-only：历史里保留 pending 与 unverified 两条，不删除历史
            statuses = [row["status"] for row in queue.history("verify_old")]
            self.assertEqual(statuses, ["pending", "unverified"])

    def test_archive_expired_skips_legacy_items_by_default(self):
        """due_at 为空的历史遗留项默认**不**自动归档（需显式一次性清理）。"""
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            legacy = self._item("verify_legacy", due_at=None)
            legacy.created_at = "2026-01-01T09:00:00+08:00"
            queue.enqueue(legacy)

            archived = queue.archive_expired(as_of="2026-08-24T10:00:00+08:00", grace_days=7)
            self.assertEqual(archived, [])
            self.assertEqual(queue.get("verify_legacy").status, VerificationStatus.PENDING)

            # 显式传 legacy_idle_days 才会归档
            archived_explicit = queue.archive_expired(
                as_of="2026-08-24T10:00:00+08:00", grace_days=7, legacy_idle_days=14
            )
            self.assertEqual([item.verification_id for item in archived_explicit], ["verify_legacy"])
            self.assertEqual(queue.get("verify_legacy").status, VerificationStatus.UNVERIFIED)
            self.assertIn("legacy", queue.get("verify_legacy").note)

    def test_archive_expired_fast_path_returns_empty_when_nothing_can_expire(self):
        """快路径：最老项都未到阈值时直接返回，不遍历全部（结果仍必须为空）。"""
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            queue.enqueue(self._item("verify_future", "2027-01-01T10:00:00+08:00"))
            archived = queue.archive_expired(as_of="2026-08-24T10:00:00+08:00", grace_days=7, legacy_idle_days=14)
            self.assertEqual(archived, [])
            self.assertEqual(queue.get("verify_future").status, VerificationStatus.PENDING)

    def test_same_hypothesis_with_different_due_at_is_idempotent_not_conflicting(self):
        """due_at 只是调度期限，不参与身份判定。

        入队方按各自 as_of 计算 due_at：同一假设在不同时点被再次观察到会得到
        不同的 due_at。若把 due_at 计入身份，会误判为 conflicting 并抛错
        （加 due_at 时曾因此打断 tracker 正常流程）。
        """
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            first = self._item("verify_same", "2026-09-01T10:00:00+08:00")
            queue.enqueue(first)

            second = self._item("verify_same", "2026-09-08T10:00:00+08:00")
            merged = queue.enqueue(second)  # 不应抛 ValueError

            self.assertEqual(merged.verification_id, "verify_same")
            # 保留首次的 due_at，不被后续观察覆盖
            self.assertEqual(queue.get("verify_same").due_at, "2026-09-01T10:00:00+08:00")
            self.assertEqual(queue.get("verify_same").revision, first.revision)

    def test_enqueue_dedup_similar_merges_within_industry_and_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PendingVerificationQueue(Path(tmp) / "pending_verifications.json")
            first = self._item("verify_ai_1", "2026-09-10T10:00:00+08:00")
            first.industry_id = "industry_ai"
            first.claim_id = "claim_ai_1"
            first.claim = "OpenAI更新使用政策，要求模型路由器和AI网关在提供访问权限前必须获得OpenAI审核批准"
            first.source_refs = ["telegram:financial_express"]
            first.created_at = "2026-09-01T10:00:00+08:00"
            first.available_at = "2026-09-01T10:00:00+08:00"
            queue.enqueue(first, dedup_similar=True)

            second = self._item("verify_ai_2", "2026-09-12T10:00:00+08:00")
            second.industry_id = "industry_ai"
            second.claim_id = "claim_ai_2"
            second.claim = "OpenAI宣布更新使用政策，要求模型路由器和AI网关提供访问权限前须获得OpenAI审核批准"
            second.source_refs = ["telegram:jin10"]
            second.created_at = "2026-09-02T10:00:00+08:00"
            second.available_at = "2026-09-02T10:00:00+08:00"
            merged = queue.enqueue(second, dedup_similar=True)

            distinct = self._item("verify_ai_distinct", "2026-09-12T10:00:00+08:00")
            distinct.industry_id = "industry_ai"
            distinct.claim_id = "claim_ai_3"
            distinct.claim = "英伟达季度财报数据中心营收超预期增长引发光模块景气上行"
            distinct.created_at = "2026-09-02T10:00:00+08:00"
            distinct.available_at = "2026-09-02T10:00:00+08:00"
            queue.enqueue(distinct, dedup_similar=True)

            other_ind = self._item("verify_other_ind", "2026-09-12T10:00:00+08:00")
            other_ind.industry_id = "industry_other"
            other_ind.claim_id = "claim_other"
            other_ind.claim = second.claim
            other_ind.created_at = "2026-09-02T10:00:00+08:00"
            other_ind.available_at = "2026-09-02T10:00:00+08:00"
            queue.enqueue(other_ind, dedup_similar=True)

            outside_window = self._item("verify_ai_late", "2026-09-25T10:00:00+08:00")
            outside_window.industry_id = "industry_ai"
            outside_window.claim_id = "claim_ai_late"
            outside_window.claim = second.claim
            outside_window.created_at = "2026-09-15T10:00:00+08:00"
            outside_window.available_at = "2026-09-15T10:00:00+08:00"
            queue.enqueue(outside_window, dedup_similar=True)

            self.assertEqual(merged.verification_id, "verify_ai_1")
            self.assertEqual(queue.get("verify_ai_1").source_refs, ["telegram:financial_express", "telegram:jin10"])
            self.assertIsNone(queue.get("verify_ai_2"))
            self.assertIsNotNone(queue.get("verify_ai_distinct"))
            self.assertIsNotNone(queue.get("verify_other_ind"))
            self.assertIsNotNone(queue.get("verify_ai_late"))
            self.assertEqual(queue.count(), 4)


if __name__ == "__main__":
    unittest.main()

