"""Werkzeuge «Projekte» (hocX 1.19, Paket P9, Register PR-02): ``projects_list`` und ``project_get`` - nur Kanal
``assistant``, nur lesend.

Sicht, Verknüpfungen und Kostenstelle: ``sources/projects.py`` (Sicht wie die App, verknüpfte Objekte nur nach der
Leseregel ihres Bereichs). **Titel** (Entscheid 25.12.2026): interne Projekte im Klartext (Personen/Firmen darin
ersetzt ANON wie überall), **vertrauliche** Projekte - nur bei bestätigter Frage überhaupt sichtbar - als
Platzhalter «[Projekt n]» (``Pseudonymizer.project``). Leitung/Stellvertretung als «[Person n]», Kunde nur mit
«Geschäftspartner ansehen» (Lesenachweis) als Platzhalter. Beträge der Kostenstelle nur mit Leserecht Finanzen,
eingeschalteten Finanzzahlen der Organisation und Buchhaltung (wie die App), immer als «[Betrag n]»; hocX rechnet.
Eigene Zeiterfassung: ``time_mine`` in ``tools/my_time.py`` (nie fremde Zeiten).
"""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import resolve_query, terms
from app.claude_access.sources import projects as source
from app.claude_access.tools.common import Cursor, Limit, SearchText, masked, next_cursor, offset_of, source_ref
from app.claude_access.tools.finance import _amount
from app.claude_access.tools.registry import tool
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.services.content_access import CONFIDENTIAL

DESCRIPTION_MAX = 600
_STATUS_TEXT = {"planned": "geplant", "active": "aktiv", "paused": "pausiert", "closed": "abgeschlossen", "cancelled": "abgebrochen"}
_TYPE_TEXT = {"camp": "Lager", "event": "Anlass", "general": "Projekt allgemein", "customer_order": "Kundenauftrag",
              "internal": "Internes Projekt"}
_TODO_TEXT = {"open": "offen", "in_progress": "in Arbeit", "done": "erledigt", "cancelled": "abgebrochen"}
_OPEN_TODO = ("open", "in_progress")
TypeKey = Literal["camp", "event", "general", "customer_order", "internal"]


def _path(public_id: uuid.UUID) -> str:
    return f"/projects/{public_id}"


def _confidential(row) -> bool:
    return max(int(row.classification or 0), int(row.classification_min or 0)) >= CONFIDENTIAL


def _title(masker, row) -> str:
    """Titel: vertraulich -> «[Projekt n]», sonst Klartext durch ANON (Personen, Firmen …)."""
    if _confidential(row):
        return masker.project(row.id, row.title)
    return masked(masker, row.title) or ""


def _partner_allowed(principal: ToolContext) -> bool:
    return P.PARTNERS_READ.value in principal.read_proofs and principal.user.has_feature("business_partners", write=False)


def _row(masker, principal: ToolContext, row, types: dict, *, partner: bool) -> dict:
    system_key, type_name = types.get(row.project_type_id, (None, None))
    title = _title(masker, row)
    item = {
        "id": str(row.public_id),
        "nummer": row.number,
        "titel": title,
        "art": masked(masker, type_name) if type_name else _TYPE_TEXT.get(system_key or "", system_key),
        "status": _STATUS_TEXT.get(row.status, row.status),
        "von": row.start_date.isoformat() if row.start_date else None,
        "bis": row.end_date.isoformat() if row.end_date else None,
        "leitung": masker.label(row.leader_user_id) if row.leader_user_id is not None else None,
        "stellvertretung": masker.label(row.deputy_user_id) if row.deputy_user_id is not None else None,
        "ort": masked(masker, row.location),
        "schlagwoerter": [masked(masker, tag) for tag in (row.tags or [])][:10],
        "archiviert": row.archived_at is not None,
    }
    if row.leader_user_id is not None and row.leader_user_id == principal.user.user_id:
        item["meine_rolle"] = "Leitung"
    elif row.deputy_user_id is not None and row.deputy_user_id == principal.user.user_id:
        item["meine_rolle"] = "Stellvertretung"
    if _confidential(row):
        item["stufe"] = "vertraulich"
    if partner and row.partner_id is not None:
        label = masker.partner(row.partner_id) if hasattr(masker, "partner") else None
        if label is not None:
            item["kunde"] = label
    item["quelle"] = source_ref(title, row.start_date, _path(row.public_id))
    return item


class ProjectsListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    # open = laufend (geplant, aktiv, pausiert), ended = abgeschlossen oder abgebrochen
    status: Literal["open", "ended", "planned", "active", "paused", "closed", "cancelled"] | None = None
    only_mine: bool = False
    archived: bool = False
    type: TypeKey | None = None
    cursor: Cursor | None = None
    limit: Limit = 15


@tool(
    name="projects_list", group="projects", channels=("assistant",), title="hocX: Projekte", area="projects",
    permission=P.PROJECTS_READ, input_model=ProjectsListInput, features=("projects",),
    description=(
        "Projekte der Organisation, die die Person in hocX sieht (Kreis, Leitung, Stufe): Nummer, Titel, Art (Lager, "
        "Anlass, Projekt, Kundenauftrag, intern), Status, Zeitraum, Leitung und Stellvertretung (Platzhalter), Ort, "
        "Schlagwörter. Filter: query (Wörter aus Titel/Ort/Schlagwort oder Nummer), status (open = laufend, ended), "
        "only_mine (ich leite), type, archived. Anzahl in zahlen. Vertrauliche Projekttitel als [Projekt n]."
    ),
    assistant_description=(
        "Projekte (Lager, Anlässe, Aufträge) mit Nummer, Titel, Art, Status, Zeitraum, Leitung (Platzhalter). «Welche "
        "Projekte laufen» -> status=\"open\"; «welche Projekte leite ich» -> only_mine=true; ein bestimmtes Projekt "
        "(«das Sommerlager», «Jubiläum») -> query mit 1 bis 2 Wörtern aus dem Titel, dann project_get. Anzahl in zahlen "
        "({{z1.projekte}}). Platzhalter [Projekt n] unverändert übernehmen. Ort, Datum oder Leitung eines Lagers oder Anlasses "
        "(«Wo war das Sommerlager?», «Wer leitet das Lager?») steht im Termin: zuerst events_list."
    ),
)
def projects_list(db, principal: ToolContext, args: ProjectsListInput) -> Output:
    offset = offset_of(args.cursor)
    words = tuple(terms(resolve_query(db, principal, "projects", args.query))) if args.query else ()
    rows, total = source.list_projects(
        db, principal, source.ListArgs(words=words, status=args.status, mine=args.only_mine, archived=args.archived,
                                       type_key=args.type),
        offset=offset, limit=min(args.limit, principal.budget.list_rows))
    masker = principal.masker(db)
    types = source.types_by_id(db, principal, {row.project_type_id for row in rows})
    partner = _partner_allowed(principal)
    items = [_row(masker, principal, row, types, partner=partner) for row in rows]
    data = {
        "stand": swiss_today().isoformat(),
        "zahlen": {"projekte": total},
        "projekte": items,
        "next_cursor": next_cursor(offset, min(args.limit, principal.budget.list_rows), len(items)),
    }
    return Output(data=data, area="projects", items=[("projects", row.public_id) for row in rows])


class ProjectGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID


def _cost_center(db, principal: ToolContext, masker, project_id: int) -> list[dict] | None:
    """Kennzahlen der Kostenstelle je Buch (aktuelles bzw. letztes Geschäftsjahr) - nur mit Finanzzugang (None)."""
    if (principal.area_denial("finance") is not None or not principal.user.can(P.FINANCES_READ)
            or not principal.user.has_feature("accounting", write=False)):
        return None
    today = swiss_today()
    chosen: dict[int, object] = {}
    for row in source.finance_rows(db, principal, project_id):
        if row.book_is_archived:
            continue
        current = chosen.get(row.book_id)
        # Wie die App: das Geschäftsjahr mit heute, sonst das neueste (Zeilen kommen neueste zuerst)
        if current is None or (row.year_start <= today <= row.year_end and not (current.year_start <= today <= current.year_end)):
            chosen[row.book_id] = row
    books: dict[int, dict] = {}
    for row in chosen.values():
        currency = row.currency
        income_budget, expense_budget = int(row.income_budget_rappen), int(row.expense_budget_rappen)
        income_actual, expense_actual = int(row.income_actual_rappen), int(row.expense_actual_rappen)
        entry = {
            "buch": masked(masker, row.book_name), "waehrung": currency,
            "geschaeftsjahr": masked(masker, row.fiscal_year_label), "von": row.year_start.isoformat(),
            "bis": row.year_end.isoformat(), "jahr_abgeschlossen": row.year_status == "closed",
            "ertrag_budget": _amount(masker, income_budget, currency), "ertrag_ist": _amount(masker, income_actual, currency),
            "aufwand_budget": _amount(masker, expense_budget, currency), "aufwand_ist": _amount(masker, expense_actual, currency),
            "ergebnis_budget": _amount(masker, income_budget - expense_budget, currency),
            "ergebnis_ist": _amount(masker, income_actual - expense_actual, currency),
            "aufwand_rest": _amount(masker, expense_budget - expense_actual, currency),
            "zahlen": {"buchungen": int(row.line_count), "termin_budgets": int(row.budget_count)},
        }
        if expense_budget > 0:
            entry["aufwand_ueber_budget"] = expense_actual > expense_budget
        books[row.book_id] = entry
    # Direktes Kostenziel: gilt einmal für die ganze Projektdauer (je Buch in der Währung der Organisation gegen dessen
    # Aufwand aller Jahre, wie die App) - auch in einem Buch ohne Geschäftsjahr
    for target in source.cost_targets(db, principal, project_id):
        if target.book_is_archived:
            continue
        entry = books.setdefault(target.book_id, {"buch": masked(masker, target.book_name), "waehrung": target.currency})
        goal, spent = int(target.direct_budget_rappen), int(target.direct_expense_actual_rappen)
        entry["kostenziel_gesamte_dauer"] = _amount(masker, goal, target.currency)
        entry["kostenziel_aufwand_alle_jahre"] = _amount(masker, spent, target.currency)
        entry["kostenziel_rest"] = _amount(masker, goal - spent, target.currency)
    result = list(books.values())
    if sum(1 for entry in result if "kostenziel_gesamte_dauer" in entry) > 1:
        for entry in result:
            if "kostenziel_gesamte_dauer" in entry:
                entry["kostenziel_hinweis"] = "dasselbe Kostenziel des Projekts, je Buch gegen dessen Aufwand - nicht zusammenzählen"
    return result


