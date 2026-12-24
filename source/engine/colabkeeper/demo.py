"""Demo mode (COLABKEEPER_DEMO=1): sample data so the app can be shown without an account."""

from __future__ import annotations

import time

from . import catalog, config, ledger, protocol
from .errors import EngineError
from .store import JsonFile

DAY = 86400.0
COMMANDS: dict = {}


def command(name: str):
    def wrap(fn):
        COMMANDS[name] = fn
        return fn

    return wrap


def _runtime(now: float) -> dict:
    started = now - 47 * 60
    return {
        "endpoint": "m-s-demo-t4",
        "name": "T4 · 微调实验",
        "accelerator": "T4",
        "label": "T4",
        "shape": "STANDARD",
        "started_at": started,
        "start_known": True,
        "minutes": 47.0,
        "rate": 1.24,
        "rate_source": "measured",
        "est_cost": 0.97,
        "busy": False,
        "idle_minutes": 34.0,
        "idle_since": now - 34 * 60,
        "kernels": 1,
        "pinned": False,
        "created_by_app": True,
        "job_id": None,
    }


def _demo_gpu():
    return JsonFile("demo-gpu.json", dict)


class PlanApi:
    """One unavailable attempt, then a local demo runtime. Never uses OAuth."""
    def __init__(self, plan):
        self.plan = plan

    def ccu(self):
        return {"balance": 486.3, "count": len(self.runtimes()), "rate": 1.24}

    def runtimes(self):
        extra = _demo_gpu().load()
        return [_runtime(time.time())] + ([extra] if extra else [])

    def assign(self, accel, high_mem, *, notebook_id):
        if self.plan["attempts"] == 1:
            raise EngineError("capacity", "模拟无空闲资源")
        now = time.time()
        shape = "HIGH_RAM" if high_mem else "STANDARD"
        with _demo_gpu().edit() as rt:
            rt.update(_runtime(now))
            rt.update(endpoint=f"m-s-demo-{notebook_id}", name=f"{accel} · 定时申请", label=catalog.label(accel),
                      accelerator=accel, shape=shape, started_at=now, minutes=0, idle_minutes=0, idle_since=now,
                      est_cost=0, rate=catalog.rate_for(accel, shape, {})[0], rate_source="reference")
            return rt


@command("tick")
def tick(payload, rest):
    now = time.time()
    cfg = config.load()
    cfg["plan"].update({"enabled": True, "name": "Google AI Pro", "units": 200.0, "day": 8})
    balance = 486.3
    grants = [
        {"t": now - 81 * DAY, "units": 200.0, "source": "detected"},
        {"t": now - 51 * DAY, "units": 200.0, "source": "plan"},
        {"t": now - 21 * DAY, "units": 200.0, "source": "plan"},
    ]
    fc = ledger.forecast(balance, now, grants)
    learned = {"T4": {"rate": 1.24, "t": now - 3600}}
    series = []
    value = 560.0
    for i in range(30, -1, -1):
        if i == 21:
            value += 200
        value -= 4.6 if i % 3 else 0.4
        series.append({"day": ledger.local_day(now - i * DAY).isoformat(), "balance": round(max(value, balance), 1)})
    series[-1]["balance"] = balance
    rt = _runtime(now)
    extra = _demo_gpu().load()
    alerts = ledger.build_alerts(now, balance, fc, cfg, {"rates": learned}, [rt])
    alerts.append(
        {
            "id": "idle:demo",
            "kind": "idle",
            "level": "warn",
            "title": "T4 · 微调实验 已闲置 34 分钟",
            "body": "约 6 分钟后自动停止。要继续用就在运行时里点「保持运行」。",
            "endpoint": rt["endpoint"],
        }
    )
    for a in alerts:
        a["notify"] = False
    jobs = [
        {
            "id": "j12201930ab12",
            "name": "whisper-transcribe",
            "kind": "py",
            "script": "~/Projects/audio/transcribe.py",
            "accel": "L4",
            "label": "L4",
            "status": "running",
            "created_at": now - 25 * 60,
            "started_at": now - 24 * 60,
            "finished_at": None,
            "est_cost": None,
            "outputs": 0,
            "error": None,
            "download_to": "~/Downloads/Colab 算力管家/whisper-transcribe-j12201930ab12",
            "log": "",
        },
        {
            "id": "j12182205cd34",
            "name": "sd-finetune",
            "kind": "ipynb",
            "script": "~/Projects/sd/finetune.ipynb",
            "accel": "A100",
            "label": "A100",
            "status": "done",
            "created_at": now - 2 * DAY,
            "started_at": now - 2 * DAY + 60,
            "finished_at": now - 2 * DAY + 2.6 * 3600,
            "est_cost": 21.4,
            "outputs": 6,
            "error": None,
            "download_to": "~/Downloads/Colab 算力管家/sd-finetune-j12182205cd34",
            "log": "",
        },
    ]
    history = [
        {
            "endpoint": "m-s-old1",
            "name": "任务 · sd-finetune",
            "accelerator": "A100",
            "shape": "STANDARD",
            "started_at": now - 2 * DAY + 60,
            "ended_at": now - 2 * DAY + 2.6 * 3600,
            "minutes": 155.0,
            "est_cost": 21.4,
            "reason": "job_done",
            "created_by_app": True,
        },
        {
            "endpoint": "m-s-old2",
            "name": "T4 · 数据清洗",
            "accelerator": "T4",
            "shape": "STANDARD",
            "started_at": now - 4 * DAY,
            "ended_at": now - 4 * DAY + 70 * 60,
            "minutes": 70.0,
            "est_cost": 1.45,
            "reason": "autostop_idle",
            "created_by_app": True,
        },
    ]
    return {
        "config": cfg,
        "catalog": catalog.as_dicts(),
        "presets": config.PLAN_PRESETS,
        "now": now,
        "signed_in": True,
        "account": {"email": "demo@example.com", "tier": "SUBSCRIPTION_TIER_PRO"},
        "ccu": {"balance": balance, "rate": 1.24 + extra.get("rate", 0), "count": 1 + bool(extra)},
        "runtimes": [rt] + ([extra] if extra else []),
        "forecast": fc,
        "estimates": ledger.estimates(balance, learned),
        "usage": {"week": 31.6, "month": 113.7},
        "series": series,
        "tracking_since": now - 40 * DAY,
        "alerts": alerts,
        "jobs": jobs,
        "history": history,
        "next_poll": 120,
    }


