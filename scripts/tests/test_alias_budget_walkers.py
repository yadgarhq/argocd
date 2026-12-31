"""The remaining YAML walkers refuse an alias fan-out or runaway nesting by name (yaadgaar 1458, after #598).

The same three shapes as `test_alias_budget_gates.py`: `self` (`loop: &x [*x]`), `fan` (an alias doubled forty
times) and `depth`. A refusal names the field and the class, never quotes a value, and every test runs under a
SIGALRM deadline so a walk that never ends fails the test instead of hanging the run.

WHICH WALKERS PR-HEAD (OR OTHER UNTRUSTED) INPUT REACHES, traced at argocd 243285b:

  reachable, budgeted here:
  - `pin_bump.field_paths`, `pin_bump.tuple_paths`: both walk helm output (`yaml.safe_load_all` of a render that
    carries a PR head's `valuesObject`); a template that prints a values string as raw YAML can bring anchors in.
  - `pin_bump.render_selector_keys`: walks the same renders plus every directory source `estate_selectors` reads
    from the PR's tree, and `projects/root.yaml`, which `pin_evidence.unknown_applications` leaves out of its budget.
  - the `pin_bump` load sites that read the PR's tree or a render: `parsed_revision` (read by `pin_evidence.move_of`
    before any other guard), `operator_inputs`, `directory_documents`, `estate_selectors` (root and `in_hand`),
    `render_operator` and `render_chart_source`.
  - `runner_image_pinned.scalars`: the pre-commit hook and CI's `signature` job compose every PR-head file under
    `applications/`, and a composed alias is the same node, so the walk loops or fans out.

  not reachable, left alone:
  - `pin_bump.default_tags`, `platform_facts` and `modules_of`: they read `values.yaml` and `Chart.yaml` of a chart
    published under `yadgarhq` at a tag; a PR head chooses the tag, never the bytes.
  - `pin_dryrun.render_paths` and `differences`: `dry_run` returns its problems before any render unless the head
    `applications/yadgar.yaml` is main's byte for byte but the one `targetRevision` line, so the values rendered are
    main's; the other side is `kubectl` JSON of the cluster. `yaml_ambiguities` already budgets the PR-head texts.
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import signal
import sys
from pathlib import Path

import pytest
import yaml

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from test_pin_estate_selectors import HELMS, Charts, estate_tree  # noqa: E402
from test_pin_platform import REPOSITORY, pb  # noqa: E402

import test_pin_evidence as tpe  # noqa: E402

_spec = importlib.util.spec_from_file_location("runner_image_pinned", REPOSITORY / "scripts" / "runner_image_pinned.py")
rip = importlib.util.module_from_spec(_spec)
sys.modules["runner_image_pinned"] = rip
_spec.loader.exec_module(rip)

pe = tpe.pe
SECRET = "SENTINEL-must-not-be-quoted"
DEADLINE_SECONDS = 10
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


def tree(shape: str) -> dict:
    """A parsed mapping of the shape. `depth` is 300 levels: PyYAML loads it, a walk under 64 levels refuses it."""
    if shape == "self":
        return yaml.safe_load(f"secret: {SECRET}\nloop: &x [*x]\n")
    if shape == "fan":
        lines = [f"secret: {SECRET}", "a0: &a0 [x, y]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
        return yaml.safe_load("\n".join(lines) + "\n")
    node: list = []
    for _ in range(300):
        node = [node]
    return {"secret": SECRET, "v": node}


def shape_text(shape: str, kind: str = "ConfigMap") -> str:
    """The same shape as YAML text. `depth` is 5000 levels, which fail inside PyYAML before any walk starts."""
    if shape == "self":
        body = ["loop: &x [*x]"]
    elif shape == "fan":
        body = ["a0: &a0 [x, y]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
    else:
        body = ["v: " + "[" * 5000 + "]" * 5000]
    return f"apiVersion: v1\nkind: {kind}\nmetadata:\n  name: bomb\nsecret: {SECRET}\n" + "\n".join(body) + "\n"


def assert_named(error: BaseException, shape: str) -> None:
    assert NAMED[shape] in str(error), str(error)
    assert SECRET not in str(error), str(error)


# ── pin_bump: the walkers ───────────────────────────────────────────────────


@pytest.mark.parametrize("shape", SHAPES)
def test_field_paths_refuses(shape: str) -> None:
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.field_paths(tree(shape), tree(shape))
    assert_named(refused.value, shape)


@pytest.mark.parametrize("shape", SHAPES)
def test_tuple_paths_refuses(shape: str) -> None:
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.tuple_paths(tree(shape), tree(shape))
    assert_named(refused.value, shape)


@pytest.mark.parametrize("shape", SHAPES)
def test_render_selector_keys_refuses(shape: str) -> None:
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.render_selector_keys([{"kind": "Deployment", "spec": tree(shape)}])
    assert_named(refused.value, shape)


def test_a_refusal_is_a_refused_so_every_handler_of_refused_fails_the_job() -> None:
    assert issubclass(pb.ShapeRefusal, pb.Refused)
    assert not issubclass(pb.ShapeRefusal, pb.HelmInfrastructure)


def test_the_walks_are_unchanged_inside_the_budget() -> None:
    old = {"a": [{"image": "x:1"}, 2], "b": {"c": 1}}
    new = copy.deepcopy(old)
    new["a"][0]["image"] = "x:2"
    assert pb.field_paths(old, new) == ["a[0].image"]
    assert pb.tuple_paths(old, new) == [("a", 0, "image")]
    selector = {"kind": "Service", "spec": {"selector": {"app": "x"}, "matchLabels": {"k": "v"}}}
    assert pb.render_selector_keys([selector]) == {"app", "k"}


def test_a_real_render_is_inside_the_budget() -> None:
    """The largest rendered object measured 2026-12-31 (a parent Deployment) is 514 nodes; budget is 10 000."""
    deployment = {"kind": "Deployment", "spec": {"template": {"spec": {"containers": [{"name": str(i), "env": [{"name": "A"}] * 50} for i in range(20)]}}}}
    assert pb.field_paths(deployment, copy.deepcopy(deployment)) == []
    assert pb.tuple_paths(deployment, copy.deepcopy(deployment)) == []


# ── pin_bump: the load sites ────────────────────────────────────────────────

OPERATOR = REPOSITORY / pb.OPERATOR_APPLICATIONS[0]


def test_parsed_revision_names_runaway_nesting() -> None:
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.parsed_revision(shape_text("depth", "Application"))
    assert_named(refused.value, "depth")


def test_operator_inputs_names_runaway_nesting() -> None:
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.operator_inputs(shape_text("depth", "Application"))
    assert_named(refused.value, "depth")


@pytest.fixture
def no_helm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pb, "helm_on_path", lambda binary: contextlib.nullcontext())


def test_render_operator_names_runaway_nesting_in_a_render(no_helm, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pb, "helm_template", lambda arguments: shape_text("depth"))
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.render_operator(OPERATOR.read_text(), "1.0.0", "")
    assert_named(refused.value, "depth")


def test_render_chart_source_names_runaway_nesting_in_a_render(no_helm, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pb, "helm_template", lambda arguments: shape_text("depth"))
    source = {"repoURL": "ghcr.io/x", "chart": "c", "targetRevision": "1.0.0"}
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.render_chart_source("n", "ns", source, [], "")
    assert_named(refused.value, "depth")


@pytest.fixture
def estate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(pb, "render_chart_source", Charts())
    return estate_tree(tmp_path)


def reasons_of(repo: Path, **kwargs) -> list[str]:
    return pb.estate_selectors(repo, HELMS, **kwargs)[2]


def test_the_estate_reads_clean_before_a_bomb_is_planted(estate: Path) -> None:
    assert reasons_of(estate, in_hand=(pb.APPLICATION, *pb.OPERATOR_APPLICATIONS)) == []


@pytest.mark.parametrize("shape", SHAPES)
def test_a_bomb_in_a_directory_source_is_a_named_reason_never_a_pass(shape: str, estate: Path) -> None:
    (estate / "manifests" / "tls" / "zz-bomb.yaml").write_text(shape_text(shape))
    reasons = reasons_of(estate, in_hand=(pb.APPLICATION, *pb.OPERATOR_APPLICATIONS))
    named = [r for r in reasons if "tls" in r and NAMED[shape] in r]
    assert named, reasons
    assert SECRET not in " ".join(reasons)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_bomb_in_a_file_root_selects_is_a_named_reason_never_a_pass(shape: str, estate: Path) -> None:
    (estate / "applications" / "zz-bomb.yaml").write_text(shape_text(shape))
    reasons = reasons_of(estate, in_hand=(pb.APPLICATION, *pb.OPERATOR_APPLICATIONS))
    assert any("root" in r and NAMED[shape] in r for r in reasons), reasons
    assert SECRET not in " ".join(reasons)


def test_runaway_nesting_in_root_is_a_named_reason_never_a_pass(estate: Path) -> None:
    """`projects/root.yaml` is outside `pin_evidence.unknown_applications`' budget (APPLICATION_HOMES). Only its load
    can fail: nothing walks root's own document, so a self-alias or a fan-out there costs nothing."""
    root = estate / pb.ROOT_APPLICATION
    root.write_text(root.read_text() + "\n" + "\n".join(shape_text("depth").splitlines()[4:]) + "\n")
    reasons = reasons_of(estate, in_hand=(pb.APPLICATION, *pb.OPERATOR_APPLICATIONS))
    assert any("root" in r and "RecursionError" in r for r in reasons), reasons
    assert SECRET not in " ".join(reasons)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_bomb_in_an_in_hand_file_refuses(shape: str, estate: Path) -> None:
    (estate / "elsewhere.yaml").write_text(shape_text(shape, "Application"))
    with pytest.raises(pb.ShapeRefusal) as refused:
        pb.estate_selectors(estate, HELMS, in_hand=("elsewhere.yaml",))
    assert_named(refused.value, shape)


