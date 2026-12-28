#!/usr/bin/env python3
"""Security: open Aikido issue groups over time by severity (the section "Open Critical and High Security Issues", between Quality and Dependencies).

The page reads DATA.security, a snapshot built outside this repository from the Aikido Power BI model (README "Security"). Each point is a day with a list of [cm, hm, mm, lm, n]: n issue
groups open whose worst open severity is Critical in the products of bit mask cm, High in hm, Medium in mm, Low in lm (disjoint masks). For a selection S a group's worst severity is the first
level whose mask meets S. The Severity tick boxes pick the levels drawn (Critical and High by default). An older snapshot ([am, cm, n], Critical and High only) must still be read.

The fixture is fictitious (product names, masks and counts are made up). The oracle recounts every point in Python from the same masks, so the page is compared with an independent count. Asserted: the
four counts per period for Week, Month and Quarter, the Projects filter (a product shared by two projects, a project with no Aikido product), the Severity tick boxes, their URL parameter (old links
included) and the last box that cannot be unticked, the like-for-like baseline and target, the coverage start (a product's first Critical or High group, not a Medium finding of a shared library),
the "partial" and pre-coverage states, the By Product table and its distinct footer, the click on a column (its groups recounted from the group history, with the new, closed and
changed-severity groups since the previous column, its link parameter and keyboard use), an older snapshot, the section hidden without data and the "not loaded" note, the flag over the chart that counts a group in each product (several products) or each repository (one product), with its recount, By Product, Fix first's Repos column and URL parameter, and seeded defects (worst
severity read from the whole group instead of the selection; a column listing the point before) that this check must catch.

    python3 security_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import datetime as dt
import math
import random
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse Security (Aikido issue groups)")
MIN_N, CUT = 5, 0.2
LEVELS = "chml"
NAMES = {"c": "Critical", "h": "High", "m": "Medium", "l": "Low"}
PRODUCTS = ["Product Alpha", "Product Bravo", "Product Charlie", "Product Delta"]
PROJECTS = {"PMN": [0], "CXCO": [1], "CXSUP": [2], "CXWFM": [2], "CXINT": [3], "INT": [3]}       # WFM has no Aikido product; Charlie is shared by two projects
A, B, C, D = 1, 2, 4, 8
# group kinds (critMask, highMask, mediumMask, lowMask): disjoint. Kinds with Delta at Critical or High appear only from DELTA_FROM days before the sync; a Medium shared-library kind touches
# every product, Delta included, from the start: it must not date Delta's coverage.
KINDS = [(A, 0, 0, 0), (0, A, 0, 0), (0, 0, A, 0), (0, 0, 0, A), (B, 0, 0, 0), (0, B, 0, 0), (0, 0, B, 0), (C, 0, 0, 0), (0, C, 0, 0), (0, 0, 0, C),
         (A, 0, C, 0), (0, B, 0, C), (0, A | B, 0, 0), (0, 0, A | B | C | D, 0), (D, 0, 0, 0), (0, D, 0, 0), (0, 0, D, 0), (D, 0, C, 0)]
DELTA_FROM = 40


def utc_mon(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def month_end(d: dt.date) -> dt.date:
    return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


def snapshot(now: dt.date, old: bool = False) -> dict:
    """Points every Sunday and every month end over about 30 weeks, and the last sync, which is `now`: the page's as-of day (see asof()). A sync on the as-of day is always inside the
    running week, month and quarter, so the shape of the fixture does not depend on the weekday or the date (a sync the day before fell in the previous week on a Monday, and in the previous
    month or quarter on the first). The baseline is the month end three months back.
    old=True writes the older format ([am, cm, n], Critical and High only) from the same draw."""
    rnd = random.Random(7)
    sync = now
    days, d = set(), sync - dt.timedelta(weeks=30)
    while d <= sync:
        if d.weekday() == 6 or d == month_end(d):
            days.add(d)
        d += dt.timedelta(days=1)
    days.add(sync)
    base = month_end(sync.replace(day=1) - dt.timedelta(days=80))
    days.add(base)
    pts = []
    for d in sorted(days):
        h = []
        for k in KINDS:
            if (k[0] | k[1] | k[2]) & D and k != (0, 0, A | B | C | D, 0) and (sync - d).days > DELTA_FROM:
                continue
            n = rnd.randint(0, 9)
            if n:
                h.append([*k, n])
        if old:
            h = [[cm | hm, cm, n] for cm, hm, mm, lm, n in h if cm | hm]
        pts.append({"d": d.isoformat(), "h": h})
    snap = {"source": "Synthetic Aikido model", "unit": "issue groups", "syncedAt": sync.isoformat() + " 06:00:00", "pulledAt": sync.isoformat() + " 07:00:00",
            "products": PRODUCTS, "projects": PROJECTS, "unconfirmed": ["CXCO"], "unmapped": ["WFM"], "baseline": base.isoformat(), "targetCut": CUT, "points": pts}
    if not old:
        snap["fmt"], snap["levels"] = 2, ["Critical", "High", "Medium", "Low"]
        # every group's history (ghist): each kind has a pool of ids; at a point the first n ids of the kind are open, so the history recounts every point. Every third id has a known exploit,
        # every seventh is actively exploited. groups: the open ones at the last point, [id, title, critMask, highMask, mediumMask, lowMask, exploitMask, activeMask]
        # Product Alpha's four single-level kinds share one pool in severity order (the first ids Critical, the next High, then Medium, then Low), so a group can change severity
        # between points, into or out of the ticked levels, as real groups do.
        ev: dict[int, list] = {}
        chain = [(A, 0, 0, 0), (0, A, 0, 0), (0, 0, A, 0), (0, 0, 0, A)]
        for k, pt in enumerate(pts):
            n_of = {tuple(r[:4]): r[4] for r in pt["h"]}
            want: dict[int, tuple] = {}
            r0 = 0
            for kind in chain:
                for r in range(n_of.get(kind, 0)):
                    want[900 + r0 + r] = kind
                r0 += n_of.get(kind, 0)
            for j, kind in enumerate(KINDS):
                if kind not in chain:
                    for r in range(n_of.get(kind, 0)):
                        want[1000 + 100 * j + r] = kind
            for gid in set(ev) | set(want):
                kind = want.get(gid)
                u = kind and kind[0] | kind[1] | kind[2] | kind[3]
                st = [*kind, u if gid % 3 == 0 or gid % 7 == 0 else 0, u if gid % 7 == 0 else 0] if kind else None
                es = ev.setdefault(gid, [])
                last = es[-1][1:] if es and len(es[-1]) > 1 else None
                if st != last and (es or st):
                    es.append([k, *st] if st else [k])
        snap["ghist"] = [[g, f"pkg-{g}", es] for g, es in sorted(ev.items()) if es]
        snap["groups"] = [[g, t, *es[-1][1:]] for g, t, es in snap["ghist"] if len(es[-1]) > 1]
        snap["teams"] = [[[101, "Alpha One"]], [[201, "Bravo"], [202, "Bravo"], [203, "Bravo Two"]], [], [[401, "Delta"]]]
        snap["links"] = {"feed": "https://app.aikido.dev/queue?issue_type_filter=open_source", "team": "https://app.aikido.dev/queue?issue_type_filter=open_source&team_id_filter=",
                         "group": "https://app.aikido.dev/issues/{id}/detail"}
    return snap


def asof(data) -> dt.date:
    """The day the page calls today: the as-of day of the data (generated, 2 days back), in Israel time, never the clock. Every running period of the trend (week, month, quarter) starts from it."""
    return dt.date.fromisoformat(data["generated"][:10])


def page(mutate=None, template=None, security=True, old=False):
    data = MS.make(MS.il_today())
    data["build"] = {"sha": "abc1234", "dirty": False, "at": "2026-01-01T00:00+02:00"}
    if security is True:
        data["security"] = snapshot(asof(data), old=old)      # dated from the page's as-of day, not the clock: the page's periods() starts at asOfDay(), 2 days before the clock, so a fixture or recount dated from the clock disagreed with the page by a week on a Monday
    elif security is None:
        data["security"] = None
    if mutate:
        mutate(data)
    url = ctx.write(kit.wrap(MS.render_page(data, template or ctx.template)), "security")
    return url, data


# ---------------------------------------------------------------- the oracle
def sel_mask(projects) -> int:
    S = 0
    for p in projects:
        for i in PROJECTS.get(p, []):
            S |= 1 << i
    return S


def rows4(pt):
    """The point's rows as [cm, hm, mm, lm, n], whatever the format."""
    return [r if len(r) == 5 else [r[1], r[0] & ~r[1], 0, 0, r[2]] for r in pt["h"]]


