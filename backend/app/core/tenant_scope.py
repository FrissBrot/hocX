"""Mandanten- und Systemkontext für die Row-Level-Security der Datenbank (Migration 0132_tenant_rls).

Eine angemeldete Mandanten-Anfrage bindet ihre Session an den Mandanten des Kontos
(`get_optional_current_user` in security.py, collaboration_ws.py). Ab dann setzt jede Transaktion
der Session `app.tenant_id` transaktionslokal, und PostgreSQL liefert und ändert nur noch Zeilen
dieses Mandanten - auch dann, wenn einer Abfrage im Code der tenant_id-Filter fehlt.

`set_config(..., true)` gilt nur bis zum Ende der Transaktion. Nach einem Commit setzt der
`after_begin`-Hook den Wert in der nächsten Transaktion neu, und eine an den Pool zurückgegebene
Verbindung trägt nie den Mandanten der vorherigen Anfrage weiter.

Systemkontext (Security-Audit 2026-11-28, M8 / A-03 Etappe a, A-04): Pfade, die bewusst
mandantenübergreifend arbeiten (Hintergrundjobs, Worker, Plattform-Admin, Anmeldung), erklären das
ausdrücklich mit `system_scope(db, reason)` bzw. `bind_system_scope(db, reason)`. Der Grund steht
transaktionslokal in `app.rls_system` (in der Datenbank sichtbar, z. B. für Trigger oder
Diagnose) und in `db.info`. Heute ändert er an den Policies noch nichts - Sessions ganz ohne
Kontext bleiben unbeschränkt (fail-open). Sobald alle Systempfade ihren Kontext setzen, können die
Policies auf «kein Kontext = keine Zeilen» umgestellt werden (M15, A-03 Etappe c):
`tenant_id = hocx_rls_tenant() OR (hocx_rls_tenant() IS NULL AND <app.rls_system gesetzt>)`.
Achtung für M15: `app.rls_system` kann jede Rolle selbst setzen. Der Systemzweig der Policies muss
deshalb an die Rolle gebunden sein (eigene Policy `TO hocx_app` bzw. `current_user = 'hocx_app'`),
sonst könnten hocx_connector, hocx_photo_worker oder hocx_abgabebox sich selbst «System» geben.
Ein gebundener Mandant geht dem Systemkontext immer vor; `tenant_scope(db, tenant_id)` innerhalb
eines Systemkontexts arbeitet also wieder nur in diesem Mandanten.

Neue `SessionLocal()` ohne Bindung meldet `scripts/check-security-rules.py` (Regel
`unbound-session`).

RLS ist ein zweites Sicherheitsnetz, keine Grenze gegen SQL-Injection (die Anwendung darf die
Einstellung selbst setzen). Die Prüfungen im Code (public_id_service, AccessService) bleiben
massgeblich.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

TENANT_SCOPE_KEY = "rls_tenant_id"
SYSTEM_SCOPE_KEY = "rls_system_reason"
# Bekannter Pfad ohne SQL-Kontext (nur für die Messphase M15, rls_unscoped_monitor): Sitzungsauflösung
AUTH_LOOKUP_KEY = "rls_auth_lookup"
_SET_SCOPE = text("SELECT set_config('app.tenant_id', :tenant_id, true)")
_SET_SYSTEM = text("SELECT set_config('app.rls_system', :reason, true)")

# Kurzer, fester Bezeichner aus dem Code (kein Freitext, keine Personendaten): «job:<name>»,
# «worker:<art>», «platform_admin», «auth:login» …
_REASON = re.compile(r"^[a-z][a-z0-9_.:-]{2,63}$")


def _apply(connection: Connection, tenant_id: int | None) -> None:
    connection.execute(_SET_SCOPE, {"tenant_id": "" if tenant_id is None else str(tenant_id)})


def _apply_system(connection: Connection, reason: str | None) -> None:
    connection.execute(_SET_SYSTEM, {"reason": reason or ""})


def _mark(db: Session, connection: Connection) -> None:
    """Messphase M15 (app/core/rls_unscoped_monitor.py): hat diese Transaktion einen Kontext?"""
    from app.core import rls_unscoped_monitor

    rls_unscoped_monitor.mark_connection(
        connection,
        scoped=db.info.get(TENANT_SCOPE_KEY) is not None or db.info.get(SYSTEM_SCOPE_KEY) is not None or AUTH_LOOKUP_KEY in db.info,
    )


@contextmanager
def auth_lookup(db: Session) -> Iterator[None]:
    """Sitzungsauflösung vor der Mandantenbindung (security.get_optional_current_user): bekannter,
    bewusst mandantenübergreifender Pfad (Konto, Sitzung, Rollen), den die Messphase M15 nicht als
    «ohne Kontext» zählen soll. Setzt KEIN app.rls_system (keine zusätzliche Abfrage je Anfrage,
    Performance-Audit B2) - vor der Umstellung auf «kein Kontext = keine Zeilen» (M15) bekommt
    dieser Pfad einen echten Systemkontext (RUNBOOK 37)."""
    db.info[AUTH_LOOKUP_KEY] = True
    if db.in_transaction():
        _mark(db, db.connection())
    try:
        yield
    finally:
        db.info.pop(AUTH_LOOKUP_KEY, None)
        if db.in_transaction():
            try:
                _mark(db, db.connection())
            except Exception:  # noqa: BLE001 - abgebrochene Transaktion: der nächste after_begin markiert neu
                pass


def bind_tenant_scope(db: Session, tenant_id: int | None) -> None:
    """Bindet die Session an `tenant_id` (None: Bindung aufheben - dann gilt wieder ein gesetzter
    Systemkontext bzw. gar keiner). Wirkt sofort auf eine bereits laufende Transaktion und über
    den after_begin-Hook auf alle folgenden."""
    if tenant_id is None:
        db.info.pop(TENANT_SCOPE_KEY, None)
    else:
        db.info[TENANT_SCOPE_KEY] = tenant_id
    if db.in_transaction():
        connection = db.connection()
        _apply(connection, tenant_id)
        _mark(db, connection)


def bound_tenant_id(db: Session) -> int | None:
    return db.info.get(TENANT_SCOPE_KEY)


def check_reason(reason: str) -> str:
    if not isinstance(reason, str) or not _REASON.match(reason):
        raise ValueError(f"Systemkontext braucht einen festen Bezeichner (a-z0-9_.:-), nicht {reason!r}")
    return reason


def bind_system_scope(db: Session, reason: str | None) -> None:
    """Erklärt die Session ausdrücklich zum Systempfad (bewusst mandantenübergreifend) mit festem
    Grund, z. B. für die ganze Lebensdauer einer Job-Session. None hebt den Systemkontext auf."""
    if reason is None:
        db.info.pop(SYSTEM_SCOPE_KEY, None)
    else:
        db.info[SYSTEM_SCOPE_KEY] = check_reason(reason)
    if db.in_transaction():
        connection = db.connection()
        _apply_system(connection, reason)
        _mark(db, connection)


def system_scope_reason(db: Session) -> str | None:
    return db.info.get(SYSTEM_SCOPE_KEY)


@contextmanager
def system_scope(db: Session, reason: str) -> Iterator[Session]:
    """Abschnitt im Systemkontext: hebt eine Mandantenbindung für die Dauer auf und setzt den
    Grund; danach gilt wieder der vorherige Zustand (auch nach einer Ausnahme)."""
    check_reason(reason)
    previous_tenant = bound_tenant_id(db)
    previous_reason = system_scope_reason(db)
    if previous_tenant is not None:
        bind_tenant_scope(db, None)
    bind_system_scope(db, reason)
    try:
        yield db
    finally:
        _restore(db, previous_tenant, previous_reason)


def _restore(db: Session, tenant_id: int | None, reason: str | None) -> None:
    """Vorherige Bindung wiederherstellen: zuerst db.info (ohne SQL), dann die Werte der laufenden
    Transaktion. Ist sie abgebrochen (Fehler im Abschnitt), setzt der after_begin-Hook die Werte
    in der nächsten Transaktion - die Mandantenbindung geht so nie verloren (Security-Review)."""
    for key, value in ((TENANT_SCOPE_KEY, tenant_id), (SYSTEM_SCOPE_KEY, reason)):
        if value is None:
            db.info.pop(key, None)
        else:
            db.info[key] = value
    if db.in_transaction():
        try:
            connection = db.connection()
            _apply(connection, tenant_id)
            _apply_system(connection, reason)
            _mark(db, connection)
        except Exception:  # noqa: BLE001 - abgebrochene Transaktion, siehe oben
            pass


@contextmanager
def tenant_scope(db: Session, tenant_id: int) -> Iterator[Session]:
    """Abschnitt eines Systemjobs, der für genau einen Mandanten arbeitet (A-04): bindet die
    Session an `tenant_id` und stellt danach die vorherige Bindung wieder her - auch nach einer
    Ausnahme. Ein Systemkontext bleibt gesetzt und gilt nach dem Abschnitt wieder."""
    if tenant_id is None:
        raise ValueError("tenant_scope braucht eine tenant_id")
    previous = bound_tenant_id(db)
    reason = system_scope_reason(db)
    bind_tenant_scope(db, tenant_id)
    try:
        yield db
    finally:
        _restore(db, previous, reason)


@contextmanager
def tenant_scope_suspended(db: Session) -> Iterator[None]:
    """Hebt die Bindung für eine bewusst mandantenübergreifende Systemprüfung kurz auf, z. B. die
    plattformweite Eindeutigkeit einer Login-E-Mail. Nur für Prüfungen, deren Ergebnis keine
    fremden Daten an den Aufrufer zurückgibt. Läuft im Systemkontext «tenant_scope_suspended»."""
    tenant_id = bound_tenant_id(db)
    if tenant_id is None:
        yield
        return
    with system_scope(db, "tenant_scope_suspended"):
        yield


@event.listens_for(Session, "after_begin")
def _scope_new_transaction(session: Session, transaction, connection: Connection) -> None:
    tenant_id = session.info.get(TENANT_SCOPE_KEY)
    reason = session.info.get(SYSTEM_SCOPE_KEY)
    if tenant_id is not None:
        _apply(connection, tenant_id)
    if reason is not None:
        _apply_system(connection, reason)
    _mark(session, connection)
