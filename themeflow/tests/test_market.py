import tempfile
import unittest
from pathlib import Path

from themeflow.market.qeyes_reader import QeyesReader
from themeflow.market.rs import relative_strength
from themeflow.market.sector_map import SectorMap


class MarketTests(unittest.TestCase):
    def test_daily_bars_filters_dirty_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "000001.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-12 15:00,10,11,12,9,100,1000\n"
                "10145-04-23 15:00,10,999,12,9,100,1000\n",
                encoding="utf-8",
            )
            rows = QeyesReader(root).daily_bars("000001")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["date"], "2026-06-12")
            self.assertEqual(rows[0]["close"], 11.0)

    def test_sector_map_reads_big_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            classified = root / "classified"
            classified.mkdir(parents=True)
            (classified / "big_table.csv").write_text(
                "c_name,code,type\nMLCC概念,000001,concept\n元器件,000001,industry\n",
                encoding="utf-8",
            )
            smap = SectorMap.from_market_root(root)
            self.assertEqual(smap.concepts_of("000001"), ["MLCC概念"])
            self.assertEqual(smap.industry_of("000001"), "元器件")
            self.assertEqual(smap.codes_for("MLCC概念"), ["000001"])

    def test_relative_strength_compares_returns(self):
        asset = [{"close": 10.0}, {"close": 12.0}]
        bench = [{"close": 10.0}, {"close": 11.0}]
        self.assertAlmostEqual(relative_strength(asset, bench), 0.10, places=6)


if __name__ == "__main__":
    unittest.main()
