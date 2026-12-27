#!/usr/bin/env python3
"""
CWQT (Community Water Quality Testing) maps & charts
=====================================================

Reads the CWQT master data workbook (downloaded from Google Sheets as .xlsx)
and produces maps and charts of Enterococcus results.

    python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx
    python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx --out figures --window-end 2026-08-31
    python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx --site-pngs      # also each site's charts as PNGs
    python cwqt_visualize.py                          # download the master sheet straight from Google Sheets
    python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx --no-rain-update  # no rainfall downloads

Download the sheet from Google Sheets with File > Download > Microsoft Excel (.xlsx).
The web pages' look and wording live in templates/ (map.html, charts.html, cwqt.css);
keep that folder next to this script.
Thresholds, the wet-weather definition and the season dates are in the CONFIGURATION
section below.

Outputs (written to ./cwqt_outputs by default)
----------------------------------------------
  index.html                         Interactive map (the "Data Portal"): season layers, basemaps,
                                     extra layers from data/ (partner labs, outfalls, green
                                     infrastructure), popups with a mini trend chart, a link to the
                                     site's PDF and a "See raw data" link.
  layers/*.json                      Web-ready copies of the extra map layers.
  charts.html                        Charts page: the current season's latest results or summary.
  season-YYYY.html                   Charts page: the summary of each past season (see season_pages.py).
  charts-all-years.html              Charts page: every chart below, with a short description.
  data-sources.html                  Data Disclosures & Sources page.
  cwqt.css, charts.css, cwqt.js      Shared look and behavior of the pages (copied from templates/).
  assets/, *.png icons, favicon.ico, site.webmanifest, sitemap.xml
                                     Logos, icons, link preview, home-screen app settings, page list.
  1_program_trend.png                Program-wide water quality by season, wet vs dry weather
  2_waterbody_comparison.png         Recent geomean by waterbody, one dot per site
  3_rainfall_effect.png              How results change with rainfall in the 72 hours before (to 8am)
  4_rain_recovery.png                How bacteria fall in the days after rain, by kind of waterbody
  5_green_infrastructure.png         Green infrastructure built per year (running total), the pipeline,
                                     and the most common types (from the DEP files in data/)
  6_latest_30_days_by_waterbody.png  Latest 30-day geomean by waterbody, one dot per site
  7_site_by_season_heatmap.png       Every site x every season, colored by seasonal geomean
  site_timeseries.pdf                Every site, three pages each: (1) seasonal geomean by year,
                                     (2) rainfall, (3) every regular-season sample, by season
  sites/site-NNN.pdf                 The same three pages for each site on its own (linked from the map)
  tables/*.csv                       The numbers behind every chart (open in Sheets/Excel), and
                                     rainfall_by_sample.csv: each sample's rainfall and its source
  data_quality_report.txt            Things in the workbook worth fixing

Requirements:  pip install pandas openpyxl matplotlib
               (plus google-auth requests only if downloading a private sheet)

How values are treated (matches the workbook FAQ and the GeoMean tabs)
----------------------------------------------------------------------
  * "<10"     -> 10      (non-detect, shown as the detection limit)
  * ">24196"  -> 24196   (above IDEXX upper limit with 10 ml dilution)
  * ">6000"   -> 6000    (same idea, other dilution)
  * Rainfall = PRISM's estimate for each site's location, 72 hours ending 8am on sampling day
    (downloaded and stored by rainfall.py). The sheet's Central Park columns are the backup;
    in those, "Trace" -> 0.0 in and "0.45 (3.2 snow)" -> 0.45 in
  * Geometric mean = exp(mean(ln(MPN)))
"""

from __future__ import annotations

import argparse
import csv
import functools
import html
import json
import math
import os
import re
import sys
import warnings
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import matplotlib
import numpy as np
import pandas as pd

import bronx_river
import rainfall
import season_pages

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.colors import ListedColormap  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator  # noqa: E402
from matplotlib.transforms import Bbox, offset_copy  # noqa: E402

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")

# =============================================================================
# CONFIGURATION: edit these to change thresholds, colors or definitions
# =============================================================================

# Sheet / column names in the workbook. Columns are found by these names, so
# moving or inserting columns is fine; renaming them is not.
DATA_SHEET = "Data"
INFO_SHEET = "Information"
ALT_NAMES_SHEET = "Site Names + Site IDs"

COL_SITE = "Site"
COL_SITE_ID = "Site ID"
COL_DATE = "Full Date"
COL_TIME = "Sample Time"
COL_MPN = "Most Probable Number (MPN) of Enterococcus colonies per 100 ml"
COL_NOTES = "Notes"
# Rainfall. Each sample uses PRISM's daily rainfall at its site (see rainfall.py), where a "day" is
# the 24 hours ending 8am. "Wet weather" = the last RAIN_DAYS days (72 hours ending 8am on sampling
# day) add up to at least WET_WEATHER_INCHES.
RAIN_DAYS = 3
WET_WEATHER_INCHES = 0.25
RAIN_PERIOD = f"{RAIN_DAYS * 24} hours ending 8am on sampling day"     # how the charts say it
# The sheet's daily rainfall columns (inches, Central Park, calendar days), most recent day first.
# They're the backup for samples PRISM has no rainfall for yet, and are kept for reference.
RAIN_COLS = [
    "Day of Collection Precipitation (Thursday)",
    "Previous Day Precipitation (Wednesday)",
    "Previous Tuesday Precipitation",
    "Previous Monday Precipitation",
    "Previous Sunday Precipitation",
    "Previous Saturday Precipitation",
    "Previous Friday Precipitation",
]

# Water quality categories (NYC DOH primary contact, the same green/yellow/red
# scheme used on the "30 Day GeoMean Primary Contact" tab).
GOOD_MAX = 35                # geomean <= 35  -> acceptable for primary contact
ADVISORY_MAX = 104           # 35-104 -> advisory;  > 104 -> closure-level
SINGLE_SAMPLE_LIMIT = 104    # single-sample threshold used for "% of samples over"
MIN_SAMPLES_FOR_GEOMEAN = 5  # standards call for >= 5 samples in a 30-day geomean
AVERAGE_SPLITS = False       # False (the portal's setting since Dec 2026): use only the main (primary)
                             # result, like the GeoMean tabs. True (or --average-splits) averages
                             # lab/field splits and duplicates recorded in Notes with the main result,
                             # as the sheet's FAQ says ("Average the values").

# NYS DEC class-specific criteria (geomean, statistical threshold value), shown
# in map popups. Class I numbers are DEC's 72/266 criteria used on the Class I tab.
DEC_CRITERIA = {"SB": (35, 130), "SA": (35, 130), "I": (72, 266)}

# NJ DEP Surface Water Quality Standards (N.J.A.C. 7:9B-1.14(d)1) enterococci criteria (geomean,
# statistical threshold value; 90-day period), shown in map popups for sites with an
# "NJ SWQS Classification" on the Information tab. A site with an NJ class shows only its NJ DEP
# class, not its NYS DEC class. Only SE1 and SC have enterococci criteria; dual classes such as
# FW2-NT/SE1 are shown with the SE1 numbers. Other classes (SE2, SE3, FW2-NT, ...) use a different
# indicator, so their popups just name the class, like NYS DEC classes without criteria.
NJ_CRITERIA = {"SE1": (30, 110), "SC": (30, 110), "FW2-NT/SE1": (30, 110)}
COL_NJ_CLASS = "NJ SWQS Classification"   # optional Information-tab column
# Recognized NJ class codes (anything else gets a note in the data-quality report, to catch typos)
NJ_CLASS_PATTERN = r"(FW1|FW2-(NT|TM|TP)|PL|SE[123]|SC)(\(C[12]\))?(/(SE[123]|SC)(\(C[12]\))?)?"

# How many recent seasons to use for "recent average" charts (waterbody chart).
RECENT_SEASONS = 5

# Where a sample comes from (the "source" column): the CWQT master sheet, or a partner's own monitoring.
# So far that's the Bronx River Alliance (see bronx_river.py), whose results are used everywhere on the
# portal. Its sites are among the most contaminated and have changed over the years, which moves the
# "typical site" line in chart 1 (2022: 98 without them, 135 with them). Set
# TREND_INCLUDES_PARTNER_DATA to False to leave them out of that chart.
CWQT = "CWQT"
CWQT_SHEET_ID = "1813b2nagaxZ80xRfyMZNNKySZOitro5Nt7W4E9WNQDA"      # the master Google Sheet (public, view only)
TREND_INCLUDES_PARTNER_DATA = True

# Regular sampling season (month, day), inclusive. Seasonal statistics use only
# samples in this window; winter / post-season samples are kept out of them.
# (The first Thursday of October has usually been the last regular-season test.)
SEASON_START = (5, 1)
SEASON_END = (10, 5)

# Colors. Status colors are reserved for good / advisory / poor and are always
# paired with a text label. SERIES is for ordinary data marks.
COLOR_GOOD = "#0ca30c"
COLOR_ADVISORY = "#fab219"
COLOR_POOR = "#d03b3b"
COLOR_NODATA = "#c3c2b7"
SERIES = "#0d4ab2"          # SWIM blue - main series
SERIES_2 = "#eb6834"        # orange    - second series (wet weather)
INK = "#092e6e"             # SWIM navy - titles and text
INK_2 = "#4f5d78"
MUTED = "#8a93a6"
GRID = "#e4e7ee"
SURFACE = "#ffffff"

# Kinds of waterbody, used by the "recovery after rain" chart. Waterbodies not listed count as
# "Major rivers & harbor"; SITE_GROUP_OVERRIDES moves single sites (enclosed basins, inlets).
WATERBODY_GROUPS = {
    "Creeks, canals & basins": ["Newtown Creek", "Gowanus Canal", "Coney Island Creek", "Flushing Creek",
                                "Bronx River", "Bronx Kill", "Hutchinson River", "Saw Mill River", "Rahway River",
                                "Grassy Sprain Brook"],
    "Bays & coves": ["Flushing Bay", "Little Neck Bay", "Jamaica Bay", "Sheepshead Bay"],
    "Lakes": ["Prospect Park Lake", "Meadow Lake", "Kissena Lake", "Willow Lake", "Van Cortlandt Park Lake"],
}
SITE_GROUP_OVERRIDES = {2: "Creeks, canals & basins",    # Wallabout Channel
                        15: "Creeks, canals & basins",   # Anable Basin
                        55: "Creeks, canals & basins",   # Bushwick Inlet
                        74: "Creeks, canals & basins",   # Bush Terminal inner lagoon
                        88: "Creeks, canals & basins",   # Hammond Creek
                        27: "Creeks, canals & basins",   # Paerdegat Basin
                        99: "Creeks, canals & basins"}   # Gerritsen Creek
GROUP_COLORS = {"Major rivers & harbor": "#0d4ab2", "Creeks, canals & basins": "#eb6834",
                "Bays & coves": "#2f9e8f"}               # checked for color-blind separation

# Order of the key on the "recovery after rain" chart (matches the order of the lines, top to bottom)
RECOVERY_LEGEND_ORDER = ["Creeks, canals & basins", "Bays & coves", "Major rivers & harbor"]

# Green infrastructure chart. It reads the files, status rule and construction dates of this map
# layer in data/layers.json, and sorts asset types with the green-grey list there (everything
# else counts as vegetated), so the chart always matches the map.
GI_LAYER = "gi_vegetated"
GI_GREEN_GREY_LIST = "green_grey_types"
GI_COLORS = {"Vegetated": "#2b8a3e", "Green-grey": "#9aa892"}      # same as the map; checked for
GI_BORDERS = {"Vegetated": "#17602a", "Green-grey": "#56654f"}     # color-blind separation
GI_FIRST_YEAR = 2010       # the cumulative bars start here (earlier installations are included)
GI_TOP_TYPES = 6           # the pie shows this many types, plus "Other"

# Web pages. CHARTS_TITLE is the charts page's name everywhere it appears (its title, the map's button, the
# browser tab), so changing it here renames the page.
CHARTS_TITLE = "Results & Trends"
CHARTS_SHORT = "Results"      # the map's button on phones
APP_NAME = "CWQT Data"        # under the icon on a phone's home screen (about 12 characters fit)
# For each page: "title" is for the browser tab and search results, "share" is the title people see when the
# link is texted or posted, and "description" is shown under it. Past seasons write their own.
PAGES = {
    "map": {"title": "NYC Water Quality Map · Community Water Quality Testing",
            "share": "NYC Water Quality Map · Community Water Quality Testing",
            "description": "Is the water clean where you are? See Enterococcus bacteria results for {sites} sites on New York City and "
                           "New Jersey waterways, sampled by community scientists since {first}."},
    "charts": {"title": f"{{season}} Water Quality in NYC Waterways · {CHARTS_TITLE}",
               "share": "NYC water quality: {season} season results"},
    "season": {"title": f"{{season}} Water Quality in NYC Waterways · {CHARTS_TITLE}",
               "share": "NYC water quality: {season} season results"},
    "all": {"title": f"NYC Water Quality, {{first}}–{{last}} · {CHARTS_TITLE}",
            "share": "NYC water quality trends, {first}–{last}",
            "description": "Are New York City's waterways getting cleaner? Charts of {samples} Enterococcus samples from {sites} "
                           "sites since {first}: trends, rain, recovery and green infrastructure."},
    "sources": {"title": "Data Disclosures & Sources · Community Water Quality Testing",
                "share": "Data disclosures and sources · CWQT Data Portal",
                "description": "Where the Community Water Quality Testing Data Portal's water quality, rainfall, sewer, flood and green "
                               "infrastructure data comes from, with dates, licenses and limitations."},
}

CATEGORY_LABELS = {
    "good": f"Good: ≤ {GOOD_MAX}",
    "advisory": f"Advisory: {GOOD_MAX}–{ADVISORY_MAX}",
    "poor": f"Poor: > {ADVISORY_MAX}",
    "nodata": "No data",
}
CATEGORY_COLORS = {"good": COLOR_GOOD, "advisory": COLOR_ADVISORY,
                   "poor": COLOR_POOR, "nodata": COLOR_NODATA}


# =============================================================================
# LOADING & CLEANING
# =============================================================================

@dataclass
class QAIssue:
    category: str
    detail: str


def _norm(s) -> str:
    """Normalize a site name for matching (case, spaces, punctuation)."""
    s = str(s).lower().strip()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_mpn(v):
    """Return (numeric_value, censor_flag) for one MPN cell.

    censor_flag is '<' for non-detects, '>' for above-range, '' otherwise.
    """
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return np.nan, ""
    if isinstance(v, (int, float, np.integer, np.floating)):
        return float(v), ""
    s = str(v).strip().replace(",", "")
    m = re.fullmatch(r"([<>])?\s*(\d+(?:\.\d+)?)", s)
    if not m:
        return np.nan, "?"
    return float(m.group(2)), (m.group(1) or "")


def parse_rain(v) -> float:
    """'Trace' -> 0, '0.45 (3.2 snow)' -> 0.45, numbers pass through."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return np.nan
    if isinstance(v, (int, float, np.integer, np.floating)):
        return float(v)
    s = str(v).strip().lower()
    if s.startswith("trace") or s in {"t", "tr"}:
        return 0.0
    m = re.match(r"(\d*\.?\d+)", s)
    return float(m.group(1)) if m else np.nan


def _find_header_row(raw: pd.DataFrame, must_contain: str) -> int:
    for i in range(min(len(raw), 40)):
        if any(str(x).strip() == must_contain for x in raw.iloc[i].tolist()):
            return i
    raise ValueError(f"Could not find a header row containing '{must_contain}'")


def load_sites(xlsx: Path, qa: list[QAIssue]) -> pd.DataFrame:
    """Site table from the Information tab (one row per site, with coordinates)."""
    raw = pd.read_excel(xlsx, sheet_name=INFO_SHEET, header=None)
    hdr = _find_header_row(raw, "Latitude")
    cols = [str(c).strip() for c in raw.iloc[hdr].tolist()]
    body = raw.iloc[hdr + 1:].copy()
    body.columns = cols

    # The tab has two "Site ID" columns; use the one immediately after the name.
    name_idx = next(i for i, c in enumerate(cols) if c.startswith("Table of Contents - Site"))
    sites = pd.DataFrame({
        "site": body.iloc[:, name_idx],
        "site_id": body.iloc[:, name_idx + 1],
    })
    keep = {
        "Currently Testing": "currently_testing",
        "Waterbody": "waterbody",
        "Borough/State": "borough",
        "Neighborhood/Town": "neighborhood",
        "Latitude": "lat",
        "Longitude": "lon",
        "NYS DEC Water Body Classification": "dec_class",
    }
    for src, dst in keep.items():
        idx = cols.index(src)
        sites[dst] = body.iloc[:, idx].values
    sites = sites.dropna(subset=["site"])
    sites = sites[pd.to_numeric(sites["site_id"], errors="coerce").notna()].copy()
    sites["site_id"] = sites["site_id"].astype(int)
    sites["site"] = sites["site"].astype(str).str.strip()
    sites["lat"] = pd.to_numeric(sites["lat"], errors="coerce")
    sites["lon"] = pd.to_numeric(sites["lon"], errors="coerce")
    sites["currently_testing"] = sites["currently_testing"].astype(str).str.strip().str.lower().eq("x")
    sites["dec_class"] = sites["dec_class"].fillna("").astype(str).str.strip()
    # Optional NJ class column; NJ dual classes are written like "FW2-NT/SE1".
    if COL_NJ_CLASS in cols:
        sites["nj_class"] = body.iloc[:, cols.index(COL_NJ_CLASS)].values
        sites["nj_class"] = (sites["nj_class"].fillna("").astype(str).str.strip().str.upper()
                             .str.replace(r"\s*/\s*", "/", regex=True))
    else:
        sites["nj_class"] = ""
    for _, r in sites[sites.nj_class != ""].iterrows():
        if not re.fullmatch(NJ_CLASS_PATTERN, r.nj_class):
            qa.append(QAIssue("NJ class",
                f"Site {r.site_id} '{r.site}': '{r.nj_class}' doesn't look like an NJ SWQS class "
                f"(e.g. SE1, SE2, FW2-NT/SE1). The popup shows it as written, with no criteria."))
    sites["waterbody"] = sites["waterbody"].fillna("Unknown").astype(str).str.strip()
    sites["site_code"] = ""       # a partner's own code, for sites that aren't in the master sheet

    # Coordinate sanity checks (NYC area: lat ~40.4-41.2, lon ~ -74.6 to -73.6)
    for _, r in sites.iterrows():
        if pd.notna(r.lon) and r.lon > 0:
            qa.append(QAIssue("Coordinates",
                f"Site {r.site_id} '{r.site}': longitude {r.lon} is positive "
                f"(missing minus sign). Using {-r.lon} for maps."))
        if pd.isna(r.lat) or pd.isna(r.lon):
            qa.append(QAIssue("Coordinates", f"Site {r.site_id} '{r.site}' has no coordinates."))
    sites.loc[sites["lon"] > 0, "lon"] *= -1

    dups = sites[sites.site_id.duplicated(keep=False)]
    for sid, g in dups.groupby("site_id"):
        qa.append(QAIssue("Site IDs", f"Site ID {sid} is used for: {'; '.join(g.site)}"))
    return sites.drop_duplicates("site_id").reset_index(drop=True)


def _name_to_id_lookup(xlsx: Path, sites: pd.DataFrame) -> dict[str, int]:
    lookup = {_norm(n): i for n, i in zip(sites.site, sites.site_id)}
    try:
        alt = pd.read_excel(xlsx, sheet_name=ALT_NAMES_SHEET)
        id_col = alt.columns[0]
        for _, r in alt.iterrows():
            if pd.isna(r[id_col]):
                continue
            for c in alt.columns[1:]:
                if pd.notna(r[c]):
                    lookup.setdefault(_norm(r[c]), int(r[id_col]))
    except (ValueError, KeyError):
        pass
    return lookup


_SPLIT_WORD = re.compile(r"split|duplicate", re.I)
_SPLIT_NOISE = re.compile(r"\d{1,2}:\d{2}\s*(?:[AP]\.?M\.?)?"          # times: 9:45 AM, 10:30
                          r"|\d+(?:\.\d+)?\s*(?:m|ft|in|\"|')\s*down"   # depths: 1 m down, 2" down
                          r"|\*.*$", re.I)                              # trailing *remarks
_SPLIT_NUM = re.compile(r"[<>]?\s*\d+(?:\.\d+)?")


def split_value(note) -> float:
    """The MPN of a lab/field split or duplicate written in Notes, or NaN if the note has none.
    Handles "<10 (lab split)", "Lab Split = 75", "Split: 52", "41 (lab duplicate)",
    "183 (1:10 PM Field Split)", "30 (1 m down Field Split 9:45 AM)" and similar."""
    if not isinstance(note, str) or not _SPLIT_WORD.search(note):
        return np.nan
    m = _SPLIT_NUM.search(_SPLIT_NOISE.sub(" ", note))
    return parse_mpn(m.group(0).replace(" ", ""))[0] if m else np.nan


def load_samples(xlsx: Path, sites: pd.DataFrame, qa: list[QAIssue],
                 average_splits: bool = AVERAGE_SPLITS) -> pd.DataFrame:
    """One row per sample, cleaned. Values come from the workbook's last
    calculated values (Google Sheets includes these when you download .xlsx)."""
    d = pd.read_excel(xlsx, sheet_name=DATA_SHEET)
    d.columns = [str(c).strip() for c in d.columns]
    missing = [c for c in [COL_SITE, COL_DATE, COL_MPN] if c not in d.columns]
    if missing:
        sys.exit(f"Data tab is missing expected column(s): {missing}")
    d = d.dropna(subset=[COL_SITE, COL_DATE], how="any").copy()

    out = pd.DataFrame({
        "site_name_in_data": d[COL_SITE].astype(str).str.strip(),
        "date": pd.to_datetime(d[COL_DATE], errors="coerce"),
        "raw_mpn": d[COL_MPN],
        "notes": d.get(COL_NOTES, pd.Series(index=d.index, dtype=object)),
        "row": d.index + 2,  # spreadsheet row number, for QA messages
    })

    # Site ID: use the sheet's value; if blank/error, look the name up.
    lookup = _name_to_id_lookup(xlsx, sites)
    sid = pd.to_numeric(d.get(COL_SITE_ID), errors="coerce")
    by_name = out["site_name_in_data"].map(lambda n: lookup.get(_norm(n)))
    out["site_id"] = sid.fillna(by_name)
    unresolved = out["site_id"].isna()
    for n, g in out[unresolved].groupby("site_name_in_data"):
        qa.append(QAIssue("Site IDs", f"'{n}' ({len(g)} rows, e.g. row {g.row.iloc[0]}) "
                                      "has no Site ID and no matching name in Information."))
    out = out[~unresolved].copy()
    out["site_id"] = out["site_id"].astype(int)

    unknown = set(out.site_id) - set(sites.site_id)
    for s in sorted(unknown):
        qa.append(QAIssue("Site IDs", f"Site ID {s} appears in Data but not in Information."))

    # Name in Data vs. name in Information for the same ID
    info_name = sites.set_index("site_id")["site"]
    mism = out[out.site_id.map(info_name).map(_norm) != out.site_name_in_data.map(_norm)]
    for (sid_, n), g in mism.groupby(["site_id", "site_name_in_data"]):
        qa.append(QAIssue("Site names",
            f"Data row(s) {g.row.min()}–{g.row.max()} ({len(g)}): '{n}' vs Information "
            f"'{info_name.get(sid_, '?')}' (ID {sid_})."))

    # MPN
    parsed = out["raw_mpn"].map(parse_mpn)
    out["mpn"] = parsed.map(lambda t: t[0])
    out["censor"] = parsed.map(lambda t: t[1])
    for _, r in out[out.censor == "?"].iterrows():
        qa.append(QAIssue("MPN values", f"Row {r.row}: unreadable MPN '{r.raw_mpn}'."))
    blank = out[out.mpn.isna() & (out.censor != "?")]
    if len(blank):
        qa.append(QAIssue("MPN values",
            f"{len(blank)} row(s) have a date and site but no MPN result "
            f"(rows {', '.join(map(str, blank.row.head(10)))}"
            f"{'…' if len(blank) > 10 else ''})."))

    # Lab/field splits and duplicates recorded in Notes, e.g. "<10 (lab split)", "Lab Split = 75",
    # "183 (1:10 PM Field Split)". mpn_main keeps the main result (what the GeoMean tabs use).
    out["split_mpn"] = out["notes"].map(split_value)
    out["mpn_main"] = out["mpn"]
    if average_splits:  # FAQ: "Average the values"
        has = out.split_mpn.notna() & out.mpn.notna()
        out.loc[has, "mpn"] = (out.loc[has, "mpn"] + out.loc[has, "split_mpn"]) / 2

    # The sheet's Central Park rain, by day (add_rainfall() uses it where PRISM has nothing yet)
    for k, c in enumerate(RAIN_COLS):
        out[f"central_park_{k}"] = d[c].map(parse_rain) if c in d.columns else np.nan

    out["year"] = out.date.dt.year
    out["in_season"] = _in_season(out.date)
    out = out.merge(sites[["site_id", "site", "waterbody", "borough", "dec_class",
                           "lat", "lon", "currently_testing"]], on="site_id", how="left")
    out = out.dropna(subset=["date", "mpn"]).sort_values(["site_id", "date"]).reset_index(drop=True)
    out["source"] = CWQT

    # Other QA observations
    wd = out.date.dt.day_of_week
    nthu = int((wd != 3).sum())
    if nthu:
        qa.append(QAIssue("Rainfall",
            f"{nthu} samples were not collected on a Thursday, but the sheet's rainfall columns are "
            "labeled by weekday (e.g. 'Previous Day Precipitation (Wednesday)'). This only matters "
            "where those columns are used as the backup for PRISM."))
    dupe = out[out.duplicated(["site_id", "date"], keep=False)]
    if len(dupe):
        groups = dupe.groupby(["site_id", "date"]).row.apply(lambda r: "/".join(map(str, r)))
        more = "…" if len(groups) > 10 else ""
        qa.append(QAIssue("Duplicates",
            f"{len(groups)} site+date combinations have more than one row (Data rows "
            f"{', '.join(groups.head(10))}{more}). Geomeans count each row."))
    qc_re = re.compile(r"incubat|CFU|sterile|processed \d|hours", re.I)
    qc = out[out.notes.astype(str).str.contains(qc_re) & out.notes.notna()]
    for note, g in qc.groupby("notes"):
        qa.append(QAIssue("Lab QC notes (results kept; consider a QC-flag column)",
            f"'{note}': {len(g)} row(s), e.g. row {g.row.min()} ({g.date.min():%Y-%m-%d})."))
    return out


def _in_season(dates: pd.Series) -> pd.Series:
    """True for dates in the regular season (SEASON_START to SEASON_END)."""
    md = dates.dt.month * 100 + dates.dt.day
    return md.between(SEASON_START[0] * 100 + SEASON_START[1], SEASON_END[0] * 100 + SEASON_END[1])


def add_partner_results(samples: pd.DataFrame, sites: pd.DataFrame, qa: list[QAIssue],
                        tables: Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Add the Bronx River Alliance's own results (data/bronx_river_alliance/, kept up to date by
    bronx_river.py) to the master sheet's. Where both have a result for the same site and day, the
    master sheet's is used. Returns (samples, sites), with the Alliance's own sites added.
    tables/bronx_river_alliance_overlaps.csv lists every result that both have, and whether they agree."""
    res, own, notes = bronx_river.results_for_portal()
    for n in notes:
        qa.append(QAIssue(bronx_river.NAME, n))
    if res.empty:
        return samples, sites
    taken = set(sites.site_id)
    rows = []
    for s in own:
        if int(s["site_id"]) in taken:
            qa.append(QAIssue(bronx_river.NAME, f"{s['site_code']}: site ID {s['site_id']} in sites.csv is already a "
                                                "CWQT site. Delete its lat and lon to match it to that site."))
            continue
        rows.append({"site": s["site"], "site_id": int(s["site_id"]), "currently_testing": False,
                     "waterbody": s["waterbody"], "borough": s["borough"], "neighborhood": None,
                     "lat": float(s["lat"]), "lon": float(s["lon"]), "dec_class": s.get("dec_class", ""),
                     "nj_class": "", "site_code": s["site_code"]})
    sites = pd.concat([sites, pd.DataFrame(rows)], ignore_index=True) if rows else sites
    lost = res[~res.site_id.isin(sites.site_id)]
    for sid, g in lost.groupby("site_id"):
        qa.append(QAIssue(bronx_river.NAME, f"Site ID {sid} ({g.site_code.iloc[0]}, {len(g)} results) isn't in the master "
                                            "sheet's Information tab, so its results aren't shown."))
    res = res[res.site_id.isin(sites.site_id)].drop_duplicates(["site_id", "date"])

    mine = samples.assign(day=samples.date.dt.normalize()).drop_duplicates(["site_id", "day"])
    both = res.merge(mine[["site_id", "day", "mpn", "raw_mpn", "split_mpn", "row"]], left_on=["site_id", "date"],
                     right_on=["site_id", "day"], how="left", suffixes=("", "_master"))
    dupe = both.mpn_master.notna().values
    over = both[dupe]
    # The same when equal to the nearest whole number, or when it's the lab split written in Notes
    same = ((over.mpn - over.mpn_master).abs() < 0.51) | ((over.mpn - over.split_mpn).abs() < 0.51)
    names = sites.set_index("site_id").site
    if tables:
        tables.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"date": over.date.dt.strftime("%Y-%m-%d"), "site_id": over.site_id, "site": over.site_id.map(names),
                      "site_code": over.site_code, "alliance_result": over.result, "master_result": over.raw_mpn,
                      "master_row": over.row.astype(int), "same": np.where(same, "yes", "no")}
                     ).sort_values(["date", "site_id"]).to_csv(tables / "bronx_river_alliance_overlaps.csv", index=False)
    if (~same).any():
        qa.append(QAIssue(bronx_river.NAME, f"{int((~same).sum())} results differ from the master sheet's for the same site and "
                                            "day (the master sheet's are used): see tables/bronx_river_alliance_overlaps.csv."))

    new = both[~dupe][["site_id", "date", "mpn", "result"]].rename(columns={"result": "raw_mpn"})
    new = new.assign(censor=new.raw_mpn.str.extract(r"^([<>])", expand=False).fillna(""), mpn_main=new.mpn, split_mpn=np.nan,
                     year=new.date.dt.year, in_season=_in_season(new.date), source=bronx_river.NAME)
    # Central Park's rain is the same for every site that day, so the sheet's columns are a backup here too
    park = [c for c in samples.columns if c.startswith("central_park_")]
    new = new.merge(mine.groupby("day")[park].first(), left_on="date", right_index=True, how="left")
    new = new.merge(sites[["site_id", "site", "waterbody", "borough", "dec_class", "lat", "lon", "currently_testing"]],
                    on="site_id", how="left")
    new["site_name_in_data"] = new.site
    out = pd.concat([samples, new.reindex(columns=samples.columns)], ignore_index=True)
    for c in samples.columns:           # keep each column's type (e.g. True/False, whole numbers)
        if c not in ("notes", "row", "raw_mpn") and out[c].dtype != samples[c].dtype:
            out[c] = out[c].astype(samples[c].dtype)
    print(f"  {bronx_river.NAME}: {len(new):,} results added at {new.site_id.nunique()} sites, {len(rows)} of them the Alliance's own; "
          f"{len(over):,} already in the master sheet ({int(same.sum()):,} the same, {int((~same).sum())} different)")
    return out.sort_values(["site_id", "date"]).reset_index(drop=True), sites


