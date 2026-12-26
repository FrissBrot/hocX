"""Zentraler Weg für Benachrichtigungen an Personen (Migration 0170, docs/NOTIFICATIONS.md).

Fachcode ruft nur ``publish`` auf - in seiner eigenen Transaktion, damit bei einem Rollback nichts
verschickt wird. Wer die Nachricht bekommt, ob sie noch aktuell ist und wie sie aussieht, prüft
der Versand-Loop (dispatch.py) erst beim Versand: dann gelten die aktuellen Einstellungen,
Rechte und Daten. Kanäle: E-Mail (SMTP, email_transport.py) und seit 1.11 die App (inbox.py,
Glocke) - beide aus derselben Veröffentlichung, je Kategorie in den Einstellungen wählbar.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Notification
from app.notifications.catalog import GROUP_SUFFIX_SEPARATOR, KINDS

# ``deferred()``: Antwort eines Daten-Laders (dispatch.ITEM_LOADERS) für einen Eintrag, der jetzt nicht versendet
# werden darf, später aber wieder gültig werden kann (z. B. Protokoll wieder geöffnet): der Eintrag
# bleibt offen und wird später erneut geprüft, statt als überholt verworfen zu werden.
def deferred() -> dict[str, Any]:
    """Je Aufruf ein neues Dict (Loader ergänzen ihre Einträge danach teils noch, z. B. open_total)."""
    return {"_deferred": True}


def is_deferred(item: dict[str, Any] | None) -> bool:
    return bool(item) and item.get("_deferred") is True


def publish(
    db: Session,
    *,
    kind: str,
    tenant_id: int,
    recipient_ids: Iterable[int],
    subject_id: int | None = None,
    payload: dict[str, Any] | None = None,
    dedupe: str | None = None,
    deliver_after: datetime | None = None,
    group_suffix: str | None = None,
) -> int:
    """Legt je Empfänger eine Benachrichtigung an (ohne Commit). `dedupe` macht sie einmalig:
    der Schlüssel wird je Empfänger zu ``<kind>:<dedupe>:<empfänger>`` und eine zweite
    Veröffentlichung wird still ignoriert. Liefert die Zahl neuer Zeilen.

    ``deliver_after`` (1.19, Roadmap D): fester Versandzeitpunkt statt «jetzt + Wartezeit der Art»,
    z. B. die gesammelte Meldung um 18:00 Ortszeit (``core/swiss_date.next_swiss_time``); ein
    Zeitpunkt vor der Wartezeit der Art gilt nicht (nie früher als ohne Angabe). Der App-Eintrag
    entsteht trotzdem sofort - die Glocke bündelt selbst.
    ``group_suffix`` (1.19): eigene Mail je Vorgang (z. B. je Versand einer Einladung), gespeichert
    als ``<gruppe>#<zusatz>``; Lader und Texte bleiben die der Gruppe (``catalog.base_group``)."""
    spec = KINDS[kind]
    earliest = datetime.now(timezone.utc) + spec.delay
    if deliver_after is not None and deliver_after.tzinfo is None:
        raise ValueError("deliver_after braucht eine Zeitzone")
    deliver_after = earliest if deliver_after is None else max(deliver_after, earliest)
    group_key = spec.group
    if group_suffix is not None:
        suffix = str(group_suffix).strip()
        if not suffix or GROUP_SUFFIX_SEPARATOR in suffix or len(suffix) > 64:
            raise ValueError("group_suffix: 1-64 Zeichen ohne Trenner")
        group_key = f"{spec.group}{GROUP_SUFFIX_SEPARATOR}{suffix}"
    created: list[int] = []
    for recipient_id in dict.fromkeys(recipient_ids):
        if recipient_id is None:
            continue
        # Art ohne Mail (nur App): Eintrag gleich als übersprungen protokollieren - er dient der
        # Einmaligkeit (dedupe) und dem Versandprotokoll, der Versand-Loop fasst ihn nie an.
        statement = insert(Notification).values(
            tenant_id=tenant_id, recipient_id=recipient_id, kind=kind, group_key=group_key, subject_id=subject_id,
            payload=payload or {}, dedupe_key=f"{kind}:{dedupe}:{recipient_id}" if dedupe is not None else None,
            status="pending" if spec.mail else "skipped", skip_reason=None if spec.mail else "app_only", deliver_after=deliver_after,
        ).on_conflict_do_nothing(constraint="uq_notification_dedupe_key").returning(Notification.id)
        if db.execute(statement).all():
            created.append(recipient_id)
    if created and spec.inbox:
        from app.notifications import inbox

        inbox.add(db, kind=kind, tenant_id=tenant_id, recipient_ids=created, subject_id=subject_id, payload=payload)
    return len(created)
