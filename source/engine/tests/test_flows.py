"""Tick and job-worker flows against a fake Colab (no network, no account)."""

import base64
import json
import re
import time

import pytest

from colabkeeper import cli, jobs, kernel, registry


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("COLABKEEPER_HOME", str(tmp_path))
    monkeypatch.setattr("colabkeeper.auth.session", lambda: object())
    monkeypatch.setattr("colabkeeper.auth.email", lambda sess: "me@example.com")
    return tmp_path


def rt_dict(endpoint="ep1", accel="T4"):
    return {"endpoint": endpoint, "accelerator": accel, "shape": "STANDARD", "_url": "https://vm", "_token": "t"}


class FakeApi:
    live: list = []
    stopped: list = []

    def __init__(self, sess=None):
        pass

    def ccu(self):
        return {"balance": 150.0, "rate": 1.2 * len(self.live), "count": len(self.live)}

    def runtimes(self):
        return list(self.live)

    def find(self, endpoint):
        return next(r for r in self.live if r["endpoint"] == endpoint)

    def assign(self, accel, high_mem):
        rt = rt_dict("job-ep", accel)
        self.live.append(rt)
        return rt

    def unassign(self, endpoint):
        self.stopped.append(endpoint)
        FakeApi.live = [r for r in self.live if r["endpoint"] != endpoint]

    def subscription(self):
        return "SUBSCRIPTION_TIER_PRO"


@pytest.fixture
def fake_api(monkeypatch):
    FakeApi.live, FakeApi.stopped = [], []
    monkeypatch.setattr("colabkeeper.api.Api", FakeApi)
    monkeypatch.setattr("colabkeeper.jobs.Api", FakeApi)
    return FakeApi


def test_tick_stops_forgotten_runtime_and_reports(home, fake_api, monkeypatch):
    fake_api.live = [rt_dict()]
    registry.created("ep1", time.time() - 3 * 3600, "T4", "STANDARD", "忘了关的 T4")
    monkeypatch.setattr(kernel, "kernel_state", lambda rt, timeout=8: {"busy": False, "last_activity": None, "kernels": 0})
    out = cli.cmd_tick({}, [])
    assert fake_api.stopped == ["ep1"]
    assert out["runtimes"] == []
    stop = [a for a in out["alerts"] if a["kind"] == "autostop"][0]
    assert stop["notify"] is True and "忘了关的 T4" in stop["title"]
    assert out["history"][0]["reason"] == "autostop_idle"
    assert out["account"]["email"] == "me@example.com"
    # Second tick: nothing new to notify.
    again = cli.cmd_tick({}, [])
    assert not [a for a in again["alerts"] if a.get("notify")]


def test_tick_keeps_busy_or_pinned_runtimes(home, fake_api, monkeypatch):
    fake_api.live = [rt_dict("busy"), rt_dict("pinned")]
    for ep in ("busy", "pinned"):
        registry.created(ep, time.time() - 3 * 3600, "T4", "STANDARD", ep)
    registry.update("pinned", pinned=True)
    states = {"busy": {"busy": True, "last_activity": None, "kernels": 1}}
    monkeypatch.setattr(
        kernel, "kernel_state", lambda rt, timeout=8: states.get(rt["endpoint"], {"busy": False, "last_activity": None, "kernels": 1})
    )
    out = cli.cmd_tick({}, [])
    assert fake_api.stopped == []
    assert {r["endpoint"] for r in out["runtimes"]} == {"busy", "pinned"}
    assert out["next_poll"] == 120


def test_tick_never_stops_when_runtime_unreachable(home, fake_api, monkeypatch):
    fake_api.live = [rt_dict()]
    registry.created("ep1", time.time() - 5 * 3600, "T4", "STANDARD", "x")
    monkeypatch.setattr(kernel, "kernel_state", lambda rt, timeout=8: None)
    out = cli.cmd_tick({}, [])
    assert fake_api.stopped == [] and out["runtimes"][0]["idle_minutes"] is None


class FakeRemote:
    """Simulates the program launched on the VM: a log that grows, then an exit code."""

    def __init__(self, log: bytes, exit_code: str = "0"):
        self.log = log
        self.exit_code = exit_code
        self.launched = None
        self.killed = False

    def __call__(self, rt, kernel_id, code, on_kernel, timeout=120):
        if "Popen" in code:
            on_kernel("kernel-1")
            self.launched = code
            return "4242\n"
        if "_ck(" in code:
            off = int(re.search(r"_ck\((\d+)\)", code).group(1))
            chunk = self.log[off : off + 7]  # small pieces exercise the UTF-8 decoder
            finished = off + len(chunk) >= len(self.log)
            state = {
                "d": base64.b64encode(chunk).decode(),
                "n": off + len(chunk),
                "x": self.exit_code if finished else None,
                "a": not finished,
            }
            return json.dumps(state) + "\n"
        if "killpg" in code:
            self.killed = True
            return "stopped\n"
        return ""


class FakeFiles:
    uploads: list = []

    def __init__(self, rt):
        pass

    def upload(self, local, remote, progress=None):
        FakeFiles.uploads.append(remote)

    def walk(self, path):
        return [
            {"path": "content/job/outputs/result.txt", "size": 5},
            {"path": "content/job/outputs/plots/loss.png", "size": 3},
        ]

    def download(self, remote, local):
        from pathlib import Path

        Path(local).parent.mkdir(parents=True, exist_ok=True)
        Path(local).write_bytes(b"x")
        return {"path": local}


