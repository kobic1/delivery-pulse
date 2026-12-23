"""Delivery Pulse: the wording of every "How this is calculated" disclosure that must stay true.

Static checks on program_dashboard/dashboard.template.html (no browser, no network). The copy of a disclosure is one `howBody({id: ..., bl, defs, left, know, more})`
call at the function that draws it; these tests read those calls. They catch the drift that used to be silent: a text that still says "read when the dashboard is
built" for data that Refresh updates, a "key list" claim for links that are queries, a field id or an ISO date in reader text, a bottom line that grew into a paragraph.
Synthetic strings only; nothing here names a real issue, team or pod.
"""
import re
from pathlib import Path

import pytest

TEMPLATE = (Path(__file__).resolve().parent.parent / "program_dashboard" / "dashboard.template.html").read_text(encoding="utf-8")
BL_MAX_WORDS = 40                 # a bottom line is one or two sentences: why you would open the disclosure
SHORT_MAX_WORDS = 20              # the always-visible line under a chart


def _skip_template(s: str, i: int) -> int:
    """i is just after an opening backtick: the index just after its closing backtick (handles ${ ... } with nested strings and templates)."""
    while i < len(s):
        c = s[i]
        if c == "`":
            return i + 1
        if c == "$" and s[i + 1:i + 2] == "{":
            i = _skip_braces(s, i + 2)
            continue
        i += 1
    raise AssertionError("unterminated template literal")


def _skip_braces(s: str, i: int) -> int:
    """i is just after '${' or '{': the index just after the matching '}'."""
    depth = 1
    while i < len(s) and depth:
        c = s[i]
        if c in "\"'":
            j = i + 1
            while s[j] != c:
                j += 2 if s[j] == "\\" else 1
            i = j + 1
            continue
        if c == "`":
            i = _skip_template(s, i + 1)
            continue
        depth += c == "{"
        depth -= c == "}"
        i += 1
    return i


def _call_end(s: str, i: int) -> int:
    """i is just after 'howBody(': the index of the matching ')'."""
    depth = 1
    while i < len(s):
        c = s[i]
        if c in "\"'":
            j = i + 1
            while s[j] != c:
                j += 2 if s[j] == "\\" else 1
            i = j + 1
            continue
        if c == "`":
            i = _skip_template(s, i + 1)
            continue
        depth += c == "("
        depth -= c == ")"
        if depth == 0:
            return i
        i += 1
    raise AssertionError("unterminated howBody call")


def blocks() -> dict:
    """id -> the source text of its howBody({...}) call (the helper's own definition is skipped)."""
    out = {}
    for m in re.finditer(r"howBody\(\{id: \"([a-z-]+)\"", TEMPLATE):
        out[m.group(1)] = TEMPLATE[m.start():_call_end(TEMPLATE, m.start() + len("howBody("))]
    return out


def strip_expressions(s: str) -> str:
    """The reader text of a block: every ${...} expression removed (the code in it is not copy)."""
    out, i = [], 0
    while i < len(s):
        if s[i] == "$" and s[i + 1:i + 2] == "{":
            i = _skip_braces(s, i + 2)
            out.append("X")
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def literal(block: str, key: str):
    m = re.search(rf"\n\s+{key}: `", block)
    if not m:
        return None
    end = _skip_template(block, m.end())
    return block[m.end():end - 1]


BLOCKS = blocks()
EXPECTED_IDS = {"cy", "bu", "eff", "ai", "pr", "trend", "ch-delivery", "ch-cycle", "ch-ai", "ch-nfr", "ch-capab", "capz", "bug", "cfb", "dep", "cap", "cx", "nfr", "attn", "page", "sec"}


def test_every_disclosure_is_written_by_the_one_helper_with_a_unique_id():
    assert set(BLOCKS) == EXPECTED_IDS, set(BLOCKS) ^ EXPECTED_IDS
    assert len(re.findall(r"howBody\(\{id:", TEMPLATE)) == len(EXPECTED_IDS)             # no id used twice
    assert 'id="${id}-more"' in TEMPLATE and "<summary>More detail</summary>" in TEMPLATE


def test_the_page_has_the_css_the_layout_needs():
    for rule in ("details.vd ul.dl", "details.vd .bl", "details.vd .lf", "details.vd details.more"):
        assert rule in TEMPLATE, rule


@pytest.mark.parametrize("id_", sorted(EXPECTED_IDS - {"ch-delivery", "ch-cycle", "ch-ai", "ch-nfr", "ch-capab"}))
def test_a_bottom_line_of_at_most_forty_words_opens_every_section_disclosure(id_):
    bl = literal(BLOCKS[id_], "bl")
    assert bl, f"{id_} has no bottom line"
    words = len(strip_expressions(bl).split())
    assert words <= BL_MAX_WORDS, f"{id_}: bottom line has {words} words"
    assert bl.startswith("Use this to ") or id_ == "page", f"{id_}: a bottom line says why you open it"


def test_a_chart_footer_has_a_short_line_and_definitions_but_no_second_bottom_line():
    for m in re.finditer(r"return \{svg: s, (?:rows, )?short: `([^`]*)`, how: howBody\(\{id: \"(ch-[a-z]+)\"", TEMPLATE):
        assert len(m.group(1).split()) <= SHORT_MAX_WORDS, m.group(2)
        assert "bl:" not in BLOCKS[m.group(2)]
    assert re.search(r'chartFoot\("capab", `[^`]*`, howBody\(\{id: "ch-capab"', TEMPLATE)


def test_reader_text_has_no_field_ids_no_project_count_no_internal_names_and_no_iso_dates():
    for id_, b in BLOCKS.items():
        t = strip_expressions(b)
        assert "customfield_" not in t and "cf[" not in t, id_
        for bad in ("seven projects", "six projects", "release train", "Program Intelligence Agent", "build values", "both ends included", "the dashboard's", "Field ids"):
            assert bad not in t, (id_, bad)
        dates = re.findall(r"\b20\d\d-\d\d(?:-\d\d)?\b", t.replace("from 2025-06 to", ""))      # the holiday list coverage is the one range that is wanted
        assert not dates, (id_, dates)


