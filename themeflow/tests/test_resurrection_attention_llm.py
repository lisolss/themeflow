import unittest
from datetime import datetime, timezone

from themeflow.attention.router import MarketAttentionRouter
from themeflow.lifecycle.engine import LifecycleEngine
from themeflow.llm.evidence import LLMEvidenceBuilder
from themeflow.llm.router import LLMRouter
from themeflow.schemas import Evidence, Theme, ThemeState


def _ev(eid, etype, value, supports=ThemeState.RESURRECTION):
    return Evidence(
        evidence_id=eid,
        theme_id="theme_mlcc",
        timestamp=datetime(2026, 6, 16, tzinfo=timezone.utc),
        evidence_type=etype,
        claim=etype,
        value=value,
        supports_state=supports,
    )


class ResurrectionAttentionLLMTests(unittest.TestCase):
    def test_resurrection_requires_effectiveness_and_chip_cooling_not_just_news(self):
        theme = Theme(theme_id="theme_mlcc", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=90)
        evidence = [
            _ev("e_history", "history", {"first_wave_return": 0.18}),
            _ev("e_news", "news", {"count": 2}),
            _ev("e_leader", "leader", {"leaders": ["300001"]}),
            _ev("e_competition", "competition", {"released": True}),
        ]

        weak = LifecycleEngine().evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})
        self.assertEqual(weak.to_state, ThemeState.DORMANT)

        strong = LifecycleEngine().evaluate(
            theme,
            evidence + [
                _ev("e_effective", "effectiveness", {"effective_score": 0.82, "historical_hit_rate": 0.7}),
                _ev("e_chip", "chip_cooling", {"chip_cooling_score": 0.75}),
            ],
            market_attention={"released_themes": ["MLCC涨价"]},
        )
        self.assertEqual(strong.to_state, ThemeState.RESURRECTION)

    def test_attention_router_exposes_rank_and_release_from_previous_blocker(self):
        snapshot = MarketAttentionRouter().build_snapshot([
            {"theme_id": "mlcc", "name": "MLCC涨价", "turnover": 60.0, "limit_ups": 2, "leaders": 2, "previous_blocker_theme": "光模块"},
            {"theme_id": "optical", "name": "光模块", "turnover": 10.0, "limit_ups": 0, "leaders": 0},
            {"theme_id": "cpu", "name": "CPU", "turnover": 8.0, "limit_ups": 0, "leaders": 0},
        ])

        self.assertEqual(snapshot.strongest_theme, "MLCC涨价")
        self.assertEqual(snapshot.theme_rank[0]["name"], "MLCC涨价")
        self.assertIn("MLCC涨价", snapshot.released_themes)
        self.assertIn("CPU", snapshot.blocked_themes)

    def test_llm_reasoning_is_recorded_as_evidence_and_cannot_trigger_state(self):
        router = LLMRouter(
            {"resurrection_reasoning": "codex"},
            {"codex": lambda prompt: {"model": "codex-5.5", "dry_run": True, "content": "资金回流，但需要行情证据确认"}},
        )
        theme = Theme(theme_id="theme_mlcc", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=90)

        evidence = LLMEvidenceBuilder(router).resurrection_reasoning(theme, {"previous_blocker_theme": "光模块"})

        self.assertEqual(evidence.evidence_type, "llm_resurrection_reasoning")
        self.assertIsNone(evidence.supports_state)
        self.assertIsNone(evidence.opposes_state)
        self.assertEqual(evidence.value["task"], "resurrection_reasoning")
        self.assertEqual(evidence.value["response"]["model"], "codex-5.5")


if __name__ == "__main__":
    unittest.main()
