"""`scripts/project_probe.py`: the 785 refusal-counter probe (ADR-0841), at gateway 0.17.0.

Offline: every network hop goes through a `Transport`, and these tests hand the
probe a scripted one. The red-first list is the A-U12 card's: per-pod compare
(a reset is no false rise, a new pod counts from 0, a decrease is flagged), only
`PROJECT_UNREGISTERED_PERSONAL` passes, "no series" is 0 only beside
`registry_loaded == 1` for the same pod in the same read, an overlapping estate
`smoke` job is inconclusive, a 401 / non-2xx / Prometheus down fails, and the
trial passes only when `PROJECT_UNREGISTERED_ORG` rose and
`PROJECT_UNREGISTERED_PERSONAL` did not.

GATEWAY 0.17.0 (yadgarhq/docs `plans/projects-refactor-2026-12-22.md`, PX8).
`projectValidation.mode` is gone: name resolution is always enforced, so every
probe claim is REFUSED, never served. A name with no registered ancestor and no
seeded root is `PROJECT_UNREGISTERED_PERSONAL`; nothing emits
`PROJECT_UNRESOLVABLE`; a foreign `local/<seg>/` claim is no longer a class of
its own, so the probe sends none and needs no `GET /auth/whoami`.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]

# `scripts/` is not a package, so the module is loaded by path.
_spec = importlib.util.spec_from_file_location("project_probe", REPOSITORY / "scripts" / "project_probe.py")
pp = importlib.util.module_from_spec(_spec)
sys.modules["project_probe"] = pp
_spec.loader.exec_module(pp)

P = pp.PERSONAL
O = pp.UNREGISTERED_ORG  # noqa: E741
I = pp.INVALID  # noqa: E741
A = pp.ARCHIVED
N = pp.NOT_MEMBER
NG = pp.SHADOW_NO_GRANT


def vector(loaded: dict[str, float], refusals: dict[tuple[str, str], float]) -> dict:
    """A Prometheus instant-query body, shaped like the live one (2026-10-03)."""
    result = [
        {"metric": {"__name__": pp.LOADED, "app": "gateway", "namespace": "yadgar", "pod": pod}, "value": [1.0, str(v)]}
        for pod, v in loaded.items()
    ]
    result += [
        {
            "metric": {"__name__": pp.REFUSALS, "app": "gateway", "namespace": "yadgar", "pod": pod, "reason": reason},
            "value": [1.0, str(v)],
        }
        for (pod, reason), v in refusals.items()
        if reason != pp.SHADOW_NO_GRANT
    ]
    result += [
        {
            "metric": {"__name__": pp.SHADOW, "app": "gateway", "namespace": "yadgar", "pod": pod, "verdict": "no_grant"},
            "value": [1.0, str(v)],
        }
        for (pod, reason), v in refusals.items()
        if reason == pp.SHADOW_NO_GRANT
    ]
    return {"status": "success", "data": {"resultType": "vector", "result": result}}


def reading(loaded, refusals) -> pp.Reading:
    return pp.parse_reading(vector(loaded, refusals))


# --- the reason classes at gateway 0.17.0 -------------------------------------


def test_nothing_probes_or_watches_project_unresolvable() -> None:
    # gateway 0.17.0 `classify.rs`: no hit and no seeded root is PERSONAL (R4);
    # the UNRESOLVABLE token stays in the gateway's list and nothing emits it.
    assert "PROJECT_UNRESOLVABLE" not in pp.REASONS
    assert not hasattr(pp, "UNRESOLVABLE")
    assert sorted(pp.REASONS) == sorted((P, O, I, A, N))


def test_the_personal_claim_is_local_with_no_segment() -> None:
    # The plan's PX8: `local/probe-never-registered`, never `local/<seg>/...`.
    assert pp.PERSONAL_CLAIM == "local/probe-never-registered"
    assert not hasattr(pp, "CLAIM")


def test_the_probe_no_longer_reads_its_own_segment() -> None:
    # No `local/<seg>/` claim is sent, so whoami and the foreign segment are gone.
    for gone in ("own_segment", "WHOAMI", "FOREIGN_SEGMENT", "NOT_MEMBER_CLAIM", "personal_claim", "declared_mode"):
        assert not hasattr(pp, gone), gone


# --- the per-pod compare ------------------------------------------------------


def test_todays_case_a_lazily_registered_counter_appearing_at_one_is_a_rise_of_one() -> None:
    # Measured 2026-10-03: both pods report registry_loaded = 1 and no refusal
    # series at all. The probe's call then registers the series at 1.
    before = reading({"a": 1, "b": 1}, {})
    after = reading({"a": 1, "b": 1}, {("a", P): 1})
    assert pp.compare(before, after, P).rise == 1


def test_no_series_is_not_zero_without_registry_loaded_for_the_same_pod() -> None:
    # Pod b reports registry_loaded = 0 in the BEFORE read: present, not live.
    # Its absent counter is unknown, not 0, and the 3 it shows later is no rise.
    before = reading({"a": 1, "b": 0}, {})
    after = reading({"a": 1, "b": 1}, {("b", P): 3})
    delta = pp.compare(before, after, P)
    assert delta.rise == 0
    assert delta.unknown == ["b"]
    # And the same in the AFTER read: no series and no live gauge is unknown.
    delta = pp.compare(reading({"a": 1, "b": 1}, {}), reading({"a": 1, "b": 0}, {}), P)
    assert delta.unknown == ["b"]


def test_a_new_pod_counts_from_zero() -> None:
    before = reading({"a": 1}, {("a", P): 26})
    after = reading({"a": 1, "c": 1}, {("a", P): 26, ("c", P): 1})
    delta = pp.compare(before, after, P)
    assert delta.rise == 1
    assert delta.resets == []


def test_a_reset_is_no_false_rise_and_the_decrease_is_flagged() -> None:
    before = reading({"a": 1, "b": 1}, {("a", P): 26, ("b", P): 24})
    after = reading({"a": 1, "b": 1}, {("a", P): 2, ("b", P): 24})
    delta = pp.compare(before, after, P)
    assert delta.rise == 0
    assert delta.resets == ["a"]


def test_a_reset_on_one_pod_does_not_hide_a_rise_on_another() -> None:
    before = reading({"a": 1, "b": 1}, {("a", P): 26, ("b", P): 24})
    after = reading({"a": 1, "b": 1}, {("a", P): 2, ("b", P): 25})
    assert pp.compare(before, after, P).rise == 1


def test_a_pod_gone_by_the_after_read_is_reported_missing() -> None:
    before = reading({"a": 1, "b": 1}, {("a", P): 26, ("b", P): 24})
    after = reading({"a": 1}, {("a", P): 26})
    assert pp.compare(before, after, P).missing == ["b"]


def test_a_read_with_no_live_gateway_pod_is_refused() -> None:
    with pytest.raises(pp.ProbeError, match="registry_loaded"):
        pp.parse_reading(vector({"a": 0}, {("a", P): 5}))
    with pytest.raises(pp.ProbeError, match="registry_loaded"):
        pp.parse_reading(vector({}, {}))


def test_a_prometheus_error_body_is_refused() -> None:
    with pytest.raises(pp.ProbeError):
        pp.parse_reading({"status": "error", "error": "bad query"})


def test_one_query_reads_both_series_so_liveness_is_the_same_read() -> None:
    assert pp.REFUSALS in pp.QUERY and pp.LOADED in pp.QUERY
    assert 'namespace="yadgar"' in pp.QUERY and 'app="gateway"' in pp.QUERY


# --- the verdict --------------------------------------------------------------


def deltas(p_rise=0, o_rise=0, n_rise=0, **kw) -> dict[str, pp.Delta]:
    return {P: pp.Delta(rise=p_rise, **kw), O: pp.Delta(rise=o_rise), N: pp.Delta(rise=n_rise)}


def test_only_project_unregistered_personal_passes() -> None:
    assert pp.evaluate(P, deltas(p_rise=1)).kind == pp.PASS
    verdict = pp.evaluate(P, deltas(o_rise=1))
    assert verdict.kind == pp.FAIL
    assert P in verdict.message and O in verdict.message


def test_no_series_moved_fails_and_says_so() -> None:
    verdict = pp.evaluate(P, deltas())
    assert verdict.kind == pp.FAIL
    assert "no series moved" in verdict.message


def test_a_reset_without_a_rise_is_inconclusive_not_a_pass() -> None:
    assert pp.evaluate(P, deltas(resets=["a"])).kind == pp.INCONCLUSIVE
    assert pp.evaluate(P, deltas(missing=["a"])).kind == pp.INCONCLUSIVE


def test_an_unknown_pod_without_a_rise_fails() -> None:
    assert pp.evaluate(P, deltas(unknown=["b"])).kind == pp.FAIL


def test_the_trial_passes_only_when_org_rose_and_personal_did_not() -> None:
    assert pp.trial_valid(deltas(o_rise=1)) is True
    assert pp.trial_valid(deltas(o_rise=1, p_rise=1)) is False
    assert pp.trial_valid(deltas()) is False
    assert pp.trial_valid(deltas(p_rise=1)) is False
    # A reset on PERSONAL could hide the routine assertion's series moving.
    assert pp.trial_valid(deltas(o_rise=1, resets=["a"])) is False
    assert pp.trial_valid(deltas(o_rise=1, unknown=["a"])) is False
    assert pp.trial_valid(deltas(o_rise=1, missing=["a"])) is False


# --- attribution under estate's own traffic -----------------------------------

T0 = "2026-10-03T10:00:00Z"
T1 = "2026-10-03T10:02:00Z"


def job(name="smoke", status="completed", conclusion="success", started=None, completed=None) -> dict:
    return {"name": name, "status": status, "conclusion": conclusion, "started_at": started, "completed_at": completed}


@pytest.mark.parametrize(
    ("j", "overlaps"),
    [
        (job(status="in_progress", started="2026-10-03T09:55:00Z"), True),
        (job(started="2026-10-03T09:58:00Z", completed="2026-10-03T10:01:00Z"), True),
        (job(started="2026-10-03T10:01:00Z", completed="2026-10-03T10:05:00Z"), True),
        (job(started="2026-10-03T09:50:00Z", completed="2026-10-03T09:59:00Z"), False),
        (job(started="2026-10-03T10:03:00Z", completed="2026-10-03T10:05:00Z"), False),
        (job(conclusion="skipped", started="2026-10-03T10:01:00Z", completed="2026-10-03T10:01:00Z"), False),
        (job(name="verdict", status="in_progress", started="2026-10-03T10:01:00Z"), False),
        (job(status="queued", started=None), False),
    ],
)
def test_only_a_smoke_job_running_inside_the_window_overlaps(j, overlaps) -> None:
    assert pp.job_overlaps(j, pp.parse_time(T0), pp.parse_time(T1)) is overlaps


# --- end to end, over a scripted transport ------------------------------------


def refusal(status: int, reason: str | None) -> tuple[int, dict]:
    """The gateway's refusal of a claim (`http/answer.rs` `project_answer`)."""
    error = {"code": -32600, "message": "refused"}
    if reason is not None:
        error["data"] = {"reason": reason}
    return status, {"jsonrpc": "2.0", "id": 1, "error": error}


