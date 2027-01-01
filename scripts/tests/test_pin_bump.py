"""`scripts/pin_bump.py`: the offline engine of the automatic pin (ADR-0946, ledger 1632 C1).

OFFLINE. Every render, registry digest and module source is handed to the
engine as a fixture here, so this file runs in the `operator-applications` hook
with pytest and pyyaml only. The live half (the #106, #107 and #109 replays
against the registry and helm) is `scripts/gates/test_pin_bump_replay.py`.

One constructed case per arm:

- version: target == pin is a no-op with its own exit code; a lower target and
  a prerelease target are refused; the highest release ignores prereleases and
  is the numeric maximum, never the lexical one;
- the `targetRevision` rewrite refuses a line matched twice or not at all, and
  never touches the comments that name the field;
- the classifier (E1) accepts only the image-only shape and names every other
  shape: an env entry added, an object added, a digest mismatch, a repository
  changed under a matching digest, a helm disagreement, a single helm, and a
  module image changed with no module version moved;
- E3: a new `env_required` key the render lacks is NEEDS-HUMAN, and the same
  key rendered is green; a new `env::var` / `var_os` / lookup-closure read and a
  new const passed to `env_required` are NEEDS-HUMAN; a new error-code literal
  is green; braces inside string, char and comment text do not cut a
  `#[cfg(test)] mod` wrong; a local closure wrapping a lookup (seeder's
  `required`) and a path-qualified const are followed; a new call site whose
  key cannot be resolved (`format!`) is NEEDS-HUMAN, and a moved, added or
  removed yadgarhq git `yadgar-*` crate pin is NOT (ADR-1780: listed by
  `crate_moves` as information only, also beside an unpinnable spec or a new
  env read, which stay NEEDS-HUMAN); a swap to another repository and a
  registry lock line stay NEEDS-HUMAN; a DaemonSet and a swap inside the registry are
  NEEDS-HUMAN; an initContainer image is judged as a container image is (seeds P10), and one of
  no parent dependency (the starter corpus) stays NEEDS-HUMAN; a CronJob image (#715) at `spec.jobTemplate.spec.template.spec` gets the same per-image rules as a Deployment image, and every other CronJob field stays NEEDS-HUMAN; a platform move is left to the operator evidence (car C10,
  `test_pin_platform.py`);
- E1 rollout tuning (Max ruled 2026-11-07, argocd#215): `spec.minReadySeconds`
  of an apps/v1 Deployment or StatefulSet, as a whole number in 0..2**31-1 or
  removed, ACCEPT beside or without an image move; the same field on another
  kind or group, at another path, of another type or above int32, a literal
  dotted key aliasing it, and the neighbours (`progressDeadlineSeconds`,
  `replicas`, `maxUnavailable`, `maxSurge`,
  `revisionHistoryLimit`, `terminationGracePeriodSeconds`, the
  ServiceAccount, a securityContext, a new env var) stay NEEDS-HUMAN;
- E3 fail-closed tripwires (re-review at aad2e9d): a new shared-crate env entry
  point, every unknown reader shape (use-as, bare use, module alias, dotenvy,
  vars scan, generic and boxed `Fn(&str)`, clap `env =`), a new key through a fn
  or macro wrapper, a duplicate unresolved site in a new fn, an unpinnable or
  overridden shared crate, a missing Cargo.lock: each NEEDS-HUMAN; a moved
  Cargo.lock commit is information only (ADR-1780); a key rendered on one
  container of two is not rendered;
- E3 closure scope (pin 0.27.7, gateway v0.12.17): a local closure reader
  (`let get = |suffix| lookup(…)`) is a reader only in the block that binds
  it, so axum's `get(handler)` / `post(handler)` / `.route(.., get(x))` in
  another fn is green, in another file or the same one (also at an offset
  inside the closure's block), after the inner block that binds it, and before
  the `let`; a new literal or unresolvable read through the closure in its own
  block, a real `std::env::var` / `env::var` read beside it, and a new key
  through a closure value that escapes (passed to a fn, returned) stay
  NEEDS-HUMAN;
- E4: a schema change outside the blocks and an `include_str!` are
  NEEDS-HUMAN; a moved `yadgar-store` pin on a -db module (beside an admitted
  migration too) is green and listed in `moves` (ADR-1780, store DDL
  included);
- E4 (car C10 part 3, ADR-1099; the classes are `test_migration_classifier.py`):
  an added migration the classifier admits is green and recorded with its
  sha256 and as forward-only; one it does not admit (an UPDATE, a non-literal
  `sql:`, two statements, a seed INSERT while the allowlist is empty) is
  NEEDS-HUMAN by version; the added fn with its doc lines and its list entry
  (one per line or appended as `, x()]`), and a new child file of migration fns
  with its `mod` line, leave no residual diff, while any other change beside
  them (an old block, a const, a renamed fn, a dropped or doubled entry, a fn
  body beyond the literal, an attribute, a helper in the child file, a bare
  `mod` line) is NEEDS-HUMAN; an unchanged schema is green; a whitespace-only
  edit inside an old migration's literal (the store checksums exact bytes) and
  an added version at or below the old maximum (`pending_after`) are
  NEEDS-HUMAN; a Migration literal other than exactly `version: <int>`,
  `name: <literal>`, `sql: <literal>` (a cfg attribute, `..base`, another
  field, a block expression) is NEEDS-HUMAN, and a name is sanitised;
- the body carries the template's five headings and one Conventional Commits
  bullet, a rollback with `argocd app terminate-op`, and no MIGRATION_NOTES; a
  pin that crossed a migration names it as forward-only (DatabaseAhead) with
  each admitted migration's sha256.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pin_bump"

# `scripts/` is not a package, so the module is loaded by path.
_spec = importlib.util.spec_from_file_location("pin_bump", REPOSITORY / "scripts" / "pin_bump.py")
pb = importlib.util.module_from_spec(_spec)
sys.modules["pin_bump"] = pb
_spec.loader.exec_module(pb)


R5 = "interim block; lifted by car C10 per ADR-0948 R5"


# ── versions ────────────────────────────────────────────────────────────────


def test_a_target_equal_to_the_pin_is_a_no_op() -> None:
    with pytest.raises(pb.NoOp):
        pb.decide("0.25.27", "0.25.27")


def test_a_lower_target_is_refused() -> None:
    with pytest.raises(pb.Refused, match="lower"):
        pb.decide("0.25.27", "0.25.14")


def test_a_prerelease_target_is_refused() -> None:
    with pytest.raises(pb.Refused, match="release"):
        pb.decide("0.25.27", "0.25.28-rc.1")


def test_a_higher_target_is_a_bump() -> None:
    assert pb.decide("0.25.14", "0.25.27") is None


def test_the_highest_release_ignores_prereleases() -> None:
    assert pb.highest_release(["v0.25.14", "v0.25.27", "v0.26.0-rc.1", "v0.25.28-beta"]) == "0.25.27"


def test_the_highest_release_is_numeric_not_lexical() -> None:
    """ADR-0690: a lexical maximum of these answers 0.25.9, a downgrade."""
    assert pb.highest_release(["v0.25.9", "v0.25.27", "v0.25.10", "not-a-version"]) == "0.25.27"


def test_the_no_op_exit_code_is_distinct() -> None:
    codes = {pb.EXIT_ACCEPT, pb.EXIT_ERROR, pb.EXIT_NEEDS_HUMAN, pb.EXIT_NO_OP}
    assert len(codes) == 4 and pb.EXIT_ACCEPT == 0


# ── the three mechanical files ──────────────────────────────────────────────

APPLICATION_TEXT = (REPOSITORY / "applications" / "yadgar.yaml").read_text()
PIN = re.search(r"^    targetRevision: (\S+)$", APPLICATION_TEXT, re.M).group(1)


def test_the_target_revision_line_alone_moves() -> None:
    rewritten, old = pb.rewrite_target_revision(APPLICATION_TEXT, "9.9.9")
    assert old == PIN
    before, after = APPLICATION_TEXT.splitlines(), rewritten.splitlines()
    assert len(before) == len(after) and rewritten.endswith("\n")
    changed = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    assert changed == [(f"    targetRevision: {PIN}", "    targetRevision: 9.9.9")]


def test_a_target_revision_matched_twice_is_refused() -> None:
    doubled = APPLICATION_TEXT.replace(
        f"    targetRevision: {PIN}\n", f"    targetRevision: {PIN}\n    targetRevision: {PIN}\n"
    )
    with pytest.raises(pb.Refused, match="2"):
        pb.rewrite_target_revision(doubled, "9.9.9")


def test_a_target_revision_matched_nowhere_is_refused() -> None:
    with pytest.raises(pb.Refused, match="0"):
        pb.rewrite_target_revision(APPLICATION_TEXT.replace("    targetRevision:", "    revision:"), "9.9.9")


OLD_DIGEST = "sha256:" + "1" * 64
NEW_DIGEST = "sha256:" + "2" * 64
PIN_TEXT = '{{\n  "chart_tag": "v{tag}",\n  "chart_digest": "{digest}",\n  "platform_version": "0.2.6"\n}}\n'


def test_the_chart_pin_moves_its_tag_and_digest_only() -> None:
    text = PIN_TEXT.format(tag="0.25.14", digest=OLD_DIGEST)
    assert pb.rewrite_chart_pin(text, "0.25.27", digest=NEW_DIGEST) == PIN_TEXT.format(tag="0.25.27", digest=NEW_DIGEST)


def test_a_chart_pin_with_no_digest_line_is_refused_not_grown() -> None:
    """Yaadgaar 250: the writer moves the recorded digest; a pin without one is refused, never silently extended."""
    text = '{\n  "chart_tag": "v0.25.14",\n  "platform_version": "0.2.6"\n}\n'
    with pytest.raises(pb.Refused, match="chart_digest"):
        pb.rewrite_chart_pin(text, "0.25.27", digest=NEW_DIGEST)


@pytest.mark.parametrize("digest", ["", "2" * 64, "sha256:" + "Z" * 64, "sha256:abc"])
def test_a_malformed_digest_is_refused(digest: str) -> None:
    with pytest.raises(pb.Refused, match="digest"):
        pb.rewrite_chart_pin(PIN_TEXT.format(tag="0.25.14", digest=OLD_DIGEST), "0.25.27", digest=digest)


def test_the_chart_digest_is_resolved_through_the_module_client(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    class FakeNet:
        def ghcr_digest(self, module: str, tag: str) -> str:
            seen.append((module, tag))
            return NEW_DIGEST

    monkeypatch.setattr(pb, "Net", FakeNet)
    assert pb.chart_digest("0.25.27") == NEW_DIGEST
    assert seen == [("charts/yadgar", "0.25.27")]


# ── E1: the render classifier ───────────────────────────────────────────────

DIGEST = {
    ("gateway", "0.12.10"): "sha256:" + "1" * 64,
    ("gateway", "0.12.11"): "sha256:" + "2" * 64,
    ("iam", "0.11.8"): "sha256:" + "3" * 64,
}
OLD_MODULES = {"config": "0.2.1", "gateway": "0.12.10", "iam": "0.11.8", "platform": "0.2.6"}
NEW_MODULES = {**OLD_MODULES, "gateway": "0.12.11"}


def deployment(name: str, image: str, env: list | None = None) -> dict:
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name},
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": name, "image": image, "env": env or [{"name": "LISTEN", "value": ":8080"}]}]
                }
            }
        },
    }


def config_map(name: str) -> dict:
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}, "data": {"k": "v"}}


def render_at(gateway_version: str) -> list:
    return [
        deployment("gateway", f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', gateway_version)]}"),
        deployment("iam", f"ghcr.io/yadgarhq/iam@{DIGEST[('iam', '0.11.8')]}"),
        config_map("audit"),
    ]


def two_helms(base: list, head: list) -> dict:
    return {"v3.18.4": (base, head), "v4.3.0": (copy.deepcopy(base), copy.deepcopy(head))}


def digest_of(module: str, version: str) -> str:
    return DIGEST[(module, version)]


def classify(renders: dict, new_modules: dict | None = None, old_modules: dict | None = None):
    return pb.classify(renders, old_modules or OLD_MODULES, new_modules or NEW_MODULES, digest_of)


def test_green_the_107_shape_gateway_image_only_with_its_tag_digest() -> None:
    verdict = classify(two_helms(render_at("0.12.10"), render_at("0.12.11")))
    assert verdict.reasons == []
    assert verdict.accept
    assert [c["object"] for c in verdict.changed] == ["apps/Deployment//gateway"]


def test_an_env_entry_added_names_the_object_and_field() -> None:
    head = render_at("0.12.11")
    head[0]["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "NEW_KEY", "value": "x"})
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert any("apps/Deployment//gateway" in r and "env" in r for r in verdict.reasons), verdict.reasons


def test_an_object_added_is_needs_human() -> None:
    """The #104 seeder shape: a new object in the render."""
    head = render_at("0.12.11") + [config_map("seeder-registry")]
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert any("added" in r and "/ConfigMap//seeder-registry" in r for r in verdict.reasons), verdict.reasons


def test_an_object_removed_is_needs_human() -> None:
    verdict = classify(two_helms(render_at("0.12.10"), render_at("0.12.11")[:2]))
    assert not verdict.accept
    assert any("removed" in r and "/ConfigMap//audit" in r for r in verdict.reasons), verdict.reasons


def test_a_digest_that_is_not_the_tag_digest_is_needs_human() -> None:
    head = render_at("0.12.11")
    head[0]["spec"]["template"]["spec"]["containers"][0]["image"] = "ghcr.io/yadgarhq/gateway@sha256:" + "9" * 64
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert any("gateway:0.12.11" in r and "digest" in r for r in verdict.reasons), verdict.reasons


def test_a_repository_changed_under_a_matching_digest_is_needs_human() -> None:
    head = render_at("0.12.11")
    head[0]["spec"]["template"]["spec"]["containers"][0]["image"] = f"ghcr.io/elsewhere/gateway@{DIGEST[('gateway', '0.12.11')]}"
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert any("repository" in r for r in verdict.reasons), verdict.reasons


def test_the_two_helms_disagreeing_by_one_byte_is_needs_human() -> None:
    renders = two_helms(render_at("0.12.10"), render_at("0.12.11"))
    renders["v4.3.0"][1][2]["data"]["k"] = "w"
    verdict = classify(renders)
    assert not verdict.accept
    assert any("disagree" in r for r in verdict.reasons), verdict.reasons


def test_a_single_helm_is_needs_human() -> None:
    verdict = classify({"v3.18.4": (render_at("0.12.10"), render_at("0.12.11"))})
    assert not verdict.accept
    assert any("one helm" in r for r in verdict.reasons), verdict.reasons


def test_a_platform_move_is_left_to_the_operator_evidence() -> None:
    """The #103 shape: platform 0.2.4 -> 0.2.5 moves the operator Applications. Car C10 (ruled 2026-10-31): the
    `yadgar` classifier no longer blocks it by category; `classify_platform` judges the five operator Applications
    (`test_pin_platform.py`)."""
    old = {**OLD_MODULES, "platform": "0.2.4"}
    new = {**NEW_MODULES, "platform": "0.2.5"}
    verdict = classify(two_helms(render_at("0.12.10"), render_at("0.12.11")), new_modules=new, old_modules=old)
    assert verdict.accept, verdict.reasons


