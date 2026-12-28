"""The pull request feed file (program_dashboard/pr_aging.py): the build reads the open and closed pull requests from a file written from the GitHub Power BI dataset,
so it makes no GitHub call. Synthetic data only."""
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "program_dashboard"))
import pr_aging as P  # noqa: E402

KEYS = ["CXREC", "CXQM", "CXFI"]
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.timezone.utc)


def row(n, t="CXREC-1 change", repo="svc-a", c="2026-12-01T08:00:00", r=None, fh=None, fb=None, d="N", b="N", a="a-person", h="nice-cxone:feature/x", org="nice-cxone", x=None):
    out = {"u": f"https://github.com/{org}/{repo}/pull/{n}", "t": t, "h": h, "c": c, "r": r or c, "fh": fh, "fb": fb, "d": d, "b": b, "a": a}
    if x:
        out["x"] = x
    return out


def feed(open_=(), closed=None, at="2026-12-21T09:30:00Z", **extra):
    f = {"version": 1, "source": "github-powerbi", "org": "nice-cxone", "generatedAt": at, "open": list(open_)}
    if closed is not None:
        f["closed"] = list(closed)
    f.update(extra)
    return f


def test_timestamps_in_both_dataset_and_iso_forms():
    assert P.feed_ts("12/18/2026 7:40:20 AM") == "2026-12-18T07:40:20Z"
    assert P.feed_ts("12/18/2026 7:40:20 PM") == "2026-12-18T19:40:20Z"
    assert P.feed_ts("2026-12-18T07:40:20") == "2026-12-18T07:40:20Z"
    assert P.feed_ts("2026-12-18T09:40:20+02:00") == "2026-12-18T07:40:20Z"
    assert P.feed_ts(None) is None and P.feed_ts("garbage") is None


def test_open_list_is_shaped_like_a_github_read():
    res = P.collect_from_feed(feed([row(1), row(2, t="no key here"), row(3, b="Y", a="dependabot[bot]"), row(4, repo="svc-b", fh="2026-12-02T08:00:00")]), KEYS, NOW)
    assert res["mode"] == "feed" and res["found"] == 4 and res["kept"] == 2 and res["noKey"] == 1 and res["bots"] == 1
    by = {(e["r"], e["n"]): e for e in res["list"]}
    assert by[("svc-a", 1)]["rv"] == "none" and by[("svc-b", 4)]["rv"] == "commented"
    assert by[("svc-a", 1)]["ci"] == "none" and by[("svc-a", 1)]["pj"] == ["CXREC"] and by[("svc-a", 1)]["ra"] == "2026-12-01"


def test_a_key_in_the_branch_name_counts_and_the_owner_prefix_is_dropped():
    res = P.collect_from_feed(feed([row(5, t="Update toggles", h="nice-cxone:feature/CXQM-123-toggle")]), KEYS, NOW)
    assert [e["pj"] for e in res["list"]] == [["CXQM"]]


def test_a_pull_request_made_as_a_draft_waits_from_the_ready_time():
    res = P.collect_from_feed(feed([row(6, c="2026-11-01T08:00:00", r="2026-11-20T08:00:00", d="Y")]), KEYS, NOW)
    assert res["list"][0]["ra"] == "2026-11-20"


def test_other_organisations_are_left_out():
    res = P.collect_from_feed(feed([row(7, org="nice-illuminate"), row(8)]), KEYS, NOW)
    assert res["found"] == 1


def test_closed_week_counts_only_the_last_seven_days():
    closed = [row(10, x="2026-12-20T08:00:00"), row(11, x="2026-12-10T08:00:00"), row(12, t="no key", x="2026-12-20T08:00:00"), row(13, b="Y", x="2026-12-20T08:00:00")]
    res = P.collect_from_feed(feed([], closed), KEYS, NOW)
    assert res["closedWeek"] == [{"pj": ["CXREC"], "ik": ["CXREC-1"]}]


def test_no_closed_list_says_the_week_is_unavailable():
    assert P.collect_from_feed(feed([row(1)]), KEYS, NOW)["closedWeekUnavailable"] is True


