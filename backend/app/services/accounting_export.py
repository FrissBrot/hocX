"""Banana-Export (F3, 1.18): die Buchungen eines Buchs und Geschäftsjahres als CSV «Doppelte
Buchhaltung» (Datum, Beleg, Text, Konto Soll, Konto Haben, Betrag) für den Import in Banana
Buchhaltung. Beträge aus den Rappen des Hauptbuchs, als Franken mit Punkt und zwei Nachkommastellen
(Banana-Standard). Einfache Buchungen (eine Soll-, eine Haben-Zeile) stehen in einer Zeile;
Sammelbuchungen werden in Banana-Manier Zeile für Zeile mit geteiltem Beleg ausgegeben.

Der Text kann Namen enthalten → der Export verlässt den Server nur verschlüsselt (AES-ZIP, §4.4);
die Route stuft ihn wie das Kassenbuch als «vertraulich» ein und protokolliert ihn ohne Inhalt."""
from __future__ import annotations

import csv
import io
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, FiscalYear, LedgerAccount, LedgerEntry, LedgerLine
from app.services.admin_csv_export import csv_cell

HEADERS = ("Datum", "Beleg", "Beschreibung", "KontoSoll", "KontoHaben", "Betrag")


def _amount(rappen: int) -> str:
    return f"{Decimal(rappen) / Decimal(100):.2f}"


def banana_rows(db: Session, book: FinanceBook, year: FiscalYear) -> list[list[str]]:
    """Banana-Zeilen des Buchs im Geschäftsjahr (Buchungsdatum im Jahr), chronologisch."""
    entries = list(
        db.scalars(
            select(LedgerEntry)
            .where(
                LedgerEntry.book_id == book.id,
                LedgerEntry.entry_date >= year.start_date,
                LedgerEntry.entry_date <= year.end_date,
            )
            .order_by(LedgerEntry.entry_date, LedgerEntry.id)
        )
    )
    numbers = dict(
        db.execute(select(LedgerAccount.id, LedgerAccount.number).where(LedgerAccount.book_id == book.id)).all()
    )
    out: list[list[str]] = []
    for index, entry in enumerate(entries, start=1):
        lines = list(
            db.scalars(select(LedgerLine).where(LedgerLine.entry_id == entry.id).order_by(LedgerLine.id))
        )
        doc = str(entry.entry_number or index)
        the_date = entry.entry_date.strftime("%d.%m.%Y")
        debit = [line for line in lines if line.debit_rappen > 0]
        credit = [line for line in lines if line.credit_rappen > 0]
        if len(debit) == 1 and len(credit) == 1 and debit[0].debit_rappen == credit[0].credit_rappen:
            out.append([
                the_date, doc, entry.description,
                numbers.get(debit[0].ledger_account_id) or "",
                numbers.get(credit[0].ledger_account_id) or "",
                _amount(debit[0].debit_rappen),
            ])
            continue
        # Sammelbuchung: je Zeile eine CSV-Zeile mit geteiltem Beleg, nur eine Konto-Spalte gefüllt
        for line in lines:
            if line.debit_rappen > 0:
                out.append([the_date, doc, line.text or entry.description, numbers.get(line.ledger_account_id) or "", "", _amount(line.debit_rappen)])
            elif line.credit_rappen > 0:
                out.append([the_date, doc, line.text or entry.description, "", numbers.get(line.ledger_account_id) or "", _amount(line.credit_rappen)])
    return out


def banana_csv(db: Session, book: FinanceBook, year: FiscalYear) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(HEADERS)
    # Buchungstexte stammen teils von aussen (Verwendungszweck): Formelanfänge entschärfen.
    writer.writerows([[csv_cell(value) for value in row] for row in banana_rows(db, book, year)])
    return buffer.getvalue()