def test_a_module_image_changed_without_its_version_moving_is_needs_human() -> None:
    verdict = classify(two_helms(render_at("0.12.10"), render_at("0.12.11")), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any("gateway" in r and "did not move" in r for r in verdict.reasons), verdict.reasons


def test_a_changed_config_map_is_needs_human() -> None:
    head = render_at("0.12.11")
    head[2]["data"]["k"] = "changed"
    renders = two_helms(render_at("0.12.10"), head)
    verdict = classify(renders)
    assert not verdict.accept
    assert any("/ConfigMap//audit" in r for r in verdict.reasons), verdict.reasons



def test_a_platform_move_carries_no_interim_block() -> None:
    """ADR-0948 R5 (Max, 2026-10-18): platform moves auto-merge when green; car C10 lifted the interim block."""
    old = {**OLD_MODULES, "platform": "0.2.4"}
    new = {**NEW_MODULES, "platform": "0.2.5"}
    verdict = classify(two_helms(render_at("0.12.10"), render_at("0.12.11")), new_modules=new, old_modules=old)
    assert not any(R5 in r for r in verdict.reasons), verdict.reasons


def workload(kind: str, name: str, image: str, container_list: str = "containers") -> dict:
    document = deployment(name, image)
    document["kind"] = kind
    pod = document["spec"]["template"]["spec"]
    if container_list != "containers":
        pod[container_list] = pod.pop("containers")
        pod["containers"] = [{"name": "main", "image": "busybox:1.37"}]
    return document


def test_a_daemon_set_image_change_is_needs_human() -> None:
    """Only a Deployment, StatefulSet or Job may change image, even to the moved module's own tag digest."""
    old = render_at("0.12.10")[1:] + [workload("DaemonSet", "gateway", f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', '0.12.10')]}")]
    new = render_at("0.12.10")[1:] + [workload("DaemonSet", "gateway", f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', '0.12.11')]}")]
    verdict = classify(two_helms(old, new))
    assert not verdict.accept
    assert any("DaemonSet" in r for r in verdict.reasons), verdict.reasons


def test_a_swap_inside_the_registry_is_needs_human() -> None:
    """iam's Deployment takes gateway's image at gateway's new tag digest: the repository moved, so red."""
    head = render_at("0.12.10")
    head[1]["spec"]["template"]["spec"]["containers"][0]["image"] = f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', '0.12.11')]}"
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert any("apps/Deployment//iam" in r and "repository" in r for r in verdict.reasons), verdict.reasons


def init_render(kind: str, image: str) -> list:
    """`render_at("0.12.10")` with gateway's Deployment replaced by a `kind` whose initContainer runs `image`."""
    return render_at("0.12.10")[1:] + [workload(kind, "gateway", image, "initContainers")]


def gateway_image(version: str) -> str:
    return f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', version)]}"


def test_an_init_container_image_change_to_its_module_tag_digest_is_accept() -> None:
    """Seeds P10: an initContainer image is judged as a container image is (the same per-image rules)."""
    verdict = classify(two_helms(init_render("Deployment", gateway_image("0.12.10")), init_render("Deployment", gateway_image("0.12.11"))))
    assert verdict.reasons == []
    assert verdict.accept
    assert [(c["object"], c["field"], c["module"]) for c in verdict.changed] == [
        ("apps/Deployment//gateway", "spec.template.spec.initContainers[0].image", "gateway")
    ]


@pytest.mark.parametrize("kind", ["StatefulSet", "Job"])
def test_an_init_container_image_change_on_each_workload_kind_is_accept(kind: str) -> None:
    verdict = classify(two_helms(init_render(kind, gateway_image("0.12.10")), init_render(kind, gateway_image("0.12.11"))))
    assert verdict.accept, verdict.reasons


def test_an_init_container_digest_that_is_not_the_tag_digest_is_needs_human() -> None:
    verdict = classify(
        two_helms(init_render("Deployment", gateway_image("0.12.10")), init_render("Deployment", "ghcr.io/yadgarhq/gateway@sha256:" + "9" * 64))
    )
    assert not verdict.accept
    assert any("initContainers[0].image" in r and "gateway:0.12.11" in r for r in verdict.reasons), verdict.reasons


def test_an_init_container_repository_swap_is_needs_human() -> None:
    new = init_render("Deployment", f"ghcr.io/elsewhere/gateway@{DIGEST[('gateway', '0.12.11')]}")
    verdict = classify(two_helms(init_render("Deployment", gateway_image("0.12.10")), new))
    assert not verdict.accept
    assert any("initContainers[0].image" in r and "repository" in r for r in verdict.reasons), verdict.reasons


def test_an_init_container_image_of_no_parent_dependency_is_needs_human() -> None:
    """The starter corpus shape (seeds SD4): `ghcr.io/yadgarhq/seeds` is no dependency of the parent, so its digest
    has no module tag to be checked against. It stays NEEDS-HUMAN; P10 widens the path only, not the image rules."""
    old = init_render("Job", "ghcr.io/yadgarhq/seeds@sha256:" + "a" * 64)
    new = init_render("Job", "ghcr.io/yadgarhq/seeds@sha256:" + "b" * 64)
    verdict = classify(two_helms(old, new))
    assert not verdict.accept
    assert any("seeds" in r and "no dependency" in r for r in verdict.reasons), verdict.reasons


def test_an_init_container_image_change_on_a_daemon_set_is_needs_human() -> None:
    verdict = classify(two_helms(init_render("DaemonSet", gateway_image("0.12.10")), init_render("DaemonSet", gateway_image("0.12.11"))))
    assert not verdict.accept
    assert any("DaemonSet" in r and "initContainers" in r for r in verdict.reasons), verdict.reasons


def cron_job(image: str, *, init_image: str | None = None, change=None) -> dict:
    """A batch/v1 CronJob whose pod spec sits under `spec.jobTemplate.spec.template.spec` (#715)."""
    pod = {
        "containers": [{"name": "ship", "image": image, "command": ["ship"], "args": ["--all"], "env": [{"name": "LISTEN", "value": ":1"}]}],
        "serviceAccountName": "ship",
        "volumes": [{"name": "data", "emptyDir": {}}],
    }
    if init_image:
        pod["initContainers"] = [{"name": "prep", "image": init_image}]
    document = {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {"name": "ship"},
        "spec": {"schedule": "0 * * * *", "concurrencyPolicy": "Forbid", "jobTemplate": {"spec": {"template": {"spec": pod}}}},
    }
    if change:
        change(document)
    return document


def cron_renders(old: dict, new: dict) -> dict:
    return two_helms(render_at("0.12.10") + [old], render_at("0.12.11") + [new])


def cron_pod(document: dict) -> dict:
    return document["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def test_a_cron_job_image_only_change_to_its_module_tag_digest_is_accept() -> None:
    """#715: a CronJob image gets the checks a Deployment image gets, at its own path."""
    verdict = classify(cron_renders(cron_job(gateway_image("0.12.10")), cron_job(gateway_image("0.12.11"))))
    assert verdict.reasons == [] and verdict.accept
    assert [(c["object"], c["field"], c["module"]) for c in verdict.changed if "CronJob" in c["object"]] == [
        ("batch/CronJob//ship", "spec.jobTemplate.spec.template.spec.containers[0].image", "gateway")
    ]


def test_a_cron_job_init_container_image_change_is_accept() -> None:
    old = cron_job(gateway_image("0.12.10"), init_image=gateway_image("0.12.10"))
    new = cron_job(gateway_image("0.12.10"), init_image=gateway_image("0.12.11"))
    verdict = classify(two_helms(render_at("0.12.11") + [old], render_at("0.12.11") + [new]), old_modules={**OLD_MODULES, "gateway": "0.12.10"})
    assert verdict.accept, verdict.reasons
    assert [c["field"] for c in verdict.changed] == ["spec.jobTemplate.spec.template.spec.initContainers[0].image"]


def _set(path: tuple, value):
    def change(document: dict) -> None:
        node = document
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = value

    return change


POD = ("spec", "jobTemplate", "spec", "template", "spec")


@pytest.mark.parametrize(
    ("label", "change", "field"),
    [
        ("schedule", _set(("spec", "schedule"), "5 * * * *"), "spec.schedule"),
        ("concurrencyPolicy", _set(("spec", "concurrencyPolicy"), "Allow"), "spec.concurrencyPolicy"),
        ("command", lambda d: cron_pod(d)["containers"][0].update(command=["sh"]), "containers[0].command"),
        ("args", lambda d: cron_pod(d)["containers"][0].update(args=["--evil"]), "containers[0].args"),
        ("env", lambda d: cron_pod(d)["containers"][0]["env"].append({"name": "X", "value": "y"}), "containers[0].env"),
        ("volumes", lambda d: cron_pod(d)["volumes"].append({"name": "h", "hostPath": {"path": "/"}}), "volumes"),
        ("serviceAccountName", _set(POD + ("serviceAccountName",), "admin"), "serviceAccountName"),
        ("pod securityContext", lambda d: cron_pod(d).update(securityContext={"runAsUser": 0}), "securityContext"),
        ("container securityContext", lambda d: cron_pod(d)["containers"][0].update(securityContext={"privileged": True}), "containers[0].securityContext"),
        ("container added", lambda d: cron_pod(d)["containers"].append({"name": "x", "image": "busybox:1"}), "containers"),
    ],
)
def test_a_cron_job_field_beside_the_image_is_needs_human(label: str, change, field: str) -> None:
    new = cron_job(gateway_image("0.12.11"), change=change)
    verdict = classify(cron_renders(cron_job(gateway_image("0.12.10")), new))
    assert not verdict.accept, label
    assert any("CronJob" in r and field in r and "changed" in r for r in verdict.reasons), (label, verdict.reasons)


def test_a_cron_job_field_change_without_an_image_move_is_needs_human() -> None:
    old = cron_job(gateway_image("0.12.10"))
    new = cron_job(gateway_image("0.12.10"), change=_set(("spec", "schedule"), "5 * * * *"))
    verdict = classify(cron_renders(old, new))
    assert not verdict.accept
    assert any("spec.schedule" in r for r in verdict.reasons), verdict.reasons


def test_a_cron_job_image_repository_move_is_needs_human() -> None:
    """Moved inside the registry (iam's repository under a gateway digest): the repository changed."""
    new = cron_job(f"ghcr.io/yadgarhq/iam@{DIGEST[('gateway', '0.12.11')]}")
    verdict = classify(cron_renders(cron_job(gateway_image("0.12.10")), new))
    assert not verdict.accept
    assert any("CronJob" in r and "repository changed" in r for r in verdict.reasons), verdict.reasons


def test_a_cron_job_image_of_a_foreign_repository_is_needs_human() -> None:
    old = cron_job(f"ghcr.io/elsewhere/gateway@{DIGEST[('gateway', '0.12.10')]}")
    new = cron_job(f"ghcr.io/elsewhere/gateway@{DIGEST[('gateway', '0.12.11')]}")
    verdict = classify(cron_renders(old, new))
    assert not verdict.accept
    assert any("CronJob" in r and "is not ghcr.io/yadgarhq/<module>" in r for r in verdict.reasons), verdict.reasons


def test_a_cron_job_image_of_no_parent_dependency_is_needs_human() -> None:
    old = cron_job("ghcr.io/yadgarhq/tools@sha256:" + "a" * 64)
    new = cron_job("ghcr.io/yadgarhq/tools@sha256:" + "b" * 64)
    verdict = classify(cron_renders(old, new))
    assert not verdict.accept
    assert any("CronJob" in r and "no dependency of the parent" in r for r in verdict.reasons), verdict.reasons


def test_a_cron_job_digest_that_is_not_the_tag_digest_is_needs_human() -> None:
    new = cron_job("ghcr.io/yadgarhq/gateway@sha256:" + "9" * 64)
    verdict = classify(cron_renders(cron_job(gateway_image("0.12.10")), new))
    assert not verdict.accept
    assert any("CronJob" in r and "gateway:0.12.11" in r for r in verdict.reasons), verdict.reasons


def test_the_cron_job_path_is_admitted_for_a_cron_job_only() -> None:
    """Kind and path pair up: a Deployment never gets the CronJob path, a CronJob never the pod-template one."""
    cron_path = "spec.jobTemplate.spec.template.spec.containers[0].image"
    assert pb.is_image_field("CronJob", cron_path)
    assert not pb.is_image_field("CronJob", "spec.template.spec.containers[0].image")
    for kind in ("Deployment", "StatefulSet", "Job", "DaemonSet"):
        assert not pb.is_image_field(kind, cron_path), kind
    for path in (
        "spec.jobTemplate.spec.template.spec.ephemeralContainers[0].image",
        "x.spec.jobTemplate.spec.template.spec.containers[0].image",
        "spec.jobTemplate.spec.template.spec.containers[0].image.x",
        "spec.jobTemplate.spec.template.spec.containers[0].command",
        "spec.jobTemplate.spec.containers[0].image",
    ):
        assert not pb.is_image_field("CronJob", path), path


def test_a_cron_job_container_env_is_audited_as_a_deployment_container_env_is() -> None:
    """E3 reads the env of every container that runs the module's image; a CronJob's is one of them."""
    document = cron_job(gateway_image("0.12.11"))
    assert pb.rendered_env([document], "gateway") == {"LISTEN"}


def test_the_image_field_is_anchored_and_admits_containers_and_init_containers_only() -> None:
    for path in ("spec.template.spec.containers[0].image", "spec.template.spec.initContainers[12].image"):
        assert pb.IMAGE_FIELD.match(path), path
    for path in (
        "spec.template.spec.ephemeralContainers[0].image",
        "x.spec.template.spec.initContainers[0].image",
        "spec.template.spec.initContainers[0].image.x",
        "spec.template.spec.initContainers[0].command",
        "spec.jobTemplate.spec.template.spec.initContainers[0].image",
    ):
        assert not pb.IMAGE_FIELD.match(path), path


# ── E1: rollout tuning (Max ruled 2026-11-07, argocd#215) ───────────────────


def tuned(documents: list, index: int, path: tuple, value) -> list:
    """`documents` with `value` set at `path` of document `index` (created on the way)."""
    node = documents[index]
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = value
    return documents


def test_the_215_shape_min_ready_seconds_with_an_image_move_is_accept() -> None:
    """argocd#215 (parent 0.50.1): a module's image moved and `spec.minReadySeconds` appeared beside it."""
    head = tuned(render_at("0.12.11"), 0, ("spec", "minReadySeconds"), 10)
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert verdict.reasons == []
    assert verdict.accept
    assert [c["object"] for c in verdict.changed] == ["apps/Deployment//gateway"]


def test_min_ready_seconds_alone_is_accept() -> None:
    old = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 5)
    new = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 30)
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert verdict.reasons == []
    assert verdict.accept
    assert verdict.changed == []


def test_min_ready_seconds_on_a_stateful_set_is_accept() -> None:
    old = render_at("0.12.10")[:2] + [workload("StatefulSet", "store", "busybox:1.37")]
    new = tuned(copy.deepcopy(old), 2, ("spec", "minReadySeconds"), 10)
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert verdict.reasons == []
    assert verdict.accept


def test_min_ready_seconds_at_the_int32_max_is_accept() -> None:
    new = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 2**31 - 1)
    verdict = classify(two_helms(render_at("0.12.10"), new), new_modules=OLD_MODULES)
    assert verdict.reasons == []
    assert verdict.accept


def test_min_ready_seconds_removed_is_accept() -> None:
    old = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 10)
    verdict = classify(two_helms(old, render_at("0.12.10")), new_modules=OLD_MODULES)
    assert verdict.reasons == []
    assert verdict.accept


@pytest.mark.parametrize(
    ("kind", "path", "value"),
    [
        ("DaemonSet", ("spec", "minReadySeconds"), 10),
        ("Job", ("spec", "minReadySeconds"), 10),
        ("StatefulSet", ("spec", "progressDeadlineSeconds"), 300),
        ("Deployment", ("spec", "template", "spec", "minReadySeconds"), 10),
        ("Deployment", ("spec", "minReadySeconds"), "10"),
        ("Deployment", ("spec", "minReadySeconds"), -1),
        ("Deployment", ("spec", "minReadySeconds"), True),
        ("Deployment", ("spec", "minReadySeconds"), 2**31),
        ("Deployment", ("spec", "minReadySeconds"), "{{ .Values.x }}"),
        ("Deployment", ("spec", "progressDeadlineSeconds"), 300),
    ],
)
def test_a_rollout_field_outside_its_kind_place_or_type_is_needs_human(kind: str, path: tuple, value) -> None:
    old = render_at("0.12.10")[:2] + [workload(kind, "other", "busybox:1.37")]
    new = tuned(copy.deepcopy(old), 2, path, value)
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any(f"/{kind}//other" in r and ".".join(path) in r for r in verdict.reasons), verdict.reasons


@pytest.mark.parametrize(
    "path",
    [
        ("spec", "replicas"),
        ("spec", "strategy", "rollingUpdate", "maxUnavailable"),
        ("spec", "strategy", "rollingUpdate", "maxSurge"),
        ("spec", "revisionHistoryLimit"),
        ("spec", "template", "spec", "terminationGracePeriodSeconds"),
        ("spec", "template", "spec", "serviceAccountName"),
        ("spec", "template", "spec", "securityContext", "runAsUser"),
    ],
)
def test_a_neighbouring_deployment_field_is_still_needs_human(path: tuple) -> None:
    """Only the ruled rollout-tuning fields widen the gate; their neighbours stay NEEDS-HUMAN."""
    old = tuned(render_at("0.12.10"), 1, path, 1)
    new = tuned(render_at("0.12.10"), 1, path, 2)
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any("apps/Deployment//iam" in r and ".".join(path) in r for r in verdict.reasons), verdict.reasons


def test_min_ready_seconds_beside_a_new_env_var_is_still_needs_human() -> None:
    head = tuned(render_at("0.12.11"), 0, ("spec", "minReadySeconds"), 10)
    head[0]["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "NEW_KEY", "value": "x"})
    verdict = classify(two_helms(render_at("0.12.10"), head))
    assert not verdict.accept
    assert [r for r in verdict.reasons if "minReadySeconds" in r] == []
    assert any("containers[0].env" in r for r in verdict.reasons), verdict.reasons


@pytest.mark.parametrize("api_version", ["evil.io/v1", "v1", "extensions/v1beta1"])
def test_min_ready_seconds_on_a_deployment_kind_outside_the_apps_group_is_needs_human(api_version: str) -> None:
    """A `kind: Deployment` of another group is not apps/v1: the kind alone never admits a field."""
    old = render_at("0.12.10")[:2] + [workload("Deployment", "spoof", "busybox:1.37")]
    old[2]["apiVersion"] = api_version
    new = tuned(copy.deepcopy(old), 2, ("spec", "minReadySeconds"), 10)
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any("spoof" in r and "spec.minReadySeconds" in r for r in verdict.reasons), verdict.reasons


@pytest.mark.parametrize("value", [{"anything": "at all"}, "a string"])
def test_a_literal_dotted_key_aliasing_min_ready_seconds_is_needs_human(value) -> None:
    """`field_paths` dot-joins keys: a top-level key named "spec.minReadySeconds" must not pass as the real field."""
    new = render_at("0.12.10")
    new[1]["spec.minReadySeconds"] = value
    verdict = classify(two_helms(render_at("0.12.10"), new), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any("apps/Deployment//iam" in r and "spec.minReadySeconds" in r for r in verdict.reasons), verdict.reasons


def test_a_literal_dotted_key_removed_at_head_is_needs_human() -> None:
    """The alias on the base side only: its removal dot-joins to the same path and is refused too."""
    old = render_at("0.12.10")
    old[1]["spec.minReadySeconds"] = "a string"
    verdict = classify(two_helms(old, render_at("0.12.10")), new_modules=OLD_MODULES)
    assert not verdict.accept
    assert any("apps/Deployment//iam" in r and "spec.minReadySeconds" in r for r in verdict.reasons), verdict.reasons


def test_a_literal_dotted_key_beside_a_real_min_ready_seconds_change_is_needs_human() -> None:
    """The real field and its literal alias both change: the alias still reddens the verdict."""
    old = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 5)
    old[1]["spec.minReadySeconds"] = "a"
    new = tuned(render_at("0.12.10"), 1, ("spec", "minReadySeconds"), 10)
    new[1]["spec.minReadySeconds"] = "b"
    verdict = classify(two_helms(old, new), new_modules=OLD_MODULES)
    assert not verdict.accept


# ── E3: the boot audit ──────────────────────────────────────────────────────


def tree(name: str) -> dict[str, str]:
    root = FIXTURES / name
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*.rs"))}


def test_the_boot_audit_reads_required_keys_in_every_call_shape_and_skips_tests() -> None:
    required, reads = pb.env_keys(tree("e3-new"))
    assert required == {"LISTEN", "DB_HOST", "NEW_KEY"}
    assert "NATS_TLS_DOMAIN" in reads and "YADGAR_TEST_ONLY_KEY" not in reads


def test_a_new_required_key_the_render_lacks_is_needs_human() -> None:
    reasons = pb.boot_audit("gateway", tree("e3-old"), tree("e3-new"), {"LISTEN", "DB_HOST"})
    assert reasons and any("NEW_KEY" in r and "gateway" in r for r in reasons), reasons


def test_a_new_required_key_the_render_carries_is_green() -> None:
    assert pb.boot_audit("gateway", tree("e3-old"), tree("e3-new"), {"LISTEN", "DB_HOST", "NEW_KEY"}) == []


def test_an_unchanged_source_is_green() -> None:
    assert pb.boot_audit("gateway", tree("e3-old"), tree("e3-old"), {"LISTEN", "DB_HOST"}) == []


def with_boot_line(name: str, line: str, prelude: str = "") -> dict[str, str]:
    """`name`'s tree with `line` added to `boot()` and `prelude` added at the top of the file."""
    source = tree(name)
    text = source["src/boot.rs"].replace("    Ok(())\n}", f"    {line}\n    Ok(())\n}}", 1)
    source["src/boot.rs"] = prelude + text
    return source


RENDERED = {"LISTEN", "DB_HOST"}


def test_a_new_error_code_literal_is_green() -> None:
    """Coordinator ruling, ledger 1632: NOT_FOUND (gateway 0.12.13) and PROJECT_ARCHIVED (0.12.10) are error
    codes, not env names; only a name at an env-read call site counts."""
    new = with_boot_line("e3-old", 'let _ = ("NOT_FOUND", "PROJECT_ARCHIVED");')
    assert pb.boot_audit("gateway", tree("e3-old"), new, RENDERED) == []


def test_a_new_env_var_read_the_render_lacks_is_needs_human() -> None:
    new = with_boot_line("e3-old", 'let _read = std::env::var("NEW_READ").ok();')
    reasons = pb.boot_audit("gateway", tree("e3-old"), new, RENDERED)
    assert reasons and any("NEW_READ" in r for r in reasons), reasons


def test_a_new_env_var_os_read_the_render_lacks_is_needs_human() -> None:
    new = with_boot_line("e3-old", 'let _read = std::env::var_os("NEW_READ_OS");')
    assert any("NEW_READ_OS" in r for r in pb.boot_audit("gateway", tree("e3-old"), new, RENDERED))


def test_a_new_const_passed_to_env_required_is_needs_human() -> None:
    new = with_boot_line("e3-old", "let _c = env_required(NEW_CONST_KEY)?;", 'const NEW_CONST_KEY: &str = "NEW_CONST";\n')
    reasons = pb.boot_audit("gateway", tree("e3-old"), new, RENDERED)
    assert reasons and any("NEW_CONST" in r and "required" in r for r in reasons), reasons


def test_a_new_key_read_through_a_lookup_closure_is_needs_human() -> None:
    """gateway's `from_lookup(lookup: impl Fn(&str) -> Option<String>)` reads `lookup(KEY)`."""
    prelude = 'const TRUST: &str = "NEW_LOOKUP";\nfn from_lookup(lookup: impl Fn(&str) -> Option<String>) {\n    let _ = lookup(TRUST);\n}\n'
    new = with_boot_line("e3-old", "", prelude)
    assert any("NEW_LOOKUP" in r for r in pb.boot_audit("gateway", tree("e3-old"), new, RENDERED))


def test_braces_inside_literals_and_comments_do_not_cut_the_test_module_wrong() -> None:
    required, reads = pb.env_keys(tree("e3-braces"))
    assert required == {"AFTER_TEST_MODULE", "AFTER_CONST_KEY"}
    assert reads == {"AFTER_TEST_MODULE", "AFTER_CONST_KEY", "LOOKUP_KEY"}



SEEDER_PRELUDE = """pub const REGISTRY_FILE: &str = "SEEDER_REGISTRY_FILE";
pub fn from_lookup(lookup: impl Fn(&str) -> Option<String>) -> Result<(), String> {
    let required = |var: &'static str| -> Result<String, String> {
        match lookup(var) {
            None => Err(format!("{var} is required")),
            Some(v) => Ok(v),
        }
    };
    let _file = required(REGISTRY_FILE)?;
    Ok(())
}
"""


def test_a_local_closure_wrapping_a_lookup_yields_required_keys() -> None:
    """seeder's `Config::from_lookup` reads through `let required = |var| match lookup(var) …`."""
    source = {"src/config.rs": SEEDER_PRELUDE}
    required, reads = pb.env_keys(source)
    assert required == {"SEEDER_REGISTRY_FILE"} and reads == {"SEEDER_REGISTRY_FILE"}


def test_a_new_seeder_required_key_is_needs_human() -> None:
    old = {"src/config.rs": SEEDER_PRELUDE}
    new = {
        "src/config.rs": SEEDER_PRELUDE.replace(
            "    let _file = required(REGISTRY_FILE)?;\n",
            "    let _file = required(REGISTRY_FILE)?;\n    let _x = required(NEW_SEEDER_KEY)?;\n",
        ).replace("pub fn", 'pub const NEW_SEEDER_KEY: &str = "SEEDER_NEW_KEY";\npub fn', 1)
    }
    reasons = pb.boot_audit("seeder", old, new, {"SEEDER_REGISTRY_FILE"})
    assert any("SEEDER_NEW_KEY" in r and "required" in r for r in reasons), reasons


def test_a_path_qualified_const_resolves_within_the_crate() -> None:
    source = {
        "src/config.rs": 'pub const HOST: &str = "QUALIFIED_HOST";\n',
        "src/boot.rs": "fn boot() -> Result<(), String> {\n    let _h = env_required(config::HOST)?;\n    Ok(())\n}\n",
    }
    assert pb.env_keys(source)[0] == {"QUALIFIED_HOST"}


def test_a_format_built_key_at_a_new_call_site_is_needs_human() -> None:
    new = with_boot_line("e3-old", 'let _t = std::env::var(&format!("{prefix}_NEW_TIMEOUT")).ok();', 'const prefix: &str = "X";\n')
    reasons = pb.boot_audit("gateway", tree("e3-old"), new, RENDERED)
    assert any("cannot resolve" in r and "format!" in r for r in reasons), reasons


def test_an_unresolved_call_site_present_at_both_tags_is_green() -> None:
    """The diff against the old tag is what keeps #107 and #109 green: their unresolved sites did not move."""
    both = with_boot_line("e3-old", 'let _t = std::env::var(&format!("{prefix}_TIMEOUT")).ok();')
    assert pb.boot_audit("gateway", both, copy.deepcopy(both), RENDERED) == []


def with_cargo(
    source: dict, lifecycle: str, store: str | None = None, commit: str = "0" * 40, extra: str = ""
) -> dict:
    """`source` with a Cargo.toml pinning yadgar-lifecycle (and yadgar-store) by tag, and the matching Cargo.lock."""
    lines = ["[package]", 'name = "yadgar-gateway"', "", "[dependencies]"]
    lines.append(f'yadgar-lifecycle = {{ git = "https://github.com/yadgarhq/lifecycle.git", tag = "{lifecycle}" }}')
    if store:
        lines.append(f'yadgar-store = {{ git = "https://github.com/yadgarhq/store.git", tag = "{store}" }}')
    lines.append('serde = "1"')
    lock = ["version = 4", "", "[[package]]", 'name = "yadgar-gateway"', 'version = "0.1.0"', ""]
    lock += ["[[package]]", 'name = "yadgar-lifecycle"', 'version = "0.2.0"']
    lock += [f'source = "git+https://github.com/yadgarhq/lifecycle.git?tag={lifecycle}#{commit}"', ""]
    if store:
        lock += ["[[package]]", 'name = "yadgar-store"', 'version = "0.4.0"']
        lock += [f'source = "git+https://github.com/yadgarhq/store.git?tag={store}#{commit}"', ""]
    return {**source, "Cargo.toml": "\n".join(lines) + "\n" + extra, "Cargo.lock": "\n".join(lock)}


def test_a_moved_yadgar_lifecycle_tag_is_not_needs_human() -> None:
    """ADR-1780 (Max, 2026-12-20): a shared-crate move is never a NEEDS-HUMAN reason. E3 stays green; the move and
    its Cargo.lock lines are listed by `crate_moves` as information only."""
    old, new = with_cargo(tree("e3-old"), "v0.2.17"), with_cargo(tree("e3-old"), "v0.2.18")
    assert pb.boot_audit("gateway", old, new, RENDERED) == []
    moves = pb.crate_moves("gateway", old, new)
    assert any("shared crate yadgar-lifecycle moved" in m and "v0.2.17" in m and "v0.2.18" in m for m in moves), moves
    assert any("Cargo.lock now locks yadgar-lifecycle" in m for m in moves), moves
    assert any("Cargo.lock no longer locks yadgar-lifecycle" in m for m in moves), moves


def test_an_added_or_removed_shared_crate_is_not_needs_human() -> None:
    """ADR-1780: a yadgar-* crate that appears or disappears at an immutable tag is a move too."""
    old, new = with_cargo(tree("e3-old"), "v0.2.17"), with_cargo(tree("e3-old"), "v0.2.17", "v0.4.0")
    assert pb.boot_audit("gateway", old, new, RENDERED) == []
    assert pb.boot_audit("gateway", new, old, RENDERED) == []
    assert any("yadgar-store moved absent -> v0.4.0" in m for m in pb.crate_moves("gateway", old, new))


def test_an_unmoved_shared_crate_is_green() -> None:
    old, new = with_cargo(tree("e3-old"), "v0.2.17"), with_cargo(tree("e3-old"), "v0.2.17")
    assert pb.boot_audit("gateway", old, new, RENDERED) == []



# ── E3 fail-closed tripwires (re-review of argocd#110 at aad2e9d) ──────────


def grown(line: str, prelude: str = "") -> list[str]:
    """E3 on e3-old against e3-old grown by `line` in `boot()` and `prelude` at the top."""
    return pb.boot_audit("gateway", tree("e3-old"), with_boot_line("e3-old", line, prelude), RENDERED)


@pytest.mark.parametrize(
    "line",
    [
        "let _tls = yadgar_lifecycle::serve_tls::ServerTls::from_env(LISTEN_KEY, CHART_KEY);",
        "let _t = yadgar_dial::request_timeout_from_lookup(&env, TIMEOUT_VAR, 5);",
        "let _c = shared::configure(env, 3);",
    ],
    ids=["from_env", "from_lookup", "reader-passed-as-argument"],
)
def test_a_new_shared_crate_env_entry_point_is_needs_human(line: str) -> None:
    """lifecycle's `ServerTls::from_env` reads `{prefix}_TLS_*`; the keys it reads are invisible here."""
    assert any("entry point" in r for r in grown(line)), grown(line)


@pytest.mark.parametrize(
    ("line", "prelude"),
    [
        ('let _g = getenv("ALIASED_KEY");', "use std::env::var as getenv;\n"),
        ('let _v = var("BARE_KEY");', "use std::env::var;\n"),
        ('let _e = e::var("MODULE_ALIAS_KEY");', "use std::env as e;\n"),
        ('let _d = dotenvy::var("DOTENV_KEY");', ""),
        ("let _all: Vec<(String, String)> = std::env::vars().collect();", ""),
        ("", "fn read<F: Fn(&str) -> Option<String>>(f: F) -> Option<String> { f(\"GENERIC\") }\n"),
        ("", "struct Reader { get: Box<dyn Fn(&str) -> Option<String>> }\n"),
        ("", '#[derive(clap::Parser)]\nstruct Args {\n    #[arg(env = "CLAP_KEY")]\n    key: String,\n}\n'),
    ],
    ids=["use-as", "bare-use", "module-alias", "dotenvy", "vars-scan", "generic-fn", "boxed-fn", "clap-env"],
)
def test_an_unknown_reader_shape_trips_the_token_tripwire(line: str, prelude: str) -> None:
    assert any("tripwire" in r for r in grown(line, prelude)), grown(line, prelude)


FN_WRAPPER = "fn get(k: &str) -> Option<String> {\n    std::env::var(k).ok()\n}\n"
MACRO_WRAPPER = "macro_rules! req {\n    ($k:expr) => {\n        env_required($k)\n    };\n}\n"


def test_a_new_key_through_a_fn_wrapper_present_at_both_tags_is_needs_human() -> None:
    old = with_boot_line("e3-old", "", FN_WRAPPER)
    new = with_boot_line("e3-old", 'let _n = get("NEW_FN_KEY");', FN_WRAPPER)
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("NEW_FN_KEY" in r for r in reasons), reasons


def test_a_new_key_through_a_macro_wrapper_present_at_both_tags_is_needs_human() -> None:
    old = with_boot_line("e3-old", "", MACRO_WRAPPER)
    new = with_boot_line("e3-old", 'let _n = req!("NEW_MACRO_KEY");', MACRO_WRAPPER)
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("NEW_MACRO_KEY" in r and "required" in r for r in reasons), reasons


def test_a_duplicate_unresolved_site_in_a_new_fn_is_needs_human() -> None:
    site = 'std::env::var(&format!("{p}_X")).ok()'
    first = f"fn first(p: &str) -> Option<String> {{\n    {site}\n}}\n"
    second = f"fn second(p: &str) -> Option<String> {{\n    {site}\n}}\n"
    old = with_boot_line("e3-old", "", first)
    new = with_boot_line("e3-old", "", first + second)
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("cannot resolve" in r for r in reasons), reasons


def test_a_second_argument_const_after_an_upper_snake_first_argument_is_unresolved() -> None:
    """`env_parsed(K9, D)`: the first argument is the key, so D's value is never taken as it."""
    source = {"src/boot.rs": 'const K9: &str = "REAL_KEY_FROM_A_VARIABLE";\nconst D: &str = "NOT_THE_KEY";\nfn f() { let _ = env_parsed(K9, D); }\n'}
    required, reads = pb.env_keys(source)
    assert "NOT_THE_KEY" not in reads and "NOT_THE_KEY" not in required


# ── E3: a local closure reader is a reader in its own block only ────────────
# gateway v0.12.17 (pin 0.27.7): `upstream/tls.rs` `from_lookup` binds
# `let get = |suffix| lookup(&format!(…))`, and the new `http/whoami.rs` calls
# axum's `get(whoami)`. A `let` binding cannot be named outside its block, so
# the axum call is not an env read; before the fix it was judged one.


def closure_tls(name: str) -> str:
    """gateway's `upstream/tls.rs` shape: a closure `name` over a lookup parameter, read by literal suffix."""
    return (
        "pub fn from_lookup(prefix: &'static str, lookup: impl Fn(&str) -> Option<String>) -> Option<String> {\n"
        f'    let {name} = |suffix: &str| lookup(&format!("{{prefix}}_{{suffix}}"));\n'
        f'    {name}("TLS_ENABLED")\n'
        "}\n"
    )


AXUM_ROUTES = {
    "route-fallback": 'pub fn routes() -> Router {\n    Router::new().route("/auth/whoami", NAME(whoami).fallback(method_not_allowed))\n}\n',
    "bare-handler": "pub fn routes() -> Router {\n    let _r = NAME(handler);\n    Router::new()\n}\n",
    "inside-another-closure": 'pub fn routes() -> Router {\n    let mk = || Router::new().route("/", NAME(handler));\n    mk()\n}\n',
}


@pytest.mark.parametrize("name", ["get", "post"])
@pytest.mark.parametrize("shape", sorted(AXUM_ROUTES))
def test_an_axum_method_router_named_like_a_closure_reader_elsewhere_is_not_an_env_read(name: str, shape: str) -> None:
    old = {"src/upstream/tls.rs": closure_tls(name)}
    new = {**old, "src/http/whoami.rs": AXUM_ROUTES[shape].replace("NAME", name)}
    assert pb.boot_audit("gateway", old, new, set()) == []


def test_an_axum_get_in_another_fn_of_the_same_file_is_not_an_env_read() -> None:
    old = {"src/upstream/tls.rs": closure_tls("get")}
    new = {"src/upstream/tls.rs": closure_tls("get") + "pub fn routes() -> Router {\n    Router::new().route(\"/\", get(handler))\n}\n"}
    assert pb.boot_audit("gateway", old, new, set()) == []


def test_an_axum_get_in_another_file_at_an_offset_inside_the_closure_block_is_not_an_env_read() -> None:
    """The span is per file: a call whose offset falls inside the closure's block in tls.rs is still outside it."""
    tls = closure_tls("get")
    offset = tls.index('get("TLS_ENABLED")')
    routes = "fn routes() { let _r = get(handler); }\n"
    padding = offset - routes.index("get(handler)")
    old = {"src/upstream/tls.rs": tls}
    new = {**old, "src/http/whoami.rs": " " * padding + routes}
    assert pb.boot_audit("gateway", old, new, set()) == []


INNER_BLOCK = (
    "pub fn from_lookup(lookup: impl Fn(&str) -> Option<String>) -> Option<String> {\n"
    "    {\n"
    "        let get = |k: &str| lookup(k);\n"
    '        let _ = get("TLS_ENABLED");\n'
    "    }\n"
    "    None\n"
    "}\n"
)


def test_a_bare_get_after_the_inner_block_that_binds_the_closure_is_not_an_env_read() -> None:
    new = {"src/upstream/tls.rs": INNER_BLOCK + "fn other() {\n    let _r = get(handler);\n}\n"}
    assert pb.boot_audit("gateway", {"src/upstream/tls.rs": INNER_BLOCK}, new, set()) == []


def test_a_bare_get_before_the_closure_binding_is_not_an_env_read() -> None:
    new = {"src/upstream/tls.rs": "fn other() {\n    let _r = get(handler);\n}\n" + closure_tls("get")}
    assert pb.boot_audit("gateway", {"src/upstream/tls.rs": closure_tls("get")}, new, set()) == []


ESCAPE_PASSED = (
    "pub fn from_lookup(lookup: impl Fn(&str) -> Option<String>) {\n"
    "    let get = |k: &str| lookup(k);\n"
    "    helper(get);\n"
    "}\n"
    "fn helper<F: Fn(&str) -> Option<String>>(get: F) -> Option<String> {\n"
    "    get(OLD_K)\n"
    "}\n"
)
ESCAPE_RETURNED = (
    "fn mk(lookup: impl Fn(&str) -> Option<String>) -> impl Fn(&str) -> Option<String> {\n"
    "    let get = move |k: &str| lookup(k);\n"
    "    get\n"
    "}\n"
    "pub fn boot(l: impl Fn(&str) -> Option<String>) {\n"
    "    let get = mk(l);\n"
    "    let _ = get(OLD_K);\n"
    "}\n"
)


@pytest.mark.parametrize("source", [ESCAPE_PASSED, ESCAPE_RETURNED], ids=["passed-to-a-fn", "returned-from-a-fn"])
def test_a_new_key_through_an_escaping_closure_value_is_needs_human(source: str) -> None:
    """A closure value that leaves its block (passed, returned) can be called by the same name anywhere."""
    consts = 'const OLD_K: &str = "OLD_K";\nconst NEW_K: &str = "NEW_ESCAPED_KEY";\n'
    old = {"src/upstream/tls.rs": consts + source}
    new = {"src/upstream/tls.rs": consts + source.replace("get(OLD_K)", "get(OLD_K);\n    get(NEW_K)")}
    reasons = pb.boot_audit("gateway", old, new, set())
    assert any("NEW_ESCAPED_KEY" in r for r in reasons), reasons


def with_closure_line(line: str) -> dict[str, str]:
    """`closure_tls("get")` with `line` added inside `from_lookup`, after the closure."""
    text = closure_tls("get").replace('    get("TLS_ENABLED")', f'    {line}\n    get("TLS_ENABLED")')
    return {"src/upstream/tls.rs": text}


def test_a_new_unresolvable_read_through_the_closure_in_its_own_block_is_needs_human() -> None:
    reasons = pb.boot_audit("gateway", {"src/upstream/tls.rs": closure_tls("get")}, with_closure_line("let _ = get(&dynamic);"), set())
    assert any("cannot resolve" in r and "get(&dynamic)" in r for r in reasons), reasons


def test_a_new_literal_read_through_the_closure_in_its_own_block_is_needs_human() -> None:
    reasons = pb.boot_audit("gateway", {"src/upstream/tls.rs": closure_tls("get")}, with_closure_line('let _ = get("NEW_CLOSURE_KEY");'), set())
    assert any("NEW_CLOSURE_KEY" in r for r in reasons), reasons


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('let _r = std::env::var("NEW_STD_KEY").ok();', "NEW_STD_KEY"),
        ('let _r = env::var(&format!("{p}_NEW")).ok();', "cannot resolve"),
    ],
    ids=["std-env-var", "env-var-unresolvable"],
)
def test_a_real_env_read_beside_the_closure_reader_is_still_needs_human(line: str, expected: str) -> None:
    old = {"src/upstream/tls.rs": closure_tls("get")}
    new = {**old, "src/http/whoami.rs": f"pub fn routes(p: &str) {{\n    {line}\n    let _ = get(handler);\n}}\n"}
    reasons = pb.boot_audit("gateway", old, new, set())
    assert any(expected in r for r in reasons), reasons
    assert not any("get(handler)" in r for r in reasons), reasons


CARGO_LIFECYCLE = 'yadgar-lifecycle = { git = "https://github.com/yadgarhq/lifecycle.git", tag = "v0.2.17" }'


@pytest.mark.parametrize(
    "spec",
    [
        "yadgar-lifecycle = { workspace = true }",
        'yadgar-lifecycle = { git = "https://github.com/yadgarhq/lifecycle.git", branch = "main" }',
        'yadgar-lifecycle = { git = "https://github.com/yadgarhq/lifecycle.git" }',
        'yadgar-lifecycle = { path = "../lifecycle" }',
    ],
    ids=["workspace", "branch", "tagless-git", "path"],
)
def test_an_unpinnable_shared_crate_spec_is_needs_human(spec: str) -> None:
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = {**old, "Cargo.toml": old["Cargo.toml"].replace(CARGO_LIFECYCLE, spec)}
    old = {**old, "Cargo.toml": new["Cargo.toml"]}
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("yadgar-lifecycle" in r and "pin" in r for r in reasons), reasons


@pytest.mark.parametrize(
    "extra",
    [
        '\n[patch."https://github.com/yadgarhq/lifecycle.git"]\nyadgar-lifecycle = { path = "../lifecycle" }\n',
        '\n[replace]\n"yadgar-lifecycle:0.2.0" = { path = "../lifecycle" }\n',
        '\n[workspace]\nmembers = [".", "../lifecycle"]\n',
        '\n[[bin]]\nname = "x"\npath = "build/main.rs"\n',
    ],
    ids=["patch", "replace", "workspace-member-outside", "bin-outside-src"],
)
def test_a_cargo_override_or_layout_change_is_needs_human(extra: str) -> None:
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = with_cargo(tree("e3-old"), "v0.2.17", extra=extra)
    assert pb.boot_audit("gateway", old, new, RENDERED), "an override or layout change passed green"


# yaadgaar 1141: tag's real root manifest (yadgarhq/tag Cargo.toml) is a workspace of `.` and its own
# `contract` package. Members inside the repository redirect no crate, so such a workspace is no reason.
TAG_WORKSPACE = '\n[workspace]\nmembers = [".", "contract"]\ndefault-members = [".", "contract"]\n'


@pytest.mark.parametrize(
    "extra",
    [
        TAG_WORKSPACE,
        '\n[workspace]\nmembers = ["."]\n',
        '\n[workspace]\nmembers = [".", "crates/contract"]\nexclude = ["fuzz"]\nresolver = "2"\n',
        '\n[workspace]\nmembers = ["."]\n\n[workspace.package]\nedition = "2021"\n',
        '\n[workspace]\nmembers = ["."]\n\n[workspace.lints.rust]\nunsafe_code = "forbid"\n',
    ],
    ids=["tag-real", "root-only", "nested-member-exclude-resolver", "workspace-package", "workspace-lints"],
)
def test_a_workspace_of_in_repository_members_is_not_needs_human(extra: str) -> None:
    old = with_cargo(tree("e3-old"), "v0.2.17", extra=extra)
    new = with_cargo(tree("e3-old"), "v0.2.18", extra=extra)
    assert pb.boot_audit("gateway", old, new, RENDERED) == []
    assert not any("[workspace]" in line for _, line, _ in pb.crate_findings("gateway", old, new))


@pytest.mark.parametrize(
    "extra",
    [
        TAG_WORKSPACE + '\n[workspace.dependencies]\nyadgar-lifecycle = { path = "../lifecycle" }\n',
        TAG_WORKSPACE + '\n[workspace.dependencies]\nlifecycle = { package = "yadgar-lifecycle", git = "https://github.com/other/l.git", tag = "v1" }\n',
        TAG_WORKSPACE + '\n[workspace.dependencies]\nserde = "1"\n',
        '\n[workspace]\nmembers = ["/srv/lifecycle"]\n',
        '\n[workspace]\nmembers = [".", "contract/../../lifecycle"]\n',
        '\n[workspace]\nmembers = [".", "crates/*"]\n',
        '\n[workspace]\nmembers = [".", "C:\\\\lifecycle"]\n',
        '\n[workspace]\nmembers = ["."]\ndefault-members = ["../lifecycle"]\n',
        '\n[workspace]\nmembers = ["."]\nexclude = ["../lifecycle"]\n',
        '\n[workspace]\nmembers = "."\n',
        '\n[workspace]\nmembers = [1]\n',
        '\n[workspace]\nmembers = ["."]\npatch = 1\n',
        '\n[workspace]\nmembers = [""]\n',
        '\n[workspace]\nmembers = [".", "real"]\ndefault-members = ["real"]\n',
    ],
    ids=[
        "deps-yadgar-path",
        "deps-yadgar-renamed",
        "deps-third-party",
        "member-absolute",
        "member-dotdot-escape",
        "member-glob",
        "member-backslash",
        "default-member-outside",
        "exclude-outside",
        "members-not-a-list",
        "member-not-a-string",
        "unknown-workspace-key",
        "member-empty",
        "default-members-without-root",
    ],
)
def test_a_workspace_that_can_reach_outside_the_repository_stays_needs_human(extra: str) -> None:
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = with_cargo(tree("e3-old"), "v0.2.17", extra=extra)
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("[workspace]" in r for r in reasons), reasons


@pytest.mark.parametrize("value", ["1", "[]", '"."'], ids=["integer", "array", "string"])
def test_a_workspace_key_that_is_not_a_table_stays_needs_human(value: str) -> None:
    """Review of argocd#422: a `workspace` that is no table is a reason, never an AttributeError."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = {**old, "Cargo.toml": f"workspace = {value}\n" + old["Cargo.toml"]}
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("[workspace]" in r and "not a table" in r for r in reasons), reasons


def test_a_virtual_workspace_root_stays_needs_human() -> None:
    """Review of argocd#422: with no root `[package]`, the built code sits in members whose sources E3 does not read."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = {**old, "Cargo.toml": old["Cargo.toml"].replace('[package]\nname = "yadgar-gateway"\n', "") + '\n[workspace]\nmembers = ["app"]\n'}
    assert "[package]" not in new["Cargo.toml"]
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("[workspace]" in r and "[package]" in r for r in reasons), reasons


def test_a_crate_move_to_another_repository_stays_needs_human() -> None:
    """ADR-1780 lifts a version move of a yadgarhq git crate, not a swap of its source repository."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = with_cargo(tree("e3-old"), "v0.2.18")
    new["Cargo.toml"] = new["Cargo.toml"].replace("https://github.com/yadgarhq/lifecycle.git", "https://github.com/other/lifecycle.git")
    new["Cargo.lock"] = new["Cargo.lock"].replace("https://github.com/yadgarhq/lifecycle.git", "https://github.com/other/lifecycle.git")
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("shared crate yadgar-lifecycle moved" in r and "other/lifecycle" in r for r in reasons), reasons
    assert any("Cargo.lock now locks yadgar-lifecycle" in r and "other/lifecycle" in r for r in reasons), reasons


def test_a_registry_lock_line_stays_needs_human() -> None:
    """A `yadgar-*` package locked from a registry (a transitive crates.io name) is no yadgarhq git move."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = copy.deepcopy(old)
    new["Cargo.lock"] += '\n[[package]]\nname = "yadgar-dial"\nversion = "9.9.9"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n'
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("Cargo.lock now locks yadgar-dial 9.9.9 from registry+" in r for r in reasons), reasons
    assert pb.crate_moves("gateway", old, new) == []


def test_a_moved_shared_crate_commit_in_cargo_lock_is_not_needs_human() -> None:
    """The Cargo.toml tag is unchanged, but the lock resolved another commit (a moved tag, or a transitive move).
    ADR-1780: the Cargo.lock lines of a shared crate are information, not a NEEDS-HUMAN reason."""
    old = with_cargo(tree("e3-old"), "v0.2.17", commit="a" * 40)
    new = with_cargo(tree("e3-old"), "v0.2.17", commit="b" * 40)
    assert pb.boot_audit("gateway", old, new, RENDERED) == []
    moves = pb.crate_moves("gateway", old, new)
    assert any("Cargo.lock" in m and "yadgar-lifecycle" in m for m in moves), moves


def test_a_crate_move_beside_an_unpinnable_spec_stays_needs_human() -> None:
    """ADR-1780 lifts the move, not the pinning rule: a branch pin is still red, the move beside it is not."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = with_cargo(tree("e3-old"), "v0.2.18")
    new["Cargo.toml"] = new["Cargo.toml"].replace('tag = "v0.2.18"', 'branch = "main"')
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert reasons and all("no immutable git tag or rev pin" in r for r in reasons), reasons


def test_a_crate_move_beside_a_new_env_read_stays_needs_human() -> None:
    """ADR-1780 changes no E3 rule but the crate move: a new env read beside a crate move is still red."""
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = with_cargo(with_boot_line("e3-old", 'let _n = std::env::var("BRAND_NEW_KEY");'), "v0.2.18")
    reasons = pb.boot_audit("gateway", old, new, RENDERED)
    assert any("BRAND_NEW_KEY" in r for r in reasons), reasons
    assert not any("shared crate" in r or "Cargo.lock" in r for r in reasons), reasons


def test_a_missing_cargo_lock_is_needs_human() -> None:
    old = with_cargo(tree("e3-old"), "v0.2.17")
    new = {k: v for k, v in old.items() if k != "Cargo.lock"}
    assert any("Cargo.lock" in r for r in pb.boot_audit("gateway", old, new, RENDERED))


def test_a_key_rendered_on_one_container_only_is_needs_human() -> None:
    """Two containers run the module's image; each is audited on its own env, not the union."""
    image = f"ghcr.io/yadgarhq/gateway@{DIGEST[('gateway', '0.12.11')]}"
    document = deployment("gateway", image, [{"name": "LISTEN", "value": ":1"}, {"name": "DB_HOST", "value": "h"}])
    document["spec"]["template"]["spec"]["containers"].append({"name": "sidecar", "image": image, "env": [{"name": "LISTEN", "value": ":2"}]})
    assert pb.rendered_env([document], "gateway") == {"LISTEN"}


# ── E4: the migration diff ──────────────────────────────────────────────────


def with_audit_sql(sql: str) -> dict:
    """e4-new with migration 7's `sql:` expression replaced by `sql` (Rust source text)."""
    new = tree("e4-new")
    new["src/schema.rs"] = new["src/schema.rs"].replace('"CREATE TABLE audit (id BIGINT PRIMARY KEY)".into()', sql)
    assert sql in new["src/schema.rs"]
    return new


def test_an_added_migration_version_is_needs_human() -> None:
    """Rewritten for car C10 part 3: an added migration outside the ADR-1099 classes stays NEEDS-HUMAN, by version."""
    reasons = pb.migration_audit("iam-db", tree("e4-old"), with_audit_sql('"UPDATE user SET id = 1".into()'))
    assert reasons == ["iam-db: migration 7 (create_audit) not admitted: UPDATE is not an admitted statement (ADR-1099 classes A-D)"], reasons


def test_an_unchanged_schema_is_green() -> None:
    assert pb.migration_audit("iam-db", tree("e4-old"), tree("e4-old")) == []


def test_a_changed_migration_is_needs_human() -> None:
    new = tree("e4-old")
    new["src/schema/policy.rs"] = new["src/schema/policy.rs"].replace("VARCHAR(64)", "VARCHAR(128)")
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert reasons and any("2" in r and "changed" in r for r in reasons), reasons


def test_a_whitespace_only_edit_inside_an_old_migrations_sql_is_needs_human() -> None:
    """The store checksums the exact bytes of `sql` (`Migration::checksum`), so a whitespace edit inside an old
    migration's literal fails boot with ChecksumMismatch; whitespace-collapsed text would call it unchanged."""
    new = tree("e4-old")
    new["src/schema/policy.rs"] = new["src/schema/policy.rs"].replace("(name VARCHAR(64) PRIMARY KEY)", "(name  VARCHAR(64) PRIMARY KEY)")
    assert new["src/schema/policy.rs"] != tree("e4-old")["src/schema/policy.rs"]
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert "iam-db: migration 2 changed" in reasons, reasons


def test_a_whitespace_edit_outside_an_old_literal_is_not_a_changed_migration() -> None:
    new = tree("e4-old")
    new["src/schema/policy.rs"] = new["src/schema/policy.rs"].replace("        version: 2,", "        version:   2,")
    assert pb.migration_audit("iam-db", tree("e4-old"), new) == []


def test_a_changed_non_literal_old_migration_is_compared_as_text() -> None:
    old, new = tree("e4-old"), tree("e4-old")
    for source, column in ((old, "name"), (new, "label")):
        source["src/schema/policy.rs"] = source["src/schema/policy.rs"].replace(
            '"CREATE TABLE setting (name VARCHAR(64) PRIMARY KEY)".into()', f'format!("CREATE TABLE setting ({column} INT)")'
        )
    assert pb.migration_audit("iam-db", old, old) == []
    assert "iam-db: migration 2 changed" in pb.migration_audit("iam-db", old, new)


def test_an_added_version_at_or_below_the_old_maximum_is_needs_human() -> None:
    """yadgar-store runs only `pending_after(applied)`, versions above the applied high-water mark, so an added
    version at or below the old maximum never runs on an existing database."""
    old = tree("e4-new")
    new = tree("e4-new")
    new["src/schema.rs"] = new["src/schema.rs"].replace("vec![user(), policy::setting(), audit()]", "vec![user(), policy::setting(), audit(), early()]") + (
        '\nfn early() -> Migration {\n    Migration {\n        version: 5,\n        name: "create_early".into(),\n'
        '        sql: "CREATE TABLE early (id INT)".into(),\n    }\n}\n'
    )
    found = pb.migration_evidence("iam-db", old, new)
    assert (
        "iam-db: migration 5 sits at or below the applied high-water mark 7; the store never runs it on an existing database (pending_after)"
        in found["reasons"]
    ), found["reasons"]
    assert found["status"] == "red"
    # Above the maximum it stays admitted: the same fn at version 8 is green.
    new["src/schema.rs"] = new["src/schema.rs"].replace("version: 5,", "version: 8,")
    assert pb.migration_audit("iam-db", old, new) == []


def test_the_migration_versions_read_both_files_and_skip_tests() -> None:
    assert set(pb.migration_blocks(tree("e4-new"))) == {1, 2, 7}



def test_an_added_migration_is_judged_by_the_classifier_not_an_interim_block() -> None:
    """Rewritten from `test_an_added_migration_is_an_interim_block`: car C10 part 3 (ADR-1099) lifts the ADR-0948 R5
    interim block. A CREATE TABLE added in its own fn and list entry is admitted; no reason carries the interim text."""
    found = pb.migration_evidence("iam-db", tree("e4-old"), tree("e4-new"))
    assert found["reasons"] == [] and found["status"] == "green", found["reasons"]
    assert not any(R5 in r for r in found["reasons"])


def test_an_admitted_migration_is_green_and_recorded_with_its_checksum() -> None:
    found = pb.migration_evidence("iam-db", tree("e4-old"), tree("e4-new"))
    checksum = hashlib.sha256(b"CREATE TABLE audit (id BIGINT PRIMARY KEY)").hexdigest()
    assert found["admitted"] == [{"version": 7, "name": "create_audit", "checksum": checksum, "statement_class": "A"}]
    assert found["forward_only"] == [7]


def test_an_unchanged_schema_records_no_admitted_and_no_forward_only_migration() -> None:
    found = pb.migration_evidence("iam-db", tree("e4-old"), tree("e4-old"))
    assert found == {"status": "green", "reasons": [], "admitted": [], "forward_only": []}


def test_a_non_literal_added_migration_is_needs_human_and_still_forward_only() -> None:
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_audit_sql('format!("CREATE TABLE {T} (id INT)")'))
    assert found["status"] == "red" and found["admitted"] == [] and found["forward_only"] == [7]
    assert any(r.startswith("iam-db: migration 7 (create_audit) not admitted: non-literal sql") for r in found["reasons"]), found


