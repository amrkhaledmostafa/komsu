import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from komsu import checks, cleaning, database, pipeline
from tests.test_cleaning import raw


class TestChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = raw(bathrooms=["1.5", "2.5", "1.0", "0.5"])
        cls.clean, _ = cleaning.clean(cls.raw)

    def failing(self, clean):
        out = checks.run_checks(self.raw, clean)
        return set(out.loc[~out["passed"], "check"])

    def test_clean_table_passes_every_check(self):
        self.assertEqual(self.failing(self.clean), set())
        self.assertEqual(self.clean.set_index("id").loc[1, "bathrooms"], 1.5)

    def test_a_lost_decimal_is_caught(self):
        broken = self.clean.assign(bathrooms=self.clean["bathrooms"].astype(int))  # 1.5 -> 1
        self.assertEqual(self.failing(broken), {"Decimals are kept (1.5 stays 1.5): bathrooms, latitude, longitude, "
                                                "reviews_per_month", "Decimal columns are still decimal numbers"})

    def test_a_price_of_0_is_caught(self):
        broken = self.clean.assign(price=self.clean["price"].fillna(0))
        self.assertIn("No price of 0 is left", self.failing(broken))


class TestStages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.raw_file, self.db, self.cp, self.parts = d / "raw.csv", d / "k.db", d / "checkpoints", d / "none"
        raw().to_csv(self.raw_file, index=False)

    def tearDown(self):
        self.tmp.cleanup()

    def run_pipeline(self, **kw):
        return pipeline.run(self.raw_file, self.db, folder=self.cp, calendar_parts=self.parts, **kw)

    def test_a_stopped_run_keeps_the_old_database_and_goes_on_from_the_saved_stage(self):
        self.run_pipeline()
        before = database.read(self.db, "SELECT COUNT(*) n FROM run_log")["n"][0]
        (self.cp / "manifest.json").unlink()                     # as if no stage was saved yet
        with mock.patch("komsu.alerts.rejected", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_pipeline()                                   # stops in stage 3, after stage 2 was saved
        self.assertEqual(database.read(self.db, "SELECT COUNT(*) n FROM run_log")["n"][0], before)  # old db intact
        self.assertFalse(self.db.with_name("k.db.part").exists())
        with mock.patch("komsu.cleaning.clean", wraps=cleaning.clean) as clean:
            result = self.run_pipeline()
        clean.assert_not_called()                                 # stage 2 was not done again
        self.assertEqual(result["stats"]["resumed"], "clean")
        self.assertEqual(len(database.read(self.db, "SELECT * FROM run_log")), 2)

    def test_fresh_and_a_changed_file_start_again(self):
        self.run_pipeline()
        self.assertEqual(self.run_pipeline()["stats"]["resumed"], "clean, rejected, checks")
        self.assertEqual(self.run_pipeline(fresh=True)["stats"]["resumed"], "-")
        raw(price=["$100.00"] * 4).to_csv(self.raw_file, index=False)
        self.assertEqual(self.run_pipeline()["stats"]["resumed"], "-")

    def test_run_numbers_and_tables_kept_from_the_old_database(self):
        self.run_pipeline()
        database.save_table(self.db, "calendar_monthly", pd.DataFrame({"month": ["2020-06"], "closed_share": [0.2]}))
        stats = self.run_pipeline()["stats"]
        self.assertEqual((stats["rows_read"], stats["rows_kept"], stats["values_rejected"]), (4, 4, 7))
        self.assertEqual(stats["checks_passed"], stats["checks_total"])
        self.assertEqual(len(database.read(self.db, "SELECT * FROM calendar_monthly")), 1)


if __name__ == "__main__":
    unittest.main()
