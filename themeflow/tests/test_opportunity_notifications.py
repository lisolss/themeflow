import json
import tempfile
import unittest
from pathlib import Path

from themeflow.notify.telegram_bot import TelegramBot
from themeflow.opportunity.notification import NotificationLedger


class OpportunityNotificationTests(unittest.TestCase):
    def test_same_material_change_is_not_notified_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = NotificationLedger(Path(tmp) / "notifications.jsonl")
            first = ledger.record_if_new({"industry_id": "industry_demo", "delta": ["new evidence"], "evidence_ids": ["ev_1"]})
            second = ledger.record_if_new({"industry_id": "industry_demo", "delta": ["new evidence"], "evidence_ids": ["ev_1"]})
            self.assertTrue(first)
            self.assertFalse(second)
            self.assertEqual(1, len(Path(tmp, "notifications.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_material_change_payload_ignores_volatile_message_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = NotificationLedger(Path(tmp) / "notifications.jsonl")
            first = ledger.record_if_new({
                "industry_id": "industry_demo",
                "message_id": "101",
                "source_id": "telegram:one",
                "material_change_payload": {"claim": "same", "direction": "positive"},
            })
            second = ledger.record_if_new({
                "industry_id": "industry_demo",
                "message_id": "102",
                "source_id": "telegram:two",
                "material_change_payload": {"claim": "same", "direction": "positive"},
            })
            self.assertTrue(first)
            self.assertFalse(second)

    def test_telegram_opportunity_message_has_required_incremental_fields(self):
        bot = TelegramBot("token", "chat", dry_run=True)
        payload = bot.send_opportunity({
            "industry_id": "industry_demo",
            "opportunity_stage": "accumulating_evidence",
            "why_now": "新增公司公告确认", 
            "delta": ["新增独立公司公告"],
            "evidence_sources": [{"source_id": "source:company", "source_tier": "A"}],
            "next_verification": [{"verification_id": "verify_1", "claim": "等待下一期财报", "pass_conditions": ["收入确认"]}],
            "invalidators": ["公司公告否认订单"],
        })
        self.assertTrue(payload["dry_run"])
        text = payload["text"]
        self.assertIn("why_now: 新增公司公告确认", text)
        self.assertIn("delta: 新增独立公司公告", text)
        self.assertIn("evidence_sources: source:company/A", text)
        self.assertIn("next_verification: verify_1", text)
        self.assertIn("invalidators: 公司公告否认订单", text)

    def test_different_evidence_is_notified(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = NotificationLedger(Path(tmp) / "notifications.jsonl")
            self.assertTrue(ledger.record_if_new({"industry_id": "industry_demo", "evidence_ids": ["ev_1"]}))
            self.assertTrue(ledger.record_if_new({"industry_id": "industry_demo", "evidence_ids": ["ev_2"]}))


if __name__ == "__main__":
    unittest.main()
