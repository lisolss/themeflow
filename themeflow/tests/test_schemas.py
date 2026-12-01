import unittest
from datetime import datetime, timezone

from themeflow.schemas import Evidence, Signal, Theme, ThemeState


class SchemaTests(unittest.TestCase):
    def test_theme_defaults_to_unknown_state(self):
        theme = Theme(theme_id="theme_mlcc", name="MLCC涨价")
        self.assertIs(theme.state, ThemeState.UNKNOWN)
        self.assertEqual(theme.core_pool, [])
        self.assertEqual(theme.watch_pool, [])

    def test_signal_requires_why_now_and_failure_condition(self):
        signal = Signal(
            signal_id="sig1",
            theme_id="theme_mlcc",
            signal_type="STRONG_BUY",
            priority="P0",
            from_state=ThemeState.DORMANT,
            to_state=ThemeState.RESURRECTION,
            triggered_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
            why_now="资金重新确认，前强主线退潮",
            failure_condition=["leader 放量回落"],
        )
        self.assertEqual(signal.expected_horizon, "T+5_to_T+10")
        self.assertTrue(signal.why_now)
        self.assertTrue(signal.failure_condition)

    def test_evidence_serializes_enum_and_datetime(self):
        evidence = Evidence(
            evidence_id="ev1",
            theme_id="theme_mlcc",
            timestamp=datetime(2026, 6, 15, tzinfo=timezone.utc),
            evidence_type="relative_strength",
            claim="leader RS breakout",
            value={"rs": 1.25},
            supports_state=ThemeState.IGNITION,
        )
        data = evidence.to_dict()
        self.assertEqual(data["supports_state"], "ignition")
        self.assertEqual(data["timestamp"], "2026-06-15T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
