"""Aufbewahrungsfristen je Verein (Datenschutz-Audit G, Umsetzungsplan Paket 8).

Der Verein legt fest, wie lange Einreichungen der Abgabebox nach Abgabeschluss bleiben, wann
ehemalige Mitglieder deaktiviert werden und ab wann alte Galeriebilder ohne Album und Termin zur
Löschung vorgeschlagen werden. Alles ist standardmässig aus.

Der Job ``retention_proposals`` legt Vorschläge an; der Mandanten-Admin bestätigt oder verwirft sie
unter Mandanten-Einstellungen → Aufbewahrung. Mit ``auto_apply`` setzt der Job Einreichungen und
ehemalige Mitglieder direkt um; Galeriebilder bleiben immer ein Vorschlag.

Ausgeführt wird über die bestehenden Löschpfade (deletion_service / FileEraser, Paket 2) samt
Löschjournal (Paket 4) und Audit-Log (Paket 3). Ehemalige Mitglieder werden nur deaktiviert:
Login aus, Sitzungen beendet, alle Daten bleiben.
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, select, text as sql
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.trash_scope import include_trashed
from app.models import RetentionProposal, StoredFile, SubmissionUpload, TenantRetentionPolicy
from app.services import contact_exit_blockers, finance_archive_service, finance_retention_service

_logger = logging.getLogger(__name__)

# auto_apply setzt diese Arten direkt um (Galerie/Finanzen bleiben immer Vorschlag).
AUTO_KINDS = ("submission_upload", "contact_exit")
_MAX_PER_RULE = 2000


def get_policy(db: Session, tenant_id: int) -> TenantRetentionPolicy:
    policy = db.get(TenantRetentionPolicy, tenant_id)
    # Finanz-Aufbewahrung ist Pflicht (>= 10 Jahre), auch ohne gespeicherte Zeile.
    return policy if policy is not None else TenantRetentionPolicy(tenant_id=tenant_id, auto_apply=False, finance_years=10)


def save_policy(db: Session, tenant_id: int, values: dict[str, Any]) -> TenantRetentionPolicy:
    # Erstes Speichern zweimal gleichzeitig (Doppelklick, zwei Admins): «gibt es die Zeile?» und
    # danach einfügen scheiterte für die zweite Anfrage am Primärschlüssel (500). Zeile anlegen,
    # falls sie fehlt, dann gesperrt und frisch lesen - die spätere Anfrage wartet und gewinnt.
    db.execute(insert(TenantRetentionPolicy).values(tenant_id=tenant_id).on_conflict_do_nothing(index_elements=["tenant_id"]))
    policy = db.scalar(
        select(TenantRetentionPolicy).where(TenantRetentionPolicy.tenant_id == tenant_id).with_for_update().execution_options(populate_existing=True)
    )
    for key in ("submissions_months", "unlinked_gallery_years", "contact_history_months", "contact_exit_months", "finance_years", "auto_apply"):
        if key in values:
            setattr(policy, key, values[key])
    policy.updated_at = datetime.now(UTC)
    db.flush()
    return policy


# ── Vorschläge ───────────────────────────────────────────────────────────


def _candidates(db: Session, policy: TenantRetentionPolicy, *, only: tuple[str, int] | None = None) -> list[dict[str, Any]]:
    """Fällige Daten nach der aktuellen Regel. ``only=(kind, subject_id)``: nur diesen einen Eintrag
    prüfen (vor dem Umsetzen eines Vorschlags) - dann zählt auch eine Datei im Papierkorb."""
    kind, subject = only if only is not None else (None, None)
    params = {"t": policy.tenant_id, "limit": _MAX_PER_RULE, "subject": subject}
    found: list[dict[str, Any]] = []
    if policy.submissions_months and kind in (None, "submission_upload"):
        rows = db.execute(sql("""
            SELECT * FROM (
                -- Abgabeschluss: Stichtag der Abgabe, bei Terminen Termindatum plus Tage danach
                SELECT u.id, a.title, e.title AS event_title, e.event_date,
                       COALESCE(a.deadline, e.event_date + COALESCE(a.offset_days_after, 0)) AS ref
                FROM submission_upload u
                JOIN submission_assignment a ON a.id = u.assignment_id
                LEFT JOIN event e ON e.id = u.event_id
                WHERE a.tenant_id = :t
            ) c
            WHERE c.ref IS NOT NULL AND c.ref < CAST(now() - make_interval(months => :months) AS date)
              AND (CAST(:subject AS bigint) IS NULL OR c.id = :subject)
            ORDER BY c.ref, c.id LIMIT :limit
        """), {**params, "months": policy.submissions_months}).mappings().all()
        for r in rows:
            element = " ".join(part for part in (r["event_date"].strftime("%d.%m.%Y") if r["event_date"] else None, r["event_title"]) if part)
            found.append({"kind": "submission_upload", "subject_id": r["id"], "label": " – ".join(p for p in (r["title"], element) if p), "reference_date": r["ref"]})
    if policy.unlinked_gallery_years and kind in (None, "gallery_image"):
        rows = db.execute(sql("""
            SELECT s.id, s.original_name, CAST(COALESCE(s.capture_corrected_at, s.exif_taken_at, s.created_at) AS date) AS ref
            FROM gallery_image g JOIN stored_file s ON s.id = g.stored_file_id
            WHERE g.tenant_id = :t AND g.event_id IS NULL AND g.submission_assignment_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM photo_album_item i WHERE i.file_id = s.public_id)
              AND (s.deleted_at IS NULL OR CAST(:subject AS bigint) IS NOT NULL)
              AND (CAST(:subject AS bigint) IS NULL OR s.id = :subject)
              AND s.created_at < now() - make_interval(years => :years)
            ORDER BY s.created_at, s.id LIMIT :limit
        """), {**params, "years": policy.unlinked_gallery_years}).mappings().all()
        found += [{"kind": "gallery_image", "subject_id": r["id"], "label": r["original_name"], "reference_date": r["ref"]} for r in rows]
    # Kontaktdaten Ausgetretener (P7): Person vor mehr als contact_exit_months Monaten ausgetreten,
    # die noch Werte in person_contact (ausser Übername) oder Kontakt-Verlaufszeilen hat. subject_id
    # = Personen-ID. Personen mit Sperrgrund (contact_exit_blockers, z. B. offene Rechnungen) raus.
    if policy.contact_exit_months and kind in (None, "contact_exit"):
        rows = db.execute(sql("""
            SELECT u.id, u.display_name, u.left_at
            FROM app_user u
            WHERE u.tenant_id = :t
              AND u.left_at IS NOT NULL
              AND u.left_at < (CAST(:today AS date) - make_interval(months => :months))
              AND (CAST(:subject AS bigint) IS NULL OR u.id = :subject)
              AND (
                    EXISTS (
                        SELECT 1 FROM person_contact pc
                        WHERE pc.tenant_id = u.tenant_id AND pc.user_id = u.id
                          AND (pc.birthdate IS NOT NULL OR pc.phone_mobile IS NOT NULL OR pc.phone_other IS NOT NULL
                               OR pc.address_extra IS NOT NULL OR pc.street IS NOT NULL OR pc.zip IS NOT NULL
                               OR pc.town IS NOT NULL OR pc.country IS NOT NULL)
                    )
                 OR EXISTS (
                        -- Nur echter Verlauf macht zum Kandidaten; die Nachweiszeilen des Löschlaufs
                        -- (source='retention', ohne Werte) nicht - sonst bliebe die Person ewig fällig.
                        SELECT 1 FROM person_contact_change ch
                        WHERE ch.tenant_id = u.tenant_id AND ch.user_id = u.id
                          AND ch.field <> 'nickname' AND ch.source <> 'retention'
                    )
              )
            ORDER BY u.left_at, u.id LIMIT :limit
        """), {**params, "months": policy.contact_exit_months, "today": _swiss_today()}).mappings().all()
        blocked = contact_exit_blockers.blocked_user_ids(db, policy.tenant_id, {r["id"] for r in rows})
        for r in rows:
            if r["id"] in blocked:
                continue
            found.append({"kind": "contact_exit", "subject_id": r["id"], "label": r["display_name"], "reference_date": r["left_at"]})
    # Finanzdaten abgeschlossener Geschäftsjahre (FX, 1790), über ALLE Bücher des Mandanten. Immer
    # aktiv (Pflichtfrist >= 10 Jahre); nie auto_apply (nicht in AUTO_KINDS).
    if policy.finance_years and kind in (None, finance_retention_service.KIND):
        only_subject = subject if kind == finance_retention_service.KIND else None
        found += finance_retention_service.due_fiscal_years(db, policy.tenant_id, policy.finance_years, only=only_subject)
    # Finanz-Archiv (1.19 B0): importierte Altjahre mit derselben Finanzfrist, nie auto_apply (nicht in AUTO_KINDS).
    if policy.finance_years and kind in (None, finance_archive_service.KIND_RETENTION):
        only_subject = subject if kind == finance_archive_service.KIND_RETENTION else None
        found += finance_archive_service.due_batches(db, policy.tenant_id, policy.finance_years, only=only_subject)
    return found


def refresh_proposals(db: Session, tenant_id: int) -> int:
    """Neue Vorschläge für einen Mandanten anlegen; bestehende (auch verworfene) bleiben."""
    policy = db.get(TenantRetentionPolicy, tenant_id)
    if policy is None:
        return 0
    created = 0
    for candidate in _candidates(db, policy):
        result = db.execute(
            insert(RetentionProposal).values(tenant_id=tenant_id, **candidate).on_conflict_do_nothing(constraint="uq_retention_proposal_subject")
        )
        created += result.rowcount or 0
    db.flush()
    return created


def run_job(db: Session) -> dict[str, int]:
    """Job retention_proposals (täglich): Vorschläge je Mandant, bei auto_apply direkt umsetzen."""
    from app.core.error_log import record_system_error

    result = {"tenants": 0, "proposed": 0, "applied": 0, "failed": 0, "partners_anonymized": 0, "parent_partners_deleted": 0,
              "partner_contacts_anonymized": 0}
    _partner_retention(db, result)
    tenant_ids = list(db.scalars(select(TenantRetentionPolicy.tenant_id)))
    for tenant_id in tenant_ids:
        try:
            result["proposed"] += refresh_proposals(db, tenant_id)
            db.commit()
            policy = db.get(TenantRetentionPolicy, tenant_id)
            if policy is not None and policy.auto_apply:
                ids = list(db.scalars(select(RetentionProposal.id).where(
                    RetentionProposal.tenant_id == tenant_id, RetentionProposal.status == "open", RetentionProposal.kind.in_(AUTO_KINDS)
                )))
                outcome = decide(db, tenant_id, ids, action="apply", user_id=None)
                result["applied"] += outcome["applied"]
                result["failed"] += outcome["failed"]
            result["tenants"] += 1
        except Exception as exc:  # noqa: BLE001 - ein Mandant bricht den Lauf für die anderen nicht ab
            db.rollback()
            _logger.exception("Aufbewahrung: Mandant %s fehlgeschlagen", tenant_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            result["failed"] += 1
    return result


def _partner_retention(db: Session, result: dict[str, int]) -> None:
    """Geschäftspartner (1.19 GP3, Fristen-Entscheid 22.12.2026): Privatpersonen ohne Rechnung und
    Änderung seit der Finanz-Aufbewahrungsfrist (mindestens 10 Jahre) automatisch anonymisieren - für
    ALLE Mandanten mit Partnern, auch ohne gespeicherte Aufbewahrungsregel (die Frist ist Pflicht).
    Dazu die 12-Monats-Regel (1.19 GP4): Eltern-Partner ohne Rechnung, deren Kinder alle seit mehr als 12
    Monaten ausgetreten oder gelöscht sind, werden gelöscht (``partner_payer_service.apply_parent_retention``).
    Archivierte Ansprechpersonen werden zwei Jahre nach der Archivierung anonymisiert, die Firma bleibt
    (``partner_crm_service.apply_contact_retention``, Entscheid 30.12.2026). Kein Vorschlag, kein Knopf (Regel «keine Bereinigungsknöpfe»). Je Mandant eigener Commit."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope
    from app.models.partner_entities import BusinessPartner
    from app.services import business_partner_service, partner_crm_service, partner_payer_service

    tenant_ids = list(db.scalars(
        select(BusinessPartner.tenant_id).where(BusinessPartner.anonymized_at.is_(None)).distinct()
    ))
    for tenant_id in tenant_ids:
        try:
            years = get_policy(db, tenant_id).finance_years or 10
            with tenant_scope(db, tenant_id):
                result["partners_anonymized"] += business_partner_service.apply_retention(db, tenant_id, years=years)
                result["parent_partners_deleted"] += partner_payer_service.apply_parent_retention(db, tenant_id)
                result["partner_contacts_anonymized"] += partner_crm_service.apply_contact_retention(db, tenant_id)
                db.commit()
        except Exception as exc:  # noqa: BLE001 - ein Mandant bricht den Lauf für die anderen nicht ab
            db.rollback()
            _logger.exception("Aufbewahrung Geschäftspartner: Mandant %s fehlgeschlagen", tenant_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            result["failed"] += 1


# ── Entscheiden ──────────────────────────────────────────────────────────


def list_open(db: Session, tenant_id: int, limit: int = 500) -> list[RetentionProposal]:
    return list(db.scalars(
        select(RetentionProposal).where(RetentionProposal.tenant_id == tenant_id, RetentionProposal.status == "open")
        .order_by(RetentionProposal.kind, RetentionProposal.reference_date, RetentionProposal.created_at).limit(limit)
    ))


def decide(db: Session, tenant_id: int, proposal_ids: list[uuid.UUID], *, action: str, user_id: int | None) -> dict[str, int]:
    """Vorschläge umsetzen oder verwerfen. Nur offene Vorschläge des eigenen Mandanten; jeder wird
    einzeln committet, damit ein Fehler die übrigen nicht zurückrollt."""
    from app.core.error_log import record_system_error
    from app.services.audit_service import AuditService

    result = {"applied": 0, "dismissed": 0, "failed": 0, "missing": 0}
    for proposal_id in proposal_ids:
        # Gesperrt: Job (Automatik) und Person entscheiden nie gleichzeitig über denselben Vorschlag.
        proposal = db.scalar(select(RetentionProposal).where(
            RetentionProposal.id == proposal_id, RetentionProposal.tenant_id == tenant_id, RetentionProposal.status == "open"
        ).with_for_update())
        if proposal is None:
            result["missing"] += 1
            continue
        kind, subject_id = proposal.kind, proposal.subject_id
        if action == "apply" and not _still_due(db, tenant_id, kind, subject_id):
            # Veraltet (Regel gelockert, Bild inzwischen verknüpft, Frist verschoben): nicht löschen.
            # Der Vorschlag verschwindet; ist der Eintrag später wieder fällig, entsteht ein neuer.
            db.delete(proposal)
            db.commit()
            result["missing"] += 1
            continue
        try:
            if action == "apply":
                # Aufbewahrung löscht endgültig - auch eine inzwischen in den Papierkorb gelegte Datei.
                with include_trashed(db):
                    _apply(db, tenant_id, kind, subject_id)
            proposal = db.get(RetentionProposal, proposal_id)
            if proposal is not None:
                proposal.status = "applied" if action == "apply" else "dismissed"
                proposal.decided_at, proposal.decided_by = datetime.now(UTC), user_id
            AuditService().log(
                db, action=f"retention.{'applied' if action == 'apply' else 'dismissed'}", tenant_id=tenant_id, actor_user_id=user_id,
                entity_type=kind, entity_id=subject_id, details={"automatic": user_id is None},
            )
            db.commit()
            result["applied" if action == "apply" else "dismissed"] += 1
        except Exception as exc:  # noqa: BLE001 - einzelner Vorschlag; Fehler ins Fehlerprotokoll, Rest läuft weiter
            db.rollback()
            _logger.exception("Aufbewahrung: Vorschlag %s fehlgeschlagen", proposal_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            result["failed"] += 1
    return result


def _still_due(db: Session, tenant_id: int, kind: str, subject_id: int) -> bool:
    """Gilt der Vorschlag nach der AKTUELLEN Regel und dem aktuellen Stand noch? Vorschläge sind
    Tage alt; bis zum Umsetzen kann die Regel gelockert oder das Bild verknüpft worden sein."""
    policy = db.get(TenantRetentionPolicy, tenant_id)
    return policy is not None and bool(_candidates(db, policy, only=(kind, subject_id)))


def _apply(db: Session, tenant_id: int, kind: str, subject_id: int) -> None:
    from app.services import erasure_journal

    if kind == "submission_upload":
        from app.models import SubmissionAssignment

        upload = db.scalar(
            select(SubmissionUpload).join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
            .where(SubmissionUpload.id == subject_id, SubmissionAssignment.tenant_id == tenant_id)
        )
        if upload is None:
            return
        from app.models import SubmissionUploadFile
        from app.services import deletion_service
        from app.services.file_service import FileService

        rows = db.execute(
            select(SubmissionUploadFile, StoredFile)
            .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
            .where(SubmissionUploadFile.upload_id == upload.id)
        ).all()
        if rows:
            # Löscht Dateien samt Vorschau/Album-Einträgen und die leere Einreichung (mit Journal).
            deletion_service.delete_submission_files(db, [(row[0], row[1]) for row in rows], file_service=FileService())
        else:
            erasure_journal.record(db, "submission_upload", upload.public_id, tenant_id=tenant_id)
            db.delete(upload)
            db.flush()
        return
    if kind == "gallery_image":
        stored = db.scalar(select(StoredFile).where(StoredFile.id == subject_id, StoredFile.tenant_id == tenant_id))
        if stored is not None:
            # Galerie-Verweise lösen, dann FileEraser (journalisiert); anderswo verwendete Dateien bleiben.
            erasure_journal.erase_gallery_file(db, stored)
        return
    if kind == "contact_exit":
        # Adresse/Telefon/Geburtsdatum der Person leeren und deren Verlauf löschen (P7). Übername,
        # Name, E-Mail und Journal bleiben. Weg über den einzigen Schreibpfad person_contact_service.
        from app.services import person_contact_service

        try:
            person_contact_service.apply_contact_exit(db, tenant_id=tenant_id, user_id=subject_id)
        except LookupError:
            # Person gelöscht oder nicht im Mandanten: nichts zu tun (kein Existenz-Orakel).
            return
        return
    if kind == finance_retention_service.KIND:
        # Finanzdaten des Geschäftsjahres (Rechnungen, Zahlungen, Kontoauszugzeilen, Belege) löschen;
        # das Journal bleibt. Mandanten- und buchscharf, idempotent.
        finance_retention_service.delete_fiscal_year_data(db, tenant_id, subject_id)
        return
    if kind == finance_archive_service.KIND_RETENTION:
        # Archivstapel samt Zeilen löschen (mandantenscharf, idempotent; berührt die Buchhaltung nie)
        finance_archive_service.delete_batch(db, tenant_id, subject_id)
        return
    raise ValueError(f"Unbekannte Art: {kind}")


def drop_contact_exit_proposals(db: Session, tenant_id: int, user_id: int) -> int:
    """Wiedereintritt (``_newly_returned``): offene oder abgelehnte ``contact_exit``-Vorschläge dieser
    Person entfernen, damit ein späterer Austritt wieder einen frischen Vorschlag erzeugt (bereits
    umgesetzte ``applied`` bleiben als Nachweis). Committet NICHT - der Aufrufer committet mit dem
    Rest der Mutation. Gibt die Anzahl entfernter Vorschläge zurück."""
    result = db.execute(delete(RetentionProposal).where(
        RetentionProposal.tenant_id == tenant_id,
        RetentionProposal.subject_id == user_id,
        RetentionProposal.kind == "contact_exit",
        RetentionProposal.status.in_(("open", "dismissed")),
    ))
    return int(result.rowcount or 0)


# ── Plattform: Offboarding ───────────────────────────────────────────────


def _swiss_today() -> date:
    """Heute in Schweizer Zeit (Container laufen in UTC; zwischen 00 und 02 Uhr lag die Frist sonst daneben)."""
    from app.services.todo_fine_service import today

    return today()


def offboarding_due(db: Session, *, grace_days: int, today: date | None = None) -> list[dict[str, Any]]:
    """Mandanten, deren Vertragsende plus Exportfenster vorbei ist (Plattform-Admin löscht von Hand)."""
    rows = db.execute(sql("""
        SELECT public_id, name, contract_ends_on FROM tenant
        WHERE contract_ends_on IS NOT NULL AND contract_ends_on + make_interval(days => :days) < CAST(:today AS date)
        ORDER BY contract_ends_on
    """), {"days": grace_days, "today": today or _swiss_today()}).mappings().all()
    return [dict(row) for row in rows]
