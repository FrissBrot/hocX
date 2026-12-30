"""Kundenakte und Übernahme aus Rechnungen (1.19 P5 / GP7-E6): Ansprechpersonen, Verlauf-Notizen,
Vorschläge «Aus bisherigen Rechnungen übernehmen».

- **Ansprechpersonen** (``partner_contact``) gibt es nur an Firmen: Dritte ohne Konto, nur Name, Funktion,
  E-Mail, Telefon, Hauptkontakt, Notiz. Höchstens ein aktiver Hauptkontakt (Teil-Unique in 2480; wer einen
  neuen setzt, löst den alten). Anonymisieren leert alle Personendaten unwiderruflich.
- **Notizen** (``partner_note``) sind interner Verlauf: nie an Assistent oder Connector (keine Rechte für
  externe Rollen), nie im Audit-Text.
- **Vorschläge aus Rechnungen** (Entscheid E6 b): von Hand eingetippte Empfänger (``recipient_snapshot`` ohne
  Mitglied und ohne Partner) gruppiert nach gefaltetem Namen + PLZ. Nichts geschieht automatisch, alte
  Rechnungen werden nie verändert oder verknüpft. «Nicht mehr vorschlagen» speichert nur einen Hash.

Audit nur mit IDs/Zählern. Schreibwege flushen, committen tut die Route.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models.entities import Invoice
from app.models.partner_entities import BusinessPartner, PartnerContact, PartnerNote, PartnerSuggestionDismissal
from app.services import business_partner_service as partners
from app.services import public_id_service
from app.services.audit_service import AuditService

CONTACT_LIMITS = {"first_name": 70, "last_name": 70, "function": 100, "email": 254, "phone": 40, "note": 2000}
NOTE_MAX = 4000
NOTE_LIST_LIMIT = 200
SUGGESTION_SCAN_LIMIT = 5000
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SWISS_TZ = ZoneInfo("Europe/Zurich")
_PHONE = re.compile(r"^[0-9+()./\s-]{3,40}$")


class CrmError(ValueError):
    def __init__(self, code: str, *, field: str | None = None, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.field = field
        self.status = status

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"code": f"partner_{self.code}", "message": "Ungültige Angabe"}
        if self.field:
            detail["params"] = {"field": self.field}
        return detail


def _audit(db: Session, action: str, actor: CurrentUser | None, entity_type: str, entity_id: int, details: dict | None = None,
           *, tenant_id: int | None = None) -> None:
    # tenant_id für Läufe ohne Person (Aufbewahrung), sonst aus dem Aufrufer
    AuditService().log(db, action=action, actor=actor, tenant_id=tenant_id, entity_type=entity_type, entity_id=entity_id,
                       details=details or {}, commit=False)


# ── Ansprechpersonen ─────────────────────────────────────────────────────


def _clean_contact(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, raw in values.items():
        if key == "is_primary":
            out[key] = bool(raw)
            continue
        if key not in CONTACT_LIMITS:
            raise CrmError("unknown_field", field=key)
        value = str(raw or "").strip() if key == "note" else " ".join(str(raw or "").split())
        value = value or None
        if value is not None:
            if any(unicodedata.category(c) in ("Cf", "Co", "Cs") or (unicodedata.category(c) == "Cc" and c not in "\n\t") for c in value):
                raise CrmError("invalid_characters", field=key)
            if len(value) > CONTACT_LIMITS[key]:
                raise CrmError("too_long", field=key)
            if key == "email" and not _EMAIL.fullmatch(value):
                raise CrmError("email_invalid", field=key)
            if key == "phone" and not _PHONE.fullmatch(value):
                raise CrmError("phone_invalid", field=key)
        out[key] = value
    return out


def contacts_of(db: Session, partner: BusinessPartner, *, include_archived: bool = True) -> list[PartnerContact]:
    statement = select(PartnerContact).where(PartnerContact.tenant_id == partner.tenant_id, PartnerContact.partner_id == partner.id)
    if not include_archived:
        statement = statement.where(PartnerContact.archived_at.is_(None), PartnerContact.anonymized_at.is_(None))
    return list(db.scalars(statement.order_by(PartnerContact.is_primary.desc(), PartnerContact.last_name, PartnerContact.id)))


def get_contact(db: Session, partner: BusinessPartner, public_id) -> PartnerContact | None:
    contact = public_id_service.get_by_public_id(db, PartnerContact, public_id, tenant_id=partner.tenant_id)
    if contact is None or contact.partner_id != partner.id:
        return None
    return contact


def _require_partner_editable(partner: BusinessPartner) -> None:
    if partner.anonymized_at is not None:
        raise CrmError("anonymized", status=409)
    if partner.status == "archived":
        raise CrmError("archived", status=409)
    if partner.kind != "organization":
        raise CrmError("contacts_only_organization", status=409)


def _clear_other_primary(db: Session, partner: BusinessPartner, keep_id: int | None) -> None:
    for other in contacts_of(db, partner, include_archived=False):
        if other.is_primary and other.id != keep_id:
            other.is_primary = False
            other.lock_version = int(other.lock_version) + 1
    db.flush()


def create_contact(db: Session, partner: BusinessPartner, values: dict[str, Any], *, actor: CurrentUser | None) -> PartnerContact:
    _require_partner_editable(partner)
    clean = _clean_contact(values)
    if not (clean.get("first_name") or clean.get("last_name")):
        raise CrmError("name_required", field="last_name")
    if clean.get("is_primary"):
        _clear_other_primary(db, partner, None)
    contact = PartnerContact(tenant_id=partner.tenant_id, partner_id=partner.id, created_by=actor.user_id if actor else None,
                             updated_by=actor.user_id if actor else None, **clean)
    db.add(contact)
    db.flush()
    _audit(db, "partner_contact.created", actor, "partner_contact", contact.id, {"partner_id": partner.id})
    return contact


def update_contact(db: Session, partner: BusinessPartner, contact: PartnerContact, values: dict[str, Any], *, lock_version: int,
                   actor: CurrentUser | None) -> PartnerContact:
    _require_partner_editable(partner)
    if contact.anonymized_at is not None:
        raise CrmError("contact_anonymized", status=409)
    if int(lock_version) != int(contact.lock_version):
        raise CrmError("conflict", status=409)
    clean = _clean_contact(values)
    merged_first = clean.get("first_name", contact.first_name)
    merged_last = clean.get("last_name", contact.last_name)
    if not (merged_first or merged_last):
        raise CrmError("name_required", field="last_name")
    if clean.get("is_primary") and contact.archived_at is None:
        _clear_other_primary(db, partner, contact.id)
    changed = sorted(key for key, value in clean.items() if getattr(contact, key) != value)
    for key in changed:
        setattr(contact, key, clean[key])
    if changed:
        contact.lock_version = int(contact.lock_version) + 1
        contact.updated_by = actor.user_id if actor else None
        db.flush()
        _audit(db, "partner_contact.updated", actor, "partner_contact", contact.id, {"fields": changed})
    return contact


def archive_contact(db: Session, partner: BusinessPartner, contact: PartnerContact, *, archived: bool, actor: CurrentUser | None) -> None:
    if partner.anonymized_at is not None or contact.anonymized_at is not None:
        raise CrmError("contact_anonymized", status=409)
    if archived and contact.archived_at is None:
        contact.archived_at = datetime.now(UTC)
        contact.is_primary = False
    elif not archived and contact.archived_at is not None:
        contact.archived_at = None
    else:
        return
    contact.lock_version = int(contact.lock_version) + 1
    contact.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "partner_contact.archived" if archived else "partner_contact.restored", actor, "partner_contact", contact.id)


def anonymize_contact(db: Session, contact: PartnerContact, *, actor: CurrentUser | None, reason: str = "manual") -> None:
    """Personendaten der Ansprechperson unwiderruflich leeren (Löschbegehren)."""
    if contact.anonymized_at is not None:
        return
    for key in CONTACT_LIMITS:
        setattr(contact, key, None)
    now = datetime.now(UTC)
    contact.is_primary = False
    contact.archived_at = contact.archived_at or now
    contact.anonymized_at = now
    contact.lock_version = int(contact.lock_version) + 1
    contact.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "partner_contact.anonymized", actor, "partner_contact", contact.id, {"reason": reason}, tenant_id=contact.tenant_id)


# Entscheid Nutzer 30.12.2026: archivierte Ansprechpersonen werden zwei Jahre nach der Archivierung im
# täglichen Aufbewahrungslauf anonymisiert; die Firma bleibt bestehen.
CONTACT_RETENTION_YEARS = 2
CONTACT_RETENTION_BATCH = 2000


def due_contacts_for_retention(db: Session, tenant_id: int, *, today: date | None = None) -> list[PartnerContact]:
    """Archivierte, noch nicht anonymisierte Ansprechpersonen nicht anonymisierter Firmen, deren Archivierung
    mindestens ``CONTACT_RETENTION_YEARS`` Jahre zurückliegt (Stichtag Schweizer Kalendertag)."""
    cutoff = partners._years_before(today or partners._swiss_today(), CONTACT_RETENTION_YEARS)
    return list(db.scalars(
        select(PartnerContact)
        .join(BusinessPartner, (BusinessPartner.tenant_id == PartnerContact.tenant_id) & (BusinessPartner.id == PartnerContact.partner_id))
        .where(
            PartnerContact.tenant_id == tenant_id,
            PartnerContact.archived_at.is_not(None),
            PartnerContact.anonymized_at.is_(None),
            # Archivierung vor dem Stichtag (Mitternacht Schweizer Zeit des Stichtags)
            PartnerContact.archived_at < datetime(cutoff.year, cutoff.month, cutoff.day, tzinfo=_SWISS_TZ),
            BusinessPartner.anonymized_at.is_(None),
        )
        .order_by(PartnerContact.id).limit(CONTACT_RETENTION_BATCH)
    ))


def apply_contact_retention(db: Session, tenant_id: int, *, today: date | None = None) -> int:
    """Automatisch im Aufbewahrungslauf (keine Bereinigungsknöpfe): fällige archivierte Ansprechpersonen
    anonymisieren (auditiert ``partner_contact.anonymized`` mit Grund ``retention``). Flush, kein Commit."""
    count = 0
    for contact in due_contacts_for_retention(db, tenant_id, today=today):
        anonymize_contact(db, contact, actor=None, reason="retention")
        count += 1
    return count


def on_partner_anonymized(db: Session, partner: BusinessPartner, *, actor: CurrentUser | None) -> None:
    """Mit dem Partner enden auch Kundenakte-Daten: Ansprechpersonen anonymisiert, Notizen gelöscht."""
    for contact in contacts_of(db, partner):
        anonymize_contact(db, contact, actor=actor, reason="partner_anonymized")
    notes = list(db.scalars(select(PartnerNote).where(PartnerNote.tenant_id == partner.tenant_id, PartnerNote.partner_id == partner.id)))
    for note in notes:
        db.delete(note)
    db.flush()


# ── Notizen (Verlauf) ────────────────────────────────────────────────────


def notes_of(db: Session, partner: BusinessPartner) -> list[PartnerNote]:
    return list(db.scalars(
        select(PartnerNote).where(PartnerNote.tenant_id == partner.tenant_id, PartnerNote.partner_id == partner.id)
        .order_by(PartnerNote.created_at.desc(), PartnerNote.id.desc()).limit(NOTE_LIST_LIMIT)
    ))


def clean_note_body(body: Any) -> str:
    """Gleiche Prüfung für App und Organisations-Import (Länge, Steuer-/Bidi-Zeichen)."""
    text_value = str(body or "").strip()
    if not text_value:
        raise CrmError("note_required", field="body")
    if len(text_value) > NOTE_MAX:
        raise CrmError("too_long", field="body")
    if any(unicodedata.category(c) in ("Cf", "Co", "Cs") or (unicodedata.category(c) == "Cc" and c not in "\n\t") for c in text_value):
        raise CrmError("invalid_characters", field="body")
    return text_value


def add_note(db: Session, partner: BusinessPartner, body: str, *, actor: CurrentUser) -> PartnerNote:
    if partner.anonymized_at is not None:
        raise CrmError("anonymized", status=409)
    text_value = clean_note_body(body)
    note = PartnerNote(tenant_id=partner.tenant_id, partner_id=partner.id, body=text_value, created_by=actor.user_id)
    db.add(note)
    db.flush()
    _audit(db, "partner_note.created", actor, "partner_note", note.id, {"partner_id": partner.id})
    return note


def delete_note(db: Session, note: PartnerNote, *, actor: CurrentUser) -> None:
    """Notiz löschen; die Route lässt nur eigene Notizen zu."""
    _audit(db, "partner_note.deleted", actor, "partner_note", note.id, {"partner_id": note.partner_id})
    db.delete(note)
    db.flush()


# ── Auskunft (DSG Art. 25, DSGVO Art. 15) ────────────────────────────────


def contact_disclosure_row(contact: PartnerContact, *, with_note: bool = True) -> dict[str, Any]:
    """Zeile einer Ansprechperson für die Auskunft. Die persönliche Kontakt-Notiz steht nur in der Auskunft
    der Ansprechperson selbst (``with_note=True``), nie in der Auskunft der Firma (Entscheid Nutzer 30.12.2026)."""
    row: dict[str, Any] = {
        "first_name": contact.first_name, "last_name": contact.last_name, "function": contact.function,
        "email": contact.email, "phone": contact.phone, "is_primary": contact.is_primary,
        "created_at": contact.created_at, "archived_at": contact.archived_at, "anonymized_at": contact.anonymized_at,
    }
    if with_note:
        row["note"] = contact.note
    return row


def _note_rows(db: Session, tenant_id: int, partner_ids) -> list[dict[str, Any]]:
    return [
        {"text": note.body, "created_at": note.created_at}
        for note in db.scalars(
            select(PartnerNote).where(PartnerNote.tenant_id == tenant_id, PartnerNote.partner_id.in_(partner_ids))
            .order_by(PartnerNote.created_at, PartnerNote.id)
        )
    ]


def disclosure_rows(db: Session, partner: BusinessPartner) -> dict[str, list[dict[str, Any]]]:
    """Für die Auskunft je Partner: Ansprechpersonen (auch archivierte; Name, Funktion, Kontaktdaten, ohne ihre
    persönliche Notiz) und alle Verlauf-Notizen der Firma (ohne Verfasser)."""
    return {
        "partner_contacts": [contact_disclosure_row(contact, with_note=False) for contact in contacts_of(db, partner)],
        "partner_notes": _note_rows(db, partner.tenant_id, [partner.id]),
    }


def member_note_rows(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Für die Auskunft des Mitglieds: Notizen an seinem Mitglieds-Partner."""
    own = select(BusinessPartner.id).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id == user_id)
    return _note_rows(db, tenant_id, own)


