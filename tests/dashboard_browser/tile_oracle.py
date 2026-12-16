#!/usr/bin/env python3
"""Headline tiles oracle: EDCT Days and Epics by AI cover the LAST 30 DAYS (not the calendar month to date), and the Jira links open exactly the epics counted.

The window is the 30 days ending on the as-of day, inclusive: [as-of minus 29 days, as-of plus 1 day). The comparison under Epics by AI is the 30 days before it
([as-of minus 59 days, as-of minus 29 days)). For several as-of days (the 1st of a month, a window across a month boundary, across a year boundary, across a leap day) and several
filter states, this suite

  1. recounts both tiles independently, in Python, from the baked epics (Done, resolved on a day of the window, Projects and Teams filters, Maintenance out of EDCT, Maintenance and
     SOW out of the AI figures, AI-implemented only for EDCT) and compares the printed values, the sub lines, the hover texts, the comparison line and the labels;
  2. reads the bounds out of every tile link (resolutiondate >= "<from>" AND resolutiondate < "<to>"), evaluates each link query with the repo's JQL evaluator (jql_eval.py) over
     all baked epics and requires exactly the epics the recount found (the EDCT link: the same epics, ignoring those that have no EDCT yet, which Jira cannot search for);
  3. checks that the charts of Efficiency and AI Adoption did not move (they stay on calendar periods) and that nothing in the tiles says "to Date";
  4. seeds three defects into a copy of the template (calendar month instead of 30 days, a window off by one day, a previous window that overlaps) and requires the same checks to fail.

  5. the EDCT average needs 5 epics, the same as the AI share (EDCT_MIN_N = MIN_N = 5; owner decision 2026-12-02, it was one epic before): the Efficiency chart, its head line, hover text and table, and
     the EDCT Days tile are recounted on fictitious teams with 0, 1, 3, 4, 5 and 6 EDCT epics in a month (`edct_chart_*`): under 5 the bar is "n<5", the head line and tile say "fewer than 5".

  6. Epics Delivered and Forecast Epics follow the header Delivery Cycle filter like the Delivery burnup window (the second half of this file, `delivery_tiles_*`): the numbers are the whole
     release's in every view (Done: any Commitment Type, cumulative since the release start) and the cycle changes only the target. Both cycles ticked: the tiles as before. Cycle 1 only:
     "of N" and Forecast Epics are the Committed epics planned by the end of W6 (no release scope), the link a query that finds exactly them. Cycle 2 only: the release scope tile, the window
     named. Recounted independently per selection and as-of day, links evaluated with jql_eval.py, hover texts held to the tooltip standard; EDCT Days, Epics by AI and Open Bugs must not move with the
     filter. Seeded defects (the tile ignores the filter, N from the wrong population, Done narrowed to the cycle, a link that does not match N, the release scope in the Cycle 1 view, EDCT / Epics by AI /
     Open Bugs moving with the filter ...) must be caught.

    python3 tile_oracle.py [--live] [--only NAME]
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jql_eval as J                                                                # noqa: E402
import kit                                                                          # noqa: E402
import link_cycles as LC                                                            # noqa: E402  (epic_issue: a baked epic as the Jira fields the epic queries use)
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse headline tiles (last 30 days)")
MIN_N = 5                                                                           # shares, percentiles and trends (the AI chart and the Epics by AI tile still use it)
EDCT_MIN_N = 5                                                                      # owner decision 2026-12-02: the EDCT average (tile and Efficiency chart) needs 5 Done epics, like the AI share
WINDOW = 30
EXCL = ("maintenance", "sow")

# the 1st of a month, a window across a month boundary, the 1st of the next month, across a year boundary, across a leap day, and a day in the middle of a month
AS_OF_DAYS = [dt.date(2026, 11, 1), dt.date(2026, 11, 12), dt.date(2026, 12, 1), dt.date(2027, 1, 10), dt.date(2028, 3, 1), dt.date(2026, 10, 20)]
# Release and Delivery Cycle must not move the EDCT Days, Epics by AI and Open Bugs tiles; Projects and Teams do. (Epics Delivered and Forecast Epics follow the Release and the Delivery Cycle: see below.)
STATES = ["", "p=PMN", "p=PMN|CXCO", "TEAM", "p=CXWFM|WFM", "p=CXSUP", "r=26.2&dc=2"]

TILE_JS = r"""(() => {
  const txt = n => n ? n.textContent.replace(/\s+/g, ' ').trim() : null;
  const a2 = a => ({href: a.getAttribute('href'), text: txt(a), tip: a.getAttribute('data-tip')});
  const tiles = {};
  document.querySelectorAll('#kpis .kpi').forEach(k => {
    const l = k.querySelector('.l'); if (!l) return;
    const name = (l.firstChild ? l.firstChild.textContent : '').trim(), mark = l.querySelector('.infomark');
    tiles[name] = {kicker: txt(k.querySelector('.k')), v: txt(k.querySelector('.v')), vLinks: [...k.querySelectorAll('.v a')].map(a2), s: txt(k.querySelector('.s')),
      sLinks: [...k.querySelectorAll('.s a')].map(a2), sTips: [...k.querySelectorAll('.s .tt')].map(n => n.getAttribute('data-tip')), x: txt(k.querySelector('.x')),
      info: mark ? mark.getAttribute('data-tip') : null, all: txt(k)};
  });
  const h = id => { const n = document.getElementById(id); return n ? txt(n) : null; };
  return {asOf: iso(asOfDay()), tiles, projects: [...state.projects], teams: [...state.teams], gran: state.gran, effHead: h('eff-head'), aiHead: h('ai-head'), hint: txt(document.querySelector('#g-gran .hintline')),
    errors: [], effCap: h('eff-cap'), aiCap: h('ai-cap')};
})()"""


def jql_of(href: str):
    q = urllib.parse.urlsplit(href)
    if q.path.rstrip("/") != "/issues":
        return None
    return urllib.parse.parse_qs(q.query, keep_blank_values=True).get("jql", [""])[0]


def rnd(x: float) -> int:
    """JavaScript Math.round: halves go up."""
    import math
    return math.floor(x + .5)


def pct(a: int, b: int):
    return rnd(100 * a / b) if b else None


def window_days(as_of: dt.date, back: int = 0):
    """(first day, last day) inclusive, as ISO strings. back=0 the 30 days ending on the as-of day; back=1 the 30 days before them."""
    last = as_of - dt.timedelta(days=back * WINDOW)
    return (last - dt.timedelta(days=WINDOW - 1)).isoformat(), last.isoformat()


def recount(data: dict, projects, teams, first: str, last: str) -> dict:
    """The independent recount from the baked epics. Done, resolved on a day of the window, in the selected projects and teams."""
    pop = []
    for e in data["epics"]:
        if e["s"] != "Done" or not e.get("rd") or not (first <= e["rd"] <= last) or e["p"] not in projects:
            continue
        if teams and not (set(e.get("tm") or []) & set(teams)):
            continue
        pop.append(e)
    kept = [e for e in pop if str(e.get("cat") or "").lower() not in EXCL]
    ai = [e for e in kept if e.get("ai")]
    edct = [e for e in pop if e.get("cat") != "Maintenance" and e.get("ai") and e.get("edct") is not None]
    ai_edct_pop = [e for e in pop if e.get("cat") != "Maintenance" and e.get("ai")]                    # what the EDCT link lists (Jira cannot search for the EDCT)
    return {"pop": pop, "kept": kept, "ai": ai, "excl": len(pop) - len(kept), "edct": edct, "edctAvg": sum(e["edct"] for e in edct) / len(edct) if edct else None,
            "linkEdct": ai_edct_pop, "notAi": [e for e in kept if not e.get("ai")]}


def keys(es) -> set:
    return {e["k"] for e in es}


def bounds_of(jql: str):
    m = re.search(r'resolutiondate >= "(\d{4}-\d\d-\d\d)" AND resolutiondate < "(\d{4}-\d\d-\d\d)"', jql or "")
    return (m.group(1), m.group(2)) if m else None


def tip_kind(tip: str) -> str:
    t = tip or ""
    if t.startswith("The previous"):
        return "prev"
    if "not marked as AI, resolved" in t:
        return "notai"
    if re.search(r"epics? implemented by AI, resolved", t):
        return "ai"
    if re.match(r"\d+ epics? resolved in", t):
        return "done"
    return "other"


def check_state(res: dict, data: dict, as_of: dt.date, tag: str, universe: list, facts: list) -> list[str]:
    p = []
    if res.get("__error"):
        return [f"{tag} the page probe failed: {res['__error'][:200]}"]
    if res["asOf"] != as_of.isoformat():
        return [f"{tag} the page's as-of day is {res['asOf']}, the fixture was built for {as_of}"]
    first, last = window_days(as_of)
    pfirst, plast = window_days(as_of, 1)
    nxt = (as_of + dt.timedelta(days=1)).isoformat()                            # the exclusive end of the window
    pnxt = (as_of - dt.timedelta(days=WINDOW - 1)).isoformat()                  # the exclusive end of the previous window = the first day of the window
    cur, prev = recount(data, res["projects"], res["teams"], first, last), recount(data, res["projects"], res["teams"], pfirst, plast)
    edct_t, ai_t = res["tiles"].get("EDCT Days"), res["tiles"].get("Epics by AI")
    if not edct_t or not ai_t:
        return [f"{tag} a tile is missing: {sorted(res['tiles'])}"]
    inwin = f"in the last 30 days ({first} to {last})"

    # ---- labels: Last 30 Days, never a calendar month, never "to Date"
    for name, t in (("EDCT Days", edct_t), ("Epics by AI", ai_t)):
        if t["kicker"] != "Last 30 Days":
            p.append(f"{tag} {name}: the kicker is {t['kicker']!r}, not 'Last 30 Days'")
        if re.search(r"to date|month|so far", t["all"], re.I):
            p.append(f"{tag} {name}: the tile text still talks about a calendar period: {t['all'][:160]!r}")
    if "last 30 days" not in (res["hint"] or ""):
        p.append(f"{tag} the Group By hint does not say the tiles use the last 30 days: {res['hint']!r}")

    # ---- EDCT Days
    n_e, avg = len(cur["edct"]), cur["edctAvg"]
    want_v = str(rnd(avg)) if n_e >= EDCT_MIN_N else "–"
    if edct_t["v"] != want_v:
        p.append(f"{tag} EDCT Days prints {edct_t['v']!r}, the recount gives {want_v!r} (n={n_e}, window {first} to {last})")
    want_s = "average of AI-implemented epics" if n_e >= EDCT_MIN_N else (f"fewer than {EDCT_MIN_N} AI-implemented epics with an EDCT" if n_e else "no AI-implemented epics with an EDCT")
    if edct_t["s"] != want_s:
        p.append(f"{tag} EDCT Days sub line is {edct_t['s']!r}, expected {want_s!r}")
    if n_e >= EDCT_MIN_N and not any(inwin in (x or "") and f"over {n_e} AI-implemented {'epic' if n_e == 1 else 'epics'} with an EDCT" in x for x in edct_t["sTips"]):
        p.append(f"{tag} EDCT Days hover text does not name the window and n={n_e} (singular for one epic): {edct_t['sTips']}")
    if n_e >= EDCT_MIN_N:
        over = rnd(avg) - 10
        want_x = f"{over} over the ≤10 target" if over > 0 else "Within the ≤10 target"
        if edct_t["x"] != want_x:
            p.append(f"{tag} EDCT Days fact line is {edct_t['x']!r}, expected {want_x!r}")
    elif edct_t["x"]:
        p.append(f"{tag} EDCT Days shows a target verdict for n={n_e}: {edct_t['x']!r}")

    # ---- Epics by AI
    done, ai = len(cur["kept"]), len(cur["ai"])
    want_v = f"{pct(ai, done)}%" if done >= MIN_N else "–"
    if ai_t["v"] != want_v:
        p.append(f"{tag} Epics by AI prints {ai_t['v']!r}, the recount gives {want_v!r} ({ai} of {done}, window {first} to {last})")
    if done:
        want_s = f"{ai} of {done} resolved{', too few for a share' if done < MIN_N else ''} · {done - ai} not AI"
        pdone, pai = len(prev["kept"]), len(prev["ai"])
        if done >= MIN_N and pdone >= MIN_N:
            want_s += f" · Previous 30 days {pct(pai, pdone)}%"
    else:
        want_s = "no epics resolved in the last 30 days"
    if ai_t["s"] != want_s:
        p.append(f"{tag} Epics by AI sub line is {ai_t['s']!r}, expected {want_s!r}")
    if f"{cur['excl']} resolved {inwin}" not in (ai_t["info"] or ""):
        p.append(f"{tag} the exclusion note does not say '{cur['excl']} resolved {inwin}': {ai_t['info']!r}")

    # ---- links: the bounds in the query, and the epics the query finds
    def found(href):
        j = jql_of(href)
        if j is None:
            return None, None, f"not a Jira issue search: {href}"
        try:
            tree = J.parse(j)
            return {x["key"] for x in universe if J.evaluate(tree, x)}, j, None
        except (J.Malformed, J.Unsupported) as exc:
            return None, j, f"cannot be evaluated: {exc}"

    def verify(name, href, want_keys, bounds, count_text=None, ignore_no_edct=False):
        got, j, err = found(href)
        if err:
            p.append(f"{tag} {name}: the link {err}")
            return
        if bounds_of(j) != bounds:
            p.append(f"{tag} {name}: the link bounds are {bounds_of(j)}, expected {bounds}: {j[:200]}")
        if ignore_no_edct:
            edct = {e["k"]: e.get("edct") for e in data["epics"]}
            got = {k for k in got if edct.get(k) is not None}
        if got != want_keys:
            p.append(f"{tag} {name}: the link query finds {len(got)} epics, the recount {len(want_keys)} (only in query: {sorted(got - want_keys)[:3]}, only in recount: {sorted(want_keys - got)[:3]})")
        if count_text is not None and count_text.replace(",", "") != str(len(want_keys)):
            p.append(f"{tag} {name}: the link prints {count_text}, the recount {len(want_keys)}")

    win_b, prev_b = (first, nxt), (pfirst, pnxt)
    if n_e >= EDCT_MIN_N:
        if len(edct_t["vLinks"]) != 1:
            p.append(f"{tag} EDCT Days value has {len(edct_t['vLinks'])} links")
        else:
            verify("EDCT Days link", edct_t["vLinks"][0]["href"], keys(cur["edct"]), win_b, ignore_no_edct=True)
    elif edct_t["vLinks"]:
        p.append(f"{tag} EDCT Days shows no number but has a link")
    if done >= MIN_N:
        if len(ai_t["vLinks"]) != 1:
            p.append(f"{tag} Epics by AI value has {len(ai_t['vLinks'])} links")
        else:
            verify("Epics by AI value link", ai_t["vLinks"][0]["href"], keys(cur["ai"]), win_b)
    want_kind = {"ai": (cur["ai"], win_b), "done": (cur["kept"], win_b), "notai": (cur["notAi"], win_b)}
    seen = {}
    for a in ai_t["sLinks"]:
        kd = tip_kind(a["tip"])
        seen[kd] = seen.get(kd, 0) + 1
        if kd in want_kind:
            es, b = want_kind[kd]
            verify(f"Epics by AI '{kd}' link", a["href"], keys(es), b, count_text=a["text"])
            if f"resolved {inwin}" not in a["tip"]:
                p.append(f"{tag} Epics by AI '{kd}' link hover does not say '{inwin}': {a['tip']!r}")
        elif kd == "prev":
            verify("Epics by AI previous-window link", a["href"], keys(prev["ai"]), prev_b)
            wants = f"The previous 30 days ({pfirst} to {plast}) were {pct(len(prev['ai']), len(prev['kept']))}%: {len(prev['ai'])} of {len(prev['kept'])} epics resolved"
            if wants not in a["tip"]:
                p.append(f"{tag} the previous-window hover is {a['tip']!r}, expected it to contain {wants!r}")
            if a["text"] != f"Previous 30 days {pct(len(prev['ai']), len(prev['kept']))}%":
                p.append(f"{tag} the comparison text is {a['text']!r}")
        else:
            p.append(f"{tag} Epics by AI has an unexpected link: {a}")
    expect_links = {"ai": 1 if ai else 0, "done": 1 if done else 0, "notai": 1 if done - ai else 0, "prev": 1 if "Previous 30 days" in want_s else 0}
    for kd, n in expect_links.items():
        if seen.get(kd, 0) != n:
            p.append(f"{tag} Epics by AI: {seen.get(kd, 0)} '{kd}' links, expected {n}")

    # ---- the two charts stay on their calendar periods: the current month of the AI chart is the calendar month, not the tile
    if res["gran"] == "month" and res["aiHead"] is not None:
        mon = as_of.isoformat()[:7]
        mp = [e for e in recount_month(data, res["projects"], res["teams"], mon)]
        mk = [e for e in mp if str(e.get("cat") or "").lower() not in EXCL]
        mai = [e for e in mk if e.get("ai")]
        if len(mk) >= MIN_N:
            if not res["aiHead"].startswith(f"{pct(len(mai), len(mk))}% {mon} so far · {len(mai)} of {len(mk)}"):
                p.append(f"{tag} the AI Adoption headline moved off the calendar month {mon}: {res['aiHead'][:120]!r}, expected {pct(len(mai), len(mk))}% {mon} so far · {len(mai)} of {len(mk)}")
        elif not res["aiHead"].startswith("–") or mon not in res["aiHead"]:
            p.append(f"{tag} the AI Adoption headline with fewer than {MIN_N} epics is {res['aiHead'][:120]!r}")
        if mon not in (res["effHead"] or ""):
            p.append(f"{tag} the Efficiency headline does not name the calendar month {mon}: {res['effHead']!r}")
        for name, cap in (("Efficiency", res["effCap"]), ("AI Adoption", res["aiCap"])):
            if "last 30 days" not in (cap or ""):
                p.append(f"{tag} the {name} disclosure does not say that the tile at the top uses the last 30 days")
    facts.append(f"{as_of} {tag.strip('[]')}: EDCT {edct_t['v']} (n={n_e}), AI {ai_t['v']} ({ai} of {done}), previous {len(prev['ai'])} of {len(prev['kept'])}")
    return p


def recount_month(data, projects, teams, mon):
    out = []
    for e in data["epics"]:
        if e["s"] != "Done" or not e.get("rd") or not e["rd"].startswith(mon) or e["p"] not in projects:
            continue
        if teams and not (set(e.get("tm") or []) & set(teams)):
            continue
        out.append(e)
    return out


_data: dict = {}


def data_for(as_of: dt.date) -> dict:
    """The fictitious payload built so that the page's as-of day (the generation day) is `as_of`: it is built for two days later."""
    if as_of not in _data:
        d = MS.make(as_of + dt.timedelta(days=2))
        _add_edge_epics(d, as_of)
        _data[as_of] = d
    return _data[as_of]


