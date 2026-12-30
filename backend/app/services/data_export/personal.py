"""Datenauskunft je Person (DSG Art. 25/28, DSGVO Art. 15/20; Datenschutz-Audit PRIV-006, Paket 5).

Gesucht wird über die ID der Person (Teilnehmer und Konto sind seit 0108 dieselbe Identität), nicht
über den Namen. Aus Listen mit mehreren Personen (Anwesenheit, Ein-/Austritte) kommt nur die
eigene Zeile. Erwähnungen im Freitext werden per Namenssuche gefunden; je Fundstelle kommt nur der Satz mit der
Erwähnung, Namen anderer Personen des Mandanten sind geschwärzt (DSG Art. 26, DSGVO Art. 15 Abs. 4).
Welche Protokolle durchsucht werden, hängt davon ab, wer die Auskunft auslöst (``MentionAccess``):
die Person selbst (Selbstbedienung) nur abgeschlossene Protokolle, die sie lesen darf; eine formelle
Auskunft durch ein Konto mit participants.export alle Protokolle des Mandanten inkl. Entwürfe.

Ergebnis: ZIP mit ``Auskunft.xlsx`` (ein Blatt je Bereich), ``daten.json`` (dieselben Daten
maschinenlesbar) und ``LIESMICH.txt``. Zugangsdaten (Passwort-Hash, MFA-Geheimnisse, Tokens)
gehören nie hinein.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text as sql
from sqlalchemy.orm import Session

from app.documents.strings import normalize_language, text
from app.models import AppUser, Tenant
from app.services.todo_fine_service import today  # Schweizer «heute», nie date.today() in UTC
from app.services.data_export import workbook
from app.services.data_export.archive import EncryptedZip, safe_name
from app.core.sql_like import contains_pattern
from app.services.event_labels import INTERNAL as _EVENT_TITLE_MAX_LEVEL

_MAX_MENTIONS = 500
# Ein «Satz» ohne Satzzeichen kann ein ganzer Absatz sein - dann nur ein Fenster um die Erwähnung.
_MAX_SENTENCE = 300
_SENTENCE_WINDOW = 120
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+|\n+")
_MIN_REDACT = 2
FINAL_STATUS = "abgeschlossen"  # wie access_service.FINAL_PROTOCOL_STATUS


@dataclass(frozen=True)
class MentionAccess:
    """Welche Protokolltexte die Erwähnungssuche durchsucht.

    ``formal=True``: formelle Auskunft (participants.export) - alle Protokolle des Mandanten inkl.
    Entwürfe. Sonst Selbstbedienung: nur abgeschlossene Protokolle und davon nur die, die die
    Person lesen darf (``protocol_ids`` bei eingeschränkten Lesern, ``readable=False`` ohne
    meetings.read). Ohne MentionAccess durchsucht ``collect`` nichts (fail closed)."""

    formal: bool
    readable: bool = True
    protocol_ids: frozenset[int] | None = None

    @property
    def kind(self) -> str:
        return "formal_request" if self.formal else "self_service"


FORMAL_REQUEST = MentionAccess(formal=True)


def self_service_access(db: Session, actor) -> MentionAccess:
    """Selbstbedienung: dieselbe Leseregel wie AccessService.protocol_read_scope, zusätzlich nur
    abgeschlossene Protokolle (auch mit meetings.read_drafts keine Entwürfe)."""
    from app.services.access_service import AccessService

    from sqlalchemy import select

    from app.models import Protocol

    scope = AccessService().protocol_read_scope(db, actor)
    if scope is None:
        return MentionAccess(formal=False)
    if scope.tenant_id is None or scope.mode == "none":
        return MentionAccess(formal=False, readable=False)
    # Lesbare abgeschlossene Protokolle als feste Liste - dieselbe Regel wie die App inkl.
    # Lesekreisen (K2): ein Protokoll mit Kreis nur für Mitglieder
    readable = db.scalars(select(Protocol.id).where(scope.only_final().condition(Protocol)))
    return MentionAccess(formal=False, protocol_ids=frozenset(readable))
_MAX_EVENTS = 1000


def _content_readable(access: MentionAccess | None, protocol_id: int, status: str | None) -> bool:
    """Darf die Auskunft Inhalte (Titel) dieses Protokolls zeigen? Formelle Auskunft: alle;
    Selbstbedienung: wie die Erwähnungssuche nur abgeschlossene, lesbare Protokolle; ohne
    MentionAccess (interne Aufrufe) nichts (fail closed)."""
    if access is None:
        return False
    if access.formal:
        return True
    if not access.readable or status != FINAL_STATUS:
        return False
    return access.protocol_ids is None or protocol_id in access.protocol_ids


def _t(lang: str, key: str, **params: object) -> str:
    return text(lang, f"dataExport.{key}", **params)


def _rows(db: Session, statement: str, params: dict[str, Any]) -> list:
    return list(db.execute(sql(statement), params).mappings().all())


def collect(
    db: Session, person: AppUser, *, mentions: MentionAccess | None = None, absence_reasons: bool = False,
    contact_details: bool = False, assistant_history: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Alle Daten der Person, gegliedert nach Bereich. Werte sind JSON-fähig oder date/datetime.
    Erwähnungen nur mit ``mentions`` (wer die Auskunft auslöst, siehe MentionAccess)."""
    pid, tenant_id = person.id, person.tenant_id
    params = {"pid": pid, "tenant_id": tenant_id, "match": json.dumps([{"participant_id": pid}])}
    from app.services.role_service import role_labels

    role = role_labels(db, tenant_id, [pid], person.preferred_language).get(pid, "")
    data: dict[str, list[dict[str, Any]]] = {}

    data["person"] = [{
        "first_name": person.first_name, "last_name": person.last_name, "display_name": person.display_name,
        "email": person.email, "nickname": person.nickname, "role": role, "login_enabled": person.login_enabled, "is_active": person.is_active,
        "joined_at": person.joined_at, "left_at": person.left_at, "preferred_language": person.preferred_language,
        "created_at": person.created_at,
        "fine_tariff": db.scalar(sql("SELECT name FROM fine_tariff_group WHERE id = :gid AND tenant_id = :tenant_id"),
                                 {"gid": person.fine_tariff_group_id, "tenant_id": tenant_id}) if person.fine_tariff_group_id else None,
    }]

    # Kontaktdaten und ihr Verlauf mit alten Werten (1.17): in der Selbstauskunft immer, in einer
    # formellen Auskunft durch Dritte nur mit participants.contact_details (contact_details)
    data["contact"] = []
    data["contact_history"] = []
    if contact_details:
        data["contact"] = [dict(row) for row in _rows(db, """
            SELECT birthdate, phone_mobile, phone_other, address_extra, street, zip, town, country, updated_at
            FROM person_contact WHERE tenant_id = :tenant_id AND user_id = :pid
        """, params)]
        data["contact_history"] = [dict(row) for row in _rows(db, """
            SELECT c.changed_at, c.field, c.old_value, c.new_value, c.source, a.display_name AS actor
            FROM person_contact_change c LEFT JOIN app_user a ON a.id = c.actor_id AND a.tenant_id = c.tenant_id
            WHERE c.tenant_id = :tenant_id AND c.user_id = :pid ORDER BY c.changed_at, c.id
        """, params)]
    else:
        # Übername ist für alle sichtbar: sein Verlauf gehört immer in die Auskunft
        data["contact_history"] = [dict(row) for row in _rows(db, """
            SELECT c.changed_at, c.field, c.old_value, c.new_value, c.source, a.display_name AS actor
            FROM person_contact_change c LEFT JOIN app_user a ON a.id = c.actor_id AND a.tenant_id = c.tenant_id
            WHERE c.tenant_id = :tenant_id AND c.user_id = :pid AND c.field = 'nickname' ORDER BY c.changed_at, c.id
        """, params)]

    # Mitglieder-Import (1.20 I8): alte und neue Werte, die hocX nur für «Rückgängig» 30 Tage merkt; Kontaktfelder
    # wie beim Verlauf nur mit contact_details
    contact_filter = "" if contact_details else " AND c.field IN ('first_name', 'last_name', 'display_name', 'email', 'joined_at', 'nickname')"
    data["import_changes"] = [dict(row) for row in _rows(db, """
        SELECT c.created_at, c.field, c.old_value, c.new_value
        FROM import_batch_change c WHERE c.tenant_id = :tenant_id AND c.user_id = :pid""" + contact_filter + """
        ORDER BY c.created_at, c.id
    """, params)]  # sql-ok: fester Filter aus diesem Modul, Werte gebunden

    data["attendance"] = []
    for row in _rows(db, """
        SELECT p.id AS protocol_id, p.status AS protocol_status, p.protocol_number, p.title, p.protocol_date,
               b.configuration_snapshot_json AS config
        FROM protocol_element_block b
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        WHERE p.tenant_id = :tenant_id AND b.configuration_snapshot_json -> 'attendance_entries' @> CAST(:match AS jsonb)
        ORDER BY p.protocol_date, p.id
    """, params):
        for entry in (row["config"] or {}).get("attendance_entries", []):
            if entry.get("participant_id") == pid:
                # Titel eines Protokolls, das die Person (noch) nicht lesen darf, ist Inhalt des
                # Entwurfs, nicht ihr Datum: in der Selbstbedienung nur Nummer und Datum (R-13)
                title = row["title"] if _content_readable(mentions, row["protocol_id"], row["protocol_status"]) else None
                data["attendance"].append({"protocol": row["protocol_number"], "title": title, "date": row["protocol_date"],
                                           "status": entry.get("status")})
    # Anwesenheit pro Termin (1.16): eigene Rückmeldungen und Status. Den Abmeldegrund (mögliche
    # Gesundheitsangaben) nur in der Selbstauskunft bzw. für wer die Anwesenheit erfasst
    # (absence_reasons), nie in einer formellen Auskunft durch Dritte ohne dieses Recht.
    data["event_attendance"] = [dict(row) for row in _rows(db, """
        SELECT ev.event_date AS date,
               -- Titel nur bis «intern» (K6/K7 wie das Postfach unten): die Auskunft verlässt hocX als Datei
               CASE WHEN GREATEST(ev.classification, ev.classification_min) <= :title_max THEN ev.title END AS title,
               a.rsvp, a.rsvp_at, a.status,
               CASE WHEN :reasons THEN r.category END AS category, CASE WHEN :reasons THEN r.note END AS note
        FROM event_attendance a
        JOIN event ev ON ev.id = a.event_id AND ev.tenant_id = a.tenant_id
        LEFT JOIN event_attendance_reason r ON r.attendance_id = a.id AND r.tenant_id = a.tenant_id
        WHERE a.tenant_id = :tenant_id AND a.participant_id = :pid
        ORDER BY ev.event_date, ev.id
    """, {**params, "reasons": absence_reasons, "title_max": _EVENT_TITLE_MAX_LEVEL})]
    data["membership_changes"] = []
    for row in _rows(db, """
        SELECT p.protocol_number, p.protocol_date, b.configuration_snapshot_json AS config
        FROM protocol_element_block b
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        WHERE p.tenant_id = :tenant_id AND b.configuration_snapshot_json -> 'entries' @> CAST(:match AS jsonb)
        ORDER BY p.protocol_date, p.id
    """, params):
        for entry in (row["config"] or {}).get("entries", []):
            if entry.get("participant_id") == pid:
                data["membership_changes"].append({"protocol": row["protocol_number"], "type": entry.get("type"), "date": entry.get("date")})

    data["fines"] = [dict(row) for row in _rows(db, """
        SELECT p.protocol_number AS protocol, p.protocol_date AS date, f.fine_type AS type, f.amount, a.currency_label AS currency,
               f.status, f.collected_at, f.delete_comment
        FROM attendance_fine f JOIN protocol p ON p.id = f.protocol_id JOIN finance_account a ON a.id = f.account_id
        WHERE p.tenant_id = :tenant_id AND f.participant_id = :pid
        ORDER BY p.protocol_date, f.id
    """, params)]

    # Pendenzen-Bussen (0169): nur fixierte Bussen - laufende sind berechnet, nicht gespeichert
    data["todo_fines"] = [dict(row) for row in _rows(db, """
        SELECT f.task_snapshot AS task, f.due_date, f.completed_on, f.days_late, f.rule_name_snapshot AS rule,
               f.tariff_name_snapshot AS tariff, f.amount, a.currency_label AS currency, f.status, f.collected_at, f.delete_comment
        FROM todo_fine f LEFT JOIN finance_account a ON a.id = f.account_id
        WHERE f.tenant_id = :tenant_id AND f.participant_id = :pid
        ORDER BY f.completed_on, f.id
    """, params)]

    # Rechnungen und Zahlungen (F4/F6, 1.18): eigene Rechnungen (Empfängerin/Empfänger = diese
    # Person), ihre Zahlungen und Erinnerungen. Beträge aus Rappen in Franken. Ausnahme §4.4: eine
    # Rechnung per Mail an die betroffene Person selbst ist kein Export - hier steht sie, wie ihr
    # zusteht, in der eigenen Auskunft. Entwürfe (noch nicht ausgestellt) gehören nicht hinein.
    # Seit 1.19 (GP3) über die eine Regel «Rechnung gehört zu dieser Person» (invoice_service.concerns_person):
    # betrifft sie (subject/recipient) oder ist an ihren Mitglieds-Partner adressiert (sie zahlt).
    # Seit 1.19 GP4 (Entscheid E3 a): Rechnungen, die die Person nur *betreffen* (ein Zahler erhält sie,
    # z. B. die Eltern), erscheinen nur mit Ausstelldatum und Stand offen/bezahlt - ohne Nummer, Betrag,
    # Referenz, Zahlungen und Erinnerungen (das sind Vorgänge des Zahlers). Voll nur, was an sie adressiert ist.
    from sqlalchemy import select as sa_select

    from app.models.entities import Invoice as InvoiceModel
    from app.services.invoice_service import addressed_to_person, concerns_person

    own_invoice_ids = list(db.scalars(
        sa_select(InvoiceModel.id).where(addressed_to_person(tenant_id, pid), InvoiceModel.status != "draft")
    ))
    concerning = list(db.execute(
        sa_select(InvoiceModel.issue_date, InvoiceModel.status, InvoiceModel.currency).where(
            concerns_person(tenant_id, pid), ~addressed_to_person(tenant_id, pid),
            InvoiceModel.status.in_(("issued", "partially_paid", "paid")),
        ).order_by(InvoiceModel.issue_date, InvoiceModel.id)
    ))
    invoice_params = {**params, "ids": own_invoice_ids}
    data["invoices"] = [
        {"number": r["number"], "issue_date": r["issue_date"], "due_date": r["due_date"],
         "total": float(r["total_rappen"]) / 100 if r["total_rappen"] is not None else None,
         "paid": float(r["paid_rappen"]) / 100 if r["paid_rappen"] is not None else None,
         "fees": float(r["fees_rappen"]) / 100, "fees_paid": float(r["fees_paid_rappen"]) / 100,
         "currency": r["currency"], "status": r["status"], "reference": r["reference"]}
        for r in _rows(db, """
            SELECT number, issue_date, due_date, total_rappen, paid_rappen, fees_rappen, fees_paid_rappen, currency, status, reference
            FROM invoice WHERE tenant_id = :tenant_id AND id = ANY(:ids)
            ORDER BY issue_date NULLS LAST, id
        """, invoice_params)
    ] + [
        {"number": None, "issue_date": issue_date, "due_date": None, "total": None, "paid": None, "fees": None,
         "fees_paid": None, "currency": currency,
         "status": "paid" if status == "paid" else "issued", "reference": None}
        for issue_date, status, currency in concerning
    ]
    data["invoice_payments"] = [
        {"number": r["number"], "paid_on": r["paid_on"],
         "amount": float(r["amount_rappen"]) / 100 if r["amount_rappen"] is not None else None,
         "currency": r["currency"], "source": r["source"]}
        for r in _rows(db, """
            SELECT i.number, p.paid_on, p.amount_rappen + p.fee_rappen AS amount_rappen, i.currency, p.source
            FROM invoice_payment p JOIN invoice i ON i.id = p.invoice_id AND i.tenant_id = p.tenant_id
            WHERE i.tenant_id = :tenant_id AND i.id = ANY(:ids)
            ORDER BY p.paid_on, p.id
        """, invoice_params)
    ]
    data["invoice_reminders"] = [dict(row) for row in _rows(db, """
        SELECT i.number, rem.level, rem.status, rem.created_at, rem.sent_at
        FROM invoice_reminder rem JOIN invoice i ON i.id = rem.invoice_id AND i.tenant_id = rem.tenant_id
        WHERE i.tenant_id = :tenant_id AND i.id = ANY(:ids)
        ORDER BY i.id, rem.level
    """, invoice_params)]

    # Geschäftspartner (1.19 GP1): der Partner-Datensatz des Mitglieds (z. B. als Lieferant), falls vorhanden.
    # Name/Adresse stehen nicht dort (ein Adressstamm), sondern oben bei Person/Kontaktdaten.
    from app.services.business_partner_service import member_partner_rows

    data["business_partner"] = member_partner_rows(db, tenant_id, pid)
    # Zahler-Zuordnungen (1.19 GP4): wer für die Person zahlt (nur Partnernummer, keine Daten Dritter) und
    # für wen sie als Geschäftspartner zahlt
    from app.services.partner_payer_service import disclosure_rows_for_member

    data["payer_links"] = disclosure_rows_for_member(db, tenant_id, pid)

    # Projekte (1.19 P1), die die Person leitet oder stellvertritt (ohne Beschreibung: kann Dritte nennen)
    from app.services.project_service import person_rows as project_person_rows

    data["projects"] = project_person_rows(db, tenant_id, pid)

    # Eigene Zeiteinträge (1.19 P6), ohne Satz/Betrag und ohne Zurückweisungs-/Korrekturbegründungen Dritter
    from app.services.time_service import person_rows as time_person_rows

    data["time_entries"] = time_person_rows(db, tenant_id, pid)

    # Versandprotokoll der Benachrichtigungen (Migration 0170, 90 Tage aufbewahrt)
    data["notifications"] = [dict(row) for row in _rows(db, """
        SELECT n.kind, n.status, n.created_at, n.sent_at
        FROM notification n WHERE n.tenant_id = :tenant_id AND n.recipient_id = :pid ORDER BY n.created_at, n.id
    """, params)]

    # Benachrichtigungen in der App (1.11, Migration 0540, 90 Tage aufbewahrt)
    # Titel wie in der App nach der Stufe des Objekts (K7, classification.mask_for_read): die Auskunft
    # verlässt hocX als Datei, vertrauliche Titel gehören nicht hinein
    from app.models import InboxItem
    from app.services import notification_classification as classification

    inbox_rows = list(db.scalars(
        select(InboxItem).where(InboxItem.tenant_id == params["tenant_id"], InboxItem.user_id == params["pid"])
        .order_by(InboxItem.created_at, InboxItem.id)
    ))
    shown = classification.mask_for_read(db, inbox_rows)
    data["inbox"] = [
        {"kind": row.kind, "title": shown[row.id][0], "created_at": row.created_at, "read_at": row.read_at, "resolved_at": row.resolved_at}
        for row in inbox_rows
    ]

    # Alle Pendenzen der Person, bewusst ohne Sichtbarkeitsregel (todo_visibility) - Entscheid
    # Querreview 1.14 (10.12.2026): Auskunft über die eigenen Daten (DSG/DSGVO) umfasst jede Pendenz,
    # die die Person trägt, auch aus noch nicht lesbaren Entwürfen. Für eine andere Person stellt die
    # Auskunft nur aus, wer Personendaten exportieren darf (participants.export, Administration).
    # Test: test_review_1_14_todo_exports.py.
    data["todos"] = [dict(row) for row in _rows(db, """
        SELECT DISTINCT t.id AS ref, t.task, t.due_date, s.code AS status, t.completed_at, p.protocol_number AS protocol, t.notes
        FROM protocol_todo t
        JOIN todo_status s ON s.id = t.todo_status_id
        LEFT JOIN protocol_element_block b ON b.id = t.protocol_element_block_id
        LEFT JOIN protocol_element e ON e.id = b.protocol_element_id
        LEFT JOIN protocol p ON p.id = e.protocol_id
        WHERE t.tenant_id = :tenant_id
          AND (t.assigned_participant_id = :pid OR t.assigned_user_id = :pid
               OR EXISTS (SELECT 1 FROM protocol_todo_assignee x WHERE x.protocol_todo_id = t.id AND x.participant_id = :pid))
        ORDER BY t.due_date NULLS LAST, t.id
    """, params)]
    for todo in data["todos"]:
        todo.pop("ref", None)

    # Selbst erfasste Anliegen (0153) - die Erstellerin bzw. der Ersteller steht in der Liste.
    data["agenda_items"] = [dict(row) for row in _rows(db, """
        SELECT a.title, a.body AS text, t.name AS template, a.scheduled_month AS month, a.created_at,
               p.protocol_number AS protocol
        FROM agenda_item a
        JOIN template t ON t.id = a.template_id
        LEFT JOIN protocol p ON p.id = a.protocol_id
        WHERE a.tenant_id = :tenant_id AND a.created_by = :pid
        ORDER BY a.created_at, a.id
    """, params)]

    # Selbst ausgelöste Upload-Vorgänge (Upload-Verlauf, 0250) - ohne Dateinamen (die stehen bei «files»)
    data["uploads"] = [dict(row) for row in _rows(db, """
        SELECT j.channel, j.created_at, j.status, j.total, j.uploaded, j.duplicates, j.rejected + j.infected + j.failed AS rejected
        FROM upload_job j WHERE j.tenant_id = :tenant_id AND j.created_by = :pid ORDER BY j.created_at, j.id
    """, params)]

    # Datenschutz-Entscheid F-6 (1.6): eigene Upload-Einträge je Datei, eigene Datei-Importe
    # (Quellpfade) und eigene Datumskorrekturen - wie im Vereinsexport, nur die der Person.
    data["upload_items"] = [dict(row) for row in _rows(db, """
        SELECT j.created_at, j.channel, i.original_name AS name, i.status, i.reason_code AS reason, i.size_bytes
        FROM upload_job_item i JOIN upload_job j ON j.id = i.upload_job_id AND j.tenant_id = i.tenant_id
        WHERE j.tenant_id = :tenant_id AND j.created_by = :pid ORDER BY j.created_at, j.id, i.position, i.id
    """, params)]

    data["import_items"] = [dict(row) for row in _rows(db, """
        SELECT j.created_at, j.source, i.path, i.status, i.result_code AS reason, i.estimated_date
        FROM import_item i JOIN import_job j ON j.id = i.job_id AND j.tenant_id = i.tenant_id
        WHERE j.tenant_id = :tenant_id AND j.requested_by = :pid ORDER BY j.created_at, j.id, i.path
    """, params)]

    data["capture_changes"] = [
        {
            "created_at": row["created_at"], "mode": row["mode"], "name": row["name"],
            "before": _capture_text(row["prev_corrected_at"], row["prev_has_time"]),
            "after": _capture_text(row["new_corrected_at"], row["new_has_time"]), "undone_at": row["undone_at"],
        }
        for row in _rows(db, """
            SELECT b.created_at, b.mode, b.undone_at, f.original_name AS name,
                   i.prev_corrected_at, i.prev_has_time, i.new_corrected_at, i.new_has_time
            FROM capture_change_item i
            JOIN capture_change_batch b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
            JOIN stored_file f ON f.id = i.stored_file_id AND f.tenant_id = i.tenant_id
            WHERE b.tenant_id = :tenant_id AND b.created_by = :pid ORDER BY b.created_at, b.id, i.id
        """, params)
    ]

    data["finance_archive_imports"] = [dict(row) for row in _rows(db, """
        SELECT b.imported_at AS created_at, fb.name AS book, b.year_label AS year, b.source_filename AS name,
               (SELECT count(*) FROM finance_archive_entry e WHERE e.batch_id = b.id AND e.tenant_id = b.tenant_id) AS total
          FROM finance_archive_batch b JOIN finance_book fb ON fb.id = b.book_id AND fb.tenant_id = b.tenant_id
         WHERE b.tenant_id = :tenant_id AND b.imported_by = :pid ORDER BY b.imported_at, b.id
    """, params)]

    # Auslagen (1.20 K13): eigene Auslagen mit Positionen und Entscheid (ohne Belege und ohne Personen Dritter)
    data["expense_claims"] = [dict(row) for row in _rows(db, """
        SELECT c.created_at, c.title, c.status, c.total_rappen / 100.0 AS total, c.payee_iban AS iban,
               (SELECT string_agg(to_char(l.spent_on, 'DD.MM.YYYY') || ' ' || l.description || ' ' || to_char(l.amount_rappen / 100.0, 'FM999999990.00'), '; '
                                  ORDER BY l.position)
                  FROM expense_claim_line l WHERE l.claim_id = c.id AND l.tenant_id = c.tenant_id) AS lines,
               r.reason AS decision_reason, c.decided_at
          FROM expense_claim c
          LEFT JOIN approval_request r ON r.subject_id = c.id AND r.tenant_id = c.tenant_id AND r.kind = 'expense_claim'
         WHERE c.tenant_id = :tenant_id AND c.requested_by = :pid ORDER BY c.created_at, c.id
    """, params)]

    from app.services.data_export.tenant import place_change_rows

    data["place_changes"] = [
        {"created_at": row["at"], "mode": row["mode"], "name": row["original_name"], "before": row["before"],
         "after": row["after"], "undone_at": row["undone_at"]}
        for row in place_change_rows(db, tenant_id, person_id=pid)
    ]

    from app.services.data_export.tenant import protocol_change_rows

    # Änderungsverlauf der Protokolle (Collaboration 1.7): eigene Änderungen, ohne Inhalte
    data["protocol_changes"] = [
        {"created_at": row["created_at"], "protocol": row["protocol_number"], "element": row["element"],
         "block": row["block"], "kind": row["kind"]}
        for row in protocol_change_rows(db, tenant_id, person_id=pid)
    ]

    # Protokolle, bei denen die Person als schreibend erfasst ist (Vier-Augen-Prinzip, E2): nur die
    # eigenen Zeilen und nur Nummer/Datum des Protokolls, ohne Inhalte
    data["protocol_writers"] = [
        {"protocol": row["protocol"], "date": row["date"], "first_written_at": row["first_written_at"]}
        for row in _rows(db, """
            SELECT p.protocol_number AS protocol, p.protocol_date AS date, w.first_written_at
            FROM protocol_writer w JOIN protocol p ON p.id = w.protocol_id AND p.tenant_id = w.tenant_id
            WHERE w.tenant_id = :tenant_id AND w.user_id = :pid
            ORDER BY w.first_written_at, w.protocol_id
        """, params)
    ]

    data["responsibilities"] = [
        {"protocol": row["protocol"], "date": row["date"],
         # Traktandentitel eines nicht lesbaren Entwurfs nicht in der Selbstbedienung (R-13)
         "element": row["element"] if _content_readable(mentions, row["protocol_id"], row["protocol_status"]) else None}
        for row in _rows(db, """
            SELECT p.id AS protocol_id, p.status AS protocol_status, p.protocol_number AS protocol, p.protocol_date AS date,
                   e.element_title_snapshot AS element
            FROM protocol_element e JOIN protocol p ON p.id = e.protocol_id
            WHERE p.tenant_id = :tenant_id AND e.responsible_assignments_snapshot @> CAST(:match AS jsonb)
            ORDER BY p.protocol_date, e.id
        """, params)
    ]

    # Verantwortlich für Elemente von Einzelabgaben (Migration 0198, von Hand zugewiesen)
    data["submission_elements"] = [dict(row) for row in _rows(db, """
        SELECT a.title, m.name, m.window_end AS due_date
        FROM submission_manual_element m JOIN submission_assignment a ON a.id = m.assignment_id
        WHERE m.tenant_id = :tenant_id AND a.tenant_id = :tenant_id
          AND m.responsible_participant_ids @> CAST(:id_array AS jsonb)
        ORDER BY a.title, m.sort_index, m.id
    """, {**params, "id_array": json.dumps([pid])})]

    roles = (("organizer_ids", "organizer"), ("leadership_ids", "leadership"), ("participant_ids", "participant"),
             ("spezial1_ids", "special1"), ("spezial2_ids", "special2"), ("spezial3_ids", "special3"))
    data["events"] = []
    for column, label in roles:
        for row in _rows(db, f"""
            SELECT event_date,
                   CASE WHEN GREATEST(classification, classification_min) <= :title_max THEN title END AS title,
                   CASE WHEN GREATEST(classification, classification_min) <= :title_max THEN location END AS location
            FROM event
            WHERE tenant_id = :tenant_id AND {column} @> CAST(:id_array AS jsonb)
            ORDER BY event_date LIMIT {_MAX_EVENTS}
        """, {**params, "id_array": json.dumps([pid]), "title_max": _EVENT_TITLE_MAX_LEVEL}):  # sql-ok: Spaltenname aus der festen Liste roles
            data["events"].append({"date": row["event_date"], "title": row["title"], "location": row["location"], "role": label})
    data["events"].sort(key=lambda item: (item["date"] or date.min, item["title"] or ""))

    data["templates"] = [dict(row) for row in _rows(db, """
        SELECT t.name AS template, tp.exclude_from_attendance FROM template_participant tp JOIN template t ON t.id = tp.template_id
        WHERE tp.participant_id = :pid ORDER BY t.name
    """, params)]

    data["lists"] = [dict(row) for row in _rows(db, """
        SELECT d.name AS list, e.sort_index + 1 AS position
        FROM list_entry e JOIN list_definition d ON d.id = e.list_definition_id
        WHERE d.tenant_id = :tenant_id AND EXISTS (
            -- alle Spalten des Eintrags (values_json, Migration 0186)
            SELECT 1 FROM jsonb_each(e.values_json) AS v(key, value)
             WHERE v.value ->> 'participant_id' = CAST(:pid AS text)
                OR v.value -> 'participant_ids' @> CAST(:id_array AS jsonb))
        ORDER BY d.name, e.sort_index
    """, {**params, "id_array": json.dumps([pid])})]

    # Funktionen und Zuweisungen aus Profil-Listen (1.17, P3): Zuweisungs-Journal mit Zeiträumen
    # «Seit»: korrigierter Beginn (manual_valid_from, P10) hat Vorrang; von Hand nachgetragene
    # (origin='manual') Zeilen sind ebenfalls enthalten (keine Filterung nach Herkunft).
    data["assignments"] = [dict(row) for row in _rows(db, """
        SELECT d.name AS list, a.label_text AS label, a.column_title AS column_title,
               COALESCE(a.manual_valid_from, a.valid_from) AS valid_from, a.valid_to
        FROM list_assignment a JOIN list_definition d ON d.id = a.list_definition_id AND d.tenant_id = a.tenant_id
        WHERE a.tenant_id = :tenant_id AND a.user_id = :pid
        ORDER BY d.name, COALESCE(a.manual_valid_from, a.valid_from) NULLS FIRST, a.id
    """, params)]

    data["files"] = [dict(row) for row in _rows(db, """
        -- Auskunft (Art. 15): auch Dateien im Papierkorb, sie sind bis zum endgültigen Löschen
        -- noch gespeichert - mit Datum, seit wann sie dort liegen.
        SELECT original_name AS name, mime_type, file_size_bytes AS size_bytes, created_at, COALESCE(capture_corrected_at, exif_taken_at) AS taken_at,
               deleted_at AS trashed_at
        FROM stored_file WHERE tenant_id = :tenant_id AND created_by = :pid ORDER BY created_at
    """, params)]

    data["security"] = [dict(row) for row in _rows(db, """
        SELECT 'mfa' AS kind, factor_type AS detail, label, created_at, last_used_at FROM user_mfa_factor WHERE user_id = :pid
        UNION ALL
        SELECT 'calendar_feed', kind, calendar_name, created_at, last_accessed_at FROM calendar_feed WHERE user_id = :pid
        UNION ALL
        -- Pendenzen in Kalender-Apps (0350): Gerätename, Liste, Zeitpunkte - nie Benutzername/Hash
        SELECT 'caldav_connection', name, list_name, created_at, last_accessed_at FROM caldav_connection WHERE tenant_id = :tenant_id AND user_id = :pid
        UNION ALL
        -- Einmal-Links «Passwort vergessen»/Einladung (Migration 0171): Zweck und Zeitpunkte, nie der Hash
        SELECT 'account_link', purpose, CASE WHEN used_at IS NOT NULL THEN 'used' WHEN revoked_at IS NOT NULL THEN 'revoked' ELSE 'open' END,
               created_at, used_at FROM account_token WHERE tenant_id = :tenant_id AND user_id = :pid
        ORDER BY created_at
    """, params)]

    data["activity"] = [dict(row) for row in _rows(db, """
        SELECT created_at, action, outcome FROM audit_log
        WHERE tenant_id = :tenant_id AND actor_user_id = :pid ORDER BY created_at DESC LIMIT 1000
    """, params)]

    # Auftragsbearbeitungsvertrag (Migration 0331): Annahmen, bei denen das Konto dieser Person als
    # annehmendes Konto gespeichert ist - Version, Zeitpunkt und die damals festgehaltene Rolle.
    data["dpa_acceptances"] = [dict(row) for row in _rows(db, """
        SELECT v.title, v.version, a.accepted_at, a.accepted_role AS role
        FROM tenant_dpa_acceptance a JOIN dpa_version v ON v.id = a.dpa_version_id
        WHERE a.tenant_id = :tenant_id AND a.accepted_by_user_id = :pid
        ORDER BY a.accepted_at
    """, params)]

    # Claude-Zugriff (1.8/1.10, Plan 3 «Löschung»): eigene Verbindungen (ohne Tokens - es gibt nur
    # Hashes) und das eigene Zugriffsprotokoll (90 Tage). Bereiche aus der gespeicherten
    # Konfiguration, keine Objekt-IDs der Filter.
    data["claude_connections"] = []
    for row in _rows(db, """
        SELECT name, status, config, created_at, authorized_at, expires_at, last_used_at, revoked_at, revoke_reason, client_host
        FROM claude_connection WHERE tenant_id = :tenant_id AND user_id = :pid ORDER BY created_at
    """, params):
        item = {key: value for key, value in dict(row).items() if key != "config"}
        item["areas"] = ", ".join(_claude_areas(row["config"]))
        data["claude_connections"].append(item)
    data["claude_access_log"] = [dict(row) for row in _rows(db, """
        SELECT l.at, c.name, l.tool, l.area, l.outcome, l.deny_reason, l.object_count
        FROM claude_access_log l JOIN claude_connection c ON c.id = l.connection_id
        WHERE l.tenant_id = :tenant_id AND l.user_id = :pid ORDER BY l.at DESC LIMIT 5000
    """, params)]

    # Externe Quellen (hitobito, 1.11, Migration 0520): Quelle, ID dort, seit wann verknüpft, zuletzt
    # abgeglichen, welche Felder die Quelle pflegt und welche in hocX übersteuert sind. Nie der Token.
    data["external_links"] = []
    for row in _rows(db, """
        SELECT l.id AS link_id, c.display_name AS connection, c.instance_host AS instance, l.external_id, l.state, l.linked_at,
               l.last_synced_at, l.overrides, l.roles_json, l.applied_values
        FROM integration_person_link l
        JOIN integration_connection c ON c.id = l.connection_id AND c.tenant_id = l.tenant_id
        WHERE l.tenant_id = :tenant_id AND l.app_user_id = :pid ORDER BY l.linked_at
    """, params):
        item = {key: value for key, value in dict(row).items() if key not in ("overrides", "roles_json", "applied_values", "link_id")}
        overrides = [str(value) for value in (row["overrides"] or [])]
        item["overrides"] = ", ".join(overrides)
        item["managed_fields"] = ", ".join(field for field in _HITOBITO_FIELDS if field not in overrides)
        # Gespeicherte Rollen (Gruppe, Typ, Beginn, Ende) und zuletzt übernommene Werte
        item["roles"] = "; ".join(
            " ".join(str(role.get(key) or "") for key in ("type", "group_id", "start_on", "end_on")).strip()
            for role in (row["roles_json"] or []) if isinstance(role, dict)
        )
        item["applied_values"] = ", ".join(f"{key}={value}" for key, value in sorted((row["applied_values"] or {}).items()) if value)
        item["open_decisions"] = "; ".join(
            f"{conflict['kind']}:{conflict['field']} ({conflict['hocx_value'] or ''} / {conflict['external_value'] or ''})"
            for conflict in _rows(db, """
                SELECT kind, field, hocx_value, external_value FROM integration_conflict
                WHERE tenant_id = :tenant_id AND link_id = :link_id ORDER BY created_at
            """, {"tenant_id": tenant_id, "link_id": row["link_id"]})
        )
        data["external_links"].append(item)

    data["mentions"] = _mentions(db, person, mentions) if mentions is not None else []
    # Verlauf des KI-Assistenten (1630): nur die Person selbst sieht ihn - darum nur in der
    # Selbstauskunft, nie in einer formellen Auskunft durch Dritte und nie im Export der Organisation
    data["assistant_history"] = []
    if assistant_history:
        from app.assistant.history import export_rows

        data["assistant_history"] = export_rows(db, tenant_id, pid)
    return data


