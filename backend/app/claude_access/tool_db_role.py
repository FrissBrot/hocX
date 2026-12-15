"""Zweite Linie in der Datenbank für Werkzeuge im Backend (hocX 1.17, Paket T0).

Der Claude-Connector läuft als eigener Prozess mit der nur lesenden Rolle ``hocx_connector`` (0371);
dazu halten RESTRICTIVE-Policies die Grenze «höchstens intern» auch bei einem vergessenen Filter
(``event`` 1220, ``stored_file`` 1240). Der KI-Assistent ruft dieselben Werkzeuge im Backend auf, das
als ``hocx_app`` verbunden ist - ohne diese Linie hinge die Obergrenze allein an Quellen und ``emit``.

Lösung ohne zweiten Pool und ohne neues Secret: eine Werkzeug-Session wechselt in jeder Transaktion
per ``SET LOCAL ROLE hocx_connector`` die Rolle (``after_begin``-Hook wie die Mandantenbindung). Damit
gelten für die Werkzeug-Phase genau die Tabellenrechte und die RESTRICTIVE-Policies des Connectors;
``session_user`` bleibt ``hocx_app`` (Systemkontext unverändert), ``SET LOCAL`` endet mit jeder
Transaktion - eine Verbindung kommt nie mit der Connector-Rolle in den Pool zurück.

``hocx_app`` ist dafür Mitglied von ``hocx_connector`` mit ``INHERIT FALSE, SET TRUE`` (Migration
1590): ``hocx_app`` erbt weder Rechte noch Policies der Rolle (sonst gälten die RESTRICTIVE-Policies
für die ganze App), darf aber ausdrücklich hineinwechseln. Fehlt die Mitgliedschaft oder die Rolle,
schlägt der Wechsel fehl und die Werkzeug-Phase liefert nichts (fail closed, ``tool_session``
prüft ``current_user``).

Kopplung: Assistent und Connector teilen damit die Policies der Rolle. Wer für ein Opt-in
«vertraulich» des Connectors (K8) die RESTRICTIVE-Policies von ``hocx_connector`` lockert, nimmt dem
Assistenten die zweite Linie - dann vorher eine eigene Rolle für den Assistenten anlegen
(``tests/test_migration_1590_assistant_tool_role.py`` prüft die Policies für diesen Weg).
Rolleneinstellungen aus 0371 (``statement_timeout``) gelten nach ``SET ROLE`` nicht; die Werkzeuge
laufen mit den Zeitgrenzen der App.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant_scope

TOOL_ROLE = "hocx_connector"
TOOL_ROLE_KEY = "tool_db_role"
# Fester Rollenname aus dem Code (kein Wert aus Eingaben)
_SET_ROLE = f"SET LOCAL ROLE {TOOL_ROLE}"  # sql-ok: fester Rollenname


class ToolRoleUnavailable(RuntimeError):
    """Die Werkzeug-Session läuft nicht unter der Connector-Rolle (Migration 1590 fehlt)."""


def _apply(connection: Connection) -> None:
    connection.exec_driver_sql(_SET_ROLE)


def bind_tool_role(db: Session) -> None:
    """Bindet die Session an die Rolle ``hocx_connector`` - sofort für eine laufende Transaktion und
    über den ``after_begin``-Hook für jede folgende (auch nach einem Commit im Werkzeug)."""
    db.info[TOOL_ROLE_KEY] = TOOL_ROLE
    if db.in_transaction():
        _apply(db.connection())


def tool_role_active(db: Session) -> bool:
    return db.scalar(text("SELECT current_user")) == TOOL_ROLE


@event.listens_for(Session, "after_begin")
def _role_for_new_transaction(session: Session, transaction, connection: Connection) -> None:
    if session.info.get(TOOL_ROLE_KEY) == TOOL_ROLE:
        _apply(connection)


@contextmanager
def tool_session(tenant_id: int) -> Iterator[Session]:
    """Eigene Session für die Werkzeug-Phase einer Assistenten-Frage: Mandant gebunden, Rolle
    ``hocx_connector``. Lässt sich die Rolle nicht setzen, wirft sie ``ToolRoleUnavailable``
    (lieber keine Antwort als eine ohne zweite Linie). Schreibt nichts: am Ende Rollback."""
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        bind_tenant_scope(db, tenant_id)
        bind_tool_role(db)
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
