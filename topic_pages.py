"""
The "All years" view of the Results & Trends page: every season's data, sorted into topics.

cwqt_visualize.py calls build() with its data and settings; this file works out the figures and writes them as
HTML, with the same pieces as the season views (season_pages.py). The headings, wording and order are in
templates/charts-all-years.html, which is plain HTML.

  Water Quality & Rainfall       dry and wet weather, rainfall ranges, recovery after rain, and which
                                 waterbodies change the most in wet weather
  Green Infrastructure           installations by year, borough, type and waterbody (New York City, from DEP)
  Water Quality by Waterbody     every waterbody, why some kinds are cleaner than others (the kinds are in
                                 waterbody_kinds.py), every site by season, and the site PDFs

To add a topic: add its tile and its section to the template, then a function here for each new chart, and
fill in its placeholder in build().
"""
from __future__ import annotations

import html
import math
from types import SimpleNamespace

import numpy as np
import pandas as pd

import waterbody_kinds
from season_pages import DROP, RAIN, SAMPLE_SCALE, SEASON_SCALE, Builder, Scale, count, long_day, num, tip

MIN_WEATHER_SAMPLES = 20    # dry and wet samples a waterbody needs to be in the "where rain matters most" chart
MIN_ALL_SEASONS = 10        # samples a waterbody needs to be in the all-seasons list

e = html.escape
RECOVERY_SCALE = Scale(8, 5000, [10, 35, 104, 1000])
UPSTREAM_SCALE = Scale(8, 6000, [10, 35, 104, 1000])


def one(v: float) -> str:
    return f"{v:.1f}"


def listing(items: list[str]) -> str:
    """'A', 'A and B', 'A, B and C'"""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def under_chart(credit: str = "", file: str = "") -> str:
    """The line under a chart: the rainfall credit, and a link to the chart as an image with the logos."""
    link = f'<p class="as-image"><a href="{file}" target="_blank" rel="noopener">Open as an image</a></p>' if file else ""
    return f'<div class="under-chart">{credit}{link}</div>'


def table(heads: list[str], rows: list[list]) -> str:
    """The 'Show as a table' line under a chart."""
    head = "".join(f"<th>{e(h)}</th>" for h in heads)
    body = "".join(f"<tr><th>{e(str(r[0]))}</th>" + "".join(f"<td>{e(str(v))}</td>" for v in r[1:]) + "</tr>" for r in rows)
    return (f'<details class="as-table"><summary>Show as a table</summary><div class="scroll"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div></details>')


