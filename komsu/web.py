"""The web dashboard (Flask): the story in charts, and a page that shows the whole pipeline."""
from __future__ import annotations

from datetime import date
from hashlib import sha256
from math import isfinite
import json
import inspect
from functools import lru_cache
from pathlib import Path

import pyarrow.parquet as pq
from flask import Flask, Response, jsonify, render_template, request
import plotly.express as px
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from . import charts, compare, challenge, database, forecast, insights, live, policy, research, snapshots, stress, timeline
from .cleaning import RAW_FILE
from .pipeline import CHECKPOINTS
from .calendar import CALENDAR_PARQUET
from . import steps_text, steps_values  # importing both modules registers every cleaning step
from .steps import STEPS
from .errors import DataError, InputError

DEFAULT_COMPARE = ("Fatih", "2020-08")  # the district and month the comparison opens with
LISTING_COLUMNS = ("id, host_id, host_name, district, room_type, price, price_suspect, latitude, longitude, "
                   "active, host_in_istanbul, review_scores_rating")


@lru_cache(maxsize=1)
def cleaning_snippets() -> dict:
    return {number: {
        "location": f"komsu/{func.__module__.split('.')[-1]}.py:{func.__code__.co_firstlineno}",
        "text": inspect.getsource(func).split(f"def {func.__name__}(", 1)[1],
        "name": func.__name__,
    } for number, func, _ in STEPS}


@lru_cache(maxsize=1)
def plotly_js() -> str:
    return get_plotlyjs()


