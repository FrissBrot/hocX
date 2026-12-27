"""Beilage «Stundennachweis» zur Rechnung aus der Verrechnung (1.19 P8, Entscheid 3 vom 22.12.2026).

Quelle sind die verrechneten Leistungen der Rechnung (``billing_item`` mit den Zeiteinträgen), nicht die aktuelle
Zeiterfassung: je Rechnungszeile (Tätigkeit, Satz) die Einträge mit Datum, Person (abschaltbar), Text und gerundeten
Stunden, die Zwischensumme = Menge der Rechnungszeile. Sprache = Sprache der Rechnung (Empfänger). Fremdtext geht nur
als JSON über ``sys.inputs`` in die Typst-Vorlage (kein Markup, keine Injektion).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import typst
from sqlalchemy.orm import Session

from app.documents.renderer import FONTS_DIR, PACKAGES_DIR, PDF_STANDARD, TYPST_DIR
from app.models.entities import Invoice
from app.models.project_entities import Project
from app.services import invoice_service, project_billing_service, time_math

_TEMPLATE = TYPST_DIR / "timesheet.typ"

_TEXTS = {
    "de": {"title": "Stundennachweis", "subtitle": "Beilage zur Rechnung {number}", "invoice": "Rechnung", "project": "Projekt",
           "recipient": "Empfänger", "period": "Zeitraum", "date": "Datum", "person": "Person", "text": "Tätigkeit / Text",
           "hours": "Stunden", "line_total": "Total {activity}", "total": "Total Stunden", "draft": "Entwurf",
           "rounding": "Gerundet je Eintrag auf {unit} Minuten. Die Stunden je Tätigkeit entsprechen der Menge auf der Rechnung."},
    "en": {"title": "Timesheet", "subtitle": "Enclosure to invoice {number}", "invoice": "Invoice", "project": "Project",
           "recipient": "Recipient", "period": "Period", "date": "Date", "person": "Person", "text": "Activity / text",
           "hours": "Hours", "line_total": "Total {activity}", "total": "Total hours", "draft": "Draft",
           "rounding": "Rounded per entry to {unit} minutes. The hours per activity equal the quantity on the invoice."},
    "fr": {"title": "Relevé des heures", "subtitle": "Annexe à la facture {number}", "invoice": "Facture", "project": "Projet",
           "recipient": "Destinataire", "period": "Période", "date": "Date", "person": "Personne", "text": "Activité / texte",
           "hours": "Heures", "line_total": "Total {activity}", "total": "Total des heures", "draft": "Brouillon",
           "rounding": "Arrondi par saisie à {unit} minutes. Les heures par activité correspondent à la quantité sur la facture."},
    "it": {"title": "Rapporto ore", "subtitle": "Allegato alla fattura {number}", "invoice": "Fattura", "project": "Progetto",
           "recipient": "Destinatario", "period": "Periodo", "date": "Data", "person": "Persona", "text": "Attività / testo",
           "hours": "Ore", "line_total": "Totale {activity}", "total": "Totale ore", "draft": "Bozza",
           "rounding": "Arrotondato per registrazione a {unit} minuti. Le ore per attività corrispondono alla quantità in fattura."},
}


class TimesheetError(ValueError):
    """Rechnung ohne verrechnete Zeit."""


def hours_text(minutes: int) -> str:
    """Stunden mit zwei Nachkommastellen, exakt aus den gerundeten Minuten (durch 3 teilbar)."""
    hundredths = time_math.hours_hundredths(minutes)
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def build_data(db: Session, invoice: Invoice, *, show_persons: bool, show_texts: bool = True, show_project: bool = True) -> dict:
    if invoice.status == "cancelled":
        # Storniert: Leistungen sind wieder frei, kein Nachweis mehr (Finanz-Review P8)
        raise TimesheetError("storniert")
    groups = [g for g in project_billing_service.invoice_billing(db, invoice) if g.source == "time"]
    if not groups:
        raise TimesheetError("keine Zeit")
    lang = ((invoice.recipient_snapshot or {}).get("language") or "de")[:2]
    texts = _TEXTS.get(lang, _TEXTS["de"])
    lines = {line.billing_key: line for line in invoice_service.lines_of(db, invoice.id)}
    project = db.get(Project, invoice.project_id) if invoice.project_id is not None else None
    number = invoice.number or texts["draft"]
    result_groups = []
    all_dates = []
    units = set()
    total = 0
    for group in sorted(groups, key=lambda g: lines[g.key].position if g.key in lines else 0):
        line = lines.get(group.key)
        title = line.description if line is not None else ""
        rows = []
        # Stunden je Eintrag aus der eingefrorenen Leistung (Summe = Zwischensumme = Menge der Rechnungszeile)
        frozen = {item.time_entry_id: int(item.minutes or 0) for item in group.items}
        for entry in group.entries:
            all_dates.append(entry.work_date)
            units.add(int(entry.rounding_unit))
            rows.append({"date": entry.work_date.strftime("%d.%m.%Y"), "person": entry.person_name if show_persons else "",
                         "text": " · ".join(x for x in (title, (entry.description or "").strip() if show_texts else "") if x),
                         "hours": hours_text(frozen[entry.id])})
        total += group.minutes
        result_groups.append({"title": title, "rows": rows, "hours": hours_text(group.minutes),
                              "total_label": texts["line_total"].format(activity=title)})
    meta = [{"label": texts["invoice"], "value": number},
            {"label": texts["recipient"], "value": str((invoice.recipient_snapshot or {}).get("name") or "")}]
    if project is not None and show_project:
        meta.append({"label": texts["project"], "value": f"{project.number} · {project.title}"})
    if all_dates:
        meta.append({"label": texts["period"],
                     "value": f"{min(all_dates).strftime('%d.%m.%Y')} – {max(all_dates).strftime('%d.%m.%Y')}"})
    unit_text = " / ".join(str(u) for u in sorted(units)) or "15"
    return {
        "texts": {"date": texts["date"], "person": texts["person"], "text": texts["text"], "hours": texts["hours"],
                  "total": texts["total"]},
        "title": texts["title"], "subtitle": texts["subtitle"].format(number=number), "meta": meta,
        "persons": show_persons, "groups": result_groups, "total_hours": hours_text(total),
        "rounding_note": texts["rounding"].format(unit=unit_text),
        "footer": str((invoice.creditor_snapshot or {}).get("name") or ""),
    }


def compile_pdf(data: dict) -> bytes:
    compiler = typst.Compiler(
        str(_TEMPLATE), root=str(TYPST_DIR), font_paths=[str(FONTS_DIR)], ignore_system_fonts=True,
        package_path=str(PACKAGES_DIR), sys_inputs={"data": json.dumps(data, ensure_ascii=False)},
    )
    pdf = compiler.compile(format="pdf", pdf_standards=[PDF_STANDARD], timestamp=datetime.now(timezone.utc).replace(microsecond=0))
    if isinstance(pdf, (list, tuple)):
        pdf = pdf[0]
    return bytes(pdf)


def render(db: Session, invoice: Invoice, *, show_persons: bool = True, show_texts: bool = True, show_project: bool = True) -> bytes:
    return compile_pdf(build_data(db, invoice, show_persons=show_persons, show_texts=show_texts, show_project=show_project))


def filename(invoice: Invoice, lang: str) -> str:
    title = _TEXTS.get(lang, _TEXTS["de"])["title"].replace(" ", "-")
    return f"{title}-{(invoice.number or 'Rechnung').replace('/', '-')}.pdf"
