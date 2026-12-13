"""Explore a sealed Istanbul forecast by stay date and listing."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import duckdb

from . import challenge
from .errors import DataError, InputError


def explore(timeline_path: Path, district: str, room: str, stay: date | None,
            listing_id: int | None, root: Path = challenge.ROOT) -> dict:
    bundles = [row for row in challenge.list_bundles(root)
               if row["manifest"]["city"].casefold() == "istanbul" and row["manifest"]["mode"] == "prospective"]
    if not bundles or not timeline_path.is_file():
        raise DataError("Publish the Istanbul timeline and freeze a forecast before opening this page.")
    entry = max(bundles, key=lambda row: (row["manifest"]["baseline"], row["manifest"]["created_at"]))
    bundle = root / entry["name"]
    manifest = challenge.read_seal(bundle, entry["seal"])
    baseline = date.fromisoformat(manifest["baseline"])
    if stay is None:
        stay = baseline + timedelta(days=manifest["lead_days"][0])
    predictions = str(bundle / "predictions.parquet")
    try:
        with closing(duckdb.connect(str(timeline_path), read_only=True)) as db:
            districts = [r[0] for r in db.execute("""
                SELECT DISTINCT district FROM listing_snapshots
                WHERE snapshot_date = ? AND district IS NOT NULL ORDER BY district
            """, [baseline]).fetchall()]
            rooms = [r[0] for r in db.execute("""
                SELECT DISTINCT room_type FROM listing_snapshots
                WHERE snapshot_date = ? AND room_type IS NOT NULL ORDER BY room_type
            """, [baseline]).fetchall()]
            if (district and district not in districts) or (room and room not in rooms):
                raise InputError("Choose a district and room type present in the sealed baseline.")
            scope = [baseline, district, district, room, room]
            coverage = db.execute("""
                SELECT date_trunc('month', o.stay_date)::DATE, count(*), count_if(NOT o.available)
                FROM observations o JOIN listing_snapshots l USING (snapshot_date, listing_id)
                WHERE o.snapshot_date = ? AND (? = '' OR l.district = ?) AND (? = '' OR l.room_type = ?)
                  AND o.stay_date BETWEEN ? AND ?
                GROUP BY 1 ORDER BY 1
            """, [*scope, baseline, baseline + timedelta(days=364)]).fetchall()
            totals = db.execute("""
                SELECT count(*), count_if(p.initial_available),
                       avg(p.probability) FILTER (WHERE p.initial_available),
                       avg(p.probability) FILTER (WHERE NOT p.initial_available),
                       min(p.listing_id)
                FROM read_parquet(?) p JOIN listing_snapshots l USING (listing_id)
                WHERE l.snapshot_date = ? AND (? = '' OR l.district = ?) AND (? = '' OR l.room_type = ?)
                  AND p.stay_date = ?
            """, [predictions, *scope, stay]).fetchone()
            identifier = listing_id if listing_id is not None else totals[4]
            record = db.execute("""
                SELECT p.listing_id, p.initial_available, p.probability,
                       p.baseline_probability, l.district, l.room_type
                FROM read_parquet(?) p JOIN listing_snapshots l USING (listing_id)
                WHERE l.snapshot_date = ? AND p.listing_id = ? AND p.stay_date = ?
            """, [predictions, baseline, identifier, stay]).fetchone()
    except duckdb.Error as error:
        raise DataError("Could not read the forecast or its baseline metadata.") from error

    return dict(baseline=baseline, districts=districts, rooms=rooms, coverage=coverage,
                stay=stay, totals=totals, listing_id=identifier, record=record,
                window_start=baseline+timedelta(days=manifest["lead_days"][0]),
                window_end=baseline+timedelta(days=manifest["lead_days"][1]),
                seal=entry["seal"], report=entry["report"])
