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
