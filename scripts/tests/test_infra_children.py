"""The five Applications root adopted when `infra` retired are pinned (ADR-0828).

RETIRING `infra`, OPTION A. `yadgarhq/deploy`'s `infra` app-of-apps declared
five Applications beside itself: `arc`, `estate-front`, `estate-front-runner`,
`tls` and `yadgar`. M1 (`deploy#79`) put `Prune=false` on each live object, and
M2 deleted the five files, so the live objects ran unowned. This repository's
root now declares them under `applications/` and adopts each live object by its
identity, so the uid does not change. The two directory sources moved with them,
byte-identical, to `manifests/` — outside root's include glob.

WHAT IS ASSERTED, and each has a red case below. Offline: no helm, no network.

  1. Each file is `argoproj.io/Application` `argocd/<name>`, root selects it,
     and it carries no finalizer. Root's own `Prune=false` census in
     `test_operator_applications.py` already recurses `applications/`, so it
     covers these five too.
  2. Per row, one clause per requirement (`child_clause_errors`):
       annotations   `metadata.annotations` is exactly the row's: the sync-wave
                     deploy declared, and no `Prune=false` (root's apply
                     removes the one M1 put on the live object).
       sync-policy   S0: `automated` is `{selfHeal: true}` with no `prune` key,
                     `retry` is the chart example's block, and `syncOptions`
                     are deploy's. `tls` included: its retry is 6, not 60.
       source        `spec.source` equals the row's, with the helm values
                     pinned by digest where they are long. No `sources`.
       unchanged     every other field of `spec` equals the row's.
  3. The directory sources point at THIS repository, under `manifests/`, and
     each file there is byte-identical to the copy deploy last applied
     (`MANIFEST_DIGESTS`). Changing one is a live change: the tls Job's pod
     template, for one, recreates the Job.
  4. No Application under `applications/` sources a path under
     `applications/` of this repository: root's include glob lets `*` cross
     `/`, so root would apply that file itself, a second owner. (The same
     guard still also catches `applicationsets/` by name — generic logic
     kept after ledger 1270b retired that directory itself.) And no
     Application sources `yadgarhq/deploy` any more.
  5. Every scale set's `controllerServiceAccount` names `arc`'s release:
     Argo uses the Application name as the release name, and the chart names
     its ServiceAccount `<release>-gha-rs-controller`. Renaming `arc` breaks
     each runner's RoleBinding silently. The scale sets are found by chart:
     `estate-front-runner` and, from ledger 1219, `post-merge-verifier-runner`
     (not an adopted child, so not in `CHILDREN`).

WHAT IS NOT HERE, AND WHERE IT IS. `yadgar` equal to the chart's own
`example/application.yaml` outside `syncPolicy` and `valuesObject`, and its
render equal to the committed per-object digests (K3), need the network and
helm. They live in `scripts/gates/`, run by the `two-owners` CI job, never by
the offline pre-commit hook.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from test_operator_applications import EXPECTED_RETRY, expand_braces

REPOSITORY = Path(__file__).resolve().parents[2]
SOURCE = "yadgarhq/deploy@05b160bf2dbd6a036c7e1cf0390ab72b8283f6e5"
THIS_REPOSITORY = "https://github.com/yadgarhq/argocd"
RETIRED_REPOSITORY = "yadgarhq/deploy"
DESTINATION = "https://kubernetes.default.svc"


def s0(*sync_options: str) -> dict:
    """S0's `syncPolicy`: no `automated.prune`, the chart example's `retry`."""
    return {"automated": {"selfHeal": True}, "syncOptions": list(sync_options), "retry": EXPECTED_RETRY}


def canonical_digest(value: object) -> str:
    """sha256 of `value` as canonical JSON, so formatting and comments do not count."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# sha256 of each file's bytes, equal to `git -C deploy show 05b160b:infra/<x>`,
