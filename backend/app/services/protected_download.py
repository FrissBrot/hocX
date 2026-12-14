"""Schutz vertraulich: Downloads ab «vertraulich» nur verschlüsselt (hocX 1.16, Paket K8).

Regel (Plan «Klassifizierung + Lesekreise», F9; Entscheid K8):

- Wer eine Datei, ein PDF oder ein ZIP herunterlädt, deren Stufe in **irgendeinem** Zusammenhang
  «vertraulich» ist (eigene Stufe, Protokoll eines Protokollbilds oder -exports, Abgabe-Auftrag,
  Mindeststufe eines Dokument-Exports), bekommt sie nur verschlüsselt. Die Stufe bestimmt
  ``download_level`` mit der strengen Regel der harten Grenzen (``content_access.stored_file_within``),
  nicht mit der App-Regel «lesbar, wenn ein Zusammenhang es erlaubt».
- Die unverschlüsselten GET-Wege lehnen solche Dateien ab (``gate``): ein Abruf per ``fetch`` mit 409
  ``download_encryption_required`` (die Oberfläche öffnet den Passwort-Dialog), ein Aufruf im Browser
  (Navigation, ``Sec-Fetch-Dest: document``) mit 303 auf die Seite ``/protected-download``, die das
  Passwort abfragt. Ansehen in der App (Vorschau, PDF im Browser, Bilder) bleibt möglich -
  geschützt ist das Speichern über hocX.
- Der verschlüsselte Weg ist jeweils ein POST mit dem Passwort im Body (SECURITY-RULES 3.2). Format:
  **PDF mit Passwort** (AES-256, PDF-Standard ab 2.0, ``pypdf``) - öffnet sich in jedem PDF-Programm
  ohne Zusatzsoftware -, wahlweise und für alle übrigen Dateien **ZIP mit Passwort** (AES-256,
  WinZip AE-2, ``pyzipper``, wie Datenexport und Belege). Im ZIP bleibt ein PDF byte-gleich, die
  Echtheitsprüfung (/verify) erkennt es nach dem Entpacken; ein PDF mit Passwort ist eine neue Datei
  und dort nicht prüfbar (die Oberfläche sagt das).
- Das Passwort wird weder gespeichert noch geloggt: es lebt nur für die Dauer der Anfrage, das
  Audit (``*.download_protected``) nennt Datei, Format und Stufe, nie das Passwort.

Keine Eigenbauten: Verschlüsselung nur über ``pypdf`` (AES-256, R6) und ``pyzipper`` (AES-256).
"""
from __future__ import annotations

import io
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.services import content_access

PDF_MIME = "application/pdf"
Method = Literal["pdf", "zip"]
METHODS: tuple[str, ...] = ("pdf", "zip")
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 512
# PDF mit Passwort entsteht im Speicher (pypdf liest die ganze Datei): grössere PDFs nur als ZIP
MAX_PDF_BYTES = 50 * 1024 * 1024
# Je Person und Minute (Last: jede Anfrage liest, kopiert und verschlüsselt die ganze Datei)
RATE_LIMIT_PER_MINUTE = 20
ENCRYPTION_REQUIRED = "download_encryption_required"
# Seite der Oberfläche, die das Passwort abfragt (Navigation auf einen gesperrten GET-Weg)
PAGE_PATH = "/protected-download"
_NO_STORE = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}


class ProtectedDownloadRequest(BaseModel):
    """Body der verschlüsselten Download-Wege. ``SecretStr``: das Passwort erscheint weder in
    Fehlermeldungen (422) noch in einer Darstellung des Modells."""

    password: SecretStr = Field(max_length=MAX_PASSWORD_LENGTH)
    method: Method = "pdf"


def requires_encryption(level: int) -> bool:
    return level >= content_access.CONFIDENTIAL


