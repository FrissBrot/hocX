"""Belegablage an Buchungen (hocX 1.16, Migration 1190) - einfach, ohne OCR.

Regeln an einer Stelle:

- **Speichern** nur über die gemeinsame Upload-Pipeline (``upload_pipeline.ingest_file``):
  Grössenlimit, Magic-Bytes, ClamAV (Befund «pending» = gesperrt bis zur Nachprüfung durch
  ``rescan_pending_internal_files``), Kontingent des Mandanten unter dem Upload-Lock, Vorschaubild für
  Bilder im Parser-Dienst. Angenommen werden PDF und Bilder (JPEG, PNG, WebP, GIF; HEIC/HEIF vom
  Smartphone wird im Parser-Dienst in JPEG umgewandelt). Standortdaten werden aus Bildern entfernt
  (ein Beleg braucht keinen Standort).
- **Kontext** der Datei ist «finanzen» (``stored_file.context_type``, Trigger aus 1190): Belege
  erscheinen nie in Ablage, Fotos, Suche oder Kontext-Freigaben. Die allgemeinen Dateiwege
  (``/stored-files/...``) lehnen sie ab (``AccessService.ensure_can_read_stored_file``); gelesen
  wird nur über die Kasse.
- **Rechte:** sehen mit ``finances.read``, hochladen und löschen mit ``finances.manage`` (Routen).
  Zusätzlich gilt die Klassifizierung (K5): jeder Beleg hat eine eigene Stufe (Standard «intern»)
  und ist nur bis zur Clearance der Person sichtbar (``file_classification.file_allows`` bzw. dieselbe
  Regel als SQL für Listen und Zähler).
- **Gesperrte Buchungen:** an einer Buchung in einem abgeschlossenen Geschäftsjahr, einer
  stornierten Buchung, einem Storno oder einer Buchung eines abgeschlossenen Protokolls lassen sich
  Belege ergänzen, aber nicht löschen (``is_frozen``).

Später (gespeicherter Finanzplan F1 «Kategorien/Belege/Budget»): Belegnummer, OCR-Felder usw.
ergänzen diese Tabelle; die Wege hier bleiben.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sqlalchemy import text

from app.core.security import CurrentUser
from app.models.entities import AppUser, FinanceAccount, FinanceReceipt, FinanceTransaction, LedgerEntry, StoredFile
from app.services import content_access

# Höchstens so viele Belege je Buchung und Dateien je Upload
MAX_RECEIPTS_PER_TRANSACTION = 20
MAX_FILES_PER_UPLOAD = 10

# Sperrgründe (FinanceRepository._lock_reasons), bei denen ein Beleg nicht mehr gelöscht werden darf
FROZEN_LOCKS = frozenset({"fiscal_year_closed", "reversed", "reversal", "protocol_finalized"})

RECEIPT_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})


class ReceiptError(ValueError):
    """Fachlicher Fehler (Code für API und Oberfläche, ``finances.receipts.errors.<code>``)."""

    def __init__(self, code: str, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


# ── Auflösen ─────────────────────────────────────────────────────────────────────────────


def transaction_in_tenant(db: Session, tenant_id: int | None, public_id: uuid.UUID, *, for_update: bool = False) -> FinanceTransaction | None:
    """Buchung per public_id im eigenen Mandanten (über ihr Konto); fremd = None (404)."""
    if tenant_id is None:
        return None
    statement = (
        select(FinanceTransaction)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceTransaction.public_id == public_id, FinanceAccount.tenant_id == tenant_id)
    )
    if for_update:
        # Gleichzeitige Uploads an dieselbe Buchung: Höchstzahl unter Sperre prüfen
        statement = statement.with_for_update(of=FinanceTransaction)
    return db.scalar(statement)


def entry_in_tenant(db: Session, tenant_id: int | None, public_id: uuid.UUID, *, for_update: bool = False) -> LedgerEntry | None:
    """Journalbuchung (F2) per public_id im eigenen Mandanten; fremd = None (404)."""
    if tenant_id is None:
        return None
    statement = select(LedgerEntry).where(LedgerEntry.public_id == public_id, LedgerEntry.tenant_id == tenant_id)
    if for_update:
        statement = statement.with_for_update()
    return db.scalar(statement)


def entry_is_frozen(db: Session, entry: LedgerEntry) -> bool:
    """Journalbuchung in einem abgeschlossenen Geschäftsjahr: Belege nur noch ergänzen, nicht löschen."""
    return bool(
        db.scalar(
            text("SELECT public.hocx_fiscal_year_closed(:book, :date)"),
            {"book": entry.book_id, "date": entry.entry_date},
        )
    )


def visible_clause(user: CurrentUser):
    """SQL-Bedingung auf ``FinanceReceipt``: Beleg für ``user`` sichtbar (Klassifizierung K5, Kanal
    app; dieselbe Regel wie ``file_classification.file_allows``)."""
    from app.services.file_classification import app_cap

    return content_access.stored_file_app_clause(FinanceReceipt.stored_file_id, app_cap(user))


def receipt_in_tenant(db: Session, user: CurrentUser, public_id: uuid.UUID) -> tuple[FinanceReceipt, StoredFile] | None:
    """Sichtbarer Beleg des eigenen Mandanten samt Datei; fremd, unbekannt oder über der Clearance
    = None (Route: dieselbe 404)."""
    if user.current_tenant_id is None:
        return None
    row = db.execute(
        select(FinanceReceipt, StoredFile)
        .join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .where(
            FinanceReceipt.public_id == public_id,
            FinanceReceipt.tenant_id == user.current_tenant_id,
            StoredFile.tenant_id == user.current_tenant_id,
        )
    ).one_or_none()
    if row is None:
        return None
    from app.services.file_classification import file_allows

    if not file_allows(db, user, row.StoredFile.id):
        return None
    return row.FinanceReceipt, row.StoredFile


def is_receipt_file(db: Session, stored_file_id: int) -> bool:
    """Gehört die Datei zu einem Beleg? (Allgemeine Dateiwege lehnen Belege ab.)"""
    return db.scalar(select(FinanceReceipt.id).where(FinanceReceipt.stored_file_id == stored_file_id).limit(1)) is not None


def has_finance_context(db: Session, stored_file_id: int) -> bool:
    """Kontext «finanzen» (1190): bleibt an der Datei, auch wenn die Verknüpfung schon weg ist."""
    return db.scalar(select(StoredFile.context_type).where(StoredFile.id == stored_file_id)) == "finanzen"


# ── Lesen ────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReceiptRow:
    receipt: FinanceReceipt
    stored_file: StoredFile
    created_by_name: str | None


def list_for_transactions(db: Session, user: CurrentUser, transaction_ids: list[int]) -> dict[int, list[ReceiptRow]]:
    """Sichtbare Belege je Buchung (interne ID), älteste zuerst. Der Aufrufer hat die Buchungen im
    eigenen Mandanten aufgelöst."""
    if not transaction_ids:
        return {}
    rows = db.execute(
        select(FinanceReceipt, StoredFile, AppUser.display_name)
        .join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .outerjoin(AppUser, AppUser.id == FinanceReceipt.created_by)
        .where(
            FinanceReceipt.transaction_id.in_(transaction_ids),
            FinanceReceipt.tenant_id == user.current_tenant_id,
            visible_clause(user),
        )
        .order_by(FinanceReceipt.transaction_id, FinanceReceipt.created_at, FinanceReceipt.id)
    ).all()
    result: dict[int, list[ReceiptRow]] = {}
    for receipt, stored_file, name in rows:
        result.setdefault(receipt.transaction_id, []).append(ReceiptRow(receipt, stored_file, name))
    return result


def counts_for_transactions(db: Session, user: CurrentUser, transaction_ids: list[int]) -> dict[int, int]:
    """Anzahl sichtbarer Belege je Buchung (eine Abfrage, für Buchungslisten)."""
    if not transaction_ids or user.current_tenant_id is None:
        return {}
    rows = db.execute(
        select(FinanceReceipt.transaction_id, func.count())
        .where(
            FinanceReceipt.transaction_id.in_(transaction_ids),
            FinanceReceipt.tenant_id == user.current_tenant_id,
            visible_clause(user),
        )
        .group_by(FinanceReceipt.transaction_id)
    ).all()
    return {transaction_id: count for transaction_id, count in rows}


def label_transactions(db: Session, user: CurrentUser, items: list) -> list:
    """``receipt_count`` an Buchungen (``FinanceTransactionRead``) ergänzen."""
    if not items:
        return items
    internal = dict(
        db.execute(select(FinanceTransaction.public_id, FinanceTransaction.id).where(FinanceTransaction.public_id.in_([item.id for item in items]))).all()
    )
    counts = counts_for_transactions(db, user, list(internal.values()))
    return [item.model_copy(update={"receipt_count": counts.get(internal.get(item.id), 0)}) for item in items]


def counts_for_entries(db: Session, user: CurrentUser, entry_ids: list[int]) -> dict[int, int]:
    """Anzahl sichtbarer Belege je Journalbuchung (F2), für die Journal-Liste."""
    if not entry_ids or user.current_tenant_id is None:
        return {}
    rows = db.execute(
        select(FinanceReceipt.ledger_entry_id, func.count())
        .where(
            FinanceReceipt.ledger_entry_id.in_(entry_ids),
            FinanceReceipt.tenant_id == user.current_tenant_id,
            visible_clause(user),
        )
        .group_by(FinanceReceipt.ledger_entry_id)
    ).all()
    return {entry_id: count for entry_id, count in rows}


def list_for_entries(db: Session, user: CurrentUser, entry_ids: list[int]) -> dict[int, list[ReceiptRow]]:
    """Sichtbare Belege je Journalbuchung (interne ID), älteste zuerst."""
    if not entry_ids or user.current_tenant_id is None:
        return {}
    rows = db.execute(
        select(FinanceReceipt, StoredFile, AppUser.display_name)
        .join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .outerjoin(AppUser, AppUser.id == FinanceReceipt.created_by)
        .where(
            FinanceReceipt.ledger_entry_id.in_(entry_ids),
            FinanceReceipt.tenant_id == user.current_tenant_id,
            visible_clause(user),
        )
        .order_by(FinanceReceipt.ledger_entry_id, FinanceReceipt.created_at, FinanceReceipt.id)
    ).all()
    result: dict[int, list[ReceiptRow]] = {}
    for receipt, stored_file, name in rows:
        result.setdefault(receipt.ledger_entry_id, []).append(ReceiptRow(receipt, stored_file, name))
    return result


def is_frozen(db: Session, transaction: FinanceTransaction) -> bool:
    """Buchung eingefroren (Geschäftsjahr abgeschlossen, Storno, storniert, Protokoll abgeschlossen):
    Belege nur noch ergänzen, nicht löschen."""
    from app.repositories.finance_repository import FinanceRepository

    lock = FinanceRepository()._lock_reasons(db, [transaction]).get(transaction.id)
    return lock is not None and lock[0] in FROZEN_LOCKS


# ── Hochladen ────────────────────────────────────────────────────────────────────────────


def receipt_mime(content: bytes, filename: str) -> str | None:
    """Magic-Byte-Prüfung: PDF (Endung .pdf und Signatur) oder ein Bild; sonst None."""
    from app.services.upload_pipeline import _sniff_document_mime, _sniff_image_mime

    if PurePosixPath(filename or "").suffix.lower() == ".pdf":
        mime = _sniff_document_mime(content, filename)
        return mime if mime == "application/pdf" else None
    mime = _sniff_image_mime(content)
    if mime in RECEIPT_IMAGE_MIMES or mime in ("image/heic", "image/heif"):
        return mime
    return None


def _prepare(name: str, content: bytes) -> tuple[str, bytes]:
    """HEIC → JPEG (Parser-Dienst), Standort aus Bildern entfernen. Unbekanntes bleibt unverändert
    (die Pipeline lehnt es danach ab)."""
    from app.services import apple_media, gps_strip
    from app.services.upload_pipeline import _sniff_image_mime

    mime = receipt_mime(content, name)
    if mime in ("image/heic", "image/heif"):
        converted = apple_media.convert_heic_to_jpeg(content)
        if converted is None:
            return name, content
        name, content, mime = apple_media.jpeg_filename(name), converted, _sniff_image_mime(converted)
    if mime in RECEIPT_IMAGE_MIMES:
        content = gps_strip.strip_gps(content, mime)
    return name, content


@dataclass
class UploadOutcome:
    created: list[FinanceReceipt]
    # Je abgelehnter Datei: Name, Code (too_large, unsupported_format, infected, scan_failed,
    # quota_exceeded, too_many) und Parameter
    rejected: list[dict]


async def add_receipts(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread)
    db: Session,
    user: CurrentUser,
    transaction: FinanceTransaction,
    files: list[tuple[str, bytes]],
) -> UploadOutcome:
    """Belege an eine Buchung hängen (committet). Eine abgelehnte Datei bricht die übrigen nicht ab.
    Auch an eingefrorenen Buchungen erlaubt (ergänzen)."""
    import asyncio

    from fastapi import HTTPException

    from app import scanner
    from app.core.config import settings
    from app.services.upload_lock import acquire_upload_lock
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, ingest_file, upload_failure

    tenant_id = user.current_tenant_id
    prepared = [await asyncio.to_thread(_prepare, name, content) for name, content in files]
    statuses = await scanner.scan_many([content for _name, content in prepared], host=settings.clamav_host, port=settings.clamav_port)
    await acquire_upload_lock(db, tenant_id)
    locked = transaction_in_tenant(db, tenant_id, transaction.public_id, for_update=True)
    if locked is None:
        raise ReceiptError("transaction_gone", 404)
    existing = db.scalar(select(func.count()).select_from(FinanceReceipt).where(FinanceReceipt.transaction_id == locked.id)) or 0
    outcome = UploadOutcome(created=[], rejected=[])
    for (name, content), scan_status in zip(prepared, statuses):
        if existing + len(outcome.created) >= MAX_RECEIPTS_PER_TRANSACTION:
            outcome.rejected.append({"name": name, "status": "failed", "code": "too_many", "params": {"max": MAX_RECEIPTS_PER_TRANSACTION}})
            continue
        try:
            result = ingest_file(
                db,
                tenant_id=tenant_id,
                content=content,
                original_filename=name or "beleg",
                scan_status=scan_status,
                sniff=lambda data, filename=name: (mime if (mime := receipt_mime(data, filename or "")) in RECEIPT_IMAGE_MIMES | {"application/pdf"} else None),
                max_bytes=MAX_UPLOAD_BYTES,
                storage_subdir_parts=(f"tenant-{tenant_id}", "receipts"),
                enable_perceptual_dedupe=False,
                enable_thumbnail=(receipt_mime(content, name or "") in RECEIPT_IMAGE_MIMES),
                created_by=user.user_id,
            )
        except HTTPException as exc:
            outcome.rejected.append(upload_failure(name or "beleg", exc))
            continue
        receipt = FinanceReceipt(tenant_id=tenant_id, transaction_id=locked.id, stored_file_id=result.stored_file.id, created_by=user.user_id)
        db.add(receipt)
        db.flush()
        outcome.created.append(receipt)
    db.commit()
    return outcome


async def add_journal_receipts(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread)
    db: Session,
    user: CurrentUser,
    entry: LedgerEntry,
    files: list[tuple[str, bytes]],
) -> UploadOutcome:
    """Belege an eine Journalbuchung hängen (F2, committet). Wie :func:`add_receipts`, nur über
    ``ledger_entry_id`` statt ``transaction_id``. Auch an Buchungen in abgeschlossenen Jahren erlaubt
    (ergänzen); gelöscht werden sie dort nicht."""
    import asyncio

    from fastapi import HTTPException

    from app import scanner
    from app.core.config import settings
    from app.services.upload_lock import acquire_upload_lock
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, ingest_file, upload_failure

    tenant_id = user.current_tenant_id
    prepared = [await asyncio.to_thread(_prepare, name, content) for name, content in files]
    statuses = await scanner.scan_many([content for _name, content in prepared], host=settings.clamav_host, port=settings.clamav_port)
    await acquire_upload_lock(db, tenant_id)
    locked = entry_in_tenant(db, tenant_id, entry.public_id, for_update=True)
    if locked is None:
        raise ReceiptError("entry_gone", 404)
    existing = db.scalar(select(func.count()).select_from(FinanceReceipt).where(FinanceReceipt.ledger_entry_id == locked.id)) or 0
    outcome = UploadOutcome(created=[], rejected=[])
    for (name, content), scan_status in zip(prepared, statuses):
        if existing + len(outcome.created) >= MAX_RECEIPTS_PER_TRANSACTION:
            outcome.rejected.append({"name": name, "status": "failed", "code": "too_many", "params": {"max": MAX_RECEIPTS_PER_TRANSACTION}})
            continue
        try:
            result = ingest_file(
                db,
                tenant_id=tenant_id,
                content=content,
                original_filename=name or "beleg",
                scan_status=scan_status,
                sniff=lambda data, filename=name: (mime if (mime := receipt_mime(data, filename or "")) in RECEIPT_IMAGE_MIMES | {"application/pdf"} else None),
                max_bytes=MAX_UPLOAD_BYTES,
                storage_subdir_parts=(f"tenant-{tenant_id}", "receipts"),
                enable_perceptual_dedupe=False,
                enable_thumbnail=(receipt_mime(content, name or "") in RECEIPT_IMAGE_MIMES),
                created_by=user.user_id,
            )
        except HTTPException as exc:
            outcome.rejected.append(upload_failure(name or "beleg", exc))
            continue
        receipt = FinanceReceipt(tenant_id=tenant_id, ledger_entry_id=locked.id, stored_file_id=result.stored_file.id, created_by=user.user_id)
        db.add(receipt)
        db.flush()
        outcome.created.append(receipt)
    db.commit()
    return outcome


async def add_supplier_invoice_receipts(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread)
    db: Session,
    user: CurrentUser,
    invoice_id: int,
    files: list[tuple[str, bytes]],
) -> UploadOutcome:
    """Belege an eine Lieferantenrechnung hängen (1.19 GP6, committet). Wie :func:`add_journal_receipts`, nur über
    ``supplier_invoice_id``. Auch an erfassten Rechnungen erlaubt (ergänzen); gelöscht werden sie dort nicht."""
    import asyncio

    from fastapi import HTTPException

    from app import scanner
    from app.core.config import settings
    from app.models.supplier_invoice_entities import SupplierInvoice
    from app.services.upload_lock import acquire_upload_lock
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, ingest_file, upload_failure

    tenant_id = user.current_tenant_id
    prepared = [await asyncio.to_thread(_prepare, name, content) for name, content in files]
    statuses = await scanner.scan_many([content for _name, content in prepared], host=settings.clamav_host, port=settings.clamav_port)
    await acquire_upload_lock(db, tenant_id)
    locked = db.scalar(
        select(SupplierInvoice).where(SupplierInvoice.id == invoice_id, SupplierInvoice.tenant_id == tenant_id).with_for_update()
    )
    if locked is None:
        raise ReceiptError("supplier_invoice_gone", 404)
    existing = db.scalar(select(func.count()).select_from(FinanceReceipt).where(FinanceReceipt.supplier_invoice_id == locked.id)) or 0
    outcome = UploadOutcome(created=[], rejected=[])
    for (name, content), scan_status in zip(prepared, statuses):
        if existing + len(outcome.created) >= MAX_RECEIPTS_PER_TRANSACTION:
            outcome.rejected.append({"name": name, "status": "failed", "code": "too_many", "params": {"max": MAX_RECEIPTS_PER_TRANSACTION}})
            continue
        try:
            result = ingest_file(
                db,
                tenant_id=tenant_id,
                content=content,
                original_filename=name or "beleg",
                scan_status=scan_status,
                sniff=lambda data, filename=name: (mime if (mime := receipt_mime(data, filename or "")) in RECEIPT_IMAGE_MIMES | {"application/pdf"} else None),
                max_bytes=MAX_UPLOAD_BYTES,
                storage_subdir_parts=(f"tenant-{tenant_id}", "receipts"),
                enable_perceptual_dedupe=False,
                enable_thumbnail=(receipt_mime(content, name or "") in RECEIPT_IMAGE_MIMES),
                created_by=user.user_id,
            )
        except HTTPException as exc:
            outcome.rejected.append(upload_failure(name or "beleg", exc))
            continue
        receipt = FinanceReceipt(tenant_id=tenant_id, supplier_invoice_id=locked.id, stored_file_id=result.stored_file.id, created_by=user.user_id)
        db.add(receipt)
        db.flush()
        outcome.created.append(receipt)
    db.commit()
    return outcome


def list_for_supplier_invoice(db: Session, user: CurrentUser, invoice_id: int) -> list[ReceiptRow]:
    """Sichtbare Belege einer Lieferantenrechnung (Klassifizierung K5) mit Datei."""
    rows = db.execute(
        select(FinanceReceipt, StoredFile)
        .join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .where(FinanceReceipt.supplier_invoice_id == invoice_id, FinanceReceipt.tenant_id == user.current_tenant_id, visible_clause(user))
        .order_by(FinanceReceipt.created_at, FinanceReceipt.id)
    ).all()
    return [ReceiptRow(receipt=r.FinanceReceipt, stored_file=r.StoredFile, created_by_name=None) for r in rows]


# ── Löschen ──────────────────────────────────────────────────────────────────────────────


def delete_receipt(db: Session, receipt: FinanceReceipt, stored_file: StoredFile) -> None:
    """Beleg samt Datei löschen (FileEraser: Objekt, Vorschau, Löschjournal). Committet."""
    from app.services.file_eraser import FileEraser

    if receipt.ledger_entry_id is not None:
        entry = db.get(LedgerEntry, receipt.ledger_entry_id)
        if entry is not None and entry_is_frozen(db, entry):
            raise ReceiptError("entry_frozen")
    elif receipt.transaction_id is not None:
        transaction = db.get(FinanceTransaction, receipt.transaction_id)
        if transaction is not None and is_frozen(db, transaction):
            raise ReceiptError("transaction_frozen")
    elif receipt.supplier_invoice_id is not None:
        # Beleg einer erfassten Lieferantenrechnung bleibt im Original erhalten (1.19 GP6); nur im Entwurf löschbar
        from app.models.supplier_invoice_entities import SupplierInvoice

        invoice = db.get(SupplierInvoice, receipt.supplier_invoice_id)
        if invoice is not None and invoice.status != "draft":
            raise ReceiptError("supplier_invoice_frozen")
    eraser = FileEraser()
    db.delete(receipt)
    db.flush()
    eraser.erase_if_unreferenced(db, [stored_file.id])
    db.commit()
    eraser.after_commit(db)


def erase_files(db: Session, stored_file_ids: list[int]) -> None:
    """Dateien gelöschter Belege entfernen (z. B. nach dem Löschen der Buchung; die Verknüpfung ist
    per Kaskade weg). Committet."""
    if not stored_file_ids:
        return
    from app.services.file_eraser import FileEraser

    eraser = FileEraser()
    eraser.erase_if_unreferenced(db, stored_file_ids)
    db.commit()
    eraser.after_commit(db)


def file_ids_for_transaction(db: Session, transaction_id: int | None) -> list[int]:
    if transaction_id is None:
        return []
    return list(db.scalars(select(FinanceReceipt.stored_file_id).where(FinanceReceipt.transaction_id == transaction_id)))


def file_ids_for_entry(db: Session, entry_id: int | None) -> list[int]:
    if entry_id is None:
        return []
    return list(db.scalars(select(FinanceReceipt.stored_file_id).where(FinanceReceipt.ledger_entry_id == entry_id)))


def file_ids_for_collected_fine(db: Session, model, fine_id: int) -> list[int]:
    """Belege der Einzugsbuchung einer Busse (AttendanceFine/TodoFine). Die Routen «Wiedereröffnen»
    holen sie vorher und rufen danach ``erase_files`` - die Buchung fällt dort weg, die Verknüpfung
    per Kaskade. Bewusst in den Routen statt im Service/Repository: so erreichen die Worker diesen
    Löschweg nicht (Import-Graph, tests/test_process_kind_secrets.py)."""
    return file_ids_for_transaction(db, db.scalar(select(model.collected_transaction_id).where(model.id == fine_id)))


# ── Darstellung ──────────────────────────────────────────────────────────────────────────


def read_model(row: ReceiptRow, *, transaction_public_id: uuid.UUID | None = None, entry_public_id: uuid.UUID | None = None, frozen: bool):
    from app.schemas.finance import FinanceReceiptRead

    stored = row.stored_file
    return FinanceReceiptRead(
        id=row.receipt.public_id,
        transaction_id=transaction_public_id,
        entry_id=entry_public_id,
        file_name=stored.original_name,
        mime_type=stored.mime_type,
        size_bytes=stored.file_size_bytes,
        scan_status=stored.scan_status,
        is_image=(stored.mime_type or "") in RECEIPT_IMAGE_MIMES,
        classification=content_access.effective_level(stored.classification, stored.classification_min),
        created_at=row.receipt.created_at,
        created_by_name=row.created_by_name,
        deletable=not frozen,
    )

