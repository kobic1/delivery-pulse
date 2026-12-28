"""Open pull requests for the Needs Attention rule "Pull Requests Open More Than 3 Business Days".

One GraphQL search per Jira key (open, not draft, active in the last 14 days), paged by cursor. Nothing else is called: no REST search (its secondary rate limit trips after
about a dozen requests), no loop over repositories or people. The page does the ageing (business days, Israeli holidays) from the dates held here.

What is kept per pull request: repository, number, title, the day it became ready for review, the last activity day, the review state, the check state, the
Jira project keys found in its title, description or branch name and, once attach_releases has run, the releases (fix versions) of those issues or of their parent epics. No author and no reviewer is read or held (the dashboard holds no person).
The output lives in program_dashboard/build/, which is git-ignored: this repository is public and the titles are internal.

    python3 program_dashboard/pr_aging.py            # fetch and print the summary (needs NICE_GH_READ_TOKEN or GH_TOKEN, or a signed-in gh)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ORG = "nice-cxone"
ENDPOINT = "https://api.github.com/graphql"
PAGE = 20                               # with the review and check fields a page of 50 or more makes GitHub answer 502 (the check state alone takes 9 s at 50)
ACTIVE_DAYS = 14                        # the weekly trend card's population (open with some activity in the last 14 days) and the closed-week test; Needs Attention no longer uses it: since 2026-12-17 (owner) every open pull request is read, however long nobody touched it, so old pending reviews show
SEARCH_CAP = 1000                       # a GitHub search returns at most 1,000 results: a larger window is split in two, never truncated
MIN_QUOTA = 300                         # stop cleanly under this many remaining GraphQL points (the hourly budget is 5,000; one page costs 1)
BOTS = {"dependabot", "renovate", "copilot", "github-actions"}          # login without the [bot] suffix
SKIP_LABELS = {"do-not-review", "wip"}                                  # a pull request carrying one of these is not waiting for a review
IL = ZoneInfo("Asia/Jerusalem")
FULL_EVERY_HOURS = 24                   # a full read of every open pull request this often; in between only what changed is read and merged into the earlier list
DELTA_MARGIN_MINUTES = 120              # a delta read starts this long before the earlier read, so a pull request updated while that read ran is never missed
MAX_WAIT = 600                          # owner decision 2026-11-16: a refusal that asks for a wait (a secondary rate limit) is waited out up to 10 minutes
WAIT_BUDGET = 900                       # all the waiting of one read together (the build job has 60 minutes and the read itself takes about 4)
_waited = [0]                           # seconds waited so far in this read; collect() sets it back to 0
PUBLIC_REASON = "the GitHub read failed"            # all the page ever says about a failed read: the real reason (GitHub's own message, a status code) goes to the build log only, never into the payload, which the page embeds whole

FIELDS = """number title createdAt updatedAt isDraft reviewDecision headRefName bodyText
  author { __typename login }
  repository { name }
  latestReviews(first: 1) { totalCount }
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
  timelineItems(last: 1, itemTypes: [READY_FOR_REVIEW_EVENT]) { nodes { ... on ReadyForReviewEvent { createdAt } } }
  labels(first: 10) { nodes { name } }"""
QUERY = """query($q: String!, $after: String, $n: Int!) {
  rateLimit { cost remaining resetAt }
  search(query: $q, type: ISSUE, first: $n, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { %s } }
  }
}""" % FIELDS


class PrFeedError(Exception):
    """The pull request feed could not be read completely; the page then says so instead of showing an empty list."""


def token() -> str:
    """NICE_GH_READ_TOKEN (the read-only organisation token), else GH_TOKEN, else the signed-in gh CLI (a local run only)."""
    for name in ("NICE_GH_READ_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip()
    gh = shutil.which("gh") or os.path.expanduser("~/bin/gh")
    try:
        out = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        out = ""
    if out:
        return out
    raise PrFeedError("no GitHub token (set NICE_GH_READ_TOKEN)")


def refusal(exc: urllib.error.HTTPError) -> tuple[str, int]:
    """GitHub's own reason for a refusal (its message, short) and how many seconds it asks us to wait (0 when it does not say): the Retry-After header of a secondary rate limit, or
    the time to the reset of an exhausted hourly limit. Nothing here can hold a token: only the message text GitHub sends back is read."""
    try:
        msg = str(json.loads(exc.read() or b"{}").get("message", ""))
    except (ValueError, AttributeError, OSError):
        msg = ""
    h = getattr(exc, "headers", None) or {}
    wait = 0
    ra = str(h.get("Retry-After", ""))
    reset = str(h.get("x-ratelimit-reset", ""))
    if ra.isdigit():
        wait = int(ra)
    elif str(h.get("x-ratelimit-remaining", "")) == "0" and reset.isdigit():
        wait = max(0, int(reset) - int(time.time())) + 2
    return " ".join(msg.split())[:80], wait


def gql(tok: str, variables: dict, post=None, sleep=time.sleep) -> dict:
    """One GraphQL call. A 502/503/504 (GitHub timing out on a heavy page) is retried up to three times with a growing pause and a smaller page. A 403/429 that asks for a
    wait (a secondary rate limit: up to MAX_WAIT seconds, 10 minutes) is retried after that wait, at most three times and at most WAIT_BUDGET seconds of waiting in one read; any other refusal is a PrFeedError at once, naming GitHub's own reason (rate limit,
    access ...) so the page can say why. A GraphQL error is a PrFeedError at once; nothing is retried in a loop."""
    variables = dict(variables)
    for attempt in range(4):
        body = json.dumps({"query": QUERY, "variables": variables}).encode()
        req = urllib.request.Request(ENDPOINT, data=body, headers={"Authorization": f"bearer {tok}", "Content-Type": "application/json", "User-Agent": "delivery-pulse"})
        try:
            with (post or urllib.request.urlopen)(req, timeout=60) as r:
                res = json.loads(r.read())
            if res.get("errors") and attempt < 3 and "search" in (res.get("data") or {}):
                # a partial answer (GitHub timed the search out: a count with fewer or no rows): retry with a smaller page
                sleep(5 * 3 ** attempt); variables["n"] = max(5, variables["n"] // 2); continue
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (502, 503, 504) and attempt < 3:
                sleep(5 * 3 ** attempt); variables["n"] = max(5, variables["n"] // 2); continue
            if exc.code in (403, 429):
                why, wait = refusal(exc)
                if 0 < wait <= MAX_WAIT and attempt < 3 and _waited[0] + wait <= WAIT_BUDGET:
                    _waited[0] += wait
                    print(f"GitHub asks to wait {wait} s ({why or 'rate limit'}): waiting", flush=True)
                    sleep(wait); continue
                raise PrFeedError(f"GitHub answered {exc.code}" + (f": {why}" if why else "") + (f" (asks to wait {wait // 60} min)" if wait >= 60 else f" (asks to wait {wait} s)" if wait else "")) from None
            raise PrFeedError(f"GitHub answered {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < 3:
                sleep(5 * 3 ** attempt); continue
            raise PrFeedError(f"GitHub not reachable ({type(exc).__name__})") from None
    if res.get("errors") and not res.get("data"):
        raise PrFeedError("GitHub query error: " + str(res["errors"][0].get("message", ""))[:100])
    return res["data"]


def day_il(ts: str | None) -> str | None:
    """The Israel-local date (YYYY-MM-DD) of a GitHub UTC timestamp."""
    if not ts:
        return None
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(IL).date().isoformat()


def key_regex(keys) -> re.Pattern:
    """A Jira key of one of the dashboard's projects: whole-word, so INT-5 does not match inside CXINT-5 and WFM-5 not inside CXWFM-5."""
    alt = "|".join(sorted((re.escape(k) for k in keys), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])({alt})-\d+", re.I)


