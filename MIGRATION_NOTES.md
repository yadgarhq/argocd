# Migration notes

Steps this repository needs from a person. Argo manages Argo, so a change here
is not live when it merges — `applications/argocd.yaml` is deliberately not
`automated`. Its first sync ran once, 2026-10-02 06:51Z, by hand under a
throwaway kubeconfig minified to the `kind-yadgar` context with its namespace
set to `argocd` (`argocd app sync argocd --core --kube-context kind-yadgar`;
the form in "The sync timeout is raised to 25200 s" § "Apply" below), but that
does not make later changes land on their own: the Application stays manual,
so every change here still needs an operator to sync it by hand. Each section
below says what it
needs that sync for; the ruling on when to run it belongs to the operator and
is argued in `plans/argocd-adoption-sync.md` in `yadgarhq/docs`.

## The ARC scale-set health rule (ledger 745)

`install/values.yaml` gained
`resource.customizations.health.actions.github.com_AutoscalingRunnerSet` under
`configs.cm`, in #22 (`afc5c08`) — well before `Application/argocd`'s first
sync (above). **It is live, not inert.** MEASURED 2026-10-02: the live
`argocd-cm` already carries the Lua for this key, not empty, and
`Application/estate-front-runner`'s `AutoscalingRunnerSet` resource already
reads `Healthy` with a message — the pass this section's own "Verify" steps
below describe. Both landed with that first sync, since this key predates it.

The pod restart already happened too: the 2026-10-02 06:51Z sync (above)
recreated `argocd-application-controller`, `argocd-repo-server`,
`argocd-server` and `argocd-applicationset-controller`, and kept
`argocd-redis`. The ledger-1224 sync that lands 25200 (below) recreates the
same four, the same way — through
`checksum/cmd-params`, which all four carry (measured 2026-10-02) and
`argocd-redis` does not.

`checksum/cm`, the mechanism a `configs.cm` edit like this one actually
exercises, is narrower: only `argocd-server`, `argocd-repo-server` and
`argocd-application-controller` carry it (measured 2026-10-02) — that is what
the adoption brief measured, and it applies to **every** `configs.cm` edit, not
to this one specially. `argocd-applicationset-controller` carries no
`checksum/cm` annotation, so an isolated `configs.cm` edit would not have
rolled it. The first sync recreated it anyway. Which pod-template difference
caused that was not isolated. It was not a `configs.params` data change: the
ConfigMap already matched git after the 2026-10-01 patch.

### Verify the rule

`argocd admin settings resource-overrides health` evaluates the rule exactly as
the controller would, against a file. It logs informer startup in every run,
but against a kubeconfig whose only server is unreachable it returns the same
verdict with no connection error (measured 2026-10-02), so it does not contact
the cluster; every invocation here carries `--kube-context kind-yadgar`
anyway. The same command against a kubeconfig holding no clusters at all also
returns the identical `STATUS`/`MESSAGE` for the healthy case below, and
`Progressing` for a `status.phase: Pending` input (both measured 2026-10-02).
INFERRED, not measured, that it applies nothing: no log line proves it writes
nothing, though never contacting the cluster makes that more likely. Run this
anyway — it is the check that turns "the Lua looks right" into "the Lua
returns what I expect".

```bash
# The rule, as a ConfigMap the CLI can read. Rendering it is what proves the
# chart puts the key where Argo looks for it. Purely local, but pinned anyway:
# `helm template` takes `--kube-context` too.
helm template argocd argo-cd --repo https://argoproj.github.io/argo-helm \
  --version 8.6.1 -n argocd -f install/values.yaml --kube-context kind-yadgar \
  | yq 'select(.kind == "ConfigMap" and .metadata.name == "argocd-cm")' > /tmp/argocd-cm.yaml

# The live scale set, read-only.
kubectl --context kind-yadgar -n estate-front get autoscalingrunnerset estate-front -o yaml > /tmp/ars.yaml

# Takes the two files above; does not contact the cluster (see above) —
# pinned anyway.
argocd admin settings resource-overrides health /tmp/ars.yaml \
  --argocd-cm-path /tmp/argocd-cm.yaml --kube-context kind-yadgar
# STATUS: Healthy
# MESSAGE: phase Running: the listener exists and 0 runner(s) are up. Zero is
#          the correct idle state under minRunners: 0.
```

Then edit `/tmp/ars.yaml` — set `status.phase` to `Pending`, or delete the
`status` block entirely — and run it again. It must report **Progressing**, with
a message naming the phase. A rule that reports Healthy for both is a rule that
has not been installed; check the key name, which is one string with dots in the
group and a single underscore before the kind.

`argocd` IS installed on this host now (v3.4.6), and the command above WAS run
this session (2026-10-02): `STATUS: Healthy` / `MESSAGE: phase Running: the
listener exists and 0 runner(s) are up. Zero is the correct idle state under
minRunners: 0.` — matching the expected output above exactly. That result came
from the `--argocd-cm-path` file: the same command against a kubeconfig with
no clusters returns the identical output (measured 2026-10-02). Earlier, when
this section was first written, `argocd` was not installed, and
what was run instead was the Lua extracted back out of `install/values.yaml`
and evaluated with a stock Lua interpreter against the real live object's JSON
and six mutations of it. That proved the logic and the phase values; it did
not prove Argo loads the key, because only Argo can prove that — which the
command above, now run for real, does.

### Checks after any sync

```bash
# The key reached the live ConfigMap.
kubectl --context kind-yadgar -n argocd get cm argocd-cm \
  -o jsonpath='{.data.resource\.customizations\.health\.actions\.github\.com_AutoscalingRunnerSet}'
# the Lua, not empty

# The scale set now carries a health status. It carried NONE before this.
# NOT a kubectl read of `.status.resources[].health`: Argo v3 does not persist
# per-resource health onto the Application CR by default
# (`controller.resource.health.persist` is unset here, measured 2026-10-02),
# so that field reads empty whether the rule loaded or not — a kubectl read of
# it would report a working rule as broken. `argocd app get --core` computes
# health live instead of reading the persisted (here, absent) field.
(
  set -eu
  TMPKC=$(mktemp)
  trap 'rm -f "$TMPKC"' EXIT
  kubectl config view --minify --flatten --context kind-yadgar > "$TMPKC"
  [ -s "$TMPKC" ] || exit 1
  kubectl --kubeconfig "$TMPKC" config set-context kind-yadgar --namespace argocd
  KUBECONFIG="$TMPKC" argocd app get estate-front-runner --core --kube-context kind-yadgar -o json \
    | jq -r '.status.resources[] | select(.kind=="AutoscalingRunnerSet") | .health | "\(.status) — \(.message)"'
)
# Healthy — phase Running: the listener exists and 0 runner(s) are up. …
```

**`Healthy` with a MESSAGE is the pass, and the message is the whole point.**
Before this change that field was absent, and an absent health status is what
Argo aggregates as green. A `Healthy` with no message means the rule did not
load and nothing changed.

### What this rule does not tell you

`phase: Running` means the `AutoscalingListener` **resource** exists, not that
its pod is working. A listener that exists and crash-loops leaves this rule
reporting Healthy. That case cannot be reached from this object by any Argo
health rule: the listener lives in `arc-systems`, carries no ownerReferences,
and does not appear in the Application's resource list at all. It wants an alert
on the listener pod, beside the ones in `deploy/infra/prometheus.yaml`, and this
change does not build one.

There is deliberately **no rule for `AutoscalingListener`**. Its CRD status
schema is `type: object` with no properties, so the API server prunes everything
the controller writes and `.status` is permanently `{}`. There is nothing for a
rule to read.

### Do not make the `argocd` Application automated

Already refused by `applications/argocd.yaml`'s own comment and by
`bootstrap-automation.md`. With `selfHeal` on, the `checksum/cm` mechanism turns
every edit to this file into an unattended restart of the component that would
have to fix itself.

## E3 — root adopts the six operator Applications (ADR-0824)

**What the merge does.** It adds `applications/cert-manager.yaml`,
`keda.yaml`, `mariadb-operator.yaml`, `mariadb-operator-crds.yaml`,
`envoy-gateway.yaml` and `prometheus.yaml`. Each `spec` is byte-identical to
`yadgarhq/deploy`'s `infra/<name>.yaml` at `fa7ccb5`. The only metadata change
is that E1's `Prune=false` annotation is absent. `root` selects the files through
its `{applications,applicationsets}/*.yaml` include and auto-syncs them.

**How the adoption works.** `root` applies each Application to the live object
with the same name in `argocd`. The apply keeps the uid and writes root's
tracking-id, `root:argoproj.io/Application:argocd/<name>`. The live objects
were last applied client-side by `infra`, and their
`kubectl.kubernetes.io/last-applied-configuration` holds
`argocd.argoproj.io/sync-options: Prune=false` (read 2026-10-01). So root's
three-way merge deletes the annotation, because the new copy does not declare
it.

**ORDERING CONTRACT.** Merge only AFTER `yadgarhq/deploy`'s E2 has merged and
its post-merge checks passed. Then merge promptly. Between the two merges the
six Applications are unowned, and only `Prune=false` protects them. If E3 merged
while `infra` still declared the six, both Applications would claim them and
overwrite each other's tracking-id on every sync.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. E2 has synced: each of the six still exists, still carries Prune=false,
#    and its tracking-id still names infra. infra is OutOfSync with exactly
#    these six requiring a prune. Any other state → STOP.
for app in cert-manager keda mariadb-operator mariadb-operator-crds envoy-gateway prometheus; do
  kubectl --context kind-yadgar -n argocd get application "$app" \
    -o jsonpath='{.metadata.name} {.metadata.uid} {.metadata.annotations.argocd\.argoproj\.io/sync-options} {.metadata.annotations.argocd\.argoproj\.io/tracking-id}{"\n"}'
done
kubectl --context kind-yadgar -n argocd get application infra -o json \
  | jq -r '.status.resources[] | select(.requiresPruning == true) | "\(.kind)/\(.name)"' | sort

# 2. root Synced/Healthy, sourcing yadgarhq/argocd main, prune on.
kubectl --context kind-yadgar -n argocd get application root \
  -o jsonpath='{.status.sync.status}/{.status.health.status} {.status.sync.revision} {.spec.source.repoURL}@{.spec.source.targetRevision} prune={.spec.syncPolicy.automated.prune}{"\n"}'
```

Expected uids, recorded at E1 and unchanged since:

| Application             | uid                                    |
| ----------------------- | -------------------------------------- |
| `cert-manager`          | `803a0a98-29a9-4ef0-b556-3a1a3754a7ea` |
| `keda`                  | `1ffb7cc6-cb58-4185-90b0-7eb00d854e89` |
| `mariadb-operator`      | `6e907a55-222c-45b7-8aa4-4ce5a2102bc6` |
| `mariadb-operator-crds` | `47326d8d-6b64-45c7-92c2-05e170a32631` |
| `envoy-gateway`         | `c997c5d8-220b-481f-b23f-e01dbbad549d` |
| `prometheus`            | `97638c3b-9b12-431f-a2f3-4e96f8ae7a7b` |

Read 2026-10-01, before E2: `root` was `Synced`/`Healthy` at `819d5f8`, with
`automated: {prune: true, selfHeal: true}` and two resources,
`Application/argocd` and `ApplicationSet/yadgar-modules`. It does not track the
six yet, so its prune cannot touch them in the window.

### After this merge — read-only

`root` polls git, so allow a few minutes for it to see the merge.

```bash
# 1. root synced the merge: Synced/Healthy at the merge sha, eight resources.
kubectl --context kind-yadgar -n argocd get application root \
  -o jsonpath='{.status.sync.status}/{.status.health.status} {.status.sync.revision}{"\n"}'
kubectl --context kind-yadgar -n argocd get application root -o json \
  | jq -r '.status.resources[] | "\(.kind)/\(.name) \(.status)"'
# expect: Application/argocd, ApplicationSet/yadgar-modules and the six
#         Applications, each Synced. (Read at the time of this merge.
#         Ledger 1270b later retired ApplicationSet/yadgar-modules — a
#         verification run after that merge lists every Application root
#         selects, without the ApplicationSet.)

# 2. Each of the six: SAME uid as the table, tracking-id now
#    root:argoproj.io/Application:argocd/<name>, NO sync-options annotation,
#    and the Application itself Synced/Healthy.
for app in cert-manager keda mariadb-operator mariadb-operator-crds envoy-gateway prometheus; do
  kubectl --context kind-yadgar -n argocd get application "$app" \
    -o jsonpath='{.metadata.name} {.metadata.uid} [{.metadata.annotations.argocd\.argoproj\.io/sync-options}] {.metadata.annotations.argocd\.argoproj\.io/tracking-id} {.status.sync.status}/{.status.health.status}{"\n"}'
done

# 3. infra let go: Synced again, nothing requiring a prune.
kubectl --context kind-yadgar -n argocd get application infra \
  -o jsonpath='{.status.sync.status}/{.status.health.status}{"\n"}'
kubectl --context kind-yadgar -n argocd get application infra -o json \
  | jq -r '.status.resources[] | select(.requiresPruning == true) | "\(.kind)/\(.name)"'
# expect: Synced/Healthy and no line from the second command.

# 4. No SharedResourceWarning on root or infra.
for a in root infra; do
  kubectl --context kind-yadgar -n argocd get application "$a" \
    -o jsonpath='{.metadata.name} {.status.conditions[*].type}{"\n"}'
done

# 5. K4: still 14 Applications in argocd.
kubectl --context kind-yadgar -n argocd get applications --no-headers | wc -l
```

Also re-run reads 4 and 5 of `yadgarhq/deploy`'s `## E2` notes: K6 still 52
CRDs with the same hash, and every operator Deployment's uid and generation
unchanged.

If the `sync-options` annotation survives on a live object, STOP. Do not add
`Prune=false` to the copy here, because a later step must be able to prune the
old Application. Report it instead.

**Rollback — NOT a plain revert.** `root` runs `automated.prune: true`, and the
copies here carry no `Prune=false`. Reverting this merge makes `root` prune the
six live `Application` objects, which loses their uids. Their operators keep
running, because no Application carries a finalizer, but they run unowned. Do
not revert `yadgarhq/deploy`'s E2 after this merge either: `infra` and `root`
would both declare the six. To undo a bad copy, fix it forward here. If the
Applications must leave `root`, first put `Prune=false` on the six copies
in one merge, and delete them in a second merge.

## The post-merge verifier

`scripts/verify_handover.py` replaces the per-merge scratch scripts of the
operators handover. README.md, "Post-merge verification", says what it checks.
This repository holds the script, its tests and its read-only identity. **It
holds no workflow, and no runner registers against it, deliberately**: the
scheduled run lives in a private repository, `yadgarhq/argocd-verify`, whose
files are below. From step 3 (ledger 1219) this repository does declare that
runner's scale set, `applications/post-merge-verifier-runner.yaml`, which
registers against `argocd-verify` only.

### What merging this does on its own

`root` creates `Application/post-merge-verifier`, which syncs
`verifier/manifests/`: Namespace `post-merge-verifier`, ServiceAccount
`post-merge-verifier`, and ClusterRole and ClusterRoleBinding
`post-merge-verifier`. The role is get/list/watch, names every group and
resource, and has no `secrets`. It does read ConfigMap data. Nothing runs as
the ServiceAccount until the steps below are done. No pod rolls.

```bash
# After the merge, read-only:
kubectl --context kind-yadgar -n argocd get application post-merge-verifier \
  -o jsonpath='{.status.sync.status}/{.status.health.status}{"\n"}'
kubectl --context kind-yadgar auth can-i list secrets \
  --as=system:serviceaccount:post-merge-verifier:post-merge-verifier -A   # expect: no
kubectl --context kind-yadgar auth can-i list deployments.apps \
  --as=system:serviceaccount:post-merge-verifier:post-merge-verifier -A   # expect: yes
```

### Why not the existing runner, and why not this repository

Read on kind-yadgar, 2026-10-01, with `get` only:

- The only scale set, `estate-front/estate-front`, registers against
  `https://github.com/yadgarhq/estate`. A workflow elsewhere cannot target it.
- Its namespace's `estate-front-egress` policy excludes `10.96.0.0/16` and
  `10.89.4.0/24`, so it denies the API server at `10.96.0.1:443` and
  `10.89.4.2:6443`. kindnet enforces it (ADR-0688; see "The verifier egress
  policy" below).
- Its pods hold the `estate` environment's secrets. Binding cluster read there
  widens the most sensitive pod in the estate.

**A runner registered against `yadgarhq/argocd` is not safe either.** This
repository is public, on the free plan. Any workflow can name a self-hosted
label, and a collaborator's branch push runs it with no approval; a
repository-level runner cannot be limited to one workflow, and a test that
greps `runs-on:` guards nothing. The only real guards would be the fork
approval policy (`all_external_contributors`, which must stay at least that
strict) and trust in every collaborator. So the runner registers against a
private repository that runs this verifier and nothing else, and only its
collaborators can push a workflow to it. Disable forking on it.

### The trigger: polling, not a dispatch

`yadgarhq/argocd`'s `GITHUB_TOKEN` cannot dispatch a workflow in another
repository. A dispatch would need a GitHub App key stored in this public
repository's secrets, with write on the private one, reachable from every
workflow here. Polling needs no credential outside the private repository:
its own `GITHUB_TOKEN` reads this public repository's `main`. The workflow
runs every 10 minutes, compares `main`'s sha with the sha stored beside the
last snapshot, and does nothing more when it has not moved. Costs: up to 10
minutes plus GitHub's schedule delay of latency, one runner pod per poll (the
self-hosted runner bills no minutes), and several merges between two polls are
verified together, which `wait --revision` accepts because it takes a later
commit on `main`.

### Steps, in order (each needs a person)

