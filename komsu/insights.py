"""Lead-time summaries and a chronological persistence backtest."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import duckdb

from .errors import DataError, InputError

BANDS = {0: "0–29 days", 1: "30–59 days", 2: "60–119 days", 3: "120–179 days", 4: "180+ days"}
BAND_SQL = """CASE WHEN {days} < 30 THEN 0 WHEN {days} < 60 THEN 1
                  WHEN {days} < 120 THEN 2 WHEN {days} < 180 THEN 3 ELSE 4 END"""


def initialize(db: duckdb.DuckDBPyConnection) -> None:
    db.execute("""
        CREATE TABLE lead_counts (
            earlier DATE, later DATE, district VARCHAR, room_type VARCHAR,
            lead_band INTEGER, feature_band INTEGER, available BOOLEAN, pairs BIGINT, changed BIGINT
        )
    """)


def summarize_interval(db: duckdb.DuckDBPyConnection, earlier, later) -> None:
    displayed = BAND_SQL.format(days="date_diff('day', b.snapshot_date, a.stay_date)")
    feature = BAND_SQL.format(days="date_diff('day', a.snapshot_date, a.stay_date)")
    db.execute(f"""
        INSERT INTO lead_counts
        SELECT a.snapshot_date, b.snapshot_date, coalesce(l.district, 'Unknown'),
               coalesce(l.room_type, 'Unknown'), {displayed}, {feature}, a.available,
               count(*), count_if(a.available <> b.available)
        FROM (SELECT * FROM observations WHERE snapshot_date = ?) a
        JOIN (SELECT * FROM observations WHERE snapshot_date = ?) b USING (listing_id, stay_date)
        JOIN (SELECT * FROM listing_snapshots WHERE snapshot_date = ?) l USING (listing_id)
        GROUP BY ALL
    """, [earlier, later, earlier])


def evaluate(db: duckdb.DuckDBPyConnection, cutoff=None, end=None, district='', room='') -> dict | None:
    periods = db.execute("SELECT DISTINCT earlier, later FROM lead_counts ORDER BY later").fetchall()
    if len(periods) < 2:
        return None
    cutoff, end = (cutoff, end) if cutoff else periods[-1]
    training_rows, training_changed = db.execute("""
        SELECT sum(pairs), sum(changed) FROM lead_counts WHERE later <= ?
    """, [cutoff]).fetchone()
    if not training_rows:
        return None
    threshold = training_changed / training_rows
    groups = db.execute("""
        WITH training AS (
            SELECT * FROM lead_counts WHERE later <= $cutoff
        ), by_state AS (
            SELECT available, sum(changed)::DOUBLE / sum(pairs) AS probability
            FROM training GROUP BY available
        ), by_feature AS (
            SELECT available, feature_band, room_type, sum(changed) AS changed, sum(pairs) AS pairs
            FROM training GROUP BY ALL
        )
        SELECT sum(h.pairs), sum(h.changed),
               coalesce((f.changed + 500 * s.probability) / (f.pairs + 500),
                            s.probability, $threshold) AS probability,
               coalesce(s.probability, $threshold) AS state_probability
        FROM lead_counts h
        LEFT JOIN by_state s USING (available)
        LEFT JOIN by_feature f USING (available, feature_band, room_type)
        WHERE h.earlier = $cutoff AND h.later = $end
          AND ($district = '' OR h.district = $district) AND ($room = '' OR h.room_type = $room)
        GROUP BY 3, 4
    """, {"cutoff": cutoff, "end": end, "threshold": threshold, "district": district, "room": room}).fetchall()
    total = sum(n for n, _, _, _ in groups)
    changed = sum(k for _, k, _, _ in groups)
    if not total:
        return None
    model_brier = sum(k*(1-p)**2 + (n-k)*p**2 for n,k,p,_ in groups) / total
    state_brier = sum(k*(1-q)**2 + (n-k)*q**2 for n,k,_,q in groups) / total
    cutoffs = []
    for limit in sorted({threshold, .05, .10, .15, .20, .25, .30, .40, .50, .60}):
        flagged = sum(n for n, _, p, _ in groups if p >= limit)
        found = sum(k for _, k, p, _ in groups if p >= limit)
        cutoffs.append((limit, flagged, found / changed if changed else None, found / flagged if flagged else None))
    calibration = []
    for band in range(10):
        members = [(n,k,p) for n,k,p,_ in groups if min(int(p*10), 9) == band]
        count = sum(n for n, _, _ in members)
        if count:
            calibration.append((count, sum(n*p for n,_,p in members)/count, sum(k for _,k,_ in members)/count))
    _, flagged, recall, precision = next(row for row in cutoffs if row[0] == threshold)
    return dict(cutoff=cutoff, end=end, training_rows=training_rows, threshold=threshold, total=total,
                changed=changed, model_brier=model_brier, baseline_brier=changed / total, state_brier=state_brier,
                model_recall=recall, model_precision=precision, flagged=flagged,
                cutoffs=cutoffs, calibration=calibration)


def explore(path: Path, district: str, room: str, interval: str) -> dict:
    if not path.is_file():
        raise DataError("Build the timeline first: python main.py timeline")
    try:
        with closing(duckdb.connect(str(path), read_only=True)) as db:
            intervals = db.execute("SELECT earlier, later FROM transitions ORDER BY later").fetchall()
            districts = [r[0] for r in db.execute("SELECT DISTINCT district FROM lead_counts ORDER BY district").fetchall()]
            rooms = [r[0] for r in db.execute("SELECT DISTINCT room_type FROM lead_counts ORDER BY room_type").fetchall()]
            if district and district not in districts:
                raise InputError("Unknown district.")
            if room and room not in rooms:
                raise InputError("Unknown room type.")
            selected = interval or str(intervals[-1][1])
            if selected not in {str(later) for _, later in intervals}:
                raise InputError("Unknown snapshot interval.")
            rows = db.execute("""
                SELECT lead_band, sum(pairs), sum(changed),
                       coalesce(sum(pairs) FILTER (WHERE available), 0),
                       coalesce(sum(changed) FILTER (WHERE available), 0)
                FROM lead_counts
                WHERE later = ?::DATE AND (? = '' OR district = ?) AND (? = '' OR room_type = ?)
                GROUP BY lead_band ORDER BY lead_band
            """, [selected, district, district, room, room]).fetchall()
            folds = [result for start, stop in intervals[1:]
                     if (result := evaluate(db, start, stop)) is not None]
            model = folds[-1] if folds else None
            segment = (evaluate(db, model["cutoff"], model["end"], district, room)
                       if model and (district or room) else None)
    except duckdb.Error as error:
        raise DataError("Could not read lead-time results. Rebuild with python main.py timeline.") from error
    return dict(intervals=intervals, districts=districts, rooms=rooms, selected=selected, bands=BANDS,
                rows=rows, model=model, folds=folds, segment=segment)
