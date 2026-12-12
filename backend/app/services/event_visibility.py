"""Sichtbarkeit von Terminen - EINE Regel für Listen (SQL) und Einzelabrufe (hocX 1.16, Paket K6).

Muster wie ``todo_visibility.TodoReadScope``: jede Stelle, die Termine an eine Person ausgibt
(Terminliste, Kalender, «Meine Termine», Widgets, Anwesenheit, Mitteilungen, Kalender-Abo, CalDAV,
Finanzen-Auswahl), fragt diesen Scope statt selbst ``Event.tenant_id == …`` zu schreiben. Das
Modulrecht (``meetings.read`` bzw. «eingeladen») prüft weiter die Route - der Scope regelt Mandant
und Stufe.

Regel (Plan «Klassifizierung + Lesekreise» 2.3/3, Entscheid F2 = C):

- **App** (Kanal ``app``): Termine bis zur Clearance der Person (Höchststufe der Rollen; ab
  «vertraulich» nur mit MFA-Nachweis der Sitzung). Darüber ist ein Termin wie unbekannt (404,
  fehlt in Listen und Zählungen). Termine haben keinen Lesekreis (F8): «vertraulich» folgt dem
  Modulrecht ∧ Höchststufe der Rolle - auch für Eingeladene.
- **Abo** (Kanal ``feed``, ICS und CalDAV ohne MFA): Termine, die die Person in der App sehen kann
  (Höchststufe der Rollen ohne Sitzungsbezug); über der Feed-Obergrenze («intern») nur als
  neutraler Block «Vertraulich – in hocX öffnen» ohne Titel, Beschreibung und Ort (``redacted``).
- **Mail** (Kanal ``mail``): Inhalte nur bis «intern» (``mail_shows_details``); darüber nur ein
  neutraler Hinweis mit Link (``notifications/events.py``).
- **Connector**: eigene harte Grenze in ``claude_access`` (``Principal.clearance``, ``emit``) und
  RESTRICTIVE-Policy für ``hocx_connector`` (Migration 1220).

``EventReadScope.clause()`` ist die SQL-Bedingung für jede Liste und Zählung; ``can_read`` prüft ein
geladenes Objekt mit derselben Regel. Schreiben bleibt strenger (eigene Rechteprüfung der
Schreibwege); wer einen Termin nicht sieht, kann ihn auch nicht ändern (gleiche 404).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS
from app.models.entities import Event
from app.services import content_access


@dataclass(frozen=True)
class EventReadScope:
    """Welche Termine eine Anfrage sehen darf. Aufbauen nur über ``event_read_scope`` /
    ``event_feed_scope`` bzw. ``EventReadScope.whole_tenant`` (Systempfade)."""

    tenant_id: int | None
    # Höchste wirksame Stufe, die überhaupt erscheint
    max_level: int
    # Bis zu dieser Stufe mit Inhalt (Titel, Beschreibung, Ort); darüber neutral (nur Kanal feed)
    detail_level: int
    channel: str = "app"

    @classmethod
    def whole_tenant(cls, tenant_id: int) -> EventReadScope:
        """Alle Termine eines Mandanten - nur für Systempfade ohne Person (Jobs, Synchronisation),
        nie für Anfragen einer Person."""
        level = content_access.MAX_STORED_LEVEL
        return cls(tenant_id=tenant_id, max_level=level, detail_level=level, channel="system")

    def clause(self, event: Any = Event):
        """SQL-Bedingung «Termin sichtbar» auf ``event`` (Event oder ein Alias davon)."""
        if self.tenant_id is None or self.max_level < 0:
            return false()
        return (event.tenant_id == self.tenant_id) & (content_access.effective_level_expr(event) <= self.max_level)

    def level_of(self, event: Any) -> int:
        return content_access.effective_level(getattr(event, "classification", None), getattr(event, "classification_min", None))

    def can_read(self, event: Any) -> bool:
        """Einzelprüfung mit derselben Regel wie ``clause``."""
        if event is None or self.tenant_id is None or getattr(event, "tenant_id", None) != self.tenant_id:
            return False
        return 0 <= self.level_of(event) <= self.max_level

    def redacted(self, event: Any) -> bool:
        """Sichtbar, aber nur als neutraler Block (Kanal feed: über der Obergrenze des Abos)."""
        return self.can_read(event) and self.level_of(event) > self.detail_level


def event_read_scope(user: Any) -> EventReadScope:
    """Sichtbarkeit in der App (Kanal app) für ``user`` (``CurrentUser``)."""
    clearance = content_access.clearance_for(user, "app")
    return EventReadScope(
        tenant_id=clearance.tenant_id, max_level=clearance.max_level, detail_level=clearance.max_level, channel="app",
    )


def event_feed_scope(user: Any) -> EventReadScope:
    """Kalender-Abo und CalDAV (Kanal feed): erscheinen dürfen Termine bis zur Höchststufe der Rollen
    (was die Person in der App öffnen kann - ein Abo hat keine Sitzung und damit keinen
    MFA-Nachweis); mit Inhalt nur bis zur Feed-Obergrenze, darüber neutral (F2 = C)."""
    feed = content_access.clearance_for(user, "feed")
    return EventReadScope(
        tenant_id=feed.tenant_id, max_level=max(feed.role_level, feed.max_level), detail_level=feed.max_level, channel="feed",
    )


def mail_shows_details(event: Any) -> bool:
    """Mail und Postfach (Kanal mail): Titel, Datum und Ort nur bis zur Obergrenze «intern»; ein
    vertraulicher Termin erscheint nur neutral mit Link (``notifications/events.py``, ``inbox.py``)."""
    level = content_access.effective_level(getattr(event, "classification", None), getattr(event, "classification_min", None))
    cap = CLASSIFICATION_CHANNEL_CAPS.get("mail")
    return level <= (content_access.INTERNAL if cap is None else cap)


def get_readable(db: Session, scope: EventReadScope, event_id: int) -> Event | None:
    """Termin per interner ID nur, wenn der Scope ihn zeigt (sonst None wie unbekannt)."""
    return db.scalar(select(Event).where(Event.id == event_id, scope.clause()))


def visible_event_ids(db: Session, scope: EventReadScope, event_ids) -> set[int]:
    """Teilmenge sichtbarer Termine (Nachfilter für Treffer aus anderen Quellen)."""
    ids = sorted({int(event_id) for event_id in event_ids if event_id is not None})
    if not ids:
        return set()
    return set(db.scalars(select(Event.id).where(Event.id.in_(ids), scope.clause())))


def label_shown_everywhere(event: Any) -> bool:
    """Darf der Titel des Termins als Bezeichnung an *anderen* Objekten erscheinen (Fotogruppe,
    Abgabe-Element, Upload-Ergebnis), deren Liste die Clearance der Person nicht kennt? Nur bis
    «intern»; ein vertraulicher Termin bleibt dort unbenannt (K6)."""
    if event is None:
        return False
    level = content_access.effective_level(getattr(event, "classification", None), getattr(event, "classification_min", None))
    return level <= content_access.INTERNAL


def event_level_cap_for_protocol(db: Session, protocol_id: int | None) -> int:
    """Höchste Terminstufe, die in ein Protokoll übernommen werden darf (Blöcke «pro Termin», Block
    aus Termin, Feldabgleich): die Stufe des Protokolls, mindestens «intern». So gelangt kein
    vertraulicher Termin in ein internes Protokoll (K6, Security-Review P1)."""
    from app.models.entities import Protocol

    level = None
    if protocol_id is not None:
        level = db.scalar(select(content_access.effective_level_expr(Protocol)).where(Protocol.id == protocol_id))
    return max(content_access.INTERNAL, int(level) if level is not None else content_access.INTERNAL)


def shown_title_expr(event_table: Any):
    """SQL: Titel eines (Alias-)Termins nur bis «intern», sonst NULL - für Bezeichnungen an anderen
    Objekten (Fälligkeit einer Pendenz «zum Termin …», nächste Sitzung), die Listen, PDFs, Kalender
    und Connector ohne Clearance der Person ausgeben (K6)."""
    from sqlalchemy import case, func

    level = func.greatest(event_table.c.classification, event_table.c.classification_min)
    return case((level <= content_access.INTERNAL, event_table.c.title), else_=None)