def create_app(db_path: Path = database.DB_FILE, parquet: Path = CALENDAR_PARQUET,
               snapshot_path: Path = snapshots.OUTPUT,
               timeline_path: Path = timeline.OUTPUT, raw_path: Path = RAW_FILE,
               checkpoints: Path = CHECKPOINTS) -> Flask:
    app = Flask(__name__)
    runner = live.LiveRun(Path(raw_path), Path(db_path), Path(checkpoints))  # the Run page's pipeline

    def has_table(name: str) -> bool:
        return name in set(database.tables(db_path)["table"])

    @app.errorhandler(DataError)
    def no_data(e):
        return render_template("error.html", message=str(e)), 503

    @app.errorhandler(InputError)
    def bad_input(e):
        return render_template("error.html", message=str(e)), 400

    @app.context_processor
    def alert_count():
        """The number on the Alerts tab, on every page."""
        try:
            return {"alert_count": len(database.read(db_path, "SELECT step FROM alerts")) if has_table("alerts") else 0}
        except DataError:
            return {"alert_count": 0}

    @app.get("/plotly.min.js")
    def plotly():
        return Response(plotly_js(), mimetype="application/javascript",
                        headers={"Cache-Control": "max-age=86400"})

    @app.get("/")
    def dashboard():
        districts = database.read(db_path, "SELECT * FROM districts")
        chosen = request.args.get("district", "").strip()
        if chosen and chosen not in set(districts["district"]):
            raise InputError(f"Unknown district '{chosen}'.")
        sql = f"SELECT {LISTING_COLUMNS} FROM listings" + (" WHERE district = ?" if chosen else "")
        listings = database.read(db_path, sql, (chosen,) if chosen else ())
        listings[["price_suspect", "active"]] = listings[["price_suspect", "active"]].astype(bool)
        hosts = database.hosts_table(listings)
        fair = listings.loc[~listings["price_suspect"], "price"]
        big = hosts[hosts["listings"] >= 10]
        kpi = {
            "listings": len(listings),
            "active": listings["active"].mean(),
            "hosts": listings["host_id"].nunique(),
            "median_price": fair.median(),
            "entire": listings["room_type"].eq(database.ENTIRE).mean(),
            "multi_share": hosts.loc[hosts["listings"] >= 2, "listings"].sum() / len(listings) if len(listings) else 0,
        }
        figures = {"map": charts.html(charts.density(listings, None if chosen else districts)),
                   "prices": charts.html(charts.prices(listings)),
                   "hosts": charts.html(charts.host_sizes(hosts))}
        if not chosen:
            figures["districts"] = charts.html(charts.districts(listings))
        if has_table("calendar_monthly"):
            figures["calendar"] = charts.html(charts.calendar(database.read(db_path, "SELECT * FROM calendar_monthly")))
        halves = compare_halves(districts["district"], chosen)
        if halves and "error" not in halves:
            figures["halves"] = charts.html(charts.halves(halves["month_table"]))
            figures["halves_months"] = charts.html(charts.halves_by_month(halves["every_month"], halves["month"]))
        alerts = big.sort_values("entire_homes", ascending=False).head(5)
        return render_template("dashboard.html", kpi=kpi, figures=figures, districts=districts["district"],
                               run=last_run(), halves=halves,
                               chosen=chosen, alerts=alerts.to_dict("records"),
                               suspect=int(listings["price_suspect"].sum()),
                               inactive=int((~listings["active"]).sum()))

    def compare_halves(district_names, chosen: str) -> dict | None:
        """Cheaper or pricier half: which one has more unavailable nights, in one district and one month?"""
        if not has_table("calendar_listing_month"):
            return None
        months = database.read(db_path, "SELECT DISTINCT month FROM calendar_listing_month ORDER BY month")["month"].tolist()
        district = request.args.get("c_district", "").strip() or chosen or DEFAULT_COMPARE[0]
        month = request.args.get("c_month", "").strip() or DEFAULT_COMPARE[1]
        room = request.args.get("c_room", "").strip()
        if district not in set(district_names):
            raise InputError(f"Unknown district '{district}'.")
        if month not in months:
            raise InputError(f"No calendar month '{month}'.")
        if room and room not in compare.ROOMS:
            raise InputError(f"Unknown room type '{room}'.")
        listings = database.read(db_path, "SELECT id, district, room_type, price, price_suspect FROM listings "
                                          "WHERE district = ?", (district,))
        per_month = database.read(db_path, "SELECT * FROM calendar_listing_month WHERE listing_id IN "
                                           "(SELECT id FROM listings WHERE district = ?)", (district,))
        base = {"district": district, "month": month, "room": room, "months": months, "rooms": list(compare.ROOMS)}
        try:
            return {**base, **compare.compare(listings, per_month, district, month, room)}
        except InputError as e:  # a small district: say so in the card, keep the rest of the page
            return {**base, "error": str(e)}

    def last_run() -> dict | None:
        """What the pipeline did in its last run: time, rows, rejected values, checks, dates, batches."""
        if not has_table("run_log"):
            return None
        runs = database.read(db_path, "SELECT * FROM run_log")
        run = runs.iloc[-1].to_dict()
        run["number"] = len(runs)
        run["checks"] = (database.read(db_path, "SELECT * FROM checks").to_dict("records")
                         if has_table("checks") else [])
        batches = database.read(db_path, "SELECT * FROM calendar_batches") if has_table("calendar_batches") else None
        run["batches"] = None if batches is None or batches.empty else {
            "count": len(batches), "rows": int(batches["rows_read"].sum()), "kept": int(batches["rows_kept"].sum()),
            "invalid": int(batches["invalid"].sum()), "within": int(batches["duplicates_in_batch"].sum()),
            "across": int(batches["duplicates_of_earlier_batches"].sum()),
            "seconds": float(batches["seconds"].sum()), "rows_list": batches.to_dict("records")}
        if has_table("calendar_monthly"):
            months = database.read(db_path, "SELECT month FROM calendar_monthly ORDER BY month")["month"]
            run["calendar_from"], run["calendar_to"] = (months.iloc[0], months.iloc[-1]) if len(months) else ("-", "-")
        return run

    @app.get("/alerts")
    def alerts():
        if not has_table("alerts"):
            raise DataError("No alerts yet. Run again: python main.py run")
        found = database.read(db_path, "SELECT * FROM alerts ORDER BY rows DESC")
        chosen = request.args.get("step", "").strip()
        if chosen and chosen not in set(found["step"].astype(str)):
            raise InputError(f"No alert for step '{chosen}'.")
        sql = "SELECT * FROM rejected" + (" WHERE step = ?" if chosen else "") + " ORDER BY step, listing_id LIMIT 500"
        rows = database.read(db_path, sql, (int(chosen),) if chosen else ())
        total = int(found.loc[found["step"].astype(str) == chosen, "rows"].sum()) if chosen else int(found["rows"].sum())
        return render_template("alerts.html", alerts=found.to_dict("records"), rows=rows.to_dict("records"),
                               chosen=chosen, total=total)

    @app.get("/snapshots")
    def snapshot_dashboard():
        district = request.args.get("district", "").strip()
        room = request.args.get("room", "").strip()
        period = request.args.get("month", "").strip()
        listing = request.args.get("listing_id", "").strip()
        night = request.args.get("stay_date", "").strip()
        if bool(listing) != bool(night):
            raise InputError("Enter both a listing ID and a stay date.")
        try:
            month = date.fromisoformat(period + "-01") if period else None
            listing_id = int(listing) if listing else None
            stay_date = date.fromisoformat(night) if night else None
            if listing_id is not None and not 0 < listing_id < 2**63:
                raise ValueError
        except ValueError:
            raise InputError("Enter a positive listing ID, a stay date in YYYY-MM-DD format, and a month in YYYY-MM format.") from None

        data = snapshots.explorer(snapshot_path, district, listing_id, stay_date, room, month)
        monthly = data["monthly"]
        if request.args.get("format") == "csv":
            return Response(monthly.to_csv(index=False), mimetype="text/csv",
                            headers={"Content-Disposition": "attachment; filename=komsu-transitions.csv"})
        cells = {(name, day): (pairs, (closed - opened) * 100 / pairs)
                 for name, day, pairs, initial, closed, opened in data["cells"]}
        scale = max((abs(change) for pairs, change in cells.values() if pairs >= 100), default=1) or 1
        return render_template("snapshots.html", data=data, district=district, room=room, month=month,
                               totals=monthly.sum(numeric_only=True), cells=cells, scale=scale,
                               months=monthly.itertuples(index=False),
                               chart=charts.html(charts.snapshot_changes(monthly)))

    @app.get("/insights")
    def snapshot_insights():
        district = request.args.get("district", "").strip()
        room = request.args.get("room", "").strip()
        interval = request.args.get("interval", "").strip()
        data = insights.explore(timeline_path, district, room, interval)
        model = data["model"]
        calibration = None
        selected = None
        if model:
            values = model["calibration"]
            figure = go.Figure()
            figure.add_scatter(x=[0,1], y=[0,1], mode="lines", name="Perfect calibration",
                               line={"dash":"dot","color":"#999"})
            figure.add_scatter(x=[p for _,p,_ in values], y=[r for _,_,r in values],
                               text=[f"{count:,} nights" for count,_,_ in values],
                               mode="markers+lines", name="Observed")
            figure.update_layout(xaxis={"title":"Predicted probability","tickformat":".0%","range":[0,1]},
                                 yaxis={"title":"Observed change rate","tickformat":".0%","range":[0,1]},
                                 height=360, margin={"l":55,"r":15,"t":15,"b":50})
            calibration = charts.html(figure)
            choice = request.args.get("threshold", type=float, default=model["threshold"])
            selected = min(model["cutoffs"], key=lambda row: abs(row[0] - choice))
        return render_template("insights.html", data=data, district=district, room=room,
                               calibration=calibration, selected=selected)

    @app.get("/research")
    def research_dashboard():
        district = request.args.get("district", "Fatih").strip()
        room = request.args.get("room", "Entire home/apt").strip()
        interval = request.args.get("interval", "").strip()
        month = request.args.get("month", "").strip()
        try:
            event = date.fromisoformat(request.args.get("event", "2026-10-29"))
            limit = float(request.args.get("limit", "20000"))
            old_missing = float(request.args.get("old_missing", "50"))
            new_missing = float(request.args.get("new_missing", "50"))
            if not (0 <= old_missing <= 100 and 0 <= new_missing <= 100):
                raise ValueError
            if month:
                date.fromisoformat(month + "-01")
            if event not in research.EVENTS or not isfinite(limit) or limit <= 0:
                raise ValueError
        except ValueError:
            raise InputError("Choose a valid event, month and positive price ceiling. Missing-state assumptions must be between 0 and 100%.") from None
        data = research.explore(timeline_path, district, room, interval, month, event, limit)
        sensitivity = data["missing_sensitivity"]
        scenario_gap = ((sensitivity["base"] + sensitivity["earlier_only"] * new_missing / 100
                         - sensitivity["later_only"] * old_missing / 100) / sensitivity["total"]
                        if sensitivity["total"] else None)
        holiday = data["holiday_reference"]
        key = f"{data['earlier']}|{data['later']}|{district}|{room}|{month}|{event}|{limit}|{old_missing}|{new_missing}"
        scenario = sha256((key + "|".join(row[2] for row in data["sources"])).encode()).hexdigest()[:12]
        if request.args.get("format") == "csv":
            import csv
            import io

            stream = io.StringIO()
            writer = csv.writer(stream)
            writer.writerow(("section", "metric", "value"))
            writer.writerows(("filters", k, v) for k,v in {
                "earlier":data["earlier"],"later":data["later"],"district":district,"room":room,
                "month":month,"event":event,"price_ceiling":limit,"scenario":scenario,
                "earlier_missing_unavailable_percent":old_missing,"later_missing_unavailable_percent":new_missing,
            }.items())
            writer.writerows(("market", k, v) for k,v in data["market"].items())
            for label, listings, median, low, high, bounds in data["lab"]["records"]:
                writer.writerow(("cleaning", label, f"listings={listings}; median={median}; lower_rate={low}; upper_rate={high}; bootstrap={bounds}"))
            writer.writerows(("missing_sensitivity", k, v) for k,v in sensitivity.items())
            writer.writerow(("missing_sensitivity", "scenario_gap", scenario_gap))
            writer.writerow(("holiday_reference", "reference_dates_at_least_as_extreme", holiday["extreme"]))
            for section, rows, labels in (
                ("holiday_placebos", holiday["reference"], ("day", "listings", "center_change", "control_change", "gap")),
                ("holiday_observed", [holiday["actual"]] if holiday["actual"] else [], ("day", "listings", "center_change", "control_change", "gap")),
                ("holiday", data["events"], ("stay_date", "holiday", "listings", "closed", "opened")),
                ("unusual_dates", data["anomalies"], ("day", "pairs", "changed", "largest_known_host", "rate", "weekday_median", "excess")),
                ("cities", data["cities"], ("city", "earlier", "later", "pairs", "initially_available", "closed", "initially_unavailable", "opened")),
                ("sources", data["sources"], ("snapshot", "filename", "sha256")),
                ("excluded_examples", data["lab"]["removed"], ("listing_id", "earlier_price", "pairs")),
            ):
                for index, row in enumerate(rows, 1):
                    writer.writerows((section, f"{index}.{label}", value) for label, value in zip(labels,row))
            if data["transit"]:
                for group, listings, median in data["transit"]["groups"]:
                    writer.writerow(("transit", group, f"listings={listings}; median_price={median}"))
            return Response(stream.getvalue(), mimetype="text/csv",
                            headers={"Content-Disposition":"attachment; filename=komsu-research.csv"})
        map_html = None
        if data["transit"]:
            points = data["transit"]["points"]
            figure = px.scatter(points, x="longitude", y="latitude", color="distance", hover_data=["km", "price"])
            figure.update_traces(marker={"size":5,"opacity":.65})
            figure.update_layout(height=380, margin={"l":45,"r":15,"t":15,"b":45})
            map_html = charts.html(figure)
        quality_path = Path("out/quality-demo.json")
        quality = json.loads(quality_path.read_text(encoding="utf-8")) if quality_path.is_file() else None
        release_path = Path("out/release-verification.json")
        verification = json.loads(release_path.read_text(encoding="utf-8")) if release_path.is_file() else None
        holiday_chart = None
        if holiday["actual"] and holiday["reference"]:
            rows = sorted([holiday["actual"], *holiday["reference"]])
            chart = go.Figure(go.Bar(
                x=[str(row[0]) for row in rows], y=[row[4]*100 for row in rows],
                marker_color=["#c55737" if row[0] == event else "#678b76" for row in rows],
                customdata=[row[1] for row in rows],
                hovertemplate="%{x}<br>%{y:+.2f} pp<br>%{customdata:,} listings<extra></extra>",
            ))
            chart.update_layout(xaxis={"type":"category","title":"Stay date"},
                                yaxis={"title":"Gap vs same-weekday controls (pp)"},
                                height=340, margin={"l":60,"r":14,"t":12,"b":69})
            holiday_chart = charts.html(chart)
        benchmark_path = Path("out/research-quality.json")
        benchmark = json.loads(benchmark_path.read_text(encoding="utf-8")) if benchmark_path.is_file() else None
        return render_template("research.html", data=data, events=research.EVENTS, event=event,
                               district=district, room=room, month=month, limit=limit, map_html=map_html,
                               scenario=scenario, benchmark=benchmark, quality=quality,
                               verification=verification, holiday_chart=holiday_chart,
                               scenario_gap=scenario_gap, old_missing=old_missing, new_missing=new_missing)

    @app.get("/forecast")
    def forecast_dashboard():
        district = request.args.get("district", "").strip()
        room = request.args.get("room", "").strip()
        raw_stay = request.args.get("stay_date", "").strip()
        raw_id = request.args.get("listing_id", "").strip()
        try:
            stay = date.fromisoformat(raw_stay) if raw_stay else None
            identifier = int(raw_id) if raw_id else None
            if identifier is not None and not 0 < identifier < 2**63:
                raise ValueError
        except ValueError:
            raise InputError("Choose a YYYY-MM-DD stay date and a positive listing ID.") from None
        data = forecast.explore(timeline_path, district, room, stay, identifier)
        return render_template("forecast.html", data=data, district=district, room=room)

    @app.get("/challenges")
    def challenges_dashboard():
        return render_template("challenges.html", bundles=challenge.list_bundles())

    @app.get("/stress-test")
    def stress_dashboard():
        district = request.args.get("district", "Fatih")
        room = request.args.get("room", "Entire home/apt")
        month = request.args.get("month", "2026-10")
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            raise InputError("Choose a stay month in YYYY-MM format.") from None
        data = stress.explore(timeline_path, district, room, month)
        return render_template("stress.html", data=data, district=district, room=room)

    @app.get("/policy")
    def policy_dashboard():
        try:
            controls = tuple(map(int, request.args.getlist("controls"))) if "controls" in request.args else (4,5,6,7)
            raw = request.args.get("placebo", "").strip()
            placebo = date.fromisoformat(raw) if raw else None
        except ValueError:
            raise InputError("Choose valid districts and a placebo date.") from None
        data = policy.explore(controls, placebo)
        return render_template("policy.html", data=data)

    @app.get("/timeline")
    def timeline_dashboard():
        listing = request.args.get("listing_id", "").strip()
        night = request.args.get("stay_date", "").strip()
        if bool(listing) != bool(night):
            raise InputError("Enter both a listing ID and a stay date.")
        try:
            identifier = int(listing) if listing else None
            stay = date.fromisoformat(night) if night else None
            if identifier is not None and not 0 < identifier < 2**63:
                raise ValueError
        except ValueError:
            raise InputError("Enter a positive listing ID and a date in YYYY-MM-DD format.") from None

        data = timeline.explore(timeline_path, identifier, stay)
        patterns = [(pattern, sum(left != right for left, right in zip(pattern, pattern[1:])), count)
                    for pattern, count in data["patterns"]]
        total = sum(count for _, _, count in patterns)
        reversed_count = sum(count for _, changes, count in patterns if changes >= 2)
        return render_template("timeline.html", data=data, patterns=patterns, total=total,
                               reversed_count=reversed_count)

    @app.get("/run")
    def run_page():
        """Run the pipeline from the app and watch every step."""
        return render_template("run.html", stages=live.STAGES, raw_file=Path(raw_path).name)

    @app.post("/run/start")
    def run_start():
        if not runner.start():
            return jsonify({"started": False, "error": "A run is already going."}), 409
        return jsonify({"started": True}), 202

    @app.get("/run/status")
    def run_status():
        try:
            since = max(int(request.args.get("since", 0)), 0)
        except ValueError:
            return jsonify({"error": "since must be a whole number"}), 400
        return jsonify(runner.status(since))

    @app.get("/pipeline")
    def pipeline():
        raw = database.read(db_path, "SELECT * FROM raw_sample")
        steps = database.read(db_path, "SELECT * FROM cleaning_log ORDER BY number")
        parquet_info = None
        if parquet.exists():
            meta = pq.ParquetFile(parquet).metadata
            parquet_info = {"rows": meta.num_rows, "columns": meta.num_columns,
                            "mb": parquet.stat().st_size / 1e6}
        return render_template("pipeline.html", raw=raw, steps=steps.to_dict("records"),
                               tables=database.tables(db_path).to_dict("records"), parquet=parquet_info,
                               snippets=cleaning_snippets())

    return app
