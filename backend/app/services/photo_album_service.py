"""Auto-generated photo albums: one per Zyklus+Periode, one per Abgabe, one per
Abgabe-Element (see app/models/entities.py's PhotoAlbum.kind), plus the best-of ("Stern")
selection every album - auto or manually created - gets within it.

Two very different call sites feed the same get_or_create_*_album()/recompute_best_of()
functions below:

- The "Fotos"-gallery upload window (FileService.process_pending_gallery_upload_jobs, run by
  app/main.py's gallery_upload_ingest_loop), directly, in the trusted hocx_app backend - a
  writer picked a Termin/Abgabe-Element/Zyklus for the batch they're uploading right there.
- The periodic sync_submission_uploads() sweep (main.py's photo_album_sync_loop), because
  the separate, minimally-privileged hocx_abgabebox role that writes submission uploads
  was never granted access to photo_album/photo_album_item (see sql/baseline_schema.sql) -
  this can't happen inline in that public upload request, so it happens here instead, the
  next time the loop runs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import and_, delete, func, or_, select, text, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.trash_scope import not_trashed_public_id
from app.core.cycle_utils import format_cycle_name, get_cycle_year
from app.models.entities import (
    CycleConfig,
    Event,
    EventCycle,
    ListEntry,
    PhotoAlbum,
    PhotoAlbumItem,
    StoredFile,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
)
from app.services import content_access, photo_album_share_service
from app.services.capture_date import effective_capture_date
from app.services.photo_quality import composite_quality_score
from app.services.submission_service import SubmissionService, _element_ref, raw_element_key, raw_element_ref
from app.core.lock_ids import AUTO_ALBUM_LOCK_NAMESPACE

# Best-of selection ("beste Bilder vorschlagen", see file_service.py's Phase 1/3 scoring
# docstrings): at most this fraction of an album's images get starred.
BEST_OF_FRACTION = 0.15
# sharpness_score/face_quality_score are documented as RELATIVE ranking signals only, not
# an absolute/universally calibrated quality bar (see photo_quality.py's module docstring
# and photo-analysis-worker/app/face_quality.py) - a hardcoded absolute cutoff wouldn't
# mean the same thing across two albums of differently-lit/resolution photos. The floor is
# therefore expressed relative to the best score already present in this album.
BEST_OF_MIN_SCORE_RATIO = 0.30
# exposure_score, unlike sharpness/face-quality, *is* an absolute 0-1 scale (1.0 = no
# clipped shadows/highlights at all) - so an absolute floor here is meaningful: this
# excludes a badly under/overexposed photo even if it's the sharpest thing in the album.
BEST_OF_MIN_EXPOSURE = 0.35


def _lock_album_for_best_of(db: Session, album: PhotoAlbum) -> None:
    """Serialisiert Best-of-Berechnung und manuelle Sterne je Album (Transaktionsende gibt frei).
    NO KEY UPDATE kollidiert nicht mit dem Einfügen von Einträgen (FK-Sperre), nur mit der
    zweiten Berechnung/Override-Änderung; sonst überschreibt eine Berechnung mit altem Stand das
    Ergebnis eines gleichzeitig gesetzten Overrides."""
    db.execute(select(PhotoAlbum.id).where(PhotoAlbum.id == album.id).with_for_update(key_share=True))


def recompute_best_of(db: Session, file_service, album: PhotoAlbum) -> None:
    """Recomputes is_best for every item in `album`. Items with a manual best_override are
    never touched by the automatic ranking - it only fills in the remaining slots (see
    BEST_OF_FRACTION) around whatever the user pinned in/out."""
    # Papierkorb-Fotos nehmen weder Plätze ein noch werden sie bewertet; ihr is_best bleibt bis
    # zum Wiederherstellen unverändert.
    _lock_album_for_best_of(db, album)
    item_rows = list(
        db.scalars(
            select(PhotoAlbumItem)
            .where(PhotoAlbumItem.album_id == album.id, not_trashed_public_id(PhotoAlbumItem.file_id))
            .execution_options(populate_existing=True)
        )
    )
    if not item_rows:
        db.commit()  # Sperre freigeben (Verhalten wie nach dem Schreiben)
        return

    overrides = {row.file_id: row.best_override for row in item_rows if row.best_override is not None}
    file_ids = [row.file_id for row in item_rows]
    # tenant_id=None: file_ids already fully scopes this to the album's own items, which for a
    # mandantenuebergreifend geteiltes Album can span both participating tenants' StoredFile
    # rows - album.tenant_id alone would silently drop the partner tenant's photos from scoring.
    overview_items = file_service.list_tenant_files(db, None, only_images=True, file_ids=file_ids, limit=len(file_ids))
    scores: dict[uuid.UUID, float | None] = {}
    exposures: dict[uuid.UUID, float | None] = {}
    for item in overview_items:
        scores[item.id] = composite_quality_score(item.sharpness_score, item.exposure_score, item.face_quality_score)
        exposures[item.id] = item.exposure_score

    auto_slot_count = max(0, round(len(item_rows) * BEST_OF_FRACTION))
    included_override_count = sum(1 for value in overrides.values() if value == "include")
    remaining_slots = max(0, auto_slot_count - included_override_count)

    candidate_scores = [score for file_id, score in scores.items() if score is not None and file_id not in overrides]
    floor = max(candidate_scores) * BEST_OF_MIN_SCORE_RATIO if candidate_scores else None

    eligible = [
        file_id
        for file_id, score in scores.items()
        if file_id not in overrides
        and score is not None
        and (floor is None or score >= floor)
        and (exposures.get(file_id) is None or exposures[file_id] >= BEST_OF_MIN_EXPOSURE)
    ]
    eligible.sort(key=lambda file_id: scores[file_id], reverse=True)
    auto_best = set(eligible[:remaining_slots])

    for row in item_rows:
        is_best = (overrides[row.file_id] == "include") if row.file_id in overrides else (row.file_id in auto_best)
        if row.is_best != is_best:
            row.is_best = is_best
    db.commit()


def set_best_override(
    db: Session,
    file_service,
    album: PhotoAlbum,
    file_id: uuid.UUID,
    override: str | None,
    *,
    viewer_tenant_id: int | None = None,
) -> None:
    """override is "include" (always best-of), "exclude" (never best-of), or None (back to
    automatic). Raises KeyError if file_id isn't actually in this album - for a partner
    (viewer_tenant_id != album owner) also if the item is still share_pending, which the
    partner cannot see anywhere else either (same answer as a foreign photo)."""
    _lock_album_for_best_of(db, album)
    conditions = [
        PhotoAlbumItem.album_id == album.id,
        PhotoAlbumItem.file_id == file_id,
        not_trashed_public_id(PhotoAlbumItem.file_id),  # Papierkorb wie nicht im Album (404)
    ]
    if viewer_tenant_id is not None and viewer_tenant_id != album.tenant_id:
        conditions.append(PhotoAlbumItem.share_pending.is_(False))
    item = db.scalar(
        select(PhotoAlbumItem).where(*conditions).execution_options(populate_existing=True)
    )
    if item is None:
        raise KeyError(file_id)
    item.best_override = override
    db.flush()
    recompute_best_of(db, file_service, album)


# photo_album_item.auto_source (Migration 0218): das Foto steht nur wegen seines Aufnahmedatums
# in diesem Album (Upload mit Ziel «Zyklus»: die Periode folgt aus dem Datum). Nur solche Einträge
# zieht follow_capture_date_change nach einer Datumskorrektur in die neue Periode nach.
AUTO_SOURCE_CAPTURE_DATE = "capture_date"


def add_items(
    db: Session,
    album: PhotoAlbum,
    file_ids: list[uuid.UUID],
    *,
    release: bool = False,
    auto_source: str | None = None,
    manual: bool = False,
) -> None:
    """Automatisches Einsortieren (release=False): faellt ein Foto in ein gerade geteiltes
    Album, wird es nur vorgemerkt (share_pending) und erst nach manueller Freigabe geteilt.
    release=True (manuelles Hinzufuegen nach Warnhinweis, bestaetigter Upload) teilt sofort und
    gibt dabei auch ein schon vorgemerktes Foto frei.

    auto_source markiert einen datumsabhaengigen Auto-Eintrag (AUTO_SOURCE_CAPTURE_DATE). Ein
    schon vorhandener Eintrag behaelt seine Herkunft - ausser bei manual=True (Hinzufuegen von
    Hand): dann wird er zur manuellen Zuordnung, die keine Datumskorrektur mehr verschiebt."""
    if not file_ids:
        return
    pending = not release and photo_album_share_service.is_album_shared(db, album.id)
    statement = insert(PhotoAlbumItem).values(
        [
            {"album_id": album.id, "file_id": file_id, "share_pending": pending, "auto_source": auto_source}
            for file_id in file_ids
        ]
    )
    if release or manual:
        set_: dict = {"share_pending": False} if release else {}
        if manual:
            set_["auto_source"] = None
        statement = statement.on_conflict_do_update(index_elements=[PhotoAlbumItem.album_id, PhotoAlbumItem.file_id], set_=set_)
    else:
        statement = statement.on_conflict_do_nothing()
    db.execute(statement)
    # Album-Standard (K5): Bilder im Album mindestens auf dessen Stufe heben (nie senken). Alben
    # eines Abgabe-Auftrags nicht: dort gilt die Stufe des Auftrags für seine Dateien ohnehin.
    # FOR SHARE: läuft nacheinander mit dem Hochstufen des Albums (Route sperrt FOR UPDATE)
    level = db.scalar(
        select(content_access.effective_level_expr(PhotoAlbum)).where(PhotoAlbum.id == album.id).with_for_update(read=True)
    )
    level = content_access.DEFAULT_LEVEL if level is None else int(level)
    if level > content_access.INTERNAL and album.submission_assignment_id is None:
        from app.services.file_classification import raise_files_to

        raise_files_to(db, tenant_id=album.tenant_id, file_public_ids=list(file_ids), level=level)


@dataclass
class AlbumWithStats:
    """album + on-the-fly stats/cover art for the Alben tab - see list_albums_with_stats.
    Never stored on PhotoAlbum itself: unlike is_best (which needs recompute_best_of's
    scoring logic), these are cheap aggregates that would just need invalidating on every
    upload/sync tick if cached, so they're always derived fresh instead."""

    album: PhotoAlbum
    photo_count: int
    best_of_count: int
    cover_thumbnail_urls: list[str] = field(default_factory=list)
    # Nur fuer den Besitzer: automatisch einsortierte, noch nicht freigegebene Fotos.
    pending_share_count: int = 0


