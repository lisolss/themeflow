import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.schemas import Theme, ThemeState
from themeflow.state.store import ThemeStateStore


class StatePersistenceTests(unittest.TestCase):
    def test_cli_evaluate_persists_state_and_prevents_duplicate_ignition_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary = root / "summary.json"
            state_root = root / "state"
            first_out = root / "first.json"
            second_out = root / "second.json"
            summary.write_text(
                json.dumps(
                    {
                        "themes": [
                            {
                                "theme_id": "theme_mlcc",
                                "name": "MLCC",
                                "state": "seedling",
                                "catalyst_count": 3,
                                "leader_pool": ["600001"],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            first_code = main([
                "evaluate",
                "--phase",
                "intraday",
                "--input-summary",
                str(summary),
                "--state-root",
                str(state_root),
                "--output",
                str(first_out),
            ])
            second_code = main([
                "evaluate",
                "--phase",
                "intraday",
                "--input-summary",
                str(summary),
                "--state-root",
                str(state_root),
                "--output",
                str(second_out),
            ])

            first = json.loads(first_out.read_text(encoding="utf-8"))
            second = json.loads(second_out.read_text(encoding="utf-8"))
            current = json.loads((state_root / "themes_current.json").read_text(encoding="utf-8"))
            transitions = (state_root / "state_transitions.jsonl").read_text(encoding="utf-8").splitlines()

            self.assertEqual(first_code, 0)
            self.assertEqual(second_code, 0)
            self.assertEqual(first["signals"][0]["signal_type"], "BUY")
            self.assertEqual(second["signals"], [])
            self.assertEqual(current["theme_mlcc"]["state"], "ignition")
            self.assertEqual(len(transitions), 1)

    def test_state_store_records_pool_changes_only_when_pools_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "state"
            store = ThemeStateStore(state_root)
            theme = Theme(
                theme_id="theme_mlcc",
                name="MLCC",
                state=ThemeState.SEEDLING,
                leader_pool=["600001"],
                core_pool=["600001", "600002"],
                watch_pool=["600003"],
            )

            first = store.record_evaluation([theme], [], [], "intraday")
            second = store.record_evaluation([theme], [], [], "intraday")
            theme.leader_pool = ["600002"]
            theme.core_pool = ["600002"]
            theme.watch_pool = ["600003", "600004"]
            third = store.record_evaluation([theme], [], [], "intraday")

            rows = [
                json.loads(line)
                for line in (state_root / "pool_changes.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(first["pool_changes_count"], 1)
            self.assertEqual(second["pool_changes_count"], 0)
            self.assertEqual(third["pool_changes_count"], 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["changes"]["leader_pool"]["added"], ["600001"])
            self.assertEqual(rows[1]["changes"]["leader_pool"]["removed"], ["600001"])
            self.assertEqual(rows[1]["changes"]["watch_pool"]["added"], ["600004"])

    def test_state_store_compacts_market_attention_lists_in_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "state"
            store = ThemeStateStore(state_root)
            theme = Theme(theme_id="theme_mlcc", name="MLCC", state=ThemeState.SEEDLING)
            attention = {
                "snapshot_id": "att_1",
                "theme_rank": [{"name": f"题材{i}", "turnover": 100 - i} for i in range(50)],
                "theme_capital_distribution": {f"题材{i}": float(100 - i) for i in range(50)},
            }

            store.record_evaluation([theme], [], [], "intraday", market_attention=attention)

            rows = [
                json.loads(line)
                for line in (state_root / "state_snapshots.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(rows), 1)
            ma = rows[0]["market_attention"]
            self.assertEqual(len(ma["theme_rank"]), 30)
            self.assertEqual(ma["theme_rank_total"], 50)
            self.assertEqual(len(ma["theme_capital_distribution"]), 30)
            self.assertEqual(ma["theme_capital_distribution_total"], 50)
            self.assertIn("题材0", ma["theme_capital_distribution"])


if __name__ == "__main__":
    unittest.main()
