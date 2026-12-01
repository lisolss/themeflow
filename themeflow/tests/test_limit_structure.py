import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from themeflow.market.limit_structure import LimitStructureReader, SentimentCycleCalculator


class LimitStructureTests(unittest.TestCase):
    def test_reader_derives_daily_proxy_and_marks_quality(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "000001.csv").write_text(
                "datetime,open,close,high,low,vol,amount,pre_close\n"
                "2026-06-10 15:00,10,11,11,10,100,1000,10\n"
                "2026-06-11 15:00,11,12.1,12.1,11,100,1100,11\n",
                encoding="utf-8",
            )
            (d / "300001.csv").write_text(
                "datetime,open,close,high,low,vol,amount,pre_close\n"
                "2026-06-10 15:00,10,11,11,10,100,1000,10\n"
                "2026-06-11 15:00,11,12,13.2,11,100,1200,11\n",
                encoding="utf-8",
            )

            structure = LimitStructureReader(root, min_valid_codes=1).read_daily_structure("2026-06-11")

            self.assertEqual(structure.date, "2026-06-11")
            self.assertEqual(structure.limit_up_codes, ["000001", "300001"])
            self.assertEqual(structure.sealed_codes, ["000001"])
            self.assertEqual(structure.exploded_codes, ["300001"])
            self.assertEqual(structure.board_height_by_code["000001"], 2)
            self.assertEqual(structure.board_distribution, {1: 1, 2: 1})
            self.assertEqual(structure.limit_up_count, 2)
            self.assertEqual(structure.exploded_count, 1)
            self.assertEqual(structure.tradable_count, 2)
            self.assertEqual(structure.data_quality, "partial")
            self.assertTrue(structure.is_proxy)

    def test_sentiment_calculator_marks_missing_as_insufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            reader = LimitStructureReader(root, min_valid_codes=1)
            missing = reader.read_daily_structure("2026-06-11")

            sentiment = SentimentCycleCalculator(lookback=3).calculate([missing])

            self.assertEqual(missing.data_quality, "missing")
            self.assertEqual(sentiment.data_quality, "insufficient")
            self.assertEqual(sentiment.missing_reason, "no_usable_structures")

    def test_reader_marks_missing_when_only_bad_rows_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "600001.csv").write_text(
                "datetime,open,close,high,low,vol,amount,pre_close\n"
                "not-a-date,10,11,11,10,100,1000,10\n"
                "2026-06-11 15:00,10,11,11,10,100,1000,\n",
                encoding="utf-8",
            )

            structure = LimitStructureReader(root, min_valid_codes=1).read_daily_structure("2026-06-11")

            self.assertEqual(structure.data_quality, "missing")
            self.assertEqual(structure.missing_reason, "missing_date")
            self.assertEqual(structure.limit_up_count, 0)
            self.assertEqual(structure.tradable_count, 0)

    def test_reader_rejects_plausible_but_future_dirty_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "600001.csv").write_text(
                "datetime,open,close,high,low,vol,amount,pre_close\n"
                "2099-06-11 15:00,10,11,11,10,100,1000,10\n",
                encoding="utf-8",
            )

            structure = LimitStructureReader(root, min_valid_codes=1).read_daily_structure("2099-06-11")

            self.assertEqual(structure.data_quality, "missing")
            self.assertEqual(structure.tradable_count, 0)

    def test_read_range_preserves_consecutive_board_height(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "000001.csv").write_text(
                "datetime,open,close,high,low,vol,amount,pre_close\n"
                "2026-06-10 15:00,10,11,11,10,100,1000,10\n"
                "2026-06-11 15:00,11,12.1,12.1,11,100,1100,11\n"
                "2026-06-12 15:00,12.1,13.31,13.31,12,100,1200,12.1\n",
                encoding="utf-8",
            )

            structures = LimitStructureReader(root, min_valid_codes=1).read_range("2026-06-11", "2026-06-12")

            self.assertEqual([row.date for row in structures], ["2026-06-11", "2026-06-12"])
            self.assertEqual(structures[0].board_height_by_code["000001"], 2)
            self.assertEqual(structures[1].board_height_by_code["000001"], 3)

    def test_read_range_reads_each_file_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (d / "000001.csv").write_text("placeholder\n", encoding="utf-8")
            rows = [
                {"date": "2026-06-10", "close": 11.0, "high": 11.0, "low": 10.0, "pre_close": 10.0, "amount": 1000.0},
                {"date": "2026-06-11", "close": 12.1, "high": 12.1, "low": 11.0, "pre_close": 11.0, "amount": 1100.0},
                {"date": "2026-06-12", "close": 13.31, "high": 13.31, "low": 12.0, "pre_close": 12.1, "amount": 1200.0},
            ]

            with patch("themeflow.market.limit_structure._valid_daily_rows", return_value=rows) as read_rows:
                structures = LimitStructureReader(root, min_valid_codes=1).read_range("2026-06-11", "2026-06-12")

            self.assertEqual([row.date for row in structures], ["2026-06-11", "2026-06-12"])
            self.assertEqual(read_rows.call_count, 1)

    def test_reader_ignores_non_stock_assets_when_universe_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,name\n"
                "600001,sh,Test Stock\n"
                "399001,sz,SZ Component Index\n"
                "510300,sh,CSI300 ETF\n"
                "200001,sz,Test B Share\n",
                encoding="utf-8",
            )
            for code in ("600001", "399001", "510300", "200001"):
                (d / f"{code}.csv").write_text(
                    "datetime,open,close,high,low,vol,amount,pre_close\n"
                    "2026-06-11 15:00,10,11,11,10,100,1000,10\n",
                    encoding="utf-8",
                )

            structure = LimitStructureReader(root, min_valid_codes=1).read_daily_structure("2026-06-11")

            self.assertEqual(structure.tradable_count, 1)
            self.assertEqual(structure.limit_up_codes, ["600001"])

    def test_reader_ignores_bar_only_assets_when_stock_list_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "market"
            d = root / "d"
            d.mkdir(parents=True)
            (root / "stock_list_tdx.cvs").write_text(
                "code,sse,name\n600001,sh,Test Stock\n",
                encoding="utf-8",
            )
            for code in ("600001", "600099"):
                (d / f"{code}.csv").write_text(
                    "datetime,open,close,high,low,vol,amount,pre_close\n"
                    "2026-06-11 15:00,10,11,11,10,100,1000,10\n",
                    encoding="utf-8",
                )

            structure = LimitStructureReader(root, min_valid_codes=1).read_daily_structure("2026-06-11")

            self.assertEqual(structure.tradable_count, 1)
            self.assertEqual(structure.limit_up_codes, ["600001"])


if __name__ == "__main__":
    unittest.main()
