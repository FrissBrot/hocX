"""Zahler-Zuordnung (1.19 GP4): einziger Schreibweg für ``partner_payer_link``.

Ein Geschäftspartner zahlt für ein Mitglied (z. B. Eltern für ihr Kind). Regeln (Bau-Prüfung
``geschaeftspartner-BAU-PRUEFUNG.md`` 2.1, Entscheide 19.12./22.12.2026):

- **Kein Link = Selbstzahler.** Höchstens ein bestätigter Link je Mitglied (Teil-Unique in 2020).
- Der Import (GP5) legt nie selbst eine wirksame Zuordnung an, nur ``suggested``; wirksam wird sie erst mit
  der Bestätigung durch die Kasse (``finances.manage``). Eine von Hand angelegte Zuordnung ist diese
  Bestätigung. Abgelehnte Paarungen kommen nicht wieder.
- Wirksam für einen Beitragslauf ist ein bestätigter Link mit ``valid_from`` ≤ Rechnungsdatum an einen
  aktiven, nicht anonymisierten Partner (``resolve_payers``). Endet ein Link, gilt er nicht mehr.
- Archivieren/Anonymisieren des Partners und Löschen des Mitglieds beenden Links in der Datenbank
  (Trigger 2020) - für jeden Weg. Das Archivieren von Hand verlangt vorher das bewusste Beenden.
- Rückfall ohne Eltern-Person (Entscheid E1 c/b): Partner «Eltern von <Kind>» an die Adresse des Kindes
  (``create_parent_fallback``), Name von Hand ergänzbar.
- 12-Monats-Regel (Fristen-Entscheid): Eltern-Partner ohne Rechnung, deren Kinder alle seit mehr als
  12 Monaten ausgetreten bzw. gelöscht sind, löscht der tägliche Aufbewahrungslauf (``apply_parent_retention``).

Audit nur mit IDs (``partner_payer.suggested|confirmed|rejected|ended``), nie Namen. Die Zuordnung
Kind ↔ Zahler geht an keine KI (keine Rechte für Connector/Assistent, kein Werkzeug).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import AppUser, PersonContact
from app.models.partner_entities import BusinessPartner, PartnerPayerLink
from app.services import business_partner_service as partners
from app.services import public_id_service
from app.services.audit_service import AuditService

ENTITY = "partner_payer_link"
OPEN_STATUSES = ("suggested", "confirmed")
PARENT_RETENTION_MONTHS = 12
# «Eltern von <Kind>» je Sprache des Kindes (Rückfall E1 b); Text steht auf Brief und QR-Zahlteil
PARENT_LABEL = {"de": "Eltern von", "fr": "Parents de", "it": "Genitori di", "en": "Parents of"}
NAME_MAX = 70


class PayerError(ValueError):
    """Kuratierter Fachfehler (ValueError → keine Fehlerprotokoll-Zeile)."""

    def __init__(self, code: str, *, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status

    def detail(self) -> dict[str, Any]:
        return {"code": f"payer_{self.code}", "message": "Zahler-Zuordnung nicht möglich"}


def _today() -> date:
    from app.services.todo_fine_service import today

    return today()


def _audit(db: Session, action: str, actor: CurrentUser | None, link: PartnerPayerLink, details: dict | None = None) -> None:
    AuditService().log(
        db, action=f"partner_payer.{action}", actor=actor, tenant_id=link.tenant_id, entity_type=ENTITY, entity_id=link.id,
        details={"partner_id": link.partner_id, "member_id": link.member_user_id, **(details or {})}, commit=False,
    )


# ── Lesen ────────────────────────────────────────────────────────────────


def get(db: Session, tenant_id: int, public_id: uuid.UUID) -> PartnerPayerLink | None:
    return public_id_service.get_by_public_id(db, PartnerPayerLink, public_id, tenant_id=tenant_id)


def links_for_member(db: Session, tenant_id: int, member_user_id: int) -> list[PartnerPayerLink]:
    return list(db.scalars(
        select(PartnerPayerLink).where(PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id == member_user_id)
        .order_by(PartnerPayerLink.id.desc())
    ))


SUMMARY_LIMIT = 500


def links_by_status(db: Session, tenant_id: int, statuses: tuple[str, ...]) -> list[PartnerPayerLink]:
    """Sammelansicht «Zahler»: Zuordnungen mit diesen Status, neueste zuerst (höchstens ``SUMMARY_LIMIT``)."""
    return list(db.scalars(
        select(PartnerPayerLink).where(PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.status.in_(statuses))
        .order_by(PartnerPayerLink.id.desc()).limit(SUMMARY_LIMIT)
    ))


def links_for_partner(db: Session, tenant_id: int, partner_id: int) -> list[PartnerPayerLink]:
    return list(db.scalars(
        select(PartnerPayerLink).where(PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.partner_id == partner_id)
        .order_by(PartnerPayerLink.id.desc())
    ))


def open_link_count(db: Session, partner: BusinessPartner) -> int:
    """Offene (vorgeschlagene oder bestätigte) Zuordnungen, für die der Partner zahlt."""
    from sqlalchemy import func

    return int(db.scalar(
        select(func.count()).select_from(PartnerPayerLink).where(
            PartnerPayerLink.tenant_id == partner.tenant_id, PartnerPayerLink.partner_id == partner.id,
            PartnerPayerLink.status.in_(OPEN_STATUSES),
        )
    ) or 0)


def usable(partner: BusinessPartner | None) -> bool:
    return partner is not None and partner.status == "active" and partner.anonymized_at is None


def resolve_payers(db: Session, tenant_id: int, user_ids: set[int] | list[int], on_date: date) -> dict[int, BusinessPartner]:
    """Wirksamer Zahler je Mitglied am Stichtag (Rechnungsdatum des Laufs): bestätigter Link mit
    ``valid_from`` ≤ Stichtag an einen aktiven, nicht anonymisierten Partner. Mitglieder ohne Eintrag sind
    Selbstzahler. Mandantenscharf (Link UND Partner)."""
    ids = set(user_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(PartnerPayerLink.member_user_id, BusinessPartner)
        .join(BusinessPartner, (BusinessPartner.id == PartnerPayerLink.partner_id) & (BusinessPartner.tenant_id == PartnerPayerLink.tenant_id))
        .where(
            PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id.in_(ids),
            PartnerPayerLink.status == "confirmed", PartnerPayerLink.valid_from <= on_date,
            BusinessPartner.tenant_id == tenant_id, BusinessPartner.status == "active", BusinessPartner.anonymized_at.is_(None),
        )
    ).all()
    return {int(member_id): partner for member_id, partner in rows}


@dataclass(frozen=True)
class PayerContact:
    email: str
    has_address: bool


def payer_contacts(db: Session, tenant_id: int, payers: list[BusinessPartner]) -> dict[int, PayerContact]:
    """Zustellweg je Zahler-Partner (E-Mail, vollständige Adresse) - gleiche Quellen wie der
    Rechnungs-Snapshot (``invoice_service._recipient_snapshot_for_partner``): Mitglieds-Partner aus
    ``app_user``/``person_contact``, sonst aus dem Partner."""
    result: dict[int, PayerContact] = {}
    member_ids = {p.member_user_id for p in payers if p.member_user_id is not None}
    members = {u.id: u for u in db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(member_ids)))} if member_ids else {}
    contacts = {
        c.user_id: c for c in db.scalars(select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(member_ids)))
    } if member_ids else {}
    for partner in payers:
        if partner.member_user_id is not None:
            member = members.get(partner.member_user_id)
            contact = contacts.get(partner.member_user_id)
            result[partner.id] = PayerContact(
                email=((member.email if member else "") or "").strip(),
                has_address=bool(contact and contact.street and contact.zip and contact.town),
            )
        else:
            result[partner.id] = PayerContact(
                email=(partner.email or "").strip(),
                has_address=bool((partner.street or "").strip() and (partner.postal_code or "").strip() and (partner.town or "").strip()),
            )
    return result


# ── Schreiben ────────────────────────────────────────────────────────────


def _member(db: Session, tenant_id: int, member_user_id: int) -> AppUser:
    member = db.scalar(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id == member_user_id))
    if member is None:
        raise PayerError("member_not_found", status=404)
    return member


def _check_pair(partner: BusinessPartner, member_user_id: int) -> None:
    if not usable(partner):
        raise PayerError("partner_inactive", status=409)
    if partner.member_user_id is not None and partner.member_user_id == member_user_id:
        raise PayerError("self", status=422)


def _confirmed_of(db: Session, tenant_id: int, member_user_id: int) -> PartnerPayerLink | None:
    return db.scalar(
        select(PartnerPayerLink).where(
            PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id == member_user_id,
            PartnerPayerLink.status == "confirmed",
        ).with_for_update()
    )


def _end(db: Session, link: PartnerPayerLink, actor: CurrentUser | None, *, reason: str) -> None:
    link.status = "ended"
    link.valid_to = max(_today(), link.valid_from)
    link.lock_version = int(link.lock_version) + 1
    link.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "ended", actor, link, {"reason": reason})


def assign(
    db: Session, *, tenant_id: int, member_user_id: int, partner: BusinessPartner, actor: CurrentUser | None,
    valid_from: date | None = None, replace: bool = False, reason: str = "manual",
) -> PartnerPayerLink:
    """Zahler von Hand festlegen (= bestätigt). Hat das Mitglied schon einen bestätigten Zahler, nur mit
    ``replace`` (der bisherige endet heute) - sonst 409. Flush, kein Commit."""
    _member(db, tenant_id, member_user_id)
    _check_pair(partner, member_user_id)
    current = _confirmed_of(db, tenant_id, member_user_id)
    if current is not None and replace and valid_from is not None and valid_from > _today():
        # Sonst entstünde eine Lücke (alter Zahler endet heute, neuer gilt erst später): das Kind zahlte still
        raise PayerError("replace_future", status=422)
    if current is not None:
        if current.partner_id == partner.id:
            raise PayerError("already_assigned", status=409)
        if not replace:
            raise PayerError("other_assigned", status=409)
        _end(db, current, actor, reason="replaced")
    # Ein offener Vorschlag für dieselbe Paarung wird zur Bestätigung (kein zweiter Datensatz)
    suggestion = db.scalar(
        select(PartnerPayerLink).where(
            PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id == member_user_id,
            PartnerPayerLink.partner_id == partner.id, PartnerPayerLink.status == "suggested",
        )
    )
    if suggestion is not None and (valid_from is None or valid_from == suggestion.valid_from):
        return _confirm(db, suggestion, actor)
    if suggestion is not None:
        _reject(db, suggestion, actor, reason="replaced")
    link = PartnerPayerLink(
        tenant_id=tenant_id, member_user_id=member_user_id, partner_id=partner.id, status="confirmed", source="manual",
        valid_from=valid_from or _today(), confirmed_at=datetime.now(UTC), confirmed_by=actor.user_id if actor else None,
        created_by=actor.user_id if actor else None, updated_by=actor.user_id if actor else None,
    )
    db.add(link)
    db.flush()
    _audit(db, "confirmed", actor, link, {"source": "manual", "reason": reason})
    return link


def suggest(
    db: Session, *, tenant_id: int, member_user_id: int, partner: BusinessPartner, actor: CurrentUser | None,
    source: str = "manual",
) -> PartnerPayerLink | None:
    """Vorschlag anlegen (z. B. aus hitobito, GP5). ``None``, wenn die Paarung schon offen ist oder einmal
    abgelehnt wurde (kommt nicht wieder). Nie wirksam ohne Bestätigung. Flush, kein Commit."""
    _member(db, tenant_id, member_user_id)
    if not usable(partner) or (partner.member_user_id is not None and partner.member_user_id == member_user_id):
        return None
    existing = db.scalar(
        select(PartnerPayerLink.id).where(
            PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id == member_user_id,
            PartnerPayerLink.partner_id == partner.id, PartnerPayerLink.status.in_(("suggested", "confirmed", "rejected")),
        ).limit(1)
    )
    if existing is not None:
        return None
    link = PartnerPayerLink(
        tenant_id=tenant_id, member_user_id=member_user_id, partner_id=partner.id, status="suggested",
        source=source if source in ("manual", "hitobito") else "manual", valid_from=_today(),
        created_by=actor.user_id if actor else None, updated_by=actor.user_id if actor else None,
    )
    db.add(link)
    db.flush()
    _audit(db, "suggested", actor, link, {"source": link.source})
    return link


def _confirm(db: Session, link: PartnerPayerLink, actor: CurrentUser | None) -> PartnerPayerLink:
    link.status = "confirmed"
    link.confirmed_at = datetime.now(UTC)
    link.confirmed_by = actor.user_id if actor else None
    link.lock_version = int(link.lock_version) + 1
    link.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "confirmed", actor, link, {"source": link.source})
    return link


def _reject(db: Session, link: PartnerPayerLink, actor: CurrentUser | None, *, reason: str = "manual") -> None:
    link.status = "rejected"
    link.lock_version = int(link.lock_version) + 1
    link.updated_by = actor.user_id if actor else None
    db.flush()
    _audit(db, "rejected", actor, link, {"reason": reason})


def _check_version(link: PartnerPayerLink, lock_version: int | None) -> None:
    if lock_version is not None and int(lock_version) != int(link.lock_version):
        raise PayerError("conflict", status=409)


def confirm(db: Session, link: PartnerPayerLink, *, actor: CurrentUser | None, replace: bool = False,
            lock_version: int | None = None) -> PartnerPayerLink:
    """Vorschlag bestätigen (Kasse). Bestehender anderer Zahler nur mit ``replace``."""
    _check_version(link, lock_version)
    if link.status != "suggested" or link.member_user_id is None:
        raise PayerError("not_suggested", status=409)
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == link.tenant_id, BusinessPartner.id == link.partner_id))
    _check_pair(partner, link.member_user_id)
    current = _confirmed_of(db, link.tenant_id, link.member_user_id)
    if current is not None:
        if not replace:
            raise PayerError("other_assigned", status=409)
        _end(db, current, actor, reason="replaced")
    return _confirm(db, link, actor)


def reject(db: Session, link: PartnerPayerLink, *, actor: CurrentUser | None, lock_version: int | None = None) -> None:
    _check_version(link, lock_version)
    if link.status != "suggested":
        raise PayerError("not_suggested", status=409)
    _reject(db, link, actor)


def end(db: Session, link: PartnerPayerLink, *, actor: CurrentUser | None, lock_version: int | None = None) -> None:
    """Zuordnung beenden (ab heute zahlt das Mitglied wieder selbst)."""
    _check_version(link, lock_version)
    if link.status != "confirmed":
        raise PayerError("not_confirmed", status=409)
    _end(db, link, actor, reason="manual")


def audit_partner_closed(db: Session, partner: BusinessPartner, actor: CurrentUser | None, *, reason: str) -> list[PartnerPayerLink]:
    """Vor dem Archivieren/Anonymisieren aufrufen: protokolliert, welche offenen Zuordnungen der Trigger
    ``hocx_partner_payer_partner_closed`` beendet bzw. ablehnt. Gibt die betroffenen Links zurück."""
    links = list(db.scalars(
        select(PartnerPayerLink).where(
            PartnerPayerLink.tenant_id == partner.tenant_id, PartnerPayerLink.partner_id == partner.id,
            PartnerPayerLink.status.in_(OPEN_STATUSES),
        )
    ))
    for link in links:
        _audit(db, "ended" if link.status == "confirmed" else "rejected", actor, link, {"reason": reason})
    return links


def create_parent_fallback(db: Session, *, tenant_id: int, member_user_id: int, actor: CurrentUser | None) -> BusinessPartner:
    """Rückfall «Eltern von <Kind>» (Entscheid E1 b/c): Privatperson-Partner mit der Adresse des Kindes
    (Sprache des Kindes), Rolle Debitor. Der Name lässt sich danach von Hand ergänzen. Die Adresse wird
    kopiert (die Eltern wohnen dort), nicht verknüpft. Rechte (Kontaktdaten) prüft der Aufrufer."""
    member = _member(db, tenant_id, member_user_id)
    contact = db.scalar(select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id == member.id))
    language = member.preferred_language if member.preferred_language in PARENT_LABEL else "de"
    child = (f"{member.first_name or ''} {member.last_name or ''}".strip() or (member.display_name or "")).strip()
    name = f"{PARENT_LABEL[language]} {child}".strip()[:NAME_MAX].strip()
    values: dict[str, Any] = {"last_name": name, "language": language}
    if contact is not None:
        values.update({
            "address_extra": contact.address_extra, "street": contact.street, "postal_code": contact.zip,
            "town": contact.town, "country": contact.country,
        })
    try:
        return partners.create(db, tenant_id=tenant_id, kind="person", values={k: v for k, v in values.items() if v},
                               roles={"debtor"}, actor=actor)
    except partners.PartnerError as exc:
        # Kindsadresse passt nicht in den Partner-Stamm (z. B. zu lang): ohne Adresse anlegen, Kasse ergänzt
        if exc.code in ("too_long", "invalid_characters", "country_invalid"):
            return partners.create(db, tenant_id=tenant_id, kind="person", values={"last_name": name, "language": language},
                                   roles={"debtor"}, actor=actor)
        raise


# ── Auskunft ─────────────────────────────────────────────────────────────


def disclosure_rows_for_member(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Auskunft des Mitglieds: wer für es zahlt (nur Partnernummer, keine Daten Dritter) und für wen es
    selbst als Mitglieds-Partner zahlt (Name des Mitglieds)."""
    rows: list[dict[str, Any]] = []
    for link, number in db.execute(
        select(PartnerPayerLink, BusinessPartner.number)
        .join(BusinessPartner, (BusinessPartner.id == PartnerPayerLink.partner_id) & (BusinessPartner.tenant_id == PartnerPayerLink.tenant_id))
        .where(PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.member_user_id == user_id)
        .order_by(PartnerPayerLink.id)
    ):
        rows.append({"direction": "paid_by", "other": f"#{number}", "status": link.status, "source": link.source,
                     "valid_from": link.valid_from, "valid_to": link.valid_to})
    own = db.scalar(select(BusinessPartner.id).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id == user_id))
    if own is not None:
        rows.extend(_pays_for(db, tenant_id, own))
    return rows


