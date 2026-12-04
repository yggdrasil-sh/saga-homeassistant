# Saga für Home Assistant · Saga for Home Assistant

[Deutsch](#deutsch) · [English](#english)

## Deutsch

Diese Integration macht jedes **Saga-Raumdisplay** zu einem `media_player` in Home Assistant. Damit kann **Music Assistant** auf dem
Display abspielen (Anbieter „Home Assistant Media Players“), und Automationen können es wie jeden Lautsprecher steuern. Das Display
bleibt im Gastnetz: Es spricht nur mit Saga, Saga holt den Strom von Home Assistant bzw. von Music Assistant und reicht ihn durch.

### Voraussetzungen

- Saga mit der Raumdisplay-Brücke (Saga-Server ab dem Stand mit Migration 52) und mindestens ein gekoppeltes Raumdisplay mit
  Saga-App ab dem Stand mit „Wiedergabe auf dem Display“.
- In Saga (Einstellungen › Home Assistant): die Home-Assistant-Anbindung des Kontos und, wenn Music Assistant einen eigenen
  Stream-Server hat, die **Music-Assistant-Adresse** (meist `http://<Home-Assistant-Rechner>:8097`). Saga holt Musik nur von diesen beiden Adressen.
- In Saga (Einstellungen › API & Integrationen): ein **API-Token** mit dem Bereich *Raumdisplays als Lautsprecher* (sonst nichts).

### Installation (Marketplace, ab Home Assistant 2026.11)

1. Einstellungen › **Marketplace** › **Add from link** › `yggdrasil-sh/saga-homeassistant` (Typ *Integration*) › Hinzufügen.
2. **Saga** installieren, Home Assistant neu starten.

Vor Home Assistant 2026.11: über HACS › drei Punkte › *Benutzerdefinierte Repositories* › dieses Repository, Typ *Integration*.
3. Einstellungen › Geräte & Dienste › **Integration hinzufügen › Saga**: Saga-Adresse (`https://…`) und Token eintragen.
   `http` nur im eigenen Netz und nur mit dem ausdrücklichen Haken. Beim Einrichten wird die Verbindung getestet.

Manuell: den Ordner `custom_components/saga` nach `<config>/custom_components/saga` kopieren.

### Was entsteht

- Je Display ein `media_player` (Gerät mit dem **Raum als Bereichsvorschlag**, `entity_id` aus dem Namen ohne Bereich davor, z. B. „Küche“ → `media_player.kueche`). **Neue Displays erscheinen von selbst**, ein
  Display, das in Saga entfernt wird, wird „nicht verfügbar“.
- Funktionen: Abspielen (`play_media`, auch `media-source://`), Pause/Weiter, Stopp, Lautstärke, Stumm, Medien durchsuchen.
- Abfrage alle 5 s, solange ein Display spielt, sonst alle 30 s, dazu sofort nach jedem Befehl. Lautstärke-Änderungen werden gesammelt.
- Das Attribut `saga_display` am `media_player` erkennt Saga als „eigenen Lautsprecher“ dieses Displays und gibt ihn ohne Handgriff frei
  (die Sperrregeln von Saga gelten weiter). Das Ducking beim Sprechen macht das Display selbst.
- **Music-Assistant-Spiegel (ab 0.1.1):** Music Assistant spiegelt den Player als eigene Entität (Plattform `music_assistant`, bei dir
  z. B. `media_player.kuche`) zurück nach Home Assistant. Die Integration findet ihn über die Registries (Gerät mit dem Identifier
  `music_assistant` + eigene `entity_id`, oder `unique_id` gleich der eigenen `entity_id`) und nennt ihn im Attribut `saga_ma_spiegel`
  (leer = keiner oder nicht eindeutig); Saga behandelt beide als **ein** Gerät. **Weiter und Zurück** (`NEXT_TRACK`/`PREVIOUS_TRACK`)
  meldet die Entität nur, solange der Spiegel bekannt ist, und reicht sie an ihn weiter (die Warteschlange liegt bei Music Assistant;
  das Display kennt nur einen durchgehenden Strom und würde dabei stoppen). Springen (`SEEK`) gibt es nicht.
- Nachts (22–7 Uhr, Einstellung von Saga) gilt ein Lautstärke-Deckel; die Entität zeigt den Wert, den das Display wirklich hat.

### Music Assistant

Einmal: in Music Assistant unter **Einstellungen › Player-Anbieter › Home Assistant Media Players** aktivieren und die Display-Player
**ankreuzen**. Music Assistant nimmt ein *neues* Display nicht von selbst auf, in Home Assistant erscheint es dagegen automatisch.

### Sicherheit

Das Token liegt nur im Eintrag der Integration, geht nur im `Authorization`-Kopf an Saga (nie in eine Adresse) und steht in keinem
Log; die Diagnose schwärzt Token und Adresse. Das Token kann nur Displays des eigenen Kontos steuern. Hat Saga ein anderes Konto
oder fehlt der Bereich, startet Home Assistant die Anmeldung neu („Neu authentifizieren“).

### Tests

```
pip install pytest-homeassistant-custom-component
pytest                       # Config-Flow und media_player gegen eine Saga-Attrappe
```

`tests/e2e/ha_kette.py` läuft gegen ein echtes Home Assistant (Container) und einen echten Saga-Server (Aufruf im Kopf der Datei).

## English

This integration turns every **Saga room display** into a Home Assistant `media_player`, so **Music Assistant** can play on it
(provider "Home Assistant Media Players") and automations can control it like any speaker. The display stays in the guest network:
it only talks to Saga, and Saga fetches the stream from Home Assistant or Music Assistant and passes it on.

**Requirements:** a Saga server with the room-display bridge and a paired display with the "playback on the display" app version;
in Saga (Settings › Home Assistant) the Home Assistant connection and - if Music Assistant has its own stream server - the *Music
Assistant address* (usually `http://<home-assistant-host>:8097`); in Saga (Settings › API & integrations) an **API token** with the
scope *Room displays as speakers* (nothing else).

**Install (Marketplace, Home Assistant 2026.11 or later):** *Settings › Marketplace › Add from link* ›
`yggdrasil-sh/saga-homeassistant` (type *Integration*) › install **Saga** › restart ›
*Settings › Devices & services › Add integration › Saga* › enter the Saga address (`https://…`) and the token. Plain `http` only on
your own network and only with the explicit checkbox. The connection is tested during setup.
Before Home Assistant 2026.11: add this repository in HACS as a custom repository (type *Integration*).

**What you get:** one `media_player` per display (device with the **room as suggested area**, `entity_id` from the name without the area in front, e.g. "Küche" → `media_player.kueche`); **new displays appear on their own**,
removed ones become unavailable. Play (also `media-source://`), pause/resume, stop, volume, mute, browse media. Polling every 5 s
while a display plays, otherwise every 30 s, plus right after each command; volume changes are bundled. The attribute `saga_display`
tells Saga that this is the display's own speaker so it is released automatically (Saga's block rules still apply). At night
(22:00-07:00, set by Saga) a volume cap applies.

**Music Assistant mirror (0.1.1 and later):** Music Assistant mirrors the player back into Home Assistant as its own entity (platform
`music_assistant`). The integration finds it through the registries and names it in the attribute `saga_ma_spiegel` (empty = none or
ambiguous), so Saga treats both as one device. **Next and previous** are only offered while the mirror is known and are passed on to it
(the queue lives in Music Assistant; the display only knows one continuous stream and would stop). There is no seeking.

**Music Assistant:** once, enable *Settings › Player providers › Home Assistant Media Players* and **tick** the display players;
Music Assistant does not pick up a *new* display by itself (Home Assistant does).

**Security:** the token lives only in the integration's entry, is sent only in the `Authorization` header and appears in no log;
diagnostics redact token and address. It can only control displays of its own Saga account; if it is rejected or the scope is
missing, Home Assistant starts re-authentication.

**Tests:** `pip install pytest-homeassistant-custom-component && pytest`; `tests/e2e/ha_kette.py` runs against a real Home Assistant
container and a real Saga server (see the file header).

## Lizenz · License

AGPL-3.0, wie Saga · as Saga (see `LICENSE`).
