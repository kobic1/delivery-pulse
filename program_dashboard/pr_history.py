"""Weekly snapshots of the open pull requests, so the dashboard can show how long they wait as a trend, not only as today's list.

The pull request section (`prs`, see pr_aging.py) is rebuilt every few hours and holds only the pull requests that are open now. This module keeps one small record per
calendar week (Monday start, the week of the dashboard's Week view) inside that same section, as `prs.history`, so it travels with the `prs.json` the build already
carries from one run to the next. Nothing else is stored or read: no new file, no new workflow step.

A record keeps, for the pull requests that were open with activity in the last `activeDays` days when the week's LAST build ran:
  d  the day of that build (the page counts business days up to it)
  g  the distinct (Jira projects, releases, teams) combinations, so the page can apply its Projects, Release and Teams filters exactly as it does to today's list
  e  one [group index, ready-for-review day] pair per pull request still open at the end of the week
  x  the group index of every pull request that was open that week and closed or merged before its end (the week's population is e plus x: "in the pipe during the week")
  rc true for a week rebuilt from GitHub's timelines (pr_history_backfill.py) instead of recorded live
  nt true when some pull request of the feed had no team information (a list kept from before teams were read): the week cannot be filtered by team
The history also holds `since`, the day of the first record, so the page can tell "recording had not started" from "no snapshot was taken".
No title, number, repository, author or reviewer is kept (the repository is public; the titles are internal). A week with no read, or with no release lookup, is not recorded.

    history = update(previous_section.get("history"), section)      # section: the fresh `prs` section, after the releases were attached
"""
from __future__ import annotations

import datetime as dt

KEEP_WEEKS = 104        # two years of weekly records; about 7 KB each at 450 pull requests, so the page grows by under 1 MB a year


def monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _day(value) -> dt.date | None:
    try:
        return dt.datetime.fromisoformat(str(value)).date() if len(str(value)) > 10 else dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def snapshot(section: dict) -> dict | None:
    """The week record of this build, or None when the section cannot give one (no list, not read, releases not resolved)."""
    if not section or section.get("unavailable") or section.get("releasesUnavailable") or not isinstance(section.get("list"), list):
        return None
    asof = _day(section.get("at"))
    if asof is None:
        return None
    active = int(section.get("activeDays") or 14)
    groups: dict[tuple, int] = {}
    entries = []
    no_team = False
    for x in section["list"]:
        ra, up = _day(x.get("ra")), _day(x.get("up"))
        if ra is None or up is None or (asof - up).days > active or not isinstance(x.get("rl"), list):
            continue
        key = (tuple(sorted(x.get("pj") or [])), tuple(sorted(x.get("rl") or [])), tuple(sorted(x.get("tm") or [])))
        if not key[0]:
            continue
        no_team = no_team or not isinstance(x.get("tm"), list)
        gi = groups.setdefault(key, len(groups))
        entries.append([gi, ra.isoformat()])
    closed = section.get("closedWeek")
    if not isinstance(closed, list):
        return None                  # the closed pull requests of the week were not read: the week's population is unknown, so the week is not recorded
    gone = []
    for x in closed:
        if not isinstance(x.get("rl"), list) or not x.get("pj"):
            continue
        key = (tuple(sorted(x.get("pj") or [])), tuple(sorted(x.get("rl") or [])), tuple(sorted(x.get("tm") or [])))
        no_team = no_team or not isinstance(x.get("tm"), list)
        gone.append(groups.setdefault(key, len(groups)))
    entries.sort()
    rec = {"w": monday(asof).isoformat(), "d": asof.isoformat(), "g": [[list(k[0]), list(k[1]), list(k[2])] for k in groups], "e": entries, "x": sorted(gone)}
    if no_team:
        rec["nt"] = True
    return rec


def merge_seed(history: dict | None, seed: dict | None) -> dict | None:
    """The history with the weeks of a seed (rebuilt records, see pr_history_backfill.py) added for every week it does not hold yet. A recorded week is never replaced by a rebuilt one."""
    if not isinstance(seed, dict) or not isinstance(seed.get("weeks"), list):
        return history
    have = {w["w"] for w in ((history or {}).get("weeks") or []) if isinstance(w, dict)}
    add = [w for w in seed["weeks"] if isinstance(w, dict) and w.get("w") and w["w"] not in have]
    if not add:
        return history
    weeks = sorted(list((history or {}).get("weeks") or []) + add, key=lambda w: w["w"])
    since = min([str((history or {}).get("since") or "9999"), str(seed.get("since") or "9999"), *[str(w.get("d") or w["w"]) for w in add]])
    return {"since": since, "weeks": weeks[-KEEP_WEEKS:]}


def update(history: dict | None, section: dict) -> dict | None:
    """The history with this build's record in place of any earlier one of the same week (the last build of a week is the week's record). The earlier history is returned
    unchanged when this build cannot give a record. Returns None when there is no history at all."""
    weeks = [w for w in ((history or {}).get("weeks") or []) if isinstance(w, dict) and w.get("w")]
    rec = snapshot(section)
    if rec:
        weeks = [w for w in weeks if w["w"] != rec["w"]] + [rec]
    weeks.sort(key=lambda w: w["w"])
    if not weeks:
        return None
    since = min([str((history or {}).get("since") or "9999"), min(str(w.get("d") or w["w"]) for w in weeks)])
    return {"since": since, "weeks": weeks[-KEEP_WEEKS:]}