def _add_edge_epics(d: dict, as_of: dt.date) -> None:
    """Epics resolved ON the edges of both windows, so that a window that is one day too long, too short or shifted changes a number: AI-implemented, no Issue Category, with an EDCT.
    Offsets from the as-of day: +1 (after it: out), 0 and -29 (the window's last and first day: in), -30 (the previous window's last day), -59 and -60 (its first day: in; the day before: out)."""
    proto = next(e for e in d["epics"] if e["s"] == "Done" and e["p"] == "PMN" and e.get("ai") and e.get("edct") is not None and e.get("cat") != "Maintenance")
    for i, off in enumerate((1, 0, -29, -30, -59, -60)):
        e = dict(proto, k=f"PMN-99{900 + i}", rd=(as_of + dt.timedelta(days=off)).isoformat(), cat=None, ai=True, edct=7 + i)
        d["epics"].append(e)


def state_hash(spec: str, team: str) -> str:
    return "&".join(f"t={urllib.parse.quote(team)}" if x == "TEAM" else x for x in spec.split("&")) if spec else ""


def run_matrix(template: Path, as_ofs, states, label: str):
    """Return (problems, facts) for every (as-of day, filter state)."""
    probs, facts = [], []
    for day in as_ofs:
        data = data_for(day)
        team = data["cap"]["teams"][0]
        universe = [LC.epic_issue(e) for e in data["epics"]]
        url = ctx.write(MS.render_page(data, template), "tiles")
        for spec in states:
            ch = ctx.chrome
            ch.goto(url + "#" + state_hash("g=month" + ("&" + spec if spec else ""), team))
            kit.wait_ready(ch)
            res = ch.js(TILE_JS)
            err = ch.console_errors()
            probs += [f"[{label} {day}] page error: {e}" for e in err[:2]]
            probs += check_state(res, data, day, f"[{label} {day} {spec or '(default)'}]", universe, facts)
    return probs, facts


