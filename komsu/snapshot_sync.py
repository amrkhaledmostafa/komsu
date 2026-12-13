"""Refresh Istanbul's timeline when Inside Airbnb publishes a new snapshot."""
from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path
import re
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import duckdb

from . import timeline
from .errors import DataError

CATALOG = "https://insideairbnb.com/get-the-data/"
SOURCE = "https://data.insideairbnb.com/turkey/marmara/istanbul"
ATHENS_SOURCE = "https://data.insideairbnb.com/greece/attica/athens"
FILES = ("calendar.csv.gz", "listings.csv.gz")


def latest_public_date(source: str = SOURCE) -> date:
    with urlopen(CATALOG, timeout=60) as response:
        page = response.read().decode("utf-8")
    found = re.findall(re.escape(source) + r"/(\d{4}-\d{2}-\d{2})/data/calendar\.csv\.gz", page)
    if not found:
        raise DataError("No matching city calendar link was found in the public catalog.")
    return max(date.fromisoformat(day) for day in found)


def refresh(root: Path, output: Path, source: str = SOURCE) -> str:
    latest = latest_public_date(source) if source != SOURCE else latest_public_date()
    root.mkdir(parents=True, exist_ok=True)
    destination = root / str(latest)
    if destination.exists():
        if output.is_file():
            try:
                with closing(duckdb.connect(str(output), read_only=True)) as db:
                    published = [row[0] for row in db.execute(
                        "SELECT snapshot_date FROM inventory ORDER BY snapshot_date"
                    ).fetchall()]
                    has_insights = db.execute(
                        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'lead_counts'"
                    ).fetchone()[0]
                if has_insights and published == timeline.snapshot_dates(root):
                    return f"Up to date. Latest public snapshot: {latest}."
            except duckdb.Error as error:
                raise DataError("Could not inspect the published timeline.") from error
        count, observations, complete = timeline.build(root, output)
    else:
        with TemporaryDirectory(prefix="snapshot-download-", dir=root) as directory:
            staged = Path(directory)
            payload = staged / "payload"
            payload.mkdir()
            for name in FILES:
                with urlopen(f"{source}/{latest}/data/{name}", timeout=120) as response, (payload / name).open("wb") as file:
                    copyfileobj(response, file, 1024 * 1024)
            payload.rename(destination)
            try:
                count, observations, complete = timeline.build(root, output)
            except BaseException:
                destination.rename(payload)
                raise
    return f"Published {count} snapshots including {latest}: {observations:,} observations, {complete:,} complete histories."