# EXCEPT `ca-preflight.yaml` (see its own comment below: ledger 1223 diverged
# it deliberately).
MANIFEST_DIGESTS: dict[str, str] = {
    # NOT FROM deploy: added by yaadgaar 287 (stage 2 of
    # `plans/bootstrap-automation.md`). The `iam-keys` preflight;
    # `test_iam_keys_preflight.py` holds what it does, this pins its bytes.
    "manifests/iam-preflight/preflight.yaml": "3a4c5b7356982c086aba2d146728aca2eb7426be470b8213224abf563538f6cd",
    "manifests/estate-front/edge-service.yaml": "0cb712e37ea851ef7cb8c7c824f1dd00b6b83b76e5024206122316f43ae02ee1",
    "manifests/estate-front/networkpolicy.yaml": "cbf75b1456c741f2a927d9e50e4ae36068df41d6ff7431c2daadabe1c7158fe7",
    # NOT FROM deploy: added by yaadgaar 287 (stage 1 of
    # `plans/bootstrap-automation.md`). The `estate-runner-github` preflight;
    # `test_estate_runner_preflight.py` holds what it does, this pins its bytes.
    "manifests/estate-front/runner-preflight.yaml": "e210c7d69ad1166b2773a297432bcfe2773ff2a9ed3dc4eb3484f7cb0bb59d4a",
    # DIVERGES FROM deploy@05b160b, DELIBERATELY: ledger 1223 fixed the Job
    # script's stale "60 attempts" / hours-long text to the S0 numbers (6
    # attempts, ~13 minutes, ADR-0828) after `tls`'s retry dropped from 60 to
    # 6. Every other file in this dict but runner-preflight.yaml is still
    # byte-identical to deploy's copy.
    "manifests/tls/ca-preflight.yaml": "f5aaa1775e40cdbfa99fe1a2b844f7f9cfed6f926d0301794446e862a24db14a",
    "manifests/tls/clusterissuer.yaml": "ceaea049f75d527493dd1d7fd70d17ec119e4d6cca339a27147fd9c1c5964e68",
}

# One row per adopted child. Each value is what deploy's copy at SOURCE
# declared, with S0's two `syncPolicy` changes and, for the two directory
# sources, the source moved to this repository.
#
#   annotations     exactly `metadata.annotations`.
#   source          exactly `spec.source`, except under `values_digest`.
#   values_digest   optional. `source.helm.valuesObject` is pinned by
#                   `canonical_digest` rather than written out. It equals the
#                   digest of deploy's `helm.values` string parsed.
#   unchanged       every field of `spec` other than `source` and `syncPolicy`.
#   sync_policy     exactly `spec.syncPolicy`.
CHILDREN: dict[str, dict] = {
    "arc": {
        # With the other operators: the scale set's CRDs ship in this chart.
        "annotations": {"argocd.argoproj.io/sync-wave": "-10"},
        "source": {
            "repoURL": "ghcr.io/actions/actions-runner-controller-charts",
            "chart": "gha-runner-scale-set-controller",
            "targetRevision": "0.14.2",
            # Development sizing (D55), deploy's copy.
            "helm": {
                "valuesObject": {
                    "resources": {"requests": {"cpu": "20m", "memory": "64Mi"}, "limits": {"memory": "256Mi"}}
                }
            },
        },
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "arc-systems"}},
        "sync_policy": s0("CreateNamespace=true", "ServerSideApply=true"),
    },
    "estate-front": {
        "annotations": {"argocd.argoproj.io/sync-wave": "-6"},
        "source": {"repoURL": THIS_REPOSITORY, "targetRevision": "main", "path": "manifests/estate-front"},
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "estate-front"}},
        "sync_policy": s0("CreateNamespace=true"),
    },
    "estate-front-runner": {
        # After `arc` (-10, the CRD) and `estate-front` (-6, the namespace).
        "annotations": {"argocd.argoproj.io/sync-wave": "-5"},
        "source": {
            "repoURL": "ghcr.io/actions/actions-runner-controller-charts",
            "chart": "gha-runner-scale-set",
            "targetRevision": "0.14.2",
        },
        "values_digest": "97884c28756662a6d7c6f2528395dcec0e0e3632c02a5c3debb0268183d25155",
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "estate-front"}},
        "sync_policy": s0("CreateNamespace=true"),
    },
    "iam-keys-preflight": {
        # NOT FROM deploy: added by yaadgaar 287 (stage 2). AFTER `yadgar` (no wave, so 0), whose chart mints a
        # missing `iam-keys` Secret (ADR-1086); on a cold install the check must not run before that.
        "annotations": {"argocd.argoproj.io/sync-wave": "1"},
        "source": {"repoURL": THIS_REPOSITORY, "targetRevision": "main", "path": "manifests/iam-preflight"},
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "yadgar"}},
        "sync_policy": s0("CreateNamespace=true"),
    },
    "tls": {
        "annotations": {"argocd.argoproj.io/sync-wave": "-5"},
        "source": {"repoURL": THIS_REPOSITORY, "targetRevision": "main", "path": "manifests/tls"},
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "yadgar"}},
        # 6, NOT deploy's 60 (S0). The Application's own comment says what that costs.
        "sync_policy": s0("CreateNamespace=true"),
    },
    "yadgar": {
        # No wave, as in deploy and in the chart's example.
        "annotations": {},
        # `valuesObject` is the K3 gate's subject (`scripts/gates/`), not this row's.
        "source": {"repoURL": "ghcr.io/yadgarhq/charts", "chart": "yadgar"},
        # NO `ignoreDifferences` (ledger 1266, chart#27). C1 measured that the
        # MariaDB entry masked no divergence, so a returning entry reddens.
        "unchanged": {"project": "default", "destination": {"server": DESTINATION, "namespace": "yadgar"}},
        "sync_policy": s0("CreateNamespace=true"),
    },
}

