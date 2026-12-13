"""Benchmark equivalent DuckDB and pandas queries in separate processes."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import time

import duckdb
import numpy as np
import pandas as pd
import psutil

from . import snapshots

OUTPUT = Path("out/research-quality.json")
START, STOP = "2026-06-30", "2026-09-25"


def _sources(day: str) -> tuple[Path, Path]:
    folder = snapshots.RAW / day
    return folder / "calendar.csv.gz", folder / "listings.csv.gz"


def _duckdb() -> list[int]:
    with closing(duckdb.connect()) as db:
        db.execute("SET threads=2")
        db.execute("SET memory_limit='1GB'")
        for side, day in (("before", START), ("after", STOP)):
            snapshots.load_snapshot(db, side, *_sources(day))
        return list(db.execute("""
            SELECT count(*), count_if(b.available AND NOT a.available), count_if(a.available AND NOT b.available)
            FROM calendar_before b JOIN calendar_after a USING (listing_id, stay_date)
            JOIN listings_before l USING (listing_id) JOIN listings_after r USING (listing_id)
        """).fetchone())


def _pandas() -> list[int]:
    listings = [pd.Index(pd.read_csv(_sources(day)[1], usecols=["id"], dtype={"id":"int64"})["id"])
                for day in (START,STOP)]
    shared = listings[0].intersection(listings[1])

    def load(day):
        source = _sources(day)[0]
        table = pd.read_csv(source, usecols=["listing_id","date","available"], parse_dates=["date"],
                            dtype={"listing_id":"int64", "available":"string"})
        ids = shared.get_indexer(table["listing_id"])
        days = (table["date"] - pd.Timestamp("2026-01-01")).dt.days.to_numpy()
        valid = (ids >= 0) & table["available"].isin(["t", "f"]).to_numpy()
        if not ((days >= 0) & (days < 1024)).all():
            raise ValueError("Calendar date outside benchmark range.")
        keys = ids[valid] * 1024 + days[valid]
        values = table["available"].eq("t").to_numpy(dtype=bool, na_value=False)[valid]
        if len(np.unique(keys)) != len(keys):
            raise ValueError("Duplicate matched calendar key.")
        return keys, values

    a, before = load(START)
    b, after = load(STOP)
    keys, left, right = np.intersect1d(a,b,assume_unique=True,return_indices=True)
    return [len(keys), int(np.count_nonzero(before[left] & ~after[right])),
            int(np.count_nonzero(~before[left] & after[right]))]


def worker(engine: str) -> None:
    start = time.perf_counter()
    result = {"duckdb":_duckdb,"pandas":_pandas}[engine]()
    print(json.dumps({"pairs_closed_opened": result, "seconds": time.perf_counter()-start}))


def _measure(engine: str) -> dict:
    command = [sys.executable, "-m", "komsu.benchmark", engine]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as child:
        process = psutil.Process(child.pid)
        peak = 0
        while child.poll() is None:
            try:
                peak = max(peak, process.memory_info().rss)
            except psutil.NoSuchProcess:
                break
            time.sleep(.04)
        stdout, _ = child.communicate()
        if child.returncode:
            raise RuntimeError(f"{engine} benchmark run failed.")
    result = json.loads(stdout.splitlines()[-1])
    result["peak_mib"] = peak / 2**20
    return result


def build(path: Path = OUTPUT) -> dict:
    results = {engine: _measure(engine) for engine in ("duckdb", "pandas")}
    if results["duckdb"]["pairs_closed_opened"] != results["pandas"]["pairs_closed_opened"]:
        raise ValueError("Benchmark engines returned different counts.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    temporary.write_text(json.dumps(results, indent=2), encoding="utf-8")
    temporary.replace(path)
    return results


if __name__ == "__main__":
    worker(sys.argv[1])
