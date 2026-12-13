"""Checks that run by themselves after the cleaning: they prove the clean table says what we claim.

Each check is one vectorized test on the whole table. They do not change any value; they only
report. A check that fails is shown on the dashboard and printed by `run`, so a wrong fix can
never hide behind a nice chart.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .steps_values import PRICE_FLOOR, PRICE_LIMIT

DECIMALS = ["bathrooms", "latitude", "longitude", "reviews_per_month"]  # must keep their fractions, e.g. 1.5
DATES = ["host_since", "first_review", "last_review"]


def lost_decimals(raw: pd.DataFrame, clean: pd.DataFrame) -> pd.Series:
    """Per column: how many values changed between the raw text and the clean number (1.5 -> 1 would count)."""
    r = raw.assign(id=pd.to_numeric(raw["id"], errors="coerce")).set_index("id")
    c = clean.set_index("id")
    before = r.loc[c.index, DECIMALS].apply(pd.to_numeric, errors="coerce")
    after = c[DECIMALS].astype(float)
    both = before.notna() & after.notna()
    return (both & ~np.isclose(before.fillna(0), after.fillna(0))).sum()


def run_checks(raw: pd.DataFrame, clean: pd.DataFrame) -> pd.DataFrame:
    """Every check: its name, whether it passed, and how many rows break it."""
    price = clean["price"]
    shown = price[~clean["price_suspect"].astype(bool) & price.notna()]   # exactly the prices the charts use
    lost = lost_decimals(raw, clean)
    scraped = clean["last_scraped"]
    late = sum(int((clean[c] > scraped).sum()) for c in DATES)
    ratings = clean["review_scores_rating"].dropna()
    rates = pd.concat([clean["host_response_rate"], clean["host_acceptance_rate"]]).dropna()
    checks = [
        ("No price of 0 is left", int((price == 0).sum())),
        (f"Every price in the charts is between {PRICE_FLOOR} and {PRICE_LIMIT:,} TRY",
         int((~shown.between(PRICE_FLOOR, PRICE_LIMIT)).sum())),
        ("Decimals are kept (1.5 stays 1.5): " + ", ".join(DECIMALS), int(lost.sum())),
        ("Decimal columns are still decimal numbers", int(sum(not pd.api.types.is_float_dtype(clean[c]) for c in DECIMALS))),
        ("Each listing appears once", int(clean["id"].duplicated().sum())),
        ("No listing was lost (only those outside Istanbul may go)",
         int(len(raw) - len(clean) - (~pd.to_numeric(raw["latitude"], errors="coerce").between(40.8, 41.6)
                                       | ~pd.to_numeric(raw["longitude"], errors="coerce").between(27.9, 29.95)).sum())),
        ("No date is after the day the data was scraped", late),
        ("Ratings are between 0 and 100", int((~ratings.between(0, 100)).sum())),
        ("Response and acceptance rates are between 0 and 1", int((~rates.between(0, 1)).sum())),
        ("No listing has 0 beds", int((clean["beds"] == 0).sum())),
        ("Every listing is inside Istanbul",
         int((~clean["latitude"].between(40.8, 41.6) | ~clean["longitude"].between(27.9, 29.95)).sum())),
    ]
    out = pd.DataFrame(checks, columns=["check", "failing_rows"])
    out.insert(1, "passed", out["failing_rows"].eq(0))
    return out
