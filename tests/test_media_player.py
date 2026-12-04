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


# --- Music-Assistant-Spiegel (0.1.1) -----------------------------------------------------------------------------------------
QUEUE = MediaPlayerEntityFeature.NEXT_TRACK | MediaPlayerEntityFeature.PREVIOUS_TRACK
BASIS = (MediaPlayerEntityFeature.PLAY_MEDIA | MediaPlayerEntityFeature.PLAY | MediaPlayerEntityFeature.PAUSE | MediaPlayerEntityFeature.STOP
         | MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.VOLUME_MUTE | MediaPlayerEntityFeature.BROWSE_MEDIA)


def _ma_entry(hass):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    e = MockConfigEntry(domain="music_assistant", data={})
    e.add_to_hass(hass)
    return e


def _spiegel_ueber_geraet(hass, ma, own=E1, object_id="spiegel"):
    """So legt Music Assistant ihn an: Geraet mit dem Identifier ("music_assistant", <unsere entity_id>), Entitaet der Plattform
    music_assistant (die unique_id ist bei MA die Player-ID)."""
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=ma.entry_id, identifiers={("music_assistant", own)}, name="Küche")
    return er.async_get(hass).async_get_or_create("media_player", "music_assistant", "ma-" + object_id, config_entry=ma, device_id=dev.id,
                                                  suggested_object_id=object_id)


def _dienste(hass):
    """Alle media_player-Dienstaufrufe mitschreiben (Ereignis call_service): [(dienst, entity_id)]."""
    got = []

    def _seen(ev):
        if ev.data.get("domain") == "media_player":
            ids = (ev.data.get("service_data") or {}).get("entity_id")
            got.append((ev.data["service"], ids))
    hass.bus.async_listen("call_service", _seen)
    return got


