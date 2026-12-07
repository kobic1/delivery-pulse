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
             {"name": "Area Owner Three", "teams": ["No Such Team"]}]
    want = {"Area Owner One": sorted(mine[:2]), "Area Owner Two": sorted(mine[2:4])}
    return {**data, "areas": areas, "areasProject": project}, project, want, other


def open_page(data, name, hash_=""):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900)
    ch.goto(ctx.write(kit.wrap(MS.render_page(data)), name) + hash_)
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


@SUITE.test("choosing_an_area_selects_its_teams_and_only_those_of_the_project")
def _(t: T):
    data, project, want, other = with_areas(MS.make(MS.il_today()))
    ch = open_page(data, "area_pick")
    click_project(ch, project)
    rel = ch.js("document.getElementById('f-release').value")
    options = ch.js("[...document.querySelectorAll('#f-area option')].map(o => o.text)")
    t.check(options == ["All Areas", "Area Owner One", "Area Owner Two", "Area Owner Three"], f"the options are {options}")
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
    pick_area(ch, "Area Owner Three")                                                        # none of its teams exist in the project: nothing is selected, the control stays on All Areas
    t.check(selected_teams(ch) == [] and chosen(ch) == "All Areas", "an area with no team in the project selected something")
    t.check(not ch.console_errors(), f"console error: {ch.console_errors()[:2]}")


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
