"""
The season views of the Results & Trends page: one for the current season and one for each past season.

cwqt_visualize.py calls build() with its data and settings; this file works out each season's figures and
writes them as HTML. The wording and order of the sections are in the templates, which are plain HTML:

  templates/season-live.html      the current season while samples are coming in: the latest results by
                                  waterbody, the past 30 days beside recent rain, the season so far
  templates/season-summary.html   a finished season (and every past one): ratings, waterbodies, week by
                                  week, dry and wet weather, green infrastructure, biggest changes

The current season uses the "live" view until OFF_SEASON_AFTER_DAYS (33) days pass without a new sample,
then the "summary" view. The next season takes over with its first regular-season sample. (Samples taken in
winter, November to April, don't extend a season or start one.)

The charts are ordinary HTML and CSS (no images), so they stay sharp and readable on phones.
"""
from __future__ import annotations

import html
import math
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import pandas as pd

OFF_SEASON_AFTER_DAYS = 33
QUIET_WEEK = 0.25           # a week with under this share of the season's busiest week's samples is drawn faded

e = html.escape


@dataclass
class View:
    """One view of the charts page."""
    body: str              # the HTML that goes under the buttons
    description: str       # one or two sentences with the season's main numbers, for search engines


# ---- small helpers --------------------------------------------------------------------------

def count(n: int, one: str, many: str = "") -> str:
    """count(1, 'site') -> '1 site'; count(12, 'site') -> '12 sites'"""
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def day(d, year: bool = False) -> str:
    return f"{d:%b %-d, %Y}" if year else f"{d:%b %-d}"


def long_day(d, year: bool = False) -> str:
    return f"{d:%B %-d, %Y}" if year else f"{d:%B %-d}"


def inches(v: float) -> str:
    return "less than 0.01 inches" if 0 < v < 0.005 else f"{v:.2f} inches"


def num(v) -> str:
    return "–" if v is None or not np.isfinite(v) else f"{v:,.0f}"


def tip(title: str, *lines: str, tab: bool = False) -> str:
    """The attributes that give a mark its tooltip (shown on hover and tap). tab=True also lets the Tab
    key reach it, for the few marks whose numbers aren't written anywhere else on the page."""
    text = "|".join([title, *lines])
    return (' tabindex="0"' if tab else "") + f' role="img" aria-label="{e(", ".join([title, *lines]))}" data-tip="{e(text)}"'


class Scale:
    """A log scale for bacteria levels, as positions from 0 to 100%."""

    def __init__(self, lo: float, hi: float, ticks: list[int]):
        self.lo, self.hi, self.ticks = math.log10(lo), math.log10(hi), ticks

    def at(self, v: float) -> float:
        return round(100 * min(1, max(0, (math.log10(max(v, 1)) - self.lo) / (self.hi - self.lo))), 2)


SEASON_SCALE = Scale(8, 6000, [10, 35, 104, 1000])           # seasonal and 30-day geometric means
SAMPLE_SCALE = Scale(8, 30000, [10, 35, 104, 1000, 10000])   # single results, up to the test's limit

DROP = ('<svg viewBox="-6.5 -12 13 18.5" aria-hidden="true"><path d="M0 -11 L4.763 -2.75 A5.5 5.5 0 1 1 -4.763 -2.75 Z"/></svg>')
SUN = ('<svg class="wx" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3.8" fill="#fab219"/>'
       '<path d="M10 1.8v2.4M10 15.8v2.4M1.8 10h2.4M15.8 10h2.4M4.2 4.2l1.7 1.7M14.1 14.1l1.7 1.7M4.2 15.8l1.7-1.7M14.1 5.9l1.7-1.7" '
       'stroke="#d98e00" stroke-width="1.7" stroke-linecap="round" fill="none"/></svg>')
RAIN = ('<svg class="wx" viewBox="0 0 20 20" aria-hidden="true"><path d="M5.6 12.2a3.6 3.6 0 0 1-.3-7.2 4.9 4.9 0 0 1 9.4.9 3.2 3.2 0 0 1-.2 6.3z" '
        'fill="#8a9ab8"/><path d="M6.6 14.4l-.9 2.6M10.3 14.4l-.9 2.6M14 14.4l-.9 2.6" stroke="#0d4ab2" stroke-width="1.7" stroke-linecap="round"/></svg>')


