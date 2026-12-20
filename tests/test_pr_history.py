"""Weekly pull request snapshots (program_dashboard/pr_history.py): one record per Monday-start week, the last build of the week wins, nothing identifying is kept,
and a build that cannot give a record never drops the history. Synthetic data only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "program_dashboard"))
import pr_history as H  # noqa: E402


def pr(n, ra="2026-11-20", up="2026-12-03", pj=("PMN",), rl=("26.4",), tm=("Team A",), **extra):
    return {"r": "svc-a", "n": n, "t": f"PMN-{n} secret title", "ra": ra, "up": up, "rv": "none", "ci": "none", "pj": list(pj), "rl": list(rl), "tm": list(tm), "pd": [], **extra}


def sec(at, *prs, **extra):
    return {"org": "x", "at": at, "activeDays": 14, "list": list(prs), "closedWeek": [], **extra}


def test_snapshot_groups_and_week_key():
    s = H.snapshot(sec("2026-12-03T10:00+02:00", pr(1), pr(2), pr(3, tm=("Team B",)), pr(4, pj=("PMN", "CXCO"), rl=("26.4", "27.1"))))
    assert s["w"] == "2026-11-30" and s["d"] == "2026-12-03"            # Thursday 3 Dec belongs to the week of Monday 30 Nov
    assert len(s["g"]) == 3 and len(s["e"]) == 4
    assert [list(g) for g in s["g"][0]] == [["PMN"], ["26.4"], ["Team A"]]
    assert all(len(e) == 2 for e in s["e"])
    assert "nt" not in s


def test_nothing_identifying_is_kept():
    blob = json.dumps(H.snapshot(sec("2026-12-03T10:00+02:00", pr(1, author="someone"))))
    assert "secret title" not in blob and "svc-a" not in blob and "someone" not in blob


def test_old_pending_reviews_are_kept_there_is_no_activity_window():
    s = H.snapshot(sec("2026-12-03T10:00+02:00", pr(1, up="2026-12-02"), pr(2, up="2026-11-19"), pr(3, up="2026-11-18"), pr(4, up="2026-06-01")))
    assert len(s["e"]) == 4                  # since 2026-12-17 a pull request counts however long ago anyone touched it


def test_no_record_when_the_read_failed_or_releases_unknown():
    assert H.snapshot({"at": "2026-12-03T10:00+02:00", "unavailable": "x"}) is None
    assert H.snapshot(sec("2026-12-03T10:00+02:00", pr(1), releasesUnavailable="x")) is None
    assert H.snapshot({"at": "2026-12-03T10:00+02:00"}) is None
    assert H.snapshot(sec("not a date", pr(1))) is None


def test_list_without_teams_is_flagged():
    p = pr(1)
    del p["tm"]
    assert H.snapshot(sec("2026-12-03T10:00+02:00", p))["nt"] is True


def test_last_build_of_the_week_replaces_the_earlier_one():
    h = H.update(None, sec("2026-12-01T10:00+02:00", pr(1)))
    h = H.update(h, sec("2026-12-04T10:00+02:00", pr(1), pr(2)))
    assert len(h["weeks"]) == 1 and len(h["weeks"][0]["e"]) == 2 and h["weeks"][0]["d"] == "2026-12-04"
    assert h["since"] == "2026-12-01"          # since is the first day ever recorded, not the last build's


def test_weeks_accumulate_in_order_and_are_capped():
    h = None
    for i in range(H.KEEP_WEEKS + 3):
        day = H.monday(__import__("datetime").date(2024, 1, 1)) + __import__("datetime").timedelta(weeks=i)
        h = H.update(h, sec(f"{day.isoformat()}T10:00+02:00", pr(1)))
    ws = [w["w"] for w in h["weeks"]]
    assert ws == sorted(ws) and len(ws) == H.KEEP_WEEKS
    assert h["since"] == "2024-01-01"          # the cap drops old records, not the memory of when recording began


def test_a_failed_build_keeps_the_history():
    h = H.update(None, sec("2026-12-01T10:00+02:00", pr(1)))
    assert H.update(h, {"at": "2026-12-08T10:00+02:00", "unavailable": "x"}) == h
    assert H.update(None, {"at": "2026-12-08T10:00+02:00", "unavailable": "x"}) is None


def test_two_projects_one_pull_request_is_one_entry():
    s = H.snapshot(sec("2026-12-03T10:00+02:00", pr(1, pj=("PMN", "CXCO"))))
    assert len(s["e"]) == 1 and s["g"][0][0] == ["CXCO", "PMN"]


# ---- the build keeps the history: collect_prs puts it into the section, a failed read does not drop it
import build_dashboard as BD  # noqa: E402


def _stub_collect(monkeypatch, result):
    monkeypatch.setattr(BD.PRA, "collect", lambda keys, previous=None, **kw: dict(result))
    monkeypatch.setattr(BD.PRA, "attach_releases", lambda res, search, known, pod_of: res)


def test_the_build_adds_this_weeks_record_to_the_earlier_history(monkeypatch):
    prev_hist = H.update(None, sec("2026-11-24T10:00+02:00", pr(1)))
    _stub_collect(monkeypatch, sec("2026-12-03T10:00+02:00", pr(1), pr(2), kept=2, noKey=0, bots=0, noRelease=0, unknownKeys=0))
    res = BD.collect_prs(type('J', (), {'search': staticmethod(lambda *a, **k: [])})(), [], {"history": prev_hist})
    assert [w["w"] for w in res["history"]["weeks"]] == ["2026-11-23", "2026-11-30"] and res["history"]["since"] == "2026-11-24"


def test_a_failed_github_read_keeps_the_earlier_history(monkeypatch):
    prev_hist = H.update(None, sec("2026-11-24T10:00+02:00", pr(1)))
    _stub_collect(monkeypatch, {"org": "x", "at": "2026-12-03T10:00+02:00", "unavailable": "the GitHub read failed"})
    res = BD.collect_prs(type('J', (), {'search': staticmethod(lambda *a, **k: [])})(), [], {"history": prev_hist})
    assert res["unavailable"] and res["history"] == prev_hist


def test_a_first_build_without_any_earlier_file_starts_the_history(monkeypatch):
    _stub_collect(monkeypatch, sec("2026-12-03T10:00+02:00", pr(1), pr(2), kept=2, noKey=0, bots=0, noRelease=0, unknownKeys=0))
    res = BD.collect_prs(type('J', (), {'search': staticmethod(lambda *a, **k: [])})(), [], None)
    assert len(res["history"]["weeks"]) == 1 and res["history"]["since"] == "2026-12-03"


def test_a_seed_adds_only_the_weeks_the_history_lacks_and_never_replaces_a_recorded_one():
    seed = {"since": "2026-09-06", "weeks": [{"w": "2026-08-31", "d": "2026-09-06", "g": [], "e": [], "rc": True}, {"w": "2026-11-30", "d": "2026-12-06", "g": [], "e": [], "rc": True}]}
    h = H.update(None, sec("2026-12-02T10:00+02:00", pr(1)))                      # a recorded week of 2026-11-30
    m = H.merge_seed(h, seed)
    assert [w["w"] for w in m["weeks"]] == ["2026-08-31", "2026-11-30"] and m["since"] == "2026-09-06"
    assert not m["weeks"][1].get("rc") and len(m["weeks"][1]["e"]) == 1            # the recorded week wins
    assert H.merge_seed(m, seed) == m and H.merge_seed(h, None) == h and H.merge_seed(None, {"weeks": "x"}) is None
    assert H.update(m, sec("2026-12-09T10:00+02:00", pr(1)))["since"] == "2026-09-06"
    assert H.merge_seed(None, seed)["since"] == "2026-09-06"


def test_the_build_reads_the_seed_from_the_named_file(monkeypatch, tmp_path):
    f = tmp_path / "seed.json"
    f.write_text(json.dumps({"since": "2026-09-06", "weeks": [{"w": "2026-08-31", "d": "2026-09-06", "g": [], "e": [], "rc": True}]}))
    monkeypatch.setenv("PRS_HISTORY_SEED_FILE", str(f))
    _stub_collect(monkeypatch, sec("2026-12-03T10:00+02:00", pr(1), pr(2), kept=2, noKey=0, bots=0, noRelease=0, unknownKeys=0))
    res = BD.collect_prs(type('J', (), {'search': staticmethod(lambda *a, **k: [])})(), [], None)
    assert [w["w"] for w in res["history"]["weeks"]] == ["2026-08-31", "2026-11-30"] and res["history"]["since"] == "2026-09-06"
    monkeypatch.setenv("PRS_HISTORY_SEED_FILE", str(tmp_path / "missing.json"))
    assert len(BD.collect_prs(type('J', (), {'search': staticmethod(lambda *a, **k: [])})(), [], None)["history"]["weeks"]) == 1


def test_closed_pull_requests_of_the_week_join_the_population_by_group_only():
    gone = [{"pj": ["PMN"], "rl": ["26.4"], "tm": ["Team A"]}, {"pj": ["CXCO"], "rl": ["26.4"], "tm": ["Team B"]}, {"pj": ["PMN"], "rl": ["26.4"], "tm": ["Team A"]}]
    s = H.snapshot(sec("2026-12-03T10:00+02:00", pr(1), closedWeek=gone))
    assert len(s["e"]) == 1 and len(s["x"]) == 3                     # one still open, three closed in the week
    assert len(s["g"]) == 2 and s["x"] == sorted(s["x"])            # the closed ones share the groups of the page's filters (PMN / Team A appears once)
    blob = json.dumps(s)
    assert "secret" not in blob


def test_a_week_whose_closed_pull_requests_were_not_read_is_not_recorded():
    assert H.snapshot({"org": "x", "at": "2026-12-03T10:00+02:00", "activeDays": 14, "list": [pr(1)], "closedWeekUnavailable": True}) is None
    h = H.update(None, sec("2026-12-01T10:00+02:00", pr(1)))
    assert H.update(h, {"org": "x", "at": "2026-12-02T10:00+02:00", "activeDays": 14, "list": [pr(1), pr(2)]}) == h      # the earlier record of the week stays
