"""Gemeinsame Hilfen: Saga-Attrappe ueber aioclient_mock (die Integration nutzt die Sitzung von Home Assistant)."""
from __future__ import annotations

import copy
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.saga.const import CONF_TOKEN, CONF_URL, DOMAIN

URL = "https://saga.example.org"
TOKEN = "sga_" + "T" * 43                     # nur Testwert, kein echtes Token
LISTE = URL + "/api/v1/raum/displays"


def display(did: int = 7, **kw: Any) -> dict[str, Any]:
    d = {"id": did, "name": "Küchendisplay", "raum": "Küche", "zustand": "idle", "lautstaerke": 0.4, "stumm": False,
         "position": None, "position_aktualisiert": None, "dauer": None, "medien": "", "titel": "", "kuenstler": "", "album": "",
         "bild": "", "online": True, "letzter_kontakt": 1796395259.9, "deckel": None}
    d.update(kw)
    return d


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={CONF_URL: URL, CONF_TOKEN: TOKEN}, unique_id=URL, title="saga.example.org")


@pytest.fixture
def liste():
    """Veraenderliche Antwort von GET /api/v1/raum/displays: liste["displays"] = [...]."""
    return {"displays": [display()]}


def antworten(aioclient_mock, liste, status=200, body=None):
    aioclient_mock.clear_requests()
    aioclient_mock.get(LISTE, json=copy.deepcopy(liste) if body is None else body, status=status)
    aioclient_mock.post(f"{LISTE}/7/befehl", json={"ok": True, "n": 1})
