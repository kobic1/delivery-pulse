#!/usr/bin/env python3
"""A FICTITIOUS Delivery Pulse payload with the same schema as program_dashboard/build/program_data.json.

Nothing here comes from Jira: the project codes are the seven dashboard codes (plus CXCROSS, which the page hard-codes for its
own section), every issue number starts at 90001, teams are "Team Alpha" ..., people are "Person A" ..., titles are made of
invented words, and every date is relative to `today` (Israel-local, the page's time base) so the page's time logic works on
any day. The generator is deterministic: the same `today` and `seed` give the same payload.

    python3 make_synthetic.py out.html [--template PATH] [--canary]     # render a page
    python3 make_synthetic.py out.json                                   # just the payload

`render_page` replaces the single `/*__DATA__*/null` placeholder the same way build_dashboard.render() does.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import re
import json
import os
import random
import sys
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    IL = ZoneInfo("Asia/Jerusalem")
except Exception:                                   # no tz database: a fixed offset is good enough for a fixture
    IL = dt.timezone(dt.timedelta(hours=2))

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
LIVE_TEMPLATE = REPO / "program_dashboard" / "dashboard.template.html"

BASE_PROJECTS = ["PMN", "CXCO", "CXSUP", "CXWFM", "WFM", "CXINT"]      # the first six share one random stream and one issue counter, in this order
PROJECTS = BASE_PROJECTS + ["INT"]                                      # INT is drawn from its own stream (Gen.stream) after everything else, so adding it left every other project's records as they were
RELEASES = ["25.4", "26.1", "26.2", "26.3", "26.4", "27.1", "27.2"]
CURRENT = "27.1"
PROVISIONAL = ["27.1", "27.2"]
JIRA_BASE = "https://jira.example.test"
CLOUD_ID = "00000000-0000-0000-0000-000000000000"
CFB_ACCOUNT = "acct:synthetic-cfb-reporter"
EPOCH = "2025-01-01"
OPEN_STATUSES = ["New", "Ready for Dev", "In Progress", "Validation"]
CANARY_A = '"><img src=x onerror=window.__x=1>'
CANARY_B = "<script>window.__x=1</script>"

TEAMS = {                                           # project -> the fictitious teams that work in it
    "PMN": ["Team Alpha", "Team Bravo", "Team Charlie", "Team Delta"],
    "CXCO": ["Team Echo", "Team Foxtrot", "Team Golf"],
    "CXSUP": ["Team Hotel", "Team India"],
    "CXWFM": ["Team Juliet", "Team Kilo", "Team Lima"],
    "WFM": ["Team Mike", "Team November", "Team Oscar"],
    "CXINT": ["Team Papa", "Team Quebec"],
}
TEAMS_ALL = {**TEAMS, "INT": ["Team Romeo", "Team Sierra"]}       # TEAMS stays the six projects' (the base draws pick from all of its teams); INT's teams are only ever picked by INT's own stream
EPICS_PER_RELEASE = {"PMN": 22, "CXCO": 12, "CXSUP": 6, "CXWFM": 14, "WFM": 12, "CXINT": 10, "INT": 8}
BUGS_PER_PROJECT = {"PMN": 330, "CXCO": 180, "CXSUP": 90, "CXWFM": 210, "WFM": 200, "CXINT": 110, "INT": 90}
CATEGORIES = [("Product - Feature work", 30), ("Product - Other", 10), ("R&D - Arch/infra refactoring", 10), ("Maintenance", 8), ("Product - Scale enhancement", 6),
              ("R&D - 3rd party upgrades", 5), ("Product - Security", 4), ("NFR", 3), ("SOW", 2), ("R&D Infra", 2), ("DevOps", 2), (None, 12)]
WORDS_A = ["Orbit", "Lattice", "Beacon", "Quill", "Harbor", "Prism", "Ember", "Cobalt", "Meadow", "Summit", "Tundra", "Willow", "Zephyr", "Granite", "Mosaic", "Nimbus"]
WORDS_B = ["sync service", "rollup", "gateway", "inspector", "planner", "exporter", "scheduler", "importer", "viewer", "validator", "mapper", "notifier"]
WORDS_C = ["phase 1", "phase 2", "hardening", "migration", "pilot", "rework", "refresh", "baseline"]
CAP_VALUES = ["Capitalize - New Feature", "Capitalize - Fix before release", "Capitalize - Architecture", "Non Capitalize - Research",
              "Non Capitalize - Fix in production", "Non Capitalize - NFR"]
RCA_TEMPLATES = ["Synthetic template text one", "Synthetic template text two", "Synthetic template text three", "Synthetic template text four"]


def il_today() -> dt.date:
    """The fixture's "today": the Israel-local day. FIXTURE_TODAY=YYYY-MM-DD pins it, to run a check as if on another day (every weekday, a month or quarter start)."""
    pinned = os.environ.get("FIXTURE_TODAY")
    return dt.date.fromisoformat(pinned) if pinned else dt.datetime.now(IL).date()


def h53(text: str, seed: int = 0) -> int:
    """cyrb53 over the UTF-16 units of the text, exactly as the page computes it (the RCA template hashes)."""
    m = 0xFFFFFFFF
    imul = lambda a, b: (a * b) & m
    h1, h2 = (0xDEADBEEF ^ seed) & m, (0x41C6CE57 ^ seed) & m
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        ch = units[i] | (units[i + 1] << 8)
        h1, h2 = imul(h1 ^ ch, 2654435761), imul(h2 ^ ch, 1597334677)
    h1 = imul(h1 ^ (h1 >> 16), 2246822507) ^ imul(h2 ^ (h2 >> 13), 3266489909)
    h2 = imul(h2 ^ (h2 >> 16), 2246822507) ^ imul(h1 ^ (h1 >> 13), 3266489909)
    return 4294967296 * (2097151 & h2) + (h1 & m)


def norm_text(t: str) -> str:
    return " ".join(t.lower().split())


