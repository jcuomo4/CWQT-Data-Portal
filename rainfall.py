#!/usr/bin/env python3
"""
Rainfall near each CWQT site, from PRISM (PRISM Group, Oregon State University).

cwqt_visualize.py calls update() on every run. For each sample in the sheet it makes sure
data/rainfall/prism_rainfall_by_sample.csv has the rain that fell at that site's location over the
seven days before the sample, downloading only what's missing. Everything already downloaded is
reused, so a normal run makes no requests at all, and the week after a sampling day makes about one
per site.

Where the numbers come from
  PRISM estimates daily rainfall on an ~800 m grid from rain gauges and radar. The values are read
  one grid cell at a time from the Iowa Environmental Mesonet's copy of PRISM (Iowa State
  University), because PRISM's own download service only sends files of the whole country:
      https://mesonet.agron.iastate.edu/json/prism.py?help

What a "day" is
  PRISM's day is the 24 hours ENDING at 12:00 UTC on that date: 8am in New York during daylight
  saving time (the whole sampling season), 7am in winter. So the sampling date's value is the rain
  from 8am the day before to 8am on sampling day, and three days add up to the 72 hours ending at 8am
  on sampling day. Rain that falls after that, most of it after the sample was taken, isn't counted.

When values change
  A day's value appears about two days later. PRISM then revises it for up to six months, as more
  gauges report, and the Mesonet reloads it 7, 60 and 365 days after the day. Each sample's rain is
  downloaded again just after each of those (REFRESH_AFTER_DAYS), then left alone for good.

If something goes wrong
  This never stops the map from being built. Values already in the file are kept, samples without
  PRISM rain use the sheet's Central Park columns until it's available, and the reason is printed. If
  samples are still missing PRISM rain ALERT_AFTER_DAYS after they were taken, the reason is also
  written to rainfall_problems.md, and `python rainfall.py --alert` (the daily workflow) opens a
  GitHub issue about it.

    python rainfall.py SHEET.xlsx            # download what's missing (cwqt_visualize.py does this itself)
    python rainfall.py SHEET.xlsx --check    # only report what would be downloaded
    python rainfall.py SHEET.xlsx --force    # download every sample's rain again
    python rainfall.py --test                # ask the service for one stored value and compare it
    python rainfall.py --alert               # open the GitHub issue (used by the workflow, needs gh)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import pandas as pd

STORE = Path(__file__).resolve().parent / "data" / "rainfall" / "prism_rainfall_by_sample.csv"
SERVICE = "https://mesonet.agron.iastate.edu/json/prism.py"
HEADERS = {"User-Agent": "SWIM-CWQT-data-portal (github.com/SWIMCoalition/CWQT-Data)"}
NY = ZoneInfo("America/New_York")
PROBLEMS_FILE = Path("rainfall_problems.md")         # this run's problem, for the alert (not committed)
PROBLEM_TITLE = "Rainfall update problem"

DAYS = 7                         # days of rain kept per sample (0 = the 24 hours ending 8am on sampling day)
RAIN_FIELDS = [f"rain_day_{k}" for k in range(DAYS)]
COLUMNS = ["site_id", "sample_date", "grid_cell", *RAIN_FIELDS, "retrieved"]

AVAILABLE_AFTER_DAYS = 2         # a day's value isn't published before this
REFRESH_AFTER_DAYS = (9, 62, 367)   # download a sample's rain again once it's this old (see above)
ALERT_AFTER_DAYS = 10            # still no PRISM rain this long after the sample = worth an alert

# PRISM's 800 m grid: 30 arc-second cells, counted from its southwest corner (degrees)
GRID_WEST, GRID_SOUTH, CELLS_PER_DEGREE = -125.0208333333, 24.0625, 120

PAUSE_S = 0.25                   # between requests, to be polite to a free service
TIMEOUT_S = 30
TRIES = 3
GIVE_UP_AFTER = 3                # this many failed requests in a row = the service is down; stop asking
MAX_MINUTES = 20                 # never hold up the map longer than this; the next run carries on
MAX_PLAUSIBLE_INCHES = 25        # far above any day on record in the area; more means a bad answer


class RainProblem(Exception):
    """An answer from the rainfall service that shouldn't be used."""


@dataclass
class Result:
    """What update() did, for the log, the charts' credit line and the sources page."""
    store: pd.DataFrame
    requested: int = 0           # samples whose rain was asked for
    updated: int = 0             # samples whose rain was filled in or refreshed
    waiting: int = 0             # samples too recent for PRISM to have published yet
    problems: list[str] = field(default_factory=list)


