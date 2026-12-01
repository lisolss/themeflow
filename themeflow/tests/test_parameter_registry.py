import json
import tempfile
import unittest
from pathlib import Path

from themeflow.calibration.registry import apply_adaptive_profile, apply_parameter_version, apply_strategy_profile, propose_parameter_version
from themeflow.cli import main


class ParameterRegistryTests(unittest.TestCase):
    def test_propose_parameter_version_is_pending_and_does_not_change_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp)
            active = registry / "active.json"
            active.write_text(json.dumps({"min_leader_rs": 0.03}), encoding="utf-8")
            recommendation = {
                "action": "tighten",
                "proposed_parameters": {"min_leader_rs": 0.04},
                "requires_human_approval": True,
                "reasons": ["low_hit_rate"],
            }

            version = propose_parameter_version(registry, recommendation)

            self.assertEqual(version["status"], "pending")
            self.assertTrue((registry / "versions" / f"{version['version_id']}.json").exists())
            self.assertEqual(json.loads(active.read_text(encoding="utf-8"))["min_leader_rs"], 0.03)

    def test_apply_parameter_version_requires_human_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp)
            version = propose_parameter_version(
                registry,
                {"action": "tighten", "proposed_parameters": {"min_leader_rs": 0.04}, "requires_human_approval": True},
            )

            with self.assertRaises(ValueError):
                apply_parameter_version(registry, version["version_id"], {"action": "reject_signal"})

            applied = apply_parameter_version(registry, version["version_id"], {"action": "approve_parameter_change", "operator": "me", "reason": "ok"})
            self.assertEqual(applied["status"], "applied")
            active = json.loads((registry / "active.json").read_text(encoding="utf-8"))
            self.assertEqual(active["min_leader_rs"], 0.04)

    def test_cli_calibrate_can_create_pending_parameter_version_and_apply_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outcomes = root / "outcomes.jsonl"
            params = root / "params.json"
            recommendation = root / "calibration.json"
            registry = root / "registry"
            outcomes.write_text(
                json.dumps({"hit": False, "excess_return_leader": -0.02, "excess_return_sector": -0.01}) + "\n"
                + json.dumps({"hit": False, "excess_return_leader": -0.03, "excess_return_sector": -0.02}) + "\n",
                encoding="utf-8",
            )
            params.write_text(json.dumps({"min_leader_rs": 0.03, "min_breadth": 0.5}), encoding="utf-8")

            main(["calibrate", "--outcomes", str(outcomes), "--params", str(params), "--output", str(recommendation), "--registry-root", str(registry)])
            payload = json.loads(recommendation.read_text(encoding="utf-8"))
            version_id = payload["parameter_version"]["version_id"]

            code = main([
                "apply-parameters",
                "--registry-root",
                str(registry),
                "--version-id",
                version_id,
                "--operator",
                "me",
                "--reason",
                "reviewed",
            ])

            self.assertEqual(code, 0)
            active = json.loads((registry / "active.json").read_text(encoding="utf-8"))
            self.assertGreater(active["min_leader_rs"], 0.03)

    def test_apply_adaptive_profile_creates_applied_version_with_source_backtest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry"
            registry.mkdir()
            (registry / "active.json").write_text(json.dumps({"min_leader_rs": 0.03}), encoding="utf-8")
            recommendation = {
                "run_id": "adaptive_1",
                "profiles": {
                    "best_adaptive": {
                        "params": {"min_leader_rs": 0.04, "min_breadth": 0.6},
                        "adaptive_score": 0.88,
                        "risk_flags": [],
                        "can_apply": True,
                    }
                },
            }

            applied = apply_adaptive_profile(registry, recommendation, "best_adaptive", operator="me", reason="recent adaptive best")

            self.assertEqual(applied["status"], "applied")
            self.assertEqual(applied["source_backtest_run_id"], "adaptive_1")
            self.assertEqual(applied["profile_name"], "best_adaptive")
            self.assertEqual(json.loads((registry / "active.json").read_text(encoding="utf-8"))["min_breadth"], 0.6)
            self.assertEqual(json.loads((registry / "current.json").read_text(encoding="utf-8"))["min_breadth"], 0.6)

    def test_apply_adaptive_profile_rejects_non_applicable_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry"
            registry.mkdir()
            (registry / "active.json").write_text(json.dumps({"min_leader_rs": 0.03}), encoding="utf-8")
            recommendation = {
                "run_id": "adaptive_legacy_only",
                "profiles": {
                    "best_adaptive": {
                        "params": {"min_leader_rs": 0.04, "min_breadth": 0.6},
                        "adaptive_score": 0.67,
                        "risk_flags": ["legacy_only_scoring_samples"],
                        "can_apply": False,
                    }
                },
            }

            with self.assertRaises(ValueError):
                apply_adaptive_profile(registry, recommendation, "best_adaptive", operator="me", reason="should not apply")

            self.assertEqual(json.loads((registry / "active.json").read_text(encoding="utf-8"))["min_leader_rs"], 0.03)
            self.assertFalse((registry / "current.json").exists())

    def test_cli_apply_adaptive_profile_applies_recommendation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry"
            recommendation_path = root / "recommendation.json"
            recommendation_path.write_text(
                json.dumps({
                    "run_id": "adaptive_1",
                    "profiles": {
                        "best_adaptive": {
                            "params": {"min_leader_rs": 0.04},
                            "adaptive_score": 0.8,
                            "risk_flags": [],
                            "can_apply": True,
                        }
                    },
                }),
                encoding="utf-8",
            )

            code = main([
                "apply-adaptive-profile",
                "--recommendation",
                str(recommendation_path),
                "--profile",
                "best_adaptive",
                "--registry-root",
                str(registry),
                "--operator",
                "me",
                "--reason",
                "apply best profile",
            ])

            self.assertEqual(code, 0)
            self.assertEqual(json.loads((registry / "active.json").read_text(encoding="utf-8"))["min_leader_rs"], 0.04)

    def test_apply_strategy_profile_writes_namespaced_active_parameters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = root / "registry"
            recommendation = {
                "run_id": "second_wave_1",
                "strategy": "second_wave",
                "profiles": {
                    "best_second_wave": {
                        "strategy": "second_wave",
                        "params": {"dormancy_days_min": 45, "min_event_reaction_rs": 0.04},
                        "metrics": {
                            "avg_leader_excess": 0.08,
                            "resurrection_recall": 0.2,
                            "sample_count": 120,
                            "trade_count": 12,
                        },
                        "risk_flags": [],
                        "can_apply": True,
                    }
                },
            }

            applied = apply_strategy_profile(
                registry,
                recommendation,
                "best_second_wave",
                strategy="second_wave",
                operator="me",
                reason="validated",
            )

            self.assertEqual("applied", applied["status"])
            self.assertEqual("second_wave", applied["strategy"])
            self.assertEqual("best_second_wave", applied["profile_name"])
            active = json.loads((registry / "strategies" / "second_wave" / "active.json").read_text(encoding="utf-8"))
            current = json.loads((registry / "strategies" / "second_wave" / "current.json").read_text(encoding="utf-8"))
            self.assertEqual(45, active["params"]["dormancy_days_min"])
            self.assertEqual(0.04, current["params"]["min_event_reaction_rs"])
            self.assertEqual("second_wave_1", active["source_run_id"])
            self.assertEqual("me", active["applied_by"])
            self.assertIn("applied_at", active)
            self.assertEqual(0.08, active["backtest_metrics"]["avg_leader_excess"])
            self.assertEqual([], active["risk_flags"])
            self.assertIn("previous_active", active)
            self.assertFalse((registry / "active.json").exists())
            history = [
                json.loads(line)
                for line in (registry / "strategies" / "second_wave" / "history.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(1, len(history))
            self.assertEqual("second_wave", history[0]["strategy"])
            self.assertEqual("best_second_wave", history[0]["profile_name"])

    def test_apply_strategy_profile_rejects_low_quality_second_wave_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "registry"
            recommendation = {
                "run_id": "second_wave_low_quality",
                "strategy": "second_wave",
                "profiles": {
                    "best_second_wave": {
                        "strategy": "second_wave",
                        "params": {"dormancy_days_min": 5, "second_wave_score_threshold": 0.35},
                        "metrics": {
                            "resurrection_precision": 1.0,
                            "resurrection_recall": 0.05,
                            "sample_count": 120,
                            "trade_count": 7,
                        },
                        "risk_flags": [],
                        "can_apply": True,
                    }
                },
            }

            with self.assertRaisesRegex(ValueError, "quality gate"):
                apply_strategy_profile(
                    registry,
                    recommendation,
                    "best_second_wave",
                    strategy="second_wave",
                    operator="me",
                    reason="should not apply",
                )

            self.assertFalse((registry / "strategies" / "second_wave" / "active.json").exists())


if __name__ == "__main__":
    unittest.main()