def _rain_measures(daily: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """From daily rain (one row per sample, most recent day first): the total of the last RAIN_DAYS
    days (blank unless all are known), and the days since the last day with >= WET_WEATHER_INCHES
    (0 = the most recent day; the number of columns = none in that week; blank if that can't be told)."""
    # rounded to hundredths, so 0.10 + 0.15 counts as 0.25 and not 0.2499999
    total = np.round(daily[:, :RAIN_DAYS].sum(axis=1), 2)
    hit = daily >= WET_WEATHER_INCHES
    known = np.cumprod(~np.isnan(daily), axis=1).astype(bool)      # no gaps up to and including this day
    first = hit.argmax(axis=1)
    ok_hit = hit.any(axis=1) & known[np.arange(len(daily)), first]
    since = np.where(ok_hit, first, np.where(known.all(axis=1), daily.shape[1], np.nan))
    return total, since.astype(float)


def add_rainfall(samples: pd.DataFrame, sites: pd.DataFrame, qa: list[QAIssue],
                 download: bool = True) -> tuple[pd.DataFrame, rainfall.Result]:
    """Add each sample's rainfall: rain_in (inches, RAIN_PERIOD), wet, days_since_rain and
    rain_source: "PRISM" (at the site), or "Central Park" (the sheet's columns, calendar days) for
    samples PRISM has nothing for yet. Blank if neither has it."""
    res = rainfall.update(samples, sites, download=download)
    keys = samples[["site_id", "date"]].assign(date=samples.date.dt.normalize())
    got = keys.merge(res.store, left_on=["site_id", "date"], right_on=["site_id", "sample_date"], how="left")
    prism = got[rainfall.RAIN_FIELDS].to_numpy(dtype=float)
    park = samples[[f"central_park_{k}" for k in range(len(RAIN_COLS))]].to_numpy(dtype=float)
    (p_total, p_since), (c_total, c_since) = _rain_measures(prism), _rain_measures(park)
    use_prism, use_park = ~np.isnan(p_total), np.isnan(p_total) & ~np.isnan(c_total)
    out = samples.copy()
    out["rain_in"] = np.where(use_prism, p_total, c_total)
    out["days_since_rain"] = np.where(use_prism, p_since, c_since)
    out["wet"] = np.where(np.isnan(out.rain_in), np.nan, out.rain_in >= WET_WEATHER_INCHES)
    out["rain_source"] = np.where(use_prism, "PRISM", np.where(use_park, "Central Park", ""))
    out["rain_central_park_in"] = c_total          # for reference (tables/rainfall_by_sample.csv)

    n = out.rain_source.value_counts()
    print(f"  rainfall: {n.get('PRISM', 0):,} samples use PRISM at their site"
          + (f"; {n['Central Park']:,} use the sheet's Central Park columns until PRISM has theirs"
             if n.get("Central Park") else "")
          + (f"; {n['']:,} have none" if n.get("") else ""))
    for source, text in (("Central Park", "use the sheet's Central Park rainfall, because PRISM has none for "
                                          "them (yet)"),
                         ("", "have no rainfall, from PRISM or the sheet")):
        g = out[out.rain_source == source]
        for y, k in g.groupby("year").size().items():
            last = g[g.year == y].date.max()
            qa.append(QAIssue("Rainfall", f"{y}: {k} samples {text} (latest {last:%b %-d, %Y})."))
    return out, res


# =============================================================================
# SUMMARY STATISTICS
# =============================================================================

def geomean(x) -> float:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x) & (x > 0)]
    return float(np.exp(np.log(x).mean())) if len(x) else np.nan


def category(gm: float) -> str:
    if gm is None or not np.isfinite(gm):
        return "nodata"
    if gm <= GOOD_MAX:
        return "good"
    if gm <= ADVISORY_MAX:
        return "advisory"
    return "poor"


def summarize(g: pd.DataFrame) -> pd.Series:
    wet = g[g.wet == 1]
    dry = g[g.wet == 0]
    return pd.Series({
        "n": len(g),
        "geomean": geomean(g.mpn),
        "pct_over_limit": 100 * (g.mpn > SINGLE_SAMPLE_LIMIT).mean(),
        "geomean_dry": geomean(dry.mpn),
        "geomean_wet": geomean(wet.mpn),
        "n_dry": len(dry),
        "n_wet": len(wet),
        "first": g.date.min(),
        "last": g.date.max(),
        "last_mpn": g.sort_values("date").mpn.iloc[-1],
        "n_partner": int((g.source != CWQT).sum()),
    })


def site_stats(samples: pd.DataFrame, by_year: bool = False) -> pd.DataFrame:
    keys = ["site_id", "year"] if by_year else ["site_id"]
    s = samples.groupby(keys).apply(summarize, include_groups=False).reset_index()
    s["n"] = s["n"].astype(int)
    s["n_partner"] = s["n_partner"].astype(int)
    s["category"] = s.geomean.map(category)
    return s


def rolling_window_stats(samples: pd.DataFrame, end: pd.Timestamp, days: int = 30) -> pd.DataFrame:
    """Stats for each site over the `days`-day window ending on `end` (inclusive),
    the same calculation as the GeoMean tabs."""
    start = end - pd.Timedelta(days=days - 1)
    w = samples[(samples.date >= start) & (samples.date <= end)]
    s = site_stats(w)
    s["window_start"], s["window_end"] = start, end
    return s


# =============================================================================
# VERIFY AGAINST THE WORKBOOK'S OWN GEOMEAN TABS
# =============================================================================

def verify_against_workbook(xlsx: Path, samples: pd.DataFrame) -> list[str]:
    """Recompute a few numbers the workbook already shows and report agreement.
    Uses openpyxl cached values; silently skipped if the tab layout changes."""
    msgs = []
    try:
        import openpyxl
        wb = openpyxl.load_workbook(xlsx, data_only=True, read_only=True)
        ws = wb["30 Day GeoMean Primary Contact "] if "30 Day GeoMean Primary Contact " in wb.sheetnames \
            else wb["30 Day GeoMean Primary Contact"]
        rows = list(ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=6, values_only=True))
        year = rows[0][0]
        start, end = rows[6][4], rows[6][5]  # E7, F7
        w = samples[(samples.date >= pd.Timestamp(start)) & (samples.date <= pd.Timestamp(end))
                    & (samples.year == year)]
        ytd = samples[samples.year == year]
        n_ok = n_tot = 0
        # The year-to-date and sample-count columns have traded places before, so go by their headers
        c_ytd = next((i for i in (2, 3) if "year to date" in str(rows[7][i]).lower()), 3)
        for r in rows[8:]:
            sid, cnt, ytd_gm, gm30 = r[1], r[5 - c_ytd], r[c_ytd], r[4]
            if not isinstance(sid, (int, float)):
                continue
            ws_ = w[w.site_id == sid]
            col = "mpn_main" if "mpn_main" in samples else "mpn"   # the tabs ignore splits
            mine = (len(ws_), geomean(ytd[ytd.site_id == sid][col]), geomean(ws_[col]))
            theirs = (cnt, ytd_gm, gm30)
            ok = True
            for a, b in zip(mine, theirs):
                if isinstance(b, (int, float)):
                    ok = ok and np.isfinite(a) and abs(a - b) < 0.01 * max(1, abs(b))
                else:  # the tab shows "No Data"
                    ok = ok and (a == 0 or not np.isfinite(a))
            n_ok += bool(ok)
            n_tot += 1
        msgs.append(f"30 Day GeoMean Primary Contact tab: {n_ok}/{n_tot} sites match "
                    f"(count, YTD geomean, 30-day geomean; compared without lab splits, as the tab "
                    f"leaves them out).")
    except Exception as e:  # pragma: no cover
        msgs.append(f"(Skipped workbook cross-check: {e})")
    return msgs


# =============================================================================
# CHARTS (matplotlib)
# =============================================================================


MIN_SAMPLES_PER_SEASON = 100   # seasons with fewer samples are left off the trend chart
MPN_FLOOR, MPN_CEIL = 7, 40000  # y-limits for MPN axes (log scale)
MPN_TICKS = [10, 100, 1000, 10000]


FONT_DIR = Path(__file__).resolve().parent / "templates" / "assets" / "fonts"
CHART_FOOTER = "SWIM Coalition · Community Water Quality Testing"   # left side of each chart's footer
PARTNER_CREDIT = f"Includes {bronx_river.NAME} data"
_footer_note = ""   # set in main(): "Data through …"
_rain_credit = ""   # set in main(): the PRISM Group's credit line, on every chart that uses rainfall


def _style():
    """SWIM chart style: Poppins (from templates/assets/fonts), SWIM navy text."""
    import logging
    from matplotlib import font_manager
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)   # quiet font-fallback notes
    families = []
    for f in sorted(FONT_DIR.glob("*.ttf")) if FONT_DIR.is_dir() else []:
        font_manager.fontManager.addfont(str(f))
    if any(f.name == "Poppins" for f in font_manager.fontManager.ttflist):
        families.append("Poppins")
    plt.rcParams.update({
        # Characters Poppins lacks (e.g. ≥) fall back to DejaVu Sans automatically
        "font.family": families + ["DejaVu Sans"],
        "font.size": 9.5,
        "text.color": INK,
        "axes.labelcolor": INK_2,
        "axes.labelsize": 9.5,
        "xtick.color": MUTED, "ytick.color": MUTED,
        "xtick.labelcolor": INK_2, "ytick.labelcolor": INK_2,
        "axes.edgecolor": "#c3c2b7", "axes.linewidth": 0.8,
        "axes.facecolor": SURFACE, "figure.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.7, "grid.linestyle": "-",
        "axes.axisbelow": True,
        "axes.titlesize": 12.5, "axes.titleweight": "semibold", "axes.titlelocation": "left",
        "axes.titlecolor": INK,
        "axes.titlepad": 10,
        "legend.frameon": False, "legend.fontsize": 9,
        "savefig.dpi": 160, "savefig.bbox": "tight", "savefig.pad_inches": 0.25,
        "pdf.fonttype": 42,
    })


def _note(partner: bool = False, rain: bool = False) -> str:
    """A chart's footer note: "Data through …", a credit if it includes the Bronx River Alliance's
    results, and, for charts that use rainfall, the PRISM credit on a second line (one line would run
    into the logo)."""
    first = "  ·  ".join(filter(None, [_footer_note, PARTNER_CREDIT if partner else ""]))
    return "\n".join(filter(None, [first, _rain_credit if rain else ""]))


CWQT_MARK_SCALE = 2.1       # the CWQT emblem's height in chart footers, times the SWIM logo's (it's tall and narrow)

CWQT_MARK_LINES = 9        # how much its lines are thickened there (an odd number of pixels in the original; 0 = as drawn)


@functools.lru_cache(maxsize=None)
def _chart_logos() -> tuple:
    """(CWQT emblem, SWIM logo) for chart footers, trimmed of empty margins; None for one that's missing."""
    swim, cwqt = TEMPLATE_DIR / "assets" / "swim-logo.png", find_asset(APP_ICON_NAMES)
    out = []
    for path, size, lines in ((cwqt, (600, 420), CWQT_MARK_LINES), (swim, (900, 150), 0)):
        if not path or not path.exists():
            out.append(None)
            continue
        from PIL import Image, ImageFilter
        im = _trim(_open_image(path))
        if lines:             # thicken the emblem's fine lines, or they fade out at this size
            page = Image.new("RGBA", (im.width + 2 * lines, im.height + 2 * lines), SURFACE)
            page.alpha_composite(im, (lines, lines))
            im = page.convert("RGB").filter(ImageFilter.MinFilter(lines)).filter(ImageFilter.GaussianBlur(1))
        im.thumbnail(size, Image.LANCZOS)
        out.append(np.asarray(im))
    return tuple(out)


def _brand_footer(fig, logo_height_in=0.36, note=None):
    """Add a footer strip below everything on the figure: source text on the left, and the CWQT emblem
    and SWIM logo on the right. Placed below the chart, so it never covers data."""
    renderer = fig.canvas.get_renderer()
    bb = fig.get_tightbbox(renderer)          # in inches
    fw, fh = fig.get_size_inches()
    top = bb.y0 - 0.08                         # just under the lowest element
    if note is None:                           # (a site chart's footer is drawn again by _fit_page)
        note = getattr(fig, "_swim_note", _footer_note)
    fig._swim_note = note
    note = f"{CHART_FOOTER}  ·  {note}" if note else CHART_FOOTER
    middle = top - _footer_height(logo_height_in) / 2
    t = fig.text(bb.x0 / fw, middle / fh, note, ha="left", va="center",
                 fontsize=8, color=INK_2, **({"linespacing": 1.5} if "\n" in note else {}))
    fig._swim_footer = [t]                     # so _fit_page can take it off and put it back
    right = bb.x1
    cwqt, swim = _chart_logos()
    for img, h in ((swim, logo_height_in), (cwqt, logo_height_in * CWQT_MARK_SCALE)):       # from the right edge in
        if img is None:
            continue
        w = h * img.shape[1] / img.shape[0]
        ax = fig.add_axes([(right - w) / fw, (middle - h / 2) / fh, w / fw, h / fh])
        ax.imshow(img, interpolation="lanczos")
        ax.set_axis_off()
        fig._swim_footer.append(ax)
        right -= w + 0.16


def _footer_height(logo_height_in: float) -> float:
    return logo_height_in * (CWQT_MARK_SCALE if _chart_logos()[0] is not None else 1)


def _fmt_int(v, _pos=None):
    return f"{int(round(v)):,}"


def _mpn_axis(ax, axis="y"):
    setter = ax.set_yscale if axis == "y" else ax.set_xscale
    setter("log")
    a = ax.yaxis if axis == "y" else ax.xaxis
    a.set_major_locator(FixedLocator(MPN_TICKS))
    a.set_minor_locator(NullLocator())
    a.set_major_formatter(FuncFormatter(_fmt_int))
    (ax.set_ylim if axis == "y" else ax.set_xlim)(MPN_FLOOR, MPN_CEIL)


def _quality_bands(ax, axis="y", tint=True, labels=True, label_pos=1.002):
    """Good / advisory / poor zones: light tints, dashed threshold lines, and
    zone labels placed outside the plot so they never collide with data labels.
    Call after the axis limits are set."""
    span = ax.axhspan if axis == "y" else ax.axvspan
    line = ax.axhline if axis == "y" else ax.axvline
    lo_lim, hi_lim = sorted(ax.get_ylim() if axis == "y" else ax.get_xlim())
    zones = [(lo_lim, GOOD_MAX, COLOR_GOOD, f"Good  ≤{GOOD_MAX}"),
             (GOOD_MAX, ADVISORY_MAX, COLOR_ADVISORY, f"Advisory  {GOOD_MAX}–{ADVISORY_MAX}"),
             (ADVISORY_MAX, hi_lim, COLOR_POOR, f"Poor  >{ADVISORY_MAX}")]
    for lo, hi, c, _ in zones:
        if tint:
            span(lo, hi, color=c, alpha=0.08, lw=0, zorder=0)
    for v in (GOOD_MAX, ADVISORY_MAX):
        line(v, color=INK_2, lw=0.9, ls=(0, (4, 3)), alpha=0.7, zorder=1)
    if not labels:
        return
    for lo, hi, c, txt in zones:
        mid = math.sqrt(lo * hi)
        if axis == "y":
            tr = ax.get_yaxis_transform()
            # a colored rail just outside the right edge, with the label beside it
            ax.plot([1.012, 1.012], [lo * 1.04, hi / 1.04], transform=tr, color=c, lw=4,
                    solid_capstyle="butt", clip_on=False, zorder=5)
            ax.text(1.026, mid, txt.replace("  ", "\n", 1), transform=tr, ha="left",
                    va="center", fontsize=8, color=INK_2, linespacing=1.1, clip_on=False)
        else:
            tr = ax.get_xaxis_transform()
            ax.text(mid, label_pos, txt, transform=tr, ha="center", va="bottom", fontsize=8,
                    color=INK_2)


def _subtitle(ax, text, y=1.0):
    ax.annotate(text, xy=(0, y), xycoords="axes fraction", xytext=(0, 6),
                textcoords="offset points", fontsize=9, color=INK_2, va="bottom", ha="left")


def _below(ax, inches: float) -> dict:
    """Legend placement: its top-left corner this many inches below the chart's bottom-left corner
    (a fixed distance, so it stays put when _fit_page makes the chart taller)."""
    return {"loc": "upper left", "bbox_to_anchor": (0, 0),
            "bbox_transform": offset_copy(ax.transAxes, fig=ax.figure, y=-inches, units="inches")}


# Site PDFs: every page is this size (inches, width x height: the size page 1 always had), with these
# margins (left/right, top/bottom), so the rainfall page matches the other two
SITE_PAGE_IN = (10.6, 6.2)
SITE_PAGE_MARGIN_IN = (0.25, 0.25)


