#!/usr/bin/env python3
"""
The Bronx River Alliance's own Enterococcus results (2014 to now), kept up to date in the portal.

The Alliance keeps its results in a Google Sheet, which it updates during the season. Each day, before
the map is built, the workflow runs this script. It downloads the sheet, compares it with the copy in
data/bronx_river_alliance/results.csv, and if anything is new or different:
  - saves the new copy (so the repository always has a backup; Git keeps every earlier version),
  - adds what changed to the top of data/bronx_river_alliance/CHANGE_LOG.md,
  - and `python bronx_river.py --alert` (the workflow's last step) opens a GitHub issue listing it,
    which GitHub emails (see "The daily update" in README.md).
The portal is always built from the stored copy, so if the sheet can't be read, nothing is lost: the
copy is kept, the reason is printed, and an issue is opened. This script never stops the map.

Files in data/bronx_river_alliance/
  results.csv     the stored copy: one row per result, written exactly as in the Alliance's sheet
  sites.csv       which portal site each of the Alliance's site codes is. Edit it to add a site.
  fixes.csv       corrections for known mistakes in the sheet (a mistyped date, a copied column).
                  Each applies only while the sheet still has the mistake.
  CHANGE_LOG.md   every update, newest first
  last_update.json  when the sheet last changed (shown on the Data Sources & Disclosures page)

How the results are combined with the CWQT master sheet (see results_for_portal and
add_partner_results in cwqt_visualize.py)
  - Where the master sheet has a result for the same site and day, the master sheet's is used.
  - Everything else is added: more results at sites the program shares with the Alliance, and the
    Alliance's own sites in Westchester.
  - A result of 0 counts as "<10", the test's detection limit.

    python bronx_river.py                    # check the sheet and update the stored copy
    python bronx_river.py --check            # only report what would change
    python bronx_river.py --xlsx FILE.xlsx   # read a downloaded copy instead of Google Sheets
    python bronx_river.py --force            # accept a sheet with far fewer results than the copy
    python bronx_river.py --alert            # open the GitHub issue (used by the workflow, needs gh)

The sheet is public (view only). If it moves, change SHEET_ID below: the long code in its address.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import pandas as pd

NAME = "Bronx River Alliance"
SHEET_ID = "1YBuakrAXyUro3caw03dicGitl77XSRfGeUW339pICDw"
SHEET_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit?gid=1382434232#gid=1382434232"    # for links
DATA = Path(__file__).resolve().parent / "data"
FOLDER = DATA / "bronx_river_alliance"
RESULTS, SITES, FIXES, CHANGE_LOG, STATE_FILE = (
    FOLDER / f for f in ("results.csv", "sites.csv", "fixes.csv", "CHANGE_LOG.md", "last_update.json"))
REPORT_FILE = Path("bronx_river_report.json")        # this run's changes, for the alert (not committed)
PROBLEMS_FILE = Path("bronx_river_problems.md")      # this run's problem, for the alert (not committed)
PROBLEM_TITLE = "Bronx River Alliance data problem"
NY = ZoneInfo("America/New_York")

# The sheet's layout. Site columns are found by their codes ("BR-SWS-16"), so adding or moving columns
# and rows is fine.
DATA_TAB = "All Sites Data"
PLACES_TAB = "Locations and Coordinates"
CODE = re.compile(r"^BR[-\s]\S+", re.I)
RESULT = re.compile(r"^[<>]?\s*\d[\d,]*(\.\d+)?$")
NOT_A_RESULT = re.compile(r"not\s+(visited|sampled|collected)|^(n/?a|nd|-+|–|—)$", re.I)      # skipped quietly

MAX_REMOVED_SHARE = 0.05     # a sheet that lost more than this share of the stored results isn't used
DETECTION_LIMIT = 10


class SheetProblem(Exception):
    """A reason not to use what was downloaded (the stored copy is kept)."""


# ---- reading the sheet ---------------------------------------------------------------------

def site_code(v) -> str:
    """'BR-WC 10' and 'BR-WC-10' are the same site: 'BR-WC-10'."""
    return re.sub(r"[\s-]+", "-", str(v).replace("\xa0", " ").strip())


def _date_text(v) -> str:
    """A date cell as text: '2026-10-22' for a real date, otherwise exactly what's typed."""
    return f"{v:%Y-%m-%d}" if isinstance(v, datetime) else str(v).strip()


