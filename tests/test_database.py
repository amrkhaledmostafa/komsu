import tempfile
import unittest
from unittest import mock
from pathlib import Path

import pandas as pd

from komsu import cleaning, database
from komsu.calendar import clean_chunk, to_parquet
from komsu.errors import DataError
from tests.test_cleaning import raw


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "k.db"
        self.raw = raw()
        self.clean, report = cleaning.clean(self.raw)
        self.counts = database.save(self.db, self.clean, cleaning.report_table(report), self.raw.head(8))

    def tearDown(self):
        self.tmp.cleanup()

    def test_tables_and_counts(self):
        self.assertEqual(self.counts["listings"], 4)
        self.assertEqual(self.counts["hosts"], 3)
        self.assertEqual(self.counts["cleaning_log"], 22)
        t = database.tables(self.db).set_index("table")
        self.assertEqual(t.loc["districts", "rows"], 4)

    def test_hosts_are_grouped(self):
        hosts = database.read(self.db, "SELECT * FROM hosts WHERE host_id = ?", (10,))
        self.assertEqual((hosts.loc[0, "listings"], hosts.loc[0, "entire_homes"]), (2, 1))

    def test_district_price_ignores_suspect_prices(self):
        d = database.read(self.db, "SELECT median_price FROM districts WHERE district = ?", ("Kadıköy",))
        self.assertTrue(pd.isna(d.loc[0, "median_price"]))  # its only price (74,586) is suspect

    def test_values_go_in_as_parameters(self):
        out = database.read(self.db, "SELECT COUNT(*) AS n FROM listings WHERE district = ?", ("x' OR '1'='1",))
        self.assertEqual(out.loc[0, "n"], 0)

    def test_missing_database(self):
        with self.assertRaisesRegex(DataError, "python main.py run"):
            database.read(Path(self.tmp.name) / "none.db", "SELECT 1")

    def test_broken_query_is_a_data_error(self):
        with self.assertRaises(DataError):
            database.read(self.db, "SELECT * FROM no_such_table")


class TestCalendarChunk(unittest.TestCase):
    def test_clean_chunk(self):
        chunk = pd.DataFrame({"listing_id": ["1", "1", "x"], "date": ["2020-06-01", "2020-06-32", "2020-06-01"],
                              "available": ["t", "f", "t"], "price": ["$1,171.00", "$0.00", "$5.00"],
                              "minimum_nights": ["2", "1125", "1"]})
        out = clean_chunk(chunk)
        self.assertEqual(len(out), 1)  # bad date and bad id are dropped
        self.assertEqual((out.iloc[0]["price"], bool(out.iloc[0]["available"])), (1171.0, True))


class TestCalendarFile(unittest.TestCase):
    def test_csv_to_parquet_and_row_check(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst, parts = Path(d) / "c.csv", Path(d) / "c.parquet", Path(d) / "batches"
            src.write_text("listing_id,date,available,price,adjusted_price,minimum_nights,maximum_nights\n"
                           "1,2020-06-01,t,$100.00,$100.00,2,30\n2,2020-06-01,f,\"$1,200.00\",\"$1,200.00\",1,1125\n")
            batches = to_parquet(src, dst, parts)
            self.assertEqual((batches["rows_read"].sum(), batches["rows_kept"].sum()), (2, 2))
            self.assertEqual(pd.read_parquet(dst)["price"].tolist(), [100.0, 1200.0])
            with mock.patch("komsu.calendar.count_rows", return_value=99):  # as if the run stopped early
                with self.assertRaisesRegex(DataError, "not read to the end"):
                    to_parquet(src, Path(d) / "other.parquet", Path(d) / "other_batches")
            self.assertFalse((Path(d) / "other.parquet").exists())


if __name__ == "__main__":
    unittest.main()
