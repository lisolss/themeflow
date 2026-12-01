import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.evaluator.summary import themes_and_evidence_from_summary


class EvaluateCliRealTests(unittest.TestCase):
    def test_cli_evaluate_from_theme_summary_emits_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.json"
            out = Path(tmp) / "eval.json"
            summary.write_text(json.dumps({
                "themes": [
                    {"theme_id": "t1", "name": "MLCC涨价", "state": "seedling", "catalyst_count": 3, "leader_pool": ["000001"]}
                ]
            }, ensure_ascii=False), encoding="utf-8")
            code = main(["evaluate", "--phase", "pre_market", "--input-summary", str(summary), "--output", str(out)])
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "evaluated")
            self.assertEqual(payload["signals"][0]["signal_type"], "BUY")
            self.assertEqual(payload["signals"][0]["theme_name"], "MLCC涨价")

    def test_summary_merges_themes_with_same_storyline_before_evaluation(self):
        summary = {
            "themes": [
                {"theme_id": "t1", "storyline_id": "story_robot", "name": "机器人", "state": "seedling", "catalyst_count": 1, "leader_pool": ["300001"], "concepts": ["机器人"]},
                {"theme_id": "t2", "storyline_id": "story_robot", "name": "机器人", "state": "seedling", "catalyst_count": 2, "leader_pool": ["300002"], "concepts": ["人形机器人"]},
            ]
        }

        themes, evidence_by_theme = themes_and_evidence_from_summary(summary)

        self.assertEqual(len(themes), 1)
        self.assertEqual(themes[0].theme_id, "story_robot")
        self.assertEqual(themes[0].leader_pool, ["300001", "300002"])
        news = [item for item in evidence_by_theme["story_robot"] if item.evidence_type == "news"]
        self.assertEqual(news[0].value["count"], 3)

    def test_summary_prefers_actionable_storylines_over_noise_themes(self):
        summary = {
            "actionable_storylines": [
                {
                    "storyline_id": "story_mlcc",
                    "name": "MLCC涨价",
                    "events_count": 4,
                    "concepts": ["MLCC概念"],
                    "industries": ["元器件"],
                    "resurrection_profile": {"dormancy_days": 80},
                }
            ],
            "themes": [
                {"theme_id": "noise1", "name": "macro noise", "state": "seedling", "catalyst_count": 100},
                {"theme_id": "noise2", "name": "other noise", "state": "seedling", "catalyst_count": 100},
            ],
        }

        themes, evidence_by_theme = themes_and_evidence_from_summary(summary)

        self.assertEqual(len(themes), 1)
        self.assertEqual(themes[0].theme_id, "story_mlcc")
        self.assertEqual(themes[0].state.value, "dormant")
        self.assertEqual(themes[0].dormancy_days, 80)
        self.assertIn("story_mlcc", evidence_by_theme)


if __name__ == "__main__":
    unittest.main()