def _result_text(v) -> str:
    """A result cell as text: 243.0 -> '243', 2419.6 -> '2419.6', '< 10' -> '<10'."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(int(v)) if float(v).is_integer() else str(v)
    return re.sub(r"[\s,]", "", str(v))


def read_workbook(source) -> tuple[pd.DataFrame, dict, list[str]]:
    """(results, sites listed in the sheet, things that couldn't be read). `source` is a path or bytes.
    results has the columns date, site_code and result, as text, in the sheet's order."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(source) if isinstance(source, bytes) else source, data_only=True)
    if DATA_TAB not in wb.sheetnames:
        raise SheetProblem(f"the sheet has no \"{DATA_TAB}\" tab (was it renamed?)")
    rows = list(wb[DATA_TAB].iter_rows(values_only=True))
    is_code = lambda v: isinstance(v, str) and bool(CODE.match(v.strip()))
    hdr = next((i for i, r in enumerate(rows[:15]) if sum(map(is_code, r)) >= 3), None)
    if hdr is None:
        raise SheetProblem(f"no row of site codes (BR-…) near the top of the \"{DATA_TAB}\" tab")
    cols = {j: site_code(v) for j, v in enumerate(rows[hdr]) if is_code(v)}
    twice = [c for c, n in Counter(cols.values()).items() if n > 1]
    if twice:
        raise SheetProblem(f"site code(s) {', '.join(twice)} head more than one column")
    date_col = min(cols) - 1 if min(cols) else 0
    out, notes = [], []
    for i, r in enumerate(rows[hdr + 1:], start=hdr + 2):
        when = r[date_col]
        if isinstance(when, str) and when.strip().lower() in ("", "date"):
            when = None
        for j, code in cols.items():
            v = r[j] if j < len(r) else None
            if v is None or str(v).strip() == "" or (isinstance(v, str) and NOT_A_RESULT.search(v.strip())):
                continue
            if when is None:
                if i > hdr + 2 or RESULT.match(_result_text(v)):          # not the row of site names
                    notes.append(f"Row {i} has a result for {code} (\"{v}\") but no date; it isn't used.")
                continue
            text = _result_text(v)
            if not RESULT.match(text):
                notes.append(f"{_date_text(when)}, {code}: \"{v}\" isn't a result the portal can read; it isn't used.")
                continue
            out.append((_date_text(when), code, text))
    df = pd.DataFrame(out, columns=["date", "site_code", "result"])
    dup = df[df.duplicated(["date", "site_code"], keep="first")]
    for r in dup.itertuples():
        notes.append(f"{r.date}, {r.site_code} is in the sheet twice; the first result is used.")
    return df.drop_duplicates(["date", "site_code"]).reset_index(drop=True), _places(wb), notes


def _places(wb) -> dict:
    """{site code: (name, lat, lon)} from the sheet's list of locations, to describe a new site."""
    if PLACES_TAB not in wb.sheetnames:
        return {}
    found = {}
    for r in wb[PLACES_TAB].iter_rows(values_only=True):
        k = next((j for j, v in enumerate(r) if isinstance(v, str) and CODE.match(v.strip())), None)
        if not k:
            continue
        xy = next((m for v in r[k + 1:] if (m := re.search(r"(4[01]\.\d+)\s*,\s*(-7[34]\.\d+)", str(v or "")))), None)
        found[site_code(r[k])] = (str(r[k - 1] or "").strip(), float(xy[1]) if xy else None, float(xy[2]) if xy else None)
    return found


def download(sheet_id: str) -> bytes:
    """The sheet as .xlsx. Works while anyone with the link can view it; if it's ever restricted, share
    it with the service account the master sheet uses."""
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    headers = {"User-Agent": "SWIM-CWQT-data-portal (github.com/SWIMCoalition/CWQT-Data)"}
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if key:
        from google.auth.transport.requests import Request as GRequest
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            json.loads(key), scopes=["https://www.googleapis.com/auth/drive.readonly"])
        creds.refresh(GRequest())
        headers["Authorization"] = f"Bearer {creds.token}"
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=headers), timeout=120) as r:
                body = r.read()
            break
        except (HTTPError, URLError, TimeoutError) as e:
            if attempt == 2 or (isinstance(e, HTTPError) and e.code in (401, 403, 404)):
                code = f"HTTP {e.code}" if isinstance(e, HTTPError) else type(e).__name__
                raise SheetProblem(f"the sheet couldn't be downloaded ({code}). Is it still shared so that "
                                   "anyone with the link can view it?") from None
            time.sleep(10 * (attempt + 1))
    if not body.startswith(b"PK"):       # .xlsx files are zip archives; anything else is a sign-in page
        raise SheetProblem("Google returned a sign-in page instead of the sheet, so it's probably no longer "
                           "shared so that anyone with the link can view it")
    return body


