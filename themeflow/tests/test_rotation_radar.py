import unittest

from themeflow.rotation.radar import find_rotation_candidates


class RotationRadarTests(unittest.TestCase):
    def test_flags_low_attention_theme_when_main_fades_and_feedback_broadens(self):
        candidates = find_rotation_candidates(
            [
                {
                    "name": "main_ai",
                    "score": 1000,
                    "leader_return": -0.02,
                    "breadth": 0.28,
                    "breadth_delta": -0.18,
                    "amount_confirmation": 1.0,
                },
                {
                    "name": "defensive_consumption",
                    "score": 180,
                    "leader_rs": 0.06,
                    "breadth": 0.58,
                    "amount_confirmation": 0.62,
                },
            ],
            blocked_themes=["defensive_consumption"],
        )

        self.assertEqual(["defensive_consumption"], [item["name"] for item in candidates])
        self.assertEqual("rotation_watch", candidates[0]["stage"])
        self.assertEqual("main_ai", candidates[0]["main_theme"])
        self.assertTrue(candidates[0]["main_fading"])
        self.assertTrue(candidates[0]["blocked_before"])
        self.assertGreaterEqual(candidates[0]["confidence"], 0.5)

    def test_does_not_flag_rotation_when_main_theme_is_not_fading(self):
        candidates = find_rotation_candidates(
            [
                {
                    "name": "main_ai",
                    "score": 1000,
                    "leader_return": 0.04,
                    "breadth": 0.62,
                    "breadth_delta": 0.05,
                    "amount_confirmation": 1.0,
                },
                {
                    "name": "defensive_consumption",
                    "score": 180,
                    "leader_rs": 0.07,
                    "breadth": 0.61,
                    "amount_confirmation": 0.7,
                },
            ],
            blocked_themes=["defensive_consumption"],
        )

        self.assertEqual([], candidates)

    def test_rejects_single_stock_pulse_without_breadth(self):
        candidates = find_rotation_candidates(
            [
                {
                    "name": "main_ai",
                    "score": 1000,
                    "leader_return": -0.03,
                    "breadth": 0.25,
                    "breadth_delta": -0.16,
                    "amount_confirmation": 1.0,
                },
                {
                    "name": "single_stock_pulse",
                    "score": 170,
                    "leader_rs": 0.11,
                    "breadth": 0.18,
                    "amount_confirmation": 0.9,
                },
            ],
            blocked_themes=["single_stock_pulse"],
        )

        self.assertEqual([], candidates)

    def test_does_not_treat_missing_main_fade_metrics_as_fading(self):
        candidates = find_rotation_candidates(
            [
                {
                    "name": "main_ai",
                    "score": 1000,
                    "amount_confirmation": 1.0,
                },
                {
                    "name": "defensive_consumption",
                    "score": 180,
                    "leader_rs": 0.07,
                    "breadth": 0.61,
                    "amount_confirmation": 0.7,
                },
            ],
            blocked_themes=["defensive_consumption"],
        )

        self.assertEqual([], candidates)


if __name__ == "__main__":
    unittest.main()
