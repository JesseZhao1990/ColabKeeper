import copy

import pytest

from colabkeeper import config, ledger
from colabkeeper.cli import describe
from colabkeeper.errors import EngineError

DAY = ledger.DAY
NOW = 1_800_000_000.0  # fixed clock for every test


def cfg(**over):
    c = copy.deepcopy(config.DEFAULTS)
    for section, values in over.items():
        c[section].update(values)
    return c


def grants(*ages_units):
    return [{"t": NOW - age * DAY, "units": units, "source": "detected"} for age, units in ages_units]


# ---------------------------------------------------------------- forecast


def test_balance_fills_newest_grants_first():
    fc = ledger.forecast(450, NOW, grants((80, 200), (50, 200), (20, 200)))
    by_age = {round((NOW - c["granted_at"]) / DAY): c["units"] for c in fc["chunks"]}
    assert by_age == {20: 200, 50: 200, 80: 50}
    assert fc["next"]["units"] == 50
    assert round((fc["next"]["expires_at"] - NOW) / DAY) == 10
    assert fc["unknown_units"] == 0


def test_balance_beyond_known_grants_is_unknown():
    fc = ledger.forecast(700, NOW, grants((50, 200), (20, 200)))
    assert fc["unknown_units"] == 300


def test_expired_grants_are_ignored():
    fc = ledger.forecast(100, NOW, grants((95, 500), (10, 50)))
    assert [c["units"] for c in fc["chunks"]] == [50]
    assert fc["unknown_units"] == 50


def test_zero_balance_has_no_next_expiry():
    fc = ledger.forecast(0, NOW, grants((10, 200)))
    assert fc["chunks"] == [] and fc["next"] is None


def test_plan_grants_cover_last_90_days_and_yield_to_detected():
    c = cfg(plan={"enabled": True, "units": 200.0, "day": 5})
    planned = ledger.plan_grants(c, NOW)
    assert 2 <= len(planned) <= 3
    assert all(NOW - ledger.EXPIRY < g["t"] <= NOW for g in planned)
    led = ledger.empty()
    led["grants"] = [{"t": planned[0]["t"] + 2 * DAY, "units": 210.0, "source": "detected"}]
    merged = ledger.all_grants(led, c, NOW)
    assert sum(1 for g in merged if g["source"] == "plan") == len(planned) - 1
    assert any(g["source"] == "detected" for g in merged)


def test_manual_grant_wins_over_detected_on_same_days():
    c = cfg()
    day = ledger.local_day(NOW - 30 * DAY).isoformat()
    c["grants"] = [{"id": "a", "date": day, "units": 500, "note": "赠送"}]
    led = ledger.empty()
    led["grants"] = [{"t": NOW - 29.5 * DAY, "units": 480.0, "source": "detected"}]
    merged = ledger.all_grants(led, c, NOW)
    assert [g["source"] for g in merged] == ["manual"]


# ---------------------------------------------------------------- snapshots


def test_balance_jump_is_recorded_as_grant_and_snapped():
    led = ledger.empty()
    c = cfg(plan={"enabled": True, "units": 200.0, "day": 1})
    ledger.record_snapshot(led, NOW - 1800, 100.0, 1.2, 1, ["T4"], c)
    grant = ledger.record_snapshot(led, NOW, 299.4, 0.0, 0, [], c)
    assert grant["units"] == 200.0
    assert led["grants"][-1]["source"] == "detected"


def test_small_increase_is_noise():
    led = ledger.empty()
    ledger.record_snapshot(led, NOW - 600, 100.0, 0.0, 0, [], cfg())
    assert ledger.record_snapshot(led, NOW, 100.3, 0.0, 0, [], cfg()) is None
    assert led["grants"] == []


def test_single_runtime_rate_is_learned_and_marks_use():
    led = ledger.empty()
    ledger.record_snapshot(led, NOW, 100.0, 1.24, 1, ["T4"], cfg())
    assert led["rates"]["T4"]["rate"] == 1.24
    assert led["last_use"] == NOW
    ledger.record_snapshot(led, NOW + 60, 99.9, 2.5, 2, ["T4", "L4"], cfg())
    assert "L4" not in led["rates"]


def test_unchanged_balance_is_throttled():
    led = ledger.empty()
    ledger.record_snapshot(led, NOW, 50.0, 0.0, 0, [], cfg())
    ledger.record_snapshot(led, NOW + 300, 50.0, 0.0, 0, [], cfg())
    assert len(led["snapshots"]) == 1
    ledger.record_snapshot(led, NOW + ledger.SNAPSHOT_EVERY + 1, 50.0, 0.0, 0, [], cfg())
    assert len(led["snapshots"]) == 2


def test_usage_counts_only_drops_while_runtime_on():
    led = ledger.empty()
    led["snapshots"] = [
        {"t": NOW - 3 * DAY, "b": 100.0, "r": 1.2, "n": 1},
        {"t": NOW - 3 * DAY + 3600, "b": 98.8, "r": 0.0, "n": 0},
        {"t": NOW - 1 * DAY, "b": 60.0, "r": 0.0, "n": 0},  # expiry, not use
    ]
    assert ledger.usage(led, NOW) == {"week": 1.2, "month": 1.2}


# ---------------------------------------------------------------- alerts


