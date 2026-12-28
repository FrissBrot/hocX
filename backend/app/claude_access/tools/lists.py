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
        "(«Wer ist für die Funkgeräte verantwortlich?») -> query mit 1 bis 2 Wörtern (nur Einträge mit diesen Wörtern)."
    ),
)
def list_get(db, principal: ToolContext, args: ListGetInput) -> Output:
    offset = offset_of(args.cursor)
    matches: int | None = None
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
