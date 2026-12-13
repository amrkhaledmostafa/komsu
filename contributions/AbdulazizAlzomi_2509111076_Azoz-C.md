# Abdulaziz Alzomi - 2509111076

My part: the database and the charts.

database.py saves the clean data in SQLite (listings, hosts, districts, the cleaning log and a raw sample).
charts.py makes the Plotly charts: the density map (in small squares of about 200 m, so the shape of Istanbul is clear), districts, host sizes, prices on a log scale, the calendar line, and the two charts of the cheaper-or-pricier comparison (two bars with the number of listings on each, and a line for every month).
Also the dashboard CSS, the screenshots in docs/ and test_database.py.
