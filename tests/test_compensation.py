"""Unit tests for TRV temperature compensation, deadband, and sensor fallback."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.const import EVENT_SENSOR_FALLBACK
from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    DismissNotification,
    EmitEvent,
    RoomConfig,
    SetTrvState,
    ShowNotification,
    TuningConfig,
)
from tests.conftest import make_gateway_obs, make_room_obs

ROME = ZoneInfo("Europe/Rome")


def test_compensation_clamping_rounding_and_deadband(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {
        "room_a": make_room_obs(now, room_temp=19.0, trv_temp=27.5),  # raw +8.5 -> clamped +6.0
        "room_b": make_room_obs(now, room_temp=19.0, trv_temp=15.0),  # raw -4.0 -> clamped -2.0
        "room_c": make_room_obs(now, room_temp=19.0, trv_temp=20.3),  # raw +1.3 -> C=20.5
        "room_d": make_room_obs(now, room_temp=19.0, trv_temp=19.0),
    }

    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert snap.rooms["room_a"].compensation_bias == 6.0
    assert snap.rooms["room_a"].compensated_setpoint == 25.0
    assert snap.rooms["room_b"].compensation_bias == -2.0
    assert snap.rooms["room_b"].compensated_setpoint == 17.0
    assert snap.rooms["room_c"].compensated_setpoint == 20.5

    # Small drift keeps C_i identical while TRV reflects 20.5 -> deadband suppresses write
    snap2 = live_engine.evaluate(
        now + timedelta(minutes=15),
        make_gateway_obs(),
        {
            **room_obs,
            "room_c": make_room_obs(
                now + timedelta(minutes=15),
                room_temp=19.0,
                trv_temp=20.4,
                trv_target=20.5,
            ),
        },
        force_compensation=True,
    )
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_c" for a in snap2.actions)


def test_live_reconciliation_retries_lost_trv_command_with_guards(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {
        rid: make_room_obs(t0, room_temp=19.0, trv_temp=20.3 if rid == "room_c" else 19.0)
        for rid in live_engine.rooms
    }

    # Initial compensation writes 20.5 to room_c
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), room_obs, force_compensation=True)
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_c" and a.temperature == 20.5
        for a in snap0.actions
    )

    # Inside write_echo_grace_s (3s): TRV still reports 19.0 -> do NOT spam a duplicate write
    t_echo = t0 + timedelta(seconds=3)
    obs_lost = {
        **room_obs,
        "room_c": make_room_obs(t_echo, room_temp=19.0, trv_temp=20.3, trv_target=19.0),
    }
    snap_echo = live_engine.evaluate(t_echo, make_gateway_obs(), obs_lost, force_compensation=True)
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_c" for a in snap_echo.actions)

    # At +15 min with pending knob debounce (skip_reconcile_rooms): do NOT overwrite user knob
    t_tick = t0 + timedelta(minutes=15)
    obs_knob = {
        **room_obs,
        "room_c": make_room_obs(t_tick, room_temp=19.0, trv_temp=20.3, trv_target=22.0),
    }
    snap_skip = live_engine.evaluate(
        t_tick,
        make_gateway_obs(),
        obs_knob,
        force_compensation=True,
        skip_reconcile_rooms={"room_c"},
    )
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_c" for a in snap_skip.actions)

    # At +15 min without pending knob debounce and TRV still stuck at 19.0 -> auto-retry 20.5
    obs_stuck = {
        **room_obs,
        "room_c": make_room_obs(t_tick, room_temp=19.0, trv_temp=20.3, trv_target=19.0),
    }
    snap_retry = live_engine.evaluate(
        t_tick, make_gateway_obs(), obs_stuck, force_compensation=True
    )
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_c" and a.temperature == 20.5
        for a in snap_retry.actions
    )


def test_simulation_mode_does_not_reconcile_against_physical_trv_target(
    live_engine: HeatingEngine,
) -> None:
    live_engine.simulation_mode = True
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {
        rid: make_room_obs(
            t0, room_temp=19.0, trv_temp=20.3 if rid == "room_c" else 19.0, trv_target=19.0
        )
        for rid in live_engine.rooms
    }

    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs, force_compensation=True)
    assert snap0.actions == []
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_c" and a.temperature == 20.5
        for a in snap0.simulated_actions
    )

    # 15 min later, physical TRV is still 19.0 in dry-run -> deadband must suppress repeat write
    t1 = t0 + timedelta(minutes=15)
    obs1 = {
        rid: make_room_obs(
            t1, room_temp=19.0, trv_temp=20.3 if rid == "room_c" else 19.0, trv_target=19.0
        )
        for rid in live_engine.rooms
    }
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), obs1, force_compensation=True)
    assert snap1.actions == []
    assert not any(
        isinstance(a, SetTrvState) and a.room_id == "room_c" for a in snap1.simulated_actions
    )


def test_sensor_unavailable_and_stale_fallback_and_recovery(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {
        "room_a": make_room_obs(now, room_temp=19.0, trv_temp=22.0, sensor_available=False),
        "room_b": make_room_obs(
            now,
            room_temp=19.0,
            trv_temp=21.0,
            sensor_last_reported=now - timedelta(hours=5, minutes=15),
        ),
        # 2 hours old is still fresh under the 4-hour default timeout for battery sensors
        "room_c": make_room_obs(
            now,
            room_temp=19.0,
            trv_temp=19.0,
            sensor_last_reported=now - timedelta(hours=2),
        ),
        "room_d": make_room_obs(now, room_temp=19.0, trv_temp=19.0),
    }

    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert snap.rooms["room_a"].sensor_fallback is True
    assert snap.rooms["room_a"].compensation_bias == 0.0
    assert snap.rooms["room_a"].compensated_setpoint == 19.0
    assert snap.rooms["room_b"].sensor_fallback is True
    assert snap.rooms["room_c"].sensor_fallback is False

    notifs = {a.notification_id: a for a in snap.actions if isinstance(a, ShowNotification)}
    assert "is unavailable." in notifs["tado_otthing_sensor_fallback_room_a"].message
    assert (
        "has not reported for 5 h 15 min (stale)."
        in notifs["tado_otthing_sensor_fallback_room_b"].message
    )
    assert any(
        isinstance(a, EmitEvent)
        and a.event_type == EVENT_SENSOR_FALLBACK
        and a.data["room_id"] == "room_a"
        and a.data["active"] is True
        and a.data["reason"] == "unavailable"
        for a in snap.actions
    )
    assert any(
        isinstance(a, EmitEvent)
        and a.event_type == EVENT_SENSOR_FALLBACK
        and a.data["room_id"] == "room_b"
        and a.data["active"] is True
        and a.data["reason"] == "stale"
        for a in snap.actions
    )

    # Recovery dismisses notification and resumes compensation
    recovered_obs = {
        **room_obs,
        "room_a": make_room_obs(now + timedelta(minutes=1), room_temp=18.0, trv_temp=21.0),
        "room_b": make_room_obs(now + timedelta(minutes=1), room_temp=19.0, trv_temp=19.0),
    }
    snap_rec = live_engine.evaluate(
        now + timedelta(minutes=1), make_gateway_obs(), recovered_obs, force_compensation=True
    )
    assert snap_rec.rooms["room_a"].sensor_fallback is False
    assert snap_rec.rooms["room_a"].compensation_bias == 3.0
    assert snap_rec.rooms["room_b"].sensor_fallback is False
    assert any(isinstance(a, DismissNotification) for a in snap_rec.actions)


def test_sensor_stale_check_disabled_when_timeout_zero(live_engine: HeatingEngine) -> None:
    live_engine.tuning = TuningConfig(sensor_stale_timeout_s=0)
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {
        "room_a": make_room_obs(
            now,
            room_temp=18.5,
            trv_temp=20.5,
            sensor_last_reported=now - timedelta(hours=48),
        ),
        "room_b": make_room_obs(now, room_temp=19.0, trv_temp=21.0, sensor_available=False),
        "room_c": make_room_obs(now, room_temp=19.0, trv_temp=19.0),
        "room_d": make_room_obs(now, room_temp=19.0, trv_temp=19.0),
    }

    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    # Stale timeout disabled -> 48h old available reading still used
    assert snap.rooms["room_a"].sensor_fallback is False
    assert snap.rooms["room_a"].compensation_bias == 2.0
    # Real unavailability still triggers fallback
    assert snap.rooms["room_b"].sensor_fallback is True
    assert snap.rooms["room_b"].compensation_bias == 0.0


def test_room_without_external_sensor_does_not_trigger_fallback(
    live_engine: HeatingEngine,
) -> None:
    live_engine.rooms["room_a"] = RoomConfig(
        room_id="room_a",
        name="Room A",
        trv_entity_id="climate.room_a_trv",
        sensor_entity_id=None,
        nominal_watts=2200.0,
    )
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(now, room_temp=19.0, trv_temp=19.0) for rid in live_engine.rooms}
    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs)
    assert snap.rooms["room_a"].sensor_fallback is False
    assert snap.rooms["room_a"].compensation_bias == 0.0
    assert not any(
        isinstance(a, EmitEvent) and a.event_type == EVENT_SENSOR_FALLBACK for a in snap.actions
    )


def test_demand_aligned_trv_rounding_and_immediate_sync(live_engine: HeatingEngine) -> None:
    live_engine.tuning = TuningConfig(demand_on_delta=0.1, demand_off_delta=0.0)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)

    # Idle: room_temp=18.95, target=19.0, trv_temp=18.0 -> raw=18.05 -> round_half=18.0
    obs_idle = {
        rid: make_room_obs(t0, room_temp=19.5, trv_temp=19.5, trv_target=19.5)
        for rid in live_engine.rooms
    }
    obs_idle["room_a"] = make_room_obs(t0, room_temp=18.95, trv_temp=18.0, trv_target=18.0)
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs_idle, force_compensation=True)
    assert snap0.rooms["room_a"].heat_demand is False
    assert snap0.rooms["room_a"].compensated_setpoint == 18.0

    # 1 min later (well before 15 min compensation interval): room drops to 18.88 -> demand ON.
    # raw = 19.0 + (18.0 - 18.88) = 18.12 -> ceil_half = 18.5 (> 18.0), written immediately.
    t1 = t0 + timedelta(minutes=1)
    obs_heat = {
        **obs_idle,
        "room_a": make_room_obs(t1, room_temp=18.88, trv_temp=18.0, trv_target=18.0),
    }
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), obs_heat)
    assert snap1.rooms["room_a"].heat_demand is True
    assert snap1.rooms["room_a"].compensated_setpoint == 18.5
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 18.5
        for a in snap1.actions
    )

    # 2 min later: room reaches 19.00 while trv_temp=18.1 -> demand OFF.
    # raw = 19.0 + (18.1 - 19.0) = 18.1 -> round_half = 18.0, written immediately to close valve.
    t2 = t1 + timedelta(minutes=2)
    obs_done = {
        **obs_idle,
        "room_a": make_room_obs(t2, room_temp=19.0, trv_temp=18.1, trv_target=18.5),
    }
    snap2 = live_engine.evaluate(t2, make_gateway_obs(), obs_done)
    assert snap2.rooms["room_a"].heat_demand is False
    assert snap2.rooms["room_a"].compensated_setpoint == 18.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 18.0
        for a in snap2.actions
    )


def test_trv_heating_boost_opens_valve_on_demand_and_clears_when_idle(
    live_engine: HeatingEngine,
) -> None:
    live_engine.tuning = TuningConfig(
        demand_on_delta=0.1,
        demand_off_delta=0.0,
        trv_heating_boost=1.0,
    )
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)

    # Idle: no boost applied -> raw = 19.0 + (18.2 - 18.95) = 18.25 -> round_half = 18.0
    obs_idle = {
        rid: make_room_obs(t0, room_temp=19.5, trv_temp=19.5, trv_target=19.5)
        for rid in live_engine.rooms
    }
    obs_idle["room_a"] = make_room_obs(t0, room_temp=18.95, trv_temp=18.2, trv_target=18.0)
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs_idle, force_compensation=True)
    assert snap0.rooms["room_a"].heat_demand is False
    assert snap0.rooms["room_a"].compensated_setpoint == 18.0

    # Demand ON at 18.90: raw = 19.0 + (18.2 - 18.9) + 1.0 = 19.3 -> ceil_half = 19.5
    t1 = t0 + timedelta(minutes=1)
    obs_heat = {
        **obs_idle,
        "room_a": make_room_obs(t1, room_temp=18.90, trv_temp=18.2, trv_target=18.0),
    }
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), obs_heat)
    assert snap1.rooms["room_a"].heat_demand is True
    assert snap1.rooms["room_a"].compensated_setpoint == 19.5
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 19.5
        for a in snap1.actions
    )

    # Demand OFF at 19.00: boost removed immediately -> raw = 19.0 + (18.2 - 19.0) = 18.2 -> 18.0
    t2 = t1 + timedelta(minutes=5)
    obs_done = {
        **obs_idle,
        "room_a": make_room_obs(t2, room_temp=19.00, trv_temp=18.2, trv_target=19.5),
    }
    snap2 = live_engine.evaluate(t2, make_gateway_obs(), obs_done)
    assert snap2.rooms["room_a"].heat_demand is False
    assert snap2.rooms["room_a"].compensated_setpoint == 18.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 18.0
        for a in snap2.actions
    )


def test_trv_idle_setback_closes_valve_below_trv_temp_and_clears_on_demand(
    live_engine: HeatingEngine,
) -> None:
    live_engine.tuning = TuningConfig(
        demand_on_delta=0.1,
        demand_off_delta=0.0,
        trv_heating_boost=2.0,
        trv_idle_setback=2.0,
    )
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)

    # Idle inside hysteresis band with warm TRV (room=18.92, target=19.0, trv=19.6 -> bias=+0.68):
    # raw = 19.0 + 0.68 - 2.0 = 17.68 -> floor_half = 17.5 (2.1°C below trv_temp 19.6)
    obs_idle = {
        rid: make_room_obs(t0, room_temp=19.5, trv_temp=19.5, trv_target=19.5)
        for rid in live_engine.rooms
    }
    obs_idle["room_a"] = make_room_obs(t0, room_temp=18.92, trv_temp=19.6, trv_target=19.0)
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs_idle, force_compensation=True)
    assert snap0.rooms["room_a"].heat_demand is False
    assert snap0.rooms["room_a"].compensated_setpoint == 17.5
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 17.5
        for a in snap0.actions
    )

    # Demand ON at 18.88 (trv=18.0 -> bias=-0.88):
    # raw = 19.0 - 0.88 + 2.0 = 20.12 -> ceil_half = 20.5, written immediately
    t1 = t0 + timedelta(minutes=2)
    obs_heat = {
        **obs_idle,
        "room_a": make_room_obs(t1, room_temp=18.88, trv_temp=18.0, trv_target=17.5),
    }
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), obs_heat)
    assert snap1.rooms["room_a"].heat_demand is True
    assert snap1.rooms["room_a"].compensated_setpoint == 20.5
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 20.5
        for a in snap1.actions
    )

    # Demand OFF at 19.00 (trv=19.4 -> bias=+0.4):
    # raw = 19.0 + 0.4 - 2.0 = 17.4 -> floor_half = 17.0, written immediately
    t2 = t1 + timedelta(minutes=5)
    obs_done = {
        **obs_idle,
        "room_a": make_room_obs(t2, room_temp=19.00, trv_temp=19.4, trv_target=20.5),
    }
    snap2 = live_engine.evaluate(t2, make_gateway_obs(), obs_done)
    assert snap2.rooms["room_a"].heat_demand is False
    assert snap2.rooms["room_a"].compensated_setpoint == 17.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 17.0
        for a in snap2.actions
    )


def test_reactive_bias_drift_updates_trv_early_during_cold_warmup(
    live_engine: HeatingEngine,
) -> None:
    live_engine.tuning = TuningConfig(
        trv_heating_boost=2.0,
        reactive_bias_delta=1.0,
        reactive_bias_cooldown_s=180,
    )
    t0 = datetime(2026, 12, 22, 6, 0, tzinfo=ROME)

    # Cold start: room=17.6, trv=17.1 (bias=-0.5), target=19.0, boost=2.0 -> C=20.5
    obs = {rid: make_room_obs(t0, room_temp=19.5, trv_temp=19.5) for rid in live_engine.rooms}
    obs["room_a"] = make_room_obs(t0, room_temp=17.6, trv_temp=17.1, trv_target=19.0)
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs, force_compensation=True)
    assert snap0.rooms["room_a"].heat_demand is True
    assert snap0.rooms["room_a"].compensated_setpoint == 20.5

    # +2 min (inside 3-min cooldown): bias jumps +1.5 (C=22.0) -> cooldown suppresses write
    t1 = t0 + timedelta(minutes=2)
    obs_hot = {
        **obs,
        "room_a": make_room_obs(t1, room_temp=17.6, trv_temp=18.6, trv_target=20.5),
    }
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), obs_hot)
    assert snap1.rooms["room_a"].compensated_setpoint == 22.0
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_a" for a in snap1.actions)

    # +4 min (past 3-min cooldown, well before 15-min periodic tick): small +0.5 drift -> no write
    t2 = t0 + timedelta(minutes=4)
    obs_small = {
        **obs,
        "room_a": make_room_obs(t2, room_temp=17.6, trv_temp=17.6, trv_target=20.5),
    }
    snap2 = live_engine.evaluate(t2, make_gateway_obs(), obs_small)
    assert snap2.rooms["room_a"].compensated_setpoint == 21.0
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_a" for a in snap2.actions)

    # +5 min: radiator heats up -> bias=+0.9 (C=22.0, +1.5 above 20.5) -> reactive write emitted!
    t3 = t0 + timedelta(minutes=5)
    obs_warm = {
        **obs,
        "room_a": make_room_obs(t3, room_temp=17.6, trv_temp=18.5, trv_target=20.5),
    }
    snap3 = live_engine.evaluate(t3, make_gateway_obs(), obs_warm)
    assert snap3.rooms["room_a"].compensated_setpoint == 22.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 22.0
        for a in snap3.actions
    )


def test_explicit_reconcile_rooms_rewrites_reverted_trv_immediately(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 6, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=18.0, trv_temp=19.0) for rid in live_engine.rooms}

    # Initial wake-up writes 20.0 to room_a
    snap0 = live_engine.evaluate(t0, make_gateway_obs(), obs, force_compensation=True)
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 20.0
        for a in snap0.actions
    )

    # Refresh grace after async write finishes at +2s
    live_engine.refresh_trv_write_grace("room_a", t0 + timedelta(seconds=2))

    # At +20s (well before next 15-min tick), TRV snapped back to 18.0 -> reconcile_rooms fixes it
    t1 = t0 + timedelta(seconds=20)
    obs_reverted = {
        **obs,
        "room_a": make_room_obs(t1, room_temp=18.0, trv_temp=19.0, trv_target=18.0),
    }
    snap_reconcile = live_engine.evaluate(
        t1,
        make_gateway_obs(),
        obs_reverted,
        reconcile_rooms={"room_a"},
    )
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.temperature == 20.0
        for a in snap_reconcile.actions
    )