def is_bot(node: dict) -> bool:
    a = node.get("author") or {}
    login = (a.get("login") or "").lower()
    return a.get("__typename") == "Bot" or login.endswith("[bot]") or login in BOTS


def review_state(node: dict) -> str:
    """none (nobody has reviewed), commented, changes (changes requested), approved."""
    d = node.get("reviewDecision")
    if d == "APPROVED":
        return "approved"
    if d == "CHANGES_REQUESTED":
        return "changes"
    return "commented" if (node.get("latestReviews") or {}).get("totalCount") else "none"


def check_state(node: dict) -> str:
    """ok, fail, pend, or none when the last commit has no checks."""
    nodes = (node.get("commits") or {}).get("nodes") or []
    s = (((nodes[0] if nodes else {}).get("commit") or {}).get("statusCheckRollup") or {}).get("state")
    return {"SUCCESS": "ok", "FAILURE": "fail", "ERROR": "fail", "PENDING": "pend", "EXPECTED": "pend"}.get(s, "none")


def clock_start(node: dict) -> str:
    """The moment the wait began: the last time it was marked ready for review (a draft that became ready restarts the clock), else its creation."""
    ev = [x.get("createdAt") for x in (node.get("timelineItems") or {}).get("nodes") or [] if x and x.get("createdAt")]
    return day_il(ev[-1] if ev else node["createdAt"])


