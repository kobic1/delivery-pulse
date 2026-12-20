#!/usr/bin/env python3
"""Every column of the time charts keeps its axis label, at every width.

The labels have two lines: line 1 is the short part of the period (the day a week starts, the month, the quarter; "*" on the running one), line 2 its context only where it changes
(week: the month, with the year at the first column and in January; month and quarter: the year). Checked for Epic Dev Cycle Time, Epics by AI, Pull Requests Waiting (when drawn),
Security (when drawn), Created and Closed per Week and CFB Fixed (Month, Quarter), for Week, Month and Quarter, at 1400 px and at phone width (400 px), on the fictitious page:

- one line-1 label per column, and line 1 is the period of the same row of the chart's own data table (an independent rendering of the same rows), recounted here from the ISO dates;
- every line-2 label says the month or year that its column starts (the first column's may give way to the next one's when they would touch; then the next carries the year);
  every column where the month (week) or year (month, quarter) changes, except the first, has one;
- no two labels of a line overlap, and no label runs past the plot's edges (so none is clipped).

A self-test puts back the old rule (every other label hidden) and the check must fail.

    python3 axis_labels_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse axis labels")
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# the axis labels of one svg: line 1 = a middle-anchored text in the axis ink; line 2 = the text right after it, 14px lower
READ = """((sel, tsel) => {
  const svg = document.querySelector(sel); if (!svg) return null;
  const vb = svg.viewBox.baseVal, out = [];
  [...svg.querySelectorAll('text')].forEach(t => {
    if (t.getAttribute('fill') !== '#4A4F57' || t.getAttribute('text-anchor') !== 'middle') return;
    const n = t.nextElementSibling, y = +t.getAttribute('y'), b = t.getBBox();
    const two = n && n.tagName === 'text' && +n.getAttribute('y') === y + 14 && n.getAttribute('fill') === '#5A5F6B' ? n : null, b2 = two ? two.getBBox() : null;
    out.push({l1: t.textContent, x1: [b.x, b.x + b.width], l2: two ? two.textContent : '', x2: b2 ? [b2.x, b2.x + b2.width] : null});
  });
  const rows = tsel ? [...document.querySelectorAll(tsel)].map(th => th.textContent.trim()) : null;
  return {vb: [vb.x, vb.x + vb.width], labels: out, rows};
})"""

CHARTS = [   # (name, svg selector, data table first-column selector, group): group "gran" follows Group By, "week" is always weekly
    ("Epic Dev Cycle Time", "#eff-chart svg", "#eff-data tbody th", "gran"),
    ("Epics by AI", "#ai-chart svg", "#ai-data tbody th", "gran"),
    ("Pull Requests Waiting", "#pr-chart svg", "#pr-data tbody th", "gran"),
    ("Security", "#sec-chart svg", "#sec-data tbody th", "gran"),
    ("Created and Closed per Week", "#bug-chart .bpanel:nth-child(2) svg.plot", "#bug-data tbody th", "week"),
]


def page(template=None):
    data = MS.make(MS.il_today())
    data["build"] = {"sha": "abc1234", "dirty": False, "at": "2026-01-01T00:00+02:00"}
    return ctx.write(kit.wrap(MS.render_page(data, template) if template else MS.render_page(data, ctx.template)), "axis")


def load(url, width, hash_):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(width, 900, mobile=width < 700)
    ch.goto(url + hash_)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.5)


def read(sel, tsel):
    return ctx.chrome.js(READ + f"({sel!r}, {tsel!r})")


def key_of(text, gran):
    """A table cell (2026-10-19, 2026-10, 2026-Q4, with or without *) as (year, month index or quarter, day)."""
    s = text.replace("*", "")
    if gran == "week":
        return int(s[:4]), int(s[5:7]) - 1, int(s[8:10])
    if gran == "month":
        return int(s[:4]), int(s[5:7]) - 1, 1
    return int(s[:4]), (int(s[6]) - 1) * 3, 1


def problems(name, r, gran):
    if r is None:
        return []
    bad, L = [], r["labels"]
    keys = sorted(key_of(x, gran) for x in r["rows"]) if r["rows"] is not None else None
    if keys is not None and len(L) != len(keys):
        return [f"{name} {gran}: {len(L)} line-1 labels for {len(keys)} periods"]
    for i, a in enumerate(L):
        if keys is None:
            break
        y, m, d = keys[i]
        want1 = (str(d) if gran == "week" else MON[m] if gran == "month" else f"Q{m // 3 + 1}") + ("*" if i == len(L) - 1 else "")
        if a["l1"] != want1:
            bad.append(f"{name} {gran} column {i}: line 1 {a['l1']!r}, want {want1!r}")
        py, pm = (keys[i - 1][0], keys[i - 1][1]) if i else (None, None)
        newY, newM = i == 0 or py != y, i == 0 or pm != m
        want2 = (MON[m] + (f" {y}" if newY else "")) if gran == "week" and newM else (str(y) if gran != "week" and newY else "")
        gave_way = i == 1 and not L[0]["l2"] and gran == "week" and a["l2"] == MON[m] + f" {y}"
        if a["l2"] and a["l2"] != want2 and not gave_way:
            bad.append(f"{name} {gran} column {i}: line 2 {a['l2']!r}, want {want2!r}")
        if i and want2 and not a["l2"]:
            bad.append(f"{name} {gran} column {i}: no line 2 where the {'month' if gran == 'week' else 'year'} changes (want {want2!r})")
    for ln in ("x1", "x2"):
        xs = [a[ln] for a in L if a[ln]]
        for p, q in zip(xs, xs[1:]):
            if q[0] < p[1]:
                bad.append(f"{name} {gran}: line {ln[1]} labels overlap ({p} and {q})")
        for x in xs:
            if x[0] < r["vb"][0] - 0.5 or x[1] > r["vb"][1] + 0.5:
                bad.append(f"{name} {gran}: a line {ln[1]} label at {x} runs past the plot {r['vb']}")
    return bad


def check_page(t, url, width):
    drawn = set()
    for gran in ("week", "month", "quarter"):
        load(url, width, f"#r=27.1&g={gran}")
        for name, sel, tsel, grp in CHARTS:
            if grp == "week" and gran != "week":
                continue
            r = read(sel, tsel)
            if r is not None and r["labels"]:
                drawn.add(name)
            for b in problems(name, r, "week" if grp == "week" else gran):
                t.check(False, f"{width}px: {b}")
    for cg in ("month", "quarter"):
        load(url, width, f"#r=27.1&cg={cg}")
        r = read("#cfb-chart svg", "#cfb-table tbody tr:not(.total) th")
        if r is not None and r["labels"]:
            drawn.add("CFB Fixed")
        for b in problems("CFB Fixed", r, cg):
            t.check(False, f"{width}px: {b}")
    for need in ("Epic Dev Cycle Time", "Epics by AI", "Created and Closed per Week", "CFB Fixed"):
        t.check(need in drawn, f"{width}px: {need} drew no axis labels")
    t.check(not ctx.chrome.console_errors(), f"console error {ctx.chrome.console_errors()[:2]}")
    t.note(f"{width}px: checked {sorted(drawn)}")


@SUITE.test("every_column_keeps_its_label_at_1400px")
def _(t: T):
    check_page(t, page(), 1400)


@SUITE.test("every_column_keeps_its_label_at_phone_width")
def _(t: T):
    check_page(t, page(), 400)


@SUITE.test("selftest_the_check_fails_when_every_other_label_is_hidden")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    old = "    g += axisSvg(cx(i), b2 + 16, ax[i]);"
    if old not in src:
        raise kit.Skip("this template has no shared axis labels")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(old, "    if ((last - i) % 2 === 0) g += axisSvg(cx(i), b2 + 16, ax[i]);"))
    url = page(Path(f.name))
    Path(f.name).unlink()
    load(url, 1400, "#r=27.1&g=week")
    t.check(bool(problems("Epics by AI", read("#ai-chart svg", "#ai-data tbody th"), "week")), "the check passed with every other label hidden: it is blind")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
