"""Kontaktdaten der Personen (hocX 1.17, P1; Konzept personen-listen-KONZEPT-v2, Abschnitte 4 und 6).

Einziger Schreibweg für Übername (``app_user.nickname``) und Kontaktdaten (``person_contact``):
prüft und normalisiert die Werte, schreibt je geändertem Feld eine Verlaufszeile mit altem und neuem
Wert (``person_contact_change``) und einen Audit-Eintrag nur mit Feldnamen und Zähler (nie Werte).

Rechte (Entscheid R3):

- Übername: für alle Mitglieder sichtbar; fremde ändern mit ``participants.manage``.
- Adresse, Telefon, Geburtsdatum anderer Personen: ansehen nur mit ``participants.contact_details``
  **und** MFA-Nachweis der Sitzung (das Recht macht die Rolle MFA-pflichtig; in der Übergangsfrist
  ohne Faktor gibt es trotzdem keine Kontaktdaten). Ändern mit ``participants.manage`` und diesem
  Recht.
- Selbstbearbeitung: die angemeldete Person liest und ändert nur die eigenen Angaben (Routen unter
  ``/me``, ohne Personen-ID). Wirkt sofort, Quelle «self».

Verlauf: Aufbewahrung je Organisation (``tenant_retention_policy.contact_history_months``, ab Werk
unbegrenzt, Entscheid R5); der Job ``contact_history_purge`` löscht nur, wenn eine Frist gesetzt ist.
«Wert samt Verlauf entfernen» (Löschbegehren) leert ein Feld und löscht dessen Verlaufszeilen.

Kontaktdaten sind nie Quelle eines Kreises, einer Pendenzen-Gruppe oder einer Abgabe; der Connector,
die Abgabebox und der Foto-Dienst haben keine Datenbankrechte auf die Tabellen (Migration 1500).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, require_permission
from app.models import AppUser, PersonContact, PersonContactChange, TenantRetentionPolicy
from app.services.audit_service import AuditService

_logger = logging.getLogger(__name__)

NICKNAME = "nickname"
CONTACT_FIELDS: tuple[str, ...] = ("birthdate", "phone_mobile", "phone_other", "address_extra", "street", "zip", "town", "country")
ALL_FIELDS: tuple[str, ...] = (NICKNAME, *CONTACT_FIELDS)
ADDRESS_FIELDS: tuple[str, ...] = ("address_extra", "street", "zip", "town")
SOURCES: tuple[str, ...] = ("self", "manual", "import", "hitobito", "retention")
DEFAULT_COUNTRY = "CH"
MAX_LENGTH = {NICKNAME: 60, "address_extra": 200, "street": 200, "zip": 20, "town": 100}
HISTORY_LIMIT = 500
# Lese-Audit fremder Kontaktdaten: höchstens ein Eintrag je Betrachter/Person in diesem Fenster
VIEW_AUDIT_INTERVAL_MINUTES = 10
VIEW_AUDIT_ACTION = "participant.contact_viewed"
_PURGE_BATCH = 5000
_E164 = re.compile(r"^\+[1-9][0-9]{6,14}$")
_PHONE_CHARS = re.compile(r"[\s/.\-–()]")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class ContactValueError(ValueError):
    """Ungültiger Wert; ``code`` für die Übersetzung im Frontend, ``field`` betroffenes Feld."""

    def __init__(self, field: str, code: str) -> None:
        super().__init__(f"{field}: {code}")
        self.field = field
        self.code = code

    def detail(self) -> dict[str, Any]:
        return {"code": f"contact_{self.code}", "message": "Ungültiger Wert", "params": {"field": self.field}}


# ── Rechte ───────────────────────────────────────────────────────────────


def can_see_contact_details(user: CurrentUser) -> bool:
    """Adresse, Telefon, Geburtsdatum anderer Personen: Recht und MFA-Nachweis der Sitzung."""
    return user.can(P.PARTICIPANTS_CONTACT_DETAILS) and bool(user.mfa_verified)


def require_contact_details(user: CurrentUser) -> None:
    require_permission(user, P.PARTICIPANTS_CONTACT_DETAILS)
    if not user.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "contact_details_mfa_required", "message": "Kontaktdaten nur mit zweitem Faktor"},
        )


def require_manage_contact_details(user: CurrentUser) -> None:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_contact_details(user)


# ── Prüfen und Normalisieren ─────────────────────────────────────────────


def _swiss_today() -> date:
    from app.services.todo_fine_service import today

    return today()


def normalize_phone(raw: str | None) -> str | None:
    """Telefonnummer als E.164 (``+41791234567``). Nationale Schreibweise (``079 123 45 67``) gilt als
    Schweiz, ``0041`` als ``+41``, «(0)» nach der Landesvorwahl entfällt."""
    value = (raw or "").strip()
    if not value:
        return None
    value = value.replace("(0)", "")
    value = _PHONE_CHARS.sub("", value)
    if value.startswith("00"):
        value = "+" + value[2:]
    elif value.startswith("0"):
        value = "+41" + value[1:]
    if not _E164.fullmatch(value):
        raise ContactValueError("phone", "phone_invalid")
    if value.startswith("+41") and len(value) != 12:
        raise ContactValueError("phone", "phone_invalid")
    return value


def normalize_country(raw: str | None) -> str | None:
    value = (raw or "").strip().upper()
    if not value:
        return None
    if not _COUNTRY.fullmatch(value):
        raise ContactValueError("country", "country_invalid")
    return value


def normalize_birthdate(raw: date | str | None) -> date | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, str):
        try:
            raw = date.fromisoformat(raw)
        except ValueError as exc:
            raise ContactValueError("birthdate", "birthdate_invalid") from exc
    if isinstance(raw, datetime):
        raw = raw.date()
    if raw < date(1900, 1, 1) or raw > _swiss_today():
        raise ContactValueError("birthdate", "birthdate_invalid")
    return raw


def _normalize_text(field: str, raw: str | None) -> str | None:
    value = " ".join((raw or "").split())
    if not value:
        return None
    # Keine Steuer-, Format- (Bidi, Nullbreite) oder privaten Zeichen: der Übername steht für alle sichtbar beim Namen
    if any(unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs") for char in value):
        raise ContactValueError(field, "invalid_characters")
    if len(value) > MAX_LENGTH[field]:
        raise ContactValueError(field, "too_long")
    return value


def normalize(values: dict[str, Any]) -> dict[str, Any]:
    """Nur die übergebenen Felder; leer = entfernen (None). Unbekannte Felder sind ein Fehler."""
    result: dict[str, Any] = {}
    for field, raw in values.items():
        if field not in ALL_FIELDS:
            raise ContactValueError(field, "unknown_field")
        if field in ("phone_mobile", "phone_other"):
            try:
                result[field] = normalize_phone(raw)
            except ContactValueError as exc:
                raise ContactValueError(field, exc.code) from exc
        elif field == "country":
            result[field] = normalize_country(raw)
        elif field == "birthdate":
            result[field] = normalize_birthdate(raw)
        else:
            result[field] = _normalize_text(field, raw)
    return result


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


# ── Lesen ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ContactData:
    nickname: str | None
    birthdate: date | None = None
    phone_mobile: str | None = None
    phone_other: str | None = None
    address_extra: str | None = None
    street: str | None = None
    zip: str | None = None
    town: str | None = None
    country: str | None = None
    updated_at: datetime | None = None


def _person(db: Session, tenant_id: int, user_id: int) -> AppUser:
    person = db.scalar(select(AppUser).where(AppUser.id == user_id, AppUser.tenant_id == tenant_id))
    if person is None:
        raise LookupError("person not found")
    return person


def _contact_row(db: Session, tenant_id: int, user_id: int, *, for_update: bool = False) -> PersonContact | None:
    statement = select(PersonContact).where(PersonContact.user_id == user_id, PersonContact.tenant_id == tenant_id)
    if for_update:
        statement = statement.with_for_update()
    return db.scalar(statement)


def get_contact(db: Session, tenant_id: int, user_id: int) -> ContactData:
    """Übername und Kontaktdaten; legt nie eine Zeile an (keine Schreibzugriffe auf GET-Wegen)."""
    person = _person(db, tenant_id, user_id)
    row = _contact_row(db, tenant_id, user_id)
    if row is None:
        return ContactData(nickname=person.nickname)
    return ContactData(nickname=person.nickname, updated_at=row.updated_at, **{field: getattr(row, field) for field in CONTACT_FIELDS})


def history(db: Session, tenant_id: int, user_id: int, *, limit: int = HISTORY_LIMIT) -> list[PersonContactChange]:
    _person(db, tenant_id, user_id)
    return list(db.scalars(
        select(PersonContactChange)
        .where(PersonContactChange.tenant_id == tenant_id, PersonContactChange.user_id == user_id)
        .order_by(PersonContactChange.changed_at.desc(), PersonContactChange.id.desc())
        .limit(limit)
    ))


def actor_names(db: Session, tenant_id: int, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {
        row.id: row.display_name
        for row in db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(ids)))
    }


# ── Lese-Audit (1.17-Nachtrag) ───────────────────────────────────────────


def audit_view(db: Session, *, viewer: CurrentUser, user_id: int, view: str) -> bool:
    """Ansehen fremder Kontaktdaten protokollieren: wer (actor), wessen Daten (entity_id), wann.
    Keine Werte, nur ``view`` («contact» oder «history»). Eigene Daten erzeugen keinen Eintrag.

    Bewusste Ausnahme von SECURITY-RULES 3.1 (GET schreibt nicht): der Eintrag ist ein
    append-only-Nachweis im Audit-Log, keine fachliche Zustandsänderung - Muster wie
    ``activity.viewed`` (routes/activity.py). Gegen Fluten höchstens ein Eintrag je Betrachter und
    Person in ``VIEW_AUDIT_INTERVAL_MINUTES`` (Kontakt und Verlauf zusammen).

    Committet (AuditService) - danach ist die Mandantenbindung der Sitzung weg; darum erst
    aufrufen, wenn die Antwort fertig gelesen ist. Gibt zurück, ob ein Eintrag geschrieben wurde."""
    if user_id == viewer.user_id:
        return False
    recent = db.scalar(
        text(
            "SELECT 1 FROM audit_log WHERE actor_user_id = :viewer AND tenant_id = :tenant_id AND action = :action"
            " AND entity_type = 'participant' AND entity_id = :user_id"
            " AND created_at > now() - make_interval(mins => :minutes) LIMIT 1"
        ),
        {
            "viewer": viewer.user_id, "tenant_id": viewer.current_tenant_id, "action": VIEW_AUDIT_ACTION,
            "user_id": user_id, "minutes": VIEW_AUDIT_INTERVAL_MINUTES,
        },
    )
    if recent is not None:
        return False
    AuditService().log(
        db, action=VIEW_AUDIT_ACTION, actor=viewer, tenant_id=viewer.current_tenant_id, entity_type="participant",
        entity_id=user_id, details={"view": view},
    )
    return True


# ── Schreiben ────────────────────────────────────────────────────────────


def update(
    db: Session, *, tenant_id: int, user_id: int, values: dict[str, Any], actor: CurrentUser | None, source: str,
    commit: bool = True,
) -> list[str]:
    """Felder setzen (nur die übergebenen; leer = entfernen). Gibt die geänderten Felder zurück.
    Verlauf je Feld, Audit nur mit Feldnamen. Committet (``commit=False`` für den hitobito-Abgleich,
    der je Person in einer gemeinsamen Transaktion schreibt und selbst committet)."""
    if source not in SOURCES:
        raise ValueError(f"unbekannte Quelle {source!r}")
    clean = normalize(values)
    person = _person(db, tenant_id, user_id)
    row = _contact_row(db, tenant_id, user_id, for_update=True)
    current: dict[str, Any] = {NICKNAME: person.nickname}
    for field in CONTACT_FIELDS:
        current[field] = getattr(row, field) if row is not None else None
    # Vorgabe Schweiz: Adresse ohne Land
    if "country" not in clean and current["country"] is None and any(clean.get(field) for field in ADDRESS_FIELDS):
        clean["country"] = DEFAULT_COUNTRY
    zip_code = clean.get("zip", current["zip"])
    country = clean.get("country", current["country"])
    if zip_code and country in ("CH", "LI") and ("zip" in clean or "country" in clean) and not re.fullmatch(r"[0-9]{4}", zip_code):
        raise ContactValueError("zip", "zip_invalid")

    changed = [field for field in ALL_FIELDS if field in clean and clean[field] != current[field]]
    if not changed:
        return []
    # Hoheit hitobito (P6): ein über die Verbindung geführtes Kontaktfeld lässt sich in hocX nicht
    # von Hand (self/manual/import) ändern - geändert wird in hitobito. Der Abgleich selbst
    # (source='hitobito') und der Löschlauf (source='retention') sind die Schreibwege der Quelle.
    if source in ("self", "manual", "import"):
        from app.services.connections.hitobito import ownership

        ownership.ensure_contact_editable(db, person, changed)
    actor_id = actor.user_id if actor is not None else None
    now = datetime.now(UTC)
    for field in changed:
        db.add(PersonContactChange(
            tenant_id=tenant_id, user_id=user_id, field=field, old_value=_as_text(current[field]), new_value=_as_text(clean[field]),
            actor_id=actor_id, source=source, changed_at=now,
        ))
    if NICKNAME in changed:
        person.nickname = clean[NICKNAME]
    contact_changes = [field for field in changed if field != NICKNAME]
    if contact_changes:
        if row is None:
            row = PersonContact(tenant_id=tenant_id, user_id=user_id)
            db.add(row)
        for field in contact_changes:
            setattr(row, field, clean[field])
        row.updated_at = now
        row.updated_by = actor_id
    db.flush()
    AuditService().log(
        db, action="participant.contact_updated", actor=actor, tenant_id=tenant_id, entity_type="participant", entity_id=user_id,
        details={"fields": changed, "count": len(changed), "source": source}, commit=False,
    )
    if commit:
        db.commit()
    return changed


def erase_field(db: Session, *, tenant_id: int, user_id: int, field: str, actor: CurrentUser) -> int:
    """«Wert samt Verlauf entfernen» (Löschbegehren): Feld leeren und alle Verlaufszeilen dieses
    Felds löschen, ohne neue Verlaufszeile. Gibt die Anzahl gelöschter Verlaufszeilen zurück."""
    if field not in ALL_FIELDS:
        raise ContactValueError(field, "unknown_field")
    person = _person(db, tenant_id, user_id)
    if field == NICKNAME:
        person.nickname = None
    else:
        row = _contact_row(db, tenant_id, user_id, for_update=True)
        if row is not None:
            setattr(row, field, None)
            row.updated_at = datetime.now(UTC)
            row.updated_by = actor.user_id
    result = db.execute(delete(PersonContactChange).where(
        PersonContactChange.tenant_id == tenant_id, PersonContactChange.user_id == user_id, PersonContactChange.field == field,
    ))
    removed = int(result.rowcount or 0)
    # Alte Werte eines Mitglieder-Imports (1.20 I8, nur für «Rückgängig» gemerkt) gehören zum Verlauf
    from app.services import member_import_batch_service

    member_import_batch_service.forget_fields(db, tenant_id, user_id, [field])
    AuditService().log(
        db, action="participant.contact_erased", actor=actor, tenant_id=tenant_id, entity_type="participant", entity_id=user_id,
        details={"field": field, "history_removed": removed}, commit=False,
    )
    db.commit()
    return removed


def apply_contact_exit(db: Session, *, tenant_id: int, user_id: int) -> dict[str, int]:
    """Löschfrist bei Austritt (P7): Adresse, Telefon und Geburtsdatum einer Person leeren und deren
    Verlauf löschen (Weg wie ``erase_field``, aber alle Kontaktfelder auf einmal). Übername, Name,
    E-Mail und Journal bleiben unberührt. Je geleertem Feld bleibt eine Verlaufszeile mit
    ``source='retention'`` ohne alten/neuen Wert als Nachweis, dass hier gelöscht wurde. Audit nur
    mit Zählern, nie mit Werten. Committet NICHT (der Aufrufer/Vorschlags-Entscheid committet).

    Idempotent: ein zweiter Lauf findet keine Werte und keinen fremden Verlauf mehr. Eingefrorene
    Protokolle und Snapshots in Bussen/Rechnungen liegen nicht in diesen Tabellen und bleiben so
    unberührt."""
    _person(db, tenant_id, user_id)  # existiert, eigener Mandant (sonst LookupError)
    now = datetime.now(UTC)
    row = _contact_row(db, tenant_id, user_id, for_update=True)
    cleared: list[str] = []
    if row is not None:
        for field in CONTACT_FIELDS:
            if getattr(row, field) is not None:
                cleared.append(field)
                setattr(row, field, None)
        if cleared:
            row.updated_at = now
            row.updated_by = None
    # Verlauf aller Kontaktfelder löschen (Übername-Verlauf bleibt: der Übername bleibt bestehen).
    result = db.execute(delete(PersonContactChange).where(
        PersonContactChange.tenant_id == tenant_id, PersonContactChange.user_id == user_id, PersonContactChange.field != NICKNAME,
    ))
    removed = int(result.rowcount or 0)
    from app.services import member_import_batch_service

    member_import_batch_service.forget_fields(db, tenant_id, user_id, list(CONTACT_FIELDS))
    # Nachweis: je tatsächlich geleertem Feld eine Zeile ohne Werte (nach dem Löschen eingefügt).
    for field in cleared:
        db.add(PersonContactChange(
            tenant_id=tenant_id, user_id=user_id, field=field, old_value=None, new_value=None,
            actor_id=None, source="retention", changed_at=now,
        ))
    db.flush()
    AuditService().log(
        db, action="retention.contact_exit_applied", tenant_id=tenant_id, entity_type="participant", entity_id=user_id,
        details={"fields_cleared": len(cleared), "history_removed": removed}, commit=False,
    )
    return {"fields_cleared": len(cleared), "history_removed": removed}


# ── Aufbewahrung des Verlaufs ────────────────────────────────────────────


def purge_tenant(db: Session, tenant_id: int, months: int, *, now: datetime | None = None) -> int:
    """Verlaufszeilen älter als ``months`` Monate (30 Tage je Monat) löschen; der Stand bleibt."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=30 * months)
    total = 0
    while True:
        ids = list(db.scalars(
            select(PersonContactChange.id)
            .where(PersonContactChange.tenant_id == tenant_id, PersonContactChange.changed_at < cutoff)
            .limit(_PURGE_BATCH)
        ))
        if not ids:
            break
        db.execute(delete(PersonContactChange).where(PersonContactChange.tenant_id == tenant_id, PersonContactChange.id.in_(ids)))
        db.commit()
        total += len(ids)
        if len(ids) < _PURGE_BATCH:
            break
    return total


