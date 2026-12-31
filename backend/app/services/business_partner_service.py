"""Geschäftspartner (1.19 GP1): einziger Schreibweg für ``business_partner`` und seine Rollen.

Ein Objekt mit Rollen (Debitor, Kreditor, Kunde, Lieferant; Entscheid F2). Mandantenweit, nicht je Buch.
Ein **Mitglieds-Partner** (``member_user_id``) hat keine eigenen Namen/Adressen: Name kommt aus
``app_user``, Adresse aus ``person_contact`` (ein Adressstamm). Er entsteht nur bei Bedarf.

Rechte (Entscheid E2 b, 22.12.2026):

- Lesen ``partners.read``, Schreiben ``partners.manage`` (+ Feature ``business_partners``).
- **Privatdaten** einer Person (Adresse, E-Mail, IBAN; bei Mitglieds-Partnern die Kontaktdaten des
  Mitglieds) zusätzlich nur mit ``participants.contact_details`` und MFA-Nachweis der Sitzung - wie die
  Kontaktdaten der Mitglieder. Firmenadressen ohne Zusatz. Ändern privater Felder verlangt dasselbe.
- Das Ansehen fremder Privatadressen wird ohne Werte auditiert (``business_partner.address_viewed``,
  gedrosselt je Betrachter und Partner; Mitglieds-Partner über ``person_contact_service.audit_view``).

Audit nur mit IDs/Zählern/Feldnamen, nie Namen oder Werte. Keine Geldflüsse (Rechnung an Partner: GP3).
Löschen nur ohne Verweise (``references``; ab GP3 Rechnungen) - sonst archivieren bzw. anonymisieren.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import AppUser, PersonContact
from app.models.partner_entities import (
    ADDRESS_FIELDS,
    IBAN_ROLES,
    OWN_FIELDS,
    PARTNER_KINDS,
    PARTNER_LANGUAGES,
    PARTNER_ROLES,
    PARTNER_SOURCES,
    BusinessPartner,
    BusinessPartnerExternalLink,
    BusinessPartnerRole,
)
from app.services import public_id_service, qr_bill
from app.services.audit_service import AuditService

ENTITY = "business_partner"
VIEW_AUDIT_ACTION = "business_partner.address_viewed"
VIEW_AUDIT_INTERVAL_MINUTES = 10
LIST_LIMIT_MAX = 200
# Obergrenze der Partnernummer (CHECK in 1960): ein Import mit riesiger Nummer darf den Nummernkreis nicht sprengen
MAX_NUMBER = 999_999_999
# Felder, die bei einer Privatperson als Kontaktdaten gelten (E2 b)
PRIVATE_FIELDS: tuple[str, ...] = (*ADDRESS_FIELDS, "email", "iban")
MAX_LENGTH = {
    "name": 70, "first_name": 70, "last_name": 70, "address_extra": 70, "street": 70, "building_number": 16,
    "postal_code": 16, "town": 35, "email": 254, "note": 2000,
}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class PartnerError(ValueError):
    """Kuratierter Fachfehler (ValueError → keine Fehlerprotokoll-Zeile)."""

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


# ── Rechte ───────────────────────────────────────────────────────────────


def can_see_private(user: CurrentUser) -> bool:
    """Kontaktdaten-Recht und MFA-Nachweis (wie person_contact_service.can_see_contact_details)."""
    return user.can(P.PARTICIPANTS_CONTACT_DETAILS) and bool(user.mfa_verified)


def is_private(partner: BusinessPartner) -> bool:
    """Privatperson (auch Mitglied): Adresse/E-Mail/IBAN sind Kontaktdaten."""
    return partner.kind == "person"


def require_private(user: CurrentUser) -> None:
    if not can_see_private(user):
        raise PartnerError("contact_details_required", status=403)


# ── Prüfen und Normalisieren ─────────────────────────────────────────────


def _text(field_name: str, raw: Any) -> str | None:
    value = " ".join(str(raw or "").split())
    if not value:
        return None
    if any(unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs") for char in value):
        raise PartnerError("invalid_characters", field=field_name)
    if len(value) > MAX_LENGTH[field_name]:
        raise PartnerError("too_long", field=field_name)
    return value


def _note(raw: Any) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if any(unicodedata.category(char) in ("Cf", "Co", "Cs") or (unicodedata.category(char) == "Cc" and char not in "\n\t")
           for char in value):
        raise PartnerError("invalid_characters", field="note")
    if len(value) > MAX_LENGTH["note"]:
        raise PartnerError("too_long", field="note")
    return value


def normalize(values: dict[str, Any]) -> dict[str, Any]:
    """Nur übergebene Felder; leer = entfernen (None). Unbekannte Felder sind ein Fehler."""
    result: dict[str, Any] = {}
    for key, raw in values.items():
        if key in ("name", "first_name", "last_name", "address_extra", "street", "building_number", "postal_code", "town"):
            result[key] = _text(key, raw)
        elif key == "country":
            value = str(raw or "").strip().upper() or None
            if value is not None and not _COUNTRY.fullmatch(value):
                raise PartnerError("country_invalid", field="country")
            result[key] = value
        elif key == "email":
            value = str(raw or "").strip() or None
            if value is not None and (len(value) > MAX_LENGTH["email"] or not _EMAIL.fullmatch(value)):
                raise PartnerError("email_invalid", field="email")
            result[key] = value
        elif key == "language":
            value = str(raw or "").strip().lower() or None
            if value is not None and value not in PARTNER_LANGUAGES:
                raise PartnerError("language_invalid", field="language")
            result[key] = value
        elif key == "iban":
            value = str(raw or "").strip() or None
            if value is not None:
                try:
                    value = qr_bill.normalize_iban(value)
                except qr_bill.QrBillError as exc:
                    raise PartnerError("iban_invalid", field="iban") from exc
            result[key] = value
        elif key == "note":
            result[key] = _note(raw)
        else:
            raise PartnerError("unknown_field", field=key)
    return result


def normalize_roles(roles: list[str] | tuple[str, ...] | set[str]) -> set[str]:
    result = set(roles)
    unknown = result - set(PARTNER_ROLES)
    if unknown:
        raise PartnerError("role_invalid", field="roles")
    return result


def _check_shape(kind: str, member_user_id: int | None, values: dict[str, Any], roles: set[str]) -> None:
    """Dieselben Regeln wie die CHECKs der Migration 1960, vorab mit lesbarem Fehler."""
    if kind not in PARTNER_KINDS:
        raise PartnerError("kind_invalid", field="kind")
    if member_user_id is not None:
        if kind != "person":
            raise PartnerError("member_must_be_person", field="kind")
        if any(values.get(key) is not None for key in OWN_FIELDS):
            raise PartnerError("member_has_no_own_data")
    elif kind == "organization":
        if not values.get("name"):
            raise PartnerError("name_required", field="name")
        if values.get("first_name") or values.get("last_name"):
            raise PartnerError("organization_has_no_person_name")
    else:
        if values.get("name"):
            raise PartnerError("person_has_no_organization_name", field="name")
        if not (values.get("first_name") or values.get("last_name")):
            raise PartnerError("name_required", field="last_name")
    if values.get("iban") and not roles & set(IBAN_ROLES):
        raise PartnerError("iban_needs_creditor", field="iban")


# ── Lesen ────────────────────────────────────────────────────────────────


def get(db: Session, tenant_id: int, public_id: uuid.UUID) -> BusinessPartner | None:
    return public_id_service.get_by_public_id(db, BusinessPartner, public_id, tenant_id=tenant_id)


def roles_of(db: Session, partner_ids: list[int]) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {}
    if not partner_ids:
        return result
    for partner_id, role in db.execute(
        select(BusinessPartnerRole.partner_id, BusinessPartnerRole.role)
        .where(BusinessPartnerRole.partner_id.in_(partner_ids)).order_by(BusinessPartnerRole.role)
    ):
        result.setdefault(partner_id, []).append(role)
    return result


def member_names(db: Session, tenant_id: int, user_ids: set[int]) -> dict[int, AppUser]:
    if not user_ids:
        return {}
    return {user.id: user for user in db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(user_ids)))}


def display_name(partner: BusinessPartner, member: AppUser | None = None) -> str:
    if partner.member_user_id is not None:
        return (member.display_name if member is not None else "") or ""
    if partner.kind == "organization":
        return partner.name or ""
    return " ".join(part for part in (partner.first_name, partner.last_name) if part)


@dataclass
class PartnerPage:
    items: list[BusinessPartner]
    total: int
    roles: dict[int, list[str]] = field(default_factory=dict)
    members: dict[int, AppUser] = field(default_factory=dict)


def _list_statement(
    tenant_id: int, *, query: str | None, role: str | None, status: str | None, kind: str | None, source: str | None,
):
    statement = select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id)
    if status in ("active", "archived"):
        statement = statement.where(BusinessPartner.status == status)
    if kind:
        if kind not in PARTNER_KINDS:
            raise PartnerError("kind_invalid", field="kind")
        statement = statement.where(BusinessPartner.kind == kind)
    if source:
        if source not in PARTNER_SOURCES:
            raise PartnerError("source_invalid", field="source")
        statement = statement.where(BusinessPartner.source == source)
    if role:
        if role not in PARTNER_ROLES:
            raise PartnerError("role_invalid", field="role")
        statement = statement.where(
            select(BusinessPartnerRole.partner_id)
            .where(BusinessPartnerRole.partner_id == BusinessPartner.id, BusinessPartnerRole.role == role).exists()
        )
    needle = (query or "").strip()
    if needle:
        pattern = contains_pattern(needle)
        member_match = (
            select(AppUser.id).where(
                AppUser.tenant_id == tenant_id, AppUser.id == BusinessPartner.member_user_id,
                or_(AppUser.display_name.ilike(pattern, escape=LIKE_ESCAPE), AppUser.first_name.ilike(pattern, escape=LIKE_ESCAPE),
                    AppUser.last_name.ilike(pattern, escape=LIKE_ESCAPE)),
            ).exists()
        )
        conditions = [
            BusinessPartner.name.ilike(pattern, escape=LIKE_ESCAPE),
            BusinessPartner.first_name.ilike(pattern, escape=LIKE_ESCAPE),
            BusinessPartner.last_name.ilike(pattern, escape=LIKE_ESCAPE),
            func.concat_ws(" ", BusinessPartner.first_name, BusinessPartner.last_name).ilike(pattern, escape=LIKE_ESCAPE),
            member_match,
        ]
        if needle.isdigit() and len(needle) <= 9:
            conditions.append(BusinessPartner.number == int(needle))
        # Ort nur bei Firmen: der Ort einer Privatperson ist Kontaktdatum und darf sich nicht über die Suche
        # erschliessen lassen (Liste ohne Kontaktdaten-Recht)
        conditions.append((BusinessPartner.kind == "organization") & BusinessPartner.town.ilike(pattern, escape=LIKE_ESCAPE))
        statement = statement.where(or_(*conditions))
    return statement


def list_partners(
    db: Session, tenant_id: int, *, query: str | None = None, role: str | None = None, status: str | None = "active",
    limit: int = 50, offset: int = 0, kind: str | None = None, source: str | None = None,
) -> PartnerPage:
    """Liste mit Suche über Nummer, Namen (auch Namen der Mitglieds-Partner) und Ort von Firmen. Keine Adressen."""
    statement = _list_statement(tenant_id, query=query, role=role, status=status, kind=kind, source=source)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    limit = max(1, min(int(limit), LIST_LIMIT_MAX))
    items = list(db.scalars(statement.order_by(BusinessPartner.number).limit(limit).offset(max(0, int(offset)))))
    return PartnerPage(
        items=items, total=int(total), roles=roles_of(db, [item.id for item in items]),
        members=member_names(db, tenant_id, {item.member_user_id for item in items if item.member_user_id is not None}),
    )


def role_counts(
    db: Session, tenant_id: int, *, query: str | None = None, status: str | None = "active", kind: str | None = None,
    source: str | None = None,
) -> dict[str, int]:
    """Anzahl je Rolle (und ``all``) für die Rollen-Reiter der Liste, mit denselben übrigen Filtern."""
    base = _list_statement(tenant_id, query=query, role=None, status=status, kind=kind, source=source).subquery()
    counts = {"all": int(db.scalar(select(func.count()).select_from(base)) or 0)}
    rows = db.execute(
        select(BusinessPartnerRole.role, func.count()).join(base, base.c.id == BusinessPartnerRole.partner_id)
        .group_by(BusinessPartnerRole.role)
    ).all()
    for role_code in PARTNER_ROLES:
        counts[role_code] = 0
    for role_code, count in rows:
        counts[str(role_code)] = int(count)
    return counts


def fold_name(value: str | None) -> str:
    """Name für den Dubletten-Vergleich: ohne Akzente, Gross/Klein, Satzzeichen und Rechtsform-Zusätze."""
    decomposed = unicodedata.normalize("NFKD", (value or "").casefold())
    plain = "".join(char if char.isalnum() else " " for char in decomposed if not unicodedata.combining(char))
    words = [word for word in plain.split() if word not in _LEGAL_FORMS]
    return " ".join(words)


_LEGAL_FORMS = frozenset({"ag", "gmbh", "sa", "sarl", "sàrl", "srl", "sagl", "kg", "klg", "co", "und", "&", "genossenschaft"})
SIMILAR_LIMIT = 5


def similar_partners(
    db: Session, tenant_id: int, *, name: str, postal_code: str | None, exclude_id: int | None = None,
) -> list[BusinessPartner]:
    """Dubletten-Hinweis (Brief Nr. 53): gleicher gefalteter Name und - bei Firmen, falls beide bekannt -
    gleiche PLZ. Nie über die E-Mail. Die PLZ einer Privatperson wird nie verglichen (sonst bestätigte die
    Antwort ihre PLZ ohne Lese-Audit, Security-Review GP2-UI F3); dort reicht der gleiche Name.
    Vorfilter in der Datenbank über das erste Namenswort (auch Namen der Mitglieds-Partner)."""
    wanted = fold_name(name)
    if len(wanted) < 2:
        return []
    first = (name or "").split()[0] if (name or "").split() else wanted.split()[0]
    pattern = contains_pattern(first)
    member_match = (
        select(AppUser.id).where(
            AppUser.tenant_id == tenant_id, AppUser.id == BusinessPartner.member_user_id,
            or_(AppUser.display_name.ilike(pattern, escape=LIKE_ESCAPE), AppUser.first_name.ilike(pattern, escape=LIKE_ESCAPE),
                AppUser.last_name.ilike(pattern, escape=LIKE_ESCAPE)),
        ).exists()
    )
    candidates = db.scalars(
        select(BusinessPartner).where(
            BusinessPartner.tenant_id == tenant_id, BusinessPartner.anonymized_at.is_(None),
            or_(BusinessPartner.name.ilike(pattern, escape=LIKE_ESCAPE), BusinessPartner.first_name.ilike(pattern, escape=LIKE_ESCAPE),
                BusinessPartner.last_name.ilike(pattern, escape=LIKE_ESCAPE), member_match),
        ).order_by(BusinessPartner.number).limit(500)
    ).all()
    members = member_names(db, tenant_id, {c.member_user_id for c in candidates if c.member_user_id is not None})
    plz = "".join((postal_code or "").split())
    found: list[BusinessPartner] = []
    for candidate in candidates:
        if exclude_id is not None and candidate.id == exclude_id:
            continue
        if fold_name(display_name(candidate, members.get(candidate.member_user_id))) != wanted:
            continue
        if candidate.kind == "organization" and plz and candidate.postal_code and "".join(candidate.postal_code.split()) != plz:
            continue
        found.append(candidate)
        if len(found) >= SIMILAR_LIMIT:
            break
    return found


def member_contacts(db: Session, tenant_id: int, user_ids: set[int]) -> dict[int, PersonContact]:
    if not user_ids:
        return {}
    return {c.user_id: c for c in db.scalars(select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(user_ids)))}


def member_contact(db: Session, tenant_id: int, user_id: int) -> PersonContact | None:
    return db.scalar(select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id == user_id))


def references(db: Session, partner: BusinessPartner) -> dict[str, int]:
    """Verweise, die ein Löschen verhindern (GP3: Rechnungen, auch Entwürfe; GP6 ergänzt
    Lieferantenrechnungen; P1: Projekte). Nur Zähler, mandantenscharf. Die Datenbank
    sichert dasselbe über den Fremdschlüssel ``fk_invoice_partner`` (Löschen scheitert)."""
    from app.models.entities import Invoice

    from app.services import partner_payer_service

    invoices = db.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.tenant_id == partner.tenant_id, Invoice.partner_id == partner.id)
    ) or 0
    from app.services import project_service

    # Offene Zahler-Zuordnungen (GP4): erst beenden, sonst zahlte das Kind still selbst
    from app.models.entities import DuesRunItem

    # Zeilen eines Beitragslaufs mit diesem Zahler (FK fk_dues_run_item_payer sperrt ebenso)
    dues_items = db.scalar(
        select(func.count()).select_from(DuesRunItem).where(
            DuesRunItem.tenant_id == partner.tenant_id, DuesRunItem.payer_partner_id == partner.id)
    ) or 0
    from app.models.supplier_invoice_entities import SupplierInvoice

    supplier_invoices = db.scalar(
        select(func.count()).select_from(SupplierInvoice).where(
            SupplierInvoice.tenant_id == partner.tenant_id, SupplierInvoice.partner_id == partner.id)
    ) or 0
    return {"invoices": int(invoices), "supplier_invoices": int(supplier_invoices),
            "projects": project_service.partner_project_count(db, partner.id),
            "payer_links": partner_payer_service.open_link_count(db, partner), "dues_run_items": int(dues_items)}


# ── Lese-Audit ───────────────────────────────────────────────────────────


def audit_view(db: Session, *, viewer: CurrentUser, partner: BusinessPartner) -> bool:
    """Ansehen der Privatdaten eines fremden Partners protokollieren (ohne Werte, gedrosselt).

    Bewusste Ausnahme von SECURITY-RULES 3.1 wie ``person_contact_service.audit_view``: ein
    append-only-Nachweis, keine fachliche Zustandsänderung. Mitglieds-Partner zählen als Ansehen der
    Kontaktdaten des Mitglieds (``participant.contact_viewed``). Committet - erst nach dem Lesen aufrufen."""
    if not is_private(partner):
        return False
    if partner.member_user_id is not None:
        from app.services import person_contact_service

        return person_contact_service.audit_view(db, viewer=viewer, user_id=partner.member_user_id, view="partner")
    recent = db.scalar(
        text(
            "SELECT 1 FROM audit_log WHERE actor_user_id = :viewer AND tenant_id = :tenant_id AND action = :action"
            " AND entity_type = :entity AND entity_id = :partner"
            " AND created_at > now() - make_interval(mins => :minutes) LIMIT 1"
        ),
        {"viewer": viewer.user_id, "tenant_id": viewer.current_tenant_id, "action": VIEW_AUDIT_ACTION, "entity": ENTITY,
         "partner": partner.id, "minutes": VIEW_AUDIT_INTERVAL_MINUTES},
    )
    if recent is not None:
        return False
    AuditService().log(db, action=VIEW_AUDIT_ACTION, actor=viewer, tenant_id=viewer.current_tenant_id, entity_type=ENTITY,
                       entity_id=partner.id)
    return True


# ── Schreiben ────────────────────────────────────────────────────────────


def _audit(db: Session, action: str, actor: CurrentUser | None, partner: BusinessPartner, details: dict | None = None) -> None:
    AuditService().log(db, action=f"business_partner.{action}", actor=actor, tenant_id=partner.tenant_id, entity_type=ENTITY,
                       entity_id=partner.id, details=details, commit=False)


def _private_keys(values: dict[str, Any]) -> set[str]:
    return {key for key in PRIVATE_FIELDS if key in values}


def resolve_member(db: Session, tenant_id: int, member_public_id: uuid.UUID) -> int:
    member = public_id_service.get_by_public_id(db, AppUser, member_public_id, tenant_id=tenant_id)
    if member is None:
        raise PartnerError("member_not_found", field="member_id", status=404)
    return member.id


def _set_roles(db: Session, partner: BusinessPartner, roles: set[str], actor: CurrentUser | None) -> tuple[list[str], list[str]]:
    current = set(roles_of(db, [partner.id]).get(partner.id, []))
    added, removed = sorted(roles - current), sorted(current - roles)
    if removed:
        db.execute(delete(BusinessPartnerRole).where(BusinessPartnerRole.partner_id == partner.id, BusinessPartnerRole.role.in_(removed)))
    for role in added:
        db.add(BusinessPartnerRole(tenant_id=partner.tenant_id, partner_id=partner.id, role=role,
                                   created_by=actor.user_id if actor else None))
    db.flush()
    return added, removed


def create(
    db: Session, *, tenant_id: int, kind: str, values: dict[str, Any], roles: set[str], actor: CurrentUser | None,
    member_user_id: int | None = None, source: str = "manual",
) -> BusinessPartner:
    """Partner anlegen (flush, kein Commit). ``values`` noch roh; Rechte prüft der Aufrufer
    (``require_private`` für Privatfelder einer Person)."""
    clean = normalize(values)
    roles = normalize_roles(roles)
    _check_shape(kind, member_user_id, clean, roles)
    if member_user_id is not None and db.scalar(
        select(BusinessPartner.id).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id == member_user_id)
    ) is not None:
        raise PartnerError("member_exists", field="member_id", status=409)
    partner = BusinessPartner(
        tenant_id=tenant_id, kind=kind, member_user_id=member_user_id, source=source, status="active",
        created_by=actor.user_id if actor else None, updated_by=actor.user_id if actor else None,
        **{key: clean.get(key) for key in (*OWN_FIELDS, "iban", "note")},
    )
    db.add(partner)
    db.flush()
    _set_roles(db, partner, roles, actor)
    _audit(db, "created", actor, partner, {"kind": kind, "member": member_user_id is not None, "roles": sorted(roles)})
    return partner


def _require_editable(partner: BusinessPartner) -> None:
    if partner.anonymized_at is not None:
        raise PartnerError("anonymized", status=409)


def _check_version(partner: BusinessPartner, lock_version: int | None) -> None:
    if lock_version is not None and int(lock_version) != int(partner.lock_version):
        raise PartnerError("conflict", status=409)


def update(
    db: Session, partner: BusinessPartner, *, values: dict[str, Any], kind: str | None, lock_version: int | None,
    actor: CurrentUser | None,
) -> list[str]:
    """Felder setzen (nur übergebene; leer = entfernen). Gibt die geänderten Feldnamen zurück."""
    _require_editable(partner)
    _check_version(partner, lock_version)
    clean = normalize(values)
    new_kind = kind or partner.kind
    merged = {key: getattr(partner, key) for key in (*OWN_FIELDS, "iban", "note")}
    merged.update(clean)
    roles = set(roles_of(db, [partner.id]).get(partner.id, []))
    _check_shape(new_kind, partner.member_user_id, merged, roles)
    changed = [key for key, value in clean.items() if getattr(partner, key) != value]
    if new_kind != partner.kind:
        changed.append("kind")
        partner.kind = new_kind
    for key in changed:
        if key != "kind":
            setattr(partner, key, clean[key])
    if changed:
        partner.lock_version = int(partner.lock_version) + 1
        partner.updated_by = actor.user_id if actor else None
        db.flush()
        _audit(db, "updated", actor, partner, {"fields": sorted(changed)})
    return changed


def set_roles(
    db: Session, partner: BusinessPartner, roles: set[str], *, actor: CurrentUser | None, can_see_private: bool = True,
) -> tuple[list[str], list[str]]:
    _require_editable(partner)
    roles = normalize_roles(roles)
    current = set(roles_of(db, [partner.id]).get(partner.id, []))
    # Kreditor/Lieferant einer Privatperson entfernen hängt an ihrer (verborgenen) IBAN: nur mit
    # Kontaktdaten-Recht, sonst verriete die Antwort, ob eine IBAN gespeichert ist (Review GP1 F3)
    if is_private(partner) and not can_see_private and (current & set(IBAN_ROLES)) - roles:
        raise PartnerError("contact_details_required", status=403)
    if partner.iban and not roles & set(IBAN_ROLES):
        raise PartnerError("iban_needs_creditor", field="roles")
    added, removed = _set_roles(db, partner, roles, actor)
    if added or removed:
        partner.lock_version = int(partner.lock_version) + 1
        partner.updated_by = actor.user_id if actor else None
        db.flush()
        _audit(db, "role_changed", actor, partner, {"added": added, "removed": removed})
    return added, removed


def archive(db: Session, partner: BusinessPartner, *, actor: CurrentUser | None) -> None:
    """Archivieren. Zahlt der Partner bestätigt für Mitglieder (GP4), zuerst die Zuordnung beenden (409) -
    sonst ginge die nächste Beitragsrechnung still an das Kind. Offene Vorschläge entfallen (Trigger 2020)."""
    from app.services import partner_payer_service

    if partner.status == "archived":
        return
    # Sperre gegen gleichzeitiges Zuordnen (der Trigger liest den Partner FOR SHARE)
    db.execute(select(BusinessPartner.id).where(BusinessPartner.id == partner.id).with_for_update())
    links = partner_payer_service.links_for_partner(db, partner.tenant_id, partner.id)
    if any(link.status == "confirmed" for link in links):
        raise PartnerError("payer_links_active", status=409)
    partner_payer_service.audit_partner_closed(db, partner, actor, reason="partner_archived")
    partner.status = "archived"
    partner.archived_at = datetime.now(UTC)
    partner.lock_version = int(partner.lock_version) + 1
    partner.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "archived", actor, partner)


def restore(db: Session, partner: BusinessPartner, *, actor: CurrentUser | None) -> None:
    _require_editable(partner)
    if partner.status == "active":
        return
    partner.status = "active"
    partner.archived_at = None
    partner.lock_version = int(partner.lock_version) + 1
    partner.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "restored", actor, partner)


def anonymize(db: Session, partner: BusinessPartner, *, actor: CurrentUser | None, reason: str = "manual") -> None:
    """Personendaten unwiderruflich leeren (Löschbegehren, Aufbewahrungsfrist). Nummer, Art und Rollen
    bleiben, damit spätere Verweise (Rechnungen ab GP3, deren Snapshot unverändert bleibt) gültig
    bleiben. Verknüpfungen zu externen Quellen werden entfernt (enthalten übernommene Werte).
    Ein Mitglieds-Partner verliert die Verknüpfung zum Mitglied."""
    from app.services import partner_payer_service

    if partner.anonymized_at is not None:
        return
    db.execute(select(BusinessPartner.id).where(BusinessPartner.id == partner.id).with_for_update())
    # Zahler-Zuordnungen enden mit (Trigger 2020); hier nur protokolliert
    partner_payer_service.audit_partner_closed(db, partner, actor, reason=f"partner_anonymized_{reason}")
    for key in (*OWN_FIELDS, "iban", "note"):
        setattr(partner, key, None)
    partner.member_user_id = None
    now = datetime.now(UTC)
    partner.status = "archived"
    partner.archived_at = partner.archived_at or now
    partner.anonymized_at = now
    partner.lock_version = int(partner.lock_version) + 1
    partner.updated_by = actor.user_id if actor else None
    db.flush()
    links = db.execute(delete(BusinessPartnerExternalLink).where(BusinessPartnerExternalLink.partner_id == partner.id)).rowcount
    # Kundenakte (1.19 P5): Ansprechpersonen anonymisieren, Notizen löschen
    from app.services import partner_crm_service

    partner_crm_service.on_partner_anonymized(db, partner, actor=actor)
    _audit(db, "anonymized", actor, partner, {"reason": reason, "links_removed": int(links or 0)})


def delete_partner(db: Session, partner: BusinessPartner, *, actor: CurrentUser | None) -> None:
    """Endgültig löschen - nur ohne Verweise (sonst 409: archivieren oder anonymisieren)."""
    if any(references(db, partner).values()):
        raise PartnerError("referenced", status=409)
    _audit(db, "deleted", actor, partner)
    db.delete(partner)
    db.flush()


def before_members_deleted(db: Session, tenant_id: int, user_ids: list[int]) -> int:
    """Vor dem Löschen von Mitgliedern aufrufen (participant_service): protokolliert die Anonymisierung
    ihrer Mitglieds-Partner mit ausgestellten Rechnungen (``business_partner.anonymized``, Grund
    ``member_deleted``). Die Anonymisierung selbst macht der DB-Trigger
    ``hocx_business_partner_member_deleted`` (Migration 1980) - für jeden Löschpfad. Flush, kein Commit."""
    from app.models.entities import Invoice

    if not user_ids:
        return 0
    rows = list(db.scalars(
        select(BusinessPartner).where(
            BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id.in_(user_ids),
            select(Invoice.id).where(Invoice.tenant_id == tenant_id, Invoice.partner_id == BusinessPartner.id,
                                     Invoice.status != "draft").exists(),
        )
    ))
    for partner in rows:
        _audit(db, "anonymized", None, partner, {"reason": "member_deleted"})
    # Zahler-Zuordnungen der gelöschten Mitglieder und ihrer Mitglieds-Partner enden (Trigger 2020/1990)
    from app.models.partner_entities import PartnerPayerLink
    from app.services import partner_payer_service

    own_partners = select(BusinessPartner.id).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id.in_(user_ids))
    for link in db.scalars(
        select(PartnerPayerLink).where(
            PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.status.in_(partner_payer_service.OPEN_STATUSES),
            or_(PartnerPayerLink.member_user_id.in_(user_ids), PartnerPayerLink.partner_id.in_(own_partners)),
        )
    ):
        partner_payer_service._audit(db, "ended" if link.status == "confirmed" else "rejected", None, link, {"reason": "member_deleted"})
    return len(rows)


# ── Auskunft je Partner (DSG Art. 25, DSGVO Art. 15) ─────────────────────


def disclosure(db: Session, partner: BusinessPartner) -> dict[str, list[dict[str, Any]]]:
    """Alle gespeicherten Daten eines Partners (ohne Mitgliedsdaten - die stehen in der Auskunft
    des Mitglieds), dazu die an ihn ausgestellten Rechnungen und ihre Zahlungen (GP3; Entwürfe nicht,
    gleich wie die Auskunft je Person) und seine Zahler-Zuordnungen (GP4)."""
    from app.services import partner_payer_service

    roles = roles_of(db, [partner.id]).get(partner.id, [])
    invoice_rows = db.execute(
        text(
            "SELECT id, number, issue_date, due_date, total_rappen, paid_rappen, fees_rappen, fees_paid_rappen, currency, status,"
            " reference FROM invoice WHERE tenant_id = :t AND partner_id = :p AND status <> 'draft' ORDER BY issue_date NULLS LAST, id"
        ),
        {"t": partner.tenant_id, "p": partner.id},
    ).mappings().all()
    payment_rows = db.execute(
        text(
            "SELECT i.number, p.paid_on, p.amount_rappen + p.fee_rappen AS amount_rappen, i.currency, p.source FROM invoice_payment p"
            " JOIN invoice i ON i.id = p.invoice_id AND i.tenant_id = p.tenant_id"
            " WHERE i.tenant_id = :t AND i.partner_id = :p AND i.status <> 'draft' ORDER BY p.paid_on, p.id"
        ),
        {"t": partner.tenant_id, "p": partner.id},
    ).mappings().all()
    data: dict[str, list[dict[str, Any]]] = {
        "business_partner": [{
            "number": partner.number, "kind": partner.kind, "name": partner.name, "first_name": partner.first_name,
            "last_name": partner.last_name, "address_extra": partner.address_extra, "street": partner.street,
            "building_number": partner.building_number, "zip": partner.postal_code, "town": partner.town,
            "country": partner.country, "email": partner.email, "preferred_language": partner.language,
            "iban": partner.iban, "note": partner.note, "roles": ", ".join(roles), "source": partner.source,
            "status": partner.status, "created_at": partner.created_at, "archived_at": partner.archived_at,
        }],
        "partner_links": [
            {"source": "hitobito", "external_id": link.external_id, "kind": link.external_kind, "state": link.state,
             "updated_at": link.updated_at}
            for link in db.scalars(
                select(BusinessPartnerExternalLink).where(BusinessPartnerExternalLink.partner_id == partner.id)
                .order_by(BusinessPartnerExternalLink.id)
            )
        ],
        # Beträge aus Rappen in Franken (Ganzzahl / 100, gleich wie die Auskunft je Person)
        "invoices": [
            {"number": r["number"], "issue_date": r["issue_date"], "due_date": r["due_date"],
             "total": int(r["total_rappen"]) / 100, "paid": int(r["paid_rappen"]) / 100,
             "fees": int(r["fees_rappen"]) / 100, "fees_paid": int(r["fees_paid_rappen"]) / 100,
             "currency": r["currency"], "status": r["status"], "reference": r["reference"]}
            for r in invoice_rows
        ],
        "invoice_payments": [
            {"number": r["number"], "paid_on": r["paid_on"], "amount": int(r["amount_rappen"]) / 100,
             "currency": r["currency"], "source": r["source"]}
            for r in payment_rows
        ],
        # Zahler-Zuordnungen (GP4): für welche Mitglieder der Partner zahlt bzw. vorgeschlagen ist
        "payer_links": partner_payer_service.disclosure_rows_for_partner(db, partner),
        # Lieferantenrechnungen des Partners (1.19 GP6) mit den gespeicherten Zahlungsangaben (Schnappschuss)
        "supplier_invoices": [
            {"number": r["number"], "supplier_reference": r["supplier_reference"], "invoice_date": r["invoice_date"],
             "due_date": r["due_date"], "total": int(r["total_rappen"]) / 100, "paid": int(r["paid_rappen"]) / 100,
             "currency": r["currency"], "status": r["status"], "iban": r["creditor_iban"]}
            for r in db.execute(
                text(
                    "SELECT number, supplier_reference, invoice_date, due_date, total_rappen, paid_rappen, currency, status,"
                    " creditor_iban FROM supplier_invoice WHERE tenant_id = :t AND partner_id = :p AND status <> 'draft'"
                    " ORDER BY invoice_date NULLS LAST, id"
                ),
                {"t": partner.tenant_id, "p": partner.id},
            ).mappings().all()
        ],
    }
    # Kundenakte (1.19 P5): Ansprechpersonen und Verlauf-Notizen
    from app.services import partner_crm_service

    data.update(partner_crm_service.disclosure_rows(db, partner))
    return data


# ── Aufbewahrung (Entscheid Fristen 22.12.2026) ──────────────────────────


def due_for_retention(db: Session, tenant_id: int, *, years: int, today: date | None = None) -> list[int]:
    """Privatpersonen (keine Mitglieds-Partner, keine Firmen), deren letzte Rechnung UND letzte
    Änderung länger als ``years`` (Finanz-Aufbewahrung, mindestens 10) zurückliegen und die keine offene
    oder entworfene Rechnung haben. Sie werden anonymisiert (nicht gelöscht): die Snapshots der
    Rechnungen bleiben die rechtlich massgebliche Wahrheit. Auch Partner, deren Rechnungen der
    Finanz-Aufbewahrungslauf schon gelöscht hat, fallen hierunter (keine Rechnung mehr = keine junge)."""
    rows = db.execute(
        text(
            """
            SELECT p.id FROM business_partner p
            WHERE p.tenant_id = :t AND p.anonymized_at IS NULL AND p.member_user_id IS NULL AND p.kind = 'person'
              AND p.created_at < CAST(:cutoff AS date) AND p.updated_at < CAST(:cutoff AS date)
              -- zahlt er noch bestätigt für ein Mitglied (GP4), bleibt er
              AND NOT EXISTS (SELECT 1 FROM partner_payer_link l WHERE l.tenant_id = p.tenant_id AND l.partner_id = p.id
                              AND l.status IN ('suggested', 'confirmed'))
              AND NOT EXISTS (
                    SELECT 1 FROM invoice i
                    WHERE i.tenant_id = p.tenant_id AND i.partner_id = p.id
                      AND (i.status IN ('draft', 'issued', 'partially_paid')
                           OR COALESCE(i.issue_date, CAST(i.created_at AS date)) >= CAST(:cutoff AS date))
              )
              -- Lieferantenrechnungen (1.19 GP6): offene/entworfene oder junge halten den Partner
              AND NOT EXISTS (
                    SELECT 1 FROM supplier_invoice si
                    WHERE si.tenant_id = p.tenant_id AND si.partner_id = p.id
                      AND (si.status IN ('draft', 'open', 'partially_paid')
                           OR COALESCE(si.invoice_date, CAST(si.created_at AS date)) >= CAST(:cutoff AS date))
              )
            ORDER BY p.id LIMIT 2000
            """
        ),
        {"t": tenant_id, "cutoff": _years_before(today or _swiss_today(), years)},
    ).scalars().all()
    return [int(row) for row in rows]


def apply_retention(db: Session, tenant_id: int, *, years: int, today: date | None = None) -> int:
    """Automatisch im täglichen Aufbewahrungslauf (keine Bereinigungsknöpfe): fällige Partner
    anonymisieren (auditiert ``business_partner.anonymized`` mit Grund ``retention``). Flush, kein Commit."""
    count = 0
    for partner_id in due_for_retention(db, tenant_id, years=max(int(years), 10), today=today):
        partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.id == partner_id))
        if partner is None:
            continue
        anonymize(db, partner, actor=None, reason="retention")
        count += 1
    return count


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29. Februar
        return day.replace(year=day.year - years, day=28)


def _swiss_today() -> date:
    from app.services.todo_fine_service import today

    return today()


def member_partner_rows(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Für die Auskunft des Mitglieds (data_export/personal.py): sein Partner-Datensatz, falls vorhanden."""
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id == user_id))
    if partner is None:
        return []
    roles = roles_of(db, [partner.id]).get(partner.id, [])
    return [{"number": partner.number, "roles": ", ".join(roles), "status": partner.status, "iban": partner.iban,
             "note": partner.note, "created_at": partner.created_at}]
