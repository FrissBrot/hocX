import os

# Gemeinsame Dateiablage (HOCX_STORAGE_PATH): Verzeichnisse 2770 und Dateien 0660 der Gruppe 5001,
# die alle Dienste teilen; deploy.sh prüft genau das und verlangt sonst root. Mit der Docker-
# Standard-umask 0022 legten die Dienste 2755/0644 an (andere Dienste der Gruppe konnten dort
# nicht schreiben, jeder weitere Deploy brach ab), über `docker compose exec` gestartete Skripte
# je nach Laufzeit sogar 2777/0666. Gilt für jeden Prozess, der dieses Paket lädt (Web, Worker,
# Skripte); Geheimnisse und SSH-Schlüssel setzen ihre Rechte weiterhin selbst (0600).
os.umask(0o007)

# Einheitliches Pixel-Limit für Pillow in jedem Prozess dieses Pakets (Security-Audit M3/C-02).
# Ohne Pillow (nur Host-Skripte mit Standardbibliothek, z. B. scripts/tests/test_recovery_kit.sh,
# die app.services.recovery_kit laden) gibt es nichts zu dekodieren und damit nichts zu begrenzen;
# jedes Image der Dienste enthält Pillow.
try:
    from app.core.image_limits import apply_pillow_limit  # noqa: E402
except ModuleNotFoundError as exc:  # pragma: no cover - nur ohne Pillow
    if exc.name != "PIL":
        raise
else:
    apply_pillow_limit()
