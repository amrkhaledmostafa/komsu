"""Separate script: read the cleaned calendar Parquet file, loading ONLY the columns and rows we need.

    python read_parquet.py                       # active listings, all dates
    python read_parquet.py --from 2020-07-01 --to 2020-12-31

The full calendar has 8.5 million rows and 5 columns. We ask Parquet for 3 columns and,
with filters, only the rows of active listings in the date range, so most of the file is
never loaded into memory. Two results go into the database for the dashboard: one row per
month for the whole city, and one row per listing per month for the cheaper-or-pricier comparison.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from komsu import database
from komsu.calendar import CALENDAR_PARQUET
from komsu.errors import KomsuError, InputError, DataError

COLUMNS = ["listing_id", "date", "available"]


def day(text: str) -> datetime:
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a date like 2020-07-01") from None


def load(path: Path, ids: list[int], start: datetime | None, end: datetime | None) -> pd.DataFrame:
    """Only 3 of 5 columns, and only the rows that pass the filters, are read from disk."""
    if not path.exists():
        raise DataError(f"{path} not found. Run first: python main.py calendar")
    filters = [("listing_id", "in", ids)]
    if start:
        filters.append(("date", ">=", pd.Timestamp(start)))
    if end:
        filters.append(("date", "<=", pd.Timestamp(end)))
    try:
        return pd.read_parquet(path, columns=COLUMNS, filters=filters)
    except (pa.ArrowException, OSError):
        raise DataError(f"{path} is damaged. Run again: python main.py calendar") from None


def monthly(calendar: pd.DataFrame) -> pd.DataFrame:
    """Share of unavailable nights per month. Unavailable = booked by a guest OR closed by the host."""
    return (calendar.assign(month=calendar["date"].dt.to_period("M").astype(str),
                            closed=~calendar["available"])
                    .groupby("month")
                    .agg(nights=("closed", "size"), closed_share=("closed", "mean"),
                         listings=("listing_id", "nunique"))
                    .reset_index())


def per_listing(calendar: pd.DataFrame) -> pd.DataFrame:
    """Nights and unavailable nights per listing per month, for the cheaper-or-pricier comparison."""
    return (calendar.assign(month=calendar["date"].dt.to_period("M").astype(str), unavailable=~calendar["available"])
                    .groupby(["listing_id", "month"])
                    .agg(nights=("unavailable", "size"), unavailable=("unavailable", "sum"))
                    .reset_index())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read only what we need from the calendar Parquet file.")
    p.add_argument("--from", dest="start", type=day, help="first day, e.g. 2020-07-01")
    p.add_argument("--to", dest="end", type=day, help="last day, e.g. 2020-12-31")
    p.add_argument("--parquet", type=Path, default=CALENDAR_PARQUET)
    p.add_argument("--db", type=Path, default=database.DB_FILE)
    args = p.parse_args(argv)
    try:
        if args.start and args.end and args.start > args.end:
            raise InputError("--from must be before --to")
        ids = database.read(args.db, "SELECT id FROM listings WHERE active = 1")["id"].tolist()
        calendar = load(args.parquet, ids, args.start, args.end)
        total = pq.ParquetFile(args.parquet).metadata.num_rows
        if calendar.empty:
            raise InputError("No calendar rows in that date range.")
        result = monthly(calendar)
        database.save_table(args.db, "calendar_monthly", result)
        database.save_table(args.db, "calendar_listing_month", per_listing(calendar))
    except KomsuError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    try:
        print(f"Read {len(calendar):,} of {total:,} rows and {len(COLUMNS)} of 5 columns "
              f"({len(ids):,} active listings).")
        print(result.to_string(index=False, formatters={"closed_share": "{:.0%}".format}))
        print(f"Saved tables calendar_monthly and calendar_listing_month in {args.db}")
    except BrokenPipeError:  # e.g. piped into `head`
        sys.stdout = open(os.devnull, "w")
    return 0


if __name__ == "__main__":
    sys.exit(main())
