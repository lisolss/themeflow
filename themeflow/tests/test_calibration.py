import json
import tempfile
import unittest
from pathlib import Path

from themeflow.calibration.engine import calibrate_parameters
from themeflow.cli import main


class CalibrationTests(unittest.TestCase):
    def test_calibration_tightens_thresholds_after_negative_excess(self):
        outcomes = [
            {"excess_return_leader": -0.04, "excess_return_sector": -0.03, "hit": False},
            {"excess_return_leader": -0.02, "excess_return_sector": -0.01, "hit": False},
        ]
        current = {"min_leader_rs": 0.03, "min_breadth": 0.5}

        result = calibrate_parameters(outcomes, current)

        self.assertTrue(result["requires_human_approval"])
        self.assertGreater(result["proposed_parameters"]["min_leader_rs"], 0.03)
        self.assertGreater(result["proposed_parameters"]["min_breadth"], 0.5)
        self.assertIn("low_hit_rate", result["reasons"])

    def test_calibration_keeps_thresholds_when_sample_is_too_small(self):
        result = calibrate_parameters([{"hit": True, "excess_return_leader": 0.1}], {"min_leader_rs": 0.03})

        self.assertEqual(result["action"], "hold")
        self.assertEqual(result["proposed_parameters"]["min_leader_rs"], 0.03)

    def test_calibration_ignores_incomplete_outcomes(self):
        outcomes = [
            {"data_status": "insufficient_future_data", "hit": False, "excess_return_leader": -0.2, "excess_return_sector": -0.2},
            {"data_status": "complete", "hit": True, "excess_return_leader": 0.05, "excess_return_sector": 0.03},
            {"data_status": "complete", "hit": True, "excess_return_leader": 0.06, "excess_return_sector": 0.04},
        ]

        result = calibrate_parameters(outcomes, {"min_leader_rs": 0.03, "min_breadth": 0.5})

        self.assertEqual(result["sample_size"], 2)
        self.assertEqual(result["skipped_incomplete"], 1)
        self.assertNotEqual(result["action"], "tighten")

    def test_cli_calibrate_writes_recommendation(self):
        with tempfile.TemporaryDirectory() as tmp:
            outcomes = Path(tmp) / "outcomes.jsonl"
            params = Path(tmp) / "params.json"
            output = Path(tmp) / "calibration.json"
            outcomes.write_text(
                json.dumps({"hit": False, "excess_return_leader": -0.02, "excess_return_sector": -0.01}) + "\n"
                + json.dumps({"hit": False, "excess_return_leader": -0.03, "excess_return_sector": -0.02}) + "\n",
                encoding="utf-8",
            )
            params.write_text(json.dumps({"min_leader_rs": 0.03, "min_breadth": 0.5}), encoding="utf-8")

            code = main(["calibrate", "--outcomes", str(outcomes), "--params", str(params), "--output", str(output)])

            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(payload["requires_human_approval"])
            self.assertEqual(payload["sample_size"], 2)


if __name__ == "__main__":
    unittest.main()
