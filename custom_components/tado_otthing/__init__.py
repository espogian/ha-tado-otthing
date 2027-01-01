"""The Tado OTthing Heating Controller integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .const import DOMAIN, SERVICE_RESUME_SCHEDULE, SERVICE_SET_SCHEDULE
from .models import ScheduleEntry

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall

PLATFORMS: list[str] = [
    "climate",
    "switch",
    "number",
    "button",
    "sensor",
    "binary_sensor",
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Tado OTthing Heating Controller from a config entry."""
    from homeassistant.const import Platform
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers import device_registry as dr

    from .coordinator import TadoOTthingCoordinator

    coordinator = TadoOTthingCoordinator(hass, entry)
    await coordinator.async_start()

    device_registry = dr.async_get(hass)
    controller_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=coordinator.controller_name,
        manufacturer="ha-tado-otthing",
        model="Heating Controller",
    )
    coordinator.controller_device_id = controller_device.id

    entry.runtime_data = coordinator

    platforms = [Platform(p) for p in PLATFORMS]
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    if not hass.services.has_service(DOMAIN, SERVICE_RESUME_SCHEDULE):

        async def _handle_resume_schedule(call: ServiceCall) -> None:
            entry_id = call.data.get("entry_id")
            for cfg_entry in hass.config_entries.async_entries(DOMAIN):
                if entry_id and cfg_entry.entry_id != entry_id:
                    continue
                coord: TadoOTthingCoordinator = cfg_entry.runtime_data
                await coord.async_resume_schedule()

        hass.services.async_register(DOMAIN, SERVICE_RESUME_SCHEDULE, _handle_resume_schedule)

    if not hass.services.has_service(DOMAIN, SERVICE_SET_SCHEDULE):

        async def _handle_set_schedule(call: ServiceCall) -> None:
            entry_id = call.data.get("entry_id")
            raw_entries: Any = call.data.get("entries")
            if not isinstance(raw_entries, list):
                raise ServiceValidationError("'entries' must be a list of schedule entries")
            try:
                entries = [ScheduleEntry.from_dict(item) for item in raw_entries]
            except (KeyError, TypeError, ValueError) as err:
                raise ServiceValidationError(f"Invalid schedule entry: {err}") from err

            targets = [
                cfg_entry
                for cfg_entry in hass.config_entries.async_entries(DOMAIN)
                if not entry_id or cfg_entry.entry_id == entry_id
            ]
            if not targets:
                raise ServiceValidationError("No matching integration entry found")
            for cfg_entry in targets:
                coord: TadoOTthingCoordinator = cfg_entry.runtime_data
                try:
                    await coord.async_set_schedule(entries)
                except ValueError as err:
                    raise ServiceValidationError(str(err)) from err

        hass.services.async_register(DOMAIN, SERVICE_SET_SCHEDULE, _handle_set_schedule)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    from homeassistant.const import Platform

    platforms = [Platform(p) for p in PLATFORMS]
    unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unload_ok:
        coordinator = entry.runtime_data
        await coordinator.async_stop()
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        hass.services.async_remove(DOMAIN, SERVICE_RESUME_SCHEDULE)
        hass.services.async_remove(DOMAIN, SERVICE_SET_SCHEDULE)
    return unload_ok


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
