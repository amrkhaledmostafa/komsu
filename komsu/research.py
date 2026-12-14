"""Market composition and reproducible research queries for Komşu Prime."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from hashlib import file_digest
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from . import inference
from .errors import DataError, InputError
from .snapshots import LISTINGS_SQL

REFERENCE = Path("data/raw/reference")
ISTANBUL = Path("data/raw/snapshots")
ATHENS = Path("out/athens.duckdb")
EVENTS = {
    date(2026, 10, 29): "Republic Day",
    date(2027, 1, 1): "New Year's Day",
    date(2027, 4, 23): "National Sovereignty and Children's Day",
    date(2027, 5, 1): "Labour and Solidarity Day",
    date(2027, 5, 19): "Commemoration of Atatürk, Youth and Sports Day",
}
EVENT_SOURCE = "https://www.tuik.gov.tr/indir/GSYH/TakvimEtkileriYontem.pdf#page=6"
HICP_SOURCE = "https://ec.europa.eu/eurostat/databrowser/product/view/prc_hicp_minr"
MAP_SOURCE = "https://www.openstreetmap.org/copyright"

LISTING_FIELDS = LISTINGS_SQL.replace(
    "AS price\n", """AS price, try_cast(host_id AS BIGINT) AS host_id,
           try_cast(latitude AS DOUBLE) AS latitude, try_cast(longitude AS DOUBLE) AS longitude
