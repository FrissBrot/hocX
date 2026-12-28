from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
import struct
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import imagehash
from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from sqlalchemy.orm import Session

from app import client_source, element_resolver, gps_strip, image_metadata, parser_client, repository, scanner, video_container
from app.captcha import mint_captcha_session_token, verify_captcha, verify_captcha_session_token
from app.config import settings
from app.db import SessionLocal, UploadLockBusy, get_db, serialized_upload, tenant_upload_lock
from app.offload import run_coroutine_in_thread
from app.public_errors import PublicError
from app.schemas import AssignmentDetailPublic, AssignmentPublic, CaptchaVerifyResult, ElementPublic, UploadResult
from app.objstore_client import StorageWriteFenced
from app.storage import delete_object, move_from_quarantine, save_to_quarantine, tenant_storage_bytes


def _client_ip(request: Request) -> str | None:
    """Die echte Absenderadresse für die Bindung der Captcha-Sitzung. X-Forwarded-For zählt nur von
    vertrauenswürdigen Proxys und von rechts gelesen (client_source.py, wie im Backend) - der erste
    Eintrag stammt vom Client selbst und liess sich frei setzen (Security-Review 1.10)."""
    return client_source.client_ip(request)

_history_logger = logging.getLogger(__name__)

router = APIRouter()

NOT_FOUND = PublicError(404, "not_found", "Nicht gefunden")
FEATURE_DISABLED = PublicError(403, "feature_disabled", "Die Abgabebox ist für diese Organisation aktuell nicht verfügbar.")

# SECURITY: the client-sent Content-Type header (upload_file.content_type) is fully attacker
# controlled and must never be trusted or stored - a file named "x.pdf" with real HTML/JS
# content and a forged Content-Type used to be served back with Content-Disposition: inline
# and that forged type, letting a browser render it as HTML in the hocX backend's origin
# (stored XSS, since this upload endpoint has no login at all). Instead: (1) verify the actual
# file bytes match the extension's real magic number before accepting the upload at all, and
# (2) always derive the stored mime_type from this fixed, server-controlled map - never from
# the client - so downstream consumers (see get_submission_file_content in the main backend)
# can trust stored_file.mime_type completely.
_EXTENSION_MIME_MAP = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pages": "application/vnd.apple.pages",
    "key": "application/vnd.apple.keynote",
    "numbers": "application/vnd.apple.numbers",
    "heic": "image/heic",
    "heif": "image/heif",
}
_OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .doc/.xls/.ppt (Compound File Binary)
# M20 (2026-08-12 audit): .doc/.xls/.ppt all share this one generic OLE/CFB container signature,
# so a file that is actually a .doc but declared as .xls (or any other combination of the three)
# currently passes this check - only the container format is verified, not which Office app
# produced it. A real sub-type check exists in principle: an OLE/CFB root directory entry carries
# a CLSID (GUID) that differs between Word/Excel/PowerPoint documents, and it's reachable by
# parsing a handful of fields out of the fixed 512-byte header (sector size, first directory
# sector) plus the root entry's fixed-offset CLSID field in that sector - no new dependency
# needed. Deliberately NOT implemented here: doing it correctly requires exact CLSID constants
# and exact byte offsets, and this sandbox has no real .doc/.xls/.ppt sample files (no LibreOffice
# or similar available to generate any) to verify a hand-rolled parser against. A wrong constant
# or off-by-one in the header math would either (a) silently never reject anything - an audit
# finding that looks fixed but isn't - or (b) reject genuine .doc/.xls/.ppt uploads from real
# users, which is worse than today's behavior. The actual security impact of accepting the wrong
# legacy Office sub-type is also limited: unlike the forged-Content-Type issue this file already
# guards against above, all three still end up served as an OLE/CFB blob with a server-controlled
# mime_type from _EXTENSION_MIME_MAP, not e.g. inline-rendered HTML - so this is a data-integrity
# gap (wrong file type accepted), not a code-execution/XSS one. If this is revisited: verify any
# CLSID constants against real sample files first, or take a dependency on a maintained parser
# (e.g. olefile) instead of a hand-rolled one - either beats guessing.
_ZIP_SIGNATURE = b"PK\x03\x04"  # modern .docx/.xlsx/.pptx (all just zip containers)
# .pages/.key/.numbers exported as a single file (the normal case, no "Package" option) are
# also just zip containers, like .docx/.xlsx/.pptx above - same signature, different extension.

# ftyp-Hauptmarken (Bytes 8-12) von HEIC/HEIF-Bildern; identische Liste wie in
# backend/app/services/apple_media.py. Absichtlich hier dupliziert statt importiert - siehe
# _read_upload_within_limit weiter unten zur Isolation von abgabebox-backend vom Hauptbackend.
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}


def _content_matches_extension(content: bytes, extension: str) -> bool:
    head = content[:16]
    if extension == "pdf":
        return head.startswith(b"%PDF-")
    if extension in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if extension == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == "gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if extension == "webp":
        return head.startswith(b"RIFF") and content[8:12] == b"WEBP"
    if extension in ("docx", "xlsx", "pptx", "pages", "key", "numbers"):
        return head.startswith(_ZIP_SIGNATURE)
    if extension in ("doc", "xls", "ppt"):
        return head.startswith(_OLE_SIGNATURE)
    if extension in ("heic", "heif"):
        return len(content) >= 12 and content[4:8] == b"ftyp" and content[8:12] in _HEIF_BRANDS
    return False


# Grenze für eine ganze Anfrage (Nutzdaten). Bis 1.9 lagen alle Dateien einer Anfrage gleichzeitig
# im Speicher, deshalb 150 MB (OOM-Gefahr, Audit 2026-08-25). Seit 1.10 (Videos) wird jede Datei
# einzeln auf die Platte gestreamt (Upload-Staging im /tmp-Volume, siehe _stage_upload) und von dort
# geprüft, gehasht, gescannt und in den Objektspeicher gestreamt - im Speicher liegt höchstens ein
# Bild (bis max_file_size_mb, höchstens 100 MB) für Metadaten und GPS. Die Grenze schützt jetzt die
# Platte: zwei Videos zu 1 GiB oder viele Fotos. UploadAdmissionMiddleware (main.py) setzt sie schon
# vor dem Multipart-Parser durch (Content-Length und mitgezählte Bytes, freier Platz); einen
# Traefik-Puffer gibt es für diesen Pfad wie beim Galerie-Upload nicht mehr (er hätte jede Anfrage
# vollständig in Traefik zwischengespeichert).
MAX_UPLOAD_REQUEST_BYTES = 2 * 1024**3  # Nutzdaten
MAX_UPLOAD_BODY_BYTES = MAX_UPLOAD_REQUEST_BYTES + 1024 * 1024

# Videos (1.10, Entscheid Videos-Plan Frage 6): wie in der Galerie MP4/M4V/MOV bis 1 GiB je Datei.
# Den gespeicherten MIME-Typ legt die Signatur fest (video_container.sniff_video_mime), nie der Name.
VIDEO_EXTENSIONS = frozenset({"mp4", "m4v", "mov"})
MAX_VIDEO_BYTES = 1024**3
_STAGE_CHUNK_BYTES = 1024 * 1024
_HEAD_BYTES = 64 * 1024

_IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
# Hamming-Distanz (von 64 Bit) zweier pHashes, ab der zwei Bilder als "wahrscheinlich
# dasselbe Motiv" gelten - gleicher Richtwert wie backend/app/services/file_service.py
# (bewusst dupliziert statt geteilt, siehe _stage_upload-Docstring).
PERCEPTUAL_DUPLICATE_THRESHOLD = 5


def _compute_perceptual_hash(content: bytes | Path, mime_type: str) -> str | None:
    """DCT-based perceptual hash (pHash) for the tenant-wide image-similarity warning.
    Returns None for non-image mime types or content that can't be decoded. Nimmt Bytes oder den
    Pfad der gestagten Datei. Dekodiert wird nur im Parser-Dienst (C-06, Variante «plain» wie
    bisher: ohne Drehung und Randschnitt, Pixel-Limit dort); ist er nicht erreichbar, wird ohne
    pHash gespeichert (protokolliert)."""
    if mime_type not in _IMAGE_MIME_TYPES:
        return None
    data = content.read_bytes() if isinstance(content, Path) else content
    reply = parser_client.try_call("phash", data, {"variant": "plain"})
    return reply.result["hash"] if reply is not None else None