# ---- the stored copy -----------------------------------------------------------------------

def load_results(path: Path = RESULTS) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["date", "site_code", "result"])
    return pd.read_csv(path, dtype=str, keep_default_na=False)[["date", "site_code", "result"]]


def _load_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]


def load_sites() -> dict[str, dict]:
    """{site code: its row in sites.csv}. Codes match whatever their case."""
    return {site_code(r["site_code"]).upper(): r for r in _load_rows(SITES) if r.get("site_code")}


def _any_date(text: str) -> pd.Timestamp:
    """A date written as 2026-10-22, or 10/22/2026 if Excel re-saved the file; NaT if it can't be one."""
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            d = pd.Timestamp(datetime.strptime(text.strip(), fmt))
        except (ValueError, pd.errors.OutOfBoundsDatetime):
            continue
        if 2000 <= d.year <= datetime.now(NY).year + 1:
            return d
    return pd.NaT


def _same_date(a: str, b: str) -> bool:
    return a == b or (pd.notna(_any_date(a)) and _any_date(a) == _any_date(b))


def _number(text: str) -> float:
    return float(re.sub(r"[<>,\s]", "", text))


def results_for_portal() -> tuple[pd.DataFrame, list[dict], list[str]]:
    """The stored results, corrected and ready to use: (results, the Alliance-only sites, notes).
    results has site_id, date, mpn, result (as written) and site_code."""
    raw, sites, notes = load_results(), load_sites(), []
    fixes = _load_rows(FIXES)
    used = [0] * len(fixes)
    rows, unknown = [], Counter()
    for r in raw.itertuples():
        info = sites.get(r.site_code.upper())
        if not info or not info.get("site_id"):
            unknown[r.site_code] += 1
            continue
        day, result, leave_out = r.date, r.result, False
        for i, f in enumerate(fixes):
            if (_same_date(f.get("sheet_date", ""), r.date) or not f.get("sheet_date")) \
                    and (not f.get("site_code") or site_code(f["site_code"]).upper() == r.site_code.upper()) \
                    and (not f.get("if_result") or f["if_result"] == r.result):
                used[i] += 1
                day, result = f.get("use_date") or day, f.get("use_result") or result
                leave_out = leave_out or f.get("leave_out", "").lower() in ("yes", "y", "x", "true")
        when = _any_date(day)
        if leave_out:
            continue
        if pd.isna(when):
            notes.append(f"{r.site_code}: the date \"{r.date}\" can't be read, so its result ({r.result}) isn't used. "
                         f"Add the right date to {FIXES.name}.")
            continue
        mpn = _number(result)
        if mpn < DETECTION_LIMIT:                 # 0 is written for "none found", which is <10 for this test
            mpn, result = float(DETECTION_LIMIT), f"<{DETECTION_LIMIT}"
        rows.append((int(info["site_id"]), when, mpn, result, r.site_code))
    for f, n in zip(fixes, used):
        if not n:
            notes.append(f"The correction for {f.get('sheet_date')} {f.get('site_code')} in {FIXES.name} no longer matches "
                         "anything, so the sheet has probably been corrected. It can be deleted.")
    for c, n in unknown.items():
        notes.append(f"{c} ({n} result{'s' if n != 1 else ''}) isn't in {SITES.name}, so it isn't on the portal yet.")
    own = [s for s in sites.values() if s.get("lat") and s.get("lon") and s.get("site_id")]
    return pd.DataFrame(rows, columns=["site_id", "date", "mpn", "result", "site_code"]), own, notes


# ---- what changed --------------------------------------------------------------------------