def il_stamp(day: dt.date, hour: int = 9, minute: int = 0) -> str:
    """An ISO stamp with minute precision and the Israel offset of that day, as the build writes `generated`."""
    when = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=IL)
    off = when.utcoffset() or dt.timedelta(0)
    sign = "+" if off >= dt.timedelta(0) else "-"
    mins = abs(int(off.total_seconds() // 60))
    return when.strftime("%Y-%m-%dT%H:%M") + f"{sign}{mins // 60:02d}:{mins % 60:02d}"


def q_start(d: dt.date) -> dt.date:
    return dt.date(d.year, (d.month - 1) // 3 * 3 + 1, 1)


class Gen:
    def __init__(self, today: dt.date, seed: int):
        self.today = today
        self.r = random.Random(seed)
        self.n = 90000                                  # every issue number is 90001 or more, from one counter
        self.seed, self.streams = seed, {}
        self.windows = {}
        self.cur_i = RELEASES.index(CURRENT)
        s = today - dt.timedelta(days=23)               # the current release started 23 days ago (the IP week plus two weeks)
        for i, rel in enumerate(RELEASES):
            a = s + dt.timedelta(days=91 * (i - self.cur_i))
            self.windows[rel] = [a, a + dt.timedelta(days=90)]
        self.generated_day = today - dt.timedelta(days=2)

    # ---- helpers
    @contextlib.contextmanager
    def stream(self, name: str):
        """Inside the block every draw and every issue number comes from the stream of `name` (its own random generator and counter), so what is drawn here cannot move anything drawn outside."""
        saved = (self.r, self.n)
        self.r, self.n = self.streams.get(name) or (random.Random(f"{self.seed}:{name}"), 90000)
        try:
            yield
        finally:
            self.streams[name] = (self.r, self.n)
            self.r, self.n = saved

    def num(self) -> int:
        self.n += self.r.randint(1, 2)
        return self.n

    def key(self, proj: str) -> str:
        return f"{proj}-{self.num()}"

    def pick(self, items, weights=None):
        return self.r.choices(items, weights=weights, k=1)[0]

    def title(self) -> str:
        return f"{self.r.choice(WORDS_A)} {self.r.choice(WORDS_B)}: {self.r.choice(WORDS_C)} {self.r.randint(1, 99)}"

    def d(self, day: dt.date) -> str:
        return day.isoformat()

    def between(self, a: dt.date, b: dt.date) -> dt.date:
        if b < a:
            b = a
        return a + dt.timedelta(days=self.r.randint(0, (b - a).days))

    # ---- sprints: 21-day sprints, four per release after a 7-day IP week
    def sprints(self, used: set) -> list:
        out, no = [], 100
        names = ["25.3"] + RELEASES + ["27.3"]
        for i, rel in enumerate(names):
            start = self.windows[RELEASES[0]][0] + dt.timedelta(days=91 * (i - 1)) if rel not in self.windows else self.windows[rel][0]
            for k in range(4):
                no += 1
                s = start + dt.timedelta(days=7 + 21 * k)
                lab = f"SPR.{rel}.{no} ({s.strftime('%d%b%y')})"
                out.append({"n": lab, "rel": rel, "no": no, "start": self.d(s), "end": self.d(s + dt.timedelta(days=20)), "real": lab in used})
        return out

    def build(self) -> dict:
        r, today = self.r, self.today
        gen_day = self.generated_day
        windows = {rel: [self.d(a), self.d(b)] for rel, (a, b) in self.windows.items()}
        cap_start = self.windows["25.4"][0] + dt.timedelta(days=30)             # release 25.4 starts before the pull does, so Release mode leaves it out (as in the real data)
        sprint_pool = self.sprints(set())
        by_rel = {}
        for s in sprint_pool:
            by_rel.setdefault(s["rel"], []).append(s)

        # ---- capabilities: CXCROSS ones (under initiatives) and ones in the dashboard projects
        caps, hier, cap_list = {}, {}, {}
        inis = []
        for i in range(6):
            k = self.key("CXCROSS")
            inis.append(k)
            hier[k] = {"ty": "Initiative", "t": f"{r.choice(WORDS_A)} initiative {i + 1}", "s": "Removed" if i == 5 else r.choice(["New", "In Progress"]), "fv": [CURRENT], "p": "CXCROSS", "ud": self.d(today - dt.timedelta(days=r.randint(0, 20)))}
        cx_caps = []
        for i in range(24):
            k = self.key("CXCROSS")
            cx_caps.append(k)
            fv = r.choice([[CURRENT], [CURRENT], ["26.4"], ["27.2"], [], [CURRENT, "27.2"]])
            rec = {"ty": "Capability", "t": f"{r.choice(WORDS_A)} capability {i + 1}: {r.choice(WORDS_B)}", "s": "Removed" if i == 23 else r.choice(["New", "In Progress", "In Progress", "Done"]),
                   "fv": fv, "p": "CXCROSS", "ud": self.d(today - dt.timedelta(days=r.randint(0, 30))), "par": r.choice(inis[:5]) if i % 6 else inis[5]}
            if r.random() < .5:
                rec["tm"] = [r.choice(sum(TEAMS.values(), []))]
            if r.random() < .3:
                rec["c"] = r.choice(["Committed", "Stretch"])
            if r.random() < .3:
                rec["dd"] = self.d(today + dt.timedelta(days=r.randint(-10, 60)))
            hier[k] = rec
            cap_list[k] = {"fv": fv, "p": "CXCROSS", "s": rec["s"], "t": rec["t"]}
            caps[k] = rec["t"]
        proj_caps = {p: [] for p in BASE_PROJECTS}
        for p in BASE_PROJECTS:
            for i in range(6):
                k = self.key(p)
                t = f"{r.choice(WORDS_A)} capability {p.lower()} {i + 1}"
                caps[k] = t
                proj_caps[p].append(k)
                s = r.choice(["New", "In Progress", "Done", "In Progress"])
                fv = r.choice([[CURRENT], ["26.4"], ["27.2"], [], [CURRENT, "27.2"]])
                cap_list[k] = {"fv": fv, "p": p, "s": s, "t": t}
        for p in ("EXA", "EXB"):                                   # Capabilities of projects the dashboard does not cover
            for i in range(3):
                k = self.key(p)
                caps[k] = f"{r.choice(WORDS_A)} capability {p.lower()} {i + 1}"
                cap_list[k] = {"fv": r.choice([[CURRENT], []]), "p": p, "s": r.choice(["New", "Done"]), "t": caps[k]}

        # ---- teams and epics
        used_ts = set()
        epics = []
        pod_names = {p: [f"Pod-{t.split()[1]}-{i}" for t in TEAMS[p] for i in (1, 2)] for p in BASE_PROJECTS}
        pod_names["CXCO"] = [f"CXCO-{t.split()[1]}-{i}" for t in TEAMS["CXCO"] for i in (1, 2)]
        for ri, rel in enumerate(RELEASES):
            ws, we = self.windows[rel]
            for proj in BASE_PROJECTS:
                for _ in range(EPICS_PER_RELEASE[proj]):
                    e = self.epic(proj, rel, ri, ws, we, by_rel, pod_names, proj_caps, cx_caps, used_ts)
                    epics.append(e)
        # a few epics that moved between releases: two fix versions
        for e in r.sample([x for x in epics if x["fv"] == [CURRENT] and x["s"] != "Done"], 6):
            e["fv"] = [CURRENT, "27.2"]
            e["ad"]["27.2"] = self.d(today - dt.timedelta(days=r.randint(1, 9)))
        epics.sort(key=lambda e: -int(e["k"].split("-")[1]))

        self.anchor_epics(epics, by_rel, used_ts, proj_caps)
        self.proactive_epics(epics, by_rel, used_ts)
        int_epics = self.int_epics(by_rel, caps, cap_list, cx_caps, used_ts)
        sprints = self.sprints(used_ts)

        # ---- bugs
        bugs = self.bugs(epics)
        self.anchor_bugs(bugs)

        # ---- the open CFB block
        cfbx = self.cfbx(bugs)

        # ---- dependency links, story links, bugs under epics, external issues
        deps, ext, sdeps, sinfo, eb = self.links(epics, bugs)
        self.anchor_deps(epics, deps, ext)
        self.proactive_deps(epics, deps, ext)

        # ---- INT, last: its bugs, customer-found bugs, dependency links and issues under epics, from its own stream
        with self.stream("INT"):
            int_bugs = self.bugs(epics, ["INT"])
            icf = self.cfbx(int_bugs, ["INT"])
            ideps, isdeps, isinfo, ieb = self.int_links(int_epics, epics, int_bugs)
        cfbx["bugs"].update(icf["bugs"])
        cfbx["allOpenByProject"]["INT"] = icf["allOpenByProject"]["INT"]
        cfbx["allOpen"] += icf["allOpen"] - 5
        deps += ideps
        deps.sort(key=lambda d: (d[0], d[1]))
        sdeps += isdeps
        sinfo.update(isinfo)
        eb.update(ieb)
        bugs += int_bugs
        epics += int_epics

        # ---- capabilities' child epics and the no-fix-version count
        cap_epics = [[e["k"], e["p"], e["s"], [v for v in e["fv"] if v in RELEASES], e["cat"] or "", e["cp"]] for e in epics if e.get("cp")]
        for p in ("EXA", "EXB"):
            for i in range(4):
                cap_epics.append([self.key(p), p, r.choice(["New", "Done"]), [CURRENT] if i % 2 else [], "Product - Other", r.choice([k for k, c in cap_list.items() if c["p"] == p])])
        for p in ("PMN", "CXWFM"):                                                         # child epics of a tracked project with no release fix version: the page holds no record, so no team and no pod for them (the "team unknown" row of the Capabilities table)
            host = sorted(k for k, c in cap_list.items() if c["p"] == p and CURRENT in c["fv"]) or sorted(k for k, c in cap_list.items() if c["p"] == p)
            for i in range(3):
                cap_epics.append(["%s-%d" % (p, 98001 + 3 * ("PMN", "CXWFM").index(p) + i), p, ["New", "In Progress", "Done"][i], [], "Product - Other", host[i % len(host)]])      # keys from a range of their own, so no other record moves
        cap_nofv = [c for c in cap_list.values() if not c["fv"] and c["s"] != "Removed"]
        for n, k in enumerate(sorted(cap_list)):                                          # Commitment Level of every Capability: a fixed cycle (no random draw, so no other record moves); three levels and empty
            cap_list[k]["cl"] = CAP_LEVELS[n % len(CAP_LEVELS)]

        cap = self.capitalization(cap_start, windows)
        data = {
            "generated": il_stamp(gen_day, 8, 30), "jiraBase": JIRA_BASE, "projects": list(PROJECTS), "releases": list(RELEASES), "current": CURRENT,
            "windows": windows, "provisional": list(PROVISIONAL), "epics": epics, "bugs": bugs, "cfbAccount": CFB_ACCOUNT, "projRules": {}, "bugSince": windows[RELEASES[0]][0],
            "quality": {"cycleTimeErrors": [], "edctDiffersFromEmail": []},
            "productList": [], "products": {},                       # the non-CXone products: none in the standard fixture (product_sample builds two for product_check.py), so the page has no Product switch
            "deps": deps, "ext": ext, "capabilities": caps, "depsDropped": {"removed": 7}, "sprints": sprints, "hier": hier, "cloudId": CLOUD_ID,
            "cycles": {"asOf": self.d(gen_day), "cycles": [], "stale": 0, "next": 0, "page": None, "projects": [], "groups": [], "epics": [], "caps": [], "noCap": 0, "jql": "", "title": "Synthetic"},
            "cfbx": cfbx, "sdeps": sdeps, "sinfo": sinfo, "capList": cap_list, "capEpics": cap_epics,
            "capNoFv": {"total": len(cap_nofv), "done": sum(1 for c in cap_nofv if c["s"] == "Done")}, "capPulledAt": il_stamp(gen_day, 8, 44),
            "eb": eb, "podRx": {p: ("pod|^CXCO-[A-Za-z]+-\\d+$" if p == "CXCO" else "pod") for p in PROJECTS}, "cap": cap,
        }
        data["cxPrio"] = self.cx_priority(inis)
        return data

    # ---- the priority order of the (fictitious) CrossCX Projects page
    def cx_priority(self, inis):
        """cxPrio as the collector writes it: band labels in page order and, per Initiative, its band, its row position and the page's clean row name (fictitious). inis[3] is on no row; inis[4] is a second Initiative of the same row."""
        return {"groups": ["Global Priority - 1", "Global Priority - 2", "Watch List"],
                "map": {inis[2]: {"g": 0, "r": 0, "n": "Fictitious Programme Alpha"}, inis[0]: {"g": 0, "r": 1, "n": "Fictitious Programme Beta"},
                        inis[4]: {"g": 1, "r": 2, "n": "Fictitious Programme Gamma"}, inis[1]: {"g": 2, "r": 3, "n": "Fictitious Watch Item"}}}

    # ---- epics
    def epic(self, proj, rel, ri, ws, we, by_rel, pod_names, proj_caps, cx_caps, used_ts) -> dict:
        r, today = self.r, self.today
        cur, past = ri == self.cur_i, ri < self.cur_i
        if past:
            s = self.pick(["Done", "Done", "Done", "Done", "Done", "Done", "Done", "Done", "In Progress", "Validation"], None)
        elif cur:
            s = self.pick(["Done", "Validation", "In Progress", "Ready for Dev", "In Definition", "New"], [38, 6, 22, 14, 8, 12])
        else:
            s = self.pick(["New", "In Definition", "Ready for Dev"], [40, 25, 35])
        k = self.key(proj)
        cr = ws - dt.timedelta(days=r.randint(5, 120))
        teams = [] if r.random() < .08 else r.sample(TEAMS_ALL[proj], 2 if r.random() < .1 and len(TEAMS_ALL[proj]) > 1 else 1)
        ai = r.random() < (.05 + .08 * ri)
        e = {"k": k, "p": proj, "t": self.title(), "s": s, "fv": [rel], "c": self.pick(["Committed", "Stretch", None], [70, 15, 15]), "tm": teams, "ai": ai,
             "m": f"Model-{r.randint(1, 3)}" if ai else None, "rd": None, "cr": self.d(cr), "cat": self.pick([c for c, _ in CATEGORIES], [w for _, w in CATEGORIES])}
        # join date: most epics were in the release on the first day of W1 (the day after the IP week), some were added later
        w1 = ws + dt.timedelta(days=7)
        join = cr if r.random() < .85 else self.between(w1 + dt.timedelta(days=1), min(we, today))
        e["ad"] = {rel: self.d(max(join, cr))}
        if s == "Done":
            hi = min(we + dt.timedelta(days=4), today) if not cur else today
            rd = self.between(w1, hi)
            e["rd"] = self.d(rd)
            ip = r.randint(1, 30)
            vl = r.randint(0, 15)
            e["ip"], e["vl"], e["edct"], e["cal"] = ip, vl, ip + vl, ip + vl + (r.randint(0, 6) if r.random() < .2 else 0)
        else:
            if not past and r.random() < .5:
                e["ss"] = self.d(today - dt.timedelta(days=r.randint(0, 25)))
        sprs = by_rel.get(rel, [])
        if sprs and r.random() < (.65 if s != "Done" else .5):
            sp = r.choice(sprs)
            e["ts"] = sp["n"]
            used_ts.add(sp["n"])
            if r.random() < .5:
                a = dt.date.fromisoformat(sp["start"])
                e["dd"] = self.d(a + dt.timedelta(days=r.randint(0, 20)))
        e["ud"] = e["rd"] or self.d(today - dt.timedelta(days=r.choice([0, 0, 1, 2, 3, 5, 8, 14, 21])))
        if r.random() < .75:
            e["cp"] = r.choice(cx_caps[:23] if r.random() < .35 else proj_caps[proj])
        if r.random() < .08:
            e["nf"] = 1
        if r.random() < .3:
            e["pl"] = [r.choice(pod_names[proj])]
        if r.random() < .03 and s != "Done":
            e["fl"] = 1
        return e

    # ---- INT: capabilities, epics and links, all from INT's own stream (the base draws never see them)
    def int_epics(self, by_rel, caps, cap_list, cx_caps, used_ts) -> list:
        out, keys = [], []
        with self.stream("INT"):
            r = self.r
            for i in range(6):
                k = self.key("INT")
                keys.append(k)
                caps[k] = f"{r.choice(WORDS_A)} capability int {i + 1}"
                cap_list[k] = {"fv": r.choice([[CURRENT], ["26.4"], ["27.2"], [], [CURRENT, "27.2"]]), "p": "INT", "s": r.choice(["New", "In Progress", "Done", "In Progress"]), "t": caps[k]}
            pod_names = {"INT": [f"Pod-{t.split()[1]}-{i}" for t in TEAMS_ALL["INT"] for i in (1, 2)]}
            for ri, rel in enumerate(RELEASES):
                ws, we = self.windows[rel]
                for _ in range(EPICS_PER_RELEASE["INT"]):
                    out.append(self.epic("INT", rel, ri, ws, we, by_rel, pod_names, {"INT": keys}, cx_caps, used_ts))
            for e in r.sample([x for x in out if x["fv"] == [CURRENT] and x["s"] != "Done"], 2):
                e["fv"] = [CURRENT, "27.2"]
                e["ad"]["27.2"] = self.d(self.today - dt.timedelta(days=r.randint(1, 9)))
        out.sort(key=lambda e: -int(e["k"].split("-")[1]))
        assert sum(1 for e in out if e["fv"][0] == CURRENT and e["s"] != "Done") >= 3, "the generator drew too few INT release epics"
        return out

    def int_links(self, int_epics, epics, int_bugs):
        """Dependencies between INT epics and others (both directions), story-level links inside INT, and open bugs under INT epics. Call inside stream("INT")."""
        r = self.r
        mine = [e for e in int_epics if e["fv"][0] in (CURRENT, "26.4", "27.2")]
        others = [e for e in epics if e["fv"][0] in (CURRENT, "26.4", "27.2")]
        deps, seen = [], set()
        for i in range(14):
            a, b = (r.choice(mine), r.choice(others)) if i % 2 else (r.choice(others), r.choice(mine))
            if a["k"] == b["k"] or (a["k"], b["k"]) in seen:
                continue
            seen.add((a["k"], b["k"]))
            deps.append([a["k"], b["k"], r.choice(["D", "D", "B", "DB"])])
        sdeps, sinfo = [], {}
        for _ in range(4):
            a, b = self.key("INT"), self.key("INT")
            parent = r.choice(mine)["k"]
            sinfo[a] = {"s": r.choice(["New", "In Progress", "Done"]), "ty": r.choice(["Story", "Task", "Bug"]), "par": parent}
            sinfo[b] = {"s": r.choice(["New", "In Progress", "Done"]), "ty": r.choice(["Story", "Task"])}
            sdeps.append([a, b, r.choice(["B", "D"]), [parent]])
        open_bugs = [b for b in int_bugs if b["s"] not in ("Done", "Ready for Deploy", "Closed", "Resolved", "Removed")]
        eb = {}
        for e in r.sample([x for x in int_epics if x["fv"][0] == CURRENT], 5):
            eb[e["k"]] = [[b["k"], b["s"], b.get("pr", "P3")] for b in r.sample(open_bugs, r.randint(1, 3))]
        return deps, sdeps, sinfo, eb

    # ---- anchors: whatever the random draw gave, the tests need subjects with certain facts (kept small and explicit)
    def anchor_epics(self, epics, by_rel, used_ts, proj_caps):
        today = self.today
        pmn_open = [e for e in epics if e["p"] == "PMN" and e["fv"] == [CURRENT] and e["s"] != "Done"]
        pmn_done = [e for e in epics if e["p"] == "PMN" and e["fv"] == [CURRENT] and e["s"] == "Done"]
        assert len(pmn_open) >= 10 and len(pmn_done) >= 3, "the generator drew too few release epics for the anchors"
        sprs = by_rel[CURRENT]
        pmn_open[0]["c"] = "Committed"
        pmn_open[1]["c"] = None
        for i, e in enumerate(pmn_open[2:5]):                       # pod labels
            e["pl"] = [f"Pod-Alpha-{i + 1}"]
        e = pmn_open[5]                                             # a due date and a Target Sprint to clear
        e["ts"], e["dd"] = sprs[0]["n"], self.d(dt.date.fromisoformat(sprs[0]["start"]) + dt.timedelta(days=3))
        used_ts.add(e["ts"])
        e = pmn_open[6]                                             # the dependency provider that must stay in its sprint after a Refresh
        e["ts"], e["dd"], e["cp"], e["s"] = sprs[1]["n"], self.d(dt.date.fromisoformat(sprs[1]["start"]) + dt.timedelta(days=2)), proj_caps["PMN"][0], "In Progress"
        used_ts.add(e["ts"])
        e = pmn_done[0]                                             # a Done epic with every planning fact
        e["ts"], e["dd"], e["cp"] = sprs[0]["n"], self.d(dt.date.fromisoformat(sprs[0]["start"]) + dt.timedelta(days=5)), proj_caps["PMN"][1]
        e["ip"], e["vl"], e["edct"], e["cal"] = 4, 5, 9, 9
        used_ts.add(e["ts"])

    def anchor_bugs(self, bugs):
        today, r = self.today, self.r
        pmn = [b for b in bugs if b["p"] == "PMN"]
        open_cfb = [b for b in pmn if b.get("cfb") and b["s"] in OPEN_STATUSES]
        for i in range(max(0, 6 - len(open_cfb))):
            b = {"k": self.key("PMN"), "p": "PMN", "cr": self.d(today - dt.timedelta(days=3 + 5 * i)), "s": "In Progress", "pr": "P2", "tm": TEAMS["PMN"][0], "cfb": 1, "rb": 1, "sf": 1, "inc": 2.0, "ud": self.d(today - dt.timedelta(days=1))}
            bugs.append(b)
        for b in bugs:                                              # every open CFB carries a last-update day and both flags the Refresh test reads
            if b.get("cfb") and b["s"] in OPEN_STATUSES and b["p"] == "PMN":
                b["rb"] = b["sf"] = 1
                b.setdefault("inc", 1.0)
                b.setdefault("ud", self.d(today - dt.timedelta(days=2)))
                b.pop("ax", None)
                b.pop("rg", None)
        done_cfb = [b for b in bugs if b.get("cfb") and b["s"] == "Done" and b.get("cl") and b.get("sf") and b.get("rb") and b.get("inc") is not None]
        for i in range(max(0, 2 - len(done_cfb))):
            cr = today - dt.timedelta(days=40 + i)
            bugs.append({"k": self.key("PMN"), "p": "PMN", "cr": self.d(cr), "s": "Done", "pr": "P3", "rd": self.d(cr + dt.timedelta(days=10)), "rs": "Fixed", "tm": TEAMS["PMN"][1],
                         "cfb": 1, "rb": 1, "sf": 1, "inc": 3.0, "cl": self.d(cr + dt.timedelta(days=11))})
        pm = [b for b in bugs if b["p"] == "PMN" and not b.get("cfb") and not b.get("ax") and b["s"] in OPEN_STATUSES]
        assert pm, "no plain open PMN bug"
        bugs.sort(key=lambda b: -int(b["k"].split("-")[1]))

    def anchor_deps(self, epics, deps, ext):
        scope = [e for e in epics if e["fv"] == [CURRENT] and e["p"] == "PMN" and e["s"] != "Done"]
        provider = next(e for e in scope if e.get("cp") and e.get("ts") and e["s"] == "In Progress")
        other = next(e for e in epics if e["fv"] == [CURRENT] and e["p"] != "PMN" and e["s"] != "Done")
        if not any(d[1] == provider["k"] for d in deps):
            deps.append([other["k"], provider["k"], "D"])
            deps.sort(key=lambda d: (d[0], d[1]))
        # ---- direction against the selected scope (no random draw, fixed fictitious keys, so no other record moves). In scope = release CURRENT; outside = any other release, another project the page
        # does not hold, or another issue type. The pairs: inbound provider that is a Task / Bug / Story / Capability / an epic the page does not hold (with and without planning data), a Done
        # inbound provider (must not count), an outbound dependent that is a Task / Story, and an outbound Done dependent (must not count).
        dd = next(e["dd"] for e in epics if e.get("dd") and e["fv"] == [CURRENT])
        far = {"EXA-97001": ("Task", "In Progress", None), "EXB-97002": ("Bug", "New", None), "PMN-97003": ("Story", "In Progress", dd), "EXA-97004": ("Capability", "New", None),
               "EXC-97005": ("Epic", "In Progress", None), "EXA-97006": ("Task", "Done", None), "EXB-97007": ("Task", "In Progress", None), "EXA-97008": ("Story", "New", None),
               "EXD-97009": ("Task", "Done", None)}
        for k, (ty, st, due) in far.items():
            assert k not in ext and not any(e["k"] == k for e in epics), k
            ext[k] = {"p": k.split("-")[0], "t": f"Far-end {ty} {k[-4:]}", "s": st, "fv": [], "tm": [], "ud": self.d(self.today - dt.timedelta(days=3)), "ty": ty, **({"dd": due} if due else {})}
        live = [e for e in scope if e["k"] != provider["k"]][:8]
        add = [[live[0]["k"], "EXA-97001", "D"], [live[1]["k"], "EXB-97002", "B"], [live[1]["k"], "PMN-97003", "D"], [live[2]["k"], "EXA-97004", "DB"], [live[3]["k"], "EXC-97005", "D"],
               [live[4]["k"], "EXA-97006", "D"],                               # inbound, provider Done: not open
               ["EXB-97007", live[5]["k"], "B"], ["EXA-97008", live[5]["k"], "D"], ["EXA-97008", live[6]["k"], "D"],      # outbound: a Task and a Story outside scope wait on providers in scope
               ["EXD-97009", live[7]["k"], "D"]]                                # outbound, dependent Done: not open
        # ---- Blocked by External: an item in scope (the dependent) waits on a PROVIDER whose Jira project is not a selected project and is not CXCROSS. Untracked projects (EXA, EXB, EXC above, and EXE here)
        # count; a CXCROSS provider never counts; OLDCXCROSS is not CXCROSS and counts; a provider in a selected project never counts (PMN-97003 above is a Story of PMN outside the release, and a held PMN epic
        # outside the release below). A held epic of CXCO outside the release is a provider in an UNSELECTED tracked project when only PMN is selected (counts) and in a selected project when CXCO is selected
        # (does not). Two Done pairs must not count: an external provider that is Done, and a Done dependent. Fixed keys and fixed picks (the first matching epic), no random draw.
        more = {"CXCROSS-97010": ("Task", "In Progress"), "CXCROSS-97015": ("Epic", "New"), "OLDCXCROSS-97014": ("Task", "New"), "EXE-97013": ("Epic", "In Progress"), "EXA-97016": ("Bug", "New"),
                "EXE-97017": ("Task", "Done"), "EXE-97018": ("Task", "In Progress"), "PMN-97019": ("Story", "In Progress")}
        for k, (ty, st) in more.items():
            assert k not in ext and not any(e["k"] == k for e in epics), k
            ext[k] = {"p": k.split("-")[0], "t": f"Far-end {ty} {k[-4:]}", "s": st, "fv": [], "tm": [], "ud": self.d(self.today - dt.timedelta(days=3)), "ty": ty}
        scope_keys = {x["k"] for x in scope}
        sel_pmn = next(e for e in epics if e["p"] == "PMN" and CURRENT not in e["fv"] and e["s"] != "Done" and e["k"] not in scope_keys)
        sel_cxco = next(e for e in epics if e["p"] == "CXCO" and CURRENT not in e["fv"] and e["s"] != "Done")
        done_dep = next(e for e in epics if e["p"] == "PMN" and e["fv"] == [CURRENT] and e["s"] == "Done")
        add += [[live[1]["k"], "CXCROSS-97010", "D"], [live[2]["k"], "CXCROSS-97015", "B"], [live[3]["k"], "OLDCXCROSS-97014", "D"], [live[0]["k"], "EXE-97013", "D"], [live[4]["k"], "EXA-97016", "D"],
                [live[5]["k"], sel_pmn["k"], "D"], [live[6]["k"], sel_cxco["k"], "D"], [live[2]["k"], sel_cxco["k"], "B"],
                [live[7]["k"], "EXE-97017", "D"], [done_dep["k"], "EXE-97018", "D"]]
        # ---- Internal at any issue type: a Story of PMN (a selected project) blocks, and waits on, PMN epics of the release that deliver no CXCROSS capability: neither pair is epic-to-epic, neither involves CXCROSS,
        # so both are Internal (a PMN-only view keeps them under Internal, not under All alone)
        pmn_plain = [e["k"] for e in scope if e["p"] == "PMN" and not (e.get("cp") or "").startswith("CXCROSS-") and e["s"] != "Done"]
        add += [[pmn_plain[0], "PMN-97019", "D"], ["PMN-97019", pmn_plain[1], "B"]]
        have = {(d[0], d[1]) for d in deps}
        deps += [x for x in add if (x[0], x[1]) not in have]
        deps.sort(key=lambda d: (d[0], d[1]))

    # ---- bugs
    def bugs(self, epics, projects=None) -> list:
        r, today = self.r, self.today
        since = self.windows[RELEASES[0]][0]
        out = []
        for proj in projects or BASE_PROJECTS:
            for _ in range(BUGS_PER_PROJECT[proj]):
                cr = self.between(since, today)
                age = (today - cr).days
                is_open = r.random() < (.9 if age < 10 else .5 if age < 30 else .12 if age < 120 else .03)
                if is_open:
                    s = self.pick(["New", "Ready for Dev", "In Progress", "Validation"], [45, 20, 25, 10])
                else:
                    s = self.pick(["Done", "Resolved", "Ready for Deploy"], [85, 10, 5])
                b = {"k": self.key(proj), "p": proj, "cr": self.d(cr), "s": s}
                pr = self.pick(["P1", "P2", "P3", "P4", "None", None], [10, 35, 35, 15, 3, 2])
                if pr:
                    b["pr"] = pr
                if not is_open:
                    rd = min(self.generated_day, cr + dt.timedelta(days=r.randint(1, 60)))      # a baked snapshot holds nothing closed after its own date
                    b["rd"] = self.d(rd)
                    b["rs"] = self.pick(["Fixed", "Not a bug", "Won't Fix", "Duplicate", "Cannot Reproduce", "Limitation", "Fixed - Config", "Works as Designed"], [55, 14, 6, 8, 6, 4, 4, 3])
                if r.random() < .9:
                    b["tm"] = r.choice(TEAMS_ALL[proj])
                if r.random() < .06:
                    b["rg"] = 1
                if r.random() < .12:
                    b["ax"] = 1
                if r.random() < .09:
                    b["cfb"] = 1
                    via_rep, via_case = r.random() < .8, r.random() < .9
                    if not (via_rep or via_case):
                        via_rep = True
                    if via_rep:
                        b["rb"] = 1
                    if via_case:
                        b["sf"] = 1
                    if r.random() < .8:
                        b["inc"] = float(r.randint(0, 12))
                    if not is_open and "rd" in b and r.random() < .9 and s == "Done":
                        b["cl"] = self.d(min(self.generated_day, dt.date.fromisoformat(b["rd"]) + dt.timedelta(days=r.randint(0, 3))))
                    if s == "Ready for Deploy" and "rd" in b:
                        b["rtd"] = b["rd"]
                    if is_open and r.random() < .6:
                        b["ud"] = self.d(today - dt.timedelta(days=r.randint(0, 15)))
                if not b.get("cfb") and s == "Done" and "rd" in b and int(b["k"].split("-")[1]) % 10:      # every other Done bug has a Closed date too (verification passed), but one in ten does not (it was resolved without it): no random draw, so nothing else in the fixture moves
                    b["cl"] = self.d(min(self.generated_day, dt.date.fromisoformat(b["rd"]) + dt.timedelta(days=int(b["k"].split("-")[1]) % 4)))
                out.append(b)
        # a few fixed anchors so every table has a subject whatever the random draw gave
        out.sort(key=lambda b: -int(b["k"].split("-")[1]))
        return out

    def cfbx(self, bugs, projects=None) -> dict:
        r = self.r
        res = {}
        for b in bugs:
            if not b.get("cfb"):
                continue
            rec = {"t": f"{r.choice(WORDS_A)} {r.choice(WORDS_B)} reports a wrong value", "rca": 1 if r.random() < .4 else 0}
            if rec["rca"] and r.random() < .6:
                rec["rt"] = "The cause was a missed null check in the synthetic job; fixed and verified."
            if r.random() < .15:
                rec["rv"] = r.choice(["A", "N"])
            if r.random() < .12:
                rec["lk"] = [f"{b['p']}-{self.num()}"]
            res[b["k"]] = rec
        open_cfb = [b for b in bugs if b.get("cfb") and b["s"] not in ("Done", "Ready for Deploy", "Closed", "Resolved", "Removed")]
        return {"bugs": res, "templates": len(RCA_TEMPLATES), "tpl": [h53(norm_text(t)) for t in RCA_TEMPLATES], "allOpen": len(open_cfb) + 5,
                "allOpenByProject": {**{p: sum(1 for b in open_cfb if b["p"] == p) for p in projects or BASE_PROJECTS}, "EXA": 3, "EXB": 2}, "pulledAt": il_stamp(self.generated_day, 0, 36)}

    # ---- the four proactive Pods KPIs (Not Started, Due in 7 Days; Dependencies, Due in 7 Days; Pods With Uneven Workload; In-Progress Epics Without a Pod Label): FIXED cases, no random draw, fictitious
    # team and pod names, every date relative to the AS-OF day (the generated day, which is what the page calls today). Keys start at 96001, clear of the random counter and of the 97xxx far ends.
    # The first 27.1 sprint ends on as-of + 6 (the release started 23 days before `today`, as-of is today - 2) and the second on as-of + 27: the 'later date counts' cases rely on both ends.
    def proactive_epics(self, epics, by_rel, used_ts):
        asof, sp = self.generated_day, by_rel[CURRENT]
        s1, s2 = sp[0], sp[1]
        assert dt.date.fromisoformat(s1["end"]) == asof + dt.timedelta(days=6) and dt.date.fromisoformat(s2["end"]) == asof + dt.timedelta(days=27), "the fixed cases need the sprint ends at as-of + 6 and + 27"
        used_ts.update([s1["n"], s2["n"]])
        n = [96000]
        keys: dict = {}

        def add(name, team, labels, status, dd=None, ts=None, c="Committed", nf=False, fv=None, ct=5, cat=None, cal=None, since=None) -> str:
            n[0] += 1
            k = f"PMN-{n[0]}"
            ws = self.windows[fv[0]][0] if since is not None else None                         # since: a closed release (the Took Over 10 Days cases): dd is then a day count from ITS start, and the epic was resolved 40 days after it
            e = {"k": k, "p": "PMN", "t": f"Fixed case {name}", "s": status, "fv": list(fv or [CURRENT]), "c": c, "tm": [team], "ai": False, "m": None, "rd": None,
                 "cr": self.d((ws if ws else asof) - dt.timedelta(days=60 if not ws else 10)), "cat": cat, "ad": {(fv or [CURRENT])[0]: self.d(ws if ws else asof - dt.timedelta(days=22))}, "ts": ts["n"] if ts else None,
                 "dd": self.d((ws if ws else asof) + dt.timedelta(days=dd)) if dd is not None else None, "ud": self.d(asof)}
            if status == "Done":
                e["rd"] = self.d(ws + dt.timedelta(days=40) if ws else asof - dt.timedelta(days=1))
                if ct is not None:                                                               # ct: the cycle time in days (EDCT); None: a Done epic with no cycle time yet
                    e["ip"], e["vl"], e["edct"], e["cal"] = ct, 0, ct, ct if cal is None else cal                  # cal: the calendar days (a different number from the EDCT: the tile reads the EDCT)
            if labels:
                e["pl"] = list(labels)
            if nf:
                e["nf"] = 1
            epics.append(e)
            keys[name] = k
            return k

        PLAN = 10                                                                              # the Pod health tiles count the epics planned in the selected cycles: the cases of 2 to 4 are planned at as-of + 10 (inside Delivery Cycle 1, and so in the combined view)
        ns = "Team Seed Ns"                                                                   # 1. not started, planned in [as-of, as-of + 7]
        add("ns_0", ns, ["Pod-Ns-A"], "Ready for Dev", 0)                                     # in: today
        add("ns_7", ns, ["Pod-Ns-A"], "New", 7)                                               # in: the last day
        add("ns_8", ns, ["Pod-Ns-A"], "New", 8)                                               # out: one day after
        add("ns_later_in", ns, ["Pod-Ns-B"], "In Definition", -5, s1)                         # out: the due date is past; the Target Sprint (ends at +6) is ignored because there is a due date
        add("ns_later_out", ns, ["Pod-Ns-B"], "Candidate", 3, s2)                             # in: the due date is inside; the Target Sprint (ends at +27) is ignored because there is a due date
        add("ns_ts_only", ns, None, "Ready for Dev", None, s1)                                # in: the Target Sprint alone, no pod label
        add("ns_in_progress", ns, None, "In Progress", 0)                                     # out: not a not-started status
        add("ns_done", ns, None, "Done", 0)                                                   # out: Done
        add("ns_stretch", ns, None, "New", 2, c="Stretch")                                    # a Stretch epic is in the Cycles numbers like any other
        add("ns_yesterday", ns, None, "Ready for Dev", -1)                                    # out: overdue, not due soon
        add("ns_other_release", ns, None, "New", 1, fv=["27.2"])                              # out of 27.1 (in the scope of 27.2)

        def team(name, spec, c="Committed"):                                                   # spec: [(pod label, in progress, validation, other open epics)]; c: the Commitment Type
            for lab, ip, vl, other in spec:
                for i in range(ip):
                    add(f"{name}:{lab}:ip{i}", name, [lab], "In Progress", PLAN, c=c)
                for i in range(vl):
                    add(f"{name}:{lab}:vl{i}", name, [lab], "Validation", PLAN, c=c)
                for i in range(other):
                    add(f"{name}:{lab}:new{i}", name, [lab], "New", PLAN, c=c)

        team("Team Seed Lvl A", [("Pod-Lvl-A1", 2, 0, 0), ("Pod-Lvl-A2", 8, 2, 0), ("Pod-Lvl-A3", 0, 0, 1)])   # 2 vs 10 and a pod with none in-progress: flagged (10 of 12)
        team("Team Seed Lvl B", [("Pod-Lvl-B1", 3, 0, 0), ("Pod-Lvl-B2", 2, 0, 0)])                       # 3 vs 2: total 5, spread 20%: not flagged
        team("Team Seed Lvl C", [("Pod-Lvl-C1", 1, 0, 0), ("Pod-Lvl-C2", 4, 0, 0)])                       # 1 vs 4: total 5, spread 60%: flagged
        team("Team Seed Lvl D", [("Pod-Lvl-D1", 2, 0, 0), ("Pod-Lvl-D2", 2, 0, 0)])                       # 2 vs 2: not flagged
        team("Team Seed Lvl E", [("Pod-Lvl-E1", 0, 0, 1), ("Pod-Lvl-E2", 4, 0, 0)])                       # 0 vs 4: spread 100% but total 4: not evaluated
        team("Team Seed Lvl F", [("Pod-Lvl-F1", 8, 0, 0)])                                                # a single pod: never flagged
        team("Team Seed Lvl G", [("Pod-Lvl-G1", 3, 0, 0), ("Pod-Lvl-G2", 1, 0, 0), ("Pod-Lvl-G3", 1, 0, 0)])   # 3, 1, 1: spread 2 of 5 = 40% exactly: flagged; the two lightest tie
        team("Team Seed Lvl H", [("Pod-Lvl-H1", 4, 0, 0), ("Pod-Lvl-H2", 2, 0, 0)])                       # 4 vs 2: spread 33%: not flagged
        team("Team Seed Lvl I", [("Pod-Lvl-I1", 5, 0, 0)])                                                # a pod with Done epics only does not take part
        add("lvl_i2_done_a", "Team Seed Lvl I", ["Pod-Lvl-I2"], "Done", PLAN)
        add("lvl_i2_done_b", "Team Seed Lvl I", ["Pod-Lvl-I2"], "Done", PLAN)

        # 2b. Pods With More Than 3 Epics in Progress counts the status In Progress only (Validation is not counted). One team of four pods, all planned at as-of + 10, balanced for Pods With Uneven Workload (4, 4, 5, 4 in-progress: spread 1 of 17, not flagged,
        # so no other Pods tile moves): exactly 4 In Progress is over the level; 3 In Progress + 1 Validation, 3 + 2 and 4 Validation only are NOT (they were over the level while Validation counted).
        # Stretch epics are in the Cycles section like any other but outside the target scope, so the burnup, the release bars and the scope arithmetic of the other suites (cycle_filter_oracle's shrunk scope) do not move.
        team("Team Seed Wip", [("Pod-Wip-Four", 4, 0, 0), ("Pod-Wip-Mix1", 3, 1, 0), ("Pod-Wip-Mix2", 3, 2, 0), ("Pod-Wip-Val", 0, 4, 0)], c="Stretch")

        PLANNED_BEFORE = -3                                                                    # the providers of the waiting items are planned before their dependents (as-of - 3, inside Delivery Cycle 1): no schedule gap, and they are in the Pod health population
        wt = "Team Seed Wt"                                                                    # 3. providers for the waiting items
        add("wt_pod", wt, ["Pod-Wt-A"], "In Progress", PLANNED_BEFORE)                                        # provider with a pod label
        add("wt_nopod", wt, None, "In Progress", PLANNED_BEFORE)                                              # provider with no pod label
        add("wt_done", wt, ["Pod-Wt-A"], "Done", PLANNED_BEFORE)                                              # a Done provider: its pairs are not open
        add("wt_other", wt, ["Pod-Wt-B"], "In Progress", fv=["27.2"])                         # a provider outside the release 27.1

        np_ = "Team Seed Np"                                                                   # 4. in-progress, with and without a pod label (labels that look like issue keys are pods too)
        add("np_a", np_, ["POD-31"], "In Progress", PLAN)
        add("np_b", np_, ["POD-31"], "Validation", PLAN)
        add("np_c", np_, ["POD-32"], "In Progress", PLAN)
        for i in range(3):
            add(f"np_none{i}", np_, None, "In Progress", PLAN)
        add("np_val", np_, None, "Validation", PLAN)
        add("np_nfr", np_, None, "In Progress", PLAN, nf=True)                                      # a label that is not a pod label (NFR): still no pod label
        add("np_done", np_, None, "Done", PLAN)
        add("np_new", np_, None, "New", PLAN)
        for i in range(2):
            add(f"np2_none{i}", "Team Seed Np Small", None, "In Progress", PLAN)                    # two in-progress, none labelled: no share under 5

        # 5. Took Over 10 Days (the Cycles headline tile): Done epics planned in the selected cycles whose cycle time (EDCT) is MORE than 10 days, among those that have one and are outside the Issue Categories that
        # Cycle Time per Release leaves out (Maintenance, SOW). They live in the CLOSED release 26.4 (every date counted from its start, resolved 40 days after it), so no Done epic is added to the running release: the burnup
        # of 27.1 and the label geometry that other suites check do not move. All Stretch, one team, two pods and no pod.
        # Cycle 1 (planned at start + 10): 10 days (not over: the boundary; its calendar days are 12, which the tile must not read), 11 (over), 0 (a cycle time of 0 is a cycle time), 12 (over, other pod), 15 in another Issue
        # Category (over), 8 with no pod (over), Maintenance 20 and SOW 20 (left out; the Done epics with NO cycle time are in long_cycle_extras, not here), an In Progress epic that carries a 30 (not Done), and a Done
        # epic of 26.3 (outside the release). Cycle 2 (start + 60): 8 (over) and 7 (not).
        lng, R = "Team Seed Lng", ["26.4"]
        add("lng_10", lng, ["Pod-Lng-A"], "Done", 10, c="Stretch", ct=10, cal=12, fv=R, since=1)
        add("lng_11", lng, ["Pod-Lng-A"], "Done", 10, c="Stretch", ct=11, fv=R, since=1)
        add("lng_0", lng, ["Pod-Lng-A"], "Done", 10, c="Stretch", ct=0, fv=R, since=1)
        add("lng_12", lng, ["Pod-Lng-B"], "Done", 10, c="Stretch", ct=12, fv=R, since=1)
        add("lng_15_feature", lng, ["Pod-Lng-B"], "Done", 10, c="Stretch", ct=15, cat="Product - Feature work", fv=R, since=1)
        add("lng_nopod_11", lng, None, "Done", 10, c="Stretch", ct=11, fv=R, since=1)
        add("lng_maint_20", lng, ["Pod-Lng-B"], "Done", 10, c="Stretch", ct=20, cat="Maintenance", fv=R, since=1)
        add("lng_sow_20", lng, ["Pod-Lng-B"], "Done", 10, c="Stretch", ct=20, cat="SOW", fv=R, since=1)
        k_open = add("lng_open_30", lng, ["Pod-Lng-A"], "In Progress", 10, c="Stretch", fv=R, since=1)
        next(e for e in epics if e["k"] == k_open)["edct"] = 30                                  # not Done: its cycle time is not read
        add("lng_other_release", lng, ["Pod-Lng-A"], "Done", 10, c="Stretch", ct=30, fv=["26.3"], since=1)
        add("lng_dc2_11", lng, ["Pod-Lng-A"], "Done", 60, c="Stretch", ct=11, fv=R, since=1)
        add("lng_dc2_10", lng, ["Pod-Lng-A"], "Done", 61, c="Stretch", ct=10, fv=R, since=1)
        # a pod whose only Done epic is not in the population because it is in the Maintenance Issue Category (the sub line has nothing to count)
        add("lng_solo_maint_20", "Team Seed Lng Solo", ["Pod-Lng-Solo-B"], "Done", 10, c="Stretch", ct=20, cat="Maintenance", fv=R, since=1)
        self.fixed = keys

    def proactive_deps(self, epics, deps, ext):
        asof, sp = self.generated_day, [s for s in self.sprints(set()) if s["rel"] == CURRENT]
        s1, s2 = sp[0], sp[1]
        K = self.fixed
        far = {                                                                                # key: (type, status, due offset or None, Target Sprint)
            "EXA-96101": ("Story", "New", 7, None),          # in: due on the last day, provider with a pod label
            "EXA-96102": ("Task", "In Progress", 8, None),   # out: one day after
            "EXA-96103": ("Story", "New", None, s1),         # in: the Target Sprint alone (ends at +6), provider with no pod label
            "EXB-96104": ("Task", "New", 0, None),           # in once: due today, waits on both providers (appears under both)
            "EXB-96105": ("Story", "Done", 2, None),         # out: the waiting item is Done
            "EXB-96106": ("Task", "New", 3, None),           # out: the provider is Done
            "EXA-96107": ("Task", "New", 3, None),           # out: the provider is in another release
            "EXB-96108": ("Bug", "New", -1, None),           # out: due yesterday
            "EXA-96109": ("Story", "New", 7, s2),            # in: the due date wins over the Target Sprint (ends at +27)
        }
        for k, (ty, st, off, ts) in far.items():
            assert k not in ext and not any(e["k"] == k for e in epics), k
            ext[k] = {"p": k.split("-")[0], "t": f"Fixed waiting {ty} {k[-3:]}", "s": st, "fv": [], "tm": [], "ud": self.d(asof), "ty": ty,
                      **({"dd": self.d(asof + dt.timedelta(days=off))} if off is not None else {}), **({"ts": ts["n"]} if ts else {})}
        add = [["EXA-96101", K["wt_pod"], "D"], ["EXA-96102", K["wt_pod"], "D"], ["EXA-96103", K["wt_nopod"], "B"], ["EXB-96104", K["wt_pod"], "D"], ["EXB-96104", K["wt_nopod"], "D"],
               ["EXB-96105", K["wt_pod"], "D"], ["EXB-96106", K["wt_done"], "D"], ["EXA-96107", K["wt_other"], "D"], ["EXB-96108", K["wt_pod"], "D"], ["EXA-96109", K["wt_nopod"], "D"],
               [K["ns_7"], K["wt_pod"], "D"]]                                                  # an epic (due on the last day) waits too: in
        have = {(d[0], d[1]) for d in deps}
        deps += [x for x in add if (x[0], x[1]) not in have]
        deps.sort(key=lambda d: (d[0], d[1]))

    # ---- links
    def links(self, epics, bugs):
        r = self.r
        pool = [e for e in epics if e["fv"][0] in (CURRENT, "26.4", "27.2")]
        keys = {e["k"] for e in epics}
        ext = {}
        for i in range(10):
            p = r.choice(["EXA", "EXB", "EXC", "EXD"])
            k = self.key(p)
            ext[k] = {"p": p, "t": f"{r.choice(WORDS_A)} far-end {r.choice(WORDS_B)}", "s": r.choice(["New", "In Progress", "Done"]), "fv": [r.choice([CURRENT, "27.2"])],
                      "tm": [r.choice(sum(TEAMS.values(), []))], "ud": self.d(self.today - dt.timedelta(days=r.randint(0, 20))), "ty": r.choice(["Epic", "Story", "Task"])}
        deps, seen = [], set()
        for _ in range(110):
            a, b = r.choice(pool), r.choice(pool + [{"k": k} for k in list(ext)[:6]])
            if a["k"] == b["k"] or (a["k"], b["k"]) in seen:
                continue
            seen.add((a["k"], b["k"]))
            deps.append([a["k"], b["k"], r.choice(["D", "D", "B", "DB"])])
        for k in list(ext)[6:]:
            deps.append([r.choice(pool)["k"], k, "D"])
        deps.sort(key=lambda d: (d[0], d[1]))
        sdeps, sinfo = [], {}
        for _ in range(30):
            a, b = self.key(r.choice(BASE_PROJECTS)), self.key(r.choice(BASE_PROJECTS))
            parent = r.choice(pool)["k"]
            sinfo[a] = {"s": r.choice(["New", "In Progress", "Done"]), "ty": r.choice(["Story", "Task", "Bug"]), "par": parent}
            sinfo[b] = {"s": r.choice(["New", "In Progress", "Done", "Removed"]), "ty": r.choice(["Story", "Task", "Test"])}
            sdeps.append([a, b, r.choice(["B", "D"]), [parent]])
        open_bugs = [b for b in bugs if b["s"] not in ("Done", "Ready for Deploy", "Closed", "Resolved", "Removed")]
        eb = {}
        for e in r.sample([x for x in epics if x["fv"][0] == CURRENT], 40):
            eb[e["k"]] = [[b["k"], b["s"], b.get("pr", "P3")] for b in r.sample(open_bugs, r.randint(1, 3))]
        return deps, ext, sdeps, sinfo, eb

    # ---- capitalization rows "n,p,v,sp,cd,t,fb" (issue number, project index, value index, story points, closed day from the epoch, team index, fallback flag)
    def capitalization(self, start: dt.date, windows) -> dict:
        r, today = self.r, self.today
        epoch = dt.date.fromisoformat(EPOCH)
        teams = sorted({t for ts in TEAMS.values() for t in ts})
        rows = []
        total_days = (today - start).days
        for pi, proj in enumerate(BASE_PROJECTS):
            for _ in range(int(300 * EPICS_PER_RELEASE[proj] / 22) + 40):
                day = start + dt.timedelta(days=r.randint(0, total_days))
                v = r.randrange(len(CAP_VALUES)) if r.random() < .97 else -1
                sp = r.choice([0, 0, 1, 2, 3, 5, 8, 13]) if r.random() > .15 else 0
                t = teams.index(r.choice(TEAMS[proj])) if r.random() < .92 else -1
                rows.append((self.num(), pi, v, sp, (day - epoch).days, t, 1 if r.random() < .04 else 0))
        gap_end = self.windows["26.1"][0] - dt.timedelta(days=1)                   # enough issues in the left-out release for its "not plotted" link to be a range query, not a key list
        for _ in range(300):
            pi = r.randrange(len(BASE_PROJECTS))
            proj = BASE_PROJECTS[pi]
            day = start + dt.timedelta(days=r.randint(0, (gap_end - start).days))
            rows.append((self.num(), pi, r.randrange(len(CAP_VALUES)), r.choice([0, 1, 2, 3, 5, 8]), (day - epoch).days, teams.index(r.choice(TEAMS[proj])), 0))
        # the current quarter, the day before it and today carry rows too, so a delta refresh has neighbours
        qs = q_start(today)
        for i in range(4):                                         # PMN issues closed in the current quarter, whatever day of it today is
            d = qs + dt.timedelta(days=min((today - qs).days, i))
            rows.append((self.num(), 0, r.randrange(len(CAP_VALUES)), r.choice([1, 2, 3, 5]), (d - epoch).days, 0, 0))
        with self.stream("INT"):                                   # INT: its teams go after the sorted ones, so no other project's team index moves
            ri, pi = self.r, PROJECTS.index("INT")
            teams += TEAMS_ALL["INT"]
            for _ in range(int(300 * EPICS_PER_RELEASE["INT"] / 22) + 40):
                day = start + dt.timedelta(days=ri.randint(0, total_days))
                rows.append((self.num(), pi, ri.randrange(len(CAP_VALUES)) if ri.random() < .97 else -1, ri.choice([0, 0, 1, 2, 3, 5, 8, 13]) if ri.random() > .15 else 0,
                             (day - epoch).days, teams.index(ri.choice(TEAMS_ALL["INT"])) if ri.random() < .92 else -1, 1 if ri.random() < .04 else 0))
            for _ in range(40):                                    # the left-out release, so INT has "not plotted" issues in Release mode
                day = start + dt.timedelta(days=ri.randint(0, (gap_end - start).days))
                rows.append((self.num(), pi, ri.randrange(len(CAP_VALUES)), ri.choice([0, 1, 2, 3, 5, 8]), (day - epoch).days, teams.index(ri.choice(TEAMS_ALL["INT"])), 0))
            for i in range(2):                                     # closed in the current quarter
                d = qs + dt.timedelta(days=min((today - qs).days, i))
                rows.append((self.num(), pi, ri.randrange(len(CAP_VALUES)), ri.choice([1, 2, 3, 5]), (d - epoch).days, teams.index(TEAMS_ALL["INT"][0]), 0))
        rows.sort(key=lambda x: -x[0])
        return {"start": self.d(start), "prefix": "Capitalize", "epoch": EPOCH, "projects": list(PROJECTS), "values": list(CAP_VALUES), "teams": teams,
                "rows": ";".join(",".join(str(x) for x in row) for row in rows), "pulledAt": il_stamp(self.generated_day, 0, 30)}


# ---------------------------------------------------------------- the escaping canary
CAP_LEVELS = ["Committed", "Stretch", "Target", "", "Committed", "Stretch", "", "Committed"]      # fictitious Commitment Levels, "" = not set; every project and release gets a spread


def canarify(data: dict) -> dict:
    """Put the two hostile strings into every free-text field the page renders. The mapping is consistent (the same text always becomes
    the same hostile text), so team filters, sprint lookups and capability names still match."""
    cache = {}

    def can(s):
        if not isinstance(s, str) or not s:
            return s
        if s not in cache:
            cache[s] = f"{s} {CANARY_A if len(cache) % 2 == 0 else CANARY_B}"
        return cache[s]

    for e in data["epics"]:
        for f in ("t", "m", "cat", "ts"):
            if e.get(f):
                e[f] = can(e[f])
        e["tm"] = [can(x) for x in e["tm"]]
        if e.get("pl"):
            e["pl"] = [can(x) for x in e["pl"]]
    for b in data["bugs"]:
        for f in ("tm", "rs"):
            if b.get(f):
                b[f] = can(b[f])
    for s in data["sprints"]:
        s["n"] = can(s["n"])
    if data.get("cxPrio"):
        data["cxPrio"]["groups"] = [can(g) for g in data["cxPrio"]["groups"]]
        for m in data["cxPrio"]["map"].values():
            m["n"] = can(m["n"])
    for sec in ("capabilities",):
        data[sec] = {k: can(v) for k, v in data[sec].items()}
    for tab in ("hier", "capList", "ext"):
        for rec in data[tab].values():
            if rec.get("t"):
                rec["t"] = can(rec["t"])
            if rec.get("tm"):
                rec["tm"] = [can(x) for x in rec["tm"]]
            for f in ("ts", "cl"):
                if rec.get(f):
                    rec[f] = can(rec[f])
    for rec in data["cfbx"]["bugs"].values():
        rec["t"] = can(rec["t"])
        if rec.get("rt"):
            rec["rt"] = can(rec["rt"])
    data["cap"]["teams"] = [can(t) for t in data["cap"]["teams"]]
    data["cap"]["values"] = [can(v) for v in data["cap"]["values"]]                    # the Capitalize / Non Capitalize prefix still leads, so the page's rule is unchanged
    for e in data["capEpics"]:
        e[4] = can(e[4])
    for tab in ("hier", "capList"):                                                    # a fix version the release train does not know is rendered too
        for rec in data[tab].values():
            if rec.get("fv") is not None:
                rec["fv"] = list(rec["fv"]) + [can("Unscheduled")]
    for rec in data["cfbx"]["bugs"].values():
        if rec.get("lk"):
            rec["lk"] = [can(k) for k in rec["lk"]]
    for k, rows in data["eb"].items():
        rows[0][1] = can("Blocked")
        rows[0][2] = can("P9")
    for k in list(data["ext"])[:2]:
        data["ext"][k]["ty"] = can("Spike")
    data["podRx"] = {p: rx + "|" + CANARY_A for p, rx in data["podRx"].items()}
    for e in data["epics"][:8]:                                                        # statuses outside every class render too
        if e["s"] != "Done":
            e["s"] = can("Blocked")
    for b in data["bugs"][:12]:
        if b["s"] not in ("Done", "Ready for Deploy", "Resolved"):
            b["s"] = can("Blocked")
    return data



def long_cycle_extras(data: dict) -> None:
    """Two Done epics of the closed release 26.4 with NO cycle time (no EDCT yet), added to a copy of the payload by the Took Over 10 Days suite (cycle_pods_oracle.py). They are not in the stock fixture on purpose: a Done epic with no
    EDCT adds a fifth line to the Cycle Time per Release hover (\"The link lists N Done epics: M of them have no EDCT yet\"), which the word budget of link_guard.py does not allow, and every other suite would
    meet it. 'lng_no_ct' is in the same team and pod as the fixed cases (Team Seed Lng, Pod-Lng-B); 'lng_solo_no_ct' is the only Done epic of its pod (the sub line has nothing to count)."""
    src = next(e for e in data["epics"] if e["t"] == "Fixed case lng_12")
    n = 96200
    for name, team, pod in (("lng_no_ct", "Team Seed Lng", "Pod-Lng-B"), ("lng_solo_no_ct", "Team Seed Lng Solo", "Pod-Lng-Solo-A")):
        n += 1
        e = copy.deepcopy(src)
        e.update(k=f"PMN-{n}", t=f"Fixed case {name}", tm=[team], pl=[pod])
        for f in ("ip", "vl", "edct", "cal"):
            e.pop(f, None)
        data["epics"].append(e)

def make(today: dt.date | None = None, seed: int = 20261030, canary: bool = False) -> dict:
    data = Gen(today or il_today(), seed).build()
    return canarify(data) if canary else data


def product_sample(data: dict) -> dict:
    """Two fictitious non-CXone products built from the fictitious CXone data, each a payload of its own in the same shape (what build_dashboard.collect_product writes):
    PRD1 has dated releases 7.4 (Major), 7.4.1 (Minor, no dates) and 7.5 (Future); PRD2 has releases Z31.1 and Z31.2 and no dates at all. Nothing here is a real project's data."""
    import copy

    def one(project, src_project, rel_map, windows, derived, minor, major_conf):
        epics = []
        major_name = sorted(set(rel_map.values()))[0]
        for e in data["epics"]:
            if e["p"] != src_project:
                continue
            fv = [rel_map[v] for v in e["fv"] if v in rel_map and rel_map[v] == major_name]        # a product payload holds its running Major only
            if not fv:
                continue
            e2 = copy.deepcopy(e)
            e2["p"], e2["fv"] = project, fv
            e2["ad"] = {rel_map[k]: v for k, v in (e.get("ad") or {}).items() if k in rel_map}
            epics.append(e2)
        keys = {e["k"] for e in epics}
        bugs = [dict(copy.deepcopy(b), p=project) for b in data["bugs"] if b["p"] == src_project][:60]
        majors = sorted(set(rel_map.values()))
        names = [majors[0]]
        res = {"project": project, "rule": "v1", "asOf": data["generated"][:10], "override": False, "warnings": [], "closingOut": [], "candidates": [],
               "major": {"name": majors[0], "release": (windows.get(majors[0]) or [None, None])[1], "confidence": major_conf},
               "minor": {"name": minor, "release": None, "confidence": "HIGH"} if minor else None,
               "future": {"name": majors[1], "release": (windows.get(majors[1]) or [None, None])[1], "state": "planned"}}
        out = copy.deepcopy({k: v for k, v in data.items() if k not in ("epics", "bugs", "products", "productList")})
        out.update({"project": project, "resolution": res, "projects": [project], "releases": names, "current": majors[0], "provisional": names, "windows": {k: v for k, v in windows.items() if k in names}, "windowsDerived": derived,
                    "epics": epics, "bugs": bugs, "hier": {}, "capabilities": {}, "capList": {}, "capEpics": [], "cfbx": {}, "cap": {}, "deps": [], "ext": {}, "sdeps": [], "sinfo": {}, "eb": {}, "podRx": {}, "sprints": []})
        return out

    w = data["windows"]
    cxco_src = "CXCO"
    return {
        "PRD1": one("PRD1", cxco_src, {"27.1": "7.4", "27.2": "7.5"}, {"7.4": list(w["27.1"]), "7.5": list(w["27.2"])} if "27.2" in w else {"7.4": list(w["27.1"])}, [], "7.4.1", "HIGH"),
        "PRD2": one("PRD2", "CXSUP", {"27.1": "Z31.1", "27.2": "Z31.2"}, {}, [], None, "MEDIUM"),
    }


def render_page(data: dict, template: Path = LIVE_TEMPLATE) -> str:
    """The same substitution as build_dashboard.render(): one placeholder, compact JSON, `</` escaped."""
    fragment = Path(template).read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    assert fragment.count("/*__DATA__*/null") == 1
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "program_dashboard"))
    import usage_bundle                                                              # the browser port of the usage report, inlined the same way the build does
    import ft_calendar                                                                # the FT enablement events: fictitious ones, around the fixture's day
    page = usage_bundle.inline_into(fragment.replace("/*__DATA__*/null", payload))
    return ft_calendar.inline_into(page, payload=ft_sample(data))


def ft_sample(data: dict) -> dict:
    """A fictitious FT enablement calendar around today (clusters, change numbers and releases are made up): past and upcoming events of every status, a flag, a long cluster list and a 27.x event."""
    today = il_today()
    rows = [(-20, "done", "", "26.3", "EU2, EU3", "CHG9000001"), (-9, "done", "", "26.3", "NA1 (C6, C8, C9, C13, C18, C19)", "CHG9000002"), (-2, "done", "", "26.4", "M35", "CHG9000003"),
            (3, "appr", "", "26.4", "CA1", "CHG9000004"), (3, "appr", "", "26.4", "ZA1", "CHG9000005"), (3, "tent", "", "26.4", "EU2", "CHG9000006"), (3, "tent", "", "26.4", "EU3", "CHG9000007"),
            (6, "ready", "", "26.4", "B2, B32", "CHG9000008"), (7, "tent", "", "26.4", "UK2 - LO27", "CHG9000009"), (7, "appr", "hold", "26.4", "AU2", "CHG9000010"),
            (14, "tent", "", "26.4", "NA1 (C28, C33, C36, C54, C55, C56)", "CHG9000011"), (40, "tent", "", "27.1", "M35", "")]
    ev = []
    for off, s, f, r, t, c in rows:
        ks = list(dict.fromkeys(re.findall(r"\b(?:(?:NA|EU|UK|AU|JP|JO|KR|CA|ZA|AE)\d|LO\d+|B\d+|M\d+|C\d+)\b", t)))
        gs = list(dict.fromkeys(("Beta" if re.match(r"^(LO|B|M)\d+$", k) else k[:2]) for k in ks if not re.match(r"^C\d+$", k))) or ["C clusters"]
        title = f"Enable {r} FTs on {t} {c}".strip() if r != "27.1" else f"{r} FT Enablement on {t}"
        ev.append({"d": (today + dt.timedelta(days=off)).isoformat(), "s": s, "f": f, "r": r, "t": t, "c": c, "n": "", "k": ks, "g": gs, "raw": title})
    return {"asOf": data["generated"], "events": ev}      # the fixture's own stamp, not the clock: two loads a minute apart must draw the same "as of" (usage_the_state_and_the_page_are_the_same_with_and_without_logging compares every word)



def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out", help="output file: .html renders the page, anything else writes the payload as JSON")
    ap.add_argument("--template", default=str(LIVE_TEMPLATE))
    ap.add_argument("--canary", action="store_true")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today, Israel time)")
    a = ap.parse_args()
    data = make(dt.date.fromisoformat(a.today) if a.today else None, canary=a.canary)
    Path(a.out).write_text(render_page(data, Path(a.template)) if a.out.endswith(".html") else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {a.out}: {len(data['epics'])} epics, {len(data['bugs'])} bugs, {data['cap']['rows'].count(';') + 1} capitalization rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