def test_expiry_alert_buckets_and_levels():
    c = cfg()
    led = {"rates": {"T4": {"rate": 1.2}}}
    fc = ledger.forecast(30, NOW, grants((80, 30)))  # expires in 10 days
    alerts = ledger.build_alerts(NOW, 30, fc, c, led, [])
    expiry = [a for a in alerts if a["kind"] == "expiry"][0]
    assert expiry["id"].endswith(":14") and expiry["level"] == "warn"
    assert "25 小时" in expiry["body"]  # 30 units / 1.2 per hour
    fc = ledger.forecast(30, NOW, grants((88, 30)))  # 2 days left
    expiry = [a for a in ledger.build_alerts(NOW, 30, fc, c, led, []) if a["kind"] == "expiry"][0]
    assert expiry["id"].endswith(":3") and expiry["level"] == "critical"


def test_no_expiry_alert_when_far_away():
    fc = ledger.forecast(30, NOW, grants((10, 30)))
    assert not [a for a in ledger.build_alerts(NOW, 30, fc, cfg(), {}, []) if a["kind"] == "expiry"]


def test_unused_nudge_after_quiet_days():
    led = {"last_use": NOW - 9 * DAY}
    alerts = ledger.build_alerts(NOW, 80, {"next": None}, cfg(), led, [])
    assert [a["kind"] for a in alerts] == ["unused"]
    assert ledger.build_alerts(NOW, 80, {"next": None}, cfg(), {"last_use": NOW - DAY}, []) == []


def test_long_running_runtime_alert_steps():
    rt = {"endpoint": "e1", "label": "T4", "minutes": 7 * 60, "est_cost": 8.4}
    alerts = ledger.build_alerts(NOW, 80, {"next": None}, cfg(), {"last_use": NOW}, [rt])
    assert alerts[0]["id"] == "long:e1:2"


def test_notifications_fire_once_and_respect_switch():
    led = ledger.empty()
    alerts = [{"id": "x"}]
    ledger.mark_notified(alerts, led, NOW, True)
    assert alerts[0]["notify"] is True
    again = [{"id": "x"}]
    ledger.mark_notified(again, led, NOW, True)
    assert again[0]["notify"] is False
    muted = [{"id": "y"}]
    ledger.mark_notified(muted, led, NOW, False)
    assert muted[0]["notify"] is False and "y" in led["notified"]


# ---------------------------------------------------------------- auto-stop


def rt(**kw):
    base = {"endpoint": "e", "created_by_app": True, "minutes": 60, "idle_minutes": 0}
    base.update(kw)
    return base


@pytest.mark.parametrize(
    "runtime,expected",
    [
        (rt(idle_minutes=20), []),
        (rt(idle_minutes=35), ["warn"]),
        (rt(idle_minutes=41), ["stop"]),
        (rt(idle_minutes=99, pinned=True), []),
        (rt(idle_minutes=99, job_id="j1"), []),
        (rt(idle_minutes=99, created_by_app=False), []),
        (rt(idle_minutes=None), []),
    ],
)
def test_autostop_rules(runtime, expected):
    assert [d["action"] for d in ledger.autostop([runtime], cfg())] == expected


def test_autostop_scope_all_and_max_hours():
    c = cfg(autostop={"scope": "all", "max_hours": 2})
    assert ledger.autostop([rt(created_by_app=False, idle_minutes=45)], c)[0]["action"] == "stop"
    decision = ledger.autostop([rt(minutes=121, idle_minutes=0)], c)[0]
    assert decision == {"endpoint": "e", "action": "stop", "reason": "max_hours"}
    assert ledger.autostop([rt(idle_minutes=999)], cfg(autostop={"enabled": False})) == []


def test_describe_uses_latest_activity_for_idle():
    info = {"started_at": NOW - 3600, "last_exec": NOW - 600}
    state = {"busy": False, "last_activity": NOW - 1200, "kernels": 1}
    out = describe({"endpoint": "e", "accelerator": "T4", "shape": "STANDARD"}, info, state, NOW, {})
    assert out["idle_minutes"] == 10.0 and out["minutes"] == 60.0
    busy = describe({"endpoint": "e", "accelerator": "T4", "shape": "STANDARD"}, info, {"busy": True}, NOW, {})
    assert busy["idle_minutes"] == 0.0
    unknown = describe({"endpoint": "e", "accelerator": "T4", "shape": "STANDARD"}, info, None, NOW, {})
    assert unknown["idle_minutes"] is None


# ---------------------------------------------------------------- settings


def test_config_validation_and_grants(tmp_path, monkeypatch):
    monkeypatch.setenv("COLABKEEPER_HOME", str(tmp_path))
    assert config.load()["autostop"]["idle_minutes"] == 30
    saved = config.update({"autostop": {"idle_minutes": 45}, "plan": {"enabled": True}})
    assert saved["autostop"]["idle_minutes"] == 45 and saved["plan"]["enabled"] is True
    with pytest.raises(EngineError):
        config.update({"autostop": {"idle_minutes": 1}})
    with pytest.raises(EngineError):
        config.update({"autostop": {"scope": "everything"}})
    assert config.load()["autostop"]["idle_minutes"] == 45
    added = config.add_grant("2026-11-20", 500, "赠送")
    gid = added["grants"][0]["id"]
    with pytest.raises(EngineError):
        config.add_grant("2999-01-01", 10)
    assert config.remove_grant(gid)["grants"] == []
