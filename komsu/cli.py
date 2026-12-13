"""Command line: run the pipeline, build the Parquet file, start the dashboard."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

from . import challenge, snapshot_sync, snapshots, timeline

from . import alerts, calendar, cleaning, database, pipeline
from .errors import KomsuError


def port(text: str) -> int:
    if not text.isdigit() or not 1024 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError(f"'{text}' is not a port between 1024 and 65535")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="komsu", description="Istanbul Airbnb: messy data -> cleaning -> SQLite -> dashboard.")
    p.add_argument("--raw", type=Path, default=cleaning.RAW_FILE, help="raw listings file (default: %(default)s)")
    p.add_argument("--db", type=Path, default=database.DB_FILE, help="SQLite file (default: %(default)s)")
    p.add_argument("-v", "--verbose", action="store_true", help="show a log line for every step")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="clean the listings and save them in the database")
    r.add_argument("--notify", action="store_true", help="also send the alert summary to the phone (ntfy.sh)")
    r.add_argument("--fresh", action="store_true", help="ignore saved stages and start from the beginning")
    sub.add_parser("report", help="print the cleaning log from the database")
    sub.add_parser("download", help="download calendar.csv (382 MB) for the Parquet step")
    sub.add_parser("calendar", help="clean calendar.csv into out/calendar.parquet")
    sub.add_parser("all", help="everything in one go: run, download (if needed), calendar, read_parquet.py")
    history = sub.add_parser("snapshots", help="build the calendar comparison")
    history.add_argument("--source", type=Path, default=snapshots.RAW)
    history.add_argument("--output", type=Path, default=snapshots.OUTPUT)
    history.add_argument("--earlier", type=date.fromisoformat, default=snapshots.EARLIER)
    history.add_argument("--later", type=date.fromisoformat, default=snapshots.LATER)
    history.add_argument("--notify-topic", default=None, help="destination URL for snapshot failure notifications")
    history.add_argument("--notify", action="store_true", help="send a push alert if the snapshot build fails")
    series = sub.add_parser("timeline", help="build the timeline from all local dated snapshots")
    series.add_argument("--source", type=Path, default=snapshots.RAW)
    series.add_argument("--output", type=Path, default=timeline.OUTPUT)
    sync = sub.add_parser("sync-snapshots", help="check the official catalog and refresh Timeline if new data is available")
    sync.add_argument("--source", type=Path, default=snapshots.RAW)
    sync.add_argument("--output", type=Path, default=timeline.OUTPUT)
    seal = sub.add_parser("freeze-challenge", help="commit forecasts before the outcome is provided")
    seal.add_argument("--city", required=True)
    seal.add_argument("--baseline", type=date.fromisoformat, required=True)
    seal.add_argument("--source", type=Path, required=True)
    seal.add_argument("--training", type=Path, default=timeline.OUTPUT)
    seal.add_argument("--target", type=date.fromisoformat, help="required reveal date for a blind challenge")
    reveal = sub.add_parser("grade-challenge", help="verify a forecast seal and score evaluator-supplied data")
    reveal.add_argument("--bundle", type=Path, required=True)
    reveal.add_argument("--outcome", type=Path, required=True)
    reveal.add_argument("--reveal", type=date.fromisoformat, required=True)
    reveal.add_argument("--seal", required=True)
    sub.add_parser("policy-build", help="build the Athens policy evidence panel")
    sub.add_parser("verify-release", help="rebuild and verify the frozen teaching release")
    sub.add_parser("quality-demo", help="test malformed inputs and local notification delivery")
    sub.add_parser("benchmark", help="compare the full Istanbul matching query in DuckDB and pandas")
    s = sub.add_parser("serve", help="start the web dashboard")
    s.add_argument("--port", type=port, default=5000)
    return p


def cmd_run(args) -> None:
    result = pipeline.run(args.raw, args.db, fresh=getattr(args, "fresh", False))
    stats = result["stats"]
    print(f"Read {stats['rows_read']:,} listings with {stats['columns_read']} columns from {args.raw}")
    if stats["resumed"] != "-":
        print(f"Resumed: stage(s) {stats['resumed']} were saved by an earlier run of this file (--fresh to redo)")
    for s in result["cleaning_log"].itertuples():
        print(f"{s.number:>3}. {s.title:<52} {s.rows:>9,}")
    print(f"Saved {args.db}: " + ", ".join(f"{t} {n:,}" for t, n in result["counts"].items()))
    print(f"Alerts: {stats['alerts']}, rejected values: {stats['values_rejected']:,}  (see the Alerts page)")
    checks = result["checks"]
    print(f"Checks: {stats['checks_passed']} of {stats['checks_total']} passed" +
          "".join(f"\n  FAILED: {c.check} ({c.failing_rows:,} rows)" for c in checks[~checks["passed"]].itertuples()))
    print(f"Done in {stats['seconds']:.1f} s")
    if getattr(args, "notify", False):
        alerts.send_alert(alerts.summary(result["alerts"]))


def cmd_report(args) -> None:
    log = database.read(args.db, "SELECT number, title, rows FROM cleaning_log ORDER BY number")
    print(log.to_string(index=False))


def cmd_download(args) -> None:
    print("Downloading the original Inside Airbnb files (66 MB)...")
    print(f"Saved {calendar.download()}")


def cmd_calendar(args) -> None:
    batches = calendar.to_parquet()
    if batches.attrs.get("earlier"):
        print(f"Resumed: batches 1-{batches.attrs['earlier']} were saved by an earlier run, so they were not read again")
    size = calendar.CALENDAR_PARQUET.stat().st_size / 1e6
    print(batches.to_string(index=False))
    print(f"Cleaned {batches['rows_read'].sum():,} calendar rows in {len(batches)} batches, kept "
          f"{batches['rows_kept'].sum():,}. Saved {calendar.CALENDAR_PARQUET} ({size:.1f} MB)")
    if args.db.exists():
        database.save_table(args.db, "calendar_batches", batches)


def cmd_snapshots(args) -> None:
    try:
        rows, listings = snapshots.build(args.source, args.output, args.earlier, args.later)
    except (KomsuError, OSError):
        if args.notify:
            alerts.send_alert("Komşu snapshot build failed. See Snapshots for the run history.",
                              args.notify_topic or alerts.NTFY_TOPIC)
        raise
    print(f"Matched {rows:,} listing-nights across {listings:,} listings. Saved {args.output}")


def cmd_timeline(args) -> None:
    count, observations, complete = timeline.build(args.source, args.output)
    print(f"{count} snapshots, {observations:,} observations, {complete:,} listing-nights in every snapshot.")
    print(f"Saved {args.output}")


def cmd_sync_snapshots(args) -> None:
    print(snapshot_sync.refresh(args.source, args.output))
    if args.output == timeline.OUTPUT:
        athens_raw = Path("data/raw/athens")
        athens_archive = Path("out/athens.duckdb")
        if athens_raw.exists():
            print(snapshot_sync.refresh(athens_raw, athens_archive, snapshot_sync.ATHENS_SOURCE))
        for city, raw, archive in (("Istanbul", args.source, args.output), ("Athens", athens_raw, athens_archive)):
            if not archive.is_file():
                continue
            for name in challenge.grade_prospective(raw, archive, city=city):
                print(f"Scored prospective challenge: {name}")


def cmd_freeze_challenge(args) -> None:
    bundle = challenge.freeze(args.city, args.baseline, args.source, args.training, challenge.ROOT, args.target)
    print(f"Saved {bundle}")
    print(f"Seal: {(bundle / 'seal.txt').read_text(encoding='ascii').strip()}")


def cmd_grade_challenge(args) -> None:
    result = challenge.grade(args.bundle, args.outcome, args.reveal, args.seal)
    print(f"Scored {result['scored']:,} listing-nights. Model Brier: {result['model_brier']:.4f}")


def cmd_policy_build(args) -> None:
    from . import policy
    data = policy.build()
    print(f"Saved {len(data['rows'])} Athens snapshots in {policy.PANEL}")


def cmd_verify_release(args) -> None:
    from . import release
    result = release.verify()
    print(f"Verified release {result['version']} with {result['inputs']} pinned files. Report: {release.REPORT}")


def cmd_quality_demo(args) -> None:
    from . import quality_demo
    quality_demo.run()
    print(f"Quality exercise passed; saved {quality_demo.OUTPUT}")


def cmd_benchmark(args) -> None:
    from . import benchmark
    print(benchmark.build())


def cmd_serve(args) -> None:
    from .web import create_app
    database.connect(args.db).close()  # fail early, with a clear message, if `run` was not done
    print(f"Dashboard on http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    create_app(args.db).run(port=args.port)


def cmd_all(args) -> None:
    """One command for the whole pipeline, so nobody has to remember the order."""
    cmd_run(args)
    if not calendar.CALENDAR_CSV.exists():
        cmd_download(args)
    cmd_calendar(args)
    import read_parquet  # the separate script, run here as its last step
    if read_parquet.main(["--db", str(args.db)]) != 0:
        raise KomsuError("read_parquet.py failed (see the line above)")
    print("All done. Start the dashboard: python main.py serve")


COMMANDS = {"all": cmd_all, "run": cmd_run, "report": cmd_report, "download": cmd_download,
            "calendar": cmd_calendar, "snapshots": cmd_snapshots, "timeline": cmd_timeline, "sync-snapshots": cmd_sync_snapshots, "benchmark": cmd_benchmark, "quality-demo": cmd_quality_demo, "verify-release": cmd_verify_release, "freeze-challenge": cmd_freeze_challenge,
            "grade-challenge": cmd_grade_challenge, "policy-build": cmd_policy_build, "serve": cmd_serve}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    try:
        COMMANDS[args.command](args)
    except KomsuError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        sys.stdout = open(os.devnull, "w")
        return 0
    except OSError as e:
        print(f"Error: cannot use {e.filename}: {e.strerror}", file=sys.stderr)
        return 1
    return 0
