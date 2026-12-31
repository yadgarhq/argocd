"""A YAML alias or runaway nesting in the Application is a named refusal, never a traceback, a hang or a pass.

yaadgaar 598 (the class of estate#82 and estate#148). Three shapes reach `settled_gate` and `settled_dispatch`:

  self   `loop: &x [*x]` loads as a node that contains itself; a tree walk recurses without end.
  fan    `a1: [*a0, *a0]` doubled level after level is a few hundred bytes that a walk visits 2**N times.
  depth  5000 levels of plain nesting; PyYAML itself raises RecursionError while it loads.

Each shape must give a refusal that names the field and the class, never quotes a value, and ends in a failing
exit. Each test carries a SIGALRM deadline, so a walk that never ends fails the test instead of hanging the run.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
SECRET = "SENTINEL-must-not-be-quoted"
DEADLINE_SECONDS = 10


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sg = _load("settled_gate")
sd = _load("settled_dispatch")

APPLICATION = "applications/yadgar.yaml"
TABLE = "scripts/gates/yadgar_render.sha256"
CHART_PIN = "scripts/chart_pin.json"


@pytest.fixture(autouse=True)
def deadline():
    """Fail, never hang: a walk that does not end raises here after DEADLINE_SECONDS."""

    def expired(*_):
        raise AssertionError(f"no answer after {DEADLINE_SECONDS} s: the walk does not end")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(DEADLINE_SECONDS)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


def values_block(shape: str) -> str:
    """The body of `valuesObject`, indented for `spec.source.helm`, in one of the three shapes."""
    if shape == "self":
        lines = [f"secret: {SECRET}", "loop: &x [*x]"]
    elif shape == "fan":
        lines = [f"secret: {SECRET}", "a0: &a0 [x, y]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
    else:
        lines = [f"secret: {SECRET}", "v: " + "[" * 5000 + "]" * 5000]
    return "\n".join(" " * 8 + line for line in lines) + "\n"


def application_text(shape: str) -> str:
    return (
        "apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: yadgar\n"
        "spec:\n  source:\n    repoURL: ghcr.io/yadgarhq/charts\n    chart: yadgar\n    targetRevision: 0.3.38\n"
        "    helm:\n      valuesObject:\n" + values_block(shape)
    )


SHAPES = ["self", "fan", "depth"]
NAMED = {"self": "RecursionError", "fan": "nodes", "depth": "RecursionError"}


def assert_named(message: str, shape: str) -> None:
    assert NAMED[shape] in message, message
    assert "spec.source" in message or APPLICATION in message, message
    assert SECRET not in message, message


@pytest.mark.parametrize("shape", SHAPES)
def test_render_key_refuses_by_name(shape: str) -> None:
    with pytest.raises(sg.ShapeRefusal) as refused:
        sg.render_key(b"table", application_text(shape).encode())
    assert_named(str(refused.value), shape)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_refusal_is_a_key_refusal_so_every_existing_handler_still_catches_it(shape: str) -> None:
    assert issubclass(sg.ShapeRefusal, sg.KeyRefusal)


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        command = ["git", "-C", str(self.path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args]
        return subprocess.run(command, capture_output=True, text=True, check=True, env=env).stdout.strip()

    def commit(self, text: str) -> str:
        files = {APPLICATION: text, TABLE: "targetRevision  0.3.38\n", CHART_PIN: json.dumps({"chart_tag": "v0.3.38"})}
        for name, content in files.items():
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            (self.path / name).write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")


def never_render(_application_bytes: bytes) -> list:
    raise AssertionError("the render was reached; a refused input must stop before any helm call")


@pytest.mark.parametrize("shape", SHAPES)
def test_derive_is_a_named_red_and_the_cli_exits_1(shape: str, tmp_path: Path, capsys) -> None:
    sha = Repo(tmp_path / "argocd").commit(application_text(shape))
    out = tmp_path / "derived.json"
    code = sg.main(["derive", "--repo", str(tmp_path / "argocd"), "--sha", sha, "--out", str(out)], render=never_render)
    assert code == 1
    written = json.loads(out.read_text())
    assert written["outcome"] == "red"
    assert written["key"] is None
    assert_named(" ".join(written["problems"]), shape)
    assert SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("shape", SHAPES)
def test_the_dispatch_job_fails_and_names_the_refusal(shape: str, tmp_path: Path, capsys) -> None:
    sha = Repo(tmp_path / "argocd").commit(application_text(shape))
    out = tmp_path / "out.json"
    code = sd.main(["nudge", "--repo", str(tmp_path / "argocd"), "--sha", sha, "--out", str(out)])
    assert code == 1
    assert not out.exists()
    captured = capsys.readouterr()
    assert_named(captured.err, shape)
    assert SECRET not in captured.out


@pytest.mark.parametrize("shape", SHAPES)
def test_a_string_valuesObject_in_the_cluster_status_is_a_named_clause_b_problem(shape: str) -> None:
    if shape == "depth":
        text = "v: " + "[" * 5000 + "]" * 5000
    elif shape == "self":
        text = f"secret: {SECRET}\nloop: &x [*x]"
    else:
        text = "\n".join([f"secret: {SECRET}", "a0: &a0 [x, y]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)])
    app = {
        "spec": {"source": {"targetRevision": "1"}},
        "status": {"sync": {"revision": "1", "comparedTo": {"source": {"targetRevision": "1", "helm": {"valuesObject": text}}}}},
    }
    problems = sg.clause_b({"pin": "1", "values": {}, "deployments": {}}, {}, app, [], "0" * 40, lambda a, b: True)
    named = [p for p in problems if "valuesObject" in p]
    assert named, problems
    assert NAMED[shape] in named[0], named
    assert SECRET not in " ".join(problems)


def test_main_turns_a_stray_recursion_error_into_a_failing_exit(tmp_path: Path, capsys) -> None:
    def boom(*_a, **_k):
        raise RecursionError

    assert sg.main(["derive", "--repo", str(tmp_path), "--sha", "0" * 40, "--out", str(tmp_path / "o.json")], runner=boom) == 1
    assert "RecursionError" in capsys.readouterr().err


def test_argocds_own_application_is_inside_the_budget() -> None:
    root = SCRIPTS.parent
    text = (root / APPLICATION).read_bytes()
    assert sg.render_key(b"t", text) is not None
