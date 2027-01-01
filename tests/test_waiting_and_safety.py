"""Unit tests for waiting-room alerts, safety gates, and bypass transitions."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.const import EVENT_WAITING_ALERT, NOTIF_WAITING_PREFIX
from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    DismissNotification,
    EmitEvent,
    RuntimeParams,
    SetBypass,
    SetChMode,
    SetTrvState,
    ShowNotification,
)
from custom_components.tado_otthing.schedule import default_two_slot_schedule
from tests.conftest import make_gateway, make_gateway_obs, make_room_obs, make_rooms

ROME = ZoneInfo("Europe/Rome")


def test_waiting_room_alert_never_forces_start_and_auto_dismisses(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    # Only room_d (300 W) requesting heat (< W_on 1800 W)
    obs = {rid: make_room_obs(t0, room_temp=19.5) for rid in live_engine.rooms}
    obs["room_d"] = make_room_obs(t0, room_temp=17.5)

    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs)
    assert snap0.waiting_alert_active is False
    assert snap0.ch_enabled is False

    # After 45 minutes -> persistent notification + event, STILL no forced CH start
    snap45 = live_engine.evaluate(t0 + timedelta(minutes=45), make_gateway_obs(), obs)
    assert snap45.waiting_alert_active is True
    assert snap45.ch_enabled is False
    assert not any(isinstance(a, SetChMode) and a.hvac_mode != "off" for a in snap45.actions)
    assert any(
        isinstance(a, ShowNotification) and a.notification_id == NOTIF_WAITING_PREFIX
        for a in snap45.actions
    )
    assert any(
        isinstance(a, EmitEvent) and a.event_type == EVENT_WAITING_ALERT for a in snap45.actions
    )

    # Demand ceases -> notification dismissed automatically
    warm_obs = {
        rid: make_room_obs(t0 + timedelta(minutes=50), room_temp=19.5) for rid in live_engine.rooms
    }
    snap_clear = live_engine.evaluate(t0 + timedelta(minutes=50), make_gateway_obs(), warm_obs)
    assert snap_clear.waiting_alert_active is False
    assert any(
        isinstance(a, DismissNotification) and a.notification_id == NOTIF_WAITING_PREFIX
        for a in snap_clear.actions
    )


def test_simulation_mode_blocks_all_real_writes() -> None:
    params = RuntimeParams(schedule=default_two_slot_schedule())
    engine = HeatingEngine(make_gateway(), make_rooms(), params)
    assert engine.ha_control is False
    assert engine.simulation_mode is True

    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(now, room_temp=17.0) for rid in engine.rooms}

    # Enabling HA control while simulation is ON must produce ZERO real write actions
    snap = engine.set_ha_control(True, now, make_gateway_obs(bypass_on=True), obs)
    assert snap.actions == []
    assert any(isinstance(a, SetBypass) and a.enabled is False for a in snap.simulated_actions)
    assert any(isinstance(a, SetChMode) and a.hvac_mode == "off" for a in snap.simulated_actions)
    assert any(isinstance(a, SetTrvState) for a in snap.simulated_actions)

    # Disabling HA control while simulation is ON must also produce ZERO real writes
    snap_off = engine.set_ha_control(False, now + timedelta(minutes=1), make_gateway_obs(), obs)
    assert snap_off.actions == []
    assert any(isinstance(a, SetBypass) and a.enabled is True for a in snap_off.simulated_actions)


def test_ha_control_bypass_transitions_live_mode() -> None:
    params = RuntimeParams(schedule=default_two_slot_schedule())
    engine = HeatingEngine(make_gateway(auto_manage_bypass=True), make_rooms(), params)
    engine.set_simulation_mode(False)

    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(now, room_temp=17.0) for rid in engine.rooms}

    # OFF -> ON sends CH=off then bypass=False
    snap_on = engine.set_ha_control(True, now, make_gateway_obs(bypass_on=True), obs)
    assert snap_on.actions[0] == SetChMode("climate.gateway_ch", "off")
    assert snap_on.actions[1] == SetBypass("switch.gateway_bypass", False)

    # ON -> OFF sends CH=off then bypass=True
    snap_off = engine.set_ha_control(
        False,
        now + timedelta(minutes=5),
        make_gateway_obs(ch_hvac_mode="auto", bypass_on=False),
        obs,
    )
    assert snap_off.actions[0] == SetChMode("climate.gateway_ch", "off")
    assert snap_off.actions[1] == SetBypass("switch.gateway_bypass", True)

    # Subsequent evaluations with HA control OFF emit zero device writes
    snap_idle = engine.evaluate(now + timedelta(minutes=10), make_gateway_obs(), obs)
    assert not any(isinstance(a, (SetTrvState, SetChMode, SetBypass)) for a in snap_idle.actions)


def test_auto_manage_bypass_false_never_touches_bypass() -> None:
    params = RuntimeParams(schedule=default_two_slot_schedule())
    engine = HeatingEngine(make_gateway(auto_manage_bypass=False), make_rooms(), params)
    engine.set_simulation_mode(False)

    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(now, room_temp=17.0) for rid in engine.rooms}

    snap_on = engine.set_ha_control(True, now, make_gateway_obs(bypass_on=True), obs)
    assert not any(isinstance(a, SetBypass) for a in snap_on.actions)

    snap_off = engine.set_ha_control(False, now + timedelta(minutes=5), make_gateway_obs(), obs)
    assert not any(isinstance(a, SetBypass) for a in snap_off.actions)


def test_startup_grace_suppresses_transient_boot_notifications_and_alerts_if_persists(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    live_engine.mark_started(t0)

    # room_a sensor unavailable at boot, room_b recovers during grace
    obs_boot = {
        rid: make_room_obs(t0, room_temp=19.0, sensor_available=rid not in ("room_a", "room_b"))
        for rid in live_engine.rooms
    }
    snap_boot = live_engine.evaluate(t0, make_gateway_obs(), obs_boot)
    assert snap_boot.rooms["room_a"].sensor_fallback is True
    assert snap_boot.rooms["room_b"].sensor_fallback is True
    assert not any(isinstance(a, (ShowNotification, EmitEvent)) for a in snap_boot.actions)
    assert live_engine.next_deadline(t0) == t0 + timedelta(seconds=60)

    # room_b recovers at +40s -> still in grace, zero alerts emitted
    obs_mid = {
        **obs_boot,
        "room_b": make_room_obs(t0 + timedelta(seconds=40), room_temp=19.0, sensor_available=True),
    }
    snap_mid = live_engine.evaluate(t0 + timedelta(seconds=40), make_gateway_obs(), obs_mid)
    assert not any(isinstance(a, (ShowNotification, EmitEvent)) for a in snap_mid.actions)

    # At +60s grace ends: room_a still offline -> alerts now, room_b never alerted
    snap_after = live_engine.evaluate(t0 + timedelta(seconds=60), make_gateway_obs(), obs_mid)
    notifs = [a for a in snap_after.actions if isinstance(a, ShowNotification)]
    assert len(notifs) == 1
    assert "Room A" in notifs[0].message


def test_startup_grace_defers_fallback_demand_latch_and_trv_write(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    live_engine.mark_started(t0)
    # Persisted last_sent_trv before restart was 18.0 (bias -0.8 for 18.9 room / 18.1 TRV)
    live_engine.last_sent_trv["room_b"] = 18.0
    live_engine.last_sent_trv_mode["room_b"] = "heat"
    live_engine.last_sent_trv["room_a"] = 18.0
    live_engine.last_sent_trv_mode["room_a"] = "heat"

    # At boot, both room_a and room_b external sensors are temporarily unavailable while
    # TRVs read 18.1 (< 19.0 - 0.3). Neither room must latch heat_demand or write bias=0 yet.
    obs_boot = {
        rid: make_room_obs(
            t0,
            room_temp=19.2,
            trv_temp=18.1 if rid in ("room_a", "room_b") else 19.2,
            trv_target=18.0 if rid in ("room_a", "room_b") else 19.0,
            sensor_available=rid not in ("room_a", "room_b"),
        )
        for rid in live_engine.rooms
    }
    snap_boot = live_engine.evaluate(t0, make_gateway_obs(), obs_boot)
    assert snap_boot.rooms["room_b"].sensor_fallback is True
    assert snap_boot.rooms["room_b"].heat_demand is False
    assert snap_boot.rooms["room_a"].heat_demand is False
    assert not any(
        isinstance(a, SetTrvState) and a.room_id in ("room_a", "room_b") for a in snap_boot.actions
    )

    # At +40s, room_b sensor arrives at 18.9 (inside 0.3 hysteresis band): stays Idle, no TRV write.
    obs_rec = {
        **obs_boot,
        "room_b": make_room_obs(
            t0 + timedelta(seconds=40),
            room_temp=18.9,
            trv_temp=18.1,
            trv_target=18.0,
            sensor_available=True,
        ),
    }
    snap_rec = live_engine.evaluate(t0 + timedelta(seconds=40), make_gateway_obs(), obs_rec)
    assert snap_rec.rooms["room_b"].sensor_fallback is False
    assert snap_rec.rooms["room_b"].heat_demand is False
    assert snap_rec.rooms["room_b"].compensated_setpoint == 18.0
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_b" for a in snap_rec.actions)

    # At +60s, grace ends: room_a is STILL offline -> now genuinely enters fallback, latches
    # demand from TRV 18.1, and syncs TRV to 19.0 (bias=0).
    snap_after = live_engine.evaluate(t0 + timedelta(seconds=60), make_gateway_obs(), obs_rec)
    assert snap_after.rooms["room_a"].sensor_fallback is True
    assert snap_after.rooms["room_a"].heat_demand is True
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 19.0
        for a in snap_after.actions
    )


def test_ha_control_off_suppresses_and_dismisses_notifications() -> None:
    params = RuntimeParams(schedule=default_two_slot_schedule())
    engine = HeatingEngine(make_gateway(), make_rooms(), params)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    engine.mark_started(t0 - timedelta(minutes=5))

    obs_offline = {
        rid: make_room_obs(t0, room_temp=19.0, sensor_available=(rid != "room_a"))
        for rid in engine.rooms
    }
    # HA control is OFF -> suppress sensor fallback & gateway fault notifications
    snap_off = engine.evaluate(t0, make_gateway_obs(fault_active=True), obs_offline)
    assert snap_off.fault_active is True
    assert snap_off.rooms["room_a"].sensor_fallback is True
    assert not any(isinstance(a, (ShowNotification, EmitEvent)) for a in snap_off.actions)

    # Enable HA control (past grace) -> notifications appear
    snap_on = engine.set_ha_control(True, t0, make_gateway_obs(fault_active=False), obs_offline)
    assert any(isinstance(a, ShowNotification) for a in snap_on.actions)

    # Disable HA control -> active diagnostic notifications are dismissed
    snap_disabled = engine.set_ha_control(
        False, t0 + timedelta(seconds=10), make_gateway_obs(fault_active=False), obs_offline
    )
    assert any(isinstance(a, DismissNotification) for a in snap_disabled.actions)