SERVED = (200, {"jsonrpc": "2.0", "id": 1, "result": {"resultType": "complete", "structuredContent": {"tasks": []}}})


class Fake:
    """Scripted network. `readings` is consumed one per Prometheus query.

    No `edge_get`: the probe reads nothing but `POST`s from the edge, and a GET
    (the old whoami) would raise here.
    """

    def __init__(self, readings, *, login=(200, {"token": "tok-SECRET"}), call=None, runs=None, jobs=None, prom_down=False):
        self.readings = list(readings)
        self.login = login
        self.call = call or refusal(400, P)
        self.runs = runs if runs is not None else {"workflow_runs": []}
        self.jobs = jobs or {}
        self.prom_down = prom_down
        self.posts: list[tuple[str, dict, dict]] = []
        self.queries: list[str] = []
        self.github: list[str] = []

    def prom_query(self, query):
        if self.prom_down:
            raise pp.ProbeError("prometheus unreachable: connection refused")
        self.queries.append(query)
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]

    def github_get(self, path):
        self.github.append(path)
        if "/jobs" in path:
            return self.jobs.get(path, {"jobs": []})
        return self.runs

    def edge_post(self, path, headers, body):
        self.posts.append((path, headers, json.loads(body)))
        status, payload = self.login if path == "/auth/login" else self.call
        return status, json.dumps(payload).encode()


