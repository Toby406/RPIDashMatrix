"""Config flow for the RPI Dash Matrix integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    RpiDashMatrixApi,
    RpiDashMatrixAuthError,
    RpiDashMatrixConnectionError,
)
from .const import CONF_TOKEN, DEFAULT_PORT, DOMAIN


class RpiDashMatrixConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for RPI Dash Matrix."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the dashboard address and verify it."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            token = (user_input.get(CONF_TOKEN) or "").strip()

            api = RpiDashMatrixApi(
                async_get_clientsession(self.hass), host, port, token
            )
            try:
                await api.get_state()
            except RpiDashMatrixAuthError:
                errors["base"] = "invalid_auth"
            except RpiDashMatrixConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(f"{host}:{port}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="RPI Dash Matrix",
                    data={
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_TOKEN: token,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                    vol.Optional(CONF_TOKEN, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication when the API token changed."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new API token."""
        errors: dict[str, str] = {}
        entry = self._reauth_entry

        if user_input is not None:
            token = (user_input.get(CONF_TOKEN) or "").strip()
            api = RpiDashMatrixApi(
                async_get_clientsession(self.hass),
                entry.data[CONF_HOST],
                entry.data[CONF_PORT],
                token,
            )
            try:
                await api.get_state()
            except RpiDashMatrixAuthError:
                errors["base"] = "invalid_auth"
            except RpiDashMatrixConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"
            else:
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_TOKEN: token}
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Optional(CONF_TOKEN, default=""): str}
            ),
            errors=errors,
        )
