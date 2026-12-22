"""Build-Kontext der Provider: Datenbank, Mandant, Benutzer, Sprache, Stichtag, Bilder.

Provider bekommen den Kontext und die Blockparameter und liefern gefüllte Blöcke (model.py).
Sie enthalten kein Layout. Jede Referenz aus Parametern oder aus
``configuration_snapshot_json`` wird mandantengebunden aufgelöst (``ref_to_internal_id`` /
``entity_by_ref``): eine fremde ID ergibt «nicht gefunden», nie fremde Daten.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.documents.model import ImageRef
from app.services import public_id_service
from app.services.block_config_shape import _MAX_BIGINT, bigint_digits

logger = logging.getLogger(__name__)

# Bilder werden nie über ihre Bildschirmgrösse gestreckt (Pixel bei 96 dpi), sonst wird ein
# kleiner Screenshot unscharf. Sehr grosse Bilder werden für das PDF verkleinert.
IMAGE_NATURAL_DPI = 96
IMAGE_MAX_PIXELS = 2400


# Fachliches «heute» ist immer Schweizer Zeit (Relativbereiche wie «dieses Jahr» kippen sonst
# zwischen 00:00 und 01:00/02:00 auf den Vortag bzw. das Vorjahr).
_SWISS_TZ = ZoneInfo("Europe/Zurich")


def swiss_today() -> date:
    return datetime.now(_SWISS_TZ).date()


class DocumentPermissionError(PermissionError):
    """Dem Benutzer fehlt ein Recht oder ein gebuchtes Feature für einen Block."""


@dataclass(frozen=True)
class MissingAccess:
    """Ein Datenrecht, das für den Inhalt eines Dokuments fehlt (1.14, «alles oder nichts»):
    ``tag`` ist eine Datenmarke (permissions.MISSING_ACCESS_PERMISSIONS), ``block`` der Baustein
    bzw. Protokollblock, für den sie gebraucht wird (Anzeigename in der Dokumentsprache)."""

    tag: str
    block: str | None = None


class DocumentAccessMissing(DocumentPermissionError):
    """Dem Exportierenden fehlen Datenrechte für den Inhalt (1.14): kein eingeschränktes Dokument,
    sondern 403 mit der Liste der fehlenden Rechte und wofür sie gebraucht werden."""

    def __init__(self, missing: list[MissingAccess]) -> None:
        super().__init__("missing_access")
        self.missing = list(missing)


# Platzhalter-Schlüssel (restriction_note) → Datenmarke des fehlenden Rechts
RESTRICTION_TAGS = {
    "contactsHidden": "contacts",
    "contactDetailsHidden": "contact_details",
    "rolesHidden": "roles",
    "financeHidden": "finance",
    "finesHidden": "fines_all",
    "otherFines": "fines_all",
    "peopleHidden": "people_all",
    "sessionsHidden": "drafts",
    "statisticsScope": "drafts",
    "statisticsFinal": "drafts",
    "todos": "todos",
    "todosHidden": "drafts",
}


class DocumentNotFoundError(LookupError):
    """Referenziertes Objekt (Protokoll, Liste, Konto …) existiert im Mandanten nicht."""


# ── Formatierung ─────────────────────────────────────────────────────────────


def format_date(value: date | datetime | str | None) -> str:
    """Datum immer TT.MM.JJJJ (festes Format wie in der App, keine Sprachfrage)."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value.strftime("%d.%m.%Y")


def format_date_range(start: date | None, end: date | None) -> str:
    if start is None:
        return ""
    if end is None or end == start:
        return format_date(start)
    return f"{format_date(start)} – {format_date(end)}"


RELATIVE_PERIODS = ("", "current_year", "last_year", "last_12_months", "current_month", "last_month")


def relative_range(today: date, key: str | None) -> tuple[date, date] | None:
    """Relativer Zeitraum (für Vorlagen, die jedes Jahr gleich exportiert werden)."""
    if key == "current_year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if key == "last_year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    if key == "last_12_months":
        # Laufender Monat plus die elf davor: zwölf Monate. Der Erste desselben Monats im Vorjahr
        # ergäbe dreizehn (am 31.12. vom 01.12. des Vorjahrs an, der Dezember stünde doppelt da).
        start = date(today.year, today.month + 1, 1) if today.month < 12 else date(today.year + 1, 1, 1)
        return date(start.year - 1, start.month, 1), today
    if key in ("current_month", "last_month"):
        year, month = today.year, today.month
        if key == "last_month":
            year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
        from datetime import timedelta

        return date(year, month, 1), date(next_year, next_month, 1) - timedelta(days=1)
    return None


