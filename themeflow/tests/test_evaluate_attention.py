import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main
from themeflow.evaluator.attention import build_attention_snapshot
from themeflow.evaluator.summary import themes_and_evidence_from_summary
from themeflow.schemas import Evidence, Theme, ThemeState
from datetime import datetime, timezone


def _write_bar(path: Path, closes: list[float], amount: float) -> None:
    rows = ["datetime,open,close,high,low,vol,amount"]
    for index, close in enumerate(closes, start=1):
        rows.append(f"2026-06-{10 + index:02d} 15:00,{close},{close},{close},{close},100,{amount}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


class EvaluateAttentionTests(unittest.TestCase):
    def test_attention_snapshot_is_built_from_market_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text(
                "c_name,code,type\n光模块,300001,concept\nMLCC概念,600001,concept\n",
                encoding="utf-8",
            )
            _write_bar(root / "d" / "000001.csv", [100, 100, 100], 1000)
            _write_bar(root / "d" / "300001.csv", [10, 13, 15], 100000)
            _write_bar(root / "d" / "600001.csv", [10, 10.3, 10.6], 1000)
            summary = {
                "themes": [
                    {"theme_id": "t_optical", "name": "光模块", "state": "seedling", "catalyst_count": 3, "concepts": ["光模块"]},
                    {"theme_id": "t_mlcc", "name": "MLCC涨价", "state": "seedling", "catalyst_count": 3, "concepts": ["MLCC概念"]},
                ]
            }

            themes, evidence_by_theme = themes_and_evidence_from_summary(summary, market_root=root, benchmark_code="000001")
            attention = build_attention_snapshot(themes, evidence_by_theme).to_dict()

            self.assertEqual(attention["market_attention_state"], "concentrated")
            self.assertEqual(attention["leading_themes"], ["光模块"])
            self.assertIn("MLCC涨价", attention["blocked_themes"])

    def test_cli_evaluate_writes_market_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "classified").mkdir(parents=True)
            (root / "d").mkdir(parents=True)
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\n光模块,300001,concept\n", encoding="utf-8")
            _write_bar(root / "d" / "000001.csv", [100, 100, 100], 1000)
            _write_bar(root / "d" / "300001.csv", [10, 12, 13], 100000)
            summary = Path(tmp) / "summary.json"
            output = Path(tmp) / "eval.json"
            summary.write_text(
                json.dumps({"themes": [{"theme_id": "t1", "name": "光模块", "state": "seedling", "catalyst_count": 3, "concepts": ["光模块"]}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--market-root",
                str(root),
                "--output",
                str(output),
            ])
            payload = json.loads(output.read_text(encoding="utf-8"))

            self.assertEqual(payload["market_attention"]["leading_themes"], ["光模块"])

    def test_cli_evaluate_writes_signal_candidate_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.json"
            output = Path(tmp) / "eval.json"
            summary.write_text(
                json.dumps(
                    {
                        "themes": [
                            {
                                "theme_id": "t_copper",
                                "name": "scarce_resources",
                                "state": "seedling",
                                "catalyst_count": 3,
                                "concepts": ["scarce_resources"],
                                "industries": ["copper"],
                            },
                            {
                                "theme_id": "t_aluminum",
                                "name": "scarce_resources",
                                "state": "seedling",
                                "catalyst_count": 3,
                                "concepts": ["scarce_resources"],
                                "industries": ["aluminum"],
                            },
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--output",
                str(output),
            ])
            payload = json.loads(output.read_text(encoding="utf-8"))

            self.assertEqual(payload["signal_diagnostics"]["candidate_signals_count"], 2)
            self.assertEqual(payload["signal_diagnostics"]["deduped_signals_count"], 0)
            self.assertEqual(len(payload["signal_candidates"]), 2)
            self.assertEqual(
                sorted(candidate["subtheme_signature"] for candidate in payload["signal_candidates"]),
                ["industry:aluminum|concept:scarce_resources", "industry:copper|concept:scarce_resources"],
            )
            self.assertEqual(len(payload["theme_diagnostics"]), 2)

    def test_cli_evaluate_resolves_event_titles_into_news_evidence_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "info"
            raw = info / "raw"
            signals_root = info / "signals"
            raw.mkdir(parents=True)
            signals_root.mkdir(parents=True)
            (raw / "2026-05-22.json").write_text(
                json.dumps([
                    {
                        "id": "event_palladium",
                        "date": "2026-05-22 00:07:59",
                        "source": "tg:Financial_Express",
                        "text": "钯金期货日内涨2%，现报1404.50美元/盎司。",
                    }
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            (signals_root / "2026-05-22.json").write_text(
                json.dumps([
                    {
                        "id": "event_palladium",
                        "date": "2026-05-22 00:07:59",
                        "source": "tg:Financial_Express",
                        "summary_cn": "钯金期货日内涨2%，小金属资源股存在间接利好驱动。",
                    }
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            summary = root / "summary.json"
            output = root / "eval.json"
            summary.write_text(
                json.dumps({
                    "actionable_storylines": [
                        {
                            "storyline_id": "story_rare",
                            "name": "稀缺资源",
                            "events_count": 3,
                            "concepts": ["稀缺资源"],
                            "industries": ["小金属"],
                            "event_ids": ["event_palladium"],
                            "event_times": ["2026-05-22 00:07:59"],
                        }
                    ]
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            main([
                "evaluate",
                "--phase",
                "pre_market",
                "--input-summary",
                str(summary),
                "--info-root",
                str(info),
                "--output",
                str(output),
            ])
            payload = json.loads(output.read_text(encoding="utf-8"))

            news_detail = next(item for item in payload["signals"][0]["evidence_details"] if item["evidence_type"] == "news")
            self.assertEqual("event_palladium", news_detail["value"]["events"][0]["event_id"])
            self.assertIn("钯金期货日内涨2%", news_detail["value"]["events"][0]["title"])
            self.assertEqual("稀缺资源 / 小金属", payload["signals"][0]["display_name"])

    def test_attention_aggregates_duplicate_theme_names(self):
        now = datetime.now(timezone.utc)
        themes = [
            Theme("a", "MLCC涨价", leader_pool=["600001"]),
            Theme("b", "MLCC涨价", leader_pool=["600002"]),
            Theme("c", "光模块", leader_pool=["300001"]),
        ]
        evidence_by_theme = {
            "a": [Evidence("ea", "a", now, "leader", "leader", {"scores": [{"amount": 100, "return": 0.04}]}, supports_state=ThemeState.IGNITION)],
            "b": [Evidence("eb", "b", now, "leader", "leader", {"scores": [{"amount": 100, "return": 0.04}]}, supports_state=ThemeState.IGNITION)],
            "c": [Evidence("ec", "c", now, "leader", "leader", {"scores": [{"amount": 10000, "return": 0.2}]}, supports_state=ThemeState.IGNITION)],
        }

        attention = build_attention_snapshot(themes, evidence_by_theme).to_dict()

        self.assertEqual(attention["blocked_themes"].count("MLCC涨价"), 1)


    def test_attention_snapshot_includes_rotation_candidate_details(self):
        now = datetime.now(timezone.utc)
        themes = [
            Theme("main", "main_ai", leader_pool=["300001"]),
            Theme("side", "defensive_consumption", leader_pool=["600001"]),
        ]
        evidence_by_theme = {
            "main": [
                Evidence(
                    "main_leader",
                    "main",
                    now,
                    "leader",
                    "leader fading",
                    {"scores": [{"amount": 4_000_000_000, "return": -0.02, "benchmark_return": 0.0}]},
                    supports_state=ThemeState.CROWDED,
                ),
                Evidence(
                    "main_breadth",
                    "main",
                    now,
                    "breadth_delta",
                    "breadth fading",
                    {"breadth": 0.28, "breadth_delta": -0.18},
                    supports_state=ThemeState.CROWDED,
                ),
            ],
            "side": [
                Evidence(
                    "side_leader",
                    "side",
                    now,
                    "leader",
                    "relative strength",
                    {"scores": [{"amount": 600_000_000, "return": 0.07, "benchmark_return": 0.01, "rs": 0.06}]},
                    supports_state=ThemeState.IGNITION,
                ),
                Evidence(
                    "side_breadth",
                    "side",
                    now,
                    "breadth",
                    "broad feedback",
                    {"breadth": 0.58},
                    supports_state=ThemeState.IGNITION,
                ),
            ],
        }

        attention = build_attention_snapshot(themes, evidence_by_theme).to_dict()

        self.assertIn("defensive_consumption", attention["rotation_candidates"])
        detail = attention["rotation_candidate_details"][0]
        self.assertEqual("defensive_consumption", detail["name"])
        self.assertEqual("rotation_watch", detail["stage"])
        self.assertEqual("main_ai", detail["main_theme"])
        self.assertTrue(detail["blocked_before"])

    def test_attention_snapshot_carries_intraday_metrics_for_radar(self):
        now = datetime.now(timezone.utc)
        themes = [Theme("side", "side_pharma", leader_pool=["300001"])]
        evidence_by_theme = {
            "side": [
                Evidence(
                    "daily_leader",
                    "side",
                    now,
                    "leader",
                    "daily leader",
                    {"scores": [{"amount": 500_000_000, "return": 0.04, "benchmark_return": 0.01, "rs": 0.03}]},
                    supports_state=ThemeState.IGNITION,
                ),
                Evidence(
                    "intraday_capital",
                    "side",
                    now,
                    "intraday_capital",
                    "intraday confirmation",
                    {
                        "breadth": 0.32,
                        "capital_intensity": 0.61,
                        "scores": [
                            {"code": "300001", "change_pct": 0.045, "amount_ratio": 2.4, "capital_score": 0.61},
                            {"code": "300002", "change_pct": 0.015, "amount_ratio": 1.1, "capital_score": 0.21},
                        ],
                        "confirmed_count": 1,
                    },
                    supports_state=ThemeState.IGNITION,
                ),
            ],
        }

        attention = build_attention_snapshot(themes, evidence_by_theme).to_dict()

        rank_row = attention["theme_rank"][0]
        self.assertEqual("side_pharma", rank_row["name"])
        self.assertEqual(
            {
                "available": True,
                "confirmed_breadth": 0.32,
                "capital_intensity": 0.61,
                "leader_change_pct": 0.045,
                "positive_ratio": 1.0,
                "avg_change_pct": 0.03,
                "sample_size": 2,
                "confirmed_count": 1,
                "quote_coverage": 1.0,
            },
            rank_row["intraday_metrics"],
        )

    def test_strong_intraday_theme_can_overtake_stale_high_turnover_leader(self):
        now = datetime.now(timezone.utc)
        themes = [
            Theme("ai", "AIGC", leader_pool=["300001"]),
            Theme("space", "商业航天", leader_pool=["300065", "600118"]),
        ]
        evidence_by_theme = {
            "ai": [Evidence(
                "ai_daily", "ai", now, "leader", "large stale daily turnover",
                {"scores": [{"amount": 4_000_000_000, "return": 0.01, "rs": 0.01}]},
                supports_state=ThemeState.IGNITION,
            )],
            "space": [
                Evidence(
                    "space_daily", "space", now, "leader", "smaller prior turnover",
                    {"scores": [{"amount": 100_000_000, "return": 0.02, "rs": 0.02}]},
                    supports_state=ThemeState.IGNITION,
                ),
                Evidence(
                    "space_intraday", "space", now, "intraday_capital", "sharp live breakout",
                    {
                        "breadth": 0.08,
                        "capital_intensity": 0.82,
                        "scores": [
                            {"code": "300065", "change_pct": 0.199, "capital_score": 0.92},
                            {"code": "600118", "change_pct": 0.10, "capital_score": 0.78},
                        ],
                        "sample_size": 300,
                        "confirmed_count": 23,
                        "positive_count": 273,
                        "positive_ratio": 0.91,
                        "avg_change_pct": 0.052,
                        "quote_coverage": 0.98,
                    },
                    supports_state=ThemeState.IGNITION,
                ),
            ],
        }

        attention = build_attention_snapshot(themes, evidence_by_theme).to_dict()

        self.assertEqual("商业航天", attention["theme_rank"][0]["name"])
        self.assertNotIn("商业航天", attention["blocked_themes"])
        self.assertGreater(attention["theme_rank"][0]["intraday_attention_strength"], 0.7)

if __name__ == "__main__":
    unittest.main()
