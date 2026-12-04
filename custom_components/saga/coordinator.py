"""Abfrage der Displays: schnell, solange eines spielt, sonst gemuetlich; neue Displays erscheinen von selbst."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import SagaApi, SagaAuthError, SagaConnectionError, SagaError, SagaScopeError
from .const import DOMAIN, SCAN_IDLE, SCAN_PLAYING

_LOGGER = logging.getLogger(__name__)

type SagaConfigEntry = ConfigEntry["SagaCoordinator"]


class SagaCoordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    config_entry: SagaConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SagaConfigEntry, api: SagaApi) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_IDLE)
        self.api = api

    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        try:
            displays = await self.api.displays()
        except (SagaAuthError, SagaScopeError) as ex:
            raise ConfigEntryAuthFailed("auth") from ex            # Token ungueltig oder Bereich fehlt: neu anmelden
        except SagaConnectionError as ex:
            raise UpdateFailed("Saga ist nicht erreichbar") from ex
        except SagaError as ex:
            raise UpdateFailed("Saga hat unerwartet geantwortet") from ex
        data = {d["id"]: d for d in displays}
        playing = any(d.get("zustand") == "playing" for d in data.values())
        self.update_interval = SCAN_PLAYING if playing else SCAN_IDLE
        return data

    def mark_unavailable(self, display_id: int) -> None:
        """Ein Befehl hat gezeigt, dass das Display nicht erreichbar ist: sofort als nicht verfuegbar zeigen."""
        if self.data and display_id in self.data:
            self.data = {**self.data, display_id: {**self.data[display_id], "zustand": "unavailable", "online": False}}
            self.async_update_listeners()
