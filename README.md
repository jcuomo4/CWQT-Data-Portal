# CWQT Data Portal

The **Community Water Quality Testing Data Portal**: an interactive map and charts of Enterococcus
results from the CWQT program, based on the CWQT master Google Sheet.

**Data Portal:** <https://SWIMCoalition.github.io/CWQT-Data/>

**More about CWQT:** <https://www.swimmablenyc.org/cwqt>

Results entered in the master sheet automatically appear on the map the next morning.

---

## What's in this repository

| File | Purpose |
|---|---|
| `cwqt_visualize.py` | Reads the workbook, calculates the statistics and writes every output. All thresholds and definitions are in its **CONFIGURATION** section near the top. |
| `templates/` | The web pages' design: `map.html` (map page), `charts.html` (charts page), `data-sources.html` (Data Disclosures & Sources page), `cwqt.css` (shared colors, fonts, banner). Edit these to change how the portal looks; see [Changing the look](#changing-the-look-of-the-portal). |
| `templates/assets/` | SWIM branding: `swim-logo.png` (banner and chart footers), `swim-emblem.png` (browser-tab icon) and `fonts/` (Poppins, used in the charts; free under the SIL Open Font License, see `OFL-LICENSE.txt`). |
| `data/` | Extra map layers, one folder per kind (see [The data folder](#the-data-folder)), plus `layers.json`, which says how each layer is shown, and `data_sources.csv`, the source list on the Data Disclosures & Sources page. See [Map layers](#map-layers). |
| `tools/fetch_flood_layers.py` | Downloads the flood map layers into `data/flooding/` (see [Flooding](#flooding)). |
| `requirements.txt` | Python packages the script needs. |
| `.github/workflows/update-map.yml` | The daily job: download the sheet → run the script → publish the site. |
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
- **Wet weather** = at least 0.25" of rain at Central Park on the sampling day plus the 2 days
  before. Precipitation text is cleaned up first: "Trace" counts as 0, and "0.45 (3.2 snow)" counts
  as 0.45.
- **Lab/field splits and duplicates** recorded in Notes are **not** averaged in: the portal uses only
  the main (primary) result, like the GeoMean tabs (since December 2026). Averaging is still built in
  and can be switched back on: set `AVERAGE_SPLITS = True` in the CONFIGURATION section (or run with
  `--average-splits`). It then averages a split with the main result, as the sheet's FAQ says
  ("Average the values"), e.g. a result of 20 with "Lab Split = 40" counts as 30. The script reads the
  many ways splits are written ("<10 (lab split)", "Lab Split: 75", "183 (1:10 PM Field Split)",
  "41 (lab duplicate)", …), and each run prints how many samples have one.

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
    `Previous Day Precipitation (Wednesday)`, `Previous Tuesday Precipitation`, … (wet/dry weather).

New sites only need a row on the Information tab (with coordinates) and a matching Site ID in Data.

---

## The daily update

`.github/workflows/update-map.yml` runs every day just after midnight New York time on
Ubuntu 24.04. However, GitHub starts scheduled runs late when it's busy, and for this repository 
that has meant 5–20 hours late (most runs started in the afternoon or evening instead of the scheduled time):

1. Downloads the sheet as .xlsx, using `CWQT_SHEET_ID`. (Optional: a repository *variable*
   `CWQT_SHEET_URL` adds the sheet's link to the Data Disclosures & Sources page. Without it, no
   link is shown, so the sheet's address stays private.)
2. Runs `python cwqt_visualize.py --out build`.
3. Copies the public files to `site/` and deploys them to GitHub Pages. If GitHub can't find the
   uploaded site right away ("No artifacts named github-pages were found"), it waits 90 seconds and
   tries once more.
4. Commits `status.json` if the data changed. If 45 days pass with no commit (e.g. off-season), it
   makes an empty "keep-alive" commit instead, because GitHub pauses scheduled jobs in repositories
   with no commits for 60 days.

**Update now:** Actions → *Update CWQT map* → **Run workflow**.

### If a run fails
GitHub emails one person about failed scheduled runs: whoever created the workflow or last changed
its `cron` line.

Open the failed run → `update` job to see the error, then check:

| Message | Likely cause / fix |
|---|---|
| "Could not download the Google Sheet" / "Google returned a web page" | The sheet's sharing changed, the sheet ID secret is wrong, or the service-account key was deleted. |
| "Data tab is missing expected column(s)" / "Could not find a header row" | A column or tab in the sheet was renamed. Rename it back, or update the names in the CONFIGURATION section. |
| Fails in "deploy" with "No artifacts named github-pages were found" | A temporary GitHub problem: the upload worked, but GitHub couldn't find it yet. The workflow retries once after 90 seconds; if both tries fail, the next run usually works (or press **Run workflow**). |
| Fails in "deploy" with another message | Settings → Pages → Source must be **GitHub Actions**. |
| No runs at all for weeks | The schedule was paused. Open Actions → *Update CWQT map* → **Enable workflow**. |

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
| Banner title, button labels, popup wording, legend text | `templates/map.html` |
| How popup titles are written ("Rutgers Boathouse, Raritan River" / "New Brunswick · New Jersey") | `popup_heading` in `cwqt_visualize.py`. The titles come from the Site name, Waterbody, Borough/State and Neighborhood/Town columns on the Information tab. |
| The "See raw data" links in site popups | the `results_sheet_url` column of `data/cwqt/CWQT_Sites_GoogleMyMap.csv`, matched to sites by `site_id`. To use a different file or column, change `SITE_LINKS_FILE` / `SITE_LINKS_COLUMN` in `cwqt_visualize.py`. Sites without a link simply don't show one. |
| The small time-series chart in site popups | `sparkline` in `templates/map.html` |
| Chart descriptions and page text on the charts page | `templates/charts.html` |
| The disclosures on the Data Disclosures & Sources page | `templates/data-sources.html` |
| The source tables on that page | `data/data_sources.csv` (one row per source; edit it on GitHub or in Excel). Dates written as `2025-12-18` show as "December 18, 2025", `2019-07` as "July 2019", and a year stays as is. `[from script]` fills in the CWQT dates (Last Updated = latest sample, Retrieved = the day of the run). A row with only a source name, like "New Jersey green infrastructure coming soon…", shows as a note. When you replace a file in `data/`, update its Last Updated and Retrieved dates here. |
| The logo | Replace `templates/assets/swim-logo.png`. The script trims empty transparent margins automatically, so any version of the logo works. It's used in the banner and in every chart's footer. |
| The browser-tab icon (favicon) | Replace `templates/assets/swim-emblem.png`, ideally a square PNG with a transparent background, 512 px or larger. The script makes all the sizes browsers need (`favicon.ico`, `favicon-32.png`, `apple-touch-icon.png`), so there's nothing to convert. |
| Chart fonts and colors | `templates/assets/fonts/` (Poppins), plus `INK`, `SERIES`, etc. in the CONFIGURATION section of `cwqt_visualize.py`. The footer text on each chart is `CHART_FOOTER`. |
| Basemap choices or the streams overlay | the `BASEMAPS` and `WATERWAYS` lists near the top of the script in `templates/map.html`. `WATERWAYS.minZoom` sets how far in you must zoom before streams appear; each basemap's `streams` says whether choosing it turns the overlay on (Light gray) or off (Streets, Satellite). |
| How close-together sites and labs are spread apart or grouped ("+N") | `SPREAD` in `templates/map.html` (see [Close-together sites and labs](#close-together-sites-and-labs)) |
| How small green infrastructure squares start when zoomed out | each layer's `style.zoom_scale` in `data/layers.json` |
| The text of a layer's "i" box | that layer's `info` in `data/layers.json` (a list of lines; a line starting with `- ` is a bullet, `**text**` is bold). |
| Which waterbodies count as creeks, bays or major rivers in the "recovery after rain" chart | `WATERBODY_GROUPS` and `SITE_GROUP_OVERRIDES` in the CONFIGURATION section of `cwqt_visualize.py` |
| Which green infrastructure types count as vegetated, green-grey or green roofs, and their colors | the `lists` and each layer's `style` in `data/layers.json`. See [Green infrastructure](#green-infrastructure). |
| The feedback email address | the `mailto:` link of the "Provide Feedback" button in `templates/charts.html` and in `templates/data-sources.html` |
| Thresholds, categories, season dates | the CONFIGURATION section of `cwqt_visualize.py` (used by the charts *and* the map) |

Words in double curly braces in the templates (e.g. `{{DATA}}`, `{{N_SITES}}`) are filled in by the
script. Keep them where you want those values to appear.

**Current design** (November 2026), matched to swimmablenyc.org:
- Poppins font, SWIM navy `#092e6e` with square-cornered buttons, SWIM blue `#0d4ab2` links, cream
  `#f7f7f3` page background.
- Light gray basemap with the USGS streams and rivers overlay on top, so narrow waterways like the
  Bronx River stand out. The overlay appears from the ~1-mile zoom level, because USGS labels every
  lake and reservoir at the citywide view. "Streets" and "Satellite" basemaps are also available;
  choosing either turns the streams overlay off (its checkbox can turn it back on), and choosing
  Light gray again turns it back on.
- On phones the legend starts collapsed, button labels shorten, and tap targets are larger.
- CWQT sites are water droplets with a white outline, colored by category. The legend's Enterococcus
  section appears only while "Show sampling sites" is checked, and its title names the layer being
  shown: "Enterococcus Bacteria Levels (2026 results)", "(Latest 30 Days)" or "(2012–2026)" for all
  seasons (an earlier season reads e.g. "(2024 results)"). The category
  labels ("Good: ≤ 35", "Advisory: 35–104", "Poor: > 104") are `CATEGORY_LABELS` in
  `cwqt_visualize.py`, so they read the same on the map and in the chart legends.
- The legend ends with a "Data disclosures & sources" link to `data-sources.html`, which has the
  NJDEP disclaimer, a general data disclaimer, and a table of every data source (layer, source,
  publisher, link, last updated and retrieved dates). It's styled like the charts page.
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
  SWIM logo. The charts page ends with the SWIM emblem.
- Site popups: the title and place, the current category, the geometric mean and most recent result,
  a small chart of every season's geomean (points colored good / advisory / poor), then
  "See time series & rainfall" (the site's PDF) and "See raw data" (the site's results sheet).
- The charts page has "Back to the map" and "Provide Feedback" (emails contact@swimmablenyc.org)
  buttons at the top, and its footer links to this repository. Text in the white boxes on the charts
  and Data Disclosures & Sources pages fills the box's width.
- Charts page order: (1) water quality over time, (2) recent water quality by waterbody,
  (3) rainfall, (4) recovery after rain, (5) green infrastructure installations, (6) the latest 30
  days by waterbody, (7) every site, every season, (8) each site's time series and rainfall.
- The green infrastructure chart uses the same files, categories and finished/pipeline rule as the
  map (the `gi_vegetated` entry and the lists in `data/layers.json`); its colors and settings are the
  `GI_…` values in the CONFIGURATION section of `cwqt_visualize.py`. Its footer names the DEP download
  date (read from the file names) instead of the CWQT "Data through" date.
- Each site's PDF has three pages, all the same size (10.6 × 6.2 in, `SITE_PAGE_IN`; each chart is
  stretched slightly to fill it while its text keeps its size): (1) its seasonal geomean by year, colored by category, for a quick
  read; (2) rainfall: chart 3 for that site alone (geomean and share over the limit by rainfall range,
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
| Green Infrastructure (NYC) | Vegetated Green Infrastructure (finished) | ~1-mile zoom (12) | solid green squares and shapes, darker green border |
| Green Infrastructure (NYC) | Green Roofs (The Nature Conservancy, plus NYC DEP's finished green roofs) | ~1-mile zoom (12) | solid green with a black border: TNC roofs as outlines (squares while too small to see), DEP roofs as squares |
| Green Infrastructure (NYC) | Green-Grey Infrastructure (finished) | ~1-mile zoom (12) | solid grayish-green squares and shapes |
| Green Infrastructure (NYC) | Pipeline Projects (in design or construction, both kinds) | ~1-mile zoom (12) | hollow squares and hatched shapes, dashed outline |
| Disadvantaged Communities | NJ Overburdened Communities | any zoom | black outline, see-through black hatching |
| Disadvantaged Communities | NYS Disadvantaged Communities | any zoom | black outline, see-through black hatching |

The green infrastructure layers appear at the same zoom as the streams overlay. Each layer except Active Labs is off
until someone checks it, and is only downloaded then. Hovering over a lab shows its name; clicking
any feature shows its details (for labs, the `address` if it's filled in, then one row per contact,
from `lab_contacts`, which is written as `Lab Manager: Name; Lab Tech: Name`, then a globe icon and
"Website" link from `website`, if there is one). The flood layers can't
be clicked (so outfalls, sites and other features under them still can); each has an "i" button next
to its checkbox instead, which opens a box explaining the layer. Each point layer is drawn as one picture rather than one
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
  Disclosures section of the Data Disclosures & Sources page lists the same New Jersey areas; that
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
and status, and linking to the Flooding table on the Data Disclosures & Sources page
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
  green-grey (since December 2026), on the map and in the charts page's green infrastructure chart. To move a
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

**Green Roofs.** The `gi_green_roofs` layer combines two sources:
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
| `data/green_infrastructure/` | the DEP green infrastructure download (a dated folder of four files) and The Nature Conservancy's green roofs (`TNC_GreenRoofData2016_20180917.geojson`) |
| `data/disadvantaged_communities/` | NJ Overburdened Communities and NYS Disadvantaged Communities |

File patterns in `layers.json` include the folder (e.g. `flooding/nj_cafe_4ft_*.geojson`). If a file is
put in the wrong folder, the script still finds it (it searches the other folders too).

**How it works.** `data/layers.json` lists each layer: which file(s), which fields go in the popup,
colors, and the zoom level it appears at. On each run the script reads those files and writes small
web-ready copies to `layers/` on the site, keeping only the listed fields, rounding coordinates to
about 1 m and simplifying outlines. Not counting the flood maps, the ~165 MB of raw downloads become about 6.4 MB
(about 1.3 MB compressed, which is how browsers download them); the flood maps add about 15 MB (3.5 MB
compressed), downloaded only when a flood layer is checked.

**Updating a dataset.** Replace the file in its `data/` folder with the new download. File names in
`layers.json` use `*` (e.g. `sewers_stormwater/NYC_Citywide_Outfalls_*.json`), so a newly dated file is picked up
automatically. If two files match, the newest name wins, so delete the old one. Then update the
file's dates in `data/data_sources.csv`.

**Adding a dataset.** Put the file in the matching `data/` folder (or a new one), then copy an existing entry in `data/layers.json` and
edit it. The notes at the top of that file explain each setting, including `where` (split one file
into several layers, as the Active/Historic labs do), `style.icon` (draw an icon instead of a dot),
`style.shape` (`"square"`), `style.hatch`, `style.zoom_scale`, `complete` / `built_date` (see above),
`as_points`, `credit`, `skip_duplicates_of` (see Green Roofs above), and `sources` /
`map` / `format` (several files in one layer, renaming and formatting their fields, as the outfalls
and disadvantaged communities layers do), and `info` (an "i" box, as the flood layers have). Add the new source to `data/data_sources.csv` too. Files must be GeoJSON in
latitude/longitude, like NYC Open Data's GeoJSON exports. Shapefiles and KML files need converting
first, e.g. at <https://mapshaper.org>: drop in the file (for a shapefile, all of its parts: `.shp`,
`.shx`, `.dbf` and `.prj`), then Export → GeoJSON. While there:
- Make sure it's in latitude/longitude. NYC data often comes in State Plane feet; in mapshaper, type
  `-proj wgs84` in the console.
- No need to simplify; the script does that.

---

## Running it on your own computer

```bash
pip install -r requirements.txt

# from a downloaded copy (Google Sheets → File → Download → Microsoft Excel)
python cwqt_visualize.py CWQT_Master_Data_Sheet.xlsx

# or straight from Google Sheets
python cwqt_visualize.py --sheet-id <long code from the sheet's URL>
```

Options:

| Option | Effect |
|---|---|
| `--out FOLDER` | Where outputs go (default `cwqt_outputs/`). |
| `--window-end YYYY-MM-DD` | End date of the 30-day window (default: latest sample). |
| `--average-splits` | Average lab/field splits recorded in Notes with the main result (off by default; see `AVERAGE_SPLITS`). |
| `--ignore-splits` | Use only the main result, even if `AVERAGE_SPLITS` is `True`. |
| `--site-pngs` | Also save each site's three charts as PNGs (`…_geomean.png`, `…_samples.png` and `…_rainfall.png`). |
| `--no-map` | Skip the web pages (map, charts and data sources pages). |

Outputs go to `cwqt_outputs/` (or the `--out` folder). Open `index.html` there in a browser to
preview the portal before publishing.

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

Fixed in October 2026: site 160's (Hackensack) positive longitude, and the 2026 rainfall, which is now
entered, so 2026 has a wet/dry split. The script still checks for both, in case they recur.
