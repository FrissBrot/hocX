"""Einstellungen der Person je Kategorie und Kanal (Standard aus catalog.CATEGORIES).

Kanäle (1.11): ``enabled`` = E-Mail (wie bisher), ``app_enabled`` = «In hocX». Bestandsschutz: eine
gespeicherte Mail-Einstellung bleibt, die App ist standardmässig an. Mindestens ein Kanal bleibt
je Kategorie an. Pflichtmitteilungen (Konto und Sicherheit, Mitteilungen des Betreibers) kommen
immer per Mail; dort ist nur «In hocX» wählbar.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import NotificationPreference, Participant, PlatformNotificationSettings
from app.notifications.catalog import CATEGORIES, INBOX_CATEGORIES, MAIL_CATEGORIES
from app.schemas.notifications import NotificationPreferenceRead, NotificationPreferencesRead, NotificationPreferencesWrite


def _listed(key: str) -> bool:
    """In den Einstellungen sichtbar: abschaltbare Kategorie oder Pflichtmitteilung mit App-Kanal."""
    category = CATEGORIES[key]
    return category.configurable or key in INBOX_CATEGORIES


def read(db: Session, user_id: int, tenant_id: int) -> NotificationPreferencesRead:
    stored = {
        row.category: row
        for row in db.execute(
            select(NotificationPreference.category, NotificationPreference.enabled, NotificationPreference.app_enabled)
            .where(NotificationPreference.user_id == user_id, NotificationPreference.tenant_id == tenant_id)
        ).all()
    }
    person = db.get(Participant, user_id)
    platform = db.get(PlatformNotificationSettings, 1)
    permissions: frozenset[str] | None = None
    if any(category.permission for category in CATEGORIES.values()):
        from app.core.security import load_role_permissions

        permissions = load_role_permissions(db, user_id)[0]
    # Bussen aus (Abo oder Organisationsschalter, core/fines_switch.py): Kategorie nicht anbieten;
    # gespeicherte Einstellungen bleiben für das Wiedereinschalten stehen
    from app.core import fines_switch

    fines_on = fines_switch.fines_enabled(db, tenant_id)
    preferences = []
    for key, category in CATEGORIES.items():
        if not _listed(key) or not (category.permission is None or (permissions is not None and category.permission in permissions)):
            continue
        if key == "fines" and not fines_on:
            continue
        row = stored.get(key)
        mail_available = key in MAIL_CATEGORIES
        app_available = key in INBOX_CATEGORIES
        preferences.append(NotificationPreferenceRead(
            category=key,
            enabled=mail_available and (not category.configurable or bool(row.enabled if row else category.default)),
            app_enabled=app_available and bool(row.app_enabled if row else True),
            mail_locked=mail_available and not category.configurable,
            mail_available=mail_available,
            app_available=app_available,
        ))
    return NotificationPreferencesRead(
        preferences=preferences,
        has_email=bool(person and (person.email or "").strip()),
        email_enabled=bool(platform and platform.email_enabled),
    )


def write(db: Session, user_id: int, tenant_id: int, payload: NotificationPreferencesWrite) -> NotificationPreferencesRead:
    """Nur geänderte Kanäle; ValueError bei unbekannter Kategorie oder wenn beide Kanäle aus wären."""
    now = datetime.now(timezone.utc)
    current = {preference.category: preference for preference in read(db, user_id, tenant_id).preferences}
    for preference in payload.preferences:
        category = CATEGORIES.get(preference.category)
        shown = current.get(preference.category)
        if category is None or shown is None:
            raise ValueError("Unknown notification category")
        mail = shown.enabled if preference.enabled is None or not category.configurable or not shown.mail_available else preference.enabled
        app = shown.app_enabled if preference.app_enabled is None or not shown.app_available else preference.app_enabled
        if not mail and not app:
            raise ValueError("At least one channel must stay enabled")
        # Pflichtmitteilung: «enabled» bleibt true (der Versand prüft es ohnehin nicht)
        stored_mail = mail if category.configurable else True
        statement = insert(NotificationPreference).values(
            tenant_id=tenant_id, user_id=user_id, category=preference.category, enabled=stored_mail, app_enabled=app, updated_at=now,
        ).on_conflict_do_update(
            index_elements=[NotificationPreference.user_id, NotificationPreference.category],
            set_={"enabled": stored_mail, "app_enabled": app, "updated_at": now},
        )
        db.execute(statement)
        current[preference.category] = shown.model_copy(update={"enabled": mail, "app_enabled": app})
    db.commit()
    return read(db, user_id, tenant_id)
