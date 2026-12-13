import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from komsu import calendar

HEADER = "listing_id,date,available,price,adjusted_price,minimum_nights,maximum_nights\n"


def row(listing, day, price="$100.00"):
    return f"{listing},2020-06-{day:02d},t,{price},{price},2,30\n"


class TestBatches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.src, self.dst, self.parts = d / "c.csv", d / "c.parquet", d / "batches"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rows):
        self.src.write_text(HEADER + "".join(rows))

    def test_each_batch_is_saved_and_duplicates_across_batches_are_found(self):
        # batches of 3 rows: (1, day 1) comes back in batch 2, (2, day 5) twice inside batch 2
        self.write([row(1, 1), row(1, 2), row(2, 1), row(1, 1), row(2, 5), row(2, 5), row(3, 1)])
        with mock.patch.object(calendar, "CHUNK", 3):
            log = calendar.to_parquet(self.src, self.dst, self.parts)
        self.assertEqual(log["batch"].tolist(), [1, 2, 3])
        self.assertEqual(log["duplicates_of_earlier_batches"].tolist(), [0, 1, 0])
        self.assertEqual(log["duplicates_in_batch"].tolist(), [0, 1, 0])
        self.assertEqual(len(pd.read_parquet(self.dst)), 5)
        self.assertEqual(len(list(self.parts.glob("batch-*.parquet"))), 3)

    def test_a_stopped_run_goes_on_from_the_last_saved_batch(self):
        self.write([row(1, d) for d in range(1, 8)])
        real = calendar.clean_chunk
        calls = []

        def stop_on_third(chunk):
            calls.append(len(chunk))
            if len(calls) == 3:
                raise KeyboardInterrupt  # the power goes during batch 3
            return real(chunk)

        with mock.patch.object(calendar, "CHUNK", 3):
            with mock.patch.object(calendar, "clean_chunk", stop_on_third), self.assertRaises(KeyboardInterrupt):
                calendar.to_parquet(self.src, self.dst, self.parts)
            self.assertFalse(self.dst.exists())                          # no half calendar
            self.assertEqual(len(calendar.batch_log(self.parts)), 2)      # batches 1 and 2 are kept
            with mock.patch.object(calendar, "clean_chunk", wraps=real) as again:
                log = calendar.to_parquet(self.src, self.dst, self.parts)
        self.assertEqual(again.call_count, 1)                             # only batch 3 is read again
        self.assertEqual(log.attrs["earlier"], 2)
        self.assertEqual(len(pd.read_parquet(self.dst)), 7)

    def test_a_changed_file_starts_again(self):
        self.write([row(1, 1)])
        calendar.to_parquet(self.src, self.dst, self.parts)
        self.write([row(1, 1), row(1, 2)])
        log = calendar.to_parquet(self.src, self.dst, self.parts)
        self.assertEqual(log.attrs["earlier"], 0)
        self.assertEqual(log["rows_read"].sum(), 2)

    def test_reordering_and_batch_size_preserve_cleaned_values(self):
        rows = [row(3, 4), row(2, 2, "$0.00"), row(1, 1), row(3, 4), row(2, 5)]
        results = []
        for index, (size, order) in enumerate(((2, rows), (4, reversed(rows)))):
            self.write(order)
            target = self.dst.with_name(f"variant-{index}.parquet")
            with mock.patch.object(calendar, "CHUNK", size):
                calendar.to_parquet(self.src, target, self.parts.with_name(f"variant-{index}"))
            results.append(pd.read_parquet(target).sort_values(["listing_id","date"]).reset_index(drop=True))
        pd.testing.assert_frame_equal(*results)


if __name__ == "__main__":
    unittest.main()
