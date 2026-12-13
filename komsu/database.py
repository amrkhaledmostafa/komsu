"""Store the clean data in SQLite: listings, hosts, districts, the cleaning log and a raw sample."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from .errors import DataError

DB_FILE = Path("out/komsu.db")
ENTIRE = "Entire home/apt"
MESSY_COLUMNS = ["id", "price", "cleaning_fee", "host_response_rate", "neighbourhood_cleansed", "city",
                 "zipcode", "host_location", "maximum_nights", "calendar_updated", "property_type"]


def hosts_table(listings: pd.DataFrame) -> pd.DataFrame:
    """One row per host, with groupby + named aggregation (no loops)."""
    df = listings.assign(entire=listings["room_type"].eq(ENTIRE))
    return (df.groupby("host_id")
              .agg(host_name=("host_name", "first"), listings=("id", "size"), entire_homes=("entire", "sum"),
                   active_listings=("active", "sum"), districts=("district", "nunique"),
                   median_price=("price", "median"), in_istanbul=("host_in_istanbul", "first"))
              .reset_index().sort_values("listings", ascending=False))


def districts_table(listings: pd.DataFrame) -> pd.DataFrame:
    """One row per district. Prices use only believable prices (price_suspect is False)."""
    df = listings.assign(entire=listings["room_type"].eq(ENTIRE),
                         fair_price=listings["price"].where(~listings["price_suspect"]))
    out = (df.groupby("district")
             .agg(listings=("id", "size"), active=("active", "sum"), entire_share=("entire", "mean"),
                  hosts=("host_id", "nunique"), median_price=("fair_price", "median"),
                  latitude=("latitude", "mean"), longitude=("longitude", "mean"))
             .reset_index().sort_values("listings", ascending=False))
    out["share_of_city"] = out["listings"] / out["listings"].sum()
    return out


def save(path: Path, listings: pd.DataFrame, log: pd.DataFrame, raw: pd.DataFrame) -> dict[str, int]:
    """Write every table in one go and return the row count of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tables = {
        "listings": listings,
        "hosts": hosts_table(listings),
        "districts": districts_table(listings),
        "cleaning_log": log,
        "raw_sample": raw[[c for c in MESSY_COLUMNS if c in raw.columns]].sample(min(8, len(raw)), random_state=7),
    }
    with closing(sqlite3.connect(path)) as conn, conn:  # closing() closes the file; `conn` commits
        for name, table in tables.items():
            table.to_sql(name, conn, if_exists="replace", index=False)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_listings_district ON listings(district)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_listings_host ON listings(host_id)")
    return {name: len(t) for name, t in tables.items()}


def save_table(path: Path, name: str, table: pd.DataFrame) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        table.to_sql(name, conn, if_exists="replace", index=False)


def connect(path: Path = DB_FILE) -> sqlite3.Connection:
    if not path.exists():
        raise DataError(f"No database yet ({path}). Run first: python main.py run")
    return sqlite3.connect(path)


def read(path: Path, sql: str, params: tuple = (), dates: list[str] | None = None) -> pd.DataFrame:
    """Run one SELECT and return a DataFrame. Values always go in as parameters, never pasted into SQL."""
    with closing(connect(path)) as conn:
        try:
            return pd.read_sql_query(sql, conn, params=params, parse_dates=dates)
        except (sqlite3.DatabaseError, pd.errors.DatabaseError):
            raise DataError(f"{path} is damaged or out of date. Run again: python main.py run") from None


def tables(path: Path = DB_FILE) -> pd.DataFrame:
    """Name and row count of every table, for the pipeline page."""
    names = read(path, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")["name"]
    with closing(connect(path)) as conn:
        rows = [conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names]  # names come from SQLite itself
        cols = [len(conn.execute(f'SELECT * FROM "{n}" LIMIT 0').description) for n in names]
    return pd.DataFrame({"table": names, "rows": rows, "columns": cols})