def test_the_page_footer_no_longer_cites_the_agent_or_describes_cycles_wrongly():
    assert "Definitions follow the Program Intelligence" not in TEMPLATE
    page = BLOCKS["page"]
    assert "nothing here ranks or scores a team or a person" in page                      # the one mandated "no ranking" sentence
    for stale in ("The last section has its own data", "not by Refresh", "its own delivery cycle and pod groups", "counts target epics (Committed + Not Set)", "CFB follows the release closure report"):
        assert stale not in TEMPLATE, stale
    assert "Cycles section" in page and "Release, Projects, Teams and Delivery Cycle filters" in page


def test_no_stale_statement_about_what_refresh_does_not_update():
    for stale in ("Refresh updates the current quarter only", "earlier quarters are as of the build", "Data is the Jira snapshot at", "read when the dashboard is built",
                  "epic bug links, Flagged and assignees are read", "Cycles pods are read only", "a refresh does not update status-since dates, due dates, sprints or dependencies", "Refresh does not update it."):
        # the one true use: status-since is not updated by Refresh (Needs Attention, data limits)
        hits = [m.start() for m in re.finditer(re.escape(stale), TEMPLATE)]
        for h in hits:
            assert stale == "Refresh does not update it." and "Status-since is held only" in TEMPLATE[max(0, h - 120):h], stale
    assert "Refresh updates Capabilities" in BLOCKS["cap"] + BLOCKS["ch-capab"]
    assert "Refresh updates all quarters" in BLOCKS["capz"]
    cy = BLOCKS["cy"]
    assert "Epics, due dates, Target Sprints, the Flagged-as-blocked mark and pod labels are updated by Refresh" in cy
    assert "The sprint calendar and the pod pattern are read only when the page is built" in cy and "Bugs under epics" not in cy


def test_links_are_described_as_what_they_are():
    for id_ in ("cy", "capz"):
        t = strip_expressions(BLOCKS[id_])
        assert "not a saved list of epics" in t or "Jira shows today's issues" in t, id_
        assert "key list" not in t.lower() and "list of keys" not in t.lower(), id_
    dep = strip_expressions(BLOCKS["dep"])
    assert "by their keys" in dep and "not a search that Jira runs again" in dep           # the dependency links ARE fixed key lists (see link_guard's allowlist)


def test_populations_are_named_where_two_numbers_could_be_confused():
    assert "every epic with the status Done in the release, whatever its Commitment Type" in BLOCKS["bu"]
    assert "Cycle Time per Release also counts epics that AI did not implement, so the two are not comparable" in BLOCKS["eff"]
    cyc = BLOCKS["ch-cycle"].replace("${AI_EXCL_TEXT}", "Maintenance and SOW")
    assert "not limited to AI-implemented epics" in cyc and "it leaves out Maintenance and SOW, which Efficiency does not (Efficiency leaves out Maintenance only)" in cyc
    trend = BLOCKS["trend"]
    assert "Done Capabilities follows Projects only" in trend and "Commitment Type" in trend
    assert "Projects and Teams filters apply to every chart" not in TEMPLATE                  # the old sentence contradicted itself


def test_the_pod_tiles_are_defined_as_the_code_counts_them():
    cy = BLOCKS["cy"]
    assert "no epic planned in the selected Delivery Cycles" in cy                           # Idle Pods follows the selected cycles (one, or both combined)
    assert "among the epics of ${esc(state.release)} planned in the selected Delivery Cycles" in cy         # the other tile counts the epics planned in the selected cycles too
    assert "${CY.podWip}" in cy and "reference chosen by the owner, not a program rule" in cy
    assert "except the Pods tiles" in cy                                                   # their numbers open a list in the page, not Jira


def test_the_wip_tile_counts_the_status_In_Progress_only_and_says_so():
    """Owner decision: 'Pods With More Than 3 Epics In Progress' (tile id wip) and its list count epics whose status is In Progress, not Validation. Every other In-Progress figure keeps In Progress or Validation
    (CLASS.flight), so two meanings exist on the page and the wording of this tile must say which one it uses."""
    cy = BLOCKS["cy"]
    assert 'const CY_WIP_STATUS = "In Progress";' in TEMPLATE and "const CY_WIP_CLAUSE = `status = ${q(CY_WIP_STATUS)}`;" in TEMPLATE
    assert "p.inProg = p.epics.filter(e => ps.has(e) && cyWipEpic(e))" in TEMPLATE and "CLASS.flight" not in re.search(r"function cyPodFig.*?\n}\n", TEMPLATE, re.S).group(0).split("\n", 1)[1]
    tile = re.search(r"  wip: \(\{c, fig\}\) => \{.*?\n  nsSoon:", TEMPLATE, re.S).group(0)
    assert "Pods With More Than ${L} Epics in Progress" in tile and "Pods with more than ${L} epics In Progress, planned in ${c.name}" in tile and "Validation excluded" in tile
    assert "epics In Progress in these pods" in tile or "} In Progress in these pods" in tile
    assert "no pod has more than ${L} epics In Progress" in tile
    assert "CLASS.flight" not in tile and "CY_FLIGHT" not in tile and "In-Progress" not in tile and "in-progress" not in tile
    assert re.search(r'case "podWip": w = .*\$\{CY_WIP_CLAUSE\}', TEMPLATE) and 'case "podWipIn": w = `${cyPodClause(arg)} AND ${CY_WIP_CLAUSE} AND ${cyPlan(S, E)}`' in TEMPLATE
    assert 'case "podWip": w = ' in TEMPLATE and "CY_FLIGHT" not in re.search(r'case "podWip": w = .*', TEMPLATE).group(0) + re.search(r'case "podWipIn": w = .*', TEMPLATE).group(0)
    assert "Pods with more than ${CY.podWip} epics in progress" in cy and "pods with more than ${CY.podWip} epics in the status In Progress" in cy and "Validation is not counted here, unlike the other in-progress figures of this section" in cy
    assert "in status In Progress" in re.search(r"function cyPodTable.*?\n}\n", TEMPLATE, re.S).group(0) and '"Epics In Progress"}</th>' in TEMPLATE
    assert '"Epics In-Progress"}</th>' not in TEMPLATE                                        # the old column name of this list; the Pods To Level list has its own, in an array
    assert "const cyInFlight = e => CLASS.flight.includes(e.s);" in TEMPLATE                  # the other in-progress figures are unchanged
    assert "Pods with more than ${L} In-Progress epics (status In Progress or Validation)" not in TEMPLATE


