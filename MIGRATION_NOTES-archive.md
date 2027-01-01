# Migration notes: archive

Sections moved unchanged from `MIGRATION_NOTES.md` (yaadgaar #1520), because that file reached the 500 KiB limit of `check-added-large-files`. They are kept in their original order. Newer sections, and the standing runbooks, stay in `MIGRATION_NOTES.md`.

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