"""
)


def _market(db, district: str, room: str, earlier: date, later: date) -> dict:
    paths = [str(ISTANBUL / str(day) / "listings.csv.gz") for day in (earlier, later)]
    for path in paths:
        if not Path(path).is_file():
            raise DataError(f"Listing source missing: {path}")
    for table, day, path in zip(("previous", "current"), (earlier, later), paths):
        db.execute(f"""
            CREATE TEMP TABLE {table} AS
            WITH market AS ({LISTING_FIELDS}),
            host_counts AS (
                SELECT host_id, count(*) AS portfolio FROM market WHERE host_id > 0 GROUP BY host_id
            )
            SELECT market.*, portfolio
            FROM market LEFT JOIN host_counts USING (host_id)
            WHERE (? = '' OR district = ?) AND (? = '' OR room_type = ?)
        """, [path, district, district, room, room])

    summary = db.execute("""
        SELECT count(b.listing_id), count(a.listing_id),
               count(*) FILTER (WHERE b.listing_id IS NOT NULL AND a.listing_id IS NOT NULL),
               count(*) FILTER (WHERE b.listing_id IS NULL AND a.portfolio > 1),
               count(*) FILTER (WHERE b.listing_id IS NULL AND a.portfolio IS NOT NULL),
               count(*) FILTER (WHERE b.portfolio > 1),
               count(b.portfolio),
               count(*) FILTER (WHERE a.portfolio > 1),
               count(a.portfolio),
               avg(b.price) FILTER (WHERE b.price > 0), avg(a.price) FILTER (WHERE a.price > 0),
               avg(a.price-b.price) FILTER (WHERE a.price > 0 AND b.price > 0),
               count(*) FILTER (WHERE a.price > 0 AND b.price > 0),
               median(a.price / b.price - 1) FILTER (WHERE a.price > 0 AND b.price > 0)
        FROM previous b FULL JOIN current a USING (listing_id)
    """).fetchone()
    before, after, shared, entering_multi, entering_known, prev_multi, prev_known, curr_multi, curr_known, *prices = summary
    before_mean, after_mean, matched_delta, matched_n, median_change = prices
    composition = (after_mean - before_mean - matched_delta if matched_delta is not None else None)
    cpi_path = REFERENCE / "hicp.csv"
    cpi = pd.read_csv(cpi_path, dtype={"month": str}).set_index("month")["index_value"] if cpi_path.is_file() else {}
    p0, p1 = cpi.get(str(earlier)[:7]), cpi.get(str(later)[:7])
    real_change = (1 + median_change) * p0 / p1 - 1 if median_change is not None and p0 and p1 else None
    return dict(before=before, after=after, shared=shared, entered=after-shared, exited=before-shared,
                entering_multi=entering_multi, entering_known=entering_known, prev_multi=prev_multi,
                prev_known=prev_known, curr_multi=curr_multi, curr_known=curr_known, before_mean=before_mean,
                after_mean=after_mean, matched_n=matched_n, nominal=median_change, real=real_change,
                matched_delta=matched_delta, composition=composition, price_index=(p0,p1))


def _matched(db, earlier: date, later: date, district: str, room: str) -> None:
    db.execute("""
        CREATE TEMP TABLE matched AS
        SELECT a.listing_id, a.stay_date, a.available before_available, b.available after_available
        FROM (SELECT * FROM observations WHERE snapshot_date = ?) a
        JOIN (SELECT * FROM observations WHERE snapshot_date = ?) b USING (listing_id, stay_date)
        JOIN previous l USING (listing_id)
        WHERE (? = '' OR l.district = ?) AND (? = '' OR l.room_type = ?)
    """, [earlier, later, district, district, room, room])


def _bootstrap(frame: pd.DataFrame) -> tuple[float, float] | None:
    arrays = [part[["changed", "pairs"]].to_numpy() for _, part in frame.groupby("cohort", sort=True)]
    if len(arrays) != 2 or min(map(len, arrays)) < 10:
        return None
    rng = np.random.default_rng(203)
    estimates = []
    for rows in arrays:
        samples = []
        for _ in range(10):
            totals = rows[rng.integers(0, len(rows), size=(50, len(rows)))].sum(axis=1)
            samples.extend(totals[:, 0] / totals[:, 1])
        estimates.append(np.asarray(samples))
    return tuple(np.quantile(estimates[1] - estimates[0], [.025, .975]))


def _lab(db, limit: float, month: str) -> dict:
    sample = db.execute("""
        SELECT l.listing_id, l.price, count(*) AS pairs,
               count_if(m.before_available <> m.after_available) AS changed
        FROM matched m JOIN previous l USING (listing_id)
        WHERE l.price > 0 AND (? = '' OR strftime(m.stay_date, '%Y-%m') = ?)
        GROUP BY l.listing_id, l.price ORDER BY l.listing_id
    """, [month, month]).fetchdf()
    records = []
    for label, priced in (("All positive prices", sample), ("Price ceiling applied", sample[sample["price"] <= limit])):
        median = priced["price"].median()
        priced = priced.assign(cohort=np.where(priced["price"] <= median, 0, 1))
        groups = priced.groupby("cohort").agg(listings=("listing_id","count"), pairs=("pairs","sum"),
                                              changed=("changed","sum"))
        rates = (groups.changed / groups.pairs).to_dict()
        records.append((label, len(priced), median if pd.notna(median) else None,
                        rates.get(0), rates.get(1), _bootstrap(priced)))
    removed = list(sample.loc[sample["price"] > limit, ["listing_id","price","pairs"]]
                   .sort_values(["price","listing_id"], ascending=[False, True]).head(15).itertuples(index=False, name=None))
    return dict(records=records, removed=removed)


def _events(db, event: date) -> list[tuple]:
    controls = [event + timedelta(days=d) for d in (-14, -7, 7, 14)
                if event + timedelta(days=d) not in EVENTS]
    db.execute("CREATE TEMP TABLE event_dates (day DATE, event BOOLEAN)")
    db.executemany("INSERT INTO event_dates VALUES (?, ?)", [(event, True), *((day, False) for day in controls)])
    return db.execute("""
        WITH eligible AS (
            SELECT m.listing_id
            FROM matched m JOIN event_dates e ON (m.stay_date = e.day)
            GROUP BY m.listing_id
            HAVING count(*) = (SELECT count(*) FROM event_dates)
        )
        SELECT e.day, e.event, count(*), count_if(m.before_available AND NOT m.after_available),
               count_if(NOT m.before_available AND m.after_available)
        FROM matched m JOIN event_dates e ON (m.stay_date = e.day)
        JOIN eligible l USING (listing_id)
        GROUP BY e.day, e.event ORDER BY e.day
    """).fetchall()


def _anomalies(db) -> list[tuple]:
    return db.execute("""
        WITH changes AS (
            SELECT m.stay_date, l.host_id, count(*) AS pairs,
                   count_if(m.before_available <> m.after_available) AS changed
            FROM matched m JOIN previous l USING (listing_id) GROUP BY m.stay_date, l.host_id
        ), rollup AS (
            SELECT stay_date, sum(pairs) AS pairs, sum(changed) AS changed,
                   max(changed) FILTER (WHERE host_id > 0) AS largest_host
            FROM changes GROUP BY stay_date HAVING sum(pairs)>=100
        ), scored AS (
            SELECT *, changed::DOUBLE / pairs AS rate,
                   median(changed::DOUBLE / pairs) OVER (
                       PARTITION BY dayofweek(stay_date)
                       ORDER BY stay_date ROWS BETWEEN 4 PRECEDING AND 4 FOLLOWING
                   ) AS weekday_reference
            FROM rollup
        )
        SELECT *, rate-weekday_reference AS excess FROM scored
        ORDER BY excess DESC, stay_date LIMIT 10
    """).fetchall()


def _transit(db) -> dict | None:
    path = REFERENCE / "rail.csv"
    if not path.is_file():
        return None
    points = db.execute("""
        WITH stops AS (SELECT * FROM read_csv_auto(?) WHERE latitude IS NOT NULL AND longitude IS NOT NULL),
        locations AS (
            SELECT listing_id, price, latitude, longitude FROM current
            WHERE price > 0 AND latitude BETWEEN 40.7 AND 41.7 AND longitude BETWEEN 27.9 AND 30.1
        ), distances AS (
            SELECT l.listing_id, l.price, l.latitude, l.longitude,
              min(12742 * asin(sqrt(least(1.0,
                pow(sin(radians(s.latitude-l.latitude)/2),2) +
                cos(radians(l.latitude))*cos(radians(s.latitude))*
                pow(sin(radians(s.longitude-l.longitude)/2),2)
              )))) AS km
            FROM locations l CROSS JOIN stops s GROUP BY ALL
        )
        SELECT * FROM distances ORDER BY listing_id
    """, [str(path)]).fetchdf()
    if points.empty:
        return None
    points["distance"] = np.where(points.km <= .8, "Within 800 m", "Beyond 800 m")
    groups = points.groupby("distance")["price"].agg(["size","median"]).reset_index()
    return dict(groups=groups.itertuples(index=False, name=None), points=points)


def _cities(db, room: str) -> list[tuple]:
    if not ATHENS.is_file():
        return []
    results = []
    for city, connection in (("Istanbul", db), ("Athens", duckdb.connect(str(ATHENS), read_only=True))):
        try:
            row = connection.execute("""
                SELECT min(earlier), max(later), sum(pairs),
                       sum(pairs) FILTER (WHERE available), sum(changed) FILTER (WHERE available),
                       sum(pairs) FILTER (WHERE NOT available), sum(changed) FILTER (WHERE NOT available)
                FROM lead_counts
                WHERE later = ?::DATE AND lead_band IN (1,2)
                      AND (? = '' OR room_type = ?)
            """, ["2026-09-25" if city == "Istanbul" else "2026-09-22", room,room]).fetchone()
            if row[2]:
                results.append((city,*row))
        finally:
            if city == "Athens":
                connection.close()
    return results


def explore(path: Path, district: str, room: str, interval: str, month: str, event: date, limit: float) -> dict:
    if not path.is_file():
        raise DataError("Build the timeline first: python main.py timeline")
    try:
        with closing(duckdb.connect(str(path), read_only=True)) as db:
            intervals = db.execute("SELECT earlier, later FROM transitions ORDER BY later").fetchall()
            selected = next(((start,end) for start,end in intervals
                             if str(end) == (interval or str(intervals[-1][1]))), None)
            districts = [r[0] for r in db.execute("SELECT DISTINCT district FROM lead_counts ORDER BY 1").fetchall()]
            rooms = [r[0] for r in db.execute("SELECT DISTINCT room_type FROM lead_counts ORDER BY 1").fetchall()]
            if selected is None or (district and district not in districts) or (room and room not in rooms):
                raise InputError("Choose a valid district, room type and interval.")
            earlier,later = selected
            sources = db.execute("""
                SELECT snapshot_date, filename, sha256 FROM sources
                WHERE snapshot_date IN (?, ?) ORDER BY snapshot_date, filename
            """, [earlier, later]).fetchall()
            for day, name, digest in sources:
                if name != "listings.csv.gz":
                    continue
                try:
                    with (ISTANBUL / str(day) / name).open("rb") as file:
                        if file_digest(file, "sha256").hexdigest() != digest:
                            raise DataError("Listing source changed since publication. Run python main.py timeline.")
                except OSError as err:
                    raise DataError(f"Could not read the listing source for {day}.") from err
            market = _market(db,district,room,earlier,later)
            _matched(db,earlier,later,district,room)
            lab = _lab(db,limit,month)
            events = _events(db,event)
            holiday_reference = inference.holiday_reference(db, event, set(EVENTS))
            missing_sensitivity = inference.sensitivity(db, earlier, later, district, room)
            anomalies = _anomalies(db)
            evidence = db.execute("""
                SELECT m.listing_id, m.stay_date, m.before_available, m.after_available
                FROM matched m WHERE m.stay_date = ? AND m.before_available <> m.after_available
                ORDER BY m.listing_id LIMIT 6
            """, [anomalies[0][0] if anomalies else None]).fetchall()
            transit = _transit(db)
            cities = _cities(db, room)
    except duckdb.Error as error:
        raise DataError(f"Could not produce research report: {error}") from error
    return dict(intervals=intervals,districts=districts,rooms=rooms,earlier=earlier,later=later,market=market,lab=lab,
                events=events,anomalies=anomalies,evidence=evidence,transit=transit,cities=cities,event_source=EVENT_SOURCE,
                hicp_source=HICP_SOURCE,map_source=MAP_SOURCE,sources=sources,holiday_reference=holiday_reference,
                missing_sensitivity=missing_sensitivity)
