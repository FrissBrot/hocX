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
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import finance as source
from app.claude_access.tools.common import Cursor, Limit, TagText, masked, next_cursor, offset_of, source_ref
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
        "Prüfung (Anzahl), Saldo je Geldkonto, Mahnwesen (vorgeschlagene und laufende Mahnungen je Stufe, Rechnungen mit "
        "Mahnsperre, offene Mahngebühren, als Verlust ausgebuchte Rechnungen), Guthaben aus Überzahlungen (offen, Rückzahlung "
        "vorgesehen). Offene Summen enthalten offene "
        "Mahngebühren. Beträge kommen als Platzhalter "
        "[Betrag n], Anzahlen im Block zahlen."
    ),
    assistant_description=(
        "Finanzzahlen (hocX rechnet): Ergebnis/Ertrag/Aufwand je Geschäftsjahr, offene/überfällige Rechnungen "
        "(Anzahl + Summe), bezahlte Beiträge je Lauf, Kontoauszüge offen zur Prüfung (Anzahl), Saldo je Geldkonto. "
        "Für «wie steht die Kasse», «wie viel ist noch offen/überfällig», «Ergebnis/Gewinn/Verlust letztes Jahr», "
        "«wie viele Beiträge sind bezahlt», «wie viele Mahnungen sind offen/laufen», «welche Rechnungen sind gesperrt», "
        "«wie viel Mahngebühren sind offen», «wie viel haben wir als Verlust ausgebucht», «welche Guthaben haben Zahler» "
        "(guthaben), (mahnwesen; Stufe 1 = "
        "Erinnerung; offene Summen enthalten Mahngebühren). Beträge kommen als [Betrag n] (unverändert übernehmen), "
        "Anzahlen in zahlen."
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

    # Mahnwesen (1.19 M-a): Vorschläge und laufende Mahnungen je Stufe, gesperrte Rechnungen (nur mit Rechnungsstellung)
    if principal.user.has_feature("invoicing", write=False):
        for row in source.finance_dunning(db, principal, book=args.book):
            book = _book_entry(by_book, masker, row.book_public_id, row.book_name, row.currency)
            mahn = book.setdefault("mahnwesen", {"vorgeschlagen": [], "versendet_frist_laeuft": [], "gesperrt_summe": None})
            counts = book["_counts"]
            if row.metric == "blocked":
                counts["mahnsperre"] = row.item_count
                mahn["gesperrt_summe"] = _amount(masker, row.sum_rappen, row.currency)
            elif row.metric == "written_off":
                # Als Verlust ausgebucht (1.19 M7): Anzahl Rechnungen und ausgebuchter Betrag (inkl. Gebühren)
                counts["als_verlust_ausgebucht"] = row.item_count
                mahn["als_verlust_ausgebucht_summe"] = _amount(masker, row.sum_rappen, row.currency)
            elif row.metric == "fees_open":
                # Mahngebühren (1.19 M2): offene Gebühren (in den offenen Summen enthalten)
                counts["rechnungen_mit_offenen_mahngebuehren"] = row.item_count
                mahn["mahngebuehren_offen"] = _amount(masker, row.sum_rappen, row.currency)
            else:
                key = "vorgeschlagen" if row.metric == "reminders_proposed" else "versendet_frist_laeuft"
                counts[f"mahnungen_{key}_stufe_{row.level}"] = row.item_count
                mahn[key].append({"stufe": row.level, "offen": _amount(masker, row.sum_rappen, row.currency)})

    # Guthaben aus Überzahlungen (1.19 Ü): offen bzw. Rückzahlung vorgesehen (nur mit Rechnungsstellung)
    if principal.user.has_feature("invoicing", write=False):
        for row in source.finance_credits(db, principal, book=args.book):
            book = _book_entry(by_book, masker, row.book_public_id, row.book_name, row.currency)
            key = "offen" if row.metric == "credit_open" else "rueckzahlung_vorgesehen"
            book["_counts"][f"guthaben_{key}"] = row.item_count
            book.setdefault("guthaben", {})[f"{key}_summe"] = _amount(masker, row.sum_rappen, row.currency)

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
        "Steuer und Total je Satz, nach Rechnungsdatum, abzüglich Gutschriften und Storno; mit Lieferantenrechnungen "
        "auch die Vorsteuer je Satz, und bis wann die MWST laut Organisation abgerechnet ist. Nur Summen, keine "
        "Rechnungen oder Personen; keine MWST-Abrechnung. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "MWST je Satz (hocX rechnet): Umsatz netto, Steuer und Total je Satz für ganze Monate month_from..month_to "
        "(JJJJ-MM; Quartal = drei Monate, Semester = sechs). Für «wie viel MWST im 1. Quartal», «Umsatz zum Normalsatz "
        "im Semester», «wie viel Vorsteuer aus Lieferantenrechnungen» (vorsteuer, vorsteuer_saetze). Beträge kommen als "
        "[Betrag n] (unverändert übernehmen), Anzahlen in zahlen. abgerechnet_bis je Buch: bis zu diesem Tag hat die "
        "Organisation die MWST abgerechnet (dort keine neuen Belege mehr; fehlt es, ist nichts festgehalten); für «bis "
        "wann ist die MWST abgerechnet». hocX erstellt keine MWST-Abrechnung und rechnet keine Zahllast."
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
    # Vorsteuer aus Lieferantenrechnungen (1.19): nur mit der Abo-Funktion Geschäftspartner, wie der Bericht der App
    # (GET /finance/supplier-invoices-vat-report: erfasst minus Skonto/Abschreibung minus Storno, je nach ihrem Datum)
    with_input = principal.user.has_feature("business_partners", write=False)
    input_rows = source.finance_input_vat(db, principal, book=args.book, month_from=start, month_to=end) if with_input else []

    settled = source.finance_vat_settled(db, principal, book=args.book)
    by_book: dict[uuid.UUID, dict[str, Any]] = {}
    for row in rows:
        entry = by_book.setdefault(row.book_public_id, {
            "name": row.book_name, "currency": row.currency, "rates": {}, "input": {},
        })
        rate = entry["rates"].setdefault(row.rate_bp, [0, 0])
        rate[0] += row.invoiced_net_rappen - row.credited_net_rappen
        rate[1] += row.invoiced_vat_rappen - row.credited_vat_rappen
    for row in input_rows:
        entry = by_book.setdefault(row.book_public_id, {
            "name": row.book_name, "currency": row.currency, "rates": {}, "input": {},
        })
        entry["input"][row.rate_bp] = entry["input"].get(row.rate_bp, 0) + row.captured_vat_rappen - row.reduced_vat_rappen
    for book_public_id, (name, currency, until) in settled.items():
        # auch ohne Umsatz im Zeitraum: «bis wann ist die MWST abgerechnet» beantworten
        by_book.setdefault(book_public_id, {"name": name, "currency": currency, "rates": {}, "input": {}})["settled"] = until

    buecher = []
    for entry in by_book.values():
        currency = entry["currency"]
        ordered = sorted(entry["rates"].items(), key=lambda item: (item[0] is None, -(item[0] or 0)))
        net_total = sum(v[0] for _, v in ordered)
        vat_total = sum(v[1] for _, v in ordered)
        book_entry: dict[str, Any] = {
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
        }
        if entry.get("settled"):
            book_entry["abgerechnet_bis"] = entry["settled"]
        if with_input:
            inputs = sorted(entry["input"].items(), key=lambda item: -item[0])
            book_entry["vorsteuer_saetze"] = [{"satz": _rate_label(rate_bp), "vorsteuer": _amount(masker, vat, currency)}
                                              for rate_bp, vat in inputs]
            book_entry["vorsteuer"] = _amount(masker, sum(vat for _, vat in inputs), currency)
        buecher.append(book_entry)
    last_day = (date(end.year + end.month // 12, end.month % 12 + 1, 1) - timedelta(days=1))
    data = {
        "stand": swiss_today().isoformat(),
        "zeitraum": {"von": start.isoformat(), "bis": last_day.isoformat()},
        "grundlage": ("von hocX gerechnete MWST der Kundenrechnungen nach Rechnungsdatum, abzüglich Gutschriften und "
                      "Storno" + ("; Vorsteuer der Lieferantenrechnungen nach MWST-Datum (sonst Rechnungsdatum), abzüglich Skonto, "
                                  "Abschreibung und Storno nach ihrem Datum" if with_input else "")
                      + " (keine MWST-Abrechnung, keine Einzelrechnungen)"),
        "zahlen": {"buecher": len(buecher)},
        "buecher": buecher,
    }
    return Output(data=data, area="finance")


# --- Konsolidierte Erfolgsrechnung (1.19 Finanz-Reste C1) ---------------------------------------------------------

class FinanceConsolidatedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Zeitraum in ganzen Monaten (JJJJ-MM), z. B. Geschäftsjahr 2027 = 2027-01 bis 2027-12, höchstens 36 Monate.
    month_from: Annotated[str, StringConstraints(pattern=_MONTH_RE)]
    month_to: Annotated[str, StringConstraints(pattern=_MONTH_RE)]


def _month_range(month_from: str, month_to: str) -> tuple[date, date, date]:
    """Erster Tag des ersten/letzten Monats (höchstens 36 Monate, vertauschte Angaben gedreht) und letzter Kalendertag."""
    start = date.fromisoformat(f"{month_from}-01")
    end = date.fromisoformat(f"{month_to}-01")
    if end < start:
        start, end = end, start
    if (end.year - start.year) * 12 + end.month - start.month > 35:
        end = date(start.year + (start.month + 34) // 12, (start.month + 34) % 12 + 1, 1)
    last_day = date(end.year + end.month // 12, end.month % 12 + 1, 1) - timedelta(days=1)
    return start, end, last_day


def consolidated_totals(rows: list[source.MonthRow]) -> dict[str, dict[str, Any]]:
    """Konsolidierte Erfolgsrechnung je Währung aus den Monatszeilen, gleiche Regeln wie
    ``accounting_reports.consolidated_income_statement``: Summe über die nicht archivierten ``double``-Bücher,
    ``cashbook``-Bücher daneben, Innentransfer-Zufluss nur der double-Bücher. Rappen-Ganzzahlen; der Test rechnet
    unabhängig gegen den Bericht nach."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.is_archived:
            continue
        cur = out.setdefault(row.currency, {"books": {}, "cashbooks": {}, "ertrag": 0, "aufwand": 0, "innentransfer": 0})
        target = cur["books"] if row.method == "double" else cur["cashbooks"]
        entry = target.setdefault(row.book_public_id, {"name": row.book_name, "ertrag": 0, "aufwand": 0})
        entry["ertrag"] += row.ertrag_rappen
        entry["aufwand"] += row.aufwand_rappen
        if row.method == "double":
            cur["ertrag"] += row.ertrag_rappen
            cur["aufwand"] += row.aufwand_rappen
            cur["innentransfer"] += row.transfer_in_rappen
    return out


def _consolidated_books(masker, books: dict, currency: str) -> list[dict[str, Any]]:
    return [
        {"buch": masked(masker, b["name"]), "ertrag": _amount(masker, b["ertrag"], currency),
         "aufwand": _amount(masker, b["aufwand"], currency),
         "ergebnis": _amount(masker, b["ertrag"] - b["aufwand"], currency)}
        for b in books.values()
    ]


@tool(
    name="finance_consolidated", group="finance", channels=("assistant",), title="hocX: Konsolidierte Erfolgsrechnung",
    area="finance", permission=P.FINANCES_READ, input_model=FinanceConsolidatedInput, features=("accounting",),
    description=(
        "Von hocX gerechnete konsolidierte Erfolgsrechnung der ganzen Organisation über alle Finanzbücher mit doppelter "
        "Buchhaltung für ganze Monate: Ertrag, Aufwand und Ergebnis gesamt und je Buch; Bücher mit Kassenbuch stehen "
        "daneben (nicht in der Summe). Umbuchungen zwischen Büchern (Innentransfers) zählen nie als Ertrag oder Aufwand; "
        "ihr Volumen steht als herausgerechnet daneben. Nur Summen. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "Konsolidierte Erfolgsrechnung (hocX rechnet) für ganze Monate month_from..month_to (JJJJ-MM): Ertrag, Aufwand, "
        "Ergebnis der ganzen Organisation über alle Bücher mit doppelter Buchhaltung, je Buch aufgeteilt; Kassenbücher "
        "separat (kassenbuecher, nicht in der Summe); innentransfers = herausgerechnete Umbuchungen zwischen Büchern. "
        "Für «Gewinn/Verlust der ganzen Organisation über alle Kassen», «Gesamtergebnis dieses Jahr», «wie viel wurde "
        "zwischen den Büchern umgebucht». Ein einzelnes Buch je Geschäftsjahr -> finance_numbers. Beträge kommen als "
        "[Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_consolidated(db, principal: ToolContext, args: FinanceConsolidatedInput) -> Output:
    masker = principal.masker(db)
    start, end, last_day = _month_range(args.month_from, args.month_to)
    totals = consolidated_totals(source.finance_month(db, principal, month_from=start, month_to=end))
    waehrungen = []
    for currency, cur in sorted(totals.items()):
        waehrungen.append({
            "waehrung": currency,
            "ertrag": _amount(masker, cur["ertrag"], currency),
            "aufwand": _amount(masker, cur["aufwand"], currency),
            "ergebnis": _amount(masker, cur["ertrag"] - cur["aufwand"], currency),
            "innentransfers": _amount(masker, cur["innentransfer"], currency),
            "buecher": _consolidated_books(masker, cur["books"], currency),
            "kassenbuecher": _consolidated_books(masker, cur["cashbooks"], currency),
            "zahlen": {"buecher": len(cur["books"]), "kassenbuecher": len(cur["cashbooks"])},
        })
    data = {
        "stand": swiss_today().isoformat(),
        "zeitraum": {"von": start.isoformat(), "bis": last_day.isoformat()},
        "grundlage": ("von hocX gerechnete konsolidierte Erfolgsrechnung wie die Gesamtsicht der Berichte: Summe der Bücher "
                      "mit doppelter Buchhaltung je Währung (nur Buchungen in der Währung des Buchs); Kassenbücher daneben; "
                      "aufgeführt sind Bücher mit Buchungen im Zeitraum; Umbuchungen zwischen Büchern herausgerechnet "
                      "(konsolidiert, keine testierte Rechnung)"),
        "zahlen": {"waehrungen": len(waehrungen)},
        "waehrungen": waehrungen,
    }
    return Output(data=data, area="finance")


# --- Offene Posten Kreditoren (1.19 GP6) --------------------------------------------------------------------------

class FinancePayablesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional auf ein Finanzbuch begrenzen (öffentliche Kennung); ohne Angabe alle Bücher.
    book: uuid.UUID | None = None


def _due_group(due: date | None, today: date) -> str | None:
    """Fälligkeit wie die Kacheln der App (``supplier_invoice_math.due_bucket``, Schweizer Datum)."""
    from app.services import supplier_invoice_math

    return None if due is None else supplier_invoice_math.due_bucket(due, today)


@tool(
    name="finance_payables", group="finance", channels=("assistant",), title="hocX: Lieferantenrechnungen (Summen)",
    area="finance", permission=P.FINANCES_READ, input_model=FinancePayablesInput, features=("business_partners",),
    description=(
        "Von hocX gerechnete offene Posten Kreditoren je Buch: offene, überfällige und in den nächsten sieben Tagen "
        "fällige Lieferantenrechnungen sowie solche zur Freigabe (Anzahl und offene Summe). Keine Lieferanten, "
        "Rechnungsnummern oder IBAN. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "Lieferantenrechnungen als Summen (hocX rechnet): offene, überfällige, diese Woche fällige und zur Freigabe "
        "wartende Rechnungen je Buch (Anzahl + offene Summe). Für «was schulden wir Lieferanten insgesamt», «wie viel ist "
        "überfällig», «wie viele Lieferantenrechnungen sind offen/überfällig». Einzelne Rechnungen (welche, Skonto) -> "
        "finance_supplier_invoices; welchen Lieferanten wir etwas schulden -> finance_partners. Beträge kommen als "
        "[Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_payables(db, principal: ToolContext, args: FinancePayablesInput) -> Output:
    masker = principal.masker(db)
    today = swiss_today()
    by_book: dict[uuid.UUID, dict[str, Any]] = {}
    # Wie die Kacheln der App (supplier_invoice_service.summary): offene/teilbezahlte Rechnungen, offener Betrag,
    # Fälligkeit nach Schweizer Datum
    for row in source.supplier_invoices(db, principal, statuses=source.SUPPLIER_OPEN_STATUSES, book=args.book):
        entry = by_book.setdefault(row.book_public_id, {"name": row.book_name, "currency": row.currency,
                                                        "counts": dict.fromkeys(_PAYABLE_KEYS, 0),
                                                        "sums": dict.fromkeys(_PAYABLE_KEYS, 0)})
        keys = ["offen"]
        group = _due_group(row.due_date, today)
        if group == "overdue":
            keys.append("ueberfaellig")
        elif group == "this_week":
            keys.append("diese_woche_faellig")
        if not row.approved:
            keys.append("zur_freigabe")
        for key in keys:
            entry["counts"][key] += 1
            entry["sums"][key] += row.open_rappen
    buecher = []
    for entry in by_book.values():
        item: dict[str, Any] = {"buch": masked(masker, entry["name"]), "waehrung": entry["currency"], "zahlen": entry["counts"]}
        for key in _PAYABLE_KEYS:
            item[f"{key}_summe"] = _amount(masker, entry["sums"][key], entry["currency"])
        buecher.append(item)
    totals = {key: sum(entry["counts"][key] for entry in by_book.values()) for key in _PAYABLE_KEYS}
    data = {
        "stand": today.isoformat(),
        "grundlage": "von hocX gerechnete offene Posten der Lieferantenrechnungen (keine Lieferanten, Nummern oder IBAN)",
        "zahlen": {"buecher": len(buecher), **{f"{key}_total": value for key, value in totals.items()}},
        "buecher": buecher,
    }
    return Output(data=data, area="finance")


_PAYABLE_KEYS = ("offen", "ueberfaellig", "diese_woche_faellig", "zur_freigabe")


# --- Auslagen (1.20 K13) ----------------------------------------------------------------------------------------

class FinanceExpensesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional auf ein Finanzbuch bzw. ein Projekt begrenzen (öffentliche Kennung)
    book: uuid.UUID | None = None
    project: uuid.UUID | None = None
    # Nur die eigenen Auslagen der fragenden Person («Ist meine Auslage durch?»)
    mine: bool = False


_EXPENSE_KEYS = ("offen", "rueckfrage", "freigegeben_unbezahlt", "ausbezahlt", "zurueckgewiesen")


def _expense_key(row) -> str | None:
    if row.status == "submitted":
        return "offen"
    if row.status == "changes_requested":
        return "rueckfrage"
    if row.status == "approved":
        return "ausbezahlt" if row.paid else "freigegeben_unbezahlt"
    if row.status == "rejected":
        return "zurueckgewiesen"
    return None  # zurückgezogen zählt nicht


@tool(
    name="finance_expenses", group="finance", channels=("assistant",), title="hocX: Auslagen (Summen)",
    area="finance", permission=P.FINANCES_READ, input_model=FinanceExpensesInput,
    description=(
        "Von hocX gerechnete Auslagen (Rückerstattungen eigener Ausgaben) je Stand: offen zur Freigabe, mit Rückfrage, "
        "freigegeben und noch nicht ausbezahlt, ausbezahlt, zurückgewiesen (Anzahl und Summe), optional je Projekt oder nur "
        "die eigenen. Keine Personen, Texte, Belege oder IBAN. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "Auslagen als Summen (hocX rechnet): wie viele Auslagen auf Freigabe warten, was freigegeben aber noch nicht "
        "ausbezahlt ist, was ausbezahlt wurde - je Stand Anzahl + Summe, optional project=<Projekt-ID> («Wie viel Auslagen "
        "hatte das Sommerlager?») oder mine=true («Ist meine Auslage durch?», «Wurde mir schon ausbezahlt?»). Einzelne "
        "Auslagen oder wer sie eingereicht hat gibt es nicht. Entscheiden geht nur in hocX unter «Meine Aufgaben». Beträge "
        "kommen als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_expenses(db, principal: ToolContext, args: FinanceExpensesInput) -> Output:
    masker = principal.masker(db)
    counts = dict.fromkeys(_EXPENSE_KEYS, 0)
    sums: dict[str, int] = dict.fromkeys(_EXPENSE_KEYS, 0)
    currency = "CHF"
    project = args.project
    if project is not None:
        from app.services import project_service

        if project_service.get_visible(db, principal.user, project) is None:
            project = uuid.UUID(int=0)  # unbekannt oder nicht sichtbar: keine Treffer statt fremder Summen
    for row in source.expense_claims(db, principal, book=args.book, project=project):
        if args.mine and row.requested_by != principal.user.user_id:
            continue
        key = _expense_key(row)
        if key is None:
            continue
        currency = row.currency
        counts[key] += 1
        sums[key] += int(row.total_rappen)
    data = {
        "stand": swiss_today().isoformat(),
        "grundlage": "von hocX gerechnete eingereichte Auslagen" + (" der fragenden Person" if args.mine else "")
                     + " (keine Personen, Texte, Belege oder IBAN)",
        "zahlen": counts,
        **{f"{key}_summe": _amount(masker, sums[key], currency) for key in _EXPENSE_KEYS},
    }
    return Output(data=data, area="finance")


# --- Lieferantenrechnungen einzeln (1.19, «KI-Werkzeuge für 1.19-Neuheiten») ------------------------------------

# Filter wie die Liste der App (``finance_supplier_invoices.list_supplier_invoices``) plus Fälligkeit
_SUPPLIER_FILTERS: dict[str, tuple[str, ...]] = {
    "open": source.SUPPLIER_OPEN_STATUSES, "overdue": source.SUPPLIER_OPEN_STATUSES, "due_week": source.SUPPLIER_OPEN_STATUSES,
    "to_approve": source.SUPPLIER_OPEN_STATUSES, "discount": source.SUPPLIER_OPEN_STATUSES, "paid": ("paid",),
    "draft": ("draft",), "cancelled": ("cancelled",),
    "all": ("draft", "open", "partially_paid", "paid", "cancelled"),
}
_STATUS_LABELS = {"draft": "Entwurf", "open": "offen", "partially_paid": "teilweise bezahlt", "paid": "bezahlt",
                  "cancelled": "storniert"}
_DUE_LABELS = {"overdue": "überfällig", "this_week": "in den nächsten 7 Tagen fällig", "later": "später fällig"}
_PAYMENT_LABELS = {"payment": "Zahlung", "discount": "Skonto", "write_off": "Abschreibung"}


class SupplierInvoicesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # open = offen/teilbezahlt; overdue/due_week = davon überfällig bzw. in den nächsten 7 Tagen fällig; to_approve = noch
    # nicht freigegeben; discount = Skonto heute noch möglich; paid, draft, cancelled, all
    filter: Literal["open", "overdue", "due_week", "to_approve", "discount", "paid", "draft", "cancelled", "all"] = "open"
    # Kennung eines Lieferanten (lieferant_kennung aus einem früheren Ergebnis) bzw. einer Rechnung (kennung): mit
    # ``invoice`` kommen zusätzlich die Zahlungen, Skonti und Abschreibungen der Rechnung
    partner: uuid.UUID | None = None
    invoice: uuid.UUID | None = None
    book: uuid.UUID | None = None
    limit: Limit = 15
    cursor: Cursor | None = None


def _rate(bp: int) -> str:
    whole, frac = divmod(bp, 100)
    return f"{whole}.{frac:02d}".rstrip("0").rstrip(".") + " %"


def _supplier_label(masker, partner_id: int) -> str:
    label = masker.partner(partner_id) if hasattr(masker, "partner") else None
    # Unbekannt (anonymisiert): kein Name, auch nicht aus dem Schnappschuss der Rechnung
    return label or "(Geschäftspartner ohne Namen)"


@tool(
    name="finance_supplier_invoices", group="finance", channels=("assistant",), title="hocX: Lieferantenrechnungen",
    area="finance", permission=P.FINANCES_READ, input_model=SupplierInvoicesInput, features=("business_partners",),
    description=(
        "Lieferantenrechnungen (Kreditoren) einzeln: Lieferant als Platzhalter, Status, Freigabe, Rechnungsdatum, "
        "Fälligkeit, Betrag, Vorsteuer, MWST-Datum (falls abweichend), bezahlt, Skonto und Abschreibung, offener Betrag, "
        "Skonto-Bedingung und ob Skonto heute noch gilt, im Zahlungsauftrag. Keine Namen, Adressen, IBAN, Rechnungsnummern oder Referenzen. Beträge als "
        "Platzhalter [Betrag n], von hocX gerechnet."
    ),
    assistant_description=(
        "Lieferantenrechnungen einzeln (hocX rechnet): welche Rechnung bei welchem Lieferanten ([Partnerorganisation n] "
        "bzw. [Person n]) offen, überfällig (filter=overdue), in den nächsten 7 Tagen fällig (due_week), zur Freigabe "
        "(to_approve), mit Skonto heute noch möglich (discount), bezahlt (paid) ist; Skonto-Satz und letzter Skonto-Tag, "
        "genommenes Skonto, Abschreibung, offener Betrag. Für «welche Lieferantenrechnungen muss ich diese Woche zahlen», "
        "«wo können wir noch Skonto abziehen», «haben wir [Partnerorganisation 2] bezahlt». Nicht für Anzahlen und Summen "
        "(«wie viele sind überfällig» -> finance_payables) und nicht für «welchen Lieferanten schulden wir etwas» "
        "(-> finance_partners role=supplier, only_open=true). Einen Lieferanten mit "
        "partner=lieferant_kennung, Zahlungen einer Rechnung mit invoice=kennung. mwst_datum steht nur, wenn die Vorsteuer "
        "wegen einer abgerechneten bzw. abgeschlossenen Periode später gezählt wird als das rechnungsdatum. Beträge kommen "
        "als [Betrag n] (unverändert übernehmen), Anzahlen im Block zahlen."
    ),
)
def finance_supplier_invoices(db, principal: ToolContext, args: SupplierInvoicesInput) -> Output:
    masker = principal.masker(db)
    today = swiss_today()
    statuses = _SUPPLIER_FILTERS["all"] if args.invoice is not None else _SUPPLIER_FILTERS[args.filter]
    rows = source.supplier_invoices(db, principal, statuses=statuses, book=args.book, partner=args.partner, invoice=args.invoice)
    if args.invoice is None:
        if args.filter == "overdue":
            rows = [row for row in rows if _due_group(row.due_date, today) == "overdue"]
        elif args.filter == "due_week":
            rows = [row for row in rows if _due_group(row.due_date, today) == "this_week"]
        elif args.filter == "to_approve":
            rows = [row for row in rows if not row.approved]
        elif args.filter == "discount":
            rows = [row for row in rows if row.discount_available(today) > 0]
    offset = offset_of(args.cursor)
    page = rows[offset:offset + args.limit]
    # Summen über alle Treffer (nicht nur die Seite), je Währung; hocX rechnet
    sums: dict[str, dict[str, int]] = {}
    for row in rows:
        total = sums.setdefault(row.currency, {"betrag": 0, "offen": 0, "skonto_moeglich": 0})
        total["betrag"] += row.total_rappen
        total["offen"] += row.open_rappen
        total["skonto_moeglich"] += row.discount_available(today)
    items = []
    for row in page:
        currency = row.currency
        group = _due_group(row.due_date, today) if row.status in source.SUPPLIER_OPEN_STATUSES else None
        item: dict[str, Any] = {
            "kennung": str(row.public_id),
            "lieferant": _supplier_label(masker, row.partner_id),
            "lieferant_kennung": str(row.partner_public_id),
            "buch": masked(masker, row.book_name),
            "status": _STATUS_LABELS.get(row.status, row.status),
            "freigegeben": row.approved,
            "rechnungsdatum": row.invoice_date.isoformat() if row.invoice_date else None,
            # MWST-Datum (2260): nur wenn es vom Rechnungsdatum abweicht (Rechnungsdatum lag in einer gesperrten Periode)
            "mwst_datum": row.vat_date.isoformat() if row.vat_date and row.vat_date != row.invoice_date else None,
            "faellig_am": row.due_date.isoformat() if row.due_date else None,
            "faelligkeit": _DUE_LABELS.get(group) if group else None,
            "betrag": _amount(masker, row.total_rappen, currency),
            "vorsteuer": _amount(masker, row.vat_rappen, currency) if row.vat_rappen else None,
            "bezahlt": _amount(masker, row.money_rappen, currency),
            "skonto_abgezogen": _amount(masker, row.discount_rappen, currency) if row.discount_rappen else None,
            "abgeschrieben": _amount(masker, row.write_off_rappen, currency) if row.write_off_rappen else None,
            "offen": _amount(masker, row.open_rappen, currency),
            "zuletzt_bezahlt_am": row.last_paid_on.isoformat() if row.last_paid_on else None,
            "im_zahlungsauftrag": row.in_payment_order,
        }
        if row.discount_bp is not None:
            available = row.discount_available(today)
            item["skonto"] = {
                "satz": _rate(row.discount_bp), "bis": row.discount_until.isoformat() if row.discount_until else None,
                "heute_moeglich": available > 0,
                "betrag": _amount(masker, available, currency) if available else None,
                "zahlbetrag_mit_skonto": _amount(masker, row.open_rappen - available, currency) if available else None,
            }
        if row.status == "cancelled" and row.cancelled_on:
            item["storniert_am"] = row.cancelled_on.isoformat()
        if args.invoice is not None:
            item["zahlungen"] = [
                {"datum": payment.paid_on.isoformat(),
                 "art": ("Rückbuchung " if payment.is_reversal else "") + _PAYMENT_LABELS.get(payment.kind, payment.kind),
                 "betrag": _amount(masker, payment.amount_rappen, currency)}
                for payment in source.supplier_invoice_payments(db, principal, row.public_id)[:principal.budget.list_rows]
            ]
        item["quelle"] = source_ref(item["lieferant"], row.due_date or row.invoice_date,
                                    f"/finances/supplier-invoices?book={row.book_public_id}")
        items.append(item)
    data = {
        "stand": today.isoformat(),
        "grundlage": ("von hocX gerechnete Lieferantenrechnungen (offen = Betrag minus Zahlungen, Skonto und Abschreibung, storniert 0); "
                      "keine Namen, Adressen, IBAN oder Rechnungsnummern"),
        "zahlen": {"treffer": len(rows), "angezeigt": len(items)},
        "summen": [{"waehrung": currency, "betrag": _amount(masker, values["betrag"], currency),
                    "offen": _amount(masker, values["offen"], currency),
                    "skonto_heute_moeglich": _amount(masker, values["skonto_moeglich"], currency)}
                   for currency, values in sums.items()],
        "rechnungen": items,
        # Obergrenze je Abfrage (source.MAX_SUPPLIER_ROWS): darüber wären Summen und Treffer zu tief - dann sagen
        "unvollstaendig": len(rows) >= source.MAX_SUPPLIER_ROWS or None,
        "weiter": next_cursor(offset, args.limit, len(page)) if offset + len(page) < len(rows) else None,
    }
    return Output(data=data, area="finance")


# --- Geschäftspartner, Zahler und offene Posten je Partner (1.19, «KI-Werkzeuge für 1.19-Neuheiten») -------------

_KIND_LABELS = {"organization": "Firma/Organisation", "person": "Person"}
_ROLE_LABELS = {"debtor": "Debitor", "creditor": "Kreditor", "customer": "Kunde", "supplier": "Lieferant"}
_PAYER_LABELS = {"suggested": "vorgeschlagen", "confirmed": "bestätigt", "ended": "beendet"}
PARTNER_UNKNOWN = ("Der Partner bzw. die Person im Filter ist unbekannt (nur Platzhalter aus dieser Unterhaltung oder eine "
                   "Kennung); es wurde nichts gefunden.")


class PartnersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Ein Partner: Platzhalter aus dieser Unterhaltung («[Partnerorganisation 2]», «[Person 3]») oder seine Kennung
    partner: TagText | None = None
    # Wer zahlt für dieses Mitglied: Platzhalter einer Person («[Person 3]»)
    member: TagText | None = None
    role: Literal["debtor", "creditor", "customer", "supplier"] | None = None
    # Nur Partner mit offenen Kundenrechnungen oder offenen Lieferantenrechnungen
    only_open: bool = False
    include_archived: bool = False
    limit: Limit = 15
    cursor: Cursor | None = None


def _partner_id_of(masker, principal: ToolContext, db, value: str) -> int | None:
    try:
        public_id = uuid.UUID(value.strip())
    except ValueError:
        public_id = None
    if public_id is not None:
        rows = source.business_partners(db, principal, public_id=public_id, include_archived=True)
        return rows[0].partner_id if rows else None
    resolve = getattr(masker, "partner_for_label", None)
    return resolve(value) if resolve is not None else None


def _payer_entry(link, label: str) -> dict[str, Any]:
    return {"status": _PAYER_LABELS.get(link.status, link.status), "ab": link.valid_from.isoformat() if link.valid_from else None,
            "bis": link.valid_to.isoformat() if link.valid_to else None, **{"wer": label}}


@tool(
    name="finance_partners", group="finance", channels=("assistant",), title="hocX: Geschäftspartner",
    area="finance", permission=P.PARTNERS_READ, input_model=PartnersInput, features=("business_partners",),
    description=(
        "Geschäftspartner (Debitoren, Kreditoren, Kunden, Lieferanten, Eltern als Zahler) als Platzhalter: Art, Rollen, "
        "Status, für welche Mitglieder ein Partner zahlt bzw. wer für ein Mitglied zahlt, offene und überfällige "
        "Kundenrechnungen (inkl. offener Mahngebühren, davon_mahngebuehren), Guthaben, als Verlust ausgebuchte Rechnungen und "
        "offene Lieferantenrechnungen je Partner "
        "(Anzahl, Summe). Nie Namen, Adressen, E-Mail, "
        "IBAN, Nummern oder Notizen. Beträge als Platzhalter [Betrag n], von hocX gerechnet."
    ),
    assistant_description=(
        "Geschäftspartner (hocX rechnet): wer zahlt für [Person n] (member=«[Person n]»; Eltern als Zahler), für wen "
        "zahlt ein Partner, was schuldet uns ein Partner (offene/überfällige Rechnungen) und was schulden wir ihm "
        "(offene Lieferantenrechnungen; «welchen Lieferanten schulden wir noch etwas» -> role=supplier, only_open=true). "
        "Einen Partner mit partner=Platzhalter oder kennung, nur Partner mit offenen "
        "Posten mit only_open=true, Rolle mit role (debtor, creditor, customer, supplier). Partner kommen als "
        "[Partnerorganisation n] bzw. [Person n]; Beträge als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_partners(db, principal: ToolContext, args: PartnersInput) -> Output:
    masker = principal.masker(db)
    today = swiss_today()
    with_invoicing = principal.user.has_feature("invoicing", write=False)
    base = {"stand": today.isoformat(),
            "grundlage": "von hocX gerechnete Zahler und offene Posten je Geschäftspartner (keine Namen, Adressen, IBAN oder Nummern)"}

    if args.member is not None:
        member_id = masker.person_for_label(args.member)
        if member_id is None or not with_invoicing:
            # Ohne Rechnungsstellung gibt es keine Zahler-Zuordnung (wie /finance/payers)
            data = {**base, "zahlen": {"zahler": 0}, "zahler": []}
            data["hinweis"] = PARTNER_UNKNOWN if member_id is None else "Ohne Rechnungsstellung gibt es keine Zahler-Zuordnung."
            return Output(data=data, area="finance")
        links = source.payer_links(db, principal, member_user_id=member_id)
        rows = {row.partner_id: row for partner_id in {link.partner_id for link in links}
                for row in source.business_partners(db, principal, partner_id=partner_id, include_archived=True)}
        payers = [{**_payer_entry(link, _supplier_label(masker, link.partner_id)),
                   "kennung": str(rows[link.partner_id].public_id) if link.partner_id in rows else None}
                  for link in links if link.partner_id in rows][:principal.budget.list_rows]
        confirmed = sum(1 for link in links if link.status == "confirmed")
        data = {**base, "mitglied": masker.label(member_id), "selbstzahler": confirmed == 0,
                "zahlen": {"zahler": len(payers), "bestaetigt": confirmed}, "zahler": payers}
        return Output(data=data, area="finance")

    if args.partner is not None:
        partner_id = _partner_id_of(masker, principal, db, args.partner)
        if partner_id is None:
            return Output(data={**base, "hinweis": PARTNER_UNKNOWN, "zahlen": {"treffer": 0}, "partner": []}, area="finance")
        partners = source.business_partners(db, principal, partner_id=partner_id, include_archived=True)
    else:
        partners = source.business_partners(db, principal, role=args.role, include_archived=args.include_archived)

    # Offene Posten je Partner und Währung - Summen in der Datenbank (ohne Obergrenze), hocX rechnet
    scope = None if args.partner is None else [row.partner_id for row in partners]
    receivables: dict[int, list] = {}
    if with_invoicing:
        for item in source.partner_receivables(db, principal, scope, today):
            receivables.setdefault(item.partner_id, []).append(item)
    credits: dict[int, list] = {}
    write_offs: dict[int, list] = {}
    if with_invoicing:
        for partner_id, currency, count, amount in source.partner_credits(db, principal, scope):
            credits.setdefault(partner_id, []).append((currency, count, amount))
        for item in source.partner_write_offs(db, principal, scope):
            write_offs.setdefault(item.partner_id, []).append(item)
    payables: dict[int, list] = {}
    for item in source.partner_payables(db, principal, scope, today):
        payables.setdefault(item.partner_id, []).append(item)
    if args.only_open:
        partners = [row for row in partners if receivables.get(row.partner_id) or payables.get(row.partner_id)]
    offset = offset_of(args.cursor)
    page = partners[offset:offset + args.limit]
    links_by_partner: dict[int, list] = {}
    if with_invoicing and page:
        for link in source.payer_links(db, principal, partner_ids=[row.partner_id for row in page]):
            links_by_partner.setdefault(link.partner_id, []).append(link)

    items = []
    for row in page:
        item: dict[str, Any] = {
            "partner": _supplier_label(masker, row.partner_id),
            "kennung": str(row.public_id),
            "art": "Mitglied" if row.is_member else _KIND_LABELS.get(row.kind, row.kind),
            "rollen": [_ROLE_LABELS.get(role, role) for role in row.roles],
            "status": "archiviert" if row.status == "archived" else "aktiv",
        }
        if row.anonymized:
            item["status"] = "anonymisiert"
        if with_invoicing:
            item["zahlt_fuer"] = [_payer_entry(link, masker.label(link.member_user_id))
                                  for link in links_by_partner.get(row.partner_id, [])][:principal.budget.list_rows]
            own = receivables.get(row.partner_id, [])
            if own:
                item["forderungen"] = {
                    "zahlen": {"offen": sum(r.open_count for r in own), "ueberfaellig": sum(r.overdue_count for r in own)},
                    "summen": [{"waehrung": r.currency, "offen": _amount(masker, r.open_rappen, r.currency),
                                "ueberfaellig": _amount(masker, r.overdue_rappen, r.currency),
                                **({"davon_mahngebuehren": _amount(masker, r.fees_open_rappen, r.currency)}
                                   if r.fees_open_rappen else {})} for r in own],
                }
        own_credits = credits.get(row.partner_id, [])
        if own_credits:
            item["guthaben"] = {
                "zahlen": {"guthaben": sum(c[1] for c in own_credits)},
                "summen": [{"waehrung": c[0], "betrag": _amount(masker, c[2], c[0])} for c in own_credits],
            }
        lost = write_offs.get(row.partner_id, [])
        if lost:
            item["als_verlust_ausgebucht"] = {
                "zahlen": {"rechnungen": sum(r.invoice_count for r in lost)},
                "summen": [{"waehrung": r.currency, "betrag": _amount(masker, r.written_off_rappen, r.currency)} for r in lost],
            }
        owed = payables.get(row.partner_id, [])
        if owed:
            item["lieferantenrechnungen"] = {
                "zahlen": {"offen": sum(r.open_count for r in owed), "ueberfaellig": sum(r.overdue_count for r in owed)},
                "summen": [{"waehrung": r.currency, "offen": _amount(masker, r.open_rappen, r.currency),
                            "ueberfaellig": _amount(masker, r.overdue_rappen, r.currency)} for r in owed],
            }
        items.append(item)
    data = {**base, "zahlen": {"treffer": len(partners), "angezeigt": len(items)}, "partner": items,
            "weiter": next_cursor(offset, args.limit, len(page)) if offset + len(page) < len(partners) else None}
    return Output(data=data, area="finance")


# --- Finanz-Archiv: importierte alte Buchhaltung (1.19 B0) --------------------------------------------------------

ARCHIVE_HINT = ("Archiv, ungeprüft: aus Excel/CSV importierte alte Buchhaltung, nicht Teil der Buchhaltung und nicht "
                "geprüft. Nenne in der Antwort immer «Archiv, ungeprüft».")


class FinanceArchiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Kalenderjahr (z. B. 2019): Archivjahre, die in diesem Jahr beginnen oder enden (abweichendes Geschäftsjahr
    # 2019/2020 zählt für 2019 und 2020). Ohne Angabe alle Archivjahre.
    year: Annotated[int, Field(ge=1950, le=2100)] | None = None
    # Kategorie oder Konto, Teil des Namens (z. B. «Material»); ohne Angabe alle Kategorien
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)] | None = None
    book: uuid.UUID | None = None


def _fold_text(value: str | None) -> str:
    from app.services.finance_archive_import import fold

    return fold(value or "")


@tool(
    name="finance_archive", group="finance", channels=("assistant",), title="hocX: Finanz-Archiv (ungeprüft)",
    area="finance", permission=P.FINANCES_READ, input_model=FinanceArchiveInput,
    description=(
        "Von hocX gerechnete Summen aus dem Finanz-Archiv: aus Excel/CSV importierte alte Buchhaltungen früherer Jahre "
        "(nicht Teil der Buchhaltung, ungeprüft). Je Archivjahr und Kategorie Einnahmen, Ausgaben und Anzahl Zeilen, dazu "
        "auffällige und unlesbare Zeilen; optional gefiltert nach Jahr und Kategorie (Teil des Namens) mit Summe der "
        "Treffer. Nur Summen, keine Einzelzeilen. Beträge als Platzhalter [Betrag n]."
    ),
    assistant_description=(
        "Finanz-Archiv (hocX rechnet, ungeprüft): Einnahmen/Ausgaben früherer Jahre aus der importierten alten "
        "Buchhaltung je Jahr und Kategorie. Für «Was gaben wir 2019 für Material aus?» (year=2019, category=Material), "
        "«Wie viel nahmen wir 2015 ein?», «Welche Jahre sind im Archiv?». Summe der Treffer in treffer_summe (nur bei genau "
        "einem Archivjahr; sonst je Jahr aus jahre). Antworte "
        "immer mit dem Hinweis «Archiv, ungeprüft». Jahre der laufenden Buchhaltung -> finance_numbers. Beträge kommen "
        "als [Betrag n] (unverändert übernehmen), Anzahlen in zahlen."
    ),
)
def finance_archive(db, principal: ToolContext, args: FinanceArchiveInput) -> Output:
    masker = principal.masker(db)
    limit = principal.budget.list_rows
    rows = source.finance_archive(db, principal, book=args.book)
    available = sorted({(r.year_start, r.year_label) for r in rows})
    if args.year is not None:
        rows = [r for r in rows if r.year_start.year == args.year or r.year_end.year == args.year]
    needle = _fold_text(args.category) if args.category else ""
    if needle:
        rows = [r for r in rows if needle in _fold_text(r.category) or needle in _fold_text(r.account_name)]
    years: dict[uuid.UUID, dict[str, Any]] = {}
    totals: dict[str, dict[str, int]] = {}
    counts = {"zeilen": 0, "auffaellig": 0, "unlesbar": 0}
    for row in rows:
        entry = years.get(row.batch_public_id)
        if entry is None:
            entry = {"buch": masked(masker, row.book_name), "jahr": row.year_label, "von": row.year_start.isoformat(),
                     "bis": row.year_end.isoformat(), "importiert_am": row.imported_on.isoformat(), "waehrung": row.currency,
                     "_in": 0, "_out": 0, "kategorien": [], "_counts": {"zeilen": 0, "auffaellig": 0}}
            years[row.batch_public_id] = entry
        entry["_in"] += row.income_rappen
        entry["_out"] += row.expense_rappen
        entry["_counts"]["zeilen"] += row.entry_count
        entry["_counts"]["auffaellig"] += row.warning_count
        counts["zeilen"] += row.entry_count
        counts["auffaellig"] += row.warning_count
        counts["unlesbar"] += row.unreadable_count
        total = totals.setdefault(row.currency, {"in": 0, "out": 0})
        total["in"] += row.income_rappen
        total["out"] += row.expense_rappen
        if len(entry["kategorien"]) < limit:
            account = " ".join(p for p in (row.account_number, row.account_name) if p) or None
            entry["kategorien"].append({
                "kategorie": masked(masker, row.category) if row.category else "(ohne Kategorie)",
                "konto": masked(masker, account),
                "einnahmen": _amount(masker, row.income_rappen, row.currency),
                "ausgaben": _amount(masker, row.expense_rappen, row.currency),
                "zahlen": {"zeilen": row.entry_count},
            })
    jahre = []
    for entry in list(years.values())[:limit]:
        currency = entry["waehrung"]
        entry["einnahmen"] = _amount(masker, entry.pop("_in"), currency)
        entry["ausgaben"] = _amount(masker, entry.pop("_out"), currency)
        entry["zahlen"] = entry.pop("_counts")
        jahre.append(entry)
    data = {
        "stand": swiss_today().isoformat(),
        "hinweis": ARCHIVE_HINT,
        "grundlage": "von hocX gerechnete Summen der importierten Archivzeilen (ohne Summen- und Übertragszeilen, ohne unlesbare Beträge)",
        "filter": {"jahr": args.year, "kategorie": args.category},
        "zahlen": {"archivjahre": len(years), **counts},
        # Summe nur, wenn genau ein Archivjahr passt: bei abweichendem Geschäftsjahr (2018/2019 und 2019/2020 für «2019»)
        # oder mehreren Büchern stünden sonst 24 Monate bzw. doppelt abgelegte Dateien in einer Zahl (Finanz-Review F4)
        "treffer_summe": [{"waehrung": cur, "einnahmen": _amount(masker, t["in"], cur), "ausgaben": _amount(masker, t["out"], cur)}
                          for cur, t in sorted(totals.items())] if len(years) == 1 else [],
        **({"mehrere_jahre": "Mehrere Archivjahre oder Bücher passen: Werte je Jahr aus «jahre» nennen, nicht zusammenzählen."}
           if len(years) > 1 else {}),
        "jahre": jahre,
        "verfuegbare_jahre": [label for _start, label in available][:limit],
    }
    return Output(data=data, area="finance")
