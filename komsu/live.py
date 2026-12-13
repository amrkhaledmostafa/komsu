"""Run the whole pipeline from inside the web app, and watch every step as it happens.

The Run page has one button. It starts the same pipeline as `python main.py run`, in a background
thread, and every stage reports what it did the moment it is done: the raw file read, each of the 22
cleaning steps (rows touched, a real before -> after example, time), the rejected values, each check,
and the database write. The page asks for new events every few hundred milliseconds and shows them
one by one, so you see the data go from the messy file to the dashboard.

Nothing here is a copy of the cleaning: it calls the same STEPS, alerts, checks, checkpoints and
database writer as the command line, so the app and `run` always give the same result.
Only one run at a time: a second click while a run is going is refused.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import alerts, calendar, checks, cleaning, pipeline
from .errors import KomsuError
from .steps import STEPS, USED, Step

STAGES = ["Read the messy file", "Clean it (22 steps)", "Find rejected values", "Check the result", "Save the database"]


@dataclass
class Event:
    stage: int          # 1..5, as in STAGES
    title: str
    detail: str = ""
    rows: int | None = None
    before: str = ""
    after: str = ""
    ms: float = 0.0
    ok: bool = True

    def as_dict(self) -> dict:
        return {**self.__dict__, "ms": round(self.ms, 1)}


@dataclass
class LiveRun:
    """One run started from the web page: its events, and whether it is still going."""
    raw_path: Path
    db_path: Path
    checkpoints: Path = pipeline.CHECKPOINTS
    events: list[Event] = field(default_factory=list)
    state: str = "waiting"          # waiting -> running -> done / failed
    error: str = ""
    started: str = ""
    seconds: float = 0.0
    counts: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ---- what the page reads -------------------------------------------------
    def status(self, since: int = 0) -> dict:
        with self.lock:
            return {"state": self.state, "error": self.error, "started": self.started,
                    "seconds": round(self.seconds, 2), "counts": self.counts, "total": len(self.events),
                    "events": [e.as_dict() for e in self.events[since:]], "stages": STAGES}

    def emit(self, event: Event) -> None:
        with self.lock:
            self.events.append(event)

    # ---- the run itself ------------------------------------------------------
    def start(self) -> bool:
        """Start in a background thread. False if a run is already going."""
        with self.lock:
            if self.state == "running":
                return False
            self.events, self.state, self.error, self.counts = [], "running", "", {}
            self.started = datetime.now().isoformat(timespec="seconds")
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self) -> None:
        clock = time.perf_counter()
        try:
            self.counts = self.work(clock)
            state = "done"
        except KomsuError as e:
            self.emit(Event(0, "The run stopped", str(e), ok=False))
            state, self.error = "failed", str(e)
        except Exception as e:  # the page must always learn that the run ended
            self.emit(Event(0, "The run stopped", f"{type(e).__name__}: {e}", ok=False))
            state, self.error = "failed", f"{type(e).__name__}: {e}"
        with self.lock:
            self.seconds = time.perf_counter() - clock
            self.state = state

    def timed(self, func, *args):
        t = time.perf_counter()
        out = func(*args)
        return out, (time.perf_counter() - t) * 1000

    def work(self, clock: float) -> dict:
        # 1 read
        raw, ms = self.timed(cleaning.read_raw, self.raw_path)
        self.emit(Event(1, "Read the raw file", f"{self.raw_path.name}: {raw.shape[1]} columns, every value read as text",
                        rows=len(raw), ms=ms))
        missing = [c for c in USED if c not in raw.columns]
        if missing:
            raise KomsuError(f"The raw file is missing {len(missing)} column(s) we need, e.g. {missing[0]}.")
        cp = pipeline.Checkpoints(self.checkpoints, pipeline.fingerprint(self.raw_path), fresh=True)

        # 2 the 22 steps, one event each
        df, report = raw.copy(), []
        for n, func, words in sorted(STEPS, key=lambda s: s[0]):
            (df, rows, before, after), ms = self.timed(func, df)
            report.append(Step(n, rows=int(rows), before=before, after=after, **words))
            self.emit(Event(2, f"{n}. {words['title']}", words["column"], rows=int(rows),
                            before=str(before)[:60], after=str(after)[:60], ms=ms))
        clean = df[[c for c in cleaning.KEEP if c in df.columns]].reset_index(drop=True)
        log_table = cleaning.report_table(report)
        cp.save("clean", {"clean": clean, "cleaning_log": log_table})
        self.emit(Event(2, "Clean table saved as a checkpoint", f"{clean.shape[1]} columns kept", rows=len(clean)))

        # 3 rejected values and alerts
        (rejected), ms = self.timed(alerts.rejected, raw, clean)
        found = alerts.notifications(rejected)
        cp.save("rejected", {"rejected": rejected, "alerts": found})
        for a in found.itertuples():
            self.emit(Event(3, a.message, f"step {a.step}", rows=int(a.rows)))
        self.emit(Event(3, "Rejected values kept", f"{len(found)} alerts", rows=len(rejected), ms=ms))

        # 4 checks, one event each
        table, ms = self.timed(checks.run_checks, raw, clean)
        cp.save("checks", {"checks": table})
        for c in table.itertuples():
            self.emit(Event(4, c.check, "passed" if c.passed else f"{c.failing_rows:,} rows break it",
                            rows=int(c.failing_rows), ok=bool(c.passed)))

        # 5 the database, written whole or not at all
        stats = {"run_at": self.started, "raw_file": str(self.raw_path), "fingerprint": cp.manifest["raw"],
                 "rows_read": len(raw), "columns_read": raw.shape[1], "rows_kept": len(clean),
                 "rows_removed": len(raw) - len(clean), "duplicate_listings": int(raw["id"].duplicated().sum()),
                 "values_rejected": len(rejected), "alerts": len(found),
                 "checks_passed": int(table["passed"].sum()), "checks_total": len(table), "resumed": "- (run from the app)",
                 "scraped_from": date(clean, "last_scraped", "min"), "scraped_to": date(clean, "last_scraped", "max"),
                 "reviews_from": date(clean, "first_review", "min"), "reviews_to": date(clean, "last_review", "max")}
        counts, ms = self.timed(pipeline.write_database, self.db_path, raw, clean, log_table, rejected, found, table,
                                stats, calendar.batch_log(), clock)
        self.emit(Event(5, "Database saved", ", ".join(f"{t} {n:,}" for t, n in counts.items()), ms=ms))
        return counts


def date(df: pd.DataFrame, column: str, how: str) -> str:
    value = getattr(df[column], how)()
    return "-" if pd.isna(value) else str(value.date())
