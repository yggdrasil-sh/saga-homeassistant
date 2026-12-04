"""Config-Flow: Adresse + Token, Test-Abruf, https-Zwang, Fehler, doppelte Einrichtung, Reauth, Diagnose ohne Token."""
from __future__ import annotations

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.saga.config_flow import normalize_url
from custom_components.saga.const import CONF_ALLOW_HTTP, CONF_TOKEN, CONF_URL, DOMAIN

from .conftest import LISTE, TOKEN, URL, antworten


async def _start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


@pytest.mark.parametrize("raw,http,soll", [
    ("saga.example.org", False, "https://saga.example.org"),
    (" https://Saga.Example.org/ ", False, "https://saga.example.org"),
    ("https://saga.example.org:8443/sub/", False, "https://saga.example.org:8443/sub"),
    ("http://10.0.0.5:8080", True, "http://10.0.0.5:8080"),
    ("https://[fd00::1]:8443", False, "https://[fd00::1]:8443"),
])
def test_url_normalisieren(raw, http, soll):
    assert normalize_url(raw, http) == soll


@pytest.mark.parametrize("raw,http,fehler", [
    ("", False, "invalid_url"), ("ftp://x.example", False, "invalid_url"), ("https://u:p@saga.example.org", False, "invalid_url"),
    ("https://saga.example.org?x=1", False, "invalid_url"), ("https://saga.example.org#x", False, "invalid_url"),
    ("https://sa ga.example.org", False, "invalid_url"), ("https://", False, "invalid_url"), ("https://a@b@c.example", False, "invalid_url"),
    ("http://saga.example.org", False, "https_required"),
])
def test_url_abgelehnt(raw, http, fehler):
    with pytest.raises(ValueError, match=fehler):
        normalize_url(raw, http)


async def test_einrichten_ok(hass: HomeAssistant, aioclient_mock, liste, enable_custom_integrations):
    antworten(aioclient_mock, liste)
    r = await _start(hass)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: "saga.example.org", CONF_TOKEN: "  " + TOKEN + " "})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN} and r["title"] == "saga.example.org"
    assert TOKEN not in str(r["title"]) and TOKEN not in LISTE
    # der Test-Abruf ging mit dem Token im Kopf an die Liste (nicht in die Adresse)
    method, url, _, headers = aioclient_mock.mock_calls[0]
    assert str(url) == LISTE and headers["Authorization"] == "Bearer " + TOKEN


async def test_http_nur_mit_ausdruecklicher_erlaubnis(hass: HomeAssistant, aioclient_mock, liste):
    aioclient_mock.get("http://10.0.0.5:8080/api/v1/raum/displays", json=liste)
    r = await _start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: "http://10.0.0.5:8080", CONF_TOKEN: TOKEN})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {CONF_URL: "https_required"} and aioclient_mock.call_count == 0
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: "http://10.0.0.5:8080", CONF_TOKEN: TOKEN, CONF_ALLOW_HTTP: True})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"][CONF_URL] == "http://10.0.0.5:8080"


@pytest.mark.parametrize("status,body,fehler", [
    (401, {"code": "unauthorized"}, "invalid_auth"),
    (403, {"code": "insufficient_scope"}, "missing_scope"),
    (403, {"code": "api_disabled"}, "missing_scope"),
    (403, {"code": "raum_nicht_erlaubt"}, "missing_scope"),
    (500, {}, "cannot_connect"), (429, {}, "cannot_connect"),
])
async def test_fehler_vom_server(hass: HomeAssistant, aioclient_mock, liste, status, body, fehler):
    antworten(aioclient_mock, liste, status=status, body=body)
    r = await _start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {"base": fehler}
    assert TOKEN not in str(r)                                    # nie im Formular zurueck


async def test_nicht_erreichbar(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get(LISTE, exc=aiohttp.ClientError("boom"))
    r = await _start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert r["errors"] == {"base": "cannot_connect"}


async def test_doppelt_und_leeres_token(hass: HomeAssistant, aioclient_mock, liste, entry):
    antworten(aioclient_mock, liste)
    entry.add_to_hass(hass)
    r = await _start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"
    r = await _start(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_URL: "https://andere.example.org", CONF_TOKEN: "   "})
    assert r["errors"] == {CONF_TOKEN: "invalid_auth"} and aioclient_mock.call_count == 0


async def test_reauth_erneuert_das_token(hass: HomeAssistant, aioclient_mock, liste, entry):
    antworten(aioclient_mock, liste, status=401, body={"code": "unauthorized"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flows and flows[0]["context"]["source"] == config_entries.SOURCE_REAUTH
    neu = "sga_" + "N" * 43
    antworten(aioclient_mock, liste, status=401, body={"code": "unauthorized"})
    r = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {CONF_TOKEN: neu})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {"base": "invalid_auth"}
    antworten(aioclient_mock, liste)
    r = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {CONF_TOKEN: neu})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_TOKEN] == neu and entry.data[CONF_URL] == URL
    assert entry.state is config_entries.ConfigEntryState.LOADED


async def test_diagnose_schwaerzt_token_und_adresse(hass: HomeAssistant, aioclient_mock, liste, entry, hass_client):
    from custom_components.saga.diagnostics import async_get_config_entry_diagnostics
    antworten(aioclient_mock, liste)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    d = await async_get_config_entry_diagnostics(hass, entry)
    s = str(d)
    assert TOKEN not in s and URL not in s and "saga.example.org" not in s and "**REDACTED**" in s
    assert d["displays"] == [{"id": 7, "zustand": "idle", "online": True, "deckel": None}]