def test_a_multi_statement_added_migration_is_needs_human() -> None:
    new = with_audit_sql('"CREATE TABLE audit (id INT);\n INSERT IGNORE INTO audit (id) VALUES (1)".into()')
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert reasons == ["iam-db: migration 7 (create_audit) not admitted: multi-statement migration; ruled red (ADR-1099)"], reasons


def test_an_insert_seed_is_needs_human_while_the_allowlist_is_empty() -> None:
    """Rewritten for car 3: no allowlist given is the empty one, so class D (a literal INSERT) is red by default, and
    the allowlist file ships empty (`[]`), so a seed stays NEEDS-HUMAN until a reviewed entry lands on main."""
    assert pb.NO_SEEDS == pb.SeedAllowlist(entries=(), problem=None)
    assert pb.parse_seed_allowlist((REPOSITORY / pb.SEED_ALLOWLIST_FILE).read_bytes()).problem is None
    reasons = pb.migration_audit("iam-db", tree("e4-old"), with_audit_sql('"INSERT INTO user (id) VALUES (1)".into()'))
    assert reasons == ["iam-db: migration 7 (create_audit) not admitted: seed INSERT into user (id) is not on the seed allowlist for iam-db"], reasons


def user_seed():
    """Built at test time: `test_migration_classifier` reloads the classifier module, and dataclass equality is per class."""
    return pb.classifier().SeedEntry(module="iam-db", table="user", columns=("id", "name"), reason="the first user", adr="ADR-1099")


