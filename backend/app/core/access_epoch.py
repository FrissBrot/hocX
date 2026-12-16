"""Zugriffsstand je Organisation für offene Live-Verbindungen (K3-O1, 1.17).

Ein offener Protokoll-Socket (``api/routes/collaboration_ws.py``) prüft Sitzung und Leserecht beim
Aufbau, periodisch und nach einem Statuswechsel. Wird einer Person das Leserecht anders entzogen
(Rolle, Rechte einer Rolle, Lesekreis, Zuordnung, Lesekreis oder Stufe des Protokolls, Konto
gesperrt bzw. Sitzungen beendet), muss das sofort wirken - nicht erst nach der nächsten
periodischen Prüfung.

Ablauf: Jede bestätigte Änderung an einer der Tabellen bzw. Spalten in ``WATCHED`` erhöht nach dem
Commit einen Zähler je Organisation in Redis (``bump``). Der Socket merkt sich den Stand beim
Aufbau und vergleicht ihn vor JEDEM Frame (Server -> Client und Client -> Server) mit dem aktuellen;
weicht er ab, prüft er sofort und ohne Cache neu und schliesst die Verbindung, bevor etwas
weitergeht. Änderungen ohne bekannte Organisation (Massen-Update über die ORM, Faktoren) erhöhen
den gemeinsamen Zähler ``all``.

Erfasst werden ORM-Objekte (``after_flush``) und ORM-Massenanweisungen (``do_orm_execute``,
z. B. ``delete(UserRole)``; bei Updates nur, wenn eine beobachtete Spalte gesetzt wird). Reines
Text-SQL nicht - dafür bleibt die periodische Prüfung.

Nur der Commit der äusseren Transaktion zählt: ``after_commit``/``after_rollback`` feuern in
SQLAlchemy auch beim Freigeben bzw. Zurückrollen eines Savepoints (``role_service.admin_guard``).
Erhöht würde sonst VOR dem eigentlichen Commit (der Socket prüfte gegen den alten Stand und merkte
sich den neuen Zähler). Ein zurückgerollter Savepoint behält die Sammlung (ein Zähler zu viel
schadet nicht). Redis weg: kein Fehler für die Änderung selbst; der Socket prüft dann bei jedem
Frame neu, höchstens einmal je Sekunde (``collaboration_ws.AccessGuard``).
"""
from __future__ import annotations

import logging

from sqlalchemy import event, inspect
from sqlalchemy.orm import ORMExecuteState, Session

_logger = logging.getLogger(__name__)

KEY_PREFIX = "hocx:collab:access-epoch:"
ALL = "all"
_INFO_KEY = "access_epoch_tenants"

# Tabelle -> beobachtete Spalten (None = jede Änderung, auch Anlegen und Löschen). Bei Tabellen mit
# Spaltenliste zählen nur Änderungen dieser Spalten und Löschungen: eine neue Zeile (Anmeldung,
# Protokoll, Konto, Faktor) entzieht niemandem ein Recht und soll offene Sockets nicht neu prüfen lassen.
WATCHED: dict[str, frozenset[str] | None] = {
    "user_role": None,
    "tenant_role": frozenset({"max_classification"}),
    "tenant_role_permission": None,
    "circle_member": None,
    "user_protocol_access": None,
    "user_template_access": None,
    "tenant_feature": None,
    "protocol": frozenset({"status", "reading_circle_id", "classification", "classification_min"}),
    "app_user": frozenset({"is_active", "login_enabled", "has_left", "session_revoke_at"}),
    # Einzelne Sitzung beendet (Abmelden anderswo, Vorfall) bzw. Faktor hinzu/weg/gesperrt
    "auth_session": frozenset({"revoked_at"}),
    "user_mfa_factor": frozenset({"locked_at"}),
}


def key(tenant: int | str | None) -> str:
    return f"{KEY_PREFIX}{tenant if tenant is not None else ALL}"


def _table(obj) -> str | None:
    return getattr(type(obj), "__tablename__", None)


def _relevant(obj, *, changed_only: bool, created: bool = False) -> bool:
    table = _table(obj)
    if table not in WATCHED:
        return False
    columns = WATCHED[table]
    if columns is None:
        return True
    if created:
        return False
    if not changed_only:
        return True
    state = inspect(obj)
    return any(state.attrs[name].history.has_changes() for name in columns if name in state.attrs)


def _tenants(session: Session) -> set:
    return session.info.setdefault(_INFO_KEY, set())


@event.listens_for(Session, "after_flush")
def _collect_flush(session: Session, _flush_context) -> None:
    changed = [obj for obj in session.new if _relevant(obj, changed_only=False, created=True)]
    changed += [obj for obj in session.deleted if _relevant(obj, changed_only=False)]
    changed += [obj for obj in session.dirty if _relevant(obj, changed_only=True)]
    if not changed:
        return
    _tenants(session).update(getattr(obj, "tenant_id", None) for obj in changed)


@event.listens_for(Session, "do_orm_execute")
def _collect_bulk(state: ORMExecuteState) -> None:
    if not (state.is_update or state.is_delete or state.is_insert):
        return
    mapper = state.bind_mapper
    table = getattr(getattr(mapper, "local_table", None), "name", None)
    if table not in WATCHED:
        return
    columns = WATCHED[table]
    if state.is_insert and columns is not None:
        return  # neue Zeilen entziehen nichts (siehe WATCHED)
    if state.is_update and columns is not None:
        written = _set_columns(state.statement)
        if written is not None and not (written & columns):
            return  # z. B. Fristen oder Vorlagenstand: kein Einfluss auf das Leserecht
    # Welche Organisation betroffen ist, sagt die Anweisung nicht verlässlich: alle prüfen neu
    _tenants(state.session).add(None)


def _set_columns(statement) -> set[str] | None:
    """Namen der Spalten, die ein UPDATE setzt; None, wenn nicht bestimmbar (dann zählt es)."""
    values = getattr(statement, "_values", None) or getattr(statement, "_ordered_values", None)
    if not values:
        return None
    items = values.keys() if hasattr(values, "keys") else [pair[0] for pair in values]
    return {str(getattr(item, "key", None) or getattr(item, "name", None) or item) for item in items}


@event.listens_for(Session, "after_commit")
def _publish(session: Session) -> None:
    if session.in_nested_transaction():
        return  # Savepoint freigegeben: erst der äussere Commit macht die Änderung sichtbar
    tenants = session.info.pop(_INFO_KEY, None)
    if tenants:
        bump(tenants)


@event.listens_for(Session, "after_rollback")
def _forget(session: Session) -> None:
    if session.in_nested_transaction():
        return  # Savepoint zurückgerollt: Gesammeltes behalten (ein Zähler zu viel schadet nicht)
    session.info.pop(_INFO_KEY, None)


def bump(tenants) -> None:
    """Zähler der betroffenen Organisationen erhöhen (``None`` = alle). Wirft nie."""
    try:
        from app.core.redis_client import get_redis_sync

        pipe = get_redis_sync().pipeline(transaction=False)
        for tenant in {key(t) for t in tenants}:
            pipe.incr(tenant)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001 - die Änderung ist gespeichert; Sockets prüfen periodisch weiter
        _logger.warning("Zugriffsstand für Live-Verbindungen nicht erhöht: %s", type(exc).__name__)


async def current(redis, tenant_id: int | None) -> tuple:
    """Aktueller Stand (Organisation, alle) - für den Vergleich im Socket."""
    values = await redis.mget(key(tenant_id), key(None))
    return tuple(values)
