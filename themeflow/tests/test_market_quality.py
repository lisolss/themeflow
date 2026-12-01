import tempfile
import unittest
from pathlib import Path

from themeflow.market.quality import MarketDataManifest


class MarketQualityTests(unittest.TestCase):
    def test_manifest_marks_stale_and_invalid_daily_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,code,volunit,decimal_point,name,pre_close,sse,value\n"
                "600001,sh,600001,100,2,测试A,1,sh,\n"
                "600002,sh,600002,100,2,测试B,1,sh,\n",
                encoding="utf-8",
            )
            (root / "d" / "600001.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-13 15:00,10,10,10,10,100,1000\n"
                "999999-99-99 15:00,10,11,11,10,100,1000\n",
                encoding="utf-8",
            )
            (root / "d" / "600002.csv").write_text(
                "datetime,open,close,high,low,vol,amount\n"
                "2026-06-13 15:00,10,10,10,10,100,1000\n"
                "2026-06-15 15:00,10,12,12,10,100,1000\n",
                encoding="utf-8",
            )

            manifest = MarketDataManifest.from_market_root(root)

            self.assertEqual(manifest.expected_latest_date, "2026-06-15")
            self.assertTrue(manifest.asset("600001").stale)
            self.assertEqual(manifest.asset("600001").invalid_date_rows, 1)
            self.assertFalse(manifest.is_tradable_for_evidence("600001"))
            self.assertTrue(manifest.is_tradable_for_evidence("600002"))

    def test_manifest_disallows_big_table_only_when_stock_list_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            (root / "d").mkdir(parents=True)
            (root / "classified").mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,code,volunit,decimal_point,name,pre_close,sse,value\n600002,sh,600002,100,2,测试B,1,sh,\n",
                encoding="utf-8",
            )
            (root / "classified" / "big_table.csv").write_text("c_name,code,type\n概念A,600001,concept\n概念A,600002,concept\n", encoding="utf-8")
            for code in ("600001", "600002"):
                (root / "d" / f"{code}.csv").write_text(
                    "datetime,open,close,high,low,vol,amount\n2026-06-15 15:00,10,10,10,10,100,1000\n",
                    encoding="utf-8",
                )

            manifest = MarketDataManifest.from_market_root(root)

            self.assertFalse(manifest.is_tradable_for_evidence("600001"))
            self.assertTrue(manifest.asset("600001").big_table_only)
            self.assertTrue(manifest.is_tradable_for_evidence("600002"))


if __name__ == "__main__":
    unittest.main()
