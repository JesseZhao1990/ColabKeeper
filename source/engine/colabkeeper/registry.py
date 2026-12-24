"""Local notes about runtimes: names, start times, kernels, activity and history.

Colab's assignment list has no names or start times, so the engine keeps
them here, keyed by the runtime endpoint.
"""

from __future__ import annotations

import copy

from . import catalog
from .store import JsonFile

HISTORY_LIMIT = 200


def _file() -> JsonFile:
    return JsonFile("runtimes.json", lambda: {"active": {}, "history": []})


def load() -> dict:
    return _file().load()


def _history_entry(endpoint: str, info: dict, now: float, learned: dict, reason: str) -> dict:
    started = info.get("started_at") or info.get("first_seen") or now
    minutes = max(0.0, (now - started) / 60)
    rate, _ = catalog.rate_for(info.get("accelerator", "CPU"), info.get("shape"), learned)
    return {
        "endpoint": endpoint,
        "name": info.get("name", ""),
        "accelerator": info.get("accelerator", "CPU"),
        "shape": info.get("shape", "STANDARD"),
        "started_at": started,
        "ended_at": now,
        "minutes": round(minutes, 1),
        "est_cost": round(rate * minutes / 60, 2),
        "reason": reason,
        "created_by_app": bool(info.get("created_by_app")),
        "job_id": info.get("job_id"),
    }


def sync(now: float, live: list[dict], learned: dict) -> dict:
    """Merge the live assignment list in; runtimes that disappeared go to history.

    A runtime has to be missing from two lists in a row before it counts as
    ended, so one odd empty response doesn't drop its name, pin or the
    "started here" flag that auto-stop relies on.
    """
    with _file().edit() as reg:
        active = reg.setdefault("active", {})
        live_ids = {r["endpoint"] for r in live}
        for endpoint in list(active):
            info = active[endpoint]
            if endpoint in live_ids:
                info.pop("missing_since", None)
                continue
            if "missing_since" not in info:
                info["missing_since"] = now
                continue
            active.pop(endpoint)
            reason = info.get("stop_reason") or "ended"
            ended = info["missing_since"]
            reg.setdefault("history", []).append(_history_entry(endpoint, info, ended, learned, reason))
        for r in live:
            info = active.setdefault(r["endpoint"], {"first_seen": now, "created_by_app": False, "name": ""})
            info["accelerator"] = r["accelerator"]
            info["shape"] = r["shape"]
        reg["history"] = reg.get("history", [])[-HISTORY_LIMIT:]
        return {k: copy.deepcopy(v) for k, v in active.items() if k in live_ids}


def created(endpoint: str, now: float, accelerator: str, shape: str, name: str, job_id: str | None = None) -> None:
    with _file().edit() as reg:
        info = reg.setdefault("active", {}).setdefault(endpoint, {"first_seen": now})
        info.update(
            {
                "created_by_app": True,
                "started_at": now,
                "accelerator": accelerator,
                "shape": shape,
                "name": name,
                "job_id": job_id,
            }
        )


def get(endpoint: str) -> dict:
    return copy.deepcopy(load().get("active", {}).get(endpoint, {}))


def update(endpoint: str, **fields) -> dict:
    with _file().edit() as reg:
        info = reg.setdefault("active", {}).setdefault(endpoint, {})
        info.update(fields)
        return copy.deepcopy(info)


def finish(endpoint: str, now: float, learned: dict, reason: str) -> dict | None:
    """Move a runtime we just released into history."""
    with _file().edit() as reg:
        info = reg.setdefault("active", {}).pop(endpoint, None)
        if info is None:
            return None
        entry = _history_entry(endpoint, info, now, learned, reason)
        reg.setdefault("history", []).append(entry)
        reg["history"] = reg["history"][-HISTORY_LIMIT:]
        return entry
