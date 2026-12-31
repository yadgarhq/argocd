"""The `estate-runner-github` preflight (stage 1 of `plans/bootstrap-automation.md`, yaadgaar 287).

Without it a missing `estate-runner-github` Secret is depth 4: `estate-front` reads Synced and
Healthy, and the only evidence is a log line in `arc-systems`. The Job in
`manifests/estate-front/runner-preflight.yaml` fails at depth 1 instead, with the Secret's name.

WHAT THESE TESTS HOLD, each refused by a named mutation:

  1. The Job exists, in `estate-front`, a wave ahead of every other object in that directory, with
     `Replace=true,Force=true`, `backoffLimit: 4` and `activeDeadlineSeconds: 300` (the shape of
     `manifests/tls/ca-preflight.yaml`).
  2. It reads the Secret through a volume, never through the API. `estate-front-egress` selects
     every pod in the namespace and refuses the API server (10.89.4.4:6443 is in the excepted node
     range, on a port the policy does not allow), so an API GET would time out on every sync.
     `optional: true` makes an absent Secret an empty directory, which the script names, instead
     of a pod stuck in ContainerCreating. No ServiceAccount token is mounted.
  3. It reads METADATA ONLY. `defaultMode: 0400` with a non-root user leaves the values unreadable
     by the process itself; the script tests existence and size (a private key under 1000 bytes is
     refused, which is what a garbled load looks like), never content. The script is run
     here against fixture directories holding a sentinel value, and the sentinel must never reach
     stdout or stderr.
  4. The keys it requires are the keys the one writer writes: the `estate-runner-github` pipeline
     in this repository's `Makefile` (`make secrets`, ADR-0480: one writer, the check beside it).
  5. `estate-front` keeps its `retry` block, without which a Failed Job outlives its cause (ledger 75).

Run: python3 -m pytest scripts/tests/test_estate_runner_preflight.py -q
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from test_operator_applications import EXPECTED_RETRY

REPOSITORY = Path(__file__).resolve().parents[2]
MANIFESTS = REPOSITORY / "manifests" / "estate-front"
PREFLIGHT = MANIFESTS / "runner-preflight.yaml"
APPLICATION = REPOSITORY / "applications" / "estate-front.yaml"
MAKEFILE = REPOSITORY / "Makefile"

SECRET = "estate-runner-github"
NAMESPACE = "estate-front"
JOB = "estate-runner-preflight"
SENTINEL = "SENTINEL-VALUE-MUST-NOT-PRINT-7f3a"

WAVE = "argocd.argoproj.io/sync-wave"


def documents(path: Path) -> list[dict]:
    return [document for document in yaml.safe_load_all(path.read_text()) if document]


def the_job(docs: list[dict]) -> dict:
    jobs = [d for d in docs if d.get("kind") == "Job" and d["metadata"].get("name") == JOB]
    assert len(jobs) == 1, f"expected one Job `{JOB}` in {PREFLIGHT.name}, found {len(jobs)}"
    return jobs[0]


def wave(document: dict) -> int:
    return int(((document.get("metadata") or {}).get("annotations") or {}).get(WAVE, "0"))


def pod_spec(job: dict) -> dict:
    return job["spec"]["template"]["spec"]


def secret_volume(job: dict) -> tuple[dict, dict]:
    """The one volume sourced from the Secret, and the one mount of it."""
    spec = pod_spec(job)
    volumes = [v for v in spec.get("volumes") or [] if (v.get("secret") or {}).get("secretName") == SECRET]
    assert len(volumes) == 1, f"expected one volume of Secret `{SECRET}`, found {len(volumes)}"
    containers = spec["containers"]
    assert len(containers) == 1, "expected one container"
    mounts = [m for m in containers[0].get("volumeMounts") or [] if m["name"] == volumes[0]["name"]]
    assert len(mounts) == 1, "expected the Secret volume mounted exactly once"
    return volumes[0], mounts[0]


def script(job: dict) -> str:
    container = pod_spec(job)["containers"][0]
    assert container["command"] == ["sh", "-c"], "the script is passed to `sh -c`"
    assert len(container["args"]) == 1
    return container["args"][0]


def makefile_keys(text: str) -> list[str]:
    """The data keys the Makefile's `estate-runner-github` pipeline writes, in order."""
    joined = re.sub(r"\\\n", " ", text)
    lines = [line for line in joined.splitlines() if f"create secret generic {SECRET}" in line]
    assert len(lines) == 1, f"expected one `create secret generic {SECRET}` pipeline, found {len(lines)}"
    return re.findall(r"--from-(?:literal|file)=([A-Za-z0-9_.-]+)=", lines[0])


