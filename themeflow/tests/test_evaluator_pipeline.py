import unittest
from datetime import datetime, timezone

from themeflow.evaluator.pipeline import EvaluationPipeline
from themeflow.schemas import Evidence, Theme, ThemeState


class EvaluatorPipelineTests(unittest.TestCase):
    def ev(self, eid, theme_id, etype, state, value=None):
        return Evidence(eid, theme_id, datetime(2026, 6, 15, tzinfo=timezone.utc), etype, etype, value or {}, supports_state=state)

    def test_pipeline_emits_p1_for_ignition_transition(self):
        theme = Theme("t1", "MLCC涨价", state=ThemeState.SEEDLING)
        evidence = [
            self.ev("n", "t1", "news", ThemeState.IGNITION),
            self.ev("l", "t1", "leader", ThemeState.IGNITION),
            self.ev("r", "t1", "relative_strength", ThemeState.IGNITION),
            self.ev("b", "t1", "breadth", ThemeState.IGNITION),
        ]
        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"blocked_themes": []})
        self.assertEqual(len(result.signals), 1)
        self.assertEqual(result.signals[0].priority, "P1")
        self.assertEqual(result.signals[0].signal_type, "BUY")

    def test_pipeline_emits_p0_for_resurrection_transition(self):
        theme = Theme("t1", "MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("h", "t1", "history", ThemeState.RESURRECTION),
            self.ev("n", "t1", "news", ThemeState.RESURRECTION),
            self.ev("l", "t1", "leader", ThemeState.RESURRECTION),
            self.ev("c", "t1", "competition", ThemeState.RESURRECTION),
            self.ev("e", "t1", "effectiveness", ThemeState.RESURRECTION, {"effective_score": 0.8, "historical_hit_rate": 0.67}),
            self.ev("cc", "t1", "chip_cooling", ThemeState.RESURRECTION, {"chip_cooling_score": 0.7}),
            self.ev("er", "t1", "event_reaction", ThemeState.RESURRECTION, {"avg_abnormal_return": 0.10}),
            self.ev("br", "t1", "breadth", ThemeState.RESURRECTION, {"breadth": 0.7}),
        ]
        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"released_themes": ["MLCC涨价"]})
        self.assertEqual(result.signals[0].priority, "P0")
        self.assertEqual(result.signals[0].signal_type, "STRONG_BUY")

    def test_pipeline_uses_second_wave_priority_hint_for_resurrection_signal(self):
        theme = Theme("t1", "MLCC涨价", state=ThemeState.DORMANT, dormancy_days=60)
        evidence = [
            self.ev("h", "t1", "history", ThemeState.RESURRECTION),
            self.ev("n", "t1", "news", ThemeState.RESURRECTION),
            self.ev("l", "t1", "leader", ThemeState.RESURRECTION),
            self.ev("c", "t1", "competition", ThemeState.RESURRECTION),
            self.ev("e", "t1", "effectiveness", ThemeState.RESURRECTION, {"effective_score": 0.66, "historical_hit_rate": 0.55, "sample_size": 5}),
            self.ev("cc", "t1", "chip_cooling", ThemeState.RESURRECTION, {"chip_cooling_score": 0.52}),
            self.ev("er", "t1", "event_reaction", ThemeState.RESURRECTION, {"avg_abnormal_return": 0.01}),
            self.ev("br", "t1", "breadth", ThemeState.RESURRECTION, {"breadth": 0.35}),
        ]

        result = EvaluationPipeline(
            second_wave_params={
                "effective_min": 0.65,
                "historical_hit_min": 0.5,
                "chip_cooling_min": 0.5,
                "min_event_reaction_rs": 0.0,
                "min_event_breadth": 0.0,
                "second_wave_score_threshold": 0.0,
                "require_attention_release": False,
            },
            second_wave_profile_source="test_active",
        ).evaluate([theme], {"t1": evidence}, {"released_themes": ["MLCC涨价"]})

        signal = result.signals[0]
        decision = signal.ranking_features["second_wave_decision"]
        self.assertEqual("P1", decision["priority_hint"])
        self.assertEqual("P1", signal.priority)
        self.assertEqual("BUY", signal.signal_type)

    def test_second_wave_priority_hint_still_respects_ranker_cap(self):
        themes = [
            Theme(f"t{idx}", f"二波题材{idx}", state=ThemeState.DORMANT, dormancy_days=60)
            for idx in range(4)
        ]
        evidence = {
            theme.theme_id: [
                self.ev(f"h_{theme.theme_id}", theme.theme_id, "history", ThemeState.RESURRECTION),
                self.ev(f"n_{theme.theme_id}", theme.theme_id, "news", ThemeState.RESURRECTION),
                self.ev(f"l_{theme.theme_id}", theme.theme_id, "leader", ThemeState.RESURRECTION, {"scores": [{"rs": 0.20}]}),
                self.ev(f"c_{theme.theme_id}", theme.theme_id, "competition", ThemeState.RESURRECTION),
                self.ev(f"e_{theme.theme_id}", theme.theme_id, "effectiveness", ThemeState.RESURRECTION, {"effective_score": 0.9, "historical_hit_rate": 0.75, "sample_size": 5}),
                self.ev(f"cc_{theme.theme_id}", theme.theme_id, "chip_cooling", ThemeState.RESURRECTION, {"chip_cooling_score": 0.9}),
                self.ev(f"er_{theme.theme_id}", theme.theme_id, "event_reaction", ThemeState.RESURRECTION, {"avg_abnormal_return": 0.12}),
                self.ev(f"br_{theme.theme_id}", theme.theme_id, "breadth", ThemeState.RESURRECTION, {"breadth": 0.8}),
            ]
            for theme in themes
        }

        result = EvaluationPipeline().evaluate(themes, evidence, {"released_themes": [theme.name for theme in themes]})

        p0_count = sum(1 for signal in result.signals if signal.priority == "P0")
        self.assertEqual(3, p0_count)
        self.assertTrue(any("demoted_from_P0_by_rank_cap" in signal.decision_notes for signal in result.signals))
        for signal in result.signals:
            self.assertEqual("P0", signal.ranking_features["second_wave_decision"]["priority_hint"])

    def test_pipeline_exposes_second_wave_reject_reason_for_dormant_theme(self):
        theme = Theme("t1", "MLCC涨价", state=ThemeState.DORMANT, dormancy_days=20)
        evidence = [
            self.ev("h", "t1", "history", ThemeState.RESURRECTION),
            self.ev("n", "t1", "news", ThemeState.RESURRECTION),
            self.ev("l", "t1", "leader", ThemeState.RESURRECTION),
            self.ev("c", "t1", "competition", ThemeState.RESURRECTION),
            self.ev("e", "t1", "effectiveness", ThemeState.RESURRECTION, {"effective_score": 0.8, "historical_hit_rate": 0.67}),
            self.ev("cc", "t1", "chip_cooling", ThemeState.RESURRECTION, {"chip_cooling_score": 0.7}),
        ]

        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"released_themes": ["MLCC涨价"]})

        self.assertEqual(result.signals, [])
        self.assertEqual(result.theme_diagnostics[0]["status"], "second_wave_rejected")
        self.assertEqual("dormant_candidate", result.theme_diagnostics[0]["second_wave_decision"]["classification"])
        self.assertIn("dormancy_days_min", result.theme_diagnostics[0]["second_wave_decision"]["reject_reasons"])

    def test_pipeline_deduplicates_same_theme_name_state_and_leaders(self):
        themes = [
            Theme("a", "黄金概念", state=ThemeState.SEEDLING, leader_pool=["600001", "600002"]),
            Theme("b", "黄金概念", state=ThemeState.SEEDLING, leader_pool=["600001", "600002"]),
        ]
        evidence = {
            theme.theme_id: [
                self.ev(f"n_{theme.theme_id}", theme.theme_id, "news", ThemeState.IGNITION),
                self.ev(f"l_{theme.theme_id}", theme.theme_id, "leader", ThemeState.IGNITION),
                self.ev(f"r_{theme.theme_id}", theme.theme_id, "relative_strength", ThemeState.IGNITION),
                self.ev(f"b_{theme.theme_id}", theme.theme_id, "breadth", ThemeState.IGNITION),
            ]
            for theme in themes
        }

        result = EvaluationPipeline().evaluate(themes, evidence, {"blocked_themes": []})

        self.assertEqual(len(result.signals), 1)
        self.assertEqual(result.signal_diagnostics["candidate_signals_count"], 2)
        self.assertEqual(result.signal_diagnostics["deduped_signals_count"], 1)

    def test_pipeline_keeps_same_theme_name_when_subtheme_differs(self):
        themes = [
            Theme("a", "scarce_resources", state=ThemeState.SEEDLING, industries=["copper"], concepts=["scarce_resources"]),
            Theme("b", "scarce_resources", state=ThemeState.SEEDLING, industries=["aluminum"], concepts=["scarce_resources"]),
        ]
        evidence = {
            theme.theme_id: [
                self.ev(f"n_{theme.theme_id}", theme.theme_id, "news", ThemeState.IGNITION),
                self.ev(f"l_{theme.theme_id}", theme.theme_id, "leader", ThemeState.IGNITION),
                self.ev(f"r_{theme.theme_id}", theme.theme_id, "relative_strength", ThemeState.IGNITION),
                self.ev(f"b_{theme.theme_id}", theme.theme_id, "breadth", ThemeState.IGNITION),
            ]
            for theme in themes
        }

        result = EvaluationPipeline().evaluate(themes, evidence, {"blocked_themes": []})

        self.assertEqual(len(result.signals), 2)
        self.assertEqual(result.signal_diagnostics["candidate_signals_count"], 2)
        self.assertEqual(result.signal_diagnostics["deduped_signals_count"], 0)
        self.assertEqual(
            sorted(candidate["subtheme_signature"] for candidate in result.signal_candidates),
            ["industry:aluminum|concept:scarce_resources", "industry:copper|concept:scarce_resources"],
        )
        self.assertEqual(
            sorted(candidate["display_name"] for candidate in result.signal_candidates),
            ["scarce_resources / aluminum", "scarce_resources / copper"],
        )

    def test_pipeline_persists_linked_evidence_details_on_signals_and_candidates(self):
        theme = Theme(
            "rare",
            "稀缺资源",
            state=ThemeState.SEEDLING,
            industries=["小金属"],
            concepts=["稀缺资源"],
            leader_pool=["001257"],
        )
        evidence = [
            self.ev("ev_rare_news", "rare", "news", ThemeState.IGNITION, {"count": 3, "events": [{"title": "钯金日内涨2%"}]}),
            self.ev("ev_rare_leader", "rare", "leader", ThemeState.IGNITION, {"leaders": ["001257"], "scores": [{"code": "001257", "return": 0.18, "benchmark_return": 0.02, "rs": 0.16, "amount": 1200000000}]}),
            self.ev("ev_rare_rs", "rare", "relative_strength", ThemeState.IGNITION, {"best_code": "001257", "best_rs": 0.16}),
            self.ev("ev_rare_breadth", "rare", "breadth", ThemeState.IGNITION, {"breadth": 0.66, "sample_size": 30}),
        ]

        result = EvaluationPipeline().evaluate([theme], {"rare": evidence}, {"blocked_themes": []})
        signal_payload = result.signals[0].to_dict()
        candidate = result.signal_candidates[0]

        self.assertEqual("稀缺资源 / 小金属", candidate["display_name"])
        self.assertEqual("稀缺资源 / 小金属", signal_payload["display_name"])
        self.assertEqual("ev_rare_leader", candidate["evidence_details"][1]["evidence_id"])
        self.assertEqual("001257", candidate["evidence_details"][1]["value"]["scores"][0]["code"])
        self.assertEqual("钯金日内涨2%", signal_payload["evidence_details"][0]["value"]["events"][0]["title"])

    def test_pipeline_deduplicates_same_theme_name_and_same_subtheme_even_when_leaders_differ(self):
        themes = [
            Theme("a", "storage_chip", state=ThemeState.DORMANT, dormancy_days=60, leader_pool=["300001"], industries=["semiconductor"]),
            Theme("b", "storage_chip", state=ThemeState.DORMANT, dormancy_days=60, leader_pool=["300002"], industries=["semiconductor"]),
        ]
        evidence = {
            theme.theme_id: [
                self.ev(f"h_{theme.theme_id}", theme.theme_id, "history", ThemeState.RESURRECTION),
                self.ev(f"n_{theme.theme_id}", theme.theme_id, "news", ThemeState.RESURRECTION),
                self.ev(f"l_{theme.theme_id}", theme.theme_id, "leader", ThemeState.RESURRECTION),
                self.ev(f"c_{theme.theme_id}", theme.theme_id, "competition", ThemeState.RESURRECTION),
                self.ev(f"e_{theme.theme_id}", theme.theme_id, "effectiveness", ThemeState.RESURRECTION, {"effective_score": 0.8, "historical_hit_rate": 0.67}),
                self.ev(f"cc_{theme.theme_id}", theme.theme_id, "chip_cooling", ThemeState.RESURRECTION, {"chip_cooling_score": 0.7}),
            ]
            for theme in themes
        }

        result = EvaluationPipeline().evaluate(themes, evidence, {"released_themes": ["storage_chip"]})

        self.assertEqual(len(result.signals), 1)
        self.assertEqual(result.signal_diagnostics["candidate_signals_count"], 2)
        self.assertEqual(result.signal_diagnostics["deduped_signals_count"], 1)
        self.assertEqual(result.signal_candidates[1]["dedupe_reason"], "same_theme_subtheme_signal_state")

    def test_pipeline_records_missing_evidence_diagnostics_for_unemitted_themes(self):
        theme = Theme("t1", "physical_ai", state=ThemeState.SEEDLING)
        evidence = [
            self.ev("n", "t1", "news", ThemeState.IGNITION),
            self.ev("l", "t1", "leader", ThemeState.IGNITION),
            self.ev("r", "t1", "relative_strength", ThemeState.IGNITION),
        ]

        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"blocked_themes": []})

        self.assertEqual(result.signals, [])
        self.assertEqual(result.theme_diagnostics[0]["status"], "missing_evidence")
        self.assertEqual(result.theme_diagnostics[0]["missing_evidence"], ["breadth"])

    def test_signal_diagnostics_separates_blocked_and_unblocked_missing_evidence(self):
        theme = Theme("t1", "blocked_theme", state=ThemeState.SEEDLING)
        evidence = [self.ev("n", "t1", "news", ThemeState.IGNITION)]

        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"blocked_themes": ["blocked_theme"]})

        self.assertEqual(result.theme_diagnostics[0]["status"], "blocked")
        self.assertEqual(result.signal_diagnostics["missing_evidence_themes_count"], 1)
        self.assertEqual(result.signal_diagnostics["missing_evidence_unblocked_count"], 0)
        self.assertEqual(result.signal_diagnostics["blocked_with_missing_evidence_count"], 1)

    def test_pipeline_emits_watch_filter_for_fake_rebound(self):
        theme = Theme("t1", "MLCC涨价", state=ThemeState.DORMANT, dormancy_days=90)
        evidence = [
            self.ev("n", "t1", "news", ThemeState.FAKE_REBOUND),
            self.ev("w", "t1", "weak_price", ThemeState.FAKE_REBOUND),
        ]

        result = EvaluationPipeline().evaluate([theme], {"t1": evidence}, {"released_themes": ["MLCC涨价"]})

        self.assertEqual(result.signals[0].signal_type, "WATCH")
        self.assertEqual(result.signals[0].priority, "P4")
        self.assertEqual(result.signals[0].to_state, ThemeState.FAKE_REBOUND)


    def test_pipeline_emits_p4_watch_for_rotation_candidate_without_ignition(self):
        theme = Theme("side", "defensive_consumption", state=ThemeState.SEEDLING, leader_pool=["600001"])
        evidence = [
            self.ev("n", "side", "news", ThemeState.IGNITION),
            self.ev("l", "side", "leader", ThemeState.IGNITION, {"scores": [{"rs": 0.06, "amount": 600_000_000}]}),
            self.ev("r", "side", "relative_strength", ThemeState.IGNITION),
            self.ev("b", "side", "breadth", ThemeState.IGNITION, {"breadth": 0.58}),
        ]

        result = EvaluationPipeline().evaluate(
            [theme],
            {"side": evidence},
            {
                "blocked_themes": ["defensive_consumption"],
                "rotation_candidate_details": [
                    {
                        "name": "defensive_consumption",
                        "stage": "rotation_watch",
                        "score": 0.72,
                        "confidence": 0.64,
                        "main_theme": "main_ai",
                        "relative_strength": 0.06,
                        "breadth": 0.58,
                        "amount_confirmation": 0.6,
                        "reason": "main theme is fading while side theme has broad feedback",
                    }
                ],
            },
        )

        self.assertEqual(1, len(result.signals))
        self.assertEqual("WATCH", result.signals[0].signal_type)
        self.assertEqual("P4", result.signals[0].priority)
        self.assertEqual(ThemeState.SEEDLING, result.signals[0].from_state)
        self.assertEqual(ThemeState.SEEDLING, result.signals[0].to_state)
        self.assertIn("rotation_watch", result.signals[0].ranking_features)
        self.assertEqual("rotation_watch", result.theme_diagnostics[0]["status"])


if __name__ == "__main__":
    unittest.main()
