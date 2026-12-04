"""Ende-zu-Ende gegen ein ECHTES Home Assistant (Container der Testumgebung, tools/testumgebung/ha_test.sh im Saga-Repo) und einen
ECHTEN Saga-Server mit der Bruecke: Integration laden, einrichten (REST-Config-Flow), media_player pro Display, play_media von
"Music Assistant" (Dienstaufruf mit enqueue und extra.metadata) -> Befehl beim Display -> Strom ueber Saga -> Zustand zurueck in HA,
Lautstaerke, Pause, neues Display ohne Neustart. Das Display ist ein Test-Client (Long-Poll und Meldungen mit dem sgr_-Token).

Kein pytest. Lauf auf saga-test im Namensraum eines Saga-Laufs (Datei nach <saga>/tests/ kopieren):
  source /srv/saga-test/env.sh; UMG_PYX=<pylib mit aiohttp> HA_E2E_INTEGRATION=<repo>/custom_components/saga \\
      tools/testumgebung/umgebung.sh lauf server <slot> ha_kette.py
Nichts davon geht ins Netz; HA und Saga lauschen nur auf Loopback im Namensraum."""
import asyncio
import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse

import aiohttp
from aiohttp import web
from itsdangerous import TimestampSigner

import auth
from db import connect
from saga.core import _tok_hash

