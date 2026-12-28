"""Abgleich Feiertage/Schulferien → Termine (Plan 2026-11-29, Entscheid 3).

- Zeitraum: Standard (ohne ``months_ahead``) 1.1. des laufenden bis 31.12. des übernächsten Jahres;
  wählbar rollierend heute bis heute + ``months_ahead`` Monate (je Kalenderjahr des Fensters eine
  Anfrage je Art, siehe ``api``). Vergangenes bleibt, wie es ist (fällt aus dem Fenster, wird aber
  nie gelöscht).
- Upsert über ``integration_event_link`` (Quelle + externe ID). ``content_hash`` ist der Stand, den
  der Abgleich zuletzt geschrieben hat. Weicht der Termin davon ab, hat ihn jemand geändert: er
  wird **nie** überschrieben oder gelöscht (``modified_at``). Ein von Hand gelöschter Termin
  (``event_id`` NULL) wird nicht neu angelegt.
- Tombstone wie eCamp: fehlt ein Eintrag im Fenster in einem **vollständigen** Lauf, zählt
  ``missing_runs`` hoch; erst beim zweiten Lauf ohne ihn verschwindet der Termin. Nach einer
  Änderung der Einstellung (Region/Art entfernt) sofort (``missing_threshold=1``). Hängt am
  Termin etwas (Protokoll, Abgaben, von Hand zugeordnete Fotos), bleibt er als eigener Termin.
- Fehler (Netz, Drosselung, Serverfehler, ungültige Antwort): Backoff 5, 15, 60, 180 min, nach
  ``MAX_FAILURES`` Fehlschlägen in Folge «Pausiert» (Status ``error``) mit Mail an die
  einrichtende Person - wie eCamp (``connections.sync``). Ein unvollständiger Abruf ändert nichts.
- Ein Lauf je Verbindung gleichzeitig (``FOR UPDATE SKIP LOCKED``), Job ``holiday_sync``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today

from app.models.connection_entities import IntegrationConnection, IntegrationEventLink, IntegrationSource
from app.models.entities import Event, EventCategory, EventCycle, GalleryImage, Protocol, ProtocolTodo, SubmissionUpload, Template
from app.services.audit_service import AuditService
from app.services.cloud_import.http import UPSTREAM_FAILED_STATUS, ProviderError
from app.services.connections import history, providers
from app.services.connections import sync as base_sync
from app.services.connections.holidays.api import OpenHolidaysProvider
from app.services.connections.holidays.hashing import event_hash, values_hash
from app.services.connections.holidays.normalize import HolidayConfig, HolidayRecord, normalize
from app.services.connections.providers.base import InvalidSourceData
from app.services.event_categories import DEFAULT_CATEGORY_CODE, HOLIDAY_CATEGORY_ID

_logger = logging.getLogger(__name__)

PROVIDER_KEY = "openholidays"
SYNC_INTERVAL_MINUTES = 7 * 24 * 60
YEARS_AHEAD = 2
MISSING_RUNS_BEFORE_DELETE = 2
MAX_RECORDS = 3000
MAX_CONNECTIONS_PER_TENANT = 5
DUE_BATCH = 20
PREVIEW_ITEMS = 8
SOURCE_EXTERNAL_ID = "holidays"


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return swiss_today()


def add_months(day: date, months: int) -> date:
    """``day`` plus ganze Monate; der Tag wird auf das Monatsende begrenzt (31.8. + 6 → 28.2.)."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    next_first = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, min(day.day, (next_first - timedelta(days=1)).day))


def window(today: date | None = None, months_ahead: int | None = None) -> tuple[date, date]:
    """Standard (``None``): 1.1. des laufenden bis 31.12. des übernächsten Jahres. Sonst rollierend
    heute bis heute + ``months_ahead`` Monate (über Jahresgrenzen hinweg)."""
    day = today or _today()
    if months_ahead is None:
        return date(day.year, 1, 1), date(day.year + YEARS_AHEAD, 12, 31)
    return day, add_months(day, months_ahead)


def provider() -> OpenHolidaysProvider:
    found = providers.get(PROVIDER_KEY)
    if not isinstance(found, OpenHolidaysProvider) or not providers.is_enabled(PROVIDER_KEY):
        raise base_sync.SyncFailure("provider_disabled", 409)
    return found


