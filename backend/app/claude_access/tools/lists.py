"""Werkzeuge «Listen» (hocX 1.17, Paket W): Listen finden und seitenweise lesen - nur im Kanal
``assistant``.

Leserecht wie die App (``meetings.edit``, nur als Lesenachweis, siehe ``sources/lists.py``). Der
Claude-Connector bekommt die Werkzeuge nicht: seine Rechte-Allowlist kennt ``meetings.edit`` nicht,
und Listen sind kein Bereich der Verbindung.

Ausgabe strukturiert: jede Zelle trägt ihren Typ (``person``, ``termin``, ``zahl`` mit ``einheit``
und ``betrag``, ``datum``, ``auswahl``, ``ja_nein``, ``text``), damit die Pseudonymisierung (Paket ANON)
Personen, Beträge und Kennnummern als Felder erkennt.
"""
from __future__ import annotations

import dataclasses
import re
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import resolve_query, terms, variant_groups
from app.claude_access.sources import lists as source
from app.claude_access import source_anchor
from app.claude_access.tools.common import Cursor, Limit, SearchText, masked, next_cursor, offset_of, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P

TEXT_CELL_MAX = 200
_CURRENCY = re.compile(r"^(chf|fr\.?|sfr\.?|eur|€|\$|usd)$", re.IGNORECASE)


class ListsSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    cursor: Cursor | None = None
    limit: Limit = 15


