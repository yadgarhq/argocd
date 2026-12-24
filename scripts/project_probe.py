#!/usr/bin/env python3
"""The 785 refusal-counter probe: front-door coverage of gateway -> project -> project-db.

GATEWAY 0.17.0 (yadgarhq/docs `plans/projects-refactor-2026-12-22.md`, PX8).
`gateway.projectValidation.mode` is gone (OQ2): name resolution is always
enforced, so a name the registry does not hold for the caller is always
REFUSED, never served. A well-formed name with no registered ancestor and no
seeded root is `PROJECT_UNREGISTERED_PERSONAL` (R4); nothing emits
`PROJECT_UNRESOLVABLE` any more; and a foreign `local/<seg>/` claim is no
longer a class of its own (`member::is_foreign_private` is deleted), so this
probe sends none and reads no `GET /auth/whoami`.

The routine run sends one authenticated, read-only MCP call carrying a project
claim nobody registered, then checks that the matching
`yadgar_gateway_project_refusal_total{reason}` rose in Prometheus (`--leg-c`
sends one call per reason class; see below). The plan is yadgarhq/docs
`plans/settled-state-smoke-gate.md`, stage 6. It runs on the argocd-verify
runner (ADR-0840), from `project-probe.yaml` there.

    project_probe.py --edge-ca ROOT_PEM [--trial unregistered-personal | --trial no-token | --leg-c]

THE STEPS, in order:
  1. Read estate's `smoke.yaml` runs. A `smoke` job already running makes the
     run INCONCLUSIVE and nothing is sent.
  2. Read, per pod and in ONE instant query, the refusal counter and
     `yadgar_gateway_project_registry_loaded` from Prometheus directly
     (`prometheus-server.observability.svc:80`), never through the API
     server's Service proxy: the verifier role has no `services/proxy` and
     must not gain it (plan M10).
  3. Log in at the edge (`/auth/login`, user `estate-probe`, password from
     `ESTATE_PROBE_PASSWORD`) and send `tools/call find_tasks` with
     `X-Yadgar-Project: local/probe-never-registered`. The answer must be the
     refusal that claim earns (THE ANSWER below).
  4. Poll Prometheus every 15 s for up to 120 s until the per-pod sum rises.
  5. Read estate's runs again; a `smoke` job that ran inside the window makes
     the run INCONCLUSIVE.

WHY `find_tasks`. The gateway serves five task tools; three write
(create_task, edit_task, transition_task) and `read_task` needs an id. The
gateway counts and refuses the claim during attestation, before any tool work.
`find_tasks` with `page_size: 1` lists and creates nothing even if a gateway
ever served it.

WHY ONE QUERY. "No series" counts as 0 only when `registry_loaded == 1` is
present for the same pod IN THE SAME READ: the gateway registers the refusal
counter lazily, so a fresh pod carries the gauge and no counter series at all
(measured 2026-10-03). Reading both names in one instant query makes "same
read" literal: one evaluation timestamp, one scrape state.

PER POD, NEVER A BARE `increase()` (ADR-0620). A pod present in both reads must
not decrease; a decrease is a reset, contributes nothing and is reported. A pod
new since the first read counts from 0. A pod gone by the last read is reported.

THE ANSWER (`answer_ok`). A 4xx JSON-RPC error whose `data.reason` is the class
the claim earns (`http/answer.rs` `project_answer`: 400, or 403 for
`PROJECT_NOT_MEMBER`). The counter must rise too. A served call, a refusal with
any other reason or none, and any refusal outside 4xx are FAIL. The one
exception is leg (c)'s no_grant arm under `orgGrants: counting` (below).

THE VERDICT:
  PASS          the answer is the PERSONAL refusal and
                `PROJECT_UNREGISTERED_PERSONAL` rose by at least 1.   exit 0
  INCONCLUSIVE  an estate `smoke` job overlapped, or no rise and a
                reset or vanished pod could have hidden it.           exit 0
  FAIL          no rise; a served call; a 401, a 5xx or any other
                answer that is not the expected refusal; Prometheus
                or the GitHub API unreachable; no pod with
                `registry_loaded == 1`; a pod whose value is unknown. exit 1

THE TRIALS (stage 6 acceptance 2 and 3):
  --trial unregistered-personal is the red trial OF the routine's
      `PROJECT_UNREGISTERED_PERSONAL` assertion (the name is kept because
      argocd-verify's `project-probe.yaml` offers it). It sends the ORG claim,
      `yadgarhq/probe-never-registered`, which counts
      `PROJECT_UNREGISTERED_ORG`, so the routine assertion must fail. The
      trial is VALID only when `PROJECT_UNREGISTERED_ORG` rose and
      `PROJECT_UNREGISTERED_PERSONAL` did not, with no reset, unknown or
      vanished pod on it: exit 3 (red, as designed). Anything else is exit 2
      (the trial proved nothing). An answer that is not the ORG refusal is
      exit 1.
  --trial no-token sends the call with no bearer token. The trial is VALID
      only when the call answered 401 AND every reason's rise is 0 with no
      reset, unknown or vanished pod: exit 3 (red, as designed). Any other
      status, or any counter movement, is exit 2. A read that fails is exit 1.

LEG (C), `--leg-c` (ledger 1624; yadgarhq/docs `plans/project-validation.md`
stage 5). One deliberate probe per reason class a probe can reach, in one
login, then a poll until every class's counter rose:

  PROJECT_UNREGISTERED_PERSONAL  find_tasks   local/probe-never-registered
  PROJECT_UNREGISTERED_ORG       find_tasks   yadgarhq/probe-never-registered
  PROJECT_INVALID                find_tasks   probe-invalid/
  PROJECT_ARCHIVED               create_task  estate/probe-archived
  PROJECT_NOT_MEMBER (no_grant)  find_tasks   yadgarhq/docs

  - PERSONAL needs no row named `local/probe-never-registered` owned by the
    probe user. The probe cannot read private rows (its egress never reaches
    namespace `yadgar`), so such a row shows as PERSONAL not rising, and the
    failure says so.
  - no_grant (team access stage 9) is a declared org row the probe user holds
    no grant on: the probe user is in `estate-runners`, which grants `estate`
    only (ADR-0966 B). It is MODE-AWARE on `orgGrants`, read from the
    Application (`declared_org_grants`; no line is the chart default,
    `counting`). Under `enforcing` it is refused HTTP 403 `PROJECT_NOT_MEMBER`,
    `refusal_total{reason="PROJECT_NOT_MEMBER"}` must rise, and the shadow
    counter must NOT rise. Under `counting` the call is SERVED and
    `grant_shadow_total{verdict="no_grant"}` must rise instead.
  - ORG needs the root `yadgarhq` declared and the claim itself undeclared:
    the walk then lands on the anchor (`classify.rs`, ADR-0673).
  - INVALID: a trailing `/` fails the grammar before any resolution.
  - ARCHIVED needs `estate/probe-archived` to be an ARCHIVED row, which the
    seeder makes by declaring the path once and then removing it (ADR-0934).
    It sits under `estate`, the root `estate-runners` holds (ADR-0966), so the
    grant check passes and the archived check answers. A write to an archived
    project is always refused at 0.17.0. The call is `create_task` WITHOUT
    `title`, so even a gateway that let the claim through writes nothing. A
    SERVED success on this arm means a task WAS written; the run fails and
    prints the task's id.
  - `PROJECT_REGISTRY_UNAVAILABLE` is not probed: it needs the registry down.

Exit 0 only when every arm answered as expected AND every class's counter rose
per pod. Anything else is exit 1, INCONCLUSIVE included (a smoke overlap, a
reset or a vanished pod): leg (c) needs a clean proof, so dispatch again.
`project-probe.yaml` names these runs `project-probe leg-c`, and
`preflip_gate.py` reads the newest one.

NEVER PRINTED: the password and the bearer token.

Standard library only: the pre-commit hook that runs the tests installs pytest
and PyYAML and nothing else.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import http.client
import json
import math
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Protocol

REFUSALS = "yadgar_gateway_project_refusal_total"
# The `orgGrants` counting series (plans/team-access.md section 5): it rises
# only while `gateway.projectValidation.orgGrants` is `counting`.
SHADOW = "yadgar_gateway_project_grant_shadow_total"
LOADED = "yadgar_gateway_project_registry_loaded"
PERSONAL = "PROJECT_UNREGISTERED_PERSONAL"
UNREGISTERED_ORG = "PROJECT_UNREGISTERED_ORG"
INVALID = "PROJECT_INVALID"
ARCHIVED = "PROJECT_ARCHIVED"
NOT_MEMBER = "PROJECT_NOT_MEMBER"  # gateway `src/project/refusal.rs` Reason::NotMember
REASONS = (PERSONAL, UNREGISTERED_ORG, INVALID, ARCHIVED, NOT_MEMBER)
# The no_grant arm's counter under `orgGrants: counting`, held in `Reading.refusals`
# beside the reasons under a key no reason can equal.
SHADOW_NO_GRANT = "shadow:no_grant"
# A declared org row the probe user holds no grant on (the probe user is in
# `estate-runners`, which grants `estate` only; ADR-0966 B).
NO_GRANT_CLAIM = "yadgarhq/docs"

# The routine claim and leg (c)'s PERSONAL arm. `local` is the reserved root,
# never a seeded one, and no row holds this name, so gateway 0.17.0's
# `classify` finds no hit and answers `UnregisteredPersonal` (R4). PX8: no
# `local/<seg>/` claim is sent.
PERSONAL_CLAIM = "local/probe-never-registered"
# Leg (c)'s further claims; see the docstring for why each reaches its class.
# `scripts/gates/test_probe_claims.py` binds them to the declared registry.
# `ARCHIVED_ON_PURPOSE` in `test_yadgar_application.py` is imported from
# `ARCHIVED_CLAIM` and `RETIRED_ARCHIVED_CLAIMS`, so the declaration can never
# re-declare either archived row.
#
# THE ARCHIVED ARM LIVES UNDER `estate/` (team access stage 9 step 3, ADR-0966).
# The probe user is in `estate-runners`, which holds `readWrite` on `estate`
# only. Under `orgGrants: enforcing` the grant check precedes the archived
# check, so an archived row under `yadgarhq` would count PROJECT_NOT_MEMBER.
# argocd#155 declared `estate/probe-archived` and argocd#156 removed it, so the
# seeder archived it. The retired row `yadgarhq/probe-archived` (argocd#112,
# argocd#114) stays archived and undeclared.
ORG_CLAIM = "yadgarhq/probe-never-registered"
INVALID_CLAIM = "probe-invalid/"
ARCHIVED_CLAIM = "estate/probe-archived"
RETIRED_ARCHIVED_CLAIMS = ("yadgarhq/probe-archived",)

# argocd's own Application, beside this script in the same checkout (the
# argocd-verify workflow checks argocd out at one sha and runs this file there).
APPLICATION = Path(__file__).resolve().parents[1] / "applications" / "yadgar.yaml"

COUNTING, ENFORCING = "counting", "enforcing"
# The ONLY form of the `projectValidation` line leg (c) reads, matched whole
# after stripping indentation. `scripts/gates/test_project_validation_render.py`
# pins the enforcing one (`PROJECT_VALIDATION_LINE`). No line at all is the
# gateway chart's default, `counting`. Anything else mentioning
# `projectValidation` outside a comment fails the run closed; a `mode:` there
# is named as removed, because gateway 0.17.0 refuses to render it.
ORG_GRANTS_LINE = re.compile(r"projectValidation: \{ orgGrants: (counting|enforcing) \}")
# memory P8: `memory-db` states its own `projectValidation` (ADR-1672), which is
# memory-db's knob and not the gateway's. Its block is skipped by name: it opens
# on a bare `memory-db:` key line and ends on the first non-blank, non-comment
# line indented no deeper than that key, whatever that line holds. Every other
# line still counts, so a second gateway-level line fails closed as before.
OWN_SECTION_KEY = re.compile(r"( *)([A-Za-z0-9-]+):\s*")
OWN_PROJECT_VALIDATION_SECTIONS = frozenset({"memory-db"})

QUERY = f'{{__name__=~"{REFUSALS}|{SHADOW}|{LOADED}",namespace="yadgar",app="gateway"}}'

PROTOCOL_VERSION = "2026-07-28"  # gateway `src/mcp.rs` PROTOCOL_VERSION
TOOL = "find_tasks"
WRITE_TOOL = "create_task"


@dataclasses.dataclass(frozen=True)
class Arm:
    reason: str
    claim: str
    tool: str
    arguments: dict


def leg_c_arms(org_grants: str = COUNTING) -> tuple[Arm, ...]:
    """Leg (c)'s arms, one per probed reason.

    The last arm is MODE-AWARE (team access stage 9): `find_tasks` on a declared
    row the probe user has no grant on. Under `orgGrants: counting` the call is
    served and `grant_shadow_total{verdict="no_grant"}` rises; under `enforcing`
    it is refused 403 `PROJECT_NOT_MEMBER` and the refusal counter rises.
    """
    return (
        Arm(PERSONAL, PERSONAL_CLAIM, TOOL, {"page_size": 1}),
        Arm(UNREGISTERED_ORG, ORG_CLAIM, TOOL, {"page_size": 1}),
        Arm(INVALID, INVALID_CLAIM, TOOL, {"page_size": 1}),
        # NO `title`: the one argument whose absence makes the write a no-op.
        Arm(ARCHIVED, ARCHIVED_CLAIM, WRITE_TOOL, {}),
        Arm(NOT_MEMBER if org_grants == ENFORCING else SHADOW_NO_GRANT, NO_GRANT_CLAIM, TOOL, {"page_size": 1}),
    )

PASS, FAIL, INCONCLUSIVE = "PASS", "FAIL", "INCONCLUSIVE"
EXIT_PASS, EXIT_FAIL, EXIT_TRIAL_INVALID, EXIT_TRIAL_RED = 0, 1, 2, 3


class ProbeError(Exception):
    """A read or a call that could not be made. Always a FAIL."""


def say(line: str) -> None:
    print(f"project-probe: {line}", flush=True)


# --- Prometheus ---------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Reading:
    loaded: dict[str, float]
    refusals: dict[tuple[str, str], float]

    def pods(self) -> set[str]:
        return set(self.loaded) | {pod for pod, _ in self.refusals}

    def value(self, pod: str, reason: str) -> float | None:
        """The counter, 0 for no series beside a live gauge, else unknown."""
        if (pod, reason) in self.refusals:
            return self.refusals[(pod, reason)]
        if self.loaded.get(pod) == 1:
            return 0.0
        return None

    def render(self) -> str:
        rows = []
        for pod in sorted(self.pods()):
            values = " ".join(f"{r}={self.refusals.get((pod, r), '-')}" for r in REASONS + (SHADOW_NO_GRANT,))
            rows.append(f"{pod}[loaded={self.loaded.get(pod, '-')} {values}]")
        return " ".join(rows)


def parse_reading(body: dict) -> Reading:
    if body.get("status") != "success" or body.get("data", {}).get("resultType") != "vector":
        raise ProbeError(f"prometheus answered {body.get('status')!r}: {body.get('error', 'not a vector')}")
    loaded: dict[str, float] = {}
    refusals: dict[tuple[str, str], float] = {}
    for sample in body["data"]["result"]:
        metric, value = sample["metric"], float(sample["value"][1])
        pod = metric.get("pod")
        if not pod:
            continue
        if metric.get("__name__") == LOADED:
            loaded[pod] = value
        elif metric.get("__name__") == REFUSALS and metric.get("reason"):
            refusals[(pod, metric["reason"])] = value
        elif metric.get("__name__") == SHADOW and metric.get("verdict") == "no_grant":
            refusals[(pod, SHADOW_NO_GRANT)] = value
    if not any(v == 1 for v in loaded.values()):
        raise ProbeError(
            f"no gateway pod reports {LOADED} == 1: the scrape is dead or no registry has loaded, "
            "so an absent counter cannot be read as 0"
        )
    return Reading(loaded, refusals)


@dataclasses.dataclass
class Delta:
    rise: float = 0
    resets: list[str] = dataclasses.field(default_factory=list)
    unknown: list[str] = dataclasses.field(default_factory=list)
    missing: list[str] = dataclasses.field(default_factory=list)


def compare(before: Reading, after: Reading, reason: str) -> Delta:
    delta = Delta()
    for pod in sorted(after.pods()):
        now = after.value(pod, reason)
        then = before.value(pod, reason) if pod in before.pods() else 0.0
        if now is None or then is None:
            delta.unknown.append(pod)
        elif now < then:
            delta.resets.append(pod)
        else:
            delta.rise += now - then
    delta.missing = sorted(before.pods() - after.pods())
    return delta


@dataclasses.dataclass(frozen=True)
class Verdict:
    kind: str
    message: str


def moved(deltas: dict[str, Delta]) -> str:
    rose = [f"{r} +{d.rise:g}" for r, d in deltas.items() if d.rise > 0]
    return ", ".join(rose) if rose else "no series moved"


def evaluate(expected: str, deltas: dict[str, Delta]) -> Verdict:
    d = deltas[expected]
    if d.rise >= 1:
        return Verdict(PASS, f"{expected} rose by {d.rise:g}")
    if d.unknown:
        return Verdict(FAIL, f"{expected} did not rise and pods {d.unknown} have no counter and no live gauge")
    if d.resets or d.missing:
        return Verdict(
            INCONCLUSIVE,
            f"inconclusive: {expected} did not rise, and a reset {d.resets} or a vanished pod {d.missing} "
            "could have hidden the probe's increment",
        )
    return Verdict(FAIL, f"expected {expected} to rise and it did not; moved: {moved(deltas)}")


def trial_valid(deltas: dict[str, Delta]) -> bool:
    """The red trial: ORG rose and the routine's PERSONAL series did not, cleanly."""
    o, p = deltas[UNREGISTERED_ORG], deltas[PERSONAL]
    return o.rise >= 1 and p.rise == 0 and not (p.resets or p.unknown or p.missing)


