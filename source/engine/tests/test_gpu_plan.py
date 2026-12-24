"""Scheduled allocations across independent engine calls. No keychain or network."""

import json
import os
import time
import uuid

import pytest

from colabkeeper import auth, cli, registry
from colabkeeper.api import Api as RealApi
from colabkeeper.errors import EngineError, NotSignedIn


def command(action, **fields):
    handler = cli.COMMANDS.get("gpu-plan")
    assert handler is not None, "The engine needs a GPU schedule command"
    return handler({"action": action, **fields}, [])["plan"]


def start(**fields):
    return command("create", **{"accel": "A100", "interval": 10, "duration": 360, **fields})


def step(plan):
    return command("step", id=plan["id"])


def runtime(endpoint, accel="A100", shape="STANDARD"):
    return {"endpoint": endpoint, "accelerator": accel, "shape": shape,
            "_url": "https://private.invalid", "_token": "private-token"}


class Cloud:
    """Model only the account and remote side effects of the Colab API."""
    def __init__(self):
        self.now = 1800000000
        self.balance = 100
        self.email = "me@example.com"
        self.live = []
        self.calls = []
        self.released = []
        self.fail = None
        self.result = None

    def ccu(self):
        return {"balance": self.balance, "count": len(self.live), "rate": 0}

    def runtimes(self):
        return self.live.copy()

    def assign(self, accel, high_mem, *, notebook_id):
        self.calls.append((accel, high_mem, notebook_id, os.getenv("COLAB_CLI_ASSIGN_RETRIES")))
        if self.fail:
            raise self.fail
        rt = runtime("fresh", accel, "HIGH_RAM" if high_mem else "STANDARD")
        self.live.append(self.result or rt)
        return rt

    def unassign(self, endpoint):
        self.released.append(endpoint)
        self.live = [rt for rt in self.live if rt["endpoint"] != endpoint]


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    account = Cloud()
    monkeypatch.setenv("COLABKEEPER_HOME", str(tmp_path))
    monkeypatch.delenv("COLABKEEPER_DEMO", raising=False)
    monkeypatch.setattr(time, "time", lambda: account.now)
    monkeypatch.setattr(auth, "session", lambda: object())
    monkeypatch.setattr(auth, "email", lambda sess: account.email)
    monkeypatch.setattr("colabkeeper.api.Api", lambda sess: account)
    return account


def test_plan_starts_only_at_due_time_and_stops_after_confirmed_match(cloud, tmp_path):
    assert command("status") is None
    plan = start(start_at=cloud.now + 120, high_mem=True)
    assert plan["status"] == "waiting" and plan["next_at"] == cloud.now + 120
    assert step(plan)["attempts"] == 0 and not cloud.calls
    cloud.now += 120
    result = step(plan)
    assert result["status"] == "success" and result["endpoint"] == "fresh"
    assert result["attempts"] == 1 and result["next_at"] is None
    assert registry.get("fresh")["created_by_app"]
    assert registry.get("fresh")["shape"] == "HIGH_RAM"
    cloud.live.clear()
    cloud.now += 9999
    assert step(plan) == result
    assert cloud.calls == [("A100", True, uuid.UUID(plan["id"]), "0")]
    saved = (tmp_path / "gpu-plan.json").read_text()
    for secret in ("private-token", "private.invalid", cloud.email):
        assert secret not in saved and secret not in json.dumps(result)


def test_no_capacity_retries_once_per_interval_even_after_sleep(cloud):
    plan = start(duration=0)
    cloud.fail = EngineError("capacity", "No backend with GPU available")
    waiting = step(plan)
    assert waiting["status"] == "waiting" and waiting["next_at"] == cloud.now + 600
    assert waiting["attempts"] == 1 and waiting["last_at"] == cloud.now
    cloud.now += 599
    assert step(plan) == waiting
    cloud.now += 2 * 86400
    assert step(plan)["attempts"] == 2
    cloud.fail = None
    assert step(plan)["next_at"] == cloud.now + 600
    cloud.now += 600
    assert step(plan)["status"] == "success"
    assert len(cloud.calls) == 3 and len({call[2] for call in cloud.calls}) == 1