@dataclass
class Changes:
    added: list = field(default_factory=list)       # (date, site code, result)
    changed: list = field(default_factory=list)     # (date, site code, was, now)
    removed: list = field(default_factory=list)     # (date, site code, was)
    redated: list = field(default_factory=list)     # (old date, new date, number of results)

    def __bool__(self):
        return bool(self.added or self.changed or self.removed or self.redated)

    def headline(self) -> str:
        """'9 new results, 2 changed'"""
        parts = []
        if self.added:
            parts.append(f"{len(self.added):,} new result{'s' if len(self.added) != 1 else ''}")
        if self.changed:
            parts.append(f"{len(self.changed):,} changed")
        if self.redated:
            parts.append(f"{len(self.redated)} date{'s' if len(self.redated) != 1 else ''} corrected")
        if self.removed:
            parts.append(f"{len(self.removed):,} removed")
        return ", ".join(parts)


def compare(old: pd.DataFrame, new: pd.DataFrame) -> Changes:
    # (Dates are compared as dates, so a results.csv that Excel re-saved with 10/22/2026 still matches)
    key = {d: f"{when:%Y-%m-%d}" if pd.notna(when := _any_date(d)) else d for d in {*old.date, *new.date}}
    a = {(key[r.date], r.site_code): r.result for r in old.itertuples()}
    b = {(key[r.date], r.site_code): r.result for r in new.itertuples()}
    ch = Changes(changed=[(*k, a[k], b[k]) for k in b if k in a and a[k] != b[k]])
    gone, come = [k for k in a if k not in b], [k for k in b if k not in a]
    # A day whose results all moved to another date is a corrected date, not removed and new results
    by_day = lambda keys, src: {d: {c: src[(d, c)] for dd, c in keys if dd == d} for d in dict.fromkeys(k[0] for k in keys)}
    left, right = by_day(gone, a), by_day(come, b)
    for d, res in left.items():
        match = next((e for e, r2 in right.items() if r2 == res), None)
        if match:
            ch.redated.append((d, match, len(res)))
            gone = [k for k in gone if k[0] != d]
            come = [k for k in come if k[0] != match]
            right.pop(match)
    ch.added, ch.removed = [(*k, b[k]) for k in come], [(*k, a[k]) for k in gone]
    return ch


def _day(text: str) -> str:
    d = _any_date(text)
    return f"{d:%b %-d, %Y}" if pd.notna(d) else f"\"{text}\""


def _name(code: str, sites: dict, places: dict) -> str:
    """'Hunts Point Riverside Park (BR-SWS-16)'"""
    info = sites.get(code.upper(), {})
    name = info.get("alliance_name") or places.get(code, ("",))[0]
    return f"{name} ({code})" if name else code


def describe(ch: Changes, sites: dict, places: dict, notes: list[str]) -> list[str]:
    """The changes as Markdown, for the change log and the alert."""
    name = lambda c: _name(c, sites, places)
    out = []

    def table(head, rows):
        out.extend(["", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)])
        out.extend("| " + " | ".join(str(x).replace("|", "\\|") for x in r) + " |" for r in rows)

    if ch.changed:
        out.append(f"**Earlier results that changed ({len(ch.changed)})**")
        table(["Date", "Site", "Was", "Now"], [(_day(d), name(c), was, now) for d, c, was, now in ch.changed])
        out.append("")
    if ch.redated:
        out.append(f"**Dates corrected in the sheet ({len(ch.redated)})**\n")
        out += [f"- {_day(a)} is now {_day(b)} ({n} result{'s' if n != 1 else ''})" for a, b, n in ch.redated] + [""]
    if ch.removed:
        out.append(f"**Results no longer in the sheet ({len(ch.removed)})**")
        table(["Date", "Site", "Was"], [(_day(d), name(c), was) for d, c, was in ch.removed])
        out.append("")
    if ch.added:
        out.append(f"**New results ({len(ch.added):,})**")
        if len(ch.added) <= 60:
            table(["Date", "Site", "Result (MPN / 100 ml)"], [(_day(d), name(c), r) for d, c, r in ch.added])
        else:                    # e.g. the first download: too many to list one by one
            by_site: dict = {}
            for d, c, _ in ch.added:
                by_site.setdefault(c, []).append(_any_date(d))
            rows = []
            for c, ds in by_site.items():
                ds = [d for d in ds if pd.notna(d)]
                rows.append((name(c), len(by_site[c]), f"{min(ds):%b %Y} to {max(ds):%b %Y}" if ds else ""))
            table(["Site", "New results", "Sampled"], rows)
        out.append("")
    if notes:
        out.append("**To check**\n")
        out += [f"- {n}" for n in notes] + [""]
    return out


