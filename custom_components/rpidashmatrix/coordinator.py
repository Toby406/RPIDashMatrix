"""State polling for the RPI Dash Matrix integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    RpiDashMatrixApi,
    RpiDashMatrixAuthError,
    RpiDashMatrixConnectionError,
)
from .const import DOMAIN, SCAN_INTERVAL_SECONDS

_LOGGER = logging.getLogger(__name__)


class RpiDashMatrixCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the dashboard's HTTP API for the current state."""

    def __init__(self, hass, api: RpiDashMatrixApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.api = api

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.api.get_state()
        except RpiDashMatrixAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RpiDashMatrixConnectionError as err:
            raise UpdateFailed(str(err)) from err
