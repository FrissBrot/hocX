"""Werkzeug «Suche über alles» (hocX 1.20, Analyse S1; nur Kanal assistant).

Ein Aufruf sucht in allen Bereichen, die die Person für Datenfragen erreicht: Protokolle (Volltext mit Wortstamm und
Synonymen der Organisation), Pendenzen, Termine (Titel), Dateitexte und Listennamen. Jeder Teil läuft über das
Werkzeug des Bereichs selbst (gleiche Rechte, Leseregeln, Stufe und ANON); ein Bereich ohne Recht oder Freigabe fällt
still weg (kein Orakel). hocX ruft das Werkzeug auch selbst als Zweitversuch auf, bevor «nichts gefunden» kommt
(``assistant/data_service.py``).

Die Teilaufrufe laufen innerhalb dieses einen Aufrufs: sie zählen als ein Aufruf gegen die Grenzen und erscheinen als
ein Eintrag im Zugriffsprotokoll (Security-Review 1.20); das Ergebnis geht als Ganzes durch ``policy.emit`` (ANON,
Nachprüfung jedes Objekts je Bereich und Stufe).
"""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, Output, ToolDenied
from app.claude_access.tools.common import SearchText
from app.claude_access.tools.registry import tool
from app.core.permissions import P

# Treffer je Bereich (die Antwort bleibt im Budget einer Stufe M)
PER_AREA = 3
# Schlüssel der Ausgabe je Teilwerkzeug und der Liste darin
_PARTS: tuple[tuple[str, str, str], ...] = (
    ("protokolle", "protocol_search", "treffer"),
    ("pendenzen", "todos_list", "pendenzen"),
    ("termine", "events_list", "termine"),
    ("dateien", "file_text_search", "treffer"),
    ("listen", "lists_search", "listen"),
)
_EARLIEST = date(2000, 1, 1)


class SearchAllInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText


def usable(principal: ToolContext, name: str) -> bool:
    """Darf die Person dieses Teilwerkzeug nutzen (Bereich, Recht bzw. Lesenachweis, Abo-Funktion)?"""
    from app.claude_access.context import READ_PROOF_PERMISSIONS
    from app.claude_access.tools.registry import load_all

    spec = load_all().get(name)
    if spec is None or not spec.offered_to(principal.channel):
        return False
    if spec.area is not None and principal.area_denial(spec.area) is not None:
        return False
    if any(not principal.user.has_feature(code, write=False) for code in spec.features):
        return False
    if spec.permission is not None:
        if spec.permission.value in READ_PROOF_PERMISSIONS:
            return spec.permission.value in principal.read_proofs
        return principal.user.can(spec.permission)
    return True


def _arguments(name: str, query: str) -> dict:
    if name == "events_list":
        # Alle Termine (vergangene und kommende), neueste zuerst
        return {"query": query, "date_from": _EARLIEST.isoformat(), "order": "newest", "limit": PER_AREA}
    return {"query": query, "limit": PER_AREA}


@tool(
    name="search_all", group="search", channels=("assistant",), title="hocX: Suche über alles", area="todos",
    permission=P.MEETINGS_READ, input_model=SearchAllInput,
    description=(
        "Sucht ein Thema in allen erreichbaren Bereichen auf einmal: Protokolle (Volltext, Wortstamm, Synonyme), "
        "Pendenzen, Termine (Titel, auch vergangene), Dateitexte und Listennamen - je höchstens drei Treffer mit Quelle. "
        "gesucht_in nennt die durchsuchten Bereiche."
    ),
    assistant_description=(
        "Ein Thema überall suchen («Finde alles zum Thema Samichlaus», «Wo steht etwas über die Homepage?») oder wenn "
        "unklar ist, in welchem Bereich etwas steht: query mit 1 bis 3 Stichwörtern. Danach mit dem Werkzeug des Bereichs "
        "genauer lesen (protocol_get, event_get, file_get_text, list_get)."
    ),
)
def search_all(db, principal: ToolContext, args: SearchAllInput) -> Output:
    from app.claude_access.tools.registry import load_all

    specs = load_all()
    data: dict = {"suche": args.query, "gesucht_in": [], "treffer": {}}
    items: list = []
    for key, name, list_key in _PARTS:
        if not usable(principal, name):
            continue
        spec = specs[name]
        try:
            part = spec.handler(db, principal, spec.input_model.model_validate(_arguments(name, args.query)))
        except (NotFound, ToolDenied, ValueError):
            # Bereich ohne Treffer oder gesperrt: still weglassen (gleiche Antwort wie «nichts gefunden»)
            continue
        data["gesucht_in"].append(key)
        rows = list((part.data or {}).get(list_key) or [])[:PER_AREA]
        if name == "lists_search" and (part.data or {}).get("hinweis"):
            # lists_search liefert ohne passenden Namen alle Listen - das ist kein Treffer
            rows = []
        if rows:
            data["treffer"][key] = rows
        if rows:
            # Teilwerkzeuge liefern mit limit=PER_AREA genau die gezeigten Objekte
            items += list(part.items)
    data["zahlen"] = {"bereiche_mit_treffern": len(data["treffer"])}
    return Output(data=data, area="todos", items=list(dict.fromkeys(items)))
