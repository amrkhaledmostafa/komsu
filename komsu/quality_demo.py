"""Exercise data contracts and an actual HTTP alert without changing production data."""
from __future__ import annotations

import gzip
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from . import alerts, snapshots
from .errors import DataError

OUTPUT = Path("out/quality-demo.json")


def run() -> dict:
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    with TemporaryDirectory() as directory:
        root = Path(directory)
        database = root / "snapshot.duckdb"
        header = "listing_id,date,available\n"
        rows = ["1234567890123456789,2026-10-01,t\n", "2,2026-10-01,f\n"]
        for day in (snapshots.EARLIER, snapshots.LATER):
            folder = root / str(day)
            folder.mkdir()
            with gzip.open(folder / "calendar.csv.gz", "wt") as stream:
                stream.write(header + "".join(rows))
            with gzip.open(folder / "listings.csv.gz", "wt") as stream:
                stream.write("id,neighbourhood_cleansed,room_type,price\n"
                             "1234567890123456789,Fatih,Private room,100\n2,Fatih,Private room,200\n")

        def build():
            return snapshots.build(root, database, snapshots.EARLIER, snapshots.LATER)

        baseline = build()
        later = root / str(snapshots.LATER) / "calendar.csv.gz"
        with gzip.open(later, "wt") as stream:
            stream.write(header + "".join(reversed(rows)))
        if build() != baseline:
            raise DataError("Reordered snapshot produced different totals.")
        published = database.read_bytes()
        failures = []
        for invalid in (header + "".join(rows + rows[:1]), "listing_id,date\n2,2026-10-01\n"):
            with gzip.open(later, "wt") as stream:
                stream.write(invalid)
            try:
                build()
            except DataError as error:
                if database.read_bytes() != published:
                    raise DataError("The failed build modified the previously published database.") from error
                failures.append(str(error).splitlines()[0])
            else:
                raise DataError("Invalid sample was accepted.")

        with HTTPServer(("127.0.0.1", 0), Receiver) as server:
            server.timeout = 2
            thread = Thread(target=server.handle_request, daemon=True)
            thread.start()
            sent = alerts.send_alert("Komşu quality exercise: invalid snapshot rejected.",
                                     f"http://127.0.0.1:{server.server_port}/quality")
            thread.join(timeout=3)
        if not sent or not received:
            raise DataError("The local HTTP alert receiver did not receive the quality notification.")

    report = dict(reordered=True, preserved=True, failures=failures, local_alert=received[0])
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
