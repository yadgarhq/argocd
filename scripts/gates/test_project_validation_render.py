"""The gateway renders no `YADGAR_PROJECT_VALIDATION_MODE` and `..._ORG_GRANTS=enforcing`.

Gateway 0.17.0 removed `projectValidation.mode` (yadgarhq/docs
`plans/projects-refactor-2026-12-22.md`, OQ2): name resolution is always
enforced, the binary no longer reads `YADGAR_PROJECT_VALIDATION_MODE`, and the
chart's `render-checks.yaml` fails the render when a values file sets `mode`.
Before 0.17.0 this file pinned `MODE=enforcing` (ADR-0967).

`orgGrants` stays, and the chart default is `counting`. K3
(`yadgar_render.sha256`) alone cannot hold it: `--write` blesses whatever
renders, so a dropped `orgGrants` renders cleanly and only counts the grant
refusals again. This pins what the value reaches: the env var the gateway binary
reads. The offline twin is `scripts/tests/test_project_validation_mode.py`.

A FILE OF ITS OWN, not a section of `test_yadgar_application.py`: that file is
`scripts/pin_bump.py`'s writer, and `test_pin_bump_gate_logs.py` holds it to
writing the table and nothing else. The real-render red cases below write a
copy of `applications/yadgar.yaml`, so they live here (ADR-0793: a gate is
proved by a constructed red case on its own rendering path).

Needs helm 3.18.4 and the registry, like every file in `scripts/gates/`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_no_two_owners import REPOSITORY, a_copy_of_the_tree, parent_render
from test_yadgar_application import env_of, env_value, mutated, set_env

PROJECT_VALIDATION_ENV = "YADGAR_PROJECT_VALIDATION_MODE"
ORG_GRANTS_ENV = "YADGAR_PROJECT_VALIDATION_ORG_GRANTS"
PROJECT_VALIDATION_LINE = "projectValidation: { orgGrants: enforcing }"
# memory-db's own line. Chart 0.62.12 refuses to render when memory-db is `enforcing` and the
# gateway is `counting` (yaadgaar #1145), so a case that sets the gateway to `counting` must pair it.
MEMORY_DB_VALIDATION_LINE = 'projectValidation: { mode: "enforcing", orgGrants: "enforcing" }'
MEMORY_DB_COUNTING_LINE = 'projectValidation: { mode: "enforcing", orgGrants: "counting" }'


def gateway_deployments(documents: list) -> list:
    return [d for d in documents if d["kind"] == "Deployment" and d["metadata"]["name"] == "gateway"]


def mode_env_failures(documents: list) -> dict[str, object]:
    """`{object: rendered value}` when the gateway Deployment still renders the removed mode env."""
    if not gateway_deployments(documents):
        return {"Deployment/gateway": "not rendered"}
    names = [e["name"] for d in gateway_deployments(documents) for e in env_of(d)]
    if PROJECT_VALIDATION_ENV not in names:
        return {}
    return {"Deployment/gateway": env_value(documents, "Deployment", "gateway", PROJECT_VALIDATION_ENV)}


def org_grants_failures(documents: list) -> dict[str, object]:
    """`{object: rendered value}` when the gateway Deployment does not render `orgGrants: enforcing`."""
    if not gateway_deployments(documents):
        return {"Deployment/gateway": "not rendered"}
    value = env_value(documents, "Deployment", "gateway", ORG_GRANTS_ENV)
    return {} if value == "enforcing" else {"Deployment/gateway": value}


def documents_of(tree: Path) -> list:
    return [d for d in parent_render(tree) if isinstance(d, dict) and d.get("kind")]


def rewritten(tmp_path: Path, replacement: str | None, *, memory_db_counting: bool = False) -> Path:
    """A copy of the tree whose `projectValidation` line is replaced, or dropped when `replacement` is None.

    `memory_db_counting` also sets memory-db's `orgGrants` to `counting`, so the pair is the
    one the chart accepts (the gateway and memory-db agree) and the gateway line alone is what differs.
    """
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
    text = "\n".join(lines) + "\n"
    if memory_db_counting:
        assert text.count(MEMORY_DB_VALIDATION_LINE) == 1
        text = text.replace(MEMORY_DB_VALIDATION_LINE, MEMORY_DB_COUNTING_LINE)
    application.write_text(text)
    return tree


@pytest.fixture(scope="module")
def rendered() -> list:
    return documents_of(REPOSITORY)


def test_the_gateway_renders_no_mode_env(rendered: list) -> None:
    assert mode_env_failures(rendered) == {}


def test_the_gateway_renders_org_grants_enforcing(rendered: list) -> None:
    assert org_grants_failures(rendered) == {}


def test_a_gateway_rendering_the_mode_env_names_it(rendered: list) -> None:
    def add(deployment: dict) -> None:
        env_of(deployment).append({"name": PROJECT_VALIDATION_ENV, "value": "enforcing"})

    assert mode_env_failures(mutated(rendered, "Deployment", "gateway", add)) == {"Deployment/gateway": "enforcing"}


def test_a_gateway_rendering_org_grants_counting_names_it(rendered: list) -> None:
    flipped = mutated(rendered, "Deployment", "gateway", set_env(ORG_GRANTS_ENV, "counting"))
    assert org_grants_failures(flipped) == {"Deployment/gateway": "counting"}


def test_a_missing_gateway_names_it(rendered: list) -> None:
    others = [d for d in rendered if not (d["kind"] == "Deployment" and d["metadata"]["name"] == "gateway")]
    assert mode_env_failures(others) == {"Deployment/gateway": "not rendered"}
    assert org_grants_failures(others) == {"Deployment/gateway": "not rendered"}


def test_a_mode_put_back_fails_the_real_render(tmp_path: Path) -> None:
    """The red case on a REAL render: the 0.17.0 chart refuses any `mode` and names the plan."""
    tree = rewritten(tmp_path, "projectValidation: { mode: enforcing, orgGrants: enforcing }")
    with pytest.raises(AssertionError, match=r"projectValidation\.mode` is set"):
        documents_of(tree)


def test_the_line_removed_renders_the_chart_default_counting(tmp_path: Path) -> None:
    """The red case on a REAL render: without the line, the chart default `counting` reaches the pod.

    memory-db is set to `counting` too: from chart 0.62.12 an `enforcing` memory-db over a `counting`
    gateway does not render at all (yaadgaar #1145), which would hide what this case asserts.
    """
    tree = rewritten(tmp_path, None, memory_db_counting=True)
    assert org_grants_failures(documents_of(tree)) == {"Deployment/gateway": "counting"}