def list_albums_with_stats(
    db: Session, file_service, tenant_id: int, *, readable_assignment_ids: set[int] | None = None, max_level: int | None = None,
) -> list[AlbumWithStats]:
    """Every album owned by this tenant, PLUS every "manual" album another tenant has shared
    with it (accepted photo_album_tenant_share - see photo_album_share_service.py), with
    item/best-of counts and up to 4 cover thumbnails (best-of items first, then newest) -
    backs the Alben tab's cards. Cover photos can belong to either participating tenant, so
    thumbnails are resolved per the file's OWNING tenant, not just `tenant_id`."""
    shared_album_ids = photo_album_share_service.accessible_album_ids_for_tenant(db, tenant_id)
    albums = list(
        db.scalars(
            select(PhotoAlbum)
            .where(or_(PhotoAlbum.tenant_id == tenant_id, PhotoAlbum.id.in_(shared_album_ids)) if shared_album_ids else PhotoAlbum.tenant_id == tenant_id)
            .order_by(PhotoAlbum.created_at.desc(), PhotoAlbum.id.desc())
        )
    )
    if readable_assignment_ids is not None:
        # Automatische Alben eines nicht lesbaren Abgabe-Auftrags verraten schon mit dem Namen
        # dessen Titel: ganz ausblenden.
        albums = [
            album for album in albums
            if album.submission_assignment_id is None or album.submission_assignment_id in readable_assignment_ids
        ]
    if max_level is not None:
        # Klassifizierung (K5): eigene Alben bis zur Clearance (Partner-Alben filtert schon
        # accessible_album_ids_for_tenant auf höchstens «intern»)
        albums = [
            album for album in albums
            if album.tenant_id != tenant_id or content_access.effective_level(album.classification, album.classification_min) <= max_level
        ]
    if not albums:
        return []
    album_ids = [album.id for album in albums]
    # Noch nicht freigegebene Fotos (share_pending) zaehlen nur in eigenen Alben mit - ein
    # Partner sieht sie weder in den Zahlen noch als Cover.
    # Papierkorb-Fotos zählen nicht mit (der Album-Eintrag bleibt für «Wiederherstellen»).
    # Schadware-Dateien zählen nicht mit (die Albumansicht blendet sie ebenfalls aus).
    item_visible = and_(
        or_(PhotoAlbumItem.share_pending.is_(False), PhotoAlbum.tenant_id == tenant_id),
        not_trashed_public_id(PhotoAlbumItem.file_id),
        StoredFile.scan_status.is_distinct_from("infected"),
    )
    if readable_assignment_ids is not None:
        # Reichweite «nur zugewiesene» (Phase 4/5): Abgabe-Fotos anderer Aufträge zählen weder
        # mit noch erscheinen sie als Cover.
        from app.services.context_visibility_service import abgabe_scope_clause

        item_visible = and_(item_visible, abgabe_scope_clause(StoredFile.id, readable_assignment_ids))
    # Klassifizierung (K5): Fotos über der Clearance zählen nicht und werden kein Cover; Fotos
    # eines Partners höchstens «intern»
    item_visible = and_(
        item_visible,
        or_(
            and_(StoredFile.tenant_id == tenant_id, content_access.stored_file_app_clause(StoredFile.id, max_level)),
            and_(StoredFile.tenant_id != tenant_id, content_access.stored_file_app_clause(StoredFile.id, content_access.INTERNAL)),
        ),
    )

    count_rows = db.execute(
        select(
            PhotoAlbumItem.album_id,
            func.count().label("photo_count"),
            func.count().filter(PhotoAlbumItem.is_best).label("best_of_count"),
            func.count().filter(PhotoAlbumItem.share_pending).label("pending_share_count"),
        )
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
        .outerjoin(StoredFile, StoredFile.public_id == PhotoAlbumItem.file_id)
        .where(PhotoAlbumItem.album_id.in_(album_ids), item_visible)
        .group_by(PhotoAlbumItem.album_id)
    ).all()
    counts_by_album = {row.album_id: row for row in count_rows}

    # file_id is StoredFile.public_id in practice for every origin (see
    # StoredFileRepository._files_overview_branches - all four branches label
    # StoredFile.public_id as "public_id"/FileOverviewItem.id, which is what add_items is
    # always called with), even though the column carries no FK (kept loose so a future
    # origin type isn't forced to mint a StoredFile row just to be albumable).
    ranked = (
        select(
            PhotoAlbumItem.album_id,
            PhotoAlbumItem.file_id,
            StoredFile.tenant_id,
            func.row_number()
            .over(
                partition_by=PhotoAlbumItem.album_id,
                order_by=[PhotoAlbumItem.is_best.desc(), StoredFile.created_at.desc()],
            )
            .label("rn"),
        )
        .select_from(PhotoAlbumItem)
        .join(StoredFile, StoredFile.public_id == PhotoAlbumItem.file_id)
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
        .where(PhotoAlbumItem.album_id.in_(album_ids), item_visible)
        .subquery()
    )
    cover_rows = db.execute(select(ranked.c.album_id, ranked.c.file_id, ranked.c.tenant_id).where(ranked.c.rn <= 4)).all()
    cover_ids_by_album: dict[uuid.UUID, list[uuid.UUID]] = {}
    cover_ids_by_owning_tenant: dict[int, list[uuid.UUID]] = {}
    for album_id, file_id, owning_tenant_id in cover_rows:
        cover_ids_by_album.setdefault(album_id, []).append(file_id)
        cover_ids_by_owning_tenant.setdefault(owning_tenant_id, []).append(file_id)

    # Resolved through file_service (not a hand-built /api/stored-files/.../thumbnail URL)
    # since a submission-upload image's thumbnail lives at a different URL shape - see
    # FileService._build_overview_item. Grouped by the file's OWNING tenant (not `tenant_id`,
    # the viewer) since a shared album's cover photos can belong to either participating
    # tenant - list_tenant_files is itself tenant-scoped, so each group needs its own call.
    thumbnail_by_id: dict[uuid.UUID, str] = {}
    for owning_tenant_id, ids in cover_ids_by_owning_tenant.items():
        for item in file_service.list_tenant_files(db, owning_tenant_id, file_ids=ids, limit=len(ids)):
            thumbnail_by_id[item.id] = item.thumbnail_url or item.content_url

    # Vormerkungen in einem nicht (mehr) geteilten Album sind bedeutungslos, siehe
    # photo_album_share_service.release_stale_pending.
    owned_with_pending = [
        album_id for album_id, row in counts_by_album.items() if row.pending_share_count and album_id not in shared_album_ids
    ]
    currently_shared = photo_album_share_service.shared_album_ids(db, owned_with_pending)

    results = []
    for album in albums:
        count_row = counts_by_album.get(album.id)
        cover_ids = cover_ids_by_album.get(album.id, [])
        results.append(
            AlbumWithStats(
                album=album,
                photo_count=count_row.photo_count if count_row else 0,
                best_of_count=count_row.best_of_count if count_row else 0,
                cover_thumbnail_urls=[thumbnail_by_id[i] for i in cover_ids if i in thumbnail_by_id],
                pending_share_count=count_row.pending_share_count if count_row and album.id in currently_shared else 0,
            )
        )
    return results


