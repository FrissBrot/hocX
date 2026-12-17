"""Finanzzahlen für das Werkzeug ``finance_numbers`` (hocX 1.18, Paket FK).

«Zahlen rechnet hocX selbst»: Summen und Salden kommen aus zwei Sichten (Migration 1780), nie aus dem
Modell. Die Werkzeug-Rolle ``hocx_assistant`` liest **nur** diese beiden Sichten (SELECT nur darauf,
keine Finanz-Basistabellen); die Sichten sind mandantengebunden (``hocx_rls_tenant()``) und liefern
ausschliesslich Aggregate ohne Personenspalten, Rechnungsnummern, Referenzen, Belege oder IBAN.

- ``v_assistant_finance_year``: Erfolgsrechnung je (Buch, Geschäftsjahr) - Ertrag/Aufwand in Rappen,
  Ergebnis = Ertrag − Aufwand (gleiche Vorzeichen wie ``accounting_math.signed_balance``).
- ``v_assistant_finance_open``: aktuelle Kennzahlen je Buch (Lang-Format, Spalte ``metric``): offene und
  überfällige Rechnungen (Anzahl, Summe), bezahlte Beiträge je Lauf, offene Kontoauszugsposten (Anzahl),
  Saldo je Geldkonto (Kontoname, nie IBAN).

Die Beträge gehen im Werkzeug durch ``Pseudonymizer.amount`` (``[Betrag n]``), Kontonamen durch die
Maskierung; nur Anzahlen bleiben Klartext.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext

# Kennzahlen des «open»-Aggregats (Spalte ``metric`` der Sicht)
OPEN_METRICS: tuple[str, ...] = ("invoices_open", "invoices_overdue", "dues_paid", "bank_open", "account_balance")


@dataclass(frozen=True)
class YearRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    fiscal_year_public_id: uuid.UUID
    fiscal_year_label: str
    year_start: str
    year_end: str
    year_status: str
    ertrag_rappen: int
    aufwand_rappen: int

    @property
    def ergebnis_rappen(self) -> int:
        return self.ertrag_rappen - self.aufwand_rappen


@dataclass(frozen=True)
class OpenRow:
    book_public_id: uuid.UUID
    book_name: str
    currency: str
    metric: str
    ref_public_id: uuid.UUID | None
    label: str | None
    item_count: int
    sum_rappen: int | None


_YEAR_SQL = text(
    """
    SELECT book_public_id, book_name, currency,
           fiscal_year_public_id, fiscal_year_label, year_start, year_end, year_status,
           ertrag_rappen, aufwand_rappen
    FROM public.v_assistant_finance_year
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:year AS uuid) IS NULL OR fiscal_year_public_id = CAST(:year AS uuid))
    ORDER BY book_name, year_start DESC, fiscal_year_label
    """
)

_OPEN_SQL = text(
    """
    SELECT book_public_id, book_name, currency, metric, ref_public_id, label, item_count, sum_rappen
    FROM public.v_assistant_finance_open
    WHERE (CAST(:book AS uuid) IS NULL OR book_public_id = CAST(:book AS uuid))
      AND (CAST(:metric AS text) IS NULL OR metric = CAST(:metric AS text))
    ORDER BY book_name, metric, label NULLS FIRST
    """
)


def finance_year(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None,
                 year: uuid.UUID | None = None) -> list[YearRow]:
    """Erfolgsrechnung je (Buch, Geschäftsjahr). ``ctx`` dokumentiert die Werkzeug-Rolle; die Sicht
    scopt selbst auf den gebundenen Mandanten."""
    rows = db.execute(_YEAR_SQL, {"book": book, "year": year}).mappings().all()
    return [
        YearRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            fiscal_year_public_id=row["fiscal_year_public_id"], fiscal_year_label=row["fiscal_year_label"],
            year_start=row["year_start"].isoformat(), year_end=row["year_end"].isoformat(),
            year_status=row["year_status"], ertrag_rappen=int(row["ertrag_rappen"]),
            aufwand_rappen=int(row["aufwand_rappen"]),
        )
        for row in rows
    ]


def finance_open(db: Session, ctx: ToolContext, *, book: uuid.UUID | None = None,
                 metric: str | None = None) -> list[OpenRow]:
    """Aktuelle Kennzahlen je Buch (Lang-Format). ``metric`` begrenzt auf eine Kennzahl."""
    rows = db.execute(_OPEN_SQL, {"book": book, "metric": metric}).mappings().all()
    return [
        OpenRow(
            book_public_id=row["book_public_id"], book_name=row["book_name"], currency=row["currency"],
            metric=row["metric"], ref_public_id=row["ref_public_id"], label=row["label"],
            item_count=int(row["item_count"]), sum_rappen=None if row["sum_rappen"] is None else int(row["sum_rappen"]),
        )
        for row in rows
    ]