# ── Vorschläge aus bisherigen Rechnungen (E6 b) ──────────────────────────


@dataclass
class Suggestion:
    key: str
    name: str
    variants: list[str]
    snapshot: dict[str, Any]
    count: int
    last_issue_date: date | None
    similar: BusinessPartner | None = None
    invoice_ids: list[int] = field(default_factory=list)


SUGGESTION_GROUP_LIMIT = 200


def suggestion_key(tenant_id: int, name: str, postal_code: str | None) -> str:
    """HMAC mit Server-Schlüssel je Mandant (Security-Review P5 F1): ein reiner Hash von Name + PLZ liesse
    die PLZ einer geschützten Adresse aus dem bekannten Namen offline erraten."""
    from app.core.config import settings

    raw = f"{tenant_id}|{partners.fold_name(name)}|{''.join((postal_code or '').split())}"
    secret = f"partner-suggestion:{settings.auth_secret}".encode("utf-8")
    return hmac.new(secret, raw.encode("utf-8"), hashlib.sha256).hexdigest()


def _is_typed_recipient(snapshot: dict) -> bool:
    """Nur eingetippte Empfänger. Snapshots vor 1.19 tragen keine Art; Mitglieds-/Partner-Snapshots seit
    1.19 schon (ein gelöschtes Mitglied mit neuer Rechnung erscheint so nie als Vorschlag)."""
    kind = snapshot.get("kind")
    return kind is None or kind == invoice_kind_third_party()


