from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import uuid
from pathlib import Path

import imagehash
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from PIL import Image
from sqlalchemy.orm import Session

from app import element_resolver, gps_strip, image_metadata, repository, scanner
from app.captcha import mint_captcha_session_token, verify_captcha, verify_captcha_session_token
from app.config import settings
from app.image_limits import ensure_decodable
from app.db import UploadLockBusy, get_db, serialized_upload, tenant_upload_lock
from app.offload import run_coroutine_in_thread
from app.public_errors import PublicError
from app.schemas import AssignmentDetailPublic, AssignmentPublic, CaptchaVerifyResult, ElementPublic, UploadResult
from app.objstore_client import StorageWriteFenced
from app.storage import delete_object, move_from_quarantine, save_to_quarantine, tenant_storage_bytes


def _client_ip(request: Request) -> str | None:
    """The real client address, not request.client.host - this service sits behind Traefik
    (client -> Traefik -> this container), so request.client.host would always be Traefik's
    own address. Traefik is the sole hop in front of this service and always sets
    X-Forwarded-For itself on every request it proxies, so trusting its first entry here
    doesn't open a spoofing path a request could otherwise reach this code through directly."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None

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


# H11 (2026-08-12 Audit) had set this to the worst-case legitimate total (20 files x 100 MB
# = 2000 MB) either of a tenant's assignment.max_file_size_mb/max_files_per_element settings
# could ever combine to, reasoning it could then never reject a real upload. But every file in
# `files` gets read into memory and held there (in `contents` below) simultaneously through
# checksum/perceptual-hash computation and quarantine-writing, all before this request can
# release any of it - a legitimate-per-that-reasoning ~500 MB-2000 MB upload comfortably clears
# this cap yet reliably OOM-kills the whole abgabebox-backend container (mem_limit: 384m in
# docker-compose.yml, 2 workers), taking down every tenant's submission box at once, not just
# the uploader's (audit finding, 2026-08-25). Lowered to a ceiling this container can actually
# survive rather than one merely reachable in theory - a proper fix would stream each file to
# quarantine as it's read instead of accumulating all of them in memory first, but that touches
# every validation step below (dedup, perceptual-hash cross-comparison, quota) that currently
# assumes the whole batch is available in memory at once; recalibrating the cap is the safe,
# contained fix for this pass. The abgabebox-upload-body-limit Traefik middleware
# (docker-compose.yml) enforces the same number one layer earlier; keep both in sync.
MAX_UPLOAD_REQUEST_BYTES = 150 * 1024 * 1024  # Nutzdaten
MAX_UPLOAD_BODY_BYTES = MAX_UPLOAD_REQUEST_BYTES + 1024 * 1024

_IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
# Hamming-Distanz (von 64 Bit) zweier pHashes, ab der zwei Bilder als "wahrscheinlich
# dasselbe Motiv" gelten - gleicher Richtwert wie backend/app/services/file_service.py
# (bewusst dupliziert statt geteilt, siehe _read_upload_within_limit-Docstring oben).
PERCEPTUAL_DUPLICATE_THRESHOLD = 5


def _compute_perceptual_hash(content: bytes, mime_type: str) -> str | None:
    """DCT-based perceptual hash (pHash) for the tenant-wide image-similarity warning.
    Returns None for non-image mime types or content PIL can't decode."""
    if mime_type not in _IMAGE_MIME_TYPES:
        return None
    try:
        with Image.open(io.BytesIO(content)) as image:
            # Pixel-Limit vor dem Dekodieren (Security-Audit M3/C-02): darüber ohne pHash speichern
            return str(imagehash.phash(ensure_decodable(image)))
    except Exception:
        return None


def _has_close_perceptual_match(perceptual_hash: str, candidates: list[str]) -> bool:
    this_hash = imagehash.hex_to_hash(perceptual_hash)
    return any(this_hash - imagehash.hex_to_hash(candidate) <= PERCEPTUAL_DUPLICATE_THRESHOLD for candidate in candidates)


