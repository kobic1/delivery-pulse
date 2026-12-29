#!/usr/bin/env python3
"""The Done Capabilities per Release chart (Release Analysis): its projects, and its All / Committed only choice.

Proved against the fixture's own Capability list, never against the page:
  * the bars count the Capabilities of the dashboard's own projects only; CXCROSS Capabilities are in no bar, no table column and no link;
  * "Committed only" counts the Capabilities whose Commitment Level is Committed, in the bar labels, the data table and the links (a cf[10136] clause); All counts every one;
  * the choice rides in the address (cdc=1), opens on the same choice, and Reset Filters puts it back to All.

    python3 capdone_check.py [--live] [--only NAME]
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

SUITE = kit.Suite("Delivery Pulse Done Capabilities chart")


def open_page(data, name, hash_=""):
    ch = ctx.chrome
    ch.cmd("Emulation.setTimezoneOverride", timezoneId="Asia/Jerusalem")
    ch.viewport(1400, 900)
    ch.goto(ctx.write(kit.wrap(MS.render_page(data)), name) + hash_)
    assert kit.wait_ready(ch), "the page did not draw: " + str(ch.console_errors()[:2])
    time.sleep(0.4)
    return ch


def want(data, committed):
    """The 'done/all' label of every release after the first, from the Capability list."""
    out = []
    for r in data["releases"][1:]:
        L = [c for c in data["capList"].values() if c["p"] in data["projects"] and r in c["fv"] and c["s"] != "Removed" and (not committed or c["cl"] == "Committed")]
        out.append(f"{sum(1 for c in L if c['s'] == 'Done')}/{len(L)}")
    return out


LABELS = "[...document.querySelector('[data-chart=\"capab\"] svg').querySelectorAll('text')].map(x => x.textContent).filter(t => /^\\d+\\/\\d+$/.test(t))"


def choose(ch, v):
    ch.js(f"document.querySelector('#f-capdone input[value=\"{v}\"]').click()")
    time.sleep(0.4)


@SUITE.test("the_chart_counts_our_projects_only_and_follows_the_commitment_choice")
def _(t: T):
    data = MS.make(MS.il_today())
    t.check(any(c["p"] == "CXCROSS" for c in data["capList"].values()), "the fixture has no CXCROSS Capability, so the test proves nothing")
    ch = open_page(data, "capdone_a")
    t.check(ch.js(LABELS) == want(data, False), f"All: bars {ch.js(LABELS)}, expected {want(data, False)}")
    t.check("Other" not in (ch.js("[...document.querySelectorAll('#capdone-data th, .cc-foot th')].map(x => x.textContent).join('|')") or ""), "the data table still has an Other column")
    links = ch.js("[...document.querySelectorAll('[data-chart=\"capab\"] a')].map(a => decodeURIComponent(a.getAttribute('href') || ''))")
    t.check(links and not any("CXCROSS" in l for l in links), "a link of the chart names CXCROSS")
    choose(ch, "committed")
    t.check(ch.js(LABELS) == want(data, True), f"Committed only: bars {ch.js(LABELS)}, expected {want(data, True)}")
    links = ch.js("[...document.querySelectorAll('[data-chart=\"capab\"] a')].map(a => decodeURIComponent(a.getAttribute('href') || ''))")
    t.check(links and all("cf[10136]" in l for l in links), "a link of the chart does not carry the Commitment Level clause")
    choose(ch, "all")
    t.check(ch.js(LABELS) == want(data, False) and not ch.console_errors(), f"back to All: {ch.js(LABELS)}; {ch.console_errors()[:2]}")


@SUITE.test("the_choice_rides_in_the_address_and_reset_clears_it")
def _(t: T):
    data = MS.make(MS.il_today())
    ch = open_page(data, "capdone_b")
    choose(ch, "committed")
    t.check("cdc=1" in ch.js("location.hash"), f"the address does not carry the choice: {ch.js('location.hash')}")
    ch = open_page(data, "capdone_c", "#cdc=1")
    t.check(ch.js(LABELS) == want(data, True) and ch.js("document.querySelector('#f-capdone input:checked').value") == "committed", "a link with cdc=1 does not open on Committed only")
    ch.js("document.getElementById('f-reset').click()")
    time.sleep(0.4)
    t.check(ch.js(LABELS) == want(data, False) and "cdc" not in ch.js("location.hash"), f"Reset Filters left the choice: {ch.js('location.hash')}")


if __name__ == "__main__":
    sys.exit(kit.cli(SUITE, __doc__))
