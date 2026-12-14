"""Cleaning steps 12-22: placeholders, names, postcodes, free text, lists, zeros and activity.

Every step fixes one problem with pandas' vectorized functions (no for loops over rows) and
reports how many values it touched, with one real example before and after.
"""
from __future__ import annotations

import pandas as pd

from .errors import DataError
from .steps import example, step

RARE_TYPE = 30            # property types with fewer listings become "Other"
NO_LIMIT = [1125, 2147483647]  # Airbnb's "no maximum" placeholders

DISTRICTS = {  # the data's ASCII spelling -> the real Turkish name
    "Adalar": "Adalar", "Arnavutkoy": "Arnavutköy", "Atasehir": "Ataşehir", "Avcilar": "Avcılar",
    "Bagcilar": "Bağcılar", "Bahcelievler": "Bahçelievler", "Bakirkoy": "Bakırköy", "Basaksehir": "Başakşehir",
    "Bayrampasa": "Bayrampaşa", "Besiktas": "Beşiktaş", "Beykoz": "Beykoz", "Beylikduzu": "Beylikdüzü",
    "Beyoglu": "Beyoğlu", "Buyukcekmece": "Büyükçekmece", "Catalca": "Çatalca", "Cekmekoy": "Çekmeköy",
    "Esenler": "Esenler", "Esenyurt": "Esenyurt", "Eyup": "Eyüpsultan", "Fatih": "Fatih",
    "Gaziosmanpasa": "Gaziosmanpaşa", "Gungoren": "Güngören", "Kadikoy": "Kadıköy", "Kagithane": "Kağıthane",
    "Kartal": "Kartal", "Kucukcekmece": "Küçükçekmece", "Maltepe": "Maltepe", "Pendik": "Pendik",
    "Sancaktepe": "Sancaktepe", "Sariyer": "Sarıyer", "Sile": "Şile", "Silivri": "Silivri", "Sisli": "Şişli",
    "Sultanbeyli": "Sultanbeyli", "Sultangazi": "Sultangazi", "Tuzla": "Tuzla", "Umraniye": "Ümraniye",
    "Uskudar": "Üsküdar", "Zeytinburnu": "Zeytinburnu",
}
TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")

@step(12, "Placeholder numbers mean 'no limit'", "maximum_nights, minimum_nights",
      "14,325 listings say 1125 nights (Airbnb's 'no limit') and one says 2,147,483,647, the largest 32-bit number.",
      "That one row alone makes the mean maximum stay 92,281 nights: about 250 years.",
      "isin([1125, 2147483647]) -> NaN ('no limit'); a minimum stay above 365 nights is also an error -> NaN.")
def nights(df):
    mx = pd.to_numeric(df["maximum_nights"])
    mn = pd.to_numeric(df["minimum_nights"])
    bad = mx.isin(NO_LIMIT)
    df["maximum_nights"] = mx.mask(bad)
    df["minimum_nights"] = mn.mask(mn > 365)
    return df, int(bad.sum() + (mn > 365).sum()), "2147483647", "NaN (no limit)"


@step(13, "Give districts their real Turkish names", "neighbourhood_cleansed, city",
      "Districts are written without Turkish letters ('Sisli'); the free-text city column has 701 spellings.",
      "Joins with any Turkish map or table fail; 'İstanbul', 'Istanbul' and 'istanbul' count as 3 cities.",
      "Series.map(DISTRICTS) for the 39 districts, then drop the city and neighbourhood columns.")
def districts(df):
    before = df["neighbourhood_cleansed"].copy()
    df["district"] = before.map(DISTRICTS)
    if df["district"].isna().any():
        raise DataError(f"Unknown district names: {sorted(before[df['district'].isna()].unique())}")
    df = df.drop(columns=["neighbourhood_cleansed", "neighbourhood", "city", "state"], errors="ignore")
    changed = before != df["district"]
    return df, int(changed.sum()), *example(before, df["district"], changed)


@step(14, "Keep only real Istanbul postcodes", "zipcode",
      "65 postcodes like '34', '0000', '3420' or '343333'.",
      "Grouping by postcode would invent dozens of fake areas.",
      "Remove spaces, keep values that str.fullmatch(r'34\\d{3}'); anything else becomes NaN.")
def zipcodes(df):
    before = df["zipcode"].copy()
    text = before.str.replace(r"\s", "", regex=True)
    df["zipcode"] = text.where(text.str.fullmatch(r"34\d{3}", na=False))
    bad = before.notna() & df["zipcode"].isna()
    return df, int(bad.sum()), *example(before, df["zipcode"], bad)


@step(15, "Read where the host lives", "host_location",
      "One place written in many ways: 'İstanbul, İstanbul, Turkey', 'Istanbul', 'TR'...",
      "We cannot answer 'how many hosts live in Istanbul?'.",
      "Lower-case, remove Turkish letters, str.contains('istanbul'). 'TR' alone stays unknown (NaN).")
def host_location(df):
    text = df["host_location"].str.translate(TR).str.casefold()
    known = text.notna() & ~text.isin(["tr", "turkey"])
    df["host_in_istanbul"] = text.str.contains("istanbul").where(known)
    return df, int(known.sum()), *example(df["host_location"], df["host_in_istanbul"], known)