def _fit_page(fig, logo_height_in=0.32) -> Bbox:
    """Resize a site chart so that it and its footer fill a SITE_PAGE_IN page: the charts grow or
    shrink a little, while the text, the space around the charts and the footer keep their size.
    Returns the page area to pass to savefig(bbox_inches=...), so all three pages are the same size."""
    for art in getattr(fig, "_swim_footer", []):
        art.remove()
    fig._swim_footer = []
    mx, my = SITE_PAGE_MARGIN_IN
    tw, th = SITE_PAGE_IN[0] - 2 * mx, SITE_PAGE_IN[1] - 2 * my - (_footer_height(logo_height_in) + 0.12)
    for _ in range(5):
        W, H = fig.get_size_inches()
        bb = fig.get_tightbbox(fig.canvas.get_renderer())
        dw, dh = tw - bb.width, th - bb.height
        if abs(dw) < 0.01 and abs(dh) < 0.01:
            break
        pos = [ax.get_position() for ax in fig.axes]
        L, R = min(p.x0 for p in pos) * W, max(p.x1 for p in pos) * W
        B, T = min(p.y0 for p in pos) * H, max(p.y1 for p in pos) * H
        W2, H2 = W + dw, H + dh
        sx, sy = (R - L + dw) / (R - L), (T - B + dh) / (T - B)     # only the chart area stretches
        fig.set_size_inches(W2, H2)
        for ax, p in zip(fig.axes, pos):
            x0, y0 = L + (p.x0 * W - L) * sx, B + (p.y0 * H - B) * sy
            ax.set_position([x0 / W2, y0 / H2, p.width * W * sx / W2, p.height * H * sy / H2])
    _brand_footer(fig, logo_height_in=logo_height_in)
    bb = fig.get_tightbbox(fig.canvas.get_renderer())
    x0 = bb.x0 - (SITE_PAGE_IN[0] - bb.width) / 2
    y1 = bb.y1 + my
    return Bbox.from_bounds(x0, y1 - SITE_PAGE_IN[1], *SITE_PAGE_IN)


def short_name(site: str, waterbody: str) -> str:
    pre = f"{waterbody}, "
    return site[len(pre):] if site.startswith(pre) else site


# ---- 1. Program trend -------------------------------------------------------

def chart_program_trend(season, site_year, out: Path, tables: Path):
    per_season = season.groupby("year").size()
    years = [int(y) for y in per_season.index if per_season[y] >= MIN_SAMPLES_PER_SEASON]
    sy = site_year[(site_year.n >= MIN_SAMPLES_FOR_GEOMEAN) & site_year.year.isin(years)]

    agg = sy.groupby("year").geomean.agg(
        median_site_geomean="median",
        q25=lambda x: x.quantile(0.25), q75=lambda x: x.quantile(0.75), n_sites="size")
    s = season[season.year.isin(years)].assign(over=lambda x: x.mpn > SINGLE_SAMPLE_LIMIT)
    agg["pct_over_all"] = s.groupby("year").over.mean() * 100
    agg["pct_over_dry"] = s[s.wet == 0].groupby("year").over.mean() * 100
    agg["pct_over_wet"] = s[s.wet == 1].groupby("year").over.mean() * 100
    agg["n_samples"] = s.groupby("year").size()
    _r(agg).to_csv(tables / "program_trend_by_season.csv")

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 8.6), sharex=True,
                                 gridspec_kw={"height_ratios": [1.15, 1], "hspace": 0.62})
    x = agg.index.values
    _mpn_axis(a1)
    a1.set_ylim(MPN_FLOOR, 2000)
    _quality_bands(a1, tint=False)
    a1.fill_between(x, agg.q25, agg.q75, color=SERIES, alpha=0.10, lw=0, zorder=2)
    a1.plot(x, agg.median_site_geomean, color=SERIES, lw=2, marker="o", ms=5, mec=SURFACE,
            mew=1.5, zorder=4)
    a1.annotate(f"{agg.median_site_geomean.iloc[-1]:,.0f}",
                (x[-1], agg.median_site_geomean.iloc[-1]), xytext=(8, 0),
                textcoords="offset points", va="center", fontsize=9, color=INK, fontweight="bold")
    a1.set_ylabel("Seasonal geometric mean\n(MPN / 100 ml, log scale)")
    a1.set_title("Typical site water quality, by season", pad=28)
    _subtitle(a1, f"Line = the median site; shaded band = the middle 50% of sites. Each site's "
                  f"seasonal geomean needs ≥{MIN_SAMPLES_FOR_GEOMEAN} samples.")
    a1.set_xlim(x.min() - 0.5, x.max() + 0.7)
    a1.grid(axis="x", visible=False)

    series = [("pct_over_all", "All samples", MUTED, 1.8),
              ("pct_over_dry", f"Dry weather (<{WET_WEATHER_INCHES}\" rain)", SERIES, 2),
              ("pct_over_wet", f"Wet weather (≥{WET_WEATHER_INCHES}\" rain)", SERIES_2, 2)]
    ends = []
    for col, lab, c, lw in series:
        v = agg[col].dropna()
        a2.plot(v.index, v.values, color=c, lw=lw, marker="o", ms=4.5, mec=SURFACE, mew=1.2,
                label=lab, zorder=3)
        if len(v):
            ends.append((v.index[-1], v.iloc[-1]))
    # End-of-line labels, top to bottom; when two would touch, the lower one moves down
    # (it stays beside its own line, which is easy to follow at this distance).
    LABEL_GAP = 5.5       # minimum spacing in % points (the axis runs 0-100)
    prev = None
    for xi, yi in sorted(ends, key=lambda e: -e[1]):
        ly = yi if prev is None else min(yi, prev - LABEL_GAP)
        a2.annotate(f"{yi:.0f}%", (xi, ly), xytext=(7, 0), textcoords="offset points",
                    va="center", fontsize=8.5, color=INK_2)
        prev = ly
    a2.set_ylim(0, 100)
    a2.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    a2.set_ylabel(f"Samples over {SINGLE_SAMPLE_LIMIT} MPN")
    a2.set_title(f"Share of samples over the single-sample limit ({SINGLE_SAMPLE_LIMIT})", pad=28)
    rain_txt = f"Wet weather = ≥{WET_WEATHER_INCHES}\" of rain at the site in the {RAIN_PERIOD}."
    no_rain = [y for y in years if pd.isna(agg.loc[y, "pct_over_dry"]) and pd.isna(agg.loc[y, "pct_over_wet"])]
    if no_rain:
        rain_txt += f" No rainfall available for {', '.join(map(str, no_rain))}."
    _subtitle(a2, rain_txt)
    a2.legend(loc="upper left", ncols=3, fontsize=8.5, handlelength=1.6)
    xlabels = [f"{y}\n{int(agg.loc[y, 'n_sites'])}" for y in x]
    for ax_ in (a1, a2):           # both panels get the season labels (sharex hides the top panel's)
        ax_.set_xticks(x)
        ax_.set_xticklabels(xlabels, fontsize=8.5)
        ax_.tick_params(axis="x", labelbottom=True)
        ax_.set_xlabel("Season  (number underneath = sites with a seasonal geomean)", fontsize=8.5)
        ax_.grid(axis="x", visible=False)
    _brand_footer(fig, note=_note(partner=TREND_INCLUDES_PARTNER_DATA, rain=True))
    fig.savefig(out)
    plt.close(fig)


# ---- 7. Site x season heatmap ----------------------------------------------

def chart_site_heatmap(site_year, sites, out: Path, tables: Path):
    sy = site_year.merge(sites[["site_id", "site", "waterbody"]], on="site_id")
    years = list(range(int(sy.year.min()), int(sy.year.max()) + 1))
    wide = sy.pivot(index="site_id", columns="year", values="geomean").reindex(columns=years)
    nwide = sy.pivot(index="site_id", columns="year", values="n").reindex(columns=years)
    meta = sites.set_index("site_id").loc[wide.index, ["site", "waterbody"]]
    _r(meta.join(wide).sort_values(["waterbody", "site"])).to_csv(tables / "site_by_season_geomean.csv")

    rows, labels, is_header = [], [], []
    for wb_name, g in meta.sort_values(["waterbody", "site"]).groupby("waterbody", sort=True):
        rows.append(None)
        labels.append(wb_name)
        is_header.append(True)
        for sid, r in g.iterrows():
            rows.append(sid)
            labels.append(short_name(r.site, wb_name))
            is_header.append(False)

    code = {"good": 1, "advisory": 2, "poor": 3}
    M = np.full((len(rows), len(years)), np.nan)
    small = []
    for i, sid in enumerate(rows):
        if sid is None:
            continue
        for j, y in enumerate(years):
            gm = wide.loc[sid, y]
            if np.isfinite(gm):
                M[i, j] = code[category(gm)]
                if nwide.loc[sid, y] < MIN_SAMPLES_FOR_GEOMEAN:
                    small.append((j, i))
            else:
                M[i, j] = 0  # not sampled that season

    cmap = ListedColormap(["#f0efec", COLOR_GOOD, COLOR_ADVISORY, COLOR_POOR])
    fig_h = len(rows) * 0.17 + 1.6
    fig, ax = plt.subplots(figsize=(10.5, fig_h))
    ax.pcolormesh(np.arange(len(years) + 1), np.arange(len(rows) + 1), np.ma.masked_invalid(M),
                  cmap=cmap, vmin=-0.5, vmax=3.5, edgecolors=SURFACE, linewidth=1.6)
    if small:
        sx, sy_ = zip(*small)
        ax.scatter(np.array(sx) + 0.5, np.array(sy_) + 0.5, s=6, color=INK, alpha=0.6, lw=0, zorder=3)
    ax.set_ylim(len(rows), 0)
    ax.set_xlim(0, len(years))
    ax.set_yticks(np.arange(len(rows)) + 0.5)
    ax.set_yticklabels(labels, fontsize=7.2)
    for t, h in zip(ax.get_yticklabels(), is_header):
        if h:
            t.set_fontweight("bold")
            t.set_color(INK)
            t.set_fontsize(8)
    ax.tick_params(axis="y", length=0, pad=4)
    ax.set_xticks(np.arange(len(years)) + 0.5)
    ax.set_xticklabels(years, fontsize=8)
    ax.xaxis.tick_top()
    ax.tick_params(axis="x", length=0, pad=3)
    ax.grid(False)
    for sp in ax.spines.values():
        sp.set_visible(False)

    handles = [Patch(color=COLOR_GOOD, label=CATEGORY_LABELS["good"]),
               Patch(color=COLOR_ADVISORY, label=CATEGORY_LABELS["advisory"]),
               Patch(color=COLOR_POOR, label=CATEGORY_LABELS["poor"]),
               Patch(color="#f0efec", label="Not sampled"),
               Line2D([], [], marker="o", ls="", color=INK, alpha=0.6, ms=3,
                      label=f"Fewer than {MIN_SAMPLES_FOR_GEOMEAN} samples")]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1),
              bbox_transform=offset_copy(ax.transAxes, fig=fig, y=20, units="points"),
              ncols=5, fontsize=8, handlelength=1.2, columnspacing=1.2, borderaxespad=0)
    ax.annotate("Sites grouped by waterbody. Color = that season's geomean (MPN / 100 ml), "
                "regular-season samples only.", xy=(0, 1), xycoords="axes fraction",
                xytext=(0, 44), textcoords="offset points", fontsize=9, color=INK_2)
    ax.set_title("Seasonal geometric mean at every site", pad=62)
    _brand_footer(fig, note=_note(partner=True))
    fig.savefig(out)
    plt.close(fig)


# ---- 3. Rainfall effect -----------------------------------------------------

RAIN_EDGES = [0, 0.005, 0.25, 0.5, 1.0, np.inf]   # inches; bins include the left edge
RAIN_LABELS = ["None\n(0 or trace)", "0.01–0.24\"", "0.25–0.49\"", "0.50–0.99\"", "1\" or more"]

# Per-site rainfall page (page 2 of each site's PDF). A rainfall range gets a point only with at least
# SITE_RAIN_MIN_N samples (drawn hollow below SITE_RAIN_SOLID_N); a site needs SITE_RAIN_MIN_BINS such
# ranges for the five-range chart. Otherwise it falls back to dry vs wet weather (at least
# SITE_RAIN_MIN_N of each), and otherwise the page just says there are too few samples.
SITE_RAIN_MIN_N = 5
SITE_RAIN_SOLID_N = 10
SITE_RAIN_MIN_BINS = 3


def chart_rainfall(season, out: Path, tables: Path):
    s = season.dropna(subset=["rain_in"]).copy()
    s["bin"] = pd.cut(s.rain_in, RAIN_EDGES, right=False, labels=RAIN_LABELS)
    rows = []
    for lab in RAIN_LABELS:
        g = s[s.bin == lab].mpn
        rows.append({"rain_bin": lab.replace("\n", " "), "n_samples": len(g), "geomean": geomean(g),
                     "q25": g.quantile(0.25), "median": g.median(), "q75": g.quantile(0.75),
                     "pct_over_limit": 100 * (g > SINGLE_SAMPLE_LIMIT).mean()})
    t = pd.DataFrame(rows)
    _r(t).to_csv(tables / "rainfall_effect.csv", index=False)

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 4.9), gridspec_kw={"wspace": 0.42})
    x = np.arange(len(RAIN_LABELS))
    _mpn_axis(a1)
    a1.set_ylim(MPN_FLOOR, 3000)
    a1.set_xlim(-0.5, len(RAIN_LABELS) - 0.5)
    _quality_bands(a1)
    a1.vlines(x, t.q25, t.q75, color=SERIES, lw=2.5, alpha=0.35, zorder=2, capstyle="round")
    a1.plot(x, t.geomean, ls="", marker="o", ms=8, color=SERIES, mec=SURFACE, mew=2, zorder=3)
    for xi, gm in zip(x, t.geomean):
        a1.annotate(f"{gm:,.0f}", (xi, gm), xytext=(9, 0), textcoords="offset points",
                    va="center", fontsize=8.5, color=INK,
                    bbox=dict(boxstyle="square,pad=0.15", fc=SURFACE, ec="none", alpha=0.8))
    a1.set_xticks(x)
    a1.set_xticklabels(RAIN_LABELS, fontsize=8.5)
    a1.grid(axis="x", visible=False)
    a1.set_ylabel("MPN / 100 ml (log scale)")
    a1.set_xlabel(f"Rain at the site, {RAIN_PERIOD}")
    a1.set_title("Bacteria levels rise with rainfall", pad=28)
    _subtitle(a1, "Dot = geometric mean; line = middle 50% of samples")

    bars = a2.bar(x, t.pct_over_limit, width=0.55, color=SERIES, zorder=2)
    for b, v in zip(bars, t.pct_over_limit):
        a2.annotate(f"{v:.0f}%", (b.get_x() + b.get_width() / 2, v), xytext=(0, 3),
                    textcoords="offset points", ha="center", va="bottom", fontsize=9, color=INK)
    a2.set_xticks(x)
    a2.set_xticklabels([f"{l}\nn={n:,}" for l, n in zip(RAIN_LABELS, t.n_samples)], fontsize=8.5)
    a2.set_ylim(0, 100)
    a2.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    a2.grid(axis="x", visible=False)
    a2.set_xlabel(f"Rain at the site, {RAIN_PERIOD}")
    a2.set_title(f"Share of samples over {SINGLE_SAMPLE_LIMIT} MPN", pad=28)
    _subtitle(a2, f"All sites, {int(s.year.min())}–{int(s.year.max())} seasons with rainfall data "
                  f"({len(s):,} samples)")
    _brand_footer(fig, note=_note(partner=True, rain=True))
    fig.savefig(out)
    plt.close(fig)


# ---- 2. Waterbody comparison ------------------------------------------------

def _right_col(ax, y, text, x=1.01, **kw):
    kw.setdefault("fontsize", 8)
    kw.setdefault("color", INK_2)
    ax.annotate(text, (x, y), xycoords=("axes fraction", "data"), va="center", ha="left", **kw)


def chart_waterbodies(season, out: Path, tables: Path):
    last = int(season.year.max())
    first = last - RECENT_SEASONS + 1
    s = season[season.year >= first]
    site_gm = s.groupby(["waterbody", "site_id"]).mpn.agg(gm=geomean, n="size").reset_index()
    site_gm = site_gm[site_gm.n >= MIN_SAMPLES_FOR_GEOMEAN]
    wb = s.groupby("waterbody").agg(geomean=("mpn", geomean), n_samples=("mpn", "size"),
                                    n_sites=("site_id", "nunique"),
                                    pct_over=("mpn", lambda v: 100 * (v > SINGLE_SAMPLE_LIMIT).mean()))
    wb = wb[wb.n_samples >= 10].sort_values("geomean")
    _r(wb).to_csv(tables / f"waterbody_geomean_{first}_{last}.csv")

    fig_h = 0.3 * len(wb) + 1.6
    fig, ax = plt.subplots(figsize=(10, fig_h))
    _mpn_axis(ax, "x")
    ax.set_xlim(MPN_FLOOR, 5000)
    ax.set_ylim(len(wb) - 0.4, -0.6)
    _quality_bands(ax, axis="x")
    ypos = {w: i for i, w in enumerate(wb.index)}
    sg = site_gm[site_gm.waterbody.isin(wb.index)]
    ax.scatter(sg.gm, sg.waterbody.map(ypos), s=22, color=SERIES, alpha=0.35, lw=0, zorder=2)
    ax.scatter(wb.geomean, np.arange(len(wb)), s=70, color=SERIES, edgecolor=SURFACE, lw=2, zorder=3)
    _right_col(ax, -1.0, "Geomean", fontsize=8, color=INK, fontweight="bold")
    _right_col(ax, -1.0, "Sites · samples", x=1.105, fontsize=8, color=INK, fontweight="bold")
    for i, (w, r) in enumerate(wb.iterrows()):
        _right_col(ax, i, f"{r.geomean:,.0f}", color=INK, fontsize=8.5)
        _right_col(ax, i, f"{int(r.n_sites)} · {int(r.n_samples):,}", x=1.105)
    ax.set_yticks(np.arange(len(wb)))
    ax.set_yticklabels(wb.index, fontsize=8.5)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Geometric mean, MPN / 100 ml (log scale)")
    ax.set_title(f"Recent water quality by waterbody, {first}–{last} seasons", pad=44)
    ax.annotate(f"Large dot = all samples in the waterbody; small dots = individual sites "
                f"(≥{MIN_SAMPLES_FOR_GEOMEAN} samples). Cleanest at top; waterbodies with "
                f"<10 samples left out.", xy=(0, 1), xycoords="axes fraction", xytext=(0, 24),
                textcoords="offset points", fontsize=8.8, color=INK_2)
    _brand_footer(fig, note=_note(partner=True))
    fig.savefig(out)
    plt.close(fig)


# ---- 4. Recovery after rain ------------------------------------------------

def waterbody_group(site_id, waterbody) -> str:
    if int(site_id) in SITE_GROUP_OVERRIDES:
        return SITE_GROUP_OVERRIDES[int(site_id)]
    return next((g for g, wbs in WATERBODY_GROUPS.items() if waterbody in wbs), "Major rivers & harbor")


def chart_rain_recovery(season, out: Path, tables: Path):
    d = season.dropna(subset=["days_since_rain"]).copy()
    d["k"] = d.days_since_rain.astype(int)
    d["group"] = [waterbody_group(i, w) for i, w in zip(d.site_id, d.waterbody)]
    kmax = rainfall.DAYS
    fig, ax = plt.subplots(figsize=(10.5, 4.8))
    _mpn_axis(ax)
    ax.set_ylim(MPN_FLOOR, 3000)
    ax.set_xlim(-0.5, kmax + 0.5)
    _quality_bands(ax)
    rows = []
    for gname, color in GROUP_COLORS.items():
        g = d[d.group == gname].groupby("k").mpn.agg(["size", geomean])
        g = g[g["size"] >= 25]
        ax.plot(g.index, g["geomean"], color=color, lw=2, marker="o", ms=5, mec=SURFACE, mew=1.2,
                label=gname, zorder=3)
        rows += [{"group": gname, "days_since_rain": k, "n_samples": int(r["size"]), "geomean": r["geomean"]}
                 for k, r in g.iterrows()]
    allg = d.groupby("k").mpn.agg(n="size", geomean=geomean,
                                  pct_over=lambda v: 100 * (v > SINGLE_SAMPLE_LIMIT).mean())
    rows += [{"group": "All sites", "days_since_rain": k, "n_samples": int(r.n), "geomean": r.geomean,
              "pct_over_limit": r.pct_over} for k, r in allg.iterrows()]
    _r(pd.DataFrame(rows)).to_csv(tables / "rain_recovery.csv", index=False)
    labels = ["Last\n24 hours"] + [f"{k} day{'s' if k > 1 else ''}\nbefore" for k in range(1, kmax)] + \
             [f"No rain\nin {kmax} days"]
    ax.set_xticks(range(kmax + 1))
    ax.set_xticklabels(labels)
    for k, r in allg.iterrows():
        ax.text(k, 8.3, f"{r.pct_over:.0f}%", ha="center", fontsize=8, color=INK_2)
    ax.text(-0.45, 11, f"% of all samples over {SINGLE_SAMPLE_LIMIT}:", fontsize=7.6, color=INK_2, ha="left")
    ax.grid(axis="x", visible=False)
    ax.set_xlabel(f"When it last rained ≥{WET_WEATHER_INCHES}\" at the site (24-hour periods ending 8am)")
    ax.set_ylabel("Geometric mean\n(MPN / 100 ml, log scale)")
    ax.set_title("How long after rain does water quality recover?", pad=28)
    _subtitle(ax, "Regular-season samples. “Last 24 hours” = 8am the day before to 8am on sampling day.")
    # Key in the same top-to-bottom order as the lines sit in the chart
    handles, labels_ = ax.get_legend_handles_labels()
    by_label = dict(zip(labels_, handles))
    order = [g for g in RECOVERY_LEGEND_ORDER if g in by_label] + [g for g in by_label if g not in RECOVERY_LEGEND_ORDER]
    ax.legend([by_label[g] for g in order], order, loc="upper right", fontsize=8)
    _brand_footer(fig, note=_note(partner=True, rain=True))
    fig.savefig(out)
    plt.close(fig)


# ---- 5. Green infrastructure installations ----------------------------------

def load_gi() -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """Every green infrastructure asset from the GI_LAYER files in data/: its asset type,
    category (vegetated / green-grey), whether it's finished (same rule as the map) and, for
    finished ones, the construction date. Also returns the download date from the file names."""
    cfg_path = DATA_DIR / "layers.json"
    if not cfg_path.exists():
        return pd.DataFrame(), None
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    L = next((l for l in cfg.get("layers", []) if l.get("id") == GI_LAYER), None)
    if not L or not L.get("complete"):
        return pd.DataFrame(), None
    green_grey = set(cfg.get("lists", {}).get(GI_GREEN_GREY_LIST, []))
    names = L.get("values", {}).get(L.get("title"), {})
    today = pd.Timestamp.now().normalize()
    rows, downloaded = [], None
    for pattern in L["files"]:
        matches = data_files(pattern)
        if not matches:
            continue
        f = matches[-1]
        m = re.search(r"(20\d\d)(\d\d)(\d\d)", f.name)
        if m:
            d = pd.Timestamp(int(m[1]), int(m[2]), int(m[3]))
            downloaded = d if downloaded is None else max(downloaded, d)
        for feat in json.loads(f.read_text(encoding="utf-8")).get("features", []):
            p = feat.get("properties") or {}
            t = str(_clean_value(p.get("asset_type")) or "")
            done, _ = _gi_done(p, L["complete"], L.get("built_date"), today)
            built = _gi_built_date(p, L["built_date"], today) if done and L.get("built_date") else None
            rows.append({"asset_type": t, "name": names.get(t, t),
                         "category": "Green-grey" if t in green_grey else "Vegetated",
                         "finished": done, "built": built, "borough": str(_clean_value(p.get("borough")) or "")})
    return pd.DataFrame(rows), downloaded


def _gi_type_label(name: str) -> str:
    """'ROW Infiltration Basin with Concrete Top' -> 'Right-of-way infiltration basin, concrete top'"""
    if name.startswith("ROW "):
        name = "Right-of-way " + name[4:]
    name = name.replace(" with ", ", ")
    return name[:1] + name[1:].lower()