def level(pt, S) -> dict:
    o = dict.fromkeys(LEVELS, 0)
    for *ms, n in rows4(pt):
        for k, m in zip(LEVELS, ms):
            if m & S:
                o[k] += n
                break
    return o


def first_seen(snap, rule="ch"):
    """A product's coverage starts at its first Critical or High group (rule "any": any severity, which the page must NOT use)."""
    out = []
    for i in range(len(snap["products"])):
        hit = (lambda r: (r[0] | r[1]) & (1 << i)) if rule == "ch" else (lambda r: (r[0] | r[1] | r[2] | r[3]) & (1 << i))
        p = next((p for p in snap["points"] if any(hit(r) for r in rows4(p))), None)
        out.append(p["d"] if p else None)
    return out


def periods(now: dt.date, gran: str):
    if gran == "week":
        mon = utc_mon(now)
        return [(mon - dt.timedelta(weeks=i), mon - dt.timedelta(weeks=i) + dt.timedelta(days=7)) for i in range(11, -1, -1)]
    step = 1 if gran == "month" else 3
    m0 = now.month if gran == "month" else (now.month - 1) // 3 * 3 + 1
    out = []
    for i in range(3, -1, -1):
        y, m = now.year, m0 - step * i
        while m < 1:
            y, m = y - 1, m + 12
        ny, nm = (y, m + step) if m + step <= 12 else (y + 1, m + step - 12)
        out.append((dt.date(y, m, 1), dt.date(ny, nm, 1)))
    return out


def expected(data, projects=None, gran="week"):
    """[state, critical, high, medium, low, point day] per period."""
    snap, now = data["security"], asof(data)      # the same day as the page and snapshot()
    S = sel_mask(projects if projects is not None else data["projects"])
    bits = [i for i in range(len(snap["products"])) if S & (1 << i)]
    fs, pts, out = first_seen(snap), snap["points"], []
    for s, e in periods(now, gran):
        inside = [p for p in pts if s <= dt.date.fromisoformat(p["d"]) < e]
        if not inside:
            out.append(["pre" if e <= dt.date.fromisoformat(pts[0]["d"]) else "gap", None, None, None, None, None])
            continue
        p = inside[-1]
        tracked = [i for i in bits if fs[i] and fs[i] <= p["d"]]
        if not tracked:
            out.append(["pre", None, None, None, None, p["d"]])
            continue
        lv = level(p, S)
        out.append(["partial" if len(tracked) < len(bits) else "ok", lv["c"], lv["h"], lv["m"], lv["l"], p["d"]])
    return out


def compare(data, projects, levels="ch"):
    snap = data["security"]
    S, fs = sel_mask(projects), first_seen(snap)
    bp = next(p for p in snap["points"] if p["d"] == snap["baseline"])
    last = snap["points"][-1]
    Bm = sum(1 << i for i in range(len(snap["products"])) if S & (1 << i) and fs[i] and fs[i] <= snap["baseline"])
    if not Bm:
        return None
    pick = lambda lv: sum(lv[k] for k in levels)
    base, now = pick(level(bp, Bm)), pick(level(last, Bm))
    pct = math.floor((now - base) / base * 100 + 0.5) if base >= MIN_N else None
    chg = (f"{'+' if pct >= 0 else ''}{pct}%" if pct is not None else f"{'+' if now - base >= 0 else ''}{now - base}")
    return {"base": base, "now": now, "target": math.floor(base * (1 - CUT)), "same": Bm == S, "chg": chg}


READ = """(() => ({
  rows: (SECU && document.getElementById('secu') && !document.getElementById('secu').hidden && secSel().S) ? secSeries(secSel().S).map(r => [r.st, r.lv ? r.lv.c : null, r.lv ? r.lv.h : null, r.lv ? r.lv.m : null, r.lv ? r.lv.l : null, r.d]) : null,
  head: document.getElementById('sec-head') ? document.getElementById('sec-head').textContent.replace(/\\s+/g, ' ').trim() : null,
  title: document.getElementById('h-sec') ? document.getElementById('h-sec').textContent : null,
  empty: document.querySelector('#sec-chart .empty') ? document.querySelector('#sec-chart .empty').textContent.trim() : null,
  hidden: document.getElementById('secu') ? document.getElementById('secu').hidden : null,
  strip: !!document.querySelector('#seclist a[data-jump="h-sec"]'),
  prodHead: [...document.querySelectorAll('#sec-prod thead th')].map(c => c.textContent.trim()).filter(x => x && x !== 'Share'),
  prod: [...document.querySelectorAll('#sec-prod tbody tr')].map(tr => [...tr.children].filter(c => !c.classList.contains('secbarc')).map(c => (c.firstChild ? c.firstChild.textContent : '').trim())),
  vsTitle: (() => { const h = [...document.querySelectorAll('#sec-prod thead th')].pop(); return h ? h.getAttribute('title') : null; })(),
  notSeen: [...document.querySelectorAll('#sec-prod tbody td span[aria-label]')].map(x => x.getAttribute('aria-label')),
  foot: [...document.querySelectorAll('#sec-prod tfoot tr > *')].filter(c => !c.classList.contains('secbarc')).map(c => c.textContent.trim()),
  partial: [...document.querySelectorAll('#sec-chart svg text')].filter(x => x.textContent === 'partial').length,
  target: [...document.querySelectorAll('#sec-chart svg text')].map(x => x.textContent).filter(x => x.startsWith('Target')),
  side: [...document.querySelectorAll('#sec-chart svg text[font-weight="600"]')].map(x => x.textContent).filter(x => /^(Critical|High|Medium|Low)$/.test(x)),
  sev: [...document.querySelectorAll('#f-sev input')].filter(i => i.checked).map(i => i.value),
  shown: [...document.querySelectorAll('#f-sev label')].filter(l => !l.hidden).map(l => l.querySelector('input').value),
  hash: location.hash,
  dataHead: [...document.querySelectorAll('#sec-data thead th')].map(c => c.textContent.trim()),
  table: [...document.querySelectorAll('#sec-data tbody tr')].map(tr => [...tr.children].map(c => c.textContent.trim())),
}))()"""


def load(url, set_state="", hash_="#r=27.1&g=week"):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900, mobile=False)
    ch.goto(url + hash_)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.4)
    if set_state:
        ch.js(f"(() => {{ {set_state} }})()")
        time.sleep(0.3)
    r = ch.js(READ)
    r["errors"] = ch.console_errors()
    return r


