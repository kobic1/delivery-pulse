"""The pull request feed (program_dashboard/pr_aging.py): exclusions, Jira keys, the clock, paging, the 1,000 cap and every way the feed can fail.
Synthetic data only; GitHub is replaced by a fake `post` that answers like its GraphQL endpoint."""
import datetime as dt
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "program_dashboard"))
import pr_aging as P  # noqa: E402

KEYS = ["PMN", "CXCO", "CXSUP", "CXWFM", "CXINT", "INT", "WFM", "EEM", "ESP", "EMOB", "PMSTND"]


def node(n, title="PMN-1 change", repo="svc-a", created="2026-11-01T08:00:00Z", updated="2026-11-10T08:00:00Z", draft=False, body="", branch="", author="a-person", typename="User",
         labels=(), decision=None, reviews=0, ci="SUCCESS", ready=None):
    return {"number": n, "title": title, "createdAt": created, "updatedAt": updated, "isDraft": draft, "reviewDecision": decision, "headRefName": branch, "bodyText": body,
            "author": {"__typename": typename, "login": author}, "repository": {"name": repo}, "latestReviews": {"totalCount": reviews},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": ci} if ci else None}}]},
            "timelineItems": {"nodes": [{"createdAt": x} for x in (ready or [])]}, "labels": {"nodes": [{"name": x} for x in labels]}}


def test_a_key_matches_as_a_whole_word_so_int_is_not_cxint_and_wfm_is_not_cxwfm():
    rx = P.key_regex(KEYS)
    found = lambda s: sorted({m.group(1).upper() for m in rx.finditer(s)})
    assert found("CXINT-12 fix") == ["CXINT"] and found("INT-12 fix") == ["INT"]
    assert found("CXWFM-5 and WFM-6") == ["CXWFM", "WFM"]
    assert found("pmn-77: lower case") == ["PMN"] and found("SHA-256 and PRINT-5") == []
    assert found("feature/PMSTND-9-thing") == ["PMSTND"]


def test_drafts_bots_and_labelled_pull_requests_are_counted_and_left_out_and_no_key_is_counted_apart():
    nodes = [node(1), node(2, draft=True), node(3, author="dependabot", typename="Bot"), node(4, author="renovate[bot]"), node(5, labels=["WIP"]), node(6, title="no key here"),
             node(7, title="plain", body="Jira: CXCO-99")]
    recs, cnt = P.reduce_nodes(nodes, KEYS)
    assert [r["n"] for r in recs] == [1, 7]
    assert cnt == {"drafts": 1, "bots": 2, "labelled": 1, "noKey": 1}
    assert recs[1]["pj"] == ["CXCO"], "the key in the description counts"


def test_the_branch_name_counts_as_a_place_for_the_key_and_two_projects_are_both_kept_sorted():
    recs, _ = P.reduce_nodes([node(1, title="tidy up", branch="feature/PMN-5-and-CXCO-6")], KEYS)
    assert recs[0]["pj"] == ["CXCO", "PMN"]


def test_the_clock_is_the_last_ready_for_review_event_else_creation_in_israel_time():
    plain = node(1, created="2026-11-01T22:30:00Z")             # 22:30 UTC is already the next day in Israel
    again = node(2, created="2026-10-01T08:00:00Z", ready=["2026-10-05T08:00:00Z", "2026-11-03T08:00:00Z"])
    recs, _ = P.reduce_nodes([plain, again], KEYS)
    assert recs[0]["ra"] == "2026-11-02" and recs[1]["ra"] == "2026-11-03"


def test_review_and_check_states_and_no_person_is_held():
    nodes = [node(1, decision="APPROVED", ci="SUCCESS"), node(2, decision="CHANGES_REQUESTED", ci="FAILURE"), node(3, reviews=1, ci="PENDING"), node(4, ci=None), node(5, ci="ERROR")]
    recs, _ = P.reduce_nodes(nodes, KEYS)
    assert [(r["rv"], r["ci"]) for r in recs] == [("approved", "ok"), ("changes", "fail"), ("commented", "pend"), ("none", "none"), ("none", "fail")]
    assert all(set(r) == {"r", "n", "t", "ra", "up", "rv", "ci", "pj", "ik"} for r in recs), "a record holds only these fields (ik is the working list of issue keys): no author, no reviewer"
    assert "a-person" not in json.dumps(recs)


