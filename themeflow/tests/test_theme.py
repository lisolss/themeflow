import tempfile
import unittest
from pathlib import Path

from themeflow.market.sector_map import SectorMap
from themeflow.schemas import ThemeState
from themeflow.theme.pool_builder import PoolBuilder
from themeflow.theme.repository import ThemeRepository


class ThemeTests(unittest.TestCase):
    def test_repository_creates_and_updates_theme_from_event(self):
        repo = ThemeRepository()
        event = {
            "event_id": "ev1",
            "affected_concepts": ["MLCC概念"],
            "affected_industries": ["元器件"],
            "keywords": ["MLCC", "涨价"],
            "subject": "MLCC 厂商涨价",
        }
        theme = repo.upsert_from_event(event)
        self.assertEqual(theme.state, ThemeState.SEEDLING)
        self.assertIn("MLCC概念", theme.aliases)
        theme2 = repo.upsert_from_event({**event, "event_id": "ev2", "keywords": ["MLCC", "提价"]})
        self.assertEqual(theme.theme_id, theme2.theme_id)
        self.assertEqual(len(repo.list_themes()), 1)

    def test_pool_builder_uses_sector_map_llm_candidates_and_rs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            classified = root / "classified"
            classified.mkdir(parents=True)
            (classified / "big_table.csv").write_text(
                "c_name,code,type\nMLCC概念,000001,concept\nMLCC概念,000002,concept\n元器件,000003,industry\n",
                encoding="utf-8",
            )
            sector_map = SectorMap.from_market_root(root)
            pool = PoolBuilder(sector_map).build(
                theme_name="MLCC涨价",
                concepts=["MLCC概念"],
                industries=["元器件"],
                llm_candidates=["000002", "000004"],
                rs_scores={"000001": 0.3, "000002": 0.2, "000003": -0.1, "000004": 0.4},
            )
            self.assertEqual(pool.core_pool, ["000001", "000002"])
            self.assertIn("000004", pool.watch_pool)
            self.assertEqual(pool.pool_reasons["000004"], ["llm_candidate", "rs_confirmed"])


if __name__ == "__main__":
    unittest.main()
