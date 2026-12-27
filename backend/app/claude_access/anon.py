"""ANON - zentrale Pseudonymisierung für den KI-Assistenten (hocX 1.17, Paket ANON).

Grundsatz (Entscheid Nutzer 14.12.2026, ``CLAUDE.md`` «Produktgrundsätze»): An den externen
KI-Anbieter geht nie ein Klartext-Bezug auf Personen oder Organisationen. hocX ersetzt vor dem Senden
durch **typisierte Platzhalter** und setzt sie nach der Antwort wieder ein - umkehrbar, je Frage neu
vergeben, lokal, ohne externes Modell. Nicht abschaltbar.

**Was ersetzt wird** (``KINDS``; sichtbar als ``[Typ n]``, z. B. ``[Person 3]``, ``[Betrag 1]``):

- aus dem, was hocX kennt (``KnownEntities``, je Frage mit der App-Rolle geladen): Personen (Anzeige-,
  Vor- und Nachname), Übernamen (``[Übername 3]`` = Übername von ``[Person 3]``), Name der eigenen
  Organisation, Partnerorganisationen (Vertrauen über geteilte Alben), Adressen und Orte aus
  Kontaktdaten und Organisationsadresse, Geburtsdaten aus Kontaktdaten; seit 1.19 (Entscheid A14) die
  Bezeichnungen der Einträge von Listen, aus denen Abgaben entstehen (Firmen, Sponsoren, Lieferanten -
  ``[Eintrag 3]``), auch in Pendenzentiteln («Inserat: [Eintrag 3]»);
- seit 1.19 (P9, Entscheid 25.12.2026) die Titel **vertraulicher** Projekte, die die fragende Person in der App
  sieht (``[Projekt 2]``); Titel interner Projekte bleiben Klartext (Personen/Firmen darin ersetzt ANON wie überall);
- über feste Muster: E-Mail, Telefon (CH und international), IBAN, AHV-Nummer (756…), Post-/Kontonummer,
  Mitglieder- und andere Kennnummern (nur mit Stichwort davor, «Mitglieder-Nr. 1234»), Strasse mit
  Hausnummer, PLZ/Ort, Geldbeträge (CHF, Fr., Franken, EUR, €), Geburtsdaten mit Stichwort («geb.»).

**Was bleibt:** Kalenderdaten, Uhrzeiten, Sitzungs- und Traktandennummern, Zählungen (Zahlen-Karte:
Zahlen rechnet hocX), Kennungen (UUIDs) und relative Pfade.

**Kollisionssicher** (Offen aus T0 #444): Innerhalb von hocX steht ein Platzhalter als internes Token
aus Zeichen der Private-Use-Area mit einer Zufallskennung je Frage. Text aus den Daten kann so kein
Token vortäuschen: Steuerzeichen werden aus jedem Rohtext entfernt, und was in den Daten wie ein
sichtbarer Platzhalter aussieht («[Person 3]»), wird vor dem Senden zu «(Person 3)» entschärft. Erst
``render`` macht aus den Tokens die sichtbare Form; ``deliver`` merkt sich, welche Platzhalter
tatsächlich beim Anbieter angekommen sind. ``unmask`` setzt nur diese wieder ein (dazu die internen
Tokens) - ein geratener Platzhalter («[Person 99]») oder einer aus einem abgebrochenen Werkzeugaufruf
bleibt stehen. Werte, die eingesetzt werden, laufen auf Wunsch durch ``escape`` (Anzeige als Text).

**Ein Weg hinaus:** ``policy.emit`` schickt jedes Werkzeugergebnis des Kanals ``assistant`` zentral
durch ``mask_data``/``mask`` und ``render``/``deliver`` - auch was eine Quelle schon maskiert hat
(Tokens bleiben unberührt) und was sie vergessen hätte. Die Frage selbst geht über
``AssistantPrincipal.mask`` (``outgoing``). Inventar-Test: ``tests/test_claude_access_anon.py``.

Grenzen (Sicherheitsseite, Benutzerdoku): nicht erfasste Spitznamen, Namen Aussenstehender, ungewöhnliche
Schreibweisen («anna at beispiel punkt ch», Zahlen in Worten), Orte ohne PLZ und Beträge ohne Währung
bleiben stehen; ein Namensteil, der auch ein Wort ist («Bach», «Wald»), bleibt nach einem Artikel
(«im Wald») oder klein geschrieben stehen. Umgebende Angaben können eine Person erkennbar machen.
"""
from __future__ import annotations

import re
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.claude_access.anon_lexicon import ARTICLES, COMMON_WORD_NAMES, ORG_GENERIC_WORDS, SWISS_TOWNS
from app.claude_access.masking import _AHV, _EMAIL, _IBAN, _PHONE_CH, _PHONE_INTL, MIN_PART_LENGTH

# Typ-Code -> sichtbare Bezeichnung. Codes sind ein Grossbuchstabe (Teil des internen Tokens).
KINDS: dict[str, str] = {
    "P": "Person",
    "U": "Übername",
    "O": "Organisation",
    "R": "Partnerorganisation",
    "E": "E-Mail",
    "T": "Telefon",
    "A": "Adresse",
    "L": "Ort",
    "B": "Betrag",
    "K": "Konto",
    "N": "Kennnummer",
    "H": "AHV-Nr.",
    "G": "Geburtsdatum",
    # 1.19 (A14): Bezeichnung eines Listeneintrags, aus dem eine Abgabe entsteht (Firmen, Sponsoren)
    "X": "Eintrag",
    # 1.19 (P9, Entscheid 25.12.2026): Titel eines vertraulichen Projekts (Titel interner Projekte gehen im Klartext)
    "J": "Projekt",
}
_LABEL_TO_KIND = {label.casefold(): code for code, label in KINDS.items()}
_LABELS_RE = "|".join(re.escape(label) for label in sorted(KINDS.values(), key=len, reverse=True))