def test_dependencies_have_one_disclosure_and_the_gap_rule_has_its_reason():
    assert 'id="dep-dq"' not in TEMPLATE and 'getElementById("dep-dq")' not in TEMPLATE
    assert len(re.findall(r'getElementById\("dep-cap"\)\.innerHTML = defs\(howBody', TEMPLATE)) == 1
    m = re.search(r'const GAP_RULE = "([^"]*(?:\\"[^"]*)*)";', TEMPLATE)
    assert m and "equal due dates are a gap" in m.group(1) and "X is not planned to finish before Y's sprint" in m.group(1)


MANDATED = ["Open means a status other than Done, Ready for Deploy, Closed, Resolved or Removed", "Release windows run from the Jira version start",
            "values are printed on top of each bar", "The dependency board keeps the due date over the Target Sprint",
            "Rows are sorted by title and columns follow the standard project order", "Removed excluded", "implemented by an AI agent", "nothing here ranks or scores"]


@pytest.mark.parametrize("sentence", MANDATED)
def test_the_sentences_the_owner_asked_to_keep_are_still_in_the_text(sentence):
    assert sentence in TEMPLATE


def test_the_cfb_text_names_its_unit_from_its_own_table_not_a_variable_of_another_function():
    cfb = BLOCKS["cfb"]
    assert "CFB_UNIT[state.cfbGroup].noun" in cfb and "${U.noun}" not in cfb


def test_cycle_time_per_release_is_described_as_maintenance_and_sow_out_ai_or_flagged_not_involved():
    """Owner decision: Cycle Time per Release leaves out the Maintenance AND SOW Issue Categories (the one shared list), counts AI, non-AI and empty-AI Done epics with an EDCT, and has no relation to Flagged."""
    cyc = BLOCKS["ch-cycle"].replace("${AI_EXCL_TEXT}", "Maintenance and SOW")
    assert "Epics in the Maintenance and SOW Issue Categories" in cyc
    assert "whether Implemented by AI Agent is Yes, No or empty" in cyc
    trend = BLOCKS["trend"].replace("${esc(AI_EXCL_TEXT)}", "Maintenance and SOW")
    assert "Cycle Time per Release counts the Done epics that have an EDCT, outside Maintenance and SOW, whether or not AI implemented them" in trend
    for stale in ("count every Done epic of the release", "counts all Done epics", "counts every Done epic", "of every category", "SOW stays in", "SOW is not excluded"):
        assert stale not in TEMPLATE, stale
    assert "Maintenance only" not in cyc.replace("(Efficiency leaves out Maintenance only)", "") and "Maintenance only" not in trend     # only Efficiency is Maintenance-only
    # one list: the cycle population and its link are the AI list, not a second hard-coded copy
    assert 'const AI_EXCLUDED_CATEGORIES = ["Maintenance", "SOW"];' in TEMPLATE
    assert "const cycleExcluded = aiExcluded;" in TEMPLATE and "const CYCLE_KEPT_JQL = AI_KEPT_JQL;" in TEMPLATE
    assert "CYCLE_EXCLUDED_CATEGORY" not in TEMPLATE
    # Efficiency keeps its own Maintenance-only rule and query text
    assert 'const EFFICIENCY_KEPT_JQL = `(cf[10139] is EMPTY OR cf[10139] != "Maintenance")`;' in TEMPLATE
    assert 'basis === "edct" ? EFFICIENCY_KEPT_JQL :' in TEMPLATE
    assert 'e.cat !== "Maintenance" && e.ai && e.edct != null' in TEMPLATE


def test_cycle_time_per_release_has_no_relation_to_flagged():
    """The population (cycleStats), its link (cycleHref) and its copy never read or name Flagged. The EDCT definition sentence ("Flagged days ... not counted") describes the measure, not who is counted."""
    body = TEMPLATE[TEMPLATE.index("function cycleStats"):TEMPLATE.index("const EFFICIENCY_KEPT_JQL")]
    assert not re.search(r"flag|\.fl\b|\bfl\b", body, re.I), body
    cyc = BLOCKS["ch-cycle"]
    for sentence in re.split(r"(?<=\.)\s+", cyc):
        if re.search(r"flag", sentence, re.I):
            assert "Flagged days and the Done day are not counted" in sentence, sentence


def test_flagged_always_means_blocked_in_the_cycles_copy():
    assert "Flagged field set" not in TEMPLATE and "Jira Flagged field" not in TEMPLATE
    cy = BLOCKS["cy"]
    assert "flagged as blocked in Jira (the Flagged field is set)" in cy
    assert "flagged as blocked in Jira" in cy and "Flagged as blocked in Jira" in TEMPLATE          # the Flagged tile, and the flags text of an epic in an expanded pod
    assert "Epics with Flags" not in TEMPLATE                                                       # the detail views are gone


def test_the_edct_target_is_still_called_a_target():
    assert "const EDCT_TARGET = 10;" in TEMPLATE
    assert "finish inside the ${EDCT_TARGET}-day target" in BLOCKS["eff"]
    assert "the ≤${EDCT_TARGET} target" in TEMPLATE
    assert not re.search(r"EDCT[^`\n]{0,40}reference", BLOCKS["eff"])


def test_the_edct_and_ai_tiles_say_last_30_days_not_a_calendar_month():
    """Owner decision: the EDCT Days and Epics by AI tiles cover the last 30 days (a rolling window), so no text may call them month to date or equate them with the charts' running period."""
    assert "to = `Last ${WINDOW_DAYS} Days`" in TEMPLATE and "const WINDOW_DAYS = 30;" in TEMPLATE
    assert "`${mname} to Date`" not in TEMPLATE and "to Date`" not in TEMPLATE
    assert "mo = lastDays()" in TEMPLATE and "lastMonths(1)[0]" not in TEMPLATE                  # the tiles use the window, not the calendar month
    assert "lastDays(1)" in TEMPLATE and "lastMonths(2)[0]" not in TEMPLATE                      # the comparison is the 30 days before it
    assert "Previous ${WINDOW_DAYS} days" in TEMPLATE and "previous full month" not in TEMPLATE
    assert "tiles stay monthly" not in TEMPLATE and "the tiles use the last 30 days" in TEMPLATE
    assert "in the last ${WINDOW_DAYS} days (${windowWords(mo)})" in TEMPLATE                      # the hover texts name the window in words, with its dates
    start = TEMPLATE.index("function renderStatus()")
    tiles = TEMPLATE[start:TEMPLATE.index("function monthChart(", start)]
    tile_lines = "\n".join(l for l in tiles.splitlines() if "k: to," in l or "inWin" in l or "out.ai =" in l or "out.edct" in l)       # the two tiles and their comparison (the other tiles say "so far" about the target scope)
    assert tile_lines.count("inWin") >= 6
    for stale in ("to Date", "month-to-date", "so far", "previous month", "${mo.mon}", "${prev.mon}"):
        assert stale not in tile_lines, stale
    # the charts stay calendar-based and say that the tiles are a different window
    assert "The EDCT Days tile at the top is a different window" in BLOCKS["eff"]
    assert "The Epics by AI tile at the top is a different window" in BLOCKS["ai"]
    assert "const lastMonths" not in TEMPLATE and "function lastMonths(n = 4)" in TEMPLATE


