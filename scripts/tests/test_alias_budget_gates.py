"""`pin_evidence` and `pin_dryrun` refuse a YAML alias fan-out or runaway nesting by name (yaadgaar 598).

The same three shapes as `test_settled_gate_alias_budget.py`: `self` (`loop: &x [*x]`), `fan` (an alias doubled
forty times) and `depth` (5000 levels, which fail inside PyYAML before any walk starts). A refusal names the field
and the class, never quotes a value, and every test runs under a SIGALRM deadline so a walk that never ends fails
the test instead of hanging the run.

`pin_evidence.application_document` already refused the `self` shape before this change (PyYAML's own "unconstructable
recursive node" through `StrictLoader`): that case is asserted as a refusal and no new code was built for it.
"""

from __future__ import annotations

import importlib.util
import signal
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
SECRET = "SENTINEL-must-not-be-quoted"
DEADLINE_SECONDS = 10

for _name in ("pin_bump", "pin_evidence"):
    _spec = importlib.util.spec_from_file_location(_name, REPOSITORY / "scripts" / f"{_name}.py")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_name] = _module
    _spec.loader.exec_module(_module)
pb = sys.modules["pin_bump"]
pe = sys.modules["pin_evidence"]
sys.path.insert(0, str(REPOSITORY / "scripts"))
import pin_dryrun  # noqa: E402

SHAPES = ["self", "fan", "depth"]
NAMED = {"self": "RecursionError", "fan": "nodes", "depth": "RecursionError"}


@pytest.fixture(autouse=True)
def deadline():
    def expired(*_):
        raise AssertionError(f"no answer after {DEADLINE_SECONDS} s: the walk does not end")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(DEADLINE_SECONDS)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


def application_text(shape: str) -> str:
    if shape == "self":
        lines = [f"secret: {SECRET}", "loop: &x [*x]"]
    elif shape == "fan":
        lines = [f"secret: {SECRET}", "a0: &a0 [x, y]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
    else:
        lines = [f"secret: {SECRET}", "v: " + "[" * 5000 + "]" * 5000]
    return (
        "apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: yadgar\n"
        "spec:\n  source:\n    chart: yadgar\n    helm:\n      valuesObject:\n" + "\n".join(" " * 8 + line for line in lines) + "\n"
    )


def assert_named(message: str, shape: str) -> None:
    assert NAMED[shape] in message, message
    assert SECRET not in message, message


@pytest.mark.parametrize("shape", SHAPES)
def test_application_document_refuses(shape: str) -> None:
    with pytest.raises(pe.Refused) as refused:
        pe.application_document(application_text(shape), "head")
    if shape != "self":  # self was already refused by PyYAML itself; see the module docstring
        assert_named(str(refused.value), shape)
    assert SECRET not in str(refused.value)


@pytest.mark.parametrize("shape", SHAPES)
def test_ambiguous_scalars_refuses(shape: str) -> None:
    with pytest.raises(pe.Refused) as refused:
        pe.ambiguous_scalars(application_text(shape))
    assert_named(str(refused.value), shape)


@pytest.mark.parametrize("shape", SHAPES)
def test_documents_of_refuses(shape: str, tmp_path: Path) -> None:
    path = tmp_path / "x.yaml"
    path.write_text(application_text(shape))
    with pytest.raises(pe.Refused) as refused:
        pe.documents_of(path)
    assert_named(str(refused.value), shape)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("home", ["applications/yadgar.yaml", "elsewhere/values.yaml"])
def test_unknown_applications_reports_it_as_a_problem_so_the_job_refuses(shape: str, home: str, tmp_path: Path) -> None:
    target = tmp_path / home
    target.parent.mkdir(parents=True)
    target.write_text(application_text(shape))
    problems = pe.unknown_applications(tmp_path)
    named = [p for p in problems if p.startswith(home)]
    assert named, problems
    assert_named(named[0], shape)


@pytest.mark.parametrize("shape", SHAPES)
def test_yaml_ambiguities_names_the_refusal_and_never_raises(shape: str) -> None:
    problems = pin_dryrun.yaml_ambiguities(application_text(shape))
    assert any(NAMED[shape] in p for p in problems), problems
    assert SECRET not in " ".join(problems)


def test_argocds_own_applications_are_inside_the_budget() -> None:
    for path in sorted((REPOSITORY / "applications").glob("*.yaml")):
        assert pe.documents_of(path), path
    text = (REPOSITORY / "applications" / "yadgar.yaml").read_text()
    pe.application_document(text, "head")
    pe.ambiguous_scalars(text)
    assert pin_dryrun.yaml_ambiguities(text) == []