@tool(
    name="project_get", group="projects", channels=("assistant",), title="hocX: Projekt lesen", area="projects",
    permission=P.PROJECTS_READ, input_model=ProjectGetInput, features=("projects",),
    description=(
        "Ein Projekt (project_id aus projects_list) mit Art, Status, Zeitraum, Leitung (Platzhalter), Beschreibung und "
        "den verknüpften Terminen, Protokollen, Pendenzen (offen/erledigt, Meilensteine markiert) und Dateien, soweit die Person sie sieht; "
        "Anzahlen in zahlen. Mit Leserecht Finanzen und eingeschalteten Finanzzahlen zusätzlich die Kostenstelle "
        "(Budget, Ist, Ergebnis, Rest je Buch) - Beträge als [Betrag n], von hocX gerechnet."
    ),
    assistant_description=(
        "Alles zu einem Projekt (project_id aus projects_list): verknüpfte Termine, Protokolle, Pendenzen mit Status, "
        "Dateien; Pendenzen mit meilenstein=true sind Meilensteine; Anzahlen in zahlen (pendenzen_offen, pendenzen_erledigt, "
        "meilensteine_offen, meilensteine_ueberfaellig, termine_kommend …). Für «was ist beim Projekt "
        "X noch offen», «welche Meilensteine hat das Projekt», «welche Termine hat das Lager», «Budget vom Lager» (Block kostenstelle, Beträge als [Betrag n] "
        "unverändert übernehmen; fehlt er, sind Finanzzahlen für diese Person nicht freigegeben)."
    ),
)
def project_get(db, principal: ToolContext, args: ProjectGetInput) -> Output:
    row = source.get_project(db, principal, args.project_id)
    masker = principal.masker(db)
    types = source.types_by_id(db, principal, {row.project_type_id})
    item = _row(masker, principal, row, types, partner=_partner_allowed(principal))
    if row.description:
        # Erst maskieren, dann kürzen (kein Namensbruchstück im Klartext; ein angeschnittenes Token entfernt ``render``)
        item["beschreibung"] = (masked(masker, row.description) or "")[:DESCRIPTION_MAX]
    today = swiss_today()
    numbers: dict[str, int] = {}
    linked: dict[str, object] = {}
    not_available: list[str] = []
    items: list[tuple[str, uuid.UUID]] = [("projects", row.public_id)]
    limit = principal.budget.list_rows
    for area in source.LINK_AREAS:
        group = source.linked(db, principal, row.id, area)
        if not group.available:
            not_available.append(area)
            continue
        shown = group.items
        if area == "todos":
            open_items = [entry for entry in shown if entry.status in _OPEN_TODO]
            numbers["pendenzen_offen"] = len(open_items)
            numbers["pendenzen_erledigt"] = sum(1 for entry in shown if entry.status == "done")
            # Meilensteine (1.19): offene und erledigte; überfällig rechnet hocX (Fälligkeit vor heute, noch offen)
            numbers["meilensteine"] = sum(1 for entry in shown if entry.milestone)
            numbers["meilensteine_offen"] = sum(1 for entry in open_items if entry.milestone)
            numbers["meilensteine_ueberfaellig"] = sum(1 for entry in open_items if entry.milestone and entry.day is not None and entry.day < today)
            # Offene zuerst (die Frage ist meist «was ist noch offen»)
            shown = open_items + [entry for entry in shown if entry.status not in _OPEN_TODO]
        elif area == "events":
            numbers["termine"] = len(shown)
            numbers["termine_kommend"] = sum(1 for entry in shown if entry.day is not None and entry.day >= today)
            # Kommende zuerst, danach die vergangenen (neueste zuerst)
            shown = [e for e in shown if e.day is not None and e.day >= today] + sorted(
                [e for e in shown if e.day is None or e.day < today], key=lambda e: (e.day is None, e.day), reverse=True)
        elif area == "protocols":
            numbers["protokolle"] = len(shown)
        else:
            numbers["dateien"] = len(shown)
        key = {"events": "termine", "protocols": "protokolle", "todos": "pendenzen", "files": "dateien"}[area]
        linked[key] = [
            {"id": str(entry.public_id), "titel": masked(masker, entry.title), "datum": entry.day.isoformat() if entry.day else None,
             **({"status": _TODO_TEXT.get(entry.status or "", entry.status)} if area == "todos" else {}),
             **({"meilenstein": True} if area == "todos" and entry.milestone else {}),
             **({"abgesagt": True} if area == "events" and entry.status == "abgesagt" else {})}
            for entry in shown[:limit]
        ]
        if len(shown) > limit or group.incomplete:
            linked[f"{key}_weitere"] = True
        if group.incomplete:
            # Mehr verknüpfte Objekte, als hocX nachprüft: keine (zu tiefe) Anzahl ausgeben
            for name in [name for name in numbers if name.startswith(key) or (area == "events" and name.startswith("termine"))]:
                numbers.pop(name, None)
        items += [(area, entry.public_id) for entry in shown[:limit]]
    data: dict = {"stand": today.isoformat(), "zahlen": numbers, "projekt": {k: v for k, v in item.items() if k != "quelle"}}
    data.update(linked)
    if not_available:
        data["nicht_freigegeben"] = not_available
    books = _cost_center(db, principal, masker, row.id)
    if books is not None:
        data["kostenstelle"] = books
    data["quelle"] = item["quelle"]
    return Output(data=data, area="projects", items=items)


class ProjectBillingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID


def _hours(minutes: int) -> str:
    """Stunden mit zwei Nachkommastellen (hocX rechnet; gerundete Minuten sind durch 3 teilbar, Rohminuten nicht immer)."""
    hundredths = (int(minutes) * 100 + 30) // 60
    return f"{hundredths // 100}.{hundredths % 100:02d} h"