def set_best_override_everywhere(db: Session, file_service, tenant_id: int, file_id: uuid.UUID, override: str | None) -> int:
    """Best-of toggle from the unscoped "Alle Fotos" view (no single album in context) -
    is_best lives on PhotoAlbumItem, not on the photo itself, so this applies the override
    to every album (within this tenant) the photo belongs to. Returns the number of albums
    touched - 0 means the photo is in no album, which the route turns into a 422."""
    items = list(
        db.scalars(
            select(PhotoAlbumItem)
            .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
            .where(
                PhotoAlbum.tenant_id == tenant_id,
                PhotoAlbumItem.file_id == file_id,
                # Papierkorb-ID wie eine unbekannte: 0 Alben → 422
                not_trashed_public_id(PhotoAlbumItem.file_id),
            )
        )
    )
    albums: dict[uuid.UUID, PhotoAlbum] = {}
    for item in items:
        if item.album_id not in albums:
            albums[item.album_id] = db.get(PhotoAlbum, item.album_id)
    # Erst alle Alben sperren (feste Reihenfolge), dann die Einträge ändern: dieselbe Reihenfolge
    # Album -> Einträge wie recompute_best_of/set_best_override, sonst gegenseitiges Warten.
    for album_id in sorted(albums):
        _lock_album_for_best_of(db, albums[album_id])
    for item in items:
        item.best_override = override
    db.flush()
    for album in albums.values():
        recompute_best_of(db, file_service, album)
    return len(albums)


