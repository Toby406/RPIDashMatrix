"""Select entity for choosing the active dashboard app."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
    data: RpiDashMatrixData = entry.runtime_data
    async_add_entities([RpiDashMatrixAppSelect(data, entry)])


class RpiDashMatrixAppSelect(CoordinatorEntity, SelectEntity):
    """Select the app currently shown on the matrix."""

    _attr_has_entity_name = True
    _attr_name = "Active app"

    def __init__(self, data: RpiDashMatrixData, entry: ConfigEntry) -> None:
        super().__init__(data.coordinator)
        self._api = data.api
        self._attr_unique_id = f"{entry.entry_id}_active_app"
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
    def options(self) -> list[str]:
        return list(self.coordinator.data.get("apps", []))

    @property
    def current_option(self) -> str | None:
        return self.coordinator.data.get("app_name")

    async def async_select_option(self, option: str) -> None:
        try:
            await self._api.set_app(option)
        except RpiDashMatrixError as err:
            raise HomeAssistantError(f"Could not switch app: {err}") from err
        await self.coordinator.async_request_refresh()