# ---- the grid -----------------------------------------------------------------------------

def grid_cell(lat: float, lon: float) -> tuple[int, int]:
    """The (column, row) of the PRISM cell a point falls in."""
    return (math.floor((lon - GRID_WEST) * CELLS_PER_DEGREE),
            math.floor((lat - GRID_SOUTH) * CELLS_PER_DEGREE))


def cell_center(i: int, j: int) -> tuple[float, float]:
    return GRID_SOUTH + (j + 0.5) / CELLS_PER_DEGREE, GRID_WEST + (i + 0.5) / CELLS_PER_DEGREE


# ---- the stored file ----------------------------------------------------------------------

def load_store(path: Path = STORE) -> pd.DataFrame:
    """The stored rainfall, one row per site and sampling date (empty if there's no file yet)."""
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS).astype({"site_id": int, "grid_cell": str})
    d = pd.read_csv(path, dtype={"grid_cell": str})
    missing = [c for c in COLUMNS if c not in d.columns]
    if missing:
        raise ValueError(f"{path.name} is missing column(s) {', '.join(missing)}")
    # Excel rewrites 2026-10-01 as 10/1/2026 if someone opens and saves the file; both are read
    for c in ("sample_date", "retrieved"):
        d[c] = pd.to_datetime(d[c], format="mixed").dt.normalize()
    d["site_id"] = d.site_id.astype(int)
    for c in RAIN_FIELDS:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d[COLUMNS].drop_duplicates(["site_id", "sample_date"], keep="last").reset_index(drop=True)


