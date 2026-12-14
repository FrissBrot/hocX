"""Klassifizierung - EINE Regel, welche Stufe ein Ausgang zeigen darf (hocX 1.15, Paket K1).

Stufen (``permissions/catalog.json``, Abschnitt ``classification``): 0 öffentlich, 1 intern
(Standard), 2 vertraulich; 3 streng vertraulich gibt es nur im Vault (in normalen Tabellen per
CHECK ausgeschlossen). Jedes klassifizierte Objekt (protocol, template, stored_file,
document_export, event, photo_album, submission_assignment) trägt ``classification`` (gewählt) und
``classification_min`` (aus dem Inhalt); wirksam ist das Maximum (``effective_level``).

``Clearance`` ist die höchste Stufe, die eine Anfrage in einem Kanal sehen darf - aufgebaut nur
über ``clearance_for``:

- ``app``: Höchststufe der Rollen des Kontos (Maximum über alle Rollen, ``CurrentUser.
  max_classification``). Ab «vertraulich» nur mit MFA-Nachweis der Sitzung
  (``CurrentUser.mfa_verified``); sonst - etwa in der Frist zum Einrichten des Faktors - höchstens
  «intern». Rollen mit Höchststufe ab «vertraulich» verlangen ohnehin MFA (``core/mfa_policy.py``).
- ``connector``, ``mail``, ``feed``: feste Obergrenze aus dem Katalog (intern), nie über der Rolle.
- ``assistant`` (1.17): Werkzeuge des KI-Assistenten, eigene Obergrenze «intern» - bewusst nicht der
  Kanal ``connector``, damit ein Opt-in «vertraulich» des Connectors (K8) den Assistenten nie mitöffnet.
- ``public``: nur «öffentlich» UND veröffentlicht (``published_at`` gesetzt, K9), ohne Person
  (Website/hocX CMS; es gibt noch keinen solchen Ausgang). Die Stufe allein genügt nie: ``can_see``
  verlangt ``published=True``, ``can_see_object``/``allows`` prüfen ``published_at`` selbst; Arten
  ohne Veröffentlichung (Vorlage, Export) zeigt der Kanal nie. Dateien zusätzlich nur, wenn jeder
  Zusammenhang öffentlich ist (``public_stored_file_clause``). Veröffentlichen/Zurückziehen:
  ``services/publication.py``.
- ``share``: geteilte Links ohne Anmeldung (Freigabelinks für Dateien und Alben), ohne Person: bis
  «intern» - «vertraulich» ist nie per Link teilbar (Entscheid 10.12.2026, K4).
- ``system``: Hintergrundjobs ohne Person, bis «vertraulich»; nie für Anfragen einer Person.

``Clearance.allows`` liefert die SQL-Bedingung für Listen, ``can_see``/``can_see_object`` prüfen
einzelne Objekte mit derselben Regel (Muster ``todo_visibility.TodoReadScope``). Die Durchsetzung in
den einzelnen Ausgängen (Protokolle, PDFs, öffentliche Links, Connector, Kalender, Mails) kommt mit
den Paketen K2-K4 (K4: geteilte Links ``share_link_service``, Claude-Connector ``claude_access``);
die Oberfläche zeigt eine Stufe erst, wenn sie durchgesetzt ist (kein Badge ohne Durchsetzung).

Mindeststufe aus dem Inhalt (``content_minimum``): Bussen, Personal- und Gesundheitsdaten machen
ein Protokoll «vertraulich», ausser die Organisation erlaubt die Ausnahme global
(``tenant.classification_sensitive_internal_allowed``) UND die Sitzungsvorlage nutzt sie
(``template.sensitive_content_internal``). Streng vertrauliche Inhalte bleiben immer streng
vertraulich - keine Ausnahme senkt sie.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import false, func
from sqlalchemy.orm import Session

from app.core.mfa_policy import role_requires_mfa_for_level
from app.core.permissions_generated import (
    CLASSIFICATION_CHANNEL_CAPS,
    CLASSIFICATION_DEFAULT,
    CLASSIFICATION_LEVELS,
    CLASSIFICATION_MAX_STORED,
    CLASSIFICATION_MFA_FROM,
)

Channel = Literal["app", "public", "connector", "assistant", "mail", "feed", "share", "system"]
CHANNELS: tuple[str, ...] = tuple(CLASSIFICATION_CHANNEL_CAPS)

PUBLIC = CLASSIFICATION_LEVELS.index("public")
INTERNAL = CLASSIFICATION_LEVELS.index("internal")
CONFIDENTIAL = CLASSIFICATION_LEVELS.index("confidential")
STRICTLY_CONFIDENTIAL = CLASSIFICATION_LEVELS.index("strictly_confidential")
DEFAULT_LEVEL = CLASSIFICATION_DEFAULT
MAX_STORED_LEVEL = CLASSIFICATION_MAX_STORED
MFA_FROM = CLASSIFICATION_MFA_FROM
# Keine Sicht: kleiner als jede Stufe (auch «öffentlich»)
NO_LEVEL = -1


def level_key(level: int) -> str:
    """Stufe als Schlüssel (public/internal/confidential/strictly_confidential) für API und i18n."""
    if not 0 <= level < len(CLASSIFICATION_LEVELS):
        raise ValueError(f"unbekannte Stufe {level!r}")
    return CLASSIFICATION_LEVELS[level]


def is_storable(level: int) -> bool:
    """Darf diese Stufe in einer normalen Tabelle stehen (nicht streng vertraulich, nicht negativ)?"""
    return isinstance(level, int) and not isinstance(level, bool) and 0 <= level <= MAX_STORED_LEVEL


def role_requires_mfa(max_classification: int | None) -> bool:
    """Eine Rolle mit Höchststufe ab «vertraulich» verlangt MFA (wie ``tenant_role.require_mfa``;
    die eine Stelle ist ``core/mfa_policy.role_requires_mfa_for_level``)."""
    return role_requires_mfa_for_level(max_classification)


def effective_level(classification: int | None, classification_min: int | None) -> int:
    """Wirksame Stufe eines Objekts: Maximum aus gewählter Stufe und Mindeststufe aus dem Inhalt.
    Fehlende Werte zählen wie die Spalten-Defaults (intern bzw. 0)."""
    chosen = DEFAULT_LEVEL if classification is None else classification
    minimum = 0 if classification_min is None else classification_min
    return max(chosen, minimum)


def effective_level_expr(model: Any):
    """SQL-Ausdruck der wirksamen Stufe (``GREATEST(classification, classification_min)``)."""
    return func.greatest(model.classification, model.classification_min)


def content_minimum(
    content_levels: Iterable[int], *, tenant_allows_internal: bool, template_allows_internal: bool,
) -> int:
    """Mindeststufe eines Protokolls aus den Stufen seiner Inhalte (Elementtypen, Bussen …).

    «Vertraulich» aus Bussen-, Personal- oder Gesundheitsdaten darf nur dann auf «intern» sinken,
    wenn die Organisation die Ausnahme erlaubt UND die Vorlage sie nutzt. «Streng vertraulich»
    bleibt immer streng vertraulich (der Aufrufer darf es nie in eine normale Tabelle schreiben)."""
    exception = bool(tenant_allows_internal and template_allows_internal)
    result = PUBLIC
    for level in content_levels:
        if level >= STRICTLY_CONFIDENTIAL:
            return STRICTLY_CONFIDENTIAL
        if level == CONFIDENTIAL and exception:
            level = INTERNAL
        result = max(result, level)
    return result


@dataclass(frozen=True)
class Clearance:
    """Höchste Stufe, die eine Anfrage in einem Kanal sehen darf. Aufbauen nur über
    ``clearance_for`` bzw. ``Clearance.public``/``Clearance.system``."""

    tenant_id: int | None
    user_id: int | None
    channel: str
    max_level: int
    # Höchststufe der Rollen ohne Kanal-Obergrenze (Anzeige, «Ansehen als»)
    role_level: int = NO_LEVEL
    # Rolle erlaubt «vertraulich», die Sitzung hat aber keinen MFA-Nachweis (Hinweis in der App)
    mfa_missing: bool = False

    @classmethod
    def public(cls, tenant_id: int) -> Clearance:
        """Öffentlicher Ausgang (Website, öffentliche Links) eines Mandanten: nur Stufe 0."""
        return cls(tenant_id=tenant_id, user_id=None, channel="public", max_level=_cap("public", PUBLIC))

    @classmethod
    def share(cls, tenant_id: int) -> Clearance:
        """Geteilte Links (Freigabelinks ohne Anmeldung) eines Mandanten: bis «intern», nie
        «vertraulich» - beim Anlegen und bei jeder Auslieferung (``share_link_service``)."""
        return cls(tenant_id=tenant_id, user_id=None, channel="share", max_level=_cap("share", INTERNAL))

    @classmethod
    def system(cls, tenant_id: int) -> Clearance:
        """Hintergrundjob ohne Person (PDF-Erzeugung beim Abschluss, Aufbewahrung …) - nie für
        Anfragen einer Person."""
        return cls(tenant_id=tenant_id, user_id=None, channel="system", max_level=_cap("system", MAX_STORED_LEVEL))

    def can_see(self, level: int | None, *, tenant_id: int | None = None, published: bool = False) -> bool:
        """Einzelne Stufe (``level`` bereits wirksam). ``tenant_id``: Mandant des Objekts -
        fremde Mandanten sieht keine Clearance. ``published``: Objekt ist veröffentlicht - im Kanal
        ``public`` Pflicht (K9), sonst ohne Bedeutung."""
        if self.tenant_id is None or level is None:
            return False
        if self.channel == "public" and not published:
            return False
        if tenant_id is not None and tenant_id != self.tenant_id:
            return False
        return 0 <= level <= self.max_level

    def can_see_object(self, obj: Any) -> bool:
        """Klassifiziertes Objekt (Modell mit ``ClassificationMixin`` und ``tenant_id``)."""
        if obj is None:
            return False
        tenant_id = getattr(obj, "tenant_id", None)
        if tenant_id is None:
            return False  # ohne Mandant keine Sicht (fail-closed, wie die SQL-Regel)
        level = effective_level(getattr(obj, "classification", None), getattr(obj, "classification_min", None))
        if self.channel == "public" and not _public_status_ok(obj):
            return False
        return self.can_see(level, tenant_id=tenant_id, published=getattr(obj, "published_at", None) is not None)

    def allows(self, model: Any):
        """SQL-Bedingung für Listen/Zählungen: Objekt im Mandanten und wirksame Stufe <= max_level.
        Dieselbe Regel wie ``can_see_object``."""
        if self.tenant_id is None or self.max_level < 0:
            return false()
        condition = (model.tenant_id == self.tenant_id) & (effective_level_expr(model) <= self.max_level)
        if self.channel == "public":
            # Öffentlich nur, was bewusst veröffentlicht ist (K9); Arten ohne published_at nie
            published_at = getattr(model, "published_at", None)
            if published_at is None:
                return false()
            condition = condition & published_at.is_not(None)
            status_clause = _public_status_clause(model)
            if status_clause is not None:
                condition = condition & status_clause
        return condition


def _public_status_clause(model: Any):
    """Kanal public: Protokolle erst abgeschlossen (offene haben noch keine Mindeststufe aus dem
    Inhalt; der Abschluss setzt sie, der Trigger zieht dann zurück)."""
    from app.models import Protocol
    from app.services.protocol_classification import FINAL_PROTOCOL_STATUS

    if model is Protocol:
        return Protocol.status == FINAL_PROTOCOL_STATUS
    return None


def _public_status_ok(obj: Any) -> bool:
    from app.models import Protocol
    from app.services.protocol_classification import FINAL_PROTOCOL_STATUS

    return not isinstance(obj, Protocol) or obj.status == FINAL_PROTOCOL_STATUS


def _cap(channel: str, fallback: int) -> int:
    cap = CLASSIFICATION_CHANNEL_CAPS[channel]
    return fallback if cap is None else cap


def clearance_for(user: Any, channel: Channel = "app") -> Clearance:
    """Clearance einer Person (``CurrentUser``) in einem Kanal.

    Ohne Person bzw. für die Kanäle ``public``/``system`` gibt es eigene Konstruktoren - ein
    unbekannter Kanal oder ``system`` für eine Person ist ein Programmierfehler."""
    if channel not in CLASSIFICATION_CHANNEL_CAPS:
        raise ValueError(f"unbekannter Kanal {channel!r}")
    if channel == "system":
        raise ValueError("Kanal system nur über Clearance.system (Hintergrundjobs ohne Person)")
    tenant_id = getattr(user, "current_tenant_id", None) if user is not None else None
    if user is None or tenant_id is None:
        return Clearance(tenant_id=None, user_id=None, channel=channel, max_level=NO_LEVEL)
    if channel == "public":
        return Clearance.public(tenant_id)
    if channel == "share":
        return Clearance.share(tenant_id)
    role_level = int(getattr(user, "max_classification", NO_LEVEL))
    role_level = min(role_level, MAX_STORED_LEVEL)
    level = role_level
    mfa_missing = False
    if level >= MFA_FROM and not getattr(user, "mfa_verified", False):
        # Sitzung ohne MFA-Nachweis (z. B. Frist zum Einrichten): höchstens unterhalb der MFA-Stufe
        level = MFA_FROM - 1
        mfa_missing = channel == "app"
    level = min(level, _cap(channel, level))
    return Clearance(
        tenant_id=tenant_id, user_id=getattr(user, "user_id", None), channel=channel, max_level=level,
        role_level=role_level, mfa_missing=mfa_missing,
    )


def tenant_allows_sensitive_internal(db: Session, tenant_id: int) -> bool:
    """Globale Ausnahme der Organisation (``tenant.classification_sensitive_internal_allowed``)."""
    from app.models import Tenant

    tenant = db.get(Tenant, tenant_id)
    return bool(tenant is not None and tenant.classification_sensitive_internal_allowed)


def stored_file_app_clause(file_id_column, max_level: int | None):
    """SQL-Bedingung für Dateilisten in der App (K5, Kanal app): die **eigene** Stufe der Datei und
    die Stufe ihres Abgabe-Auftrags liegen höchstens auf ``max_level`` (``None`` bzw. ab der höchsten
    speicherbaren Stufe: keine Grenze).

    Dateien eines Dokument-Exports sind ausgenommen: ihre Mindeststufe enthält die Stufe des
    Protokolls, und die Leseprüfung dafür ist ``AccessService.export_file_allows`` (Protokoll inkl.
    Lesekreis, Datenmarken). Den Protokollbezug von Bildern prüft ``ProtocolReadScope``.
    Einzelprüfung mit derselben Regel: ``file_classification.file_allows``."""
    from sqlalchemy import and_, exists, or_, select, true
    from sqlalchemy.orm import aliased

    from app.models import DocumentExport, StoredFile, SubmissionAssignment
    from app.services.context_visibility_service import abgabe_links

    if max_level is None or max_level >= MAX_STORED_LEVEL:
        return true()
    if max_level < 0:
        return false()
    # Alias: die Bedingung steht auch in Abfragen, die selbst über stored_file laufen
    file = aliased(StoredFile)
    own = exists(select(file.id).where(file.id == file_id_column, effective_level_expr(file) <= max_level))
    export = exists(select(DocumentExport.id).where(DocumentExport.stored_file_id == file_id_column))
    links = abgabe_links()
    in_high_assignment = exists(
        select(links.c.stored_file_id)
        .join(SubmissionAssignment, SubmissionAssignment.id == links.c.assignment_id)
        .where(links.c.stored_file_id == file_id_column, effective_level_expr(SubmissionAssignment) > max_level)
    )
    return and_(or_(own, export), ~in_high_assignment)


def stored_file_within(max_level: int, *, include_own: bool = True):
    """SQL-Bedingung auf ``StoredFile`` für Ausgänge ausserhalb der App (geteilte Links, Claude):
    die Datei selbst **und jeder Kontext**, in dem sie steht, liegen höchstens auf ``max_level`` -
    Protokollbilder und -exporte erben die Stufe ihres Protokolls, Abgabe-Dateien die ihres Auftrags.
    Strenger als die App-Regel «lesbar, wenn ein Kontext es erlaubt» (Plan 2.4): eine harte Grenze
    fragt, ob die Datei in *irgendeinem* Zusammenhang darüber liegt (K4, Security-Review)."""
    from sqlalchemy import and_, or_, select
    from sqlalchemy.orm import aliased

    from app.models import (
        Document, DocumentExport, DocumentFile, DocumentVersion, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolImage, StoredFile,
        SubmissionAssignment, SubmissionUpload, SubmissionUploadFile,
    )

    if max_level < 0:
        return false()
    too_high_protocol = effective_level_expr(Protocol) > max_level
    in_protocol_image = (
        select(ProtocolImage.id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(ProtocolImage.stored_file_id == StoredFile.id, too_high_protocol)
        .exists()
    )
    in_protocol_export = (
        select(DocumentFile.id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .join(Protocol, Protocol.id == Document.protocol_id)
        .where(DocumentFile.stored_file_id == StoredFile.id, too_high_protocol)
        .exists()
    )
    # Export-Datei (K9-Review): Stufe des Exports und die aktuelle seines Protokolls - ein später
    # hochgestuftes Protokoll nimmt seine Exporte mit
    export_protocol = aliased(Protocol)
    in_export = (
        select(DocumentExport.id)
        .outerjoin(export_protocol, export_protocol.id == DocumentExport.protocol_id)
        .where(
            DocumentExport.stored_file_id == StoredFile.id,
            or_(effective_level_expr(DocumentExport) > max_level, effective_level_expr(export_protocol) > max_level),
        )
        .exists()
    )
    in_assignment = (
        select(SubmissionUploadFile.id)
        .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
        .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
        .where(SubmissionUploadFile.stored_file_id == StoredFile.id, effective_level_expr(SubmissionAssignment) > max_level)
        .exists()
    )
    contexts = and_(~in_protocol_image, ~in_protocol_export, ~in_export, ~in_assignment)
    if not include_own:
        # Nur die Zusammenhänge (Vorprüfung vor dem Veröffentlichen, K9)
        return contexts
    return and_(effective_level_expr(StoredFile) <= max_level, contexts)


def public_clause(model: Any, tenant_id: int):
    """SQL-Bedingung für den Kanal ``public`` (hocX CMS, K9) auf einer Inhaltsart mit
    ``PublicationMixin``: Mandant, wirksame Stufe 0 und veröffentlicht. Für Dateien
    ``public_stored_file_clause`` (prüft zusätzlich jeden Zusammenhang)."""
    return Clearance.public(tenant_id).allows(model)


# Prüfpunkte, von denen ein Ausgang im Kanal ``public`` mindestens einen nennen muss
# (``public_links.register``): öffentlich heisst Stufe 0 UND veröffentlicht
PUBLIC_CHANNEL_GUARDS = (
    "app.services.content_access:public_clause",
    "app.services.content_access:public_stored_file_clause",
)

def in_confidential_album():
    """SQL-Bedingung auf ``StoredFile``: die Datei liegt in einem Album ihres Mandanten über «intern»
    (K5-Album-Standard: ab «vertraulich» gilt die Stufe des Albums für seine Bilder). Album-Einträge
    zeigen auf ``stored_file.public_id`` oder ``submission_upload_file.public_id``."""
    from sqlalchemy import or_, select

    from app.models import StoredFile
    from app.models.entities import PhotoAlbum, PhotoAlbumItem, SubmissionUploadFile

    return (
        select(PhotoAlbumItem.album_id)
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
        .where(
            PhotoAlbum.tenant_id == StoredFile.tenant_id,
            effective_level_expr(PhotoAlbum) > INTERNAL,
            or_(
                PhotoAlbumItem.file_id == StoredFile.public_id,
                PhotoAlbumItem.file_id.in_(
                    select(SubmissionUploadFile.public_id).where(SubmissionUploadFile.stored_file_id == StoredFile.id)
                ),
            ),
        )
        .exists()
    )


def public_stored_file_clause(tenant_id: int):
    """SQL-Bedingung auf ``StoredFile`` für den Kanal ``public`` (hocX CMS, K9): Datei des Mandanten,
    veröffentlicht, wirksame Stufe 0 und **jeder** Zusammenhang (Protokoll, Export, Abgabe-Auftrag)
    ebenfalls «öffentlich» (``stored_file_within``) - dieselbe harte Grenze wie für geteilte Links.
    Gelöschte Dateien blendet der Papierkorb-Hook aus."""
    from app.models import StoredFile

    # Zusätzlich kein Album über «intern» (K5-Album-Standard, 1.17 K9-O1)
    return Clearance.public(tenant_id).allows(StoredFile) & stored_file_within(PUBLIC) & ~in_confidential_album()