def download_level(db: Session, stored_file_id: int) -> int:
    """Stufe einer Datei für den Download: «vertraulich», sobald sie in irgendeinem Zusammenhang
    über «intern» liegt (eigene Stufe, Protokoll, Abgabe-Auftrag, Dokument-Export), sonst ihre eigene
    wirksame Stufe."""
    from app.models import DocumentExport, StoredFile

    row = db.execute(
        select(StoredFile.classification, StoredFile.classification_min).where(StoredFile.id == stored_file_id)
    ).first()
    if row is None:
        return content_access.CONFIDENTIAL
    level = content_access.effective_level(row.classification, row.classification_min)
    from app.core.tenant_scope import tenant_scope_suspended

    # Zusammenhänge (Protokoll, Auftrag, Export) liegen bei der besitzenden Organisation: für ein
    # Partner-Foto aus einem geteilten Album wären sie unter RLS unsichtbar und die NOT-EXISTS-Regel
    # durchlässig (Security-Review K8). Deshalb im Systemkontext - nur die Stufe dieser einen Datei
    # kommt zurück, nie fremde Zeilen.
    with tenant_scope_suspended(db):  # rls-ok: Ja/Nein-Prüfung der Stufe einer bereits lesbaren Datei
        within = db.scalar(
            select(StoredFile.id).where(StoredFile.id == stored_file_id, content_access.stored_file_within(content_access.INTERNAL))
        )
        export_level = db.scalar(
            select(content_access.effective_level_expr(DocumentExport)).where(DocumentExport.stored_file_id == stored_file_id).limit(1)
        )
    if within is None:
        level = max(level, content_access.CONFIDENTIAL)
    if export_level is not None:
        level = max(level, int(export_level))
    return level


def _is_navigation(request: Request | None) -> bool:
    if request is None:
        return False
    return (request.headers.get("sec-fetch-dest") or "").lower() == "document"


def gate(request: Request | None, level: int, *, protected_path: str, filename: str | None) -> None:
    """Unverschlüsselter Download einer vertraulichen Datei: ablehnen. Erst NACH der Leseprüfung
    aufrufen (wer die Datei nicht sieht, bekommt weiterhin 404, kein Stufen-Orakel)."""
    if not requires_encryption(level):
        return
    if _is_navigation(request):
        query = f"target={quote(protected_path, safe='')}"
        if filename:
            query += f"&name={quote(filename[:200], safe='')}"
        raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": f"{PAGE_PATH}?{query}", **_NO_STORE})
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": ENCRYPTION_REQUIRED, "message": ENCRYPTION_REQUIRED, "protected_path": protected_path, "name": filename},
    )


def cache_headers(level: int, default: str) -> str:
    """Browser-Cache: vertrauliche Inhalte nie speichern (Plan §3, «Browser-Cache»)."""
    return "private, no-store" if requires_encryption(level) else default


def validated_password(payload: ProtectedDownloadRequest) -> str:
    """Passwort unverändert (die Datei muss sich mit genau der Eingabe öffnen); Mindestlänge ohne
    Rand-Leerzeichen wie ``data_export.archive.validate_password``. Fehler ohne Echo der Eingabe."""
    secret = payload.password.get_secret_value()
    if len(secret.strip()) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=422, detail={"code": "password_too_short", "message": "password_too_short", "min": MIN_PASSWORD_LENGTH},
        )
    return secret


# ── Verschlüsseln ──────────────────────────────────────────────────────────────────────────


def _filename_from(response: Response, fallback: str) -> str:
    disposition = response.headers.get("content-disposition") or ""
    for part in disposition.split(";"):
        key, _, value = part.strip().partition("=")
        if key.lower() == "filename*" and value.lower().startswith("utf-8''"):
            return unquote(value[7:]) or fallback
    for part in disposition.split(";"):
        key, _, value = part.strip().partition("=")
        if key.lower() == "filename":
            return value.strip('"') or fallback
    return fallback


async def _materialize(response: Response, work_dir: Path) -> Path:
    """Antwort eines bestehenden Download-Wegs (Datei, Stream oder Bytes) in eine temporäre Datei
    schreiben - so gelten dieselben Regeln (Standort entfernen, Exportfassung, Live-Photo-ZIP) wie
    beim unverschlüsselten Download, ohne sie hier zu wiederholen."""
    handle = tempfile.NamedTemporaryFile(prefix="hocx-plain-", dir=str(work_dir), delete=False)
    target = Path(handle.name)
    try:
        if response.status_code != 200:
            raise HTTPException(status_code=409, detail={"code": "download_unavailable", "message": "download_unavailable"})
        with handle:
            if isinstance(response, FileResponse):
                with open(response.path, "rb") as source:
                    while chunk := source.read(1024 * 1024):
                        handle.write(chunk)
            elif hasattr(response, "body_iterator"):
                async for chunk in response.body_iterator:  # type: ignore[attr-defined]
                    handle.write(chunk if isinstance(chunk, bytes) else chunk.encode("utf-8"))
            else:
                handle.write(response.body)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        if response.background is not None:
            # z. B. temporäres Live-Photo-ZIP des GET-Wegs wieder entfernen
            await response.background()
    return target


