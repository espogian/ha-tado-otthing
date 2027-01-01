"""Binary sensor platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity, TadoOTthingRoomEntity


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up controller and per-room binary sensors."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        ChConsentBinarySensor(coordinator),
        WaitingAlertBinarySensor(coordinator),
        AwayModeBinarySensor(coordinator),
    ]
    for room_id in coordinator.engine.rooms:
        entities.append(RoomHeatDemandBinarySensor(coordinator, room_id))
        entities.append(RoomSensorFallbackBinarySensor(coordinator, room_id))
    async_add_entities(entities)


class ChConsentBinarySensor(TadoOTthingControllerEntity, BinarySensorEntity):
    """Indicates whether central heating consent is currently granted."""

    _attr_name = "CH consent"
    _attr_device_class = BinarySensorDeviceClass.HEAT

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_ch_consent"

    @property
    def is_on(self) -> bool:
        snap = self.coordinator.last_snapshot
        return snap.ch_enabled if snap else False


class WaitingAlertBinarySensor(TadoOTthingControllerEntity, BinarySensorEntity):
    """Indicates whether the waiting-room alert is currently active."""

    _attr_name = "Waiting alert"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_waiting_alert"

    @property
    def is_on(self) -> bool:
        snap = self.coordinator.last_snapshot
        return snap.waiting_alert_active if snap else False


class AwayModeBinarySensor(TadoOTthingControllerEntity, BinarySensorEntity):
    """Indicates whether Away mode is currently active."""

    _attr_name = "Away mode"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_away_mode"

    @property
    def icon(self) -> str:
        return "mdi:home-export-outline" if self.is_on else "mdi:home-account"

    @property
    def is_on(self) -> bool:
        snap = self.coordinator.last_snapshot
        return snap.away_active if snap else False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return {}
        return {
            "away_mode": snap.away_mode.value,
            "away_temperature": snap.away_temperature,
            "presence_home": snap.presence_home,
            "away_pending": snap.away_pending,
            "away_overridden": snap.away_overridden,
            "away_manual": snap.away_manual,
        }


class RoomHeatDemandBinarySensor(TadoOTthingRoomEntity, BinarySensorEntity):
    """Indicates whether a room is currently requesting heat."""

    _attr_name = "Heat demand"
    _attr_device_class = BinarySensorDeviceClass.HEAT

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_heat_demand"

    @property
    def is_on(self) -> bool:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return False
        room = snap.rooms.get(self._room_id)
        return room.heat_demand if room else False


class RoomSensorFallbackBinarySensor(TadoOTthingRoomEntity, BinarySensorEntity):
    """Indicates whether a room fell back to its TRV temperature sensor."""

    _attr_name = "Sensor fallback"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_sensor_fallback"

    @property
    def is_on(self) -> bool:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return False
        room = snap.rooms.get(self._room_id)
        return room.sensor_fallback if room else False