@command("start")
def start(payload, rest):
    accel = payload.get("accel", "T4")
    protocol.emit({"type": "progress", "text": f"正在申请 {catalog.label(accel)}…"})
    time.sleep(0.4)
    now = time.time()
    return {**_runtime(now), "endpoint": f"m-s-demo-{int(now)}", "accelerator": accel, "label": catalog.label(accel),
            "name": payload.get("name") or catalog.label(accel), "minutes": 0.0, "est_cost": 0.0}


@command("stop")
def stop(payload, rest):
    with _demo_gpu().edit() as rt:
        if rt.get("endpoint") == payload.get("endpoint"):
            rt.clear()
    return {"minutes": 47.0, "est_cost": 0.97, "reason": "manual"}


@command("exec")
def execute(payload, rest):
    protocol.emit({"type": "started", "count": 3})
    code = payload.get("code", "")
    if "nvidia-smi" in code:
        protocol.emit(
            {
                "type": "stream",
                "name": "stdout",
                "text": "+-----------------------------------------------------------+\n"
                "| NVIDIA-SMI 550.54     Driver 550.54     CUDA Version: 12.4 |\n"
                "|  0  Tesla T4      Off |  00000000:00:04.0 Off |        0     |\n"
                "| N/A   41C   P8   9W / 70W |   0MiB / 15360MiB |   0%  Default |\n"
                "+-----------------------------------------------------------+\n",
            }
        )
    else:
        protocol.emit({"type": "stream", "name": "stdout", "text": "torch 2.6.0  cuda: True  device: Tesla T4\n"})
        protocol.emit({"type": "display", "kind": "execute_result", "data": {"text/plain": "'Tesla T4'"}})
    return {"status": "ok", "count": 3, "kernel_id": "demo"}


@command("ls")
def ls(payload, rest):
    path = (payload.get("path") or "content").strip("/")
    items = [
        {"name": "outputs", "path": f"{path}/outputs", "type": "directory", "size": None, "modified": "2026-12-23T09:12:00Z"},
        {"name": "sample_data", "path": f"{path}/sample_data", "type": "directory", "size": None, "modified": "2026-12-23T08:20:00Z"},
        {"name": "train.py", "path": f"{path}/train.py", "type": "file", "size": 4096, "modified": "2026-12-23T09:01:00Z"},
        {"name": "model.safetensors", "path": f"{path}/model.safetensors", "type": "file", "size": 268435456, "modified": "2026-12-23T09:40:00Z"},
    ]
    return {"path": path, "items": items}


@command("login")
def login(payload, rest):
    return {"email": "demo@example.com"}


@command("logout")
def logout(payload, rest):
    from . import gpu_plan

    gpu_plan.run({"action": "logout"})
    return {"removed": False}


@command("jobs")
def jobs(payload, rest):
    return {"jobs": tick(payload, rest)["jobs"]}
