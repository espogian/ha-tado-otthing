"""Climate platform for Tado OTthing Heating Controller."""

from __future__ import annotations

from typing import Any, ClassVar

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CLIMATE_PRESET_AWAY, CLIMATE_PRESET_OVERRIDE, CLIMATE_PRESET_SCHEDULE
from .coordinator import TadoOTthingCoordinator
from .entity import TadoOTthingControllerEntity, TadoOTthingRoomEntity
from .models import ScheduleMode


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up central and per-room climate entities."""
    coordinator: TadoOTthingCoordinator = entry.runtime_data
    entities: list[ClimateEntity] = [CentralHeatingClimate(coordinator)]
    for room_id in coordinator.engine.rooms:
        entities.append(RoomHeatingClimate(coordinator, room_id))
    async_add_entities(entities)


class CentralHeatingClimate(TadoOTthingControllerEntity, ClimateEntity):
    """Virtual climate entity representing the global house target and schedule."""

    _attr_name = "Heating"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes: ClassVar[list[HVACMode]] = [HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes: ClassVar[list[str]] = [
        CLIMATE_PRESET_SCHEDULE,
        CLIMATE_PRESET_OVERRIDE,
        CLIMATE_PRESET_AWAY,
    ]
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: TadoOTthingCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_central_climate"
        self._attr_min_temp = coordinator.engine.tuning.target_min
        self._attr_max_temp = coordinator.engine.tuning.target_max

    @property
    def hvac_mode(self) -> HVACMode:
        snap = self.coordinator.last_snapshot
        if snap is None or not snap.heating_enabled:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return None
        if not snap.heating_enabled:
            return HVACAction.OFF
        if snap.ch_enabled:
            return HVACAction.HEATING
        if snap.general_mode == ScheduleMode.OFF:
            return HVACAction.OFF
        return HVACAction.IDLE

    @property
    def native_current_temperature(self) -> float | None:
        snap = self.coordinator.last_snapshot
        return snap.average_temperature if snap else None

    @property
    def native_target_temperature(self) -> float | None:
        snap = self.coordinator.last_snapshot
        return snap.general_target if snap else None

    @property
    def preset_mode(self) -> str:
        snap = self.coordinator.last_snapshot
        if snap and snap.away_active:
            return CLIMATE_PRESET_AWAY
        if snap and snap.general_override_active:
            return CLIMATE_PRESET_OVERRIDE
        return CLIMATE_PRESET_SCHEDULE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return {}
        return {
            "active_schedule_block": snap.active_slot_label,
            "active_schedule_mode": snap.active_slot_mode.value,
            "next_transition": snap.next_transition.isoformat(),
            "override_active": snap.general_override_active,
            "override_expires_at": (
                snap.general_override_expires_at.isoformat()
                if snap.general_override_expires_at
                else None
            ),
            "away_active": snap.away_active,
            "away_mode": snap.away_mode.value,
            "away_temperature": snap.away_temperature,
            "away_pending": snap.away_pending,
            "away_overridden": snap.away_overridden,
            "requested_watts": snap.requested_watts,
            "ch_status": snap.ch_status.value,
            "ch_reason": snap.ch_reason,
            "waiting_rooms": snap.waiting_rooms,
            "simulation_mode": snap.simulation_mode,
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_set_heating_enabled(False)
        elif hvac_mode == HVACMode.HEAT:
            await self.coordinator.async_set_heating_enabled(True)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            await self.coordinator.async_set_general_override(ScheduleMode.HEAT, float(temp))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == CLIMATE_PRESET_SCHEDULE:
            await self.coordinator.async_resume_schedule()
        elif preset_mode == CLIMATE_PRESET_AWAY:
            await self.coordinator.async_set_away_mode(True)


class RoomHeatingClimate(TadoOTthingRoomEntity, ClimateEntity):
    """Virtual climate entity exposing real room temperature and logical target."""

    _attr_name = "Thermostat"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes: ClassVar[list[HVACMode]] = [HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes: ClassVar[list[str]] = [
        CLIMATE_PRESET_SCHEDULE,
        CLIMATE_PRESET_OVERRIDE,
        CLIMATE_PRESET_AWAY,
    ]
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: TadoOTthingCoordinator, room_id: str) -> None:
        super().__init__(coordinator, room_id)
        self._attr_unique_id = f"{coordinator.entry_id}_{room_id}_climate"
        self._attr_min_temp = coordinator.engine.tuning.target_min
        self._attr_max_temp = coordinator.engine.tuning.target_max

    def _room_snap(self) -> Any:
        snap = self.coordinator.last_snapshot
        if snap is None:
            return None
        return snap.rooms.get(self._room_id)

    @property
    def hvac_mode(self) -> HVACMode:
        room = self._room_snap()
        if room is None or room.effective_mode == ScheduleMode.OFF or room.trv_off_by_user:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        room = self._room_snap()
        if room is None:
            return None
        if room.effective_mode == ScheduleMode.OFF or room.trv_off_by_user:
            return HVACAction.OFF
        if room.heat_demand:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def native_current_temperature(self) -> float | None:
        room = self._room_snap()
        return room.room_temp if room else None

    @property
    def native_target_temperature(self) -> float | None:
        room = self._room_snap()
        return room.target_temp if room else None

    @property
    def preset_mode(self) -> str:
        room = self._room_snap()
        if room and room.override_active:
            return CLIMATE_PRESET_OVERRIDE
        return CLIMATE_PRESET_SCHEDULE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        room = self._room_snap()
        if room is None:
            return {}
        return {
            "trv_temperature": room.trv_temp,
            "compensation_bias": room.compensation_bias,
            "compensated_setpoint": room.compensated_setpoint,
            "last_sent_setpoint": room.last_sent_setpoint,
            "sensor_fallback": room.sensor_fallback,
            "trv_off_by_user": room.trv_off_by_user,
            "override_active": room.override_active,
            "override_expires_at": (
                room.override_expires_at.isoformat() if room.override_expires_at else None
            ),
            "nominal_watts": room.nominal_watts,
        }

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_set_room_override(self._room_id, ScheduleMode.OFF, None)
        elif hvac_mode == HVACMode.HEAT:
            room = self._room_snap()
            fallback_target = (
                room.target_temp
                if room and room.target_temp is not None
                else (
                    self.coordinator.last_snapshot.general_target
                    if self.coordinator.last_snapshot
                    and self.coordinator.last_snapshot.general_target is not None
                    else 19.0
                )
            )
            await self.coordinator.async_set_room_override(
                self._room_id, ScheduleMode.HEAT, fallback_target
            )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            await self.coordinator.async_set_room_override(
                self._room_id, ScheduleMode.HEAT, float(temp)
            )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == CLIMATE_PRESET_SCHEDULE:
            await self.coordinator.async_resume_room(self._room_id)
