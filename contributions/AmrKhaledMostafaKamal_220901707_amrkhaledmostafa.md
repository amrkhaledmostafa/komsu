# Amr Khaled Mostafa Kamal - 220901707

My part: the data set, the web app and the command line.

I found the Istanbul Airbnb data (23,485 listings, 106 columns) and went through the columns to list what was wrong with them.
I wrote web.py (the dashboard with the district filter, the alerts and pipeline pages), the templates, and cli.py with the run / report / download / calendar / serve commands (and run --notify).
I wrote pipeline.py, which runs the stages and saves each one as soon as it is done, so a run that stops goes on from where it stopped, and builds the database in a separate file so the old one is never left half written. On the dashboard I added the panel for the last run: run time, rows read, rejected values, the checks, the dates and the duplicates between batches, and the cheaper-or-pricier card with its district, month and room filters.
I added the Run page (live.py and run.html): one button in the app starts the same pipeline as `python main.py run`, and every stage shows up the moment it is done: the raw file, each of the 22 cleaning steps with rows touched and a real before -> after example, the rejected values, the 11 checks and the database. A second click while a run is going is refused, and a run that fails leaves the old database as it was.
Also README.md, main.py and test_web.py (with the tests for the Run page).