class Clock:
    def __init__(self):
        self.t = pp.parse_time(T0)

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


# Leg (c) reads `orgGrants` from argocd's `applications/yadgar.yaml` (the run's
# own checkout). Tests hand it a copy that holds only the line under test.
_APPLICATIONS = Path(tempfile.mkdtemp(prefix="project-probe-"))


def application(text: str) -> str:
    path = _APPLICATIONS / f"yadgar-{abs(hash(text))}.yaml"
    path.write_text(text)
    return str(path)


def org_grants_app(grants: str | None) -> str:
    text = "        gateway:\n          autoscaling: { enabled: true }\n"
    if grants is not None:
        text += f"          projectValidation: {{ orgGrants: {grants} }}\n"
    return application(text)


def run(fake, *argv, env=None, app=None):
    clock = Clock()
    return pp.run(
        pp.parse_args(["--edge-ca", "/dev/null", "--application", app or org_grants_app("enforcing"), *argv]),
        fake,
        env={"ESTATE_PROBE_PASSWORD": "pw-SECRET"} if env is None else env,
        now=clock.now,
        sleep=clock.sleep,
    )


BEFORE = vector({"a": 1, "b": 1}, {})
ROSE_P = vector({"a": 1, "b": 1}, {("a", P): 1})
ROSE_O = vector({"a": 1, "b": 1}, {("a", O): 1})


def test_a_counted_refusal_passes_and_the_call_is_read_only_and_shaped(capsys) -> None:
    fake = Fake([BEFORE, BEFORE, ROSE_P])
    assert run(fake) == 0
    out = capsys.readouterr().out
    assert "PASS" in out and f"refused {P}" in out
    login, call = fake.posts
    assert login[0] == "/auth/login" and login[2] == {"username": "estate-probe", "password": "pw-SECRET"}
    path, headers, body = call
    assert path == "/"
    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "find_tasks"  # read-only: creates nothing
    assert body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert "io.modelcontextprotocol/clientCapabilities" in body["params"]["_meta"]
    assert headers["x-yadgar-project"] == "local/probe-never-registered"
    assert headers["authorization"] == "Bearer tok-SECRET"
    assert headers["mcp-method"] == "tools/call" and headers["mcp-name"] == "find_tasks"
    assert headers["mcp-protocol-version"] == "2026-07-28"
    # Every Prometheus read was the one combined query.
    assert set(fake.queries) == {pp.QUERY}
    # Both estate run-list reads happened.
    assert sum(1 for p in fake.github if p.endswith("/runs?per_page=20")) == 2


def test_neither_the_password_nor_the_token_is_ever_printed(capsys) -> None:
    run(Fake([BEFORE, BEFORE, ROSE_P]))
    run(Fake([BEFORE], call=(401, {"error": "x"})))
    captured = capsys.readouterr()
    assert "SECRET" not in captured.out + captured.err


def test_no_rise_within_the_window_fails(capsys) -> None:
    fake = Fake([BEFORE])
    assert run(fake) == 1
    # 120 s at 15 s: eight scrapes after the call, plus the before read.
    assert len(fake.queries) == 9
    assert f"expected {P} to rise" in capsys.readouterr().out


def test_a_rise_of_another_reason_only_fails() -> None:
    assert run(Fake([BEFORE, ROSE_O])) == 1


def test_another_reason_moving_first_does_not_end_the_poll_early() -> None:
    # Someone else's claim is scraped one poll before the probe's own
    # increment. The poll waits for PROJECT_UNREGISTERED_PERSONAL, not any series.
    both = vector({"a": 1, "b": 1}, {("a", P): 1, ("b", O): 1})
    assert run(Fake([BEFORE, ROSE_O, both])) == 0


def test_a_401_at_login_fails() -> None:
    fake = Fake([BEFORE], login=(401, {"error": "unauthenticated"}))
    assert run(fake) == 1


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_a_non_2xx_call_without_the_refusal_fails(status) -> None:
    assert run(Fake([BEFORE, ROSE_P], call=(status, {"error": "x"}))) == 1


def test_a_json_rpc_error_on_a_200_fails() -> None:
    assert run(Fake([BEFORE, ROSE_P], call=(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "x"}}))) == 1


def test_a_served_call_fails_because_nothing_may_serve_an_unregistered_name(capsys) -> None:
    # gateway 0.17.0 has no counting mode: a served call is a gateway that did
    # not refuse a name no store can keep.
    assert run(Fake([BEFORE, ROSE_P], call=SERVED)) == pp.EXIT_FAIL
    assert "served" in capsys.readouterr().out


@pytest.mark.parametrize(
    "reason", [O, N, I, A, "PROJECT_UNRESOLVABLE", "PROJECT_REGISTRY_UNAVAILABLE", None]
)
def test_the_routine_probe_fails_on_a_refusal_with_another_reason(reason) -> None:
    # The counter rose, but the answer is not the refusal this claim earns.
    assert run(Fake([BEFORE, ROSE_P], call=refusal(400, reason))) == pp.EXIT_FAIL


@pytest.mark.parametrize("status", [500, 502, 503])
def test_the_routine_probe_fails_on_a_5xx_even_carrying_its_reason(status) -> None:
    # The gateway refuses a caller's claim with a 4xx only; a 5xx is not that refusal.
    assert run(Fake([BEFORE, ROSE_P], call=refusal(status, P))) == pp.EXIT_FAIL


def test_the_routine_probe_fails_on_a_2xx_carrying_its_reason() -> None:
    # The lower bound of the 4xx window: a 200 with an error is not the refusal.
    assert run(Fake([BEFORE, ROSE_P], call=refusal(200, P))) == pp.EXIT_FAIL


def test_the_routine_probe_does_not_read_the_application() -> None:
    # Nothing it judges depends on a declared knob any more.
    garbage = application("projectValidation: nonsense\n")
    assert run(Fake([BEFORE, ROSE_P]), app=garbage) == pp.EXIT_PASS
    assert run(Fake([BEFORE, ROSE_P]), app=str(_APPLICATIONS / "absent.yaml")) == pp.EXIT_PASS


def test_prometheus_down_fails() -> None:
    assert run(Fake([BEFORE], prom_down=True)) == 1


