"""One persistent, single-success GPU request, driven by the menu-bar app.

One process per operation, no sleeping worker. Only an explicit, due 'step'
can allocate. A crash during a POST leaves a durable 'requesting' marker.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import time
import uuid

from filelock import FileLock, Timeout

from . import catalog, registry
from .errors import EngineError
from .store import JsonFile, home

ACTIVE = {"waiting", "paused", "requesting"}
UNCERTAIN = "申请结果不确定，已停止重试。请刷新运行时列表，检查是否有新机器在扣费。"


def _file():
    return JsonFile("gpu-plan.json", dict)


def _save(plan: dict) -> None:
    with _file().edit() as data:
        data.clear()
        data.update(plan)


def _finish(plan, status, message, endpoint=None):
    plan.update(status=status, message=message, next_at=None, endpoint=endpoint)
    return plan


def _expired(plan):
    return plan["end_at"] is not None and time.time() >= plan["end_at"]


def _expire(plan):
    return _finish(plan, "expired", "已到截止时间，停止申请。")


def _retry(plan, message):
    if _expired(plan):
        return _expire(plan)
    due = time.time() + plan["interval"] * 60
    plan.update(status="waiting", message=message, next_at=due, endpoint=None)
    return plan


def _identity(session):
    from . import auth

    email = auth.email(session)
    if not email:
        raise EngineError("network", "暂时无法核对谷歌账号。")
    return _owner(email)


def _owner(email):
    return hashlib.sha256(email.strip().casefold().encode()).hexdigest()


def _validate_models(models, high_mem):
    if (not isinstance(models, list) or not models
            or any(not isinstance(m, str) or m not in catalog.BY_ID or catalog.BY_ID[m].variant != "GPU"
                   for m in models)
            or len(set(models)) != len(models)):
        raise EngineError("bad_plan", "请选择至少一种 GPU 型号，不能重复。")
    if not isinstance(high_mem, bool) or (high_mem and not any(catalog.BY_ID[m].high_mem for m in models)):
        raise EngineError("bad_plan", "所选型号不支持这个内存配置。")


def _create(payload):
    from . import auth

    models = payload.get("accels", [payload.get("accel")])
    high_mem = payload.get("high_mem", False)
    _validate_models(models, high_mem)
    if "accel" in payload and payload["accel"] != models[0]:
        raise EngineError("bad_plan", "首选型号与候选列表不一致。")
    interval = payload.get("interval", 10)
    duration = payload.get("duration", 360)
    minimum = payload.get("min_balance", 0)
    start = payload.get("start_at", time.time())
    if type(interval) is not int or not 5 <= interval <= 60:
        raise EngineError("bad_plan", "重试间隔必须是 5 到 60 分钟的整数。")
    if type(duration) is not int or not 0 <= duration <= 10080:
        raise EngineError("bad_plan", "持续时间应在 7 天以内，或设为 0 表示直到成功。")
    if type(minimum) not in (int, float) or not 0 <= minimum <= 100000:
        raise EngineError("bad_plan", "最低余额应在 0 到 100000 单元之间。")
    if type(start) not in (int, float) or not time.time() - 60 <= start <= time.time() + 366 * 86400:
        raise EngineError("bad_plan", "请重新选择未来一年内的开始时间。")

    demo = os.environ.get("COLABKEEPER_DEMO") == "1"
    owner = _owner("demo@example.com") if demo else _identity(auth.session())
    if payload.get("email") and owner != _owner(payload["email"]):
        raise EngineError("account_changed", "谷歌账号已更换，请重新确认登录账号。")
    return {
        "id": uuid.uuid4().hex, "_owner": owner, "_demo": demo,
        "accel": models[0], "accels": models, "rounds": 0,
        "high_mem": high_mem, "interval": interval, "min_balance": minimum,
        "start_at": start, "end_at": start + duration * 60 if duration else None,
        "next_at": start, "last_at": None, "attempts": 0,
        "status": "waiting", "message": "等待首次申请。", "endpoint": None,
    }


def _preflight(plan):
    from . import auth
    from .api import Api

    if plan["_demo"]:
        from .demo import PlanApi
        api = PlanApi(plan)
    else:
        session = auth.session()
        if _identity(session) != plan["_owner"]:
            raise EngineError("account_changed", "谷歌账号已更换，已停止申请。")
        api = Api(session)
    usage = api.ccu()
    balance = usage["balance"]
    if not math.isfinite(balance) or balance <= 0 or balance < plan["min_balance"]:
        raise EngineError("balance", "余额已用完或低于设定值，已停止申请。")
    live = api.runtimes()
    if usage["count"] > len(live):
        raise EngineError("unavailable", "运行时列表可能不完整。")
    return api, live


def _assign_once(api, plan, accel):
    # The CLI would otherwise issue up to four POSTs for one scheduled attempt.
    # This engine process runs a single command. Reuse one notebook UUID for
    # the plan so the CLI can reconcile a prior request before submitting.
    key = "COLAB_CLI_ASSIGN_RETRIES"
    old = os.environ.get(key)
    os.environ[key] = "0"
    try:
        high_mem = plan["high_mem"] and catalog.BY_ID[accel].high_mem
        return api.assign(accel, high_mem, notebook_id=uuid.UUID(plan["id"]))
    finally:
        if old is None:
            del os.environ[key]
        else:
            os.environ[key] = old


def _verify(plan, api, before, response):
    endpoint = response["endpoint"]
    if not endpoint or any(r["endpoint"] == endpoint for r in before) or registry.get(endpoint):
        return _finish(plan, "attention", "返回了已有或未知的运行时，未接管或释放。请检查列表。", endpoint)
    plan["endpoint"] = endpoint
    _save(plan)
    try:
        # New assignments may take a moment to appear. Repeat just the
        # inventory read, never the allocation, when the first list lags.
        actual = next((rt for rt in api.runtimes() if rt["endpoint"] == endpoint), None)
        if not actual:
            time.sleep(2)
            actual = next((rt for rt in api.runtimes() if rt["endpoint"] == endpoint), None)
    except EngineError:
        actual = None
    if not actual:
        registry.created(endpoint, plan["last_at"], response["accelerator"], response["shape"], "定时申请 · 待核对")
        return _finish(plan, "attention", "已收到运行时编号，但暂时无法核对型号。请刷新列表检查扣费。", endpoint)
    accel, shape = actual["accelerator"], actual["shape"]
    name = f"{accel} · 定时申请"
    registry.created(endpoint, plan["last_at"], accel, shape, name)
    selected = accel in plan["accels"]
    if selected and response["accelerator"] != accel:
        return _finish(plan, "attention", "申请结果与运行时列表中的 GPU 型号不一致，请手动核对。", endpoint)
    wrong_memory = selected and catalog.BY_ID[accel].high_mem and (shape == "HIGH_RAM") != plan["high_mem"]
    if not selected or wrong_memory:
        try:
            api.unassign(endpoint)
        except EngineError:
            return _finish(plan, "attention", f"分到的 {accel} 配置不符且释放失败，请立即手动检查。", endpoint)
        registry.finish(endpoint, time.time(), {}, "gpu_mismatch")
        return _retry(plan, f"实际分配的 {accel} 配置不符，已释放。")
    plan["accel"] = accel
    return _finish(plan, "success", f"{accel} 已就绪，已停止重试。运行时开启后会消耗计算单元。", endpoint)


def check_manual(accel):
    plan = _file().load()
    if plan.get("status") in {"waiting", "requesting"} and accel in plan.get("accels", [plan["accel"]]):
        raise EngineError("plan_exists", f"已有 {accel} 定时申请。请先暂停或取消，再手动启动或提交任务。")


@contextlib.contextmanager
def allocation_lock(accel: str, *, manual=False):
    """Serialize same-model starts from schedules, manual requests and jobs."""
    try:
        with FileLock(home() / f"allocation-{accel}.lock", timeout=0):
            if manual:
                check_manual(accel)
            yield
    except Timeout as e:
        raise EngineError("plan_busy", f"正在申请 {accel}，请稍后检查运行时列表。") from e


def _step(plan):
    if plan["status"] != "waiting":
        return plan
    if _expired(plan):
        return _expire(plan)
    if time.time() < plan["next_at"]:
        return plan
    # Only a capacity refusal permits moving to the next model. Recheck
    # the account and inventory between requests, including all alternatives.
    for index, accel in enumerate(plan["accels"]):
        if _expired(plan):
            return _expire(plan)
        try:
            api, live = _preflight(plan)
        except EngineError as err:
            if err.code in {"network", "unavailable", "auth_refresh"}:
                return _retry(plan, "无法确认账号、余额或运行时列表，稍后重试。")
            return _finish(plan, "failed", err.message if err.code != "api" else "无法读取 Colab 状态，已停止申请。")
        for rt in live:
            if rt["accelerator"] in plan["accels"]:
                plan["accel"] = rt["accelerator"]
                return _finish(plan, "existing", f"已有 {rt['accelerator']} 运行时，未重复申请。请检查用途和内存配置。", rt["endpoint"])
        if _expired(plan):
            return _expire(plan)

        if index == 0:
            plan["rounds"] += 1
        plan.update(status="requesting", last_at=time.time(), attempts=plan["attempts"] + 1)
        _save(plan)
        try:
            response = _assign_once(api, plan, accel)
        except EngineError as err:
            if err.code == "capacity":
                continue
            if err.code in {"too_many", "forbidden", "not_eligible", "rate_limit", "auth"}:
                return _finish(plan, "failed", err.message)
            return _finish(plan, "attention", UNCERTAIN)
        return _verify(plan, api, live, response)
    return _retry(plan, "所选型号均无空闲，稍后按原顺序重试。")


def _change(plan, payload):
    action = payload.get("action")
    # Acquiring the operation lock means no earlier POST is still in progress.
    if plan.get("status") == "requesting":
        return _finish(plan, "attention", UNCERTAIN, plan["endpoint"])
    if action == "status":
        return plan
    if action == "logout":
        if plan.get("status") == "waiting":
            plan.update(status="paused", message="已退出登录。重新登录原账号后可手动恢复。")
        return plan
    if action == "create":
        if plan.get("status") in ACTIVE:
            raise EngineError("plan_exists", "已有定时申请，请先取消。")
        return _create(payload)
    if not plan or plan["id"] != payload.get("id"):
        raise EngineError("plan_changed", "定时申请已变更，请刷新。")
    if action == "step":
        _validate_models(plan["accels"], plan["high_mem"])
        with contextlib.ExitStack() as locks:
            for model in sorted(plan["accels"]):
                locks.enter_context(allocation_lock(model))
            return _step(plan)
    if action == "clear" and plan["status"] not in ACTIVE:
        return {}
    if action == "cancel" and plan["status"] in ACTIVE:
        return _finish(plan, "cancelled", "已取消定时申请。")
    if action == "pause" and plan["status"] == "waiting":
        plan.update(status="paused", message="已暂停，原定截止时间保持不变。")
        return plan
    if action == "resume" and plan["status"] == "paused":
        if _expired(plan):
            return _expire(plan)
        plan.update(status="waiting", message="已恢复，等待下一次申请。", next_at=max(time.time(), plan["next_at"]))
        return plan
    raise EngineError("bad_plan", "当前状态不支持该操作。")


def run(payload):
    try:
        with FileLock(home() / "gpu-plan.run.lock", timeout=0):
            saved = _file().load()
            if saved and saved["_demo"] != (os.environ.get("COLABKEEPER_DEMO") == "1"):
                raise EngineError("bad_plan", "演示与正式计划必须使用不同的数据目录。")
            if saved:
                # v1.1 had one request per round. A status read must not rewrite it.
                saved.setdefault("accels", [saved["accel"]])
                saved.setdefault("rounds", saved["attempts"])
            plan = _change(saved.copy(), payload)
            if plan != saved:
                _save(plan)
            return {k: v for k, v in plan.items() if not k.startswith("_")} or None
    except Timeout as e:
        raise EngineError("plan_busy", "正在处理定时申请，请稍后再试。") from e
