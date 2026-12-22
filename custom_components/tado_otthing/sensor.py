"""Sensor platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfPower, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity, TadoOTthingRoomEntity
from .schedule import format_schedule_summary


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up controller and per-room diagnostic sensors."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        RequestedPowerSensor(coordinator),
        ChStatusSensor(coordinator),
        ActiveScheduleBlockSensor(coordinator),
        ActiveGeneralTargetSensor(coordinator),
        WaitingDurationSensor(coordinator),
    ]
    for room_id in coordinator.engine.rooms:
        entities.append(RoomCompensationBiasSensor(coordinator, room_id))
    async_add_entities(entities)


class RequestedPowerSensor(TadoOTthingControllerEntity, SensorEntity):
    """Total nominal wattage of rooms currently requesting heat."""

    _attr_name = "Requested power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_requested_watts"

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.last_snapshot
        return snap.requested_watts if snap else None


class ChStatusSensor(TadoOTthingControllerEntity, SensorEntity):
    """Central heating consent status and human-readable reason."""

    _attr_name = "CH status"
    _attr_icon = "mdi:fire"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_ch_status"

    @property
    def native_value(self) -> str | None:
        snap = self.coordinator.last_snapshot
        return snap.ch_status.value if snap else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return {}
        return {
            "reason": snap.ch_reason,
            "requested_watts": snap.requested_watts,
            "start_threshold_watts": self.coordinator.engine.params.w_on,
            "stop_threshold_watts": self.coordinator.engine.params.w_off,
            "waiting_rooms": snap.waiting_rooms,
        }


class ActiveScheduleBlockSensor(TadoOTthingControllerEntity, SensorEntity):
    """Label of the currently active global schedule block."""

    _attr_name = "Active schedule block"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_active_schedule_block"

    @property
    def native_value(self) -> str | None:
        snap = self.coordinator.last_snapshot
        return snap.active_slot_label if snap else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return {}
        return {
            "mode": snap.active_slot_mode.value,
            "next_transition": snap.next_transition.isoformat(),
            "schedule_entries": [
                entry.to_dict() for entry in self.coordinator.engine.params.schedule
            ],
            "schedule_summary": format_schedule_summary(self.coordinator.engine.params.schedule),
        }


class ActiveGeneralTargetSensor(TadoOTthingControllerEntity, SensorEntity):
    """Active general target temperature (or None when OFF)."""

    _attr_name = "Active target temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_active_general_target"

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.last_snapshot
        return snap.general_target if snap else None


class WaitingDurationSensor(TadoOTthingControllerEntity, SensorEntity):
    """Minutes spent waiting below the start power threshold."""

    _attr_name = "Waiting duration"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_waiting_duration"

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.last_snapshot
        return snap.waiting_duration_minutes if snap else None


class RoomCompensationBiasSensor(TadoOTthingRoomEntity, SensorEntity):
    """Diagnostic sensor exposing the computed TRV compensation bias."""

    _attr_name = "Compensation bias"
    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_compensation_bias"

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return None
        room = snap.rooms.get(self._room_id)
        return room.compensation_bias if room else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return {}
        room = snap.rooms.get(self._room_id)
        if room is None:
            return {}
        return {
            "target_temp": room.target_temp,
            "compensated_setpoint": room.compensated_setpoint,
            "sent_setpoint": room.last_sent_setpoint,
            "trv_temp": room.trv_temp,
            "room_temp": room.room_temp,
            "sensor_fallback": room.sensor_fallback,
        }
