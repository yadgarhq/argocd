#!/usr/bin/env python3
"""Refuse a pull request that changes the migration seed allowlist unless Max labelled it (ADR-1906, yaadgaar 1377).

    seed_allowlist_label.py        # env: GITHUB_TOKEN, GITHUB_REPOSITORY, PR_NUMBER

`scripts/gates/migration_seed_allowlist.json` lists the seed INSERTs that auto-pin deploys
without a human. A pull request that changes it needs the label `seed-allowlist-approved`,
and the label must have been applied by `m-agahi` (Max). A label name alone proves nothing:
anyone with triage can set one. So the guard reads the issue events and checks the actor of
the LAST `labeled`/`unlabeled` event for that label.

FAILS CLOSED. A read error, a missing token, a bad PR number, or a listing that still has full pages at its page cap (3000 files; 3000 events) is a failure, never a pass. The job that runs this has no path filter and no
skip: it runs on every pull request and passes at once when the allowlist is untouched, so
that `ci` (which `needs` it) always has a result to wait for.

THE ACCOUNT: `m-agahi` is the only collaborator of yadgarhq/argocd (admin) and the only
org member; argocd has no CODEOWNERS and no ruleset bypass actor to read it from.

Standard library only, so the job needs no install step.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

ALLOWLIST = "scripts/gates/migration_seed_allowlist.json"
LABEL = "seed-allowlist-approved"
OWNERS = frozenset({"m-agahi"})
FILES_CAP = 3000  # GitHub returns at most 3000 files for a pull request.
EVENTS_CAP = 3000  # a pull request with more issue events than this is refused, never read in part.
PAGE = 100


class PageCapError(Exception):
    """A listing still returned full pages at the page cap: the rest cannot be seen, so the guard refuses."""


def _pages(get, path, cap):
    """Every row of a paged listing, reading at most `cap // PAGE` pages. A full page at the cap raises `PageCapError`."""
    rows = []
    for page in range(1, cap // PAGE + 1):
        batch = get(f"{path}{'&' if '?' in path else '?'}per_page={PAGE}&page={page}")
        if not isinstance(batch, list):
            raise ValueError(f"{path}: not a list")
        rows.extend(batch)
        if len(batch) < PAGE:
            return rows
    raise PageCapError(f"{path} still returned full pages at the page cap of {cap // PAGE} pages ({cap} rows)")


def judge(get, repo_path: str, pr: int) -> tuple[bool, str]:
    """(ok, reason). `get(path)` returns parsed JSON for one page or raises."""
    try:
        files = _pages(get, f"{repo_path}/pulls/{pr}/files", FILES_CAP)
    except PageCapError as exc:
        return False, f"page cap reached, so the guard cannot see every changed file ({FILES_CAP} is GitHub's limit): {exc}"
    except Exception as exc:  # fail closed on any read error
        return False, f"cannot read the changed files: {exc}"
    touched = {name for f in files for name in (f.get("filename"), f.get("previous_filename")) if name}
    if ALLOWLIST not in touched:
        return True, "the pull request does not touch the seed allowlist"
    try:
        events = _pages(get, f"{repo_path}/issues/{pr}/events", EVENTS_CAP)
    except PageCapError as exc:
        return False, f"page cap reached, so the guard cannot see every label event: {exc}"
    except Exception as exc:
        return False, f"cannot read the label events: {exc}"
    state = None  # the actor of the label's latest `labeled`, or None when absent
    for ev in events:
        if ev.get("event") not in ("labeled", "unlabeled") or (ev.get("label") or {}).get("name") != LABEL:
            continue
        state = ((ev.get("actor") or {}).get("login") or "") if ev["event"] == "labeled" else None
    if state is None:
        return False, f"the pull request changes {ALLOWLIST} and carries no `{LABEL}` label (ADR-1906)"
    if state.lower() not in OWNERS:
        return False, f"`{LABEL}` was applied by {state or 'an unknown actor'}, not by {', '.join(sorted(OWNERS))} (ADR-1906)"
    return True, f"`{LABEL}` applied by {state}"


def _github(token: str, api: str):
    def get(path):
        req = urllib.request.Request(
            api + path,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https API host
            return json.load(resp)

    return get


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    number = os.environ.get("PR_NUMBER", "")
    if not token or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[0-9]+", number):
        print("seed-allowlist: token, repository or PR number missing or malformed; refusing", file=sys.stderr)
        return 1
    ok, reason = judge(_github(token, os.environ.get("GITHUB_API_URL", "https://api.github.com")), f"/repos/{repo}", int(number))
    print(f"seed-allowlist: {'ok' if ok else 'REFUSED'}: {reason}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
