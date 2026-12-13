"""The large data set: 8.5 million calendar rows (one per listing per day), cleaned into Parquet.

calendar.csv is 382 MB, too big for GitHub, so `python main.py download` fetches the
original Inside Airbnb files again. We read it in batches of 1 million rows, clean each
batch with vectorized pandas functions, save it at once, check it for duplicates against
the batches before it, and at the end join the batches into one Parquet file.
"""
from __future__ import annotations

import io
import json
import logging
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .errors import DataError

log = logging.getLogger(__name__)

SOURCE_URL = ("https://raw.githubusercontent.com/dagrewal/istanbul-airbnb-analysis/master/"
              "Data/Original%20Data.zip")
CALENDAR_CSV = Path("data/raw/calendar.csv")
CALENDAR_PARQUET = Path("out/calendar.parquet")
PARTS = Path("out/calendar_batches")  # one Parquet file per finished batch, so a stopped run can go on
CHUNK = 1_000_000
SCHEMA = pa.schema([("listing_id", pa.int64()), ("date", pa.timestamp("us")), ("available", pa.bool_()),
                    ("price", pa.float32()), ("minimum_nights", pa.float32())])


def download(target: Path = CALENDAR_CSV, url: str = SOURCE_URL) -> Path:
    """Fetch the original Inside Airbnb zip (66 MB) and keep only calendar.csv."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
    except OSError as e:
        raise DataError(f"Download failed ({e}). Check the internet connection.") from None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            target.write_bytes(z.read("calendar.csv"))
    except (zipfile.BadZipFile, KeyError):
        raise DataError("The downloaded file is not the expected zip with calendar.csv.") from None
    return target


def clean_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
    """Same problems as the listings, 8.5 million times: '$171.00' prices, 't'/'f', text dates."""
    out = pd.DataFrame({
        "listing_id": pd.to_numeric(chunk["listing_id"], errors="coerce"),
        "date": pd.to_datetime(chunk["date"], format="%Y-%m-%d", errors="coerce"),
        "available": chunk["available"].map({"t": True, "f": False}),
        "price": pd.to_numeric(chunk["price"].str.replace(r"[$,]", "", regex=True), errors="coerce")
                   .astype("float32"),
        "minimum_nights": pd.to_numeric(chunk["minimum_nights"], errors="coerce").astype("float32"),
    })
    out["price"] = out["price"].mask(out["price"] <= 0)                       # 0 TRY is missing, not free
    out["minimum_nights"] = out["minimum_nights"].mask(out["minimum_nights"] > 365)
    return out.dropna(subset=["listing_id", "date", "available"]).astype({"listing_id": "int64"})


def keys(clean: pd.DataFrame) -> np.ndarray:
    """One number per (listing, day): listing_id * 100,000 + days since 1970. Equal numbers = the same night twice."""
    days = clean["date"].to_numpy().astype("datetime64[D]").astype("int64")
    return clean["listing_id"].to_numpy() * 100_000 + days


def source_id(source: Path) -> str:
    st = source.stat()
    return f"{source.name}:{st.st_size}:{st.st_mtime_ns}"


def read_manifest(parts: Path, source: Path) -> dict:
    """The batches already saved for THIS calendar file. Another file (or a changed one) starts again."""
    try:
        manifest = json.loads((parts / "manifest.json").read_text())
    except (OSError, ValueError):
        manifest = {}
    if manifest.get("source") != source_id(source):
        manifest = {"source": source_id(source), "batches": []}
    return manifest


def save_atomic(path: Path, write) -> None:
    tmp = path.with_name(path.name + ".part")
    write(tmp)
    tmp.replace(path)


def to_parquet(source: Path = CALENDAR_CSV, target: Path = CALENDAR_PARQUET, parts: Path = PARTS) -> pd.DataFrame:
    """Clean the calendar batch by batch (1 million rows each) and save each batch the moment it is done.

    A stopped run (Ctrl+C, a crash, the power) keeps every finished batch: the next run skips them and goes
    on from the first batch that is missing. Each batch is also checked against all earlier batches: a
    (listing, day) pair that was already saved is a duplicate and is not saved twice. Returns one row per batch.
    """
    if not source.exists():
        raise DataError(f"{source} not found. Run first: python main.py download")
    parts.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(parts, source)
    batches = manifest["batches"]
    done = [b for b in batches if (parts / b["file"]).exists()]
    if len(done) != len(batches):  # a batch file went missing: redo from there
        batches[:] = batches[:next(i for i, b in enumerate(batches) if not (parts / b["file"]).exists())]
    seen = (np.concatenate([keys(pd.read_parquet(parts / b["file"], columns=["listing_id", "date"])) for b in batches])
            if batches else np.array([], dtype="int64"))
    skip, earlier = sum(b["rows_read"] for b in batches), len(batches)
    try:
        with pd.read_csv(source, dtype=str, chunksize=CHUNK, skiprows=range(1, skip + 1),
                             usecols=["listing_id", "date", "available", "price", "minimum_nights"]) as reader:
            clock = time.perf_counter()
            for chunk in reader:  # a loop over 1-million-row batches, not over rows
                clean = clean_chunk(chunk)
                k = keys(clean)
                within = pd.Series(k).duplicated().to_numpy()       # twice inside this batch
                across = np.isin(k, seen) & ~within                 # already in an earlier batch
                clean = clean[~(within | across)]
                number = len(batches) + 1
                name = f"batch-{number:03d}.parquet"
                save_atomic(parts / name, lambda p: pq.write_table(
                    pa.Table.from_pandas(clean, schema=SCHEMA, preserve_index=False), p, compression="snappy"))
                seen = np.concatenate([seen, k[~(within | across)]])
                batches.append({"batch": number, "file": name, "rows_read": len(chunk), "rows_kept": len(clean),
                                "invalid": len(chunk) - len(within), "duplicates_in_batch": int(within.sum()),
                                "duplicates_of_earlier_batches": int(across.sum()),
                                "seconds": round(time.perf_counter() - clock, 2)})
                save_atomic(parts / "manifest.json", lambda p: p.write_text(json.dumps(manifest, indent=1)))
                clock = time.perf_counter()
                log.info("calendar: batch %d saved, %d rows read", number, sum(b["rows_read"] for b in batches))
    except (ValueError, pd.errors.ParserError, pd.errors.EmptyDataError):
        raise DataError(f"{source} is not the Inside Airbnb calendar file.") from None
    if sum(b["rows_read"] for b in batches) != count_rows(source):  # never call a half-read calendar finished
        raise DataError("The calendar was not read to the end. Run again: python main.py calendar")
    save_atomic(target, lambda p: combine(parts, batches, p))
    out = batch_log(parts)
    out.attrs["earlier"] = earlier  # batches that an earlier, stopped run had already saved
    return out


def combine(parts: Path, batches: list[dict], path: Path) -> None:
    """All saved batches into the one Parquet file read_parquet.py reads."""
    with pq.ParquetWriter(path, SCHEMA, compression="snappy") as writer:
        for b in batches:
            writer.write_table(pq.read_table(parts / b["file"], schema=SCHEMA))


def batch_log(parts: Path = PARTS) -> pd.DataFrame:
    """One row per saved batch, for the dashboard. Empty if the calendar was never cleaned."""
    try:
        return pd.DataFrame(json.loads((parts / "manifest.json").read_text())["batches"]).drop(columns="file")
    except (OSError, ValueError, KeyError):
        return pd.DataFrame()


def count_rows(path: Path) -> int:
    """Data rows in a CSV with no line breaks inside values (true for the calendar): newlines minus the header."""
    lines = 0
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):  # 16 MB blocks, not rows
            lines += block.count(b"\n")
    return lines - 1
