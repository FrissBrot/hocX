"""Zeitmarker: manuell, per CSV und aus Anbieter-Snapshots (Plan 3.3, 5).

Zeiten sind Wanduhrzeit («floating»): eine naive Zeit 14:00 wird als 14:00 im UTC-Feld
gespeichert, wie ``stored_file.exif_taken_at``. Nichts wird umgerechnet (``to_floating``).

Abgleich (``apply_snapshot``):
- Upsert über ``(source_id, external_id)``, Änderung nur bei anderem Inhalts-Hash (idempotent:
  derselbe Snapshot zweimal = keine Änderung, keine Neuberechnung der Fotozuordnung).
- Fehlt ein Eintrag in einem **vollständigen** Snapshot, zählt ``missing_counts`` hoch; erst beim
  zweiten vollständigen Lauf ohne ihn wird er als gelöscht markiert (Tombstone ``deleted_at``).
  Unvollständige oder fehlgeschlagene Abrufe löschen nie.
- Fotozuordnung nur für geänderte Marker neu (``matching.relink_markers``).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.connection_entities import IntegrationSource, TimeMarker
from app.services.connections import matching
from app.services.connections.providers.base import MAX_LOCATION, MAX_MARKERS_PER_SOURCE, MAX_TITLE, MarkerRecord, Snapshot

DEFAULT_TZ = "Europe/Zurich"
# Tombstone erst nach so vielen vollständigen Läufen ohne den Eintrag
MISSING_RUNS_BEFORE_DELETE = 2
CSV_MAX_BYTES = 1024 * 1024
CSV_MAX_ROWS = 2000
MAX_DESCRIPTION = 2000
MAX_MANUAL_MARKERS = 20000


class MarkerError(ValueError):
    """Kuratierter Validierungsfehler (Code wird im Frontend übersetzt)."""

    def __init__(self, code: str, **params) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def to_floating(value: datetime) -> datetime:
    """Wanduhrzeit → UTC-Feld ohne Umrechnung (Offset wird bewusst verworfen)."""
    return value.replace(tzinfo=None).replace(tzinfo=UTC)


def from_floating(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def _now() -> datetime:
    return datetime.now(UTC)


# --- Manuell -----------------------------------------------------------------------------------


@dataclass
class MarkerInput:
    title: str
    starts_at: datetime  # naive Wanduhrzeit
    ends_at: datetime
    all_day: bool = False
    kind: str = "activity"
    location: str | None = None
    description: str | None = None


def _clean(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned[:limit] or None


def validate(data: MarkerInput) -> MarkerInput:
    title = _clean(data.title, MAX_TITLE)
    if not title:
        raise MarkerError("title_required")
    starts, ends = data.starts_at.replace(tzinfo=None), data.ends_at.replace(tzinfo=None)
    if data.all_day:
        starts = datetime(starts.year, starts.month, starts.day)
        ends = datetime(ends.year, ends.month, ends.day)
    if ends <= starts:
        raise MarkerError("end_before_start")
    if ends - starts > timedelta(days=60):
        raise MarkerError("range_too_long")
    if data.kind not in ("period", "day", "activity", "event", "other"):
        raise MarkerError("invalid_kind")
    description = (data.description or "").strip()[:MAX_DESCRIPTION] or None
    return MarkerInput(title, starts, ends, data.all_day, data.kind, _clean(data.location, MAX_LOCATION), description)


def create_marker(db: Session, tenant_id: int, data: MarkerInput, *, user_id: int | None, origin: str = "manual") -> TimeMarker:
    data = validate(data)
    count = db.scalar(text("SELECT count(*) FROM time_marker WHERE tenant_id = :t AND source_id IS NULL AND deleted_at IS NULL"), {"t": tenant_id})
    if (count or 0) >= MAX_MANUAL_MARKERS:
        raise MarkerError("too_many_markers")
    marker = TimeMarker(
        tenant_id=tenant_id, origin=origin, kind=data.kind, title=data.title, description=data.description,
        location=data.location, starts_at=to_floating(data.starts_at), ends_at=to_floating(data.ends_at),
        all_day=data.all_day, tz=DEFAULT_TZ, created_by=user_id, metadata_={},
    )
    db.add(marker)
    db.flush()
    matching.relink_markers(db, tenant_id, [marker.id])
    return marker


def update_marker(db: Session, marker: TimeMarker, data: MarkerInput) -> TimeMarker:
    if marker.origin == "external":
        raise MarkerError("managed_externally")
    data = validate(data)
    marker.title, marker.description, marker.location = data.title, data.description, data.location
    marker.kind, marker.all_day = data.kind, data.all_day
    marker.starts_at, marker.ends_at = to_floating(data.starts_at), to_floating(data.ends_at)
    marker.updated_at = _now()
    db.flush()
    matching.relink_markers(db, marker.tenant_id, [marker.id])
    return marker


def delete_marker(db: Session, marker: TimeMarker) -> None:
    if marker.origin == "external":
        raise MarkerError("managed_externally")
    db.delete(marker)
    db.flush()


# --- CSV ---------------------------------------------------------------------------------------

_HEADERS = {
    "title": ("titel", "title", "titre", "titolo", "aktivitat", "aktivität", "activity", "activite", "attivita", "name"),
    "start": ("start", "beginn", "von", "begin", "debut", "début", "inizio", "da", "starts_at"),
    "end": ("ende", "end", "bis", "fin", "fine", "a", "ends_at"),
    "location": ("ort", "location", "lieu", "luogo"),
    "description": ("beschreibung", "description", "descrizione", "notiz", "notes"),
}
_DATE_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TIME_RE = re.compile(r"^(\d{1,2})[:.](\d{2})(?::\d{2})?$")


def _fold(value: str) -> str:
    return value.strip().lower().replace("ä", "a").replace("é", "e").replace("à", "a")


def _parse_moment(raw: str) -> tuple[datetime, bool] | None:
    """«12.07.2026 14:00», «2026-07-12 14:00», «2026-07-12T14:00» oder nur Datum (→ ganztägig)."""
    value = (raw or "").strip().replace("T", " ")
    if not value:
        return None
    parts = value.split()
    if len(parts) > 2:
        return None
    day_part = parts[0]
    match = _DATE_RE.match(day_part)
    try:
        if match:
            day = date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        elif _ISO_DATE_RE.match(day_part):
            day = date.fromisoformat(day_part)
        else:
            return None
    except ValueError:
        return None
    if len(parts) == 1:
        return datetime(day.year, day.month, day.day), False
    time_match = _TIME_RE.match(parts[1].split("+", 1)[0].rstrip("Z"))
    if not time_match:
        return None
    hour, minute = int(time_match.group(1)), int(time_match.group(2))
    if hour > 23 or minute > 59:
        return None
    return datetime(day.year, day.month, day.day, hour, minute), True


@dataclass
class CsvRow:
    line: int
    title: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    all_day: bool
    location: str | None
    description: str | None
    error: str | None = None


@dataclass
class CsvPreview:
    columns: dict[str, str | None]
    rows: list[CsvRow] = field(default_factory=list)

    @property
    def valid(self) -> list[CsvRow]:
        return [row for row in self.rows if row.error is None]


def parse_csv(raw: bytes) -> CsvPreview:
    if len(raw) > CSV_MAX_BYTES:
        raise MarkerError("csv_too_large")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")
    if not content.strip():
        raise MarkerError("csv_empty")
    sample = content[:4096]
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.reader(io.StringIO(content), delimiter=delimiter)
    try:
        header = next(reader)
    except (StopIteration, csv.Error) as exc:
        raise MarkerError("csv_empty") from exc
    folded = [_fold(column) for column in header]
    columns: dict[str, str | None] = {}
    index: dict[str, int] = {}
    for key, aliases in _HEADERS.items():
        position = next((i for i, name in enumerate(folded) if name in aliases), None)
        columns[key] = header[position] if position is not None else None
        if position is not None:
            index[key] = position
    if "title" not in index or "start" not in index:
        raise MarkerError("csv_columns_missing")
    preview = CsvPreview(columns=columns)
    try:
        for number, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            if len(preview.rows) >= CSV_MAX_ROWS:
                raise MarkerError("csv_too_many_rows", max=CSV_MAX_ROWS)

            def cell(key: str, row=row) -> str:
                position = index.get(key)
                return row[position].strip() if position is not None and position < len(row) else ""

            title = _clean(cell("title"), MAX_TITLE)
            start = _parse_moment(cell("start"))
            end = _parse_moment(cell("end")) if cell("end") else None
            entry = CsvRow(number, title, None, None, False, _clean(cell("location"), MAX_LOCATION), (cell("description")[:MAX_DESCRIPTION] or None))
            if not title:
                entry.error = "title_required"
            elif start is None or (cell("end") and end is None):
                entry.error = "invalid_date"
            else:
                starts, has_time = start
                if not has_time and (end is None or not end[1]):
                    # nur Datum: ganztägig, Ende inklusiv
                    last = end[0] if end else starts
                    entry.starts_at, entry.ends_at, entry.all_day = starts, last + timedelta(days=1), True
                elif end is None or not end[1] or not has_time:
                    entry.error = "end_required"
                else:
                    entry.starts_at, entry.ends_at = starts, end[0]
                if entry.error is None:
                    try:
                        validate(MarkerInput(title, entry.starts_at, entry.ends_at, entry.all_day))
                    except MarkerError as exc:
                        entry.error = exc.code
            preview.rows.append(entry)
    except csv.Error as exc:
        raise MarkerError("csv_invalid") from exc
    return preview


def import_csv(db: Session, tenant_id: int, preview: CsvPreview, *, user_id: int | None) -> dict[str, int]:
    """Gültige Zeilen als Marker (origin ``csv``). Gleiche Titel+Zeit wie ein bestehender
    manueller/CSV-Marker werden übersprungen (doppelter Import)."""
    existing = {
        (row.title, from_floating(row.starts_at), from_floating(row.ends_at))
        for row in db.execute(
            select(TimeMarker.title, TimeMarker.starts_at, TimeMarker.ends_at).where(
                TimeMarker.tenant_id == tenant_id, TimeMarker.source_id.is_(None), TimeMarker.deleted_at.is_(None)
            )
        )
    }
    if len(existing) + len(preview.valid) > MAX_MANUAL_MARKERS:
        raise MarkerError("too_many_markers")
    created: list[uuid.UUID] = []
    skipped = 0
    for row in preview.valid:
        key = (row.title, row.starts_at, row.ends_at)
        if key in existing:
            skipped += 1
            continue
        existing.add(key)
        marker = TimeMarker(
            tenant_id=tenant_id, origin="csv", kind="period" if row.all_day else "activity", title=row.title,
            location=row.location, description=row.description, starts_at=to_floating(row.starts_at),
            ends_at=to_floating(row.ends_at), all_day=row.all_day, tz=DEFAULT_TZ, created_by=user_id, metadata_={},
        )
        db.add(marker)
        db.flush()
        created.append(marker.id)
    matching.relink_markers(db, tenant_id, created)
    return {"created": len(created), "skipped": skipped, "invalid": len(preview.rows) - len(preview.valid)}


# --- Snapshot (Anbieter) -----------------------------------------------------------------------


def record_hash(record: MarkerRecord) -> str:
    payload = {
        "kind": record.kind, "title": record.title, "starts": record.starts_at.isoformat(), "ends": record.ends_at.isoformat(),
        "all_day": record.all_day, "location": record.location, "description": record.description, "url": record.url,
        "parent": record.parent_external_id, "metadata": record.metadata,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


@dataclass
class ApplyResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    changed_marker_ids: list[uuid.UUID] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {"created": self.created, "updated": self.updated, "deleted": self.deleted, "unchanged": self.unchanged}


def apply_snapshot(db: Session, source: IntegrationSource, snapshot: Snapshot, *, tz: str = DEFAULT_TZ) -> ApplyResult:
    if len(snapshot.records) > MAX_MARKERS_PER_SOURCE:
        raise MarkerError("too_many_markers")
    now = _now()
    result = ApplyResult()
    existing = {
        marker.external_id: marker
        for marker in db.scalars(
            select(TimeMarker).where(TimeMarker.tenant_id == source.tenant_id, TimeMarker.source_id == source.id).with_for_update()
        )
    }
    seen: set[str] = set()
    by_external: dict[str, TimeMarker] = {}
    for record in snapshot.records:
        if record.external_id in seen:
            continue  # doppelte IDs in der Antwort: erster gewinnt
        seen.add(record.external_id)
        digest = record_hash(record)
        marker = existing.get(record.external_id)
        if marker is not None and marker.content_hash == digest and marker.deleted_at is None:
            result.unchanged += 1
            marker.last_synced_at = now
            by_external[record.external_id] = marker
            continue
        if marker is None:
            marker = TimeMarker(tenant_id=source.tenant_id, source_id=source.id, origin="external", external_id=record.external_id)
            db.add(marker)
            result.created += 1
        else:
            result.updated += 1
        marker.kind, marker.title, marker.location, marker.description, marker.url = (
            record.kind, record.title[:MAX_TITLE], record.location, record.description, record.url,
        )
        marker.starts_at, marker.ends_at = to_floating(record.starts_at), to_floating(record.ends_at)
        marker.all_day, marker.tz, marker.metadata_ = record.all_day, tz, dict(record.metadata)
        marker.content_hash, marker.deleted_at, marker.last_synced_at, marker.updated_at = digest, None, now, now
        by_external[record.external_id] = marker
        db.flush()
        result.changed_marker_ids.append(marker.id)
    # Hierarchie (Periode → Aktivität)
    for record in snapshot.records:
        marker = by_external.get(record.external_id)
        parent = by_external.get(record.parent_external_id or "")
        target = parent.id if parent is not None else None
        if marker is not None and marker.parent_id != target:
            marker.parent_id = target
    # Tombstones nur nach vollständigen Läufen
    counts: dict[str, int] = {}
    if snapshot.complete:
        previous = dict(source.missing_counts or {})
        for external_id, marker in existing.items():
            if external_id in seen or marker.deleted_at is not None:
                continue
            missing = int(previous.get(external_id, 0)) + 1
            if missing >= MISSING_RUNS_BEFORE_DELETE:
                marker.deleted_at = now
                result.deleted += 1
                result.changed_marker_ids.append(marker.id)
            else:
                counts[external_id] = missing
        source.missing_counts = counts
    db.flush()
    source.marker_count = len(seen)
    source.title = snapshot.source.title[:MAX_TITLE] or source.title
    source.url = snapshot.source.url or source.url
    source.content_hash = hashlib.sha256("".join(sorted(record_hash(r) for r in snapshot.records)).encode()).hexdigest()
    source.last_success_at = now
    source.last_error_code = None
    source.updated_at = now
    matching.relink_markers(db, source.tenant_id, result.changed_marker_ids)
    return result


def keep_as_manual(db: Session, tenant_id: int, connection_id: uuid.UUID, provider: str) -> int:
    """Beim Entfernen einer Verbindung: Marker als «manuell» behalten (Herkunft vermerkt)."""
    return db.execute(
        text(
            "UPDATE time_marker m SET origin = 'manual', source_id = NULL, external_id = NULL, parent_id = NULL, "
            "metadata = m.metadata || jsonb_build_object('kept_from', CAST(:provider AS text)), updated_at = now() "
            "FROM integration_source s WHERE s.id = m.source_id AND s.tenant_id = m.tenant_id "
            "AND s.connection_id = :connection AND m.tenant_id = :tenant AND m.deleted_at IS NULL"
        ),
        {"tenant": tenant_id, "connection": connection_id, "provider": provider},
    ).rowcount or 0
