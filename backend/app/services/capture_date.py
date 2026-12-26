"""Zentrale Datumspriorität für Bilder - einzige Stelle, die festlegt, welches Datum ein Bild hat.

Verbindliche Reihenfolge (Galerie-Sortierung, -Gruppierung, -Überschriften, Bilddetails,
chronologische Ansichten, Datumsfilter, Termin-Zuordnung, Freigabe-Seite, Exporte):

0. korrigiertes Aufnahmedatum    StoredFile.capture_corrected_at -> date_source "corrected"
0b. Anzeigedatum (Termin)        StoredFile.display_date         -> date_source "display"
1. tatsächliches Aufnahmedatum   StoredFile.exif_taken_at        -> date_source "exif"
2. geschätztes Aufnahmedatum     StoredFile.estimated_taken_on   -> date_source "estimated"
3. Uploaddatum                   StoredFile.created_at           -> date_source "upload"

Die Korrektur (Migration 0200) setzt ein Benutzer mit photos.manage bewusst und nach einer
Bestätigung, wenn das EXIF-Datum falsch ist (z. B. falsch gestellte Kamera). Das EXIF-Datum
bleibt dabei gespeichert und wird als «ursprünglich» angezeigt. Seit 0203 schreibt der Job
capture_date_file_sync die Korrektur zusätzlich in die Datei (Original der Datumsfelder in
stored_file.capture_exif_original); diese Rangfolge liest davon nichts - sie gilt sofort, die Datei
folgt im Hintergrund. Wird die Korrektur entfernt, gilt wieder EXIF bzw. die Schätzung.

Das Anzeigedatum (1.19 B++, Migration 2350) ist eine weiche Sortier-/Anzeigegrösse: hocX setzt es
automatisch auf das Termin-Datum, wenn Bilder über eine Abgabe zu einem Termin kommen und ihr eigenes
Datum ausserhalb des Termins liegt (submission_display_date_service). Es ändert die Datei nie, zählt
nicht als Aufnahmezeitpunkt (effective_capture_moment) und nicht für die automatische
Termin-Zuordnung; eine Korrektur von Hand geht ihm vor.

Das geschätzte Datum bleibt gespeichert, auch wenn später ein echtes Datum hinzukommt - es
verliert dann nur den Vorrang.

Automatische Termin-Zuordnung (photo_event_link_service) ist bewusst vorsichtiger: verknüpft wird
nur nach dem echten Aufnahmedatum (EXIF) oder nach dem von Hand gesetzten, korrigierten Datum -
siehe auto_link_date/auto_link_date_sql. Ein nur geschätztes Datum ist dafür zu unsicher, und das
Uploaddatum sagt nichts darüber, wann ein Foto entstand (seit 1.7: wer Fotos Tage später hochlädt,
bekam sie sonst dem Termin des Upload-Tags zugeordnet). Für Sortierung und Anzeige bleibt die
Rangfolge oben unverändert.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Date, case, cast, func, literal, null

DateSource = Literal["corrected", "display", "exif", "estimated", "upload"]

# Das Uploaddatum ist ein Zeitpunkt (timestamptz, UTC); als Bilddatum zählt der Schweizer
# Kalendertag - sonst fällt ein Upload zwischen Mitternacht und 01:00/02:00 auf den Vortag
# (Galerie, Datumsfilter, Zeitstrahl, Termin-Zuordnung). Aufnahme- und Korrekturdatum sind
# dagegen "floating" Kamerazeit und werden nicht umgerechnet.
UPLOAD_DAY_TIMEZONE = "Europe/Zurich"
_UPLOAD_DAY_TZ = ZoneInfo(UPLOAD_DAY_TIMEZONE)


def _corrected(stored_file: Any) -> datetime | None:
    # getattr: leichte Traeger (_CaptureView, Testdoubles) muessen das Feld nicht kennen.
    return getattr(stored_file, "capture_corrected_at", None)


def _display(stored_file: Any) -> date | None:
    return getattr(stored_file, "display_date", None)


def upload_day(created_at: datetime) -> date:
    """Schweizer Kalendertag eines Upload-Zeitpunkts (naive Werte gelten als UTC)."""
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    return created_at.astimezone(_UPLOAD_DAY_TZ).date()


def upload_day_sql(column: Any):
    """SQL-Gegenstück zu upload_day (unabhängig von der TimeZone der DB-Session)."""
    return cast(func.timezone(UPLOAD_DAY_TIMEZONE, column), Date)


def effective_capture(stored_file: Any) -> tuple[date, DateSource]:
    corrected = _corrected(stored_file)
    if corrected is not None:
        return corrected.date(), "corrected"
    display = _display(stored_file)
    if display is not None:
        return display, "display"
    if stored_file.exif_taken_at is not None:
        return stored_file.exif_taken_at.date(), "exif"
    if stored_file.estimated_taken_on is not None:
        return stored_file.estimated_taken_on, "estimated"
    return upload_day(stored_file.created_at), "upload"


def effective_capture_date(stored_file: Any) -> date:
    return effective_capture(stored_file)[0]


def own_capture_date(stored_file: Any) -> date:
    """Datum des Bildes ohne Anzeigedatum (Korrektur, EXIF, Schätzung, Uploadtag) - Grundlage, ob
    submission_display_date_service ein Anzeigedatum braucht und was nach «Rückgängig» wieder gilt."""
    corrected = _corrected(stored_file)
    if corrected is not None:
        return corrected.date()
    if stored_file.exif_taken_at is not None:
        return stored_file.exif_taken_at.date()
    if stored_file.estimated_taken_on is not None:
        return stored_file.estimated_taken_on
    return upload_day(stored_file.created_at)


def effective_capture_moment(stored_file: Any) -> datetime | None:
    """Aufnahmezeitpunkt (floating, wie exif_taken_at) - korrigiert vor EXIF; None ohne beides."""
    return _corrected(stored_file) or stored_file.exif_taken_at


def effective_capture_date_sql(model: Any):
    """SQL-Gegenstück zu effective_capture_date für eine StoredFile-Entität oder einen Alias."""
    return func.coalesce(
        cast(model.capture_corrected_at, Date),
        model.display_date,
        cast(model.exif_taken_at, Date),
        model.estimated_taken_on,
        upload_day_sql(model.created_at),
    )


def date_source_sql(model: Any):
    return case(
        (model.capture_corrected_at.is_not(None), literal("corrected")),
        (model.display_date.is_not(None), literal("display")),
        (model.exif_taken_at.is_not(None), literal("exif")),
        (model.estimated_taken_on.is_not(None), literal("estimated")),
        else_=literal("upload"),
    )


def auto_link_date(stored_file: Any) -> date | None:
    """Datum für die automatische Termin-Zuordnung oder None (= nicht automatisch zuordnen)."""
    corrected = _corrected(stored_file)
    if corrected is not None:
        return corrected.date()
    if stored_file.exif_taken_at is not None:
        return stored_file.exif_taken_at.date()
    # Weder Schätzung noch Uploaddatum: ohne echtes oder von Hand gesetztes Datum keine Zuordnung
    return None


def auto_link_date_sql(model: Any):
    return case(
        (model.capture_corrected_at.is_not(None), cast(model.capture_corrected_at, Date)),
        (model.exif_taken_at.is_not(None), cast(model.exif_taken_at, Date)),
        else_=cast(null(), Date),
    )


# Ohne Uhrzeit gilt technisch Mittag (wie image_metadata_service.CORRECTED_DATE_ONLY_TIME und die
# Exportkopie eines geschätzten Datums), damit keine Zeitzonenumrechnung den Tag kippt.
_DATE_ONLY_STAMP_TIME = "12:00:00"


def corrected_exif_stamp(stored_file: Any) -> str | None:
    """EXIF-Zeitstempel "JJJJ:MM:TT HH:MM:SS" der Korrektur für Datei und Exportkopie, None ohne
    Korrektur. Ohne korrigierte Uhrzeit bleibt die Uhrzeit des Originals (exif_taken_at)
    erhalten, sonst 12:00:00 - so verschiebt eine reine Datumskorrektur nicht nebenbei die
    Reihenfolge der Bilder eines Tages in anderen Programmen."""
    corrected = _corrected(stored_file)
    if corrected is None:
        return None
    naive = corrected.replace(tzinfo=None)
    if getattr(stored_file, "capture_corrected_has_time", False):
        return f"{naive:%Y:%m:%d %H:%M:%S}"
    original = getattr(stored_file, "exif_taken_at", None)
    clock = f"{original.replace(tzinfo=None):%H:%M:%S}" if original is not None else _DATE_ONLY_STAMP_TIME
    return f"{naive:%Y:%m:%d} {clock}"