def _provider_for(connection: IntegrationConnection) -> OpenHolidaysProvider:
    found = provider()
    if connection.instance_host != found.host():
        # Host umkonfiguriert: alte Verbindung bewusst nicht still auf einen anderen Host lenken
        raise base_sync.SyncFailure("instance_changed", 409)
    return found


def language_for(db: Session, tenant_id: int, config: HolidayConfig) -> str:
    """Namen in der Vereinssprache: Einstellung der Verbindung, sonst Dokumentsprache des Vereins,
    sonst Vereinssprache (services/tenant_locale.py)."""
    if config.language:
        return config.language
    from app.services.tenant_locale import document_language_for

    return document_language_for(db, tenant_id)


# --- Abrufen ------------------------------------------------------------------------------------


def fetch(found: OpenHolidaysProvider, config: HolidayConfig, *, today: date | None = None) -> tuple[list[dict], list[dict]]:
    """Alle Jahre des Fensters; eine fehlgeschlagene Anfrage bricht den ganzen Abruf ab (dann
    wird nichts geändert und nichts als gelöscht gezählt)."""
    client = providers.client_for(found)
    start, end = window(today, config.months_ahead)
    public: dict[str, dict] = {}
    school: dict[str, dict] = {}
    for year in range(start.year, end.year + 1):
        if config.public_types():
            for item in found.holidays(client, "public", config.country, year):
                public.setdefault(str(item.get("id") or len(public)), item)
        if config.school:
            for item in found.holidays(client, "school", config.country, year):
                school.setdefault(str(item.get("id") or len(school)), item)
    return list(public.values()), list(school.values())


def records_for(db: Session, tenant_id: int, config: HolidayConfig, *, today: date | None = None) -> list[HolidayRecord]:
    found = provider()
    public, school = fetch(found, config, today=today)
    records = normalize(public, school, config, language=language_for(db, tenant_id, config), window=window(today, config.months_ahead))
    if len(records) > MAX_RECORDS:
        raise InvalidSourceData("too_many_records")
    return records


def preview(db: Session, tenant_id: int, config: HolidayConfig, *, today: date | None = None) -> dict:
    """Vorschau beim Einrichten: Anzahl Termine und Tage je Jahr, erste Einträge."""
    records = records_for(db, tenant_id, config, today=today)
    start, end = window(today, config.months_ahead)
    years: dict[int, dict[str, int]] = {year: {"events": 0, "days": 0} for year in range(start.year, end.year + 1)}
    for record in records:
        bucket = years.get(record.starts_on.year)
        if bucket is None:
            continue
        bucket["events"] += 1
        bucket["days"] += (record.ends_on - record.starts_on).days + 1
    upcoming = [record for record in records if record.ends_on >= (today or _today())][:PREVIEW_ITEMS]
    return {
        "total": len(records),
        "years": [{"year": year, **values} for year, values in years.items()],
        "items": [
            {"title": record.title, "kind": record.kind, "starts_on": record.starts_on, "ends_on": record.ends_on, "half_day": record.half_day}
            for record in upcoming
        ],
    }


# --- Termine schreiben ---------------------------------------------------------------------------

# Felder, die der Abgleich besitzt, und ihr Inhalts-Hash: holidays/hashing.py (auch für
# services/event_sources.py, ohne den Connector-Stapel zu laden)


def _category_id(db: Session, config: HolidayConfig) -> int:
    if config.mode == "info":
        return HOLIDAY_CATEGORY_ID
    category = db.scalar(select(EventCategory.id).where(EventCategory.code == DEFAULT_CATEGORY_CODE))
    if category is None:
        raise RuntimeError("Termin-Kategorie «other» fehlt")
    return int(category)


def event_values(record: HolidayRecord, category_id: int) -> dict:
    return {
        "title": record.title, "description": record.description, "event_date": record.starts_on,
        "event_end_date": record.ends_on if record.ends_on > record.starts_on else None, "start_time": None, "end_time": None,
        "event_category_id": category_id, "location": None, "tag": None, "is_cancelled": False,
    }


@dataclass
class ApplyResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    # von Hand geändert bzw. gelöscht: bleibt unberührt
    kept: int = 0
    # Termine, deren Foto-Zuordnung nach dem Commit neu bewertet wird
    touched_event_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {"created": self.created, "updated": self.updated, "deleted": self.deleted, "unchanged": self.unchanged, "kept": self.kept}


