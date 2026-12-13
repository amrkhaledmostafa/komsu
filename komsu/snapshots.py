"""Compare matched listing-nights across two Inside Airbnb snapshots."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import file_digest
import sqlite3
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from .errors import DataError, InputError

RAW = Path("data/raw/snapshots")
OUTPUT = Path("out/snapshots.duckdb")
EARLIER = date(2026, 6, 30)
LATER = date(2026, 9, 25)

CALENDAR_SQL = """
    SELECT CASE WHEN regexp_full_match(listing_id, '[0-9]+') THEN listing_id::BIGINT END AS listing_id, date::DATE AS stay_date,
           CASE available WHEN 't' THEN true WHEN 'f' THEN false END AS available
    FROM read_csv(?, all_varchar = true)
"""
LISTINGS_SQL = """
    SELECT CASE WHEN regexp_full_match(id, '[0-9]+') THEN id::BIGINT END AS listing_id, neighbourhood_cleansed AS district, room_type,
           try_cast(regexp_replace(price, '[^0-9.-]', '', 'g') AS DECIMAL(14,2)) AS price
    FROM read_csv(?, all_varchar = true)
"""


def load_snapshot(connection: duckdb.DuckDBPyConnection, suffix: str, calendar: Path, listings: Path) -> None:
    """Load the specified snapshot and validate its calendar and listing keys."""
    connection.execute(f"CREATE TEMP TABLE calendar_{suffix} AS {CALENDAR_SQL}", [str(calendar)])
    connection.execute(f"CREATE TEMP TABLE listings_{suffix} AS {LISTINGS_SQL}", [str(listings)])
    for table, key in ((f"calendar_{suffix}", "(listing_id, stay_date)"),
                       (f"listings_{suffix}", "listing_id")):
        rows, unique = connection.execute(
            f"SELECT count(*), count(DISTINCT {key}) FROM {table}"
        ).fetchone()
        if not rows or rows != unique:
            raise DataError(f"{table} is empty or has duplicate or missing keys.")
    invalid = connection.execute(f"""
        SELECT count(*) FROM calendar_{suffix}
        WHERE listing_id IS NULL OR listing_id <= 0 OR stay_date IS NULL OR available IS NULL
    """).fetchone()[0]
    if invalid:
        raise DataError(f"{calendar} has {invalid:,} invalid calendar rows.")


def audit_path(target: Path) -> Path:
    return target.with_suffix(".runs.sqlite")


def record_run(target: Path, run_id: str, started: str, status: str, detail: str) -> None:
    with closing(sqlite3.connect(audit_path(target))) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY, started TEXT, status TEXT, detail TEXT
            )
        """)
        connection.execute("INSERT INTO runs VALUES (?, ?, ?, ?)", (run_id, started, status, detail))


def recent_runs(target: Path) -> list[tuple]:
    path = audit_path(target)
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(
            "SELECT * FROM runs ORDER BY started DESC LIMIT 15"
        ).fetchall()


def build(root: Path, target: Path, earlier: date, later: date) -> tuple[int, int]:
    run_id = uuid4().hex[:12]
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        rows, listings = _build(root, target, earlier, later, run_id)
    except (DataError, OSError) as error:
        record_run(target, run_id, started, "Failed", str(error))
        raise
    record_run(target, run_id, started, "Published", f"{rows:,} listing-nights, {listings:,} listings")
    return rows, listings


def _build(root: Path, target: Path, earlier: date, later: date, run_id: str) -> tuple[int, int]:
    """Build and validate a comparison before publishing it."""
    if earlier >= later:
        raise DataError("The earlier snapshot date must precede the later snapshot date.")
    paths = [root / str(day) / name for day in (earlier, later)
             for name in ("calendar.csv.gz", "listings.csv.gz")]
    files = []
    for path in paths:
        if not path.is_file():
            raise DataError(f"Snapshot file missing: {path}")
        with path.open("rb") as stream:
            files.append((path.parent.name, path.name, file_digest(stream, "sha256").hexdigest()))

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as directory:
        candidate = Path(directory) / target.name
        try:
            with closing(duckdb.connect(str(candidate))) as connection:
                connection.execute("SET memory_limit = '1GB'")
                connection.execute("SET threads = 2")
                for suffix, calendar, listings in zip(("before", "after"), paths[::2], paths[1::2]):
                    load_snapshot(connection, suffix, calendar, listings)

                connection.execute("""
                    CREATE TABLE nights AS
                    SELECT b.listing_id, b.stay_date, l.district, l.room_type,
                           b.available AS before_available, a.available AS after_available,
                           CASE WHEN l.price > 0 THEN l.price END AS before_price,
                           CASE WHEN r.price > 0 THEN r.price END AS after_price
                    FROM calendar_before b
                    JOIN calendar_after a USING (listing_id, stay_date)
                    JOIN listings_before l USING (listing_id)
                    JOIN listings_after r USING (listing_id)
                    ORDER BY b.listing_id, b.stay_date
                """)
                rows, listings = connection.execute(
                    "SELECT count(*), count(DISTINCT listing_id) FROM nights"
                ).fetchone()
                if not rows:
                    raise DataError("No listing-nights match across the snapshots.")

                connection.execute("CREATE TABLE snapshots (earlier DATE, later DATE, run_id VARCHAR)")
                connection.execute("INSERT INTO snapshots VALUES (?, ?, ?)", [earlier, later, run_id])
                connection.execute("CREATE TABLE sources (snapshot VARCHAR, filename VARCHAR, sha256 VARCHAR)")
                connection.executemany("INSERT INTO sources VALUES (?, ?, ?)", files)
                connection.execute("""
                    CREATE TABLE coverage AS
                    SELECT count(b.listing_id) FILTER (WHERE a.listing_id IS NULL) AS earlier_only,
                           count(a.listing_id) FILTER (WHERE b.listing_id IS NULL) AS later_only,
                           count(*) FILTER (WHERE a.listing_id IS NOT NULL AND b.listing_id IS NOT NULL) AS shared
                    FROM listings_before b FULL JOIN listings_after a USING (listing_id)
                """)
                connection.execute("""
                    CREATE TABLE monthly AS
                    SELECT date_trunc('month', stay_date)::DATE AS month, district, room_type,
                           count(*) AS pairs, count_if(before_available) AS initially_available,
                           count_if(before_available AND NOT after_available) AS became_unavailable,
                           count_if(NOT before_available AND after_available) AS became_available
                    FROM nights
                    GROUP BY month, district, room_type
                """)
                connection.execute("""
                    CREATE TABLE price_cohorts AS
                    WITH priced AS (
                        SELECT DISTINCT listing_id, district, room_type, before_price
                        FROM nights WHERE before_price IS NOT NULL
                    ),
                    ranked AS (
                        SELECT listing_id, before_price,
                               median(before_price) OVER (PARTITION BY district, room_type) AS midpoint
                        FROM priced
                    )
                    SELECT date_trunc('month', stay_date)::DATE AS month, district, room_type,
                           CASE WHEN r.before_price <= midpoint THEN 'At or below median'
                                ELSE 'Above median' END AS cohort,
                           count(DISTINCT n.listing_id) AS listings,
                           count(*) AS pairs, count_if(before_available) AS initially_available,
                           count_if(before_available AND NOT after_available) AS became_unavailable,
                           count_if(NOT before_available AND after_available) AS became_available
                    FROM nights n JOIN ranked r USING (listing_id)
                    GROUP BY month, district, room_type, cohort
                """)
        except duckdb.Error as error:
            raise DataError(f"Could not build snapshot comparison: {error}") from error
        candidate.replace(target)
    return rows, listings


