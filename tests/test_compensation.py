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