# `yadgar`'s `source` keys besides the two pinned above. `targetRevision` is
# held equal to `chart_pin.json`'s `chart_tag` by `scripts/check_chart_pin.py`;
# `helm` must hold `valuesObject` alone (no `valueFiles`, no `$self`).
YADGAR_SOURCE_KEYS = {"repoURL", "chart", "targetRevision", "helm"}


def load(tree: Path, name: str) -> dict:
    path = tree / "applications" / f"{name}.yaml"
    return (yaml.safe_load(path.read_text()) if path.is_file() else None) or {}


def child_clause_errors(tree: Path) -> list[tuple[str, str]]:
    """Every (name, clause) where an adopted child is not its row. See the module docstring."""
    errors = []
    for name, row in CHILDREN.items():
        document = load(tree, name)
        metadata = document.get("metadata") or {}
        spec = document.get("spec") or {}
        source = spec.get("source")
        source = source if isinstance(source, dict) else {}
        if name == "yadgar":
            helm = source.get("helm") or {}
            source_ok = (
                {key: source.get(key) for key in row["source"]} == row["source"]
                and set(source) == YADGAR_SOURCE_KEYS
                and set(helm) == {"valuesObject"}
                and isinstance(helm.get("valuesObject"), dict)
            )
        elif "values_digest" in row:
            helm = source.get("helm") or {}
            source_ok = (
                {key: value for key, value in source.items() if key != "helm"} == row["source"]
                and set(helm) == {"valuesObject"}
                and canonical_digest(helm.get("valuesObject")) == row["values_digest"]
            )
        else:
            source_ok = source == row["source"]
        checks = {
            "annotations": (metadata.get("annotations") or {}) == row["annotations"],
            "sync-policy": spec.get("syncPolicy") == row["sync_policy"],
            "source": source_ok and "sources" not in spec,
            "unchanged": {k: v for k, v in spec.items() if k not in ("source", "sources", "syncPolicy")}
            == row["unchanged"],
        }
        errors.extend((name, clause) for clause, passed in checks.items() if not passed)
    return errors


RUNNER = "estate-front-runner"
RECOMPUTE_COMMAND = (
    "python3 -c \"import hashlib,json,yaml;print(hashlib.sha256(json.dumps(yaml.safe_load("
    "open('applications/estate-front-runner.yaml'))['spec']['source']['helm']['valuesObject'],"
    "sort_keys=True).encode()).hexdigest())\""
)


def assert_clause_errors(tree: Path, expected: list[tuple[str, str]]) -> None:
    """`child_clause_errors(tree) == expected`; when the runner's pinned digest is stale, say how to repin."""
    actual = child_clause_errors(tree)
    if actual == expected:
        return
    message = f"child clause errors {actual!r} != expected {expected!r}"
    source = (load(tree, RUNNER).get("spec") or {}).get("source")
    values = ((source if isinstance(source, dict) else {}).get("helm") or {}).get("valuesObject")
    pinned = CHILDREN[RUNNER]["values_digest"]
    # A missing file or a non-dict valuesObject is a different failure: do not blame the digest.
    new = canonical_digest(values) if isinstance(values, dict) else pinned
    if new != pinned:
        message += (
            f"\n{RUNNER} valuesObject digest is now {new}, pinned {pinned}."
            f"\nIf the change is intended, set CHILDREN['{RUNNER}']['values_digest'] to the new value."
            f"\nRecompute (run from the repo root): {RECOMPUTE_COMMAND}"
        )
    raise AssertionError(message)