# Interne Tokens: Private-Use-Zeichen, die in Rohtext nie stehen bleiben
_OPEN, _CLOSE = "", ""
_SENTINELS = re.compile(f"[{_OPEN}{_CLOSE}]")
# Sichtbarer Platzhalter, wie ihn das Modell sieht und zurückgibt (Gross/klein und Leerraum tolerant)
_VISIBLE = re.compile(r"\[\s*(" + _LABELS_RE + r")\s+(\d{1,6})\s*\]", re.IGNORECASE)
# Ohne Klammern nur in Werkzeugargumenten (``resolve_argument``), nie in der Antwort
_BARE = re.compile(r"(?<![^\W_])(" + _LABELS_RE + r") (\d{1,6})(?!\d)", re.IGNORECASE)
_HYPHEN_BREAK = re.compile(r"([a-zäöüéèàß])-\n([a-zäöüéèàß])")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.+\-Z]*)?")
# Schlüssel strukturierter Werkzeugergebnisse, deren Werte Kennungen sind
# Feste Formen, die unverändert bleiben: Typen (MIME, Werttyp) und Feldnamen. Kennungen und Pfade laufen
# durch ``mask`` (UUIDs darin sind geschützt).
_TYPE_VALUE = re.compile(r"[a-z0-9.+/_\-]{1,100}")
_FIELD_KEY = re.compile(r"[a-z0-9_]{1,64}")

# ── Feste Muster ──────────────────────────────────────────────────────────

_NUM = r"(?:\d{1,3}(?:['’` ]\d{3})+|\d+)(?:[.,](?:\d{1,2}|[-–—]{1,2}))?"
_AMOUNT = re.compile(
    r"(?<![\w.,'’])(?:"
    r"(?:CHF|SFr\.?|sFr\.?|Fr\.|EUR|€|USD|US\$|\$|£|GBP)\s?" + _NUM
    + r"|" + _NUM + r"\s?(?:CHF|SFr\.?|Fr\.?|Franken|Fränkli|Stutz|EUR|Euro|€|Rappen|Rp\.|USD|\$|£)"
    r")(?![\w])"
)
_DATE = (
    r"(?:\d{1,2}\.\s?\d{1,2}\.(?:\s?\d{4}|\s?\d{2}(?!\d))?|\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}\.?\s+(?:jan|feb|mär|mar|apr|mai|may|jun|jul|aug|sep|okt|oct|nov|dez|dec|janv|févr|fevr|avr|juin|juil|"
    r"août|aout|sept|déc|genn|febbr|marzo|magg|giugno|luglio|ag|sett|ott|dic)[a-zäéû]*\.?(?:\s+\d{4})?)"
)
_BIRTH = re.compile(
    r"(?P<kw>(?<![\w])(?:geb\.|geboren(?:\s+am)?|Geburtsdatum|Geburtstag|Geb\.-?Datum|Jahrgang|Jg\.|"
    r"née?\s+le|née?|date\s+de\s+naissance|nat[oa](?:\s+il)?|data\s+di\s+nascita|born(?:\s+on)?|date\s+of\s+birth|DOB)\s*:?\s*)"
    r"(?P<value>" + _DATE + r"|(?:19|20)\d{2}(?!\d))",
    re.IGNORECASE,
)
# PostFinance-Konto 80-2-2 / 30-12345-6
_PC_ACCOUNT = re.compile(r"(?<![\w.\-/])\d{2}-\d{1,6}-\d(?![\w\-/]|\.\d)")
_ACCOUNT_KW = re.compile(
    r"(?P<kw>(?<![\w])(?:Konto(?:-?(?:Nr\.?|nummer))?|Kontonummer|Kto\.?(?:-?Nr\.?)?|Postkonto|PC-Konto|Compte|Conto|"
    r"Account(?:\s+number)?)\s*:?\s*)(?P<value>[A-Z]{0,2}\d[\d .\-/]{3,30}\d)",
    re.IGNORECASE,
)
_ID_KW = re.compile(
    r"(?P<kw>(?<![\w])(?:Mitglieder|Mitglied|Mitgliedschafts|Member(?:ship)?|Membre|Socio|Kunden|Versicherten|"
    r"Versicherungs|Ausweis|Pass|Personal|Lizenz|Vertrags|Referenz|Patienten|Personen|MiData|PBS|J\+S|Kartei)"
    r"[ -]?(?:Nr\.?|Nummer|nummer|number|No\.?|n°|nº|numéro|numero|ID)\s*:?\s*)"
    r"(?P<value>[A-Z]{0,3}-?\d[\w\-/]*(?:\.[\w\-/]+)*)",
    re.IGNORECASE,
)
# Unternehmens-Identifikationsnummer (UID) der Schweiz: CHE-123.456.789 (auch mit MWST/TVA/IVA)
_UID = re.compile(r"(?<![\w])CHE[- ]?\d{3}[. ]?\d{3}[. ]?\d{3}(?:\s?(?:MWST|TVA|IVA|HR))?(?![\w])")
_STREET_SUFFIX = r"(?:strasse|straße|str\.|gasse|gässli|weg|platz|allee|quai|rain|halde|matte|acker|steig|graben)"
_CAP = r"[A-ZÄÖÜÉÈÀ][\wäöüéèàçâêîôû'’\-]*"
_STREET = (
    r"(?:[A-ZÄÖÜÉÈÀ][\wäöüéèàçâêîôû\-]*" + _STREET_SUFFIX
    + r"|(?:Rue|Route|Chemin|Ch\.|Avenue|Av\.|Boulevard|Bd\.?|Impasse|Ruelle|Via|Viale|Piazza|Vicolo|Corso|Strada)"
    + r"\s+(?:(?:de|du|des|la|le|les|l'|d'|del|della|dei|degli|da|di)\s+)*" + _CAP + r"(?:\s+" + _CAP + r")?)"
)
_TOWN = r"(?:(?:St\.|Sankt|La|Le|Les|Bad|Ober|Unter|Nieder)\s+)?" + _CAP
_PLACE_TAIL = r"(?:,?\s+(?:CH-)?\d{4}\s+" + _TOWN + r")?"
# Start nie nach Wortzeichen oder Bindestrich (sonst quadratisches Rückverfolgen bei «A-A-A-…»)
_ADDRESS = re.compile(r"(?<![\w\-])" + _STREET + r"\s+\d{1,4}\s?[a-zA-Z]?(?![\w])" + _PLACE_TAIL)
_PLACE = re.compile(
    r"(?<![\w.,'’\-])(?P<cc>(?:CH|FL|LI|D|DE|A|AT|F|FR|I|IT)-)?(?P<zip>[1-9]\d{3,4})\s+"
    r"(?P<town>" + _TOWN + r")"
)


