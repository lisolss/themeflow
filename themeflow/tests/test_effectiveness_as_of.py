import unittest

from themeflow.second_wave.samples import audit_second_wave_data
from themeflow.second_wave.samples import normalize_second_wave_signal


class EffectivenessAsOfTests(unittest.TestCase):
    def test_second_wave_feature_context_excludes_effectiveness_history_on_or_after_trigger(self):
        signal = {
            "signal_id": "sig_mlcc",
            "theme_id": "theme_mlcc",
            "theme_name": "MLCC price up",
            "from_state": "dormant",
            "to_state": "resurrection",
            "triggered_at": "2026-06-01T10:00:00+08:00",
            "leader_pool": ["600001"],
            "ranking_features": {
                "event_reaction": 0.08,
                "breadth": 0.60,
                "chip_cooling": 0.70,
            },
        }
        feature_context = {
            "theme_mlcc": {
                "effectiveness_history_rows": [
                    {
                        "theme_name": "MLCC price up",
                        "event_type": "industry_trend",
                        "sample_date": "2026-05-01",
                        "horizon": "T+5",
                        "excess_return_leader": 0.08,
                        "hit": True,
                    },
                    {
                        "theme_name": "MLCC price up",
                        "event_type": "industry_trend",
                        "sample_date": "2026-06-01",
                        "horizon": "T+5",
                        "excess_return_leader": 0.30,
                        "hit": True,
                    },
                    {
                        "theme_name": "MLCC price up",
                        "event_type": "industry_trend",
                        "sample_date": "2026-06-02",
                        "horizon": "T+5",
                        "excess_return_leader": 0.40,
                        "hit": True,
                    },
                ],
            }
        }

        normalized = normalize_second_wave_signal(signal, feature_context=feature_context)

        self.assertIsNotNone(normalized)
        assert normalized is not None
        self.assertEqual(1, normalized["history_sample_size"])
        self.assertEqual("2026-06-01T10:00:00+08:00", normalized["effectiveness_as_of"])
        self.assertEqual(3, normalized["effectiveness_history_total_count"])
        self.assertEqual(2, normalized["effectiveness_history_excluded_count"])
        self.assertEqual(2, normalized["effectiveness_history_future_or_same_day_count"])
        self.assertEqual("2026-05-01", normalized["effectiveness_history_used_latest_date"])

    def test_second_wave_data_audit_reports_effectiveness_as_of_exclusions(self):
        audit = audit_second_wave_data([
            {
                "signal_id": "sig_mlcc_T3",
                "theme_id": "theme_mlcc",
                "theme_name": "MLCC price up",
                "triggered_at": "2026-06-01T10:00:00+08:00",
                "horizon": "T+3",
                "sample_scope": "resurrection",
                "data_status": "complete",
                "leader_pool": ["600001"],
                "event_reaction": 0.08,
                "second_wave_score": 0.70,
                "effective_score": 0.80,
                "historical_hit_rate": 1.0,
                "effectiveness_history_total_count": 3,
                "effectiveness_history_used_count": 1,
                "effectiveness_history_excluded_count": 2,
                "effectiveness_history_future_or_same_day_count": 2,
                "effectiveness_history_as_of_violations_count": 0,
            }
        ])

        self.assertEqual(3, audit["effectiveness_as_of_audit"]["history_total_count"])
        self.assertEqual(1, audit["effectiveness_as_of_audit"]["history_used_count"])
        self.assertEqual(2, audit["effectiveness_as_of_audit"]["future_or_same_day_excluded_count"])
        self.assertEqual(0, audit["effectiveness_as_of_audit"]["violations_count"])
        self.assertIn("effectiveness_as_of_filtered_future_history", audit["quality_warnings"])


if __name__ == "__main__":
    unittest.main()
