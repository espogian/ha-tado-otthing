"""Button platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity, TadoOTthingRoomEntity


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up global and per-room resume schedule buttons."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    entities: list[ButtonEntity] = [GlobalResumeScheduleButton(coordinator)]
    for room_id in coordinator.engine.rooms:
        entities.append(RoomResumeScheduleButton(coordinator, room_id))
    async_add_entities(entities)


class GlobalResumeScheduleButton(TadoOTthingControllerEntity, ButtonEntity):
    """Clear all overrides and realign with the active schedule."""

    _attr_name = "Resume schedule"
    _attr_icon = "mdi:calendar-refresh"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_resume_schedule"

    async def async_press(self) -> None:
        await self.coordinator.async_resume_schedule()


class RoomResumeScheduleButton(TadoOTthingRoomEntity, ButtonEntity):
    """Clear a single room's override and realign with the global target."""

    _attr_name = "Resume schedule"
    _attr_icon = "mdi:restore"

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_resume_schedule"

    async def async_press(self) -> None:
        await self.coordinator.async_resume_room(self._room_id)