# ---- the pieces -----------------------------------------------------------------------------

class Builder:
    """Everything the season views need, worked out once. `c` holds the settings and data that
    cwqt_visualize.py passes in (see build())."""

    def __init__(self, c: SimpleNamespace):
        self.c = c
        self.names = {int(r.site_id): (c.heading(r.site, r.waterbody, r.borough, r.neighborhood)[0], r.waterbody)
                      for r in c.sites.itertuples()}
        self.zones = {id(s): self._zones(s) for s in (SEASON_SCALE, SAMPLE_SCALE)}

    # -- names, links and shared bits --

    def site_name(self, sid: int, wb: str = "") -> str:
        """'Pier 40, Hudson River', or just 'Pier 40' under its own waterbody's heading."""
        name = self.names[int(sid)][0]
        return name[: -len(wb) - 2] if wb and name.endswith(f", {wb}") else name

    def site_link(self, sid: int, wb: str = "") -> str:
        name, pdf = e(self.site_name(sid, wb)), self.c.pdfs.get(int(sid))
        return f'<a href="{e(pdf)}" target="_blank" rel="noopener">{name}</a>' if pdf else name

    def _zones(self, s: Scale) -> str:
        a, b = s.at(self.c.GOOD_MAX), s.at(self.c.ADVISORY_MAX)
        return f"--a:{a}%;--b:{b}%"

    def label(self, cat: str) -> str:
        return {"good": "Good", "advisory": "Advisory", "poor": "Poor"}[cat]

    def axis(self, s: Scale) -> str:
        ticks = "".join(f'<span style="left:{s.at(t)}%">{t:,}</span>' for t in s.ticks)
        return f'<span class="ticks" aria-hidden="true">{ticks}</span>'

    def legend(self, *items: tuple[str, str]) -> str:
        return '<ul class="key">' + "".join(f'<li><i class="{cls}"></i>{e(text)}</li>' for cls, text in items) + "</ul>"

    def ranges(self) -> tuple:
        g, a = self.c.GOOD_MAX, self.c.ADVISORY_MAX
        return ("good", f"{g} or less"), ("advisory", f"{g} to {a}"), ("poor", f"Over {a}")

    # -- ratings: one drop per site --

    def ratings(self, st: pd.DataFrame) -> str:
        """Sites grouped by rating, one drop each. st: site_id, geomean, n, category. Sites with fewer than
        MIN_N samples get their own "not rated" group."""
        rated, few = st[st.n >= self.c.MIN_N], st[st.n < self.c.MIN_N]
        parts = []
        for cat, text in self.ranges():
            g = rated[rated.category == cat].sort_values("geomean")
            parts.append(self._rating(cat, self.label(cat), text, g))
        if len(few):
            parts.append(self._rating("few", "Not rated", f"Under {self.c.MIN_N} samples", few.sort_values("geomean")))
        return f'<div class="ratings">{"".join(parts)}</div>'

    def _rating(self, cls: str, name: str, text: str, g: pd.DataFrame) -> str:
        drops = "".join(
            f'<li class="drop {r.category}{" few" if r.n < self.c.MIN_N else ""}"{tip(self.site_name(r.site_id), f"{num(r.geomean)} MPN / 100 ml", count(r.n, "sample"))}>{DROP}</li>'
            for r in g.itertuples())
        return (f'<div class="rating {cls}"><p class="rating-n"><b>{len(g)}</b> {e(name)}</p>'
                f'<p class="rating-d">{e(text)}</p><ul class="drops">{drops}</ul></div>')

    def month(self) -> pd.DataFrame:
        """The samples in the 30-day window, which ends on the program's latest sampling day."""
        c, w = self.c, self.c.win
        return c.samples[(c.samples.date >= w.window_start.iloc[0]) & (c.samples.date <= w.window_end.iloc[0])]

    def month_ratings(self) -> str:
        """The live view's past 30 days: waterbodies grouped by rating, one named drop each. All of them are
        rated, and those with fewer than MIN_N samples have a dashed outline."""
        c = self.c
        t = self.month().groupby("waterbody").agg(geomean=("mpn", c.geomean), n=("mpn", "size"), sites=("site_id", "nunique")).sort_values("geomean")
        t["category"] = [c.category(v) for v in t.geomean]
        parts = []
        for cat, text in self.ranges():
            g = t[t.category == cat]
            items = "".join(
                f'<li class="{cat}{" few" if r.n < c.MIN_N else ""}"{tip(r.Index, f"{num(r.geomean)} MPN / 100 ml", f"{count(r.sites, 'site')}, {count(r.n, 'sample')}")}>'
                f'<span class="mini">{DROP}</span>{e(r.Index)} <b>{num(r.geomean)}</b></li>' for r in g.itertuples())
            parts.append(f'<div class="rating"><p class="rating-n"><b>{len(g)}</b> {self.label(cat)}</p><p class="rating-d">{e(text)}</p>'
                         f'<ul class="named">{items}</ul></div>')
        return f'<div class="ratings compact">{"".join(parts)}</div>'

    # -- waterbodies: one row each, opening to its sites --

    def waterbody_table(self, rows: list[dict], scale: Scale, heads: dict) -> str:
        """rows: name, value, cat, dots (each site's value), few (too few samples to rate), cells
        [(class, html)], detail (html)."""
        head = (f'<div class="wb-head" aria-hidden="true"><span>Waterbody</span>{self.axis(scale)}'
                + "".join(f'<span class="{cls}">{e(h)}</span>' for cls, h in heads.items()) + "</div>")
        out = []
        for r in rows:
            dots = "".join(f'<i class="site" style="left:{scale.at(v)}%"></i>' for v in r["dots"])
            main = f'<i class="mean {r["cat"]}{" few" if r["few"] else ""}" style="left:{scale.at(r["value"])}%"></i>'
            cells = "".join(f'<span class="{cls}">{h}</span>' for cls, h in r["cells"])
            out.append(f'<details class="wb"><summary><span class="wb-name">{e(r["name"])}</span>'
                       f'<span class="track" style="{self.zones[id(scale)]}" aria-hidden="true">{dots}{main}</span>{cells}</summary>'
                       f'{r["detail"]}</details>')
        return f'<div class="wbs">{head}{"".join(out)}</div>'

    def _site_list(self, g: pd.DataFrame, wb: str, note) -> str:
        """The sites under an opened waterbody. g: site_id, value, cat (few: too few samples to rate)."""
        items = "".join(
            f'<li><span class="mini {r.cat}{" few" if r.few else ""}">{DROP}</span><span>{self.site_link(r.site_id, wb)}</span>'
            f'<b>{num(r.value)}</b><small>{e(note(r))}</small></li>'
            for r in g.sort_values("value").itertuples())
        return f'<ul class="wb-sites">{items}</ul>'

    def season_waterbodies(self, s: pd.DataFrame, sy: pd.DataFrame, prev: int | None) -> str:
        c, rows = self.c, []
        before = self._year_stats(prev) if prev else None
        for wb, g in s.groupby("waterbody"):
            st = sy[sy.site_id.isin(g.site_id)]
            gm, few = c.geomean(g.mpn), len(g) < c.MIN_N
            over = 100 * (g.mpn > c.LIMIT).mean()
            change = "–" if prev else ""
            if before is not None:
                pct, n = self._change(st, before)
                if n:
                    change = self._arrow(pct)
            t = pd.DataFrame({"site_id": st.site_id, "value": st.geomean, "cat": st.category, "few": st.n < c.MIN_N, "n": st.n})
            rows.append({"name": wb, "value": gm, "cat": c.category(gm), "few": few, "dots": list(st.geomean),
                         "cells": [("gm", f"<b>{num(gm)}</b>"), ("chg", change),
                                   ("over", f"{over:.0f}%<em> over {c.LIMIT}</em>"),
                                   ("size", f"{count(st.site_id.nunique(), 'site')}, {count(len(g), 'sample')}")],
                         "detail": self._site_list(t, wb, lambda r: count(r.n, "sample"))})
        rows.sort(key=lambda r: r["value"])
        heads = {"gm": "Geomean", "chg": f"Since {prev}" if prev else "", "over": f"Over {c.LIMIT}", "size": "Sampled"}
        return self.waterbody_table(rows, SEASON_SCALE, heads)

    def latest_waterbodies(self) -> str:
        """The live view's table: each waterbody's most recent sampling day in the last 30 days."""
        c, rows = self.c, []
        last = c.samples.date.max()
        recent = c.samples[c.samples.date > last - pd.Timedelta(days=30)]
        month = self.month().groupby("waterbody").mpn.apply(c.geomean)
        for wb, g in recent.groupby("waterbody"):
            d = g.date.max()
            now = g[g.date == d]
            gm, gm30 = c.geomean(now.mpn), month.get(wb, np.nan)
            t = pd.DataFrame({"site_id": now.site_id, "value": now.mpn, "cat": [c.category(v) for v in now.mpn], "few": False,
                              "censor": now.censor})
            sign = lambda r: {"<": "less than ", ">": "more than "}.get(r.censor, "")
            rows.append({"name": wb, "value": gm, "cat": c.category(gm), "few": False, "dots": list(now.mpn),
                         "cells": [("gm", f"<b>{num(gm)}</b>"), ("chg", f"{num(gm30)}<em> over 30 days</em>"),
                                   ("over", f"{(now.mpn > c.LIMIT).sum()} of {len(now)}<em> over {c.LIMIT}</em>"),
                                   ("size", f"{long_day(d)}")],
                         "detail": self._site_list(t, wb, lambda r: (sign(r) + f"{r.value:,.0f}") if sign(r) else "")})
        rows.sort(key=lambda r: r["value"])
        return self.waterbody_table(rows, SAMPLE_SCALE, {"gm": "Latest", "chg": "30 days", "over": f"Over {c.LIMIT}", "size": "Sampled"})

    # -- week by week --

    def weeks(self, s: pd.DataFrame) -> pd.DataFrame:
        """One row per week of sampling: its main sampling day, shares by range, and rain."""
        w = s.assign(week=s.date - pd.to_timedelta(s.date.dt.dayofweek, unit="D"))
        c, rows = self.c, []
        for _, g in w.groupby("week"):
            rain = g.rain_in.dropna()
            rows.append({"date": g.date.mode().iloc[0], "n": len(g), "sites": g.site_id.nunique(),
                         "good": (g.mpn <= c.GOOD_MAX).mean() * 100, "poor": (g.mpn > c.ADVISORY_MAX).mean() * 100,
                         "over": (g.mpn > c.LIMIT).mean() * 100, "rain": rain.mean() if len(rain) >= len(g) / 2 else np.nan})
        t = pd.DataFrame(rows)
        t["advisory"] = 100 - t.good - t.poor
        t["quiet"] = t.n < QUIET_WEEK * t.n.max()         # e.g. only one waterbody: not a fair picture of the week
        # weeks skipped since the row before, shown as gaps
        t["gap"] = (t.date.diff().dt.days.fillna(7) / 7).round().astype(int) - 1
        return t

    def weeks_chart(self, t: pd.DataFrame, slots: int = 0) -> str:
        """Two panels sharing one row of weeks: shares of samples by range, and rain."""
        c = self.c
        top = float(np.nanmax(t.rain)) if t.rain.notna().any() else 1.0
        rmax = next((m for m in (0.5, 1, 2, 3, 4, 6, 8, 12, 20) if top <= m), math.ceil(top))
        cols, month = [], None
        empty = '<li class="blank" aria-hidden="true"></li>'
        for r in t.itertuples():
            cols += [empty] * max(0, r.gap)
            wet = r.rain >= c.WET_IN if np.isfinite(r.rain) else None
            rain_text = "Rainfall not available yet" if wet is None else f"{r.rain:.2f} in of rain ({'wet' if wet else 'dry'} weather)"
            segs = "".join(f'<i class="{k}" style="height:{getattr(r, k):.2f}%"></i>' for k in ("good", "advisory", "poor") if getattr(r, k) > 0.01)
            bar = "" if wet is None else f'<i class="{"wet" if wet else "dry"}" style="height:{100 * min(r.rain, rmax) / rmax:.2f}%"></i>'
            m = f"<b>{r.date:%b}</b>" if r.date.month != month else ""
            month = r.date.month
            about = tip(long_day(r.date), f"{r.over:.0f}% of {count(r.n, 'sample')} over {c.LIMIT}",
                        f"{r.good:.0f}% at {c.GOOD_MAX} or less", rain_text, *(["Few sites were sampled this week"] if r.quiet else []))
            cols.append(f'<li{" class=quiet" if r.quiet else ""}{about}><span class="stack">{segs}</span><span class="rain">{bar}</span>'
                        f'<span class="x">{m}<em>{r.date.day}</em></span></li>')
        cols += [empty] * max(0, slots - len(cols))
        fmt = lambda v: f"{v:g}"
        table = "".join(f"<tr><th>{day(r.date)}</th><td>{r.n}</td><td>{r.good:.0f}%</td><td>{r.advisory:.0f}%</td><td>{r.poor:.0f}%</td>"
                        f"<td>{'–' if not np.isfinite(r.rain) else f'{r.rain:.2f} in'}</td></tr>" for r in t.itertuples())
        g, a, p = self.ranges()
        return (self.legend(p, a, g, *([("faded", "Faded: few sites sampled")] if t.quiet.any() else []))
                + f'<div class="weeks"><div class="y y1" aria-hidden="true"><span>100%</span><span>50%</span><span>0</span></div>'
                  f'<div class="y y2" aria-hidden="true"><span>{fmt(rmax)} in</span><span>0</span></div><ol>{"".join(cols)}</ol></div>'
                + self.legend(("wet", f"Rain, at least {c.WET_IN} inches (wet weather)"), ("dry", f"Rain, less than {c.WET_IN} inches"))
                + f'<details class="as-table"><summary>Show as a table</summary><div class="scroll"><table><thead><tr><th>Sampled</th><th>Samples</th>'
                  f'<th>{e(g[1])}</th><th>{e(a[1])}</th><th>{e(p[1])}</th><th>Rain before</th></tr></thead><tbody>{table}</tbody></table></div></details>')

    def recent_days(self, t: pd.DataFrame, k: int = 5) -> str:
        """The live view's rain panel: the last few sampling days, rain beside the share of samples over the limit."""
        c, t = self.c, t[~t.quiet].tail(k).iloc[::-1]
        top = max(1.0, float(np.nanmax(t.rain)) if t.rain.notna().any() else 1.0)
        rows = []
        for r in t.itertuples():
            known = np.isfinite(r.rain)
            icon = "" if not known else RAIN if r.rain >= c.WET_IN else SUN
            fill = f'<i class="rain" style="width:{100 * r.rain / top:.1f}%"></i>' if known and r.rain > 0 else ""
            rain = (f'<span class="bar">{fill}</span><b>{r.rain:.2f} in</b>' if known
                    else '<span class="bar"></span><small>not in yet</small>')
            rows.append(f'<li><span class="when">{icon}{day(r.date)}</span>{rain}'
                        f'<span class="bar"><i class="over" style="width:{r.over:.1f}%"></i></span><b>{r.over:.0f}%</b></li>')
        return (f'<div class="recent"><p class="recent-head" aria-hidden="true"><span></span><span>Rain, 72 hours before</span>'
                f'<span>Samples over {c.LIMIT}</span></p><ol>{"".join(rows)}</ol></div>')

    # -- dry and wet weather --

    def rain_credit(self) -> str:
        """PRISM's credit, as its terms of use ask for it, under the charts that use rainfall."""
        text = e(self.c.RAIN_CREDIT).replace("prism.oregonstate.edu", '<a href="https://prism.oregonstate.edu" target="_blank" rel="noopener">prism.oregonstate.edu</a>')
        return f'<p class="fine">{text}.</p>' if text else ""

    def dry_wet(self, s: pd.DataFrame, samples: str = "the season's samples") -> tuple[str, str]:
        """(chart, the text above it)"""
        c = self.c
        parts = {k: s[s.wet == v] for k, v in (("dry", 0), ("wet", 1))}
        st = {k: (c.geomean(g.mpn), 100 * (g.mpn > c.LIMIT).mean(), len(g)) for k, g in parts.items() if len(g)}
        if not st:
            return "", "Rainfall for this season isn't available yet."
        top = max(v[0] for v in st.values())
        rows = []
        for k, icon, name in (("dry", SUN, "Dry weather"), ("wet", RAIN, "Wet weather")):
            if k not in st:
                rows.append(f'<li><span class="when">{icon}{name}</span><small>No samples</small></li>')
                continue
            gm, over, n = st[k]
            rows.append(f'<li><span class="when">{icon}{name}</span><span class="bar"><i class="{c.category(gm)}" style="width:{100 * gm / top:.1f}%"></i></span>'
                        f'<b>{num(gm)}</b><small>{over:.0f}% of {count(n, "sample")} over {c.LIMIT}</small></li>')
        text = ""
        if len(st) == 2:
            (d, do, _), (w, wo, _) = st["dry"], st["wet"]
            text = (f"Bacteria levels were {w / d:.1f} times as high in wet weather as in dry weather." if w >= 1.15 * d else
                    f"Bacteria levels were {d / w:.1f} times as high in dry weather as in wet weather, which is unusual." if d >= 1.15 * w else
                    "Bacteria levels were about the same in dry and wet weather, which is unusual.") + " "
        text += f"The bars show the geometric mean of {samples} (MPN per 100 ml)."
        return f'<ul class="dw">{"".join(rows)}</ul><p class="fine">Wet weather means at least {c.WET_IN} inches of rain in the 72 hours before 8am on the sampling day.</p>{self.rain_credit()}', text

    # -- change from the season before --

    def _year_stats(self, y: int) -> pd.DataFrame:
        sy = self.c.site_year
        return sy[(sy.year == y) & (sy.n >= self.c.MIN_N)].set_index("site_id").geomean

    def _change(self, st: pd.DataFrame, before: pd.Series) -> tuple[float, int]:
        """Change in the geometric mean of the sites rated in both seasons (so a different mix of sites
        doesn't look like a change in water quality): (percent, number of sites)."""
        now = st[st.n >= self.c.MIN_N].set_index("site_id").geomean
        both = now.index.intersection(before.index)
        if not len(both):
            return 0.0, 0
        return 100 * (math.exp((np.log(now[both]) - np.log(before[both])).mean()) - 1), len(both)

    def _arrow(self, pct: float) -> str:
        """'▼ 44% lower', '▲ 20% higher', or from double on, '▲ 2.3 times as high'"""
        if abs(pct) < 0.5:
            return "No change"
        size, word = ((f"{abs(pct):.0f}%", "lower") if pct < 0 else (f"{pct:.0f}%", "higher") if pct < 100 else
                      (f"{1 + pct / 100:.1f}", "times as high"))
        times = "<i>×</i>" if pct >= 100 else ""
        return f'<span class="arrow" aria-hidden="true">{"▼" if pct < 0 else "▲"}</span>{size}{times}<em> {word}</em>'

    def biggest_changes(self, sy: pd.DataFrame, prev: int, k: int = 5) -> tuple[str, str]:
        before, now = self._year_stats(prev), sy[sy.n >= self.c.MIN_N].set_index("site_id").geomean
        both = now.index.intersection(before.index)
        t = pd.DataFrame({"now": now[both], "was": before[both]})
        t["pct"] = 100 * (t.now / t.was - 1)
        lower, higher = t[t.pct < 0], t[t.pct > 0]

        def side(g, title, cls):
            items = "".join(f'<li><span>{self.site_link(sid)}</span><b>{self._arrow(r.pct)}</b><small>{num(r.was)} to {num(r.now)}</small></li>'
                            for sid, r in g.iterrows())
            return f'<div class="{cls}"><h4>{title}</h4><ol>{items or "<li>None</li>"}</ol></div>'

        text = (f"{count(len(t), 'site')} {'was' if len(t) == 1 else 'were'} sampled often enough to rate in both seasons. Bacteria levels were lower "
                f"than in {prev} at {len(lower)} of them and higher at {len(higher)}.")
        return (f'<div class="changes">{side(lower.sort_values("pct").head(k), "Went down the most", "down")}'
                f'{side(higher.sort_values("pct", ascending=False).head(k), "Went up the most", "up")}</div>', text)

    # -- green infrastructure --

    def green_infrastructure(self, year: int | None) -> tuple[str, str, str]:
        """(title, text, chart): finished NYC installations by borough in a calendar year, or, with
        year=None, in the 12 months up to the latest DEP data."""
        c = self.c
        if c.gi is None or c.gi.empty or "borough" not in c.gi:
            return "Green infrastructure", "The green infrastructure data isn't available.", ""
        done = c.gi[c.gi.finished].dropna(subset=["built"])
        if year is None:
            end = c.gi_date
            start = end - pd.DateOffset(years=1)
            g = done[(done.built > start) & (done.built <= end)]
            title = "New green infrastructure, last 12 months"
            span = f"in the 12 months to {long_day(end, True)}, when DEP's data was last downloaded"
        else:
            g = done[done.built.dt.year == year]
            title, span = f"New green infrastructure in {year}", f"during {year}"
        cats = [("Vegetated", "veg"), ("Green-grey", "grey")]
        t = g.groupby(["borough", "category"]).size().unstack(fill_value=0).reindex(
            index=["Bronx", "Brooklyn", "Manhattan", "Queens", "Staten Island"], columns=[k for k, _ in cats], fill_value=0)
        t["total"] = t.sum(axis=1)
        unplaced = len(g) - int(t.total.sum())
        top = max(1, int(t.total.max()))
        rows = []
        for b, r in t.sort_values("total", ascending=False).iterrows():
            segs = "".join(f'<i class="{cls}" style="width:{100 * r[k] / top:.2f}%"></i>' for k, cls in cats if r[k])
            rows.append(f'<li{tip(b, count(int(r["Vegetated"]), "vegetated", "vegetated"), count(int(r["Green-grey"]), "green-grey", "green-grey"), tab=True)}>'
                        f'<span class="when">{b}</span><span class="bar">{segs}</span><b>{int(r.total):,}</b></li>')
        text = (f"New York City finished {count(len(g), 'green infrastructure installation')} {span}. These capture stormwater before "
                "it reaches the sewers." if len(g) else f"No green infrastructure installations are recorded as finished in New York City {span}.")
        note = []
        if year is None:
            note.append("DEP often adds finished projects months later, so recent totals can rise.")
        if unplaced:
            note.append(f"{count(unplaced, 'installation')} with no borough listed {'is' if unplaced == 1 else 'are'} left out of the bars.")
        note.append("New York City only. Source: NYC DEP.")
        return title, text, (self.legend(("veg", "Vegetated"), ("grey", "Green-grey")) + f'<ul class="gi">{"".join(rows)}</ul>'
                             f'<p class="fine">{" ".join(note)}</p>')

    # -- the two views --

    def _partner_note(self, s: pd.DataFrame) -> str:
        n = int((s.source != self.c.CWQT).sum())
        return f" This includes {count(n, 'sample')} from the {self.c.PARTNER}'s own monitoring." if n else ""

    def summary(self, y: int, current: bool, fill, template: str) -> View:
        c = self.c
        s, sy = c.season[c.season.year == y], c.site_year[c.site_year.year == y]
        years = sorted(int(v) for v in c.season.year.unique())
        prev = max((v for v in years if v < y), default=None)
        rated = sy[sy.n >= c.MIN_N]
        n = rated.category.value_counts()
        over = 100 * (s.mpn > c.LIMIT).mean()
        t = self.weeks(s)
        lead = [f"Community scientists and partner labs collected {count(len(s), 'sample')} at {count(s.site_id.nunique(), 'site')} over "
                f"{count(len(t), 'week')}, from {long_day(s.date.min())} to {long_day(s.date.max())}.{self._partner_note(s)}",
                f"{over:.0f}% of samples were over {c.LIMIT}, the limit for a single sample."]
        wet_weeks, known = int((t.rain >= c.WET_IN).sum()), int(t.rain.notna().sum())
        weeks_text = (f"In {wet_weeks} of the {known} weeks, sites had at least {c.WET_IN} inches of rain on average, which counts as "
                      "wet weather." if known else "")
        dw, dw_text = self.dry_wet(s)
        gi_title, gi_text, gi_chart = self.green_infrastructure(None if current else y)
        changes, changes_text = self.biggest_changes(sy, prev) if prev else ("", "")
        body = fill(template, {
            "SEASON": y, "LEAD": " ".join(lead), "RATINGS": self.ratings(sy),
            "RATINGS_TEXT": f"Of the {count(len(rated), 'site')} sampled often enough to rate, {n.get('good', 0)} were good, "
                            f"{n.get('advisory', 0)} advisory and {n.get('poor', 0)} poor.",
            "WATERBODIES": self.season_waterbodies(s, sy, prev), "WEEKS_TEXT": weeks_text, "WEEKS": self.weeks_chart(t),
            "SINCE_TEXT": f"The change since {prev} compares only sites rated in both seasons." if prev else "",
            "DRY_WET": dw, "DRY_WET_TEXT": dw_text, "GI_TITLE": gi_title, "GI_TEXT": gi_text, "GI_CHART": gi_chart,
            "CHANGES": (f'<section class="card" id="changes"><h3>What changed since {prev}</h3><p>{changes_text}</p>{changes}</section>'
                        if prev else ""),
            "GOOD_MAX": c.GOOD_MAX, "ADVISORY_MAX": c.ADVISORY_MAX, "LIMIT": c.LIMIT, "MIN_N": c.MIN_N})
        return View(body, f"{y} season: {len(s):,} samples at {s.site_id.nunique()} sites in and around New York City. {over:.0f}% were over the "
                          f"single-sample limit for Enterococcus bacteria. Results by waterbody, week and weather.")

    def main_day(self) -> pd.DataFrame:
        """The latest day most of the program was sampled (not a day with only a partner's few sites)."""
        c = self.c
        n = c.samples[c.samples.year == c.year].groupby("date").site_id.nunique()
        return c.samples[c.samples.date == n[n >= max(1, n.max() / 3)].index.max()]

    def live(self, y: int, fill, template: str) -> View:
        c = self.c
        s = c.season[c.season.year == y]
        t = self.weeks(s)
        now = self.main_day()
        d = now.date.iloc[0]
        over = 100 * (now.mpn > c.LIMIT).mean()
        days = c.samples[(c.samples.year == y) & (c.samples.date < d)].groupby("date").site_id.nunique()
        days = days[days >= max(1, now.site_id.nunique() / 3)]
        compared = ""
        if len(days):
            b = c.samples[c.samples.date == days.index.max()]
            compared = f", compared with {100 * (b.mpn > c.LIMIT).mean():.0f}% on {long_day(b.date.iloc[0])}"
        rain = now.rain_in.dropna()
        if len(rain) >= len(now) / 2:
            r, wet = rain.mean(), now[now.wet == 1].site_id.nunique()
            rain_text = (f"An average of {inches(r)} of rain fell in the 72 hours before, "
                         + ("not enough to count as wet weather." if not wet else "enough to count as wet weather at "
                            + ("every site." if wet == now.site_id.nunique() else f"{wet} of the sites."))
                         if r > 0 else "No rain fell at the sites in the 72 hours before.")
        else:
            rain_text = "Rainfall for that day isn't available yet."
        lead = (f"The latest samples were taken on {d:%A}, {long_day(d)}, at {count(now.site_id.nunique(), 'site')}. {over:.0f}% were over {c.LIMIT}, "
                f"the limit for a single sample{compared}. {rain_text}")
        win = c.win
        dw, dw_text = self.dry_wet(s)
        gi_title, gi_text, gi_chart = self.green_infrastructure(None)
        body = fill(template, {
            "SEASON": y, "LEAD": lead, "LATEST": self.latest_waterbodies(),
            "WINDOW": f"{day(win.window_start.iloc[0])} to {day(win.window_end.iloc[0])}", "RATINGS_30": self.month_ratings(),
            "RECENT": self.recent_days(t),
            "WEEKS": self.weeks_chart(t, slots=c.USUAL_WEEKS),
            "SO_FAR": f"{count(len(s), 'sample')} at {count(s.site_id.nunique(), 'site')} over {count(len(t), 'week')} so far.{self._partner_note(s)}",
            "DRY_WET": dw, "DRY_WET_TEXT": dw_text, "GI_TITLE": gi_title, "GI_TEXT": gi_text, "GI_CHART": gi_chart,
            "GOOD_MAX": c.GOOD_MAX, "ADVISORY_MAX": c.ADVISORY_MAX, "LIMIT": c.LIMIT, "MIN_N": c.MIN_N})
        return View(body, f"Latest water quality results for New York City waterways: {long_day(d, True)}, {now.site_id.nunique()} sites, "
                          f"{over:.0f}% over the single-sample limit for Enterococcus bacteria. Updated through the {y} season.")


def build(c: SimpleNamespace, fill, templates: dict[str, str]) -> tuple[dict[int, View], bool]:
    """({season: View}, whether the current season is still being sampled). `fill` puts values into a
    template; templates has "live" and "summary"."""
    years = sorted(int(v) for v in c.season.year.unique())
    c.year = years[-1]
    last = c.samples.date[c.samples.date.dt.month.between(5, 10)].max()         # leaving out winter samples
    in_season = last.year == c.year and (c.today - last.normalize()).days < OFF_SEASON_AFTER_DAYS
    b = Builder(c)
    views = {y: b.live(y, fill, templates["live"]) if y == c.year and in_season
             else b.summary(y, y == c.year, fill, templates["summary"]) for y in years}
    return views, in_season
