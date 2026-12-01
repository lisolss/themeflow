import json
import tempfile
import unittest
from pathlib import Path

from themeflow.control.mode import resolve_control_mode
from themeflow.gui.service import GuiSystemStatusService


class ControlModeTests(unittest.TestCase):
    def test_default_control_mode_is_full_auto_even_with_legacy_review_list(self):
        config = {"evaluation": {"human_decision_required_for": ["P0", "P1"]}}

        mode = resolve_control_mode(config)

        self.assertEqual(mode["signal_execution"], "full_auto")
        self.assertFalse(mode["human_review_default"])
        self.assertEqual(mode["review_required_for"], [])

    def test_manual_gate_mode_requires_review_for_configured_priorities(self):
        config = {"control_mode": {"signal_execution": "manual_gate", "review_required_for": ["P0", "P1"]}}

        mode = resolve_control_mode(config)

        self.assertEqual(mode["signal_execution"], "manual_gate")
        self.assertTrue(mode["human_review_default"])
        self.assertEqual(mode["review_required_for"], ["P0", "P1"])

    def test_system_status_exposes_control_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "configs" / "themeflow.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"reports_root": str(root / "reports")}), encoding="utf-8")

            status = GuiSystemStatusService(root, config_path).status()

            self.assertEqual(status["control_mode"]["signal_execution"], "full_auto")
            self.assertEqual(status["control_mode"]["parameter_apply"], "review_required")


if __name__ == "__main__":
    unittest.main()