def identity_errors(tree: Path) -> list[str]:
    """Every child whose file is not exactly one `argoproj.io/Application` `argocd/<name>`."""
    errors = []
    for name in CHILDREN:
        path = tree / "applications" / f"{name}.yaml"
        documents = [d for d in yaml.safe_load_all(path.read_text()) if d] if path.is_file() else []
        identity = [
            (
                str(d.get("apiVersion", "")).split("/")[0],
                d.get("kind"),
                (d.get("metadata") or {}).get("namespace"),
                (d.get("metadata") or {}).get("name"),
            )
            for d in documents
        ]
        if identity != [("argoproj.io", "Application", "argocd", name)]:
            errors.append(name)
    return errors


def outside_root(tree: Path) -> list[str]:
    """Every child whose file root's `path` + `directory.include` does not select."""
    import fnmatch

    root = yaml.safe_load((tree / "projects" / "root.yaml").read_text())
    source = root["spec"]["source"]
    base = (tree / source.get("path", ".")).resolve()
    patterns = expand_braces((source.get("directory") or {}).get("include", "*"))
    missing = []
    for name in CHILDREN:
        path = (tree / "applications" / f"{name}.yaml").resolve()
        relative = path.relative_to(base).as_posix() if path.is_relative_to(base) else None
        if relative is None or not path.is_file() or not any(fnmatch.fnmatchcase(relative, p) for p in patterns):
            missing.append(name)
    return missing


def finalized(tree: Path) -> list[str]:
    return [name for name in CHILDREN if (load(tree, name).get("metadata") or {}).get("finalizers")]


def manifest_errors(tree: Path) -> list[str]:
    """Every `MANIFEST_DIGESTS` file missing or changed, and every extra file beside them."""
    errors = [
        relative
        for relative, digest in MANIFEST_DIGESTS.items()
        if not (tree / relative).is_file() or hashlib.sha256((tree / relative).read_bytes()).hexdigest() != digest
    ]
    directories = {(tree / relative).parent for relative in MANIFEST_DIGESTS}
    for directory in sorted(directories):
        for path in sorted(directory.glob("*")) if directory.is_dir() else []:
            relative = path.relative_to(tree).as_posix()
            if relative not in MANIFEST_DIGESTS:
                errors.append(relative)
    return sorted(errors)


def sources_of(document: dict) -> list[dict]:
    spec = document.get("spec") or {}
    listed = spec.get("sources") if isinstance(spec.get("sources"), list) else []
    single = [spec["source"]] if isinstance(spec.get("source"), dict) else []
    return [s for s in [*single, *listed] if isinstance(s, dict)]


def application_documents(tree: Path):
    """Every Application document under `applications/`, recursively (root recurses)."""
    for path in sorted((tree / "applications").rglob("*.yaml")):
        for document in yaml.safe_load_all(path.read_text()):
            if isinstance(document, dict) and document.get("kind") == "Application":
                yield path.relative_to(tree).as_posix(), document


def self_sourced_inside_root(tree: Path) -> list[str]:
    """Every `file: path` whose source reads this repository under root's own directories."""
    found = []
    for relative, document in application_documents(tree):
        for source in sources_of(document):
            path = str(source.get("path") or "").strip("/").removeprefix("./")
            if source.get("repoURL", "").rstrip("/").removesuffix(".git") != THIS_REPOSITORY or not path:
                continue
            if path.split("/")[0] in ("applications", "applicationsets"):
                found.append(f"{relative}: {path}")
    return found


def retired_repository_sources(tree: Path) -> list[str]:
    """Every `file: repoURL` still sourcing `yadgarhq/deploy`."""
    return [
        f"{relative}: {source.get('repoURL')}"
        for relative, document in application_documents(tree)
        for source in sources_of(document)
        if RETIRED_REPOSITORY in str(source.get("repoURL", ""))
    ]


SCALE_SET_CHART = "gha-runner-scale-set"


def scale_set_applications(tree: Path) -> list[str]:
    """Every Application under `applications/` whose source is the ARC scale-set chart, by name."""
    return sorted(
        (document.get("metadata") or {}).get("name")
        for _, document in application_documents(tree)
        if any(source.get("chart") == SCALE_SET_CHART for source in sources_of(document))
    )


def release_coupling_errors(tree: Path) -> list[str]:
    """Every scale set whose controller ServiceAccount does not name `arc`'s release and namespace.

    `estate-front-runner` and (ledger 1219) `post-merge-verifier-runner`; read by
    chart, so a third scale set is covered on the day it is added.
    """
    arc = load(tree, "arc")
    expected = {
        "namespace": ((arc.get("spec") or {}).get("destination") or {}).get("namespace"),
        "name": f"{(arc.get('metadata') or {}).get('name')}-gha-rs-controller",
    }
    errors = []
    for name in scale_set_applications(tree):
        runner = load(tree, name)
        values = (((runner.get("spec") or {}).get("source") or {}).get("helm") or {}).get("valuesObject") or {}
        if values.get("controllerServiceAccount") != expected:
            errors.append(name)
    return errors


