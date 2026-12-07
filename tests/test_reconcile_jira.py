"""reconcile_jira.py: the pure parts (the Jira calls are exercised by the build check itself). Synthetic numbers only."""
import datetime as dt
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "program_dashboard"
sys.path.insert(0, str(HERE))
import reconcile_jira as RJ  # noqa: E402

NOW = dt.datetime(2026, 1, 10, 12, 0, tzinfo=dt.timezone.utc)


def test_compare_passes_equal_counts_and_fails_a_difference_beyond_the_tolerance(capsys):
    rows = [("A epics", 10, 10), ("A epics in Done", 4, 6)]
    assert RJ.compare(rows, 0) == ["A epics in Done: page 4 vs Jira 6"]
    assert RJ.compare(rows, 2) == []                                   # a tolerance covers an edit made while the check ran
    assert "FAIL  A epics in Done: page 4, Jira 6" in capsys.readouterr().out


def test_freshness_fails_an_old_pull_and_an_empty_current_release():
    data = {"generated": "2026-01-10T11:00:00+00:00", "current": "99.1", "epics": [{"fv": ["99.1"]}, {"fv": ["98.4"]}]}
    assert RJ.freshness(data, 6, NOW) == []
    old = {**data, "generated": "2026-01-10T04:00:00+00:00"}
    assert RJ.freshness(old, 6, NOW) == ["the pull is 8.0 h old"]
    empty = {**data, "epics": [{"fv": ["98.4"]}]}
    assert RJ.freshness(empty, 6, NOW) == ["no epics in the current release 99.1"]
    assert RJ.freshness({"current": "99.1", "epics": [{"fv": ["99.1"]}]}, 6, NOW) == ["the payload has no `generated` time"]


def test_products_fail_when_one_is_missing_unavailable_or_old_and_pass_when_counts_match(monkeypatch, capsys):
    monkeypatch.setattr(RJ.BD, "PRODUCTS", ["MS", "ENG"])
    monkeypatch.setattr(RJ, "jira_count", lambda j, jql: 2)                                      # Jira says 2 of everything
    now = dt.datetime.now().astimezone()
    good = {"generated": now.isoformat(), "current": "27.1", "releases": ["27.1"], "epics": [{"p": "MS", "s": "Done", "fv": ["27.1"]}, {"p": "MS", "s": "Done", "fv": ["27.1"]}],
            "bugs": [{"p": "MS", "s": "Open"}, {"p": "MS", "s": "Open"}]}
    ok = RJ.products(None, {"productList": ["MS", "ENG"], "products": {"MS": good, "ENG": {**good, "epics": [dict(e, p="ENG") for e in good["epics"]], "bugs": [dict(b, p="ENG") for b in good["bugs"]]}}}, 6, 0)
    assert ok == []
    bad = RJ.products(None, {"productList": ["MS"], "products": {"MS": {**good, "generated": (now - dt.timedelta(hours=9)).isoformat()}, "ENG": {"unavailable": "no running Major"}}}, 6, 0)
    assert any("lists products" in f for f in bad) and any("MS: the pull is 9." in f for f in bad) and any("ENG is not in the page" in f for f in bad)
    short = RJ.products(None, {"productList": ["MS", "ENG"], "products": {"MS": {**good, "epics": good["epics"][:1]}}}, 6, 0)
    assert any("MS epics in any of the releases (each counted once): page 1 vs Jira 2" in f for f in short) and any("ENG is not in the page (missing)" in f for f in short)


def test_areas_report_counts_found_teams_without_naming_a_manager_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr(RJ.BD, "SCOPE_CFG", {"areas_project": "P1"})
    data = {"epics": [{"p": "P1", "tm": ["Team One", "PandA- Auto"]}, {"p": "P2", "tm": ["Other Team"]}], "bugs": [{"p": "P1", "tm": "Bug Only"}, {"p": "P1"}]}
    RJ.areas_report(data, [{"name": "Some Manager", "teams": ["team-one", "PandA-Auto", "Other Team", "bug_only", "Gone"]}])
    out = capsys.readouterr().out
    assert "area 1: 3 of 5 teams found; not found: Other Team, Gone" in out and "Some Manager" not in out
