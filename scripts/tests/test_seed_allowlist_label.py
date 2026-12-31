"""`scripts/seed_allowlist_label.py`: the label guard on the migration seed allowlist (ADR-1906, yaadgaar 1377).

No network. GitHub is a fake `get(path)` that returns pre-made pages, or raises.
The guard must FAIL CLOSED: every read error is a refusal, never a pass.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("seed_allowlist_label", REPOSITORY / "scripts" / "seed_allowlist_label.py")
sal = importlib.util.module_from_spec(_spec)
sys.modules["seed_allowlist_label"] = sal
_spec.loader.exec_module(sal)

R = "/repos/yadgarhq/argocd"
ALLOWLIST = "scripts/gates/migration_seed_allowlist.json"
LABEL = sal.LABEL
MAX = "m-agahi"


def file(name, previous=None, status="modified"):
    row = {"filename": name, "status": status}
    if previous:
        row["previous_filename"] = previous
    return row


def event(kind, actor, label=LABEL):
    return {"event": kind, "actor": {"login": actor} if actor else None, "label": {"name": label}}


def page_of(rows, path):
    """The slice GitHub returns for `?per_page=N&page=M`: a fake that ignores the page number never ends a paging loop."""
    per, page = (int(re.search(rf"[?&]{key}=(\d+)", path).group(1)) for key in ("per_page", "page"))
    return rows[(page - 1) * per : page * per]


def fake(files, events):
    """A `get` that answers the two listing paths, honouring the page parameter; `None` for either means HTTP failure."""

    def get(path):
        if "/pulls/7/files" in path:
            if files is None:
                raise OSError("boom")
            return page_of(files, path)
        if "/issues/7/events" in path:
            if events is None:
                raise OSError("boom")
            return page_of(events, path)
        raise AssertionError(path)

    return get


def run(files, events):
    return sal.judge(fake(files, events), R, 7)


def test_pr_without_allowlist_passes_without_reading_events():
    ok, reason = run([file("README.md")], None)
    assert ok, reason


def test_allowlist_without_label_fails():
    ok, reason = run([file(ALLOWLIST)], [])
    assert not ok and LABEL in reason


def test_allowlist_with_label_from_max_passes():
    ok, reason = run([file(ALLOWLIST)], [event("labeled", MAX)])
    assert ok, reason


def test_label_from_someone_else_fails():
    ok, _ = run([file(ALLOWLIST)], [event("labeled", "yadgarhq-bot[bot]")])
    assert not ok


def test_label_by_unknown_actor_fails():
    ok, _ = run([file(ALLOWLIST)], [event("labeled", None)])
    assert not ok


def test_actor_comparison_ignores_case():
    ok, reason = run([file(ALLOWLIST)], [event("labeled", "M-Agahi")])
    assert ok, reason


def test_max_label_then_someone_relabels_fails():
    ok, _ = run([file(ALLOWLIST)], [event("labeled", MAX), event("unlabeled", MAX), event("labeled", "intruder")])
    assert not ok


def test_label_removed_fails():
    ok, _ = run([file(ALLOWLIST)], [event("labeled", MAX), event("unlabeled", "intruder")])
    assert not ok


def test_other_label_from_max_does_not_count():
    ok, _ = run([file(ALLOWLIST)], [event("labeled", MAX, label="bug")])
    assert not ok


def test_unrelated_events_are_ignored():
    ok, reason = run([file(ALLOWLIST)], [event("labeled", MAX), {"event": "commented"}, {"event": "assigned", "actor": {"login": "x"}}])
    assert ok, reason


def test_rename_away_from_allowlist_needs_label():
    ok, _ = run([file("elsewhere.json", previous=ALLOWLIST, status="renamed")], [])
    assert not ok


def test_rename_onto_allowlist_needs_label():
    ok, _ = run([file(ALLOWLIST, previous="x.json", status="renamed")], [])
    assert not ok


def test_file_list_read_failure_fails_closed():
    ok, reason = run(None, [event("labeled", MAX)])
    assert not ok and "cannot read" in reason


def test_event_read_failure_fails_closed():
    ok, reason = run([file(ALLOWLIST)], None)
    assert not ok and "cannot read" in reason


def test_truncated_file_list_fails_closed():
    ok, reason = run([file(f"f{i}") for i in range(3000)], [event("labeled", MAX)])
    assert not ok and "3000" in reason and "page cap" in reason


def test_endless_full_pages_fail_closed_with_the_cap_reason():
    """A source that returns a full page for every page number must end at the page cap, never loop on (a 45 GB host crash on 2026-12-31)."""
    calls = []

    def get(path):
        calls.append(path)
        assert len(calls) <= 1000, "the pager did not stop"  # a guard for this test itself
        return [file("a")] * sal.PAGE

    ok, reason = sal.judge(get, R, 7)
    assert not ok and "page cap" in reason
    assert len(calls) == sal.FILES_CAP // sal.PAGE


def test_endless_full_event_pages_fail_closed_with_the_cap_reason():
    calls = []

    def get(path):
        if "/files" in path:
            return [file(ALLOWLIST)]
        calls.append(path)
        assert len(calls) <= 1000, "the pager did not stop"
        return [{"event": "commented"}] * sal.PAGE

    ok, reason = sal.judge(get, R, 7)
    assert not ok and "page cap" in reason
    assert len(calls) == sal.EVENTS_CAP // sal.PAGE


def test_pages_are_followed():
    pages = {1: [file("a")] * 100, 2: [file(ALLOWLIST)]}
    seen = []

    def get(path):
        if "/files" in path:
            n = int(re.search(r"[?&]page=(\d+)", path).group(1))
            seen.append(n)
            return pages.get(n, [])
        return [event("labeled", MAX)]

    ok, reason = sal.judge(get, R, 7)
    assert ok, reason
    assert seen == [1, 2]


def test_main_without_token_fails(monkeypatch):
    for key in ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "PR_NUMBER"):
        monkeypatch.delenv(key, raising=False)
    assert sal.main() == 1


def test_main_with_bad_pr_number_fails(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "yadgarhq/argocd")
    monkeypatch.setenv("PR_NUMBER", "abc")
    assert sal.main() == 1


def test_workflow_triggers_on_label_events_and_gates_ci():
    import yaml

    doc = yaml.safe_load((REPOSITORY / ".github" / "workflows" / "ci.yaml").read_text())
    on = doc.get("on", doc.get(True))
    assert {"labeled", "unlabeled"} <= set(on["pull_request"]["types"])
    assert "seed-allowlist" in doc["jobs"]["ci"]["needs"]
    job = doc["jobs"]["seed-allowlist"]
    assert job["if"] == "github.event_name == 'pull_request'"
    assert job["permissions"] == {"contents": "read", "pull-requests": "read", "issues": "read"}
