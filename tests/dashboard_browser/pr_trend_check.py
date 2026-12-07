#!/usr/bin/env python3
"""Pull requests waiting, as a trend: the card "Pull Requests Waiting 7+ Days" (next to Efficiency and AI Adoption). Option C of the owner's choice, 2026-12-07.

The page keeps one record per week of the open pull requests (DATA.prs.history, written by program_dashboard/pr_history.py). A point is the share of the open pull requests of its period that had waited
7 CALENDAR days or more (owner decision, 2026-12-07: a week), the column below it is how many; Needs Attention keeps its own 3 business days. The running period is today's list; a past period is the LAST record inside it (a Month or Quarter is a point in time, never an average).

The fixture is fictitious. Every record is built here from a list of (projects, releases, teams, business days waited at the record's day); the oracle recounts the days one by one and applies the filters
again in Python, so the page is compared with an independent count. Asserted: the bars for Week, Month and Quarter, the dash states (no snapshot, before recording, no team data), the Projects, Release and
Teams filters applied to every record, the running bar equal to the Needs Attention rows, the headline and the table, and a seeded defect (an average instead of the last record) that this check must catch.

    python3 pr_trend_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
import pr_check as PC                                                               # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse pull requests waiting, weekly trend")
WAIT, LIMIT, MIN_N = 7, 3, 5
A, B, C = "Team Alpha", "Team Bravo", "Team Charlie"

# (projects, releases, teams, business days waited on the record's day)
WEEK_OK_OLD = [(["PMN"], ["27.1"], [A], 8), (["PMN"], ["27.1"], [A], 2), (["PMN"], ["27.1"], [B], 7), (["PMN"], ["27.1"], [], 4), (["PMN"], ["27.1"], [A], 1),
               (["CXSUP"], ["27.1"], [C], 9), (["PMN"], ["27.2"], [A], 9)]
WEEK_SMALL = [(["PMN"], ["27.1"], [A], 9), (["PMN"], ["27.1"], [A], 8), (["PMN"], ["27.1"], [B], 1)]
WEEK_OK_NEW = [(["PMN"], ["27.1"], [A], 10), (["PMN"], ["27.1"], [A], 3), (["PMN"], ["27.1"], [B], 6), (["PMN"], ["27.1"], [B], 7), (["PMN", "CXCO"], ["27.1"], [C], 5),
               (["CXWFM"], ["27.1"], [], 2), (["PMN"], ["27.1", "27.2"], [A], 1)]


# (projects, releases, teams) of the pull requests that were open in the week and closed or merged before its end: part of the week's population, never of the waiting count
CL_OLD = [(["PMN"], ["27.1"], [A]), (["CXSUP"], ["27.1"], [C])]
CL_NEW = [(["PMN"], ["27.1"], [B]), (["PMN", "CXCO"], ["27.1"], [C]), (["PMN"], ["27.2"], [A])]
CL_NOW = [(["PMN"], ["27.1"], [A]), (["PMN"], ["27.1"], [B]), (["CXWFM"], ["27.1"], [])]


def monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def record(spec, d: dt.date, hol, teams=True, closed=()):
    """A week record in the shape of pr_history.py, written independently of it."""
    groups, g, e, x = {}, [], [], []

    def grp(pj, rl, tm):
        k = (tuple(sorted(pj)), tuple(sorted(rl)), tuple(sorted(tm)) if teams else ())
        if k not in groups:
            groups[k] = len(g)
            g.append([list(k[0]), list(k[1]), list(k[2])])
        return groups[k]
    for pj, rl, tm, bd in spec:
        e.append([grp(pj, rl, tm), PC.ready_day(bd, d, hol).isoformat()])
    x = sorted(grp(pj, rl, tm) for pj, rl, tm in closed)
    rec = {"w": monday(d).isoformat(), "d": d.isoformat(), "g": g, "e": e, "x": x}
    if not teams:
        rec["nt"] = True
    return rec


def history(now: dt.date, hol, weeks_back=((4, WEEK_OK_OLD, CL_OLD), (2, WEEK_SMALL, []), (1, WEEK_OK_NEW, CL_NEW)), **kw):
    """Records on the Thursday of weeks_back weeks ago (weeks_back 3 is left out on purpose: a gap). An entry is (weeks ago, open specs[, closed in the week])."""
    recs = []
    for k, spec, *cl in weeks_back:
        d = monday(now) - dt.timedelta(weeks=k) + dt.timedelta(days=3)
        recs.append(record(spec, d, hol, closed=cl[0] if cl else (), **kw))
    return {"since": recs[0]["d"], "weeks": recs}


def page(mutate=None, hist=True, template=None):
    def m(d):
        d["prs"]["closedWeek"] = [{"pj": pj, "rl": rl, "tm": tm} for pj, rl, tm in CL_NOW]
        if hist:
            d["prs"]["history"] = history(PC.asof(d), set(PC.HOL()), **({} if hist is True else hist))
        if mutate:
            mutate(d)
    return PC.page(template=template, mutate=m)


def oracle_record(rec, hol, projects=None, release="27.1", teams=None):
    d = dt.date.fromisoformat(rec["d"])
    if teams and rec.get("nt"):
        return None
    n = e7 = o3 = 0
    for gi, ra in rec["e"]:
        pj, rl, tm = rec["g"][gi]
        if not [p for p in pj if projects is None or p in projects] or release not in rl:
            continue
        if teams and not any(t in teams for t in (tm or ["(No Team)"])):
            continue
        n += 1
        o3 += PC.bdays(dt.date.fromisoformat(ra), d, hol) > LIMIT
        e7 += (d - dt.date.fromisoformat(ra)).days >= WAIT
    for gi in rec.get("x", []):
        pj, rl, tm = rec["g"][gi]
        if [p for p in pj if projects is None or p in projects] and release in rl and not (teams and not any(t in teams for t in (tm or ["(No Team)"]))):
            n += 1                  # closed in the week: in the population, never waiting
    return n, e7, o3


def live_counts(data, hol, projects=None, release="27.1", teams=None):
    now, n, e7, o3 = PC.asof(data), 0, 0, 0
    for x in data["prs"]["list"]:
        if not [p for p in x["pj"] if projects is None or p in projects] or release not in x["rl"] or (now - dt.date.fromisoformat(x["up"])).days > PC.ACTIVE:
            continue
        if teams and not any(t in teams for t in (x["tm"] or ["(No Team)"])):
            continue
        n += 1
        o3 += PC.bdays(dt.date.fromisoformat(x["ra"]), now, hol) > LIMIT
        e7 += (now - dt.date.fromisoformat(x["ra"])).days >= WAIT
    for x in data["prs"].get("closedWeek") or []:
        if [p for p in x["pj"] if projects is None or p in projects] and release in x["rl"] and not (teams and not any(t in teams for t in (x["tm"] or ["(No Team)"]))):
            n += 1
    return n, e7, o3


READ = """(() => ({
  rows: prSeries().map(r => ({label: r.mo.label, st: r.st, n: r.n, e7: r.e7, o3: r.o3, snap: r.snap, share: prShare(r)})),
  head: document.getElementById('pr-head').textContent.replace(/\\s+/g, ' ').trim(),
  headLines: Math.round(document.getElementById('pr-head').getBoundingClientRect().height / parseFloat(getComputedStyle(document.getElementById('pr-head')).lineHeight)),
  note: document.getElementById('pr-note').textContent.trim(), sub: document.getElementById('pr-sub').textContent.trim(),
  table: [...document.querySelectorAll('#pr-data tbody tr')].map(tr => [...tr.children].map(c => c.textContent.trim())),
  heads: [...document.querySelectorAll('#pr-data thead th')].map(c => c.textContent.trim()),
  tips: [...document.querySelectorAll('#pr-chart [data-tip]')].map(g => g.getAttribute('data-tip')),
  empty: document.querySelector('#pr-chart .empty') ? document.querySelector('#pr-chart .empty').textContent.trim() : null,
  title: document.getElementById('h-pr') ? document.getElementById('h-pr').textContent : null,
  attn: [...document.querySelectorAll('#ag-pr-aging .arow')].length,
  lines: document.querySelectorAll('#pr-chart svg line[stroke-linecap="round"]').length,
  panels: [...document.querySelectorAll('#pr-chart svg text[font-weight="600"]')].map(x => x.textContent).filter(x => /^(Share of|all PRs|Waiting|7\+ days)$/.test(x)),
  svgH: document.querySelector('#pr-chart svg') ? +document.querySelector('#pr-chart svg').getAttribute('height') : null,
  sibH: document.querySelector('#ai-chart svg') ? +document.querySelector('#ai-chart svg').getAttribute('height') : null,
  cols: [...document.querySelectorAll('#pr-chart svg g[data-tip]')].map(g => { const t = [...g.querySelectorAll('text')].map(x => x.textContent).filter(x => /^\d+$/.test(x)); return t.length ? +t[t.length - 1] : null; }),
  labels: [...document.querySelectorAll('#pr-chart svg text')].map(x => x.textContent.trim()),
  errors: 0
}))()"""


def load(url, set_state=""):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900, mobile=False)
    ch.goto(url + "#r=27.1&g=week")
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.5)
    ch.js("(() => { attnUi.panel = true; attnUi.open.add('pr-aging'); renderAttention(); })()")
    if set_state:
        ch.js(f"(() => {{ {set_state} }})()")
        time.sleep(0.4)
    return ch.js(READ)


def expected(data, hol, gran="week", **flt):
    """The bars the page must show: for each period, (state, n, e7, o3, snapshot day), recomputed from the records and the list."""
    now = PC.asof(data)
    hist = data["prs"].get("history") or {"weeks": []}
    recs = [(dt.date.fromisoformat(w["d"]), w) for w in hist["weeks"]]
    since = dt.date.fromisoformat(hist["since"]) if hist.get("since") else None
    if gran == "week":
        mon = monday(now)
        per = [(mon - dt.timedelta(weeks=i), mon - dt.timedelta(weeks=i) + dt.timedelta(days=7)) for i in range(11, -1, -1)]
    elif gran == "month":
        per = []
        for i in range(3, -1, -1):
            y, m = now.year, now.month - i
            while m < 1:
                y, m = y - 1, m + 12
            ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
            per.append((dt.date(y, m, 1), dt.date(ny, nm, 1)))
    else:
        q0 = (now.month - 1) // 3 * 3 + 1
        per = []
        for i in range(3, -1, -1):
            m = q0 - 3 * i
            y = now.year
            while m < 1:
                y, m = y - 1, m + 12
            ny, nm = (y, m + 3) if m + 3 <= 12 else (y + 1, m + 3 - 12)
            per.append((dt.date(y, m, 1), dt.date(ny, nm, 1)))
    out = []
    for i, (s, e) in enumerate(per):
        if i == len(per) - 1:
            n, e7, o3 = live_counts(data, hol, **flt)
            out.append(("ok" if n >= MIN_N else "small", n, e7, o3, "live"))
            continue
        inside = [w for d, w in recs if s <= d < e]
        if not inside:
            out.append(("pre" if since is None or e <= since else "gap", None, 0, 0, None))
            continue
        w = inside[-1]
        c = oracle_record(w, hol, **flt)
        if c is None:
            out.append(("noteam", None, 0, 0, None))
            continue
        out.append(("ok" if c[0] >= MIN_N else "small", c[0], c[1], c[2], w["d"]))
    return out


def seen(r):
    return [(x["st"], x["n"], x["e7"], x["o3"], x["snap"]) for x in r["rows"]]


@SUITE.test("the_card_is_there_and_the_weekly_points_are_the_share_of_open_pull_requests_waiting_seven_calendar_days_or_more")
def _(t: T):
    url, data, hol = page()
    r = load(url)
    t.check(r["title"] == "Pull Requests Waiting 7+ Days", f"title {r['title']!r}")
    want = expected(data, hol)
    t.check([w for w in want if w[0] in ("ok", "small")][:3] != [], "the fixture has no bar to test")
    t.check(seen(r) == want, f"bars\n  page {seen(r)}\n  want {want}")
    for row, w in zip(r["rows"], want):
        t.check(row["share"] == (round(100 * w[2] / w[1] + 1e-9) if w[0] == "ok" else None), f"{row['label']}: share {row['share']!r} for {w}")
    states = [w[0] for w in want]
    t.check(states.count("ok") >= 3 and "small" in states and "gap" in states and "pre" in states, f"the fixture must hold ok, small, a gap and a period before recording: {states}")
    t.check(r["sub"] == "Calendar days since marked ready for review.", f"sub {r['sub']!r}")
    sh = [row["share"] for row in r["rows"]]
    t.check(r["lines"] == sum(1 for i in range(1, len(sh)) if sh[i] is not None and sh[i - 1] is not None), f"the share line has {r['lines']} segments; a dash must break it, never be bridged ({sh})")
    t.check(r["panels"] == ["Share of", "all PRs", "Waiting", "7+ days"], f"panel labels {r['panels']}")
    t.check(r["sibH"] is None or r["svgH"] == r["sibH"], f"the chart is {r['svgH']}px high, the AI Adoption chart {r['sibH']}px: the card must not grow taller than its neighbours")
    t.check(r["cols"] == [None if w[1] is None else w[2] for w in want], f"column counts {r['cols']}")


@SUITE.test("a_gap_a_period_before_recording_and_a_small_period_are_dashes_never_zero_and_say_why")
def _(t: T):
    url, data, hol = page()
    r = load(url)
    want = expected(data, hol)
    gi, pi, si = [[i for i, w in enumerate(want) if w[0] == s][-1] for s in ("gap", "pre", "small")]
    t.check(r["rows"][gi]["share"] is None and r["rows"][pi]["share"] is None and r["rows"][si]["share"] is None, "a dash period has a value")
    t.check(r["table"][gi][1] == "–" and r["table"][gi][2] == "–" and r["table"][gi][-1] == "no snapshot", f"gap row {r['table'][gi]}")
    t.check(r["table"][si][2] == "n<5" and r["table"][si][1] == str(want[si][1]), f"small row {r['table'][si]}")
    tips = [x for x in r["tips"] if "No weekly snapshot was recorded in this week" in x]
    t.check(tips, "no hover says a snapshot is missing")
    t.check(any(f"ended before weekly snapshots began on {data['prs']['history']['since']}" in x for x in r["tips"]), "no hover says when recording started")
    t.check(any("Fewer than 5 pull requests in the week, so no share is shown\n3 in the week," in x for x in r["tips"]), "the small period is not explained")
    t.check(not [x for x in r["labels"] if x.startswith("n=")], f"no n= label under the columns: {[x for x in r['labels'] if x.startswith('n=')]}")
    small = sum(1 for x in r["rows"] if x["n"] is not None and x["e7"] < 5)
    t.check(r["labels"].count("n<5") == small, f"n<5 appears once under each column whose count is under 5: {r['labels'].count('n<5')} for {small}")
    t.check(f"Weekly snapshots began {data['prs']['history']['since']}; earlier weeks show a dash." in r["note"], f"note {r['note']!r}")
    t.check(r["rows"][gi]["n"] is None and r["rows"][pi]["n"] is None, "a period with no snapshot shows an open count")


@SUITE.test("month_and_quarter_show_the_last_snapshot_inside_the_period_not_an_average_and_the_running_one_is_live")
def _(t: T):
    url, data, hol = page()
    for gran in ("month", "quarter"):
        r = load(url, f"state.gran = '{gran}'; update();")
        want = expected(data, hol, gran=gran)
        t.check(seen(r) == want, f"{gran}: page {seen(r)} want {want}")
        t.check(r["sub"] == "Calendar days since marked ready for review.", f"{gran} sub {r['sub']!r}")
        t.check(any(f"the last one in this {gran}" in x for x in r["tips"]) or all(w[0] != "ok" or w[4] == "live" for w in want), f"{gran}: the hover does not say it is the last snapshot")


@SUITE.test("projects_release_and_teams_filter_every_snapshot_the_way_they_filter_the_list")
def _(t: T):
    url, data, hol = page()
    for js, flt in (("state.projects = new Set(['PMN']); update();", {"projects": {"PMN"}}),
                    ("state.projects = new Set(['CXCO','CXWFM']); update();", {"projects": {"CXCO", "CXWFM"}}),
                    ("state.teams = new Set(['Team Alpha']); update();", {"teams": {A}}),
                    ("state.teams = new Set(['Team Bravo','(No Team)']); update();", {"teams": {B, "(No Team)"}}),
                    ("state.release = '27.2'; update();", {"release": "27.2"}),
                    ("state.teams = new Set(['Team Charlie']); state.projects = new Set(['CXSUP']); update();", {"teams": {C}, "projects": {"CXSUP"}})):
        r = load(url, js)
        want = expected(data, hol, **flt)
        t.check(seen(r) == want, f"{js}\n  page {seen(r)}\n  want {want}")


@SUITE.test("a_snapshot_recorded_without_teams_is_a_dash_while_a_team_is_selected_and_counts_otherwise")
def _(t: T):
    url, data, hol = page(hist={"weeks_back": ((4, WEEK_OK_OLD), (1, WEEK_OK_NEW)), "teams": False})
    r = load(url)
    t.check(seen(r) == expected(data, hol), f"without a team filter: {seen(r)}")
    r = load(url, "state.teams = new Set(['Team Alpha']); update();")
    want = expected(data, hol, teams={A})
    t.check(seen(r) == want and sum(1 for w in want if w[0] == "noteam") == 2, f"with a team: page {seen(r)} want {want}")
    t.check("Teams filter cannot apply" in (r["empty"] or "") or any("Teams filter cannot apply" in x for x in r["tips"]), f"nothing explains the dash: {r['empty']!r} {r['tips'][:2]}")


@SUITE.test("the_running_bar_is_the_needs_attention_list_and_the_headline_names_the_count_and_the_change")
def _(t: T):
    url, data, hol = page()
    r = load(url)
    n, e7, o3 = live_counts(data, hol)
    cur = r["rows"][-1]
    t.check((cur["n"], cur["e7"], cur["o3"]) == (n, e7, o3), f"running bar {cur}, recount {(n, e7, o3)}")
    t.check(o3 == r["attn"], f"the running bar counts {o3} over the limit, Needs Attention lists {r['attn']}: the two must be the same population")
    share = round(100 * e7 / n + 1e-9)
    t.check(r["head"].startswith(f"{share}% Week of "), f"headline {r['head']!r}")
    t.check(f" · {e7} of {n} pull requests" in r["head"], f"headline count {r['head']!r}")
    t.check(" from last " not in r["head"] and "points" not in r["head"], f"the headline holds no change clause (one line): {r['head']!r}")
    t.check(r["headLines"] == 1, f"the headline takes {r['headLines']} lines, one at most")
    for hh in ({"weeks_back": ((4, WEEK_OK_OLD), (2, WEEK_SMALL))}, {"weeks_back": ((4, WEEK_OK_OLD), (1, WEEK_SMALL))}):
        t.check(load(page(hist=hh)[0])["headLines"] == 1, "a gap or a small last week must not widen the headline")
    r2 = load(url, "state.gran = 'week'; update();")
    k = ctx.chrome.js("document.querySelector('#pr-head [data-pr-open]') ? 1 : 0")
    t.check(k == 1, "the count in the headline is not a link to Needs Attention")
    ctx.chrome.js("document.querySelector('#pr-head [data-pr-open]').click()")
    time.sleep(0.4)
    t.check(ctx.chrome.js("attnUi.open.has('pr-aging') && attnUi.panel"), "the link did not open the group")
    t.check(not ctx.chrome.console_errors(), f"console error: {ctx.chrome.console_errors()[:2]}")


@SUITE.test("the_headline_is_one_line_and_holds_no_change_clause")
def _(t: T):
    def two_weeks(d):
        now = PC.asof(d)
        last = monday(now) - dt.timedelta(weeks=1) + dt.timedelta(days=3)
        d["prs"]["history"] = {"since": last.isoformat(), "weeks": [record(WEEK_OK_NEW, last, set(PC.HOL()), closed=CL_NEW)]}
        d["prs"]["closedWeek"] = [{"pj": pj, "rl": rl, "tm": tm} for pj, rl, tm in CL_NOW]
    url, data, hol = PC.page(mutate=two_weeks)
    r = load(url)
    n, e7, _ = live_counts(data, hol)
    t.check(r["head"].startswith(f"{round(100 * e7 / n + 1e-9)}% ") and r["head"].endswith(f" · {e7} of {n} pull requests"), f"headline {r['head']!r}")
    t.check(r["headLines"] == 1, f"the headline takes {r['headLines']} lines")
    for gran in ("month", "quarter"):
        t.check(load(url, f"state.gran = '{gran}'; update();")["headLines"] == 1, f"{gran}: the headline takes more than one line")


@SUITE.test("without_any_history_only_the_running_bar_is_drawn_and_nothing_breaks")
def _(t: T):
    url, data, hol = page(hist=False)
    r = load(url)
    want = expected(data, hol)
    t.check(seen(r) == want and all(w[0] == "pre" for w in want[:-1]), f"page {seen(r)} want {want}")
    t.check(not ctx.chrome.console_errors(), f"console error: {ctx.chrome.console_errors()[:2]}")
    def off(d):
        d["prs"] = {"org": "example-org", "at": d["prs"]["at"], "unavailable": "the GitHub read failed"}
    url2, _, _ = page(mutate=off, hist=False)
    r2 = load(url2)
    t.check(r2["rows"][-1]["st"] == "off" and "not checked" in r2["head"], f"unavailable feed: {r2['rows'][-1]} {r2['head']!r}")
    t.check("Pull requests were not checked" in r2["note"], f"note {r2['note']!r}")
    t.check(not ctx.chrome.console_errors(), f"console error: {ctx.chrome.console_errors()[:2]}")


@SUITE.test("the_table_and_the_how_it_is_calculated_text_match_the_definition")
def _(t: T):
    url, data, hol = page()
    r = load(url)
    t.check(r["heads"] == ["Week Starting", "Pull Requests in the Week", "Share Waiting 7+ Days", "Waiting 7+ Days (Count)", "Closed in the Week", "Open Over 3 Business Days", "Data As Of"], f"heads {r['heads']}")
    cap = ctx.chrome.js("document.getElementById('pr-cap').textContent")
    for part in ("Use this to see whether pull requests waiting 7 or more days are becoming more or less common", "7 or more calendar days since it was marked ready for review",
                 "Needs Attention counts business days and lists pull requests over 3 business days", "A Month or Quarter point is the last snapshot inside it, not an average or sum", "A period with no snapshot shows a dash and breaks the line, never zero"):
        t.check(part in cap, f"the explanation lacks: {part}")
    t.check(ctx.chrome.js("document.querySelector('.pair.three') && document.querySelectorAll('.pair.three > section.sec').length") == 3, "the three cards are not in one row")


@SUITE.test("a_week_is_seven_calendar_days_exactly_not_business_days")
def _(t: T):
    def boundary(d):
        now = PC.asof(d)
        ago = lambda n: (now - dt.timedelta(days=n)).isoformat()
        d["prs"]["list"] = [{"r": "svc", "n": 900 + k, "t": f"Invented {k}", "ra": ago(k), "up": ago(1), "rv": "none", "ci": "none", "pj": ["PMN"], "rl": ["27.1"], "tm": [], "pd": []} for k in (2, 5, 6, 7, 8, 30)]
        d["prs"]["closedWeek"] = []
    url, data, hol = page(mutate=boundary, hist=False)
    r = load(url)
    cur = r["rows"][-1]
    t.check((cur["n"], cur["e7"]) == (6, 3), f"6 waited 2, 5, 6, 7, 8 and 30 calendar days: exactly 7, 8 and 30 count, 6 does not. Page: {cur}")
    t.check(cur["share"] == 50, f"share {cur['share']!r}")
    t.check(r["head"].startswith("50% ") and " · 3 of 6 pull requests" in r["head"], f"headline {r['head']!r}")


@SUITE.test("a_seeded_business_day_count_instead_of_calendar_days_is_caught")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    marker = "Math.floor((asOf - utc(ra)) / DAY) >= PR_WAIT"
    if marker not in src:
        raise kit.Skip("this template names the count differently")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(marker, "businessDaysSince(ra, asOf) >= PR_WAIT"))
    url, data, hol = PC.page(template=Path(f.name), mutate=lambda d: d["prs"].__setitem__("history", history(PC.asof(d), set(PC.HOL()))))
    Path(f.name).unlink()
    r = load(url)
    t.check(seen(r) != expected(data, hol), "the seeded page counts business days and still passes: the check is blind")


@SUITE.test("rebuilt_weeks_say_so_in_the_hover_the_table_and_under_the_chart_and_count_like_any_other")
def _(t: T):
    def rebuilt(d):
        for w in d["prs"]["history"]["weeks"]:
            w["rc"] = True
    url, data, hol = page(mutate=rebuilt)
    r = load(url)
    t.check(seen(r) == expected(data, hol), f"a rebuilt week must count like a recorded one: {seen(r)}")
    last = max(w["d"] for w in data["prs"]["history"]["weeks"])
    t.check("rebuilt" not in r["note"], f"the rebuilt note is gone from under the chart: {r['note']!r}")
    t.check("rebuilt from GitHub history, with release and team as of today and activity approximate" in ctx.chrome.js("document.getElementById('pr-cap').textContent.replace(/\\s+/g, ' ')"), "the definition no longer says rebuilt weeks are approximate")
    t.check(any("Rebuilt from GitHub history for" in x and "Release and team are as of today." in x for x in r["tips"]), "no hover says a week was rebuilt")
    t.check(sum(1 for row in r["table"] if row[-1].endswith("(rebuilt)")) == 3, f"table {[row[-1] for row in r['table']]}")
    r2 = load(page()[0])
    t.check("rebuilt" not in r2["note"] and not any("Rebuilt" in x for x in r2["tips"]), "a recorded history is labelled as rebuilt")


@SUITE.test("a_seeded_average_instead_of_the_last_snapshot_is_caught")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    marker = "const inP = wk.filter(r => r.d >= mo.s && r.d < mo.e), r = inP[inP.length - 1];"
    if marker not in src:
        raise kit.Skip("this template names the snapshot differently")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(marker, "const inP = wk.filter(r => r.d >= mo.s && r.d < mo.e), r = inP[0];"))
    def two_in_a_month(d):
        now = PC.asof(d)
        prev = (now.replace(day=1) - dt.timedelta(days=1)).replace(day=1)          # two records inside the previous month: the bar must show the later one
        first, second = prev + dt.timedelta(days=3), prev + dt.timedelta(days=17)
        d["prs"]["history"] = {"since": first.isoformat(), "weeks": [record(WEEK_OK_OLD, first, set(PC.HOL())), record(WEEK_OK_NEW, second, set(PC.HOL()))]}
    url, data, hol = PC.page(template=Path(f.name), mutate=two_in_a_month)
    Path(f.name).unlink()
    r = load(url, "state.gran = 'month'; update();")
    want = expected(data, hol, gran="month")
    t.check(seen(r) != want, "the seeded page picks the first snapshot of a period and still passes: the check is blind")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
