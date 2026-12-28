from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import date, datetime, time
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from app.schemas.documents import DocumentSummary
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.schemas.photo_places import PhotoPlaceRead

FileOverviewSource = Literal["protocol_image", "submission_upload", "gallery_upload", "protocol_export"]

PhotoAlbumKind = Literal["manual", "cycle", "submission", "submission_element"]

DateSource = Literal["corrected", "display", "exif", "estimated", "upload", "context"]

# Obergrenze der Mehrfachaktion «Aufnahmedatum ändern» (POST /files/bulk-capture-date).
MAX_CAPTURE_DATE_BULK = 500

# Ergebnis je Datei eines Uploads bzw. Vorab-Abgleichs (siehe UPLOAD_DUPLICATES.md).
UploadFileStatus = Literal["uploaded", "skipped", "metadata_updated", "failed"]
PrecheckStatus = Literal["upload_required", "already_exists", "metadata_updated", "fallback_required"]
# live_video (1.12): ein Live-Video wurde an ein vorhandenes Foto gehängt (erneuter Upload)
MetadataField = Literal["taken_at", "gps", "camera", "dimensions", "orientation", "estimated_taken_on", "live_video"]


class FileAlbumRef(BaseModel):
    """One album a photo belongs to - the unscoped GET /files listing's per-item context
    for the Fotos page's date-group headers and the photo detail viewer's "Bezug" field
    (see FileService.attach_album_context)."""

    id: uuid.UUID
    name: str
    kind: PhotoAlbumKind
    is_best: bool


class PhotoTimelineDay(BaseModel):
    """Anzahl Fotos eines Tages (group_date) - Grundlage für Zeitstrahl und Höhen der Galerie."""

    date: date
    count: int


class FileOverviewItem(BaseModel):
    id: uuid.UUID
    original_name: str
    mime_type: str | None
    file_size_bytes: int | None
    created_at: datetime
    source: FileOverviewSource
    is_image: bool
    content_url: str
    thumbnail_url: str | None
    tags_url: str
    metadata_url: str
    ref_label: str
    ref_date: date | None
    # End date of the linked Termin's range (Event.event_end_date) - None for a single-day
    # Termin or when there's no linked Termin at all. Together with ref_date and group_date,
    # lets the Fotos gallery label a multi-day Termin's date sections "Termin, Tag 1",
    # "Termin, Tag 2", ... (see grouping.ts's groupContextLabel).
    ref_end_date: date | None = None
    ref_href: str | None
    # Abgabe-Uploads: das Element der Abgabe, aus dem die Datei stammt (Termin samt Datum bzw.
    # Listeneintrag) - der Bezug (ref_label) ist die Abgabe selbst.
    element_label: str | None = None
    element_date: date | None = None
    # User-assigned tags (editable, see PATCH .../tags) - does not include origin_tag below.
    tags: list[str]
    # Auto-derived, non-editable "where did this come from" tag (e.g. "Protokoll 5/2026 –
    # Bilder", "Abgabe: Sommerlager Fotos"), see StoredFileRepository.
    # Filterable together with `tags` via the /files?tags= query param.
    origin_tag: str
    # Photo-culling Phase 1 (see photo_quality.py) - None for non-images and for images
    # uploaded before this scoring existed.
    sharpness_score: float | None
    exposure_score: float | None
    # Phase 3 (see PhotoAnalysisJobCreate below) - None until this file has been through
    # the worker (or it has no detected face).
    face_quality_score: float | None
    # Set once the worker has processed this file, regardless of whether a face was found -
    # the only reliable "analyzed" marker, since face_quality_score alone is also None when
    # analysis simply hasn't run yet.
    face_analyzed_at: datetime | None = None
    # Original pixel dimensions (see StoredFile.width/height) - lets the Fotos gallery's
    # masonry grid reserve each tile's correct aspect-ratio box before the thumbnail has
    # loaded. None for non-images and for images uploaded before this column existed whose
    # thumbnail hasn't been regenerated since.
    width: int | None = None
    height: int | None = None
    # Virenprüfung: "pending" (wird geprüft), "clean", "error" (gesperrt) - die Fotos-Kacheln
    # zeigen damit ein Badge statt eines kaputten Vorschaubilds (Audit Dateien/Fotos).
    scan_status: str = "clean"
    # Markierung «Geteilt» (1.15, K4): ein aktiver geteilter Link zeigt diese Datei gerade
    shared_by_link: bool = False
    # Klassifizierung (1.16, K5): wirksame Stufe (0 öffentlich, 1 intern, 2 vertraulich) - eigene
    # Stufe und die des Abgabe-Auftrags. classification_context: None = änderbar, "protocol"/"export"
    # = folgt dem Protokoll bzw. Export (file_classification.context_of)
    classification: int = 1
    classification_context: str | None = None
    # The photo's logical date for the Fotos page's date-group headers - protocol/word-
    # import date, else the central capture-date priority (capture_date.py): real EXIF date,
    # estimated date, upload date.
    group_date: date | None = None
    # Woher group_date stammt: "corrected" (vom Benutzer korrigiert), "display" (Anzeigedatum vom
    # Termin einer Abgabe, 1.19 B++), "exif" (echtes
    # Aufnahmedatum), "estimated" (geschaetzt),
    # "upload" (Fallback Uploaddatum) oder "context" (Protokolldatum). Steuert
    # die dezente Kennzeichnung in der Galerie.
    date_source: DateSource = "upload"
    exif_taken_at: datetime | None = None
    estimated_taken_on: date | None = None
    capture_corrected_at: datetime | None = None
    # Short context label for that date group's header (protocol title + block title, word-
    # import display name, submission assignment title, or event title) - None when there's
    # nothing more specific than the plain upload date (e.g. an event-less gallery upload).
    context_label: str | None = None
    # Live Photo: content URL of the short MP4 the Fotos grid plays on hover - None for every
    # ordinary photo (see apple_media.py).
    live_video_url: str | None = None
    # Logisches Dokument hinter diesem Eintrag (PDF-Ansicht, Verarbeitungsstatus, Versionen) -
    # None für Bilder, ZIPs und andere Nicht-Dokumente (siehe app/services/documents/formats.py).
    document: DocumentSummary | None = None
    # Dokument ohne Dokumentebene, das sie noch bekommt (Bestand, document_sync-Backfill): die
    # Oberfläche zeigt «PDF-Ansicht wird erstellt» statt «Keine PDF-Ansicht» (1.19).
    document_pending: bool = False
    # Every album this file belongs to (unscoped GET /files only - see
    # FileService.attach_album_context; empty when the file is in no album).
    albums: list[FileAlbumRef] = []
    # Best-of ("Stern") state. When GET /files was called with album_id, this is that
    # album's state; otherwise it's "best-of in at least one album" (None if the file is in
    # no album at all - see files.py's list_files and FileService.attach_album_context).
    is_best: bool | None = None
    # Nur mit album_id und nur fuer den Besitzer des Albums: automatisch einsortiert, aber noch
    # nicht fuer die Partner freigegeben (siehe photo_album_share_service).
    share_pending: bool = False
    # Foto-Standorte (0260): Ortsname für Fotos des eigenen Mandanten, nie für Partnerfotos
    place: PhotoPlaceRead | None = None
    # Videos (0337, services/video_service.py): Galerie-Medium neben dem Foto - is_image bleibt
    # für Videos false. playback_url ist die für die Person abspielbare Fassung (None = nur
    # Download), poster_url das grosse Standbild, preview_url die stumme Hover-Vorschau.
    media_kind: Literal["image", "video"] | None = None
    is_video: bool = False
    duration_ms: int | None = None
    video_state: Literal["pending", "processing", "ready", "failed", "blocked"] | None = None
    video_error: str | None = None
    video_playback_mode: Literal["original", "remux", "transcode", "none"] | None = None
    playback_url: str | None = None
    poster_url: str | None = None
    preview_url: str | None = None


