#!/usr/bin/env python3
"""
Refresh the data files in data/ whose publishers update them often, so the map stays current
without anyone downloading them by hand. Run by the daily GitHub workflow before the map is built.

  - Rutgers Cooperative Extension Water Resources Program's Green Infrastructure Project Database
    (an ArcGIS feature service) -> data/green_infrastructure/rutgers_nj_gi.geojson
  - NYC DEP's green infrastructure (four NYC Open Data datasets) ->
    data/green_infrastructure/NYC_Green_Infrastructure_(All_Features)_YYYY.MM.DD/
        DEP_Green_Infrastructure_(<layer>)_YYYYMMDD.json

For each source it asks the publisher when the data last changed. Only if that is newer than the
copy in the repository (recorded in data/refresh_state.json) does it download a new copy, check it,
move the old copy into data/green_infrastructure/Old/ (dated by when its publisher last changed it),
put the new one in its place and update the source's dates in data/data_sources.csv. Otherwise the
existing copy is used. If anything goes wrong (the site is down, the download looks wrong), the
existing copy is kept and a warning is printed; this script never stops the map from being built.

Each new copy is compared with the old one (new, removed and changed records), and the comparison is
added to the top of data/green_infrastructure/Old/CHANGE_LOG.md and written to refresh_report.md.
Problems are written to refresh_problems.md. The daily workflow then runs `refresh_data.py --alert`,
which opens a GitHub issue from those files; GitHub emails it to whoever watches the repository (or
is assigned, see the CWQT_ALERT_ASSIGNEES variable in README.md).

    python refresh_data.py            # check and download what changed
    python refresh_data.py --force    # download everything, even if unchanged
    python refresh_data.py --check    # only report what would be downloaded
    python refresh_data.py --alert    # open the GitHub issue (used by the workflow, needs gh)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

DATA = Path(__file__).resolve().parent / "data"
STATE_FILE = DATA / "refresh_state.json"
OLD = DATA / "green_infrastructure" / "Old"          # earlier copies, kept in the repository
CHANGE_LOG = OLD / "CHANGE_LOG.md"
REPORT_FILE = Path("refresh_report.md")              # this run's changes, for the alert (not committed)
PROBLEMS_FILE = Path("refresh_problems.md")          # this run's problems, for the alert (not committed)
PROBLEM_TITLE = "Green infrastructure refresh problem"
SOURCES_CSV = DATA / "data_sources.csv"
NY = ZoneInfo("America/New_York")
HEADERS = {"User-Agent": "SWIM-CWQT-data-portal (github.com/SWIMCoalition/CWQT-Data)"}

# A new download with fewer than this share of the previous copy's features is assumed to be a
# problem at the publisher's end (a half-finished update, an empty layer) and is not used.
MIN_SHARE_OF_PREVIOUS = 0.5

RUTGERS = {
    "key": "rutgers_gi",
    "name": "Rutgers green infrastructure",
    "layer": "https://services1.arcgis.com/ze0XBzU1FXj94DJq/ArcGIS/rest/services/"
             "RCE_Water_Resources_Program_Green_Infrastructure_Projects_WFL1/FeatureServer/0",
    "file": DATA / "green_infrastructure" / "rutgers_nj_gi.geojson",
    "required_fields": ["Project_Name", "LID_Practice", "City"],
    "csv_link": "ee423a5dd90b4ac9915162bf81054a7e",   # its row in data_sources.csv
    # for the change report: how records are matched between copies, and how they're named
    "id_fields": ["OBJECTID"],
    "fallback_id_fields": ["Project_Name", "LID_Practice", "Street_1", "City"],
    "label": ["LID_Practice", "Project_Name", "City"],
    "tally": ["LID_Practice", "City"],
    "record": "project",
}

NYC_GI = {
    "key": "nyc_dep_gi",
    "name": "NYC DEP green infrastructure",
    "domain": "https://data.cityofnewyork.us",
    # NYC Open Data dataset ID -> the layer name used in the file names
    "datasets": {
        "df32-vzax": "Point_Layer",
        "n7f2-dyvt": "Porous_Pavement_Right_of_Way_Practices",
        "drep-uzs7": "Medians",
        "fm4z-qud6": "Regulated_Projects",
    },
    "folder": DATA / "green_infrastructure",
    "folder_name": "NYC_Green_Infrastructure_(All_Features)_{d:%Y.%m.%d}",
    "file_name": "DEP_Green_Infrastructure_({layer})_{d:%Y%m%d}.json",
    "required_fields": ["asset_type", "status"],
    "csv_link": "h3ce-uahi",
    "id_fields": ["asset_id", "gi_id"],
    "fallback_id_fields": None,
    "label": ["asset_type", "status", "project_na", "borough"],
    "tally": ["status", "asset_type", "borough"],
    "record": "feature",
}


# ---- small helpers ------------------------------------------------------------------------

def get_json(url: str, params: dict | None = None, tries: int = 3):
    """GET a JSON answer, retrying a couple of times on network hiccups."""
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(v) -> datetime | None:
    if not v:
        return None
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def write_geojson(path: Path, features: list):
    """Write features as compact GeoJSON (written to a temporary name first, then swapped in,
    so a failed write never leaves a half-written file behind)."""
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps({"type": "FeatureCollection",
                               "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
                               "features": features},
                              separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def count_features(path: Path) -> int | None:
    try:
        return len(json.loads(path.read_text(encoding="utf-8")).get("features", []))
    except (OSError, ValueError):
        return None


def check_download(name: str, features: list, expected: int | None, previous: int | None,
                   required: list[str]) -> str | None:
    """A reason not to use a download, or None if it looks right."""
    if not features:
        return "the download has no features"
    if expected is not None and len(features) != expected:
        return f"the download has {len(features):,} features but the publisher reports {expected:,}"
    if previous and len(features) < MIN_SHARE_OF_PREVIOUS * previous:
        return (f"the download has {len(features):,} features, far fewer than the {previous:,} in the "
                f"current copy (possibly a problem at the publisher's end)")
    fields = set().union(*((f.get("properties") or {}).keys() for f in features[:50]))
    missing = [k for k in required if k not in fields]
    if missing:
        return f"the download is missing expected field(s) {', '.join(missing)} (did the publisher rename them?)"
    return None


def update_sources_csv(link_part: str, last_updated: datetime, retrieved: datetime):
    """Set Last Updated and Retrieved on the data_sources.csv row whose link contains link_part."""
    if not SOURCES_CSV.exists():
        return
    raw = SOURCES_CSV.read_text(encoding="utf-8-sig")
    nl = "\r\n" if "\r\n" in raw else "\n"
    rows = list(csv.reader(raw.splitlines()))
    if not rows:
        return
    hdr = rows[0]
    try:
        i_link, i_upd, i_ret = hdr.index("link"), hdr.index("last_updated"), hdr.index("retrieved")
    except ValueError:
        print("  warning: data_sources.csv doesn't have link / last_updated / retrieved columns; dates not updated")
        return
    hit = False
    for r in rows[1:]:
        if len(r) > i_link and link_part in r[i_link]:
            r[i_upd] = f"{last_updated.astimezone(NY):%Y-%m-%d}"
            r[i_ret] = f"{retrieved.astimezone(NY):%Y-%m-%d}"
            hit = True
    if not hit:
        print(f"  warning: no row in data_sources.csv has a link containing {link_part}; dates not updated")
        return
    buf = io.StringIO()
    csv.writer(buf, lineterminator=nl).writerows(rows)
    SOURCES_CSV.write_text(buf.getvalue(), encoding="utf-8")


def move_to_old(path: Path, name: str) -> Path | None:
    """Move an earlier copy (a file or a folder) into data/green_infrastructure/Old/ as name."""
    if not path.exists():
        return None
    OLD.mkdir(parents=True, exist_ok=True)
    dest, n = OLD / name, 2
    while dest.exists():
        stem, dot, ext = name.partition(".")
        dest, n = OLD / f"{stem}_{n}{dot}{ext}", n + 1
    shutil.move(str(path), str(dest))
    print(f"  moved the earlier copy to {dest.relative_to(DATA.parent)}")
    return dest


def read_features(path: Path) -> list:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("features", [])
    except (OSError, ValueError):
        return []


# ---- change report -----------------------------------------------------------------------

def _val(v):
    """A property value as comparable text ("" for blank); 12.0 and "12" compare equal."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _first_xy(geom):
    c = (geom or {}).get("coordinates")
    while isinstance(c, list) and c and isinstance(c[0], list):
        c = c[0]
    return (round(float(c[0]), 5), round(float(c[1]), 5)) if isinstance(c, list) and len(c) >= 2 else None