B = urllib.parse.urlparse(os.environ.get("HK_TEST_BASE", "http://127.0.0.1:8099"))
S = TimestampSigner(os.environ["SESSION_SECRET"])
A = "rha-e2e"
PW = "Ha-E2E-123"
HA_PORT = int(os.environ.get("HA_TEST_PORT", "18123"))
HA = f"http://127.0.0.1:{HA_PORT}"
MA_PORT = int(os.environ.get("HA_E2E_MA", "19882"))
INTEG = os.environ["HA_E2E_INTEGRATION"]
SKRIPT = os.environ.get("HA_TEST_SH", os.path.join(os.getcwd(), "tools", "testumgebung", "ha_test.sh"))
HA_DIR = os.environ.get("HA_TEST_DIR", "/srv/saga-test/state/ha-test-e2e")
TOKEN_DATEI = os.environ.get("HA_TEST_TOKEN", "/srv/saga-test/state/ha-test-e2e.token")
ENV = dict(os.environ, HA_TEST_PORT=str(HA_PORT), HA_TEST_DIR=HA_DIR, HA_TEST_TOKEN=TOKEN_DATEI, HA_TEST_NAME="saga-ha-e2e")
res = []
MP3 = (bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * 60


def ok(n, c, info=None):
    res.append(bool(c))
    print(("OK  " if c else "FAIL"), n + ("" if c or info is None else f" -> {str(info)[:500]}"), flush=True)


def ck(u):
    d = {"uid": u, "name": u, "pwc": time.time() + 5, "lo": secrets.token_hex(6)}
    return S.sign(base64.b64encode(json.dumps(d).encode())).decode()


async def saga(s, m, p, tok=None, body=None, cookie=None):
    h = {"Host": urllib.parse.urlparse(os.environ["BASE_URL"]).netloc}
    if tok:
        h["Authorization"] = "Bearer " + tok
    if cookie:
        h["Cookie"] = "saga=" + ck(cookie)
        h["X-Saga"] = "1"
    async with s.request(m, f"http://{B.hostname}:{B.port}{p}", json=body, headers=h) as r:
        t = await r.text()
        try:
            d = json.loads(t)
        except ValueError:
            d = {}
        return r.status, d


async def ha(s, m, p, body=None):
    tok = open(TOKEN_DATEI).read().strip()
    async with s.request(m, HA + p, json=body, headers={"Authorization": "Bearer " + tok}) as r:
        t = await r.text()
        try:
            return r.status, json.loads(t)
        except ValueError:
            return r.status, t


async def warte(fn, sek=30.0):
    end = time.monotonic() + sek
    while time.monotonic() < end:
        v = fn()
        if asyncio.iscoroutine(v):
            v = await v
        if v:
            return v
        await asyncio.sleep(0.5)
    return None


def sh(*a):
    return subprocess.run(["bash", SKRIPT, *a], env=ENV, capture_output=True, text=True, timeout=300)


async def run():
    from saga import apitok, raum
    htok = apitok.PREFIX + secrets.token_urlsafe(32)
    did, dtok = raum.anlegen(A, "Kueche", "Küche")
    with connect() as c, c:
        c.execute("INSERT INTO api_token (uid, name, hash, prefix, scopes, created, expires) VALUES (?,?,?,?,?,?,?)",
                  (A, "ha-e2e", _tok_hash(htok), htok[:12], json.dumps(["raum_medien"]), time.time(), time.time() + 3600))
    ma_log = []

    async def h_mp3(request):
        ma_log.append((request.path, request.headers.get("Authorization")))
        return web.Response(body=MP3, content_type="audio/mpeg")

    app = web.Application()
    app.router.add_get("/flow/{n}", h_mp3)
    ma = web.AppRunner(app, access_log=None)
    await ma.setup()
    await web.TCPSite(ma, "127.0.0.1", MA_PORT).start()
    ma_url = f"http://127.0.0.1:{MA_PORT}"
    async with aiohttp.ClientSession() as s:
        st, d = await saga(s, "PUT", "/api/settings/ha", body={"ma_url": ma_url}, cookie=A)
        ok("Saga: Music-Assistant-Adresse gesetzt", st == 200 and d.get("ma_url") == ma_url, (st, d))

        # --- Display-Attrappe: haelt den Long-Poll offen und sammelt Befehle ---
        befehle, stop = [], asyncio.Event()

        async def display():
            nach, ep = 0, ""
            while not stop.is_set():
                try:
                    st, d = await saga(s, "GET", f"/api/raum/v1/medien/befehle?nach={nach}&epoche={ep}", dtok)
                except Exception:  # noqa: BLE001
                    await asyncio.sleep(1)
                    continue
                if st != 200:
                    await asyncio.sleep(1)
                    continue
                if d.get("epoche") != ep:
                    ep, nach = d.get("epoche", ""), 0
                for b in d.get("befehle", []):
                    nach = max(nach, b["n"])
                    befehle.append(b)
        t = asyncio.ensure_future(display())

        # --- Home Assistant starten, Integration hineinlegen, neu starten ---
        p = sh("start")
        ok("echtes Home Assistant gestartet", p.returncode == 0, (p.stdout + p.stderr)[-300:])
        if p.returncode != 0:
            stop.set()
            return
        try:
            shutil.rmtree(os.path.join(HA_DIR, "custom_components"), ignore_errors=True)
            shutil.copytree(INTEG, os.path.join(HA_DIR, "custom_components", "saga"), ignore=shutil.ignore_patterns("__pycache__"))
            subprocess.run(["podman", "restart", ENV["HA_TEST_NAME"]], capture_output=True, timeout=120)
            up = await warte(lambda: sh("status").stdout.strip() == "laeuft", 20)
            async def api_da():
                try:
                    st, _ = await ha(s, "GET", "/api/")
                    return st == 200
                except Exception:  # noqa: BLE001
                    return False
            ok("HA nach dem Neustart erreichbar", up and await warte(api_da, 120))

            # --- Einrichten wie im Dialog (REST-Config-Flow) ---
            st, f = await ha(s, "POST", "/api/config/config_entries/flow", {"handler": "saga", "show_advanced_options": False})
            ok("Integration gefunden, Dialog 'user'", st == 200 and f.get("type") == "form" and f.get("step_id") == "user", (st, f))
            st, r = await ha(s, "POST", f"/api/config/config_entries/flow/{f['flow_id']}",
                             {"url": f"http://{B.hostname}:{B.port}", "token": htok, "allow_http": False})
            ok("http ohne Haken wird abgelehnt (https_required)", r.get("type") == "form" and r.get("errors", {}).get("url") == "https_required", r)
            st, r = await ha(s, "POST", f"/api/config/config_entries/flow/{f['flow_id']}",
                             {"url": f"http://{B.hostname}:{B.port}", "token": "sga_" + "x" * 43, "allow_http": True})
            ok("falsches Token -> invalid_auth", r.get("type") == "form" and r.get("errors", {}).get("base") == "invalid_auth", r)
            st, r = await ha(s, "POST", f"/api/config/config_entries/flow/{f['flow_id']}",
                             {"url": f"http://{B.hostname}:{B.port}", "token": htok, "allow_http": True})
            ok("Einrichtung mit dem Token abgeschlossen", r.get("type") == "create_entry" and htok not in json.dumps(r.get("title", "")), r)

            async def eigene():
                st, states = await ha(s, "GET", "/api/states")
                x = [e for e in states if e["entity_id"].startswith("media_player.") and (e.get("attributes") or {}).get("saga_display") == did]
                return x[0] if x else None
            e = await warte(eigene, 40)
            ok("media_player fuer das Display da, Attribut saga_display, kein mass_player_type",
               e and "mass_player_type" not in e["attributes"] and e["attributes"]["saga_display"] == did, e)
            eid = e["entity_id"] if e else ""
            ok("entity_id aus dem Namen, ohne Bereich davor, ü -> ue (media_player.kueche)", eid == "media_player.kueche", eid)
            st, x = await ha(s, "GET", f"/api/states/{eid}")
            ok("Display online: idle (nicht unavailable)", x.get("state") == "idle", x.get("state"))
            st, reg = await ha(s, "GET", "/api/config")
            ok("Home Assistant meldet die Integration als geladen", "saga" in reg.get("components", []), None)

            # --- play_media wie Music Assistant ---
            befehle.clear()
            md = {"title": "E2E-Titel", "artist": "E2E-Band", "album": "E2E-Album", "duration": 1.5, "imageUrl": "http://127.0.0.1:1/c.jpg", "images": []}
            st, r = await ha(s, "POST", "/api/services/media_player/play_media",
                             {"entity_id": eid, "media_content_id": ma_url + "/flow/test.mp3", "media_content_type": "music",
                              "enqueue": "replace", "extra": {"metadata": md}})
            ok("Dienstaufruf play_media angenommen", st == 200, (st, r))
            pm = await warte(lambda: next((b for b in befehle if b["art"] == "play_media"), None), 15)
            ok("das Display bekommt play_media mit Strom-ID und Metadaten", pm and pm["titel"] == "E2E-Titel" and pm["kuenstler"] == "E2E-Band"
               and pm["album"] == "E2E-Album" and pm["dauer"] == 1.5 and len(pm["strom"]) >= 30, pm)
            if pm:
                async with s.get(f"http://{B.hostname}:{B.port}/api/raum/v1/medien/strom/{pm['strom']}", headers={"Authorization": "Bearer " + dtok}) as r:
                    body = await r.read()
                    ok("der Strom kommt ueber Saga vom Music Assistant: 200 audio/mpeg, Bytes gleich", r.status == 200 and r.content_type == "audio/mpeg" and body == MP3, (r.status, len(body)))
                ok("Music Assistant sah keinen Token", all(a is None for _, a in ma_log), ma_log)
                # Display meldet "playing" -> HA zeigt es mit Titel, Position und Positionsstempel
                await saga(s, "POST", "/api/raum/v1/medien/meldung", dtok,
                           {"state": "playing", "position": 0.7, "duration": 1.5, "volume": 0.5, "muted": False, "fehler": "", "strom": pm["strom"]})

                async def spielt():
                    st, x = await ha(s, "GET", f"/api/states/{eid}")
                    return x if x.get("state") == "playing" and x["attributes"].get("media_title") == "E2E-Titel" else None
                x = await warte(spielt, 20)
                a = (x or {}).get("attributes", {})
                ok("HA zeigt playing mit Titel, Kuenstler, Position und media_position_updated_at",
                   x and a.get("media_artist") == "E2E-Band" and a.get("media_position") == 0 and a.get("media_duration") == 1
                   and a.get("media_position_updated_at") and a.get("media_content_type") == "music", a)
                ok("Cover: HA liefert es ueber den eigenen Proxy (entity_picture), Saga holt es nie", str(a.get("entity_picture", "")).startswith("/api/media_player_proxy/"), a.get("entity_picture"))

            # --- Music-Assistant-Spiegel (0.1.1): nur eine ATTRAPPE - ein Zustand mit den echten Attributen eines Spiegels (kein echtes Music
            #     Assistant, keine Registry-Eintraege der Plattform music_assistant). Belegt, dass Saga ihn am echten /api/states erkennt und
            #     Display-Player und Spiegel eine Kachel sind; das Weiterreichen von Weiter/Zurueck ueber die Registries belegt nur pytest.
            st, x = await ha(s, "GET", f"/api/states/{eid}")
            ok("echtes HA: Attribut saga_ma_spiegel ist da und leer, Weiter/Zurueck ohne Spiegel nicht gemeldet",
               x["attributes"].get("saga_ma_spiegel") == "" and not (x["attributes"].get("supported_features", 0) & 48), x["attributes"])
            hatok = open(TOKEN_DATEI).read().strip()
            st, d = await saga(s, "PUT", "/api/settings/ha", body={"url": HA, "token": hatok}, cookie=A)
            ok("Saga mit dem echten HA verbunden", st == 200 and d.get("eingerichtet") is True, (st, d))
            await ha(s, "POST", "/api/states/media_player.attrappe_ma",
                     {"state": "playing", "attributes": {"friendly_name": "Küche", "mass_player_type": "player", "active_queue": eid,
                                                         "app_id": "music_assistant", "supported_features": 7796287, "volume_level": 0.2,
                                                         "media_title": "Spiegel-Titel", "media_artist": "Spiegel-Band", "media_duration": 100,
                                                         "media_position": 5, "device_class": "speaker"}})

            async def kachel():
                st, d = await saga(s, "GET", "/api/raum/v1/zustand?kann=ha,medien", dtok)
                return d.get("medien") if st == 200 else None
            async def mit_spiegel():
                m = await kachel()
                return m if m and len(m) == 1 and m[0]["titel"] == "Spiegel-Titel" else None
            m = await warte(mit_spiegel, 30) or await kachel()
            ok("Saga: Display-Player und Spiegel sind EINE Kachel, Titel aus dem Spiegel, Weiter/Zurueck da",
               m and len(m) == 1 and m[0]["titel"] == "Spiegel-Titel" and m[0]["name"] == "Kueche" and "naechste" in m[0]["funktionen"], m)
            befehle.clear()
            st, d = await saga(s, "POST", "/api/raum/v1/medien/saga-eigen/befehl", dtok, {"befehl": "naechste"})
            await asyncio.sleep(2)
            ok("'naechste' geht an den Spiegel, beim Display kommt weder stop noch pause noch play an",
               st == 200 and not [b for b in befehle if b["art"] in ("stop", "pause", "play", "play_media")], (st, d, befehle))
            await ha(s, "DELETE", "/api/states/media_player.attrappe_ma")
            async def ohne_spiegel():
                m = await kachel()
                return m if m and len(m) == 1 and "naechste" not in m[0]["funktionen"] else None
            m = await warte(ohne_spiegel, 30)
            ok("Spiegel weg: wieder die eigene Entitaet, ohne Weiter/Zurueck", m is not None and len(m) == 1 and "naechste" not in m[0]["funktionen"], m)

            # --- Lautstaerke (gesammelt), Pause ---
            befehle.clear()
            for v in (0.2, 0.3, 0.35):
                await ha(s, "POST", "/api/services/media_player/volume_set", {"entity_id": eid, "volume_level": v})
            vs = await warte(lambda: [b for b in befehle if b["art"] == "volume_set"], 10)
            await asyncio.sleep(1.5)
            vs = [b for b in befehle if b["art"] == "volume_set"]
            from saga import raum_bruecke
            soll = raum_bruecke._gekappt(0.35)                  # in der Ruhezeit (22-7 Uhr) kappt Saga auf den Deckel
            ok("volume_set: wenige Befehle, der letzte Wert zaehlt (nachts gekappt)", 1 <= len(vs) <= 2 and abs(vs[-1]["level"] - soll) < 0.01, vs)
            await ha(s, "POST", "/api/services/media_player/media_pause", {"entity_id": eid})
            ok("media_pause kommt als pause beim Display an", await warte(lambda: any(b["art"] == "pause" for b in befehle), 10))
            # Saga-seitig laeuft das Display 'offline' -> sauberer Fehler
            stop.set()
            t.cancel()

            # --- neues Display ohne Neustart ---
            did2, _ = raum.anlegen(A, "Bad", "Bad")

            async def zwei():                                    # offline: unavailable (dann ohne Attribute), aber die Entitaet ist da
                st, states = await ha(s, "GET", "/api/states")           # ohne Vorschlag fuehrte die entity_id den Bereich davor (bad_bad)
                return next((e for e in states if e["entity_id"] == "media_player.bad"), None)
            x2 = await warte(zwei, 70)
            ok("ein neues Display erscheint von selbst als media_player (ohne Neustart der Integration); ohne Kontakt unavailable",
               x2 and x2["state"] == "unavailable", (x2, [e["entity_id"] + "=" + e["state"] for e in (await ha(s, "GET", "/api/states"))[1]
                                                        if e["entity_id"].startswith("media_player.")], (await saga(s, "GET", "/api/v1/raum/displays", htok))[1]))
            lg = subprocess.run(["podman", "logs", "--tail", "400", ENV["HA_TEST_NAME"]], capture_output=True, text=True).stdout
            sag = [ln for ln in lg.splitlines() if "saga" in ln.lower() and ("error" in ln.lower() or "traceback" in ln.lower())]
            ok("HA-Log: keine Fehler der Integration, kein Token", not sag and htok not in lg and dtok not in lg, sag[:3])
        finally:
            stop.set()
            sh("weg")
            await ma.cleanup()


def main():
    from saga.userdata import delete_user_data
    auth.create_user(A, PW, "Ha E2E")
    snap = {k: auth.settings(fresh=True).get(k) for k in ("raum", "api", "allowed_hosts")}
    auth.save_setting("raum", dict(snap["raum"] or auth.DEFAULTS["raum"], enabled=True, groups=[], api_key=""))
    auth.save_setting("api", {**(auth.DEFAULTS.get("api") or {}), **(snap["api"] or {}), "enabled": True, "group": ""})
    auth.save_setting("allowed_hosts", ", ".join(x for x in ((snap["allowed_hosts"] or "").split(",") + ["127.0.0.1"]) if x.strip()))
    time.sleep(5.6)
    try:
        asyncio.run(asyncio.wait_for(run(), 600))
    finally:
        delete_user_data(A, drop_user=True)
        with connect() as c, c:
            for tb in ("raum_device", "user_ha", "api_token"):
                c.execute(f"DELETE FROM {tb} WHERE uid=?", (A,))
        auth.save_setting("allowed_hosts", snap["allowed_hosts"] or "")
        auth.save_setting("raum", snap["raum"] or dict(auth.DEFAULTS["raum"]))
        auth.save_setting("api", snap["api"] or dict(auth.DEFAULTS.get("api") or {}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        res.append(False)
    print(f"\nHA-KETTE {sum(res)}/{len(res)}", "- ALLES GRUEN" if res and all(res) else "- FEHLER")
    sys.exit(0 if res and all(res) else 1)