# ---- the update ----------------------------------------------------------------------------

def _new_site_notes(new: pd.DataFrame, sites: dict, places: dict) -> list[str]:
    notes = []
    for c, n in new.site_code.value_counts().items():
        if c.upper() not in sites:
            nm, lat, lon = places.get(c, ("", None, None))
            where = f" at {lat}, {lon}" if lat else " (its coordinates aren't in the sheet)"
            notes.append(f"**{c}** is a site the portal doesn't know: {nm or 'no name'}{where}. Its {n} result"
                         f"{'s are' if n != 1 else ' is'} saved, but not shown until the site is added to "
                         f"`data/bronx_river_alliance/{SITES.name}`. If it's a CWQT site, only `site_code` and `site_id` are needed.")
    return notes


def _save_state(new: pd.DataFrame, now: datetime):
    days = [d for d in map(_any_date, new.date.unique()) if pd.notna(d)]
    state = {"downloaded": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "last_sample": f"{max(days):%Y-%m-%d}" if days else None, "results": len(new)}
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def last_download() -> str:
    """When the stored copy last changed (YYYY-MM-DD, New York time), for the Data Sources & Disclosures page."""
    try:
        t = json.loads(STATE_FILE.read_text(encoding="utf-8"))["downloaded"]
        return f"{datetime.fromisoformat(t.replace('Z', '+00:00')).astimezone(NY):%Y-%m-%d}"
    except (OSError, ValueError, KeyError):
        return ""


def _add_to_change_log(headline: str, lines: list[str], now: datetime):
    head = ("# Bronx River Alliance results: change log\n\n"
            "Written by bronx_river.py each time the Alliance's sheet changes (newest first). "
            "Earlier copies of results.csv are in this repository's history.\n")
    body = CHANGE_LOG.read_text(encoding="utf-8").split("\n", 3)[-1] if CHANGE_LOG.exists() else ""
    entry = f"\n## {now.astimezone(NY):%B %-d, %Y}: {headline}\n\n" + "\n".join(lines).rstrip() + "\n"
    CHANGE_LOG.write_text(head + entry + body, encoding="utf-8")


def update(source=None, check_only: bool = False, force: bool = False) -> Changes:
    """Compare the sheet (or a downloaded copy) with the stored results and save what's new."""
    if source is None:
        source = download(SHEET_ID)
    new, places, notes = read_workbook(source)
    old = load_results()
    if not len(new):
        raise SheetProblem("the sheet has no results the portal can read")
    ch, sites = compare(old, new), load_sites()
    if len(old) and len(ch.removed) > max(20, MAX_REMOVED_SHARE * len(old)) and not force:
        raise SheetProblem(f"{len(ch.removed):,} of the {len(old):,} stored results are no longer in the sheet. That's too "
                           "many to be a correction, so the stored copy is kept. If the Alliance meant to remove them, "
                           "run `python bronx_river.py --force` and commit the result")
    if not ch:
        print(f"  {NAME}: no change ({len(old):,} results, up to {old.date.map(_any_date).max():%b %-d, %Y})")
        return ch
    print(f"  {NAME}: {ch.headline()}")
    if check_only:
        return ch
    now = datetime.now(timezone.utc)
    lines = describe(ch, sites, places, notes + _new_site_notes(new, sites, places))
    FOLDER.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS.with_suffix(".csv.part")
    new.to_csv(tmp, index=False, lineterminator="\n")
    tmp.replace(RESULTS)
    _save_state(new, now)
    _add_to_change_log(ch.headline(), lines, now)
    keys = [[f"{_any_date(d):%Y-%m-%d}", c] for d, c, *_ in ch.added + ch.changed if pd.notna(_any_date(d))]
    REPORT_FILE.write_text(json.dumps({"headline": ch.headline(), "lines": lines, "keys": keys}), encoding="utf-8")
    return ch


# ---- the alert (a GitHub issue, which GitHub emails) ---------------------------------------

OVERLAPS_FILE = Path("build/tables/bronx_river_alliance_overlaps.csv")     # written by cwqt_visualize.py


