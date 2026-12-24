"""Suchtext und Auszüge der Volltext-Werkzeuge (hocX 1.17, Paket W: ``protocol_search``,
``file_text_search``).

- **Suchtext mit Namensmaskierung** (``resolve_query``): Platzhalter dieser Antwort bzw. Frage
  («Person 3») werden zum Namen aufgelöst, damit der Assistent nach einer Person suchen kann, ohne
  ihren Namen zu kennen. Ein Klarname, ein Teil eines bekannten Namens oder eine Kontaktangabe im
  Suchtext wird abgelehnt: sonst
  liesse sich über die Treffer (maskierter Auszug mit «Person 3») ein geratener Name einer Nummer
  zuordnen (Orakel, wie Security-Review 1.8 N2 bei Titeln).
- **Auszug** (``excerpt``): zuerst maskieren, dann schneiden (Security-Review 1.10 M1: kein Name aus
  zwei unmaskierten Teilstücken), Markdown entfernt, rund ``EXCERPT_CHARS`` Zeichen um den ersten
  Treffer.
"""
from __future__ import annotations

import re
import secrets
import unicodedata

from app.claude_access.policy import ToolDenied

EXCERPT_CHARS = 240
MAX_TERMS = 6
QUERY_NAMES_MESSAGE = (
    "Bei Namensmaskierung sind Namen und Kontaktangaben im Suchtext nicht möglich. Personen nur als Platzhalter "
    "(«Person 3») aus einer früheren Antwort nennen."
)
_WORD = re.compile(r"[\w'’-]{2,}", re.UNICODE)
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MD_MARKS = re.compile(r"(\*\*|__|~~|`|^#{1,6}\s+|^\s*[-*+]\s+|^\s*\d+\.\s+|^>\s?)", re.MULTILINE)
_SPACE = re.compile(r"\s+")


def resolve_query(db, ctx, area: str, query: str) -> str:
    """Suchtext für die Datenbank (siehe Modul). Wirft ``ToolDenied("query_names")``."""
    if not ctx.mask_names_for(area):
        return query
    masker = ctx.masker(db)
    normalized = unicodedata.normalize("NFC", query)
    # Platzhalter selbst sind erlaubt (Connector «Person 3», Assistent «[Person 3]», «[Ort 2]» …)
    probe = masker.without_placeholders(normalized)
    flagged = masker.mask_unnumbered(probe) != probe or any(
        # Auch Teile von Namen («Mül» trifft «Müller») ab drei Zeichen - ausser den Platzhaltern selbst
        len(word) >= 3 and masker.is_name_fragment(word) for word in _WORD.findall(probe)
    )
    if flagged:
        if ctx.channel == "assistant":
            # Kein Orakel gegenüber dem KI-Anbieter (ANON): eine Ablehnung bestätigte einen geratenen
            # Namen. Stattdessen ein Suchwort, das nie trifft - wie «keine Treffer».
            return secrets.token_hex(12)
        raise ToolDenied("query_names", QUERY_NAMES_MESSAGE)
    return masker.resolve_argument(normalized)


def terms(query: str) -> list[str]:
    """Wörter des Suchtexts (alle müssen vorkommen), höchstens ``MAX_TERMS``."""
    seen: list[str] = []
    for word in _WORD.findall(query or ""):
        if word.lower() not in (item.lower() for item in seen):
            seen.append(word)
    return seen[:MAX_TERMS]


# Wörter, die in Protokoll- und Dateitexten selten wörtlich stehen («Was wurde beschlossen?») - die
# Ausweichsuche (``relaxed``) sucht sie nie allein
_WEAK_TERMS = frozenset({
    "beschluss", "beschlüsse", "beschluesse", "beschlossen", "entschieden", "entscheid", "protokoll", "protokolle",
    "sitzung", "sitzungen", "decision", "decisions", "decided", "décision", "décidé", "decisione", "deciso", "wurde",
    "wurden", "werden", "laut", "steht", "stehen", "about", "what", "dans", "nella", "della", "pour",
})
RELAXED_TRIES = 3
RELAXED_HINT = ("Keine Fundstelle mit allen Wörtern der Suche; geliefert sind Treffer für ein einzelnes Wort daraus "
                "(prüfe, ob sie zur Frage passen).")


def relaxed(search, words: list[str], visible_query: str, *, offset: int):
    """Ausweichsuche (1.18): findet die Suche mit allen Wörtern nichts, sucht hocX einzeln nach den
    aussagekräftigsten Wörtern (längste zuerst, höchstens ``RELAXED_TRIES``) - das Modell muss nicht
    raten, welche Wörter wörtlich im Protokoll stehen. Nur Wörter, die das Modell selbst geschrieben hat
    (nie Teile eines aufgelösten Platzhalters, sonst verriete der Treffer etwas über den Namen).
    Liefert (Treffer, ausgewichen)."""
    hits = search(words)
    if hits or offset or len(words) < 2:
        return hits, False
    visible = {word.casefold() for word in terms(visible_query)}
    candidates = sorted((word for word in words if word.casefold() in visible and len(word) >= 4
                         and word.casefold() not in _WEAK_TERMS and not word.isdigit()), key=len, reverse=True)
    for word in candidates[:RELAXED_TRIES]:
        hits = search([word])
        if hits:
            return hits, True
    return hits, False


def plain(text: str | None) -> str:
    """Markdown grob entfernen, Leerraum zusammenziehen."""
    value = _MD_LINK.sub(r"\1", text or "")
    value = _MD_MARKS.sub("", value)
    return _SPACE.sub(" ", value).strip()