def format_amount(value: float | int | Any, *, sign: bool = False) -> str:
    """Betrag mit ' als Tausendertrenner und zwei Nachkommastellen (wie bisher)."""
    number = float(value or 0)
    prefix = "+" if sign and number > 0 else ""
    return prefix + f"{number:,.2f}".replace(",", "'")


def format_number(value: float | int, decimals: int = 0) -> str:
    return f"{float(value):,.{decimals}f}".replace(",", "'")


def format_percent(part: float, total: float) -> str:
    if not total:
        return "–"
    return f"{round(part / total * 100)}%"


# ── Bilder ───────────────────────────────────────────────────────────────────


@dataclass
class AssetCollector:
    """Sammelt Bilder für den Compile-Root. Pfade erzeugt nur dieser Sammler."""

    files: dict[str, bytes] = field(default_factory=dict)
    prefix: str = "img"
    _by_key: dict[str, str] = field(default_factory=dict)
    _widths: dict[str, int] = field(default_factory=dict)

    def add_image(self, source: Path | bytes | Callable[[], bytes], *, key: str | None = None, caption: str | None = None) -> ImageRef:
        """``source`` darf ein Lader sein (z. B. Objektspeicher): er läuft nur, wenn das Bild mit
        diesem ``key`` noch nicht gesammelt ist."""
        if key and key in self._by_key:
            path = self._by_key[key]
            return ImageRef(path=path, caption=caption, width_pt=self._width_pt(path))
        try:
            data = source.read_bytes() if isinstance(source, Path) else source() if callable(source) else source
            normalized, extension, width = _normalize_image_with_width(data)
        except Exception as exc:  # noqa: BLE001 - kaputtes/unbekanntes Bild wird als «fehlt» gezeigt
            from app.parser import client as parser_client

            if isinstance(exc, parser_client.ParserError) and not isinstance(exc, parser_client.ParserRejected):
                parser_client.report_unavailable(exc, tenant_id=None)
            logger.info("Bild für Dokument nicht lesbar: %s", key or "bytes")
            return ImageRef(path="assets/missing.png", caption=caption, missing=True)
        path = f"assets/{self.prefix}-{len(self.files) + 1}.{extension}"
        self.files[path] = normalized
        self._widths[path] = width
        if key:
            self._by_key[key] = path
        return ImageRef(path=path, caption=caption, width_pt=self._width_pt(path))

    def _width_pt(self, path: str) -> float | None:
        width = self._widths.get(path)
        return round(width * 72 / IMAGE_NATURAL_DPI, 2) if width else None


def _normalize_image_with_width(data: bytes) -> tuple[bytes, str, int]:
    """Jedes Bild (auch HEIC/WebP) wird im Parser-Dienst (C-06) als PNG oder JPEG neu kodiert:
    Typst bekommt nur Formate, die es sicher kann, und Metadaten (EXIF/GPS) gelangen nicht ins
    PDF. JPEG wird verkleinert dekodiert, höchstens IMAGE_MAX_PIXELS je Kante, Pixel-Limit wie
    überall (darüber erscheint das Bild als «fehlt»). Liefert zusätzlich die Breite in Pixeln."""
    from app.parser import client as parser_client

    reply = parser_client.call("document_image", data)
    return reply.blobs[0], reply.result["extension"], reply.result["width"]


def _normalize_image(data: bytes) -> tuple[bytes, str]:
    normalized, extension, _width = _normalize_image_with_width(data)
    return normalized, extension


# ── Kontext ──────────────────────────────────────────────────────────────────


