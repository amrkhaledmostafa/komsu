"""Build a time series from dated Istanbul calendar snapshots."""
from __future__ import annotations

from contextlib import closing
from datetime import date
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from . import insights, snapshots
from .errors import DataError

OUTPUT = Path("out/timeline.duckdb")


def snapshot_dates(root: Path) -> list[date]:
    if not root.is_dir():
        raise DataError(f"Snapshot directory missing: {root}")
    dates = []
    for path in sorted(root.iterdir()):
        if not path.is_dir():
            continue
        try:
            day = date.fromisoformat(path.name)
        except ValueError:
            continue
        if path.name == str(day):
            dates.append(day)
    return dates


def build(root: Path, target: Path) -> tuple[int, int, int]:
    """Publish observations, consecutive transitions, and the complete-history cohort together."""
    days = snapshot_dates(root)
    if len(days) < 2:
        raise DataError("The timeline needs at least two dated snapshot directories.")

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as directory:
        candidate = Path(directory) / target.name
        try:
            with closing(duckdb.connect(str(candidate))) as db:
                db.execute("SET memory_limit = '1GB'")
                db.execute("SET threads = 2")
                db.execute("SET preserve_insertion_order = false")
                db.execute("""
                    CREATE TABLE observations (
                        snapshot_date DATE, listing_id BIGINT, stay_date DATE, available BOOLEAN
                    );
                    CREATE TABLE listing_snapshots (
                        snapshot_date DATE, listing_id BIGINT, district VARCHAR, room_type VARCHAR,
                        price DECIMAL(14,2)
                    );
                    CREATE TABLE sources (snapshot_date DATE, filename VARCHAR, sha256 VARCHAR);
                    CREATE TABLE inventory (
                        snapshot_date DATE, nights BIGINT, first_stay DATE, last_stay DATE
                    );
                """)
                for day in days:
                    calendar, listings = (root / str(day) / name for name in ("calendar.csv.gz", "listings.csv.gz"))
                    for path in (calendar, listings):
                        if not path.is_file():
                            raise DataError(f"Snapshot file missing: {path}")
                        with path.open("rb") as stream:
                            digest = file_digest(stream, "sha256").hexdigest()
                        db.execute("INSERT INTO sources VALUES (?, ?, ?)", [day, path.name, digest])
                    snapshots.load_snapshot(db, "current", calendar, listings)
                    db.execute("""
                        INSERT INTO observations
                        SELECT ?, c.listing_id, c.stay_date, c.available
                        FROM calendar_current c JOIN listings_current l USING (listing_id)
                        ORDER BY c.listing_id, c.stay_date
                    """, [day])
                    db.execute("""
                        INSERT INTO listing_snapshots
                        SELECT ?, listing_id, district, room_type, CASE WHEN price > 0 THEN price END
                        FROM listings_current
                    """, [day])
                    db.execute("""
                        INSERT INTO inventory
                        SELECT ?, count(*), min(stay_date), max(stay_date)
                        FROM observations WHERE snapshot_date = ?
                    """, [day, day])
                    db.execute("DROP TABLE calendar_current; DROP TABLE listings_current")

                db.execute("""
                    CREATE TABLE transitions (
                        earlier DATE, later DATE, pairs BIGINT, listings BIGINT,
                        initially_available BIGINT, closed BIGINT, opened BIGINT
                    )
                """)
                insights.initialize(db)
                for earlier, later in zip(days, days[1:]):
                    insights.summarize_interval(db, earlier, later)
                    db.execute("""
                        INSERT INTO transitions
                        SELECT ?, ?, count(*), count(DISTINCT a.listing_id),
                               count_if(a.available),
                               count_if(a.available AND NOT b.available),
                               count_if(NOT a.available AND b.available)
                        FROM (SELECT * FROM observations WHERE snapshot_date = ?) a
                        JOIN (SELECT * FROM observations WHERE snapshot_date = ?) b
                        USING (listing_id, stay_date)
                    """, [earlier, later, earlier, later])

                # Restrict the cohort to dates in every snapshot before grouping the exact keys.
                states = " || ".join(
                    "max(CASE WHEN snapshot_date = ? THEN CASE WHEN available THEN 'A' ELSE 'U' END END)"
                    for day in days
                )
                db.execute(f"""
                    CREATE TABLE complete_paths AS
                    SELECT listing_id, stay_date, {states} AS pattern
                    FROM observations
                    WHERE stay_date >= (SELECT max(first_stay) FROM inventory)
                      AND stay_date <= (SELECT min(last_stay) FROM inventory)
                    GROUP BY listing_id, stay_date
                    HAVING count(*) = ?
                """, [*days, len(days)])
                db.execute("""
                    CREATE TABLE patterns AS
                    SELECT pattern, count(*) AS nights
                    FROM complete_paths GROUP BY pattern ORDER BY nights DESC, pattern
                """)
                observed = db.execute("SELECT sum(nights) FROM inventory").fetchone()[0]
                complete = db.execute("SELECT count(*) FROM complete_paths").fetchone()[0]
        except duckdb.Error as error:
            raise DataError(f"Could not build timeline: {error}") from error
        candidate.replace(target)
    return len(days), observed, complete


def explore(path: Path, identifier: int | None, stay: date | None) -> dict:
    if not path.is_file():
        raise DataError("Build the timeline first: python main.py timeline")
    try:
        with closing(duckdb.connect(str(path), read_only=True)) as db:
            inventory = db.execute("SELECT * FROM inventory ORDER BY snapshot_date").fetchall()
            transitions = db.execute("SELECT * FROM transitions ORDER BY earlier").fetchall()
            patterns = db.execute("SELECT * FROM patterns ORDER BY nights DESC, pattern").fetchall()
            sources = db.execute("SELECT * FROM sources ORDER BY snapshot_date, filename").fetchall()
            if identifier is None:
                example = db.execute("""
                    SELECT listing_id, stay_date FROM complete_paths
                    ORDER BY regexp_matches(pattern, 'A+U+A|U+A+U') DESC, stay_date, listing_id
                    LIMIT 1
                """).fetchone()
                if example:
                    identifier, stay = example
            history = db.execute("""
                SELECT i.snapshot_date, o.available, l.price, l.district, l.room_type
                FROM inventory i
                LEFT JOIN observations o ON i.snapshot_date = o.snapshot_date
                    AND o.listing_id = ? AND o.stay_date = ?
                LEFT JOIN listing_snapshots l ON i.snapshot_date = l.snapshot_date
                    AND l.listing_id = ?
                ORDER BY i.snapshot_date
            """, [identifier, stay, identifier]).fetchall() if identifier is not None else []
    except duckdb.Error as error:
        raise DataError("Could not read the timeline database. Run python main.py timeline.") from error
    return dict(inventory=inventory, transitions=transitions, patterns=patterns, sources=sources,
                history=history, listing_id=identifier, stay_date=stay)