def reduce_nodes(nodes: list, keys, org: str = ORG) -> tuple[list, dict]:
    """Apply the exclusions, find the Jira keys and shape the compact records. Returns (records, counts); every dropped pull request is counted under its reason."""
    rx, out, cnt = key_regex(keys), [], {"drafts": 0, "bots": 0, "labelled": 0, "noKey": 0}
    canon = {k.upper(): k for k in keys}
    for n in nodes:
        if not n:
            continue
        if n.get("isDraft"):
            cnt["drafts"] += 1; continue
        if is_bot(n):
            cnt["bots"] += 1; continue
        if SKIP_LABELS & {(x.get("name") or "").lower() for x in (n.get("labels") or {}).get("nodes") or []}:
            cnt["labelled"] += 1; continue
        text = " ".join(filter(None, [n.get("title"), n.get("headRefName"), (n.get("bodyText") or "")[:3000]]))
        found = list(rx.finditer(text))
        pj = sorted({canon[m.group(1).upper()] for m in found})
        if not pj:
            cnt["noKey"] += 1; continue
        out.append({"r": n["repository"]["name"], "n": n["number"], "t": (n.get("title") or "")[:200], "ra": clock_start(n), "up": day_il(n.get("updatedAt")),
                    "rv": review_state(n), "ci": check_state(n), "pj": pj, "ik": sorted({m.group(0).upper() for m in found})})
    return out, cnt


def closed_in_pipe(created_at: str, events: list, closed_ts: str, was_draft: bool, active_days: int | None = None) -> bool:
    """Was a pull request that was closed or merged at `closed_ts` part of the week's pipe: ready for review (not a draft when it closed). Since 2026-12-17 there is no activity window
    (owner decision): a pull request nobody touched for weeks that is closed in a clean-up was waiting, so it counts. With `active_days` (the history backfill, which rebuilds the weeks
    recorded under the old rule) it must also have had activity in the `active_days` days before it closed. `events` is [(timestamp, is_close)] of its timeline; the close itself is not activity."""
    if was_draft:
        return False
    if active_days is None:
        return True
    before = [t for t, is_close in events if not is_close and t <= closed_ts] + [created_at]
    last = day_il(max(before))
    return (dt.date.fromisoformat(day_il(closed_ts)) - dt.date.fromisoformat(last)).days <= active_days


CLOSED_FIELDS = """number title createdAt closedAt isDraft headRefName bodyText
  author { __typename login }
  repository { name }
  labels(first: 10) { nodes { name } }
  timelineItems(last: 12, itemTypes: [CLOSED_EVENT, MERGED_EVENT, READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT, ISSUE_COMMENT, PULL_REQUEST_REVIEW, PULL_REQUEST_COMMIT, LABELED_EVENT, REVIEW_REQUESTED_EVENT, HEAD_REF_FORCE_PUSHED_EVENT]) {
    nodes { __typename ... on ClosedEvent { createdAt } ... on MergedEvent { createdAt } ... on ReadyForReviewEvent { createdAt } ... on ConvertToDraftEvent { createdAt } ... on IssueComment { createdAt }
      ... on PullRequestReview { createdAt } ... on PullRequestCommit { commit { committedDate } } ... on LabeledEvent { createdAt } ... on ReviewRequestedEvent { createdAt } ... on HeadRefForcePushedEvent { createdAt } } }"""
CLOSED_QUERY = QUERY.replace(FIELDS, CLOSED_FIELDS)


def reduce_closed(nodes: list, keys) -> list:
    """The week's closed pull requests that were in the pipe, as {"pj", "ik"} (the releases and teams are added by attach_releases). Same exclusions as reduce_nodes; nothing that identifies a pull request is kept."""
    rx, out = key_regex(keys), []
    canon = {k.upper(): k for k in keys}
    for n in nodes:
        if not n or not n.get("closedAt") or is_bot(n) or SKIP_LABELS & {(x.get("name") or "").lower() for x in (n.get("labels") or {}).get("nodes") or []}:
            continue
        text = " ".join(filter(None, [n.get("title"), n.get("headRefName"), (n.get("bodyText") or "")[:3000]]))
        found = list(rx.finditer(text))
        pj = sorted({canon[m.group(1).upper()] for m in found})
        if not pj:
            continue
        evs = []
        for e in (n.get("timelineItems") or {}).get("nodes") or []:
            ts = (e or {}).get("createdAt") or (((e or {}).get("commit") or {}).get("committedDate"))
            if ts:
                evs.append((ts, e["__typename"] in ("ClosedEvent", "MergedEvent")))
        if closed_in_pipe(n["createdAt"], evs, n["closedAt"], bool(n.get("isDraft"))):
            out.append({"pj": pj, "ik": sorted({m.group(0).upper() for m in found})})
    return out