def test_a_missing_password_fails_before_any_call() -> None:
    fake = Fake([BEFORE])
    assert run(fake, env={}) == 1
    assert fake.posts == []


def test_a_smoke_job_already_running_is_inconclusive_and_sends_nothing(capsys) -> None:
    runs = {"workflow_runs": [{"id": 77, "status": "in_progress", "updated_at": T0}]}
    jobs = {"/repos/yadgarhq/estate/actions/runs/77/jobs?per_page=100": {"jobs": [job(status="in_progress", started="2026-10-03T09:59:00Z")]}}
    fake = Fake([BEFORE, ROSE_P], runs=runs, jobs=jobs)
    assert run(fake) == 0
    assert "inconclusive: estate smoke run 77 overlapped" in capsys.readouterr().out
    assert fake.posts == []


def test_a_smoke_job_starting_inside_the_window_is_inconclusive(capsys) -> None:
    class Late(Fake):
        def github_get(self, path):
            if self.posts and "/jobs" in path:
                return {"jobs": [job(status="in_progress", started="2026-10-03T10:00:10Z")]}
            if self.posts:
                return {"workflow_runs": [{"id": 78, "status": "in_progress", "updated_at": "2026-10-03T10:00:10Z"}]}
            return super().github_get(path)

    assert run(Late([BEFORE, ROSE_P])) == 0
    assert "inconclusive: estate smoke run 78 overlapped" in capsys.readouterr().out


def test_an_old_finished_run_is_not_read_for_jobs() -> None:
    runs = {"workflow_runs": [{"id": 5, "status": "completed", "updated_at": "2026-10-03T08:00:00Z"}]}
    fake = Fake([BEFORE, ROSE_P], runs=runs)
    assert run(fake) == 0
    assert not any("/jobs" in p for p in fake.github)


def test_the_github_api_failing_fails() -> None:
    class Down(Fake):
        def github_get(self, path):
            raise pp.ProbeError("github: 503")

    assert run(Down([BEFORE, ROSE_P])) == 1


def test_an_inconclusive_reset_is_a_workflow_warning(capsys) -> None:
    before = vector({"a": 1, "b": 1}, {("a", P): 5})
    reset = vector({"a": 1, "b": 1}, {("a", P): 1})
    assert run(Fake([before, reset])) == 0
    assert "::warning::project-probe inconclusive:" in capsys.readouterr().out


def test_the_routine_probe_still_sends_exactly_one_call() -> None:
    fake = Fake([BEFORE, ROSE_P])
    assert run(fake) == 0
    assert [p[0] for p in fake.posts] == ["/auth/login", "/"]


# --- the red trials -----------------------------------------------------------
#
# `--trial unregistered-personal` keeps its name (argocd-verify's
# `project-probe.yaml` offers it): it is the red trial OF the routine's
# PROJECT_UNREGISTERED_PERSONAL assertion. It sends the ORG claim, which counts
# another class, so that assertion must go red.


def test_the_trial_sends_the_org_claim_and_reddens_as_designed(capsys) -> None:
    fake = Fake([BEFORE, ROSE_O], call=refusal(400, O))
    assert run(fake, "--trial", "unregistered-personal") == pp.EXIT_TRIAL_RED
    out = capsys.readouterr().out
    assert fake.posts[1][1]["x-yadgar-project"] == pp.ORG_CLAIM
    assert f"refused {O}" in out
    assert "trial: VALID" in out and f"{O} moved and {P} did not" in out


def test_a_trial_where_nothing_moved_is_itself_a_failure(capsys) -> None:
    assert run(Fake([BEFORE], call=refusal(400, O)), "--trial", "unregistered-personal") == pp.EXIT_TRIAL_INVALID
    assert "trial: INVALID" in capsys.readouterr().out


def test_a_trial_where_personal_rose_too_is_invalid() -> None:
    both = vector({"a": 1, "b": 1}, {("a", O): 1, ("b", P): 1})
    assert run(Fake([BEFORE, both], call=refusal(400, O)), "--trial", "unregistered-personal") == pp.EXIT_TRIAL_INVALID


def test_the_trial_fails_on_a_served_call(capsys) -> None:
    assert run(Fake([BEFORE, ROSE_O], call=SERVED), "--trial", "unregistered-personal") == pp.EXIT_FAIL
    assert "served" in capsys.readouterr().out


@pytest.mark.parametrize("call", [refusal(400, P), refusal(403, N), refusal(400, None), refusal(500, O)])
def test_the_trial_fails_on_any_other_answer(call) -> None:
    assert run(Fake([BEFORE, ROSE_O], call=call), "--trial", "unregistered-personal") == pp.EXIT_FAIL