# ADR-0829: the verifier's cluster-read identity runs workflow code only from
# the PRIVATE repository. A scale set registered against a public repository
# takes jobs from any workflow a collaborator pushes there.
VERIFIER_SERVICE_ACCOUNT = "post-merge-verifier"
VERIFIER_RUNNER = "post-merge-verifier-runner"
VERIFIER_CONFIG_URL = "https://github.com/yadgarhq/argocd-verify"


def scale_set_values(tree: Path, name: str) -> dict:
    return (((load(tree, name).get("spec") or {}).get("source") or {}).get("helm") or {}).get("valuesObject") or {}


def verifier_identity_errors(tree: Path) -> list[str]:
    """ADR-0829: every scale set running as the verifier SA registers against the private repository only,
    and the verifier's runner runs as that SA."""
    errors = []
    for name in scale_set_applications(tree):
        values = scale_set_values(tree, name)
        account = ((values.get("template") or {}).get("spec") or {}).get("serviceAccountName")
        if account == VERIFIER_SERVICE_ACCOUNT and values.get("githubConfigUrl") != VERIFIER_CONFIG_URL:
            errors.append(f"{name}: runs as {VERIFIER_SERVICE_ACCOUNT} but registers against {values.get('githubConfigUrl')!r}")
    runner = scale_set_values(tree, VERIFIER_RUNNER)
    if ((runner.get("template") or {}).get("spec") or {}).get("serviceAccountName") != VERIFIER_SERVICE_ACCOUNT:
        errors.append(f"{VERIFIER_RUNNER}: does not run as {VERIFIER_SERVICE_ACCOUNT}")
    return errors


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """A writable copy of the directories these gates read.

    No `applicationsets/` here: ledger 1270b retired that directory from the
    repository. `self_sourced_inside_root`'s guard still checks the name by
    string, generically, which needs no directory on disk to exist —
    `test_a_nested_application_sourcing_applicationsets_reddens` below proves
    that against a fabricated path, not a real copied tree.
    """
    tree = tmp_path / "tree"
    for directory in ("applications", "projects", "manifests"):
        shutil.copytree(REPOSITORY / directory, tree / directory)
    return tree


def mutate(tree: Path, name: str, change) -> None:
    path = tree / "applications" / f"{name}.yaml"
    document = yaml.safe_load(path.read_text())
    change(document)
    path.write_text(yaml.safe_dump(document))


# ── green on the repository ──────────────────────────────────────────────────


def test_every_child_is_its_row() -> None:
    print(f"[infra retire] {len(CHILDREN)} adopted child(ren) pinned to {SOURCE} + S0: {', '.join(CHILDREN)}")
    assert_clause_errors(REPOSITORY, [])


def test_every_child_is_the_application_root_adopts_by_name() -> None:
    assert identity_errors(REPOSITORY) == []


def test_root_selects_every_child() -> None:
    assert outside_root(REPOSITORY) == []


def test_no_child_carries_a_finalizer() -> None:
    assert finalized(REPOSITORY) == []


def test_the_directory_sources_are_deploys_bytes() -> None:
    print(f"[infra retire] {len(MANIFEST_DIGESTS)} manifest(s) under manifests/ compared to {SOURCE}")
    assert manifest_errors(REPOSITORY) == []


def test_no_application_sources_a_path_root_applies_itself() -> None:
    assert self_sourced_inside_root(REPOSITORY) == []


def test_no_application_sources_the_retired_repository() -> None:
    count = sum(len(sources_of(d)) for _, d in application_documents(REPOSITORY))
    print(f"[infra retire] {count} source(s) read under applications/, none may be {RETIRED_REPOSITORY}")
    assert count > 0
    assert retired_repository_sources(REPOSITORY) == []


def test_the_runner_names_arcs_release() -> None:
    assert release_coupling_errors(REPOSITORY) == []


def test_the_verifier_identity_runs_only_private_workflows() -> None:
    assert verifier_identity_errors(REPOSITORY) == []


