import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from themeflow.cli import main
from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.schemas import ThemeState


def _write_bar(path: Path, closes: list[float], amounts: list[float]) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, (close, amount) in enumerate(zip(closes, amounts), start=1):
        rows.append(f"2026-07-0{index} 15:00,{close},{close},{close},{close},100,{amount}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class StateEvidenceOrderTests(unittest.TestCase):
    def test_persisted_state_is_applied_before_market_evidence_and_fresh_pools_win(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp) / "market"
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(market / "d" / "000001.csv", [100, 100, 100, 100], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600001.csv", [10, 10, 10, 10], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600002.csv", [20, 20, 20, 20], [1000, 1000, 1000, 1000])
            summary = {"themes": [{"theme_id": "theme_mlcc", "name": "MLCC", "state": "seedling", "catalyst_count": 3, "concepts": ["MLCC"]}]}
            persisted = {
                "theme_mlcc": {
                    "theme_id": "theme_mlcc",
                    "name": "MLCC",
                    "state": "dormant",
                    "dormancy_days": 40,
                    "leader_pool": ["600001"],
                    "core_pool": ["600001"],
                }
            }
            quotes = [
                {"code": "600001", "available": True, "price": 10.0, "last_close": 10.0, "high": 10.0, "low": 10.0, "amount": 1000},
                {"code": "600002", "available": True, "price": 22.0, "last_close": 20.0, "high": 22.0, "low": 20.0, "amount": 5000},
            ]

            themes, evidence = themes_and_evidence_from_summary(
                summary,
                market_root=market,
                benchmark_code="000001",
                intraday_quotes=quotes,
                persisted_state=persisted,
            )

            theme = themes[0]
            self.assertEqual(ThemeState.DORMANT, theme.state)
            self.assertIn("600002", theme.leader_pool)
            self.assertGreater(len(theme.core_pool), 1)
            self.assertTrue(any(item.supports_state is ThemeState.RESURRECTION for item in evidence["theme_mlcc"]))

    def test_cli_restores_state_before_building_market_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market"
            state_root = root / "state"
            (market / "classified").mkdir(parents=True)
            (market / "d").mkdir(parents=True)
            state_root.mkdir(parents=True)
            (market / "classified" / "big_table.csv").write_text(
                "c_name,code,type\nMLCC,600001,concept\nMLCC,600002,concept\n",
                encoding="utf-8",
            )
            _write_bar(market / "d" / "000001.csv", [100, 100, 100, 100], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600001.csv", [10, 10, 10, 10], [1000, 1000, 1000, 1000])
            _write_bar(market / "d" / "600002.csv", [20, 20, 20, 20], [1000, 1000, 1000, 1000])
            summary = root / "summary.json"
            quotes = root / "quotes.json"
            output = root / "output.json"
            summary.write_text(json.dumps({
                "themes": [{
                    "theme_id": "theme_mlcc",
                    "name": "MLCC",
                    "state": "seedling",
                    "catalyst_count": 3,
                    "concepts": ["MLCC"],
                }]
            }, ensure_ascii=False), encoding="utf-8")
            quotes.write_text(json.dumps([
                {"code": "600001", "available": True, "price": 10.0, "last_close": 10.0, "high": 10.0, "low": 10.0, "amount": 1000},
                {"code": "600002", "available": True, "price": 22.0, "last_close": 20.0, "high": 22.0, "low": 20.0, "amount": 5000},
            ]), encoding="utf-8")
            (state_root / "themes_current.json").write_text(json.dumps({
                "theme_mlcc": {
                    "theme_id": "theme_mlcc",
                    "name": "MLCC",
                    "state": "dormant",
                    "dormancy_days": 40,
                    "leader_pool": ["600001"],
                    "core_pool": ["600001"],
                }
            }), encoding="utf-8")

            code = main([
                "evaluate",
                "--phase", "intraday",
                "--input-summary", str(summary),
                "--market-root", str(market),
                "--benchmark-code", "000001",
                "--intraday-quotes-json", str(quotes),
                "--state-root", str(state_root),
                "--output", str(output),
            ])

            payload = json.loads(output.read_text(encoding="utf-8"))
            current = json.loads((state_root / "themes_current.json").read_text(encoding="utf-8"))
            self.assertEqual(0, code)
            self.assertEqual("dormant", payload["transitions"][0]["from_state"])
            self.assertIn("600002", current["theme_mlcc"]["leader_pool"])
            self.assertGreater(len(current["theme_mlcc"]["core_pool"]), 1)

if __name__ == "__main__":
    unittest.main()
