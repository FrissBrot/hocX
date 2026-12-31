"""Lesesichten der externen Quellen und Zeitmarker für die Routen (immer im Mandanten gebunden)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models.connection_entities import IntegrationConnection, IntegrationSource, PhotoTimeMarkerLink, TimeMarker
from app.models.entities import AppUser, StoredFile
from app.services.media_kind import photo_sql
from app.schemas.connections import ConnectionRead, FileMarkerRead, HolidayConfigIn, MarkerRead, SourceOption, SourceRead
from app.services.connections.markers import from_floating


def wall(value: datetime) -> str:
    return from_floating(value).strftime("%Y-%m-%dT%H:%M")


def marker_for_tenant(db: Session, tenant_id: int | None, marker_id: uuid.UUID, *, include_deleted: bool = False) -> TimeMarker | None:
    if tenant_id is None:
        return None
    query = select(TimeMarker).where(TimeMarker.id == marker_id, TimeMarker.tenant_id == tenant_id)
    if not include_deleted:
        query = query.where(TimeMarker.deleted_at.is_(None))
    return db.scalar(query)


def source_for_tenant(db: Session, tenant_id: int, source_id: uuid.UUID) -> IntegrationSource | None:
    return db.scalar(select(IntegrationSource).where(IntegrationSource.id == source_id, IntegrationSource.tenant_id == tenant_id))


def _source_ranges(db: Session, tenant_id: int, source_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[datetime, datetime]]:
    if not source_ids:
        return {}
    rows = db.execute(
        select(TimeMarker.source_id, func.min(TimeMarker.starts_at), func.max(TimeMarker.ends_at))
        .where(TimeMarker.tenant_id == tenant_id, TimeMarker.source_id.in_(source_ids), TimeMarker.deleted_at.is_(None))
        .group_by(TimeMarker.source_id)
    ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


def _connection_photo_count(db: Session, tenant_id: int, source_ids: list[uuid.UUID], visible_files) -> int:
    """Verschiedene Fotos mit Zuordnung zu einer (nicht gelöschten) Aktivität der Verbindung,
    nur aus ``visible_files`` (gleiche Reichweite wie die Fotoliste, Security-Review 1.7 H5)."""
    if not source_ids:
        return 0
    return int(db.scalar(
        select(func.count(func.distinct(PhotoTimeMarkerLink.stored_file_id)))
        .join(TimeMarker, (TimeMarker.id == PhotoTimeMarkerLink.marker_id) & (TimeMarker.tenant_id == PhotoTimeMarkerLink.tenant_id))
        .where(
            PhotoTimeMarkerLink.tenant_id == tenant_id,
            TimeMarker.source_id.in_(source_ids), TimeMarker.deleted_at.is_(None),
            PhotoTimeMarkerLink.stored_file_id.in_(visible_files),
        )
    ) or 0)


def connection_read(db: Session, connection: IntegrationConnection, *, viewer_id: int | None, visible_files=None) -> ConnectionRead:
    """``visible_files``: Unterabfrage der Foto-IDs, die der Aufrufer sieht; ohne sie (kein
    photos.read) bleibt ``photo_count`` leer statt geschätzt."""
    sources = db.scalars(
        select(IntegrationSource)
        .where(IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id)
        .order_by(IntegrationSource.created_at)
    ).all()
    source_ids = [source.id for source in sources]
    ranges = _source_ranges(db, connection.tenant_id, source_ids)
    creator = db.get(AppUser, connection.created_by) if connection.created_by else None
    holiday = _holiday_fields(db, connection)
    people = _people_fields(db, connection)
    return ConnectionRead(
        id=connection.id, provider=connection.provider, display_name=connection.display_name, status=connection.status,
        auth_mode=connection.auth_mode, instance_host=connection.instance_host, account_label=connection.account_label,
        has_stored_password=connection.secret_encrypted is not None, consent_at=connection.consent_at,
        sync_interval_minutes=connection.sync_interval_minutes, next_sync_at=connection.next_sync_at,
        last_attempt_at=connection.last_attempt_at, last_success_at=connection.last_success_at,
        last_error_code=connection.last_error_code, paused_at=connection.paused_at, created_at=connection.created_at,
        created_by_name=creator.display_name if creator is not None and creator.tenant_id == connection.tenant_id else None,
        is_own=viewer_id is not None and connection.created_by == viewer_id,
        sources=[
            SourceRead(
                id=source.id, external_id=source.external_id, title=source.title, url=source.url, enabled=source.enabled,
                marker_count=source.marker_count, last_success_at=source.last_success_at, last_error_code=source.last_error_code,
                first_starts_at=wall(ranges[source.id][0]) if source.id in ranges else None,
                last_ends_at=wall(ranges[source.id][1]) if source.id in ranges else None,
            )
            for source in sources
        ],
        photo_count=None if visible_files is None else _connection_photo_count(db, connection.tenant_id, source_ids, visible_files),
        **holiday,
        **people,
    )


def _holiday_fields(db: Session, connection: IntegrationConnection) -> dict:
    """OpenHolidays: Einstellung und Zahl der verknüpften Termine (keine Fotos, keine Zeitmarker)."""
    if connection.provider != "openholidays":
        return {}
    from app.services.connections.holidays import sync as holiday_sync

    counts = holiday_sync.link_counts(db, connection)
    # Gespeicherte Einstellung ohne «school» galt als an (normalize.HolidayConfig.parse); der
    # Eingabe-Standard für neue Quellen ist seit 1.13 aus und darf die Anzeige nicht verfälschen.
    config = {"school": True, **(connection.config or {})}
    try:
        parsed = HolidayConfigIn.model_validate(config)
    except ValueError:
        parsed = None
    return {"holiday_config": parsed, "event_count": counts["events"], "modified_event_count": counts["modified"]}


def _people_fields(db: Session, connection: IntegrationConnection) -> dict:
    """hitobito: Ebene, Auswahl und Zähler (verknüpft, ignoriert, wartend, Konflikte)."""
    if connection.provider != "hitobito":
        return {}
    from app.schemas.connections import PeopleStatusRead, RolesToFunctionRead
    from app.services import list_profile_service
    from app.services.connections.hitobito import instances, ownership, roles_to_function
    from app.services.connections.hitobito import people as hitobito_people

    config = connection.config or {}
    rtf = roles_to_function.config_of(connection)
    function_list = list_profile_service.function_list(db, connection.tenant_id)
    bound = False
    if function_list is not None:
        from app.services import circle_source_service

        bound = circle_source_service.is_list_bound(db, connection.tenant_id, function_list.id)
    return {"people": PeopleStatusRead(
        instance=instances.instance_key(connection.instance_host), layer_group_id=config.get("layer_group_id"),
        layer_name=config.get("layer_name"), group_ids=[str(item) for item in config.get("group_ids") or []],
        role_types=[str(item) for item in config.get("role_types") or []],
        person_fields=ownership.person_fields_config(connection),
        roles_to_function=RolesToFunctionRead(
            enabled=bool(rtf.get("enabled")),
            include=[str(item) for item in rtf.get("include") or [] if isinstance(item, str)],
            merge={str(k): str(v) for k, v in (rtf.get("merge") or {}).items() if isinstance(k, str) and isinstance(v, str)},
        ),
        function_circle_bound=bound,
        **hitobito_people.counts(db, connection),
    )}


def list_connections(db: Session, tenant_id: int, *, viewer_id: int | None, visible_files=None) -> list[ConnectionRead]:
    connections = db.scalars(
        select(IntegrationConnection).where(IntegrationConnection.tenant_id == tenant_id).order_by(IntegrationConnection.created_at)
    ).all()
    return [connection_read(db, connection, viewer_id=viewer_id, visible_files=visible_files) for connection in connections]


def source_options(db: Session, tenant_id: int) -> list[SourceOption]:
    rows = db.execute(
        select(IntegrationSource.id, IntegrationSource.title, IntegrationConnection.provider, IntegrationConnection.display_name)
        .join(
            IntegrationConnection,
            (IntegrationConnection.id == IntegrationSource.connection_id) & (IntegrationConnection.tenant_id == IntegrationSource.tenant_id),
        )
        # Quellen mit Terminen (OpenHolidays) haben keine Zeitmarker
        .where(IntegrationSource.tenant_id == tenant_id, IntegrationSource.mode != "events")
        .order_by(IntegrationSource.title)
    ).all()
    return [SourceOption(id=row[0], title=row[1], provider=row[2], connection_name=row[3]) for row in rows]


def _marker_read(marker: TimeMarker, source_title: str | None, provider: str | None, photo_count: int) -> MarkerRead:
    return MarkerRead(
        id=marker.id, origin=marker.origin, kind=marker.kind, title=marker.title, description=marker.description,
        location=marker.location, url=marker.url, starts_at=wall(marker.starts_at), ends_at=wall(marker.ends_at),
        all_day=marker.all_day, tz=marker.tz, source_id=marker.source_id, source_title=source_title, provider=provider,
        photo_count=photo_count, metadata={key: value for key, value in (marker.metadata_ or {}).items() if isinstance(value, (str, int))},
        editable=marker.origin != "external",
    )


def _visible_clause(visible_files):
    """``visible_files``: Unterabfrage der Foto-IDs, die der Aufrufer in der Fotoliste sieht
    (StoredFileRepository.visible_image_ids). Zähler nennen nie mehr Fotos, als sich öffnen lassen
    (Reichweite «nur zugewiesene», nicht lesbare Protokolle; Security-Review 1.7, H5).
    None nur für interne Aufrufer ohne Person (Tests, Exporte)."""
    return () if visible_files is None else (PhotoTimeMarkerLink.stored_file_id.in_(visible_files),)


def _photo_counts(tenant_id: int, visible_files=None):
    """Fotos je Aktivität: nur Fotos, deren (einzige) Zuordnung diese Aktivität ist (0355). Ein
    Lager zählt darum nur die Fotos ohne kleinere passende Aktivität."""
    return (
        select(PhotoTimeMarkerLink.marker_id, func.count().label("photos"))
        .where(PhotoTimeMarkerLink.tenant_id == tenant_id, *_visible_clause(visible_files))
        .group_by(PhotoTimeMarkerLink.marker_id)
        .subquery("marker_photos")
    )


def list_markers(
    db: Session, tenant_id: int, *, source_id: uuid.UUID | None = None, manual_only: bool = False, query: str | None = None,
    date_from: date | None = None, date_to: date | None = None, kind: str | None = None, limit: int = 100, offset: int = 0,
    visible_files=None, previews: int = 0,
) -> tuple[list[MarkerRead], int]:
    counts = _photo_counts(tenant_id, visible_files)
    base = (
        select(TimeMarker, IntegrationSource.title, IntegrationConnection.provider, func.coalesce(counts.c.photos, 0))
        .outerjoin(IntegrationSource, (IntegrationSource.id == TimeMarker.source_id) & (IntegrationSource.tenant_id == TimeMarker.tenant_id))
        .outerjoin(
            IntegrationConnection,
            (IntegrationConnection.id == IntegrationSource.connection_id) & (IntegrationConnection.tenant_id == TimeMarker.tenant_id),
        )
        .outerjoin(counts, counts.c.marker_id == TimeMarker.id)
        .where(TimeMarker.tenant_id == tenant_id, TimeMarker.deleted_at.is_(None))
    )
    if source_id is not None:
        base = base.where(TimeMarker.source_id == source_id)
    if manual_only:
        base = base.where(TimeMarker.source_id.is_(None))
    if kind:
        base = base.where(TimeMarker.kind == kind)
    if query:
        pattern = contains_pattern(query.strip()[:100])
        base = base.where(or_(TimeMarker.title.ilike(pattern, escape=LIKE_ESCAPE), TimeMarker.location.ilike(pattern, escape=LIKE_ESCAPE)))
    if date_from is not None:
        base = base.where(TimeMarker.ends_at > datetime(date_from.year, date_from.month, date_from.day).replace(tzinfo=UTC))
    if date_to is not None and date_to < date.max:  # 9999-12-31 + 1 Tag wäre ein OverflowError; «bis Kalenderende» schränkt nichts ein
        end = date_to + timedelta(days=1)
        base = base.where(TimeMarker.starts_at < datetime(end.year, end.month, end.day).replace(tzinfo=UTC))
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(base.order_by(TimeMarker.starts_at, TimeMarker.ends_at, TimeMarker.title).limit(limit).offset(offset)).all()
    items = [_marker_read(row[0], row[1], row[2], int(row[3])) for row in rows]
    if previews > 0 and items:
        thumbs = _preview_thumbnails(db, tenant_id, [item.id for item in items], previews, visible_files)
        for item in items:
            item.preview_thumbnail_urls = thumbs.get(item.id, [])
    return items, int(total)


def _preview_thumbnails(db: Session, tenant_id: int, marker_ids: list[uuid.UUID], per_marker: int, visible_files) -> dict[uuid.UUID, list[str]]:
    """Bis zu ``per_marker`` Vorschaubilder je Aktivität (Termin › Aktivitäten, Design 53288f050355):
    dieselben Fotos wie der Zähler (nur zugeordnete, nur in der Fotoliste sichtbare), älteste
    Aufnahme zuerst. Liefert die Thumbnail-Pfade des Fotos, die selbst wieder die Leserechte prüfen."""
    rank = func.row_number().over(
        partition_by=PhotoTimeMarkerLink.marker_id,
        order_by=(StoredFile.exif_taken_at.asc().nulls_last(), StoredFile.id.asc()),
    ).label("rank")
    ranked = (
        select(PhotoTimeMarkerLink.marker_id, StoredFile.public_id, rank)
        .join(StoredFile, (StoredFile.id == PhotoTimeMarkerLink.stored_file_id) & (StoredFile.tenant_id == PhotoTimeMarkerLink.tenant_id))
        .where(
            PhotoTimeMarkerLink.tenant_id == tenant_id, PhotoTimeMarkerLink.marker_id.in_(marker_ids),
            photo_sql(StoredFile.mime_type), *_visible_clause(visible_files),
        )
        .subquery("marker_preview")
    )
    result: dict[uuid.UUID, list[str]] = {}
    for marker_id, public_id, _rank in db.execute(select(ranked).where(ranked.c.rank <= per_marker).order_by(ranked.c.marker_id, ranked.c.rank)):
        result.setdefault(marker_id, []).append(f"/api/stored-files/{public_id}/thumbnail")
    return result


def marker_read(db: Session, marker: TimeMarker, *, visible_files=None) -> MarkerRead:
    source_title = provider = None
    if marker.source_id is not None:
        row = db.execute(
            select(IntegrationSource.title, IntegrationConnection.provider)
            .join(IntegrationConnection, (IntegrationConnection.id == IntegrationSource.connection_id) & (IntegrationConnection.tenant_id == IntegrationSource.tenant_id))
            .where(IntegrationSource.id == marker.source_id, IntegrationSource.tenant_id == marker.tenant_id)
        ).first()
        if row is not None:
            source_title, provider = row[0], row[1]
    photos = db.scalar(
        select(func.count()).where(
            PhotoTimeMarkerLink.tenant_id == marker.tenant_id, PhotoTimeMarkerLink.marker_id == marker.id,
            *_visible_clause(visible_files),
        )
    ) or 0
    return _marker_read(marker, source_title, provider, int(photos))


def markers_for_file(db: Session, tenant_id: int, stored_file_id: int, *, visible_files=None) -> list[FileMarkerRead]:
    """Die Aktivitäten des Fotos (0355: die kürzesten passenden, bei parallelen Programmen mehrere,
    sonst eine; leer ohne Zuordnung). Sortiert nach Titel."""
    counts = _photo_counts(tenant_id, visible_files)
    query = (
        select(TimeMarker, PhotoTimeMarkerLink.state, IntegrationSource.title, IntegrationConnection.provider, func.coalesce(counts.c.photos, 0))
        .join(PhotoTimeMarkerLink, (PhotoTimeMarkerLink.marker_id == TimeMarker.id) & (PhotoTimeMarkerLink.tenant_id == TimeMarker.tenant_id))
        .outerjoin(IntegrationSource, (IntegrationSource.id == TimeMarker.source_id) & (IntegrationSource.tenant_id == TimeMarker.tenant_id))
        .outerjoin(
            IntegrationConnection,
            (IntegrationConnection.id == IntegrationSource.connection_id) & (IntegrationConnection.tenant_id == TimeMarker.tenant_id),
        )
        .outerjoin(counts, counts.c.marker_id == TimeMarker.id)
        .where(
            TimeMarker.tenant_id == tenant_id, TimeMarker.deleted_at.is_(None), PhotoTimeMarkerLink.tenant_id == tenant_id,
            PhotoTimeMarkerLink.stored_file_id == stored_file_id,
        )
        .order_by(TimeMarker.title, TimeMarker.id)
    )
    return [
        FileMarkerRead(marker=_marker_read(row[0], row[2], row[3], int(row[4])), state=row[1])
        for row in db.execute(query).all()
    ]
