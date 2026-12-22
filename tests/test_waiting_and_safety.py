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