@SUITE.test("tiles_are_the_last_30_days_and_every_link_opens_the_epics_counted")
def _(t: T):
    """EDCT Days and Epics by AI over the 30 days ending on the as-of day: value, sub lines, hover text, comparison and every link equal an independent recount; 6 as-of days x 7 filter states."""
    probs, facts = run_matrix(ctx.template, AS_OF_DAYS, STATES, "fixture")
    for x in probs[:20]:
        t.failures.append(x)
    t.passed += 0 if probs else 1
    t.check(len(facts) == len(AS_OF_DAYS) * len(STATES), f"every (as-of day, state) was compared: {len(facts)}")
    for f in facts[:len(STATES)] + facts[-2:]:
        t.note(f)


@SUITE.test("tiles_fixture_is_not_blind")
def _(t: T):
    """The recount must see every kind of epic the rules are about inside the windows (Maintenance, SOW, not AI, AI without an EDCT is not needed), and both sides of the 5-epic rule (which the AI share keeps; the EDCT average has none)."""
    seen = {"Maintenance in a window": 0, "SOW in a window": 0, "not AI in a window": 0, "AI in a window": 0, "window across a month boundary": 0, "a tile above 5 epics": 0, "a tile under 5 epics": 0,
            "an epic resolved after the as-of day": 0}
    for day in AS_OF_DAYS:
        data = data_for(day)
        first, last = window_days(day)
        if first[:7] != last[:7]:
            seen["window across a month boundary"] += 1
        for projects, teams in ((["PMN"], []), (["CXSUP"], []), (list(data["projects"]), []), (list(data["projects"]), [data["cap"]["teams"][0]])):
            c = recount(data, projects, teams, first, last)
            seen["Maintenance in a window"] += any(e.get("cat") == "Maintenance" for e in c["pop"])
            seen["SOW in a window"] += any(str(e.get("cat") or "").lower() == "sow" for e in c["pop"])
            seen["not AI in a window"] += bool(c["notAi"])
            seen["AI in a window"] += bool(c["ai"])
            seen["a tile above 5 epics"] += len(c["kept"]) >= MIN_N
            seen["a tile under 5 epics"] += len(c["kept"]) < MIN_N
        seen["an epic resolved after the as-of day"] += any(e["s"] == "Done" and e.get("rd") and e["rd"] > last for e in data["epics"])
    for k, v in seen.items():
        t.check(v > 0, f"the fixture matrix has {k}")
    t.note("; ".join(f"{k}: {v}" for k, v in seen.items()))


# ================================================================ the Efficiency EDCT chart and the AI Adoption chart (calendar months), and the tile against the chart
# Owner decision 2026-12-02: the EDCT average needs 5 epics (tile and chart, EDCT_MIN_N), the same as the share of "Epics by AI" (MIN_N).
CHART_JS = r"""(() => {
  const txt = n => n ? n.textContent.replace(/\s+/g, ' ').trim() : null;
  const chart = (cid, did, hid) => {
    const host = document.getElementById(cid), svg = host.querySelector('svg');
    const groups = svg ? [...svg.querySelectorAll('a.cl, g.cl')].filter(g => !/^Target/.test(g.getAttribute('data-tip') || '') && ![...g.querySelectorAll('text')].every(t => /^n=\d+$/.test(txt(t)))).map(g => ({tip: g.getAttribute('data-tip'), href: g.getAttribute('href'),
      bars: g.querySelectorAll('rect:not(.hit)').length, texts: [...g.querySelectorAll('text')].map(txt)})) : [];
    const ns = svg ? [...svg.querySelectorAll('text')].map(txt).filter(t => /^n=\d+$/.test(t)) : [];      // the n= label is plain text or, on the AI chart, a link to the epics it counts
    const rows = [...document.querySelectorAll('#' + did + ' tbody tr')].map(tr => [...tr.children].map(c => { const a = c.querySelector('a'); return {text: txt(c), href: a ? a.getAttribute('href') : null}; }));
    const smalls = svg ? [...svg.querySelectorAll('text')].map(txt).filter(t => t === 'n<5').length : 0;
    return {groups, ns, smalls, rows, head: txt(document.getElementById(hid)), empty: txt(host.querySelector('.empty')), hasSvg: !!svg, cap: txt(document.getElementById(hid.replace('head', 'cap')))};
  };
  return {asOf: iso(asOfDay()), gran: state.gran, projects: [...state.projects], teams: [...state.teams], eff: chart('eff-chart', 'eff-data', 'eff-head'), ai: chart('ai-chart', 'ai-data', 'ai-head')};
})()"""

EFF_EMPTY = f"Not enough resolved epics yet. Each month needs at least {EDCT_MIN_N}."


def month_periods(as_of: dt.date, n: int = 4) -> list:
    """The last n calendar months ending with the as-of day's month: (label, first day, first day of the next month, is the running one). Independent of the page."""
    out = []
    for i in range(n - 1, -1, -1):
        y, m = as_of.year, as_of.month - i
        while m < 1:
            y, m = y - 1, m + 12
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((f"{y}-{m:02d}" + ("*" if i == 0 else ""), dt.date(y, m, 1).isoformat(), dt.date(ny, nm, 1).isoformat(), i == 0))
    return out


def month_recount(data: dict, projects, teams, first: str, nxt: str) -> dict:
    """Done epics resolved in [first, nxt) in the selected projects and teams. EDCT population: AI-implemented, not Maintenance, with an EDCT. AI population: not Maintenance, not SOW."""
    pop = [e for e in data["epics"] if e["s"] == "Done" and e.get("rd") and first <= e["rd"] < nxt and e["p"] in projects and (not teams or set(e.get("tm") or []) & set(teams))]
    edct = [e for e in pop if e.get("cat") != "Maintenance" and e.get("ai") and e.get("edct") is not None]
    kept = [e for e in pop if str(e.get("cat") or "").lower() not in EXCL]
    return {"pop": pop, "edct": edct, "avg": sum(e["edct"] for e in edct) / len(edct) if edct else None, "kept": kept, "ai": [e for e in kept if e.get("ai")]}


def _epic_word(n: int) -> str:
    return "epic" if n == 1 else "epics"


def check_charts(res: dict, data: dict, tag: str, universe: list) -> list[str]:
    """Efficiency (EDCT average per calendar month) and AI Adoption (share) against an independent recount: bar or placeholder, hover text, head line, Show-data table, links."""
    p = []
    if res.get("__error"):
        return [f"{tag} the page probe failed: {res['__error'][:200]}"]
    as_of = dt.date.fromisoformat(res["asOf"])
    per = month_periods(as_of)
    rc = [month_recount(data, res["projects"], res["teams"], f, n) for _, f, n, _ in per]
    eff, ai = res["eff"], res["ai"]

    def keys_of(href):
        j = jql_of(href or "")
        if j is None:
            return None
        try:
            tree = J.parse(j)
            return {x["key"] for x in universe if J.evaluate(tree, x)}
        except (J.Malformed, J.Unsupported):
            return None

    edct_by_key = {e["k"]: e.get("edct") for e in data["epics"]}
    # ---- Efficiency
    if all(len(c["edct"]) < EDCT_MIN_N for c in rc):
        if eff["hasSvg"] or eff["empty"] != EFF_EMPTY:
            p.append(f"{tag} Efficiency: no period has {EDCT_MIN_N} epics with an EDCT, expected the empty text {EFF_EMPTY!r}, got {eff['empty']!r} (svg: {eff['hasSvg']})")
    elif not eff["hasSvg"]:
        p.append(f"{tag} Efficiency: no chart although a period has {EDCT_MIN_N} or more epics with an EDCT (empty text {eff['empty']!r})")
    elif len(eff["groups"]) != len(per) or len(eff["ns"]) != len(per) or len(eff["rows"]) != len(per):
        p.append(f"{tag} Efficiency: {len(eff['groups'])} marks, {len(eff['ns'])} n labels, {len(eff['rows'])} table rows for {len(per)} periods")
    else:
        for i, ((label, _, _, running), c) in enumerate(zip(per, rc)):
            g, n, avg = eff["groups"][i], len(c["edct"]), c["avg"]
            ptip = f"{label.rstrip('*')} (running)" if running else label       # the hover names the running period in words, the axis label keeps the asterisk
            if eff["ns"][i] != f"n={n}":
                p.append(f"{tag} Efficiency {label}: the label under the bar is {eff['ns'][i]!r}, the recount has n={n}")
            if n >= EDCT_MIN_N:
                want_tip = f"{ptip}\nAverage EDCT {rnd(avg)} days\n{n} AI-implemented {_epic_word(n)} with an EDCT"
                if g["bars"] != 1 or str(rnd(avg)) not in g["texts"]:
                    p.append(f"{tag} Efficiency {label}: n={n} should show a bar labelled {rnd(avg)}, the mark has {g['bars']} bars and texts {g['texts']}")
            else:
                want_tip = f"{ptip}\n{f'Fewer than {EDCT_MIN_N} AI-implemented epics with an EDCT' if n else 'No AI-implemented epics with an EDCT'}, so no average is shown"
                if g["bars"] != 0 or g["texts"] != ["n<5"]:
                    p.append(f"{tag} Efficiency {label}: n={n} (under {EDCT_MIN_N}) should show no bar and 'n<5', the mark has {g['bars']} bars and texts {g['texts']}")
            if g["tip"] != want_tip:
                p.append(f"{tag} Efficiency {label}: the hover text is {g['tip']!r}, expected {want_tip!r}")
            row = eff["rows"][i]
            want_val = str(rnd(avg)) if n >= EDCT_MIN_N else "–"
            if [row[0]["text"], row[1]["text"], row[2]["text"]] != [label, str(n), want_val]:
                p.append(f"{tag} Efficiency {label}: the Show-data row is {[x['text'] for x in row]}, expected {[label, str(n), want_val]}")
            for what, href in (("bar link", g["href"]), ("Epics link of the table", row[1]["href"])):
                if what == "Epics link of the table" and not n:
                    if href:
                        p.append(f"{tag} Efficiency {label}: the table links {n} epics")
                    continue
                got = keys_of(href)
                if got is None:
                    p.append(f"{tag} Efficiency {label}: the {what} cannot be evaluated: {href}")
                elif {k for k in got if edct_by_key.get(k) is not None} != keys(c["edct"]):
                    p.append(f"{tag} Efficiency {label}: the {what} finds {len({k for k in got if edct_by_key.get(k) is not None})} epics with an EDCT, the recount {n}")
    # the head line and the caption are checked in every state, also when no period reaches 5 and the chart is replaced by its empty text
    label, c = per[-1][0], rc[-1]
    n, avg = len(c["edct"]), c["avg"]
    mon = label.rstrip("*")
    if n >= EDCT_MIN_N:
        over = rnd(avg) - 10
        want = f"{rnd(avg)} days {mon} so far · {n} {_epic_word(n)} · {f'{over} over' if over > 0 else 'within'} the ≤10 target"
    else:
        want = f"– {mon} · fewer than {EDCT_MIN_N} epics so far" if n else f"– {mon} · no epics with an EDCT so far"
    if eff["head"] != want:
        p.append(f"{tag} Efficiency head line is {eff['head']!r}, expected {want!r}")
    if "None is shown for fewer than 5" not in (eff["cap"] or ""):
        p.append(f"{tag} Efficiency does not say that fewer than 5 epics show no average: {(eff['cap'] or '')[:80]!r}")
    # ---- AI Adoption: the 5-epic rule of the share is unchanged
    if all(len(c["kept"]) < MIN_N for c in rc):
        want_empty = f"Not enough resolved epics yet. Each month needs at least {MIN_N}."          # every period is under 5: nothing to plot, as before
        if ai["hasSvg"] or ai["empty"] != want_empty:
            p.append(f"{tag} AI Adoption: every period has under {MIN_N} epics, expected the empty text {want_empty!r}, got {ai['empty']!r} (svg: {ai['hasSvg']})")
        d, a = len(rc[-1]["kept"]), 0
        if ai["head"] != f"– {per[-1][0].rstrip('*')} · fewer than {MIN_N} epics so far":
            p.append(f"{tag} AI Adoption head line of an under-5 period is {ai['head']!r}")
    elif len(ai["groups"]) != len(per) or len(ai["rows"]) != len(per):
        p.append(f"{tag} AI Adoption: {len(ai['groups'])} marks, {len(ai['rows'])} table rows for {len(per)} periods")
    else:
        for i, ((label, _, _, running), c) in enumerate(zip(per, rc)):
            g, d, a = ai["groups"][i], len(c["kept"]), len(c["ai"])
            ptip = f"{label.rstrip('*')} (running)" if running else label       # the hover names the running period in words
            if d >= MIN_N:
                if g["bars"] != 1 or g["texts"] != [f"{pct(a, d)}%", str(a)]:
                    p.append(f"{tag} AI Adoption {label}: {d} epics should show the share {pct(a, d)}% and a column labelled {a}, the mark has {g['bars']} columns and texts {g['texts']}")
                if not (g["tip"] or "").startswith(f"{ptip}: {pct(a, d)}% marked as AI ({a} of {d})"):
                    p.append(f"{tag} AI Adoption {label}: the hover text is {g['tip']!r}")
            else:
                if g["bars"] != 1 or g["texts"] != [str(a)]:      # no share under 5 epics, but the column still counts the AI epics (two panels, like the pull request card); "n<5" is written under the column
                    p.append(f"{tag} AI Adoption {label}: {d} epics (under {MIN_N}) should show no share and a column labelled {a}, the mark has {g['bars']} columns and texts {g['texts']}")
                if not (g["tip"] or "").startswith(f"{ptip}\nFewer than {MIN_N} epics resolved, so no share is shown"):
                    p.append(f"{tag} AI Adoption {label}: the hover text of an under-5 period is {g['tip']!r}")
            row = ai["rows"][i]
            if [row[0]["text"], row[1]["text"], row[2]["text"]] != [per[i][0], str(d), f"{pct(a, d)}%" if d >= MIN_N else "–"]:
                p.append(f"{tag} AI Adoption {label}: the Show-data row is {[x['text'] for x in row][:3]}")
        smalls = sum(1 for c in rc if len(c["ai"]) < MIN_N)
        if ai["smalls"] != smalls:
            p.append(f"{tag} AI Adoption: {ai['smalls']} 'n<5' labels under the columns, {smalls} periods have fewer than {MIN_N} AI epics")
        if ai["ns"]:
            p.append(f"{tag} AI Adoption: the n= labels are gone, the chart still has {ai['ns'][:3]}")
        label, c = per[-1][0].rstrip("*"), rc[-1]
        d, a = len(c["kept"]), len(c["ai"])
        if d < MIN_N and ai["head"] != f"– {label} · fewer than {MIN_N} epics so far":
            p.append(f"{tag} AI Adoption head line of an under-5 period is {ai['head']!r}")
        if d >= MIN_N and not (ai["head"] or "").startswith(f"{pct(a, d)}% {label} so far · {a} of {d}"):
            p.append(f"{tag} AI Adoption head line is {ai['head']!r}")
    return p