def chart_green_infrastructure(gi: pd.DataFrame, downloaded, out: Path, tables: Path):
    from matplotlib.gridspec import GridSpec
    import textwrap
    cats = list(GI_COLORS)
    done = gi[gi.finished]
    dated = done.dropna(subset=["built"])
    years = dated.built.dt.year.astype(int)
    last = int(downloaded.year if downloaded is not None else years.max())
    span = list(range(GI_FIRST_YEAR, last + 1))
    per_year = dated.groupby([years.clip(lower=GI_FIRST_YEAR), "category"]).size().unstack(fill_value=0)
    cum = per_year.reindex(span, fill_value=0).reindex(columns=cats, fill_value=0).cumsum()
    pipe = gi[~gi.finished].category.value_counts().reindex(cats, fill_value=0)
    t = cum.copy()
    t.columns = [f"{c.lower()}_cumulative" for c in cats]
    t["new_this_year"] = per_year.reindex(span, fill_value=0).sum(axis=1)
    _r(t.rename_axis("year").reset_index()).to_csv(tables / "green_infrastructure_by_year.csv", index=False)

    fig = plt.figure(figsize=(12.6, 5.6))
    gs = GridSpec(1, 2, width_ratios=[1.75, 1], wspace=0.12, figure=fig)
    ax = fig.add_subplot(gs[0])
    x = np.arange(len(span))
    xp = len(span) + 0.9                       # the pipeline bar, set apart from the years
    bottom = np.zeros(len(span))
    for c in cats:
        ax.bar(x, cum[c].values, 0.78, bottom=bottom, color=GI_COLORS[c], edgecolor=SURFACE, lw=0.8,
               label=f"{c} (built)", zorder=3)
        bottom += cum[c].values
    pb = 0
    plt.rcParams["hatch.linewidth"] = 0.8
    for c in cats:
        ax.bar(xp, pipe[c], 0.78, bottom=pb, facecolor=GI_COLORS[c] + "4d", edgecolor=GI_BORDERS[c],
               hatch="////", lw=1.1, ls=(0, (3, 2)), zorder=3)
        pb += pipe[c]
    top = max(bottom.max(), pb)
    for i in [i for i, y in enumerate(span) if y % 5 == 0 and y < last - 1] + [len(span) - 1]:
        ax.text(x[i], bottom[i] + top * 0.012, f"{bottom[i]:,.0f}", ha="center", va="bottom",
                fontsize=8, color=INK_2)
    ax.text(xp, pb + top * 0.012, f"{pb:,.0f}", ha="center", va="bottom", fontsize=8, color=INK_2)
    ax.set_xticks(list(x) + [xp])
    ax.set_xticklabels([f"’{y % 100:02d}" if y != last else f"{y}*" for y in span] + ["Pipeline"],
                       fontsize=8)
    for lab in ax.get_xticklabels()[-2:]:
        lab.set_fontweight("semibold")
    ax.set_xlim(-0.7, xp + 0.7)
    ax.set_ylim(0, top * 1.1)
    ax.yaxis.set_major_formatter(FuncFormatter(_fmt_int))
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("Installations built (running total)")
    ax.set_title("Green infrastructure installations in NYC", pad=28)
    _subtitle(ax, f"Running total of finished installations by the year built, and projects still in design or construction.")
    handles = [Patch(facecolor=GI_COLORS[c], edgecolor=SURFACE, label=c) for c in cats] + \
              [Patch(facecolor="#ffffff", edgecolor=GI_BORDERS["Green-grey"], hatch="////", ls=(0, (3, 2)),
                     label="Pipeline (in design or construction)")]
    ax.legend(handles=handles, loc="upper left", fontsize=8.5)
    undated = len(done) - len(dated)
    early = int((years < GI_FIRST_YEAR).sum())
    notes = [f"* {last} as of the data download"
             + (f" ({downloaded:%b %-d, %Y})" if downloaded is not None else "") + "."]
    if early:
        notes.append(f"’{GI_FIRST_YEAR % 100:02d} includes {early} built earlier.")
    if undated:
        notes.append(f"{undated} finished installations without a valid construction date aren't counted.")
    ax.annotate("\n".join(textwrap.wrap("  ".join(notes), 110)), xy=(0, 0), xycoords="axes fraction", xytext=(0, -30),
                textcoords="offset points", fontsize=7.6, color=INK_2, va="top", ha="left")

    # Right: most common types among finished installations
    axp = fig.add_subplot(gs[1])
    counts = done.groupby(["name", "category"]).size().sort_values(ascending=False)
    top_t = counts.iloc[:GI_TOP_TYPES]
    other = int(counts.iloc[GI_TOP_TYPES:].sum())
    labels = [_gi_type_label(n) for n, _ in top_t.index] + (["Other types"] if other else [])
    vals = list(top_t.values) + ([other] if other else [])
    shades = {"Vegetated": ["#2b8a3e", "#4fa85d", "#78c083", "#a3d6a9", "#c6e6c9"],
              "Green-grey": ["#9aa892", "#b5c0ae", "#cdd5c8", "#e0e5dc"]}
    used = {c: 0 for c in cats}
    colors = []
    for _, c in top_t.index:
        colors.append(shades[c][min(used[c], len(shades[c]) - 1)])
        used[c] += 1
    if other:
        colors.append("#e7e6e0")
    tot = sum(vals)
    wedges, _ = axp.pie(vals, colors=colors, startangle=90, counterclock=False,
                        wedgeprops={"edgecolor": SURFACE, "linewidth": 1.5}, radius=1.0)
    for w, v in zip(wedges, vals):          # percentages inside the larger slices
        if v / tot >= 0.06:
            ang = np.deg2rad((w.theta1 + w.theta2) / 2)
            dark = w.get_facecolor()[:3] in [matplotlib.colors.to_rgb(c) for c in ("#2b8a3e", "#4fa85d")]
            axp.text(0.66 * np.cos(ang), 0.66 * np.sin(ang), f"{100 * v / tot:.0f}%", ha="center",
                     va="center", fontsize=9, fontweight="semibold", color=SURFACE if dark else INK)
    key = [Patch(facecolor=c, edgecolor="#c3c2b7" if c == "#e7e6e0" else c,
                 label=f"{lab}  ·  {v:,} ({100 * v / tot:.0f}%)") for c, lab, v in zip(colors, labels, vals)]
    axp.legend(handles=key, loc="upper center", bbox_to_anchor=(0.5, -0.03), ncol=1, fontsize=8,
               handlelength=1.1, handleheight=1.1, labelspacing=0.45, borderaxespad=0)
    axp.set_aspect("equal")
    axp.set_title("Most common types of finished installations", fontsize=10.5, pad=24, loc="center")
    axp.annotate("Green shades are vegetated types, gray-green shades green-grey", xy=(0.5, 1.0),
                 xycoords="axes fraction", xytext=(0, 6), textcoords="offset points", ha="center",
                 va="bottom", fontsize=8, color=INK_2)
    _r(counts.rename("installations").reset_index()).to_csv(tables / "green_infrastructure_types.csv",
                                                             index=False)
    src = "Green infrastructure: NYC DEP via NYC Open Data"
    if downloaded is not None:
        src += f", downloaded {downloaded:%b %-d, %Y}"
    _brand_footer(fig, note=src)
    fig.savefig(out)
    plt.close(fig)


# ---- 6. Latest 30 days, by waterbody ----------------------------------------

def chart_latest_window(samples, win, out: Path, tables: Path):
    start, end = win.window_start.iloc[0], win.window_end.iloc[0]
    s = samples[(samples.date >= start) & (samples.date <= end)]
    site_gm = s.groupby(["waterbody", "site_id"]).mpn.agg(gm=geomean, n="size").reset_index()
    wb = s.groupby("waterbody").agg(geomean=("mpn", geomean), n_samples=("mpn", "size"),
                                    n_sites=("site_id", "nunique"),
                                    pct_over=("mpn", lambda v: 100 * (v > SINGLE_SAMPLE_LIMIT).mean()))
    wb = wb.sort_values("geomean")
    wb.assign(window_start=start, window_end=end).pipe(_r).to_csv(tables / "latest_30_days_by_waterbody.csv")

    fig, ax = plt.subplots(figsize=(10, 0.3 * len(wb) + 1.6))
    _mpn_axis(ax, "x")
    ax.set_ylim(len(wb) - 0.4, -0.6)
    _quality_bands(ax, axis="x")
    ypos = {w: i for i, w in enumerate(wb.index)}
    ax.scatter(site_gm.gm, site_gm.waterbody.map(ypos), s=22, color=SERIES, alpha=0.35, lw=0, zorder=2)
    full = (wb.n_samples >= MIN_SAMPLES_FOR_GEOMEAN).values
    y = np.arange(len(wb))
    ax.scatter(wb.geomean[full], y[full], s=70, color=SERIES, edgecolor=SURFACE, lw=2, zorder=3)
    ax.scatter(wb.geomean[~full], y[~full], s=70, facecolor=SURFACE, edgecolor=SERIES, lw=2, zorder=3)
    _right_col(ax, -1.0, "Geomean", color=INK, fontweight="bold")
    _right_col(ax, -1.0, f"% over {SINGLE_SAMPLE_LIMIT}", x=1.095, color=INK, fontweight="bold")
    _right_col(ax, -1.0, "Sites · samples", x=1.2, color=INK, fontweight="bold")
    for i, (w, r) in enumerate(wb.iterrows()):
        _right_col(ax, i, f"{r.geomean:,.0f}", color=INK, fontsize=8.5)
        _right_col(ax, i, f"{r.pct_over:.0f}%", x=1.095)
        _right_col(ax, i, f"{int(r.n_sites)} · {int(r.n_samples)}", x=1.2)
    ax.set_yticks(y)
    ax.set_yticklabels(wb.index, fontsize=8.5)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("30-day geometric mean, MPN / 100 ml (log scale)")
    ax.set_title(f"Water quality over the latest 30 days, {start:%b %-d} – {end:%b %-d, %Y}", pad=44)
    ax.annotate(f"Large dot = all samples in the waterbody; small dots = individual sites. Cleanest at top. "
                f"Hollow dot = fewer than {MIN_SAMPLES_FOR_GEOMEAN} samples.", xy=(0, 1),
                xycoords="axes fraction", xytext=(0, 24), textcoords="offset points",
                fontsize=8.8, color=INK_2)
    _brand_footer(fig, note=_note(partner=bool((s.source != CWQT).any())))
    fig.savefig(out)
    plt.close(fig)


# ---- 8. Per-site time series PDF -------------------------------------------

def _season_x(dates: pd.Series, seasons: list[int]) -> pd.Series:
    """Place each date inside its season's slot: season i spans x = i .. i+1."""
    idx = {y: i for i, y in enumerate(seasons)}
    yr = dates.dt.year
    st = pd.to_datetime(dict(year=yr, month=SEASON_START[0], day=SEASON_START[1]))
    en = pd.to_datetime(dict(year=yr, month=SEASON_END[0], day=SEASON_END[1]))
    frac = ((dates - st) / (en - st)).clip(0, 1)
    return yr.map(idx) + 0.07 + 0.86 * frac


def pdf_info(what: str, place: str = "") -> dict:
    """Title and description stored in a PDF (shown in browser tabs and search results)."""
    where = f"{what}, {place.replace(' · ', ', ')}" if place else what
    return {"Title": f"{what}: water quality results", "Author": "SWIM Coalition",
            "Subject": f"Enterococcus bacteria levels by season and rainfall. {where}. Community Water Quality Testing."}


def site_pdf_name(site_id: int) -> str:
    """Path (relative to the output folder) of a site's own time-series PDF."""
    return f"sites/site-{int(site_id):03d}.pdf"


def site_label(srow) -> str:
    """'Site ID 33', or 'Site BR-WC-7' for a site that has only the Bronx River Alliance's code."""
    return f"Site {srow.site_code}" if srow.site_code else f"Site ID {srow.site_id}"


def _has_partner(g: pd.DataFrame) -> bool:
    return bool((g.source != CWQT).any())


def site_geomean_chart(g, srow, heading: str, place: str):
    """Page 1 of each site's PDF: the seasonal geometric mean as a simple line over the years,
    each point colored good / advisory / poor and labeled with its value."""
    by = g.groupby("year").mpn.agg(gm=geomean, n="size").reset_index()
    by["year"] = by.year.astype(int)
    years = list(range(int(by.year.min()), int(by.year.max()) + 1))
    fig, ax = plt.subplots(figsize=(11, 4.8))
    _mpn_axis(ax)
    top = 5000 if by.gm.max() < 2500 else MPN_CEIL
    ax.set_ylim(MPN_FLOOR, top)
    ax.set_xlim(years[0] - 0.6, years[-1] + 0.6)
    _quality_bands(ax)
    # line, broken where a season wasn't sampled
    run = [by.iloc[0]]
    for (_, a), (_, b) in zip(by.iterrows(), by.iloc[1:].iterrows()):
        if b.year - a.year == 1:
            run.append(b)
        else:
            ax.plot([r.year for r in run], [r.gm for r in run], color=SERIES, lw=2, zorder=3,
                    solid_capstyle="round")
            run = [b]
    ax.plot([r.year for r in run], [r.gm for r in run], color=SERIES, lw=2, zorder=3,
            solid_capstyle="round")
    for _, r in by.iterrows():
        c = CATEGORY_COLORS[category(r.gm)]
        few = r.n < MIN_SAMPLES_FOR_GEOMEAN
        ax.scatter([r.year], [r.gm], s=70, zorder=4, linewidths=2 if few else 1.5,
                   facecolor=SURFACE if few else c, edgecolor=c if few else SURFACE)
        ax.annotate(f"{r.gm:,.0f}", (r.year, r.gm), xytext=(0, 9), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8.5, color=INK, zorder=5,
                    bbox=dict(boxstyle="square,pad=0.1", fc=SURFACE, ec="none", alpha=0.7))
    sampled = set(by.year)
    ax.set_xticks(years)
    ax.set_xticklabels([str(y) for y in years], fontsize=8.5 if len(years) < 14 else 7.8)
    for lab, y in zip(ax.get_xticklabels(), years):
        if y not in sampled:
            lab.set_color("#b3b9c6")
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("Seasonal geometric mean\n(MPN / 100 ml, log scale)")
    ax.set_xlabel("Season  (gray year = not sampled)" if len(sampled) < len(years) else "Season", fontsize=8.5)
    ax.set_title(heading, pad=28)
    _subtitle(ax, f"{place} · {site_label(srow)} · Seasonal geometric mean of each season's "
                  f"regular samples (May–early October)")
    handles = [Line2D([], [], marker="o", ls="", ms=8, mfc=CATEGORY_COLORS[k], mec=SURFACE,
                      label=CATEGORY_LABELS[k]) for k in ("good", "advisory", "poor")]
    handles.append(Line2D([], [], marker="o", ls="", ms=8, mfc=SURFACE, mec=INK_2, mew=1.8,
                          label=f"Fewer than {MIN_SAMPLES_FOR_GEOMEAN} samples that season"))
    ax.legend(handles=handles, ncols=4, fontsize=8, **_below(ax, 0.72))
    _brand_footer(fig, logo_height_in=0.32, note=_note(partner=_has_partner(g)))
    return fig


def _rain_groups(g: pd.DataFrame, mode: str) -> pd.DataFrame:
    """Samples (with rainfall) grouped by rainfall range ("bins") or by dry / wet weather ("wetdry")."""
    if mode == "bins":
        lab = pd.cut(g.rain_in, RAIN_EDGES, right=False, labels=RAIN_LABELS)
        order = RAIN_LABELS
    else:
        lab = pd.Series(np.where(g.wet == 1, "wet", "dry"), index=g.index)
        order = ["dry", "wet"]
    rows = []
    for i, k in enumerate(order):
        m = (lab == k).values
        v = g.mpn[m]
        rows.append({"i": i, "label": k, "n": int(m.sum()),
                     "geomean": geomean(v) if m.sum() else np.nan,
                     "q25": v.quantile(0.25) if m.sum() else np.nan,
                     "q75": v.quantile(0.75) if m.sum() else np.nan,
                     "pct_over": 100 * (v > SINGLE_SAMPLE_LIMIT).mean() if m.sum() else np.nan})
    return pd.DataFrame(rows)


def site_rainfall_chart(g, srow, heading: str, place: str, program: pd.DataFrame):
    """Page 2 of each site's PDF: how this site's bacteria levels change with rainfall, like chart 3
    but for one site. `program` is the all-sites table of the same ranges (for comparison).
    Falls back to dry vs wet weather when the five rainfall ranges are too thin, and to a plain
    notice when even that is."""
    d = g.dropna(subset=["rain_in"])
    n_rain, n_all = len(d), len(g)
    bins = _rain_groups(d, "bins")
    ok_bins = int((bins.n >= SITE_RAIN_MIN_N).sum())
    wd = _rain_groups(d.dropna(subset=["wet"]), "wetdry")
    if ok_bins >= SITE_RAIN_MIN_BINS:
        mode, t = "bins", bins
        xl = [f"{l}\nn={n}" for l, n in zip(RAIN_LABELS, t.n)]
        xtitle = f"Rain at this site, {RAIN_PERIOD}"
        ref = program
    elif (wd.n >= SITE_RAIN_MIN_N).all():
        mode, t = "wetdry", wd
        names = [f"Dry weather\n(<{WET_WEATHER_INCHES}\" rain)", f"Wet weather\n(≥{WET_WEATHER_INCHES}\" rain)"]
        xl = [f"{l}\nn={n}" for l, n in zip(names, t.n)]
        xtitle = f"Rain at this site, {RAIN_PERIOD}"
        ref = None
    else:
        mode = "none"

    if mode == "none":
        fig, ax = plt.subplots(figsize=(11, 4.8))
        ax.axis("off")
        ax.set_title(f"{heading}: rainfall and water quality", pad=28, loc="left")
        ax.text(0, 0.62, "Not enough samples at this site to show a rainfall effect.", fontsize=12,
                color=INK, transform=ax.transAxes, fontweight="semibold")
        if n_rain == 0:
            why = "No rainfall is available for this site's samples yet."
        else:
            why = (f"This site has {n_all:,} regular-season samples, {n_rain:,} with rainfall data. The chart needs at least "
                   f"{SITE_RAIN_MIN_N} samples in each of {SITE_RAIN_MIN_BINS} rainfall ranges, or "
                   f"{SITE_RAIN_MIN_N} each in dry and wet weather.")
        ax.text(0, 0.50, why, fontsize=9.5, color=INK_2, transform=ax.transAxes, va="top", wrap=True)
        ax.text(0, 0.30, f"Chart 3 on the portal's {CHARTS_TITLE} page (All years) shows the same comparison for all sites together.",
                fontsize=9.5, color=INK_2, transform=ax.transAxes, va="top")
        ax.annotate(f"{place} · {site_label(srow)}", xy=(0, 1), xycoords="axes fraction",
                    xytext=(0, 6), textcoords="offset points", fontsize=9, color=INK_2, va="bottom")
        _brand_footer(fig, logo_height_in=0.32, note=_note(partner=_has_partner(g), rain=True))
        return fig

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4.8), gridspec_kw={"wspace": 0.42})
    x = t.i.values.astype(float)
    shown = (t.n >= SITE_RAIN_MIN_N).values
    solid = (t.n >= SITE_RAIN_SOLID_N).values
    _mpn_axis(a1)
    a1.set_ylim(MPN_FLOOR, MPN_CEIL if d.mpn.max() > 3000 else 5000)
    wide = mode == "bins" and shown[-1] and t.geomean.iloc[-1] >= 1000      # room for a long number beside the last dot
    a1.set_xlim(-0.5, len(t) - (0.2 if wide else 0.5))
    _quality_bands(a1)
    # every sample, lightly, so the spread is visible
    rng = np.random.default_rng(int(srow.site_id))
    key = pd.cut(d.rain_in, RAIN_EDGES, right=False, labels=range(len(RAIN_LABELS))).astype(float) \
        if mode == "bins" else (d.wet == 1).astype(float)
    a1.scatter(key + rng.uniform(-0.17, 0.17, len(d)), d.mpn, s=11, color=SERIES, alpha=0.22, lw=0, zorder=2)
    if ref is not None:
        a1.plot(ref.i, ref.geomean, ls="", marker="D", ms=6, mfc="none", mec=INK_2, mew=1.2, zorder=3,
                label="All sites (geomean)")
    a1.vlines(x[shown], t.q25[shown], t.q75[shown], color=SERIES, lw=2.5, alpha=0.4, zorder=4, capstyle="round")
    a1.plot(x[shown & solid], t.geomean[shown & solid], ls="", marker="o", ms=8, color=SERIES,
            mec=SURFACE, mew=2, zorder=5, label="This site (geomean)")
    hollow = shown & ~solid
    if hollow.any():
        a1.plot(x[hollow], t.geomean[hollow], ls="", marker="o", ms=8, mfc=SURFACE, mec=SERIES, mew=1.8,
                zorder=5, label=f"This site, {SITE_RAIN_MIN_N}–{SITE_RAIN_SOLID_N - 1} samples")
    for xi, gm in zip(x[shown], t.geomean[shown]):
        a1.annotate(f"{gm:,.0f}", (xi, gm), xytext=(10, 0), textcoords="offset points", va="center",
                    fontsize=8.5, color=INK, bbox=dict(boxstyle="square,pad=0.15", fc=SURFACE, ec="none", alpha=0.8))
    for xi, n in zip(x[~shown], t.n[~shown]):
        a1.text(xi, 12, f"only {n}\nsample{'s' if n != 1 else ''}", ha="center", va="bottom", fontsize=7.8, color=MUTED)
    a1.set_xticks(x)
    a1.set_xticklabels(xl, fontsize=8)
    a1.grid(axis="x", visible=False)
    a1.set_ylabel("MPN / 100 ml (log scale)")
    a1.set_xlabel(xtitle, fontsize=8.5)
    a1.set_title("Bacteria levels by rainfall", pad=28)
    _subtitle(a1, "Dots = geometric mean; line = middle 50%; faint dots = samples")
    a1.legend(fontsize=7.8, ncols=1, **_below(a1, 0.78))

    bars = a2.bar(x[shown], t.pct_over[shown], width=0.55, color=SERIES, zorder=2)
    for b, v in zip(bars, t.pct_over[shown]):
        inside = v > 94            # no room above a (nearly) full bar: the subtitle is there
        a2.annotate(f"{v:.0f}%", (b.get_x() + b.get_width() / 2, v), xytext=(0, -4 if inside else 3),
                    textcoords="offset points", ha="center", va="top" if inside else "bottom", fontsize=9,
                    color=SURFACE if inside else INK)
    a2.set_xticks(x)
    a2.set_xticklabels(xl, fontsize=8)
    a2.set_xlim(-0.5, len(t) - 0.5)
    a2.set_ylim(0, 100)
    a2.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    a2.grid(axis="x", visible=False)
    a2.set_xlabel(xtitle, fontsize=8.5)
    a2.set_title(f"Share of samples over {SINGLE_SAMPLE_LIMIT} MPN", pad=28)
    sub = f"{n_rain:,} samples with rainfall data"
    if n_rain < n_all:
        sub += f" (of {n_all:,})"
    _subtitle(a2, sub)
    for xi, n in zip(x[~shown], t.n[~shown]):
        a2.text(xi, 3, f"only {n}\nsample{'s' if n != 1 else ''}", ha="center", va="bottom", fontsize=7.8, color=MUTED)
    fig.subplots_adjust(top=0.72, bottom=0.24)
    # the heading sits a fixed distance from the top (offsets in inches), so it stays put on a taller page
    top = lambda inches: offset_copy(fig.transFigure, fig=fig, y=-inches, units="inches")
    fig.text(0.125, 1, f"{heading}: rainfall and water quality", ha="left", va="top", fontsize=12.5,
             fontweight="semibold", color=INK, transform=top(0.12))
    note = " · Too few samples in some rainfall ranges, so shown as dry vs wet weather" if mode == "wetdry" else ""
    fig.text(0.125, 1, f"{place} · {site_label(srow)}{note}", ha="left", va="top", fontsize=9, color=INK_2,
             transform=top(0.41))
    _brand_footer(fig, logo_height_in=0.32, note=_note(partner=_has_partner(g), rain=True))
    return fig