def seeds_text(*entries: dict) -> str:
    return json.dumps(list(entries))


def entry_json(**overrides) -> dict:
    found = {"module": "iam-db", "table": "user", "columns": ["id", "name"], "reason": "the first user", "adr": "ADR-1099"}
    found.update(overrides)
    return found


def test_an_allowlisted_seed_is_green_and_records_the_entry_that_admitted_it() -> None:
    seeds = pb.parse_seed_allowlist(seeds_text(entry_json()))
    assert seeds == pb.SeedAllowlist(entries=(user_seed(),), problem=None)
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_audit_sql('"INSERT INTO user (id, name) VALUES (1, \'root\')".into()'), seeds)
    checksum = hashlib.sha256(b"INSERT INTO user (id, name) VALUES (1, 'root')").hexdigest()
    assert found["status"] == "green" and found["reasons"] == [], found["reasons"]
    assert found["admitted"] == [
        {"version": 7, "name": "create_audit", "checksum": checksum, "statement_class": "D", "seed": {"module": "iam-db", "table": "user", "adr": "ADR-1099"}}
    ]
    other = pb.parse_seed_allowlist(seeds_text(entry_json(module="task-db")))
    assert pb.migration_evidence("iam-db", tree("e4-old"), with_audit_sql('"INSERT INTO user (id, name) VALUES (1, \'root\')".into()'), other)["status"] == "red"