def test_the_edct_average_needs_five_epics_like_the_ai_share():
    """Owner decision 2026-12-02: the EDCT average (Efficiency chart, its head line and tooltip, the EDCT Days tile and its target line) needs 5 epics, the same as the AI share. It was shown from one epic before."""
    assert "const MIN_N = 5;" in TEMPLATE and "const EDCT_MIN_N = MIN_N;" in TEMPLATE         # one rule: the EDCT minimum is the shared one
    start = TEMPLATE.index("function renderEfficiency()")
    eff = TEMPLATE[start:TEMPLATE.index("function renderAdoption()", start)]
    assert "min: EDCT_MIN_N" in eff and "shown from one epic" not in BLOCKS["eff"]
    assert "None is shown for fewer than 5" in BLOCKS["eff"] and "None is shown for fewer than 5." in BLOCKS["ai"]
    assert "Fewer than ${EDCT_MIN_N} AI-implemented epics with an EDCT" in eff and "fewer than ${EDCT_MIN_N} epics so far" in eff
    # the tile and its target line use the same constant, never a literal
    assert TEMPLATE.count("ms.edctN >= EDCT_MIN_N") == 3 and "ms.edctN >= 1" not in TEMPLATE
    assert "fewer than ${EDCT_MIN_N} AI-implemented epics with an EDCT" in TEMPLATE
    # the shared monthChart: the placeholder and the empty text follow the chart's own minimum; the AI chart passes none and keeps MIN_N
    chart = TEMPLATE[TEMPLATE.index("function monthChart("):TEMPLATE.index("const defs = html")]
    assert "(o.min == null ? MIN_N : o.min) > 1" in chart and "o.empty ||" in chart
    ai = TEMPLATE[TEMPLATE.index("function renderAdoption()"):TEMPLATE.index("function renderAdoption()") + 1200]
    assert "min:" not in ai and "share: m.done >= MIN_N ? pct(m.ai, m.done) : null" in ai
    # the hover text gives the epic count in the right number
    assert '${nn(r.n, "AI-implemented epic", "AI-implemented epics")}' in eff and 'Average over ${nn(ms.edctN, "AI-implemented epic", "AI-implemented epics")} with an EDCT' in TEMPLATE
    # percentiles of Cycle Time per Release are untouched
    assert "ok: vals.length >= MIN_N" in TEMPLATE


def test_blocking_external_scope_is_the_only_outside_scope_chip_and_says_what_it_counts():
    """Owner decision: one chip, Blocked by External (dp=blocking): an item in scope waits on a provider whose project is not selected and is not CXCROSS.
    The chip Blocked by Outside Scope is gone: no chip, no hash value, no count, no label, no empty text. An old dp=blockedby link opens the default view."""
    assert 'value="blocking"> Blocked by External <span class="cnt" data-k="blocking">' in TEMPLATE
    assert 'value="blockedby"' not in TEMPLATE and 'data-k="blockedby"' not in TEMPLATE
    assert "blockedby" not in TEMPLATE and "Blocked by Outside Scope" not in TEMPLATE and "Blocking Outside Scope" not in TEMPLATE
    assert 'const DEP_REL = ["all", "epics", "external", "blocking", "cx"], DEP_ATT = ["overdue", "unplanned", "gap"];' in TEMPLATE and "DEP_REL.includes(x)" in TEMPLATE      # the whitelist: an old dp=blockedby falls back to the default view
    assert 'blocking: "Blocked by External", cx: "CXCROSS"' in TEMPLATE                                    # the Showing line's name for the filter
    # the rule: the provider's project is neither a selected project nor CXCROSS, compared as whole keys
    assert re.search(r'extBlock: inScope\.has\(a\) && !state\.projects\.has\(p\.p\) && p\.p !== DEP_CX\}', TEMPLATE)
    assert 'const DEP_CX = "CXCROSS";' in TEMPLATE and "startsWith(DEP_CX)" not in TEMPLATE and "includes(DEP_CX)" not in TEMPLATE
    assert "blocking: x => x.extBlock" in TEMPLATE
    # the headline clause, the empty state, the definition, the Direction column
    assert "No external item (not selected, not CXCROSS) blocks an item in the selected projects." in TEMPLATE
    dep = BLOCKS["dep"]
    assert '["Blocked by External", `an item in the selected projects waits on a provider in a project that is not selected and is not CXCROSS' in dep
    assert "CXCROSS items are in the CXCROSS quick filter and the CXCROSS section." in dep
    assert "Blocked by outside scope" not in dep and "Blocking outside scope" not in dep
    assert 'x.extBlock ? "Waits on external scope"' in TEMPLATE


# ---- the four proactive tiles of the Cycles Pods block (Not Started, Due in 7 Days; Dependencies, Due in 7 Days; Pods With Uneven Workload; In-Progress Epics Without a Pod Label)
PROACTIVE_TILES = ["nsSoon", "wait", "level", "noPod"]
PROACTIVE_TITLES = ["Not Started, Due in ${CY.next} Days", "Dependencies, Due in ${CY.next} Days", "Pods With Uneven Workload", "In-Progress Epics Without a Pod Label"]
TIP_MAX_WORDS = 25                # the first line of a tile tooltip is the point, in about 25 words
DEF_MAX_WORDS = 70                # one short definition line per tile in How this is calculated


def _tiles_source() -> str:
    start = TEMPLATE.index("  nsSoon: ({c, act}) =>")
    return TEMPLATE[start:TEMPLATE.index("const CY_STRIP", start)]


