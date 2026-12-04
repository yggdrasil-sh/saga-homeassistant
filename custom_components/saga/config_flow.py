"""Einrichtung: Saga-Adresse + API-Token (Bereich raum_medien); Test-Abruf beim Einrichten; Anmeldung erneuern (Reauth)."""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import SagaApi, SagaAuthError, SagaConnectionError, SagaError, SagaScopeError
from .const import CONF_ALLOW_HTTP, CONF_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)

_HOST_RX = re.compile(r"[A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:.]{2,45}\]")


def normalize_url(raw: str, allow_http: bool) -> str:
    """Eingabe -> https://host[:port][/pfad] (ohne Zugangsdaten, Query, Fragment). ValueError("invalid_url" | "https_required")."""
    s = (raw or "").strip()
    if not s or len(s) > 300 or any(ord(c) <= 32 for c in s):
        raise ValueError("invalid_url")
    if "://" not in s:
        s = "https://" + s                                        # ohne Schema: https
    try:
        u = urlsplit(s)
        port = u.port
    except ValueError:
        raise ValueError("invalid_url") from None
    host = u.netloc.rsplit("@", 1)[-1].rsplit(":", 1)[0] if port else u.netloc.rsplit("@", 1)[-1]
    if u.scheme not in ("http", "https") or not u.hostname or u.username is not None or u.password is not None \
            or "@" in u.netloc or u.query or u.fragment or not _HOST_RX.fullmatch(host):
        raise ValueError("invalid_url")
    if u.scheme == "http" and not allow_http:
        raise ValueError("https_required")
    path = u.path.rstrip("/")
    return f"{u.scheme}://{u.netloc.lower()}{path}"


class SagaConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _check(self, url: str, token: str) -> str | None:
        """Test-Abruf -> Fehlerschluessel oder None."""
        try:
            await SagaApi(async_get_clientsession(self.hass), url, token).displays()
        except SagaAuthError:
            return "invalid_auth"
        except SagaScopeError:
            return "missing_scope"
        except SagaConnectionError:
            return "cannot_connect"
        except SagaError:
            return "unknown"
        except Exception:  # noqa: BLE001 - nie die Einrichtung abstuerzen lassen; nichts Geheimes ins Log
            _LOGGER.exception("Unerwarteter Fehler beim Pruefen der Saga-Verbindung")
            return "unknown"
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            try:
                url = normalize_url(user_input[CONF_URL], user_input.get(CONF_ALLOW_HTTP, False))
            except ValueError as ex:
                errors[CONF_URL] = str(ex)
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                if not token:
                    errors[CONF_TOKEN] = "invalid_auth"
                elif (err := await self._check(url, token)) is not None:
                    errors["base"] = err
                else:
                    return self.async_create_entry(
                        title=urlsplit(url).netloc, data={CONF_URL: url, CONF_TOKEN: token})
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_URL, default=(user_input or {}).get(CONF_URL, "")): str,
                vol.Required(CONF_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Optional(CONF_ALLOW_HTTP, default=(user_input or {}).get(CONF_ALLOW_HTTP, False)): bool,
            }),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            if (err := await self._check(entry.data[CONF_URL], token)) is not None:
                errors["base"] = err
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}),
            errors=errors,
        )
