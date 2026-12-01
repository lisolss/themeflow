import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.effectiveness.engine import DriverEffectivenessEngine
from themeflow.memory.store import ThemeMemoryStore


class ThemeMemoryEffectivenessTests(unittest.TestCase):
    def test_theme_memory_reconstructs_mlcc_wave_blocker_and_resurrection_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ThemeMemoryStore(Path(tmp))
            store.append_catalyst("theme_mlcc", "MLCC涨价", "2026-02-10", {"event_type": "涨价", "summary": "MLCC 日系厂商涨价"})
            store.append_transition("theme_mlcc", "2026-02-12", "seedling", "ignition", {"blocker_theme": ""})
            store.append_outcome("theme_mlcc", "sig_first", "T+5", {"excess_return_leader": 0.18, "hit": True})
            store.append_transition("theme_mlcc", "2026-03-03", "main_wave", "fading", {"blocker_theme": "光模块"})
            store.append_catalyst("theme_mlcc", "MLCC涨价", "2026-06-12", {"event_type": "涨价", "summary": "MLCC 涨价逻辑再起"})

            profile = store.load_profile("theme_mlcc")

            self.assertEqual(profile["theme_name"], "MLCC涨价")
            self.assertEqual(profile["previous_blocker_theme"], "光模块")
            self.assertTrue(profile["has_prior_effective_wave"])
            self.assertEqual(profile["latest_catalyst_at"], "2026-06-12")
            self.assertGreaterEqual(profile["dormancy_days"], 90)

    def test_effectiveness_engine_scores_similar_profitable_drivers_above_prior(self):
        engine = DriverEffectivenessEngine()
        history = [
            {"theme_name": "MLCC涨价", "event_type": "涨价", "concepts": ["MLCC"], "attention_state": "released", "horizon": "T+5", "excess_return_leader": 0.18, "hit": True},
            {"theme_name": "被动元件涨价", "event_type": "涨价", "concepts": ["MLCC"], "attention_state": "released", "horizon": "T+5", "excess_return_leader": 0.10, "hit": True},
            {"theme_name": "MLCC涨价", "event_type": "涨价", "concepts": ["MLCC"], "attention_state": "blocked", "horizon": "T+5", "excess_return_leader": -0.04, "hit": False},
        ]

        result = engine.score_driver(
            {"theme_name": "MLCC涨价", "event_type": "涨价", "concepts": ["MLCC"], "attention_state": "released"},
            history,
        )

        self.assertGreater(result["effective_score"], 0.7)
        self.assertEqual(result["best_horizon"], "T+5")
        self.assertGreaterEqual(result["historical_hit_rate"], 0.66)
        self.assertEqual(result["sample_size"], 3)
        self.assertIn("MLCC涨价", result["similar_past"][0])

    def test_effectiveness_engine_uses_conservative_prior_without_history(self):
        result = DriverEffectivenessEngine().score_driver({"theme_name": "全新题材", "event_type": "技术突破"}, [])

        self.assertEqual(result["sample_size"], 0)
        self.assertLess(result["effective_score"], 0.5)
        self.assertEqual(result["similar_past"], [])


    def test_summary_effectiveness_uses_indexed_candidate_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "effectiveness_history.jsonl"
            rows = [
                {
                    "theme_name": f"unrelated_{index}",
                    "event_type": "policy",
                    "concepts": ["unrelated"],
                    "attention_state": "blocked",
                    "horizon": "T+5",
                    "excess_return_leader": -0.01,
                    "hit": False,
                }
                for index in range(500)
            ]
            rows.extend([
                {
                    "theme_name": "MLCC price up",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "attention_state": "released",
                    "sample_date": "2026-05-01",
                    "horizon": "T+5",
                    "excess_return_leader": 0.16,
                    "hit": True,
                },
                {
                    "theme_name": "passive components",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "attention_state": "released",
                    "sample_date": "2026-05-10",
                    "horizon": "T+3",
                    "excess_return_leader": 0.11,
                    "hit": True,
                },
            ])
            history_path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "MLCC price up",
                        "state": "dormant",
                        "dormancy_days": 90,
                        "catalyst_count": 1,
                        "concepts": ["MLCC"],
                        "keywords": ["price_up"],
                        "attention_state": "released",
                        "event_times": ["2026-06-01T10:00:00+08:00"],
                    }
                ]
            }
            candidate_sizes: list[int] = []

            def fake_score(self, current, history):
                candidate_sizes.append(len(history))
                return {
                    "effective_score": 0.8,
                    "historical_hit_rate": 1.0,
                    "avg_excess_return_leader": 0.135,
                    "best_horizon": "T+5",
                    "sample_size": len(history),
                    "similar_past": [row["theme_name"] for row in history],
                }

            with patch.object(DriverEffectivenessEngine, "score_driver", fake_score):
                _, evidence_by_theme = themes_and_evidence_from_summary(
                    summary,
                    effectiveness_history_path=history_path,
                )

            self.assertEqual([2], candidate_sizes)
            effectiveness = next(item for item in evidence_by_theme["theme_mlcc"] if item.evidence_type == "effectiveness")
            self.assertEqual(2, effectiveness.value["sample_size"])
            self.assertEqual(["MLCC price up", "passive components"], effectiveness.value["similar_past"])

    def test_summary_effectiveness_excludes_history_on_or_after_evaluation_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_path = root / "effectiveness_history.jsonl"
            rows = [
                {
                    "theme_name": "MLCC price up",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "attention_state": "released",
                    "sample_date": "2026-05-01",
                    "horizon": "T+5",
                    "excess_return_leader": 0.08,
                    "hit": True,
                },
                {
                    "theme_name": "MLCC price up",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "attention_state": "released",
                    "sample_date": "2026-06-01",
                    "horizon": "T+5",
                    "excess_return_leader": 0.30,
                    "hit": True,
                },
                {
                    "theme_name": "MLCC price up",
                    "event_type": "price_up",
                    "concepts": ["MLCC"],
                    "attention_state": "released",
                    "sample_date": "2026-06-02",
                    "horizon": "T+5",
                    "excess_return_leader": 0.40,
                    "hit": True,
                },
            ]
            history_path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            summary = {
                "themes": [
                    {
                        "theme_id": "theme_mlcc",
                        "name": "MLCC price up",
                        "state": "dormant",
                        "dormancy_days": 90,
                        "catalyst_count": 1,
                        "concepts": ["MLCC"],
                        "keywords": ["price_up"],
                        "attention_state": "released",
                        "event_times": ["2026-06-01T10:00:00+08:00"],
                    }
                ]
            }
            candidate_dates: list[list[str]] = []

            def fake_score(self, current, history):
                candidate_dates.append([row["sample_date"] for row in history])
                return {
                    "effective_score": 0.8,
                    "historical_hit_rate": 1.0,
                    "avg_excess_return_leader": 0.08,
                    "best_horizon": "T+5",
                    "sample_size": len(history),
                    "similar_past": [row["sample_date"] for row in history],
                }

            with patch.object(DriverEffectivenessEngine, "score_driver", fake_score):
                _, evidence_by_theme = themes_and_evidence_from_summary(
                    summary,
                    effectiveness_history_path=history_path,
                )

            self.assertEqual([["2026-05-01"]], candidate_dates)
            effectiveness = next(item for item in evidence_by_theme["theme_mlcc"] if item.evidence_type == "effectiveness")
            self.assertEqual(1, effectiveness.value["sample_size"])
            self.assertEqual(["2026-05-01"], effectiveness.value["similar_past"])


if __name__ == "__main__":
    unittest.main()
