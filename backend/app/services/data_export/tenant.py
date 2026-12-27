"""Vereinsexport für die Weiterarbeit (Datenschutz-Audit D2, Umsetzungsplan Paket 6).

Anders als der Plattform-Export (tenant_export_service.py, Format für den Re-Import) ist dieses
Archiv für Menschen gedacht: Excel-Tabellen mit Namen statt IDs, Datum TT.MM.JJJJ, Beträge als
Zahl, dazu die PDFs abgeschlossener Protokolle, Fotos, Abgaben und Dokumente in sprechenden
Ordnern. Keine Zugangsdaten, keine technischen Tabellen.

Ablauf: ``request_export`` legt einen Auftrag an (Passwort verschlüsselt bis zum Bau),
``process_pending`` (Job tenant_data_export) baut das AES-ZIP, legt es im Objektspeicher ab und
leert das Passwort; nach ``EXPORT_TTL`` löscht derselbe Job die Datei.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text as sql
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core.storage import ABGABEBOX, MAIN, InvalidObjectKey, ObjectNotFound, get_object_store, key_from_legacy_path, storage_work_dir
from app.documents.strings import normalize_language, text
from app.models import TenantDataExport
from app.services import field_values
from app.services.data_export import workbook
from app.services.todo_fine_service import local_date, today  # Schweizer «heute», nie date.today() in UTC
from app.services.data_export.archive import EncryptedZip, safe_name, validate_password
from app.notifications.exports import on_export_finished as notify_export_finished
from app.core.lock_ids import EXPORT_REQUEST_LOCK_NAMESPACE

_logger = logging.getLogger(__name__)

EXPORT_TTL = timedelta(days=7)
# Ein Bau, der so lange "running" bleibt, ist mit dem Prozess gestorben (Neustart, OOM).
STALE_RUNNING = timedelta(hours=6)
ACTIVE_STATUSES = ("queued", "running")
# Namensraum für pg_advisory_xact_lock(ns, tenant_id) in request_export (documents/template_service:
# 909100015 und 909100016, weitere siehe dort)


class ExportInProgress(Exception):
    """Für den Mandanten läuft bereits ein Export."""


def _t(lang: str, key: str, **params: object) -> str:
    return text(lang, f"dataExport.{key}", **params)


def _rows(db: Session, statement: str, params: dict[str, Any]) -> list:
    return list(db.execute(sql(statement), params).mappings().all())


def _fmt_date(value: date | datetime | None) -> str:
    """Datum als TT.MM.JJJJ; Zeitstempel (timestamptz) nach Schweizer Zeit, nicht als UTC-Datum
    (00:30 am 1.1. gehört ins neue Jahr)."""
    if not value:
        return ""
    if isinstance(value, datetime):
        value = local_date(value)
    return value.strftime("%d.%m.%Y")


# ── Auftrag ──────────────────────────────────────────────────────────────


def request_export(db: Session, *, tenant_id: int, user_id: int, password: str, include_files: bool, language: str | None) -> TenantDataExport:
    secret = validate_password(password)
    # Prüfen und Anlegen unter einer Sperre je Mandant (bis Commit/Rollback): sonst sahen zwei
    # gleichzeitige Anfragen beide «keiner aktiv» und der Worker baute den Export zweimal.
    db.execute(sql("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": EXPORT_REQUEST_LOCK_NAMESPACE, "tenant_id": tenant_id})
    active = db.scalar(
        select(TenantDataExport.id).where(TenantDataExport.tenant_id == tenant_id, TenantDataExport.status.in_(ACTIVE_STATUSES))
    )
    if active is not None:
        raise ExportInProgress()
    job = TenantDataExport(
        tenant_id=tenant_id, requested_by=user_id, include_files=include_files,
        language=normalize_language(language), password_encrypted=encrypt_secret(secret),
    )
    db.add(job)
    db.flush()
    return job


def list_exports(db: Session, tenant_id: int, limit: int = 10) -> list[TenantDataExport]:
    return list(db.scalars(
        select(TenantDataExport).where(TenantDataExport.tenant_id == tenant_id).order_by(TenantDataExport.created_at.desc()).limit(limit)
    ))


def _object_key(job: TenantDataExport) -> str:
    return key_from_legacy_path(str(Path(settings.export_root) / "tenant-data" / f"{job.id}.zip"))


# ── Job ──────────────────────────────────────────────────────────────────


def process_pending(db: Session) -> dict[str, int]:
    """Job tenant_data_export: abgelaufene Dateien löschen, hängende Läufe beenden, dann höchstens
    einen wartenden Export bauen (ein grosser Export soll den Takt nicht für alle blockieren)."""
    result = {"expired": _expire(db), "stale": _fail_stale(db), "built": 0, "failed": 0}
    job = db.scalar(
        select(TenantDataExport).where(TenantDataExport.status == "queued").order_by(TenantDataExport.created_at)
        .limit(1).with_for_update(skip_locked=True)
    )
    if job is None:
        return result
    job.status, job.started_at = "running", datetime.now(UTC)
    db.commit()
    try:
        _build(db, job)
        result["built"] += 1
    except Exception as exc:  # noqa: BLE001 - Auftrag als fehlgeschlagen markieren, Fehler ins Fehlerprotokoll
        from app.core.error_log import record_system_error

        db.rollback()
        _logger.exception("Vereinsexport %s fehlgeschlagen", job.id)
        record_system_error(db, exc=exc, tenant_id=job.tenant_id)
        job = db.get(TenantDataExport, job.id)
        if job is not None:
            job.status, job.finished_at, job.password_encrypted = "failed", datetime.now(UTC), None
            job.error = type(exc).__name__
            notify_export_finished(db, job)
            db.commit()
        result["failed"] += 1
    return result


def _expire(db: Session) -> int:
    now = datetime.now(UTC)
    jobs = list(db.scalars(select(TenantDataExport).where(TenantDataExport.status == "done", TenantDataExport.expires_at < now)))
    store = get_object_store()
    for job in jobs:
        if job.object_key:
            store.delete(db, MAIN, job.object_key)
        job.status, job.object_key = "expired", None
    if jobs:
        db.commit()
    return len(jobs)


def _fail_stale(db: Session) -> int:
    cutoff = datetime.now(UTC) - STALE_RUNNING
    jobs = list(db.scalars(select(TenantDataExport).where(TenantDataExport.status == "running", TenantDataExport.started_at < cutoff)))
    for job in jobs:
        job.status, job.finished_at, job.password_encrypted, job.error = "failed", datetime.now(UTC), None, "timeout"
        notify_export_finished(db, job)
    if jobs:
        db.commit()
    return len(jobs)


def _build(db: Session, job: TenantDataExport) -> None:
    from app.models import Tenant

    password = decrypt_secret(job.password_encrypted or "")
    lang = normalize_language(job.language)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == job.tenant_id)) or ""
    work = storage_work_dir("tenant-data-export")
    archive = EncryptedZip(password, directory=work)
    try:
        missing = _write_contents(db, archive, job, lang, tenant_name, work)
        archive.close()
        key = _object_key(job)
        info = get_object_store().put_file(db, MAIN, key, archive.path, content_type="application/zip")
    except Exception:
        archive.discard()
        raise
    archive.path.unlink(missing_ok=True)
    try:
        now = datetime.now(UTC)
        job.status, job.finished_at, job.expires_at = "done", now, now + EXPORT_TTL
        job.object_key, job.size_bytes, job.password_encrypted = key, info.size, None
        job.filename = f"{_t(lang, 'tenant.prefix')}-{safe_name(tenant_name, 'Organisation')}-{today():%Y%m%d}.zip"
        job.error = f"missing:{missing}" if missing else None
        notify_export_finished(db, job)
        db.commit()
    except Exception:
        # Ohne gespeicherte Zeile fände der Ablauf-Job das Archiv nie mehr - z. B. wenn der Verein
        # während des Baus gelöscht wurde (Security-Review 2026-11-25): eigenes Objekt wieder weg
        db.rollback()
        try:
            get_object_store().delete(db, MAIN, key)
            db.commit()
        except Exception:  # noqa: BLE001 - Aufräumen best effort, der ursprüngliche Fehler zählt
            db.rollback()
            _logger.exception("Vereinsexport %s: Archiv nach Fehlschlag nicht gelöscht", key)
        raise


# ── Inhalt ───────────────────────────────────────────────────────────────


def _write_contents(db: Session, archive: EncryptedZip, job: TenantDataExport, lang: str, tenant_name: str, work: Path) -> int:
    tenant_id = job.tenant_id
    names = _person_names(db, tenant_id)
    books = {
        "members": [_members(db, tenant_id, lang)],
        "events": [_events(db, tenant_id, lang, names)],
        "attendance": [_attendance(db, tenant_id, lang, names)],
        "fines": [_fines(db, tenant_id, lang, names), _todo_fines(db, tenant_id, lang, names)],
        "finances": _finances(db, tenant_id, lang),
        "todos": [_todos(db, tenant_id, lang, names)],
        "uploads": [
            _uploads(db, tenant_id, lang, names), _upload_items(db, tenant_id, lang),
            _import_items(db, tenant_id, lang, names), _capture_changes(db, tenant_id, lang, names),
            _place_changes(db, tenant_id, lang, names),
        ],
        "protocolHistory": [_protocol_changes(db, tenant_id, lang, names)],
        "timeMarkers": [_time_markers(db, tenant_id, lang)],
    }
    for key, sheets in books.items():
        archive.add_bytes(f"{_t(lang, f'tenant.file.{key}')}.xlsx", workbook.build(sheets))
    lists_folder = _t(lang, "tenant.folder.lists")
    for name, sheet in _lists(db, tenant_id, lang, names):
        archive.add_bytes(f"{lists_folder}/{safe_name(name, 'Liste')}.xlsx", workbook.build([sheet]))

    missing = 0
    protocols_without_pdf: list[str] = []
    files = _protocol_pdfs(db, tenant_id, lang, protocols_without_pdf)
    include_files = job.include_files
    if include_files:
        files += _photos(db, tenant_id, lang) + _submissions(db, tenant_id, lang) + _documents(db, tenant_id, lang) + _receipts(db, tenant_id, lang)
    # Alle Abfragen sind gelaufen: Transaktion beenden, bevor Objekte geladen und verschlüsselt
    # werden (Minuten bis Stunden). Sonst bliebe die Verbindung untätig in der Transaktion und
    # PostgreSQL beendete sie nach dem Idle-Timeout der Rolle (Concurrency-Audit CONC-006).
    db.commit()
    for namespace, key, member in files:
        if not _add_object(archive, namespace, key, member, work):
            missing += 1

    readme = _t(
        lang, "tenantReadme", tenant=tenant_name, date=_fmt_date(today()),
        files=_t(lang, "tenant.withFiles" if include_files else "tenant.withoutFiles"),
    ).replace("\\n", "\n")
    if protocols_without_pdf:
        readme += "\n\n" + _t(lang, "tenant.protocolsWithoutPdf") + "\n" + "\n".join(f"- {item}" for item in protocols_without_pdf)
    if missing:
        readme += "\n\n" + _t(lang, "tenant.missingFiles", count=missing)
    archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.encode("utf-8"))
    return missing


def _add_object(archive: EncryptedZip, namespace: str, key: str, member: str, work: Path) -> bool:
    """Objekt über eine temporäre Datei ins ZIP (AES verschlüsselt nur ganze Einträge)."""
    tmp = work / f"obj-{datetime.now(UTC).timestamp():.6f}"
    try:
        with tmp.open("wb") as handle:
            for chunk in get_object_store().iter_bytes(namespace, key):
                handle.write(chunk)
        archive.add_file(member, tmp)
        return True
    except (ObjectNotFound, InvalidObjectKey):
        return False
    finally:
        tmp.unlink(missing_ok=True)


def _person_names(db: Session, tenant_id: int) -> dict[int, str]:
    return {
        row["id"]: row["name"]
        for row in _rows(db, "SELECT id, COALESCE(NULLIF(display_name, ''), trim(concat(first_name, ' ', last_name))) AS name FROM app_user WHERE tenant_id = :t", {"t": tenant_id})
    }


def _join(names: dict[int, str], ids: Any) -> str:
    if not isinstance(ids, list):
        return ""
    return ", ".join(names.get(int(item), "?") for item in ids if str(item).isdigit() or isinstance(item, int))


def _sheet(lang: str, section: str, columns: list[str], rows: list[list[Any]]) -> workbook.Sheet:
    return workbook.Sheet(title=_t(lang, f"tenant.sheet.{section}"), headers=[_t(lang, f"col.{column}") for column in columns], rows=rows)


def _members(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    rows = _rows(db, """
        SELECT u.id, u.first_name, u.last_name, u.display_name, u.nickname, u.email, u.is_active, u.joined_at, u.left_at
        FROM app_user u
        WHERE u.tenant_id = :t ORDER BY u.last_name, u.first_name, u.id
    """, {"t": tenant_id})
    from app.services.role_service import role_labels

    roles = role_labels(db, tenant_id, [r["id"] for r in rows], lang)
    # Übername (1.17) ist für alle sichtbar; Adresse, Telefon, Geburtsdatum stehen nicht im Gesamtexport
    columns = ["first_name", "last_name", "display_name", "nickname", "email", "role", "is_active", "joined_at", "left_at"]
    yes, no = _t(lang, "tenant.yes"), _t(lang, "tenant.no")
    return _sheet(lang, "members", columns, [
        [r["first_name"], r["last_name"], r["display_name"], r["nickname"], r["email"], roles.get(r["id"], ""), yes if r["is_active"] else no, _fmt_date(r["joined_at"]), _fmt_date(r["left_at"])]
        for r in rows
    ])


def _events(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    rows = _rows(db, """
        SELECT e.event_date, e.event_end_date, e.title, e.location, c.code AS category, e.tag, e.is_cancelled,
               e.organizer_ids, e.leadership_ids, e.participant_ids, e.description
        FROM event e LEFT JOIN event_category c ON c.id = e.event_category_id
        WHERE e.tenant_id = :t ORDER BY e.event_date, e.id
    """, {"t": tenant_id})
    columns = ["date", "end_date", "title", "location", "category", "tag", "cancelled", "organizers", "leadership", "participants", "description"]
    yes = _t(lang, "tenant.yes")
    return _sheet(lang, "events", columns, [
        [_fmt_date(r["event_date"]), _fmt_date(r["event_end_date"]), r["title"], r["location"], r["category"], r["tag"],
         yes if r["is_cancelled"] else "", _join(names, r["organizer_ids"]), _join(names, r["leadership_ids"]),
         _join(names, r["participant_ids"]), r["description"]]
        for r in rows
    ])


def _attendance(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Matrix Person × Sitzung aus den Anwesenheitsblöcken (Stand im Protokoll)."""
    sessions: list[tuple[int, str]] = []
    matrix: dict[str, dict[int, str]] = defaultdict(dict)
    for row in _rows(db, """
        SELECT p.id, p.protocol_number, p.protocol_date, b.configuration_snapshot_json AS config
        FROM protocol_element_block b
        JOIN protocol_element e ON e.id = b.protocol_element_id
        JOIN protocol p ON p.id = e.protocol_id
        JOIN element_type et ON et.id = b.element_type_id AND et.code = 'attendance'
        WHERE p.tenant_id = :t
        ORDER BY p.protocol_date, p.id, b.id
    """, {"t": tenant_id}):
        entries = (row["config"] or {}).get("attendance_entries") or []
        if not entries:
            continue
        if not sessions or sessions[-1][0] != row["id"]:
            sessions.append((row["id"], f"{_fmt_date(row['protocol_date'])} {row['protocol_number'] or ''}".strip()))
        for entry in entries:
            pid = entry.get("participant_id")
            person = names.get(pid) if isinstance(pid, int) else None
            person = person or entry.get("participant_name") or "?"
            status = entry.get("status")
            matrix[person][row["id"]] = _t(lang, f"tenant.attendance.{status}") if status in ("present", "late", "excused", "absent") else (status or "")
    headers = [_t(lang, "col.name")] + [label for _, label in sessions]
    rows = [[person] + [cells.get(pid, "") for pid, _ in sessions] for person, cells in sorted(matrix.items())]
    return workbook.Sheet(title=_t(lang, "tenant.sheet.attendance"), headers=headers, rows=rows)