1. **Max creates the private repository and the GitHub App.**
   - `yadgarhq/argocd-verify`, private, forking disabled.
   - A GitHub App installed on that repository only. Repository permissions,
     per ARC's "Authenticating ARC to the GitHub API"
     (<https://docs.github.com/en/actions/tutorials/use-actions-runner-controller/authenticate-to-the-api>,
     read 2026-10-01): **Administration: Read and write** ("only required when
     configuring Actions Runner Controller to register at the repository
     scope") and **Metadata: Read-only**. No organization permissions.
   - **Administration read and write is high-value**: it can change the
     repository's settings and delete it. Its key lives in the cluster Secret
     below, so anyone who can read Secrets in `post-merge-verifier` holds it.
     Installing it on the one private repository bounds that to that
     repository.

2. **The Secret**, created by hand:

   ```bash
   kubectl --context kind-yadgar -n post-merge-verifier create secret generic argocd-verify-github \
     --from-literal=github_app_id=<APP_ID> \
     --from-literal=github_app_installation_id=<INSTALLATION_ID> \
     --from-file=github_app_private_key=<KEY_FILE>
   ```

3. **A reviewed PR in this repository** adding the runner Application and the
   role addition, together. `root` then also tracks the AutoscalingRunnerSet,
   so the verifier lists it, and the role must grant that in the SAME PR or
   the next snapshot fails as Forbidden.

   **Done by the ledger 1219 pull request; merging it is the person's step,
   and only after step 2.** Create the Secret
   `post-merge-verifier/argocd-verify-github` BEFORE the merge, so the
   controller registers the scale set on its first reconcile.
   The applied copy is the only copy: read
   `applications/post-merge-verifier-runner.yaml` and the `actions.github.com`
   rule in `verifier/manifests/clusterrole.yaml`, not a snippet here. What it
   pins, each read on 2026-10-08:

   - Chart `gha-runner-scale-set` 0.14.2 (OCI digest
     `sha256:579e3a1bdf4032b3c3de3e9b0880a4a6d3c1989a67c06010f680c1cc49524d11`),
     the same version as `estate-front-runner` and as the live controller
     (`ghcr.io/actions/gha-runner-scale-set-controller:0.14.2`).
   - Runner image
     `ghcr.io/actions/actions-runner@sha256:4ffadc0002b2581327e06101fc8c06cd189232baf79fe561fac9caeb76f5e807`,
     the multi-arch index of `:2.338.0`. It carries `git version 2.55.0`, run
     in the image, so `wait --require-ancestry` can start.
   - `runnerScaleSetName: argocd-verify` (the `runs-on:` label),
     `githubConfigSecret: argocd-verify-github`,
     `serviceAccountName: post-merge-verifier`, `minRunners: 0`,
     `maxRunners: 1`, and `controllerServiceAccount`
     `arc-systems/arc-gha-rs-controller` (the live controller's
     ServiceAccount).
   - `argocd.argoproj.io/sync-wave: "1"`, which the earlier snippet here did
     not have: after `arc` (-10, the CRD) and `post-merge-verifier` (0, the
     namespace and the ServiceAccount). Root assesses no child Application's
     health, so the wave orders the apply only; `retry` covers the rest.
   - The role names all four ARC plurals. `REQUIRED` in
     `scripts/tests/test_verify_handover.py` gains the three the script
     skips. Their CRD schemas hold Secret names, never a runner credential.

   Two gates moved with it. `scripts/tests/test_infra_children.py` checks the
   `arc` release coupling on every `gha-runner-scale-set` Application, not on
   `estate-front-runner` alone. `scripts/runner_image_pinned.py` still holds
   every scale-set runner image to a digest. `--verify-signature` skips one
   repository, exactly `ghcr.io/actions/actions-runner@`, and only in
   `post-merge-verifier-runner.yaml`: GitHub's runner image is pinned and NOT
   signature-checked there. A lookalike repository, any other third-party
   image, or the same image in `estate-front-runner.yaml` is still asked, and
   still fails. A test also holds ADR-0829: a scale set running as
   `post-merge-verifier` registers against `yadgarhq/argocd-verify` only.

   **What merging step 3 does.** `root` creates
   `Application/post-merge-verifier-runner`. It syncs a Role and a
   RoleBinding (`argocd-verify-gha-rs-manager`, for the controller) and
   `AutoscalingRunnerSet/argocd-verify`, all in `post-merge-verifier`. The
   `post-merge-verifier` Application widens the ClusterRole by the three ARC
   plurals. Then:

   - **With the Secret in place (the intended order):** the controller
     registers the scale set with GitHub and creates the listener pod in
     `arc-systems`. The AutoscalingRunnerSet reaches phase `Running`.
   - **If the merge lands first by mistake:** no listener starts. The
     Application reads Synced and **Progressing** (the AutoscalingRunnerSet
     health rule in `install/values.yaml`), and the controller log in
     `arc-systems` names the missing Secret. Create the Secret; the
     controller then catches up.
   - **`minRunners: 0`:** no runner pod exists until a job is queued. The
     first runner pod comes with the first `verify.yaml` run, after step 4.

   ```bash
   # Before the merge, read-only:
   kubectl --context kind-yadgar diff -f applications/post-merge-verifier-runner.yaml
   kubectl --context kind-yadgar apply --dry-run=server -f verifier/manifests/clusterrole.yaml
   # After the merge, read-only:
   kubectl --context kind-yadgar -n argocd get application post-merge-verifier-runner \
     -o jsonpath='{.status.sync.status}/{.status.health.status}{"\n"}'
   kubectl --context kind-yadgar -n post-merge-verifier get autoscalingrunnersets \
     -o custom-columns=NAME:.metadata.name,PHASE:.status.phase,RUNNERS:.status.currentRunners
   kubectl --context kind-yadgar -n arc-systems get autoscalinglisteners,pods
   kubectl --context kind-yadgar -n arc-systems logs deploy/arc-gha-rs-controller --since=15m | grep argocd-verify
   for r in autoscalingrunnersets ephemeralrunnersets ephemeralrunners autoscalinglisteners; do
     kubectl --context kind-yadgar auth can-i list "$r.actions.github.com" \
       --as=system:serviceaccount:post-merge-verifier:post-merge-verifier -A   # expect: yes
   done
   ```

   **NEEDS-MAX, in order:**

   1. Before the merge: the Secret `argocd-verify-github` in
      `post-merge-verifier` (step 2). It was absent on 2026-10-08. Check it
      by name only, never its data:

      ```bash
      kubectl --context kind-yadgar -n post-merge-verifier get secret argocd-verify-github -o name
      ```

   2. Merge the pull request. Wait for phase `Running` and one listener pod
      for `argocd-verify` in `arc-systems`.
   3. Step 4: `VERIFY_ENABLED=true`, only once that listener is up.

   **Rollback.** Root has no `prune`, and the Application carries no
   `resources-finalizer`. So a git revert leaves the live Application and its
   objects in place, and deleting the Application orphans its objects rather
   than deleting them. Delete `VERIFY_ENABLED` first, so no job is queued.
   Then, after the revert merges, delete each object by name, in this order,
   while `arc` still runs:

   ```bash
   gh-personal variable delete VERIFY_ENABLED --repo yadgarhq/argocd-verify
   # 1. The Application first, so self-heal stops recreating the scale set.
   kubectl --context kind-yadgar -n argocd delete application post-merge-verifier-runner
   # 2. The scale set. The controller removes its listener and runner sets, then
   #    takes the cleanup-protection finalizer off the Role and the RoleBinding.
   kubectl --context kind-yadgar -n post-merge-verifier delete autoscalingrunnerset argocd-verify
   # 3. The Role and the RoleBinding. The controller does NOT delete them.
   kubectl --context kind-yadgar -n post-merge-verifier delete rolebinding argocd-verify-gha-rs-manager
   kubectl --context kind-yadgar -n post-merge-verifier delete role argocd-verify-gha-rs-manager
   kubectl --context kind-yadgar -n post-merge-verifier get autoscalingrunnersets,roles,rolebindings   # expect: none left
   # 4. Only now the Secret: the controller needed it to deregister the scale
   #    set from GitHub while AutoscalingRunnerSet/argocd-verify was deleted.
   kubectl --context kind-yadgar -n post-merge-verifier delete secret argocd-verify-github
   ```

   Then uninstall the GitHub App from `yadgarhq/argocd-verify` (the App's
   settings, "Install App"), so its Administration-write key stops being a
   live credential. Keep the Secret until the AutoscalingRunnerSet is gone:
   deleted first, the controller cannot deregister the scale set, and a
   stale runner registration stays on `argocd-verify`.

   The chart puts the finalizer `actions.github.com/cleanup-protection` on
   the Role and the RoleBinding. Only the `arc` controller takes it off, when
   the scale set is deleted, and it only takes the finalizer off: ARC
   0.14.2's `removeManagerRoleFinalizer` and
   `removeManagerRoleBindingFinalizer` call `RemoveFinalizer`, never `Delete`
   (`autoscalingrunnerset_controller.go`, read 2026-10-08). With `arc` gone,
   both stay `Terminating` (see "Removing it again"). The same revert narrows
   the ClusterRole: `post-merge-verifier` self-heals it on its next sync.

   **If the Secret is missing, this Application is not Healthy.**
   Anything that waits on every Application under root (the verifier's own
   `wait` and `diff`, which FAIL a non-Healthy Application) stays pending or
   red until the Secret is in and the scale set reaches `Running`.

4. **Create the private repository's files** (below), then set its variable
   `VERIFY_ENABLED` to `true` once the scale set's listener is up:

   ```bash
   gh-personal variable set VERIFY_ENABLED --body true --repo yadgarhq/argocd-verify
   ```

   The first run has no baseline. Its summary says "BASELINE ONLY", and it
   compares nothing. The next move of `main` is the first real check.

   **A red run stays red.** Its snapshot is not uploaded, so the next poll
   compares against the last passing snapshot again and fails again, every
   10 minutes, until the cause is fixed. When the change was intended (a
   roll), accept it as the new baseline by hand:

   ```bash
   gh-personal workflow run verify.yaml --repo yadgarhq/argocd-verify -f accept=true
   ```

### The verifier egress policy

`verifier/manifests/networkpolicy.yaml` declares `post-merge-verifier-egress`
(ledger 785, ADR-0841; yadgarhq/docs `plans/settled-state-smoke-gate.md`
stage 6). It is egress only, over every pod in `post-merge-verifier`. It allows
kube-dns on 53, the API server (`10.96.0.1/32:443`, and `10.89.4.0/24:6443`:
every node, where only the control plane listens), Prometheus
(`10.96.63.35/32:80` and the server pods on 9090), the edge
(`10.96.0.100/32:443` and the envoy pods on 10443), and `443` to `0.0.0.0/0`
except the pod, Service and node ranges. The addresses were
measured on 2026-10-03 and move when the cluster is rebuilt.

**This section used to say the policy is "not a control yet" because kindnet
enforcement was unmeasured.** That is false: kindnet `v20260528-9350166c` runs
the kube-network-policies controller (ledger 684, ADR-0688). A wrong
allow-list is therefore a verifier outage, and it presents as a timeout.

**What merging does.** `post-merge-verifier` syncs the policy. On 2026-10-03
the namespace held no pod, so no running traffic changes until the runner
scale set exists. The ClusterRole needs `networking.k8s.io: [networkpolicies]`
for the snapshot to list it; that grant is argocd#62's (A-U10), not this
change's, and `estate-front-egress` already needs the same grant.

```bash
# Before the merge, read-only:
kubectl --context kind-yadgar apply --dry-run=server -f verifier/manifests/networkpolicy.yaml
# After the merge, read-only:
kubectl --context kind-yadgar -n post-merge-verifier get networkpolicy post-merge-verifier-egress
```

**Rollback needs a person.** The Application has `selfHeal: true` and no
`prune`, so a git revert leaves the live policy in place. After the revert
merges:

```bash
kubectl --context kind-yadgar -n post-merge-verifier delete networkpolicy post-merge-verifier-egress
```

**The probe itself.** `scripts/project_probe.py` (its docstring has the
steps, verdicts and exit codes) is what `project-probe.yaml` in argocd-verify
runs, as `python3 argocd/scripts/project_probe.py --edge-ca <estate ca/root.pem>`
with `ESTATE_PROBE_PASSWORD` and `GITHUB_TOKEN` in its environment. The two
red trials of stage 6 are `--trial unregistered-personal` (exit 3 when valid)
and `--trial no-token` (exit 3 when valid: a 401 and no counter moved).

**The live proof, in the first `project-probe.yaml` trial run** (A-U13). From
the runner pod, in one run, so the binary and the resolver are constants:

1. The allowed destinations connect at once: Prometheus 9090 and 80, the edge
   10443 and 443, DNS 53.
2. `nslookup iam.yadgar.svc.cluster.local` resolves (iam is headless, so the
   answer is pod addresses).
3. `nc -z -w 4 iam.yadgar.svc.cluster.local 50052` exits non-zero at the
   deadline. **This arm alone proves nothing about this policy:**
   `iam-ingress` admits only `app=gateway` on 50052, so it times out with no
   egress policy at all.
4. The discriminating arm: kube-dns metrics,
   `nc -z -w 4 <kube-dns pod IP> 9153`, must also time out at 4 s.
   `kube-system` had no NetworkPolicy on 2026-10-03, and this policy does not
   list 9153. Record in the same run, as
   the control that the port is live, Prometheus answering
   `up{instance=~".*:9153"} == 1` for every kube-dns pod. Prometheus scrapes
   that port and this runner cannot reach it, so the timeout is this policy.

`nc` and `nslookup` may be absent from the runner image. The same arms in
Python, which `setup-python` provides:

```bash
python3 - <<'PY'
import socket, time, urllib.parse, urllib.request
print(sorted({a[4][0] for a in socket.getaddrinfo("iam.yadgar.svc.cluster.local", 50052)}))
for host, port in [("prometheus-server.observability.svc", 80), ("10.96.0.100", 443),
                   ("iam.yadgar.svc.cluster.local", 50052), ("kube-dns.kube-system.svc", 9153)]:
    t = time.monotonic()
    try:
        socket.create_connection((host, port), timeout=4).close(); r = "connected"
    except OSError as e:
        r = type(e).__name__
    print(f"{host}:{port} {r} {time.monotonic() - t:.1f}s")
q = urllib.parse.urlencode({"query": 'up{instance=~".*:9153"}'})
print(urllib.request.urlopen(f"http://prometheus-server.observability.svc/api/v1/query?{q}", timeout=10).read().decode())
PY
```

`kube-dns.kube-system.svc:9153` dials the Service address, which rule (e)
excepts and no rule lists, so it times out before or after DNAT.

### What is visible to whom

The snapshot artifact, the run log and the step summary carry object names,
namespaces and uids of kind-yadgar, and the names (never the data) of the
Secrets root's Applications track. In the private repository they are visible
to its collaborators only. That is why they stay unredacted.

### The private repository's files

`.github/workflows/verify.yaml`:

````yaml
name: verify-argocd

# Polls yadgarhq/argocd's `main` and, when it moved since the last verified
# sha, runs that sha's `scripts/verify_handover.py` against kind-yadgar as the
# read-only `post-merge-verifier` ServiceAccount.
#
# POLLING, NOT A DISPATCH FROM ARGOCD. argocd's GITHUB_TOKEN cannot dispatch to
# another repository, and the alternative (an App key in argocd's secrets) puts
# a credential with write on this repository into a PUBLIC repository's
# workflows. Polling needs no credential outside this repository: reading a
# public branch works with this repository's own GITHUB_TOKEN. The cost is
# latency (up to the cron period plus GitHub's schedule delay) and a runner pod
# per poll; when several merges land between two polls, one run covers them.
#
# THE BASELINE IS THE SNAPSHOT OF THE LAST SUCCESSFUL RUN of THIS workflow in
# THIS repository: same repository and head repository, the default branch, a
# `schedule` or `workflow_dispatch` event, this file's path, and
# `conclusion == success`. A snapshot is uploaded only after its diff passed,
# so a red run never becomes the next baseline: it stays red on every poll
# until the cause is fixed, or until a person accepts the new state with
# `workflow_dispatch` and `accept: true` (an intended roll, say).
#
# NOT CHECKED HERE: the edge probe (`--edge-url`; the edge CA is not in the
# cluster) and Secret metadata (`--secrets-namespace`; the role cannot read
# Secrets). Both stay operator-run checks with the operator's kubeconfig.

on:
  schedule:
    - cron: "*/10 * * * *"
  workflow_dispatch:
    inputs:
      accept:
        description: "Record the current state as the new baseline even if the diff fails (an intended change)"
        type: boolean
        default: false

permissions: {}

concurrency:
  group: verify-argocd
  cancel-in-progress: false

jobs:
  verify:
    name: verify argocd main
    # Inert until the scale set exists (MIGRATION_NOTES step 4).
    if: vars.VERIFY_ENABLED == 'true'
    runs-on: argocd-verify
    timeout-minutes: 45
    permissions:
      contents: read
      actions: read # list and download this workflow's previous snapshot
    env:
      CONTEXT: in-cluster-verifier
      WORKFLOW_PATH: .github/workflows/verify.yaml
    steps:
      - name: read argocd main and find the baseline
        id: state
        uses: actions/github-script@3a2844b7e9c422d3c10d287c895573f7108da1b3 # v9.0.0
        with:
          script: |
            const { owner, repo } = context.repo;
            const self = (await github.rest.repos.get({ owner, repo })).data;
            const branch = await github.rest.repos.getBranch({ owner: "yadgarhq", repo: "argocd", branch: "main" });
            const sha = branch.data.commit.sha;
            if (!/^[0-9a-f]{40}$/.test(sha)) { core.setFailed(`unexpected sha ${sha}`); return; }
            core.setOutput("sha", sha);
            const artifacts = await github.paginate(github.rest.actions.listArtifactsForRepo, {
              owner, repo, name: "argocd-snapshot", per_page: 100,
            });
            const candidates = artifacts
              .filter((a) => !a.expired && a.workflow_run
                && a.workflow_run.id !== context.runId
                && a.workflow_run.repository_id === self.id
                && a.workflow_run.head_repository_id === self.id
                && a.workflow_run.head_branch === self.default_branch)
              .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
            for (const a of candidates) {
              const run = (await github.rest.actions.getWorkflowRun({ owner, repo, run_id: a.workflow_run.id })).data;
              if (run.path === process.env.WORKFLOW_PATH
                && run.conclusion === "success"
                && ["schedule", "workflow_dispatch"].includes(run.event)
                && run.head_repository && run.head_repository.id === self.id) {
                core.info(`baseline: artifact ${a.id} from run ${run.id} (${run.event}), ${a.created_at}`);
                core.setOutput("found", "true");
                core.setOutput("artifact_id", String(a.id));
                core.setOutput("run_id", String(run.id));
                return;
              }
            }
            core.warning("no snapshot from a successful run of this workflow: this run records a baseline only");
            core.setOutput("found", "false");

      - name: download the baseline
        if: steps.state.outputs.found == 'true'
        uses: actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c # v8.0.1
        with:
          artifact-ids: ${{ steps.state.outputs.artifact_id }}
          run-id: ${{ steps.state.outputs.run_id }}
          github-token: ${{ github.token }}
          path: ${{ runner.temp }}/before

      - name: skip when the last passing snapshot is already at main
        id: decide
        env:
          SHA: ${{ steps.state.outputs.sha }}
          FOUND: ${{ steps.state.outputs.found }}
          ACCEPT: ${{ inputs.accept }}
        run: |
          set -euo pipefail
          if [ "$ACCEPT" != "true" ] && [ "$FOUND" = "true" ] && [ "$(cat "$RUNNER_TEMP/before/argocd-sha" 2>/dev/null)" = "$SHA" ]; then
            echo "argocd main $SHA already has a passing snapshot; nothing new to verify" >> "$GITHUB_STEP_SUMMARY"
            echo "skip=true" >> "$GITHUB_OUTPUT"
          else
            echo "skip=false" >> "$GITHUB_OUTPUT"
          fi

      - name: check out argocd at that sha, read-only
        if: steps.decide.outputs.skip != 'true'
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: yadgarhq/argocd
          ref: ${{ steps.state.outputs.sha }}
          path: argocd
          persist-credentials: false
          # Full history: `wait --revision` accepts a later commit on main only
          # when `git merge-base --is-ancestor` can see both.
          fetch-depth: 0

      - if: steps.decide.outputs.skip != 'true'
        uses: actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97 # v7.0.0
        with:
          python-version: "3.x"

      - name: install kubectl
        if: steps.decide.outputs.skip != 'true'
        env:
          KUBECTL_VERSION: v1.36.1
          KUBECTL_SHA256: 629d3f410e09bf49b64ae7079f7f0bda1191efed311f7d37fdbab0ad5b0ec2b7
        run: |
          set -euo pipefail
          mkdir -p "$RUNNER_TEMP/bin"
          curl -sSfL -o "$RUNNER_TEMP/bin/kubectl" "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl"
          echo "${KUBECTL_SHA256}  $RUNNER_TEMP/bin/kubectl" | sha256sum -c -
          chmod +x "$RUNNER_TEMP/bin/kubectl"
          echo "$RUNNER_TEMP/bin" >> "$GITHUB_PATH"

      # A named context over the pod's own ServiceAccount token, and NO
      # current-context, so a kubectl call without --context fails here too.
      - name: write kubeconfig
        if: steps.decide.outputs.skip != 'true'
        run: |
          set -euo pipefail
          sa=/var/run/secrets/kubernetes.io/serviceaccount
          test -r "$sa/token" || { echo "::error::no ServiceAccount token; is the runner pod's serviceAccountName post-merge-verifier?"; exit 1; }
          KUBECONFIG="$RUNNER_TEMP/verifier.kubeconfig"
          echo "KUBECONFIG=$KUBECONFIG" >> "$GITHUB_ENV"
          cat > "$KUBECONFIG" <<EOF
          apiVersion: v1
          kind: Config
          clusters:
            - name: in-cluster
              cluster:
                server: https://kubernetes.default.svc
                certificate-authority: $sa/ca.crt
          users:
            - name: post-merge-verifier
              user:
                tokenFile: $sa/token
          contexts:
            - name: $CONTEXT
              context:
                cluster: in-cluster
                user: post-merge-verifier
          EOF

      - name: wait for root at that sha, then for every Application to settle
        if: steps.decide.outputs.skip != 'true'
        env:
          SHA: ${{ steps.state.outputs.sha }}
        run: |
          set -euo pipefail
          python3 argocd/scripts/verify_handover.py wait --context "$CONTEXT" --app root --revision "$SHA" \
            --ancestry-repo argocd --require-ancestry --timeout 900
          since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
          python3 argocd/scripts/verify_handover.py wait --context "$CONTEXT" --settled --since "$since" --timeout 900

      - name: snapshot
        if: steps.decide.outputs.skip != 'true'
        env:
          SHA: ${{ steps.state.outputs.sha }}
        run: |
          set -euo pipefail
          mkdir -p "$RUNNER_TEMP/after"
          python3 argocd/scripts/verify_handover.py snapshot --context "$CONTEXT" --out "$RUNNER_TEMP/after/snapshot.json"
          echo "$SHA" > "$RUNNER_TEMP/after/argocd-sha"

      - name: diff against the baseline
        if: steps.decide.outputs.skip != 'true'
        env:
          FOUND: ${{ steps.state.outputs.found }}
          ACCEPT: ${{ inputs.accept }}
        run: |
          set -euo pipefail
          if [ "$FOUND" != "true" ]; then
            echo "## verify-argocd: BASELINE ONLY, nothing compared" >> "$GITHUB_STEP_SUMMARY"
            echo "::warning::baseline only: nothing was compared"
            exit 0
          fi
          set +e
          python3 argocd/scripts/verify_handover.py diff "$RUNNER_TEMP/before/snapshot.json" "$RUNNER_TEMP/after/snapshot.json" > "$RUNNER_TEMP/diff.txt"
          status=$?
          set -e
          cat "$RUNNER_TEMP/diff.txt"
          {
            echo "## verify-argocd: exit $status"
            echo
            echo '```'
            cat "$RUNNER_TEMP/diff.txt"
            echo '```'
          } >> "$GITHUB_STEP_SUMMARY"
          if [ "$status" -ne 0 ] && [ "$ACCEPT" = "true" ]; then
            echo "## ACCEPTED by $GITHUB_ACTOR as the new baseline despite exit $status" >> "$GITHUB_STEP_SUMMARY"
            echo "::warning::diff exit $status accepted as the new baseline"
            exit 0
          fi
          exit "$status"
      - name: keep the snapshot as the next run's baseline
        # Only after the diff passed (or was accepted): a red snapshot must
        # never become the next baseline.
        if: success() && steps.decide.outputs.skip != 'true'
        uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.1
        with:
          name: argocd-snapshot
          path: |
            ${{ runner.temp }}/after/snapshot.json
            ${{ runner.temp }}/after/argocd-sha
          if-no-files-found: error
          retention-days: 90
````

`.github/actionlint.yaml`:

```yaml
# `argocd-verify` is the runnerScaleSetName of yadgarhq/argocd's
# applications/post-merge-verifier-runner.yaml. The two must agree.
self-hosted-runner:
  labels:
    - argocd-verify
```

`README.md`:

```markdown
# argocd-verify

Runs `yadgarhq/argocd`'s `scripts/verify_handover.py` against kind-yadgar
after `main` moves, on a self-hosted ARC runner registered against this
repository only.

This repository is private ON PURPOSE. Its runner's pod holds a cluster-read
token (ServiceAccount `post-merge-verifier`, no Secrets). Only this
repository's collaborators can push a workflow that runs there. Keep it
private, keep forking off, and keep `.github/workflows/` to `verify.yaml`.

- Trigger: every 10 minutes; nothing happens unless argocd's `main` moved.
- Baseline: this workflow's previous `argocd-snapshot` artifact.
- Switch: repository variable `VERIFY_ENABLED=true`.
- Setup and the reasons: `yadgarhq/argocd`'s MIGRATION_NOTES.md, "The
  post-merge verifier".
```

### Rollback

Revert the merge. `root` prunes `Application/post-merge-verifier`, which has no
finalizer, so the Namespace, ServiceAccount, ClusterRole and ClusterRoleBinding
stay behind, unowned. Delete them by hand if they must go:

```bash
kubectl --context kind-yadgar delete clusterrolebinding post-merge-verifier
kubectl --context kind-yadgar delete clusterrole post-merge-verifier
kubectl --context kind-yadgar delete namespace post-merge-verifier
```

## M3 — root adopts `infra`'s five children (retiring `infra`, option A, ADR-0828)

**What the merge does.** It adds `applications/arc.yaml`, `estate-front.yaml`,
`estate-front-runner.yaml`, `tls.yaml` and `yadgar.yaml`, and
`manifests/tls/` and `manifests/estate-front/`, byte copies of
`yadgarhq/deploy`'s `infra/tls/` and `infra/estate-front/` at `05b160b`. Root
selects the five Applications through its `{applications,applicationsets}/*.yaml`
include. `manifests/` is outside that include on purpose: Argo's include glob
lets `*` cross `/`, so a file under `applications/` would be applied by root
itself as well as by its Application.

Each spec differs from what runs today ONLY by:

- S0's `syncPolicy` on all five: `automated.prune` removed, and
  `retry: {limit: 6, backoff: {duration: 15s, factor: 2, maxDuration: 5m}}`.
  On `tls` this replaces deploy's 60-attempt budget (see `applications/tls.yaml`).
- `tls` and `estate-front`: `source` is this repository's `manifests/<name>`.
- `yadgar`: two `sources` (the OCI chart, plus `ref: self` on deploy for
  `$self/infra/yadgar/values.yaml`) became one `source`, the same chart at the
  same `0.3.13`, with that values file inlined as `valuesObject`.
- `arc` and `estate-front-runner`: the `helm.values` string became
  `valuesObject`, parsed-equal.

The render gate, run from the committed files with helm 3.18.4 and the
cluster's api-versions, found 0 differing objects for all five (arc 10,
estate-front 2, estate-front-runner 4, tls 5, yadgar 88). So each child stays
Synced: no child operation runs, and no hook runs. The ONE operation is root's,
which applies five Application objects. The metadata loses the `Prune=false`
annotation M1 put on the live objects, by the same three-way merge E3 relied on.

**ORDERING CONTRACT.** Merge only AFTER `yadgarhq/deploy`'s M2 has merged and
its post-merge checks passed: `infra` OutOfSync with exactly these five
requiring a prune, each still carrying `Prune=false` and an `infra:`
tracking-id. Then merge promptly: until this merge the five are unowned.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. M2 has synced. Any other state → STOP.
for app in arc estate-front estate-front-runner tls yadgar; do
  kubectl --context kind-yadgar -n argocd get application "$app" \
    -o jsonpath='{.metadata.name} {.metadata.uid} [{.metadata.annotations.argocd\.argoproj\.io/sync-options}] {.metadata.annotations.argocd\.argoproj\.io/tracking-id} {.status.sync.status}/{.status.health.status} {.status.operationState.startedAt}{"\n"}'
done
kubectl --context kind-yadgar -n argocd get application infra -o json \
  | jq -r '.status.resources[] | select(.requiresPruning == true) | "\(.kind)/\(.name)"' | sort

# 2. The snapshot this merge is checked against. Keep the output.
kubectl --context kind-yadgar get crd -o jsonpath='{range .items[*]}{.metadata.name}={.metadata.uid}{"\n"}{end}' \
  | sort | sha256sum | cut -c1-16                      # K6: a8026323ea9d31c2
kubectl --context kind-yadgar -n argocd get applications --no-headers | wc -l   # K4: 14
for ns in yadgar arc-systems; do
  kubectl --context kind-yadgar -n "$ns" get deploy,statefulset \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name} {.metadata.uid} gen={.metadata.generation}{"\n"}{end}'
done
kubectl --context kind-yadgar -n yadgar get secret valkey-password nats-auth nats-auth-gateway admin-bootstrap-token iam-keys \
  -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.creationTimestamp} {.metadata.resourceVersion}{"\n"}{end}'
```

Expected uids, read 2026-10-01 after M1:

| Application           | uid                                    |
| --------------------- | -------------------------------------- |
| `arc`                 | `ff9e2c3a-52ec-41ed-a32f-8138f29f86c3` |
| `estate-front`        | `521f859e-f888-4c4f-95dc-48728acf11ab` |
| `estate-front-runner` | `4414811c-f7c9-47b3-b86e-b47a287cfdba` |
| `tls`                 | `89f9542e-34ae-4d01-9a76-41c7dd58bcf0` |
| `yadgar`              | `6181bd1c-3d73-4316-a864-b4e188dc6460` |

Each child's last operation started at: `arc` 2026-09-05T12:40:28Z,
`estate-front` 2026-09-05T12:40:18Z, `estate-front-runner` 2026-09-06T09:37:45Z,
`tls` 2026-09-27T16:51:07Z, `yadgar` 2026-10-01T08:09:19Z.

### After this merge — read-only

`root` polls git, so allow a few minutes for it to see the merge.

```bash
# 1. Each of the five: SAME uid as the table, tracking-id
#    root:argoproj.io/Application:argocd/<name>, NO sync-options annotation,
#    Synced/Healthy, and operationState.startedAt UNCHANGED (no child operation).
for app in arc estate-front estate-front-runner tls yadgar; do
  kubectl --context kind-yadgar -n argocd get application "$app" \
    -o jsonpath='{.metadata.name} {.metadata.uid} [{.metadata.annotations.argocd\.argoproj\.io/sync-options}] {.metadata.annotations.argocd\.argoproj\.io/tracking-id} {.status.sync.status}/{.status.health.status} {.status.operationState.startedAt}{"\n"}'
done

# 2. THE OPEN QUESTION: root's client-side apply must REMOVE `spec.sources`
#    from yadgar now that the file sets `spec.source`. last-applied holds
#    `sources`, so the three-way merge should delete it. If `sources` survived,
#    Argo would keep reading it (multi-source wins) and deploy's later deletion
#    of infra/yadgar/values.yaml would break yadgar. Expect: no `sources`, and
#    `source.chart` = yadgar.
kubectl --context kind-yadgar -n argocd get application yadgar -o json \
  | jq '{sources: .spec.sources, chart: .spec.source.chart, rev: .spec.source.targetRevision}'
for app in tls estate-front; do
  kubectl --context kind-yadgar -n argocd get application "$app" \
    -o jsonpath='{.metadata.name} {.spec.source.repoURL} {.spec.source.path}{"\n"}'
done

# 3. Workloads untouched: re-run the snapshot of "Before" step 2. Every uid
#    and generation, K6 a8026323ea9d31c2, K4 14, and each Secret's
#    creationTimestamp and resourceVersion unchanged.

# 4. infra let go: it lists only itself.
kubectl --context kind-yadgar -n argocd get application infra -o json \
  | jq -r '.status.sync.status, (.status.resources[] | "\(.kind)/\(.name)")'
# expect: Synced, then Application/infra alone.

# 5. The edge still serves. Expect HTTP 405 and ssl_verify_result=0.
curl -sS -o /dev/null -w '%{http_code} %{ssl_verify_result}\n' \
  --cacert <(kubectl --context kind-yadgar -n cert-manager get secret yadgar-dev-ca \
    -o jsonpath='{.data.tls\.crt}' | base64 -d) \
  --resolve gateway.yadgar.internal:18443:127.0.0.1 https://gateway.yadgar.internal:18443/
```

K4 IS 14 HERE, NOT 13: argocd#52 added `post-merge-verifier`. M4, which
deletes `infra` by hand, takes it to 13.

THE POST-MERGE VERIFIER (#52) DOES NOT GATE THIS MERGE. It sees the five as
newly added Applications (INFO) and does not compare them across the merge, so
the manual snapshot above ("Before" step 2, re-read in "After" step 3) is M3's
gate.

If `yadgar.spec.sources` survives (step 2), STOP before deploy deletes
`infra/yadgar/values.yaml`, and report it.

**Rollback — NOT a plain revert.** `root` runs `automated.prune: true` and the
copies here carry no `Prune=false`, so reverting this merge makes `root` prune
the five live Application objects, `yadgar` among them. None carries a
finalizer, so the workloads would keep running, unowned. Fix forward here. If
an Application must leave `root`, first put `Prune=false` on its copy in one
merge, and delete it in a second.

## The sync timeout (ledger 1208)

**HISTORICAL, SUPERSEDED.** This section records the hand `kubectl patch` plus
controller restart that landed `"24000"`, run while `Application/argocd` was
still unsynced. The Application has since been adopted: its first sync ran
2026-10-02, right after argocd#56 (`f4da219`) merged (see "The sync timeout is
raised to 25200 s" below). The "Do not sync it" guidance a few lines down no
longer holds — syncing the Application is now the normal way to land a change
here, not an exception to avoid.

`install/values.yaml` gained `controller.sync.timeout.seconds: "24000"` under
`configs.params`. **Apply this only after M3 has moved `Application/tls` here
with its limit-6 retry.** The tls Application on the cluster before M3 retries 60
times, about ten hours. M3 has since moved it here with the limit-6 shape.

**Merging changes nothing live.** `Application/argocd` is manual and has never
synced. **Do not sync it to land this.** That sync applies every other drift in
the Application as well. Land the one key with a targeted
patch and a controller restart instead. Every command names
`--context kind-yadgar`. The default context is not this cluster.

The controller reads the key at start only. The StatefulSet maps it to the env
var `ARGOCD_APPLICATION_CONTROLLER_SYNC_TIMEOUT` with a `configMapKeyRef` to
`argocd-cmd-params-cm` (measured 2026-10-01). So a patch without a restart does
nothing.

### Before — read-only

```bash
# 1. The live value. Expect: 0
kubectl --context kind-yadgar -n argocd get configmap argocd-cmd-params-cm \
  -o jsonpath='{.data.controller\.sync\.timeout\.seconds}'; echo

# 2. The controller reads the key from the ConfigMap. Expect one entry, with
#    configMapKeyRef name argocd-cmd-params-cm, key controller.sync.timeout.seconds.
kubectl --context kind-yadgar -n argocd get statefulset argocd-application-controller -o json \
  | jq '.spec.template.spec.containers[].env[]? | select(.name=="ARGOCD_APPLICATION_CONTROLLER_SYNC_TIMEOUT")'

# 3. No operation in flight. Expect: no rows. The restart resumes an operation
#    in flight, and the new timeout terminates any operation older than 6.7 h at once.
#    Any row → STOP.
kubectl --context kind-yadgar get applications -A -o json \
  | jq -r '.items[] | select(.status.operationState.phase == "Running" or .status.operationState.phase == "Terminating")
           | [.metadata.name, .status.operationState.phase, .status.operationState.startedAt] | @tsv'

# 4. M3 is live: tls retries with the limit-6 shape. Expect: 6. Any other value → STOP.
kubectl --context kind-yadgar -n argocd get application tls \
  -o jsonpath='{.spec.syncPolicy.retry.limit}'; echo

# 5. The pod as it is now, to compare after the restart.
kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 \
  -o jsonpath='{.metadata.uid} {.status.startTime}{"\n"}'
```

### Apply

```bash
# (a) The one key.
kubectl --context kind-yadgar -n argocd patch configmap argocd-cmd-params-cm \
  --type merge -p '{"data":{"controller.sync.timeout.seconds":"24000"}}'

# (b) Restart the controller: delete its one pod, and the StatefulSet recreates it.
#     Use this, not `kubectl rollout restart`. A rollout restart writes a
#     `kubectl.kubernetes.io/restartedAt` annotation into the pod template, which is
#     one more field git does not hold.
kubectl --context kind-yadgar -n argocd delete pod argocd-application-controller-0
# The StatefulSet recreates the pod a moment later, and `kubectl wait` fails on a
# pod that does not exist yet. Wait for it to exist first.
# Bounded: 150 tries, 2 s apart. No `exit`, so a pasted block does not close the
# shell; a pod still missing prints STOP, and then do not continue.
for _ in $(seq 1 150); do
  kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 >/dev/null 2>&1 && break
  sleep 2
done
if kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 >/dev/null 2>&1; then
  kubectl --context kind-yadgar -n argocd wait --for=condition=Ready \
    pod/argocd-application-controller-0 --timeout=300s
else
  echo "argocd-application-controller-0 not recreated after 300 s: STOP" >&2
fi
```

### After — verify

```bash
# 1. The ConfigMap holds the value. Expect: 24000
kubectl --context kind-yadgar -n argocd get configmap argocd-cmd-params-cm \
  -o jsonpath='{.data.controller\.sync\.timeout\.seconds}'; echo

# 2. A new pod: the uid and startTime differ from "Before" step 5.
kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 \
  -o jsonpath='{.metadata.uid} {.status.startTime}{"\n"}'

# 3. The process has the value. Expect: 24000. This is an exec, but it only reads.
kubectl --context kind-yadgar -n argocd exec argocd-application-controller-0 \
  -c application-controller -- printenv ARGOCD_APPLICATION_CONTROLLER_SYNC_TIMEOUT

# 4. Every Application is as it was before the restart: no new Running operation.
kubectl --context kind-yadgar get applications -A -o json \
  | jq -r '.items[] | [.metadata.name, .status.sync.status, .status.health.status, (.status.operationState.phase // "-")] | @tsv'
```

The controller does not log the value at start. Do NOT use the text "due to
application controller sync timeout" in an operation message as evidence. v3.1.8
adds that text to every retry, whatever the cause
(`controller/appcontroller.go:1486`). The only log line that shows this timeout
fired is `Terminating in-progress operation due to timeout`.

### Live against git after the patch

The `argocd-cmd-params-cm` that argo-helm 8.6.1 renders from `install/values.yaml`
was identical to live in all 39 keys before this change (measured 2026-10-01).
After the patch, the two are identical again, the new key included. So this
ConfigMap leaves the Application's drift list.

The patch adds one difference elsewhere. The rendered StatefulSet's
`checksum/cmd-params` annotation is a hash of the new ConfigMap. The live annotation
is still the hash of the old one. That StatefulSet is already OutOfSync, because its
`checksum/cm` also differs. When the adoption sync runs, it writes both annotations
and restarts the controller once more. That restart is harmless.

### Rollback

Repeat the Apply (b) sequence with the old value, then verify the same way.

```bash
kubectl --context kind-yadgar -n argocd patch configmap argocd-cmd-params-cm \
  --type merge -p '{"data":{"controller.sync.timeout.seconds":"0"}}'
kubectl --context kind-yadgar -n argocd delete pod argocd-application-controller-0
# Bounded: 150 tries, 2 s apart. No `exit`, so a pasted block does not close the
# shell; a pod still missing prints STOP, and then do not continue.
for _ in $(seq 1 150); do
  kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 >/dev/null 2>&1 && break
  sleep 2
done
if kubectl --context kind-yadgar -n argocd get pod argocd-application-controller-0 >/dev/null 2>&1; then
  kubectl --context kind-yadgar -n argocd wait --for=condition=Ready \
    pod/argocd-application-controller-0 --timeout=300s
else
  echo "argocd-application-controller-0 not recreated after 300 s: STOP" >&2
fi
# Expect: 0
kubectl --context kind-yadgar -n argocd exec argocd-application-controller-0 \
  -c application-controller -- printenv ARGOCD_APPLICATION_CONTROLLER_SYNC_TIMEOUT