def explorer(path: Path, district: str, listing_id: int | None, stay_date: date | None,
             room: str = "", month: date | None = None) -> dict:
    if not path.is_file():
        raise DataError("Build the comparison first: python main.py snapshots")
    try:
        with closing(duckdb.connect(str(path), read_only=True)) as connection:
            earlier, later, run_id = connection.execute("SELECT * FROM snapshots").fetchone()
            districts = [row[0] for row in connection.execute(
                "SELECT DISTINCT district FROM monthly WHERE district IS NOT NULL ORDER BY district"
            ).fetchall()]
            rooms = [row[0] for row in connection.execute(
                "SELECT DISTINCT room_type FROM monthly WHERE room_type IS NOT NULL ORDER BY room_type"
            ).fetchall()]
            months = [row[0] for row in connection.execute(
                "SELECT DISTINCT month FROM monthly ORDER BY month"
            ).fetchall()]
            if district and district not in districts:
                raise InputError(f"Unknown district: {district}")
            if room and room not in rooms:
                raise InputError(f"Unknown room type: {room}")
            if month and month not in months:
                raise InputError(f"No matched stays in {month:%B %Y}.")

            aggregates = """
                sum(pairs)::BIGINT AS pairs,
                sum(initially_available)::BIGINT AS initially_available,
                sum(became_unavailable)::BIGINT AS became_unavailable,
                sum(became_available)::BIGINT AS became_available
            """
            monthly = connection.execute(f"""
                SELECT month, {aggregates}
                FROM monthly
                WHERE (? = '' OR district = ?) AND (? = '' OR room_type = ?)
                  AND (?::DATE IS NULL OR month = ?)
                GROUP BY month ORDER BY month
            """, [district, district, room, room, month, month]).fetchdf()
            cells = connection.execute(f"""
                SELECT district, month, {aggregates}
                FROM monthly
                WHERE district IS NOT NULL AND (? = '' OR room_type = ?)
                GROUP BY district, month ORDER BY district, month
            """, [room, room]).fetchall()

            examples = connection.execute("""
                SELECT listing_id, stay_date, before_available, after_available FROM nights
                WHERE before_available <> after_available
                  AND (? = '' OR district = ?) AND (? = '' OR room_type = ?)
                  AND (?::DATE IS NULL OR date_trunc('month', stay_date)::DATE = ?)
                ORDER BY listing_id, stay_date LIMIT 6
            """, [district, district, room, room, month, month]).fetchall()
            if listing_id is None and examples:
                listing_id, stay_date = examples[0][:2]
            record = connection.execute("""
                SELECT listing_id, stay_date, district, room_type, before_available, after_available,
                       before_price, after_price
                FROM nights WHERE listing_id = ? AND stay_date = ?
            """, [listing_id, stay_date]).fetchone()
            cohorts = connection.execute("""
                SELECT cohort, listings, pairs, initially_available, became_unavailable, became_available
                FROM price_cohorts WHERE district = ? AND room_type = ? AND month = ?
                ORDER BY cohort DESC
            """, [district, room, month]).fetchall()
            sources = connection.execute("SELECT * FROM sources ORDER BY snapshot, filename").fetchall()
            coverage = connection.execute("SELECT * FROM coverage").fetchone()
    except duckdb.Error as error:
        raise DataError("Snapshot database could not be read. Run python main.py snapshots.") from error
    return dict(earlier=earlier, later=later, run_id=run_id, districts=districts, rooms=rooms, months=months,
                monthly=monthly, cells=cells, record=record, examples=examples, cohorts=cohorts,
                sources=sources, coverage=coverage, runs=recent_runs(path), listing_id=listing_id, stay_date=stay_date)
