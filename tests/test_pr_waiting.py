from datetime import date

from src.messaging.pr_waiting import norm_name, waiting_by_project


def _data():
    # projects bit0=PMN; two people in team 0 -> product 0 (Performance Management)
    return {
        "asof": "2026-12-17",
        "projects": ["PMN"],
        "products": ["Performance Management"],
        "teams": [["Team", 0]],
        "people": [["a", "Ann Lee", 1, [0], "d"], ["b", "Bob Out", 1, [0], "d"], ["jenkins", "Jenkins", 0, [0], ""]],
        "repos": ["r"],
        # [person, repo, created, closed, state(0=open), title, num, projMask, infMask]
        "rows": [
            [0, 0, "2026-12-01", None, 0, "old open", 1, 1, 0],      # counts
            [0, 0, "2026-12-14", None, 0, "recent open", 2, 1, 0],   # too new
            [0, 0, "2026-12-01", "2026-12-02", 1, "merged", 3, 1, 0],  # not open
            [1, 0, "2026-12-01", None, 0, "not in headcount", 4, 1, 0],
        ],
    }


def test_counts_old_open_prs_of_headcount_only():
    assert waiting_by_project(_data(), ["Ann Lee"], days=7)["PMN"] == 1


def test_without_headcount_the_org_rule_is_skipped():
    assert waiting_by_project(_data(), None)["PMN"] == 2   # Ann and Bob both counted
    assert waiting_by_project(_data(), [])["PMN"] == 2


def test_name_normalisation_matches_page():
    assert norm_name("Zoë  O'Neil-Smith") == "zoe o neil smith"


def test_parse_headcount_reads_names_from_power_bi_answer():
    from src.messaging.pr_waiting import fetch_headcount, parse_headcount
    answer = {"results": [{"tables": [{"rows": [
        {"Dim User[Employee Name]": "Ann Lee", "[hc]": 3},
        {"Dim User[Employee Name]": "Bob Out", "[hc]": 1},
        {"Dim User[Employee Name]": None, "[hc]": 1},
    ]}]}]}
    assert parse_headcount(answer) == ["Ann Lee", "Bob Out"]
    assert fetch_headcount(None, None, None, None) is None   # no credentials -> no headcount


def test_headcount_file_must_be_fresh(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from src.messaging import pr_waiting as m
    def doc(hours):
        t = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"fetched_at": t, "names": ["Ann Lee"]}
    monkeypatch.setattr(m, "load_rows", lambda **k: doc(5))
    assert m.headcount_from_repo("r", "b", "f", "t") == ["Ann Lee"]
    monkeypatch.setattr(m, "load_rows", lambda **k: doc(60))
    assert m.headcount_from_repo("r", "b", "f", "t") is None
    monkeypatch.setattr(m, "load_rows", lambda **k: None)
    assert m.headcount_from_repo("r", "b", "f", "t") is None


def test_draft_prs_are_not_counted():
    # row "old open" (repo r, #1) is a draft -> nothing left waiting for Ann
    assert waiting_by_project(_data(), ["Ann Lee"], days=7, drafts={("r", 1)})["PMN"] == 0
    assert waiting_by_project(_data(), ["Ann Lee"], days=7, drafts=None)["PMN"] == 1


def test_drafts_file_must_be_fresh(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from src.messaging import pr_waiting as m
    def doc(h):
        return {"fetched_at": (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"), "drafts": ["repo-a#12"]}
    monkeypatch.setattr(m, "load_rows", lambda **k: doc(10))
    assert m.drafts_from_repo("r", "b", "f", "t") == {("repo-a", 12)}
    monkeypatch.setattr(m, "load_rows", lambda **k: doc(200))
    assert m.drafts_from_repo("r", "b", "f", "t") is None


def test_line_says_which_day_the_count_is_from():
    from src.messaging.managerial_summary import ManagerialSummaryReporter
    r = ManagerialSummaryReporter.__new__(ManagerialSummaryReporter)
    r._pr_waiting, r._pr_days, r._pr_url, r._pr_asof = {"PMN": 3}, 7, None, "2026-12-08"
    assert "waiting more than 7 days, as of 8 Dec</p>" in r._pr_line("PMN")
    r._pr_asof = None
    assert "as of" not in r._pr_line("PMN")
