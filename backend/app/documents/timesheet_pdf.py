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
           "rounding": "Gerundet je Eintrag auf {unit} Minuten. Die Stunden je Tätigkeit entsprechen der Menge auf der Rechnung.",
           "report": "Zeiterfassung", "organisation": "Organisation", "person_meta": "Person", "customer": "Kunde", "sign_contractor": "Auftragnehmer", "sign_client": "Auftraggeber", "sign_place": "Ort, Datum, Unterschrift", "report_rounding": "Gerundet je Eintrag auf {unit} Minuten (kaufmännisch). Enthalten: {statuses}.", "status_approved": "freigegeben", "status_billed": "verrechnet", "status_submitted": "eingereicht", "status_draft": "Entwurf", "status_rejected": "zurückgewiesen"},
    "en": {"title": "Timesheet", "subtitle": "Enclosure to invoice {number}", "invoice": "Invoice", "project": "Project",
           "recipient": "Recipient", "period": "Period", "date": "Date", "person": "Person", "text": "Activity / text",
           "hours": "Hours", "line_total": "Total {activity}", "total": "Total hours", "draft": "Draft",
           "rounding": "Rounded per entry to {unit} minutes. The hours per activity equal the quantity on the invoice.",
           "report": "Time tracking", "organisation": "Organisation", "person_meta": "Person", "customer": "Customer", "sign_contractor": "Contractor", "sign_client": "Client", "sign_place": "Place, date, signature", "report_rounding": "Rounded per entry to {unit} minutes (half up). Included: {statuses}.", "status_approved": "approved", "status_billed": "billed", "status_submitted": "submitted", "status_draft": "draft", "status_rejected": "rejected"},
    "fr": {"title": "Relevé des heures", "subtitle": "Annexe à la facture {number}", "invoice": "Facture", "project": "Projet",
           "recipient": "Destinataire", "period": "Période", "date": "Date", "person": "Personne", "text": "Activité / texte",
           "hours": "Heures", "line_total": "Total {activity}", "total": "Total des heures", "draft": "Brouillon",
           "rounding": "Arrondi par saisie à {unit} minutes. Les heures par activité correspondent à la quantité sur la facture.",
           "report": "Saisie du temps", "organisation": "Organisation", "person_meta": "Personne", "customer": "Client", "sign_contractor": "Mandataire", "sign_client": "Mandant", "sign_place": "Lieu, date, signature", "report_rounding": "Arrondi par saisie à {unit} minutes (arrondi commercial). Inclus : {statuses}.", "status_approved": "validé", "status_billed": "facturé", "status_submitted": "soumis", "status_draft": "brouillon", "status_rejected": "refusé"},
    "it": {"title": "Rapporto ore", "subtitle": "Allegato alla fattura {number}", "invoice": "Fattura", "project": "Progetto",
           "recipient": "Destinatario", "period": "Periodo", "date": "Data", "person": "Persona", "text": "Attività / testo",
           "hours": "Ore", "line_total": "Totale {activity}", "total": "Totale ore", "draft": "Bozza",
           "rounding": "Arrotondato per registrazione a {unit} minuti. Le ore per attività corrispondono alla quantità in fattura.",
           "report": "Registrazione del tempo", "organisation": "Organizzazione", "person_meta": "Persona", "customer": "Cliente", "sign_contractor": "Mandatario", "sign_client": "Mandante", "sign_place": "Luogo, data, firma", "report_rounding": "Arrotondato per registrazione a {unit} minuti (commerciale). Inclusi: {statuses}.", "status_approved": "approvato", "status_billed": "fatturato", "status_submitted": "inviato", "status_draft": "bozza", "status_rejected": "respinto"},
}


# Beilage zur Rechnung (1.19, Mockup «Rechnungs-PDF mit Stundennachweis»): Titel mit Rechnungsnummer, Kopf Projekt /
# Kunde / Zeitraum, am Schluss «Gesamt» und erfasste gegenüber verrechneten Stunden. Eigene Tabelle, damit der
# Stundennachweis aus der Zeiterfassung (build_report_data) unverändert bleibt.
_INVOICE_TEXTS = {
    "de": {"title": "Stundennachweis zu {number}", "subtitle": "Beilage zur Rechnung", "customer": "Kunde", "total": "Gesamt",
           "recorded": "Erfasst {recorded}, verrechnet {billed} h."},
    "en": {"title": "Timesheet for {number}", "subtitle": "Enclosure to the invoice", "customer": "Customer", "total": "Total",
           "recorded": "Recorded {recorded}, billed {billed} h."},
    "fr": {"title": "Relevé des heures pour {number}", "subtitle": "Annexe à la facture", "customer": "Client", "total": "Total",
           "recorded": "Saisi {recorded}, facturé {billed} h."},
    "it": {"title": "Rapporto ore per {number}", "subtitle": "Allegato alla fattura", "customer": "Cliente", "total": "Totale",
           "recorded": "Registrato {recorded}, fatturato {billed} h."},
}