def test_the_pods_block_has_six_tiles_in_one_order_on_a_three_column_grid():
    assert 'class="kpis three" id="cy-kpis2"' in TEMPLATE
    assert 'pods: ["nsSoon", "wait", "level", "noPod", "idle", "wip"]' in TEMPLATE         # the four 'act now' tiles first, then the two existing ones
    assert ".kpis.three { grid-template-columns:repeat(3," in TEMPLATE and "@media (max-width:1100px) { .kpis.three { grid-template-columns:repeat(2," in TEMPLATE
    assert ".kpis.six" not in TEMPLATE                                                         # the six-tile strip of the past stays removed (a different class is used)


def test_each_proactive_tile_tooltip_is_the_point_in_about_25_words_then_where_it_opens():
    src = _tiles_source()
    tips = re.findall(r"tipFocus\(((?:`[^`]*`|\"[^\"]*\")), `([^`]*)`\)", src)
    assert len(tips) == 4, tips
    for (title, tip), want in zip(tips, PROACTIVE_TITLES):
        assert title.strip('`"') == want, title
        first, _, second = tip.partition("\\n")
        words = len(strip_expressions(first).split())
        assert words <= TIP_MAX_WORDS, (title, words)
        assert second == "Opens a list below", (title, second)
        assert "cf[" not in tip and "customfield" not in tip and "podRx" not in tip, title


def test_the_proactive_tiles_are_defined_in_the_cycles_disclosure_with_their_thresholds():
    cy = BLOCKS["cy"]
    for name in ("Not started, due in ${CY.next} days", "Dependencies, due in ${CY.next} days", "Pods with uneven workload", "In-progress epics without a pod label"):
        assert name in cy, name
    # the numbers come from the named constants, not from literals typed twice
    assert "${Math.round(CY.levelSpread * 100)}%" in cy and "and it has at least ${MIN_N}." in cy and "${CY.next} days later" in cy
    assert "whose planned date (the due date, else the Target Sprint end) is from the as-of date up to ${CY.next} days later" in cy              # the owner confirmed: the due date wins, the Target Sprint end only without one
    assert "Only when an epic has no due date, the end of its Target Sprint" in cy                          # the planned date: the due date wins, the Target Sprint end only without one
    assert "the due date first, else the Target Sprint end" in cy                                          # the dependency rule for the waiting item
    assert "A team is flagged when its busiest and lightest pods differ by" in cy and "of its epics in progress" in cy
    assert "A pod takes part when it has an epic planned in the selected Delivery Cycles that is not Done" in cy
    for m in re.finditer(r"\n\s+\[(?:`|\")(Not started, due in \$\{CY\.next\} days|Dependencies, due in \$\{CY\.next\} days|Pods with uneven workload|In-progress epics without a pod label)[^\n]*", cy):
        words = len(strip_expressions(m.group(0)).split())
        assert words <= DEF_MAX_WORDS, (m.group(1), words)


def test_the_level_thresholds_are_named_constants_and_the_old_gap_rule_is_gone():
    m = re.search(r"const CY = \{([^}]*)\};", TEMPLATE)
    assert m and "levelSpread: 0.40" in m.group(1), m and m.group(1)
    assert "levelGap" not in TEMPLATE and "levelRatio" not in TEMPLATE
    assert "const flagged = total >= MIN_N && spread >= CY.levelSpread - 1e-9;" in TEMPLATE         # the minimum sample is the page's MIN_N
    assert "const MIN_N = 5;" in TEMPLATE


def test_the_proactive_tiles_reuse_the_page_rules_and_add_no_second_copy():
    src = TEMPLATE[TEMPLATE.index("const cyInFlight = e =>"):TEMPLATE.index("const CY_KPI = {")]
    assert "const cyInFlight = e => CLASS.flight.includes(e.s);" in src                              # the class of the existing tile
    assert 'cls(e.s) === "notStarted"' in src                                                         # the repo's status class (CLASS.notStarted), no second list of statuses
    assert "e.due >= CY.asOf" in src and "cyAdd(CY.asOf, CY.next)" in src                              # the page's as-of day and the one window length; e.due is plannedLater
    assert "depModel().openAll" in src and "x.pIn" in src                                              # the dependency model's own open pairs, the provider in scope; its code is not copied
    assert "podRxOf" not in src and "podLabelsOf" not in src                                           # the pod label rule is the one stored on each epic (pl)
    for status in ('"Candidate"', '"In Definition"'):
        assert status not in src, status


def test_the_pod_coverage_note_is_still_in_the_pods_block():
    """The two notes of the Pods block (the whole-release remark and the pod coverage count) are gone; the heading says it instead."""
    for gone in ('id="cy-podnote"', 'id="cy-podscope"', 'id="cy-notes"', "epics carry a pod label;", "have none (No Pod Label)", "Only Idle Pods follows the cycle shown above."):
        assert gone not in TEMPLATE, gone
    assert "`Pods in ${M.c.name}`" in TEMPLATE and "whole release" not in TEMPLATE[TEMPLATE.index("function cyPodFig"):TEMPLATE.index("function cyPodTable")]


# ---------------------------------------------------------------------------------------------- the Delivery Cycle filter replaced the Commitment Type filter
def test_the_commitment_type_filter_is_gone_from_the_page():
    for stale in ("f-commit", "g-commit", "state.commit", "anyCommit", "DEFAULT_COMMIT", "Commitment Type filter", "Commitment Type checkbox", "Commitment Type, Projects", "selected commitment", "(Selected Types)",
                  "commitment type must stay selected", "Commitment Types selected", "commitment filter", "Stretch unticked", "No commitment type is selected"):
        assert stale not in TEMPLATE, stale
    assert 'id="g-dc"' in TEMPLATE and 'id="f-dc"' in TEMPLATE and 'h.set("dc"' in TEMPLATE
    # the control is a choice of one (a radio group), never two checkboxes that toggle: the checkbox chips made a click on Cycle 1 show Cycle 2
    assert 'role="radiogroup" aria-labelledby="lbl-dc"' in TEMPLATE and 'type="radio" name="f-dc"' in TEMPLATE and 'type="checkbox" value="${id}"' not in TEMPLATE
    assert "At least one delivery cycle must stay selected" not in TEMPLATE and 'DC_OPTS = [["both", "Both cycles"], ["1", "Cycle 1"], ["2", "Cycle 2"]]' in TEMPLATE
    assert 'state.dc = new Set(e.target.value === "both" ? DC_IDS : [e.target.value])' in TEMPLATE            # one click selects exactly the option it names
    assert 'id="f-dc-status"' in TEMPLATE and "Showing ${d.all && d.has2 ? \"both cycles\" : `Cycle ${shown[0]}`}: W${lo} to W${hi}" in TEMPLATE


