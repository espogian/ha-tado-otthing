"""Config flow and options flow for Tado OTthing Heating Controller."""

from __future__ import annotations

import re
from datetime import time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)

from .const import (
    CONF_AUTO_MANAGE_BYPASS,
    CONF_AWAY_DELAY_MINUTES,
    CONF_AWAY_MODE,
    CONF_AWAY_TEMPERATURE,
    CONF_BYPASS_SWITCH,
    CONF_CENTRAL_THERMOSTAT,
    CONF_CH_CLIMATE,
    CONF_FAULT_SENSOR,
    CONF_FLAME_SENSOR,
    CONF_NAME,
    CONF_NOMINAL_WATTS,
    CONF_PRESENCE_ENTITY,
    CONF_ROOM_ID,
    CONF_ROOM_NAME,
    CONF_ROOMS,
    CONF_SCHEDULE_PRESET,
    CONF_SENSOR_ENTITY,
    CONF_TRV_ENTITY,
    CONF_TUNING,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_AWAY_MODE,
    DEFAULT_AWAY_TEMPERATURE,
    DEFAULT_CH_ENABLE_HVAC_MODE,
    DEFAULT_CH_OFF_DELAY_S,
    DEFAULT_CH_ON_DELAY_S,
    DEFAULT_COMPENSATION_INTERVAL_S,
    DEFAULT_DEMAND_OFF_DELTA,
    DEFAULT_DEMAND_ON_DELTA,
    DEFAULT_KNOB_DEBOUNCE_S,
    DEFAULT_NAME,
    DEFAULT_SENSOR_STALE_TIMEOUT_S,
    DEFAULT_TARGET_MAX,
    DEFAULT_TARGET_MIN,
    DEFAULT_TRV_HEATING_BOOST,
    DEFAULT_TRV_IDLE_SETBACK,
    DOMAIN,
    PRESET_TWO_SLOT_DAILY,
    PRESET_WEEKDAY_WEEKEND,
)
from .models import AwayMode, ScheduleEntry, ScheduleMode
from .schedule import (
    default_two_slot_schedule,
    format_entry_label,
    format_schedule_summary,
    validate_schedule,
    weekday_weekend_preset,
)

_DAY_OPTIONS = [
    SelectOptionDict(value="0", label="Monday"),
    SelectOptionDict(value="1", label="Tuesday"),
    SelectOptionDict(value="2", label="Wednesday"),
    SelectOptionDict(value="3", label="Thursday"),
    SelectOptionDict(value="4", label="Friday"),
    SelectOptionDict(value="5", label="Saturday"),
    SelectOptionDict(value="6", label="Sunday"),
]


def _slugify_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "item"


def _gateway_schema(defaults: dict[str, Any], include_setup_fields: bool = False) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if include_setup_fields:
        fields[vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, DEFAULT_NAME))] = (
            TextSelector()
        )
    fields[vol.Required(CONF_CH_CLIMATE, default=defaults.get(CONF_CH_CLIMATE))] = EntitySelector(
        EntitySelectorConfig(domain="climate")
    )
    fields[vol.Optional(CONF_BYPASS_SWITCH, default=defaults.get(CONF_BYPASS_SWITCH))] = (
        EntitySelector(EntitySelectorConfig(domain="switch"))
    )
    fields[
        vol.Optional(
            CONF_AUTO_MANAGE_BYPASS,
            default=defaults.get(CONF_AUTO_MANAGE_BYPASS, True),
        )
    ] = BooleanSelector()
    fields[vol.Optional(CONF_FAULT_SENSOR, default=defaults.get(CONF_FAULT_SENSOR))] = (
        EntitySelector(EntitySelectorConfig(domain="binary_sensor"))
    )
    fields[vol.Optional(CONF_FLAME_SENSOR, default=defaults.get(CONF_FLAME_SENSOR))] = (
        EntitySelector(EntitySelectorConfig(domain="binary_sensor"))
    )
    fields[vol.Optional(CONF_CENTRAL_THERMOSTAT, default=defaults.get(CONF_CENTRAL_THERMOSTAT))] = (
        EntitySelector(EntitySelectorConfig(domain="climate"))
    )
    if include_setup_fields:
        fields[
            vol.Required(
                CONF_SCHEDULE_PRESET,
                default=defaults.get(CONF_SCHEDULE_PRESET, PRESET_TWO_SLOT_DAILY),
            )
        ] = SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=PRESET_TWO_SLOT_DAILY, label="Two-slot daily"),
                    SelectOptionDict(value=PRESET_WEEKDAY_WEEKEND, label="Weekday / Weekend"),
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
    return vol.Schema(fields)


