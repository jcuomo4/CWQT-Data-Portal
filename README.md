# CWQT Data Portal

The **Community Water Quality Testing Data Portal**: an interactive map and charts of Enterococcus
results from the CWQT program, based on the CWQT master Google Sheet, plus the Bronx River Alliance's
own results.

**Data Portal:** <https://SWIMCoalition.github.io/CWQT-Data/>

<a href="https://swimcoalition.github.io/CWQT-Data/"><img src="templates/assets/map_preview_image.jpg" width="640" alt="The map of sampling sites, colored by water quality"></a>

**More about CWQT:** <https://www.swimmablenyc.org/cwqt>

Results entered in the master sheet automatically appear on the map the next morning.

## Contents

- [What's in this repository](#whats-in-this-repository)
- [How the numbers are calculated](#how-the-numbers-are-calculated)
  - [Rainfall](#rainfall)
  - [Bronx River Alliance results](#bronx-river-alliance-results)
  - [What the script expects in the sheet](#what-the-script-expects-in-the-sheet)
- [The daily update](#the-daily-update)
  - [If a run fails](#if-a-run-fails)
  - [If a refresh fails](#if-a-refresh-fails)
  - [If the Bronx River Alliance update fails](#if-the-bronx-river-alliance-update-fails)
  - [If the rainfall update fails](#if-the-rainfall-update-fails)
- [Changing the look of the portal](#changing-the-look-of-the-portal)
  - [The Results & Trends page](#the-results--trends-page)
  - [Logos, icons and the link preview](#logos-icons-and-the-link-preview)
  - [Current design](#current-design)
- [Map layers](#map-layers)
  - [New Jersey and New York State layers](#new-jersey-and-new-york-state-layers)
  - [Flooding](#flooding)
  - [Close-together sites and labs](#close-together-sites-and-labs)
  - [Green infrastructure](#green-infrastructure)
  - [The data folder](#the-data-folder)
- [Search engines and visit counts](#search-engines-and-visit-counts)
- [Running it on your own computer](#running-it-on-your-own-computer)
- [Known data issues to fix in the sheet](#known-data-issues-to-fix-in-the-sheet)

---

## What's in this repository

| File | Purpose |
|---|---|
| `cwqt_visualize.py` | Reads the workbook, calculates the statistics and writes every output. All thresholds and definitions are in its **CONFIGURATION** section near the top. |
| `season_pages.py` | Used by `cwqt_visualize.py` to write the Results & Trends page's season views: the current season, and one page for each past season (see [The Results & Trends page](#the-results--trends-page)). |
| `topic_pages.py` | Used by `cwqt_visualize.py` to write the same page's All years view: the topics and their charts. |
| `waterbody_kinds.py` | The types of waterbody that the All years view compares (open coast, major rivers, tidal creeks, lakes…), which waterbodies and sites are in each, and the sentence that explains each one. |
| `bronx_river.py` | Run by the daily job before the build: compares the Bronx River Alliance's Google Sheet with the copy in `data/bronx_river_alliance/`, saves anything new or changed, and sends an alert listing it (see [Bronx River Alliance results](#bronx-river-alliance-results)). |
| `templates/` | The web pages' design: `map.html` (map page), `charts.html` with `season-live.html`, `season-summary.html` and `charts-all-years.html`, which it's filled from (Results & Trends page), `data-sources.html` (Data Sources & Disclosures page), the parts every page shares (`_brand.html`, `_footer.html`, `_head.html`), the styles (`cwqt.css`, and `charts.css` for the Results & Trends page) and `cwqt.js` (the ribbon, chart tooltips and season buttons). The page itself is published as `results.html`; its template kept the name `charts.html`. Edit these to change how the portal looks; see [Changing the look](#changing-the-look-of-the-portal). |
| `templates/assets/` | Images and fonts: `swim-logo.png` (page tops and chart footers), `swim-emblem.png` (browser-tab icon, page bottoms), the CWQT logo or emblem, the map picture for link previews (see [Logos, icons and the link preview](#logos-icons-and-the-link-preview)) and `fonts/` (Poppins, used in the charts; free under the SIL Open Font License, see `OFL-LICENSE.txt`). |
| `data/` | Extra map layers, one folder per kind (see [The data folder](#the-data-folder)), plus `layers.json`, which says how each layer is shown, and `data_sources.csv`, the source list on the Data Sources & Disclosures page. See [Map layers](#map-layers). |
| `tools/fetch_flood_layers.py` | Downloads the flood map layers into `data/flooding/` (see [Flooding](#flooding)). |
| `refresh_data.py` | Run by the daily job before the build: downloads a new copy of the Rutgers and NYC DEP green infrastructure data into `data/green_infrastructure/` when the publisher has updated it, moves the earlier copy into `data/green_infrastructure/Old/`, and sends an alert listing what changed (see [The daily update](#the-daily-update)). `data/refresh_state.json` records which version is in the repository. |
| `rainfall.py` | Downloads PRISM rainfall for each site and sampling day, and stores it in `data/rainfall/`. `cwqt_visualize.py` runs it by itself (see [Rainfall](#rainfall)). |
| `requirements.txt` | Python packages the script needs. |
| `.github/workflows/update-map.yml` | The daily job: refresh the green infrastructure data → check for new Bronx River Alliance results → download the sheet → get any missing rainfall → run the script → publish the site. |
| `status.json` | Written by the daily job: latest sample date, sample count and site count. A new commit means new data arrived. |
| `.gitignore` | Keeps the workbook and generated files out of the repository. |

## How the numbers are calculated

Each run, the script recalculates the **30 Day GeoMean Primary Contact** tab and prints whether 
every site matches.

- **Censored results:** `<10` counts as 10, `>24196` as 24196 and `>6000` as 6000.
- **Geometric mean** = exp(mean(ln(MPN))).
- **Categories** (NYC DOH primary contact scale):
  - Good: geomean ≤ 35
  - Advisory: 35–104
  - Poor: > 104
- **Single-sample limit** for "% of samples over": 104.
- **Fewer than 5 samples:** a geomean from fewer than 5 samples is shown with a hollow, dashed
  droplet, because standards require at least 5.
- **NYS DEC criteria** shown in map popups:
  - Class I: geomean 72, threshold 266
  - Classes SB and SA: geomean 35, threshold 130
- **NJ DEP criteria** (Surface Water Quality Standards, N.J.A.C. 7:9B) shown in map popups for
  sites with an `NJ SWQS Classification`. These sites show only their NJ DEP class, even if the
  NYS DEC column is also filled in (e.g. the Hoboken and Weehawken Hudson River sites).
  - Classes SE1, SC and FW2-NT/SE1: geomean 30, threshold 110 (90-day period)
  - Other classes (SE2, SE3, FW2-NT, …) have no NJ enterococci criterion, so, like NYS DEC classes
    without criteria, the popup just names the class.
  - The criteria are `NJ_CRITERIA` in the CONFIGURATION section.
- **Regular season** = May 1 – Oct 5. Seasonal statistics use only these samples. Winter and
  post-season samples appear in the "Latest 30 days" layer but not in seasonal geomeans.
- **Wet weather** = at least 0.25" of rain at the site in the 72 hours ending at 8am on the sampling
  day, from PRISM (since December 2026; before that, Central Park's calendar-day totals). See
  [Rainfall](#rainfall).
- **Lab/field splits and duplicates** recorded in Notes are **not** averaged in: the portal uses only
  the main (primary) result, like the GeoMean tabs (since December 2026). Averaging is still built in
  and can be switched back on: set `AVERAGE_SPLITS = True` in the CONFIGURATION section (or run with
  `--average-splits`). It then averages a split with the main result, as the sheet's FAQ says
  ("Average the values"), e.g. a result of 20 with "Lab Split = 40" counts as 30. The script reads the
  many ways splits are written ("<10 (lab split)", "Lab Split: 75", "183 (1:10 PM Field Split)",
  "41 (lab duplicate)", …), and each run prints how many samples have one.

### Rainfall
Each sample uses the rain that fell **at its own site**, from [PRISM](https://prism.oregonstate.edu)
(PRISM Group, Oregon State University), which estimates daily rainfall on an ~800 m grid from rain
gauges and radar. `rainfall.py` downloads it and keeps it in
`data/rainfall/prism_rainfall_by_sample.csv`, with one row per site and sampling date back to October
2011.

- **A PRISM day is the 24 hours ending at 8am** (12:00 UTC, so 7am in winter). `rain_day_0` is the rain
  from 8am the day before to 8am on the sampling day, `rain_day_1` the 24 hours before that, and so on
  to `rain_day_6`. The 72-hour total is the first three added together.
- **Why 8am.** Samples are taken at about 9:40am on average. The calendar-day totals used before counted
  about 14 hours of rain that fell after the sample. Checked against hourly rain at Central Park on 290
  sampling dates since 2013, they got the wet or dry label wrong for 16% of samples, while totals ending
  at 8am got 1% wrong.
- **"Recovery after rain"** goes by the last of the seven days with at least 0.25" of rain. Days 5 and up are shown
  together (`RECOVERY_DAYS`), because some types of waterbody have only a few dozen samples on each of them.
- **New samples.** PRISM publishes a day's rain about two days later. Until then, a new sample uses the
  sheet's Central Park columns (calendar days), or shows as having no rainfall if they're blank. The
  next daily run after PRISM publishes replaces it.
- **Revisions.** PRISM revises each day for up to six months. Each sample's rain is downloaded again
  9, 62 and 367 days after the sampling date, just after the service below reloads PRISM's revised
  values, and then left alone.
- **If a site's coordinates change** in the sheet, its rain is downloaded again for the new location. New
  sites need nothing extra.
- **Where it's read from.** The Iowa Environmental Mesonet (Iowa State University) serves PRISM one point
  at a time, free and with no key: <https://mesonet.agron.iastate.edu/json/prism.py?help>. PRISM's own
  download service only sends files of the whole country.
- **Terms.** PRISM data may be freely reproduced and distributed if the PRISM Group, its web address and
  the date of access are clearly stated. That's the line under the rainfall charts (and in the footers of their
  images and the site PDFs), and the Rainfall entries on the Data Sources & Disclosures page. Keep them.
- **For reference,** `tables/rainfall_by_sample.csv` (in the output folder, not published) lists every
  sample's rainfall, its source, and the Central Park total from the sheet.
- The definition (`RAIN_DAYS`, `WET_WEATHER_INCHES`) is in the CONFIGURATION section of
  `cwqt_visualize.py`; the download settings are at the top of `rainfall.py`.

### Bronx River Alliance results
Since December 2026 the portal also uses the Bronx River Alliance's own Enterococcus results, which go
back to 2014. The Alliance keeps them in a Google Sheet and adds to it during the season. `bronx_river.py`
checks it every day and keeps a copy in `data/bronx_river_alliance/results.csv`. The portal is always
built from that copy, so it's also the backup: Git keeps every earlier version, and `CHANGE_LOG.md` in
the same folder lists each update.

- **Sites.** `sites.csv` says which site each of the Alliance's codes is. Of its 18 sites, 11 are CWQT
  sites (IDs 33, 34, 85, 107 and 145–151). The other 7, in Westchester, are the Alliance's alone and were
  last sampled in 2022. They have IDs 901–907, used only in this portal, and their popups say "Data from
  the Bronx River Alliance".
- **Where both have a result** for the same site and day, the master sheet's is used.
  `tables/bronx_river_alliance_overlaps.csv` (in the output folder, not published) lists all of them and
  whether they agree.
- **Everything else is added** to the map, the charts and each site's PDF. The Data Sources
  & Disclosures page and the popups of the Alliance's own sites name it; the charts don't. The "latest
  30 days" end on the last CWQT sampling day, so the Alliance's few October samples don't push everyone
  else's results out of the window.
- **Zeros.** The Alliance writes 0 when no bacteria were found. It counts as `<10`, like the master
  sheet's results.
- **Mistakes in the sheet** are corrected in `fixes.csv`, never in `results.csv`. A correction applies only
  while the sheet still has the mistake. Once the sheet is corrected, `data_quality_report.txt` says that
  the row can be deleted.
- **To add a site,** add a row to `sites.csv`. For a CWQT site, only `site_code` and `site_id` are needed.
  For any other, use the next free ID from 908 and fill in `site`, `waterbody`, `borough`, `lat` and `lon`.
  An alert says when the sheet has a site that isn't listed.
- The sheet's "MS4 Outfalls" tab (one-time samples from outfall pipes) isn't used.

### What the script expects in the sheet
Columns are found **by their header names**, so moving or inserting columns is fine.
- **Required.** Renaming any of these stops the daily run:
  - Data tab: `Site`, `Full Date` and
    `Most Probable Number (MPN) of Enterococcus colonies per 100 ml`.
  - Information tab: a header row containing `Table of Contents - Site (Listed Alphabetically)`
    followed by `Site ID`, plus `Currently Testing`, `Waterbody`, `Borough/State`,
    `Neighborhood/Town`, `Latitude`, `Longitude` and `NYS DEC Water Body Classification`.
- **Used if present.** Renaming one of these quietly turns off the feature that depends on it:
  - `Site ID` (otherwise sites are matched by name);
  - `Notes` (lab splits and QC notes);
  - `NJ SWQS Classification` (NJ DEP class in popups, e.g. `SE1`, `SE2`, `FW2-NT/SE1`);
  - the seven precipitation columns, `Day of Collection Precipitation (Thursday)`,
    `Previous Day Precipitation (Wednesday)`, `Previous Tuesday Precipitation`, … (Central Park; the
    backup until PRISM has a new sample's rainfall, and kept for reference). "Trace" counts as 0, and
    "0.45 (3.2 snow)" as 0.45.

New sites only need a row on the Information tab (with coordinates, which also give them their
rainfall) and a matching Site ID in Data.

---

## The daily update

`.github/workflows/update-map.yml` runs every day just after midnight New York time on
Ubuntu 24.04. However, GitHub starts scheduled runs late when it's busy, and for this repository 
that has meant 5–20 hours late (most runs started in the afternoon or evening instead of the scheduled time):

1. **Green infrastructure.** Runs `python refresh_data.py`, which checks whether two publishers that update often have changed
   their green infrastructure data since the copy in `data/`: Rutgers' Green Infrastructure Project
   Database (the service's last-edit date) and NYC DEP's four green infrastructure datasets on NYC Open
   Data (each dataset's "data updated" date). If one has, it downloads the new copy, checks it (the
   feature count matches what the publisher reports, the expected fields are there, and it isn't less
   than half the size of the old copy), moves the old copy into `data/green_infrastructure/Old/` (Rutgers'
   as `rutgers_nj_gi_YYYYMMDD.geojson`, dated by Rutgers' last edit; DEP's whole dated folder), puts the
   new one in its place and updates that source's Last Updated and Retrieved dates in
   `data/data_sources.csv`. It also compares the new copy with the old one (new, removed and changed
   records, matched by OBJECTID for Rutgers and `asset_id` for DEP) and adds the comparison to the top of
   `data/green_infrastructure/Old/CHANGE_LOG.md`. The map never uses anything in a folder named `Old`. If not,
   or if anything goes wrong (site down, a download that fails the checks), the existing copy is used and
   the run continues; the reason is printed in this step's log. `python refresh_data.py --check` only
   reports what would be downloaded; `--force` downloads both even if unchanged.
2. **Bronx River Alliance.** Runs `python bronx_river.py`, which downloads the Alliance's sheet, compares it
   with `data/bronx_river_alliance/results.csv` and saves anything new, changed or removed. If the sheet
   can't be read, or suddenly has far fewer results, the stored copy is kept.
3. Downloads the master sheet as .xlsx.
4. Runs `python cwqt_visualize.py --out build`. This first downloads rainfall for any samples that
   don't have it yet or are due for PRISM's revisions (see [Rainfall](#rainfall)); most days there's
   nothing to download. If that fails, the run continues with what's stored.
5. Copies the public files to `site/` and deploys them to GitHub Pages. If GitHub can't find the
   uploaded site right away ("No artifacts named github-pages were found"), it waits 90 seconds and
   tries once more.
6. Commits `status.json` if the data changed, together with any green infrastructure files step 1
   downloaded (and `data/refresh_state.json` and `data/data_sources.csv`), so the repository always has
   the latest copy; the commit message then ends with "refreshed …". New Bronx River Alliance results
   ("Bronx River Alliance results updated") and new rainfall ("rainfall updated") are committed the same
   way. If 45 days pass with no commit (e.g. off-season), it makes an empty "keep-alive" commit instead,
   because GitHub pauses scheduled jobs in repositories with no commits for 60 days.
7. **Alerts.** Opens a GitHub issue, which GitHub emails, when there's something to know:

   | Issue | When |
   |---|---|
   | "Bronx River Alliance data: 9 new results, 2 changed (…)" | The Alliance's sheet has new results, or earlier ones changed or are gone. It lists each one, and any that differ from the master sheet. |
   | "Bronx River Alliance data problem" | The Alliance's sheet couldn't be used. |
   | "New green infrastructure data: …" | Step 1 downloaded something. It says what changed and gives the map's new totals. |
   | "Green infrastructure refresh problem" | Step 1 had a problem. |
   | "Rainfall update problem" | Samples still have no PRISM rainfall 10 days after they were taken. |

   Only one of each "problem" issue is open at a time, so a lasting problem doesn't send one a day. GitHub
   emails new issues to:
   - everyone **watching** the repository: on the repository's page, **Watch** → *All Activity*, or
     *Custom* → *Issues*. GitHub turns watching on for whoever created the repository.
   - anyone named in the repository *variable* `CWQT_ALERT_ASSIGNEES` (Settings → Secrets and variables
     → Actions → Variables): GitHub usernames separated by commas, e.g. `your-username,a-colleague`. They're
     assigned the issue, which emails them even if they don't watch the repository. They need access to
     the repository.

   The emails come from notifications@github.com, so they need email turned on in GitHub (your picture
   → Settings → Notifications → "Watching" and "Participating" → Email), and Issues turned on for the
   repository (Settings → General → Features → Issues). Close each issue once it's read.

**The two Google Sheets** are public (view only), and their IDs (the long code in a sheet's address) are in
the scripts: `CWQT_SHEET_ID` in the CONFIGURATION section of `cwqt_visualize.py`, and `SHEET_ID` near the top
of `bronx_river.py`. If a sheet moves, change its ID there, and its link in `data/data_sources.csv`.

**Update now:** Actions → *Update CWQT map* → **Run workflow**.

### If a run fails
GitHub emails one person about failed scheduled runs: whoever created the workflow or last changed
its `cron` line.

Open the failed run → `update` job to see the error, then check:

| Message | Likely cause / fix |
|---|---|
| "Could not download the Google Sheet" / "Google returned a web page" | The sheet is no longer shared so that anyone with the link can view it, or it moved (see `CWQT_SHEET_ID` above). |
| "Data tab is missing expected column(s)" / "Could not find a header row" | A column or tab in the sheet was renamed. Rename it back, or update the names in the CONFIGURATION section. |
| Fails in "deploy" with "No artifacts named github-pages were found" | A temporary GitHub problem: the upload worked, but GitHub couldn't find it yet. The workflow retries once after 90 seconds; if both tries fail, the next run usually works (or press **Run workflow**). |
| Fails in "deploy" with another message | Settings → Pages → Source must be **GitHub Actions**. |
| No runs at all for weeks | The schedule was paused. Open Actions → *Update CWQT map* → **Enable workflow**. |

### If a refresh fails
A refresh problem never stops the map: it keeps the copy in `data/`. The "Green infrastructure refresh
problem" issue (and the refresh step's log) says which source and why:

| Message | Likely cause / fix |
|---|---|
| ConnectionError, Timeout, HTTPError 5xx | The publisher's site was briefly down. Usually fixes itself on the next run; close the issue. |
| HTTPError 404 / "doesn't say when it was last edited" | The publisher moved or replaced the dataset. Find its new address (Rutgers: the ArcGIS item in the Rutgers row of `data/data_sources.csv`; DEP: the "Green Infrastructure" map on NYC Open Data) and update `RUTGERS["layer"]` or `NYC_GI["datasets"]` at the top of `refresh_data.py`. |
| "missing expected field(s)" | The publisher renamed columns. Update the field names in `data/layers.json` (and `required_fields` in `refresh_data.py`). |
| "far fewer than the … in the current copy" / "but the publisher reports" | A half-finished update at the publisher's end; it usually fixes itself. If the smaller layer is right, run `python refresh_data.py --force` on your computer and commit the result. |

To undo an update, move the copy from `Old/` back (renaming it to the current name) and set the
source's date in `data/refresh_state.json` back to that copy's date.

### If the Bronx River Alliance update fails
This never stops the map: it keeps the results in `data/bronx_river_alliance/`. The "Bronx River Alliance
data problem" issue (and the log of the "Check for new Bronx River Alliance results" step) says why:

| Message | Likely cause / fix |
|---|---|
| "couldn't be downloaded (HTTP 5xx)" or "(URLError)" | Google was briefly unavailable. Usually fixes itself on the next run; close the issue. |
| "couldn't be downloaded (HTTP 401, 403 or 404)" / "Google returned a sign-in page" | The sheet is no longer shared so that anyone with the link can view it, or it was moved or deleted. Ask the Alliance to share it again. If the sheet has a new address, update `SHEET_ID` in `bronx_river.py`. |
| "has no "All Sites Data" tab" / "no row of site codes" / "head more than one column" | The sheet's layout changed. Tab names are at the top of `bronx_river.py`; sites are found by their codes (`BR-…`), so moving or adding columns is fine. |
| "of the … stored results are no longer in the sheet" | More than 5% of the results disappeared at once, which is more likely an accident than a correction. If the Alliance meant to remove them, download the sheet as Excel, run `python bronx_river.py --xlsx FILE.xlsx --force` on your computer and commit `data/bronx_river_alliance/`. |

To go back to an earlier copy, restore `results.csv` from its History on GitHub. The next run compares the
sheet with that copy again.

### If the rainfall update fails
This never stops the map either: stored rainfall is kept, and new samples use the sheet's Central Park
columns until it works again. The reason is in the log of the "Download the sheet and build…" step (a line
starting "WARNING rainfall") and, after 10 days, in a "Rainfall update problem" issue:

| Message | Likely cause / fix |
|---|---|
| URLError, TimeoutError, HTTPError 429 or 5xx, "gave up after 3 failed requests" | The service was down or busy. Usually fixes itself on the next run. |
| HTTPError 404 / "isn't in the expected form" | The service moved or changed. Check <https://mesonet.agron.iastate.edu/json/prism.py?help> and update `SERVICE` or `fetch()` in `rainfall.py`. If it's gone for good, NOAA's Regional Climate Centers also serve PRISM by point, on a coarser 4 km grid (`https://data.rcc-acis.org/GridData`, grid 21). |
| "asked for grid cell … but got …" | The service answered for a neighboring grid cell; that answer isn't used. Fixes itself on the next run. |
| "couldn't be read" | The CSV in `data/rainfall/` was damaged. The run downloads it all again (about 10–15 minutes), or restore it from the file's History on GitHub. |

To download everything again (e.g. after PRISM releases a new version), run
`python rainfall.py CWQT_Master_Data_Sheet.xlsx --force` on your computer and commit the CSV. `--check`
only reports what would be downloaded.

The "Check that the rainfall service answers" step of each daily run (`python rainfall.py --test`) asks for
one stored value and compares it, so a problem shows up even in winter, when no rainfall is due. A failure
there doesn't stop anything; look into it if it lasts more than a few days.

GitHub occasionally retires old versions of the actions used in the workflow (`actions/checkout`,
`setup-python`, …). Warnings about this appear as "annotations" on a run. Updating the version
numbers in the `uses:` lines fixes them.

---

## Changing the look of the portal

The design lives in `templates/` and is separate from the calculations. Edit those files on GitHub
(pencil icon → commit), then run the workflow (or wait for the next morning) to publish.

| To change… | Edit |
|---|---|
| Colors, fonts, button style, banner height | the **SWIM BRAND** block at the top of `templates/cwqt.css` |
| Button labels, popup wording, legend text on the map | `templates/map.html` |
| The logos and their links at the top of every page | `templates/_brand.html` |
| The bottom of the results and sources pages (back-to-map and feedback buttons, logos, the wave, social links) | `templates/_footer.html` |
| How soon the ribbon on the results and sources pages hides and returns while scrolling | `KEEP`, `DOWN` and `UP` (pixels) at the top of `templates/cwqt.js` |
| Page titles and descriptions in search results and link previews | `PAGES` in the CONFIGURATION section of `cwqt_visualize.py` |
| How popup titles are written ("Rutgers Boathouse, Raritan River" / "New Brunswick · New Jersey") | `popup_heading` in `cwqt_visualize.py`. The titles come from the Site name, Waterbody, Borough/State and Neighborhood/Town columns on the Information tab. |
| The "See raw data" links in site popups | the `results_sheet_url` column of `data/cwqt/CWQT_Sites_GoogleMyMap.csv`, matched to sites by `site_id`. To use a different file or column, change `SITE_LINKS_FILE` / `SITE_LINKS_COLUMN` in `cwqt_visualize.py`. Sites without a link simply don't show one. |
| The small time-series chart in site popups | `sparkline` in `templates/map.html` |
| The introduction on the Results & Trends page | `templates/charts.html` |
| Headings, text and order of a season's view | `templates/season-live.html` and `templates/season-summary.html` |
| Topics, headings, text and order of the All years view | `templates/charts-all-years.html` |
| The disclosures on the Data Sources & Disclosures page | `templates/data-sources.html` |
| The source tables on that page | `data/data_sources.csv` (one row per source; edit it on GitHub or in Excel). Full dates show as "12/18/25", whether they're written as `2025-12-18`, `12/18/2025` or `12/18/25` (Excel changes them when it saves the file); `2019-07` shows as "July 2019", and a year stays as is. `[from script]` fills in the CWQT dates (Last Updated = latest sample, Retrieved = the day of the run), `[from rainfall file]` the rainfall dates (latest sampling date with PRISM rainfall, and the last download), and `[from Bronx River file]` the Bronx River Alliance's (latest sample, and the last time its sheet changed). A row with only a source name (and no layer, publisher, link or dates) shows as a note. When you replace a file in `data/`, update its Last Updated and Retrieved dates here (the daily job does this itself for the DEP and Rutgers green infrastructure rows, found by the dataset ID in their links, so keep those links as they are). |
| Logos, icons and the picture in link previews | the images in `templates/assets/` (see [Logos, icons and the link preview](#logos-icons-and-the-link-preview)) |
| Chart fonts and colors | `templates/assets/fonts/` (Poppins), plus `INK`, `SERIES`, etc. in the CONFIGURATION section of `cwqt_visualize.py`. The footer text on each chart is `CHART_FOOTER`. |
| Basemap choices or the streams overlay | the `BASEMAPS` and `WATERWAYS` lists near the top of the script in `templates/map.html`. `WATERWAYS.minZoom` sets how far in you must zoom before streams appear; each basemap's `streams` says whether choosing it turns the overlay on (Light gray) or off (Streets, Satellite). |
| How close-together sites and labs are spread apart or grouped ("+N") | `SPREAD` in `templates/map.html` (see [Close-together sites and labs](#close-together-sites-and-labs)) |
| How small green infrastructure squares start when zoomed out | each layer's `style.zoom_scale` in `data/layers.json` |
| The text of a layer's "i" box | that layer's `info` in `data/layers.json` (a list of lines; a line starting with `- ` is a bullet, `**text**` is bold). |
| Which waterbodies are in each type (open coast, major rivers, tidal creeks…), and the sentence about each | `waterbody_kinds.py` |
| Which green infrastructure types count as vegetated, green-grey or green roofs, and their colors | the `lists` and each layer's `style` in `data/layers.json`. See [Green infrastructure](#green-infrastructure). |
| The feedback email address | the `mailto:` link of the "Provide Feedback" button in `templates/charts.html`, `templates/data-sources.html` and `templates/_footer.html` |
| Thresholds, categories, season dates, the wet weather definition | the CONFIGURATION section of `cwqt_visualize.py` (used by the charts *and* the map) |

Words in double curly braces in the templates (e.g. `{{DATA}}`, `{{N_SITES}}`) are filled in by the
script. Keep them where you want those values to appear.

### The Results & Trends page
This page (`results.html`) has a view for each season and one for all years. Each is its own web page, so it can be
linked, texted and found by search engines; the buttons switch between them without reloading.

| View | Page | Content |
|---|---|---|
| Current season | `results.html` | **While samples are coming in:** the latest results by waterbody, how each waterbody did over the past 30 days beside recent rain, and the season so far (`templates/season-live.html`). **Once 33 days pass without a new sample:** the season's summary (`templates/season-summary.html`). |
| Past seasons | `season-2025.html`, … | The same summary: a rating for every site, results by waterbody, week by week, dry and wet weather, green infrastructure, and what changed since the season before. |
| All years | `results-all-years.html` | Every season's data, by topic (`templates/charts-all-years.html`). |

The topics under All years:

| Topic | Content |
|---|---|
| Water Quality & Rainfall | Dry and wet weather, rainfall ranges, recovery after rain, and how much each waterbody changes in wet weather |
| Green Infrastructure | New York City installations by year, type, borough and waterbody |
| Water Quality by Waterbody | Every waterbody over all seasons, why some types are cleaner than others, every site by season, and the site PDFs |

- **A new season starts** with its first regular-season sample (May 1 or later). Until then, `results.html`
  keeps showing the last season's summary. The 33 days are `OFF_SEASON_AFTER_DAYS` in `season_pages.py`.
  Winter samples (November to April) don't extend a season or start one.
- **Green infrastructure** is by borough: the 12 months up to DEP's latest data for the current season, and
  calendar years for past ones.
- **"Since 2025"** compares only sites rated in both seasons, so a different mix of sites doesn't look like a
  change in water quality.
- **"Why some waterbodies are cleaner than others"** sorts every site into seven types, listed in `waterbody_kinds.py`.
  The "i" button by each type shows its waterbodies. A few single sites are a different type from the rest of their
  waterbody: the Bronx River is fresh water above East Tremont Avenue, and enclosed basins such as Anable Basin
  count with the bays. A new waterbody in the sheet has to be added there; until then it's left out of these charts, and the
  run prints a note naming it. The last chart compares sites along the same waterway, using only seasons in which all of
  them were rated. Its sites are listed in order under `UPSTREAM` in the same file.
- **To add a topic,** copy a tile and a `<section class="topic">` in `templates/charts-all-years.html`. New charts go in
  `topic_pages.py`, which explains how at the top.
- **Images.** Five charts have an "Open as an image" link to a PNG with the logos and data date, for slides and posts.
- **Archived.** The first chart of the old All years view (the typical site's trend) is no longer on the site, because the
  sites sampled change from season to season. `--archived-charts` still draws it, into `archived/` in the output folder.
- **Old addresses.** The page was `charts.html` until December 2026. `charts.html` and `charts-all-years.html` now lead to the
  new pages, including links to a section such as `charts.html#rain` (`REDIRECTS` in `cwqt_visualize.py`).
- **To see the page as it would look on another day** (for example, during the season), build it on your
  computer with `--as-of 2026-07-20`.
- **To rename the page,** change `CHARTS_TITLE` in the CONFIGURATION section of `cwqt_visualize.py`. The page,
  the map's button and search results all use it. (`CHARTS_SHORT` is the button on phones.)

### Logos, icons and the link preview
Replace or add these in `templates/assets/` (PNG, JPG or WebP). The CWQT images and the map picture are found by
the words in their names, in any order and with or without capitals. The script trims empty margins and makes
every size that's needed.

| Image | Used for |
|---|---|
| `swim-logo.png` | The SWIM logo at the top of every page (computers) and in the footers of charts and PDFs |
| `swim-emblem.png` (square, transparent, 512 px or larger) | The browser-tab icon, the top of pages on phones, and the bottom of pages |
| a name with "cwqt" and "logo", or else "cwqt" and "emblem" | The CWQT logo at the top and bottom of pages. Without one, they show "CWQT" as text. |
| a name with "cwqt" and "black", or else "cwqt" and "emblem" | The app icon on phones' home screens, placed on a white background (without one, it's the SWIM emblem), and the footers of charts and PDFs. There its fine lines are thickened a little so they don't fade; its size and line weight are `CWQT_MARK_SCALE` and `CWQT_MARK_LINES` in `cwqt_visualize.py`. |
| a name with "map" and "preview" | The picture shown when a link to the portal is texted or posted, at the bottom of the results and sources pages, and at the top of this README (which links to `map_preview_image.jpg` by name, so keep that name or change it there too). Best at least 1200 pixels wide and about twice as wide as it's tall. |

A blank or damaged image is skipped. Each run prints which images it used. Phones keep a home-screen icon, and Messages keeps a link's preview, until
they're made again: after a change, delete the icon and add it again, or send the link in a new message. The icons' web
addresses change with the picture, so a phone doesn't reuse an old one. If an iPhone shows a letter instead of the emblem, add it
from Safari: some other iPhone browsers (Firefox, and Ecosia in our test) ignored websites' icons as of late 2026.

### Current design
As of December 2026, matched to swimmablenyc.org:
- Poppins font, SWIM navy `#092e6e` with square-cornered buttons, SWIM blue `#0d4ab2` links, cream
  `#f7f7f3` page background.
- Light gray basemap with the USGS streams and rivers overlay on top, so narrow waterways like the
  Bronx River stand out. The overlay appears from the ~1-mile zoom level, because USGS labels every
  lake and reservoir at the citywide view. "Streets" and "Satellite" basemaps are also available;
  choosing either turns the streams overlay off (its checkbox can turn it back on), and choosing
  Light gray again turns it back on.
- Every page starts with the CWQT logo (linked to swimmablenyc.org/cwqt) and the SWIM Coalition logo
  (linked to swimmablenyc.org), which open in a new tab. On phones, the SWIM swimmer comes first and the
  CWQT logo is beside it. On the results and sources pages, this ribbon
  fades out while scrolling down and returns when scrolling up.
- The results and sources pages have their title on a SWIM navy band, and end with a way back to the map, a
  feedback button, both logos, and a wave with SWIM's credits and social links, like swimmablenyc.org.
- On phones the legend starts collapsed, button labels shorten, and tap targets are larger.
- Added to a phone's home screen, the portal opens full screen like an app. The map is sized from the
  window's real height (`--app-h` in `templates/_head.html`), because iPhones report the wrong height
  there. Below the map is a white strip as tall as the phone's home bar, so the scale and credits sit at the map's edge.
  Keep the status bar style `default`: `black-translucent` leaves an empty strip at the bottom of
  the screen. An iPhone reads these settings only when the icon is added.
- CWQT sites are water droplets with a white outline, colored by category. The legend's Enterococcus
  section appears only while "Show sampling sites" is checked, and its title names the layer being
  shown: "Enterococcus Bacteria Levels (2026 results)", "(Latest 30 Days)" or "(2012–2026)" for all
  seasons (an earlier season reads e.g. "(2024 results)"). The category
  labels ("Good: ≤ 35", "Advisory: 35–104", "Poor: > 104") are `CATEGORY_LABELS` in
  `cwqt_visualize.py`, so they read the same on the map and in the chart legends.
- The legend ends with a "Data sources & disclosures" link to `data-sources.html`, which has the
  NJDEP disclaimer, a general data disclaimer, and a table of every data source (layer, source,
  publisher, link, last updated and retrieved dates). It's styled like the Results & Trends page.
- Disadvantaged communities (NJ overburdened communities and NYS disadvantaged communities) are
  black outlines with black diagonal hatching and see-through gaps, so features underneath still
  show.
- Green infrastructure is drawn as small squares (points) and shapes (polygons) in the same color, so
  one legend swatch covers both: solid green with a darker green border for vegetated, solid grayish
  green for green-grey, and solid green with a thicker black border for green roofs (The Nature
  Conservancy's roofs are drawn as their outlines once they're big enough on screen; see
  [Green infrastructure](#green-infrastructure)). Pipeline projects (not finished yet) are their own
  layer: hollow squares and hatched shapes with a dashed outline, in the same colors. The squares start
  at 40% of their size at the ~1-mile zoom (12) and grow to full size at the ~500 ft zoom (16)
  (`style.zoom_scale`). The Layers menu lists them as Vegetated, Green Roofs, Green-Grey, Pipeline
  (the order of the entries in `data/layers.json`). Each legend row appears only while its layer is
  checked. The colors were checked for color-blind separation.
- In the Layers menu, each group (Partner Laboratories, Flooding, Green Infrastructure…) has its own
  checkbox that turns all of its layers on or off. It shows a tick when all are on and a dash when only
  some are.
- Where sampling sites or labs would cover each other, they're spread apart or grouped under a "+N"
  badge (see [Close-together sites and labs](#close-together-sites-and-labs)).
- Charts use Poppins and SWIM navy, with a footer showing the source, the "Data through" date and the
  CWQT emblem and SWIM logo.
- Site popups: the title and place, the current category, the geometric mean, its dry- and wet-weather
  parts as two small bars (colored by category, with a sun and a rain cloud, and a dashed line at the geometric mean, labeled e.g. "2026 avg: 64" or "Historic avg: 200"),
  the most recent result, a small chart of every season's geomean (points colored good / advisory /
  poor), then "See time series & rainfall" (the site's PDF) and "See raw data" (the site's results sheet;
  for the Bronx River Alliance's own sites, the Alliance's sheet).
- The Results & Trends page has "Back to the map" and "Provide Feedback" (emails contact@swimmablenyc.org)
  buttons at the top and bottom, and its footer links to this repository. Text in the white boxes on the
  charts and Data Sources & Disclosures pages fills the box's width.
- The charts on the Results & Trends page (see [above](#the-results--trends-page)) are drawn in the page itself, not as images, so
  they stay sharp on phones; hovering or tapping a mark shows its numbers. In "Week by week", a week with
  under a quarter of the busiest week's samples is faded, because one or two waterbodies aren't a fair
  picture of the whole program (`QUIET_WEEK` in `season_pages.py`).
- The green infrastructure charts use the same files, categories and finished/pipeline rule as the
  map (the `gi_vegetated` entry and the lists in `data/layers.json`); their colors and settings are the
  `GI_…` values in the CONFIGURATION section of `cwqt_visualize.py`. The image's footer names the DEP download
  date (read from the file names) instead of the CWQT "Data through" date.
- Each site's PDF has three pages, all the same size (10.6 × 6.2 in, `SITE_PAGE_IN`; each chart is
  stretched slightly to fill it while its text keeps its size): (1) its seasonal geomean by year, colored by category, for a quick
  read; (2) rainfall: that site's results by rainfall range (geomean and share over the limit,
  with all sites for comparison); (3) every sample, by season. A rainfall range is drawn only with at
  least 5 samples (hollow below 10). A site needs 3 such ranges for this chart; otherwise page 2 shows
  dry vs wet weather (at least 5 of each), and otherwise a note that there are too few samples. The
  thresholds are `SITE_RAIN_…` next to `RAIN_EDGES` in `cwqt_visualize.py`.

---

## Map layers

Besides the CWQT sites, the map's Layers menu offers the datasets in `data/`:

| Group | Layer | Shown from | Style |
|---|---|---|---|
| Partner Laboratories | Active Labs (on when the map opens) | any zoom | SWIM blue flask (`status` is "Active") |
| Partner Laboratories | Historic Labs | any zoom | gray flask (any other `status`) |
| Sewers & Stormwater | Outfalls (NYC, plus NJ CSO and MS4 outfalls) | ~1-mile zoom (12) | colored by type: CSO (brown), MS4 (blue), highway (pink), direct drainage (purple), other (gray) |
| Sewers & Stormwater | Combined sewer drainage areas (NYC) | any zoom | brown outlines (the same color as CSO outfalls) |
| Flooding | Stormwater Flooding (NYC) | any zoom | light purple (4 in–1 ft deep) and darker purple (1 ft or deeper), see-through |
| Flooding | FEMA 100-Year Flood Zone | any zoom | light blue, see-through |
| Flooding | Future 100-Year Flood Zone (climate-adjusted) | any zoom | dark blue, see-through, drawn under the FEMA layer so the extra area shows |
| Green Infrastructure | Vegetated Green Infrastructure (finished; NYC DEP, plus New Jersey from Rutgers, Jersey City and Hoboken) | ~1-mile zoom (12) | solid green squares and shapes, darker green border |
| Green Infrastructure | Green Roofs (The Nature Conservancy, plus NYC DEP's finished green roofs and 14 Jersey City projects with green roofs) | ~1-mile zoom (12) | solid green with a black border: TNC roofs as outlines (squares while too small to see), the others as squares |
| Green Infrastructure | Green-Grey Infrastructure (finished; NYC DEP, plus New Jersey as above) | ~1-mile zoom (12) | solid grayish-green squares and shapes |
| Green Infrastructure | Pipeline Projects (NYC) (in design or construction, both kinds) | ~1-mile zoom (12) | hollow squares and hatched shapes, dashed outline |
| Disadvantaged Communities | NJ Overburdened Communities | any zoom | black outline, see-through black hatching |
| Disadvantaged Communities | NYS Disadvantaged Communities | any zoom | black outline, see-through black hatching |

The green infrastructure layers appear at the same zoom as the streams overlay. Each layer except Active Labs is off
until someone checks it, and is only downloaded then. Hovering over a lab shows its name; clicking
any feature shows its details (for labs, the `address` if it's filled in, then one row per contact,
from `lab_contacts`, which is written as `Lab Manager: Name; Lab Tech: Name`, then a globe icon and
"Website" link from `website`, if there is one). The flood layers can't
be clicked (so outfalls, sites and other features under them still can); each has an "i" button next
to its checkbox instead, which opens a box explaining the layer. The Green Infrastructure group has an
"i" button beside its name, explaining all four of its layers, where their data comes from and their
limitations; its text is under `groups` near the end of `data/layers.json`. Each point layer is drawn as one picture rather than one
marker per point, and only what's on screen is drawn, so even the 17,000 green infrastructure
features stay fast: with all three green infrastructure layers on at zoom 12 the map uses about 13 MB of
memory, versus about 2 MB with only the CWQT sites and labs (the green roofs add little: about 800 points). If that feels slow on phones, raise
their `minZoom` to 13 in `data/layers.json`. The Outfalls layer is the largest download (31,000
points with the New Jersey outfalls, about 0.6 MB compressed), so it also starts at zoom 12.

### New Jersey and New York State layers
- **Which places are kept.** New Jersey features are kept only in Hudson, Bergen, Essex, Union,
  Middlesex and Somerset counties, plus 11 Passaic County municipalities (Wayne, North Haledon,
  Hawthorne, Prospect Park, Haledon, Paterson, Totowa, Woodland Park, Little Falls, Clifton and
  Passaic). Both lists are under `lists` at the bottom of `data/layers.json` (`nj_counties`,
  `nj_passaic_municipalities`). The NYS layer keeps only tracts in the five NYC counties. The
  Disclosures section of the Data Sources & Disclosures page lists the same New Jersey areas; that
  sentence is written from these two lists, so it stays in step with the map.
- **Outfalls.** One checkbox shows NYC's outfalls and both New Jersey files (`sources` in the
  outfalls entry), with the same colors by type.
  - NJ CSO outfalls: the title is the alternate outfall name (`OUTFALL_ALT`); then Type (CSO),
    CSO ID, Municipality, County, Receiving water, Solids/floatables control (Yes/No) and Status.
    NJDEP's file has no county, so it's looked up from the municipality in the NJ Overburdened
    Communities file. Only the 23 municipalities with CSOs need it, and all match.
  - NJ MS4 outfalls: the title is the outfall ID; Type is Highway for discharge code R12 (highway
    agencies) and separate storm sewer (MS4) otherwise; then Location (road name), Municipality,
    County, Owner, Pipe material, Pipe height and Receiving area. Owner is the permit holder
    (`FACILITY_NAME`, e.g. "NJ Turnpike Authority", "Wayne Township"), because `OWNERTYPE` is filled
    in inconsistently (Municipality / Municipal / Township / Local…); `OWNERTYPE` is used only when
    there's no permit holder. Blank-looking values ("TBD", "Unknown", a pipe height of 0 or -999)
    are left out, and pipe material codes are spelled out (RCP → Reinforced concrete (RCP)).
- **NJ Overburdened Communities.** Block groups designated by NJDEP; "Adjacent" block groups are
  left out. Popup: Municipality, County, Total population, Percent low income, Percent minority,
  Percent limited English households, Overburdened community criteria and Block group (GEOID).
- **NYS Disadvantaged Communities.** Census tracts "Designated as DAC" in the 2023 final criteria.
  Popup: County, Population, Burden score and percentile, Vulnerability score and percentile,
  Combined score, Combined statewide percentile rank and Census tract (GEOID).

### Flooding
Three layers, each with an "i" box (its `info` in `data/layers.json`) explaining the maps, their dates
and status, and linking to the Flooding table on the Data Sources & Disclosures page
(`data-sources.html#flooding`). All of them show one storm size; no 500-year zones are drawn.
- **Stormwater Flooding (NYC).** NYC DEP's moderate rainstorm (2.13 in/hr) at today's sea level, in
  two depth classes. There's no New Jersey equivalent.
- **FEMA 100-Year Flood Zone.** NYC: FEMA's 2015 preliminary map (from NYC DCP). New Jersey: Rutgers'
  statewide FEMA 1% composite (FEMA's preliminary maps where they exist, its effective maps elsewhere),
  kept to the portal's counties by FEMA county map ID (`DFIRM_ID`). Rutgers left `DFIRM_ID` blank on
  most preliminary-map shapes, so those are kept by the county named in `MERGE_SRC` instead (e.g.
  `Hudson_PFIRM_s_fld_haz_ar_Edit`). That file has no town names, so
  zones in the five Passaic County towns the portal leaves out are dropped by location, using the town
  shapes in the inland +3 ft file (`drop_inside` in `layers.json`).
- **Future 100-Year Flood Zone (climate-adjusted).** NYC DCP's 2080s 1% floodplain (NPCC4, about
  3.75 ft of sea level rise), NJDEP's Tidal Climate Adjusted Flood Elevation (FEMA + 4 ft) and Rutgers'
  NJ Inland Design Flood Elevation (FEMA + 3 ft), drawn as one layer.

Each flood layer is drawn see-through as a whole (`style.opacity`) rather than shape by shape, so where
its files overlap (CAFE and the inland layer along the coast, or two FEMA map panels) it doesn't look
darker. The raw flood maps are large (about 160 MB); outlines are simplified to about 5–10 m and specks
smaller than 400 m² (`min_area`) are left out, which brings them to about 2–7 MB per layer (0.4–1.6 MB
compressed). They load when checked.

**Updating the flood maps.** From the repository's top folder, run
`python tools/fetch_flood_layers.py` (or name just one, e.g. `python tools/fetch_flood_layers.py
nj_cafe_4ft`). It saves dated files into `data/flooding/`; delete the older copy, commit, and update the
dates in `data/data_sources.csv`. It also downloads the FloodNet sensor locations
(`floodnet_sensors_…geojson`), which aren't on the map yet.

### Close-together sites and labs
At wider zooms, many sampling sites and labs sit within a few pixels of each other. The map works out,
for the current zoom, which icons would overlap and:
- **nudges small groups apart** (up to 8 icons): each icon starts on its exact spot and is pushed away
  from the icons it overlaps just far enough to stop overlapping, while being pulled back toward its
  spot, so the group keeps its real arrangement. A thin gray line and dot mark each exact spot;
- **groups larger crowds** under one icon (the site with the most samples, or a lab) with a "+N" badge
  saying how many more are there. Clicking the badge spreads that group out and fades everything else;
  its "×" (or any zoom) puts it back. The legend doesn't mention this.

Groups are recalculated at every zoom, so zooming in separates them. Only the CWQT sites and the lab
icons are moved; green infrastructure and the other layers always stay on their exact spots. The
settings are `SPREAD` in `templates/map.html`: `gap` (pixels left between spread icons), `max` (the
largest group that's spread rather than badged) and `overlap` (how much icons may touch before they
count as overlapping).

### Green infrastructure
The vegetated, green-grey and pipeline layers read all four DEP files in `data/green_infrastructure/NYC_Green_Infrastructure_…/`
(Point Layer, Porous Pavement, Medians and Regulated Projects) and split them by `asset_type`:

- **Vegetated vs. green-grey vs. green roofs.** The lists at the bottom of `data/layers.json`,
  `vegetated_types`, `green_grey_types` and `green_roof_types` ("Green Roof", "Combined Blue/Green
  Roof", "Rooftop Farm"), decide which layer each `asset_type` belongs to. Finished green roof types go
  to Green Roofs; unfinished ones stay in Pipeline Projects. The two right-of-way infiltration basins
  with grass tops ("…with Grass Top", "…with Combination of Concrete and Grass Top") count as
  green-grey (since December 2026), on the map and in the Results & Trends page's green infrastructure chart. To move a
  type, cut it from one list and paste it into the other. A type in neither list (including a blank
  one) is drawn as vegetated, and the daily run prints a note naming it so it can be added to a list.
  "Multiple GI Components", "Multiple Assets" and similar mixed projects count as vegetated.
- **Finished vs. pipeline.** A feature is finished when its `status` starts with "Constructed"
  ("Constructed", "Constructed (Full Maintenance)", "Constructed (In Guarantee)"). Everything else
  (90% / 100% design, Final Design, In Construction) goes to Pipeline Projects. DEP's `status_gro`
  (status group) is normally just a summary of `status`; where the two disagree (only in Regulated
  Projects so far), the construction date breaks the tie: the feature counts as finished only if it
  has a valid construction date. The popup then shows both, e.g. "Constructed (status group: In
  Construction)". Set by `complete` (with `group_field`) and `only` in each layer's entry.
- **Popups.** The subtitle is the layer name, plus the source for features that aren't from the
  Point Layer, e.g. "Vegetated Green Infrastructure · Regulated Project" (set by `file_labels`).
  Pipeline popups start with "Pipeline Project", e.g. "Pipeline Project · Green-Grey Infrastructure ·
  Porous Pavement", and show no construction date.
  ROW abbreviations are spelled out ("ROWB" → "Right-of-way bioswale") by `values`.
- **Constructed month and year.** Shown only for complete features, from whichever date field the
  file has (`constructed_date`, `constructe` or `constracte`). Dates before 2000 or in the future are
  left out, such as the 1899-12-30 placeholder some Regulated Projects use for "no date". Set by
  `built_date`.

**New Jersey.** The vegetated and green-grey layers add three New Jersey sources (`sources` in their
entries), sorted with the same lists (the New Jersey practice types are at the end of each list):
- **Rutgers** (`data/green_infrastructure/rutgers_nj_gi.geojson`): Rutgers Cooperative Extension Water
  Resources Program's Green Infrastructure Project Database, projects Rutgers has supported with design
  assistance or funding since 2005. Rutgers gave permission (December 2026) to show it, with credit:
  each popup has a credit line, and the Data Sources & Disclosures page has its row. Refreshed automatically (see [The
  daily update](#the-daily-update)). Projects named "(removed)" are left out. The file has only a free-text
  town ("City", sometimes a neighborhood such as Colonia or Hills of Troy), so `locate` finds each
  project's county and municipality: the town name when it names one New Jersey municipality (or one of
  several in the county the point is in, e.g. Springfield in Union County), otherwise the NJ Overburdened
  Communities block group it falls in, else its nearest NJDEP MS4 outfalls. Then the usual `nj_counties` /
  `nj_passaic_municipalities` filter keeps the portal's area: 146 of 435 projects (December 2026). Each
  run lists every project and where it was placed in `tables/gi_vegetated_places.csv` (and
  `gi_green_grey_places.csv`). The town name comes first because location alone can put a project near a
  town line in the wrong town (80 Riveredge Rd, Lincoln Park, Morris County, is nearest Wayne's outfalls).
- **Hoboken** (`hoboken_gi.geojson`): the city's Right of Way Green Infrastructure (existing), 35 sites
  (last edited November 2022). The proposed projects are left out on purpose: they can't be checked and may
  never be built. The popup title is the type; the address is the part of the name after the comma.
- **Jersey City** (`jersey_city_gi.geojson`): the city's Green Infrastructure Projects list (2019), 37
  projects. Five are left out because staff couldn't confirm them (Myneni Towers, 3224 John F. Kennedy
  Blvd, 3671 Kennedy Blvd, 512 Quantum Sound, 338 Paterson Plank Rd, in the source's `where`).
  **Corrected locations** are in `data/green_infrastructure/jersey_city_gi_locations.csv` (`move_file`),
  which you can edit in Excel: the 16 projects the city's file has no coordinates for (located by SWIM
  staff, December 2026) and the two projects at 1 Bowers St, which the file puts on one spot. A row
  matches a project by `street_address` (and `lid_practice`, where filled in) exactly as the city's file
  writes it; `lat` / `lon` give the location; `set_street_address` (optional) replaces the address shown
  (used for "620 Palisave Avenue" → 620 Palisade Avenue, the long Grand Street address → 686 Grand
  Street, and 202 Merseles → 202 Merseles Street). Each run notes rows that match nothing. The three
  projects the file puts at City Hall are drawn 5 m apart (`spread_overlaps_m`).
  Jersey City's practice names are sorted with the same lists: projects that include a green roof
  (plain "Green Roof" or combined, e.g. "Detention Basin and Green Roof", "Cistern and Green Roof") are in
  Green Roofs (14 in all); "Retention Basin", "Stormwater Detention" and "Detention Basin and Pervious
  Pavers" are green-grey; "Enhanced Tree Pits" is vegetated. Most of the 16 are developments approved by
  the city's zoning or planning board (their summaries give case numbers) and are marked "pending
  information" in the city's file.
- **Popups** for all three: the practice type as the title, then Project, Address, Size, Drainage area,
  Land use and Year installed (or **Year approved**, for Jersey City projects whose file says only
  "project approved in 2016"), as available, and a credit line. Sizes are in square feet as reported;
  practice size is left out for anything with a cistern, whose size is in gallons (one of Rutgers' is
  265 gallons; Jersey City's 375 Fifth Street cistern is 10,000). Years are cut down to the year
  ("project approved in 2017" -> 2017); an uncertain year in Jersey City's file stays uncertain ("2019?").
- **Overlap.** A project in both Rutgers' and Jersey City's files is shown once (`merge_rank` and
  `merge_duplicates`): same address number within 150 m. The record with more popup fields filled in is
  kept; on a tie, Rutgers' (it's kept up to date and has project links). December 2026: Arlington Park's
  rain garden and PS 5's porous pavement, both kept from Rutgers (PS 5's downspout planter boxes, only in
  Jersey City's file, stay). Listed each run in `tables/<layer>_merged_duplicates_left_out.csv`.
- The New Jersey files have no status, so their practices count as finished; the Pipeline Projects layer
  is NYC only, so it's named "Pipeline Projects (NYC)". The Results & Trends page's green infrastructure chart stays
  NYC only (it reads only the DEP files).

**Green Roofs.** The `gi_green_roofs` layer combines two sources (plus Jersey City's 14 projects with green roofs):
- **The Nature Conservancy (TNC):** every roof in `data/green_infrastructure/TNC_GreenRoofData…geojson`,
  *Green Roofs Footprints for New York City* (Treglia et al. 2018, version 1.0.0, from Zenodo), whatever
  its size. TNC mapped the roofs from 2016 aerial imagery, so roofs built since then aren't in it. The
  map draws each roof's outline, but while a roof is too small to see (the square root of its area is
  under 8 pixels, `SMALL_PX` in `templates/map.html`) it's drawn as a square at its center instead
  (`points_when_small`). So zoomed out the layer is all squares, and zooming in turns more and more of
  them into outlines (most roofs by the ~200 ft zoom).
- **NYC DEP:** finished roofs of the `green_roof_types` from the Point Layer and Regulated Projects
  files, drawn as squares (`as_points`), unless TNC's file already has them (`skip_duplicates_of`): a DEP roof is left out when it's on
  the same tax lot (BBL) as a TNC roof and within 20 m of it, or records the same area (within 2%). Each
  run lists the DEP roofs it left out in `tables/gi_green_roofs_duplicates_left_out.csv`. With the
  November 2026 DEP download: 131 finished DEP green roofs, 58 already in TNC's file, 73 added, for 809
  roofs in all.
- **Popup titles** name the type: Green Roof, Rooftop Farm or Combined Blue/Green Roof. TNC's file
  doesn't record type, so its roofs are "Green Roof", except where a DEP roof of another type was left
  out as its duplicate: the TNC roof then takes DEP's type (`carry` in `skip_duplicates_of`). In
  November 2026 that's the Brooklyn Navy Yard (Rooftop Farm) and Osborne Association (Combined
  Blue/Green Roof).

**License.** TNC's data is licensed CC BY-NC-SA 4.0 (Creative Commons Attribution-NonCommercial-
ShareAlike), and TNC confirmed by email (December 2026) that showing it in this noncommercial portal is
fine with attribution. That needs three things, which are in place: (1) the credit line at the bottom of
each TNC roof's popup (`credit` in the TNC source in `layers.json`); (2) the Green Roofs row in
`data/data_sources.csv`; (3) the "Citations & Licenses" section of `templates/data-sources.html`, which
cites the dataset and its paper, says what was changed (all roofs shown, as squares while too small to
see, some labeled with DEP's roof type, and DEP duplicates left out) and that the layer is shared under the same license. Keep all three if the layer changes.
TNC is preparing an updated dataset (about 2021 conditions); when it comes out, replace the file and
update the version, year and DOI in all three places.

### The data folder
`data/` has one folder per kind of layer; `layers.json` and `data_sources.csv` stay at the top.

| Folder | Files |
|---|---|
| `data/cwqt/` | `CWQT_Partner_Labs.geojson` (partner labs) and `CWQT_Sites_GoogleMyMap.csv` (each site's "See raw data" link) |
| `data/sewers_stormwater/` | NYC outfalls, NJ CSO and MS4 outfalls, NYC combined sewer drainage areas |
| `data/flooding/` | the NYC stormwater flood map, FEMA flood zones (NYC and NJ), the future flood zones (NYC 2080s, NJ CAFE, NJ inland +3 ft) and FloodNet sensors |
| `data/green_infrastructure/` | the DEP green infrastructure download (a dated folder of four files, replaced automatically when DEP updates), The Nature Conservancy's green roofs (`TNC_GreenRoofData2016_20180917.geojson`), and New Jersey's: `rutgers_nj_gi.geojson` (replaced automatically when Rutgers updates), `hoboken_gi.geojson`, `jersey_city_gi.geojson` and `jersey_city_gi_locations.csv` (corrected Jersey City locations). `Old/` holds the earlier DEP and Rutgers copies and `CHANGE_LOG.md`, written by `refresh_data.py`; the map ignores it |
| `data/disadvantaged_communities/` | NJ Overburdened Communities and NYS Disadvantaged Communities |
| `data/rainfall/` | `prism_rainfall_by_sample.csv`: PRISM rainfall for each site and sampling date (not a map layer), written by `rainfall.py`. See [Rainfall](#rainfall) |

File patterns in `layers.json` include the folder (e.g. `flooding/nj_cafe_4ft_*.geojson`). If a file is
put in the wrong folder, the script still finds it (it searches the other folders too).

**How it works.** `data/layers.json` lists each layer: which file(s), which fields go in the popup,
colors, and the zoom level it appears at. On each run the script reads those files and writes small
web-ready copies to `layers/` on the site, keeping only the listed fields, rounding coordinates to
about 1 m and simplifying outlines. Not counting the flood maps, the ~165 MB of raw downloads become about 6.4 MB
(about 1.3 MB compressed, which is how browsers download them); the flood maps add about 15 MB (3.5 MB
compressed), downloaded only when a flood layer is checked.

**Updating a dataset.** The DEP and Rutgers green infrastructure files update themselves (see [The
daily update](#the-daily-update)). For the others, replace the file in its `data/` folder with the new download. File names in
`layers.json` use `*` (e.g. `sewers_stormwater/NYC_Citywide_Outfalls_*.json`), so a newly dated file is picked up
automatically. If two files match, the newest name wins, so delete the old one. Then update the
file's dates in `data/data_sources.csv`.

**Adding a dataset.** Put the file in the matching `data/` folder (or a new one), then copy an existing entry in `data/layers.json` and
edit it. The notes at the top of that file explain each setting, including `where` (split one file
into several layers, as the Active/Historic labs do), `style.icon` (draw an icon instead of a dot),
`style.shape` (`"square"`), `style.hatch`, `style.zoom_scale`, `complete` / `built_date` (see above),
`as_points`, `credit`, `skip_duplicates_of` (see Green Roofs above), and `sources` /
`map` / `format` (several files in one layer, renaming and formatting their fields, as the outfalls
and disadvantaged communities layers do), and `info` (an "i" box, as the flood layers have; `groups`
gives a whole group one). For files with only a town name, rough coordinates or overlapping sources there
are `locate`, `move`, `move_file`, `spread_overlaps_m` and `merge_rank` / `merge_duplicates` (see New Jersey under
[Green infrastructure](#green-infrastructure)); `map` can also `join` fields (street and city) or take
part of one with `regex`. Add the new source to `data/data_sources.csv` too. Files must be GeoJSON in
latitude/longitude, like NYC Open Data's GeoJSON exports. Shapefiles and KML files need converting
first, e.g. at <https://mapshaper.org>: drop in the file (for a shapefile, all of its parts: `.shp`,
`.shx`, `.dbf` and `.prj`), then Export → GeoJSON. While there:
- Make sure it's in latitude/longitude. NYC data often comes in State Plane feet; in mapshaper, type
  `-proj wgs84` in the console.
- No need to simplify; the script does that.

---

## Search engines and visit counts

Each page has its own title and description, a picture and title for link previews, and an entry in
`sitemap.xml`. The map page also describes the portal as a public dataset, so Google Dataset Search can list
it. Three optional steps go further. Each uses a repository *variable* (Settings → Secrets and variables →
Actions → Variables); run the workflow after setting one.

**Google Search Console** (free) shows which searches lead to the portal, and gets new pages listed sooner:
1. At <https://search.google.com/search-console>, add a property of the type "URL prefix":
   `https://swimcoalition.github.io/CWQT-Data/`.
2. Choose "HTML tag" and copy only the code inside `content="…"` to a variable named
   `GOOGLE_SITE_VERIFICATION`. Run the workflow, then press Verify.
3. Under Sitemaps, submit `sitemap.xml`.

**GoatCounter** (free) counts visits without cookies or tracking people, and can email regular reports:
1. Create an account at <https://www.goatcounter.com>, choosing a code such as `swim-cwqt`.
2. Put that code in a variable named `GOATCOUNTER_CODE`.
3. In GoatCounter's settings, turn on email reports and choose how often.

It counts page views (each season and All years are their own pages) and, as events, opened popups, site PDFs, map layers and
feedback clicks. The Data Sources & Disclosures page says so while it's on.

**A web address of its own,** such as `data.swimmablenyc.org`, is easier to remember and ties the portal to
SWIM's site in search results. Set it under Settings → Pages → Custom domain, and put the full address in a
variable named `SITE_URL`. Links to the old address keep working.

A link to the portal from swimmablenyc.org helps search results more than anything in this repository. The
preview shown when someone shares a link to this *repository* is separate: Settings → General → Social preview.

---

## Running it on your own computer

```bash
pip install -r requirements.txt

# from a downloaded copy (Google Sheets → File → Download → Microsoft Excel)
python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx

# or straight from Google Sheets
python cwqt_visualize.py
```

Options:

| Option | Effect |
|---|---|
| `--out FOLDER` | Where outputs go (default `cwqt_outputs/`). |
| `--window-end YYYY-MM-DD` | End date of the 30-day window (default: latest sample). |
| `--average-splits` | Average lab/field splits recorded in Notes with the main result (off by default; see `AVERAGE_SPLITS`). |
| `--ignore-splits` | Use only the main result, even if `AVERAGE_SPLITS` is `True`. |
| `--site-pngs` | Also save each site's three charts as PNGs (`…_geomean.png`, `…_samples.png` and `…_rainfall.png`). |
| `--no-rain-update` | Don't download rainfall; use only what's stored in `data/rainfall/` (e.g. when offline). |
| `--no-map` | Skip the web pages (map, results and data sources pages). |
| `--archived-charts` | Also draw charts that are no longer on the website, into `archived/` in the output folder. |
| `--as-of YYYY-MM-DD` | Build everything as it would have looked on that day, using only samples taken by then. Useful for seeing the Results & Trends page during a season. |

Outputs go to `cwqt_outputs/` (or the `--out` folder). Open `index.html` there in a browser to
preview the portal before publishing.

The Bronx River Alliance's results come from the stored copy. To update that by hand, download the
Alliance's sheet as Excel and run `python bronx_river.py --xlsx FILE.xlsx` (add `--check` to only see what
would change).

---

## Known data issues to fix in the sheet
Run the script locally and open `data_quality_report.txt` for the current list. Found in October 2026:
- 8 duplicate site+date rows.
- 5 rows with no MPN result.
- 4 site names in Data that differ from Information.

Found in November 2026 in the `data/` files:
- `CWQT_Sites_GoogleMyMap.csv` has no `results_sheet_url` for sites 6 and 157–160, so those sites have
  no "See raw data" link yet. It also lists site IDs 3, 4 and 11, which aren't on the map, and 17 site
  names that differ from the master sheet (harmless: links are matched by ID).
- `CWQT_Partner_Labs.geojson` has 2 labs with no `lab_contacts` (their popups say "No lab contacts
  listed"): Manhattan College and Urban Assembly NY Harbor School, both historic. Only Bronx River
  Alliance and Solar One have an `address` so far; the others' popups leave the Address row out until
  it's filled in. Each active lab has a `website` (shown as a globe icon and "Website" link in its popup);
  historic labs have none yet.
- Battery High Tide: five dates have times that don't fit the 12.4-hour tide cycle (four look like
  low-tide times): 2023-08-31, 2026-07-16, 2026-07-23, 2026-07-30 and 2026-08-06.
- DEP green infrastructure (November 3, 2026 download). These come from DEP, so they can't be fixed
  here, but the map works around them:
  - Regulated Projects: 28 disagree between `status` and `status_gro` (the other files never do):
    25 are "Constructed" vs. "In Construction" and 3 are "Final Design" vs. "In Construction". 22 of
    the 25 have no construction date, so they're drawn as pipeline projects; the other 3 (Eton Street
    sewers, built April 2026) count as finished. Outside evidence is mixed: 1825 Cornaga Avenue's
    building permits were only issued in March 2026 (pipeline is right), while NYCEDC reported the
    Willets Point Phase 1 streets opened in April 2026 (finished is likely right; it has no date).
    Of the 93 projects both fields call constructed, 4 have the date 1899-12-30 (a "no date"
    placeholder) and 1 has none, so 5 show no "Constructed" line. 131 of the 223 share `asset_id` 0.
  - Point Layer: 30 unfinished assets already have a construction date (one in 2029). DEP's data
    dictionary calls this an "estimated completion date", so these are probably target dates; they
    aren't shown.
    11 assets of the Design of Corona Cloudburst Hub have a blank `asset_type` and are drawn as
    vegetated.
  - Medians: 1 unfinished median has a construction date; it isn't shown.
- NJDEP MS4 outfalls (September 23, 2025 edition): 27 records have no coordinates; about 200 statewide
  have no county or municipality (written as 0). Their county is filled in from other outfalls with
  the same permit holder, which places all but 2 in the portal's area (1 Edgewater, 1 Woodbridge).
  Those without a municipality are left out in Passaic County, where the municipality decides. Many
  fields are sparse (only about 12–23% of the outfalls shown have a road name, pipe material, pipe height or receiving area), and a
  few pipe heights look like feet rather than inches (1 in, 0.75 in).

Found in December 2026, comparing the Bronx River Alliance's sheet with the master sheet (the portal uses
the master sheet's result in each case; `tables/bronx_river_alliance_overlaps.csv` has the full list):
- 329 of the 348 results in both are the same. The other 19 are worth checking against lab records:
  - 2024, Hunts Point (7 dates): the Alliance's column for Hunts Point repeats Concrete Plant Park's on all
    10 dates. The 2 results that only the Alliance's sheet has (October 3 and 17) are left out until it's
    corrected.
  - June 10, 2021: 2410 (master) and 241 (Alliance) at Hunts Point, and 4710 and 471 at Starlight Park, so
    the master sheet may have an extra zero.
  - August 30, 2018: the results for Hunts Point and the mouth of the river (<10 and 41) are swapped between
    the two sheets.
  - May 18, 2023, Hunts Point: 2310 (master) and 10 (Alliance).
  - 7 more from 2019 to 2023 differ, most of them slightly.
- In the Alliance's sheet, June 27, 2024 is written "6/27/0204", and June 10, 2021 as June 11. Both are
  corrected in `data/bronx_river_alliance/fixes.csv`.

Fixed in October 2026: site 160's (Hackensack) positive longitude. The script still checks for this, in case
it recurs. Rainfall no longer has to be entered by hand (see [Rainfall](#rainfall)).
