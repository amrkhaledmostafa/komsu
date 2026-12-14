import unittest

import pandas as pd

from komsu import compare
from komsu.errors import InputError


def listings():
    """20 listings in Fatih: 10 cheap private rooms, 10 dear entire homes; 2 more elsewhere."""
    rows = [(i, "Fatih", "Private room", 100 + i) for i in range(10)]
    rows += [(10 + i, "Fatih", "Entire home/apt", 500 + i) for i in range(10)]
    rows += [(20, "Fatih", "Entire home/apt", 74_586), (21, "Şişli", "Private room", 90)]
    df = pd.DataFrame(rows, columns=["id", "district", "room_type", "price"])
    return df.assign(price_suspect=df["price"] > 20_000)


def per_month():
    """August: cheap ones 20 of 31 nights unavailable, dear ones 5. September: both 10."""
    aug = [(i, "2020-08", 31, 20 if i < 10 else 5) for i in range(22)]
    sep = [(i, "2020-09", 30, 10) for i in range(22)]
    return pd.DataFrame(aug + sep, columns=["listing_id", "month", "nights", "unavailable"])


class TestCompare(unittest.TestCase):
    def test_two_halves_of_the_same_size(self):
        r = compare.compare(listings(), per_month(), "Fatih", "2020-08")
        t = r["month_table"].set_index("group")
        self.assertEqual(t["listings"].tolist(), [10, 10])                 # the 74,586 TRY listing is left out
        self.assertAlmostEqual(t.loc["cheaper half", "unavailable_share"], 20 / 31)
        self.assertAlmostEqual(t.loc["pricier half", "unavailable_share"], 5 / 31)
        self.assertTrue(r["sentence"].startswith("In Fatih, in August 2020, the cheaper listings had more unavailable"))
        self.assertIn("48.4 percentage points apart", r["sentence"])

    def test_every_month_for_the_line(self):
        every = compare.compare(listings(), per_month(), "Fatih", "2020-08")["every_month"]
        self.assertEqual(len(every), 4)                                     # 2 months x 2 halves

    def test_same_share_says_so(self):
        r = compare.compare(listings(), per_month(), "Fatih", "2020-09")
        self.assertIn("both halves had about the same share", r["sentence"])

    def test_one_room_type_removes_the_mix(self):
        # the whole gap came from mixing cheap rooms with dear homes: within private rooms it is gone
        r = compare.compare(listings(), per_month(), "Fatih", "2020-08", "Private room")
        self.assertEqual(r["month_table"]["listings"].tolist(), [5, 5])
        self.assertIn("Fatih, private rooms only", r["sentence"])
        self.assertIn("both halves had about the same share", r["sentence"])

    def test_too_few_listings(self):
        with self.assertRaisesRegex(InputError, "too few"):
            compare.compare(listings(), per_month(), "Şişli", "2020-08")

    def test_unknown_month(self):
        with self.assertRaisesRegex(InputError, "No calendar nights"):
            compare.compare(listings(), per_month(), "Fatih", "2021-01")


if __name__ == "__main__":
    unittest.main()