@step(16, "Turn 'calendar updated' text into days", "calendar_updated",
      "Values like '2 months ago', 'a week ago', 'yesterday', 'never'.",
      "We cannot tell an abandoned listing from an active one.",
      "str.extract(number, unit) * days per unit, map the words; 'never' stays NaN.")
def calendar_updated(df):
    text = df["calendar_updated"].replace({"today": "0 days ago", "yesterday": "1 days ago",
                                           "a week ago": "1 weeks ago"})
    parts = text.str.extract(r"(\d+) (day|week|month)")
    days = pd.to_numeric(parts[0]) * parts[1].map({"day": 1, "week": 7, "month": 30})
    df["calendar_updated_days"] = days
    return df, int(days.notna().sum()), *example(df["calendar_updated"], days, days.notna())


@step(17, "Fix wrong-country labels and rare property types", "property_type",
      "43 types, including 'Casa particular (Cuba)' and 'Pension (South Korea)' in Istanbul.",
      "Charts get dozens of bars with 1 to 9 listings each.",
      "str.replace(r' \\(.*\\)', '') then types with fewer than 30 listings become 'Other' (value_counts).")
def property_types(df):
    before = df["property_type"].copy()
    t = before.str.replace(r" \(.*\)", "", regex=True)
    counts = t.value_counts()
    df["property_type"] = t.where(t.map(counts) >= RARE_TYPE, "Other")
    changed = before != df["property_type"]
    labelled = changed & before.str.contains(r"\(", na=False)
    return df, int(changed.sum()), *example(before, df["property_type"], labelled if labelled.any() else changed)


@step(18, "Turn the amenities list into numbers and flags", "amenities",
      "Amenities are one long text: '{TV,\"Cable TV\",Wifi,Kitchen,...}'.",
      "We cannot filter 'flats with wifi' or count amenities.",
      "str.count(',') + 1 for the count; str.contains('Wifi' / 'Kitchen' / 'Air conditioning') for flags.")
def amenities(df):
    a = df["amenities"].fillna("{}")
    df["amenities_count"] = a.str.count(",").add(1).where(a != "{}", 0)
    df["has_wifi"] = a.str.contains("Wifi")
    df["has_kitchen"] = a.str.contains("Kitchen")
    df["has_ac"] = a.str.contains("Air conditioning")
    return df, len(df), a.iloc[0][:40] + "...", f"{df['amenities_count'].iloc[0]} amenities, wifi={df['has_wifi'].iloc[0]}"


@step(19, "Count each host's listings ourselves", "host_listings_count",
      "Airbnb's host_listings_count disagrees with this city's data for 8,603 listings.",
      "Its count includes listings in other cities, so 'big hosts' look bigger than they are here.",
      "Use calculated_host_listings_count (counted in this data) and drop the other two columns.")
def host_listings(df):
    theirs = pd.to_numeric(df["host_listings_count"])
    ours = pd.to_numeric(df["calculated_host_listings_count"])
    df["host_listings"] = ours
    df = df.drop(columns=["host_listings_count", "host_total_listings_count"])
    diff = theirs != ours
    return df, int(diff.sum()), *example(theirs, ours, diff)


@step(20, "0 bedrooms is a studio; 0 beds is an error", "bedrooms, beds",
      "1,858 listings have 0 bedrooms and 743 have 0 beds although they host guests.",
      "Treating both zeros the same way either deletes studios or keeps impossible flats.",
      "Keep bedrooms = 0 (a studio is real); set beds = 0 to NaN with Series.mask.")
def beds(df):
    nums = ["accommodates", "bathrooms", "bedrooms", "beds", "availability_365", "number_of_reviews_ltm"]
    df[nums] = df[nums].apply(pd.to_numeric)
    zero = df["beds"] == 0
    df["beds"] = df["beds"].mask(zero)
    return df, int(zero.sum()), "0", "NaN"


@step(21, "Mark active listings", "number_of_reviews_ltm",
      "14,384 listings (61%) had no review, so no guest, in the last 12 months.",
      "Ghost listings make Istanbul's Airbnb market look twice as big as it is.",
      "active = number_of_reviews_ltm > 0. We keep all listings and say which numbers use active ones only.")
def active(df):
    df["active"] = df["number_of_reviews_ltm"] > 0
    return df, int((~df["active"]).sum()), "0 reviews in 12 months", "active=False"


@step(22, "Check coordinates and types", "latitude, longitude, id",
      "Coordinates and ids are text.",
      "A point outside Istanbul would land in the sea or another city on the map.",
      "pd.to_numeric, then a between() check on Istanbul's box (lat 40.8-41.6, lon 27.9-29.95).")
def coordinates(df):
    df["latitude"] = pd.to_numeric(df["latitude"])
    df["longitude"] = pd.to_numeric(df["longitude"])
    df["id"] = pd.to_numeric(df["id"])
    df["host_id"] = pd.to_numeric(df["host_id"])
    inside = df["latitude"].between(40.8, 41.6) & df["longitude"].between(27.9, 29.95)
    return df[inside], int((~inside).sum()), "-", "-"
