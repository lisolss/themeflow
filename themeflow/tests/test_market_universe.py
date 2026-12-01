import tempfile
import unittest
from pathlib import Path

from themeflow.market.universe import MarketUniverse


class MarketUniverseTests(unittest.TestCase):
    def test_reads_stock_list_and_sector_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            classified = root / "classified"
            classified.mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,code,volunit,decimal_point,name,pre_close,sse,value\n"
                "000001,sz,000001,100,2,平安银行,1,sz,\n"
                "300001,sz,300001,100,2,特锐德,1,sz,\n"
                "510300,sh,510300,100,3,沪深300ETF,4,sh,\n",
                encoding="utf-8",
            )
            (classified / "big_table.csv").write_text(
                "c_name,code,type\n"
                "银行,000001,industry\n"
                "融资融券,000001,concept\n"
                "新能源车,300001,concept\n",
                encoding="utf-8",
            )

            universe = MarketUniverse.from_market_root(root)

            asset = universe.get("000001")
            self.assertIsNotNone(asset)
            self.assertEqual(asset.name, "平安银行")
            self.assertEqual(asset.exchange, "SZSE")
            self.assertEqual(asset.asset_type, "stock")
            self.assertEqual(asset.industry, "银行")
            self.assertEqual(asset.concepts, ["融资融券"])
            self.assertIn("main_board", asset.style_tags)
            self.assertEqual(universe.get("510300").asset_type, "etf")

    def test_builds_fallback_assets_from_big_table_without_stock_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            classified = root / "classified"
            classified.mkdir(parents=True)
            (classified / "big_table.csv").write_text(
                "c_name,code,type\n"
                "半导体,688001,industry\n"
                "国产芯片,688001,concept\n",
                encoding="utf-8",
            )

            universe = MarketUniverse.from_market_root(root)

            asset = universe.get("688001")
            self.assertIsNotNone(asset)
            self.assertEqual(asset.code, "688001")
            self.assertEqual(asset.name, "688001")
            self.assertEqual(asset.exchange, "SSE")
            self.assertEqual(asset.industry, "半导体")
            self.assertEqual(asset.concepts, ["国产芯片"])
            self.assertIn("star_market", asset.style_tags)

    def test_infers_style_and_risk_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            root.mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,code,volunit,decimal_point,name,pre_close,sse,value\n"
                "300777,sz,300777,100,2,创业测试,1,sz,\n"
                "688001,sh,688001,100,2,科创测试,1,sh,\n"
                "000001,sz,000001,100,2,ST银行,1,sz,\n"
                "200001,sz,200001,100,2,深B测试,1,sz,\n",
                encoding="utf-8",
            )

            universe = MarketUniverse.from_market_root(root)

            self.assertIn("chinext", universe.get("300777").style_tags)
            self.assertIn("star_market", universe.get("688001").style_tags)
            self.assertIn("special_treatment", universe.get("000001").risk_flags)
            self.assertEqual(universe.get("200001").asset_type, "b_share")
            self.assertIn("non_a_share", universe.get("200001").risk_flags)


if __name__ == "__main__":
    unittest.main()
