"""Switch platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up controller safety switches."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    async_add_entities(
        [
            HAControlSwitch(coordinator),
            SimulationModeSwitch(coordinator),
        ]
    )


class HAControlSwitch(TadoOTthingControllerEntity, SwitchEntity):
    """Master switch enabling Home Assistant control over TRVs and OTthing CH."""

    _attr_name = "HA control"
    _attr_icon = "mdi:thermostat-cog"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_ha_control"

    @property
    def is_on(self) -> bool:
        return self.coordinator.engine.ha_control

    async def async_turn_on(self, **_kwargs: Any) -> None:
        await self.coordinator.async_set_ha_control(True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        await self.coordinator.async_set_ha_control(False)


class SimulationModeSwitch(TadoOTthingControllerEntity, SwitchEntity):
    """Dry-run switch preventing all real writes to Matter devices and OTthing."""

    _attr_name = "Simulation mode"
    _attr_icon = "mdi:flask-outline"

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_simulation_mode"

    @property
    def is_on(self) -> bool:
        return self.coordinator.engine.simulation_mode

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "last_simulated_actions": list(self.coordinator.last_simulated_actions),
        }

    async def async_turn_on(self, **_kwargs: Any) -> None:
        await self.coordinator.async_set_simulation_mode(True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        await self.coordinator.async_set_simulation_mode(False)
