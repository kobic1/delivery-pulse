#!/usr/bin/env python3
"""Delivery Cycles links are QUERIES (the owner's rule): for every release x project set x Delivery Cycle selection (Cycle 1, Cycle 2, both combined) x node x kind, the epics the query finds equal the epics the page counts.

The page builds each link with cyQ(kind, node, cycle). This suite asks the page for the query of every number it prints (Planned, Done, Overdue, Stale, Due next 7 days, Flagged,
Carry-over in the Flagged caption, the page-level weekly table (Before W1 and W1 to W12), the "after release end" number folded into the Planned caption, the No Pod Label rows, the epics of every pod, in-progress, and the epics
with the status In Progress of the pods over the level), EVALUATES that query in Python (jql_eval.py over the baked epics, with the sprint-name rules of the real Jira) and compares the SET of keys with the list the page's model holds. A seeded mutant
must be caught. The payload is the fictitious one, plus a variant that reaches the branches the stock payload leaves empty (carry-over, planned after the release end, a Target Sprint the calendar does not
know, and a set of seeded pods: exactly 3 and exactly 4 epics In Progress, Validation NOT counted by the wip tile (3 In Progress + 1 Validation, 3 + 2, 4 Validation only are not over the level; 4 + 2 is over with 4), only Done, only outside the cycle, a label shared by two projects, case variants, two labels on
one epic, an in-progress epic with no pod label, labels that look like issue keys).

The Pods tiles are also recounted by an independent Python oracle (pod_oracle) from the baked epics in every view, and compared with the printed tile values and the opened lists. The same oracle recounts the page-level
Planned and Done by Week table (the weeks, the Before W1 row, the Result wording, the sum against the Planned tile), the pod and team rows opened to their epics, and that the removed detail views are gone.

    python3 link_cycles.py --live                       # about 60 s
    LINK_CYCLES_FULL=1 python3 link_cycles.py --live    # every release and project set
"""
from __future__ import annotations

import collections
import copy
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jql_eval as J                                                                # noqa: E402
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
import pod_oracle as PO                                                             # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse Cycles links (queries)")

# The model the page holds, and the query of each number, for every node of the hierarchy. Kinds are the ones cyQ knows.
MODEL_JS = r"""(() => {
  const M = CYM; if (!M || M.none) return null;
  const K = l => l.map(e => e.k).sort(), dec = u => u ? decodeURIComponent(u.split("jql=")[1]) : null;
  const out = [], last = M.cycles[M.cycles.length - 1], c = M.c;
  const scopes = [{tag: "top", g: null}].concat(M.groups.map(n => ({tag: n.level + (n.virtual ? "-nopod" : ""), g: n})));
  for (const sc of scopes) {
    const g = sc.g, inG = e => !g || e.gs.includes(g.id), planned = M.planned().filter(inG), carry = M.carry().filter(inG);
    const s = cyStats(planned, carry);
    const add = (kind, list, arg) => { const u = cyQ(kind, g, c, arg); out.push({tag: sc.tag, kind: arg ? kind + ":w" + arg[2] : kind, jql: dec(u), len: u ? u.length : 0, exp: K(list)}); };
    add("planned", s.planned); add("done", s.done); add("notDone", s.planned.filter(e => !cyDone(e))); add("over", s.over); add("stale", s.staleIn); add("next", s.next); add("nextNs", s.nextNs);
    add("flag", s.flag); add("flagCarry", s.flagCarry); add("undated", s.un); add("undatedFlight", s.unFlight);
    add("nsSoon", (g ? g.epics : M.epics).filter(cyPodNs)); add("flightIn", (g ? g.epics : M.epics).filter(cyPodFlight));      // the Pods population: planned in the selected cycles
    if (g && g.level === "team") add("noPodFlight", g.epics.filter(e => cyPodFlight(e) && !e.pl.length));
    add("scope", g ? g.epics : M.epics);
    if (!g) {
      const first = c.ids.includes("1"), W = dcWeeks(state.release), lo = first ? 1 : 7, hi = c.ids.includes("2") ? W : Math.min(6, W);      // the weekly table of the page: Before W1 (cycle 1) and the shown weeks
      const spans = [...(first ? [[c.start, cyAdd(c.start, 6), "pre"]] : []), ...cyWeekList().filter(w => w.n >= lo && w.n <= hi).map(w => [w.ws, w.we, w.n])];
      for (const [ws, we, w] of spans) {
        const list = planned.filter(e => e.due >= ws && e.due <= we);
        add("week", list, [ws, we, w]); add("weekDone", list.filter(cyDone), [ws, we, w]); add("weekOpen", list.filter(e => !cyDone(e)), [ws, we, w]); add("weekUndated", list.filter(e => e.und), [ws, we, w]);
      }
      if (M.dcAll) { const u = cyQ("after", null, last); out.push({tag: "top", kind: "after", jql: dec(u), len: u ? u.length : 0, exp: K(M.after)}); }      // with one cycle shown the page offers no such number
      if (cyLabelOk()) {
        add("podNoneFlight", M.epics.filter(e => cyPodFlight(e) && !e.pl.length)); add("nsSoonRfd", M.epics.filter(e => cyPodNs(e) && e.s === "Ready for Dev"));
        const fig = cyPodFig(M.epics, M.planned()), addp = (kind, list, arg) => { const u = cyQ(kind, null, c, arg); out.push({tag: "top", kind, jql: dec(u), len: u ? u.length : 0, exp: K(list)}); };
        addp("podWip", fig.wipEpics, fig.wip);
        fig.pods.forEach(p => { addp("podEpics", p.epics, p); addp("podWipIn", p.inProg, p); });
      }
    }
  }
  return {asOf: CY.asOf, cycle: c.id, out};
})()"""

# Every Cycles link the DOM holds: the printed number must equal what its query finds (links that are queries on the dates, the Target Sprint, the pod labels or the keys of epics with bugs).
DOM_JS = r"""(() => {
  document.querySelectorAll('details').forEach(d => { d.open = true; });
  const ex = document.querySelector('[data-cyact="expall"]'); if (ex) ex.click();
  const sec = document.querySelector('section[aria-labelledby="h-cycles"]'); if (!sec) return [];
  const grab = root => [...root.querySelectorAll('a[href]')].map(a => ({href: a.getAttribute('href'), text: (a.textContent || '').trim(), tip: (a.getAttribute('data-tip') || '').slice(0, 300)}));
  const out = grab(sec);
  if (!document.getElementById('cy-pods').hidden) document.querySelectorAll('#cy-kpis2 [data-cyact="pods"]').forEach(b => { b.click(); out.push(...grab(document.getElementById('cy-podlist'))); b.click(); });      // each list opened in turn, then closed
  return out;
})()"""
QUERYISH = ("duedate", "cf[12697]", "labels is EMPTY", "labels in (", "key in (")

BUDGET_NOTE = "a non-empty set whose link is null means the URL went over the budget (or the window is empty)"


def epic_issue(e: dict) -> dict:
    """A baked epic as the Jira fields the Cycles queries use (the same mapping the other oracles use)."""
    c = e.get("c")
    return {"key": e["k"], "project": e["p"], "issuetype": "Epic", "status": e["s"], "fixversion": list(e["fv"]), "cf[10094]": c if c and c != "Not Set" else None,
            "cf[10040]": list(e.get("tm") or []), "cf[10098]": list(e.get("tm") or []), "cf[10139]": e.get("cat"), "cf[15229]": "Yes" if e.get("ai") else None,
            "resolutiondate": e.get("rd"), "duedate": e.get("dd"), "cf[12697]": e.get("ts"), "labels": list(e.get("pl") or []) + (["NFR"] if e.get("nf") else []),
            "cf[10021]": "Impediment" if e.get("fl") else None, "parent": e.get("cp"), "summary": e.get("t", "")}


