# Komşu Prime

Komşu Prime turns Inside Airbnb data for Istanbul into a reproducible cleaning pipeline and a Flask dashboard. The original May 2020 listings file contains 23,485 rows and 106 columns. The corresponding calendar contains 8,572,617 rows.

## Install and run

Use Python 3.11 or later. Install the dependencies from the project root.

```bash
python -m pip install -r requirements.txt
```

Download both data archives from [Release v1.0](https://github.com/amrkhaledmostafa/komsu/releases/tag/v1.0) and extract their contents into the directory that contains `main.py`.

- [Komsu_Prime_data.zip](https://github.com/amrkhaledmostafa/komsu/releases/download/v1.0/Komsu_Prime_data.zip)
- [Komsu_Prime_Additional_Data.zip](https://github.com/amrkhaledmostafa/komsu/releases/download/v1.0/Komsu_Prime_Additional_Data.zip)

The repository already contains `data/raw/listings.csv.gz`. The archives supply the other raw sources and the published results.

```bash
python main.py serve
```

Open the [local dashboard](http://127.0.0.1:5000/).

## Cleaning and Parquet

[The cleaning report](CLEANING.md) documents all 22 steps, including decisions about zero values and missing ratings. The **Pipeline** page shows raw examples, source code for each cleaning step, SQLite tables, and Parquet metadata. The **Run** page starts the listings pipeline and reports its progress.

```bash
python main.py run
python main.py calendar
python read_parquet.py
```

The calendar converter cleans one million rows at a time with pandas and checks for repeated listing-nights. The separate reader selects three of the five Parquet columns and filters to active listings. Date filters can further restrict the stay period.

```bash
python read_parquet.py --from 2020-08-01 --to 2020-08-31
```

The August example returns 282,131 rows. The reader writes the resulting summaries to SQLite. Pass `--db` with a copy of the database if you want to keep the original summaries while trying a date filter.

## Analysis and verification

Snapshots and Timeline compare observations of the same listing and stay date. Insights evaluates probabilities on later snapshots. Forecast and Challenges display sealed forecasts and clearly mark outcomes that are still pending. The calendar state “unavailable” includes both guest bookings and nights blocked by the host.

```bash
python -m unittest
python main.py verify-release
```

The release verification command checks the pinned source files and rebuilds the reference results in a temporary directory. An optional `python main.py run --notify` uses the configured ntfy channel.

[Team contributions](CONTRIBUTIONS.md) · [Browser view of the individual notes](CONTRIBUTIONS.html) · [Data matching overview](KOMSU_PRIME.md)
