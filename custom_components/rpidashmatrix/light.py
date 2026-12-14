"""Light platform for the RPI Dash Matrix integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ColorMode,
    LightEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import RpiDashMatrixData
from .api import RpiDashMatrixError
from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the light entity."""
    data: RpiDashMatrixData = entry.runtime_data
    async_add_entities([RpiDashMatrixLight(data, entry)])


class RpiDashMatrixLight(CoordinatorEntity, LightEntity):
    """Brightness-only light backed by the dashboard's HTTP API."""

    _attr_has_entity_name = True
    _attr_name = "Display"
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_color_mode = ColorMode.BRIGHTNESS

    def __init__(
        self, data: RpiDashMatrixData, entry: ConfigEntry
    ) -> None:
        super().__init__(data.coordinator)
        self._api = data.api
        self._attr_unique_id = f"{entry.entry_id}_display"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="RPI Dash Matrix",
            manufacturer="RPIDashMatrix",
            model="Raspberry Pi LED matrix dashboard",
            configuration_url=(
                f"http://{entry.data[CONF_HOST]}:{entry.data[CONF_PORT]}/"
            ),
        )

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("on"))

    @property
    def brightness(self) -> int | None:
        value = self.coordinator.data.get("brightness")
        if value is None:
            return None
        return round(int(value) * 255 / 100)

    async def _send(self, coroutine, action: str) -> None:
        try:
            await coroutine
        except RpiDashMatrixError as err:
            raise HomeAssistantError(f"Could not {action}: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if brightness is not None:
            percent = max(1, min(100, round(brightness * 100 / 255)))
            await self._send(self._api.set_brightness(percent), "set brightness")
        else:
            await self._send(self._api.set_display(True), "turn on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send(self._api.set_display(False), "turn off")