def _source(db: Session, connection: IntegrationConnection) -> IntegrationSource:
    source = db.scalar(
        select(IntegrationSource).where(
            IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id,
            IntegrationSource.external_id == SOURCE_EXTERNAL_ID,
        )
    )
    if source is None:
        source = IntegrationSource(
            tenant_id=connection.tenant_id, connection_id=connection.id, external_id=SOURCE_EXTERNAL_ID,
            title=connection.display_name, mode="events", missing_counts={},
        )
        db.add(source)
        db.flush()
    return source


def _has_attachments(db: Session, event_id: int) -> bool:
    """Hängt am Termin etwas, das ein Tombstone nicht mitlöschen bzw. ein Moduswechsel nicht
    umdeuten darf (Protokoll, Abgaben, von Hand zugeordnete Fotos, Fälligkeit einer Pendenz,
    «nächste/letzte Sitzung» einer Vorlage)?"""
    return bool(db.scalar(select(
        exists().where(Protocol.event_id == event_id)
        | exists().where(SubmissionUpload.event_id == event_id)
        | exists().where(GalleryImage.event_id == event_id, GalleryImage.event_auto_linked.is_(False))
        | exists().where(ProtocolTodo.due_event_id == event_id)
        | exists().where((Template.next_event_id == event_id) | (Template.last_event_id == event_id))
    )))


def _delete_event(db: Session, event_id: int) -> bool:
    """Löscht einen unveränderten Termin des Abgleichs, wenn nichts an ihm hängt. Termin vorher
    sperren (eine neue Abgabe braucht per FK eine Sperre auf ihn und wartet), danach prüfen, wie
    EventService.delete_event; Löschung im Löschjournal (Backup-Wiederherstellung)."""
    from app.services import erasure_journal

    event = db.scalar(select(Event).where(Event.id == event_id).with_for_update().execution_options(populate_existing=True))
    if event is None or _has_attachments(db, event.id):
        return False
    erasure_journal.record(db, "event", event.public_id, tenant_id=event.tenant_id)
    db.delete(event)
    return True


def _set_cycles(db: Session, event: Event, *, holiday: bool) -> None:
    from app.services.event_service import EventService

    db.query(EventCycle).filter(EventCycle.event_id == event.id).delete(synchronize_session=False)
    if not holiday:
        EventService()._apply_default_cycle_assignments(db, event.id, event.event_date, tenant_id=event.tenant_id)


def apply(
    db: Session, connection: IntegrationConnection, records: list[HolidayRecord], *, config: HolidayConfig,
    today: date | None = None, missing_threshold: int = MISSING_RUNS_BEFORE_DELETE,
) -> ApplyResult:
    """Schreibt einen vollständigen Abruf (ohne Commit)."""
    now = _now()
    start, _end = window(today, config.months_ahead)
    source = _source(db, connection)
    category_id = _category_id(db, config)
    holiday = category_id == HOLIDAY_CATEGORY_ID
    result = ApplyResult()
    links = {
        link.external_id: link
        for link in db.scalars(
            select(IntegrationEventLink)
            .where(IntegrationEventLink.tenant_id == connection.tenant_id, IntegrationEventLink.source_id == source.id)
            .with_for_update()
        )
    }
    seen: set[str] = set()
    for record in records:
        if record.external_id in seen:
            continue
        seen.add(record.external_id)
        values = event_values(record, category_id)
        digest = values_hash(values)
        link = links.get(record.external_id)
        if link is not None:
            link.missing_runs = 0
            link.last_synced_at = now
            event = db.get(Event, link.event_id) if link.event_id is not None else None
            if event is None or event.tenant_id != connection.tenant_id:
                result.kept += 1  # von Hand gelöscht: nicht neu anlegen
                continue
            if link.modified_at is not None or event_hash(event) != link.content_hash:
                link.modified_at = link.modified_at or now
                result.kept += 1
                continue
            if digest == link.content_hash:
                result.unchanged += 1
                continue
            category_changed = event.event_category_id != category_id
            if category_changed and _has_attachments(db, event.id):
                # Moduswechsel deutet keinen Termin mit Protokoll, Abgaben … um: bleibt als eigener
                link.modified_at = now
                result.kept += 1
                continue
            for key, value in values.items():
                setattr(event, key, value)
            event.updated_at = now
            link.content_hash, link.starts_on, link.ends_on, link.updated_at = digest, record.starts_on, record.ends_on, now
            db.flush()
            if category_changed:
                _set_cycles(db, event, holiday=holiday)
            result.updated += 1
            result.touched_event_ids.append(event.id)
            continue
        event = Event(tenant_id=connection.tenant_id, participant_count=0, is_session_marker=False, **values)
        db.add(event)
        db.flush()
        if not holiday:
            _set_cycles(db, event, holiday=False)
        db.add(IntegrationEventLink(
            tenant_id=connection.tenant_id, source_id=source.id, external_id=record.external_id, event_id=event.id,
            starts_on=record.starts_on, ends_on=record.ends_on, content_hash=digest, missing_runs=0, last_synced_at=now,
        ))
        result.created += 1
        if not holiday:
            result.touched_event_ids.append(event.id)

    # Tombstones: nur Einträge im Fenster (Vergangenes bleibt), nur nach vollständigem Abruf
    for external_id, link in links.items():
        if external_id in seen or link.ends_on < start:
            continue
        link.missing_runs = (link.missing_runs or 0) + 1
        link.updated_at = now
        if link.missing_runs < missing_threshold:
            continue
        event = db.get(Event, link.event_id) if link.event_id is not None else None
        if event is not None and event.tenant_id == connection.tenant_id:
            if link.modified_at is None and event_hash(event) == link.content_hash and _delete_event(db, event.id):
                result.deleted += 1
            else:
                result.kept += 1  # bleibt als eigener Termin
        db.delete(link)
    db.flush()
    source.marker_count = len(seen)
    source.title = connection.display_name
    source.last_success_at = source.last_attempt_at = now
    source.last_error_code = None
    source.updated_at = now
    return result