def required_keys(body: str) -> list[str]:
    match = re.search(r"^\s*keys=\"([^\"]*)\"\s*$", body, re.MULTILINE)
    assert match, 'the script names its keys on one line: keys="..."'
    return match.group(1).split()


def run(body: str, mount: str, directory: Path) -> subprocess.CompletedProcess:
    assert body.count(f'dir="{mount}"') == 1, "the script reads the directory the volume is mounted at"
    local = body.replace(f'dir="{mount}"', f'dir="{directory}"')
    return subprocess.run(["sh", "-c", local], capture_output=True, text=True, timeout=30, check=False)


def mount_as_kubelet(directory: Path, key: str, value: str) -> None:
    """Lay a key out the way the kubelet does: `<key>` is a SYMLINK to `..data/<key>`.

    A plain file here hid the bug where `stat -c %s` (no `-L`) reported the symlink's own length
    (`..data/<key>` = 11 to 29 bytes) instead of the value's.
    """
    data = directory / "..data"
    data.mkdir(exist_ok=True)
    (data / key).write_text(value)
    (directory / key).symlink_to(f"..data/{key}")


def fill(directory: Path, keys: list[str], empty: tuple[str, ...] = ()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for key in keys:
        # The private key is padded past the 1000-byte floor; the sentinel still marks every value.
        value = SENTINEL * 40 if key == "github_app_private_key" else SENTINEL
        mount_as_kubelet(directory, key, "" if key in empty else value)
    return directory


# ---- 1. shape ----------------------------------------------------------------------------------


def test_the_job_is_in_estate_front_with_the_ca_preflight_shape() -> None:
    job = the_job(documents(PREFLIGHT))
    assert job["apiVersion"] == "batch/v1"
    assert job["metadata"]["namespace"] == NAMESPACE
    options = job["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]
    assert {o.strip() for o in options.split(",")} >= {"Replace=true", "Force=true"}
    assert job["spec"]["backoffLimit"] == 4
    assert job["spec"]["activeDeadlineSeconds"] == 300
    assert pod_spec(job)["restartPolicy"] == "Never"


def test_the_job_runs_a_wave_ahead_of_everything_else_in_the_directory() -> None:
    job = the_job(documents(PREFLIGHT))
    others = [
        d for path in sorted(MANIFESTS.glob("*.yaml")) for d in documents(path) if d is not job and d.get("kind") != "Job"
    ]
    assert others, "the directory holds other objects"
    assert wave(job) < min(wave(d) for d in others)


# ---- 2. a volume, not the API ------------------------------------------------------------------


def test_it_reads_the_secret_through_an_optional_volume_and_holds_no_api_identity() -> None:
    job = the_job(documents(PREFLIGHT))
    volume, mount = secret_volume(job)
    assert volume["secret"].get("optional") is True, "an absent Secret must reach the script, not stall the pod"
    assert mount.get("readOnly") is True
    assert pod_spec(job).get("automountServiceAccountToken") is False
    docs = documents(PREFLIGHT)
    assert not [d for d in docs if d.get("kind") in {"Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding"}]


# ---- 3. metadata only --------------------------------------------------------------------------


def test_the_values_are_unreadable_by_the_process() -> None:
    job = the_job(documents(PREFLIGHT))
    volume, _ = secret_volume(job)
    assert volume["secret"].get("defaultMode") == 0o400
    context = pod_spec(job)["securityContext"]
    assert context["runAsNonRoot"] is True and context["runAsUser"] != 0
    assert "fsGroup" not in context, "an fsGroup would hand the files to the process's group"


def test_a_present_secret_passes_and_says_only_what_it_checked(tmp_path: Path) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    result = run(body, mount["mountPath"], fill(tmp_path / "s", required_keys(body)))
    assert result.returncode == 0, result.stderr
    assert f"{SECRET}: present in {NAMESPACE}" in result.stdout
    assert "not checked" in result.stdout.lower()
    assert SENTINEL not in result.stdout + result.stderr


def test_an_absent_secret_is_refused_by_name(tmp_path: Path) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    empty = tmp_path / "none"
    empty.mkdir()
    # The kubelet's atomic writer leaves `..data` behind; it is not a key.
    (empty / "..data").mkdir()
    result = run(body, mount["mountPath"], empty)
    assert result.returncode != 0
    assert f'Secret "{SECRET}" is missing from namespace "{NAMESPACE}"' in result.stderr
    assert "make secrets" in result.stderr


@pytest.mark.parametrize("dropped", ["github_app_id", "github_app_installation_id", "github_app_private_key"])
def test_a_missing_key_is_refused_by_name(tmp_path: Path, dropped: str) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    keys = [k for k in required_keys(body) if k != dropped]
    result = run(body, mount["mountPath"], fill(tmp_path / "s", keys))
    assert result.returncode != 0
    assert f"missing key: {dropped}" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


@pytest.mark.parametrize("blank", ["github_app_id", "github_app_installation_id", "github_app_private_key"])
def test_an_empty_key_is_refused_by_name(tmp_path: Path, blank: str) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    result = run(body, mount["mountPath"], fill(tmp_path / "s", required_keys(body), empty=(blank,)))
    assert result.returncode != 0
    assert f"empty key: {blank}" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


def test_a_truncated_private_key_is_refused_by_size_without_printing_it(tmp_path: Path) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    directory = fill(tmp_path / "s", required_keys(body))
    (directory / "github_app_private_key").write_text(SENTINEL)  # a garbled, short load
    result = run(body, mount["mountPath"], directory)
    assert result.returncode != 0
    assert f"github_app_private_key is {len(SENTINEL)} bytes" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


def test_the_script_never_reads_a_value() -> None:
    """Static half of (3): no command in the script opens a key's content."""
    body = script(the_job(documents(PREFLIGHT)))
    code = "\n".join(line for line in body.splitlines() if not line.strip().startswith("#"))
    for word in ("cat", "head", "tail", "read", "base64", "od", "xxd", "hexdump", "strings", "set -x", "<"):
        assert not re.search(rf"(^|[\s;|&(]){re.escape(word)}(\s|$)", code), f"`{word}` would read a value"


# ---- 4. the one writer -------------------------------------------------------------------------


def test_the_required_keys_are_the_keys_make_secrets_writes() -> None:
    body = script(the_job(documents(PREFLIGHT)))
    written = makefile_keys(MAKEFILE.read_text())
    assert written == ["github_app_id", "github_app_installation_id", "github_app_private_key"]
    assert sorted(required_keys(body)) == sorted(written)


# ---- 5. retry ----------------------------------------------------------------------------------


def test_estate_front_keeps_its_retry_block() -> None:
    application = documents(APPLICATION)[0]
    assert application["spec"]["syncPolicy"]["retry"] == EXPECTED_RETRY


def test_sh_is_available() -> None:
    assert shutil.which("sh"), "these tests run the Job's script under sh"


def test_every_stat_dereferences_the_kubelet_symlink() -> None:
    """Every `stat` in the script uses `-L`; a Secret volume key is a symlink, and bare `stat` sizes the link."""
    body = script(the_job(documents(PREFLIGHT)))
    code = "\n".join(line for line in body.splitlines() if not line.strip().startswith("#"))
    calls = re.findall(r"\bstat\b[^\n]*", code)
    assert calls, "the script sizes the keys with stat"
    for call in calls:
        assert re.match(r"stat\s+(-\w*L\w*|--dereference)\s", call), f"`{call}` sizes the symlink, not the value"