```

Then revert the commit here, so that git does not hold a value the cluster does not run.

## The sync timeout is raised to 25200 s (ledger 1224)

`install/values.yaml` raises `controller.sync.timeout.seconds` from `24000` to
`25200` under `configs.params`. `yadgarhq/platform#24` is open, not merged, and
adds `activeDeadlineSeconds` to the four estate hook Jobs; its arithmetic
raises this repo's own floor to 24255 s
(`scripts/tests/test_install_values.py`). ADR-0830 holds ONE value across this
org and `yadgarhq/chart`'s kind installs, whose own floor is 24755 s, so 25200 s
clears both. The value is raised now, ahead of platform#24 merging, because
platform#24's release lands as a pin straight to `yadgarhq/chart` main with no
PR CI (`parent_bump.py`).

**`Application/argocd` is still not `automated`.** `"24000"` reached the live
`argocd-cmd-params-cm` on 2026-10-01 by the hand `kubectl patch` plus
controller restart above (ledger 1208) — the Application was not yet adopted
then. Its FIRST sync ran 2026-10-02 06:51:46Z, right after argocd#56
(`f4da219`) merged: by hand, `argocd app sync argocd --core --kube-context
kind-yadgar` under a throwaway kubeconfig minified to the `kind-yadgar` context
with its namespace set to `argocd` (the form in "Apply" below). It Succeeded
and recreated `argocd-application-controller`, `argocd-repo-server`,
`argocd-server` and `argocd-applicationset-controller`; `argocd-redis` was
untouched. So the Application IS adopted now, and the ledger-1208 "do not sync
it" guidance no longer holds: **an operator applies this by syncing
`Application/argocd`**, pinned to `kind-yadgar` (below) — not by repeating the
hand patch. A patch would still land the one key, but it would leave the other three
workloads' (`argocd-repo-server`, `argocd-server`,
`argocd-applicationset-controller`) `checksum/cmd-params` annotation drifted,
since the ledger-1208 steps restart only the controller's StatefulSet; sync
instead and let Argo restart all four together. 3 of its 39 resources carry no
sync status at all (measured 2026-10-02): `ServiceAccount`/`Role`/`RoleBinding`
`argocd-redis-secret-init`, each `requiresPruning: true`. They are the
`argocd-redis-secret-init` PreSync hook's own objects (helm
`before-hook-creation`): each sync deletes and recreates them, and they keep
reading `requiresPruning: true` with no sync status. A sync does not prune
them — there is no prune option here, no `--prune` passed. Read the diff
before syncing regardless, since a sync reconciles anything else that has
since drifted.

**The sync restarts four pods, not one.** The `argocd-cmd-params-cm` change
flips the `checksum/cmd-params` annotation on every workload that mounts it:
`argocd-application-controller` (StatefulSet), `argocd-repo-server`,
`argocd-server` and `argocd-applicationset-controller` (Deployments) — all four
carry the same `checksum/cmd-params` hash (measured 2026-10-02). `argocd-redis`
carries no such annotation and is not touched. This is the same four-pod
recreation the Application's first sync (above) already produced.

**Do NOT run this sync.** This note documents the step for the operator; it is
not applied by this change.

### Before — read-only

```bash
# 1. The live value. Expect: 24000
kubectl --context kind-yadgar -n argocd get configmap argocd-cmd-params-cm \
  -o jsonpath='{.data.controller\.sync\.timeout\.seconds}'; echo

# 2. No operation in flight. Expect: no rows. Any row → STOP.
kubectl --context kind-yadgar get applications -A -o json \
  | jq -r '.items[] | select(.status.operationState.phase == "Running" or .status.operationState.phase == "Terminating")
           | [.metadata.name, .status.operationState.phase, .status.operationState.startedAt] | @tsv'

# 3. Anything else not reading Synced, so the operator knows what the sync
#    will also touch (the redis-secret-init PreSync hook's own objects
#    included: they carry no status field at all and are not pruned by a
#    sync). Compare against the diff before syncing.
kubectl --context kind-yadgar -n argocd get application argocd -o json \
  | jq -r '.status.resources[] | select(.status != "Synced") | "\(.kind)/\(.name) \(.status // "no-status, requiresPruning=" + (.requiresPruning | tostring))"'

# 4. The four pods, to compare ages after the sync. argocd-redis is excluded on
#    purpose: it does not read this ConfigMap.
kubectl --context kind-yadgar -n argocd get pods \
  -l 'app.kubernetes.io/name in (argocd-application-controller,argocd-repo-server,argocd-server,argocd-applicationset-controller)' \
  -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.uid} {.status.startTime}{"\n"}{end}'
```

### Apply

`--core` DOES take `--kube-context`, but that alone is not enough here: `argocd
app get argocd --core --kube-context kind-yadgar` (read-only, measured)
fails with `configmap "argocd-cm" not found`, because `--core` looks up the
control-plane `argocd-cm` in whatever namespace the kubeconfig CONTEXT itself
names, not `-N`/`--app-namespace` (that flag only scopes which namespace to
look up the Application, and adding it does not fix the failure, measured) and
not the `ARGOCD_NAMESPACE` env var (tried too, same failure, measured).
`kind-yadgar`'s context names namespace `yadgar`, not `argocd`
(`kubectl config get-contexts`). The default context on this host is a
production cluster, so an unpinned command here is a hazard.

Measured working form: a throwaway kubeconfig, minified to just the
`kind-yadgar` context, with that one field changed. It touches no file outside
`/tmp` and leaves the real kubeconfig alone. The whole body runs in a
subshell, `( set -eu; … )`, so `set -eu`, `exit` and the `EXIT` trap are all
scoped to that subshell: pasted into an interactive shell, a failure here ends
only the subshell, never the paster's own session. `[ -s "$TMPKC" ]` sits
directly after the line that can leave it empty.

```bash
(
  set -eu
  TMPKC=$(mktemp)
  trap 'rm -f "$TMPKC"' EXIT
  kubectl config view --minify --flatten --context kind-yadgar > "$TMPKC"
  [ -s "$TMPKC" ] || exit 1
  kubectl --kubeconfig "$TMPKC" config set-context kind-yadgar --namespace argocd
  KUBECONFIG="$TMPKC" argocd app sync argocd --core --kube-context kind-yadgar
)
```

Verified (2026-10-02): pasting this block, with `kind-yadgar` swapped for a
nonexistent context, into an interactive `bash -i` session — `kubectl config
view` fails loud, `set -e` ends the subshell there (the `[ -s ]` line is never
reached), the parent shell's next prompt comes back normally, and the `EXIT`
trap still ran: the temp file it reported was gone afterward. A `bash -c`
invocation would not have caught this class of bug, because `-c` already runs
the whole block in its own process.

### After — verify

```bash
# 1. The ConfigMap holds the value. Expect: 25200
kubectl --context kind-yadgar -n argocd get configmap argocd-cmd-params-cm \
  -o jsonpath='{.data.controller\.sync\.timeout\.seconds}'; echo

# 2. The four pods are new: uid and startTime differ from "Before" step 4.
kubectl --context kind-yadgar -n argocd get pods \
  -l 'app.kubernetes.io/name in (argocd-application-controller,argocd-repo-server,argocd-server,argocd-applicationset-controller)' \
  -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.uid} {.status.startTime}{"\n"}{end}'

# 3. argocd-redis is unchanged: same uid and startTime as before the sync.
kubectl --context kind-yadgar -n argocd get pod -l app.kubernetes.io/name=argocd-redis \
  -o jsonpath='{.items[0].metadata.uid} {.items[0].status.startTime}{"\n"}'

# 4. The process has the value. Expect: 25200. This is an exec, but it only reads.
kubectl --context kind-yadgar -n argocd exec argocd-application-controller-0 \
  -c application-controller -- printenv ARGOCD_APPLICATION_CONTROLLER_SYNC_TIMEOUT

# 5. The Application itself: Synced/Healthy.
kubectl --context kind-yadgar -n argocd get application argocd \
  -o jsonpath='{.status.sync.status}/{.status.health.status}{"\n"}'
```

### Rollback

Revert the commit here, then run the same throwaway-kubeconfig sync from
"Apply" again and re-run the "After" checks against `"24000"`.

Moved here byte-faithfully from `yadgarhq/deploy`'s `MIGRATION_NOTES.md`
(ADR-0803, this PR) because `Makefile`'s `secrets` target cites these three
sections by name in its own error messages, and a citation into a file this
repository does not carry resolves nowhere. `deploy`'s copy of these three
sections is unchanged by this move.

**The paths these three sections name are unchanged by the move, and some
no longer exist.** They describe `deploy`'s layout as it stood before the
`infra` retirement (ADR-0828, M1–M5), and the byte-faithful copy keeps that
wording rather than editing it in place — "The `estate-front` runner" in
particular still reads `infra/arc.yaml`, `infra/estate-front-app.yaml`,
`infra/estate-front-runner.yaml` and `infra/estate-front/`. Translate:

| Path this section names          | Where it lives now                      |
| -------------------------------- | --------------------------------------- |
| `infra/arc.yaml`                 | `applications/arc.yaml`                 |
| `infra/estate-front-app.yaml`    | `applications/estate-front.yaml`        |
| `infra/estate-front-runner.yaml` | `applications/estate-front-runner.yaml` |
| `infra/estate-front/`            | `manifests/estate-front/`               |
| `infra/tls/`                     | `manifests/tls/`                        |

All five right-hand paths exist in this repository today. `make secrets`
and `make bootstrap`, wherever this section's prose says `deploy`, now mean
this repository's own `Makefile`.

## The identity encryption keys (ledger 452)

`iam` encrypts stored names with AES-256-GCM and looks usernames up by an
HMAC-SHA256 blind index. It refuses to boot without both keys.

**Losing the encryption key is unrecoverable.** Every stored name becomes
permanently unreadable — not degraded, gone. Losing the blind-index key is nearly
as bad: no login can find its user again, because the index it computes no longer
matches the ones in the table.

**`make secrets` STILL OWNS THE LIVE SECRET, AND THE CHART MINTS ONLY WHERE IT IS ABSENT (ADR-1086).**
`valkey-password`, `nats-auth` and `nats-auth-gateway` are generated by the parent
chart's `platform.bootstrap` hooks under ADR-0517. These keys are minted by the same
hook only on a fresh install (`platform.bootstrap.iamKeys.create: true`; ADR-0810 held
it `false` until iam logged the key identity VERIFIED). The hook is create-only: an
existing Secret answers 409 and is left untouched. ADR-0517 splits credentials into
machine-only, where losing one costs a rotation, and human-facing, which must be
retrievable once. **These are a third kind — data-bearing — and for that kind a lost
or regenerated key costs data, not a rotation.**

With the key-identity marker armed (ADR-0753), a cluster whose Secret was lost but
whose database survived, and which then got a regenerated key, gets an `iam` that
refuses to run with a MISMATCH. It no longer starts healthy and fails to read its
rows. **The refusal is the feature.** It is also the signal that the keys were
lost at all.

**Ordering.** `make secrets` applies with `--server-side --force-conflicts`, so it
overwrites a chart-minted key. On a rebuild with a fresh database where Argo synced
before `make secrets` ran, `iam` arms the marker on the chart-minted key, and a later
`make secrets` with the 1Password key then causes a MISMATCH. `make bootstrap` runs
`secrets` first, so the normal path is safe. Run `make secrets` before the first sync.

Run the steps below **once** per set of keys, and keep the same keys across cluster
rebuilds.

### 1. Mint both keys

```bash
cd "$(mktemp -d)"
umask 077
openssl rand -out encryption.key 32
openssl rand -out blind-index.key 32
```

32 bytes of raw material each — not base64, not a passphrase. `iam` refuses a key
of any other length rather than padding or truncating it into something that
silently does not match what encrypted the existing rows.

**Two keys, not one, and not the same key twice.** They are separate so that
compromising the lookup path does not also decrypt the data behind it.

### 2. Store them in 1Password

Raw bytes, so these go in as documents rather than text fields:

```bash
op document create encryption.key  --title "yadgar iam — encryption key"  --vault Private
op document create blind-index.key --title "yadgar iam — blind index key" --vault Private
```

1Password first, cluster second, so a cluster rebuild does not destroy them.

### 3. Load them into the cluster

Before the first sync, so `iam` never waits:

```bash
kubectl --context kind-yadgar create secret generic iam-keys \
  --namespace yadgar \
  --from-file=encryption.key \
  --from-file=blind-index.key
```

Then destroy the local copies:

```bash
shred -u encryption.key blind-index.key
cd - && rmdir "$OLDPWD" 2>/dev/null || true
```

### To restore them into a rebuilt cluster

**`make secrets` does this, and `make bootstrap` depends on it.** What follows is
the same commands by hand, kept because they are the authority on which 1Password
items are read. Do it **before** the first sync of the rebuilt cluster:

```bash
op document get "yadgar iam — encryption key"  --out-file encryption.key
op document get "yadgar iam — blind index key" --out-file blind-index.key

kubectl --context kind-yadgar create secret generic iam-keys \
  --namespace yadgar \
  --from-file=encryption.key \
  --from-file=blind-index.key \
  --dry-run=client -o yaml | kubectl --context kind-yadgar apply --server-side --field-manager=yadgar-deploy --force-conflicts -f -

shred -u encryption.key blind-index.key
```

### If a cluster already holds keys that were never backed up

Copy them out before anything else destroys them:

```bash
cd "$(mktemp -d)"
umask 077
kubectl --context kind-yadgar -n yadgar get secret iam-keys \
  -o jsonpath='{.data.encryption\.key}' | base64 -d > encryption.key
kubectl --context kind-yadgar -n yadgar get secret iam-keys \
  -o jsonpath='{.data.blind-index\.key}' | base64 -d > blind-index.key
```

Then step 2 above, and `shred -u` both files.

### Check it took

```bash
kubectl --context kind-yadgar -n yadgar get secret iam-keys -o jsonpath='{.data}' | grep -o 'encryption.key'
kubectl --context kind-yadgar -n yadgar logs deploy/iam | grep 'crypto keys loaded'
```

A pod that cannot read them does not start and says why — that is D69's rule
applied to key material, and it is deliberate: a service that cannot decrypt what
it stored is broken rather than degraded.

## The development TLS edge (ledger 454)

Establishes HTTPS in front of the gateway so an MCP client on this machine
reaches it the way a real client would, over a certificate that verifies
properly rather than one anything has been told to ignore.

Run **once**. Everything after it arrives through git.

### Why a root CA at all, and why it lives outside the cluster

Let's Encrypt cannot issue here: HTTP-01 needs Let's Encrypt's servers to reach
this machine on public port 80, and DNS-01 would mean pointing a real domain and
its API credentials at a laptop. Both buy public PKI for traffic that never
leaves the host.

So the trust anchor is local. It is generated **here**, not in the cluster,
because a CA that cert-manager mints for itself is regenerated whenever the
cluster is rebuilt — and then the root NixOS trusts silently stops matching the
certificate the gateway serves. That failure looks like a TLS error of unclear
origin, and the natural next move is disabling verification, which deletes the
thing this exists to exercise.

### 1. Mint the root CA

```bash
cd "$(mktemp -d)"

openssl genrsa -out yadgar-dev-ca.key 4096

openssl req -x509 -new -nodes -key yadgar-dev-ca.key -sha256 -days 3650 \
  -out yadgar-dev-ca.crt \
  -subj "/CN=yadgar development root CA/O=yadgar" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "nameConstraints=critical,permitted;DNS:yadgar.internal,excluded;IP:0.0.0.0/0.0.0.0,excluded;IP:::/::"
```

**The `nameConstraints` line is the important one and is easy to leave out.**
This root goes into the system trust store, and its private key then lives in a
kind cluster. Without constraints, anything holding that key can mint a
trusted certificate for _any_ hostname — your bank, your registry, your identity
provider. Constrained, it can only sign names under `yadgar.internal`, so the
blast radius of a leaked development key is the development environment.

`yadgar.internal`, not `yadgar.localhost`, and that is a correction rather than a
preference — see "Move the development domain to `yadgar.internal`" below for the
measurement that forced it.

The IP exclusions are there because name constraints apply per name type:
constraining DNS alone leaves certificates with an IP SAN unconstrained.

`pathlen:0` stops it issuing intermediate CAs.

Verify before going further — if the extensions are missing, stop and redo:

```bash
openssl x509 -in yadgar-dev-ca.crt -noout -text | grep -A3 "X509v3 Name Constraints"
```

### 2. Store it in 1Password

Store it as a **Secure Note with named fields**, not as an SSH Key item. A
1Password SSH Key item hands back OpenSSH format
(a `BEGIN OPENSSH PRIVATE KEY` banner); `openssl` and `kubectl create secret tls`
both want PKCS#8 (a plain `PRIVATE KEY` banner), and the mismatch surfaces as an
unhelpful parse error. 1Password can generate a keypair but not a certificate, so
the material is minted by `openssl` above either way and 1Password only stores it.

```bash
op item create --category "Secure Note" --vault Private \
  --title yadgar-dev-ca \
  "private key[password]=$(cat yadgar-dev-ca.key)" \
  "certificate[text]=$(cat yadgar-dev-ca.crt)"
```

Field names matter — they are what the secret references resolve:

```bash
op read "op://Private/yadgar-dev-ca/private key" | head -1   # BEGIN PRIVATE KEY
op read "op://Private/yadgar-dev-ca/certificate" | head -1   # BEGIN CERTIFICATE
```

If the first prints an `OPENSSH PRIVATE KEY` banner instead, the item is the wrong
type; recreate it as a Secure Note.

The key is the secret. The certificate is public — it is committed to the nix repo
in step 4 so the trust statement is declarative, and that is fine.

### 3. Hand the key to cert-manager

**`make secrets` does this too, and it does not wait**: it creates the
`cert-manager` namespace itself, so the Secret is in place before Argo syncs
rather than after. Run this by hand only when loading the CA on its own, into a
cluster that is already up.

Straight from 1Password, so this works identically after a cluster rebuild with
no local files in play:

```bash
kubectl --context kind-yadgar create secret tls yadgar-dev-ca \
  --namespace cert-manager \
  --cert <(op read "op://Private/yadgar-dev-ca/certificate") \
  --key  <(op read "op://Private/yadgar-dev-ca/private key")
```

Then destroy the local copies — 1Password is the durable one:

```bash
shred -u yadgar-dev-ca.key
rm -f yadgar-dev-ca.crt
cd - && rmdir "$OLDPWD" 2>/dev/null || true
```

This secret is deliberately **not** in git. Rebuilding the cluster means
recreating it from 1Password; the root itself survives, so nothing needs
re-trusting.

### 4. Trust the root, and name the host — nix repo

Both are host configuration, so they belong to the machine's own repo rather
than to `deploy`. Commit the **certificate only**.

```nix
# modules/nixos/yadgar-dev-tls.nix (or wherever host config lives)
{
  security.pki.certificateFiles = [ ./certs/yadgar-dev-ca.crt ];

  # .internal is reserved by ICANN (Board Resolution 2024.07.29.06) for
  # private use and no resolver treats it specially — so, unlike .localhost, the
  # same name can point at 127.0.0.1 here and at this host's bridge address from
  # a VM, with no client quietly deciding otherwise. Deliberately NOT .local,
  # which RFC 6762 reserves for mDNS — Avahi and systemd-resolved intercept it,
  # and the resulting resolution failures look like a cluster problem rather
  # than a naming one.
  networking.hosts."127.0.0.1" = [ "gateway.yadgar.internal" ];
}
```

Apply it yourself — `nixos-rebuild` is not run from here.

### 5. Check it end to end

```bash
curl -v https://gateway.yadgar.internal:18443/  # port 18443, per kind's mapping
```

A verified handshake with no `-k` is the pass condition. `-k` passing proves
nothing, since it is the check being skipped.

**Prove the check can fail**, per the invariant that a check which cannot fail
is worse than none:

```bash
curl -v https://127.0.0.1:18443/   # MUST fail: name constraint + SAN mismatch
```

If that succeeds, the certificate is not the one you think it is.

## The `estate-front` runner (ledger 610, `yadgarhq/estate` stage 1)

`infra/arc.yaml`, `infra/estate-front-app.yaml` and `infra/estate-front-runner.yaml`
declare actions-runner-controller and the scale set `yadgarhq/estate`'s
`smoke.yaml` runs on. Argo applies all three. **Two things it cannot carry are
below. Neither is an operator step any longer — CI publishes the image and
`make secrets` loads the credential — but both still need a person when the
image digest moves.**

### What this is, in plain terms

Skip this if you already know ARC; it exists because the rest of this section
explains HOW without ever saying WHAT.

`yadgarhq/estate` runs a smoke suite after every deploy. That suite has to talk
to services **inside** the kind cluster, which a GitHub-hosted runner on the
public internet cannot reach. So the runner has to live in the cluster instead.

**actions-runner-controller (ARC)** is the GitHub-published Kubernetes operator
that does this. The shape is:

- A **controller** in `arc-systems` watches for scale-set definitions. Installed
  and Running.
- For each scale set it starts a **listener** pod, which holds the credential and
  long-polls GitHub asking "any jobs waiting for the label `estate-front`?" The
  listener runs no workflow code — that separation is why ADR-0563 tolerates the
  App's broad permissions.
- When a job appears, the listener creates a **runner pod** from a container
  image, which registers itself with GitHub, executes the job, and is destroyed.
  `minRunners: 0`, so nothing exists between jobs and an idle cluster is correct.

Hence two things Argo cannot carry, and each maps to one of those bullets. Both
were operator steps once. Neither is now:

1. **The runner image** is what the runner pod is made from. The stock
   `ghcr.io/actions/actions-runner` image has no Rust toolchain, and the smoke
   suite is a Rust test binary — so the estate builds its own with rustup baked
   in, rather than curl-piping a toolchain into a pod that holds the `estate`
   environment's secrets at job time. **CI builds and publishes it** (ADR-0579);
   what a person still does is move the digest pin, which is §1.
2. **The `estate-runner-github` Secret** is what the listener authenticates with.
   Without it the listener cannot start, so nothing ever asks GitHub for jobs,
   so every dispatched run queues until GitHub gives up on it. **`make secrets`
   creates it** (ADR-0580).

Neither can live in git: one is a container image, the other is a private key.
That is why this section exists at all — not because either is done by hand.

### Where this actually stands — measured 2026-09-06, read this first

Argo has applied its half, `make secrets` takes the other, and CI builds the
image. Nothing in this section is an operator step any more:

| thing                                       | state                                                  |
| ------------------------------------------- | ------------------------------------------------------ |
| `arc-systems` and `estate-front` namespaces | **exist**                                              |
| `deploy/arc-gha-rs-controller`              | **Running**, 1/1                                       |
| `AutoscalingListener` for `estate-front`    | **Running** in `arc-systems`                           |
| `AutoscalingRunnerSet/estate-front`         | **exists** — min 0, max 2                              |
| Secret `estate-front/estate-runner-github`  | **`make secrets` creates it**                          |
| `ghcr.io/yadgarhq/estate-runner`            | **published by CI** — `yadgarhq/actions`, see §1       |
| runner pods in `estate-front`               | **created per job**, destroyed after — `minRunners: 0` |

A cluster with no job in flight has no runner pod, and that is correct rather
than a fault. The listener is the row to check when nothing happens: it holds the
credential and does the asking, so without it every dispatched run queues in
silence.

**Step 2 lands before step 1 matters.** The Secret is what unblocks registration
and it is testable on its own: create it, and an `AutoscalingListener` pod
appears in `arc-systems`. The image is not pulled until a job is actually
dispatched to a runner, which cannot happen until the listener exists.

**The symptom on the GitHub side, so it is recognisable.** While the credential
was missing, every `smoke` run queued against `runs-on: estate-front` and was
eventually cancelled — measured 2026-09-05: **0 successful.** That is the
historical shape and it is kept because it is what the diagnosis below explains.
It no longer describes today: measured 2026-09-06, `smoke` runs reach the runner
and return verdicts, successes and failures both.

**WHY SO MANY ARE CANCELLED DESPITE `cancel-in-progress: false`.** The obvious
reading — that the setting is being ignored — is wrong, and so is the reading
this section carried first, that "no run ever starts, so there is nothing to
protect". Both are refuted by the run data.

A run that passes the concurrency gate OCCUPIES the group even while its jobs sit
`status: queued` waiting for a runner. It is the protected occupant, and
`cancel-in-progress: false` is what protects it — run 33971568146 (14:21:27Z) was
still alive four hours and fourteen dispatches later. GitHub's concurrency-blocked
status is a different one, `pending`, and that is the single waiting slot. Each
arriving run takes that slot and cancels whoever held it.

The timestamps prove it rather than suggest it: every cancellation's `updated_at`
is one second after the NEXT run's `created_at` (18:24:57/18:24:56,
18:25:04/18:25:03, 18:25:35/18:25:34). And run 33977748368, dispatched at
16:24:09Z, was not cancelled until 18:24:44Z — by the following batch, two hours
later. So the shape is global, not per batch: **one occupant, one pending slot,
everything else cancelled.** An earlier revision here claimed "four cancelled and
one stuck per batch"; the 16:23 batch actually left five cancelled and no
survivor.

**The concurrency block is correct and needs no change.** Fixing the runner fixes
the cancellations, because the occupant will then finish and free the group.

**The controller's own error, so you can confirm the diagnosis rather than trust
this table:**

```bash
kubectl --context kind-yadgar -n arc-systems logs deploy/arc-gha-rs-controller --tail=300 | grep -i 'failed to resolve'
# Failed to initialize Actions service client for creating a new runner scale set
# failed to resolve app config: failed to get kubernetes secret
```

That message names the missing Secret and nothing else. When it stops appearing
and an `AutoscalingListener` pod is Running in `arc-systems`, step 2 worked.

`minRunners: 0`, so nothing is created until a job is queued. A cluster that has
synced this and stopped there is not broken.

**It does not LOOK broken either, and that is the part to know.** An earlier
revision of this section said `Application/estate-front-runner` goes Degraded
without the credential. It does not. Argo CD assesses a custom resource it has
no health check for as Healthy, and it has none for `actions.github.com` kinds:
v3.1.8 ships no `resource_customizations/actions.github.com/` directory, and
this cluster's `argocd-cm` declares no `resource.customizations.health.*` key at
all — both measured 2026-09-05. So a missing, misnamed or wrong-keyed Secret
leaves this Application reporting **Synced and Healthy**.

The evidence is in `arc-systems`, the controller's namespace, not in the runner's:

```bash
kubectl --context kind-yadgar -n arc-systems logs deploy/arc-gha-rs-controller
kubectl --context kind-yadgar -n arc-systems get pods   # an AutoscalingListener for estate-front, or none
```

What that failure looks like exactly is not written down here, because seeing it
now means BREAKING a working install: the listener is Running, measured
2026-09-06. Making the Degraded claim true would take
a `resource.customizations.health.actions.github.com_AutoscalingRunnerSet` entry
in `argocd-cm` — which is `yadgarhq/argocd`'s object
(`install/values.yaml`, `configs.cm`), not this repository's, so it is out of
scope here rather than declined.

### 1. Pin the digest CI published

**There is nothing to build by hand.** The Containerfile that used to sit in
this section as a fenced code block now lives at
`containers/estate-runner/Containerfile` in `yadgarhq/actions`, and
`.github/workflows/estate-runner-image.yaml` builds it. ADR-0579: an image the
estate depends on is built by CI, never by hand from a runbook. A Containerfile
that lives only in documentation is not a build — and a hand-pushed image is one
that passed no scan, carries no SBOM and holds no signature, which is the whole
apparatus bypassed at the one place it protects the build itself.

The push credential that used to be described here — a classic personal access
token with `write:packages`, used from a workstation — is no longer needed for
anything. The workflow authenticates with `GITHUB_TOKEN`. Do not mint one.

The visibility flip that used to be step three here is **done** (ledger 661), and
the workflow now re-verifies an anonymous pull on every run, so a package that
goes private reddens a build rather than surfacing as an ImagePullBackOff nobody
was told about.

**What a person still does, and it is one line.** The workflow's last step prints
the pin into the run's step summary:

```yaml
image: ghcr.io/yadgarhq/estate-runner@sha256:<digest>
```

Copy that line into `infra/estate-front-runner.yaml` and open a pull request.

**Read the digest off the run, never off a tag.** `:latest` and the dated tag
both move — the workflow promotes `:latest` onto each new build — so a tag names
whatever was published most recently rather than the thing anybody reviewed. The
digest is what cosign signed. Every pod in this estate reports `latest`
somewhere; comparing tags proves nothing.

**Bumping it is a deliberate edit, and that is the standing obligation.** The
workflow rebuilds weekly on cron (`17 4 * * 1`), so a new digest exists most
Mondays and none of them moves this repository. That is the same discipline
`image.digest` in `yadgarhq/argocd`'s `versions/<module>.yaml` used to carry,
before that mechanism retired at ledger 1270b: the pin moved when a person
moved it. A cluster left unbumped keeps running the digest in git, which is
correct rather than broken — it simply ages. One difference worth naming:
those files carried a tag alongside the digest and this one does not. Here
the digest is the whole pin, and nothing should add a tag back beside it.

**How to check the roll landed, because Argo will not tell you.** Argo CD has no
health check for `actions.github.com` kinds, so `Application/estate-front-runner`
reports Synced and Healthy whether or not a runner ever comes up — a green status
is not evidence here. What is evidence is the digest a runner pod actually
resolved. Dispatch a smoke run, and while it holds a pod:

```bash
kubectl --context kind-yadgar -n estate-front get pods \
  -o jsonpath='{range .items[*]}{.status.containerStatuses[*].imageID}{"\n"}{end}'
```

