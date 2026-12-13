# Komşu — who is renting next door?

Istanbul's real Airbnb data, from a messy export to a web dashboard:

**messy data → 22 cleaning steps (pandas) → SQLite database → Flask + Plotly dashboard**

The data is the real [Inside Airbnb](http://insideairbnb.com) export for Istanbul (May 2020): 23,485 listings × 106
columns, plus an 8.5-million-row calendar. Prices are text like `$7,458.00` (and they are lira, not dollars), one
listing says its maximum stay is 2,147,483,647 nights, the city is written 701 ways, 0 means "studio" in one column
and "error" in another. **[CLEANING.md](CLEANING.md) explains every problem and its fix.**

![The dashboard](docs/dashboard.png)

## What the data says

- **Three districts hold half of the listings:** Beyoğlu (27%), Şişli (14%) and Fatih (13%).
- **Half of the listings (52%) belong to hosts with more than one listing**; 208 hosts run 10 or more.
- **61% are ghost listings:** no guest in the last 12 months. Only 9,101 of 23,485 are active.
- **A night costs 244 TRY** (median). An entire home 337 TRY, a private room 149 TRY.

## Big data files (GitHub release)

GitHub does not take files over 25 MB, so four files are in the release **Komsu_Prime_data.zip**
(on the repository's Releases page), not in the code:

| File | Size |
|---|---|
| `data/raw/calendar.csv` | 382 MB (also downloadable with `python main.py download`) |
| `data/raw/snapshots/2025-12-30/calendar.csv.gz` | 27 MB |
| `out/timeline.duckdb` | 89 MB |
| `out/athens.duckdb` | 50 MB |

Download it and unzip it **inside the project folder**: the files land in the right places.

## Install

Python 3.10 or newer.

```
pip install -r requirements.txt
```

## Run

The quickest way, everything in one go (the first time it downloads the 66 MB calendar zip):

```
python main.py all          # run + download + calendar + read_parquet.py
python main.py serve        # open http://127.0.0.1:5000
```

Or step by step:

```
python main.py run          # clean data/raw/listings.csv.gz and save out/komsu.db
python main.py run --notify # the same, and send the alert summary to a phone (ntfy.sh)
python main.py serve        # open http://127.0.0.1:5000
```

`run` prints every cleaning step and how many values it changed:

```
Read 23,485 listings with 106 columns from data/raw/listings.csv.gz
  1. Drop empty and constant columns                             14
  2. Check duplicate listings                                     0
  3. Turn money text into numbers                            65,032
  ...
 22. Check coordinates and types                                  0
Saved out/komsu.db: listings 23,485, hosts 14,269, districts 39, cleaning_log 22, raw_sample 8
Alerts: 5, rejected values: 844  (see the Alerts page)
Checks: 11 of 11 passed
Done in 1.7 s
```

**Checks after cleaning.** `komsu/checks.py` tests the clean table by itself after every run: no price of 0 is
left, every price in the charts is between 20 and 20,000 TRY, decimals are kept (1.5 stays 1.5), each listing
appears once, no listing was lost, no date is after the scrape, ratings and rates are in range. A failing check is
printed and shown in red on the dashboard.

**If a run stops half way.** `komsu/pipeline.py` saves each stage (clean, rejected values, checks) to
`out/checkpoints/` the moment it finishes. Run again and it goes on after the last saved stage of the same raw file
and the same code; `--fresh` starts from the beginning. The database is built in `komsu.db.part` and renamed at
the end, so the old database keeps working until the new one is complete. The calendar does the same per batch.

The web app has three pages:

- **Dashboard** (`/`): the pipeline's last run (run time, rows read, rejected values, the checks, the dates and
  the duplicates between the calendar's batches), then key numbers, a binned density map, listings
  per district, host sizes, prices and the calendar, with a district filter and an alerts panel. And one question
  you can ask yourself: **cheaper or pricier, which listings have more unavailable nights?** Pick a district, a
  month and a room type; the listings are split by price into two halves of the same size, two bars compare their
  share of unavailable nights (with the number of listings on each bar), a line shows every month, and one sentence
  says what it means. Example: in Fatih in August 2020 the cheaper half had 17.6% unavailable nights and the pricier
  half 10.2%; with entire homes only the gap almost disappears (12.2% and 10.8%), so most of it came from mixing
  cheap rooms with whole homes.
- **Alerts** (`/alerts`): the notification system from Project 2, now inside the pipeline. Every value a
  cleaning step rejected (set to missing or flagged), with its listing id, its raw value and why. One alert per
  check, a count on the Alerts tab of every page, and a filter by step, so nobody has to open the files to find them.
- **Run** (`/run`): press **Run now** and watch the pipeline work from inside the app: the raw file is read, each of
  the 22 cleaning steps appears with the rows it touched and a real before → after example, then the rejected values,
  the 11 checks and the database write. It calls the same code as `python main.py run`.
- **Pipeline** (`/pipeline`): the whole pipeline on one page: raw rows as they arrive, every cleaning step with
  its problem, fix and a real before/after value, the database tables, and the Parquet file.

![The alerts page](docs/alerts.png)

![The pipeline page](docs/pipeline.png)

### The large data set and Parquet (bonus)

```
python main.py download     # fetch the original files, keep data/raw/calendar.csv (382 MB)
python main.py calendar     # clean it in 1-million-row batches into out/calendar.parquet (4.6 MB)
python read_parquet.py      # separate script: read only 3 columns and the active listings' rows
```

Each batch is saved in `out/calendar_batches/` as soon as it is clean, and checked against every earlier batch: a
night (listing + day) that is already saved is a duplicate and is not saved again. A stopped `calendar` goes on from
the first missing batch. On the real file: 9 batches, 0 duplicates.

```
Read 3,322,094 of 8,572,617 rows and 3 of 5 columns (9,101 active listings).
```

`read_parquet.py --from 2020-07-01 --to 2020-12-31` limits the dates too. Its results go into the database: one
row per month (the calendar chart) and one row per listing per month (the cheaper-or-pricier comparison).

Other options: `python main.py report` prints the cleaning log from the database, `serve --port 8080` uses
another port, `-v` shows a log line for every step, `--help` lists everything. Wrong input gives one clear line,
never a traceback: exit code 2 for a bad argument, 1 for a missing file or database, 130 for Ctrl+C.

## Tests

```
python -m unittest
```

72 tests: every cleaning step on small messy tables, the real file's numbers, the checks, a run stopped half way,
the calendar's batches and duplicates, the price comparison, the database, the alerts, the
Parquet reader, the web pages and the command line with good and bad input.

## Structure

| File | What it does |
|---|---|
| `main.py` | Starts the command line |
| `komsu/cleaning.py` | Reads the raw file as text and runs the 22 steps in order |
| `komsu/steps.py` | The `Step` record and the `@step` decorator that registers each step with its explanation |
| `komsu/steps_values.py` | Steps 1–11: empty columns, duplicates, money, rates, yes/no, dates, 0 or missing |
| `komsu/steps_text.py` | Steps 12–22: placeholders, district names, postcodes, free text, amenities, zeros, activity |
| `komsu/database.py` | SQLite: listings, hosts, districts, cleaning log, raw sample |
| `komsu/pipeline.py` | Runs the stages, saves each one as it finishes, goes on after a stop, writes the database safely |
| `komsu/checks.py` | The checks that run by themselves after cleaning |
| `komsu/calendar.py` | Downloads the calendar, cleans it batch by batch (saved, resumable, checked for duplicates) into Parquet |
| `read_parquet.py` | Separate script that reads only the columns and rows it needs from Parquet |
| `komsu/alerts.py` | Finds every rejected value, makes one alert per check, saves both, sends them to a phone |
| `komsu/compare.py` | Cheaper or pricier half: which one has more unavailable nights, in one district and month |
| `komsu/charts.py` | The Plotly charts |
| `komsu/web.py` | The Flask dashboard, alerts page and pipeline page |
| `komsu/templates/`, `komsu/static/` | HTML templates and the style sheet |
| `komsu/cli.py` | argparse command line with 5 sub-commands |
| `komsu/errors.py` | `KomsuError`, `DataError`, `InputError` |
| `data/raw/listings.csv.gz` | The raw Inside Airbnb export, unchanged, compressed |
| `CLEANING.md` | The cleaning report |
| `tests/` | unittest tests |
| `docs/` | Screenshots used in this README |

Data: Inside Airbnb, licence CC BY 4.0.

## Team

See the [team contributions table](CONTRIBUTIONS.md) and the linked individual notes. For a self-contained browser view, open [CONTRIBUTIONS.html](CONTRIBUTIONS.html).

| Name | Student ID |
|---|---|
| Amr Khaled Mostafa Kamal | 220901707 |
| Rahaf Elnazier Ali | 2305025319 |
| Abdullah Al Shawaf | 2309116128 |
| Abdulaziz Alzomi | 2509111076 |
| Mohannad Turkman | 220911358 |

## Komşu Prime snapshot explorer

Run these from the project directory after installing `requirements.txt`.

```sh
python main.py snapshots
python main.py serve --port 5003
```

Open [Snapshots](http://127.0.0.1:5003/snapshots). The district–month heatmap shows the change in unavailable share over matched listing-nights. Open a cell for transition rates and their denominators, real listing-night examples, and filtered CSV export. Choose a single room type to compare transition rates across earlier listing-price bands. Source URLs, SHA-256 fingerprints, and recent build attempts appear at the bottom of the page.

The builder reads the two calendar and listings files under `data/raw/snapshots/YYYY-MM-DD`. Use `--earlier` and `--later` to rebuild another pair. Explicitly passing `--notify` enables the existing ntfy push on a failed build. A failed input validation preserves the previously published DuckDB database.

The calendar gives a nightly availability flag. The listings files give a listing-level price at each snapshot. Missing and nonpositive prices are excluded from price bands. A transition can occur at any point between the two observations. Two snapshots support comparison, with additional observations required for out-of-time forecast evaluation.

## Multi-snapshot timeline

`python main.py timeline` builds the complete dated local archive into `out/timeline.duckdb`. The repository uses four Istanbul snapshots from Inside Airbnb dated 2025-12-30, 2026-03-31, 2026-06-30, and 2026-09-25. Each dated directory needs its original `calendar.csv.gz` and `listings.csv.gz`. The Timeline page links all eight source files and includes their SHA-256 fingerprints.

The Timeline page keeps two denominators visible. Consecutive intervals count listing-nights with observations in both snapshots in that interval. The sequence table uses a single cohort observed in every snapshot. The listing-night lookup shows unobserved states explicitly and uses snapshot-level listing prices. No booking outcome or exact transition time is inferred from availability flags.

## Lead-time insights, chronological backtest, and refresh

`/insights` compares availability transition rates by time remaining until the stay at the end of each selected interval. The prediction experiment uses only features at the start of an interval. It learns room type, starting availability and lead-time rates from earlier intervals and evaluates against persistence on the most recent interval, using Brier score and change detection metrics.

Run `python main.py sync-snapshots` to check the public catalog for Istanbul. If a new snapshot is published, the command downloads its two files and refreshes Timeline and Insights, publishing the database only after a successful build. An active local Codex automation runs this check weekly. The original two-date Snapshots comparison remains available separately.

Current local preview: http://127.0.0.1:5005/insights

## Research Lab

Open `/research` for district and room-type market turnover, multi-listing host portfolios, nominal and HICP-adjusted price changes, price-cleaning scenarios with listing-cluster bootstrap intervals, holiday comparisons, unusual stay dates, rail proximity, and an Istanbul–Athens comparison. The query export includes filters, interval, scenario identifier, source fingerprints, and analytic results. The `/insights` page adds chronological folds, a historical state-rate baseline, a calibration chart, and adjustable change-alert thresholds.

To reproduce locally, install `requirements.txt`, then run:

```sh
python main.py timeline
python main.py timeline --source data/raw/athens --output out/athens.duckdb
python main.py benchmark
python main.py quality-demo
python main.py serve --port 5007
```

Athens source snapshots from [Inside Airbnb](https://insideairbnb.com/get-the-data/) are dated 2026-06-28 and 2026-09-22. Their calendar and listing files are under `data/raw/athens`. The city comparison uses each city's newest matched June–September pair and common lead-time bins. Comparable price changes are computed for Istanbul only. The Türkiye all-items HICP sample is Eurostat series [prc_hicp_minr](https://ec.europa.eu/eurostat/databrowser/product/view/prc_hicp_minr), unit I25, and covers the snapshot months. The holiday dates are selected statutory holidays from the [TÜİK calendar methodology](https://www.tuik.gov.tr/indir/GSYH/TakvimEtkileriYontem.pdf#page=6). Istanbul's rail layer is a December 2026 point-in-time [OpenStreetMap](https://www.openstreetmap.org/copyright) extraction of metro stations and tram stops. Distances are straight-line and the latest mapped network is used even when comparing older prices.

`quality-demo` uses disposable local fixtures and a loopback HTTP receiver. A real ntfy delivery needs a recipient's subscribed topic, provided explicitly with `snapshots --notify --notify-topic URL` on a failed build.

## Verify the frozen teaching release

After installing `requirements.txt`, run `python main.py verify-release` from the project directory. The command checks the 16 SHA-256 fingerprints in [release-reference.json](release-reference.json), then rebuilds the 2020 pipeline, the selected Istanbul and Athens timelines, and the Istanbul comparison in a fresh temporary workspace. It checks the rebuilt counts, both forecast folds, and the Fatih research example against pinned reference results. The report is written to `out/release-verification.json`. This is an offline check of a frozen vintage. Later snapshots collected for the live Timeline are outside this reference set.

Research now includes a holiday placebo comparison and a missing-observation sensitivity analysis. Placebo dates are within 12 weeks, have the same weekday, and use four neighboring same-weekday controls with at least ten listings shared within each tested window. The sensitivity calculator evaluates all possible assignments of missing availability states inside the shared stay-date range. Use the percentage fields to rerun explicit assumptions and export them in the scenario CSV.

## Sealed challenges, host influence, and the Athens policy lab

- `/challenges` lists the current commitments. Istanbul and Athens wait for the first newer snapshot ingested for each city, and the existing weekly sync grades pending challenges when the outcome is available. The Barcelona cross-city challenge was frozen from its 2026-06-24 baseline, with evaluation reserved for the 2026-09-17 archive. Barcelona data was excluded from fitting. City-to-city scoring matches only listing IDs and dates within the city being graded.
- The SHA-256 seal binds the manifest and prediction Parquet. A local timestamp records when the application created the bundle. To independently establish the order, hand the seal to the evaluator or publish it before receiving their outcome. The evaluator retains both reveal files and grades with the externally recorded seal.
- `/stress-test` finds the fewest host accounts whose removal from the initially higher-rate group strictly reverses the comparison while retaining at least ten listings. It holds the other group and the original price split fixed. The same-size random-removal comparison uses a fixed seed.
- `/policy` tracks Athens' first-registration restriction. It uses listings spatially joined to official municipal boundaries, supports alternative comparisons and pre-policy placebo dates, and shows adjacent district counts. The local case has four post-policy snapshots. Before it reports a numerical contrast it requires at least two pre-policy and two post-policy snapshots. Additional dated listing files go in `data/raw/athens-policy/YYYY-MM-DD/listings.csv.gz`, then run `python main.py policy-build`.

Use `python main.py freeze-challenge --help` and `python main.py grade-challenge --help` for another city protocol. The source files for the policy are the [Greek tax authority circular](https://www.aade.gr/sites/default/files/2025-07/e2049ada.pdf#page=3) and the [City of Athens municipal boundary dataset](https://opendata.cityofathens.gr/dataset/gis-athens-26fc7f34-6439-11ee-88f1-0242ac120004).

## Forecast explorer

Open `/forecast` to look up a sealed Istanbul forecast by stay date, district, room type or listing ID. The coverage table summarizes the calendar visible at the forecast baseline for 365 days of stays. The forecast itself uses the committed stay window and describes change by the next observed snapshot.

