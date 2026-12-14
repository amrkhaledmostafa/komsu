# Cleaning report

How we turned Istanbul's raw Airbnb export into clean tables, one problem at a time.
Every step below is one function in [`komsu/steps_values.py`](komsu/steps_values.py) (steps 1–11) or
[`komsu/steps_text.py`](komsu/steps_text.py) (steps 12–22), and the numbers come from running
it on the real file. Run `python main.py run` and you get the same numbers; the dashboard's **Pipeline** page shows them too.

## The data set

- **Source:** [Inside Airbnb](http://insideairbnb.com), Istanbul, the detailed `listings.csv` export scraped
  19–25 May 2020 (licence CC BY 4.0). We use the original export as kept in the public repository
  [dagrewal/istanbul-airbnb-analysis](https://github.com/dagrewal/istanbul-airbnb-analysis) (`Data/Original Data.zip`).
- **What it holds:** 23,485 listings × 106 columns: price, host, district, coordinates, room type, reviews,
  ratings, amenities, booking rules. `data/raw/listings.csv.gz` is that file, unchanged, only compressed.
- **The large file:** `calendar.csv` from the same export, 8,572,617 rows (one per listing per day for a year),
  382 MB. It is too big for GitHub, so `python main.py download` fetches it (see the last section).

## The rule we followed

Read everything as **text** first (`dtype=str`), so nothing is guessed on the way in, then fix one problem per step
with pandas' vectorized functions (`str.replace`, `to_numeric`, `map`, `mask`, `where`, `fillna`, `groupby`), never a
`for` loop over rows. **No listing is deleted for a bad value**: the bad value becomes missing (`NaN`) or is
flagged, and the listing stays.

## The 22 steps

### 1. Drop empty and constant columns
*Column(s): 14 columns* · **14 columns touched**

- **Problem:** Columns like thumbnail_url are 100% empty; experiences_offered is 'none' in every row.
- **What it caused:** They carry no information but make every table wider and slower.
- **Fix:** Drop columns with one value or more than 90% missing (df.nunique, df.isna().mean).  
**Example:** `scrape_id, experiences_offered, thumbnail_url ...` → `dropped`

### 2. Check duplicate listings
*Column(s): id* · **0 values touched**

- **Problem:** A scrape can list the same listing twice.
- **What it caused:** Counting it twice would inflate every district total.
- **Fix:** Keep rows where df['id'].duplicated() is False. We checked: this scrape has no duplicates.

### 3. Turn money text into numbers
*Column(s): price, cleaning_fee, security_deposit, extra_people* · **65,032 values touched**

- **Problem:** Money is text like '$7,458.00'. The '$' is misleading: these are Turkish lira.
- **What it caused:** Text cannot be summed or compared: '$900' sorts after '$7,458'.
- **Fix:** str.replace(r'[$,]', '', regex=True) then pd.to_numeric; we label the unit TRY.  
**Example:** `$713.00` → `713.0`

### 4. A price of 0 is missing, not free
*Column(s): price* · **3 values touched**

- **Problem:** 3 listings cost 0 TRY a night.
- **What it caused:** A zero in the nightly price field would pull the average down and is treated as a missing price in this analysis.
- **Fix:** Replace 0 with NaN (Series.mask). The listing stays; only its price is unknown.  
**Example:** `0.0` → `nan`

### 5. Flag unbelievable prices
*Column(s): price* · **20 values touched**

- **Problem:** 17 listings ask more than 20,000 TRY a night (up to 74,586) and 3 ask 7 or 14 TRY.
- **What it caused:** One such row moves a district's mean price by hundreds of lira.
- **Fix:** Keep the listing but set price_suspect=True (price.between(20, 20,000) is False) and leave it out of price charts.  
**Example:** `74,586 TRY` → `price_suspect=True`

### 6. Missing fees mean 'no fee': fill with 0
*Column(s): cleaning_fee, security_deposit* · **28,908 values touched**

- **Problem:** The fee fields are empty for more than half of the listings.
- **What it caused:** Left empty, the total cost of a stay cannot be computed.
- **Fix:** fillna(0): for this analysis, we interpret a blank in these two fields as no fee.  
**Example:** `NaN` → `0.0`

### 7. Turn percent text into fractions
*Column(s): host_response_rate, host_acceptance_rate* · **28,605 values touched**

- **Problem:** Rates are text like '95%'; 10,296 listings have no response rate.
- **What it caused:** Text percentages cannot be averaged.
- **Fix:** str.rstrip('%') / 100. Missing stays missing: a host who never got a message has no rate, not 0%.  
**Example:** `100%` → `1.0`

### 8. Turn 't' and 'f' into True and False
*Column(s): host_is_superhost, instant_bookable, ...* · **164,389 values touched**

- **Problem:** Yes/no columns are the letters 't' and 'f'.
- **What it caused:** 'f' is a non-empty string, so Python treats it as True.
- **Fix:** Series.map({'t': True, 'f': False}) on every t/f column.  
**Example:** `f` → `False`

### 9. Parse dates
*Column(s): host_since, first_review, last_review, last_scraped* · **70,034 values touched**

- **Problem:** Dates are text.
- **What it caused:** We cannot compute 'days since the last review' from text.
- **Fix:** pd.to_datetime(format='%Y-%m-%d', errors='coerce'): a broken date becomes NaT, it does not crash.  
**Example:** `'2015-09-02' (text)` → `2015-09-02 (date)`

### 10. No reviews means 0 reviews a month
*Column(s): reviews_per_month* · **11,952 values touched**

- **Problem:** reviews_per_month is empty for the 11,952 listings that have no reviews at all.
- **What it caused:** Averages of review activity would skip half of Istanbul's listings.
- **Fix:** Here 0 is the truth: fillna(0) only where number_of_reviews == 0.  
**Example:** `NaN` → `0.0`

### 11. No reviews means no rating, NOT a rating of 0
*Column(s): review_scores_** · **12,554 values touched**

- **Problem:** 12,554 listings have no rating; 603 of them do have reviews.
- **What it caused:** Filling with 0 would make a new flat look like the worst place in Istanbul.
- **Fix:** Keep NaN on purpose, and convert the rest to numbers. Ratings are compared only among rated listings.  
**Example:** `NaN` → `NaN (kept)`

### 12. Placeholder numbers mean 'no limit'
*Column(s): maximum_nights, minimum_nights* · **14,339 values touched**

- **Problem:** 14,325 listings say 1125 nights (Airbnb's 'no limit') and one says 2,147,483,647, the largest 32-bit number.
- **What it caused:** That one row alone makes the mean maximum stay 92,281 nights: about 250 years.
- **Fix:** isin([1125, 2147483647]) -> NaN ('no limit'); a minimum stay above 365 nights is also an error -> NaN.  
**Example:** `2147483647` → `NaN (no limit)`

### 13. Give districts their real Turkish names
*Column(s): neighbourhood_cleansed, city* · **18,425 values touched**

- **Problem:** Districts are written without Turkish letters ('Sisli'); the free-text city column has 701 spellings.
- **What it caused:** Joins with any Turkish map or table fail; 'İstanbul', 'Istanbul' and 'istanbul' count as 3 cities.
- **Fix:** Series.map(DISTRICTS) for the 39 districts, then drop the city and neighbourhood columns.  
**Example:** `Uskudar` → `Üsküdar`

### 14. Keep only real Istanbul postcodes
*Column(s): zipcode* · **65 values touched**

- **Problem:** 65 postcodes like '34', '0000', '3420' or '343333'.
- **What it caused:** Grouping by postcode would invent dozens of fake areas.
- **Fix:** Remove spaces, keep values that str.fullmatch(r'34\d{3}'); anything else becomes NaN.  
**Example:** `3420` → `nan`

### 15. Read where the host lives
*Column(s): host_location* · **17,805 values touched**

- **Problem:** One place written in many ways: 'İstanbul, İstanbul, Turkey', 'Istanbul', 'TR'...
- **What it caused:** We cannot answer 'how many hosts live in Istanbul?'.
- **Fix:** Lower-case, remove Turkish letters, str.contains('istanbul'). 'TR' alone stays unknown (NaN).  
**Example:** `Istanbul, Istanbul, Turkey` → `True`

### 16. Turn 'calendar updated' text into days
*Column(s): calendar_updated* · **22,824 values touched**

- **Problem:** Values like '2 months ago', 'a week ago', 'yesterday', 'never'.
- **What it caused:** We cannot tell an abandoned listing from an active one.
- **Fix:** str.extract(number, unit) * days per unit, map the words; 'never' stays NaN.  
**Example:** `37 months ago` → `1110.0`

### 17. Fix wrong-country labels and rare property types
*Column(s): property_type* · **215 values touched**

- **Problem:** 43 types, including 'Casa particular (Cuba)' and 'Pension (South Korea)' in Istanbul.
- **What it caused:** Charts get dozens of bars with 1 to 9 listings each.
- **Fix:** str.replace(r' \(.*\)', '') then types with fewer than 30 listings become 'Other' (value_counts).  
**Example:** `Casa particular (Cuba)` → `Casa particular`

### 18. Turn the amenities list into numbers and flags
*Column(s): amenities* · **23,485 values touched**

- **Problem:** Amenities are one long text: '{TV,"Cable TV",Wifi,Kitchen,...}'.
- **What it caused:** We cannot filter 'flats with wifi' or count amenities.
- **Fix:** str.count(',') + 1 for the count; str.contains('Wifi' / 'Kitchen' / 'Air conditioning') for flags.  
**Example:** `{TV,"Cable TV",Internet,Wifi,Kitchen,"Sm...` → `13 amenities, wifi=True`

### 19. Count each host's listings ourselves
*Column(s): host_listings_count* · **8,603 values touched**

- **Problem:** Airbnb's host_listings_count disagrees with this city's data for 8,603 listings.
- **What it caused:** Its count includes listings in other cities, so 'big hosts' look bigger than they are here.
- **Fix:** Use calculated_host_listings_count (counted in this data) and drop the other two columns.  
**Example:** `20.0` → `19`

### 20. 0 bedrooms is a studio; 0 beds is an error
*Column(s): bedrooms, beds* · **743 values touched**

- **Problem:** 1,858 listings have 0 bedrooms and 743 have 0 beds although they host guests.
- **What it caused:** Treating both zeros the same way either deletes studios or keeps impossible flats.
- **Fix:** Keep bedrooms = 0 (a studio is real); set beds = 0 to NaN with Series.mask.  
**Example:** `0` → `NaN`

### 21. Mark active listings
*Column(s): number_of_reviews_ltm* · **14,384 values touched**

- **Problem:** 14,384 listings (61%) had no review, so no guest, in the last 12 months.
- **What it caused:** Ghost listings make Istanbul's Airbnb market look twice as big as it is.
- **Fix:** active = number_of_reviews_ltm > 0. We keep all listings and say which numbers use active ones only.  
**Example:** `0 reviews in 12 months` → `active=False`

### 22. Check coordinates and types
*Column(s): latitude, longitude, id* · **0 values touched**

- **Problem:** Coordinates and ids are text.
- **What it caused:** A point outside Istanbul would land in the sea or another city on the map.
- **Fix:** pd.to_numeric, then a between() check on Istanbul's box (lat 40.8-41.6, lon 27.9-29.95).

## The hard decisions: 0 or missing?

The same empty cell means different things in different columns. Filling every gap with 0 would be wrong, and so
would keeping every gap.

| Column | Empty or 0 means | What we did | Why |
|---|---|---|---|
| `reviews_per_month` (no reviews) | the listing has 0 reviews | **fill 0** | 0 reviews a month is the truth |
| `cleaning_fee`, `security_deposit` | the host charges no fee | **fill 0** | the guest pays 0; other hosts typed `$0.00` for the same thing |
| `review_scores_rating` (no reviews) | nobody has rated it yet | **keep missing** | 0 would make a new flat the worst in Istanbul |
| `host_response_rate` | the host never got a message | **keep missing** | "no messages" is not "answers 0%" |
| `price` = 0 | not a real price | **make missing** | zero is treated as a missing nightly price in this dataset |
| `bedrooms` = 0 | a studio | **keep 0** | a studio really has no separate bedroom |
| `beds` = 0 (with guests) | a data error | **make missing** | a flat for 2 guests has at least one bed |
| `maximum_nights` = 1125 or 2,147,483,647 | "no limit" | **make missing** | one row of 2,147,483,647 makes the mean 250 years |

**A unit with no conversion factor:** the money columns carry a `$` sign, but the values are Turkish lira (Inside
Airbnb's export uses a generic currency symbol here). We have no exchange rate inside the data, so we do **not** convert: we remove the
sign and label every price TRY.

## The large data set and Parquet (bonus)

1. `python main.py download` fetches the original zip (66 MB) and keeps `data/raw/calendar.csv` (382 MB).
2. `python main.py calendar` reads it in chunks of 1 million rows (`pd.read_csv(chunksize=...)`, only 5 of 7 columns),
   cleans each chunk the same way (`'$171.00'` → 171.0, `'t'/'f'` → True/False, text → date, 0 TRY → missing,
   placeholder nights → missing) and appends it to `out/calendar.parquet`: **8,572,617 rows, approximately 3.1 MB in the packaged output**.
3. `python read_parquet.py` is a separate script. It asks Parquet for **3 of the 5 columns** and, with `filters`,
   only the rows of the 9,101 active listings: it loads **3,322,094 of 8,572,617 rows**. It saves one row per month
   in the database for the dashboard.

**Nuance:** in the calendar, "unavailable" means *booked by a guest or closed by the host*; the data cannot tell
them apart. So we keep the calendar's own word, "unavailable", and never write "booked" (which would leave out the
host) or "closed" (which would leave out the guest).