# ---- the controlled fixture: fictitious teams whose epics put exactly 0, 1, 3, 4 and 5 epics into a month (as-of 2026-11-12: months 2026-08 .. 2026-11, the last one running)
CH_AS_OF = dt.date(2026, 11, 12)
CH_TEAMS = {"Team Zulu": "1 epic in 2026-10 (and an epic of every other kind that must not count), 4 in 2026-09, none in 2026-08 and 2026-11",
            "Team Yankee": "one epic in the running month 2026-11 and nothing else",
            "Team Xray": "no epic with an EDCT at all (not AI, or AI without an EDCT)",
            "Team Whiskey": "5 epics resolved in 2026-10, 3 of them AI-implemented with an EDCT; 4 AI-implemented epics in 2026-09 (the AI share and the EDCT average both say n<5)",
            "Team Victor": "exactly 5 AI-implemented epics with an EDCT in 2026-10, all inside the tile window, 6 in 2026-09 (both shown) and 4 in 2026-08 (n<5): the boundary of the minimum"}
_ch_data: dict = {}


def chart_data() -> dict:
    """Fictitious epics, each a copy of an existing Done PMN epic with its own key, team, day, Issue Category, AI flag and EDCT. Days are in the window of the tiles (2026-10-14 to 2026-11-12) when the tile is to agree with the chart."""
    if CH_AS_OF not in _ch_data:
        import copy
        d = copy.deepcopy(data_for(CH_AS_OF))
        proto = next(e for e in d["epics"] if e["s"] == "Done" and e["p"] == "PMN" and e.get("ai") and e.get("edct") is not None and e.get("cat") != "Maintenance")
        spec = [  # (team, day, AI-implemented, Issue Category, EDCT)
            ("Team Zulu", "2026-09-03", True, None, 8), ("Team Zulu", "2026-09-10", True, None, 12), ("Team Zulu", "2026-09-17", True, None, 15), ("Team Zulu", "2026-09-28", True, None, 11),
            ("Team Zulu", "2026-10-20", True, None, 17), ("Team Zulu", "2026-10-21", True, "Maintenance", 3), ("Team Zulu", "2026-10-22", False, None, 40), ("Team Zulu", "2026-10-23", True, None, None),
            ("Team Yankee", "2026-11-05", True, None, 14),
            ("Team Victor", "2026-10-15", True, None, 8), ("Team Victor", "2026-10-16", True, None, 10), ("Team Victor", "2026-10-17", True, None, 12), ("Team Victor", "2026-10-18", True, None, 14), ("Team Victor", "2026-10-19", True, None, 16),
            ("Team Victor", "2026-09-01", True, None, 9), ("Team Victor", "2026-09-02", True, None, 9), ("Team Victor", "2026-09-03", True, None, 9), ("Team Victor", "2026-09-04", True, None, 9), ("Team Victor", "2026-09-05", True, None, 9), ("Team Victor", "2026-09-06", True, None, 15),
            ("Team Victor", "2026-08-10", True, None, 20), ("Team Victor", "2026-08-11", True, None, 20), ("Team Victor", "2026-08-12", True, None, 20), ("Team Victor", "2026-08-13", True, None, 20),
            ("Team Xray", "2026-10-12", False, None, 5), ("Team Xray", "2026-10-13", True, None, None),
            ("Team Whiskey", "2026-10-02", True, None, 6), ("Team Whiskey", "2026-10-03", True, None, 9), ("Team Whiskey", "2026-10-04", True, None, 12),
            ("Team Whiskey", "2026-10-12", False, None, 30), ("Team Whiskey", "2026-10-13", False, None, 25),
            ("Team Whiskey", "2026-09-08", True, None, 10), ("Team Whiskey", "2026-09-09", True, None, 10), ("Team Whiskey", "2026-09-10", True, None, 10), ("Team Whiskey", "2026-09-11", True, None, 13),
        ]
        for i, (team, day, ai, cat, edct) in enumerate(spec):
            e = dict(proto, k=f"PMN-998{i:02d}", rd=day, tm=[team], ai=ai, cat=cat, edct=edct, m=proto.get("m") if ai else None)
            e["ip"], e["vl"], e["cal"] = (edct, 0, edct) if edct is not None else (None, None, None)
            d["epics"].append(e)
        _ch_data[CH_AS_OF] = d
    return _ch_data[CH_AS_OF]


def run_chart_states(template: Path, label: str, with_tiles: bool = True):
    """Every controlled team (and the whole fixture) in month view: the two charts and, for the tiles, the same recount as the tile matrix. Returns (problems, per-team facts)."""
    probs, facts = [], {}
    data = chart_data()
    universe = [LC.epic_issue(e) for e in data["epics"]]
    url = ctx.write(MS.render_page(data, template), "edctchart")
    for spec in list(CH_TEAMS) + [None]:
        tag = f"[{label} {spec or 'all teams'}]"
        ch = ctx.chrome
        ch.goto(url + "#g=month" + (f"&t={urllib.parse.quote(spec)}" if spec else ""))
        kit.wait_ready(ch)
        res = ch.js(CHART_JS)
        probs += [f"{tag} page error: {e}" for e in ch.console_errors()[:2]]
        probs += check_charts(res, data, tag, universe)
        if with_tiles:
            tres = ch.js(TILE_JS)
            probs += check_state(tres, data, CH_AS_OF, tag, universe, [])
            facts[spec] = (res, tres)
    return probs, facts


