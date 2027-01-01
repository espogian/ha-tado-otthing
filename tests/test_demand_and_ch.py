"""Unit tests for room demand hysteresis, watt aggregation, and CH consent."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import ChStatus, ScheduleMode, SetChMode, TuningConfig
from tests.conftest import make_gateway_obs, make_room_obs

ROME = ZoneInfo("Europe/Rome")


def test_room_demand_hysteresis(live_engine: HeatingEngine) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)

    # delta = 0.2 -> below 0.3 ON threshold -> OFF
    obs = {rid: make_room_obs(t0, room_temp=18.8) for rid in live_engine.rooms}
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is False

    # delta = 0.3 -> ON
    obs["room_a"] = make_room_obs(t0, room_temp=18.7)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is True

    # delta = 0.1 -> inside hysteresis band -> stays ON
    obs["room_a"] = make_room_obs(t0, room_temp=18.9)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is True

    # delta = 0.0 -> OFF
    obs["room_a"] = make_room_obs(t0, room_temp=19.0)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is False


def test_room_demand_custom_tight_hysteresis_and_float_precision(
    live_engine: HeatingEngine,
) -> None:
    live_engine.tuning = TuningConfig(demand_on_delta=0.1, demand_off_delta=0.0)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    # 19.2 - 19.1 in IEEE-754 is 0.09999999999999787 < 0.1 without rounding
    live_engine.set_room_override("room_a", ScheduleMode.HEAT, 19.2, t0)

    obs = {rid: make_room_obs(t0, room_temp=19.15) for rid in live_engine.rooms}
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is False

    # Exactly 0.1 below target -> ON despite IEEE-754 subtraction
    obs["room_a"] = make_room_obs(t0, room_temp=19.1)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is True

    # Inside hysteresis band (0.05 below target) -> stays ON
    obs["room_a"] = make_room_obs(t0, room_temp=19.15)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is True

    # Reaches target -> OFF
    obs["room_a"] = make_room_obs(t0, room_temp=19.2)
    assert live_engine.evaluate(t0, make_gateway_obs(), obs).rooms["room_a"].heat_demand is False


def test_ch_start_delay_hysteresis_and_stop_delay(live_engine: HeatingEngine) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    # room_a = 2200 W (> W_on 1800 W)
    obs = {rid: make_room_obs(t0, room_temp=19.5) for rid in live_engine.rooms}
    obs["room_a"] = make_room_obs(t0, room_temp=18.0)

    snap0 = live_engine.evaluate(t0, make_gateway_obs(ch_hvac_mode="off"), obs)
    assert snap0.requested_watts == 2200.0
    assert snap0.ch_enabled is False
    assert snap0.ch_status == ChStatus.STARTING

    # At +119s -> still starting countdown
    snap119 = live_engine.evaluate(
        t0 + timedelta(seconds=119), make_gateway_obs(ch_hvac_mode="off"), obs
    )
    assert snap119.ch_enabled is False
    assert snap119.ch_status == ChStatus.STARTING

    # At +120s -> CH enabled ("auto")
    snap120 = live_engine.evaluate(
        t0 + timedelta(seconds=120), make_gateway_obs(ch_hvac_mode="off"), obs
    )
    assert snap120.ch_enabled is True
    assert snap120.ch_status == ChStatus.HEATING
    assert SetChMode("climate.gateway_ch", "auto") in snap120.actions

    # Load drops to room_b only (1400 W: between W_off=1300 and W_on=1800) -> stays ON
    t_mid = t0 + timedelta(seconds=300)
    obs_mid = {rid: make_room_obs(t_mid, room_temp=19.5) for rid in live_engine.rooms}
    obs_mid["room_b"] = make_room_obs(t_mid, room_temp=18.0)
    snap_mid = live_engine.evaluate(t_mid, make_gateway_obs(ch_hvac_mode="auto"), obs_mid)
    assert snap_mid.requested_watts == 1400.0
    assert snap_mid.ch_enabled is True

    # Load drops to room_c (900 W <= W_off=1300) -> enters STOPPING for 120s then stops
    t_low = t0 + timedelta(seconds=400)
    obs_low = {rid: make_room_obs(t_low, room_temp=19.5) for rid in live_engine.rooms}
    obs_low["room_c"] = make_room_obs(t_low, room_temp=18.0)
    snap_low = live_engine.evaluate(t_low, make_gateway_obs(ch_hvac_mode="auto"), obs_low)
    assert snap_low.ch_enabled is True
    assert snap_low.ch_status == ChStatus.STOPPING

    snap_low_119 = live_engine.evaluate(
        t_low + timedelta(seconds=119), make_gateway_obs(ch_hvac_mode="auto"), obs_low
    )
    assert snap_low_119.ch_enabled is True
    assert snap_low_119.ch_status == ChStatus.STOPPING

    snap_stop = live_engine.evaluate(
        t_low + timedelta(seconds=120), make_gateway_obs(ch_hvac_mode="auto"), obs_low
    )
    assert snap_stop.ch_enabled is False
    assert snap_stop.ch_status == ChStatus.WAITING
    assert SetChMode("climate.gateway_ch", "off") in snap_stop.actions


def test_immediate_ch_revoke_on_zero_watts_fault_or_all_offline(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=18.0) for rid in live_engine.rooms}
    live_engine.evaluate(t0, make_gateway_obs(ch_hvac_mode="off"), obs)
    snap_on = live_engine.evaluate(
        t0 + timedelta(seconds=120), make_gateway_obs(ch_hvac_mode="off"), obs
    )
    assert snap_on.ch_enabled is True

    # Immediate revoke on gateway fault
    snap_fault = live_engine.evaluate(
        t0 + timedelta(seconds=130),
        make_gateway_obs(ch_hvac_mode="auto", fault_active=True),
        obs,
    )
    assert snap_fault.ch_enabled is False
    assert snap_fault.ch_status == ChStatus.FAULT
    assert SetChMode("climate.gateway_ch", "off") in snap_fault.actions

    # Immediate revoke when all TRVs are unavailable
    live_engine.ch_enabled = True
    offline_obs = {rid: make_room_obs(t0, trv_available=False) for rid in live_engine.rooms}
    snap_offline = live_engine.evaluate(
        t0 + timedelta(seconds=140),
        make_gateway_obs(ch_hvac_mode="auto"),
        offline_obs,
    )
    assert snap_offline.ch_enabled is False
    assert snap_offline.ch_status == ChStatus.FAULT

    # Immediate revoke on 0 W
    live_engine.ch_enabled = True
    warm_obs = {rid: make_room_obs(t0, room_temp=20.0) for rid in live_engine.rooms}
    snap_zero = live_engine.evaluate(
        t0 + timedelta(seconds=150),
        make_gateway_obs(ch_hvac_mode="auto"),
        warm_obs,
    )
    assert snap_zero.ch_enabled is False
    assert snap_zero.ch_status == ChStatus.IDLE


def test_central_climate_off_does_not_touch_bypass(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(now, room_temp=17.0) for rid in live_engine.rooms}
    live_engine.ch_enabled = True

    snap = live_engine.set_heating_enabled(
        False, now, make_gateway_obs(ch_hvac_mode="auto", bypass_on=False), obs
    )
    assert snap.ch_enabled is False
    assert snap.ch_status == ChStatus.OFF
    assert SetChMode("climate.gateway_ch", "off") in snap.actions
    assert not any(type(a).__name__ == "SetBypass" for a in snap.actions)
