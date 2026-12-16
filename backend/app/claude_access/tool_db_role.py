"""Zweite Linie in der Datenbank für die Werkzeuge des KI-Assistenten (hocX 1.17, Pakete T0/A2).

Der Claude-Connector läuft als eigener Prozess mit der nur lesenden Rolle ``hocx_connector`` (0371).
Der KI-Assistent ruft dieselben Werkzeuge im Backend auf (``hocx_app``); ohne eigene Linie hinge die
Obergrenze allein an Quellen und ``emit``.

Lösung ohne zweiten Pool und ohne neues Secret: eine Werkzeug-Session wechselt in jeder Transaktion
per ``SET LOCAL ROLE hocx_assistant`` die Rolle (``after_begin``-Hook wie die Mandantenbindung).
``hocx_assistant`` (Migration 1620, vorher 1590 mit ``hocx_connector``) hat dieselben Leserechte wie
der Connector, aber **eigene** RESTRICTIVE-Policies: höchstens «intern», «vertraulich» nur, wenn die
Werkzeug-Session ``hocx.assistant_level = 2`` setzt (bestätigte Frage, ``level=2``); nie darüber. Ein
Opt-in «vertraulich» des Connectors öffnet den Assistenten damit nie mit und umgekehrt.

``session_user`` bleibt ``hocx_app`` (Mandantenbindung unverändert), ``SET LOCAL`` endet mit jeder
Transaktion - eine Verbindung kommt nie mit der Werkzeug-Rolle in den Pool zurück. ``hocx_app`` ist
Mitglied mit ``INHERIT FALSE, SET TRUE``: erbt weder Rechte noch Policies, darf aber hineinwechseln.
Fehlt Mitgliedschaft oder Rolle, schlägt der Wechsel fehl und die Werkzeug-Phase liefert nichts (fail
closed, ``tool_session`` prüft ``current_user``).

Zeitgrenze: Rolleneinstellungen gelten nach ``SET ROLE`` nicht; darum setzt jede Transaktion der
Werkzeug-Session ``statement_timeout`` selbst (Offen aus T0).
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant_scope

TOOL_ROLE = "hocx_assistant"
TOOL_ROLE_KEY = "tool_db_role"
TOOL_LEVEL_KEY = "tool_db_level"
# Stufen der Werkzeug-Session: 1 = «intern» (Standard), 2 = «vertraulich» (nur bestätigte Frage)
LEVELS = (1, 2)
STATEMENT_TIMEOUT = "15s"
# Feste Werte aus dem Code (kein Wert aus Eingaben)
_SET_ROLE = f"SET LOCAL ROLE {TOOL_ROLE}"  # sql-ok: fester Rollenname
_SET_TIMEOUT = f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"  # sql-ok: feste Konstante
_SET_LEVEL = {level: f"SET LOCAL hocx.assistant_level = '{level}'" for level in LEVELS}  # sql-ok: feste Stufen


class ToolRoleUnavailable(RuntimeError):
    """Die Werkzeug-Session läuft nicht unter der Werkzeug-Rolle (Migration 1620 fehlt)."""


def _apply(connection: Connection, level: int) -> None:
    connection.exec_driver_sql(_SET_TIMEOUT)
    connection.exec_driver_sql(_SET_LEVEL[level if level in LEVELS else 1])
    connection.exec_driver_sql(_SET_ROLE)


def bind_tool_role(db: Session, *, level: int = 1) -> None:
    """Bindet die Session an die Rolle ``hocx_assistant`` - sofort für eine laufende Transaktion und
    über den ``after_begin``-Hook für jede folgende (auch nach einem Commit im Werkzeug). ``level`` 2
    nur für eine bestätigte Frage mit vertraulichen Inhalten."""
    if level not in LEVELS:
        raise ValueError("level")
    db.info[TOOL_ROLE_KEY] = TOOL_ROLE
    db.info[TOOL_LEVEL_KEY] = level
    if db.in_transaction():
        _apply(db.connection(), level)


def tool_role_active(db: Session) -> bool:
    return db.scalar(text("SELECT current_user")) == TOOL_ROLE


@event.listens_for(Session, "after_begin")
def _role_for_new_transaction(session: Session, transaction, connection: Connection) -> None:
    if session.info.get(TOOL_ROLE_KEY) == TOOL_ROLE:
        _apply(connection, int(session.info.get(TOOL_LEVEL_KEY, 1)))


@contextmanager
def tool_session(tenant_id: int, *, level: int = 1) -> Iterator[Session]:
    """Eigene Session für die Werkzeug-Phase einer Assistenten-Frage: Mandant gebunden, Rolle
    ``hocx_assistant``, Stufe ``level`` (2 nur nach Bestätigung je Frage). Lässt sich die Rolle nicht setzen, wirft sie ``ToolRoleUnavailable``
    (lieber keine Antwort als eine ohne zweite Linie). Schreibt nichts: am Ende Rollback."""
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        bind_tenant_scope(db, tenant_id)
        bind_tool_role(db, level=level)
        try:
            active = tool_role_active(db)
        except Exception as exc:  # noqa: BLE001 - fehlende Mitgliedschaft/Rolle: fail closed
            db.rollback()
            raise ToolRoleUnavailable(TOOL_ROLE) from exc
        if not active:
            raise ToolRoleUnavailable(TOOL_ROLE)
        yield db
    finally:
        db.rollback()
        db.close()
