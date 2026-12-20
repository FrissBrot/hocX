"""Export der Mitgliederliste (hocX 1.18, P8).

Die gewählten und sichtbaren Spalten der Tabelle (``participant_table_service``) als XLSX oder CSV,
immer in einem passwortgeschützten ZIP (gleicher Baustein wie die Datenauskunft,
``data_export/archive.encrypt_single``) - Mitgliederlisten verlassen hocX nur verschlüsselt
(SECURITY-RULES §4.4). Die Datei trägt eine Datenmarke nach den enthaltenen Stufen; der Audit-Eintrag
nennt die Spaltennamen und die Anzahl, nie Werte.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.services.data_export import archive, workbook
from app.services.participant_table_service import TableQuery, build_table
from app.schemas.participant_table import ColumnType, MAX_TABLE_LIMIT, TableColumnInfo

# Spaltenüberschriften je Sprache (feste Spalten). Listenspalten tragen den Listennamen.
_COLUMN_LABELS: dict[str, dict[str, str]] = {
    "display_name": {"de": "Name", "fr": "Nom", "it": "Nome", "en": "Name"},
    "nickname": {"de": "Übername", "fr": "Surnom", "it": "Soprannome", "en": "Nickname"},
    "email": {"de": "E-Mail", "fr": "E-mail", "it": "E-mail", "en": "Email"},
    "address": {"de": "Adresse", "fr": "Adresse", "it": "Indirizzo", "en": "Address"},
    "phone": {"de": "Telefon", "fr": "Téléphone", "it": "Telefono", "en": "Phone"},
    "birthdate": {"de": "Geburtsdatum", "fr": "Date de naissance", "it": "Data di nascita", "en": "Date of birth"},
    "age": {"de": "Alter", "fr": "Âge", "it": "Età", "en": "Age"},
    "joined_at": {"de": "Eintritt", "fr": "Entrée", "it": "Entrata", "en": "Joined"},
    "left_at": {"de": "Austritt", "fr": "Sortie", "it": "Uscita", "en": "Left"},
    "roles": {"de": "Rollen", "fr": "Rôles", "it": "Ruoli", "en": "Roles"},
    "tariff": {"de": "Tarifgruppe", "fr": "Groupe tarifaire", "it": "Gruppo tariffario", "en": "Tariff group"},
    "dues": {"de": "Beitrag", "fr": "Cotisation", "it": "Quota", "en": "Dues"},
}
# Beitragsstatus (F5) als Klartext im Export; «none»/fehlend bleibt leer.
_DUES_LABELS: dict[str, dict[str, str]] = {
    "paid": {"de": "bezahlt", "fr": "payé", "it": "pagato", "en": "paid"},
    "open": {"de": "offen", "fr": "ouvert", "it": "aperto", "en": "open"},
    "overdue": {"de": "überfällig", "fr": "en retard", "it": "scaduto", "en": "overdue"},
}
_SHEET_TITLE = {"de": "Mitglieder", "fr": "Membres", "it": "Membri", "en": "Members"}
_MARK = {
    "internal": {"de": "intern", "fr": "interne", "it": "interno", "en": "internal"},
    "confidential": {"de": "vertraulich", "fr": "confidentiel", "it": "confidenziale", "en": "confidential"},
}
_README = {
    "de": "Diese Datei enthält Mitgliederdaten ({mark}). Bitte vertraulich behandeln und nach Gebrauch löschen.",
    "fr": "Ce fichier contient des données de membres ({mark}). À traiter de manière confidentielle et à supprimer après usage.",
    "it": "Questo file contiene dati dei membri ({mark}). Trattare in modo riservato ed eliminare dopo l'uso.",
    "en": "This file contains member data ({mark}). Treat it confidentially and delete it after use.",
}
_CONTACT_DETAIL_KEYS = {"address", "phone", "birthdate", "age"}


def _lang(user: CurrentUser) -> str:
    lang = (user.preferred_language or "de").split("-")[0]
    return lang if lang in ("de", "fr", "it", "en") else "de"


def _label(column: TableColumnInfo, lang: str) -> str:
    if column.type == ColumnType.LIST:
        return column.label or column.key
    return _COLUMN_LABELS.get(column.key, {}).get(lang, column.key)


def _mark(columns: list[TableColumnInfo]) -> str:
    """Datenmarke nach enthaltenen Stufen: «vertraulich», sobald eine Kontaktdaten-Spalte dabei ist."""
    return "confidential" if any(c.key in _CONTACT_DETAIL_KEYS for c in columns) else "internal"


def _cell_text(value: Any) -> Any:
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("name") or item.get("label") or ""))
            else:
                parts.append(str(item))
        return "; ".join(part for part in parts if part)
    return value


def _rows(table, columns: list[TableColumnInfo], lang: str) -> list[list[Any]]:
    result = []
    for row in table.rows:
        line: list[Any] = [row.display_name]
        for column in columns:
            if column.key == "display_name":
                continue
            value = row.cells.get(column.key)
            if column.key == "dues":
                value = _DUES_LABELS.get(value, {}).get(lang) if value else None
            line.append(_cell_text(value))
        result.append(line)
    return result


def build_export(db: Session, user: CurrentUser, query: TableQuery, *, fmt: str, password: str) -> tuple[bytes, str, dict[str, Any]]:
    """Erzeugt das passwortgeschützte ZIP (Bytes), den Dateinamen und die Audit-Angaben (ohne Werte).
    ``query`` wurde schon in der Route über ``build_table`` geprüft (Sichtbarkeit, 403 bei unzulässigen
    Parametern)."""
    query.skip = 0
    query.limit = MAX_TABLE_LIMIT
    table = build_table(db, user, query)
    lang = _lang(user)
    # Name-Spalte steht immer zuerst; die gewählten Spalten folgen in ihrer Reihenfolge.
    name_col = TableColumnInfo(key="display_name", type=ColumnType.TEXT)
    ordered = [name_col, *[c for c in table.columns if c.key != "display_name"]]
    headers = [_label(col, lang) for col in ordered]
    data_rows = _rows(table, ordered, lang)
    mark_label = _MARK[_mark(table.columns)][lang]
    readme = _README[lang].format(mark=mark_label)

    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(headers)
        for line in data_rows:
            writer.writerow(["" if value is None else (value.isoformat() if isinstance(value, date) else value) for value in line])
        payload = buffer.getvalue().encode("utf-8-sig")
        data_name = "mitglieder.csv"
    else:
        sheet = workbook.Sheet(title=_SHEET_TITLE[lang], headers=headers, rows=data_rows)
        payload = workbook.build([sheet])
        data_name = "mitglieder.xlsx"

    zip_blob = _zip_with_readme(data_name, payload, readme, password)
    return zip_blob, "mitglieder-export.zip", audit_details(table)


def _zip_with_readme(data_name: str, payload: bytes, readme: str, password: str) -> bytes:
    encrypted = archive.EncryptedZip(password)
    try:
        encrypted.add_bytes(archive.safe_name(data_name, "export"), payload)
        encrypted.add_bytes("LIESMICH.txt", readme.encode("utf-8"))
        path = encrypted.close()
        return path.read_bytes()
    finally:
        path = encrypted.path
        path.unlink(missing_ok=True)


def audit_details(table) -> dict[str, Any]:
    """Audit ``participant.exported`` ohne Werte: Spaltennamen (Keys), Anzahl Spalten und Zeilen,
    Datenmarke."""
    return {
        "columns": [c.key for c in table.columns],
        "column_count": len(table.columns),
        "row_count": len(table.rows),
        "mark": _mark(table.columns),
    }
