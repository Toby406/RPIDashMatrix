"""Home Assistant integration for the RPI Dash Matrix."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RpiDashMatrixApi
from .const import CONF_TOKEN, DOMAIN
from .coordinator import RpiDashMatrixCoordinator

PLATFORMS: list[Platform] = [Platform.LIGHT, Platform.SELECT]


@dataclass
class RpiDashMatrixData:
    """Runtime data for a configured dashboard."""

    api: RpiDashMatrixApi
    coordinator: RpiDashMatrixCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the dashboard from a config entry."""
    api = RpiDashMatrixApi(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data.get(CONF_TOKEN),
    )
    coordinator = RpiDashMatrixCoordinator(hass, api)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = RpiDashMatrixData(api=api, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