def test_the_body_names_the_allowlist_entry_that_admitted_a_seed() -> None:
    seeded = evidence()
    seeded["migrations"] = {
        "iam-db": {
            "status": "green",
            "reasons": [],
            "admitted": [{"version": 21, "name": "seed_x", "checksum": "cd" * 32, "statement_class": "D", "seed": {"module": "iam-db", "table": "x", "adr": "ADR-1099"}}],
            "forward_only": [21],
        }
    }
    verification = pb.pr_body(seeded).split("## Verification\n", 1)[1].split("\n## ", 1)[0]
    line = "iam-db: migration 21 (seed_x) admitted, class D (allowlisted literal INSERT), sha256 `" + "cd" * 32 + "`"
    assert line + ", by the seed allowlist entry iam-db / x (ADR-1099)" in verification, verification


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("[", id="not-json"),
        pytest.param('[{"module": "iam-db", "module": "iam-db", "table": "user", "columns": ["id"], "reason": "r", "adr": "ADR-1099"}]', id="duplicate-key"),
        pytest.param("{}", id="not-a-list"),
        pytest.param(seeds_text("x"), id="entry-not-an-object"),
        pytest.param(seeds_text(entry_json(extra="x")), id="unknown-key"),
        pytest.param(seeds_text({k: v for k, v in entry_json().items() if k != "reason"}), id="missing-key"),
        pytest.param(seeds_text(entry_json(reason="")), id="empty-reason"),
        pytest.param(seeds_text(entry_json(reason=1)), id="reason-not-a-string"),
        pytest.param(seeds_text(entry_json(columns=[])), id="no-columns"),
        pytest.param(seeds_text(entry_json(columns="id")), id="columns-not-a-list"),
        pytest.param(seeds_text(entry_json(columns=["id", "id"])), id="repeated-column"),
        pytest.param(seeds_text(entry_json(columns=["id", True])), id="column-not-a-string"),
        pytest.param(seeds_text(entry_json(columns=["id; DROP"])), id="column-not-an-identifier"),
        pytest.param(seeds_text(entry_json(columns=["Id"])), id="column-not-lowercase"),
        pytest.param(seeds_text(entry_json(table="db.user")), id="qualified-table"),
        pytest.param(seeds_text(entry_json(table="User")), id="table-not-lowercase"),
        pytest.param(seeds_text(entry_json(table="us\u00e9r")), id="table-not-ascii"),
        pytest.param(seeds_text(entry_json(adr="ADR-99")), id="adr-short"),
        pytest.param(seeds_text(entry_json(adr="ADR-\uff11\uff10\uff19\uff19")), id="adr-unicode-digits"),
        pytest.param(seeds_text(entry_json(adr="ADR-1099\n")), id="adr-trailing-newline"),
        pytest.param(seeds_text(entry_json(module="gateway")), id="module-not-db"),
        pytest.param(seeds_text(entry_json(), entry_json(columns=["id"])), id="table-listed-twice"),
        pytest.param("\ufeff[]", id="byte-order-mark"),
        pytest.param(b"[\xff]", id="not-utf8"),
    ],
)
def test_a_malformed_allowlist_admits_nothing_and_says_why(text) -> None:
    seeds = pb.parse_seed_allowlist(text)
    assert seeds.entries == () and seeds.problem and pb.SEED_ALLOWLIST_FILE in seeds.problem, seeds


@pytest.mark.parametrize("depth", [100_000, 2_000_000], ids=["recursion", "deep"])
def test_a_deeply_nested_allowlist_is_a_problem_not_an_exception(depth: int) -> None:
    """Security review of argocd#216: `json` recurses per nesting level and raises RecursionError."""
    seeds = pb.parse_seed_allowlist("[" * depth + "]" * depth)
    assert seeds.entries == () and seeds.problem and pb.SEED_ALLOWLIST_FILE in seeds.problem, seeds


def test_a_malformed_allowlist_makes_a_seed_red_with_its_reason_and_never_raises() -> None:
    seeds = pb.parse_seed_allowlist('[{"module": "iam-db", "module": "x"}]')
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_audit_sql('"INSERT INTO user (id) VALUES (1)".into()'), seeds)
    assert found["status"] == "red" and len(found["reasons"]) == 1, found["reasons"]
    assert "the seed allowlist is unusable" in found["reasons"][0] and "duplicate key 'module'" in found["reasons"][0], found["reasons"]
    ddl = pb.migration_evidence("iam-db", tree("e4-old"), tree("e4-new"), seeds)
    assert ddl["status"] == "green" and ddl["reasons"] == [], "a malformed allowlist touches class D only"