class SimilarityGroup(BaseModel):
    """Photo-culling Phase 2 (see photo_similarity.py). `images` is sorted best-first;
    `best_id` is a convenience duplicate of `images[0].id` for a frontend that only wants
    to pre-select/highlight one image per group without re-deriving "first"."""

    best_id: uuid.UUID
    images: list[FileOverviewItem]


class SimilarityGroupList(BaseModel):
    """Abruf der vorberechneten Gruppen (FileService.list_similarity_groups). `pending`: der
    Hintergrundjob hat für diesen Mandanten noch nichts berechnet; `too_many`: mehr Bilder als
    MAX_BACKGROUND_GROUPING_IMAGES. `computed_at` ist der Stand der Berechnung - neue Fotos
    erscheinen nach dem nächsten Lauf, gelöschte fallen sofort heraus."""

    status: Literal["ready", "pending", "too_many"]
    computed_at: datetime | None = None
    groups: list[SimilarityGroup]


class StoredFileTagsUpdate(BaseModel):
    tags: list[str]


# Anzeigename einer Datei (Datei-Detail «Umbenennen»). Nur der Name in der Oberfläche und beim
# Herunterladen - der Speicherpfad wird nie aus diesem Wert gebaut.
MAX_STORED_FILE_NAME_LENGTH = 200
_FILE_NAME_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f/\\]")


class StoredFileRename(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_STORED_FILE_NAME_LENGTH)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        value = value.strip()
        if not value or value in {".", ".."}:
            raise ValueError("Name darf nicht leer sein")
        # Steuerzeichen (inkl. NUL) und Pfadtrenner: der Name landet im Content-Disposition-Header
        # und in ZIP-Exporten.
        # Auch Unicode-Steuer- und Formatzeichen (C1, Bidi-Override wie U+202E, Zeilen-/Absatz-
        # trenner): sonst liesse sich die Anzeige fälschen («rechnung\u202efdp.jpg»).
        if _FILE_NAME_FORBIDDEN.search(value) or any(
            unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in value
        ):
            raise ValueError("Name enthält ungültige Zeichen")
        return value


class StoredFileRenameResult(BaseModel):
    original_name: str


class GalleryUploadJobRead(BaseModel):
    """Lightweight shape for the tenant-wide active-jobs listing the "Bilder hochladen"
    status bar polls (GET /files/gallery-upload-jobs) - no per-file detail, just enough to
    render a progress bar and know when to fetch the full GalleryUploadJobDetail."""

    id: uuid.UUID
    status: Literal["queued", "running", "done", "failed"]
    # None until a ZIP has been opened and its matching entries counted (see
    # FileService.process_pending_gallery_upload_jobs) - a batch of individually-selected images
    # knows this immediately.
    total_files: int | None
    processed_files: int
    imported_count: int
    error_count: int
    created_at: datetime
    # Vorgang im Upload-Verlauf (0250), für «Bearbeiten» nach dem Upload
    upload_job_id: uuid.UUID | None = None
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None


UploadFailureCode = Literal[
    "too_large", "unsupported_format", "scan_failed", "infected", "quota_exceeded", "heic_unreadable", "rule_violation",
    # Parser-Dienst nicht erreichbar (1.14, C-06): HEIC kann nicht umgewandelt werden, später erneut
    "processing_unavailable",
]
# Hinweis zu einer gespeicherten Datei: Vorschau folgt (Parser-Dienst war nicht erreichbar, 1.14)
UploadNotice = Literal["preview_pending"]


