#!/usr/bin/env python3
"""Prove that a built Delivery Pulse page holds what Jira holds, before anyone is told it is ready (the check is code, not a habit).

    DP_SCOPE=cxrec python3 program_dashboard/reconcile_jira.py [--data build/cxrec/program_data.json] [--max-age-hours 6] [--tolerance 0]

It re-counts in Jira, with the same JQL the build used, and compares with the saved payload (the data the page embeds):
  1. freshness: the pull is younger than --max-age-hours and the current release is present with epics;
  2. epics: per project and release, the total and every status, payload against Jira (the build's own rule: issue type Epic, Removed left out);
  3. bugs: per project, the total in the build's window and every status, payload against Jira;
  4. products (a scope that has any): each is built, fresh, and its epics (every release it offers, per status) and bugs (per status) match Jira too.
Counts use Jira's approximate-count endpoint (exact for a query like these). Anything above --tolerance (default 0; use a few if Jira was edited while the check ran)
is a FAIL and the exit code is 1. Prints counts only: no summaries, names or links. Same environment as the build (JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, DP_SCOPE).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_dashboard as BD  # noqa: E402  (the scope, PROJECTS, RELEASES and the JQL helpers come from the build itself)
import edct_from_jira as E  # noqa: E402


def jira_count(j, jql: str) -> int:
    for attempt in range(4):
        r = j.s.post(f"{j.base}/rest/api/3/search/approximate-count", json={"jql": jql}, timeout=60)
        if r.status_code == 429 and attempt < 3:                                   # rate limited: wait as Jira asks, then ask again
            time.sleep(min(int(r.headers.get("Retry-After", "5") or 5), 60))
            continue
        r.raise_for_status()
        return int(r.json()["count"])


def compare(rows: list, tolerance: int) -> list:
    """rows: (label, payload_count, jira_count). Returns the FAIL lines."""
    fails = []
    for label, mine, theirs in rows:
        ok = abs(mine - theirs) <= tolerance
        print(f"  {'PASS' if ok else 'FAIL'}  {label}: page {mine}, Jira {theirs}")
        if not ok:
            fails.append(f"{label}: page {mine} vs Jira {theirs}")
    return fails


def freshness(data: dict, max_age_hours: float, now: dt.datetime | None = None) -> list:
    """FAIL lines when the pull is old, or the current release has no epics (a series that looks complete and current but is not)."""
    now = now or dt.datetime.now().astimezone()
    fails = []
    gen = dt.datetime.fromisoformat(data["generated"]) if data.get("generated") else None
    if gen is None:
        fails.append("the payload has no `generated` time")
    else:
        if gen.tzinfo is None:
            gen = gen.astimezone()
        age = (now - gen).total_seconds() / 3600
        print(f"  {'PASS' if age <= max_age_hours else 'FAIL'}  pulled {age:.1f} h ago (limit {max_age_hours:g} h)")
        if age > max_age_hours:
            fails.append(f"the pull is {age:.1f} h old")
    n = sum(1 for e in data["epics"] if data["current"] in (e.get("fv") or []))
    print(f"  {'PASS' if n else 'FAIL'}  current release {data['current']}: {n} epics in the page")
    if not n:
        fails.append(f"no epics in the current release {data['current']}")
    return fails


def epic_rows(j, data: dict, projects: list, releases: list) -> list:
    """(label, payload count, Jira count): per project the epics in any of the releases (each counted once), then per release and status."""
    quoted = ", ".join(f'"{r}"' for r in releases)
    rows = [(f"{proj} epics in any of the releases (each counted once)", len([e for e in data["epics"] if e["p"] == proj]),
             jira_count(j, f"project = {BD.pkey(proj)} AND issuetype = Epic AND status != Removed AND fixVersion in ({quoted})")) for proj in projects]
    for proj in projects:
        mine = [e for e in data["epics"] if e["p"] == proj]
        for rel in releases:
            in_rel = [e for e in mine if rel in (e.get("fv") or [])]
            base = f'project = {BD.pkey(proj)} AND issuetype = Epic AND status != Removed AND fixVersion = "{rel}"'
            rows.append((f"{proj} {rel} epics", len(in_rel), jira_count(j, base)))
            by_status = collections.Counter(e["s"] for e in in_rel)
            for status in sorted(by_status):
                rows.append((f"{proj} {rel} epics in {status}", by_status[status], jira_count(j, f'{base} AND status = "{status}"')))
    return rows


def bug_rows(j, data: dict, projects: list, skip=()) -> list:
    """(label, payload count, Jira count): per project the bugs of the build's window, then per status."""
    rows = []
    for proj in projects:
        if proj in skip:
            continue
        mine = [b for b in data["bugs"] if b["p"] == proj]
        base = (f'project = {BD.pkey(proj)} AND issuetype = Bug AND (created >= "{BD.BUG_SINCE}" '
                f'OR resolutiondate >= "{BD.BUG_SINCE}" OR cf[10099] >= "{BD.BUG_SINCE}" OR resolution is EMPTY)')
        if proj in BD.BUG_EXCLUDE_JQL:
            base += f" AND {BD.BUG_EXCLUDE_JQL[proj]}"
        rows.append((f"{proj} bugs", len(mine), jira_count(j, base)))
        by_status = collections.Counter(b["s"] for b in mine)
        for status in sorted(by_status):
            rows.append((f"{proj} bugs in {status}", by_status[status], jira_count(j, f'{base} AND status = "{status}"')))
    return rows