async def _read_upload_within_limit(file: UploadFile, max_bytes: int) -> bytes | None:
    """Defense in depth for H11: rejects an oversized upload using Starlette's already-known
    `.size` (populated by the multipart parser before the route runs) instead of unconditionally
    buffering the whole thing into a second `bytes` object first just to measure it - a file
    already known to be oversized never gets that extra full copy. Same pattern as
    backend/app/api/routes/word_import.py's _read_upload_within_limit, deliberately duplicated
    rather than imported to keep this public-facing service's dependency surface isolated from
    the main backend (see storage.py's move_from_quarantine docstring for the same rationale
    elsewhere in this file).

    This alone does NOT stop Starlette from buffering the entire request body to disk before the
    route (and therefore this function) ever runs - that's what the Traefik maxRequestBodyBytes
    middleware above is for. Returns None if too large."""
    if file.size is not None and file.size > max_bytes:
        return None
    content = await file.read()
    if len(content) > max_bytes:
        return None
    return content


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
    # «GPS-Daten des Bildes mitsenden» (Datenschutz-Audit Paket 9.3), Standard an. Aus: Standort
    # wird vor dem Speichern aus den Dateien entfernt (gps_strip), alles andere bleibt.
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

    max_files = assignment["max_files_per_element"]

    allowed_types = {str(t).lower().lstrip(".") for t in (assignment["allowed_file_types"] or [])}
    max_bytes = assignment["max_file_size_mb"] * 1024 * 1024

    contents: list[tuple[bytes, str, str | None]] = []
    total_bytes_read = 0
    for upload_file in files:
        suffix = Path(upload_file.filename or "").suffix.lower().lstrip(".")
        if allowed_types and suffix not in allowed_types:
            _log_files([("unsupported_format", upload_file.filename, upload_file.size)])
            _log("validation_failed", f"Dateityp nicht erlaubt: .{suffix}")
            raise PublicError(400, "file_type_not_allowed", f"Dateityp '.{suffix}' nicht erlaubt", params={"extension": suffix})
        # H11: bounded read (see _read_upload_within_limit above) instead of an unconditional
        # `await upload_file.read()` on the whole body.
        content = await _read_upload_within_limit(upload_file, max_bytes)
        if content is None:
            _log_files([("too_large", upload_file.filename, upload_file.size)])
            _log("validation_failed", f"Datei zu gross: {upload_file.filename} (max. {assignment['max_file_size_mb']} MB)")
            raise PublicError(400, "file_too_large", f"Datei zu gross (max. {assignment['max_file_size_mb']} MB)", params={"maxMb": assignment["max_file_size_mb"]})
        total_bytes_read += len(content)
        if total_bytes_read > MAX_UPLOAD_REQUEST_BYTES:
            _log_files([("too_large", upload_file.filename, len(content))])
            _log("validation_failed", f"Upload insgesamt zu gross ({total_bytes_read // 1024 // 1024} MB)")
            raise PublicError(400, "upload_too_large", "Upload insgesamt zu gross")
        if not _content_matches_extension(content, suffix):
            _log_files([("unsupported_format", upload_file.filename, len(content))])
            _log("validation_failed", f"Dateiinhalt passt nicht zur Endung: .{suffix}")
            raise PublicError(400, "content_mismatch", f"Dateiinhalt passt nicht zur angegebenen Endung '.{suffix}'", params={"extension": suffix})
        # Server-derived mime type, never the client-sent Content-Type header - see comment above.
        mime_type = _EXTENSION_MIME_MAP.get(suffix, "application/octet-stream")
        if not include_gps:
            # Vor Duplikat-Prüfung, Hash und Quarantäne: gespeichert wird nur die Fassung ohne Standort.
            content = await asyncio.to_thread(gps_strip.strip_gps, content, mime_type)
        contents.append((content, upload_file.filename or "datei", mime_type))

    _log("upload_received", f"{len(contents)} Datei(en) empfangen")

    # Virenscan vor dem Upload-Lock des Vereins, aus dem Speicher (Concurrency-Audit CONC-008):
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
    to_scan = []
    for content, _, _ in contents:
        checksum = hashlib.sha256(content).hexdigest()
        if checksum not in known_checksums:  # auch Duplikate innerhalb dieser Einreichung
            known_checksums.add(checksum)
            to_scan.append(content)
    prescan = await scanner.scan_many(to_scan, host=settings.clamav_host, port=settings.clamav_port) if to_scan else []
    scan_by_content = {id(content): status for content, status in zip(to_scan, prescan)}

    # Hold across checksum lookup, quarantine and the final database commit.
    async with serialized_upload(tenant["id"]):
        # Identical submissions are silently acknowledged, before image decoding or ClamAV.
        # Keep the received count stable so the public response does not reveal duplicates.
        files_received = len(contents)
        existing_checksums = repository.list_checksums_for_element(
            db, assignment_id=assignment["id"], event_id=element["event_id"], list_entry_id=element["list_entry_id"],
            manual_element_id=element.get("manual_element_id"),
        )
        unique_contents = []
        checksums = []
        duplicates: list[tuple[str, str | None, int | None]] = []
        for item in contents:
            checksum = hashlib.sha256(item[0]).hexdigest()
            if checksum not in existing_checksums:
                unique_contents.append(item)
                checksums.append(checksum)
                existing_checksums.add(checksum)
            else:
                duplicates.append(("duplicate_exact", item[1], len(item[0])))
        contents = unique_contents
        if not contents:
            _log_files(duplicates)
            return UploadResult(ok=True, files_received=files_received)

        # Bild-Aehnlichkeitspruefung (Perceptual Hash): nur Warnung, blockiert nicht - siehe
        # _compute_perceptual_hash. Nur innerhalb dieser Abgabe (Security-Audit SEC-011): ein
        # mandantenweiter Vergleich verriet anonymen Link-Inhabern, ob ein Foto im Verein existiert.
        perceptual_hashes = [_compute_perceptual_hash(content, mime) for content, _, mime in contents]
        tenant_image_hashes = [phash for _id, phash in repository.list_assignment_image_hashes(db, assignment_id=assignment["id"])]
        image_duplicate_files: list[str] = []
        for i, ((_content, original_name, _mime), phash) in enumerate(zip(contents, perceptual_hashes)):
            if phash is None:
                continue
            other_hashes_in_request = [h for j, h in enumerate(perceptual_hashes) if h is not None and j != i]
            if _has_close_perceptual_match(phash, tenant_image_hashes + other_hashes_in_request):
                image_duplicate_files.append(original_name)

        incoming_bytes = sum(len(content) for content, _, _ in contents)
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
        # written its bytes to disk (TOCTOU) - see db.tenant_upload_lock for the full rationale,
        # including why this is a cross-process Postgres lock and not an in-process asyncio.Lock.
        quarantine_files: list[dict] = []
        with tenant_upload_lock(tenant["id"]):
            existing_checksums_locked = repository.list_checksums_for_element(
                db, assignment_id=assignment["id"], event_id=element["event_id"], list_entry_id=element["list_entry_id"],
                manual_element_id=element.get("manual_element_id"),
            )
            remaining_files = [
                (item, checksum, phash)
                for item, checksum, phash in zip(contents, checksums, perceptual_hashes)
                if checksum not in existing_checksums_locked
            ]
            duplicates += [
                ("duplicate_exact", item[1], len(item[0]))
                for item, checksum in zip(contents, checksums)
                if checksum in existing_checksums_locked
            ]
            if not remaining_files:
                _log_files(duplicates)
                return UploadResult(ok=True, files_received=files_received)
            contents = [item for item, _, _ in remaining_files]
            checksums = [checksum for _, checksum, _ in remaining_files]
            perceptual_hashes = [phash for _, _, phash in remaining_files]
            incoming_bytes = sum(len(content) for content, _, _ in contents)

            # (Medium, audit finding 2026-08-27): tenant_storage_bytes() does a synchronous
            # Path.rglob()+stat() walk over every file ever stored for this tenant - cost grows with
            # total accumulated files, and it's called here while holding the cross-process
            # tenant_upload_lock above. Run off the event loop via asyncio.to_thread so a tenant with
            # a lot of accumulated files doesn't freeze this worker (and everyone else on it) for the
            # duration of the walk. A running per-tenant byte counter would avoid the walk
            # altogether, but this storage_root is also written to directly by the separate main
            # backend (see storage.py's move_from_quarantine docstring - the quarantine-path
            # transform, and therefore the files landing under the same tenant-N/ directories, is
            # shared with backend/app/services/submission_service.py's rescan/move flow), so an
            # in-process counter maintained only here could not stay accurate; asyncio.to_thread is
            # the safe, contained fix for this pass.
            total_usage = repository.get_tenant_storage_usage_bytes(db, tenant_id=tenant["id"])
            if tenant_quota_bytes is not None and total_usage + incoming_bytes > tenant_quota_bytes:
                _log_files([("quota_exceeded", name, len(content)) for content, name, _mime in contents])
                _log("validation_failed", "Speicherkontingent der Organisation erreicht")
                raise PublicError(400, "storage_limit", "Speicherkontingent der Organisation erreicht")
            if await asyncio.to_thread(tenant_storage_bytes, db, tenant["id"]) + incoming_bytes > quota_bytes:
                _log_files([("quota_exceeded", name, len(content)) for content, name, _mime in contents])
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
                    _log_files([("rule_violation", name, len(content)) for content, name, _mime in contents])
                    _log("validation_failed", f"Zu viele Dateien (max. {max_files} insgesamt, {remaining} noch möglich)")
                    raise PublicError(
                        400,
                        "too_many_files_total",
                        f"Maximal {max_files} Dateien insgesamt erlaubt ({remaining} noch möglich)",
                        params={"maxFiles": max_files, "remaining": remaining},
                    )

            # Step 1: Save ALL files to quarantine first — nothing ever enters regular storage unscanned.
            for i, (content, original_name, mime_type) in enumerate(contents):
                suffix = Path(original_name).suffix.lower()
                try:
                    # Objektspeicher-I/O (bei S3 ein Netzwerk-Upload mit Retries) nie im Event-Loop
                    # (S3-004); die Session wird währenddessen von nichts anderem benutzt.
                    q_path, checksum = await asyncio.to_thread(
                        save_to_quarantine, db, content, tenant_id=tenant["id"], assignment_id=assignment["id"], suffix=suffix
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
                    "mime_type": mime_type,
                    "storage_path": q_path,
                    "file_size_bytes": len(content),
                    "checksum_sha256": checksum,
                    "perceptual_hash": perceptual_hashes[i],
                    "image_metadata": _without_gps(image_metadata.extract(content), include_gps) if mime_type in _IMAGE_MIME_TYPES else {},
                    "_content": content,
                    "_client_name": original_name,
                })

        # _log() committet die Session (repository.insert_upload_log) - damit endet die
        # Schreibtransaktion samt FOR-SHARE-Lock auf storage_state vor dem Scan; ein Cutover wartet
        # nie auf ClamAV.
        _log("quarantined", "In Quarantäne gespeichert, Scan wird gestartet")

        # Step 2: Scan every file via ClamAV stream.
        # (Critical, audit finding 2026-08-27): scanner.scan_bytes() is a blocking call (raw
        # synchronous clamd socket, up to a 30s timeout) - calling it directly here would block this
        # entire async worker (every tenant, every other in-flight request) for the duration of each
        # scan. scan_many() runs each scan in a worker thread (asyncio.to_thread) with a small bounded
        # concurrency instead of a fully sequential loop - see scanner.py for the full rationale.
        # Vorab gescannt (s. o.). Selten: eine bei der Vorprüfung bekannte Datei wurde inzwischen
        # gelöscht und ist jetzt neu - die wird hier nachgescannt.
        unscanned = [f["_content"] for f in quarantine_files if id(f["_content"]) not in scan_by_content]
        if unscanned:
            late = await scanner.scan_many(unscanned, host=settings.clamav_host, port=settings.clamav_port)
            scan_by_content.update({id(content): status for content, status in zip(unscanned, late)})
        scan_results = [scan_by_content[id(f["_content"])] for f in quarantine_files]

        # Step 3: Infected → delete quarantine files, reject upload.
        if "infected" in scan_results or "error" in scan_results:
            for f in quarantine_files:
                try:
                    await asyncio.to_thread(delete_object, db, f["storage_path"])
                    db.commit()
                except Exception:
                    # Rest bleibt in der Quarantäne und wird vom Cleanup-Loop entfernt.
                    db.rollback()
            _log_files([
                ("infected" if status == "infected" else "scan_failed", f["_client_name"], f["file_size_bytes"])
                for f, status in zip(quarantine_files, scan_results)
                if status in ("infected", "error")
            ])
            if "error" in scan_results and "infected" not in scan_results:
                _log("scan_error", "Virenprüfung konnte nicht abgeschlossen werden")
                raise PublicError(422, "scan_failed", "Datei konnte nicht auf Schadsoftware geprüft werden (maximal 100 MiB)")
            _log("scan_infected", "Schadware gefunden – Upload abgelehnt")
            raise PublicError(400, "malware", "Eine oder mehrere Dateien wurden als Schadware eingestuft")

        # Per-file, not a single overall_scan applied to the whole batch (audit finding,
        # 2026-08-25) - ClamAV being unreachable for just one file out of several used to hold
        # every file in this request back in quarantine, including ones that scanned cleanly,
        # instead of only the one actually still pending.
        any_pending = "pending" in scan_results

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
                    _log("upload_error", "Speichern kurz gesperrt (Wartung)")
                    raise
                except Exception as exc:
                    _log("upload_error", f"Dateiverschiebung fehlgeschlagen: {exc}")
                    raise PublicError(500, "save_failed", "Datei konnte nicht verschoben werden") from exc
            saved_files.append(file_info)

        if not any_pending:
            _log("moved_to_storage", "Aus Quarantäne in die Abgabe verschoben")

        # Step 5: Single DB transaction.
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
            for f in saved_files:
                try:
                    await asyncio.to_thread(delete_object, db, f["storage_path"])
                    db.commit()
                except Exception:
                    db.rollback()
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