@dataclass
class BuildContext:
    db: Session
    tenant_id: int
    language: str
    user: CurrentUser | None = None
    today: date = field(default_factory=swiss_today)
    protocol: Any | None = None
    public_base_url: str | None = None
    assets: AssetCollector = field(default_factory=AssetCollector)
    # Vorschau im Vorlagen-Editor: Traktanden und Bausteine kommen aus der Konfiguration dieser
    # Sitzungsvorlage (Reihenfolge, Sichtbarkeit, Darstellung), Inhalte aus ``protocol``.
    session_template: Any | None = None
    # Je Aufbau gesammelt geladene Daten (protocol_content, memo): eine feste Zahl Abfragen statt
    # einer je Punkt und Block
    _protocol_contents: dict[int, Any] = field(default_factory=dict, repr=False)
    _memo: dict[Any, Any] = field(default_factory=dict, repr=False)
    # Platzhalter-Texte des gerade laufenden Bausteins (run_component hängt sie an dessen Block).
    # Platzhalter gibt es nur noch in der Bildschirm-Vorschau; ein Dokument (PDF, Tabelle, Text,
    # Kalender) mit fehlenden Daten entsteht nie (1.14, «alles oder nichts», siehe ``missing``).
    block_notes: list[str] = field(default_factory=list)
    # Fehlende Datenrechte dieses Aufbaus samt Baustein (note_missing): ein Export bricht dann mit
    # DocumentAccessMissing ab (service.prepare), statt eine eingeschränkte Fassung zu erzeugen
    missing: list[MissingAccess] = field(default_factory=list)
    # Anzeigename des Bausteins bzw. Protokollblocks, der gerade aufgebaut wird («wofür»)
    current_block: str | None = None
    # Schlüssel der gesetzten Platzhalter (restriction_note), z. B. für Tests und Diagnosen
    restrictions: list[str] = field(default_factory=list)
    # Nur PDF-Abdeckung (export_coverage.py): zwei Aufbauten desselben Protokolls teilen Daten;
    # die Traktanden (``protocol_element``) werden dann einmal gemappt und als Kopie
    # wiederverwendet. Für die Abdeckung zählen nur Herkunft und Inhalt, nicht die Sprache.
    reuse_protocol_elements: bool = False
    # Datenrechte, deren Daten dieser Aufbau enthält (``require``: "writer", "finance"; Bilder aus
    # Ablage/Fotos: "files", "photos"). Der Export merkt sie sich (options_json.access): ein
    # fertiges PDF einer anderen Person bekommt nur, wer dieselben Datenrechte hat
    # (permissions.may_read_export).
    used_access: set[str] = field(default_factory=set)
    # Claude-Zugriff (app/claude_access/render.py): Blöcke dieser Typen gar nicht aufbauen (Bussen,
    # Finanzen, Diagramme - nie über Claude) und einen Rechtefehler eines einzelnen Blocks als
    # Platzhalter statt als Abbruch behandeln. Leer = Verhalten wie bisher (PDF, Vorschau).
    skip_block_codes: frozenset[str] = frozenset()
    unavailable_block_text: str | None = None
    # Claude-Zugriff: Block «Personen anzeigen» (1.17, P4) nur als Namensliste - ohne Übernamen,
    # Profil-Listen, Gruppen und Kontaktdaten (Namen danach durch Maskierung bzw. ANON)
    people_names_only: bool = False
    # Abgeschlossenes Protokoll (Nutzerentscheid 1.12.2): wer es lesen darf, sieht die Bussen- und
    # Finanzblöcke DIESES Protokolls vollständig. Nur dafür - alles Mandantenweite (Statistik, andere
    # Protokolle, Listen, Bilder, Mitglieder) prüft weiter die Rechte der Person (Security-Review).
    closed_full_protocol_id: int | None = None
    # Enthält mandantenweite Personen-/Finanzdaten (require «writer»/«finance»), siehe require()
    tenant_wide_access: bool = False

    def full_for(self, protocol: Any) -> bool:
        return protocol is not None and self.closed_full_protocol_id is not None and protocol.id == self.closed_full_protocol_id

    def protocol_content(self, protocol: Any):
        """Alle Inhalte eines Protokolls (repository.ProtocolContent), einmal je Aufbau."""
        from app.documents.repository import ProtocolContent

        content = self._protocol_contents.get(protocol.id)
        if content is None:
            content = self._protocol_contents[protocol.id] = ProtocolContent(self.db, protocol)
        return content

    def forget_protocol_content(self, protocol_id: int) -> None:
        """Nach Änderungen an Blöcken (Mitgliedschaftsblöcke nachführen) neu laden."""
        self._protocol_contents.pop(protocol_id, None)

    def first_time(self, key: Any) -> bool:
        """True beim ersten Aufruf mit ``key`` in diesem Aufbau (z. B. einmal nachführen)."""
        marker = ("first_time", key)
        if marker in self._memo:
            return False
        self._memo[marker] = True
        return True

    def memo(self, key: Any, loader: Any) -> Any:
        """Wert einmal je Aufbau berechnen (z. B. alle Termine des Mandanten)."""
        if key not in self._memo:
            self._memo[key] = loader()
        return self._memo[key]

    # Rechte ------------------------------------------------------------------

    def require(self, access: str) -> None:
        """``reader`` (wer exportieren darf), ``writer`` (Personendaten wie Mitgliederlisten,
        siehe permissions.sees_personal_data), ``finance`` (finances.read inkl. gebuchtem
        Feature). Ohne Benutzer (interne Aufrufe, Tests) ist alles erlaubt."""
        from app.core.permissions import P
        from app.documents.permissions import sees_personal_data

        user = self.user
        if access == "reader":
            return
        if access == "writer":
            if user is not None and not sees_personal_data(user):
                self.note_missing("writer")
                raise DocumentPermissionError("writer")
        elif access == "finance":
            if user is not None and not user.can(P.FINANCES_READ):
                self.note_missing("finance")
                raise DocumentPermissionError("finance")
        elif access == "accounting":
            # Buchhaltungsberichte (F3): Leserecht UND das Feature «accounting» voll (der
            # Buchhaltungs-Schalter blendet es sonst aus). Markiert wie «finance» (Finanzdaten,
            # vertraulich); so gelten Export-Nachprüfung und Einstufung unverändert.
            from app.core.features_generated import F

            if user is not None and not (user.can(P.FINANCES_READ) and user.has_feature(F.ACCOUNTING, write=False)):
                self.note_missing("finance")
                raise DocumentPermissionError("accounting")
            self.used_access.add("finance")
            self.tenant_wide_access = True
            return
        else:
            if user is not None:
                self.note_missing(access)
                raise DocumentPermissionError(access)
            return
        # Erst nach bestandener Prüfung vermerken: ohne Recht fehlen die Daten im Dokument
        self.used_access.add(access)
        # Mandantenweite Daten (Bausteine mit access=writer/finance, Statistik): beim finalen PDF eines
        # abgeschlossenen Protokolls nur für Personen mit denselben Rechten (options_json.tenant_wide)
        self.tenant_wide_access = True

    def note_used(self, tag: str) -> None:
        """Datenmarke vermerken, deren Daten der Aufbau enthält (options_json.access) - auch im
        Systemlauf ohne Person: wer ein fertiges PDF liest, braucht dieselben Rechte wie beim
        Erstellen (permissions.lacking_export_access, Security-Review 10.12.2026 HIGH-1)."""
        self.used_access.add(tag)

    def note_missing(self, tag: str) -> None:
        """Fehlendes Datenrecht vermerken (``tag`` siehe permissions.MISSING_ACCESS_PERMISSIONS),
        mit dem Baustein, der gerade aufgebaut wird. Ohne Benutzer (Systemlauf) fehlt nie etwas."""
        if self.user is None:
            return
        entry = MissingAccess(tag=tag, block=self.current_block)
        if entry not in self.missing:
            self.missing.append(entry)

    def restriction_note(self, key: str, **params: object) -> str:
        """Daten fehlen, weil dem Exportierenden ein Recht fehlt (``restricted.<key>`` in
        documents/i18n): vermerkt das fehlende Recht (note_missing, ein Export bricht dann ab) und
        liefert den Platzhalter-Text für die Bildschirm-Vorschau."""
        from app.documents.strings import text

        self.note_missing(RESTRICTION_TAGS.get(key, key))
        if key not in self.restrictions:
            self.restrictions.append(key)
        message = text(self.language, f"restricted.{key}", **params)
        if message not in self.block_notes:
            self.block_notes.append(message)
        return message

    def sees_contacts(self) -> bool:
        """E-Mail-Adressen der Mitglieder: wie ``GET /participants`` nur mit
        ``participants.contacts`` (Plan «Berechtigungen», Phase 3) - «Personendaten»
        (``require("writer")``) deckt Namen und Daten, nicht die Kontaktangaben."""
        from app.core.permissions import P

        return self.user is None or self.user.can(P.PARTICIPANTS_CONTACTS)

    def sees_roles(self) -> bool:
        """Rollen der Mitglieder: wie ``GET /participants`` nur für Verwaltende."""
        from app.core.permissions import P

        return self.user is None or self.user.can(P.PARTICIPANTS_MANAGE) or self.user.can(P.ACCESS_MANAGE)

    def sees_contact_details(self) -> bool:
        """Adresse, Telefon, Geburtsdatum der Mitglieder (1.18, P9): wie die Kontaktdaten-API
        (``participants.contact_details`` **und** MFA-Nachweis der Sitzung,
        ``person_contact_service.can_see_contact_details``). Ohne Benutzer (Systemlauf) sichtbar."""
        from app.services.person_contact_service import can_see_contact_details

        return self.user is None or can_see_contact_details(self.user)

    def fines_on(self, *, todo: bool = False) -> bool:
        """Bussen der Organisation wirksam (Abo + Organisationsschalter, core/fines_switch.py),
        lesend genügt; ``todo`` für Pendenzen-Bussen. Aus: Bussen-Blöcke ganz weglassen."""
        from app.core import fines_switch
        from app.core.features_generated import F

        code = F.TODO_FINES.value if todo else F.FINES.value
        return bool(self.memo(("fines_on", code), lambda: fines_switch.fines_enabled(self.db, self.tenant_id, code=code)))

    def own_fines_participant_id(self) -> int | None:
        """Bussen sind Personendaten: wie ``GET /api/fines`` sieht nur, wer ``reports.personal``
        hat, die Bussen aller Mitglieder. Alle anderen (z. B. Rolle «Leser» mit finances.read)
        bekommen in Dokumenten und Exporten nur die eigenen Bussen. ``None`` = alle sichtbar;
        sonst die Teilnehmer-ID des Kontos (Teilnehmer und Konto sind seit 0108 dieselbe Identität)."""
        from app.core.permissions import P

        user = self.user
        if user is None or user.can(P.REPORTS_PERSONAL):
            return None
        return user.user_id

    def ensure_can_read_protocol(self, protocol_id: int) -> None:
        if self.protocol is None or protocol_id != self.protocol.id:
            # Inhalt eines anderen Protokolls: fertige PDFs nur für Personen, die alle Protokolle
            # lesen (Leser von A lesen nicht unbedingt B, Security-Review 10.12.2026 HIGH-1)
            self.note_used("drafts")
        if self.user is None:
            return
        from app.services.access_service import AccessService

        if not AccessService().can_read_protocol(self.db, self.user, protocol_id):
            # Wie ein unbekanntes Protokoll (404/referenceNotFound statt 403): ein Entwurf ohne
            # Leserecht verrät sonst seine Existenz (SECURITY-RULES 1.6).
            raise DocumentNotFoundError("Protocol")

    # Referenzen --------------------------------------------------------------

    def ref_to_internal_id(self, model: type, ref: Any) -> int | None:
        """Referenzen sind gemischt: interne ints (aus Vorlagen vorbefüllt) oder public UUIDs
        (im Editor gewählt, über die API übergeben). UUIDs werden mandantengebunden
        aufgelöst; interne ints prüft ``entity_by_ref`` auf den Mandanten."""
        if ref is None or isinstance(ref, bool) or ref == "":
            return None
        if isinstance(ref, int):
            return ref if 0 < ref <= _MAX_BIGINT else None
        if isinstance(ref, uuid.UUID):
            return public_id_service.resolve_internal_id(self.db, model, ref, tenant_id=self.tenant_id)
        try:
            public_id = uuid.UUID(str(ref))
        except ValueError:
            # nur ASCII-Ziffern im BIGINT-Bereich: «²» und zu grosse Zahlen sind keine ids (kein 500)
            return bigint_digits(str(ref)) or None
        return public_id_service.resolve_internal_id(self.db, model, public_id, tenant_id=self.tenant_id)

    def entity_by_ref(self, model: type, ref: Any):
        internal_id = self.ref_to_internal_id(model, ref)
        entity = self.db.get(model, internal_id) if internal_id is not None else None
        return entity if entity is not None and getattr(entity, "tenant_id", None) == self.tenant_id else None

    def require_entity(self, model: type, ref: Any):
        entity = self.entity_by_ref(model, ref)
        if entity is None:
            raise DocumentNotFoundError(model.__name__)
        return entity

    def reference_protocol(self):
        """Objekt mit ``protocol_date``/``tenant_id`` für Terminfilter ohne Protokoll."""
        if self.protocol is not None:
            return self.protocol
        from types import SimpleNamespace

        return SimpleNamespace(protocol_date=self.today, tenant_id=self.tenant_id, template_id=None, id=None)