def variant(data: dict) -> dict:
    """The stock payload leaves carry-over and 'after the release end' empty and has no Target Sprint the calendar does not know: reach them, relative to the release windows."""
    d = copy.deepcopy(data)
    for rel in ("27.1", "27.2"):
        start, end = (dt.date.fromisoformat(x) for x in d["windows"][rel])
        mine = [e for e in d["epics"] if rel in e["fv"] and e["s"] not in ("Done", "Removed")]
        for e in mine[:4]:
            e["dd"], e["ts"] = (start - dt.timedelta(days=40)).isoformat(), None               # carried over, and stale
        mine[0]["fl"] = mine[4]["fl"] = 1                                                      # ... two of them flagged
        for e in mine[4:7]:
            e["dd"], e["ts"] = (start - dt.timedelta(days=2)).isoformat(), None                # carried over, not stale
        for e in mine[7:10]:
            e["dd"], e["ts"] = (end + dt.timedelta(days=20)).isoformat(), None                 # after the release end
        for e in mine[10:13]:
            e["dd"], e["ts"] = None, "SPR.unknown.1 (01Jan20)"                                 # a Target Sprint the calendar does not know: no planned date at all
        for e in mine[13:16]:
            e["dd"], e["ts"] = (start + dt.timedelta(days=9)).isoformat(), "SPR.unknown.2 (01Jan20)"      # ... and with a due date: the due date alone
        for e in mine[16:19]:
            e["fl"] = 1
        today = MS.il_today()                                                                  # epics ON the edges: the end of Delivery Cycle 1, yesterday, today plus 7, today minus 31
        for chunk, day in ((mine[19:21], start + dt.timedelta(days=48)), (mine[21:23], today - dt.timedelta(days=1)), (mine[23:25], today + dt.timedelta(days=7)), (mine[25:27], today - dt.timedelta(days=31))):
            for e in chunk:
                e["dd"], e["ts"] = day.isoformat(), None
        # epics ON the edges of the numbered weeks: inside the first seven days of the release (Before W1: the 4th day and the 7th), the first day of W1 (start + 7), the first day of W7 (start + 49) and the release end
        assert len(mine) >= 36, (rel, len(mine))
        for chunk, day in ((mine[27:29], start + dt.timedelta(days=3)), (mine[29:30], start + dt.timedelta(days=6)), (mine[30:31], start + dt.timedelta(days=7)), (mine[31:33], start + dt.timedelta(days=49)), (mine[33:35], end)):
            for e in chunk:
                e["dd"], e["ts"] = day.isoformat(), None
    return d




def seed_pods(d: dict) -> None:
    """Pods for the variant payload (release 27.1, fictitious labels). D1 is inside Delivery Cycle 1, D2 inside Delivery Cycle 2.
    Pod-Seed-Three: 3 In Progress (not over the level), planned in DC1. Pod-Seed-Four: 4 In Progress, DC1 (over). Pod-Seed-Mix: 3 In Progress + 1 Validation, DC2 (NOT over: Validation is not counted by the wip tile).
    Pod-Seed-MixTwo: 3 In Progress + 2 Validation, DC2 (NOT over). Pod-Seed-AllVal: 4 Validation only, DC1 (NOT over). Pod-Seed-FourV: 4 In Progress + 2 Validation, DC1 (over, with 4). Pod-Seed-Done: 2 Done, DC1.
    Pod-Seed-Late: 2 New, DC2 only (idle in DC1). Pod-Seed-Undated: 1 epic with no planned date, planned at the release end (in DC2, so idle in DC1 only). Pod-Seed-After: 1 epic planned after the release end (idle in both). Pod-Seed-Shared: 4 In Progress in PMN and 2 in CXCO (over the level in one project only).
    Pod-Seed-Case / pod-seed-case / POD-SEED-CASE: 2 + 1 + 1 In Progress (one pod, 4 epics). Pod-Seed-TwoA and TwoB: 3 In Progress each plus ONE epic that carries both labels.
    4 In Progress epics with no pod label. POD-21 .. POD-24: 4 In Progress each, labels that look like issue keys."""
    start = dt.date.fromisoformat(d["windows"]["27.1"][0])
    d1, d2 = start + dt.timedelta(days=10), start + dt.timedelta(days=60)
    after = dt.date.fromisoformat(d["windows"]["27.1"][1]) + dt.timedelta(days=30)      # planned after the release end: in no cycle
    n = [95000]
    teams = {"PMN": ["Team Alpha", "Team Bravo"], "CXCO": ["Team Echo", "Team Foxtrot"]}

    def add(proj: str, labels, status: str, due) -> None:
        n[0] += 1
        e = {"k": f"{proj}-{n[0]}", "p": proj, "t": f"Seed epic {n[0]}", "s": status, "fv": ["27.1"], "c": "Committed", "tm": [teams[proj][n[0] % 2]], "ai": False, "m": None, "rd": None,
             "cr": (start - dt.timedelta(days=30)).isoformat(), "cat": None, "ad": {"27.1": start.isoformat()}, "ts": None, "dd": due.isoformat() if due else None, "ud": start.isoformat()}
        if status == "Done":
            e["rd"] = (start + dt.timedelta(days=12)).isoformat()
            e["ip"], e["vl"], e["edct"], e["cal"] = 5, 0, 5, 5
        if labels:
            e["pl"] = list(labels)
        d["epics"].append(e)

    for _ in range(3):
        add("PMN", ["Pod-Seed-Three"], "In Progress", d1)
    for _ in range(4):
        add("PMN", ["Pod-Seed-Four"], "In Progress", d1)
    for st in ("In Progress", "In Progress", "In Progress", "Validation"):
        add("PMN", ["Pod-Seed-Mix"], st, d2)
    for st in ("In Progress", "In Progress", "In Progress", "Validation", "Validation"):
        add("PMN", ["Pod-Seed-MixTwo"], st, d2)
    for _ in range(4):
        add("PMN", ["Pod-Seed-AllVal"], "Validation", d1)
    for st in ("In Progress",) * 4 + ("Validation",) * 2:
        add("PMN", ["Pod-Seed-FourV"], st, d1)
    for _ in range(2):
        add("PMN", ["Pod-Seed-Done"], "Done", d1)
        add("PMN", ["Pod-Seed-Late"], "New", d2)
    add("PMN", ["Pod-Seed-Undated"], "In Definition", None)
    add("PMN", ["Pod-Seed-After"], "New", after)      # a pod whose only epic is planned after the release end: idle in Cycle 1, in Cycle 2 and with both combined
    for _ in range(4):
        add("PMN", ["Pod-Seed-Shared"], "In Progress", d1)
    for _ in range(2):
        add("CXCO", ["Pod-Seed-Shared"], "In Progress", d1)
    for label, k in (("Pod-Seed-Case", 2), ("pod-seed-case", 1), ("POD-SEED-CASE", 1)):
        for _ in range(k):
            add("PMN", [label], "In Progress", d1)
    for lab in ("Pod-Seed-TwoA", "Pod-Seed-TwoB"):
        for _ in range(3):
            add("PMN", [lab], "In Progress", d1)
    add("PMN", ["Pod-Seed-TwoA", "Pod-Seed-TwoB"], "In Progress", d1)
    for _ in range(4):
        add("PMN", None, "In Progress", d1)
    for i in range(21, 25):
        for _ in range(4):
            add("PMN", [f"POD-{i}"], "In Progress", d1)


_page: dict = {}


def page(kind: str = "stock") -> tuple[dict, str]:
    if kind not in _page:
        data = MS.make(MS.il_today())
        if kind == "long":                                                                   # the stock payload plus two Done epics with no cycle time (cycle_pods_oracle.py)
            MS.long_cycle_extras(data)
        if kind == "variant":
            data = variant(data)
            seed_pods(data)
        _page[kind] = (data, ctx.write(kit.fragment_for(data), "cycles_" + kind))
    return _page[kind]


def views(full: bool, data: dict, name: str = "stock") -> list[str]:
    rels = data["releases"] if full else (["26.4", "27.1"] if name == "stock" else ["27.1", "27.2"])
    # the section has no cycle control of its own: it follows the Delivery Cycle filter. "" = both cycles ticked (the section shows both combined), dc=1 / dc=2 = one cycle ticked
    psets = ["", "p=PMN", "p=PMN|CXCO", "p=INT", "t=Team%20Alpha", "dc=1", "dc=2", "p=PMN&dc=2", "cm=stretch|notset", "p=PMN&dc=2&st=In%20Progress|Validation"] + (["p=CXWFM|WFM|CXINT|INT"] if full else [])
    return [f"r={r}&{p}".rstrip("&") for r in rels for p in psets]