@SUITE.test("edct_chart_and_tile_need_five_epics")
def _(t: T):
    """Efficiency EDCT chart (bars, 'n=' labels, hover text, head line, Show-data table, links), the AI Adoption chart and the EDCT Days tile against an independent recount, on fictitious teams
    with exactly 0, 1, 3, 4, 5 and 6 EDCT epics in a month. Under 5 epics neither the EDCT average nor the AI share is shown."""
    probs, facts = run_chart_states(ctx.template, "fixture")
    for x in probs[:20]:
        t.failures.append(x)
    t.passed += 0 if probs else 1
    t.check(len(facts) == len(CH_TEAMS) + 1, f"every controlled team was compared: {sorted(k or 'all' for k in facts)}")
    # the fixture really holds the cases the brief names (recounted here, not read off the page)
    data = chart_data()
    ns = {}
    for team in CH_TEAMS:
        for label, first, nxt, _ in month_periods(CH_AS_OF):
            ns[(team, label)] = len(month_recount(data, ["PMN"], [team], first, nxt)["edct"])
    t.check(ns[("Team Zulu", "2026-10")] == 1 and ns[("Team Zulu", "2026-09")] == 4 and ns[("Team Zulu", "2026-08")] == 0 and ns[("Team Whiskey", "2026-10")] == 3 and ns[("Team Whiskey", "2026-09")] == 4 and ns[("Team Yankee", "2026-11*")] == 1
            and ns[("Team Victor", "2026-10")] == 5 and ns[("Team Victor", "2026-09")] == 6 and ns[("Team Victor", "2026-08")] == 4,
            f"the fixture holds exactly 1, 4, 0, 3, 5 and 6 EDCT epics in the months the checks are about: {ns}")
    # the tile and the chart agree for the same window: Victor's five epics of 2026-10 all lie in the tile window (2026-10-14 to 2026-11-12)
    res, tres = facts["Team Victor"]
    bar, tile = res["eff"]["groups"][2]["texts"], tres["tiles"]["EDCT Days"]["v"]
    t.check(tile in bar and tile != "–", f"Team Victor: the EDCT Days tile ({tile}) and the chart bar of the same epics ({bar}) agree")
    w = facts["Team Whiskey"][0]
    t.check(w["eff"]["empty"] == EFF_EMPTY and w["ai"]["groups"][1]["texts"] == ["4"] and w["ai"]["groups"][2]["texts"] == ["60%", "3"],
            f"4 epics in 2026-09 and 3 in 2026-10: the EDCT chart has nothing to plot ({w['eff']['empty']!r}) and the AI share says n<5 ({w['ai']['groups'][1]['texts']}); 5 epics in 2026-10 give a share ({w['ai']['groups'][2]['texts']})")
    v = facts["Team Victor"]
    vg = v[0]["eff"]["groups"]
    t.check(vg[2]["texts"] == ["12"] and vg[1]["texts"] == ["10"] and vg[0]["texts"] == ["n<5"] and vg[3]["texts"] == ["n<5"] and vg[0]["bars"] == 0,
            f"exactly 5 epics in 2026-10 and 6 in 2026-09 show the average, 4 in 2026-08 and none in 2026-11 say n<5: {[g['texts'] for g in vg]}")
    vt = v[1]["tiles"]["EDCT Days"]
    t.check(vt["v"] == "12" and vt["s"] == "average of AI-implemented epics" and vt["x"] == "2 over the ≤10 target", f"five epics in the tile window give a tile, its sub line and its target line: {vt['v']!r} {vt['s']!r} {vt['x']!r}")
    z = facts["Team Zulu"][1]["tiles"]["EDCT Days"]
    t.check(z["v"] == "–" and z["s"] == "fewer than 5 AI-implemented epics with an EDCT" and not z["x"], f"one epic gives no tile value, 'fewer than 5' and no target line: {z['v']!r} {z['s']!r} {z['x']!r}")
    x = facts["Team Xray"]
    t.check(x[0]["eff"]["empty"] == EFF_EMPTY and x[1]["tiles"]["EDCT Days"]["v"] == "–" and x[1]["tiles"]["EDCT Days"]["s"] == "no AI-implemented epics with an EDCT", "with no EDCT epic at all the chart says so and the tile is '–'")
    for k, v in facts.items():
        t.note(f"{k or 'all teams'}: EDCT tile {v[1]['tiles']['EDCT Days']['v']}, chart {[g['texts'] for g in v[0]['eff']['groups']]}")


@SUITE.test("edct_chart_equals_an_independent_recount_in_the_filter_matrix")
def _(t: T):
    """The same chart check over the generated fixture: three as-of days x four filter states (months), all periods."""
    probs, n = [], 0
    for day in (dt.date(2026, 11, 1), dt.date(2026, 11, 12), dt.date(2027, 1, 10)):
        data = data_for(day)
        team = data["cap"]["teams"][0]
        universe = [LC.epic_issue(e) for e in data["epics"]]
        url = ctx.write(MS.render_page(data, ctx.template), "edctmatrix")
        for spec in ("", "p=PMN", "p=CXSUP", "TEAM"):
            ch = ctx.chrome
            ch.goto(url + "#" + state_hash("g=month" + ("&" + spec if spec else ""), team))
            kit.wait_ready(ch)
            res = ch.js(CHART_JS)
            probs += [f"[{day} {spec or '(default)'}] page error: {e}" for e in ch.console_errors()[:2]]
            probs += check_charts(res, data, f"[{day} {spec or '(default)'}]", universe)
            n += 1
    for x in probs[:20]:
        t.failures.append(x)
    t.passed += 0 if probs else 1
    t.check(n == 12, f"every state was compared: {n}")


CHART_MUTATIONS = [
    ("the minimum of 1 back on the Efficiency chart", "avg: m.edctN >= EDCT_MIN_N ? m.edctAvg : null}; });", "avg: m.edctN >= 1 ? m.edctAvg : null}; });"),
    ("the minimum of 1 back on the EDCT Days tile", 'v: ms.edctN >= EDCT_MIN_N ? tlink(', 'v: ms.edctN >= 1 ? tlink('),
    ("the minimum of 1 back on the tile's target line", "if (ms.edctN >= EDCT_MIN_N) { const a = Math.round(ms.edctAvg)", "if (ms.edctN >= 1) { const a = Math.round(ms.edctAvg)"),
    ("the minimum of 1 back on the head line of the chart", "head.innerHTML = a == null ? `– <small>", "head.innerHTML = a == null && !cur.n ? `– <small>"),
    ("a minimum of 6 on the Efficiency chart (the boundary at 5 is lost)", "avg: m.edctN >= EDCT_MIN_N ? m.edctAvg : null}; });", "avg: m.edctN >= EDCT_MIN_N + 1 ? m.edctAvg : null}; });"),
    ("the minimum removed from the AI Adoption chart", "share: m.done >= MIN_N ? pct(m.ai, m.done) : null}", "share: m.done >= 1 ? pct(m.ai, m.done) : null}"),
    ("the average over Maintenance epics too", 'withEdct = pop.filter(e => e.cat !== "Maintenance" && e.ai && e.edct != null)', "withEdct = pop.filter(e => e.ai && e.edct != null)"),
    ("the average over epics that AI did not implement too", 'withEdct = pop.filter(e => e.cat !== "Maintenance" && e.ai && e.edct != null)', 'withEdct = pop.filter(e => e.cat !== "Maintenance" && e.edct != null)'),
    ("a hover text of an under-5 bar that says there are none", '${r.n ? `Fewer than ${EDCT_MIN_N} AI-implemented epics with an EDCT` : "No AI-implemented epics with an EDCT"}, so no average', '${"No AI-implemented epics with an EDCT"}, so no average'),
    ("a tile sub line of an under-5 window that says there are none", '(ms.edctN ? `fewer than ${EDCT_MIN_N} AI-implemented epics with an EDCT` : "no AI-implemented epics with an EDCT")', '"no AI-implemented epics with an EDCT"'),
    ("a placeholder 'n<5' on a period with no epic", 'text-anchor="middle" font-size="11" fill="#5A5F6B">${(o.min == null ? MIN_N : o.min) > 1', 'text-anchor="middle" font-size="11" fill="#5A5F6B">${0 > 1'),
]


@SUITE.test("edct_chart_oracle_selftest_catches_seeded_defects")
def _(t: T):
    """Seeded defects: the minimum applied again on the chart, the tile, the target line or the head line; the minimum removed from the AI share; the wrong epic set averaged; a wrong hover text."""
    src = ctx.template.read_text(encoding="utf-8")
    ran = 0
    for label, old, new in CHART_MUTATIONS:
        if src.count(old) != 1:
            t.check(False, f"the pattern of the seeded defect '{label}' is not in the template exactly once")
            continue
        ran += 1
        tmp = Path(ctx.dir) / f"edct_mutant_{ran}.html"
        tmp.write_text(src.replace(old, new, 1), encoding="utf-8")
        probs, _ = run_chart_states(tmp, "mutant")
        t.check(bool(probs), f"seeded defect caught: {label} ({len(probs)} findings)")
    if not ran:
        raise kit.Skip("none of the seeded defects applies to this template version")


# ================================================================ the oracle must not be blind: seed each defect into a copy of the template and require it to be caught
LAST_DAYS = "const e = asOfDay() + DAY - back * n * DAY, s = e - n * DAY;"
MUTATIONS = [
    ("the calendar month (to date) instead of 30 days",
     LAST_DAYS, "const t = new Date(asOfDay()), s = Date.UTC(t.getUTCFullYear(), t.getUTCMonth() - back, 1), e = back ? Date.UTC(t.getUTCFullYear(), t.getUTCMonth(), 1) : asOfDay() + DAY;"),
    ("a window that ends the day before the as-of day", LAST_DAYS, "const e = asOfDay() - back * n * DAY, s = e - n * DAY;"),
    ("a window of 31 days", LAST_DAYS, "const e = asOfDay() + DAY - back * n * DAY, s = e - (n + 1) * DAY;"),
    ("a window that reaches one day past the as-of day", LAST_DAYS, "const e = asOfDay() + 2 * DAY - back * n * DAY, s = e - n * DAY;"),
    ("a window of 29 days", LAST_DAYS, "const e = asOfDay() + DAY - back * n * DAY, s = e - (n - 1) * DAY;"),
    ("a previous window that overlaps the window by one day", LAST_DAYS, "const e = asOfDay() + DAY - back * (n - 1) * DAY, s = e - n * DAY;"),
    ("the tiles still reading the calendar month of the as-of day for the kicker", "to = `Last ${WINDOW_DAYS} Days`", "to = `${iso(asOfDay()).slice(0, 7)} to Date`"),
]


@SUITE.test("tiles_oracle_selftest_catches_seeded_defects")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    ran = 0
    for label, old, new in MUTATIONS:
        if src.count(old) != 1:
            t.check(False, f"the pattern of the seeded defect '{label}' is not in the template exactly once")
            continue
        ran += 1
        tmp = Path(ctx.dir) / f"tile_mutant_{ran}.html"
        tmp.write_text(src.replace(old, new, 1), encoding="utf-8")
        probs, _ = run_matrix(tmp, [dt.date(2026, 11, 1), dt.date(2026, 11, 12)], ["", "p=PMN|CXCO", "TEAM"], "mutant")
        t.check(bool(probs), f"seeded defect caught: {label} ({len(probs)} findings)")
    if not ran:
        raise kit.Skip("none of the seeded defects applies to this template version")


