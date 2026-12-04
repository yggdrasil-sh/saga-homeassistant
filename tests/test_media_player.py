"""media_player: Entitaeten je Display (auch spaeter neue), Zustand, play_media (Metadaten, Pfade, media-source), Befehle, Lautstaerke,
offline, Abfrage-Takt, nie das Token im Log."""
from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.components.media_source import PlayMedia
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.saga.const import SCAN_IDLE, SCAN_PLAYING, VOLUME_DELAY_S
from custom_components.saga.media_player import clean_metadata, object_id

from .conftest import LISTE, TOKEN, antworten, display

E1 = "media_player.kuechendisplay"


async def einrichten(hass, aioclient_mock, liste, entry):
    antworten(aioclient_mock, liste)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def posts(aioclient_mock):
    return [c[2] for c in aioclient_mock.mock_calls if c[0] == "POST"]


async def test_entitaet_je_display_mit_raum_und_attribut(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    s = hass.states.get(E1)
    assert s is not None and s.state == "idle"
    assert s.attributes["saga_display"] == 7                                  # daran erkennt Saga den eigenen Lautsprecher
    assert "mass_player_type" not in s.attributes                            # sonst blendet Music Assistant die Entitaet aus
    assert s.attributes["volume_level"] == 0.4 and s.attributes["is_volume_muted"] is False
    want = (MediaPlayerEntityFeature.PLAY_MEDIA | MediaPlayerEntityFeature.PLAY | MediaPlayerEntityFeature.PAUSE | MediaPlayerEntityFeature.STOP
            | MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.VOLUME_MUTE | MediaPlayerEntityFeature.BROWSE_MEDIA)
    assert s.attributes["supported_features"] == int(want)
    ent = er.async_get(hass).async_get(E1)
    assert ent.unique_id == "https://saga.example.org_7"
    dev = dr.async_get(hass).async_get(ent.device_id)
    assert dev.manufacturer == "Saga" and dev.name == "Küchendisplay"
    assert ar.async_get(hass).async_get_area(dev.area_id).name == "Küche"       # suggested_area = wirksamer Raum


def test_object_id_umlaute_ohne_bereich():
    assert object_id("Küche") == "kueche" and object_id("Büro Süd") == "buero_sued" and object_id("Straße") == "strasse"
    assert object_id("") is None and object_id("!!") is None


async def test_entity_id_aus_dem_namen_ohne_bereich(hass: HomeAssistant, aioclient_mock, liste, entry):
    # Display "Küche" im Raum "Küche" (Saga nennt dann nur den Raum): media_player.kueche, nicht kuche oder kuche_kuche (Bereich davor)
    liste["displays"] = [display(7, name="Küche", raum="Küche"), display(8, name="Küche", raum="Küche")]
    await einrichten(hass, aioclient_mock, liste, entry)
    assert hass.states.get("media_player.kueche") is not None
    assert hass.states.get("media_player.kueche_2") is not None              # gleicher Name: Home Assistant zaehlt weiter
    ent = er.async_get(hass).async_get("media_player.kueche")
    assert ar.async_get(hass).async_get_area(dr.async_get(hass).async_get(ent.device_id).area_id).name == "Küche"


async def test_zustand_position_titel_cover(hass: HomeAssistant, aioclient_mock, liste, entry):
    liste["displays"][0].update(zustand="playing", position=12.5, position_aktualisiert=1796395259.9, dauer=200.0, medien="abcdef012345",
                                titel="Der Titel", kuenstler="Die Band", album="Das Album", bild="https://ma.example/cover.jpg", lautstaerke=0.3)
    await einrichten(hass, aioclient_mock, liste, entry)
    s = hass.states.get(E1)
    a = s.attributes
    assert s.state == "playing" and a["media_title"] == "Der Titel" and a["media_artist"] == "Die Band" and a["media_album_name"] == "Das Album"
    assert a["media_duration"] == 200 and a["media_position"] == 12
    assert a["media_position_updated_at"] == dt_util.utc_from_timestamp(1796395259.9)       # MA liest das fuer seine Zaehlung
    assert a["media_content_type"] == "music" and a["media_content_id"] == "abcdef012345" and a["volume_level"] == 0.3
    # Cover: HA holt es selbst (entity_picture ueber den Proxy von HA), Saga ruft die Adresse nie ab
    assert a["entity_picture"].startswith("/api/media_player_proxy/" + E1)


async def _aktualisieren(hass, coordinator):
    await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_neue_displays_erscheinen_von_selbst_entfernte_werden_unavailable(hass: HomeAssistant, aioclient_mock, liste, entry):
    c = await einrichten(hass, aioclient_mock, liste, entry)
    assert hass.states.get("media_player.wohnzimmer") is None
    liste["displays"].append(display(8, name="Wohnzimmer", raum="Wohnzimmer"))
    antworten(aioclient_mock, liste)
    await _aktualisieren(hass, c)                                              # kein Neustart der Integration
    assert hass.states.get("media_player.wohnzimmer").state == "idle"
    assert hass.states.get(E1).state == "idle"
    liste["displays"] = [display(8, name="Wohnzimmer", raum="Wohnzimmer")]     # Display 7 wurde in Saga entfernt
    antworten(aioclient_mock, liste)
    await _aktualisieren(hass, c)
    assert hass.states.get(E1).state == "unavailable" and hass.states.get("media_player.wohnzimmer").state == "idle"
    # nicht erreichbar (kein Kontakt): unavailable
    liste["displays"] = [display(7, zustand="unavailable", online=False)]
    antworten(aioclient_mock, liste)
    await _aktualisieren(hass, c)
    assert hass.states.get(E1).state == "unavailable"


async def test_abfragetakt_5s_beim_spielen_sonst_30s(hass: HomeAssistant, aioclient_mock, liste, entry):
    c = await einrichten(hass, aioclient_mock, liste, entry)
    assert c.update_interval == SCAN_IDLE == timedelta(seconds=30)
    liste["displays"][0]["zustand"] = "playing"
    antworten(aioclient_mock, liste)
    await _aktualisieren(hass, c)
    assert c.update_interval == SCAN_PLAYING == timedelta(seconds=5)
    liste["displays"][0]["zustand"] = "paused"
    antworten(aioclient_mock, liste)
    await _aktualisieren(hass, c)
    assert c.update_interval == SCAN_IDLE


def test_metadaten_nur_bekannte_felder_und_grenzen():
    assert clean_metadata({"title": "T" * 500, "artist": "A", "album": "B", "duration": 215.4, "imageUrl": "https://ma.example/c.jpg",
                           "images": [{"path": "x"}], "extra": "ignoriert"}) == {
        "title": "T" * 200, "artist": "A", "album": "B", "duration": 215.4, "imageUrl": "https://ma.example/c.jpg"}
    assert clean_metadata(None) == {} and clean_metadata("x") == {} and clean_metadata({"title": 5, "duration": True, "artist": ""}) == {}
    assert clean_metadata({"duration": -3}) == {} and clean_metadata({"duration": 1e9}) == {}


async def _play(hass, media_id, **extra):
    data = {"entity_id": E1, "media_content_id": media_id, "media_content_type": "music"}
    data.update(extra)
    await hass.services.async_call("media_player", "play_media", data, blocking=True)


async def test_play_media_von_music_assistant_mit_metadaten(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = "http://10.0.0.5:8097/flow/session/abc.mp3"
    await _play(hass, ma, enqueue="replace", extra={"metadata": {"title": "Titel", "artist": "Band", "album": "Album", "duration": 215,
                                                                 "imageUrl": "https://10.0.0.5:8097/img.jpg", "images": [{"x": 1}]}})
    assert posts(aioclient_mock) == [{"befehl": "play_media", "url": ma, "media_type": "music", "metadata": {
        "title": "Titel", "artist": "Band", "album": "Album", "duration": 215, "imageUrl": "https://10.0.0.5:8097/img.jpg"}}]
    # ohne Metadaten: kein metadata-Feld
    aioclient_mock.clear_requests(); antworten(aioclient_mock, liste)
    await _play(hass, ma)
    assert posts(aioclient_mock) == [{"befehl": "play_media", "url": ma, "media_type": "music"}]


async def test_play_media_pfade_von_home_assistant_relativ(hass: HomeAssistant, aioclient_mock, liste, entry):
    await hass.config.async_update(internal_url="http://ha.local:8123", external_url="https://ha.example.org")
    await einrichten(hass, aioclient_mock, liste, entry)
    # relativer Pfad bleibt Pfad (Saga loest ihn gegen die HA-Adresse im Konto auf), ein absoluter Verweis auf HA selbst wird zum Pfad
    await _play(hass, "/local/x.mp3")
    await _play(hass, "http://ha.local:8123/api/tts_proxy/abc.mp3")
    await _play(hass, "https://ha.example.org/media/local/y.mp3?z=1")
    await _play(hass, "http://nas.local:9000/musik/z.mp3")                    # fremder Host bleibt absolut (Saga prueft ihn)
    urls = [b["url"] for b in posts(aioclient_mock)]
    assert urls[0].startswith("/local/x.mp3") and urls[1].startswith("/api/tts_proxy/abc.mp3") and urls[2].startswith("/media/local/y.mp3")
    assert all(u.startswith("/") for u in urls[:3]) and urls[3] == "http://nas.local:9000/musik/z.mp3"


async def test_play_media_media_source_wird_aufgeloest(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    with patch("homeassistant.components.media_source.async_resolve_media",
               return_value=PlayMedia("/media/local/test.mp3", "audio/mpeg")) as m:
        await _play(hass, "media-source://media_source/local/test.mp3")
    assert m.call_count == 1 and m.call_args.args[1] == "media-source://media_source/local/test.mp3"
    b = posts(aioclient_mock)[-1]
    assert b["befehl"] == "play_media" and b["url"].startswith("/media/local/test.mp3") and b["media_type"] == "audio/mpeg"


async def test_transport_und_stumm(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    for svc, data in (("media_pause", {}), ("media_play", {}), ("media_stop", {}), ("volume_mute", {"is_volume_muted": True})):
        await hass.services.async_call("media_player", svc, dict(data, entity_id=E1), blocking=True)
    assert posts(aioclient_mock) == [{"befehl": "pause"}, {"befehl": "play"}, {"befehl": "stop"}, {"befehl": "volume_mute", "muted": True}]


async def test_lautstaerke_wird_gesammelt_und_nur_der_letzte_wert_gesendet(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    for v in (0.5, 0.6, 0.7, 0.8):
        await hass.services.async_call("media_player", "volume_set", {"entity_id": E1, "volume_level": v}, blocking=True)
    assert hass.states.get(E1).attributes["volume_level"] == 0.8               # sofort sichtbar
    assert posts(aioclient_mock) == []                                         # noch nichts gesendet
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=VOLUME_DELAY_S + 1))
    await hass.async_block_till_done()
    assert posts(aioclient_mock) == [{"befehl": "volume_set", "level": 0.8}]
    # Saga hat gekappt (Ruhezeit): sobald das Display den Wert meldet (spaetestens nach ein paar Sekunden) gilt die Antwort von Saga
    liste["displays"][0].update(lautstaerke=0.25, deckel=0.25)
    antworten(aioclient_mock, liste)
    with patch("custom_components.saga.media_player.dt_util.utcnow", return_value=dt_util.utcnow() + timedelta(seconds=6)):
        await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["volume_level"] == 0.25


async def test_display_offline_ist_ein_sauberer_fehler_ohne_log_flut(hass: HomeAssistant, aioclient_mock, liste, entry, caplog):
    await einrichten(hass, aioclient_mock, liste, entry)
    caplog.clear()
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{LISTE}/7/befehl", status=409, json={"error": "offline", "code": "raum_offline"})
    aioclient_mock.get(LISTE, json={"displays": [display(7, zustand="unavailable", online=False)]})
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(HomeAssistantError, match="nicht erreichbar|not reachable"):
            await _play(hass, "http://10.0.0.5:8097/flow/a.mp3")
    assert hass.states.get(E1).state == "unavailable"                         # sofort, ohne auf die naechste Abfrage zu warten
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith("custom_components.saga")]
    assert TOKEN not in caplog.text


async def test_abgelehnter_befehl_und_saga_weg(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{LISTE}/7/befehl", status=403, json={"code": "raum_url_ziel", "error": "x"})
    with pytest.raises(HomeAssistantError, match="raum_url_ziel"):
        await _play(hass, "http://fremd.example:9/a.mp3")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{LISTE}/7/befehl", status=503, json={})
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("media_player", "media_pause", {"entity_id": E1}, blocking=True)


async def test_abfrage_fehler_macht_nicht_verfuegbar_und_token_steht_nie_im_log(hass: HomeAssistant, aioclient_mock, liste, entry, caplog):
    c = await einrichten(hass, aioclient_mock, liste, entry)
    aioclient_mock.clear_requests()
    aioclient_mock.get(LISTE, status=503, json={})
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(E1).state == "unavailable"
    antworten(aioclient_mock, liste)
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(E1).state == "idle"
    assert TOKEN not in caplog.text


async def test_durchsuchen_nur_audio(hass: HomeAssistant, aioclient_mock, liste, entry, hass_ws_client):
    await einrichten(hass, aioclient_mock, liste, entry)
    seen = {}

    async def fake(hass_, mcid, *, content_filter=None):
        seen["filter"] = content_filter
        return None

    with patch("homeassistant.components.media_source.async_browse_media", fake):
        ent = hass.data["media_player"].get_entity(E1)
        await ent.async_browse_media(None, None)
    f = seen["filter"]
    assert f(type("I", (), {"media_content_type": "audio/mpeg"})()) and not f(type("I", (), {"media_content_type": "video/mp4"})())
