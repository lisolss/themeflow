import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.market.quote_pool import build_quote_code_plan


class QuotePoolTests(unittest.TestCase):
    def test_quote_codes_prioritize_persisted_active_pools_then_summary_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_root = root / "state"
            market_root = root / "market"
            state_root.mkdir()
            (market_root / "classified").mkdir(parents=True)
            (market_root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600002,concept\n被动元件,600003,industry\n",
                encoding="utf-8",
            )
            (state_root / "themes_current.json").write_text(
                json.dumps(
                    {
                        "theme_robot": {
                            "theme_id": "theme_robot",
                            "name": "人形机器人",
                            "state": "ignition",
                            "leader_pool": ["300001"],
                            "core_pool": ["300002", "300001"],
                            "watch_pool": ["300003"],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            summary_path = root / "summary.json"
            summary_path.write_text(
                json.dumps(
                    {
                        "themes": [
                            {
                                "theme_id": "theme_mlcc",
                                "name": "MLCC",
                                "leader_pool": ["600001"],
                                "concepts": ["MLCC"],
                                "industries": ["被动元件"],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            plan = build_quote_code_plan(
                state_root=state_root,
                input_summary=summary_path,
                market_root=market_root,
                max_codes=10,
            )

            self.assertEqual(plan["codes"], ["300001", "300002", "300003", "600001", "600002", "600003"])
            self.assertEqual(plan["codes_count"], 6)
            self.assertGreaterEqual(plan["source_counts"]["state.leader_pool"], 1)
            self.assertGreaterEqual(plan["source_counts"]["summary.concepts"], 1)

    def test_quote_code_plan_respects_max_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary_path = root / "summary.json"
            summary_path.write_text(
                json.dumps(
                    {"themes": [{"theme_id": "theme_x", "name": "X", "leader_pool": ["600001", "600002", "600003"]}]},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            plan = build_quote_code_plan(input_summary=summary_path, max_codes=2)

            self.assertEqual(plan["codes"], ["600001", "600002"])
            self.assertTrue(plan["truncated"])

    def test_summary_codes_are_ranked_by_storyline_strength_before_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market_root = root / "market"
            (market_root / "classified").mkdir(parents=True)
            (market_root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n低强度,600001,concept\n高强度,600002,concept\n",
                encoding="utf-8",
            )
            summary_path = root / "summary.json"
            summary_path.write_text(
                json.dumps(
                    {
                        "actionable_storylines": [
                            {"storyline_id": "low", "name": "低强度", "events_count": 1, "concepts": ["低强度"]},
                            {"storyline_id": "high", "name": "高强度", "events_count": 20, "concepts": ["高强度"]},
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            plan = build_quote_code_plan(input_summary=summary_path, market_root=market_root, max_codes=1)

            self.assertEqual(plan["codes"], ["600002"])
            self.assertTrue(plan["truncated"])

    def test_zero_max_codes_means_no_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary_path = root / "summary.json"
            summary_path.write_text(
                json.dumps(
                    {"themes": [{"theme_id": "theme_x", "name": "X", "leader_pool": ["600001", "600002", "600003"]}]},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            plan = build_quote_code_plan(input_summary=summary_path, max_codes=0)

            self.assertEqual(plan["codes"], ["600001", "600002", "600003"])
            self.assertFalse(plan["truncated"])

    def test_cli_direct_codes_are_normalized_to_six_digits(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "codes.json"

            code = main(["quote-codes", "--codes", "63,2212", "--output", str(output)])

            plan = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(plan["codes"], ["000063", "002212"])


if __name__ == "__main__":
    unittest.main()