class Fake:
    """GitHub's GraphQL endpoint: searches answer by query text from `table` {substring: [nodes]}; `fail` is a list of HTTP codes to answer first, or of (code, message, headers)."""
    def __init__(self, table, fail=(), remaining=4000, count_override=None):
        self.table, self.fail, self.remaining, self.calls, self.override = table, list(fail), remaining, [], count_override or {}

    def __call__(self, req, timeout=0):
        body = json.loads(req.data)
        if self.fail:
            f = self.fail.pop(0)
            code, msg, hdrs = f if isinstance(f, tuple) else (f, "", {})
            raise urllib.error.HTTPError("u", code, "x", hdrs, io.BytesIO(json.dumps({"message": msg}).encode() if msg else b""))
        v = body["variables"]; self.calls.append(v)
        nodes = next((x for k, x in self.table.items() if k in v["q"]), [])
        total = self.override.get(v["q"], len(nodes))
        start = int(v["after"]) if v["after"] else 0
        page = nodes[start:start + v["n"]]
        more = start + v["n"] < len(nodes)
        data = {"rateLimit": {"cost": 1, "remaining": self.remaining, "resetAt": "2026-11-15T12:00:00Z"},
                "search": {"issueCount": total, "pageInfo": {"hasNextPage": more, "endCursor": str(start + v["n"])}, "nodes": page}}
        return io.BytesIO(json.dumps({"data": data}).encode())


def test_every_page_is_read_and_a_pull_request_named_by_two_searches_is_kept_once():
    a = [node(i, title=f"PMN-{i}") for i in range(1, 46)]                    # three pages of 20
    b = [node(45, title="PMN-45 and CXCO-45"), node(100, title="CXCO-100")]
    fake = Fake({" PMN in:": a, " CXCO in:": b})
    nodes, found = P.fetch_nodes("t", ["PMN", "CXCO"], post=fake, sleep=lambda s: None)
    assert len(nodes) == 46 and found == 47


