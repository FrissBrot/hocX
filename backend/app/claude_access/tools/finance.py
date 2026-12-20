"""Werkzeug «Finanzzahlen» (hocX 1.18, Paket FK): ``finance_numbers`` - nur Kanal ``assistant``.

Liefert ausschliesslich von hocX gerechnete **Kennzahlen** zu den Finanzen einer Organisation
(buch-fähig, Finanzbuch-Scoping über die Sichten), nie Einzelbuchungen, Personen, Rechnungsnummern,
Referenzen oder Belege:

- Ergebnis / Ertrag / Aufwand je Geschäftsjahr und Buch (Erfolgsrechnung);
- offene und überfällige Rechnungen (Anzahl, Summe);
- bezahlte Beiträge je Lauf (Anzahl, Summe);
- Kontoauszüge offen zur Prüfung (Anzahl);
- Saldo je Geldkonto (Kontoname ja, IBAN nie).

**Grenzen (hart):** jeder Geldbetrag geht durch ``Pseudonymizer.amount(value, currency)`` → ``[Betrag n]``
(die Zahlen-Karte zeigt die echten Werte aus hocX, nicht das Modell). Anzahlen (Zählungen) bleiben
Klartext und stehen im Block ``zahlen``. Konto- und Lauf-Namen laufen durch die Maskierung (könnten
Personennamen enthalten). Die Daten kommen aus zwei Sichten der Rolle ``hocx_assistant`` (Migration
1780), nie aus den Finanz-Basistabellen; die Sichten sind mandantengebunden.
"""
from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import finance as source
from app.claude_access.tools.common import masked
from app.claude_access.tools.registry import tool
from app.core.permissions import P
from app.core.swiss_date import swiss_today


class FinanceNumbersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional auf ein Finanzbuch bzw. ein Geschäftsjahr begrenzen (öffentliche Kennung); ohne Angabe
    # alle Bücher. Fremde/unbekannte Kennungen liefern nichts (die Sichten sind mandantengebunden).
    book: uuid.UUID | None = None
    year: uuid.UUID | None = None


def _chf(rappen: int) -> str:
    """Rappen als Betrag mit Schweizer Tausendertrennung (nur zur Anzeige nach der Rückersetzung)."""
    sign = "-" if rappen < 0 else ""
    whole, cents = divmod(abs(rappen), 100)
    return f"{sign}{whole:,}".replace(",", "'") + f".{cents:02d}"


def _amount(masker, rappen: int | None, currency: str) -> str | None:
    """Geldbetrag als Platzhalter ``[Betrag n]`` (nie als Zahl an den Anbieter)."""
    if rappen is None:
        return None
    return masker.amount(_chf(rappen), currency)


def _book_entry(by_book: dict, masker, public_id, name: str, currency: str) -> dict:
    """Sammel-Eintrag je Finanzbuch (Kontoname/Buchname maskiert, könnte Personennamen enthalten)."""
    entry = by_book.get(public_id)
    if entry is None:
        entry = {
            "buch": masked(masker, name), "waehrung": currency,
            "erfolgsrechnung": [], "beitragslaeufe": [], "geldkonten": [],
            "offene_rechnungen_summe": None, "ueberfaellige_summe": None,
            "_counts": {"offene_rechnungen": 0, "ueberfaellig": 0, "kontoauszuege_offen": 0, "beitragslaeufe": 0},
        }
        by_book[public_id] = entry
    return entry


