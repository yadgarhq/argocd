"""The gateway renders `YADGAR_PROJECT_VALIDATION_ORG_GRANTS=enforcing`.

`orgGrants` is the grant refusal's own knob, and the gateway chart's default is
`counting`. K3 (`yadgar_render.sha256`) alone cannot hold it: `--write` blesses
whatever renders, so a dropped `orgGrants` renders cleanly and only counts the
grant refusals again. This pins what the value reaches: the env var the gateway
binary reads. The offline twin is `scripts/tests/test_project_validation_mode.py`.

`projectValidation.mode` is gone from the values (yadgarhq/docs
`plans/projects-refactor-2026-12-22.md`, OQ2). This file pinned
`MODE=enforcing` before (ADR-0967). The pins that need gateway 0.17.0 (no
`YADGAR_PROJECT_VALIDATION_MODE` rendered, and a `mode` put back failing the
render) land with the pin move to parent chart 0.55.1 (PX8 A2), because the
0.16.x chart at the current pin still renders the chart default `counting`.

A FILE OF ITS OWN, not a section of `test_yadgar_application.py`: that file is
`scripts/pin_bump.py`'s writer, and `test_pin_bump_gate_logs.py` holds it to
writing the table and nothing else. The real-render red case below writes a
copy of `applications/yadgar.yaml`, so it lives here (ADR-0793: a gate is
proved by a constructed red case on its own rendering path).

Needs helm 3.18.4 and the registry, like every file in `scripts/gates/`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_no_two_owners import REPOSITORY, a_copy_of_the_tree, parent_render
from test_yadgar_application import env_value, mutated, set_env

ORG_GRANTS_ENV = "YADGAR_PROJECT_VALIDATION_ORG_GRANTS"
PROJECT_VALIDATION_LINE = "projectValidation: { orgGrants: enforcing }"


def gateway_deployments(documents: list) -> list:
    return [d for d in documents if d["kind"] == "Deployment" and d["metadata"]["name"] == "gateway"]


def org_grants_failures(documents: list) -> dict[str, object]:
    """`{object: rendered value}` when the gateway Deployment does not render `orgGrants: enforcing`."""
    if not gateway_deployments(documents):
        return {"Deployment/gateway": "not rendered"}
    value = env_value(documents, "Deployment", "gateway", ORG_GRANTS_ENV)
    return {} if value == "enforcing" else {"Deployment/gateway": value}


def documents_of(tree: Path) -> list:
    return [d for d in parent_render(tree) if isinstance(d, dict) and d.get("kind")]


def rewritten(tmp_path: Path, replacement: str | None) -> Path:
    """A copy of the tree whose `projectValidation` line is replaced, or dropped when `replacement` is None."""
    tree = a_copy_of_the_tree(tmp_path)
    application = tree / "applications" / "yadgar.yaml"
    text = application.read_text()
    assert text.count(PROJECT_VALIDATION_LINE) == 1
    lines = []
    for line in text.splitlines():
        if PROJECT_VALIDATION_LINE in line:
            if replacement is None:
                continue
            line = line.replace(PROJECT_VALIDATION_LINE, replacement)
        lines.append(line)
    application.write_text("\n".join(lines) + "\n")
    return tree


@pytest.fixture(scope="module")
def rendered() -> list:
    return documents_of(REPOSITORY)


def test_the_gateway_renders_org_grants_enforcing(rendered: list) -> None:
    assert org_grants_failures(rendered) == {}


def test_a_gateway_rendering_org_grants_counting_names_it(rendered: list) -> None:
    flipped = mutated(rendered, "Deployment", "gateway", set_env(ORG_GRANTS_ENV, "counting"))
    assert org_grants_failures(flipped) == {"Deployment/gateway": "counting"}


def test_a_missing_gateway_names_it(rendered: list) -> None:
    others = [d for d in rendered if not (d["kind"] == "Deployment" and d["metadata"]["name"] == "gateway")]
    assert org_grants_failures(others) == {"Deployment/gateway": "not rendered"}


def test_the_line_removed_renders_the_chart_default_counting(tmp_path: Path) -> None:
    """The red case on a REAL render: without the line, the chart default `counting` reaches the pod."""
    assert org_grants_failures(documents_of(rewritten(tmp_path, None))) == {"Deployment/gateway": "counting"}
