import json
import tempfile
import unittest
from pathlib import Path

from themeflow.ingest.cold_start import cold_start_from_signals
from themeflow.theme.resurrection import build_resurrection_profile
from themeflow.theme.thesis import build_thesis


class ThesisResurrectionTests(unittest.TestCase):
    def test_build_thesis_captures_profit_logic_and_invalid_conditions(self):
        storyline = {
            "storyline_id": "story_mlcc",
            "name": "MLCC涨价",
            "concepts": ["MLCC概念"],
            "industries": ["元器件"],
            "keywords": ["MLCC", "涨价", "订单"],
            "events_count": 3,
        }

        thesis = build_thesis(storyline)

        self.assertEqual(thesis.theme_id, "story_mlcc")
        self.assertIn("价格", thesis.logic_chain)
        self.assertIn("MLCC概念", thesis.beneficiary_chain)
        self.assertTrue(thesis.invalid_conditions)
        self.assertGreaterEqual(thesis.expected_transmission_lag, 1)

    def test_resurrection_profile_detects_long_gap_between_catalysts(self):
        storyline = {
            "storyline_id": "story_mlcc",
            "name": "MLCC涨价",
            "events_count": 2,
            "event_times": ["2026-02-10 10:00:00", "2026-06-01 10:00:00"],
        }

        profile = build_resurrection_profile(storyline, as_of_date="2026-06-15")

        self.assertEqual(profile.theme_id, "story_mlcc")
        self.assertGreaterEqual(profile.dormancy_days, 100)
        self.assertGreater(profile.memory_recognition_score, 0)
        self.assertEqual(profile.previous_wave_start, "2026-02-10")
        self.assertEqual(profile.current_wave_start, "2026-06-01")

    def test_cold_start_storylines_include_thesis_and_resurrection_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            signals = Path(tmp) / "signals"
            signals.mkdir()
            rows = [
                {"id": "a", "date": "2026-02-10 10:00:00", "concepts": ["MLCC概念"], "industries": ["元器件"], "keywords": ["MLCC", "涨价"], "signal_direction": "bullish"},
                {"id": "b", "date": "2026-06-01 10:00:00", "concepts": ["MLCC概念"], "industries": ["元器件"], "keywords": ["MLCC", "提价"], "signal_direction": "bullish"},
            ]
            (signals / "2026-06-01.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

            summary = cold_start_from_signals(signals)
            storyline = summary["storylines"][0]

            self.assertIn("thesis", storyline)
            self.assertIn("resurrection_profile", storyline)
            self.assertGreaterEqual(storyline["resurrection_profile"]["dormancy_days"], 100)


if __name__ == "__main__":
    unittest.main()