def test_every_scale_set_is_read_for_the_coupling() -> None:
    """The coupling covers every `gha-runner-scale-set` Application, not one file by name."""
    scale_sets = scale_set_applications(REPOSITORY)
    print(f"[infra retire] {len(scale_sets)} scale-set Application(s) checked against arc's release: {scale_sets}")
    assert scale_sets == ["estate-front-runner", "post-merge-verifier-runner"]


# ── red cases ────────────────────────────────────────────────────────────────


def test_a_reintroduced_prune_reddens(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["spec"]["syncPolicy"]["automated"].update(prune=True))
    assert_clause_errors(copy, [("yadgar", "sync-policy")])


def test_tls_back_on_sixty_retries_reddens(copy: Path) -> None:
    mutate(copy, "tls", lambda d: d["spec"]["syncPolicy"]["retry"].update(limit=60))
    assert_clause_errors(copy, [("tls", "sync-policy")])


def test_a_dropped_retry_reddens(copy: Path) -> None:
    mutate(copy, "arc", lambda d: d["spec"]["syncPolicy"].pop("retry"))
    assert_clause_errors(copy, [("arc", "sync-policy")])


def test_a_dropped_sync_option_reddens(copy: Path) -> None:
    """`ServerSideApply=true` is what lets arc's four large CRDs apply at all."""
    mutate(copy, "arc", lambda d: d["spec"]["syncPolicy"]["syncOptions"].remove("ServerSideApply=true"))
    assert_clause_errors(copy, [("arc", "sync-policy")])


def test_prune_false_carried_over_reddens(copy: Path) -> None:
    mutate(
        copy,
        "estate-front",
        lambda d: d["metadata"]["annotations"].update({"argocd.argoproj.io/sync-options": "Prune=false"}),
    )
    assert_clause_errors(copy, [("estate-front", "annotations")])


def test_a_wave_on_yadgar_reddens(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["metadata"].update(annotations={"argocd.argoproj.io/sync-wave": "10"}))
    assert_clause_errors(copy, [("yadgar", "annotations")])


def test_a_moved_wave_reddens(copy: Path) -> None:
    mutate(copy, "estate-front-runner", lambda d: d["metadata"]["annotations"].update({"argocd.argoproj.io/sync-wave": "-10"}))
    assert_clause_errors(copy, [("estate-front-runner", "annotations")])


def test_tls_pointed_back_at_deploy_reddens(copy: Path) -> None:
    def back(d: dict) -> None:
        d["spec"]["source"].update(repoURL="https://github.com/yadgarhq/deploy", path="infra/tls")

    mutate(copy, "tls", back)
    assert_clause_errors(copy, [("tls", "source")])
    assert retired_repository_sources(copy) == ["applications/tls.yaml: https://github.com/yadgarhq/deploy"]


def test_yadgar_back_on_two_sources_reddens(copy: Path) -> None:
    def two(d: dict) -> None:
        chart = d["spec"].pop("source")
        chart["helm"] = {"valueFiles": ["$self/infra/yadgar/values.yaml"]}
        d["spec"]["sources"] = [
            chart,
            {"repoURL": "https://github.com/yadgarhq/deploy", "targetRevision": "main", "ref": "self"},
        ]

    mutate(copy, "yadgar", two)
    assert_clause_errors(copy, [("yadgar", "source")])
    assert retired_repository_sources(copy) == ["applications/yadgar.yaml: https://github.com/yadgarhq/deploy"]


def test_yadgar_with_a_value_file_beside_the_object_reddens(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["spec"]["source"]["helm"].update(valueFiles=["values.yaml"]))
    assert_clause_errors(copy, [("yadgar", "source")])


def test_yadgar_with_an_ignore_differences_entry_reddens(copy: Path) -> None:
    """The MariaDB entry masked nothing (ledger 1266 C1), and an ignore rule hides the divergence it covers."""
    entry = {
        "group": "k8s.mariadb.com",
        "kind": "MariaDB",
        "jsonPointers": ["/spec/rootPasswordSecretKeyRef/generate", "/spec/passwordSecretKeyRef/generate"],
    }
    mutate(copy, "yadgar", lambda d: d["spec"].update(ignoreDifferences=[entry]))
    assert_clause_errors(copy, [("yadgar", "unchanged")])


def test_a_moved_destination_reddens(copy: Path) -> None:
    mutate(copy, "estate-front", lambda d: d["spec"]["destination"].update(namespace="yadgar"))
    assert_clause_errors(copy, [("estate-front", "unchanged")])


def test_a_changed_runner_value_reddens(copy: Path) -> None:
    mutate(copy, "estate-front-runner", lambda d: d["spec"]["source"]["helm"]["valuesObject"].update(maxRunners=3))
    assert_clause_errors(copy, [("estate-front-runner", "source")])


