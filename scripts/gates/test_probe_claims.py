"""The probe's claims against the declared registry (ledger 1624).

`scripts/project_probe.py` reaches each refusal class through a fixed claim.
The class a claim reaches depends on what `seeder.registry` declares (gateway
`src/project/classify.rs`): a claim under a declared single-segment root lands
on that anchor and counts `PROJECT_UNREGISTERED_ORG`; at gateway 0.17.0 a claim
with no registered ancestor and no seeded root counts
`PROJECT_UNREGISTERED_PERSONAL` (nothing emits `PROJECT_UNRESOLVABLE` any more).
A registry change that moved either
claim into another class would turn the probe's arm into a measurement of
nothing, so these tests bind the claims to the declaration.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from test_no_two_owners import strict_load

REPOSITORY = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location("project_probe", REPOSITORY / "scripts" / "project_probe.py")
pp = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("project_probe", pp)
_spec.loader.exec_module(pp)


def registry() -> dict:
    doc = strict_load((REPOSITORY / "applications" / "yadgar.yaml").read_text())
    return doc["spec"]["source"]["helm"]["valuesObject"]["seeder"]["registry"]


def declared() -> set[str]:
    reg = registry()
    return {r["path"].lower() for r in reg["roots"]} | {p["path"].lower() for p in reg["projects"]}


def ancestors(claim: str) -> list[str]:
    parts = claim.lower().split("/")
    return ["/".join(parts[:i]) for i in range(len(parts), 0, -1)]


def nearest(claim: str) -> str | None:
    return next((a for a in ancestors(claim) if a in declared()), None)


def test_the_org_claims_nearest_declared_ancestor_is_a_single_segment_root() -> None:
    hit = nearest(pp.ORG_CLAIM)
    assert hit is not None and "/" not in hit, hit
    assert hit in {r["path"].lower() for r in registry()["roots"]}


def test_the_personal_claim_is_local_with_no_segment_and_undeclared() -> None:
    # PX8 (yadgarhq/docs `plans/projects-refactor-2026-12-22.md`): the probe
    # sends no `local/<seg>/` claim. `local` is the reserved root, never a
    # seeded one, so with no row the claim counts PERSONAL.
    assert pp.PERSONAL_CLAIM.split("/") == ["local", "probe-never-registered"]
    assert nearest(pp.PERSONAL_CLAIM) is None


def test_the_seeder_declares_nothing_under_the_reserved_local_root() -> None:
    # The personal arm counts PROJECT_UNREGISTERED_PERSONAL only while no
    # row holds `local/probe-never-registered`. The
    # declared registry is checked here; private rows made at run time cannot be
    # read by the probe, whose leg (c) goes red and names the cause instead.
    assert not [p for p in declared() if p == "local" or p.startswith("local/")]


def test_the_archived_claim_is_undeclared_and_under_a_root_the_probe_users_team_holds() -> None:
    # ADR-0966: the probe user is in `estate-runners`. The archived row must sit
    # under a root that team holds a grant on, or under `orgGrants: enforcing`
    # the grant check (which precedes the archived check) counts NOT_MEMBER.
    assert pp.ARCHIVED_CLAIM.lower() not in declared()
    root = pp.ARCHIVED_CLAIM.lower().split("/")[0]
    grants = {r["path"].lower(): {g["team"] for g in r.get("grants") or []} for r in registry()["roots"]}
    assert "estate-runners" in grants.get(root, set()), (root, grants)


def test_the_no_grant_claim_is_a_declared_row_outside_the_probe_users_grants() -> None:
    # The probe user is in `estate-runners`, which grants `estate` only (ADR-0966 B),
    # so a declared `yadgarhq/...` row is one it holds no grant on.
    assert pp.NO_GRANT_CLAIM.lower() in declared()
    assert pp.NO_GRANT_CLAIM.split("/")[0] == "yadgarhq"
    assert not any(pp.NO_GRANT_CLAIM.lower().startswith(f"{p['path'].lower()}/") for p in registry().get("projects", [])
                   if p.get("grants"))