@tool(
    name="lists_search", group="lists", channels=("assistant",), title="hocX: Listen finden", area="protocols",
    permission=P.MEETINGS_EDIT, input_model=ListsSearchInput,
    description=(
        "Findet die aktiven Listen der Organisation (z. B. Material, Ämtli, Gruppen): ID, Name, Anzahl Einträge. "
        "query sucht im Namen (jedes Wort, auch Wortstamm und Synonyme). Den Inhalt liefert list_get."
    ),
    assistant_description=(
        "Listen der Organisation finden (z. B. Material, Ämtli, Mitglieder, Gruppen): ID, Name, Anzahl Einträge. Für "
        "Fragen, deren Antwort in einer Tabelle steht: Material und Kosten, Ämtli, Zuständigkeiten, Gruppen, "
        "Mitglieder. Ohne query alle Listen («Welche Listen gibt es?»). Danach list_get. Beispiel: «Wer ist für die "
        "Funkgeräte verantwortlich?» -> lists_search, dann list_get der Materialliste."
    ),
)
def lists_search(db, principal: ToolContext, args: ListsSearchInput) -> Output:
    offset = offset_of(args.cursor)
    query = resolve_query(db, principal, "protocols", args.query) if args.query else None
    # 1.19 (QW8): jedes Wort mit Wortstamm und Synonymen im Namen («Sponsoren» findet «Sponsoring»)
    words = terms(query) if query else []
    variants = variant_groups(db, principal, words, args.query, "protocols") if words else {}
    rows = source.search(db, principal, query, offset=offset, limit=args.limit,
                         words=[variants.get(word, [word]) for word in words] or None)
    hint = None
    if query and not rows and offset == 0:
        # 1.19 (echter Lauf 25.12.): das Modell sucht oft nach dem Inhalt («Funkgeräte»), query trifft aber nur
        # Listennamen - dann alle Listen (dieselbe Sicht wie ohne query) mit Hinweis statt einer leeren Antwort
        rows = source.search(db, principal, None, offset=0, limit=args.limit, words=None)
        hint = ("Kein Listenname passt zur Suche (query sucht nur im Namen der Liste). Hier alle Listen: wähle die passende "
                "(z. B. Material, Ämtli, Mitglieder) und lies den Inhalt mit list_get.") if rows else None
    counts = source.entry_counts(db, [row.id for row in rows])
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    items = [{"id": str(row.public_id), "name": masked(masker, row.name), "eintraege": counts.get(row.id, 0),
              "quelle": source_ref(masked(masker, row.name), None, f"/lists?open={row.public_id}")} for row in rows]
    data = {"listen": items, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if hint:
        data["hinweis"] = hint
    return Output(data=data, area="protocols")


class ListGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: uuid.UUID
    # 1.19: nur Einträge, deren Textzellen alle Wörter enthalten (lange Listen sprengten sonst die Antwortlänge)
    query: SearchText | None = None
    # 1.20 (F3): Spaltenfilter (Titel der Spalte, Wert einer Auswahl/ja-nein/Text), nur mir zugeteilte Einträge und die
    # Summe einer Zahlenspalte - hocX filtert und rechnet über alle Einträge, nicht nur die gelieferte Seite
    column: SearchText | None = None
    value: SearchText | None = None
    mine: bool = False
    sum_column: SearchText | None = None
    cursor: Cursor | None = None
    limit: Annotated[int, Field(ge=1, le=50)] = 15


# Höchstens so viele Einträge durchsucht ``list_get`` mit query (Listen einer Organisation sind weit kleiner)
QUERY_SCAN = 500


def _folded(text: str) -> str:
    import unicodedata

    return "".join(char for char in unicodedata.normalize("NFKD", (text or "").casefold()) if not unicodedata.combining(char))


def _entry_text(entry, keys: list[str]) -> str:
    """Gefalteter Text der Textzellen eines Eintrags (nur die übergebenen, also gezeigten Spalten)."""
    return _folded(" ".join(str(((entry.values_json or {}).get(key) or {}).get("text_value") or "") for key in keys))


def _stem(word: str) -> str:
    for ending in ("en", "es", "er", "n", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def _cell(column, value: dict, content: source.ListContent, masker, names: dict[int, str]):
    kind = column.value_type

    def person(pid):
        if pid not in content.person_ids:
            return None
        return masker.label(pid) if masker is not None else names.get(pid)

    if kind == "text":
        text = masked(masker, str(value.get("text_value") or "")) or None
        return {"typ": "text", "wert": text[:TEXT_CELL_MAX] if text else None}
    if kind == "participant":
        return {"typ": "person", "wert": person(value.get("participant_id"))}
    if kind == "participants":
        return {"typ": "personen", "wert": [label for label in (person(pid) for pid in value.get("participant_ids") or []) if label]}
    if kind == "event":
        found = content.event_titles.get(value.get("event_id"))
        return {"typ": "termin", "wert": masked(masker, found[0]) if found else None,
                "datum": found[1].isoformat() if found and found[1] else None}
    if kind == "number":
        unit = str((column.config_json or {}).get("unit") or "").strip() or None
        is_amount = bool(unit and _CURRENCY.match(unit))
        number = value.get("number_value")
        if is_amount and hasattr(masker, "amount"):
            # ANON: Geldbeträge gehen nie an den KI-Anbieter («[Betrag 1]», Rückersetzung in der Antwort)
            return {"typ": "zahl", "wert": masker.amount(number, unit), "einheit": None, "betrag": True}
        return {"typ": "zahl", "wert": number, "einheit": unit, "betrag": is_amount}
    if kind == "date":
        return {"typ": "datum", "wert": value.get("date_value")}
    if kind == "choice":
        labels = {option.get("id"): option.get("label") for option in ((column.config_json or {}).get("options") or [])
                  if isinstance(option, dict)}
        label = labels.get(value.get("option_id"))
        return {"typ": "auswahl", "wert": masked(masker, str(label)) if label else None}
    if kind == "boolean":
        return {"typ": "ja_nein", "wert": value.get("bool_value") is True}
    return None


@tool(
    name="list_get", group="lists", channels=("assistant",), title="hocX: Liste lesen", area="protocols",
    permission=P.MEETINGS_EDIT, input_model=ListGetInput,
    description=(
        "Liefert eine Liste seitenweise: Spalten (ID, Titel, Typ) und Einträge mit typisierten Werten (Personen als "
        "«Person 1», Zahlen mit Einheit). Spalten mit Kontaktangaben oder vertraulichen Personenangaben fehlen immer. "
        "Mit cursor weiterblättern; eintraege_gesamt nennt die Gesamtzahl (von hocX gezählt)."
    ),
    assistant_description=(
        "Inhalt einer Liste (list_id aus lists_search): Spalten und Einträge. Die Anzahl Einträge zählt hocX "
        "(Zahlenblock, z. B. {z1.eintraege}); nie selbst Zeilen zählen. Nach einem bestimmten Eintrag fragen "
        "(«Wer ist für die Funkgeräte verantwortlich?») -> query mit 1 bis 2 Wörtern (nur Einträge mit diesen Wörtern). "
        "Nach Spaltenwert filtern («Welches Material ist kaputt?») -> column=<Spaltentitel>, value=<Wert> (Auswahl, ja/nein, "
        "Text); «Welche Einträge sind mir zugeteilt?» -> mine=true; «Wie viele Zelte haben wir?» bei einer Zahlenspalte -> "
        "sum_column=<Spaltentitel> (zahlen.summe). Treffer zählt hocX (zahlen.treffer)."
    ),
)
def list_get(db, principal: ToolContext, args: ListGetInput) -> Output:
    offset = offset_of(args.cursor)
    matches: int | None = None
    if args.column or args.mine or args.sum_column:
        return _list_filtered(db, principal, args, offset)
    if args.query:
        # Platzhalter auflösen bzw. Klarnamen ablehnen wie lists_search; gesucht wird lokal in den Textzellen der
        # erlaubten Spalten (dieselben, die ausgegeben werden)
        words = [_stem(_folded(word)) for word in terms(resolve_query(db, principal, "protocols", args.query))]
        content = source.get(db, principal, args.list_id, offset=0, limit=QUERY_SCAN)
        text_keys = [column.key for column in content.columns if column.value_type == "text"]
        found = [entry for entry in content.entries
                 if all(word in _entry_text(entry, text_keys) for word in words)]
        matches = len(found)
        content = dataclasses.replace(content, entries=found[offset:offset + args.limit])
    else:
        content = source.get(db, principal, args.list_id, offset=offset, limit=args.limit)
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    names = source.person_names(db, principal, content.person_ids) if masker is None else {}
    columns = [{"id": str(column.public_id), "titel": masked(masker, column.title), "typ": column.value_type} for column in content.columns]
    entries = [
        {"id": str(entry.public_id),
         "werte": {str(column.public_id): _cell(column, (entry.values_json or {}).get(column.key) or {}, content, masker, names)
                   for column in content.columns}}
        for entry in content.entries
    ]
    name = masked(masker, content.definition.name)
    # Quelle (Quellen-Chip des Assistenten, sonst gälte jede Antwort aus einer Liste als «ohne Quelle») und
    # Zahlenblock (Anzahl Einträge von hocX gezählt, Platzhalter ``{z1.eintraege}``)
    # Fundstelle (1.19): Textzellen der gelieferten Einträge im Rohtext (Personen, Beträge nie)
    text_columns = [column for column in content.columns if column.value_type == "text"]
    cells = [source_anchor.candidate(str(((entry.values_json or {}).get(column.key) or {}).get("text_value") or ""), entry=entry.public_id)
             for entry in content.entries for column in text_columns]
    data = {"liste": {"id": str(content.definition.public_id), "name": name,
                      "quelle": source_anchor.attach(source_ref(name, None, f"/lists?open={content.definition.public_id}"),
                                                     principal, cells, kind="list")},
            # Zahlen vor den Einträgen: ``emit`` kürzt lange Listen am Ende, die Anzahl darf nicht wegfallen
            "spalten": columns, "spalten_ausgelassen": content.hidden_columns,
            "eintraege_gesamt": content.entry_count, "zahlen": {"eintraege": content.entry_count},
            "next_cursor": next_cursor(offset, args.limit, len(entries)), "eintraege": entries}
    # 1.20 (Konzept §14.6): aus welcher Datei die Liste übernommen wurde - nur eine Datei, die der Assistent lesen darf
    origin = source.source_file(db, principal, content.definition)
    if origin is not None:
        data["uebernommen_aus_datei"] = {**origin, "name": masked(masker, origin["name"])}
    if matches is not None:
        data["treffer_suche"] = matches
        if not matches:
            data["hinweis"] = "Kein Eintrag enthält alle Suchwörter; ohne query liefert list_get alle Einträge."
    return Output(data=data, area="protocols")


def _column_named(columns, wanted: str | None):
    if not wanted:
        return None
    folded = _folded(wanted).strip()
    exact = [column for column in columns if _folded(column.title or "").strip() == folded]
    if exact:
        return exact[0]
    partial = [column for column in columns if folded and folded in _folded(column.title or "")]
    return partial[0] if len(partial) == 1 else None


def _cell_matches(column, value: dict, wanted: str) -> bool:
    folded = _folded(wanted).strip()
    kind = column.value_type
    if kind == "choice":
        labels = {option.get("id"): option.get("label") for option in ((column.config_json or {}).get("options") or [])
                  if isinstance(option, dict)}
        return _folded(str(labels.get(value.get("option_id")) or "")).strip() == folded
    if kind == "boolean":
        yes = folded in ("ja", "yes", "oui", "si", "sì", "true", "1", "x")
        return (value.get("bool_value") is True) == yes
    if kind == "text":
        return folded in _folded(str(value.get("text_value") or ""))
    if kind == "number":
        try:
            return float(value.get("number_value")) == float(folded.replace(",", "."))
        except (TypeError, ValueError):
            return False
    if kind == "date":
        return str(value.get("date_value") or "") == folded
    return False


def _is_mine(columns, values: dict, me: int) -> bool:
    for column in columns:
        cell = values.get(column.key) or {}
        if column.value_type == "participant" and cell.get("participant_id") == me:
            return True
        if column.value_type == "participants" and me in (cell.get("participant_ids") or []):
            return True
    return False


def _list_filtered(db, principal: ToolContext, args: ListGetInput, offset: int) -> Output:
    """Spaltenfilter, «mir zugeteilt» und Spaltensumme (1.20, F3) über bis zu ``QUERY_SCAN`` Einträge."""
    content = source.get(db, principal, args.list_id, offset=0, limit=QUERY_SCAN)
    notes: list[str] = []
    sum_unit: str | None = None
    found = list(content.entries)
    if args.query:
        words = [_stem(_folded(word)) for word in terms(resolve_query(db, principal, "protocols", args.query))]
        text_keys = [column.key for column in content.columns if column.value_type == "text"]
        found = [entry for entry in found if all(word in _entry_text(entry, text_keys) for word in words)]
    # Security-Review 1.20: Spaltentitel und Wert wie query über ``resolve_query`` (Platzhalter aufgelöst, Klarnamen treffen
    # nie) - sonst bestätigte die Trefferzahl einen geratenen Namen. Unbekannte Spalte = keine Treffer (kein Orakel),
    # Geldbeträge nie als Gleichheitsfilter (der Betrag ginge sonst über die Trefferzahl hinaus)
    if args.column:
        column = _column_named(content.columns, resolve_query(db, principal, "protocols", args.column))
        value = resolve_query(db, principal, "protocols", args.value) if args.value else None
        unit = str(((column.config_json or {}) if column is not None else {}).get("unit") or "").strip()
        if column is None or (column.value_type == "number" and unit and _CURRENCY.match(unit)):
            found = []
        elif value:
            found = [entry for entry in found if _cell_matches(column, (entry.values_json or {}).get(column.key) or {}, value)]
    if args.mine:
        me = principal.user.user_id
        found = [entry for entry in found if _is_mine(content.columns, entry.values_json or {}, me)]
    numbers: dict = {"eintraege": content.entry_count, "treffer": len(found)}
    if args.sum_column:
        column = _column_named(content.columns, resolve_query(db, principal, "protocols", args.sum_column))
        if column is None or column.value_type != "number":
            notes.append("Keine Summe gerechnet (nur für Zahlenspalten aus spalten).")
        else:
            unit = str((column.config_json or {}).get("unit") or "").strip()
            if unit and _CURRENCY.match(unit):
                # Geldbeträge rechnet die Liste nicht für den Anbieter (ANON: Beträge nie als Zahl)
                notes.append("Summen von Geldbeträgen nennt der Assistent nicht; siehe die Liste in hocX.")
            else:
                total = 0.0
                for entry in found:
                    raw = ((entry.values_json or {}).get(column.key) or {}).get("number_value")
                    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                        total += float(raw)
                numbers["summe"] = int(total) if total.is_integer() else round(total, 2)
                sum_unit = unit or None
    page = dataclasses.replace(content, entries=found[offset:offset + args.limit])
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    names = source.person_names(db, principal, page.person_ids) if masker is None else {}
    columns = [{"id": str(column.public_id), "titel": masked(masker, column.title), "typ": column.value_type} for column in page.columns]
    entries = [{"id": str(entry.public_id),
                "werte": {str(column.public_id): _cell(column, (entry.values_json or {}).get(column.key) or {}, page, masker, names)
                          for column in page.columns}} for entry in page.entries]
    name = masked(masker, content.definition.name)
    data = {"liste": {"id": str(content.definition.public_id), "name": name,
                      "quelle": source_ref(name, None, f"/lists?open={content.definition.public_id}")},
            "spalten": columns, "spalten_ausgelassen": content.hidden_columns, "zahlen": numbers,
            "next_cursor": next_cursor(offset, args.limit, len(entries)), "eintraege": entries}
    if sum_unit:
        data["summe_einheit"] = masked(masker, sum_unit)
    if content.entry_count > QUERY_SCAN:
        notes.append(f"Gefiltert wurden die ersten {QUERY_SCAN} Einträge.")
    if notes:
        data["hinweis"] = " ".join(notes)
    return Output(data=data, area="protocols")
