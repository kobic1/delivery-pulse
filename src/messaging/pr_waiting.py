"""Open pull requests waiting 7+ days, per Jira project, as Delivery Pulse counts them.

Delivery Pulse does the counting (its "Pull Requests Waiting 7+ Days" card: open PRs, calendar days,
the project's current release) and leaves a small counts file in the private pipeline repo. This module
only reads it, so the management view matches what a manager sees when they open the dashboard.
The data is as fresh as the last Delivery Pulse build; the message says which day that was.

Read-only. When the file cannot be read the caller omits the line.
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)


def load_counts(path: str | None = None, repo: str | None = None, ref: str = "data",
                file: str = "dp_pr_waiting.json", token: str | None = None) -> dict | None:
    """{asof, days, counts: {project: n}, releases: {project: release}} from a local file (testing)
    or from the private pipeline repo (needs a token with read access)."""
    try:
        if path:
            with open(path) as fh:
                data = json.load(fh)
        elif repo and token:
            url = f"https://api.github.com/repos/{repo}/contents/{urllib.parse.quote(file)}?ref={urllib.parse.quote(ref)}"
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
        else:
            return None
        return data if isinstance(data.get("counts"), dict) else None
    except Exception as exc:  # no data must never break the management view
        logger.warning("Could not load the PR counts (%s)", type(exc).__name__)
        return None