def _fines(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    rows = _rows(db, """
        SELECT f.participant_id, f.participant_name_snapshot, p.protocol_date, p.protocol_number, f.fine_type, f.amount,
               a.currency_label, f.status, f.collected_at, f.delete_comment
        FROM attendance_fine f JOIN protocol p ON p.id = f.protocol_id JOIN finance_account a ON a.id = f.account_id
        WHERE p.tenant_id = :t ORDER BY p.protocol_date, f.id
    """, {"t": tenant_id})
    columns = ["name", "date", "protocol", "type", "amount", "currency", "status", "collected_at", "delete_comment"]
    return _sheet(lang, "fines", columns, [
        [names.get(r["participant_id"]) or r["participant_name_snapshot"], _fmt_date(r["protocol_date"]), r["protocol_number"],
         _t(lang, f"tenant.fineType.{r['fine_type']}"), float(r["amount"]) if r["amount"] is not None else None, r["currency_label"],
         _t(lang, f"tenant.fineStatus.{r['status']}"), _fmt_date(r["collected_at"]), r["delete_comment"]]
        for r in rows
    ])


def _todo_fines(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Fixierte Pendenzen-Bussen (Migration 0169); laufende sind berechnet, nicht gespeichert."""
    rows = _rows(db, """
        SELECT f.participant_id, f.participant_name_snapshot, f.task_snapshot, f.due_date, f.completed_on, f.days_late,
               f.rule_name_snapshot, f.tariff_name_snapshot, f.amount, a.currency_label, f.status, f.collected_at, f.delete_comment
        FROM todo_fine f LEFT JOIN finance_account a ON a.id = f.account_id
        WHERE f.tenant_id = :t ORDER BY f.completed_on, f.id
    """, {"t": tenant_id})
    columns = ["name", "task", "due_date", "completed_on", "days_late", "rule", "tariff", "amount", "currency", "status", "collected_at", "delete_comment"]
    return _sheet(lang, "todoFines", columns, [
        [names.get(r["participant_id"]) or r["participant_name_snapshot"], r["task_snapshot"], _fmt_date(r["due_date"]),
         _fmt_date(r["completed_on"]), r["days_late"], r["rule_name_snapshot"], r["tariff_name_snapshot"],
         float(r["amount"]) if r["amount"] is not None else None, r["currency_label"],
         _t(lang, f"tenant.fineStatus.{r['status']}"), _fmt_date(r["collected_at"]), r["delete_comment"]]
        for r in rows
    ])


def _finances(db: Session, tenant_id: int, lang: str) -> list[workbook.Sheet]:
    sheets = []
    for account in _rows(db, "SELECT id, name, currency_label FROM finance_account WHERE tenant_id = :t ORDER BY name, id", {"t": tenant_id}):
        rows = _rows(db, """
            SELECT t.transaction_date, t.description, t.amount, p.protocol_number,
                   (SELECT string_agg(s.original_name, ', ' ORDER BY r.created_at, r.id)
                      FROM finance_receipt r JOIN stored_file s ON s.id = r.stored_file_id
                     WHERE r.transaction_id = t.id) AS receipts
            FROM finance_transaction t LEFT JOIN protocol p ON p.id = t.protocol_id
            WHERE t.account_id = :a ORDER BY t.transaction_date, t.id
        """, {"a": account["id"]})
        sheets.append(workbook.Sheet(
            title=safe_name(account["name"], "Konto", max_length=31),
            headers=[
                _t(lang, "col.date"), _t(lang, "col.description"), _t(lang, "col.amount"), _t(lang, "col.currency"), _t(lang, "col.protocol"),
                # Belege an Buchungen (1.16): Dateinamen; die Dateien selbst im Ordner «Belege» (mit Dateien)
                _t(lang, "col.receipts"),
            ],
            rows=[[_fmt_date(r["transaction_date"]), r["description"], float(r["amount"]) if r["amount"] is not None else None,
                   account["currency_label"], r["protocol_number"], r["receipts"]] for r in rows],
        ))
    sheets.extend(_journals(db, tenant_id, lang))
    archive = archive_sheet(db, tenant_id, lang)
    if archive.rows:
        sheets.append(archive)
    return sheets or [workbook.Sheet(title=_t(lang, "tenant.sheet.finances"), headers=[_t(lang, "col.name")], rows=[])]


def _journals(db: Session, tenant_id: int, lang: str) -> list[workbook.Sheet]:
    """Journal je Buch (1.19 Finanz-Reste C5): jede Hauptbuchzeile mit Nummer, Datum, Text, Herkunft, Konto, Soll und
    Haben in Rappen-genauen Beträgen - auch die Journalbuchungen ohne Kassenbuch-Buchung (Abschreibungen, Rechnungen,
    Eröffnungen), die in den Konto-Blättern fehlen. Nur Bücher mit Buchungen."""
    sheets = []
    for book in _rows(db, "SELECT id, name FROM finance_book WHERE tenant_id = :t ORDER BY sort_index, id", {"t": tenant_id}):
        rows = _rows(db, """
            SELECT e.entry_number, e.entry_date, e.description, e.source, a.number AS account_number, a.name AS account_name,
                   l.debit_rappen, l.credit_rappen, COALESCE(l.currency, b.currency) AS currency
            FROM ledger_entry e
            JOIN finance_book b ON b.id = e.book_id AND b.tenant_id = e.tenant_id
            JOIN ledger_line l ON l.entry_id = e.id AND l.tenant_id = e.tenant_id
            JOIN ledger_account a ON a.id = l.ledger_account_id AND a.tenant_id = e.tenant_id
            WHERE e.tenant_id = :t AND e.book_id = :b
            ORDER BY e.entry_date, e.entry_number NULLS LAST, e.id, l.id
        """, {"t": tenant_id, "b": book["id"]})
        if not rows:
            continue
        sheets.append(workbook.Sheet(
            title=safe_name(_t(lang, "tenant.sheet.journal", book=book["name"]), "Journal", max_length=31),
            headers=[
                _t(lang, "col.entry_number"), _t(lang, "col.date"), _t(lang, "col.description"), _t(lang, "col.source"),
                _t(lang, "col.account"), _t(lang, "col.debit"), _t(lang, "col.credit"), _t(lang, "col.currency"),
            ],
            rows=[[r["entry_number"], _fmt_date(r["entry_date"]), r["description"], r["source"],
                   " ".join(x for x in (r["account_number"], r["account_name"]) if x),
                   _chf(r["debit_rappen"]), _chf(r["credit_rappen"]), r["currency"]] for r in rows],
        ))
    return sheets


def archive_sheet(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    """Finanz-Archiv (1.19 B0): alle importierten Archivzeilen aller Bücher, gekennzeichnet «Import/Archiv (ungeprüft)»,
    mit Rohwert und Auffälligkeiten. Texte bleiben Text (``workbook.build`` macht aus «=…» nie eine Formel)."""
    rows = _rows(db, """
        SELECT fb.name AS book, b.year_label, b.source_filename, e.row_number, e.entry_date, e.date_raw, e.description,
               e.category, la.number AS account_number, COALESCE(la.name, la.template_key) AS account_name,
               e.amount_rappen, e.amount_raw, e.balance_rappen, e.receipt, e.warnings, e.kind, fb.currency
          FROM finance_archive_entry e
          JOIN finance_archive_batch b ON b.id = e.batch_id AND b.tenant_id = e.tenant_id
          JOIN finance_book fb ON fb.id = b.book_id AND fb.tenant_id = b.tenant_id
          LEFT JOIN ledger_account la ON la.id = e.account_id AND la.tenant_id = e.tenant_id
         WHERE e.tenant_id = :t
         ORDER BY fb.sort_index, fb.id, b.year_start, e.row_number, e.id
    """, {"t": tenant_id})
    marker = _t(lang, "finance.archiveMarker")
    return workbook.Sheet(
        title=_t(lang, "tenant.sheet.archive"),
        headers=[
            _t(lang, "col.source"), _t(lang, "col.book"), _t(lang, "col.year"), _t(lang, "col.name"), _t(lang, "col.position"),
            _t(lang, "col.date"), _t(lang, "col.description"), _t(lang, "col.category"), _t(lang, "col.account"),
            _t(lang, "col.income"), _t(lang, "col.expense"), _t(lang, "col.raw_value"), _t(lang, "col.balance"),
            _t(lang, "col.receipt_number"), _t(lang, "col.currency"), _t(lang, "col.type"), _t(lang, "col.warnings"),
        ],
        rows=[[
            marker, r["book"], r["year_label"], r["source_filename"], r["row_number"],
            _fmt_date(r["entry_date"]) if r["entry_date"] else r["date_raw"], r["description"], r["category"],
            " ".join(x for x in (r["account_number"], r["account_name"]) if x),
            # Summen-/Übertragszeilen nie in Einnahme/Ausgabe (eine Excel-Summe der Spalte zählte sonst doppelt)
            _chf(r["amount_rappen"]) if r["kind"] == "entry" and (r["amount_rappen"] or 0) > 0 else None,
            _chf(-r["amount_rappen"]) if r["kind"] == "entry" and (r["amount_rappen"] or 0) < 0 else None,
            r["amount_raw"] if r["amount_rappen"] is None or r["kind"] != "entry" else None, _chf(r["balance_rappen"]),
            r["receipt"], r["currency"], _t(lang, f"archiveKind.{r['kind']}"),
            ", ".join(_t(lang, f"archiveWarning.{code}") for code in (r["warnings"] or [])),
        ] for r in rows],
    )


def _chf(rappen: int | None) -> float | None:
    """Rappen -> Betrag für die Tabelle (exakt über Decimal, erst dann als Zahl für Excel)."""
    if not rappen:
        return None
    from decimal import Decimal

    return float(Decimal(int(rappen)) / Decimal(100))


def _todos(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Alle Pendenzen des Vereins, bewusst ohne Sichtbarkeitsregel (todo_visibility) - Entscheid
    Querreview 1.14 (10.12.2026): der Vereinsexport ist ein Administrationswerkzeug (Recht
    ``data.export``, verschlüsseltes Archiv für die Weiterarbeit bzw. den Wechsel), kein Lesepfad einer
    Person. Er enthält ohnehin alle übrigen Daten des Vereins (Protokolle, Finanzen mit
    Buchungstexten, Personen); eine gefilterte Pendenzenliste wäre unvollständig, ohne etwas zu
    schützen. Test: test_review_1_14_todo_exports.py."""
    rows = _rows(db, """
        SELECT t.id, t.task, t.due_date, s.code AS status, t.completed_at, t.assigned_participant_id, t.assigned_user_id,
               p.protocol_number, t.notes,
               COALESCE((SELECT array_agg(x.participant_id ORDER BY x.sort_index) FROM protocol_todo_assignee x WHERE x.protocol_todo_id = t.id),
                        -- Sammelpendenz: an der Eltern-Pendenz die Personen ihrer Kinder
                        (SELECT array_agg(c.assigned_participant_id ORDER BY c.id) FROM protocol_todo c
                          WHERE c.parent_id = t.id AND NOT c.pending_delete AND c.assigned_participant_id IS NOT NULL),
                        '{}') AS assignees
        FROM protocol_todo t
        JOIN todo_status s ON s.id = t.todo_status_id
        LEFT JOIN protocol_element_block b ON b.id = t.protocol_element_block_id
        LEFT JOIN protocol_element e ON e.id = b.protocol_element_id
        LEFT JOIN protocol p ON p.id = e.protocol_id
        WHERE t.tenant_id = :t AND NOT t.pending_delete
        ORDER BY t.due_date NULLS LAST, t.id
    """, {"t": tenant_id})
    columns = ["task", "assignees", "due_date", "status", "completed_at", "protocol", "notes"]
    out = []
    for r in rows:
        ids = list(r["assignees"] or []) or [i for i in (r["assigned_participant_id"], r["assigned_user_id"]) if i]
        out.append([r["task"], ", ".join(dict.fromkeys(names.get(i, "?") for i in ids)), _fmt_date(r["due_date"]), r["status"],
                    _fmt_date(r["completed_at"]), r["protocol_number"], r["notes"]])
    return _sheet(lang, "todos", columns, out)


def _lists(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> list[tuple[str, workbook.Sheet]]:
    events = {r["id"]: f"{_fmt_date(r['event_date'])} {r['title'] or ''}".strip() for r in _rows(db, "SELECT id, event_date, title FROM event WHERE tenant_id = :t", {"t": tenant_id})}

    yes, no = _t(lang, "tenant.yes"), _t(lang, "tenant.no")

    def value(column: dict, raw: Any) -> Any:
        raw = raw or {}
        kind = column["value_type"]
        if kind in field_values.SCALAR_TYPES:
            # Zahl/Datum als echte Excel-Zelle, Auswahl als Text der Option, Ja/Nein als Wort
            field = field_values.Field.of(column)
            if kind == field_values.BOOLEAN:
                return yes if field_values.bool_of(raw) else no
            plain = field_values.plain_value(field, raw)
            return "" if plain is None else plain
        if kind == "participant":
            return names.get(raw.get("participant_id"), "") if raw.get("participant_id") else ""
        if kind == "participants":
            return _join(names, raw.get("participant_ids"))
        if kind == "event":
            return events.get(raw.get("event_id"), "") if raw.get("event_id") else ""
        return ""

    result = []
    for definition in _rows(db, "SELECT id, name FROM list_definition WHERE tenant_id = :t ORDER BY name, id", {"t": tenant_id}):
        # Alle Spalten der Liste in ihrer Reihenfolge (Migration 0186)
        columns = _rows(db, "SELECT key, title, value_type, config_json FROM list_column WHERE list_definition_id = :d ORDER BY sort_index, id", {"d": definition["id"]})
        entries = _rows(db, "SELECT values_json FROM list_entry WHERE list_definition_id = :d ORDER BY sort_index, id", {"d": definition["id"]})
        headers = [column["title"] or str(index + 1) for index, column in enumerate(columns)]
        rows = [
            [value(column, (entry["values_json"] or {}).get(column["key"]) or {}) for column in columns]
            for entry in entries
        ]
        result.append((definition["name"], workbook.Sheet(title=safe_name(definition["name"], "Liste", max_length=31), headers=headers, rows=rows)))
    return result


def _protocol_pdfs(db: Session, tenant_id: int, lang: str, without_pdf: list[str]) -> list[tuple[str, str, str]]:
    """Neuestes PDF je abgeschlossenem Protokoll (das finale, siehe documents/service.py)."""
    folder = _t(lang, "tenant.folder.protocols")
    files = []
    for row in _rows(db, """
        SELECT p.protocol_number, p.title, p.protocol_date, s.storage_path
        FROM protocol p
        LEFT JOIN LATERAL (
            SELECT x.stored_file_id FROM document_export x
            WHERE x.protocol_id = p.id AND x.document_type = 'protocol' AND x.stored_file_id IS NOT NULL
            ORDER BY x.created_at DESC, x.id DESC LIMIT 1
        ) latest ON true
        LEFT JOIN stored_file s ON s.id = latest.stored_file_id
        WHERE p.tenant_id = :t AND p.status = 'abgeschlossen'
        ORDER BY p.protocol_date, p.id
    """, {"t": tenant_id}):
        label = " ".join(part for part in (_fmt_date(row["protocol_date"]), row["protocol_number"], row["title"]) if part)
        if row["storage_path"]:
            files.append((MAIN, row["storage_path"], f"{folder}/{safe_name(label, 'Protokoll')}.pdf"))
        else:
            without_pdf.append(label)
    return files


def _photos(db: Session, tenant_id: int, lang: str) -> list[tuple[str, str, str]]:
    """Fotos im ersten Album, sonst im Ordner des Termins, sonst unter «Galerie»; Originale mit EXIF."""
    folder, gallery = _t(lang, "tenant.folder.photos"), _t(lang, "tenant.folder.gallery")
    rows = _rows(db, """
        SELECT s.id, s.original_name, s.storage_path,
               (SELECT a.name FROM photo_album_item i JOIN photo_album a ON a.id = i.album_id
                 WHERE i.file_id = s.public_id AND a.tenant_id = :t ORDER BY a.name LIMIT 1) AS album,
               e.event_date, e.title AS event_title,
               EXISTS (SELECT 1 FROM submission_upload_file u WHERE u.stored_file_id = s.id) AS abgabebox
        FROM gallery_image g
        JOIN stored_file s ON s.id = g.stored_file_id
        LEFT JOIN event e ON e.id = g.event_id
        WHERE g.tenant_id = :t AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY s.created_at, s.id
    """, {"t": tenant_id})
    files = []
    for r in rows:
        if r["album"]:
            sub = safe_name(r["album"], gallery)
        elif r["event_title"] or r["event_date"]:
            sub = safe_name(f"{_fmt_date(r['event_date'])} {r['event_title'] or ''}".strip(), gallery)
        else:
            sub = gallery
        files.append((ABGABEBOX if r["abgabebox"] else MAIN, r["storage_path"], f"{folder}/{sub}/{safe_name(r['original_name'])}"))
    return files


def _submissions(db: Session, tenant_id: int, lang: str) -> list[tuple[str, str, str]]:
    folder = _t(lang, "tenant.folder.submissions")
    rows = _rows(db, """
        SELECT a.title AS assignment, s.original_name, s.storage_path,
               e.event_date, e.title AS event_title, le.sort_index AS entry_index, ld.name AS list_name,
               COALESCE(m.name, md.name) AS manual_name
        FROM submission_upload_file f
        JOIN submission_upload u ON u.id = f.upload_id
        JOIN submission_assignment a ON a.id = u.assignment_id
        JOIN stored_file s ON s.id = f.stored_file_id
        LEFT JOIN event e ON e.id = u.event_id
        LEFT JOIN list_entry le ON le.id = u.list_entry_id
        LEFT JOIN list_definition ld ON ld.id = le.list_definition_id
        -- Elemente einer Einzelabgabe (0198): eigenes Element bzw. Standard-Element (ohne Ziel)
        LEFT JOIN submission_manual_element m ON m.id = u.manual_element_id
        LEFT JOIN submission_manual_element md
          ON md.assignment_id = a.id AND md.is_default AND u.event_id IS NULL AND u.list_entry_id IS NULL AND u.manual_element_id IS NULL
        WHERE a.tenant_id = :t AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY a.title, u.id, f.sort_index
    """, {"t": tenant_id})
    files = []
    for r in rows:
        if r["event_title"] or r["event_date"]:
            element = f"{_fmt_date(r['event_date'])} {r['event_title'] or ''}".strip()
        elif r["entry_index"] is not None:
            element = f"{r['list_name'] or ''} {r['entry_index'] + 1}".strip()
        elif r["manual_name"]:
            element = r["manual_name"]
        else:
            element = "-"
        member = f"{folder}/{safe_name(r['assignment'], 'Abgabe')}/{safe_name(element, '-')}/{safe_name(r['original_name'])}"
        files.append((ABGABEBOX, r["storage_path"], member))
    return files


def _documents(db: Session, tenant_id: int, lang: str) -> list[tuple[str, str, str]]:
    folder = _t(lang, "tenant.folder.documents")
    rows = _rows(db, """
        SELECT d.display_name, s.original_name, s.storage_path
        FROM document d
        JOIN document_file f ON f.document_version_id = d.current_version_id AND f.role = 'original'
        JOIN stored_file s ON s.id = f.stored_file_id
        WHERE d.tenant_id = :t AND d.source_kind = 'upload' AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY d.display_name, d.id
    """, {"t": tenant_id})
    return [(MAIN, r["storage_path"], f"{folder}/{safe_name(r['original_name'] or r['display_name'])}") for r in rows]


def _receipts(db: Session, tenant_id: int, lang: str) -> list[tuple[str, str, str]]:
    """Belege an Buchungen (1.16): Ordner «Belege»/<Konto>/<Datum Text - Datei>."""
    folder = _t(lang, "tenant.folder.receipts")
    rows = _rows(db, """
        SELECT a.name AS account, t.transaction_date, t.description, s.original_name, s.storage_path
        FROM finance_receipt r
        JOIN finance_transaction t ON t.id = r.transaction_id
        JOIN finance_account a ON a.id = t.account_id
        JOIN stored_file s ON s.id = r.stored_file_id
        WHERE r.tenant_id = :t AND a.tenant_id = :t AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY a.name, t.transaction_date, t.id, r.id
    """, {"t": tenant_id})
    return [
        (MAIN, r["storage_path"], f"{folder}/{safe_name(r['account'], 'Konto')}/"
         f"{safe_name(_fmt_date(r['transaction_date']) + ' ' + (r['description'] or '')[:40] + ' - ' + (r['original_name'] or ''), 'Beleg', max_length=120)}")
        for r in rows
    ]


def _uploads(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Upload-Verlauf (0250): Vorgänge mit Zählern; die Einträge je Datei folgen in _upload_items."""
    rows = _rows(db, """
        SELECT j.channel, j.created_at, j.created_by, j.actor_kind, j.status, j.total, j.uploaded, j.duplicates,
               j.rejected + j.infected + j.failed AS rejected
        FROM upload_job j WHERE j.tenant_id = :t ORDER BY j.created_at, j.id
    """, {"t": tenant_id})
    columns = ["created_at", "channel", "person", "status", "total", "uploaded", "duplicates", "rejected"]
    return _sheet(lang, "uploads", columns, [
        [_fmt_date(r["created_at"]), r["channel"], names.get(r["created_by"], "") if r["actor_kind"] == "user" and r["created_by"] else "",
         r["status"], r["total"], r["uploaded"], r["duplicates"], r["rejected"]]
        for r in rows
    ])


def _fmt_capture(value: datetime | None, has_time: bool) -> str:
    """Korrigiertes Aufnahmedatum wie in der App: Datum, mit Uhrzeit nur wenn erfasst (Zürcher Zeit)."""
    if value is None:
        return ""
    local = value.astimezone(ZoneInfo("Europe/Zurich"))
    return local.strftime("%d.%m.%Y %H:%M" if has_time else "%d.%m.%Y")


def _upload_items(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    """Einträge des Upload-Verlaufs je Datei (Datenschutz-Entscheid F-6, 1.6): Name, Ergebnis und
    Grund - auch abgelehnte Dateien, deren Name nur hier gespeichert ist."""
    rows = _rows(db, """
        SELECT j.created_at, j.channel, i.original_name, i.status, i.reason_code, i.size_bytes
        FROM upload_job_item i JOIN upload_job j ON j.id = i.upload_job_id AND j.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t ORDER BY j.created_at, j.id, i.position, i.id
    """, {"t": tenant_id})
    columns = ["created_at", "channel", "name", "status", "reason", "size_bytes"]
    return _sheet(lang, "uploadItems", columns, [
        [_fmt_date(r["created_at"]), r["channel"], r["original_name"] or "", r["status"], r["reason_code"] or "", r["size_bytes"]]
        for r in rows
    ])


def _import_items(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Datei-Import (0230) je Eintrag: Quellpfad samt Ordnernamen, Ergebnis, Tags, Alben (F-6)."""
    rows = _rows(db, """
        SELECT j.created_at, j.requested_by, j.source, i.path, i.status, i.result_code, i.tags, i.albums, i.estimated_date
        FROM import_item i JOIN import_job j ON j.id = i.job_id AND j.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t ORDER BY j.created_at, j.id, i.path
    """, {"t": tenant_id})
    columns = ["created_at", "person", "source", "path", "status", "reason", "tags", "albums", "estimated_date"]

    def joined(value: Any) -> str:
        return ", ".join(str(item) for item in value) if isinstance(value, list) else ""

    return _sheet(lang, "importItems", columns, [
        [_fmt_date(r["created_at"]), names.get(r["requested_by"], "") if r["requested_by"] else "", r["source"], r["path"], r["status"],
         r["result_code"] or "", joined(r["tags"]), joined(r["albums"]), _fmt_date(r["estimated_date"])]
        for r in rows
    ])


def _capture_changes(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Datumskorrekturen (0251) je Foto: vorher/nachher, wer, wann, rückgängig gemacht (F-6)."""
    rows = _rows(db, """
        SELECT b.created_at, b.created_by, b.mode, b.undone_at, f.original_name,
               i.prev_corrected_at, i.prev_has_time, i.new_corrected_at, i.new_has_time
        FROM capture_change_item i
        JOIN capture_change_batch b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
        JOIN stored_file f ON f.id = i.stored_file_id AND f.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t ORDER BY b.created_at, b.id, i.id
    """, {"t": tenant_id})
    columns = ["created_at", "person", "mode", "name", "before", "after", "undone_at"]
    return _sheet(lang, "captureChanges", columns, [
        [_fmt_date(r["created_at"]), names.get(r["created_by"], "") if r["created_by"] else "", r["mode"], r["original_name"] or "",
         _fmt_capture(r["prev_corrected_at"], r["prev_has_time"]), _fmt_capture(r["new_corrected_at"], r["new_has_time"]),
         _fmt_date(r["undone_at"])]
        for r in rows
    ])


def _time_markers(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    """Aktivitäten (Zeitmarker, 0300) mit Quelle und Anzahl zugeordneter Fotos. Zeiten sind
    Wanduhrzeit (wie die App); Zugangsdaten der Verbindungen gehören nie in den Export."""
    rows = _rows(db, """
        SELECT m.title, m.kind, m.starts_at, m.ends_at, m.all_day, m.location, m.origin,
               s.title AS source_title,
               (SELECT count(*) FROM photo_time_marker_link l
                 WHERE l.marker_id = m.id AND l.tenant_id = m.tenant_id) AS photos
        FROM time_marker m
        LEFT JOIN integration_source s ON s.id = m.source_id AND s.tenant_id = m.tenant_id
        WHERE m.tenant_id = :t AND m.deleted_at IS NULL ORDER BY m.starts_at, m.title
    """, {"t": tenant_id})

    def wall(value: datetime, all_day: bool) -> str:
        naive = value.astimezone(UTC).replace(tzinfo=None)
        return naive.strftime("%d.%m.%Y") if all_day else naive.strftime("%d.%m.%Y %H:%M")

    columns = ["title", "kind", "start", "end", "location", "source", "photos"]
    return _sheet(lang, "timeMarkers", columns, [
        [r["title"], r["kind"], wall(r["starts_at"], r["all_day"]),
         wall(r["ends_at"] - timedelta(days=1), True) if r["all_day"] else wall(r["ends_at"], False),
         r["location"] or "", r["source_title"] or r["origin"], int(r["photos"] or 0)]
        for r in rows
    ])


PLACE_CHANGES_SQL = """
    SELECT b.created_at AS at, b.created_by AS person_id, b.mode, b.undone_at, f.original_name,
           COALESCE(gp.name, i.prev_place_key) AS before, COALESCE(gn.name, i.new_place_key) AS after
    FROM place_change_item i
    JOIN place_change_batch b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
    JOIN stored_file f ON f.id = i.stored_file_id AND f.tenant_id = i.tenant_id
    LEFT JOIN geo_place gp ON gp.place_key = i.prev_place_key
    LEFT JOIN geo_place gn ON gn.place_key = i.new_place_key
    WHERE i.tenant_id = :t {batch_filter}
    UNION ALL
    -- Von Hand gesetzte Orte (photo_location.source = 'manual'): aktueller Stand je Foto
    SELECT pl.updated_at, pl.set_by, 'manual', NULL, f.original_name, NULL,
           COALESCE(pl.place_name, pl.locality_name, pl.place_key)
    FROM photo_location pl
    JOIN stored_file f ON f.id = pl.stored_file_id AND f.tenant_id = pl.tenant_id
    WHERE pl.tenant_id = :t AND pl.source = 'manual' {manual_filter}
    ORDER BY 1, 5
"""


def place_change_rows(db: Session, tenant_id: int, person_id: int | None = None) -> list:
    """Ortsänderungen (0260): Rückgängig-Historie aus place_change_batch/_item (vorher/nachher als
    Ortsname) und die von Hand gesetzten Orte. person_id: nur Änderungen dieser Person (Auskunft)."""
    statement = PLACE_CHANGES_SQL.format(  # sql-ok: feste Filterbausteine, Werte gebunden
        batch_filter="AND b.created_by = :p" if person_id is not None else "",
        manual_filter="AND pl.set_by = :p" if person_id is not None else "",
    )
    params: dict[str, Any] = {"t": tenant_id}
    if person_id is not None:
        params["p"] = person_id
    return _rows(db, statement, params)


def protocol_change_rows(db: Session, tenant_id: int, *, person_id: int | None = None) -> list[dict]:
    """Änderungsverlauf der Protokolle (Collaboration 1.7, Migration 0284): wer, wann, welches
    Traktandum bzw. welcher Abschnitt, welche Art - ohne Inhalte. Mit ``person_id`` nur die eigenen."""
    return _rows(db, """
        SELECT l.created_at, l.actor_user_id, l.kind, l.revision, p.protocol_number, p.protocol_date,
               e.section_name_snapshot AS element, b.title_snapshot AS block
        FROM protocol_change_log l
        JOIN protocol p ON p.id = l.protocol_id AND p.tenant_id = l.tenant_id
        LEFT JOIN protocol_element e ON e.id = l.protocol_element_id
        LEFT JOIN protocol_element_block b ON b.id = l.protocol_element_block_id
        WHERE l.tenant_id = :t AND (CAST(:pid AS bigint) IS NULL OR l.actor_user_id = :pid)
        ORDER BY l.created_at, l.id
    """, {"t": tenant_id, "pid": person_id})


def _protocol_changes(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Änderungsverlauf der Protokolle (Datenschutz analog F-6): wer, wann, was (ohne Inhalt)."""
    columns = ["created_at", "person", "protocol", "date", "element", "block", "kind"]
    return _sheet(lang, "protocolChanges", columns, [
        [_fmt_date(r["created_at"]), names.get(r["actor_user_id"], "") if r["actor_user_id"] else "", r["protocol_number"],
         _fmt_date(r["protocol_date"]), r["element"] or "", r["block"] or "", r["kind"]]
        for r in protocol_change_rows(db, tenant_id)
    ])


def _place_changes(db: Session, tenant_id: int, lang: str, names: dict[int, str]) -> workbook.Sheet:
    """Ortsänderungen je Foto (Datenschutz-Entscheid zu F-6, 1.6): wer, wann, vorher/nachher, rückgängig."""
    columns = ["created_at", "person", "mode", "name", "before", "after", "undone_at"]
    return _sheet(lang, "placeChanges", columns, [
        [_fmt_date(r["at"]), names.get(r["person_id"], "") if r["person_id"] else "", r["mode"], r["original_name"] or "",
         r["before"] or "", r["after"] or "", _fmt_date(r["undone_at"])]
        for r in place_change_rows(db, tenant_id)
    ])
