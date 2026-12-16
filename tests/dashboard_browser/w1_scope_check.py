#!/usr/bin/env python3
"""The target scope is the scope on the first day of W1 and does not shrink when epics are moved to another release.

The build reads the epics that were in the release on W1 and have since left it (DATA.w1left, one compact row each). The Forecast Epics tile, the burnup scope, the "by Status" bar and the
"since W1" text count them: scope = the epics still in the release that were there on W1 + the epics that left. Only Committed and Not Set epics count (Stretch stays out), the Projects and
Teams filters apply to them, and a release whose read failed says so instead of quietly shrinking. With nothing moved out the page is exactly what it was.

    python3 w1_scope_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse W1 scope")

READ = """(async () => {
  await new Promise(r => setTimeout(r, 500));
  const tile = [...document.querySelectorAll('.kpi')].find(k => (k.querySelector('.l') || {}).textContent === 'Forecast Epics');
  const bar = [...document.querySelectorAll('.kpi')].find(k => /Epics in Target Scope/.test((k.querySelector('.l') || {}).textContent || ''));
  const num = tile && tile.querySelector('.v');
  const lnk = tile ? [...tile.querySelectorAll('a')].map(a => [a.textContent.trim(), a.getAttribute('href') || '']) : [];
  const key = bar ? [...bar.querySelectorAll('.key .it')].map(i => i.textContent.replace(/\\s+/g, ' ').trim()) : [];
  return {value: num ? num.textContent.trim() : null, sub: tile && tile.querySelector('.s') ? tile.querySelector('.s').textContent.trim() : '', extra: tile && tile.querySelector('.x') ? tile.querySelector('.x').textContent.replace(/\\s+/g, ' ').trim() : '',
    links: lnk, barValue: bar && bar.querySelector('.v') ? bar.querySelector('.v').textContent.trim() : null, key, tip: num ? (num.querySelector('[data-tip]') || num.querySelector('a') || num).getAttribute('data-tip') || '' : '',
    barHtml: bar ? bar.innerHTML : '', chart: (document.getElementById('burnup') || {}).textContent || '', cap: (document.getElementById('bu-cap') || {}).textContent || '', errs: []}; })()"""


def page(mutate=None, name="w1"):
    data = MS.make(MS.il_today())
    data["build"] = {"sha": "abc1234", "dirty": False, "at": "2026-01-01T00:00+02:00"}
    if mutate:
        mutate(data)
    return ctx.write(kit.wrap(MS.render_page(data, ctx.template)), name)


def read(url, frag="#r=27.1"):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 1000)
    ch.goto(url + frag)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(1.0)
    return ch.js(READ)


def net(extra):                                                     # the signed number of "+K since W1"
    m = re.search(r"([+−])(\d[\d,]*) since W1", extra or "")
    return (1 if m.group(1) == "+" else -1) * int(m.group(2).replace(",", "")) if m else None


def n(s):
    return int(re.sub(r"[^\d]", "", s or "0") or 0)


def left_rows(data, rel="27.1", commits=("Committed", "Committed", None, "Stretch"), project=None):
    projs = data["projects"]
    return [{"k": f"{(project or projs[i % len(projs)])}-9{i:04d}", "p": project or projs[i % len(projs)], "c": c, "tm": []} for i, c in enumerate(commits)]


@SUITE.test("epics_moved_out_after_w1_still_count_in_the_scope")
def _(t: T):
    base = read(page())
    n0 = n(base["value"])
    t.check(n0 > 0, f"no scope in the synthetic page: {base['value']!r}")
    k0 = net(base["extra"])
    t.check(not any("Removed" in k for k in base["key"]), f"a Removed segment without moved epics: {base['key']}")

    def mut(d):
        d["w1left"] = {"27.1": left_rows(d, commits=("Committed", "Committed", None, None, "Stretch", "Stretch", "Committed"))}
    r = read(page(mut))
    t.check(n(r["value"]) == n0 + 5, f"scope {r['value']} expected {n0} + 5 (Committed and Not Set count, Stretch does not)")
    t.check(net(r["extra"]) == k0 - 5 and "removed" not in r["extra"] and "added" not in r["extra"], f"the since-W1 line {r['extra']!r}: expected the net change {k0 - 5} only, no added or removed counts")
    t.check(any(k.startswith("5 Removed") for k in r["key"]), f"the status bar has no '5 Removed': {r['key']}")
    t.check(n(r["barValue"]) == n0 + 5, f"the status bar total {r['barValue']} expected {n0 + 5}")
    hrefs = " ".join(h for _, h in r["links"])
    t.check("WAS" in hrefs and "ON" in hrefs, "the scope link has no fixVersion WAS ... ON query")
    t.note(f"scope {n0} -> {r['value']}; {r['extra']}")
    t.check(f"{'+' if k0 - 5 >= 0 else '−'}{abs(k0 - 5)} since W1" in r["chart"] + r["cap"], "the burnup does not show the net change since W1")
    t.check("removed" not in r["chart"] and "added" not in r["chart"].replace("added to", ""), "the burnup talks about added or removed counts")


@SUITE.test("projects_filter_applies_to_the_moved_out_epics")
def _(t: T):
    def mut(d):
        d["w1left"] = {"27.1": left_rows(d, project=d["projects"][0], commits=("Committed",) * 3) + left_rows(d, project=d["projects"][1], commits=("Committed",) * 4)}
    d = MS.make(MS.il_today())
    p0, p1 = d["projects"][0], d["projects"][1]
    one = read(page(mut), f"#r=27.1&p={p0}")
    both = read(page(mut), f"#r=27.1&p={p0},{p1}")
    zero = read(page(), f"#r=27.1&p={p0}")
    t.check(net(one["extra"]) == net(zero["extra"]) - 3, f"only {p0} selected: expected 3 more in the scope, got {one['extra']!r} against {zero['extra']!r}")
    t.check(n(both["value"]) - n(read(page(), f"#r=27.1&p={p0},{p1}")["value"]) == 7, f"{p0} and {p1} selected: expected 7 more in the scope")


@SUITE.test("a_failed_read_says_the_scope_may_be_short")
def _(t: T):
    def mut(d):
        d["w1left"] = {}
        d["w1leftFailed"] = ["27.1"]
    r = read(page(mut))
    t.check("could not be read" in r["tip"] or "could not be read" in r["barHtml"] or "could not be read" in r["chart"], f"no notice when the read failed: tip {r['tip'][:120]!r}")


@SUITE.test("an_older_payload_without_the_section_reads_as_before")
def _(t: T):
    r = read(page())
    t.check("could not be read" not in r["tip"], "a payload without w1left claims a failed read")


@SUITE.test("an_epic_that_left_and_came_back_was_in_the_scope_on_w1")
def _(t: T):
    import datetime as dt

    def pick(d):
        w0 = dt.date.fromisoformat(d["windows"]["27.1"][0])
        e = next(x for x in d["epics"] if "27.1" in x["fv"] and (x.get("c") or "Not Set") in ("Committed", "Not Set"))
        return e, w0.isoformat(), (w0 + dt.timedelta(days=30)).isoformat()

    def late(d):                                                  # it joined 27.1 for the last time long after W1
        e, w0, back = pick(d)
        e["ad"]["27.1"] = back

    def came_back(d):                                             # the same, but it was in 27.1 on W1, left, and came back
        e, w0, back = pick(d)
        e["ad"]["27.1"] = back
        e["iv"] = {"27.1": [[w0, (dt.date.fromisoformat(w0) + dt.timedelta(days=20)).isoformat()], [back, None]]}
    a, b = read(page(late)), read(page(came_back))
    t.check(n(b["value"]) == n(a["value"]) + 1, f"scope {a['value']} -> {b['value']}: the epic that was there on W1 is not counted")
    t.check(n(re.search(r"\+(\d+)", b["extra"]).group(1)) == n(re.search(r"\+(\d+)", a["extra"]).group(1)) - 1, f"added since W1 {a['extra']!r} -> {b['extra']!r}: it should be one fewer")


@SUITE.test("an_epic_moved_out_during_the_w1_day_was_not_in_the_scope")
def _(t: T):
    import datetime as dt

    def pick(d):
        w0 = dt.date.fromisoformat(d["windows"]["27.1"][0])
        e = next(x for x in d["epics"] if "27.1" in x["fv"] and (x.get("c") or "Not Set") in ("Committed", "Not Set"))
        return e, w0, w0 + dt.timedelta(days=7), (w0 + dt.timedelta(days=30)).isoformat()

    def left_on_w1_day(d):                                        # in 27.1 from the start, moved out on W1's day, back a month later: not in the scope at the end of W1
        e, w0, w1, back = pick(d)
        e["ad"]["27.1"] = back
        e["iv"] = {"27.1": [[w0.isoformat(), w1.isoformat()], [back, None]]}

    def left_the_day_after(d):                                    # the same, but it left the day after W1: it was in the scope
        e, w0, w1, back = pick(d)
        e["ad"]["27.1"] = back
        e["iv"] = {"27.1": [[w0.isoformat(), (w1 + dt.timedelta(days=1)).isoformat()], [back, None]]}
    a, b = read(page(left_on_w1_day)), read(page(left_the_day_after))
    t.check(n(b["value"]) == n(a["value"]) + 1, f"scope {a['value']} (left on W1's day) vs {b['value']} (left the day after): only the second was in the scope")
    t.check("23:59" in " ".join(h for _, h in a["links"]) or "23%3A59" in " ".join(h for _, h in a["links"]), "the Jira link does not ask for the end of W1's day")


@SUITE.test("selftest_the_check_fails_when_the_moved_out_epics_are_not_counted")
def _(t: T):
    import tempfile
    src = ctx.template.read_text(encoding="utf-8")
    a = "const left = leftRows.filter(e => base_(e) && TARGET_COMMIT.includes(commitOf(e))).length, N = nIn + left;"
    if a not in src:
        raise kit.Skip("this template has no W1 scope of moved-out epics to take out")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(a, "const left = 0, N = nIn;"))
    old = ctx.template
    ctx.template = Path(f.name)
    try:
        n0 = n(read(page())["value"])

        def mut(d):
            d["w1left"] = {"27.1": left_rows(d, commits=("Committed",) * 5)}
        got = n(read(page(mut))["value"])
    finally:
        ctx.template = old
        Path(f.name).unlink()
    t.check(got == n0, "the old behaviour changed the scope: the check cannot tell the difference")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
