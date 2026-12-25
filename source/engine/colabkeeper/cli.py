"""Engine entry point: ``python -I engine.pyz <command>`` with a JSON payload on stdin.

Output is JSON lines (see protocol.py). The app runs one short-lived process
per action; background jobs run in their own detached worker process.
"""

from __future__ import annotations

import logging
import os
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, catalog, config, ledger, protocol, registry
from .errors import EngineError, NotSignedIn
from .store import JsonFile, home

log = logging.getLogger("colabkeeper")
DAY = 86400.0
COMMANDS: dict = {}


def command(name: str):
    def wrap(fn):
        COMMANDS[name] = fn
        return fn

    return wrap


def ledger_file() -> JsonFile:
    return JsonFile("ledger.json", ledger.empty)


def load_ledger() -> dict:
    return ledger_file().load()


def worker_cmd() -> list[str]:
    """How to start another engine process (for background job workers)."""
    entry = sys.argv[0] if sys.argv else ""
    if entry and os.path.isfile(entry) and zipfile.is_zipfile(entry):
        return [sys.executable, "-I", os.path.abspath(entry)]
    parent = str(Path(__file__).resolve().parent.parent)
    return [
        sys.executable,
        "-I",
        "-c",
        f"import sys; sys.path.insert(0, {parent!r}); from colabkeeper.cli import main; sys.exit(main())",
    ]


