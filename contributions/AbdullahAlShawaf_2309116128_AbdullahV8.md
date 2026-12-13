# Abdullah Al Shawaf - 2309116128

My part: the cleaning code and steps 1 to 11.

steps.py has the @step decorator, so each fix keeps its explanation next to it. cleaning.py reads the raw file as text and runs all 22 steps in order.
In steps_values.py I did steps 1-11: empty columns, duplicates, prices written as text, 0 prices, suspect prices, fees, percentages, t/f columns, dates, reviews per month and ratings.
I also wrote checks.py: 11 checks that run by themselves after the cleaning (no price of 0 left, 1.5 stays 1.5, no listing lost, dates and ranges), and test_pipeline.py, which also tests a run that is stopped half way.