def test_the_burnup_says_the_filter_is_a_time_window_of_the_whole_release():
    bu = BLOCKS["bu"]
    assert "Delivery Cycle filter" in bu and "W1 to the end of W6" in bu and "W7 to the release end" in bu
    assert "the filter chooses weeks, not epics" in bu and "The numbers are the whole release's" in bu       # one cycle selected cuts the whole-release chart to a window
    assert "measured to the end of that window" in bu                                                         # "vs even pace" in a cycle view is a different definition from the whole-release view
    assert "Done stays cumulative since the release start" in bu and "planned start" in bu and "the end of W6" in bu
    assert "Delivery Cycle 1: no release scope is drawn" in bu and "end state of the window" in bu
    assert "the same timeline" not in bu and "already Done before W7" not in bu and "only the epics planned in that cycle" not in bu
    assert "Jira keeps no earlier planned dates" in bu                                                         # the cycles section keeps its planned-date rule; the burnup says it is a time cut of today's data


def test_no_tile_tooltip_claims_the_burnup_always_equals_a_headline_number():
    """The burnup follows the Delivery Cycle filter, the tiles do not: a tile must not say the burnup counts what it counts."""
    assert "The burnup under Epics Delivered counts the same" not in TEMPLATE and "Epics Delivered and the burnup count" not in TEMPLATE


def test_the_two_delivery_tiles_follow_the_delivery_cycle_filter_and_the_others_do_not():
    """Epics Delivered and Forecast Epics read the filter in one place (deliveryTiles); EDCT Days, Epics by AI and Open Bugs are built in renderStatus, which never reads it."""
    assert "function deliveryTiles(" in TEMPLATE and "...deliveryTiles(rel, TB, tDone, paceLine)," in TEMPLATE
    for text in ("planned by the end of W6", "changes only the target", "the release scope is not part of this view", "no epics planned by the end of W6", "starts ${a}", "W1 to W6"):
        assert text in TEMPLATE, text
    helper = TEMPLATE.split("function deliveryTiles(", 1)[1].split("function renderStatus() {", 1)[0]
    assert "dcState(" in helper and "dcDomain(" in helper and "w6Model(" in helper and "CY_URL_MAX" in helper        # the burnup's own helpers and the link budget
    status = TEMPLATE.split("function renderStatus() {", 1)[1].split("// Plain facts shown under the headline numbers", 1)[0]
    assert "dcState" not in status and "state.dc" not in status and "dcWord" not in status
    assert "Delivery chart, Cycles and 2 tiles" not in TEMPLATE and "Delivery chart and Cycles only" not in TEMPLATE and "Delivery chart and Cycles:" not in TEMPLATE


def test_the_cycles_section_says_how_the_filter_changes_it():
    cy = BLOCKS["cy"]
    assert "With one cycle selected it shows that cycle only and leaves those epics out" in cy
    assert "the epics planned after the release end are counted in the caption of the Planned tile" in cy
    assert "The Epics in Release column does not follow the Delivery Cycle filter. The Pods tiles count the epics planned in the selected cycles" in cy


def test_the_capabilities_disclosure_names_the_commitment_level_filter_and_what_does_not_apply():
    cap = BLOCKS["cap"]
    assert "Commitment Level" in cap and "Not Set means the field is empty" in cap
    assert "the Commitment Level filter above them, which applies to this section only" in cap
    assert "Teams in the filter bar do not apply to Capabilities" in cap
    assert "a Capability has neither" not in cap and "Teams and Commitment Type do not apply" not in cap
    assert "Filters the Capabilities in this section only." in TEMPLATE


def test_the_cycles_section_follows_the_header_filter_and_says_so():
    """The section has no selector of its own: one banner says which Delivery Cycles it shows, the definitions say 'the selected Delivery Cycles', and the removed control is gone from the page."""
    cy = BLOCKS["cy"]
    for gone in ('id="g-cy"', 'id="f-cy"', 'id="lbl-cy"', "cyCycleSelect", "cyControls", "cyDefaultCycle", "state.cy.cycle", 'h.get("cy")', "selector offers"):
        assert gone not in TEMPLATE and gone not in cy, gone
    assert 'id="cy-banner"' in TEMPLATE and 'id="cy-showing" role="status"' in TEMPLATE and 'id="cy-tofilter"' in TEMPLATE
    assert '"h-cycles": "#cy-banner"' in TEMPLATE                                           # a jump to the section lands on the banner
    for said in ("The section has one filter of its own, Filter by Pod", "it follows the Release, Projects, Teams and Delivery Cycle filters", "With Both cycles selected (the default) it shows both combined",
                 "planned in the selected Delivery Cycles", "the selected Delivery Cycles"):
        assert said in cy, said
    assert "Change it with the" in TEMPLATE and "Delivery Cycle filter</button> at the top of the page" in TEMPLATE
    assert "Both cycles together: an epic planned in either counts once." in TEMPLATE and "Epics planned outside it are not counted." in TEMPLATE      # the plain words for the combined view and for one cycle
    assert 'const head = `Showing ${c.name}${c.multi ? " combined" : ""}`' in TEMPLATE      # the combined view says so in the line a picture of the banner shows
    assert 'aria-label="Go to the Delivery Cycle filter"' in TEMPLATE                      # the pointer says what it does; the visible words are inside the name
    assert "The filter bar shows" not in TEMPLATE                                          # the subtitle no longer says a second time what the banner says
    assert "cyWrite" not in TEMPLATE and "cyRead" not in TEMPLATE and 'h.set("cy"' not in TEMPLATE and 'h.set("ct"' not in TEMPLATE and 'h.set("cs"' not in TEMPLATE      # no Cycles key is written; an older link that carries one is not read
    assert 'id="cy-sub"' not in TEMPLATE and "Delivery Cycle 1: release start to the end of W6." not in TEMPLATE      # no subtitle under the heading: the banner says which cycles


