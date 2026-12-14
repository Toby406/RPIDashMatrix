"""Async HTTP client for the RPI Dash Matrix local API."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp


class RpiDashMatrixError(Exception):
    """Base error for the RPI Dash Matrix API."""


class RpiDashMatrixAuthError(RpiDashMatrixError):
    """The API token was rejected."""


class RpiDashMatrixConnectionError(RpiDashMatrixError):
    """The dashboard could not be reached."""


class RpiDashMatrixApi:
    """Small client around the dashboard's HTTP API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        token: str | None = None,
    ) -> None:
        self._session = session
        self._base_url = f"http://{host}:{port}"
        self._headers = {"X-API-Token": token} if token else {}

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                json=payload,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                if response.status == 401:
                    raise RpiDashMatrixAuthError("invalid API token")
                response.raise_for_status()
                return await response.json(content_type=None)
        except aiohttp.ClientResponseError as err:
            if err.status == 401:
                raise RpiDashMatrixAuthError("invalid API token") from err
            raise RpiDashMatrixConnectionError(str(err)) from err
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise RpiDashMatrixConnectionError(str(err)) from err

    async def get_state(self) -> dict[str, Any]:
        """Return the current display state."""
        return await self._request("GET", "/api/state")

    async def set_display(self, on: bool) -> dict[str, Any]:
        """Turn the panel on or off."""
        return await self._request("POST", "/api/display", {"on": on})

    async def set_brightness(self, brightness: int) -> dict[str, Any]:
        """Set panel brightness in percent (0-100)."""
        return await self._request(
            "POST", "/api/brightness", {"brightness": brightness}
        )

    async def get_apps(self) -> list[str]:
        """Return the list of available dashboard apps."""
        apps = await self._request("GET", "/api/apps")
        return apps if isinstance(apps, list) else []

    async def set_app(self, app: str) -> dict[str, Any]:
        """Switch the dashboard to the named app."""
        return await self._request("POST", "/api/app", {"app": app})