@tool(
    name="project_billing", group="projects", channels=("assistant",), title="hocX: Verrechnung eines Projekts",
    area="projects", permission=P.PROJECTS_READ, input_model=ProjectBillingInput, features=("projects", "project_billing"),
    description=(
        "Verrechnung und Nachkalkulation eines Projekts (project_id aus projects_list): Stunden Soll und Ist, wartend auf "
        "Freigabe, freigegeben und noch nicht verrechnet, im Rechnungsentwurf, verrechnet, nicht verrechenbar; offene "
        "Positionen von Hand. Mit Leserecht Finanzen zusätzlich die Beträge (offen, im Entwurf, verrechnet; netto ohne MWST) als [Betrag n], "
        "von hocX gerechnet. Keine Personen, keine Sätze, keine internen Kosten."
    ),
    assistant_description=(
        "«Was ist im Projekt X noch nicht verrechnet?», «Wie viele Stunden hat das Projekt?», «Nachkalkulation», «Stunden "
        "Soll/Ist»: zuerst projects_list (query mit 1 bis 2 Wörtern aus dem Titel), dann dieses Werkzeug. Stunden stehen "
        "im Block stunden als Text (z. B. «12.50 h», unverändert übernehmen), Minuten und Anzahlen in zahlen, Beträge als [Betrag n] - unverändert übernehmen. Fehlen die "
        "Beträge, sind Finanzzahlen für diese Person nicht freigegeben. Gebuchte Kosten und Budget: project_get (kostenstelle)."
    ),
)
def project_billing(db, principal: ToolContext, args: ProjectBillingInput) -> Output:
    row = source.get_project(db, principal, args.project_id)
    masker = principal.masker(db)
    title = _title(masker, row)
    # Wie die App (Nachkalkulation: Finanzen ansehen oder Verrechnung) - zusätzlich Leitung/Stellvertretung des Projekts
    # (Security-Review P8 M3); sonst keine Stunden fremder Personen
    user_id = principal.user.user_id
    allowed = principal.user.can(P.FINANCES_READ) or (user_id is not None and user_id in (row.leader_user_id, row.deputy_user_id))
    found = source.billing_row(db, principal, row.id) if allowed else None
    today = swiss_today()
    data: dict = {"stand": today.isoformat(), "projekt": {"id": str(row.public_id), "nummer": row.number, "titel": title}}
    if found is None:
        data["zahlen"] = {}
        data["hinweis"] = "keine Angaben zur Verrechnung" if allowed else "Nachkalkulation für diese Person nicht freigegeben"
    else:
        data["stunden"] = {
            "soll": _hours(found.budget_minutes) if found.budget_minutes is not None else None,
            "ist_erfasst": _hours(found.minutes_recorded),
            "wartet_auf_freigabe": _hours(found.minutes_waiting),
            "offen_noch_nicht_verrechnet": _hours(found.minutes_open),
            "im_rechnungsentwurf": _hours(found.minutes_in_draft),
            "verrechnet": _hours(found.minutes_billed),
            "nicht_verrechenbar": _hours(found.minutes_not_billable),
        }
        data["zahlen"] = {
            "positionen_offen": int(found.charges_open), "eintraege_unter_rundung": int(found.minutes_zero),
            "minuten_erfasst": int(found.minutes_recorded), "minuten_offen": int(found.minutes_open),
            "minuten_wartet_auf_freigabe": int(found.minutes_waiting), "minuten_im_entwurf": int(found.minutes_in_draft),
            "minuten_verrechnet": int(found.minutes_billed),
        }
        if (principal.area_denial("finance") is None and principal.user.can(P.FINANCES_READ)
                and principal.user.has_feature("invoicing", write=False)):
            data["betraege"] = {
                "zeit_offen": _amount(masker, int(found.open_time_rappen), "CHF"),
                "positionen_offen": _amount(masker, int(found.charges_open_rappen), "CHF"),
                "offen_gesamt": _amount(masker, int(found.open_time_rappen) + int(found.charges_open_rappen), "CHF"),
                "im_rechnungsentwurf": _amount(masker, int(found.in_draft_rappen), "CHF"),
                "verrechnet": _amount(masker, int(found.billed_rappen), "CHF"),
            }
            if int(found.billed_retained_rappen or 0):
                # E13: Rechnungen nach Ablauf der Aufbewahrungsfrist gelöscht - Betrag aus der Verrechnung
                data["betraege"]["davon_aus_geloeschten_rechnungen"] = _amount(masker, int(found.billed_retained_rappen), "CHF")
                data["betraege"]["hinweis_geloescht"] = ("Einzelne Rechnungen sind nach Ablauf der Aufbewahrungsfrist gelöscht "
                                                         "und nicht mehr vorhanden; ihr verrechneter Betrag ist enthalten")
        data["hinweis"] = "Stunden gerundet je Eintrag wie in der Rechnung; ohne interne Kostensätze"
    data["quelle"] = source_ref(title, row.start_date, _path(row.public_id))
    return Output(data=data, area="projects", items=[("projects", row.public_id)])