def _keyed(features: list, id_fields: list) -> dict:
    """{key: feature}, keyed on id_fields; where those repeat (NYC DEP's Regulated Projects reuse
    asset IDs), the first coordinate is added, then a counter."""
    base = [tuple(_val((f.get("properties") or {}).get(k)).lower() for k in id_fields) for f in features]
    counts = Counter(base)
    out, seen = {}, Counter()
    for f, k in zip(features, base):
        if counts[k] > 1:
            k = k + (_first_xy(f.get("geometry")),)
        seen[k] += 1
        out[k + ((seen[k],) if seen[k] > 1 else ())] = f
    return out


def _metres(a, b) -> float:
    if not a or not b:
        return 0.0 if a == b else math.inf
    dx = (a[0] - b[0]) * 111_320 * math.cos(math.radians(a[1]))
    return math.hypot(dx, (a[1] - b[1]) * 110_540)


def _label(f, fields) -> str:
    p = f.get("properties") or {}
    return " · ".join(v for v in (_val(p.get(k)) for k in fields) if v) or "(no name)"


def compare(old: list, new: list, src: dict, title: str) -> list[str]:
    """Markdown lines describing what changed between two copies of a layer."""
    keys = src["id_fields"]
    a, b = _keyed(old, keys), _keyed(new, keys)
    fb = src.get("fallback_id_fields")
    if fb and old and len(a.keys() & b.keys()) < 0.5 * min(len(a), len(b)):
        a, b = _keyed(old, fb), _keyed(new, fb)      # IDs were renumbered: match on name and place
    added = [b[k] for k in b.keys() - a.keys()]
    removed = [a[k] for k in a.keys() - b.keys()]
    field_changes, examples, n_changed = Counter(), [], 0
    transitions = {k: Counter() for k in src["tally"]}
    for k in a.keys() & b.keys():
        pa, pb = a[k].get("properties") or {}, b[k].get("properties") or {}
        diff = [f for f in sorted(set(pa) | set(pb))
                if not f.startswith(":") and _val(pa.get(f)) != _val(pb.get(f))]
        moved = _metres(_first_xy(a[k].get("geometry")), _first_xy(b[k].get("geometry")))
        if moved > 10:
            diff.append("location")
        if not diff:
            continue
        n_changed += 1
        field_changes.update(diff)
        for f in diff:
            if f in transitions:
                transitions[f][f"{_val(pa.get(f)) or '(blank)'} → {_val(pb.get(f)) or '(blank)'}"] += 1
        if len(examples) < 15:
            parts = [f"location moved {moved:,.0f} m" if f == "location" else
                     f"{f}: “{_val(pa.get(f)) or '(blank)'}” → “{_val(pb.get(f)) or '(blank)'}”" for f in diff[:4]]
            more = f" and {len(diff) - 4} more fields" if len(diff) > 4 else ""
            examples.append(f"- {_label(b[k], src['label'])}: " + "; ".join(parts) + more)
    rec = src["record"]
    lines = [f"**{title}:** {len(old):,} → {len(new):,} {rec}s "
             f"({len(added):,} new, {len(removed):,} removed, {n_changed:,} changed)"]

    def listing(feats, heading):
        if not feats:
            return
        lines.append(f"\n{heading} ({len(feats):,}):")
        if len(feats) <= 25:
            lines.extend(f"- {_label(f, src['label'])}" for f in sorted(feats, key=lambda f: _label(f, src["label"])))
        else:
            for t in src["tally"]:
                c = Counter(_val((f.get("properties") or {}).get(t)) or "(blank)" for f in feats)
                lines.append(f"- by {t}: " + ", ".join(f"{v} {n:,}" for v, n in c.most_common(8))
                             + (f", {len(c) - 8} other{'s' if len(c) > 9 else ''}" if len(c) > 8 else ""))
    listing(added, f"New {rec}s")
    listing(removed, f"Removed {rec}s")
    if n_changed:
        lines.append(f"\nChanged {rec}s ({n_changed:,}), by field: "
                     + ", ".join(f"{f} {n:,}" for f, n in field_changes.most_common(12)))
        for f, c in transitions.items():
            if c:
                lines.append(f"- {f}: " + "; ".join(f"{t} ({n:,})" for t, n in c.most_common(6))
                             + (f"; {len(c) - 6} other changes" if len(c) > 6 else ""))
        if n_changed <= 25:
            lines.append("")
            lines.extend(examples)
    return lines