class UploadFileResult(BaseModel):
    """Ergebnis einer einzelnen Datei: hochgeladen, übersprungen (exaktes Duplikat, nichts zu
    tun), übersprungen mit ergänzten Metadaten oder fehlgeschlagen. `applied` nennt nur
    tatsächlich gespeicherte Ergänzungen."""

    name: str
    status: UploadFileStatus
    file_id: uuid.UUID | None = None
    applied: list[MetadataField] = []
    conflicts: list[MetadataField] = []
    message: str | None = None
    # Maschinenlesbarer Grund eines Fehlschlags (IMGMETA-012) - das Frontend übersetzt ihn;
    # `message` bleibt deutscher Text für ältere Clients und unbekannte Codes.
    code: UploadFailureCode | None = None
    params: dict[str, int | str] = {}
    notice: UploadNotice | None = None


class GalleryUploadJobDetail(GalleryUploadJobRead):
    """Full result, fetched once a job has left the active listing (GET
    /files/gallery-upload-jobs/{id}) - same (items, errors) shape the old synchronous
    GalleryUploadResult response had, just arriving later."""

    imported_items: list[FileOverviewItem]
    errors: list[str]
    file_results: list[UploadFileResult] = []


class DocumentUploadResult(BaseModel):
    """POST /files/document-uploads response: what got saved plus per-file problems (too
    large, unsupported format, infected, ...) - partial success, like GalleryUploadJobDetail."""

    items: list[FileOverviewItem]
    errors: list[str]
    file_results: list[UploadFileResult] = []
    upload_job_id: uuid.UUID | None = None


class ClientGpsMetadata(BaseModel):
    """GPS aus der Browser-Analyse - WGS84-Dezimalgrad, Süd/West negativ. Bereichsprüfung
    hier, Plausibilitätsprüfung (z. B. 0/0) in image_metadata_service."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    altitude_m: float | None = None
    direction_deg: float | None = None
    accuracy_m: float | None = None
    timestamp: datetime | None = None


class ClientImageMetadata(BaseModel):
    """Im Browser extrahierte Metadaten - nicht vertrauenswürdig, siehe image_metadata_service."""

    # Lokale Kamerazeit ohne Zeitzone ("YYYY-MM-DDTHH:MM:SS"); ein Offset kommt separat.
    taken_at: str | None = Field(default=None, max_length=40)
    taken_offset: str | None = Field(default=None, max_length=8)
    gps: ClientGpsMetadata | None = None
    camera_make: str | None = Field(default=None, max_length=200)
    camera_model: str | None = Field(default=None, max_length=200)
    width: int | None = None
    height: int | None = None
    orientation: int | None = None


class UploadPrecheckFile(BaseModel):
    # Frei wählbare Kennung des Clients, kommt unverändert zurück.
    client_id: str = Field(max_length=100)
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    name: str = Field(default="", max_length=500)
    size: int = Field(ge=0)
    mime_type: str | None = Field(default=None, max_length=100)
    # "ok": vollständig analysiert, "unsupported"/"failed": Browser konnte die Datei nicht
    # (sicher) analysieren - der Server fällt dann auf den normalen Upload zurück.
    analysis: Literal["ok", "unsupported", "failed"] = "ok"
    metadata: ClientImageMetadata | None = None


class UploadPrecheckRequest(BaseModel):
    context: Literal["gallery", "document", "protocol_image"] = "gallery"
    # Schätzdatum aus dem Upload-Popup - gilt nur für Bilder ohne echtes Aufnahmedatum.
    estimated_taken_on: date | None = None
    files: list[UploadPrecheckFile] = Field(max_length=500)
    # Upload-Verlauf (0250): übersprungene Duplikate und ergänzte Metadaten werden im Vorgang erfasst
    upload_job_id: uuid.UUID | None = None


class UploadPrecheckResult(BaseModel):
    client_id: str
    status: PrecheckStatus
    # Nur bei already_exists/metadata_updated: das vorhandene Bild (immer aus dem eigenen Mandanten).
    file_id: uuid.UUID | None = None
    applied: list[MetadataField] = []
    conflicts: list[MetadataField] = []
    # Das vorhandene Bild hat schon ein Live-Video (1.12): ein mitgewählter Clip muss nicht hochgeladen werden
    has_live_video: bool = False


class UploadPrecheckResponse(BaseModel):
    results: list[UploadPrecheckResult]


# Duplikatprüfung vor dem Anhängen an eine Pendenz (POST /files/duplicate-check): höchstens so
# viele Hashes wie ein Dokument-Upload Dateien hat.
MAX_DUPLICATE_CHECK_HASHES = 20


class FileDuplicateCheckRequest(BaseModel):
    sha256: list[Annotated[str, Field(pattern=r"^[0-9a-fA-F]{64}$")]] = Field(min_length=1, max_length=MAX_DUPLICATE_CHECK_HASHES)


class FileDuplicateMatch(BaseModel):
    sha256: str
    # Die vorhandene Datei, so wie sie die Dateisuche (GET /files) der Person zeigt.
    file: FileOverviewItem


class FileDuplicateCheckResponse(BaseModel):
    matches: list[FileDuplicateMatch]


class FileDiscardUploadsRequest(BaseModel):
    """POST /files/discard-uploads: im Pendenz-Dialog hochgeladene, nicht verknüpfte Dateien."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_DUPLICATE_CHECK_HASHES * 5)


class FileDiscardUploadsResult(BaseModel):
    discarded: list[uuid.UUID]


class CaptureDateUpdate(BaseModel):
    """PATCH /stored-files/{id}/capture-date - null entfernt das geschätzte Datum."""

    estimated_taken_on: date | None


class CaptureCorrectionUpdate(BaseModel):
    """PATCH /stored-files/{id}/capture-correction - korrigiertes Aufnahmedatum setzen
    (Datum, optional Uhrzeit) oder mit corrected_date null entfernen."""

    corrected_date: date | None
    corrected_time: time | None = None