def duration_text(minutes: int) -> str:
    """Erfasste Minuten als «21 h 20 min» (wie die Vorschau der Verrechnung)."""
    return f"{minutes // 60} h {minutes % 60} min"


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
    result_groups = []
    all_dates = []
    units = set()
    total = 0
    recorded = 0
    for group in sorted(groups, key=lambda g: lines[g.key].position if g.key in lines else 0):
        line = lines.get(group.key)
        title = line.description if line is not None else ""
        rows = []
        # Stunden je Eintrag aus der eingefrorenen Leistung (Summe = Zwischensumme = Menge der Rechnungszeile)
        frozen = {item.time_entry_id: int(item.minutes or 0) for item in group.items}
        for entry in group.entries:
            all_dates.append(entry.work_date)
            recorded += int(entry.minutes or 0)
            units.add(int(entry.rounding_unit))
            rows.append({"date": entry.work_date.strftime("%d.%m.%Y"), "person": entry.person_name if show_persons else "",
                         "text": " · ".join(x for x in (title, (entry.description or "").strip() if show_texts else "") if x),
                         "hours": hours_text(frozen[entry.id])})
        total += group.minutes
        result_groups.append({"title": title, "rows": rows, "hours": hours_text(group.minutes),
                              "total_label": texts["line_total"].format(activity=title)})
    invoice_texts = _INVOICE_TEXTS.get(lang, _INVOICE_TEXTS["de"])
    meta = []
    if project is not None and show_project:
        meta.append({"label": texts["project"], "value": f"{project.number} · {project.title}"})
    meta.append({"label": invoice_texts["customer"], "value": str((invoice.recipient_snapshot or {}).get("name") or "")})
    if all_dates:
        meta.append({"label": texts["period"],
                     "value": f"{min(all_dates).strftime('%d.%m.%Y')} – {max(all_dates).strftime('%d.%m.%Y')}"})
    unit_text = " / ".join(str(u) for u in sorted(units)) or "15"
    return {
        "texts": {"date": texts["date"], "person": texts["person"], "text": texts["text"], "hours": texts["hours"],
                  "total": invoice_texts["total"]},
        # Entwurf ohne Nummer: «Stundennachweis», darunter «Beilage zur Rechnung · Entwurf»
        "title": invoice_texts["title"].format(number=invoice.number) if invoice.number else texts["title"],
        "subtitle": invoice_texts["subtitle"] if invoice.number else f"{invoice_texts['subtitle']} · {texts['draft']}", "meta": meta,
        "persons": show_persons, "groups": result_groups, "total_hours": hours_text(total),
        "rounding_note": " ".join((texts["rounding"].format(unit=unit_text),
                                   invoice_texts["recorded"].format(recorded=duration_text(recorded), billed=hours_text(total)))),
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
    number = " ".join((invoice.number or "").split()) or "Rechnung"  # Präfix ist freier Text (keine Umbrüche im Anhang)
    return f"{title}-{number.replace('/', '-')}.pdf"


def build_report_data(entries, projects: dict, activities: dict, *, lang: str, organisation: str, project_label: str | None,
                      customer: str | None, person_label: str | None, date_from, date_to, statuses: tuple[str, ...],
                      visible_project_ids: set[int], show_persons: bool, show_texts: bool, signatures: bool) -> dict:
    """Stundennachweis aus der Zeiterfassung (1.19 P7, Brief 77): je Tätigkeit die Einträge mit Datum, Person
    (abschaltbar), Projekt/Text und gerundeten Stunden; Summe je Tätigkeit = Summe der gerundeten Minuten (wie
    Auswertung und Rechnung). Projekttitel nur für sichtbare Projekte. Fremdtext nur als JSON (keine Injektion)."""
    if not entries:
        raise TimesheetError("keine Zeit")
    texts = _TEXTS.get(lang, _TEXTS["de"])
    groups: dict[int, dict] = {}
    units = set()
    total = 0
    several_projects = len({row.project_id for row in entries}) > 1
    for row in entries:
        activity = activities.get(row.activity_type_id)
        group = groups.setdefault(row.activity_type_id, {"title": activity.name if activity else "", "rows": [], "minutes": 0})
        project = projects.get(row.project_id)
        project_text = f"{project.number} {project.title}" if several_projects and project is not None and row.project_id in visible_project_ids else ""
        text = " · ".join(x for x in (project_text, (row.description or "").strip() if show_texts else "") if x)
        group["rows"].append({"date": row.work_date.strftime("%d.%m.%Y"), "person": row.person_name if show_persons else "", "text": text,
                              "hours": hours_text(int(row.rounded_minutes))})
        group["minutes"] += int(row.rounded_minutes)
        units.add(int(row.rounding_unit))
        total += int(row.rounded_minutes)
    result_groups = [{"title": g["title"], "rows": g["rows"], "hours": hours_text(g["minutes"]),
                      "total_label": texts["line_total"].format(activity=g["title"])}
                     for g in sorted(groups.values(), key=lambda g: g["title"].lower())]
    meta = [{"label": texts["organisation"], "value": organisation}]
    if project_label:
        meta.append({"label": texts["project"], "value": project_label})
    if customer:
        meta.append({"label": texts["customer"], "value": customer})
    if person_label:
        meta.append({"label": texts["person_meta"], "value": person_label})
    first = date_from or min(row.work_date for row in entries)
    last = date_to or max(row.work_date for row in entries)
    meta.append({"label": texts["period"], "value": f"{first.strftime('%d.%m.%Y')} – {last.strftime('%d.%m.%Y')}"})
    unit_text = " / ".join(str(u) for u in sorted(units)) or "15"
    data = {
        "texts": {"date": texts["date"], "person": texts["person"], "text": texts["text"], "hours": texts["hours"], "total": texts["total"]},
        "title": texts["title"], "subtitle": texts["report"], "meta": meta, "persons": show_persons, "groups": result_groups,
        "total_hours": hours_text(total),
        "rounding_note": texts["report_rounding"].format(unit=unit_text, statuses=", ".join(texts[f"status_{s}"] for s in statuses)),
        "footer": organisation,
    }
    if signatures:
        data["signatures"] = {"left": texts["sign_contractor"], "right": texts["sign_client"], "place": texts["sign_place"]}
    return data

