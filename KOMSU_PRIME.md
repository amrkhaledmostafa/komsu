# Komşu Prime

Komşu Prime analyzes the Istanbul Airbnb market. It follows the same listing and stay date across dated snapshots, then shows how availability and listed prices vary by district, month, and room type.

## Data and validation

| Snapshot | Calendar rows | Local files |
|---|---:|---|
| June 30, 2026 | 9,720,288 | [Calendar](data/raw/snapshots/2026-06-30/calendar.csv.gz), [listings](data/raw/snapshots/2026-06-30/listings.csv.gz) |
| September 25, 2026 | 9,939,684 | [Calendar](data/raw/snapshots/2026-09-25/calendar.csv.gz), [listings](data/raw/snapshots/2026-09-25/listings.csv.gz) |

The matched stay dates run from September 28, 2026 to July 2, 2027. The May 2020 data supports a separate historical comparison. [Inside Airbnb source](https://insideairbnb.com/get-the-data/)

| Result | Count |
|---|---:|
| Listings with matched stay dates | 23,988 |
| Matched listing-nights | 6,634,241 |
| Available in June and unavailable in September | 385,847 |
| Unavailable in June and available in September | 600,486 |
| Same availability in both snapshots | 5,647,908 |

We match valid calendar records on listing ID and stay date. Unavailable nights can be booked by a guest or blocked by a host. The snapshots show the state at observation time.

## Dashboard pages

- **Pipeline** shows raw values, the 22 cleaning steps, source code, SQLite tables, and the selective Parquet read.
- **Snapshots and Timeline** show changes for a district or for the same listing-night across snapshots.
- **Research** supports price and host comparisons, cleaning scenarios, and checks for missing observations.
- **Insights, Forecast, and Challenges** show historical evaluation and sealed forecasts. Live challenge results require a later observation.

## Run locally

From the assembled project directory, run:

```text
python -m pip install -r requirements.txt
python main.py serve --port 5012
```

Open the [dashboard](http://127.0.0.1:5012/). Run `python main.py snapshots` to rebuild the snapshot comparison or `python main.py verify-release` to rebuild and check the frozen reference results.

## Team

- [Contribution table and individual notes in one browser page](CONTRIBUTIONS.html)
- [Contribution notes for the repository](CONTRIBUTIONS.md)
