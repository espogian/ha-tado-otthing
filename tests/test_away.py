"""Unit tests for presence-based and manual Away mode, Eco hold, and remote overrides."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from custom_components.tado_otthing.const import EVENT_AWAY_CHANGED
from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    AwayMode,
    ChStatus,
    EmitEvent,
    RuntimeParams,
    ScheduleMode,
    SetChMode,
    SetTrvState,
)
from custom_components.tado_otthing.schedule import default_two_slot_schedule
from tests.conftest import make_gateway, make_gateway_obs, make_room_obs, make_rooms

ROME = ZoneInfo("Europe/Rome")


def _make_presence_engine(
    *,
    away_mode: AwayMode = AwayMode.OFF,
    away_delay_minutes: int = 15,
    away_temperature: float = 16.0,
    simulation_mode: bool = False,
) -> HeatingEngine:
    params = RuntimeParams(
        schedule=default_two_slot_schedule(
            comfort_start=time(6, 0),
            maintenance_start=time(19, 30),
            comfort_temp=19.0,
            maintenance_mode=ScheduleMode.OFF,
        ),
        w_on=1800.0,
        w_off=1300.0,
        waiting_alert_minutes=45,
        away_temperature=away_temperature,
        room_offsets={"room_a": -1.0, "room_b": 0.0, "room_c": 0.0, "room_d": 0.0},
    )
    engine = HeatingEngine(
        gateway=make_gateway(
            presence_entity_id="zone.home",
            away_mode=away_mode,
            away_delay_minutes=away_delay_minutes,
        ),
        rooms=make_rooms(),
        params=params,
    )
    engine.ha_control = True
    engine.simulation_mode = simulation_mode
    engine.mark_started(datetime(2026, 1, 1, 0, 0, tzinfo=ROME))
    return engine


def test_auto_away_off_delay_activation_and_return() -> None:
    engine = _make_presence_engine(away_mode=AwayMode.OFF, away_delay_minutes=15)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs_cold = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5) for rid in engine.rooms}

    # Home at t0 with a room override active
    engine.set_room_override("room_b", ScheduleMode.HEAT, 21.0, t0)
    snap_home = engine.evaluate(t0, make_gateway_obs(presence_home=True), obs_cold)
    assert snap_home.away_active is False
    assert snap_home.away_pending is False

    # Everyone leaves at 10:05 -> pending for 15 min
    t_leave = t0 + timedelta(minutes=5)
    snap_leave = engine.evaluate(t_leave, make_gateway_obs(presence_home=False), obs_cold)
    assert snap_leave.away_active is False
    assert snap_leave.away_pending is True
    assert engine.next_deadline(t_leave) == t_leave + timedelta(minutes=15)

    # Brief return at +10 min cancels pending timer
    t_brief = t_leave + timedelta(minutes=10)
    snap_brief = engine.evaluate(t_brief, make_gateway_obs(presence_home=True), obs_cold)
    assert snap_brief.away_active is False
    assert snap_brief.away_pending is False

    # Leave again at 10:20 and stay away 15 min -> activates Away OFF
    t_leave2 = t0 + timedelta(minutes=20)
    engine.evaluate(t_leave2, make_gateway_obs(presence_home=False), obs_cold)
    t_away = t_leave2 + timedelta(minutes=15)
    engine.ch_enabled = True
    snap_away = engine.evaluate(
        t_away,
        make_gateway_obs(ch_hvac_mode="auto", presence_home=False),
        obs_cold,
    )
    assert snap_away.away_active is True
    assert snap_away.away_pending is False
    assert snap_away.general_mode == ScheduleMode.OFF
    assert snap_away.ch_enabled is False
    assert snap_away.ch_status == ChStatus.OFF
    assert engine.room_overrides == {}
    assert SetChMode("climate.gateway_ch", "off") in snap_away.actions
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.hvac_mode == "off"
        for a in snap_away.actions
    )
    assert any(
        isinstance(a, EmitEvent)
        and a.event_type == EVENT_AWAY_CHANGED
        and a.data["active"] is True
        and a.data["source"] == "presence"
        for a in snap_away.actions
    )

    # Return home at 12:00 -> exits Away immediately and re-enables TRVs turned off by HA
    t_back = datetime(2026, 12, 22, 12, 0, tzinfo=ROME)
    obs_off = {
        rid: make_room_obs(t_back, room_temp=17.5, trv_temp=17.5, trv_mode="off")
        for rid in engine.rooms
    }
    snap_back = engine.evaluate(t_back, make_gateway_obs(presence_home=True), obs_off)
    assert snap_back.away_active is False
    assert snap_back.general_mode == ScheduleMode.HEAT
    assert snap_back.general_target == 19.0
    assert any(
        isinstance(a, SetTrvState) and a.room_id == "room_a" and a.hvac_mode == "heat"
        for a in snap_back.actions
    )
    assert any(
        isinstance(a, EmitEvent)
        and a.event_type == EVENT_AWAY_CHANGED
        and a.data["active"] is False
        and a.data["source"] == "presence"
        for a in snap_back.actions
    )


def test_away_eco_mode_holds_temperature_across_schedule_transitions() -> None:
    engine = _make_presence_engine(
        away_mode=AwayMode.ECO,
        away_delay_minutes=0,
        away_temperature=16.0,
    )
    t_day = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs_day = {rid: make_room_obs(t_day, room_temp=15.5, trv_temp=15.5) for rid in engine.rooms}

    snap_day = engine.evaluate(t_day, make_gateway_obs(presence_home=False), obs_day)
    assert snap_day.away_active is True
    assert snap_day.general_mode == ScheduleMode.HEAT
    assert snap_day.general_target == 16.0
    # Room comfort offsets are ignored in Away ECO mode -> uniform 16.0 floor
    assert snap_day.rooms["room_a"].target_temp == 16.0
    assert snap_day.rooms["room_a"].heat_demand is True

    # Crosses 19:30 Maintenance OFF slot -> Away ECO still holds 16.0°C
    t_night = datetime(2026, 12, 22, 21, 0, tzinfo=ROME)
    obs_night = {rid: make_room_obs(t_night, room_temp=15.5, trv_temp=15.5) for rid in engine.rooms}
    snap_night = engine.evaluate(t_night, make_gateway_obs(presence_home=False), obs_night)
    assert snap_night.away_active is True
    assert snap_night.general_mode == ScheduleMode.HEAT
    assert snap_night.general_target == 16.0


def test_remote_preheat_override_stays_active_until_return_home() -> None:
    engine = _make_presence_engine(away_mode=AwayMode.OFF, away_delay_minutes=15)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5) for rid in engine.rooms}

    # Enter Away after 15 min
    engine.evaluate(t0, make_gateway_obs(presence_home=False), obs)
    t_away = t0 + timedelta(minutes=15)
    snap_away = engine.evaluate(t_away, make_gateway_obs(presence_home=False), obs)
    assert snap_away.away_active is True

    # User remotely sets general temperature to 20.0°C while still away
    t_preheat = t_away + timedelta(hours=2)
    engine.set_general_override(ScheduleMode.HEAT, 20.0, t_preheat)
    obs_pre = {
        rid: make_room_obs(t_preheat, room_temp=17.5, trv_temp=17.5, trv_mode="off")
        for rid in engine.rooms
    }
    snap_pre = engine.evaluate(
        t_preheat,
        make_gateway_obs(presence_home=False),
        obs_pre,
        force_compensation=True,
        reenable_off_trv_rooms=set(engine.rooms.keys()),
    )
    assert snap_pre.away_active is False
    assert snap_pre.away_overridden is True
    assert snap_pre.general_mode == ScheduleMode.HEAT
    assert snap_pre.general_target == 20.0
    assert any(
        isinstance(a, EmitEvent)
        and a.event_type == EVENT_AWAY_CHANGED
        and a.data["active"] is False
        and a.data["source"] == "manual_override"
        for a in snap_pre.actions
    )

    # 30 min later, still empty -> auto-away MUST NOT re-activate
    t_later = t_preheat + timedelta(minutes=30)
    obs_later = {rid: make_room_obs(t_later, room_temp=18.0, trv_temp=18.0) for rid in engine.rooms}
    snap_later = engine.evaluate(t_later, make_gateway_obs(presence_home=False), obs_later)
    assert snap_later.away_active is False
    assert snap_later.away_pending is False
    assert snap_later.away_overridden is True
    assert snap_later.general_target == 20.0

    # User arrives home -> override flag resets; next departure triggers auto-away again
    t_home = t_later + timedelta(minutes=30)
    snap_home = engine.evaluate(t_home, make_gateway_obs(presence_home=True), obs_later)
    assert snap_home.away_overridden is False

    t_leave_again = t_home + timedelta(hours=1)
    engine.evaluate(t_leave_again, make_gateway_obs(presence_home=False), obs_later)
    snap_away2 = engine.evaluate(
        t_leave_again + timedelta(minutes=15),
        make_gateway_obs(presence_home=False),
        obs_later,
    )
    assert snap_away2.away_active is True


def test_manual_override_cancels_pending_away_timer() -> None:
    engine = _make_presence_engine(away_mode=AwayMode.OFF, away_delay_minutes=15)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5) for rid in engine.rooms}

    # House becomes empty -> pending timer starts
    snap0 = engine.evaluate(t0, make_gateway_obs(presence_home=False), obs)
    assert snap0.away_pending is True

    # 5 min later user manually sets room override -> cancels pending timer and suppresses auto-away
    t5 = t0 + timedelta(minutes=5)
    engine.set_room_override("room_a", ScheduleMode.HEAT, 20.5, t5)
    snap5 = engine.evaluate(t5, make_gateway_obs(presence_home=False), obs)
    assert snap5.away_pending is False
    assert snap5.away_overridden is True

    # Past 15 min -> stays active, does NOT enter Away
    snap20 = engine.evaluate(t0 + timedelta(minutes=20), make_gateway_obs(presence_home=False), obs)
    assert snap20.away_active is False
    assert snap20.rooms["room_a"].target_temp == 20.5


def test_manual_away_while_home_and_unavailable_presence_failsafe() -> None:
    engine = _make_presence_engine(away_mode=AwayMode.OFF, away_delay_minutes=15)
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5) for rid in engine.rooms}

    # Home -> user manually selects Away preset
    engine.evaluate(t0, make_gateway_obs(presence_home=True), obs)
    engine.set_away_mode(True, t0)
    snap1 = engine.evaluate(t0 + timedelta(minutes=1), make_gateway_obs(presence_home=True), obs)
    assert snap1.away_active is True
    assert snap1.away_manual is True
    assert snap1.general_mode == ScheduleMode.OFF

    # Presence becomes unavailable -> stays in Away, never crashes
    snap_unavail = engine.evaluate(
        t0 + timedelta(minutes=5), make_gateway_obs(presence_home=None), obs
    )
    assert snap_unavail.away_active is True

    # Resume schedule exits manual Away
    engine.resume_schedule(t0 + timedelta(minutes=10))
    snap_resumed = engine.evaluate(
        t0 + timedelta(minutes=10), make_gateway_obs(presence_home=True), obs
    )
    assert snap_resumed.away_active is False
    assert snap_resumed.general_mode == ScheduleMode.HEAT


def test_away_state_persistence_and_simulation_safety() -> None:
    engine = _make_presence_engine(
        away_mode=AwayMode.OFF, away_delay_minutes=0, simulation_mode=True
    )
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=ROME)
    obs = {rid: make_room_obs(t0, room_temp=17.5, trv_temp=17.5) for rid in engine.rooms}

    snap = engine.evaluate(t0, make_gateway_obs(presence_home=False), obs)
    assert snap.away_active is True
    # Safety gate: zero real device writes in simulation mode
    assert not any(isinstance(a, (SetTrvState, SetChMode)) for a in snap.actions)
    assert any(isinstance(a, SetTrvState) and a.hvac_mode == "off" for a in snap.simulated_actions)

    # Export and restore preserves Away state
    exported = engine.export_state()
    restored = _make_presence_engine(
        away_mode=AwayMode.OFF, away_delay_minutes=0, simulation_mode=True
    )
    restored.restore_state(exported, t0 + timedelta(minutes=1))
    assert restored.away_active is True
    assert restored._last_presence_home is False
