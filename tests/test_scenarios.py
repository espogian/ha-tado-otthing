"""Deterministic 24-hour multi-room end-to-end simulation test."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    ChStatus,
    ScheduleMode,
    SetChMode,
    SetTrvState,
)
from tests.conftest import make_gateway_obs, make_room_obs

ROME = ZoneInfo("Europe/Rome")


def test_24_hour_synthetic_scenario(live_engine: HeatingEngine) -> None:
    # 05:50 - Night OFF slot: everything idle
    t0 = datetime(2026, 12, 22, 5, 50, tzinfo=ROME)
    obs_night = {
        rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5, trv_mode="off")
        for rid in live_engine.rooms
    }
    snap = live_engine.evaluate(t0, make_gateway_obs(ch_hvac_mode="off"), obs_night)
    assert snap.general_mode == ScheduleMode.OFF
    assert snap.ch_status == ChStatus.OFF

    # 06:00 - Comfort slot begins: rooms cold -> demand exceeds W_on, waits 120s
    t1 = datetime(2026, 12, 22, 6, 0, tzinfo=ROME)
    obs_morning = {
        rid: make_room_obs(t1, room_temp=17.5, trv_temp=17.5, trv_mode="heat")
        for rid in live_engine.rooms
    }
    snap = live_engine.evaluate(t1, make_gateway_obs(ch_hvac_mode="off"), obs_morning)
    assert snap.general_mode == ScheduleMode.HEAT
    assert snap.requested_watts == 4800.0
    assert snap.ch_enabled is False

    # 06:02 - CH starts
    t2 = t1 + timedelta(seconds=120)
    snap = live_engine.evaluate(t2, make_gateway_obs(ch_hvac_mode="off"), obs_morning)
    assert snap.ch_enabled is True
    assert SetChMode("climate.gateway_ch", "auto") in snap.actions

    # 06:30 - Radiators warm up: TRV local reading rises +3.0 above external sensor
    t3 = datetime(2026, 12, 22, 6, 30, tzinfo=ROME)
    obs_warm = {
        rid: make_room_obs(t3, room_temp=18.2, trv_temp=21.2, trv_mode="heat")
        for rid in live_engine.rooms
    }
    snap = live_engine.evaluate(t3, make_gateway_obs(ch_hvac_mode="auto"), obs_warm)
    assert snap.rooms["room_a"].compensation_bias == 3.0
    assert snap.rooms["room_a"].compensated_setpoint == 22.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 22.0
        for a in snap.actions
    )

    # 08:00 - User twists room_b knob +1.0°C (22.0 -> 23.0) -> logical target 20.0, no bounce
    t4 = datetime(2026, 12, 22, 8, 0, tzinfo=ROME)
    obs_twist = {
        **obs_warm,
        "room_b": make_room_obs(
            t4, room_temp=18.2, trv_temp=21.2, trv_target=23.0, trv_mode="heat"
        ),
    }
    assert live_engine.handle_trv_knob_change("room_b", obs_twist["room_b"], t4) is True
    assert live_engine.room_overrides["room_b"].target_temp == 20.0
    snap = live_engine.evaluate(t4, make_gateway_obs(ch_hvac_mode="auto"), obs_twist)
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_b" for a in snap.actions)

    # 12:00 - All rooms warm except small room_d (300W): CH stops after 120s
    t5 = datetime(2026, 12, 22, 12, 0, tzinfo=ROME)
    obs_midday = {
        rid: make_room_obs(t5, room_temp=19.2, trv_temp=19.5) for rid in live_engine.rooms
    }
    obs_midday["room_b"] = make_room_obs(t5, room_temp=20.2, trv_temp=20.5)
    obs_midday["room_d"] = make_room_obs(t5, room_temp=18.0, trv_temp=18.5)
    live_engine.evaluate(t5, make_gateway_obs(ch_hvac_mode="auto"), obs_midday)
    snap_stopped = live_engine.evaluate(
        t5 + timedelta(seconds=120), make_gateway_obs(ch_hvac_mode="auto"), obs_midday
    )
    assert snap_stopped.ch_enabled is False
    assert snap_stopped.requested_watts == 300.0

    # 12:45 - room_d alert triggers after 45 min waiting
    t6 = t5 + timedelta(seconds=120) + timedelta(minutes=45)
    snap_wait = live_engine.evaluate(t6, make_gateway_obs(ch_hvac_mode="off"), obs_midday)
    assert snap_wait.waiting_alert_active is True
    assert snap_wait.ch_enabled is False

    # 19:30 - Night OFF slot expires overrides and shuts down TRVs cleanly
    t7 = datetime(2026, 12, 22, 19, 30, tzinfo=ROME)
    snap_off = live_engine.evaluate(t7, make_gateway_obs(ch_hvac_mode="off"), obs_midday)
    assert snap_off.general_mode == ScheduleMode.OFF
    assert "room_b" not in live_engine.room_overrides
    assert snap_off.waiting_alert_active is False
    assert snap_off.ch_enabled is False