class FileBulkCaptureDate(BaseModel):
    """POST /files/bulk-capture-date - Mehrfachauswahl der Galerie.

    mode "set": alle auf corrected_date (+ optional corrected_time); "shift": um shift_days/
    shift_hours verschieben (Bilder ohne Aufnahmedatum werden übersprungen, bei Bildern ohne
    Uhrzeit wirken nur die ganzen Tage des Gesamtversatzes); "reset": Korrektur entfernen."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_CAPTURE_DATE_BULK)
    mode: Literal["set", "shift", "reset"]
    corrected_date: date | None = None
    corrected_time: time | None = None
    shift_days: int = Field(default=0, ge=-36500, le=36500)
    shift_hours: int = Field(default=0, ge=-8760, le=8760)
    # Minuten (Upload-Verlauf, E-10); Sekunden nur für den Referenzfoto-Modus (rechnet sekundengenau)
    shift_minutes: int = Field(default=0, ge=-525600, le=525600)
    shift_seconds: int = Field(default=0, ge=-59, le=59)
    # Rückgängig (Migration 0251): gestückelte Aufrufe senden die batch_id des ersten Stücks mit
    batch_id: uuid.UUID | None = None
    # Korrektur aus dem Vorgangsdetail des Upload-Verlaufs (Reiter «Datumskorrekturen»)
    upload_job_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check_mode(self) -> "FileBulkCaptureDate":
        if self.mode == "set" and self.corrected_date is None:
            raise ValueError("corrected_date fehlt")
        if self.mode != "set" and (self.corrected_date is not None or self.corrected_time is not None):
            raise ValueError("corrected_date/corrected_time nur mit mode 'set'")
        has_shift = any((self.shift_days, self.shift_hours, self.shift_minutes, self.shift_seconds))
        if self.mode == "shift" and not has_shift:
            raise ValueError("Versatz fehlt")
        if self.mode != "shift" and has_shift:
            raise ValueError("Versatz nur mit mode 'shift'")
        return self


class FileBulkCaptureDateResult(BaseModel):
    updated_ids: list[uuid.UUID]
    # Schon auf dem Zielwert (z. B. «zurücksetzen» ohne Korrektur).
    unchanged_ids: list[uuid.UUID]
    # Nur beim Verschieben: kein Aufnahmedatum (weder korrigiert, EXIF noch geschätzt).
    skipped_no_date_ids: list[uuid.UUID]
    # Ergebnis ausserhalb des gültigen Bereichs (vor 1826 oder in der Zukunft).
    invalid_ids: list[uuid.UUID]
    # Unbekannt, fremder Mandant (auch Partner-Fotos geteilter Alben) oder kein Bild -
    # bewusst nicht unterschieden (kein Existenz-Orakel).
    not_found_ids: list[uuid.UUID]
    # Nur beim Verschieben, Fotos ohne Uhrzeit (es wirkt nur der Tagesanteil): unverändert, weil
    # der Versatz keinen ganzen Tag enthält («unverändert - keine Uhrzeit») ...
    no_time_unchanged_ids: list[uuid.UUID] = Field(default_factory=list)
    # ... bzw. nur um die ganzen Tage verschoben, Stunden ignoriert (Teilmenge von updated_ids).
    date_only_ids: list[uuid.UUID] = Field(default_factory=list)
    # Dokumente (keine Bilder, also ohne Aufnahmedatum) der Auswahl - nur gemeldet, wer die Ablage
    # verwalten darf (Regel wie bulk-tags); sonst stehen sie wie bisher in not_found_ids.
    skipped_not_image_ids: list[uuid.UUID] = Field(default_factory=list)
    # Korrektur für «Rückgängig» (None, wenn nichts geändert wurde)
    batch_id: uuid.UUID | None = None


class CaptureEventRef(BaseModel):
    title: str
    date: str


class CaptureEventTransition(BaseModel):
    from_event: CaptureEventRef | None = None
    to_event: CaptureEventRef | None = None
    count: int


class CaptureChangeSample(BaseModel):
    id: uuid.UUID
    name: str
    thumbnail_url: str
    before: datetime | None = None
    before_has_time: bool = False
    before_source: Literal["corrected", "exif", "estimated"]
    after: datetime | None = None
    after_has_time: bool = False


class FileBulkCaptureDatePreview(BaseModel):
    """POST /files/bulk-capture-date/preview - gleiche Eingabe und Prüfung, schreibt nichts."""

    will_change: int
    unchanged: int
    no_date: int
    # Fotos ohne Uhrzeit: unverändert (Versatz ohne ganzen Tag) bzw. nur um ganze Tage verschoben
    date_only_unchanged: int
    date_only_changed: int
    invalid: int
    not_found: int
    # Dokumente ohne Aufnahmedatum (gleiche Regel wie skipped_not_image_ids)
    not_image: int = 0
    # Fotos ohne Aufnahmedatum, für «Datum setzen» (höchstens 500)
    no_date_ids: list[uuid.UUID] = Field(default_factory=list)
    samples: list[CaptureChangeSample] = Field(default_factory=list)
    day_changes: int = 0
    event_changes: int = 0
    event_transitions: list[CaptureEventTransition] = Field(default_factory=list)


class CaptureChangeBatchRead(BaseModel):
    id: uuid.UUID
    mode: Literal["set", "shift", "reset"]
    params: dict
    created_at: datetime
    created_by_name: str | None = None
    updated_count: int
    # Fotos, die es noch gibt (Rückgängig hängt an den Dateien, E-9)
    remaining: int
    undone_at: datetime | None = None
    can_undo: bool = False


class CaptureChangeUndoResult(BaseModel):
    restored_ids: list[uuid.UUID]
    # Inzwischen anders geändert - unverändert gelassen
    conflict_ids: list[uuid.UUID]
    not_found_ids: list[uuid.UUID]


class GpsMetadataRead(BaseModel):
    latitude: float
    longitude: float
    altitude_m: float | None = None
    direction_deg: float | None = None
    accuracy_m: float | None = None
    timestamp: datetime | None = None
    source: str | None = None


class StoredFileMetadata(BaseModel):
    id: uuid.UUID
    original_name: str
    mime_type: str | None
    file_size_bytes: int | None
    created_at: datetime
    checksum_sha256: str | None
    source: FileOverviewSource
    ref_label: str
    ref_date: date | None
    tags: list[str]
    origin_tag: str
    width: int | None
    height: int | None
    exif_taken_at: datetime | None
    exif_camera: str | None
    uploaded_by_name: str | None
    # Drei getrennte Datumsarten plus das daraus nach capture_date.py gewählte Datum.
    exif_taken_offset: str | None = None
    exif_taken_source: str | None = None
    estimated_taken_on: date | None = None
    estimated_taken_set_at: datetime | None = None
    estimated_taken_set_by_name: str | None = None
    # Korrigiertes Aufnahmedatum (Vorrang vor EXIF, Migration 0200); ohne Uhrzeit steht technisch
    # 12:00 drin und capture_corrected_has_time ist False.
    capture_corrected_at: datetime | None = None
    capture_corrected_has_time: bool = False
    capture_corrected_set_at: datetime | None = None
    capture_corrected_set_by_name: str | None = None
    # Stand der Datei (Migration 0203): pending/written/unsupported/failed oder None. Nur ein
    # Hinweis im Foto-Viewer - Datum und Sortierung kommen immer aus den Spalten oben.
    capture_file_state: Literal["pending", "written", "unsupported", "failed"] | None = None
    # Anzeigedatum vom Termin einer Abgabe (1.19 B++, Migration 2350) - weich, ändert die Datei nicht
    display_date: date | None = None
    effective_date: date | None = None
    date_source: DateSource = "upload"
    camera_make: str | None = None
    camera_model: str | None = None
    gps: GpsMetadataRead | None = None
    # Darf der aktuelle Benutzer das geschätzte Datum bearbeiten (nur Bilder, Schreibrecht)?
    can_edit_capture_date: bool = False
    # Herkunftsvorgang im Upload-Verlauf (0250) - nur, wenn die Person ihn sehen darf
    upload_job: "UploadJobOfFile | None" = None
    # Ortsname (0260) - für alle, die das Foto sehen; Koordinaten bleiben in ``gps``
    place: PhotoPlaceRead | None = None
    # Videos (0337): technische Angaben fürs Detail; None bei Fotos und Dokumenten
    video: "VideoMetadataRead | None" = None
    # Projekt der Datei (1.19, stored_file.project_id) - nur, wenn die Person das Projekt sieht
    project: "FileProjectRef | None" = None
    # «In hocX übernehmen» (1.20, T1/T5): nur für Tabellen-Dateien und mit dem Recht, Listen anzulegen
    list_import: "FileListImport | None" = None


class FileImportedList(BaseModel):
    id: uuid.UUID
    name: str
    imported_at: datetime
    active: bool = True


class FileListImport(BaseModel):
    """Übernahme einer Tabellen-Datei in eine hocX-Liste: Listen, in die sie schon übernommen wurde (nur sichtbare),
    und ob der dezente Hinweis erscheint (nicht abgestellt, noch nicht übernommen, keine Abgabe-Einreichung)."""

    imported_lists: list[FileImportedList] = []
    show_hint: bool = False


class FileProjectRef(BaseModel):
    """Verknüpfung «Projekt» im Datei-Detail (1.19): nur Titel und Nummer eines sichtbaren Projekts."""

    id: uuid.UUID
    number: int
    title: str


class VideoPrepareRead(BaseModel):
    """POST /stored-files/{id}/video/prepare: ready (abspielen), preparing (bereinigte Fassung wird
    erzeugt), processing (Video wird noch verarbeitet), failed/unavailable (nur Download)."""

    status: Literal["ready", "preparing", "processing", "failed", "unavailable"]
    playback_url: str | None = None


class VideoMetadataRead(BaseModel):
    duration_ms: int | None = None
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    frame_rate: float | None = None
    width: int | None = None
    height: int | None = None
    playback_mode: Literal["original", "remux", "transcode", "none"] | None = None
    state: Literal["pending", "processing", "ready", "failed", "blocked"]
    error_code: str | None = None
    has_telemetry: bool = False


class PhotoAlbumCreate(BaseModel):
    name: str


class PhotoAlbumUpdate(BaseModel):
    """Album umbenennen (nur der Besitzer-Mandant)."""

    name: str


class AlbumTenantShareStatus(BaseModel):
    tenant_public_id: uuid.UUID
    # None ohne Trust zwischen Besitzer und Partner (siehe tenant_trust_service).
    tenant_name: str | None = None
    tenant_profile_image_url: str | None = None
    status: Literal["pending", "accepted", "declined"]
    invited_at: datetime
    responded_at: datetime | None = None
    # Standort (GPS) der Fotos mit diesem Partner teilen (IMGMETA-007).
    share_location: bool = True
    # Öffentliche Links (SEC-002): Partner darf das Album verlinken (Besitzer entscheidet) bzw.
    # Fotos des Partners dürfen in öffentlichen Links erscheinen (Partner entscheidet, hier nur Anzeige).
    partner_public_links: bool = True
    partner_photos_public: bool = True


class AlbumMyShareRead(BaseModel):
    """Die eigene Freigabe in einem Album eines anderen Mandanten (nur für Partner gesetzt)."""

    # Vom Besitzer: darf ich dieses Album öffentlich verlinken?
    public_links_allowed: bool
    # Meine Entscheidung: dürfen meine Fotos in öffentlichen Links erscheinen?
    my_photos_public: bool


class PhotoAlbumRead(BaseModel):
    id: uuid.UUID
    name: str
    # "manual" for an admin-created album; the other three are auto-generated and kept in
    # sync by photo_album_service.py (one per Zyklus+Periode/Abgabe/Abgabe-Element).
    kind: PhotoAlbumKind = "manual"
    # Computed on the fly from photo_album_item (never stored - see
    # photo_album_service.list_albums_with_stats), not tracked here as columns.
    photo_count: int = 0
    best_of_count: int = 0
    # Up to 4 thumbnail URLs (best-of first, then newest) for the Alben tab's cover
    # collage - empty for an album with no items yet.
    cover_thumbnail_urls: list[str] = []
    # Set when the viewing tenant isn't the album's owner (i.e. it sees this album through an
    # accepted photo_album_tenant_share) - name of the tenant that actually owns it.
    owner_tenant_name: str | None = None
    # Partner tenants this album has been shared with - only populated for the owning tenant
    # (see files.py's list_albums), drives the "Freigabe verwalten" section.
    shared_with: list[AlbumTenantShareStatus] = []
    # Nur für Partner (fremdes Album): eigene Freigabe-Einstellungen für öffentliche Links.
    my_share: AlbumMyShareRead | None = None
    # Gerade geteilt (Mandanten-Freigabe offen/angenommen oder aktiver Album-Link) - fuer ein
    # Partner-Album immer True. Steuert den Warnhinweis beim Hinzufuegen von Fotos.
    is_shared: bool = False
    # Markierung «Geteilt» (1.15, K4): aktiver geteilter Link des eigenen Mandanten auf das Album
    shared_by_link: bool = False
    # Klassifizierung (1.16, K5): wirksame Stufe des Albums = Album-Standard für neue Bilder
    classification: int = 1
    # Nur fuer den Besitzer: automatisch einsortierte, noch nicht freigegebene Fotos.
    pending_share_count: int = 0


class AlbumPendingReleaseRead(BaseModel):
    """Ein eigenes, geteiltes Album mit noch nicht freigegebenen Fotos - fuer den Hinweis auf
    der Fotos-Seite (GET /files/album-pending-releases)."""

    album_id: uuid.UUID
    album_name: str
    album_kind: PhotoAlbumKind
    pending_count: int


class AlbumReleaseRequest(BaseModel):
    # None = alle vorgemerkten Fotos des Albums freigeben.
    file_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)


class AlbumReleaseResult(BaseModel):
    released: int


class SharedTargetAlbumRead(BaseModel):
    """Ein bereits geteiltes Auto-Album, in das ein Galerie-Upload mit dem gewaehlten Bezug
    fallen wuerde (GET /files/upload-target-shared-albums)."""

    album_id: uuid.UUID
    album_name: str


class AlbumShareCreate(BaseModel):
    target_tenant_public_id: uuid.UUID
    # Standard an: Mandanten, die ein Album teilen, vertrauen sich (Freigabe-Links: Standard aus).
    share_location: bool = True


class AlbumShareUpdate(BaseModel):
    """Vom Besitzer für einen Partner: Standort teilen und/oder öffentliche Links erlauben."""

    share_location: bool | None = None
    partner_public_links: bool | None = None


class AlbumMyShareUpdate(BaseModel):
    """Vom Partner für die eigene Freigabe: eigene Fotos in öffentlichen Links zeigen."""

    my_photos_public: bool


class AlbumShareRespond(BaseModel):
    accept: bool


class AlbumShareRequestRead(BaseModel):
    """One open cross-tenant share invitation for the current tenant - backs the "Anfragen"
    section on the Fotos page (see files.py's GET /files/album-share-requests)."""

    album_id: uuid.UUID
    album_name: str
    owner_tenant_name: str
    created_at: datetime


class PhotoAlbumItemsUpdate(BaseModel):
    file_ids: list[uuid.UUID]


class PhotoAlbumItemsRemoveResult(BaseModel):
    removed: int


class PhotoAlbumItemBestUpdate(BaseModel):
    # "include" (always best-of), "exclude" (never best-of), or None (back to automatic -
    # see photo_album_service.recompute_best_of).
    best_override: Literal["include", "exclude"] | None


class PhotoAnalysisProgress(BaseModel):
    """Tenant-wide summary behind the Fotos page's "Foto-Analyse läuft - X von Y Bildern
    bewertet" progress bar and "Analyse läuft · N Bilder" pill."""

    total_images: int
    # Fotos und Videos (Zähler der Galerie, 1.8.0); total_images bleibt «nur Fotos» (Analyse)
    total_media: int = 0
    analyzed_images: int
    pending_images: int
    active_jobs: int
    active_job_image_count: int


class FileStats(BaseModel):
    """Backs the Dateien page's Dokumente/Fotos/Speicher stat cards."""

    document_count: int
    photo_count: int
    total_bytes: int
    video_count: int = 0


class FileBulkDelete(BaseModel):
    file_ids: list[uuid.UUID]


class FileBulkDeleteResult(BaseModel):
    # Seit dem Papierkorb (Migration 0199): in den Papierkorb gelegt, nicht endgültig gelöscht.
    deleted_ids: list[uuid.UUID]
    # Per-file reasons a requested id wasn't deleted (wrong source, not found, ...) - same
    # partial-success shape as GalleryUploadJobDetail.errors.
    errors: list[str]


class FileTrashItem(BaseModel):
    """Eine Datei im Papierkorb (file_trash_service)."""

    id: uuid.UUID
    original_name: str
    mime_type: str | None
    file_size_bytes: int | None
    is_image: bool
    thumbnail_url: str | None
    deleted_at: datetime
    deleted_by_name: str | None
    purge_at: datetime
    days_left: int


class FileTrashList(BaseModel):
    items: list[FileTrashItem]
    total_bytes: int
    retention_days: int


class FileTrashAction(BaseModel):
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class FileTrashActionResult(BaseModel):
    file_ids: list[uuid.UUID]
    errors: list[str]


class FileTrashEmptyResult(BaseModel):
    purged: int


class StoredFileKeywordsRead(BaseModel):
    """Keywords einer Datei (nur Suche, Migration 0217) und ob die Person sie ändern darf."""

    keywords: list[str]
    can_edit: bool


KeywordText = Annotated[str, StringConstraints(max_length=200)]


class StoredFileKeywordsUpdate(BaseModel):
    keywords: list[KeywordText] = Field(default_factory=list, max_length=100)


class FileBulkKeywordsUpdate(BaseModel):
    """Mehrfachbearbeitung (Fotos/Ablage): Keywords hinzufügen und/oder entfernen."""

    file_ids: list[uuid.UUID] = Field(max_length=200)
    add: list[KeywordText] = Field(default_factory=list, max_length=100)
    remove: list[KeywordText] = Field(default_factory=list, max_length=100)


class FileBulkKeywordsResult(BaseModel):
    updated: int


class FileKeywordsSummaryRequest(BaseModel):
    file_ids: list[uuid.UUID] = Field(max_length=200)


class FileKeywordCount(BaseModel):
    keyword: str
    count: int


class ClassificationChange(BaseModel):
    """Stufe ändern (K5): 1 intern, 2 vertraulich. Herabstufen verlangt eine Begründung."""

    classification: int = Field(ge=0, le=3)
    reason: str | None = Field(default=None, max_length=1000)


class FileClassificationRead(BaseModel):
    id: uuid.UUID
    classification: int
    classification_context: str | None = None


class FileBulkClassificationUpdate(ClassificationChange):
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class FileBulkClassificationResult(BaseModel):
    updated_ids: list[uuid.UUID]
    # Folgen dem Protokoll bzw. Export - eigene Stufe nicht änderbar
    skipped_ids: list[uuid.UUID]
    unchanged_ids: list[uuid.UUID]


class AlbumClassificationChange(ClassificationChange):
    # Beim Hochstufen auch die Bilder im Album mindestens auf die neue Stufe heben
    apply_to_items: bool = False


class AlbumClassificationResult(BaseModel):
    classification: int
    raised_items: int


class FileBulkTagsUpdate(BaseModel):
    file_ids: list[uuid.UUID]
    add_tags: list[str] = []
    remove_tags: list[str] = []


class FileBulkEventLink(BaseModel):
    """POST /files/bulk-event-link (Upload-Verlauf, Bulk «Termin zuordnen»): mode "set" verknüpft
    fest mit event_id (manuell, bleibt bei Datumsänderungen), "auto" gibt die Zuordnung an die
    automatische Zuordnung nach Aufnahmedatum zurück."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    mode: Literal["set", "auto"]
    event_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> "FileBulkEventLink":
        if (self.mode == "set") != (self.event_id is not None):
            raise ValueError("event_id nur und immer mit mode 'set'")
        return self


class FileBulkTimeMarkerLink(BaseModel):
    """POST /files/bulk-time-marker-link (Mehrfachauswahl «Aktivität», gleich wie «Termin»): mode
    "set" ordnet fest der Aktivität time_marker_id zu (bleibt bei Neuberechnungen), "auto" gibt die
    Zuordnung an die Regel zurück (kürzeste Aktivitäten, die die Aufnahmezeit enthalten)."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    mode: Literal["set", "auto"]
    time_marker_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> "FileBulkTimeMarkerLink":
        if (self.mode == "set") != (self.time_marker_id is not None):
            raise ValueError("time_marker_id nur und immer mit mode 'set'")
        return self


class FileBulkAssignTarget(BaseModel):
    """POST /files/bulk-assign-target (Upload-Verlauf, Sammelaktion «Zuordnen», 1.12): Fotos
    nachträglich einem Abgabe-Element oder einem Zyklus zuordnen - wie die frühere Bezugswahl im
    Upload-Dialog. Das Auto-Album wird bei Bedarf angelegt (Zyklus: Periode nach Aufnahmedatum).
    Genau ein Ziel: cycle_config_id oder (submission_assignment_id + submission_element_ref)."""

    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    cycle_config_id: uuid.UUID | None = None
    submission_assignment_id: uuid.UUID | None = None
    submission_element_ref: str | None = Field(default=None, min_length=1, max_length=200)
    # Wie im Upload-Dialog bestätigt: in ein geteiltes Auto-Album sofort freigeben.
    release_to_shared_albums: bool = False

    @model_validator(mode="after")
    def _check(self) -> "FileBulkAssignTarget":
        submission = self.submission_assignment_id is not None or self.submission_element_ref is not None
        if (self.cycle_config_id is not None) == submission:
            raise ValueError("Genau ein Ziel: Zyklus oder Abgabe-Element")
        if submission and (self.submission_assignment_id is None or self.submission_element_ref is None):
            raise ValueError("Abgabe und Abgabe-Element müssen zusammen angegeben werden")
        return self


class FileBulkEventLinkResult(BaseModel):
    updated_ids: list[uuid.UUID]
    # Unbekannt, fremd, nicht beschreibbar oder keine Galerie-Datei - nicht unterschieden
    not_found_ids: list[uuid.UUID]


_DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SHARE_EXPIRY_TZ = ZoneInfo("Europe/Zurich")


def _sane_link_expiry(value: datetime | None) -> datetime | None:
    """Ablauf nur in einem sinnvollen Bereich: ausserhalb von Jahr 1..9999 (nach Umrechnung in UTC)
    scheitert der INSERT in der Datenbank (DataError, 500); der Rand 2000..2200 lässt Spielraum."""
    if value is not None and not 2000 <= value.year <= 2200:
        raise ValueError("Ablaufdatum liegt ausserhalb des zulässigen Bereichs")
    return value


class ShareLinkCreate(BaseModel):
    """Exactly one of file_ids/album_id must be set (files.py validates this) - a fixed
    selection vs. a "live" link that always shows an album's current contents."""

    # Optional: ohne Namen vergibt create_share_link einen (Albumname, Dateiname, «N Dateien»)
    name: str | None = None
    # Ohne Angabe gilt die Standardfrist (public_links/defaults.py, 90 Tage); unbefristet nur mit
    # unlimited=True (bewusste Wahl im Dialog, PBD-003).
    expires_at: datetime | None = None
    unlimited: bool = False
    file_ids: list[uuid.UUID] | None = None
    album_id: uuid.UUID | None = None
    # Welche Foto-Metadaten oeffentlich mitgehen (siehe photo_metadata_privacy.py).
    share_location: bool = False
    share_capture_date: bool = True
    share_camera: bool = False

    @field_validator("expires_at", mode="before")
    @classmethod
    def _date_means_end_of_swiss_day(cls, value: object) -> object:
        """Das Freigabe-Modal schickt das Ablaufdatum aus dem DateInput als reines Datum; die
        öffentliche Seite zeigt «gültig bis <Datum>». Ein reines Datum gilt deshalb bis zum Ende
        dieses Tages in Schweizer Zeit (sonst liefe der Link schon um 00:00 UTC desselben Tages
        ab). Vollständige Zeitpunkte bleiben unverändert."""
        if isinstance(value, str) and _DATE_ONLY_RE.fullmatch(value.strip()):
            value = date.fromisoformat(value.strip())
        if isinstance(value, date) and not isinstance(value, datetime):
            return datetime.combine(value, time(23, 59, 59), tzinfo=_SHARE_EXPIRY_TZ)
        if isinstance(value, str) and "T" in value:
            try:
                parsed = datetime.fromisoformat(value.strip())
            except ValueError:
                return value  # Pydantic meldet das Format selbst
            # Zeitpunkt ohne Zeitzone: Schweizer Zeit (sonst scheitert jeder Vergleich mit «jetzt»)
            return parsed.replace(tzinfo=_SHARE_EXPIRY_TZ) if parsed.tzinfo is None else parsed
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=_SHARE_EXPIRY_TZ)
        return value

    _range = field_validator("expires_at", mode="after")(lambda cls, value: _sane_link_expiry(value))

    @model_validator(mode="after")
    def _unlimited_excludes_date(self) -> "ShareLinkCreate":
        if self.unlimited and self.expires_at is not None:
            raise ValueError("Entweder ein Ablaufdatum oder unbefristet, nicht beides")
        return self