ALBUM_NAME_MAX_LENGTH = 120


def normalize_album_name(name: str) -> str:
    """Gemeinsame Regel für Anlegen und Umbenennen: 1-120 Zeichen nach dem Trimmen."""
    cleaned = name.strip()
    if not cleaned or len(cleaned) > ALBUM_NAME_MAX_LENGTH:
        raise ValueError("Albumname muss zwischen 1 und 120 Zeichen lang sein")
    return cleaned


def rename_album(db: Session, album: PhotoAlbum, name: str) -> PhotoAlbum:
    """Umbenennen ist für alle Albumarten erlaubt: automatische Alben bekommen ihren Namen nur
    beim Anlegen (get_or_create_*), ein neuer Name bleibt also erhalten. Der Aufrufer committet."""
    album.name = normalize_album_name(name)
    db.flush()
    return album


def delete_album(db: Session, album: PhotoAlbum) -> None:
    """Löscht nur das Album: Album-Einträge, Freigaben an Partner und Album-Links hängen per
    ON DELETE CASCADE daran, die Fotos selbst bleiben unverändert erhalten. Nur manuelle Alben -
    automatische (Zyklus/Abgabe) würden beim nächsten Upload ohnehin neu entstehen."""
    if album.kind != "manual":
        raise ValueError("Automatisch erstellte Alben können nicht gelöscht werden")
    db.delete(album)
    db.flush()


def remove_items(db: Session, album: PhotoAlbum, file_ids: list[uuid.UUID]) -> int:
    """Nimmt Fotos aus einem Album heraus, ohne sie zu löschen. Rückgabe: Anzahl entfernter Einträge."""
    if not file_ids:
        return 0
    result = db.execute(
        delete(PhotoAlbumItem).where(
            PhotoAlbumItem.album_id == album.id,
            PhotoAlbumItem.file_id.in_(file_ids),
            # Einträge von Papierkorb-Dateien bleiben (Wiederherstellen bringt sie zurück)
            not_trashed_public_id(PhotoAlbumItem.file_id),
        )
    )
    db.flush()
    return result.rowcount or 0


