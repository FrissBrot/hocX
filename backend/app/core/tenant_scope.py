"""Mandanten- und Systemkontext für die Row-Level-Security der Datenbank (Migration 0132_tenant_rls).

Eine angemeldete Mandanten-Anfrage bindet ihre Session an den Mandanten des Kontos
(`get_optional_current_user` in security.py, collaboration_ws.py). Ab dann setzt jede Transaktion
der Session `app.tenant_id` transaktionslokal, und PostgreSQL liefert und ändert nur noch Zeilen
dieses Mandanten - auch dann, wenn einer Abfrage im Code der tenant_id-Filter fehlt.

`set_config(..., true)` gilt nur bis zum Ende der Transaktion. Nach einem Commit setzt der
`after_begin`-Hook den Wert in der nächsten Transaktion neu, und eine an den Pool zurückgegebene
Verbindung trägt nie den Mandanten der vorherigen Anfrage weiter.

Systemkontext (Security-Audit 2026-11-28, M8 / A-03, A-04): Pfade, die bewusst
mandantenübergreifend arbeiten (Hintergrundjobs, Worker, Plattform-Admin, Anmeldung), erklären das
ausdrücklich mit `system_scope(db, reason)` bzw. `bind_system_scope(db, reason)`. Der Grund steht
transaktionslokal in `app.rls_system` (in der Datenbank sichtbar, z. B. für Diagnose) und in
`db.info`.

Fail-closed seit 1.14 (M15 Etappe c, Migration 0900_rls_fail_closed): **kein Kontext = keine
Zeilen.** `hocx_rls_tenant()` liefert ohne Mandant und ohne Systemkontext eine ID, die kein Mandant
hat - Lesen ergibt nichts, Schreiben scheitert an der Policy (42501). Der Systemkontext wirkt nur für
die angemeldeten Rollen `hocx_app` und `hocx_connector` (`session_user`); jede Rolle kann
`app.rls_system` selbst setzen, hocx_photo_worker, hocx_abgabebox und hocx_geo bekommen dadurch aber
nichts. Notfall-Rückfall auf das alte Verhalten (kein Kontext = alles): Schalter
`rls_enforcement.mode = 'open'`, nur die Eigentümerrolle (`python -m app.admin_cli rls-mode`,
RUNBOOK 37). Ein gebundener Mandant geht dem Systemkontext immer vor; `tenant_scope(db, tenant_id)`
innerhalb eines Systemkontexts arbeitet also wieder nur in diesem Mandanten.

Sitzungsauflösung (`bind_account_tenant`): bevor Konto, Sitzung, Rollen und Features gelesen
werden, bindet die Session den Mandanten des Kontos aus dem signierten Token - über die schmale
DEFINER-Funktion `hocx_auth_account_tenant(user_id)`, die nur diese eine Zahl liefert.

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
        scoped=db.info.get(TENANT_SCOPE_KEY) is not None or db.info.get(SYSTEM_SCOPE_KEY) is not None,
    )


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


_BIND_ACCOUNT = text(
    "SELECT set_config('app.tenant_id', COALESCE(CAST(public.hocx_auth_account_tenant(:user_id) AS text), ''), true)"
)


def bind_account_tenant(db: Session, user_id: int) -> int | None:
    """Sitzungsauflösung (security.validate_session_token): bindet die Session an den Mandanten des
    Kontos ``user_id`` aus dem signierten Sitzungs-Token, BEVOR Konto, Sitzung, Rollen und Features
    gelesen werden - alles Weitere läuft unter der RLS dieses Mandanten. Die DEFINER-Funktion
    ``hocx_auth_account_tenant`` (0900, nur hocx_app) gibt nur die Mandanten-ID eines aktiven Kontos
    mit Login zurück, nichts anderes. Eine Abfrage (sie ersetzt das set_config der späteren Bindung).
    Gibt die Mandanten-ID zurück; None (Konto unbekannt/gesperrt): die bisherige Bindung bleibt."""
    value = db.execute(_BIND_ACCOUNT, {"user_id": int(user_id)}).scalar()
    connection = db.connection()
    if not value:
        _apply(connection, db.info.get(TENANT_SCOPE_KEY))
        return None
    tenant_id = int(value)
    db.info[TENANT_SCOPE_KEY] = tenant_id
    _mark(db, connection)
    return tenant_id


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


def bind_connection_system_scope(connection: Connection, reason: str) -> None:
    """Systemkontext für die laufende Transaktion einer rohen Verbindung (``engine.connect()`` ohne
    Session, z. B. die REPEATABLE-READ-Snapshot-Transaktion des Backups). Setzt ``app.rls_system``
    transaktionslokal und markiert die Verbindung für die Messung M15 - ein nacktes
    ``set_config`` wirkt zwar in der Datenbank, die Messung zählte die Abfragen aber als «ohne
    Kontext» (Fehlerprotokoll ``RlsUnscopedQuery``, 1.17). Nur innerhalb einer begonnenen
    Transaktion aufrufen; eine Session auf derselben Verbindung bindet sich selbst
    (``bind_system_scope``), sonst setzt ihr ``after_begin`` die Markierung zurück."""
    check_reason(reason)
    if not connection.in_transaction():
        raise RuntimeError("bind_connection_system_scope braucht eine laufende Transaktion")
    _apply_system(connection, reason)
    from app.core import rls_unscoped_monitor

    rls_unscoped_monitor.mark_connection(connection, scoped=True)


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
    """Bewusst mandantenübergreifende Systemprüfung, z. B. die plattformweite Eindeutigkeit einer
    Login-E-Mail oder ob ein Logo öffentlich ist. Nur für Prüfungen, deren Ergebnis keine fremden
    Daten an den Aufrufer zurückgibt. Läuft im Systemkontext «tenant_scope_suspended» - auch ohne
    vorherige Bindung (anonyme Anfrage): seit 1.14 sähe eine Session ohne Kontext sonst nichts."""
    if bound_tenant_id(db) is None and system_scope_reason(db) is not None:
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