def sweep(template: Path | None = None, only_views: int | None = None, kinds: tuple = ("stock", "variant"), hashes: list | None = None) -> dict:
    """Loads the page in every view and compares, query by query, the set the query finds with the set the page counts."""
    old = ctx.template
    if template:
        ctx.template = template
        _page.clear()
    try:
        ch = ctx.chrome
        res = dict(n=collections.Counter(), nonempty=collections.Counter(), bad=collections.Counter(), ex=collections.defaultdict(list), dropped=[], errors=[], loads=0, maxlen=0, maxkind="",
                   dom_links=0, dom_bad=[], skipped=[], links_by_kind=collections.Counter(), pod_bad=[], pod_seen=collections.Counter())
        full = bool(os.environ.get("LINK_CYCLES_FULL"))
        for variant_name in kinds:
            data, url = page(variant_name)
            universe = [epic_issue(e) for e in data["epics"]]
            todo = list(hashes) if hashes else views(full, data, variant_name)
            if only_views:
                todo = todo[:only_views]
            for h in todo:
                ch.goto(url + "#" + h)
                kit.wait_ready(ch)
                time.sleep(0.1)
                res["errors"] += [f"{variant_name} {h}: {e}" for e in ch.console_errors() if "link dropped" not in e]
                m = ch.js(MODEL_JS)
                if not m or (isinstance(m, dict) and "__error" in m):
                    res["skipped"].append(f"{variant_name} {h}: {str(m)[:80]}")
                    continue
                res["loads"] += 1
                pod_state = ch.js(PO.POD_JS)
                PO.check_pods(res, data, pod_state, f"{variant_name} {h}", ch)
                PO.check_page(res, data, ch.js(PO.PAGE_JS), pod_state, f"{variant_name} {h}", ch)
                for r in m["out"]:
                    tag = f"{variant_name} {h} {r['tag']}"
                    exp = set(r["exp"])
                    res["n"][r["kind"].split(":")[0]] += 1
                    if exp:
                        res["nonempty"][r["kind"].split(":")[0]] += 1
                    if not r["jql"]:
                        if exp:
                            res["dropped"].append((tag, r["kind"], len(exp)))
                        continue
                    res["links_by_kind"][r["kind"].split(":")[0]] += 1
                    if r["len"] > res["maxlen"]:
                        res["maxlen"], res["maxkind"] = r["len"], f"{tag} {r['kind']}"
                    try:
                        tree = J.parse(r["jql"])
                        got = {i["key"] for i in universe if J.evaluate(tree, i)}
                    except (J.Malformed, J.Unsupported) as exc:
                        res["errors"].append(f"{tag} {r['kind']}: the query cannot be evaluated: {exc}")
                        continue
                    if got != exp:
                        res["bad"][r["kind"].split(":")[0]] += 1
                        if len(res["ex"][r["kind"].split(":")[0]]) < 3:
                            res["ex"][r["kind"].split(":")[0]].append(f"{tag}: the page counts {len(exp)}, the query finds {len(got)}; differ on {sorted(exp ^ got)[:3]}")
                # the links the DOM holds: the printed number must equal what its query finds
                anchors = ch.js(DOM_JS) or []
                for a in anchors:
                    q = urllib.parse.urlsplit(a["href"])
                    jql = urllib.parse.parse_qs(q.query, keep_blank_values=True).get("jql", [""])[0]
                    txt = a["text"].replace(",", "")
                    if q.path.rstrip("/") != "/issues" or not txt.isdigit() or "issuetype = Epic" not in jql or not any(k in jql for k in QUERYISH) or "distinct pod label" in a["tip"]:
                        continue                                                       # (the definition's count of pod LABELS per project prints labels, not the epics its query opens)
                    res["dom_links"] += 1
                    try:
                        tree = J.parse(jql)
                        n = sum(1 for i in universe if J.evaluate(tree, i))
                    except (J.Malformed, J.Unsupported) as exc:
                        res["dom_bad"].append(f"{variant_name} {h}: {exc}")
                        continue
                    if n != int(txt):
                        res["dom_bad"].append(f"{variant_name} {h}: '{a['tip'].splitlines()[0] if a['tip'] else txt}' prints {txt}, its query finds {n}")
        return res
    finally:
        ctx.template = old
        if template:
            _page.clear()


_cache: dict = {}


def full_sweep() -> dict:
    if "full" not in _cache:
        _cache["full"] = sweep()
    return _cache["full"]


KINDS = ["planned", "done", "notDone", "over", "stale", "next", "nextNs", "flag", "flagCarry", "scope",
         "week", "weekDone", "weekOpen", "after", "podWip", "podEpics", "podWipIn",
         "nsSoon", "nsSoonRfd", "flightIn", "noPodFlight", "podNoneFlight"]            # the last five: the links of the four proactive tiles and their lists
GONE = ["due", "dueDone", "staleAll", "staleCarry", "carry", "noDue", "concerns", "podWith", "podNone"]     # the kinds of the removed tiles, columns and detail views: the page no longer builds them


@SUITE.test("cycles_the_pages_rendered_and_every_kind_was_compared_on_a_non_empty_set")
def _(t: T):
    r = full_sweep()
    t.check(not r["errors"], f"console errors or queries the evaluator cannot read: {r['errors'][:3]}")
    t.check(not r["skipped"], f"pages without a Cycles model: {r['skipped'][:3]}")
    t.check(r["loads"] >= 30, f"only {r['loads']} page loads compared (a blind suite)")
    for k in KINDS:
        t.check(r["nonempty"][k] > 0, f"kind '{k}' was never compared on a non-empty set (the payload does not reach it)")
    t.note(f"{r['loads']} page loads, {sum(r['n'].values())} comparisons ({sum(r['nonempty'].values())} on non-empty sets); per kind (non-empty/all): " +
           ", ".join(f"{k} {r['nonempty'][k]}/{r['n'][k]}" for k in KINDS))


@SUITE.test("cycles_every_query_finds_exactly_the_epics_the_page_counts")
def _(t: T):
    r = full_sweep()
    for k in KINDS:
        if r["bad"][k]:
            t.failures.append(f"{k}: the query differs from the page's set in {r['bad'][k]} of {r['n'][k]} comparisons, e.g. {r['ex'][k][0]}")
        else:
            t.passed += 1


@SUITE.test("cycles_no_non_empty_set_lost_its_link")
def _(t: T):
    r = full_sweep()
    by = collections.Counter(k for _, k, _ in r["dropped"])
    t.check(not r["dropped"], f"{len(r['dropped'])} numbers have no link ({BUDGET_NOTE}): {dict(by)}; first: {r['dropped'][:2]}")


@SUITE.test("cycles_printed_numbers_equal_what_their_links_find")
def _(t: T):
    r = full_sweep()
    t.check(r["dom_links"] >= 200, f"only {r['dom_links']} Cycles links were read from the page (a blind check)")
    t.check(not r["dom_bad"], f"{len(r['dom_bad'])} links print a number their query does not find: {r['dom_bad'][:3]}")
    t.note(f"{r['dom_links']} links in the page, longest URL of a query: {r['maxlen']} characters ({r['maxkind']})")


@SUITE.test("cycles_no_link_holds_a_list_of_keys")
def _(t: T):
    """The Open Bugs tile was the one Cycles link that opened a list of keys; it is gone, so no Cycles link may carry more than three issue keys, except the two lists Jira cannot search for (the waiting items, and the epics of Took Over 10 Days, whose cycle time is read from the change history). A quoted value (a pod label such as POD-21) is not a key:
    the variant payload seeds four labels that look like keys, and link_guard.n_keys must not count them."""
    import re
    import link_guard as G
    data, url = page("variant")
    ch = ctx.chrome
    keyre = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
    bad, keylike, exact, waiting, took = [], 0, [], [], []
    for h in ("r=27.1", "r=27.1&dc=1", "r=27.1&dc=2", "r=27.1&p=PMN&dc=1"):
        ch.goto(url + "#" + h)
        kit.wait_ready(ch)
        for a in ch.js(DOM_JS) or []:
            jql = urllib.parse.parse_qs(urllib.parse.urlsplit(a["href"]).query).get("jql", [""])[0]
            if G.n_keys(jql) > 3 and "waiting" in a["tip"]:
                waiting.append(a["tip"])                                                  # the waiting items of Dependencies, Due in 7 Days: Jira cannot search for issue links; an exact list that says so
            elif G.n_keys(jql) > 3 and "took more than" in a["tip"]:
                took.append(a["tip"])                                                     # the epics of Took Over 10 Days: a cycle time is not a Jira field; an exact list that says so
            elif G.n_keys(jql) > 3:
                bad.append(f"{h} {a['tip'][:60]!r}")
            if G.n_keys(jql) <= 3 and len(set(keyre.findall(jql))) > 3:
                keylike += 1                                                               # a link that carries 4+ labels that look like keys (the guard must still pass it)
                if re.search(r"exact|by key", a["tip"], re.I):
                    exact.append(f"{h} {a['tip'][:60]!r}")
    t.check(not bad, f"{len(bad)} Cycles links open a list of keys: {bad[:3]}")
    t.check(waiting and all(re.search(r"exact", x, re.I) for x in waiting), f"the waiting-items key lists must say they are exact lists ({len(waiting)} seen): {waiting[:1]}")
    t.check(took and all(re.search(r"exact", x, re.I) for x in took), f"the Took Over 10 Days key list must say it is an exact list ({len(took)} seen): {took[:1]}")
    t.check(keylike > 0, "no link carried labels that look like issue keys (the seeded pods POD-21..24 did not reach a link: a blind check)")
    t.check(not exact, f"a link with labels that look like keys says it is an exact list: {exact[:2]}")


