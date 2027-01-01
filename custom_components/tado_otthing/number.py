"""Number platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity, TadoOTthingRoomEntity


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up controller thresholds and per-room comfort offset numbers."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    entities: list[NumberEntity] = [
        StartWattThresholdNumber(coordinator),
        StopWattThresholdNumber(coordinator),
        WaitingAlertMinutesNumber(coordinator),
        AwayTemperatureNumber(coordinator),
    ]
    for room_id in coordinator.engine.rooms:
        entities.append(RoomComfortOffsetNumber(coordinator, room_id))
    async_add_entities(entities)


class StartWattThresholdNumber(TadoOTthingControllerEntity, NumberEntity):
    """Watt demand threshold required to start central heating."""

    _attr_name = "Start power threshold"
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_min_value = 100.0
    _attr_native_max_value = 20000.0
    _attr_native_step = 50.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_w_on"

    @property
    def native_value(self) -> float:
        return self.coordinator.engine.params.w_on

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.async_set_w_on(float(value))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err


class StopWattThresholdNumber(TadoOTthingControllerEntity, NumberEntity):
    """Watt demand threshold below which central heating stops."""

    _attr_name = "Stop power threshold"
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_min_value = 0.0
    _attr_native_max_value = 20000.0
    _attr_native_step = 50.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_w_off"

    @property
    def native_value(self) -> float:
        return self.coordinator.engine.params.w_off

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.async_set_w_off(float(value))
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err


class WaitingAlertMinutesNumber(TadoOTthingControllerEntity, NumberEntity):
    """Delay before raising a waiting-room notification."""

    _attr_name = "Waiting alert delay"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 5.0
    _attr_native_max_value = 240.0
    _attr_native_step = 5.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_waiting_alert_minutes"

    @property
    def native_value(self) -> float:
        return float(self.coordinator.engine.params.waiting_alert_minutes)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_waiting_alert_minutes(int(value))


class AwayTemperatureNumber(TadoOTthingControllerEntity, NumberEntity):
    """Eco temperature maintained while Away mode is active in eco mode."""

    _attr_name = "Away temperature"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_away_temperature"
        self._attr_native_min_value = coordinator.engine.tuning.target_min
        self._attr_native_max_value = coordinator.engine.tuning.target_max

    @property
    def native_value(self) -> float:
        return self.coordinator.engine.params.away_temperature

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_away_temperature(float(value))


class RoomComfortOffsetNumber(TadoOTthingRoomEntity, NumberEntity):
    """Static comfort offset applied on top of the active general target."""

    _attr_name = "Comfort offset"
    _attr_device_class = NumberDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = -5.0
    _attr_native_max_value = 5.0
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_comfort_offset"

    @property
    def native_value(self) -> float:
        return self.coordinator.engine.params.room_offsets.get(self._room_id, 0.0)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_room_offset(self._room_id, float(value))
