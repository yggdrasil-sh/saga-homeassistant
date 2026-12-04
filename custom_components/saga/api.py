"""Kleiner Client fuer die Saga-Bruecke (/api/v1/raum/displays). Das Token geht nur in den Authorization-Kopf - nie in eine Adresse,
nie in eine Ausnahme, nie in ein Log."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .const import API_DISPLAYS

TIMEOUT_S = 15


class SagaError(Exception):
    """Basis: etwas an der Verbindung zu Saga ist schiefgegangen (ohne Token und Adresse in der Meldung)."""


class SagaConnectionError(SagaError):
    """Saga nicht erreichbar (Netz, TLS, Zeit, 5xx)."""


class SagaAuthError(SagaError):
    """401: Token unbekannt, widerrufen oder abgelaufen."""


class SagaScopeError(SagaError):
    """403: Dem Token fehlt der Bereich raum_medien, oder Raumdisplays/API sind fuer das Konto nicht freigegeben."""


class SagaDisplayOffline(SagaError):
    """409 raum_offline: das Display meldet sich gerade nicht."""


class SagaRejected(SagaError):
    """Saga lehnt den Befehl ab (400/403 raum_url_ziel/404/429 ...); code ist der Code von Saga."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


class SagaApi:
    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._token = token

    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with self._session.request(
                method, self._url + path, json=body, allow_redirects=False,
                headers={"Authorization": "Bearer " + self._token, "Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
            ) as r:
                status = r.status
                try:
                    data = await r.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    data = {}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as ex:
            raise SagaConnectionError(type(ex).__name__) from None
        data = data if isinstance(data, dict) else {}
        code = data.get("code") if isinstance(data.get("code"), str) else ""
        if 200 <= status < 300:
            return data
        if status == 401:
            raise SagaAuthError
        if status == 409 and code == "raum_offline":
            raise SagaDisplayOffline
        if status == 403 and code in ("insufficient_scope", "api_disabled", "raum_nicht_erlaubt"):
            raise SagaScopeError(code)
        if status >= 500 or 300 <= status < 400 or status == 429:
            raise SagaConnectionError(str(status))
        raise SagaRejected(status, code)

    async def displays(self) -> list[dict[str, Any]]:
        """GET /api/v1/raum/displays -> Liste der Displays dieses Kontos."""
        d = await self._request("GET", API_DISPLAYS)
        lst = d.get("displays")
        return [x for x in lst if isinstance(x, dict) and isinstance(x.get("id"), int)] if isinstance(lst, list) else []

    async def command(self, display_id: int, body: dict[str, Any]) -> dict[str, Any]:
        """POST /api/v1/raum/displays/<id>/befehl."""
        return await self._request("POST", f"{API_DISPLAYS}/{int(display_id)}/befehl", body)
