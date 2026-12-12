"""Bestätigte Protokolländerungen mit Revision verteilen (Collaboration 1.7, Option B).

Ablauf in einer Schreibroute:

1. Vor dem Commit ``note_change(db, protocol_id, kind, ...)`` aufrufen.
2. Ein ``before_commit``-Hook erhöht ``protocol_revision`` einmal je Protokoll und Transaktion
   (``protocol_revision_bump``), schreibt die Einträge in ``protocol_change_log`` und merkt sich die
   neue Revision in ``db.info``.
3. Nach dem Commit ``publish(db, protocol_id, message)``: der Server - nicht mehr der Client -
   verteilt die Änderung an alle offenen Editoren, mit ``revision`` und der Verbindung, von der sie
   kam (``origin_connection_id``, Header ``X-Collab-Connection``).

Clients kennen die zuletzt gesehene Revision. Fehlt eine (Lücke), ist ein Ereignis verloren
gegangen (Redis kurz weg, Schreibweg ohne Ereignis): der Client lädt den Stand per REST nach.
Schreibwege ohne ``note_change`` erhöhen die Revision trotzdem (zurückgestellter Trigger, 0283);
Clients bemerken die Lücke dann spätestens mit der periodischen ``revision``-Meldung.

Mandantentrennung: Kanal je interner Protokoll-ID wie bisher; ``protocol_revision`` und
``protocol_change_log`` mit RLS. Im Log stehen keine Inhalte, nur wer/wann/welcher Block/Art.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.core import runtime_metrics
from app.core.audit_context import current_request_meta

logger = logging.getLogger(__name__)

CHANGE_KINDS = frozenset({
    "text", "config", "attendance", "matrix_cells", "todos", "images", "agenda_items",
    "element_added", "element_renamed", "element_visibility", "element_order", "element_deleted",
    "block_added", "block_deleted", "element_updated", "protocol_updated", "status", "notes", "track_changes", "template_sync", "list_snapshot",
})
# Keine inhaltliche Änderung: zählt nicht als «geschrieben» für das Vier-Augen-Prinzip (E2)
NON_CONTENT_KINDS = frozenset({"status", "track_changes"})
# Aufbewahrung des Änderungsverlaufs (Begründung: Migration 0284)
CHANGE_LOG_RETENTION_DAYS = 365

_PENDING_KEY = "collab_pending_changes"
_REVISIONS_KEY = "collab_revisions"
_CONNECTION_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class _Change:
    protocol_id: int
    kind: str
    actor_user_id: int | None
    element_id: int | None
    block_id: int | None
    # Zählt die Person als schreibend fürs Vier-Augen-Prinzip (E2)?
    writes_content: bool = True


def note_change(
    db: Session,
    protocol_id: int,
    kind: str,
    *,
    actor_user_id: int | None,
    element_id: int | None = None,
    block_id: int | None = None,
    writes_content: bool = True,
) -> None:
    """Änderung für den nächsten Commit dieser Session vormerken (Revision + Verlauf).
    ``writes_content=False``: die Änderung kommt nicht aus dem Protokoll selbst (z. B. vorab
    eingereichtes Anliegen) und macht die Person nicht zur Schreibenden (Vier-Augen, E2)."""
    if kind not in CHANGE_KINDS:
        raise ValueError(f"unbekannte Änderungsart {kind}")
    if _PENDING_KEY not in db.info:
        # Neue Änderung: die Revision eines früheren Commits gehört nicht mehr zu den Ereignissen
        db.info.pop(_REVISIONS_KEY, None)
    db.info.setdefault(_PENDING_KEY, []).append(_Change(protocol_id, kind, actor_user_id, element_id, block_id, writes_content))


@event.listens_for(Session, "before_commit")
def _write_pending_changes(session: Session) -> None:
    # Läuft auch beim Freigeben eines Savepoints (begin_nested): ohne vorgemerkte Änderung bleibt
    # die zuletzt vergebene Revision stehen (note_change setzt sie für die nächste zurück).
    pending: list[_Change] = session.info.pop(_PENDING_KEY, None) or []
    if not pending:
        return
    revisions: dict[int, int] = {}
    for change in pending:
        if change.protocol_id in revisions:
            continue
        revision = session.execute(text("SELECT public.protocol_revision_bump(:p)"), {"p": change.protocol_id}).scalar()
        if revision is not None:
            revisions[change.protocol_id] = int(revision)
    seen: set[tuple] = set()
    for change in pending:
        revision = revisions.get(change.protocol_id)
        key = (change.protocol_id, change.kind, change.element_id, change.block_id, change.actor_user_id)
        if revision is None or key in seen:
            continue
        seen.add(key)
        session.execute(
            text(
                """
                INSERT INTO protocol_change_log
                    (tenant_id, protocol_id, revision, protocol_element_id, protocol_element_block_id, kind, actor_user_id)
                SELECT p.tenant_id, p.id, :revision,
                       (SELECT e.id FROM protocol_element e WHERE e.id = :element_id AND e.protocol_id = p.id),
                       (SELECT b.id FROM protocol_element_block b JOIN protocol_element e ON e.id = b.protocol_element_id
                         WHERE b.id = :block_id AND e.protocol_id = p.id),
                       :kind,
                       (SELECT u.id FROM app_user u WHERE u.id = :actor)
                FROM protocol p WHERE p.id = :protocol_id
                """
            ),
            {
                "revision": revision,
                "element_id": change.element_id,
                "block_id": change.block_id,
                "kind": change.kind,
                "actor": change.actor_user_id,
                "protocol_id": change.protocol_id,
            },
        )
    writers = {
        (change.protocol_id, change.actor_user_id)
        for change in pending
        if change.actor_user_id is not None and change.writes_content and change.kind not in NON_CONTENT_KINDS
    }
    for protocol_id, user_id in sorted(writers):
        _insert_writer(session, protocol_id, user_id)
    session.info[_REVISIONS_KEY] = revisions


_INSERT_WRITER = text(
    """
    INSERT INTO protocol_writer (protocol_id, user_id, tenant_id)
    SELECT p.id, u.id, p.tenant_id FROM protocol p JOIN app_user u ON u.id = :user_id
    WHERE p.id = :protocol_id
    ON CONFLICT DO NOTHING
    """
)


def _insert_writer(session: Session, protocol_id: int, user_id: int) -> None:
    session.execute(_INSERT_WRITER, {"protocol_id": protocol_id, "user_id": user_id})


def record_writer(db: Session, protocol_id: int, user_id: int | None) -> None:
    """Person als Schreibende des Protokolls festhalten (Vier-Augen-Prinzip, Entscheid E2), ohne
    Commit. Für Wege ohne ``note_change`` (Anlegen aus Vorlage, Word-Import); inhaltliche
    Änderungen mit ``note_change`` landen automatisch beim Commit hier."""
    if user_id is not None:
        _insert_writer(db, protocol_id, user_id)


def is_writer(db: Session, protocol_id: int, user_id: int) -> bool:
    """Hat die Person das Protokoll angelegt oder Inhalt geschrieben (E2)?"""
    return (
        db.execute(
            text("SELECT 1 FROM protocol_writer WHERE protocol_id = :p AND user_id = :u"), {"p": protocol_id, "u": user_id}
        ).first()
        is not None
    )


@event.listens_for(Session, "after_soft_rollback")
def _forget_on_rollback(session: Session, previous_transaction) -> None:
    # Ein zurückgerollter Savepoint (begin_nested) verwirft nicht die ganze Transaktion
    if previous_transaction.nested:
        return
    session.info.pop(_PENDING_KEY, None)
    session.info.pop(_REVISIONS_KEY, None)


def committed_revision(db: Session, protocol_id: int) -> int | None:
    """Revision, die der letzte Commit dieser Session für das Protokoll vergeben hat."""
    return (db.info.get(_REVISIONS_KEY) or {}).get(protocol_id)


def current_revision(db: Session, protocol_id: int) -> int:
    value = db.execute(text("SELECT revision FROM protocol_revision WHERE protocol_id = :p"), {"p": protocol_id}).scalar()
    return int(value or 0)


def origin_connection_id() -> str | None:
    """WS-Verbindung des aufrufenden Editors (Header X-Collab-Connection), nur wohlgeformt."""
    value = current_request_meta().get("collab_connection")
    return value if isinstance(value, str) and _CONNECTION_ID.match(value) else None


# ── Verteilen ──────────────────────────────────────────────────────────────────────────────

_error_lock = threading.Lock()
_last_error_report = 0.0
_ERROR_REPORT_INTERVAL_SECONDS = 60.0


def _report_publish_error(exc: Exception) -> None:
    """Ein verlorenes Ereignis heilt sich über die Revision selbst (Clients laden nach); bei einem
    Redis-Ausfall träfen aber hunderte gleiche Fehler ein - höchstens einer je Minute und Prozess."""
    global _last_error_report
    runtime_metrics.count("collab_publish_failed")
    with _error_lock:
        now = time.monotonic()
        if now - _last_error_report < _ERROR_REPORT_INTERVAL_SECONDS:
            return
        _last_error_report = now
    from app.core.db import SessionLocal
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import bind_system_scope

    db = SessionLocal()
    bind_system_scope(db, "collab:error_log")
    try:
        record_system_error(db, exc=exc)
    finally:
        db.close()


def _connection_owner_key(connection_id: str) -> str:
    # wie collaboration_ws.connection_owner_key (dort gesetzt, hier nur gelesen)
    return f"hocx:collab:conn:{connection_id}"


def publish(db: Session, protocol_id: int, message: dict[str, Any]) -> None:
    """Nach dem Commit an alle offenen Editoren des Protokolls senden (best effort)."""
    import redis as redis_sync

    from app.core.redis_client import get_redis_sync
    from app.services.collaboration_service import protocol_channel

    payload = dict(message)
    revision = committed_revision(db, protocol_id)
    if revision is not None:
        payload["revision"] = revision
    try:
        redis = get_redis_sync()
        origin = origin_connection_id()
        # Nur eine eigene Verbindung als Absender übernehmen: sonst könnte jemand mit der ID einer
        # fremden Verbindung deren Editor dazu bringen, das Ereignis als eigenes zu überspringen.
        if origin is not None and payload.get("user_id") and redis.get(_connection_owner_key(origin)) == payload["user_id"]:
            payload["origin_connection_id"] = origin
        redis.publish(protocol_channel(protocol_id), json.dumps(payload, default=str))
        runtime_metrics.count("collab_published")
    except redis_sync.RedisError as exc:
        logger.warning("Live-Ereignis für Protokoll %s nicht gesendet (Redis)", protocol_id, exc_info=True)
        _report_publish_error(exc)


def last_actor_name(
    db: Session,
    protocol_id: int | None,
    *,
    block_id: int | None = None,
    element_id: int | None = None,
    kinds: tuple[str, ...] = (),
) -> str | None:
    """Anzeigename der Person, die den Block/das Traktandum zuletzt geändert hat (für den
    Konflikthinweis «Inzwischen von X geändert»). None, wenn unbekannt oder Konto gelöscht."""
    if protocol_id is None or (block_id is None and element_id is None):
        return None
    return db.execute(
        text(
            """
            SELECT u.display_name
            FROM protocol_change_log l JOIN app_user u ON u.id = l.actor_user_id
            WHERE l.protocol_id = :protocol_id
              AND (CAST(:block_id AS bigint) IS NULL OR l.protocol_element_block_id = :block_id)
              AND (CAST(:element_id AS bigint) IS NULL OR l.protocol_element_id = :element_id)
              AND (cardinality(CAST(:kinds AS text[])) = 0 OR l.kind = ANY(CAST(:kinds AS text[])))
            ORDER BY l.revision DESC, l.id DESC
            LIMIT 1
            """
        ),
        {"protocol_id": protocol_id, "block_id": block_id, "element_id": element_id, "kinds": list(kinds)},
    ).scalar()


def purge_change_log(db: Session, *, retention_days: int = CHANGE_LOG_RETENTION_DAYS, batch_size: int = 5000) -> int:
    """Einträge des Änderungsverlaufs nach ``retention_days`` löschen (Lösch-Job
    protocol_change_log_cleanup, täglich). In Stapeln, damit keine lange Sperre entsteht."""
    deleted = 0
    while True:
        count = db.execute(
            text(
                """
                DELETE FROM protocol_change_log WHERE id IN (
                    SELECT id FROM protocol_change_log
                    WHERE created_at < now() - make_interval(days => :days)
                    ORDER BY id LIMIT :batch
                )
                """
            ),
            {"days": int(retention_days), "batch": int(batch_size)},
        ).rowcount
        db.commit()
        deleted += count or 0
        if not count or count < batch_size:
            return deleted
