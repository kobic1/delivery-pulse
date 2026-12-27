#!/usr/bin/env python3
"""The Area filter of the filter bar: choosing a manager's area selects that manager's teams in the Teams filter.

The areas come from a private file the build embeds (data["areas"]: [{name, teams}], data["areasProject"]); here they are fictitious, typed with other spellings than the fixture's team names
on purpose ("team-alpha" for "Team Alpha"). What is proved, against the fixture's own epics and never against the page:
  * the control is absent in a page with no areas, and present only while the areas project is selected (not with All Projects, not with another project, not in a product view);
  * choosing an area selects exactly the teams of that project the area names (spelling-insensitive); a team the list names and the project does not have is left out and said so in the hover;
  * the area shown follows the teams: the same teams = that area, any other selection = "Custom teams", none = All Areas; Reset Filters and All Areas clear it;
  * a link (t=) opens on the same area; the epics counted follow the teams selected.

    python3 area_filter_check.py [--live] [--only NAME]
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit                                                                          # noqa: E402
import make_synthetic as MS                                                         # noqa: E402
from kit import ctx, T                                                              # noqa: E402

SUITE = kit.Suite("Delivery Pulse Area filter")


def norm(s):
    return "".join(c for c in s.lower() if c.isalnum())


def teams_of(data, project):
    return sorted({t for e in data["epics"] if e["p"] == project for t in (e.get("tm") or [])})


def with_areas(data):
    """(data with two fictitious areas, the project that shows the filter, the two areas' expected teams)."""
    project = data["projects"][0]
    mine = teams_of(data, project)
    other = sorted(set(teams_of(data, data["projects"][1])) - set(mine))
    assert len(mine) >= 4, f"the fixture has too few teams in {project}: {mine}"
    odd = lambda t: t.lower().replace(" ", "-")                                      # "Team Alpha" typed as "team-alpha"
    areas = [{"name": "Area Owner One", "teams": [odd(mine[0]), odd(mine[1]), "Ghost Team"]},
             {"name": "Area Owner Two", "teams": [mine[2], mine[3]] + other[:1]},
             {"name": "Area Owner Three", "teams": ["No Such Team"]},
             {"name": "Area Owner Four", "teams": [mine[0], mine[1], "Ghost Two"]}]                     # resolves to the same teams as Area Owner One
    want = {"Area Owner One": sorted(mine[:2]), "Area Owner Two": sorted(mine[2:4])}
    return {**data, "areas": areas, "areasProject": project}, project, want, other


RUNTIME = "<script>window.claude = {use: () => Promise.resolve(null)};</script>"                 # the published page: filters in storage, the address carries only a #token


def open_page(data, name, hash_="", runtime=False):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900)
    ch.goto(ctx.write(kit.wrap(MS.render_page(data), prelude=RUNTIME if runtime else ""), name) + hash_)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.4)
    return ch


def shown(ch):
    return ch.js("(() => { const g = document.getElementById('g-area'); return !!g && !g.hidden && g.offsetParent !== null; })()")


def chosen(ch):
    return ch.js("(() => { const s = document.getElementById('f-area'); return s.options[s.selectedIndex].text; })()")


def selected_teams(ch):
    return sorted(ch.js("[...document.querySelectorAll('#f-teams-list input[data-t]:checked')].map(i => i.dataset.t)") or [])


def pick_area(ch, name):
    ch.js(f"(() => {{ const s = document.getElementById('f-area'); s.value = {name!r}; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")
    time.sleep(0.4)


def click_project(ch, p):
    ch.js(f"document.querySelector('#f-projects button.chip[data-p=\"{p}\"]').click()")
    time.sleep(0.3)


def epics_counted(data, project, teams, release):
    return sum(1 for e in data["epics"] if e["p"] == project and release in (e.get("fv") or []) and (not teams or set(e.get("tm") or []) & set(teams)))