def pick_projects(ps):
    return "state.projects = new Set(" + str(list(ps)).replace("'", '"') + "); update();"


def click(k):
    return f"document.querySelector('#f-sev input[value=\"{k}\"]').click();"


def ticks(levels):
    return f"state.secSev = new Set({list(levels)!r}); update();".replace("'", '"')


@SUITE.test("columns_match_the_recount_for_week_month_and_quarter")
def _(t: T):
    url, data = page()
    for gran in ("week", "month", "quarter"):
        r = load(url, f"state.gran = '{gran}'; update();")
        want = expected(data, gran=gran)
        t.check(r["rows"] == want, f"{gran}: page {r['rows']} != recount {want}")
        t.check(not r["errors"], f"{gran}: console errors {r['errors'][:2]}")
        t.check(len(r["table"]) == len(want), f"{gran}: the data table has {len(r['table'])} rows for {len(want)} periods")


@SUITE.test("projects_filter_a_shared_product_and_a_project_without_one")
def _(t: T):
    url, data = page()
    for ps in (["PMN"], ["CXSUP"], ["CXSUP", "CXWFM"], ["CXINT", "INT"], ["PMN", "CXSUP"], ["CXCO", "CXSUP"]):
        r = load(url, pick_projects(ps))
        want = expected(data, ps)
        t.check(r["rows"] == want, f"{ps}: page {r['rows']} != recount {want}")
    r = load(url, pick_projects(["WFM"]))
    t.check(r["empty"] and "no Aikido product" in r["empty"], f"WFM alone: {r['empty']!r}")
    t.check(r["rows"] is None and not r["prod"], "WFM alone still draws columns or a product table")


@SUITE.test("severity_ticks_change_what_is_drawn_and_keep_their_url_parameter")
def _(t: T):
    url, data = page()
    last = data["security"]["points"][-1]
    lv = level(last, sel_mask(data["projects"]))
    r = load(url)
    t.check(r["sev"] == ["c", "h"] and r["shown"] == list(LEVELS), f"default ticks {r['sev']}, boxes shown {r['shown']}")
    t.check(r["head"].startswith(f"{lv['c'] + lv['h']} open · {lv['c']} Critical · as of {last['d']}"), f"default headline {r['head']!r}")
    t.check(r["title"] == "Open Critical and High Security Issues" and r["side"] == ["Critical", "High"], f"title {r['title']!r}, side labels {r['side']}")
    t.check("sv=" not in r["hash"], f"the default ticks are written in the URL: {r['hash']!r}")
    r = load(url, click("h"))
    t.check(r["sev"] == ["c"] and r["head"].startswith(f"{lv['c']} Critical · as of {last['d']}"), f"High unticked: {r['sev']} {r['head']!r}")
    t.check("sv=c" in r["hash"] and r["title"] == "Open Critical Security Issues", f"hash {r['hash']!r}, title {r['title']!r}")
    t.check(r["rows"] == expected(data), "unticking a level changed the counts underneath (ticks only pick what is drawn)")
    r = load(url, click("h") + click("c"))
    t.check(r["sev"] == ["c"], f"the last ticked box could be unticked: {r['sev']}")
    r = load(url, click("m"))
    n = lv["c"] + lv["h"] + lv["m"]
    t.check(r["head"].startswith(f"{n} open (Critical, High, Medium) · {lv['c']} Critical"), f"Medium ticked: {r['head']!r}")
    t.check("sv=chm" in r["hash"] and r["side"] == ["Critical", "High", "Medium"], f"hash {r['hash']!r}, side labels {r['side']}")
    t.check(r["dataHead"][1:-1] == ["Critical", "High", "Medium", "Open"], f"data table columns {r['dataHead']}")
    r = load(url, "", "#r=27.1&g=week&sv=h")
    t.check(r["sev"] == ["h"] and r["head"].startswith(f"{lv['h']} High · as of"), f"old link sv=h: {r['sev']} {r['head']!r}")
    r = load(url, "", "#r=27.1&g=week&sv=ml")
    t.check(r["sev"] == ["m", "l"] and r["head"].startswith(f"{lv['m'] + lv['l']} open (Medium, Low) · as of"), f"sv=ml: {r['sev']} {r['head']!r}")
    t.check(r["title"] == "Open Medium and Low Security Issues", f"title {r['title']!r}")
    r = load(url, ticks(LEVELS))
    t.check(r["title"] == "Open Security Issues, All Severities", f"all four: {r['title']!r}")


@SUITE.test("worst_severity_is_taken_inside_the_selection")
def _(t: T):
    url, data = page()
    last = data["security"]["points"][-1]
    for ps in (["CXSUP"], ["CXCO", "CXSUP"], ["PMN", "CXSUP"]):
        lv = level(last, sel_mask(ps))
        r = load(url, pick_projects(ps) + ticks("m"))
        t.check(r["head"].startswith(f"{lv['m']} Medium · as of"), f"{ps} Medium only: {r['head']!r}, want {lv['m']}")
        r = load(url, pick_projects(ps) + ticks("l"))
        t.check(r["head"].startswith(f"{lv['l']} Low · as of"), f"{ps} Low only: {r['head']!r}, want {lv['l']}")


@SUITE.test("baseline_and_target_are_like_for_like")
def _(t: T):
    url, data = page()
    bm = dt.date.fromisoformat(data["security"]["baseline"]).strftime("%B")
    cm = compare(data, data["projects"])
    r = load(url)
    t.check(not cm["same"], "fixture: Delta should not be scanned at the baseline")
    t.check(f"{cm['chg']} vs {bm}, target {cm['target']} (for the products scanned in {bm})" in r["head"], f"all projects: {r['head']!r}, want {cm}")
    t.check(not r["target"], f"the target line is drawn for a selection that was not scanned whole at the baseline: {r['target']}")
    for ps, lv in ((["PMN", "CXSUP"], "ch"), (["PMN", "CXSUP"], "chml"), (["PMN"], "c"), (["CXCO", "CXSUP"], "m")):
        cm = compare(data, ps, lv)
        r = load(url, pick_projects(ps) + ticks(lv))
        t.check(cm["same"] and f"{cm['chg']} vs {bm} · target {cm['target']}" in r["head"], f"{ps} {lv}: {r['head']!r}, want {cm}")
        t.check(r["target"] == [f"Target ≤{cm['target']}"], f"{ps} {lv}: target line {r['target']}")
    r = load(url, pick_projects(["CXINT"]))
    t.check(f"not scanned in {bm}" in r["head"], f"CXINT (scanned after the baseline): {r['head']!r}")


@SUITE.test("coverage_starts_at_the_first_critical_or_high_group")
def _(t: T):
    url, data = page()
    snap = data["security"]
    t.check(first_seen(snap, "any")[3] < first_seen(snap)[3], "fixture: the shared Medium finding should date Delta earlier than its first Critical or High group")
    r = load(url)
    want = expected(data)
    n_partial = sum(1 for x in want if x[0] == "partial")
    t.check(n_partial > 0, "fixture: no partial week in view")
    t.check(r["partial"] == n_partial, f"{r['partial']} 'partial' labels for {n_partial} partial weeks")
    r = load(url, pick_projects(["CXINT"]) + ticks(LEVELS))
    t.check(r["rows"] == expected(data, ["CXINT"]) and any(x[0] == "pre" for x in r["rows"]), f"CXINT alone, all severities: {r['rows']}")
    t.check(any(row[1] == "–" for row in r["table"]), "the data table shows no dash before coverage")