# --- estate's smoke runs ------------------------------------------------------


def parse_time(value: str | None) -> float | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def job_overlaps(job: dict, start: float, end: float) -> bool:
    """A `smoke` job (the rows, on `estate-front`) that ran inside [start, end]."""
    if job.get("name") != "smoke" or job.get("conclusion") == "skipped":
        return False
    if job.get("status") not in ("in_progress", "completed"):
        return False
    started = parse_time(job.get("started_at"))
    if started is None or started > end:
        return False
    completed = parse_time(job.get("completed_at"))
    return completed is None or completed >= start


def smoke_overlaps(transport: "Transport", repo: str, workflow: str, start: float, end: float) -> list[int]:
    runs = transport.github_get(f"/repos/{repo}/actions/workflows/{workflow}/runs?per_page=20")
    listed = runs.get("workflow_runs", [])
    say(f"estate runs read: {len(listed)} recent {workflow} runs")
    hits = []
    for run in listed:
        updated = parse_time(run.get("updated_at"))
        if run.get("status") == "completed" and updated is not None and updated < start:
            continue
        jobs = transport.github_get(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
        if any(job_overlaps(j, start, end) for j in jobs.get("jobs", [])):
            hits.append(run["id"])
    return hits


# --- the network --------------------------------------------------------------


class Transport(Protocol):
    def prom_query(self, query: str) -> dict: ...
    def github_get(self, path: str) -> dict: ...
    def edge_post(self, path: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]: ...


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to a fixed address, with SNI and Host set to the edge's name.

    The verifier runner has no `hostAliases` entry for `gateway.yadgar.internal`,
    so the name is never resolved: the socket dials the `yadgar-edge` Service
    address and the TLS session still verifies the name against estate's root.
    """

    def __init__(self, address: str, host: str, port: int, context: ssl.SSLContext, timeout: float):
        super().__init__(host, port, context=context, timeout=timeout)
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Network:
    def __init__(self, args: argparse.Namespace, env: dict[str, str]):
        self.args = args
        self.github_token = env.get("GITHUB_TOKEN", "")

    def prom_query(self, query: str) -> dict:
        url = f"{self.args.prometheus_url}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                return json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ProbeError(f"prometheus unreachable at {self.args.prometheus_url}: {e}") from e

    def github_get(self, path: str) -> dict:
        request = urllib.request.Request(f"https://api.github.com{path}", headers={"Accept": "application/vnd.github+json"})
        if self.github_token:
            request.add_header("Authorization", f"Bearer {self.github_token}")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ProbeError(f"github {path}: {e}") from e

    def edge_post(self, path: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        return self._edge("POST", path, {"content-type": "application/json", **headers}, body)

    def _edge(self, method: str, path: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        context = ssl.create_default_context(cafile=self.args.edge_ca)
        conn = _PinnedHTTPS(self.args.edge_address, self.args.edge_host, self.args.edge_port, context, 30)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        except (OSError, http.client.HTTPException) as e:
            raise ProbeError(f"edge {self.args.edge_address}:{self.args.edge_port} {path}: {e}") from e
        finally:
            conn.close()


def declared_org_grants(application: Path) -> str:
    """The `orgGrants` knob argocd declares for the gateway; `counting` when absent (the chart default). Fails closed.

    Standard library only, so an exact text match on the one line the render
    gate pins rather than a YAML parse. Raises `ProbeError` when the file cannot
    be read, or when any non-comment line mentions `projectValidation` in a form
    `ORG_GRANTS_LINE` does not name, or when more than one does. Lines inside an
    `OWN_PROJECT_VALIDATION_SECTIONS` block are another chart's knob and skipped.
    """
    try:
        text = application.read_text()
    except OSError as e:
        raise ProbeError(f"cannot read the declared orgGrants from {application}: {e}") from e
    found = []
    skip_indent = None
    for line in text.splitlines():
        content = line.strip()
        if not content or content.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if skip_indent is not None:
            if indent > skip_indent:
                continue
            skip_indent = None
        own = OWN_SECTION_KEY.fullmatch(line)
        if own and own.group(2) in OWN_PROJECT_VALIDATION_SECTIONS:
            skip_indent = len(own.group(1))
            continue
        if "projectValidation" in line:
            found.append(content)
    matches = [ORG_GRANTS_LINE.fullmatch(line) for line in found]
    if len(found) > 1 or any(m is None for m in matches):
        removed = " (`mode` is removed at gateway 0.17.0)" if any("mode:" in line for line in found) else ""
        raise ProbeError(
            f"{application}: cannot read the declared projectValidation from {found!r}{removed}; "
            "expected exactly one line `projectValidation: { orgGrants: counting|enforcing }` or none"
        )
    return matches[0].group(1) if matches else COUNTING


def mcp_call(token: str | None, claim: str, tool: str = TOOL, arguments: dict | None = None) -> tuple[dict[str, str], bytes]:
    # `mcp-name` and the body's `name` are ONE value: the gateway cross-checks
    # the mirror header against the body (`http/gate.rs`).
    headers = {
        "mcp-protocol-version": PROTOCOL_VERSION,
        "mcp-method": "tools/call",
        "mcp-name": tool,
        "x-yadgar-project": claim,
    }
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool,
            "arguments": {"page_size": 1} if arguments is None else arguments,
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    return headers, json.dumps(body).encode()


# --- the run ------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--edge-ca", required=True, help="estate's committed edge root (ca/root.pem)")
    p.add_argument("--edge-address", default="10.96.0.100", help="Service yadgar-edge, pinned in manifests/estate-front/edge-service.yaml")
    p.add_argument("--edge-port", type=int, default=443)
    p.add_argument("--edge-host", default="gateway.yadgar.internal")
    p.add_argument("--prometheus-url", default="http://prometheus-server.observability.svc:80")
    p.add_argument("--username", default="estate-probe")
    p.add_argument("--estate-repo", default="yadgarhq/estate")
    p.add_argument("--smoke-workflow", default="smoke.yaml")
    p.add_argument(
        "--application",
        default=str(APPLICATION),
        help="argocd's applications/yadgar.yaml, read by leg (c) for the declared orgGrants",
    )
    p.add_argument("--poll-interval", type=float, default=15.0)
    p.add_argument("--poll-timeout", type=float, default=120.0)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--trial", choices=["unregistered-personal", "no-token"])
    mode.add_argument("--leg-c", action="store_true", help="one call per reason class (leg (c), dispatch only)")
    return p.parse_args(argv)


def read(transport: Transport, label: str) -> Reading:
    reading = parse_reading(transport.prom_query(QUERY))
    say(f"read {label}: {reading.render()}")
    return reading


def run(
    args: argparse.Namespace,
    transport: Transport,
    env: dict[str, str],
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    if args.leg_c:
        return run_leg_c(args, transport, env, now, sleep)
    # The routine probe and the red trial judge their one answer as leg (c)
    # judges an arm (`answer_ok`): a 4xx refusal naming the claim's class. The
    # counter must rise too.
    arm = Arm(PERSONAL, PERSONAL_CLAIM, TOOL, {"page_size": 1})
    if args.trial == "unregistered-personal":
        arm = Arm(UNREGISTERED_ORG, ORG_CLAIM, TOOL, {"page_size": 1})
    send_token = args.trial != "no-token"
    password = env.get("ESTATE_PROBE_PASSWORD", "")
    if send_token and not password:
        say("FAIL: ESTATE_PROBE_PASSWORD is not set")
        return EXIT_FAIL

    try:
        start = now()
        overlap = smoke_overlaps(transport, args.estate_repo, args.smoke_workflow, start, start)
        if overlap:
            say(f"inconclusive: estate smoke run {overlap[0]} overlapped (already running); nothing sent")
            return EXIT_PASS
        before = read(transport, "before")

        token = None
        if send_token:
            status, raw = transport.edge_post(
                "/auth/login", {}, json.dumps({"username": args.username, "password": password}).encode()
            )
            say(f"login: HTTP {status}")
            token = _json(raw).get("token") if status == 200 else None
            if not token:
                say(f"FAIL: login as {args.username} answered HTTP {status} with no token")
                return EXIT_FAIL

        headers, body = mcp_call(token, arm.claim, arm.tool, arm.arguments)
        status, raw = transport.edge_post("/", headers, body)
        # No token (the no-token trial): judged on its 401 below.
        answer = _json(raw)
        call_ok, detail = answer_ok(arm, status, answer)
        say(f"call: tools/call {arm.tool} claim={arm.claim} -> {detail}")

        after, deltas = before, {r: Delta() for r in REASONS}
        for attempt in range(1, math.ceil(args.poll_timeout / args.poll_interval) + 1):
            sleep(args.poll_interval)
            after = read(transport, f"poll {attempt}")
            deltas = {r: compare(before, after, r) for r in REASONS}
            # Wait for the series the verdict asserts. A trial may stop on
            # any: it needs to see whichever one the call moved.
            watched = REASONS if args.trial else (PERSONAL,)
            if any(deltas[r].rise >= 1 for r in watched):
                break
        end = now()
        say("deltas: " + "; ".join(f"{r} +{d.rise:g} resets={d.resets} unknown={d.unknown} missing={d.missing}" for r, d in deltas.items()))

        if args.trial == "no-token":
            still = all(d.rise == 0 and not (d.resets or d.unknown or d.missing) for d in deltas.values())
            if status == 401 and still:
                say("trial: VALID — no token got HTTP 401 and no counter moved")
                return EXIT_TRIAL_RED
            say(f"trial: INVALID — needs HTTP 401 and no counter movement; got HTTP {status}, moved: {moved(deltas)}")
            return EXIT_TRIAL_INVALID

        if not call_ok:
            say(f"FAIL: the call answered {detail}; moved: {moved(deltas)}")
            return EXIT_FAIL

        overlap = smoke_overlaps(transport, args.estate_repo, args.smoke_workflow, start, end)
        if overlap:
            say(f"inconclusive: estate smoke run {overlap[0]} overlapped")
            return EXIT_PASS
    except ProbeError as e:
        say(f"FAIL: {e}")
        return EXIT_FAIL

    verdict = evaluate(PERSONAL, deltas)
    say(f"{verdict.kind}: {verdict.message}")
    if verdict.kind == INCONCLUSIVE:
        # A reset or a vanished pod: green, but visible on the run's summary.
        print(f"::warning::project-probe {verdict.message}", flush=True)
    if args.trial == "unregistered-personal":
        if trial_valid(deltas):
            say(f"trial: VALID — the assertion is red as designed; {UNREGISTERED_ORG} moved and {PERSONAL} did not")
            return EXIT_TRIAL_RED
        say(
            f"trial: INVALID — needs {UNREGISTERED_ORG} to rise and {PERSONAL} not to move; "
            f"moved: {moved(deltas)}"
        )
        return EXIT_TRIAL_INVALID
    return EXIT_FAIL if verdict.kind == FAIL else EXIT_PASS


def answer_ok(arm: Arm, status: int, answer: dict) -> tuple[bool, str]:
    """Whether one probe call answered as its arm expects, and what it said.

    Expected: a JSON-RPC error whose `data.reason` is the arm's class on a 4xx.
    The gateway refuses a caller's claim with 400, or 403 for NOT_MEMBER
    (`http/answer.rs` `project_answer`); its one 5xx refusal is
    PROJECT_REGISTRY_UNAVAILABLE, which no arm probes. A 5xx is never the
    expected answer, whatever reason it carries. A served call is never
    expected either: gateway 0.17.0 has no counting mode for names.

    Never echoes a served payload except the ARCHIVED arm's written task id,
    which is what someone needs to find and remove the row.
    """
    error = answer.get("error")
    if isinstance(error, dict):
        reason = (error.get("data") or {}).get("reason") if isinstance(error.get("data"), dict) else None
        if reason == arm.reason and 400 <= status < 500:
            return True, f"HTTP {status} refused {reason}"
        return False, (
            f"HTTP {status} error {error.get('code')} reason {reason!r}, "
            f"expected a 4xx refusing {arm.reason}"
        )
    if not 200 <= status < 300:
        return False, f"HTTP {status}"
    result = answer.get("result") if isinstance(answer.get("result"), dict) else {}
    if arm.tool == WRITE_TOOL and not result.get("isError"):
        written = result.get("structuredContent") or {}
        return False, (
            f"HTTP {status} SERVED: a task was WRITTEN under {arm.claim} "
            f"(id {written.get('id')!r}, number {written.get('number')!r}); remove it"
        )
    return False, (
        f"HTTP {status} served ({'isError' if result.get('isError') else 'answered'}), "
        f"expected a 4xx refusing {arm.reason}: the gateway must refuse this claim"
    )


def no_grant_answer(arm: Arm, status: int, answer: dict, org_grants: str) -> tuple[bool, str]:
    """The no_grant arm's answer: the declared `orgGrants` mode's, and only that.

    `counting`: served. `enforcing`: HTTP 403 whose JSON-RPC `data.reason` is
    `PROJECT_NOT_MEMBER`. Anything else is mode drift or a wrong refusal.
    """
    refused = isinstance(answer.get("error"), dict)
    if org_grants == COUNTING:
        if refused:
            return False, f"HTTP {status} refused, but argocd declares orgGrants counting: mode drift, the gateway refused a claim it must serve"
        if not 200 <= status < 300:
            return False, f"HTTP {status}"
        return True, f"HTTP {status} served (orgGrants counting)"
    if not refused:
        return False, f"HTTP {status} served, but argocd declares orgGrants enforcing: mode drift, the gateway served a claim it must refuse"
    if status != 403:
        return False, f"HTTP {status} refused, expected 403 {NOT_MEMBER}"
    return answer_ok(arm, status, answer)


def run_leg_c(
    args: argparse.Namespace,
    transport: Transport,
    env: dict[str, str],
    now: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    """Leg (c): one call per reason class; exit 0 only on a clean, complete proof."""
    password = env.get("ESTATE_PROBE_PASSWORD", "")
    if not password:
        say("FAIL: ESTATE_PROBE_PASSWORD is not set")
        return EXIT_FAIL
    failures: list[str] = []
    try:
        # The no_grant arm is mode-aware: it reads the declared `orgGrants` knob
        # before anything is sent.
        org_grants = declared_org_grants(Path(args.application))
        say(f"declared orgGrants: {org_grants}")
        arms = leg_c_arms(org_grants)
        # One rise per arm, each arm counting its own series.
        needed = {arm.reason: 1 for arm in arms}
        start = now()
        overlap = smoke_overlaps(transport, args.estate_repo, args.smoke_workflow, start, start)
        if overlap:
            say(f"FAIL: inconclusive: estate smoke run {overlap[0]} overlapped (already running); nothing sent; dispatch again")
            return EXIT_FAIL
        before = read(transport, "before")

        status, raw = transport.edge_post(
            "/auth/login", {}, json.dumps({"username": args.username, "password": password}).encode()
        )
        say(f"login: HTTP {status}")
        token = _json(raw).get("token") if status == 200 else None
        if not token:
            say(f"FAIL: login as {args.username} answered HTTP {status} with no token")
            return EXIT_FAIL

        for arm in arms:
            headers, body = mcp_call(token, arm.claim, arm.tool, arm.arguments)
            status, raw = transport.edge_post("/", headers, body)
            answer = _json(raw)
            if arm.claim == NO_GRANT_CLAIM:
                ok, detail = no_grant_answer(arm, status, answer, org_grants)
            else:
                ok, detail = answer_ok(arm, status, answer)
            say(f"call {arm.reason}: tools/call {arm.tool} claim={arm.claim} -> {detail}")
            if not ok:
                failures.append(f"{arm.reason} arm: {detail}")

        watched = tuple(needed)
        after, deltas = before, {r: Delta() for r in watched}
        for attempt in range(1, math.ceil(args.poll_timeout / args.poll_interval) + 1):
            sleep(args.poll_interval)
            after = read(transport, f"poll {attempt}")
            deltas = {r: compare(before, after, r) for r in watched}
            if all(d.rise >= needed[r] for r, d in deltas.items()):
                break
        if org_grants == ENFORCING:
            # `grant_shadow_total` rises only under `counting`: a rise here is drift.
            shadow = compare(before, after, SHADOW_NO_GRANT)
            if shadow.rise >= 1:
                failures.append(
                    f"{SHADOW_NO_GRANT} rose by {shadow.rise:g} but argocd declares orgGrants enforcing: "
                    "mode drift, the gateway counted a verdict it must refuse"
                )
        end = now()
        say("deltas: " + "; ".join(f"{r} +{d.rise:g} resets={d.resets} unknown={d.unknown} missing={d.missing}" for r, d in deltas.items()))

        overlap = smoke_overlaps(transport, args.estate_repo, args.smoke_workflow, start, end)
        if overlap:
            failures.append(f"inconclusive: estate smoke run {overlap[0]} overlapped; dispatch again")
    except ProbeError as e:
        say(f"FAIL: {e}")
        return EXIT_FAIL

    for reason, d in deltas.items():
        verdict = evaluate(reason, deltas)
        if verdict.kind == PASS:
            continue
        if verdict.kind == INCONCLUSIVE:
            failures.append(f"{verdict.message}; leg (c) needs a clean proof, dispatch again")
        else:
            failures.append(f"{reason} did not rise: {verdict.message}")
            if reason == PERSONAL:
                failures.append(
                    f"{PERSONAL} did not rise: a private row named {PERSONAL_CLAIM} owned by the probe user "
                    "would resolve the claim; the probe cannot read private rows"
                )

    for f in failures:
        say(f"FAIL: {f}")
    if failures:
        say(f"FAIL: leg (c) not proved; moved: {moved(deltas)}")
        return EXIT_FAIL
    say(f"PASS: leg (c): every probed reason class counted ({moved(deltas)})")
    return EXIT_PASS


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ)
    return run(args, Network(args, env), env)


if __name__ == "__main__":
    raise SystemExit(main())