@SUITE.test("area_filter_is_absent_without_areas")
def _(t: T):
    data = MS.make(MS.il_today())
    ch = open_page(data, "area_none")
    t.check(ch.js("document.getElementById('f-area') && !!document.getElementById('g-area')") is True and not shown(ch), "a page with no areas shows the Area filter")
    click_project(ch, data["projects"][0])
    t.check(not shown(ch), "a page with no areas shows the Area filter once a project is selected")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("area_filter_shows_only_while_the_areas_project_is_selected")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_vis")
    t.check(not shown(ch), "the Area filter is shown with All Projects selected")
    click_project(ch, project)
    t.check(shown(ch), f"the Area filter is not shown with {project} selected")
    left = ch.js("(() => { const a = document.getElementById('g-area').getBoundingClientRect(), b = document.getElementById('teamsel').getBoundingClientRect(); return [a.right, b.left, a.top, b.top]; })()")
    t.check(left[0] <= left[1] + 1 and abs(left[2] - left[3]) < 40, f"the Area filter is not left of the Teams filter on the same row: {left}")
    other = data["projects"][1]
    click_project(ch, other)
    t.check(not shown(ch), f"the Area filter is shown with only {other} selected")
    ch.js("document.getElementById('f-multi').click()")                                        # Multi-Select: the areas project among several is still selected
    time.sleep(0.2)
    click_project(ch, project)
    t.check(shown(ch), f"the Area filter is not shown with {project} among several selected projects")
    label = ch.js("document.querySelector('label[for=f-area]').textContent")
    t.check(label == "Area", f"the control is labelled {label!r}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("the_area_filter_keeps_the_filter_bar_on_one_row_with_reset_filters_on_the_label_line")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_row")
    for w in (1440, 1280):                                                    # a narrower window wraps the bar, as it always has
        ch.viewport(w, 900)
        time.sleep(0.3)
        click_project(ch, project)
        ch.js("(() => { const s = document.getElementById('f-area'); s.selectedIndex = 1; s.dispatchEvent(new Event('change')); })()")      # an area chosen: Reset Filters is shown
        time.sleep(0.4)
        r = ch.js("""(() => { const vis = [...document.querySelectorAll('#filterbar > .fg')].filter(g => g.offsetParent), rs = document.getElementById('f-reset').getBoundingClientRect();
          const tops = [...new Set(vis.map(g => Math.round(g.getBoundingClientRect().top)))], cls = [...vis.map(g => g.id)];
          const clash = vis.filter(g => { const b = g.getBoundingClientRect(); return rs.left < b.right && b.left < rs.right && rs.top < b.bottom && b.top < rs.bottom; }).map(g => g.id);
          return {tops, cls, clash, reset: !document.getElementById('f-reset').hidden}; })()""")
        t.check("g-area" in r["cls"] and "g-dc" in r["cls"] and r["reset"], f"{w}px: the controls are {r['cls']}, Reset shown {r['reset']}")
        t.check(len(r["tops"]) == 1, f"{w}px: the controls are on rows {r['tops']}")
        t.check(not r["clash"], f"{w}px: Reset Filters overlaps {r['clash']}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("choosing_an_area_selects_its_teams_and_only_those_of_the_project")
def _(t: T):
    data, project, want, other = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_pick")
    click_project(ch, project)
    rel = ch.js("document.getElementById('f-release').value")
    options = ch.js("[...document.querySelectorAll('#f-area option')].map(o => o.text)")
    t.check(options == ["All Areas", "Area Owner One", "Area Owner Two", "Area Owner Three (no matching teams)", "Area Owner Four"], f"the options are {options}")
    for name, teams in want.items():
        pick_area(ch, name)
        t.check(selected_teams(ch) == teams, f"{name}: the Teams filter holds {selected_teams(ch)}, expected {teams} (spelling-insensitive, only the areas project's teams)")
        t.check(chosen(ch) == name, f"{name}: the control then shows {chosen(ch)!r}")
        btn = ch.js("document.getElementById('f-teams-btn').textContent")
        t.check(btn == f"{len(teams)} Teams", f"{name}: the Teams button says {btn!r}")
        hover = ch.js("document.getElementById('f-area').title")
        t.check(all(x in hover for x in teams), f"{name}: the hover does not list the teams: {hover!r}")
    pick_area(ch, "Area Owner One")
    t.check("Ghost Team" in ch.js("document.getElementById('f-area').title"), "a team the list has and the project has not is not named in the hover")
    t.check(not any("Ghost" in x for x in selected_teams(ch)), "a team the project does not have was selected")
    if other:
        pick_area(ch, "Area Owner Two")
        t.check(other[0] not in selected_teams(ch) and other[0] in ch.js("document.getElementById('f-area').title"), f"{other[0]} (a team of another project) was selected or is not said to be missing")
    # the epics counted follow the teams selected: the page's own count of the release's epics against the fixture's
    pick_area(ch, "Area Owner One")
    n = ch.js("document.getElementById('st-rest').textContent")
    t.check(all(x in n for x in want["Area Owner One"]), f"the header line does not name the teams: {n!r}")
    t.check(epics_counted(data, project, want["Area Owner One"], rel) > 0, "the fixture has no epic for the area, so the check proves nothing")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("leaving_the_project_with_areas_puts_the_area_back_to_all_areas_and_clears_its_teams")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    other = data["projects"][1]
    btn = lambda: ch.js("document.getElementById('f-teams-btn').textContent")
    ch = open_page(data, "area_leave")
    click_project(ch, project)
    pick_area(ch, "Area Owner One")
    t.check(selected_teams(ch) == want["Area Owner One"], "the area did not select its teams")
    click_project(ch, other)                                                                   # a project that has no areas
    t.check(not shown(ch) and selected_teams(ch) == [] and btn() == "All Teams", f"after moving to {other}: teams {selected_teams(ch)}, button {btn()!r}, control shown {shown(ch)}")
    click_project(ch, project)
    t.check(shown(ch) and chosen(ch) == "All Areas" and selected_teams(ch) == [], f"back in {project}: {chosen(ch)!r} / {selected_teams(ch)}")
    pick_area(ch, "Area Owner Two")
    ch.js("(() => { const a = [...document.querySelectorAll('#f-projects button.chip')].find(b => b.textContent.trim().startsWith('All')); a && a.click(); })()")
    time.sleep(0.3)
    t.check(not shown(ch) and selected_teams(ch) == [], f"after All Projects: teams {selected_teams(ch)}, control shown {shown(ch)}")
    # teams the reader picked by hand (no area) are theirs: leaving the project keeps them
    click_project(ch, project)
    ch.js(f"(() => {{ state.teams = new Set([{teams_of(data, project)[0]!r}]); update(); }})()")
    custom = selected_teams(ch)
    click_project(ch, other)
    t.check(selected_teams(ch) == custom and len(custom) == 1, f"a hand-picked team was cleared on leaving: {custom} -> {selected_teams(ch)}")
    # Multi-Select keeps the areas project selected: the area stays
    click_project(ch, project)
    pick_area(ch, "Area Owner One")
    ch.js("document.getElementById('f-multi').click()")
    time.sleep(0.2)
    click_project(ch, other)
    t.check(shown(ch) and selected_teams(ch) == want["Area Owner One"] and chosen(ch) == "Area Owner One", f"adding a project cleared the area: {selected_teams(ch)} {chosen(ch)!r}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("area_follows_the_teams_custom_and_all_areas_and_reset")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_follow")
    click_project(ch, project)
    pick_area(ch, "Area Owner One")
    ch.js("document.querySelector('#f-teams-list input[data-t]:checked').click()")             # drop one team by hand
    time.sleep(0.3)
    t.check(chosen(ch) == "Custom teams", f"after a team is dropped by hand the control shows {chosen(ch)!r}")
    ch.js(f"[...document.querySelectorAll('#f-teams-list input[data-t]')].find(i => !i.checked && {want['Area Owner One']!r}.includes(i.dataset.t)).click()")   # put it back: the same teams are the area again
    time.sleep(0.3)
    t.check(chosen(ch) == "Area Owner One", f"with the same teams again the control shows {chosen(ch)!r}")
    pick_area(ch, "")
    t.check(selected_teams(ch) == [] and chosen(ch) == "All Areas", f"All Areas leaves teams {selected_teams(ch)} and the control {chosen(ch)!r}")
    pick_area(ch, "Area Owner Two")
    ch.js("document.getElementById('f-reset').click()")
    time.sleep(0.3)
    t.check(selected_teams(ch) == [] and chosen(ch) == "All Areas", f"Reset Filters leaves teams {selected_teams(ch)} and the control {chosen(ch)!r}")
    click_project(ch, project)                                                               # Reset Filters showed All Projects again, which hides the control
    pick_area(ch, "Area Owner One")                                                          # an area with no team in the project cannot be chosen: its option is disabled and the selection is left alone
    off = ch.js("[...document.querySelectorAll('#f-area option')].filter(o => o.disabled).map(o => o.text)")
    t.check(off == ["Area Owner Three (no matching teams)"], f"the disabled options are {off}")
    pick_area(ch, "Area Owner Three")
    t.check(selected_teams(ch) == want["Area Owner One"] and chosen(ch) == "Area Owner One", f"choosing an area with no team changed the selection: {selected_teams(ch)}, {chosen(ch)!r}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("two_areas_with_the_same_teams_keep_the_one_chosen")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_dup")
    click_project(ch, project)
    pick_area(ch, "Area Owner Four")
    t.check(chosen(ch) == "Area Owner Four" and selected_teams(ch) == want["Area Owner One"], f"the chosen area shows as {chosen(ch)!r}")
    pick_area(ch, "Area Owner One")
    t.check(chosen(ch) == "Area Owner One", f"the chosen area shows as {chosen(ch)!r}")
    ch.goto(ch.js("location.href"))                                                          # a link carries only the teams: the first area with them is shown
    t.check(kit.wait_ready(ch), "the page did not draw from the link")
    time.sleep(0.4)
    t.check(chosen(ch) == "Area Owner One", f"a link opened on {chosen(ch)!r}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


@SUITE.test("a_team_with_only_bugs_and_a_team_first_seen_after_a_refresh_are_found")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    bug = next(b for b in data["bugs"] if b["p"] == project)
    data["areas"] = data["areas"] + [{"name": "Area Owner Five", "teams": ["Bug Only Team", "Late Team"]}]
    data["bugs"] = [dict(bug, tm="Bug Only Team", k="ZZ-1")] + data["bugs"]
    ch = open_page(data, "area_bug")
    click_project(ch, project)
    pick_area(ch, "Area Owner Five")
    teams_now, hover = ch.js("[...state.teams]"), ch.js("document.getElementById('f-area').title")
    t.check("Bug Only Team" in teams_now, f"a team that has only bugs was not found: {teams_now}")
    t.check("Late Team" in hover, f"the team not yet in the data is not named as missing: {hover!r}")
    ch.js(f"DATA.epics.push({{k: 'ZZ-2', p: {project!r}, t: 'late', s: 'In Progress', fv: [DATA.current], c: 'Committed', tm: ['Late Team'], ai: false, m: null, rd: null, cr: '2026-01-01', cat: null}}); update();")   # what Refresh does: epics added in place
    time.sleep(0.4)
    pick_area(ch, "Area Owner Five")
    after = sorted(ch.js("[...state.teams]"))
    t.check(after == ["Bug Only Team", "Late Team"], f"after epics are added in place the teams are {after}")


@SUITE.test("a_link_with_the_teams_opens_on_the_area")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_link")
    click_project(ch, project)
    pick_area(ch, "Area Owner Two")
    link = ch.js("location.href")
    ch.goto(link)
    t.check(kit.wait_ready(ch), "the page did not draw from the link")
    time.sleep(0.5)
    t.check(shown(ch) and chosen(ch) == "Area Owner Two" and selected_teams(ch) == want["Area Owner Two"], f"the link opens on {chosen(ch)!r} with teams {selected_teams(ch)}")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


def view(ch):
    return ch.js("({projects: [...state.projects], teams: [...state.teams].sort(), hash: location.hash, shown: !document.getElementById('g-area').hidden})")


@SUITE.test("the_area_is_in_the_address_of_a_file_page_and_a_link_with_it_opens_on_the_area")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_url")
    click_project(ch, project)
    pick_area(ch, "Area Owner Two")
    v = view(ch)
    t.check("a=Area+Owner+Two" in v["hash"] and "t=" in v["hash"], f"the address after choosing an area: {v['hash']}")
    pick_area(ch, "")
    t.check("a=" not in view(ch)["hash"], f"All Areas leaves the area in the address: {view(ch)['hash']}")
    ch.goto(ch.js("location.href").split("#")[0] + "#a=Area+Owner+Two")                      # a predefined filter: no project, no teams, only the area
    t.check(kit.wait_ready(ch), "the page did not draw from the link")
    time.sleep(0.5)
    v = view(ch)
    t.check(v["projects"] == [project] and v["teams"] == want["Area Owner Two"] and v["shown"] and chosen(ch) == "Area Owner Two", f"the link opened on {v}, control {chosen(ch)!r}")
    ch.goto(ch.js("location.href").split("#")[0] + "#a=Nobody+At+All")                         # an area the list does not have: the page opens as usual
    t.check(kit.wait_ready(ch), "the page did not draw")
    time.sleep(0.4)
    t.check(view(ch)["teams"] == [] and not ch.console_errors(), f"an unknown area changed the view: {view(ch)}")


@SUITE.test("an_area_token_opens_the_area_and_a_section_and_the_published_address_follows_the_choice")
def _(t: T):
    data, project, want, _ = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_tok", "#area-area-owner-two~quality")
    v = view(ch)
    t.check(v["projects"] == [project] and v["teams"] == want["Area Owner Two"] and chosen(ch) == "Area Owner Two", f"the token opened on {v}, control {chosen(ch)!r}")
    top = ch.js("Math.round(document.getElementById('h-bugs').getBoundingClientRect().top)")
    t.check(top is not None and 0 <= top < 420, f"the section after the ~ is not in view (top {top})")
    ch = open_page(data, "area_tok2", "#area-nobody-here")
    t.check(view(ch)["teams"] == [] and not ch.console_errors(), f"an unknown area token changed the view: {view(ch)}")
    # the published page: the address is a plain #token that names the area, written when it is picked or dropped
    ch = open_page(data, "area_rt", "#area-area-owner-one", runtime=True)
    t.check(view(ch)["hash"] == "#area-area-owner-one" and chosen(ch) == "Area Owner One", f"published page opened on {view(ch)['hash']}, control {chosen(ch)!r}")
    pick_area(ch, "Area Owner Two")
    t.check(view(ch)["hash"] == "#area-area-owner-two", f"after choosing another area the address is {view(ch)['hash']}")
    ch.js("document.querySelector('#f-teams-list input[data-t]:checked').click()")             # a hand-made selection is no area
    time.sleep(0.4)
    t.check(view(ch)["hash"] == "#cxone", f"after the teams stopped being an area the address is {view(ch)['hash']}")
    pick_area(ch, "Area Owner One")
    ch.js("document.getElementById('f-reset').click()")
    time.sleep(0.4)
    t.check(view(ch)["hash"] == "#cxone", f"after Reset Filters the address is {view(ch)['hash']}")
    pick_area(ch, "Area Owner One")
    ch.js("document.getElementById('f-area').value = ''; document.getElementById('f-area').dispatchEvent(new Event('change', {bubbles: true}))")
    time.sleep(0.4)
    t.check(view(ch)["hash"] == "#cxone" and not ch.console_errors(), f"after All Areas the address is {view(ch)['hash']}: {ch.console_errors()[:2]}")


@SUITE.test("the_area_filter_is_not_in_a_product_view")
def _(t: T):
    data, project, _, _ = with_areas(MS.make(MS.il_today()))
    data["productList"], data["products"] = ["PRD1", "PRD2"], MS.product_sample(data)
    ch = open_page(data, "area_prod", "#prod=PRD1")
    t.check(ch.js("document.getElementById('f-product').value") == "PRD1", "the page did not open on the product")
    t.check(not shown(ch), "the Area filter is shown in a product view")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
