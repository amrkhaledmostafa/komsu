"""Cleaning steps 1-11: empty columns, duplicates, money, rates, yes/no, dates, and 0-or-missing.

Every step fixes one problem with pandas' vectorized functions (no for loops over rows) and
reports how many values it touched, with one real example before and after.
"""
from __future__ import annotations

import pandas as pd

from .steps import USED, example, step

PRICE_FLOOR, PRICE_LIMIT = 20, 20_000  # TRY per night; outside this a price is not believable

@step(1, "Drop empty and constant columns", "14 columns",
      "Columns like thumbnail_url are 100% empty; experiences_offered is 'none' in every row.",
      "They carry no information but make every table wider and slower.",
      "Drop columns with one value or more than 90% missing (df.nunique, df.isna().mean).")
def drop_useless(df):
    useless = df.columns[(df.nunique(dropna=True) <= 1) | (df.isna().mean() > 0.9)].difference(USED, sort=False)
    return df.drop(columns=useless), len(useless), ", ".join(useless[:3]) + " ...", "dropped"


@step(2, "Check duplicate listings", "id",
      "A scrape can list the same listing twice.",
      "Counting it twice would inflate every district total.",
      "Keep rows where df['id'].duplicated() is False. We checked: this scrape has no duplicates.")
def drop_duplicates(df):
    dup = df["id"].duplicated()
    return df[~dup], int(dup.sum()), "-", "-"


@step(3, "Turn money text into numbers", "price, cleaning_fee, security_deposit, extra_people",
      "Money is text like '$7,458.00'. The '$' is misleading: these are Turkish lira.",
      "Text cannot be summed or compared: '$900' sorts after '$7,458'.",
      "str.replace(r'[$,]', '', regex=True) then pd.to_numeric; we label the unit TRY.")
def money(df):
    cols = ["price", "cleaning_fee", "security_deposit", "extra_people"]
    before = df["price"].copy()
    df[cols] = df[cols].apply(lambda c: pd.to_numeric(c.str.replace(r"[$,]", "", regex=True), errors="coerce"))
    return df, int(df[cols].notna().sum().sum()), *example(before, df["price"], before.notna())


@step(4, "A price of 0 is missing, not free", "price",
      "3 listings cost 0 TRY a night.",
      "A free night is not real; it would pull every average down.",
      "Replace 0 with NaN (Series.mask). The listing stays; only its price is unknown.")
def zero_price(df):
    zero = df["price"] == 0
    before = df["price"].copy()
    df["price"] = df["price"].mask(zero)
    return df, int(zero.sum()), *example(before, df["price"], zero)


@step(5, "Flag unbelievable prices", "price",
      f"17 listings ask more than {PRICE_LIMIT:,} TRY a night (up to 74,586) and 3 ask 7 or 14 TRY.",
      "One such row moves a district's mean price by hundreds of lira.",
      f"Keep the listing but set price_suspect=True (price.between({PRICE_FLOOR}, {PRICE_LIMIT:,}) is False) and leave it out of price charts.")
def suspect_price(df):
    df["price_suspect"] = df["price"].notna() & ~df["price"].between(PRICE_FLOOR, PRICE_LIMIT)
    top = df["price"].idxmax()
    return df, int(df["price_suspect"].sum()), f"{df['price'][top]:,.0f} TRY", "price_suspect=True"


@step(6, "Missing fees mean 'no fee': fill with 0", "cleaning_fee, security_deposit",
      "The fee fields are empty for more than half of the listings.",
      "Left empty, the total cost of a stay cannot be computed.",
      "fillna(0): here 0 is the truth. An empty fee means the guest pays no fee; other hosts typed '$0.00' for the same thing.")
def fees(df):
    empty = df[["cleaning_fee", "security_deposit"]].isna()
    df[["cleaning_fee", "security_deposit"]] = df[["cleaning_fee", "security_deposit"]].fillna(0)
    return df, int(empty.sum().sum()), "NaN", "0.0"


@step(7, "Turn percent text into fractions", "host_response_rate, host_acceptance_rate",
      "Rates are text like '95%'; 10,296 listings have no response rate.",
      "Text percentages cannot be averaged.",
      "str.rstrip('%') / 100. Missing stays missing: a host who never got a message has no rate, not 0%.")
def percent(df):
    cols = ["host_response_rate", "host_acceptance_rate"]
    before = df["host_response_rate"].copy()
    df[cols] = df[cols].apply(lambda c: pd.to_numeric(c.str.rstrip("%"), errors="coerce") / 100)
    return df, int(df[cols].notna().sum().sum()), *example(before, df["host_response_rate"], before.notna())


@step(8, "Turn 't' and 'f' into True and False", "host_is_superhost, instant_bookable, ...",
      "Yes/no columns are the letters 't' and 'f'.",
      "'f' is a non-empty string, so Python treats it as True.",
      "Series.map({'t': True, 'f': False}) on every t/f column.")
def booleans(df):
    cols = [c for c in ["host_is_superhost", "host_has_profile_pic", "host_identity_verified",
                        "is_location_exact", "instant_bookable", "require_guest_profile_picture",
                        "require_guest_phone_verification"] if c in df]
    before = df["instant_bookable"].copy()
    df[cols] = df[cols].apply(lambda c: c.map({"t": True, "f": False}))
    return df, int(df[cols].notna().sum().sum()), *example(before, df["instant_bookable"], before.notna())


@step(9, "Parse dates", "host_since, first_review, last_review, last_scraped",
      "Dates are text.",
      "We cannot compute 'days since the last review' from text.",
      "pd.to_datetime(format='%Y-%m-%d', errors='coerce'): a broken date becomes NaT, it does not crash.")
def dates(df):
    cols = ["host_since", "first_review", "last_review", "last_scraped"]
    df[cols] = df[cols].apply(lambda c: pd.to_datetime(c, format="%Y-%m-%d", errors="coerce"))
    return df, int(df[cols].notna().sum().sum()), "'2015-09-02' (text)", "2015-09-02 (date)"


@step(10, "No reviews means 0 reviews a month", "reviews_per_month",
      "reviews_per_month is empty for the 11,952 listings that have no reviews at all.",
      "Averages of review activity would skip half of Istanbul's listings.",
      "Here 0 is the truth: fillna(0) only where number_of_reviews == 0.")
def reviews_per_month(df):
    df["number_of_reviews"] = pd.to_numeric(df["number_of_reviews"])
    df["reviews_per_month"] = pd.to_numeric(df["reviews_per_month"])
    fill = df["reviews_per_month"].isna() & (df["number_of_reviews"] == 0)
    df.loc[fill, "reviews_per_month"] = 0.0
    return df, int(fill.sum()), "NaN", "0.0"


@step(11, "No reviews means no rating, NOT a rating of 0", "review_scores_*",
      "12,554 listings have no rating; 603 of them do have reviews.",
      "Filling with 0 would make a new flat look like the worst place in Istanbul.",
      "Keep NaN on purpose, and convert the rest to numbers. Ratings are compared only among rated listings.")
def ratings(df):
    cols = [c for c in df.columns if c.startswith("review_scores_")]
    df[cols] = df[cols].apply(pd.to_numeric)
    return df, int(df["review_scores_rating"].isna().sum()), "NaN", "NaN (kept)"