def _disagreements(keys: list) -> list[str]:
    """This run's new or changed results that differ from the master sheet's for the same site and day."""
    want = {tuple(k) for k in keys}
    rows = [r for r in _load_rows(OVERLAPS_FILE) if (r.get("date"), r.get("site_code")) in want and r.get("same") == "no"]
    if not rows:
        return []
    return ["**Different from the CWQT master sheet**", "",
            "The master sheet already has a result for these sites and days. The portal shows the master sheet's.", "",
            "| Date | Site | Alliance | Master sheet |", "|---|---|---|---|",
            *[f"| {_day(r['date'])} | {r['site']} | {r['alliance_result']} | {r['master_result']} |" for r in rows], ""]


def send_alert():
    from refresh_data import _gh, _open_issue
    server, repo = os.environ.get("GITHUB_SERVER_URL", "https://github.com"), os.environ.get("GITHUB_REPOSITORY", "")
    run_url = f"{server}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    today = datetime.now(NY)
    built = os.environ.get("BUILD_OUTCOME", "success") == "success"
    if REPORT_FILE.exists():
        rep = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
        folder = f"{server}/{repo}/blob/main/data/bronx_river_alliance"
        body = [f"The {NAME}'s sheet changed. Here's what the daily update found on {today:%B %-d, %Y}.", ""]
        if not built:
            body += ["> **The map build failed after this, so the new copy wasn't saved or published.** The next run "
                     f"will try again. [See the run's log]({run_url}).", ""]
        body += rep["lines"] + _disagreements(rep["keys"])
        body += ["---", f"The new copy is in [results.csv]({folder}/results.csv), and every update is listed in "
                        f"[CHANGE_LOG.md]({folder}/CHANGE_LOG.md). Where the CWQT master sheet has a result for the same site "
                        f"and day, the portal uses the master sheet's. [Run log]({run_url}).", "",
                 "_Sent automatically by the daily map update. Close this issue once you've read it._"]
        _open_issue(f"{NAME} data: {rep['headline']} ({today:%b %-d, %Y})", "\n".join(body))
    else:
        print(f"  {NAME}: nothing to report")
    if PROBLEMS_FILE.exists():
        existing = _gh("issue", "list", "--state", "open", "--search", f'in:title "{PROBLEM_TITLE}"',
                       "--json", "number", "--jq", "length")
        if existing.returncode == 0 and existing.stdout.strip() not in ("", "0"):
            print(f"  an open '{PROBLEM_TITLE}' issue already exists; not opening another")
            return
        _open_issue(PROBLEM_TITLE, "\n".join([
            f"The daily update on {today:%B %-d, %Y} couldn't use the {NAME}'s sheet, so the portal keeps the "
            "results it already has:", "", PROBLEMS_FILE.read_text(encoding="utf-8"),
            "A one-off problem fixes itself on the next run. If it keeps happening, see \"If the Bronx River Alliance "
            f"update fails\" in README.md. [Run log]({run_url}).", "",
            "_Sent automatically by the daily map update. Close this issue once it's resolved; "
            "a new one opens if the problem comes back._"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=f"Keep the {NAME}'s Enterococcus results up to date.")
    ap.add_argument("--xlsx", type=Path, help="read a downloaded copy of the sheet instead of Google Sheets")
    ap.add_argument("--check", action="store_true", help="only report what would change")
    ap.add_argument("--force", action="store_true", help="accept a sheet with far fewer results than the stored copy")
    ap.add_argument("--alert", action="store_true", help="open a GitHub issue about this run's changes or problem")
    args = ap.parse_args()
    if args.alert:
        send_alert()
        return 0
    for f in (REPORT_FILE, PROBLEMS_FILE):       # from an earlier run on this computer
        f.unlink(missing_ok=True)
    try:
        update(args.xlsx, args.check, args.force)
    except Exception as e:                       # never stop the build: keep the stored copy and say why
        why = str(e) if isinstance(e, SheetProblem) else f"{type(e).__name__}: {e}"
        why = why[:1].upper() + why[1:] + ("" if why.endswith(("?", ".")) else ".")
        print(f"  WARNING {NAME}: {why} Keeping the stored copy.")
        PROBLEMS_FILE.write_text(f"- {why}\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