@SUITE.test("by_product_table_and_its_distinct_footer")
def _(t: T):
    url, data = page()
    last = data["security"]["points"][-1]
    label = lambda i: PRODUCTS[i] + (" (mapping unconfirmed)" if i == 1 else "")
    for lvls in ("ch", "chml", "m"):
        r = load(url, ticks(lvls))
        heads = ["Product"] + [NAMES[k] for k in lvls] + (["Open"] if len(lvls) > 1 else [])
        t.check(r["prodHead"][:len(heads)] == heads, f"{lvls}: columns {r['prodHead']} want {heads}")
        rows = {row[0]: row for row in r["prod"]}
        for i in range(len(PRODUCTS)):
            lv = level(last, 1 << i)
            want = [str(lv[k]) for k in lvls] + ([str(sum(lv[k] for k in lvls))] if len(lvls) > 1 else [])
            t.check(rows.get(label(i), [None])[1:1 + len(want)] == want, f"{lvls} {label(i)}: {rows.get(label(i))} want {want}")
        wfm = rows.get("IEX WFM") or rows.get("WFM")                                     # the page names the WFM project "IEX WFM"
        t.check(wfm is not None and wfm[1] == "–" and r["prod"][-1] == wfm, f"{lvls}: WFM (no Aikido product) row, listed last: {wfm}")
        lv = level(last, sel_mask(data["projects"]))
        want = ["All selected, counted once"] + [str(lv[k]) for k in lvls] + ([str(sum(lv[k] for k in lvls))] if len(lvls) > 1 else [])
        t.check(r["foot"][:len(want)] == want, f"{lvls}: footer {r['foot']} want {want}")
        first = [int(row[1]) for row in r["prod"] if row[1] != "–"]
        t.check(first == sorted(first, reverse=True), f"{lvls}: not sorted by the first ticked level: {first}")
        # the recent change: against the latest point at least 28 days before the last one, per product only when it was scanned then
        d0 = dt.date.fromisoformat(last["d"])
        rp = next(p for p in reversed(data["security"]["points"]) if dt.date.fromisoformat(p["d"]) <= d0 - dt.timedelta(days=28))
        rd = dt.date.fromisoformat(rp["d"])
        fs = first_seen(data["security"])
        pk = lambda lv: sum(lv[k] for k in lvls)
        sg = lambda d: f"+{d}" if d > 0 else (f"\u2212{-d}" if d < 0 else "0")
        t.check(r["prodHead"][-1] == f"vs {rd.day} {rd.strftime('%b')}", f"{lvls}: change header {r['prodHead'][-1]!r}, want vs {rd.day} {rd.strftime('%b')}")
        t.check(r["vsTitle"] == f"Change since {rp['d']}, {(d0 - rd).days} days before the last sync", f"{lvls}: header tooltip {r['vsTitle']!r}")
        unseen = 0
        for i in range(len(PRODUCTS)):
            seen = fs[i] is not None and fs[i] <= rp["d"]
            unseen += not seen
            want = sg(pk(level(last, 1 << i)) - pk(level(rp, 1 << i))) if seen else "\u2014"
            got = rows.get(label(i), [None])[-1]
            t.check(got == want, f"{lvls} {label(i)}: change {got!r} want {want!r}")
        t.check(r["notSeen"] == [f"Not scanned on {rp['d']}"] * unseen, f"{lvls}: not-scanned labels {r['notSeen']}")
        t.check(wfm[-1] == "–", f"{lvls}: WFM change {wfm[-1]!r}")
        S = sel_mask(data["projects"])
        allseen = all(fs[i] is not None and fs[i] <= rp["d"] for i in range(len(PRODUCTS)) if S & (1 << i))
        wantf = sg(pk(level(last, S)) - pk(level(rp, S))) if allseen else "–"
        t.check(r["foot"][-1] == wantf, f"{lvls}: footer change {r['foot'][-1]!r} want {wantf!r}")


MORE = """(() => ({
  hidden: document.getElementById('sec-more').hidden,
  fixIn: document.getElementById('sec-fixcol').parentNode.id,
  shrHidden: document.getElementById('sec-shrcol').hidden,
  fix: [...document.querySelectorAll('#sec-fix tbody tr')].map(tr => { const c = [...tr.children]; return [c[0].firstChild.textContent.trim(), c[0].querySelector('.secproj') ? c[0].querySelector('.secproj').textContent.trim() : null, ...c.slice(1).map(x => x.textContent.trim())]; }),
  fixHref: [...document.querySelectorAll('#sec-fix tbody th a')].map(a => a.href),
  fixSub: document.getElementById('sec-fix-sub').textContent.replace(/\\s+/g, ' ').trim(),
  fixEmpty: document.querySelector('#sec-fix .empty') ? document.querySelector('#sec-fix .empty').textContent.trim() : null,
  shr: [...document.querySelectorAll('#sec-shr tbody tr')].map(tr => [...tr.children].filter(c => !c.classList.contains('secbarc')).map(c => c.textContent.trim())),
  shrFoot: [...document.querySelectorAll('#sec-shr tfoot tr > *')].filter(c => !c.classList.contains('secbarc')).map(c => c.textContent.trim()),
  shrSub: document.getElementById('sec-shr-sub').textContent.replace(/\\s+/g, ' ').trim(),
  prodOpen: [...document.querySelectorAll('#sec-prod tbody tr:not(.muted)')].map(tr => { const c = [...tr.children].filter(x => !x.classList.contains('secbarc')); return +c[c.length - 2].textContent; }),
  teams: [...document.querySelectorAll('#sec-prod tbody tr')].map(tr => { const th = tr.querySelector('th'), t = th.querySelector('.secteam'); return [th.firstChild.textContent.trim(), t ? t.tagName : null, t ? (t.querySelector('summary') ? t.querySelector('summary').textContent.trim() : '') : null, t ? [...t.querySelectorAll('a')].map(a => [a.textContent.trim(), a.href, a.target]) : [], t ? t.textContent.trim() : null]; }),
  feed: [...document.querySelectorAll('#sec-sub a')].map(a => [a.textContent.trim(), a.href]),
  lines: [...document.querySelectorAll('#sec-prod tbody th')].map(th => [th.querySelector('.secnm'), th.querySelector('.secmeta')].map(el => { if (!el) return 0; const tops = new Set(), w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) { const d = n.parentElement.closest('details'); if (d && !d.open && !n.parentElement.closest('summary')) continue;      // the folded team list is not on screen
      const r = document.createRange(); r.selectNodeContents(n); [...r.getClientRects()].filter(x => x.width > 0).forEach(x => tops.add(Math.round(x.top))); }
    return tops.size; })),
}))()"""
EXPLOIT = {0: "–", 1: "Public exploit", 2: "Actively exploited"}
prodname = lambda k: {"WFM": "IEX WFM"}.get(k, k)          # what the page shows for a project key


def rank(groups, projects, levels):
    """Fix first's order for any group list: [(w, -ex, -products, title, id, project keys, ex, product bits)]."""
    S, tick, out = sel_mask(projects), ["chml".index(k) for k in levels], []
    for gid, title, *m in groups:
        w = next((j for j in range(4) if m[j] & S), None)
        if w is None or w not in tick:
            continue
        ins = 0
        for j in tick:
            ins |= m[j]
        ins &= S
        ex = 2 if m[5] & ins else 1 if m[4] & ins else 0
        ps = [i for i in range(len(PRODUCTS)) if ins & (1 << i)]
        keys = sorted({p for p in projects if any(i in PROJECTS.get(p, []) for i in ps)}, key=list(PROJECTS).index)
        out.append((w, -ex, -len(ps), title, gid, keys, ex, ps))
    return sorted(out, key=lambda r: r[:5])


