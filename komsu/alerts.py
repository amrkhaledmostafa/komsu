"""Notifications: the alert system from Project 2 (WebWatch), moved into the cleaning pipeline.

In WebWatch every new reading was compared with a target. When it crossed it, the alert got one
line of text, send_alert() pushed it to the phone (ntfy.sh) and the alert was saved for the
dashboard. Here the readings are the cleaning steps: every value a step rejected (set to missing
or flagged) is kept in the `rejected` table with its listing id and its raw value, each check that
found something becomes one alert, and the web app shows both. Nobody has to open the files to find
what was rejected.
"""
from __future__ import annotations

import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd

from .database import save_table
from .steps_values import PRICE_FLOOR, PRICE_LIMIT

NTFY_TOPIC = "https://ntfy.sh/komsu-coe203"
MISSING = "missing (NaN)"


def money(text: pd.Series) -> pd.Series:
    return pd.to_numeric(text.str.replace(r"[$,]", "", regex=True), errors="coerce")


def rejected(raw: pd.DataFrame, clean: pd.DataFrame) -> pd.DataFrame:
    """One row per rejected value: which step, which listing, the raw value and what we kept instead."""
    r = raw.assign(listing_id=pd.to_numeric(raw["id"], errors="coerce")).set_index("listing_id")
    c = clean.set_index("id").reindex(r.index)  # a listing the last step dropped comes back as all-NaN
    price = money(r["price"])
    checks = [
        (4, "price", "a price of 0 is not free", price == 0, r["price"], MISSING),
        (5, "price", f"price under {PRICE_FLOOR} or over {PRICE_LIMIT:,} TRY a night",
         c["price_suspect"].eq(True), r["price"], "kept, but left out of the price charts"),
        (12, "minimum_nights", "a minimum stay of more than a year",
         pd.to_numeric(r["minimum_nights"], errors="coerce") > 365, r["minimum_nights"], MISSING),
        (14, "zipcode", "not an Istanbul postcode, which is 34 and 3 digits",
         r["zipcode"].notna() & c["zipcode"].isna(), r["zipcode"], MISSING),
        (20, "beds", "0 beds in a listing that hosts guests",
         pd.to_numeric(r["beds"], errors="coerce") == 0, r["beds"], MISSING),
        (22, "latitude, longitude", "outside Istanbul",
         c["latitude"].isna(), r["latitude"] + ", " + r["longitude"], "listing removed"),
    ]
    found = [pd.DataFrame({"step": n, "column": col, "reason": why, "listing_id": hit[hit].index,
                           "raw_value": value[hit].astype(str).to_numpy(), "kept_as": kept})
             for n, col, why, hit, value, kept in checks]
    return pd.concat(found, ignore_index=True)


def notifications(rejected_rows: pd.DataFrame) -> pd.DataFrame:
    """One alert per check that found something, biggest first."""
    if rejected_rows.empty:
        return pd.DataFrame(columns=["step", "column", "reason", "rows", "message", "sent_at"])
    out = (rejected_rows.groupby(["step", "column", "reason"]).size().rename("rows")
           .reset_index().sort_values("rows", ascending=False, kind="stable"))
    out["message"] = ("Step " + out["step"].astype(str) + ": " + out["rows"].map("{:,}".format) + " "
                      + out["column"] + out["rows"].ne(1).map({True: " values", False: " value"})
                      + " rejected (" + out["reason"] + ").")
    out["sent_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    return out


def summary(alerts: pd.DataFrame) -> str:
    return (f"Komsu: the cleaning rejected {alerts['rows'].sum():,} values in {len(alerts)} checks. "
            "Open the Alerts page to see each one.")


def send_alert(message: str, topic: str = NTFY_TOPIC) -> bool:
    """Push one line to the phone, like WebWatch did. The pipeline never stops because the phone is unreachable."""
    try:
        urllib.request.urlopen(urllib.request.Request(topic, data=message.encode("utf-8")), timeout=10).close()
        return True
    except OSError:
        print("Could not send:", message)
        return False


def save(path: Path, rejected_rows: pd.DataFrame, alerts: pd.DataFrame) -> None:
    save_table(path, "rejected", rejected_rows)
    save_table(path, "alerts", alerts)
