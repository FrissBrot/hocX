"""Foto ↔ Aktivität (Zeitmarker): die kürzesten passenden Aktivitäten (0300, 0355).

Regeln:

- Zeitpunkt = wirksame Aufnahmezeit wie ``capture_date.effective_capture_moment``: Korrektur vor
  EXIF. Eine Korrektur **ohne Uhrzeit** (``capture_corrected_has_time = false``), eine reine
  Schätzung und das **Uploaddatum** ergeben **keine** Aktivitäts-Zuordnung (``created_at`` kommt in
  der Regel nicht vor).
- Passend (nicht ganztägig): ``starts_at <= t < ends_at`` (halboffen). Ganztägige Marker
  (Lager/Periode/Tag): Tag des Fotos (Korrektur oder EXIF, auch ohne Uhrzeit) in
  ``[starts_at::date, ends_at::date)``.
- Von allen passenden Markern gelten nur die mit dem kleinsten Zeitrahmen (``ends_at - starts_at``).
  Beispiel: Foto am 15.07. 11:00 → «Kräuterkunde» (10:00–12:00), nicht «Hauptlager» (07.–20.07.).
  Übergeordnete Aktivitäten zählen nicht, solange eine kürzere passt (der Termin bleibt die
  übergeordnete Zuordnung nach Datum, ``photo_event_link_service``).
- **Parallele Programme:** mehrere gleich kurze passende Marker (vier Gruppen 09:00–11:00) → das Foto
  gehört zu allen; die Oberfläche zeigt sie als eine Zeile (``lib/photos/time-markers.ts::activityLabel``).
- Vergleich als **Wanduhrzeit**: Foto (``exif_taken_at`` «floating») und Marker liegen im
  UTC-Feld mit lokaler Uhrzeit vor, nichts wird umgerechnet.
- Nur Bilder (``image/*``), nicht im Papierkorb.
- Wie bei Terminen (``gallery_image.event_auto_linked``) lässt sich die Zuordnung in der
  Mehrfachauswahl fest auf **eine** Aktivität setzen (``manual``, ersetzt alle automatischen) oder an
  die Regel zurückgeben; eine feste Zuordnung übersteht jede Neuberechnung, bis sie zurückgegeben
  wird oder ihr Marker wegfällt.

Die Regel steht genau einmal, in den SQL-Funktionen ``hocx_time_marker_relink_files`` und
``hocx_time_marker_relink_markers`` (Migration 0355, Treffer-Bedingung aus 0300). Neuberechnung
gezielt: Trigger auf ``stored_file`` bei jeder Änderung der Aufnahmezeit, ``relink_markers`` für
geänderte Marker (Fotos im alten ∪ neuen Zeitraum), Trigger ``trg_time_marker_link_refill`` nach
jedem Wegfall einer Zuordnung (Marker gelöscht, Verbindung getrennt, feste Zuordnung zurückgegeben).
Committet nie; SQL nur mit gebundenen Parametern, Mandant immer gebunden.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, BIGINT, UUID
from sqlalchemy.orm import Session

_FILES = bindparam("file_ids", type_=ARRAY(BIGINT))
_MARKERS = bindparam("marker_ids", type_=ARRAY(UUID(as_uuid=True)))


def _lock_files(db: Session, tenant_id: int, file_ids: list[int]) -> None:
    """Fotos in fester Reihenfolge sperren, wie ``hocx_time_marker_relink_files``: zwei gleichzeitige
    «Fest zuordnen» bzw. eine Neuberechnung desselben Fotos laufen nacheinander (kein Unique-Fehler,
    keine automatische Zeile neben einer festen; Security-Review 0355)."""
    db.execute(
        text("SELECT id FROM stored_file WHERE tenant_id = :tenant AND id = ANY(:file_ids) ORDER BY id FOR NO KEY UPDATE").bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": file_ids},
    )


def _own_files(db: Session, tenant_id: int, file_ids: list[int]) -> list[int]:
    ids = sorted({int(file_id) for file_id in file_ids if file_id is not None})
    if not ids:
        return []
    # Nur Dateien des Mandanten (die SQL-Funktionen arbeiten mandantenübergreifend nach Datei-ID)
    return list(db.execute(
        text("SELECT id FROM stored_file WHERE tenant_id = :tenant AND id = ANY(:file_ids)").bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": ids},
    ).scalars().all())


def relink_files(db: Session, tenant_id: int, file_ids: list[int]) -> int:
    """Automatische Zuordnung dieser Fotos neu bewerten. Rückgabe: Anzahl Änderungen.

    Läuft auch automatisch per Trigger bei jeder Änderung der Aufnahmezeit in ``stored_file``
    (Migration 0300); der direkte Aufruf ist für Fälle ohne solche Änderung."""
    own = _own_files(db, tenant_id, file_ids)
    if not own:
        return 0
    return int(db.execute(text("SELECT public.hocx_time_marker_relink_files(:file_ids)").bindparams(_FILES), {"file_ids": own}).scalar() or 0)


def relink_markers(db: Session, tenant_id: int, marker_ids: list[uuid.UUID]) -> int:
    """Nach Anlegen/Ändern/Löschen (Tombstone) von Markern: alle Fotos im alten ∪ neuen Zeitraum
    neu bewerten (ein kleinerer Marker kann einen grösseren verdrängen), keine Vollneuberechnung."""
    ids = sorted(set(marker_ids))
    if not ids:
        return 0
    own = db.execute(
        text("SELECT id FROM time_marker WHERE tenant_id = :tenant AND id = ANY(:marker_ids)").bindparams(_MARKERS),
        {"tenant": tenant_id, "marker_ids": ids},
    ).scalars().all()
    if not own:
        return 0
    return int(db.execute(text("SELECT public.hocx_time_marker_relink_markers(:marker_ids)").bindparams(_MARKERS), {"marker_ids": list(own)}).scalar() or 0)


def set_manual(db: Session, tenant_id: int, stored_file_ids: list[int], marker_id: uuid.UUID, *, user_id: int | None) -> None:
    """Fotos fest genau einer Aktivität zuordnen (wie «Termin › Fest zuordnen»); ersetzt parallele
    und frühere Zuordnungen. Der Aufrufer hat Datei und Marker im Mandanten geprüft; die Datenbank
    erzwingt zusätzlich denselben Mandanten. Reihenfolge: zuerst die feste Zeile, dann die übrigen
    löschen - der Lösch-Trigger lässt Fotos mit fester Zuordnung in Ruhe."""
    own = _own_files(db, tenant_id, stored_file_ids)
    if not own:
        return
    _lock_files(db, tenant_id, own)
    # Eine andere feste Zuordnung zuerst lösen (höchstens eine je Foto, uq_photo_time_marker_link_manual)
    db.execute(
        text(
            "DELETE FROM photo_time_marker_link WHERE tenant_id = :tenant AND stored_file_id = ANY(:file_ids) "
            "AND state = 'manual' AND marker_id <> :marker"
        ).bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": own, "marker": marker_id},
    )
    db.execute(
        text(
            "INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state, decided_by, decided_at) "
            "SELECT :tenant, f, :marker, 'manual', :user, :now FROM unnest(CAST(:file_ids AS bigint[])) AS f "
            "ON CONFLICT (tenant_id, stored_file_id, marker_id) DO UPDATE "
            "SET state = 'manual', decided_by = EXCLUDED.decided_by, decided_at = EXCLUDED.decided_at"
        ).bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": own, "marker": marker_id, "user": user_id, "now": datetime.now(UTC)},
    )
    db.execute(
        text(
            "DELETE FROM photo_time_marker_link WHERE tenant_id = :tenant AND stored_file_id = ANY(:file_ids) "
            "AND marker_id <> :marker"
        ).bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": own, "marker": marker_id},
    )


def clear_manual(db: Session, tenant_id: int, stored_file_ids: list[int]) -> None:
    """Feste Zuordnungen an die Regel zurückgeben (wie «Termin › Automatisch nach Datum»): der
    Lösch-Trigger ordnet die Fotos sofort den kürzesten passenden Aktivitäten zu."""
    own = _own_files(db, tenant_id, stored_file_ids)
    if not own:
        return
    _lock_files(db, tenant_id, own)
    db.execute(
        text(
            "DELETE FROM photo_time_marker_link WHERE tenant_id = :tenant AND stored_file_id = ANY(:file_ids) AND state = 'manual'"
        ).bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": own},
    )
