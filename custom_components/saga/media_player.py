"""Ein media_player je Saga-Raumdisplay (neue Displays erscheinen von selbst). Music Assistant nimmt ihn ueber den Anbieter
"Home Assistant Media Players" auf; play_media geht ueber Saga an das Display (Saga holt den Strom nur von Home Assistant oder
von der in Saga eingestellten Music-Assistant-Adresse).

Music Assistant spiegelt den Player zurueck nach Home Assistant (eigene Entitaet der Plattform music_assistant, Geraet mit dem
Identifier ("music_assistant", <entity_id dieser Entitaet>)). Dieser Spiegel traegt die Warteschlange. Die Entitaet kennt ihn
(Attribut saga_ma_spiegel, aus den Registries) und meldet NEXT_TRACK/PREVIOUS_TRACK nur, solange er bekannt ist; Weiter und
Zurueck reicht sie an ihn weiter - das Display selbst kennt nur einen durchgehenden Strom und wuerde dabei stoppen."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.network import is_hass_url
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .api import SagaDisplayOffline, SagaError, SagaRejected
from .const import DOMAIN, REFRESH_AFTER_S, VOLUME_DELAY_S
from .coordinator import SagaConfigEntry, SagaCoordinator

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

FEATURES = (
    MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.BROWSE_MEDIA
)
QUEUE_FEATURES = MediaPlayerEntityFeature.NEXT_TRACK | MediaPlayerEntityFeature.PREVIOUS_TRACK
MA_DOMAIN = "music_assistant"
STATES = {
    "idle": MediaPlayerState.IDLE,
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    "off": MediaPlayerState.OFF,
}
METADATA_TEXT = {"title": 200, "artist": 200, "album": 200, "imageUrl": 500}
_UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def object_id(name: str) -> str | None:
    """Name des Displays -> Vorschlag fuer die entity_id (Küche -> kueche). Ohne Vorschlag setzt Home Assistant ab 2026.12 den
    Bereich vor den Geraetenamen (media_player.kuche_kuche) und macht aus ü ein u. Gilt nur beim ersten Anlegen; danach bleibt die
    entity_id, auch wenn das Display umbenannt wird. Doppelte Namen bekommen von Home Assistant _2, _3 ..."""
    s = slugify((name or "").translate(_UMLAUTE))
    return s if s and s != "unknown" else None


async def async_setup_entry(hass: HomeAssistant, entry: SagaConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    known: set[int] = set()

    @callback
    def _add_new() -> None:
        """Bei jeder Abfrage: Displays, die es noch nicht gibt, als neue Entitaeten anlegen (ohne Neustart)."""
        new = [i for i in (coordinator.data or {}) if i not in known]
        if new:
            known.update(new)
            async_add_entities(SagaMediaPlayer(coordinator, entry, i) for i in new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def clean_metadata(raw: Any) -> dict[str, Any]:
    """extra.metadata von Music Assistant -> nur die Felder, die Saga kennt (title, artist, album, duration, imageUrl)."""
    out: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for k, n in METADATA_TEXT.items():
        v = raw.get(k)
        if isinstance(v, str) and v:
            out[k] = v[:n]
    d = raw.get("duration")
    if isinstance(d, (int, float)) and not isinstance(d, bool) and 0 < d < 1e7:
        out["duration"] = d
    return out


class SagaMediaPlayer(CoordinatorEntity[SagaCoordinator], MediaPlayerEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = FEATURES
    _attr_media_image_remotely_accessible = False        # HA holt das Cover selbst (Saga ruft die Adresse nie ab)

    def __init__(self, coordinator: SagaCoordinator, entry: SagaConfigEntry, display_id: int) -> None:
        super().__init__(coordinator)
        self._id = display_id
        base = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base}_{display_id}"
        self._opt_volume: float | None = None
        self._opt_until = 0.0
        self._cancel_volume: CALLBACK_TYPE | None = None
        self._cancel_refresh: CALLBACK_TYPE | None = None
        self._mirror: str | None = None                  # entity_id des Music-Assistant-Spiegels (None = keiner oder nicht eindeutig)
        self._forwarding = False                         # Schutz vor einer Schleife: Music Assistant ruft uns beim Weiterreichen zurueck
        d = self._d
        if oid := object_id(d.get("name") or d.get("raum") or ""):
            self.entity_id = f"media_player.{oid}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=d.get("name") or d.get("raum") or f"Display {display_id}",
            manufacturer="Saga", model="Raumdisplay",
            suggested_area=d.get("raum") or None,
        )

    # --- Zustand ---------------------------------------------------------------------------------------------------
    @property
    def _d(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._id) or {}

    @property
    def available(self) -> bool:
        d = self._d
        return bool(d) and d.get("zustand") != "unavailable" and super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # saga_display: Saga erkennt daran den eigenen Lautsprecher eines Displays und gibt ihn ohne Handgriff frei. Nie mass_player_type.
        # saga_ma_spiegel: der Music-Assistant-Spiegel (entity_id), damit Saga beide als ein Geraet behandelt.
        return {"saga_display": self._id, "saga_ma_spiegel": self._mirror or ""}

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        """Weiter/Zurueck nur mit bekanntem Spiegel: nur dann kann die Entitaet sie an die Warteschlange weiterreichen."""
        return FEATURES | QUEUE_FEATURES if self._mirror else FEATURES

    # --- Music-Assistant-Spiegel -----------------------------------------------------------------------------------
    @callback
    def _find_mirror(self) -> str | None:
        """Entitaeten der Plattform music_assistant, deren unique_id unsere entity_id ist oder deren Geraet den Identifier
        ("music_assistant", <unsere entity_id>) hat. Nur bei genau einem Treffer (sonst nicht raten)."""
        if not self.entity_id:
            return None
        ent_reg, dev_reg = er.async_get(self.hass), dr.async_get(self.hass)
        found: set[str] = set()
        if (eid := ent_reg.async_get_entity_id("media_player", MA_DOMAIN, self.entity_id)) and (
            (e := ent_reg.async_get(eid)) is not None and not e.disabled_by
        ):
            found.add(eid)                               # abgeschaltet: wie beim Weg ueber das Geraet kein Spiegel
        if dev := dev_reg.async_get_device(identifiers={(MA_DOMAIN, self.entity_id)}):
            found.update(e.entity_id for e in er.async_entries_for_device(ent_reg, dev.id)
                         if e.platform == MA_DOMAIN and e.domain == "media_player" and not e.disabled_by)
        found.discard(self.entity_id)
        return next(iter(found)) if len(found) == 1 else None

    @callback
    def _update_mirror(self, _event: Any = None) -> None:
        mirror = self._find_mirror()
        if mirror != self._mirror:
            self._mirror = mirror
            if self.hass is not None and self.entity_id:
                self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._mirror = self._find_mirror()
        # Music Assistant legt den Spiegel an, benennt ihn um oder loescht ihn: Registry-Ereignisse und jede Abfrage pruefen es neu
        self.async_on_remove(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._update_mirror))
        self.async_on_remove(self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._update_mirror))

    @property
    def state(self) -> MediaPlayerState | None:
        return STATES.get(self._d.get("zustand"))

    @property
    def volume_level(self) -> float | None:
        if self._opt_volume is not None and dt_util.utcnow().timestamp() < self._opt_until:
            return self._opt_volume
        v = self._d.get("lautstaerke")
        return float(v) if isinstance(v, (int, float)) else None

    @property
    def is_volume_muted(self) -> bool | None:
        return bool(self._d.get("stumm"))

    @property
    def media_content_id(self) -> str | None:
        return self._d.get("medien") or None

    @property
    def media_content_type(self) -> MediaType | None:
        return MediaType.MUSIC if self._d.get("medien") else None

    @property
    def media_title(self) -> str | None:
        return self._d.get("titel") or None

    @property
    def media_artist(self) -> str | None:
        return self._d.get("kuenstler") or None

    @property
    def media_album_name(self) -> str | None:
        return self._d.get("album") or None

    @property
    def media_duration(self) -> int | None:
        v = self._d.get("dauer")
        return int(v) if isinstance(v, (int, float)) and v > 0 else None

    @property
    def media_position(self) -> int | None:
        v = self._d.get("position")
        return int(v) if isinstance(v, (int, float)) and v >= 0 else None

    @property
    def media_position_updated_at(self) -> datetime | None:
        v = self._d.get("position_aktualisiert")
        return dt_util.utc_from_timestamp(v) if isinstance(v, (int, float)) and self.media_position is not None else None

    @property
    def media_image_url(self) -> str | None:
        return self._d.get("bild") or None

    @callback
    def _handle_coordinator_update(self) -> None:
        self._mirror = self._find_mirror()
        if self._opt_volume is not None:
            v = self._d.get("lautstaerke")
            if self._cancel_volume is None and (not isinstance(v, (int, float)) or abs(v - self._opt_volume) < 0.03 or
                                                dt_util.utcnow().timestamp() >= self._opt_until):
                self._opt_volume = None                 # Saga hat den Wert (ggf. gekappt) uebernommen: ab jetzt gilt dessen Antwort
        super()._handle_coordinator_update()

    async def async_will_remove_from_hass(self) -> None:
        for c in (self._cancel_volume, self._cancel_refresh):
            if c is not None:
                c()
        self._cancel_volume = self._cancel_refresh = None

    # --- Befehle ---------------------------------------------------------------------------------------------------
    async def _send(self, body: dict[str, Any]) -> None:
        try:
            await self.coordinator.api.command(self._id, body)
        except SagaDisplayOffline:
            self.coordinator.mark_unavailable(self._id)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="display_offline") from None
        except SagaRejected as ex:
            _LOGGER.debug("Saga lehnt den Befehl ab: %s", ex)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="command_rejected",
                                     translation_placeholders={"code": ex.code or str(ex.status)}) from None
        except SagaError:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="saga_unreachable") from None

    async def _after_command(self) -> None:
        """Zustand sofort neu holen und einmal nach kurzer Zeit (das Display meldet seinen neuen Zustand erst etwas spaeter)."""
        await self.coordinator.async_refresh()
        if self._cancel_refresh is not None:
            self._cancel_refresh()

        async def _later(_now: datetime) -> None:
            self._cancel_refresh = None
            await self.coordinator.async_refresh()

        self._cancel_refresh = async_call_later(self.hass, REFRESH_AFTER_S, _later)

    async def async_media_play(self) -> None:
        await self._send({"befehl": "play"})
        await self._after_command()

    async def async_media_pause(self) -> None:
        await self._send({"befehl": "pause"})
        await self._after_command()

    async def async_media_stop(self) -> None:
        await self._send({"befehl": "stop"})
        await self._after_command()

    async def _forward(self, service: str) -> None:
        """Weiter/Zurueck an die Warteschlange (den Spiegel) reichen - nie an den Strom des Displays. Ohne Spiegel passiert nichts am
        Display (der Strom laeuft weiter) und der Aufrufer bekommt einen Fehler. Ruft Music Assistant uns beim Weiterreichen
        selbst wieder an, wird das ignoriert (sonst Schleife)."""
        if self._forwarding:
            return
        mirror = self._find_mirror()
        if mirror is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_queue")
        self._forwarding = True
        try:
            await self.hass.services.async_call("media_player", service, {"entity_id": mirror}, blocking=True)
        finally:
            self._forwarding = False

    async def async_media_next_track(self) -> None:
        await self._forward("media_next_track")

    async def async_media_previous_track(self) -> None:
        await self._forward("media_previous_track")

    async def async_mute_volume(self, mute: bool) -> None:
        await self._send({"befehl": "volume_mute", "muted": bool(mute)})
        await self._after_command()

    async def async_set_volume_level(self, volume: float) -> None:
        """Regler: sofort anzeigen, Aenderungen sammeln und nur den letzten Wert senden."""
        self._opt_volume = max(0.0, min(1.0, float(volume)))
        self._opt_until = dt_util.utcnow().timestamp() + 10
        self.async_write_ha_state()
        if self._cancel_volume is not None:
            self._cancel_volume()

        async def _go(_now: datetime) -> None:
            self._cancel_volume = None
            try:
                await self._send({"befehl": "volume_set", "level": self._opt_volume})
                self._opt_until = dt_util.utcnow().timestamp() + 4       # das Display braucht einen Moment, bis es den Wert meldet
            except HomeAssistantError:
                self._opt_volume = None
                self.async_write_ha_state()
                return                                  # kein Fehler nach oben: der Aufruf ist laengst zurueckgekehrt
            await self._after_command()

        self._cancel_volume = async_call_later(self.hass, VOLUME_DELAY_S, _go)

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        """Music Assistant ruft play_media mit der Adresse seines Stroms (media_content_id), media_content_type "music",
        enqueue "replace" und extra.metadata (title, artist, album, images, imageUrl, duration). media-source:// wird aufgeloest."""
        extra = kwargs.get("extra")
        metadata = clean_metadata(extra.get("metadata") if isinstance(extra, dict) else None)
        if media_source.is_media_source_id(media_id):
            sourced = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            media_id = sourced.url
            media_type = sourced.mime_type or media_type
        url = self._for_saga(async_process_play_media_url(self.hass, media_id, allow_relative_url=True))
        body: dict[str, Any] = {"befehl": "play_media", "url": url, "media_type": str(getattr(media_type, "value", media_type))[:40]}
        if metadata:
            body["metadata"] = metadata
        await self._send(body)
        await self._after_command()

    def _for_saga(self, url: str) -> str:
        """Adresse von Home Assistant selbst als Pfad senden: Saga loest ihn gegen die HA-Adresse im Konto auf (Saga erreicht HA
        evtl. unter einem anderen Namen als wir uns selbst nennen). Alles andere (Music Assistant) bleibt absolut."""
        if url.startswith("/") and not url.startswith("//"):
            return url
        try:
            if is_hass_url(self.hass, url):
                p = urlsplit(url)
                return p.path + (("?" + p.query) if p.query else "")
        except Exception:  # noqa: BLE001 - keine HA-Adresse bekannt: absolut lassen
            pass
        return url

    async def async_browse_media(self, media_content_type: MediaType | str | None = None,
                                 media_content_id: str | None = None) -> BrowseMedia:
        return await media_source.async_browse_media(
            self.hass, media_content_id, content_filter=lambda item: item.media_content_type.startswith("audio/"))