def resync_photos(db: Session, event_ids: list[int]) -> None:
    """Nach dem Commit: Fotos für gewöhnliche Termine zuordnen bzw. bei Info-Terminen lösen
    (``sync_photos_for_event`` committet selbst)."""
    from app.services.photo_event_link_service import sync_photos_for_event

    for event_id in event_ids:
        event = db.get(Event, event_id)
        if event is not None:
            sync_photos_for_event(db, event)


# --- Ein Lauf ----------------------------------------------------------------------------------


def _record_failure(db: Session, connection: IntegrationConnection, code: str, *, retry_after: int | None = None) -> None:
    now = _now()
    if code == "throttled":
        # Drosselung trifft alle Vereine gemeinsam (geteilte API): später erneut, nie pausieren
        connection.last_error_code = code
        connection.last_error_at = connection.last_attempt_at = connection.updated_at = now
        connection.next_sync_at = now + max(timedelta(minutes=base_sync.BACKOFF_MINUTES[-1]), timedelta(seconds=retry_after or 0))
        return
    connection.failure_count = (connection.failure_count or 0) + 1
    connection.last_error_code = code
    connection.last_error_at = connection.last_attempt_at = now
    connection.updated_at = now
    if connection.failure_count >= base_sync.MAX_FAILURES:
        connection.status = "error"
        connection.paused_at = now
        connection.next_sync_at = None
        AuditService().log(
            db, action="integration.sync_paused", tenant_id=connection.tenant_id, entity_type="integration_connection",
            details={"connection_id": str(connection.id), "reason": code, "failures": connection.failure_count},
            outcome="failure", commit=False,
        )
        base_sync._notify(db, connection)
        return
    minutes = base_sync.BACKOFF_MINUTES[min(connection.failure_count, len(base_sync.BACKOFF_MINUTES)) - 1]
    connection.next_sync_at = now + max(timedelta(minutes=minutes), timedelta(seconds=retry_after or 0))


def _pause(db: Session, connection: IntegrationConnection, reason: str) -> None:
    now = _now()
    connection.status, connection.paused_at, connection.next_sync_at = "error", now, None
    connection.last_error_code, connection.last_error_at, connection.updated_at = reason, now, now
    AuditService().log(
        db, action="integration.sync_paused", tenant_id=connection.tenant_id, entity_type="integration_connection",
        details={"connection_id": str(connection.id), "reason": reason}, outcome="failure", commit=False,
    )
    base_sync._notify(db, connection)


def schedule_next(connection: IntegrationConnection, *, after: datetime | None = None) -> None:
    if connection.status == "active":
        connection.next_sync_at = (after or _now()) + timedelta(minutes=connection.sync_interval_minutes)
    else:
        connection.next_sync_at = None