def invoice_kind_third_party() -> str:
    from app.services.invoice_service import KIND_THIRD_PARTY

    return KIND_THIRD_PARTY


def suggestions(db: Session, tenant_id: int, *, with_similar: bool = True, only_keys: set[str] | None = None) -> list[Suggestion]:
    """Eingetippte Empfänger (ohne Mitglied, ohne Partner, nicht Entwurf), gruppiert; verworfene fehlen.
    Höchstens ``SUGGESTION_GROUP_LIMIT`` Gruppen (neueste zuerst)."""
    rows = db.execute(
        select(Invoice.id, Invoice.recipient_snapshot, Invoice.issue_date).where(
            Invoice.tenant_id == tenant_id, Invoice.recipient_user_id.is_(None), Invoice.partner_id.is_(None),
            Invoice.status != "draft",
        ).order_by(Invoice.id.desc()).limit(SUGGESTION_SCAN_LIMIT)
    ).all()
    dismissed = set(db.scalars(select(PartnerSuggestionDismissal.key_hash).where(PartnerSuggestionDismissal.tenant_id == tenant_id)))
    groups: dict[str, Suggestion] = {}
    for invoice_id, snapshot, issue_date in rows:
        snapshot = snapshot or {}
        if not _is_typed_recipient(snapshot):
            continue
        name = " ".join(str(snapshot.get("name") or "").split())
        if len(partners.fold_name(name)) < 2:
            continue
        key = suggestion_key(tenant_id, name, snapshot.get("postal_code"))
        if key in dismissed or (only_keys is not None and key not in only_keys):
            continue
        group = groups.get(key)
        if group is None:
            # Neueste Rechnung zuerst: ihre Schreibweise und Adresse gelten
            group = groups[key] = Suggestion(key=key, name=name, variants=[name], snapshot=dict(snapshot), count=0, last_issue_date=issue_date)
        elif name not in group.variants:
            group.variants.append(name)
        group.count += 1
        group.invoice_ids.append(invoice_id)
        if issue_date and (group.last_issue_date is None or issue_date > group.last_issue_date):
            group.last_issue_date = issue_date
    result = sorted(groups.values(), key=lambda g: (-(g.last_issue_date or date.min).toordinal(), g.name.casefold()))
    result = result[:SUGGESTION_GROUP_LIMIT]
    if not with_similar:
        return result
    for group in result:
        found = partners.similar_partners(db, tenant_id, name=group.name, postal_code=group.snapshot.get("postal_code"))
        group.similar = found[0] if found else None
    return result