def make_job(home, tmp_path, monkeypatch, remote, **spec):
    script = tmp_path / "train.py"
    script.write_text("print('hi')")
    data = tmp_path / "data.csv"
    data.write_text("a,b")
    monkeypatch.setattr(jobs, "spawn", lambda job_id, cmd: 0)
    monkeypatch.setattr(jobs, "run_quiet", remote)
    monkeypatch.setattr(jobs, "Files", FakeFiles)
    monkeypatch.setattr(jobs, "POLL_SECONDS", 0)
    FakeFiles.uploads = []
    return jobs.create(
        {"script": str(script), "files": [str(data)], "accel": "L4", "pip": "datasets", **spec},
        str(tmp_path / "out"),
        ["true"],
    )


def test_job_runs_downloads_and_releases_runtime(home, tmp_path, fake_api, monkeypatch):
    remote = FakeRemote("epoch 1\nepoch 2\n训练完成\n".encode())
    job = make_job(home, tmp_path, monkeypatch, remote)
    assert jobs.Worker(job["id"]).run() == 0
    final = jobs.job_file(job["id"]).load()
    assert final["status"] == "done" and final["exit_code"] == 0 and final["outputs"] == 2
    assert FakeFiles.uploads == ["content/job/train.py", "content/job/data.csv"]
    assert "uv pip install --system -q datasets" in remote.launched and "python -u train.py" in remote.launched
    log = jobs.log_path(job["id"]).read_text()
    assert "epoch 2" in log and "训练完成" in log and "�" not in log
    assert fake_api.stopped == ["job-ep"]
    assert registry.load()["history"][-1]["reason"] == "job_done"
    out_dir = tmp_path / "out" / f"train-{job['id']}"
    assert (out_dir / "result.txt").exists() and (out_dir / "plots" / "loss.png").exists()


def test_job_failure_exit_code_still_releases(home, tmp_path, fake_api, monkeypatch):
    remote = FakeRemote(b"Traceback: boom\n", exit_code="1")
    job = make_job(home, tmp_path, monkeypatch, remote)
    assert jobs.Worker(job["id"]).run() == 1
    final = jobs.job_file(job["id"]).load()
    assert final["status"] == "failed" and "退出码 1" in final["error"]
    assert fake_api.stopped == ["job-ep"]


def test_job_cancel_kills_remote_and_releases(home, tmp_path, fake_api, monkeypatch):
    remote = FakeRemote(b"x" * 1000)
    job = make_job(home, tmp_path, monkeypatch, remote)
    original = jobs.Worker.launch

    def launch_then_cancel(self, j):
        original(self, j)
        with self.file.edit() as saved:
            saved["cancel_requested"] = True

    monkeypatch.setattr(jobs.Worker, "launch", launch_then_cancel)
    jobs.Worker(job["id"]).run()
    final = jobs.job_file(job["id"]).load()
    assert final["status"] == "cancelled" and remote.killed
    assert fake_api.stopped == ["job-ep"]


def test_job_keep_leaves_runtime_for_autostop(home, tmp_path, fake_api, monkeypatch):
    job = make_job(home, tmp_path, monkeypatch, FakeRemote(b"ok\n"), keep=True)
    jobs.Worker(job["id"]).run()
    assert fake_api.stopped == []
    info = registry.get("job-ep")
    assert info["job_id"] is None and info["created_by_app"] is True


def test_allocation_failure_marks_job_failed(home, tmp_path, fake_api, monkeypatch):
    from colabkeeper.errors import EngineError

    def refuse(self, accel, high_mem):
        raise EngineError("capacity", "这种加速器现在没有空闲资源。")

    monkeypatch.setattr(FakeApi, "assign", refuse)
    job = make_job(home, tmp_path, monkeypatch, FakeRemote(b""))
    assert jobs.Worker(job["id"]).run() == 1
    final = jobs.job_file(job["id"]).load()
    assert final["status"] == "failed" and "空闲资源" in final["error"]
    assert fake_api.stopped == []


def test_watch_fails_jobs_interrupted_while_preparing(home, tmp_path, fake_api, monkeypatch):
    job = make_job(home, tmp_path, monkeypatch, FakeRemote(b""))
    with jobs.job_file(job["id"]).edit() as saved:
        saved.update({"status": "uploading", "pid": 999999, "endpoint": "job-ep"})
    fake_api.live = [rt_dict("job-ep", "L4")]
    assert jobs.watch(["true"]) == [job["id"]]
    final = jobs.job_file(job["id"]).load()
    assert final["status"] == "failed" and fake_api.stopped == ["job-ep"]


def test_runtime_needs_two_misses_before_history(home):
    registry.created("ep1", 1000.0, "T4", "STANDARD", "我的 T4")
    registry.update("ep1", pinned=True)
    live = [rt_dict()]
    assert "ep1" in registry.sync(1100.0, live, {})
    assert registry.sync(1200.0, [], {}) == {}  # one odd empty list
    assert registry.load()["history"] == []
    kept = registry.sync(1300.0, live, {})["ep1"]
    assert kept["pinned"] and kept["created_by_app"] and kept["name"] == "我的 T4"
    assert "missing_since" not in kept
    registry.sync(1400.0, [], {})
    registry.sync(1500.0, [], {})
    entry = registry.load()["history"][-1]
    assert entry["ended_at"] == 1400.0  # first time it was missing, not when we gave up
    assert entry["minutes"] == 6.7 and entry["reason"] == "ended"


def test_worker_pid_must_match_job(home):
    import os

    assert jobs._alive(os.getpid()) is True
    assert jobs._alive(os.getpid(), "j-not-this") is False
    assert jobs._alive(None, "x") is False
