"""Engine process and protocol checks that need no Google account."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1]


def run(args, payload=None, env_extra=None, home=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COLABKEEPER")}
    env["PYTHONPATH"] = str(ENGINE)
    env["COLABKEEPER_HOME"] = str(home)
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, "-m", "colabkeeper", *args],
        input=json.dumps(payload or {}),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, lines


def test_every_stdout_line_is_json_and_ends_with_done(tmp_path):
    code, lines = run(["tick"], env_extra={"COLABKEEPER_DEMO": "1"}, home=tmp_path)
    assert code == 0
    assert lines[-1]["type"] == "done" and lines[-1]["ok"] is True
    data = lines[-1]["data"]
    assert data["signed_in"] and data["ccu"]["balance"] == 486.3
    assert data["forecast"]["next"]["units"] > 0
    assert {"expiry", "idle"} <= {a["kind"] for a in data["alerts"]}


def test_demo_exec_streams_before_done(tmp_path):
    code, lines = run(["exec"], {"endpoint": "m-s-demo-t4", "code": "!nvidia-smi"}, {"COLABKEEPER_DEMO": "1"}, tmp_path)
    assert code == 0
    kinds = [line["type"] for line in lines]
    assert kinds[0] == "started" and "stream" in kinds and kinds[-1] == "done"


def test_config_round_trip_through_process(tmp_path):
    code, lines = run(["config-set"], {"patch": {"reminders": {"expiry_days": 21}}}, home=tmp_path)
    assert code == 0 and lines[-1]["data"]["config"]["reminders"]["expiry_days"] == 21
    code, lines = run(["config"], home=tmp_path)
    assert lines[-1]["data"]["config"]["reminders"]["expiry_days"] == 21
    assert {a["id"] for a in lines[-1]["data"]["catalog"]} >= {"CPU", "T4", "A100", "V6E1"}


def test_errors_are_structured(tmp_path):
    code, lines = run(["config-set"], {"patch": {"autostop": {"idle_minutes": 0}}}, home=tmp_path)
    assert code == 2
    assert lines[-1] == {
        "type": "done",
        "ok": False,
        "error": {"code": "bad_config", "message": "autostop.idle_minutes 需要在 5 到 600 之间。", "hint": ""},
    }
    code, lines = run(["no-such-command"], home=tmp_path)
    assert code == 2 and lines[-1]["error"]["code"] == "usage"


def test_auth_relay_forwards_consent_url_and_code_prompt():
    from colabkeeper.auth import _Relay
    import io
    import typer

    events = []
    sink = io.StringIO()
    relay = _Relay(sink, events.append)
    old = sys.stderr
    sys.stderr = relay
    try:
        typer.echo("\nTo authorize colab-cli, visit this URL in any browser:\n", err=True)
        typer.echo("  https://accounts.google.com/o/oauth2/auth?client_id=x&state=y\n", err=True)
        relay.write("Enter the authorization code: ")
    finally:
        sys.stderr = old
    assert events == [
        {"type": "auth_url", "url": "https://accounts.google.com/o/oauth2/auth?client_id=x&state=y"},
        {"type": "need_code"},
    ]
    assert "visit this URL" in sink.getvalue()


@pytest.mark.parametrize("name", ["x.txt"])
def test_job_rejects_unsupported_files(tmp_path, name):
    target = tmp_path / name
    target.write_text("hi")
    from colabkeeper import jobs
    from colabkeeper.errors import EngineError

    os.environ["COLABKEEPER_HOME"] = str(tmp_path / "home")
    try:
        with pytest.raises(EngineError) as err:
            jobs.create({"script": str(target)}, str(tmp_path), ["true"])
        assert err.value.code == "bad_job"
    finally:
        del os.environ["COLABKEEPER_HOME"]


def test_job_command_line_for_script_and_notebook():
    from colabkeeper.jobs import Worker

    w = Worker.__new__(Worker)
    py = {"kind": "py", "script": "/x/train model.py", "args": "--epochs 2", "pip": "datasets"}
    assert w.command(py) == (
        "( uv pip install --system -q datasets || python -m pip install -q datasets )"
        " && ( python -u 'train model.py' --epochs 2 )"
    )
    nb = {"kind": "ipynb", "script": "/x/nb.ipynb", "args": "", "pip": ""}
    cmd = w.command(nb)
    assert "papermill --log-output --no-progress-bar -k python3 nb.ipynb outputs/nb-executed.ipynb" in cmd


def test_demo_schedule_from_separate_processes_is_isolated_and_cancellable(tmp_path):
    def plan(action, **args):
        code, lines = run(["gpu-plan"], {"action": action, **args}, {"COLABKEEPER_DEMO": "1"}, tmp_path)
        assert code == 0, lines
        return lines[-1]["data"]["plan"]

    created = plan("create", accel="H100", interval=5, duration=60)
    assert plan("status") == created
    retry = plan("step", id=created["id"])
    assert retry["status"] == "waiting" and retry["attempts"] == 1
    assert plan("pause", id=created["id"])["status"] == "paused"
    assert plan("resume", id=created["id"])["next_at"] == retry["next_at"]
    assert plan("cancel", id=created["id"])["status"] == "cancelled"
    assert plan("clear", id=created["id"]) is None
    assert plan("status") is None
