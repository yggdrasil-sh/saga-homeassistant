"""Konstanten der Saga-Integration."""
from datetime import timedelta

DOMAIN = "saga"

CONF_URL = "url"
CONF_TOKEN = "token"
CONF_ALLOW_HTTP = "allow_http"

# Abfrage: schnell, solange ein Display spielt (Position, Titel, Lautstaerke), sonst gemuetlich
SCAN_PLAYING = timedelta(seconds=5)
SCAN_IDLE = timedelta(seconds=30)

# Lautstaerke-Regler: Aenderungen so lange sammeln, dann nur den letzten Wert senden (Saga begrenzt Befehle je Display)
VOLUME_DELAY_S = 0.5
# Nach einem Befehl meldet das Display seinen neuen Zustand erst nach kurzer Zeit: einmal sofort, einmal nach dem Warten abfragen
REFRESH_AFTER_S = 2.0

API_DISPLAYS = "/api/v1/raum/displays"
