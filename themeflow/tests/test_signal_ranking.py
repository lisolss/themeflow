import unittest
from datetime import datetime, timedelta, timezone

from themeflow.schemas import Signal, ThemeState
from themeflow.signals.ranker import RankingPolicy, SignalRanker


def _signal(theme_id, priority, effective, confidence, features):
    return Signal(
        signal_id=f"sig_{theme_id}",
        theme_id=theme_id,
        signal_type="STRONG_BUY" if priority == "P0" else "BUY",
        priority=priority,
        from_state=ThemeState.DORMANT if priority == "P0" else ThemeState.SEEDLING,
        to_state=ThemeState.RESURRECTION if priority == "P0" else ThemeState.IGNITION,
        triggered_at=datetime(2026, 6, 16, tzinfo=timezone.utc),
        why_now="资金、历史有效性和注意力释放同时确认",
        failure_condition=["leader RS 跌破阈值"],
        leader_pool=["300001"],
        sector_equal_pool=["300001", "300002"],
        confidence=confidence,
        effective_score=effective,
        direction="long",
        expires_at=datetime(2026, 6, 23, tzinfo=timezone.utc),
        similar_past=["story_2026_02_mlcc"],
        ranking_features=features,
    )


class SignalRankingTests(unittest.TestCase):
    def test_ranker_caps_p0_p1_and_demotes_overflow_to_watch(self):
        signals = [
            _signal("mlcc", "P0", 0.86, 0.82, {"leader_rs": 0.18, "breadth": 0.72, "attention_release": 0.9}),
            _signal("robot", "P0", 0.80, 0.80, {"leader_rs": 0.15, "breadth": 0.68, "attention_release": 0.7}),
            _signal("generic_ai", "P0", 0.70, 0.90, {"leader_rs": 0.16, "breadth": 0.65, "attention_release": 0.6}),
            _signal("gold", "P1", 0.72, 0.70, {"leader_rs": 0.11, "breadth": 0.60}),
            _signal("resource", "P1", 0.60, 0.68, {"leader_rs": 0.08, "breadth": 0.58}),
        ]

        ranked = SignalRanker(RankingPolicy(max_p0=2, max_p1=1)).rank(
            signals,
            theme_names={"generic_ai": "人工智能", "mlcc": "MLCC涨价", "robot": "人形机器人", "gold": "黄金概念", "resource": "稀缺资源"},
        )

        self.assertEqual([s.theme_id for s in ranked if s.priority == "P0"], ["mlcc", "robot"])
        self.assertEqual([s.theme_id for s in ranked if s.priority == "P1"], ["gold"])
        overflow = {s.theme_id: s for s in ranked if s.theme_id in {"generic_ai", "resource"}}
        self.assertEqual(overflow["generic_ai"].priority, "P4")
        self.assertEqual(overflow["generic_ai"].signal_type, "WATCH")
        self.assertEqual(overflow["generic_ai"].original_priority, "P0")
        self.assertGreater(ranked[0].ranking_score, ranked[-1].ranking_score)

    def test_executable_signal_requires_expiry_and_effective_score(self):
        signal = _signal("mlcc", "P0", 0.81, 0.77, {"leader_rs": 0.14})

        self.assertGreaterEqual(signal.effective_score, 0.8)
        self.assertEqual(signal.direction, "long")
        self.assertGreater(signal.expires_at, signal.triggered_at + timedelta(days=1))


if __name__ == "__main__":
    unittest.main()