def groups_at(snap, k):
    out = []
    for gid, title, es in snap["ghist"]:
        cur = None
        for e in es:
            if e[0] <= k:
                cur = e
        if cur and len(cur) > 1:
            out.append([gid, title, *cur[1:]])
    return out


PT = """(() => { const el = document.getElementById('sec-pt'); return {
  hidden: el.hidden, inMain: el.parentNode.id === 'sec-main', focus: document.activeElement ? document.activeElement.id : null, hash: location.hash,
  head: el.querySelector('h3') ? el.querySelector('h3').textContent.trim() : null, sub: el.querySelector('.sub') ? el.querySelector('.sub').textContent.replace(/\\s+/g, ' ').trim() : null,
  rows: [...el.querySelectorAll('tbody tr')].map(tr => { const c = [...tr.children]; return [c[0].firstChild.textContent.trim(), !!c[0].querySelector('.secnew'), c[0].querySelector('.secproj') ? c[0].querySelector('.secproj').textContent.trim() : null, ...c.slice(1).map(x => x.textContent.trim())]; }),
  all: el.querySelector('[data-secpt="all"]') ? el.querySelector('[data-secpt="all"]').textContent.trim() : null,
  gone: [...el.querySelectorAll('details.secgone li')].map(li => li.textContent.replace(/\\s+/g, ' ').trim()),
  goneSum: el.querySelector('details.secgone summary') ? el.querySelector('details.secgone summary').textContent.trim() : null,
  pressed: [...document.querySelectorAll('#sec-chart g.secpick')].filter(g => g.getAttribute('aria-pressed') === 'true').map(g => g.dataset.d),
}; })()"""


def oracle_more(data, projects, levels="ch"):
    """The Fix first rows (title, projects, severity, products, exploit) with the counts of its sentence, and the shared buckets (products in, groups, product counts), recounted."""
    snap = data["security"]
    S = sel_mask(projects)
    last = snap["points"][-1]
    tick = ["chml".index(k) for k in levels]
    ranked = rank(snap["groups"], projects, levels)
    fix = [[title, keys, NAMES["chml"[w]], str(len(ps)), EXPLOIT[ex], gid] for w, _x, _p, title, gid, keys, ex, ps in ranked[:10]]
    counts = (len(ranked), sum(1 for r in ranked if r[6]), sum(1 for r in ranked if r[6] == 2))
    nb = bin(S).count("1")
    top = min(nb, 5)
    buckets = {c: [0, 0] for c in range(1, top + 1)}
    for *ms, n in rows4(last):
        w = next((j for j in range(4) if ms[j] & S), None)
        if w is None or w not in tick:
            continue
        k = 0
        for j in tick:
            k |= ms[j]
        c = max(1, bin(k & S).count("1"))
        buckets[min(c, top)][0] += n
        buckets[min(c, top)][1] += c * n
    return fix, counts, buckets


@SUITE.test("fix_first_and_shared_groups_match_the_recount")
def _(t: T):
    url, data = page()
    t.check(sum(len([g for g in data["security"]["groups"] if tuple(g[2:6]) == tuple(r[:4])]) == r[4] for r in data["security"]["points"][-1]["h"]) == len(data["security"]["points"][-1]["h"]), "fixture: the groups do not recount the last point")
    for ps, lv in ((data["projects"], "ch"), (["PMN", "CXCO", "CXSUP"], "ch"), (data["projects"], "chml"), (["CXCO", "CXSUP"], "m"), (["CXSUP"], "ch"), (["CXINT"], "chml")):
        r = load(url, pick_projects(ps) + ticks(lv))
        m = ctx.chrome.js(MORE)
        fix, (n, nex, nact), buckets = oracle_more(data, ps, lv)
        single = bin(sel_mask(ps)).count("1") < 2
        t.check(m["hidden"] is single and m["fixIn"] == ("sec-prodcol" if single else "sec-more"), f"{ps} {lv}: one product {single}: second row hidden {m['hidden']}, Fix first in {m['fixIn']} (one product: under By Product)")
        want = [[title, None if single else ", ".join(prodname(k) for k in keys), sev, *([] if single else [np]), ex] for title, keys, sev, np, ex, _g in fix]      # one product: every row would list the same projects, so the line is left out
        t.check(m["fix"] == want, f"{ps} {lv}: Fix first rows\n  page {m['fix']}\n  want {want}")
        t.check(m["fixHref"] == [f"https://app.aikido.dev/issues/{g}/detail" for *_x, g in fix], f"{ps} {lv}: group links {m['fixHref'][:2]}")
        head = f"{f'All {n}' if len(fix) == n else f'Top {len(fix)} of {n}'} open groups by severity, then known exploit"
        t.check(m["fixSub"].startswith(head), f"{ps} {lv}: Fix first sentence {m['fixSub']!r} want start {head!r}")
        tail = (f"{nex} of {n} has a known exploit ({'actively' if nact else 'not actively'} exploited)." if nex == 1 else f"{nex} of {n} have a known exploit ({nact} actively exploited).") if nex else f"None of the {n} has a known exploit."
        t.check(tail in m["fixSub"], f"{ps} {lv}: Fix first sentence {m['fixSub']!r} lacks {tail!r}")
        t.check(m["shrHidden"] is single, f"{ps} {lv}: shared column hidden {m['shrHidden']}, one product {single}")
        if single:
            continue
        want = [[str(c), str(g), str(o)] for c, (g, o) in buckets.items()]
        t.check([[row[0].split()[0].replace("All", "").replace("+", "") or row[0].split()[1], row[1], row[2]] for row in m["shr"]] == want, f"{ps} {lv}: shared rows {m['shr']} want {want}")
        groups, occ = sum(g for g, _ in buckets.values()), sum(o for _, o in buckets.values())
        t.check(m["shrFoot"] == ["All selected, distinct", str(groups), str(occ)], f"{ps} {lv}: shared footer {m['shrFoot']}")
        t.check(sum(m["prodOpen"]) == occ, f"{ps} {lv}: product counts {occ} != the sum of By Product {sum(m['prodOpen'])}")
        sg = sum(g for c, (g, _) in buckets.items() if c > 1)
        t.check(m["shrSub"].startswith(f"{sg} of {groups} groups (") if sg else m["shrSub"].startswith("No group is in 2+ products"), f"{ps} {lv}: shared sentence {m['shrSub']!r}")


