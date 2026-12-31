import json

from src.messaging.managerial_summary import ManagerialSummaryReporter
from src.messaging.pr_waiting import load_counts


def test_load_counts_reads_the_file_and_rejects_bad_data(tmp_path):
    good = tmp_path / "c.json"
    good.write_text(json.dumps({"asof": "2030-01-02", "days": 7, "counts": {"ABC": 3}, "releases": {"ABC": "1.0"}}))
    assert load_counts(path=str(good))["counts"] == {"ABC": 3}
    bad = tmp_path / "b.json"
    bad.write_text("{}")
    assert load_counts(path=str(bad)) is None
    assert load_counts(path=str(tmp_path / "missing.json")) is None
    assert load_counts(repo="o/r", token=None) is None


def test_line_says_release_day_and_links_delivery_pulse():
    r = ManagerialSummaryReporter.__new__(ManagerialSummaryReporter)
    r._pr_waiting, r._pr_releases, r._pr_days = {"ABC": 1}, {"ABC": "1.0"}, 7
    r._pr_asof, r._pr_url = "2030-01-02", "https://example.invalid/dp"
    line = r._pr_line("ABC")
    assert "<strong>1</strong> open pull request in 1.0 waiting 7+ days, as of 2 Jan" in line
    assert "Open Delivery Pulse" in line
    assert r._pr_line("XYZ") == ""
