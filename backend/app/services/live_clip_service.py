"""Live-Photo-Clips seit 1.10 (Migration 0400): ffmpeg nur noch im media-worker.

Bis 1.9 wandelte der job-worker jeden Clip (fremdes HEVC-MOV) direkt beim Upload mit ffmpeg um, und
das Backend packte ihn für Personen ohne Standortrecht pro Request ohne Metadaten neu (beides ohne
Sandbox, in Prozessen mit Secrets). Jetzt:

- Beim Upload wird der Clip nach Signatur, Grösse und Virenprüfung **roh** gespeichert (Standort-
  Texte per gps_strip entfernt) und als ``live_clip_job`` (``transcode``) eingereiht. Er hängt sofort
  am Bild (Papierkorb, Löschen, Export laufen wie bisher mit), wird aber nie ausgeliefert, solange
  der Auftrag offen ist.
- Der media-worker wandelt ihn in der Sandbox (Landlock, RLIMITs, ohne Netz) in ein H.264-MP4 ohne
  Metadaten, hängt das Ergebnis an das Bild und löscht den rohen Clip. Scheitert es endgültig, bleibt
  das Bild ein normales Foto (wie bisher bei einem unlesbaren Clip).
- Clips von vor 1.10 und aus Mandanten-Importen bekommen einen ``sanitize``-Auftrag (ohne Metadaten
  neu verpackt). Bis dahin bekommen sie nur Personen mit Standortrecht.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.video_entities import LiveClipJob


def open_mode(db: Session, clip_id: int) -> str | None:
    """Art des offenen Auftrags (transcode/sanitize) oder None. Ohne RLS gelesen: eine im Kontext des
    Lesers unsichtbare Zeile darf den Clip nie freigeben (Review 1.10 M2)."""
    from app.core.tenant_scope import tenant_scope_suspended

    with tenant_scope_suspended(db):  # rls-ok: nur die Art des Auftrags einer bereits als lesbar geprüften Datei
        return db.scalar(select(LiveClipJob.mode).where(LiveClipJob.source_stored_file_id == clip_id))


def clip_servable(db: Session, clip_id: int, *, strips_location: bool) -> bool:
    """Darf der Clip an diese Person? Roh (transcode offen) nie; vor 1.10 gespeichert und noch nicht
    bereinigt (sanitize offen oder gescheitert) nur mit Standortrecht."""
    mode = open_mode(db, clip_id)
    if mode is None:
        return True
    if mode == "transcode":
        return False
    return not strips_location


def unprocessed_clip_ids_sql():
    """stored_file-IDs roher Clips (transcode offen): die Galerie zeigt das Bild bis dahin als Foto."""
    return select(LiveClipJob.source_stored_file_id).where(LiveClipJob.mode == "transcode")


def enqueue(db: Session, *, tenant_id: int, gallery_image_id: int, clip_id: int, mode: str) -> None:
    db.add(LiveClipJob(tenant_id=tenant_id, gallery_image_id=gallery_image_id, source_stored_file_id=clip_id, mode=mode))
