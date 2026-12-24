"""Balance history, grant detection, expiry forecast, reminders and auto-stop rules.

Colab only reports the current balance. Units expire 90 days after they are
granted and the oldest units are spent first, so the balance is made of the
newest grants in full plus part of an older one. Grants come from three
sources, in order of trust: recorded by hand, detected from balance jumps, and
assumed from the monthly subscription grant.

Everything here takes ``now`` explicitly so it can be unit tested.
"""

from __future__ import annotations

import calendar
import datetime as dt
from typing import Any

from . import catalog

HOUR = 3600.0
DAY = 86400.0
EXPIRY = 90 * DAY
GRANT_MIN = 0.5  # smaller balance increases are noise
SNAPSHOT_EVERY = 30 * 60  # keep an unchanged balance at most every 30 minutes
KEEP_DETAIL = 14 * DAY
KEEP_ALL = 200 * DAY
COMMON_GRANTS = (100.0, 200.0, 500.0, 1000.0, 2000.0)


def empty() -> dict[str, Any]:
    return {"snapshots": [], "grants": [], "rates": {}, "notified": {}, "account": {}}


def local_day(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts).date()


def noon(day: dt.date) -> float:
    return dt.datetime(day.year, day.month, day.day, 12).timestamp()


def fmt(units: float) -> str:
    return f"{units:.0f}" if units >= 100 else f"{units:.1f}"


# ---------------------------------------------------------------- snapshots


def _snap_amount(units: float, config: dict) -> float:
    """Round a detected grant to a known size when it is clearly one of them."""
    sizes = list(COMMON_GRANTS)
    plan = config.get("plan") or {}
    if plan.get("enabled") and float(plan.get("units", 0)) > 0:
        sizes.insert(0, float(plan["units"]))
    for size in sizes:
        if abs(units - size) <= size * 0.1:
            return size
    return round(units, 2)


def record_snapshot(
    ledger: dict,
    now: float,
    balance: float,
    rate: float,
    count: int,
    active_keys: list[str],
    config: dict,
) -> dict | None:
    """Store a balance reading. Returns a newly detected grant, if any."""
    snaps = ledger.setdefault("snapshots", [])
    prev = snaps[-1] if snaps else None
    grant = None
    if prev is None:
        ledger.setdefault("tracking_since", now)
    elif now > prev["t"]:
        prev_rate = float(prev.get("r", 0.0))
        # Spending since the last reading, capped at an hour: after a long gap
        # we cannot know when the runtime stopped.
        used = prev_rate * min((now - prev["t"]) / HOUR, 1.0)
        jump = balance - float(prev["b"])
        if jump >= GRANT_MIN:
            grant = _add_detected(ledger, now, _snap_amount(jump + used, config))
        if rate > 0 or prev_rate > 0 or float(prev["b"]) - balance > 0.05:
            ledger["last_use"] = now
    elif rate > 0:
        ledger["last_use"] = now
    if prev is None and rate > 0:
        ledger["last_use"] = now

    changed = (
        prev is None
        or abs(balance - float(prev["b"])) >= 0.005
        or abs(rate - float(prev.get("r", 0.0))) >= 0.005
        or count != int(prev.get("n", 0))
    )
    if changed or now - prev["t"] >= SNAPSHOT_EVERY:
        snaps.append({"t": round(now, 1), "b": round(balance, 3), "r": round(rate, 3), "n": int(count)})

    # With exactly one runtime on, the account rate is that runtime's rate.
    if count == 1 and len(active_keys) == 1 and rate > 0:
        ledger.setdefault("rates", {})[active_keys[0]] = {"rate": round(rate, 3), "t": round(now)}
    compact(ledger, now)
    return grant


def _add_detected(ledger: dict, now: float, units: float) -> dict:
    grants = ledger.setdefault("grants", [])
    for g in reversed(grants):
        if g.get("source") == "detected" and now - g["t"] <= 2 * HOUR:
            g["units"] = round(g["units"] + units, 2)
            return g
    g = {"t": round(now, 1), "units": round(units, 2), "source": "detected"}
    grants.append(g)
    return g


