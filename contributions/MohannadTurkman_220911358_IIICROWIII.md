# Mohannad Turkman - 220911358

My part: the big calendar file, Parquet (the bonus) and the alerts.

calendar.py downloads the calendar (8.5 million rows), cleans it in batches of 1 million rows and saves each batch as soon as it is done, so a stopped run goes on from the first missing batch. Each batch is checked for nights that were already in an earlier batch. At the end it joins them into one Parquet file (382 MB of CSV down to approximately 3.1 MB in the packaged output).
read_parquet.py is the separate script that reads only 3 of the 5 columns and only the active listings' rows, then saves two results in the database: one row per month, and one row per listing per month for the cheaper-or-pricier comparison.
I also moved our alert system from Project 2 into this pipeline: alerts.py finds every value the cleaning rejected (844 on the real file), keeps each one with its listing id and raw value, and makes one alert per check. The Alerts page (alerts.html) shows them, and run --notify sends the summary to a phone like before.
Also test_read_parquet.py, test_calendar.py, test_alerts.py and the alerts screenshot.

## Komşu Prime development and integration

- Extended the Istanbul dataset to four dated snapshots and built the DuckDB matching, monthly transition summaries, and listing-night timeline. Added selective views by district, room type, month, and time until stay, with CSV exports and source fingerprints.
- Added snapshot downloads, catalog refresh, validation, and scheduled updates. Integrated alert delivery and tested recovery from malformed inputs without losing the last published data.
- Developed chronological prediction evaluation, historical baselines, calibration, adjustable thresholds, and an individual stay-date forecast explorer. Prepared sealed prospective challenges for Istanbul and Athens and a Barcelona challenge that awaits an independent reveal.
- Added research on market turnover, host portfolios, inflation-adjusted prices, holidays, transit proximity, and comparisons with Athens. Extended the research lab with cleaning-rule scenarios, listing-level resampling, holiday reference tests, and sensitivity to missing observations.
- Built the host influence test that finds the smallest set of accounts whose removal reverses a price-cohort comparison. Added the Athens policy lab with official district boundaries, comparison controls, and coverage diagnostics.
- Added DuckDB and pandas performance comparisons, regression and recovery checks, and one-command verification of the frozen release. Extended the Pipeline page with source snippets.
- Packaged the five delivery archives and checked that they assemble into a working copy.