def test_a_search_over_the_cap_is_split_by_creation_date_never_cut():
    nodes = [node(i) for i in range(1, 11)]
    fake, windows = Fake({" PMN in:": nodes}), []
    def post(req, timeout=0):
        v = json.loads(req.data)["variables"]
        windows.append(v["q"].split("created:")[1].split(" ")[0])
        if len(windows) == 1:                                          # the first probe, over the whole period, claims one result too many
            return io.BytesIO(json.dumps({"data": {"rateLimit": {"cost": 1, "remaining": 4000, "resetAt": "x"}, "search": {"issueCount": 1001, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}}).encode())
        return fake(req, timeout)
    got, found = P.fetch_nodes("t", ["PMN"], post=post, sleep=lambda s: None)
    first = windows[0]
    lo, hi = first.split("..")
    halves = {w for w in windows[1:] if w.startswith(lo + "..") or w.endswith(".." + hi)}
    assert len(halves) == 2 and first not in windows[1:], f"the window was not split in two: {windows}"
    assert len(got) == 10 and found == 20, "each half answers for itself: the fake returns the same ten twice, one copy of each is kept and the counts add up"
    assert {n["number"] for n in got} == set(range(1, 11))


def test_a_count_that_differs_from_what_was_received_is_an_error_not_a_short_list():
    nodes = [node(i) for i in range(1, 6)]
    q = None
    fake = Fake({" PMN in:": nodes})
    orig = fake.__call__
    def post(req, timeout=0):
        res = json.loads(orig(req, timeout).read())
        if req.data and json.loads(req.data)["variables"]["n"] != 1:
            res["data"]["search"]["issueCount"] = 9               # GitHub says 9, five arrive
        return io.BytesIO(json.dumps(res).encode())
    with pytest.raises(P.PrFeedError, match="reports 9"):
        P.fetch_nodes("t", ["PMN"], post=post, sleep=lambda s: None)


def test_a_timeout_from_github_is_retried_with_a_smaller_page_and_a_refusal_is_not():
    fake = Fake({" PMN in:": [node(i) for i in range(1, 6)]}, fail=[502, 504])
    d = P.gql("t", {"q": "x PMN in:title", "after": None, "n": 20}, fake, sleep=lambda s: None)
    assert fake.calls[0]["n"] == 5, "the page was halved twice (20, 10, 5)"
    assert d["search"]["issueCount"] == 5
    with pytest.raises(P.PrFeedError, match="403"):
        P.gql("t", {"q": "x", "after": None, "n": 20}, Fake({}, fail=[403]), sleep=lambda s: None)
    with pytest.raises(P.PrFeedError, match="502"):
        P.gql("t", {"q": "x", "after": None, "n": 20}, Fake({}, fail=[502, 502, 502, 502]), sleep=lambda s: None)


def test_a_low_quota_stops_the_read_cleanly():
    with pytest.raises(P.PrFeedError, match="quota low"):
        P.search_all("t", "q PMN", post=Fake({" PMN": [node(1)]}, remaining=10), sleep=lambda s: None)


def test_collect_says_why_when_it_cannot_read_and_never_returns_an_empty_list_for_it(monkeypatch):
    for name in ("NICE_GH_READ_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(P.shutil, "which", lambda x: None)
    monkeypatch.setattr(P.os.path, "expanduser", lambda x: "/nonexistent/gh")
    res = P.collect(KEYS)
    assert "list" not in res and res["unavailable"] == P.PUBLIC_REASON and "no GitHub token" not in json.dumps(res)
    res = P.collect(KEYS, tok="t", post=Fake({}, fail=[401]), sleep=lambda s: None)
    assert "list" not in res and res["unavailable"] == P.PUBLIC_REASON and "401" not in json.dumps(res)


def test_collect_returns_the_records_the_counts_and_the_activity_window():
    fake = Fake({" PMN in:": [node(1, title="PMN-1"), node(2, title="no key"), node(3, title="PMN-3", draft=True)]})
    res = P.collect(KEYS, tok="t", post=fake, sleep=lambda s: None)
    assert res["activeDays"] == 14 and res["kept"] == 1 and res["noKey"] == 1 and res["drafts"] == 1 and res["found"] == 3
    assert [r["n"] for r in res["list"]] == [1]
    assert not any("updated:>=" in c["q"] for c in fake.calls if " closed:" not in c["q"]), "the open list has no activity window: old pending reviews are read too"
    assert res["scope"] == "all-open"
    assert any(" closed:" in c["q"] for c in fake.calls), "this week's closed pull requests are read once per key, for the weekly trend"


def fake_jira(issues, reject=()):
    """A Jira search that answers `key in (...)` from a dict {key: (fix versions, parent)}; a key in `reject` makes the whole query fail, as Jira does for a key that does not exist."""
    calls = []

    def search(jql, fields):
        keys = [k.strip() for k in jql[jql.index("(") + 1:jql.rindex(")")].split(",")]
        calls.append(keys)
        if set(keys) & set(reject):
            raise RuntimeError("An issue with key does not exist")
        return [{"key": k, "fields": {"fixVersions": [{"name": v} for v in issues[k][0]], "parent": ({"key": issues[k][1]} if issues[k][1] else None)}} for k in keys if k in issues]
    search.calls = calls
    return search


def test_the_records_keep_the_full_issue_keys_found_in_title_body_and_branch():
    recs, _ = P.reduce_nodes([node(1, title="PMN-12 a", body="see cxco-7 and INT-3", branch="feature/PMN-12-x")], KEYS)
    assert recs[0]["ik"] == ["CXCO-7", "INT-3", "PMN-12"] and recs[0]["pj"] == ["CXCO", "INT", "PMN"]


def test_a_story_takes_the_release_of_its_epic_and_an_epic_its_own_and_both_are_counted():
    s = fake_jira({"PMN-1": ([], "PMN-9"), "PMN-9": (["27.1"], None), "PMN-2": (["26.4"], None), "PMN-3": ([], None)})
    rel, unknown = P.release_lookup(s, ["PMN-1", "PMN-2", "PMN-3"])
    assert rel == {"PMN-1": {"27.1"}, "PMN-2": {"26.4"}, "PMN-3": set()} and unknown == 0


def test_an_issue_with_its_own_release_and_an_epic_in_another_has_both():
    rel, _ = P.release_lookup(fake_jira({"PMN-1": (["27.2"], "PMN-9"), "PMN-9": (["27.1"], None)}), ["PMN-1"])
    assert rel["PMN-1"] == {"27.1", "27.2"}


def test_an_epic_the_page_already_holds_is_not_asked_for_again():
    s = fake_jira({"PMN-1": ([], "PMN-9")})
    rel, _ = P.release_lookup(s, ["PMN-1"], known={"PMN-9": ["27.1"]})
    assert rel["PMN-1"] == {"27.1"} and s.calls == [["PMN-1"]]


def test_a_key_jira_rejects_is_split_off_and_counted_without_losing_the_others():
    s = fake_jira({"PMN-1": (["27.1"], None), "PMN-3": (["27.2"], None)}, reject={"PMN-2"})
    rel, unknown = P.release_lookup(s, ["PMN-1", "PMN-2", "PMN-3"])
    assert rel["PMN-1"] == {"27.1"} and rel["PMN-3"] == {"27.2"} and rel["PMN-2"] == set() and unknown == 1


def test_attach_releases_sets_rl_drops_ik_and_counts_the_pull_requests_in_no_release():
    res = {"list": [{"n": 1, "ik": ["PMN-1", "PMN-2"]}, {"n": 2, "ik": ["PMN-3"]}, {"n": 3, "ik": ["PMN-4"]}]}
    s = fake_jira({"PMN-1": (["27.1"], None), "PMN-2": (["26.4"], None), "PMN-3": ([], None)})
    out = P.attach_releases(res, s)
    assert [x["rl"] for x in out["list"]] == [["26.4", "27.1"], [], []] and all("ik" not in x for x in out["list"])
    assert out["noRelease"] == 2 and out["unknownKeys"] == 1


def fake_jira_rich(issues):
    """{key: dict(fv, parent, type, project, labels, epic_team, team_name)}: the answer of a Jira search with the fields the team and pod lookup asks for."""
    def search(jql, fields):
        keys = [k.strip() for k in jql[jql.index("(") + 1:jql.rindex(")")].split(",")]
        out = []
        for k in keys:
            if k not in issues:
                continue
            i = issues[k]
            out.append({"key": k, "fields": {"fixVersions": [{"name": v} for v in i.get("fv", [])], "parent": ({"key": i["parent"]} if i.get("parent") else None), "issuetype": {"name": i.get("type", "Story")},
                                              "project": {"key": k.split("-")[0]}, "labels": i.get("labels", []), P.EPIC_TEAM: [{"value": t} for t in i.get("epic_team", [])],
                                              P.TEAM_NAME: ({"value": i["team_name"]} if i.get("team_name") else None)}})
        return out
    return search


POD = lambda proj, labels: [l for l in labels if "pod" in l.lower()]


def test_the_team_and_pod_of_a_pull_request_come_from_the_issue_it_names_or_its_parent_epic():
    s = fake_jira_rich({"PMN-1": dict(type="Story", parent="PMN-9", team_name="Ascenders", fv=["27.1"]),                       # a story with its own Team Name: that team, the epic's pod
                        "PMN-2": dict(type="Bug", parent="PMN-9", fv=["27.1"]),                                                # no team of its own: the epic's Epic Team
                        "PMN-3": dict(type="Epic", epic_team=["Team B", "Team A"], labels=["POD-C", "other"], fv=["27.1"]),    # an epic: its own teams and pod
                        "PMN-4": dict(type="Story", fv=["27.1"]),                                                              # nothing anywhere
                        "PMN-9": dict(type="Epic", epic_team=["Epic Team X"], labels=["POD-A"], fv=["27.1"])})
    teams, pods = {}, {}
    P.release_lookup(s, ["PMN-1", "PMN-2", "PMN-3", "PMN-4"], teams_out=teams, pods_out=pods, pod_of=POD)
    assert teams == {"PMN-1": {"Ascenders"}, "PMN-2": {"Epic Team X"}, "PMN-3": {"Team A", "Team B"}, "PMN-4": set()}
    assert pods == {"PMN-1": {"POD-A"}, "PMN-2": {"POD-A"}, "PMN-3": {"POD-C"}, "PMN-4": set()}


def test_attach_releases_gives_every_record_the_teams_and_pods_of_all_the_keys_it_names_without_duplicates():
    s = fake_jira_rich({"PMN-3": dict(type="Epic", epic_team=["Team A"], labels=["POD-C"], fv=["27.1"]), "PMN-5": dict(type="Epic", epic_team=["Team A", "Team Z"], labels=["pod-c", "POD-D"], fv=["27.1"])})
    res = {"list": [{"n": 1, "ik": ["PMN-3", "PMN-5"]}, {"n": 2, "ik": ["PMN-7"]}]}
    out = P.attach_releases(res, s, pod_of=POD)
    assert out["list"][0]["tm"] == ["Team A", "Team Z"] and out["list"][0]["pd"] == ["POD-C", "POD-D"]        # pod-c and POD-C are one pod, the first spelling is kept
    assert out["list"][1]["tm"] == [] and out["list"][1]["pd"] == []


def test_a_jira_failure_is_a_failure_of_the_lookup_the_collector_turns_into_a_notice(monkeypatch):
    def down(jql, fields):
        raise RuntimeError("jira down")
    rel, unknown = P.release_lookup(down, ["PMN-1", "PMN-2"])
    assert unknown == 2 and rel == {"PMN-1": set(), "PMN-2": set()}


@pytest.fixture(autouse=True)
def _no_waiting_left_over():
    P._waited[0] = 0
    yield
    P._waited[0] = 0


def test_a_refusal_names_githubs_own_reason_and_a_short_secondary_limit_wait_is_retried():
    q = {"q": "x", "after": None, "n": 20}
    with pytest.raises(P.PrFeedError, match=r"403: Resource not accessible by personal access token"):
        P.gql("t", q, Fake({}, fail=[(403, "Resource not accessible by personal access token", {})]), sleep=lambda s: None)
    slept = []
    ok = Fake({" PMN in:": [node(1)]}, fail=[(403, "You have exceeded a secondary rate limit.", {"Retry-After": "7"}), (403, "You have exceeded a secondary rate limit.", {"Retry-After": "9"})])
    d = P.gql("t", {"q": "x PMN in:title", "after": None, "n": 20}, ok, sleep=slept.append)
    assert slept == [7, 9] and d["search"]["issueCount"] == 1
    far = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(__import__("time").time()) + 1800)}
    with pytest.raises(P.PrFeedError, match=r"429: API rate limit exceeded for user ID \d+\. \(asks to wait 30 min\)"):
        P.gql("t", q, Fake({}, fail=[(429, "API rate limit exceeded for user ID 42.", far)]), sleep=lambda s: None)
    with pytest.raises(P.PrFeedError) as e:
        P.gql("t", q, Fake({}, fail=[(403, "x" * 500, {})]), sleep=lambda s: None)
    assert len(str(e.value)) < 120 and "ghp_" not in str(e.value)
    assert [s for s in slept] == [7, 9], "a refusal with no wait is never slept on"
    with pytest.raises(P.PrFeedError, match=r"^GitHub answered 403$"):
        P.gql("t", q, Fake({}, fail=[403]), sleep=slept.append)
    assert slept == [7, 9]