# Von hitobito gepflegte Felder (services/connections/hitobito/people.py::FIELDS), ohne den Dienst zu laden
_HITOBITO_FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at", "left_at")


def _claude_areas(raw: Any) -> list[str]:
    from app.claude_access.config_schema import parse_stored

    config = parse_stored(raw)
    return config.areas() if config is not None else []


def _nfc(value: str | None) -> str:
    return unicodedata.normalize("NFC", value or "").strip()


def _name_regex(names: set[str]) -> re.Pattern[str] | None:
    """Ganze Namen, längste zuerst, ohne Gross/Klein. «_» gilt als Trenner (Markdown, Word-Import),
    ein angehängtes Genitiv-s («Brunos Antrag») gehört zum Namen."""
    usable = sorted({name for name in names if len(name) >= _MIN_REDACT}, key=len, reverse=True)
    if not usable:
        return None
    return re.compile(
        r"(?<![^\W_])(?:" + "|".join(re.escape(name) for name in usable) + r")(?:s|'s|’s)?(?![^\W_])", re.IGNORECASE,
    )


def _name_variants(first: str | None, last: str | None, display: str | None) -> set[str]:
    first, last, display = _nfc(first), _nfc(last), _nfc(display)
    names = {first, last, f"{first} {last}".strip(), display}
    # Teile mehrteiliger Namen («von Allmen», «Meier-Huber»)
    for value in list(names):
        names.update(part for part in re.split(r"[\s\-‐–]+", value) if len(part) >= _MIN_REDACT)
    return {name for name in names if name}