def test_pausing_and_resuming_preserves_deadline_and_cooldown(cloud):
    plan = start(duration=60)
    cloud.fail = EngineError("capacity", "no capacity")
    step(plan)
    paused = command("pause", id=plan["id"])
    assert paused["status"] == "paused" and step(plan) == paused
    cloud.now += 5
    resumed = command("resume", id=plan["id"])
    assert resumed["next_at"] == cloud.now + 595
    cloud.now += 3595
    assert step(plan)["status"] == "expired" and len(cloud.calls) == 1


def test_cancel_and_stale_step_cannot_change_replacement_plan(cloud):
    plan = start()
    with pytest.raises(EngineError):
        start(accel="H100")
    done = command("cancel", id=plan["id"])
    assert done["status"] == "cancelled" and step(plan) == done
    new = start(accel="H100")
    with pytest.raises(EngineError):
        step(plan)
    assert command("status") == new and not cloud.calls


@pytest.mark.parametrize("params", [
    {"accel": "CPU"}, {"accel": "V6E1"}, {"accel": "unknown"}, {"high_mem": "no"},
    {"interval": True}, {"interval": 1}, {"interval": 120.2}, {"duration": -1},
    {"min_balance": -1}, {"start_at": float("nan")}, {"accel": "H100", "high_mem": True},
])
def test_reject_invalid_schedules(cloud, params):
    with pytest.raises(EngineError) as caught:
        start(**params)
    assert caught.value.code == "bad_plan" and command("status") is None


@pytest.mark.parametrize("failure", ["too_many", "forbidden", "not_eligible", "rate_limit", "auth"])
def test_denial_is_terminal_not_a_capacity_retry(cloud, failure):
    plan = start()
    cloud.fail = EngineError(failure, "denied")
    result = step(plan)
    assert result["status"] == "failed" and result["next_at"] is None
    cloud.now += 1000
    assert step(plan) == result and len(cloud.calls) == 1


@pytest.mark.parametrize("balance,minimum", [(0, 0), (9, 10)])
def test_low_balance_stops_before_request(cloud, balance, minimum):
    plan = start(min_balance=minimum)
    cloud.balance = balance
    assert step(plan)["status"] == "failed" and not cloud.calls


def test_existing_gpu_is_never_claimed_or_released(cloud):
    cloud.live = [runtime("external")]
    result = step(start())
    assert result["status"] == "existing" and result["endpoint"] == "external"
    assert not cloud.calls and not cloud.released and not registry.get("external")


def test_wrong_gpu_from_list_releases_only_the_new_endpoint(cloud):
    cloud.live = [runtime("other", "L4")]
    cloud.result = runtime("fresh", "T4")
    result = step(start())
    assert result["status"] == "waiting" and result["next_at"] == cloud.now + 600
    assert "T4" in result["message"] and cloud.released == ["fresh"]
    assert cloud.live == [runtime("other", "L4")] and not registry.get("fresh")


def test_wrong_high_ram_shape_and_failed_release_require_attention(cloud, monkeypatch):
    cloud.result = runtime("fresh")
    def refuse(endpoint):
        raise EngineError("network", "private-token")
    monkeypatch.setattr(cloud, "unassign", refuse)
    result = step(start(high_mem=True))
    assert result["status"] == "attention" and result["endpoint"] == "fresh"
    assert result["next_at"] is None and "private-token" not in str(result)


def test_timeout_never_reposts_or_guesses_ownership(cloud):
    plan = start()
    cloud.fail = EngineError("assign_timeout", "unknown")
    result = step(plan)
    assert result["status"] == "attention" and not result["next_at"]
    cloud.live = [runtime("unknown")]
    cloud.now += 600
    assert step(plan) == result and len(cloud.calls) == 1 and not cloud.released


def test_account_change_prevents_charge(cloud):
    plan = start()
    cloud.email = "different@example.com"
    assert step(plan)["status"] == "failed" and not cloud.calls


def test_revoked_sign_in_stops_and_does_not_retry(cloud, monkeypatch):
    plan = start()
    def revoked():
        raise NotSignedIn()
    monkeypatch.setattr(auth, "session", revoked)
    assert step(plan)["status"] == "failed" and not cloud.calls