def products(j, data: dict, max_age_hours: float, tolerance: int) -> list:
    """FAIL lines for the scope's products: each is in the payload and built (a product that came out "unavailable" is a FAIL, not a quiet gap), its pull is fresh, and its
    epics (every release it offers, per status) and bugs (per status) match Jira. A product's page holds the releases its resolution chose, so those are what is counted."""
    fails = []
    if sorted(data.get("productList", [])) != sorted(BD.PRODUCTS):
        fails.append(f"the payload lists products {data.get('productList')} but the scope is {BD.PRODUCTS}")
    held = data.get("products") or {}
    for proj in BD.PRODUCTS:
        pd = held.get(proj)
        if not pd or pd.get("unavailable"):
            print(f"  FAIL  {proj}: not built ({(pd or {}).get('unavailable', 'missing from the payload')})")
            fails.append(f"product {proj} is not in the page ({(pd or {}).get('unavailable', 'missing')})")
            continue
        print(f"{proj}: default release {pd['current']}, {len(pd['releases'])} offered")
        gen = dt.datetime.fromisoformat(pd["generated"])
        age = (dt.datetime.now().astimezone() - (gen if gen.tzinfo else gen.astimezone())).total_seconds() / 3600
        print(f"  {'PASS' if age <= max_age_hours else 'FAIL'}  {proj} pulled {age:.1f} h ago (limit {max_age_hours:g} h)")
        if age > max_age_hours:
            fails.append(f"product {proj}: the pull is {age:.1f} h old")
        fails += compare(epic_rows(j, pd, [proj], pd["releases"]) + bug_rows(j, pd, [proj]), tolerance)
    return fails


def areas_report(data: dict, areas: list) -> None:
    """Information only, never a FAIL: for each manager area the teams the page selects and those the list names that the areas project has no epic for (a renamed or retired team). Teams are matched
    the way the page matches them (case, spaces, hyphens and underscores ignored). Prints counts and team names, never a manager's name (the area is numbered)."""
    key = lambda s: "".join(c for c in str(s).lower() if c.isascii() and c.isalnum())              # the page's rule: letters a-z and digits only
    proj = BD.SCOPE_CFG.get("areas_project")
    known = {key(t) for e in data["epics"] if e["p"] == proj for t in (e.get("tm") or [])} | {key(b["tm"]) for b in data["bugs"] if b["p"] == proj and b.get("tm")}      # a team of an epic or of a bug, as the page counts them
    print(f"areas ({len(areas)}): teams the list names that {BD.SCOPE_CFG.get('areas_project')} has no epic for are not selected (information, not a failure)")
    for n, a in enumerate(areas, 1):
        missing = [t for t in a["teams"] if key(t) not in known]
        print(f"  area {n}: {len(a['teams']) - len(missing)} of {len(a['teams'])} teams found" + (f"; not found: {', '.join(missing)}" if missing else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(BD.DATA_PATH))
    ap.add_argument("--max-age-hours", type=float, default=6)
    ap.add_argument("--tolerance", type=int, default=0)
    a = ap.parse_args(argv)
    data = json.loads(Path(a.data).read_text(encoding="utf-8"))
    j = E.Jira()
    print(f"scope {BD.SCOPE or 'default'}: projects {', '.join(BD.PROJECTS)}; data {a.data}")
    fails = []
    if sorted(data.get("projects", [])) != sorted(BD.PROJECTS):
        fails.append(f"the payload holds projects {data.get('projects')} but the scope is {BD.PROJECTS}")
    stray = sorted({e["p"] for e in data["epics"]} | {b["p"] for b in data["bugs"]} - set(BD.PROJECTS))
    stray = [p for p in stray if p not in BD.PROJECTS]
    print(f"  {'PASS' if not stray else 'FAIL'}  only the scope's projects in the epics and bugs" + (f" (also: {', '.join(stray)})" if stray else ""))
    if stray:
        fails.append(f"epics or bugs of other projects in the data: {', '.join(stray)}")
    print("freshness")
    fails += freshness(data, a.max_age_hours)

    print("epics (issue type Epic, Removed left out)")
    fails += compare(epic_rows(j, data, BD.PROJECTS, BD.RELEASES), a.tolerance)
    print(f"bugs (issue type Bug, in the build's window since {BD.BUG_SINCE})")
    fails += compare(bug_rows(j, data, BD.PROJECTS, BD.NO_BUG_PROJECTS), a.tolerance)

    areas = BD.load_areas()
    if areas:
        areas_report(data, areas)

    if BD.PRODUCTS:
        print(f"products: {', '.join(BD.PRODUCTS)}")
        fails += products(j, data, a.max_age_hours, a.tolerance)

    print(f"\n{'FAILED: ' + str(len(fails)) + ' difference(s)' if fails else 'RECONCILED: every count matches Jira'}")
    for f in fails:
        print("  -", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