def test_the_reason_of_a_failed_read_goes_to_the_log_and_never_into_the_payload(capsys):
    res = P.collect(KEYS, tok="t", post=Fake({}, fail=[(403, "API rate limit exceeded for user ID 42.", {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(__import__("time").time()) + 1800)})]), sleep=lambda s: None)
    assert res["unavailable"] == "the GitHub read failed" and "rate limit" not in json.dumps(res) and "403" not in json.dumps(res)
    out = capsys.readouterr().out
    assert "warning: pull requests not read: GitHub answered 403: API rate limit exceeded for user ID 42. (asks to wait 30 min)" in out


def test_a_secondary_limit_asking_five_minutes_is_waited_out_and_one_asking_longer_than_ten_is_not():
    msg = "You have exceeded a secondary rate limit."
    slept = []
    ok = Fake({" PMN in:": [node(1)]}, fail=[(403, msg, {"Retry-After": "300"})])
    d = P.gql("t", {"q": "x PMN in:title", "after": None, "n": 20}, ok, sleep=slept.append)
    assert slept == [300] and d["search"]["issueCount"] == 1
    P._waited[0] = 0
    with pytest.raises(P.PrFeedError, match=r"403: .* \(asks to wait 10 min\)$|403: .* \(asks to wait 11 min\)$"):
        P.gql("t", {"q": "x", "after": None, "n": 20}, Fake({}, fail=[(403, msg, {"Retry-After": "601"})]), sleep=slept.append)
    assert slept == [300], "a request for more than 10 minutes was slept on"