**Compare digests, never tags.** `.status.containerStatuses[].imageID` carries the
resolved `@sha256:` and must equal the pin in
`infra/estate-front-runner.yaml`. `.spec.containers[].image` only echoes what was
requested, and every pod in this estate says `latest` somewhere.

`minRunners: 0`, so there is no pod between jobs and nothing to check on an idle
cluster. That also means this change replaces no running pod when it syncs: the
next job builds its runner from the new pin.

The listener is a different object, and what happens to it is **expected rather
than observed** — said plainly so nobody takes it for a measurement. What IS
measured: the chart writes an `actions.github.com/values-hash` annotation over
the whole values block, and rendering the chart before and after shows that
changing the image line changes that hash. So the object Argo applies differs by
more than the image line. Whether the controller then recreates the
`AutoscalingListener` pod is an inference about how it reads that annotation,
and `helm template` cannot see it. Expect a new listener pod in `arc-systems`; a
job in flight during the sync is the case to avoid either way.

**The weekly rebuild does not bump the runner binary.** GitHub deprecates old
runner binaries and refuses registration for one far enough behind, so this
still has to be watched. The Containerfile's `FROM` is digest-pinned, which means
the cron refreshes the apt and rustup layers and leaves the runner version where
it is. Moving it is an edit to that `FROM` digest in `yadgarhq/actions`, then a
bump of the pin here. Two repositories, both reviewed — which is the point.

### 2. Create the `estate-runner-github` Secret — **`make secrets` does this now**

**There is nothing to run by hand any more.** The `secrets` target in the
Makefile creates this Secret alongside `yadgar-dev-ca` and `iam-keys`, reading
the key from the 1Password document `yadgar — yadgarhq-bot App private key`
(Private vault). `bootstrap` depends on `secrets`, so a recreated cluster gets
it without anyone remembering this section:

```bash
make secrets     # idempotent on its own
make bootstrap   # runs secrets first
```

It is idempotent the same way the other two are — `--dry-run=client -o yaml |
kubectl --context $(KUBE_CONTEXT) apply --server-side --field-manager=yadgar-deploy
--force-conflicts -f -`, the server-side form deploy#82 (`0e33e2d`) adopted, matching
the Makefile's `$(SECRET_APPLY)` — so re-running it on a cluster that already has the
Secret is a no-op rather than an error.