# 1.19 I5 (Text aus Importdateien): Namen nach einer Rollenangabe («Leitung: Anna Muster», «Kontakt Beat Keller»)
# gelten als Person, auch wenn hocX sie nicht kennt - in einer importierten Liste stehen oft neue Namen.
_NAME_WORD = r"[A-ZÄÖÜÉÈÀÂÊÎÔÛÇ](?:[a-zäöüéèàçâêîôûëïß'’\-]+|\.)"
_NAME = _NAME_WORD + r"(?:[ \t]+" + _NAME_WORD + r"){0,2}"
_ROLE_NAMES = re.compile(
    r"(?<![\w])(?i:leitung|hauptleitung|lagerleitung|leiter(?:in)?|verantwortlich(?:e[rn]?)?|zust[äa]ndig|kontakt(?:person)?|"
    r"ansprechperson|anmeldung bei|organisiert von|responsables?|référente?|referente?|responsabile|contatto|contact|"
    r"lead|leader|host|organi[sz]er)(?![\w])[ \t]*[:=\-–]?[ \t]*"
    # Nach einem Komma nur «Vorname Nachname» (zwei Wörter), sonst wäre «Kontakt Vorstand, Generalversammlung» eine Person
    r"(?P<names>" + _NAME + r"(?:[ \t]*(?:/|&|\+|(?i:und|et|e|and))[ \t]*" + _NAME
    + r"|[ \t]*,[ \t]*" + _NAME_WORD + r"[ \t]+" + _NAME_WORD + r"(?:[ \t]+" + _NAME_WORD + r")?){0,3})"
)
_NAME_RE = re.compile(_NAME)
# Gruppen und Gremien nach «Leitung» sind keine Personen («Leitung Wolfsstufe», «Kontakt Vorstand»)
_GROUP_SUFFIXES = ("stufe", "gruppe", "team", "abteilung", "leitung", "vorstand", "kommission", "rat", "equipe", "groupe", "gruppo")


def _fold(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)).casefold()


def _nfc(value: str | None) -> str:
    return unicodedata.normalize("NFC", value or "").strip()


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


# ── Bekannte Daten ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class KnownEntities:
    """Was hocX über den Mandanten kennt - nur im Speicher, geht nie an den Anbieter.

    ``people``: (id, Vorname, Nachname, Anzeigename, Übername). ``organisations``: Name(n) der eigenen
    Organisation. ``partners``: Namen der Partnerorganisationen. ``addresses``: Strasse mit Nummer.
    ``places``: (PLZ, Ort). ``birthdates``: Geburtsdaten aus Kontaktdaten. Geschäftspartner (1.19): Personen
    in ``people`` mit Schlüssel ``("bp", id)``, Firmen in ``partners``. ``entries`` (1.19, A14): Bezeichnungen
    der Einträge von Listen, aus denen Abgaben entstehen."""

    people: tuple[tuple, ...] = ()
    organisations: tuple[str, ...] = ()
    partners: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()
    places: tuple[tuple[str, str], ...] = ()
    birthdates: tuple[date, ...] = ()
    entries: tuple[str, ...] = ()
    # Geschäftspartner (1.19, Werkzeuge mit Partnerbezug, z. B. Lieferantenrechnungen): interne Partner-ID ->
    # (Typ, Schlüssel, Klartext) desselben Platzhalters, den die Texterkennung vergibt (Firma = «R» mit dem Namen,
    # Person = «P» mit ("bp", id), Mitglied = «P» mit der Konto-ID). Anonymisierte Partner fehlen.
    partner_refs: tuple[tuple[int, str, Any, str], ...] = ()
    # Projekte (1.19, P9): (Projekt-ID, Titel) der **vertraulichen** Projekte, die die fragende Person in der App sieht -
    # ihr Titel wird überall zu «[Projekt n]» (Frage, Freitext, Werkzeugergebnisse). Nur sichtbare: sonst verriete
    # die Ersetzung eines eingetippten Titels, dass es ein vertrauliches Projekt dieses Namens gibt (Orakel).
    projects: tuple[tuple[int, str], ...] = ()


# Höchstens so viele Bezeichnungen je Mandant (A14): Obergrenze gegen Ausreisser (Regex und Kosten je Frage)
MAX_KNOWN_ENTRIES = 5000
# Bezeichnungs-Spalten dieser Typen sind Personen bzw. Termine (schon bekannt bzw. keine Namen)
_ENTRY_SKIP_TYPES = frozenset({"participant", "participants", "event"})


def _list_entry_labels(db, tenant_id: int) -> list[str]:
    """Bezeichnungen der Einträge aller Listen, aus denen eine Abgabe entsteht
    (``submission_assignment.source_type = 'list'``, z. B. Sponsoren, Lieferanten - je Eintrag eine Pendenz
    «<Abgabe>: <Eintrag>»), auch deaktivierter Listen, dazu die Anlässe aus den Aufgaben solcher Pendenzen
    (umbenannte/gelöschte Einträge bleiben als erledigte Pendenz stehen). Bewusst nicht alle Listen (Entscheid
    A14 b statt c): Materiallisten bleiben für das Modell lesbar und durchsuchbar («Zelt»)."""
    from sqlalchemy import select

    from app.models import ProtocolTodo
    from app.models.entities import ListDefinition, ListEntry, SubmissionAssignment
    from app.services import list_columns

    assignments = db.execute(select(SubmissionAssignment.id, SubmissionAssignment.title, SubmissionAssignment.list_definition_id).where(
        SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.source_type == "list",
        SubmissionAssignment.list_definition_id.is_not(None))).all()
    if not assignments:
        return []
    labels: list[str] = []
    definitions = db.scalars(select(ListDefinition).where(
        ListDefinition.tenant_id == tenant_id, ListDefinition.id.in_({row.list_definition_id for row in assignments})))
    for definition in definitions:
        column = list_columns.label_column(definition)
        if column is None or column.value_type in _ENTRY_SKIP_TYPES:
            continue
        for values in db.scalars(select(ListEntry.values_json).where(ListEntry.list_definition_id == definition.id)
                                 .order_by(ListEntry.id).limit(MAX_KNOWN_ENTRIES)):
            label = list_columns.text_of(list_columns.get_value({"values_json": values}, column), column).strip()
            if label:
                labels.append(label)
            if len(labels) >= MAX_KNOWN_ENTRIES:
                return labels
    titles = {row.id: row.title or "" for row in assignments}
    for assignment_id, task in db.execute(select(ProtocolTodo.submission_assignment_id, ProtocolTodo.task).where(
            ProtocolTodo.tenant_id == tenant_id, ProtocolTodo.submission_assignment_id.in_(list(titles)))
            .order_by(ProtocolTodo.id.desc()).limit(MAX_KNOWN_ENTRIES)):
        prefix = f"{titles.get(assignment_id, '')}: "
        if task and prefix != ": " and task.startswith(prefix) and task[len(prefix):].strip():
            labels.append(task[len(prefix):].strip())
    return list(dict.fromkeys(labels))[:MAX_KNOWN_ENTRIES]