def test_no_network_before_assign_can_retry(cloud, monkeypatch):
    plan = start()
    def offline():
        raise EngineError("network", "offline")
    monkeypatch.setattr(cloud, "ccu", offline)
    result = step(plan)
    assert result["status"] == "waiting" and result["next_at"] >= cloud.now + 600
    assert result["attempts"] == 0 and not cloud.calls


def test_interrupted_post_cannot_restart_silently(cloud):
    plan = start()
    cloud.fail = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        step(plan)
    cloud.fail = None
    cloud.now += 3600
    assert step(plan)["status"] == "attention" and len(cloud.calls) == 1


def test_deadline_during_preflight_never_assigns(cloud, monkeypatch):
    plan = start(duration=60)
    def slow_list():
        cloud.now += 3600
        return []
    monkeypatch.setattr(cloud, "runtimes", slow_list)
    assert step(plan)["status"] == "expired" and not cloud.calls


def test_uncertain_list_never_triggers_second_allocation(cloud, monkeypatch):
    plan = start()
    monkeypatch.setattr(cloud, "runtimes", lambda: [])
    result = step(plan)
    assert result["status"] == "attention" and result["endpoint"] == "fresh"
    cloud.now += 1200
    assert step(plan) == result and len(cloud.calls) == 1


def test_concurrent_step_does_not_submit_a_second_request(cloud, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    plan = start()
    original = cloud.assign
    entered, release = Event(), Event()

    def blocking(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(cloud, "assign", blocking)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(step, plan)
        try:
            assert entered.wait(5)
            with pytest.raises(EngineError) as err:
                step(plan)
            assert err.value.code == "plan_busy"
        finally:
            release.set()
    assert first.result()["status"] == "success" and len(cloud.calls) == 1


def test_cli_assign_keeps_notebook_id_and_actual_accelerator(monkeypatch):
    from types import SimpleNamespace
    from colabkeeper.api import Api, Accelerator, Shape, Variant
    api = Api(object())
    key = uuid.uuid4()
    def assign(notebook, variant, accelerator, shape):
        assert (notebook, variant, accelerator, shape) == (key, Variant.GPU, Accelerator.A100, Shape.HIGH_RAM)
        return SimpleNamespace(endpoint="id", accelerator=Accelerator.T4,
                               runtime_proxy_info=SimpleNamespace(url="https://vm", token="private"))
    monkeypatch.setattr(api.client, "assign", assign)
    result = api.assign("A100", True, notebook_id=key)
    assert result["accelerator"] == "T4"


@pytest.mark.parametrize("status,code", [(429, "rate_limit"), (503, "capacity"), (412, "too_many")])
def test_cli_throttling_is_distinct_from_capacity(status, code):
    from types import SimpleNamespace
    from colabkeeper.api import explain, ColabRequestError
    err = ColabRequestError("failed", None, SimpleNamespace(status_code=status))
    assert explain(err, "assign").code == code


def test_logout_pauses_the_schedule_before_clearing_credentials(cloud, monkeypatch):
    start()
    monkeypatch.setattr(auth, "logout", lambda: True)
    assert cli.cmd_logout({}, []) == {"removed": True}
    assert command("status")["status"] == "paused"


def test_manual_request_cannot_race_an_active_schedule_for_same_model(cloud, monkeypatch):
    plan = start()
    # Use the real Api rather than the test cloud for this manual request.
    from colabkeeper.api import Client
    from types import SimpleNamespace
    monkeypatch.setattr("colabkeeper.api.Api", RealApi)
    def allocate(self, notebook, **options):
        return SimpleNamespace(endpoint="manual", accelerator=options["accelerator"],
                               runtime_proxy_info=SimpleNamespace(url="https://vm", token="private"))
    monkeypatch.setattr(Client, "assign", allocate)
    with pytest.raises(EngineError) as caught:
        cli.cmd_start({"accel": "A100"}, [])
    assert caught.value.code == "plan_exists"
    assert cli.cmd_start({"accel": "L4"}, [])["accelerator"] == "L4"
    command("pause", id=plan["id"])
    assert cli.cmd_start({"accel": "A100"}, [])["accelerator"] == "A100"


def test_demo_wait_then_success_never_calls_real_auth(cloud, monkeypatch):
    def forbidden():
        pytest.fail("demo schedule touched the keychain")
    monkeypatch.setattr(auth, "session", forbidden)
    monkeypatch.setenv("COLABKEEPER_DEMO", "1")
    plan = start()
    assert step(plan)["status"] == "waiting"
    cloud.now += 600
    allocated = step(plan)
    assert allocated["status"] == "success" and allocated["attempts"] == 2
    from colabkeeper import demo
    rt = next(r for r in demo.tick({}, [])["runtimes"] if r["endpoint"] == allocated["endpoint"])
    assert rt["accelerator"] == "A100"
    demo.stop({"endpoint": rt["endpoint"]}, [])
    assert all(r["endpoint"] != rt["endpoint"] for r in demo.tick({}, [])["runtimes"])


def test_dont_release_preexisting_endpoint_or_mark_as_ours(cloud, monkeypatch):
    cloud.live = [runtime("other", "L4")]
    monkeypatch.setattr(cloud, "assign", lambda *a, **k: runtime("other"))
    assert step(start())["status"] == "attention"
    assert not registry.get("other") and not cloud.released


def test_due_plan_skips_incomplete_inventory(cloud, monkeypatch):
    monkeypatch.setattr(cloud, "ccu", lambda: {"balance": 50, "count": 1, "rate": 1.2})
    result = step(start())
    assert result["status"] == "waiting" and not cloud.calls


def test_bad_create_email_does_not_replace_plan(cloud):
    old = start()
    command("cancel", id=old["id"])
    with pytest.raises(EngineError) as caught:
        start(email="wrong@example.com")
    assert caught.value.code == "account_changed"
    assert command("status")["status"] == "cancelled"


def test_lagging_list_gets_second_read_without_another_post(cloud, monkeypatch):
    def delayed():
        if cloud.live and not getattr(cloud, "lagged", False):
            cloud.lagged = True
            return []
        return cloud.live.copy()
    monkeypatch.setattr(cloud, "runtimes", delayed)
    assert step(start())["status"] == "success" and len(cloud.calls) == 1


def test_pending_endpoint_is_tracked_for_idle_protection(cloud, monkeypatch):
    monkeypatch.setattr(cloud, "runtimes", lambda: [])
    plan = step(start())
    assert plan["status"] == "attention"
    assert registry.get("fresh")["created_by_app"]


def test_terminal_notice_only_once_and_never_on_capacity(cloud):
    plan = start()
    request = {"action": "step", "id": plan["id"]}
    cloud.fail = EngineError("capacity", "unavailable")
    assert cli.cmd_gpu_plan(request, []).get("alert") is None
    cloud.now += 600
    cloud.fail = None
    alert = cli.cmd_gpu_plan(request, [])["alert"]
    assert alert["kind"] == "gpu" and alert["notify"] and alert["endpoint"] == "fresh"
    assert not cli.cmd_gpu_plan({"action": "status"}, [])["alert"]["notify"]


def test_notice_respects_settings_even_before_first_tick(cloud):
    from colabkeeper import config
    config.update({"reminders": {"notify": False}})
    plan = start()
    cloud.balance = 0
    reply = cli.cmd_gpu_plan({"action": "step", "id": plan["id"]}, [])
    assert reply["alert"]["level"] == "warn" and not reply["alert"]["notify"]


def test_interrupted_process_gets_notice_on_reload(cloud):
    plan = start()
    cloud.fail = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        step(plan)
    reply = cli.cmd_gpu_plan({"action": "status"}, [])
    assert reply["alert"]["level"] == "critical" and reply["alert"]["notify"]
    assert not cli.cmd_gpu_plan({"action": "status"}, [])["alert"]["notify"]


def test_job_submission_rejected_before_worker_is_created(cloud, tmp_path, monkeypatch):
    from colabkeeper import jobs
    start()
    script = tmp_path / "example.py"
    script.write_text("print('ok')")
    monkeypatch.setattr(jobs, "spawn", lambda *_: pytest.fail("started duplicate worker"))
    with pytest.raises(EngineError) as err:
        cli.cmd_job_start({"script": str(script), "accel": "A100"}, [])
    assert err.value.code == "plan_exists" and jobs.list_jobs() == []


def test_demo_logout_does_not_clear_real_credentials(cloud, tmp_path, monkeypatch):
    from colabkeeper import demo
    monkeypatch.setenv("COLABKEEPER_DEMO", "1")
    monkeypatch.setattr(auth, "logout", lambda: pytest.fail("demo cleared the keychain"))
    start()
    demo.COMMANDS.get("logout", cli.cmd_logout)({}, [])
    assert command("status")["status"] == "paused"


@pytest.mark.parametrize("status,expected", [(503, "waiting"), (429, "failed"), (200, "success")])
def test_real_cli_sends_one_post_per_due_attempt(cloud, monkeypatch, status, expected):
    """Exercise CLI URL construction, data models and retry loop with only HTTP stubbed."""
    from urllib.parse import parse_qs, urlsplit
    import requests

    session = requests.Session()
    monkeypatch.setattr(auth, "session", lambda: session)
    monkeypatch.setattr("colabkeeper.api.Api", RealApi)
    monkeypatch.setenv("COLAB_CLI_ASSIGN_RETRIES", "3")
    monkeypatch.setenv("COLAB_CLI_RETRY_BACKOFF", "0")
    posts = []
    live = []

    def transport(method, url, **kwargs):
        parsed = urlsplit(url)
        body, code = {}, 200
        if parsed.path.endswith("/ccu-info"):
            body = {"currentBalance": 120, "consumptionRateHourly": 0, "assignmentsCount": 0}
        elif parsed.path.endswith("/assignments"):
            body = {"assignments": live}
        elif parsed.path.endswith("/assign"):
            params = parse_qs(parsed.query)
            assert params["accelerator"] == ["A100"] and params["variant"] == ["GPU"]
            assert params["shape"] == ["hm"]
            if method == "GET":
                body = {"acc": "A100", "nbh": params["nbh"][0], "variant": "GPU", "token": "demo"}
            else:
                assert method == "POST"
                posts.append(params["nbh"][0])
                code = status
                if code == 200:
                    body = {"endpoint": "fresh", "accelerator": "A100", "variant": 1, "machineShape": 1,
                            "runtimeProxyInfo": {"token": "private", "tokenExpiresInSeconds": 3600, "url": "https://vm"}}
                    live.append(body)
        else:
            pytest.fail(f"unexpected request to {parsed.path}")
        response = requests.Response()
        response.status_code = code
        response.request = requests.Request(method, url).prepare()
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(session, "request", transport)
    plan = start(high_mem=True)
    assert step(plan)["status"] == expected
    assert len(posts) == 1 and os.environ["COLAB_CLI_ASSIGN_RETRIES"] == "3"
    if status == 503:
        cloud.now += 600
        assert step(plan)["attempts"] == 2
        assert len(posts) == 2 and posts[0] == posts[1]


@pytest.mark.parametrize("status,expected", [
    (400, "capacity"), (409, "capacity"), (403, "forbidden"), (429, "rate_limit"), (412, "too_many")
])
def test_explicit_capacity_message_does_not_override_account_limits(status, expected):
    from types import SimpleNamespace
    from colabkeeper.api import ColabRequestError, explain
    err = ColabRequestError("backend", None, SimpleNamespace(status_code=status), "No backend with GPU available.")
    assert explain(err, "assign").code == expected


def test_ambiguous_timeout_is_not_classified_as_capacity():
    from requests.exceptions import Timeout
    from colabkeeper.api import explain
    assert explain(Timeout("unknown"), "assign").code == "assign_timeout"


def test_conflicting_assignment_results_never_announce_success(cloud, monkeypatch):
    def conflicting(*args, **kwargs):
        cloud.live = [runtime("fresh", "A100")]
        return runtime("fresh", "T4")
    monkeypatch.setattr(cloud, "assign", conflicting)
    result = step(start())
    assert result["status"] == "attention" and not cloud.released


def test_plain_memory_request_does_not_accept_more_expensive_high_memory(cloud):
    cloud.result = runtime("fresh", shape="HIGH_RAM")
    assert step(start())["status"] == "waiting"
    assert cloud.released == ["fresh"]