async def test_ohne_spiegel_kein_weiter_zurueck_und_leeres_attribut(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    s = hass.states.get(E1)
    assert s.attributes["saga_ma_spiegel"] == "" and s.attributes["supported_features"] == int(BASIS)
    n = len(posts(aioclient_mock))
    with pytest.raises(HomeAssistantError):                                     # HA lehnt es ab, noch bevor die Entitaet es sieht
        await hass.services.async_call("media_player", "media_next_track", {"entity_id": E1}, blocking=True)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("media_player", "media_previous_track", {"entity_id": E1}, blocking=True)
    assert len(posts(aioclient_mock)) == n                                      # nichts beim Display (kein stop, kein play)


async def test_spiegel_ueber_geraet_wird_erkannt_und_weiter_zurueck_gehen_an_ihn(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    spiegel = _spiegel_ueber_geraet(hass, ma)
    await hass.async_block_till_done()                                          # Registry-Ereignis -> Attribut und Funktionen
    s = hass.states.get(E1)
    assert s.attributes["saga_ma_spiegel"] == spiegel.entity_id
    assert s.attributes["supported_features"] == int(BASIS | QUEUE)
    got = _dienste(hass)
    n = len(posts(aioclient_mock))
    await hass.services.async_call("media_player", "media_next_track", {"entity_id": E1}, blocking=True)
    await hass.services.async_call("media_player", "media_previous_track", {"entity_id": E1}, blocking=True)
    await hass.async_block_till_done()
    assert ("media_next_track", spiegel.entity_id) in got and ("media_previous_track", spiegel.entity_id) in got
    assert len(posts(aioclient_mock)) == n                                      # kein Befehl (stop, play ...) beim Display
    assert not any(c[1] and "/befehl" in str(c[1]) for c in aioclient_mock.mock_calls[n:] if c[0] == "POST")


async def test_spiegel_ueber_unique_id(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    spiegel = er.async_get(hass).async_get_or_create("media_player", "music_assistant", E1, config_entry=ma, suggested_object_id="ohne_geraet")
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["saga_ma_spiegel"] == spiegel.entity_id


async def test_abgeschalteter_spiegel_ist_keiner(hass: HomeAssistant, aioclient_mock, liste, entry):
    """So legt MA ihn wirklich an (unique_id = unsere entity_id UND Geraet mit dem Identifier); vom Nutzer abgeschaltet: kein Spiegel,
    kein Weiter/Zurueck - auf beiden Wegen."""
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    reg = er.async_get(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=ma.entry_id, identifiers={("music_assistant", E1)}, name="Küche")
    sp = reg.async_get_or_create("media_player", "music_assistant", E1, config_entry=ma, device_id=dev.id, suggested_object_id="kuche")
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["saga_ma_spiegel"] == sp.entity_id
    reg.async_update_entity(sp.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    s = hass.states.get(E1)
    assert s.attributes["saga_ma_spiegel"] == "" and s.attributes["supported_features"] == int(BASIS)


async def test_spiegel_umbenannt_geloescht_und_zwei_kandidaten(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    reg = er.async_get(hass)
    sp = _spiegel_ueber_geraet(hass, ma)
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["saga_ma_spiegel"] == sp.entity_id
    # MA benennt den Spiegel um: die neue entity_id gilt sofort, die Funktionen bleiben
    reg.async_update_entity(sp.entity_id, new_entity_id="media_player.kuche")
    await hass.async_block_till_done()
    s = hass.states.get(E1)
    assert s.attributes["saga_ma_spiegel"] == "media_player.kuche" and s.attributes["supported_features"] == int(BASIS | QUEUE)
    got = _dienste(hass)
    await hass.services.async_call("media_player", "media_next_track", {"entity_id": E1}, blocking=True)
    await hass.async_block_till_done()
    assert ("media_next_track", "media_player.kuche") in got
    # zwei Kandidaten (zweite Entitaet ueber die unique_id): nicht raten
    zweiter = reg.async_get_or_create("media_player", "music_assistant", E1, config_entry=ma, suggested_object_id="zweiter")
    await hass.async_block_till_done()
    s = hass.states.get(E1)
    assert zweiter.entity_id != "media_player.kuche"
    assert s.attributes["saga_ma_spiegel"] == "" and s.attributes["supported_features"] == int(BASIS)
    reg.async_remove(zweiter.entity_id)
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["saga_ma_spiegel"] == "media_player.kuche"
    # MA loescht den Spiegel: wieder ohne Weiter/Zurueck
    reg.async_remove("media_player.kuche")
    await hass.async_block_till_done()
    s = hass.states.get(E1)
    assert s.attributes["saga_ma_spiegel"] == "" and s.attributes["supported_features"] == int(BASIS)


async def test_fremde_entitaeten_sind_kein_spiegel(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    reg = er.async_get(hass)
    # anderer MA-Player, eine Entitaet einer anderen Plattform mit gleicher unique_id, abgeschaltete MA-Entitaet
    _spiegel_ueber_geraet(hass, ma, own="media_player.wohnzimmer", object_id="wz")
    reg.async_get_or_create("media_player", "andere_plattform", E1, suggested_object_id="fremd")
    aus = _spiegel_ueber_geraet(hass, ma, object_id="aus")
    reg.async_update_entity(aus.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert hass.states.get(E1).attributes["saga_ma_spiegel"] == ""


async def test_weiterreichen_ohne_spiegel_stoppt_nichts_und_schleife_wird_unterbrochen(hass: HomeAssistant, aioclient_mock, liste, entry):
    await einrichten(hass, aioclient_mock, liste, entry)
    ma = _ma_entry(hass)
    spiegel = _spiegel_ueber_geraet(hass, ma)
    await hass.async_block_till_done()
    ent = hass.data["media_player"].get_entity(E1)
    got = _dienste(hass)
    # Music Assistant ruft uns beim Weiterreichen selbst zurueck: wird ignoriert (sonst Schleife)
    ent._forwarding = True
    await ent.async_media_next_track()
    assert not got
    ent._forwarding = False
    # Spiegel verschwindet, der Aufruf kommt trotzdem an: Fehler, nichts beim Display
    er.async_get(hass).async_remove(spiegel.entity_id)
    ent._mirror = spiegel.entity_id                                             # Zustand von eben (Ereignis noch nicht verarbeitet)
    n = len(posts(aioclient_mock))
    with pytest.raises(HomeAssistantError):
        await ent.async_media_next_track()
    with pytest.raises(HomeAssistantError):
        await ent.async_media_previous_track()
    assert len(posts(aioclient_mock)) == n and not got