@router.post(
    "/public/{link_token}/assignments/{assignment_slug}/elements/{element_ref}/upload",
    response_model=UploadResult,
)
async def upload(
    request: Request,
    link_token: str,
    assignment_slug: str,
    element_ref: str,
    captcha_session_token: str = Form(...),
    files: list[UploadFile] = File(default_factory=list),
    # «GPS-Daten des Bildes mitsenden» (Datenschutz-Audit Paket 9.3), Standard an. Aus: Standort
    # wird vor dem Speichern aus den Dateien entfernt (gps_strip), alles andere bleibt.
    include_gps: bool = Form(True),
    db: Session = Depends(get_db),
):
    """Öffentlicher Upload. Die ganze Verarbeitung (Prüfsummen, Quarantäne, ClamAV, Commit) läuft
    in einem Worker-Thread (Concurrency-Audit CONC-001) - sie mischt synchrone DB-Zugriffe mit
    awaits und blockierte vorher den Event-Loop des ganzen Workers für alle Mandanten."""
    busy = False
    try:
        return await run_coroutine_in_thread(_upload_impl, request=request, link_token=link_token, assignment_slug=assignment_slug, element_ref=element_ref, captcha_session_token=captcha_session_token, files=files, include_gps=include_gps, db=db)
    except UploadLockBusy:
        busy = True
    if busy:
        # Erwartet (andere Uploads desselben Vereins laufen) - kein Eintrag im Fehlerprotokoll.
        raise PublicError(503, "upload_busy", "Gerade werden andere Dateien verarbeitet - bitte gleich erneut versuchen", headers={"Retry-After": "10"})