# ---- Rutgers (ArcGIS feature service) -----------------------------------------------------

def refresh_rutgers(state: dict, force: bool, check_only: bool) -> str | None:
    src, now = RUTGERS, datetime.now(timezone.utc)
    info = get_json(src["layer"], {"f": "json"})
    edit = (info.get("editingInfo") or {})
    ms = edit.get("dataLastEditDate") or edit.get("lastEditDate")
    if not ms:
        print(f"  {src['name']}: the service doesn't say when it was last edited; downloading to be safe")
        published = now
    else:
        # whole seconds, as recorded in refresh_state.json (so an unchanged layer compares equal)
        published = datetime.fromtimestamp(ms // 1000, timezone.utc)
    st = state.get(src["key"], {})
    have = parse_ts(st.get("publisher_updated"))
    copy = (f"the copy in data/ is from the edit of {have.astimezone(NY):%b %-d, %Y %-I:%M %p}" if have
            else "no record of when the copy in data/ was made")
    print(f"  {src['name']}: last edited {published.astimezone(NY):%b %-d, %Y %-I:%M %p} (New York time); {copy}")
    if have and published <= have and not force:
        print(f"  {src['name']}: no change, keeping the existing copy")
        return None
    if check_only:
        print(f"  {src['name']}: would download a new copy")
        return None

    expected = get_json(src["layer"] + "/query", {"where": "1=1", "returnCountOnly": "true", "f": "json"}).get("count")
    page = int(info.get("maxRecordCount") or 1000)
    features, offset = [], 0
    while True:
        d = get_json(src["layer"] + "/query", {
            "where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
            "orderByFields": info.get("objectIdField") or "OBJECTID",
            "resultOffset": offset, "resultRecordCount": page})
        batch = d.get("features", [])
        features += batch
        offset += len(batch)
        exceeded = d.get("exceededTransferLimit") or (d.get("properties") or {}).get("exceededTransferLimit")
        if not batch or not exceeded:
            break
    problem = check_download(src["name"], features, expected, count_features(src["file"]), src["required_fields"])
    if problem:
        raise DownloadProblem(problem)
    old = read_features(src["file"])
    stamp = have.astimezone(NY) if have else datetime.fromtimestamp(src["file"].stat().st_mtime, NY) \
        if src["file"].exists() else None
    if stamp:
        move_to_old(src["file"], f"{src['file'].stem}_{stamp:%Y%m%d}{src['file'].suffix}")
    write_geojson(src["file"], features)
    report = [f"### {src['name'].capitalize()}",
              f"Rutgers last edited its data on {published.astimezone(NY):%B %-d, %Y}"
              + (f" (the copy replaced was from {have.astimezone(NY):%B %-d, %Y})." if have else "."),
              "", *compare(old, features, src, "Rutgers projects"),
              "", "Only projects in the portal's counties and towns appear on the map."]
    state[src["key"]] = {"publisher_updated": iso(published), "downloaded": iso(now), "features": len(features)}
    update_sources_csv(src["csv_link"], published, now)
    print(f"  {src['name']}: downloaded {len(features):,} projects -> {src['file'].relative_to(DATA.parent)}")
    return f"Rutgers green infrastructure ({len(features)} projects)", report


# ---- NYC DEP (NYC Open Data / Socrata) ----------------------------------------------------

def refresh_nyc_gi(state: dict, force: bool, check_only: bool) -> str | None:
    src, now = NYC_GI, datetime.now(timezone.utc)
    st = state.get(src["key"], {})
    have = st.get("publisher_updated", {})
    published, changed = {}, []
    for ds, layer in src["datasets"].items():
        meta = get_json(f"{src['domain']}/api/views/metadata/v1/{ds}")
        published[ds] = parse_ts(meta.get("dataUpdatedAt")) or now
        h = parse_ts(have.get(ds))
        if force or h is None or published[ds] > h:
            changed.append(layer)
    newest = max(published.values())
    print(f"  {src['name']}: last updated {newest.astimezone(NY):%b %-d, %Y} by DEP; "
          + (f"changed since the copy in data/: {', '.join(changed)}" if changed else "no change"))
    if not changed:
        return None
    if check_only:
        print(f"  {src['name']}: would download a new copy of all four layers")
        return None

    # Download all four layers (they're published together), check each, then swap the folder.
    today = now.astimezone(NY)
    old_folders = sorted(src["folder"].glob("NYC_Green_Infrastructure_*"))
    old_counts, old_files = {}, {}
    for f in old_folders:
        for layer in src["datasets"].values():
            for p in f.glob(f"DEP_Green_Infrastructure_({layer})_*.json"):
                old_counts[layer], old_files[layer] = count_features(p), p
    downloads = {}
    for ds, layer in src["datasets"].items():
        expected = int(get_json(f"{src['domain']}/resource/{ds}.json", {"$select": "count(*)"})[0]["count"])
        features, offset, page = [], 0, 20000
        while True:
            d = get_json(f"{src['domain']}/resource/{ds}.geojson",
                         {"$limit": page, "$offset": offset, "$order": ":id"})
            batch = d.get("features", [])
            features += batch
            offset += len(batch)
            if len(batch) < page:
                break
        problem = check_download(f"{src['name']} ({layer})", features, expected,
                                 old_counts.get(layer), src["required_fields"])
        if problem:
            raise DownloadProblem(f"{layer}: {problem} (the existing copy of all four layers is kept)")
        downloads[layer] = features
    new_folder = src["folder"] / src["folder_name"].format(d=today)
    tmp = new_folder.with_name(new_folder.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for layer, features in downloads.items():
        write_geojson(tmp / src["file_name"].format(layer=layer, d=today), features)
    try:
        old_date = f"{datetime.strptime(old_folders[-1].name.rsplit('_', 1)[-1], '%Y.%m.%d'):%B %-d, %Y}"
    except (IndexError, ValueError):
        old_date = None
    report = [f"### {src['name']}",
              f"DEP last updated its data on {newest.astimezone(NY):%B %-d, %Y}"
              + (f" (the copy replaced was downloaded {old_date})." if old_date else ".")]
    for ds, layer in src["datasets"].items():
        report += ["", *compare(read_features(old_files[layer]) if layer in old_files else [],
                                downloads[layer], src, layer.replace("_", " "))]
    for f in old_folders:                 # earlier copies go to Old/
        move_to_old(f, f.name)
    tmp.replace(new_folder)
    state[src["key"]] = {"publisher_updated": {ds: iso(t) for ds, t in published.items()},
                         "downloaded": iso(now),
                         "features": {layer: len(f) for layer, f in downloads.items()}}
    update_sources_csv(src["csv_link"], newest, now)
    total = sum(len(f) for f in downloads.values())
    print(f"  {src['name']}: downloaded {total:,} features -> {new_folder.relative_to(DATA.parent)}")
    return f"NYC DEP green infrastructure ({total:,} features)", report


class DownloadProblem(Exception):
    """A download that failed its checks (the existing copy is kept)."""


def add_to_change_log(report: list[str], when: datetime):
    OLD.mkdir(parents=True, exist_ok=True)
    head = ("# Green infrastructure data: change log\n\n"
            "Written by refresh_data.py each time it downloads a new copy of a layer (newest first). "
            "The copies replaced are in this folder.\n")
    body = CHANGE_LOG.read_text(encoding="utf-8").split("\n", 3)[-1] if CHANGE_LOG.exists() else ""
    entry = f"\n## {when.astimezone(NY):%B %-d, %Y}\n\n" + "\n".join(report).replace("### ", "#### ") + "\n"
    CHANGE_LOG.write_text(head + entry + body, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--force", action="store_true", help="download everything, even if unchanged")
    ap.add_argument("--check", action="store_true", help="only report what would be downloaded")
    ap.add_argument("--alert", action="store_true",
                    help="open a GitHub issue about this run's downloads and problems (used by the workflow)")
    args = ap.parse_args()
    if args.alert:
        return send_alert()
    state = load_state()
    refreshed, report, problems = [], [], []
    for fn, name in ((refresh_rutgers, RUTGERS["name"]), (refresh_nyc_gi, NYC_GI["name"])):
        try:
            done = fn(state, args.force, args.check)
            if done:
                refreshed.append(done[0])
                report += ([""] if report else []) + done[1]
                save_state(state)
        except Exception as e:      # never stop the build: keep the existing copy and say why
            why = str(e) if isinstance(e, DownloadProblem) else f"{type(e).__name__}: {e}"
            print(f"  WARNING {name}: {why}. Keeping the existing copy.")
            problems.append(f"- **{name}:** {why}")
    if refreshed:
        Path("refresh_summary.txt").write_text("; ".join(refreshed), encoding="utf-8")
        add_to_change_log(report, datetime.now(timezone.utc))
        REPORT_FILE.write_text("\n".join(report) + "\n", encoding="utf-8")
    if problems:
        PROBLEMS_FILE.write_text("\n".join(problems) + "\n", encoding="utf-8")
    print("Refreshed: " + ("; ".join(refreshed) if refreshed else "nothing (all copies current)"))


# ---- the alert (a GitHub issue, which GitHub emails) --------------------------------------

def _map_counts() -> list[str]:
    """The green infrastructure layer totals from this run's build log, if there is one."""
    try:
        log = Path("build.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for name, n in re.findall(r"layer '([^']+)': ([\d,]+) features from", log):
        if any(w in name for w in ("Green", "Pipeline", "Vegetated")):
            out.append(f"- {name}: {n}")
    return out


def _gh(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True)


def _open_issue(title: str, body: str):
    body = body if len(body) < 60_000 else body[:60_000] + "\n\n…(cut short; see CHANGE_LOG.md)"
    assignees = [a.strip().lstrip("@") for a in os.environ.get("ASSIGNEES", "").split(",") if a.strip()]
    cmd = ["issue", "create", "--title", title, "--body", body]
    r = _gh(*cmd, *[x for a in assignees for x in ("--assignee", a)])
    if r.returncode and assignees:           # e.g. a misspelled username: open it unassigned
        print(f"  couldn't assign the issue to {', '.join(assignees)} ({r.stderr.strip()}); opening it unassigned")
        r = _gh(*cmd)
    print(f"  {'opened ' + r.stdout.strip() if r.returncode == 0 else 'could not open the issue: ' + r.stderr.strip()}")


def send_alert():
    server, repo = os.environ.get("GITHUB_SERVER_URL", "https://github.com"), os.environ.get("GITHUB_REPOSITORY", "")
    run_url = f"{server}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    built = os.environ.get("BUILD_OUTCOME", "success") == "success"
    today = datetime.now(NY)
    if REPORT_FILE.exists():
        report = REPORT_FILE.read_text(encoding="utf-8")
        what = " and ".join(h.replace(" green infrastructure", "")
                            for h in re.findall(r"^### (.+)$", report, re.M)) or "green infrastructure"
        body = [f"The daily update downloaded a new copy of the {what} green infrastructure data on "
                f"{today:%B %-d, %Y}. Here's what changed.", ""]
        if not built:
            body += ["> **The map build failed after this download, so the new copy was not saved or published** "
                     "(the map still shows the earlier copy). The next run will try again. "
                     f"[See the run's log]({run_url}).", ""]
        body += [report]
        counts = _map_counts()
        if counts and built:
            body += ["### On the map now", *counts, ""]
        body += ["---",
                 f"The earlier copy is in [data/green_infrastructure/Old]({server}/{repo}/tree/main/data/green_infrastructure/Old), "
                 f"and every update is listed in its [CHANGE_LOG.md]({server}/{repo}/blob/main/data/green_infrastructure/Old/CHANGE_LOG.md). "
                 f"[Run log]({run_url}).",
                 "",
                 "_Sent automatically by the daily map update. Close this issue once you've read it._"]
        _open_issue(f"New green infrastructure data: {what} ({today:%b %-d, %Y})", "\n".join(body))
    if PROBLEMS_FILE.exists():
        existing = _gh("issue", "list", "--state", "open", "--search", f'in:title "{PROBLEM_TITLE}"',
                       "--json", "number", "--jq", "length")
        if existing.returncode == 0 and existing.stdout.strip() not in ("", "0"):
            print(f"  an open '{PROBLEM_TITLE}' issue already exists; not opening another")
            return
        body = [f"The daily update on {today:%B %-d, %Y} couldn't refresh this data, so the map keeps using "
                "the existing copy:", "", PROBLEMS_FILE.read_text(encoding="utf-8"),
                "A one-off problem (a site that was briefly down) fixes itself on the next run. If it keeps "
                "happening, the publisher may have moved or changed the data; see \"If a refresh fails\" in README.md. "
                f"[Run log]({run_url}).", "",
                "_Sent automatically by the daily map update. Close this issue once it's resolved; "
                "a new one opens if the problem comes back._"]
        _open_issue(PROBLEM_TITLE, "\n".join(body))


if __name__ == "__main__":
    sys.exit(main())