def test_all_the_waiting_of_one_read_is_capped_so_a_build_never_sits_idle_for_an_hour():
    msg = "You have exceeded a secondary rate limit."
    slept = []
    P._waited[0] = 0
    fail = [(403, msg, {"Retry-After": "500"}), (403, msg, {"Retry-After": "500"})]
    with pytest.raises(P.PrFeedError, match="403"):
        P.gql("t", {"q": "x", "after": None, "n": 20}, Fake({}, fail=fail), sleep=slept.append)
    assert slept == [500] and P._waited[0] == 500, "the second wait would have brought the read past 900 s in total"
    P.collect(KEYS, tok="t", post=Fake({}), sleep=lambda s: None)
    assert P._waited[0] == 0, "collect() starts every read with a fresh budget"


NOW = dt.datetime(2026, 11, 16, 12, 0, tzinfo=dt.timezone.utc)


def rec(n, up="2026-11-15", **kw):
    return {"r": "svc-a", "n": n, "t": f"PMN-{n} earlier", "ra": "2026-11-10", "up": up, "rv": "none", "ci": "ok", "pj": ["PMN"], "rl": ["27.1"], "tm": [], "pd": [], **kw}


def earlier(**kw):
    return {"org": "nice-cxone", "at": "2026-11-16T08:00+00:00", "fullAt": "2026-11-16T00:00+00:00", "mode": "full", "scope": "all-open", "activeDays": 14, "found": 7, "kept": 4, "drafts": 1, "bots": 2, "labelled": 0, "noKey": 0,
            "list": [rec(1), rec(2), rec(3), rec(4, up="2026-10-20")], **kw}