def test_the_cycles_banner_is_the_heading_of_the_headline_tiles_and_the_tiles_do_not_repeat_the_cycle():
    """One strong statement, not five: the banner sits directly above the five tiles (so a picture of the tiles carries it), the tiles have no kicker, and the cycle is named only where a number
    could be misread: the Planned caption and the Idle Pods caption (the two tiles that count against the cycle), the table caption, the weekly plan, the carry-over heading."""
    for tile in ("planned", "done", "overdue", "next", "flagged"):
        m = re.search(r"\n  " + tile + r": \(\{[^}]*\}\) => \(\{c: \"cy\", v:", TEMPLATE)
        assert m, tile
        assert 'c: "cy", k:' not in TEMPLATE
    assert re.search(r"\n  long: \(\{s, c\}\) => \{.*?\{c: \"cy\", v:", TEMPLATE, re.S)                          # the sixth tile, Took Over 10 Days, has no kicker either
    assert TEMPLATE.index('id="cy-banner"') < TEMPLATE.index('id="cy-kpis1"') < TEMPLATE.index('id="cy-pods"') < TEMPLATE.index('id="cy-body"') < TEMPLATE.index('id="cy-cap"')      # banner, the tiles it heads, the Pod health block, the weekly table and the Projects table, the disclosure
    assert 'id="cy-after"' not in TEMPLATE and "After Release End" not in TEMPLATE                                   # the epics planned after the release end are folded into the Planned caption
    assert "s: `epics planned in ${c.name}` + cyUndatedCaption(s, c) + (after.length ? ` · ${cyNum(" in TEMPLATE and "} after release end` : \"\")" in TEMPLATE and "with no epic planned in ${c.name}.\\n" in TEMPLATE
    assert "`Pods in ${M.c.name}`" in TEMPLATE                                                        # the Pods heading names the cycles its tiles count: the same epics as the Planned tile


# ---------------------------------------------------------------------------------------------- the Cycles section is one page: no detail views, no Find box, no status chips
def test_the_cycles_detail_views_and_their_machinery_are_gone():
    for gone in ("cyOpen(", "cyBack(", "cyPush(", "cyRestore(", "cyJump(", "cyFilterBar", "cyListsHtml", "cyRenderLists", "cyRenderPanel", "cyStatus(", "cyStatusIds", "cyFindMarks", "cyFindSync", "CY_FIND",
                 'id="cy-find"', "cy-crumb", "cyConcerns", "cyGroupHtml", "cyGroupData", "cyEpicTable", "cyBugsOpen", "cySanitise", "data-cyact=\"open\"", "Epics with Flags", "Back to Overview",
                 "Open a name for its epics", "cy-gkpis", "cy-fbar", "cyNotes"):
        assert gone not in TEMPLATE, gone
    assert not re.search(r"state\.cy(?!Cm\b|St\b)", TEMPLATE), "a Cycles state key other than the Commitment Type and Status choice (state.cyCm, state.cySt)"
    cy = BLOCKS["cy"]
    for gone in ("detail view", "status chip", "Find", "More detail", "Epics with Flags", "Open bugs", "EDCT"):
        assert gone not in cy, gone
    assert 'class="cymeta">Planned, Done, Overdue' not in TEMPLATE and "cymeta\">Planned, Done" not in TEMPLATE      # the paragraph above the Projects, Teams and Pods table is gone
    assert 'data-cyact="expall"' in TEMPLATE and 'data-cyact="colall"' in TEMPLATE                                  # Expand All and Collapse All stay


def test_the_weekly_table_is_one_page_level_table_numbered_like_the_burnup():
    assert "function cyWeekly(M)" in TEMPLATE and "cyWeekly(M) : \"\") + cyOverview(c, planned)" in TEMPLATE          # above the Projects, Teams and Pods table
    assert 'label: "Before W1"' in TEMPLATE and "if (!list.length && sp.label === \"Before W1\") return;" in TEMPLATE   # the extra first row only when it holds planned epics
    assert "cyAdd(w[0], 7 * n)" in TEMPLATE and "n === W ? w[1]" in TEMPLATE                                       # W1 starts 7 days after the release start; the last week ends on the release end
    assert "W = dcWeeks(state.release)" in TEMPLATE and "Math.min(6, W)" in TEMPLATE
    assert "Week ${w + 1}" not in TEMPLATE and "Math.ceil(len / 7)" not in TEMPLATE                                  # no 13th week from a 91-day count


# ---------------------------------------------------------------------------------------------- Took Over 10 Days, the Pods words and the Filter by Pod chips
def _tile(name: str) -> str:
    m = re.search(r"\n  " + name + r": \(\{.*?(?=\n  [a-zA-Z]+: \(\{|\n\};)", TEMPLATE, re.S)
    assert m, name
    return m.group(0)


def test_took_over_7_days_is_the_third_headline_tile_with_a_named_constant_and_a_strict_comparison():
    m = re.search(r"const CY = \{([^}]*)\};", TEMPLATE)
    assert m and "longCycle: 10" in m.group(1), m and m.group(1)
    assert 'headline: ["planned", "done", "long", "overdue", "next", "flagged"]' in TEMPLATE
    assert "const cyLong = e => cyCtPop(e) && e.ed > CY.longCycle;" in TEMPLATE                       # strictly more than: exactly 10 days is not over
    assert "const cyCtPop = e => cyDone(e) && !e.ex && e.ed != null;" in TEMPLATE                      # Done, outside the excluded Issue Categories, with a cycle time
    assert "ed: cycleOf(e), ex: cycleExcluded(e)" in TEMPLATE                                          # the page's own cycle time and the rule of Cycle Time per Release, not a second copy
    tile = _tile("long")
    assert "Took Over ${CY.longCycle} Days" in tile and "took more than ${CY.longCycle} days.\\nCycle time as in the Efficiency section." in tile
    assert "no epic is Done yet" in tile and "no Done epic has a cycle time to count" in tile and "cyShare(n, m)" in tile        # the share only from the page's MIN_N rule
    assert "cyKeyIn(s.long.map(e => e.k))" in tile                                                      # a cycle time is not a Jira field: the exact keys
    first = re.search(r"took more than \$\{CY\.longCycle\} days\.", tile)
    assert first and len(strip_expressions("X Done epics planned in X took more than X days.").split()) <= 25
    cy = BLOCKS["cy"]
    assert "Took over ${CY.longCycle} days" in cy and "whose cycle time is more than ${CY.longCycle} days; cycle time as in Efficiency." in cy
    assert "epics in ${esc(AI_EXCL_TEXT)} are left out, as in Cycle Time per Release" in cy             # the population rule is stated in the definition
    assert "EDCT" not in cy                                                                             # the Cycles definitions never say EDCT (the Efficiency section does)