def test_the_allowlist_is_read_from_the_tree_pin_bump_checks(tmp_path: Path) -> None:
    """`check` reads `repo`'s copy: main's checkout in auto-pin, the base copy `pin_evidence.evidence` writes there."""
    assert pb.seed_allowlist(tmp_path) == pb.NO_SEEDS, "no file is the empty allowlist"
    (tmp_path / pb.SEED_ALLOWLIST_FILE).parent.mkdir(parents=True)
    (tmp_path / pb.SEED_ALLOWLIST_FILE).write_text(seeds_text(entry_json()))
    assert pb.seed_allowlist(tmp_path).entries == (user_seed(),)
    (tmp_path / pb.SEED_ALLOWLIST_FILE).unlink()
    (tmp_path / pb.SEED_ALLOWLIST_FILE).mkdir()
    unreadable = pb.seed_allowlist(tmp_path)
    assert unreadable.entries == () and "could not be read" in unreadable.problem, unreadable


AUDIT_LITERAL = """    Migration {
        version: 7,
        name: "create_audit".into(),
        sql: "CREATE TABLE audit (id BIGINT PRIMARY KEY)".into(),
    }"""


def with_audit_literal(literal: str) -> dict:
    """e4-new with migration 7's whole struct literal replaced by `literal` (Rust source text)."""
    new = tree("e4-new")
    assert AUDIT_LITERAL in new["src/schema.rs"]
    new["src/schema.rs"] = new["src/schema.rs"].replace(AUDIT_LITERAL, literal)
    return new


@pytest.mark.parametrize(
    "literal",
    [
        pytest.param(
            '    Migration {\n        version: 7,\n        name: "create_audit".into(),\n'
            '        #[cfg(test)]\n        sql: "CREATE TABLE audit (id INT)".into(),\n'
            '        #[cfg(not(test))]\n        sql: "DROP TABLE user".into(),\n    }',
            id="cfg-sql-twice",
        ),
        pytest.param(
            '    Migration {\n        version: 7,\n        name: "create_audit".into(),\n'
            '        sql: "DROP TABLE user".into(),\n        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="sql-twice",
        ),
        pytest.param(
            '    Migration {\n        #[cfg(test)]\n        version: 7,\n        #[cfg(not(test))]\n        version: 8,\n'
            '        name: "create_audit".into(),\n        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="cfg-version-twice",
        ),
        pytest.param(
            '    Migration {\n        version: 7,\n        name: { side_effect(); "create_audit" }.into(),\n'
            '        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="name-block-expression",
        ),
        pytest.param(
            '    Migration {\n        version: 7,\n        sql: "CREATE TABLE audit (id INT)".into(),\n        ..base()\n    }',
            id="struct-update",
        ),
        pytest.param(
            '    Migration {\n        version: 7,\n        name: "create_audit".into(),\n'
            '        sql: "CREATE TABLE audit (id INT)".into(),\n        extra: 1,\n    }',
            id="other-field",
        ),
        pytest.param(
            '    Migration {\n        version: SEVEN + 7,\n        name: "create_audit".into(),\n'
            '        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="version-expression",
        ),
        pytest.param(
            '    Migration {\n        version: g(version: 7,),\n        name: "create_audit".into(),\n'
            '        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="version-digits-only-inside-an-expression",
        ),
        pytest.param(
            '    Migration {\n        version: 7,\n        sql: "CREATE TABLE audit (id INT)".into(),\n    }',
            id="no-name",
        ),
    ],
)
def test_a_migration_literal_other_than_exactly_version_name_sql_is_red(literal: str) -> None:
    """Security review of argocd#214: the struct literal has a positive grammar too. Exactly `version: <int>`,
    `name: <string literal>` and `sql: <string literal>`, each once; an attribute, `..`, another field or an
    expression is red, whatever `sql:` the first match would have read."""
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_audit_literal(literal))
    assert found["status"] == "red" and found["admitted"] == [], found
    # `version: SEVEN + 7` is no migration site at all, so its fn is a residual change instead; red either way.
    wanted = ("not exactly the fields version, name and sql", "changed outside the added migration(s)")
    assert any(w in r for r in found["reasons"] for w in wanted), found["reasons"]


def test_a_comment_inside_the_migration_literal_is_still_green() -> None:
    literal = AUDIT_LITERAL.replace("        sql:", "        // Why, as iam-db writes it.\n        sql:").replace(
        ".into(),\n    }", ".into(), // trailing\n    }"
    )
    assert pb.migration_audit("iam-db", tree("e4-old"), with_audit_literal(literal)) == []


def test_a_raw_string_sql_inside_the_migration_literal_is_green() -> None:
    literal = AUDIT_LITERAL.replace('"CREATE TABLE audit (id BIGINT PRIMARY KEY)".into()', 'r#"CREATE TABLE audit (id BIGINT PRIMARY KEY)"#.into()')
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_audit_literal(literal))
    assert found["reasons"] == [] and found["admitted"][0]["checksum"] == hashlib.sha256(b"CREATE TABLE audit (id BIGINT PRIMARY KEY)").hexdigest()


def test_the_migration_name_is_sanitised_in_reasons_and_the_record() -> None:
    bad = with_audit_literal(AUDIT_LITERAL.replace('"create_audit"', '"a\\nb`c"').replace("CREATE TABLE audit (id BIGINT PRIMARY KEY)", "DROP TABLE x"))
    reasons = pb.migration_audit("iam-db", tree("e4-old"), bad)
    assert reasons and reasons[0].startswith("iam-db: migration 7 (a b\\`c) not admitted"), reasons
    good = with_audit_literal(AUDIT_LITERAL.replace('"create_audit"', '"a\\nb`c"'))
    assert pb.migration_evidence("iam-db", tree("e4-old"), good)["admitted"][0]["name"] == "a b\\`c"


DOCUMENTED_FN = """
/// Why the table exists, as every real -db module writes it.
/// A second doc line.
// and a plain comment
fn audit() -> Migration {
    Migration {
        version: 7,
        name: "create_audit".into(),
        // A comment inside the literal stays with it.
        sql: "CREATE TABLE audit (
                  id BIGINT PRIMARY KEY
              ) ENGINE=InnoDB"
            .into(),
    }
}
"""


def multi_line(source: dict, entries: list[str], tail: str = "") -> dict:
    """`source` with its list rewritten one entry per line, with trailing commas, as the real modules write it."""
    text = source["src/schema.rs"]
    start = text.index("vec![")
    stop = text.index("]", start) + 1
    body = "".join(f"        {e},\n" for e in entries)
    return {**source, "src/schema.rs": text[:start] + "vec![\n" + body + "    ]" + text[stop:] + tail}


def test_an_added_migration_leaves_no_residual_file_diff() -> None:
    """The fn (with its `///` and `//` lines) and its list entry are removed; the rest is the old file, so no reason."""
    old = multi_line(tree("e4-old"), ["user()", "policy::setting()"])
    new = multi_line(tree("e4-old"), ["user()", "policy::setting()", "audit()"], DOCUMENTED_FN)
    found = pb.migration_evidence("iam-db", old, new)
    assert found["reasons"] == [] and [m["version"] for m in found["admitted"]] == [7], found
    # Also with the e4-new shape: the entry appended without a trailing comma, `, audit()]`.
    assert pb.migration_audit("iam-db", tree("e4-old"), tree("e4-new")) == []


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(lambda t: t.replace("CREATE TABLE user (id BIGINT PRIMARY KEY)", "CREATE TABLE user (id INT)"), id="old-block"),
        pytest.param(lambda t: t + "\nconst EXTRA: &str = \"x\";\n", id="new-const"),
        pytest.param(lambda t: t.replace("pub fn migrations()", "pub fn migrations_renamed()"), id="renamed-fn"),
        pytest.param(lambda t: t.replace("vec![user(), policy::setting(), audit()]", "vec![user(), audit()]"), id="dropped-entry"),
        pytest.param(lambda t: t.replace("audit()]", "audit(), audit()]"), id="listed-twice"),
        pytest.param(
            lambda t: t.replace("fn audit() -> Migration {\n    Migration {", "fn audit() -> Migration {\n    let _x = 1;\n    Migration {"),
            id="fn-body-is-not-only-the-literal",
        ),
        pytest.param(lambda t: t.replace("fn audit() -> Migration {", "#[cfg(feature = \"x\")]\nfn audit() -> Migration {"), id="attribute"),
    ],
)
def test_a_residual_change_beside_an_added_migration_is_red(edit) -> None:
    """The schema file outside the added migration fns and their list entries must be the old one (ADR-1099)."""
    new = tree("e4-new")
    new["src/schema.rs"] = edit(new["src/schema.rs"])
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert "iam-db: schema source src/schema.rs changed outside the added migration(s)" in reasons, reasons


def test_a_reflowed_migrations_list_alone_is_no_residual_diff() -> None:
    """yaadgaar 1164: `vec![a(), b()]` reflowed to one entry per line with a trailing comma, while one entry is added,
    is the same list of migration fns. The parsed list is compared, never the raw text."""
    old = tree("e4-old")
    new = multi_line(tree("e4-old"), ["user()", "policy::setting()", "audit()"], DOCUMENTED_FN)
    found = pb.migration_evidence("iam-db", old, new)
    assert found["reasons"] == [] and [m["version"] for m in found["admitted"]] == [7], found


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param(["policy::setting()", "user()", "audit()"], id="reordered"),
        pytest.param(["user()", "audit()"], id="dropped"),
        pytest.param(["user()", "policy::setting()", "audit()", "audit()"], id="listed-twice"),
        pytest.param(["user()", "policy::other()", "audit()"], id="renamed"),
        pytest.param(["user() /* x */", "policy::setting()", "audit()"], id="comment-in-list"),
    ],
)
def test_a_reflowed_list_that_changes_the_old_entries_is_still_a_residual(entries: list[str]) -> None:
    new = multi_line(tree("e4-old"), entries, DOCUMENTED_FN)
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert "iam-db: schema source src/schema.rs changed outside the added migration(s)" in reasons, reasons


def listed(entries: str) -> str:
    return "pub fn migrations() -> Vec<Migration> {\n    vec![" + entries + "]\n}\n"


def test_the_canonical_list_drops_layout_only() -> None:
    assert pb.canonical_migration_list(listed("\n  a(),\n  b :: c( ),\n")) == listed("a(), b::c()")


def test_the_canonical_list_leaves_an_entry_that_is_not_a_call_as_written() -> None:
    """P1: `a b()` is not one path, so the list is not rewritten and never meets `ab()`."""
    spaced = listed("a b(), c()")
    assert pb.canonical_migration_list(spaced) == spaced
    assert pb.canonical_migration_list(spaced) != pb.canonical_migration_list(listed("ab(), c()"))


@pytest.mark.parametrize("entries", ["a() /* x */, b()", "a(), // x\n b()", 'a("x"), b()', "a(1), b()", "m!(), b()"])
def test_the_canonical_list_leaves_a_list_with_a_comment_string_argument_or_macro_as_written(entries: str) -> None:
    """P2: fail closed; such a list is compared as written."""
    assert pb.canonical_migration_list(listed(entries)) == listed(entries)


MEMORY_DB_OLD, MEMORY_DB_NEW = "e4-memory-db-v0.3.0", "e4-memory-db-v0.4.0"


def test_the_real_memory_db_v0_3_0_to_v0_4_0_schema_diff_is_green() -> None:
    """yaadgaar 1164, the pin that held auto-pin (argocd#316, hand pin #317). The fixtures are memory-db's
    `src/schema.rs` at tags v0.3.0 and v0.4.0, byte for byte (`gh api repos/yadgarhq/memory-db/contents/src/schema.rs
    ?ref=<tag>`; the compare v0.3.0...v0.4.0 touches no other schema file). The list reflows to one entry per line
    and migration 3 is a PostgreSQL `CREATE INDEX … USING bm25 (…) WITH (…)`."""
    found = pb.migration_evidence("memory-db", tree(MEMORY_DB_OLD), tree(MEMORY_DB_NEW))
    assert found["status"] == "green" and found["reasons"] == [], found["reasons"]
    sql = "CREATE INDEX memory_bm25_english ON memory USING bm25 (content) WITH (text_config = 'english')"
    assert found["admitted"] == [
        {"version": 3, "name": "memory_bm25_english", "checksum": hashlib.sha256(sql.encode()).hexdigest(), "statement_class": "B"}
    ]
    assert found["forward_only"] == [3]


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(lambda t: t + "\nconst EXTRA: &str = \"x\";\n", id="new-const"),
        pytest.param(lambda t: t.replace("fn memory_write_claim()", "fn memory_write_claim_v2()", 1), id="renamed-old-fn"),
        pytest.param(lambda t: t.replace("pub fn migrations()", "pub fn migrations_renamed()"), id="renamed-list-fn"),
    ],
)
def test_a_genuine_edit_beside_the_real_memory_db_diff_is_still_a_residual(edit) -> None:
    new = tree(MEMORY_DB_NEW)
    new["src/schema.rs"] = edit(new["src/schema.rs"])
    reasons = pb.migration_audit("memory-db", tree(MEMORY_DB_OLD), new)
    assert "memory-db: schema source src/schema.rs changed outside the added migration(s)" in reasons, reasons


TEAM_RS = """//! Migrations 7 and 8, for teams.

use yadgar_store::migrate::Migration;

pub(super) fn team() -> Migration {
    Migration {
        version: 7,
        name: "create_team".into(),
        sql: "CREATE TABLE team (id INT PRIMARY KEY)".into(),
    }
}

/// Doc for the index.
pub(super) fn team_index() -> Migration {
    Migration {
        version: 8,
        name: "team_index".into(),
        sql: "CREATE INDEX ix_team ON team (id)".into(),
    }
}
"""


def with_child(team_rs: str = TEAM_RS) -> dict:
    new = tree("e4-old")
    new["src/schema.rs"] = new["src/schema.rs"].replace(
        "mod policy;\n", "mod policy;\n/// Migrations 7 and 8, for teams.\nmod team;\n"
    ).replace("vec![user(), policy::setting()]", "vec![user(), policy::setting(), team::team(), team::team_index()]")
    new["src/schema/team.rs"] = team_rs
    return new


def test_a_new_child_schema_file_with_only_migration_fns_is_green() -> None:
    found = pb.migration_evidence("iam-db", tree("e4-old"), with_child())
    assert found["reasons"] == [], found["reasons"]
    assert [(m["version"], m["statement_class"]) for m in found["admitted"]] == [(7, "A"), (8, "B")]
    assert found["forward_only"] == [7, 8]


@pytest.mark.parametrize(
    "team_rs",
    [
        pytest.param(TEAM_RS + "\nconst T: &str = \"team\";\n", id="const"),
        pytest.param(TEAM_RS + "\npub fn helper() -> u8 {\n    1\n}\n", id="helper-fn"),
    ],
)
def test_a_new_child_schema_file_with_more_than_migration_fns_is_red(team_rs: str) -> None:
    reasons = pb.migration_audit("iam-db", tree("e4-old"), with_child(team_rs))
    assert "iam-db: schema source src/schema/team.rs changed outside the added migration(s)" in reasons, reasons


def test_a_mod_line_without_a_new_child_file_is_red() -> None:
    new = tree("e4-new")
    new["src/schema.rs"] = new["src/schema.rs"].replace("mod policy;\n", "mod policy;\nmod other;\n")
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert "iam-db: schema source src/schema.rs changed outside the added migration(s)" in reasons, reasons


def test_a_moved_yadgar_store_tag_is_green_beside_an_admitted_migration() -> None:
    """ADR-1780 amends ADR-1092: a moved store tag (its migrate.rs owns the ledger DDL) is no longer NEEDS-HUMAN.
    E4 stays green with the admitted migration, and records the store move as information."""
    old, new = with_cargo(tree("e4-old"), "v0.2.20", "v0.4.0"), with_cargo(tree("e4-new"), "v0.2.20", "v0.4.1")
    found = pb.migration_evidence("iam-db", old, new)
    assert found["status"] == "green" and found["reasons"] == [], found["reasons"]
    assert [m["version"] for m in found["admitted"]] == [7]
    assert found["moves"] and all("yadgar-store" in m and "ADR-1780" in m for m in found["moves"]), found["moves"]


def test_a_moved_yadgar_store_tag_on_a_db_module_is_not_needs_human() -> None:
    """ADR-1780: Max chose "always auto, no holds", store DDL included."""
    old, new = with_cargo(tree("e4-old"), "v0.2.20", "v0.4.0"), with_cargo(tree("e4-old"), "v0.2.20", "v0.4.1")
    assert pb.migration_audit("iam-db", old, new) == []
    assert pb.boot_audit("iam-db", old, new, set()) == []
    found = pb.migration_evidence("iam-db", old, new)
    assert any("v0.4.0" in m and "v0.4.1" in m for m in found["moves"]), found