_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
# Telefonnummern (R-13): beginnt mit + oder 0, Ziffern mit Leerzeichen, «/», «-» oder Klammern,
# mindestens 9 Ziffern. Daten («12.03.2026») und Beträge mit Punkt bleiben stehen.
_PHONE = re.compile(r"(?<![\w+])(?:\+|0)\d[\d \-/()]{6,20}\d(?!\w)")


def _redact_phone(match: re.Match[str]) -> str:
    return "[geschwärzt]" if sum(char.isdigit() for char in match.group(0)) >= 9 else match.group(0)


def _other_names(db: Session, person: AppUser) -> set[str]:
    """Namen aller anderen Personen/Konten des Mandanten (Teilnehmende und Konten sind seit 0108
    dieselbe Identität) - Anzeige-, Vor-, Nach-, voller Name und Namensteile. Dazu Namen ohne
    Person dahinter (R-13): frei eingetragene Anwesenheit (Gäste, gelöschte Personen) und
    Namen gespeicherter Bussen anderer bzw. gelöschter Personen."""
    names: set[str] = set()
    params = {"tenant_id": person.tenant_id, "pid": person.id}
    for row in _rows(db, """
        SELECT first_name, last_name, display_name FROM app_user WHERE tenant_id = :tenant_id AND id <> :pid
    """, params):
        names |= _name_variants(row["first_name"], row["last_name"], row["display_name"])
    loose: set[str] = set()
    for row in _rows(db, """
        SELECT DISTINCT entry ->> 'participant_name' AS name
        FROM protocol_element_block b
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE WHEN jsonb_typeof(b.configuration_snapshot_json -> 'attendance_entries') = 'array'
                 THEN b.configuration_snapshot_json -> 'attendance_entries' ELSE '[]'::jsonb END) AS entry
        WHERE p.tenant_id = :tenant_id AND jsonb_typeof(entry) = 'object'
          AND (entry -> 'participant_id' IS NULL OR jsonb_typeof(entry -> 'participant_id') = 'null')
        UNION
        SELECT DISTINCT f.participant_name_snapshot FROM attendance_fine f JOIN protocol p ON p.id = f.protocol_id
        WHERE p.tenant_id = :tenant_id AND (f.participant_id IS NULL OR f.participant_id <> :pid)
    """, params):
        if isinstance(row["name"], str):
            loose |= _name_variants(None, None, row["name"])
    # Der eigene Name aus einer freien Zeile («Anna Muster» ohne Verknüpfung) bleibt sichtbar
    own = {name.casefold() for name in _name_variants(person.first_name, person.last_name, person.display_name)}
    return names | {name for name in loose if name.casefold() not in own}