def test_the_headline_strip_has_six_columns_and_the_laid_out_breakpoints():
    assert 'class="kpis cyhl" id="cy-kpis1"' in TEMPLATE
    assert ".kpis.cyhl { grid-template-columns:repeat(6," in TEMPLATE
    assert "@media (max-width:1100px) { .kpis, .kpis.five, .kpis.cyhl { grid-template-columns:repeat(3," in TEMPLATE
    assert "@media (max-width:620px) { .kpis, .kpis.five, .kpis.cyhl { grid-template-columns:repeat(2," in TEMPLATE


def test_the_cycles_labels_hovers_and_subs_are_the_owners_words():
    for name, words in (("done", ["of ${cyNum(s.planned,", "} planned ${epicWord(s.planned.length)}${cyShare(s.done.length, s.planned.length)}"]),
                        ("overdue", ["} overdue more than ${CY.stale} days`", "none overdue more than ${CY.stale} days"]),
                        ("flagged", ['"flag data is not in this build"']),
                        ("idle", ['"Idle Pods"', "Pods of ${rel} with no epic planned in ${c.name}.\\nNo pod label means no pod, so a pod can look idle.\\nOpens a list below", "s: `of ${fig.pods.length} ${plural(fig.pods.length, \"pod\", \"pods\")} in ${rel}`"]),
                        ("wip", ["`Pods With More Than ${L} Epics in Progress`", "Pods with more than ${L} epics In Progress, planned in ${c.name}.\\nValidation excluded. ${L} is a reference, not a rule.\\nOpens a list below",
                                 "In Progress in these pods`", "no pod has more than ${L} epics In Progress"]),
                        ("nsSoon", ['`Not Started, Due in ${CY.next} Days`', "Not started epics planned in ${c.name}, due in the next ${CY.next} days (${cyWindow()}).\\nOpens a list below"]),
                        ("wait", ['`Dependencies, Due in ${CY.next} Days`', "Items due in the next ${CY.next} days that depend on an epic planned in ${c.name}.\\nOpens a list below", "`No items blocking others due till ${to}`"]),
                        ("level", ['"Pods With Uneven Workload"', "Pods of each team with uneven workload: busiest and lightest differ by ${Math.round(CY.levelSpread * 100)}% or more of the team's epics in progress.\\nOpens a list below",
                                  ", one pod has far more epics than another`"]),
                        ("noPod", ['"In-Progress Epics Without a Pod Label"', "Epics In Progress or Validation planned in ${c.name} with no pod label.\\nOpens a list below", "of ${cyLn(act.flight, \"in progress\"", "} in progress${cyShare(n, m)}`", "no epic in progress"])):
        tile = _tile(name)
        for w in words:
            assert w in tile, (name, w)
    assert '<h3 id="cy-pods-h">Pods</h3>' in TEMPLATE and "`Pods in ${M.c.name}`" in TEMPLATE
    assert "<h3>Planned and Done by Week</h3>" in TEMPLATE
    for gone in ("Weekly Plan vs. Actual", "Pod health", "Pods To Level", "Waiting Dependents", "Not-Started Epics", "of them stale", "Pods Over ${L} Epics", "Busiest and Lightest Pods", "Active Epics Without Pod", "Waiting Items Due Soon", "Not Started Due Soon"):
        assert gone not in TEMPLATE, gone
    cy = BLOCKS["cy"]
    for said in ('["In progress", `status In Progress or Validation.`]', "[`Overdue more than ${CY.stale} days`", '["Filter by Pod"', '["Planned and Done by Week"'):
        assert said in cy, said


def test_every_new_pods_hover_keeps_its_first_block_in_25_words_and_four_lines():
    for name in ("idle", "wip", "nsSoon", "wait", "level", "noPod"):
        m = re.search(r'tipFocus\((?:`[^`]*`|"[^"]*"), `([^`]*)`\)', _tile(name))
        assert m, name
        lines = m.group(1).split("\\n")
        words = len(strip_expressions(" ".join(lines[:2])).split())
        assert words <= 25 and len(lines) <= 4, (name, words, lines)


def test_the_pod_filter_is_one_state_one_address_key_one_place_in_the_model():
    assert "pods: new Set()" in TEMPLATE and 'h.set("pd", [...state.pods].sort().join("|"))' in TEMPLATE
    assert 'list("pd")' in TEMPLATE and "state.projects.size === 1 ? (list(\"pd\") || []) : []" in TEMPLATE        # read only with exactly one project
    assert "pods: state.pods.size > 0 && state.projects.size === 1," in TEMPLATE and '["g-cypod", ch.pods]' in TEMPLATE     # counted by Reset Filters (n), with the changed dot
    assert "function projChanged(el) {\n  state.pods = new Set();" in TEMPLATE                                      # the choice belongs to one project
    assert "const cyPodsOn = () => state.pods.size > 0 && state.projects.size === 1 && cyLabelsReady();" in TEMPLATE
    build = re.search(r"function cyBuild\(\) \{.*?\n\}\n", TEMPLATE, re.S).group(0)
    assert "const pre = every.filter(cyPodPass);" in build and build.count("cyPodPass") == 1                         # applied ONCE, where the model is built
    assert "let eps = pre.filter(cyFltPass);" in build and build.count("cyFltPass") == 1                         # the Commitment Type and Status choice: once too, right after the pods
    assert "!cyPodsOn() || (e.pl.length ? e.pl.some(l => state.pods.has(l.toLowerCase())) : state.pods.has(CY_NOPOD))" in TEMPLATE
    assert '[cyNodeClause(g), cyPodFilterQ(), cyFltQ(), w].filter(Boolean)' in TEMPLATE                                    # every cyQ link carries the same filter
    assert 'id="g-cypod"' in TEMPLATE and 'id="cy-podsline"' in TEMPLATE and 'id="cy-podnote"' not in TEMPLATE
    assert TEMPLATE.index('id="cy-banner"') < TEMPLATE.index('id="g-cypod"') < TEMPLATE.index('id="cy-kpis1"')
    for said in ("Pods chosen: ${names.length > 3 ? `${names.length} pods` : esc(names.join(\", \"))}. Tiles and tables count only their epics.",
                 "No epics planned in ${esc(c.name)} (${c.start} to ${c.end}) for the chosen pods. Choose other pods or ",
                 "Shows only epics of the chosen pods in every tile and table below. Choose several to combine them. All Pods clears the choice."):
        assert said in TEMPLATE, said
