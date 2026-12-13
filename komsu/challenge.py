"""Sealed forecasts and outcome-only grading for prospective and blind challenges."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import duckdb

from . import insights, snapshots, timeline
from .errors import DataError

ROOT = Path("out/challenges")
MODEL = "state-room-lead-v1"


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def freeze(city: str, baseline: date, source: Path, training: Path, root: Path,
           target: date | None = None) -> Path:
    """Fit with past outcomes only; write forecasts and their commitment before grading."""
    if target is not None and target <= baseline:
        raise DataError("Reveal date must follow the baseline snapshot date.")
    if not training.is_file():
        raise DataError(f"Training timeline missing: {training}")
    training_digest = _digest(training)
    root.mkdir(parents=True, exist_ok=True)
    label = "-".join(city.casefold().split())
    if not label or not label.replace("-", "").isascii() or not label.replace("-", "").isalnum():
        raise DataError("Use an ASCII city label with letters, spaces, or hyphens.")
    output = root / f"{label}-{baseline}-{uuid4().hex[:8]}"
    calendar, listings = (source / name for name in ("calendar.csv.gz", "listings.csv.gz"))
    if not calendar.is_file() or not listings.is_file():
        raise DataError("Both baseline calendar.csv.gz and listings.csv.gz are required.")
    with TemporaryDirectory(dir=root) as temporary:
        bundle = Path(temporary) / "bundle"
        bundle.mkdir()
        prediction = bundle / "predictions.parquet"
        try:
            with closing(duckdb.connect(str(training), read_only=True)) as db:
                snapshots.load_snapshot(db, "origin", calendar, listings)
                history = db.execute("""
                    SELECT count(DISTINCT later), min(earlier), max(later), sum(pairs),
                           sum(changed)::DOUBLE / nullif(sum(pairs),0)
                    FROM lead_counts WHERE later <= ?
                """, [baseline]).fetchone()
                if not history[0] or not history[3]:
                    raise DataError("No training transition ending on or before this baseline.")
                feature_band = insights.BAND_SQL.format(days="date_diff('day', $baseline, c.stay_date)")
                db.execute(f"""
                    CREATE TEMP TABLE forecast AS
                    WITH training AS (SELECT * FROM lead_counts WHERE later <= $baseline),
                    prior AS (
                        SELECT available, sum(changed)::DOUBLE/sum(pairs) AS probability
                        FROM training GROUP BY available
                    ), fit AS (
                        SELECT available, feature_band, room_type, sum(changed) AS changes, sum(pairs) AS pairs
                        FROM training GROUP BY ALL
                    )
                    SELECT c.listing_id, c.stay_date, c.available AS initial_available,
                           coalesce(p.probability,$overall) AS baseline_probability,
                           coalesce((f.changes + 500 * p.probability) / (f.pairs + 500),
                                    p.probability,$overall) AS probability
                    FROM calendar_origin c JOIN listings_origin l USING (listing_id)
                    LEFT JOIN prior p USING (available)
                    LEFT JOIN fit f ON c.available = f.available AND {feature_band} = f.feature_band
                        AND coalesce(l.room_type, 'Unknown') = f.room_type
                    WHERE date_diff('day', $baseline, c.stay_date) BETWEEN 90 AND 240
                    ORDER BY c.listing_id, c.stay_date
                """, {"baseline": baseline, "overall": history[4]})
                rows = db.execute("SELECT count(*) FROM forecast").fetchone()[0]
                if not rows:
                    raise DataError("No eligible listing-nights 90 to 240 days after the baseline.")
                db.execute("COPY forecast TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(prediction)])
        except duckdb.Error as err:
            raise DataError(f"Could not freeze challenge: {err}") from err
        if _digest(training) != training_digest:
            raise DataError("Training database changed while forecasts were being sealed. Retry the freeze.")
        _json(bundle / "manifest.json", dict(city=city, baseline=str(baseline),
              target=str(target) if target else None, mode="blind" if target else "prospective",
              created_at=datetime.now(timezone.utc).isoformat(), rows=rows, model=MODEL,
              training_start=str(history[1]), training_end=str(history[2]), training_intervals=history[0],
              training_records=history[3], threshold=history[4], lead_days=[90,240],
              prediction_sha256=_digest(prediction), training_database_sha256=training_digest,
              baseline_sources={p.name:_digest(p) for p in (calendar,listings)}))
        seal = _digest(bundle / "manifest.json")
        (bundle / "seal.txt").write_text(seal + "\n", encoding="ascii")
        bundle.rename(output)
    return output


def read_seal(bundle: Path, expected: str | None = None) -> dict:
    try:
        saved = (bundle / "seal.txt").read_text(encoding="ascii").strip()
        pinned = saved if expected is None else expected.strip().lower()
        if saved != pinned or _digest(bundle / "manifest.json") != pinned:
            raise DataError("Challenge manifest does not match the supplied seal.")
        data = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        if _digest(bundle / "predictions.parquet") != data["prediction_sha256"]:
            raise DataError("Predictions do not match the committed fingerprint.")
    except (OSError, ValueError) as error:
        raise DataError("Challenge bundle is incomplete or unreadable.") from error
    return data


def grade(bundle: Path, outcome: Path, reveal: date, expected: str) -> dict:
    """Verify the commitment and score observed outcomes on the forecasted keys."""
    manifest = read_seal(bundle, expected)
    if reveal <= date.fromisoformat(manifest["baseline"]) or (
        manifest["target"] and str(reveal) != manifest["target"]
    ):
        raise DataError("Reveal date does not match the challenge protocol.")
    calendar, listings = (outcome / name for name in ("calendar.csv.gz", "listings.csv.gz"))
    if not calendar.is_file() or not listings.is_file():
        raise DataError("Both reveal calendar.csv.gz and listings.csv.gz are required.")
    if (bundle / "report.json").exists():
        raise DataError("This challenge already has a published result.")
    with closing(duckdb.connect()) as db:
        try:
            snapshots.load_snapshot(db, "reveal", calendar, listings)
            counts = db.execute("""
                WITH graded AS (
                  SELECT p.*, p.initial_available <> c.available AS changed
                  FROM read_parquet(?) p JOIN calendar_reveal c USING (listing_id, stay_date)
                  JOIN listings_reveal l USING (listing_id)
                )
                SELECT count(*), count_if(changed), avg(pow(probability - changed::INTEGER,2)),
                       avg(pow(baseline_probability - changed::INTEGER,2)), avg(changed::INTEGER),
                       count_if(probability >= ?), count_if(changed AND probability >= ?)
                FROM graded
            """, [str(bundle / "predictions.parquet"), manifest["threshold"], manifest["threshold"]]).fetchone()
        except duckdb.Error as error:
            raise DataError(f"Could not grade challenge: {error}") from error
    observed, changed, model, historical, persistence, flagged, correct = counts
    if not observed:
        raise DataError("No outcome rows match the sealed forecasts.")
    result = dict(revealed=str(reveal), scored=observed, unobserved=manifest["rows"]-observed,
                  changed=changed, model_brier=model, historical_brier=historical, persistence_brier=persistence,
                  flagged=flagged, recall=correct/changed if changed else None,
                  precision=correct/flagged if flagged else None, seal=expected,
                  outcome_sources={p.name:_digest(p) for p in (calendar,listings)})
    with (bundle / "report.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, sort_keys=True)
    return result


def list_bundles(root: Path = ROOT) -> list[dict]:
    if not root.is_dir():
        return []
    result = []
    for bundle in sorted(root.iterdir()):
        if not bundle.is_dir() or not (bundle / "seal.txt").is_file():
            continue
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        seal = (bundle / "seal.txt").read_text(encoding="ascii").strip()
        score = bundle / "report.json"
        result.append(dict(name=bundle.name, manifest=manifest, seal=seal,
                           report=json.loads(score.read_text(encoding="utf-8")) if score.is_file() else None))
    return result


def grade_prospective(raw: Path, archive: Path, root: Path = ROOT, city: str = "Istanbul") -> list[str]:
    days = timeline.snapshot_dates(raw)
    with closing(duckdb.connect(str(archive), read_only=True)) as db:
        published = {row[0] for row in db.execute("SELECT snapshot_date FROM inventory").fetchall()}
    graded = []
    for entry in list_bundles(root):
        manifest = entry["manifest"]
        if entry["report"] or manifest["mode"] != "prospective" or manifest["city"].casefold() != city.casefold():
            continue
        baseline = date.fromisoformat(manifest["baseline"])
        first = next((day for day in days if day > baseline and day in published), None)
        if first:
            grade(root / entry["name"], raw / str(first), first, entry["seal"])
            graded.append(entry["name"])
    return graded