# ── the one handler that turns a pb.Refused into a warning ──────────────────


def test_a_shape_refusal_in_the_regeneration_fails_a_human_pin_too() -> None:
    """`judge` reads a `pb.Refused` from `regenerated_of` as a WARNING on a human head. A shape refusal must not."""

    def bomb(target, *seed):
        raise tpe.pb.ShapeRefusal("the Application nests without end (RecursionError): refused")

    with pytest.raises(tpe.pb.ShapeRefusal):
        pe.judge(
            pe.pr_of(tpe.event("event-human.json")), tpe.BASE, tpe.moved(), evidence_of=lambda *a: copy.deepcopy(tpe.ACCEPT),
            statuses_of=lambda sha: [], helms=tpe.HELMS, changed=list(tpe.pb.MECHANICAL_FILES), regenerated_of=bomb,
        )


def test_a_plain_refusal_in_the_regeneration_stays_a_warning_on_a_human_pin() -> None:
    def broken(target, *seed):
        raise tpe.pb.Refused("scripts/gates/test_yadgar_application.py --write exited 1")

    outcome = pe.judge(
        pe.pr_of(tpe.event("event-human.json")), tpe.BASE, tpe.moved(), evidence_of=lambda *a: copy.deepcopy(tpe.ACCEPT),
        statuses_of=lambda sha: [], helms=tpe.HELMS, changed=list(tpe.pb.MECHANICAL_FILES), regenerated_of=broken,
    )
    assert outcome.passed and any("--write exited 1" in w for w in outcome.warnings)


