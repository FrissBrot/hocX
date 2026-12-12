"""Versandprotokoll der E-Mails für das Plattform-Admin-Portal (/admin/notifications).

Die Tabelle notification ist Warteschlange und Protokoll zugleich (90 Tage, dann gelöscht, siehe
dispatch.run). Hier wird sie mandantenübergreifend gelesen - nur für Admin-Owner, und jeder Abruf
wird im Audit-Log festgehalten (wie das Fehlerprotokoll, PRIV-013). Der Mailinhalt selbst wird nie
gespeichert und erscheint deshalb auch hier nicht: nur wer, was, wann und mit welchem Ergebnis."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import AppUser, Notification, Tenant
from app.schemas.admin import NotificationLogEntry, NotificationLogPage
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.notifications.catalog import KINDS

STATUSES = ("pending", "sent", "skipped", "failed")


def status_counts(db: Session) -> dict[str, int]:
    """Anzahl E-Mails je Ergebnis über das ganze Protokoll (90 Tage) - Kennzahlen über der Tabelle,
    unabhängig von Suche und Filtern. Jeder Status ist enthalten, auch mit 0."""
    counts = dict.fromkeys(STATUSES, 0)
    for status, count in db.execute(select(Notification.status, func.count()).group_by(Notification.status)).all():
        if status in counts:
            counts[status] = int(count)
    return counts


def list_log(
    db: Session, *, status: str | None = None, search: str | None = None, kind: str | None = None, limit: int = 50, offset: int = 0,
) -> NotificationLogPage:
    conditions = []
    if status:
        conditions.append(Notification.status == status)
    if kind:
        conditions.append(Notification.kind == kind)
    needle = (search or "").strip()
    if needle:
        # % und _ sind Text (vorher entfernt: «max_muster@…» fand die Adresse nicht mehr)
        pattern = contains_pattern(needle)
        conditions.append(or_(*(column.ilike(pattern, escape=LIKE_ESCAPE) for column in (Tenant.name, AppUser.display_name, AppUser.email))))
    base = (
        select(Notification, Tenant.name.label("tenant_name"), AppUser.display_name.label("recipient_name"), AppUser.email.label("recipient_email"))
        .join(Tenant, Tenant.id == Notification.tenant_id)
        .join(AppUser, AppUser.id == Notification.recipient_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(func.coalesce(Notification.sent_at, Notification.deliver_after).desc(), Notification.id.desc()).limit(limit).offset(offset)
    ).all()
    items = [
        NotificationLogEntry(
            id=row.Notification.public_id,
            created_at=row.Notification.created_at,
            deliver_after=row.Notification.deliver_after,
            sent_at=row.Notification.sent_at,
            tenant_name=row.tenant_name,
            recipient_name=row.recipient_name,
            # Sicherheitshinweis «E-Mail geändert» geht an die alte Adresse
            recipient_email=(row.Notification.payload or {}).get("old_email") if row.Notification.kind == "security.email_changed" else row.recipient_email,
            kind=row.Notification.kind,
            status=row.Notification.status,
            skip_reason=row.Notification.skip_reason,
            attempts=row.Notification.attempts,
            last_error=row.Notification.last_error,
            can_retry=can_retry(row.Notification),
        )
        for row in rows
    ]
    return NotificationLogPage(items=items, total=int(total), counts=status_counts(db))


# Einmal-Links (Zurücksetzen, Einladung) und der Hinweis an die alte Adresse nicht: ein erneuter
# Versand stellt einen neuen, gültigen Link aus - dafür gibt es den eigenen Weg mit Passkey
# (Benutzer › «Zurücksetzungslink senden», Step-up «user-credentials»).
NOT_RETRYABLE_GROUPS = frozenset({"account.password_reset", "account.invite", "account.email_changed", "account.passkey_reset"})


def can_retry(notification: Notification) -> bool:
    """«Erneut senden» (1.10): nur endgültig fehlgeschlagene Mails einer bekannten Art. Übersprungene
    (z. B. «von der Person abgeschaltet», keine Berechtigung) bleiben übersprungen."""
    kind = KINDS.get(notification.kind)
    return notification.status == "failed" and kind is not None and kind.group not in NOT_RETRYABLE_GROUPS


def retry(db: Session, notification: Notification) -> bool:
    """Fehlgeschlagene Mail wieder in die Warteschlange (ohne Commit): Versuche zurück, sofort fällig.
    Ob sie noch aktuell ist, Einstellungen und Rechte prüft der Versand-Loop wie immer erst beim
    Versand. False, wenn die Mail nicht (mehr) fehlgeschlagen ist."""
    if not can_retry(notification):
        return False
    notification.status = "pending"
    notification.attempts = 0
    notification.skip_reason = None
    notification.deliver_after = datetime.now(timezone.utc)
    db.flush()
    return True
