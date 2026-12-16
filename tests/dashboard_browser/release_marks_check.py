#!/usr/bin/env python3
"""Quality section: the last day of each release is marked on both bug charts (a dashed vertical line, the release name above the top chart).

The release end days are the Jira version windows the page holds (data["windows"]). Proved against the fixture's own windows and the page's own bars, never against the page's marks:
  * exactly the releases whose last day falls inside the 26 weeks shown get a line in each of the two charts, named above the top one;
  * a line sits inside the slot of the week that holds the release's last day, at the end of that day (a Sunday ends on the right edge of its slot);
  * a release that ended before the first week, or ends after the last, gets none; the hover (title) says when it ended;
  * the marks add no hover groups or links (the chart's own marks are unchanged), and a page with no windows still draws.

    python3 release_marks_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse release marks on the bug charts")
WEEKS = 26

READ = """(() => {
  const svgs = [...document.querySelectorAll('#bug-chart svg.plot')];
  const lines = svgs.map(s => [...s.querySelectorAll('line[stroke-dasharray="4 3"]')].map(l => +l.getAttribute('x1')));
  const labels = [...svgs[0].querySelectorAll('text')].filter(t => t.querySelector('title')).map(t => ({x: +t.getAttribute('x'), text: t.lastChild.textContent, tip: t.querySelector('title').textContent}));
  const bars = [...svgs[1].querySelectorAll('rect[fill="#868B97"]')].map(r => +r.getAttribute('x') + +r.getAttribute('width') + 1);       // a created bar ends 1px left of its week's centre
  const groups = document.querySelectorAll('#bug-chart a.cl, #bug-chart g.cl').length;
  return {lines, labels, centres: bars, groups}; })()"""


def page(mutate=None):
    data = MS.make(MS.il_today())
    data["build"] = {"sha": "abc1234", "dirty": False, "at": "2026-01-01T00:00+02:00"}
    if mutate:
        mutate(data)
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900, mobile=False)
    ch.goto(ctx.write(kit.wrap(MS.render_page(data, ctx.template)), "relmarks"))
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.4)
    return ch, data


def monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def expected(data):
    """(release, last day) of the releases whose last day is inside the weeks shown, and the first and last week starts, from the page's as-of day."""
    asof = dt.date.fromisoformat(data["generated"][:10])
    last = monday(asof)
    first = last - dt.timedelta(weeks=WEEKS - 1)
    out = []
    for rel, (a, b) in data["windows"].items():
        end = dt.date.fromisoformat(b) + dt.timedelta(days=1)
        if first < end <= last + dt.timedelta(days=7):
            out.append((rel, dt.date.fromisoformat(b)))
    return sorted(out, key=lambda x: x[1]), first, last


@SUITE.test("each_release_that_ended_inside_the_weeks_shown_has_a_line_in_both_charts_and_a_name_above_the_top_one")
def _(t: T):
    ch, data = page()
    got = ch.js(READ)
    want, first, last = expected(data)
    t.check(len(want) >= 1, f"the fixture has no release ending inside the weeks shown, so the check proves nothing: {data['windows']}")
    t.check([len(x) for x in got["lines"]] == [len(want)] * 2, f"lines per chart {[len(x) for x in got['lines']]}, expected {len(want)} each")
    t.check([x["text"] for x in sorted(got["labels"], key=lambda l: l["x"])] == [w[0] for w in want], f"names {[x['text'] for x in got['labels']]} expected {[w[0] for w in want]}")
    for lab, (rel, day) in zip(sorted(got["labels"], key=lambda l: l["x"]), want):
        t.check(day.isoformat() in lab["tip"] and rel in lab["tip"], f"the hover does not give the release and its last day: {lab['tip']!r}")
    t.check(got["lines"][0] == got["lines"][1], "the line is at a different x in the two charts")


@SUITE.test("a_line_sits_in_the_slot_of_the_week_that_holds_the_last_day_at_the_end_of_that_day")
def _(t: T):
    ch, data = page()
    got = ch.js(READ)
    want, first, last = expected(data)
    c = got["centres"]
    t.check(len(c) == WEEKS, f"{len(c)} week bars, expected {WEEKS}")
    slot = c[1] - c[0]
    xs = sorted(got["lines"][0])
    for x, (rel, day) in zip(xs, want):
        i = (monday(day) - first).days // 7
        left = c[i] - slot / 2
        frac = ((day - monday(day)).days + 1) / 7
        t.check(abs(x - (left + slot * frac)) < 1.0, f"{rel} (last day {day}): x {x:.1f}, expected {left + slot * frac:.1f} in the slot {left:.1f} to {left + slot:.1f}")


@SUITE.test("a_release_outside_the_weeks_shown_gets_no_line_and_the_chart_keeps_its_own_marks")
def _(t: T):
    def m(d):
        d["windows"]["20.1"] = ["2019-01-01", "2019-03-31"]                  # long gone
        d["windows"]["99.9"] = ["2099-01-01", "2099-03-31"]                  # far ahead
    ch, data = page(m)
    got = ch.js(READ)
    names = [x["text"] for x in got["labels"]]
    t.check("20.1" not in names and "99.9" not in names, f"a release outside the weeks is marked: {names}")
    ch0, data0 = page()
    base = ch0.js(READ)
    t.check(got["groups"] == base["groups"] and got["groups"] > 0, f"the marks changed the chart's own hover groups or links: {got['groups']} vs {base['groups']}")


@SUITE.test("a_page_with_no_windows_still_draws_the_charts_without_marks")
def _(t: T):
    ch, data = page(lambda d: d.__setitem__("windows", {}))
    got = ch.js(READ)
    t.check(got["lines"] == [[], []] and got["labels"] == [] and len(got["centres"]) == WEEKS, f"{got['lines']} {got['labels']} {len(got['centres'])}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("selftest_the_check_fails_when_the_line_is_drawn_at_the_start_of_the_last_day")
def _(t: T):
    import tempfile
    src = ctx.template.read_text(encoding="utf-8")
    marker = "at: utc(w[1]) + DAY"
    if marker not in src:
        raise kit.Skip("this template does not place the line at the end of the day")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(marker, "at: utc(w[1])"))
    data = MS.make(MS.il_today()); data["build"] = {"sha": "abc1234", "dirty": False, "at": "2026-01-01T00:00+02:00"}
    ch = ctx.chrome
    ch.goto(ctx.write(kit.wrap(MS.render_page(data, Path(f.name))), "relmarks_seed"))
    Path(f.name).unlink()
    assert kit.wait_ready(ch)
    time.sleep(0.4)
    got = ch.js(READ)
    want, first, last = expected(data)
    c = got["centres"]; slot = c[1] - c[0]
    off = [abs(x - (c[(monday(d) - first).days // 7] - slot / 2 + slot * (((d - monday(d)).days + 1) / 7))) for x, (r, d) in zip(sorted(got["lines"][0]), want)]
    t.check(off and max(off) > 1.0, "the seeded page with the line a day early still passes: the position check is blind")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
