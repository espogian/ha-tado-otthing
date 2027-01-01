"""Shared synthetic fixtures for offline engine tests."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from custom_components.tado_otthing.engine import HeatingEngine
from custom_components.tado_otthing.models import (
    AwayMode,
    GatewayConfig,
    GatewayObservation,
    RoomConfig,
    RoomObservation,
    RuntimeParams,
    ScheduleMode,
    TuningConfig,
)
from custom_components.tado_otthing.schedule import default_two_slot_schedule

ROME = ZoneInfo("Europe/Rome")


def make_rooms() -> list[RoomConfig]:
    """Return four synthetic rooms with varied radiator capacities."""
    return [
        RoomConfig(
            room_id="room_a",
            name="Room A",
            trv_entity_id="climate.room_a_trv",
            sensor_entity_id="sensor.room_a_temp",
            nominal_watts=2200.0,
        ),
        RoomConfig(
            room_id="room_b",
            name="Room B",
            trv_entity_id="climate.room_b_trv",
            sensor_entity_id="sensor.room_b_temp",
            nominal_watts=1400.0,
        ),
        RoomConfig(
            room_id="room_c",
            name="Room C",
            trv_entity_id="climate.room_c_trv",
            sensor_entity_id="sensor.room_c_temp",
            nominal_watts=900.0,
        ),
        RoomConfig(
            room_id="room_d",
            name="Room D",
            trv_entity_id="climate.room_d_trv",
            sensor_entity_id="sensor.room_d_temp",
            nominal_watts=300.0,
        ),
    ]


def make_gateway(
    *,
    with_bypass: bool = True,
    with_central: bool = True,
    auto_manage_bypass: bool = True,
    presence_entity_id: str | None = None,
    away_mode: AwayMode = AwayMode.OFF,
    away_delay_minutes: int = 15,
) -> GatewayConfig:
    """Return a synthetic gateway configuration."""
    return GatewayConfig(
        ch_climate_entity_id="climate.gateway_ch",
        bypass_switch_entity_id="switch.gateway_bypass" if with_bypass else None,
        fault_binary_sensor_entity_id="binary_sensor.gateway_fault",
        flame_binary_sensor_entity_id="binary_sensor.gateway_flame",
        central_thermostat_entity_id="climate.central_thermostat" if with_central else None,
        auto_manage_bypass=auto_manage_bypass,
        presence_entity_id=presence_entity_id,
        away_mode=away_mode,
        away_delay_minutes=away_delay_minutes,
    )


def make_gateway_obs(
    *,
    ch_hvac_mode: str = "off",
    bypass_on: bool = False,
    fault_active: bool = False,
    central_hvac_mode: str = "heat",
    central_target_temp: float = 19.0,
    presence_home: bool | None = None,
) -> GatewayObservation:
    """Return a synthetic gateway observation."""
    return GatewayObservation(
        ch_available=True,
        ch_hvac_mode=ch_hvac_mode,
        bypass_available=True,
        bypass_on=bypass_on,
        fault_active=fault_active,
        flame_on=ch_hvac_mode != "off",
        central_available=True,
        central_hvac_mode=central_hvac_mode,
        central_target_temp=central_target_temp,
        presence_home=presence_home,
    )


def make_room_obs(
    now: datetime,
    *,
    room_temp: float = 19.0,
    trv_temp: float = 19.0,
    trv_target: float = 19.0,
    trv_mode: str = "heat",
    sensor_available: bool = True,
    trv_available: bool = True,
    sensor_last_reported: datetime | None = None,
) -> RoomObservation:
    """Return a synthetic room observation."""
    return RoomObservation(
        trv_available=trv_available,
        trv_hvac_mode=trv_mode,
        trv_current_temp=trv_temp,
        trv_target_temp=trv_target,
        sensor_available=sensor_available,
        sensor_temp=room_temp if sensor_available else None,
        sensor_last_reported=sensor_last_reported if sensor_last_reported is not None else now,
    )


@pytest.fixture
def live_engine() -> HeatingEngine:
    """Return an engine with HA control enabled and simulation disabled for logic tests."""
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
        room_offsets={room.room_id: 0.0 for room in make_rooms()},
    )
    engine = HeatingEngine(
        gateway=make_gateway(),
        rooms=make_rooms(),
        params=params,
        tuning=TuningConfig(),
    )
    engine.ha_control = True
    engine.simulation_mode = False
    engine.mark_started(datetime(2026, 1, 1, 0, 0, tzinfo=ROME))
    return engine