class ShareLinkExpiryUpdate(BaseModel):
    """Ablaufdatum eines bestehenden Links setzen, ändern oder (mit null) aufheben."""

    model_config = ConfigDict(extra="forbid")

    expires_at: datetime | None

    _date = field_validator("expires_at", mode="before")(ShareLinkCreate._date_means_end_of_swiss_day.__func__)
    _range = field_validator("expires_at", mode="after")(lambda cls, value: _sane_link_expiry(value))


class ShareLinkRead(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    album_name: str | None = None
    file_count: int
    created_at: datetime
    created_by_name: str | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    status: Literal["active", "expired", "revoked"]
    share_location: bool = False
    share_capture_date: bool = True
    share_camera: bool = False


class PublicShareFile(BaseModel):
    id: uuid.UUID
    original_name: str
    mime_type: str | None
    file_size_bytes: int | None
    is_image: bool
    width: int | None = None
    height: int | None = None
    taken_at: datetime | None = None
    thumbnail_url: str | None
    # Grossansicht in der Lightbox: das Original inline, wenn der Browser es sicher darstellen
    # kann (JPEG/PNG/WebP/GIF), sonst die Vorschau; None fuer Nicht-Bilder.
    view_url: str | None = None
    download_url: str
    # Seitenzahl eines Dokuments (PDF, Word, …), sobald die Dokument-Pipeline es gelesen hat.
    page_count: int | None = None
    # Videos (1.10): view_url ist dann die abspielbare Fassung (Range), poster_url das Standbild.
    # video_state: ready (abspielbar) | preparing (Fassung ohne Metadaten entsteht gerade) |
    # unavailable (nur Download, z. B. ohne abspielbare Kopie).
    is_video: bool = False
    duration_ms: int | None = None
    poster_url: str | None = None
    video_state: Literal["ready", "preparing", "unavailable"] | None = None


class PublicShareRead(BaseModel):
    name: str
    # Untertitel ueber dem Titel (z. B. Albumname, wenn der Link anders heisst).
    context: str | None = None
    is_album: bool = False
    tenant_name: str
    expires_at: datetime | None = None
    total_size_bytes: int = 0
    date_from: datetime | None = None
    date_to: datetime | None = None
    files: list[PublicShareFile]
    # Immer ein ZIP; mit ?ids=<uuid>,<uuid> nur die Auswahl.
    download_all_url: str | None = None
    # «Alle herunterladen» nimmt Videos nur bis zur ZIP-Grenze (2 GB) auf; True = mindestens ein
    # Video fehlt im ZIP und muss einzeln heruntergeladen werden.
    zip_omits_videos: bool = False


from app.schemas.upload_jobs import UploadJobOfFile  # noqa: E402 - Vorwärtsreferenz in StoredFileMetadata

StoredFileMetadata.model_rebuild()