UNAUTHENTICATED = (401, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": "x"}})


def test_the_no_token_trial_is_valid_on_a_401_with_no_counter_moved(capsys) -> None:
    fake = Fake([BEFORE], call=UNAUTHENTICATED)
    assert run(fake, "--trial", "no-token") == pp.EXIT_TRIAL_RED
    assert [p[0] for p in fake.posts] == ["/"]
    assert "authorization" not in fake.posts[0][1]
    assert "trial: VALID" in capsys.readouterr().out


def test_the_no_token_trial_on_a_500_is_invalid() -> None:
    fake = Fake([BEFORE], call=(500, {"error": "x"}))
    assert run(fake, "--trial", "no-token") == pp.EXIT_TRIAL_INVALID


def test_the_no_token_trial_with_a_counter_rise_is_invalid() -> None:
    assert run(Fake([BEFORE, ROSE_P], call=UNAUTHENTICATED), "--trial", "no-token") == pp.EXIT_TRIAL_INVALID
    assert run(Fake([BEFORE, ROSE_O], call=UNAUTHENTICATED), "--trial", "no-token") == pp.EXIT_TRIAL_INVALID


def test_the_no_token_trial_with_a_reset_or_vanished_pod_is_invalid() -> None:
    before = vector({"a": 1, "b": 1}, {("a", P): 5})
    reset = vector({"a": 1, "b": 1}, {("a", P): 1})
    gone = vector({"a": 1}, {("a", P): 5})
    assert run(Fake([before, reset], call=UNAUTHENTICATED), "--trial", "no-token") == pp.EXIT_TRIAL_INVALID
    assert run(Fake([before, gone], call=UNAUTHENTICATED), "--trial", "no-token") == pp.EXIT_TRIAL_INVALID


def test_the_no_token_trial_with_prometheus_down_is_never_valid() -> None:
    assert run(Fake([BEFORE], call=UNAUTHENTICATED, prom_down=True), "--trial", "no-token") in (
        pp.EXIT_FAIL,
        pp.EXIT_TRIAL_INVALID,
    )


# --- the runner's egress policy -----------------------------------------------
#
# `verifier/manifests/networkpolicy.yaml`. The CNI enforces it (ADR-0688), so a
# missing destination is a verifier outage that presents as a timeout. Each
# ClusterIP destination the probe and `verify.yaml` reach is allowed both as the
# Service address (pre-DNAT) and as the pods or endpoint behind it (post-DNAT).

import yaml  # noqa: E402  (PyYAML: the hook installs it)

POLICY = REPOSITORY / "verifier" / "manifests" / "networkpolicy.yaml"


def egress_rules() -> list[dict]:
    doc = yaml.safe_load(POLICY.read_text())
    assert doc["kind"] == "NetworkPolicy"
    assert doc["metadata"]["namespace"] == "post-merge-verifier"
    assert doc["spec"]["podSelector"] == {}
    assert doc["spec"]["policyTypes"] == ["Egress"]
    return doc["spec"]["egress"]


def allowed_blocks() -> set[tuple[str, int]]:
    return {
        (peer["ipBlock"]["cidr"], port["port"])
        for rule in egress_rules()
        for peer in rule.get("to", [])
        if "ipBlock" in peer and not peer["ipBlock"].get("except")
        for port in rule.get("ports", [])
    }


def allowed_selectors() -> set[tuple[str, int]]:
    return {
        (peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"], port["port"])
        for rule in egress_rules()
        for peer in rule.get("to", [])
        if "namespaceSelector" in peer
        for port in rule.get("ports", [])
    }


def test_every_egress_rule_names_a_destination_and_a_port() -> None:
    # A `to`-less or port-less rule admits every destination or every port.
    for rule in egress_rules():
        assert rule.get("to"), rule
        assert rule.get("ports"), rule


# THE SHARED PEERS ARE DERIVED, NOT RETYPED. kube-dns, the edge's envoy pods
# and the cluster ranges are what `estate-front-egress` already selects and
# excepts, and `yadgar-edge`'s address is pinned in its Service. A second copy
# typed here would drift from the first unnoticed.
ESTATE_POLICY = REPOSITORY / "manifests" / "estate-front" / "networkpolicy.yaml"
EDGE_SERVICE = REPOSITORY / "manifests" / "estate-front" / "edge-service.yaml"

# MEASURED on kind-yadgar, 2026-10-03: the labels on pod
# `observability/prometheus-server-*`, the same three the Service selects
# less `instance`. Pinned exactly: one label too many matches no pod, and the
# probe then times out against Prometheus.
PROMETHEUS_PODS = {"app.kubernetes.io/name": "prometheus", "app.kubernetes.io/component": "server"}


def peers(doc_rules: list[dict], namespace: str) -> list[tuple[dict, list[int]]]:
    return [
        (peer, sorted(port["port"] for port in rule.get("ports", [])))
        for rule in doc_rules
        for peer in rule.get("to", [])
        if peer.get("namespaceSelector", {}).get("matchLabels", {}).get("kubernetes.io/metadata.name") == namespace
    ]


def estate_rules() -> list[dict]:
    return yaml.safe_load(ESTATE_POLICY.read_text())["spec"]["egress"]


def edge_address() -> str:
    for doc in yaml.safe_load_all(EDGE_SERVICE.read_text()):
        if doc and doc.get("kind") == "Service" and doc["metadata"]["name"] == "yadgar-edge":
            return doc["spec"]["clusterIP"]
    raise AssertionError("no Service yadgar-edge")


def test_the_api_server_prometheus_and_the_edge_are_allowed_before_and_after_dnat() -> None:
    # 6443 on every node: only the control plane listens there, so a rebuild
    # that renumbers nodes inside the /24 does not cut the verifier.
    expected = {("10.96.0.1/32", 443), ("10.89.4.0/24", 6443), ("10.96.63.35/32", 80), (f"{edge_address()}/32", 443)}
    assert expected <= allowed_blocks()
    assert {("kube-system", 53), ("observability", 9090), ("envoy-gateway-system", 10443)} <= allowed_selectors()


@pytest.mark.parametrize("namespace", ["kube-system", "envoy-gateway-system"])
def test_kube_dns_and_the_edge_are_the_peers_estate_front_egress_selects(namespace) -> None:
    ours, theirs = peers(egress_rules(), namespace), peers(estate_rules(), namespace)
    assert len(ours) == 1 and len(theirs) == 1
    assert ours[0] == theirs[0]


def test_prometheus_is_selected_by_exactly_the_measured_labels() -> None:
    (peer, ports), = peers(egress_rules(), "observability")
    assert peer["podSelector"] == {"matchLabels": PROMETHEUS_PODS}
    assert ports == [9090]


def test_nothing_in_namespace_yadgar_is_reachable() -> None:
    # The probe reaches the gateway only through the edge, like any client.
    assert not any(ns == "yadgar" for ns, _ in allowed_selectors())


def test_the_internet_rule_is_443_only_and_excepts_every_cluster_range() -> None:
    wide = [
        (peer["ipBlock"], [p["port"] for p in rule["ports"]])
        for rule in egress_rules()
        for peer in rule["to"]
        if "ipBlock" in peer and peer["ipBlock"]["cidr"] == "0.0.0.0/0"
    ]
    assert len(wide) == 1
    block, ports = wide[0]
    assert ports == [443]
    (theirs,) = [peer["ipBlock"] for rule in estate_rules() for peer in rule["to"] if peer.get("ipBlock", {}).get("cidr") == "0.0.0.0/0"]
    assert sorted(block["except"]) == sorted(theirs["except"])




# --- leg (c): one deliberate call per reason class (ledger 1624) --------------
#
# `--leg-c` is dispatch-only. It sends one call per probeable reason class and
# passes only when every class's counter rose. At gateway 0.17.0 every arm is
# refused (no counting mode), bar the no_grant arm under `orgGrants: counting`.
# The ARCHIVED arm is a write (`create_task`) that must never write: it omits
# `title`, and the gateway refuses the archived claim during attestation, before
# any tool work. A served success there means a task WAS written: fail loud.

ENFORCING_ALL = (P, O, I, A, N)
COUNTING_ALL = (P, O, I, A, NG)

EXPECTED_REFUSAL = {
    pp.PERSONAL_CLAIM: refusal(400, P),
    pp.ORG_CLAIM: refusal(400, O),
    pp.INVALID_CLAIM: refusal(400, I),
    pp.ARCHIVED_CLAIM: refusal(400, A),
}


class Arms(Fake):
    """A scripted network that answers each call by the claim it carries, as gateway 0.17.0 would."""

    def __init__(self, readings, answers=None, org_grants="enforcing", **kw):
        super().__init__(readings, **kw)
        self.answers = answers or {}
        self.no_grant = refusal(403, N) if org_grants == "enforcing" else SERVED

    def edge_post(self, path, headers, body):
        if path == "/auth/login":
            return super().edge_post(path, headers, body)
        self.posts.append((path, headers, json.loads(body)))
        claim = headers["x-yadgar-project"]
        default = self.no_grant if claim == pp.NO_GRANT_CLAIM else EXPECTED_REFUSAL[claim]
        status, payload = self.answers.get(claim, default)
        return status, json.dumps(payload).encode()


TITLE_REQUIRED = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "`title` is required"}], "isError": True}}
TASK_WRITTEN = {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"id": "yadgar:task:01", "number": 7, "version": 1}}}


