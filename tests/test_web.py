import contextlib
import sqlite3
from contextlib import closing
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from komsu import alerts, charts, cleaning, database
from komsu.cli import main
from komsu.web import create_app
from tests.test_cleaning import raw


class TestWeb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "k.db"
        clean, report = cleaning.clean(raw())
        database.save(cls.db, clean, cleaning.report_table(report), raw())
        rejected = alerts.rejected(raw(), clean)
        alerts.save(cls.db, rejected, alerts.notifications(rejected))
        cls.client = create_app(cls.db, Path(cls.tmp.name) / "none.parquet").test_client()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_dashboard(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Who is renting next door?", r.text)
        self.assertIn("plotly-graph-div", r.text)

    def test_district_filter(self):
        r = self.client.get("/?district=Kadıköy")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Showing <b>Kadıköy</b> only", r.text)

    def test_unknown_district_is_400(self):
        r = self.client.get("/?district=Mars")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Unknown district", r.text)

    def test_pipeline_page(self):
        r = self.client.get("/pipeline")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Turn money text into numbers", r.text)
        self.assertIn("not built yet", r.text)  # no Parquet file in this test

    def test_alerts_page(self):
        r = self.client.get("/alerts")
        self.assertEqual(r.status_code, 200)
        self.assertIn("What the cleaning rejected", r.text)
        self.assertIn("$0.00", r.text)
        self.assertIn('class="badge">5<', self.client.get("/").text)  # the count on every page

    def test_alerts_filter_by_step(self):
        r = self.client.get("/alerts?step=14")
        self.assertEqual(r.status_code, 200)
        self.assertIn("343333", r.text)
        self.assertNotIn("$0.00", r.text)  # only step 14's rows
        self.assertEqual(self.client.get("/alerts?step=99").status_code, 400)
        self.assertEqual(self.client.get("/alerts?step=x").status_code, 400)

    def test_cheaper_or_pricier_card(self):
        days = [("2020-08", 31, n) for n in (20, 5, 20, 5)]
        per = pd.DataFrame([(i + 1, m, n, u) for i, (m, n, u) in enumerate(days)],
                           columns=["listing_id", "month", "nights", "unavailable"])
        database.save_table(self.db, "calendar_listing_month", per)
        try:
            r = self.client.get("/?c_district=Beyoğlu&c_month=2020-08")
            self.assertEqual(r.status_code, 200)
            self.assertIn("Cheaper or pricier", r.text)
            self.assertIn("too few to split in two", r.text)                 # 1 listing in Beyoğlu: said in the card
            self.assertEqual(self.client.get("/?c_month=1999-01").status_code, 400)
            self.assertEqual(self.client.get("/?c_room=Castle").status_code, 400)
        finally:
            with closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("DROP TABLE calendar_listing_month")

    def test_old_database_without_alerts(self):
        db = Path(self.tmp.name) / "old.db"
        clean, report = cleaning.clean(raw())
        database.save(db, clean, cleaning.report_table(report), raw())
        client = create_app(db).test_client()
        self.assertEqual(client.get("/").status_code, 200)
        r = client.get("/alerts")
        self.assertEqual(r.status_code, 503)
        self.assertIn("python main.py run", r.text)

    def test_plotly_is_served_locally(self):
        r = self.client.get("/plotly.min.js")
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(r.data), 1_000_000)

    def test_no_database_is_a_clear_page(self):
        client = create_app(Path(self.tmp.name) / "missing.db").test_client()
        r = client.get("/")
        self.assertEqual(r.status_code, 503)
        self.assertIn("python main.py run", r.text)

    def test_charts_build(self):
        clean, _ = cleaning.clean(raw())
        for fig in (charts.districts(clean), charts.prices(clean), charts.density(clean),
                    charts.host_sizes(database.hosts_table(clean))):
            self.assertTrue(fig.data)


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(list(args))
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "k.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_on_real_data(self):
        code, out, _ = run("--db", self.db, "run")
        self.assertEqual(code, 0)
        self.assertIn("Read 23,485 listings with 106 columns", out)
        self.assertIn("listings 23,485, hosts 14,269, districts 39", out)

    def test_all_runs_every_step_in_order(self):
        with mock.patch("komsu.cli.cmd_run") as r, mock.patch("komsu.cli.cmd_download") as d, \
                mock.patch("komsu.cli.cmd_calendar") as c, mock.patch("read_parquet.main", return_value=0) as p, \
                mock.patch("komsu.calendar.CALENDAR_CSV", Path(self.tmp.name) / "missing.csv"):
            code, out, _ = run("--db", self.db, "all")
        self.assertEqual(code, 0)
        self.assertEqual((r.call_count, d.call_count, c.call_count, p.call_count), (1, 1, 1, 1))
        self.assertIn("python main.py serve", out)

    def test_report_before_run(self):
        code, _, err = run("--db", self.db, "report")
        self.assertEqual(code, 1)
        self.assertIn("Run first: python main.py run", err)

    def test_bad_inputs(self):
        self.assertEqual(run("serve", "--port", "80")[0], 2)
        self.assertEqual(run("explode")[0], 2)
        code, _, err = run("--raw", "nope.csv", "--db", self.db, "run")
        self.assertEqual((code, err.strip()), (1, "Error: Raw data not found: nope.csv"))

    def test_ctrl_c(self):
        with mock.patch("komsu.cli.cleaning.read_raw", side_effect=KeyboardInterrupt):
            code, _, err = run("--db", self.db, "run")
        self.assertEqual((code, err.strip()), (130, "Stopped."))


