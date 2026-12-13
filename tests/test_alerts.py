import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from komsu import alerts, cleaning, database
from tests.test_cleaning import raw


class TestAlerts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = raw(latitude=["41.03", "41.06", "40.99", "51.50"])  # listing 4 is in London
        cls.clean, _ = cleaning.clean(cls.raw)
        cls.rejected = alerts.rejected(cls.raw, cls.clean)
        cls.found = alerts.notifications(cls.rejected)

    def by_step(self, n):
        return self.rejected[self.rejected["step"] == n]

    def test_each_rejected_value_keeps_its_listing_and_raw_value(self):
        zero = self.by_step(4)
        self.assertEqual(zero["listing_id"].tolist(), [2])
        self.assertEqual(zero["raw_value"].tolist(), ["$0.00"])
        self.assertEqual(sorted(self.by_step(14)["raw_value"]), ["34", "343333"])
        self.assertEqual(self.by_step(20)["listing_id"].tolist(), [2])

    def test_suspect_price_and_long_minimum_stay(self):
        self.assertEqual(self.by_step(5)["listing_id"].tolist(), [3])
        self.assertEqual(self.by_step(12)["raw_value"].tolist(), ["1125"])

    def test_listing_outside_istanbul(self):
        out = self.by_step(22)
        self.assertEqual(out["listing_id"].tolist(), [4])
        self.assertEqual(out["kept_as"].tolist(), ["listing removed"])

    def test_one_alert_per_check(self):
        self.assertEqual(sorted(self.found["step"]), [4, 5, 12, 14, 20, 22])
        self.assertEqual(self.found["rows"].sum(), len(self.rejected))
        msg = self.found.set_index("step").loc[14, "message"]
        self.assertEqual(msg, "Step 14: 2 zipcode values rejected (not an Istanbul postcode, which is 34 and 3 digits).")

    def test_clean_data_gives_no_alerts(self):
        clean, _ = cleaning.clean(raw(price=["$100.00"] * 4, zipcode=["34435"] * 4, beds=["1"] * 4,
                                      minimum_nights=["1"] * 4))
        found = alerts.notifications(alerts.rejected(raw(price=["$100.00"] * 4, zipcode=["34435"] * 4,
                                                         beds=["1"] * 4, minimum_nights=["1"] * 4), clean))
        self.assertTrue(found.empty)

    def test_send_alert_never_stops_the_pipeline(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(alerts.send_alert("hello"))
        self.assertIn("Could not send: hello", out.getvalue())
        with mock.patch("urllib.request.urlopen") as post:
            self.assertTrue(alerts.send_alert("hello"))
        self.assertEqual(post.call_args[0][0].data, b"hello")

    def test_saved_in_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "k.db"
            alerts.save(db, self.rejected, self.found)
            self.assertEqual(len(database.read(db, "SELECT * FROM rejected")), len(self.rejected))
            self.assertEqual(len(database.read(db, "SELECT * FROM alerts")), 6)


if __name__ == "__main__":
    unittest.main()