def test_runner_values_back_in_a_string_reddens(copy: Path) -> None:
    def string(d: dict) -> None:
        helm = d["spec"]["source"]["helm"]
        helm["values"] = yaml.safe_dump(helm.pop("valuesObject"))

    mutate(copy, "estate-front-runner", string)
    assert_clause_errors(copy, [("estate-front-runner", "source")])


def test_changed_arc_sizing_reddens(copy: Path) -> None:
    mutate(
        copy,
        "arc",
        lambda d: d["spec"]["source"]["helm"]["valuesObject"]["resources"]["limits"].update(memory="512Mi"),
    )
    assert_clause_errors(copy, [("arc", "source")])


def test_a_missing_child_reddens(copy: Path) -> None:
    (copy / "applications" / "tls.yaml").unlink()
    assert identity_errors(copy) == ["tls"]
    assert outside_root(copy) == ["tls"]
    assert {clause for name, clause in child_clause_errors(copy) if name == "tls"} == {
        "annotations",
        "sync-policy",
        "source",
        "unchanged",
    }


def test_a_renamed_child_reddens(copy: Path) -> None:
    mutate(copy, "arc", lambda d: d["metadata"].update(name="arc-controller"))
    assert identity_errors(copy) == ["arc"]
    assert release_coupling_errors(copy) == ["estate-front-runner", "post-merge-verifier-runner"]


def test_a_finalizer_reddens(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["metadata"].update(finalizers=["resources-finalizer.argocd.argoproj.io"]))
    assert finalized(copy) == ["yadgar"]


def test_an_edited_manifest_reddens(copy: Path) -> None:
    """A byte, not a field: prettier or end-of-file-fixer rewriting the copy is caught too."""
    path = copy / "manifests" / "tls" / "ca-preflight.yaml"
    path.write_bytes(path.read_bytes() + b"\n")
    assert manifest_errors(copy) == ["manifests/tls/ca-preflight.yaml"]


def test_an_extra_manifest_reddens(copy: Path) -> None:
    (copy / "manifests" / "estate-front" / "extra.yaml").write_text("apiVersion: v1\nkind: ConfigMap\n")
    assert manifest_errors(copy) == ["manifests/estate-front/extra.yaml"]


def test_a_directory_source_under_applications_reddens(copy: Path) -> None:
    """Root's include glob lets `*` cross `/`, so root would apply `applications/tls/*` itself."""
    shutil.copytree(copy / "manifests" / "tls", copy / "applications" / "tls")
    mutate(copy, "tls", lambda d: d["spec"]["source"].update(path="applications/tls"))
    assert self_sourced_inside_root(copy) == ["applications/tls.yaml: applications/tls"]


def test_a_nested_application_sourcing_applicationsets_reddens(copy: Path) -> None:
    (copy / "applications" / "sub").mkdir()
    (copy / "applications" / "sub" / "x.yaml").write_text(
        "apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: x\n  namespace: argocd\n"
        "spec:\n  sources:\n    - repoURL: https://github.com/yadgarhq/argocd.git\n"
        "      targetRevision: main\n      path: ./applicationsets\n"
    )
    assert self_sourced_inside_root(copy) == ["applications/sub/x.yaml: applicationsets"]


def test_a_runner_pointed_at_another_controller_reddens(copy: Path) -> None:
    mutate(
        copy,
        "estate-front-runner",
        lambda d: d["spec"]["source"]["helm"]["valuesObject"]["controllerServiceAccount"].update(namespace="arc"),
    )
    assert release_coupling_errors(copy) == ["estate-front-runner"]


def test_the_verifier_runner_registered_against_a_public_repository_reddens(copy: Path) -> None:
    mutate(
        copy,
        VERIFIER_RUNNER,
        lambda d: d["spec"]["source"]["helm"]["valuesObject"].update(githubConfigUrl="https://github.com/yadgarhq/argocd"),
    )
    assert verifier_identity_errors(copy) == [
        f"{VERIFIER_RUNNER}: runs as {VERIFIER_SERVICE_ACCOUNT} but registers against 'https://github.com/yadgarhq/argocd'"
    ]


