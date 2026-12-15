"""Klassifizierung am Protokoll (hocX 1.15, Paket K3).

- **Gewählte Stufe** (``protocol.classification``): beim Anlegen aus der Sitzungsvorlage
  (``template.classification``), danach im offenen Protokoll änderbar. Hochstufen dürfen
  Bearbeitende (meetings.edit), Herabstufen nur mit Begründung, frischer Bestätigung mit dem
  zweiten Faktor (Step-up) und Audit. Auf «öffentlich» stuft K3 nicht (bewusster Schritt
  «veröffentlichen» folgt mit K4/K9). Ein abgeschlossenes Protokoll ändert seine Stufe nicht: das
  PDF trägt den Vermerk der Stufe (ein PDF je Stand) - Korrektur über Zurückstufen und erneutes
  Abschliessen.
- **Mindeststufe aus dem Inhalt** (``classification_min``): Bussen (Bussenliste, Anwesenheits- oder
  Pendenzenbussen, nur mit eingeschaltetem Bussen-System) und Personaldaten (Ein-/Austritte) machen
  ein Protokoll «vertraulich» - ausser die Organisation erlaubt die Ausnahme global und die Vorlage
  nutzt sie (``content_access.content_minimum``). Festgelegt beim Abschliessen (``apply_at_close``),
  damit die Protokollführung das offene Protokoll weiter bearbeiten kann; bis dahin zeigt die App die
  künftige Mindeststufe an. Bestand vor 1.15 (``classification_auto = false``) behält «intern».
- ``classification_content`` hält die Stufe des Inhalts ohne Ausnahme fest - Grundlage der
  Übersicht «Klassifizierungs-Abweichungen» (``deviations``).

Wer ein Protokoll lesen darf, entscheidet weiterhin allein ``ProtocolReadScope`` (Stufe ≤ Clearance,
Lesekreis, «Protokollführung bis vertraulich nur im Lesekreis").
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import Tenant
from app.models.entities import Protocol, Template
from app.services import content_access
from app.services.protocol_read_scope import FINAL_PROTOCOL_STATUS

# Elementtypen, deren Inhalt «vertraulich» verlangt, und der Grund dafür. Dieselbe Liste steht in
# der SQL-Funktion hocx_protocol_content_reasons (Migration 1100; Test vergleicht beides).
CONTENT_ELEMENT_TYPES: dict[str, str] = {"fine_list": "fines", "entry_exit": "personnel"}
REASONS: tuple[str, ...] = ("fines", "personnel")
# Stufen, die K3 am Protokoll wählen lässt (öffentlich erst mit «veröffentlichen», K4/K9)
SELECTABLE_LEVELS: tuple[int, ...] = (content_access.INTERNAL, content_access.CONFIDENTIAL)
MIN_REASON_LENGTH = 3


class ClassificationChangeError(ValueError):
    """Fachlicher Fehler beim Ändern der Stufe (Code für API und Oberfläche)."""

    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def content_reasons(db: Session, protocol_id: int) -> list[str]:
    """Gründe, aus denen der Inhalt «vertraulich» verlangt (``fines``, ``personnel``)."""
    reasons = db.scalar(text("SELECT public.hocx_protocol_content_reasons(:id)"), {"id": protocol_id})
    return [reason for reason in REASONS if reason in (reasons or [])]


def content_level(reasons: list[str]) -> int:
    return content_access.CONFIDENTIAL if reasons else content_access.PUBLIC


def _exception_flags(db: Session, protocol: Protocol) -> tuple[bool, bool]:
    tenant_allows = bool(db.scalar(select(Tenant.classification_sensitive_internal_allowed).where(Tenant.id == protocol.tenant_id)))
    template_allows = bool(db.scalar(
        select(Template.sensitive_content_internal).where(Template.id == protocol.template_id, Template.tenant_id == protocol.tenant_id)
    ))
    return tenant_allows, template_allows


def minimum_for(db: Session, protocol: Protocol, reasons: list[str]) -> int:
    """Mindeststufe, die der Inhalt ergibt (mit Ausnahme der Organisation und Vorlage)."""
    tenant_allows, template_allows = _exception_flags(db, protocol)
    return content_access.content_minimum(
        [content_level(reasons)], tenant_allows_internal=tenant_allows, template_allows_internal=template_allows,
    )


def image_level(db: Session, protocol_id: int) -> int:
    """Höchste eigene Stufe der Bilder im Protokoll (K5). Ein vertrauliches Bild wird über ein
    internes Protokoll nicht herabgestuft: beim Abschluss hebt es die Mindeststufe (keine Ausnahme
    der Organisation/Vorlage - die gilt nur für Bussen und Personaldaten)."""
    from app.models.entities import ProtocolElement, ProtocolElementBlock, ProtocolImage, StoredFile

    level = db.scalar(
        select(func.max(content_access.effective_level_expr(StoredFile)))
        .select_from(ProtocolImage)
        .join(StoredFile, StoredFile.id == ProtocolImage.stored_file_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol_id)
    )
    return min(int(level or 0), content_access.MAX_STORED_LEVEL)


def people_contact_level(db: Session, protocol_id: int) -> int:
    """Adresse, Telefon oder Geburtsdatum in einem Block «Personen anzeigen» (1.17, P4): «vertraulich»
    ohne Ausnahme der Organisation/Vorlage, wie vertrauliche Bilder. Die SQL-Funktion
    hocx_protocol_content_reasons erkennt nur Elementtypen und bleibt unverändert; ein eigener Grund in
    der Übersicht «Klassifizierungs-Abweichungen» entfällt, weil ohne Ausnahme keine Abweichung
    entstehen kann (die Mindeststufe deckt den Inhalt immer)."""
    from app.services import people_block_service

    return people_block_service.contact_level(db, protocol_id)


def apply_at_close(db: Session, protocol: Protocol) -> None:
    """Beim Abschliessen (in der Transaktion des Statuswechsels): Inhaltsstufe festhalten und - für
    Protokolle ab 1.15 - die Mindeststufe aus dem Inhalt setzen. Senkt eine frühere Mindeststufe nie
    (ein wieder geöffnetes Protokoll mit entfernten Bussen behält «vertraulich», bis jemand mit
    Begründung herabstuft)."""
    reasons = content_reasons(db, protocol.id)
    protocol.classification_content = content_level(reasons)
    if protocol.classification_auto:
        protocol.classification_min = max(int(protocol.classification_min or 0), minimum_for(db, protocol, reasons))
    images = image_level(db, protocol.id)
    if images > content_access.INTERNAL:
        # Vertrauliche Bilder (K5) gelten auch für Protokolle aus der Zeit vor 1.15
        protocol.classification_min = max(int(protocol.classification_min or 0), images)
    contacts = people_contact_level(db, protocol.id)
    if contacts > content_access.INTERNAL:
        # Kontaktdaten im Block «Personen anzeigen» (1.17, P4): immer «vertraulich», ohne Ausnahme
        protocol.classification_min = max(int(protocol.classification_min or 0), contacts)
    db.add(protocol)
    _neutralize_copies(db, protocol)


def _neutralize_copies(db: Session, protocol: Protocol) -> None:
    """Ab «vertraulich»: gespeicherte Postfach-Kopien zu Pendenzen und Bussen des Protokolls ohne
    Titel/Inhalt (K7, ``services/notification_classification.py``)."""
    from app.services import notification_classification

    level = content_access.effective_level(protocol.classification, protocol.classification_min)
    if not notification_classification.shows_details(level):
        notification_classification.neutralize_protocol(db, protocol.id)


@dataclass(frozen=True)
class ClassificationInfo:
    classification: int
    classification_min: int
    level: int
    reasons: list[str]
    # Mindeststufe, die beim (nächsten) Abschluss gilt; None = Bestand ohne automatische Mindeststufe
    projected_minimum: int | None
    exception_active: bool
    final: bool
    can_raise: bool
    can_lower: bool


def info(db: Session, user: CurrentUser, protocol: Protocol) -> ClassificationInfo:
    reasons = content_reasons(db, protocol.id)
    tenant_allows, template_allows = _exception_flags(db, protocol)
    projected = minimum_for(db, protocol, reasons) if protocol.classification_auto else None
    images = image_level(db, protocol.id)
    exception_active = bool(reasons and tenant_allows and template_allows)
    if images > content_access.INTERNAL:
        # Grund «images» (K5) nur für die Anzeige; die Ausnahme der Organisation betrifft ihn nicht
        reasons = [*reasons, "images"]
        projected = max(projected or 0, images)
    contacts = people_contact_level(db, protocol.id)
    if contacts > content_access.INTERNAL:
        # Grund «person_contacts» (P4) nur für die Anzeige, ebenfalls ohne Ausnahme
        reasons = [*reasons, "person_contacts"]
        projected = max(projected or 0, contacts)
    level = content_access.effective_level(protocol.classification, protocol.classification_min)
    final = protocol.status == FINAL_PROTOCOL_STATUS
    edits = user.can(P.MEETINGS_EDIT) and not final
    return ClassificationInfo(
        classification=int(protocol.classification),
        classification_min=int(protocol.classification_min),
        level=level,
        reasons=reasons,
        projected_minimum=projected,
        exception_active=exception_active,
        final=final,
        can_raise=edits and level < content_access.CONFIDENTIAL,
        can_lower=edits and int(protocol.classification) > max(content_access.INTERNAL, int(protocol.classification_min)),
    )


def change(db: Session, user: CurrentUser, protocol: Protocol, level: int, *, reason: str | None) -> tuple[int, int]:
    """Gewählte Stufe ändern (ohne Commit). Prüft Status, erlaubte Stufe und dass die Person das
    Protokoll danach noch lesen darf. Herabstufen verlangt Begründung; Step-up und Recht prüft die
    Route. Liefert (vorher, nachher) der gewählten Stufe."""
    from app.services.access_service import AccessService

    if level not in SELECTABLE_LEVELS:
        raise ClassificationChangeError("classification_level_invalid", 422)
    if protocol.status == FINAL_PROTOCOL_STATUS:
        raise ClassificationChangeError("classification_protocol_final")
    before = int(protocol.classification)
    if level < before and len((reason or "").strip()) < MIN_REASON_LENGTH:
        raise ClassificationChangeError("classification_reason_required", 422)
    # Nur wählen, was man selbst danach noch lesen darf (keine Selbstaussperrung, keine Stufe über
    # der eigenen Clearance)
    max_level, circle_level = AccessService.protocol_levels(user)
    new_level = content_access.effective_level(level, protocol.classification_min)
    in_circle = protocol.reading_circle_id is not None and protocol.reading_circle_id in set(
        AccessService().repository.circle_ids_for_user(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
    )
    if new_level > max_level and not (in_circle and new_level <= circle_level):
        raise ClassificationChangeError("classification_above_clearance", 403)
    protocol.classification = level
    db.add(protocol)
    _neutralize_copies(db, protocol)
    return before, level


def deviations(db: Session, tenant_id: int, *, limit: int = 200) -> list[Protocol]:
    """Übersicht «Klassifizierungs-Abweichungen»: Protokolle, deren Inhalt eine höhere Stufe verlangt
    als das Protokoll trägt - Ausnahme der Organisation/Vorlage oder Bestand vor 1.15. Nur
    abgeschlossene (dort ist die Inhaltsstufe festgehalten)."""
    level = func.greatest(Protocol.classification, Protocol.classification_min)
    return list(db.scalars(
        select(Protocol)
        .where(
            Protocol.tenant_id == tenant_id,
            Protocol.status == FINAL_PROTOCOL_STATUS,
            Protocol.classification_content > level,
        )
        .order_by(Protocol.protocol_date.desc(), Protocol.id.desc())
        .limit(limit)
    ))