def test_a_delta_read_needs_an_earlier_list_with_a_full_read_and_a_last_read_under_24_hours_old():
    assert P.delta_base(earlier(), NOW) is not None
    assert P.delta_base(None, NOW) is None and P.delta_base({}, NOW) is None
    assert P.delta_base(earlier(unavailable="x"), NOW) is None and P.delta_base(earlier(releasesUnavailable="x"), NOW) is None
    e = earlier(); e.pop("fullAt")
    assert P.delta_base(e, NOW) is None, "a list from before the delta reads has no fullAt: read everything"
    assert P.delta_base(earlier(fullAt="2026-11-15T11:59+00:00"), NOW) is None, "the last full read is 24 h old: read everything"
    assert P.delta_base(earlier(fullAt="2026-11-15T12:01+00:00"), NOW) is not None
    assert P.delta_base(earlier(at="2026-11-15T11:00+00:00"), NOW) is None
    assert P.delta_base(earlier(at="not a time"), NOW) is None
    old = earlier(); old["list"][0].pop("tm")
    assert P.delta_base(old, NOW) is None, "a record from before the teams were read: read everything once"
    old = earlier(); old["list"][1].pop("pd")
    assert P.delta_base(old, NOW) is None, "a record from before the pod labels were read: read everything once"
    old = earlier(); old.pop("scope")
    assert P.delta_base(old, NOW) is None, "a list kept from the 14-day window holds no old pending reviews: read everything once"
    assert P.delta_base(earlier(refreshFailed="the GitHub read failed"), NOW) is not None, "a list kept after a failed read still has its own last good read time"


def test_a_delta_read_updates_adds_and_removes_and_leaves_what_nobody_touched():
    opened = [node(2, title="PMN-2 changed", updated="2026-11-16T09:00:00Z", decision="APPROVED"),       # updated: replaced by the fresh record
              node(5, title="PMN-5 new"),                                                                 # new
              node(3, title="PMN-3 now a draft", draft=True)]                                             # turned draft: leaves the list
    closed = [node(1, title="PMN-1 merged")]                                                             # merged: leaves the list
    fake = Fake({" is:open updated:>=": opened, " is:closed updated:>=": closed})
    res = P.collect(KEYS, tok="t", post=fake, sleep=lambda s: None, previous=earlier(), now=NOW)
    assert res["mode"] == "delta" and res["fullAt"] == "2026-11-16T00:00+00:00" and res["at"] == "2026-11-16T12:00+00:00"
    by = {r["n"]: r for r in res["list"]}
    assert sorted(by) == [2, 4, 5], f"kept {sorted(by)}: 1 merged, 3 became a draft, 4 is old but nobody touched it so it stays, 2 and 5 are the fresh ones"
    assert by[2]["rv"] == "approved" and by[2]["t"] == "PMN-2 changed" and "ik" in by[2] and "rl" not in by[2], "the fresh records carry their issue keys for the release lookup"
    assert res["kept"] == 3 and res["drafts"] == 1 and res["bots"] == 2 and res["found"] == 3 + 1 + 2, "the dropped counts are those of the last full read"
    qs = [c["q"] for c in fake.calls if " closed:" not in c["q"]]
    assert all("draft:false" not in q for q in qs), "a delta read must also see a pull request that turned draft"
    assert all("updated:>=2026-11-16T06:00:00Z" in q for q in qs), "the read starts two hours before the earlier read"
    assert any(" is:open " in q for q in qs) and any(" is:closed " in q for q in qs)
    assert len(qs) <= 4 * len(KEYS), "a delta read is a few small searches per key"