# Rechtsform am Ende einer Firmenbezeichnung («Garage Zollinger GmbH» -> auch «Garage Zollinger»)
_LEGAL_FORMS = frozenset({"ag", "gmbh", "sa", "sàrl", "sarl", "srl", "sagl", "kg", "klg", "co", "& co", "ltd", "inc", "e.v.", "genossenschaft"})


def _entry_variants(name: str) -> list[str]:
    """Ganze Bezeichnung, ohne Rechtsform am Ende und - wie bei Organisationen - ohne Gattungswort am Anfang."""
    name = _nfc(name)
    variants = [name]
    words = name.split()
    while len(words) > 1 and _fold(words[-1].strip(".,")) in _LEGAL_FORMS:
        words = words[:-1]
    short = " ".join(words).rstrip(",")
    if short != name and len(short) >= 5:
        variants.append(short)
    for variant in _org_variants(short):
        if variant not in variants:
            variants.append(variant)
    return variants


def _confidential_project_titles(db, viewer) -> list[tuple[int, str]]:
    """Vertrauliche Projekte (wirksame Stufe ab «vertraulich»), die ``viewer`` in der App sieht
    (``project_service.scope_for``: Recht, Kreis, Leitung, Stufe der Sitzung; Abo-Funktion mindestens lesend)."""
    if viewer is None or not viewer.has_feature("projects", write=False):
        return []
    from sqlalchemy import select

    from app.models.project_entities import Project
    from app.services import content_access, project_service

    scope = project_service.scope_for(db, viewer)
    if scope.is_empty:
        return []
    rows = db.execute(
        select(Project.id, Project.title).where(
            scope.condition(Project), content_access.effective_level_expr(Project) >= content_access.CONFIDENTIAL,
        ).order_by(Project.id.desc()).limit(MAX_KNOWN_ENTRIES)
    )
    return [(row.id, row.title) for row in rows if row.title]


def load_known_entities(db, tenant_id: int, *, viewer=None) -> KnownEntities:
    """Lädt alles, was ANON kennen muss. Läuft mit der **App-Rolle** vor der Werkzeug-Phase
    (``hocx_connector`` darf Kontaktdaten und Organisationsadresse nicht lesen, Migrationen 1030/1500).
    Nur der eigene Mandant; Partner nur über ``tenant_trust`` (wie die Partnersuche der App).
    ``viewer`` (1.19, P9): die fragende Person (volle Sitzung) - nur für die Titel vertraulicher Projekte,
    die sie in der App sieht; ohne ``viewer`` keine Projekttitel."""
    from sqlalchemy import func, or_, select

    from app.models import AppUser
    from app.models.entities import PersonContact, Tenant, TenantOrganizationDetails, TenantTrust

    people = tuple(
        (row.id, row.first_name, row.last_name, row.display_name, row.nickname)
        for row in db.execute(
            select(AppUser.id, AppUser.first_name, AppUser.last_name, AppUser.display_name, AppUser.nickname).where(AppUser.tenant_id == tenant_id)
        )
    )
    addresses: list[str] = []
    places: list[tuple[str, str]] = []
    births: list[date] = []
    for contact in db.execute(
        select(PersonContact.street, PersonContact.zip, PersonContact.town, PersonContact.birthdate).where(PersonContact.tenant_id == tenant_id)
    ):
        if contact.street:
            addresses.append(contact.street)
        if contact.zip or contact.town:
            places.append((contact.zip or "", contact.town or ""))
        if contact.birthdate:
            births.append(contact.birthdate)
    organisations = [name for name in db.scalars(select(Tenant.name).where(Tenant.id == tenant_id)) if name]
    details = db.get(TenantOrganizationDetails, tenant_id)
    if details is not None:
        street = f"{details.street} {details.house_number}".strip()
        if street:
            addresses.append(street)
        if details.address_extra:
            addresses.append(details.address_extra)
        if details.postal_code or details.city:
            places.append((details.postal_code, details.city))
    partner_id = func.coalesce(func.nullif(TenantTrust.tenant_low_id, tenant_id), TenantTrust.tenant_high_id)
    partners = [
        name for name in db.scalars(
            select(Tenant.name).join(TenantTrust, Tenant.id == partner_id)
            .where(or_(TenantTrust.tenant_low_id == tenant_id, TenantTrust.tenant_high_id == tenant_id), Tenant.id != tenant_id)
            .limit(500)
        ) if name
    ]
    # Geschäftspartner (1.19 GP1): Namen und Adressen pseudonymisieren, auch wenn kein Werkzeug sie
    # liefert (Fragetext, Freitext in Protokollen). Personen mit eigenem Schlüssel ("bp", id) - sie
    # sind keine Konten (person_for_label gibt für sie nichts zurück); Firmen als Partnerorganisation.
    # Mitglieds-Partner sind schon über app_user bekannt.
    from app.models.partner_entities import BusinessPartner

    partner_people: list[tuple] = []
    partner_refs: list[tuple[int, str, Any, str]] = []
    for row in db.execute(
        select(BusinessPartner.id, BusinessPartner.kind, BusinessPartner.name, BusinessPartner.first_name, BusinessPartner.last_name,
               BusinessPartner.street, BusinessPartner.building_number, BusinessPartner.address_extra, BusinessPartner.postal_code,
               BusinessPartner.town)
        .where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id.is_(None), BusinessPartner.anonymized_at.is_(None))
        # Aktive zuerst, neueste zuerst; Obergrenze nur gegen Ausreisser (eine Organisation hat weit weniger)
        .order_by(BusinessPartner.status, BusinessPartner.id.desc()).limit(50000)
    ):
        if row.kind == "organization" and row.name:
            partners.append(row.name)
            partner_refs.append((row.id, "R", _fold(row.name), _nfc(row.name)))
        elif row.first_name or row.last_name:
            partner_people.append((("bp", row.id), row.first_name or "", row.last_name or "", None, None))
            partner_refs.append((row.id, "P", ("bp", row.id), f"{_nfc(row.first_name)} {_nfc(row.last_name)}".strip()))
        street = f"{row.street or ''} {row.building_number or ''}".strip()
        if row.street:
            addresses.append(street)
        if row.address_extra:
            addresses.append(row.address_extra)
        if row.postal_code or row.town:
            places.append((row.postal_code or "", row.town or ""))
    # Mitglieds-Partner: Name aus dem Konto (schon in ``people``), Platzhalter derselben Person
    member_names = {row[0]: (row[3] or f"{row[1] or ''} {row[2] or ''}".strip()) for row in people}
    for partner_id, member_user_id in db.execute(
        select(BusinessPartner.id, BusinessPartner.member_user_id)
        .where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id.is_not(None)).limit(50000)
    ):
        partner_refs.append((partner_id, "P", member_user_id, member_names.get(member_user_id, "")))
    people = people + tuple(partner_people)
    return KnownEntities(people=people, organisations=tuple(organisations), partners=tuple(partners), addresses=tuple(addresses),
                         places=tuple(places), birthdates=tuple(births), entries=tuple(_list_entry_labels(db, tenant_id)),
                         partner_refs=tuple(partner_refs),
                         projects=tuple(_confidential_project_titles(db, viewer) if viewer is not None
                                        and viewer.current_tenant_id == tenant_id else ()))