@SUITE.test("a_click_on_a_column_lists_its_groups_and_what_changed")
def _(t: T):
    url, data = page()
    snap = data["security"]
    t.check(all(sorted(map(tuple, (g[2:6] for g in groups_at(snap, k)))) == sorted(tuple(r[:4]) for r in pt["h"] for _ in range(r[4])) for k, pt in enumerate(snap["points"])), "fixture: the history does not recount every point")
    day = lambda d: dt.date.fromisoformat(d).strftime("%-d %b %Y").replace("Sep ", "Sept ")      # en-GB, as the page writes it
    sevs = lambda ws, word: (lambda n: n[0] if len(n) == 1 else ", ".join(n[:-1]) + " or " + n[-1])([NAMES["chml"[w]] for w in sorted(set(ws))])
    for ps, lv, gran in ((data["projects"], "ch", "month"), (["CXSUP"], "ch", "week"), (["PMN", "CXCO"], "chml", "month"), (["CXCO", "CXSUP"], "m", "quarter"), (["PMN", "CXSUP", "CXINT"], "c", "week")):
        r = load(url, pick_projects(ps) + ticks(lv), f"#r=27.1&g={gran}")
        drawn = [row[5] for row in r["rows"] if row[1] is not None]
        cols = ctx.chrome.js("[...document.querySelectorAll('#sec-chart g.secpick')].map(g => g.dataset.d)")
        t.check(cols == drawn, f"{ps} {lv} {gran}: the clickable columns {cols} are not the drawn ones {drawn}")
        single = bin(sel_mask(ps)).count("1") < 2
        for ci in range(max(0, len(cols) - 3), len(cols)):
            d, k = cols[ci], [p["d"] for p in snap["points"]].index(cols[ci])
            ctx.chrome.js(f"document.querySelector('#sec-chart g.secpick[data-d=\"{d}\"]').dispatchEvent(new MouseEvent('click', {{bubbles: true}}))"); time.sleep(0.3)
            focus = ctx.chrome.js("document.activeElement ? document.activeElement.id : null")
            if ctx.chrome.js("!!document.querySelector('#sec-pt [data-secpt=\"all\"][aria-expanded=\"false\"]')"):
                ctx.chrome.js("document.querySelector('#sec-pt [data-secpt=\"all\"]').click()"); time.sleep(0.2)
            m = ctx.chrome.js(PT)
            now = rank(groups_at(snap, k), ps, lv)
            new, gone, mv = set(), [], ""
            if ci:
                kp = [p["d"] for p in snap["points"]].index(cols[ci - 1])
                Gp, G = groups_at(snap, kp), groups_at(snap, k)
                before = rank(Gp, ps, lv)
                S = sel_mask(ps)
                anyin = lambda gs: {g[0]: next(j for j in range(4) if g[2 + j] & S) for g in gs if (g[2] | g[3] | g[4] | g[5]) & S}
                wasAny, isAny, was, is_ = anyin(Gp), anyin(G), {x[4] for x in before}, {x[4] for x in now}
                new = {x[4] for x in now if x[4] not in wasAny}
                gone = [x for x in before if x[4] not in isAny]
                down = [isAny[x[4]] for x in before if x[4] not in is_ and x[4] in isAny]
                up = [wasAny[x[4]] for x in now if x[4] not in was and x[4] in wasAny]
                mv = ", ".join(([f"{len(down)} now {sevs(down, '')}"] if down else []) + ([f"{len(up)} {'was' if len(up) == 1 else 'were'} {sevs(up, '')}"] if up else []))
            want = [[title, gid in new, None if single else ", ".join(prodname(x) for x in keys), NAMES["chml"[w]], *([] if single else [str(len(pbits))]), EXPLOIT[ex]] for w, _x, _p, title, gid, keys, ex, pbits in now]
            t.check(not m["hidden"] and m["pressed"] == [d] and focus == "h-secpt", f"{ps} {d}: panel hidden {m['hidden']}, pressed {m['pressed']}, focus {focus}")
            t.check(m["inMain"] is single, f"{ps} {d}: one product {single}, the list under the chart {m['inMain']}")
            t.check(m["head"] == f"Open on {day(d)}" + (" (Last Sync)" if k == len(snap["points"]) - 1 else ""), f"{ps} {d}: heading {m['head']!r}")
            t.check(m["rows"] == want, f"{ps} {lv} {d}: listed groups\n  page {m['rows'][:4]}..({len(m['rows'])})\n  want {want[:4]}..({len(want)})")
            parts = f" ({', '.join(str(sum(1 for x in now if x[0] == 'chml'.index(c))) + ' ' + NAMES[c] for c in lv)})" if len(lv) > 1 else f" {NAMES[lv]}"
            sub = f"{len(now)} open{parts}." + (f" Since {day(cols[ci - 1])}: {len(new)} new, {len(gone)} closed{'; ' + mv if mv else ''}." if ci else "")
            t.check(m["sub"] == sub, f"{ps} {lv} {d}: sentence\n  page {m['sub']!r}\n  want {sub!r}")
            t.check(m["gone"] == [f"{x[3]} · {NAMES['chml'[x[0]]]}" for x in gone] and (m["goneSum"] == (f"Closed since {day(cols[ci - 1])} ({len(gone)})" if gone else None)), f"{ps} {d}: closed list {m['gone'][:3]} {m['goneSum']}")
            t.check(f"sp={d}" in m["hash"], f"{ps} {d}: the link keeps the column: {m['hash']}")
        ctx.chrome.js(f"document.querySelector('#sec-chart g.secpick[data-d=\"{cols[-1]}\"]').dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}))"); time.sleep(0.3)
        m = ctx.chrome.js(PT)
        t.check(m["hidden"] and "sp=" not in m["hash"] and m["pressed"] == [], f"{ps}: Enter on the selected column closes the list: hidden {m['hidden']}, {m['hash']}")
    # Back to latest, a link that opens a column, a column the view no longer draws, and an older snapshot without history
    r = load(url, "", f"#r=27.1&g=month&sp={snap['points'][-1]['d']}")
    m = ctx.chrome.js(PT)
    t.check(not m["hidden"] and m["pressed"] == [snap["points"][-1]["d"]], f"a link with sp opens that column's list: hidden {m['hidden']} pressed {m['pressed']}")
    ctx.chrome.js("document.querySelector('#sec-pt [data-secpt=\"close\"]').click()"); time.sleep(0.3)
    m = ctx.chrome.js(PT)
    t.check(m["hidden"] and "sp=" not in m["hash"] and ctx.chrome.js("document.activeElement.classList.contains('secpick')"), f"Back to latest closes the list and returns focus to the column: {m['hash']}")
    r = load(url, "", "#r=27.1&g=month&sp=1999-01-31")
    t.check(ctx.chrome.js(PT)["hidden"] and "sp=" not in r["hash"], f"a date with no column opens nothing and leaves the link: {r['hash']}")
    url2, _d = page(old=True)
    r = load(url2, "", "#r=27.1&g=month")
    t.check(ctx.chrome.js("document.querySelectorAll('#sec-chart g.secpick').length") == 0, "an older snapshot without group history must not offer clickable columns")
    t.check(not r["errors"], f"console errors {r['errors'][:2]}")


@SUITE.test("aikido_links_come_from_the_snapshot_and_only_to_aikido")
def _(t: T):
    url, data = page()
    load(url)
    m = ctx.chrome.js(MORE)
    team = "https://app.aikido.dev/queue?issue_type_filter=open_source&team_id_filter="
    got = {row[0].replace(" (mapping unconfirmed)", ""): row[1:] for row in m["teams"]}
    t.check(got.get("Product Alpha", [None])[0] == "SPAN" and got["Product Alpha"][2] == [["Alpha One", team + "101", "_blank"]], f"one team, inline: {got.get('Product Alpha')}")
    b = got.get("Product Bravo", [None, None, []])
    t.check(b[0] == "DETAILS" and b[1] == "3 Aikido teams" and [x[:2] for x in b[2]] == [["Bravo", team + "201"], ["Bravo (2)", team + "202"], ["Bravo Two", team + "203"]], f"three teams, folded, a repeated name numbered: {b}")
    t.check(got.get("Product Charlie", [None])[0] == "SPAN" and got["Product Charlie"][3] == "no Aikido team", f"a product with no team: {got.get('Product Charlie')}")
    t.check(m["lines"] and all(x == [1, 1] for x in m["lines"]), f"each By Product row: the name on one line, projects and Aikido teams on one more: {list(zip([r[-1] for r in m['teams']], m['lines']))}")
    t.check(m["feed"] == [["Open in Aikido", "https://app.aikido.dev/queue?issue_type_filter=open_source"]], f"feed link {m['feed']}")
    def evil(d):
        d["security"]["links"] = {"feed": "https://aikido.dev.evil.example/q?", "team": "javascript:alert(1)//", "group": "https://evil.example/aikido.dev/"}
    url, _ = page(mutate=evil)
    load(url)
    m = ctx.chrome.js(MORE)
    t.check(not m["feed"] and not m["fixHref"] and all(row[1] is None for row in m["teams"]) and m["fix"], f"a link to another host is used: feed {m['feed']}, groups {m['fixHref'][:1]}, teams {m['teams'][:1]}")
    def nogroups(d):
        d["security"].pop("groups"); d["security"].pop("teams"); d["security"].pop("links")
    url, _ = page(mutate=nogroups)
    r = load(url)
    m = ctx.chrome.js(MORE)
    t.check(m["fixEmpty"] == "Issue group details were not in this build." and r["rows"] and not r["errors"], f"a snapshot without groups: {m['fixEmpty']!r} {r['errors'][:1]}")


