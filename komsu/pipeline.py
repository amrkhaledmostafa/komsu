"""The whole `run`, as stages that are saved the moment each one finishes.

    1 read the raw file   2 clean it   3 find the rejected values   4 run the checks   5 write the database

After stages 2-4 the result goes to out/checkpoints/ at once, not at the end of the run. Each file is
written as .part and renamed when complete, so a stage is saved whole or not at all. If a run stops
(Ctrl+C, a crash, the power goes), the next run of the SAME raw file (with the same cleaning code) starts after the last saved
stage instead of from the beginning. A different raw file starts from the beginning.

The database is also built in a .part file and renamed at the end, so the old database keeps working
until the new one is complete: a stopped run never leaves it half written.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import alerts, calendar, checks, cleaning, database

log = logging.getLogger(__name__)

CHECKPOINTS = Path("out/checkpoints")
KEEP_FROM_OLD_DB = ["calendar_monthly", "calendar_listing_month"]  # made by read_parquet.py, not by `run`: carried over


CODE = [Path(__file__).with_name(n) for n in ("cleaning.py", "steps.py", "steps_values.py", "steps_text.py",
                                              "alerts.py", "checks.py")]


def fingerprint(path: Path) -> str:
    """sha256 (first 16 characters) of the raw file AND of the cleaning code: a checkpoint is reused only
    for the very same file cleaned by the very same code. Change either one and the stages run again."""
    digest = hashlib.sha256()
    for file in [path, *CODE]:
        with open(file, "rb") as f:
            for block in iter(lambda: f.read(1 << 24), b""):
                digest.update(block)
    return digest.hexdigest()[:16]


def write_atomic(path: Path, write) -> None:
    """Write to path.part, then rename: the file is either complete or absent."""
    part = path.with_name(path.name + ".part")
    write(part)
    part.replace(path)


class Checkpoints:
    """Saved stages for one raw file, listed in manifest.json."""

    def __init__(self, folder: Path, raw_id: str, fresh: bool = False):
        self.folder, self.file = folder, folder / "manifest.json"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            manifest = json.loads(self.file.read_text())
        except (OSError, ValueError):
            manifest = {}
        if fresh or manifest.get("raw") != raw_id:
            manifest = {"raw": raw_id, "stages": {}}
        self.manifest = manifest

    def has(self, stage: str) -> bool:
        return stage in self.manifest["stages"] and all(
            (self.folder / f"{name}.parquet").exists() for name in self.manifest["stages"][stage]["tables"])

    def save(self, stage: str, tables: dict[str, pd.DataFrame], **info) -> None:
        for name, table in tables.items():
            write_atomic(self.folder / f"{name}.parquet", lambda p, t=table: t.to_parquet(p, index=False))
        self.manifest["stages"][stage] = {"tables": list(tables), "saved_at": datetime.now().isoformat(timespec="seconds"),
                                          **info}
        write_atomic(self.file, lambda p: p.write_text(json.dumps(self.manifest, indent=1)))

    def load(self, stage: str) -> tuple[dict[str, pd.DataFrame], dict]:
        info = self.manifest["stages"][stage]
        return {n: pd.read_parquet(self.folder / f"{n}.parquet") for n in info["tables"]}, info


def run(raw_path: Path, db_path: Path, fresh: bool = False, folder: Path = CHECKPOINTS,
        calendar_parts: Path = calendar.PARTS) -> dict:
    """Run every stage that is not saved yet. Returns what the CLI prints and the dashboard shows."""
    started, clock = datetime.now(), time.perf_counter()
    raw = cleaning.read_raw(raw_path)                                   # 1
    cp = Checkpoints(folder, fingerprint(raw_path), fresh)
    resumed = []

    if cp.has("clean"):                                                  # 2
        tables, _ = cp.load("clean")
        clean, log_table = tables["clean"], tables["cleaning_log"]
        resumed.append("clean")
    else:
        clean, report = cleaning.clean(raw)
        log_table = cleaning.report_table(report)
        cp.save("clean", {"clean": clean, "cleaning_log": log_table})

    if cp.has("rejected"):                                               # 3
        tables, _ = cp.load("rejected")
        rejected, found = tables["rejected"], tables["alerts"]
        resumed.append("rejected")
    else:
        rejected = alerts.rejected(raw, clean)
        found = alerts.notifications(rejected)
        cp.save("rejected", {"rejected": rejected, "alerts": found})

    if cp.has("checks"):                                                 # 4
        checks_table = cp.load("checks")[0]["checks"]
        resumed.append("checks")
    else:
        checks_table = checks.run_checks(raw, clean)
        cp.save("checks", {"checks": checks_table})

    stats = {                                                            # 5
        "run_at": started.isoformat(timespec="seconds"), "raw_file": str(raw_path), "fingerprint": cp.manifest["raw"],
        "rows_read": len(raw), "columns_read": raw.shape[1], "rows_kept": len(clean),
        "rows_removed": len(raw) - len(clean), "duplicate_listings": int(raw["id"].duplicated().sum()),
        "values_rejected": len(rejected), "alerts": len(found),
        "checks_passed": int(checks_table["passed"].sum()), "checks_total": len(checks_table),
        "resumed": ", ".join(resumed) or "-",
        "scraped_from": str(clean["last_scraped"].min().date()), "scraped_to": str(clean["last_scraped"].max().date()),
        "reviews_from": str(clean["first_review"].min().date()), "reviews_to": str(clean["last_review"].max().date()),
    }
    counts = write_database(db_path, raw, clean, log_table, rejected, found, checks_table, stats,
                            calendar.batch_log(calendar_parts), clock)
    return {"raw": raw, "clean": clean, "cleaning_log": log_table, "rejected": rejected, "alerts": found,
            "checks": checks_table, "stats": stats, "counts": counts}


def write_database(db_path, raw, clean, log_table, rejected, found, checks_table, stats, batches, clock) -> dict:
    """Build the whole database in db_path.part, then rename it over the old one."""
    old = old_tables(db_path)
    history = old.pop("run_log", None)
    part = db_path.with_name(db_path.name + ".part")
    part.unlink(missing_ok=True)
    try:
        counts = database.save(part, clean, log_table, raw)
        alerts.save(part, rejected, found)
        database.save_table(part, "checks", checks_table)
        if not batches.empty:
            database.save_table(part, "calendar_batches", batches)
        for name, table in old.items():
            database.save_table(part, name, table)
        stats["seconds"] = round(time.perf_counter() - clock, 2)
        runs = pd.DataFrame([stats]) if history is None else pd.concat([history, pd.DataFrame([stats])], ignore_index=True)
        database.save_table(part, "run_log", runs)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    part.replace(db_path)
    return counts


def old_tables(db_path: Path) -> dict[str, pd.DataFrame]:
    """Tables `run` does not make (the calendar's monthly result) and the run history, from the old database."""
    if not db_path.exists():
        return {}
    try:
        names = set(database.tables(db_path)["table"])
        return {n: database.read(db_path, f'SELECT * FROM "{n}"') for n in KEEP_FROM_OLD_DB + ["run_log"] if n in names}
    except Exception:  # a damaged old database is simply replaced
        return {}