def test_another_scale_set_running_as_the_verifier_reddens(copy: Path) -> None:
    mutate(
        copy,
        "estate-front-runner",
        lambda d: d["spec"]["source"]["helm"]["valuesObject"]["template"]["spec"].update(serviceAccountName=VERIFIER_SERVICE_ACCOUNT),
    )
    assert verifier_identity_errors(copy) == [
        f"estate-front-runner: runs as {VERIFIER_SERVICE_ACCOUNT} but registers against 'https://github.com/yadgarhq/estate'"
    ]


def test_the_verifier_runner_on_another_service_account_reddens(copy: Path) -> None:
    mutate(
        copy,
        VERIFIER_RUNNER,
        lambda d: d["spec"]["source"]["helm"]["valuesObject"]["template"]["spec"].update(serviceAccountName="default"),
    )
    assert verifier_identity_errors(copy) == [f"{VERIFIER_RUNNER}: does not run as {VERIFIER_SERVICE_ACCOUNT}"]


def test_the_verifier_runner_pointed_at_another_controller_reddens(copy: Path) -> None:
    mutate(
        copy,
        "post-merge-verifier-runner",
        lambda d: d["spec"]["source"]["helm"]["valuesObject"]["controllerServiceAccount"].update(name="gha-rs-controller"),
    )
    assert release_coupling_errors(copy) == ["post-merge-verifier-runner"]


def test_sources_beside_source_reddens(copy: Path) -> None:
    """Argo reads `sources` when both are set, so a `sources` left beside `source` wins."""
    mutate(
        copy,
        "yadgar",
        lambda d: d["spec"].update(sources=[{"repoURL": THIS_REPOSITORY, "targetRevision": "main", "ref": "self"}]),
    )
    assert_clause_errors(copy, [("yadgar", "source")])


def test_a_release_name_on_the_runner_reddens(copy: Path) -> None:
    """A `releaseName` moves every object the chart names after its release."""
    mutate(copy, "estate-front-runner", lambda d: d["spec"]["source"]["helm"].update(releaseName="runner"))
    assert_clause_errors(copy, [("estate-front-runner", "source")])


def test_a_stale_values_digest_failure_prints_the_new_digest_and_the_recompute_command(copy: Path) -> None:
    """Yaadgaar 640: an image bump reddens 15 tests; the message must say how to repin."""
    mutate(copy, "estate-front-runner", lambda d: d["spec"]["source"]["helm"]["valuesObject"].update(maxRunners=3))
    actual = canonical_digest(load(copy, "estate-front-runner")["spec"]["source"]["helm"]["valuesObject"])
    with pytest.raises(AssertionError) as raised:
        assert_clause_errors(copy, [])
    message = str(raised.value)
    assert actual in message
    assert CHILDREN["estate-front-runner"]["values_digest"] in message
    assert RECOMPUTE_COMMAND in message
    assert "applications/estate-front-runner.yaml" in RECOMPUTE_COMMAND


def test_a_matching_values_digest_failure_carries_no_repin_hint(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["spec"]["syncPolicy"]["automated"].update(prune=True))
    with pytest.raises(AssertionError) as raised:
        assert_clause_errors(copy, [])
    assert RECOMPUTE_COMMAND not in str(raised.value)


def test_the_recompute_command_prints_the_pinned_digest_on_the_repository() -> None:
    """The printed command works as printed: on main data it yields the pinned digest."""
    result = subprocess.run(RECOMPUTE_COMMAND, shell=True, cwd=REPOSITORY, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == CHILDREN["estate-front-runner"]["values_digest"]


def test_the_clause_assertion_compares_name_and_clause_exactly(copy: Path) -> None:
    mutate(copy, "yadgar", lambda d: d["spec"]["syncPolicy"]["automated"].update(prune=True))
    assert_clause_errors(copy, [("yadgar", "sync-policy")])
    with pytest.raises(AssertionError):
        assert_clause_errors(copy, [("yadgar", "source")])  # same length, wrong clause
    with pytest.raises(AssertionError):
        assert_clause_errors(copy, [("yadgar", "sync-policy")] * 2)  # same set, wrong list


def test_no_repin_hint_when_the_runner_values_are_missing_or_not_a_mapping(copy: Path) -> None:
    mutate(copy, RUNNER, lambda d: d["spec"]["source"]["helm"].update(valuesObject="not a mapping"))
    with pytest.raises(AssertionError) as raised:
        assert_clause_errors(copy, [])
    assert RECOMPUTE_COMMAND not in str(raised.value)
    (copy / "applications" / f"{RUNNER}.yaml").unlink()
    with pytest.raises(AssertionError) as raised:
        assert_clause_errors(copy, [])
    assert RECOMPUTE_COMMAND not in str(raised.value)
