"""Open pull requests waiting more than N days, per Jira project.

Mirrors the logic of the "Pull requests per developer" dashboard so the number in the
management view matches what a manager sees when they open it:

  * a PR is "waiting" when it is still open and was created more than N calendar days ago
    (age = today - created date);
  * the window is the last 90 days (PRs created in it);
  * draft PRs are left out (the list of open drafts comes from the pipeline; when it is not available
    the count is made without this filter);
  * a developer is listed only when their name is in the WFM R&D headcount (Otel) - the page's
    "WFM org" rule; automation accounts keep their own rule and are not filtered by it;
  * a project maps to a dashboard Product (PRODUCT_PROJECTS) and the PRs counted are those of
    the developers placed under that Product (team membership, narrowed to one product when
    over 85% of a developer's Jira-keyed PRs belong to it);
  * a developer is listed only when at least 10% of their PRs are in the Product's Jira
    project(s), in the period or across the whole data window.

Not applied: the Roles filter, which is off by default on the page.

Read-only. When the PR data or the headcount is unavailable the caller omits the line rather
than show a number that would not match the dashboard.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone

logger = logging.getLogger(__name__)

PRODUCT_PROJECTS = {
    "CXone Coaching": ["CXCO"],
    "CXone Supervisor": ["CXSUP"],
    "CXone WFM": ["CXWFM"],
    "EEM": ["EEM"],
    "Performance Management": ["PMN"],
    "Workforce Management (IEX Integrated)": ["WFM"],
    "Enhanced Strategic Planner": ["ESP"],
    "WFM Integrations": ["CXINT", "INT"],
}
_BOT = re.compile(r"jenkins|dependabot|renovate|\[bot\]|github-actions", re.I)
WINDOW_DAYS = 90
MIN_IN = 0.10
ALLOCATION = 0.85


def norm_name(s: str | None) -> str:
    """Same normalisation as the page: no accents, case or punctuation."""
    t = unicodedata.normalize("NFKD", str(s or ""))
    t = "".join(c for c in t if " " <= c <= "~").lower()
    return re.sub(r"[^a-z]+", " ", t).strip()


def load_rows(path: str | None = None, repo: str | None = None, ref: str = "data",
              file: str = "artifact_rows.json", token: str | None = None):
    """Load a JSON file from a local path, or from a GitHub repo branch (read with a token)."""
    try:
        if path:
            with open(path) as f:
                return json.load(f)
        if repo and token:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/contents/{file}?ref={ref}",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
    except Exception as exc:  # noqa: BLE001 - any failure means "no data", never a crash
        logger.warning("PR data unavailable: %s", exc)
    return None


def waiting_by_project(data: dict, headcount: list[str] | None = None, days: int = 7,
                       today: date | None = None, drafts: set[tuple[str, int]] | None = None) -> dict[str, int]:
    """{project key: number of open PRs older than `days`} for every project with a Product.
    Without a headcount the WFM-org rule is not applied (the count can then be slightly higher
    than the dashboard's: on the current data only PMN differs, by one PR)."""
    hc = {norm_name(n) for n in headcount} if headcount else None
    today = today or date.fromisoformat(data["asof"])
    start = today - timedelta(days=WINDOW_DAYS - 1)
    projects, products = data["projects"], data["products"]

    def keys(mask: int) -> list[str]:
        return [p for i, p in enumerate(projects) if mask & (1 << i)]

    k2p = {k: p for p, ks in PRODUCT_PROJECTS.items() for k in ks}
    team_product = [t[1] for t in data.get("teams", [])]

    # People: accounts with the same name are one developer.
    canon: dict[str, dict] = {}
    pidx = []
    for login, name, _mask, teams, _role in data["people"]:
        k = (name or login).strip().lower()
        m = canon.setdefault(k, {"login": login, "name": name, "ts": set(), "bot": True})
        m["ts"] |= set(teams if isinstance(teams, list) else [])
        m["bot"] = m["bot"] and bool(_BOT.search(login) or _BOT.search(name or ""))
        pidx.append(m)
    for m in canon.values():
        m["prods"] = {team_product[t] for t in m["ts"] if team_product[t] is not None}

    # Product allocation (85% rule), over all data.
    playvox = products.index("Playvox") if "Playvox" in products else -1
    tally: dict[int, list] = {}
    for r in data["rows"]:
        m = pidx[r[0]]
        if m["bot"]:
            continue
        ps = {k2p[k] for k in keys(r[7] & ~(r[8] or 0)) if k in k2p}
        if not ps:
            continue
        e = tally.setdefault(id(m), [m, 0, Counter()])
        e[1] += 1
        for p in ps:
            e[2][p] += 1 / len(ps)
    for m, n, by in tally.values():
        if playvox in m["prods"] or not by:
            continue
        top, best = by.most_common(1)[0]
        if top in products and best / n > ALLOCATION:
            m["prods"] = {products.index(top)}

    out: dict[str, int] = {}
    for pname, pkeys in PRODUCT_PROJECTS.items():
        if pname not in products:
            continue
        pi = products.index(pname)
        members = [
            r for r in data["rows"]
            if pi in pidx[r[0]]["prods"]
            and (hc is None or pidx[r[0]]["bot"] or norm_name(pidx[r[0]]["name"] or pidx[r[0]]["login"]) in hc)
        ]
        period = [r for r in members if start <= date.fromisoformat(r[2]) <= today]

        def share(rows):
            tot, inn = Counter(), Counter()
            for r in rows:
                login = pidx[r[0]]["login"]
                tot[login] += 1
                if any(k in pkeys for k in keys(r[7] & ~(r[8] or 0))):
                    inn[login] += 1
            return tot, inn

        tot, inn = share(period)
        tw, iw = share(members)
        keep = {l for l in tot if inn[l] / tot[l] >= MIN_IN or iw[l] / tw[l] >= MIN_IN}
        n = sum(
            1 for r in period
            if r[4] == 0 and pidx[r[0]]["login"] in keep and (today - date.fromisoformat(r[2])).days > days
            and not (drafts and (data["repos"][r[1]], r[6]) in drafts)   # draft PRs are not waiting for anyone
        )
        for k in pkeys:
            out[k] = n
    return out


# ---------------------------------------------------------------------------
# WFM R&D headcount, live from the Otel Power BI model (same query as the dashboard)
# ---------------------------------------------------------------------------

_HEADCOUNT_DAX = (
    "DEFINE VAR T = TODAY() "
    "VAR M = VALUE(FORMAT(DATE(YEAR(T - 89), MONTH(T - 89), 1), \"yyyymmdd\")) "
    "EVALUATE SUMMARIZECOLUMNS('Dim User'[Employee Name], "
    "FILTER(ALL('Dim Team'[Team R&D VP]), 'Dim Team'[Team R&D VP] = \"WFM\"), "
    "\"hc\", CALCULATE(COUNTROWS('Fact CX ENG Monthly HC'), 'Fact CX ENG Monthly HC'[MONTH_DAY_CODE] >= M))"
)


def _post(url: str, data: bytes, headers: dict) -> dict:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def parse_headcount(answer: dict) -> list[str]:
    """Names from a Power BI executeQueries answer."""
    names: list[str] = []
    for res in answer.get("results", []):
        for table in res.get("tables", []):
            for row in table.get("rows", []):
                for col, val in row.items():
                    if "Employee Name" in col and val:
                        names.append(str(val))
    return names


def fetch_headcount(tenant_id: str | None, client_id: str | None, client_secret: str | None,
                    dataset_id: str | None, workspace_id: str | None = None) -> list[str] | None:
    """Query the Otel model as a service principal (client credentials). None on any failure."""
    if not (tenant_id and client_id and client_secret and dataset_id):
        return None
    try:
        tok = _post(
            f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
            urllib.parse.urlencode({
                "grant_type": "client_credentials", "client_id": client_id,
                "client_secret": client_secret,
                "scope": "https://analysis.windows.net/powerbi/api/.default",
            }).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )["access_token"]
        base = "https://api.powerbi.com/v1.0/myorg"
        if workspace_id:
            base += f"/groups/{workspace_id}"
        answer = _post(
            f"{base}/datasets/{dataset_id}/executeQueries",
            json.dumps({"queries": [{"query": _HEADCOUNT_DAX}],
                        "serializerSettings": {"includeNulls": True}}).encode(),
            {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        )
        names = parse_headcount(answer)
        return names or None
    except Exception as exc:  # noqa: BLE001 - no headcount means no PR line, never a crash
        logger.warning("Otel headcount unavailable: %s", exc)
        return None


def headcount_from_repo(repo: str | None, ref: str, file: str, token: str | None,
                        max_age_hours: int = 48) -> list[str] | None:
    """Headcount written daily by the cloud refresh task. Ignored when older than
    `max_age_hours`, so a stalled refresh drops the PR line instead of drifting from the dashboard."""
    doc = load_rows(repo=repo, ref=ref, file=file, token=token)
    try:
        if not doc or not doc.get("names"):
            return None
        fetched = datetime.fromisoformat(str(doc["fetched_at"]).replace("Z", "+00:00"))
        age_h = (datetime.now(timezone.utc) - fetched).total_seconds() / 3600
        if age_h > max_age_hours:
            logger.warning("Otel headcount is %.0f h old (limit %d h) - not used", age_h, max_age_hours)
            return None
        return [str(n) for n in doc["names"]]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Otel headcount file unreadable: %s", exc)
        return None


def drafts_from_repo(repo: str | None, ref: str, file: str, token: str | None,
                     max_age_hours: int = 96) -> set[tuple[str, int]] | None:
    """Open draft PRs as {(repo name, number)}, written nightly by the pipeline. None when the file is
    missing or older than `max_age_hours` (the caller then counts without the draft filter)."""
    doc = load_rows(repo=repo, ref=ref, file=file, token=token)
    try:
        if not doc or "drafts" not in doc:
            return None
        fetched = datetime.fromisoformat(str(doc["fetched_at"]).replace("Z", "+00:00"))
        if (datetime.now(timezone.utc) - fetched).total_seconds() / 3600 > max_age_hours:
            logger.warning("Open-drafts list is older than %d h - not used", max_age_hours)
            return None
        out = set()
        for item in doc["drafts"]:
            name, _, num = str(item).rpartition("#")
            out.add((name, int(num)))
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("Open-drafts file unreadable: %s", exc)
        return None
