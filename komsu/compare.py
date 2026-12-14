"""Cheaper or pricier: which listings have more unavailable nights?

Pick one district and one month (and, if you like, one room type). The listings there are split
into two halves by price: the cheaper half and the pricier half. For each half we count the nights
of that month that the calendar marks unavailable.

"Unavailable" is the calendar's own word and we keep it: a night can be unavailable because a guest
booked it OR because the host closed it. The data cannot tell which, so we never call it "booked".
The calendar is the one scraped in May 2020: for later months it shows what was already unavailable then.
Only active listings (a guest in the last 12 months) are counted, and only believable prices.
"""
from __future__ import annotations

import pandas as pd

from .errors import InputError

GROUPS = ["cheaper half", "pricier half"]
ROOMS = {"Entire home/apt": "entire homes", "Private room": "private rooms", "Hotel room": "hotel rooms",
         "Shared room": "shared rooms"}
MIN_LISTINGS = 10


def halves(listings: pd.DataFrame, per_month: pd.DataFrame, district: str, room: str = "") -> pd.DataFrame:
    """Every month of the chosen district's listings, each listing labelled cheaper or pricier half."""
    pick = listings[(listings["district"] == district) & ~listings["price_suspect"].astype(bool)
                    & listings["price"].notna()]
    if room:
        pick = pick[pick["room_type"] == room]
    pick = pick[pick["id"].isin(per_month["listing_id"])]
    if len(pick) < MIN_LISTINGS:
        raise InputError(f"Only {len(pick)} active listings with a price there: too few to split in two.")
    # rank first, so equal prices are split evenly and both halves have the same size (+-1)
    group = pd.qcut(pick["price"].rank(method="first"), 2, labels=GROUPS)
    labelled = pick.assign(group=group)[["id", "price", "group"]]
    return per_month.merge(labelled, left_on="listing_id", right_on="id")


def by_group(rows: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per half (or per month and half): listings, price range and the share of unavailable nights."""
    out = (rows.groupby(keys, observed=True)
               .agg(listings=("listing_id", "nunique"), nights=("nights", "sum"), unavailable=("unavailable", "sum"),
                    median_price=("price", "median"), min_price=("price", "min"), max_price=("price", "max"))
               .reset_index())
    out["unavailable_share"] = out["unavailable"] / out["nights"]
    return out


def compare(listings: pd.DataFrame, per_month: pd.DataFrame, district: str, month: str, room: str = "") -> dict:
    """The two halves in one month, every month for the line chart, and the sentence that says what it means."""
    rows = halves(listings, per_month, district, room)
    if month not in set(rows["month"]):
        raise InputError(f"No calendar nights for {month}.")
    one = by_group(rows[rows["month"] == month], ["group"]).set_index("group")
    every = by_group(rows, ["month", "group"])
    cheap, dear = one.loc["cheaper half"], one.loc["pricier half"]
    gap = (dear["unavailable_share"] - cheap["unavailable_share"]) * 100
    where = district + (f", {ROOMS.get(room, room)} only" if room else "")
    when = pd.Period(month).strftime("%B %Y")

    def half(name, g):
        return (f"{g['unavailable_share']:.1%} for the {name} half ({int(g['listings'])} listings, "
                f"median {g['median_price']:,.0f} TRY)")
    if abs(gap) < 1:
        sentence = (f"In {where}, in {when}, both halves had about the same share of unavailable nights: "
                    f"{half('cheaper', cheap)} and {half('pricier', dear)}.")
    else:
        first, second = (("pricier", dear), ("cheaper", cheap)) if gap > 0 else (("cheaper", cheap), ("pricier", dear))
        sentence = (f"In {where}, in {when}, the {first[0]} listings had more unavailable nights: "
                    f"{half(*first)} against {half(*second)}, {abs(gap):.1f} percentage points apart.")
    return {"month_table": one.reset_index(), "every_month": every, "sentence": sentence, "gap": gap}
