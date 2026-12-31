"""The `iam-keys` preflight (stage 2 of `plans/bootstrap-automation.md`, yaadgaar 287).

Without it a missing or malformed `iam-keys` Secret is depth 4: the `iam` pods sit in
ContainerCreating (missing) or refuse to start (wrong length) with the reason only in
`kubectl describe` or a pod log, while Argo reports the Application Healthy. The Job in
`manifests/iam-preflight/preflight.yaml` fails at depth 1 instead, with the Secret's name.

WHERE THE CHECK SITS (ADR-0480: beside the writer). The live writer is `make secrets` in this
repository's Makefile (`create secret generic iam-keys`). The chart's create-only hook
(`iamKeys.create: true`, ADR-1086) only mints a Secret that is ABSENT, and it mints 32 bytes by
construction; it never replaces a loaded one. So the way `iam-keys` goes wrong on this cluster is
a bad 1Password load, which is this repository's writer, and the check sits here.

WHAT THESE TESTS HOLD, each refused by a named mutation:

  1. The Job exists, in `yadgar`, alone in its own directory, with `Replace=true,Force=true`, `backoffLimit: 4` and
     `activeDeadlineSeconds: 300` (the shape of `manifests/estate-front/runner-preflight.yaml`).
  2. It reads the Secret through an `optional: true` volume, never through the API, and holds no
     ServiceAccount token. No Role is shipped.
  3. It reads METADATA ONLY. Files are mode 0400 and the process runs as user 100, so it cannot read
     a value. The script tests existence, non-emptiness and size (`test -e`, `test -s`,
     `stat -L -c %s`), never content. It is run here against fixture directories holding a sentinel
     value that must never reach stdout or stderr.
  4. Each key must be EXACTLY 32 bytes, the length `iam` demands (`src/crypto.rs`, `read_key`:
     `bytes.len() != 32` is `WrongLength`). A trailing newline from a bad `op document get` makes 33.
  5. The keys it requires are the keys the one writer writes.
  6. Its own Application, `iam-keys-preflight`, sources that directory into `yadgar` at an app sync-wave AFTER
     `yadgar` (the chart that mints a missing Secret, ADR-1086). The wave only orders root's apply; root does
     not wait for `yadgar` to be Healthy, so on a cold install without `make secrets` the Job can fail until the
     mint lands, and the bounded `retry` recreates it. It keeps the shared `retry` block, without which a Failed
     Job outlives its cause (ledger 75), and `tls` no longer carries the Job (ADR-1893).

Run: python3 -m pytest scripts/tests/test_iam_keys_preflight.py -q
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
MANIFESTS = REPOSITORY / "manifests" / "iam-preflight"
PREFLIGHT = MANIFESTS / "preflight.yaml"
APPLICATION = REPOSITORY / "applications" / "iam-keys-preflight.yaml"
YADGAR = REPOSITORY / "applications" / "yadgar.yaml"
TLS_MANIFESTS = REPOSITORY / "manifests" / "tls"
MAKEFILE = REPOSITORY / "Makefile"

SECRET = "iam-keys"
NAMESPACE = "yadgar"
JOB = "iam-keys-preflight"
KEYS = ["encryption.key", "blind-index.key"]
KEY_BYTES = 32
SENTINEL = "SENTINEL-MUST-NOT-PRINT-1234567x"
assert len(SENTINEL) == KEY_BYTES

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
    """The data keys the Makefile's `iam-keys` pipeline writes, in order."""
    joined = re.sub(r"\\\n", " ", text)
    lines = [line for line in joined.splitlines() if f"create secret generic {SECRET}" in line]
    assert len(lines) == 1, f"expected one `create secret generic {SECRET}` pipeline, found {len(lines)}"
    return re.findall(r"--from-file=([A-Za-z0-9_.-]+)=", lines[0])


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

    A plain file here hid the bug where `stat -L -c %s` (no `-L`) reported the symlink's own length
    (`..data/<key>` = 11 to 29 bytes) instead of the value's.
    """
    data = directory / "..data"
    data.mkdir(exist_ok=True)
    (data / key).write_text(value)
    (directory / key).symlink_to(f"..data/{key}")


def fill(directory: Path, keys: list[str], empty: tuple[str, ...] = ()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for key in keys:
        # A value of the right length, recognisable if it leaked.
        value = "" if key in empty else SENTINEL
        mount_as_kubelet(directory, key, value)
    return directory


# ---- 1. shape ----------------------------------------------------------------------------------


def test_the_job_is_in_yadgar_with_the_runner_preflight_shape() -> None:
    job = the_job(documents(PREFLIGHT))
    assert job["apiVersion"] == "batch/v1"
    assert job["metadata"]["namespace"] == NAMESPACE
    options = job["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]
    assert {o.strip() for o in options.split(",")} >= {"Replace=true", "Force=true"}
    assert job["spec"]["backoffLimit"] == 4
    assert job["spec"]["activeDeadlineSeconds"] == 300
    assert pod_spec(job)["restartPolicy"] == "Never"


def test_the_job_is_alone_in_its_own_directory() -> None:
    names = [d["metadata"]["name"] for path in sorted(MANIFESTS.glob("*.yaml")) for d in documents(path)]
    assert names == [JOB]
    assert not [p for p in MANIFESTS.iterdir() if p.suffix != ".yaml"]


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


@pytest.mark.parametrize("dropped", KEYS)
def test_a_missing_key_is_refused_by_name(tmp_path: Path, dropped: str) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    keys = [k for k in required_keys(body) if k != dropped]
    result = run(body, mount["mountPath"], fill(tmp_path / "s", keys))
    assert result.returncode != 0
    assert f"missing key: {dropped}" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


@pytest.mark.parametrize("blank", KEYS)
def test_an_empty_key_is_refused_by_name(tmp_path: Path, blank: str) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    result = run(body, mount["mountPath"], fill(tmp_path / "s", required_keys(body), empty=(blank,)))
    assert result.returncode != 0
    assert f"empty key: {blank}" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


# ---- 4. exactly 32 bytes -----------------------------------------------------------------------


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("size", [1, KEY_BYTES - 1, KEY_BYTES + 1, 64])
def test_a_key_that_is_not_32_bytes_is_refused_by_size_without_printing_it(tmp_path: Path, key: str, size: int) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    directory = fill(tmp_path / "s", required_keys(body))
    (directory / key).write_text(SENTINEL[0] * size)  # a truncated or padded load looks like this
    result = run(body, mount["mountPath"], directory)
    assert result.returncode != 0
    assert f"key {key} is {size} bytes" in result.stderr
    assert f"exactly {KEY_BYTES} bytes" in result.stderr
    assert SENTINEL not in result.stdout + result.stderr


def test_a_32_byte_key_with_a_trailing_newline_is_the_case_the_size_check_exists_for(tmp_path: Path) -> None:
    job = the_job(documents(PREFLIGHT))
    body = script(job)
    _, mount = secret_volume(job)
    directory = fill(tmp_path / "s", required_keys(body))
    (directory / "encryption.key").write_text("k" * KEY_BYTES + "\n")
    result = run(body, mount["mountPath"], directory)
    assert result.returncode != 0
    assert f"key encryption.key is {KEY_BYTES + 1} bytes" in result.stderr


def test_the_script_never_reads_a_value() -> None:
    """Static half of (3): no command in the script opens a key's content."""
    body = script(the_job(documents(PREFLIGHT)))
    code = "\n".join(line for line in body.splitlines() if not line.strip().startswith("#"))
    for word in ("cat", "head", "tail", "read", "base64", "od", "xxd", "hexdump", "strings", "set -x", "<"):
        assert not re.search(rf"(^|[\s;|&(]){re.escape(word)}(\s|$)", code), f"`{word}` would read a value"


