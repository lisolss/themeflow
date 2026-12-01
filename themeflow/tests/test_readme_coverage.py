import unittest
from pathlib import Path


class ReadmeCoverageTests(unittest.TestCase):
    def test_readme_documents_final_system_commands(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        for token in (
            "首次运行",
            "每日运行",
            "盘前",
            "盘中",
            "盘后",
            "human-record",
            "MarketUniverse",
            "audit-all",
            "cold-start-all",
            "doctor",
            "calibrate",
            "replay-outcomes",
            "signals.jsonl",
            "cold_start\\all_summary.json",
            "cold_start\\all_summary_deduped.json",
            "scripts\\pre_market.ps1",
            "GUI 操作台",
            "scripts\\gui.ps1",
            "themeflow.cli gui",
            "docs\\development_log.md",
            "演进时间线",
            "运行中心",
            "人工复核",
            "系统状态",
            "热门题材雷达",
            "证据分组",
            "证据明细",
            "中文股池",
            "打开",
            "下载",
            "/api/download",
            "最新产物",
            "HumanDecision",
            "human_decisions.jsonl",
        ):
            self.assertIn(token, readme)


if __name__ == "__main__":
    unittest.main()
