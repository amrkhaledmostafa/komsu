from contextlib import closing
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import duckdb

from komsu import inference, release
from komsu.errors import DataError


class ResearchVerificationTests(unittest.TestCase):
    def test_missing_states_can_reverse_a_positive_matched_gap(self):
        result = inference.bounds(100, 10, 20, 45, 50)
        self.assertEqual(result["total"], 130)
        self.assertEqual(result["tie"], -5)
        self.assertAlmostEqual(result["lower"], -15 / 130)
        self.assertAlmostEqual(result["upper"], 15 / 130)
        self.assertIsNone(inference.bounds(0, 0, 0, 0, 0)["lower"])

    def test_holiday_reference_uses_matched_weekdays_and_excludes_selected_holidays(self):
        event = date(2026, 10, 29)
        other = date(2026, 11, 12)
        with closing(duckdb.connect()) as db:
            db.execute("""
                CREATE TABLE matched AS
                SELECT listing_id, stay::DATE AS stay_date, TRUE AS before_available,
                       stay::DATE <> DATE '2026-10-29' AS after_available
                FROM range(12) t(listing_id)
                CROSS JOIN generate_series(DATE '2026-08-01', DATE '2027-01-01', INTERVAL 1 DAY) d(stay)
            """)
            result = inference.holiday_reference(db, event, {event})
            self.assertEqual(result["actual"][1:], (12, 1.0, 0.0, 1.0))
            self.assertEqual(result["extreme"], 0)
            self.assertTrue(result["reference"])
            self.assertIsNone(inference.holiday_reference(
                db, event, {event, other}
            )["actual"])

    def test_fingerprints_and_reference_tolerance(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "input.csv"
            path.write_bytes(b"listing_id\n2\n")
            expected = {str(path): sha256(path.read_bytes()).hexdigest()}
            release._verify_files(expected)
            path.write_bytes(b"listing_id\n3\n")
            with self.assertRaisesRegex(DataError, "fingerprint differs"):
                release._verify_files(expected)
        self.assertEqual(release._check({"rate":[.00100001]}, {"rate":[.001]}), [])
        self.assertTrue(release._check({"rate":[None]}, {"rate":[.001]}))