def test_an_untouched_record_keeps_its_releases_and_a_fresh_one_gets_them():
    res = {"list": [rec(1), {**rec(2), "ik": ["PMN-2"]}, {**rec(3, rl=[]), "x": 1}]}
    P.attach_releases(res, fake_jira({"PMN-2": (["27.2"], None)}))
    by = {r["n"]: r for r in res["list"]}
    assert by[1]["rl"] == ["27.1"], "a record kept from the earlier read must not lose its releases"
    assert by[2]["rl"] == ["27.2"] and "ik" not in by[2]
    assert res["noRelease"] == 1 and res["unknownKeys"] == 0


def test_without_a_usable_earlier_list_or_after_24_hours_everything_is_read_again():
    nodes = [node(i) for i in range(1, 4)]
    fake = Fake({" PMN in:": nodes})
    res = P.collect(KEYS, tok="t", post=fake, sleep=lambda s: None, previous=earlier(fullAt="2026-11-15T10:00+00:00"), now=NOW)
    assert res["mode"] == "full" and res["fullAt"] == res["at"] and res["kept"] == 3
    assert all("draft:false" in c["q"] for c in fake.calls if " closed:" not in c["q"]), "the full read is the open, non-draft search of every age"
    res = P.collect(KEYS, tok="t", post=Fake({" PMN in:": nodes}), sleep=lambda s: None)
    assert res["mode"] == "full" and res["fullAt"] == res["at"]


def test_a_failed_delta_read_is_a_failed_read_not_an_empty_list():
    res = P.collect(KEYS, tok="t", post=Fake({}, fail=[401]), sleep=lambda s: None, previous=earlier(), now=NOW)
    assert "list" not in res and res["unavailable"] == P.PUBLIC_REASON


def closed_node(n, created, closed, events=(), draft=False, title=None):
    ev = [{"__typename": "IssueComment", "createdAt": t} for t in events] + [{"__typename": "ClosedEvent", "createdAt": closed}]
    return {"number": n, "title": title or f"PMN-{n} work", "createdAt": created, "closedAt": closed, "isDraft": draft, "headRefName": "x", "bodyText": "", "author": {"__typename": "User", "login": "dev"},
            "repository": {"name": "svc"}, "labels": {"nodes": []}, "timelineItems": {"nodes": ev}}


def test_a_pull_request_closed_this_week_is_in_the_pipe_if_it_was_ready_however_long_it_sat():
    active = closed_node(1, "2026-11-20T08:00:00Z", "2026-12-02T10:00:00Z", ["2026-12-01T09:00:00Z"])
    idle = closed_node(2, "2026-10-01T08:00:00Z", "2026-12-02T10:00:00Z")                   # nothing for two months, then closed: a clean-up
    draft = closed_node(3, "2026-11-30T08:00:00Z", "2026-12-02T10:00:00Z", draft=True)
    nokey = closed_node(4, "2026-11-30T08:00:00Z", "2026-12-02T10:00:00Z", title="no key")
    got = P.reduce_closed([active, idle, draft, nokey], KEYS)
    assert [x["pj"] for x in got] == [["PMN"], ["PMN"]] and got[0]["ik"] == ["PMN-1"] and got[1]["ik"] == ["PMN-2"], "the idle one counts too: no activity window, a clean-up of a stale pull request was waiting"
    assert set(got[0]) == {"pj", "ik"}, "nothing that identifies the pull request is kept"