def save_store(d: pd.DataFrame, path: Path = STORE):
    """Write the file, oldest sampling date first (so each week's samples are added at the end).
    Written to a temporary name first, so a failed write never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = d.sort_values(["sample_date", "site_id"]).copy()
    for c in RAIN_FIELDS:
        out[c] = [("" if pd.isna(v) else f"{v:.2f}") for v in out[c]]
    for c in ("sample_date", "retrieved"):
        out[c] = pd.to_datetime(out[c]).dt.strftime("%Y-%m-%d")
    tmp = path.with_suffix(".csv.part")
    out[COLUMNS].to_csv(tmp, index=False, lineterminator="\n")
    tmp.replace(path)


# ---- what needs downloading ----------------------------------------------------------------

def plan(visits: pd.DataFrame, store: pd.DataFrame, today: pd.Timestamp, force: bool = False) -> pd.DataFrame:
    """visits (site_id, sample_date, grid_cell) with a `why` column: "" = already have it, or
    new / incomplete / moved / refresh / forced / waiting."""
    v = visits.merge(store.rename(columns={"grid_cell": "stored_cell"}), on=["site_id", "sample_date"], how="left")
    age_now = (today - v.sample_date).dt.days
    age_then = (v.retrieved - v.sample_date).dt.days
    have = v.retrieved.notna()
    blank = v[RAIN_FIELDS].isna().any(axis=1)
    due = pd.Series(False, index=v.index)
    for days in REFRESH_AFTER_DAYS:
        due |= have & (age_then < days) & (age_now >= days)
    why = pd.Series("", index=v.index)
    why[due] = "refresh"
    why[have & blank & (age_then <= ALERT_AFTER_DAYS)] = "incomplete"    # older gaps wait for a refresh date
    why[have & (v.stored_cell != v.grid_cell)] = "moved"                 # the site's coordinates changed
    why[~have] = "new"
    if force:
        why[:] = "forced"
    why[(why != "") & (age_now < AVAILABLE_AFTER_DAYS)] = "waiting"
    return v[["site_id", "sample_date", "grid_cell"]].assign(why=why)


def _spans(days: set[date], cell: tuple[int, int]) -> list[tuple[date, date]]:
    """Date ranges to request for one cell. The service answers from one calendar year at a time, so
    each range stays inside a year. It also reuses recent answers for coordinates that round to the
    same 0.01 degrees, which can belong to the cell next door, so neighboring cells ask for slightly
    different dates (by up to 3 days) to get their own answer."""
    i, j = cell
    shift = timedelta(days=(i % 2) + 2 * (j % 2))
    out = []
    for y in sorted({d.year for d in days}):
        s, e = min(d for d in days if d.year == y), max(d for d in days if d.year == y)
        jan1, dec31 = date(y, 1, 1), date(y, 12, 31)
        if s - shift >= jan1:
            out.append((s - shift, e))
        elif e + shift <= dec31:
            out.append((s, e + shift))
        else:                    # nearly the whole year: two halves, each with room to shift
            out += [(s, date(y, 7, 1) + shift), (date(y, 7, 5) - shift, e)]
    return out


# ---- downloading --------------------------------------------------------------------------

def _get(url: str) -> dict:
    with urlopen(Request(url, headers=HEADERS), timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch(cell: tuple[int, int], start: date, end: date) -> dict[date, float]:
    """{day: inches} for one grid cell (days PRISM hasn't published yet are left out). Raises if the
    service fails or its answer doesn't match what was asked for."""
    i, j = cell
    lat, lon = cell_center(i, j)
    url = f"{SERVICE}?{urlencode({'lat': f'{lat:.5f}', 'lon': f'{lon:.5f}', 'sdate': start, 'edate': end})}"
    for attempt in range(TRIES):
        try:
            ans = _get(url)
            break
        except (OSError, HTTPException, ValueError) as e:   # network trouble, an HTTP error, or not JSON
            if attempt == TRIES - 1 or (isinstance(e, HTTPError) and e.code in (400, 404, 410, 422)):
                raise
            busy = isinstance(e, HTTPError) and e.code == 429
            time.sleep((10 if busy else 3) * (attempt + 1))
    try:
        if (int(ans["gridi"]), int(ans["gridj"])) != cell:
            raise RainProblem(f"asked for grid cell {i}_{j} but got {ans['gridi']}_{ans['gridj']}")
        rows = {datetime.strptime(d["valid"][:10], "%Y-%m-%d").date(): d["precip_in"] for d in ans["data"]}
    except (KeyError, TypeError, ValueError) as e:
        raise RainProblem(f"the answer isn't in the expected form ({type(e).__name__}: {e})") from e
    asked = (end - start).days + 1
    if rows and (len(rows) != asked or min(rows) != start or max(rows) != end):
        raise RainProblem(f"asked for {start} to {end} ({asked} days) but got {len(rows)} days")
    out = {}
    for d, v in rows.items():
        if v is None:
            continue
        if not isinstance(v, (int, float)) or not 0 <= v <= MAX_PLAUSIBLE_INCHES:
            raise RainProblem(f"{v!r} inches on {d} isn't a believable amount of rain")
        out[d] = round(float(v), 2)
    return out


def _why(e: Exception) -> str:
    return str(e) if isinstance(e, RainProblem) else f"{type(e).__name__}: {e}"


# ---- the update ---------------------------------------------------------------------------

def update(samples: pd.DataFrame, sites: pd.DataFrame, download: bool = True, force: bool = False,
           check_only: bool = False, path: Path = STORE, now: datetime | None = None) -> Result:
    """Bring the stored rainfall up to date for these samples (columns site_id, date) at these sites
    (site_id, lat, lon). With download=False, only read what's stored. Never raises for a download
    problem."""
    now = now or datetime.now(NY)
    today = pd.Timestamp(now.date())
    problems: list[str] = []
    try:
        store = load_store(path)
    except (OSError, ValueError) as e:
        # Unreadable: start over in memory. With downloads on, it's rebuilt and saved below.
        print(f"  WARNING rainfall: couldn't read {path.name} ({e})")
        problems.append(f"The stored rainfall file couldn't be read ({e}).")
        store = pd.DataFrame(columns=COLUMNS).astype({"site_id": int, "grid_cell": str})
        store["sample_date"] = pd.to_datetime(store.sample_date)
        store["retrieved"] = pd.to_datetime(store.retrieved)
    if not len(store):
        store["sample_date"] = pd.to_datetime(store.sample_date)
        store["retrieved"] = pd.to_datetime(store.retrieved)

    where = sites.dropna(subset=["lat", "lon"]).drop_duplicates("site_id")
    cells = {int(s): "_".join(map(str, grid_cell(la, lo))) for s, la, lo in zip(where.site_id, where.lat, where.lon)}
    visits = samples[["site_id", "date"]].drop_duplicates().rename(columns={"date": "sample_date"})
    visits["sample_date"] = visits.sample_date.dt.normalize()
    visits["grid_cell"] = visits.site_id.map(cells)
    visits = visits.dropna(subset=["grid_cell"]).drop_duplicates()
    todo = plan(visits, store, today, force)
    res = Result(store, waiting=int((todo.why == "waiting").sum()), problems=problems)
    todo = todo[~todo.why.isin(["", "waiting"])]
    if download and not check_only:
        PROBLEMS_FILE.unlink(missing_ok=True)        # from an earlier run on this computer
    else:
        if check_only:
            counts = ", ".join(f"{n:,} {w}" for w, n in todo.why.value_counts().items()) or "nothing"
            print(f"  rainfall: would download {counts}; {res.waiting:,} waiting for PRISM to publish")
        return res

    # One request per grid cell and year, for all the days its samples need
    wanted: dict[tuple[int, int], set[date]] = {}
    for c, d in zip(todo.grid_cell, todo.sample_date):
        key = tuple(int(x) for x in c.split("_"))
        wanted.setdefault(key, set()).update((d - pd.Timedelta(days=k)).date() for k in range(DAYS))
    requests_ = [(c, s, e) for c, days in sorted(wanted.items()) for s, e in _spans(days, c)]
    got: dict[tuple[str, date], float] = {}
    asked_ok: set[tuple[str, int]] = set()          # (grid cell, year) answered in full
    asked_bad: set[tuple[str, int]] = set()
    started, failed_in_a_row, errors, stopped = time.monotonic(), 0, [], ""
    for n, (c, s, e) in enumerate(requests_):
        if time.monotonic() - started > MAX_MINUTES * 60:
            stopped = f"stopped after {MAX_MINUTES} minutes with {len(requests_) - n:,} requests to go; the next run continues"
            break
        name = f"{c[0]}_{c[1]}"
        try:
            got.update({(name, d): v for d, v in fetch(c, s, e).items()})
            asked_ok.add((name, s.year))
            failed_in_a_row = 0
        except Exception as ex:      # never stop the build
            errors.append(f"grid cell {name}, {s} to {e}: {_why(ex)}")
            asked_bad.add((name, s.year))
            failed_in_a_row += 1
            if failed_in_a_row >= GIVE_UP_AFTER:
                stopped = f"gave up after {GIVE_UP_AFTER} failed requests in a row"
                break
        time.sleep(PAUSE_S)
    asked_ok -= asked_bad
    if stopped:                  # a year asked for in two halves may be missing its second half
        asked_ok -= {(f"{c[0]}_{c[1]}", s.year) for c, s, e in requests_[n:]}

    # Put the answers into the file: a sample's row is replaced only by one at least as complete
    # (or, if its site moved, by whatever the new place has)
    if len(todo):
        old = store.set_index(["site_id", "sample_date"])
        rows = []
        for r in todo.itertuples():
            days = [(r.sample_date - pd.Timedelta(days=k)).date() for k in range(DAYS)]
            if not all((r.grid_cell, d.year) in asked_ok for d in days):
                continue                                         # its request failed or wasn't reached
            vals = [got.get((r.grid_cell, d), float("nan")) for d in days]
            n_new = sum(v == v for v in vals)
            key = (r.site_id, r.sample_date)
            if n_new == 0:
                continue                                         # not published yet; ask again next run
            if key in old.index and r.why != "moved" and n_new < int(old.loc[key, RAIN_FIELDS].notna().sum()):
                continue
            rows.append([r.site_id, r.sample_date, r.grid_cell, *vals, today])
        if rows:
            new = pd.DataFrame(rows, columns=COLUMNS)
            keys = pd.MultiIndex.from_frame(new[["site_id", "sample_date"]])
            keep = store[~pd.MultiIndex.from_frame(store[["site_id", "sample_date"]]).isin(keys)] if len(store) else store
            store = pd.concat([keep, new], ignore_index=True) if len(keep) else new
            try:
                save_store(store, path)
            except OSError as ex:
                print(f"  WARNING rainfall: couldn't save {path.name} ({ex}); this run still uses the new values")
        res.store, res.requested, res.updated = store, len(todo), len(rows)
        what = ", ".join(f"{n:,} {w}" for w, n in todo.why.value_counts().items())
        print(f"  rainfall: {len(requests_):,} request(s) for {len(todo):,} samples ({what}); {len(rows):,} updated")
    if errors or stopped:
        print("  WARNING rainfall: " + "; ".join(filter(None, [stopped, *errors[:3]]))
              + (f"; and {len(errors) - 3} more" if len(errors) > 3 else "") + ". Keeping what's stored.")

    # Worth telling someone? Only if samples have gone without PRISM rain for a while.
    done = store.dropna(subset=RAIN_FIELDS[:3])[["site_id", "sample_date"]].assign(ok=True)
    late = visits.merge(done, on=["site_id", "sample_date"], how="left")
    late = late[late.ok.isna() & ((today - late.sample_date).dt.days >= ALERT_AFTER_DAYS)]
    if len(late):
        reason = "; ".join(filter(None, [stopped, *errors[:5]])) or "the service has no values for them"
        problems.append(f"{len(late):,} sample(s) taken {late.sample_date.min():%B %-d, %Y} to "
                        f"{late.sample_date.max():%B %-d, %Y} still have no PRISM rainfall. Reason: {reason}.")
    if problems:
        try:
            PROBLEMS_FILE.write_text("\n".join(f"- {p}" for p in problems) + "\n", encoding="utf-8")
        except OSError:
            pass
    return res


def test_service() -> int:
    """Ask the service for the most recent sample whose rain is final, and compare it with what's stored.
    The daily workflow does this so that a problem reaching the service shows up right away, even in
    winter when there's nothing to download. Returns 0 if all is well."""
    store = load_store().dropna(subset=RAIN_FIELDS)
    age = (store.retrieved - store.sample_date).dt.days
    final = store[age >= REFRESH_AFTER_DAYS[-1]].sort_values(["sample_date", "site_id"])
    if final.empty:
        print("rainfall test: nothing final is stored yet to compare with")
        return 0
    r = final.iloc[-1]
    cell = tuple(int(x) for x in r.grid_cell.split("_"))
    days = [(r.sample_date - pd.Timedelta(days=k)).date() for k in range(DAYS)]
    try:
        got: dict[date, float] = {}
        for s, e in _spans(set(days), cell):
            got.update(fetch(cell, s, e))
    except Exception as ex:
        print(f"rainfall test: FAILED, {_why(ex)}")
        return 1
    diff = [f"{d}: stored {r[f]:.2f}, now {got.get(d)}" for d, f in zip(days, RAIN_FIELDS)
            if abs(got.get(d, -1) - r[f]) > 0.005]
    what = f"site {r.site_id}, the week to {r.sample_date:%B %-d, %Y}"
    if diff:
        print(f"rainfall test: the service works, but its values for {what} differ from the stored ones "
              f"({'; '.join(diff[:3])}). If PRISM has released a new version, download everything again "
              "with --force.")
        return 1
    print(f"rainfall test: OK ({what} matches)")
    return 0


# ---- the alert (a GitHub issue, which GitHub emails) --------------------------------------

def send_alert():
    """Open a "Rainfall update problem" issue if this run left a problem, unless one is open already."""
    if not PROBLEMS_FILE.exists():
        print("  rainfall: nothing to report")
        return
    from refresh_data import _gh, _open_issue
    existing = _gh("issue", "list", "--state", "open", "--search", f'in:title "{PROBLEM_TITLE}"',
                   "--json", "number", "--jq", "length")
    if existing.returncode == 0 and existing.stdout.strip() not in ("", "0"):
        print(f"  an open '{PROBLEM_TITLE}' issue already exists; not opening another")
        return
    run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}"
               f"/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}")
    _open_issue(PROBLEM_TITLE, "\n".join([
        f"The daily update on {datetime.now(NY):%B %-d, %Y} couldn't get rainfall for every site:", "",
        PROBLEMS_FILE.read_text(encoding="utf-8"),
        "Until it's fixed, these samples use the Central Park rainfall entered in the master sheet, or "
        "show as having no rainfall if that's blank. The map and everything else are unaffected.", "",
        "A one-off problem (a site that was briefly down) fixes itself on the next run. If it keeps "
        f"happening, see \"If the rainfall update fails\" in README.md. [Run log]({run_url}).", "",
        "_Sent automatically by the daily map update. Close this issue once it's resolved; "
        "a new one opens if the problem comes back._"]))


def main():
    ap = argparse.ArgumentParser(description="Download PRISM rainfall for the samples in the CWQT sheet.")
    ap.add_argument("xlsx", type=Path, nargs="?", help="CWQT master data workbook (.xlsx)")
    ap.add_argument("--check", action="store_true", help="only report what would be downloaded")
    ap.add_argument("--force", action="store_true", help="download every sample's rain again")
    ap.add_argument("--test", action="store_true", help="ask the service for one stored value and compare it")
    ap.add_argument("--alert", action="store_true", help="open a GitHub issue about this run's problem, if any")
    args = ap.parse_args()
    if args.test:
        return test_service()
    if args.alert:
        return send_alert()
    if args.xlsx is None:
        ap.error("give the workbook (.xlsx)")
    import cwqt_visualize as cv
    qa: list = []
    sites = cv.load_sites(args.xlsx, qa)
    samples = cv.load_samples(args.xlsx, sites, qa)
    samples, sites = cv.add_partner_results(samples, sites, qa)       # the Bronx River Alliance's
    r = update(samples, sites, force=args.force, check_only=args.check)
    print(f"  {STORE.relative_to(STORE.parents[2])}: {len(r.store):,} samples")


if __name__ == "__main__":
    sys.exit(main())
