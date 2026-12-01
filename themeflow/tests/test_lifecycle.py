import unittest
from datetime import datetime, timezone

from themeflow.attention.router import MarketAttentionRouter
from themeflow.lifecycle.engine import LifecycleEngine
from themeflow.schemas import Evidence, Theme, ThemeState


class LifecycleTests(unittest.TestCase):
    def ev(self, eid, theme_id, etype, claim, value, supports=None, opposes=None):
        return Evidence(
            evidence_id=eid,
            theme_id=theme_id,
            timestamp=datetime(2026, 6, 15, tzinfo=timezone.utc),
            evidence_type=etype,
            claim=claim,
            value=value,
            supports_state=supports,
            opposes_state=opposes,
        )

    def test_seedling_to_ignition_requires_funds_and_no_blocker(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.SEEDLING)
        evidence = [
            self.ev("e1", "t1", "news", "new catalyst", {"count": 2}, ThemeState.IGNITION),
            self.ev("e2", "t1", "leader", "leader emerged", {"leaders": ["000001"]}, ThemeState.IGNITION),
            self.ev("e3", "t1", "relative_strength", "rs strong", {"rs": 0.2}, ThemeState.IGNITION),
            self.ev("e4", "t1", "breadth", "breadth up", {"breadth": 0.6}, ThemeState.IGNITION),
        ]
        decision = LifecycleEngine().evaluate(theme, evidence, market_attention={"blocked_themes": []})
        self.assertEqual(decision.to_state, ThemeState.IGNITION)

    def test_dormant_to_resurrection_uses_history_and_attention_release(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
        ]
        decision = LifecycleEngine().evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})
        self.assertEqual(decision.to_state, ThemeState.RESURRECTION)

    def test_dormant_resurrection_uses_second_wave_profile_dormancy_window(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=20)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"], "scores": [{"rs": 0.08}]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
            self.ev("e7", "t1", "event_reaction", "event reaction confirmed", {"avg_abnormal_return": 0.08}, ThemeState.RESURRECTION),
            self.ev("e8", "t1", "breadth", "breadth confirmed", {"breadth": 0.62}, ThemeState.RESURRECTION),
        ]

        legacy = LifecycleEngine().evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})
        tuned = LifecycleEngine(
            second_wave_params={
                "dormancy_days_min": 15,
                "chip_cooling_min": 0.5,
                "effective_min": 0.65,
                "historical_hit_min": 0.5,
                "second_wave_score_threshold": 0.35,
                "require_attention_release": True,
            },
            second_wave_profile_source="test_active",
        ).evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})

        self.assertEqual(legacy.to_state, ThemeState.DORMANT)
        self.assertEqual(tuned.to_state, ThemeState.RESURRECTION)

    def test_active_second_wave_loader_rejects_bare_parameters_without_envelope(self):
        import json
        import tempfile
        from pathlib import Path

        from themeflow.second_wave.decision import load_active_second_wave_params

        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp)
            active = registry / "strategies" / "second_wave" / "active.json"
            active.parent.mkdir(parents=True)
            active.write_text(json.dumps({"dormancy_days_min": 5, "second_wave_score_threshold": 0.35}), encoding="utf-8")

            params, source = load_active_second_wave_params(registry)

            self.assertEqual({}, params)
            self.assertEqual("legacy_lifecycle", source)

    def test_active_second_wave_loader_accepts_audited_envelope_params(self):
        import json
        import tempfile
        from pathlib import Path

        from themeflow.second_wave.decision import load_active_second_wave_params

        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp)
            active = registry / "strategies" / "second_wave" / "active.json"
            active.parent.mkdir(parents=True)
            active.write_text(
                json.dumps(
                    {
                        "params": {"dormancy_days_min": 15, "second_wave_score_threshold": 0.35},
                        "source_run_id": "second_wave_20260706_120000",
                        "backtest_metrics": {
                            "resurrection_recall": 0.18,
                            "sample_count": 120,
                            "trade_count": 12,
                        },
                        "risk_flags": [],
                        "applied_by": "me",
                        "applied_at": "2026-07-06T12:00:00+00:00",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            params, source = load_active_second_wave_params(registry)

            self.assertEqual(15, params["dormancy_days_min"])
            self.assertEqual(0.35, params["second_wave_score_threshold"])
            self.assertIn("active.json", source)

    def test_active_second_wave_loader_rejects_low_quality_envelope(self):
        import json
        import tempfile
        from pathlib import Path

        from themeflow.second_wave.decision import load_active_second_wave_params

        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp)
            active = registry / "strategies" / "second_wave" / "active.json"
            active.parent.mkdir(parents=True)
            active.write_text(
                json.dumps(
                    {
                        "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                        "source_run_id": "second_wave_20260702_080713",
                        "backtest_metrics": {
                            "resurrection_precision": 1.0,
                            "resurrection_recall": 0.075117,
                            "sample_count": 243,
                            "selected_count": 16,
                        },
                        "risk_flags": [],
                        "applied_by": "lisol",
                        "applied_at": "2026-07-02T09:44:18+00:00",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            params, source = load_active_second_wave_params(registry)

            self.assertEqual({}, params)
            self.assertEqual("legacy_lifecycle", source)

    def test_active_second_wave_quality_prefers_backtest_metrics_over_trade_display_count(self):
        from themeflow.second_wave.decision import active_second_wave_profile_quality_flags

        flags = active_second_wave_profile_quality_flags({
            "metrics": {
                "resurrection_recall": 0.2,
                "sample_count": 120,
                "trade_count": 12,
            },
            "trade_count": 2,
            "selected_count": 2,
        })

        self.assertEqual([], flags)

    def test_second_wave_profile_can_reject_on_breadth_threshold(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"], "scores": [{"rs": 0.08}]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
            self.ev("e7", "t1", "event_reaction", "event reaction confirmed", {"avg_abnormal_return": 0.08}, ThemeState.RESURRECTION),
            self.ev("e8", "t1", "breadth", "breadth confirmed", {"breadth": 0.62}, ThemeState.RESURRECTION),
        ]
        engine = LifecycleEngine(
            second_wave_params={
                "min_event_breadth": 0.7,
                "second_wave_score_threshold": 0.35,
            },
            second_wave_profile_source="test_active",
        )

        decision = engine.evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})

        self.assertEqual(decision.to_state, ThemeState.DORMANT)
        self.assertIn("min_event_breadth", engine.second_wave_decisions["t1"].reject_reasons)
        self.assertEqual("dormant_candidate", engine.second_wave_decisions["t1"].classification)

    def test_second_wave_decision_outputs_hard_blockers_risks_and_priority_hint(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"], "scores": [{"rs": 0.08}]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67, "sample_size": 1}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
            self.ev("e7", "t1", "event_reaction", "event reaction confirmed", {"avg_abnormal_return": 0.08, "max_pre_runup": 0.24}, ThemeState.RESURRECTION),
            self.ev("e8", "t1", "breadth", "breadth confirmed", {"breadth": 0.62}, ThemeState.RESURRECTION),
            self.ev("e9", "t1", "crowding", "crowding elevated", {"crowding": 0.72}, ThemeState.RESURRECTION),
        ]
        engine = LifecycleEngine(
            second_wave_params={
                "pre_runup_max": 0.35,
                "thin_history_sample_min": 3,
                "second_wave_score_threshold": 0.35,
            },
            second_wave_profile_source="test_active",
        )

        engine.evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"], "blocked_themes": ["MLCC涨价"]})
        decision = engine.second_wave_decisions["t1"]
        payload = decision.to_dict()

        self.assertFalse(decision.passed)
        self.assertIn("blocked_by_attention", decision.hard_blockers)
        self.assertNotIn("blocked_by_attention", decision.reject_reasons)
        self.assertIn("pre_runup_high", decision.risk_flags)
        self.assertIn("crowding_high", decision.risk_flags)
        self.assertIn("thin_history", decision.risk_flags)
        self.assertIn(decision.priority_hint, {"P1", "P2", "P4", "WATCH"})
        self.assertEqual(decision.hard_blockers, payload["hard_blockers"])
        self.assertEqual(decision.risk_flags, payload["risk_flags"])
        self.assertEqual(decision.priority_hint, payload["priority_hint"])

    def test_attention_block_mode_penalty_does_not_hard_block_resurrection(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"], "scores": [{"rs": 0.08}]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67, "sample_size": 5}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
            self.ev("e7", "t1", "event_reaction", "event reaction confirmed", {"avg_abnormal_return": 0.08}, ThemeState.RESURRECTION),
            self.ev("e8", "t1", "breadth", "breadth confirmed", {"breadth": 0.62}, ThemeState.RESURRECTION),
        ]
        engine = LifecycleEngine(
            second_wave_params={
                "attention_block_mode": "penalty",
                "blocked_penalty": 0.10,
                "second_wave_score_threshold": 0.35,
            },
            second_wave_profile_source="test_active",
        )

        transition = engine.evaluate(
            theme,
            evidence,
            market_attention={"released_themes": ["MLCC涨价"], "blocked_themes": ["MLCC涨价"]},
        )
        decision = engine.second_wave_decisions["t1"]

        self.assertEqual(ThemeState.RESURRECTION, transition.to_state)
        self.assertTrue(decision.passed)
        self.assertNotIn("blocked_by_attention", decision.hard_blockers)
        self.assertNotIn("blocked_by_attention", decision.reject_reasons)
        self.assertIn("blocked_by_attention", decision.risk_flags)
        self.assertLess(decision.score, 0.728)

    def test_second_wave_profile_does_not_reject_missing_optional_attention_rank_fields(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("e1", "t1", "history", "first wave worked", {"first_wave_return": 0.25}, ThemeState.RESURRECTION),
            self.ev("e2", "t1", "news", "pricing catalyst returned", {"count": 1}, ThemeState.RESURRECTION),
            self.ev("e3", "t1", "leader", "leader returned", {"leaders": ["000001"], "scores": [{"rs": 0.08}]}, ThemeState.RESURRECTION),
            self.ev("e4", "t1", "competition", "blocker fading", {"released": True}, ThemeState.RESURRECTION),
            self.ev("e5", "t1", "effectiveness", "historical drivers worked", {"effective_score": 0.78, "historical_hit_rate": 0.67}, ThemeState.RESURRECTION),
            self.ev("e6", "t1", "chip_cooling", "chips cooled", {"chip_cooling_score": 0.7}, ThemeState.RESURRECTION),
            self.ev("e7", "t1", "event_reaction", "event reaction confirmed", {"avg_abnormal_return": 0.08}, ThemeState.RESURRECTION),
            self.ev("e8", "t1", "breadth", "breadth confirmed", {"breadth": 0.62}, ThemeState.RESURRECTION),
        ]
        engine = LifecycleEngine(
            second_wave_params={
                "theme_rank_max": 12,
                "capital_share_min": 0.03,
                "second_wave_score_threshold": 0.35,
            },
            second_wave_profile_source="test_active",
        )

        decision = engine.evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})

        self.assertEqual(decision.to_state, ThemeState.RESURRECTION)
        self.assertNotIn("theme_rank_max", engine.second_wave_decisions["t1"].reject_reasons)
        self.assertNotIn("capital_share_min", engine.second_wave_decisions["t1"].reject_reasons)

    def test_attention_router_marks_concentrated_leader_and_blocked_theme(self):
        snapshot = MarketAttentionRouter().build_snapshot([
            {"theme_id": "ai", "name": "光模块", "turnover": 100.0, "limit_ups": 8, "leaders": 3},
            {"theme_id": "mlcc", "name": "MLCC涨价", "turnover": 10.0, "limit_ups": 0, "leaders": 0},
        ])
        self.assertEqual(snapshot.market_attention_state, "concentrated")
        self.assertEqual(snapshot.leading_themes, ["光模块"])
        self.assertIn("MLCC涨价", snapshot.blocked_themes)

    def test_attention_router_does_not_block_small_theme_with_positive_attention_trend(self):
        snapshot = MarketAttentionRouter().build_snapshot([
            {"theme_id": "ai", "name": "光模块", "turnover": 100.0, "limit_ups": 8, "leaders": 3},
            {
                "theme_id": "mlcc",
                "name": "MLCC涨价",
                "turnover": 10.0,
                "limit_ups": 0,
                "leaders": 0,
                "capital_share_trend_5d": 0.08,
            },
        ])

        self.assertEqual(snapshot.market_attention_state, "concentrated")
        self.assertEqual(snapshot.leading_themes, ["光模块"])
        self.assertNotIn("MLCC涨价", snapshot.blocked_themes)

    def test_main_wave_to_crowded_on_crowding_evidence(self):
        theme = Theme(theme_id="t1", name="黄金概念", state=ThemeState.MAIN_WAVE)
        evidence = [self.ev("e1", "t1", "crowding", "turnover too concentrated", {"crowding": 0.9}, ThemeState.CROWDED)]
        decision = LifecycleEngine().evaluate(theme, evidence)
        self.assertEqual(decision.to_state, ThemeState.CROWDED)

    def test_divergence_to_fading_on_leader_breakdown(self):
        theme = Theme(theme_id="t1", name="黄金概念", state=ThemeState.DIVERGENCE)
        evidence = [self.ev("e1", "t1", "leader_breakdown", "leaders lost structure", {"breakdown": True}, ThemeState.FADING)]
        decision = LifecycleEngine().evaluate(theme, evidence)
        self.assertEqual(decision.to_state, ThemeState.FADING)

    def test_dormant_to_fake_rebound_on_news_without_funds(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=90)
        evidence = [
            self.ev("e1", "t1", "news", "old logic mentioned again", {"count": 2}, ThemeState.FAKE_REBOUND),
            self.ev("e2", "t1", "weak_price", "leader and breadth failed", {"rs": -0.03}, ThemeState.FAKE_REBOUND),
        ]
        engine = LifecycleEngine()
        decision = engine.evaluate(theme, evidence, market_attention={"released_themes": ["MLCC涨价"]})

        self.assertEqual(decision.to_state, ThemeState.FAKE_REBOUND)
        self.assertEqual("fake_rebound", engine.second_wave_decisions["t1"].classification)
        self.assertIn("weak_feedback", engine.second_wave_decisions["t1"].reject_reasons)

    def test_dormant_without_catalyst_is_classified_as_continued_dormant(self):
        theme = Theme(theme_id="t1", name="MLCC涨价", state=ThemeState.DORMANT, dormancy_days=90)
        engine = LifecycleEngine()

        decision = engine.evaluate(theme, [], market_attention={"released_themes": []})

        self.assertEqual(decision.to_state, ThemeState.DORMANT)
        self.assertEqual("dormant", engine.second_wave_decisions["t1"].classification)
        self.assertIn("missing_news", engine.second_wave_decisions["t1"].reject_reasons)

    def test_ignition_transitions_to_main_wave_divergence_or_fading(self):
        engine = LifecycleEngine()
        t_main = Theme(theme_id="t1", name="光刻机", state=ThemeState.IGNITION)
        d_main = engine.evaluate(
            t_main,
            [self.ev("e1", "t1", "main_wave_continuation", "continuation", {"best_rs": 0.08}, ThemeState.MAIN_WAVE)],
        )
        self.assertEqual(d_main.to_state, ThemeState.MAIN_WAVE)
        self.assertEqual(d_main.trigger_type, "main_wave_confirmed")

        t_div = Theme(theme_id="t2", name="光刻机", state=ThemeState.IGNITION)
        d_div = engine.evaluate(
            t_div,
            [self.ev("e2", "t2", "divergence", "diverging", {"raw_breadth": 0.1}, ThemeState.DIVERGENCE)],
        )
        self.assertEqual(d_div.to_state, ThemeState.DIVERGENCE)

        t_fade = Theme(theme_id="t3", name="光刻机", state=ThemeState.IGNITION)
        d_fade = engine.evaluate(
            t_fade,
            [self.ev("e3", "t3", "leader_breakdown", "failed", {"best_rs": -0.04}, ThemeState.FADING)],
        )
        self.assertEqual(d_fade.to_state, ThemeState.FADING)

        t_cool = Theme(theme_id="t4", name="光刻机", state=ThemeState.FADING)
        d_cool = engine.evaluate(
            t_cool,
            [self.ev("e4", "t4", "cooling", "cooled", {"breadth": 0.05}, ThemeState.DORMANT)],
        )
        self.assertEqual(d_cool.to_state, ThemeState.DORMANT)
        self.assertEqual(d_cool.trigger_type, "cooled_to_dormant")


if __name__ == "__main__":
    unittest.main()
