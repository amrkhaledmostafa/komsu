import unittest

import pandas as pd

from komsu import cleaning
from komsu.errors import DataError


def raw(**changes):
    """Four messy listings with every column the steps need, as text, like the real file."""
    rows = {
        "id": ["1", "2", "3", "4"], "host_id": ["10", "10", "20", "30"],
        "name": ["a", "b", "c", "d"], "host_name": ["Ali", "Ali", "Ece", "Can"],
        "price": ["$1,250.00", "$0.00", "$74,586.00", "$7.00"],
        "cleaning_fee": ["$50.00", None, None, "$0.00"], "security_deposit": [None, None, "$100.00", None],
        "extra_people": ["$0.00", "$10.00", "$0.00", "$0.00"],
        "host_response_rate": ["95%", None, "100%", "50%"], "host_acceptance_rate": ["90%", "80%", None, "70%"],
        "host_is_superhost": ["t", "f", "f", "t"], "instant_bookable": ["f", "t", "t", "f"],
        "host_since": ["2015-09-02", "2015-09-02", "2019-01-01", "not a date"],
        "first_review": ["2019-01-01", None, "2019-02-02", None],
        "last_review": ["2020-01-01", None, "2020-02-02", None],
        "last_scraped": ["2020-05-21", "2020-05-21", "2020-05-20", "2020-05-21"],
        "number_of_reviews": ["10", "0", "3", "0"], "reviews_per_month": ["1.5", None, "0.2", None],
        "review_scores_rating": ["95", None, None, None], "review_scores_value": ["9", None, None, None],
        "maximum_nights": ["1125", "30", "2147483647", "60"], "minimum_nights": ["1", "2", "1125", "3"],
        "neighbourhood_cleansed": ["Beyoglu", "Sisli", "Kadikoy", "Fatih"],
        "city": ["Beyoğlu", "Istanbul", "İstanbul", None], "neighbourhood": [None, None, None, None],
        "zipcode": ["34 435", "34", "343333", None],
        "host_location": ["İstanbul, İstanbul, Turkey", "TR", "London, United Kingdom", None],
        "calendar_updated": ["2 months ago", "today", "a week ago", "never"],
        "property_type": ["Apartment", "Apartment", "Pension (South Korea)", "Apartment"],
        "amenities": ['{TV,Wifi,Kitchen}', '{}', '{"Air conditioning"}', '{Wifi}'],
        "host_listings_count": ["5", "5", "1", "1"], "host_total_listings_count": ["5", "5", "1", "1"],
        "calculated_host_listings_count": ["2", "2", "1", "1"],
        "accommodates": ["2", "4", "2", "1"], "bathrooms": ["1.0", "1.5", "1.0", "1.0"],
        "bedrooms": ["0", "2", "1", "1"], "beds": ["1", "0", "1", "1"],
        "availability_365": ["365", "0", "100", "200"], "number_of_reviews_ltm": ["4", "0", "1", "0"],
        "latitude": ["41.03", "41.06", "40.99", "41.01"], "longitude": ["28.97", "28.99", "29.03", "28.95"],
        "room_type": ["Entire home/apt", "Private room", "Entire home/apt", "Shared room"],
        "thumbnail_url": [None, None, None, None], "experiences_offered": ["none"] * 4,
    }
    rows.update(changes)
    return pd.DataFrame(rows)


class TestSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df, cls.report = cleaning.clean(raw())
        cls.row = cls.df.set_index("id")

    def test_every_step_reports(self):
        self.assertEqual(len(self.report), 22)
        self.assertEqual([s.number for s in self.report], list(range(1, 23)))

    def test_money_and_zero_price(self):
        self.assertEqual(self.row.loc[1, "price"], 1250.0)
        self.assertTrue(pd.isna(self.row.loc[2, "price"]))  # 0 is missing, not free

    def test_suspect_prices_are_flagged_not_deleted(self):
        self.assertEqual(self.row["price_suspect"].tolist(), [False, False, True, True])
        self.assertEqual(len(self.df), 4)

    def test_missing_fee_becomes_zero(self):
        self.assertEqual(self.row.loc[2, "cleaning_fee"], 0.0)

    def test_missing_rate_stays_missing(self):
        self.assertAlmostEqual(self.row.loc[1, "host_response_rate"], 0.95)
        self.assertTrue(pd.isna(self.row.loc[2, "host_response_rate"]))

    def test_booleans_and_bad_date(self):
        self.assertIs(bool(self.row.loc[1, "instant_bookable"]), False)
        self.assertTrue(pd.isna(self.row.loc[4, "host_since"]))

    def test_zero_reviews_zero_per_month_but_no_rating(self):
        self.assertEqual(self.row.loc[2, "reviews_per_month"], 0.0)
        self.assertTrue(pd.isna(self.row.loc[2, "review_scores_rating"]))

    def test_placeholder_nights(self):
        self.assertTrue(self.row[["maximum_nights"]].loc[[1, 3]].isna().all().all())
        self.assertEqual(self.row.loc[2, "maximum_nights"], 30)
        self.assertTrue(pd.isna(self.row.loc[3, "minimum_nights"]))

    def test_turkish_district_names(self):
        self.assertEqual(self.row["district"].tolist(), ["Beyoğlu", "Şişli", "Kadıköy", "Fatih"])

    def test_postcodes(self):
        self.assertEqual(self.row.loc[1, "zipcode"], "34435")
        self.assertTrue(self.row.loc[[2, 3], "zipcode"].isna().all())

    def test_host_location(self):
        self.assertEqual(self.row.loc[1, "host_in_istanbul"], True)
        self.assertTrue(pd.isna(self.row.loc[2, "host_in_istanbul"]))  # 'TR' alone: unknown
        self.assertEqual(self.row.loc[3, "host_in_istanbul"], False)

    def test_calendar_updated_days(self):
        self.assertEqual(self.row["calendar_updated_days"].tolist()[:3], [60, 0, 7])
        self.assertTrue(pd.isna(self.row.loc[4, "calendar_updated_days"]))

    def test_property_type_label_and_rare(self):
        self.assertEqual(self.row.loc[3, "property_type"], "Other")  # 'Pension' is rare after the label is cut

    def test_amenities(self):
        self.assertEqual(self.row["amenities_count"].tolist(), [3, 0, 1, 1])
        self.assertEqual(self.row["has_wifi"].tolist(), [True, False, False, True])

    def test_beds_zero_is_error_bedrooms_zero_is_studio(self):
        self.assertTrue(pd.isna(self.row.loc[2, "beds"]))
        self.assertEqual(self.row.loc[1, "bedrooms"], 0)

    def test_active_and_host_listings(self):
        self.assertEqual(self.row["active"].tolist(), [True, False, True, False])
        self.assertEqual(self.row.loc[1, "host_listings"], 2)

    def test_empty_columns_dropped(self):
        self.assertNotIn("thumbnail_url", self.df.columns)


class TestErrors(unittest.TestCase):
    def test_missing_column(self):
        with self.assertRaisesRegex(DataError, "price"):
            cleaning.clean(raw().drop(columns=["price"]))

    def test_unknown_district(self):
        with self.assertRaisesRegex(DataError, "Atlantis"):
            cleaning.clean(raw(neighbourhood_cleansed=["Beyoglu", "Sisli", "Atlantis", "Fatih"]))

    def test_missing_file(self):
        with self.assertRaises(DataError):
            cleaning.read_raw("no/such/file.csv")

    def test_point_outside_istanbul_is_removed(self):
        df, report = cleaning.clean(raw(latitude=["41.03", "41.06", "39.9", "41.01"]))
        self.assertEqual((len(df), report[-1].rows), (3, 1))


class TestRealData(unittest.TestCase):
    def test_real_file(self):
        df, report = cleaning.clean(cleaning.read_raw())
        rows = {s.title: s.rows for s in report}
        self.assertEqual(len(df), 23485)
        self.assertEqual(rows["Flag unbelievable prices"], 20)
        self.assertEqual(rows["No reviews means 0 reviews a month"], 11952)
        self.assertEqual(df["district"].nunique(), 39)


if __name__ == "__main__":
    unittest.main()
