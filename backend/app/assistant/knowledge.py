"""Wissen des Assistenten A1: Doku-Suche, Hilfe-Landkarte, Berechtigungserklärung.

Alles hier ist Produktwissen (eigene Benutzerdoku und eigenes Register, im Build ausgeliefert),
keine Organisationsdaten. Die einzige Ausnahme sind die Namen der Admins in der
Berechtigungs-Karte: die füllt hocX selbst in die Antwort an den Browser (``helpers``), sie gehen nie
an das Modell (PRUEFUNG Abweichung 9, Entscheid 10.12.).

- ``docs_search``: lokale Volltextsuche (BM25 über Wortstämme) über die deutschen
  Benutzerseiten (help_docs.generated.json). Embeddings bei Infomaniak sind entschieden, aber in
  A1 bewusst noch nicht verdrahtet (keine zusätzliche Übertragung); die Frage wird vom
  Einordnungsschritt in deutsche Suchbegriffe übersetzt.
- ``ui_locate``: filtert zuerst nach Rechten und Features der Person (wie die Navigation), dann
  Suche in Titel, Kurztext und Suchbegriffen. Gesperrte Treffer kommen getrennt mit Grund.
- ``explain_access``: warum ein Ziel fehlt (Recht oder Abo-Funktion), nur Schlüssel.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser

_HERE = Path(__file__).resolve().parent
_STOP = frozenset(
    "der die das und oder ein eine einen einem einer eines ist sind wie wo was wer wann warum kann ich du man mit "
    "von zu im in am an auf für fur bei aus den dem des nicht nur auch noch als so es sie er wir ihr mein meine "
    "the a an and or is are how where what who when why can i you to of in on for with my".split()
)
LOCALES = ("de", "en", "fr", "it")


def _fold(text: str) -> str:
    text = text.lower().replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    return "".join(char for char in text if not unicodedata.combining(char))


def stems(text: str) -> list[str]:
    """Kleingeschrieben, ohne Akzente, ohne Füllwörter, auf 6 Zeichen gekürzt (grober Stamm:
    «Pendenzen»/«Pendenz», «erstellen»/«erstellt»)."""
    words = re.findall(r"[a-z0-9]+", _fold(text))
    return [word[:6] for word in words if len(word) > 1 and word not in _STOP]


# ── Synonyme (Suchbegriffe je Thema) ────────────────────────────────────────
# Wer «Schriftfarbe grau» fragt, meint in der Doku «Text» im Corporate Design (Brand Studio); wer von der
# «JublaDB» spricht, meint die hitobito-Anbindung. Jede Gruppe: ``triggers`` (Teilwörter der gefalteten Frage,
# so greifen auch Zusammensetzungen wie «Schriftfarbe») -> ``terms`` (zusätzliche Suchbegriffe, halbes Gewicht).
# ``domain``: Das Thema gehört eindeutig zu hocX; die Einordnung darf solche Fragen nie als fachfremd ablehnen.


@dataclass(frozen=True)
class SynonymGroup:
    name: str
    triggers: tuple[str, ...]
    terms: str
    domain: bool = False


SYNONYM_GROUPS: tuple[SynonymGroup, ...] = (
    SynonymGroup(
        "farbe", ("farbe", "farben", "grau", "schwarz", "kontrast", "gedampft", "nebentext", "ausgegraut", "blass", "color", "couleur"),
        "farbe farben text textfarbe schriftfarbe gedämpft nebentext erscheinungsbild corporate design brand studio profil"),
    SynonymGroup(
        "schrift", ("schrift", "font", "typo", "police"),
        "schrift schriften schriftart erscheinungsbild corporate design brand studio"),
    SynonymGroup(
        "export", ("export", "ausdruck", "drucken", "pdf", "herunterladen", "download"),
        "pdf export ausdruck drucken herunterladen"),
    SynonymGroup(
        "erscheinungsbild", ("erscheinungsbild", "corporate", "branding", "brand", "aussehen", "gestaltung", "layout", "design"),
        "erscheinungsbild corporate design brand studio gestaltung vorlage"),
    SynonymGroup(
        "status", ("status", "phase", "zustand", "stufe", "nachbearbeitung"),
        "status vorbereitung sitzung nachbearbeitung abgeschlossen protokoll"),
    SynonymGroup(
        "upload", ("hochlad", "hochgelad", "upload", "ablegen", "einspielen"),
        "datei dateien dokument hochladen upload virenprüfung warteschlange tags"),
    SynonymGroup(
        "pendenz", ("pendenz", "todo", "aufgabe", "pendenzen"),
        "pendenz pendenzen todo aufgabe neue pendenz erstellen anlegen"),
    SynonymGroup(
        "termin", ("verschieb", "terminverschiebung", "umplan", ),
        "termin termine startdatum enddatum bearbeiten ändern automatisch gespeichert anlegen"),
    SynonymGroup(
        "hitobito", ("hitobito", "jubladb", "jubla", "midata", "cevidb", "cevi", "mitgliederdatenbank", "pfadi", "scout", "verbandsdatenbank"),
        "hitobito midata jubla cevi mitgliederdatenbank externe quellen verbinden quelle hinzufügen api schlüssel mitglieder abgleich",
        True),
)


def synonym_groups(text: str) -> list[SynonymGroup]:
    """Gruppen, deren Auslöser in der Frage vorkommen (als Teilwort, ohne Akzente, ohne Gross-/Kleinschreibung)."""
    folded = re.sub(r"[^a-z0-9]+", " ", _fold(text))
    return [group for group in SYNONYM_GROUPS if any(trigger in folded for trigger in group.triggers)]


def expand_terms(text: str) -> list[str]:
    """Zusätzliche Suchstämme aus den Synonymgruppen (ohne die Stämme der Frage selbst)."""
    own = set(stems(text))
    extra: list[str] = []
    for group in synonym_groups(text):
        for stem in stems(group.terms):
            if stem not in own and stem not in extra:
                extra.append(stem)
    return extra


def is_domain_question(text: str) -> bool:
    """Frage nennt eindeutig etwas aus hocX (z. B. hitobito-Instanzen): nie als fachfremd ablehnen."""
    return any(group.domain for group in synonym_groups(text))


_ADVICE = re.compile(
    r"(rechtsberatung|steuerberatung|anwalt|rechtlich|juristisch|gesetz|haftung|haftet|steuer|statuten|vereinsrecht|"
    r"obligationenrecht|datenschutzgesetz|\bdsg\b|\bzgb\b|\blegal|lawyer|\btax|liability|avocat|juridique|imp[oô]t|fiscal|avvocato)",
    re.IGNORECASE)


def is_advice_question(text: str) -> bool:
    """Rechts-, Steuer- oder Statutenfrage: nur dann nennt die Absage «keine Rechts- oder Steuerberatung»."""
    return bool(_ADVICE.search(text))


# Bedienungsfrage (1.19, nach dem Modellvergleich 26.12.2026): «Wie lege ich … an?», «Wo schalte ich … ein?», «Comment
# créer …?», «Come creo …?», «How do I …?». Die Einordnung R stufte solche Fragen oft als Datenfrage ein, weil ein Bereich
# (Pendenz, Termin) darin vorkommt. Bewusst eng: Fragewort am Anfang + Tätigkeitsverb + ich/man/wir. Nicht gemeint sind
# Fragen nach vorhandenen Inhalten («Wo war das Sommerlager?», «Wie viele Pendenzen …?», «Wo bin ich eingeteilt?»,
# «Wo treffen wir uns?», «Wo können wir noch Skonto abziehen?»): dort steht kein Verb aus der Liste bzw. «noch».
_HOWTO_DE_VERBS = (
    r"(?:leg|erstell|mach|fug|schalt|verbind|verknupf|find|ander|losch|richt|lad|exportier|importier|stell|trag|erfass|"
    r"aktivier|deaktivier|geb|gib|seh|sieh|bearbeit|verschieb|teil|meld|schliess|offn|kopier|druck|benenn|sortier|filter|"
    r"wechsl|wechsel|setz|entfern|archivier|verwalt|nutz|benutz|verwend|ubertrag|ubernehm|ubernimm|plan|lad|ruf|"
    r"bekomm|erhalt|abonnier|aender)\w*")
_HOWTO_DE_MODAL = r"(?:kann|konn|soll|darf|durf)\w*"
_HOWTO = re.compile(
    r"^\W*(?:"
    r"wie\s+(?:" + _HOWTO_DE_VERBS + r"|" + _HOWTO_DE_MODAL + r"|muss|mussen)\s+(?:ich|man|wir)\b"
    r"|wo\s+(?:" + _HOWTO_DE_VERBS + r"\s+(?:ich|man|wir)|" + _HOWTO_DE_MODAL + r"\s+(?:ich|man))\b"
    r"|(?:comment|ou)\s+(?:est-ce\s+qu\W?\s*(?:je|j|on|nous)\b|(?:je|j|on|nous)\s+(?:peux|peut|pouvons|dois|doit|cree|ajoute|"
    r"modifie|active|connecte|trouve|change|configure|exporte|importe|invite|supprime)\b|puis-je|peut-on|pouvons-nous|dois-je|"
    r"faut-il|(?:creer|ajouter|modifier|supprimer|activer|desactiver|connecter|lier|relier|inviter|exporter|importer|changer|"
    r"configurer|enregistrer|partager|telecharger|mettre|trouver|faire|cloturer|deplacer|imprimer|ouvrir|renommer|archiver|"
    r"definir|regler|saisir|planifier|attribuer|assigner)\b)"
    r"|(?:come|dove)\s+(?:posso|possiamo|devo|dobbiamo|si\s+(?:crea|fa|aggiunge|modifica|attiva|collega|imposta|configura|"
    r"esporta|importa|cambia|elimina|invita)|creo|faccio|aggiungo|modifico|cancello|elimino|attivo|disattivo|collego|invito|"
    r"esporto|importo|cambio|trovo|imposto|configuro|carico|scarico|condivido|sposto|chiudo|apro|stampo|inserisco|assegno|"
    r"registro|creare|fare|aggiungere|modificare|attivare|collegare|trovare|impostare|configurare)\b"
    r"|how\s+(?:do|can|could|should|would|shall)\s+(?:i|we|you|one)\s+\w+|how\s+to\s+\w+"
    r"|where\s+(?:do|can|could|should)\s+(?:i|we|you|one)\s+(?:find|set|change|turn|switch|enable|disable|see|create|add|"
    r"configure|connect|upload|download|export|import|edit|manage|invite|activate)\b"
    r")")


def is_howto_question(text: str) -> bool:
    """«Wie/Wo mache ich …?» in den vier Sprachen: eine Frage zur Bedienung von hocX (Hilfe), nie eine Datenfrage."""
    folded = _fold(text)
    # «noch» fragt nach einem Stand («Wo können wir noch Skonto abziehen?», «Wie kann ich das noch erledigen?»)
    return bool(_HOWTO.search(folded)) and not re.search(r"\b(?:noch|encore|ancora|still)\b", folded)


@dataclass(frozen=True)
class DocHit:
    id: str
    page: str
    anchor: str | None
    page_title: str
    heading: str
    text: str
    score: float


@dataclass(frozen=True)
class _DocIndex:
    sections: tuple[dict, ...]
    terms: tuple[dict[str, int], ...]
    lengths: tuple[int, ...]
    df: dict[str, int]
    avg_len: float


@lru_cache(maxsize=1)
def _doc_index() -> _DocIndex:
    data = json.loads((_HERE / "help_docs.generated.json").read_text(encoding="utf-8"))
    sections = tuple(data["sections"])
    terms: list[dict[str, int]] = []
    df: dict[str, int] = {}
    for section in sections:
        counts: dict[str, int] = {}
        # Überschrift und Seitentitel zählen doppelt (kurze, treffende Wörter)
        for stem in stems(section["text"]) + 2 * stems(f"{section['heading']} {section['page_title']}"):
            counts[stem] = counts.get(stem, 0) + 1
        terms.append(counts)
        for stem in counts:
            df[stem] = df.get(stem, 0) + 1
    lengths = tuple(sum(counts.values()) for counts in terms)
    return _DocIndex(sections, tuple(terms), lengths, df, (sum(lengths) / len(lengths)) if lengths else 1.0)


def docs_search(query: str, *, limit: int = 5) -> list[DocHit]:
    index = _doc_index()
    query_stems = list(dict.fromkeys(stems(query)))
    if not query_stems or not index.sections:
        return []
    # Synonyme zählen halb so viel wie die Wörter der Frage
    weights = {stem: 1.0 for stem in query_stems}
    for stem in expand_terms(query):
        weights.setdefault(stem, 0.5)
    query_stems = list(weights)
    total = len(index.sections)
    k1, b = 1.4, 0.75
    scored: list[tuple[float, int]] = []
    for position, counts in enumerate(index.terms):
        score = 0.0
        for stem in query_stems:
            tf = counts.get(stem, 0)
            if not tf:
                continue
            idf = math.log(1 + (total - index.df[stem] + 0.5) / (index.df[stem] + 0.5))
            score += weights[stem] * idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * index.lengths[position] / index.avg_len))
        if score > 0:
            scored.append((score, position))
    scored.sort(key=lambda item: (-item[0], item[1]))
    hits: list[DocHit] = []
    for score, position in scored[:limit]:
        section = index.sections[position]
        hits.append(DocHit(id=f"d{position}", page=section["page"], anchor=section.get("anchor"), page_title=section["page_title"],
                           heading=section["heading"], text=section["text"], score=round(score, 3)))
    return hits


# ── Hilfe-Landkarte ─────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def help_entries() -> dict[str, dict]:
    data = json.loads((_HERE / "help_map.generated.json").read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in data["entries"]}


def denial(user: CurrentUser, entry: dict) -> str | None:
    """Warum ``entry`` für die Person nicht erreichbar ist (None = erreichbar). Dieselben Regeln
    wie die Navigation: Abo-Funktion, dann Recht. Nie Rollen."""
    feature = entry.get("feature")
    if feature and not user.has_feature(feature, write=False):
        return "feature_not_booked"
    permission = entry.get("permission")
    if permission and not user.can(P(permission)):
        return "permission_missing"
    return None


def _locale(locale: str) -> str:
    return locale if locale in LOCALES else "de"


def target(entry: dict, locale: str) -> dict:
    """Ziel für den Browser (Titel und Kurztext in der Sprache der Person)."""
    lang = _locale(locale)
    return {
        "id": entry["id"], "kind": entry["kind"], "route": entry["route"], "title": entry["title"].get(lang) or entry["title"]["de"],
        "hint": entry["hint"].get(lang) or entry["hint"]["de"],
        "docs": {"page": entry["docs"]["page"], "anchor": entry["docs"].get("anchor"), "title": entry["docs"].get("title")},
    }


@dataclass(frozen=True)
class Located:
    allowed: list[dict]
    # (Eintrag, Grund) für Treffer, die die Person nicht erreicht (Berechtigungs-Karte)
    blocked: list[tuple[dict, str]]


def ui_locate(user: CurrentUser, query: str, locale: str, *, limit: int = 5) -> Located:
    lang = _locale(locale)
    query_stems = set(stems(query)) | set(expand_terms(query))
    if not query_stems:
        return Located([], [])
    scored: list[tuple[float, str]] = []
    for entry_id, entry in help_entries().items():
        words = f"{entry['title'].get(lang, '')} {entry['keywords'].get(lang, '')} {entry['keywords'].get('de', '')} {entry['title'].get('de', '')}"
        hint = f"{entry['hint'].get(lang, '')}"
        score = 2 * len(query_stems & set(stems(words))) + len(query_stems & set(stems(hint)))
        if score:
            # Aktionen leicht bevorzugen («Wie lege ich … an» trifft den Knopf, nicht nur die Seite)
            scored.append((score + (0.5 if entry["kind"] == "action" else 0), entry_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    allowed: list[dict] = []
    blocked: list[tuple[dict, str]] = []
    for _, entry_id in scored:
        entry = help_entries()[entry_id]
        reason = denial(user, entry)
        if reason is None and len(allowed) < limit:
            allowed.append(entry)
        elif reason is not None and len(blocked) < 3:
            blocked.append((entry, reason))
    return Located(allowed, blocked)


def explain_access(user: CurrentUser, entry: dict) -> dict | None:
    """Erklärung für die Berechtigungs-Karte (nur Schlüssel; None = erreichbar)."""
    reason = denial(user, entry)
    if reason is None:
        return None
    return {"reason": reason, "permission": entry.get("permission") if reason == "permission_missing" else None,
            "feature": entry.get("feature") if reason == "feature_not_booked" else None}


def helpers(db: Session, user: CurrentUser, *, limit: int = 3) -> list[str]:
    """Namen der Admins der eigenen Organisation (aktiv, mit Login) für «Wer helfen kann».
    Geht nur an den Browser, nie an das Modell."""
    from app.models import AppUser, TenantRole, UserRole

    rows = db.execute(
        select(AppUser.display_name)
        .join(UserRole, (UserRole.user_id == AppUser.id) & (UserRole.tenant_id == AppUser.tenant_id))
        .join(TenantRole, TenantRole.id == UserRole.role_id)
        .where(
            AppUser.tenant_id == user.current_tenant_id, TenantRole.tenant_id == user.current_tenant_id,
            TenantRole.system_key == "admin",  # rbac-ok: nur Anzeige der Ansprechpersonen (Admins), keine Rechteprüfung
            AppUser.is_active.is_(True), AppUser.login_enabled.is_(True), AppUser.left_at.is_(None), AppUser.id != user.user_id,
        )
        .order_by(AppUser.display_name)
        .limit(limit)
    ).scalars().all()
    return [name for name in rows if name]


# ── Fragen über andere Personen (1.19) ──────────────────────────────────────
# «Kann [Person 3] die Finanzen sehen?», «Was darf [Person 3]?», «Wer kann Protokolle bearbeiten?» sind keine
# Fragen nach dem eigenen Zugriff (Hilfe-Pfad «access», Karte «Darum siehst du das nicht»), sondern Datenfragen
# an die Werkzeuge ``person_access``/``access_who``; «Wann ist [Person 3] ausgetreten?» an ``person_get``.
# Erkannt lokal (gefaltet, ohne Akzente), unabhängig von der Einordnung des Modells.
_ACCESS_WORDS = re.compile(
    r"\b(sehen|sieht|einsehen|bearbeiten|bearbeitet|andern|verwalten|verwaltet|zugriff\w*|zugreifen|rechte?|berechtigung\w*|"
    r"rollen?|see|sees|view|edit|access|permissions?|roles?|manage|voir|voit|modifier|acces|droits?|roles?|gerer|vedere|vede|"
    r"modificare|accesso|diritti|ruol[oi]|gestire)\b")
_WHAT_MAY = re.compile(r"\b(was darf|was kann .{0,40} alles|what can .{0,40} do|que peut|cosa puo)\b")
_WHO_START = re.compile(r"^\W*(wer|who|qui|chi)\b")
_PEOPLE_WORDS = re.compile(
    r"\b(eingetreten|ausgetreten|eintritt\w*|austritt\w*|beigetreten|mitglied\w*|gruppe\w*|stufe\w*|funktion\w*|amtli|"
    r"joined|left|member\w*|group\w*|entre[e]?|sorti[e]?|membre\w*|groupe\w*|entrat[oa]|uscit[oa]|membr[oi]|grupp[oi])\b")
PERSON_PLACEHOLDER = re.compile(r"\[(?:Person|Übername) \d+\]")


def person_question(question: str, *, other_person: bool) -> str | None:
    """``access`` (Zugriffe einer anderen Person bzw. «wer kann …»), ``people`` (Stammdaten einer anderen
    Person) oder None. ``other_person``: die Frage nennt eine andere Person als die fragende (Platzhalter)."""
    folded = " ".join(re.sub(r"[^a-z0-9]+", " ", _fold(question)).split())
    if other_person and (_ACCESS_WORDS.search(folded) or _WHAT_MAY.search(folded)):
        return "access"
    if not other_person and _WHO_START.search(folded) and _ACCESS_WORDS.search(folded):
        return "access"
    if other_person and _PEOPLE_WORDS.search(folded):
        return "people"
    return None


def relevance(entry: dict, question: str, locale: str) -> int:
    """Wie gut ein Ziel der Hilfe-Landkarte zur Frage selbst passt (ohne Suchbegriffe der Einordnung):
    Titel/Suchwörter zählen doppelt, der Kurztext einfach - dieselbe Rechnung wie ``ui_locate``."""
    lang = _locale(locale)
    query_stems = set(stems(question)) | set(expand_terms(question))
    words = f"{entry['title'].get(lang, '')} {entry['keywords'].get(lang, '')} {entry['keywords'].get('de', '')} {entry['title'].get('de', '')}"
    return 2 * len(query_stems & set(stems(words))) + len(query_stems & set(stems(entry['hint'].get(lang, ''))))