def fetch_closed_week(tok: str, keys, since_day: dt.date, org: str = ORG, post=None, sleep=time.sleep) -> list:
    """The pull requests that mention one of the keys and were closed or merged from this day (Israel time; one day earlier in the search, which counts in UTC, and trimmed after) on, one search per key (split by closing date when GitHub reports more than its 1,000-result cap).
    The caller passes the first day of the last 7 days, so a build early in the week sees a whole week of closed pull requests, like the Monday-to-Sunday weeks of the history."""
    global QUERY
    seen, saved = {}, QUERY
    QUERY = CLOSED_QUERY
    def window(base: str, lo: dt.date, hi: dt.date) -> list:
        """One search of the pull requests closed from `lo` to `hi`: a window GitHub reports over the 1,000 cap is split in two by closing date, never cut. One day over the cap, or a count that differs from what arrived, is an error."""
        q = f"{base} closed:{lo.isoformat()}..{hi.isoformat()} sort:created-asc"
        total = gql(tok, {"q": q, "after": None, "n": 1}, post, sleep)["search"]["issueCount"]
        if total <= SEARCH_CAP or lo >= hi:
            nodes, found = search_all(tok, q, sleep, post)
            if len(nodes) != found or found > SEARCH_CAP:
                raise PrFeedError(f"GitHub reports {found} closed pull requests for one search, {len(nodes)} were received")
            return nodes
        mid = lo + dt.timedelta(days=(hi - lo).days // 2)
        return window(base, lo, mid) + window(base, mid + dt.timedelta(days=1), hi)
    try:
        for k in keys:
            base = f"org:{org} is:pr is:closed {k} in:title,body"
            for n in window(base, since_day - dt.timedelta(days=1), dt.datetime.now(IL).date() + dt.timedelta(days=1)):
                if n.get("closedAt") and day_il(n["closedAt"]) >= since_day.isoformat():
                    seen[(n["repository"]["name"], n["number"])] = n
    finally:
        QUERY = saved
    return list(seen.values())


def search_all(tok: str, query: str, sleep=time.sleep, post=None) -> tuple[list, int]:
    """Every pull request of one search, by cursor. Returns (nodes, issueCount GitHub reports). A window over the 1,000 cap is the caller's to split."""
    nodes, after, found = [], None, 0
    while True:
        d = gql(tok, {"q": query, "after": after, "n": PAGE}, post, sleep)
        rl = d["rateLimit"]
        if rl["remaining"] < MIN_QUOTA:
            raise PrFeedError(f"GitHub quota low ({rl['remaining']} left, resets {rl['resetAt']})")
        s = d["search"]
        found = s["issueCount"]
        nodes += [x for x in s["nodes"] if x]
        if not s["pageInfo"]["hasNextPage"]:
            return nodes, found
        after = s["pageInfo"]["endCursor"]
        sleep(0.3)


def fetch_nodes(tok: str, keys, org: str = ORG, post=None, sleep=time.sleep, mode: str = "full", since: str | None = None) -> tuple[list, int]:
    """The pull requests that mention one of the keys, from one search per key (the organisation has about 18,000 open pull requests, so a search of all of them is not an
    option). mode "full": every open, non-draft one, whatever its last activity (the old pending reviews are the point). mode "delta-open": the open ones of any draft state updated since `since` (UTC, ISO with time);
    mode "delta-closed": the closed or merged ones updated since `since` (they leave the list). A search that is over the cap is split by creation date. Raises when the count GitHub reports for a search and the
    count received differ: a short list is never passed off as the whole list. Returns (nodes without duplicates, the sum of the counts GitHub reported; a pull request that names two keys is counted by both searches)."""
    seen, total_found = {}, 0
    def window(base: str, lo: dt.date, hi: dt.date) -> tuple[list, int]:
        q = f"{base} created:{lo.isoformat()}..{hi.isoformat()} sort:created-asc"
        total = gql(tok, {"q": q, "after": None, "n": 1}, post)["search"]["issueCount"]
        if total <= SEARCH_CAP or lo >= hi:
            for attempt in range(3):
                nodes, found = search_all(tok, q, sleep, post)
                if len(nodes) == found:
                    return nodes, found
                sleep(5 * 3 ** attempt)     # the count and the rows come from different places: ask again before giving up
            raise PrFeedError(f"GitHub reports {found} pull requests for one search, {len(nodes)} were received")
        mid = lo + (hi - lo) / 2
        a, fa = window(base, lo, mid); b, fb = window(base, mid + dt.timedelta(days=1), hi)
        return a + b, fa + fb
    for k in keys:
        if mode == "full":
            base = f"org:{org} is:pr is:open draft:false {k} in:title,body"
        else:
            base = f"org:{org} is:pr is:{'open' if mode == 'delta-open' else 'closed'} updated:>={since} {k} in:title,body"
        nodes, found = window(base, dt.date(2015, 1, 1), dt.date.today() + dt.timedelta(days=1))
        total_found += found
        for n in nodes:
            seen[(n["repository"]["name"], n["number"])] = n
    return list(seen.values()), total_found


EPIC_TEAM, TEAM_NAME = "customfield_10040", "customfield_10098"      # Epic Team (multi-select, on epics) and Team Name (single select, on stories and bugs)


def own_teams(fields: dict) -> set:
    """The team(s) an issue carries itself: its Epic Team values, else its Team Name. Empty when it has neither."""
    got = {(v or {}).get("value") if isinstance(v, dict) else v for v in (fields.get(EPIC_TEAM) or [])}
    if not got - {None, ""}:
        tn = fields.get(TEAM_NAME)
        got = {tn.get("value") if isinstance(tn, dict) else tn}
    return {str(t) for t in got if t}


def release_lookup(search, keys: list, known: dict | None = None, teams_out: dict | None = None, pods_out: dict | None = None, pod_of=None) -> tuple[dict, int]:
    """The releases (Jira fix versions) of each issue key: its own, plus those of its parent epic (a pull request usually names a story, task or bug, whose release is the
    epic's). `search(jql, fields)` is the Jira search; `known` maps an epic key to its releases when the page already holds it (saves a call). Returns ({key: set of releases},
    number of keys Jira did not know). A key Jira rejects (a typo in a title) never fails the lot: the chunk is split until the bad key stands alone.
    With `teams_out` and/or `pods_out` (dicts the caller passes) it also fills {key: set of team names} (the team the issue carries itself, its Epic Team else its Team Name, else its
    parent epic's Epic Team) and {key: set of pod labels} (those of the epic: the issue itself when it is one, else its parent; `pod_of(project key, labels)` picks them). Reading those
    needs every key and every parent read, so `known` is then not used to skip a read."""
    extras = teams_out is not None or pods_out is not None
    rel, parent, bad = ({} if extras else {k: set(v) for k, v in (known or {}).items()}), {}, set()
    own, kind, pods = {}, {}, {}

    def read(batch: list, with_parent: bool) -> None:
        if not batch:
            return
        try:
            rows = search(f'key in ({", ".join(batch)})', ["fixVersions", "parent", "issuetype", "project", "labels", EPIC_TEAM, TEAM_NAME])
        except Exception:
            if len(batch) == 1:
                bad.add(batch[0]); return
            mid = len(batch) // 2
            read(batch[:mid], with_parent); read(batch[mid:], with_parent); return
        for i in rows:
            f = i["fields"]
            rel[i["key"]] = {v["name"] for v in f.get("fixVersions") or []}
            own[i["key"]] = own_teams(f)
            kind[i["key"]] = ((f.get("issuetype") or {}).get("name") or "")
            pods[i["key"]] = set(pod_of(((f.get("project") or {}).get("key") or ""), f.get("labels") or [])) if pod_of and kind[i["key"]] == "Epic" else set()
            pk = (f.get("parent") or {}).get("key")
            if pk and with_parent:
                parent[i["key"]] = pk

    todo = sorted({k for k in keys if k not in rel})
    for n in range(0, len(todo), 80):
        read(todo[n:n + 80], True)
    need = sorted({pk for pk in parent.values() if pk not in rel})
    for n in range(0, len(need), 80):
        read(need[n:n + 80], False)
    out = {k: set(rel.get(k, set())) | set(rel.get(parent.get(k), set())) for k in keys}
    if teams_out is not None:
        for k in keys:
            teams_out[k] = set(own.get(k) or own.get(parent.get(k)) or set())
    if pods_out is not None:
        for k in keys:
            pods_out[k] = set(pods.get(k) or (pods.get(parent.get(k)) if kind.get(parent.get(k)) == "Epic" else None) or set())
    unknown = len([k for k in keys if k not in rel])
    return out, unknown


def attach_releases(res: dict, search, known: dict | None = None, pod_of=None) -> dict:
    """Adds `rl` (sorted releases of the issues a pull request names, or of their parent epics) to every record and drops the working field `ik`. The page keeps only the pull
    requests of the selected release. `unknownKeys` counts the keys Jira did not know; a pull request left with no release is never listed (it belongs to no release)."""
    recs = res.get("list") or []
    fresh = [x for x in recs if "ik" in x]        # a record kept from an earlier read (delta mode) has its releases already
    gone = [x for x in res.get("closedWeek") or [] if "ik" in x]
    teams, pods = {}, {}
    rel, unknown = release_lookup(search, sorted({k for x in fresh + gone for k in x["ik"]}), known, teams, pods, pod_of)
    for x in gone:                                    # the week's closed pull requests keep only the group the page filters by: projects, releases, teams
        x["rl"] = sorted(set().union(*[rel.get(k, set()) for k in x["ik"]]))
        x["tm"] = sorted(set().union(*[teams.get(k, set()) for k in x["ik"]]))
        x.pop("ik", None)
    for x in fresh:
        x["rl"] = sorted(set().union(*[rel.get(k, set()) for k in x["ik"]]))
        x["tm"] = sorted(set().union(*[teams.get(k, set()) for k in x["ik"]]))        # the teams of the issues it names, [] when none carries one
        seen: dict = {}
        for k in x["ik"]:
            for pl in sorted(pods.get(k, set())):
                seen.setdefault(pl.lower(), pl)
        x["pd"] = sorted(seen.values(), key=str.lower)                                  # the pod labels of the epics it names (case-insensitive, first spelling)
        x.pop("ik", None)
    res["unknownKeys"] = unknown
    res["noRelease"] = sum(1 for x in recs if not x["rl"])
    return res


def _when(text) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def delta_base(previous: dict | None, now: dt.datetime) -> dict | None:
    """The earlier section when a delta read can build on it: it holds a list, was not marked unavailable, and both its last read (`at`) and its last full read (`fullAt`) are less than
    FULL_EVERY_HOURS old. Otherwise None, and the caller reads everything."""
    p = previous or {}
    if not isinstance(p.get("list"), list) or p.get("unavailable") or p.get("releasesUnavailable"):
        return None
    if any("tm" not in r or "pd" not in r for r in p["list"]):        # a list kept from before the teams and pods were read: read everything once
        return None
    if p.get("scope") != "all-open":                                  # a list kept from the 14-day window holds no old pending reviews: read everything once
        return None
    for field in ("at", "fullAt"):
        t = _when(p.get(field))
        if t is None or not (-1 <= (now - t).total_seconds() / 3600 <= FULL_EVERY_HOURS):
            return None
    return p


def merge(old: list, fresh: list, touched: set, now: dt.datetime) -> list:
    """The earlier list without every pull request the delta touched (updated, closed, merged, turned draft, newly labelled ...), plus the freshly evaluated ones. A pull request nobody
    touched stays however old it is: Needs Attention lists the old pending reviews."""
    return [r for r in old if (r["r"], r["n"]) not in touched] + fresh


def closed_week_section(tok: str, keys, now: dt.datetime, post=None, sleep=time.sleep) -> dict:
    """{"closedWeek": [...]} (the pull requests closed or merged in the last 7 days that were in the pipe) or, when GitHub cannot be read for it, {"closedWeekUnavailable": True}: the list of open pull requests does not depend on it, only the weekly trend loses the week."""
    today = now.astimezone(IL).date()
    try:
        return {"closedWeek": reduce_closed(fetch_closed_week(tok, keys, today - dt.timedelta(days=6), post=post, sleep=sleep), keys)}
    except PrFeedError as exc:
        print(f"warning: this week's closed pull requests not read: {exc}", flush=True)
        return {"closedWeekUnavailable": True}


# ---- The feed file: the pull requests from the GitHub Power BI dataset instead of a search per Jira key (2026-12-21) ----------------------------------------------------------------------
# One search per key (about 3,800) takes more than an hour on the org's static-IP runner. A scheduled Claude routine reads the open pull requests, and the ones closed this week, from the GitHub
# Power BI dataset and writes them to a feed file (PR_FEED_FILE); the build then reads that file and calls GitHub for nothing. What the dataset does not hold is left out and said so: the review
# decision (approved / changes requested), the checks, the labels and the description (a key written only in the description is missed). A feed older than FEED_MAX_HOURS is not used.
# PR_FEED_MAX_HOURS (environment) raises the limit for a build that cannot afford the GitHub read, so a stale feed (the routine that writes it failed for a day or two) still lets the page
# refresh everything else: the pull request data then carries the FEED's time (`at`), not the build's, and the page shows that date instead of passing the old list off as current.
FEED_MAX_HOURS = 30
FEED_URL_RX = re.compile(r"https://github\.com/([^/]+)/([^/]+)/pull/(\d+)")


def feed_ts(value) -> str | None:
    """A feed timestamp as ISO UTC with a Z: the feed carries ISO text (with or without the Z), or the dataset's 'M/D/YYYY h:mm:ss AM' text. A time without a zone is UTC."""
    if not value:
        return None
    text = str(value).strip()
    try:
        if "/" in text:
            when = dt.datetime.strptime(text, "%m/%d/%Y %I:%M:%S %p")
        else:
            when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def feed_age_hours(feed: dict, now: dt.datetime) -> float | None:
    at = feed_ts((feed or {}).get("generatedAt"))
    return None if not at else (now - dt.datetime.fromisoformat(at.replace("Z", "+00:00"))).total_seconds() / 3600


def feed_max_hours() -> float:
    """FEED_MAX_HOURS, or PR_FEED_MAX_HOURS from the environment when that is a larger number (a build that must not fall back to the hour-long GitHub read)."""
    try:
        return max(FEED_MAX_HOURS, float(os.environ.get("PR_FEED_MAX_HOURS", "") or 0))
    except ValueError:
        return FEED_MAX_HOURS


def load_feed(path: str | None, now: dt.datetime, keys=None) -> dict | None:
    """The feed file when it is there, readable, of this organisation, not older than FEED_MAX_HOURS and (when `keys` is given) read for every one of those keys; otherwise None (and the build reads
    GitHub). A feed without a list of keys is not trusted for a key set: it would show no pull requests for a project the feed never read. Never raises."""
    if not path or not os.path.isfile(path):
        return None
    try:
        feed = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        print("warning: the pull request feed file is unreadable; GitHub is read instead", flush=True)
        return None
    age = feed_age_hours(feed, now)
    limit = feed_max_hours()
    if not isinstance(feed, dict) or feed.get("org", ORG) != ORG or age is None or not (-1 <= age <= limit):
        print(f"warning: the pull request feed is not usable (age {None if age is None else round(age, 1)} h, limit {limit} h); GitHub is read instead", flush=True)
        return None
    if keys is not None:
        have = {str(k).upper() for k in feed.get("keys") or []}
        missing = sorted({str(k).upper() for k in keys} - have)
        if missing:
            print(f"warning: the pull request feed was not read for {', '.join(missing)}; GitHub is read instead", flush=True)
            return None
    return feed


def _feed_common(row: dict):
    m = FEED_URL_RX.match(row.get("u") or "")
    if not m or m.group(1) != ORG:
        return None
    created = feed_ts(row.get("c"))
    if not created:
        return None
    head = row.get("h") or ""
    return {"number": int(m.group(3)), "title": row.get("t") or "", "createdAt": created, "isDraft": False, "headRefName": head.split(":", 1)[1] if ":" in head else head,
            "bodyText": "", "author": {"__typename": "Bot" if row.get("b") == "Y" else "User", "login": row.get("a") or ""}, "repository": {"name": m.group(2)}, "labels": {"nodes": []}}


def feed_open_nodes(feed: dict) -> list:
    """The open pull requests of the feed in the shape of a GitHub search result, so reduce_nodes treats them like the real thing. A pull request made as a draft carries the time it was marked
    ready (the wait starts then); the last activity is the latest of its creation, ready and first review times."""
    out = []
    for row in feed.get("open") or []:
        n = _feed_common(row)
        if not n:
            continue
        ready, reviews = feed_ts(row.get("r")), [feed_ts(row.get("fh")), feed_ts(row.get("fb"))]
        n.update({"updatedAt": max(filter(None, [n["createdAt"], ready, *reviews])), "reviewDecision": None, "latestReviews": {"totalCount": 1 if any(reviews) else 0}, "commits": {"nodes": []},
                  "timelineItems": {"nodes": [{"createdAt": ready}] if (row.get("d") == "Y" and ready) else []}})
        out.append(n)
    return out


def feed_closed_nodes(feed: dict, since_day: dt.date) -> list:
    """The pull requests of the feed closed or merged from `since_day` (Israel time) on, in the shape reduce_closed reads."""
    out = []
    for row in feed.get("closed") or []:
        n, closed = _feed_common(row), feed_ts(row.get("x"))
        if n and closed and day_il(closed) >= since_day.isoformat():
            n.update({"closedAt": closed, "timelineItems": {"nodes": []}})
            out.append(n)
    return out


def collect_from_feed(feed: dict, keys, now: dt.datetime) -> dict:
    """The payload section DATA.prs from the feed: the same fields as a GitHub read, mode "feed"; the closed week from the feed's closed list."""
    at = now.isoformat(timespec="minutes")
    age = feed_age_hours(feed, now)
    if age is not None and age > FEED_MAX_HOURS:                           # a stale feed accepted by PR_FEED_MAX_HOURS: the list is as old as the feed, and says so
        at = feed_ts(feed.get("generatedAt")) and dt.datetime.fromisoformat(feed_ts(feed["generatedAt"]).replace("Z", "+00:00")).isoformat(timespec="minutes")
        print(f"warning: the pull request feed is {round(age, 1)} h old: the page shows the pull requests as of {at}", flush=True)
    nodes = feed_open_nodes(feed)
    recs, cnt = reduce_nodes(nodes, keys)
    today = now.astimezone(IL).date()
    closed = {"closedWeek": reduce_closed(feed_closed_nodes(feed, today - dt.timedelta(days=6)), keys)} if "closed" in feed else {"closedWeekUnavailable": True}
    print(f"pull requests (feed {feed.get('source', '?')}, generated {feed.get('generatedAt')}): {len(nodes)} open read, {len(recs)} with a project key; closed this week: {len(closed.get('closedWeek', []))}", flush=True)
    return {"org": ORG, "at": at, "fullAt": at, "mode": "feed", "scope": "all-open", "activeDays": ACTIVE_DAYS, "found": len(nodes), "kept": len(recs), **cnt, **closed, "list": recs}



def collect(keys, tok: str | None = None, post=None, sleep=time.sleep, previous: dict | None = None, now: dt.datetime | None = None) -> dict:
    """The payload section DATA.prs: the records, how many were found and dropped (so the page can show what it did not check), and when. On any failure the section
    carries `unavailable` instead of a list: the page then says the pull requests were not checked, never that nothing is waiting.
    With `previous` (the section of the last good build) and a full read less than FULL_EVERY_HOURS old, only what changed since is read (open and closed pull requests updated since
    that read, one search per key) and merged into the earlier list: about a minute instead of four. The review state and checks of a pull request nobody touched are then those of the last full read."""
    now = now or dt.datetime.now().astimezone()
    at = now.isoformat(timespec="minutes")
    _waited[0] = 0
    feed = load_feed(os.environ.get("PR_FEED_FILE", "").strip(), now, keys)
    if feed:
        return collect_from_feed(feed, keys, now)
    try:
        tok = tok or token()
        base = delta_base(previous, now)
        if base:
            since = (_when(base["at"]) - dt.timedelta(minutes=DELTA_MARGIN_MINUTES)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            opened, _ = fetch_nodes(tok, keys, post=post, sleep=sleep, mode="delta-open", since=since)
            closed, _ = fetch_nodes(tok, keys, post=post, sleep=sleep, mode="delta-closed", since=since)
            recs, _ = reduce_nodes(opened, keys)
            touched = {(n["repository"]["name"], n["number"]) for n in opened + closed if n}
            merged = merge(base["list"], recs, touched, now)
            drop = {k: base.get(k, 0) for k in ("drafts", "bots", "labelled", "noKey")}
            print(f"pull requests (delta since {since}): {len(opened)} open and {len(closed)} closed or merged changed; list {len(base['list'])} -> {len(merged)}", flush=True)
            extra = closed_week_section(tok, keys, now, post, sleep)
            return {"org": ORG, "at": at, "fullAt": base["fullAt"], "mode": "delta", "scope": "all-open", "activeDays": ACTIVE_DAYS, "found": len(merged) + sum(drop.values()), "kept": len(merged), **drop, **extra, "list": merged}
        nodes, found = fetch_nodes(tok, keys, post=post, sleep=sleep)
        recs, cnt = reduce_nodes(nodes, keys)
        extra = closed_week_section(tok, keys, now, post, sleep)
        return {"org": ORG, "at": at, "fullAt": at, "mode": "full", "scope": "all-open", "activeDays": ACTIVE_DAYS, "found": len(nodes), "kept": len(recs), **cnt, **extra, "list": recs}
    except PrFeedError as exc:
        print(f"warning: pull requests not read: {exc}", flush=True)        # the owner's build log only: the page gets the generic line
        return {"org": ORG, "at": at, "unavailable": PUBLIC_REASON}


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_dashboard as B
    res = collect(B.PROJECTS + B.PRODUCTS)
    print({k: v for k, v in res.items() if k != "list"})
    for r in sorted(res.get("list", []), key=lambda x: x["ra"])[:10]:
        print(r)
