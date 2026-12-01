import json
import tempfile
import unittest
from pathlib import Path

from themeflow.ingest.cold_start import cold_start_from_signals
from themeflow.theme.storyline import StorylineClusterer


class ColdStartStorylineTests(unittest.TestCase):
    def test_storyline_ids_are_stable_and_not_python_hash_based(self):
        event = {
            "event_id": "e1",
            "affected_concepts": ["MLCC概念"],
            "affected_industries": ["元器件"],
            "keywords": ["MLCC", "涨价"],
            "direction_hint": "bullish",
        }
        first = StorylineClusterer().cluster([event])[0]
        second = StorylineClusterer().cluster([event])[0]
        self.assertEqual(first.storyline_id, second.storyline_id)
        self.assertRegex(first.storyline_id, r"^story_[0-9a-f]{12}$")

    def test_cold_start_outputs_storyline_layer_and_theme_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals"
            signals.mkdir()
            rows = [
                {
                    "date": "2026-02-10 10:00:00",
                    "source": "test",
                    "id": "mlcc_1",
                    "industries": ["元器件"],
                    "concepts": ["MLCC概念"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "summary_cn": "MLCC 涨价",
                    "keywords": ["MLCC", "涨价"],
                },
                {
                    "date": "2026-06-01 10:00:00",
                    "source": "test",
                    "id": "mlcc_2",
                    "industries": ["元器件"],
                    "concepts": ["MLCC概念"],
                    "signal_type": "industry_trend",
                    "signal_direction": "bullish",
                    "summary_cn": "MLCC 提价逻辑再次被提起",
                    "keywords": ["MLCC", "提价"],
                },
            ]
            (signals / "2026-06-01.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

            summary = cold_start_from_signals(signals)

            self.assertEqual(summary["storylines_count"], 1)
            storyline = summary["storylines"][0]
            self.assertEqual(storyline["events_count"], 2)
            self.assertEqual(storyline["themes_count"], 1)
            self.assertEqual(storyline["concepts"], ["MLCC概念"])
            self.assertEqual(storyline["industries"], ["元器件"])
            self.assertEqual(storyline["event_ids"], ["mlcc_1", "mlcc_2"])
            self.assertEqual(summary["themes"][0]["storyline_id"], storyline["storyline_id"])
            self.assertEqual(summary["themes"][0]["concepts"], ["MLCC概念"])
            self.assertEqual(summary["themes"][0]["industries"], ["元器件"])

    def test_cold_start_outputs_actionable_storylines_separately(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals"
            signals.mkdir()
            rows = [
                {"id": "a", "concepts": ["robotics"], "industries": ["machinery"], "signal_direction": "bullish", "keywords": ["robot", "order"]},
                {"id": "b", "concepts": ["robotics"], "industries": ["machinery"], "signal_direction": "bullish", "keywords": ["robot", "order"]},
                {"id": "c", "signal_direction": "neutral", "keywords": ["washington", "budget", "deficit"]},
            ]
            (signals / "2026-06-01.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

            summary = cold_start_from_signals(signals)

            self.assertEqual(summary["actionable_storylines_count"], 1)
            self.assertEqual(summary["actionable_storylines"][0]["name"], "robotics")
            self.assertTrue(summary["actionable_storylines"][0]["is_actionable"])


if __name__ == "__main__":
    unittest.main()
