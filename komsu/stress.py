"""Find a minimal set of hosts that reverses a price-cohort comparison."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import duckdb
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from . import research
from .errors import DataError, InputError

MIN_LISTINGS = 10


def solve(hosts: list[tuple], listing_total: int, nights: int, unavailable: int, other_nights: int,
          other_unavailable: int, draws: int = 500) -> dict:
    """Minimize removed hosts with the comparison group's rate held fixed."""
    gap = unavailable * other_nights - other_unavailable * nights
    capacity = listing_total - MIN_LISTINGS
    weights = [closed * other_nights - other_unavailable * count for _, _, count, closed in hosts]
    eligible = [i for i, weight in enumerate(weights) if weight > 0 and hosts[i][1] <= capacity]
    ranked = sorted(eligible, key=lambda i: (-weights[i], hosts[i][0]))
    if gap <= 0 or not ranked or sum(weights[i] for i in ranked) <= gap:
        return dict(removed=[], status="No strict reversal", valid_draws=0)

    running = 0
    chosen = []
    for i in ranked:
        running += weights[i]
        chosen.append(i)
        if running > gap:
            break
    if sum(hosts[i][1] for i in chosen) > capacity:
        # Retaining ten listings is a second constraint. Solve the exact-cardinality
        # integer problem when the unconstrained maximum-weight prefix is invalid.
        scale = max(1, max(weights[i] for i in ranked) / 1e12)
        result = milp(np.ones(len(ranked)), integrality=np.ones(len(ranked)),
                      bounds=Bounds(0, 1),
                      constraints=LinearConstraint(
                          [[weights[i]/scale for i in ranked], [hosts[i][1] for i in ranked]],
                          [(gap + 1)/scale, -np.inf], [np.inf, capacity]),
                      options={"time_limit": 5, "mip_rel_gap": 0})
        if result.status == 2:
            return dict(removed=[], status="No feasible reversal", valid_draws=0)
        if not result.success:
            return dict(removed=[], status="Minimum could not be certified within the solver limit", valid_draws=0)
        chosen = [i for i, selected in zip(ranked, result.x) if selected > .5]
        if sum(weights[i] for i in chosen) <= gap or sum(hosts[i][1] for i in chosen) > capacity:
            return dict(removed=[], status="Minimum could not be certified at the numeric tolerance", valid_draws=0)

    rng = np.random.default_rng(203)
    valid = reversals = 0
    for _ in range(draws):
        sample = rng.choice(len(hosts), len(chosen), replace=False)
        if sum(hosts[i][1] for i in sample) <= capacity:
            valid += 1
            reversals += sum(weights[i] for i in sample) > gap
    removed = [hosts[i] for i in chosen]
    remaining_nights = nights - sum(row[2] for row in removed)
    rate = (unavailable - sum(row[3] for row in removed)) / remaining_nights
    return dict(removed=removed, status="Minimum certified", after_rate=rate, random_reversals=reversals,
                valid_draws=valid, draws=draws)


def explore(path: Path, district: str, room: str, month: str) -> dict:
    if not path.is_file():
        raise DataError("Build the timeline first: python main.py timeline.")
    try:
        with closing(duckdb.connect(str(path), read_only=True)) as db:
            earlier, later = db.execute("SELECT earlier, later FROM transitions ORDER BY later DESC LIMIT 1").fetchone()
            districts = [r[0] for r in db.execute(
                "SELECT DISTINCT district FROM listing_snapshots WHERE district IS NOT NULL ORDER BY 1"
            ).fetchall()]
            rooms = [r[0] for r in db.execute(
                "SELECT DISTINCT room_type FROM listing_snapshots WHERE room_type IS NOT NULL ORDER BY 1"
            ).fetchall()]
            if district not in districts or room not in rooms:
                raise InputError("Select a district and room type.")
            period = month or str(later)[:7]
            source = research.ISTANBUL / str(earlier) / "listings.csv.gz"
            listings_query = research.LISTING_FIELDS.replace("read_csv(?,", "read_csv($source,")
            groups = db.execute(f"""
                WITH prior AS ({listings_query}), listing_metrics AS (
                  SELECT a.listing_id, l.host_id, l.price, count(*) AS nights, count_if(NOT b.available) AS closed
                  FROM (SELECT * FROM observations WHERE snapshot_date = $earlier) a
                  JOIN (SELECT * FROM observations WHERE snapshot_date = $later) b USING (listing_id, stay_date)
                  JOIN prior l USING (listing_id)
                  WHERE l.price > 0 AND l.district = $district AND l.room_type = $room
                    AND strftime(a.stay_date, '%Y-%m') = $period
                  GROUP BY ALL
                ), cohorts AS (
                  SELECT host_id, CASE WHEN price <= median(price) OVER () THEN 'Lower price' ELSE 'Higher price' END cohort,
                         nights, closed
                  FROM listing_metrics
                )
                SELECT cohort, host_id, count(*), sum(nights), sum(closed)
                FROM cohorts GROUP BY cohort, host_id ORDER BY cohort, host_id
            """, {"source":str(source), "earlier":earlier, "later":later, "district":district, "room":room,"period":period}).fetchall()
    except duckdb.Error as err:
        raise DataError(f"Could not compute host stress test: {err}") from err
    totals = []
    for name in ("Lower price", "Higher price"):
        rows = [r for r in groups if r[0] == name]
        if rows:
            listings, nights, closed = (sum(r[i] for r in rows) for i in (2,3,4))
            totals.append((name,listings,nights,closed,closed/nights))
    result = None
    if len(totals) == 2 and min(row[1] for row in totals) >= MIN_LISTINGS:
        higher, other = sorted(totals,key=lambda row: row[-1],reverse=True)
        hosts = [r[1:] for r in groups if r[0] == higher[0] and r[1] and r[1] > 0]
        result = solve(hosts,*higher[1:4],other[2],other[3])
        result.update(cohort=higher[0], other_rate=other[-1])
    return dict(earlier=earlier,later=later,districts=districts,rooms=rooms,month=period,totals=totals,result=result)