# ── runner_image_pinned.scalars, the hook and the `signature` job ───────────


def composed(text: str):
    return next(yaml.compose_all(text))


@pytest.mark.parametrize("shape", ["self", "fan"])
def test_scalars_refuses(shape: str) -> None:
    with pytest.raises(rip.ShapeRefusal) as refused:
        list(rip.scalars(composed(shape_text(shape))))
    assert_named(refused.value, shape)


def test_scalars_refuses_depth() -> None:
    node: yaml.Node = yaml.compose("x")
    for _ in range(300):
        node = yaml.SequenceNode("tag:yaml.org,2002:seq", [node])
    with pytest.raises(rip.ShapeRefusal) as refused:
        list(rip.scalars(node))
    assert_named(refused.value, "depth")


def test_scalars_refuses_a_bomb_inside_a_values_block_scalar() -> None:
    """The `values` block scalar is composed again inside the walk; its nodes count against the same budget."""
    inner = "\n".join(f"  {line}" for line in shape_text("fan").splitlines())
    document = composed(f"spec:\n  values: |\n{inner}\n")
    with pytest.raises(rip.ShapeRefusal) as refused:
        list(rip.scalars(document))
    assert_named(refused.value, "fan")


@pytest.mark.parametrize("shape", SHAPES)
def test_the_hook_fails_by_name_on_a_bomb(shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    infra = tmp_path / "applications"
    infra.mkdir()
    (infra / "bomb.yaml").write_text(shape_text(shape))
    monkeypatch.setattr(rip, "INFRA", infra)
    monkeypatch.setattr(sys, "argv", ["runner_image_pinned.py"])
    assert rip.main() == 1
    out = capsys.readouterr().out
    assert "::error::" in out and NAMED[shape] in out, out
    assert SECRET not in out


def test_scalars_is_unchanged_inside_the_budget() -> None:
    for path in sorted((REPOSITORY / "applications").glob("*.yaml")):
        for document in yaml.compose_all(path.read_text()):
            assert list(rip.scalars(document)), path
