"""Rebuilds the weekly pull request records of the past (pr_history.py) from GitHub's own timelines, so the trend card has history from the day it ships.

For every week end (a Sunday) it answers, for each pull request that names a Jira key of the dashboard's projects: was it open and not a draft that day, when had it been marked ready
for review, and had it had any activity in the 14 days before. The answers come from the timeline events GitHub keeps (created, ready for review, converted to draft, closed, merged,
reopened, commits, comments, reviews, labels, review requests, force pushes). The records are the same shape as the live ones, plus `rc: true` (rebuilt).

What is exact and what is not (the page says so under the chart):
  - open, draft and ready-for-review days are exact (they come from events);
  - "activity in the last 14 days" is as good as the event list: an edit of a title or description, or a push of old commits, is not an event here, so a rebuilt week can hold a little fewer
    pull requests than the live read would have shown that day;
  - releases and teams are those of the Jira issue TODAY, not that week (Jira keeps no easy history of them);
  - bots, the do-not-review and wip labels, and pull requests naming no key are excluded by today's state.
`--check-today` rebuilds today the same way and compares it with the live feed (the method's own test).

    python3 pr_history_backfill.py --from 2026-09-06 --to 2026-12-06 --out seed.json [--cache raw.json]
    python3 pr_history_backfill.py --check-today prs_live.json --cache raw.json

Needs a GitHub token (NICE_GH_READ_TOKEN, GH_TOKEN or a signed-in gh) and the Jira credentials of the build. Output holds counts and day numbers only: no title, number, repository or person.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "dashboards"))
import pr_aging as PRA  # noqa: E402
import pr_history as H  # noqa: E402

TYPES = "READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT, CLOSED_EVENT, MERGED_EVENT, REOPENED_EVENT, ISSUE_COMMENT, PULL_REQUEST_REVIEW, PULL_REQUEST_COMMIT, LABELED_EVENT, REVIEW_REQUESTED_EVENT, HEAD_REF_FORCE_PUSHED_EVENT"
ITEMS = """nodes { __typename
      ... on ReadyForReviewEvent { createdAt } ... on ConvertToDraftEvent { createdAt } ... on ClosedEvent { createdAt } ... on MergedEvent { createdAt } ... on ReopenedEvent { createdAt }
      ... on IssueComment { createdAt } ... on PullRequestReview { createdAt } ... on PullRequestCommit { commit { committedDate } } ... on LabeledEvent { createdAt }
      ... on ReviewRequestedEvent { createdAt } ... on HeadRefForcePushedEvent { createdAt } }"""
FIELDS = f"""id number title createdAt updatedAt closedAt isDraft headRefName bodyText
  author {{ __typename login }}
  repository {{ name }}
  labels(first: 10) {{ nodes {{ name }} }}
  timelineItems(first: 100, itemTypes: [{TYPES}]) {{ pageInfo {{ hasNextPage endCursor }} {ITEMS} }}"""
SEARCH = """query($q: String!, $after: String, $n: Int!) {
  rateLimit { cost remaining resetAt }
  search(query: $q, type: ISSUE, first: $n, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { %s } }
  }
}""" % FIELDS
MORE = f"""query($id: ID!, $after: String, $n: Int!) {{
  rateLimit {{ cost remaining resetAt }}
  node(id: $id) {{ ... on PullRequest {{ timelineItems(first: $n, after: $after, itemTypes: [{TYPES}]) {{ pageInfo {{ hasNextPage endCursor }} {ITEMS} }} }} }}
}}"""
KIND = {"ReadyForReviewEvent": "READY", "ConvertToDraftEvent": "DRAFT", "ClosedEvent": "CLOSED", "MergedEvent": "CLOSED", "ReopenedEvent": "REOPENED"}
MAX_EXTRA_PAGES = 8


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fetch(tok: str, keys, first_day: dt.date, last_day: dt.date, cache: Path | None) -> list:
    """Every pull request naming one of the keys that was open at some time from first_day to last_day (open now and active since two weeks before first_day, or closed since first_day)."""
    if cache and cache.is_file():
        log("raw pull requests read from", cache)
        return json.loads(cache.read_text())
    seen = {}
    active_since = (first_day - dt.timedelta(days=PRA.ACTIVE_DAYS + 1)).isoformat()
    PRA.QUERY = SEARCH

    def window(base: str, lo: dt.date, hi: dt.date) -> list:
        q = f"{base} created:{lo.isoformat()}..{hi.isoformat()} sort:created-asc"
        total = PRA.gql(tok, {"q": q, "after": None, "n": 1})["search"]["issueCount"]
        if total <= PRA.SEARCH_CAP or lo >= hi:
            nodes, found = PRA.search_all(tok, q)
            if len(nodes) != found:
                raise PRA.PrFeedError(f"GitHub reports {found} for one search, {len(nodes)} were received")
            return nodes
        mid = lo + (hi - lo) / 2
        return window(base, lo, mid) + window(base, mid + dt.timedelta(days=1), hi)

    for k in keys:
        for state, extra in (("open", f"updated:>={active_since}"), ("closed", f"closed:>={first_day.isoformat()}")):
            base = f"org:{PRA.ORG} is:pr is:{state} {extra} {k} in:title,body"
            got = window(base, dt.date(2015, 1, 1), last_day + dt.timedelta(days=1))
            log(f"{k} {state}: {len(got)}")
            for n in got:
                seen[n["id"]] = n
    nodes = list(seen.values())
    more = [n for n in nodes if n["timelineItems"]["pageInfo"]["hasNextPage"]]
    log(f"{len(nodes)} pull requests; {len(more)} with more than 100 timeline events")
    for n in more:
        after = n["timelineItems"]["pageInfo"]["endCursor"]
        for _ in range(MAX_EXTRA_PAGES):
            PRA.QUERY = MORE
            d = PRA.gql(tok, {"id": n["id"], "after": after, "n": 100})["node"]["timelineItems"]
            n["timelineItems"]["nodes"] += d["nodes"]
            if not d["pageInfo"]["hasNextPage"]:
                break
            after = d["pageInfo"]["endCursor"]
        else:
            n["truncated"] = True
    PRA.QUERY = SEARCH
    if cache:
        cache.write_text(json.dumps(nodes, separators=(",", ":")))
    return nodes


def topup_closed(tok: str, keys, lo: dt.date, hi: dt.date, cache: Path) -> int:
    """Adds to the cache the pull requests closed from lo to hi (the days before the first week's end, for the first week's closed ones). Returns how many were new."""
    nodes = json.loads(cache.read_text())
    have = {n["id"] for n in nodes}
    PRA.QUERY = SEARCH
    new = {}
    for k in keys:
        base = f"org:{PRA.ORG} is:pr is:closed closed:{lo.isoformat()}..{hi.isoformat()} {k} in:title,body"
        got, found = PRA.search_all(tok, f"{base} sort:created-asc")
        if len(got) != found or found >= PRA.SEARCH_CAP:
            raise PRA.PrFeedError(f"{k}: {found} reported, {len(got)} received (cap {PRA.SEARCH_CAP})")
        for n in got:
            if n["id"] not in have:
                new[n["id"]] = n
        log(f"{k} closed {lo}..{hi}: {len(got)}, {len(new)} new so far")
    more = [n for n in new.values() if n["timelineItems"]["pageInfo"]["hasNextPage"]]
    for n in more:
        after = n["timelineItems"]["pageInfo"]["endCursor"]
        for _ in range(MAX_EXTRA_PAGES):
            PRA.QUERY = MORE
            d = PRA.gql(tok, {"id": n["id"], "after": after, "n": 100})["node"]["timelineItems"]
            n["timelineItems"]["nodes"] += d["nodes"]
            if not d["pageInfo"]["hasNextPage"]:
                break
            after = d["pageInfo"]["endCursor"]
    PRA.QUERY = SEARCH
    cache.write_text(json.dumps(nodes + list(new.values()), separators=(",", ":")))
    return len(new)


def events(node: dict) -> list:
    """(timestamp, kind) of every timeline event, oldest first; kind is READY, DRAFT, CLOSED, REOPENED or ACT (any other activity)."""
    out = []
    for e in node["timelineItems"]["nodes"]:
        if not e:
            continue
        ts = e.get("createdAt") or (e.get("commit") or {}).get("committedDate")
        if ts:
            out.append((ts, KIND.get(e["__typename"], "ACT")))
    return sorted(out)


def state_on(node: dict, evs: list, d: dt.date) -> dict | None:
    """The pull request as it stood at the end of day d (Israel time): None when it was not open and ready for review then, else its ready-for-review day and last activity day."""
    ds = d.isoformat()
    created = PRA.day_il(node["createdAt"])
    if created > ds:
        return None
    upto = [(t, k) for t, k in evs if PRA.day_il(t) <= ds]
    is_open = not (not evs and node.get("closedAt") and PRA.day_il(node["closedAt"]) <= ds)
    for _, k in upto:
        if k == "CLOSED":
            is_open = False
        elif k == "REOPENED":
            is_open = True
    if not is_open:
        return None
    draft_events = [k for _, k in evs if k in ("READY", "DRAFT")]
    draft = node.get("isDraft") if not draft_events else draft_events[0] == "READY"       # how it began: a first READY event means it began as a draft
    ready = created
    for t, k in upto:
        if k == "READY":
            draft, ready = False, PRA.day_il(t)
        elif k == "DRAFT":
            draft = True
    if draft:
        return None
    return {"ra": ready, "up": max([created] + [PRA.day_il(t) for t, _ in upto])}


def open_on(node: dict, evs: list, d: dt.date) -> bool:
    """Open (not closed or merged) at the end of day d, whatever its draft state."""
    ds = d.isoformat()
    is_open = not (not evs and node.get("closedAt") and PRA.day_il(node["closedAt"]) <= ds)
    if PRA.day_il(node["createdAt"]) > ds:
        return False
    for t, k in evs:
        if PRA.day_il(t) <= ds:
            if k == "CLOSED":
                is_open = False
            elif k == "REOPENED":
                is_open = True
    return is_open


def closed_in_week(node: dict, evs: list, sunday: dt.date) -> bool:
    """Was it closed or merged in the week ending this Sunday (and not reopened since), ready for review when it closed, and active in the 14 days before? The live build applies the same rule
    (pr_aging.closed_in_pipe) to the pull requests it sees closed this week."""
    if open_on(node, evs, sunday):
        return False
    closes = [t for t, k in evs if k == "CLOSED" and PRA.day_il(t) <= sunday.isoformat()]
    close_ts = max(closes) if closes else node.get("closedAt")
    if not close_ts or not 0 <= (sunday - dt.date.fromisoformat(PRA.day_il(close_ts))).days < 7:
        return False
    draft_events = [k for _, k in evs if k in ("READY", "DRAFT")]
    draft = node.get("isDraft") if not draft_events else draft_events[0] == "READY"
    for t, k in evs:
        if t <= close_ts:
            if k == "READY":
                draft = False
            elif k == "DRAFT":
                draft = True
    return PRA.closed_in_pipe(node["createdAt"], [(t, k == "CLOSED") for t, k in evs], close_ts, bool(draft), PRA.ACTIVE_DAYS)      # the weeks it rebuilds were recorded under the 14-day rule


def build(nodes: list, days: list, keys, search) -> dict:
    """The records for the given days. Releases and teams come from Jira today."""
    rx, canon = PRA.key_regex(keys), {k.upper(): k for k in keys}
    kept = []
    for n in nodes:
        if PRA.is_bot(n) or PRA.SKIP_LABELS & {(x.get("name") or "").lower() for x in (n.get("labels") or {}).get("nodes") or []}:
            continue
        text = " ".join(filter(None, [n.get("title"), n.get("headRefName"), (n.get("bodyText") or "")[:3000]]))
        found = list(rx.finditer(text))
        if found:
            kept.append((n, events(n), sorted({canon[m.group(1).upper()] for m in found}), sorted({m.group(0).upper() for m in found})))
    log(f"{len(kept)} pull requests name a key and are not bots or labelled")
    ik = sorted({k for _, _, _, ks in kept for k in ks})
    teams, pods = {}, {}
    rel, unknown = PRA.release_lookup(search, ik, None, teams, pods, None)
    log(f"{len(ik)} Jira keys read, {unknown} unknown")
    recs = []
    for d in days:
        lst, gone = [], []
        for n, evs, pj, ks in kept:
            grp = {"pj": pj, "rl": sorted(set().union(*[rel.get(k, set()) for k in ks])), "tm": sorted(set().union(*[teams.get(k, set()) for k in ks]))}
            s = state_on(n, evs, d)
            if s and (d - dt.date.fromisoformat(s["up"])).days <= PRA.ACTIVE_DAYS:
                lst.append({**s, **grp})
            elif s is None and closed_in_week(n, evs, d):
                gone.append(grp)          # closed or merged in this week, after being ready and active: part of the week's population
        rec = H.snapshot({"at": f"{d.isoformat()}T12:00+00:00", "activeDays": PRA.ACTIVE_DAYS, "list": lst, "closedWeek": gone})
        rec["rc"] = True
        recs.append(rec)
        log(d.isoformat(), "week", rec["w"], f"{len(rec['e'])} open at the end, {len(rec['x'])} closed in the week")
    return {"since": recs[0]["d"], "weeks": recs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="first", default="2026-09-06", help="first week end (a Sunday)")
    ap.add_argument("--to", dest="last", default="2026-12-06", help="last week end (a Sunday)")
    ap.add_argument("--out")
    ap.add_argument("--cache")
    ap.add_argument("--topup-closed-from", help="add the pull requests closed from this day to the day before --from to the cache (the Monday of the first week)")
    ap.add_argument("--check-today", help="a live prs section (JSON file): rebuild today and compare")
    a = ap.parse_args(argv)
    import build_dashboard as BD
    keys = BD.PROJECTS + BD.PRODUCTS
    first, last = dt.date.fromisoformat(a.first), dt.date.fromisoformat(a.last)
    tok = PRA.token()
    if a.topup_closed_from:
        print("new pull requests added to the cache:", topup_closed(tok, keys, dt.date.fromisoformat(a.topup_closed_from), first - dt.timedelta(days=1), Path(a.cache)))
        return 0
    nodes = fetch(tok, keys, first, max(last, dt.date.today()), Path(a.cache) if a.cache else None)
    search = BD.E.Jira().search
    if a.check_today:
        live = json.loads(Path(a.check_today).read_text())
        day = dt.date.fromisoformat(live["at"][:10])
        rec = build(nodes, [day], keys, search)["weeks"][0]
        want = {(x["ra"], tuple(x["pj"])) for x in live["list"] if (day - dt.date.fromisoformat(x["up"])).days <= PRA.ACTIVE_DAYS and isinstance(x.get("rl"), list)}
        got = {(ra, tuple(rec["g"][gi][0])) for gi, ra in rec["e"]}
        from collections import Counter
        cw, cg = Counter(want_item for want_item in [(x["ra"], tuple(x["pj"])) for x in live["list"] if (day - dt.date.fromisoformat(x["up"])).days <= PRA.ACTIVE_DAYS]), Counter((ra, tuple(rec["g"][gi][0])) for gi, ra in rec["e"])
        both = sum((cw & cg).values())
        print(f"live feed {sum(cw.values())} open with activity, rebuilt {sum(cg.values())}; same (ready day, projects) in both: {both} ({100 * both / max(1, sum(cw.values())):.1f}% of live)")
        return 0
    days, d = [], first
    while d <= last:
        days.append(d)
        d += dt.timedelta(days=7)
    out = build(nodes, days, keys, search)
    if a.out:
        Path(a.out).write_text(json.dumps(out, separators=(",", ":")))
        log("written", a.out, len(json.dumps(out)), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