def _own_names(person: AppUser, others: set[str]) -> set[str]:
    """Gesuchte Namen der Person: voller Name und Anzeigename. Ein Anzeigename, der auch Name
    einer anderen Person ist («Max», «Präsi»), würde fremde Sätze als eigene Erwähnung ausgeben -
    dann zählt nur der volle Name."""
    full = _nfc(f"{person.first_name or ''} {person.last_name or ''}")
    display = _nfc(person.display_name)
    taken = {name.casefold() for name in others}
    names = {full} if len(full) >= 3 else set()
    if len(display) >= 3 and (display.casefold() not in taken or display.casefold() == full.casefold()):
        names.add(display)
    return names


def _redact(sentence: str, own: re.Pattern[str], others: re.Pattern[str] | None) -> str:
    """Namen Dritter, E-Mail-Adressen und Telefonnummern schwärzen; die Erwähnungen der Person
    selbst bleiben."""
    def clean(part: str) -> str:
        part = _PHONE.sub(_redact_phone, _EMAIL.sub("[geschwärzt]", part))
        return others.sub("[geschwärzt]", part) if others is not None else part

    parts: list[str] = []
    cursor = 0
    for match in own.finditer(sentence):
        parts.append(clean(sentence[cursor:match.start()]))
        parts.append(match.group(0))
        cursor = match.end()
    parts.append(clean(sentence[cursor:]))
    return "".join(parts)


