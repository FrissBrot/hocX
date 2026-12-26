"""Abgabe-Bilder: Anzeigedatum automatisch aufs Termin-Datum (1.19 B++, Migration 2350).

Kommen Bilder über eine Abgabe, deren Element ein Termin ist, setzt hocX das **Anzeigedatum**
(``stored_file.display_date``) auf das Termin-Datum - eine weiche, überschreibbare Sortier- und
Anzeigegrösse (Vorrang siehe ``capture_date.py``). Die Bilddatei und ihr EXIF-Aufnahmedatum bleiben
unverändert; hart geschrieben wird nur auf die ausdrückliche Aktion «Aufnahmedatum auch ändern», und
zwar über die bestehende Aufnahmedatum-Korrektur (Route ``files.bulk-capture-date``, Rückweg dort).

Regeln (``apply_pending``):
- nur Bilder (``image/*``), sauber geprüft (Virenscan ``clean``), nicht gelöscht/zurückgezogen;
- nur Einreichungen eines Termins (``submission_upload.event_id``); Listen- und Einzelabgaben haben kein
  Termin-Datum und bleiben unverändert;
- nur ein Termin, der schon begonnen hat (Schweizer «heute»): Bilder, die vor dem Termin eingehen,
  stammen nicht von ihm - und ein Datum in der Zukunft taugt nicht als Aufnahmedatum;
- nie über einen vertraulichen Termin (Stufe über «intern», K6): dessen Datum soll nicht über die
  Fotos sichtbar werden;
- nur, wenn das eigene Datum des Bildes (EXIF, Schätzung, Uploadtag) ausserhalb des Termins liegt
  (mehrtägig: ``event_date`` bis ``event_end_date``) - Bilder vom Termin selbst bleiben, wie sie sind;
- nie über ein von Hand korrigiertes Aufnahmedatum oder ein schon gesetztes Anzeigedatum;
- wurde der Hinweis einer Einreichung schon rückgängig gemacht, bekommen später geprüfte Bilder
  derselben Einreichung kein Anzeigedatum mehr.

Der Lauf hängt am Job ``photo_album_sync`` (system scope, mandantenübergreifend wie die Album-Synchronisation)
und arbeitet in Portionen über ``submission_upload_file.display_date_checked_at`` - so behandelt er nach
dem Update auch den Bestand von selbst (Regel «keine Bereinigungs-Knöpfe»).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.entities import (
    AppUser,
    Event,
    StoredFile,
    SubmissionAssignment,
    SubmissionDisplayDateNotice,
    SubmissionUpload,
    SubmissionUploadFile,
)
from app.services.capture_date import own_capture_date, upload_day
from app.services.media_kind import is_photo_mime, photo_sql
from app.services.content_access import INTERNAL, effective_level, stored_file_app_clause

APPLY_BATCH = 1000
NOTICE_LIMIT = 200
ACTIONABLE_STATUS = "pending"


def _now() -> datetime:
    return datetime.now(UTC)


def _event_allows(event: Event | None) -> bool:
    return event is not None and effective_level(event.classification, event.classification_min) <= INTERNAL


def needs_display_date(stored_file: StoredFile, event: Event) -> bool:
    """Braucht dieses Bild das Termin-Datum als Anzeigedatum? (Regeln siehe Moduldoku)"""
    if stored_file.capture_corrected_at is not None or stored_file.display_date is not None:
        return False
    own = own_capture_date(stored_file)
    end = event.event_end_date or event.event_date
    return not (event.event_date <= own <= end)


def apply_pending(db: Session, *, batch: int = APPLY_BATCH, tenant_id: int | None = None) -> int:
    """Eine Portion noch nicht geprüfter Abgabe-Dateien prüfen; Rückgabe: Zahl der Bilder, die ein
    Anzeigedatum bekamen. Dateien mit laufendem Virenscan bleiben offen (nächster Lauf). ``tenant_id``
    grenzt auf einen Mandanten ein (Tests); der Job läuft ohne. Committet."""
    tenant_filter = (StoredFile.tenant_id == tenant_id,) if tenant_id is not None else ()
    rows = db.execute(
        select(SubmissionUploadFile, StoredFile, SubmissionUpload)
        .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
        .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
        .where(SubmissionUploadFile.display_date_checked_at.is_(None), StoredFile.scan_status != "pending", *tenant_filter)
        .order_by(SubmissionUploadFile.id)
        .limit(batch)
    ).all()
    if not rows:
        return 0
    now = _now()
    today = upload_day(now)
    event_ids = {upload.event_id for _f, _s, upload in rows if upload.event_id is not None}
    events = {event.id: event for event in db.scalars(select(Event).where(Event.id.in_(event_ids)))} if event_ids else {}
    upload_ids = {upload.id for _f, _s, upload in rows}
    # Sperre: ein gleichzeitiges «Rückgängig» wartet bzw. wird hier gesehen (kein Anzeigedatum danach)
    notices = {
        notice.upload_id: notice
        for notice in db.scalars(
            select(SubmissionDisplayDateNotice).where(SubmissionDisplayDateNotice.upload_id.in_(upload_ids)).with_for_update()
        )
    }
    assignment_ids = {upload.assignment_id for _f, _s, upload in rows}
    assignment_tenants = dict(
        db.execute(select(SubmissionAssignment.id, SubmissionAssignment.tenant_id).where(SubmissionAssignment.id.in_(assignment_ids))).all()
    )
    changed = 0
    for upload_file, stored_file, upload in rows:
        upload_file.display_date_checked_at = now
        event = events.get(upload.event_id) if upload.event_id is not None else None
        eligible = (
            event is not None
            and _event_allows(event)
            and event.event_date <= today
            and is_photo_mime(stored_file.mime_type)
            and stored_file.scan_status == "clean"
            and stored_file.deleted_at is None
            and stored_file.tenant_id == event.tenant_id
            and assignment_tenants.get(upload.assignment_id) == event.tenant_id
            and upload_file.delete_comment is None
            and upload_file.withdrawn_at is None
            and needs_display_date(stored_file, event)
        )
        if not eligible:
            continue
        notice = notices.get(upload.id)
        if notice is not None and notice.status == "undone":
            continue
        if notice is None:
            notice = SubmissionDisplayDateNotice(
                tenant_id=event.tenant_id,
                assignment_id=upload.assignment_id,
                upload_id=upload.id,
                element_ref=f"event-{event.public_id}",
                event_id=event.id,
                target_date=event.event_date,
                file_count=0,
                status=ACTIONABLE_STATUS,
            )
            db.add(notice)
            notices[upload.id] = notice
        stored_file.display_date = notice.target_date
        notice.file_count += 1
        notice.updated_at = now
        changed += 1
    try:
        db.commit()
    except Exception:
        # Eine fehlerhafte Zeile darf den Lauf nicht dauerhaft blockieren: Portion ohne Änderung als
        # geprüft markieren, Fehler weiterreichen (Fehlerprotokoll im Job)
        db.rollback()
        db.execute(
            update(SubmissionUploadFile)
            .where(SubmissionUploadFile.id.in_([upload_file.id for upload_file, _s, _u in rows]))
            .values(display_date_checked_at=now)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        raise
    return changed


@dataclass
class NoticeView:
    notice: SubmissionDisplayDateNotice
    submitted_at: datetime | None
    decided_by_name: str | None
    visible_count: int = 0


def list_notices(
    db: Session, *, tenant_id: int, assignment_id: int, element_ref: str | None, max_level: int | None = None
) -> list[NoticeView]:
    """Hinweise einer Abgabe (optional eines Elements), neueste zuerst, begrenzt. Gezählt werden nur
    Bilder bis ``max_level`` (Clearance, K5); ein Hinweis ohne sichtbares Bild fehlt ganz."""
    statement = (
        select(SubmissionDisplayDateNotice, SubmissionUpload.submitted_at, AppUser.display_name)
        .join(SubmissionUpload, SubmissionUpload.id == SubmissionDisplayDateNotice.upload_id)
        .outerjoin(AppUser, AppUser.id == SubmissionDisplayDateNotice.decided_by)
        .where(
            SubmissionDisplayDateNotice.tenant_id == tenant_id,
            SubmissionDisplayDateNotice.assignment_id == assignment_id,
            SubmissionDisplayDateNotice.file_count > 0,
        )
        .order_by(SubmissionDisplayDateNotice.created_at.desc(), SubmissionDisplayDateNotice.id.desc())
        .limit(NOTICE_LIMIT)
    )
    if element_ref is not None:
        statement = statement.where(SubmissionDisplayDateNotice.element_ref == element_ref)
    rows = db.execute(statement).all()
    if not rows:
        return []
    visible = stored_file_app_clause(StoredFile.id, max_level)
    counts = {
        row.notice_id: (row.shown or 0, row.hidden or 0)
        for row in db.execute(
            select(
                SubmissionDisplayDateNotice.id.label("notice_id"),
                func.count().filter(visible, StoredFile.display_date == SubmissionDisplayDateNotice.target_date).label("shown"),
                func.count().filter(~visible).label("hidden"),
            )
            .join(SubmissionUploadFile, SubmissionUploadFile.upload_id == SubmissionDisplayDateNotice.upload_id)
            .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
            .where(SubmissionDisplayDateNotice.id.in_([notice.id for notice, _s, _n in rows]), photo_sql(StoredFile.mime_type))
            .group_by(SubmissionDisplayDateNotice.id)
        )
    }
    result: list[NoticeView] = []
    for notice, submitted_at, name in rows:
        shown, hidden = counts.get(notice.id, (0, 0))
        # Offen: Bilder, die noch das Anzeigedatum tragen; erledigt: gespeicherte Zahl ohne verborgene
        count = shown if notice.status == ACTIONABLE_STATUS else max(notice.file_count - hidden, 0)
        if count > 0:
            result.append(NoticeView(notice, submitted_at, name, count))
    return result


def resolve_notices(
    db: Session, *, tenant_id: int, assignment_id: int, notice_ids: list[uuid.UUID]
) -> list[SubmissionDisplayDateNotice]:
    """Hinweise dieser Abgabe im eigenen Mandanten; fremde/unbekannte IDs fallen still weg."""
    if not notice_ids:
        return []
    return list(
        db.scalars(
            select(SubmissionDisplayDateNotice)
            .where(
                SubmissionDisplayDateNotice.tenant_id == tenant_id,
                SubmissionDisplayDateNotice.assignment_id == assignment_id,
                SubmissionDisplayDateNotice.public_id.in_(notice_ids),
            )
            .with_for_update()
        )
    )


def _notice_files_clause(notice: SubmissionDisplayDateNotice, max_level: int | None = None):
    """Bilder dieses Hinweises, die noch genau sein Anzeigedatum tragen - nur bis ``max_level``
    (Clearance, K5: Schreiben nie an Bildern, die die Person nicht sieht)."""
    upload_files = select(SubmissionUploadFile.stored_file_id).where(SubmissionUploadFile.upload_id == notice.upload_id)
    return (
        StoredFile.tenant_id == notice.tenant_id,
        StoredFile.id.in_(upload_files),
        StoredFile.display_date == notice.target_date,
        stored_file_app_clause(StoredFile.id, max_level),
    )


def notice_file_ids(db: Session, notice: SubmissionDisplayDateNotice, max_level: int | None = None) -> list[uuid.UUID]:
    return list(db.scalars(select(StoredFile.public_id).where(*_notice_files_clause(notice, max_level)).order_by(StoredFile.id)))


def _remaining(db: Session, notice: SubmissionDisplayDateNotice) -> int:
    return db.scalar(select(func.count()).select_from(StoredFile).where(*_notice_files_clause(notice))) or 0


def _decide(notice: SubmissionDisplayDateNotice, status: str, user_id: int | None, *, failed: int = 0) -> None:
    now = _now()
    notice.status = status
    notice.decided_at = now
    notice.decided_by = user_id
    notice.failed_count = failed
    notice.updated_at = now


def confirm(notices: list[SubmissionDisplayDateNotice], *, user_id: int | None) -> int:
    """«Bestätigen»: so lassen. Nur offene Hinweise; Rückgabe: Zahl der bestätigten."""
    done = 0
    for notice in notices:
        if notice.status == ACTIONABLE_STATUS:
            _decide(notice, "confirmed", user_id)
            done += 1
    return done


def undo(
    db: Session, notices: list[SubmissionDisplayDateNotice], *, user_id: int | None, max_level: int | None = None
) -> tuple[int, int]:
    """«Rückgängig»: Anzeigedatum der Bilder entfernen - es gilt wieder ihr eigenes Datum (EXIF,
    Schätzung, Uploadtag). Nur offene Hinweise und nur Bilder bis ``max_level``; bleiben verborgene
    Bilder übrig, bleibt der Hinweis offen (für eine Person mit höherer Stufe). Rückgabe: (Hinweise,
    Bilder). Committet nicht."""
    notices_done = files_done = 0
    for notice in notices:
        if notice.status != ACTIONABLE_STATUS:
            continue
        result = db.execute(
            update(StoredFile)
            .where(*_notice_files_clause(notice, max_level))
            .values(display_date=None)
            .execution_options(synchronize_session=False)
        )
        files_done += result.rowcount or 0
        if _remaining(db, notice) == 0:
            _decide(notice, "undone", user_id)
        notices_done += 1
    return notices_done, files_done


def mark_capture_written(notice: SubmissionDisplayDateNotice, *, user_id: int | None, failed: int) -> None:
    _decide(notice, "capture_written", user_id, failed=failed)


def target_dates(notices: list[SubmissionDisplayDateNotice]) -> set[date]:
    return {notice.target_date for notice in notices}
