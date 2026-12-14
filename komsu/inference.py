"""Holiday reference windows and missing-observation sensitivity."""
from __future__ import annotations

from datetime import date, timedelta


CONTROL_OFFSETS = (-14, -7, 0, 7, 14)
PLACEBO_RADIUS_WEEKS = 12
MIN_LISTINGS = 10


def holiday_reference(db, event: date, holidays: set[date]) -> dict:
    """Compare an actual event with nearby same-weekday reference windows."""
    first, last = db.execute("SELECT min(stay_date), max(stay_date) FROM matched").fetchone()
    if first is None:
        return dict(actual=None, reference=[], extreme=None)

    windows = []
    for week in range(-PLACEBO_RADIUS_WEEKS, PLACEBO_RADIUS_WEEKS + 1):
        center = event + timedelta(weeks=week)
        days = [center + timedelta(days=offset) for offset in CONTROL_OFFSETS]
        allowed = {event} if center == event else set()
        if days[0] >= first and days[-1] <= last and not (set(days) & (holidays - allowed)):
            windows.extend((center, day, day == center) for day in days)
    if not windows:
        return dict(actual=None, reference=[], extreme=None)

    db.execute("CREATE OR REPLACE TEMP TABLE holiday_windows (center DATE, day DATE, is_center BOOLEAN)")
    db.executemany("INSERT INTO holiday_windows VALUES (?, ?, ?)", windows)
    scored = db.execute("""
        WITH cohort AS (
            SELECT w.center, m.listing_id
            FROM matched m JOIN holiday_windows w ON m.stay_date = w.day
            GROUP BY w.center, m.listing_id
            HAVING count(*) = ?
        ), scores AS (
            SELECT w.center, count(DISTINCT m.listing_id) AS listings,
                   avg(CAST(NOT after_available AS INTEGER) - CAST(NOT before_available AS INTEGER))
                       FILTER (WHERE w.is_center) AS center_change,
                   avg(CAST(NOT after_available AS INTEGER) - CAST(NOT before_available AS INTEGER))
                       FILTER (WHERE NOT w.is_center) AS control_change
            FROM matched m JOIN holiday_windows w ON m.stay_date = w.day
            JOIN cohort c ON c.center = w.center AND c.listing_id = m.listing_id
            GROUP BY w.center
        )
        SELECT center, listings, center_change, control_change, center_change-control_change AS gap
        FROM scores WHERE listings >= ? ORDER BY center
    """, [len(CONTROL_OFFSETS), MIN_LISTINGS]).fetchall()
    actual = next((row for row in scored if row[0] == event), None)
    reference = [row for row in scored if row[0] != event]
    extreme = sum(abs(row[4]) >= abs(actual[4]) - 1e-12 for row in reference) if actual else None
    return dict(actual=actual, reference=reference, extreme=extreme)


def bounds(matched: int, earlier_only: int, later_only: int, closed_before: int, closed_after: int) -> dict:
    """Return exact extremes over all possible assignments to missing binary states."""
    total = matched + earlier_only + later_only
    base = closed_after - closed_before
    return dict(matched=matched, earlier_only=earlier_only, later_only=later_only,
                total=total, base=base, tie=-base,
                lower=(base - later_only)/total if total else None,
                upper=(base + earlier_only)/total if total else None)


def sensitivity(db, earlier: date, later: date, district: str, room: str) -> dict:
    """Analyze the union of listing-nights within the two calendars' common stay dates."""
    totals = db.execute("""
        WITH coverage AS (
            SELECT greatest(b.first_stay, a.first_stay) AS first_stay,
                   least(b.last_stay, a.last_stay) AS last_stay
            FROM inventory b CROSS JOIN inventory a
            WHERE b.snapshot_date = $earlier AND a.snapshot_date = $later
        ), scope AS (
            SELECT listing_id
            FROM (SELECT * FROM listing_snapshots WHERE snapshot_date = $earlier) b
            FULL JOIN (SELECT * FROM listing_snapshots WHERE snapshot_date = $later) a USING (listing_id)
            WHERE ($district = '' OR $district = CASE WHEN b.listing_id IS NOT NULL THEN b.district ELSE a.district END)
              AND ($room = '' OR $room = CASE WHEN b.listing_id IS NOT NULL THEN b.room_type ELSE a.room_type END)
        ), old_calendar AS (
            SELECT o.listing_id, o.stay_date, o.available FROM observations o JOIN scope USING (listing_id)
            CROSS JOIN coverage c WHERE snapshot_date = $earlier AND stay_date BETWEEN c.first_stay AND c.last_stay
        ), new_calendar AS (
            SELECT o.listing_id, o.stay_date, o.available FROM observations o JOIN scope USING (listing_id)
            CROSS JOIN coverage c WHERE snapshot_date = $later AND stay_date BETWEEN c.first_stay AND c.last_stay
        )
        SELECT count_if(b.available IS NOT NULL AND a.available IS NOT NULL),
               count_if(b.available IS NOT NULL AND a.available IS NULL),
               count_if(b.available IS NULL AND a.available IS NOT NULL),
               count_if(NOT b.available), count_if(NOT a.available),
               count_if(NOT b.available AND a.available IS NOT NULL),
               count_if(NOT a.available AND b.available IS NOT NULL)
        FROM old_calendar b FULL JOIN new_calendar a USING (listing_id, stay_date)
    """, dict(earlier=earlier, later=later, district=district, room=room)).fetchone()
    result = bounds(*totals[:5])
    result["matched_gap"] = (totals[6] - totals[5]) / totals[0] if totals[0] else None
    return result