def _pays_for(db: Session, tenant_id: int, partner_id: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for link, display in db.execute(
        select(PartnerPayerLink, AppUser.display_name)
        .outerjoin(AppUser, (AppUser.id == PartnerPayerLink.member_user_id) & (AppUser.tenant_id == PartnerPayerLink.tenant_id))
        .where(PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.partner_id == partner_id)
        .order_by(PartnerPayerLink.id)
    ):
        # Nur wirksame (bestätigte/beendete) Zuordnungen nennen das Mitglied; ein Vorschlag oder eine
        # Ablehnung kann ein fremdes Kind betreffen (Review GP4) - dann ohne Namen.
        named = link.status in ("confirmed", "ended")
        rows.append({"direction": "pays_for", "other": (display or "") if named else "", "status": link.status,
                     "source": link.source, "valid_from": link.valid_from, "valid_to": link.valid_to})
    return rows


def disclosure_rows_for_partner(db: Session, partner: BusinessPartner) -> list[dict[str, Any]]:
    """Auskunft je Partner: für welche Mitglieder er zahlt bzw. vorgeschlagen ist."""
    return _pays_for(db, partner.tenant_id, partner.id)


# ── 12-Monats-Regel für Eltern-Partner (Fristen-Entscheid 22.12.2026) ─────


def _months_before(day: date, months: int) -> date:
    """Gleicher Kalendertag ``months`` Monate früher; gibt es ihn nicht (31., 29.02.), der letzte Tag
    des Zielmonats (05.12.2026 → 05.12.2025; 31.03.2027 mit 13 Monaten → 29.02.2026 gibt es nicht → 28.02.2026)."""
    import calendar

    year, month = divmod(day.month - 1 - months, 12)
    target_year, target_month = day.year + year, month + 1
    return date(target_year, target_month, min(day.day, calendar.monthrange(target_year, target_month)[1]))


def parent_partners_due(db: Session, tenant_id: int, *, today: date | None = None, months: int = PARENT_RETENTION_MONTHS) -> list[int]:
    """Eltern-Partner zum Löschen: Privatperson (kein Mitglieds-Partner, keine Firma, nicht anonymisiert)
    mit mindestens einer Zahler-Zuordnung, ohne jede Rechnung, ohne Änderung seit der Frist, und **jedes**
    zugeordnete Kind ist seit mehr als ``months`` Monaten ausgetreten (``left_at``) oder gelöscht
    (``valid_to`` der durch das Löschen beendeten Zuordnung). Ein Kind, das noch Mitglied ist, hält den
    Partner - auch bei beendeter Zuordnung (kein stilles Löschen eines aktiven Haushalts). Nur Partner ohne
    andere Rolle als Debitor (ein Gönner oder Lieferant ist mehr als ein Eltern-Partner)."""
    cutoff = _months_before(today or _today(), months)
    rows = db.execute(
        text(
            """
            SELECT p.id FROM business_partner p
            WHERE p.tenant_id = :t AND p.anonymized_at IS NULL AND p.member_user_id IS NULL AND p.kind = 'person'
              AND p.updated_at < CAST(:cutoff AS date)
              -- nur reine Zahler (Rolle höchstens Debitor): Gönner, Lieferanten usw. bleiben
              AND NOT EXISTS (SELECT 1 FROM business_partner_role r WHERE r.partner_id = p.id AND r.role <> 'debtor')
              AND EXISTS (SELECT 1 FROM partner_payer_link l WHERE l.tenant_id = p.tenant_id AND l.partner_id = p.id)
              AND NOT EXISTS (SELECT 1 FROM invoice i WHERE i.tenant_id = p.tenant_id AND i.partner_id = p.id)
              AND NOT EXISTS (
                    SELECT 1 FROM partner_payer_link l
                    LEFT JOIN app_user u ON u.id = l.member_user_id AND u.tenant_id = l.tenant_id
                    WHERE l.tenant_id = p.tenant_id AND l.partner_id = p.id
                      AND NOT (
                            (l.member_user_id IS NULL AND l.valid_to IS NOT NULL AND l.valid_to < CAST(:cutoff AS date))
                         OR (u.id IS NOT NULL AND u.left_at IS NOT NULL AND u.left_at < CAST(:cutoff AS date))
                      )
              )
            ORDER BY p.id LIMIT 2000
            """
        ),
        {"t": tenant_id, "cutoff": cutoff},
    ).scalars().all()
    return [int(row) for row in rows]


def apply_parent_retention(db: Session, tenant_id: int, *, today: date | None = None) -> int:
    """Automatisch im täglichen Aufbewahrungslauf (keine Knöpfe): fällige Eltern-Partner endgültig löschen
    (Zuordnungen fallen mit). Auditiert ``business_partner.deleted`` mit Grund ``parent_retention``.
    Flush, kein Commit."""
    count = 0
    for partner_id in parent_partners_due(db, tenant_id, today=today):
        partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.id == partner_id))
        # Alle Verweise ausser den Zuordnungen selbst (die ausgetretener Kinder fallen mit) sperren
        if partner is None or any(count for key, count in partners.references(db, partner).items() if key != "payer_links"):
            continue
        partners._audit(db, "deleted", None, partner, {"reason": "parent_retention"})
        db.delete(partner)
        db.flush()
        count += 1
    return count
