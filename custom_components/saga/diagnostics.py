"""Diagnose: Zugangsdaten und Adresse geschwaerzt, von den Displays nur Kennungen und Zustaende."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_TOKEN, CONF_URL
from .coordinator import SagaConfigEntry

TO_REDACT = {CONF_TOKEN, CONF_URL, "unique_id", "title"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SagaConfigEntry) -> dict[str, Any]:
    c = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "displays": [{"id": d.get("id"), "zustand": d.get("zustand"), "online": d.get("online"),
                      "deckel": d.get("deckel")} for d in (c.data or {}).values()],
        "update_interval_s": c.update_interval.total_seconds() if c.update_interval else None,
    }
