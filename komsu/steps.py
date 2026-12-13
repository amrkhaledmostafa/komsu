"""The cleaning steps' shared parts: the Step record, the list every step joins, and the example picker.

Each step is a function decorated with @step(...). The decorator stores the function with the
words that explain it (problem, effect, fix), so the code and the cleaning report never disagree.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

USED = ["id", "host_id", "price", "cleaning_fee", "security_deposit", "extra_people", "host_response_rate",
        "host_acceptance_rate", "host_since", "first_review", "last_review", "last_scraped", "number_of_reviews",
        "reviews_per_month", "review_scores_rating", "maximum_nights", "minimum_nights", "neighbourhood_cleansed",
        "zipcode", "host_location", "calendar_updated", "property_type", "amenities", "host_listings_count",
        "host_total_listings_count", "calculated_host_listings_count", "accommodates", "bathrooms", "bedrooms",
        "beds", "availability_365", "number_of_reviews_ltm", "latitude", "longitude", "instant_bookable",
        "room_type"]  # later steps need these, so step 1 never drops them


@dataclass
class Step:
    number: int
    title: str
    column: str
    problem: str
    effect: str
    fix: str
    rows: int
    before: str
    after: str


STEPS = []


def step(number, title, column, problem, effect, fix):
    """Register a cleaning function, its place in the order, and the words that explain it."""
    def register(func):
        STEPS.append((number, func, dict(title=title, column=column, problem=problem, effect=effect, fix=fix)))
        return func
    return register


def example(before: pd.Series, after: pd.Series, changed: pd.Series) -> tuple[str, str]:
    """One real value before and after, from the first row the step changed."""
    if not changed.any():
        return "-", "-"
    i = changed.idxmax()
    return str(before.get(i, "")), str(after.get(i, ""))