@SUITE.test("a_product_view_shows_only_its_own_product")
def _(t: T):
    def products(d):
        d["security"]["projects"] = {**d["security"]["projects"], "PRD1": [3]}           # PRD1 is Product Delta; PRD2 has no Aikido product
        d["productList"], d["products"] = ["PRD1", "PRD2"], MS.product_sample(d)
        for pay in d["products"].values():
            pay.pop("security", None)                                                    # the build writes it once, at the top; a product payload never carries its own
    url, data = page(mutate=products)
    ch = ctx.chrome
    ch.viewport(1400, 900, mobile=False)
    ch.goto(url + "#prod=PRD1&g=week")
    assert kit.wait_ready(ch), "the PRD1 view did not draw"
    time.sleep(0.4)
    r, m = ch.js(READ), ch.js(MORE)
    last = data["security"]["points"][-1]
    lv = level(last, D)
    t.check(r["hidden"] is False and r["head"].startswith(f"{lv['c'] + lv['h']} open"), f"PRD1 headline {r['head']!r}, want {lv['c'] + lv['h']} open (Delta only)")
    t.check([row[0] for row in r["prod"]] == ["Product Delta"], f"PRD1 By Product rows {[row[0] for row in r['prod']]}")
    fix, _c, _b = oracle_more(data, ["CXINT"])                                           # CXINT is Product Delta alone in the fixture: the same groups as PRD1
    t.check(m["fix"] == [[title, None, sev, ex] for title, _k, sev, _n, ex, _g in fix], f"PRD1 Fix first (no Products column, no project line)\n  page {m['fix']}\n  want {[[f[0], None, f[2], f[4]] for f in fix]}")
    t.check(ch.js("document.getElementById('sec-sub').textContent").startswith("Aikido issue groups: open-source vulnerabilities and licenses. This product only."), "the product view still says it follows Projects")
    ch.goto(url + "#prod=PRD2&g=week")
    assert kit.wait_ready(ch), "the PRD2 view did not draw"
    time.sleep(0.4)
    r = ch.js(READ)
    t.check(r["empty"] == "PRD2 has no Aikido product, so there is no security data." and not ch.console_errors(), f"PRD2: {r['empty']!r}")


@SUITE.test("an_older_snapshot_with_critical_and_high_only_still_reads")
def _(t: T):
    url, data = page(old=True)
    r = load(url)
    want = [[st, c, h, (0 if c is not None else None), (0 if c is not None else None), d] for st, c, h, *_rest, d in expected(data)]
    t.check(r["rows"] == want, f"old snapshot: page {r['rows']} != recount {want}")
    t.check(r["shown"] == ["c", "h"], f"Medium and Low boxes shown for a snapshot without them: {r['shown']}")
    r = load(url, "", "#r=27.1&g=week&sv=m")
    t.check(r["title"] == "Open Critical and High Security Issues" and not r["errors"], f"sv=m on an old snapshot: {r['title']!r} {r['errors'][:1]}")


@SUITE.test("hidden_without_data_and_a_note_when_it_failed_to_load")
def _(t: T):
    url, _ = page(security=False)
    r = load(url)
    t.check(r["hidden"] is True and not r["strip"], f"no security key: hidden {r['hidden']}, strip entry {r['strip']}")
    t.check(not r["errors"], f"console errors {r['errors'][:2]}")
    url, _ = page(security=None)
    r = load(url)
    t.check(r["hidden"] is False and r["empty"] == "Security data was not loaded in this build.", f"null security: {r['hidden']} {r['empty']!r}")


@SUITE.test("a_seeded_whole_group_severity_is_caught")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    marker = "if (cm & S) o.c += n; else if (hm & S) o.h += n;"
    if marker not in src:
        raise kit.Skip("this template counts severity differently")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(marker, "if (cm && (cm | hm | mm | lm) & S) o.c += n; else if (hm && (hm | mm | lm) & S) o.h += n;"))
    url, data = page(template=Path(f.name))
    Path(f.name).unlink()
    r = load(url, pick_projects(["CXSUP"]))
    t.check(r["rows"] != expected(data, ["CXSUP"]), "the seeded page reads the worst severity from the whole group and still passes: the check is blind")


@SUITE.test("a_seeded_column_list_off_by_one_point_is_caught")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    marker = "const G = secGroupsAt(at(r.d)), now"
    if marker not in src:
        raise kit.Skip("this template lists a column's groups differently")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(src.replace(marker, "const G = secGroupsAt(Math.max(0, at(r.d) - 1)), now"))
    url, data = page(template=Path(f.name))
    Path(f.name).unlink()
    snap = data["security"]
    load(url, "", "#r=27.1&g=month")
    d = ctx.chrome.js("[...document.querySelectorAll('#sec-chart g.secpick')].map(g => g.dataset.d)")[-2]
    ctx.chrome.js(f"document.querySelector('#sec-chart g.secpick[data-d=\"{d}\"]').dispatchEvent(new MouseEvent('click', {{bubbles: true}}))"); time.sleep(0.3)
    if ctx.chrome.js("!!document.querySelector('#sec-pt [data-secpt=\"all\"][aria-expanded=\"false\"]')"):
        ctx.chrome.js("document.querySelector('#sec-pt [data-secpt=\"all\"]').click()"); time.sleep(0.2)
    shown = [row[0] for row in ctx.chrome.js(PT)["rows"]]
    want = [x[3] for x in rank(groups_at(snap, [p["d"] for p in snap["points"]].index(d)), data["projects"], "ch")]
    t.check(shown != want, "the seeded page lists the groups of the point before and still matches: the check is blind")


# ---------------------------------------------------------------- per repository
def add_repos(d):
    """Repository counts for every point (r: [[s, m, n]], a repository in Alpha and Bravo at once included) and each open group's repositories (grepos), drawn at random."""
    rnd, snap = random.Random(11), d["security"]
    masks = [A, B, C, D, A | B, C]
    for p in snap["points"]:
        p["r"] = [[sv, m, rnd.randint(1, 30)] for sv in (1, 2, 3, 4) for m in masks[:4 + sv % 3] if rnd.random() < .7]
    snap["grepos"] = {str(g[0]): [[sv, m, rnd.randint(1, 9)] for sv in (1, 2, 3) for m in masks if rnd.random() < .3] for g in snap["groups"]}


def level_r(pt, S):
    o = dict.fromkeys(LEVELS, 0)
    for sv, m, n in pt["r"]:
        if m & S:
            o[LEVELS[sv - 1]] += n
    return o


