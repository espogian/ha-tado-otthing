"""Persistent storage wrapper for Tado OTthing Heating Controller."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORAGE_VERSION


class TadoOTthingStore:
    """Versioned JSON storage for runtime parameters, overrides, and safety states."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}.{entry_id}",
        )

    async def async_load(self) -> dict[str, Any]:
        """Load persisted data, returning an empty dict if none exists."""
        data = await self._store.async_load()
        return data if isinstance(data, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        """Persist data atomically."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Remove stored data when the config entry is deleted."""
        await self._store.async_remove()