def rose(*reasons: str) -> dict:
    return vector({"a": 1, "b": 1}, {("a", r): 1 for r in reasons})


def test_leg_c_sends_one_call_per_reason_class_with_matching_mirror_headers(capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)])
    assert run(fake, "--leg-c") == pp.EXIT_PASS, capsys.readouterr().out
    calls = fake.posts[1:]
    by_claim = {h["x-yadgar-project"]: (h, b) for _, h, b in calls}
    assert set(by_claim) == {pp.PERSONAL_CLAIM, pp.ORG_CLAIM, pp.INVALID_CLAIM, pp.ARCHIVED_CLAIM, pp.NO_GRANT_CLAIM}
    assert len(calls) == 5
    for headers, body in by_claim.values():
        # The gateway cross-checks Mcp-Name against the body's tool name.
        assert headers["mcp-name"] == body["params"]["name"]
    assert by_claim[pp.ARCHIVED_CLAIM][1]["params"]["name"] == "create_task"
    # No title: even a gateway that let the claim through could not write.
    assert "title" not in by_claim[pp.ARCHIVED_CLAIM][1]["params"]["arguments"]
    for claim in (pp.PERSONAL_CLAIM, pp.ORG_CLAIM, pp.INVALID_CLAIM, pp.NO_GRANT_CLAIM):
        assert by_claim[claim][1]["params"]["name"] == "find_tasks"
    # One login and the calls: no whoami, no other request.
    assert [p[0] for p in fake.posts] == ["/auth/login"] + ["/"] * 5


def test_leg_c_sends_no_local_segment_claim() -> None:
    # PX8: no `local/<seg>/` claim. A `local/` claim has exactly one segment after `local`.
    for org_grants in (pp.COUNTING, pp.ENFORCING):
        for arm in pp.leg_c_arms(org_grants):
            parts = arm.claim.split("/")
            assert not (parts[0] == "local" and len(parts) > 2), arm.claim


def test_leg_c_has_one_arm_per_probed_reason_and_every_reason_is_watched() -> None:
    assert sorted(a.reason for a in pp.leg_c_arms(pp.ENFORCING)) == sorted(pp.REASONS)
    # Under counting the no_grant arm counts the shadow series, not NOT_MEMBER.
    assert sorted(a.reason for a in pp.leg_c_arms(pp.COUNTING)) == sorted(COUNTING_ALL)
    assert pp.NOT_MEMBER == "PROJECT_NOT_MEMBER"  # gateway `src/project/refusal.rs` Reason::NotMember
    (personal,) = [a for a in pp.leg_c_arms(pp.ENFORCING) if a.reason == P]
    assert personal.claim == pp.PERSONAL_CLAIM


def test_leg_c_names_a_registered_private_row_when_personal_did_not_rise(capsys) -> None:
    # The probe cannot read the private registry (no egress into `yadgar`). If
    # the probe user owned a row with the claim's name, the claim would resolve
    # and PERSONAL would not count: leg (c) is red, and says why it might be.
    assert run(Arms([BEFORE, rose(O, I, A, N)]), "--leg-c") == pp.EXIT_FAIL
    out = capsys.readouterr().out
    assert f"a private row named {pp.PERSONAL_CLAIM} owned by the probe user would resolve the claim" in out


def test_leg_c_prints_no_private_row_hint_when_personal_rose(capsys) -> None:
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)]), "--leg-c") == pp.EXIT_PASS
    assert "would resolve the claim" not in capsys.readouterr().out


def test_leg_c_claims_reach_the_classes_the_gateway_assigns() -> None:
    # gateway 0.17.0 `src/project/classify.rs`: a trailing `/` fails the grammar;
    # a claim under the registered root `yadgarhq` lands on the anchor (ORG);
    # the archived claim is its own declared row; `local/...` with no row is PERSONAL.
    assert pp.INVALID_CLAIM.endswith("/")
    assert pp.ORG_CLAIM.split("/")[0] == "yadgarhq" and pp.ORG_CLAIM != pp.ARCHIVED_CLAIM
    # ADR-0966: the archived arm lives under `estate/`, where `estate-runners`
    # holds the probe user's grant, so under `orgGrants: enforcing` it still
    # reaches the archived check instead of counting PROJECT_NOT_MEMBER.
    assert pp.ARCHIVED_CLAIM == "estate/probe-archived"
    assert pp.ARCHIVED_CLAIM not in pp.RETIRED_ARCHIVED_CLAIMS
    assert pp.RETIRED_ARCHIVED_CLAIMS == ("yadgarhq/probe-archived",)


def test_leg_c_passes_only_when_every_reason_rose(capsys) -> None:
    assert run(Arms([BEFORE, rose(P, O, I)]), "--leg-c") == pp.EXIT_FAIL
    out = capsys.readouterr().out
    assert A in out and "did not rise" in out