def test_load_feed_refuses_old_missing_broken_and_foreign_feeds(tmp_path, capsys):
    path = tmp_path / "f.json"
    assert P.load_feed(None, NOW) is None and P.load_feed(str(path), NOW) is None
    path.write_text("{not json"); assert P.load_feed(str(path), NOW) is None
    path.write_text(json.dumps(feed(at="2026-12-19T09:30:00Z"))); assert P.load_feed(str(path), NOW) is None
    path.write_text(json.dumps(feed(org="nice-illuminate"))); assert P.load_feed(str(path), NOW) is None
    path.write_text(json.dumps(feed())); assert P.load_feed(str(path), NOW)["source"] == "github-powerbi"


def test_collect_uses_the_feed_and_never_calls_github(tmp_path, monkeypatch):
    path = tmp_path / "f.json"; path.write_text(json.dumps(feed([row(1)], [], keys=KEYS)))
    monkeypatch.setenv("PR_FEED_FILE", str(path))
    monkeypatch.setattr(P, "gql", lambda *a, **k: (_ for _ in ()).throw(AssertionError("GitHub was called")))
    monkeypatch.setattr(P, "token", lambda: (_ for _ in ()).throw(AssertionError("a token was asked for")))
    res = P.collect(KEYS, now=NOW)
    assert res["mode"] == "feed" and res["kept"] == 1 and "unavailable" not in res


def test_a_stale_feed_falls_back_to_the_github_read(tmp_path, monkeypatch):
    path = tmp_path / "f.json"; path.write_text(json.dumps(feed([row(1)], [], at="2026-12-18T09:30:00Z")))
    monkeypatch.setenv("PR_FEED_FILE", str(path))
    monkeypatch.setattr(P, "token", lambda: (_ for _ in ()).throw(P.PrFeedError("no token in the test")))
    assert P.collect(KEYS, now=NOW)["unavailable"]


def test_load_feed_needs_every_asked_key_in_the_feed(tmp_path, capsys):
    path = tmp_path / "f.json"
    path.write_text(json.dumps(feed(keys=["cxrec", "CXQM", "CXFI", "PMN"])))
    assert P.load_feed(str(path), NOW, ["CXREC", "PMN"]) is not None                # case does not matter, a superset is fine
    assert P.load_feed(str(path), NOW, ["CXREC", "CXCO"]) is None                   # CXCO was never read: GitHub is read instead
    assert "CXCO" in capsys.readouterr().out
    path.write_text(json.dumps(feed()))                                            # a feed that does not say which keys it holds is not trusted for a key set
    assert P.load_feed(str(path), NOW, ["CXREC"]) is None
    assert P.load_feed(str(path), NOW) is not None                                  # no keys asked: as before


def test_a_stale_feed_is_used_only_when_the_build_raises_the_limit_and_the_data_carries_the_feeds_own_time(tmp_path, monkeypatch):
    path = tmp_path / "f.json"
    path.write_text(json.dumps(feed([row(1)], at="2026-12-19T09:30:00Z")))                      # about 3 days older than NOW
    monkeypatch.delenv("PR_FEED_MAX_HOURS", raising=False)
    assert P.load_feed(str(path), NOW) is None                                                  # the default: GitHub is read instead
    monkeypatch.setenv("PR_FEED_MAX_HOURS", "banana")
    assert P.load_feed(str(path), NOW) is None                                                  # an unreadable limit changes nothing
    monkeypatch.setenv("PR_FEED_MAX_HOURS", "10")
    assert P.load_feed(str(path), NOW) is None                                                  # a limit can only be raised, never lowered below the normal one
    monkeypatch.setenv("PR_FEED_MAX_HOURS", "168")
    fd = P.load_feed(str(path), NOW)
    assert fd is not None
    res = P.collect_from_feed(fd, KEYS, NOW)
    assert res["mode"] == "feed" and res["at"].startswith("2026-12-19T09:30")                    # as old as the feed, not as new as the build
    fresh = P.collect_from_feed(feed([row(1)]), KEYS, NOW)
    assert fresh["at"].startswith(NOW.isoformat(timespec="minutes")[:16])                       # a fresh feed keeps the build's time
