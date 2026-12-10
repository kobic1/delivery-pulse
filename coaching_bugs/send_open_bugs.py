#!/usr/bin/env python3
"""Weekday email: Coaching (CXCO) open bugs split into Accessibility, Lyra and Functional.

Counts come straight from the Jira REST API (no LLM, so a send costs no tokens) and are checked before anything is sent:
the three categories must not overlap and must add up to the total, otherwise nothing is mailed.

Definitions (shown in the email):
  open           issuetype = Bug in project CXCO and statusCategory != Done (so bugs in Validation count as open)
  Lyra           reporter is one of the accounts in COACHING_LYRA_REPORTERS (comma separated Jira account ids)
  Accessibility  "Accessibility" in the summary, and not Lyra
  Functional     everything else

Environment (the repo is public, so no address and no account id is ever in git):
  JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN   Jira access (secrets)
  POWER_AUTOMATE_EMAIL_URL                    mail flow (secret), used by dashboards/send_email.py
  COACHING_LYRA_REPORTERS                     Jira account ids of the Lyra reporters (variable)
  EMAIL_SUBSCRIPTIONS                         variable; dashboards.coaching_open_bugs.to / .cc say who gets the email
  COACHING_BUGS_GREETING                      optional, default "Hi,"

    python3 coaching_bugs/send_open_bugs.py --audience none            # build only, print the numbers
    python3 coaching_bugs/send_open_bugs.py --audience test --to a@x   # send to the --to address only
    python3 coaching_bugs/send_open_bugs.py --audience subscribers     # send to the subscription list
"""
from __future__ import annotations

import argparse
import base64
import datetime
import html
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "dashboards"))
import subscriptions  # noqa: E402

SUBSCRIPTION_KEY = "coaching_open_bugs"
OPEN = "project = CXCO AND issuetype = Bug AND statusCategory != Done"
ACC = 'summary ~ "Accessibility"'
VAL = "status = Validation"


def _jira():
    base = os.environ["JIRA_BASE_URL"].rstrip("/")
    token = base64.b64encode(f"{os.environ['JIRA_EMAIL']}:{os.environ['JIRA_API_TOKEN']}".encode()).decode()
    return base, token