def test_an_unmoved_store_leaves_no_moves_key() -> None:
    """The record keeps its old shape when nothing moved (the replay gate compares whole dicts)."""
    old = with_cargo(tree("e4-old"), "v0.2.20", "v0.4.0")
    assert "moves" not in pb.migration_evidence("iam-db", old, copy.deepcopy(old))


def test_a_schema_change_outside_the_migration_blocks_is_needs_human() -> None:
    """SQL from a const, or a migration dropped from the set while its block stays, changes the file, not a block."""
    new = tree("e4-old")
    new["src/schema.rs"] = new["src/schema.rs"].replace("vec![user(), policy::setting()]", "vec![user()]")
    reasons = pb.migration_audit("iam-db", tree("e4-old"), new)
    assert any("schema source" in r for r in reasons), reasons


def test_an_included_schema_file_is_needs_human() -> None:
    new = tree("e4-old")
    old = copy.deepcopy(new)
    for source in (old, new):
        source["src/schema/policy.rs"] = source["src/schema/policy.rs"].replace(
            '"CREATE TABLE setting (name VARCHAR(64) PRIMARY KEY)"', 'include_str!("setting.sql")'
        )
    reasons = pb.migration_audit("iam-db", old, new)
    assert any("include_str!" in r for r in reasons), reasons


# ── the body ────────────────────────────────────────────────────────────────

BULLET = re.compile(r"^- (build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)(\([^)]+\))?!?: \S")


def evidence(accept: bool = True, reasons: list | None = None) -> dict:
    return {
        "pin": "0.25.12",
        "target": "0.25.14",
        "modules": {"old": OLD_MODULES, "new": NEW_MODULES},
        "commits": [{"sha": "abc1234", "subject": "ci: pin gateway 0.12.11 in the parent chart"}],
        "helms": ["v3.18.4", "v4.3.0"],
        "objects": 94,
        "changed": [
            {
                "object": "apps/Deployment//gateway",
                "field": "spec.template.spec.containers[0].image",
                "module": "gateway",
                "version": "0.12.11",
                "digest": DIGEST[("gateway", "0.12.11")],
            }
        ],
        "boot_audit": {"gateway": {"status": "green", "reasons": []}},
        "migrations": {},
        "accept": accept,
        "reasons": reasons or [],
    }


def headings(body: str) -> list[str]:
    return [line[3:] for line in body.splitlines() if line.startswith("## ")]


def test_the_body_carries_the_template_headings_and_one_bullet() -> None:
    body = pb.pr_body(evidence())
    assert headings(body) == ["What", "Why", "Changelog", "Verification", "Risk"]
    changelog = body.split("## Changelog\n", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in changelog.splitlines() if line.strip()]
    assert len(lines) == 1 and BULLET.match(lines[0]), lines
    assert "0.25.14" in lines[0] and "gateway 0.12.11" in lines[0]


def test_the_body_says_the_pin_records_the_chart_digest() -> None:
    """`chart_pin.json` carries `chart_digest` since argocd#205; the body named only the tag (yaadgaar 494 item 2)."""
    what = pb.pr_body(evidence()).split("## What\n", 1)[1].split("\n## ", 1)[0]
    assert "`chart_tag` to `v" in what and "`chart_digest`" in what


def test_the_body_carries_the_commit_table_the_digest_and_the_rollback() -> None:
    body = pb.pr_body(evidence())
    assert "abc1234" in body and DIGEST[("gateway", "0.12.11")] in body
    assert "argocd app terminate-op yadgar" in body
    assert "MIGRATION_NOTES" not in body


def test_the_body_names_forward_only_for_a_crossed_migration() -> None:
    """ADR-1099: an admitted migration is recorded with its checksum, and the rollback says a revert is not clean."""
    crossed = evidence()
    checksum = "ab" * 32
    crossed["migrations"] = {
        "iam-db": {
            "status": "green",
            "reasons": [],
            "admitted": [{"version": 22, "name": "create_x", "checksum": checksum, "statement_class": "A"}],
            "forward_only": [22],
        }
    }
    body = pb.pr_body(crossed)
    verification = body.split("## Verification\n", 1)[1].split("\n## ", 1)[0]
    assert "iam-db: migration 22 (create_x) admitted, class A (CREATE TABLE), sha256 `" + checksum + "`" in verification
    risk = body.split("## Risk\n", 1)[1]
    assert "crossed migration(s) iam-db 22" in risk and "NOT clean" in risk and "DatabaseAhead" in risk, risk
    assert "forward-fix pin" in risk and "interim block" not in risk, risk
    assert "Revert this PR's commit" not in risk and "Do not revert this PR" in risk, risk
    plain = pb.pr_body(evidence()).split("## Risk\n", 1)[1]
    assert "crosses no migration" in plain and "DatabaseAhead" not in plain and "interim block" not in plain, plain
    assert "2. Revert this PR's commit by PR." in plain, plain


def test_the_body_lists_crate_moves_as_information() -> None:
    """ADR-1780: an ACCEPT body still names each shared-crate move, marked as no hold, and a store move makes the
    rollback say a revert may not be clean."""
    moved = evidence()
    moved["boot_audit"] = {"gateway": {"status": "green", "reasons": [], "moves": ["gateway: shared crate yadgar-lifecycle moved a -> b"]}}
    moved["migrations"] = {
        "iam-db": {"status": "green", "reasons": [], "admitted": [], "forward_only": [], "moves": ["iam-db: shared crate yadgar-store moved c -> d; x"]}
    }
    body = pb.pr_body(moved)
    verification = body.split("## Verification\n", 1)[1].split("\n## ", 1)[0]
    assert "gateway: shared crate yadgar-lifecycle moved a -> b" in verification, verification
    assert "iam-db: shared crate yadgar-store moved c -> d" in verification, verification
    assert "ADR-1780" in verification and "NEEDS-HUMAN." not in body, body
    risk = body.split("## Risk\n", 1)[1]
    assert "crosses no migration" not in risk and "yadgar-store" in risk, risk


def test_a_needs_human_body_names_every_reason() -> None:
    body = pb.pr_body(evidence(False, ["platform moved 0.2.4 -> 0.2.5"]))
    assert "NEEDS-HUMAN" in body and "platform moved 0.2.4 -> 0.2.5" in body


def test_the_writer_loads_without_the_probe_in_its_tree(tmp_path: Path) -> None:
    """`write_files` runs the writer inside a tree that holds the mechanical files and the two writers, nothing
    else (the replay tests build exactly that). A writer that loads `scripts/project_probe.py` at module level dies
    there with FileNotFoundError; the probe is a test's input, never the `--write` path's."""
    gates = tmp_path / "scripts" / "gates"
    gates.mkdir(parents=True)
    for name in ("test_yadgar_application.py", "test_no_two_owners.py"):
        shutil.copyfile(REPOSITORY / "scripts" / "gates" / name, gates / name)
    writer = gates / "test_yadgar_application.py"
    finished = subprocess.run(
        [sys.executable, str(writer), "--write"], capture_output=True, text=True, check=False, cwd=tmp_path
    )
    assert "project_probe" not in finished.stderr, finished.stderr


# ── E3: an unresolved call site follows its fn across files (yaadgaar 238) ──


def keyed_fn(prefix: str, name: str = "timeout") -> str:
    return f'pub fn {name}() -> Option<String> {{\n    let prefix = "{prefix}";\n    std::env::var(&format!("{{prefix}}_X")).ok()\n}}\n'


REQUEST_FN = (
    "pub fn timeout(req: &str) -> Option<String> {\n"
    "    let prefix = req;\n"
    '    std::env::var(&format!("{prefix}_X")).ok()\n}\n'
)


def audit(old_files: dict[str, str], new_files: dict[str, str]) -> list[str]:
    old, new = tree("e3-old"), tree("e3-old")
    old.update(old_files)
    new.update(new_files)
    return pb.boot_audit("gateway", old, new, RENDERED)


def test_a_fn_moved_verbatim_between_files_is_green() -> None:
    assert audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": "// gone\n", "src/b.rs": keyed_fn("APP")}) == []


def test_a_moved_fn_with_a_changed_binding_and_the_same_site_text_is_needs_human() -> None:
    reasons = audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": "// gone\n", "src/b.rs": keyed_fn("SECRET")})
    assert any("cannot resolve" in r and "src/b.rs" in r for r in reasons), reasons


def test_a_changed_binding_with_the_same_site_text_in_the_same_file_is_needs_human() -> None:
    reasons = audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": keyed_fn("SECRET")})
    assert any("cannot resolve" in r and "src/a.rs" in r for r in reasons), reasons


def test_a_different_fn_of_the_same_name_in_another_file_is_needs_human() -> None:
    reasons = audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": "// gone\n", "src/b.rs": REQUEST_FN})
    assert any("cannot resolve" in r and "src/b.rs" in r for r in reasons), reasons


def test_a_rewritten_fn_of_the_same_name_in_the_same_file_is_needs_human() -> None:
    reasons = audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": REQUEST_FN})
    assert any("cannot resolve" in r for r in reasons), reasons


def test_a_copy_of_a_fn_into_another_file_is_still_needs_human() -> None:
    assert audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": keyed_fn("APP"), "src/b.rs": keyed_fn("APP")})


def test_one_site_moved_and_a_second_added_across_files_is_needs_human() -> None:
    new = {"src/a.rs": "// gone\n", "src/b.rs": keyed_fn("APP") + keyed_fn("APP")}
    assert audit({"src/a.rs": keyed_fn("APP")}, new)


def test_a_moved_fn_renamed_is_needs_human() -> None:
    assert audit({"src/a.rs": keyed_fn("APP")}, {"src/a.rs": "// gone\n", "src/b.rs": keyed_fn("APP", "timeout2")})


NESTED_AFTER = (
    "pub fn timeout() -> Option<String> {\n"
    '    fn inner() -> u8 {\n        1\n    }\n'
    '    let prefix = "{P}";\n'
    '    std::env::var(&format!("{prefix}_X")).ok()\n'
    "}\n"
)


def test_a_site_after_a_nested_fn_is_hashed_with_its_own_fn() -> None:
    old = {"src/a.rs": NESTED_AFTER.replace("{P}", "APP")}
    new = {"src/a.rs": NESTED_AFTER.replace("{P}", "KEY")}
    assert any("cannot resolve" in r for r in audit(old, new))


ARRAY_PARAM = (
    "pub fn timeout(key: [u8; 4]) -> Result<Option<String>, [u8; 4]>\n"
    "where\n    Vec<[u8; 4]>: Sized,\n{\n"
    '    let prefix = "{P}";\n'
    '    Ok(std::env::var(&format!("{prefix}_X")).ok())\n'
    "}\n"
)


def test_a_semicolon_in_an_array_parameter_does_not_hide_the_body() -> None:
    old = {"src/a.rs": ARRAY_PARAM.replace("{P}", "APP")}
    new = {"src/a.rs": ARRAY_PARAM.replace("{P}", "KEY")}
    assert any("cannot resolve" in r and "fn timeout" in r for r in audit(old, new))


def test_a_fn_with_an_array_signature_moved_verbatim_between_files_is_green() -> None:
    fn = ARRAY_PARAM.replace("{P}", "APP")
    assert audit({"src/a.rs": fn}, {"src/a.rs": "// gone\n", "src/b.rs": fn}) == []


# ── yaadgaar 471: a wrapper fn keyed on its own parameter hides its callers ──

WRAPPER = 'fn rd(p: &str) -> Option<String> {\n    std::env::var(&format!("{p}_X")).ok()\n}\n'
INDIRECT_WRAPPER = 'fn rd(req: &str) -> Option<String> {\n    let p = req;\n    std::env::var(&format!("{p}_X")).ok()\n}\n'


def caller(*keys: str, name: str = "boot") -> str:
    return f"fn {name}() {{\n" + "".join(f'    let _ = rd("{key}");\n' for key in keys) + "}\n"


@pytest.mark.parametrize("wrapper", [WRAPPER, INDIRECT_WRAPPER], ids=["direct", "through-a-let"])
@pytest.mark.parametrize(
    "new_caller",
    [caller("SECRET"), caller("APP", "SECRET"), caller("APP") + caller("SECRET", name="other")],
    ids=["argument-changed", "caller-added", "caller-in-a-new-fn"],
)
def test_a_new_call_into_a_wrapper_keyed_on_its_parameter_is_needs_human(wrapper: str, new_caller: str) -> None:
    """N7/N7b: E3 keyed only the site inside `rd`, so `rd("SECRET")` reading `SECRET_X` was GREEN."""
    reasons = audit({"src/a.rs": wrapper + caller("APP")}, {"src/a.rs": wrapper + new_caller})
    assert any("cannot resolve" in r and 'rd("SECRET")' in r for r in reasons), reasons


def test_a_wrapper_of_a_wrapper_is_followed() -> None:
    outer = 'fn rd2(q: &str) -> Option<String> {\n    rd(q)\n}\n'
    old = WRAPPER + outer + 'fn boot() {\n    let _ = rd2("APP");\n}\n'
    new = WRAPPER + outer + 'fn boot() {\n    let _ = rd2("SECRET");\n}\n'
    reasons = audit({"src/a.rs": old}, {"src/a.rs": new})
    assert any("cannot resolve" in r and 'rd2("SECRET")' in r for r in reasons), reasons


@pytest.mark.parametrize(
    "outer",
    [
        "fn f(q: &str) -> Option<String> {\n    rd(q)\n}\n",
        "fn f(k: &str) -> Option<String> {\n    let p = k;\n    rd(p)\n}\n",
        "fn f(k: &str) -> Option<String> {\n    let g = |p: &str| rd(p);\n    g(k)\n}\n",
        "fn f(K: &str) -> Option<String> {\n    rd(K)\n}\n",
    ],
    ids=["control-name-in-the-call", "let-rebind", "closure", "uppercase-parameter"],
)
def test_a_wrapper_whose_parameter_does_not_appear_in_the_call_is_followed(outer: str) -> None:
    """Fail-closed fixpoint: a fn taking a parameter and calling a wrapper with a non-literal is a wrapper.

    The fixpoint used to need the caller's parameter NAME, lowercase, in the call's arguments, so a rebind, a
    closure or an uppercase name hid `f("SECRET")` (reading `SECRET_X`) and E3 stayed GREEN.
    """
    old = WRAPPER + outer + 'fn boot() {\n    let _ = f("APP");\n}\n'
    new = WRAPPER + outer + 'fn boot() {\n    let _ = f("SECRET");\n}\n'
    reasons = audit({"src/a.rs": old}, {"src/a.rs": new})
    assert any("cannot resolve" in r and 'f("SECRET")' in r for r in reasons), reasons


def test_a_parameterless_caller_of_a_wrapper_with_a_variable_is_not_a_wrapper() -> None:
    """No parameter, so no caller can choose what it reads: its call stays keyed on its own body hash."""
    files = {"src/a.rs": WRAPPER + 'fn boot() {\n    let k = "APP";\n    let _ = rd(k);\n}\nfn main() {\n    boot();\n}\n'}
    assert audit(files, dict(files)) == []


def test_unchanged_callers_of_a_wrapper_stay_green() -> None:
    files = {"src/a.rs": WRAPPER + caller("APP")}
    assert audit(files, dict(files)) == []


def test_a_wrapper_and_its_caller_moved_verbatim_between_files_stay_green() -> None:
    assert audit({"src/a.rs": WRAPPER + caller("APP")}, {"src/a.rs": "// gone\n", "src/b.rs": WRAPPER + caller("APP")}) == []


def test_an_unrelated_edit_beside_a_literal_wrapper_call_stays_green() -> None:
    """A literal-only call is its own binding: the caller's body hash is not in its key."""
    old = WRAPPER + 'fn boot() {\n    let _ = rd("APP");\n}\n'
    new = WRAPPER + 'fn boot() {\n    let _ = rd("APP");\n    let _x = 1;\n}\n'
    assert audit({"src/a.rs": old}, {"src/a.rs": new}) == []


