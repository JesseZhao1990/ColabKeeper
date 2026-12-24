"""User settings, owned by the engine so defaults and validation live in one place."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from typing import Any

from .errors import EngineError
from .store import JsonFile

PLAN_PRESETS = [
    {"name": "Google AI Pro", "units": 200},
    {"name": "Google AI Ultra", "units": 2000},
    {"name": "Colab Pro", "units": 100},
    {"name": "Colab Pro+", "units": 500},
]

DEFAULTS: dict[str, Any] = {
    # Monthly grant that comes with a subscription. Used to estimate when the
    # current balance expires (units expire 90 days after they are granted).
    "plan": {"enabled": False, "name": "Google AI Pro", "units": 200.0, "day": 1},
    # One-off grants the user records by hand: {"id", "date", "units", "note"}.
    "grants": [],
    "reminders": {
        "notify": True,
        "expiry_days": 14,  # warn when units expire within this many days
        "unused_days": 7,  # nudge after this many days without using Colab
        "long_run_hours": 3,  # remind when a runtime has been on this long
    },
    "autostop": {
        "enabled": True,
        "idle_minutes": 30,
        "grace_minutes": 10,
        "scope": "app",  # "app": only runtimes started here; "all": every runtime
        "max_hours": 0,  # 0 = no cap
    },
    "jobs": {"download_to": "~/Downloads/Colab 算力管家"},
}

_LIMITS = {
    ("plan", "units"): (0, 100000),
    ("plan", "day"): (1, 31),
    ("reminders", "expiry_days"): (1, 89),
    ("reminders", "unused_days"): (1, 90),
    ("reminders", "long_run_hours"): (1, 24),
    ("autostop", "idle_minutes"): (5, 600),
    ("autostop", "grace_minutes"): (0, 120),
    ("autostop", "max_hours"): (0, 24),
}


def _file() -> JsonFile:
    return JsonFile("config.json", dict)


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(out.get(key), dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load() -> dict:
    return _merge(DEFAULTS, _file().load())


def _validate(cfg: dict) -> None:
    for (section, key), (lo, hi) in _LIMITS.items():
        value = cfg[section][key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EngineError("bad_config", f"{section}.{key} 需要是数字。")
        if not lo <= value <= hi:
            raise EngineError("bad_config", f"{section}.{key} 需要在 {lo} 到 {hi} 之间。")
    if cfg["autostop"]["scope"] not in ("app", "all"):
        raise EngineError("bad_config", "autostop.scope 只能是 app 或 all。")
    for flag in (("plan", "enabled"), ("reminders", "notify"), ("autostop", "enabled")):
        if not isinstance(cfg[flag[0]][flag[1]], bool):
            raise EngineError("bad_config", f"{flag[0]}.{flag[1]} 需要是开关值。")
    if not isinstance(cfg["grants"], list):
        raise EngineError("bad_config", "grants 需要是列表。")


def update(patch: dict) -> dict:
    """Deep-merge ``patch`` into the saved settings (grants are edited separately)."""
    patch = {k: v for k, v in (patch or {}).items() if k in DEFAULTS and k != "grants"}
    with _file().edit() as saved:
        merged = _merge(_merge(DEFAULTS, saved), patch)
        _validate(merged)
        saved.clear()
        saved.update(merged)
    return load()


def add_grant(date: str, units: float, note: str = "") -> dict:
    try:
        day = dt.date.fromisoformat(str(date))
    except ValueError as e:
        raise EngineError("bad_grant", "日期格式应为 YYYY-MM-DD。") from e
    if day > dt.date.today():
        raise EngineError("bad_grant", "发放日期不能晚于今天。")
    try:
        amount = float(units)
    except (TypeError, ValueError) as e:
        raise EngineError("bad_grant", "单元数需要是数字。") from e
    if not 0 < amount <= 100000:
        raise EngineError("bad_grant", "单元数需要大于 0。")
    entry = {"id": uuid.uuid4().hex[:8], "date": day.isoformat(), "units": amount, "note": str(note)[:60]}
    with _file().edit() as saved:
        saved.setdefault("grants", []).append(entry)
    return load()


def remove_grant(grant_id: str) -> dict:
    with _file().edit() as saved:
        saved["grants"] = [g for g in saved.get("grants", []) if g.get("id") != grant_id]
    return load()
