"""Unit tests for overrides, central thermostat sync, relative delta TRV knobs, and persistence."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    ChStatus,
    ScheduleEntry,
    ScheduleMode,
    SetTrvState,
)
from tests.conftest import make_gateway_obs, make_room_obs

ROME = ZoneInfo("Europe/Rome")


def test_general_override_and_room_priority(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(now) for rid in live_engine.rooms}

    # Set a room override on room_b
    live_engine.set_room_override("room_b", ScheduleMode.HEAT, 21.5, now)
    # Subsequent general override must NOT overwrite room_b override
    live_engine.set_general_override(ScheduleMode.HEAT, 18.0, now)

    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs)
    assert snap.general_override_active is True
    assert snap.general_target == 18.0
    assert snap.rooms["room_a"].target_temp == 18.0
    assert snap.rooms["room_b"].target_temp == 21.5
    assert snap.rooms["room_b"].override_active is True


def test_central_thermostat_temp_and_physical_off_override(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(now) for rid in live_engine.rooms}

    # Initial sync sets last_sent_central_temp = 19.0, mode = "heat"
    live_engine.evaluate(now, make_gateway_obs(central_target_temp=19.0), room_obs)
    assert live_engine.last_sent_central_temp == 19.0

    # Same value should NOT create an override (anti-loop)
    changed = live_engine.handle_central_thermostat_change(
        make_gateway_obs(central_hvac_mode="heat", central_target_temp=19.0), now
    )
    assert changed is False
    assert live_engine.general_override is None

    # User raises central thermostat to 20.5 -> creates general HEAT override
    changed = live_engine.handle_central_thermostat_change(
        make_gateway_obs(central_hvac_mode="heat", central_target_temp=20.5), now
    )
    assert changed is True
    assert live_engine.general_override is not None
    assert live_engine.general_override.mode == ScheduleMode.HEAT
    assert live_engine.general_override.target_temp == 20.5

    # User turns central thermostat physically OFF -> temporary OFF override until next transition
    changed_off = live_engine.handle_central_thermostat_change(
        make_gateway_obs(central_hvac_mode="off", central_target_temp=20.5), now
    )
    assert changed_off is True
    assert live_engine.general_override.mode == ScheduleMode.OFF
    assert live_engine.general_override.expires_at == datetime(2026, 12, 22, 19, 30, tzinfo=ROME)

    # At next transition (19:30), override expires cleanly
    next_slot = datetime(2026, 12, 22, 19, 30, tzinfo=ROME)
    snap = live_engine.evaluate(next_slot, make_gateway_obs(central_hvac_mode="off"), room_obs)
    assert snap.general_override_active is False


def test_trv_relative_delta_no_bounce(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    # Radiator is warm: TRV reads 22.0 while room sensor reads 19.0 -> bias +3.0, C_i = 22.0
    room_obs = {rid: make_room_obs(now, room_temp=19.0, trv_temp=22.0) for rid in live_engine.rooms}
    live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert live_engine.last_sent_trv["room_a"] == 22.0

    # Small drift below 0.4 threshold is ignored
    ignored = live_engine.handle_trv_knob_change(
        "room_a",
        make_room_obs(now, room_temp=19.0, trv_temp=22.0, trv_target=22.3),
        now,
    )
    assert ignored is False

    # User turns knob from 22.0 to 23.5 (+1.5 relative delta)
    changed = live_engine.handle_trv_knob_change(
        "room_a",
        make_room_obs(now, room_temp=19.0, trv_temp=22.0, trv_target=23.5),
        now,
    )
    assert changed is True
    # Logical target moves from 19.0 to 20.5, and last_sent_trv becomes 23.5
    assert live_engine.room_overrides["room_a"].target_temp == 20.5
    assert live_engine.last_sent_trv["room_a"] == 23.5

    # Next evaluation does NOT rewrite the TRV back (no bounce)
    snap = live_engine.evaluate(
        now,
        make_gateway_obs(),
        {**room_obs, "room_a": make_room_obs(now, room_temp=19.0, trv_temp=22.0, trv_target=23.5)},
    )
    trv_writes_a = [a for a in snap.actions if isinstance(a, SetTrvState) and a.room_id == "room_a"]
    assert trv_writes_a == []


def test_trv_relative_delta_no_bounce_with_fractional_bias_and_demand_flip(
    live_engine: HeatingEngine,
) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    # Fractional bias +3.2: while idle, round_half(22.2) = 22.0
    room_obs = {rid: make_room_obs(now, room_temp=19.0, trv_temp=22.2) for rid in live_engine.rooms}
    live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert live_engine.last_sent_trv["room_a"] == 22.0

    # User twists knob +1.5 (22.0 -> 23.5): target becomes 20.5, demand flips False -> True,
    # ceil_half(20.5 + 3.2) = 24.0, yet immediate evaluate must NOT bounce the physical display.
    assert (
        live_engine.handle_trv_knob_change(
            "room_a",
            make_room_obs(now, room_temp=19.0, trv_temp=22.2, trv_target=23.5),
            now,
        )
        is True
    )
    snap = live_engine.evaluate(
        now,
        make_gateway_obs(),
        {**room_obs, "room_a": make_room_obs(now, room_temp=19.0, trv_temp=22.2, trv_target=23.5)},
    )
    assert snap.rooms["room_a"].heat_demand is True
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_a" for a in snap.actions)


def test_user_turned_off_trv_is_respected_until_resume(live_engine: HeatingEngine) -> None:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {
        rid: make_room_obs(
            now, room_temp=17.0, trv_temp=17.0, trv_mode="off" if rid == "room_a" else "heat"
        )
        for rid in live_engine.rooms
    }
    snap = live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert snap.rooms["room_a"].trv_off_by_user is True
    assert snap.rooms["room_a"].heat_demand is False
    # HA must NOT force room_a back to heat
    assert not any(isinstance(a, SetTrvState) and a.room_id == "room_a" for a in snap.actions)

    # Pressing Resume Schedule re-enables room_a
    reenable = live_engine.resume_schedule(now)
    snap_after = live_engine.evaluate(
        now, make_gateway_obs(), room_obs, force_compensation=True, reenable_off_trv_rooms=reenable
    )
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.hvac_mode == "heat"
        for a in snap_after.actions
    )


def test_override_expires_even_when_adjacent_slots_share_temp(live_engine: HeatingEngine) -> None:
    live_engine.params.schedule = [
        ScheduleEntry("s1", (0, 1, 2, 3, 4, 5, 6), time(6, 0), ScheduleMode.HEAT, 19.0, "Slot 1"),
        ScheduleEntry("s2", (0, 1, 2, 3, 4, 5, 6), time(12, 0), ScheduleMode.HEAT, 19.0, "Slot 2"),
    ]
    before = datetime(2026, 12, 22, 11, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(before) for rid in live_engine.rooms}
    live_engine.evaluate(before, make_gateway_obs(), room_obs)
    live_engine.set_general_override(ScheduleMode.HEAT, 21.0, before)

    after = datetime(2026, 12, 22, 12, 0, tzinfo=ROME)
    snap = live_engine.evaluate(after, make_gateway_obs(), room_obs)
    assert snap.general_override_active is False
    assert snap.general_target == 19.0


def test_persistence_restores_future_override_and_discards_expired(
    live_engine: HeatingEngine,
) -> None:
    now = datetime(2026, 12, 22, 15, 0, tzinfo=ROME)
    live_engine.set_general_override(ScheduleMode.HEAT, 21.0, now)
    live_engine.set_room_override("room_b", ScheduleMode.HEAT, 22.0, now)
    exported = live_engine.export_state()

    # Restore before 19:30 -> overrides kept
    restored_ok = HeatingEngine(
        live_engine.gateway, list(live_engine.rooms.values()), live_engine.params
    )
    restored_ok.restore_state(exported, datetime(2026, 12, 22, 18, 0, tzinfo=ROME))
    assert restored_ok.general_override is not None
    assert restored_ok.general_override.target_temp == 21.0
    assert "room_b" in restored_ok.room_overrides

    # Restore after 19:30 -> overrides discarded
    restored_expired = HeatingEngine(
        live_engine.gateway, list(live_engine.rooms.values()), live_engine.params
    )
    restored_expired.restore_state(exported, datetime(2026, 12, 22, 20, 0, tzinfo=ROME))
    assert restored_expired.general_override is None
    assert restored_expired.room_overrides == {}


def test_simulation_mode_room_override_persists_when_physical_trv_stays_off(
    live_engine: HeatingEngine,
) -> None:
    live_engine.simulation_mode = True
    t0 = datetime(2026, 12, 22, 21, 58, tzinfo=ROME)  # Night OFF slot
    room_obs = {
        rid: make_room_obs(t0, room_temp=19.6, trv_temp=19.5, trv_mode="off")
        for rid in live_engine.rooms
    }

    live_engine.set_room_override("room_b", ScheduleMode.HEAT, 20.0, t0)
    snap0 = live_engine.evaluate(
        t0,
        make_gateway_obs(),
        room_obs,
        force_compensation=True,
        reenable_off_trv_rooms={"room_b"},
    )
    assert snap0.rooms["room_b"].trv_off_by_user is False
    assert snap0.rooms["room_b"].heat_demand is True
    assert snap0.ch_status == ChStatus.WAITING
    assert snap0.actions == []
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_b" and a.hvac_mode == "heat"
        for a in snap0.simulated_actions
    )

    # 40s later, routine evaluation without reenable set while physical TRV stays OFF
    t1 = t0 + timedelta(seconds=40)
    snap1 = live_engine.evaluate(t1, make_gateway_obs(), room_obs)
    assert snap1.rooms["room_b"].trv_off_by_user is False
    assert snap1.rooms["room_b"].heat_demand is True
    assert snap1.ch_status == ChStatus.WAITING
    assert snap1.actions == []


def test_live_mode_trv_heat_echo_grace_prevents_false_user_off(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 21, 58, tzinfo=ROME)  # Night OFF slot
    obs_off = {
        rid: make_room_obs(t0, room_temp=19.0, trv_temp=19.0, trv_mode="off")
        for rid in live_engine.rooms
    }

    live_engine.set_room_override("room_b", ScheduleMode.HEAT, 20.0, t0)
    snap0 = live_engine.evaluate(
        t0,
        make_gateway_obs(),
        obs_off,
        force_compensation=True,
        reenable_off_trv_rooms={"room_b"},
    )
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_b" and a.hvac_mode == "heat"
        for a in snap0.actions
    )

    # 2s later, Matter has not echoed "heat" yet (inside write_echo_grace_s=10s)
    snap_echo = live_engine.evaluate(t0 + timedelta(seconds=2), make_gateway_obs(), obs_off)
    assert snap_echo.rooms["room_b"].trv_off_by_user is False
    assert snap_echo.rooms["room_b"].heat_demand is True

    # Matter echoes "heat" -> pending grace cleared
    obs_heat = {
        **obs_off,
        "room_b": make_room_obs(
            t0 + timedelta(seconds=3), room_temp=19.0, trv_temp=19.0, trv_mode="heat"
        ),
    }
    live_engine.evaluate(t0 + timedelta(seconds=3), make_gateway_obs(), obs_heat)

    # User later manually turns TRV back to "off" -> accurately flagged as user-off
    snap_user_off = live_engine.evaluate(t0 + timedelta(seconds=30), make_gateway_obs(), obs_off)
    assert snap_user_off.rooms["room_b"].trv_off_by_user is True
    assert snap_user_off.rooms["room_b"].heat_demand is False


def test_simulation_mode_ignores_unsynced_central_thermostat_changes(
    live_engine: HeatingEngine,
) -> None:
    live_engine.simulation_mode = True
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(now) for rid in live_engine.rooms}

    # Simulated evaluate updates last_sent_central_mode="heat" without writing to hardware
    snap = live_engine.evaluate(
        now, make_gateway_obs(central_hvac_mode="off", central_target_temp=21.0), room_obs
    )
    assert snap.actions == []
    assert live_engine.last_sent_central_mode == "heat"

    # Physical thermostat remaining OFF or reporting a different temp must NOT create an override
    changed_off = live_engine.handle_central_thermostat_change(
        make_gateway_obs(central_hvac_mode="off", central_target_temp=21.0), now
    )
    assert changed_off is False
    assert live_engine.general_override is None

    changed_temp = live_engine.handle_central_thermostat_change(
        make_gateway_obs(central_hvac_mode="heat", central_target_temp=22.0), now
    )
    assert changed_temp is False
    assert live_engine.general_override is None


def test_simulation_mode_ignores_unsynced_trv_knob_changes(
    live_engine: HeatingEngine,
) -> None:
    live_engine.simulation_mode = True
    now = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    room_obs = {rid: make_room_obs(now, room_temp=19.0, trv_temp=21.0) for rid in live_engine.rooms}

    live_engine.evaluate(now, make_gateway_obs(), room_obs, force_compensation=True)
    assert live_engine.last_sent_trv["room_a"] == 21.0

    changed = live_engine.handle_trv_knob_change(
        "room_a",
        make_room_obs(now, room_temp=19.0, trv_temp=21.0, trv_target=19.0),
        now,
    )
    assert changed is False
    assert "room_a" not in live_engine.room_overrides


def test_central_off_turns_off_overridden_rooms_and_suspends_overrides(
    live_engine: HeatingEngine,
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs_heat = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=18.5) for rid in live_engine.rooms}

    # Create a per-room override on room_a and start heating
    live_engine.set_room_override("room_a", ScheduleMode.HEAT, 21.0, t0)
    snap_on = live_engine.evaluate(t0, make_gateway_obs(), obs_heat, force_compensation=True)
    assert snap_on.rooms["room_a"].effective_mode == ScheduleMode.HEAT
    assert snap_on.rooms["room_a"].target_temp == 21.0
    assert snap_on.requested_watts > 0

    # Turn central heating OFF -> ALL TRVs including overridden room_a must turn OFF
    t1 = t0 + timedelta(minutes=5)
    snap_off = live_engine.set_heating_enabled(
        False,
        t1,
        make_gateway_obs(ch_hvac_mode="auto"),
        obs_heat,
    )
    assert snap_off.heating_enabled is False
    assert snap_off.requested_watts == 0.0
    assert snap_off.waiting_rooms == []
    assert snap_off.ch_status == ChStatus.OFF
    for room_id, room_snap in snap_off.rooms.items():
        assert room_snap.effective_mode == ScheduleMode.OFF
        assert room_snap.target_temp is None
        assert room_snap.heat_demand is False
        assert any(
            isinstance(a, SetTrvState) and a.room_id == room_id and a.hvac_mode == "off"
            for a in snap_off.actions
        )

    # Override is suspended (still present) and resumes when central heating turns back ON
    assert "room_a" in live_engine.room_overrides
    t2 = t1 + timedelta(minutes=15)
    obs_off = {
        rid: make_room_obs(t2, room_temp=17.5, trv_temp=17.5, trv_mode="off")
        for rid in live_engine.rooms
    }
    snap_resume = live_engine.set_heating_enabled(True, t2, make_gateway_obs(), obs_off)
    assert snap_resume.heating_enabled is True
    assert snap_resume.rooms["room_a"].effective_mode == ScheduleMode.HEAT
    assert snap_resume.rooms["room_a"].target_temp == 21.0
    assert snap_resume.rooms["room_a"].override_active is True
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.hvac_mode == "heat"
        for a in snap_resume.actions
    )

    # Suspended overrides still expire cleanly across a schedule transition while OFF
    live_engine.set_heating_enabled(False, t2 + timedelta(minutes=1), make_gateway_obs(), obs_heat)
    t_next_slot = datetime(2026, 12, 22, 19, 30, tzinfo=ROME)
    live_engine.evaluate(t_next_slot, make_gateway_obs(), obs_off)
    assert live_engine.room_overrides == {}
