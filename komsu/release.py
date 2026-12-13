"""Verify the frozen teaching release independently of the live dashboard."""
from __future__ import annotations

from contextlib import closing
import json
from hashlib import file_digest
from datetime import date
from math import isclose
from os import link
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

import duckdb

from . import calendar, cleaning, database, inference, insights, pipeline, research, snapshots, timeline
from .errors import DataError

MANIFEST = Path("release-reference.json")
REPORT = Path("out/release-verification.json")


def _verify_files(sources: dict[str, str]) -> None:
    for filename, expected in sources.items():
        path = Path(filename)
        if not path.is_file():
            raise DataError(f"Release source is absent: {path}")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise DataError(f"Release source fingerprint differs: {path}")


def _stage(sources: dict[str, str], base: Path, destination: Path) -> None:
    for filename in sources:
        path = Path(filename)
        if not path.is_relative_to(base):
            continue
        target = destination / path.relative_to(base)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            link(path, target)
        except OSError:
            copy2(path, target)


def _rebuild(directory: Path, manifest: dict) -> dict:
    import read_parquet

    legacy = directory / "legacy.sqlite"
    parquet = directory / "calendar.parquet"
    parts = directory / "calendar-batches"
    run = pipeline.run(cleaning.RAW_FILE, legacy, fresh=True,
                       folder=directory / "checkpoints", calendar_parts=parts)
    batches = calendar.to_parquet(calendar.CALENDAR_CSV, parquet, parts)
    ids = database.read(legacy, "SELECT id FROM listings WHERE active = 1")["id"].tolist()
    nightly = read_parquet.load(parquet, ids, None, None)
    legacy_metrics = dict(listings=int(run["stats"]["rows_kept"]), quality_checks=int(run["stats"]["checks_passed"]),
                          calendar_rows=int(batches["rows_kept"].sum()), monthly_rows=len(read_parquet.monthly(nightly)),
                          listing_month_rows=len(read_parquet.per_listing(nightly)))
    del nightly

    results = {"legacy": legacy_metrics}
    for city, sources in (("istanbul", snapshots.RAW), ("athens", Path("data/raw/athens"))):
        staged = directory / f"{city}-input"
        _stage(manifest["sources"], sources, staged)
        built = directory / f"{city}.duckdb"
        date_count, observations, complete = timeline.build(staged, built)
        archive = timeline.explore(built, None, None)
        results[city] = dict(snapshots=date_count, observations=observations, complete_histories=complete,
                             transitions=[list(row[2:]) for row in archive["transitions"]])
        if city == "istanbul":
            results["forecast"] = [[fold["state_brier"], fold["model_brier"], fold["total"]]
                                  for fold in insights.explore(built, "", "", "")["folds"]]
            with closing(duckdb.connect(str(built), read_only=True)) as db:
                earlier, later = snapshots.EARLIER, snapshots.LATER
                db.execute("""
                    CREATE TEMP TABLE previous AS SELECT listing_id, district, room_type
                    FROM listing_snapshots WHERE snapshot_date = ? AND district = 'Fatih'
                      AND room_type = 'Entire home/apt'
                """, [earlier])
                research._matched(db, earlier, later, "Fatih", "Entire home/apt")
                event = inference.holiday_reference(db, date(2026, 10, 29), set(research.EVENTS))
                limits = inference.sensitivity(db, earlier, later, "Fatih", "Entire home/apt")
                results["research_example"] = {
                    "holiday_gap": event["actual"][4], "eligible_references": len(event["reference"]),
                    "at_least_as_extreme": event["extreme"], "matched_gap": limits["matched_gap"],
                    "missing_lower": limits["lower"], "missing_upper": limits["upper"],
                }
            pair = directory / "snapshot-pair.duckdb"
            snapshots.build(staged, pair, snapshots.EARLIER, snapshots.LATER)
            view = snapshots.explorer(pair, "", None, None)["monthly"]
            results["pair_comparison"] = [int(view[key].sum())
                                          for key in ("pairs", "became_unavailable", "became_available")]
    return results


def _check(actual, expected, path="results") -> list[str]:
    if isinstance(expected, dict) and isinstance(actual, dict) and set(actual) == set(expected):
        return [issue for key in expected for issue in _check(actual[key], expected[key], f"{path}.{key}")]
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [issue for i,(left,right) in enumerate(zip(actual,expected)) for issue in _check(left,right,f"{path}[{i}]")]
    if isinstance(expected, float):
        equal = isinstance(actual, (int, float)) and isclose(actual, expected, rel_tol=0, abs_tol=1e-7)
    else:
        equal = actual == expected
    return [] if equal else [f"{path}: expected {expected}, got {actual}"]


def verify() -> dict:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    report = dict(version=manifest["version"], inputs=len(manifest["sources"]), status="Failed")
    try:
        _verify_files(manifest["sources"])
        with TemporaryDirectory(prefix="verify-release-", dir=REPORT.parent) as temporary:
            actual = _rebuild(Path(temporary), manifest)
        report["actual"] = actual
        issues = _check(actual, manifest["results"])
        if issues:
            raise DataError("; ".join(issues))
        report["status"] = "Verified"
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