# ================================================================ Epics Delivered and Forecast Epics follow the Delivery Cycle filter
# The numbers are the whole release's in every view (Done: any Commitment Type, cumulative since the release start); the cycle changes only the target the tiles compare with.
#   both ticked: the tiles as before ("of N target scope"; Forecast Epics N with "+K since W1")
#   Cycle 1 only: "of P planned by the end of W6" and Forecast Epics P, P = the Committed epics planned by the end of W6 (the burnup's end state); no release scope
#   Cycle 2 only: the release scope tile as before; the window named ("Delivery Cycle 2: W7 to W12", "starts <date>" before it)
# This section spells the rules again on purpose; it never imports them from the page.
DT_JS = r"""(async () => {
  await document.fonts.ready; updateCore();
  const txt = n => n ? n.textContent.replace(/\s+/g, ' ').trim() : null;
  const a2 = a => ({href: a.getAttribute('href'), text: txt(a), tip: a.getAttribute('data-tip')});
  const tiles = {};
  document.querySelectorAll('#kpis .kpi').forEach(k => {
    const l = k.querySelector('.l'); if (!l) return;
    const name = (l.firstChild ? l.firstChild.textContent : '').trim();
    tiles[name] = {k: txt(k.querySelector('.k')), v: txt(k.querySelector('.v')), s: txt(k.querySelector('.s')), x: txt(k.querySelector('.x')), html: k.innerHTML,
      vLinks: [...k.querySelectorAll('.v a')].map(a2), sLinks: [...k.querySelectorAll('.s a')].map(a2), xLinks: [...k.querySelectorAll('.x a')].map(a2),
      tips: [...k.querySelectorAll('[data-tip]')].map(n => n.getAttribute('data-tip')), all: txt(k)};
  });
  return {asOf: iso(asOfDay()), release: state.release, projects: [...state.projects], teams: [...state.teams], dc: [...state.dc], tiles, errors: []};
})()"""

