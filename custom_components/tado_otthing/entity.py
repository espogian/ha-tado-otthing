"""Base entity classes for Tado OTthing Heating Controller."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import TadoOTthingCoordinator


class TadoOTthingBaseEntity(Entity):
    """Base entity that listens to coordinator snapshot updates."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        self.coordinator = coordinator

    async def async_added_to_hass(self) -> None:
        """Register state update listener when added to Home Assistant."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write updated state when coordinator emits a new snapshot."""
        self.async_write_ha_state()


class TadoOTthingControllerEntity(TadoOTthingBaseEntity):
    """Entity attached to the central Controller device."""

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the central controller device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry_id)},
            name=self.coordinator.controller_name,
            manufacturer="ha-tado-otthing",
            model="Heating Controller",
        )


class TadoOTthingRoomEntity(TadoOTthingBaseEntity):
    """Entity attached to a room sub-device linked to the central Controller."""

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator)
        self._room_id = room_id
        self._room_name = coordinator.engine.rooms[room_id].name

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the room sub-device."""
        if self.coordinator.controller_device_id is not None:
            return DeviceInfo(
                identifiers={(DOMAIN, f"{self.coordinator.entry_id}_{self._room_id}")},
                name=self._room_name,
                manufacturer="ha-tado-otthing",
                model="Room Zone",
                via_device_id=self.coordinator.controller_device_id,
            )
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.coordinator.entry_id}_{self._room_id}")},
            name=self._room_name,
            manufacturer="ha-tado-otthing",
            model="Room Zone",
        )