def _encrypt_pdf(source: Path, password: str) -> bytes | None:
    """PDF mit Passwort; ``None``, wenn die Datei kein lesbares, unverschlüsseltes PDF ist (dann ZIP)."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(str(source))
        if reader.is_encrypted:
            return None
        writer = PdfWriter(clone_from=reader)
    except (PyPdfError, ValueError, OSError):
        return None
    # AES-256 (PDF 2.0, Revision 6); Eigentümer-Passwort zufällig, nie ausgegeben
    writer.encrypt(user_password=password, owner_password=os.urandom(24).hex(), algorithm="AES-256")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _encrypt_zip(source: Path, name: str, password: str, *, inner_zip: bool, work_dir: Path) -> Path:
    from app.services.data_export.archive import EncryptedZip, safe_name

    archive = EncryptedZip(password, directory=work_dir)
    try:
        if inner_zip:
            # Live Photo (Bild + Clip) kommt schon als ZIP: Einträge übernehmen statt ZIP im ZIP
            with zipfile.ZipFile(source) as plain:
                for info in plain.infolist():
                    if info.is_dir():
                        continue
                    with plain.open(info) as member:
                        archive.add_stream(safe_name(info.filename, "datei", 120), member)
        else:
            archive.add_file(safe_name(name, "datei", 120), source)
        return archive.close()
    except BaseException:
        archive.discard()
        raise


def enforce_limit(user_id: int) -> None:
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(f"protected-download:{user_id}", limit=RATE_LIMIT_PER_MINUTE, period_seconds=60)


async def protect_response(
    plain: Response, *, password: str, method: str, fallback_name: str, work_dir: Path, unpack_zip: bool = False,
) -> tuple[Response, str]:
    """Verschlüsselte Fassung einer Download-Antwort. Liefert (Antwort, verwendetes Format).
    ``unpack_zip`` nur für ZIPs, die hocX selbst baut (Live Photo, Auftrag): deren Einträge kommen
    direkt ins verschlüsselte ZIP; hochgeladene ZIP-Dateien bleiben unverändert (kein Entpacken)."""
    name = _filename_from(plain, fallback_name)
    media_type = (plain.media_type or plain.headers.get("content-type") or "").split(";")[0].strip().lower()
    work_dir.mkdir(parents=True, exist_ok=True)
    source = await _materialize(plain, work_dir)
    try:
        is_pdf = media_type == PDF_MIME or name.lower().endswith(".pdf")
        if method == "pdf" and is_pdf and source.stat().st_size <= MAX_PDF_BYTES:
            from starlette.concurrency import run_in_threadpool

            content = await run_in_threadpool(_encrypt_pdf, source, password)
            if content is not None:
                return Response(content=content, media_type=PDF_MIME, headers={**_NO_STORE, **_disposition(name)}), "pdf"
        from starlette.concurrency import run_in_threadpool

        inner_zip = unpack_zip and media_type == "application/zip" and zipfile.is_zipfile(source)
        zipped = await run_in_threadpool(_encrypt_zip, source, name, password, inner_zip=inner_zip, work_dir=work_dir)
        stem = name[:-4] if inner_zip and name.lower().endswith(".zip") else name
        return FileResponse(
            zipped, media_type="application/zip", filename=f"{stem}.zip", content_disposition_type="attachment",
            headers=_NO_STORE, background=BackgroundTask(zipped.unlink, missing_ok=True),
        ), "zip"
    finally:
        source.unlink(missing_ok=True)


def _disposition(filename: str) -> dict[str, str]:
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return {"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"}


def work_dir() -> Path:
    from app.core.config import settings

    return Path(settings.upload_root) / "_staging" / "protected-download"
