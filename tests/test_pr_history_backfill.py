"""The rebuilt weekly population (program_dashboard/pr_history_backfill.py): a pull request counts in every week it was open and in the week it closed; the share is the ones still open at the
week's end that waited 7 or more days over all of them. The case below is the owner's own sketch (three pull requests over six weeks). Synthetic data only."""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "program_dashboard"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboards"))
import pr_aging as PRA  # noqa: E402
import pr_history_backfill as B  # noqa: E402

D = dt.date


def node(n, created, closed, comments):
    ev = [{"__typename": "IssueComment", "createdAt": f"{c}T10:00:00Z"} for c in comments] + [{"__typename": "ClosedEvent", "createdAt": f"{closed}T10:00:00Z"}]
    return {"id": f"id{n}", "number": n, "title": f"PMN-{n} work", "createdAt": f"{created}T08:00:00Z", "updatedAt": f"{closed}T10:00:00Z", "closedAt": f"{closed}T10:00:00Z", "isDraft": False,
            "headRefName": "x", "bodyText": "", "author": {"__typename": "User", "login": "dev"}, "repository": {"name": "svc"}, "labels": {"nodes": []},
            "timelineItems": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": ev}}


def weekly(nodes, monkeypatch):
    monkeypatch.setattr(PRA, "release_lookup", lambda search, keys, known, teams, pods, pod_of: ({k: {"26.4"} for k in keys}, 0))
    days = [D(2026, 9, 13) + dt.timedelta(weeks=i) for i in range(6)]          # six week ends (Sundays): W1 .. W6
    out = []
    for rec in B.build(nodes, days, ["PMN"], None)["weeks"]:
        d = D.fromisoformat(rec["d"])
        waited = sum(1 for _, ra in rec["e"] if (d - D.fromisoformat(ra)).days >= 7)
        out.append((waited, len(rec["e"]) + len(rec["x"])))
    return out


def test_the_owners_sketch(monkeypatch):
    # PR1 created in W1, open in W2 to W4, closed in W5. PR2 created in W2, closed in W4. PR3 created in W3, closed in W6. Each is commented on weekly, so it stays active.
    pr1 = node(1, "2026-09-08", "2026-10-07", ["2026-09-14", "2026-09-21", "2026-09-28", "2026-10-05"])
    pr2 = node(2, "2026-09-15", "2026-09-30", ["2026-09-22"])
    pr3 = node(3, "2026-09-22", "2026-10-14", ["2026-09-29", "2026-10-06", "2026-10-12"])
    got = weekly([pr1, pr2, pr3], monkeypatch)
    assert [w for w, _ in got] == [0, 1, 2, 2, 1, 0]            # waited 7+ days and still open at the week's end
    assert [t for _, t in got] == [1, 2, 3, 3, 2, 1]            # in the pipe during the week: open at some time in it, including the week it closed


def test_a_clean_up_of_a_pull_request_nobody_touched_is_not_in_the_pipe(monkeypatch):
    zombie = node(4, "2026-08-01", "2026-09-30", [])                  # idle for two months, then closed in W4
    pr1 = node(1, "2026-09-08", "2026-10-07", ["2026-09-14", "2026-09-21", "2026-09-28", "2026-10-05"])
    assert weekly([zombie, pr1], monkeypatch)[3] == (1, 1)            # W4 holds PR1 only


def test_a_pull_request_closed_as_a_draft_is_not_in_the_pipe(monkeypatch):
    d = node(5, "2026-09-22", "2026-09-30", ["2026-09-23"])
    d["isDraft"] = True
    assert weekly([d], monkeypatch)[3] == (0, 0)