**"No-op" holds only while the 1Password copy is unchanged.** If the document
holds a DIFFERENT key, this is a rotation rather than a no-op: `--force-conflicts`
lets `yadgar-deploy` take the fields the first time from whichever manager wrote
them before (`kubectl-client-side-apply`, `kubectl-create`, or the bootstrap
Job's `curl`); after that it owns them and the apply updates the value. That is
the behaviour you want — but **the listener does
not re-read the Secret**. After any rotation, delete the listener pod in
`arc-systems` so it picks the new credential up; otherwise it keeps authenticating
with the old key and nothing says so. The private key goes through a `mktemp -d` file
created under `umask 077` and shredded by an `EXIT` trap; it never reaches argv
or shell history. `github_app_id` and `github_app_installation_id` are passed as
literals because neither is a secret.

**A `last-applied-configuration` annotation written before this switch still
holds a full copy of the Secret's old data, and server-side apply does not
remove it.** Strip it once wherever it is still present:

```bash
kubectl --context kind-yadgar -n yadgar annotate secret iam-keys kubectl.kubernetes.io/last-applied-configuration-
kubectl --context kind-yadgar -n cert-manager annotate secret yadgar-dev-ca kubectl.kubernetes.io/last-applied-configuration-
kubectl --context kind-yadgar -n estate-front annotate secret estate-runner-github kubectl.kubernetes.io/last-applied-configuration-
```

Ledger 1222 did this on `kind-yadgar`; a cluster recreated from an older
snapshot needs the same strip once.

**If `make secrets` fails on this step**, the 1Password document is missing or
renamed. Recreate it by the procedure below, keeping the title byte-identical —
the Makefile looks it up by title.

The rest of this section is the manual procedure, kept because it is what to do
when the 1Password document itself has to be recreated.

#### Recreating the 1Password document

The listener authenticates as the **`yadgarhq-bot`** App (app_id **4814165**,
installed organisation-wide). Not a PAT: a PAT carries a person's whole access
and outlives them.

**What the App holds**, measured 2026-09-05 —
`gh api /orgs/yadgarhq/installations` (installation **158692002**):
`actions: write`, `administration: write`, `contents: write`, `issues: write`,
`metadata: read`, `organization_self_hosted_runners: write`,
`pull_requests: write`, `workflows: write`.

**The permission this scale set needs is `administration: write`**, not
`organization_self_hosted_runners: write` as an earlier revision of this section
said. The latter registers a runner at the ORGANISATION.
`infra/estate-front-runner.yaml` sets
`githubConfigUrl: https://github.com/yadgarhq/estate`, so the registration is a
**repository** one, and GitHub asks for repository `administration: write` for
that. It is the reason that permission was granted.

**Say the cost out loud.** The same response reports
`repository_selection: "all"` — the installation is organisation-wide. So
`administration: write` reaches every repository in `yadgarhq`, not just
`estate`: settings, branch protection, collaborators, deletion. Registering one
repository's runner bought an organisation-wide administrative permission.
ADR-0563 is what makes that tolerable rather than fine — no job on this runner
ever receives the key, and the listener that does hold it runs in `arc-systems`
and executes no workflow code. That ADR's revisit trigger is the App being
SPLIT; it became broader instead, so the decision stands unchanged.

**The private key is never written to a file in this repository, and no manifest
references anything but the Secret's name.** It is the same key the release flow
uses (`RELEASE_APP_PRIVATE_KEY`), read out of 1Password.

The installation id is not a secret and can be re-derived:

```bash
# As an organisation owner. 158692002 on 2026-09-05.
gh api /orgs/yadgarhq/installations --jq '.installations[] | select(.app_id == 4814165) | .id'
```

**"WHAT KEY, AND WHY NOT JUST USE THE APP?" — it IS the App.** A GitHub App has
no password and no copyable token. It authenticates by signing a JWT with an RSA
**private key** and exchanging that JWT for a short-lived installation token, so
the private key IS the App credential; there is no App-without-a-key option. The
three fields below are all App identity — `github_app_id` (which App),
`github_app_installation_id` (which installation of it), `github_app_private_key`
(the proof).

ARC's `githubConfigSecret` accepts EITHER that App triple OR a single
`github_token` holding a PAT. This estate chose the App, for the reason in
`infra/estate-front-runner.yaml`: a PAT carries a person's whole access and
outlives them. A short-lived token minted per poll from a key held by a pod that
runs no workflow code is the narrower credential, which is also what makes
ADR-0563 tolerable.

**WHERE THE KEY IS: NOWHERE YOU CAN READ IT, so you will generate a new one.**
An earlier revision of this section said to `op read` it from 1Password and left
`<vault>/<item>` as a placeholder for the reader to fill in. There is nothing to
fill in. Searched 2026-09-05 across all 897 items in every vault: **no item holds
the `yadgarhq-bot` App private key.** The only copy is the organisation secret
`RELEASE_APP_PRIVATE_KEY`, and GitHub Actions secrets are write-only — neither
the API nor the web UI will show it back to you.

That is not a problem, because **a GitHub App may hold several private keys at
once**. Generating another does not invalidate the one the release flow uses.

1. Go to <https://github.com/organizations/yadgarhq/settings/apps/yadgarhq-bot>
   (App `yadgarhq-bot`, app_id `4814165`) — you must be an organisation owner.
2. Scroll to **Private keys** → **Generate a private key**. The browser downloads
   a `.pem` immediately; it is shown once and never again.
3. Move it to a path you control and keep the permissions tight.

**Then put it in 1Password, so the next person is not sent here again.** This is
the step whose absence made this section unrunnable:

```bash
op document create ./yadgarhq-bot.<date>.private-key.pem \
  --title 'yadgar — yadgarhq-bot App private key' --vault Private
```

The existing `yadgar iam — encryption key` and `yadgar iam — blind index key`
items are `DOCUMENT`-category entries in the `Private` vault; this follows them.
Once it is stored, the command below becomes
`op document get 'yadgar — yadgarhq-bot App private key' > ./yadgarhq-bot.pem`
and no download is needed again.

**If you would rather not add a key**, the alternative is to revoke and replace:
generate a new one, update the `RELEASE_APP_PRIVATE_KEY` organisation secret with
it, create the cluster Secret from it, and only then delete the old key from the
App. Do it in that order — deleting first breaks every release in the estate
until the secret is replaced.

```bash
# THE KEY GOES THROUGH A FILE, NOT argv AND NOT A PROCESS SUBSTITUTION. argv is
# visible in `ps` and lands in shell history, so `--from-literal` is out; a
# process substitution expands to `/dev/fd/63`, which `--from-file` handles
# inconsistently across kubectl versions. A real file with `umask 077`, deleted
# straight after, is the form that behaves the same everywhere.
umask 077
# Either the freshly downloaded file, or — once it is stored as above —
#   op document get 'yadgar — yadgarhq-bot App private key' > ./yadgarhq-bot.pem
cp ~/Downloads/yadgarhq-bot.*.private-key.pem ./yadgarhq-bot.pem

kubectl --context kind-yadgar create namespace estate-front --dry-run=client -o yaml | kubectl --context kind-yadgar apply -f -
kubectl --context kind-yadgar -n estate-front create secret generic estate-runner-github \
  --from-literal=github_app_id=4814165 \
  --from-literal=github_app_installation_id=158692002 \
  --from-file=github_app_private_key=./yadgarhq-bot.pem \
  --dry-run=client -o yaml | kubectl --context kind-yadgar apply --server-side --field-manager=yadgar-deploy --force-conflicts -f -

shred -u ./yadgarhq-bot.pem
```

`--from-file=github_app_private_key=./yadgarhq-bot.pem` names the Secret key
explicitly. Dropping the `github_app_private_key=` prefix would name it after the
file, and the listener would report a missing field rather than a wrong one.

Argo does not manage this Secret and will not prune it. Rotating the key is the
same `create secret` command with `--dry-run=client -o yaml | kubectl
--context kind-yadgar apply --server-side --field-manager=yadgar-deploy
--force-conflicts -f -` appended, then deleting the listener pod in
`arc-systems` so it re-reads it.

### The fork pull-request approval policy — **NOTHING TO RUN**

Defence in depth behind the controls already enforced in git — see "How a fork
is kept off this runner" in `infra/estate-front-runner.yaml`. `yadgarhq/estate`
is a **public** repository, so this policy is the setting that matters, and it
is already at its strictest. Measured 2026-09-05, it reads
`all_external_contributors`, as it does on all fifteen public repositories in
the organisation:

```bash
gh api /repos/yadgarhq/estate/actions/permissions/fork-pr-contributor-approval
```

An earlier revision of this section asked an operator to set it. Do not; it is
set.

**It is a per-repository value, not an inherited one.** The ORGANISATION default
still reads `first_time_contributors`
(`gh api /orgs/yadgarhq/actions/permissions/fork-pr-contributor-approval`,
same date), so nothing about this is self-maintaining. What keeps a new
repository correct is `apply.sh` in `yadgarhq/docs`, which sets the repository
value at creation. A repository made by hand, outside that script, starts at the
organisation default.

**The organisation setting the design named — "fork pull-request workflows must
not run on self-hosted runners" — governs PRIVATE repositories only**, and the
runner group it also named cannot be created: `yadgarhq` is on the free plan and
`GET /orgs/yadgarhq/actions/runner-groups` returns only `Default`. Custom runner
groups are a Team or Enterprise feature. What replaces both is a
repository-scoped registration, which GitHub enforces.

### Resolving `gateway.yadgar.internal` — decided, and NOT a CoreDNS change

**Nothing to run.** The suite dials the external name so that SNI, the leaf and
the name-constrained chain are the ones a real client validates (ADR-0562). No
CoreDNS rewrite exists — verified 2026-09-05, `kube-system/coredns`'s Corefile
has no `rewrite` line — and none is added.

What ships instead is two objects this repository already owns: a stable
`yadgar-edge` Service on a pinned ClusterIP
(`infra/estate-front/edge-service.yaml`), and a `hostAliases` entry on the
runner pod that maps the name to it. Only RESOLUTION is redirected. Trust is
not: the client still sends `gateway.yadgar.internal` as SNI and still validates
the same certificate.

**Why not the Corefile, under ADR-0480.** That ConfigMap is written by kubeadm
when kind creates the cluster, so an Argo-managed copy makes two writers of one
object — ADR-0480's stated failure mode, not an analogy to it. A `kind delete`
and recreate resets it, and the half-built states in between are exactly what
that ADR exists to prevent. A Service and a pod spec are, by the same ADR,
unambiguously "what runs inside the cluster".

**What this does not cover, said plainly:** the name resolves in the runner pod
and nowhere else in the cluster. Stage 3's `estate-annex` scale set gets the
same `hostAliases` entry. If a THIRD consumer ever needs it, the general answer
is the Corefile, and it is the nix repo's to own:

```
rewrite name gateway.yadgar.internal yadgar-edge.envoy-gateway-system.svc.cluster.local
```

### Removing it again — the order matters, and one commit is the wrong shape

**Do not delete `infra/arc.yaml` and `infra/estate-front-runner.yaml` in the
same commit.** The scale-set chart puts an ARC finalizer,
`actions.github.com/cleanup-protection`, on three of the four objects it
renders — read out of `helm template` of `gha-runner-scale-set` 0.14.2 with this
repository's values block, 2026-09-05:

| object         | name                                |
| -------------- | ----------------------------------- |
| ServiceAccount | `estate-front-gha-rs-no-permission` |
| Role           | `estate-front-gha-rs-manager`       |
| RoleBinding    | `estate-front-gha-rs-manager`       |

Only the controller clears those finalizers. Prune the controller and the
finalizers stay, and each object sits `Terminating` until somebody patches the
finalizer off by hand. The two live in **separate Applications**, so nothing
about sync waves orders their PRUNES — waves order a sync, and these are two
deletions in two Applications.

The order for a person, one step at a time:

1. Delete `infra/estate-front-runner.yaml`, commit, and let Argo prune it.
2. Confirm the namespace is actually empty before going on:

   ```bash
   kubectl --context kind-yadgar -n estate-front get autoscalingrunnersets,serviceaccounts,roles,rolebindings
   ```

   Anything still `Terminating` means the controller has not finished. Wait for
   it. Do not proceed while it is running, because it is the thing that will
   clear those finalizers.

3. Only then delete `infra/arc.yaml`, in a second commit.

If step 3 already happened by mistake, the recovery is to patch each stuck
object's finalizers to `[]` — which is a hand edit of cluster state, and the
reason this order is written down rather than discovered.

### What none of this proves

The runner registers and jobs land on it — both observed 2026-09-06, and an
earlier revision of this paragraph denied both. The claim that followed — that
the NetworkPolicy in `infra/estate-front/` is "evaluated by nothing, because
kindnet implements no NetworkPolicy" — is false and has been since ledger 684. It
is corrected here in ledger 896: kindnetd does evaluate NetworkPolicy. What
nothing has measured is the EGRESS half, which is all that policy contains, so
the confinement is neither a proven control nor a mere specification. It is
untested. Ledger 614 was filed on the premise that has gone, and re-deciding it
belongs to the record rather than to this file.

Two things here are reasoned rather than observed, and are named so nobody takes
them for measurements. The teardown order is read off the rendered finalizers;
watching it go wrong means deleting a controller. And **nothing here has
observed a runner pod come up on the digest this repository now pins.** The pod
measured on 2026-09-06 resolved
`sha256:0d20f8ff5940906a99511934e572b0c64fea8cf6eec14809164ea59f7e12de07` — the
hand-built image the pin replaces — because the pin had not been applied yet.
What is verified about the new digest is that it is what CI published, scanned,
asserted and signed, and that it survives templating into the
`AutoscalingRunnerSet`. That it runs a smoke suite successfully is the next
dispatched run's job to show, by the `imageID` check in §1.

## Retiring the yadgar-modules ApplicationSet (ledger 1270b)

This merge deletes `applicationsets/modules.yaml`, `versions/*.yaml` (all
seven), `scripts/versions_pinned.py`, the `versions-pinned` pre-commit hook,
and the `github-scm` Secret creation and its `GITHUB_TOKEN` gate from
`make bootstrap`. The ApplicationSet generated zero Applications before this
merge (its `NotIn` selector already excluded every `yadgar-deployable`
module, since the parent chart cutover, ADR-0786, took over deploying them),
so `kubectl --context kind-yadgar get applicationsets -A` going empty prunes
nothing live.

**NEEDS-MAX, after this merge syncs:**

1. `root` is NOT self-managed — it carries no
   `argocd.argoproj.io/tracking-id` (measured live: its `managedFields` name
   no Argo field manager at all) because `make bootstrap` applies
   `projects/root.yaml` by hand, client-side, and nothing in git ever
   re-applies `root`'s own object; `root`'s own `directory.include` lives
   outside the glob it reads, so it never selects itself. This merge's
   deletion of `applicationsets/modules.yaml` prunes
   `ApplicationSet/yadgar-modules` on its own (a file that stops matching the
   LIVE include, whatever that include's exact text is), but narrowing the
   `include` field itself — `{applications,applicationsets}/*.yaml` to
   `applications/*.yaml` — does not go live on its own. After the prune
   above is observed:
   ```bash
   kubectl --context kind-yadgar diff -f projects/root.yaml
   # expect exactly one field: include: applications/*.yaml
   kubectl --context kind-yadgar apply -f projects/root.yaml
   ```
2. Delete the live Secret: `kubectl --context kind-yadgar -n argocd delete
secret github-scm`. Nothing reads it any more — the ApplicationSet it
   authenticated is gone from git and, once this merge syncs, from the
   cluster too.
3. Revoke that Secret's PAT at the GitHub token source it was minted from
   (the read-only, repo-scoped token `make bootstrap`'s old `GITHUB_TOKEN`
   gate asked for). The token is in 1Password or wherever it was minted;
   this repository holds no copy of it and never did.

**Rollback — NOT a plain revert, and order matters.** A revert restores the
Makefile line, but `make bootstrap` is not re-run, so the Secret must be
recreated by hand:

1. Recreate the Secret by hand, with a FRESH PAT (the one named in step 3
   above is revoked, not recoverable):
   ```bash
   kubectl --context kind-yadgar -n argocd create secret generic github-scm \
     --from-literal=token=<fresh PAT, read-only repo scope>
   ```
2. Revert this merge. `applicationsets/modules.yaml`, `versions/*.yaml`,
   `scripts/versions_pinned.py`, the pre-commit hook and the Makefile lines
   are all preserved verbatim in its diff.
3. If step 1 of the NEEDS-MAX list above was already done — `projects/root.yaml`
   was hand-applied with the narrowed `include` — re-apply the REVERTED
   `projects/root.yaml` by hand too: `kubectl --context kind-yadgar apply -f
projects/root.yaml`. Until that hand apply runs, `root` keeps the
   narrowed, now-reverted-in-git `include` live, and the reinstated
   ApplicationSet starts reconciling under an include that still excludes
   it.

The sections for the yadgar pins from parent chart 0.13.13 to 0.23.2 and for the ledger 925 client-certificate train (B-U8, B-U9, B-N4, B-N5, B-V4 to B-V6) moved, unchanged, to [`MIGRATION_NOTES-archive.md`](MIGRATION_NOTES-archive.md) (yaadgaar #1520). A reference below to one of those sections "above" means that file.

## The yadgar pin moves to parent chart 0.23.8, carrying gateway/iam/task fixes (ledgers 1430, 1422, 1424)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.23.2 to 0.23.8, and `scripts/chart_pin.json`'s
`chart_tag` from `v0.23.2` to `v0.23.8`. `platform_version` stays `0.2.1`:
no platform-sourced operator Application moves. `yadgarhq/chart` main is
ahead of 0.23.8 (at 0.23.9, which additionally pins `platform` 0.2.2); this
PR deliberately stops at 0.23.8 because neither of today's other two
merges needs that platform bump — `platform`#41 is docs-only and
`lifecycle`#28 is a library crate fix that `gateway`/`iam`/`task` do not
yet depend on a new version of.

Three modules move, each the first chart release to carry its fix:

- `gateway` 0.12.0 → 0.12.2 (chart `v0.23.7`, `199eeb9`): `gateway`#109
  (`d4e7d0d`, ledger 1430) retries once on a dropped rate-limit connection
  and warms the Valkey connection in the background at boot
  (`Limiter::warm`, spawned and never awaited — a down or slow Valkey is
  still picked up by the first real call exactly as before). `warm()` logs
  nothing on success or failure by design; there is no boot log line to
  watch for it, only the absence of a connect-caused `DEGRADED`
  (`yadgar_gateway_rate_limit_degraded_total`) tick on the first request.
- `iam` 0.11.1 → 0.11.3 (chart `v0.23.6`, `30487bc`): `iam`#100 (`48f79e5`,
  ledgers 1422, 1424) names `client_auth` in the `"iam listening"` boot
  log and adds a gauge, `yadgar_iam_invalidation_publishing`.
- `task` 0.7.1 → 0.7.2 (chart `v0.23.5`, `2d50f3d`): `task`#76 (`2b30a48`,
  ledger 1422) names `client_auth` in the `"task listening"` boot log.

None of the three adds a new required env, arg, probe or volume — each
change is boot-log/metric-observable only.

Measured 2026-10-11 with helm 3.18.4 against the OCI chart at both tags,
this organisation's values, and a server-side dry run against
`kind-yadgar`:

- `yadgar`: 90 → 90 objects (K3, `scripts/gates/yadgar_render.sha256`). 0
  added, 0 removed, 3 changed: `apps/Deployment//gateway`,
  `apps/Deployment//iam` and `apps/Deployment//task`, and the only field
  that differs on each is `image`.
- The three new images equal their module's own GHCR tag digest
  (`gateway:0.12.2`, `iam:0.11.3`, `task:0.7.2`, checked against each
  package's tag list).
- `kubectl --context kind-yadgar diff` against the rendered manifest: net
  of the known noise a bare `helm template | kubectl diff` adds on every
  object (the `argocd.argoproj.io/tracking-id` annotation Argo itself
  carries, and a `metadata.generation` bump present regardless of this
  pin), the ONLY remaining diffs anywhere are the same three `image`
  lines. No other Deployment, Service, ConfigMap, Secret, StatefulSet or
  CRD changes.

**What runs.** `gateway`, `iam` and `task` each roll (`maxSurge: 1 /
maxUnavailable: 0`, 2 replicas each). No other Deployment, the `-db`
charts, `nats` or `valkey` restart. No migration runs.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.2.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. Read 2026-10-11: gateway/iam/task 2/2/2 at the old digests.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task \
  -o 'custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,IMAGE:.spec.template.spec.containers[0].image'
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.23.8, no operator Application changed.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. gateway/iam/task each 2/2/2, new pod names, new digests.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task \
  -o 'custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,IMAGE:.spec.template.spec.containers[0].image'

# 3. iam's boot line names client_auth and the new pods expose the gauge.
kubectl --context kind-yadgar -n yadgar logs -l app=iam --tail=50 | grep -E "iam listening|client_auth"
kubectl --context kind-yadgar -n yadgar exec deploy/iam -- wget -qO- localhost:9090/metrics 2>/dev/null | grep yadgar_iam_invalidation_publishing

# 4. task's boot line names client_auth.
kubectl --context kind-yadgar -n yadgar logs -l app=task --tail=50 | grep -E "task listening|client_auth"

# 5. gateway: no distinguishing boot log for the Valkey warm (logs nothing
#    by design); confirm no connect-caused DEGRADED tick on first use
#    instead, via the operator's own fresh-login + find_tasks probe.
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --tail=50

# 6. A fresh-login + find_tasks probe (run once by the coordinator)
#    answers normally.
```

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD
— v3.1.8's Application CRD has no `syncPolicy.retry.refresh`, so a revert
does not interrupt a running operation.

Then revert the merge. `yadgar` syncs back to 0.23.2: `gateway`'s,
`iam`'s and `task`'s images go back to their old digests via client-side
apply of the last-applied configuration. No other object changes, nothing
was created, and no migration ran.

## The yadgar pin moves to parent chart 0.23.10: valkey reads its password from a mounted file (ledger 1437)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.23.8 to 0.23.10, and `scripts/chart_pin.json` to
`chart_tag` `v0.23.10`, `platform_version` `0.2.3`. The five platform-sourced
operator Applications (`cert-manager`, `envoy-gateway`, `keda`,
`mariadb-operator`, `prometheus`) move from 0.2.1 to 0.2.3 with it, as
`operator-applications` requires.

`yadgarhq/chart` `v0.23.8..v0.23.10` is two commits, each a `platform` pin
line and the example pins only: `7eb2758` (platform 0.2.2) and `514378e`
(platform 0.2.3). platform 0.2.2 (`platform`#41, `2c150c4`, ledger 1425) is a
README section plus a `values.yaml` comment. platform 0.2.3 (`platform`#42,
`2318f0c`, ledger 1437) changes `templates/valkey.yaml` only:

- valkey reads its password from `valkey-password` mounted as a directory at
  `/etc/valkey/auth` (no `subPath`), not from `env`. `VALKEY_PASSWORD` and
  `VALKEYCLI_AUTH` leave the container's `env`.
- The boot script opens with `set -eu`, hashes the password file beside the
  three TLS files into `/run/valkey/watched.sha256` (was
  `/run/valkey/tls.sha256`), and refuses to start on an empty password.
- The liveness probe re-checks that hash, so a rotated password restarts
  valkey, as it already restarts `gateway`.
- The readiness probe reads the file into `VALKEYCLI_AUTH` and trims a
  trailing CR.

Measured 2026-10-11 with helm 3.18.4 against the OCI charts:

- `yadgar`: 90 → 90 objects (K3), 0 added, 0 removed, 1 changed:
  `apps/Deployment//valkey`, the fields above only.
- The five operator Applications render byte-identically at 0.2.1 and 0.2.3
  with their committed values.
- `kubectl --context kind-yadgar apply --dry-run=server` of the new
  `Deployment/valkey` is accepted. `kubectl diff` against the live object
  shows the same fields only. Secret `valkey-password` holds key `password`.

**What runs.** `Deployment/valkey` rolls by `Recreate`: one cache gap, and the
cache is empty after (token buckets and epoch counters included). During the
gap the gateway's limiter degrades to its per-replica floor and counts
`yadgar_gateway_rate_limit_degraded_total`. The gateway does not roll. The
operator Applications sync to the new revision and change no object.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. Read 2026-10-11: yadgar Synced/Healthy at 0.23.8; operators at 0.2.1.
kubectl --context kind-yadgar -n argocd get applications \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status'
# 2. Read 2026-10-11: valkey 1/1, Recreate.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod)(yadgar_gateway_rate_limit_degraded_total)"
```

### After this merge — go/no-go

```bash
# 1. yadgar Synced/Healthy at 0.23.10, operation Succeeded; the five
#    operators Synced/Healthy at 0.2.3.
kubectl --context kind-yadgar -n argocd get applications \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
# 2. valkey 1/1 on a NEW pod (Recreate), 0 restarts, Ready.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
# 3. Ready listening on tls (6380) and the unix socket only: no 6379.
kubectl --context kind-yadgar -n yadgar get deploy valkey \
  -o 'jsonpath={.spec.template.spec.containers[0].ports}{"\n"}'
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep -E "Ready to accept|TLS|tls|unix|Failed|Error"
# 4. No password in env; the file is mounted.
kubectl --context kind-yadgar -n yadgar get deploy valkey \
  -o 'jsonpath={range .spec.template.spec.containers[0].env[*]}{.name}{"\n"}{end}'   # VALKEY_TLS_AUTH_CLIENTS only
# 5. The hash file is present and matches (the liveness check, rc 0).
#    NEEDS-MAX (an exec into the pod).
kubectl --context kind-yadgar -n yadgar exec deploy/valkey -- sh -c 'cat /run/valkey/watched.sha256 | cut -c67-; sha256sum -c --status /run/valkey/watched.sha256; echo rc=$?'
# 6. Degradation: at most 1 per gateway pod around the gap, then flat.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B2m%5D)"
# 7. No Unhealthy / BackOff events on the new pod.
kubectl --context kind-yadgar -n yadgar get events --field-selector involvedObject.kind=Pod --sort-by=.lastTimestamp | grep valkey
```

Step 5 prints four paths: `/etc/valkey/auth/password` and the three
`/etc/valkey/tls/` files, then `rc=0`. It prints no secret value.

8. Gateway limited calls answer normally (no 503 from `WRONGPASS`), and 9.
   a fresh login (`POST /auth/login`, estate C-01) answers 200. One request
   covers both. This is the gateway MCP request shape that works (ledger
   1447; the same shape as the 0.23.1 go/no-go above). The gateway requires
   `mcp-protocol-version` and it must equal the `_meta` version, or the gateway
   answers 400 (`mcp::cross_check_headers`). `mcp-method` and `mcp-name` are
   cross-checked only when present, so the request below sends them to match
   the body. A request that probes with an unknown bearer token proves a
   different hop. The password is read without echo and the token is unset at
   the end.

```bash
G='https://gateway.yadgar.internal:18443'; PV='2026-07-28'; CLAIM='local/claude/scratch'
read -rs -p 'claude-probe password: ' PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(P="$PW" jq -nc '{username:"claude-probe",password:env.P,label:"host-curl"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                       # expect 200
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
curl -sS --max-time 30 -w '%{stderr}HTTP %{http_code}\n' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  -H 'content-type: application/json' -H "mcp-protocol-version: $PV" \
  -H 'mcp-method: tools/call' -H 'mcp-name: find_tasks' -H "x-yadgar-project: $CLAIM" \
  --data-binary @<(jq -nc --arg pv "$PV" '{jsonrpc:"2.0",id:1,method:"tools/call",params:{name:"find_tasks",arguments:{page_size:5},_meta:{"io.modelcontextprotocol/protocolVersion":$pv,"io.modelcontextprotocol/clientCapabilities":{}}}}') \
  "$G/" | jq -c 'if type=="object" then {error, isError: .result.isError} else . end' 2>/dev/null
unset TOKEN
```

Expect login HTTP 200, then HTTP 200 with no JSON-RPC `error` and no
`isError`.

No-go: valkey not 1/1, restarting or not Ready (an empty or unreadable
password file refuses the boot and names the path in the log); port 6379
present; `VALKEY_PASSWORD` or `VALKEYCLI_AUTH` still in `env`; step 5 not
`rc=0`; the degradation counter still increasing 2 minutes after the new
pod's Ready; or a login that does not answer 200.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD.

Then revert the merge. `yadgar` syncs back to 0.23.8: valkey reads its
password from `env` again (one more `Recreate`, one more cache gap), and a
password rotation again needs a manual valkey restart. The five operator
Applications sync back to 0.2.1 and change no object. Nothing was created
outside `Deployment/valkey`, and no migration ran.

## The yadgar pin moves to parent chart 0.23.15, carrying gateway 0.12.3, iam 0.11.4 and three `-db` dependency bumps (ledgers 1438, 1439)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.23.10 to 0.23.15, and `scripts/chart_pin.json`'s
`chart_tag` from `v0.23.10` to `v0.23.15`. `platform_version` stays `0.2.3`:
no platform-sourced operator Application moves.

`v0.23.15` (`7a6ff6f`) is the first `yadgarhq/chart` tag that carries both
gateway 0.12.3 and iam 0.11.4. `v0.23.10..v0.23.15` is five commits, one tag
each, and each moves one `chart/Chart.yaml` pin and the two example pins:

- `project-db` 0.6.0 → 0.6.1 (chart `v0.23.11`, `a37e121`): `project-db`#57
  (`a3e9c3f`), `Cargo.lock` only (tokio 1.53.1 → 1.53.2, uuid 1.26.1 →
  1.27.0).
- `iam-db` 0.10.0 → 0.10.1 (chart `v0.23.12`, `2b54c92`): `iam-db`#87
  (`5980d80`), the same two `Cargo.lock` bumps.
- `task-db` 0.9.0 → 0.9.1 (chart `v0.23.13`, `72aae9e`): `task-db`#88
  (`d226579`), the same two `Cargo.lock` bumps.
- `iam` 0.11.3 → 0.11.4 (chart `v0.23.14`, `cf104f2`): `iam`#101
  (`1e9086c`, ledger 1439). The broker hop's client leaf moves onto
  `yadgar-lifecycle` v0.2.21's `File::named_certificate`, so it exports its
  own `yadgar_tls_certificate_not_after_seconds{service="iam",kind="client",name="broker"}`
  series beside iam-db's unnamed client series. It reads the same three
  files as before (`NATS_TLS_CA_FILE`, `NATS_TLS_CLIENT_CERT_FILE`,
  `NATS_TLS_CLIENT_KEY_FILE`, from the existing `nats-client-cert` mount).
  Also: `serve_and_drain` split into helpers (no behaviour change), and
  rustls 0.23.45 → 0.23.46 in `Cargo.lock`.
- `gateway` 0.12.2 → 0.12.3 (chart `v0.23.15`, `7a6ff6f`): `gateway`#110
  (`69cd117`, ledger 1438). `Limiter::warm` now retries until valkey
  answers: every 5 s after an outage, every 60 s after a rejected
  credential. Both intervals are constants, not chart values. Each failed
  attempt logs one line ("the rate-limit cache is unreachable" at warn, or
  "the rate-limit cache REFUSED this gateway's credential" at error).

Under `chart/` the only changes between the two published artifacts are the
`Chart.yaml`/`Chart.lock` pins, each vendored subchart's
`version`/`appVersion`, and the five vendored `image.digest` values. No
template and no values key changed.

Measured 2026-10-16 with helm 3.18.4 against the OCI chart at both tags,
this organisation's values, and a server-side dry run against
`kind-yadgar`:

- `yadgar`: 90 → 90 objects (K3, `scripts/gates/yadgar_render.sha256`). 0
  added, 0 removed, 5 changed: `apps/Deployment//gateway`, `//iam`,
  `//iam-db`, `//project-db` and `//task-db`. The only field that differs
  on each is `spec.template.spec.containers[0].image`.
- Each new image digest equals its module's own GHCR tag digest, read
  anonymously from the registry: `gateway:0.12.3` `sha256:ca33483d…`,
  `iam:0.11.4` `sha256:97b194e6…`, `iam-db:0.10.1` `sha256:91f5022e…`,
  `project-db:0.6.1` `sha256:38b94356…`, `task-db:0.9.1` `sha256:bd3908ad…`.
- `kubectl --context kind-yadgar diff` of the five rendered Deployments:
  at 0.23.10 it is empty; at 0.23.15 it is the five `image` lines and the
  `metadata.generation` bump that comes with them, nothing else.

**What runs.** `gateway`, `iam`, `iam-db`, `project-db` and `task-db` each
roll (`RollingUpdate`, `maxSurge: 1 / maxUnavailable: 0`, 2 replicas each,
read 2026-10-16). `project`, `task`, `nats`, `valkey` and the MariaDB
instances do not restart. No migration file changed in any `-db` repository
(`git diff --stat` of each tag pair is `Cargo.lock` only).

**The settled epoch moves.** `settled_gate.render_key` gives K
`44c4bbcd…` at `origin/main` (the same K the #99 merge's settled-dispatch
run logged) and `438cd122…` with this change. So the push to main runs
`settled-dispatch.yaml`, which must dispatch `yadgarhq/argocd-verify`'s
`settled.yaml` with a token from the App `yadgarhq-settled-dispatch`
(ADR-0912). The #99 merge's run minted that token but sent 0 dispatches,
because its epoch already had a verdict. This merge is the first real
dispatch through that App.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.10.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. Read 2026-10-16: the five Deployments 2/2, at the old digests.
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID' \
  | grep -E '^(gateway|iam|iam-db|project-db|task-db)-[a-z0-9]{6,10}-[a-z0-9]{5} '
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.23.15.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. Image currency by pod imageID DIGEST (ADR-0553), not by Synced. Expect
#    gateway ca33483d…, iam 97b194e6…, iam-db 91f5022e…, project-db 38b94356…,
#    task-db bd3908ad…, two pods each.
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID' \
  | grep -E '^(gateway|iam|iam-db|project-db|task-db)-[a-z0-9]{6,10}-[a-z0-9]{5} '

# 3. iam: the broker leaf exports its own series beside iam-db's unnamed one.
#    Expect two client series per iam pod, one with name="broker".
kubectl --context kind-yadgar get --raw '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_tls_certificate_not_after_seconds%7Bservice%3D%22iam%22%2Ckind%3D%22client%22%7D'

# 4. gateway: no warm-up failure lines once valkey answers. A line or two in
#    the first seconds of a pod is the retry doing its job; a repeating line
#    is a cache outage (warn) or a wrong password (error).
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --tail=100 \
  | grep -E 'rate-limit cache (is unreachable|REFUSED)'

# 5. The settled gate was dispatched by the App, on this merge's epoch.
#    Expect event workflow_dispatch and triggering actor
#    yadgarhq-settled-dispatch[bot], created after the merge.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .actor.login, .created_at, .conclusion] | @tsv'

# 6. FALLBACK, only when step 5 shows no workflow_dispatch run by
#    yadgarhq-settled-dispatch[bot] within about 10 min of the merge. A 403
#    makes settled_dispatch.py exit 3 (the settled-dispatch run goes red), and
#    the cron fires only every 2-5 h. Estate refuses at deadline (A + 3900 s)
#    + 30 min, about 95 min after the merge, so dispatch by hand before then.
#    NEEDS-MAX (a write to argocd-verify's Actions):
#    gh-personal workflow run settled.yaml --repo yadgarhq/argocd-verify --ref main
```

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD.
v3.1.8's Application CRD has no `syncPolicy.retry.refresh`, so a revert
does not interrupt a running operation.

Then revert the merge. `yadgar` syncs back to 0.23.10: the five images go
back to their old digests by client-side apply of the last-applied
configuration. No other object changes, nothing was created, and no
migration ran.

## The yadgar pin moves to parent chart 0.24.9, carrying seven module patch releases and platform 0.2.4

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.23.15 to 0.24.9, `scripts/chart_pin.json`'s
`chart_tag` from `v0.23.15` to `v0.24.9` and its `platform_version` from
0.2.3 to 0.2.4, and the `targetRevision` of the five platform-sourced
operator Applications (`cert-manager`, `envoy-gateway`, `keda`,
`mariadb-operator`, `prometheus`) from 0.2.3 to 0.2.4.

`v0.24.0` was a spurious minor bump: a `ci:`-only change was read as
breaking (ledger 1518). No breaking change happened between `v0.23.15` and
`v0.24.9`. All 18 commits in `v0.23.15..v0.24.9` are `ci:` commits that move
one `chart/Chart.yaml` pin or the example pins, plus one prose edit to the
chart's `ci.yaml` (ledger 1286, `chart`#46).

- `gateway` 0.12.3 → 0.12.5: tests (`tests/valkey_auth.rs`,
  `tests/valkey_warm_boot.rs`) and `ci.yaml` only. The image digest still
  changes, because the release rebuilds the image.
- `iam` 0.11.4 → 0.11.6: `run` split into `run` and `broker_and_watch`
  (`src/main.rs`, no behaviour change), and `ci.yaml`.
- `iam-db` 0.10.1 → 0.10.3, `project-db` 0.6.1 → 0.6.3, `task-db` 0.9.1 →
  0.9.3: rustls 0.23.46 and `yadgar-dial` v0.2.17 (`Cargo.toml`,
  `Cargo.lock`), and `ci.yaml`.
- `project` 0.3.1 → 0.3.3, `task` 0.7.2 → 0.7.4: rustls 0.23.46
  (RUSTSEC-2026-0346 to -0349; `Cargo.lock`), and `ci.yaml`.
- `config` 0.2.0 → 0.2.1: `ci.yaml` only. It renders nothing.
- `platform` 0.2.3 → 0.2.4: `Chart.yaml` version and appVersion only. `diff -r`
  of the two pulled charts shows no other difference, so the five operator
  Applications render the same objects.

Measured 2026-10-16 with helm 3.20.2 against the OCI chart at both tags and
this organisation's values:

- `yadgar`: 90 → 90 objects (K3, `scripts/gates/yadgar_render.sha256`). 0
  added, 0 removed, 7 changed: the `gateway`, `iam`, `iam-db`, `project`,
  `project-db`, `task` and `task-db` Deployments. The only line that differs
  on each is `image`.
- Each new image digest equals its module's own GHCR tag digest, read
  anonymously from the registry: `gateway:0.12.5` `sha256:b6f06309…`,
  `iam:0.11.6` `sha256:b743b461…`, `iam-db:0.10.3` `sha256:7a1a2218…`,
  `project:0.3.3` `sha256:4346019e…`, `project-db:0.6.3` `sha256:4a5ce226…`,
  `task:0.7.4` `sha256:b623b5b5…`, `task-db:0.9.3` `sha256:82017962…`.
- Not measured: a server-side dry run against `kind-yadgar`.

**What runs.** The seven module Deployments roll. `nats`, `valkey` and the
MariaDB instances do not restart. No migration file changed in any module
(`git diff --stat` of each tag pair shows no migration path).

**The settled epoch moves.** `settled_gate.render_key` gives K `438cd122…` at
`origin/main` and `aecb5d95…` with this change. So the push to main runs
`settled-dispatch.yaml`, which dispatches `yadgarhq/argocd-verify`'s
`settled.yaml` with a token from the App `yadgarhq-settled-dispatch`
(ADR-0912).

### Before this merge, read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.15 (read 2026-10-16).
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
```

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.24.9.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. Image currency by pod imageID DIGEST (ADR-0553), not by Synced. Expect
#    gateway b6f06309…, iam b743b461…, iam-db 7a1a2218…, project 4346019e…,
#    project-db 4a5ce226…, task b623b5b5…, task-db 82017962…
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID' \
  | grep -E '^(gateway|iam|iam-db|project|project-db|task|task-db)-[a-z0-9]{6,10}-[a-z0-9]{5} '

# 3. The settled gate was dispatched by the App on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .actor.login, .created_at, .conclusion] | @tsv'
```

### Rollback, a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD.

Then revert the merge. `yadgar` syncs back to 0.23.15: the seven images go
back to their old digests. The five operator Applications sync back to
0.2.3 and change no object. Nothing was created, and no migration ran.

## The yadgar pin moves to parent chart 0.24.17, carrying per-hop request timeouts, telemetry v0.2.0 and platform 0.2.5

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.24.9 to 0.24.17, `scripts/chart_pin.json`'s
`chart_tag` from `v0.24.9` to `v0.24.17` and its `platform_version` from
0.2.4 to 0.2.5, and the `targetRevision` of the five platform-sourced
operator Applications (`cert-manager`, `envoy-gateway`, `keda`,
`mariadb-operator`, `prometheus`) from 0.2.4 to 0.2.5.

All 8 commits in the chart's `v0.24.9..v0.24.17` are `ci:` commits that each
move one `chart/Chart.yaml` pin.

- `gateway` 0.12.5 → 0.12.6, `iam` 0.11.6 → 0.11.7, `project` 0.3.3 →
  0.3.4, `task` 0.7.4 → 0.7.5: each backend hop's request timeout is a chart
  value (ADR-0925 Q-C1). `yadgar-dial` v0.2.20 and `yadgar-telemetry` v0.2.0.
- `iam-db` 0.10.3 → 0.10.4, `project-db` 0.6.3 → 0.6.4, `task-db` 0.9.3 →
  0.9.4: `yadgar-telemetry` v0.2.0 and `yadgar-dial` v0.2.20 (`Cargo.toml`,
  `Cargo.lock` only).
- `platform` 0.2.4 → 0.2.5: the NATS broker reads both client passwords
  from mounted files and restarts in place when one rotates (ADR-0924,
  ledger 1440). A new render check refuses a non-alpine broker image, a
  disabled or moved monitor port, and an adopter `nats.container.patch` or
  `nats.podTemplate.patch` list (helm would replace the chart's own list).
  This organisation's values set none of them, and the render passes.
- `config` 0.2.1: unchanged.

**New required env at boot, rendered from chart defaults.** The four callers
now refuse to boot without a request timeout per hop: there is no
compiled-in default (ADR-0569). This organisation's values set only `tls` in
the `gateway.{iam,task,project}` and `{iam,project,task}.*Db` blocks, so the
chart defaults render:

| Deployment | Variable                             | Value |
| ---------- | ------------------------------------ | ----- |
| gateway    | `TASK_REQUEST_TIMEOUT_SECONDS`       | 16    |
| gateway    | `IAM_REQUEST_TIMEOUT_SECONDS`        | 30    |
| gateway    | `PROJECT_REQUEST_TIMEOUT_SECONDS`    | 30    |
| iam        | `IAM_DB_REQUEST_TIMEOUT_SECONDS`     | 30    |
| project    | `PROJECT_DB_REQUEST_TIMEOUT_SECONDS` | 30    |
| task       | `TASK_DB_REQUEST_TIMEOUT_SECONDS`    | 30    |

The new images under the old chart exit at boot. Chart and images move
together in this one pin, and a revert moves them back together.

**Behaviour change: gateway → task drops from 30 s to 16 s.** A `task` call
that has not started its answer after 16 s now fails at the gateway. Task →
task-db stays at 30 s, with task-db's pool acquire at 25 s, so the inner hop
can now outlast the outer one. A write still in flight when the gateway gives
up can commit, and a client retry gets a new idempotency key. This deadline
inversion is tracked in ledger 1522.

**`yadgar_call_duration_seconds` becomes a histogram** (`yadgar-telemetry`
v0.2.0, ADR-0925 Q-C2). Its `quantile` series are replaced by `_bucket{le}`.
No rule or dashboard reads them.

Measured 2026-10-17 with helm 4.3.0 (CI runs 3.18.4; K3 at 0.24.9 matched
the committed table under 4.3.0) against the OCI chart at both tags and this
organisation's values:

- `yadgar`: 90 → 90 objects (K3, `scripts/gates/yadgar_render.sha256`). 0
  added, 0 removed, 8 changed: the seven module Deployments and
  `StatefulSet/nats`.
- The seven Deployments change `image`. Four of them also gain the env in
  the table above. Nothing else differs on them.
- Each new image digest equals its module's own GHCR tag digest, read
  anonymously from the registry: `gateway:0.12.6` `sha256:30c51945…`,
  `iam:0.11.7` `sha256:5cad0b80…`, `iam-db:0.10.4` `sha256:00fe637a…`,
  `project:0.3.4` `sha256:73ce6237…`, `project-db:0.6.4` `sha256:79ba3a4b…`,
  `task:0.7.5` `sha256:5128488c…`, `task-db:0.9.4` `sha256:30e788a0…`.
- `StatefulSet/nats`: `command`/`args` become a `/bin/sh -c` wrapper that
  hashes both passwords into `/var/run/nats/auth.sha256` and execs
  nats-server. `NATS_PASSWORD` and `NATS_PASSWORD_GATEWAY` leave `env` as
  `secretKeyRef`s. The liveness probe is an `exec` that runs `sha256sum -c`
  before `/healthz`. The volumes `nats-auth-iam` (Secret `nats-auth`) and
  `nats-auth-gateway` (Secret `nats-auth-gateway`) are added and mounted
  read-only.
- The five operator Applications render byte-identical objects at 0.2.4
  and 0.2.5 (cert-manager 50, envoy-gateway 19, keda 29, mariadb-operator
  32, prometheus 7).
- Server-side dry run against `kind-yadgar` (ADR-0881):
  `kubectl --context kind-yadgar -n yadgar diff` of the 0.24.9 render is
  empty. The new pin differs on exactly the 8 objects above, with the same
  fields, and the API server admits them. Argo's tracking annotation
  `argocd.argoproj.io/tracking-id: yadgar:<group>/<Kind>:yadgar/<name>` is
  added to each rendered object first. Without it every object reads as
  changed.

**What runs.** The seven module Deployments roll. `nats-0` rolls once
(`replicas: 1`): up to 40 s of lame-duck drain, then the clients redial
within 60 s (ADR-0893). `valkey` and the MariaDB instances do not restart. No
migration file changed in any module.

**The settled epoch moves.** `settled_gate.render_key` gives K `aecb5d95…` at
`origin/main` and `e2412b9a…` with this change. So the push to main runs
`settled-dispatch.yaml`, which dispatches `yadgarhq/argocd-verify`'s
`settled.yaml` with a token from the App `yadgarhq-settled-dispatch`
(ADR-0912).

### Before this merge, read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.24.9 (read 2026-10-17).
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
```

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.24.17.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. Image currency by pod imageID DIGEST (ADR-0553), not by Synced. Expect
#    gateway 30c51945…, iam 5cad0b80…, iam-db 00fe637a…, project 73ce6237…,
#    project-db 79ba3a4b…, task 5128488c…, task-db 30e788a0…
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID' \
  | grep -E '^(gateway|iam|iam-db|project|project-db|task|task-db)-[a-z0-9]{6,10}-[a-z0-9]{5} '

# 3. nats-0 restarted once onto the wrapper and is Ready. Expect a recent
#    start time, READY true, and the exec liveness probe.
kubectl --context kind-yadgar -n yadgar get pod nats-0 \
  -o 'custom-columns=START:.status.startTime,READY:.status.containerStatuses[0].ready,PROBE:.spec.containers[0].livenessProbe.exec.command[2]'

# 4. The settled gate was dispatched by the App on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .actor.login, .created_at, .conclusion] | @tsv'
```

### Rollback, a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD.

Then revert the merge. `yadgar` syncs back to 0.24.9: the seven images go
back to their old digests and the request-timeout env leaves. `nats-0` rolls
a second time, back to the `secretKeyRef` env and the `httpGet` probe. The
five operator Applications sync back to 0.2.4 and change no object. Nothing
was created, and no migration ran.

## The yadgar pin moves to parent chart 0.25.8, and the D35 seeder writes this organisation's project registry

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.24.17 to 0.25.8, `scripts/chart_pin.json`'s
`chart_tag` from `v0.24.17` to `v0.25.8` and its `platform_version` from
0.2.5 to 0.2.6, and the `targetRevision` of the five platform-sourced
operator Applications from 0.2.5 to 0.2.6. It declares `seeder.registry`
(plans/the-d35-seeder.md stage 7) and adds `seeder` to
`project.networkPolicy.clients`. `project-db.networkPolicy.clients` stays
`[project]`.

Module versions in the chart's `v0.24.17..v0.25.8`:

- `gateway` 0.12.6 → 0.12.9: `/admin` routes need no `x-yadgar-project`
  (ledgers 1545, 1550); `/admin/issue-enrolment` accepts and echoes
  `revoke_existing_credentials` (ADR-0943, ledger 1579).
- `iam` 0.11.7 → 0.11.8: relays `revoke_existing_credentials` and evicts on a
  revoking redemption (ADR-0943).
- `iam-db` 0.10.4 → 0.10.6: revokes every credential on a flagged
  re-enrolment's redemption (ADR-0943). **Migration 15**: `ALTER TABLE
iam_enrolment ADD COLUMN revoke_existing_credentials TINYINT(1) NOT NULL
DEFAULT 0`.
- `project` 0.3.4 → 0.3.5: serves `SyncProjects` for the seeder only
  (common name `seeder-caller`, principal `yadgar:system:seeder`), relayed to
  `project-db` (ADR-0936, ADR-0942).
- `project-db` 0.6.4 → 0.7.0: `SyncProjects` applies the declaration in one
  transaction; refuses roots containing `/`; refuses to archive more than
  half of the active org rows unless `allowMassArchive` (ADR-0939);
  `RegisterProject` refuses org-class paths. **Migration 5**: `CREATE TABLE
IF NOT EXISTS project_sync_lock` with its one sentinel row.
- `seeder` 0.1.0: new. A Job (sync-wave 1, `Replace=true,Force=true`, no
  CronJob, ADR-0940), its ConfigMap `seeder-registry` and ServiceAccount.
- `platform` 0.2.5 → 0.2.6: issues `seeder-client-tls`, common name
  `seeder-caller`.
- `config` 0.2.1, `task` 0.7.5, `task-db` 0.9.4: unchanged.

**The declaration.** Roots `yadgarhq` (sourceRepo `yadgarhq/argocd`) and
`estate` (sourceRepo `yadgarhq/estate`). Projects: every non-archived
yadgarhq repository, 22 rows `yadgarhq/<repo>`, plus `estate/smoke` (ledger
1244 option B). `deploy` is archived and left out. `allowMassArchive: false`.

**The registry is empty before this merge.** Read 2026-10-18, read-only:
each gateway replica logged `the project registry is loaded … paths: 0` at
its last boot (2026-10-17 17:35/17:36 UTC); that load is `ListProjects`
through `project`. Since the `project-db` pods started, `yadgar_calls_total`
on `project-db` carries `tool="ListProjects"` only: no row reached the store
through its RPCs. A direct-database write after the last gateway boot is not
observable this way. So the first sync inserts 25 rows (2 roots, 23
projects) and archives nothing. If exactly one undeclared row did exist,
archiving 1 of 1 active rows is more than half: the ADR-0939 guard refuses,
the Job fails and `yadgar` reads Degraded, and nothing is archived.

**Behaviour change: estate smoke claims move refusal class.** Estate runs
claim `estate/<run-id>-<attempt>`. Today they count as
`PROJECT_UNRESOLVABLE`. After this merge they resolve to the anchor
`estate` and count as `PROJECT_UNREGISTERED_ORG` (ADR-0673). Counting mode
refuses nobody (ADR-0841). The estate PR that claims `estate/smoke` is ledger
1244's remaining step. `project_probe.py`'s `probe-unregistered/…` claim has
no root and stays `PROJECT_UNRESOLVABLE`.

Measured 2026-10-18 with helm 4.3.0 and helm 3.18.4 (both render the same
table) against the OCI chart at both tags and this organisation's values:

- `yadgar`: 90 → 94 objects. Added: `Certificate/seeder-client-tls`,
  `Job/seeder`, `ConfigMap/seeder-registry`, `ServiceAccount/seeder`.
  Changed: the `gateway`, `iam`, `iam-db`, `project` and `project-db`
  Deployments (`image` only) and `NetworkPolicy/project-ingress` (admits
  `app: seeder` on 50052). Nothing removed.
- Each new image digest equals its GHCR tag digest, read anonymously:
  `gateway:0.12.9` `sha256:4a42f8b2…`, `iam:0.11.8` `sha256:e6f857c2…`,
  `iam-db:0.10.6` `sha256:7cdf4dfa…`, `project:0.3.5` `sha256:1b0d7fb2…`,
  `project-db:0.7.0` `sha256:4bf83393…`, `seeder:0.1.0` `sha256:861f8021…`.
- Boot audit: no module's env reads changed between the two pins; the
  seeder binary's nine required env names (`src/config.rs` at v0.1.0) are
  all in the rendered Job.
- The five operator Applications render byte-identical objects at 0.2.5
  and 0.2.6 (cert-manager 50, envoy-gateway 19, keda 29, mariadb-operator
  32, prometheus 7).
- Server-side dry run against `kind-yadgar` (ADR-0881), with Argo's
  tracking annotation added and the 13 hook objects left out:
  `kubectl --context kind-yadgar -n yadgar diff` of the 0.24.17 render is
  empty. The new render differs on exactly the 10 objects above, and the API
  server admits them.

**What runs.** Five Deployments roll. `iam-db` and `project-db` run their
migrations on boot. In wave 1, the seeder Job sends one `SyncProjects`.

**The settled epoch moves.** `settled_gate.render_key` gives K `e2412b9a…` at
`origin/main` and `99f5fb04…` with this change.

### Before this merge, read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.24.17 (read 2026-10-18).
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
```

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.25.8.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The seeder Job completed, and its log carries the five counts.
#    Expect inserted 25, updated 0, archived 0, reactivated 0, unchanged 0.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,FAILED:.status.failed'
kubectl --context kind-yadgar -n yadgar logs job/seeder

# 3. Within one registry poll (60 s), each gateway replica's registry holds
#    the rows. The debug-level refresh line is not logged at info, so read
#    the resolution counter after an estate run or an operator call:
#    yadgar_gateway_project_resolution_total{outcome="exact"} appears.

# 4. Image currency by pod imageID DIGEST (ADR-0553).
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID' \
  | grep -E '^(gateway|iam|iam-db|project|project-db)-[a-z0-9]{6,10}-[a-z0-9]{5} '
```

### Rollback

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD.

**A plain revert does not bring back `iam-db` 0.10.4 or `project-db` 0.6.4
once their new pods have migrated.** `yadgar-store` refuses to boot a binary
against a database that is ahead of it (`check_not_ahead`): iam-db would be
at migration 15 against a binary that knows 14, project-db at 5 against 4.
The new pods keep serving while the reverted pods fail, and `yadgar` reads
Degraded. So a rollback of those two is a forward fix. `gateway`, `iam` and
`project` revert cleanly.

To stop the seeder only, remove the `seeder.registry` block in a PR: the
Job, ConfigMap and ServiceAccount stop rendering (no automated prune, so
Argo shows them OutOfSync until pruned by hand). Rows already written stay;
they are inert while gateway validation is `counting`. This works ONLY while
the block is optional: seeder 0.1.0 is ADR-0857's expand step, and once a
later parent makes `seeder.registry` required, removing it fails the render
(ledger 1598).

## The yadgar pin moves to parent chart 0.25.9, carrying project-db 0.7.1's migration 6 so the seeder's first sync can apply

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.25.8 to 0.25.9 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.25.8` to `v0.25.9`. `platform_version` stays 0.2.6, so
the operator Applications do not move.

The chart's `v0.25.8..v0.25.9` moves one pin:

- `project-db` 0.7.0 → 0.7.1 (project-db#64): **migration 6,
  `project_class_columns`**, append-only. It adds `source_repo`,
  `owner_user_id` and `visibility` and the two class CHECKs with `IF NOT
EXISTS`, so on a store created by v0.2.0 or later it is a no-op.
- Unchanged: `config` 0.2.1, `gateway` 0.12.9, `iam` 0.11.8, `iam-db`
  0.10.6, `project` 0.3.5, `seeder` 0.1.0, `task` 0.7.5, `task-db` 0.9.4,
  `platform` 0.2.6.

**Why.** After #104 synced, `Job/seeder` failed (3 pods, backoff limit):
`project refused the sync with Internal: storage error`. The cause was
project-db 0.7.0's `SyncProjects` hitting `1054 Unknown column
'source_repo'`. kind-yadgar's store was migrated by v0.1.x before #33
edited migration 1 in place, so its ledger read 1–4 (then 5) and it never
got the class columns. `yadgar` reads `Degraded` only because of that Job
(the sync operation's one non-Synced task is `Job/seeder`, "Job has reached
the specified backoff limit"). The store holds no rows, so migration 6's
CHECK has nothing to refuse.

Measured 2026-10-18 (helm 4.3.0 and 3.18.4 render the same table):

- `yadgar`: 94 → 94 objects, none added or removed, 1 changed:
  `Deployment/project-db`, `image` only, `sha256:4bf83393…` →
  `sha256:7db5a1b8…`, which equals `project-db:0.7.1`'s GHCR tag digest.
- Server-side dry run against `kind-yadgar` (ADR-0881), tracking annotation
  added, the 13 hook objects left out: the 0.25.8 render is an empty diff,
  failed `Job/seeder` included (its spec equals the render). The 0.25.9
  render differs on `Deployment/project-db` alone: `image`, and
  `generation` 45 → 46.

**What runs.** `project-db` rolls and runs migration 6 on boot. Each new pod
logs `schema at migration 6`. Argo re-runs the sync; wave 1 waits for
`project-db` to be healthy, then `Replace=true,Force=true` deletes the
failed `Job/seeder` and re-creates it. **The deletion takes the failed run's
pods and logs with it**, so read them now if they are wanted. The new run
sends one `SyncProjects`.

**The settled epoch moves.** K `99f5fb04…` at `origin/main`, `6390eb94…`
with this change.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.25.9.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. project-db migrated. Expect "schema at migration 6" once per pod.
for p in $(kubectl --context kind-yadgar -n yadgar get pods -l app=project-db -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -o 'schema at migration [0-9]*'
done

# 3. The seeder Job succeeded. Expect SUCCEEDED 1, and the log line with
#    inserted 25, updated 0, archived 0, reactivated 0, unchanged 0.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,FAILED:.status.failed'
kubectl --context kind-yadgar -n yadgar logs job/seeder
```

### Rollback

If `yadgar`'s operation is Running or retrying, NEEDS-MAX `argocd app
terminate-op yadgar` first. Once a 0.7.1 pod has migrated, a revert to 0.7.0
crash-loops (`check_not_ahead`: store at 6, binary knows 5), so the rollback
is a forward fix. Before migration 6 has run, a revert returns to the
failing-seeder state of 0.25.8.

## The yadgar pin moves to parent chart 0.25.12: gateway refuses writes to archived projects (ADR-0941), and project and project-db carry the gateway's request id

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.25.9 to 0.25.12 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.25.9` to `v0.25.12`. `platform_version` stays 0.2.6, so
the operator Applications do not move.

The chart's `v0.25.9..v0.25.12` is three `ci: pin` commits:

- `gateway` 0.12.9 → 0.12.10 (gateway#118, ADR-0941, ledger 1612): the
  loaded registry keeps each path's and alias's status. A write claim that
  lands on an `ARCHIVED` project counts as `PROJECT_ARCHIVED` in `counting`
  mode and is refused in `enforcing`. Reads still answer.
- `project` 0.3.5 → 0.3.6 (project#38, ledgers 1254, 764, 762): reads and
  forwards the gateway's `x-yadgar-request-id`; drops aliases under the
  reserved root.
- `project-db` 0.7.1 → 0.7.2 (project-db#65, ledgers 1254, 762): records the
  forwarded `x-yadgar-request-id` when the `Scope` carries none.
- Unchanged: `config` 0.2.1, `iam` 0.11.8, `iam-db` 0.10.6, `seeder` 0.1.0,
  `task` 0.7.5, `task-db` 0.9.4, `platform` 0.2.6.

**No migration.** None of the three changes `src/schema.rs`; project-db stays
at migration 6. No env read, chart template or values default changed.

Measured 2026-10-18 (helm 4.3.0 and 3.18.4 render the same table):

- `yadgar`: 94 → 94 objects, none added or removed, 3 changed: the
  `gateway`, `project` and `project-db` Deployments, `image` only. Each
  digest equals its GHCR tag digest: `gateway:0.12.10` `sha256:51b67c2a…`,
  `project:0.3.6` `sha256:c2f81e46…`, `project-db:0.7.2` `sha256:b25cf02e…`.
- Server-side dry run against `kind-yadgar` (ADR-0881), tracking annotation
  added, the 13 hook objects left out: the 0.25.9 render is an empty diff.
  The 0.25.12 render differs on exactly those 3 Deployments, `image` and
  `generation` only.

**Live state before the merge, read 2026-10-18.** `yadgar` 0.25.9 Synced,
Healthy, last operation Succeeded. `Job/seeder` succeeded at 10:59:56Z and
logged `inserted 25, updated 0, archived 0, reactivated 0, unchanged 0`. Both
project-db pods log `schema at migration 6`. Prometheus:
`yadgar_gateway_project_resolution_total{outcome="exact"}` 12, and
`yadgar_gateway_project_refusal_total` has one series,
`reason="PROJECT_UNRESOLVABLE"` 1. No row is archived.

**What runs.** Three Deployments roll. Argo re-syncs, and `Replace=true,Force=true`
deletes and re-creates `Job/seeder`, taking the previous run's log with it.
The re-run converges with nothing to change.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.25.12, and the three Deployments ready.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar get deploy gateway project project-db

# 2. The seeder re-ran and changed nothing. Expect SUCCEEDED 1 and
#    inserted 0, updated 0, archived 0, reactivated 0, unchanged 25.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,FAILED:.status.failed'
kubectl --context kind-yadgar -n yadgar logs job/seeder

# 3. Gateway refusals: no PROJECT_ARCHIVED series (no row is archived), and
#    no rise in the other reasons beyond the deliberate probe's
#    PROJECT_UNRESOLVABLE. Each gateway pod restarts, so its counters start
#    from zero; read per pod.
#    sum by (reason)(yadgar_gateway_project_refusal_total)
```

### Rollback

If `yadgar`'s operation is Running or retrying, NEEDS-MAX `argocd app
terminate-op yadgar` first. Then a revert: no migration ran, so all three
Deployments return to their 0.25.9 images cleanly, and the seeder re-runs
with every row `unchanged`.

## The yadgar pin moves to parent chart 0.25.14: the gateway's registry poll sends `x-yadgar-request-id` (ledger 1254)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.25.12 to 0.25.14 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.25.12` to `v0.25.14`. `platform_version` stays 0.2.6, so
the operator Applications do not move.

The chart's `v0.25.12..v0.25.14` is three commits:

- chart#51 (v0.25.13): the examples and `chart/ci/values.yaml` declare a
  placeholder `seeder.registry`, and the three example sources hold every
  server at `clientAuth: "required"`. `chart/ci` stays at `"off"`. No
  template, `chart/values.yaml` or dependency changed, so nothing reaches
  this Application, which states its own `valuesObject`.
- `ci: pin the examples at v0.25.13`.
- `gateway` 0.12.10 → 0.12.11 (gateway#119, ledger 1254): the project
  registry poll mints one `x-yadgar-request-id` per load and sends it, so
  `project` and `project-db` can join their records for it.
- Unchanged: `config` 0.2.1, `iam` 0.11.8, `iam-db` 0.10.6, `project` 0.3.6,
  `project-db` 0.7.2, `seeder` 0.1.0, `task` 0.7.5, `task-db` 0.9.4,
  `platform` 0.2.6.

**No migration, no new env.** The gateway holds no schema. gateway#119
changes `src/project/registry.rs` and `src/upstream/request_id.rs` only: no
env read, chart template or values default changed.

Measured 2026-10-18 (helm 4.3.0 and 3.18.4 render the same table):

- `yadgar`: 94 → 94 objects, none added or removed, 1 changed: the `gateway`
  Deployment, `image` only. The digest equals `gateway:0.12.11`'s GHCR tag
  digest, `sha256:2c966881…`.
- Server-side dry run against `kind-yadgar` (ADR-0881), tracking annotation
  added, the 13 hook objects left out: the 0.25.12 render is an empty diff.
  The 0.25.14 render differs on `Deployment/gateway` only, `image` and
  `generation`.

**Live state before the merge, read 2026-10-18.** `yadgar` 0.25.12 Synced,
Healthy, last operation Succeeded. `gateway`, `project` and `project-db` are
2/2 ready. `Job/seeder` succeeded at 12:27:39Z and logged `inserted 0,
updated 0, archived 0, reactivated 0, unchanged 25`.

**What runs.** The `gateway` Deployment rolls. Argo re-syncs, and
`Replace=true,Force=true` deletes and re-creates `Job/seeder`, taking the
previous run's log with it. The re-run converges with nothing to change.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.25.14, and the gateway ready.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar get deploy gateway

# 2. The seeder re-ran and changed nothing. Expect SUCCEEDED 1 and
#    inserted 0, updated 0, archived 0, reactivated 0, unchanged 25.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,FAILED:.status.failed'
kubectl --context kind-yadgar -n yadgar logs job/seeder

# 3. Each gateway pod logged `the project registry is loaded` after its boot.
kubectl --context kind-yadgar -n yadgar logs deploy/gateway | grep -i registry | tail -3
```

### Rollback

If `yadgar`'s operation is Running or retrying, NEEDS-MAX `argocd app
terminate-op yadgar` first. Then a revert: no migration ran, so the gateway
returns to its 0.12.10 image cleanly, and the seeder re-runs with every row
`unchanged`.

## The yadgar pin moves to parent chart 0.25.27: the ADR-0945 credential-revoke route and six dependency-only module releases

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.25.14 to 0.25.27 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.25.14` to `v0.25.27`. `platform_version` stays 0.2.6, so
the operator Applications do not move.

The chart's `v0.25.14..v0.25.27` is fifteen commits. Only `chart/Chart.yaml`
dependency versions reach this render:

- chart#52 (v0.25.15): `bootstrap/kind-up.sh` and its tests. Not packaged.
- `ci: pin the examples at v0.25.15`, and again at v0.25.16: `example/*` only.
- chart#53 (v0.25.16): `bootstrap/tools.lock`, `kind-up.sh`, `README.md`.
  Not packaged.
- Eleven `ci: pin <module> <version> in the parent chart` commits
  (v0.25.17..v0.25.27), each `chart/Chart.yaml` plus the examples. The
  intermediate gateway 0.12.12, iam 0.11.9 and iam-db 0.10.7 are dependabot
  releases that the next pin supersedes.

| Module     | From    | To      | Carries                                                                                                             |
| ---------- | ------- | ------- | ------------------------------------------------------------------------------------------------------------------- |
| gateway    | 0.12.11 | 0.12.13 | gateway#120: `POST /admin/revoke-credentials` (ADR-0945); tokio 1.53.2, uuid 1.28.0                                 |
| iam        | 0.11.8  | 0.11.10 | iam#107: `RevokeAllCredentials` relays the actor and publishes CREDENTIAL_REVOKED; tokio, uuid, zeroize patch bumps |
| iam-db     | 0.10.6  | 0.10.8  | iam-db#94: `RevokeAllCredentials` tombstones every live credential of a user; serde_json, uuid patch bumps          |
| project    | 0.3.6   | 0.3.7   | `Cargo.lock` only: serde_json 1.0.152, tokio 1.53.2                                                                 |
| project-db | 0.7.2   | 0.7.3   | `Cargo.lock` only: serde_json 1.0.152, uuid 1.28.0                                                                  |
| task       | 0.7.5   | 0.7.6   | `Cargo.lock` only: tokio 1.53.2                                                                                     |
| task-db    | 0.9.4   | 0.9.5   | `Cargo.lock` only: uuid 1.28.0                                                                                      |
| seeder     | 0.1.0   | 0.1.1   | `Cargo.lock` only: serde_json 1.0.152, tokio 1.53.2                                                                 |

Unchanged: `config` 0.2.1, `platform` 0.2.6.

**No migration, no new env.** No module changed a migration: the
`MigrationSet` in each `-db`'s `src/schema.rs` is byte-identical across its
range (iam-db 15 migrations, project-db and task-db unchanged), and
`yadgar-store` did not move. iam-db's new verb runs the existing
`revoked_at IS NULL` tombstone `UPDATE`. No module changed a chart file, an
env read or its config parser.

Measured 2026-10-18 (helm 3.18.4 and 4.3.0 render the same objects; the text
differs only in 96 blank lines):

- `yadgar`: 94 → 94 objects, none added or removed, 8 changed, `image` only:
  the `gateway`, `iam`, `iam-db`, `project`, `project-db`, `task` and
  `task-db` Deployments, and `Job/seeder`. Each digest equals its module's
  GHCR tag digest.
- Server-side `kubectl diff` against `kind-yadgar` (ADR-0881), tracking
  annotation added, the 13 hook objects left out. At 0.25.14, all 81 objects:
  empty diff. At 0.25.27, the 80 objects other than `Job/seeder`: the seven
  Deployments differ, `image` and `generation` only. `Job/seeder` alone is
  refused, `spec.template: field is immutable`; its sync option
  `Replace=true,Force=true` is why Argo deletes and re-creates it.

**Live state before the merge, read 2026-10-18.** `yadgar` 0.25.14 Synced,
Healthy, last operation Succeeded at 14:20:08Z. All seven module Deployments
are 2/2 ready with 0 restarts. `Job/seeder` succeeded at 14:19:48Z and logged
`inserted 0, updated 0, archived 0, reactivated 0, unchanged 25`.

**What runs.** Seven Deployments roll (`maxUnavailable: 0`). While they roll,
the new route can answer `UNIMPLEMENTED` from an older `iam` or `iam-db`
pod; every existing route is unaffected. Argo re-syncs, and
`Replace=true,Force=true` deletes and re-creates `Job/seeder` on its 0.1.1
image, taking the previous run's log with it. The re-run converges with
nothing to change.

**What is new.** `POST /admin/revoke-credentials` on the edge (`PathPrefix
/`). It runs the same `Origin` check and admin throttle as the other three
`/admin` routes, and it needs an administrator's credential: the bootstrap
token is never admitted for it (`Verb::RevokeCredentials => false`).

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.25.27, and every module ready.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar get deploy

# 2. The seeder re-ran on 0.1.1 and changed nothing. Expect SUCCEEDED 1 and
#    inserted 0, updated 0, archived 0, reactivated 0, unchanged 25.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,FAILED:.status.failed,IMAGE:.spec.template.spec.containers[0].image'
kubectl --context kind-yadgar -n yadgar logs job/seeder | tail -1

# 3. No pod restarting after the roll.
kubectl --context kind-yadgar -n yadgar get pods
```

### Rollback

If `yadgar`'s operation is Running or retrying, NEEDS-MAX `argocd app
terminate-op yadgar` first. Then a revert: no migration ran, so all seven
Deployments return to their 0.25.14 images cleanly, `Job/seeder` is
re-created on 0.1.0, and it re-runs with every row `unchanged`. A credential
already revoked through the new route stays revoked; the revert does not
restore it.

## The seeder declares `yadgarhq/probe-archived`, step 1 of 2 of the leg (c) ARCHIVED probe row (ledger 1624)

**What the merge does.** It adds one project to `seeder.registry` in
`applications/yadgar.yaml`: `yadgarhq/probe-archived` (sourceRepo
`yadgarhq/argocd`). It is no repository. It is the row argocd's
`project_probe.py --leg-c` writes to, to count `PROJECT_ARCHIVED` for the
pre-flip gate's leg (c). Step 2, a later PR, removes the line, and the seeder
then archives the row (ADR-0934). The pin does not move.

Measured 2026-10-18 (helm 3.18.4 and 4.3.0 write the same K3 table):

- `yadgar`: 94 → 94 objects. One changed: `ConfigMap/seeder-registry`, whose
  `registry.json` gains the one project.
- Server-side `kubectl diff` against `kind-yadgar` (ADR-0881), tracking
  annotation added, the 13 hook objects left out, all 81 objects. At
  `origin/main`: empty diff. On this branch: `ConfigMap/seeder-registry` only.
- Settled-gate K moves (`59cd9f43…` → `f8f6dc28…`), so the merge dispatches a
  settled run.

**What runs.** Argo syncs the ConfigMap. `Replace=true,Force=true` deletes and
re-creates `Job/seeder`, which sends the declaration: `inserted 1`,
`unchanged 25`. Nothing archives. Within one registry poll (60 s) the
gateways load 26 paths. In `counting` mode no caller sees a difference.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The seeder inserted the row. Expect inserted 1, archived 0, unchanged 25.
kubectl --context kind-yadgar -n yadgar logs job/seeder | tail -1

# 3. Both gateways loaded it. Expect "paths":26 on each, after the sync.
for p in $(kubectl --context kind-yadgar -n yadgar get pods -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'registry is loaded' | tail -1
done
```

If step 2 still shows the previous run (`unchanged 25`, no insert), the Job
was not re-created. NEEDS-MAX: `argocd app sync yadgar`.

### Rollback

Revert. The next sync then omits the path, and the seeder ARCHIVES the row,
which is step 2's outcome anyway. An archived row is never deleted
(ADR-0934).

## The seeder archives `yadgarhq/probe-archived`, step 2 of 2 of the leg (c) ARCHIVED probe row (ledger 1624)

**Merge only after step 1 (argocd#112) has synced** and `Job/seeder` logged
`inserted 1`. This merge removes the declaration, so the seeder ARCHIVES the
row (ADR-0934): `archived 1`, `unchanged 25`. 1 of 26 active org rows is under
ADR-0939's half-way guard. The rendered registry then equals the one before
step 1 byte for byte (K3 table identical to `e7403b0`'s), but the store now
holds one archived row the declaration does not name, by design.

**ADR-0881 dry run.** The meaningful baseline is the cluster at step 1's
state, so the server-side diff is taken after step 1 syncs: expected exactly
`ConfigMap/seeder-registry`, losing the one project.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The seeder archived the row. Expect archived 1, unchanged 25.
kubectl --context kind-yadgar -n yadgar logs job/seeder | tail -1

# 3. The gateways still load 26 paths: an archived row stays in the loaded set
#    with its status (ListProjects is not filtered by status).
for p in $(kubectl --context kind-yadgar -n yadgar get pods -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'registry is loaded' | tail -1
done
```

Then dispatch argocd-verify `project-probe.yaml` with `leg_c: true` (needs
`PROJECT_PROBE_ENABLED=true`). Expect `PROJECT_ARCHIVED` among the risen
reasons and the ARCHIVED arm answering "tool refused the missing title;
nothing written".

### Rollback

Revert: the next sync declares the path again and the seeder REACTIVATES the
row (`reactivated 1`). The leg (c) ARCHIVED arm then cannot pass.

## The gateway's project validation flips from `counting` to `enforcing` (ADR-0967, superseding ADR-0841's hold)

**Preconditions, and where each was met.** The observation window
2026-10-19T18:17:23Z..2026-10-20T12:11:31Z (17.90 h, shortened by Max) closed
clean, and the pre-flip gate (argocd-verify `preflip.yaml`, legs (a), (b) and
(c)) PASSED in argocd-verify run 39420337082: refusal increase 0, resolution
increase 44. Leg (c) ran in run 39300427293. The pin to parent chart 0.27.8
(argocd#128, gateway 0.12.18) merged at `fd98165`, and this branch is rebased
on it with `scripts/gates/yadgar_render.sha256` regenerated at 0.27.8. Flip
ADR: ADR-0967. argocd-verify's `PROJECT_PROBE_ENABLED` stays `false`, and stays
`false` after this flip too (see the caveat below).

**What the merge does.** It adds one value to `applications/yadgar.yaml`:
`valuesObject.gateway.projectValidation.mode: enforcing`. The gateway chart
ships `counting`, which renders `YADGAR_PROJECT_VALIDATION_MODE=counting`; this
renders `enforcing`. `registryPollSeconds` keeps the chart's 60. The pin does
not move.

Measured 2026-10-20 at 0.27.8 (`fd98165`) with helm 3.18.4:

- `yadgar`: 94 → 94 objects. One changed: `Deployment/gateway`, and in it one
  field: the env `YADGAR_PROJECT_VALIDATION_MODE`, `counting` → `enforcing`.
- Live `Deployment/gateway` on kind-yadgar (read-only `get`) runs the image
  the render at `origin/main` names and `YADGAR_PROJECT_VALIDATION_MODE=counting`.
- Settled-gate K moves (`spec.source` changed), so the merge dispatches a
  settled run.

**What runs.** Argo syncs `Deployment/gateway`; the env change rolls its pods.
Each new pod refuses what the old ones only counted: 400 with the reason token
for the caller classes, 403 for `PROJECT_NOT_MEMBER`, 503 with
`PROJECT_REGISTRY_UNAVAILABLE` until its registry first loads (ADR-0674). A
write to an archived project is refused (ADR-0944). The resolved-path stamping
becomes active: a claim that resolves to a different canonical path gets
`_meta["io.yadgarhq/projectResolution"]` and a content note (ADR-0961). A pod
started with `trustUnauthenticatedHeaders` refuses to boot under `enforcing`;
this organisation leaves it at the chart default, `false`.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy and the gateway rolled.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar rollout status deploy/gateway --timeout=300s

# 2. Every gateway pod BOOTED enforcing. Expect one line per pod carrying
#    "mode":"Enforcing" (the boot line, not the Deployment spec: a pod that has
#    not rolled still runs Counting).
for p in $(kubectl --context kind-yadgar -n yadgar get pods -l app=gateway -o name); do
  echo "$p"
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'project validation is configured' | grep -o '"mode":"[A-Za-z]*"' | tail -1
done

# 3. No gateway pod restarting after the roll.
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway
```

Then the stage 5 proof (plans/project-validation.md): one probe per reason
class now REFUSED with its reason token, an exact-path call unaffected, and a
marker-file subpath call landing at its ancestor with `exact: false`.

### Rollback

If `yadgar`'s operation is Running or retrying, NEEDS-MAX `argocd app
terminate-op yadgar` first. Then revert this merge, never the mode line
alone: the revert removes the line (the chart default `counting` renders
again), restores `yadgar_render.sha256`, and DELETES both new test files,
`scripts/tests/test_project_validation_mode.py` and
`scripts/gates/test_project_validation_render.py`, which would stay red
against a line-only rollback. Nothing is migrated, so the revert is clean; a
write refused while enforcing stays refused (it never landed). After the
revert syncs (mode back on `counting`), NEEDS-MAX may set argocd-verify's
`PROJECT_PROBE_ENABLED` back to `true` and read it back.

### Caveat: `PROJECT_PROBE_ENABLED` STAYS `false` after this flip

In `scripts/project_probe.py`, the routine `run()` path and
`--trial unregistered-personal` treat any JSON-RPC error as FAIL. Under
`enforcing` the probe's deliberately unregistered claim is refused with a
JSON-RPC error, so the */30 cron would go red on every run. Re-enable the
variable only after the probe accepts an enforcing refusal carrying the
expected reason plus a rise of `yadgar_gateway_project_refusal_total{reason}`
(a separate fix).

## A0: the yadgar pin moves to parent chart 0.30.0: iam and iam-db admit only their one caller (ADR-0972, ledger 1629)

Step A0 of `plans/admin-and-client-gaps.md` (yadgarhq/docs, §1 and §7). It is
mandatory and reversible: no migration and no new env, so a pin revert rolls it
back. The riskiest change of the train goes alone, before A1's one-way
migration.

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.27.8 to 0.30.0 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.27.8` to `v0.30.0`. `platform_version` stays 0.2.6, so
the operator Applications do not move. It also splits
`scripts/gates/test_no_two_owners.py`'s `PIN_ALONE_OVERRIDES` into a before
and an after tuple (ledger 1732): from K1, iam and iam-db refuse
`clientAuth: "off"` while their TLS is on, so the after side renders them at
the values' `"required"`.

| Module     | From    | To         | Carries                                                                                                                                                     |
| ---------- | ------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| iam        | 0.11.10 | **0.13.0** | iam#109 (0.12.0): every `IamService` verb admits only `gateway-caller`. iam#108 (0.13.0): the chart refuses `clientAuth: "off"` with TLS on (K1, ADR-0975). |
| iam-db     | 0.10.8  | **0.11.0** | iam-db#97 (0.10.10): every `IamDbService` verb admits only `iam-caller`. iam-db#95 (0.11.0): K1. iam-db#96 (0.10.9): rustls-webpki, webpki-roots (RUSTSEC). |
| gateway    | 0.12.18 | 0.12.19    | gateway#126: rustls-webpki, webpki-roots past RUSTSEC-2026-0382/0381.                                                                                       |
| project    | 0.4.1   | 0.4.2      | project#41: rustls-webpki past RUSTSEC-2026-0382.                                                                                                           |
| project-db | 0.8.2   | 0.8.3      | project-db#70: rustls-webpki, webpki-roots (RUSTSEC).                                                                                                       |
| task       | 0.7.6   | 0.7.7      | task#81: rustls-webpki (RUSTSEC).                                                                                                                           |
| task-db    | 0.9.5   | 0.9.6      | task-db#93: rustls-webpki, webpki-roots (RUSTSEC).                                                                                                          |
| seeder     | 0.1.1   | 0.1.3      | seeder#4: rustls-webpki (RUSTSEC). seeder#3: docs.                                                                                                          |

iam and iam-db move `yadgar-lifecycle` to v0.2.24 (from v0.2.21 and v0.2.20).
lifecycle v0.2.20..v0.2.24 adds `caller_common_name` (ADR-0936), rustls
0.23.46, tokio 1.53.2 and "rotate keeps every leaf of a Presented kind". It
adds no env read.

**Measured 2026-10-20 (helm 3.18.4; ADR-0881 dry run).** `yadgar`: 94 → 94
objects, 8 changed, `image` only: the seven module Deployments and
`Job/seeder`. Each digest equals its module's GHCR tag digest. Server-side
`kubectl diff` against kind-yadgar, tracking annotation added, the 13 hook
objects left out: at 0.27.8, all 81 objects, empty diff. At 0.30.0, the seven
Deployments differ in `image` and `generation` only. `Job/seeder` alone is
refused, `spec.template: field is immutable`; its `Replace=true,Force=true`
is why Argo deletes and re-creates it. No env moves in the live render: the
values already run iam and iam-db at `required`.

**What runs.** Seven Deployments roll (`maxUnavailable: 0`). The seeder Job is
re-created on 0.1.3; the run before this merge logged `inserted 0, updated 0,
archived 0, reactivated 0, unchanged 25` (read 2026-10-20). From the roll, iam
refuses every verb from any leaf but `gateway-caller`, and iam-db refuses every
verb from any leaf but `iam-caller`.

### Before this merge: the two leaf-name hard gates (NEEDS-MAX, read-only)

A wrong name is an authentication outage, not an admin outage. A wrong
`gateway-caller` stops `ResolveCredential`: every agent request and every
login fails once the gateway's credential cache expires. A wrong
`iam-caller` does the same one hop down; iam stays up (its key-identity check
stays `NotYet` and logs an ERROR naming the caller gate) but answers nothing.
Both reads print the certificate subject only.

```bash
# 1. Expect exactly: subject=CN=gateway-caller (openssl may print `CN = gateway-caller`).
kubectl --context kind-yadgar -n yadgar get secret gateway-client-tls \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -subject

# 2. Expect exactly: subject=CN=iam-caller.
kubectl --context kind-yadgar -n yadgar get secret iam-client-tls \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -subject
```

Any other CN: STOP. Do not merge.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.30.0, and every module ready.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar get deploy

# 2. The gate refused nobody real. Expect no series, or only caller="none" /
#    other probe names you sent yourself. A gateway-caller or iam-caller
#    series means the gate refuses the real caller: roll back.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iam_caller_refused_total)'
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iamdb_caller_refused_total)'

# 3. Real traffic still passes: ResolveCredential OK grows on the NEW iam pods,
#    and GetKeyIdentity OK on the new iam-db pods (called by the new iam pods).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam%7Ciam-db%22%7D)'

# 4. The seeder re-ran on 0.1.3 and changed nothing (unchanged 25 as before).
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o 'custom-columns=SUCCEEDED:.status.succeeded,DONE:.status.completionTime'
kubectl --context kind-yadgar -n yadgar logs job/seeder --tail=20 | grep 'sync applied'
```

### After the roll: the wrong-name probe (NEEDS-MAX, operator-run)

`task-client-tls` (CN `task-caller`) is issued by the same internal CA, so it
passes the handshake and reaches the gate. **The ledger-1400 rule in the B-U9
section ("do NOT add `-cert` to grpcurl") does not apply here.** That rule is
about proving a wrong ANCHOR. This probe uses a leaf of the RIGHT anchor with
the wrong NAME, and Go sends the leaf because the server's CertificateRequest
names the CA that issued it.

Counters are per pod (ADR-0620), so pin one pod per server and read the counter
on that pod. Run from a clone of yadgarhq/proto (for `-import-path .`):

```bash
# Run ALL of this block in ONE shell. The tunnels are background jobs of that
# shell, and the end of the block stops them by PID. Every command here needs
# the live cluster (kubectl --context kind-yadgar).

# Pin one NEW iam pod and one NEW iam-db pod, and tunnel to each.
IAM_POD=$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name | head -1)
IAMDB_POD=$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam-db -o name | head -1)
echo "$IAM_POD $IAMDB_POD"
kubectl --context kind-yadgar -n yadgar port-forward "$IAM_POD" 15052:50052 &
PF_IAM=$!
kubectl --context kind-yadgar -n yadgar port-forward "$IAMDB_POD" 15051:50051 &
PF_IAMDB=$!
sleep 3

# Read the counters BEFORE (a missing series counts as 0).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iam_caller_refused_total)'
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iamdb_caller_refused_total)'

# The task leaf, into a private temp dir. Nothing is printed. `umask 077` is
# set inside subshells, so it does not stay on in your shell.
PROBE_DIR=$(umask 077; mktemp -d)
(
  umask 077
  kubectl --context kind-yadgar -n yadgar get secret task-client-tls -o jsonpath='{.data.tls\.crt}' | base64 -d > "$PROBE_DIR/task.crt"
  kubectl --context kind-yadgar -n yadgar get secret task-client-tls -o jsonpath='{.data.tls\.key}' | base64 -d > "$PROBE_DIR/task.key"
)

# Expect `Code: PermissionDenied` from both.
grpcurl -insecure -cert "$PROBE_DIR/task.crt" -key "$PROBE_DIR/task.key" -authority iam.yadgar.svc -import-path . \
  -proto yadgar/iam/v1/iam.proto -d '{}' 127.0.0.1:15052 yadgar.iam.v1.IamService/ResolveCredential
grpcurl -insecure -cert "$PROBE_DIR/task.crt" -key "$PROBE_DIR/task.key" -authority iam-db.yadgar.svc -import-path . \
  -proto yadgar/iamdb/v1/iamdb.proto -d '{}' 127.0.0.1:15051 yadgar.iamdb.v1.IamDbService/GetKeyIdentity

# Delete the key material.
rm -rf "$PROBE_DIR"

# Wait at least one scrape interval (about 60 s), then read AFTER (same two
# queries as BEFORE). Expect caller="task-caller" up by exactly 1 on $IAM_POD
# for yadgar_iam_caller_refused_total, and by exactly 1 on $IAMDB_POD for
# yadgar_iamdb_caller_refused_total.

# Close the tunnels, by PID, in the same shell that started them.
kill "$PF_IAM" "$PF_IAMDB"
```

Any other answer (OK, `Unauthenticated`, a TLS error, or no counter rise)
means the gate is not live: STOP and roll back. Run the same probe again after
A1.

The B-U8b and B-U9 no-certificate probes stay as they are for A0. They still
fail at the handshake, before any verb. Their positive control is now the
gateway `/auth/login` + `/auth/whoami` pair (ADR-0972 (1), ADR-0959), written
into both sections by train step AR. A direct call to iam or iam-db with a
module leaf is no longer a positive control: since A0 it answers
`PermissionDenied`, unless the leaf is `gateway-caller` (iam) or `iam-caller`
(iam-db).

### Rollback: a revert of the pin

A0 adds no migration and no env, so the 0.27.8 images run unchanged.

1. If `yadgar`'s operation is Running or retrying, first run (NEEDS-MAX)
   `argocd app terminate-op yadgar`. Argo CD v3.1.8 has no `retry.refresh`, so
   a retrying operation keeps applying the bad revision (ADR-0881).
2. Revert this PR's whole merge commit by PR. The pin, the K3 tuples and this
   section move together; a pin-only revert reddens K3.

`LISTEN_TLS_CLIENT_AUTH=off` is no longer a break-glass value for iam or
iam-db from 0.30.0: with no client-certificate name the gate refuses every
verb (ADR-0972 Q3), and the chart refuses to render it. The break-glass is the
pin revert above.

## A1: the yadgar pin moves to parent chart 0.33.2: credential lifetime, list and revoke one credential, the credential epoch and the enrolment void (ADR-0972, ONE-WAY)

Step A1 of `plans/admin-and-client-gaps.md` (yadgarhq/docs, §2, §3, §5 and
§7). It ships ledgers 1627, 1628, 1578 and 1630 on the server side. **A1 is
one-way.** iam-db 0.12.0 runs migrations 16, 17 and 18 at its first boot. From
then on, an older iam-db binary refuses to boot against the database
(`DatabaseAhead`). So the rollback is an image-only revert of iam and gateway,
never a revert of the pin (see "Rollback" below).

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.30.0 to 0.33.2 and `scripts/chart_pin.json`'s
`chart_tag` from `v0.30.0` to `v0.33.2`. `platform_version` stays 0.2.6, so the
operator Applications do not move. `valuesObject` does not change: iam's
`credential.lifetimeSeconds` takes the chart default, 7776000 (90 days).

| Module  | From    | To          | Carries                                                                                                                                                                                                                                                                                                                        |
| ------- | ------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| iam     | 0.13.0  | **0.15.0**  | iam#110 (`2c90739`, 0.13.1): `ListCredentials` relays to iam-db, `RevokeCredential` relays the actor. iam#111 (`34164fb`, 0.14.0): revoke ownership, epoch-checked mints, void-count relay. iam#112 (`84f6107`, 0.15.0): `CREDENTIAL_LIFETIME_SECONDS` required; Login and Redeem credentials expire. proto v1.19.0 → v1.21.0. |
| iam-db  | 0.11.0  | **0.12.0**  | iam-db#98 (`95ffa53`): migrations 16-18, the credential epoch, the enrolment void, revoke ownership, `ResolveCredential` returns `expires_at`. proto v1.19.0 → v1.21.0.                                                                                                                                                        |
| gateway | 0.12.19 | **0.12.21** | gateway#127 (`7e4c79c`, 0.12.20): `POST /admin/list-credentials`, `POST /admin/revoke-credential`, void-count echo. gateway#128 (`c74d24c`, 0.12.21): `/auth/login` and `/auth/enrol` echo `expires_at`; enrol answers 409 on a lost epoch race. proto v1.20.0 → v1.21.0.                                                      |

Unchanged: `config` 0.2.1, `platform` 0.2.6, `project` 0.4.2, `project-db`
0.8.3, `task` 0.7.7, `task-db` 0.9.6, `seeder` 0.1.3. No module moves a
`yadgar-*` crate in `Cargo.toml`. iam-db keeps `yadgar-store` v0.4.0.

**The migrations (iam-db `src/schema.rs` at v0.12.0).** Each is one `ALTER`
on one table. MariaDB auto-commits each `ALTER`, so a boot can stop only
between whole migrations.

- 16 `user_credential_epoch`: `ALTER TABLE iam_user ADD COLUMN credential_epoch BIGINT UNSIGNED NOT NULL DEFAULT 0`
- 17 `enrolment_voided_at`: `ALTER TABLE iam_enrolment ADD COLUMN voided_at TIMESTAMP NULL DEFAULT NULL`
- 18 `redemption_credential_epoch`: `ALTER TABLE iam_enrolment_redemption ADD COLUMN credential_epoch BIGINT UNSIGNED NOT NULL DEFAULT 0`

**Measured 2026-10-21 (helm 3.18.4 and 4.3.0; ADR-0881 dry run).** `yadgar`:
94 → 94 objects, 3 changed. Server-side `kubectl diff` against kind-yadgar,
tracking annotation added, the 13 hook objects left out: at 0.30.0, all 81
objects, empty diff. At 0.33.2, 78 objects empty, and:

- `Deployment/gateway`: `image` (`ee8016a9…` → `651a370a…`), `generation`.
- `Deployment/iam-db`: `image` (`cb3205e3…` → `194e62dc…`), `generation`.
- `Deployment/iam`: `image` (`63dad504…` → `996e418e…`), `generation`, and
  one env entry added: `CREDENTIAL_LIFETIME_SECONDS` = `"7776000"`.

`Job/seeder` does not move: seeder stays 0.1.3, so its diff is empty and Argo
does not re-create it.

**The boot audit.** iam 0.15.0 reads `CREDENTIAL_LIFETIME_SECONDS` with
`env_required` (`src/service/lifetime.rs`). An iam pod without it refuses to
boot. The render above sets it, and `scripts/pin_bump.py`'s E3 boot audit is
green for gateway, iam and iam-db.

### Before this merge (NEEDS-MAX, read-only)

```bash
# 1. yadgar Synced/Healthy at 0.30.0, no operation running.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The two leaf-name hard gates again (plan §7, C1). Expect exactly
#    subject=CN=gateway-caller and subject=CN=iam-caller. Any other CN: STOP.
kubectl --context kind-yadgar -n yadgar get secret gateway-client-tls \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -subject
kubectl --context kind-yadgar -n yadgar get secret iam-client-tls \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -subject

# 3. The schema before the roll. Expect "schema at migration 15" on each
#    iam-db pod (read 2026-10-21: 15).
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam-db -o name); do
  echo "$p"; kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'schema at migration' | tail -1
done
```

4. **Freeze revoke-all for the length of the roll.** Do not call
   `/admin/revoke-credentials` (or `yaadgaar admin revoke-credentials`) and do
   not issue a revoking re-enrolment until every iam-db pod runs 0.12.0. An old
   iam-db replica neither voids the person's enrolments nor bumps the epoch.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy at 0.33.2; every module ready; the old ReplicaSets
#    at 0; no pod restarting or in CrashLoopBackOff.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
kubectl --context kind-yadgar -n yadgar get deploy gateway iam iam-db
kubectl --context kind-yadgar -n yadgar get rs -l 'app in (gateway,iam,iam-db)'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (gateway,iam,iam-db)'

# 2. iam-db applied migration 18. Expect "schema at migration 18" on EACH new
#    iam-db pod. SQL is not allowed here; the boot log is the record.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam-db -o name); do
  echo "$p"; kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'schema at migration' | tail -1
done

# 3. iam booted with the lifetime. Expect lifetime_seconds 7776000 on EACH new
#    iam pod, and the env in the live Deployment.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  echo "$p"; kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'CREDENTIAL_LIFETIME_SECONDS' | tail -1
done
kubectl --context kind-yadgar -n yadgar get deploy iam \
  -o jsonpath='{range .spec.template.spec.containers[0].env[?(@.name=="CREDENTIAL_LIFETIME_SECONDS")]}{.name}={.value}{"\n"}{end}'

# 4. The gate still refuses nobody real (as in A0's after-check 2).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iam_caller_refused_total)'
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod%2Ccaller)(yadgar_iamdb_caller_refused_total)'
```

**5. A fresh login answers `expires_at` about 90 days out, and
`/admin/list-credentials` works for an administrator (NEEDS-MAX,
operator-run).** The route admits an attested administrator only. The
bootstrap token is refused before its secret is compared
(`Verb::accepts_bootstrap`), and there is no owner self-service. Log in as an
administrator account. The body is strict: a key other than `user_id` and
`page_token` answers 400.

```bash
# Needs the live kind-yadgar gateway edge only (no kubectl). The password is
# read without echo. The token stays in a shell variable, goes to each call in
# a curl config, and is unset at the end.
G='https://gateway.yadgar.internal:18443'
read -r -p 'administrator username: ' ADMIN
read -rs -p "$ADMIN password: " PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(U="$ADMIN" P="$PW" jq -nc '{username:env.U,password:env.P,label:"a1-check"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                                  # expect 200
printf '%s' "${raw%$'\n'*}" | jq -r '.expires_at'                 # expect now + 90 d
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
date -u -d '+90 days' +%FT%TZ                                     # compare
USER_ID="$(curl -sS --max-time 20 \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  "$G/auth/whoami" | jq -er .user_id)"
curl -sS --max-time 20 -w '%{stderr}list HTTP %{http_code}\n' -H 'content-type: application/json' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  --data-binary "$(jq -nc --arg u "$USER_ID" '{user_id:$u}')" \
  "$G/admin/list-credentials" | jq -c '.credentials[] | {id, label, created_at, expires_at}'
unset TOKEN
```

Expect login HTTP 200 and an `expires_at` within a minute of the `date`
line. Expect list HTTP 200, the new `a1-check` row with that `expires_at`, and
every row minted before the roll WITHOUT an `expires_at` key (no backfill,
ADR-0972 (3)). The list omits revoked rows. A 403 means the account is not an
administrator. An opaque 5xx ("the administrative service is unavailable")
can mean an iam 0.13.0 pod still serves, which answers `UNIMPLEMENTED`: wait
for the roll to finish and run it again. Revoke the `a1-check`
credential afterwards if you want, with `POST /admin/revoke-credential`
`{"user_id": ..., "credential_id": ...}`.

**6. The wrong-name probe again (NEEDS-MAX).** Run A0's
"After the roll: the wrong-name probe" block unchanged, against one NEW iam pod
and one NEW iam-db pod. Expect `PermissionDenied` from both, and
`caller="task-caller"` up by exactly 1 on each counter. Any other answer: the
gate is not live. STOP, and use the image-only rollback below for iam.

### During the roll: the overlap windows (ledger 1734)

All three Deployments roll at once (`maxSurge: 1`, `maxUnavailable: 0`, two
replicas each). For a few minutes old and new pods serve together, on one
database. The first new iam-db pod applies migrations 16-18 before it is
ready. The old iam-db pods keep serving: the new columns are additive, and
`check_not_ahead` runs only at boot.

- **list-credentials and revoke-credential can answer an error.** A new
  gateway that reaches an old iam 0.13.0 gets `UNIMPLEMENTED` on
  list-credentials, which the edge answers as an opaque refusal. An old iam reaching a
  new iam-db on `RevokeCredential` sends no `user_id`, and iam-db 0.12.0
  answers `INVALID_ARGUMENT` ("a revoke must name the credential's user").
  Retry after the roll.
- **Some mints are unchecked, as today.** An old iam sends no expected epoch,
  and an old iam-db ignores one. Either way the mint is unchecked, which is
  the behaviour before A1.
- **A spurious refused login, fail-closed.** An old iam-db answers
  `GetPasswordHash` with epoch 0. If a new iam-db already bumped that person's
  epoch, the mint is refused. On `/auth/login`, iam 0.15.0 answers
  `UNAUTHENTICATED` (`src/service/login.rs:143`, `refused()`), and the gateway
  answers 401 `{"error":"invalid username or password"}`. That is the same
  answer as a wrong password. The person logs in again after the roll.
- **A redemption that loses the epoch race.** The password IS set and the
  enrolment is spent, but no credential is minted. Through gateway 0.12.21,
  `/auth/enrol` answers 409 with the fixed "run `yaadgaar login`" sentence
  (ADR-0977). Through an old gateway 0.12.19, it answers 503
  `{"error":"enrolment is unavailable"}`, and a retried enrol gets 401. In
  both cases, run `yaadgaar login`.
- **No revoke-all during the roll** (pre-merge step 4). An old iam-db replica
  neither voids enrolments nor bumps the epoch.
- **An old iam-db pod that restarts after migration 16 CrashLoops on
  `DatabaseAhead`.** The same holds for a pod that KEDA scales onto the old
  ReplicaSet mid-roll (iam-db's ScaledObject is active). It is noise, not an
  outage: the new pods serve, and the old ReplicaSet goes to 0 when the roll
  completes. `yadgar` can show Degraded or Progressing until then.
- **Credentials minted before the roll have no expiry.** There is no
  backfill (ADR-0972 (3)). Only credentials minted by the new iam expire.

### Rollback: image-only, never a revert of the pin

**Never `git revert` the A1 merge, and never move `targetRevision` below
0.33.2.** That takes iam-db back to 0.11.0. Its first boot reads the database
at migration 18, `check_not_ahead` (`yadgar-store` v0.4.0
`src/migrate.rs:78`, called from `apply` at `:326`, which iam-db calls at boot
in `src/main.rs:403`) answers `DatabaseAhead`, and iam-db CrashLoops. That is
an authentication outage. A defect in iam-db 0.12.0 itself is a forward fix:
a new iam-db release and a new pin.

1. If `yadgar`'s operation is Running or retrying, first run (NEEDS-MAX)
   `argocd app terminate-op yadgar`. Argo CD v3.1.8 has no `retry.refresh`, so
   a retrying operation keeps applying the bad revision (ADR-0881).
2. Open a PR that keeps `targetRevision: 0.33.2` and pins the two images back
   by digest in `valuesObject`. iam-db stays on 0.12.0.

   ```yaml
   # applications/yadgar.yaml, spec.source.helm.valuesObject
   gateway:
     image:
       digest: sha256:ee8016a9613691801ec17350d83ed5924403112234e79990c0a7de9c1baaff56 # gateway 0.12.19
   iam:
     image:
       digest: sha256:63dad5041f5544557a12be96011a6ddf6f3faa65a9fd9d886912a359c6a4c815 # iam 0.13.0
   ```

   Merge each key into the existing `gateway:` and `iam:` blocks. Do not add a
   second block. Measured 2026-10-21: against the 0.33.2 render, these two
   values change exactly `Deployment/gateway` and `Deployment/iam`
   `containers[0].image`, nothing else. Regenerate `yadgar_render.sha256`
   (`python3 scripts/gates/test_yadgar_application.py --write`, helm 3.18.4).
   The PR changes values beside the pin, so the classifier and `pin-dryrun`
   call it NEEDS-HUMAN: run the ADR-0881 dry run by hand. The rendered
   `CREDENTIAL_LIFETIME_SECONDS` stays in the iam env; iam 0.13.0 does not read
   it.

The old iam works against iam-db 0.12.0. Every new proto field is additive. An
absent epoch leaves the mint unchecked, as today. The old iam ignores
`voided_enrolments` and `expires_at`. The void and the epoch bumps keep running
inside iam-db, which is the safe direction. Credentials minted with an expiry
keep it: iam-db enforces `expires_at` in its `ResolveCredential` SQL.

**While rolled back, new credentials do not expire.** iam 0.13.0 mints every
Login and Redeem credential with no expiry (`src/service/login.rs:122`,
`src/service/enrolment.rs:205`). Those credentials join the legacy
non-expiring set, and there is no backfill.

## A2: the yadgar pin moves to parent chart 0.33.4: gateway 0.12.23, the mode-specific project-validation boot line

Step A2 of `plans/admin-and-client-gaps.md` (yadgarhq/docs). A pure pin bump:
it moves `applications/yadgar.yaml`'s `targetRevision` from 0.33.2 to 0.33.4,
`scripts/chart_pin.json`'s `chart_tag` from `v0.33.2` to `v0.33.4`, and
regenerates `scripts/gates/yadgar_render.sha256`. `platform_version` stays
0.2.6. `valuesObject` does not change.

| Module  | From    | To          | Carries                                                                                                                                                                                                                                                                                           |
| ------- | ------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| gateway | 0.12.21 | **0.12.23** | gateway#129 (`e793f13`, 0.12.22): the project-validation boot line states the configured mode's behaviour (ledger 1747); a comment-only note on the revoke-credential receipt (1741). gateway#130 (`f6931e7`, 0.12.23): the exact enforcing line (ledger 1755); a deflaked retry log test (1752). |

No other dependency moves (`git diff v0.33.2 v0.33.4 -- chart/Chart.yaml` in
yadgarhq/chart: only `gateway`). No migration, no env change, no new object.
The gateway change is a log string only, so no behaviour changes.

**Measured 2026-10-21 (ADR-0881 dry run).** `pin_bump.py --target 0.33.4
--check`: ACCEPT, 1 image change. `kubectl --context kind-yadgar -n yadgar
diff -f`, per object, tracking annotation added, hook objects left out: at
0.33.2, all 81 objects, empty diff; at 0.33.4, 80 objects empty, and
`Deployment/gateway`: `image` (`651a370a…` → `93e591f4…`), `generation`.

### After the roll — read-only

```bash
# 1. Every gateway pod runs the 0.12.23 digest.
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID'

# 2. Every gateway pod logs the enforcing boot line. Expect, per pod, one line
#    with "mode":"Enforcing" whose message contains BOTH
#    "has not yet loaded (RegistryUnavailable)" and
#    "refuses writes to an archived project but still serves its reads".
#    Before A2 the pod printed the `counting` text under "mode":"Enforcing".
for p in $(kubectl --context kind-yadgar -n yadgar get pods -l app=gateway -o name); do
  echo "$p"
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep 'project validation is configured'
done

# 3. The settled gate ran green on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .created_at, .conclusion] | @tsv'
```

**Rollback.** Two-way: revert the A2 merge. No schema or state moves.

## The yadgar pin moves to parent chart 0.34.0: seeder 0.2.0 makes `seeder.registry` required (ADR-0857 contract step), and the operators move to platform 0.2.7

A pin bump with a platform move. It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.33.4 to 0.34.0, `scripts/chart_pin.json` to
`v0.34.0` and `platform_version` 0.2.7, the five operator Applications'
`targetRevision` from 0.2.6 to 0.2.7, and regenerates
`scripts/gates/yadgar_render.sha256`. `valuesObject` does not change.

| Module     | From    | To          | Carries                                                                                                                                                    |
| ---------- | ------- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| seeder     | 0.1.3   | **0.2.0**   | seeder#6 (`cb4fcb0`): `registry` is required with no default (ADR-0857 contract step). Chart, schema, tests and README only; no `src/` change since 0.1.3. |
| platform   | 0.2.6   | **0.2.7**   | platform#46: actions-hooks bump only. The five operator renders are byte-identical.                                                                        |
| config     | 0.2.1   | **0.2.2**   | actions-hooks bump only (`.pre-commit-config.yaml`).                                                                                                       |
| gateway    | 0.12.23 | **0.12.24** | actions-hooks bump only.                                                                                                                                   |
| iam        | 0.15.0  | **0.15.1**  | actions-hooks bump only.                                                                                                                                   |
| iam-db     | 0.12.0  | **0.12.1**  | actions-hooks bump only. No migration.                                                                                                                     |
| project    | 0.4.2   | **0.4.3**   | actions-hooks bump only.                                                                                                                                   |
| project-db | 0.8.3   | **0.8.4**   | actions-hooks bump only. No migration.                                                                                                                     |
| task       | 0.7.7   | **0.7.8**   | actions-hooks bump only.                                                                                                                                   |
| task-db    | 0.9.6   | **0.9.7**   | actions-hooks bump only. No migration.                                                                                                                     |

The seeder's rustls-webpki fix (seeder#4, `45c0ff8`) is NOT new here: it is
tag v0.1.3, the seeder that already runs. Every new image is a rebuild of
unchanged service source.

**The contract holds here.** This Application declares `seeder.registry`
(roots `yadgarhq` and `estate`, 23 projects, `allowMassArchive: false`), so
0.34.0 renders. The red case, measured: the same values without
`seeder.registry` refuse at 0.34.0 with `seeder: - (root): registry is
required`; at 0.33.4 they render with no seeder Job.

**Measured 2026-10-21 (ADR-0881 dry run).** helm v3.18.4 (sha256 verified),
the live Application's `valuesObject` (equal to this file's), kind-yadgar's
`api-versions` and `--kube-version v1.36.1`, 13 hook objects left out, Argo's
tracking-id added; `kubectl --context kind-yadgar -n yadgar diff -f` per
object:

- 0.33.4: 81 objects, all empty (zero-diff baseline).
- 0.34.0: 73 empty. Seven Deployments (gateway, iam, iam-db, project,
  project-db, task, task-db) differ in `image` and `generation` only.
  `Job/seeder` is refused by the dry run, `spec.template: field is
immutable`. That refusal is expected: the Job carries
  `argocd.argoproj.io/sync-options: Replace=true,Force=true`, so Argo deletes
  and re-creates it. A field-by-field compare of the live Job's
  `spec.template` against the 0.34.0 render differs in the `image` alone.
- `ConfigMap/seeder-registry` and every label are unchanged.

### After the roll — read-only

```bash
# 1. yadgar and the five operator Applications are Synced/Healthy at the new pins.
kubectl --context kind-yadgar -n argocd get applications \
  -o custom-columns=NAME:.metadata.name,REV:.status.sync.revision,SYNC:.status.sync.status,HEALTH:.status.health.status

# 2. Every module pod runs its new digest.
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,IMAGEID:.status.containerStatuses[0].imageID'

# 3. The re-created seeder Job completed on the 0.2.0 digest (sha256:ec2159d8…),
#    and its log's "sync applied" line reads "archived":0 and "unchanged":25,
#    as the 0.1.3 run did at 2026-10-21T09:25:38Z.
kubectl --context kind-yadgar -n yadgar get job seeder \
  -o jsonpath='{.metadata.creationTimestamp} {.status.succeeded} {.spec.template.spec.containers[0].image}{"\n"}'
kubectl --context kind-yadgar -n yadgar logs job/seeder

# 4. The settled gate ran green on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .created_at, .conclusion] | @tsv'
```

**Rollback.** Two-way: revert the merge. No schema or state moves, and the
operator renders are byte-identical at 0.2.6 and 0.2.7. If `yadgar`'s
operation is Running or retrying, first run (NEEDS-MAX)
`argocd app terminate-op yadgar`.

## The yadgar pin moves to parent chart 0.46.13: ADR-1006 limits, team-access schema, store release A, and the operators move to platform 0.2.9

A pin bump with a platform move and forward-only migrations. It moves
`applications/yadgar.yaml`'s `targetRevision` from 0.34.8 to 0.46.13,
`scripts/chart_pin.json` to `v0.46.13` and `platform_version` 0.2.9, the five
operator Applications' `targetRevision` from 0.2.7 to 0.2.9, and regenerates
`scripts/gates/yadgar_render.sha256`. `valuesObject` does not change.

| Module     | From    | To         | Carries                                                                                                                       |
| ---------- | ------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------- |
| platform   | 0.2.7   | **0.2.9**  | platform#49: `BackendTrafficPolicy/edge-upstream-idle` (Envoy upstream idle 8 s, below the 10 s header-read bound, ADR-1016). |
| gateway    | 0.12.27 | **0.13.2** | `LISTEN_HEADER_READ_TIMEOUT_SECS=10` (yaadgaar #218), org grants at `counting`, grpc-timeout per call (ADR-1019).             |
| iam        | 0.15.1  | **0.17.3** | ADR-1006 listener limits, `IAM_ADMIN_FROM_TEAM=false`, SyncTeams, iam-db request 14 s.                                        |
| iam-db     | 0.12.1  | **0.15.2** | **Migrations 19, 20, 21** (team tables); store v0.5.0; pool 3, acquire 12 s.                                                  |
| project    | 0.4.3   | **0.5.3**  | ADR-1006 listener limits, grant relay, project-db request 14 s.                                                               |
| project-db | 0.8.4   | **0.10.4** | **Migration 7** (`project_grant`); store v0.5.0; pool 3, acquire 12 s; RegisterProject gated to project's leaf.               |
| task       | 0.7.10  | **0.8.2**  | ADR-1006 listener limits, edit_task literal patch, task-db request 14 s.                                                      |
| task-db    | 0.9.9   | **0.11.3** | No migration; store v0.5.0; pool 3, acquire 12 s.                                                                             |
| seeder     | 0.2.0   | **0.2.2**  | SyncTeams only when teams are declared; none are, so no iam wiring renders.                                                   |

**Store release A (yaadgaar #368).** All three `-db` modules move from
`yadgar-store` v0.4.0 to v0.5.0. v0.5.0 takes the legacy server-wide
migration lock first and then the per-database lock, so old pods (legacy lock
only) and new pods still serialise during the roll. v0.5.0 also refuses at
boot a pool larger than the account's `@@max_user_connections`: 3 x 6 KEDA
replicas = 18, under the 20 that each `-db` user has (`User` CRs, read
2026-10-24).

**Measured 2026-10-24 (ADR-0881 dry run).** helm v3.18.4, the live
Application's `valuesObject` (equal to this file's), kind-yadgar's 36
`api-versions` and `--kube-version v1.36.1`, 13 hook objects left out (the
same 13, byte-identical, at both pins), Argo's tracking-id added;
`kubectl --context kind-yadgar -n yadgar diff -f` per object:

- 0.34.8: 81 objects, all empty (zero-diff baseline).
- 0.46.13: 82 objects, 73 empty. Seven Deployments differ in `image`, `env`
  and `generation` only. `BackendTrafficPolicy/edge-upstream-idle` is a
  create (its CRD is already served). `Job/seeder` is refused by the dry run,
  `spec.template: field is immutable`, as expected: `Replace=true,Force=true`
  re-creates it; its container differs from the live Job in `image` alone.
- Every new image digest equals its GHCR tag digest.
- The five operator renders are byte-identical at platform 0.2.7 and 0.2.9
  with their live values (cert-manager 50, envoy-gateway 19, keda 29,
  mariadb-operator 32, prometheus 7 objects).
- Live schema before the roll: iam-db at migration 18, project-db at 6,
  task-db at 7.

### After the roll — read-only

```bash
# 1. yadgar and the five operator Applications are Synced/Healthy at the new pins.
kubectl --context kind-yadgar -n argocd get applications \
  -o custom-columns=NAME:.metadata.name,REV:.status.sync.revision,SYNC:.status.sync.status,HEALTH:.status.health.status

# 2. Every module pod runs its new digest, with no restarts.
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,RESTARTS:.status.containerStatuses[0].restartCount,IMAGEID:.status.containerStatuses[0].imageID'

# 3. The migrations applied: iam-db logs "schema at migration 21", project-db 7, task-db 7.
kubectl --context kind-yadgar -n yadgar logs -l app=iam-db --tail=-1 | grep 'schema at migration'

# 4. The re-created seeder Job completed on sha256:9bbe18f3…, "archived":0.
kubectl --context kind-yadgar -n yadgar logs job/seeder | grep 'sync applied'

# 5. The settled gate ran green on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .created_at, .conclusion] | @tsv'
```

**Rollback. ONE-WAY once a `-db` has migrated.** iam-db migrations 19-21 and
project-db migration 7 are forward-only. A revert of this merge would run
iam-db 0.12.1 and project-db 0.8.4 against a newer schema, and their
`check_not_ahead` refuses to boot (crash-loop). Fix forward with a new pin.
Revert only if no `-db` pod on the new image has logged a migration. If
`yadgar`'s operation is Running or retrying, first run (NEEDS-MAX)
`argocd app terminate-op yadgar`.

## The yadgar pin moves to parent chart 0.47.0: gateway 0.14.0 (team access stage 3b) and store release B

A pin bump with no migration and no platform move. It moves
`applications/yadgar.yaml`'s `targetRevision` from 0.46.13 to 0.47.0,
`scripts/chart_pin.json` to `v0.47.0` (`platform_version` stays 0.2.9), and
regenerates `scripts/gates/yadgar_render.sha256`. `valuesObject` does not
change.

| Module     | From   | To         | Carries                                                                                                                                                                                                                                                                                                                             |
| ---------- | ------ | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| gateway    | 0.13.2 | **0.14.0** | gateway#139 (team access stage 3b): bootstrap `create-user` `user_id` arm with the echo check, `adminBootstrap.refusePreMintedUserId` (renders `YADGAR_ADMIN_REFUSE_PRE_MINTED_USER_ID="0"`), per-route `FAILED_PRECONDITION` bodies (yaadgaar #202), bootstrap `issue-enrolment` carries `revoke_existing_credentials` (ADR-1014). |
| iam-db     | 0.15.2 | **0.15.3** | iam-db#108: `yadgar-store` v0.6.0, release B. No migration.                                                                                                                                                                                                                                                                         |
| project-db | 0.10.4 | **0.10.5** | project-db#82: `yadgar-store` v0.6.0, release B. No migration.                                                                                                                                                                                                                                                                      |
| task-db    | 0.11.3 | **0.11.4** | task-db#105: `yadgar-store` v0.6.0, release B. No migration.                                                                                                                                                                                                                                                                        |

Every other module is unchanged: config 0.2.2, iam 0.17.3, project 0.5.3,
task 0.8.2, seeder 0.2.2, platform 0.2.9.

**Store release B (yaadgaar #368, ADR-1006).** v0.6.0 takes only the
per-database migration lock. Release A (v0.5.0, live on all three `-db` since
the 0.46.13 pin) takes the legacy lock and then the per-database lock, so old
(A) and new (B) pods still serialise on the per-database lock during the roll.
Each module's `vA..vB` range is the single store-bump commit (2 files, 3 lines).

**The gateway with iam's setting off (today).** `IAM_ADMIN_FROM_TEAM` stays
`false`, so iam refuses every bootstrap `create-user` with a `user_id`
`FAILED_PRECONDITION`, before any store call, and gateway 0.14.0 answers the
opaque 503. The bootstrap `issue-enrolment` with `revoke_existing_credentials`
is refused by iam-db `INVALID_ARGUMENT` before any write (opaque 503).

**Measured 2026-10-25 (ADR-0881 dry run, by hand).** helm v3.18.4 through the
gates' `parent_render` (the file's `valuesObject`, kind-yadgar's
`api-versions`), 13 hook objects left out, Argo's tracking-id added;
`kubectl --context kind-yadgar -n yadgar diff -f` per object:

- 0.46.13: 82 objects, all empty (zero-diff baseline).
- 0.47.0: 82 objects, 78 empty. Four Deployments differ: gateway in `image`
  and one added env entry (`YADGAR_ADMIN_REFUSE_PRE_MINTED_USER_ID: "0"`),
  iam-db, project-db and task-db in `image` alone; each also in
  `metadata.generation`. `Job/seeder` is unchanged.
- Every new image digest equals its GHCR tag digest (`skopeo inspect
--no-creds`): gateway `ad004426…` (0.14.0), iam-db `ff47b097…` (0.15.3),
  project-db `23fef58e…` (0.10.5), task-db `8db4f954…` (0.11.4).
- Live schema before the roll: iam-db at migration 21, project-db at 7,
  task-db at 7.

### After the roll — read-only

```bash
# 1. yadgar is Synced/Healthy at 0.47.0.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.sync.revision} {.status.sync.status} {.status.health.status}{"\n"}'

# 2. The four moved Deployments run their new digests, with no restarts.
kubectl --context kind-yadgar -n yadgar get pods \
  -o 'custom-columns=NAME:.metadata.name,RESTARTS:.status.containerStatuses[0].restartCount,IMAGEID:.status.containerStatuses[0].imageID'

# 3. The schema did not move: iam-db 21, project-db 7, task-db 7.
kubectl --context kind-yadgar -n yadgar logs -l app=iam-db --tail=-1 | grep 'schema at migration'

# 4. The settled gate ran green on this merge's epoch.
gh-personal api 'repos/yadgarhq/argocd-verify/actions/workflows/settled.yaml/runs?event=workflow_dispatch&per_page=5' \
  --jq '.workflow_runs[] | [.id, .event, .triggering_actor.login, .created_at, .conclusion] | @tsv'
```

**Rollback: a revert of this merge.** No migration ran, and the `-db` modules
go back to release A, which still takes the per-database lock. The gateway
goes back to 0.13.2, whose chart does not render the new env variable.

## The yadgar pin moves to parent chart 0.47.2: platform 0.2.10 (the edge's request-headers timeout)

A pin bump with no migration and no image change. It moves
`applications/yadgar.yaml`'s `targetRevision` from 0.47.0 to 0.47.2,
`scripts/chart_pin.json` to `v0.47.2` and `platform_version` 0.2.10, and the
five operator Applications (cert-manager, envoy-gateway, keda,
mariadb-operator, prometheus) from platform 0.2.9 to 0.2.10. It regenerates
`scripts/gates/yadgar_render.sha256`. `valuesObject` does not change.

| Module   | From  | To         | Carries                                                                                                                                                      |
| -------- | ----- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| platform | 0.2.9 | **0.2.10** | platform#50 (yaadgaar #218): `ClientTrafficPolicy/edge-request-headers` on the edge Gateway, `requestHeadersReceivedTimeout: 10s`, `Prune=false`.            |
| (parent) |       |            | chart#69: refuses an edge request-headers timeout above `gateway.server.limits.headerReadTimeoutSeconds`, and a gateway bound with no edge value. No object. |

Every other module is unchanged: config 0.2.2, gateway 0.14.0, iam 0.17.3,
iam-db 0.15.3, project 0.5.3, project-db 0.10.5, task 0.8.2, task-db 0.11.4,
seeder 0.2.2.

**Why.** Envoy forwards no request until its head is complete, so through the
edge the gateway's 10 s header-read bound never sees a client that stalls
mid-head. Measured on kind at 0.47.0, before this pin: a half-sent head
through `127.0.0.1:18443` (SNI `gateway.yadgar.internal`) was still open at
50 s, and a full `GET /auth/whoami` answered 401. The policy bounds the edge's
own wait at 10 s. It does not bound a connection that sends no byte at all;
Envoy's `timeout.http.idleTimeout` (default 1 h) still holds that one.

**Measured 2026-10-25 (ADR-0881 dry run, by hand).** helm v3.18.4 through the
gates' `parent_render` (the file's `valuesObject`, kind-yadgar's
`api-versions`), 13 hook objects left out (byte-identical at both pins), Argo's
tracking-id added; `kubectl --context kind-yadgar -n yadgar diff -f` per object:

- 0.47.0: 82 objects, all empty (zero-diff baseline).
- 0.47.2: 83 objects, 82 empty. The one diff is the create of
  `ClientTrafficPolicy/edge-request-headers`. Its CRD
  (`clienttrafficpolicies.gateway.envoyproxy.io` v1alpha1) is served, and the
  `post-merge-verifier` ClusterRole already grants `get`, `list` and `watch` on
  it. No ClientTrafficPolicy existed before.
- The five operator Applications render byte-identical at 0.2.9 and 0.2.10
  (helm v3.18.4, their live values, kind-yadgar's 36 api-versions,
  `--kube-version v1.36.1`): cert-manager 50, envoy-gateway 19, keda 29,
  mariadb-operator 32, prometheus 7 objects.

### After the roll — read-only

```bash
# 1. yadgar is Synced/Healthy at 0.47.2.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.sync.revision} {.status.sync.status} {.status.health.status}{"\n"}'

# 2. Envoy Gateway accepted the policy (an unaccepted policy does nothing).
kubectl --context kind-yadgar -n yadgar get clienttrafficpolicy edge-request-headers \
  -o jsonpath='{range .status.ancestors[*].conditions[*]}{.type}={.status} {.reason}{"\n"}{end}'

# 3. A half-sent head through the edge closes at about 10 s, and a full
#    GET /auth/whoami still answers 401 (a TLS client to 127.0.0.1:18443 with
#    SNI gateway.yadgar.internal).
```

**Rollback: a revert of this merge.** No migration ran. The policy carries
`Prune=false`, so a revert leaves it on the cluster; delete it by hand
(NEEDS-MAX): `kubectl --context kind-yadgar -n yadgar delete clienttrafficpolicy edge-request-headers`.
If `yadgar`'s operation is Running or retrying, first run (NEEDS-MAX)
`argocd app terminate-op yadgar`.

## The seeder declares `estate/probe-archived`, step 1 of 2 of moving the leg (c) ARCHIVED probe row under `estate/` (team access stage 9 step 3)

**What the merge does.** It adds one project to `seeder.registry` in
`applications/yadgar.yaml`: `estate/probe-archived` (sourceRepo
`yadgarhq/argocd`), under the root `estate`. It is no repository. ADR-0966
moves the probe's archived arm under `estate/`, where `estate-runners` (the
probe user's team) holds its grant, so the probe user needs no grant on
`yadgarhq`. Step 2, a later PR, removes the line, and the seeder then archives
the row (ADR-0934). Only after the row reads `ARCHIVED` does a third PR move
`ARCHIVED_CLAIM` in `project_probe.py`. `yadgarhq/probe-archived` stays
archived and undeclared. The pin does not move.

Measured 2026-10-25 (helm 3.18.4):

- `yadgar`: 96 → 96 objects in the K3 table. One changed:
  `ConfigMap/seeder-registry`, whose `registry.json` gains the one project.
- Server-side `kubectl diff` against `kind-yadgar` (ADR-0881), tracking
  annotation added, the 13 hook objects left out, all 83 objects. At
  `origin/main`: empty diff. On this branch: `ConfigMap/seeder-registry` only.

**What runs.** Argo syncs the ConfigMap. `Replace=true,Force=true` deletes and
re-creates `Job/seeder`, which sends `SyncTeams` (every team and member
`unchanged`) and then the declaration: `inserted 1`, `unchanged 25`, grants
`unchanged 3`. Nothing archives. Within one registry poll (60 s) the gateways
load the new path.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The seeder inserted the row. Expect inserted 1, archived 0, unchanged 25.
kubectl --context kind-yadgar -n yadgar logs job/seeder | tail -1
```

If step 2 still shows the previous run (no insert), the Job was not
re-created. NEEDS-MAX: `argocd app sync yadgar`.

### Rollback

Revert. The next sync then omits the path, and the seeder ARCHIVES the row,
which is step 2's outcome anyway. An archived row is never deleted
(ADR-0934).

## The seeder archives `estate/probe-archived`, step 2 of 2 of moving the leg (c) ARCHIVED probe row under `estate/` (team access stage 9 step 3)

**Merge only after step 1 (argocd#155) has synced** and `Job/seeder` logged
`inserted 1`. Read 2026-10-25 09:25 UTC: `inserted 1`, `unchanged 25`,
`grants_unchanged 3`. This merge removes the declaration, so the seeder
ARCHIVES the row (ADR-0934): `archived 1`, `unchanged 25`. 1 of 26 active org
rows is under ADR-0939's half-way guard. The row carries no grant of its own,
so no grant is deleted and the mass-revoke guard does not apply. The rendered
registry then equals the one before step 1 byte for byte (K3 table identical
to `84eca1c`'s). The store now holds one more archived row that the declaration
does not name, by design.

**ADR-0881 dry run.** The baseline is the cluster at step 1's state, so the
server-side diff is taken after step 1 synced: exactly
`ConfigMap/seeder-registry`, losing the one project.

### After this merge, read-only

```bash
# 1. yadgar Synced/Healthy.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'

# 2. The seeder archived the row. Expect archived 1, unchanged 25.
kubectl --context kind-yadgar -n yadgar logs job/seeder | tail -1
```

The next PR moves `ARCHIVED_CLAIM` in `scripts/project_probe.py` to
`estate/probe-archived`. It must land before `orgGrants` flips to `enforcing`.

### Rollback

Revert: the next sync declares the path again and the seeder REACTIVATES the
row (`reactivated 1`).

## The yadgar pin moves to parent chart 0.47.7: platform 0.2.11 (the edge's client idle timeout)

A pin bump with no migration and no image change. It moves
`applications/yadgar.yaml`'s `targetRevision` from 0.47.5 to 0.47.7,
`scripts/chart_pin.json` to `v0.47.7` and `platform_version` 0.2.11, and the
five operator Applications (cert-manager, envoy-gateway, keda,
mariadb-operator, prometheus) from platform 0.2.10 to 0.2.11. It regenerates
`scripts/gates/yadgar_render.sha256`. `valuesObject` does not change, and no
object is added or removed.

| Module   | From   | To         | Carries                                                                                                                             |
| -------- | ------ | ---------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| platform | 0.2.10 | **0.2.11** | platform#51 (ADR-1022): `idleTimeout: 30s` on the existing `ClientTrafficPolicy/edge-request-headers`.                              |
| (parent) |        |            | chart#72: refuses a gateway bound with no `platform.gatewayListener.idleTimeoutSeconds`, and an idle value below the headers value. |

**Why.** The request-headers bound starts at a request's first byte. A client
that completes TLS and then sends nothing is held by Envoy's idle timeout,
default 1 h. Measured on kind at 0.47.5, before this pin: such a connection
through `127.0.0.1:18443` (SNI `gateway.yadgar.internal`) was still open at
150 s. Max ruled 2026-10-25: "Set idleTimeout ~10–30 s".

**Measured 2026-10-25 (ADR-0881 dry run, by hand).** The gates'
`parent_render` (the file's `valuesObject`), the hook objects left out, Argo's
tracking-id added; `kubectl --context kind-yadgar -n yadgar diff -f` per object:

- 0.47.5 (`origin/main`): 83 objects, all empty (zero-diff baseline).
- 0.47.7: 83 objects, 82 empty. The one diff is `ClientTrafficPolicy/edge-request-headers`:
  `+ idleTimeout: 30s` (and `generation` 1 → 2).
- The five operator Applications render byte-identical at platform 0.2.10 and
  0.2.11 (their live values, kind-yadgar's api-versions, `--kube-version v1.36.1`).

### After the roll — read-only

```bash
# 1. yadgar is Synced/Healthy at 0.47.7.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status} {.status.health.status}{"\n"}'

# 2. Envoy Gateway accepted the policy, with the idle field.
kubectl --context kind-yadgar -n yadgar get clienttrafficpolicy edge-request-headers \
  -o jsonpath='{.spec.timeout.http} {range .status.ancestors[*].conditions[*]}{.type}={.status}{end}{"\n"}'

# 3. A TLS client to 127.0.0.1:18443 (SNI gateway.yadgar.internal) that sends
#    nothing is closed at about 30 s; two GET /auth/whoami 5 s apart on one
#    connection both answer 401.
```

**Rollback: a revert of this merge.** No migration ran. A revert re-renders the
policy without `idleTimeout`, and Envoy returns to its 1 h default. If
`yadgar`'s operation is Running or retrying, first run (NEEDS-MAX)
`argocd app terminate-op yadgar`.

## iam derives admin from the `administrators` team (team access stage 10, the admin switch)

`iam.adminFromTeam: true` in `applications/yadgar.yaml` renders
`IAM_ADMIN_FROM_TEAM=true` in `Deployment/iam` (ADR-0962, ADR-0963;
`plans/team-access.md` "Stage 10 — the admin switch" in `yadgarhq/docs`). iam
then answers `is_admin` from membership of the declared, live `administrators`
team, not from the `iam_user.is_admin` column. No pin moves; the chart stays
at 0.47.7. Argo auto-syncs `yadgar`, and the change rolls `iam` alone.

**Measured 2026-10-25 (ADR-0881 dry run, by hand).** The gates'
`parent_render` of `Deployment/iam`, Argo's tracking-id added,
`kubectl --context kind-yadgar -n yadgar diff -f`: one env value,
`IAM_ADMIN_FROM_TEAM` `"false"` → `"true"`, and `generation` 75 → 76. K3
moves `apps/Deployment//iam` alone.

**Who loses `/admin` at the switch.** The three `administrators` members keep
it. Two users whose column is true and who are not declared lose it:
`01a09149-db3e-7eb1-b2ad-5a27cfe28d84` (probe-fresh-0911) and
`01a15093-5e07-77ce-ad32-0c58907ff299` (probe-1569-revoke). Max accepted this
in writing on 2026-10-25, in the pull request that set the value.

### After the sync — gates on kind-yadgar

Each probe is refused after authorization and writes nothing. `$MAX_TOKEN`,
`$PROBE_TOKEN` (`estate-probe`, not in `administrators`) and
`$BOOTSTRAP_TOKEN` (the operator's) come from the operator's own store; never
paste one into a file. Expected bodies are gateway 0.14.0's
(`src/http/authority.rs`, `src/http/admin/create_user.rs`).

```bash
G=https://gateway.yadgar.internal:18443

# 0. iam rolled with the setting on.
kubectl --context kind-yadgar -n yadgar get deploy iam \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="IAM_ADMIN_FROM_TEAM")].value}{"\n"}'   # true

# 1. Max, set-user-admin: 503 and the retirement body (iam FAILED_PRECONDITION).
curl -sS -w '\n%{http_code}\n' -X POST "$G/admin/set-user-admin" \
  -H "Authorization: Bearer $MAX_TOKEN" -H 'Content-Type: application/json' \
  -d '{"user_id":"yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799","is_admin":true}'
# {"error":"set-user-admin is retired on this deployment: admin is membership of the declared administrators team (ADR-0962), so declare the user there"}
# 503

# 2. The same call as estate-probe: 403, not authorized.
#    {"error":"this endpoint requires an administrator"}

# 3. Bootstrap create-user, the user_id arm, a FRESH well-formed uuidv7, no is_admin:
curl -sS -w '\n%{http_code}\n' -X POST "$G/admin/create-user" \
  -H "X-Yadgar-Bootstrap-Token: $BOOTSTRAP_TOKEN" -H 'Content-Type: application/json' \
  -d '{"external_id":"stage10-gate3","display_name":"stage10-gate3","user_id":"<fresh uuidv7>"}'
# {"error":"the administrative service is unavailable"}
# 503
# iam-db warn "the bootstrap create-user was refused", step=administrator_exists,
# for the call's request id; yadgar_iamdb_bootstrap_create_refused_total{step="administrator_exists"} +1.
```

**Rollback: a revert of this merge.** The revert restores the chart's `false`,
which is the plan's rollback (`IAM_ADMIN_FROM_TEAM=false`), and deletes the two
tests that pin `true`. Admin then comes from the column again. On kind-yadgar
Max's column is still true, so his `/admin` returns at once; the two
undeclared users above get theirs back too, because their column is also
still true. Do not use this rollback on an F2 install (plan, stage 10).

## Auto-pin no longer holds a shared-crate move (ADR-1780): close hold #271 by hand

ADR-1780 (Max, 2026-12-20, "always auto, no holds") amends ADR-1015 (2).
`scripts/pin_bump.py` no longer counts a shared-crate move as a NEEDS-HUMAN
reason. This covers a `yadgar-*` crate version move in `Cargo.toml` and its
Cargo.lock lines, a `yadgar-store` move included (its migrate.rs owns the
ledger DDL), for a crate whose git source is under `https://github.com/yadgarhq/`.
The verdict and the pin PR body still list each move, marked as information
only. A swap to another repository, a registry lock line, an unpinnable or
overridden crate, a missing Cargo.lock, a new env read (E3), a non-admitted
migration (E4), a platform move reason and a non-image render change stay
NEEDS-HUMAN.

**Step for a person: close argocd#271, in this order.** The automation never
closes a hold. While #271 is open, `auto-pin` decides `none` and
`auto-pin-merge` merges nothing.

1. The hand pin to 0.51.261 merged first (#277). MEASURED 2026-12-20 with
   this change, read-only: 0.51.185 -> 0.51.261 is still NEEDS-HUMAN for one
   E1 reason, the gateway env `YADGAR_RATE_LIMITS` value (it gains
   `project.write=2:120`). This change keeps that reason, so only a hand pin
   could move past it.
2. Merge this change.
3. Close #271 with a comment that names this change.

The next auto-pin run then skips 0.51.191 (`hold_cleared`) and resumes from
the pin 0.51.261. A newer release with only crate moves opens its PR.

**Consequence.** A broken store migration now reaches the kind-yadgar
database with no human read. The store repo's own tests are the only guard.
A revert of such a pin may not be clean; the pin PR's rollback says so when
`yadgar-store` moved.

**Rollback: a revert of this merge.** The crate moves are NEEDS-HUMAN again,
and the next automatic pin that moves a shared crate holds.

## The projects refactor, window PRs A1 and A2 (yaadgaar #1071 PX8): `projectValidation.mode` gone, then parent chart 0.55.1 and platform 0.2.32

PX8 is two pull requests, because `pin-evidence` refuses a pin move beside any
other `applications/yadgar.yaml` change:

- **A1** deletes `projectValidation.mode` from the gateway values (keeping
  `orgGrants: enforcing`), changes the project probe to the gateway 0.17.0
  reason classes, and adds `cutover/task-db.sql` and `cutover/project-db.sql`.
  The pin stays at parent chart 0.51.271.
- **A2** moves the `yadgar` pin to parent chart 0.55.1 (gateway 0.17.0,
  project 0.6.0, project-db 0.11.0, task 0.8.49, task-db 0.12.0) and every
  operator Application to platform 0.2.32, with its
  `scripts/pin_needs_human_ack.json` entry.

**HELD: both merge only after Max reports runbook steps 5-8 done (sync off,
gateway paused at zero, `cutover/task-db.sql` run). A1 then A2, back to
back.** Merged alone outside the window, A1 crashloops gateway 0.16.43: the
0.16.x chart defaults `mode` to `counting`, and gateway 0.16.43 refuses to boot
with `orgGrants: enforcing` beside `mode: counting`
(`refuse_unverifiable_enforcement`, `src/boot/config.rs`). A2 merged before
step 8 breaks task-db migration 9, which refuses old name rows. The runbook is
yadgarhq/docs `plans/projects-refactor-2026-12-22.md`, "The cut-over runbook
(R7)". Auto-pin is off (`AUTO_PIN_ENABLED=false`, `AUTO_PIN_MERGE=false`,
runbook step 1), so nothing else moves a pin.

### The window order (runbook steps 5-10)

5. Stop writes and reads. Turn off automated sync on `root` FIRST, then on
   `yadgar`. Pause the gateway's KEDA `ScaledObject` at zero
   (`autoscaling.keda.sh/paused-replicas: "0"`). Confirm no gateway pod runs.
6. Back up project-db, task-db and iam-db with a logical dump each. Keep the
   dumps until runbook step 17.
7. Export `map.tsv` from project-db (the two `SELECT`s in the runbook).
8. Run `cutover/task-db.sql` against task-db in one transaction, after you
   replace its `pmap` placeholder with the INSERT generated from `map.tsv`.
   Both verify counts in the file's header must be 0 before `COMMIT`.
9. Merge A1, then A2. Then sync `root` by hand, once. `root` renders
   `applications/*.yaml` from main, so a hand sync of `yadgar` alone deploys
   the old spec.

   ```sh
   argocd app sync root
   ```

   This applies the `yadgar` Application at 0.55.1 and the five platform
   Applications at 0.2.32. It also turns `yadgar`'s automated sync back on,
   which is expected now that step 8 is done. Check, read only:

   ```sh
   argocd app get yadgar -o json | jq -r .spec.source.targetRevision   # must print 0.55.1
   ```

   Wait until `yadgar` is Synced and Healthy. project-db then runs migration 8
   and task-db runs migration 9. The seeder changes nothing (the `m-agahi` and
   `maxagahi` declarations are still present). Confirm that the KEDA pause
   annotation `autoscaling.keda.sh/paused-replicas: "0"` is still on the
   gateway's `ScaledObject`.

10. Run the pre-flight query in the header of `cutover/project-db.sql` (expect
    0 rows), then run the file against project-db in one transaction. Check
    the two anchor ids in task-db first. `ROLLBACK` if any statement fails,
    if the final alias `INSERT` does not add exactly one row, or if
    `SELECT COUNT(*) FROM project WHERE path LIKE 'local/%/%/%';` is not 0.

Then PX9 (window PR B) is runbook step 11.

### The step-4 collision check, corrected for Max's own rows

The runbook's step-4 collision check exempts every hit under `m-agahi` and
`maxagahi`, because those org rows become owned. That exemption is wrong for
Max's own rows. project-db migration 8 adds `UNIQUE uq_project_owner_path
(owner_key, path)`. Step 10's R3 `UPDATE` makes the `m-agahi/%`, `maxagahi/%`
and `quinyx/aws-work` org rows Max's, so when the OQ12 strip turns Max's
`local/<seg>/m-agahi/<x>` into `m-agahi/<x>`, the owner_key and the path are
both equal: a duplicate key, and the whole strip statement fails.

Use this query at step 4 instead. It keeps the exemption for the two anchors
(they are deleted before the strip) and for exact `m-agahi/%` / `maxagahi/%`
hits on rows NOT owned by Max (`yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799`),
whose owner_key differs. Expect 0 rows; every row listed is resolved with Max
before the window. The scratch row is left out, because step 10 deletes it
first.

```sql
SELECT l.path AS local_path, l.owner_user_id, o.path AS org_path
  FROM project l
  JOIN project o
    ON o.owner_user_id IS NULL
   AND (o.path = SUBSTRING(l.path, LENGTH(SUBSTRING_INDEX(l.path, '/', 2)) + 2)
        OR o.path = SUBSTRING_INDEX(SUBSTRING(l.path, LENGTH(SUBSTRING_INDEX(l.path, '/', 2)) + 2), '/', 1))
 WHERE l.path LIKE 'local/%/%/%'
   AND l.path <> 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch'
   AND NOT (
         o.path IN ('m-agahi', 'maxagahi')
      OR ((o.path LIKE 'm-agahi/%' OR o.path LIKE 'maxagahi/%')
          AND l.owner_user_id <> 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799')
   );
```

### The live NATS check (read only), after the first `/project/create`

At runbook step 14, after a `yaadgaar project create` in a fresh folder, read
on EVERY gateway replica:

- `yadgar_gateway_registry_broadcast_consuming == 1`
- `yadgar_gateway_registry_broadcast_publish_failures_total == 0`

A replica at `consuming 0` is not subscribed to
`yadgar.project.registry.changed`: check that platform 0.2.32's broker ACL
synced. A publish failure means the creating replica could not broadcast, so
the other replicas see the new project only at their next poll
(`registryPollSeconds`, 60 s).

### What removing `projectValidation.mode` also removes (OQ2)

Gateway 0.17.0 has no mode: name resolution is always enforced, and the chart
fails the render when a values file sets `mode`. With the mode goes the boot
refusal of trusted headers (`trustUnauthenticatedHeaders`) together with an
enforcing mode (gateway `src/boot/config.rs`, OQ2): a trusted-header gateway
now boots, and its names are always enforced. This repository sets no trusted
headers. `orgGrants: enforcing` stays, because the chart default is
`counting`. The one remaining boot refusal is `orgGrants: enforcing` together
with trusted headers.

### Gates and probe

- `scripts/tests/test_project_validation_mode.py` pins no `mode` key and
  `orgGrants: enforcing` (A1). `scripts/gates/test_project_validation_render.py`
  pins `ORG_GRANTS=enforcing` on the render (A1), and, with the 0.17.0 pin (A2),
  no `YADGAR_PROJECT_VALIDATION_MODE` env and a `mode` put back failing the
  render. The first file is hook-run: Max confirmed this hook-surface change on 2026-12-22
  (option a), together with `scripts/tests/test_project_probe.py`.
- `scripts/project_probe.py`: the routine probe sends
  `local/probe-never-registered` and expects `PROJECT_UNREGISTERED_PERSONAL`
  (400). Leg (c) probes PERSONAL, `PROJECT_UNREGISTERED_ORG`,
  `PROJECT_INVALID`, `PROJECT_ARCHIVED` and the org no-grant
  `PROJECT_NOT_MEMBER`. It sends no `local/<seg>/` claim, calls no
  `/auth/whoami`, and expects no `PROJECT_UNRESOLVABLE`. Every name arm is
  refused; only the no-grant arm under `orgGrants: counting` is served.
  `--trial unregistered-personal` keeps its name (argocd-verify offers it) and
  is now the red trial of the PERSONAL assertion: it sends the ORG claim.
- After the window, runbook step 14 runs the routine probe on argocd-verify;
  it must pass.

**Rollback** (before runbook step 13): the runbook's rollback. Keep automated
sync off, restore the three dumps from step 6, revert the A2, A1 and PX9 merges,
sync, remove the KEDA pause. A revert alone does not work: the older store
binaries refuse to boot against migrations 8 and 9.

## pin-evidence admits an acknowledged co-deploy (yaadgaar #840 step 4, ADR-1861)

This amends the PX8 note above: a human pin PR may change
`spec.source.helm.valuesObject` beside the pin move. Automatic heads and
unacknowledged human heads stay pin-only. The PR's own new entry in
`scripts/pin_needs_human_ack.json` for the exact target carries
`"co_deploy": {"values_sha256": "<64 hex>", "why": "<text>"}`. Take the
digest from the pin-evidence failure. A later values edit voids it.
Nothing outside `valuesObject` may change. E1 renders the base pin with the
base values and the target with the head values. Every difference needs its
reason in the same entry. The full rule is step 1 of the
`scripts/pin_evidence.py` docstring. E2 stays advisory: run the ADR-0881
hand dry run. Rollback: revert; step 1 is pin-only again.