def run(
    db: Session, connection: IntegrationConnection, *, today: date | None = None, missing_threshold: int = MISSING_RUNS_BEFORE_DELETE,
) -> ApplyResult:
    """Ein vollständiger Abgleich (ohne Commit). Fehler als ``SyncFailure`` mit gesetztem
    Fehlerstand/Backoff; danach committet der Aufrufer."""
    try:
        found = _provider_for(connection)
    except base_sync.SyncFailure as exc:
        _record_failure(db, connection, exc.code)  # Backoff, sonst nähme der Job sie sofort wieder
        raise
    try:
        config = HolidayConfig.parse(connection.config)
    except InvalidSourceData as exc:
        _record_failure(db, connection, exc.code)
        raise base_sync.SyncFailure(exc.code, 422) from None
    connection.last_attempt_at = _now()
    try:
        public, school = fetch(found, config, today=today)
        records = normalize(public, school, config, language=language_for(db, connection.tenant_id, config), window=window(today, config.months_ahead))
        if len(records) > MAX_RECORDS:
            raise InvalidSourceData("too_many_records")
    except ProviderError as exc:
        code = base_sync._provider_code(exc)
        _record_failure(db, connection, code, retry_after=getattr(exc, "retry_after", None))
        raise base_sync.SyncFailure(code, UPSTREAM_FAILED_STATUS) from exc  # Ursache bleibt für das Fehlerprotokoll in der Kette
    except InvalidSourceData as exc:
        _record_failure(db, connection, exc.code)
        raise base_sync.SyncFailure(exc.code, 422) from None
    result = apply(db, connection, records, config=config, today=today, missing_threshold=missing_threshold)
    now = _now()
    connection.last_success_at = now
    connection.last_error_code = None
    connection.last_error_at = None
    connection.failure_count = 0
    if connection.status in ("error", "paused"):
        connection.status = "active"
        connection.paused_at = None
    connection.updated_at = now
    schedule_next(connection)
    return result


# --- Einrichten, ändern, trennen ---------------------------------------------------------------


def create(db: Session, *, tenant_id: int, user, config: HolidayConfig, display_name: str) -> tuple[IntegrationConnection, ApplyResult]:
    found = provider()
    count = db.scalar(
        select(IntegrationConnection.id).where(IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.provider == PROVIDER_KEY)
        .limit(MAX_CONNECTIONS_PER_TENANT).offset(MAX_CONNECTIONS_PER_TENANT - 1)
    )
    if count is not None:
        raise base_sync.SyncFailure("too_many_connections", 409)
    name = " ".join((display_name or "").split())[:200]
    if not name:
        raise base_sync.SyncFailure("name_required", 400)
    connection = IntegrationConnection(
        tenant_id=tenant_id, provider=PROVIDER_KEY, display_name=name, status="active", auth_mode="none",
        instance_host=found.host(), sync_interval_minutes=SYNC_INTERVAL_MINUTES, created_by=user.user_id, failure_count=0,
        config=config.as_dict(),
    )
    db.add(connection)
    db.flush()
    result = run(db, connection)
    return connection, result


def update(db: Session, connection: IntegrationConnection, *, config: HolidayConfig | None, display_name: str | None) -> ApplyResult | None:
    """Neue Einstellung gilt sofort: Abgleich mit sofortigem Entfernen weggefallener Einträge."""
    if display_name is not None:
        name = " ".join(display_name.split())[:200]
        if not name:
            raise base_sync.SyncFailure("name_required", 400)
        connection.display_name = name
    connection.updated_at = _now()
    if config is None or config.as_dict() == (connection.config or {}):
        return None
    connection.config = config.as_dict()
    return run(db, connection, missing_threshold=1)


def delete_connection(db: Session, connection: IntegrationConnection, *, keep_events: bool) -> dict[str, int]:
    """Trennen: Termine wahlweise als eigene behalten oder löschen (von Hand geänderte bzw. mit
    Protokoll, Abgaben oder zugeordneten Fotos bleiben immer). Ohne Commit."""
    deleted = kept = 0
    source_ids = list(db.scalars(
        select(IntegrationSource.id).where(IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id)
    ))
    if source_ids:
        for link in db.scalars(
            select(IntegrationEventLink).where(IntegrationEventLink.tenant_id == connection.tenant_id, IntegrationEventLink.source_id.in_(source_ids))
        ):
            event = db.get(Event, link.event_id) if link.event_id is not None else None
            if event is None or event.tenant_id != connection.tenant_id:
                continue
            if not keep_events and link.modified_at is None and event_hash(event) == link.content_hash and _delete_event(db, event.id):
                deleted += 1
            else:
                kept += 1
    db.flush()
    db.delete(connection)
    db.flush()
    return {"deleted": deleted, "kept": kept}


