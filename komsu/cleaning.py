"""Clean Istanbul's Airbnb listings: read the raw file as text, then run the 22 steps in order.

The steps live in steps_values.py (1-11) and steps_text.py (12-22). Importing them registers
them in STEPS; each carries its number, so they always run in order. The report of each run
becomes the cleaning log.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from . import steps_text, steps_values  # noqa: F401  (importing them registers the 22 steps)
from .errors import DataError
from .steps import STEPS, USED, Step

log = logging.getLogger(__name__)

RAW_FILE = Path("data/raw/listings.csv.gz")

KEEP = ["id", "name", "host_id", "host_name", "host_since", "host_in_istanbul", "host_response_rate",
        "host_acceptance_rate", "host_is_superhost", "host_listings", "district", "zipcode", "latitude",
        "longitude", "property_type", "room_type", "accommodates", "bathrooms", "bedrooms", "beds",
        "amenities_count", "has_wifi", "has_kitchen", "has_ac", "price", "price_suspect", "cleaning_fee",
        "security_deposit", "minimum_nights", "maximum_nights", "availability_365", "number_of_reviews",
        "number_of_reviews_ltm", "reviews_per_month", "review_scores_rating", "first_review", "last_review",
        "calendar_updated_days", "instant_bookable", "cancellation_policy", "active", "last_scraped"]


def read_raw(path: Path = RAW_FILE) -> pd.DataFrame:
    """Every column as text: ids and postcodes keep their digits, nothing is guessed on the way in."""
    try:
        return pd.read_csv(path, dtype=str, compression="infer")
    except FileNotFoundError:
        raise DataError(f"Raw data not found: {path}") from None
    except (pd.errors.EmptyDataError, pd.errors.ParserError, OSError, EOFError):
        raise DataError(f"{path} is empty or not a valid CSV file.") from None


def clean(raw: pd.DataFrame) -> tuple[pd.DataFrame, list[Step]]:
    """Run every step in order. Returns the clean table and the cleaning log."""
    missing = [c for c in USED if c not in raw.columns]
    if missing:
        shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
        raise DataError(f"The raw file is missing {len(missing)} column(s) we need: {shown} "
                        "Is it an Inside Airbnb listings file?")
    df, report = raw.copy(), []
    for n, func, words in sorted(STEPS, key=lambda s: s[0]):
        df, rows, before, after = func(df)
        report.append(Step(n, rows=int(rows), before=before, after=after, **words))
        log.info("step %d %s: %d", n, words["title"], rows)
    if [s.number for s in report] != list(range(1, len(report) + 1)):
        raise RuntimeError("cleaning steps are not numbered 1..N")
    df = df[[c for c in KEEP if c in df.columns]].reset_index(drop=True)
    return df, report


def report_table(report: list[Step]) -> pd.DataFrame:
    return pd.DataFrame([s.__dict__ for s in report])