def _birth_forms(day: date) -> list[str]:
    return [f"{day.day:02d}.{day.month:02d}.{day.year}", f"{day.day}.{day.month}.{day.year}", day.isoformat()]


def _org_variants(name: str) -> list[str]:
    """Ganzer Name und - ohne Gattungswort am Anfang - der unterscheidende Teil («Pfadi Wolfsberg» ->
    «Wolfsberg»), sofern er lang genug und kein bekannter Ort ist."""
    name = _nfc(name)
    variants = [name] if len(name) >= MIN_PART_LENGTH else []
    words = name.split()
    rest = words[:]
    while rest and _fold(rest[0]) in ORG_GENERIC_WORDS:
        rest = rest[1:]
    tail = " ".join(rest)
    if rest and len(rest) < len(words) and len(tail) >= 5 and _fold(tail) not in SWISS_TOWNS:
        variants.append(tail)
    return variants


@dataclass(frozen=True)
class _Entry:
    kind: str
    key: Any
    value: str
    # Einzelner Namensteil (Vor- oder Nachname allein): Wort-Regel aus ``anon_lexicon``
    part: bool = False


# ── Pseudonymisierer je Frage ─────────────────────────────────────────────


@dataclass
class Pseudonymizer:
    """Pseudonymisierung einer Assistenten-Frage. Bietet die Schnittstelle des ``masking.Masker``
    (``mask``, ``label``, ``mask_unnumbered``, ``is_name_fragment``, ``person_for_label``, ``unmask``),
    damit Quellen und Werkzeuge unverändert bleiben; ``mask`` liefert aber interne Tokens, die erst
    ``render`` sichtbar macht (siehe Modul)."""

    known: KnownEntities = field(default_factory=KnownEntities)
    _nonce: str = field(default_factory=lambda: secrets.token_hex(4), repr=False)
    _entries: dict[str, _Entry] = field(default_factory=dict, repr=False)
    _folded: dict[str, _Entry] = field(default_factory=dict, repr=False)
    _pattern: re.Pattern[str] | None = field(default=None, repr=False)
    _towns: frozenset[str] = field(default=frozenset(), repr=False)
    _birth_iso: frozenset[str] = field(default=frozenset(), repr=False)
    # (Typ, Schlüssel) -> Nummer; Personen und Übernamen teilen die Nummer (Schlüssel = Personen-ID)
    _numbers: dict[tuple[str, Any], int] = field(default_factory=dict, repr=False)
    _counters: dict[str, int] = field(default_factory=dict, repr=False)
    # (Typ, Nummer) -> Klartext zum Wiedereinsetzen, Personen-ID für «Person n»
    _values: dict[tuple[str, int], str] = field(default_factory=dict, repr=False)
    _person_ids: dict[int, int] = field(default_factory=dict, repr=False)
    # Beim Anbieter angekommen (sichtbar gesendet)
    _delivered: set[tuple[str, int]] = field(default_factory=set, repr=False)
    _names: dict[int, str] = field(default_factory=dict, repr=False)
    _nicknames: dict[int, str] = field(default_factory=dict, repr=False)
    _partner_refs: dict[int, tuple[str, Any, str]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._token = re.compile(re.escape(_OPEN + self._nonce) + r"([A-Z])(\d+)" + re.escape(_CLOSE))
        self._build()

    # ── Aufbau ─────────────────────────────────────────────────────────

    def _add(self, value: str, entry: _Entry) -> None:
        value = _nfc(value)
        if len(value) < MIN_PART_LENGTH:
            return
        for key in (value.lower(), value.casefold()):
            self._entries.setdefault(key, entry)
        # Rückfall ohne Regex-Suche (Security-Review ANON: «ı»/«ſ» treffen mit IGNORECASE, aber nicht lower/casefold)
        self._folded.setdefault(_fold(value).replace("ı", "i").replace("ſ", "s"), entry)

    def _build(self) -> None:
        known = self.known
        parts: list[tuple[str, _Entry]] = []
        nicknames: list[tuple[str, _Entry]] = []
        for person in known.people:
            person_id, first, last, display = person[:4]
            nickname = _nfc(person[4]) if len(person) > 4 else ""
            first, last, display = _nfc(first), _nfc(last), _nfc(display)
            name = display or f"{first} {last}".strip()
            if name:
                self._names[person_id] = name
            full = _Entry("P", person_id, name)
            for value in (display, f"{first} {last}".strip(), f"{last} {first}".strip(), f"{last}, {first}".strip(", ")):
                self._add(value, full)
            for part in (first, last):
                parts.append((part, _Entry("P", person_id, name, part=True)))
            if nickname:
                self._nicknames[person_id] = nickname
                nicknames.append((nickname, _Entry("U", person_id, nickname)))
        for name in known.organisations:
            for variant in _org_variants(name):
                self._add(variant, _Entry("O", _fold(name), _nfc(name)))
        for name in known.partners:
            # Auch ohne Rechtsform («Holzbau Schmid» für «Holzbau Schmid AG», Lieferanten 1.19)
            for variant in _entry_variants(name):
                self._add(variant, _Entry("R", _fold(name), _nfc(name)))
        for address in known.addresses:
            self._add(address, _Entry("A", _fold(address), _nfc(address)))
        for zip_code, town in known.places:
            place = f"{_nfc(zip_code)} {_nfc(town)}".strip()
            if zip_code and town:
                self._add(place, _Entry("L", _fold(place), place))
        for day in known.birthdates:
            for form in _birth_forms(day):
                self._add(form, _Entry("G", day.isoformat(), form))
        # Vertrauliche Projekttitel (P9) als Ganzes vor den Namensteilen: ein Name im Titel geht im Platzhalter auf
        for project_id, title in known.projects:
            self._add(title, _Entry("J", project_id, _nfc(title)))
        # Teile und Übernamen nach den ganzen Namen: sie übernehmen keinen vorhandenen Schlüssel
        for value, entry in parts + nicknames:
            self._add(value, entry)
        # Listeneinträge (A14) zuletzt: ein gleichlautender Personen-/Organisationsname bleibt Person/Organisation
        for label in known.entries:
            for variant in _entry_variants(label):
                self._add(variant, _Entry("X", _fold(label), _nfc(label)))
        self._partner_refs = {partner_id: (kind, key, value) for partner_id, kind, key, value in known.partner_refs}
        self._birth_iso = frozenset(day.isoformat() for day in known.birthdates)
        self._towns = SWISS_TOWNS | frozenset(_fold(town) for _zip, town in known.places if town)
        if self._entries:
            alternatives = sorted(self._entries, key=len, reverse=True)
            # Grenzen ohne «_» (Dateinamen); Genitiv-s bleibt stehen («Annas» -> «[Person 1]s»)
            self._pattern = re.compile(
                r"(?<![^\W_])(" + "|".join(re.escape(name) for name in alternatives) + r")(?=['’]?s?(?![^\W_]))",
                re.IGNORECASE,
            )

    # ── Tokens ─────────────────────────────────────────────────────────

    def _number(self, kind: str, key: Any) -> int:
        shared = "P" if kind in ("P", "U") else kind
        slot = (shared, key)
        if slot not in self._numbers:
            self._counters[shared] = self._counters.get(shared, 0) + 1
            self._numbers[slot] = self._counters[shared]
        return self._numbers[slot]

    def token(self, kind: str, key: Any, value: str) -> str:
        """Internes Token für (Typ, Schlüssel); gleicher Schlüssel = gleiche Nummer in dieser Frage."""
        number = self._number(kind, key)
        if kind == "P":
            self._person_ids[number] = key
            self._values[("P", number)] = self._names.get(key) or value
            # Übername derselben Person bekommt dieselbe Nummer
            if key in self._nicknames:
                self._values[("U", number)] = self._nicknames[key]
        elif kind == "U":
            self._person_ids[number] = key
            self._values[("U", number)] = self._nicknames.get(key) or value
            if key in self._names:
                self._values[("P", number)] = self._names[key]
        else:
            self._values.setdefault((kind, number), value)
        return f"{_OPEN}{self._nonce}{kind}{number}{_CLOSE}"

    def label(self, person_id: int | None) -> str:
        """Platzhalter einer Person (strukturierte Felder, z. B. Zuständige)."""
        if person_id is None:
            return "[Person]"
        return self.token("P", person_id, self._names.get(person_id, ""))

    def partner(self, partner_id: int | None) -> str | None:
        """Platzhalter eines Geschäftspartners aus einem strukturierten Feld (z. B. Lieferant einer Rechnung):
        derselbe wie für den Namen im Text (Firma ``[Partnerorganisation n]``, Person ``[Person n]``). Unbekannt
        (anonymisiert, fremd) -> None; der Name geht dann nie hinaus."""
        if partner_id is None:
            return None
        ref = self._partner_refs.get(partner_id)
        if ref is None:
            return None
        kind, key, value = ref
        if kind == "P":
            return self.token("P", key, self._names.get(key) or value or "")
        return self.token(kind, key, value)

    def partner_for_label(self, label: str | None) -> int | None:
        """Interne Partner-ID zu einem gesendeten Platzhalter eines Geschäftspartners («[Partnerorganisation 2]», «[Person
        3]» eines Partners oder Mitglieds-Partners) oder einem internen Token; sonst None (nie zu einem Namen)."""
        raw = (label or "").strip()
        internal = self._token.fullmatch(raw)
        if internal is not None:
            kind, number = internal.group(1), int(internal.group(2))
        else:
            match = _VISIBLE.fullmatch(raw) or _BARE.fullmatch(raw)
            if match is None:
                return None
            kind, number = _LABEL_TO_KIND.get(match.group(1).casefold()), int(match.group(2))
            if (kind, number) not in self._delivered:
                return None
        if kind not in ("R", "P"):
            return None
        key = next((slot_key for (slot_kind, slot_key), slot_number in self._numbers.items()
                    if slot_kind == kind and slot_number == number), None)
        if key is None:
            return None
        return next((partner_id for partner_id, (ref_kind, ref_key, _value) in self._partner_refs.items()
                     if ref_kind == kind and ref_key == key), None)

    def project(self, project_id: int, title: str | None) -> str:
        """Platzhalter «[Projekt n]» für den Titel eines vertraulichen Projekts (strukturiertes Feld, P9) - derselbe
        wie für den Titel im Text (Schlüssel = Projekt-ID)."""
        return self.token("J", project_id, _nfc(title) or "")

    def amount(self, value: Any, unit: str | None) -> str | None:
        """Geldbetrag aus einem Zahlenfeld (Listen-Spalte mit Währung) als Platzhalter."""
        if value is None:
            return None
        text = f"{unit} {value}".strip() if unit else str(value)
        return self.token("B", _fold(text.replace(" ", "")), text)

    # ── Maskieren ──────────────────────────────────────────────────────

    def _segments(self, text: str, handler: Callable[[str], str]) -> str:
        """``handler`` nur auf Text ausserhalb gültiger Tokens und Kennungen (UUIDs)."""
        out: list[str] = []
        position = 0
        protected = sorted([m.span() for m in self._token.finditer(text)] + [m.span() for m in _UUID.finditer(text)])
        for start, end in protected:
            if start < position:
                continue
            out.append(handler(text[position:start]))
            out.append(text[start:end])
            position = end
        out.append(handler(text[position:]))
        return "".join(out)

    def _defang(self, segment: str) -> str:
        """Rohtext: Token-Zeichen entfernen, sichtbare Platzhalter aus den Daten entschärfen."""
        segment = _SENTINELS.sub("", segment)
        return _VISIBLE.sub(lambda m: f"({m.group(1)} {m.group(2)})", segment)

    def _is_word_not_name(self, text: str, match: re.Match[str], entry: _Entry) -> bool:
        if not entry.part or _fold(match.group(1)) not in COMMON_WORD_NAMES:
            return False
        if match.group(1).islower():
            return True
        # Artikel direkt davor oder Artikel + klein geschriebenes Wort («ein kleiner Stein»)
        before = re.search(r"(?:([^\W\d_]+)\s+)?([^\W\d_]+)\s*$", text[: match.start()])
        if before is None:
            return False
        if before.group(2).casefold() in ARTICLES:
            return True
        return bool(before.group(1) and before.group(2).islower() and before.group(1).casefold() in ARTICLES)

    def _entry_for(self, found: str) -> _Entry | None:
        for key in (found.casefold(), found.lower()):
            if key in self._entries:
                return self._entries[key]
        return self._folded.get(_fold(found).replace("ı", "i").replace("ſ", "s"))

    def _place_ok(self, segment: str, match: re.Match[str]) -> bool:
        if match.group("cc"):
            return True
        if len(match.group("zip")) != 4:
            return False
        town = _fold(match.group("town"))
        if town in self._towns or town.split()[0] in self._towns:
            return True
        # Eigene Adresszeile: davor Anfang/Zeilenumbruch/Satzzeichen, danach Ende/Zeilenumbruch/Komma
        before = segment[: match.start()].rstrip(" \t")
        after = segment[match.end():].lstrip(" \t")
        return (not before or before[-1] in "\n,;:(") and (not after or after[0] in "\n,;)")

    def _detect(self, segment: str, make: Callable[[str, Any, str], str]) -> str:
        """Alle Erkennungen auf einem Rohtext-Stück; ``make(Typ, Schlüssel, Wert)`` liefert den Ersatz."""
        if not segment or not segment.strip():
            return segment
        # NFKC (Vollbreite «Ａｎｎａ» -> «Anna») und ohne unsichtbare Formatzeichen (weiches Trennzeichen,
        # Nullbreite - typisch aus PDF/Word/OCR); Zeilen-Trennung «Mus-\nter» wird zusammengezogen
        text = unicodedata.normalize("NFKC", segment)
        text = "".join(char for char in text if unicodedata.category(char) != "Cf")
        text = _HYPHEN_BREAK.sub(r"\1\2", text)
        text = self._defang(text)

        def sub(pattern: re.Pattern[str], replace: Callable[[re.Match[str], str], str | None]) -> None:
            nonlocal text

            def each(piece: str) -> str:
                def one(match: re.Match[str]) -> str:
                    result = replace(match, piece)
                    return match.group(0) if result is None else result
                return pattern.sub(one, piece)
            text = self._segments(text, each)

        def keyword(kind: str, norm: Callable[[str], Any]) -> Callable[[re.Match[str], str], str]:
            return lambda m, _p: m.group("kw") + make(kind, norm(m.group("value")), m.group("value"))

        sub(_EMAIL, lambda m, _p: make("E", m.group(0).casefold(), m.group(0)))
        sub(_IBAN, lambda m, _p: make("K", re.sub(r"[\s-]", "", m.group(0)).upper(), m.group(0)))
        sub(_AHV, lambda m, _p: make("H", _digits(m.group(0)), m.group(0)))
        sub(_UID, lambda m, _p: make("N", _digits(m.group(0)), m.group(0)))
        sub(_BIRTH, keyword("G", lambda v: _fold(v.replace(" ", ""))))
        sub(_ACCOUNT_KW, keyword("K", _digits))
        sub(_PC_ACCOUNT, lambda m, _p: make("K", _digits(m.group(0)), m.group(0)))
        sub(_ID_KW, keyword("N", lambda v: _fold(v)))

        def phone(match: re.Match[str], _piece: str) -> str | None:
            digits = _digits(match.group(0))
            if match.group(0).startswith("00"):
                digits = digits[2:]
            if match.re is _PHONE_INTL and not 8 <= len(digits) <= 15:
                return None
            # Gleiche Nummer national/international = gleicher Platzhalter
            key = "41" + digits[1:] if digits.startswith("0") else digits
            return make("T", key, match.group(0))

        sub(_PHONE_INTL, phone)
        sub(_PHONE_CH, phone)
        if self._pattern is not None:
            def name(match: re.Match[str], piece: str) -> str | None:
                entry = self._entry_for(match.group(1))
                if entry is None or self._is_word_not_name(piece, match, entry):
                    return None
                return make(entry.kind, entry.key, entry.value)
            sub(self._pattern, name)
        sub(_ADDRESS, lambda m, _p: make("A", _fold(m.group(0)), m.group(0)))
        sub(_AMOUNT, lambda m, _p: make("B", _fold(re.sub(r"\s", "", m.group(0))), m.group(0)))
        sub(_PLACE, lambda m, piece: make("L", _fold(m.group(0)), m.group(0)) if self._place_ok(piece, m) else None)
        return text

    def mask(self, text: str | None) -> str:
        """Rohtext -> Text mit internen Tokens (vorhandene Tokens dieser Frage bleiben)."""
        if not text:
            return ""
        return self._segments(text, lambda piece: self._detect(piece, self.token))

    def mask_file_text(self, text: str | None) -> str:
        """Text aus einer Importdatei (1.19 I5, Form B): wie ``mask`` (bekannte Personen, Kontakte, Kennnummern,
        Beträge …), dazu **unbekannte** Namen nach einer Rollenangabe («Leitung: Anna Muster») als ``[Person n]``.
        Bekannte Grenze bleibt: Namen ohne Rollenangabe, die hocX nicht kennt, bleiben stehen."""
        if not text:
            return ""
        masked = self.mask(text)

        def roles(piece: str) -> str:
            def one(match: re.Match[str]) -> str:
                names = match.group("names")
                def person(name: re.Match[str]) -> str:
                    if any(_fold(word).endswith(_GROUP_SUFFIXES) for word in name.group(0).split()):
                        return name.group(0)
                    return self.token("P", ("file", _fold(name.group(0))), name.group(0))
                replaced = _NAME_RE.sub(person, names)
                return match.group(0)[: match.start("names") - match.start(0)] + replaced
            return _ROLE_NAMES.sub(one, piece)

        return self._segments(masked, roles)

    def mask_unnumbered(self, text: str | None) -> str:
        """Wie ``mask``, aber ohne Nummer und ohne Vergabe («[Person]») - zum Vergleichen (Filter von
        Traktanden, Prüfung eines Suchtexts). Verändert die Nummerierung nicht."""
        if not text:
            return ""
        return self._segments(text, lambda piece: self._detect(piece, lambda kind, _key, _value: f"[{KINDS[kind]}]"))

    def mask_data(self, value: Any, key: str | None = None) -> Any:
        """Strukturiertes Werkzeugergebnis: jeder Text wird maskiert (UUIDs darin bleiben), ausser
        Typen in ihrer festen Form. Zahlen bleiben (Zahlen-Karte). Kalenderdaten bleiben, ausser
        sie sind ein bekanntes Geburtsdatum. Schlüssel, die keine Feldnamen/UUIDs sind, werden maskiert."""
        if isinstance(value, dict):
            return {self._mask_key(str(k)): self.mask_data(v, str(k)) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.mask_data(item, key) for item in value]
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        if isinstance(value, str):
            plain = _SENTINELS.sub("", value)
            if _UUID.fullmatch(plain):
                return plain
            if _ISO_DATE.fullmatch(plain):
                day = plain[:10]
                return self.token("G", day, day) if day in self._birth_iso else plain
            if key in ("typ", "type", "mime") and _TYPE_VALUE.fullmatch(plain):
                return plain
            return self.mask(value)
        return value

    def _mask_key(self, key: str) -> str:
        if _FIELD_KEY.fullmatch(key) or _UUID.fullmatch(key):
            return key
        return self.mask(key)

    # ── Senden ─────────────────────────────────────────────────────────

    def render(self, text: str | None) -> str:
        """Interne Tokens -> sichtbare Platzhalter ``[Typ n]``; abgeschnittene Token-Reste entfernen."""
        if not text:
            return ""
        text = self._token.sub(lambda m: f"[{KINDS[m.group(1)]} {m.group(2)}]", text)
        text = re.sub(_OPEN + r"[0-9a-f]{0,8}[A-Z]?\d*", "", text)
        text = re.sub(r"[0-9a-f]{0,8}[A-Z]?\d*" + _CLOSE, "", text)
        return _SENTINELS.sub("", text)

    def deliver(self, text: str) -> str:
        """Merkt sich die Platzhalter, die in ``text`` (sichtbar, so gesendet) beim Anbieter ankommen."""
        for match in _VISIBLE.finditer(text or ""):
            kind = _LABEL_TO_KIND.get(match.group(1).casefold())
            if kind is not None:
                self._delivered.add((kind, int(match.group(2))))
        return text

    def outgoing(self, text: str | None) -> str:
        """Text an den Anbieter (z. B. die Frage): maskieren, sichtbar machen, als gesendet merken."""
        return self.deliver(self.render(self.mask(text)))

    # ── Zurück ─────────────────────────────────────────────────────────

    def _value(self, kind: str, number: int, *, require_delivered: bool) -> str | None:
        if require_delivered and (kind, number) not in self._delivered:
            return None
        return self._values.get((kind, number))

    def unmask(self, text: str | None, *, escape: Callable[[str], str] | None = None) -> str:
        """Antwort an die Person: gesendete Platzhalter (und interne Tokens) wieder durch Klartext
        ersetzen. Unbekannte oder nie gesendete Platzhalter bleiben stehen (kein Orakel).
        ``escape``: für die Anzeige (z. B. Markdown) - nur auf eingesetzte Werte angewendet."""
        if not text:
            return ""
        fix = escape or (lambda value: value)

        def internal(match: re.Match[str]) -> str:
            value = self._values.get((match.group(1), int(match.group(2))))
            return fix(value) if value else f"[{KINDS[match.group(1)]} {match.group(2)}]"

        def visible(match: re.Match[str]) -> str:
            kind = _LABEL_TO_KIND.get(match.group(1).casefold())
            value = self._value(kind, int(match.group(2)), require_delivered=True) if kind else None
            return fix(value) if value else match.group(0)

        text = self._token.sub(internal, text)
        return _SENTINELS.sub("", _VISIBLE.sub(visible, text))

    def resolve_argument(self, text: str | None) -> str:
        """Werkzeugargument des Modells: gesendete Platzhalter (auch ohne Klammern, «Person 3») zum
        Klartext auflösen - nur für die Suche in hocX, nie für die Anzeige."""
        if not text:
            return ""
        text = self.unmask(text)

        def bare(match: re.Match[str]) -> str:
            kind = _LABEL_TO_KIND.get(match.group(1).casefold())
            value = self._value(kind, int(match.group(2)), require_delivered=True) if kind else None
            return value or match.group(0)

        return _BARE.sub(bare, text)

    def without_placeholders(self, text: str) -> str:
        """Text ohne Platzhalter (für die Prüfung eines Suchtexts auf Klarnamen)."""
        return _BARE.sub(" ", _VISIBLE.sub(" ", self._token.sub(" ", text or "")))

    def person_for_label(self, label: str | None) -> int | None:
        """Personen-ID zu einem gesendeten Platzhalter («[Person 3]», «Person 3», «[Übername 3]») oder
        einem internen Token; sonst None."""
        raw = (label or "").strip()
        internal = self._token.fullmatch(raw)
        if internal is not None:
            found = self._person_ids.get(int(internal.group(2))) if internal.group(1) in ("P", "U") else None
            return found if isinstance(found, int) else None
        match = _VISIBLE.fullmatch(raw) or _BARE.fullmatch(raw)
        if match is None:
            return None
        kind = _LABEL_TO_KIND.get(match.group(1).casefold())
        number = int(match.group(2))
        if kind not in ("P", "U") or (kind, number) not in self._delivered:
            return None
        found = self._person_ids.get(number)
        # Nur Konten (int); Geschäftspartner ("bp", id) sind keine Personen-IDs für Werkzeuge
        return found if isinstance(found, int) else None

    def is_name_fragment(self, word: str) -> bool:
        """``word`` steckt in einem bekannten Namen (Person, Übername, Organisation) - Suchtexte. Listeneinträge
        (A14) nur als ganzes Wort («Hubacher» aus «Bäckerei Hubacher», nicht «Zelt» aus «Zeltvermietung»)."""
        folded = _fold(word)
        if folded and any(entry.kind == "X" and folded in _fold(key).split() for key, entry in self._entries.items()):
            return True
        return bool(folded) and any(
            folded in _fold(key) for key, entry in self._entries.items() if entry.kind in ("P", "U", "O", "R")
        )

    def shown(self, internal: str) -> str:
        """Sichtbare Form eines internen Tokens (Tests, Anzeige der betroffenen Objekte)."""
        return self.render(internal)

    def counts(self) -> dict[str, int]:
        """Anzahl gesendeter Platzhalter je Typ (ohne Inhalt, z. B. für die Zählzeile)."""
        result: dict[str, int] = {}
        for kind, _number in self._delivered:
            result[KINDS[kind]] = result.get(KINDS[kind], 0) + 1
        return result