@SUITE.test("cycles_links_caveat_is_in_how_this_is_calculated_not_on_every_number")
def _(t: T):
    """The caveat that Jira finds the epics again when a link is opened is said once, in the Links line of the Cycles How this is calculated, not on each of the hundreds of numbers; no tooltip says it opens epics by key."""
    data, url = page()
    ch = ctx.chrome
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    tips = ch.js("[...document.querySelectorAll('#h-cycles ~ * a[data-tip], section[aria-labelledby=\"h-cycles\"] a[data-tip]')].map(a => a.getAttribute('data-tip'))") or []
    t.check(len(tips) > 20, f"too few Cycles number tooltips were read ({len(tips)}): a blind check")
    how = ch.js("(() => { const s = document.querySelector('section[aria-labelledby=\"h-cycles\"]'); const d = s && [...s.querySelectorAll('details')].map(x => x.textContent).join(' '); return d || ''; })()") or ""
    t.check("Jira finds the epics again when you open a link" in how, "the Cycles How this is calculated has no Links line saying that Jira finds the epics again")
    t.check(not any("Jira finds these epics again" in x for x in tips), "a Cycles number still carries the repeated caveat sentence")
    t.check(not any("by key" in x for x in tips), "a Cycles tooltip still says it opens the epics by key")


@SUITE.test("cycles_a_link_over_the_url_budget_is_plain_text")
def _(t: T):
    """Above the budget the page renders the number without a link (and warns in the console); with a budget of 800 characters most Cycles numbers must lose their link and keep their number."""
    src = ctx.template.read_text(encoding="utf-8")
    old = "const CY_URL_MAX = 6000;"
    if src.count(old) != 1:
        raise kit.Skip("the budget constant is not in this template exactly once")
    data, url = page()
    tmp = Path(ctx.dir) / "cycles_budget.html"
    tmp.write_text(MS.render_page(data, _tmp_template(src.replace(old, "const CY_URL_MAX = 800;"))), encoding="utf-8")
    ch = ctx.chrome
    probe = ("(() => { const s = document.querySelector('section[aria-labelledby=\"h-cycles\"]'); return {long: [...s.querySelectorAll('a[href*=\"/issues/\"]')].filter(a => a.getAttribute('href').length > LIMIT).length, "
             "links: s.querySelectorAll('a[href*=\"/issues/\"]').length, kpi: [...document.querySelectorAll('#cy-kpis1 .v')].map(v => v.textContent.trim())}; })()")
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    base = ch.js(probe.replace("LIMIT", "800"))
    ch.goto("file://" + str(tmp) + "#r=27.1")
    kit.wait_ready(ch)
    small = ch.js(probe.replace("LIMIT", "800"))
    t.check(base["long"] > 0, "the control page has no Cycles link longer than 800 characters (the check would be blind)")
    pod_budget(t, src, old)
    t.check(small["long"] == 0, f"{small['long']} Cycles links are longer than the budget")
    t.check(small["links"] < base["links"] and all(x for x in small["kpi"]), f"links {base['links']} -> {small['links']}; the numbers must stay: {small['kpi']}")


POD_PROBE = ("(() => { const t = document.querySelector('#cy-kpis2 [data-kpi=\"wip\"]'), a = t.querySelector('.s a'); return {v: t.querySelector('.v').textContent.trim(), btn: !!t.querySelector('.v button'), "
             "s: t.querySelector('.s').textContent.trim(), len: a ? a.getAttribute('href').length : 0, link: !!a, idle: document.querySelector('#cy-kpis2 [data-kpi=\"idle\"] .v').textContent.trim()}; })()")


def pod_budget(t: T, src: str, old: str) -> None:
    """The union link of 'Pods With More Than 3 Epics in Progress' is one URL; with a budget one character below its length it is plain text, the number stays, and the buttons keep working."""
    data, url = page("variant")
    ch = ctx.chrome
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    base = ch.js(POD_PROBE)
    t.check(base["link"] and base["len"] > 200, f"the control page has no in-progress link to cut ({base})")
    if not base["link"]:
        return
    tmp = Path(ctx.dir) / "cycles_pod_budget.html"
    tmp.write_text(MS.render_page(data, _tmp_template(src.replace(old, f"const CY_URL_MAX = {base['len'] - 1};"))), encoding="utf-8")
    ch.goto("file://" + str(tmp) + "#r=27.1")
    kit.wait_ready(ch)
    small = ch.js(POD_PROBE)
    t.check(not small["link"] and small["s"] == base["s"] and small["v"] == base["v"] and small["btn"] and small["idle"] == base["idle"],
            f"over the budget the in-progress link must be plain text with the same number and the buttons kept: {base} -> {small}")


def _tmp_template(text: str) -> Path:
    p = Path(ctx.dir) / "cycles_budget_template.html"
    p.write_text(text, encoding="utf-8")
    return p


@SUITE.test("cycles_pods_tiles_equal_an_independent_recount_in_every_view")
def _(t: T):
    """Both Pods tiles, the two opened lists, the page-level weekly table and every opened pod and team row, against pod_oracle (Python, from the baked epics), in every view of the matrix."""
    r = full_sweep()
    t.check(not r["pod_bad"], f"{len(r['pod_bad'])} differences from the independent recount, e.g. {r['pod_bad'][:3]}")
    seen = r["pod_seen"]
    for k in ("views", "idle>0", "wip>0", "pods==0", "ns>0", "wait>0", "level>0", "noPod>0", "wait_withpod>0", "wait_nopod>0",
              "weekly_views", "cur_marked", "cur_none", "pct_share", "pct_dash_small", "before_w1", "no_before_w1", "weekly_1_1", "weekly_2_2", "weekly_1_2", "after>0", "after==0", "lists", "list_pod", "list_team", "list_nopod", "list_other", "flag_overdue", "flag_blocked", "flag_nodate", "undated>0", "undated==0", "undated_in_progress>0"):
        t.check(seen[k] > 0, f"the matrix never reached '{k}' (a blind recount): {dict(seen)}")
    t.note(f"{seen['views']} views recounted; idle>0 in {seen['idle>0']}, wip>0 in {seen['wip>0']}, no pods in {seen['pods==0']}; weekly tables {seen['weekly_views']} (Cycle 1 only {seen['weekly_1_1']}, Cycle 2 only {seen['weekly_2_2']}, both {seen['weekly_1_2']}; a Before W1 row in {seen['before_w1']}, none in {seen['no_before_w1']}); "
           f"opened rows {seen['lists']} ({seen['list_pod']} pods, {seen['list_team']} teams without pod rows, {seen['list_nopod']} No Pod Label); after release end >0 in {seen['after>0']}; "
           f"not-started due soon >0 in {seen['ns>0']} (0 in {seen['ns==0']}), waiting >0 in {seen['wait>0']} (0 in {seen['wait==0']}; a pod provider in {seen['wait_withpod>0']}, none in {seen['wait_nopod>0']}), to level >0 in {seen['level>0']} (0 in {seen['level==0']}), no pod label >0 in {seen['noPod>0']}")