# ---- 5. the one writer -------------------------------------------------------------------------


def test_the_required_keys_are_the_keys_make_secrets_writes() -> None:
    body = script(the_job(documents(PREFLIGHT)))
    written = makefile_keys(MAKEFILE.read_text())
    assert written == KEYS
    assert sorted(required_keys(body)) == sorted(written)


# ---- 6. the Application and its retry ----------------------------------------------------------


def app_wave(path: Path) -> int:
    application = documents(path)[0]
    return int(application["metadata"].get("annotations", {}).get(WAVE, "0"))


def test_its_own_application_sources_the_directory_into_yadgar_and_keeps_the_retry_block() -> None:
    application = documents(APPLICATION)[0]
    assert application["kind"] == "Application"
    assert application["metadata"]["name"] == JOB
    assert application["spec"]["source"]["path"] == "manifests/iam-preflight"
    assert application["spec"]["destination"]["namespace"] == NAMESPACE
    policy = application["spec"]["syncPolicy"]
    assert policy["retry"] == EXPECTED_RETRY
    assert policy["automated"] == {"selfHeal": True}


def test_its_application_syncs_after_yadgar_so_a_cold_install_can_mint_the_secret_first() -> None:
    assert app_wave(APPLICATION) > app_wave(YADGAR)


def test_tls_no_longer_carries_the_job() -> None:
    assert not list(TLS_MANIFESTS.glob("iam-*"))
    for path in TLS_MANIFESTS.glob("*.yaml"):
        assert all(d["metadata"].get("name") != JOB for d in documents(path))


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