def get_connection(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False) -> IntegrationConnection | None:
    query = select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id, IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.provider == PROVIDER_KEY,
    )
    if lock:
        query = query.with_for_update(skip_locked=True)
    return db.scalar(query)


def link_counts(db: Session, connection: IntegrationConnection) -> dict[str, int]:
    """Zahlen für die Karte: verknüpfte Termine, davon von Hand geändert."""
    rows = db.execute(
        select(IntegrationEventLink.event_id, IntegrationEventLink.modified_at)
        .join(IntegrationSource, (IntegrationSource.id == IntegrationEventLink.source_id) & (IntegrationSource.tenant_id == IntegrationEventLink.tenant_id))
        .where(IntegrationEventLink.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id)
    ).all()
    return {
        "events": sum(1 for event_id, _ in rows if event_id is not None),
        "modified": sum(1 for event_id, modified in rows if event_id is not None and modified is not None),
    }


def upcoming(db: Session, connection: IntegrationConnection, *, limit: int) -> list[dict]:
    """Nächste verknüpfte Termine ab heute (Seitenleiste «Nächste Einträge»), Datum und Titel aus
    dem Termin selbst, damit von Hand Geändertes so erscheint, wie es in hocX steht."""
    today = _today()
    end = func.coalesce(Event.event_end_date, Event.event_date)
    rows = db.execute(
        select(Event.title, Event.event_date, end, IntegrationEventLink.modified_at)
        .join(IntegrationEventLink, (IntegrationEventLink.event_id == Event.id) & (IntegrationEventLink.tenant_id == Event.tenant_id))
        .join(IntegrationSource, (IntegrationSource.id == IntegrationEventLink.source_id) & (IntegrationSource.tenant_id == IntegrationEventLink.tenant_id))
        .where(IntegrationEventLink.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id, end >= today)
        .order_by(Event.event_date, Event.title, Event.id)
        .limit(limit)
    ).all()
    return [{"title": title, "starts_on": starts, "ends_on": ends, "modified": modified is not None} for title, starts, ends, modified in rows]


# --- Hintergrund -------------------------------------------------------------------------------


def process_due(db: Session) -> dict[str, int]:
    """Job ``holiday_sync``: fällige Verbindungen abgleichen (Standard wöchentlich). Jede in
    eigener Transaktion, gesperrt mit SKIP LOCKED."""
    from app.core.error_log import record_system_error

    stats = {"synced": 0, "failed": 0}
    if not providers.is_enabled(PROVIDER_KEY):
        return stats
    for _ in range(DUE_BATCH):
        connection = db.scalar(
            select(IntegrationConnection)
            .where(
                IntegrationConnection.provider == PROVIDER_KEY, IntegrationConnection.status == "active",
                IntegrationConnection.next_sync_at.is_not(None), IntegrationConnection.next_sync_at <= _now(),
            )
            .order_by(IntegrationConnection.next_sync_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if connection is None:
            break
        tenant_id, connection_id = connection.tenant_id, connection.id
        started = _now()
        try:
            if not base_sync._creator_may_manage(db, connection):
                # Einrichtende Person weg oder ohne Recht: pausieren statt weiter Termine zu schreiben
                _pause(db, connection, "creator_no_permission")
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code="creator_no_permission",
                               started_at=started)
                stats["failed"] += 1
                continue
            result = run(db, connection)
            db.commit()
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", counts=result.as_dict(), started_at=started)
            resync_photos(db, result.touched_event_ids)
            stats["synced"] += 1
        except base_sync.SyncFailure as exc:
            db.commit()  # Fehlerstand und Backoff bzw. Pause sind gesetzt
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code=exc.code, started_at=started)
            stats["failed"] += 1
        except Exception as exc:  # noqa: BLE001 - unerwartet: protokollieren, Verbindung zurückstellen
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            fresh = db.get(IntegrationConnection, connection_id)
            if fresh is not None:
                _record_failure(db, fresh, "internal")
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code="internal", started_at=started)
            stats["failed"] += 1
    return stats