def setup_logging() -> None:
    path = home() / "engine.log"
    try:
        if path.exists() and path.stat().st_size > 2_000_000:
            os.replace(path, path.with_name("engine.old.log"))
    except OSError:
        pass
    handler = logging.FileHandler(path, encoding="utf-8")
    try:
        from colab_cli.common import _RedactingFormatter

        fmt = _RedactingFormatter("%(asctime)s %(process)d %(name)s %(levelname)s %(message)s")
    except Exception:  # formatter moved in a future colab_cli
        fmt = logging.Formatter("%(asctime)s %(process)d %(name)s %(levelname)s %(message)s")
    handler.setFormatter(fmt)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for noisy in ("urllib3", "websocket", "jupyter_kernel_client", "google", "requests_oauthlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ------------------------------------------------------------------ helpers


def _session():
    from . import auth

    return auth.session()


def _api(sess=None):
    from .api import Api

    return Api(sess or _session())


def describe(rt: dict, info: dict, state: dict | None, now: float, learned: dict) -> dict:
    accel, shape = rt["accelerator"], rt["shape"]
    started = info.get("started_at") or info.get("first_seen") or now
    minutes = max(0.0, (now - started) / 60)
    rate, source = catalog.rate_for(accel, shape, learned)
    busy = idle = idle_since = None
    if state is not None:
        busy = state["busy"]
        if busy:
            idle, idle_since = 0.0, now
        else:
            marks = [t for t in (state.get("last_activity"), info.get("last_exec"), started) if t]
            idle_since = max(marks)
            idle = max(0.0, (now - idle_since) / 60)
    label = catalog.label(accel) + ("（高内存）" if shape == "HIGH_RAM" else "")
    return {
        "endpoint": rt["endpoint"],
        "name": info.get("name") or label,
        "accelerator": accel,
        "label": label,
        "shape": shape,
        "started_at": started,
        "start_known": bool(info.get("started_at")),
        "minutes": round(minutes, 1),
        "rate": rate,
        "rate_source": source,
        "est_cost": round(rate * minutes / 60, 2),
        "busy": busy,
        "idle_minutes": None if idle is None else round(idle, 1),
        "idle_since": idle_since,
        "kernels": None if state is None else state.get("kernels"),
        "pinned": bool(info.get("pinned")),
        "created_by_app": bool(info.get("created_by_app")),
        "job_id": info.get("job_id"),
    }


def _runtime_and_info(api, endpoint: str) -> tuple[dict, dict]:
    if not endpoint:
        raise EngineError("bad_request", "没有指定运行时。")
    return api.find(endpoint), registry.get(endpoint)


# ------------------------------------------------------------------ commands


@command("version")
def cmd_version(payload, rest):
    from importlib import metadata

    try:
        cli_version = metadata.version("google-colab-cli")
    except metadata.PackageNotFoundError:
        cli_version = None
    return {"version": __version__, "colab_cli": cli_version, "python": sys.version.split()[0], "home": str(home())}


@command("doctor")
def cmd_doctor(payload, rest):
    info = cmd_version(payload, rest)
    try:
        _session()
        info["signed_in"] = True
    except EngineError as e:
        info["signed_in"] = False
        info["auth_error"] = e.message
    return info


@command("login")
def cmd_login(payload, rest):
    from . import auth

    result = auth.login(protocol.emit)
    with ledger_file().edit() as led:
        led["account"] = {"email": result.get("email"), "checked": time.time()}
    return result


@command("logout")
def cmd_logout(payload, rest):
    from . import auth, gpu_plan

    gpu_plan.run({"action": "logout"})
    removed = auth.logout()
    with ledger_file().edit() as led:
        led["account"] = {}
    return {"removed": removed}


@command("config")
def cmd_config(payload, rest):
    return {"config": config.load(), "presets": config.PLAN_PRESETS, "catalog": catalog.as_dicts()}


@command("config-set")
def cmd_config_set(payload, rest):
    return {"config": config.update(payload.get("patch") or {})}


@command("grant-add")
def cmd_grant_add(payload, rest):
    return {"config": config.add_grant(payload.get("date"), payload.get("units"), payload.get("note", ""))}


@command("grant-remove")
def cmd_grant_remove(payload, rest):
    return {"config": config.remove_grant(str(payload.get("id", "")))}


def _job_alerts() -> tuple[list[dict], list[dict]]:
    from . import jobs

    alerts = []
    listed = []
    for job in jobs.list_jobs()[:40]:
        if job.get("status") in jobs.FINAL and not job.get("notified"):
            title = {
                "done": f"任务「{job['name']}」完成了",
                "failed": f"任务「{job['name']}」失败了",
                "cancelled": f"任务「{job['name']}」已取消",
            }[job["status"]]
            body = job.get("error") or (
                f"下载了 {job.get('outputs', 0)} 个输出文件，约 {job.get('est_cost') or 0:.2f} 单元。"
            )
            alerts.append(
                {
                    "id": f"job:{job['id']}:{job['status']}",
                    "kind": "job",
                    "level": "info" if job["status"] == "done" else "warn",
                    "title": title,
                    "body": body,
                    "job_id": job["id"],
                }
            )
            with jobs.job_file(job["id"]).edit() as saved:
                saved["notified"] = True
        listed.append(jobs.public(job))
    return alerts, listed


@command("tick")
def cmd_tick(payload, rest):
    """Everything the app shows, plus reminders and auto-stop. Called on a timer."""
    from . import jobs, kernel

    now = time.time()
    cfg = config.load()
    base = {"config": cfg, "catalog": catalog.as_dicts(), "presets": config.PLAN_PRESETS, "now": now}
    jobs.watch(worker_cmd())
    try:
        sess = _session()
        api = _api(sess)
        usage_now = api.ccu()
    except EngineError as err:
        # Colab refusing the saved sign-in (401) also means: offer a fresh one.
        reason = NotSignedIn(err.message, err.hint, code="rejected") if err.code == "auth" else err
        if not isinstance(reason, NotSignedIn):
            raise
        _, job_list = _job_alerts()
        return {
            **base,
            "signed_in": False,
            "reason": reason.message,
            "reason_hint": reason.hint,
            "reason_code": reason.code,
            "jobs": job_list,
            "next_poll": 1800,
        }
    live = api.runtimes()
    led = load_ledger()
    learned = led.get("rates", {})
    active = registry.sync(now, live, learned)

    with ThreadPoolExecutor(max_workers=4) as pool:
        states = dict(zip([rt["endpoint"] for rt in live], pool.map(kernel.kernel_state, live)))
    runtimes = [describe(rt, active.get(rt["endpoint"], {}), states.get(rt["endpoint"]), now, learned) for rt in live]

    balance, rate, count = usage_now["balance"], usage_now["rate"], usage_now["count"]
    keys = [catalog.rate_key(r["accelerator"], r["shape"]) for r in runtimes]
    with ledger_file().edit() as led:
        ledger.record_snapshot(led, now, balance, rate, count, keys, cfg)
        account = led.setdefault("account", {})
        if not account.get("email") or now - account.get("checked", 0) > DAY:
            from . import auth

            account["email"] = auth.email(sess) or account.get("email")
            account["tier"] = api.subscription() or account.get("tier")
            account["checked"] = now
        snapshot = dict(led)

    learned = snapshot.get("rates", {})
    fc = ledger.forecast(balance, now, ledger.all_grants(snapshot, cfg, now))
    alerts = ledger.build_alerts(now, balance, fc, cfg, snapshot, runtimes)

    for decision in ledger.autostop(runtimes, cfg):
        rt = next(r for r in runtimes if r["endpoint"] == decision["endpoint"])
        if decision["action"] == "warn":
            alerts.append(
                {
                    "id": f"idle:{rt['endpoint']}:{int(rt['idle_since'] or 0)}",
                    "kind": "idle",
                    "level": "warn",
                    "title": f"{rt['name']} 已闲置 {rt['idle_minutes']:.0f} 分钟",
                    "body": f"约 {decision['stop_in']:.0f} 分钟后自动停止。要继续用就在运行时里点「保持运行」。",
                    "endpoint": rt["endpoint"],
                }
            )
            continue
        reason = "autostop_" + decision["reason"]
        registry.update(rt["endpoint"], stop_reason=reason)
        try:
            api.unassign(rt["endpoint"])
        except EngineError as e:
            alerts.append(
                {
                    "id": f"autostop-failed:{rt['endpoint']}:{int(now // 3600)}",
                    "kind": "autostop",
                    "level": "critical",
                    "title": f"自动停止 {rt['name']} 失败",
                    "body": f"{e.message} 请手动停止，避免继续消耗。",
                    "endpoint": rt["endpoint"],
                }
            )
            continue
        entry = registry.finish(rt["endpoint"], now, learned, reason) or {}
        why = (
            f"闲置超过 {cfg['autostop']['idle_minutes'] + cfg['autostop']['grace_minutes']} 分钟"
            if decision["reason"] == "idle"
            else f"运行超过 {cfg['autostop']['max_hours']:g} 小时上限"
        )
        alerts.append(
            {
                "id": f"autostop:{rt['endpoint']}",
                "kind": "autostop",
                "level": "info",
                "title": f"已自动停止 {rt['name']}",
                "body": f"{why}。本次用时 {entry.get('minutes', rt['minutes']):.0f} 分钟，约 {entry.get('est_cost', rt['est_cost']):.2f} 单元。",
            }
        )
        runtimes = [r for r in runtimes if r["endpoint"] != rt["endpoint"]]

    job_alerts, job_list = _job_alerts()
    alerts.extend(job_alerts)
    with ledger_file().edit() as led:
        ledger.mark_notified(alerts, led, now, cfg["reminders"]["notify"])

    running_jobs = any(j.get("status") in jobs.ACTIVE for j in job_list)
    history = registry.load().get("history", [])[-30:][::-1]
    return {
        **base,
        "signed_in": True,
        "account": {k: v for k, v in snapshot.get("account", {}).items() if k in ("email", "tier")},
        "ccu": {"balance": balance, "rate": rate, "count": count},
        "runtimes": runtimes,
        "forecast": fc,
        "estimates": ledger.estimates(balance, learned),
        "usage": ledger.usage(snapshot, now),
        "series": ledger.balance_series(snapshot, now),
        "tracking_since": snapshot.get("tracking_since"),
        "alerts": alerts,
        "jobs": job_list,
        "history": history,
        "next_poll": 120 if runtimes or running_jobs else 900,
    }


@command("gpu-plan")
def cmd_gpu_plan(payload, rest):
    from . import gpu_plan

    plan = gpu_plan.run(payload)
    titles = {
        "success": "申请成功", "existing": "已有同型号运行时", "expired": "已到期",
        "attention": "需要核对", "failed": "已停止",
    }
    alert = None
    if plan and plan["status"] in titles:
        status = plan["status"]
        models = plan["accel"] if status in {"success", "existing"} else " → ".join(plan["accels"])
        alert = {
            "id": f"gpu:{plan['id']}", "kind": "gpu", "endpoint": plan["endpoint"],
            "level": {"success": "info", "attention": "critical"}.get(status, "warn"),
            "title": f"定时申请 {models} · {titles[status]}", "body": plan["message"],
        }
        enabled = config.load()["reminders"]["notify"]
        with ledger_file().edit() as led:
            ledger.mark_notified([alert], led, time.time(), enabled)
    return {"plan": plan, "alert": alert}


@command("start")
def cmd_start(payload, rest):
    accel = payload.get("accel", "T4")
    high_mem = bool(payload.get("high_mem"))
    protocol.emit({"type": "progress", "text": f"正在申请 {catalog.label(accel)}…"})
    api = _api()
    rt = api.assign(accel, high_mem)
    now = time.time()
    name = (payload.get("name") or "").strip()[:40] or f"{catalog.label(accel)} · {time.strftime('%H:%M')}"
    registry.created(rt["endpoint"], now, rt["accelerator"], rt["shape"], name)
    learned = load_ledger().get("rates", {})
    return describe(rt, registry.get(rt["endpoint"]), None, now, learned)


@command("stop")
def cmd_stop(payload, rest):
    endpoint = payload.get("endpoint", "")
    api = _api()
    registry.update(endpoint, stop_reason="manual")
    api.unassign(endpoint)
    return registry.finish(endpoint, time.time(), load_ledger().get("rates", {}), "manual") or {}


@command("pin")
def cmd_pin(payload, rest):
    return registry.update(payload["endpoint"], pinned=bool(payload.get("pinned", True)))


@command("rename")
def cmd_rename(payload, rest):
    return registry.update(payload["endpoint"], name=str(payload.get("name", ""))[:40])


@command("exec")
def cmd_exec(payload, rest):
    from . import kernel

    endpoint = payload.get("endpoint", "")
    code = payload.get("code", "")
    if not code.strip():
        raise EngineError("bad_request", "没有要运行的代码。")
    api = _api()
    rt, info = _runtime_and_info(api, endpoint)
    registry.update(endpoint, last_exec=time.time())
    try:
        result = kernel.execute(
            rt,
            info.get("kernel_id"),
            code,
            protocol.emit,
            on_kernel=lambda kid: registry.update(endpoint, kernel_id=kid),
            timeout=payload.get("timeout"),
        )
    finally:
        registry.update(endpoint, last_exec=time.time())
    return result


@command("interrupt")
def cmd_interrupt(payload, rest):
    from . import kernel

    rt, info = _runtime_and_info(_api(), payload.get("endpoint", ""))
    kernel.interrupt(rt, info.get("kernel_id"))
    return {}


@command("restart")
def cmd_restart(payload, rest):
    from . import kernel

    rt, info = _runtime_and_info(_api(), payload.get("endpoint", ""))
    kernel.restart(rt, info.get("kernel_id"))
    return {}


@command("ls")
def cmd_ls(payload, rest):
    from .files import Files

    rt, _ = _runtime_and_info(_api(), payload.get("endpoint", ""))
    return Files(rt).ls(payload.get("path") or "content")


@command("upload")
def cmd_upload(payload, rest):
    from .files import Files

    rt, _ = _runtime_and_info(_api(), payload.get("endpoint", ""))
    local = os.path.expanduser(payload.get("local", ""))
    remote = payload.get("remote") or f"content/{os.path.basename(local)}"

    def progress(sent, total):
        protocol.emit({"type": "progress", "sent": sent, "total": total})

    return Files(rt).upload(local, remote, progress)


@command("download")
def cmd_download(payload, rest):
    from .files import Files

    rt, _ = _runtime_and_info(_api(), payload.get("endpoint", ""))
    return Files(rt).download(payload.get("remote", ""), payload.get("local", ""))


@command("rm")
def cmd_rm(payload, rest):
    from .files import Files

    rt, _ = _runtime_and_info(_api(), payload.get("endpoint", ""))
    Files(rt).rm(payload.get("path", ""))
    return {}


@command("mkdir")
def cmd_mkdir(payload, rest):
    from .files import Files

    rt, _ = _runtime_and_info(_api(), payload.get("endpoint", ""))
    Files(rt).mkdir(payload.get("path", ""))
    return {}


@command("jobs")
def cmd_jobs(payload, rest):
    from . import jobs

    return {"jobs": [jobs.public(j) for j in jobs.list_jobs()[:40]]}


@command("job-start")
def cmd_job_start(payload, rest):
    from . import gpu_plan, jobs

    gpu_plan.check_manual(payload.get("accel", "T4"))
    _session()  # fail fast when signed out
    job = jobs.create(payload, config.load()["jobs"]["download_to"], worker_cmd())
    return jobs.public(job)


@command("job-cancel")
def cmd_job_cancel(payload, rest):
    from . import jobs

    return jobs.public(jobs.cancel(str(payload.get("id", ""))))


@command("job-remove")
def cmd_job_remove(payload, rest):
    from . import jobs

    jobs.remove(str(payload.get("id", "")))
    return {}


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "job-worker":
        setup_logging()
        from . import jobs

        return jobs.work(argv[1])
    protocol.claim_stdout()
    setup_logging()
    if not argv or argv[0] in ("-h", "--help"):
        protocol.fail({"code": "usage", "message": "用法：engine <command>，命令：" + ", ".join(sorted(COMMANDS))})
        return 64
    if argv[0] == "--version":
        protocol.done(cmd_version({}, []))
        return 0
    name, rest = argv[0], argv[1:]
    payload: dict = {}
    try:
        # `login` keeps stdin open for the sign-in code the user pastes.
        if name != "login" and not sys.stdin.isatty():
            raw = sys.stdin.read()
            if raw.strip():
                import json

                payload = json.loads(raw)
        handler = COMMANDS.get(name)
        if os.environ.get("COLABKEEPER_DEMO") == "1":
            from . import demo

            handler = demo.COMMANDS.get(name, handler)
        if handler is None:
            raise EngineError("usage", f"不认识的命令：{name}")
        protocol.done(handler(payload, rest))
        return 0
    except EngineError as e:
        log.info("%s failed: %s", name, e.code)
        protocol.fail(e.to_dict())
        return 2
    except Exception as e:  # report instead of dying silently
        log.exception("%s crashed", name)
        protocol.fail({"code": "internal", "message": f"{type(e).__name__}: {e}", "hint": "详细信息在 engine.log。"})
        return 3