@SUITE.test("cycles_the_seeded_pods_land_where_the_definitions_put_them")
def _(t: T):
    """Named cases of the variant payload (the recount above is general; this pins the owner's examples)."""
    data, url = page("variant")
    ch = ctx.chrome
    names = {}
    for cy, h in (("DC1", "dc=1"), ("DC2", "dc=2"), ("BOTH", "")):                       # the Delivery Cycle filter: Cycle 1 only, Cycle 2 only, both combined
        ch.goto(url + "#r=27.1" + ("&" + h if h else ""))
        kit.wait_ready(ch)
        for kind in ("idle", "wip"):
            got = ch.js(PO.LIST_JS + f"({json.dumps(kind)})")
            names[cy, kind] = {(r["cells"][0], r["name"].lower()): r["cells"] for r in (got or {"rows": []})["rows"]}
    wip = names["DC1", "wip"]
    over = {"pod-seed-four", "pod-seed-fourv", "pod-seed-case", "pod-seed-twoa", "pod-seed-twob", "pod-21", "pod-22", "pod-23", "pod-24"}
    t.check(over <= {n for _, n in wip}, f"pods over the level missing from the list: {sorted(over - {n for _, n in wip})}")
    t.check(("PMN", "pod-seed-shared") in wip and ("CXCO", "pod-seed-shared") not in wip, "a label shared by two projects is over the level in PMN only (4 vs 2 epics)")
    t.check(not ({"pod-seed-three", "pod-seed-done", "pod-seed-late", "pod-seed-undated"} & {n for _, n in wip}), "exactly 3 epics In Progress, only Done, outside the cycle and undated are not over the level")
    t.check(not ({"pod-seed-mix", "pod-seed-mixtwo", "pod-seed-allval"} & {n for _, n in wip}),
            f"Validation is not counted: 3 In Progress + 1 Validation, 3 + 2 and 4 Validation only are NOT over the level: {sorted({'pod-seed-mix', 'pod-seed-mixtwo', 'pod-seed-allval'} & {n for _, n in wip})}")
    t.check(wip[("PMN", "pod-seed-case")][2] == "4" and wip[("PMN", "pod-seed-fourv")][2] == "4", "case variants are one pod of 4; 4 In Progress + 2 Validation is 4 (the row counts In Progress only)")
    t.check(wip[("PMN", "pod-seed-four")][2] == "4", "exactly 4 In Progress is over the level")
    n1 = {n for _, n in names["DC1", "idle"]}
    n2 = {n for _, n in names["DC2", "idle"]}
    t.check({"pod-seed-late", "pod-seed-mix", "pod-seed-undated", "pod-seed-after"} <= n1 and not ({"pod-seed-three", "pod-seed-four", "pod-seed-done", "pod-seed-shared", "pod-seed-case"} & n1), f"idle in Delivery Cycle 1: {sorted(n1)[:12]}")
    t.check({"pod-seed-three", "pod-seed-four", "pod-seed-done", "pod-seed-after"} <= n2 and not ({"pod-seed-late", "pod-seed-mix", "pod-seed-undated"} & n2), f"idle in Delivery Cycle 2 (an epic with no planned date is planned at the release end, so the Undated pod is not idle here): {sorted(n2)[:12]}")
    n3 = {n for _, n in names["BOTH", "idle"]}
    t.check({"pod-seed-after"} <= n3 and not ({"pod-seed-undated", "pod-seed-late", "pod-seed-mix", "pod-seed-three", "pod-seed-four", "pod-seed-done", "pod-seed-shared", "pod-seed-case"} & n3),
            f"idle with both cycles combined: a pod is idle only when it has no epic planned in either cycle (After is planned after the release end; Late, Mix and Undated are planned in Cycle 2, Three and Four in Cycle 1): {sorted(n3)[:12]}")
    t.check(n3 == (n1 & n2), f"idle in both cycles combined is exactly the pods idle in Cycle 1 AND in Cycle 2: {sorted(n3 ^ (n1 & n2))[:6]}")
    w1, w2, wb = ({n for _, n in names[k, "wip"]} for k in ("DC1", "DC2", "BOTH"))
    t.check(not (over & w2) and over <= wb and wb >= (w1 | w2) and w1 != w2, f"pods over the level count the epics planned in the selected cycles: the seeded pods (planned in Cycle 1) are over the level in Cycle 1 and in both cycles, not in Cycle 2: {sorted(over & w2)}")
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    tile = ch.js(PO.POD_JS)["tiles"]["wip"]
    two = {e["k"] for e in data["epics"] if e.get("pl") and e["p"] == "PMN" and "27.1" in e["fv"] and set(e["pl"]) & {"Pod-Seed-TwoA", "Pod-Seed-TwoB"}}
    t.check(len(two) == 7, f"the seed: two pods share ONE epic that carries both labels (7 distinct epics), got {len(two)}")
    t.check(tile["btn"], "the tile value is a button")


@SUITE.test("cycles_the_fixture_tells_the_combined_view_from_either_cycle")
def _(t: T):
    """Both cycles combined must differ from Cycle 1 alone and from Cycle 2 alone on every headline figure it can, or the union tests prove nothing: epics planned in both windows, Done in both,
    overdue and due soon in Cycle 1, flagged in each, carry-over before the release start, epics planned after the release end and undated ones (in no cycle). Recounted from the baked epics."""
    data, url = page("variant")
    cal = PO.calendar_of(data, "27.1")
    asof = data["generated"][:10]
    scope = [e for e in data["epics"] if "27.1" in e["fv"]]
    w = {k: PO.window_of(data, "27.1", dc) for k, dc in (("1", {"1"}), ("2", {"2"}), ("both", {"1", "2"}))}
    f = {k: PO.epic_tiles(scope, asof, v, cal) for k, v in w.items()}
    t.check(w["both"]["start"] == w["1"]["start"] and w["both"]["end"] == w["2"]["end"] and w["both"]["all"], f"the combined window runs from the release start to the release end: {w}")
    for k in ("planned", "done", "flagged"):
        t.check(f["1"][k] > 0 and f["2"][k] > 0, f"the fixture has a {k} epic in each cycle: {f}")
        t.check(f["both"][k] == f["1"][k] + f["2"][k], f"{k}: both cycles combined is the sum of the two (each epic is in one cycle): {f}")
    t.check(f["1"]["overdue"] > 0 and f["both"]["overdue"] == f["1"]["overdue"] + f["2"]["overdue"], f"overdue: {f}")
    start = w["both"]["start"]
    carry = [e for e in scope if e["s"] != "Done" and (d := PO.planned_date(e, cal)) and d < start]
    after = [e for e in scope if (d := PO.planned_date(e, cal)) and d > w["both"]["end"]]
    undated = [e for e in scope if not PO.raw_date(e, cal)]
    t.check(carry and after and undated, f"carry-over {len(carry)}, after the release end {len(after)}, undated {len(undated)}: all must exist, so the epics in no cycle are tested")
    t.check(len({f["1"]["planned"], f["2"]["planned"], f["both"]["planned"]}) == 3, f"the three selections print three different Planned figures: {f}")


@SUITE.test("cycles_the_overview_table_and_tiles_lost_the_removed_columns_and_tiles")
def _(t: T):
    data, url = page("variant")
    ch = ctx.chrome
    gone_text = ("Due So Far", "Due Epics Done", "Stale (More Than", "Open Bugs", "Carry-Over", "No Planned Date")
    for h in ("r=27.1", "r=27.1&dc=1", "r=27.1&p=PMN&dc=2"):
        ch.goto(url + "#" + h)
        kit.wait_ready(ch)
        info = ch.js("""(() => { document.querySelector('[data-cyact="expall"]').click(); const th = [...document.querySelectorAll('#cy-ovtable > thead th')].map(x => x.textContent.trim());
            const cols = r => r.children.length; return {th, rows: [...document.querySelectorAll('#cy-ovtable > tbody > tr:not(.cyepicrow), #cy-ovtable > tfoot > tr')].map(cols), cap: document.querySelector('#cy-ovtable caption').textContent,
            tiles: [...document.querySelectorAll('#cy-kpis1 .l, #cy-kpis2 .l')].map(x => x.textContent.trim()), sixCss: [...document.styleSheets].some(s => { try { return [...s.cssRules].some(r => /\.kpis\.six/.test(r.cssText)); } catch (e) { return false; } })}; })()""")
        t.check(info["th"] == ["Project, Team and Pod", "Teams or Pods", "Epics in Release", "Planned", "Done", "Not Done", "Overdue", "Due Next 7 Days"], f"{h}: the Overview columns are {info['th']}")
        t.check(all(n == len(info["th"]) for n in info["rows"]), f"{h}: a row has {set(info['rows'])} cells, the header {len(info['th'])}")
        t.check(not any(x in info["cap"] for x in ("due so far", "Due so far")), f"{h}: the table caption still names Due so far")
        t.check(not any(any(x in lab for x in gone_text) for lab in info["tiles"]), f"{h}: a removed tile is still shown: {info['tiles']}")
        t.check(not info["sixCss"], "a .kpis.six CSS rule is still in the page")


