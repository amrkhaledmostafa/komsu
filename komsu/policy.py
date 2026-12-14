"""Athens registration-policy study with explicit evidence requirements."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
from pathlib import Path

import duckdb
import numpy as np
from shapely import contains_xy
from shapely.geometry import shape
from shapely.ops import unary_union

from .errors import DataError, InputError
from . import research

SOURCE = "https://www.aade.gr/sites/default/files/2025-07/e2049ada.pdf#page=3"
BOUNDARIES = "https://opendata.cityofathens.gr/dataset/gis-athens-26fc7f34-6439-11ee-88f1-0242ac120004"
POLICY_DATE = date(2025, 1, 1)
TREATED = (1, 2, 3)
PANEL = Path("out/athens-policy.json")
GEOMETRY = Path("data/raw/reference/athens-districts.geojson")


def build(output: Path = PANEL) -> dict:
    if not GEOMETRY.is_file():
        raise DataError("Official Athens district geometry is missing.")
    features = json.loads(GEOMETRY.read_text(encoding="utf-8"))["features"]
    geometry = {int(f["properties"]["no"]):shape(f["geometry"]) for f in features}
    if set(geometry) != set(range(1,8)):
        raise DataError("Expected the seven official Athens municipal communities.")
    affected = unary_union([geometry[k] for k in TREATED])
    neighbors = [k for k, polygon in geometry.items() if k not in TREATED and
                 polygon.boundary.intersection(affected.boundary).length > 0]

    by_date = {str(path.parent.name):path for folder in ("athens", "athens-policy")
               for path in Path("data/raw",folder).glob("*/listings.csv.gz")}
    rows = []
    with closing(duckdb.connect()) as db:
        for day, path in sorted(by_date.items()):
            if str(date.fromisoformat(day)) != day:
                raise DataError(f"Invalid Athens snapshot folder: {day}")
            data = db.execute(research.LISTING_FIELDS, [str(path)]).fetchdf()
            if data.listing_id.isna().any() or data.listing_id.duplicated().any():
                raise DataError(f"Invalid listing keys: {path}")
            district = np.zeros(len(data), dtype=np.int8)
            for key, polygon in geometry.items():
                inside = contains_xy(polygon, data.longitude.to_numpy(), data.latitude.to_numpy())
                if np.any(district[inside] != 0):
                    raise DataError("A listing matches overlapping municipal polygons.")
                district[inside] = key
            counts = np.bincount(district, minlength=8)
            rows.append(dict(date=day, counts=[int(n) for n in counts[1:]], unassigned=int(counts[0])))
    data = dict(rows=rows, neighbors=neighbors)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".part")
    temporary.write_text(json.dumps(data,indent=2),encoding="utf-8")
    temporary.replace(output)
    return data


def estimate(rows: list[dict], change: date, controls: tuple[int,...]) -> dict | None:
    before = [r for r in rows if date.fromisoformat(r["date"]) < change]
    after = [r for r in rows if date.fromisoformat(r["date"]) >= change]
    if len(before) < 2 or len(after) < 2:
        return None

    def difference(a, b):
        changes = np.array(b["counts"]) - np.array(a["counts"])
        return float(np.mean([changes[n-1] for n in TREATED]) -
                     np.mean([changes[n-1] for n in controls]))

    return dict(estimate=float(np.mean([difference(a,b) for a in before for b in after])),
                pretrend=difference(before[-2],before[-1]), before=len(before), after=len(after))


def explore(controls: tuple[int,...], placebo: date | None) -> dict:
    if not controls or not set(controls).issubset(set(range(4,8))) or len(set(controls)) != len(controls):
        raise InputError("Choose one or more distinct reference districts from 4 to 7.")
    if placebo and placebo >= POLICY_DATE:
        raise InputError("The placebo date must be earlier than the policy date.")
    if not PANEL.is_file():
        empty = dict(rows=[], neighbors=[])
    else:
        empty = json.loads(PANEL.read_text(encoding="utf-8"))
    rows = empty["rows"]
    before = [r for r in rows if date.fromisoformat(r["date"]) < POLICY_DATE]
    for row in rows:
        row["treated"] = sum(row["counts"][i-1] for i in TREATED)
        row["control"] = sum(row["counts"][i-1] for i in controls)
        row["nearby"] = sum(row["counts"][i-1] for i in empty["neighbors"])
    return dict(rows=rows, before_count=len(before), after_count=len(rows)-len(before),
                result=estimate(rows,POLICY_DATE,controls),
                placebo_result=estimate(before,placebo,controls) if placebo else None,
                neighbors=empty["neighbors"], controls=controls, placebo=placebo, policy_date=POLICY_DATE,
                source=SOURCE, boundaries=BOUNDARIES)
