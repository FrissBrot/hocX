"""Inventar der «nur Foto»-Stellen (Plan Videos 1.8, R6): jede Prüfung auf ``image/`` ausserhalb von
services/media_kind.py ist eine bewusste Entscheidung «nur Fotos» (pHash, Qualität, Gesichter, EXIF,
Ähnlichkeit, öffentliche Bildvorschau …). Eine neue Stelle muss eingeordnet werden: Galerie-Medium
(Fotos und Videos) → media_kind.is_gallery_media_mime/gallery_media_sql; nur Foto → hier mit Anzahl
ergänzen. DB-frei."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
PATTERN = re.compile(r"""image/%|startswith\(\s*["']image/["']\s*\)""")

# Datei -> Anzahl bewusster «nur Foto»-Stellen (Stand 1.8.0, eingeordnet im Video-Inkrement 1)
PHOTO_ONLY = {
    "api/routes/documents.py": 1,  # Bildauswahl im Document Studio
    "api/routes/files.py": 4,  # Inline-/Live-Clip-Auslieferung, Papierkorb is_image, Aktivität fest zuordnen (nur Fotos)
    "api/routes/public_share.py": 3,  # öffentliche Bildvorschau (Videos dort gesperrt bis Inkrement 2)
    "api/routes/share_links.py": 2,  # Linkarten Fotos/Dateien (Freigaben: Inkrement 2)
    "api/routes/time_markers.py": 1,
    "claude_access/connections.py": 1,  # Claude liest nur Fotos (Einzelauswahl prüfen)
    "claude_access/sources/files.py": 1,  # Dateien-Bereich: Bilder und Videos sind nie Text (beides ausgeschlossen)
    "claude_access/sources/photos.py": 1,  # Claude liest nur Fotos (Bildabruf)  # Aktivitäten ordnen Fotos zu
    "claude_access/tools/submissions.py": 1,  # Abgabe-Datei: Bild als Vorschau, Videos nie an Claude
    "models/entities.py": 1,  # Index Metadaten-Backfill (EXIF)
    "repositories/access_repository.py": 1,  # stored_file_is_media (Foto oder Video)
    "repositories/file_repository.py": 1,  # Gesichtsanalyse-Fortschritt
    "services/camera_serial_backfill.py": 2,  # EXIF-Seriennummer
    "services/capture_date_file_sync.py": 1,  # Datum in die Datei schreiben (nur Fotos)
    "services/file_service.py": 8,  # Ähnlichkeit, Analyse, Qualität, Thumbnails, Metadaten
    "services/file_trash_service.py": 1,  # is_media (Foto oder Video)
    "services/image_metadata_backfill.py": 1,
    "services/photo_album_service.py": 1,  # Abgabebox-Fotos ins Album
    "services/photo_places.py": 1,  # Fotostandorte
    "services/share_link_service.py": 1,
    "services/storage_service.py": 1,  # Kommentar
    "services/storage_usage_history_service.py": 1,  # Sprung-Erklärung: Quelle «Fotos» ohne Termin/Album (Videos sind eigene Kategorie)
    "services/upload_job_service.py": 2,  # Kamera-Statistik (EXIF)
    "services/upload_precheck_service.py": 1,  # Metadaten-Abgleich (EXIF)
}


def test_no_new_image_only_checks():
    found: Counter[str] = Counter()
    for path in APP.rglob("*.py"):
        relative = path.relative_to(APP).as_posix()
        if relative == "services/media_kind.py":
            continue
        count = len(PATTERN.findall(path.read_text(encoding="utf-8")))
        if count:
            found[relative] = count
    unexpected = {name: count for name, count in found.items() if count > PHOTO_ONLY.get(name, 0)}
    assert not unexpected, (
        "Neue Prüfung auf image/ - als Galerie-Medium (media_kind.py) oder bewusst «nur Foto» einordnen "
        f"und PHOTO_ONLY anpassen: {unexpected}"
    )