def count(jql: str) -> int:
    base, token = _jira()
    req = urllib.request.Request(
        base + "/rest/api/3/search/approximate-count", data=json.dumps({"jql": jql}).encode(),
        headers={"Authorization": "Basic " + token, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return int(json.load(r)["count"])


def link(jql: str) -> str:
    base, _ = _jira()
    return base + "/issues/?jql=" + urllib.parse.quote(jql + " ORDER BY created DESC", safe="")


def lyra_clause() -> str:
    ids = [i.strip() for i in os.environ.get("COACHING_LYRA_REPORTERS", "").split(",") if i.strip()]
    if not ids:
        sys.exit("FATAL: COACHING_LYRA_REPORTERS is empty. Nothing was sent.")
    return "reporter in (" + ",".join(f'"{i}"' for i in ids) + ")"


def gather() -> dict:
    ly = lyra_clause()
    cats = [
        ("Accessibility", f"{OPEN} AND {ACC} AND NOT {ly}"),
        ("Lyra", f"{OPEN} AND {ly} AND NOT {ACC}"),
        ("Functional (excluding Lyra and Accessibility)", f"{OPEN} AND NOT {ly} AND NOT {ACC}"),
    ]
    rows = [{"name": n, "n": count(j), "url": link(j), "nv": count(j + " AND " + VAL), "vurl": link(j + " AND " + VAL)} for n, j in cats]
    return {"rows": rows, "total": count(OPEN), "total_url": link(OPEN),
            "total_val": count(OPEN + " AND " + VAL), "total_val_url": link(OPEN + " AND " + VAL),
            "overlap": count(f"{OPEN} AND {ACC} AND {ly}")}


def check(d: dict) -> None:
    """Refuse to send numbers that do not reconcile."""
    if d["overlap"] != 0:
        sys.exit(f"FATAL: {d['overlap']} bug(s) are both Lyra and Accessibility, so the categories overlap. Nothing was sent.")
    if sum(r["n"] for r in d["rows"]) != d["total"]:
        sys.exit(f"FATAL: categories add up to {sum(r['n'] for r in d['rows'])} but the total is {d['total']}. Nothing was sent.")
    if sum(r["nv"] for r in d["rows"]) != d["total_val"]:
        sys.exit("FATAL: the Validation counts do not add up to the Validation total. Nothing was sent.")


def render(d: dict, today: datetime.date, greeting: str) -> tuple[str, str]:
    a, ly, f = [r["n"] for r in d["rows"]]
    tot, totv = d["total"], d["total_val"]
    when = f"{today.day} {today.strftime('%b %Y')}"
    font = "font-family:Segoe UI,Arial,sans-serif;font-size:14px;"
    td = f'style="padding:8px 12px;border:1px solid #d0d7de;{font}'
    th = f'style="padding:8px 12px;border:1px solid #d0d7de;background:#f3f4f6;{font}text-align:%s;"'

    def cell(n, url, bold=False):
        if not n:
            return f'<td {td}text-align:right;">0</td>'
        t = f"<b>{n}</b>" if bold else str(n)
        return f'<td {td}text-align:right;"><a href="{html.escape(url)}" style="color:#0b5cad;text-decoration:underline;">{t}</a></td>'

    rows = "".join(f'<tr><td {td}">{html.escape(r["name"])}</td>{cell(r["n"], r["url"])}{cell(r["nv"], r["vurl"])}</tr>' for r in d["rows"])
    rows += f'<tr><td {td}"><b>Total open bugs</b></td>{cell(tot, d["total_url"], True)}{cell(totv, d["total_val_url"], True)}</tr>'
    p = f'style="{font}color:#1f2328;line-height:1.5;margin:0 0 12px 0;"'
    body = f"""<div>
<p {p}>{html.escape(greeting)}</p>
<p {p}><b>The Coaching project (CXCO) has {tot} open bugs as of {when}: {ly} Lyra, {a} Accessibility and {f} Functional.</b> {totv} of the {tot} are in Validation (fix delivered, verification pending); the other {tot - totv} have no fix yet.</p>
<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin:0 0 12px 0;">
<tr><th {th % 'left'}>Category</th><th {th % 'right'}>Open bugs</th><th {th % 'right'}>Of which in Validation</th></tr>
{rows}
</table>
<p {p}><b>How the numbers are defined</b></p>
<ul style="{font}color:#1f2328;line-height:1.5;margin:0 0 12px 0;">
<li><b>Open:</b> Jira issue type Bug in project CXCO with a status category other than Done. This includes the bugs in Validation.</li>
<li><b>Lyra:</b> bugs reported by the two designated Lyra reporter accounts.</li>
<li><b>Accessibility:</b> bugs with &ldquo;Accessibility&rdquo; in the summary.</li>
<li><b>Functional:</b> all other open bugs, so the three categories do not overlap and add up to the total.</li>
</ul>
<p {p}>Each number links to the matching issues in Jira. This is a status snapshot; no action is requested.</p>
<p style="{font}color:#6b7280;margin:0;">Sent automatically every weekday from Jira.</p>
</div>"""
    subject = f"Coaching (CXCO) open bugs as of {when}: {tot} open ({ly} Lyra, {a} Accessibility, {f} Functional)"
    return subject, body


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audience", choices=["none", "test", "subscribers"], default="none")
    ap.add_argument("--to", default="", help="Recipient(s) for --audience test, semicolon-separated.")
    ap.add_argument("--out", default=os.path.join(HERE, "build"), help="Where the HTML is written.")
    args = ap.parse_args()

    d = gather()
    check(d)
    today = datetime.datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    subject, body = render(d, today, os.environ.get("COACHING_BUGS_GREETING", "Hi,"))
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "coaching_open_bugs.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    print(f"{subject}\nbuilt {path}")

    if args.audience == "none":
        return 0
    if args.audience == "test":
        if not args.to:
            sys.exit("FATAL: --audience test needs --to.")
        to, cc = args.to, ""
    else:
        to_l = subscriptions.dashboard(SUBSCRIPTION_KEY, "to")
        if not to_l:
            sys.exit(f"FATAL: EMAIL_SUBSCRIPTIONS has no dashboards.{SUBSCRIPTION_KEY}.to list. Nothing was sent.")
        to, cc = ";".join(to_l), ";".join(subscriptions.dashboard(SUBSCRIPTION_KEY, "cc") or [])
    cmd = [sys.executable, os.path.join(HERE, "..", "dashboards", "send_email.py"), "--to", to, "--subject", subject, "--body-file", path]
    if cc:
        cmd += ["--cc", cc]
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