def run_purge_job(db: Session) -> dict[str, int]:
    """Job ``contact_history_purge`` (täglich): nur Organisationen mit gesetzter Frist (ab Werk keine). Dazu die alten
    Werte abgelaufener Mitglieder-Importe (``import_batch_change``, 30 Tage)."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "deleted": 0, "failed": 0, "import_changes": 0}
    # Alte Werte abgelaufener Mitglieder-Importe (1.20 I8): nur für «Rückgängig» (30 Tage) gemerkt, danach weg
    try:
        from app.services import member_import_batch_service

        stats["import_changes"] = member_import_batch_service.purge_expired(db)
    except Exception as exc:  # noqa: BLE001 - Verlauf trotzdem aufräumen; Fehler sichtbar im Fehlerprotokoll
        db.rollback()
        _logger.exception("Mitglieder-Import: alte Werte nicht gelöscht")
        stats["failed"] += 1
        record_system_error(db, exc=exc)
    policies = list(db.execute(
        select(TenantRetentionPolicy.tenant_id, TenantRetentionPolicy.contact_history_months)
        .where(TenantRetentionPolicy.contact_history_months.is_not(None))
        .order_by(TenantRetentionPolicy.tenant_id)
    ))
    db.commit()
    for tenant_id, months in policies:
        try:
            with tenant_scope(db, tenant_id):
                deleted = purge_tenant(db, tenant_id, int(months))
                if deleted:
                    AuditService().log(
                        db, action="participant.contact_history_purged", tenant_id=tenant_id, entity_type="tenant", entity_id=tenant_id,
                        details={"deleted": deleted, "months": int(months)},
                    )
            stats["tenants"] += 1
            stats["deleted"] += deleted
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            _logger.exception("Verlauf der Kontaktdaten: Mandant %s fehlgeschlagen", tenant_id)
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    return stats