def site_timeseries_pdf(samples, sites, out: Path, png_dir: Path | None = None) -> dict[int, str]:
    """All sites in one PDF (out), plus one small PDF per site in out.parent/sites/.
    Returns {site_id: relative path of that site's PDF}."""
    order = sites.sort_values(["waterbody", "site"])
    program_rain = _rain_groups(samples[samples.in_season].dropna(subset=["rain_in"]), "bins")   # all sites
    site_dir = out.parent / "sites"
    site_dir.mkdir(exist_ok=True)
    made: dict[int, str] = {}
    with PdfPages(out, metadata=pdf_info("Every site")) as pdf:
        for _, srow in order.iterrows():
            allg = samples[samples.site_id == srow.site_id]
            g = allg[allg.in_season]
            if g.empty:
                continue
            seasons = sorted(int(y) for y in g.year.unique())
            gx = g.assign(x=_season_x(g.date, seasons))

            heading, place = popup_heading(srow.site, srow.waterbody, srow.borough, srow.neighborhood)
            fig1 = site_geomean_chart(g, srow, heading, place)        # page 1: simple line

            fig, ax = plt.subplots(figsize=(11, 4.8))                  # page 2: every sample
            _mpn_axis(ax)
            ax.set_xlim(0, len(seasons))
            _quality_bands(ax)
            for i in range(1, len(seasons)):
                ax.axvline(i, color=GRID, lw=0.8, zorder=1)
            dry, wet, unk = gx[gx.wet == 0], gx[gx.wet == 1], gx[gx.wet.isna()]
            ax.scatter(dry.x, dry.mpn, s=20, color=SERIES, lw=0, alpha=0.85, zorder=3,
                       label=f"Dry weather (<{WET_WEATHER_INCHES}\" rain)")
            ax.scatter(wet.x, wet.mpn, s=20, color=SERIES_2, lw=0, alpha=0.85, zorder=3,
                       label=f"Wet weather (≥{WET_WEATHER_INCHES}\" rain)")
            if len(unk):
                ax.scatter(unk.x, unk.mpn, s=20, facecolor="none", edgecolor=INK_2, lw=0.9,
                           zorder=3, label="Rainfall not available yet")
            ticklabels = []
            for i, y in enumerate(seasons):
                gy = gx[gx.year == y]
                gm = geomean(gy.mpn)
                ax.hlines(gm, i + 0.05, i + 0.95, color=INK, lw=2, zorder=4, capstyle="round")
                ticklabels.append(f"{y}\n{gm:,.0f}")
            ax.set_xticks(np.arange(len(seasons)) + 0.5)
            ax.set_xticklabels(ticklabels, fontsize=8.5 if len(seasons) < 12 else 7.8)
            ax.tick_params(axis="x", length=0)
            ax.grid(axis="x", visible=False)
            ax.set_xlabel("Season  (number underneath = that season's geometric mean)", fontsize=8.5)
            ax.set_ylabel("Enterococcus, MPN / 100 ml (log)")
            ax.set_title(f"{heading}: every sample", pad=28)
            st = summarize(g)
            if getattr(srow, "nj_class", ""):
                cls = f" · NJ DEP class {srow.nj_class}"
            else:
                cls = f" · DEC class {srow.dec_class}" if srow.dec_class else ""
            off = len(allg) - len(g)
            off_txt = f" · {off} off-season sample{'s' if off != 1 else ''} not shown" if off else ""
            _subtitle(ax, f"{place} · {site_label(srow)}{cls} · {st.n:,} samples · overall "
                          f"geomean {st.geomean:,.0f} · {st.pct_over_limit:.0f}% over "
                          f"{SINGLE_SAMPLE_LIMIT}{off_txt}")
            handles, labels_ = ax.get_legend_handles_labels()
            handles.append(Line2D([], [], color=INK, lw=2))
            labels_.append("Season geometric mean")
            ax.legend(handles, labels_, ncols=4, fontsize=8, **_below(ax, 0.72))
            _brand_footer(fig, logo_height_in=0.32, note=_note(partner=_has_partner(g), rain=True))
            rel = site_pdf_name(srow.site_id)
            fig3 = site_rainfall_chart(g, srow, heading, place, program_rain)   # page 2: rainfall
            with PdfPages(out.parent / rel, metadata=pdf_info(heading, place)) as one:   # the site's own three pages
                for f_ in (fig1, fig3, fig):               # 1 geomean by season, 2 rainfall, 3 every sample
                    page = _fit_page(f_)                   # all three pages the same size
                    one.savefig(f_, bbox_inches=page)
                    pdf.savefig(f_, bbox_inches=page)
            made[int(srow.site_id)] = rel
            if png_dir is not None:
                fn = re.sub(r"[^A-Za-z0-9]+", "_", f"{srow.site_id:03d}_{srow.site}").strip("_")
                fig1.savefig(png_dir / f"{fn}_geomean.png")
                fig.savefig(png_dir / f"{fn}_samples.png")
                fig3.savefig(png_dir / f"{fn}_rainfall.png")
            plt.close(fig1)
            plt.close(fig)
            plt.close(fig3)
    return made


# =============================================================================
# WEB PAGES (map + charts page), filled in from the templates/ folder
# =============================================================================
# The look, layout and wording of the web pages live in templates/ (map.html,
# charts.html, cwqt.css), so they can be edited without touching this script.
# The script only fills in the data. Placeholders in the templates look like
# {{NAME}}.

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

# SWIM logo: the same image used in the header of swimmablenyc.org. To stop relying on
# that address, save the logo as templates/assets/swim-logo.png; it is then used instead.
LOGO_URL = ("https://static.wixstatic.com/media/875d16_e74e0d2d48474f5d9571e24e7277fb3d~mv2.png/"
            "v1/fill/w_541,h_120,al_c,q_85,usm_0.66_1.00_0.01,enc_avif,quality_auto/"
            "NEW-SWIM-Logo%20email%20res.png")


def _template(name: str) -> str:
    path = TEMPLATE_DIR / name
    if not path.exists():
        sys.exit(f"Missing web template {path}. Keep the templates/ folder next to cwqt_visualize.py.")
    return path.read_text(encoding="utf-8")


def _fill(text: str, values: dict) -> str:
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def _warn_unfilled(text: str, name: str):
    left = sorted(set(re.findall(r"\{\{[A-Z_]+\}\}", text)))
    if left:
        print(f"  note: {name} has placeholders the script doesn't fill: {', '.join(left)}")


def site_url() -> str:
    """The portal's public address, ending in "/", for links that have to be complete (link previews, the
    sitemap). On GitHub it follows from the repository's name. After moving to an address like
    data.swimmablenyc.org, set the SITE_URL repository variable."""
    url = os.environ.get("SITE_URL", "").strip()
    if not url:
        owner, _, name = os.environ.get("GITHUB_REPOSITORY", "SWIMCoalition/CWQT-Data").partition("/")
        url = f"https://{owner.lower()}.github.io/{name}"
    return url.rstrip("/") + "/"


# Images in templates/assets/ are found by the words in their names, in this order of preference, so
# "CWQT_emblem_black.png" and "cwqt-black-emblem.png" both work.
CWQT_LOGO_NAMES = [("cwqt", "logo"), ("cwqt", "emblem"), ("cwqt",)]                 # top and bottom of pages
APP_ICON_NAMES = [("cwqt", "black"), ("cwqt", "emblem"), ("cwqt", "icon"), ("cwqt",)]   # home-screen icon
PREVIEW_NAMES = [("map", "preview"), ("preview",)]                                  # link previews, page bottoms


def find_asset(names: list[tuple]) -> Path | None:
    """The image in templates/assets/ whose name has all the words of the first choice that matches
    (one with "white" in its name only if there's no other: it wouldn't show on the pages' white)."""
    images = sorted((f for f in (TEMPLATE_DIR / "assets").glob("*") if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
                     and _readable_image(f)), key=lambda f: ("white" in f.name.lower(), f.name.lower()))
    for words in names:
        hits = [f for f in images if all(w in f.name.lower() for w in words)]
        if hits:
            return hits[0]
    return None