@SUITE.test("cycles_the_fixed_proactive_cases_land_where_the_brief_puts_them")
def _(t: T):
    """The named FIXED cases of make_synthetic (as-of + 0, 7 and 8 days, the later date, Stretch; 2 vs 10, 3 vs 2, 1 vs 4, 2 vs 2, 4 only, a single pod, 3-1-1 = exactly 40%, 4 vs 2; providers with and
    without a pod; Done pairs; in-progress with and without pod labels, labels shaped like issue keys). The general recount above checks every view; this pins the owner's examples."""
    data, url = page()
    ch = ctx.chrome

    def lists(h):
        ch.goto(url + "#" + h)
        kit.wait_ready(ch)
        return {k: (ch.js(PO.LIST2_JS + f"({json.dumps(k)})") or {"rows": []})["rows"] for k in ("nsSoon", "wait", "level", "noPod")}

    allc = lists("r=27.1")
    wipl = {(r["name"], r["cells"][0]): r["cells"] for r in (ch.js(PO.LIST_JS + '("wip")') or {"rows": []})["rows"]}
    t.check(wipl.get(("Pod-Wip-Four", "PMN"), ["", "", ""])[2] == "4" and not ({"Pod-Wip-Mix1", "Pod-Wip-Mix2", "Pod-Wip-Val"} & {n for n, _ in wipl}),
            f"Pods With More Than 3 Epics in Progress: 4 In Progress is over; 3 + 1 Validation, 3 + 2 and 4 Validation only are not: {sorted(n for n, _ in wipl if n.startswith('Pod-Wip'))}")

    def ns(rows):
        return {(r["cells"][0] if r["rep"] else "*"): int(r["cells"][2]) for r in rows if r["th"] == "Team Seed Ns"}
    t.check(ns(allc["nsSoon"]) == {"*": 5, "Pod-Ns-A": 2, "Pod-Ns-B": 1, "No Pod Label": 2}, f"not-started due soon in Team Seed Ns: {ns(allc['nsSoon'])} (today, +7, a due date inside the window over a later Target Sprint, the Target Sprint alone and the Stretch epic count; +8, a past due date over a Target Sprint inside the window, In Progress, Done and overdue do not)")
    pd = ch.js("(() => { const sl = sprintList(); return DATA.epics.filter(e => (e.tm || []).includes('Team Seed Ns') && e.ts).map(e => { const s = sl.find(x => x.n === e.ts); return [e.dd || null, s ? s.end : null, plannedDue(e)]; }); })()") or []
    t.check(len(pd) >= 3 and all(p == (dd or te) for dd, te, p in pd) and any(dd and te and dd != te for dd, te, _ in pd), f"the planned date is the due date, and the Target Sprint end only without one (due date, sprint end, planned): {pd}")
    lvl = {}
    for r in allc["level"]:
        lvl.setdefault(r["th"], {})[r["cells"][1]] = (int(r["cells"][2]), r["cells"][4])
    want = {"Team Seed Lvl A": {"Pod-Lvl-A1": (2, "In between"), "Pod-Lvl-A2": (10, "Busiest"), "Pod-Lvl-A3": (0, "Lightest")},
            "Team Seed Lvl C": {"Pod-Lvl-C1": (1, "Lightest"), "Pod-Lvl-C2": (4, "Busiest")},
            "Team Seed Lvl G": {"Pod-Lvl-G1": (3, "Busiest"), "Pod-Lvl-G2": (1, "Lightest"), "Pod-Lvl-G3": (1, "Lightest")}}
    got = {k: v for k, v in lvl.items() if k.startswith("Team Seed Lvl")}
    t.check(got == want, f"Pods With Uneven Workload flags exactly the teams 2/10/0, 1/4 and 3/1/1 (40% exactly), not 3/2, 2/2, 0/4 (total 4), a single pod, 4/2 (33%) or a pod with Done epics only: {got}")
    waiting = {r["cells"][0].split()[0] for r in allc["wait"] if not r["grp"]}
    mine = {"EXA-96101", "EXA-96103", "EXB-96104", "EXA-96109"}
    never = {"EXA-96102", "EXB-96105", "EXB-96106", "EXA-96107", "EXB-96108"}
    t.check(mine <= waiting and not (never & waiting), f"waiting items: due on day 7, the Target Sprint alone, due today and the due date over a later sprint count; day 8, a Done item, a Done provider, another release and yesterday do not: {sorted(waiting & (mine | never))}")
    heads = [r["th"] for r in allc["wait"] if r["grp"] and "Team Seed Wt" in r["th"]]
    t.check(len(heads) == 2 and any("Pod-Wt-A" in h for h in heads) and any("No Pod Label" in h for h in heads), f"the provider with a pod and the provider without one have their own groups: {heads}")
    both = [r for r in allc["wait"] if not r["grp"] and r["cells"][0].startswith("EXB-96104")]
    t.check(len(both) == 2, "a waiting item that waits on two providers appears under each")
    np_ = {(r["th"]): tuple(r["cells"]) for r in allc["noPod"] if r["th"].startswith("Team Seed Np")}
    t.check(np_.get("Team Seed Np") == ("PMN", "5", "8", "63%") and np_.get("Team Seed Np Small") == ("PMN", "2", "2", "–"), f"active without a pod label: {np_} (POD-31 and POD-32 are pods, NFR is not; a share needs 5 in-progress)")


@SUITE.test("cycles_an_old_detail_address_opens_the_page_and_the_removed_kinds_are_gone")
def _(t: T):
    """The detail views are gone: an address that still carries ct= (a detail tab), cs= (a status chip) or cy= opens the page, with no error, and the next write of the address drops those keys. The Jira
    query kinds of the removed lists (carry-over list, no planned date, Epics with Flags, the pod note) are no longer built."""
    data, url = page("variant")
    ch = ctx.chrome
    for old in ("r=27.1&p=PMN&ct=pmn.team-alpha&cs=late", "r=27.1&cy=DC2&ct=overview&cs=all", "r=27.1&ct=no-such-node", "r=27.1&dc=2&ct=pmn&cs=bug"):
        ch.goto(url + "#" + old)
        t.check(kit.wait_ready(ch), f"{old}: the page did not open")
        t.check(not ch.console_errors(), f"{old}: console errors: {ch.console_errors()[:2]}")
        info = ch.js("""(() => ({hash: location.hash, tiles: [...document.querySelectorAll('#cy-kpis1 [data-kpi]')].length, weekly: !!document.getElementById('cy-wktable'), table: !!document.getElementById('cy-ovtable'),
            detail: !!document.querySelector('#cy-crumb, .cydetail, #cy-panel, #cy-find'), keys: ['ct', 'cs', 'cy'].filter(k => new URLSearchParams(location.hash.slice(1)).has(k))}))()""")
        t.check(info["tiles"] == 6 and info["weekly"] and info["table"] and not info["detail"], f"{old}: the page is not the one-page Cycles view: {info}")
        t.check(not info["keys"], f"{old}: the address still carries {info['keys']} after the page drew: {info['hash']}")
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    q = ch.js("(() => Object.fromEntries(" + json.dumps(GONE) + ".map(k => [k, CYM.c ? cyQ(k, null, CYM.c) : 0])))()")
    t.check(all(v is None for v in q.values()), f"a removed query kind is still built: {q}")
    t.check(ch.js("typeof cyOpen + typeof cyBack + typeof cyFilterBar + typeof cyListsHtml + typeof cyConcerns + typeof cyFindMarks + typeof cyNotes + typeof cyGroupData") == "undefined" * 8, "removed functions are still defined")


