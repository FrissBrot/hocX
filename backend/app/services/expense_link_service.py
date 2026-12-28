"""Persönlicher Auslagen-Link (1.20 K13 FU5, Entscheid E3 a): Auslagen ohne Login einreichen.

Die Kasse (``expenses.decide``) stellt einer bestimmten Person einen Link aus. Auf der öffentlichen Seite ``/auslage``
reicht die Person damit eigene Auslagen ein - **als sie selbst** (``requested_by`` = die Person), mit denselben Regeln
wie in der App (``expense_service``: Beleg je Position, Upload-Pipeline, ein Geschäftsjahr, Dubletten, Vier-Augen,
Buchung erst bei der Freigabe). Kein anonymer Link: ohne Person kein Konto für die Auszahlung und kein Vier-Augen.

Sicherheit (SECURITY-RULES 1.5, 1.6, 3.2, 3.4, 3.6; Muster ``event_rsvp_link_service``):
- 256 Bit Zufall, gespeichert wird nur der SHA-256-Hash; Token nur im URL-Fragment und im POST-Body.
- Je Person höchstens ein aktiver Link (ein neuer widerruft den alten), gültig ``VALIDITY``.
- Bei jedem Zugriff neu geprüft: nicht widerrufen/abgelaufen, Organisation nicht gesperrt, Abo-Funktion Finanzen,
  Person aktiv und mit Recht «Auslagen einreichen». Sonst ``resolve`` → None (überall dieselbe 404, kein Orakel).
- Die Seite zeigt nur Organisation, Vorname und Stand der eigenen Auslagen (Titel, Betrag, Status) - nie Belege,
  Kontoangaben oder Daten anderer.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.tenant_scope import bind_tenant_scope
from app.models import AppUser, Tenant
from app.models.expense_entities import ExpenseLinkToken

# kurz gehalten: der Link trägt die Kontoangabe für die Auszahlung (Security-Review FU5 Fund 3)
VALIDITY = timedelta(days=30)
TOKEN_MAX_LENGTH = 200
PAGE_PATH = "/auslage"


class LinkError(ValueError):
    def __init__(self, code: str, status: int = 422):
        super().__init__(code)
        self.code = code
        self.status = status


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _person_user(db: Session, person: AppUser) -> CurrentUser | None:
    """Die Person als «gekürzter» Benutzer (eigene Rechte und Abo-Funktionen, ohne MFA): ohne «Auslagen einreichen» bzw.
    ohne Finanzen kein Link."""
    from app.core.security import build_current_user

    if not person.is_active:
        return None
    user = build_current_user(db, person, mfa_verified=False)
    if not user.can(P.EXPENSES_SUBMIT) or F.FINANCE not in user.current_tenant_features:
        return None
    # über den Link nur «Auslagen einreichen» - auch wenn die Person in der App mehr darf (Security-Review FU5 Fund 4)
    return replace(user, permissions=frozenset({P.EXPENSES_SUBMIT.value}))


def issue(db: Session, actor: CurrentUser, person_id: int) -> tuple[ExpenseLinkToken, str]:
    """Neuer Link für ``person_id`` im Mandanten der Kasse (ohne Commit); widerruft einen bisherigen."""
    from app.services.tenant_deletion_service import tenant_locked

    person = db.scalar(select(AppUser).where(AppUser.id == person_id, AppUser.tenant_id == actor.current_tenant_id))
    if person is None or tenant_locked(db, actor.current_tenant_id):
        raise LinkError("person_not_found", status=404)
    if _person_user(db, person) is None:
        raise LinkError("person_cannot_submit")
    now = _now()
    for old in db.scalars(select(ExpenseLinkToken).where(
        ExpenseLinkToken.tenant_id == person.tenant_id, ExpenseLinkToken.user_id == person.id, ExpenseLinkToken.revoked_at.is_(None),
    )).all():
        old.revoked_at = now
    token = secrets.token_urlsafe(32)
    row = ExpenseLinkToken(tenant_id=person.tenant_id, user_id=person.id, token_hash=hash_token(token), created_by=actor.user_id,
                           created_at=now, expires_at=now + VALIDITY)
    db.add(row)
    db.flush()
    return row, token


def active(db: Session, tenant_id: int) -> list[tuple[ExpenseLinkToken, AppUser]]:
    now = _now()
    return [tuple(r) for r in db.execute(
        select(ExpenseLinkToken, AppUser).join(AppUser, AppUser.id == ExpenseLinkToken.user_id)
        .where(ExpenseLinkToken.tenant_id == tenant_id, AppUser.tenant_id == tenant_id, ExpenseLinkToken.revoked_at.is_(None),
               ExpenseLinkToken.expires_at > now)
        .order_by(ExpenseLinkToken.created_at.desc())
    ).all()]


def revoke(db: Session, tenant_id: int, public_id) -> bool:
    row = db.scalar(select(ExpenseLinkToken).where(ExpenseLinkToken.tenant_id == tenant_id, ExpenseLinkToken.public_id == public_id))
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = _now()
    db.flush()
    return True


def token_active(token: str) -> bool:
    """Schnelle Vorprüfung ohne Request-Session (Multipart-Schutz vor dem Lesen des Uploads): gibt es den Link,
    ist er weder widerrufen noch abgelaufen? Nur Ja/Nein; alles Weitere prüft ``resolve`` in der Route."""
    from app.core.db import system_session

    if not token or len(token) > TOKEN_MAX_LENGTH:
        return False
    with system_session("public_link:expense_link_precheck") as db:
        return db.scalar(select(ExpenseLinkToken.id).where(
            ExpenseLinkToken.token_hash == hash_token(token), ExpenseLinkToken.revoked_at.is_(None), ExpenseLinkToken.expires_at > _now(),
        )) is not None


@dataclass
class Access:
    token: ExpenseLinkToken
    person: AppUser
    user: CurrentUser
    tenant_name: str


def resolve(db: Session, token: str, *, touch: bool = True) -> Access | None:
    """Gültiger Link oder None - ohne zu verraten, woran es scheitert. Die Suche nach dem Hash läuft im Systemkontext
    der Route; ein gültiger Link bindet danach den Mandanten des Links (RLS)."""
    if not token or len(token) > TOKEN_MAX_LENGTH:
        return None
    row = db.scalar(select(ExpenseLinkToken).where(ExpenseLinkToken.token_hash == hash_token(token)))
    now = _now()
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, row.tenant_id):
        return None
    bind_tenant_scope(db, row.tenant_id)
    person = db.scalar(select(AppUser).where(AppUser.id == row.user_id, AppUser.tenant_id == row.tenant_id))
    user = _person_user(db, person) if person is not None else None
    if user is None:
        bind_tenant_scope(db, None)
        return None
    if touch:
        row.last_used_at = now
        db.flush()
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == row.tenant_id)) or ""
    return Access(token=row, person=person, user=user, tenant_name=tenant_name)


def page_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}{PAGE_PATH}#token={token}"
