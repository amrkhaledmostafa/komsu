import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import read_parquet
from komsu import cleaning, database
from tests.test_cleaning import raw


class TestReadParquet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.db, self.parquet = d / "k.db", d / "c.parquet"
        clean, report = cleaning.clean(raw())
        database.save(self.db, clean, cleaning.report_table(report), raw())
        days = pd.date_range("2020-06-01", "2020-07-31")
        cal = pd.DataFrame({"listing_id": [1] * len(days) + [2] * len(days),  # 1 is active, 2 is not
                            "date": list(days) * 2, "available": [True, False] * len(days),
                            "price": 100.0, "minimum_nights": 1.0})
        cal.to_parquet(self.parquet, index=False)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = read_parquet.main(["--db", str(self.db), "--parquet", str(self.parquet), *args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_reads_only_needed_rows_and_columns(self):
        df = read_parquet.load(self.parquet, [1], pd.Timestamp("2020-07-01"), None)
        self.assertEqual(list(df.columns), read_parquet.COLUMNS)
        self.assertEqual(len(df), 31)                      # July, listing 1 only
        self.assertEqual(set(df["listing_id"]), {1})

    def test_monthly_closed_share(self):
        df = read_parquet.load(self.parquet, [1], None, None)
        m = read_parquet.monthly(df).set_index("month")
        self.assertEqual(m.loc["2020-06", "nights"], 30)
        self.assertAlmostEqual(m.loc["2020-06", "closed_share"], 0.5)

    def test_main_saves_table(self):
        code, out, _ = self.run_script("--from", "2020-07-01")
        self.assertEqual(code, 0)
        self.assertIn("Read 31 of 122 rows and 3 of 5 columns", out)
        self.assertEqual(len(database.read(self.db, "SELECT * FROM calendar_monthly")), 1)
        per = database.read(self.db, "SELECT * FROM calendar_listing_month")
        self.assertEqual(per[["listing_id", "month", "nights"]].values.tolist(), [[1, "2020-07", 31]])

    def test_per_listing_counts_unavailable_nights(self):
        df = read_parquet.load(self.parquet, [1], None, None)
        per = read_parquet.per_listing(df).set_index("month")
        self.assertEqual((per.loc["2020-06", "nights"], per.loc["2020-06", "unavailable"]), (30, 15))

    def test_bad_inputs(self):
        self.assertEqual(self.run_script("--from", "1-7-2020")[0], 2)
        code, _, err = self.run_script("--from", "2020-08-01", "--to", "2020-07-01")
        self.assertEqual((code, err.strip()), (1, "Error: --from must be before --to"))
        code, _, err = self.run_script("--from", "2030-01-01")
        self.assertIn("No calendar rows", err)


if __name__ == "__main__":
    unittest.main()