@SUITE.test("cycles_the_page_has_one_column_of_blocks_in_the_owners_order")
def _(t: T):
    """Top to bottom: label, heading, banner, the Filter by Pod row (hidden with all projects), six tiles, the Pods block, the weekly table, the Projects, Teams and Pods table, the disclosure; no subtitle, no After Release End line, no notes under the Pods
    heading; the heading names the cycles the tiles count; Expand All / Collapse All only; names are plain text; the weekly Result and links are recounted by pod_oracle in every view of the sweep."""
    data, url = page("variant")
    ch = ctx.chrome
    ch.goto(url + "#r=27.1")
    kit.wait_ready(ch)
    info = ch.js("""(() => { const s = document.getElementById('cy-sec'), tx = n => n.textContent.replace(/\\s+/g, ' ').trim();
      return {kids: [...s.children].map(e => e.id || e.className), label: tx(s.querySelector('.seclabel')), h2: tx(s.querySelector('h2')), podsKids: [...document.getElementById('cy-pods').children].map(e => e.id || e.tagName),
        podsH: tx(document.getElementById('cy-pods-h')), bodyKids: [...document.getElementById('cy-body').children].map(e => e.id || e.className), heads: [...document.querySelectorAll('#cy-body h3')].map(tx),
        btns: [...document.querySelectorAll('#cy-body .cytogglebar button')].map(tx), cap: tx(document.querySelector('#cy-cap summary')), caption: tx(document.querySelector('#cy-planned-cap, #cy-kpis1 [data-kpi="planned"] .s'))}; })()""")
    t.check(info["kids"] == ["seclabel", "h-cycles", "cy-banner", "g-cyflt", "g-cypod", "cy-kpis1", "cy-pods", "cy-body", "cy-cap"], f"the blocks of the section: {info['kids']}")
    t.check(info["label"] == "Cycles" and info["h2"] == "Delivery Cycle Governance", f"label and heading: {info['label']!r}, {info['h2']!r}")
    t.check(info["podsKids"] == ["cy-pods-h", "cy-kpis2", "cy-podlist"], f"the Pods block holds {info['podsKids']} (no notes)")
    t.check(info["podsH"] == "Pods in Delivery Cycles 1 and 2", f"the Pods heading is {info['podsH']!r}")
    t.check(info["heads"] == ["Planned and Done by Week", "Projects, Teams and Pods"] and info["bodyKids"] == ["cy-weekly", "cyblock"], f"the page-level blocks: {info['heads']} {info['bodyKids']}")
    t.check(info["btns"] == ["Expand All", "Collapse All"], f"the table controls are {info['btns']}")
    t.check(info["caption"].startswith("epics planned in Delivery Cycles 1 and 2 · ") and info["caption"].endswith(" after release end"), f"the Planned caption: {info['caption']!r}")


# --------------------------------------------------------------------------------------------- the suite must fail on a seeded defect
MUTANTS = [
    ("a due date on the end day is left out (<= becomes <)", '(duedate >= "${lo}" AND duedate <= "${hi}")', '(duedate >= "${lo}" AND duedate < "${hi}")'),
    ("a Target Sprint is used even when the epic has a due date", " OR (duedate is EMPTY AND ${CY_TS} in (${nm}))", " OR ${CY_TS} in (${nm})"),
    ("a due date on the start day is left out (>= becomes >)", '(duedate >= "${lo}" AND duedate <= "${hi}")', '(duedate > "${lo}" AND duedate <= "${hi}")'),
    ("'more than 3' becomes '3 or more'", "const wip = pods.filter(p => p.inProg.length > CY.podWip);", "const wip = pods.filter(p => p.inProg.length >= CY.podWip);"),
    ("Validation counted in the wip tile (threshold, list and sub line)", "p.inProg = p.epics.filter(e => ps.has(e) && cyWipEpic(e));", "p.inProg = p.epics.filter(e => ps.has(e) && CLASS.flight.includes(e.s));"),
    ("Idle Pods ignores the selected cycle", "p.planned = p.epics.filter(e => ps.has(e)).length;", "p.planned = p.epics.filter(e => e.due).length;"),
    ("the in-progress union link drops the project guard", "arg.map(p => `(${cyPodClause(p)})`).join(\" OR \")", "arg.map(p => `(labels in (${p.sp.map(q).join(\", \")}))`).join(\" OR \")"),
    ("Not-started due soon counts 8 days instead of 7", "e.due <= cyAdd(CY.asOf, CY.next);\nconst cyPh", "e.due <= cyAdd(CY.asOf, CY.next + 1);\nconst cyPh"),
    ("Not-started due soon uses the due date alone instead of the planned date", "cls(e.s) === \"notStarted\" && !e.und && !!e.due && e.due >= CY.asOf && e.due <= cyAdd(CY.asOf, CY.next);", "cls(e.s) === \"notStarted\" && !e.und && !!e.dd && e.dd >= CY.asOf && e.dd <= cyAdd(CY.asOf, CY.next);"),
    ("an epic with no planned date is not started and due soon on its assumed date", "cls(e.s) === \"notStarted\" && !e.und && !!e.due && e.due >= CY.asOf", "cls(e.s) === \"notStarted\" && !!e.due && e.due >= CY.asOf"),
        ("Pods With Uneven Workload flags from 30% instead of 40%", "levelSpread: 0.40,", "levelSpread: 0.30,"),
    ("Pods With Uneven Workload flags from 50% instead of 40%", "levelSpread: 0.40,", "levelSpread: 0.50,"),
    ("Pods With Uneven Workload ignores the minimum of 5 in-progress", "const flagged = total >= MIN_N && spread >= CY.levelSpread - 1e-9;", "const flagged = spread >= CY.levelSpread - 1e-9;"),
    ("Pods With Uneven Workload divides by the busiest pod instead of the team total", "spread = total ? (hi - lo) / total : 0;", "spread = hi ? (hi - lo) / hi : 0;"),
    ("Dependencies, Due in 7 Days counts Done dependencies", "depModel().openAll.forEach(x => {", "depModel().inView.forEach(x => {"),
    ("Dependencies, Due in 7 Days counts a provider without a pod as a pod", "withPod: !!(items.get(x.d.k) || {}).withPod || prov.pl.length > 0}", "withPod: !!(items.get(x.d.k) || {}).withPod || true}"),
    ("in-progress is In Progress only", "const cyInFlight = e => CLASS.flight.includes(e.s);", 'const cyInFlight = e => e.s === "In Progress";'),
    ("the pod label rule changes: a label shaped like POD-12 is no pod", "noPod = flight.filter(e => !e.pl.length), ns =", "noPod = flight.filter(e => !e.pl.length || e.pl.some(l => /^pod-\\d+$/i.test(l))), ns ="),
    ("a pod is counted per team instead of once", "const k = l.toLowerCase(), id = e.p + \"\\n\" + k; if (seen.has(id)) return; seen.add(id);", "const k = l.toLowerCase(), id = e.p + \"\\n\" + k + \"\\n\" + e.tm.join(); if (seen.has(id)) return; seen.add(id);"),
    # the Delivery Cycle filter drives the section: one cycle, or both combined (the independent recount of pod_oracle spells the window again)
    ("both cycles are counted as Cycle 1 only", "end: sel[sel.length - 1].end,", "end: sel[0].end,"),
    ("the Cycle 2 epics are dropped from the combined view", "e.due >= cc.start && e.due <= cc.end);", "e.due >= cc.start && e.due <= (cc.multi ? cc.set[0].end : cc.end));"),
    ("the banner shows the wrong cycle", "const head = `Showing ${c.name}", "const head = `Showing ${c.first}"),
    ("Idle Pods ignores the union (Cycle 1 only)", "fig: (CY_PODFIG = cyPodFig(M.epics, planned))", "fig: (CY_PODFIG = cyPodFig(M.epics, M.planned(M.cycles[0])))"),
    # the Pods tiles count the epics planned in the selected cycles (pod_oracle spells the population again)
    ("In-progress epics (tile, rows and links) count the whole release", "const cyPodFlight = e => cyPh(e) && cyInFlight(e);", "const cyPodFlight = e => cyInFlight(e);"),
    ("Not-started epics due soon count the whole release", "const cyPodNs = e => cyPh(e) && cyNsSoon(e);", "const cyPodNs = e => cyNsSoon(e);"),
    ("the wip tile counts epics planned outside the selected cycles", "p.inProg = p.epics.filter(e => ps.has(e) && cyWipEpic(e));", "p.inProg = p.epics.filter(cyWipEpic);"),
    ("the waiting providers come from the whole release", "const byKey = new Map(M.planned().map(", "const byKey = new Map(M.epics.map("),
    ("a pod takes part in Pods With Uneven Workload with an epic planned outside the cycles", "k.epics.some(e => cyPh(e) && !cyDone(e))", "k.epics.some(e => !cyDone(e))"),
    ("the in-progress link drops the cycle clause", "case \"flightIn\": w = `${CY_FLIGHT} AND ${cyPlan(S, E)}`;", "case \"flightIn\": w = CY_FLIGHT;"),
    ("the not-started link ignores the end of the cycle", "case \"nsSoon\": w = span(win[0], win[1], NS);", "case \"nsSoon\": w = span(A, cyAdd(A, CY.next), NS);"),
    # the weekly caption and the current-week marker
    # the fictitious weeks start on the weekday of the day the suite runs, so a caption that hard-codes one weekday is the right caption on that day; swapping the two names is wrong on every day
    ("the weekly caption swaps its weekdays", "Weeks run ${dayName(wk.ws)} to ${dayName(wk.we)}.", "Weeks run ${dayName(wk.we)} to ${dayName(wk.ws)}."),
    ("the weekly caption names the cycle wrongly", "Epics by planned week in ${esc(c.name)}.${wk", "Epics by planned week in ${esc(c.first)}.${wk"),
    ("the current week is marked one week late", "const cur = sp.ws <= CY.asOf && CY.asOf <= sp.we;", "const cur = sp.ws <= cyAdd(CY.asOf, 7) && cyAdd(CY.asOf, 7) <= sp.we;"),
    ("the current-week row has no aria-current", "' class=\"cycur\" aria-current=\"date\"'", "' class=\"cycur\"'"),
    ("the current-week row has no dot", "'<span class=\"cydot\" aria-hidden=\"true\">●</span> '", "''"),
    ("the current-week row is not bold or tinted", ".cytable tr.cycur th, .cytable tr.cycur td { background:var(--blue-tint); font-weight:700; }", ".cytable tr.cycur th, .cytable tr.cycur td { }"),
    ("the current-week marker shows when the as-of day is outside the week", "const cur = sp.ws <= CY.asOf && CY.asOf <= sp.we;", "const cur = sp.ws <= CY.asOf;"),
    # the page-level weekly table (the independent recount of pod_oracle spells the weeks again)
    ("% Done is computed on Not Done", "pct(dn.length, list.length)", "pct(nd.length, list.length)"),
    ("% Done is computed on the whole Planned of the table, not the week", "pct(dn.length, list.length)", "pct(dn.length, planned.length)"),
    ("% Done is shown under the minimum of 5 planned epics", "list.length >= MIN_N ? pct(dn.length", "list.length >= 1 ? pct(dn.length"),
    ("a week starts one day late (W1 begins on start + 8)", "ws: cyAdd(w[0], 7 * n),", "ws: cyAdd(w[0], 7 * n + 1),"),
    ("a week ends one day early", "we: n === W ? w[1] : cyAdd(w[0], 7 * n + 6)}", "we: n === W ? w[1] : cyAdd(w[0], 7 * n + 5)}"),
    ("Cycle 1 shows a week 7 row", "hi = c.ids.includes(\"2\") ? W : Math.min(6, W);", "hi = c.ids.includes(\"2\") ? W : Math.min(7, W);"),
    ("both cycles show a 13th week (the weeks counted from 91 days)", "return w ? Math.round((utc(w[1]) - utc(w[0]) - 7 * DAY) / DAY / 7) : 0; }", "return w ? Math.ceil((utc(w[1]) - utc(w[0])) / DAY / 7) : 0; }"),
    ("the Before W1 row is never shown", "if (!list.length && sp.label === \"Before W1\") return;", "if (sp.label === \"Before W1\") return;"),
    ("the Before W1 row is shown even when it is empty", "if (!list.length && sp.label === \"Before W1\") return;", ""),
    ("Cycle 2 shows the Before W1 row", "first = c.ids.includes(\"1\"), lo = first ? 1 : 7,", "first = true, lo = c.ids.includes(\"1\") ? 1 : 7,"),
    ("the weekly Result of a finished week ignores the open epics", "sp.we < CY.asOf ? (nd.length ?", "sp.we < CY.asOf ? (false ?"),
    ("an epic's week number is off by one in an opened pod", "const n = Math.floor((CY_DAY(e.due) - CY_DAY(w[0]) - 7) / 7) + 1;", "const n = Math.floor((CY_DAY(e.due) - CY_DAY(w[0]) - 6) / 7) + 1;"),
    ("an opened pod lists the epics of its team instead of its own", "const rows = n.epics.slice().sort(", "const rows = (n.level === \"pod\" ? CYM.byId.get(n.parent) : n).epics.slice().sort("),
    ("an opened pod leaves out its Done epics", "const rows = n.epics.slice().sort(", "const rows = n.epics.filter(e => !cyDone(e)).sort("),
    ("the flags text counts overdue days from the wrong day", "if (cyLate(e)) f.push(`${cyDaysLate(e)} ${cyDaysLate(e) === 1", "if (cyLate(e)) f.push(`${cyDaysLate(e) + 1} ${cyDaysLate(e) === 1"),
    ("the Planned caption loses the after-release-end number", "(after.length ? ` · ${cyNum(after,", "(false ? ` · ${cyNum(after,"),
    ("the after-release-end link finds the wrong epics (a day early)", "case \"after\": { const after = cyNames(s => s.end > E); w = `(duedate > \"${E}\"", "case \"after\": { const after = cyNames(s => s.end > E); w = `(duedate >= \"${E}\""),
    ("a team with no pod rows cannot be opened", "const cyListsEpics = n => n.level === \"pod\" || (n.level === \"team\" && !cyKids(n).length);", "const cyListsEpics = n => n.level === \"pod\";"),
]