class Topics(Builder):

    def __init__(self, c: SimpleNamespace):
        super().__init__(c)
        self.zones.update({id(s): self._zones(s) for s in (RECOVERY_SCALE, UPSTREAM_SCALE)})
        self.s = c.season.copy()
        self.s["kind"] = [waterbody_kinds.kind_of(i, w) for i, w in zip(self.s.site_id, self.s.waterbody)]
        unlisted = sorted(self.s.waterbody[self.s.kind == ""].unique())
        if unlisted:
            print(f"  note: not in waterbody_kinds.py, so left out of the charts by kind of waterbody: {', '.join(unlisted)}")
        self.first, self.last = c.years[0], c.years[-1]

    # ---- Water quality and rainfall --------------------------------------------------------

    def wet_dry_ratio(self) -> float:
        g = self.s.groupby("wet").mpn.apply(self.c.geomean)
        return g[1] / g[0]

    def rain_ranges(self) -> str:
        """Five rainfall ranges: the share of samples in each rating, and the geometric mean."""
        c = self.c
        d = self.s.dropna(subset=["rain_in"])
        which = pd.cut(d.rain_in, c.RAIN_EDGES, right=False, labels=range(len(c.RAIN_LABELS)))
        cols, rows = [], []
        for k, label in enumerate(c.RAIN_LABELS):
            v = d.mpn[which == k]
            name, _, more = label.replace('"', " in").partition("\n")
            if not len(v):
                continue
            share = {"good": 100 * (v <= c.GOOD_MAX).mean(), "poor": 100 * (v > c.ADVISORY_MAX).mean()}
            share["advisory"] = 100 - share["good"] - share["poor"]
            gm, over = c.geomean(v), 100 * (v > c.LIMIT).mean()
            segs = "".join(f'<i class="{q}" style="height:{share[q]:.2f}%">{f"<b>{share[q]:.0f}%</b>" if q == "poor" else ""}</i>'
                           for q in ("good", "advisory", "poor") if share[q] > .01)
            about = tip(f"{name} {more}".strip() + (" of rain" if k else ""), f"{over:.0f}% of {count(len(v), 'sample')} over {c.LIMIT}",
                        f"{share['good']:.0f}% at {c.GOOD_MAX} or less", f"Geometric mean {num(gm)}")
            cols.append(f'<li{about}><span class="stack">{segs}</span><span class="range">{e(name)}<small>{e(more)}</small></span>'
                        f'<span class="mean-n {c.category(gm)}"><span class="mini">{DROP}</span>{num(gm)}</span></li>')
            rows.append([f"{name} {more}".strip(), f"{len(v):,}", *(f"{share[q]:.0f}%" for q in ("good", "advisory", "poor")), num(gm)])
        g, a, p = self.ranges()
        return (self.legend(p, a, g)
                + f'<div class="bins"><p class="bins-side" aria-hidden="true"><span>Share of samples</span><span>Rain in the 72 hours before</span>'
                  f'<span>Geometric mean</span></p><ol>{"".join(cols)}</ol></div>'
                + table(["Rain", "Samples", g[1], a[1], p[1], "Geometric mean"], rows))

    def recovery(self) -> str:
        """Bacteria levels by days since rain, one line for each kind of waterbody. The names at the ends of the lines are
        buttons: cwqt.js makes the chosen line stand out and shows its numbers."""
        c, last = self.c, self.c.RECOVERY_DAYS
        d = self.s[self.s.kind != ""].dropna(subset=["days_since_rain"])
        d = d.assign(k=d.days_since_rain.astype(int).clip(upper=last))
        names = ["Last 24 hours"] + [f"{k} day{'s' if k > 1 else ''}" for k in range(1, last)] + [f"{last}+ days"]
        x = lambda k: 100 * (k + .5) / (last + 1)
        by = {kind: g.groupby("k").mpn.agg(["size", c.geomean]).rename(columns={c.geomean.__name__: "gm"}) for kind, g in d.groupby("kind")}
        by = {kind: g[g["size"] >= c.MIN_N] for kind, g in by.items()}
        S, lines, points = RECOVERY_SCALE, [], []
        order = sorted((k for k in by if last in by[k].index), key=lambda k: -by[k].gm[last])      # as the lines end, top to bottom
        heights = self._spread([S.at(by[k].gm[last]) for k in order], 5.6)
        for n, (kind, y) in enumerate(zip(order, heights)):
            g, about = by[kind], waterbody_kinds.KINDS[kind]
            dash = "" if about["tidal"] else ' stroke-dasharray="7 5"'
            lines.append(f'<g data-line="{n}" stroke="{about["color"]}"><polyline points="{" ".join(f"{x(k):.2f},{100 - S.at(v):.2f}" for k, v in g.gm.items())}"{dash}/>'
                         f'<polyline class="lead-out" points="{x(last):.2f},{100 - S.at(g.gm[last]):.2f} 100,{100 - y:.2f}"/></g>')
            points += [f'<i data-line="{n}" style="left:{x(k):.2f}%;bottom:{S.at(r.gm)}%;background:{about["color"]}"'
                       f'{tip(kind, f"{num(r.gm)} MPN / 100 ml", self._since(k, last), count(int(r["size"]), "sample"))}><b>{num(r.gm)}</b></i>' for k, r in g.iterrows()]
        buttons = "".join(f'<button type="button" data-line="{n}" aria-pressed="false" style="bottom:{y:.2f}%;--line-color:{waterbody_kinds.KINDS[k]["color"]}">'
                          f'<span class="swatch{"" if waterbody_kinds.KINDS[k]["tidal"] else " dashed"}"></span>{e(k)}</button>' for n, (k, y) in enumerate(zip(order, heights)))
        over = d.groupby("k").mpn.agg(lambda v: 100 * (v > c.LIMIT).mean())
        ticks = "".join(f'<span style="bottom:{S.at(t)}%">{t:,}</span>' for t in S.ticks)
        cells = "".join(f'<li><span>{e(n)}</span><b>{over.get(k, np.nan):.0f}%</b></li>' for k, n in enumerate(names))
        rows = [[n, *(num(by[kind].gm.get(k, np.nan)) for kind in order), f"{over.get(k, np.nan):.0f}%"] for k, n in enumerate(names)]
        return (f'<div class="lines"><div class="lines-names" role="group" aria-label="Types of waterbody">{buttons}</div>'
                f'<div class="plot" style="{self.zones[id(S)]}"><div class="lines-y" aria-hidden="true">{ticks}</div>'
                f'<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">{"".join(lines)}</svg>{"".join(points)}</div>'
                f'<ol>{cells}</ol><p class="lines-note">Percentages: samples over {c.LIMIT}, all sites</p></div>'
                + table(["Last rained", *order, f"Over {c.LIMIT}"], rows))

    @staticmethod
    def _spread(ys: list[float], gap: float) -> list[float]:
        """Moves heights (highest first) apart so that each is at least `gap` below the one before, keeping close to where they were."""
        groups = []                                            # each: [middle, how many]
        for y in ys:
            groups.append([y, 1])
            while len(groups) > 1 and groups[-2][0] - groups[-1][0] < gap * (groups[-2][1] + groups[-1][1]) / 2:
                (m2, n2), (m1, n1) = groups.pop(), groups.pop()
                groups.append([(m1 * n1 + m2 * n2) / (n1 + n2), n1 + n2])
        return [m + gap * ((n - 1) / 2 - i) for m, n in groups for i in range(n)]

    @staticmethod
    def _since(k: int, k_max: int) -> str:
        return ("Rained in the last 24 hours" if k == 0 else f"No rain in {k_max} days" if k >= k_max else f"Last rained {count(k, 'day')} before")

    def weather_by_waterbody(self) -> tuple[str, str]:
        """(chart, text): each waterbody's dry- and wet-weather geometric means, biggest difference first."""
        c, rows = self.c, []
        for wb, g in self.s.groupby("waterbody"):
            dry, wet = g.mpn[g.wet == 0], g.mpn[g.wet == 1]
            if min(len(dry), len(wet)) >= MIN_WEATHER_SAMPLES:
                rows.append((wb, c.geomean(dry), c.geomean(wet), len(dry), len(wet)))
        rows.sort(key=lambda r: r[1] / r[2])
        S, out = SEASON_SCALE, []
        for wb, d, w, nd, nw in rows:
            a, b = sorted((S.at(d), S.at(w)))
            about = tip(wb, f"Dry weather: {num(d)} ({count(nd, 'sample')})", f"Wet weather: {num(w)} ({count(nw, 'sample')})")
            out.append(f'<li{about}><span class="wb-name">{e(wb)}</span><span class="track" style="{self.zones[id(S)]}" aria-hidden="true">'
                       f'<s style="left:{a}%;width:{b - a:.2f}%"></s><i class="dry" style="left:{S.at(d)}%"></i><i class="wet" style="left:{S.at(w)}%"></i></span>'
                       f'<span class="gm">{num(d)}</span><span class="gm">{num(w)}</span><b>{one(w / d)}×</b></li>')
        higher = [r for r in rows if r[2] > r[1]]
        text = (f"Bacteria levels were higher in wet weather in {len(higher)} of the {len(rows)} waterbodies with enough samples to compare. The biggest "
                f"differences are in {listing([r[0] for r in rows[:3]])}.") if len(rows) > 3 else ""
        chart = (self.legend(("dry", "Dry weather"), ("wet", "Wet weather"))
                 + f'<div class="weather-wbs"><div class="wb-head" aria-hidden="true"><span>Waterbody</span>{self.axis(S)}<span class="gm">Dry</span>'
                   f'<span class="gm">Wet</span><span class="gm">Difference</span></div><ol>{"".join(out)}</ol></div>')
        return chart, text

    # ---- Green infrastructure --------------------------------------------------------------

    CATS = [("Vegetated", "veg"), ("Green-grey", "grey")]

    def gi_by_year(self) -> str:
        """The running total of finished installations, and the pipeline."""
        c, gi = self.c, self.c.gi
        dated = gi[gi.finished].dropna(subset=["built"])
        years = dated.built.dt.year.astype(int)
        last = max(c.gi_date.year if c.gi_date is not None else 0, years.max())
        span = range(c.GI_FIRST_YEAR, last + 1)
        new = dated.groupby([years.clip(lower=c.GI_FIRST_YEAR), "category"]).size().unstack(fill_value=0).reindex(
            index=span, columns=[k for k, _ in self.CATS], fill_value=0)
        total = new.cumsum()
        pipe = gi[~gi.finished].category.value_counts().reindex([k for k, _ in self.CATS], fill_value=0)
        top = max(total.sum(axis=1).max(), pipe.sum())
        step = next(m * 10 ** n for n in range(1, 7) for m in (1, 2, 5) if top / (m * 10 ** n) <= 5)
        roof = step * math.ceil(top / step)
        stack = lambda r: "".join(f'<i class="{cls}" style="height:{100 * r[k] / roof:.2f}%"></i>' for k, cls in reversed(self.CATS) if r[k])
        cols = []
        for y in span:
            n = int(total.loc[y].sum())
            label = f'<b style="bottom:{100 * n / roof:.2f}%">{n:,}</b>' if y in (last, last - 5, last - 10) else ""
            about = tip(f"{y}: {n:,} built so far", f"{int(new.loc[y].sum()):,} {'new, including earlier years' if y == c.GI_FIRST_YEAR else 'new that year'}",
                        f"{int(total.loc[y, 'Vegetated']):,} vegetated, {int(total.loc[y, 'Green-grey']):,} green-grey")
            cols.append(f'<li{about}><span class="col">{label}{stack(total.loc[y])}</span><em{"" if (last - y) % 5 == 0 else " class=minor"}>{y}</em></li>')
        about = tip(f"Pipeline: {int(pipe.sum()):,}", "In design or under construction", f"{int(pipe['Vegetated']):,} vegetated, {int(pipe['Green-grey']):,} green-grey")
        cols.append(f'<li class="pipe"{about}><span class="col"><b style="bottom:{100 * pipe.sum() / roof:.2f}%">{int(pipe.sum()):,}</b>{stack(pipe)}</span><em>Pipeline</em></li>')
        ticks = "".join(f'<span style="bottom:{100 * t / roof:.2f}%">{t:,}</span>' for t in range(0, roof + 1, step))
        early, undated = int((years < c.GI_FIRST_YEAR).sum()), int(gi.finished.sum()) - len(dated)
        notes = [f"{last} is as of {long_day(c.gi_date, True)}, when the data was downloaded." if c.gi_date is not None else ""]
        if early:
            notes.append(f"{c.GI_FIRST_YEAR} includes {count(early, 'installation')} built earlier.")
        if undated:
            notes.append(f"{count(undated, 'finished installation')} without a valid construction date {'is' if undated == 1 else 'are'} left out.")
        return (self.legend(("veg", "Vegetated"), ("grey", "Green-grey"), ("hatched", "In design or under construction"))
                + f'<div class="years"><div class="years-y" aria-hidden="true">{ticks}</div><ol>{"".join(cols)}</ol></div><p class="fine">{" ".join(filter(None, notes))}</p>')

    def _gi_bars(self, t: pd.DataFrame, pipe: pd.Series | None = None) -> str:
        """Bars for finished installations (columns Vegetated and Green-grey), with the pipeline hatched."""
        top = max(1, t.sum(axis=1).max(), pipe.max() if pipe is not None else 0)
        bar = lambda parts: '<span class="bar">' + "".join(f'<i class="{cls}" style="width:{100 * n / top:.2f}%"></i>' for cls, n in parts if n) + "</span>"
        rows = []
        for name, r in t.iterrows():
            lines = [f"{int(r[k]):,} {k.lower()}" for k, _ in self.CATS if r[k]]
            extra = ""
            if pipe is not None:
                n = int(pipe.get(name, 0))
                lines.append(f"{n:,} in design or under construction")
                extra = f'{bar([("hatched", n)])}<small>{n:,}</small>'
            rows.append(f'<li{tip(name, *lines)}><span class="when">{e(name)}</span>{bar([(cls, r[k]) for k, cls in self.CATS])}<b>{int(r.sum()):,}</b>{extra}</li>')
        return f'<ul class="gi{" two" if pipe is not None else ""}">{"".join(rows)}</ul>'

    def _split(self, g: pd.DataFrame, by: str) -> pd.DataFrame:
        t = g.groupby([by, "category"]).size().unstack(fill_value=0).reindex(columns=[k for k, _ in self.CATS], fill_value=0)
        return t.loc[t.sum(axis=1).sort_values(ascending=False).index]

    def gi_boroughs(self) -> str:
        done = self.c.gi[self.c.gi.finished]
        t = self._split(done, "borough")
        return self._gi_bars(t.loc[[b for b in t.index if b in ("Bronx", "Brooklyn", "Manhattan", "Queens", "Staten Island")]])

    def gi_types(self) -> str:
        c, done = self.c, self.c.gi[self.c.gi.finished]
        t = self._split(done.assign(name=[c.gi_type_label(n) for n in done.name]), "name")
        t, rest = t.iloc[:c.GI_TOP_TYPES], t.iloc[c.GI_TOP_TYPES:]
        if len(rest):
            t = pd.concat([t, rest.sum().to_frame("Other types").T])
        return self._gi_bars(t)

    def gi_waterbodies(self) -> tuple[str, str]:
        """(chart, note): installations by the waterbody DEP lists for each one."""
        gi = self.c.gi.assign(water=self.c.gi.watershed.str.replace(" and Tributaries", " and tributaries").str.replace(" / Open Waters", " and open waters"))
        known = gi[~gi.water.str.lower().isin(["", "unknown", "various", "none", "n/a", "multiple"])]
        t = self._split(known[known.finished], "water")
        pipe = known[~known.finished].water.value_counts()
        t = t.reindex(t.index.union(pipe.index, sort=False), fill_value=0)
        left = len(gi) - len(known)
        note = f"{count(left, 'installation')} without a single waterbody listed {'is' if left == 1 else 'are'} left out. " if left else ""
        return self.legend(("veg", "Vegetated"), ("grey", "Green-grey"), ("hatched", "In design or under construction")) + self._gi_bars(t, pipe), note

    def gi_facts(self) -> dict:
        gi = self.c.gi
        done = gi[gi.finished]
        combined = done.sewers.str.lower().str.startswith("combined").mean() * 100 if len(done) else 0
        return {"GI_BUILT": f"{len(done):,}", "GI_PIPELINE": f"{int((~gi.finished).sum()):,}", "GI_COMBINED": f"{combined:.0f}%",
                "GI_DOWNLOADED": long_day(self.c.gi_date, True) if self.c.gi_date is not None else "the latest download"}

    # ---- Water quality by waterbody --------------------------------------------------------

    def seasons_strip(self, g: pd.DataFrame) -> str:
        """A small column for each season: the geometric mean of the samples g, colored by rating."""
        c = self.c
        by = g.groupby("year").mpn.agg(["size", c.geomean]).rename(columns={c.geomean.__name__: "gm"})
        years = range(int(by.index.min()), int(by.index.max()) + 1)
        top = by.gm.max()
        cols = []
        for y in years:
            if y not in by.index:
                cols.append(f'<li class="none"><span class="col"></span><em>{y}</em></li>')
                continue
            n, gm = int(by.loc[y, "size"]), by.loc[y, "gm"]
            cols.append(f'<li{tip(str(y), f"{num(gm)} MPN / 100 ml", count(n, "sample"))}><span class="col">'
                        f'<i class="{c.category(gm)}{" few" if n < c.MIN_N else ""}" style="height:{100 * gm / top:.1f}%"><b>{num(gm)}</b></i></span><em>{y}</em></li>')
        return f'<ol class="strip{" many" if len(years) > 7 else ""}">{"".join(cols)}</ol>'

    def all_waterbodies(self) -> tuple[str, str]:
        """(list, note): every waterbody over all seasons. Opening one shows its seasons and its sites."""
        c, rows, left = self.c, [], 0
        for wb, g in self.s.groupby("waterbody"):
            if len(g) < MIN_ALL_SEASONS:
                left += 1
                continue
            t = g.groupby("site_id").agg(value=("mpn", c.geomean), n=("mpn", "size"), y0=("year", "min"), y1=("year", "max")).reset_index()
            t["cat"], t["few"] = [c.category(v) for v in t.value], t.n < c.MIN_N
            gm, k = c.geomean(g.mpn), g.year.nunique()
            span = lambda r: f"{count(r.n, 'sample')}, {r.y0 if r.y0 == r.y1 else f'{r.y0}–{r.y1}'}"
            rows.append({"name": wb, "value": gm, "cat": c.category(gm), "few": False, "dots": list(t.value[~t.few]),
                         "cells": [("gm", f"<b>{num(gm)}</b>"), ("chg", f"{k}<em> {'season' if k == 1 else 'seasons'}</em>"),
                                   ("over", f"{100 * (g.mpn > c.LIMIT).mean():.0f}%<em> over {c.LIMIT}</em>"),
                                   ("size", f"{count(len(t), 'site')}, {count(len(g), 'sample')}")],
                         "detail": '<div class="wb-seasons"><h4>By season</h4>' + self.seasons_strip(g) + "<h4>By site, all seasons</h4></div>"
                                   + self._site_list(t, wb, span)})
        rows.sort(key=lambda r: r["value"])
        note = f"{count(left, 'waterbody', 'waterbodies')} with fewer than {MIN_ALL_SEASONS} samples {'is' if left == 1 else 'are'} left out." if left else ""
        return self.waterbody_table(rows, SEASON_SCALE, {"gm": "Geomean", "chg": "Seasons", "over": f"Over {c.LIMIT}", "size": "Sampled"}), note

    # -- why some waterbodies are cleaner than others --

    def kinds(self) -> list[str]:
        """The kinds that have samples: tidal ones first, then fresh water, each from cleanest to most contaminated."""
        gm = self.s[self.s.kind != ""].groupby("kind").mpn.apply(self.c.geomean)
        return sorted(gm.index, key=lambda k: (not waterbody_kinds.KINDS[k]["tidal"], gm[k]))

    def _kind_info(self, kind: str) -> str:
        """The "i" button by a kind's name, and what it opens: the waterbodies in it. It's a <details>, so it also works
        without JavaScript; cwqt.js closes it when something else is chosen."""
        g = self.s[self.s.kind == kind]
        t = g.assign(name=[waterbody_kinds.name_of(i, w) for i, w in zip(g.site_id, g.waterbody)]).groupby("name").agg(
            sites=("site_id", "nunique"), n=("mpn", "size")).sort_values("n", ascending=False)
        items = "".join(f"<li>{e(n)} <small>{count(r.sites, 'site')}</small></li>" for n, r in t.iterrows())
        return (f'<details class="info"><summary aria-label="Which waterbodies are {e(kind.lower())}" title="Which waterbodies these are">i</summary>'
                f'<div class="info-pop"><b>{e(kind)}</b><ul>{items}</ul></div></details>')

    def kind_levels(self) -> str:
        """One row for each kind: its waterbodies on the scale, and its geometric mean."""
        c, S, out, water = self.c, SEASON_SCALE, [], None
        for kind in self.kinds():
            g, about = self.s[self.s.kind == kind], waterbody_kinds.KINDS[kind]
            if about["tidal"] != water:
                water = about["tidal"]
                out.append(f'<li class="water">{"Tidal waters" if water else "Fresh water"}</li>')
            gm = c.geomean(g.mpn)
            names = [waterbody_kinds.name_of(i, w) for i, w in zip(g.site_id, g.waterbody)]
            each = g.groupby(names).mpn.agg(["size", c.geomean]).rename(columns={c.geomean.__name__: "gm"})
            dots = "".join(f'<i class="site"{tip(n, f"{num(r.gm)} MPN / 100 ml", count(int(r["size"]), "sample"))} style="left:{S.at(r.gm)}%"></i>'
                           for n, r in each[each["size"] >= c.MIN_N].iterrows())
            out.append(f'<li><div class="kind"><div class="kind-name"><b>{e(kind)}</b>{self._kind_info(kind)}</div><small>{e(about["why"])}</small></div>'
                       f'<span class="track" style="{self.zones[id(S)]}">{dots}<i class="mean {c.category(gm)}" style="left:{S.at(gm)}%"></i></span>'
                       f'<span class="gm"><b>{num(gm)}</b></span><span class="over">{100 * (g.mpn > c.LIMIT).mean():.0f}%<em> over {c.LIMIT}</em></span></li>')
        return (f'<div class="kinds"><div class="wb-head" aria-hidden="true"><span>Type of waterbody</span>{self.axis(S)}<span class="gm">Geomean</span>'
                f'<span class="over">Over {c.LIMIT}</span></div><ol>{"".join(out)}</ol></div>')

    def upstream(self) -> tuple[str, str]:
        """(charts, text): for each waterway in waterbody_kinds.UPSTREAM, its sites from open water to upstream."""
        c, S, panels, ratios, rows = self.c, UPSTREAM_SCALE, [], [], []
        for name, ids in waterbody_kinds.UPSTREAM.items():
            g = self.s[self.s.site_id.isin(ids)]
            n = g.groupby(["year", "site_id"]).size().unstack(fill_value=0).reindex(columns=ids, fill_value=0)
            years = [int(y) for y in n.index[(n >= c.MIN_N).all(axis=1)]]
            if not years:
                continue
            g = g[g.year.isin(years)]
            gm = g.groupby("site_id").mpn.apply(c.geomean)
            x = lambda k: 100 * (k + .5) / len(ids)
            line = " ".join(f"{x(k):.2f},{100 - S.at(gm[i]):.2f}" for k, i in enumerate(ids))
            dots = "".join(f'<i class="{c.category(gm[i])}" style="left:{x(k):.2f}%;bottom:{S.at(gm[i])}%"'
                           f'{tip(self.site_name(i), f"{num(gm[i])} MPN / 100 ml", count(int((g.site_id == i).sum()), "sample"))}>'
                           + (f"<b>{num(gm[i])}</b>" if len(ids) <= 6 or k in (0, len(ids) - 1) or gm[i] == gm.max() else "") + "</i>" for k, i in enumerate(ids))
            span = f"{years[0]}–{years[-1]}" if len(years) > 1 else str(years[0])
            panels.append(f'<li><h5>{e(name)}</h5><div class="plot" style="{self.zones[id(S)]}"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'
                          f'<polyline points="{line}" stroke="#7f8da8"/></svg>{dots}</div><p><span>Open water</span><span>Upstream</span></p><small>{len(ids)} sites, {span}</small></li>')
            ratios.append(gm[ids[-1]] / gm[ids[0]])
            rows += [[name, self.site_name(i), k + 1, num(gm[i])] for k, i in enumerate(ids)]
        text = ""
        if ratios:
            up = [r for r in ratios if r > 1]
            which = f"all {len(up)}" if len(up) == len(ratios) else f"{len(up)} of the {len(ratios)}"
            text = (f"In {which} waterways, levels at the site farthest upstream were {one(min(up)).removesuffix('.0')} to {max(up):.0f} times as high as at the site "
                    "nearest open water." if len(up) > 1 else "")
        g, a, p = self.ranges()
        return self.legend(g, a, p) + f'<ol class="upstream">{"".join(panels)}</ol>' + table(["Waterway", "Site", "Order from open water", "Geometric mean"], rows), text

    def every_site(self) -> str:
        """Sites down the side, seasons across: each cell is that season's rating. cwqt.js adds the tooltips."""
        c, y = self.c, self.c.site_year
        cells = {(int(r.site_id), int(r.year)): r for r in y.itertuples()}
        have = c.sites[c.sites.site_id.isin(y.site_id)]
        body = []
        for wb, g in have.groupby("waterbody"):
            body.append(f'<tr class="group"><th colspan="{len(c.years) + 1}">{e(wb)}</th></tr>')
            for _, sid in sorted((self.site_name(i, wb), int(i)) for i in g.site_id):
                row = []
                for year in c.years:
                    r = cells.get((sid, year))
                    row.append("<td></td>" if r is None else f'<td class="{r.category}{" few" if r.n < c.MIN_N else ""}" data-n="{int(r.n)}">{num(r.geomean)}</td>')
                body.append(f'<tr><th>{self.site_link(sid, wb)}</th>{"".join(row)}</tr>')
        head = "".join(f"<th>{v}</th>" for v in c.years)
        g, a, p = self.ranges()
        return (self.legend(g, a, p, ("none", "Not sampled"), ("dotted", f"Fewer than {c.MIN_N} samples"))
                + f'<div class="matrix" tabindex="0" role="region" aria-label="Every site, every season"><table><thead><tr><th>Site</th>{head}</tr></thead>'
                  f'<tbody>{"".join(body)}</tbody></table></div>')

    def site_pdfs(self) -> str:
        c, parts = self.c, []
        listed = c.sites[c.sites.site_id.isin(c.pdfs.keys())]
        for wb, g in listed.groupby("waterbody"):
            items = "".join(f"<li>{self.site_link(i, wb)}</li>" for _, i in sorted((self.site_name(i, wb), i) for i in g.site_id))
            parts.append(f'<details><summary>{e(wb)} <span class="muted">{count(len(g), "site")}</span></summary><ul>{items}</ul></details>')
        return f'<div class="site-pdfs">{"".join(parts)}</div>'