def test_leg_c_waits_for_every_reason_before_it_stops_polling() -> None:
    assert run(Arms([BEFORE, rose(P, O), rose(*ENFORCING_ALL)]), "--leg-c") == pp.EXIT_PASS


def test_leg_c_fails_loud_when_the_archived_write_was_served(capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)], answers={pp.ARCHIVED_CLAIM: (200, TASK_WRITTEN)})
    assert run(fake, "--leg-c") == pp.EXIT_FAIL
    out = capsys.readouterr().out
    assert "a task was WRITTEN" in out and "yadgar:task:01" in out


def test_leg_c_fails_on_the_old_counting_title_refusal() -> None:
    # Before 0.17.0 a counting gateway served the claim and the tool refused the
    # missing title. At 0.17.0 an archived write is always refused PROJECT_ARCHIVED.
    answers = {pp.ARCHIVED_CLAIM: (200, TITLE_REQUIRED)}
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)], answers=answers), "--leg-c") == pp.EXIT_FAIL


@pytest.mark.parametrize("claim", [pp.PERSONAL_CLAIM, pp.ORG_CLAIM, pp.INVALID_CLAIM])
def test_leg_c_fails_on_a_served_read(claim, capsys) -> None:
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)], answers={claim: SERVED}), "--leg-c") == pp.EXIT_FAIL
    assert "served" in capsys.readouterr().out


def test_leg_c_fails_on_a_refusal_with_another_reason() -> None:
    answers = {pp.ARCHIVED_CLAIM: refusal(400, O)}
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)], answers=answers), "--leg-c") == pp.EXIT_FAIL


@pytest.mark.parametrize("status", [401, 500, 503])
def test_leg_c_fails_on_a_non_2xx_read(status) -> None:
    answers = {pp.ORG_CLAIM: (status, {"error": "x"})}
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)], answers=answers), "--leg-c") == pp.EXIT_FAIL


@pytest.mark.parametrize("status", [500, 503, 200])
def test_leg_c_fails_on_a_refusal_outside_4xx_even_carrying_the_arms_reason(status) -> None:
    answers = {pp.ORG_CLAIM: refusal(status, O)}
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)], answers=answers), "--leg-c") == pp.EXIT_FAIL


def test_leg_c_is_never_green_when_inconclusive(capsys) -> None:
    # A reset that could hide a rise is green for the routine probe, but leg (c)
    # needs proof that every class counted, so it is red and says dispatch again.
    before = vector({"a": 1, "b": 1}, {("a", P): 5})
    after = vector({"a": 1, "b": 1}, {("a", P): 1, ("b", O): 1, ("b", I): 1, ("b", A): 1, ("b", N): 1})
    assert run(Arms([before, after]), "--leg-c") == pp.EXIT_FAIL
    assert "dispatch again" in capsys.readouterr().out


def test_leg_c_with_a_smoke_job_running_sends_nothing_and_is_red() -> None:
    runs = {"workflow_runs": [{"id": 77, "status": "in_progress", "updated_at": T0}]}
    jobs = {"/repos/yadgarhq/estate/actions/runs/77/jobs?per_page=100": {"jobs": [job(status="in_progress", started="2026-10-03T09:59:00Z")]}}
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)], runs=runs, jobs=jobs)
    assert run(fake, "--leg-c") == pp.EXIT_FAIL
    assert fake.posts == []


def test_leg_c_and_a_trial_cannot_both_be_given() -> None:
    with pytest.raises(SystemExit):
        pp.parse_args(["--edge-ca", "/dev/null", "--leg-c", "--trial", "no-token"])


def test_leg_c_never_prints_the_password_or_the_token(capsys) -> None:
    run(Arms([BEFORE, rose(*ENFORCING_ALL)]), "--leg-c")
    captured = capsys.readouterr()
    assert "SECRET" not in captured.out + captured.err


def test_leg_c_with_a_missing_password_sends_nothing() -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)])
    assert run(fake, "--leg-c", env={}) == pp.EXIT_FAIL
    assert fake.posts == []


# --- leg (c)'s no_grant arm: MODE-AWARE on `orgGrants` (team access stage 9) ----


def test_the_org_grants_knob_is_read_from_its_own_line_and_defaults_to_counting() -> None:
    assert pp.declared_org_grants(Path(org_grants_app(None))) == pp.COUNTING
    assert pp.declared_org_grants(Path(org_grants_app("counting"))) == pp.COUNTING
    assert pp.declared_org_grants(Path(org_grants_app("enforcing"))) == pp.ENFORCING
    # This checkout's own Application, in the form the render gate pins.
    assert Path(pp.parse_args(["--edge-ca", "/dev/null"]).application) == REPOSITORY / "applications" / "yadgar.yaml"
    assert pp.declared_org_grants(REPOSITORY / "applications" / "yadgar.yaml") == pp.ENFORCING


# memory P8: `memory-db` carries its own `projectValidation` block (ADR-1672),
# which is memory-db's knob, not the gateway's. The probe reads the gateway's
# line and skips that one block by name; a second line anywhere else still fails.
MEMORY_DB_BLOCK = (
    "        memory-db:\n"
    "          autoscaling: { enabled: true }\n"
    '          projectValidation: { mode: "enforcing", orgGrants: "enforcing" }\n'
)


def test_memory_dbs_own_project_validation_line_is_not_the_gateways() -> None:
    gateway = "        gateway:\n          projectValidation: { orgGrants: counting }\n"
    assert pp.declared_org_grants(Path(application(gateway + MEMORY_DB_BLOCK))) == pp.COUNTING
    assert pp.declared_org_grants(Path(application(MEMORY_DB_BLOCK + gateway))) == pp.COUNTING
    assert pp.declared_org_grants(Path(application("        gateway:\n" + MEMORY_DB_BLOCK))) == pp.COUNTING


def test_a_second_project_validation_line_outside_memory_db_still_fails_closed() -> None:
    text = (
        "        gateway:\n          projectValidation: { orgGrants: enforcing }\n"
        + MEMORY_DB_BLOCK
        + "        tag:\n          projectValidation: { orgGrants: counting }\n"
    )
    with pytest.raises(pp.ProbeError):
        pp.declared_org_grants(Path(application(text)))


