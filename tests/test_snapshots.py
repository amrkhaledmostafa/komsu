from datetime import date
import gzip
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from komsu import insights, snapshot_sync, snapshots, timeline
from komsu.errors import DataError
from komsu.web import create_app


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "snapshots.duckdb"
        self.earlier = date(2026, 6, 30)
        self.later = date(2026, 9, 25)
        self.night = date(2026, 10, 1)
        self.large_id = 1234567890123456789
        for stamp, first, second in ((self.earlier, "t", "f"), (self.later, "f", "t")):
            folder = self.root / str(stamp)
            folder.mkdir()
            with gzip.open(folder / "calendar.csv.gz", "wt") as stream:
                stream.write(f"listing_id,date,available\n{self.large_id},{self.night},{first}\n2,{self.night},{second}\n")
            with gzip.open(folder / "listings.csv.gz", "wt") as stream:
                stream.write("id,neighbourhood_cleansed,room_type,price\n")
                stream.write(f"{self.large_id},Fatih,Private room,$100.00\n2,Fatih,Private room,$200.00\n")

    def build(self):
        return snapshots.build(self.root, self.output, self.earlier, self.later)

    def test_exact_match_and_failed_rebuild_preserve_published_data(self):
        self.assertEqual(self.build(), (2, 2))
        data = snapshots.explorer(self.output, "Fatih", self.large_id, self.night)
        self.assertEqual(data["record"][:6], (self.large_id, self.night, "Fatih", "Private room", True, False))
        self.assertEqual(data["monthly"]["became_available"].tolist(), [1])
        self.assertEqual(data["monthly"]["became_unavailable"].tolist(), [1])
        self.assertEqual(len(data["sources"]), 4)
        old_database = self.output.read_bytes()
        with gzip.open(self.root / str(self.later) / "calendar.csv.gz", "at") as stream:
            stream.write(f"{self.large_id},{self.night},f\n")
        with self.assertRaisesRegex(DataError, "duplicate"):
            self.build()
        self.assertEqual(self.output.read_bytes(), old_database)
        self.assertEqual({row[2] for row in snapshots.recent_runs(self.output)}, {"Published", "Failed"})

    def test_explorer_and_csv(self):
        self.build()
        client = create_app(snapshot_path=self.output).test_client()
        response = client.get("/snapshots?district=Fatih&month=2026-10&room=Private+room")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"listing-nights", response.data)
        self.assertIn(b"at least 10 priced listings", response.data)
        csv = client.get("/snapshots?format=csv")
        self.assertEqual(csv.mimetype, "text/csv")
        self.assertIn(b"2026-10-01,2,1,1,1", csv.data)
        self.assertEqual(client.get("/snapshots?month=2026-02").status_code, 400)

    def test_timeline_complete_paths_and_missing_observations(self):
        third = date(2026, 10, 1)
        folder = self.root / str(third)
        folder.mkdir()
        with gzip.open(folder / "calendar.csv.gz", "wt") as stream:
            stream.write(f"listing_id,date,available\n{self.large_id},{self.night},t\n")
        with gzip.open(folder / "listings.csv.gz", "wt") as stream:
            stream.write(f"id,neighbourhood_cleansed,room_type,price\n{self.large_id},Fatih,Private room,$110.00\n")

        output = self.root / "timeline.duckdb"
        self.assertEqual(timeline.build(self.root, output), (3, 5, 1))
        trace = timeline.explore(output, self.large_id, self.night)
        self.assertEqual([row[1] for row in trace["history"]], [True, False, True])
        self.assertEqual(trace["patterns"], [("AUA", 1)])
        self.assertEqual([row[2] for row in trace["transitions"]], [2, 1])
        self.assertEqual(timeline.explore(output, 2, self.night)["history"][-1][1], None)
        client = create_app(timeline_path=output).test_client()
        response = client.get(f"/timeline?listing_id=2&stay_date={self.night}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Unobserved", response.data)
        self.assertEqual(client.get("/timeline?listing_id=2").status_code, 400)

        summary = insights.explore(output, "Fatih", "Private room", str(third))
        self.assertEqual(summary["rows"], [(0, 1, 1, 0, 0)])
        self.assertEqual(summary["model"]["training_rows"], 2)
        self.assertEqual(summary["model"]["total"], 1)
        self.assertEqual(summary["model"]["baseline_brier"], 1.0)
        self.assertEqual(client.get(f"/insights?interval={third}").status_code, 200)
        with patch.object(snapshot_sync, "latest_public_date", return_value=third):
            self.assertIn("Up to date", snapshot_sync.refresh(self.root, output))

    def test_refresh_publishes_valid_download_and_keeps_last_good_build_on_failure(self):
        output = self.root / "timeline.duckdb"
        timeline.build(self.root, output)
        original = output.read_bytes()
        next_day = date(2026, 10, 2)
        calendar = f"listing_id,date,available\n{self.large_id},{self.night},t\n"
        listing = f"id,neighbourhood_cleansed,room_type,price\n{self.large_id},Fatih,Private room,$100.00\n"

        with patch.object(snapshot_sync, "latest_public_date", return_value=next_day):
            with patch.object(snapshot_sync, "urlopen", side_effect=[
                BytesIO(gzip.compress((calendar + calendar.splitlines()[1] + "\n").encode())),
                BytesIO(gzip.compress(listing.encode())),
            ]):
                with self.assertRaisesRegex(DataError, "duplicate"):
                    snapshot_sync.refresh(self.root, output)
            self.assertEqual(output.read_bytes(), original)
            self.assertFalse((self.root / str(next_day)).exists())
            with patch.object(snapshot_sync, "urlopen", side_effect=[
                BytesIO(gzip.compress(calendar.encode())), BytesIO(gzip.compress(listing.encode())),
            ]):
                self.assertIn("Published 3 snapshots", snapshot_sync.refresh(self.root, output))
        self.assertEqual(timeline.explore(output, self.large_id, self.night)["inventory"][-1][0], next_day)
