import os

# Gemeinsame Dateiablage (HOCX_STORAGE_PATH): Verzeichnisse 2770 und Dateien 0660 der Gruppe 5001,
# die alle Dienste teilen; deploy.sh prüft genau das und verlangt sonst root. Mit der Docker-
# Standard-umask 0022 legten die Dienste 2755/0644 an (andere Dienste der Gruppe konnten dort
# nicht schreiben, jeder weitere Deploy brach ab), über `docker compose exec` gestartete Skripte
# je nach Laufzeit sogar 2777/0666. Gilt für jeden Prozess, der dieses Paket lädt (Web, Worker,
# Skripte); Geheimnisse und SSH-Schlüssel setzen ihre Rechte weiterhin selbst (0600).
os.umask(0o007)

# Einheitliches Pixel-Limit vor jeder Bilddekodierung (Security-Audit M3/C-02, gleicher Wert wie
# backend/app/core/image_limits.py): OpenCV liest die Grenze beim Laden von cv2 aus der Umgebung
# (Standard 2^30 Pixel). Bilder dekodiert seit 1.14 der Parser-Dienst (C-06, app/face_quality.py);
# die Grenze bleibt als Netz für OpenCV.
IMAGE_PIXEL_LIMIT = 80_000_000
os.environ["OPENCV_IO_MAX_IMAGE_PIXELS"] = str(IMAGE_PIXEL_LIMIT)
