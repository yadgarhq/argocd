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

## The yadgar pin moves to parent chart 0.13.13

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.3.38 to 0.13.13, `scripts/chart_pin.json` to
`v0.13.13` / `0.1.36`, and the five platform-sourced operator Applications
(`cert-manager`, `keda`, `mariadb-operator`, `envoy-gateway`, `prometheus`)
from `platform` 0.1.26 to 0.1.36. `valuesObject` does not change: 0.13.13
renders today's values with no refusal and needs no new key.

Merging is the deploy. `root` applies the six Applications from `main`, and
`yadgar` syncs on its own (`selfHeal`, no `prune`). Measured 2026-10-08 with
helm 3.18.4, and with a server-side dry run against `kind-yadgar`:

- 88 → 90 objects. 0 removed. 2 added: `Certificate/nats-tls` and
  `Certificate/valkey-tls` (platform#36). Nothing mounts them at this pin.
- 13 changed: the image of all seven module Deployments; four new pool env
  lines on `iam-db`, `project-db` and `task-db` (store v0.4.0); the
  `Prune=false` annotation on `Certificate/gateway-tls`, `EnvoyProxy/edge`,
  `Gateway/edge` and `GatewayClass/eg` (platform#31, ADR-0851); the scripts of
  the `preflight` and `envoy-gateway-probe` hook Jobs (platform#32, ledger
  1263).
- The five operator Applications render byte-identically at 0.1.26 and
  0.1.36, CRDs included. Only their `targetRevision` changes.
- The dry run admits every object. No immutable field moves.

**What runs.** PreSync: `preflight`, then `bootstrap-secrets` and
`admin-bootstrap-token`. Sync: the seven Deployments roll, each
`maxSurge: 1 / maxUnavailable: 0`. `valkey` and `nats` do not roll.
cert-manager issues two new Secrets, `nats-tls` and `valkey-tls`. PostSync:
`envoy-gateway-probe`. No `-db` image runs a new migration. The `-db` pool
acquire timeout moves from 30 s to 25 s.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. Every Application Synced/Healthy; yadgar at 0.3.38. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get applications \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status

# 2. The uids PB-1's acceptance checks after the merge. Expected, read 2026-10-08:
#    Certificate/gateway-tls ef87adbb-6fd1-4a0e-b9fd-8a986ca5edeb
#    EnvoyProxy/edge         6c45210d-e8a1-470e-9222-e9fb6239bbef
#    Gateway/edge            2235fee3-2a90-41c8-bb54-b0e964b790d6
#    GatewayClass/eg         9fb46cca-1d64-4b7d-b88a-7924f5da278c
kubectl --context kind-yadgar -n yadgar get certificate/gateway-tls envoyproxy/edge gateway/edge \
  -o custom-columns=KIND:.kind,NAME:.metadata.name,UID:.metadata.uid
kubectl --context kind-yadgar get gatewayclass eg -o custom-columns=NAME:.metadata.name,UID:.metadata.uid

# 3. The verifier snapshot. Its diff after the merge is RED BY DESIGN: seven
#    Deployments change generation and roll. Read every named change.
python3 scripts/verify_handover.py snapshot --context kind-yadgar --out before.json
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.13.13, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. The five operators Synced/Healthy at 0.1.36.
kubectl --context kind-yadgar -n argocd get applications \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status

# 3. The hooks of this revision completed.
kubectl --context kind-yadgar -n yadgar get jobs

# 4. Seven Deployments rolled and are Ready; valkey did not roll.
kubectl --context kind-yadgar -n yadgar get deploy,pods

# 5. The two new Certificates are Ready.
kubectl --context kind-yadgar -n yadgar get certificate nats-tls valkey-tls

# 6. The four edge objects: SAME uid as "Before" step 2, now with Prune=false.
kubectl --context kind-yadgar -n yadgar get certificate/gateway-tls envoyproxy/edge gateway/edge \
  -o custom-columns=KIND:.kind,NAME:.metadata.name,UID:.metadata.uid,OPT:.metadata.annotations.argocd\.argoproj\.io/sync-options
kubectl --context kind-yadgar get gatewayclass eg \
  -o custom-columns=NAME:.metadata.name,UID:.metadata.uid,OPT:.metadata.annotations.argocd\.argoproj\.io/sync-options

# 7. The verifier diff. Expect the seven rolls, and no vanished uid.
python3 scripts/verify_handover.py wait --context kind-yadgar --app root --revision <merge sha>
python3 scripts/verify_handover.py wait --context kind-yadgar --settled --since <time root reached the sha>
python3 scripts/verify_handover.py snapshot --context kind-yadgar --out after.json
python3 scripts/verify_handover.py diff before.json after.json
```

If a `-db` pod does not become Ready, its rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read its log before you
revert.

**Rollback — a revert, then two deletes by hand.** If `yadgar`'s operation is
still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running: v3.1.8's Application
CRD has no `syncPolicy.retry.refresh`. Measured 2026-10-08: the live CRD's
`syncPolicy.retry` properties are `["backoff","limit"]`, and `argocd-server`
runs `quay.io/argoproj/argocd:v3.1.8`.

Then revert the merge. `yadgar` syncs 0.3.38: the images and the `-db` env go back, and the client-side apply
removes the edge `Prune=false` annotations. The hooks re-run with the 0.1.26
scripts. No migration ran, so the downgrade is schema-safe. `yadgar` has no
`automated.prune`, so the two Certificates stay, and `yadgar` reads OutOfSync
with them as `requiresPruning`. cert-manager here sets no owner reference, so
their Secrets stay too. Nothing mounts any of the four. NEEDS-MAX:

```bash
kubectl --context kind-yadgar -n yadgar delete certificate nats-tls valkey-tls
kubectl --context kind-yadgar -n yadgar delete secret nats-tls valkey-tls
```

## The four callers present their client leaves (ledger 770)

**What the merge does.** It adds four values to `applications/yadgar.yaml`:
`gateway.clientCertificate.secret: gateway-client-tls`, and
`clientCertSecret` under `iam.iamDb.tls`, `task.taskDb.tls` and
`project.projectDb.tls` (`iam-client-tls`, `task-client-tls`,
`project-client-tls`). `platform` already issues these four Secrets. Until
this merge, no pod mounts them. The pin stays at 0.13.13.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-08 at parent 0.13.13 with helm 3.18.4 and 4.3.0 (same object
diff), and with a server-side dry run against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 4 changed: `Deployment/gateway`, `iam`, `task` and `project`. Each gains one
  Secret volume (`optional: true`, items `tls.crt` and `tls.key`), one
  read-only mount, and its `*_TLS_CLIENT_CERT_FILE` / `*_TLS_CLIENT_KEY_FILE`
  env. `gateway` gets the pair for each of its three dials (`IAM_`, `TASK_`,
  `PROJECT_`), all naming one file pair.
- The server dry run names the same four Deployments. Every changed line is
  an addition. It admits all 77 tracked objects and all 13 hooks.

**What runs.** The four Deployments roll, each `maxSurge: 1 /
maxUnavailable: 0`. No other object changes. No server asks for a client
certificate at this pin (no `*_TLS_CLIENT_AUTH` renders), so every handshake
completes as before.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.13.13. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. The four Certificates are Ready. Read 2026-10-08: all True.
kubectl --context kind-yadgar -n yadgar get certificate \
  gateway-client-tls iam-client-tls task-client-tls project-client-tls

# 3. Baseline of the gauge, through the API server's service proxy
#    (prometheus-server port 80). Read 2026-10-08: empty, no kind="client" series.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22client%22%7D)'
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. The four Deployments rolled (new pod start times) and are Ready.
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (gateway,iam,task,project)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. Each mounts its leaf.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task project \
  -o custom-columns=NAME:.metadata.name,SECRETS:.spec.template.spec.volumes[*].secret.secretName

# 4. The gauge: expect 2 (one per pod) for each of gateway, iam, task and project.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22client%22%7D)'

# 5. No watched file is unreadable: expect 0 for all 7 services.
#    Read 2026-10-08 before the merge: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The gateway's project registry loaded: expect 1 per gateway pod.
#    Read 2026-10-08 before the merge: 1 on both pods.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_project_registry_loaded'

# 7. Judge by Deployment readiness: READY == REPLICAS and UPDATED == REPLICAS on all four.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task project \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas
```

The operation phase reads Succeeded even if a pod crashloops. Judge by
Deployment readiness (`readyReplicas == replicas`, `updatedReplicas ==
replicas`), step 7 above.

The gauge proves each process loaded its leaf and watches it. It does not
prove the dial presents the leaf; a server that runs `clientAuth` proves that.

If a pod does not become Ready, its rollout stops behind `maxUnavailable: 0`
and the old pods keep serving. Read its log before you revert.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running: v3.1.8's Application
CRD has no `syncPolicy.retry.refresh` (see "The yadgar pin moves to parent
chart 0.13.13", Rollback).

Then revert the merge. The added volume, mount and env lines are in each
Deployment's last-applied configuration, so the client-side apply removes
them, and the four Deployments roll back. This merge creates no object, so
nothing is left to prune. The four Secrets stay, as they were before the
merge.

## The yadgar pin moves to parent chart 0.19.1, and the six servers stage their client CA (PB-2, ledger 925)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.13.13 to 0.19.1 and `scripts/chart_pin.json`'s
`chart_tag` to `v0.19.1`. `platform_version` stays 0.1.36, so no operator
Application moves. It also adds three values to `tls` on each of the six gRPC
servers (`iam`, `iam-db`, `task`, `task-db`, `project`, `project-db`):

- `clientAuth: "off"`. Parent 0.19.1's server charts require the key, with no
  default (ADR-0854). The binaries refuse to boot without
  `LISTEN_TLS_CLIENT_AUTH`.
- `clientCaSecret: <server>-tls` and `clientCaSecretKey: ca.crt` (ADR-0883).
  This stages the client CA now, so the later flip to `optional` (B-U8) is a
  one-key change.

Parent 0.19.1 moves six module pins and nothing else: iam 0.9.2 → 0.10.0,
iam-db 0.9.0 → 0.10.0, task 0.6.1 → 0.7.0, task-db 0.8.1 → 0.9.0, project
0.2.1 → 0.3.0, project-db 0.5.1 → 0.6.0. Each tag is the B-U5 contract
merge (iam#95, iam-db#86, task#74, task-db#87, project#30, project-db#56).
gateway stays 0.10.2, config 0.2.0, platform 0.1.36.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 with helm 3.18.4 and 4.3.0 (byte-identical renders), and
with a server-side dry run against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 6 changed: the six server Deployments. Each gets a new image, the env
  `LISTEN_TLS_CLIENT_AUTH=off` and `LISTEN_TLS_CLIENT_CA_FILE`, and a NEW
  `client-ca` Secret volume (its `<server>-tls`, item `ca.crt`) with a
  read-only mount. The volume renders no `optional` field, so it is
  `optional: false`. `iam-db` mounts it at `/var/run/secrets/iam-db-client-ca`;
  the other five mount it at `/var/run/config/client-ca`.
- `gateway`, the hook Jobs, the Certificates and every other object are
  byte-identical.
- The dry run names the same six Deployments. It admits all 77 tracked
  objects and all 13 hooks. The `yadgar` Application CR diff is
  `targetRevision` and the 18 added value lines only.

**What runs.** The six Deployments roll, each `maxSurge: 1 /
maxUnavailable: 0`. No migration runs: no `-db` repository changes its
schema between the live tag and the new tag, and store stays v0.4.0. Under
`off`, `yadgar_lifecycle::serve_tls` (v0.2.20) drops the CA path. It does not
read the file, does not build a client verifier, and does not watch the
file. So no server asks a caller for a certificate, and every handshake
completes as before.

Two things look like faults and are not:

- Each server logs one WARN at boot: "`LISTEN_TLS_CLIENT_CA_FILE` names a
  client CA but `LISTEN_TLS_CLIENT_AUTH` is `off`, so this listener verifies
  NO client certificate". That is the staged state this merge creates.
- The `kind="serving"` gauge and the unreadable counter do not move. The CA
  is not in the watch set under `off`.

**A wrong staged name fails loudly.** The volume is not optional. A missing
Secret or a missing `ca.crt` key stops the new pod at `FailedMount`, and the
rollout stops behind `maxUnavailable: 0` while the old pods keep serving.
The dry run cannot see a mount failure; "Before" step 2 is the live check.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.13.13. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Each <server>-tls Secret exists, carries ca.crt, and comes from the Issuer
#    that issues the four *-client-tls leaves. KEY NAMES ONLY, never values.
#    Read 2026-10-09: all six carry `ca.crt tls.crt tls.key`, same Issuer as
#    the client leaves.
kubectl --context kind-yadgar -n yadgar get secrets \
  iam-tls iam-db-tls task-tls task-db-tls project-tls project-db-tls iam-client-tls \
  -o go-template='{{range .items}}{{.metadata.name}} [{{range $k,$v := .data}}{{$k}} {{end}}] {{index .metadata.annotations "cert-manager.io/issuer-name"}}{{"\n"}}{{end}}'

# 3. The six Deployments: READY == REPLICAS == UPDATED. Read 2026-10-09: 2/2/2 on all six.
kubectl --context kind-yadgar -n yadgar get deploy iam iam-db task task-db project project-db \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas

# 4. The serving gauge. Read 2026-10-09: 2 for each of the six servers.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'

# 5. No watched file is unreadable. Read 2026-10-09: 0 for all 7 services.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The gateway's project registry. Read 2026-10-09: 1 on both gateway pods.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_project_registry_loaded'
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase (it reads
#    Succeeded even if a pod crashloops). Expect 2/2/2 on all six.
kubectl --context kind-yadgar -n yadgar get deploy iam iam-db task task-db project project-db \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas

# 3. The new env and volume are live: expect `off` and `<server>-tls` on each.
kubectl --context kind-yadgar -n yadgar get deploy iam iam-db task task-db project project-db \
  -o custom-columns='NAME:.metadata.name,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName'

# 4. The serving gauge is unchanged: 2 for each of the six servers.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'

# 5. Unreadable: 0 for all 7. Registry: 1 on both gateway pods.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_project_registry_loaded'
```

If a pod does not become Ready, its rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read its events
(`FailedMount` names a wrong staged Secret) and its log before you revert.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running: v3.1.8's Application
CRD has no `syncPolicy.retry.refresh` (see "The yadgar pin moves to parent
chart 0.13.13", Rollback).

Then revert the merge. `yadgar` syncs 0.13.13: the six images go back, and
the added env, volume and mount lines are in each Deployment's last-applied
configuration, so the client-side apply removes them. No migration ran, so
the downgrade is schema-safe. This merge creates no object, so nothing is
left to prune.

## task-db asks its caller for a client certificate: `clientAuth: "optional"` (B-U8a, ledger 925)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`task-db.tls.clientAuth` from `"off"` to `"optional"`. The other five servers
stay at `"off"`. The pin stays at 0.19.1. PB-2 already staged the client CA
(`client-ca` volume from `task-db-tls`, item `ca.crt`, and
`LISTEN_TLS_CLIENT_CA_FILE`), so this is a one-key change.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 with helm 3.18.4 and 4.3.0 (byte-identical renders), and
with a server-side dry run against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/task-db`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `off` → `optional`. Nothing else in it moves.
- The dry run names only `Deployment/task-db` (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the one value.

**What runs.** `task-db` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2
replicas. No other Deployment rolls. Under `optional`,
`yadgar_lifecycle::serve_tls` (lifecycle v0.2.20, task-db v0.9.0):

- reads `LISTEN_TLS_CLIENT_CA_FILE` at boot, and refuses to boot if the file
  is unreadable, unparsable, or holds no certificate;
- builds a client verifier with that file as its only anchor
  (`client_ca_root`) and `client_auth_optional(true)`;
- asks every caller for a certificate. A caller that sends none is accepted.
  A caller that sends one has it verified: a leaf from another CA, or an
  expired leaf, is refused;
- adds the CA file to the rotation watch set.

The only caller is `task` (`task-db-ingress` admits `app: task` only). `task`
presents `task-client-tls` (ledger 770, live since argocd#68). `task-db-tls`
and `task-client-tls` both come from `Issuer/yadgar-internal-ca`, so the CA
in `task-db-tls`'s `ca.crt` issued `task`'s leaf. `task-client-tls` carries
the `client auth` usage.

**`optional` is not a control.** Anyone can send no certificate. This step
is the first live use of `task`'s leaf: if the leaf is wrong or expired,
`task` → `task-db` fails now. Only `required` (B-U9.1) proves that the leaf
is on the wire.

**Rotation.** The CA file now joins the watch set (`File::read`). Readiness
does not change: the readiness probe is `tcpSocket` on `grpc`, which no
client-certificate mode touches. A leaf renewal rewrites `ca.crt` with the
same bytes, so it does not cause a second restart. Only a new CA changes the
file. The process then drains and exits 0, as for a leaf rotation.

**Things that change in the log, and are not faults.** The boot WARN
"`LISTEN_TLS_CLIENT_CA_FILE` names a client CA but `LISTEN_TLS_CLIENT_AUTH`
is `off` …" goes away. The `task-db listening` line reads
`"client_auth":"optional"` and `"watching":5` (4 before: the CA is the
fifth file).

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task-db 2/2/2 at `off`, with the CA staged. Read 2026-10-09: 2 2 2 off task-db-tls.
kubectl --context kind-yadgar -n yadgar get deploy task-db task \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName'

# 3. The server leaf and the caller's leaf come from one Issuer. NAMES ONLY.
#    Read 2026-10-09: both `yadgar-internal-ca` (Issuer), both Ready.
kubectl --context kind-yadgar -n yadgar get certificate task-db-tls task-client-tls \
  -o custom-columns='NAME:.metadata.name,ISSUER:.spec.issuerRef.name,KIND:.spec.issuerRef.kind,READY:.status.conditions[?(@.type=="Ready")].status,NOTAFTER:.status.notAfter'
kubectl --context kind-yadgar -n yadgar get secret task-db-tls task-client-tls \
  -o go-template='{{range .items}}{{.metadata.name}} {{index .metadata.annotations "cert-manager.io/issuer-name"}}{{"\n"}}{{end}}'

# 4. The boot line. Read 2026-10-09: "client_auth":"off", "watching":4, and the
#    "names a client CA but ... is `off`" WARN.
kubectl --context kind-yadgar -n yadgar logs deploy/task-db | grep -E 'task-db listening|names a client CA'

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The task path's call counter. Read 2026-10-09: NO series in the window
#    (Prometheus keeps about 26 h here; the last task call was 2026-10-08 17:59Z).
#    task-db itself exports no `yadgar_calls_total` series, even for calls that
#    task counts as OK. That is observed, not explained.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22task%7Ctask-db%22%7D)'
```

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` are a cluster action (`port-forward`
opens a tunnel into the pod). A throwaway pod in namespace `yadgar` is a
cluster mutation. Neither is run by an agent. Never use a pod that carries
`app: task`: the Service selects that label, so the pod takes real traffic.

```bash
# Terminal 1: a tunnel to ONE task-db pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=task-db -o name | head -1)" 15051:50051

# Terminal 2, BEFORE the merge (mode `off`): the tunnel works, and the server
# asks for no certificate. Expect CONNECTED, `ALPN protocol: h2`, and NO line
# "Acceptable client certificate CA names". If the handshake fails here, the
# tunnel is the problem, not the mode: STOP.
openssl s_client -connect 127.0.0.1:15051 -servername task-db.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'

# A leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u8a-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u8a-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt
```

After the merge, when `task-db` is 2/2/2 at `optional` (restart the tunnel:
the old pod is gone):

```bash
# P1. No certificate → ACCEPTED. Expect "Acceptable client certificate CA names"
#     (the server now asks), a cipher, and NO alert.
openssl s_client -connect 127.0.0.1:15051 -servername task-db.yadgar.svc -alpn h2 -tls1_2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|Acceptable client certificate CA names|Cipher is|alert'

# P2. A leaf from the wrong anchor → REFUSED. TLS 1.2 refuses inside the
#     handshake: expect an alert ("unknown ca" or "bad certificate") and
#     "Cipher is (NONE)".
openssl s_client -connect 127.0.0.1:15051 -servername task-db.yadgar.svc -alpn h2 -tls1_2 \
  -cert leaf.crt -key leaf.key </dev/null 2>&1 | grep -E 'Cipher is|alert'

# P2, TLS 1.3. The client finishes its side first, and the refusal arrives
# as an alert on the first read. Expect an alert line before the timeout.
# No alert at all means the leaf was ACCEPTED: STOP and revert.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15051 -servername task-db.yadgar.svc \
  -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
```

If `-tls1_2` fails at once with "protocol version" and no other alert, the
listener accepts TLS 1.3 only. Then use the TLS 1.3 forms for P1 as well.
Stop the tunnel and delete the temp directory afterwards.

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase. Expect
#    task-db 2/2/2 with AUTH `optional` and new pod start times; task 2/2/2 at `off`.
kubectl --context kind-yadgar -n yadgar get deploy task-db task \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l app=task-db \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The CA file is READ and WATCHED. Expect, on each new pod,
#    "client_auth":"optional" and "watching":5, and NO "names a client CA" WARN.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=task-db -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E 'task-db listening|names a client CA'
done

# 4. Unreadable: expect 0 for task-db (and for all 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. The serving gauge: still 2 for task-db.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'
```

**The task path — what can and cannot be checked.**

- The estate smoke rows C-01 (iam path) and C-10 (task path) are the card's
  functional acceptance. They CANNOT run today: the estate verdict gate is red
  until the settled-state gate produces a `settled-verdict` artifact (ledger
  675, stage 3). Do not read a red estate run as this change.
- No passive signal exists. Nothing calls `task` on kind-yadgar between smoke
  runs, so no request crosses task → task-db after the roll on its own. The
  roll closes `task`'s open HTTP/2 connections to the old pods. The FIRST
  request after the roll is the first live check of `task-client-tls`.
- `yadgar_dial_upstream_never_resolved{app="task",upstream="task-db"}` reads 0.
  That proves name resolution only, not a handshake.
- **Substitute live signal (NEEDS-MAX, operator-run).** Send one task request
  through the gateway with your own client, for example a `find_tasks` from the
  yadgar client. Then read the counter. Expect a NEW `outcome="OK"` sample for
  `service="task"` (FindTasks), and no `UNAVAILABLE` or `INTERNAL`. A refused
  `task` leaf is a transport failure: it shows as a non-OK outcome on `task`'s
  call (`UNAVAILABLE` is the likely code; not measured).

```bash
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D%22task%22%7D)'
```

If a `task-db` pod does not become Ready, the rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read its log first: a CA
file that cannot be read or parsed refuses the boot and names the path.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the value, the K3 table, the two gate
files and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. The revert
also removes the two ledger 1392 assertions (the `client-ca` items and the
non-vacuous issuer check); re-land them on their own if they are wanted.
`task-db` rolls back to `off`: it stops asking for a certificate, and drops
the CA from its watch set. Nothing is created, so nothing is left to prune.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/task-db LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the only valid emergency value. Deleting the variable is a boot
refusal (ADR-0854). Revert in git afterwards.

## iam-db and project-db ask their callers for a client certificate: `clientAuth: "optional"` (B-U8b, ledger 925)

**What the merge does.** It changes two values in `applications/yadgar.yaml`:
`iam-db.tls.clientAuth` and `project-db.tls.clientAuth`, each from `"off"` to
`"optional"`. `task-db` stays at `"optional"` (B-U8a). `iam`, `task` and
`project` stay at `"off"`. The pin stays at 0.19.1. PB-2 already staged both
client CAs (`client-ca` volume from `<server>-tls`, item `ca.crt`, and
`LISTEN_TLS_CLIENT_CA_FILE`), so this is a two-key change.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `0b67914` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 2 changed: `Deployment/iam-db` and `Deployment/project-db`. In each, one env
  value moves: `LISTEN_TLS_CLIENT_AUTH` `off` → `optional`. Nothing else in
  them moves.
- The dry run names only those two Deployments (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the two values.

**What runs.** `iam-db` and `project-db` roll in the same sync, each
`maxSurge: 1 / maxUnavailable: 0`, 2 replicas. They are two independent hops:
judge each by its own readiness. No other Deployment rolls. Under `optional`,
`yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; iam-db v0.10.0, project-db
v0.6.0):

- reads `LISTEN_TLS_CLIENT_CA_FILE` at boot, and refuses to boot if the file
  is unreadable, unparsable, or holds no certificate;
- builds a client verifier with that file as its only anchor
  (`client_ca_root`) and `client_auth_optional(true)`;
- asks every caller for a certificate. A caller that sends none is accepted.
  A caller that sends one has it verified: a leaf from another CA, or an
  expired leaf, is refused;
- adds the CA file to the rotation watch set.

**The callers.** Each server has one caller.

| Server       | NetworkPolicy admits (port 50051) | Caller presents      | Caller env                                      |
| ------------ | --------------------------------- | -------------------- | ----------------------------------------------- |
| `iam-db`     | `app: iam` only                   | `iam-client-tls`     | `IAM_DB_TLS_CLIENT_CERT_FILE` / `_KEY_FILE`     |
| `project-db` | `app: project` only               | `project-client-tls` | `PROJECT_DB_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` |

`iam` v0.10.0 and `project` v0.3.0 hand that identity to
`yadgar_dial::connect_tls` through `UpstreamTls::options()`, and register it
as `Presented::Client` in their watch sets. Both leaves and both server leaves
come from `Issuer/yadgar-internal-ca`, so the CA in each server's `ca.crt`
issued its caller's leaf. Both client leaves carry the `client auth` usage.
The NetworkPolicy is a render fact. Live corroboration (the control is the
NetworkPolicy, enforced per ledger 511): on both servers, every
`yadgar_calls_total` series is an RPC that the named caller makes (`GetKeyIdentity`, `SetKeyIdentity` on
`iam-db`; `ListProjects` on `project-db`).

**`optional` is not a control.** Anyone can send no certificate. This step
is the first live use of `iam`'s and `project`'s leaves: if a leaf is wrong
or expired, that hop fails now. Only `required` (B-U9.2) proves that the
leaf is on the wire.

**Rotation.** The CA file now joins each watch set (`File::read`). Readiness
does not change: both readiness probes are `tcpSocket` on `grpc`, which no
client-certificate mode touches. A leaf renewal rewrites `ca.crt` with the
same bytes, so it does not cause a second restart. Only a new CA changes the
file. The process then drains and exits 0, as for a leaf rotation.

**Things that change in the log, and are not faults.** The boot WARN
"`LISTEN_TLS_CLIENT_CA_FILE` names a client CA but `LISTEN_TLS_CLIENT_AUTH`
is `off` …" goes away on both servers. The `iam-db listening` and
`project-db listening` lines read `"watching":5` (4 before: serving
certificate, key, database password and rotation configuration; the CA is the
fifth file). This is a prediction from source, not yet observed.

**THESE TWO BOOT LINES CARRY NO `client_auth` FIELD.** Unlike `task-db`
v0.9.0, the `listening` line in iam-db v0.10.0 and project-db v0.6.0 logs
only `tls` and `watching`. The mode is read from the Deployment env, and the
log evidence is the WARN gone plus `"watching":5`.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. iam-db and project-db 2/2/2 at `off`, with the CA staged.
#    Read 2026-10-09: iam-db 2 2 2 off iam-db-tls; project-db 2 2 2 off project-db-tls.
kubectl --context kind-yadgar -n yadgar get deploy iam-db project-db iam project \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName'

# 3. The server leaves and the callers' leaves come from one Issuer. NAMES ONLY.
#    Read 2026-10-09: all four `yadgar-internal-ca` (Issuer), all Ready.
kubectl --context kind-yadgar -n yadgar get certificate iam-db-tls project-db-tls iam-client-tls project-client-tls \
  -o custom-columns='NAME:.metadata.name,ISSUER:.spec.issuerRef.name,KIND:.spec.issuerRef.kind,READY:.status.conditions[?(@.type=="Ready")].status,NOTAFTER:.status.notAfter,USAGES:.spec.usages'
kubectl --context kind-yadgar -n yadgar get secret iam-db-tls project-db-tls iam-client-tls project-client-tls \
  -o go-template='{{range .items}}{{.metadata.name}} {{index .metadata.annotations "cert-manager.io/issuer-name"}}{{"\n"}}{{end}}'

# 4. The boot lines. Read 2026-10-09: "watching":4 and the
#    "names a client CA but ... is `off`" WARN, on all four pods.
for d in iam-db project-db; do
  for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=$d -o name); do
    kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "$d listening|names a client CA"
  done
done

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The passive call series, per pod. Read 2026-10-09, about 2.7/min for each
#    iam-db tool and about 2/min for project-db ListProjects, all on the old pods.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam-db%7Cproject-db%7Cproject%22%7D)'
```

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` are a cluster action (`port-forward`
opens a tunnel into the pod). A throwaway pod in namespace `yadgar` is a
cluster mutation. Neither is run by an agent. Never use a pod that carries
`app: iam` or `app: project`: the Services select those labels, so the pod
takes real traffic.

```bash
# Terminal 1: a tunnel to ONE pod of each server. Leave both running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam-db -o name | head -1)" 15052:50051
# Terminal 2:
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=project-db -o name | head -1)" 15053:50051

# Terminal 3, BEFORE the merge (mode `off`): each tunnel works, and the server
# asks for no certificate. Expect CONNECTED, `ALPN protocol: h2`, and NO line
# "Acceptable client certificate CA names". If a handshake fails here, the
# tunnel is the problem, not the mode: STOP.
openssl s_client -connect 127.0.0.1:15052 -servername iam-db.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'
openssl s_client -connect 127.0.0.1:15053 -servername project-db.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'

# A leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u8b-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u8b-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt
```

After the merge, when both servers are 2/2/2 at `optional` (restart both
tunnels: the old pods are gone). Run each probe against BOTH servers:
`15052` / `iam-db.yadgar.svc` and `15053` / `project-db.yadgar.svc`.

```bash
for t in 15052:iam-db 15053:project-db; do
  port=${t%%:*}; name=${t#*:}.yadgar.svc
  echo "== $name"
  # P1. No certificate → ACCEPTED. Expect "Acceptable client certificate CA
  #     names" (the server now asks), a cipher, and NO alert.
  openssl s_client -connect 127.0.0.1:$port -servername $name -alpn h2 -tls1_2 </dev/null 2>&1 \
    | grep -E 'CONNECTED|Acceptable client certificate CA names|Cipher is|alert'
  # P2. A leaf from the wrong anchor → REFUSED. TLS 1.2 refuses inside the
  #     handshake: expect an alert ("unknown ca" or "bad certificate") and
  #     "Cipher is (NONE)".
  openssl s_client -connect 127.0.0.1:$port -servername $name -alpn h2 -tls1_2 \
    -cert leaf.crt -key leaf.key </dev/null 2>&1 | grep -E 'Cipher is|alert'
  # P2, TLS 1.3. The client finishes its side first, and the refusal arrives
  # as an alert on the first read. Expect an alert line before the timeout.
  # No alert at all means the leaf was ACCEPTED: STOP and revert.
  (sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:$port -servername $name \
    -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
done
```

If `-tls1_2` fails at once with "protocol version" and no other alert, the
listener accepts TLS 1.3 only. Then use the TLS 1.3 forms for P1 as well.
Stop both tunnels and delete the temp directory afterwards.

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase. Expect
#    iam-db and project-db each 2/2/2 with AUTH `optional` and new pod start
#    times; iam and project 2/2/2 at `off`, NOT rolled.
kubectl --context kind-yadgar -n yadgar get deploy iam-db project-db iam project \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (iam-db,project-db)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The CA file is READ and WATCHED. Expect, on each of the four new pods,
#    "watching":5 and NO "names a client CA" WARN. (No `client_auth` field:
#    these two binaries do not log it.)
for d in iam-db project-db; do
  for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=$d -o name); do
    kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "$d listening|names a client CA"
  done
done

# 4. Unreadable: expect 0 for iam-db and project-db (and for all 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. The serving gauge: still 2 for iam-db and 2 for project-db.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'
```

**The two hops — the passive signal for each.** Unlike `task` → `task-db`,
both hops carry traffic on their own, so the new pods are checked within a
few minutes of becoming Ready, with no operator request; judge by two reads
at least 5 minutes apart. A failed
handshake never reaches the server's handler, so an `OK` call counted by a
NEW server pod is a call that crossed the hop after the roll.

- **`iam` → `iam-db`.** Signal: `yadgar_calls_total{service="iam-db",tool="GetKeyIdentity",outcome="OK"}`
  under the NEW `iam-db` pod names, growing. Its source is a standing defect,
  not normal traffic: `iam`'s key-identity task retries for ever, because
  `iam-db` answers `SetKeyIdentity` with `FAILED_PRECONDITION`, reason
  "the store holds rows and no marker" (read 2026-10-09; `iam` logs an ERROR
  "the key identity is UNVERIFIED …" every 300 s). Each retry is a
  `GetKeyIdentity` (OK), then a `SetKeyIdentity` (FAILED_PRECONDITION),
  about 2.7/min for each. Both are
  application answers, so both prove the handshake. If the marker defect is
  fixed first, this signal stops, and the hop has no passive traffic. The
  failure shape: the `reason` in `iam`'s ERROR line changes from that
  FAILED_PRECONDITION text to a transport reason, and the new `iam-db` pods
  count no calls.
- **`project` → `project-db`.** Signal: `yadgar_calls_total{service="project-db",tool="ListProjects",outcome="OK"}`
  under the NEW `project-db` pod names, growing. Its source is the gateway's
  project-registry poll (`YADGAR_PROJECT_REGISTRY_POLL_SECONDS` 60, on each
  gateway pod): gateway calls `project`'s `ListProjects`, and `project` calls
  `project-db`'s `ListProjects` once for each one (read 2026-10-09: about
  2/min on each, 1:1). The failure shape: `project`'s `ListProjects` shows a
  non-OK outcome (`UNAVAILABLE` is the likely code; not measured), and the
  gateway logs its registry-load failure.
- **`yadgar_gateway_project_registry_loaded` does NOT prove this hop after the
  roll (ledger 1395).** It is a gateway → `project` signal, and the poll does
  cross `project` → `project-db`. But the gauge means "EVER loaded" (gateway
  v0.10.2 `src/project/registry.rs`): a later failed reload leaves it at 1.
  The gateway does not roll here, so the gauge stays 1 whatever the new
  `project-db` pods do. Read the `project-db` counter above instead.
- **ledger 1393 is task-db only.** `iam-db` and `project-db` both export
  `yadgar_calls_total` (and `yadgar_call_duration_seconds`,
  `yadgar_bytes_returned_total`); `task-db` exports none of them.
- The estate smoke rows C-01 (iam path) and C-10 (task path) are the card's
  functional acceptance. They CANNOT run today: the estate verdict gate is red
  until the settled-state gate produces a `settled-verdict` artifact (ledger
  675, stage 3). Do not read a red estate run as this change.

```bash
# Expect NEW pod names on both servers, outcome OK, growing between two reads a
# few minutes apart; no new non-OK outcome on `project`.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam-db%7Cproject-db%7Cproject%22%7D)'
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  kubectl --context kind-yadgar -n yadgar logs --since=15m "$p" | grep -E 'key identity' | tail -2
done
```

If a pod of either server does not become Ready, its rollout stops behind
`maxUnavailable: 0` and its old pods keep serving. The other server's rollout
is independent. Read the log first: a CA file that cannot be read or parsed
refuses the boot and names the path.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the two values, the K3 table, the gate
test and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. The revert
returns `EXPECTED_CLIENT_AUTH` to `task-db` alone at `optional`; it does not
touch B-U8a. Both servers roll back to `off`: they stop asking for a
certificate and drop the CA from their watch sets. Nothing is created, so
nothing is left to prune. One hop alone cannot be reverted with `git revert`;
for that, write a new PR that sets one value back to `"off"`, with its own K3
line and map entry.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then, for the failing server or both:

```bash
kubectl --context kind-yadgar -n yadgar set env deployment/iam-db LISTEN_TLS_CLIENT_AUTH=off
kubectl --context kind-yadgar -n yadgar set env deployment/project-db LISTEN_TLS_CLIENT_AUTH=off
```

`off` is the only valid emergency value. Deleting the variable is a boot
refusal (ADR-0854). Revert in git afterwards.

## project asks its caller for a client certificate: `clientAuth: "optional"` (B-U8c, ledger 925)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`project.tls.clientAuth`, from `"off"` to `"optional"`. `task-db` (B-U8a),
`iam-db` and `project-db` (B-U8b) stay at `"optional"`. `iam` and `task` stay
at `"off"`. The pin stays at 0.19.1. PB-2 already staged the client CA
(`client-ca` volume from `project-tls`, item `ca.crt`, and
`LISTEN_TLS_CLIENT_CA_FILE`), so this is a one-key change.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `da44a10` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/project`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `off` → `optional`. Nothing else in it moves.
- The dry run names only `Deployment/project` (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the one value.

**What runs.** `project` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2
replicas. No other Deployment rolls; the gateway does NOT roll. Under
`optional`, `yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; project v0.3.0):

- reads `LISTEN_TLS_CLIENT_CA_FILE` at boot, and refuses to boot if the file
  is unreadable, unparsable, or holds no certificate;
- builds a client verifier with that file as its only anchor
  (`client_ca_root`) and `client_auth_optional(true)`;
- asks every caller for a certificate. A caller that sends none is accepted.
  A caller that sends one has it verified: a leaf from another CA, or an
  expired leaf, is refused;
- adds the CA file to the rotation watch set.

**The caller.** `project` has one caller on its gRPC port, 50052.

| Server    | NetworkPolicy admits (port 50052) | Caller presents      | Caller env                                   |
| --------- | --------------------------------- | -------------------- | -------------------------------------------- |
| `project` | `app: gateway` only               | `gateway-client-tls` | `PROJECT_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` |

`gateway` v0.10.2 reads the `PROJECT` prefix through `UpstreamTls::from_env`
and dials `project` with `yadgar_dial::connect_tls(.., &tls.options())`;
`options()` adds the identity, and dial v0.2.14 hands it to tonic as
`Identity::from_pem`. The gateway mounts ONE client leaf,
`gateway-client-tls`, for all three upstreams (task, iam, project). It is
NOT `gateway-tls`: that is the edge's serving leaf, from
`ClusterIssuer/yadgar-dev-ca`, and it is never presented to `project`.

`gateway-client-tls` and `project-tls` both come from
`Issuer/yadgar-internal-ca`, so the CA in `project-tls`'s `ca.crt` is the CA
that issued the gateway's leaf. Read 2026-10-09: the CA Certificate is at
revision 1, `notBefore` 2026-09-05T12:40:48Z, before both leaves
(`gateway-client-tls` 2026-09-05T12:40:52Z, `project-tls`
2026-09-07T13:01:34Z), so no CA rotation sits between the two issuances. The
leaf carries the `client auth` usage.

No other workload dials `project`: `task` v0.7.0 and `iam` v0.10.0 have no
`project` upstream, no hook Job references it, and the `estate-front` and
`post-merge-verifier` egress policies allow no yadgar pod on 50052. The
NetworkPolicy is the control (enforced per ledger 511). Live corroboration:
every `yadgar_calls_total{service="project"}` series is `ListProjects`, the
one RPC the gateway's registry poll makes, at about 1/min on each pod (two
gateway pods, a 60 s poll each). The readiness probe (`tcpSocket` on `grpc`)
and the Prometheus scrape (9090, plain HTTP) do not complete a TLS handshake
on 50052, so the mode does not touch them.

**`optional` is not a control.** Anyone can send no certificate. This step
is the first live use of `gateway-client-tls` against a verifying server: if
the leaf is wrong or expired, this hop fails now. An `OK` call proves only
that the handshake completed: either the leaf verified, or the gateway sent
none. That the gateway sends its leaf is a source fact, not an observation.
Only `required` (B-U9.3) proves that the leaf is on the wire.

**Rotation.** The CA file now joins the watch set (`File::read`). A leaf
renewal rewrites `ca.crt` with the same bytes, so it does not cause a second
restart. Only a new CA changes the file. The process then drains and exits 0,
as for a leaf rotation.

**Things that change in the log, and are not faults.** The boot WARN
"`LISTEN_TLS_CLIENT_CA_FILE` names a client CA but `LISTEN_TLS_CLIENT_AUTH`
is `off` …" goes away. The `project listening` line reads `"watching":7` (6
before: serving certificate and key, the `project-db` CA, the client
certificate and key, and the rotation configuration; the client CA is the
seventh file). This is a prediction from source, not yet observed.

**THE BOOT LINE CARRIES NO `client_auth` FIELD.** project v0.3.0's
`project listening` line logs only `addr`, `tls`, `watching` and the rotation
and drain settings. The mode is read from the Deployment env, and the log
evidence is the WARN gone plus `"watching":7`.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. project 2/2/2 at `off`, with the CA staged; the gateway presents its
#    client leaf to project. Read 2026-10-09: project 2 2 2 off project-tls.
kubectl --context kind-yadgar -n yadgar get deploy project gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName,LEAF:.spec.template.spec.volumes[?(@.name=="client-cert")].secret.secretName'
kubectl --context kind-yadgar -n yadgar get deploy gateway \
  -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' \
  | grep -E '^PROJECT_|VALIDATION_MODE'

# 3. The server leaf and the caller's leaf come from one Issuer, and no CA
#    rotation sits between them. Certificate objects only: NAMES AND STATUS.
#    Read 2026-10-09: both `yadgar-internal-ca` (Issuer), Ready; CA revision 1,
#    notBefore before both leaves.
kubectl --context kind-yadgar -n yadgar get certificate yadgar-internal-ca gateway-client-tls project-tls \
  -o custom-columns='NAME:.metadata.name,ISSUER:.spec.issuerRef.name,KIND:.spec.issuerRef.kind,READY:.status.conditions[?(@.type=="Ready")].status,NOTBEFORE:.status.notBefore,REV:.status.revision,USAGES:.spec.usages'

# 4. The boot lines. Read 2026-10-09: "watching":6 and the
#    "names a client CA but ... is `off`" WARN, on both pods.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "project listening|names a client CA"
done

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The passive call series, per pod. Read 2026-10-09: ListProjects OK only,
#    about 1/min on each project pod.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22project%7Cproject-db%22%7D)'

# 7. The gateway's registry refresh. Read 2026-10-09: one "is loaded" INFO per
#    gateway pod at its boot, and NO "could not be refreshed" WARN.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E 'project registry' | tail -3
done
```

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` are a cluster action (`port-forward`
opens a tunnel into the pod). A throwaway pod in namespace `yadgar` is a
cluster mutation. Neither is run by an agent. Never use a pod that carries
`app: gateway`: the edge's Service selects that label, so the pod takes real
traffic.

```bash
# Terminal 1: a tunnel to ONE project pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name | head -1)" 15054:50052

# Terminal 2, BEFORE the merge (mode `off`): the tunnel works, and the server
# asks for no certificate. Expect CONNECTED, `ALPN protocol: h2`, and NO line
# "Acceptable client certificate CA names". If the handshake fails here, the
# tunnel is the problem, not the mode: STOP.
openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'

# A leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u8c-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u8c-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt
```

After the merge, when `project` is 2/2/2 at `optional` (restart the tunnel:
the old pods are gone):

```bash
# P1. No certificate → ACCEPTED. Expect "Acceptable client certificate CA
#     names" (the server now asks), a cipher, and NO alert.
openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc -alpn h2 -tls1_2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|Acceptable client certificate CA names|Cipher is|alert'
# P2. A leaf from the wrong anchor → REFUSED. TLS 1.2 refuses inside the
#     handshake: expect an alert ("unknown ca" or "bad certificate") and
#     "Cipher is (NONE)".
openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc -alpn h2 -tls1_2 \
  -cert leaf.crt -key leaf.key </dev/null 2>&1 | grep -E 'Cipher is|alert'
# P2, TLS 1.3. The client finishes its side first, and the refusal arrives
# as an alert on the first read. Expect an alert line before the timeout.
# No alert at all means the leaf was ACCEPTED: STOP and revert.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc \
  -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
```

If `-tls1_2` fails at once with "protocol version" and no other alert, the
listener accepts TLS 1.3 only. Then use the TLS 1.3 form for P1 as well.
Stop the tunnel and delete the temp directory afterwards.

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase. Expect
#    project 2/2/2 with AUTH `optional` and new pod start times; gateway
#    2/2/2, NOT rolled.
kubectl --context kind-yadgar -n yadgar get deploy project gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (project,gateway)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The CA file is READ and WATCHED. Expect, on both new pods,
#    "watching":7 and NO "names a client CA" WARN. (No `client_auth` field:
#    this binary does not log it.)
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "project listening|names a client CA"
done

# 4. Unreadable: expect 0 for project (and for all 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. The serving gauge: still 2 for project.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'
```

**The hop — the passive signal.** `gateway` → `project` carries traffic on
its own: each gateway pod polls the project registry every 60 s
(`YADGAR_PROJECT_REGISTRY_POLL_SECONDS`), and each poll is a `ListProjects`
call on `project`. The new pods are exercised within a few minutes (about 2
polls/min, balanced per request across both pods by dial's p2c); judge by
two reads at least 5 minutes apart. No operator request is needed. A failed handshake never reaches
the server's handler, so an `OK` call counted by a NEW `project` pod is a
call that crossed the hop after the roll.

- **Signal:** `yadgar_calls_total{service="project",tool="ListProjects",outcome="OK"}`
  under the NEW `project` pod names, growing (about 1/min on each pod).
  Under `optional` this proves the handshake completed, not that the leaf
  was presented (see above).
- **`yadgar_gateway_project_registry_loaded` does NOT prove this hop
  (ledger 1395).** It means "EVER loaded" (gateway v0.10.2
  `src/project/registry.rs`): a later failed reload leaves it at 1. The
  gateway does not roll here, so the gauge stays 1 whatever the new `project`
  pods do. The card's "registry loaded = 1" acceptance is replaced by the
  counter above.
- **The failure shape.** A refused leaf does NOT stop the rollout: the
  readiness probe is `tcpSocket`, so the new pods go Ready and the old pods
  are removed. Then the new `project` pods count no `ListProjects`, and each
  gateway pod logs, once a minute, the WARN "the project registry could not
  be refreshed; the previously loaded set stays in force" (0 such lines
  before the merge). `YADGAR_PROJECT_VALIDATION_MODE` is `counting` (live,
  2026-10-09), so a failed refresh is a degraded window, not a 503 per
  scoped call: the gateway keeps the set it already holds. Revert at once
  all the same.
- `project-db` also keeps counting `ListProjects` 1:1 with `project`; a stop
  there with `project` still OK is a `project` → `project-db` fault (B-U8b),
  not this change.
- The estate smoke rows C-01 (iam path) and C-10 (task path) are the card's
  functional acceptance. They CANNOT run today: the estate verdict gate is red
  until the settled-state gate produces a `settled-verdict` artifact (ledger
  675, stage 3). Do not read a red estate run as this change.

```bash
# Expect NEW project pod names, outcome OK, growing between two reads a few
# minutes apart; and no "could not be refreshed" WARN on either gateway pod.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22project%7Cproject-db%22%7D)'
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs --since=15m "$p" | grep -E 'project registry' | tail -2
done
```

If a `project` pod does not become Ready, the rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read the log first: a CA
file that cannot be read or parsed refuses the boot and names the path.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the value, the K3 table, the gate test
and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. The revert
returns `EXPECTED_CLIENT_AUTH` to the three `-db` servers at `optional`; it
does not touch B-U8a or B-U8b. `project` rolls back to `off`: it stops asking
for a certificate and drops the CA from its watch set. Nothing is created, so
nothing is left to prune.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/project LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the only valid emergency value. Deleting the variable is a boot
refusal (ADR-0854). Revert in git afterwards.

## task asks its caller for a client certificate: `clientAuth: "optional"` (B-U8d, ledger 925)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`task.tls.clientAuth`, from `"off"` to `"optional"`. `task-db` (B-U8a),
`iam-db` and `project-db` (B-U8b) and `project` (B-U8c) stay at
`"optional"`. `iam` stays at `"off"`. The pin stays at 0.19.1. PB-2 already
staged the client CA (`client-ca` volume from `task-tls`, item `ca.crt`, and
`LISTEN_TLS_CLIENT_CA_FILE`), so this is a one-key change.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `3cd2dfd` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/task`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `off` → `optional`. Nothing else in it moves.
- The dry run names only `Deployment/task` (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the one value.

**What runs.** `task` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2 replicas.
No other Deployment rolls; the gateway does NOT roll. Under `optional`,
`yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; task v0.7.0):

- reads `LISTEN_TLS_CLIENT_CA_FILE` at boot, and refuses to boot if the file
  is unreadable, unparsable, or holds no certificate;
- builds a client verifier with that file as its only anchor
  (`client_ca_root`) and `client_auth_optional(true)`;
- asks every caller for a certificate. A caller that sends none is accepted.
  A caller that sends one has it verified: a leaf from another CA, or an
  expired leaf, is refused;
- adds the CA file to the rotation watch set.

**The caller.** `task` has one caller on its gRPC port, 50052.

| Server | NetworkPolicy admits (port 50052) | Caller presents      | Caller env                                |
| ------ | --------------------------------- | -------------------- | ----------------------------------------- |
| `task` | `app: gateway` only               | `gateway-client-tls` | `TASK_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` |

`gateway` v0.10.2 reads the `TASK` prefix through `UpstreamTls::from_env`
and dials `task` with `connect_task` → `yadgar_dial::connect_tls(..,
&tls.options())`; `options()` adds the identity, and dial v0.2.14 hands it to
tonic as `Identity::from_pem`. The rendered and live gateway env point
`TASK_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` at the `client-cert` volume, which
is `gateway-client-tls`: the same leaf the gateway already presents to
`project` (B-U8c). It is NOT `gateway-tls`, the edge's serving leaf from
`ClusterIssuer/yadgar-dev-ca`, which is never presented to `task`.

The argocd gates do not pin this env (ledger 1396): they check only that the
gateway mounts `gateway-client-tls` (`CLIENT_LEAVES`), not that
`TASK_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` point at it. That gate is deferred
to before B-U9. For this hop the values were read directly, in the render
and live on 2026-10-09: `/var/run/secrets/client-cert/client.crt` and
`/var/run/secrets/client-cert/client.key`, with the `client-cert` volume
from `gateway-client-tls`. Before-check 2 below reads them again.

`gateway-client-tls` and `task-tls` both come from
`Issuer/yadgar-internal-ca`, so the CA in `task-tls`'s `ca.crt` is the CA
that issued the gateway's leaf. Read 2026-10-09 (Certificate status only, no
Secret read): the CA Certificate is at revision 1, `notBefore`
2026-09-05T12:40:48Z, before both leaves (`gateway-client-tls` and
`task-tls`, both 2026-09-05T12:40:52Z, both revision 1), so no CA rotation
sits between the two issuances. The leaf carries the `client auth` usage.

No other workload dials `task`: `project` v0.3.0 and `iam` v0.10.0 have no
`task` upstream, no hook Job references it or carries `app: gateway`, and
the `estate-front` and `post-merge-verifier` egress policies allow no yadgar
pod on 50052. The NetworkPolicy is the control (enforced per ledger 511).
There is no live corroboration for this hop: no request reached `task` in
the Prometheus window (see the passive signal below). The readiness probe
(`tcpSocket` on `grpc`) and the Prometheus scrape (9090, plain HTTP) do not
complete a TLS handshake on 50052, so the mode does not touch them.

**`optional` is not a control.** Anyone can send no certificate. This step
is the first live use of `gateway-client-tls` against `task` with
verification on: if the leaf is wrong or expired, this hop fails now. An
`OK` call proves only that the handshake completed: either the leaf
verified, or the gateway sent none. That the gateway sends its leaf is a
source fact, not an observation. Only `required` (B-U9.4) proves that the
leaf is on the wire.

**The blast radius is larger than B-U8c's.** `task` carries all five task
tools (`create_task`, `read_task`, `find_tasks`, `edit_task`,
`transition_task`): `tools/call` reaches `task` through one channel
(`dispatch.rs`, `tools::call(state.task.clone(), ..)`). There is no
degraded mode like the project registry's `counting`: a refused leaf fails
every task tool call for every user, at once.

**Rotation.** The CA file now joins the watch set (`File::read`). A leaf
renewal rewrites `ca.crt` with the same bytes, so it does not cause a second
restart. Only a new CA changes the file. The process then drains and exits 0,
as for a leaf rotation.

**Things that change in the log, and are not faults.** The boot WARN
"`LISTEN_TLS_CLIENT_CA_FILE` names a client CA but `LISTEN_TLS_CLIENT_AUTH`
is `off` …" goes away. The `task listening` line reads `"watching":7` (6
before: serving certificate and key, the `task-db` CA, the client
certificate and key, and the rotation configuration; the client CA is the
seventh file). This is a prediction from source (task v0.7.0
`tests/assembly.rs::a_verifying_listener_watches_its_client_ca_and_off_does_not`),
not yet observed.

**THE BOOT LINE CARRIES NO `client_auth` FIELD.** task v0.7.0's
`task listening` line logs only `addr`, `tls`, `watching` and the rotation
and drain settings. The mode is read from the Deployment env, and the log
evidence is the WARN gone plus `"watching":7`.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task 2/2/2 at `off`, with the CA staged; the gateway presents its
#    client leaf to task. Read 2026-10-09: task 2 2 2 off task-tls.
kubectl --context kind-yadgar -n yadgar get deploy task gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName,LEAF:.spec.template.spec.volumes[?(@.name=="client-cert")].secret.secretName'
kubectl --context kind-yadgar -n yadgar get deploy gateway \
  -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' \
  | grep -E '^TASK_'

# 3. The CA and both leaves: one Issuer, and no CA rotation between them.
#    Certificate objects only: NAMES AND STATUS, no Secret read. Read
#    2026-10-09: CA revision 1, notBefore 2026-09-05T12:40:48Z; task-tls and
#    gateway-client-tls `yadgar-internal-ca` (Issuer), Ready, revision 1,
#    notBefore 2026-09-05T12:40:52Z. If the CA's revision is above 1, or its
#    notBefore is later than either leaf's: STOP.
kubectl --context kind-yadgar -n yadgar get certificate yadgar-internal-ca gateway-client-tls task-tls \
  -o custom-columns='NAME:.metadata.name,ISSUER:.spec.issuerRef.name,KIND:.spec.issuerRef.kind,READY:.status.conditions[?(@.type=="Ready")].status,NOTBEFORE:.status.notBefore,REV:.status.revision,USAGES:.spec.usages'

# 4. The boot lines. Read 2026-10-09: "watching":6 and the
#    "names a client CA but ... is `off`" WARN, on both pods.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=task -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "task listening|names a client CA"
done

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The task call series. Read 2026-10-09: NO series on the current task
#    pods (started 2026-10-09T00:04Z), and zero increase for task over the
#    whole Prometheus window (retention is 1 day, not 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22task%7Cgateway%22%2Ctool!~%22server%2Fdiscover%22%7D)'
```

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` are a cluster action (`port-forward`
opens a tunnel into the pod). A throwaway pod in namespace `yadgar` is a
cluster mutation. Neither is run by an agent. Never use a pod that carries
`app: gateway`: the edge's Service selects that label, so the pod takes real
traffic.

```bash
# Terminal 1: a tunnel to ONE task pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=task -o name | head -1)" 15055:50052

# Terminal 2, BEFORE the merge (mode `off`): the tunnel works, and the server
# asks for no certificate. Expect CONNECTED, `ALPN protocol: h2`, and NO line
# "Acceptable client certificate CA names". If the handshake fails here, the
# tunnel is the problem, not the mode: STOP.
openssl s_client -connect 127.0.0.1:15055 -servername task.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'

# A leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u8d-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u8d-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt
```

After the merge, when `task` is 2/2/2 at `optional` (restart the tunnel:
the old pods are gone):

```bash
# P1. No certificate → ACCEPTED. Expect "Acceptable client certificate CA
#     names" (the server now asks), a cipher, and NO alert.
openssl s_client -connect 127.0.0.1:15055 -servername task.yadgar.svc -alpn h2 -tls1_2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|Acceptable client certificate CA names|Cipher is|alert'
# P2. A leaf from the wrong anchor → REFUSED. TLS 1.2 refuses inside the
#     handshake: expect an alert ("unknown ca" or "bad certificate") and
#     "Cipher is (NONE)".
openssl s_client -connect 127.0.0.1:15055 -servername task.yadgar.svc -alpn h2 -tls1_2 \
  -cert leaf.crt -key leaf.key </dev/null 2>&1 | grep -E 'Cipher is|alert'
# P2, TLS 1.3. The client finishes its side first, and the refusal arrives
# as an alert on the first read. Expect an alert line before the timeout.
# No alert at all means the leaf was ACCEPTED: STOP and revert.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15055 -servername task.yadgar.svc \
  -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
```

If `-tls1_2` fails at once with "protocol version" and no other alert, the
listener accepts TLS 1.3 only. Then use the TLS 1.3 form for P1 as well.
Stop the tunnel and delete the temp directory afterwards.

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase. Expect
#    task 2/2/2 with AUTH `optional` and new pod start times; gateway
#    2/2/2, NOT rolled.
kubectl --context kind-yadgar -n yadgar get deploy task gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (task,gateway)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The CA file is READ and WATCHED. Expect, on both new pods,
#    "watching":7 and NO "names a client CA" WARN. (No `client_auth` field:
#    this binary does not log it.)
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=task -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "task listening|names a client CA"
done

# 4. Unreadable: expect 0 for task (and for all 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. The serving gauge: still 2 for task.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'
```

**The hop — no passive signal (ledger 1393).** Nothing calls `task` on its
own. In gateway v0.10.2 the only use of the `task` channel is `tools/call`
for the five task tools (`src/http/dispatch.rs`); `tools/list` answers from
a static catalogue and the registry poll calls `project`, not `task`. Read
2026-10-09: `yadgar_calls_total{service="task"}` shows zero increase over
the whole Prometheus window (retention is 1 day, not 7). So a broken hop stays invisible until a user calls a task tool, and
the readiness probe (`tcpSocket`) cannot see it either.

- **The after-check is one request, and it is mandatory (NEEDS-MAX,
  operator-run).** Send one task request through the gateway with your own
  client, for example a `find_tasks` from the yadgar client, as soon as
  `task` is 2/2/2. Then read the counters below.
- **Pass:** a NEW `yadgar_calls_total{service="task",tool="FindTasks",outcome="OK"}`
  sample under a NEW `task` pod name, and the gateway's own
  `yadgar_calls_total{service="gateway",tool="find_tasks",outcome="OK"}`
  growing by one. Under `optional` this proves the handshake completed, not
  that the leaf was presented (see above).
- **The failure shape.** A refused leaf does NOT stop the rollout: the
  readiness probe is `tcpSocket`, so the new pods go Ready and the old pods
  are removed. A handshake that `task` refuses never reaches `task`'s
  handler, so `task` counts NOTHING. The failure shows only on the gateway:
  `yadgar_calls_total{service="gateway",tool="find_tasks"}` with a non-OK
  `outcome`: any non-OK outcome from the upstream (`ToolError::Upstream`).
  The code is not measured: `UNAVAILABLE` if refused inside the handshake;
  `UNKNOWN`, `INTERNAL` or `CANCELLED` if the TLS 1.3 alert arrives after it
  (neither lifecycle nor dial pins a TLS version). The client gets a tool
  error. Every task tool call for every user fails the same way: revert at
  once.
- The estate smoke rows C-01 (iam path) and C-10 (task path) are the card's
  functional acceptance. They CANNOT run today: the estate verdict gate is red
  until the settled-state gate produces a `settled-verdict` artifact (ledger
  675, stage 3). Do not read a red estate run as this change.

```bash
# Read once before the request and once after it. Expect a NEW task pod name
# with FindTasks OK, and gateway find_tasks OK one higher.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22task%7Cgateway%22%2Ctool!~%22server%2Fdiscover%22%7D)'
```

**Which hop broke — read after one post-merge `find_tasks` (operator-run).**
This one request also exercises B-U8a's hop (`task` → `task-db`) for the
first time, and the two hops fail in different places. `task` v0.7.0 counts
a `task-db` failure as its own non-OK `FindTasks` and logs a WARN; a
handshake `task` refuses records nothing on `task`.

| Reading after one post-merge `find_tasks`                                                                                                              | Broken hop                                    |
| ------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------- |
| gateway `find_tasks` OK, and new task pod `FindTasks` OK                                                                                               | none, pass                                    |
| task pod has `FindTasks` non-OK (UNAVAILABLE or INTERNAL), task log WARN `task-db returned an error`, client tool error says "task store"              | task→task-db (B-U8a): revert B-U8a, not B-U8d |
| no new `service="task"` sample, gateway `find_tasks` non-OK, client gets tool result `isError:true` (HTTP 200) with transport text                     | gateway→task (B-U8d): revert B-U8d            |
| gateway WARN `attestation failed`, JSON-RPC error (HTTP 401/503, "the credential could not be verified"), or `RESOURCE_EXHAUSTED` / `INVALID_ARGUMENT` | gateway-local, not this change                |

If both hops are broken, row 3 fires first: revert B-U8d, then send one more
request to test B-U8a.

If a `task` pod does not become Ready, the rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read the log first: a CA
file that cannot be read or parsed refuses the boot and names the path.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the value, the K3 table, the gate test
and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. The revert
returns `EXPECTED_CLIENT_AUTH` to the three `-db` servers and `project` at
`optional`; it does not touch B-U8a, B-U8b or B-U8c. It also restores the
B-U8b and B-U8c wording fixes above (B-U8b's caller-proof sentence and both
"within about a minute" claims) to their old text; re-land them on their own
if wanted.
`task` rolls back to `off`: it stops asking for a certificate and drops the
CA from its watch set. Nothing is created, so nothing is left to prune.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/task LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the only valid emergency value. Deleting the variable is a boot
refusal (ADR-0854). Revert in git afterwards.

## iam asks its caller for a client certificate: `clientAuth: "optional"` (B-U8e, ledger 925)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`iam.tls.clientAuth`, from `"off"` to `"optional"`. This is the last B-U8
step: after it all six servers are at `"optional"` (`task-db` B-U8a,
`iam-db` and `project-db` B-U8b, `project` B-U8c, `task` B-U8d). The pin
stays at 0.19.1. PB-2 already staged the client CA (`client-ca` volume from
`iam-tls`, item `ca.crt`, and `LISTEN_TLS_CLIENT_CA_FILE`), so this is a
one-key change.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `6160947` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/iam`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `off` → `optional`. Nothing else in it moves.
- The dry run names only `Deployment/iam` (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the one value.

**What runs.** `iam` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2 replicas
(KEDA, minimum 2). No other Deployment rolls; the gateway does NOT roll.
Under `optional`, `yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; iam
v0.10.0):

- reads `LISTEN_TLS_CLIENT_CA_FILE` at boot, and refuses to boot if the file
  is unreadable, unparsable, or holds no certificate;
- builds a client verifier with that file as its only anchor
  (`client_ca_root`) and `client_auth_optional(true)`;
- asks every caller for a certificate. A caller that sends none is accepted.
  A caller that sends one has it verified: a leaf from another CA, or an
  expired leaf, is refused;
- adds the CA file to the rotation watch set.

The mode applies to one listener only: gRPC on 50052. iam's other port is
the Prometheus endpoint on 9090, plain HTTP, which the mode does not touch.
iam's own outbound connections (to `iam-db`, to NATS, and to the gateway's
enrolment address) are client connections and do not change.

**The caller.** `iam` has one caller on its gRPC port, 50052.

| Server | NetworkPolicy admits (port 50052) | Caller presents      | Caller env                               |
| ------ | --------------------------------- | -------------------- | ---------------------------------------- |
| `iam`  | `app: gateway` only               | `gateway-client-tls` | `IAM_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` |

`gateway` v0.10.2 reads the `IAM` prefix through `UpstreamTls::from_env`
and dials `iam` with `connect_iam` → `yadgar_dial::connect_tls(..,
&tls.options())`; `options()` adds the identity, and dial v0.2.14 hands it to
tonic as `Identity::from_pem`. gateway's
`upstream/tests.rs::the_client_certificate_and_its_key_both_arrive` pins the
`IAM` prefix reading both files. The rendered and live gateway env point
`IAM_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` at the `client-cert` volume, which
is `gateway-client-tls`: the same leaf the gateway already presents to
`project` (B-U8c) and `task` (B-U8d). It is NOT `gateway-tls`, the edge's
serving leaf from `ClusterIssuer/yadgar-dev-ca`, which is never presented
to `iam`.

The argocd gates do not pin this env (ledger 1396): they check only that the
gateway mounts `gateway-client-tls` (`CLIENT_LEAVES`), not that
`IAM_TLS_CLIENT_CERT_FILE` / `_KEY_FILE` point at it. That gate is deferred
to before B-U9. For this hop the values were read directly, in the render
and live on 2026-10-09: `/var/run/secrets/client-cert/client.crt` and
`/var/run/secrets/client-cert/client.key`, with the `client-cert` volume
from `gateway-client-tls` (`optional: true`). Before-check 2 below reads
them again.

`gateway-client-tls` and `iam-tls` both come from
`Issuer/yadgar-internal-ca`, so the CA in `iam-tls`'s `ca.crt` is the CA
that issued the gateway's leaf. Read 2026-10-09 (Certificate status only, no
Secret read): the CA Certificate is at revision 1, `notBefore`
2026-09-05T12:40:48Z, before both leaves (`gateway-client-tls` and
`iam-tls`, both 2026-09-05T12:40:52Z, both revision 1), so no CA rotation
sits between the two issuances. The leaf carries the `client auth` usage.

No other workload dials `iam`. `task` v0.7.0 and `project` v0.3.0 have no
`iam` upstream (no `IAM_*` env in the render). The four hook Jobs
(`preflight`, `bootstrap-secrets`, `admin-bootstrap-token`,
`envoy-gateway-probe`) talk to the Kubernetes API (and `preflight` to
Prometheus), never to `iam`, and none carries `app: gateway`. The
`estate-front` and `post-merge-verifier` pods are in other namespaces, and
`iam-ingress` admits only pods in `yadgar`. The NetworkPolicy is the
control (enforced per ledger 511). There is no live corroboration for this
hop (see the passive signal below). The readiness probe (`tcpSocket` on
`grpc`) and the Prometheus scrape (9090, plain HTTP) do not complete a TLS
handshake on 50052, so the mode does not touch them.

**`optional` is not a control.** Anyone can send no certificate. This step
is the first live use of `gateway-client-tls` against `iam` with
verification on: if the leaf is wrong or expired, this hop fails now. A
completed call proves only that the handshake completed: either the leaf
verified, or the gateway sent none. That the gateway sends its leaf is a
source fact, not an observation. Only `required` (B-U9.5) proves that the
leaf is on the wire.

**THE BLAST RADIUS IS EVERY AUTHENTICATED REQUEST.** `iam` is the
authentication plane. The gateway holds ONE channel to `iam`, and every
authenticated surface uses it:

- every `tools/call` (all five task tools): the gateway attests the bearer
  token through `iam.ResolveCredential` BEFORE it calls `task`;
- `POST /auth/login` and `POST /auth/enrol`;
- `/admin/create-user`, `/admin/issue-enrolment`, `/admin/set-user-admin`,
  including the bootstrap-token path.

If `iam` refuses the gateway's leaf, all of these fail for every user, at
once. The gateway's credential cache (`YADGAR_CREDENTIAL_TTL_SECONDS=30`)
hides the failure for at most 30 s per token per gateway pod; after that
there is no degraded mode. `server/discover`, `tools/list` and the gateway's
readiness probe (`tcpSocket`) do not touch `iam`, so the gateway stays
Ready and keeps answering those. Revert at once.

**Rotation.** The CA file now joins the watch set (`File::read`). A leaf
renewal rewrites `ca.crt` with the same bytes, so it does not cause a second
restart. Only a new CA changes the file. The process then drains and exits 0,
as for a leaf rotation.

**Things that change in the log, and are not faults.** The boot WARN
"`LISTEN_TLS_CLIENT_CA_FILE` names a client CA but `LISTEN_TLS_CLIENT_AUTH`
is `off` …" goes away. The `iam listening` line reads `"watching":9` (8
before: serving certificate and key, the `iam-db` CA, the client
certificate and key, the NATS password, the enrolment CA, and the shared
configuration document; the client CA is the ninth file). This is a
prediction from source, not yet observed: lifecycle v0.2.20's `client_ca()`
keeps the CA path for every mode except `off`, and its `Material` impl
watches the path when it is kept. iam v0.10.0's
`tests/assembly.rs::the_watch_set_holds_every_file_this_deployment_configured`
pins the nine files under `required`; no iam test pins the count under
`optional`.

**THE BOOT LINE CARRIES NO `client_auth` FIELD.** iam v0.10.0's
`iam listening` line logs only `addr`, `tls`, `watching` and the rotation
and drain settings. The mode is read from the Deployment env, and the log
evidence is the WARN gone plus `"watching":9`.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. iam 2/2/2 at `off`, with the CA staged; the gateway presents its
#    client leaf to iam. Read 2026-10-09: iam 2 2 2 off iam-tls.
kubectl --context kind-yadgar -n yadgar get deploy iam gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName,LEAF:.spec.template.spec.volumes[?(@.name=="client-cert")].secret.secretName'
kubectl --context kind-yadgar -n yadgar get deploy gateway \
  -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' \
  | grep -E '^IAM_|CREDENTIAL'

# 3. The CA and both leaves: one Issuer, and no CA rotation between them.
#    Certificate objects only: NAMES AND STATUS, no Secret read. Read
#    2026-10-09: CA revision 1, notBefore 2026-09-05T12:40:48Z; iam-tls and
#    gateway-client-tls `yadgar-internal-ca` (Issuer), Ready, revision 1,
#    notBefore 2026-09-05T12:40:52Z. If the CA's revision is above 1, or its
#    notBefore is later than either leaf's: STOP.
kubectl --context kind-yadgar -n yadgar get certificate yadgar-internal-ca gateway-client-tls iam-tls \
  -o custom-columns='NAME:.metadata.name,ISSUER:.spec.issuerRef.name,KIND:.spec.issuerRef.kind,READY:.status.conditions[?(@.type=="Ready")].status,NOTBEFORE:.status.notBefore,REV:.status.revision,USAGES:.spec.usages'

# 4. The boot lines. Read 2026-10-09: "watching":8 and the
#    "names a client CA but ... is `off`" WARN, on both pods.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "iam listening|names a client CA"
done

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 6. The iam and gateway call series. Read 2026-10-09: NO
#    `service="iam"` series at all, and on the gateway only
#    `server/discover`, over the whole Prometheus window (retention is
#    1 day; the oldest sample was 2026-10-08T00:40Z).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam%7Cgateway%22%2Ctool!~%22server%2Fdiscover%22%7D)'
```

**7. Optional baseline — NEEDS-MAX, operator-run, not required.** B-U8d's
after-check is one `find_tasks` through the gateway. Sent before this
merge, that request also crosses `gateway` → `iam` (attestation) while
`iam` is still at `off`: expect a new
`service="iam",tool="ResolveCredential",outcome="OK"` sample in the step-6
query. It is not a precondition. If B-U8e merges first, the first
post-merge request crosses three unverified hops (`gateway` → `iam`,
`gateway` → `task`, `task` → `task-db`), and the table under "After this
merge" still names the broken one, because attestation runs first.

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` are a cluster action (`port-forward`
opens a tunnel into the pod). A throwaway pod in namespace `yadgar` is a
cluster mutation. Neither is run by an agent. Never use a pod that carries
`app: gateway`: the edge's Service selects that label, so the pod takes real
traffic.

```bash
# Terminal 1: a tunnel to ONE iam pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name | head -1)" 15056:50052

# Terminal 2, BEFORE the merge (mode `off`): the tunnel works, and the server
# asks for no certificate. Expect CONNECTED, `ALPN protocol: h2`, and NO line
# "Acceptable client certificate CA names". If the handshake fails here, the
# tunnel is the problem, not the mode: STOP.
openssl s_client -connect 127.0.0.1:15056 -servername iam.yadgar.svc -alpn h2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|ALPN|Acceptable client certificate CA names|No client certificate CA names|alert'

# A leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u8e-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u8e-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt
```

After the merge, when `iam` is 2/2/2 at `optional` (restart the tunnel:
the old pods are gone):

```bash
# P1. No certificate → ACCEPTED. Expect "Acceptable client certificate CA
#     names" (the server now asks), a cipher, and NO alert.
openssl s_client -connect 127.0.0.1:15056 -servername iam.yadgar.svc -alpn h2 -tls1_2 </dev/null 2>&1 \
  | grep -E 'CONNECTED|Acceptable client certificate CA names|Cipher is|alert'
# P2. A leaf from the wrong anchor → REFUSED. TLS 1.2 refuses inside the
#     handshake: expect an alert ("unknown ca" or "bad certificate") and
#     "Cipher is (NONE)".
openssl s_client -connect 127.0.0.1:15056 -servername iam.yadgar.svc -alpn h2 -tls1_2 \
  -cert leaf.crt -key leaf.key </dev/null 2>&1 | grep -E 'Cipher is|alert'
# P2, TLS 1.3. The client finishes its side first, and the refusal arrives
# as an alert on the first read. Expect an alert line before the timeout.
# No alert at all means the leaf was ACCEPTED: STOP and revert.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15056 -servername iam.yadgar.svc \
  -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
```

If `-tls1_2` fails at once with "protocol version" and no other alert, the
listener accepts TLS 1.3 only. Then use the TLS 1.3 form for P1 as well.
Stop the tunnel and delete the temp directory afterwards.

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. Judge by Deployment readiness, not by the operation phase. Expect
#    iam 2/2/2 with AUTH `optional` and new pod start times; gateway
#    2/2/2, NOT rolled.
kubectl --context kind-yadgar -n yadgar get deploy iam gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (iam,gateway)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The CA file is READ and WATCHED. Expect, on both new pods,
#    "watching":9 and NO "names a client CA" WARN. (No `client_auth` field:
#    this binary does not log it.)
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "iam listening|names a client CA"
done

# 4. Unreadable: expect 0 for iam (and for all 7).
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. The serving gauge: still 2 for iam.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=count%20by%20(service%2Ckind)(yadgar_tls_certificate_not_after_seconds%7Bkind%3D%22serving%22%7D)'
```

**The hop — no passive signal.** Nothing calls `iam` on its own. The
gateway calls `iam` only to serve a user request (attestation, login,
enrolment, admin); `server/discover` and `tools/list` answer without it,
and the registry poll calls `project`. iam's own background work
(the key-identity check) is `iam` → `iam-db`, not into `iam`. Read
2026-10-09: no `yadgar_calls_total{service="iam"}` series at all in the
Prometheus window (from 2026-10-08T00:40Z). So a broken hop stays invisible
until a user sends an authenticated request, and the readiness probe
(`tcpSocket`) cannot see it either.

- **The after-check is one request, and it is mandatory (NEEDS-MAX,
  operator-run),** as soon as `iam` is 2/2/2. Read the step-6 query before
  and after it.
- **The isolating request: a bearer token that does not exist.** The
  gateway asks `iam` about the token before anything else, and `iam`
  answers an unknown token with an empty user, which the gateway turns into
  HTTP 401. So a 401 proves the `gateway` → `iam` handshake completed, and
  it touches neither `task` hop. It was built from gateway v0.10.2's source
  and has NOT been run by an agent:

```bash
curl -sS -o /dev/stderr -w '\nHTTP %{http_code}\n' https://gateway.yadgar.internal:18443/ \
  -H 'content-type: application/json' -H 'mcp-protocol-version: 2026-07-28' \
  -H "authorization: Bearer b-u8e-probe-$(date +%s%N)" -H 'x-yadgar-project: b-u8e-probe' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"find_tasks","arguments":{},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}'
```

- **Pass:** HTTP 401 with "the credential could not be verified", a NEW
  `yadgar_calls_total{service="iam",tool="ResolveCredential",outcome="OK"}`
  sample under a NEW `iam` pod name, and the gateway's
  `yadgar_calls_total{service="gateway",tool="find_tasks",outcome="UNAUTHENTICATED"}`
  one higher. A real `find_tasks` from your own client is the second
  request. Use a token the gateway has not resolved in the last 30 s: the
  gateway caches answers, refusals included, for
  `YADGAR_CREDENTIAL_TTL_SECONDS` (30 s), and a cached token never reaches
  `iam`, so it proves nothing about this hop. The curl mints a new token
  each time.
  Under `optional` a pass proves the handshake completed, not that the leaf
  was presented (see above).
- **The failure shape.** A refused leaf does NOT stop the rollout: the
  readiness probe is `tcpSocket`, so the new pods go Ready and the old pods
  are removed. A handshake that `iam` refuses never reaches `iam`'s
  handler, so `iam` counts NOTHING. The gateway logs WARN
  `attestation failed` and answers HTTP 503 with "the credential could not
  be verified". Its `yadgar_calls_total{service="gateway"}` outcome is
  `UNAVAILABLE` for any gRPC code except `UNAUTHENTICATED`; the code itself
  is not measured (`UNAVAILABLE` if refused inside the handshake, `UNKNOWN`,
  `INTERNAL` or `CANCELLED` if the TLS 1.3 alert arrives after it; neither
  lifecycle nor dial pins a TLS version). Login answers 503 "login is
  unavailable". Every authenticated request for every user fails the same
  way: revert at once.

**Which hop broke — read after one post-merge request (operator-run).** In
B-U8d's table, a gateway `attestation failed` WARN meant "gateway-local, not
this change". After B-U8e it is THIS change's failure signal, unless `iam`
itself is down. Attestation runs before `task` is called, so a request that
fails at attestation never reaches the B-U8d or B-U8a hops.

| Reading after one post-merge request (a token not resolved in the last 30 s)                                                                        | Broken hop                                           |
| --------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------- |
| bogus token: HTTP 401, new `iam` `ResolveCredential` OK on a new pod                                                                                | none, pass                                           |
| HTTP 503 "the credential could not be verified", gateway WARN `attestation failed`, NO new `service="iam"` sample, `iam` 2/2/2 Ready with endpoints | gateway→iam (B-U8e): revert B-U8e                    |
| the same 503, and a new `iam` `ResolveCredential` `UNRECORDED` sample with iam ERROR `upstream iam-db call failed`                                  | iam→iam-db (B-U8b), not B-U8e                        |
| the same 503, and `iam` is not Ready or the `iam` Service has no endpoints                                                                          | `iam` is down (the roll), not the mode: read its log |
| HTTP 200 (a real token): the request passed attestation; a tool error or a non-OK `FindTasks`                                                       | `task` or `task-db`: use B-U8d's table               |

If the first post-merge request lands in the B-U8e row within a minute of
the roll, send one more request a minute later before you revert: a gateway
channel can still be dialling an old pod's address, which shows the same 503.

If an `iam` pod does not become Ready, the rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. Read the log first: a CA
file that cannot be read or parsed refuses the boot and names the path.

The estate smoke rows C-01 (iam path) and C-10 (task path) are the card's
functional acceptance. They CANNOT run today: the estate verdict gate is red
until the settled-state gate produces a `settled-verdict` artifact (ledger
675, stage 3). Do not read a red estate run as this change.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the value, the K3 table, the gate test
and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. The revert
returns `EXPECTED_CLIENT_AUTH` to the five other servers at `optional`; it
does not touch B-U8a..d. It also restores the two "7 days" claims in the
B-U8d section to their old text; re-land that fix on its own if wanted.
`iam` rolls back to `off`: it stops asking for a certificate and drops the
CA from its watch set. Nothing is created, so nothing is left to prune.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/iam LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the only valid emergency value. Deleting the variable is a boot
refusal (ADR-0854). Revert in git afterwards.

## iam-db and project-db refuse a caller with no client certificate: `clientAuth: "required"` (B-U9, ledger 925)

**What the merge does.** It changes two values in `applications/yadgar.yaml`:
`iam-db.tls.clientAuth` and `project-db.tls.clientAuth`, each from
`"optional"` to `"required"`. `task-db`, `iam`, `task` and `project` stay at
`"optional"`. The pin stays at 0.19.1. It also tightens the client-identity
gate in `scripts/gates/test_yadgar_application.py` (see "The gate" below).

**The order differs from the plan card, on purpose.** The card's B-U9 order
is task-db → iam-db + project-db → project → task → iam. `task-db` waits:
its hop has carried no request since it went `optional`, because the only
call that crosses it is an operator `find_tasks`. `iam-db` and `project-db`
each carry steady passive traffic from their one caller, so a refused leaf
shows on its own within minutes. They are the canary.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `22dd2f5` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 2 changed: `Deployment/iam-db` and `Deployment/project-db`. In each, one env
  value moves: `LISTEN_TLS_CLIENT_AUTH` `optional` → `required`. Nothing else
  in them moves.
- The dry run names only those two Deployments (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the two values.

**What runs.** `iam-db` and `project-db` roll in the same sync, each
`maxSurge: 1 / maxUnavailable: 0`, 2 replicas. They are two independent hops:
judge each by its own signal. No other Deployment rolls. Under `required`,
`yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; iam-db v0.10.0, project-db
v0.6.0):

- keeps `LISTEN_TLS_CLIENT_CA_FILE` (`client_ca()`, `src/serve_tls.rs:419-433`:
  only `off` drops it) and reads it at boot, as under `optional`;
- calls `.client_ca_root(..).client_auth_optional(false)`
  (`src/serve_tls.rs:334-337`: the flag is true for `Optional` only);
- tonic 0.14.6 then builds `WebPkiClientVerifier::builder(roots)` WITHOUT
  `.allow_unauthenticated()` (`src/transport/server/service/tls.rs:40-44`).
  rustls makes client authentication mandatory: a caller that sends no
  certificate is refused in the handshake, and a caller that sends one has it
  verified as before;
- lifecycle's `tests/serve_tls_handshake.rs` pins the arms:
  `required_refuses_a_caller_presenting_no_certificate`,
  `required_refuses_a_leaf_under_the_wrong_anchor`,
  `required_accepts_a_valid_leaf`, `required_refuses_a_server_auth_only_leaf`,
  `required_refuses_an_expired_leaf`.

The watch set, the boot lines and readiness do not change: the CA file was
already read and watched under `optional` (`"watching":5`). These two binaries
log no `client_auth` field; the mode is read from the Deployment env.

### Why the callers present their leaves — and what is not observed

**Under `optional`, an OK call does NOT prove the caller presented its leaf.**
An `optional` server accepts a caller that sends no certificate. So an OK call
proves only that the handshake completed: either the caller's leaf verified,
or the caller sent none. The before-check below is evidence that the hop
works, not that the leaf is on the wire.

That the leaf is on the wire is a source fact plus a gate:

- `iam` v0.10.0 and `project` v0.3.0 dial through `upstream::connect`
  (iam `src/boot.rs:283`, project `src/main.rs:175`). With TLS on, that is
  `yadgar_dial::connect_tls(host, port, &tls.options())`
  (`src/upstream.rs:333`), and `options()` adds `.identity(cert, key)` when
  both `*_TLS_CLIENT_*_FILE` are set (`src/upstream.rs:303-311`).
- yadgar-dial v0.2.14 `TlsOptions::prepare` reads both files at boot
  (`src/tls.rs:187`, `:193`) and hands them to tonic as `Identity::from_pem`
  (`:199`). A missing file refuses the boot, naming the path.
- tonic 0.14.6 turns an identity into rustls `with_client_auth_cert`
  (`src/transport/channel/service/tls.rs:114`). That installs
  `SingleCertAndKey`, whose `resolve` ignores the server's CA hints and always
  returns the certificate (rustls 0.23.45 `src/crypto/signer.rs:110-121`). So
  when a server asks, this client always sends its leaf.
- `test_every_caller_presents_its_own_leaf_on_every_hop` (argocd#76, ledger 1396) pins the render side: each `*_TLS_CLIENT_*_FILE` names a file a
  read-only volume projects from the caller's own leaf, issued by
  `Issuer/yadgar-internal-ca` with `client auth`.

`required` is the FIRST observation of presentation: from the roll on, an OK
call on a new pod can only follow a verified leaf.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. All six servers 2/2/2 at `optional`.
#    Read 2026-10-09 05:53 UTC: all six 2 2 2 optional, each CA from its own -tls.
kubectl --context kind-yadgar -n yadgar get deploy iam-db project-db iam project task-db task \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName'

# 3. The passive calls under `optional`, per pod. Read 2026-10-09 05:53 UTC,
#    on the pods started 01:20 UTC (B-U8b's roll):
#    iam-db GetKeyIdentity OK 3.0/min and SetKeyIdentity FAILED_PRECONDITION
#    3.0/min (30 min rate; ~640 OK over 4 h across both pods);
#    project-db ListProjects OK 2.0/min (~480 OK over 4 h across both pods);
#    project ListProjects OK 1.95/min; no non-OK outcome on project-db or project.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam-db%7Cproject-db%7Cproject%22%7D)'

# 4. iam's key-identity line. Read 2026-10-09: an ERROR "the key identity is
#    UNVERIFIED and no retry will mend it" every ~5 min on both iam pods, reason
#    "FAILED_PRECONDITION: the store holds rows and no marker".
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  kubectl --context kind-yadgar -n yadgar logs --since=15m "$p" | grep -E 'key identity' | tail -1
done

# 5. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
```

### After this merge — read-only

**THE ROLL LOOKS GREEN EVEN IF A HOP IS BROKEN.** Both readiness probes are
`tcpSocket`, and both callers dial lazily. So a server that refuses its
caller's leaf is still Ready, the Deployment is still 2/2/2, and `yadgar` is
still Synced/Healthy. 2/2/2 is necessary, not sufficient. The go/no-go signal
is OK calls under the NEW pod names, on BOTH servers, growing across two reads
at least 5 minutes apart. Read them the same day: Prometheus keeps 1 day.

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. iam-db and project-db each 2/2/2 with AUTH `required` and new pod start
#    times; the other four at `optional`, NOT rolled.
kubectl --context kind-yadgar -n yadgar get deploy iam-db project-db iam project task-db task \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (iam-db,project-db)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The boot lines: "watching":5 on each of the four new pods, unchanged.
for d in iam-db project-db; do
  for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=$d -o name); do
    kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E "$d listening"
  done
done

# 4. Unreadable: expect 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. THE GO/NO-GO. Run twice, at least 5 minutes apart. Expect, under the NEW
#    pod names: iam-db GetKeyIdentity OK growing, and project-db ListProjects
#    OK growing; project ListProjects with no non-OK outcome.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22iam-db%7Cproject-db%7Cproject%22%7D)'
```

**The discriminator, per hop.** A refused handshake never reaches the
server's handler, so the server counts NOTHING for it: the failure shows on
the caller's side, and as an absence on the server's.

- **`iam` → `iam-db`.** Healthy: `GetKeyIdentity` OK under the new `iam-db`
  pods, growing, and `iam`'s key-identity line unchanged (the ERROR with
  reason `FAILED_PRECONDITION: the store holds rows and no marker`, every
  ~300 s). Refused leaf: the new `iam-db` pods count no calls, and `iam`'s
  key-identity line changes AT ONCE to a WARN "the key identity is not yet
  verified; retrying", with reason "the twin did not answer". The source:
  a transport error on `GetKeyIdentity` goes to `Unverified::of_status`, whose
  catch-all arm is that reason with `permanent: false`
  (iam v0.10.0 `src/key_identity/mod.rs:332-350`), and a changed reason is
  reported without waiting (`report`, `:256-290`). The key-identity loop is
  the passive signal. It is itself a standing defect: if the marker is fixed
  first, this hop has no passive traffic.

  ```bash
  for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
    kubectl --context kind-yadgar -n yadgar logs --since=15m "$p" \
      | grep -E 'key identity|upstream iam-db call failed' | tail -3
  done
  ```

- **`project` → `project-db`.** Healthy: `ListProjects` OK under the new
  `project-db` pods, about 1:1 with `project`'s `ListProjects`. Refused leaf:
  the new `project-db` pods count no calls; `project`'s `ListProjects` counts
  a non-OK outcome (the `project-db` error passes through,
  project v0.3.0 `src/service.rs:230`; `UNAVAILABLE` is likely, not measured);
  each gateway pod logs a WARN "the project registry could not be refreshed;
  the previously loaded set stays in force" every 60 s
  (gateway v0.10.2 `src/project/registry.rs:319-324`).

  ```bash
  for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
    kubectl --context kind-yadgar -n yadgar logs --since=10m "$p" | grep -E 'project registry' | tail -2
  done
  ```

- `yadgar_gateway_project_registry_loaded` does NOT prove the
  `project-db` hop (ledger 1395): it means "ever loaded", and the gateway does
  not roll here.
- The estate smoke rows C-01 (iam path) and C-10 (task path) CANNOT run today:
  the estate verdict gate is red until ledger 675, stage 3. Do not read a red
  estate run as this change.

**Blast radius, stated plainly.**

- **`iam-db` refusing `iam`'s leaf = every login 503s.** `iam`'s `Login`
  calls `iam-db` (`src/service/login.rs:94`), and a failed call logs ERROR
  "upstream iam-db call failed" and returns its code (`src/service.rs:439-442`).
  The gateway logs WARN "login refused or failed" and answers 503 for every
  code but `UNAUTHENTICATED` (gateway `src/http/auth.rs:150-158`,
  `src/http/answer.rs:80-89`). Bearer-token requests follow within the
  credential-cache TTL (`YADGAR_CREDENTIAL_TTL_SECONDS=30` live): a cache miss
  calls `iam`'s `ResolveCredential`, which calls `iam-db`
  (`src/service/credential.rs:100-102`), and the gateway answers that failure
  503 (`src/attest/resolve.rs:132-138`). So within about 30 s every
  authenticated request 503s too.
- **`project-db` refusing `project`'s leaf = no request fails, and almost
  nothing shows.** The gateway runs `YADGAR_PROJECT_VALIDATION_MODE=counting`,
  which refuses no caller (`src/project.rs:353-366`). Existing gateway pods
  keep their loaded set and log the WARN above. A gateway pod that starts while
  the hop is broken (a restart, or a KEDA scale-up) never loads: it logs an
  ERROR "the project registry has NEVER loaded" and counts every claim as
  `PROJECT_REGISTRY_UNAVAILABLE`, still serving it. A project registered
  meanwhile is unknown to the gateways. The only loud signal is the call
  counter, so read it.

If a pod of either server does not become Ready, its rollout stops behind
`maxUnavailable: 0` and its old pods keep serving. A `required` boot reads the
same files as `optional`, so this is not expected.

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` or `grpcurl` are a cluster action
(`port-forward` opens a tunnel into the pod). Neither is run by an agent. The
probe reads no Secret: `-insecure` skips server verification, and the foreign
leaf is made on the spot.

```bash
# Terminal 1 and 2: a tunnel to ONE NEW pod of each server. Leave both running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam-db -o name | head -1)" 15052:50051
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=project-db -o name | head -1)" 15053:50051

# Terminal 3: a leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u9-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u9-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt

for t in 15052:iam-db 15053:project-db; do
  port=${t%%:*}; name=${t#*:}.yadgar.svc
  echo "== $name"
  # P1. NO certificate → REFUSED. Under TLS 1.3 the client finishes its side
  #     first and can print a cipher; the refusal arrives as an alert on the
  #     first read ("certificate required"). So keep the session open and read.
  #     No alert at all means the server ACCEPTED it: STOP and revert.
  (sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:$port -servername $name \
    -alpn h2 -tls1_3 -ign_eof 2>&1 | grep -E 'Acceptable client certificate CA names|alert|Cipher is'
  # P2. A leaf from the wrong anchor → REFUSED. Expect the alert "unknown ca"
  #     or "bad certificate". That alert is also the proof that openssl SENT
  #     the leaf. If P2 shows "certificate required" instead, no certificate
  #     went out: P2 is INCONCLUSIVE and is not a wrong-anchor refusal. Check
  #     that openssl loaded leaf.crt and leaf.key, then run P2 again.
  (sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:$port -servername $name \
    -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
done
```

**At the request, not only at the handshake.** A real gRPC call with no
certificate must FAIL with a transport error, not an application answer. Both
calls are reads. Run from a clone of yadgarhq/proto:

```bash
grpcurl -insecure -authority iam-db.yadgar.svc -import-path . -proto yadgar/iamdb/v1/iamdb.proto \
  -d '{}' 127.0.0.1:15052 yadgar.iamdb.v1.IamDbService/GetKeyIdentity
grpcurl -insecure -authority project-db.yadgar.svc -import-path . -proto yadgar/project/v1/project.proto \
  -d '{}' 127.0.0.1:15053 yadgar.project.v1.ProjectDbService/ListProjects
```

Expect both to fail with a TLS error that names `certificate required`, and
NO gRPC status from the server. A gRPC status such as `INVALID_ARGUMENT` means
the handshake was ACCEPTED: STOP and revert. Stop both tunnels and delete the
temp directory afterwards.

**Positive control: through the gateway, not direct.** Since A0 (argocd#131),
iam-db admits only `iam-caller` on every RPC. A direct grpcurl call with any
other module leaf answers `PermissionDenied`, so it is not a positive control
(ADR-0972 (1)). The positive control is a login and a `whoami` through the
gateway (ADR-0959):

```bash
# NEEDS-MAX, operator-run. Needs the live kind-yadgar gateway edge only (no
# kubectl). The password is read without echo. The token stays in a shell
# variable, goes to the next call in a curl config, and is unset at the end.
G='https://gateway.yadgar.internal:18443'
read -rs -p 'claude-probe password: ' PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(P="$PW" jq -nc '{username:"claude-probe",password:env.P,label:"host-curl"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                       # expect 200
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
curl -sS --max-time 20 -w '%{stderr}whoami HTTP %{http_code}\n' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  "$G/auth/whoami" | jq -c '{user_id, account_segment}'    # expect 200 and the user
unset TOKEN
```

Expect login HTTP 200, then whoami HTTP 200 with the probe user's `user_id`
and `account_segment`. The login is fresh, so its token is new to the gateway's cache and
`whoami` calls `ResolveCredential`. The pair runs iam → iam-db
`GetPasswordHash`, `CreateCredential` and `ResolveCredential` through
`iam-caller`. A green login does not prove iam's key-identity check passed:
iam serves before that check answers (ADR-0764). Read `GetKeyIdentity` OK on
iam-db in the after-check. Any other answer (401 mistyped password, 429 rate
limit, 503 outage, or a refused hop): STOP and read the refusal counters
before concluding.

This pair covers iam-db only. project-db (15053) has no caller gate, so the
gateway pair does not reach it. Its positive control is the callers' own OK
traffic in the after-check.

**grpcurl CANNOT probe the wrong anchor (ledger 1400).** An earlier version
of this section also ran both calls with `-cert leaf.crt -key leaf.key` and
called them the foreign-leaf probe. They are not. grpcurl is Go, and Go's
`crypto/tls` client sends a certificate only if the server's
CertificateRequest names a CA that issued it (`getClientCertificate` and
`CertificateRequestInfo.SupportsCertificate`; when nothing matches, it sends
an empty certificate). These servers name their one CA: rustls 0.23.45
`WebPkiClientVerifier::builder` fills `root_hint_subjects` from the roots
(`src/webpki/client_verifier.rs:44`), and tonic 0.14.6 does not clear them.
The foreign leaf is never named, so grpcurl withholds it, and the `-cert`
call is a second no-certificate call. The wrong-anchor refusal is proven by
`openssl s_client` P2 only. (The callers are rustls, and rustls
`SingleCertAndKey` sends its certificate whatever the hints say.)

### The gate

Three changes to `scripts/gates/test_yadgar_application.py`, from the review
of argocd#76:

- `client_identity_failures` names a missing caller Deployment as
  `<caller>: Deployment` instead of raising `KeyError`.
- The comment no longer says the backend callers are "pinned for shape" only.
  All four callers were read at the 0.19.1 parent's pins, and each refuses its
  boot on a missing leaf file.
- `rendered_client_hops` reads every non-`LISTEN_` `*_TLS_ENABLED` env NAME in
  every container, init container and ephemeral container of the render, hooks
  included. That set must equal `CLIENT_HOPS`, and a rendered hop the map
  does not name is a failure.

### Rollback — a revert

The revert target is `optional`, not `off`.

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the two values, the K3 table, the gate
test and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. Both
servers roll back to `optional`: they ask for a certificate, verify any they
get, and accept a caller that sends none. The revert also takes out the three
gate changes above; re-land them on their own if wanted. One hop alone cannot
be reverted with `git revert`; for that, write a new PR that sets one value
back to `"optional"`, with its own K3 line and map entry.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then, for the failing server or both:

```bash
kubectl --context kind-yadgar -n yadgar set env deployment/iam-db LISTEN_TLS_CLIENT_AUTH=off
kubectl --context kind-yadgar -n yadgar set env deployment/project-db LISTEN_TLS_CLIENT_AUTH=off
```

`off` is the emergency value (ADR-0854): it stops asking for a certificate at
all. Deleting the variable is a boot refusal. Revert in git afterwards.

## project refuses a caller with no client certificate: `clientAuth: "required"` (B-U9, ledger 925)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`project.tls.clientAuth`, from `"optional"` to `"required"`. `iam-db` and
`project-db` are already at `"required"` (argocd#77). `task-db`, `task` and
`iam` stay at `"optional"`. The pin stays at 0.19.1.

**The order.** The card's B-U9 order is task-db → iam-db + project-db →
project → task → iam. `task-db` still waits: its hop has carried no request
since it went `optional`, because the only call that crosses it is an
operator `find_tasks`. It moves when an operator `find_tasks` proves the
`task` → `task-db` hop. `project` is the next hop with passive traffic: each
gateway pod polls the project registry every 60 s, and each poll is one
`ListProjects` call on `project` (about 2/min in total). This is the FIRST
hop where the gateway's `gateway-client-tls` leaf is required.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 at base `0638418` with helm 3.18.4 and 4.3.0
(byte-identical renders), and with a server-side dry run against
`kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/project`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `optional` → `required`. Nothing else in it moves.
- The dry run names only `Deployment/project` (the env value and
  `generation`). It admits all 77 tracked objects and all 13 hooks. The
  `yadgar` Application CR diff is the one value.

**What runs.** `project` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2
replicas. No other Deployment rolls; the gateway does NOT roll. Under
`required`, `yadgar_lifecycle::serve_tls` (lifecycle v0.2.20; project v0.3.0)
keeps and reads `LISTEN_TLS_CLIENT_CA_FILE` as under `optional`
(`src/serve_tls.rs:419-433`), and calls
`.client_ca_root(..).client_auth_optional(false)` (`:334-337`). tonic 0.14.6
then builds `WebPkiClientVerifier::builder(roots)` WITHOUT
`.allow_unauthenticated()` (`src/transport/server/service/tls.rs:40-44`): a
caller that sends no certificate is refused in the handshake. The watch set,
the boot line (`"watching":7`) and readiness do not change. project v0.3.0
logs no `client_auth` field; the mode is read from the Deployment env.

### Why the gateway presents its leaf — and what is not observed

Under `optional`, an OK call proves only that the handshake completed: the
gateway's leaf verified, OR the gateway sent none. So the registry traffic
since B-U8c is evidence that the hop works, not that the leaf is on the wire.
That the leaf is on the wire is a source fact plus a gate:

- gateway v0.10.2 reads the `PROJECT` prefix through `UpstreamTls::from_env`
  (`src/boot/wiring.rs:195`) and dials through `upstream::connect_project`
  (`src/boot/wiring.rs:469`), which is
  `yadgar_dial::connect_tls(host, port, &tls.options())`
  (`src/upstream.rs:164-174`). `options()` adds `.identity(cert, key)` when
  both `PROJECT_TLS_CLIENT_*_FILE` are set (`src/upstream/tls.rs:346-356`).
- yadgar-dial v0.2.14 `TlsOptions::prepare` reads both files at boot
  (`src/tls.rs:187`, `:193`) and hands them to tonic as `Identity::from_pem`
  (`:199`). A missing file refuses the boot, naming the path.
- tonic 0.14.6 turns the identity into rustls `with_client_auth_cert`
  (`src/transport/channel/service/tls.rs:114`), which installs
  `SingleCertAndKey`. Its `resolve` ignores the server's CA hints and always
  returns the certificate (rustls 0.23.45 `src/crypto/signer.rs:110-121`).
  The gateway's lock carries the same tonic, rustls and dial as the backend
  callers.
- `test_every_caller_presents_its_own_leaf_on_every_hop` (argocd#76, ledger 1396) pins the render side: `PROJECT_TLS_CLIENT_{CERT,KEY}_FILE` name files
  that a read-only volume projects from `gateway-client-tls`, issued by
  `Issuer/yadgar-internal-ca` with `client auth`. Live env, read 2026-10-09:
  `/var/run/secrets/client-cert/client.{crt,key}`.

**The gateway's calls to `project`.** Exactly two RPCs, and only one runs:

- `ListProjects`, the registry poll (gateway v0.10.2
  `src/project/registry.rs:342`), every
  `YADGAR_PROJECT_REGISTRY_POLL_SECONDS` (60, live).
- `ResolveProject` (`src/project/remediate.rs:140`) runs ONLY under
  `enforcing`. Live mode is `YADGAR_PROJECT_VALIDATION_MODE=counting`, and in
  counting mode nothing is dialled: the refusal is counted and the call is
  served (`src/project.rs:356-372`).

No other workload dials `project` (B-U8c, `project-ingress` admits
`app: gateway` only).

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. project 2/2/2 at `optional`; iam-db and project-db at `required`; the
#    other three at `optional`. Read 2026-10-09 06:33 UTC: exactly that.
kubectl --context kind-yadgar -n yadgar get deploy project iam-db project-db iam task-db task gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value,CA:.spec.template.spec.volumes[?(@.name=="client-ca")].secret.secretName'

# 3. The passive calls, per pod. Read 2026-10-09 06:33 UTC, on the project
#    pods started 02:00 UTC (B-U8c's roll): project ListProjects OK 273 and
#    271 (1.95/min, 30 min rate); project-db ListProjects OK 1.87/min; no
#    non-OK outcome on either.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22project%7Cproject-db%22%7D)'

# 4. The boot lines. Read 2026-10-09: "watching":7 on both project pods.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E 'project listening'
done

# 5. The gateway's registry refresh. Read 2026-10-09: on both gateway pods
#    (started 2026-10-08 20:15 UTC), one "is loaded" INFO at boot and 0
#    "could not be refreshed" WARN lines since.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -c 'could not be refreshed'
done

# 6. Unreadable: 0 for all 7. Read 2026-10-09: 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
```

### After this merge — read-only

**THE ROLL LOOKS GREEN EVEN IF THE HOP IS BROKEN.** The readiness probe is
`tcpSocket`, and the gateway dials lazily. So a `project` that refuses the
gateway's leaf is still Ready, the Deployment is still 2/2/2, and `yadgar` is
still Synced/Healthy. 2/2/2 is necessary, not sufficient. The go/no-go signal
is `ListProjects` OK under the NEW `project` pod names, growing across two
reads at least 5 minutes apart. Read them the same day: Prometheus keeps 1
day.

```bash
# 1. yadgar Synced/Healthy at 0.19.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. project 2/2/2 with AUTH `required` and new pod start times; gateway
#    2/2/2, NOT rolled; the other five servers unchanged.
kubectl --context kind-yadgar -n yadgar get deploy project iam-db project-db iam task-db task gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (project,gateway)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The boot lines: "watching":7 on both new pods, unchanged.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E 'project listening'
done

# 4. Unreadable: expect 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'

# 5. THE GO/NO-GO. Run twice, at least 5 minutes apart. Expect, under the NEW
#    project pod names, ListProjects OK growing (about 1/min on each pod), and
#    project-db ListProjects OK growing about 1:1 with it.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22project%7Cproject-db%22%7D)'

# 6. The gateway's registry refresh. Expect no "could not be refreshed" WARN
#    after the roll window. One transient WARN inside the roll window is not
#    a no-go: the go/no-go is the counter growth in step 5 plus the WARN's
#    `error` text (see the discriminator below).
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs --since=15m "$p" | grep -E 'project registry' | tail -2
done

# 7. The gateway tracks the NEW project pods (ledger 1401, dial#29). Expect, on BOTH
#    gateway pods, an "endpoint added" for host project naming each new project pod IP.
kubectl --context kind-yadgar -n yadgar get pod -l app=project -o custom-columns=N:.metadata.name,IP:.status.podIP
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=gateway -o name); do
  kubectl --context kind-yadgar -n yadgar logs --since=30m "$p" | grep 'yadgar_dial::resolve' | grep '"host":"project"' | tail -4
done
```

**The discriminator.** A refused handshake never reaches the server's
handler, so the server counts NOTHING for it. The failure shows on the
gateway's side, and as an absence on the server's.

- **Healthy:** `ListProjects` OK under the new `project` pods, growing; the
  same on `project-db`; 0 "could not be refreshed" WARN lines.
- **Refused leaf:** the new `project` pods count no calls, and `project-db`
  stops counting too (`project` calls `project-db` only for the gateway's
  poll). Each gateway pod logs the WARN "the project registry could not be
  refreshed; the previously loaded set stays in force" every 60 s (gateway
  v0.10.2 `src/project/registry.rs:319-324`). A gateway pod that starts
  meanwhile (a restart, or a KEDA scale-up) never loads: it logs the ERROR
  "the project registry has NEVER loaded" (`:311-317`).
- **Stale endpoints (ledger 1401), NOT a refused leaf:** the same absence and the same WARN, but the gateway's latest `endpoint added` for host `project` is missing a new pod IP, or the WARN's `error` reads `tcp connect error` or `did not answer within 5s`. A refused leaf shows the new IPs added and an `error` naming the TLS alert. Do not revert and do not stop the train on a stale-endpoint signature; it is dial#29 (fixed in dial v0.2.17, not yet in gateway).
- `project-db` stalled while `project` still counts OK is NOT this change: that
  is the `project` → `project-db` hop (argocd#77).
- `yadgar_gateway_project_registry_loaded` does NOT prove this hop (ledger
  1395): it means "ever loaded", and the gateway does not roll here.
- The estate smoke rows C-01 and C-10 CANNOT run today: the estate verdict
  gate is red until ledger 675, stage 3. Do not read a red estate run as this
  change.

**Blast radius, stated plainly.**

- **`project` refusing the gateway's leaf = no request fails, and almost
  nothing shows.** The gateway runs `counting` mode, which refuses no caller
  and dials nothing per request (`src/project.rs:356-372`). Existing gateway
  pods keep their loaded set and log the WARN above. A gateway pod that starts
  meanwhile never loads and counts every claim as
  `PROJECT_REGISTRY_UNAVAILABLE`, still serving it. A project registered
  meanwhile is unknown to the gateways. Under `enforcing` (not live) the same
  fault would be a 503 per scoped call. The only loud signal is the call
  counter, so read it.
- **A refusal here predicts the next two steps.** `task` (B-U9.4) and `iam`
  (B-U9.5) have the same caller presenting the same `gateway-client-tls`. If
  `project` refuses it, stop the train: under `required` on `iam`, every
  login would 503.

If a `project` pod does not become Ready, the rollout stops behind
`maxUnavailable: 0` and the old pods keep serving. A `required` boot reads the
same files as `optional`, so this is not expected.

### Live refusal probe — NEEDS-MAX, operator-run

A port-forward and a local `openssl` or `grpcurl` are a cluster action
(`port-forward` opens a tunnel into the pod). Neither is run by an agent. A
throwaway pod in namespace `yadgar` is a cluster mutation; never use a pod
that carries `app: gateway`, because the edge's Service selects that label and
the pod takes real traffic. The probe reads no Secret: `-insecure` skips
server verification, and the foreign leaf is made on the spot.

```bash
# Terminal 1: a tunnel to ONE NEW project pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=project -o name | head -1)" 15054:50052

# Terminal 2: a leaf from a CA made on the spot (the "wrong anchor"). Local files only.
cd "$(mktemp -d)"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj '/CN=b-u9-project-probe-foreign-ca' -keyout ca.key -out ca.crt
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj '/CN=b-u9-project-probe-leaf' -keyout leaf.key -out leaf.csr
printf 'keyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > leaf.ext
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 1 \
  -extfile leaf.ext -out leaf.crt

# P1. NO certificate → REFUSED. Under TLS 1.3 the client finishes its side
#     first and can print a cipher; the refusal arrives as an alert on the
#     first read ("certificate required"). So keep the session open and read.
#     No alert at all means the server ACCEPTED it: STOP and revert.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc \
  -alpn h2 -tls1_3 -ign_eof 2>&1 | grep -E 'Acceptable client certificate CA names|alert|Cipher is'
# P2. A leaf from the wrong anchor → REFUSED. Expect the alert "unknown ca"
#     or "bad certificate". That alert is also the proof that openssl SENT
#     the leaf. If P2 shows "certificate required" instead, no certificate
#     went out: P2 is INCONCLUSIVE and is not a wrong-anchor refusal. Check
#     that openssl loaded leaf.crt and leaf.key, then run P2 again.
(sleep 3) | timeout 8 openssl s_client -connect 127.0.0.1:15054 -servername project.yadgar.svc \
  -alpn h2 -tls1_3 -cert leaf.crt -key leaf.key -ign_eof 2>&1 | grep -E 'alert|Cipher is'
```

**At the request, not only at the handshake.** A real gRPC call with no
certificate must FAIL with a transport error, not an application answer. The
call is a read. Run from a clone of yadgarhq/proto:

```bash
grpcurl -insecure -authority project.yadgar.svc -import-path . -proto yadgar/project/v1/project.proto \
  -d '{}' 127.0.0.1:15054 yadgar.project.v1.ProjectService/ListProjects
```

Expect a TLS error that names `certificate required`, and NO gRPC status from
the server. A gRPC status, or a project list, means the handshake was
ACCEPTED: STOP and revert. Do NOT add `-cert leaf.crt` to prove the wrong
anchor: grpcurl's Go `crypto/tls` withholds a certificate that no CA in the
server's request names, so that call sends no certificate either (ledger 1400,
see the iam-db and project-db section above). The wrong anchor is proven by
P2 only. The positive control is the gateway's own OK traffic in the
after-check. Stop the tunnel and delete the temp directory afterwards.

### Rollback — a revert

The revert target is `optional`, not `off`.

If `yadgar`'s operation is still Running or retrying, end it first:

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.status.operationState.phase} {.status.operationState.syncResult.revision}{"\n"}'
```

NEEDS-MAX: `argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A
revert does not interrupt an operation already running (see "The yadgar pin
moves to parent chart 0.13.13", Rollback).

Then revert the WHOLE merge commit: the value, the K3 table, the gate map
and this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. `project`
rolls back to `optional`: it asks for a certificate, verifies any it gets,
and accepts a caller that sends none. `iam-db` and `project-db` stay at
`required`. The revert also takes out the ledger 1400 wording fix in the
iam-db and project-db section above; re-land it on its own if wanted.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/project LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the emergency value (ADR-0854): it stops asking for a certificate at
all. Deleting the variable is a boot refusal. Revert in git afterwards.

### Pre-written revert body

Title: `revert: project goes back to clientAuth "optional" (B-U9 rollback)`.
Use this body for the whole-commit revert. Fill in the observed failure under
`## Why`, and validate it with the actions `pr_body.py` before the push.

```text
## What

This PR reverts the B-U9 (project) merge as one commit. `project.tls.clientAuth` goes back from `"required"` to `"optional"`. The K3 table, `EXPECTED_CLIENT_AUTH`, the comments and the `MIGRATION_NOTES.md` changes revert with it, including the ledger 1400 wording fix in the iam-db and project-db section. `iam-db` and `project-db` stay at `"required"`. `task-db`, `task` and `iam` stay at `"optional"`.

**Merging rolls `Deployment/project` on kind-yadgar.**

## Why

<!-- FILL IN: the observed failure, e.g. "the new project pods count no ListProjects calls and each gateway pod logs 'the project registry could not be refreshed' every 60 s". -->

The rollback target is `optional`, not `off`: under `optional` the server still verifies any leaf it gets, and accepts a caller that sends none, so the gateway's registry poll resumes.

## Changelog

- revert: project goes back to clientAuth "optional" (B-U9 project rollback, ledger 925)

## Verification

- If `yadgar`'s operation was still Running or retrying, `argocd app terminate-op yadgar` ran first (NEEDS-MAX).
- After the sync: project 2/2/2 with `LISTEN_TLS_CLIENT_AUTH` `optional` and new pod start times; gateway not rolled.
- `yadgar_calls_total` shows `ListProjects` OK on the new project pods, and on project-db, growing across two reads 5 minutes apart.
- No new gateway WARN "the project registry could not be refreshed" after the roll.

## Risk

Low: this restores the state measured before B-U9 (project). The ledger 1400 wording fix also reverts; re-land it on its own if wanted. Do not continue to B-U9.4 (task) or B-U9.5 (iam) until the reason the gateway leaf was refused is known: both have the same caller and leaf.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

## The yadgar pin moves to parent chart 0.23.1, with the NATS and valkey TLS keys stated off (PB-3, ledger 925)

**What the merge does.** It moves `applications/yadgar.yaml`'s
`targetRevision` from 0.19.1 to 0.23.1. It moves `scripts/chart_pin.json` to
`v0.23.1` / `0.2.1`, and the five platform-sourced operator Applications
(`cert-manager`, `envoy-gateway`, `keda`, `mariadb-operator`, `prometheus`)
from `platform` 0.1.36 to 0.2.1. It adds the TLS keys that the new pin
requires with no default, each at today's posture (K-9):

- `platform.nats.tls: { enabled: false, clientAuth: "off" }` (B-N2).
- `platform.valkey.tls: { enabled: false, clientAuth: "off", plaintext: true }` (B-V2).
- `gateway.nats.tls.enabled: false` and `gateway.valkey.tls.enabled: false` (B-N3, B-V3).
- `iam.nats.tls.enabled: false` (B-N3).

Without them, parent 0.23.1 refuses the render at the schema
(`gateway: valkey.tls: enabled is required`, `gateway: nats.tls: enabled is
required`, `iam: nats.tls: enabled is required`), and `platform` refuses
`nats.create` and `valkey.create` with no TLS keys.

Parent 0.23.1 moves gateway 0.10.2 → 0.12.0, iam 0.10.0 → 0.11.0, task
0.7.0 → 0.7.1, project 0.3.0 → 0.3.1 and platform 0.1.36 → 0.2.1. The
`-db` charts and config do not move.

Measured 2026-10-09 with helm 3.18.4 and a server-side dry run against
`kind-yadgar`:

- `yadgar`: 90 → 90 objects. 0 added. 0 removed. 6 changed. The
  `nats-tls` and `valkey-tls` Certificates already exist (added at 0.13.13).
- `gateway`, `iam`, `task`, `project`: a new image. gateway also gains
  `NATS_TLS_ENABLED=0` and `VALKEY_TLS_ENABLED=0`; iam gains
  `NATS_TLS_ENABLED=0`. No CA or certificate env, volume or mount.
- `valkey`: the unix-socket args, an `emptyDir` at `/run/valkey`, a
  socket-based readiness, and a socket-based exec liveness in place of
  `tcpSocket`. The cleartext port 6379 stays.
- `StatefulSet/nats`: a `checksum/config` pod annotation. `ConfigMap/nats-config`
  does not change.
- The hook Jobs and every other object are byte-identical.
- The five operator Applications render byte-identically at 0.2.1, CRDs
  included. Only their `targetRevision` changes.
- The dry run names the same six objects. It admits all 77 tracked objects
  and all 13 hooks. The six Application CRs are `configured (server dry run)`.

**What runs.** gateway, iam, task and project roll (`maxSurge: 1 /
maxUnavailable: 0`). nats rolls once, for the annotation: one replica, so the
broker is down for the roll. An invalidation published in that gap is lost,
and gateway's credential cache TTL bounds the stale answer. valkey is
`Recreate`: the cache empties, and the gateway's rate limiter degrades
(`yadgar_gateway_rate_limit_degraded_total` rises) until valkey is Ready. No
migration runs: no `-db` chart moves.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.19.1; the five operators at 0.1.36.
kubectl --context kind-yadgar -n argocd get application yadgar cert-manager envoy-gateway keda mariadb-operator prometheus \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase

# 2. Read 2026-10-09: gateway, iam, task, project 2/2/2; valkey 1/1/1; nats 1/1.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task project valkey \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas
kubectl --context kind-yadgar -n yadgar get sts nats

# 3. Read 2026-10-09: invalidation consuming 1 and registry 1 on both gateway
#    pods; unreadable 0 for all 7; no degraded series.
for query in yadgar_gateway_invalidation_consuming yadgar_gateway_project_registry_loaded \
  'sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)' \
  'sum%20by%20(pod)(yadgar_gateway_rate_limit_degraded_total)'; do
  kubectl --context kind-yadgar get --raw \
    "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=$query"; echo
done
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.23.1; the five operators Synced/Healthy at 0.2.1
#    with no new operation (byte-identical render).
kubectl --context kind-yadgar -n argocd get application yadgar cert-manager envoy-gateway keda mariadb-operator prometheus \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase

# 2. Judge by readiness, not by the operation phase. Expect the counts in "Before" 2.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam task project valkey \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas
kubectl --context kind-yadgar -n yadgar get sts nats

# 3. The off switches are live: expect `0 0` on gateway and `0` on iam.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam \
  -o custom-columns='NAME:.metadata.name,NATS:.spec.template.spec.containers[0].env[?(@.name=="NATS_TLS_ENABLED")].value,VALKEY:.spec.template.spec.containers[0].env[?(@.name=="VALKEY_TLS_ENABLED")].value'

# 4. The queries in "Before" 3: consuming 1 and registry 1 on both new gateway
#    pods; unreadable 0; the degraded counter stops rising once valkey is Ready.
```

Each gateway and iam pod logs that its NATS (and gateway's valkey) hop is
dialled in cleartext only if a CA or client file is also set; none renders,
so expect no such WARN.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar` against kind-yadgar's Argo CD. v3.1.8's
Application CRD has no `syncPolicy.retry.refresh`, so a revert does not
interrupt a running operation.

Then revert the merge. `yadgar` syncs 0.19.1: the four images go back, and
the added env, args, probe and volume lines are in each object's
last-applied configuration, so the client-side apply removes them. valkey
rolls again (`Recreate`, the cache empties again) and nats rolls again (the
annotation goes). The five operator Applications go back to 0.1.36 with a
byte-identical render. This merge creates no object, so nothing is left to
prune, and no migration ran.

## task-db refuses a caller with no client certificate: `clientAuth: "required"` (B-U9, ledger 925, ledger 1406)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`task-db.tls.clientAuth`, from `"optional"` to `"required"`. `iam-db`,
`project-db` (argocd#77) and `project` (argocd#78) are already at
`"required"`. `task` and `iam` stay at `"optional"`. The pin stays at 0.23.1
(PB-3, argocd#79).

**The order (ADR-0884).** The card's order put `task-db` first. It waited
because its hop has no passive traffic: the only call that crosses it is an
operator `find_tasks` through the gateway. That evidence now exists. On the
`task` pods of task v0.7.0 (`task-777f84b5f9-*`), `FindTasks` OK counted 4
and 1, and `task-db` `ListTasks` OK counted 4 and 1 on its two pods
(`task-db-8689dd6dc-*`, started 2026-10-09 00:52 UTC, still live). The last
`task-db` counter change was 2026-10-09 19:44 UTC. Ledger 1406's precondition
holds: PB-3 is live (gateway 0.12.0 on dial v0.2.17).

**The evidence was taken on the PREVIOUS `task` image.** PB-3 rolled `task`
to v0.7.1 at 2026-10-09 22:05 UTC. Since then the new pods
(`task-d4fc9b65b-*`) have counted NO call, so no request has crossed this hop
from the live caller. The leaf and the presenting code did not change:

- `Certificate/task-client-tls`: revision 1, not-before 2026-09-05 12:40 UTC,
  issuer `yadgar-internal-ca`. It was not reissued after the OK calls.
- task v0.7.0 → v0.7.1 changes `Cargo.toml` / `Cargo.lock` only: dial v0.2.14
  → v0.2.17. dial's diff does not touch `src/tls.rs` (`TlsOptions`,
  `Identity`); `src/lib.rs` adds only a `CONNECT_TIMEOUT` constant. task
  v0.7.1 locks rustls 0.23.45 and tonic 0.14.6.
- The live `task` env, read 2026-10-09: `TASK_DB_TLS_CLIENT_{CERT,KEY}_FILE`
  = `/var/run/secrets/client-cert/client.{crt,key}`, from the `client-cert`
  volume, Secret `task-client-tls`.

**Before merging, run one `find_tasks` (coordinator, claude-probe
credential).** Expect `FindTasks` OK on a `task-d4fc9b65b-*` pod and a
`ListTasks` OK increment on a `task-db-8689dd6dc-*` pod (query "Before" 3).
That puts ADR-0884's evidence on the live caller. Not OK → do not merge.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-10 at base `1545b57` with helm 3.18.4, and with server-side
dry runs against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/task-db`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `optional` → `required`. Nothing else in it moves.
- `Deployment/task-db` with Argo's tracking-id: `kubectl diff` shows only the
  env value and `generation` (49 → 50); `apply --dry-run=server` admits it
  (`configured`). On `main` the same object is `unchanged`. The `yadgar`
  Application CR with root's tracking-id: the one value; `configured`. Only
  these two objects were dry-run.

**What runs.** `task-db` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2
replicas. No other Deployment rolls. task-db's lock carries lifecycle v0.2.20,
tonic 0.14.6 and rustls 0.23.45, as project's did in argocd#78: under
`required`, `serve_tls` keeps `LISTEN_TLS_CLIENT_CA_FILE` and passes
`client_auth_optional(false)`, and tonic builds the client verifier without
`.allow_unauthenticated()`. task-db logs its mode at boot: today
`"client_auth":"optional","watching":5`.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task-db 2/2/2 at `optional`; iam-db, project-db and project at
#    `required`; task and iam at `optional`. Read 2026-10-09: exactly that.
kubectl --context kind-yadgar -n yadgar get deploy task-db task iam-db project-db project iam gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'

# 3. The calls, per pod. Read 2026-10-09: task-db ListTasks OK 4 and 1; no
#    series yet on the task-d4fc9b65b-* pods.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22task%7Ctask-db%22%7D)'
```

### After this merge — read-only

**THE ROLL LOOKS GREEN EVEN IF THE HOP IS BROKEN.** The readiness probe is
`tcpSocket`, and the hop has no passive traffic. So a `task-db` that refuses
`task`'s leaf is still Ready, the Deployment is still 2/2/2, and `yadgar` is
still Synced/Healthy. The go/no-go is a request.

```bash
# 1. yadgar Synced/Healthy at 0.23.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task-db 2/2/2 with AUTH `required` and new pod start times; task NOT
#    rolled; the other servers unchanged.
kubectl --context kind-yadgar -n yadgar get deploy task-db task iam-db project-db project iam gateway \
  -o custom-columns='NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'
kubectl --context kind-yadgar -n yadgar get pods -l 'app in (task-db,task)' \
  -o custom-columns=NAME:.metadata.name,START:.status.startTime,READY:.status.containerStatuses[0].ready

# 3. The boot lines: expect "client_auth":"required" and "watching":5 on both
#    new pods.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=task-db -o name); do
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E 'task-db listening'
done

# 4. Unreadable: expect 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
```

5. **THE GO/NO-GO (coordinator, claude-probe credential).** Run one
   `find_tasks` through the gateway. Then read "Before" 3: expect `FindTasks`
   OK on a `task` pod and `ListTasks` OK under a NEW `task-db` pod name.
6. **After an idle interval** (at least 5 minutes with no call), run one more
   `find_tasks` and read "Before" 3 again. Expect both counters to grow. This
   checks that `task` reconnects to `task-db` under `required`, not only that
   the first connection worked.

**The discriminator.** A refused handshake never reaches the server's
handler, so `task-db` counts NOTHING for it. The failure shows as the
`find_tasks` error and as a non-OK `FindTasks` outcome on the `task` pod, with
no new `ListTasks` on `task-db`.

**Blast radius, stated plainly.** Every `task` handler calls `task-db`. If
`task-db` refuses `task`'s leaf, every task operation fails, but only when a
request arrives. Nothing fails before that, and nothing shows. `task-db`'s only
caller is `task` (`task-db-ingress` admits `app: task` only).

### Live refusal probe — NEEDS-MAX, operator-run

The same two probes as the iam-db and project-db section above, against ONE
NEW `task-db` pod on port 50051: P1 (no certificate → `certificate required`)
and P2 (a leaf from a CA made on the spot → `unknown ca` or `bad
certificate`), with `-connect 127.0.0.1:15051 -servername task-db.yadgar.svc` through the
tunnel below. At the request, from a
clone of yadgarhq/proto (expect a TLS error naming `certificate required`, and
NO gRPC status; a gRPC status such as `INVALID_ARGUMENT` means the handshake
was ACCEPTED: STOP and revert):

```bash
# Terminal 1: a tunnel to ONE NEW task-db pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=task-db -o name | head -1)" 15051:50051

# Terminal 2:
grpcurl -insecure -authority task-db.yadgar.svc -import-path . -proto yadgar/task/v1/task.proto \
  -d '{}' 127.0.0.1:15051 yadgar.task.v1.TaskDbService/ListTasks
```

### Rollback — a revert

The revert target is `optional`, not `off`.

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A revert does
not interrupt an operation already running.

Then revert the WHOLE merge commit: the value, the K3 table, the gate map and
this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. `task-db`
rolls back to `optional`. The other servers do not move.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/task-db LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the emergency value (ADR-0854). Deleting the variable is a boot
refusal. Revert in git afterwards.

### Pre-written revert body

Title: `revert: task-db goes back to clientAuth "optional" (B-U9 rollback)`.
Use this body for the whole-commit revert. Fill in the observed failure under
`## Why`, and validate it with the actions `pr_body.py` before the push.

```text
## What

This PR reverts the B-U9 (task-db) merge as one commit. `task-db.tls.clientAuth` goes back from `"required"` to `"optional"`. The K3 table, `EXPECTED_CLIENT_AUTH`, the comments and the `MIGRATION_NOTES.md` section revert with it. `iam-db`, `project-db` and `project` stay at `"required"`. `task` and `iam` stay at `"optional"`.

**Merging rolls `Deployment/task-db` on kind-yadgar.**

## Why

<!-- FILL IN: the observed failure, e.g. "find_tasks fails and the new task-db pods count no ListTasks call". -->

The rollback target is `optional`, not `off`: under `optional` the server still verifies any leaf it gets, and accepts a caller that sends none.

## Changelog

- revert: task-db goes back to clientAuth "optional" (B-U9 task-db rollback, ledger 925)

## Verification

- If `yadgar`'s operation was still Running or retrying, `argocd app terminate-op yadgar` ran first (NEEDS-MAX).
- After the sync: task-db 2/2/2 with `LISTEN_TLS_CLIENT_AUTH` `optional` and new pod start times; task not rolled.
- One operator `find_tasks` answers OK, and `yadgar_calls_total` shows `ListTasks` OK on a new task-db pod.

## Risk

Low: this restores the state measured before B-U9 (task-db). Find out why `task-client-tls` was refused before any further `required` step.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

## task refuses a caller with no client certificate: `clientAuth: "required"` (B-U9.4, ledger 925, ledger 1406)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`task.tls.clientAuth`, from `"optional"` to `"required"`. `task-db`, `iam-db`,
`project-db` and `project` are already at `"required"` (argocd#77, #78, #80).
`iam` stays at `"optional"` (B-U9.5). The pin stays at 0.23.1 (PB-3,
argocd#79).

**The caller.** `task`'s gRPC server (port 50052) has ONE caller: `gateway`.
The render sets `TASK_HOST` on `Deployment/gateway` only, `task-ingress`
admits `app: gateway` only, and of the yadgarhq services only the gateway's
source builds a `TaskServiceClient` (`src/tools.rs`, `src/tools/change.rs`).
The gateway presents `gateway-client-tls` on this hop
(`TASK_TLS_CLIENT_{CERT,KEY}_FILE` = `/var/run/secrets/client-cert/client.{crt,key}`;
`CLIENT_HOPS` `gateway: TASK` pins it). The live `yadgar_calls_total` on
`task` has one tool, `FindTasks`, and only `OK` outcomes.

**The evidence (ADR-0884).** The hop has no passive traffic: only an operator
task tool call crosses it. The claude-probe user sent `find_tasks` through the
gateway (gateway 0.12.0 pods `gateway-fc8c6594-nkzhw` / `-q7t8j`, task v0.7.1
pods `task-d4fc9b65b-8xqn4` / `-jqvbt`), all on 2026-10-09 (UTC):

- 22:40:52–22:41:07: 6 of 6 OK. `FindTasks` OK +5 / +1.
- 22:47:07–22:47:23: 6 of 6 OK. `FindTasks` 5 → 8 and 1 → 4.
- 22:52:35–22:52:50, after 5 m 12 s idle: 6 of 6 OK. `FindTasks` 8 → 12 and
  4 → 6.

No non-OK outcome. Read again at 22:56:13: `FindTasks` OK 12 / 6, gateway
`find_tasks` OK 9 / 9, no other series, 0 WARN or ERROR lines in either
`task` pod's log. Under `optional` these calls do not prove that the gateway
PRESENTS its leaf. Two facts narrow that gap: the same `gateway-client-tls`
is accepted under `required` by `project` today (`ListProjects` OK 65 / 45 at
23:00:28 on `project-6b7b6cf949-*`), and `gateway-client-tls` and `task-tls`
have the same issuer, `yadgar-internal-ca`.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 (UTC) at base `d45e6d2` with helm 3.18.4, and with
server-side dry runs against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/task`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `optional` → `required`. Nothing else in it moves.
- `Deployment/task` with Argo's tracking-id: `kubectl diff` shows only the env
  value and `generation` (46 → 47); `apply --dry-run=server` admits it
  (`configured`). On `main` it is `unchanged`. The `yadgar` Application CR
  with root's tracking-id: the one value; `configured`. Only these two objects
  were dry-run.

**What runs.** `task` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2 replicas.
`gateway` does NOT roll. Its HTTP/2 connections to the old `task` pods end
when those pods stop, so the first task call after the roll is a fresh
handshake under `required`. task v0.7.1 locks lifecycle v0.2.20, tonic 0.14.6
and rustls 0.23.45: under `required`, `serve_tls` passes
`client_auth_optional(false)` (lifecycle `src/serve_tls.rs:335-337`).

**task DOES NOT LOG ITS MODE AT BOOT.** Unlike `task-db`, task v0.7.1's
`task listening` line has no `client_auth` field (`src/boot.rs:98-106`), and
`watching` is 7 under both `optional` and `required`. So the mode is read
from the new pods' spec env, and a bad value is a boot refusal. The request
below is the go/no-go. The NEEDS-MAX P1 probe is the only direct proof of
enforcement.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task 2/2/2 at `optional`, generation 46; task-db, iam-db, project-db and
#    project at `required`; iam at `optional`. Read 2026-10-09: exactly that.
kubectl --context kind-yadgar -n yadgar get deploy task task-db iam-db project-db project iam gateway \
  -o custom-columns='NAME:.metadata.name,GEN:.metadata.generation,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'

# 3. The calls, per pod. Read 2026-10-09 22:56:13 UTC: task FindTasks OK 12
#    and 6, gateway find_tasks OK 9 and 9, no non-OK series.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22gateway%7Ctask%7Ctask-db%22%2Ctool!~%22server%2Fdiscover%22%7D)' \
  | jq -r '.data.result[] | "\(.metric.service) \(.metric.pod) \(.metric.tool) \(.metric.outcome) \(.value[1])"' | sort
```

### The find_tasks probe (coordinator)

The operator's own credential. Nothing here prints or stores it: the password
is read without echo, and the token stays in a shell variable that is unset at
the end. The project header is a claim, not an identity (ADR-0511).

```bash
G='https://gateway.yadgar.internal:18443'; PV='2026-07-28'; CLAIM='local/claude/scratch'
read -rs -p 'claude-probe password: ' PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(P="$PW" jq -nc '{username:"claude-probe",password:env.P,label:"host-curl"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                       # expect 200
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
# ONE find_tasks. Repeat 6 times, 5 s apart.
curl -sS --max-time 30 -w '%{stderr}HTTP %{http_code}\n' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  -H 'content-type: application/json' -H "mcp-protocol-version: $PV" \
  -H 'mcp-method: tools/call' -H 'mcp-name: find_tasks' -H "x-yadgar-project: $CLAIM" \
  --data-binary @<(jq -nc --arg pv "$PV" '{jsonrpc:"2.0",id:1,method:"tools/call",params:{name:"find_tasks",arguments:{page_size:5},_meta:{"io.modelcontextprotocol/protocolVersion":$pv,"io.modelcontextprotocol/clientCapabilities":{}}}}') \
  "$G/" | jq -c 'if type=="object" then {error, isError: .result.isError} else . end' 2>/dev/null
unset TOKEN
```

Expect HTTP 200, no JSON-RPC `error` and no `isError`. The `mcp-protocol-version`
header must equal the `_meta` version, or the gateway answers 400. Then wait
at least 45 s (one scrape) and read "Before" 3.

### After this merge — read-only

**THE ROLL LOOKS GREEN EVEN IF THE HOP IS BROKEN.** The readiness probe is
`tcpSocket`, and the hop has no passive traffic. So a `task` that refuses the
gateway's leaf is still Ready, the Deployment is still 2/2/2, and `yadgar` is
still Synced/Healthy. The go/no-go is a request.

```bash
# 1. yadgar Synced/Healthy at 0.23.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. task generation 47, 2/2/2, AUTH `required`; NO other Deployment moved
#    (gateway stays at generation 72, task-db at 50).
kubectl --context kind-yadgar -n yadgar get deploy task task-db iam-db project-db project iam gateway \
  -o custom-columns='NAME:.metadata.name,GEN:.metadata.generation,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'

# 3. Each NEW task pod: its own spec says `required`, and it booted with TLS.
#    (task logs no client_auth field; see above.)
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=task -o name); do
  echo "$p $(kubectl --context kind-yadgar -n yadgar get "$p" \
    -o jsonpath='{.status.startTime} {.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value}')"
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E '"task listening"' | grep -o '"tls":[a-z]*'
done

# 4. Unreadable: expect 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
```

5. **THE GO/NO-GO.** Run the probe above 6 times, then read "Before" 3
   after ≥45 s. Pass: every call HTTP 200 with no `error` and no `isError`;
   `FindTasks` OK under at least one NEW `task` pod name; zero non-OK on
   gateway `find_tasks` and on `task` `FindTasks`. kube-proxy balances per
   connection, so all six calls can land on one new pod. That is a pass.
6. **After an idle interval** (at least 5 minutes with no call), run the six
   calls again and read "Before" 3. Expect the same pass, with counters
   growing. This checks that the gateway reconnects under `required`, not
   only that the first connection worked.

**The discriminator.** A refused handshake never reaches `task`'s handler, so
`task` counts NOTHING for it. The failure shows as the `find_tasks` error and
as a non-OK `find_tasks` outcome on a gateway pod, with no new `FindTasks` on
`task`.

**Blast radius, stated plainly.** Every gateway task tool (`find_tasks`,
`read_task`, `create_task`, `edit_task`, `transition_task`) calls `task`. If
`task` refuses `gateway-client-tls`, every one of them fails, but only when a
request arrives. Nothing fails before that, and nothing shows. `task`'s only
caller is `gateway`. Logins and project calls do not cross this hop.

### Live refusal probe — NEEDS-MAX, operator-run

The same probes as the project section above (no agent runs a port-forward),
against ONE NEW `task` pod on port 50052: P1 (no certificate → `certificate
required`) and P2 (a leaf from a CA made on the spot → `unknown ca` or `bad
certificate`), with `-connect 127.0.0.1:15052 -servername task.yadgar.svc`
through the tunnel below. At the request, from a clone of yadgarhq/proto
(expect a TLS error naming `certificate required` and NO gRPC status; a gRPC
status or a task list means the handshake was ACCEPTED: STOP and revert):

```bash
# Terminal 1: a tunnel to ONE NEW task pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=task -o name | head -1)" 15052:50052

# Terminal 2:
grpcurl -insecure -authority task.yadgar.svc -import-path . -proto yadgar/taskapi/v1/taskapi.proto \
  -d '{}' 127.0.0.1:15052 yadgar.taskapi.v1.TaskService/FindTasks
```

Do NOT add `-cert` to grpcurl to prove the wrong anchor (ledger 1400). P2
proves it. The positive control is the gateway's OK traffic in step 5.

### Rollback — a revert

The revert target is `optional`, not `off`.

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A revert does
not interrupt an operation already running.

Then revert the WHOLE merge commit: the value, the K3 table, the gate map and
this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. `task`
rolls back to `optional`. The other servers do not move.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/task LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the emergency value (ADR-0854). With the CA file still set, `off`
only logs a WARN (lifecycle `src/serve_tls.rs:265-271`). Deleting the
variable is a boot refusal. Revert in git afterwards.

### Pre-written revert body

Title: `revert: task goes back to clientAuth "optional" (B-U9.4 rollback)`.
Use this body for the whole-commit revert. Fill in the observed failure under
`## Why`, and validate it with the actions `pr_body.py` before the push.

```text
## What

This PR reverts the B-U9.4 (task) merge as one commit. `task.tls.clientAuth` goes back from `"required"` to `"optional"`. The K3 table, `EXPECTED_CLIENT_AUTH`, the comments and the `MIGRATION_NOTES.md` section revert with it. `task-db`, `iam-db`, `project-db` and `project` stay at `"required"`. `iam` stays at `"optional"`.

**Merging rolls `Deployment/task` on kind-yadgar.**

## Why

<!-- FILL IN: the observed failure, e.g. "find_tasks fails and the new task pods count no FindTasks call". -->

The rollback target is `optional`, not `off`: under `optional` the server still verifies any leaf it gets, and accepts a caller that sends none.

## Changelog

- revert: task goes back to clientAuth "optional" (B-U9.4 rollback, ledger 925)

## Verification

- If `yadgar`'s operation was still Running or retrying, `argocd app terminate-op yadgar` ran first (NEEDS-MAX).
- After the sync: task 2/2/2 with `LISTEN_TLS_CLIENT_AUTH` `optional` and new pod start times; gateway not rolled.
- One operator `find_tasks` answers OK, and `yadgar_calls_total` shows `FindTasks` OK on a new task pod.

## Risk

Low: this restores the state measured before B-U9.4. Find out why `gateway-client-tls` was refused by `task` before B-U9.5 (iam), which carries every login on the same leaf.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

## iam refuses a caller with no client certificate: `clientAuth: "required"` (B-U9.5, ledger 925, ledger 1406)

**What the merge does.** It changes one value in `applications/yadgar.yaml`:
`iam.tls.clientAuth`, from `"optional"` to `"required"`. `task-db`, `iam-db`,
`project-db`, `project` and `task` are already at `"required"` (argocd#77,
#78, #80, #81). After this merge no server is at `"optional"`. The pin stays
at 0.23.1 (PB-3, argocd#79).

**The caller.** `iam`'s gRPC server (port 50052) has ONE caller: `gateway`.
The render sets `IAM_HOST` on `Deployment/gateway` only, `iam-ingress` admits
`app: gateway` only on 50052, and of the yadgarhq repos only the gateway's
source builds an `IamServiceClient` (`src/attest/resolve.rs`,
`src/http/auth.rs`, `src/http/admin.rs`). All three use the ONE channel that
`src/boot/wiring.rs` builds with `upstream::connect_iam` from
`UpstreamTls::from_env(IAM)`, so logins, credential resolves and the admin
RPCs present the same leaf. The gateway presents `gateway-client-tls` on
this hop (`IAM_TLS_CLIENT_{CERT,KEY}_FILE` =
`/var/run/secrets/client-cert/client.{crt,key}`; `CLIENT_HOPS` `gateway: IAM`
pins it).

**The evidence (ADR-0884).** The hop has no passive traffic: a login or an
authenticated request whose credential is not in the gateway's 300 s cache
crosses it. `yadgar_calls_total` on the current iam pods
`iam-6f4b8b4c6-7xn7h` / `-pd2bs` (iam 0.11.0, booted 22:05 UTC), by first
scrape that shows each increment, 2026-10-09 (UTC):

- `-7xn7h`: `Login` OK 1 (22:41), 2 (22:52); `ResolveCredential` OK 2
  (22:41), 3 (22:47), 4 (22:52), 5 (22:53), 6 (23:24).
- `-pd2bs`: `Login` OK 1 (22:47), 2 (23:19), 3 (23:24);
  `ResolveCredential` OK 1 (22:47), 3 (23:19), 4 (23:24).

Both pods, OK only, before and after a 26-minute idle gap (22:53 to 23:19),
which is longer than the 300 s cache, so the gateway handshook with iam
again. The gateway side matches: `auth/login` OK 2 on `gateway-fc8c6594-nkzhw`
and 3 on `-q7t8j`, the same totals as iam's `Login`. Read again at 23:27:21
and 23:30:20: unchanged, no non-OK series on `iam` or `gateway`, 0 WARN lines
in either iam pod's log. Under `optional` these calls do not prove that the
gateway PRESENTS its leaf. The same `gateway-client-tls` is accepted under
`required` today by `project` (`ListProjects` OK 96 / 73) and by `task` on
its new pods (`FindTasks` OK 6 / 6 on `task-79c47d8bd5-*`), read 23:30:15, and
it has the same issuer, `yadgar-internal-ca`, as `iam-tls`.

Merging is the deploy: `yadgar` syncs on its own (`selfHeal`, no `prune`).
Measured 2026-10-09 (UTC) at base `7089f51` with helm 3.18.4, and with
server-side dry runs against `kind-yadgar`:

- 90 → 90 objects. 0 added. 0 removed.
- 1 changed: `Deployment/iam`. One env value moves:
  `LISTEN_TLS_CLIENT_AUTH` `optional` → `required`. Nothing else in it moves.
- `Deployment/iam` with Argo's tracking-id: `kubectl diff` shows only the env
  value and `generation` (62 → 63); `apply --dry-run=server` admits it
  (`configured`). On `main` it is `unchanged`. The `yadgar` Application CR
  with root's tracking-id: the one value; `configured`. Only these two objects
  were dry-run.

**What runs.** `iam` rolls, `maxSurge: 1 / maxUnavailable: 0`, 2 replicas.
`gateway` does NOT roll. Its HTTP/2 connections to the old iam pods end when
those pods stop, so the next login after the roll is a fresh handshake under
`required`. iam 0.11.0 locks lifecycle v0.2.20, tonic 0.14.6 and rustls
0.23.45: under `required`, `serve_tls` passes `client_auth_optional(false)`
(lifecycle `src/serve_tls.rs:337`).

**iam DOES NOT LOG ITS MODE AT BOOT.** iam 0.11.0's `iam listening` line has
`tls` and `watching` but no `client_auth` field (`src/main.rs:280-288`), and
`watching` is 9 under both `optional` and `required` (the client CA is
watched in both verifying modes). So the mode is read from the new pods' spec
env. A bad value is a boot refusal. The login below is the go/no-go. The
NEEDS-MAX P1 probe is the only direct proof of enforcement.

**THE BROKER, ON THE SAME ROLL (ledger 1420).** Both current iam pods logged
`cannot reach the broker` at 22:05 (NATS `Connection refused`, during PB-3)
and publish no cache invalidations. iam does not retry that connect. The roll
replaces both pods, and NATS is up now, so each NEW pod is expected to log
`publishing cache invalidation` with `"authenticated":true` and `"tls":false`
(NATS stays cleartext at 0.23.1) and NO `cannot reach the broker` line.

**Known noise on the new pods, NOT a regression.** Every iam pod logs
`the key identity is UNVERIFIED` (ERROR, about every 5 minutes, ADR-0764,
ADR-0765), and iam-db counts `SetKeyIdentity` `FAILED_PRECONDITION`
(about 1.3k per iam-db pod at 23:27). Both are on the current pods too.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.1. Any other state → STOP.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. iam 2/2/2 at `optional`, generation 62; the other five servers at
#    `required`; gateway generation 72. Read 2026-10-09 23:30: exactly that.
kubectl --context kind-yadgar -n yadgar get deploy iam iam-db task task-db project project-db gateway \
  -o custom-columns='NAME:.metadata.name,GEN:.metadata.generation,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'

# 3. The calls, per pod. Read 2026-10-09 23:30:20 UTC: iam Login OK 2 / 3,
#    ResolveCredential OK 6 / 4; gateway auth/login OK 2 / 3; no non-OK.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service%2Cpod%2Ctool%2Coutcome)(yadgar_calls_total%7Bservice%3D~%22gateway%7Ciam%22%2Ctool!~%22server%2Fdiscover%22%7D)' \
  | jq -r '.data.result[] | "\(.metric.service) \(.metric.pod) \(.metric.tool) \(.metric.outcome) \(.value[1])"' | sort
```

### The login probe (coordinator)

The operator's own credential. Nothing here prints or stores it: the password
is read without echo, and the token stays in a shell variable that is unset at
the end. A FRESH login every round: its token is new to the gateway's cache,
so the round crosses the hop twice, `Login` and then `ResolveCredential`. A
`find_tasks` on an old, cached token can answer 200 without touching iam.

```bash
G='https://gateway.yadgar.internal:18443'; PV='2026-07-28'; CLAIM='local/claude/scratch'
read -rs -p 'claude-probe password: ' PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(P="$PW" jq -nc '{username:"claude-probe",password:env.P,label:"host-curl"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                       # expect 200
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
# find_tasks with the NEW token: the gateway resolves it through iam.
# Repeat 3 times, 5 s apart. The status goes to stderr, so jq cannot swallow it.
curl -sS --max-time 30 -w '%{stderr}HTTP %{http_code}\n' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  -H 'content-type: application/json' -H "mcp-protocol-version: $PV" \
  -H 'mcp-method: tools/call' -H 'mcp-name: find_tasks' -H "x-yadgar-project: $CLAIM" \
  --data-binary @<(jq -nc --arg pv "$PV" '{jsonrpc:"2.0",id:1,method:"tools/call",params:{name:"find_tasks",arguments:{page_size:5},_meta:{"io.modelcontextprotocol/protocolVersion":$pv,"io.modelcontextprotocol/clientCapabilities":{}}}}') \
  "$G/" | jq -c 'if type=="object" then {error, isError: .result.isError} else . end' 2>/dev/null
unset TOKEN
```

One round is the login plus three `find_tasks`. Expect login HTTP 200, then
HTTP 200 with no JSON-RPC `error` and no `isError`. Run the round TWICE
(two logins), then wait at least 45 s (one scrape) and read "Before" 3.

### After this merge — read-only

**THE ROLL LOOKS GREEN EVEN IF THE HOP IS BROKEN.** The readiness probe is
`tcpSocket`, and the hop has no passive traffic. So an `iam`
that refuses the gateway's leaf is still Ready, the Deployment is still
2/2/2, and `yadgar` is still Synced/Healthy. Tokens already in the gateway's
cache keep working for up to 300 s after that. The go/no-go is a FRESH login.

```bash
# 1. yadgar Synced/Healthy at 0.23.1, and its last operation Succeeded.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o jsonpath='{.spec.source.targetRevision} {.status.sync.status}/{.status.health.status} {.status.operationState.phase}{"\n"}'

# 2. iam generation 63, 2/2/2, AUTH `required`; NO other Deployment moved
#    (gateway stays at 72, iam-db at 62, task at 47).
kubectl --context kind-yadgar -n yadgar get deploy iam iam-db task task-db project project-db gateway \
  -o custom-columns='NAME:.metadata.name,GEN:.metadata.generation,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,AUTH:.spec.template.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value'

# 3. Each NEW iam pod: its own spec says `required`, it booted with TLS, and
#    it reached the broker. Expect `"tls":true`, one `publishing cache
#    invalidation` line, and 0 `cannot reach the broker` lines.
for p in $(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name); do
  echo "$p $(kubectl --context kind-yadgar -n yadgar get "$p" \
    -o jsonpath='{.status.startTime} {.spec.containers[0].env[?(@.name=="LISTEN_TLS_CLIENT_AUTH")].value}')"
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -E '"iam listening"' | grep -o '"tls":[a-z]*'
  kubectl --context kind-yadgar -n yadgar logs "$p" | grep -o '"publishing cache invalidation"[^}]*'
  echo "broker refused: $(kubectl --context kind-yadgar -n yadgar logs "$p" | grep -c 'cannot reach the broker')"
done

# 4. Unreadable: expect 0 for all 7.
kubectl --context kind-yadgar get --raw \
  '/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(service)(yadgar_rotation_watched_files_unreadable)'
```

5. **THE GO/NO-GO.** Run the login probe round twice, then read "Before" 3
   after ≥45 s. Pass: both logins HTTP 200; every `find_tasks` HTTP 200 with
   no `error` and no `isError`; `Login` OK AND `ResolveCredential` OK under
   at least one NEW iam pod name; zero non-OK on gateway `auth/login` and
   `find_tasks` and on iam `Login` and `ResolveCredential`. kube-proxy
   balances per connection, so all calls can land on one new pod. That is a
   pass.
6. **After an idle interval** (at least 6 minutes with no call, longer than
   the gateway's 300 s credential cache), run one more round and read
   "Before" 3. Expect the same pass, with counters growing.
7. **iam-db keeps answering iam.** `GetKeyIdentity` OK keeps growing on the
   iam-db pods, now called by the new iam pods. This hop (iam → iam-db) is
   already `required` and does not change here.

**The discriminator.** A refused handshake never reaches iam's handler, so
iam counts NOTHING for it. The failure shows as a login that is not HTTP 200
and as a non-OK `auth/login` outcome on a gateway pod, with no new `Login` on
iam.

**Blast radius, stated plainly.** `iam` is the authentication plane. If it
refuses `gateway-client-tls`, every login fails at once, every admin and
enrolment call fails, and every authenticated request fails as soon as its
token leaves the gateway's 300 s cache. Nothing fails before a request, and
nothing shows. `iam`'s only caller is `gateway`.

### Live refusal probe — NEEDS-MAX, operator-run

The same probes as the project section above (no agent runs a port-forward),
against ONE NEW iam pod on port 50052: P1 (no certificate → `certificate
required`) and P2 (a leaf from a CA made on the spot → `unknown ca` or `bad
certificate`), with `-connect 127.0.0.1:15052 -servername iam.yadgar.svc`
through the tunnel below. At the request, from a clone of yadgarhq/proto
(expect a TLS error naming `certificate required` and NO gRPC status; a gRPC
status, even `UNAUTHENTICATED`, means the handshake was ACCEPTED: STOP and
revert):

```bash
# Terminal 1: a tunnel to ONE NEW iam pod. Leave it running.
kubectl --context kind-yadgar -n yadgar port-forward \
  "$(kubectl --context kind-yadgar -n yadgar get pod -l app=iam -o name | head -1)" 15052:50052

# Terminal 2:
grpcurl -insecure -authority iam.yadgar.svc -import-path . -proto yadgar/iam/v1/iam.proto \
  -d '{}' 127.0.0.1:15052 yadgar.iam.v1.IamService/ResolveCredential
```

Do NOT add `-cert` to grpcurl to prove the wrong anchor (ledger 1400). P2
proves it.

**Positive control: through the gateway, not direct.** Since A0 (argocd#131),
iam admits only `gateway-caller` on every RPC. A direct grpcurl call with any
other module leaf answers `PermissionDenied`, so it is not a positive control
(ADR-0972 (1)). The positive control is a login and a `whoami` through the
gateway (ADR-0959), next to the gateway's OK traffic in step 5:

```bash
# NEEDS-MAX, operator-run. Needs the live kind-yadgar gateway edge only (no
# kubectl). The password is read without echo. The token stays in a shell
# variable, goes to the next call in a curl config, and is unset at the end.
G='https://gateway.yadgar.internal:18443'
read -rs -p 'claude-probe password: ' PW; echo
raw="$(curl -sS --max-time 20 -w '\n%{http_code}' -H 'content-type: application/json' \
  --data-binary @<(P="$PW" jq -nc '{username:"claude-probe",password:env.P,label:"host-curl"}') \
  "$G/auth/login")"; unset PW
echo "login HTTP ${raw##*$'\n'}"                       # expect 200
TOKEN="$(printf '%s' "${raw%$'\n'*}" | jq -er .token)"; raw=''
curl -sS --max-time 20 -w '%{stderr}whoami HTTP %{http_code}\n' \
  --config <(printf 'header = "authorization: Bearer %s"\n' "$TOKEN") \
  "$G/auth/whoami" | jq -c '{user_id, account_segment}'    # expect 200 and the user
unset TOKEN
```

Expect login HTTP 200, then whoami HTTP 200 with the probe user's `user_id`
and `account_segment`. The login is fresh, so its token is new to the gateway's cache and
`whoami` calls `ResolveCredential`. The pair runs `Login` and
`ResolveCredential` on iam through `gateway-caller`. Any other answer (401
mistyped password, 429 rate limit, 503 outage, or a refused hop): STOP and
read the refusal counters before concluding.

### Rollback — a revert

The revert target is `optional`, not `off`.

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar` against kind-yadgar's Argo CD. A revert does
not interrupt an operation already running.

Then revert the WHOLE merge commit: the value, the K3 table, the gate map and
this section move together. A values-only revert reddens K3 and
`test_every_server_states_its_client_auth_and_stages_its_own_ca`. `iam`
rolls back to `optional`. The other servers do not move.

Break-glass, if git cannot merge in time (NEEDS-MAX): suspend auto-sync on
`yadgar`, then
`kubectl --context kind-yadgar -n yadgar set env deployment/iam LISTEN_TLS_CLIENT_AUTH=off`.
`off` is the emergency value (ADR-0854). iam 0.11.0 reads it through
lifecycle v0.2.20 like the other servers: with TLS on and the CA file still
set, `off` only logs a WARN (lifecycle `src/serve_tls.rs:265-271`). Deleting
the variable is a boot refusal. Revert in git afterwards.

### Pre-written revert body

Title: `revert: iam goes back to clientAuth "optional" (B-U9.5 rollback)`.
Use this body for the whole-commit revert. Fill in the observed failure under
`## Why`, and validate it with the actions `pr_body.py` before the push.

```text
## What

This PR reverts the B-U9.5 (iam) merge as one commit. `iam.tls.clientAuth` goes back from `"required"` to `"optional"`. The K3 table, `EXPECTED_CLIENT_AUTH`, the comments and the `MIGRATION_NOTES.md` section revert with it. `task-db`, `iam-db`, `project-db`, `project` and `task` stay at `"required"`.

**Merging rolls `Deployment/iam` on kind-yadgar.**

## Why

<!-- FILL IN: the observed failure, e.g. "a fresh login fails and the new iam pods count no Login call". -->

The rollback target is `optional`, not `off`: under `optional` the server still verifies any leaf it gets, and accepts a caller that sends none.

## Changelog

- revert: iam goes back to clientAuth "optional" (B-U9.5 rollback, ledger 925)

## Verification

- If `yadgar`'s operation was still Running or retrying, `argocd app terminate-op yadgar` ran first (NEEDS-MAX).
- After the sync: iam 2/2/2 with `LISTEN_TLS_CLIENT_AUTH` `optional` and new pod start times; gateway not rolled.
- One operator login answers HTTP 200, and `yadgar_calls_total` shows `Login` OK on a new iam pod.

## Risk

Low: this restores the state measured before B-U9.5. Find out why `gateway-client-tls` was refused by `iam` while `task` and `project` accept it under `required`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

## The yadgar pin moves to parent chart 0.23.2, carrying iam's redial fix (ledger 1420)

**What the merge does.** It moves `applications/yadgar.yaml`'s `targetRevision`
from 0.23.1 to 0.23.2, and `scripts/chart_pin.json`'s `chart_tag` from
`v0.23.1` to `v0.23.2`. `platform_version` stays `0.2.1`: no platform-sourced
operator Application moves.

Parent 0.23.2 (`6c091c6`) is the first release that contains chart's
`ci: pin iam 0.11.1 in the parent chart` commit, itself cut the moment
`iam`#98 (`40c0aff`, "redial the broker after a failed first connect", ledger 1420) tagged `v0.11.1`. **It is the only module that moves.** Diffed
`chart/Chart.yaml` between `v0.23.1` and `v0.23.2`: one line, `iam: 0.11.0` →
`iam: 0.11.1`. Gateway, task, project, the `-db` charts and `platform` are
unchanged.

iam 0.11.1 adds no new env, arg, probe or volume: `Invalidator::connect`
still dials once at boot and never blocks it; the only change is a background
redial (`src/invalidate/redial.rs`) on the outage arm, which this cluster does
not exercise today (nats is up and both iam pods already log `connected to
the broker` / `publishing cache invalidation` at their current boot).

Measured 2026-10-10 with helm 3.18.4 against the OCI chart at both tags, this
organisation's values, and a server-side dry run against `kind-yadgar`:

- `yadgar`: 90 → 90 objects (K3, `scripts/gates/yadgar_render.sha256`). 0
  added, 0 removed, 1 changed: `apps/Deployment//iam`, and the only field
  that differs is `image`. Outside hooks: 77 → 77 objects, same single
  change.
- The new `iam` image is `ghcr.io/yadgarhq/iam@sha256:f8fa54c3…`, which
  equals `ghcr.io/yadgarhq/iam:0.11.1`'s own digest (checked against the
  GHCR package's tag list).
- `kubectl --context kind-yadgar diff` against the rendered manifest: every
  object is byte-identical except the six Deployments, which show
  `argocd.argoproj.io/tracking-id` and `deployment.kubernetes.io/revision`
  diffs only — expected, since a bare `helm template | kubectl diff` strips
  the tracking annotation Argo itself carries; stripping those two known
  lines, the ONLY remaining diff anywhere in the dry run is `iam`'s `image`
  line. No other Deployment, Service, ConfigMap, Secret, StatefulSet or CRD
  changes.
- No new TLS key, no schema change: 0.23.2 needs nothing 0.23.1 did not
  already require.

**What runs.** Only `iam` rolls (`maxSurge: 1 / maxUnavailable: 0`, 2
replicas). No other Deployment, the `-db` charts, `nats` or `valkey` restart.
No migration runs.

**Pre-existing, unrelated to this merge.** Both current `iam` pods log a
repeating `ERROR` ("the key identity is UNVERIFIED…", ADR-0764/ADR-0765)
roughly every 5 minutes. This predates 0.23.2 and is not this PR's subject;
it is named here only so the post-merge watch does not mistake it for a new
regression.

### Before this merge — read-only

`--context kind-yadgar` on every line. This host's default context is a
production cluster.

```bash
# 1. yadgar Synced/Healthy at 0.23.1.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase

# 2. Read 2026-10-10: iam 2/2/2 at the old digest.
kubectl --context kind-yadgar -n yadgar get deploy iam \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,IMAGE:.spec.template.spec.containers[0].image

# 3. Both pods already log the connected/publishing lines (nats is up).
kubectl --context kind-yadgar -n yadgar logs -l app=iam --tail=50 | grep -E "publishing cache invalidation|connected to the broker|cannot reach the broker"
```

### After this merge — read-only

```bash
# 1. yadgar Synced/Healthy at 0.23.2, no operator Application changed.
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=NAME:.metadata.name,REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase

# 2. iam 2/2/2, new pod names, new digest (ghcr.io/yadgarhq/iam@sha256:f8fa54c3…).
kubectl --context kind-yadgar -n yadgar get deploy iam \
  -o custom-columns=NAME:.metadata.name,REPLICAS:.spec.replicas,READY:.status.readyReplicas,UPDATED:.status.updatedReplicas,IMAGE:.spec.template.spec.containers[0].image

# 3. Each new iam pod logs `connected to the broker` / `publishing cache
#    invalidation` (or the new connected line redial.rs adds) once at boot,
#    with no repeated `cannot reach the broker` / `still cannot reach the
#    broker` refusal.
kubectl --context kind-yadgar -n yadgar logs -l app=iam --tail=50 | grep -E "publishing cache invalidation|connected to the broker|cannot reach the broker|still cannot reach the broker"

# 4. A fresh-login probe (run once by the coordinator) answers normally.
```

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar` against kind-yadgar's Argo CD — v3.1.8's
Application CRD has no `syncPolicy.retry.refresh`, so a revert does not
interrupt a running operation.

Then revert the merge. `yadgar` syncs back to 0.23.1: `iam`'s image goes
back to the old digest via client-side apply of the last-applied
configuration. No other object changes, nothing was created, and no
migration ran.

## B-N4.1: the broker's TLS listener on, plaintext still admitted (ledger 925)

**What the merge does.** It sets `platform.nats.tls.enabled: true` (keeping
`clientAuth: "off"`) in `applications/yadgar.yaml`, and the three upstream keys
that do the work: `nats.config.nats.tls.{enabled: true, secretName: nats-tls}`
and `nats.config.merge.allow_non_tls: true`. The pin stays 0.23.2. gateway and
iam keep `nats.tls.enabled: false`, so both still dial `nats://nats:4222` in
cleartext. nats-server 2.14.6 with `allow_non_tls` sends `tls_required: false`
in INFO (`server/server.go:744`), and async-nats 0.50.0 upgrades only when the
client, the URL or the server requires TLS (`connector.rs:598-600`).

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0 added,
0 removed, 4 changed: `ConfigMap/nats-config` (`allow_non_tls: true` and a
`tls` block with `cert_file`/`key_file` under `/etc/nats-certs/nats`);
`StatefulSet/nats` (a `nats-tls` Secret volume mounted in both containers, the
reloader's `-config` args for `tls.crt` and `tls.key`, a new
`checksum/config`); `Service/nats` and `Service/nats-headless` (`appProtocol`
`tcp` → `tls`; nothing in the render or on the cluster routes by it).
`kubectl --context kind-yadgar apply --dry-run=server` accepts all four.

**What runs.** `nats-0` rolls once (one replica, `Parallel`, `RollingUpdate`).
gateway and iam do NOT roll; they reconnect. **Loss window:** lame duck 30 s
plus grace 10 s. iam's publishes queue in async-nats's buffer and flush on
reconnect; a flush that lands before the gateway resubscribes is lost. The
gateway's 30 s credential TTL bounds the revocation lag.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
kubectl --context kind-yadgar -n yadgar get certificate nats-tls   # Ready=True
kubectl --context kind-yadgar -n yadgar logs nats-0 -c reloader | grep "Watching file"   # 2026-10-10: nats.conf only, files=1
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"   # 2026-10-10: 1 on both gateway pods
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; nats 1/1 on a new pod.
kubectl --context kind-yadgar -n yadgar get sts nats; kubectl --context kind-yadgar -n yadgar get pod nats-0
# 2. TLS listener with plaintext admitted: expect "TLS available for client connections"
#    (not "TLS required ..."), and the reloader watching tls.crt and tls.key (files=3).
kubectl --context kind-yadgar -n yadgar logs nats-0 -c nats | grep -E "Listening for client|TLS (available|required)"
kubectl --context kind-yadgar -n yadgar logs nats-0 -c reloader | grep -E "Watching file|files="
# 3. Gateway consuming again on BOTH pods: value 1 for each, once the roll is over.
#    `async_nats::Event::Connected` fires on this internal reconnect (NOT a
#    redial), so the gateway logs "connected to the broker" (`broker.rs:309`),
#    never "reconnected to the broker" (`redial`, a different path, `broker.rs:478`).
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=10m | grep -E "connected to the broker|still cannot reach the broker"
# 4. BOTH iam pods log a reconnect ("connected to the broker") after the roll,
#    and no lasting "cannot reach the broker" / "disconnected from the broker".
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=10m | grep -E "connected to the broker|disconnected from the broker|cannot reach the broker"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200.
6. Revocation path: no automated probe exists. `SetUserAdmin` carries no
   admin check of its own (`iam.proto` puts that at the gateway), so the probe
   needs an admin credential, not the claude-probe user. An operator action
   that makes iam publish `yadgar.iam.credential.revoked` (for example
   `SetUserAdmin` on a test user) must produce `cached identity invalidated
(D72)` in BOTH gateway pods' logs, each pod holding its own cache.
   NEEDS-MAX; not verified by this PR.

No-go: nats-0 not Ready, "TLS required for client connections", a gateway pod
at 0, or an iam pod still logging the broker as unreachable after 2 minutes.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar`. Then revert the merge. The revert re-renders
`nats-config`, so it is itself a nats-0 roll with the same loss window. If
nats-0 stays at the new revision and not Ready after the reverted template is
applied, NEEDS-MAX: `kubectl --context kind-yadgar -n yadgar delete pod nats-0`
so the StatefulSet recreates it at the reverted revision.

## B-N4.2: gateway and iam dial the broker with TLS (ledger 925)

**What the merge does.** It sets `gateway.nats.tls.enabled: true` and
`iam.nats.tls.enabled: true` in `applications/yadgar.yaml`. The pin stays
0.23.2; the broker is unchanged (TLS listener, `allow_non_tls: true`,
`clientAuth: "off"`, from B-N4.1). Both clients still dial `nats://nats:4222`
and call `require_tls(true)` with the `nats-tls` CA as their only root
(gateway v0.12.0 `src/invalidate/transport.rs:80-81`, iam v0.11.1
`src/invalidate/transport.rs:188-189`), so async-nats upgrades the connection
after the broker's INFO. The server name is `nats`, a SAN of `nats-tls`. Each
also presents its leaf, which the broker does not request yet (B-N5). In the
argocd gate, gateway/NATS and iam/NATS move from `CLEARTEXT_HOPS` to
`CLIENT_HOPS` (ADR-0890).

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 2 changed, the `gateway` and `iam` Deployments:
`NATS_TLS_ENABLED` "0" → "1"; `NATS_TLS_CA_FILE=/var/run/config/nats-ca/ca.pem`
from a `nats-ca` volume (`nats-tls`, `ca.crt`); gateway's client pair from its
existing `client-cert` volume (`gateway-client-tls`); iam's from a new
`nats-client-cert` volume (`iam-client-tls`, ADR-0885).
`kubectl --context kind-yadgar apply --dry-run=server` accepts both.

**What runs.** gateway and iam each roll (2 replicas, `maxSurge: 1`,
`maxUnavailable: 0`). nats-0 does not roll. **Both readiness probes are a TCP
socket on the service port and do not depend on the broker**, so a failed
TLS handshake does NOT stop the rollout: both replicas of each would be
replaced and fail together. The watch below is therefore time-bound. **Loss
window:** a new iam pod drops (does not buffer) a revocation it handles
before its first broker connect ("not connected to the broker yet:
invalidation not published"); a new gateway pod consumes nothing until its
subscription is live. The gateway's 30 s credential TTL bounds the lag.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
kubectl --context kind-yadgar -n yadgar logs nats-0 -c nats | grep "TLS available for client connections"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"   # 2026-10-10: 1 on both gateway pods
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; gateway and iam 2/2/2 on new ReplicaSets.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam
# 2. The new pods carry the TLS switch.
kubectl --context kind-yadgar -n yadgar get deploy gateway iam \
  -o jsonpath='{range .items[*]}{.metadata.name} {.spec.template.spec.containers[0].env[?(@.name=="NATS_TLS_ENABLED")].value}{"\n"}{end}'
# 3. iam: each NEW pod logs "publishing cache invalidation" with "tls":true, and
#    no "cannot reach the broker, or the TLS handshake with it failed".
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=10m | grep -E "publishing cache invalidation|cannot reach the broker|connected to the broker"
# 4. gateway: each NEW pod logs "connected to the broker" and
#    "consuming cache invalidation (D72)"; no "cannot reach the broker, or the
#    TLS handshake with it failed". Its success lines carry no tls field.
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=10m | grep -E "connected to the broker|consuming cache invalidation|cannot reach the broker"
# 5. Authoritative: value 1 for BOTH new gateway pods.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"
```

6. Fresh login (`POST /auth/login`, estate C-01) answers 200, and a
   `find_tasks` call answers.
7. Revocation path: NEEDS-MAX, not verified by this PR. With an administrator's
   credential, `POST /admin/set-user-admin` with
   `{"user_id": "<claude-probe's id>", "is_admin": false}`; expect
   `cached identity invalidated (D72)` with that `user_id` in BOTH gateway
   pods' logs.

No-go: a new gateway pod at 0 (or absent) on the consuming gauge, or any new
iam or gateway pod logging "cannot reach the broker, or the TLS handshake
with it failed" for more than 2 minutes.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar`. Then revert the merge: gateway and iam roll
back to cleartext, which the broker still admits. **The revert is safe only
while `allow_non_tls` is still set (before B-N4.3).** After B-N4.3, reverting
this alone leaves cleartext clients facing a TLS-only broker; revert B-N4.3
first.

## B-N4.3: the broker refuses plaintext (ledger 925)

**What the merge does.** It drops `nats.config.merge.allow_non_tls` from
`platform.nats` in `applications/yadgar.yaml`. The pin stays 0.23.2. The
listener keeps its `nats-tls` leaf and `clientAuth: "off"` (no `verify`, no
`ca_file`: B-N5). Without `allow_non_tls`, nats-server 2.14.6 sends
`TLSRequired: true` in INFO (`server/server.go:744`) and logs "TLS required
for client connections" (`:2809`). gateway and iam already dial with TLS
(B-N4.2). In the argocd gate, `broker_failures` now names an `allow_non_tls`
that is set while no NATS hop is in `CLEARTEXT_HOPS`.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 2 changed: `ConfigMap/nats-config` (loses
`"allow_non_tls": true`, nothing else) and `StatefulSet/nats` (`checksum/config`
`d0498f11…` → `d16bbe75…`, nothing else). The live `checksum/config` equals
the base render. `kubectl --context kind-yadgar apply --dry-run=server`
accepts both.

**Pre-merge, measured 2026-10-10 02:33Z (after B-N4.2):** the only pods with a
`NATS_URL` in any namespace are the two gateway and two iam pods, each with
`NATS_TLS_ENABLED` "1". Both iam pods log `publishing cache invalidation` with
`"tls":true`. `yadgar_gateway_invalidation_consuming` is 1 on both gateway
pods. `NetworkPolicy/nats-ingress` admits 4222 only from `app: iam` and
`app: gateway` pods. No other policy in `yadgar` selects the nats pod.

**What runs.** `nats-0` rolls once (one replica). gateway and iam do NOT roll;
they reconnect, with TLS. **Loss window:** lame duck 30 s plus grace 10 s,
then until the new nats-0 is Ready. iam's publishes queue in async-nats's
buffer and flush on reconnect; a flush that lands before the gateway
resubscribes is lost. The gateway's 30 s credential TTL bounds the
revocation lag. This window is not measured.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
# Every NATS client is on TLS: expect only gateway and iam pods, each "1".
kubectl --context kind-yadgar get pods -A -o jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name} {.spec.containers[*].env[?(@.name=="NATS_TLS_ENABLED")].value}{"\n"}{end}' | grep -E " [01]$"
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=24h | grep "publishing cache invalidation"   # "tls":true on both pods
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"   # 1 on both gateway pods
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; nats 2/2 on a new nats-0.
kubectl --context kind-yadgar -n yadgar get sts nats; kubectl --context kind-yadgar -n yadgar get pod nats-0
# 2. Expect "TLS required for client connections" (not "TLS available ...").
kubectl --context kind-yadgar -n yadgar logs nats-0 -c nats | grep -E "TLS (available|required) for client connections"
# 3. Gateway consuming on BOTH pods after the roll: value 1 for each, and
#    "connected to the broker" / "reconnected to the broker", no lasting
#    "still cannot reach the broker".
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=10m | grep -E "connected to the broker|still cannot reach the broker|disconnected from the broker"
# 4. BOTH iam pods log "connected to the broker" after the IO error of the
#    roll, and no lasting "still cannot reach the broker".
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=10m | grep -iE "io error|connected to the broker|still cannot reach the broker|disconnected from the broker"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200.
6. Revocation path: NEEDS-MAX, not verified by this PR. With an administrator's
   credential, `POST /admin/set-user-admin` with
   `{"user_id": "<claude-probe's id>", "is_admin": false}`; expect
   `cached identity invalidated (D72)` with that `user_id` in BOTH gateway
   pods' logs.
7. Plan acceptance, a plain TCP client is refused: NEEDS-MAX, not verified by
   this PR (an agent may not start a probe pod). From a pod labelled
   `app: gateway` or `app: iam` (the only sources `nats-ingress` admits),
   connect to `nats:4222` without TLS and send `CONNECT {}`; expect the INFO
   line to carry `"tls_required":true` and the server to close the
   connection. The mechanism is `TLSRequired: tlsReq && !opts.AllowNonTLS`
   (`server/server.go:744`).

No-go: nats-0 not Ready, "TLS available for client connections", a gateway
pod at 0 on the consuming gauge, or an iam or gateway pod still logging
"still cannot reach the broker" after 2 minutes.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar`. Then revert the merge. The revert re-adds
`allow_non_tls: true`, so it is itself a nats-0 roll with the same loss
window; the TLS clients stay on TLS. If nats-0 stays at the new revision and
not Ready after the reverted template is applied, NEEDS-MAX:
`kubectl --context kind-yadgar -n yadgar delete pod nats-0` so the
StatefulSet recreates it at the reverted revision. Revert this before any
revert of B-N4.2.

## B-N5: the broker verifies every client's leaf (ledger 925)

**What the merge does.** In `applications/yadgar.yaml`, `platform.nats.tls`
moves to `clientAuth: "required"` and `config.nats.tls.merge` gains
`verify: true` and `ca_file: /etc/nats-certs/nats/ca.crt`. The pin stays
0.23.2. `verify` is nats-server's `RequireAndVerifyClientCert`
(`server/opts.go:5861-5862`, v2.14.6). It is not `verify_and_map`, so the
password `authorization` users stay the identity (`server/auth.go:926`
maps only under `tlsMap`); the leaf is a second control. `ca_file` is the
`ca.crt` cert-manager writes into `nats-tls` (Issuer `yadgar-internal-ca`,
also the issuer of `gateway-client-tls` and `iam-client-tls`). Platform 0.2.1
refuses `required` without both upstream keys. The parent refuses it unless
gateway and iam have `nats.tls.enabled` true and name a client leaf. In the
argocd gate, `broker_failures` now requires `verify` true and that `ca_file`
while no NATS hop is in `CLEARTEXT_HOPS`, and refuses both while one is.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 2 changed: `ConfigMap/nats-config` (`tls` gains
`verify: true` and `ca_file`, nothing else) and `StatefulSet/nats`
(`checksum/config` `d16bbe75…` → `5b75d784…`, and the reloader gains
`-config /etc/nats-certs/nats/ca.crt`). The `nats-tls` volume has no `items`,
so `ca.crt` is mounted. `kubectl --context kind-yadgar apply --dry-run=server`
accepts both.

**Pre-merge, measured 2026-10-10 02:47Z (after B-N4.3):** nats-0 2/2, logs
"TLS required for client connections". `yadgar_gateway_invalidation_consuming`
is 1 on both gateway pods. Both gateway and both iam pods log "connected to
the broker". The only pods with a `NATS_TLS_ENABLED` in any namespace are
those four, each "1". `gateway-client-tls` (CN `gateway-caller`) and
`iam-client-tls` (CN `iam-caller`) carry KU digitalSignature and EKU
clientAuth, and `openssl verify -purpose sslclient` against `nats-tls`
`ca.crt` returns OK for both (public certs only).

**Not measured: no client has presented its leaf to NATS live.** The broker
never asked for one before this step, and NATS has no optional mode to
observe it under. The evidence is the client repos' CI against a
`--tlsverify` nats-server with a test CA (gateway and iam `tests/nats_tls.rs`:
a presented leaf connects, no leaf is refused), the leaves' EKU and chain
above, and the render.

**What runs.** `nats-0` rolls once (one replica). The `tls` block is
hot-reloadable, so the old pod's reloader may apply `verify` before the roll
(not measured; harmless either way). gateway and iam do NOT roll; they
reconnect with TLS and their leaves. **Loss window:** lame duck 30 s plus
grace 10 s, then until the new nats-0 is Ready. iam's publishes queue in
async-nats's buffer and flush on reconnect; a flush that lands before the
gateway resubscribes is lost. The gateway's 30 s credential TTL bounds the
revocation lag.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
kubectl --context kind-yadgar -n yadgar logs nats-0 -c nats | grep -E "TLS (available|required) for client connections"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"   # 1 on both gateway pods
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=1h | grep "connected to the broker"
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; nats 2/2 on a new nats-0.
kubectl --context kind-yadgar -n yadgar get sts nats; kubectl --context kind-yadgar -n yadgar get pod nats-0
# 2. The live config verifies, and no client fails the handshake.
kubectl --context kind-yadgar -n yadgar get cm nats-config -o jsonpath='{.data.nats\.conf}' | grep -o '"tls":{[^}]*}'
kubectl --context kind-yadgar -n yadgar logs nats-0 -c nats | grep -iE "TLS handshake|certificate required|bad certificate|unknown authority"
# 3. Gateway consuming on BOTH pods: value 1 for each.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=10m | grep -E "connected to the broker|still cannot reach the broker|disconnected from the broker"
# 4. BOTH iam pods log "connected to the broker" after the roll.
kubectl --context kind-yadgar -n yadgar logs -l app=iam --since=10m | grep -iE "io error|connected to the broker|still cannot reach the broker|disconnected from the broker"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200.
6. Revocation path: NEEDS-MAX. With an administrator's credential,
   `POST /admin/set-user-admin` with
   `{"user_id": "<claude-probe's id>", "is_admin": false}`; expect
   `cached identity invalidated (D72)` with that `user_id` in BOTH gateway
   pods' logs.
7. Plan acceptance, NEEDS-MAX (an agent may not start a probe pod). From a
   pod labelled `app: gateway` or `app: iam` (the only sources `nats-ingress`
   admits), with the `nats` CLI:
   - TLS with the `nats-tls` CA but NO client leaf → refused in the
     handshake (`certificate required`).
   - TLS with a leaf from a freshly generated CA → refused
     (`unknown certificate authority` / `bad certificate`).

No-go: nats-0 not Ready, a gateway pod at 0 on the consuming gauge, a
"TLS handshake error" from a gateway or iam pod IP in nats-0's log, or an
iam or gateway pod still logging "still cannot reach the broker" after
2 minutes.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first. NEEDS-MAX:
`argocd app terminate-op yadgar`. Then revert the merge. The revert sets
`clientAuth: "off"` and drops `verify` and `ca_file`; it is itself a nats-0
roll with the same loss window. If nats-0 stays at the new revision and not
Ready after the reverted template is applied, NEEDS-MAX:
`kubectl --context kind-yadgar -n yadgar delete pod nats-0`. Revert this
before any revert of B-N4.3 or B-N4.2.

Break-glass, NEEDS-MAX, faster than a revert: suspend auto-sync on `yadgar`;
`kubectl --context kind-yadgar -n yadgar edit cm nats-config` → `verify:
false` (keep `ca_file`). The `tls` block is hot-reloadable, so the reloader
applies it without a roll. Then revert in git; that revert rolls nats-0.

## B-V4.1: the cache listens with TLS on 6380 beside plaintext 6379 (ledger 925)

**What the merge does.** In `applications/yadgar.yaml`, `platform.valkey.tls`
moves to `{ enabled: true, clientAuth: "off", plaintext: true }`. The pin
stays 0.23.2 (platform 0.2.1). The gateway keeps `valkey.tls.enabled: false`
and still dials `valkey:6379` in cleartext with the password; B-V4.2 turns it
on. In the argocd gate, a new `cache_failures` pins the server's posture: the
TLS args and files under `/etc/valkey/tls` from Secret `valkey-tls`, the boot
hash and the liveness hash check, `VALKEY_TLS_AUTH_CLIENTS` "no", port
`valkey-tls` 6380 on the Deployment, the Service and `valkey-ingress`, and,
while gateway/VALKEY is in `CLEARTEXT_HOPS`, port 6379 on all three.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 3 changed: `Deployment/valkey` (boot line
`sha256sum /etc/valkey/tls/tls.crt /etc/valkey/tls/tls.key /etc/valkey/tls/ca.crt > /run/valkey/tls.sha256`;
`--tls-port 6380`, `--tls-cert-file`, `--tls-key-file`, `--tls-ca-cert-file`,
`--tls-auth-clients "$VALKEY_TLS_AUTH_CLIENTS"`; env
`VALKEY_TLS_AUTH_CLIENTS=no`; liveness gains
`&& sha256sum -c --status /run/valkey/tls.sha256`; containerPort
`valkey-tls` 6380; the `valkey-tls` Secret volume at `/etc/valkey/tls`),
`Service/valkey` (port `valkey-tls` 6380) and `NetworkPolicy/valkey-ingress`
(gateway → 6380 beside 6379). `kubectl --context kind-yadgar apply
--dry-run=server` accepts all three.

The plan text names `/etc/valkey-tls/{tls.crt,ca.crt}` and `loaded.sha`.
platform 0.2.1 renders `/etc/valkey/tls/` and `tls.sha256`, and hashes
`tls.key` too. The render is what runs.

**Pre-merge, measured 2026-10-10 03:08Z (after B-N5 synced):** `yadgar`
Synced/Healthy. `Certificate/valkey-tls` Ready, issuer `yadgar-internal-ca`,
SANs `valkey`, `valkey.yadgar`, `valkey.yadgar.svc`,
`valkey.yadgar.svc.cluster.local`, EKU serverAuth, expires 2027-01-06. Secret
`valkey-tls` holds `ca.crt`, `tls.crt`, `tls.key`. valkey 1/1, 0 restarts.
Both gateway pods log `rate limiting enabled (D74)` with `addr` `valkey:6379`,
`"tls":false`, `"authenticated":true`. `yadgar_gateway_rate_limit_degraded_total`
is absent (registered lazily on the first degraded call).

**What runs.** `Recreate`: the old valkey pod stops, then the new one starts.
The cache is empty after. During the gap the gateway's rate limiter degrades
to its per-replica floor and counts `yadgar_gateway_rate_limit_degraded_total`.
The gateway's `redis` `ConnectionManager` reconnects on the next call
(gateway `src/limit/valkey.rs`); the gateway does not roll.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
kubectl --context kind-yadgar -n yadgar get certificate valkey-tls
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_rate_limit_degraded_total"
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; valkey 1/1 on a NEW pod, 0 restarts.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
# 2. The new pod listens on tcp, tls and unix.
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep -E "Ready to accept connections|TLS|tls|Failed|Error"
# 3. No Unhealthy / BackOff events on the new pod.
kubectl --context kind-yadgar -n yadgar get events --field-selector involvedObject.kind=Pod --sort-by=.lastTimestamp | grep valkey
# 4. The gateway still dials 6379 in cleartext (unchanged pods, no roll).
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=6h | grep "rate limiting enabled"
# 5. Degradation: absent, or no increase within 60 s of the new pod's Ready.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B1m%5D)"
```

6. Fresh login (`POST /auth/login`, estate C-01) answers 200.
7. TLS listener probe, NEEDS-MAX (never from a pod labelled `app: gateway`;
   such a pod takes real traffic):
   ```bash
   kubectl --context kind-yadgar -n yadgar port-forward pod/<new-valkey-pod> 16380:6380
   kubectl --context kind-yadgar -n yadgar get secret valkey-tls -o jsonpath='{.data.ca\.crt}' | base64 -d > /tmp/valkey-ca.crt
   nix shell nixpkgs#openssl -c openssl s_client -connect 127.0.0.1:16380 -servername valkey \
     -CAfile /tmp/valkey-ca.crt -verify_return_error </dev/null
   ```
   Expect `Verify return code: 0 (ok)` and subject `CN=valkey`. Then
   `valkey-cli --tls --cacert /tmp/valkey-ca.crt --sni valkey -h 127.0.0.1 -p 16380 PING`
   with no password → `NOAUTH`: the TLS listener answers, and the password
   still gates it.

No-go: valkey not 1/1 or restarting (a TLS or hash boot failure), an
Unhealthy event on the new pod, or the degradation counter still increasing
2 minutes after the new pod's Ready.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar`. Then revert the merge. The revert
is another `Recreate`: one more cache gap. Under `Recreate` the old pod is
already gone, so a new pod that crash-loops leaves the cache down and the
gateway on its floor until the revert syncs. Do NOT use the
`VALKEY_TLS_AUTH_CLIENTS` break-glass here: it does not turn TLS off.

## B-V4.2: the gateway dials the cache with TLS on 6380 (ledger 925)

**What the merge does.** It sets `gateway.valkey.tls.enabled: true` in
`applications/yadgar.yaml`. The pin stays 0.23.2. valkey is unchanged: TLS on
6380 beside plaintext 6379, `VALKEY_TLS_AUTH_CLIENTS` "no" (B-V4.1). gateway
v0.12.0 keeps the host half of `YADGAR_VALKEY_ADDR` (`valkey:6379`) and dials
`rediss://valkey:6380`; the port is fixed (`src/limit/valkey.rs:27`,
`TLS_PORT`). It trusts only the `valkey-tls` CA and presents its one shared
`gateway-client-tls` leaf, which valkey does not request yet (B-V5). The
server name is `valkey`, a SAN of `valkey-tls`. In the argocd gate,
gateway/VALKEY moves from `CLEARTEXT_HOPS` to `CLIENT_HOPS` (ADR-0890).
`CLEARTEXT_HOPS` is now empty and is kept; `cache_failures` no longer
requires 6379, so B-V4.3 may close it.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 1 changed, `Deployment/gateway`: `VALKEY_TLS_ENABLED` "0" →
"1"; `VALKEY_TLS_CA_FILE=/var/run/config/valkey-ca/ca.pem` from a new
`valkey-ca` volume (`valkey-tls`, `ca.crt`); `VALKEY_TLS_CLIENT_CERT_FILE` and
`VALKEY_TLS_CLIENT_KEY_FILE` from the existing `client-cert` volume
(`gateway-client-tls`). `kubectl --context kind-yadgar apply --dry-run=server`
accepts it.

**Pre-merge, measured 2026-10-10 (public certificates only):** the
`valkey-tls` `ca.crt` (CN `yadgar internal CA`, expires 2036-09-02) verifies
the `valkey-tls` leaf for host `valkey` with purpose sslserver, and verifies
the `gateway-client-tls` leaf (CN `gateway-caller`, EKU clientAuth, expires
2026-12-04) with purpose sslclient.

**What runs.** The gateway rolls (2 replicas, `maxSurge: 1`,
`maxUnavailable: 0`). valkey does not restart, so the cache keeps its
contents. **The readiness probe is a TCP socket on `http`, and the limiter
connects lazily on the first limited call**, so a failed TLS handshake does
NOT fail the boot or stop the rollout. It shows only as degraded calls:
`yadgar_gateway_rate_limit_degraded_total` rising and the log line "rate
limiting is DEGRADED". A missing or unreadable CA, certificate or key DOES
refuse the boot (the material is read when the limiter is built). The counter
registers lazily: `increase()` reads 0 when the series first appears, so read
the raw value per pod too. The first limited call on each new pod may count
once while it connects; a count still rising after that is the no-go.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey   # 1/1, B-V4.1's pod
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep "Ready to accept connections"   # tcp, tls, unix
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"   # 1 on both pods
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; gateway 2/2/2 on a new ReplicaSet; valkey NOT restarted.
kubectl --context kind-yadgar -n yadgar get deploy gateway
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
# 2. The new pods carry the switch.
kubectl --context kind-yadgar -n yadgar get deploy gateway \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="VALKEY_TLS_ENABLED")].value}{"\n"}'
# 3. Each NEW pod logs "rate limiting enabled (D74)" with "tls":true and
#    "authenticated":true. The addr field still reads valkey:6379: it is the
#    configured address, not the dialled port (6380).
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --since=10m | grep -E "rate limiting enabled|rate limiting is"
# 4. Degradation: absent, or at most one count per new pod, then flat for 60 s.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod,reason,outcome)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B1m%5D)"
# 5. The broker hop is unchanged: 1 on both new pods.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=yadgar_gateway_invalidation_consuming"
```

6. Fresh login (`POST /auth/login`, estate C-01) answers 200, and a
   `find_tasks` call answers. Both are limited calls, so they exercise the
   6380 dial; repeat a few times and re-read step 4.

No-go: a new gateway pod not Ready or restarting (a boot refusal on the TLS
material), the degraded counter still rising 2 minutes after the new pods are
Ready, any "rate limiting is UNAUTHENTICATED" line, or the consuming gauge at
0 on a new pod.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar`. Then revert the merge: the
gateway rolls back to cleartext `valkey:6379`, which valkey still serves.
valkey does not restart. **The revert is safe only while `plaintext: true`
(before B-V4.3).** After B-V4.3, reverting this alone leaves the gateway
dialling a closed port; revert B-V4.3 first.

## B-V4.3: the cache stops serving plaintext 6379 (ledger 925)

**What the merge does.** It sets `platform.valkey.tls.plaintext: false` in
`applications/yadgar.yaml`. The pin stays 0.23.2 (platform 0.2.1). valkey keeps
TLS on 6380 with `VALKEY_TLS_AUTH_CLIENTS` "no" (B-V4.1) and stops listening on
TCP 6379. The gateway is unchanged: it dials `rediss://valkey:6380` since
B-V4.2. In the argocd gate, `cache_failures` now requires 6379 to be ABSENT
from the Deployment, the Service and `valkey-ingress`, and the boot script to
say `--port 0`, while no VALKEY hop is in `CLEARTEXT_HOPS`. `CLEARTEXT_HOPS`
stays `{}`; deleting it is ADR-0890's follow-up.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 3 changed: `Deployment/valkey` (`--port 6379` → `--port 0`;
containerPort `valkey` 6379 removed), `Service/valkey` (port `valkey` 6379
removed) and `NetworkPolicy/valkey-ingress` (6380 only). After the merge, 6379
appears in the render only in the gateway's `YADGAR_VALKEY_ADDR`
(`valkey:6379`), whose port gateway v0.12.0 ignores when TLS is on.
`kubectl --context kind-yadgar apply --dry-run=server` accepts all three.

**What runs.** valkey is `Recreate`: the old pod stops, the cache empties, and
the new pod boots (about 5 s gap, measured at B-V4.1). Liveness and readiness
use the unix socket, so they do not depend on 6379. The gateway does not roll.
The first limited call on each gateway replica after the restart may count
once in `yadgar_gateway_rate_limit_degraded_total` (`reason="unreachable"`,
measured at B-V4.1) while it reconnects. A count still rising after that is
the no-go.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase
# The only valkey client: both gateway pods carry VALKEY_TLS_ENABLED=1.
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway \
  -o custom-columns=POD:.metadata.name,TLS:'.spec.containers[0].env[?(@.name=="VALKEY_TLS_ENABLED")].value'
kubectl --context kind-yadgar -n yadgar logs -l app=gateway --tail=-1 | grep "rate limiting enabled"   # "tls":true on each
kubectl --context kind-yadgar -n yadgar get networkpolicy valkey-ingress -o jsonpath='{.spec.ingress}{"\n"}'   # app=gateway only
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; valkey 1/1 on a NEW pod; gateway NOT rolled.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway
# 2. The new valkey pod is ready for tls and unix only: no tcp line for 6379.
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep "Ready to accept connections"
# 3. Service and policy carry 6380 only.
kubectl --context kind-yadgar -n yadgar get svc valkey -o jsonpath='{.spec.ports}{"\n"}'
kubectl --context kind-yadgar -n yadgar get networkpolicy valkey-ingress -o jsonpath='{.spec.ingress}{"\n"}'
# 4. Degradation: raw value per pod, and increase. At most one per gateway pod, then flat.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod,reason)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B1m%5D)"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200, and `find_tasks`
   answers. Both are limited calls. Repeat in 2-3 rounds and re-read step 4.

No-go: the new valkey pod not Ready or restarting, a `Ready to accept
connections tcp` line, or the degraded counter still rising after the first
count per gateway pod.

**Not verified by an agent.** NEEDS-MAX: `kubectl --context kind-yadgar -n
yadgar port-forward pod/<valkey pod> 16379:6379 16380:6380` (not a probe pod
labelled `app: gateway`, which joins the gateway Service instead of only
reaching valkey); then from the host, `nc -vz localhost 16379` is refused
(connection refused, not a timeout), and `nc -vz localhost 16380` connects.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar`. Then revert the merge. The revert
is another `Recreate` (one more cache gap) and re-opens 6379; the gateway
stays on TLS 6380. Revert this before any revert of B-V4.2: the parent refuses
`plaintext: false` with gateway's `valkey.tls.enabled` false.

## B-V5: the cache asks for a client leaf and verifies one that is presented (ledger 925)

**What the merge does.** It sets `platform.valkey.tls.clientAuth: "optional"` in
`applications/yadgar.yaml`. The pin stays 0.23.2 (platform 0.2.1), which maps
`optional` to `VALKEY_TLS_AUTH_CLIENTS` "optional", the value of valkey's
`--tls-auth-clients`. valkey then requests a client certificate in the TLS
handshake on 6380 and verifies a presented one against `ca.crt` in
`valkey-tls`. A client that presents none is still accepted. The gateway
presents `gateway-client-tls` (issuer `yadgar-internal-ca`, the same CA as
`valkey-tls`'s `ca.crt`). In the argocd gate, `cache_failures` now requires
"optional" while no VALKEY hop is in `CLEARTEXT_HOPS`, and "no" while any is.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 1 changed: `Deployment/valkey` (`VALKEY_TLS_AUTH_CLIENTS`
"no" → "optional", nothing else). `kubectl --context kind-yadgar apply
--dry-run=server` accepts it.

**What runs.** valkey is `Recreate`: the old pod stops, the cache empties, and
the new pod boots (about 5 s gap, measured at B-V4.1 and B-V4.3). The gateway
does not roll. The first limited call on each gateway replica after the
restart may count once in `yadgar_gateway_rate_limit_degraded_total`
(`reason="unreachable"`) while it reconnects. A count still rising after that
is the no-go: under "optional", a presented leaf that valkey cannot verify
fails the handshake, so every reconnect would fail.

**What valkey shows.** valkey 9.1.1 has no INFO or `CLIENT LIST` field for a
client certificate. In its source (`networking.c`, read, not measured), a
failed handshake logs `Error accepting a client connection: ...` at WARNING,
the default log level; the B-V4.3 pod logged 0 such lines (measured
2026-10-10). So the default evidence for B-V6 is: limited calls succeed, the
degraded counter stays flat, and the new pod logs no such line. That proves
no presented leaf failed; it does not prove a leaf was presented. Two things
do: B-V6 itself (a client with no leaf is refused), and valkey's
`tls-auth-clients-user` (below).

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
# The only valkey client: both gateway pods carry VALKEY_TLS_ENABLED=1 and a client cert file.
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway \
  -o 'custom-columns=POD:.metadata.name,TLS:.spec.containers[0].env[?(@.name=="VALKEY_TLS_ENABLED")].value,CERT:.spec.containers[0].env[?(@.name=="VALKEY_TLS_CLIENT_CERT_FILE")].value'
# The client leaf and the server CA have the same issuer.
kubectl --context kind-yadgar -n yadgar get certificate gateway-client-tls valkey-tls \
  -o 'custom-columns=NAME:.metadata.name,ISSUER:.spec.issuerRef.name,READY:.status.conditions[0].status'
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; valkey 1/1 on a NEW pod; gateway NOT rolled.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway
# 2. The env is "optional"; the pod is ready for tls and unix only.
kubectl --context kind-yadgar -n yadgar get deploy valkey \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="VALKEY_TLS_AUTH_CLIENTS")].value}{"\n"}'
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep "Ready to accept connections"
# 3. No failed handshake on the new pod.
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep -c "Error accepting a client connection"   # 0
# 4. Degradation: raw value per pod, and increase. At most one more per gateway pod, then flat.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod,reason)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B1m%5D)"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200, and `find_tasks`
   answers. Both are limited calls. Repeat in 2-3 rounds and re-read steps 3
   and 4.

No-go: the new valkey pod not Ready or restarting, an `Error accepting a
client connection` line, or the degraded counter still rising after the
first count per gateway pod.

**Not verified by an agent.** NEEDS-MAX, a port-forward to the new pod (it
dials inside the pod, so it tests the listener, not the NetworkPolicy):
`kubectl --context kind-yadgar -n yadgar port-forward pod/<new-valkey-pod> 16380:6380`.
Then `openssl s_client -msg -connect 127.0.0.1:16380 -servername valkey
-CAfile <valkey-tls ca.crt>` with no client cert completes the handshake, and
its `-msg` trace shows a `CertificateRequest` from the server (valkey 9.1.1
sends no CA name list, so s_client prints `No client certificate CA names
sent`). With a self-signed client cert and key (`-cert`, `-key`), the handshake
is refused: a certificate that does not verify fails under "optional". Do not
use the gateway's own key outside its pod.

**Optional positive proof (NEEDS-MAX, a live change).** `tls-auth-clients-user`
is runtime-modifiable. With it set to `CN`, valkey reads the CN of a client
certificate that VERIFIED. No ACL user is named `gateway-caller`, so the
connection stays on its password login and valkey adds an `ACL LOG` entry with
reason `tls-cert` and username `gateway-caller` (`tls.c` `tlsGetPeerUser`,
`networking.c`, `acl.c`; read, not measured). From inside the valkey pod:
`VALKEYCLI_AUTH="$(cat /etc/valkey/auth/password)" valkey-cli -s /run/valkey/valkey.sock`
(from platform 0.2.3 the container has no `VALKEYCLI_AUTH` in its `env`; ledger 1437), then
`CONFIG SET tls-auth-clients-user CN`. valkey reads the CN only when a
connection is accepted, and the gateway keeps one connection open, so force
one reconnect: `CLIENT LIST TYPE normal` names the gateway's address, and
`CLIENT KILL ADDR <ip:port>` drops it (the next limited call may count once as
degraded). Make one limited call, then `ACL LOG 10`, then
`CONFIG SET tls-auth-clients-user off`. An entry naming `gateway-caller` is
the leaf presented and verified. The next `Recreate` also resets the
setting. Never create a user with that name: it would log the gateway in
with that user's rights.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar`. Then revert the merge. The revert
is another `Recreate` (one more cache gap) and sets `VALKEY_TLS_AUTH_CLIENTS`
back to "no". Break-glass without a release: the env var alone moves valkey's
mode, but Argo CD self-heal would put it back; a revert is the durable path.
Revert this before any revert of B-V4.2: the parent refuses `clientAuth`
"optional" with gateway's `valkey.tls.enabled` false.

## B-V6: the cache requires a client leaf (ledger 925)

**What the merge does.** It sets `platform.valkey.tls.clientAuth: "required"` in
`applications/yadgar.yaml`. The pin stays 0.23.2 (platform 0.2.1), which maps
`required` to `VALKEY_TLS_AUTH_CLIENTS` "yes", the value of valkey's
`--tls-auth-clients`. In valkey 9.1.1 (`tls.c`), "yes" is `SSL_VERIFY_PEER` with
`SSL_VERIFY_FAIL_IF_NO_PEER_CERT`: a client with no leaf fails the handshake on
6380, and a presented leaf must verify against `ca.crt` in `valkey-tls`. valkey
checks no hostname. The gateway, the only valkey client, presents
`gateway-client-tls` (issuer `yadgar-internal-ca`, the same CA as `valkey-tls`'s
`ca.crt`, EKU client auth). In the argocd gate, `cache_failures` now requires
"yes" while no VALKEY hop is in `CLEARTEXT_HOPS`, and "no" while any is.

Measured 2026-10-10 with helm 3.18.4 at 0.23.2 (K3): 90 → 90 objects, 0
added, 0 removed, 1 changed: `Deployment/valkey` (`VALKEY_TLS_AUTH_CLIENTS`
"optional" → "yes", nothing else). `kubectl --context kind-yadgar apply
--dry-run=server` accepts it.

**What runs.** valkey is `Recreate`: the old pod stops, the cache empties, and
the new pod boots (about 5 s gap, measured at B-V4.1, B-V4.3 and B-V5). The
gateway does not roll. The first limited call on each gateway replica after the
restart may count once in `yadgar_gateway_rate_limit_degraded_total`
(`reason="unreachable"`) while it reconnects. A count still rising after that
is the no-go: under "yes", a gateway that presents no leaf is refused on every
reconnect.

**What this proves.** Under B-V5 ("optional") the go/no-go proved that no
presented leaf failed. Under "yes" a client with no leaf is refused, so limited
calls that keep succeeding prove the gateway presents its leaf and that the leaf
verifies.

### Before this merge — read-only (`--context kind-yadgar` on every line)

```bash
kubectl --context kind-yadgar -n argocd get application yadgar \
  -o 'custom-columns=REV:.spec.source.targetRevision,SYNC:.status.sync.status,HEALTH:.status.health.status,OP:.status.operationState.phase'
# B-V5 is live: valkey env "optional", 0 failed handshakes.
kubectl --context kind-yadgar -n yadgar get deploy valkey \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="VALKEY_TLS_AUTH_CLIENTS")].value}{"\n"}'
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep -c "Error accepting a client connection"   # 0
```

### After this merge — go/no-go, read-only

```bash
# 1. yadgar Synced/Healthy, operation Succeeded; valkey 1/1 on a NEW pod; gateway NOT rolled.
kubectl --context kind-yadgar -n yadgar get pods -l app.kubernetes.io/name=valkey
kubectl --context kind-yadgar -n yadgar get pods -l app=gateway
# 2. The env is "yes"; the pod is ready for tls and unix only.
kubectl --context kind-yadgar -n yadgar get deploy valkey \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="VALKEY_TLS_AUTH_CLIENTS")].value}{"\n"}'
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep "Ready to accept connections"
# 3. No failed handshake on the new pod.
kubectl --context kind-yadgar -n yadgar logs deploy/valkey | grep -c "Error accepting a client connection"   # 0
# 4. Degradation: raw value per pod, and increase. At most one more per gateway pod, then flat.
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=sum%20by%20(pod,reason)(yadgar_gateway_rate_limit_degraded_total)"
kubectl --context kind-yadgar get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/query?query=increase(yadgar_gateway_rate_limit_degraded_total%5B1m%5D)"
```

5. Fresh login (`POST /auth/login`, estate C-01) answers 200, and `find_tasks`
   answers. Both are limited calls. Repeat in 3 rounds and re-read steps 3
   and 4.

No-go: the new valkey pod not Ready or restarting, an `Error accepting a
client connection` line, or the degraded counter still rising after the first
count per gateway pod. Read steps 1-5 BEFORE the probe below: the probe adds
one such line by design.

**Not verified by an agent.** NEEDS-MAX, a port-forward to the new pod (it
dials inside the pod, so it tests the listener, not the NetworkPolicy):
`kubectl --context kind-yadgar -n yadgar port-forward pod/<new-valkey-pod> 16380:6380`.
Then `openssl s_client -connect 127.0.0.1:16380 -servername valkey
-CAfile <valkey-tls ca.crt>` with no client cert is refused. Under TLS 1.3 the
client sends its empty Certificate after the server's Finished, so s_client
prints `CONNECTED` and the handshake summary first; the refusal is the alert
that follows (`alert certificate required` or a closed read). The server logs
one `Error accepting a client connection` line for it (`networking.c`, read,
not measured). That line is the probe's own and is not a no-go. Do not use the gateway's own key outside its pod.

### Rollback — a revert

If `yadgar`'s operation is still Running or retrying, end it first.
NEEDS-MAX: `argocd app terminate-op yadgar`. Then revert the merge. The revert
is another `Recreate` (one more cache gap) and sets `VALKEY_TLS_AUTH_CLIENTS`
back to "optional". Break-glass without a release: the env var alone moves
valkey's mode, but Argo CD self-heal would put it back; a revert is the durable
path. Revert this before any revert of B-V5, and B-V5 before any revert of
B-V4.2: the parent refuses `clientAuth` "optional" or "required" with gateway's
`valkey.tls.enabled` false.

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