def test_the_close_itself_is_not_activity_only_under_the_old_window():
    assert P.closed_in_pipe("2026-10-01T08:00:00Z", [("2026-12-02T10:00:00Z", True)], "2026-12-02T10:00:00Z", False) is True, "no activity window: a clean-up of a stale pull request counts"
    assert P.closed_in_pipe("2026-10-01T08:00:00Z", [("2026-12-02T10:00:00Z", True)], "2026-12-02T10:00:00Z", False, 14) is False, "the history backfill keeps the 14-day rule"
    assert P.closed_in_pipe("2026-10-01T08:00:00Z", [("2026-11-25T10:00:00Z", False), ("2026-12-02T10:00:00Z", True)], "2026-12-02T10:00:00Z", False, 14) is True
    assert P.closed_in_pipe("2026-11-30T08:00:00Z", [], "2026-12-02T10:00:00Z", True) is False


def test_collect_reads_this_weeks_closed_pull_requests_and_survives_their_failure():
    fake = Fake({" PMN in:": [node(1, title="PMN-1")]})
    res = P.collect(KEYS, tok="t", post=fake, sleep=lambda s: None)
    assert res["closedWeek"] == [] and "closedWeekUnavailable" not in res
    # a failed closed read costs the trend that week, never the list of open pull requests
    out = P.closed_week_section("t", KEYS, __import__("datetime").datetime.now().astimezone(), post=Fake({}, fail=[500, 500, 500, 500, 500, 500, 500, 500]), sleep=lambda s: None)
    assert out == {"closedWeekUnavailable": True}


def _closed_probe_post(per_day, make):
    """GitHub for closed searches: a window of d days reports per_day * d results (the cap is 1,000); a full read returns what `make(lo, hi)` gives."""
    def post(req, timeout=0):
        v = json.loads(req.data)["variables"]
        lo, hi = [__import__("datetime").date.fromisoformat(x) for x in v["q"].split("closed:")[1].split(" ")[0].split("..")]
        days = (hi - lo).days + 1
        nodes = make(lo, hi)
        issue_count = per_day * days if v["n"] == 1 else len(nodes) if per_day * days <= P.SEARCH_CAP else per_day * days
        data = {"rateLimit": {"cost": 1, "remaining": 4000, "resetAt": "x"},
                "search": {"issueCount": issue_count, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [] if v["n"] == 1 else nodes}}
        return io.BytesIO(json.dumps({"data": data}).encode())
    return post


def test_a_closed_search_over_the_cap_is_split_by_closing_date_never_refused():
    import datetime as dt
    today = dt.datetime.now(P.IL).date()
    since = today - dt.timedelta(days=6)
    def make(lo, hi):                                                      # one closed pull request per window, numbered by its first day, closed inside the week
        d = max(lo, since)
        return [closed_node(d.toordinal(), "2026-11-20T08:00:00Z", d.isoformat() + "T10:00:00Z")]
    post = _closed_probe_post(per_day=150, make=make)                      # 8 days at 150 a day is 1,200: over the cap as one search
    got = P.fetch_closed_week("t", ["PMN"], since, post=post, sleep=lambda s: None)
    assert len(got) >= 2, "the week was read as one search, or only part of it"


def test_one_day_with_more_than_the_cap_is_an_error_not_a_short_week():
    import datetime as dt
    since = dt.datetime.now(P.IL).date() - dt.timedelta(days=6)
    post = _closed_probe_post(per_day=1200, make=lambda lo, hi: [closed_node(1, "2026-11-20T08:00:00Z", "2026-12-02T10:00:00Z")])
    out = P.closed_week_section("t", ["PMN"], dt.datetime.now().astimezone(), post=post, sleep=lambda s: None)
    assert out == {"closedWeekUnavailable": True}


def test_a_partial_answer_from_github_is_asked_again_with_a_smaller_page():
    nodes = [node(i) for i in range(1, 11)]
    fake, answers = Fake({" PMN in:": nodes}), []
    def post(req, timeout=0):
        res = json.loads(fake(req, timeout).read())
        if not answers:                                                # the first answer is a timed-out search: a count of 10, no rows, and an error
            res["data"]["search"]["nodes"] = []
            res["errors"] = [{"message": "timeout"}]
        answers.append(1)
        return io.BytesIO(json.dumps(res).encode())
    got, found = P.fetch_nodes("t", ["PMN"], post=post, sleep=lambda s: None)
    assert len(got) == 10 and found == 10