MUTANTS += [                                                                           # the owner's rule for the wip tile and its list: status In Progress only, Validation not counted. All show on the Overview tile and its list.
    ("the wip link still carries the Validation clause", "(${arg.map(p => `(${cyPodClause(p)})`).join(\" OR \")}) AND ${CY_WIP_CLAUSE}", "(${arg.map(p => `(${cyPodClause(p)})`).join(\" OR \")}) AND ${CY_FLIGHT}"),
    ("a pod's wip list link still carries the Validation clause", "case \"podWipIn\": w = `${cyPodClause(arg)} AND ${CY_WIP_CLAUSE} AND", "case \"podWipIn\": w = `${cyPodClause(arg)} AND ${CY_FLIGHT} AND"),
    ("the wip sub line counts Validation", "wipEpics: [...new Set(wip.flatMap(p => p.inProg))]", "wipEpics: [...new Set(wip.flatMap(p => p.epics.filter(cyInFlight)))]"),
    ("the overdue link counts the epics with no planned date", "und = !dated && re && hi >= re", "und = re && hi >= re"),
    ("the row links drop the page's Teams filter", '    const href = cyQ("scope", n);', '    const href = jira({projects: [n.project], ...(n.level === "project" ? {} : {teams: new Set([n.team])}), extra: [n.level === "pod" ? podSpellingsClause(n.spellings) : "", cyPodFilterQ()].filter(Boolean).join(" AND ")});'),
    ("the wip list counts Validation", "const n = idle ? p.epics.length : p.inProg.length;", "const n = idle ? p.epics.length : p.epics.filter(cyInFlight).length;"),
    ("the wip threshold is applied with Validation", "const wip = pods.filter(p => p.inProg.length > CY.podWip);", "const wip = pods.filter(p => p.epics.filter(cyInFlight).length > CY.podWip);"),
]
HASHES_MUT = ["r=27.1", "r=27.1&dc=1", "r=27.1&dc=2", "r=27.1&p=CXCO", "r=26.4"]      # both cycles, Cycle 1 only, Cycle 2 only, a one-project view (opened to its teams), and a closed release with no epic in the first seven days (an empty Before W1 row must not show)


@SUITE.test("selftest_cycles_suite_catches_seeded_defects")
def _(t: T):
    src = ctx.template.read_text(encoding="utf-8")
    for i, (what, old, new) in enumerate(MUTANTS):
        if src.count(old) != 1:
            raise kit.Skip(f"the seeding anchor for '{what}' is not in this template exactly once")
        tmp = Path(ctx.dir) / f"cycles_mutant_{i}.html"
        tmp.write_text(src.replace(old, new, 1), encoding="utf-8")
        r = sweep(tmp, kinds=("variant",), hashes=HASHES_MUT)
        caught = sum(r["bad"].values()) + len(r["dom_bad"]) + len(r["pod_bad"])
        t.check(caught > 0, f"the suite did not notice the seeded defect: {what}")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