@functools.lru_cache(maxsize=None)
def _readable_image(path: Path) -> bool:
    """Whether a picture can be used. A damaged or blank one is skipped, with a warning."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            im.load()
            blank = all(lo == hi for lo, hi in im.convert("RGBA").getextrema())
        if blank:
            print(f"  WARNING templates/assets/{path.name} is blank (all one color), so it isn't used")
        return not blank
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        print(f"  WARNING templates/assets/{path.name} can't be read as an image ({type(e).__name__}), so it isn't used")
        return False


def _open_image(path: Path):
    """An image, the right way up and in ordinary (sRGB) colors. Mac screenshots carry a screen color
    profile that would otherwise be lost, making colors look dull."""
    import io
    from PIL import Image, ImageCms, ImageOps
    im = ImageOps.exif_transpose(Image.open(path))
    icc = im.info.get("icc_profile")
    alpha = im.convert("RGBA").getchannel("A")
    rgb = im.convert("RGB")
    if icc:
        try:
            rgb = ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"))
        except (ImageCms.PyCMSError, OSError):
            pass
    rgb = rgb.convert("RGBA")
    rgb.putalpha(alpha)
    rgb.info.pop("icc_profile", None)
    return rgb


def _trim(im):
    """Cut off empty margins: transparent ones, or plain ones the color of the corners."""
    from PIL import Image, ImageChops
    box = im.getbbox()
    if box and box != (0, 0, *im.size):
        return im.crop(box)
    if im.getchannel("A").getextrema()[0] == 255:
        rgb = im.convert("RGB")
        diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))).convert("L")
        box = diff.point(lambda v: 255 if v > 24 else 0).getbbox()
        if box:
            return im.crop(box)
    return im


def _on_white(im, size: int, share: float):
    """The image centered on a white square, its longer side filling this share of it."""
    from PIL import Image
    k = size * share / max(im.size)
    small = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    sq = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    sq.alpha_composite(small, ((size - small.width) // 2, (size - small.height) // 2))
    return sq.convert("RGB")


@dataclass
class Assets:
    """The images the pages use, as addresses relative to the site."""
    logo: str                       # SWIM Coalition's logo with its name
    emblem: str = ""                # the swimmer alone, for the top of pages on phones
    cwqt: str = '<span class="logo-text">CWQT</span>'     # the CWQT logo, as HTML
    preview: str = ""               # the map's picture, or "" if there isn't one
    preview_size: tuple = (0, 0)


def copy_web_assets(out: Path) -> Assets:
    """Copy the style sheets, page script and templates/assets/ next to the pages, and make what's
    derived from them: trimmed logos, browser and home-screen icons, and the link preview image."""
    import shutil
    for f in ("cwqt.css", "charts.css", "cwqt.js"):
        shutil.copyfile(TEMPLATE_DIR / f, out / f)
    src, dst = TEMPLATE_DIR / "assets", out / "assets"
    found = Assets(logo=LOGO_URL)
    if not src.is_dir():
        return found
    cwqt, icon, preview = find_asset(CWQT_LOGO_NAMES), find_asset(APP_ICON_NAMES), find_asset(PREVIEW_NAMES)
    originals = {f.name for f in (cwqt, icon, preview) if f}       # published as smaller copies, below
    shutil.copytree(src, dst, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("fonts", ".DS_Store", *originals))
    make_favicons(src / "swim-emblem.png", out)
    if (src / "swim-logo.png").exists():
        im = _trim(_open_image(src / "swim-logo.png"))
        im.thumbnail((1200, 240))
        im.save(dst / "swim-logo.png", optimize=True)
        found.logo = "assets/swim-logo.png"
    if (src / "swim-emblem.png").exists():
        im = _trim(_open_image(src / "swim-emblem.png"))
        im.thumbnail((300, 200))
        im.save(dst / "swim-emblem-small.png", optimize=True)
        found.emblem = "assets/swim-emblem-small.png"
    if cwqt:
        im = _trim(_open_image(cwqt))
        im.thumbnail((760, 272))
        im.save(dst / "cwqt-logo.png", optimize=True)
        found.cwqt = (f'<img src="assets/cwqt-logo.png" alt="Community Water Quality Testing" '
                      f'width="{im.width}" height="{im.height}">')
    if icon:
        make_app_icons(icon, out)
    if preview:
        found.preview, found.preview_size = make_preview(preview, dst)
    for what, f in (("CWQT logo", cwqt), ("home-screen icon", icon), ("link preview image", preview)):
        print(f"  {what}: " + (f"templates/assets/{f.name}" if f else
              "no matching image in templates/assets/ (see the README), so " +
              {"CWQT logo": 'the pages show "CWQT" as text', "home-screen icon": "the SWIM emblem is used",
               "link preview image": "links are shared without a picture"}[what]))
    return found


def make_favicons(emblem: Path, out: Path):
    """Browser-tab icons from any square-ish PNG (here the SWIM swimmer emblem): favicon.ico (16/32/48 px,
    for older browsers) and favicon-32.png. The home-screen icon starts as the same emblem on white;
    make_app_icons replaces it if there's a CWQT emblem."""
    if not emblem.exists():
        return
    from PIL import Image
    im = _trim(_open_image(emblem))
    side = int(max(im.size) * 1.04)                      # square, small margin
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2), im)
    sq.resize((32, 32), Image.LANCZOS).save(out / "favicon-32.png", optimize=True)
    (out / "assets").mkdir(exist_ok=True)
    sq.resize((192, 192), Image.LANCZOS).save(out / "assets" / "swim-emblem-192.png", optimize=True)
    sq.save(out / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    make_app_icons(emblem, out)


def make_app_icons(emblem: Path, out: Path):
    """Home-screen icons: the emblem on a white background. iPhones use apple-touch-icon.png; Android uses
    the others (it trims the "maskable" one to a circle or other shape, so its emblem is smaller)."""
    im = _trim(_open_image(emblem))
    for name, size, share in (("apple-touch-icon.png", 180, 0.86), ("icon-192.png", 192, 0.86),
                              ("icon-512.png", 512, 0.86), ("icon-maskable-512.png", 512, 0.64)):
        _on_white(im, size, share).save(out / name, optimize=True)


def make_preview(path: Path, dst: Path) -> tuple[str, tuple]:
    """The picture of the map used for link previews and at the bottom of pages: a JPEG up to 1200 pixels
    wide. Messages and social sites show previews about twice as wide as they're tall, so a picture far
    from that shape is cropped to its middle."""
    from PIL import Image
    im = _open_image(path)
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    im = bg.convert("RGB")
    w, h = im.size
    if not 1.6 <= w / h <= 2.1:
        cw, ch = (w, round(w * 630 / 1200)) if w / h < 1200 / 630 else (round(h * 1200 / 630), h)
        im = im.crop(((w - cw) // 2, (h - ch) // 2, (w - cw) // 2 + cw, (h - ch) // 2 + ch))
    if im.width > 1200:
        im = im.resize((1200, round(im.height * 1200 / im.width)), Image.LANCZOS)
    im.save(dst / "map-preview.jpg", quality=84, optimize=True, progressive=True)
    return "assets/map-preview.jpg", im.size


def write_manifest(assets: Assets, out: Path):
    """site.webmanifest: the name, icons and colors a phone uses for the home-screen app."""
    m = {"name": "Community Water Quality Testing Data Portal", "short_name": APP_NAME,
         "description": "Water quality results for New York City and New Jersey waterways.",
         "id": "./", "start_url": "./", "scope": "./", "display": "standalone",
         "background_color": "#ffffff", "theme_color": "#ffffff",
         "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                   {"src": "icon-512.png", "sizes": "512x512", "type": "image/png"},
                   {"src": "icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}
    if assets.preview:
        w, h = assets.preview_size
        m["screenshots"] = [{"src": assets.preview, "sizes": f"{w}x{h}", "type": "image/jpeg", "form_factor": "wide",
                             "label": "Map of water quality results"}]
    (out / "site.webmanifest").write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")


# ---- The parts every page shares ------------------------------------------------------------

def _head(page: str, file: str, assets: Assets, values: dict, description: str = "") -> str:
    """The shared <head> (templates/_head.html) for one page. `page` is its entry in PAGES."""
    text = lambda k: PAGES[page].get(k, "").format(**values)
    url = site_url() + ("" if file == "index.html" else file)
    esc = html.escape
    image = ""
    if assets.preview:
        w, h = assets.preview_size
        image = "\n".join([f'<meta property="og:image" content="{esc(site_url() + assets.preview)}">',
                           '<meta property="og:image:type" content="image/jpeg">',
                           f'<meta property="og:image:width" content="{w}">', f'<meta property="og:image:height" content="{h}">',
                           '<meta property="og:image:alt" content="Map of New York City waterways with sampling sites colored by water quality">',
                           '<meta name="twitter:card" content="summary_large_image">'])
    # Optional services, off until their repository variables are set (see "Search engines and visit counts" in README.md)
    code = os.environ.get("GOATCOUNTER_CODE", "").strip()
    counter = (f'<script data-goatcounter="https://{esc(code)}.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>'
               if re.fullmatch(r"[A-Za-z0-9-]+", code) else "")
    proof = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    return _fill(_template("_head.html"), {
        "META_TITLE": esc(text("title")), "META_DESCRIPTION": esc(description or text("description")),
        "SHARE_TITLE": esc(text("share")), "PAGE_URL": esc(url), "SHARE_IMAGE": image, "APP_NAME": esc(APP_NAME),
        "SITE_VERIFICATION": f'<meta name="google-site-verification" content="{esc(proof)}">' if proof else "",
        "ANALYTICS": counter}).rstrip()


def _brand(assets: Assets) -> str:
    return _fill(_template("_brand.html"), {
        "LOGO_URL": html.escape(assets.logo), "EMBLEM_URL": html.escape(assets.emblem or assets.logo), "CWQT_LOGO": assets.cwqt}).rstrip()


def _footer(assets: Assets) -> str:
    preview = ""
    if assets.preview:
        w, h = assets.preview_size
        preview = (f'<a class="preview" href="index.html" aria-label="Back to the map"><img src="{assets.preview}" alt="" width="{w}" height="{h}" '
                   'loading="lazy"></a>')
    text = _fill(_template("_footer.html"), {"MAP_PREVIEW": preview, "CWQT_LOGO": assets.cwqt,
                                             "YEAR": pd.Timestamp.now(tz="America/New_York").year})
    return text.replace('class="to-map"', 'class="to-map has-image"') if preview else text


def structured_data(samples: pd.DataFrame, sites: pd.DataFrame, assets: Assets) -> str:
    """A description of the portal and its dataset that search engines read (schema.org), so the data can
    also be found through Google Dataset Search."""
    url, swim = site_url(), "https://www.swimmablenyc.org/#organization"
    about = ("Enterococcus bacteria results for New York City and New Jersey waterways, collected by community scientists and "
             "partner labs in the Community Water Quality Testing (CWQT) program facilitated by the SWIM Coalition, with the Bronx River "
             "Alliance's own results. Each result is the most probable number (MPN) of Enterococcus colonies per 100 ml of water.")
    graph = [
        {"@type": "Organization", "@id": swim, "name": "SWIM Coalition", "alternateName": "Stormwater Infrastructure Matters Coalition",
         "url": "https://www.swimmablenyc.org/",
         "sameAs": ["https://www.instagram.com/swimcoalition/", "https://www.youtube.com/@SWIMCoalition"]},
        {"@type": "WebSite", "name": "Community Water Quality Testing Data Portal", "url": url, "inLanguage": "en", "publisher": {"@id": swim}},
        {"@type": "Dataset", "name": "Community Water Quality Testing: Enterococcus results for New York City and New Jersey waterways",
         "description": about, "url": url, "creator": {"@id": swim}, "isAccessibleForFree": True, "inLanguage": "en",
         "keywords": ["water quality", "New York City", "New Jersey", "Enterococcus", "fecal indicator bacteria", "combined sewer overflow",
                      "swimming", "Hudson River", "East River", "Bronx River", "community science"],
         "temporalCoverage": f"{samples.date.min():%Y-%m-%d}/{samples.date.max():%Y-%m-%d}", "dateModified": f"{samples.date.max():%Y-%m-%d}",
         "variableMeasured": "Enterococcus, most probable number (MPN) per 100 ml",
         "spatialCoverage": {"@type": "Place", "name": "New York City, Westchester County and northern New Jersey", "geo": {
             "@type": "GeoShape", "box": f"{sites.lat.min():.3f} {sites.lon.min():.3f} {sites.lat.max():.3f} {sites.lon.max():.3f}"}}},
    ]
    if assets.preview:
        graph[2]["image"] = url + assets.preview
    text = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script type="application/ld+json">{text}</script>'


def write_sitemap(pages: list[str], changed: pd.Timestamp, out: Path):
    """sitemap.xml: the pages search engines should list. Submit its address once in Google Search Console."""
    urls = "".join(f"  <url><loc>{html.escape(site_url() + ('' if f == 'index.html' else f))}</loc><lastmod>{changed:%Y-%m-%d}</lastmod></url>\n"
                   for f in pages)
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                     + urls + "</urlset>\n", encoding="utf-8")


# ---- Popup headings ---------------------------------------------------------

WATER_WORDS = re.compile(r"\b(River|Bay|Harbor|Creek|Kill|Channel|Canal|Lake|Basin|Inlet|Sound|"
                         r"Cove|Lagoon|Pond|Narrows|Estuary)$", re.I)


def popup_heading(site: str, waterbody: str, borough: str, town: str) -> tuple[str, str]:
    """('Rutgers Boathouse, Raritan River', 'New Brunswick · New Jersey') from the sheet's
    'Raritan River, Rutgers Boathouse, New Brunswick NJ'. Rules:
      * the location comes first, then the water name. The water name is the one the site
        name starts with (usually the Waterbody column, e.g. 'Raritan River', but sometimes a
        different one, e.g. 'Hudson River, Dyckman Marina' -> 'Dyckman Marina, Hudson River');
      * for New Jersey sites, a trailing ', <town> NJ' is dropped (the town is on line 2);
      * a name that is just the waterbody, or already contains it, stays as is; any other
        name gets the waterbody added at the end.
    Line 2 is '<town> · New Jersey' for NJ sites and '<borough> · New York' otherwise."""
    name = str(site).strip()
    wb = str(waterbody).strip()
    town = "" if pd.isna(town) else str(town).strip()
    borough = "" if pd.isna(borough) else str(borough).strip()
    nj = borough.lower() == "new jersey"
    cap = lambda t: t[:1].upper() + t[1:]
    nj_tail = re.compile(r",?\s*NJ\.?$", re.I)

    def place():
        return (f"{town} · New Jersey" if town else "New Jersey") if nj else \
               (f"{borough} · New York" if borough else "New York")

    first, _, after = name.partition(",")
    after = after.strip()
    if not wb or wb == "Unknown" or name.lower() == wb.lower():
        return name, place()
    if first.strip().lower() == wb.lower() or (after and WATER_WORDS.search(first.strip())):
        water, rest = first.strip(), after
    elif wb.lower() in name.lower():
        return cap(name), place()
    else:
        return f"{cap(name)}, {wb}", place()
    if nj:
        if not town:   # no town on the Information tab: take it from 'Hackensack, NJ'
            m = re.match(r"^(?:.*,\s*)?([^,\s][^,]*?),?\s*NJ\.?$", rest, re.I)
            if m:
                town = m.group(1).strip()
        trimmed = rest
        if town:
            trimmed = re.sub(r",?\s*" + re.escape(town) + r",?\s*NJ\.?$", "", trimmed, flags=re.I)
        trimmed = nj_tail.sub("", trimmed).strip(" ,")
        rest = trimmed or nj_tail.sub("", rest).strip(" ,") or rest
    return f"{cap(rest)}, {water}", place()


# ---- Extra map layers from data/ ------------------------------------------------

DATA_DIR = Path(__file__).resolve().parent / "data"
# data/ is sorted into one folder per kind of layer (cwqt/, sewers_stormwater/, green_infrastructure/,
# disadvantaged_communities/, flooding/); file patterns in layers.json include the folder, e.g.
# "flooding/nj_cafe_4ft_*.geojson". layers.json and data_sources.csv stay at the top of data/.


def data_files(pattern: str) -> list[Path]:
    """Files in data/ matching a pattern such as "flooding/nj_cafe_4ft_*.geojson", oldest name first
    (so the last one is the newest dated download). If nothing matches where the pattern says, any
    subfolder is searched too, so a file moved to another folder is still found. Folders named "Old"
    (where refresh_data.py keeps earlier downloads) are never used."""
    current = lambda ms: [f for f in ms if "Old" not in f.relative_to(DATA_DIR).parts]
    matches = current(DATA_DIR.glob(pattern)) or current(DATA_DIR.glob("**/" + pattern))
    if not matches and "/" in pattern:
        matches = current(DATA_DIR.glob("**/" + pattern.rsplit("/", 1)[1]))
    return sorted(matches, key=lambda f: (f.name, f.as_posix()))


# Per-site links to each site's raw results sheet ("See raw data" in the map popups).
# Any CSV in data/ matching this name, with a site_id column and a link column.
SITE_LINKS_FILE = "cwqt/CWQT_Sites_GoogleMyMap*.csv"
SITE_LINKS_COLUMN = "results_sheet_url"


def load_site_links() -> dict[int, str]:
    """{site_id: raw-results link} from data/cwqt/CWQT_Sites_GoogleMyMap.csv (newest match wins)."""
    matches = data_files(SITE_LINKS_FILE)
    if not matches:
        return {}
    links = {}
    with open(matches[-1], newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            sid_, url = (r.get("site_id") or "").strip(), (r.get(SITE_LINKS_COLUMN) or "").strip()
            if re.fullmatch(r"\d+", sid_) and url.startswith("https://"):
                links[int(sid_)] = url
    print(f"  raw-data links for {len(links)} sites from {matches[-1].name}")
    return links


def _simplify(points, tol):
    """Douglas-Peucker line simplification (tol in degrees; 1e-5 is about 1 m)."""
    pts = np.asarray(points, dtype=float)
    if len(pts) < 5:
        return pts
    keep = np.zeros(len(pts), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        seg = pts[b] - pts[a]
        rel = pts[a + 1:b] - pts[a]
        norm = np.hypot(*seg)
        d = np.abs(seg[0] * rel[:, 1] - seg[1] * rel[:, 0]) / norm if norm else np.hypot(rel[:, 0], rel[:, 1])
        i = int(np.argmax(d))
        if d[i] > tol:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    out = pts[keep]
    return out if len(out) >= 4 else pts


def _ring_area_m2(ring) -> float:
    """Approximate area of a lon/lat ring in square meters (fine at New York's latitude)."""
    a = np.asarray(ring, dtype=float)[:, :2]
    if len(a) < 3:
        return 0.0
    x, y = a[:, 0] * 84_400, a[:, 1] * 110_950          # meters per degree at about 40.7° N
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


def _slim_geometry(g, tol=1e-5, nd=5, min_area=0):
    """Round coordinates and simplify outlines. min_area (square meters): leave out polygon parts
    and holes smaller than this (specks left over from raster-based flood maps)."""
    t, c = g["type"], g["coordinates"]
    rnd = lambda arr: [[round(float(x), nd), round(float(y), nd)] for x, y, *_ in arr]

    def poly(rings):
        if min_area:
            if not rings or _ring_area_m2(rings[0]) < min_area:
                return None
            rings = rings[:1] + [r for r in rings[1:] if _ring_area_m2(r) >= min_area]
        return [rnd(_simplify([q[:2] for q in r], tol)) for r in rings]

    if t == "Point":
        return {"type": t, "coordinates": [round(float(c[0]), nd), round(float(c[1]), nd)]}
    if t == "Polygon":
        p = poly(c)
        return {"type": t, "coordinates": p} if p else None
    if t == "MultiPolygon":
        ps = [p for p in (poly(x) for x in c) if p]
        return {"type": t, "coordinates": ps} if ps else None
    if t == "LineString":
        return {"type": t, "coordinates": rnd(_simplify(c, tol))}
    if t == "MultiLineString":
        return {"type": t, "coordinates": [rnd(_simplify(l, tol)) for l in c]}
    return g


def _clean_value(v):
    if v is None:
        return None
    if isinstance(v, float):
        return int(v) if v.is_integer() else round(v, 2)
    v = str(v).strip()
    if v in ("", "None", "N/A", "nan", "NaN", "null"):
        return None
    if re.fullmatch(r"-?\d+\.0", v):          # '190845.0' -> '190845'
        v = v[:-2]
    return v


def _gi_built_date(raw, built, today):
    """The construction date of a feature, or None if it's missing or implausible
    (before built_date's min_year, e.g. the 1899-12-30 "no date" placeholder, or in the future)."""
    d = next((raw.get(k) for k in built["fields"] if raw.get(k)), None)
    d = pd.to_datetime(d, errors="coerce") if d else pd.NaT
    return d if pd.notna(d) and built.get("min_year", 0) <= d.year and d <= today else None


def _status_group(status: str) -> str:
    """The status group DEP derives from a detailed status (true in every row of the Point Layer,
    Porous Pavement and Medians files)."""
    if status.startswith("Constructed"):
        return "Constructed"
    return "In Construction" if status == "In Construction" else "Final Design"


def _gi_done(raw, complete, built, today):
    """Is a green infrastructure feature finished? Returns (done, status text for the popup).
    A feature is finished when its status starts with complete["starts_with"]. If the file also
    has a status group (complete["group_field"]) that disagrees, as happens in Regulated Projects,
    the construction date breaks the tie: finished only with a valid construction date."""
    status = str(raw.get(complete["field"]) or "").strip()
    done = status.startswith(complete["starts_with"])
    group = str(raw.get(complete.get("group_field", "")) or "").strip()
    if status and group and _status_group(status) != group:
        if (group == "Constructed") != done:
            done = bool(built) and _gi_built_date(raw, built, today) is not None
        return done, f"{status} (status group: {group})"
    return done, status or None


# ---- Helpers for data/layers.json: filters, field mapping and value formatting -------------

def _ci(v) -> str:
    return str(v).strip().casefold() if v is not None else ""


def _ci_place(v) -> str:
    """_ci, with the abbreviations some files use in place names spelled out, so "WAYNE TWP" and
    "Wayne Township" (or "HALEDON BORO" and "Haledon Borough") count as the same name."""
    t = _ci(v)
    return re.sub(r"\bboro\b\.?", "borough", re.sub(r"\btwp\b\.?", "township", t)) if t else t


_list_sets: dict = {}


def _list_set(lists: dict, name: str) -> set:
    key = (id(lists), name)
    if key not in _list_sets:
        _list_sets[key] = {_ci_place(x) for x in lists.get(name, ())}
    return _list_sets[key]


_move_file_cache: dict = {}
_move_file_warned: set = set()


def _load_move_file(pattern: str) -> list[dict]:
    """Rows of a corrected-locations CSV (a layer source's "move_file"), e.g.
    data/green_infrastructure/jersey_city_gi_locations.csv. Columns: lat and lon (the location to
    use); set_<field> (optional: replaces that field of the source file, e.g. set_street_address to
    fix a typo); note (ignored); every other column names a field of the source file, and a feature
    matches the row when each of those that's filled in equals the feature's value (ignoring case and
    spaces at the ends). Rows without lat/lon are skipped."""
    if pattern not in _move_file_cache:
        rows = []
        for path in data_files(pattern)[-1:]:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                for n, r in enumerate(csv.DictReader(fh), start=2):
                    r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
                    try:
                        lat, lon = float(r["lat"]), float(r["lon"])
                    except (KeyError, ValueError):
                        continue
                    rows.append({"row": n, "lat": round(lat, 6), "lon": round(lon, 6),
                                 "set": {k[4:]: v for k, v in r.items() if k.startswith("set_") and v},
                                 "match": {k: v for k, v in r.items()
                                           if v and k not in ("lat", "lon", "note") and not k.startswith("set_")}})
        if not rows:
            print(f"  note: move_file {pattern} not found or has no rows with lat and lon")
        _move_file_cache[pattern] = rows
    for m in _move_file_cache[pattern]:
        m.pop("used", None)
    return _move_file_cache[pattern]


def _match(cond, props: dict, lists: dict) -> bool:
    """Does a feature pass a "where" filter? cond is one condition, a list (all must pass),
    {"all": [...]} or {"any": [...]}. A condition names a "field" and one test: equals,
    not_equals, in / not_in (a list written in place), in_list / not_in_list (the name of a list
    under "lists"), contains / not_contains. Text is compared ignoring case; in_list also treats
    TWP / BORO as Township / Borough."""
    if not cond:
        return True
    if isinstance(cond, list):
        return all(_match(c, props, lists) for c in cond)
    if "all" in cond:
        return all(_match(c, props, lists) for c in cond["all"])
    if "any" in cond:
        return any(_match(c, props, lists) for c in cond["any"])
    v = _ci(_clean_value(props.get(cond["field"])))
    # in_list / not_in_list take one list name or several, e.g. ["green_grey_types", "green_roof_types"]
    in_list = lambda name: any(_ci_place(v) in _list_set(lists, n)
                               for n in ([name] if isinstance(name, str) else name))
    tests = {
        "equals": lambda t: v == _ci(t), "not_equals": lambda t: v != _ci(t),
        "in": lambda t: v in {_ci(x) for x in t}, "not_in": lambda t: v not in {_ci(x) for x in t},
        "in_list": in_list, "not_in_list": lambda t: not in_list(t),
        "contains": lambda t: _ci(t) in v, "not_contains": lambda t: _ci(t) not in v,
    }
    return all(fn(cond[k]) for k, fn in tests.items() if k in cond)


_ABBREV = {"TWP": "Township", "TWSP": "Township", "BORO": "Borough", "BORO.": "Borough",
           "CNTY": "County", "CO": "County", "CO.": "County", "TWN": "Town", "VLG": "Village",
           "AUTH": "Authority", "AUTH.": "Authority", "DEPT": "Department", "DEPT.": "Department",
           "DIV": "Division", "DIV.": "Division", "TWP.": "Township"}
_KEEP_UPPER = {"NJ", "NJDOT", "NJDEP", "NJT", "NY", "NYC", "NYS", "US", "USA", "MUA", "UA", "DPW",
               "PVSC", "BOE", "II", "III", "IV", "LLC", "PSE&G", "MTA", "PANYNJ", "RCP", "CMP",
               "HDPE", "PVC", "VCP", "ERCP", "DIP", "CIP", "MS4", "CSO", "VA", "NJIT", "RWJ"}


def _pretty_name(v: str) -> str:
    """'WAYNE TWP' -> 'Wayne Township', 'NJ TURNPIKE AUTHORITY' -> 'NJ Turnpike Authority'.
    Text that isn't all capitals is left alone."""
    if not v or v != v.upper():
        return v
    words = []
    for i, w in enumerate(v.split()):
        u = w.upper()
        words.append(_ABBREV.get(u) or (u if u in _KEEP_UPPER else
                     w.lower() if i and u in {"OF", "AND", "THE", "FOR", "AT"}
                     else "-".join(x.capitalize() for x in w.split("-"))))
    return " ".join(words)


def _num_or_none(v):
    try:
        f = float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


_NYC_COUNTY = {"Kings": "Kings (Brooklyn)", "New York": "New York (Manhattan)",
               "Richmond": "Richmond (Staten Island)", "Bronx": "Bronx", "Queens": "Queens"}


def _format_value(v, how: str):
    """Formats for "format" in data/layers.json. Returns None to leave the field out."""
    if v is None:
        return None
    n = _num_or_none(v)
    if how == "title":       # ALL CAPS -> Title Case (other text is left alone)
        s = str(v)
        return s.title().replace("'S ", "'s ") if s == s.upper() and any(c.isalpha() for c in s) else s
    if how == "name":
        return _pretty_name(str(v))
    if how == "yesno":
        return {"y": "Yes", "yes": "Yes", "n": "No", "no": "No"}.get(_ci(v), v)
    if how == "pct":         # 45.2 -> "45%"
        return None if n is None else f"{n:.0f}%"
    if how == "int":         # 1234.0 -> "1,234"
        return None if n is None else f"{n:,.0f}"
    if how == "dec1":        # 25.2272 -> "25.2"
        return None if n is None else f"{n:.1f}"
    if how == "ordinal":     # 0.6024 (a fraction) -> "60th"
        if n is None:
            return None
        k = int(round(n * 100))
        suf = "th" if 10 <= k % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(k % 10, "th")
        return f"{k}{suf}"
    if how == "inches":      # 15 -> "15 in"; 0 or negative (e.g. -999) means unknown
        return None if n is None or n <= 0 else f"{n:g} in"
    if how == "sqft":        # 1173.9 -> "1,174 sq ft"; 0 or less means unknown
        return None if n is None or n <= 0 else f"{n:,.0f} sq ft"
    if how == "fraction_pct":   # 0.069 (a fraction) -> "7%"
        return None if n is None or n <= 0 else f"{n * 100:.0f}%" if n * 100 >= 1 else "under 1%"
    if how == "nyc_county":  # "Kings" -> "Kings (Brooklyn)"
        return _NYC_COUNTY.get(str(v), v)
    if how == "year":        # 2016, "2016", "project approved in 2017", "2019?" -> "2016" / "2017" / "2019?"
        m = re.search(r"\b(1[89]\d\d|20\d\d)\b(\s*\?)?", str(int(n)) if n is not None else str(v))
        return (m[1] + ("?" if m[2] else "")) if m else None
    return v


_props_cache: dict = {}
_lookup_misses: dict = {}


def _file_props(path: Path) -> list[dict]:
    if path not in _props_cache:
        _props_cache[path] = [f.get("properties") or {}
                              for f in json.loads(path.read_text(encoding="utf-8")).get("features", [])]
    return _props_cache[path]


def _lookup_table(spec: dict) -> dict:
    """{key: value} from another file in data/, e.g. municipality -> county. Keys that map to
    more than one value are left out rather than guessed (and reported if a feature needs one)."""
    matches = data_files(spec["file"])
    if not matches:
        print(f"  note: lookup file {spec['file']} not found in data/")
        return {}
    seen: dict = {}
    ignore = {_ci(x) for x in spec.get("ignore", [])}     # values that mean "unknown", e.g. "0"
    for p in _file_props(matches[-1]):
        k, v = _ci(_clean_value(p.get(spec["key"]))), _clean_value(p.get(spec["value"]))
        if k and v is not None and _ci(v) not in ignore:
            seen.setdefault(k, set()).add(str(v))
    return {k: next(iter(vs)) for k, vs in seen.items() if len(vs) == 1}   # ambiguous names: no match


def _normalize(raw: dict, src: dict, lookups: dict, lists: dict | None = None) -> dict:
    """Rename a source file's fields to the layer's field names using the source's "map":
    {layer field: source field} or {layer field: {"value": constant}} or
    {layer field: {"from": field, "map": {code: value}, "default": value}} or
    {layer field: {"lookup": {"file", "key", "value", "match"}}} or
    {layer field: {"join": [field or any of these, ...], "sep": ", "}} (the parts that have a value,
    joined, e.g. street and city) or {layer field: {"regex": pattern, "field": field}} (the first
    group the pattern finds, e.g. the address after the comma in "Rain Garden, 4th and Washington"),
    or a list of any of these (the first one that gives a value wins). Any of these can also have
    "if": a filter (like "where") the feature must pass for the field to be filled, e.g. no
    practice size for cisterns, whose size unit isn't known."""
    if not src.get("map"):
        return dict(raw)
    out = {}
    missing = {k: {_ci(x) for x in v} for k, v in src.get("missing", {}).items()}

    def one(key, how):
        if isinstance(how, dict) and "if" in how and not _match(how["if"], raw, lists or {}):
            return None
        if isinstance(how, str):
            v = _clean_value(raw.get(how))
        elif "value" in how:
            v = how["value"]
        elif "join" in how:
            parts = [one(key, h) for h in how["join"]]
            v = how.get("sep", ", ").join(str(p) for p in parts if p is not None and str(p) != "") or None
        elif "regex" in how:
            m = re.search(how["regex"], str(_clean_value(raw.get(how["field"])) or ""))
            v = _clean_value(m[1] if m and m.groups() else m[0] if m else None)
        elif "lookup" in how:
            m = _clean_value(raw.get(how["lookup"]["match"]))
            v = lookups[_lookup_key(how)].get(_ci(m))
            if v is None and m is not None:
                _lookup_misses.setdefault(key, set()).add(str(m))
        else:
            code = _clean_value(raw.get(how["from"]))
            v = {_ci(k): x for k, x in how.get("map", {}).items()}.get(_ci(code), how.get("default", code))
        return None if v is not None and _ci(v) in missing.get(key, ()) else v

    for key, how in src["map"].items():
        out[key] = next((v for v in (one(key, h) for h in (how if isinstance(how, list) else [how]))
                         if v is not None), None)
    return out


def _lookup_key(how: dict) -> str:
    return json.dumps(how["lookup"], sort_keys=True)


def _lookup_specs(src: dict) -> list[dict]:
    hows = []
    for how in src.get("map", {}).values():
        hows += how if isinstance(how, list) else [how]
    return [h for h in hows if isinstance(h, dict) and "lookup" in h]


def _rings_of(g) -> list:
    """Outer rings of a Polygon / MultiPolygon (holes are ignored: good enough to place a feature)."""
    if not g:
        return []
    if g["type"] == "Polygon":
        return g["coordinates"][:1]
    if g["type"] == "MultiPolygon":
        return [poly[0] for poly in g["coordinates"] if poly]
    return []


def _in_ring(x, y, ring) -> bool:
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _mask(spec: dict, lists: dict) -> list:
    """The shapes named by a source's "drop_inside": [(bbox, ring), ...], simplified to ~5 m."""
    matches = data_files(spec["file"])
    if not matches:
        print(f"  note: drop_inside file {spec['file']} not found in data/; nothing dropped")
        return []
    parts = []
    for feat in json.loads(matches[-1].read_text(encoding="utf-8")).get("features", []):
        if not _match(spec.get("where"), feat.get("properties") or {}, lists):
            continue
        for ring in _rings_of(feat.get("geometry")):
            r = np.asarray(_simplify([q[:2] for q in ring], 5e-5)).tolist()
            if len(r) >= 4:
                xs, ys = [q[0] for q in r], [q[1] for q in r]
                parts.append(((min(xs), min(ys), max(xs), max(ys)), r))
    return parts


def _mostly_inside(g, mask: list, samples: int = 15) -> bool:
    """True when most of a few points spread along the feature's outline fall inside the mask."""
    pts = []
    for ring in _rings_of(g) or ([g["coordinates"]] if g and g["type"] == "Point" else []):
        step = max(1, len(ring) // samples)
        pts += ring[::step][:samples]
    if not pts:
        return False
    hits = 0
    for x, y, *_ in pts:
        if any(b[0] <= x <= b[2] and b[1] <= y <= b[3] and _in_ring(x, y, r) for b, r in mask):
            hits += 1
    return hits * 2 > len(pts)


_M_PER_DEG = (84_400, 110_950)      # meters per degree of longitude / latitude at about 40.7° N


def _center_point(g):
    """A point for a Polygon / MultiPolygon: the center of its largest part (or a point on its outline
    if that center falls outside, as it can for an L-shaped roof). Points are returned as they are."""
    if not g or g["type"] == "Point":
        return g
    rings = _rings_of(g)
    if not rings:
        return None
    ring = max(rings, key=_ring_area_m2)
    a = np.asarray(ring, dtype=float)[:, :2]
    x, y = a[:, 0], a[:, 1]
    cross = x * np.roll(y, -1) - np.roll(x, -1) * y
    area = cross.sum() / 2
    if abs(area) < 1e-14:
        cx, cy = float(x.mean()), float(y.mean())
    else:
        cx = float(((x + np.roll(x, -1)) * cross).sum() / (6 * area))
        cy = float(((y + np.roll(y, -1)) * cross).sum() / (6 * area))
    if not _in_ring(cx, cy, ring):
        cx, cy = float(x[0]), float(y[0])
    return {"type": "Point", "coordinates": [cx, cy]}


def _meters_to_shape(x, y, g) -> float:
    """Distance in meters from a lon/lat point to a polygon (0 if the point is inside it)."""
    best = math.inf
    for ring in _rings_of(g):
        if _in_ring(x, y, ring):
            return 0.0
        a = (np.asarray(ring, dtype=float)[:, :2] - [x, y]) * _M_PER_DEG
        p, q = a[:-1], a[1:]
        d = q - p
        L2 = (d ** 2).sum(axis=1)
        t = np.clip(np.where(L2 > 0, -(p * d).sum(axis=1) / np.where(L2 > 0, L2, 1), 0), 0, 1)
        best = min(best, float(np.hypot(*(p + t[:, None] * d).T).min()))
    return best


def _duplicate_finder(spec: dict):
    """For a source's "skip_duplicates_of" (see the notes in layers.json): returns a function that
    tells whether a feature duplicates one in another file, and what it matched (file, index, properties).
    A feature counts as a duplicate when it is on the same tax lot (spec["key"], e.g. BBL) as one of
    the other file's shapes AND either lies within spec["within_m"] meters of it or records the same
    area (within spec["area_tolerance"], e.g. 0.02 = 2%)."""
    matches = data_files(spec["file"])
    if not matches:
        print(f"  note: skip_duplicates_of file {spec['file']} not found in data/; nothing left out")
        return lambda raw, g: None
    by_key: dict = {}
    for i, feat in enumerate(json.loads(matches[-1].read_text(encoding="utf-8")).get("features", [])):
        p, g = feat.get("properties") or {}, feat.get("geometry")
        k = _clean_value(p.get(spec["other_key"]))
        if k is not None and g:
            by_key.setdefault(str(k), []).append((g, _num_or_none(p.get(spec.get("other_area", ""))), p, i))
    within, tol = spec.get("within_m", 20), spec.get("area_tolerance", 0.02)

    def find(raw, g):
        k = _clean_value(raw.get(spec["key"]))
        pt = _center_point(g)
        if k is None or not pt:
            return None
        area = _num_or_none(raw.get(spec.get("area", "")))
        x, y = pt["coordinates"][:2]
        for og, oarea, op, i in by_key.get(str(k), []):
            near = _meters_to_shape(x, y, og) <= within
            same_area = bool(area and oarea) and abs(area - oarea) <= tol * max(area, oarea)
            if near or same_area:
                return matches[-1], i, op       # the other file, the feature's place in it, its properties
        return None
    return find


_place_cache: dict = {}
_PLACE_SUFFIX = re.compile(r"\s+(city|borough|township|town|village)$")


def _place_finder(spec: dict):
    """For a source's "locate" (see the notes in layers.json): returns a function giving a point's
    (county, municipality, how found), for files that have neither, only a free-text town name
    (Rutgers' green infrastructure database has a "City" that can be a neighborhood like "Colonia").
      1. The town name, when it names exactly one municipality in the reference files ("Clark" ->
         Clark Township, Union County), or one of several in the county the point lies in
         ("Springfield" -> Springfield Township in Union County rather than Burlington County).
      2. Otherwise where the point lies: inside a "shapes" polygon (NJ Overburdened Communities
         block groups), else the most common place among its "neighbors" nearest "points"
         (NJDEP's MS4 outfalls, which cover every New Jersey town), if the nearest is within
         "max_m" meters.
    The town name comes first because a point near a town line can be placed in the wrong town."""
    key = json.dumps(spec, sort_keys=True)
    if key in _place_cache:
        return _place_cache[key]
    names: dict = {}                     # normalized municipality name -> {(county, municipality)}
    shapes, pts, labels = [], [], []

    def place_of(p, s):
        c = _clean_value(p.get(s["county"]))
        m = _clean_value(p.get(s["municipality"]))
        if c is None or m is None or _ci(c) in {_ci(x) for x in s.get("ignore", [])}:
            return None
        c, m = str(c).title(), _pretty_name(str(m))
        for k in {_ci_place(m), _PLACE_SUFFIX.sub("", _ci_place(m))}:
            names.setdefault(k, set()).add((c, m))
        return (c, m)

    for s in spec.get("shapes", []):
        matches = data_files(s["file"])
        if not matches:
            print(f"  note: locate file {s['file']} not found in data/")
            continue
        for feat in json.loads(matches[-1].read_text(encoding="utf-8")).get("features", []):
            pl = place_of(feat.get("properties") or {}, s)
            for ring in _rings_of(feat.get("geometry")) if pl else []:
                xs, ys = [q[0] for q in ring], [q[1] for q in ring]
                shapes.append(((min(xs), min(ys), max(xs), max(ys)), ring, pl))
    for s in spec.get("points", []):
        matches = data_files(s["file"])
        if not matches:
            print(f"  note: locate file {s['file']} not found in data/")
            continue
        for feat in json.loads(matches[-1].read_text(encoding="utf-8")).get("features", []):
            g = feat.get("geometry")
            pl = place_of(feat.get("properties") or {}, s)
            if pl and g and g.get("type") == "Point" and g.get("coordinates"):
                pts.append(g["coordinates"][:2])
                labels.append(pl)
    xy = np.asarray(pts, dtype=float) * _M_PER_DEG if pts else np.zeros((0, 2))
    k, max_m = spec.get("neighbors", 7), spec.get("max_m", 3000)

    def by_map(x, y):
        for b, ring, pl in shapes:
            if b[0] <= x <= b[2] and b[1] <= y <= b[3] and _in_ring(x, y, ring):
                return pl, "inside a block group"
        if len(xy):
            d = np.hypot(*(xy - np.array([x, y]) * _M_PER_DEG).T)
            near = np.argsort(d)[:k]
            if d[near[0]] <= max_m:
                votes = Counter(labels[i] for i in near)
                return votes.most_common(1)[0][0], f"nearest outfalls ({d[near[0]]:.0f} m)"
        return None, "not found"

    def find(raw, g):
        pt = _center_point(g)
        if not pt:
            return None, None, "no location"
        mapped, how = by_map(*pt["coordinates"][:2])
        town = _ci_place(_clean_value(raw.get(spec.get("name", ""))) or "")
        cands = names.get(town) or names.get(_PLACE_SUFFIX.sub("", town)) or set() if town else set()
        if len(cands) == 1:
            pl, how = next(iter(cands)), "town name"
        elif cands and mapped and (same := [c for c in cands if c[0] == mapped[0]]) and len(same) == 1:
            pl, how = same[0], "town name and county"
        else:
            pl = mapped
        return (pl[0], pl[1], how) if pl else (None, None, how)

    _place_cache[key] = find
    return find


def _address_number(v) -> str | None:
    """'742 Grand Street, Jersey City' -> '742'; '300-334 Ogden Ave' -> '300'."""
    m = re.match(r"\s*(\d+)", str(v or ""))
    return m[1] if m else None


def _md_inline(text: str) -> str:
    """Escape text and turn [link text](address) into links; **text** is bold. Addresses can be
    web links (opened in a new tab) or links within the portal, e.g. data-sources.html#green-roofs."""
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))
    def link(m):
        url = html.unescape(m[2])
        new_tab = ' target="_blank" rel="noopener"' if url.startswith("http") else ""
        return f'<a href="{html.escape(url)}"{new_tab}>{m[1]}</a>'
    return re.sub(r"\[([^\]]+)\]\(((?:https?://|#|[\w.-]+\.html)[^)\s]*)\)", link, t)


def _info_html(lines) -> str:
    """layers.json "info" (a list of lines) -> HTML for the map's "i" box. A line starting with "- "
    is a bullet; **text** is bold. Everything else is escaped, so plain text is safe to write."""
    out, items = [], []
    # **bold**; [link text](https://...) opens in a new tab; [link text](data-sources.html#...) in this one
    bold = _md_inline
    for line in ([lines] if isinstance(lines, str) else lines or []):
        if line.startswith("- "):
            items.append(f"<li>{bold(line[2:])}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        out.append(f"<p>{bold(line)}</p>")
    if items:
        out.append("<ul>" + "".join(items) + "</ul>")
    return "".join(out)


def data_layer_groups() -> dict:
    """layers.json "groups": {group name: {"info": [lines], "info_link": page}} -> what the map needs
    for the "i" button beside that group's name in the Layers menu (e.g. Green Infrastructure, whose
    box explains every layer in the group and where its data comes from)."""
    try:
        cfg = json.loads((DATA_DIR / "layers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: {"info": _info_html(g["info"]), "infoLink": g.get("info_link")}
            for name, g in cfg.get("groups", {}).items() if not name.startswith("_") and g.get("info")}


def build_data_layers(out: Path) -> list[dict]:
    """Turn the files listed in data/layers.json into small GeoJSON files in out/layers/
    (only the fields the popups use, coordinates rounded to ~1 m, outlines simplified).
    Returns what the map needs to know about each layer."""
    cfg_path = DATA_DIR / "layers.json"
    if not cfg_path.exists():
        return []
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    lists = {k: set(v) for k, v in cfg.get("lists", {}).items() if isinstance(v, list)}
    today = pd.Timestamp.now().normalize()
    layer_dir = out / "layers"
    layer_dir.mkdir(parents=True, exist_ok=True)
    metas = []
    for L in cfg.get("layers", []):
        # A layer reads its own "files" and/or several "sources", each with its own files, field
        # names ("map") and filter ("where"), e.g. NYC and New Jersey outfalls in one layer.
        sources = ([{"files": L["files"]}] if L.get("files") else []) + L.get("sources", [])
        jobs, file_label = [], {}
        for src in sources:
            for pattern in src["files"]:
                matches = data_files(pattern)
                if matches:
                    jobs.append((src, matches[-1]))    # newest dated download wins
                    file_label[matches[-1]] = {**L.get("file_labels", {}),
                                               **src.get("file_labels", {})}.get(pattern)
                else:
                    print(f"  note: no file in data/ matches {pattern} (layer '{L['name']}')")
        files = [f for _, f in jobs]
        if not files:
            print(f"  note: no file in data/ matches layer '{L['name']}'; skipped")
            continue
        cats = L.get("categories")
        values = L.get("values", {})
        # complete / built_date / only can also be set per source (the Green Roofs layer checks
        # status only for NYC DEP's files; The Nature Conservancy's roofs have no status)
        complete, built = L.get("complete"), L.get("built_date")
        only = L.get("only")              # "complete" or "pipeline": keep just those features
        any_complete = bool(complete) or any(s.get("complete") for s in sources)
        any_built = bool(built) or any(s.get("built_date") for s in sources)
        # credit (per source): a line at the bottom of the popup crediting the data's authors,
        # e.g. the license and citation of The Nature Conservancy's green roofs
        credits = list(dict.fromkeys(s["credit"] for s in sources if s.get("credit")))
        # Fields made here rather than read from the file: "_source" (the file's label),
        # "_done" (1 = finished, 0 = in design/construction), "_built" (month and year finished),
        # "_status" (the status, noting the status group when the two disagree) and "_credit"
        made = ["_source"] if L.get("file_labels") or any(s.get("file_labels") for s in sources) else []
        made += ["_done"] if any_complete and not only else []
        made += ["_credit"] if credits else []
        keep = [k for k in [L.get("title"), L.get("subtitle"), L.get("contacts"), L.get("website")] + list(L.get("fields", {}))
                + made if k]
        keep = list(dict.fromkeys(keep))
        if not any_built:
            keep = [k for k in keep if k != "_built"]
        where = L.get("where")
        unlisted = {}
        if cats and cats["field"] not in keep:
            keep.append(cats["field"])
        # Compact format: every distinct value is stored once in "s" and features refer to it
        # by number; points are just [lon, lat]. (The map turns this back into GeoJSON.)
        strings, index = [], {}

        def sid(v):
            v = f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
            if v not in index:
                index[v] = len(strings)
                strings.append(v)
            return index[v]

        rows, kinds, counts = [], set(), {}
        dupes_found = []
        placed = []          # "locate" results, for checking: tables/<layer id>_places.csv
        merge_cands = []     # features of sources with a "merge_rank" (see merge_duplicates below)
        spread_rows = {}     # row -> meters, for sources with "spread_overlaps_m"
        popup_keys = set(L.get("fields", {})) | {L.get("title")}
        row_of, centers = {}, {}     # (file, feature number) -> row; row -> [lon, lat, size in m]
        for src, f in jobs:
            lookups = {_lookup_key(h): _lookup_table(h["lookup"]) for h in _lookup_specs(src)}
            # drop_inside: leave out features lying mostly inside other shapes (e.g. FEMA flood zones in
            # the Passaic County towns the portal doesn't cover, which the FEMA file has no town for)
            mask = _mask(src["drop_inside"], lists) if src.get("drop_inside") else None
            n_dropped = 0
            # skip_duplicates_of: leave out features that are already in another file (NYC DEP green
            # roofs that The Nature Conservancy's file also has)
            dupe_of = _duplicate_finder(src["skip_duplicates_of"]) if src.get("skip_duplicates_of") else None
            s_complete = src["complete"] if "complete" in src else complete
            s_built = src["built_date"] if "built_date" in src else built
            as_points = src.get("as_points", L.get("as_points", False))
            small_points = src.get("points_when_small", L.get("points_when_small", False))
            credit = credits.index(src["credit"]) if src.get("credit") else None
            src_values = {k: {_ci(c): x for c, x in m.items()} for k, m in src.get("values", {}).items()}
            fmt = {**L.get("format", {}), **src.get("format", {})}
            # locate: fill in county and municipality for files that have only a town name (Rutgers),
            # so "where" can keep the portal's New Jersey area
            locate = _place_finder(src["locate"]) if src.get("locate") else None
            loc_fields = (src.get("locate") or {}).get("fields", {"county": "county", "municipality": "municipality"})
            # move: put features at corrected coordinates, e.g. the two projects at 1 Bowers St in
            # Jersey City that the city's file places on one spot
            moves, n_moved = src.get("move", []), 0
            # move_file: the same from a CSV that staff can edit (e.g. locations found for Jersey City
            # projects the city's file has no coordinates for); see _load_move_file
            file_moves = _load_move_file(src["move_file"]) if src.get("move_file") else []
            n_before = len(rows)
            for fi, feat in enumerate(json.loads(f.read_text(encoding="utf-8")).get("features", [])):
                g = feat.get("geometry")
                if not moves and not file_moves and (not g or not g.get("coordinates")):
                    continue        # no location (only "move" or "move_file" can give one)
                props = feat.get("properties") or {}
                fm = next((m for m in file_moves if m["match"] and all(
                    _ci(_clean_value(props.get(k))) == _ci(v) for k, v in m["match"].items())), None)
                if fm:
                    fm["used"] = True
                    props = {**props, **fm["set"]}
                    g = {"type": "Point", "coordinates": [fm["lon"], fm["lat"]]}
                    n_moved += 1
                raw = _normalize(props, src, lookups, lists)
                for mv in ([] if fm else moves):
                    if _match(mv.get("where"), raw, lists):
                        g = {"type": "Point", "coordinates": [float(mv["to"][1]), float(mv["to"][0])]}  # to: [lat, lon]
                        n_moved += 1
                        break
                if not g or not g.get("coordinates"):
                    continue
                if locate:
                    county, muni, how = locate(raw, g)
                    raw = dict(raw)
                    if _clean_value(raw.get(loc_fields["county"])) is None:
                        raw[loc_fields["county"]] = county
                    if _clean_value(raw.get(loc_fields["municipality"])) is None:
                        raw[loc_fields["municipality"]] = muni
                    placed.append([f.name, _clean_value(raw.get(L.get("title", ""))),
                                   _clean_value(raw.get(src["locate"].get("name", ""))),
                                   raw.get(loc_fields["county"]), raw.get(loc_fields["municipality"]), how,
                                   "yes" if _match(src.get("where"), raw, lists) else "no"])
                if not _match(src.get("where"), raw, lists):
                    continue
                if mask and _mostly_inside(g, mask):
                    n_dropped += 1
                    continue
                if where and ("any" in where or "all" in where or isinstance(where, list)):
                    if not _match(where, raw, lists):
                        continue
                elif where:   # e.g. only labs whose status is "Active"
                    if not _match(where, raw, lists):
                        continue
                    wv = str(_clean_value(raw.get(where["field"])) or "")
                    if "note_unless_in" in where and wv not in lists.get(where["note_unless_in"], set()):
                        unlisted[wv or "(blank)"] = unlisted.get(wv or "(blank)", 0) + 1
                raw = dict(raw)
                raw["_source"] = file_label.get(f)
                if credit is not None:
                    raw["_credit"] = str(credit)
                if s_complete:
                    done, raw["_status"] = _gi_done(raw, s_complete, s_built, today)
                    if only and (only == "complete") != done:
                        continue
                    raw["_done"] = "1" if done else "0"
                    if s_built and done:   # month and year finished, only for finished features
                        d = _gi_built_date(raw, s_built, today)
                        if d is not None:
                            raw["_built"] = f"{d:%B %Y}"
                if dupe_of:
                    other = dupe_of(raw, g)
                    if other is not None:
                        dupes_found.append((f.name, raw, other, src["skip_duplicates_of"]))
                        continue
                if as_points:
                    g = _center_point(g)
                    if not g:
                        continue
                vals = []
                for k in keep:
                    v = _clean_value(raw.get(k))
                    if v is not None and k in src_values:
                        v = src_values[k].get(_ci(v), v)
                    if v is not None:
                        v = values.get(k, {}).get(str(v), v)
                    if v is not None and k in fmt:
                        v = _format_value(v, fmt[k])
                    vals.append(-1 if v is None or v == "" else sid(v))
                gs = _slim_geometry(g, tol=src.get("simplify", L.get("simplify", 1e-5)),
                                    min_area=src.get("min_area", L.get("min_area", 0)))
                if gs is None:          # every part smaller than min_area
                    continue
                kinds.add("point" if g["type"] == "Point" else "shape")
                row = [gs["coordinates"] if g["type"] == "Point" else gs, vals]
                if cats:
                    rv = str(_clean_value(raw.get(cats["field"])))
                    row.append(next((i for i, c in enumerate(cats["classes"])
                                     if rv in c.get("values", []) or rv in lists.get(c.get("list"), ())),
                                    len(cats["classes"])))
                row_of[(f, fi)] = len(rows)
                if small_points and g["type"] != "Point":
                    # points_when_small: the map draws this shape as a point while it's too small to see
                    c = _center_point(g)
                    if c:
                        size = math.sqrt(sum(_ring_area_m2(r) for r in _rings_of(g)))   # meters
                        centers[len(rows)] = [round(c["coordinates"][0], 5), round(c["coordinates"][1], 5),
                                              round(size, 1)]
                if "merge_rank" in src and g["type"] == "Point":
                    score = sum(1 for k, v in zip(keep, vals) if v != -1 and k in popup_keys)
                    x, y = g["coordinates"][:2]
                    addr = raw.get(L.get("merge_duplicates", {}).get("address", "address"))
                    merge_cands.append({"row": len(rows), "rank": src["merge_rank"], "file": f.name,
                                        "x": x, "y": y, "num": _address_number(addr), "score": score,
                                        "title": _clean_value(raw.get(L.get("title", ""))),
                                        "address": _clean_value(addr),
                                        "project": _clean_value(raw.get(L.get("merge_duplicates", {}).get("project", "")))})
                if src.get("spread_overlaps_m") and g["type"] == "Point":
                    spread_rows[len(rows)] = float(src["spread_overlaps_m"])
                rows.append(row)
            if n_moved:
                print(f"  {f.name}: placed {n_moved} features at corrected coordinates (\"move\" / \"move_file\")")
            unused = [m["row"] for m in file_moves if not m.get("used")]
            if unused and src["move_file"] not in _move_file_warned:
                _move_file_warned.add(src["move_file"])
                print(f"  note: {len(unused)} row(s) of {src['move_file']} match no feature in {f.name} "
                      f"(was the file corrected?): rows {', '.join(map(str, unused))}")
            counts[f.name] = len(rows) - n_before
            if mask is not None:
                print(f"  {f.name}: left out {n_dropped:,} features inside the drop_inside shapes")
            for k, ms in _lookup_misses.items():
                print(f"  note: no {k} found for {', '.join(sorted(ms))} in {f.name}; those features "
                      f"have no {k}" + (" and may be filtered out" if src.get("where") else ""))
            _lookup_misses.clear()
        if dupes_found:
            # carry: fields copied from a left-out feature onto the one kept, e.g. DEP's "Rooftop Farm"
            # becomes the title of The Nature Conservancy's roof it duplicates (values in carry_ignore,
            # such as a plain "Green Roof", aren't copied)
            n_carried = 0
            for _, raw, (of, oi, _), spec in dupes_found:
                r = row_of.get((of, oi))
                for k in spec.get("carry", []) if r is not None and k in keep else []:
                    v = _clean_value(raw.get(k))
                    if v is not None and _ci(v) not in {_ci(x) for x in spec.get("carry_ignore", [])}:
                        rows[r][1][keep.index(k)] = sid(values.get(k, {}).get(str(v), v))
                        n_carried += 1
            # The features left out as duplicates, for checking: tables/<layer id>_duplicates_left_out.csv
            tbl = out / "tables"
            tbl.mkdir(parents=True, exist_ok=True)
            spec = dupes_found[0][3]
            show = [k for k in keep if not k.startswith("_")] + ["_status", "_built"]
            with open(tbl / f"{L['id']}_duplicates_left_out.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["file"] + show + ["matched_" + k for k in spec.get("report", [])])
                for name, raw, (_, _, other), _ in dupes_found:
                    w.writerow([name] + [_clean_value(raw.get(k)) for k in show]
                               + [_clean_value(other.get(k)) for k in spec.get("report", [])])
            if n_carried:
                print(f"  layer '{L['name']}': {n_carried} kept features took a field ({', '.join(spec.get('carry', []))}) "
                      f"from the duplicate left out")
            print(f"  layer '{L['name']}': left out {len(dupes_found)} features already in "
                  f"{data_files(spec['file'])[-1].name} (listed in tables/{L['id']}_duplicates_left_out.csv)")
        if merge_cands:
            # merge_duplicates: the same project listed by two sources (e.g. a Jersey City rain garden in
            # both Rutgers' database and the city's file). Two features from different files are the same
            # when they lie within "within_m" meters and their addresses start with the same number (or,
            # without numbers, lie within "close_m" meters and have the same title). The one with more
            # popup fields filled in is kept; on a tie, the source with the lower "merge_rank".
            spec = L.get("merge_duplicates", {})
            within, close = spec.get("within_m", 150), spec.get("close_m", 15)
            drop, pairs = set(), []
            for i, a in enumerate(merge_cands):
                for b in merge_cands[i + 1:]:
                    if a["file"] == b["file"] or a["row"] in drop or b["row"] in drop:
                        continue
                    d = math.hypot((a["x"] - b["x"]) * _M_PER_DEG[0], (a["y"] - b["y"]) * _M_PER_DEG[1])
                    same = (d <= within and a["num"] and a["num"] == b["num"]) or \
                           (d <= close and not (a["num"] and b["num"]) and _ci(a["title"]) == _ci(b["title"]))
                    if same:
                        keep_a = (a["score"], -a["rank"]) >= (b["score"], -b["rank"])
                        kept, gone = (a, b) if keep_a else (b, a)
                        drop.add(gone["row"])
                        pairs.append((kept, gone, d))
            if drop:
                tbl = out / "tables"
                tbl.mkdir(parents=True, exist_ok=True)
                with open(tbl / f"{L['id']}_merged_duplicates_left_out.csv", "w", newline="", encoding="utf-8") as fh:
                    w = csv.writer(fh)
                    w.writerow(["kept_file", "kept_title", "kept_project", "kept_address", "kept_fields_filled",
                                "left_out_file", "left_out_title", "left_out_project", "left_out_address",
                                "left_out_fields_filled", "meters_apart"])
                    for k_, g_, d in pairs:
                        w.writerow([k_["file"], k_["title"], k_["project"], k_["address"], k_["score"],
                                    g_["file"], g_["title"], g_["project"], g_["address"], g_["score"], round(d)])
                new_index = {}
                for i in range(len(rows)):
                    if i not in drop:
                        new_index[i] = len(new_index)
                rows = [r for i, r in enumerate(rows) if i not in drop]
                centers = {new_index[i]: c for i, c in centers.items() if i in new_index}
                spread_rows = {new_index[i]: m for i, m in spread_rows.items() if i in new_index}
                for c in merge_cands:
                    if c["row"] in drop:
                        counts[c["file"]] -= 1
                print(f"  layer '{L['name']}': left out {len(drop)} features listed by two sources "
                      f"(listed in tables/{L['id']}_merged_duplicates_left_out.csv)")
        if spread_rows:
            # spread_overlaps_m: points on exactly the same spot (within about 1 m) are moved apart onto
            # a small circle of this radius, so each one can be seen and clicked (e.g. Jersey City's
            # three projects all placed at City Hall, 280 Grove St)
            spots: dict = {}
            for r in spread_rows:
                x, y = rows[r][0][:2]
                spots.setdefault((round(x, 5), round(y, 5)), []).append(r)
            n_spread = 0
            for (x, y), rs in spots.items():
                if len(rs) < 2:
                    continue
                for j, r in enumerate(rs):
                    ang, m = 2 * math.pi * j / len(rs), spread_rows[r]
                    rows[r][0] = [round(x + m * math.cos(ang) / _M_PER_DEG[0], 6),
                                  round(y + m * math.sin(ang) / _M_PER_DEG[1], 6)]
                n_spread += len(rs)
            if n_spread:
                print(f"  layer '{L['name']}': moved {n_spread} points that shared a spot slightly apart")
        if placed:
            tbl = out / "tables"
            tbl.mkdir(parents=True, exist_ok=True)
            with open(tbl / f"{L['id']}_places.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["file", "title", "town_in_file", "county", "municipality", "found_by", "in_area_and_not_removed"])
                w.writerows(sorted(placed, key=lambda r: (r[6] != "yes", r[3] or "", r[4] or "")))
        if unlisted:
            print(f"  note: types not in the '{where['note_unless_in']}' list, drawn as "
                  f"'{L['name']}' or its pipeline (check data/layers.json): "
                  + ", ".join(f"{k} ({n})" for k, n in sorted(unlisted.items())))
        # Points stay as plain [lon, lat] even when a layer also has shapes; the map draws only the
        # points on screen and every shape.
        points = kinds == {"point"}
        kind = "point" if points else "shape" if kinds == {"shape"} else "mixed"
        path = layer_dir / f"{L['id']}.json"
        layer_json = {"k": keep, "s": strings, "p": points, "f": rows}
        if centers:
            layer_json["c"] = centers      # shapes drawn as points while small (points_when_small)
        path.write_text(json.dumps(layer_json,
                                   separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        feats = rows
        metas.append({
            "id": L["id"], "group": L.get("group", "Other layers"), "name": L["name"],
            "url": f"layers/{L['id']}.json", "title": L.get("title"), "titleText": L.get("title_text"),
            "subtitleText": L.get("subtitle_text"),
            "titlePrefix": L.get("titlePrefix", ""),
            "subtitle": L.get("subtitle"), "contacts": L.get("contacts"), "website": L.get("website"),
            "hover": bool(L.get("hover")),
            "fields": [[k, lab] for k, lab in L.get("fields", {}).items()],
            "style": L.get("style", {}), "minZoom": L.get("minZoom", 0), "on": bool(L.get("on")),
            "kind": kind, "complete": any_complete and not only, "pipeline": only == "pipeline",
            "credits": [_md_inline(c) for c in credits],
            "interactive": L.get("interactive", True) is not False,
            "info": _info_html(L["info"]) if L.get("info") else None,
            "infoLink": L.get("info_link"),
            "categories": ({"label": cats.get("label", ""),
                            "classes": [{"label": c["label"], "color": c["color"]} for c in cats["classes"]]
                                       + ([] if cats.get("other") is False   # "other": false = no "Other" key
                                          else [cats.get("other", {"label": "Other", "color": "#8a8f99"})])}
                           if cats else None),
        })
        print(f"  layer '{L['name']}': {len(feats):,} features from "
              f"{', '.join(f'{x.name} ({counts.get(x.name, 0):,})' for x in files)} "
              f"-> {path.stat().st_size / 1e6:.1f} MB")
    return metas


def _num(v, nd=1):
    """JSON-safe number: NaN/None -> None, otherwise rounded."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    f = round(f, nd)
    return int(f) if nd == 0 or f.is_integer() else f


def _stat_rows(stats: pd.DataFrame, site_ids: set) -> list:
    """One compact row per site:
    [site_id, geomean, n, pct_over, gm_dry, n_dry, gm_wet, n_wet, first, last, last_mpn, samples from a partner]"""
    rows = []
    for _, st in stats.sort_values("geomean").iterrows():
        if st.site_id not in site_ids:
            continue
        rows.append([int(st.site_id), _num(st.geomean), int(st.n), _num(st.pct_over_limit, 0),
                     _num(st.geomean_dry), int(st.n_dry), _num(st.geomean_wet), int(st.n_wet),
                     f"{st['first']:%Y-%m-%d}", f"{st['last']:%Y-%m-%d}", _num(st.last_mpn), int(st.n_partner)])
    return rows


def build_map(samples, season, sites, site_all, site_year, win, pdfs: dict, assets: Assets, out: Path,
              extra_layers: list | None = None):
    """Write the map page (index.html) from templates/map.html."""
    have = sites[sites.site_id.isin(season.site_id)].dropna(subset=["lat", "lon"])
    ids = set(have.site_id)
    program = have[have.site_code == ""]          # the map opens on the program's sites
    raw_links = load_site_links()
    raw_links.update({int(r.site_id): bronx_river.SHEET_URL
                      for r in have[have.site_code != ""].itertuples()})
    y0, y1 = int(season.year.min()), int(season.year.max())

    # Order of the choices under Layers > CWQT water quality. The first one is shown when
    # the map opens; "earlier": True puts a season under the nested "Earlier seasons" list.
    # "legend" is the part in brackets in the legend title, e.g. "Enterococcus Bacteria Levels (2026 results)".
    # "avg" labels the geometric mean on the popups' dry and wet bars, e.g. "2026 avg: 64".
    seasons = sorted((int(y) for y in site_year.year.unique()), reverse=True)
    layers = [{"name": f"{seasons[0]} season", "label": f"{seasons[0]} season", "legend": f"{seasons[0]} results",
               "avg": f"{seasons[0]} avg",
               "rows": _stat_rows(site_year[site_year.year == seasons[0]], ids)}]
    if win is not None and len(win):
        s0, s1 = win.window_start.iloc[0], win.window_end.iloc[0]
        layers.append({"name": f"Latest 30 days ({s0:%b %-d}–{s1:%b %-d})",
                       "label": f"30 days, {s0:%b %-d}–{s1:%b %-d, %Y}", "legend": "Latest 30 Days", "avg": "30-day avg",
                       "rows": _stat_rows(win, ids)})
    layers.append({"name": f"All seasons ({y0}–{y1})", "label": f"all seasons {y0}–{y1}", "legend": f"{y0}–{y1}", "avg": "Historic avg",
                   "rows": _stat_rows(site_all, ids)})
    for y in seasons[1:]:
        layers.append({"name": f"{y} season", "label": f"{y} season", "legend": f"{y} results", "avg": f"{y} avg", "earlier": True,
                       "rows": _stat_rows(site_year[site_year.year == y], ids)})

    data = {
        # site_id -> [popup title, place line, NYS DEC class, lat, lon, NJ DEP class, "Site ID 33"]
        "sites": {int(r.site_id): [*popup_heading(r.site, r.waterbody, r.borough, r.neighborhood),
                                   r.dec_class, round(float(r.lat), 5), round(float(r.lon), 5),
                                   r.nj_class, site_label(r)]
                  for r in have.itertuples()},
        "partner": bronx_river.NAME,
        "extraLayers": extra_layers or [],
        # group name -> {"info", "infoLink"}: the "i" button beside a group in the Layers menu
        "groupInfo": data_layer_groups(),
        # site_id -> [[season, geomean], ...] for the popup trend chart
        "trend": {int(sid): [[int(y), _num(gm)] for y, gm in zip(g.year, g.geomean) if np.isfinite(gm)]
                  for sid, g in site_year.sort_values("year").groupby("site_id")},
        "overall": {int(r.site_id): _num(r.geomean) for r in site_all.itertuples()},
        "pdfs": {sid: rel for sid, rel in pdfs.items() if sid in ids},
        "raw": {sid: url for sid, url in raw_links.items() if sid in ids},
        "layers": layers,
        "years": [y0, y1],
        "cfg": {"good": GOOD_MAX, "adv": ADVISORY_MAX, "limit": SINGLE_SAMPLE_LIMIT,
                "minN": MIN_SAMPLES_FOR_GEOMEAN, "floor": MPN_FLOOR,
                "crit": {k: list(v) for k, v in DEC_CRITERIA.items()},
                "njCrit": {k: list(v) for k, v in NJ_CRITERIA.items()},
                "colors": CATEGORY_COLORS, "labels": CATEGORY_LABELS,
                "series": SERIES, "ink2": INK_2},
        "bounds": [[float(program.lat.min()), float(program.lon.min())],
                   [float(program.lat.max()), float(program.lon.max())]],
    }
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    waters = ", ".join(sorted(w for w in have.waterbody.unique() if w != "Unknown"))
    page = _fill(_template("map.html"), {
        "HEAD": _head("map", "index.html", assets, {"sites": len(have), "first": y0}),
        "STRUCTURED_DATA": structured_data(samples, have, assets), "BRAND": _brand(assets),
        "CHARTS_TITLE": html.escape(CHARTS_TITLE), "CHARTS_SHORT": html.escape(CHARTS_SHORT),
        "N_SITES": len(have), "FIRST_SEASON": y0, "WATERBODIES": html.escape(waters)})
    _warn_unfilled(page.replace("{{DATA}}", ""), "map.html")
    out.write_text(page.replace("{{DATA}}", payload, 1), encoding="utf-8")


def season_file(year: int, current: int) -> str:
    return "charts.html" if year == current else f"season-{year}.html"


def _view_buttons(active, years: list[int]) -> str:
    """The three buttons that choose what the charts page shows: the current season, past seasons (a
    menu) and all years. active is a season or "all"; its button is blue."""
    now, past = years[-1], years[:-1][::-1]
    on = lambda is_on: (" primary", ' aria-current="page"') if is_on else ("", "")
    link = lambda href, text, is_on, extra="": (f'<a class="btn{on(is_on)[0]}" href="{href}#views"{on(is_on)[1]}{extra}>{text}</a>')
    chev = ('<svg class="chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" '
            'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    parts = [link(season_file(now, now), f"{now} season", active == now)]
    if past:
        items = "".join(f'<a href="{season_file(y, now)}#views"{on(y == active)[1]}>{y}</a>' for y in past)
        parts.append(f'<details><summary class="btn{on(active in past)[0]}">{f"{active} season" if active in past else "Past seasons"}{chev}</summary>'
                     f'<div class="menu">{items}</div></details>')
    parts.append(link("charts-all-years.html", "All years", active == "all", ' data-view="all"'))
    return "\n    ".join(parts)


def build_charts_pages(samples, season, sites, site_year, win, pdfs: dict, assets: Assets, out: Path,
                       gi: pd.DataFrame | None = None, gi_downloaded=None, today: pd.Timestamp | None = None) -> list[str]:
    """Write the charts page: charts.html (the current season), season-YYYY.html for each past season, and
    charts-all-years.html. They share templates/charts.html; season_pages.py writes the seasons.
    Returns the file names."""
    have = sites[sites.site_id.isin(season.site_id)]
    years = sorted(int(y) for y in season.year.unique())
    y0, y1 = years[0], years[-1]
    today = today or pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)

    # Per-site PDF list, grouped by waterbody
    parts = []
    listed = sites[sites.site_id.isin(pdfs.keys())].sort_values(["waterbody", "site"])
    for wb, g in listed.groupby("waterbody", sort=True):
        items = "".join(
            f'<li><a href="{pdfs[int(r.site_id)]}" target="_blank" rel="noopener">'
            f'{html.escape(short_name(r.site, wb))}</a></li>' for r in g.itertuples())
        parts.append(f'<details><summary>{html.escape(wb)} <span class="muted">({len(g)} '
                     f'site{"s" if len(g) != 1 else ""})</span></summary><ul>{items}</ul></details>')

    window = ""
    if win is not None and len(win):
        window = f"{win.window_start.iloc[0]:%b %-d} – {win.window_end.iloc[0]:%b %-d, %Y}"
    facts = {"sites": len(have), "samples": f"{len(season):,}", "first": y0, "last": y1}
    views = {"all": season_pages.View(_fill(_template("charts-all-years.html"), {
        "RECENT_RANGE": f"{y1 - RECENT_SEASONS + 1}–{y1}",
        "RECENT_SEASONS": RECENT_SEASONS,
        "WINDOW": window,
        "LIMIT": SINGLE_SAMPLE_LIMIT,
        "MIN_N": MIN_SAMPLES_FOR_GEOMEAN,
        "TREND_NOTE": "" if TREND_INCLUDES_PARTNER_DATA or not (season.source != CWQT).any() else
                      f" This chart uses only the samples collected for CWQT. The {bronx_river.NAME}'s own samples are left out, "
                      "because its sites have changed over the years, which would move the line for reasons other than water quality.",
        "SITE_LIST": "\n".join(parts),
        "GI_BUILT": f"{int(gi.finished.sum()):,}" if gi is not None and len(gi) else "—",
        "GI_PIPELINE": f"{int((~gi.finished).sum()):,}" if gi is not None and len(gi) else "—",
        "GI_DOWNLOADED": f"{gi_downloaded:%B %-d, %Y}" if gi_downloaded is not None else "the latest download",
    }), PAGES["all"]["description"].format(**facts))}

    # The seasons
    per_year = season.assign(week=season.date.dt.isocalendar().week).groupby("year").week.nunique()
    seasons, live = season_pages.build(SimpleNamespace(
        samples=samples, season=season, sites=sites, site_year=site_year, win=win, pdfs=pdfs, gi=gi, gi_date=gi_downloaded, today=today,
        geomean=geomean, category=category, heading=popup_heading, GOOD_MAX=GOOD_MAX, ADVISORY_MAX=ADVISORY_MAX,
        LIMIT=SINGLE_SAMPLE_LIMIT, MIN_N=MIN_SAMPLES_FOR_GEOMEAN, WET_IN=WET_WEATHER_INCHES, CWQT=CWQT, PARTNER=bronx_river.NAME,
        USUAL_WEEKS=int(per_year.median())), _fill,
        {"live": _template("season-live.html"), "summary": _template("season-summary.html")})
    views.update(seasons)
    print(f"  charts page: {y1} season, " + ("still being sampled (latest results first)" if live else
          f"finished ({season_pages.OFF_SEASON_AFTER_DAYS}+ days without a new sample), so it shows the season's summary"))

    shell, brand, footer, files = _template("charts.html"), _brand(assets), _footer(assets), []
    for key, view in views.items():
        name = "charts-all-years.html" if key == "all" else season_file(key, y1)
        entry = "all" if key == "all" else "charts" if key == y1 else "season"
        named = {**facts, "season": key}
        page = _fill(shell, {
            "HEAD": _head(entry, name, assets, named, view.description), "BRAND": brand, "FOOTER": footer,
            "META_TITLE": html.escape(PAGES[entry]["title"].format(**named)),
            "CHARTS_TITLE": html.escape(CHARTS_TITLE),
            "LAST_SAMPLE": f"{samples.date.max():%b %-d, %Y}",
            "N_SITES": f"{len(have)}", "N_SAMPLES": f"{len(season):,}", "SEASON_RANGE": f"{y0}–{y1}",
            "GOOD_MAX": GOOD_MAX, "ADVISORY_MAX": ADVISORY_MAX,
            "VIEW_BUTTONS": _view_buttons(key, years), "VIEW": view.body})
        _warn_unfilled(page, name)
        (out / name).write_text(page, encoding="utf-8")
        files.append(name)
    return sorted(files)


SOURCES_FILE = "data_sources.csv"   # in data/: the tables on the Data Disclosures & Sources page


def _source_date(v: str) -> str:
    """'2025-12-18', '12/18/2025' and '12/18/25' (Excel rewrites dates that way) -> '12/18/25';
    '2019-07' -> 'July 2019'; '2026' stays as is."""
    v = (v or "").strip()
    day = "%-m/%-d/%y"
    for fmt, out in (("%Y-%m-%d", day), ("%m/%d/%Y", day), ("%m/%d/%y", day), ("%Y-%m", "%B %Y")):
        try:
            return datetime.strptime(v, fmt).strftime(out)
        except ValueError:
            pass
    return v


def _and_list(items: list[str]) -> str:
    """['a'] -> 'a'; ['a', 'b'] -> 'a and b'; ['a', 'b', 'c'] -> 'a, b and c'."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def nj_area_sentence() -> str:
    """The Disclosures sentence naming the New Jersey areas the map's NJ layers cover, built from
    the nj_counties and nj_passaic_municipalities lists in data/layers.json (the same lists that
    filter those layers), so the page stays in step with the map."""
    try:
        lists = json.loads((DATA_DIR / "layers.json").read_text(encoding="utf-8")).get("lists", {})
    except (OSError, ValueError):
        return ""
    counties = sorted(lists.get("nj_counties", []))
    passaic = sorted(lists.get("nj_passaic_municipalities", []))
    parts = []
    if counties:
        parts.append(f"{_and_list(counties)} {'counties' if len(counties) > 1 else 'County'}")
    if passaic:
        parts.append(f"part of Passaic County ({_and_list(passaic)})")
    if not parts:
        return ""
    return ("Data for New Jersey is only shown in the following jurisdictions: "
            + ", and ".join(parts) + ".")


def build_sources_page(samples: pd.DataFrame, assets: Assets, out: Path, rain: rainfall.Result | None = None):
    """Write data-sources.html from templates/data-sources.html and data/data_sources.csv.
    Source names (and note rows) can include [link text](address) links. In the CSV, "[from script]" is filled in here: Last Updated = the latest CWQT sample date,
    Retrieved = the day of this run (the sheet is downloaded fresh each time). "[from rainfall file]"
    is the latest sampling date with PRISM rainfall and the day PRISM was last read.
    "[from Bronx River file]" is the Bronx River Alliance's latest sample and the day its results last
    changed."""
    now = pd.Timestamp.now(tz="America/New_York")
    auto = {"last_updated": f"{samples[samples.source == CWQT].date.max():%Y-%m-%d}", "retrieved": f"{now:%Y-%m-%d}"}
    theirs = samples[samples.source == bronx_river.NAME]
    auto_river = ({"last_updated": f"{theirs.date.max():%Y-%m-%d}", "retrieved": bronx_river.last_download()}
                  if len(theirs) else {})
    auto_rain, rain_accessed = {}, now
    if rain is not None and len(rain.store):
        rain_accessed = rain.store.retrieved.max()
        auto_rain = {"last_updated": f"{rain.store.sample_date.max():%Y-%m-%d}",
                     "retrieved": f"{rain_accessed:%Y-%m-%d}"}
    path = DATA_DIR / SOURCES_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig"))) if path.exists() else []
    if not rows:
        print(f"  note: {path} is missing or empty; the Data Sources list will be empty")
    cols = [("layer", "Data Portal Layer"), ("source_name", "Original Source Name"),
            ("publisher", "Source Publisher"), ("link", "Source Link"),
            ("last_updated", "Last Updated"), ("retrieved", "Retrieved")]
    e = html.escape
    parts, section = [], None
    for r in rows:
        r = {k: (v or "").strip() for k, v in r.items() if k}
        if r.get("section") != section:
            if section is not None:
                parts.append("</tbody></table>")
            section = r.get("section")
            anchor = re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")   # e.g. data-sources.html#flooding
            parts.append(f"<h4 id=\"{e(anchor)}\">{e(section)}</h4><table class=\"sources\"><thead><tr>"
                         + "".join(f"<th>{e(lab)}</th>" for _, lab in cols) + "</tr></thead><tbody>")
        if not any(r.get(k) for k in ("layer", "publisher", "link", "last_updated", "retrieved")):
            parts.append(f'<tr class="note"><td colspan="{len(cols)}">{_md_inline(r.get("source_name", ""))}</td></tr>')
            continue
        cells = []
        for k, lab in cols:
            v = r.get(k, "")
            if v == "[from script]":
                v = auto.get(k, "")
            elif v == "[from rainfall file]":
                v = auto_rain.get(k, "")
            elif v == "[from Bronx River file]":
                v = auto_river.get(k, "")
            if k == "link":
                url = v
                cell = (f'<a href="{e(url)}" target="_blank" rel="noopener">Link</a>'
                        if url.startswith("http") else "—")
            elif k == "source_name":    # may hold [link text](address), e.g. a link to the citations
                cell = _md_inline(v) or "—"
            else:
                cell = e(_source_date(v) if k in ("last_updated", "retrieved") else v) or "—"
            cls = ' class="layer"' if k == "layer" else ' class="date"' if k in ("last_updated", "retrieved") else ""
            cells.append(f'<td{cls} data-label="{e(lab)}">{cell}</td>')
        parts.append("<tr>" + "".join(cells) + "</tr>")
    if section is not None:
        parts.append("</tbody></table>")
    page = _fill(_template("data-sources.html"), {
        "HEAD": _head("sources", "data-sources.html", assets, {}), "BRAND": _brand(assets), "FOOTER": _footer(assets),
        "SOURCES": "\n    ".join(parts),
        "NJ_AREA": html.escape(nj_area_sentence()),
        "RAIN_ACCESSED": f"{rain_accessed:%B %-d, %Y}",
        "VISIT_COUNTS": ("<p>This site counts visits with GoatCounter, which doesn't use cookies or identify "
                         "visitors.</p>" if os.environ.get("GOATCOUNTER_CODE", "").strip() else ""),
    })
    _warn_unfilled(page, "data-sources.html")
    out.write_text(page, encoding="utf-8")


# =============================================================================
# MAIN
# =============================================================================

def download_sheet(sheet_id: str, dest: Path) -> Path:
    """Download the Google Sheet as .xlsx (formulas' last calculated values included).
    """
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    headers = {"User-Agent": "cwqt-visualize"}
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if key:
        from google.auth.transport.requests import Request as GRequest
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            json.loads(key), scopes=["https://www.googleapis.com/auth/drive.readonly"])
        creds.refresh(GRequest())
        headers["Authorization"] = f"Bearer {creds.token}"
    try:
        with urlopen(Request(url, headers=headers), timeout=120) as r:
            body = r.read()
    except (HTTPError, URLError) as e:
        sys.exit(f"Could not download the Google Sheet ({e}). Check the sheet ID and sharing.")
    if not body.startswith(b"PK"):  # .xlsx files are zip archives; anything else is a login page
        sys.exit("Google returned a web page instead of a spreadsheet. The sheet is probably not "
                 "shared with link viewers or with the service account.")
    dest.write_bytes(body)
    print(f"Downloaded sheet ({len(body) / 1e6:.1f} MB) to {dest}")
    return dest


def write_qa(qa: list[QAIssue], checks: list[str], out: Path):
    lines = ["CWQT data quality report", "=" * 24, ""]
    lines += ["Cross-check against the workbook's own GeoMean tabs:"] + [f"  {c}" for c in checks] + [""]
    for cat in dict.fromkeys(q.category for q in qa):
        lines.append(cat)
        lines.append("-" * len(cat))
        lines += [f"  - {q.detail}" for q in qa if q.category == cat]
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")


def _r(df: pd.DataFrame) -> pd.DataFrame:
    """Round numeric columns for CSV output; format dates as YYYY-MM-DD."""
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            df[c] = df[c].dt.strftime("%Y-%m-%d")
        elif pd.api.types.is_float_dtype(df[c]):
            df[c] = df[c].round(2)
    return df


def main(argv=None):
    ap = argparse.ArgumentParser(description="Maps and charts from the CWQT master data sheet.")
    ap.add_argument("xlsx", type=Path, nargs="?",
                    help="CWQT master data workbook (.xlsx). Leave out to download the master Google Sheet.")
    ap.add_argument("--sheet-id", default=CWQT_SHEET_ID,
                    help="Google Sheet ID to download (the long code in the sheet's URL); default: the CWQT master sheet")
    ap.add_argument("--out", type=Path, default=Path("cwqt_outputs"), help="output folder")
    ap.add_argument("--window-end", type=str, default=None,
                    help="last day of the 30-day window (YYYY-MM-DD); default = latest sample date")
    ap.add_argument("--average-splits", action="store_true",
                    help="average lab/field splits and duplicates recorded in Notes with the main "
                         "result, as the sheet's FAQ says (default: AVERAGE_SPLITS in CONFIGURATION, "
                         "currently off, so only the main result is used)")
    ap.add_argument("--ignore-splits", action="store_true",
                    help="use only the main result, even if AVERAGE_SPLITS is True")
    ap.add_argument("--site-pngs", action="store_true",
                    help="also save each site's three charts as PNGs (in addition to the PDF)")
    ap.add_argument("--no-rain-update", action="store_true",
                    help="don't download rainfall; use only what's stored in data/rainfall/ (and the "
                         "sheet's Central Park columns for anything missing)")
    ap.add_argument("--no-map", action="store_true", help="skip the web pages (map and charts page)")
    ap.add_argument("--as-of", type=pd.Timestamp, default=None, metavar="YYYY-MM-DD",
                    help="build the portal as it would have looked on this day, leaving out later samples (e.g. a date in "
                         "July, to see the charts page's in-season layout)")
    args = ap.parse_args(argv)

    out = args.out
    tables = out / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    _style()
    if args.xlsx is None:
        args.xlsx = download_sheet(args.sheet_id, out / "CWQT_Master_Data_Sheet.xlsx")

    print(f"Reading {args.xlsx} …")
    qa: list[QAIssue] = []
    sites = load_sites(args.xlsx, qa)
    average = (AVERAGE_SPLITS or args.average_splits) and not args.ignore_splits
    samples = load_samples(args.xlsx, sites, qa, average_splits=average)
    print(f"  {len(samples):,} samples at {samples.site_id.nunique()} sites, "
          f"{samples.date.min():%b %Y} – {samples.date.max():%b %Y}")
    n_split = int((samples.split_mpn.notna()).sum())
    print(f"  {n_split} samples have a lab/field split or duplicate in Notes"
          + ("; averaged with the main result" if average
             else "; not averaged (only the main result is used)"))
    checks = verify_against_workbook(args.xlsx, samples)
    for c in checks:
        print("  " + c)

    # The program's own latest sample. The 30-day window ends here, because the Alliance keeps sampling
    # its few sites into the fall, which would leave every other site with only a sample or two.
    if args.as_of is not None:
        samples = samples[samples.date <= args.as_of].copy()
    program_end = samples.date.max()
    samples, sites = add_partner_results(samples, sites, qa, tables)
    if args.as_of is not None:
        samples = samples[samples.date <= args.as_of].copy()
    if samples.date.max().year > program_end.year:      # the Alliance started the year's sampling first
        program_end = samples.date.max()
    samples, rain = add_rainfall(samples, sites, qa, download=not args.no_rain_update)

    global _footer_note, _rain_credit
    if len(rain.store):          # the wording PRISM's terms of use ask for
        _rain_credit = ("Rainfall: PRISM Group, Oregon State University, prism.oregonstate.edu, "
                        f"accessed {rain.store.retrieved.max():%b %-d, %Y}")
    season = samples[samples.in_season]          # regular-season samples only
    _footer_note = f"Data through {season.date.max():%b %-d, %Y}"
    print(f"  {len(season):,} regular-season samples ({SEASON_START[0]}/{SEASON_START[1]}–"
          f"{SEASON_END[0]}/{SEASON_END[1]}) used for seasonal statistics")
    site_all = site_stats(season)
    site_year = site_stats(season, by_year=True)
    end = pd.Timestamp(args.window_end) if args.window_end else program_end
    win = rolling_window_stats(samples, end, 30)

    meta = sites[["site_id", "site", "waterbody", "borough", "dec_class", "nj_class", "lat", "lon"]]
    _r(meta.merge(site_all, on="site_id")).to_csv(tables / "site_summary_all_seasons.csv", index=False)
    _r(meta.merge(site_year, on="site_id")).to_csv(tables / "site_summary_by_season.csv", index=False)
    _r(meta.merge(win, on="site_id")).to_csv(tables / "latest_30_day_window.csv", index=False)
    _r(samples[["site_id", "site", "date", "mpn", "rain_in", "wet", "days_since_rain", "rain_source",
                "rain_central_park_in", "source"]]).to_csv(tables / "rainfall_by_sample.csv", index=False)

    trend = season if TREND_INCLUDES_PARTNER_DATA else season[season.source == CWQT]
    trend_year = site_stats(trend, by_year=True)
    steps = [
        ("1_program_trend.png", lambda p: chart_program_trend(trend, trend_year, p, tables)),
        ("2_waterbody_comparison.png", lambda p: chart_waterbodies(season, p, tables)),
        ("3_rainfall_effect.png", lambda p: chart_rainfall(season, p, tables)),
        ("4_rain_recovery.png", lambda p: chart_rain_recovery(season, p, tables)),
        ("5_green_infrastructure.png", lambda p: chart_green_infrastructure(gi, gi_downloaded, p, tables)),
        ("6_latest_30_days_by_waterbody.png", lambda p: chart_latest_window(samples, win, p, tables)),
        ("7_site_by_season_heatmap.png", lambda p: chart_site_heatmap(site_year, sites, p, tables)),
    ]
    gi, gi_downloaded = load_gi()
    for name, fn in steps:
        if name.startswith("5_green") and gi.empty:
            print(f"  note: no green infrastructure files found in data/; skipped {name}")
            continue
        fn(out / name)
        print(f"  wrote {out / name}")

    png_dir = None
    if args.site_pngs:
        png_dir = out / "site_pngs"
        png_dir.mkdir(exist_ok=True)
    pdfs = site_timeseries_pdf(samples, sites, out / "site_timeseries.pdf", png_dir)
    print(f"  wrote {out / 'site_timeseries.pdf'} and {len(pdfs)} single-site PDFs in {out / 'sites'}")

    if not args.no_map:
        assets = copy_web_assets(out)
        write_manifest(assets, out)
        extra = build_data_layers(out)
        build_map(samples, season, sites, site_all, site_year, win, pdfs, assets, out / "index.html", extra)
        print(f"  wrote {out / 'index.html'} (map, {(out / 'index.html').stat().st_size / 1e3:,.0f} KB)")
        charts = build_charts_pages(samples, season, sites, site_year, win, pdfs, assets, out, gi,
                                    gi_downloaded if args.as_of is None or gi_downloaded is None else min(gi_downloaded, args.as_of), args.as_of)
        print(f"  wrote {len(charts)} charts pages: {', '.join(charts)}")
        build_sources_page(samples, assets, out / "data-sources.html", rain)
        print(f"  wrote {out / 'data-sources.html'}")
        write_sitemap(["index.html", *charts, "data-sources.html"], samples.date.max(), out)

    # Small machine-readable summary (used by the automatic update to detect new data)
    (out / "status.json").write_text(json.dumps({
        "data_through": f"{samples.date.max():%Y-%m-%d}",
        "samples": int(len(samples)),
        "sites": int(samples.site_id.nunique()),
    }, indent=2) + "\n", encoding="utf-8")

    write_qa(qa, checks, out / "data_quality_report.txt")
    print(f"  wrote {out / 'data_quality_report.txt'} ({len(qa)} items)")
    print("Done.")


if __name__ == "__main__":
    main()