_TABLE_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")


def _table_cells(line: str) -> list[str] | None:
    """Zeile einer Markdown-Tabelle als einzelne Zellen (R-13): sonst käme mit der eigenen Zelle die
    ganze Zeile (Telefon, Adresse, Notizen anderer Spalten) in die Auskunft."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    if _TABLE_SEPARATOR.match(stripped):
        return []
    return [cell for cell in re.split(r"(?<!\\)\|", stripped.strip("|")) if cell.strip()]


def _sentences(content: str) -> list[str]:
    content = unicodedata.normalize("NFC", content)
    sentences: list[str] = []
    for line in content.split("\n"):
        cells = _table_cells(line)
        if cells is not None:
            sentences.extend(cells)
            continue
        cursor = 0
        for match in _SENTENCE_BREAK.finditer(line):
            sentences.append(line[cursor:match.start()])
            cursor = match.end()
        sentences.append(line[cursor:])
    return [" ".join(sentence.split()) for sentence in sentences if sentence.strip()]


def _shorten(sentence: str, match: re.Match[str]) -> str:
    if len(sentence) <= _MAX_SENTENCE:
        return sentence
    start = max(0, match.start() - _SENTENCE_WINDOW)
    end = min(len(sentence), match.end() + _SENTENCE_WINDOW)
    # an Wortgrenzen schneiden, damit kein angeschnittener Name eines Dritten stehen bleibt
    if start:
        space = sentence.find(" ", start, match.start())
        start = space + 1 if space >= 0 else match.start()
    if end < len(sentence):
        space = sentence.rfind(" ", match.end(), end)
        end = space if space >= 0 else match.end()
    return ("…" if start else "") + sentence[start:end].strip() + ("…" if end < len(sentence) else "")


def _mentions(db: Session, person: AppUser, access: MentionAccess) -> list[dict[str, Any]]:
    """Je Fundstelle nur der Satz mit der Erwähnung, Namen Dritter geschwärzt. Welche Protokolle
    durchsucht werden, bestimmt ``access`` (Selbstbedienung vs. formelle Auskunft)."""
    other_names = _other_names(db, person)
    names = _own_names(person, other_names)
    if not names or not access.readable:
        return []
    if access.protocol_ids is not None and not access.protocol_ids:
        return []
    conditions = ["p.tenant_id = :tenant_id"]
    params: dict[str, Any] = {"tenant_id": person.tenant_id}
    name_conditions = []
    for index, name in enumerate(sorted(names)):
        params[f"pattern{index}"] = contains_pattern(name)
        name_conditions.append(f"x.content ILIKE :pattern{index} ESCAPE '\\'")
    conditions.append("(" + " OR ".join(name_conditions) + ")")
    if not access.formal:
        conditions.append("p.status = :final_status")
        params["final_status"] = FINAL_STATUS
        if access.protocol_ids is not None:
            conditions.append("p.id = ANY(:protocol_ids)")
            params["protocol_ids"] = sorted(access.protocol_ids)
    own = _name_regex(names)
    others = _name_regex(other_names)
    results: list[dict[str, Any]] = []
    for row in _rows(db, f"""
        SELECT p.protocol_number, p.protocol_date, p.status, e.element_title_snapshot, b.block_title_snapshot, x.content
        FROM protocol_text x
        JOIN protocol_element_block b ON b.id = x.protocol_element_block_id
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        WHERE {" AND ".join(conditions)}
        ORDER BY p.protocol_date, p.id, e.id, b.id LIMIT {_MAX_MENTIONS}
    """, params):  # sql-ok: Bedingungen und LIMIT sind feste Texte, Werte gebunden
        if own is None:
            break
        for position, sentence in enumerate(_sentences(row["content"] or ""), start=1):
            match = own.search(sentence)
            if match is None:
                continue
            results.append({
                "protocol": row["protocol_number"], "date": row["protocol_date"], "status": row["status"],
                # auch Titel können Namen Dritter tragen («Ausschluss X»)
                "element": _redact(row["element_title_snapshot"] or "", own, others),
                "block": _redact(row["block_title_snapshot"] or "", own, others), "position": position,
                "excerpt": _redact(_shorten(sentence, match), own, others),
            })
            if len(results) >= _MAX_MENTIONS:
                return results
    return results


# Spalten je Bereich (Schlüssel -> Übersetzung dataExport.col.<key>)
_SECTIONS: dict[str, list[str]] = {
    "person": ["first_name", "last_name", "display_name", "email", "nickname", "role", "login_enabled", "is_active", "joined_at", "left_at", "preferred_language", "created_at", "fine_tariff"],
    "contact": ["birthdate", "phone_mobile", "phone_other", "address_extra", "street", "zip", "town", "country", "updated_at"],
    "contact_history": ["changed_at", "field", "old_value", "new_value", "source", "actor"],
    "import_changes": ["created_at", "field", "old_value", "new_value"],
    "attendance": ["protocol", "title", "date", "status"],
    "event_attendance": ["date", "title", "rsvp", "rsvp_at", "status", "category", "note"],
    "membership_changes": ["protocol", "type", "date"],
    "fines": ["protocol", "date", "type", "amount", "currency", "status", "collected_at", "delete_comment"],
    "todo_fines": ["task", "due_date", "completed_on", "days_late", "rule", "tariff", "amount", "currency", "status", "collected_at", "delete_comment"],
    "business_partner": ["number", "roles", "status", "iban", "note", "created_at"],
    "payer_links": ["direction", "other", "status", "source", "valid_from", "valid_to"],
    "projects": ["number", "title", "role", "status", "start_date", "end_date"],
    "time_entries": ["date", "project", "activity", "minutes", "rounded_minutes", "billable", "status", "description"],
    "invoices": ["number", "issue_date", "due_date", "total", "paid", "fees", "fees_paid", "currency", "status", "reference"],
    "invoice_payments": ["number", "paid_on", "amount", "currency", "source"],
    "invoice_reminders": ["number", "level", "status", "created_at", "sent_at"],
    "todos": ["task", "due_date", "status", "completed_at", "protocol", "notes"],
    "notifications": ["kind", "status", "created_at", "sent_at"],
    "inbox": ["kind", "title", "created_at", "read_at", "resolved_at"],
    "responsibilities": ["protocol", "date", "element"],
    "submission_elements": ["title", "name", "due_date"],
    "agenda_items": ["title", "text", "template", "month", "protocol", "created_at"],
    "events": ["date", "title", "location", "role"],
    "templates": ["template", "exclude_from_attendance"],
    "lists": ["list", "position"],
    "assignments": ["list", "label", "column_title", "valid_from", "valid_to"],
    "files": ["name", "mime_type", "size_bytes", "created_at", "taken_at", "trashed_at"],
    "uploads": ["channel", "created_at", "status", "total", "uploaded", "duplicates", "rejected"],
    "upload_items": ["created_at", "channel", "name", "status", "reason", "size_bytes"],
    "import_items": ["created_at", "source", "path", "status", "reason", "estimated_date"],
    "capture_changes": ["created_at", "mode", "name", "before", "after", "undone_at"],
    "place_changes": ["created_at", "mode", "name", "before", "after", "undone_at"],
    "protocol_changes": ["created_at", "protocol", "element", "block", "kind"],
    "protocol_writers": ["protocol", "date", "first_written_at"],
    "security": ["kind", "detail", "label", "created_at", "last_used_at"],
    "activity": ["created_at", "action", "outcome"],
    "dpa_acceptances": ["title", "version", "accepted_at", "role"],
    "mentions": ["protocol", "date", "status", "element", "block", "position", "excerpt"],
    "claude_connections": ["name", "status", "areas", "created_at", "authorized_at", "expires_at", "last_used_at", "revoked_at", "revoke_reason", "client_host"],
    "claude_access_log": ["at", "name", "tool", "area", "outcome", "deny_reason", "object_count"],
    "assistant_history": ["at", "conversation", "question", "answer_kind", "answer", "confidential"],
    # Finanz-Archiv (1.19 B0): selbst ausgelöste Importe alter Buchhaltungen (ohne Inhalt der Zeilen)
    "finance_archive_imports": ["created_at", "book", "year", "name", "total"],
    # Auslagen (1.20 K13): eigene Auslagen mit Positionen und Entscheid
    "expense_claims": ["created_at", "title", "status", "total", "iban", "lines", "decision_reason", "decided_at"],
    "external_links": ["connection", "instance", "external_id", "state", "linked_at", "last_synced_at", "managed_fields", "overrides",
                       "roles", "applied_values", "open_decisions"],
}


def _capture_text(value: datetime | None, has_time: bool) -> str:
    """Korrigiertes Aufnahmedatum als Text (Zürcher Zeit), Uhrzeit nur wenn erfasst."""
    if value is None:
        return ""
    return value.astimezone(ZoneInfo("Europe/Zurich")).strftime("%d.%m.%Y %H:%M" if has_time else "%d.%m.%Y")


def _cell(value: Any) -> Any:
    if isinstance(value, (date, datetime, int, float)) or value is None:
        return value
    if isinstance(value, bool):
        return value
    return str(value)


def _json_default(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def build_archive(db: Session, person: AppUser, *, password: str, language: str | None,
                  mentions: MentionAccess | None = None) -> tuple[EncryptedZip, str]:
    return _write_archive(db, person, collect(db, person, mentions=mentions), password=password, language=language)


def _write_archive(db: Session, person: AppUser, data: dict[str, list[dict[str, Any]]], *, password: str,
                   language: str | None) -> tuple[EncryptedZip, str]:
    lang = normalize_language(language)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == person.tenant_id)) or ""
    sheets = [
        workbook.Sheet(
            title=_t(lang, f"section.{section}"),
            headers=[_t(lang, f"col.{column}") for column in columns],
            rows=[[_cell(item.get(column)) for column in columns] for item in data.get(section, [])],
        )
        for section, columns in _SECTIONS.items()
    ]
    archive = EncryptedZip(password)
    try:
        archive.add_bytes(f"{_t(lang, 'file.workbook')}.xlsx", workbook.build(sheets))
        archive.add_bytes("daten.json", json.dumps({"tenant": tenant_name, "generated_at": datetime.now().isoformat(timespec="seconds"), **data},
                                                   ensure_ascii=False, indent=2, default=_json_default).encode("utf-8"))
        readme = _t(lang, "personalReadme", name=person.display_name or "", tenant=tenant_name, date=today().strftime("%d.%m.%Y"))
        archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.replace("\\n", "\n").encode("utf-8"))
        archive.close()
    except Exception:
        archive.discard()
        raise
    filename = f"{_t(lang, 'file.personalPrefix')}-{safe_name(person.display_name, 'Person')}-{today():%Y%m%d}.zip"
    return archive, filename


def respond(db: Session, person: AppUser, *, password: str, actor, self_export: bool):
    """ZIP erzeugen, Auskunft protokollieren, Datei nach der Auslieferung löschen.

    Wer auslöst, bestimmt den Umfang der Erwähnungen: ``self_export`` (Route /users/me) =
    Selbstbedienung mit der Leseregel des eigenen Kontos; sonst formelle Auskunft, nur mit
    participants.export und nur für eine Person des eigenen Mandanten."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    from app.core.permissions import P
    from app.core.security import require_permission
    from app.services.audit_service import AuditService

    if person.tenant_id != actor.current_tenant_id:
        raise HTTPException(status_code=404, detail="Participant not found")
    if self_export or person.id == actor.user_id:
        # die eigene Auskunft ist immer Selbstbedienung, auch über die Teilnehmenden-Route
        if person.id != actor.user_id:
            raise HTTPException(status_code=404, detail="User not found")
        access = self_service_access(db, actor)
    else:
        require_permission(actor, P.PARTICIPANTS_EXPORT)
        access = FORMAL_REQUEST
    reasons = self_export or person.id == actor.user_id or actor.can(P.ATTENDANCE_MANAGE)
    from app.services.person_contact_service import can_see_contact_details

    own = self_export or person.id == actor.user_id
    contact_included = own or can_see_contact_details(actor)
    data = collect(db, person, mentions=access, absence_reasons=reasons, contact_details=contact_included, assistant_history=own)
    try:
        archive, filename = _write_archive(db, person, data, password=password, language=actor.preferred_language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    path = archive.path
    try:
        # Art der Auskunft und Anzahl Fundstellen, nie Inhalte
        AuditService().log(
            db, action="personal_data.exported", actor=actor, entity_type="participant", entity_id=person.id,
            details={"self": not access.formal, "kind": access.kind, "mentions": len(data["mentions"]),
                     # Adresse/Telefon/Geburtsdatum nur mit contact_details (MFA) - sonst fehlen sie nachweisbar
                     "contact_included": contact_included},
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(path, filename=filename, media_type="application/zip", background=BackgroundTask(lambda: path.unlink(missing_ok=True)))