def compact(ledger: dict, now: float) -> None:
    kept: list[dict] = []
    last_old = None
    for s in ledger.get("snapshots", []):
        age = now - s["t"]
        if age > KEEP_ALL:
            continue
        if age > KEEP_DETAIL:
            if last_old is not None and s["t"] - last_old < 6 * HOUR:
                continue
            last_old = s["t"]
        kept.append(s)
    ledger["snapshots"] = kept
    ledger["grants"] = [g for g in ledger.get("grants", []) if now - g["t"] <= KEEP_ALL]
    ledger["notified"] = {k: v for k, v in ledger.get("notified", {}).items() if now - v <= 120 * DAY}


# ---------------------------------------------------------------- forecast


def plan_grants(config: dict, now: float) -> list[dict]:
    plan = config.get("plan") or {}
    units = float(plan.get("units", 0) or 0)
    if not plan.get("enabled") or units <= 0:
        return []
    today = local_day(now)
    year, month = today.year, today.month
    out = []
    for _ in range(5):
        last = calendar.monthrange(year, month)[1]
        t = noon(dt.date(year, month, min(int(plan.get("day", 1)), last)))
        if now - EXPIRY < t <= now:
            out.append({"t": t, "units": units, "source": "plan"})
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return out


def all_grants(ledger: dict, config: dict, now: float) -> list[dict]:
    manual = []
    for g in config.get("grants", []):
        try:
            manual.append(
                {
                    "t": noon(dt.date.fromisoformat(g["date"])),
                    "units": float(g["units"]),
                    "source": "manual",
                    "note": g.get("note", ""),
                    "id": g.get("id"),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    near = 4 * DAY
    detected = [
        dict(g)
        for g in ledger.get("grants", [])
        if not any(abs(g["t"] - m["t"]) <= near for m in manual)
    ]
    known = manual + detected
    planned = [p for p in plan_grants(config, now) if not any(abs(p["t"] - k["t"]) <= near for k in known)]
    return sorted(known + planned, key=lambda g: g["t"])


def forecast(balance: float, now: float, grants: list[dict]) -> dict:
    """Split the balance into chunks by expiry date (newest grants are intact)."""
    active = [g for g in grants if now - EXPIRY < g["t"] <= now + HOUR]
    remaining = max(0.0, balance)
    chunks = []
    for g in sorted(active, key=lambda g: g["t"], reverse=True):
        if remaining <= 0.005:
            break
        take = min(float(g["units"]), remaining)
        if take >= 0.01:
            chunks.append(
                {
                    "granted_at": g["t"],
                    "expires_at": g["t"] + EXPIRY,
                    "units": round(take, 2),
                    "source": g["source"],
                    "note": g.get("note", ""),
                }
            )
        remaining -= take
    chunks.sort(key=lambda c: c["expires_at"])
    nxt = next((c for c in chunks if c["units"] >= 0.5), None)
    return {"chunks": chunks, "unknown_units": round(max(0.0, remaining), 2), "next": nxt}


def estimates(balance: float, learned: dict) -> list[dict]:
    rows = []
    for a in catalog.ACCELERATORS:
        rate, source = catalog.rate_for(a.id, "STANDARD", learned)
        rows.append(
            {
                "id": a.id,
                "label": a.label,
                "memory": a.memory,
                "rate": rate,
                "source": source,
                "hours": round(balance / rate, 1) if rate > 0 else None,
            }
        )
    return rows


def usage(ledger: dict, now: float) -> dict:
    """Units spent while a runtime was known to be on, over 7 and 30 days."""
    snaps = ledger.get("snapshots", [])
    week = month = 0.0
    for prev, cur in zip(snaps, snaps[1:]):
        drop = float(prev["b"]) - float(cur["b"])
        on = prev.get("r", 0) > 0 or cur.get("r", 0) > 0 or prev.get("n", 0) > 0 or cur.get("n", 0) > 0
        if drop <= 0 or not on:
            continue
        age = now - cur["t"]
        if age <= 30 * DAY:
            month += drop
        if age <= 7 * DAY:
            week += drop
    return {"week": round(week, 2), "month": round(month, 2)}


def balance_series(ledger: dict, now: float, days: int = 30) -> list[dict]:
    by_day: dict[str, float] = {}
    for s in ledger.get("snapshots", []):
        if now - s["t"] <= days * DAY:
            by_day[local_day(s["t"]).isoformat()] = s["b"]
    return [{"day": d, "balance": b} for d, b in sorted(by_day.items())]


# ---------------------------------------------------------------- reminders


def build_alerts(
    now: float,
    balance: float,
    fc: dict,
    config: dict,
    ledger: dict,
    runtimes: list[dict],
) -> list[dict]:
    rem = config["reminders"]
    learned = ledger.get("rates", {})
    alerts = []

    nxt = fc.get("next")
    if nxt:
        days = (nxt["expires_at"] - now) / DAY
        if days <= rem["expiry_days"]:
            t4, _ = catalog.rate_for("T4", "STANDARD", learned)
            hours = nxt["units"] / t4
            when = " 24 小时内" if days < 1 else f" {int(days)} 天后"
            steps = sorted({int(rem["expiry_days"])} | {s for s in (7, 3, 1) if s < rem["expiry_days"]})
            bucket = min(s for s in steps if days <= s) if days <= steps[-1] else steps[-1]
            date = local_day(nxt["expires_at"]).isoformat()
            per_day = hours / max(days, 1.0)
            alerts.append(
                {
                    "id": f"expiry:{date}:{bucket}",
                    "kind": "expiry",
                    "level": "critical" if days <= 3 else "warn",
                    "title": f"{fmt(nxt['units'])} 个计算单元将在{when}过期",
                    "body": f"到期日 {date}。用 T4（约 {t4:g} 单元/小时）大约要跑 {hours:.0f} 小时，"
                    f"平均每天 {per_day:.1f} 小时。",
                }
            )

    if not runtimes and balance >= 2:
        since = ledger.get("last_use") or ledger.get("tracking_since")
        if since:
            idle_days = (now - since) / DAY
            if idle_days >= rem["unused_days"]:
                year, week, _ = local_day(now).isocalendar()
                alerts.append(
                    {
                        "id": f"unused:{year}-{week}",
                        "kind": "unused",
                        "level": "info",
                        "title": f"已经 {int(idle_days)} 天没用 Colab 了",
                        "body": f"余额 {fmt(balance)} 单元。可以在「任务」里挑一个脚本放到 GPU 上跑。",
                    }
                )

    step = rem["long_run_hours"] * 60
    for rt in runtimes:
        minutes = rt.get("minutes", 0)
        if minutes >= step and not rt.get("job_id"):
            alerts.append(
                {
                    "id": f"long:{rt['endpoint']}:{int(minutes // step)}",
                    "kind": "long_run",
                    "level": "warn",
                    "title": f"{rt['label']} 运行时已开了 {minutes / 60:.1f} 小时",
                    "body": f"已消耗约 {fmt(rt.get('est_cost', 0))} 单元。不用了记得停止。",
                    "endpoint": rt["endpoint"],
                }
            )
    return alerts


def mark_notified(alerts: list[dict], ledger: dict, now: float, enabled: bool) -> None:
    """Flag alerts the app should pop as notifications (each id once)."""
    seen = ledger.setdefault("notified", {})
    for a in alerts:
        fresh = a["id"] not in seen
        a["notify"] = bool(enabled) and fresh
        if fresh:
            seen[a["id"]] = now


# ---------------------------------------------------------------- auto-stop


def autostop(runtimes: list[dict], config: dict) -> list[dict]:
    """Decide which runtimes to warn about or stop. Unknown idleness never stops."""
    rule = config["autostop"]
    if not rule["enabled"]:
        return []
    out = []
    for rt in runtimes:
        if rt.get("job_id") or rt.get("pinned"):
            continue
        if rule["scope"] == "app" and not rt.get("created_by_app"):
            continue
        if rule["max_hours"] and rt.get("minutes", 0) >= rule["max_hours"] * 60:
            out.append({"endpoint": rt["endpoint"], "action": "stop", "reason": "max_hours"})
            continue
        idle = rt.get("idle_minutes")
        if idle is None:
            continue
        limit = rule["idle_minutes"] + rule["grace_minutes"]
        if idle >= limit:
            out.append({"endpoint": rt["endpoint"], "action": "stop", "reason": "idle"})
        elif idle >= rule["idle_minutes"]:
            out.append(
                {
                    "endpoint": rt["endpoint"],
                    "action": "warn",
                    "reason": "idle",
                    "stop_in": round(limit - idle, 1),
                }
            )
    return out