def _room_schema(defaults: dict[str, Any], include_add_another: bool = False) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(CONF_ROOM_NAME, default=defaults.get(CONF_ROOM_NAME, "")): TextSelector(),
        vol.Required(CONF_TRV_ENTITY, default=defaults.get(CONF_TRV_ENTITY)): EntitySelector(
            EntitySelectorConfig(domain="climate")
        ),
        vol.Optional(CONF_SENSOR_ENTITY, default=defaults.get(CONF_SENSOR_ENTITY)): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Required(
            CONF_NOMINAL_WATTS,
            default=defaults.get(CONF_NOMINAL_WATTS, 1000),
        ): NumberSelector(
            NumberSelectorConfig(
                min=50, max=20000, step=10, unit_of_measurement="W", mode=NumberSelectorMode.BOX
            )
        ),
    }
    if include_add_another:
        fields[vol.Optional("add_another", default=False)] = BooleanSelector()
    return vol.Schema(fields)


def _schedule_entry_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional("label", default=defaults.get("label", "")): TextSelector(),
            vol.Required(
                "days",
                default=defaults.get("days", ["0", "1", "2", "3", "4", "5", "6"]),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=_DAY_OPTIONS,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                "start_time",
                default=defaults.get("start_time", "06:00:00"),
            ): TimeSelector(),
            vol.Required(
                "mode",
                default=defaults.get("mode", ScheduleMode.HEAT.value),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=ScheduleMode.HEAT.value, label="Heat"),
                        SelectOptionDict(value=ScheduleMode.OFF.value, label="Off"),
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                "target_temp",
                default=defaults.get("target_temp", 19.0),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=DEFAULT_TARGET_MIN,
                    max=DEFAULT_TARGET_MAX,
                    step=0.5,
                    unit_of_measurement="°C",
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
    )


class TadoOTthingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup of Tado OTthing Heating Controller."""

    VERSION = 1

    def __init__(self) -> None:
        self._base_data: dict[str, Any] = {}
        self._rooms: list[dict[str, Any]] = []

    @staticmethod
    @callback
    def async_get_options_flow(_config_entry: Any) -> OptionsFlow:
        """Return the options flow handler."""
        return TadoOTthingOptionsFlow()

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Configure gateway entities and initial schedule preset."""
        if user_input is not None:
            self._base_data = {
                CONF_NAME: user_input[CONF_NAME].strip(),
                CONF_CH_CLIMATE: user_input[CONF_CH_CLIMATE],
                CONF_BYPASS_SWITCH: user_input.get(CONF_BYPASS_SWITCH) or None,
                CONF_AUTO_MANAGE_BYPASS: bool(user_input.get(CONF_AUTO_MANAGE_BYPASS, True)),
                CONF_FAULT_SENSOR: user_input.get(CONF_FAULT_SENSOR) or None,
                CONF_FLAME_SENSOR: user_input.get(CONF_FLAME_SENSOR) or None,
                CONF_CENTRAL_THERMOSTAT: user_input.get(CONF_CENTRAL_THERMOSTAT) or None,
                CONF_SCHEDULE_PRESET: user_input.get(CONF_SCHEDULE_PRESET, PRESET_TWO_SLOT_DAILY),
            }
            return await self.async_step_add_room()

        return self.async_show_form(
            step_id="user",
            data_schema=_gateway_schema({}, include_setup_fields=True),
        )

    async def async_step_add_room(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Add one or more rooms to the controller."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_ROOM_NAME].strip()
            room_id = _slugify_id(name)
            trv_entity = user_input[CONF_TRV_ENTITY]
            watts = float(user_input[CONF_NOMINAL_WATTS])

            if watts <= 0:
                errors[CONF_NOMINAL_WATTS] = "invalid_watts"
            elif any(r[CONF_ROOM_ID] == room_id for r in self._rooms):
                errors[CONF_ROOM_NAME] = "duplicate_room"
            elif any(r[CONF_TRV_ENTITY] == trv_entity for r in self._rooms):
                errors[CONF_TRV_ENTITY] = "duplicate_trv"
            else:
                self._rooms.append(
                    {
                        CONF_ROOM_ID: room_id,
                        CONF_ROOM_NAME: name,
                        CONF_TRV_ENTITY: trv_entity,
                        CONF_SENSOR_ENTITY: user_input.get(CONF_SENSOR_ENTITY) or None,
                        CONF_NOMINAL_WATTS: watts,
                    }
                )
                if user_input.get("add_another"):
                    return await self.async_step_add_room()

                data = {**self._base_data, CONF_ROOMS: self._rooms}
                return self.async_create_entry(
                    title=self._base_data[CONF_NAME],
                    data=data,
                )

        return self.async_show_form(
            step_id="add_room",
            data_schema=_room_schema(user_input or {}, include_add_another=True),
            errors=errors,
            description_placeholders={"room_count": str(len(self._rooms))},
        )


class TadoOTthingOptionsFlow(OptionsFlow):
    """Handle options management for gateway, rooms, schedule, and tuning."""

    def __init__(self) -> None:
        self._selected_room_id: str | None = None
        self._selected_entry_id: str | None = None

    def _merged(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    def _coordinator(self) -> Any:
        return getattr(self.config_entry, "runtime_data", None)

    def _update_options(self, updates: dict[str, Any]) -> ConfigFlowResult:
        new_options = {**self.config_entry.options, **updates}
        return self.async_create_entry(title="", data=new_options)

    async def async_step_init(
        self,
        _user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the options root menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "gateway",
                "presence",
                "add_room",
                "edit_room",
                "remove_room",
                "schedule_menu",
                "tuning",
            ],
        )

    async def async_step_presence(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Configure optional presence entity and Away mode behavior."""
        merged = self._merged()
        coordinator = self._coordinator()
        current_temp = (
            coordinator.engine.params.away_temperature
            if coordinator is not None
            else float(merged.get(CONF_AWAY_TEMPERATURE, DEFAULT_AWAY_TEMPERATURE))
        )

        if user_input is not None:
            away_temp = float(user_input[CONF_AWAY_TEMPERATURE])
            if coordinator is not None:
                await coordinator.async_set_away_temperature(away_temp)
            return self._update_options(
                {
                    CONF_PRESENCE_ENTITY: user_input.get(CONF_PRESENCE_ENTITY) or None,
                    CONF_AWAY_MODE: str(user_input[CONF_AWAY_MODE]),
                    CONF_AWAY_TEMPERATURE: away_temp,
                    CONF_AWAY_DELAY_MINUTES: int(user_input[CONF_AWAY_DELAY_MINUTES]),
                }
            )

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_PRESENCE_ENTITY,
                    description={"suggested_value": merged.get(CONF_PRESENCE_ENTITY)},
                ): EntitySelector(
                    EntitySelectorConfig(
                        domain=["zone", "binary_sensor", "input_boolean", "person"]
                    )
                ),
                vol.Required(
                    CONF_AWAY_MODE,
                    default=merged.get(CONF_AWAY_MODE, DEFAULT_AWAY_MODE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=AwayMode.OFF.value, label="Turn heating off"),
                            SelectOptionDict(value=AwayMode.ECO.value, label="Eco temperature"),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_AWAY_TEMPERATURE,
                    default=current_temp,
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=DEFAULT_TARGET_MIN,
                        max=DEFAULT_TARGET_MAX,
                        step=0.5,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_AWAY_DELAY_MINUTES,
                    default=int(merged.get(CONF_AWAY_DELAY_MINUTES, DEFAULT_AWAY_DELAY_MINUTES)),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=120,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="presence", data_schema=schema)

    async def async_step_gateway(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit gateway and optional central thermostat entities."""
        if user_input is not None:
            return self._update_options(
                {
                    CONF_CH_CLIMATE: user_input[CONF_CH_CLIMATE],
                    CONF_BYPASS_SWITCH: user_input.get(CONF_BYPASS_SWITCH) or None,
                    CONF_AUTO_MANAGE_BYPASS: bool(user_input.get(CONF_AUTO_MANAGE_BYPASS, True)),
                    CONF_FAULT_SENSOR: user_input.get(CONF_FAULT_SENSOR) or None,
                    CONF_FLAME_SENSOR: user_input.get(CONF_FLAME_SENSOR) or None,
                    CONF_CENTRAL_THERMOSTAT: user_input.get(CONF_CENTRAL_THERMOSTAT) or None,
                }
            )
        return self.async_show_form(
            step_id="gateway",
            data_schema=_gateway_schema(self._merged(), include_setup_fields=False),
        )

    async def async_step_add_room(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Add a room to an existing controller entry."""
        rooms: list[dict[str, Any]] = list(self._merged().get(CONF_ROOMS, []))
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_ROOM_NAME].strip()
            room_id = _slugify_id(name)
            trv_entity = user_input[CONF_TRV_ENTITY]
            watts = float(user_input[CONF_NOMINAL_WATTS])
            if watts <= 0:
                errors[CONF_NOMINAL_WATTS] = "invalid_watts"
            elif any(r[CONF_ROOM_ID] == room_id for r in rooms):
                errors[CONF_ROOM_NAME] = "duplicate_room"
            elif any(r[CONF_TRV_ENTITY] == trv_entity for r in rooms):
                errors[CONF_TRV_ENTITY] = "duplicate_trv"
            else:
                rooms.append(
                    {
                        CONF_ROOM_ID: room_id,
                        CONF_ROOM_NAME: name,
                        CONF_TRV_ENTITY: trv_entity,
                        CONF_SENSOR_ENTITY: user_input.get(CONF_SENSOR_ENTITY) or None,
                        CONF_NOMINAL_WATTS: watts,
                    }
                )
                return self._update_options({CONF_ROOMS: rooms})

        return self.async_show_form(
            step_id="add_room",
            data_schema=_room_schema(user_input or {}, include_add_another=False),
            errors=errors,
        )

    async def async_step_edit_room(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose a room to edit."""
        rooms: list[dict[str, Any]] = list(self._merged().get(CONF_ROOMS, []))
        if user_input is not None:
            self._selected_room_id = str(user_input[CONF_ROOM_ID])
            return await self.async_step_edit_room_detail()

        options = [SelectOptionDict(value=r[CONF_ROOM_ID], label=r[CONF_ROOM_NAME]) for r in rooms]
        return self.async_show_form(
            step_id="edit_room",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ROOM_ID): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    async def async_step_edit_room_detail(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit fields of the selected room."""
        rooms: list[dict[str, Any]] = list(self._merged().get(CONF_ROOMS, []))
        current = next((r for r in rooms if r[CONF_ROOM_ID] == self._selected_room_id), None)
        if current is None:
            return self.async_abort(reason="room_not_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            trv_entity = user_input[CONF_TRV_ENTITY]
            watts = float(user_input[CONF_NOMINAL_WATTS])
            if watts <= 0:
                errors[CONF_NOMINAL_WATTS] = "invalid_watts"
            elif any(
                r[CONF_ROOM_ID] != self._selected_room_id and r[CONF_TRV_ENTITY] == trv_entity
                for r in rooms
            ):
                errors[CONF_TRV_ENTITY] = "duplicate_trv"
            else:
                updated = [
                    {
                        CONF_ROOM_ID: r[CONF_ROOM_ID],
                        CONF_ROOM_NAME: user_input[CONF_ROOM_NAME].strip(),
                        CONF_TRV_ENTITY: trv_entity,
                        CONF_SENSOR_ENTITY: user_input.get(CONF_SENSOR_ENTITY) or None,
                        CONF_NOMINAL_WATTS: watts,
                    }
                    if r[CONF_ROOM_ID] == self._selected_room_id
                    else r
                    for r in rooms
                ]
                return self._update_options({CONF_ROOMS: updated})

        return self.async_show_form(
            step_id="edit_room_detail",
            data_schema=_room_schema(current, include_add_another=False),
            errors=errors,
        )

    async def async_step_remove_room(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Remove a configured room (keeping at least one)."""
        rooms: list[dict[str, Any]] = list(self._merged().get(CONF_ROOMS, []))
        if len(rooms) <= 1:
            return self.async_abort(reason="cannot_remove_last_room")
        if user_input is not None:
            remove_id = str(user_input[CONF_ROOM_ID])
            remaining = [r for r in rooms if r[CONF_ROOM_ID] != remove_id]
            return self._update_options({CONF_ROOMS: remaining})

        options = [SelectOptionDict(value=r[CONF_ROOM_ID], label=r[CONF_ROOM_NAME]) for r in rooms]
        return self.async_show_form(
            step_id="remove_room",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ROOM_ID): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    async def async_step_schedule_menu(
        self,
        _user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show schedule management menu with a live summary table."""
        coordinator = self._coordinator()
        summary = (
            format_schedule_summary(coordinator.engine.params.schedule)
            if coordinator is not None
            else "Integration is not currently loaded."
        )
        return self.async_show_menu(
            step_id="schedule_menu",
            menu_options=[
                "add_schedule_entry",
                "edit_schedule_entry",
                "remove_schedule_entry",
                "apply_schedule_preset",
            ],
            description_placeholders={"schedule_summary": summary},
        )

    async def async_step_add_schedule_entry(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Add a schedule transition block to the global weekly schedule."""
        errors: dict[str, str] = {}
        coordinator = self._coordinator()
        if user_input is not None and coordinator is not None:
            raw_time = str(user_input["start_time"])
            parts = raw_time.split(":")
            start_time = time(int(parts[0]), int(parts[1]))
            mode = ScheduleMode(str(user_input["mode"]))
            target_temp = (
                float(user_input["target_temp"])
                if mode == ScheduleMode.HEAT and user_input.get("target_temp") is not None
                else None
            )
            label = str(user_input.get("label", "")).strip()
            days = tuple(sorted({int(d) for d in user_input["days"]}))
            entry_id = _slugify_id(label or f"{mode.value}_{start_time.strftime('%H%M')}")
            existing: list[ScheduleEntry] = list(coordinator.engine.params.schedule)
            # Ensure unique ID
            suffix = 1
            base_id = entry_id
            existing_ids = {e.entry_id for e in existing}
            while entry_id in existing_ids:
                suffix += 1
                entry_id = f"{base_id}_{suffix}"

            candidate = [
                *existing,
                ScheduleEntry(
                    entry_id=entry_id,
                    days=days,
                    start_time=start_time,
                    mode=mode,
                    target_temp=target_temp,
                    label=label,
                ),
            ]
            try:
                validate_schedule(candidate, DEFAULT_TARGET_MIN, DEFAULT_TARGET_MAX)
            except ValueError:
                errors["base"] = "invalid_schedule"
            else:
                await coordinator.async_set_schedule(candidate)
                return self.async_abort(reason="schedule_updated")

        return self.async_show_form(
            step_id="add_schedule_entry",
            data_schema=_schedule_entry_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_edit_schedule_entry(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Select an existing schedule transition block to edit."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")
        entries: list[ScheduleEntry] = list(coordinator.engine.params.schedule)
        if user_input is not None:
            self._selected_entry_id = str(user_input["entry_id"])
            return await self.async_step_edit_schedule_entry_detail()

        options = [SelectOptionDict(value=e.entry_id, label=format_entry_label(e)) for e in entries]
        return self.async_show_form(
            step_id="edit_schedule_entry",
            data_schema=vol.Schema(
                {
                    vol.Required("entry_id"): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    async def async_step_edit_schedule_entry_detail(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit the selected global schedule transition block."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")
        entries: list[ScheduleEntry] = list(coordinator.engine.params.schedule)
        current = next((e for e in entries if e.entry_id == self._selected_entry_id), None)
        if current is None:
            return self.async_abort(reason="entry_not_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            raw_time = str(user_input["start_time"])
            parts = raw_time.split(":")
            start_time = time(int(parts[0]), int(parts[1]))
            mode = ScheduleMode(str(user_input["mode"]))
            target_temp = (
                float(user_input["target_temp"])
                if mode == ScheduleMode.HEAT and user_input.get("target_temp") is not None
                else None
            )
            label = str(user_input.get("label", "")).strip()
            days = tuple(sorted({int(d) for d in user_input["days"]}))
            updated_entry = ScheduleEntry(
                entry_id=current.entry_id,
                days=days,
                start_time=start_time,
                mode=mode,
                target_temp=target_temp,
                label=label,
            )
            candidate = [updated_entry if e.entry_id == current.entry_id else e for e in entries]
            try:
                validate_schedule(candidate, DEFAULT_TARGET_MIN, DEFAULT_TARGET_MAX)
            except ValueError:
                errors["base"] = "invalid_schedule"
            else:
                await coordinator.async_set_schedule(candidate)
                return self.async_abort(reason="schedule_updated")

        defaults = user_input or {
            "label": current.label,
            "days": [str(d) for d in current.days],
            "start_time": current.start_time.strftime("%H:%M:%S"),
            "mode": current.mode.value,
            "target_temp": current.target_temp if current.target_temp is not None else 19.0,
        }
        return self.async_show_form(
            step_id="edit_schedule_entry_detail",
            data_schema=_schedule_entry_schema(defaults),
            errors=errors,
        )

    async def async_step_remove_schedule_entry(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Remove an existing schedule transition block."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")
        entries: list[ScheduleEntry] = list(coordinator.engine.params.schedule)
        if len(entries) <= 1:
            return self.async_abort(reason="cannot_remove_last_entry")

        if user_input is not None:
            remove_id = str(user_input["entry_id"])
            remaining = [e for e in entries if e.entry_id != remove_id]
            await coordinator.async_set_schedule(remaining)
            return self.async_abort(reason="schedule_updated")

        options = [SelectOptionDict(value=e.entry_id, label=format_entry_label(e)) for e in entries]
        return self.async_show_form(
            step_id="remove_schedule_entry",
            data_schema=vol.Schema(
                {
                    vol.Required("entry_id"): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    async def async_step_apply_schedule_preset(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Replace the active global schedule with a built-in preset."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")

        if user_input is not None:
            preset = str(user_input[CONF_SCHEDULE_PRESET])
            entries = (
                weekday_weekend_preset()
                if preset == PRESET_WEEKDAY_WEEKEND
                else default_two_slot_schedule()
            )
            await coordinator.async_set_schedule(entries)
            return self.async_abort(reason="schedule_updated")

        return self.async_show_form(
            step_id="apply_schedule_preset",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCHEDULE_PRESET,
                        default=PRESET_TWO_SLOT_DAILY,
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=PRESET_TWO_SLOT_DAILY, label="Two-slot daily"
                                ),
                                SelectOptionDict(
                                    value=PRESET_WEEKDAY_WEEKEND, label="Weekday / Weekend"
                                ),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_tuning(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit advanced timing and control parameters."""
        raw = dict(self._merged().get(CONF_TUNING, {}))
        errors: dict[str, str] = {}
        if user_input is not None:
            demand_on_delta = round(float(user_input["demand_on_delta"]), 2)
            demand_off_delta = round(float(user_input["demand_off_delta"]), 2)
            if demand_on_delta <= demand_off_delta:
                errors["demand_on_delta"] = "invalid_demand_hysteresis"
            else:
                return self._update_options(
                    {
                        CONF_TUNING: {
                            **raw,
                            "demand_on_delta": demand_on_delta,
                            "demand_off_delta": demand_off_delta,
                            "trv_heating_boost": round(float(user_input["trv_heating_boost"]), 2),
                            "trv_idle_setback": round(float(user_input["trv_idle_setback"]), 2),
                            "compensation_interval_s": int(user_input["compensation_interval_s"]),
                            "knob_debounce_s": int(user_input["knob_debounce_s"]),
                            "ch_on_delay_s": int(user_input["ch_on_delay_s"]),
                            "ch_off_delay_s": int(user_input["ch_off_delay_s"]),
                            "sensor_stale_timeout_s": int(user_input["sensor_stale_timeout_s"]),
                            "ch_enable_hvac_mode": str(user_input["ch_enable_hvac_mode"]),
                        }
                    }
                )

        defaults = user_input or raw
        schema = vol.Schema(
            {
                vol.Required(
                    "demand_on_delta",
                    default=defaults.get("demand_on_delta", DEFAULT_DEMAND_ON_DELTA),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0.05,
                        max=2.0,
                        step=0.05,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "demand_off_delta",
                    default=defaults.get("demand_off_delta", DEFAULT_DEMAND_OFF_DELTA),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=-1.0,
                        max=1.5,
                        step=0.05,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "trv_heating_boost",
                    default=defaults.get("trv_heating_boost", DEFAULT_TRV_HEATING_BOOST),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0.0,
                        max=5.0,
                        step=0.5,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "trv_idle_setback",
                    default=defaults.get("trv_idle_setback", DEFAULT_TRV_IDLE_SETBACK),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0.0,
                        max=5.0,
                        step=0.5,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "compensation_interval_s",
                    default=defaults.get(
                        "compensation_interval_s", DEFAULT_COMPENSATION_INTERVAL_S
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=60,
                        max=3600,
                        step=60,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "knob_debounce_s",
                    default=defaults.get("knob_debounce_s", DEFAULT_KNOB_DEBOUNCE_S),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=1, max=30, step=1, unit_of_measurement="s", mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    "ch_on_delay_s",
                    default=defaults.get("ch_on_delay_s", DEFAULT_CH_ON_DELAY_S),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=900,
                        step=10,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "ch_off_delay_s",
                    default=defaults.get("ch_off_delay_s", DEFAULT_CH_OFF_DELAY_S),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=900,
                        step=10,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "sensor_stale_timeout_s",
                    default=defaults.get("sensor_stale_timeout_s", DEFAULT_SENSOR_STALE_TIMEOUT_S),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=86400,
                        step=60,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    "ch_enable_hvac_mode",
                    default=defaults.get("ch_enable_hvac_mode", DEFAULT_CH_ENABLE_HVAC_MODE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value="auto", label="auto"),
                            SelectOptionDict(value="heat", label="heat"),
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="tuning", data_schema=schema, errors=errors)
