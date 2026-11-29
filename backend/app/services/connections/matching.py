"""Foto ↔ Zeitmarker auf die Minute (Plan 5.1/5.2, Auftrag §6).

Regeln:

- Zeitpunkt = wirksame Aufnahmezeit wie ``capture_date.effective_capture_moment``: Korrektur vor
  EXIF. Eine Korrektur **ohne Uhrzeit** (``capture_corrected_has_time = false``), eine reine
  Schätzung und das Uploaddatum ergeben **keine** Aktivitäts-Zuordnung (zu ungenau).
- Aktivität (nicht ganztägig): ``starts_at <= t < ends_at`` (halboffen). Alle Treffer zählen,
  Überschneidungen ergeben mehrere Zuordnungen, keine wird bevorzugt. Über Mitternacht und
  mehrtägig folgt daraus ohne Sonderfall.
- Ganztägige Marker (Lager/Periode/Tag): Tag des Fotos (Korrektur oder EXIF, auch ohne Uhrzeit)
  in ``[starts_at::date, ends_at::date)``.
- Vergleich als **Wanduhrzeit**: Foto (``exif_taken_at`` «floating») und Marker liegen im
  UTC-Feld mit lokaler Uhrzeit vor, nichts wird umgerechnet. Sommerzeit verschiebt nichts; Fotos in
  der doppelten Stunde Ende Oktober passen auf alle Marker mit dieser Wanduhrzeit.
- Nur Bilder (``image/*``), nicht im Papierkorb.
- Manuelle Entscheide (``confirmed``/``rejected``) bleiben bei jeder Neuberechnung bestehen; nur
  ``auto``-Zuordnungen werden angelegt bzw. entfernt.

Die Regel steht genau einmal, in den SQL-Funktionen ``hocx_time_marker_relink_files`` und
``hocx_time_marker_relink_markers`` (Migration 0300). Neuberechnung gezielt: Trigger auf
``stored_file`` bei jeder Änderung der Aufnahmezeit (Upload, Abgabebox, Import, Korrektur über
``capture_change_service``, Rückgängig, Backfill, QR), ``relink_markers`` für geänderte Marker.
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


def relink_files(db: Session, tenant_id: int, file_ids: list[int]) -> int:
    """Automatische Zuordnungen dieser Fotos neu bewerten. Rückgabe: Anzahl Änderungen.

    Läuft auch automatisch per Trigger bei jeder Änderung der Aufnahmezeit in ``stored_file``
    (Migration 0300); der direkte Aufruf ist für Fälle ohne solche Änderung (Entscheid aufheben)."""
    ids = sorted({int(file_id) for file_id in file_ids if file_id is not None})
    if not ids:
        return 0
    # Nur Dateien des Mandanten (die SQL-Funktion arbeitet mandantenübergreifend nach Datei-ID)
    own = db.execute(
        text("SELECT id FROM stored_file WHERE tenant_id = :tenant AND id = ANY(:file_ids)").bindparams(_FILES),
        {"tenant": tenant_id, "file_ids": ids},
    ).scalars().all()
    if not own:
        return 0
    return int(db.execute(text("SELECT public.hocx_time_marker_relink_files(:file_ids)").bindparams(_FILES), {"file_ids": list(own)}).scalar() or 0)


def relink_markers(db: Session, tenant_id: int, marker_ids: list[uuid.UUID]) -> int:
    """Nach Anlegen/Ändern/Löschen von Markern: deren automatische Zuordnungen neu bewerten
    (nur Fotos im Zeitfenster der Marker, keine Vollneuberechnung)."""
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


def set_decision(
    db: Session, tenant_id: int, stored_file_id: int, marker_id: uuid.UUID, state: str, *, user_id: int | None
) -> None:
    """Manueller Entscheid: ``confirmed`` (auch ohne passende Zeit), ``rejected`` oder ``auto``
    (Entscheid aufheben, dann gilt wieder die Regel)."""
    if state not in ("confirmed", "rejected", "auto"):
        raise ValueError("invalid_state")
    if state == "auto":
        db.execute(
            text(
                "DELETE FROM photo_time_marker_link WHERE tenant_id = :tenant AND stored_file_id = :file AND marker_id = :marker"
            ),
            {"tenant": tenant_id, "file": stored_file_id, "marker": marker_id},
        )
        relink_files(db, tenant_id, [stored_file_id])
        return
    db.execute(
        text(
            "INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state, decided_by, decided_at) "
            "VALUES (:tenant, :file, :marker, :state, :user, :now) "
            "ON CONFLICT (tenant_id, stored_file_id, marker_id) DO UPDATE "
            "SET state = EXCLUDED.state, decided_by = EXCLUDED.decided_by, decided_at = EXCLUDED.decided_at"
        ),
        {"tenant": tenant_id, "file": stored_file_id, "marker": marker_id, "state": state, "user": user_id, "now": datetime.now(UTC)},
    )