if __name__ == "__main__":
    unittest.main()


class TestRunPage(unittest.TestCase):
    """The Run page: the pipeline started from the app, step by step."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.raw_file, self.db = d / "raw.csv", d / "k.db"
        raw().to_csv(self.raw_file, index=False)
        self.app = create_app(self.db, d / "none.parquet", raw_path=self.raw_file, checkpoints=d / "cp")
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def wait(self):
        import time
        for _ in range(200):
            s = self.client.get("/run/status").json
            if s["state"] != "running":
                return s
            time.sleep(0.05)
        self.fail("the run did not finish")

    def test_page(self):
        r = self.client.get("/run")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Run the pipeline", r.text)
        self.assertIn("raw.csv", r.text)

    def test_a_run_reports_every_step_and_saves_the_database(self):
        self.assertEqual(self.client.post("/run/start").status_code, 202)
        s = self.wait()
        self.assertEqual(s["state"], "done", s["error"])
        titles = [e["title"] for e in s["events"]]
        self.assertEqual(titles[0], "Read the raw file")
        self.assertEqual(sum(t.split(".")[0].isdigit() for t in titles), 22)       # one event per cleaning step
        money = next(e for e in s["events"] if e["title"].startswith("3. "))
        self.assertEqual((money["before"], money["after"]), ("$1,250.00", "1250.0"))
        self.assertTrue(all(e["ok"] for e in s["events"] if e["stage"] == 4))     # every check passed
        self.assertEqual(s["events"][-1]["title"], "Database saved")
        self.assertEqual(len(database.read(self.db, "SELECT * FROM listings")), 4)
        self.assertEqual(self.client.get("/run/status?since=1000").json["events"], [])

    def test_one_run_at_a_time(self):
        with mock.patch("komsu.live.LiveRun.work", side_effect=lambda clock: __import__("time").sleep(0.5) or {}):
            self.assertEqual(self.client.post("/run/start").status_code, 202)
            self.assertEqual(self.client.post("/run/start").status_code, 409)
            self.wait()

    def test_a_broken_file_stops_the_run_and_keeps_the_old_database(self):
        self.client.post("/run/start")
        self.assertEqual(self.wait()["state"], "done")
        before = len(database.read(self.db, "SELECT * FROM run_log"))
        self.raw_file.write_text("id,price\n1,$5\n")
        self.client.post("/run/start")
        s = self.wait()
        self.assertEqual(s["state"], "failed")
        self.assertIn("missing", s["error"])
        self.assertEqual(len(database.read(self.db, "SELECT * FROM run_log")), before)

    def test_bad_since(self):
        self.assertEqual(self.client.get("/run/status?since=x").status_code, 400)