@tool(
    name="finance_numbers", group="finance", channels=("assistant",), title="hocX: Finanzzahlen",
    area="finance", permission=P.FINANCES_READ, input_model=FinanceNumbersInput,
    description=(
        "Von hocX gerechnete Finanzkennzahlen der Organisation (nur Summen und Anzahlen, keine Einzelbuchungen, "
        "Personen, Rechnungsnummern oder IBAN): Ergebnis/Ertrag/Aufwand je Geschäftsjahr und Buch, offene und "
        "überfällige Rechnungen (Anzahl, Summe), bezahlte Beiträge je Lauf (Anzahl, Summe), Kontoauszüge offen zur "
        "Prüfung (Anzahl), Saldo je Geldkonto. Beträge kommen als Platzhalter [Betrag n], Anzahlen im Block zahlen."
    ),
    assistant_description=(
        "Finanzzahlen (hocX rechnet): Ergebnis/Ertrag/Aufwand je Geschäftsjahr, offene/überfällige Rechnungen "
        "(Anzahl + Summe), bezahlte Beiträge je Lauf, Kontoauszüge offen zur Prüfung (Anzahl), Saldo je Geldkonto. "
        "Für «wie steht die Kasse», «wie viel ist noch offen/überfällig», «Ergebnis/Gewinn/Verlust letztes Jahr», "
        "«wie viele Beiträge sind bezahlt». Beträge kommen als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_numbers(db, principal: ToolContext, args: FinanceNumbersInput) -> Output:
    masker = principal.masker(db)
    limit = principal.budget.list_rows
    year_rows = source.finance_year(db, principal, book=args.book, year=args.year)
    open_rows = source.finance_open(db, principal, book=args.book)

    # Kennzahlen je Buch sammeln
    by_book: dict[uuid.UUID, dict[str, Any]] = {}

    for row in year_rows:
        book = _book_entry(by_book, masker, row.book_public_id, row.book_name, row.currency)
        if len(book["erfolgsrechnung"]) < limit:
            book["erfolgsrechnung"].append({
                "jahr": masked(masker, row.fiscal_year_label), "von": row.year_start, "bis": row.year_end,
                "status": row.year_status,
                "ertrag": _amount(masker, row.ertrag_rappen, row.currency),
                "aufwand": _amount(masker, row.aufwand_rappen, row.currency),
                "ergebnis": _amount(masker, row.ergebnis_rappen, row.currency),
            })

    totals = {"offene_rechnungen": 0, "ueberfaellig": 0, "kontoauszuege_offen": 0}
    for row in open_rows:
        book = _book_entry(by_book, masker, row.book_public_id, row.book_name, row.currency)
        counts = book["_counts"]
        if row.metric == "invoices_open":
            counts["offene_rechnungen"] = row.item_count
            totals["offene_rechnungen"] += row.item_count
            book["offene_rechnungen_summe"] = _amount(masker, row.sum_rappen, row.currency)
        elif row.metric == "invoices_overdue":
            counts["ueberfaellig"] = row.item_count
            totals["ueberfaellig"] += row.item_count
            book["ueberfaellige_summe"] = _amount(masker, row.sum_rappen, row.currency)
        elif row.metric == "bank_open":
            counts["kontoauszuege_offen"] = row.item_count
            totals["kontoauszuege_offen"] += row.item_count
        elif row.metric == "dues_paid":
            counts["beitragslaeufe"] += 1
            if len(book["beitragslaeufe"]) < limit:
                book["beitragslaeufe"].append({
                    "lauf": masked(masker, row.label), "zahlen": {"bezahlt": row.item_count},
                    "summe": _amount(masker, row.sum_rappen, row.currency),
                })
        elif row.metric == "account_balance":
            if len(book["geldkonten"]) < limit:
                book["geldkonten"].append({
                    "konto": masked(masker, row.label), "saldo": _amount(masker, row.sum_rappen, row.currency),
                })

    buecher = []
    for entry in by_book.values():
        counts = entry.pop("_counts")
        entry["zahlen"] = counts
        buecher.append(entry)

    data = {
        "stand": swiss_today().isoformat(),
        "grundlage": "von hocX gerechnete Kennzahlen (keine Einzelbuchungen, Personen oder IBAN)",
        "zahlen": {"buecher": len(buecher), **{f"{key}_total": value for key, value in totals.items()}},
        "buecher": buecher,
    }
    # Keine Einzelobjekte in der Ausgabe (reines Aggregat): keine Nachprüfung je Objekt nötig.
    return Output(data=data, area="finance")
