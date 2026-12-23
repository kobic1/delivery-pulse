#!/usr/bin/env python3
"""The Commitment Type and Status filter of the Cycles section.

Two rows of chips at the top of the section (hash `cm=committed|notset|stretch`, `st=<status>|<status>`): nothing chosen counts every epic, otherwise an epic stays when it has any chosen
Commitment Type AND any chosen status. The choice narrows every tile, table, list and Jira link of the section (the model is filtered once, in cyBuild). The bar is sticky inside the section from
900 px up, so it stays in view while the epic lists are read.

The recount here is independent of the page's filter: it takes the epics the page plans in the selected cycles BEFORE the new filter (CYM.pre) and keeps those whose Commitment Type and status, read
from the baked payload, match the choice. The tiles, the total row of the Projects, Teams and Pods table, the chip counts and the Jira queries behind the numbers are compared with that. (The
pod_oracle recount, which link_cycles runs over many views, knows the filter too: flt_scope.)

    python3 cycles_filter_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jql_eval as J                                                                # noqa: E402
import kit                                                                          # noqa: E402
import link_cycles as LC                                                            # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse Cycles Commitment Type and Status filter")

READ = r"""(() => {
  const M = CYM; if (!M || M.none) return null;
  const bar = document.getElementById('g-cyflt'), cs = getComputedStyle(bar), r = bar.getBoundingClientRect();
  const chips = id => [...document.querySelectorAll('#' + id + ' .chip')].map(b => ({tok: b.dataset.cyf, text: b.textContent.replace(/\s+/g, ' ').trim(), on: b.getAttribute('aria-pressed') === 'true', cls: b.classList.contains('on')}));
  const tile = id => { const t = document.querySelector('#cy-kpis1 [data-kpi="' + id + '"] .v'); return t ? t.textContent.trim() : null; };
  const tf = [...document.querySelectorAll('#cy-ovtable tfoot td')].map(td => td.textContent.trim());
  const win = M.pre.filter(e => e.due && e.due >= M.c.start && e.due <= M.c.end).map(e => e.k);
  return {hash: location.hash, hidden: bar.hidden, pos: cs.position, top: r.top, cssTop: parseFloat(cs.top), h: r.height, cyfh: document.getElementById('cy-sec').style.getPropertyValue('--cyfh'),
    cm: chips('f-cycm'), st: chips('f-cyst'), sum: document.getElementById('cy-fsum').textContent.replace(/\s+/g, ' ').trim(), sumLive: document.getElementById('cy-fsum').getAttribute('role'),
    planned: tile('planned'), done: tile('done'), tf, win, body: document.getElementById('cy-body').textContent.replace(/\s+/g, ' ').trim().slice(0, 300),
    state: {cm: [...state.cyCm], st: [...state.cySt]}, reset: document.getElementById('f-reset').textContent.trim(), cyfhSec: document.getElementById('cy-sec').style.getPropertyValue('--cyfh'),
    q: ['planned', 'done', 'notDone', 'scope'].map(k => [k, (() => { const u = cyQ(k, null, M.c); return u ? decodeURIComponent(u.split('jql=')[1]) : null; })()]),
    groupsPlanned: M.planned().map(e => e.k), pre: M.pre.map(e => e.k)};
})()"""

_pages: dict = {}


def load(frag: str, width: int = 1400):
    if "d" not in _pages:
        data = MS.make(MS.il_today())
        _pages["d"] = (data, ctx.write(kit.fragment_for(data), "cycles_flt"))
    data, url = _pages["d"]
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(width, 900)
    ch.goto(url + "#" + frag)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.3)
    return data, ch.js(READ)


def payload_by_key(data: dict) -> dict:
    return {e["k"]: e for e in data["epics"]}


def keep(data: dict, keys: list, cm: set, st: set) -> list:
    """Independent recount: the epics (by key) with a chosen Commitment Type and a chosen status, from the payload."""
    by = payload_by_key(data)
    cm = set() if len(cm) >= 3 else cm
    return [k for k in keys if (not cm or (by[k].get("c") or "Not Set") in cm) and (not st or by[k]["s"] in st)]


def num(s):
    return int(str(s).replace(",", "")) if s not in (None, "", "–") else None


def tf_nums(r):                                                    # the total row: epics in release, planned, done, not done, overdue, due next 7 days
    return [num(x) for x in r["tf"][1:]]


@SUITE.test("the_bar_is_there_with_all_chips_off_and_counts_equal_the_recount")
def t_default(t: T):
    data, r = load("r=27.1&p=PMN")
    t.check(not r["hidden"], "the filter bar is shown with a window of Cycles")
    t.check("cm=" not in r["hash"] and "st=" not in r["hash"], f"nothing chosen leaves the address alone: {r['hash']}")
    t.check([c["text"].split(" ")[0] for c in r["cm"]] == ["Committed", "Not", "Stretch"], f"Commitment Type chips: {[c['text'] for c in r['cm']]}")
    t.check([c["text"].rsplit(" ", 1)[0] for c in r["st"]] == ["Not Done", "Not Started", "In Progress", "Validation", "Done"], f"Status chips: {[c['text'] for c in r['st']]}")
    t.check(not any(c["on"] for c in r["cm"] + r["st"]), "nothing is pressed with no choice")
    by = payload_by_key(data)
    for c in r["cm"]:
        name = {"Committed": "Committed", "Not": "Not Set", "Stretch": "Stretch"}[c["text"].split(" ")[0]]
        want = sum(1 for k in r["win"] if (by[k].get("c") or "Not Set") == name)
        t.check(num(c["text"].rsplit(" ", 1)[1]) == want, f"{name}: chip {c['text']} want {want}")
    groups = [("Not Started", {"Candidate", "New", "In Definition", "Ready for Dev"}), ("In Progress", {"In Progress"}), ("Validation", {"Validation"}), ("Done", {"Done"})]
    for c, (name, mem) in zip(r["st"][1:], groups):
        want = sum(1 for k in r["win"] if by[k]["s"] in mem)
        t.check(num(c["text"].rsplit(" ", 1)[1]) == want, f"{name}: chip {c['text']} want {want}")
    notdone = sum(1 for k in r["win"] if by[k]["s"] != "Done")
    t.check(num(r["st"][0]["text"].rsplit(" ", 1)[1]) == notdone, f"Not Done preset chip: {r['st'][0]['text']} want {notdone}")
    t.check(r["sum"].startswith(f"All {len(r['win'])} epics planned in"), f"summary: {r['sum']}")
    t.check(num(r["planned"]) == len(r["win"]), f"Planned tile {r['planned']} = {len(r['win'])}")


CASES = [("cm=committed", {"Committed"}, set()), ("cm=stretch|notset", {"Stretch", "Not Set"}, set()), ("st=In%20Progress|Validation", set(), {"In Progress", "Validation"}),
         ("st=Done", set(), {"Done"}), ("cm=committed&st=In%20Progress", {"Committed"}, {"In Progress"}), ("cm=stretch&st=New|Candidate|Ready%20for%20Dev", {"Stretch"}, {"New", "Candidate", "Ready for Dev"})]


@SUITE.test("tiles_total_row_and_queries_follow_the_choice_to_the_recount")
def t_follow(t: T):
    for frag, cm, st in CASES:
        for extra in ("", "&dc=2"):
            data, r = load(f"r=27.1&p=PMN{extra}&{frag}")
            tag = f"#{frag}{extra}"
            want = keep(data, r["win"], cm, st)
            by = payload_by_key(data)
            done = [k for k in want if by[k]["s"] == "Done"]
            t.check(num(r["planned"]) == len(want), f"{tag}: Planned tile {r['planned']} want {len(want)}")
            t.check(num(r["done"]) == len(done), f"{tag}: Done tile {r['done']} want {len(done)}")
            t.check(sorted(r["groupsPlanned"]) == sorted(want), f"{tag}: the planned set is the recount's")
            if r["tf"]:
                nums = tf_nums(r)
                t.check(nums[1] == len(want) and nums[2] == len(done) and nums[3] == len(want) - len(done), f"{tag}: total row planned/done/not done {nums[1:4]} want {[len(want), len(done), len(want) - len(done)]}")
                t.check(nums[0] == len(keep(data, r["pre"], cm, st)), f"{tag}: Epics in Release in the total row {nums[0]}")
            else:
                t.check(not want and "No epics" in r["body"], f"{tag}: no table only when nothing is planned: {len(want)} planned, body {r['body'][:80]}")
            if want:
                t.check(f"Showing {len(want)} of {len(r['win'])} epics" in r["sum"], f"{tag}: summary says it: {r['sum']}")
            universe = [LC.epic_issue(e) for e in data["epics"]]
            for kind, jql in r["q"]:
                if jql is None:
                    t.check(kind != "planned" or not want, f"{tag}: the {kind} link is missing")
                    continue
                got = {i["key"] for i in universe if J.evaluate(J.parse(jql), i)}
                if kind == "planned":
                    t.check(got == set(want), f"{tag}: the Planned query finds {len(got)} epics, the page counts {len(want)}: {sorted(got ^ set(want))[:4]}")
                elif kind == "done":
                    t.check(got == set(done), f"{tag}: the Done query finds {len(got)} epics, want {len(done)}")
                elif kind == "notDone":
                    t.check(got == set(want) - set(done), f"{tag}: the Not Done query finds {len(got)} epics, want {len(want) - len(done)}")


@SUITE.test("clicks_choose_combine_and_clear_and_the_address_follows")
def t_clicks(t: T):
    data, r = load("r=27.1&p=PMN")
    ch = ctx.chrome
    by = payload_by_key(data)
    click = lambda tok: ch.js(f"document.querySelector('#g-cyflt [data-cyf=\"{tok}\"]').click(); 1")
    click("cm:Committed"); time.sleep(0.25)
    r1 = ch.js(READ)
    t.check("cm=committed" in r1["hash"] and r1["state"]["cm"] == ["Committed"] and r1["cm"][0]["on"] and not r1["cm"][1]["on"], f"Committed: {r1['hash']} {r1['cm'][:2]}")
    t.check(num(r1["planned"]) == len(keep(data, r["win"], {"Committed"}, set())), f"Committed narrows Planned: {r1['planned']}")
    t.check("Reset Filters (" in r1["reset"], f"Reset Filters counts the choice: {r1['reset']}")
    click("cm:Stretch"); time.sleep(0.25)
    r2 = ch.js(READ)
    t.check("cm=committed%7Cstretch" in r2["hash"] or "cm=committed|stretch" in r2["hash"], f"two types: {r2['hash']}")
    click("cm:Not Set"); time.sleep(0.25)
    r3 = ch.js(READ)
    t.check("cm=" not in r3["hash"] and not any(c["on"] for c in r3["cm"]) and r3["state"]["cm"] == [], f"all three types chosen is no filter: {r3['hash']} {r3['state']}")
    click("st:~open"); time.sleep(0.25)
    r4 = ch.js(READ)
    nd = {s for s in {by[k]["s"] for k in r["win"]} if s != "Done"}
    t.check(set(r4["state"]["st"]) == nd and r4["st"][0]["on"], f"Not Done chooses every status but Done: {r4['state']['st']}")
    t.check(num(r4["done"]) == 0 and num(r4["planned"]) == sum(1 for k in r["win"] if by[k]["s"] != "Done"), f"Not Done: Done tile {r4['done']}, Planned {r4['planned']}")
    t.check(r4["hash"].index("st=") > 0 and "Done" not in urllib.parse.unquote(r4["hash"].split("st=")[1]).split("&")[0], f"address: {r4['hash']}")
    click("st:~In Progress"); time.sleep(0.25)
    r5 = ch.js(READ)
    t.check("In Progress" not in r5["state"]["st"] and not r5["st"][0]["on"], f"a status chip toggles off and the preset no longer matches: {r5['state']['st']}")
    click("st:~open"); time.sleep(0.2); click("st:~open"); time.sleep(0.25)
    r6 = ch.js(READ)
    t.check(r6["state"]["st"] == [] and "st=" not in r6["hash"], f"the preset clicked twice clears: {r6['state']}")
    click("cm:Committed"); click("st:~In Progress"); time.sleep(0.3)
    ch.js("document.querySelector('#g-cyflt [data-cyf=\"all\"]').click(); 1"); time.sleep(0.3)
    r7 = ch.js(READ)
    t.check(r7["state"] == {"cm": [], "st": []} and "cm=" not in r7["hash"] and "st=" not in r7["hash"] and r7["reset"] == r["reset"], f"Clear Filters clears both rows: {r7['state']} {r7['reset']}")
    click("cm:Stretch"); click("st:~Not Started"); time.sleep(0.3)
    ch.js("document.getElementById('f-reset').click(); 1"); time.sleep(0.4)
    r8 = ch.js(READ)
    t.check(r8["state"] == {"cm": [], "st": []} and "cm=" not in r8["hash"], f"Reset Filters clears the choice: {r8['state']}")
    t.check(not ch.console_errors(), f"no errors: {ch.console_errors()[:2]}")


@SUITE.test("the_status_groups_choose_the_members_and_show_pressed_only_when_all_are_chosen")
def t_presets(t: T):
    data, r = load("r=27.1&p=PMN")
    ch = ctx.chrome
    by = payload_by_key(data)
    click = lambda tok: ch.js(f"document.querySelector('#g-cyflt [data-cyf=\"{tok}\"]').click(); 1")
    click("st:~Not Started"); time.sleep(0.25)
    r4 = ch.js(READ)
    members = {"Candidate", "New", "In Definition", "Ready for Dev"} & {by[k]["s"] for k in r["win"]}
    t.check(set(r4["state"]["st"]) == members and r4["st"][1]["on"], f"Not Started chooses the pre-start statuses present: {r4['state']['st']} want {sorted(members)}")
    t.check(num(r4["planned"]) == sum(1 for k in r["win"] if by[k]["s"] in members), f"Not Started narrows Planned: {r4['planned']}")
    click("st:~Validation"); click("st:~In Progress"); time.sleep(0.25)
    r5 = ch.js(READ)
    nd = {s for s in {by[k]["s"] for k in r["win"]} if s != "Done"}
    t.check(set(r5["state"]["st"]) == nd and r5["st"][0]["on"] and all(c["on"] for c in r5["st"][1:4]), f"the three groups together equal Not Done and the preset shows pressed: {r5['state']['st']}")
    click("st:~Not Started"); time.sleep(0.25)
    r6 = ch.js(READ)
    t.check(not r6["st"][1]["on"] and not r6["st"][0]["on"] and r6["st"][2]["on"], f"a group taken off clears the preset only: {[c['on'] for c in r6['st']]}")
    t.check(not ch.console_errors(), f"no errors: {ch.console_errors()[:2]}")


@SUITE.test("the_address_round_trips_and_a_bad_value_is_ignored")
def t_hash(t: T):
    _, r = load("r=27.1&p=PMN&cm=stretch&st=In%20Progress|New")
    t.check(r["state"]["cm"] == ["Stretch"] and sorted(r["state"]["st"]) == ["In Progress", "New"], f"read: {r['state']}")
    t.check("cm=stretch" in r["hash"] and "st=New%7CIn+Progress" in r["hash"].replace("%20", "+"), f"written in workflow order: {r['hash']}")
    _, r = load("r=27.1&p=PMN&cm=committed|notset|stretch&st=Bogus")
    t.check(r["state"] == {"cm": [], "st": []}, f"all three types and an unknown status read as no filter: {r['state']}")
    _, r = load("r=27.1&p=PMN&cm=nope&st=")
    t.check(r["state"] == {"cm": [], "st": []}, f"an unknown type is ignored: {r['state']}")


@SUITE.test("a_choice_with_no_epic_says_so_and_offers_to_clear")
def t_empty(t: T):
    data, r = load("r=27.1&p=PMN")
    by = payload_by_key(data)
    seen = {((by[k].get("c") or "Not Set"), by[k]["s"]) for k in r["win"]}
    pick = next(((c, s) for c in ("Not Set", "Committed", "Stretch") for s in ("Done", "Validation", "Candidate", "New") if (c, s) not in seen), None)
    t.check(pick is not None, "the fixture has a type and status pair with no planned epic")
    tok = {"Committed": "committed", "Not Set": "notset", "Stretch": "stretch"}[pick[0]]
    _, r = load(f"r=27.1&p=PMN&cm={tok}&st={urllib.parse.quote(pick[1])}")
    t.check(num(r["planned"]) in (0, None) or "No epics planned" in r["body"], f"nothing planned for {pick}: Planned {r['planned']}, body {r['body'][:120]}")
    ch = ctx.chrome
    has = ch.js("!!document.querySelector('#cy-sec [data-cyf=\"all\"]')")
    t.check(has, "a Clear Filters button is on the page")
    t.check(not ch.console_errors(), f"no errors: {ch.console_errors()[:2]}")


@SUITE.test("the_bar_is_sticky_inside_the_section_on_a_wide_window_and_plain_on_a_narrow_one")
def t_sticky(t: T):
    _, r = load("r=27.1&p=PMN&cm=committed")
    ch = ctx.chrome
    t.check(r["pos"] == "sticky" and r["cyfh"].endswith("px") and float(r["cyfh"][:-2]) > r["h"], f"wide: position {r['pos']}, --cyfh {r['cyfh']}, height {r['h']}")
    ch.js("document.getElementById('cy-ovtable').scrollIntoView({block: 'center'}); window.scrollBy(0, 200); 1"); time.sleep(0.4)
    r2 = ch.js(READ)
    t.check(abs(r2["top"] - r2["cssTop"]) <= 2 and r2["top"] > 0, f"scrolled into the epic table the bar sits at its sticky offset: top {r2['top']}, offset {r2['cssTop']}")
    ch.js("document.getElementById('cy-sec').nextElementSibling.scrollIntoView(); window.scrollBy(0, 400); 1"); time.sleep(0.4)
    r3 = ch.js(READ)
    t.check(r3["top"] < 0, f"after the section ends the bar has left with it: top {r3['top']}")
    _, r4 = load("r=27.1&p=PMN&cm=committed", width=700)
    t.check(r4["pos"] != "sticky" and r4["cyfh"] in ("0px", ""), f"narrow: position {r4['pos']}, --cyfh {r4['cyfh']}")
    boxes = ch.js("[...document.querySelectorAll('#cy-sec .tablewrap.freeze')].map(b => parseFloat(getComputedStyle(b).maxHeight))")
    t.check(all(b > 0 for b in boxes), f"the table boxes keep a height: {boxes}")


def _mutated_page(old: str, new: str) -> str:
    src = ctx.template.read_text(encoding="utf-8")
    assert src.count(old) == 1, old
    tmp = Path(ctx.dir) / "flt_tpl.html"
    tmp.write_text(src.replace(old, new), encoding="utf-8")
    data = MS.make(MS.il_today())
    return ctx.write(MS.render_page(data, tmp), "cycles_flt_mut"), data


@SUITE.test("selftest_the_check_fails_when_the_links_leave_the_choice_out")
def t_selftest_links(t: T):
    url, data = _mutated_page("[cyNodeClause(g), cyPodFilterQ(), cyFltQ(), w]", "[cyNodeClause(g), cyPodFilterQ(), w]")
    ch = ctx.chrome
    ch.viewport(1400, 900)
    ch.goto(url + "#r=27.1&p=PMN&cm=committed&st=In%20Progress")
    kit.wait_ready(ch)
    time.sleep(0.3)
    r = ch.js(READ)
    want = keep(data, r["win"], {"Committed"}, {"In Progress"})
    universe = [LC.epic_issue(e) for e in data["epics"]]
    jql = dict(r["q"])["planned"]
    got = {i["key"] for i in universe if J.evaluate(J.parse(jql), i)}
    t.check(got != set(want), "a link without the choice finds more epics than the page counts, and the recount sees it")


@SUITE.test("selftest_the_check_fails_when_the_page_ignores_the_status_choice")
def t_selftest_page(t: T):
    url, data = _mutated_page("const cyStPass = e => !cyStOn() || state.cySt.has(e.s);", "const cyStPass = e => true;")
    ch = ctx.chrome
    ch.viewport(1400, 900)
    ch.goto(url + "#r=27.1&p=PMN&st=Done")
    kit.wait_ready(ch)
    time.sleep(0.3)
    r = ch.js(READ)
    want = keep(data, r["win"], set(), {"Done"})
    t.check(num(r["planned"]) != len(want), f"a page that ignores the status shows {r['planned']}, the recount says {len(want)}")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__.split("\n")[0]))
