"""The gateway values set no `projectValidation.mode`, and `orgGrants` is `enforcing`.

Gateway 0.17.0 removed the mode knob (yadgarhq/docs
`plans/projects-refactor-2026-12-22.md`, OQ2): name resolution is always
enforced, and the gateway chart's `render-checks.yaml` FAILS the render when a
values file sets `mode` to anything. Before 0.17.0 this file pinned
`mode: enforcing` (ADR-0967); a revert of the pin must revert this file too.

`orgGrants` stays. The chart default is `counting`, so removing the key from
`applications/yadgar.yaml` silently turns the grant refusal off: the render
still succeeds, Argo still syncs, and every no_grant call is served again. K3
(`scripts/gates/yadgar_render.sha256`) does not hold this, because its
`--write` blesses whatever renders. This file pins both offline, so the
pre-commit hook reddens on them; `scripts/gates/test_project_validation_render.py`
pins what they render to.
"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

REPOSITORY = Path(__file__).resolve().parents[2]
APPLICATION = REPOSITORY / "applications" / "yadgar.yaml"
EXPECTED_ORG_GRANTS = "enforcing"


def validation_errors(document: dict) -> list[str]:
    """Why `document`'s gateway project validation is not the 0.17.0 shape; empty when it is."""
    values = document.get("spec", {}).get("source", {}).get("helm", {}).get("valuesObject", {})
    gateway = values.get("gateway")
    if not isinstance(gateway, dict):
        return ["valuesObject.gateway is absent"]
    validation = gateway.get("projectValidation")
    if not isinstance(validation, dict):
        return ["valuesObject.gateway.projectValidation is absent: the chart default orgGrants is counting"]
    errors = []
    if "mode" in validation:
        errors.append(
            f"valuesObject.gateway.projectValidation.mode is set ({validation['mode']!r}): "
            "gateway 0.17.0 removed it and refuses the render"
        )
    if validation.get("orgGrants") != EXPECTED_ORG_GRANTS:
        errors.append(
            f"valuesObject.gateway.projectValidation.orgGrants is {validation.get('orgGrants')!r}, "
            f"not {EXPECTED_ORG_GRANTS!r}"
        )
    return errors


def committed() -> dict:
    return yaml.safe_load(APPLICATION.read_text())


def validation_of(document: dict) -> dict:
    return document["spec"]["source"]["helm"]["valuesObject"]["gateway"]["projectValidation"]


def test_the_gateway_values_set_no_mode_and_enforce_org_grants() -> None:
    assert validation_errors(committed()) == []


def test_the_mode_key_is_absent() -> None:
    assert "mode" not in validation_of(committed())


def test_org_grants_is_enforcing() -> None:
    """Team access stage 12: the grant refusal answers. Rollback is `counting`; this pin goes with it."""
    assert validation_of(committed()).get("orgGrants") == "enforcing"


def test_a_mode_put_back_reddens_whatever_its_value() -> None:
    for value in ("enforcing", "counting"):
        document = copy.deepcopy(committed())
        validation_of(document)["mode"] = value
        assert validation_errors(document) == [
            f"valuesObject.gateway.projectValidation.mode is set ({value!r}): "
            "gateway 0.17.0 removed it and refuses the render"
        ]


def test_org_grants_back_on_counting_reddens() -> None:
    document = copy.deepcopy(committed())
    validation_of(document)["orgGrants"] = "counting"
    assert validation_errors(document) == [
        "valuesObject.gateway.projectValidation.orgGrants is 'counting', not 'enforcing'"
    ]


def test_a_removed_org_grants_reddens() -> None:
    document = copy.deepcopy(committed())
    del validation_of(document)["orgGrants"]
    assert validation_errors(document) == [
        "valuesObject.gateway.projectValidation.orgGrants is None, not 'enforcing'"
    ]


def test_a_removed_project_validation_block_reddens() -> None:
    document = copy.deepcopy(committed())
    del document["spec"]["source"]["helm"]["valuesObject"]["gateway"]["projectValidation"]
    assert validation_errors(document) == [
        "valuesObject.gateway.projectValidation is absent: the chart default orgGrants is counting"
    ]


def test_a_removed_gateway_block_reddens() -> None:
    document = copy.deepcopy(committed())
    del document["spec"]["source"]["helm"]["valuesObject"]["gateway"]
    assert validation_errors(document) == ["valuesObject.gateway is absent"]