def _fold(value: str) -> str:
    # Je Zeichen genau ein Zeichen (Positionen bleiben gleich): ä -> a, É -> e
    return "".join((unicodedata.normalize("NFKD", char)[:1] or char).lower() for char in value)


def excerpt(text: str | None, words: list[str], *, masker=None, width: int = EXCERPT_CHARS) -> str:
    """Auszug um den ersten Treffer eines der ``words`` (sonst der Anfang)."""
    body = plain(text)
    if masker is not None:
        body = masker.mask(body)
    if len(body) <= width:
        return body
    folded = _fold(body)
    positions = [folded.find(_fold(word)) for word in words if word]
    hits = [position for position in positions if position >= 0]
    center = min(hits) if hits else 0
    start = max(0, min(center - width // 3, len(body) - width))
    end = start + width
    return ("… " if start > 0 else "") + body[start:end].strip() + (" …" if end < len(body) else "")


# ── Wortstämme und Synonyme (1.19, QW8) ─────────────────────────────────────
# Die Volltext-Werkzeuge suchen jedes Wort als Teilwort. Damit «Sponsoren» auch «Sponsoring» und «Mietvertrag»
# auch «Pachtvertrag» findet, erweitert hocX jedes Wort, das das Modell selbst geschrieben hat, um seinen Wortstamm
# und um Synonyme aus dem Grundstock der App-Suche (``services/search_synonyms``) und der eigenen Liste der
# Organisation (Einstellungen › Suche). Ein Wort trifft, wenn eine seiner Schreibweisen vorkommt; alle Wörter
# müssen weiterhin treffen. Nie erweitert werden Teile eines aufgelösten Platzhalters (Namen): sonst verriete ein
# unscharfer Treffer etwas über den Namen (wie ``relaxed``).
MAX_VARIANTS = 6
# Kürzere Schreibweisen träfen als Teilwort fast alles («Rad» in «gerade»)
MIN_VARIANT_CHARS = 4
_SUFFIXES = ("ungen", "ingen", "ings", "ing", "ern", "en", "er", "es", "e", "n", "s")


def stem(word: str) -> str | None:
    """Einfacher Wortstamm (Endungen abschneiden, mindestens ``MIN_VARIANT_CHARS`` Zeichen) - als Teilwort
    gesucht trifft er alle Formen («sponsoren», «sponsoring» -> «sponsor»). None, wenn nichts abfällt."""
    folded = _fold(word)
    if len(folded) <= MIN_VARIANT_CHARS or not folded.isalpha():
        return None
    for suffix in _SUFFIXES:
        if folded.endswith(suffix) and len(folded) - len(suffix) >= MIN_VARIANT_CHARS:
            return folded[: -len(suffix)]
    return None


def _synonym_hits(db, ctx, words: list[str]) -> dict[str, list[str]]:
    """Synonyme je (gefaltetem) Wort: Grundstock unscharf (fest, klein, ``search_synonyms.expand``), die eigene Liste
    der Organisation nur exakt (Mengenvergleich, kein Levenshtein über eine präparierbare Liste - Security-Review F1)."""
    from app.services import search_synonyms

    result: dict[str, list[str]] = {word: [hit.term for hit in hits]
                                    for word, hits in search_synonyms.expand(words, search_synonyms.builtin_groups()).items()}
    for group in search_synonyms.tenant_groups(db, ctx.tenant_id):
        members = set(group)
        for word in words:
            if word in members:
                result.setdefault(word, []).extend(term for term in group if term != word)
    return result


def _name_like(masker, value: str) -> bool:
    """Schreibweise trifft einen bekannten Namen (Teil davon, ganzer Name darin oder maskierbar)."""
    return masker.is_name_fragment(value) or masker.mask_unnumbered(value) != value or any(
        len(part) >= 3 and masker.is_name_fragment(part) for part in _WORD.findall(value))


def variant_groups(db, ctx, words: list[str], visible_query: str | None, area: str) -> dict[str, list[str]]:
    """Je Suchwort seine Schreibweisen (das Wort selbst zuerst, dann Wortstamm und Synonyme, höchstens
    ``MAX_VARIANTS``). Nur Wörter aus ``visible_query`` (was das Modell geschrieben hat) werden erweitert. Mit
    Namensmaskierung fällt jede Schreibweise weg, die einen bekannten Namen treffen könnte (Security-Review: sonst
    machte «Müllers» -> Stamm «muller» aus einem abgelehnten Namen eine Suche nach ihm - Orakel)."""
    visible = {word.casefold() for word in terms(visible_query or "")}
    candidates = [word for word in words if word.casefold() in visible and len(word) >= MIN_VARIANT_CHARS and not word.isdigit()]
    masker = ctx.masker(db) if candidates and ctx.mask_names_for(area) else None
    folded = {word: _fold(word) for word in candidates}
    roots = {word: stem(word) for word in candidates}
    lookups = sorted({*folded.values(), *(root for root in roots.values() if root)})
    synonyms = _synonym_hits(db, ctx, lookups) if lookups else {}
    result: dict[str, list[str]] = {}
    for word in words:
        options = [word]
        if word in folded:
            root = roots[word]
            extra = ([root] if root else []) + synonyms.get(folded[word], []) + (synonyms.get(root, []) if root else [])
            for option in extra:
                if len(options) >= MAX_VARIANTS:
                    break
                if not option or len(option) < MIN_VARIANT_CHARS or any(_fold(option) == _fold(seen) for seen in options):
                    continue
                if masker is not None and _name_like(masker, option):
                    continue
                options.append(option)
        result[word] = options
    return result