# The memory-db skip ends on ANY non-blank, non-comment line indented no deeper
# than the `memory-db:` key itself, whatever its shape. Each case below is a
# second `projectValidation` line after the block that must still fail closed.
AFTER_MEMORY_DB = {
    "a flow-style sibling key": "        foo: { a: 1 }\n          projectValidation: { orgGrants: counting }\n",
    "a dedent to six spaces": "      spec:\n          projectValidation: { orgGrants: counting }\n",
    "a sibling projectValidation line": "        projectValidation: {orgGrants: counting}\n",
}


@pytest.mark.parametrize("case", sorted(AFTER_MEMORY_DB))
def test_a_line_after_the_memory_db_block_is_read_again(case) -> None:
    text = "        gateway:\n          projectValidation: { orgGrants: enforcing }\n" + MEMORY_DB_BLOCK + AFTER_MEMORY_DB[case]
    with pytest.raises(pp.ProbeError):
        pp.declared_org_grants(Path(application(text)))


BAD_LINES = {
    "the removed mode beside orgGrants": "          projectValidation: { mode: enforcing, orgGrants: enforcing }\n",
    "the removed mode alone": "          projectValidation: { mode: enforcing }\n",
    "unknown value": "          projectValidation: { orgGrants: maybe }\n",
    "another key beside it": "          projectValidation: { orgGrants: enforcing, registryPollSeconds: 60 }\n",
    "quoted": '          projectValidation: { orgGrants: "enforcing" }\n',
    "block style": "          projectValidation:\n            orgGrants: enforcing\n",
    "two lines": "          projectValidation: { orgGrants: enforcing }\n          projectValidation: { orgGrants: counting }\n",
    "trailing comment": "          projectValidation: { orgGrants: enforcing } # x\n",
}


@pytest.mark.parametrize("case", sorted(BAD_LINES))
def test_an_unknown_project_validation_line_fails_leg_c_closed_before_any_call(case, capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)])
    assert run(fake, "--leg-c", app=application("        gateway:\n" + BAD_LINES[case])) == pp.EXIT_FAIL
    assert fake.posts == [], "nothing may be sent when the declared orgGrants is unknown"
    assert "cannot read the declared projectValidation" in capsys.readouterr().out


def test_a_mode_line_is_named_as_removed(capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)])
    assert run(fake, "--leg-c", app=application("          projectValidation: { mode: enforcing }\n")) == pp.EXIT_FAIL
    assert "`mode` is removed" in capsys.readouterr().out


def test_a_missing_application_file_fails_leg_c_closed() -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)])
    assert run(fake, "--leg-c", app=str(_APPLICATIONS / "absent.yaml")) == pp.EXIT_FAIL
    assert fake.posts == []


def test_leg_c_under_counting_needs_the_shadow_counter_to_rise(capsys) -> None:
    # NOT_MEMBER rose (the enforcing shape) but the shadow counter did not: red.
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)], org_grants="counting")
    assert run(fake, "--leg-c", app=org_grants_app("counting")) == pp.EXIT_FAIL
    assert f"{NG} did not rise" in capsys.readouterr().out


def test_leg_c_under_counting_serves_the_no_grant_claim_and_needs_no_not_member() -> None:
    fake = Arms([BEFORE, rose(*COUNTING_ALL)], org_grants="counting")
    assert run(fake, "--leg-c", app=org_grants_app("counting")) == pp.EXIT_PASS
    (call,) = [b for _, h, b in fake.posts if h.get("x-yadgar-project") == pp.NO_GRANT_CLAIM]
    assert call["params"]["name"] == "find_tasks"


def test_leg_c_with_no_project_validation_line_is_counting() -> None:
    fake = Arms([BEFORE, rose(*COUNTING_ALL)], org_grants="counting")
    assert run(fake, "--leg-c", app=org_grants_app(None)) == pp.EXIT_PASS


def test_leg_c_under_counting_fails_when_the_no_grant_call_was_refused(capsys) -> None:
    fake = Arms([BEFORE, rose(*COUNTING_ALL)], answers={pp.NO_GRANT_CLAIM: refusal(403, N)}, org_grants="counting")
    assert run(fake, "--leg-c", app=org_grants_app("counting")) == pp.EXIT_FAIL
    assert "mode drift" in capsys.readouterr().out


def test_leg_c_under_enforcing_passes_on_a_403_and_one_not_member_rise() -> None:
    # The no_grant arm is the only NOT_MEMBER arm now: one rise is the whole proof.
    assert run(Arms([BEFORE, rose(*ENFORCING_ALL)]), "--leg-c", app=org_grants_app("enforcing")) == pp.EXIT_PASS


def test_leg_c_under_enforcing_needs_the_not_member_rise(capsys) -> None:
    assert run(Arms([BEFORE, rose(P, O, I, A)]), "--leg-c", app=org_grants_app("enforcing")) == pp.EXIT_FAIL
    assert f"{N} did not rise" in capsys.readouterr().out


def test_leg_c_under_enforcing_fails_when_the_shadow_counter_rises(capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL, NG)])
    assert run(fake, "--leg-c", app=org_grants_app("enforcing")) == pp.EXIT_FAIL
    assert "mode drift" in capsys.readouterr().out


def test_leg_c_under_enforcing_fails_when_the_no_grant_call_was_served(capsys) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)], answers={pp.NO_GRANT_CLAIM: SERVED})
    assert run(fake, "--leg-c", app=org_grants_app("enforcing")) == pp.EXIT_FAIL
    assert "mode drift" in capsys.readouterr().out


@pytest.mark.parametrize("call", [refusal(400, N), refusal(403, P), refusal(403, None), refusal(500, N)])
def test_leg_c_under_enforcing_fails_on_any_other_refusal(call) -> None:
    fake = Arms([BEFORE, rose(*ENFORCING_ALL)], answers={pp.NO_GRANT_CLAIM: call})
    assert run(fake, "--leg-c", app=org_grants_app("enforcing")) == pp.EXIT_FAIL


def test_the_query_reads_the_shadow_series_in_the_same_read() -> None:
    assert pp.SHADOW in pp.QUERY and pp.REFUSALS in pp.QUERY and pp.LOADED in pp.QUERY
    assert "shadow" not in pp.REASONS and all(not r.startswith("shadow") for r in pp.REASONS)