def build(c: SimpleNamespace, fill, template: str) -> str:
    """The All years view. `c` is the same as for the season views, plus the settings cwqt_visualize.py adds."""
    t = Topics(c)
    s, ratio = c.season, t.wet_dry_ratio()
    weather, weather_text = t.dry_wet(s, f"all {len(s):,} regular-season samples since {t.first}")
    by_waterbody, by_waterbody_text = t.weather_by_waterbody()
    waterbodies, waterbodies_note = t.all_waterbodies()
    upstream, upstream_text = t.upstream()
    kinds = t.kinds()
    level = t.s.groupby("kind").mpn.apply(c.geomean)
    values = {
        "FIRST": t.first, "LAST": t.last, "LIMIT": c.LIMIT, "GOOD_MAX": c.GOOD_MAX, "ADVISORY_MAX": c.ADVISORY_MAX, "MIN_N": c.MIN_N,
        "WET_IN": c.WET_IN, "WET_RATIO": one(ratio), "WET_SHARE": f"{100 * (s.wet == 1).mean():.0f}%", "N_WATERBODIES": s.waterbody.nunique(),
        "DRY_WET": weather, "DRY_WET_TEXT": weather_text, "RAIN_RANGES": t.rain_ranges(), "RECOVERY": t.recovery(),
        "WEATHER_WATERBODIES": by_waterbody, "WEATHER_WATERBODIES_TEXT": by_waterbody_text, "RAIN_CREDIT": t.rain_credit(),
        "WATERBODIES": waterbodies, "WATERBODIES_NOTE": waterbodies_note, "KIND_LEVELS": t.kind_levels(),
        "UPSTREAM": upstream, "UPSTREAM_TEXT": upstream_text, "N_KINDS": len(kinds),
        "LOWEST": num(level[kinds].min()), "HIGHEST": num(level[kinds].max()), "EVERY_SITE": t.every_site(), "SITE_PDFS": t.site_pdfs(), "RAIN_ICON": RAIN, "DROP_ICON": DROP}
    if c.gi is not None and len(c.gi):
        gi_water, gi_note = t.gi_waterbodies()
        values.update(t.gi_facts(), GI_YEARS=t.gi_by_year(), GI_BOROUGHS=t.gi_boroughs(), GI_TYPES=t.gi_types(), GI_WATERBODIES=gi_water, GI_NOTE=gi_note)
    else:
        missing = '<p class="fine">The green infrastructure data isn\'t available right now.</p>'
        values.update({k: "–" for k in ("GI_BUILT", "GI_PIPELINE", "GI_COMBINED", "GI_DOWNLOADED")}, GI_NOTE="",
                      **{k: missing for k in ("GI_YEARS", "GI_BOROUGHS", "GI_TYPES", "GI_WATERBODIES")})
    rain = t.rain_credit()
    values.update(UNDER_RAIN=under_chart(rain, "3_rainfall_effect.png"), UNDER_RECOVERY=under_chart(rain, "4_rain_recovery.png"),
                  UNDER_GI=under_chart(file="5_green_infrastructure.png"), UNDER_WATERBODIES=under_chart(file="2_waterbody_comparison.png"),
                  UNDER_SITES=under_chart(file="7_site_by_season_heatmap.png"))
    return fill(template, values)