FLAG = """(() => ({
  shown: !document.getElementById('g-spread').hidden, grouped: document.getElementById('f-spread').checked,
  label: document.getElementById('l-spread').textContent.trim(), role: document.getElementById('f-spread').getAttribute('role'),
  note: document.getElementById('n-spread').textContent.trim(), desc: document.getElementById('d-spread').textContent,
  sub: document.getElementById('sec-sub').textContent,
  fixHead: [...document.querySelectorAll('#sec-fix thead th')].map(c => c.textContent.trim()),
  fix: [...document.querySelectorAll('#sec-fix tbody tr')].map(tr => [tr.querySelector('th a, th').firstChild.textContent.trim(), tr.lastElementChild.textContent.trim()]),
  sameRow: (() => { const a = document.getElementById('g-sev').getBoundingClientRect(), b = document.getElementById('g-spread').getBoundingClientRect(); return b.left > a.right && b.top < a.bottom; })(),
}))()"""
OFF = "document.getElementById('f-spread').click();"


@SUITE.test("group_by_repository_switch")
def _(t: T):
    url, data = page()                                       # no repository counts: the switch is hidden
    for ps in (["CXSUP"], data["projects"]):
        r = load(url, pick_projects(ps))
        t.check(not ctx.chrome.js(FLAG)["shown"], f"{ps} without repository counts: the switch is shown")
    url, data = page(mutate=add_repos)
    snap, last = data["security"], data["security"]["points"][-1]
    def series(ps, fn, gran="week"):
        out = []
        for x in expected(data, ps, gran):
            if x[1] is None:
                out.append(x); continue
            lv = fn(next(p for p in snap["points"] if p["d"] == x[5]), sel_mask(ps))
            out.append([x[0], lv["c"], lv["h"], lv["m"], lv["l"], x[5]])
        return out
    r = load(url)
    m = ctx.chrome.js(FLAG)
    S = sel_mask(data["projects"])
    lg, lr = level(last, S), level_r(last, S)
    t.check(m["shown"] and m["grouped"] and m["label"] == "Group by Repository" and m["role"] == "switch" and m["sameRow"], f"default: {m}")
    t.check(m["note"] == f"Off: {lr['c'] + lr['h']}, counted in each repository", f"the note under the switch: {m['note']!r}")
    t.check(m["desc"].startswith("On: an issue group open in several repositories counts once") and r["rows"] == expected(data) and m["fixHead"][-1] == "Repos", f"description {m['desc']!r}, Fix first {m['fixHead']}")
    t.check(not r["errors"], f"console errors {r['errors'][:2]}")
    # off: once in every selected repository, with one product or several
    for ps in (data["projects"], ["PMN", "CXCO"], ["PMN"], ["CXSUP", "CXWFM"], ["CXINT"]):
        for gran in ("week", "month"):
            r = load(url, pick_projects(ps) + f"state.gran = '{gran}'; " + OFF)
            t.check(r["rows"] == series(ps, level_r, gran), f"{ps} {gran} off: page {r['rows']} != recount {series(ps, level_r, gran)}")
        l1 = level(last, sel_mask(ps))
        m = ctx.chrome.js(FLAG)
        t.check(not m["grouped"] and m["note"] == f"On: {l1['c'] + l1['h']}, each issue once", f"{ps}: note {m['note']!r}")
    r = load(url, OFF)
    m = ctx.chrome.js(FLAG)
    t.check(not m["grouped"] and "sc=r" in r["hash"] and m["sub"].startswith("Aikido issue groups: open-source vulnerabilities and licenses.") and m["sameRow"], f"off: {r['hash']!r} {m['sub'][:60]!r}")
    t.check(r["head"].startswith(f"{lr['c'] + lr['h']} open per repository · {lr['c']} Critical · as of {last['d']}") and "target" not in r["head"] and not r["target"], f"headline {r['head']!r}, target {r['target']}")
    t.check(r["foot"][:3] == ["All selected", str(lr["c"]), str(lr["h"])], f"By Product footer {r['foot']}")
    ranked = rank(snap["groups"], data["projects"], "ch")[:10]
    wantfix = [[title, str(sum(n for sv, mm, n in snap["grepos"][str(gid)] if mm & S and sv in (1, 2)))] for _w, _x, _p, title, gid, *_r in ranked]
    t.check(m["fixHead"][-1] == "Repos" and m["fix"] == wantfix, f"Fix first Repos\n  page {m['fix']}\n  want {wantfix}")
    r = load(url, hash_="#r=27.1&g=week&sc=r")
    t.check(not ctx.chrome.js(FLAG)["grouped"] and r["rows"] == series(data["projects"], level_r), "a link with sc=r opens with the switch off")
    r = load(url, hash_="#r=27.1&g=week&sc=r&sp=" + last["d"])
    pt = ctx.chrome.js(PT)
    ng = len(rank(groups_at(snap, len(snap["points"]) - 1), data["projects"], "ch"))
    t.check(not pt["hidden"] and pt["sub"].startswith(f"{ng} open (") and f"; counted once per repository: {lr['c'] + lr['h']}." in pt["sub"], f"a column's groups with the switch off: {pt['sub']!r}, {ng} groups")
    r = load(url, OFF + OFF)
    t.check(ctx.chrome.js(FLAG)["grouped"] and "sc=" not in r["hash"] and r["rows"] == expected(data), "on again: back to the default")


@SUITE.test("license_groups_are_tagged")
def _(t: T):
    picked = {}
    def mutate(d):
        ranked = rank(d["security"]["groups"], d["projects"], "ch")
        picked["id"], picked["t"] = ranked[1][4], ranked[1][3]
        d["security"]["lic"] = [picked["id"]]
    url, data = page(mutate=mutate)
    r = load(url)
    rows = ctx.chrome.js("[...document.querySelectorAll('#sec-fix tbody tr th')].map(th => [th.querySelector('a, span') ? th.firstElementChild.textContent.trim() : '', th.querySelectorAll('.sectag').length, (th.querySelector('.sectag') || {}).textContent || ''])")
    tagged = [x for x in rows if x[1]]
    t.check(len(tagged) == 1 and tagged[0][0] == picked["t"] and tagged[0][2] == "License", f"one License tag, on {picked['t']!r}: {rows[:4]}")
    t.check(not r["errors"], f"console errors {r['errors'][:2]}")
    url, data = page()
    load(url)
    t.check(ctx.chrome.js("document.querySelectorAll('#sec .sectag, #sec-fix .sectag').length") == 0, "no tag without lic")


@SUITE.test("each_segment_carries_its_own_value")
def _(t: T):
    url, data = page()
    for lv in ("ch", "chml"):
        r = load(url, ticks(lv) + "state.gran = 'month'; update();")
        segs = ctx.chrome.js("""[...document.querySelectorAll('#sec-chart svg g, #sec-chart svg')].length && [...document.querySelectorAll('#sec-chart .chartscroll svg > g.cl, #sec-chart .chartscroll svg > g:not(.cl)')].map(g => [...g.querySelectorAll('text[font-size="10"]')].map(x => +x.textContent))""")
        want = [[row[1 + LEVELS.index(k)] for k in lv if row[1 + LEVELS.index(k)]] for row in expected(data, gran="month") if row[1] is not None]
        got = [x for x in segs if x]
        t.check(len(got) == len(want) and all(set(g) <= set(w) for g, w in zip(got, want)) and any(len(g) >= 2 for g in got), f"{lv}: segment values {got} not within the column values {want}")
        t.check(any(set(w[1:]) & set(g) for g, w in zip(got, want)), f"{lv}: no level above Critical carries its value: {got}")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
