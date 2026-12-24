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
from datetime import date, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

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


# --- MWST je Satz und Zeitraum (1.19 MW2) ------------------------------------------------------------------------

_MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"


class FinanceVatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Zeitraum in ganzen Monaten (JJJJ-MM), z. B. Quartal 1 = 2027-01 bis 2027-03, Semester 2 = 2027-07 bis 2027-12.
    # hocX zählt nach Rechnungsdatum (Gutschriften/Storno nach ihrem Datum). Ohne Buch: alle Bücher.
    month_from: Annotated[str, StringConstraints(pattern=_MONTH_RE)]
    month_to: Annotated[str, StringConstraints(pattern=_MONTH_RE)]
    book: uuid.UUID | None = None


def _rate_label(rate_bp: int | None) -> str:
    if rate_bp is None:
        return "ohne MWST"
    whole, frac = divmod(rate_bp, 100)
    return f"{whole}.{frac:02d}".rstrip("0").rstrip(".") + " %"


@tool(
    name="finance_vat", group="finance", channels=("assistant",), title="hocX: MWST je Satz",
    area="finance", permission=P.FINANCES_READ, input_model=FinanceVatInput,
    description=(
        "Von hocX gerechnete Mehrwertsteuer der Kundenrechnungen je Satz im Zeitraum (ganze Monate): Umsatz netto, "
        "Steuer und Total je Satz, nach Rechnungsdatum, abzüglich Gutschriften und Storno. Nur Summen, keine "
        "Rechnungen oder Personen; keine MWST-Abrechnung. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "MWST je Satz (hocX rechnet): Umsatz netto, Steuer und Total je Satz für ganze Monate month_from..month_to "
        "(JJJJ-MM; Quartal = drei Monate, Semester = sechs). Für «wie viel MWST im 1. Quartal», «Umsatz zum Normalsatz "
        "im Semester». Beträge kommen als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen. hocX "
        "erstellt keine MWST-Abrechnung."
    ),
)
def finance_vat(db, principal: ToolContext, args: FinanceVatInput) -> Output:
    masker = principal.masker(db)
    start = date.fromisoformat(f"{args.month_from}-01")
    end = date.fromisoformat(f"{args.month_to}-01")
    if end < start:
        start, end = end, start
    if (end.year - start.year) * 12 + end.month - start.month > 35:
        end = date(start.year + (start.month + 34) // 12, (start.month + 34) % 12 + 1, 1)  # höchstens 36 Monate
    rows = source.finance_vat(db, principal, book=args.book, month_from=start, month_to=end)

    by_book: dict[uuid.UUID, dict[str, Any]] = {}
    for row in rows:
        entry = by_book.setdefault(row.book_public_id, {
            "name": row.book_name, "currency": row.currency, "rates": {},
        })
        rate = entry["rates"].setdefault(row.rate_bp, [0, 0])
        rate[0] += row.invoiced_net_rappen - row.credited_net_rappen
        rate[1] += row.invoiced_vat_rappen - row.credited_vat_rappen

    buecher = []
    for entry in by_book.values():
        currency = entry["currency"]
        ordered = sorted(entry["rates"].items(), key=lambda item: (item[0] is None, -(item[0] or 0)))
        net_total = sum(v[0] for _, v in ordered)
        vat_total = sum(v[1] for _, v in ordered)
        buecher.append({
            "buch": masked(masker, entry["name"]), "waehrung": currency,
            "saetze": [
                {"satz": _rate_label(rate_bp), "umsatz_netto": _amount(masker, net, currency),
                 "steuer": _amount(masker, vat, currency), "total": _amount(masker, net + vat, currency)}
                for rate_bp, (net, vat) in ordered
            ],
            "umsatz_netto": _amount(masker, net_total, currency),
            "steuer": _amount(masker, vat_total, currency),
            "total": _amount(masker, net_total + vat_total, currency),
            "zahlen": {"saetze": len(ordered)},
        })
    last_day = (date(end.year + end.month // 12, end.month % 12 + 1, 1) - timedelta(days=1))
    data = {
        "stand": swiss_today().isoformat(),
        "zeitraum": {"von": start.isoformat(), "bis": last_day.isoformat()},
        "grundlage": ("von hocX gerechnete MWST der Kundenrechnungen nach Rechnungsdatum, abzüglich Gutschriften und "
                      "Storno (keine MWST-Abrechnung, keine Einzelrechnungen)"),
        "zahlen": {"buecher": len(buecher)},
        "buecher": buecher,
    }
    return Output(data=data, area="finance")


# --- Offene Posten Kreditoren (1.19 GP6) --------------------------------------------------------------------------

class FinancePayablesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional auf ein Finanzbuch begrenzen (öffentliche Kennung); ohne Angabe alle Bücher.
    book: uuid.UUID | None = None


_PAYABLES_KEYS = {
    "payables_open": "offen", "payables_overdue": "ueberfaellig", "payables_due_week": "diese_woche_faellig",
    "payables_to_approve": "zur_freigabe",
}


@tool(
    name="finance_payables", group="finance", channels=("assistant",), title="hocX: Lieferantenrechnungen",
    area="finance", permission=P.FINANCES_READ, input_model=FinancePayablesInput,
    description=(
        "Von hocX gerechnete offene Posten Kreditoren je Buch: offene, überfällige und in den nächsten sieben Tagen "
        "fällige Lieferantenrechnungen sowie solche zur Freigabe (Anzahl und offene Summe). Keine Lieferanten, "
        "Rechnungsnummern oder IBAN. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "Lieferantenrechnungen (hocX rechnet): offene, überfällige, diese Woche fällige und zur Freigabe wartende "
        "Rechnungen je Buch (Anzahl + offene Summe). Für «was schulden wir Lieferanten», «welche Rechnungen sind bald "
        "fällig», «wie viel ist überfällig». Beträge kommen als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_payables(db, principal: ToolContext, args: FinancePayablesInput) -> Output:
    if not principal.user.has_feature("business_partners", write=False):
        return Output(data={"stand": swiss_today().isoformat(), "zahlen": {"buecher": 0}, "buecher": [],
                            "grundlage": "Lieferantenrechnungen sind in dieser Organisation nicht eingeschaltet"}, area="finance")
    masker = principal.masker(db)
    by_book: dict[uuid.UUID, dict[str, Any]] = {}
    for row in source.finance_payables(db, principal, book=args.book):
        entry = by_book.setdefault(row.book_public_id, {
            "buch": masked(masker, row.book_name), "waehrung": row.currency, "zahlen": {},
        })
        key = _PAYABLES_KEYS.get(row.metric)
        if key is None:
            continue
        entry["zahlen"][key] = row.item_count
        entry[f"{key}_summe"] = _amount(masker, row.sum_rappen, row.currency)
    buecher = list(by_book.values())
    data = {
        "stand": swiss_today().isoformat(),
        "grundlage": "von hocX gerechnete offene Posten der Lieferantenrechnungen (keine Lieferanten, Nummern oder IBAN)",
        "zahlen": {"buecher": len(buecher)},
        "buecher": buecher,
    }
    return Output(data=data, area="finance")