def dismiss(db: Session, tenant_id: int, keys: list[str], *, actor: CurrentUser) -> int:
    """Nur Schlüssel bestehender Vorschläge (Security-Review P5 F5: keine beliebigen Werte speichern)."""
    known = {group.key for group in suggestions(db, tenant_id, with_similar=False, only_keys=set(keys))}
    keys = [key for key in keys if key in known]
    if not keys:
        return 0
    existing = set(db.scalars(select(PartnerSuggestionDismissal.key_hash).where(
        PartnerSuggestionDismissal.tenant_id == tenant_id, PartnerSuggestionDismissal.key_hash.in_(keys))))
    added = 0
    for key in dict.fromkeys(keys):
        if key in existing:
            continue
        db.add(PartnerSuggestionDismissal(tenant_id=tenant_id, key_hash=key, created_by=actor.user_id))
        added += 1
    db.flush()
    AuditService().log(db, action="business_partner.suggestions_dismissed", actor=actor, entity_type=partners.ENTITY, entity_id=None,
                       details={"count": added}, commit=False)
    return added


def _person_name(name: str) -> tuple[str | None, str]:
    parts = name.split()
    if len(parts) == 1:
        return None, parts[0]
    return " ".join(parts[:-1]), parts[-1]


def adopt(db: Session, tenant_id: int, items: list[tuple[str, str]], *, actor: CurrentUser) -> list[BusinessPartner]:
    """Gewählte Vorschläge als Partner (Rolle Debitor, Herkunft «aus Rechnung») anlegen. Werte kommen immer
    neu aus den Rechnungen, nie aus der Anfrage. Alte Rechnungen bleiben unverändert und unverknüpft."""
    by_key = {group.key: group for group in suggestions(db, tenant_id, with_similar=False, only_keys={key for key, _ in items})}
    created: list[BusinessPartner] = []
    for key, kind in items:
        group = by_key.pop(key, None)
        if group is None:
            continue  # unbekannt, schon übernommen, verworfen oder doppelt in der Anfrage
        snap = group.snapshot
        values: dict[str, Any] = {
            "street": snap.get("street") or None, "building_number": snap.get("building_number") or None,
            "postal_code": snap.get("postal_code") or None, "town": snap.get("town") or None,
            "country": (snap.get("country") or "CH"), "email": snap.get("email") or None,
            "language": snap.get("language") if snap.get("language") in ("de", "fr", "it", "en") else None,
        }
        if kind == "organization":
            values["name"] = group.name[:partners.MAX_LENGTH["name"]]
        else:
            first, last = _person_name(group.name)
            values["first_name"], values["last_name"] = first, last
        try:
            created.append(partners.create(db, tenant_id=tenant_id, kind=kind, values=values, roles={"debtor"},
                                           actor=actor, source="invoice_history"))
        except partners.PartnerError as exc:
            raise CrmError(f"adopt_{exc.code}", field=exc.field) from exc
    AuditService().log(db, action="business_partner.adopted_from_invoices", actor=actor, entity_type=partners.ENTITY, entity_id=None,
                       details={"count": len(created)}, commit=False)
    return created