def test_a_variable_argument_whose_binding_changed_is_needs_human() -> None:
    old = WRAPPER + 'fn boot() {\n    let k = "APP";\n    let _ = rd(k);\n}\n'
    new = WRAPPER + 'fn boot() {\n    let k = "SECRET";\n    let _ = rd(k);\n}\n'
    reasons = audit({"src/a.rs": old}, {"src/a.rs": new})
    assert any("cannot resolve" in r and "via rd: rd(k)" in r for r in reasons), reasons


def test_a_parameterless_fn_with_an_unresolved_site_does_not_key_its_callers() -> None:
    """`keyed_fn` binds its key inside: a new caller reads nothing new, and the site itself is keyed already."""
    old = keyed_fn("APP") + "fn boot() {\n    let _ = timeout();\n}\n"
    new = keyed_fn("APP") + "fn boot() {\n    let _ = timeout();\n    let _ = timeout();\n}\n"
    assert audit({"src/a.rs": old}, {"src/a.rs": new}) == []


TOP_LEVEL = 'static P: &str = "{P}";\nstatic T: Option<String> = std::env::var(&format!("{p}_X")).ok();\n'


def test_a_top_level_site_that_changes_is_needs_human() -> None:
    old = {"src/a.rs": TOP_LEVEL.replace("{P}", "APP")}
    new = {"src/a.rs": TOP_LEVEL.replace("{P}", "KEY")}
    assert any("cannot resolve" in r for r in audit(old, new))


# ── E1: an additive CNPG Database spec.extensions entry (yaadgaar 1367) ─────
#
# memory-db 0.6.0 (parent 0.78.0) appends `vector` to its Database's extensions because its migrations 4 and 5 need
# pgvector. E1 admits that append only when the shape is an append of an allowlisted `ensure: present` entry, a
# migration E4 admits in the same pin for the owning module needs the extension, and the Database's Cluster is
# unchanged (ADR-1824 rule 1: the one image that can be primary creates it).

CNPG_IMAGE = "ghcr.io/yadgarhq/cnpg-postgresql:17.12-202612251511@sha256:" + "4" * 64
DATABASE_KEY = "postgresql.cnpg.io/Database//memory-db-pg-memory"
MEMORY_NEEDS = {"memory-db": {"vector"}}


def cnpg_database(extensions: list, group: str = "postgresql.cnpg.io") -> dict:
    return {
        "apiVersion": f"{group}/v1",
        "kind": "Database",
        "metadata": {"name": "memory-db-pg-memory", "labels": {"app.kubernetes.io/name": "memory-db"}},
        "spec": {
            "cluster": {"name": "memory-db-pg"},
            "name": "memory",
            "owner": "memory",
            "databaseReclaimPolicy": "retain",
            "extensions": copy.deepcopy(extensions),
        },
    }


def cnpg_cluster(image: str = CNPG_IMAGE) -> dict:
    return {
        "apiVersion": "postgresql.cnpg.io/v1",
        "kind": "Cluster",
        "metadata": {"name": "memory-db-pg", "labels": {"app.kubernetes.io/name": "memory-db"}},
        "spec": {"imageName": image, "instances": 1},
    }


TEXTSEARCH = {"name": "pg_textsearch", "ensure": "present"}
VECTOR = {"name": "vector", "ensure": "present"}


def database_renders(old_extensions: list, new_extensions: list, *, old_cluster=None, new_cluster=None, group: str = "postgresql.cnpg.io"):
    base = [*render_at("0.12.10"), cnpg_cluster() if old_cluster is None else old_cluster, cnpg_database(old_extensions, group)]
    head = [*render_at("0.12.11"), cnpg_cluster() if new_cluster is None else new_cluster, cnpg_database(new_extensions, group)]
    return two_helms([d for d in base if d], [d for d in head if d])


def classify_needs(renders: dict, needs):
    return pb.classify(renders, OLD_MODULES, NEW_MODULES, digest_of, needs=needs)


@pytest.mark.parametrize(
    "new",
    [[TEXTSEARCH, VECTOR], [TEXTSEARCH, {**VECTOR, "version": "0.8.1"}], [TEXTSEARCH, {"ensure": "present", "name": "vector"}]],
    ids=["unversioned", "versioned", "key-order"],
)
def test_an_appended_vector_entry_needed_by_an_admitted_migration_is_green(new: list) -> None:
    verdict = classify_needs(database_renders([TEXTSEARCH], new), MEMORY_NEEDS)
    assert verdict.reasons == [], verdict.reasons
    assert verdict.accept
    assert any(DATABASE_KEY in line and "vector" in line for line in verdict.extensions), verdict.extensions


@pytest.mark.parametrize(
    ("old", "new", "needs", "expected"),
    [
        ([TEXTSEARCH, VECTOR], [TEXTSEARCH], MEMORY_NEEDS, "spec.extensions"),
        ([TEXTSEARCH, VECTOR], [VECTOR, TEXTSEARCH], MEMORY_NEEDS, "spec.extensions"),
        ([TEXTSEARCH], [{"name": "pg_textsearch", "ensure": "absent"}, VECTOR], MEMORY_NEEDS, "spec.extensions"),
        ([TEXTSEARCH], [TEXTSEARCH, {"name": "vector", "ensure": "absent"}], MEMORY_NEEDS, "ensure"),
        ([TEXTSEARCH], [TEXTSEARCH, {"name": "vector"}], MEMORY_NEEDS, "ensure"),
        ([TEXTSEARCH], [TEXTSEARCH, {**VECTOR, "schema": "public"}], MEMORY_NEEDS, "schema"),
        ([TEXTSEARCH], [TEXTSEARCH, {**VECTOR, "version": 8}], MEMORY_NEEDS, "version"),
        ([TEXTSEARCH], [TEXTSEARCH, {**VECTOR, "version": ""}], MEMORY_NEEDS, "version"),
        ([TEXTSEARCH], [TEXTSEARCH, {"name": "pg_trgm", "ensure": "present"}], MEMORY_NEEDS, "allowlist"),
        ([VECTOR], [VECTOR, TEXTSEARCH], {"memory-db": {"vector", "pg_textsearch"}}, "allowlist"),
        ([TEXTSEARCH, VECTOR], [TEXTSEARCH, VECTOR, VECTOR], MEMORY_NEEDS, "twice"),
        ([TEXTSEARCH], [TEXTSEARCH, "vector"], MEMORY_NEEDS, "entry"),
        ([TEXTSEARCH], [TEXTSEARCH, VECTOR], None, "migration"),
        ([TEXTSEARCH], [TEXTSEARCH, VECTOR], {}, "migration"),
        ([TEXTSEARCH], [TEXTSEARCH, VECTOR], {"memory-db": set()}, "migration"),
        ([TEXTSEARCH], [TEXTSEARCH, VECTOR], {"iam-db": {"vector"}}, "migration"),
    ],
    ids=[
        "removed",
        "reordered",
        "existing-entry-changed",
        "ensure-absent",
        "no-ensure",
        "schema",
        "version-not-a-string",
        "version-empty",
        "not-on-allowlist",
        "pg-textsearch-not-on-allowlist",
        "duplicate",
        "entry-not-a-map",
        "no-needs-given",
        "no-migration-needs-it",
        "module-needs-nothing",
        "another-module-needs-it",
    ],
)
def test_a_database_extensions_change_outside_the_append_rule_is_needs_human(old, new, needs, expected: str) -> None:
    verdict = classify_needs(database_renders(old, new), needs)
    assert not verdict.accept
    assert any(DATABASE_KEY in r and expected in r for r in verdict.reasons), verdict.reasons
    assert verdict.extensions == []


def test_an_appended_entry_beside_a_cluster_image_move_is_needs_human() -> None:
    """ADR-1824 rule 1: with the image moving, the old primary could create the extension at a stale version."""
    moved = cnpg_cluster("ghcr.io/yadgarhq/cnpg-postgresql:17.13@sha256:" + "5" * 64)
    verdict = classify_needs(database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR], new_cluster=moved), MEMORY_NEEDS)
    assert not verdict.accept
    assert any(DATABASE_KEY in r and "Cluster" in r for r in verdict.reasons), verdict.reasons


@pytest.mark.parametrize("side", ["base", "head", "both"])
def test_an_appended_entry_whose_cluster_is_not_rendered_is_needs_human(side: str) -> None:
    gone = {}
    renders = database_renders(
        [TEXTSEARCH],
        [TEXTSEARCH, VECTOR],
        old_cluster=gone if side in ("base", "both") else None,
        new_cluster=gone if side in ("head", "both") else None,
    )
    verdict = classify_needs(renders, MEMORY_NEEDS)
    assert not verdict.accept
    assert any(DATABASE_KEY in r and "Cluster" in r for r in verdict.reasons), verdict.reasons


def test_another_database_field_beside_the_append_is_needs_human() -> None:
    renders = database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR])
    for _, head in renders.values():
        head[-1]["spec"]["owner"] = "postgres"
    verdict = classify_needs(renders, MEMORY_NEEDS)
    assert not verdict.accept
    assert any(DATABASE_KEY in r and "spec.owner" in r for r in verdict.reasons), verdict.reasons


def test_a_database_without_the_module_label_is_needs_human() -> None:
    renders = database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR])
    for base, head in renders.values():
        del base[-1]["metadata"]["labels"], head[-1]["metadata"]["labels"]
    verdict = classify_needs(renders, MEMORY_NEEDS)
    assert not verdict.accept
    assert any(DATABASE_KEY in r for r in verdict.reasons), verdict.reasons


def test_a_database_of_another_group_is_needs_human() -> None:
    verdict = classify_needs(database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR], group="evil.io"), MEMORY_NEEDS)
    assert not verdict.accept
    assert any("evil.io/Database//memory-db-pg-memory" in r and "spec.extensions" in r for r in verdict.reasons), verdict.reasons


def test_classify_without_needs_still_refuses_an_extension_append() -> None:
    """A caller that passes no E4 result gets the old verdict: the append is a reason."""
    verdict = pb.classify(database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR]), OLD_MODULES, NEW_MODULES, digest_of)
    assert not verdict.accept


MEMORY_DB_V0_6_0 = "e4-memory-db-v0.6.0"


def test_the_real_memory_db_0_6_0_migrations_record_the_vector_extension() -> None:
    """memory-db v0.5.1 (parent 0.77.0) carries the v0.4.0 `src/schema.rs` byte for byte; v0.6.0 (parent 0.78.0)
    adds migrations 4 and 5 (`gh api repos/yadgarhq/memory-db/contents/src/schema.rs?ref=v0.6.0`)."""
    found = pb.migration_evidence("memory-db", tree(MEMORY_DB_NEW), tree(MEMORY_DB_V0_6_0))
    assert found["status"] == "green", found["reasons"]
    assert [(m["version"], m.get("extensions")) for m in found["admitted"]] == [(4, ["vector"]), (5, ["vector"])]
    assert "extensions" not in pb.migration_evidence("memory-db", tree(MEMORY_DB_OLD), tree(MEMORY_DB_NEW))["admitted"][0]


def test_the_real_0_77_0_to_0_78_0_memory_db_extension_append_is_green() -> None:
    """The argocd#385 hold: Database extensions [pg_textsearch] -> [pg_textsearch, vector], the Cluster unchanged
    (memory-db v0.5.1 and v0.6.0 both run the 17.12 image), migrations 4 and 5 admitted by E4."""
    migrations = {"memory-db": pb.migration_evidence("memory-db", tree(MEMORY_DB_NEW), tree(MEMORY_DB_V0_6_0))}
    verdict = classify_needs(database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR]), pb.extension_needs(migrations))
    assert verdict.accept, verdict.reasons


def test_extension_needs_reads_admitted_migrations_only() -> None:
    migrations = {
        "memory-db": {"admitted": [{"version": 4, "extensions": ["vector"]}, {"version": 3}], "reasons": []},
        "iam-db": {"admitted": [], "reasons": ["iam-db: migration 9 not admitted: x"]},
    }
    assert pb.extension_needs(migrations) == {"memory-db": {"vector"}, "iam-db": set()}


def test_check_hands_e4_extension_needs_to_e1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`check` runs E4 before E1 and passes the extensions admitted migrations need."""
    (tmp_path / "applications").mkdir()
    (tmp_path / pb.APPLICATION).write_bytes((REPOSITORY / pb.APPLICATION).read_bytes())

    class FakeNet:
        def chart_yaml(self, version: str) -> str:
            return "dependencies: []\n"

        def commits(self, old: str, new: str) -> list:
            return []

        def ghcr_digest(self, module: str, tag: str) -> str:
            raise AssertionError("classify is stubbed")

    seen = {}

    def fake_classify(renders, old, new, digest, *, needs=None):
        seen["needs"] = needs
        return pb.Verdict(accept=True, helms=sorted(renders))

    monkeypatch.setattr(pb, "render", lambda text, version, binary: [])
    monkeypatch.setattr(pb, "classify", fake_classify)
    monkeypatch.setattr(
        pb, "audits", lambda head, old, new, net, seeds: ({}, {"memory-db": {"admitted": [{"extensions": ["vector"]}], "reasons": []}})
    )
    found = pb.check(tmp_path, "999.0.0", FakeNet(), {"v3.18.4": "/h3", "v4.3.0": "/h4"})
    assert seen["needs"] == {"memory-db": {"vector"}}
    assert found["extensions"] == []


def test_the_body_lists_an_admitted_extension_as_information() -> None:
    line = f"{DATABASE_KEY}: spec.extensions appends vector, needed by memory-db migration(s) E4 admits"
    body = pb.pr_body({**evidence(), "extensions": [line]})
    verification = body.split("## Verification\n", 1)[1].split("\n## ", 1)[0]
    assert line in verification


@pytest.mark.parametrize(
    "cluster_spec",
    [{"imageName": ""}, {"instances": 1}, {"imageName": CNPG_IMAGE, "imageCatalogRef": {"name": "c", "major": 17}}, {"imageName": 17}],
    ids=["image-empty", "image-absent", "image-catalog", "image-not-a-string"],
)
def test_an_append_whose_cluster_image_is_not_pinned_by_name_is_needs_human(cluster_spec: dict) -> None:
    """Review of argocd#423: an empty imageName falls back to the operator's default image, and a catalog can move
    with the platform, so a byte-identical Cluster no longer proves one image (ADR-1824 rule 1)."""
    cluster = {**cnpg_cluster(), "spec": cluster_spec}
    verdict = classify_needs(
        database_renders([TEXTSEARCH], [TEXTSEARCH, VECTOR], old_cluster=copy.deepcopy(cluster), new_cluster=copy.deepcopy(cluster)), MEMORY_NEEDS
    )
    assert not verdict.accept
    assert any(DATABASE_KEY in r and "imageName" in r for r in verdict.reasons), verdict.reasons


@pytest.mark.parametrize(
    ("change", "old", "new"),
    [
        (None, [TEXTSEARCH], [TEXTSEARCH, {"name": ["vector"], "ensure": "present"}]),
        (None, [TEXTSEARCH], [TEXTSEARCH, {"name": None, "ensure": "present"}]),
        ("cluster-string", [TEXTSEARCH], [TEXTSEARCH, VECTOR]),
        ("labels-list", [TEXTSEARCH], [TEXTSEARCH, VECTOR]),
        ("metadata-list", [TEXTSEARCH], [TEXTSEARCH, VECTOR]),
    ],
    ids=["name-a-list", "name-null", "cluster-string", "labels-list", "metadata-list"],
)
def test_a_malformed_database_is_a_reason_not_a_traceback(change, old, new) -> None:
    """Review of argocd#423: every malformed shape is a NEEDS-HUMAN reason, never a TypeError or AttributeError."""
    renders = database_renders(old, new)
    for base, head in renders.values():
        for side in (base, head):
            if change == "cluster-string":
                side[-1]["spec"]["cluster"] = "memory-db-pg"
            elif change == "labels-list":
                side[-1]["metadata"]["labels"] = ["memory-db"]
    if change == "metadata-list":
        for base, head in renders.values():
            head[-1]["metadata"] = {"name": "memory-db-pg-memory", "labels": ["memory-db"]}
    verdict = classify_needs(renders, MEMORY_NEEDS)
    assert not verdict.accept
    assert any(DATABASE_KEY in r for r in verdict.reasons), verdict.reasons