def album_item_ids(db: Session, album: PhotoAlbum, file_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not file_ids:
        return set()
    return set(
        db.scalars(
            select(PhotoAlbumItem.file_id).where(
                PhotoAlbumItem.album_id == album.id,
                PhotoAlbumItem.file_id.in_(file_ids),
                not_trashed_public_id(PhotoAlbumItem.file_id),  # Papierkorb wie unbekannt (404)
            )
        )
    )


def drop_items_for_files(db: Session, file_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Removes every PhotoAlbumItem row for the given files - photo_album_item.file_id has
    no FK constraint, so deleting a StoredFile leaves these orphaned unless a caller cleans
    them up explicitly (mirrors the exact pattern sync_submission_uploads already uses for
    files removed upstream). Returns the set of album ids that lost at least one item, so
    the caller can recompute_best_of on each afterward."""
    if not file_ids:
        return set()
    touched_album_ids = set(db.scalars(select(PhotoAlbumItem.album_id).where(PhotoAlbumItem.file_id.in_(file_ids))))
    db.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.file_id.in_(file_ids)))
    db.flush()
    return touched_album_ids


# Namensraum für pg_advisory_xact_lock(ns, tenant_id): Anlegen eines Auto-Albums. Upload-Ingest,
# Datumskorrektur und die Sammelaktion «Zuordnen» (1.12) können dasselbe Album gleichzeitig
# anlegen wollen; ohne Sperre scheitert der zweite an uq_photo_album_* (500).


def _find_or_lock(db: Session, tenant_id: int, statement) -> PhotoAlbum | None:
    """Vorhandenes Album; sonst Sperre bis zum Commit nehmen und erneut suchen (ein paralleler
    Aufruf kann es inzwischen angelegt haben)."""
    album = db.scalar(statement)
    if album is not None:
        return album
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": AUTO_ALBUM_LOCK_NAMESPACE, "tenant_id": tenant_id})
    return db.scalar(statement)


def get_or_create_cycle_album(db: Session, *, tenant_id: int, cycle_config: CycleConfig, cycle_year: int) -> PhotoAlbum:
    album = _find_or_lock(
        db,
        tenant_id,
        select(PhotoAlbum).where(
            PhotoAlbum.tenant_id == tenant_id,
            PhotoAlbum.kind == "cycle",
            PhotoAlbum.cycle_config_id == cycle_config.id,
            PhotoAlbum.cycle_year == cycle_year,
        ),
    )
    if album is not None:
        return album
    album = PhotoAlbum(
        tenant_id=tenant_id,
        name=format_cycle_name(cycle_config.name_pattern, cycle_year),
        kind="cycle",
        cycle_config_id=cycle_config.id,
        cycle_year=cycle_year,
    )
    db.add(album)
    db.flush()
    return album


def get_or_create_submission_album(db: Session, *, tenant_id: int, assignment: SubmissionAssignment) -> PhotoAlbum:
    album = _find_or_lock(
        db,
        tenant_id,
        select(PhotoAlbum).where(
            PhotoAlbum.tenant_id == tenant_id,
            PhotoAlbum.kind == "submission",
            PhotoAlbum.submission_assignment_id == assignment.id,
        ),
    )
    if album is not None:
        return album
    # Automatisches Album eines Auftrags trägt dessen Stufe (K5, file_classification.change_assignment)
    album = PhotoAlbum(
        tenant_id=tenant_id, name=assignment.title, kind="submission", submission_assignment_id=assignment.id,
        classification=int(assignment.classification),
    )
    db.add(album)
    db.flush()
    return album


def get_or_create_submission_element_album(
    db: Session, *, tenant_id: int, assignment: SubmissionAssignment, element_ref: str, element_label: str
) -> PhotoAlbum:
    album = _find_or_lock(
        db,
        tenant_id,
        select(PhotoAlbum).where(
            PhotoAlbum.tenant_id == tenant_id,
            PhotoAlbum.kind == "submission_element",
            PhotoAlbum.submission_assignment_id == assignment.id,
            PhotoAlbum.submission_element_ref == element_ref,
        ),
    )
    if album is not None:
        return album
    album = PhotoAlbum(
        tenant_id=tenant_id,
        name=f"{assignment.title} – {element_label}",
        kind="submission_element",
        submission_assignment_id=assignment.id,
        submission_element_ref=element_ref,
        classification=int(assignment.classification),
    )
    db.add(album)
    db.flush()
    return album


def cycle_albums_for_event(db: Session, *, tenant_id: int, event_id: int) -> list[PhotoAlbum]:
    """An event can belong to more than one Zyklus (e.g. shared across age groups) - every
    EventCycle row for it gets its own period album."""
    rows = db.execute(
        select(EventCycle.cycle_config_id, EventCycle.cycle_year).where(EventCycle.event_id == event_id)
    ).all()
    albums = []
    for cycle_config_id, cycle_year in rows:
        cycle_config = db.get(CycleConfig, cycle_config_id)
        if cycle_config is None:
            continue
        albums.append(get_or_create_cycle_album(db, tenant_id=tenant_id, cycle_config=cycle_config, cycle_year=cycle_year))
    return albums


def existing_upload_target_albums(
    db: Session,
    *,
    tenant_id: int,
    event_id: int | None = None,
    assignment_id: int | None = None,
    element_ref: str | None = None,
    cycle_config_id: int | None = None,
) -> list[PhotoAlbum]:
    """Die schon existierenden Auto-Alben, in die ein Galerie-Upload mit diesem Bezug fallen
    wuerde (gleiche Zuordnung wie assign_uploaded_files, aber ohne Alben anzulegen - ein
    noch nicht existierendes Album kann nicht geteilt sein). Beim Zyklus-Bezug haengt die
    Periode vom Aufnahmedatum ab, daher zaehlen dort alle Perioden-Alben des Zyklus."""
    conditions = []
    if assignment_id is not None and element_ref is not None:
        conditions.append(and_(PhotoAlbum.kind == "submission", PhotoAlbum.submission_assignment_id == assignment_id))
        conditions.append(
            and_(
                PhotoAlbum.kind == "submission_element",
                PhotoAlbum.submission_assignment_id == assignment_id,
                PhotoAlbum.submission_element_ref == element_ref,
            )
        )
    if event_id is not None:
        for cycle_id, cycle_year in db.execute(
            select(EventCycle.cycle_config_id, EventCycle.cycle_year).where(EventCycle.event_id == event_id)
        ).all():
            conditions.append(
                and_(PhotoAlbum.kind == "cycle", PhotoAlbum.cycle_config_id == cycle_id, PhotoAlbum.cycle_year == cycle_year)
            )
    elif cycle_config_id is not None:
        conditions.append(and_(PhotoAlbum.kind == "cycle", PhotoAlbum.cycle_config_id == cycle_config_id))
    if not conditions:
        return []
    return list(db.scalars(select(PhotoAlbum).where(PhotoAlbum.tenant_id == tenant_id, or_(*conditions)).order_by(PhotoAlbum.name)))


def cycle_album_for_date(db: Session, *, tenant_id: int, cycle_config: CycleConfig, on_date: date) -> PhotoAlbum:
    cycle_year = get_cycle_year(on_date, cycle_config.reset_month, cycle_config.reset_day)
    return get_or_create_cycle_album(db, tenant_id=tenant_id, cycle_config=cycle_config, cycle_year=cycle_year)


def assign_uploaded_files(
    db: Session,
    file_service,
    *,
    tenant_id: int,
    stored_file_public_ids: list[uuid.UUID],
    event_id: int | None = None,
    assignment: SubmissionAssignment | None = None,
    element_ref: str | None = None,
    element_label: str | None = None,
    cycle_config: CycleConfig | None = None,
    fallback_date: date | None = None,
    release_shared: bool = False,
) -> None:
    """Files a freshly-uploaded batch into its target album(s) and recomputes best-of on
    each one touched. Exactly one of (assignment+element_ref), event_id or cycle_config is
    expected from a single upload's target picker - but event_id is also passed alongside
    assignment+element_ref when that element itself resolves to a Termin, so the files land
    in the Zyklus album too, not just the Abgabe-Element one. release_shared: die Freigabe
    fuer geteilte Ziel-Alben wurde beim Upload schon bestaetigt (siehe add_items)."""
    if not stored_file_public_ids:
        return
    touched: dict[uuid.UUID, PhotoAlbum] = {}

    if assignment is not None and element_ref is not None:
        element_album = get_or_create_submission_element_album(
            db, tenant_id=tenant_id, assignment=assignment, element_ref=element_ref, element_label=element_label or element_ref
        )
        add_items(db, element_album, stored_file_public_ids, release=release_shared)
        touched[element_album.id] = element_album

        submission_album = get_or_create_submission_album(db, tenant_id=tenant_id, assignment=assignment)
        add_items(db, submission_album, stored_file_public_ids, release=release_shared)
        touched[submission_album.id] = submission_album

    if event_id is not None:
        for album in cycle_albums_for_event(db, tenant_id=tenant_id, event_id=event_id):
            add_items(db, album, stored_file_public_ids, release=release_shared)
            touched[album.id] = album
    elif cycle_config is not None:
        from app.services.event_service import swiss_today  # verzögert: event_service zieht viele Services nach

        album = cycle_album_for_date(db, tenant_id=tenant_id, cycle_config=cycle_config, on_date=fallback_date or swiss_today())
        # Die Periode folgt hier aus dem Aufnahmedatum - als solche markiert, damit eine spätere
        # Datumskorrektur das Foto in die richtige Periode nachzieht (follow_capture_date_change).
        add_items(db, album, stored_file_public_ids, release=release_shared, auto_source=AUTO_SOURCE_CAPTURE_DATE)
        touched[album.id] = album

    db.commit()
    for album in touched.values():
        recompute_best_of(db, file_service, album)


def follow_capture_date_change(db: Session, *, tenant_id: int, stored_files: list[StoredFile]) -> set[uuid.UUID]:
    """Zieht automatische, datumsabhängige Albumzuordnungen nach einer Datumskorrektur nach
    (einzeln, Mehrfachauswahl, Verschieben, Zurücksetzen, Schätzdatum - User-Entscheid
    «Nachziehen», 1.5.1).

    Datumsabhängig ist heute genau ein Fall: ein Upload mit Ziel «Zyklus» landet im
    Perioden-Album, das sein Aufnahmedatum ergibt (assign_uploaded_files, auto_source
    capture_date). Fällt das Foto nach der Korrektur in eine andere Periode, wandert der Eintrag
    aus dem alten in das neue Perioden-Album (bei Bedarf angelegt; in einem geteilten Album wie
    jedes automatische Einsortieren nur vorgemerkt). Nie angefasst werden manuelle Zuordnungen
    (auto_source NULL: von Hand hinzugefügt, Altbestand vor 0218), Abgabe-Alben und die
    Zyklus-Alben eines bewusst gewählten Termins - die hängen nicht am Datum. Die Termin-Zuordnung
    selbst (GalleryImage.event_id) zieht photo_event_link_service nach; auf diesem Weg kommt ein
    Foto in kein Album.

    Nur die übergebenen Fotos, eine Abfrage für alle; Mandant gebunden. Committet nicht.
    Rückgabe: die geänderten Album-IDs - der Aufrufer berechnet nach dem Commit die Bestenauswahl
    neu (recompute_best_of_for_albums)."""
    if not stored_files:
        return set()
    by_public_id = {stored_file.public_id: stored_file for stored_file in stored_files if stored_file.tenant_id == tenant_id}
    if not by_public_id:
        return set()
    rows = db.execute(
        select(PhotoAlbumItem.album_id, PhotoAlbumItem.file_id, PhotoAlbum.cycle_config_id, PhotoAlbum.cycle_year)
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
        .where(
            PhotoAlbum.tenant_id == tenant_id,
            PhotoAlbum.kind == "cycle",
            PhotoAlbumItem.auto_source == AUTO_SOURCE_CAPTURE_DATE,
            PhotoAlbumItem.file_id.in_(list(by_public_id)),
        )
    ).all()
    if not rows:
        return set()
    configs = {
        config.id: config
        for config in db.scalars(
            select(CycleConfig).where(CycleConfig.tenant_id == tenant_id, CycleConfig.id.in_({row.cycle_config_id for row in rows}))
        )
    }
    touched: set[uuid.UUID] = set()
    moves: dict[tuple[int, int], list[uuid.UUID]] = {}
    for row in rows:
        config = configs.get(row.cycle_config_id)
        if config is None:
            continue
        # Gleiche Datumsquelle wie beim Upload (EXIF, sonst Schätzung, sonst Uploadtag) - nur
        # mit der Korrektur davor.
        new_year = get_cycle_year(effective_capture_date(by_public_id[row.file_id]), config.reset_month, config.reset_day)
        if new_year == row.cycle_year:
            continue
        db.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.album_id == row.album_id, PhotoAlbumItem.file_id == row.file_id))
        moves.setdefault((config.id, new_year), []).append(row.file_id)
        touched.add(row.album_id)
    for (config_id, cycle_year), file_ids in moves.items():
        target = get_or_create_cycle_album(db, tenant_id=tenant_id, cycle_config=configs[config_id], cycle_year=cycle_year)
        add_items(db, target, file_ids, auto_source=AUTO_SOURCE_CAPTURE_DATE)
        touched.add(target.id)
    db.flush()
    return touched


def remove_from_previous_element(
    db: Session, *, tenant_id: int, moves: dict[tuple[int, str], list[uuid.UUID]], new_assignment_id: int,
) -> set[uuid.UUID]:
    """«Zuordnen» Abgabe-Element → anderes Abgabe-Element verschiebt (Nutzer-Entscheid 03.12.2026):
    die Fotos verlassen das automatische Album des bisherigen Elements und - wenn es eine andere
    Abgabe war - das Abgabe-Album der bisherigen Abgabe. Manuelle Alben, Zyklus-Alben und Alben
    anderer Elemente bleiben. ``moves``: (bisherige Abgabe, bisheriges Element) → Dateien.
    Rückgabe: geänderte Album-IDs (Bestenauswahl neu berechnen). Committet nicht."""
    touched: set[uuid.UUID] = set()
    for (assignment_id, element_ref), file_ids in moves.items():
        conditions = [and_(
            PhotoAlbum.kind == "submission_element", PhotoAlbum.submission_assignment_id == assignment_id,
            PhotoAlbum.submission_element_ref == element_ref,
        )]
        if assignment_id != new_assignment_id:
            conditions.append(and_(PhotoAlbum.kind == "submission", PhotoAlbum.submission_assignment_id == assignment_id))
        for album in db.scalars(select(PhotoAlbum).where(PhotoAlbum.tenant_id == tenant_id, or_(*conditions))):
            if remove_items(db, album, file_ids):
                touched.add(album.id)
    return touched


def remove_from_other_cycle_periods(
    db: Session, *, tenant_id: int, file_ids: list[uuid.UUID], keep_album_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """«Zuordnen» zu einem Zyklus verschiebt: datumsabhängige Einträge (auto_source capture_date,
    also aus einer früheren Zyklus-Zuordnung) in anderen Perioden-Alben fallen weg. Zyklus-Alben
    eines Termins (ohne auto_source), manuelle und Abgabe-Alben bleiben. Committet nicht."""
    if not file_ids:
        return set()
    rows = db.execute(
        select(PhotoAlbumItem.album_id, PhotoAlbumItem.file_id)
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
        .where(
            PhotoAlbum.tenant_id == tenant_id, PhotoAlbum.kind == "cycle",
            PhotoAlbumItem.auto_source == AUTO_SOURCE_CAPTURE_DATE, PhotoAlbumItem.file_id.in_(file_ids),
            PhotoAlbumItem.album_id.notin_(list(keep_album_ids)) if keep_album_ids else true(),
        )
    ).all()
    touched: set[uuid.UUID] = set()
    for row in rows:
        db.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.album_id == row.album_id, PhotoAlbumItem.file_id == row.file_id))
        touched.add(row.album_id)
    db.flush()
    return touched


def recompute_best_of_for_albums(db: Session, file_service, album_ids: set[uuid.UUID]) -> None:
    """Bestenauswahl der von follow_capture_date_change geänderten Alben neu berechnen
    (committet je Album, deshalb erst nach dem Commit der Korrektur aufrufen)."""
    for album_id in sorted(album_ids):
        album = db.get(PhotoAlbum, album_id)
        if album is not None:
            recompute_best_of(db, file_service, album)


def sync_submission_uploads(db: Session, file_service) -> None:
    """Periodic counterpart to assign_uploaded_files() for the abgabebox submission-upload
    path - see the module docstring for why this can't run inline in that request. Scans
    only clean, image submission_upload_file rows not yet reflected in albums
    (album_synced_at IS NULL) each tick, rather than every such row that ever existed
    (audit fix, 2026-09-17 - the unbounded scan cost used to grow with the tenant's total
    historical submission-photo volume, forever, even on a tick with zero new uploads).
    Adding an already-present file_id to an album is a no-op (add_items is ON CONFLICT DO
    NOTHING) and album_synced_at is stamped on every row this tick actually looked at
    (success or not - see the docstring on the UPDATE below), so a row is never
    re-processed once handled. Also drops files from every album (and any best-of star
    they held) once they're soft-deleted (delete_comment set) from their submission."""
    rows = db.execute(
        select(
            SubmissionUploadFile.id,
            StoredFile.public_id,
            StoredFile.tenant_id,
            SubmissionUpload.assignment_id,
            SubmissionUpload.event_id,
            SubmissionUpload.list_entry_id,
            SubmissionUpload.manual_element_id,
            SubmissionUploadFile.delete_comment,
        )
        .select_from(SubmissionUploadFile)
        .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
        .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
        .where(
            StoredFile.mime_type.like("image/%"),
            StoredFile.scan_status == "clean",
            SubmissionUploadFile.album_synced_at.is_(None),
        )
    ).all()
    if not rows:
        return

    processed_ids: list[int] = [row.id for row in rows]
    active_by_target: dict[tuple[int, int, int | None, int | None, int | None], list[uuid.UUID]] = {}
    removed_ids: set[uuid.UUID] = set()
    assignment_ids: set[int] = set()
    event_ids: set[int] = set()
    list_entry_ids: set[int] = set()
    for _row_id, public_id, tenant_id, assignment_id, event_id, list_entry_id, manual_element_id, delete_comment in rows:
        if delete_comment is not None:
            removed_ids.add(public_id)
            continue
        key = (tenant_id, assignment_id, event_id, list_entry_id, manual_element_id)
        active_by_target.setdefault(key, []).append(public_id)
        assignment_ids.add(assignment_id)
        if event_id is not None:
            event_ids.add(event_id)
        if list_entry_id is not None:
            list_entry_ids.add(list_entry_id)

    assignments = {a.id: a for a in db.scalars(select(SubmissionAssignment).where(SubmissionAssignment.id.in_(assignment_ids)))} if assignment_ids else {}
    events = {e.id: e for e in db.scalars(select(Event).where(Event.id.in_(event_ids)))} if event_ids else {}
    list_entries = {e.id: e for e in db.scalars(select(ListEntry).where(ListEntry.id.in_(list_entry_ids)))} if list_entry_ids else {}

    submission_service = SubmissionService()
    # (event_id, list_entry_id, manual_element_id) -> (element_ref, Bezeichnung) je Abgabe
    labels_by_assignment: dict[int, dict[tuple[int | None, int | None, int | None], tuple[str, str]]] = {}

    touched: dict[uuid.UUID, PhotoAlbum] = {}
    for (tenant_id, assignment_id, event_id, list_entry_id, manual_element_id), file_ids in active_by_target.items():
        assignment = assignments.get(assignment_id)
        if assignment is None:
            continue
        event = events.get(event_id) if event_id is not None else None
        list_entry = list_entries.get(list_entry_id) if list_entry_id is not None else None

        element_ref = _element_ref(
            event_public_id=event.public_id if event is not None else None,
            list_entry_public_id=list_entry.public_id if list_entry is not None else None,
        )
        if assignment_id not in labels_by_assignment:
            raw_elements = submission_service._resolve_raw_elements(db, assignment)
            labels_by_assignment[assignment_id] = {raw_element_key(r): (raw_element_ref(r), r["label"]) for r in raw_elements}
        known = labels_by_assignment[assignment_id].get((event_id, list_entry_id, manual_element_id))
        if known is not None:
            element_ref = known[0]
        elif manual_element_id is not None:
            continue  # Element inzwischen entfernt
        element_label = known[1] if known is not None else element_ref

        submission_album = get_or_create_submission_album(db, tenant_id=tenant_id, assignment=assignment)
        add_items(db, submission_album, file_ids)
        touched[submission_album.id] = submission_album

        element_album = get_or_create_submission_element_album(
            db, tenant_id=tenant_id, assignment=assignment, element_ref=element_ref, element_label=element_label
        )
        add_items(db, element_album, file_ids)
        touched[element_album.id] = element_album

        if event_id is not None:
            for album in cycle_albums_for_event(db, tenant_id=tenant_id, event_id=event_id):
                add_items(db, album, file_ids)
                touched[album.id] = album

    db.flush()

    if removed_ids:
        removed_album_ids = set(db.scalars(select(PhotoAlbumItem.album_id).where(PhotoAlbumItem.file_id.in_(removed_ids))))
        db.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.file_id.in_(removed_ids)))
        db.flush()
        for album_id in removed_album_ids:
            album = db.get(PhotoAlbum, album_id)
            if album is not None:
                touched[album.id] = album

    # Stamp every row this tick looked at as synced, whether it landed in an album, was
    # removed, or (an assignment missing from `assignments`, e.g. deleted mid-flight) was
    # silently skipped by the `continue` above - an unstampable row would otherwise be
    # re-selected and re-attempted forever, defeating the point of the album_synced_at
    # filter. Safe to do even for a row whose write didn't happen yet: add_items/delete
    # above are flushed (not committed) in the same transaction as this UPDATE, and
    # everything commits together right after.
    db.execute(
        update(SubmissionUploadFile).where(SubmissionUploadFile.id.in_(processed_ids)).values(album_synced_at=func.now())
    )

    db.commit()
    for album in touched.values():
        recompute_best_of(db, file_service, album)