DT_TILES = ("Epics Delivered", "Forecast Epics")
DT_OTHERS = ("EDCT Days", "Open Bugs", "Epics by AI")
NO_TEAM = "(No Team)"


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def nn(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


class DeliveryRef:
    """The two tiles per selection, recounted from the baked epics."""

    def __init__(self, data: dict, rel: str, projects, teams, dc, asof: str):
        self.rel, self.asof = rel, _d(asof)
        self.start, self.end = (_d(x) for x in data["windows"][rel])
        self.w1, self.w6 = self.start + dt.timedelta(days=7), self.start + dt.timedelta(days=48)      # W1 start, and the end of W6 (release start + 48 days = W1 start + 41 days)
        self.has2 = self.w6 < self.end
        ids = {1, 2} if self.has2 else {1}
        shown = ids if not dc or not (set(dc) & ids) else set(dc) & ids
        self.kind = "all" if shown == ids else "c1" if 1 in shown else "c2"
        sprint_end = {x["n"]: x["end"] for x in data["sprints"]}
        teams = set(teams)
        self.sel = [e for e in data["epics"] if e["p"] in set(projects) and rel in e["fv"] and (not teams or teams & set(e.get("tm") or [NO_TEAM]))]

        def planned(e):
            ts, dd = sprint_end.get(e.get("ts")), e.get("dd")
            return max(dd, ts) if dd and ts else (dd or ts)
        self.done = [e for e in self.sel if e["s"] == "Done"]                                          # any Commitment Type, the whole release
        self.tgt = [e for e in self.sel if (e.get("c") or "Not Set") in ("Committed", "Not Set")]     # the target scope today
        self.members = [e for e in self.tgt if _d((e.get("ad") or {}).get(rel) or self.start.isoformat()) <= self.w1]
        self.N, self.added = len(self.members), len(self.tgt) - len(self.members)
        self.planned_c1 = [e for e in self.sel if e.get("c") == "Committed" and planned(e) and _d(planned(e)) <= self.w6]       # Committed, planned on or before the end of W6
        self.P = len(self.planned_c1)
        self.raw = (self.asof - self.w1).days                                                          # the as-of day counted from W1 start
        self.pre = self.asof < self.w1
        self.D = (self.end - self.w1).days
        self.w6d = (self.w1 + dt.timedelta(days=41)).isoformat()

    # ------------------------------------------------------------------ what the page must print
    def want(self) -> dict:
        n, w1, k = self.N, self.w1.isoformat(), 1 if self.kind == "c1" else 2
        cy = f"Delivery Cycle {k}"
        kick = f"Release {self.rel}" + ("" if self.kind == "all" else f" · {cy}")
        since = None if self.pre else f"{'+' if self.added >= 0 else '−'}{abs(self.added):,} {'' if self.added >= 0 else 'removed '}since W1 ({len(self.tgt):,} today)"
        scope_s = f"Target scope so far; W1 starts {w1}" if self.pre else f"Committed + Not Set on {w1}"
        if self.kind == "c1":
            over = self.raw > 41
            deliv_x = f"{cy} starts {w1}" if self.pre else f"{cy} ended {self.w6d}" if over else f"{cy}: W1 to W6"
            return {"k": kick,
                    "Epics Delivered": {"v": f"{len(self.done):,}", "s": f"of {self.P:,} planned by the end of W6" if self.P else "no epics planned by the end of W6", "x": deliv_x},
                    "Forecast Epics": {"v": f"{self.P:,}", "s": f"{'Planned' if self.P else 'No epics planned'} by the end of W6, {cy} {'ended' if over else 'ends'} {self.w6d}", "x": None}}
        win = f"{cy}: W7 to W{jround(self.D / 7)}"
        deliv_x = None if self.kind == "all" else (f"{win}, starts {(self.w1 + dt.timedelta(days=42)).isoformat()}" if self.raw < 42 else win)
        return {"k": kick,
                "Epics Delivered": {"v": f"{len(self.done):,}", "s": f"of {n:,} target scope", "x": deliv_x},
                "Forecast Epics": {"v": f"{n:,}", "s": scope_s, "x": since}}

    def tips(self) -> dict:
        """The hover texts that are written for the cycle views, and the target-scope ones that must stay as before."""
        n, w1, k = self.N, self.w1.isoformat(), 1 if self.kind == "c1" else 2
        cy = f"Delivery Cycle {k}"
        scope = (f"{nn(n, 'target epic', 'target epics')} so far in {self.rel}; W1 starts {w1}\nCommitted or Not Set." if self.pre
                 else f"{nn(n, 'target epic', 'target epics')} in {self.rel} on {w1}, the first day of W1\nCommitted or Not Set. {len(self.tgt):,} {'is' if len(self.tgt) == 1 else 'are'} in the target today.")
        done_first = f"{nn(len(self.done), 'epic', 'epics')} Done in {self.rel}, any Commitment Type"
        out = {"scope": scope, "done_first": done_first,
               "added": f"{nn(abs(self.added), 'target epic was', 'target epics were')} {'added to' if self.added >= 0 else 'removed from'} {self.rel} after W1 started\n{len(self.tgt):,} today minus {n:,} on {w1}.",
               "today": f"{nn(len(self.tgt), 'target epic', 'target epics')} in {self.rel} today (Committed or Not Set)"}
        if self.kind != "all":
            out["done"] = f"{done_first}\nWhole release, cumulative since its start; {cy} changes only the target."
        if self.kind == "c1":
            out["planned"] = f"{nn(self.P, 'Committed epic', 'Committed epics')} planned by the end of W6\n{cy} {'ended' if self.raw > 41 else 'ends'} {self.w6d}; the release scope is not part of this view."
        return out


def jround(x: float) -> int:
    import math
    return math.floor(x + .5)


def _strip_was(jql: str) -> str:
    jql = re.sub(r'\s+AND\s+NOT \(fixVersion WAS "[^"]*" ON "[^"]*"\)', "", jql)         # the "+K since W1" link: the epics that were NOT in the release on W1 (history again)
    return re.sub(r'\s+AND\s+fixVersion WAS "[^"]*" ON "[^"]*"', "", jql)       # Jira history, which the evaluator cannot judge: the date is checked apart


_parsed: dict = {}


def keys_of_link(href: str, universe: list):
    j = jql_of(href or "")
    if j is None:
        return None, None, f"not a Jira issue search: {href[:120]}"
    try:
        tree = _parsed.setdefault(j, J.parse(_strip_was(j)))
        return {x["key"] for x in universe if J.evaluate(tree, x)}, j, None
    except (J.Malformed, J.Unsupported) as exc:
        return None, j, f"cannot be evaluated: {exc}"


def check_delivery(res: dict, data: dict, universe: list, tag: str, plain: bool = False) -> tuple[list, str]:
    """The two tiles of one page state against the recount. Returns (problems, a one-line fact). plain: the Cycle 1 query is over the URL budget, so N is plain text."""
    p: list[str] = []
    if res.get("__error"):
        return [f"{tag} the page probe failed: {str(res['__error'])[:200]}"], ""
    R = DeliveryRef(data, res["release"], res["projects"], res["teams"], [int(x) for x in res["dc"]], res["asOf"])
    W, T = R.want(), R.tips()
    tl = res["tiles"]
    if any(t not in tl for t in DT_TILES + DT_OTHERS):
        return [f"{tag} a tile is missing: {sorted(tl)}"], ""
    for name in DT_TILES:
        t, w = tl[name], W[name]
        for fld, label in (("k", "kicker"), ("v", "value"), ("s", "sub line"), ("x", "fact line")):
            got, want = t[fld], (W["k"] if fld == "k" else w[fld])
            if got != want:
                p.append(f"{tag} {name}: the {label} is {got!r}, the recount gives {want!r}")

    def verify(what: str, href: str, want: set, text: str | None = None, was: bool = False):
        got, j, err = keys_of_link(href, universe)
        if err:
            p.append(f"{tag} {what}: the link {err}")
            return
        if got != want:
            p.append(f"{tag} {what}: the link query finds {len(got)} epics, the recount {len(want)} (only in query: {sorted(got - want)[:3]}, only in recount: {sorted(want - got)[:3]})")
        if text is not None and text.replace(",", "") != str(len(want)):
            p.append(f"{tag} {what}: the link prints {text}, the recount {len(want)}")
        if len(href) > 6000:
            p.append(f"{tag} {what}: the link is {len(href)} characters, over the 6,000 budget (it should be plain text)")
        if was:                                                                      # the target scope of the first day of W1: the history clause names that day
            m = re.search(r'fixVersion WAS "([^"]*)" ON "([^"]*)"', j)
            if R.pre:
                if m:
                    p.append(f"{tag} {what}: a 'was in the release' clause before W1 starts: {m.group(0)}")
            elif not m or m.group(2) != R.w1.isoformat() + " 23:59" or m.group(1) != R.rel:
                p.append(f"{tag} {what}: the history clause is {m.group(0) if m else None}, expected the release on {R.w1}")

    done_keys, tgt_keys = {e["k"] for e in R.done}, {e["k"] for e in R.tgt}
    ed, fc = tl["Epics Delivered"], tl["Forecast Epics"]
    if len(ed["vLinks"]) != 1:
        p.append(f"{tag} Epics Delivered: {len(ed['vLinks'])} links on the value")
    else:
        verify("Epics Delivered value link", ed["vLinks"][0]["href"], done_keys, ed["vLinks"][0]["text"])
    if R.kind == "c1":
        pk = {e["k"] for e in R.planned_c1}
        for name, t, links in (("Epics Delivered 'of N'", ed, ed["sLinks"]), ("Forecast Epics value", fc, fc["vLinks"])):
            if R.P == 0 or plain:
                if links:
                    p.append(f"{tag} {name}: {'N is 0' if R.P == 0 else 'the query is over the 6,000 character budget'} and it still has a link ({len(links[0]['href'])} characters)")
            elif len(links) != 1:
                p.append(f"{tag} {name}: {len(links)} links, expected 1 (N = {R.P})")
            else:
                verify(name, links[0]["href"], pk, links[0]["text"])
                if links[0]["tip"] != T["planned"]:
                    p.append(f"{tag} {name}: the hover is {links[0]['tip']!r}, expected {T['planned']!r}")
        if fc["sLinks"] or fc["xLinks"]:
            p.append(f"{tag} Forecast Epics: links where the Cycle 1 view has none ({len(fc['sLinks'])} in the sub line, {len(fc['xLinks'])} in the fact line)")
        if ed["vLinks"] and ed["vLinks"][0]["tip"] != T["done"]:
            p.append(f"{tag} Epics Delivered value hover is {ed['vLinks'][0]['tip']!r}, expected {T['done']!r}")
        if R.P == 0 and ed["s"] != "no epics planned by the end of W6":
            p.append(f"{tag} Epics Delivered with N = 0 must say so in words: {ed['s']!r}")
        for name, t in (("Epics Delivered", ed), ("Forecast Epics", fc)):                       # the release scope is not part of the Cycle 1 view
            if re.search(r"target scope|Committed \+ Not Set|since W1|today\)", t["all"]):
                p.append(f"{tag} {name}: the Cycle 1 view shows the release scope: {t['all']!r}")
    else:
        if len(ed["sLinks"]) != 1 or len(fc["vLinks"]) != 1:
            p.append(f"{tag} the target-scope links: {len(ed['sLinks'])} under Epics Delivered, {len(fc['vLinks'])} on Forecast Epics, expected 1 and 1")
        else:
            for name, a in (("Epics Delivered 'of N'", ed["sLinks"][0]), ("Forecast Epics value", fc["vLinks"][0])):
                verify(name, a["href"], tgt_keys, None, was=True)                            # without the history clause the query finds the target scope of today; N is the one of the first day of W1
                if a["text"].replace(",", "") != str(R.N):
                    p.append(f"{tag} {name}: the link prints {a['text']}, the recount of the target scope on {R.w1} is {R.N}")
                if a["tip"] != T["scope"]:
                    p.append(f"{tag} {name}: the hover is {a['tip']!r}, expected {T['scope']!r}")
        if R.pre:
            if fc["xLinks"]:
                p.append(f"{tag} Forecast Epics: a '+N since W1' line before W1 starts")
        elif len(fc["xLinks"]) != (2 if R.added > 0 else 1):
            p.append(f"{tag} Forecast Epics: {len(fc['xLinks'])} links in the fact line, expected {2 if R.added > 0 else 1} ({'the +K since W1 link and ' if R.added > 0 else ''}the 'today' link)")
        else:
            if R.added > 0:                                                          # "+K since W1" is a link to those K epics: the target of today that was not in the release on the first day of W1
                al = fc["xLinks"][0]
                verify("Forecast Epics '+K since W1' link", al["href"], tgt_keys)    # without the history clause the query finds the target scope of today
                if al["text"] != f"+{R.added:,} since W1":
                    p.append(f"{tag} Forecast Epics '+K since W1' link prints {al['text']!r}, expected {'+' + format(R.added, ',') + ' since W1'!r}")
                j = jql_of(al["href"] or "") or ""
                m = re.search(r'AND NOT \(fixVersion WAS "([^"]*)" ON "([^"]*)"\)', j)
                if not m or m.group(1) != R.rel or m.group(2) != R.w1.isoformat() + " 23:59":
                    p.append(f"{tag} Forecast Epics '+K since W1' link: the history clause is {m.group(0) if m else None}, expected NOT (fixVersion WAS {R.rel} ON {R.w1})")
                if al["tip"] != T["added"]:
                    p.append(f"{tag} Forecast Epics '+K since W1' hover is {al['tip']!r}, expected {T['added']!r}")
            tl_ = fc["xLinks"][-1]
            verify("Forecast Epics 'today' link", tl_["href"], tgt_keys, tl_["text"])
            if tl_["tip"] != T["today"]:
                p.append(f"{tag} Forecast Epics 'today' hover is {tl_['tip']!r}, expected {T['today']!r}")
            if T["added"] not in fc["tips"]:
                p.append(f"{tag} Forecast Epics 'since W1' hover is not {T['added']!r}: {fc['tips']}")
        if R.kind == "c2":
            if ed["vLinks"] and ed["vLinks"][0]["tip"] != T["done"]:
                p.append(f"{tag} Epics Delivered value hover is {ed['vLinks'][0]['tip']!r}, expected {T['done']!r}")
        elif ed["vLinks"] and not ed["vLinks"][0]["tip"].startswith(T["done_first"]):
            p.append(f"{tag} Epics Delivered value hover starts {ed['vLinks'][0]['tip'][:80]!r}, expected {T['done_first']!r}")
    # ---- the tooltip standard: number and scope first, at most 12 words in the first line
    for name, t in (("Epics Delivered", ed), ("Forecast Epics", fc)):
        for tip in t["tips"]:
            first = tip.split("\n")[0]
            if not re.match(r"[+−]?\d", first) or len(first.split()) > 12:
                p.append(f"{tag} {name}: a hover text that does not lead with the number or has a first line over 12 words: {first!r}")
    fact = f"{R.rel} {R.kind}: delivered {W['Epics Delivered']['v']} {W['Epics Delivered']['s']!r}, forecast {W['Forecast Epics']['v']} ({'P' if R.kind == 'c1' else 'N'}, tgt today {len(R.tgt)})"
    return p, fact


def dt_other_tiles(res: dict) -> str:
    """The three tiles that never follow the Delivery Cycle filter, as one comparable text (kicker, value, sub line, fact line, hrefs and hovers)."""
    return json.dumps({n: [res["tiles"][n][k] for k in ("k", "v", "s", "x", "html")] for n in DT_OTHERS if n in res["tiles"]}, sort_keys=True)


_dt_cache: dict = {}
DT_DCS = ["", "dc=1", "dc=2"]


def dt_payload(kind: str):
    if kind not in _dt_cache:
        d = MS.make(MS.il_today())
        d = LC.variant(d)
        LC.seed_pods(d)
        if kind == "short":                                       # 26.4 ends 40 days after its start: no Delivery Cycle 2
            s0 = _d(d["windows"]["26.4"][0])
            d["windows"]["26.4"] = [s0.isoformat(), (s0 + dt.timedelta(days=40)).isoformat()]
        elif kind == "zero":                                      # no epic of CXSUP has a planned date: Delivery Cycle 1 plans none of them (N = 0 on a running release)
            for e in d["epics"]:
                if e["p"] == "CXSUP":
                    e["dd"] = e["ts"] = None
        elif kind == "budget":                                    # a calendar of 260 more sprints: the Delivery Cycle 1 query lists the names ending after W6 and is over the 6,000 character budget (plain text, not a link)
            last = _d(d["sprints"][-1]["end"])
            d["sprints"] += [{"n": f"SPR.27.9.{200 + i} (01Jan30)", "rel": "27.9", "no": 200 + i, "start": (last + dt.timedelta(days=1 + 21 * i)).isoformat(), "end": (last + dt.timedelta(days=21 * (i + 1))).isoformat()} for i in range(260)]
        elif kind.startswith("asof_"):                            # the same epics read on another day: a logic vector for the day-dependent texts
            w1 = _d(d["windows"]["27.1"][0]) + dt.timedelta(days=7)
            d["generated"] = MS.il_stamp(w1 + dt.timedelta(days=DT_ASOF[kind[5:]]), 8, 30)
        _dt_cache[kind] = (d, [LC.epic_issue(e) for e in d["epics"]])
    return _dt_cache[kind]


DT_ASOF = {"pre": -3, "w3": 14, "w6end": 41, "w7first": 42, "w7": 45, "after": 90}       # days since W1 start: before W1, inside Delivery Cycle 1, its last day, the first day after it, inside Delivery Cycle 2, after the release end


def dt_plan(quick: bool) -> list[tuple[str, str]]:
    """(payload kind, page hash without the Delivery Cycle part) for every selection compared in the three views."""
    team = "t=Team%20Alpha"
    if quick:
        return [("variant", "r=27.1"), ("variant", "r=27.1&" + team), ("zero", "r=27.1&p=CXSUP"), ("variant", "r=26.4&p=CXSUP"), ("budget", "r=27.1"), ("asof_pre", "r=27.1"), ("asof_w6end", "r=27.1"), ("asof_after", "r=27.1")]
    plan = [("variant", f"r={r}" + ("&" + s if s else "")) for r in ("27.1", "26.4", "27.2") for s in ("", "p=PMN", "p=PMN|CXCO", team)]
    plan += [("variant", "r=26.4&p=CXSUP"), ("zero", "r=27.1&p=CXSUP"), ("short", "r=26.4"), ("budget", "r=27.1")]
    plan += [(f"asof_{k}", f"r=27.1{s}") for k in DT_ASOF for s in ("", "&p=PMN")]
    return plan


def run_delivery(template: Path, label: str, quick: bool = False):
    """Every selection in the three Delivery Cycle views. Returns (problems, facts). The three other tiles must be identical in the three views."""
    probs, facts, urls = [], [], {}
    for kind, sel in dt_plan(quick):
        data, universe = dt_payload(kind)
        if kind not in urls:
            urls[kind] = ctx.write(MS.render_page(data, template), "deliverytiles")
        views = {}
        for dc in DT_DCS:
            ch = ctx.chrome
            ch.goto(urls[kind] + "#" + "&".join(x for x in (sel, dc) if x))
            kit.wait_ready(ch)
            res = ch.js(DT_JS)
            err = ch.console_errors()
            tag = f"[{label} {kind} #{sel}{'&' + dc if dc else ''}]"
            probs += [f"{tag} page error: {e}" for e in err[:2]]
            if kind.startswith("asof_") and not res.get("__error") and res["asOf"] != (_d(data["windows"]["27.1"][0]) + dt.timedelta(days=7 + DT_ASOF[kind[5:]])).isoformat():
                probs.append(f"{tag} the page's as-of day is {res['asOf']}, not the one the fixture was built for")
            pr, fact = check_delivery(res, data, universe, tag, plain=kind == "budget")
            probs += pr
            facts.append(f"{kind} #{sel}{'&' + dc if dc else ''}: {fact}")
            views[dc] = res
        base = dt_other_tiles(views[""]) if "__error" not in views[""] else None
        for dc in ("dc=1", "dc=2"):
            if "__error" not in views[dc] and dt_other_tiles(views[dc]) != base:
                probs.append(f"[{label} {kind} #{sel}&{dc}] EDCT Days, Epics by AI or Open Bugs moved with the Delivery Cycle filter")
    return probs, facts


@SUITE.test("delivery_tiles_follow_the_cycle_filter_and_equal_an_independent_recount")
def _(t: T):
    """Epics Delivered and Forecast Epics in the three views (both cycles, Cycle 1 only, Cycle 2 only), for three releases (running, closed, not started), Projects, a Team, an as-of day before W1, inside
    Delivery Cycle 1, on its last day, the first day after it, inside Delivery Cycle 2 and after the release end, a release with no Cycle 2 and a selection that plans nothing by the end of W6:
    value, sub line, fact line, kicker, hover texts and every link (evaluated with jql_eval.py) against the recount. EDCT Days, Epics by AI and Open Bugs are identical in the three views."""
    probs, facts = run_delivery(ctx.template, "fixture")
    for x in probs[:25]:
        t.failures.append(x)
    t.passed += 0 if probs else 1
    t.check(len(facts) == len(dt_plan(False)) * len(DT_DCS), f"every selection was compared in the three views: {len(facts)}")
    t.check({"all", "c1", "c2"} <= {m.group(1) for m in (re.search(r" (all|c1|c2): delivered", f) for f in facts) if m}, "the three views were all seen")
    for f in facts[:6]:
        t.note(f)


@SUITE.test("delivery_tiles_fixture_is_not_blind")
def _(t: T):
    """The matrix must hold the cases the rules are about: N = 0 in the Cycle 1 view, a target scope that grew since W1, Done above and below the planned count, a window not started, one that is over,
    a release with no Cycle 2, and the thousands separator."""
    seen = {k: 0 for k in ("Cycle 1 with N = 0", "Cycle 1 with N > 0", "scope grew since W1", "Done below the planned count", "Done above the planned count", "Cycle 2 not started", "Cycle 2 started",
                           "Cycle 1 over", "before W1", "no Cycle 2 (dc ignored)", "Done over 1,000 or planned over 1,000 (separator)")}
    for kind, sel in dt_plan(False):
        data, _u = dt_payload(kind)
        q = dict(urllib.parse.parse_qsl(sel, keep_blank_values=True))
        projects = q["p"].split("|") if q.get("p") else list(data["projects"])
        teams = [urllib.parse.unquote(x) for x in q["t"].split("|")] if q.get("t") else []
        asof = data["generated"][:10]
        for dc in ((), (1,), (2,)):
            R = DeliveryRef(data, q["r"], projects, teams, dc, asof)
            if R.kind == "c1":
                seen["Cycle 1 with N = 0"] += R.P == 0
                seen["Cycle 1 with N > 0"] += R.P > 0
                seen["Done below the planned count"] += len(R.done) < R.P
                seen["Done above the planned count"] += len(R.done) > R.P
                seen["Cycle 1 over"] += R.raw > 41
            if R.kind == "c2":
                seen["Cycle 2 not started"] += R.raw < 42
                seen["Cycle 2 started"] += R.raw >= 42
            seen["scope grew since W1"] += R.kind == "all" and R.added > 0
            seen["before W1"] += R.pre
            seen["no Cycle 2 (dc ignored)"] += (not R.has2) and bool(dc)
            seen["Done over 1,000 or planned over 1,000 (separator)"] += len(R.done) >= 1000 or R.P >= 1000
    for k, v in seen.items():
        if k.startswith("Done over 1,000"):
            continue                                                                  # the real payload has such numbers; the fixture is small (the separator is covered by `nn` and the real-payload check)
        t.check(v > 0, f"the matrix has {k} ({v})")
    t.note("; ".join(f"{k}: {v}" for k, v in seen.items()))


DT_MUTATIONS = [
    ("the tiles ignore the Delivery Cycle filter", 'DM = TB.win && !dc.all ? dcDomain(rel, dc) : null,', "DM = null,"),
    ("Cycle 1: N counts every Committed epic of the release (planned or not)", "nP = W6.within.length, h = W6.hrefs.within", "nP = W6.list.length, h = W6.hrefs.within"),
    ("Cycle 1: N counts the Done epics planned by the end of W6", "nP = W6.within.length, h = W6.hrefs.within", "nP = W6.done.length, h = W6.hrefs.within"),
    ("Cycle 1: Done narrowed to the epics planned by the end of W6", '{k: kk, c: "d", v: tlink(tDone, doneH, doneTip), l: "Epics Delivered", s: nP ?', '{k: kk, c: "d", v: tlink(W6.done.length, doneH, doneTip), l: "Epics Delivered", s: nP ?'),
    ("Cycle 1: the link opens every Committed epic, not the ones planned by the end of W6", "h = W6.hrefs.within && W6.hrefs.within.length <= CY_URL_MAX ? W6.hrefs.within : null", "h = W6.hrefs.all && W6.hrefs.all.length <= CY_URL_MAX ? W6.hrefs.all : null"),
    ("Cycle 1: a link over the URL budget still printed as a link", "h = W6.hrefs.within && W6.hrefs.within.length <= CY_URL_MAX ? W6.hrefs.within : null", "h = W6.hrefs.within"),
    ("Cycle 1: the link dropped although it is within the budget", "h = W6.hrefs.within && W6.hrefs.within.length <= CY_URL_MAX ? W6.hrefs.within : null", "h = W6.hrefs.within && W6.hrefs.within.length <= 10 ? W6.hrefs.within : null"),
    ("Cycle 1: the release scope shown in Forecast Epics", '{k: kk, c: "d", v: nP ? tlink(nP, h, planTip) : "0", l: "Forecast Epics", s: `${nP ?', '{k: kk, c: "d", v: nP ? tlink(nP, h, planTip) : "0", l: "Forecast Epics", s: `Target scope ${TB.N} · ${nP ?'),
    ("Cycle 1: the release scope shown under Epics Delivered", 's: nP ? `of ${tlink(nP, h, planTip)} planned by the end of W6` : "no epics planned by the end of W6",', 's: `of ${tlink(TB.N, TB.href, TB.tip)} target scope`,'),
    ("Cycle 1: no word for N = 0", '"no epics planned by the end of W6"', '""'),
    ("Cycle 2 shows the Cycle 1 numbers", 'const c1 = DM.kind === "c1",', 'const c1 = DM.kind !== "c1",'),
    ("the cycle shown by colour only (no kicker text)", "kk = `${kick} · ${cy}`,", "kk = kick,"),
    ("both cycles ticked: the tiles carry a cycle cue", '{k: kick, c: "d", v: tlink(tDone, doneH, `${nn(tDone, "epic", "epics")} Done in ${rel}, any Commitment Type${paceLine}`)', '{k: `${kick} · both`, c: "d", v: tlink(tDone, doneH, `${nn(tDone, "epic", "epics")} Done in ${rel}, any Commitment Type${paceLine}`)'),
    ("Cycle 2: the window not named", "x: raw < DM.s ? `${win}, starts ${a}` : win}", 'x: ""}'),
    ("Cycle 2: no 'starts <date>' before W7", "x: raw < DM.s ? `${win}, starts ${a}` : win}", "x: win}"),
    ("a hover with a first line over 12 words", '`${nn(tDone, "epic", "epics")} Done in ${rel}, any Commitment Type\\nWhole release,', '`${nn(tDone, "epic", "epics")} Done in ${rel}, any Commitment Type, whole release, cumulative since its start, every Delivery Cycle\\nWhole release,'),
    ("EDCT Days and Epics by AI moving with the filter (kicker)", "to = `Last ${WINDOW_DAYS} Days`", 'to = `Last ${WINDOW_DAYS} Days${dcState().all ? "" : " " + dcWord(dcState())}`'),
    ("Open Bugs moving with the filter", 'l: "Open Bugs", s: `${AX_WORDS[state.ax]}', 'l: "Open Bugs", s: `${dcState().all ? "" : dcWord(dcState()) + ": "}${AX_WORDS[state.ax]}'),
]


@SUITE.test("delivery_tiles_oracle_selftest_catches_seeded_defects")
def _(t: T):
    """Seeded defects in a copy of the template, each required to fail the same checks: the tile ignores the filter, N from the wrong population, Done narrowed to the cycle, a link that does not match N,
    a link over the URL budget, the release scope in the Cycle 1 view, no cue of the cycle, no word for N = 0, a hover over 12 words, and EDCT Days / Epics by AI / Open Bugs moving with the filter."""
    src = ctx.template.read_text(encoding="utf-8")
    ran = 0
    for label, old, new in DT_MUTATIONS:
        if src.count(old) != 1:
            t.check(False, f"the pattern of the seeded defect '{label}' is not in the template exactly once")
            continue
        ran += 1
        tmp = Path(ctx.dir) / f"delivery_mutant_{ran}.html"
        tmp.write_text(src.replace(old, new, 1), encoding="utf-8")
        probs, _ = run_delivery(tmp, "mutant", quick=True)
        t.check(bool(probs), f"seeded defect caught: {label} ({len(probs)} findings)")
    if not ran:
        raise kit.Skip("none of the seeded defects applies to this template version")



if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