def _has_close_perceptual_match(perceptual_hash: str, candidates: list[str]) -> bool:
    this_hash = imagehash.hex_to_hash(perceptual_hash)
    return any(this_hash - imagehash.hex_to_hash(candidate) <= PERCEPTUAL_DUPLICATE_THRESHOLD for candidate in candidates)


def _staging_root() -> Path:
    """Upload-Staging: im Container das /tmp-Volume auf der Platte (docker-compose: abgabebox_upload_tmp),
    nie ein RAM-tmpfs. Der Multipart-Parser legt dieselben Dateien dort ab."""
    root = Path(tempfile.gettempdir()) / "abgabebox-staging"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _stage_upload(source, target: Path, max_bytes: int) -> int | None:
    """Kopiert eine hochgeladene Datei blockweise (1 MiB) ins Staging und bricht ab, sobald sie
    ``max_bytes`` überschreitet (None). Ersetzt das frühere ``await upload_file.read()`` (H11),
    das jede Datei vollständig in den Speicher las. Bewusst nicht aus dem Backend importiert
    (Isolationsgrenze dieses öffentlichen Dienstes, siehe storage.move_from_quarantine)."""
    source.seek(0)
    size = 0
    next_check = 0
    with target.open("wb") as out:
        while chunk := source.read(_STAGE_CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                return None
            if size >= next_check:
                # Platzprüfung auch beim Staging (Security-Review 1.10): die Zusage der Upload-Annahme
                # ist eine Schätzung, die Platte teilt sich das Volume mit allen Workern.
                _ensure_free_space(target.parent, len(chunk))
                next_check = size + _STAGING_CHECK_BYTES
            out.write(chunk)
    return size


class InsufficientStorage(Exception):
    """Zu wenig Platz im Staging-Volume - erwartet unter Last, wird zu 507 insufficient_storage."""


_STAGING_CHECK_BYTES = 16 * 1024 * 1024
# So viel bleibt im /tmp-Volume immer frei (wie der Abbruch der Upload-Annahme beim Empfang)
STAGING_MIN_FREE_BYTES = 256 * 1024**2
# Staging-Verzeichnisse, die älter sind, stammen von abgebrochenen Anfragen (Worker beendet)
STAGING_MAX_AGE_SECONDS = 2 * 60 * 60


def _ensure_free_space(directory: Path, needed: int) -> None:
    if shutil.disk_usage(directory).free < needed + STAGING_MIN_FREE_BYTES:
        raise InsufficientStorage()


def cleanup_stale_staging(max_age_seconds: float = STAGING_MAX_AGE_SECONDS) -> int:
    """Entfernt Staging-Verzeichnisse abgebrochener Uploads (älter als ``max_age_seconds``). Ein
    laufender Upload ist höchstens ABGABEBOX_UPLOAD_MAX_SECONDS plus Verarbeitung alt; normale
    Anfragen löschen ihr Verzeichnis selbst (``finally`` in _upload_impl)."""
    import time

    root = _staging_root()
    removed = 0
    cutoff = time.time() - max_age_seconds
    for entry in root.iterdir():
        try:
            if entry.is_symlink() or not entry.is_dir() or not entry.name.startswith("upload-"):
                continue
            if entry.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def _read_head(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(_HEAD_BYTES)


def _sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_STAGE_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _strip_gps_file(path: Path, mime_type: str) -> None:
    """«GPS mitsenden» aus (Paket 9.3) für Dokumente und Bilder: Standort an Ort und Stelle entfernen.
    Liest die eine Datei (höchstens max_file_size_mb) in den Speicher - Videos nie (eigener Weg)."""
    content = path.read_bytes()
    stripped = gps_strip.strip_gps(content, mime_type)
    if stripped != content:
        _ensure_free_space(path.parent, len(stripped))
        path.write_bytes(stripped)


def _video_limit_mb(assignment: dict) -> int:
    """Grenze je Video dieser Abgabe (Backend-Migration 0410), höchstens 1 GiB; 0 = keine Videos.
    NULL = Videos aus: Abgaben von vor 1.10 nehmen erst Videos an, wenn ein Admin sie einschaltet
    (Entscheid User 2026-11-30), auch bei «alle Dateitypen»."""
    if not settings.video_uploads_enabled:
        return 0
    configured = assignment.get("max_video_size_mb")
    if configured is None:
        return 0
    return max(0, min(int(configured), MAX_VIDEO_BYTES // (1024 * 1024)))


def _video_metadata(info, *, include_gps: bool) -> dict:
    """Spaltenwerte wie image_metadata.extract, aus dem Box-Parser (nie aus den Mediendaten).
    Aufnahmezeit als «floating» Ortszeit mit UTC-Kennzeichnung (Konvention exif_taken_at)."""
    values: dict = {}
    if info.taken_at is not None:
        values["exif_taken_at"] = info.taken_at.replace(tzinfo=UTC)
        values["exif_taken_offset"] = info.taken_offset
        values["exif_taken_source"] = "server"
    values["camera_make"] = info.camera_make
    values["camera_model"] = info.camera_model
    if include_gps and info.latitude is not None and info.longitude is not None:
        values["gps_latitude"] = round(info.latitude, 7)
        values["gps_longitude"] = round(info.longitude, 7)
        values["gps_source"] = "server"
        if info.altitude_m is not None and -12000 <= info.altitude_m <= 60000:
            values["gps_altitude_m"] = info.altitude_m
    values = {key: value for key, value in values.items() if value is not None}
    found = any(key in values for key in ("exif_taken_at", "gps_latitude", "camera_make", "camera_model"))
    values["metadata_scan_status"] = "ok" if found else "no_metadata"
    values["metadata_scanned_at"] = datetime.now(UTC)
    return values


@dataclass
class _StagedFile:
    path: Path
    client_name: str
    suffix: str
    mime_type: str
    size: int
    checksum: str
    perceptual_hash: str | None = None
    image_metadata: dict = field(default_factory=dict)
    # Nur Videos: Parameter für abgabebox_register_video (Backend-Migration 0410)
    video: dict | None = None


async def _scan_files(paths: list[Path]) -> list[str]:
    """Virenprüfung vom Pfad: bis 100 MB wie bisher (Prozess-Slots), Videos darüber über den
    plattformweiten Einzel-Slot für grosse Scans (gleiche Strategie wie Galerie-Videos im Backend).
    Kein Slot frei oder ClamAV weg → "pending" (Quarantäne, Nachscan abgabebox_rescan)."""
    from app.db import engine

    semaphore = asyncio.Semaphore(2)

    async def scan_one(path: Path) -> str:
        async with semaphore:
            return await asyncio.to_thread(
                scanner.scan_large_file, path, host=settings.clamav_host, port=settings.clamav_port,
                wait_seconds=settings.large_scan_wait_seconds, connect=engine.connect,
            )

    return list(await asyncio.gather(*(scan_one(path) for path in paths)))


def _exceeds_max_files_per_request(file_count: int) -> bool:
    """(Critical, audit finding 2026-08-27): a hard, tenant-config-independent ceiling on how
    many files a single request may contain. assignment.max_files_per_element (checked further
    below in upload(), against the DB) may legitimately be None ("unbegrenzt Dateien"), which
    used to mean there was NO application-level cap on this request at all - only Starlette's
    own default (1000 files/request) stood between one request and a sequential, per-file
    ClamAV scan (each up to a 30s clamd socket timeout) of up to 1000 files, tying up a worker
    for a very long time. This check is independent of max_files_per_element and always applies,
    even when that setting is unbounded. Extracted as its own function (same reasoning as
    _read_upload_within_limit above) so it's directly unit-testable without a full tenant/
    assignment/DB fixture."""
    return file_count > settings.max_files_per_upload_request


# secrets.token_urlsafe(24) - 32 Zeichen URL-safe Base64. Grosszuegig begrenzt, damit ein
# spaeter laengeres Token nicht sofort alle Links bricht; alles andere ist garantiert kein
# Token und wird ohne DB-Zugriff abgelehnt.
_LINK_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def _without_gps(metadata: dict, include_gps: bool) -> dict:
    """Ohne «GPS mitsenden» bleiben die GPS-Spalten leer, auch wenn ein Format übrig bliebe."""
    if include_gps:
        return metadata
    return {key: value for key, value in metadata.items() if not key.startswith("gps_")}


def _get_tenant_or_404(db: Session, link_token: str) -> dict:
    """Resolves the link token (the URL's only credential) to the tenant it belongs to. The
    returned dict carries the link id too, so every later lookup is scoped to what THIS link may
    reach - an unknown/malformed token and a token without any matching Abgabe both end in the
    same 404, revealing nothing about which tenants or Abgaben exist.

    A resolved-but-unbooked tenant (Feature-Gating, 0085_plan_pricing) is a different case: the
    link token itself is real, so a flat 404 would look like a broken/expired link to the
    external participant instead of telling them the club currently has Abgabebox switched off -
    a 403 with FEATURE_DISABLED's clear message instead."""
    if not _LINK_TOKEN_PATTERN.fullmatch(link_token):
        raise NOT_FOUND
    link = repository.get_link_by_token(db, token=link_token)
    if link is None:
        raise NOT_FOUND
    if not repository.is_feature_enabled(db, tenant_id=link["tenant_id"], feature_code="abgabebox"):
        raise FEATURE_DISABLED
    return {"id": link["tenant_id"], "link_id": link["id"]}


def _effective_upload_quota_bytes(tenant_quota_bytes: int | None, global_cap_bytes: int) -> int:
    """Security fix (audit 2026-09-24): the upload quota check used to only compare against
    settings.tenant_storage_quota_mb, a single global value for every tenant - a tenant on a small
    plan could accumulate storage via this public channel far beyond their booked plan+packages.
    The tenant's own effective quota (Tenant.storage_quota_bytes, same value the main backend
    enforces on every other upload path - plan + packages, or a manual override) now always
    applies, capped by the global constant as an absolute ceiling for this public, unauthenticated
    channel. None means the main backend currently treats the tenant as unlimited (see
    recompute_effective_storage_quota) - the global cap still applies in that case."""
    return global_cap_bytes if tenant_quota_bytes is None else min(tenant_quota_bytes, global_cap_bytes)


def _get_assignment_or_404(db: Session, tenant: dict, assignment_slug: str) -> dict:
    # NUL (%00 im Pfad) kann kein gespeicherter Slug enthalten; psycopg lehnt den Parameter sonst
    # mit DataError ab (500 und Eintrag im Fehlerprotokoll für jeden anonymen Aufruf).
    if "\x00" in assignment_slug:
        raise NOT_FOUND
    assignment = repository.get_assignment_by_slug(
        db, tenant_id=tenant["id"], link_id=tenant["link_id"], public_slug=assignment_slug
    )
    if assignment is None:
        raise NOT_FOUND
    return assignment


def _closes_after_upload(assignment: dict, *, files_after_upload: int) -> bool:
    """Ob das Element nach dieser Abgabe automatisch geschlossen wird (submission_assignment.
    auto_close): 'first_upload' immer, 'max_files' sobald max_files_per_element erreicht ist -
    ohne Maximum (unbegrenzt) nie. files_after_upload zaehlt nur die Abgabebox-Dateien, genau wie
    die max_files-Pruefung in upload()."""
    auto_close = assignment.get("auto_close") or "never"
    if auto_close == "first_upload":
        return True
    max_files = assignment.get("max_files_per_element")
    return auto_close == "max_files" and max_files is not None and files_after_upload >= max_files


@router.get("/public/{link_token}/assignments", response_model=list[AssignmentPublic])
def list_assignments(link_token: str, db: Session = Depends(get_db)):
    tenant = _get_tenant_or_404(db, link_token)
    assignments = repository.list_active_assignments(db, tenant_id=tenant["id"], link_id=tenant["link_id"])
    open_assignments = []
    for assignment in assignments:
        if element_resolver.resolve_open_elements(db, assignment):
            open_assignments.append(
                AssignmentPublic(
                    public_slug=assignment["public_slug"],
                    title=assignment["title"],
                    description=assignment["description"],
                )
            )
    return open_assignments


@router.get(
    "/public/{link_token}/assignments/{assignment_slug}",
    response_model=AssignmentDetailPublic,
)
def get_assignment(link_token: str, assignment_slug: str, db: Session = Depends(get_db)):
    tenant = _get_tenant_or_404(db, link_token)
    assignment = _get_assignment_or_404(db, tenant, assignment_slug)
    notice = repository.get_privacy_notice(db) or {}
    return AssignmentDetailPublic(
        public_slug=assignment["public_slug"],
        title=assignment["title"],
        description=assignment["description"],
        allowed_file_types=assignment["allowed_file_types"] or [],
        max_files_per_element=assignment["max_files_per_element"],
        max_file_size_mb=assignment["max_file_size_mb"],
        max_video_size_mb=_video_limit_mb(assignment),
        tenant_name=notice.get("tenant_name"),
        privacy_notice_url=notice.get("privacy_notice_url") or settings.default_privacy_url or None,
    )


@router.get(
    "/public/{link_token}/assignments/{assignment_slug}/elements",
    response_model=list[ElementPublic],
)
def list_elements(link_token: str, assignment_slug: str, db: Session = Depends(get_db)):
    tenant = _get_tenant_or_404(db, link_token)
    assignment = _get_assignment_or_404(db, tenant, assignment_slug)
    elements = element_resolver.resolve_open_elements(db, assignment)
    return [
        ElementPublic(
            element_ref=element["element_ref"],
            label=element["label"],
            window_start=element["window_start"],
            window_end=element["window_end"],
            uploaded_count=element["uploaded_count"],
        )
        for element in elements
    ]


@router.post(
    "/public/{link_token}/assignments/{assignment_slug}/elements/{element_ref}/captcha-verify",
    response_model=CaptchaVerifyResult,
)
async def verify_captcha_for_element(
    request: Request,
    link_token: str,
    assignment_slug: str,
    element_ref: str,
    captcha_solution: str = Form(...),
    db: Session = Depends(get_db),
):
    # DB-Zugriffe im Worker-Thread (Concurrency-Audit CONC-001), siehe app/offload.py.
    return await run_coroutine_in_thread(_verify_captcha_impl, request, link_token, assignment_slug, element_ref, captcha_solution, db)


async def _verify_captcha_impl(request: Request, link_token: str, assignment_slug: str, element_ref: str, captcha_solution: str, db: Session):  # loop-ok: nur über run_coroutine_in_thread
    """Called once when the upload page loads (widget solves automatically), not per upload -
    see upload() below, which accepts the resulting session token instead of a raw
    captcha_solution so a visitor doesn't have to pass the bot-check again for every file."""
    tenant = _get_tenant_or_404(db, link_token)
    assignment = _get_assignment_or_404(db, tenant, assignment_slug)
    element = element_resolver.resolve_single_element(db, assignment, element_ref)
    if element is None:
        raise PublicError(400, "element_closed", "Element ist nicht (mehr) offen")
    if not await verify_captcha(captcha_solution):
        raise PublicError(400, "captcha_invalid", "Captcha ungültig")
    token = mint_captcha_session_token(link_token, assignment_slug, element_ref, client_ip=_client_ip(request))
    return CaptchaVerifyResult(session_token=token, expires_in_seconds=settings.captcha_session_ttl_minutes * 60)


async def _upload_impl(  # loop-ok: nur über run_coroutine_in_thread (upload)
    request: Request,
    link_token: str,
    assignment_slug: str,
    element_ref: str,
    captcha_session_token: str = Form(...),
    files: list[UploadFile] = File(default_factory=list),
    # «GPS-Daten mitsenden» (Datenschutz-Audit Paket 9.3), Standard an. Aus: Standort wird vor dem
    # Speichern aus den Dateien entfernt (gps_strip), alles andere bleibt. Videos: Standort wird
    # immer entfernt (wie in der Galerie); mit «mitsenden» bleiben die Originalwerte nur in der DB.
    include_gps: bool = Form(True),
    db: Session = Depends(get_db),
):
    tenant = _get_tenant_or_404(db, link_token)
    assignment = _get_assignment_or_404(db, tenant, assignment_slug)

    def _log(status: str, error_message: str | None = None) -> None:
        try:
            repository.insert_upload_log(
                db,
                assignment_id=assignment["id"],
                element_ref=element_ref,
                status=status,
                error_message=error_message,
            )
        except Exception:
            # Best effort, aber die Sitzung nicht im Fehlerzustand zurücklassen
            try:
                db.rollback()
            except Exception:
                pass

    # Upload-Verlauf (Backend-Migration 0254): abgelehnte und doppelte Dateien dieser Anfrage als
    # Zeilen im Vorgang der Verwaltung - die öffentliche Antwort bleibt unverändert (Duplikate
    # werden dem Absender weiterhin nicht verraten). Best effort wie _log().
    request_ref = uuid.uuid4()

    def _log_files(rejected: list[tuple[str, str | None, int | None]], upload_id: int | None = None) -> None:
        try:
            repository.insert_file_logs(
                db, assignment_id=assignment["id"], element_ref=element_ref, request_ref=request_ref,
                upload_id=upload_id, files=rejected,
            )
        except Exception as exc:
            # Best effort wie _log(); ohne Dateinamen protokollieren (Security-Review N-4)
            _history_logger.warning("Upload-Verlauf: Datei-Zeilen nicht gespeichert (%s)", type(exc).__name__)
            try:
                db.rollback()
            except Exception:
                pass

    # Fenster/Deadline + "noch offen"-Status IMMER serverseitig neu pruefen, nie dem Client vertrauen.
    element = element_resolver.resolve_single_element(db, assignment, element_ref)
    if element is None:
        _log("element_closed", "Element ist nicht (mehr) offen")
        raise PublicError(400, "element_closed", "Element ist nicht (mehr) offen")

    # 401 statt 400: das Frontend unterscheidet daran "Sicherheitscheck abgelaufen, bitte neu
    # verifizieren" (Widget erneut ausloesen) von den echten Validierungsfehlern unten (400).
    if not verify_captcha_session_token(captcha_session_token, link_token, assignment_slug, element_ref, client_ip=_client_ip(request)):
        _log("captcha_failed", "Bot-Verifikation fehlgeschlagen oder Sicherheitscheck abgelaufen")
        raise PublicError(401, "captcha_expired", "Sicherheitscheck abgelaufen - bitte kurz warten")

    if not files:
        _log("validation_failed", "Keine Datei ausgewählt")
        raise PublicError(400, "no_file", "Keine Datei ausgewählt")

    # Checked before anything about any of `files` is read or scanned - see
    # _exceeds_max_files_per_request's docstring above.
    if _exceeds_max_files_per_request(len(files)):
        # Vor dem Lesen abgelehnt: eine Zeile für die Anfrage statt einer je Datei (Security-Review M-1)
        _log_files([("rule_violation", files[0].filename, None)])
        _log(
            "validation_failed",
            f"Zu viele Dateien in einer Anfrage ({len(files)}, max. {settings.max_files_per_upload_request})",
        )
        raise PublicError(
            400,
            "too_many_files_request",
            f"Maximal {settings.max_files_per_upload_request} Dateien pro Anfrage erlaubt",
            params={"max": settings.max_files_per_upload_request},
        )

    def _still_accepting() -> bool:
        """Entscheid E8: vor dem Speichern erneut prüfen, ob Link, Abgabe und Element noch gelten."""
        return _upload_target_still_valid(
            db, link_token=link_token, assignment_slug=assignment_slug, element_ref=element_ref,
            tenant=tenant, assignment=assignment, element=element,
        )

    # Eigenes Staging-Verzeichnis je Anfrage (Name vom Server, nie aus dem Dateinamen), am Ende
    # immer gelöscht - auch bei Fehlern und Ablehnungen.
    staging_dir = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="upload-", dir=_staging_root()))
    try:
        return await _process_upload(
            db, request_ref=request_ref, tenant=tenant, assignment=assignment, element=element, element_ref=element_ref,
            files=files, include_gps=include_gps, staging_dir=staging_dir, log=_log, log_files=_log_files,
            still_accepting=_still_accepting,
        )
    except InsufficientStorage:
        _log("validation_failed", "Zu wenig freier Speicher für den Upload")
        raise PublicError(507, "insufficient_storage", "Zu wenig freier Speicher für den Upload") from None
    finally:
        await asyncio.to_thread(shutil.rmtree, staging_dir, True)


UPLOAD_DISCARDED = "Die Abgabe ist nicht mehr erreichbar - die Dateien wurden nicht gespeichert"


def _upload_target_still_valid(
    db: Session, *, link_token: str, assignment_slug: str, element_ref: str, tenant: dict, assignment: dict, element: dict,
) -> bool:
    """Entscheid E8 (1.15): ein Upload kann Minuten dauern (Staging, Virenscan). Wurde in der Zeit
    die Abgabe deaktiviert, vom Link genommen, der Link entzogen bzw. neu erzeugt, die Abgabebox
    abbestellt oder das Element geschlossen bzw. sein Zeitfenster beendet, wird nichts gespeichert.
    Dieselben Prüfungen wie am Anfang der Anfrage, mit frischen Daten; Schliessen und Löschen
    prüft insert_full_upload zusätzlich unter dem Element-Lock."""
    try:
        current_tenant = _get_tenant_or_404(db, link_token)
        current_assignment = _get_assignment_or_404(db, current_tenant, assignment_slug)
    except PublicError:
        return False
    if current_tenant.get("id") != tenant.get("id") or current_tenant.get("link_id") != tenant.get("link_id"):
        return False
    if current_assignment.get("id") != assignment.get("id"):
        return False
    current_element = element_resolver.resolve_single_element(db, current_assignment, element_ref)
    return current_element is not None and repository.element_key(current_element) == repository.element_key(element)


async def _delete_moved(db: Session, saved_files: list[dict]) -> None:  # loop-ok: nur über run_coroutine_in_thread (upload)
    """Schon in den regulären Speicher verschobene Dateien eines gescheiterten Uploads löschen:
    dort räumt kein Cleanup auf, ohne Datenbankzeile blieben sie als Personendaten ohne Besitzer.
    Was noch in der Quarantäne liegt, entfernt deren Cleanup (nirgends referenziert)."""
    for f in saved_files:
        if f.get("scan_status") != "clean":
            continue
        try:
            await asyncio.to_thread(delete_object, db, f["storage_path"])
            db.commit()
        except Exception as exc:
            _history_logger.warning("Verschobene Datei nicht gelöscht (%s)", type(exc).__name__)
            db.rollback()
            # Im Fehlerprotokoll sichtbar machen: dort bleibt die Datei ohne Datenbankzeile liegen
            # (etwa bei einer Schreibsperre während Wartung) und muss von Hand entfernt werden.
            try:
                repository.insert_error_log(
                    db, tenant_id=None, request_method=None, request_path=None, status_code=None,
                    error_type="orphaned_upload_file",
                    error_message=f"Verschobene Datei eines gescheiterten Uploads nicht gelöscht ({type(exc).__name__}): {f['storage_path']}",
                    traceback=None,
                )
            except Exception as log_exc:  # noqa: BLE001 - best effort, der Upload scheitert ohnehin
                _history_logger.warning("Fehlerprotokoll nicht geschrieben (%s)", type(log_exc).__name__)
                db.rollback()


async def _discard_quarantined(db: Session, quarantine_files: list[dict]) -> None:  # loop-ok: nur über run_coroutine_in_thread (upload)
    """Quarantäne-Dateien eines verworfenen Uploads löschen (best effort: Reste entfernt der
    Quarantäne-Cleanup, da sie nirgends referenziert sind)."""
    for f in quarantine_files:
        try:
            await asyncio.to_thread(delete_object, db, f["storage_path"])
            db.commit()
        except Exception as exc:
            # Best effort (Quarantäne-Cleanup räumt Reste); nur der Typ, keine Pfade
            _history_logger.warning("Quarantäne-Datei nicht gelöscht (%s)", type(exc).__name__)
            db.rollback()


async def _stage_all(  # loop-ok: nur über run_coroutine_in_thread (upload)
    files: list[UploadFile], *, assignment: dict, include_gps: bool, staging_dir: Path, log, log_files,
) -> list[_StagedFile]:
    """Schritt 0: jede Datei einzeln prüfen und aufs Staging streamen. Endung, Grösse (Dokumente und
    Bilder max_file_size_mb, Videos max_video_size_mb bis 1 GiB), Inhalt passend zur Endung
    (Signatur), GPS. Videos: Box-Parser (nur ftyp/moov, nie die Mediendaten), Standort an Ort und
    Stelle entfernen (gleiche Länge), Dauer/Abmessungen/Datum/Kamera."""
    allowed_types = {str(t).lower().lstrip(".") for t in (assignment["allowed_file_types"] or [])}
    max_bytes = assignment["max_file_size_mb"] * 1024 * 1024
    video_limit_mb = _video_limit_mb(assignment)
    staged: list[_StagedFile] = []
    total_bytes_read = 0
    for position, upload_file in enumerate(files):
        suffix = Path(upload_file.filename or "").suffix.lower().lstrip(".")
        if allowed_types and suffix not in allowed_types:
            log_files([("unsupported_format", upload_file.filename, upload_file.size)])
            log("validation_failed", f"Dateityp nicht erlaubt: .{suffix}")
            raise PublicError(400, "file_type_not_allowed", f"Dateityp '.{suffix}' nicht erlaubt", params={"extension": suffix})
        is_video = suffix in VIDEO_EXTENSIONS
        if is_video and video_limit_mb <= 0:
            log_files([("unsupported_format", upload_file.filename, upload_file.size)])
            log("validation_failed", "Videos sind derzeit abgeschaltet")
            raise PublicError(400, "videos_disabled", "Videos können derzeit nicht eingereicht werden")
        limit_mb = video_limit_mb if is_video else assignment["max_file_size_mb"]
        limit_bytes = video_limit_mb * 1024 * 1024 if is_video else max_bytes
        target = staging_dir / f"{position}.upload"
        # H11: begrenzt kopieren, nie die ganze Datei in den Speicher. Bekannte Grösse (Multipart-
        # Parser) zuerst - eine schon als zu gross bekannte Datei wird gar nicht erst kopiert.
        size = None
        if upload_file.size is None or upload_file.size <= limit_bytes:
            size = await asyncio.to_thread(_stage_upload, upload_file.file, target, limit_bytes)
        # Temporäre Datei des Multipart-Parsers sofort freigeben: belegt sonst bis zum Ende der
        # Anfrage dieselben Bytes ein zweites Mal auf der Platte.
        await upload_file.close()
        if size is None:
            log_files([("too_large", upload_file.filename, upload_file.size)])
            log("validation_failed", f"Datei zu gross: {upload_file.filename} (max. {limit_mb} MB)")
            raise PublicError(400, "file_too_large", f"Datei zu gross (max. {limit_mb} MB)", params={"maxMb": limit_mb})
        total_bytes_read += size
        if total_bytes_read > MAX_UPLOAD_REQUEST_BYTES:
            log_files([("too_large", upload_file.filename, size)])
            log("validation_failed", f"Upload insgesamt zu gross ({total_bytes_read // 1024 // 1024} MB)")
            raise PublicError(400, "upload_too_large", "Upload insgesamt zu gross")
        head = await asyncio.to_thread(_read_head, target)
        client_name = upload_file.filename or "datei"
        if is_video:
            # Server-seitiger MIME-Typ aus der Signatur (nie Content-Type oder Endung des Clients)
            mime_type = video_container.sniff_video_mime(head)
            if mime_type is None:
                log_files([("unsupported_format", upload_file.filename, size)])
                log("validation_failed", f"Dateiinhalt passt nicht zur Endung: .{suffix}")
                raise PublicError(400, "content_mismatch", f"Dateiinhalt passt nicht zur angegebenen Endung '.{suffix}'", params={"extension": suffix})
            try:
                info = await asyncio.to_thread(video_container.parse_video_file, target)
                # Standort immer entfernen (Videos-Plan 2.6): die Datei im Staging ist unsere Kopie
                await asyncio.to_thread(video_container.strip_location_in_place, target, info.location_regions)
            except (video_container.ContainerError, struct.error):
                # Nicht lesbar (erwartet, kein Programmfehler): ablehnen, sonst wäre nicht sicher,
                # dass kein Standort gespeichert wird
                log_files([("unsupported_format", upload_file.filename, size)])
                log("validation_failed", "Video konnte nicht gelesen werden")
                raise PublicError(400, "video_unreadable", "Video konnte nicht gelesen werden") from None
            regions = info.location_regions
            video = {
                "duration_ms": info.duration_ms,
                "rotation": info.rotation,
                "width": info.width,
                "height": info.height,
                "has_telemetry": info.has_telemetry,
                "meta_regions": {
                    **({"location": [region.as_json(keep_original=include_gps) for region in regions]} if regions else {}),
                    # «GPS nicht mitsenden»: Spuren (Telemetrie, nicht erkannte Metadaten) erhält niemand
                    **({"location_withheld": True} if not include_gps else {}),
                },
            }
            staged.append(_StagedFile(
                path=target, client_name=client_name, suffix=suffix, mime_type=mime_type, size=size,
                checksum=await asyncio.to_thread(_sha256_of_file, target),
                image_metadata=_video_metadata(info, include_gps=include_gps), video=video,
            ))
            continue
        if not _content_matches_extension(head, suffix):
            log_files([("unsupported_format", upload_file.filename, size)])
            log("validation_failed", f"Dateiinhalt passt nicht zur Endung: .{suffix}")
            raise PublicError(400, "content_mismatch", f"Dateiinhalt passt nicht zur angegebenen Endung '.{suffix}'", params={"extension": suffix})
        # Server-derived mime type, never the client-sent Content-Type header - see comment above.
        mime_type = _EXTENSION_MIME_MAP.get(suffix, "application/octet-stream")
        if not include_gps:
            # Vor Duplikat-Prüfung, Hash und Quarantäne: gespeichert wird nur die Fassung ohne Standort.
            await asyncio.to_thread(_strip_gps_file, target, mime_type)
            size = target.stat().st_size
        metadata: dict = {}
        if mime_type in _IMAGE_MIME_TYPES:
            content = await asyncio.to_thread(target.read_bytes)
            # Über den Parser-Dienst (Socket, blockierend) - nicht im Event-Loop
            metadata = _without_gps(await asyncio.to_thread(image_metadata.extract, content), include_gps)
            del content
        staged.append(_StagedFile(
            path=target, client_name=client_name, suffix=suffix, mime_type=mime_type, size=size,
            checksum=await asyncio.to_thread(_sha256_of_file, target), image_metadata=metadata,
        ))
    return staged


async def _precheck_before_scan(  # loop-ok: nur über run_coroutine_in_thread (upload)
    db: Session, *, tenant: dict, assignment: dict, element: dict, items: list[_StagedFile], log, log_files,
) -> None:
    incoming = sum(item.size for item in items)
    tenant_quota_bytes = repository.get_tenant_storage_quota_bytes(db, tenant_id=tenant["id"])
    if tenant_quota_bytes is not None and repository.get_tenant_storage_usage_bytes(db, tenant_id=tenant["id"]) + incoming > tenant_quota_bytes:
        log_files([("quota_exceeded", item.client_name, item.size) for item in items])
        log("validation_failed", "Speicherkontingent der Organisation erreicht")
        raise PublicError(400, "storage_limit", "Speicherkontingent der Organisation erreicht")
    quota_bytes = settings.tenant_storage_quota_mb * 1024 * 1024
    if await asyncio.to_thread(tenant_storage_bytes, db, tenant["id"]) + incoming > quota_bytes:
        log_files([("quota_exceeded", item.client_name, item.size) for item in items])
        log("validation_failed", f"Speicherlimit des Mandanten erreicht (max. {quota_bytes // 1024 // 1024} MB)")
        raise PublicError(400, "storage_limit", "Speicherlimit erreicht - bitte die Organisation kontaktieren")
    if repository.latest_status_by_element(db, assignment_id=assignment["id"]).get(repository.element_key(element)) == "closed":
        log("element_closed", "Element ist nicht (mehr) offen")
        raise PublicError(400, "element_closed", "Element ist nicht (mehr) offen")
    max_files = assignment["max_files_per_element"]
    if max_files is not None:
        already = repository.count_files_by_element(db, assignment_id=assignment["id"]).get(repository.element_key(element), 0)
        if already + len(items) > max_files:
            remaining = max(0, max_files - already)
            log_files([("rule_violation", item.client_name, item.size) for item in items])
            log("validation_failed", f"Zu viele Dateien (max. {max_files} insgesamt, {remaining} noch möglich)")
            raise PublicError(
                400, "too_many_files_total", f"Maximal {max_files} Dateien insgesamt erlaubt ({remaining} noch möglich)",
                params={"maxFiles": max_files, "remaining": remaining},
            )


async def _process_upload(  # loop-ok: nur über run_coroutine_in_thread (upload)
    db: Session, *, request_ref, tenant: dict, assignment: dict, element: dict, element_ref: str,
    files: list[UploadFile], include_gps: bool, staging_dir: Path, log, log_files, still_accepting=None,
):
    _log, _log_files = log, log_files
    max_files = assignment["max_files_per_element"]
    contents = await _stage_all(
        files, assignment=assignment, include_gps=include_gps, staging_dir=staging_dir, log=log, log_files=log_files
    )

    _log("upload_received", f"{len(contents)} Datei(en) empfangen")

    # Virenscan vor dem Upload-Lock des Vereins, vom Staging (Concurrency-Audit CONC-008):
    # vorher lief ClamAV (bis 60 s je Datei) unter dem Lock, und alle anderen Uploads des Vereins -
    # auch Galerie und Protokollbilder im Backend - warteten so lange. Reihenfolge der Ablage
    # bleibt: zuerst Quarantäne, nach sauberem Ergebnis verschieben.
    # Bekannte identische Einreichungen werden vorab aussortiert (nicht gescannt); unter dem Lock
    # wird unten erneut geprüft. Nur zwei gleichzeitige identische Einreichungen werden dadurch
    # ggf. beide gescannt - gespeichert wird weiterhin nur eine.
    known_checksums = repository.list_checksums_for_element(
        db, assignment_id=assignment["id"], event_id=element["event_id"], list_entry_id=element["list_entry_id"],
        manual_element_id=element.get("manual_element_id"),
    )
    known_checksums = set(known_checksums)
    to_scan: list[_StagedFile] = []
    for item in contents:
        if item.checksum not in known_checksums:  # auch Duplikate innerhalb dieser Einreichung
            known_checksums.add(item.checksum)
            to_scan.append(item)
    if to_scan:
        # Vorprüfung ohne Lock, VOR der teuren Virenprüfung (Security-Review 1.10, M3): ein Upload,
        # der am Kontingent, an der Höchstzahl oder an einem geschlossenen Element scheitert, belegt
        # nie ClamAV bzw. den plattformweiten Slot für grosse Scans. Massgebend bleibt die Prüfung
        # unter dem Lock weiter unten.
        await _precheck_before_scan(db, tenant=tenant, assignment=assignment, element=element, items=to_scan, log=_log, log_files=_log_files)
    prescan = await _scan_files([item.path for item in to_scan]) if to_scan else []
    scan_by_checksum = {item.checksum: status for item, status in zip(to_scan, prescan)}

    # Hold across checksum lookup, quarantine and the final database commit.
    async with serialized_upload(tenant["id"]):
        # Identical submissions are silently acknowledged, before image decoding or ClamAV.
        # Keep the received count stable so the public response does not reveal duplicates.
        files_received = len(contents)
        existing_checksums = repository.list_checksums_for_element(
            db, assignment_id=assignment["id"], event_id=element["event_id"], list_entry_id=element["list_entry_id"],
            manual_element_id=element.get("manual_element_id"),
        )
        unique_contents: list[_StagedFile] = []
        duplicates: list[tuple[str, str | None, int | None]] = []
        for item in contents:
            if item.checksum not in existing_checksums:
                unique_contents.append(item)
                existing_checksums.add(item.checksum)
            else:
                duplicates.append(("duplicate_exact", item.client_name, item.size))
        contents = unique_contents
        if not contents:
            _log_files(duplicates)
            return UploadResult(ok=True, files_received=files_received)

        # Bild-Aehnlichkeitspruefung (Perceptual Hash): nur Warnung, blockiert nicht - siehe
        # _compute_perceptual_hash. Nur innerhalb dieser Abgabe (Security-Audit SEC-011): ein
        # mandantenweiter Vergleich verriet anonymen Link-Inhabern, ob ein Foto im Verein existiert.
        for item in contents:
            item.perceptual_hash = await asyncio.to_thread(_compute_perceptual_hash, item.path, item.mime_type)
        tenant_image_hashes = [phash for _id, phash in repository.list_assignment_image_hashes(db, assignment_id=assignment["id"])]
        image_duplicate_files: list[str] = []
        for i, item in enumerate(contents):
            if item.perceptual_hash is None:
                continue
            other_hashes_in_request = [other.perceptual_hash for j, other in enumerate(contents) if other.perceptual_hash is not None and j != i]
            if _has_close_perceptual_match(item.perceptual_hash, tenant_image_hashes + other_hashes_in_request):
                image_duplicate_files.append(item.client_name)

        tenant_quota_bytes = repository.get_tenant_storage_quota_bytes(db, tenant_id=tenant["id"])
        quota_bytes = settings.tenant_storage_quota_mb * 1024 * 1024

        def _slugify(text: str) -> str:
            text = text.lower()
            text = re.sub(r"[äÄ]", "ae", text); text = re.sub(r"[öÖ]", "oe", text)
            text = re.sub(r"[üÜ]", "ue", text); text = re.sub(r"ß", "ss", text)
            return re.sub(r"[^a-z0-9]+", "-", text).strip("-")

        # Schweizer Datum wie Fenster und Fristen (element_resolver.local_today), nicht UTC: sonst
        # trug eine Abgabe kurz nach Mitternacht das Datum des Vortags im Namen.
        date_str = element_resolver.local_today().strftime("%Y%m%d")
        assignment_slug = _slugify(assignment["title"])
        element_slug = _slugify(element.get("label") or element_ref)

        # H12: quota check + Step 1 (writing to quarantine, which is what actually changes what
        # tenant_storage_bytes() sees) both happen inside a per-tenant advisory lock so two
        # near-simultaneous uploads for the same tenant can't both pass the check before either has
        # written its bytes (TOCTOU) - see db.tenant_upload_lock for the full rationale,
        # including why this is a cross-process Postgres lock and not an in-process asyncio.Lock.
        quarantine_files: list[dict] = []
        with tenant_upload_lock(tenant["id"]):
            existing_checksums_locked = repository.list_checksums_for_element(
                db, assignment_id=assignment["id"], event_id=element["event_id"], list_entry_id=element["list_entry_id"],
                manual_element_id=element.get("manual_element_id"),
            )
            duplicates += [
                ("duplicate_exact", item.client_name, item.size) for item in contents if item.checksum in existing_checksums_locked
            ]
            contents = [item for item in contents if item.checksum not in existing_checksums_locked]
            if not contents:
                _log_files(duplicates)
                return UploadResult(ok=True, files_received=files_received)
            incoming_bytes = sum(item.size for item in contents)

            # (Medium, audit finding 2026-08-27): tenant_storage_bytes() walks the object register
            # for this tenant - run off the event loop via asyncio.to_thread, while holding the
            # cross-process tenant_upload_lock above.
            total_usage = repository.get_tenant_storage_usage_bytes(db, tenant_id=tenant["id"])
            if tenant_quota_bytes is not None and total_usage + incoming_bytes > tenant_quota_bytes:
                _log_files([("quota_exceeded", item.client_name, item.size) for item in contents])
                _log("validation_failed", "Speicherkontingent der Organisation erreicht")
                raise PublicError(400, "storage_limit", "Speicherkontingent der Organisation erreicht")
            if await asyncio.to_thread(tenant_storage_bytes, db, tenant["id"]) + incoming_bytes > quota_bytes:
                _log_files([("quota_exceeded", item.client_name, item.size) for item in contents])
                _log("validation_failed", f"Speicherlimit des Mandanten erreicht (max. {quota_bytes // 1024 // 1024} MB)")
                raise PublicError(400, "storage_limit", "Speicherlimit erreicht - bitte die Organisation kontaktieren")

            # Authoritative re-check of max_files_per_element, now inside the same per-tenant
            # lock the quota check above uses (audit finding, 2026-08-25) - this is what
            # actually closes the TOCTOU the early check above can't: no other upload for this
            # tenant can be mid-write while this re-count runs, so "already_uploaded" here is
            # guaranteed accurate at the moment this request commits to writing its own files.
            # Ebenfalls im Lock neu pruefen: eine parallele Abgabe kann das Element inzwischen
            # automatisch geschlossen haben (auto_close), nachdem resolve_single_element oben noch
            # "offen" gesehen hat.
            # Auch von Hand geschlossen (Verwaltung) - nicht nur auto_close. Die endgültige Prüfung
            # macht insert_full_upload unter dem Element-Lock.
            latest_status = repository.latest_status_by_element(db, assignment_id=assignment["id"]).get(
                repository.element_key(element)
            )
            if latest_status == "closed":
                _log("element_closed", "Element ist nicht (mehr) offen")
                raise PublicError(400, "element_closed", "Element ist nicht (mehr) offen")

            already_uploaded = 0
            if max_files is not None:
                already_uploaded = repository.count_files_by_element(db, assignment_id=assignment["id"]).get(
                    repository.element_key(element), 0
                )
                if already_uploaded + len(contents) > max_files:
                    remaining = max(0, max_files - already_uploaded)
                    _log_files([("rule_violation", item.client_name, item.size) for item in contents])
                    _log("validation_failed", f"Zu viele Dateien (max. {max_files} insgesamt, {remaining} noch möglich)")
                    raise PublicError(
                        400,
                        "too_many_files_total",
                        f"Maximal {max_files} Dateien insgesamt erlaubt ({remaining} noch möglich)",
                        params={"maxFiles": max_files, "remaining": remaining},
                    )

            # Step 1: Save ALL files to quarantine first — nothing ever enters regular storage unscanned.
            # Vom Staging gestreamt (Objektspeicher-Client, bei S3 Multipart), nie ganz im Speicher.
            for i, item in enumerate(contents):
                suffix = f".{item.suffix}" if item.suffix else ""
                try:
                    # Objektspeicher-I/O (bei S3 ein Netzwerk-Upload mit Retries) nie im Event-Loop
                    # (S3-004); die Session wird währenddessen von nichts anderem benutzt.
                    q_path, checksum = await asyncio.to_thread(
                        save_to_quarantine, db, item.path, tenant_id=tenant["id"], assignment_id=assignment["id"], suffix=suffix,
                        sha256=item.checksum,
                    )
                except StorageWriteFenced:
                    # Cutover/Wartung: erwartet, kein Fehler - 503 mit Retry-After (Handler in main.py).
                    _log("upload_error", "Speichern kurz gesperrt (Wartung)")
                    raise
                except Exception as exc:
                    _log("upload_error", f"Quarantäne-Speicherung fehlgeschlagen: {exc}")
                    raise PublicError(500, "save_failed", "Datei konnte nicht gespeichert werden") from exc
                counter = f"_{i+1}" if len(contents) > 1 else ""
                display_name = f"{assignment_slug}_{element_slug}_{date_str}{counter}{suffix}"
                quarantine_files.append({
                    "tenant_id": tenant["id"],
                    "original_name": display_name,
                    "mime_type": item.mime_type,
                    "storage_path": q_path,
                    "file_size_bytes": item.size,
                    "checksum_sha256": checksum or item.checksum,
                    "perceptual_hash": item.perceptual_hash,
                    "image_metadata": item.image_metadata,
                    "video": item.video,
                    "_checksum": item.checksum,
                    "_path": item.path,
                    "_client_name": item.client_name,
                })

        # _log() committet die Session (repository.insert_upload_log) - damit endet die
        # Schreibtransaktion samt FOR-SHARE-Lock auf storage_state vor dem Scan; ein Cutover wartet
        # nie auf ClamAV.
        _log("quarantined", "In Quarantäne gespeichert, Scan wird gestartet")

        # Step 2: Scan every file via ClamAV stream (vorab gescannt, s. o.). Selten: eine bei der
        # Vorprüfung bekannte Datei wurde inzwischen gelöscht und ist jetzt neu - die wird hier
        # nachgescannt.
        unscanned = [f for f in quarantine_files if f["_checksum"] not in scan_by_checksum]
        if unscanned:
            late = await _scan_files([f["_path"] for f in unscanned])
            scan_by_checksum.update({f["_checksum"]: status for f, status in zip(unscanned, late)})
        scan_results = [scan_by_checksum[f["_checksum"]] for f in quarantine_files]

        # Step 3: Infected → delete quarantine files, reject upload.
        if "infected" in scan_results or "error" in scan_results:
            # Rest bleibt in der Quarantäne und wird vom Cleanup-Loop entfernt.
            await _discard_quarantined(db, quarantine_files)
            _log_files([
                ("infected" if status == "infected" else "scan_failed", f["_client_name"], f["file_size_bytes"])
                for f, status in zip(quarantine_files, scan_results)
                if status in ("infected", "error")
            ])
            if "error" in scan_results and "infected" not in scan_results:
                _log("scan_error", "Virenprüfung konnte nicht abgeschlossen werden")
                raise PublicError(422, "scan_failed", "Datei konnte nicht auf Schadsoftware geprüft werden")
            _log("scan_infected", "Schadware gefunden – Upload abgelehnt")
            raise PublicError(400, "malware", "Eine oder mehrere Dateien wurden als Schadware eingestuft")

        # Per-file, not a single overall_scan applied to the whole batch (audit finding,
        # 2026-08-25) - ClamAV being unreachable for just one file out of several used to hold
        # every file in this request back in quarantine, including ones that scanned cleanly,
        # instead of only the one actually still pending.
        any_pending = "pending" in scan_results

        # Entscheid E8: vor dem Verschieben (solange alles noch in der Quarantäne liegt) prüfen, ob
        # Link, Abgabe und Element noch gelten - sonst verwerfen und das dem Absender melden.
        if still_accepting is not None and not still_accepting():
            await _discard_quarantined(db, quarantine_files)
            _log("element_closed", "Abgabe oder Link während des Uploads geändert - nicht gespeichert")
            raise PublicError(409, "upload_discarded", UPLOAD_DISCARDED)

        # Step 4: Clean → move from quarantine to regular storage before DB insert; pending
        # stays in quarantine untouched (the rescan sweep resolves it later).
        saved_files: list[dict] = []
        for f, status in zip(quarantine_files, scan_results):
            file_info = {k: v for k, v in f.items() if not k.startswith("_")}
            file_info["scan_status"] = status
            if status == "clean":
                try:
                    file_info["storage_path"] = await asyncio.to_thread(move_from_quarantine, db, f["storage_path"])
                except StorageWriteFenced:
                    await _delete_moved(db, saved_files)
                    _log("upload_error", "Speichern kurz gesperrt (Wartung)")
                    raise
                except Exception as exc:
                    await _delete_moved(db, saved_files)
                    _log("upload_error", f"Dateiverschiebung fehlgeschlagen: {exc}")
                    raise PublicError(500, "save_failed", "Datei konnte nicht verschoben werden") from exc
            saved_files.append(file_info)

        if not any_pending:
            _log("moved_to_storage", "Aus Quarantäne in die Abgabe verschoben")

        # Step 5: Single DB transaction (Videos samt video_asset für den media-worker).
        close_after = _closes_after_upload(assignment, files_after_upload=already_uploaded + len(saved_files))
        try:
            upload_id = repository.insert_full_upload(
                db,
                assignment_id=assignment["id"],
                event_id=element["event_id"],
                list_entry_id=element["list_entry_id"],
                manual_element_id=element.get("manual_element_id"),
                files=saved_files,
                close_after=close_after,
                link_id=tenant.get("link_id"),
                max_files=max_files,
            )
        except Exception as exc:
            closed_meanwhile = isinstance(exc, repository.ElementClosedError)
            # M16: files were already moved out of quarantine (Step 4) before this insert, and
            # regular storage - unlike quarantine/ - has no age-based cleanup loop at all (see
            # cleanup_stale_quarantine_files's docstring in storage.py), so a failed insert here
            # would otherwise leave them on disk forever with no DB row and no reaper to catch
            # them. Delete them back out rather than reordering Step 4/5 (which would need the
            # DB row to exist before the file is confirmed moved, trading one orphan class for
            # another - a DB row pointing at a file that never made it out of quarantine).
            db.rollback()
            # Wie beim gescheiterten Verschieben: eine nicht löschbare Datei steht im Fehlerprotokoll
            await _delete_moved(db, saved_files)
            if isinstance(exc, repository.UploadDiscardedError):
                _log("element_closed", "Abgabe oder Link während des Uploads geändert - nicht gespeichert")
                raise PublicError(409, "upload_discarded", UPLOAD_DISCARDED) from None
            if isinstance(exc, repository.TooManyFilesError):
                remaining = max(0, exc.max_files - exc.already)
                _log("validation_failed", f"Zu viele Dateien (max. {exc.max_files} insgesamt, {remaining} noch möglich)")
                raise PublicError(
                    400,
                    "too_many_files_total",
                    f"Maximal {exc.max_files} Dateien insgesamt erlaubt ({remaining} noch möglich)",
                    params={"maxFiles": exc.max_files, "remaining": remaining},
                ) from None
            if closed_meanwhile:
                _log("element_closed", "Element wurde während des Uploads geschlossen")
                # erwarteter Fall (kein Programmfehler), daher nicht ins Fehlerprotokoll
                raise PublicError(400, "element_closed", "Element ist nicht (mehr) offen") from None
            _log("upload_error", f"Datenbankfehler: {exc}")
            raise

        if duplicates:
            _log_files(duplicates, upload_id=upload_id)
        if any_pending:
            pending_count = sum(1 for status in scan_results if status == "pending")
            _log("scan_pending", f"ClamAV nicht erreichbar – {pending_count} von {len(scan_results)} Datei(en) in Quarantäne")
        if any(status == "clean" for status in scan_results):
            _log("scan_clean")
        _log("submitted", "Freigegeben")
        return UploadResult(
            ok=True, files_received=files_received, image_duplicate_files=image_duplicate_files, element_closed=close_after
        )


CAPTCHA_SESSION_HEADER = "X-Abgabebox-Captcha-Session"
_UPLOAD_PATH = re.compile(r"^/api/public/([^/]+)/assignments/([^/]+)/elements/([^/]+)/upload/?$")


def upload_link_token(scope) -> str | None:
    """Link-Token eines Upload-Pfads (für die Grenze je Link der Upload-Annahme)."""
    match = _UPLOAD_PATH.match(scope.get("path", ""))
    return match.group(1) if match else None


_PROCESSING_SLOTS: dict[int, asyncio.Semaphore] = {}


def _processing_semaphore() -> asyncio.Semaphore:
    """Knappe Plätze für die Verarbeitung (Staging, Prüfsummen, Virenprüfung, Ablage) je Worker,
    ABGABEBOX_UPLOAD_CONCURRENCY. Seit 1.10 (Security-Review M1) erst nach dem Empfang belegt: ein
    langsamer Absender hält beim Hochladen keinen davon fest."""
    loop_id = id(asyncio.get_running_loop())
    if loop_id not in _PROCESSING_SLOTS:
        _PROCESSING_SLOTS[loop_id] = asyncio.Semaphore(settings.upload_concurrency)
    return _PROCESSING_SLOTS[loop_id]


UPLOAD_BUSY = "Gerade werden andere Dateien verarbeitet - bitte gleich erneut versuchen"


def _admission_precheck_sync(scope) -> PublicError | None:
    """Link-Token, Abgabe und Captcha-Sitzung eines Uploads, bevor er einen Platz belegt oder ein
    Byte des Bodys gelesen wird (Security-Review 1.10, UploadAdmissionMiddleware). Gleiche
    Antworten wie die Route (404/403/401), damit nichts über Links verraten wird."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    match = _UPLOAD_PATH.match(scope.get("path", ""))
    if match is None:
        # Kein bekannter Upload-Pfad: abweisen, bevor ein Platz belegt wird (fail closed)
        return NOT_FOUND
    link_token, assignment_slug, element_ref = match.groups()
    request = Request(scope)
    try:
        with SessionLocal() as db:
            tenant = _get_tenant_or_404(db, link_token)
            assignment = _get_assignment_or_404(db, tenant, assignment_slug)
            token = request.headers.get(CAPTCHA_SESSION_HEADER, "")
            if not verify_captcha_session_token(token, link_token, assignment_slug, element_ref, client_ip=_client_ip(request)):
                try:
                    # Nur für tatsächlich offene Elemente protokollieren: ohne Captcha-Lösung und vor jeder
                    # Grenze liesse sich der Verlauf sonst mit beliebigen element_ref (bis URL-Länge) füllen.
                    if element_resolver.resolve_single_element(db, assignment, element_ref) is not None:
                        repository.insert_upload_log(
                            db, assignment_id=assignment["id"], element_ref=element_ref, status="captcha_failed",
                            error_message="Bot-Verifikation fehlgeschlagen oder Sicherheitscheck abgelaufen",
                        )
                except Exception as exc:
                    # Best effort wie _log() in _upload_impl
                    _history_logger.warning("Upload-Verlauf: Captcha-Ablehnung nicht gespeichert (%s)", type(exc).__name__)
                return PublicError(401, "captcha_expired", "Sicherheitscheck abgelaufen - bitte kurz warten")
    except PublicError as error:
        return error
    except PoolTimeout:
        return PublicError(503, "db_busy", "Die Abgabebox ist gerade ausgelastet. Bitte gleich erneut versuchen.",
                           headers={"Retry-After": "5"})
    return None


async def admission_precheck(scope):
    from starlette.responses import JSONResponse

    error = await asyncio.to_thread(_admission_precheck_sync, scope)
    if error is None:
        return None
    return JSONResponse(error.body(), error.status_code, headers=error.headers)


@router.post(
    "/public/{link_token}/assignments/{assignment_slug}/elements/{element_ref}/upload",
    response_model=UploadResult,
)
async def upload(
    request: Request,
    link_token: str,
    assignment_slug: str,
    element_ref: str,
    files: list[UploadFile] = File(default_factory=list),
    # «GPS-Daten mitsenden» (Datenschutz-Audit Paket 9.3), Standard an - siehe _upload_impl.
    include_gps: bool = Form(True),
    # Captcha-Sitzung als Header (Security-Review 1.10): die Upload-Annahme prüft sie vor dem
    # ersten Byte des Bodys (admission_precheck); hier wird sie zur Sicherheit erneut geprüft.
    captcha_session_token: str = Header("", alias=CAPTCHA_SESSION_HEADER),
    db: Session = Depends(get_db),
):
    """Öffentlicher Upload. Die ganze Verarbeitung (Prüfsummen, Quarantäne, ClamAV, Commit) läuft
    in einem Worker-Thread (Concurrency-Audit CONC-001) - sie mischt synchrone DB-Zugriffe mit
    awaits und blockierte vorher den Event-Loop des ganzen Workers für alle Mandanten."""
    busy = False
    semaphore = _processing_semaphore()
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=max(settings.upload_slot_wait_seconds, 0.001))
    except asyncio.TimeoutError:
        raise PublicError(503, "upload_busy", UPLOAD_BUSY, headers={"Retry-After": "10"}) from None
    try:
        return await run_coroutine_in_thread(_upload_impl, request=request, link_token=link_token, assignment_slug=assignment_slug, element_ref=element_ref, captcha_session_token=captcha_session_token, files=files, include_gps=include_gps, db=db)
    except UploadLockBusy:
        busy = True
    finally:
        semaphore.release()
    if busy:
        # Erwartet (andere Uploads desselben Vereins laufen) - kein Eintrag im Fehlerprotokoll.
        raise PublicError(503, "upload_busy", "Gerade werden andere Dateien verarbeitet - bitte gleich erneut versuchen", headers={"Retry-After": "10"})
