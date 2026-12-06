#!/usr/bin/env python3
"""Prove that a built Delivery Pulse page holds what Jira holds, before anyone is told it is ready (the check is code, not a habit).

    DP_SCOPE=cxrec python3 program_dashboard/reconcile_jira.py [--data build/cxrec/program_data.json] [--max-age-hours 6] [--tolerance 0]

It re-counts in Jira, with the same JQL the build used, and compares with the saved payload (the data the page embeds):
  1. freshness: the pull is younger than --max-age-hours and the current release is present with epics;
  2. epics: per project and release, the total and every status, payload against Jira (the build's own rule: issue type Epic, Removed left out);
  3. bugs: per project, the total in the build's window and every status, payload against Jira.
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
    quoted = ", ".join(f'"{r}"' for r in BD.RELEASES)
    rows = [(f"{proj} epics in any of the releases (each counted once)", len([e for e in data["epics"] if e["p"] == proj]),
             jira_count(j, f"project = {BD.pkey(proj)} AND issuetype = Epic AND status != Removed AND fixVersion in ({quoted})")) for proj in BD.PROJECTS]
    for proj in BD.PROJECTS:
        mine = [e for e in data["epics"] if e["p"] == proj]
        for rel in BD.RELEASES:
            in_rel = [e for e in mine if rel in (e.get("fv") or [])]
            base = f'project = {BD.pkey(proj)} AND issuetype = Epic AND status != Removed AND fixVersion = "{rel}"'
            rows.append((f"{proj} {rel} epics", len(in_rel), jira_count(j, base)))
            by_status = collections.Counter(e["s"] for e in in_rel)
            for status in sorted(by_status):
                rows.append((f"{proj} {rel} epics in {status}", by_status[status], jira_count(j, f'{base} AND status = "{status}"')))
    fails += compare(rows, a.tolerance)

    print(f"bugs (issue type Bug, in the build's window since {BD.BUG_SINCE})")
    rows = []
    for proj in BD.PROJECTS:
        if proj in BD.NO_BUG_PROJECTS:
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
    fails += compare(rows, a.tolerance)

    print(f"\n{'FAILED: ' + str(len(fails)) + ' difference(s)' if fails else 'RECONCILED: every count matches Jira'}")
    for f in fails:
        print("  -", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
