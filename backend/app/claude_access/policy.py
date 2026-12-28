"""Durchsetzung je Aufruf (Plan 4.1). Ein Modul, eine Reihenfolge:

1. Token gültig, nicht abgelaufen; Verbindung für diese Resource und einen zulässigen Client.
2. Verbindung ``active``, ``expires_at`` in der Zukunft.
3. Konto aktiv, Login erlaubt, nicht ausgetreten, gleicher Mandant, ``session_revoke_at`` nicht
   nach der Zustimmung; verlangt das Konto MFA und hat keinen Faktor: abgelehnt.
   -> Schritte 1-3 schlagen als ``None`` fehl (HTTP 401, Claude meldet die Person neu an).
4. Globaler Schalter an, Feature gebucht, Verein ``enabled``.
5. Person nicht gesperrt und (bei «nur ausgewählte») freigeschaltet.
   -> Schritte 4-5 ergeben ``Principal.blocked_reason``: jeder Werkzeugaufruf wird abgelehnt und
      protokolliert (keine Anmeldeschleife in Claude).
6. RLS binden.
7. Rechte kürzen (``rights.cut_user``).
8. Bereich: Vereins-Obergrenze ∧ Verbindung ∧ Leserecht (``Principal.area_denial``).
9. ``require_permission`` mit dem gekürzten Benutzer (in ``tools/registry.py``), dann Service.
10. Ausgabe nur über ``emit``: Prüfung der ausgegebenen Objekte gegen den Filter und gegen die
    Stufe (1.15, K4: höchstens «intern», ``Principal.clearance``), Rahmen gegen Prompt-Injection,
    Grössen- und Mengenlimits, Zugriffsprotokoll.

Rollen, Rechte und Features kommen bei jedem Aufruf frisch aus der Datenbank (build_current_user).
"""
from __future__ import annotations

import json
import secrets
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access import connections, settings_service, tokens
from app.claude_access.config_schema import ConnectionConfig, parse_stored
from app.claude_access.constants import AREA_PERMISSION, DATA_NOTICE, MAX_LIST_LIMIT, MAX_RESPONSE_CHARS
from app.claude_access.context import Budget, ToolContext
from app.claude_access.rights import cut_user
from app.claude_access.source_anchor import strip as strip_anchors
from app.core.config import settings
from app.core.features_generated import F
from app.core import passkey_policy
from app.core.mfa_policy import account_requires_mfa
from app.core.security import CurrentUser, build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AppUser, ClaudeConnection, Tenant, UserMfaFactor

_logger = logging.getLogger("hocx.claude_access")

# Connector (Plan 5): Listen höchstens 50, Antworten unter ca. 100 000 Zeichen
CONNECTOR_BUDGET = Budget(response_chars=MAX_RESPONSE_CHARS, list_rows=MAX_LIST_LIMIT)


@dataclass
class ConnectionPrincipal:
    """Werkzeug-Kontext des Claude-Connectors (``context.ToolContext``, Kanal ``connector``)."""

    connection: ClaudeConnection
    owner: AppUser
    # Gekürzter Benutzer: nur Leserechte der Allowlist (Schritt 7)
    user: CurrentUser
    config: ConnectionConfig
    caps: settings_service.TenantCaps
    tenant_name: str
    # Grund aus Schritt 4/5, der jeden Werkzeugaufruf sperrt (None = frei)
    blocked_reason: str | None = None
    # Limit-Reservierungen dieses Aufrufs (Bilder/Originale), die der Executor zurückbucht, wenn
    # nichts ausgeliefert wird (limits.Reservation, 1.10.2)
    reservations: list = field(default_factory=list, repr=False, compare=False)
    # Lesenachweise (context.ToolContext.read_proofs): der Connector hat keine - Listen gibt es nur im
    # Assistenten (1.17, Paket W)
    read_proofs: frozenset[str] = field(default=frozenset(), init=False)
    channel: str = field(default="connector", init=False)

    @property
    def tenant_id(self) -> int:
        return self.connection.tenant_id

    @property
    def limit_key(self) -> int:
        """Mengenlimits je Verbindung (Redis-Schlüssel wie bis 1.16)."""
        return self.connection.id

    @property
    def budget(self) -> Budget:
        return CONNECTOR_BUDGET

    @property
    def language(self) -> str:
        return self.owner.preferred_language or "de"

    @property
    def names_forced(self) -> bool:
        return bool(self.caps.force_name_masking)

    def tenant_allows(self, area: str) -> bool:
        return area in self.caps.areas

    def filters(self, area: str):
        """Filter der Verbindung für ``area`` (None = Bereich nicht gewählt)."""
        return getattr(self.config, area, None)

    def masker(self, db: Session):
        """Je Aufruf ein neuer Masker (Nummerierung «Person 1 …» je Antwort, wie bis 1.16)."""
        from app.claude_access.masking import masker_for_tenant

        return masker_for_tenant(db, self.tenant_id)

    def self_description(self) -> dict[str, Any]:
        return {"verein": self.tenant_name, "verbindung": self.connection.name,
                "gueltig_bis": self.connection.expires_at.isoformat()}

    def filter_summary(self, db: Session) -> dict[str, Any]:
        return connections.summary(db, self.tenant_id, self.connection.config)

    @property
    def clearance(self):
        """Höchste Stufe, die diese Verbindung je ausgibt (Kanal connector: «intern», nie über der
        Rolle). Vertrauliches geht nie über den Connector.

        Opt-in «vertraulich» (Plan F10, K8 1.16: nur vorbereitet, NICHT geöffnet): solange die harte
        Grenze aus K4 gilt (Katalog ``classification.channels.connector`` = 1, Test
        ``test_connector_cap_stays_internal``), bleibt es aus. Öffnen hiesse: Schalter der Organisation
        UND je Verbindung (Step-up, Hinweis auf Verarbeitung ausserhalb der EU), nur hier über eine
        eigene Obergrenze statt des Katalogwerts, dazu die RESTRICTIVE-Policies der Rolle
        ``hocx_connector`` (Migrationen 1220, 1240) anpassen und die Sicherheitsseite nachführen; der
        KI-Assistent hat seit 1.17 eine eigene Rolle (``hocx_assistant``, Migration 1620) und ist davon
        nicht betroffen -
        Finanzen und Personendaten bleiben auch dann ausgeschlossen (Allowlist)."""
        from app.services.content_access import clearance_for

        return clearance_for(self.user, "connector")

    def area_denial(self, area: str) -> str | None:
        """Warum ``area`` gerade nicht abrufbar ist (None = erlaubt)."""
        if self.blocked_reason is not None:
            return self.blocked_reason
        if getattr(self.config, area, None) is None:
            return "area_not_in_connection"
        if area not in self.caps.areas:
            return "area_capped"
        if not self.user.can(AREA_PERMISSION[area]):
            return "permission_missing"
        return None

    @property
    def originals_allowed(self) -> bool:
        photos = self.config.photos
        return bool(photos is not None and photos.allow_originals and self.caps.allow_photo_originals)

    @property
    def mask_names(self) -> bool:
        """Maskierung im Bereich Protokolle (Fotos, Übersicht und Vorschau nutzen diesen Wert)."""
        return self.mask_names_for("protocols")

    def mask_names_for(self, area: str) -> bool:
        """Namensmaskierung eines Bereichs: vom Verein erzwungen oder in der Verbindung gewählt
        (fehlt der Bereich oder das Feld: an)."""
        filters = getattr(self.config, area, None)
        return self.caps.force_name_masking or filters is None or bool(getattr(filters, "mask_names", True))


# Bis 1.16 hiess der Connector-Kontext ``Principal`` (Tests, Vorschau, Download-Links)
Principal = ConnectionPrincipal


def _account_ok(db: Session, owner: AppUser | None, connection: ClaudeConnection) -> bool:
    if owner is None or not owner.is_active or not owner.login_enabled or owner.has_left:
        return False
    if owner.tenant_id != connection.tenant_id:
        return False
    return not connections.session_revoked_since(owner, connection)


def resolve(db: Session, access_token: str | None, *, now: datetime | None = None) -> Principal | None:
    """Schritte 1-8. ``None`` für jeden Grund aus 1-3 gleich (kein Orakel)."""
    now = now or datetime.now(UTC)
    row = tokens.find(db, access_token, "access")
    if row is None or row.expires_at <= now:
        return None
    return resolve_connection(db, row.connection_id, now=now)


def resolve_connection(db: Session, connection_id: int, *, now: datetime | None = None) -> Principal | None:
    """Schritte 2-8 ohne Zugriffs-Token: für Download-Links (1.11), die an eine Verbindung gebunden
    sind. Gleiche Prüfungen wie bei jedem Werkzeugaufruf; ``None`` = Verbindung/Konto nicht gültig."""
    now = now or datetime.now(UTC)
    connection = db.get(ClaudeConnection, connection_id)
    if connection is None or connection.status != "active" or connection.expires_at <= now:
        return None
    if not settings.claude_resource_url or connection.resource != settings.claude_resource_url:
        return None
    if connection.client_id not in settings.claude_allowed_client_id_set:
        return None
    owner = db.get(AppUser, connection.user_id)
    if not _account_ok(db, owner, connection):
        return None
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, connection.tenant_id):  # zur Löschung vorgemerkt (1.13)
        return None
    config = parse_stored(connection.config)
    if config is None:
        return None
    full_user = build_current_user(db, owner)
    if full_user.current_tenant_id != connection.tenant_id:
        return None
    # Nur id/user_id lesen (Rolle hocx_connector hat keine Rechte auf die Faktor-Geheimnisse, 0371)
    has_factor = bool(db.scalar(select(select(UserMfaFactor.id).where(UserMfaFactor.user_id == owner.id).exists())))
    if not has_factor and account_requires_mfa(
        db, owner.id, permissions=full_user.permissions, tenant_id=full_user.current_tenant_id, role_requires_mfa=full_user.role_requires_mfa,
    ):
        return None
    # Passkey-Pflicht (1.15, P4): ein Pflicht-Konto ohne Passkey nach Ablauf der Frist bzw. unter
    # der festen Regel liest auch über Claude nichts, bis es in hocX einen Passkey eingerichtet hat.
    # Bewusst Sperrgrund statt 401: sonst Anmeldeschleife in Claude (Zustimmung lief über die Web-Sitzung).
    passkey_due = passkey_policy.setup_due_read_only(
        db, owner, permissions=full_user.permissions, role_requires_passkey=full_user.role_requires_passkey, now=now,
    )
    # Schritt 6: ab hier sieht die Session nur noch diesen Mandanten
    bind_tenant_scope(db, connection.tenant_id)
    caps = settings_service.tenant_caps(db, connection.tenant_id)
    blocked = None
    if passkey_due:
        blocked = PASSKEY_SETUP_DUE
    elif not settings_service.platform_enabled(db):
        blocked = "platform_disabled"
    elif not full_user.has_feature(F.CLAUDE_ACCESS):
        blocked = "feature_not_booked"
    elif not caps.enabled:
        blocked = "tenant_disabled"
    else:
        state = settings_service.user_state(db, connection.tenant_id, owner.id)
        if state == "blocked":
            blocked = "user_blocked"
        elif not settings_service.user_effectively_allowed(caps, state):
            blocked = "user_not_allowed"
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == connection.tenant_id)) or ""
    return Principal(connection=connection, owner=owner, user=cut_user(full_user), config=config, caps=caps,
                     tenant_name=tenant_name, blocked_reason=blocked)


# ── Ausgabe ───────────────────────────────────────────────────────────────


# Sperrgrund Passkey-Pflicht (1.15) und Text für Claude (executor)
PASSKEY_SETUP_DUE = "passkey_setup_due"
PASSKEY_SETUP_DUE_MESSAGE = "Für dieses Konto ist ein Passkey Pflicht. Bitte in hocX anmelden und den Passkey einrichten, danach funktioniert der Zugriff wieder."


class ToolDenied(Exception):
    """Ablehnung mit festem Grund; Text für Claude ohne Details (kein Orakel)."""

    def __init__(self, reason: str, message: str = "Dieser Abruf ist für diese Verbindung nicht freigegeben.") -> None:
        super().__init__(reason)
        self.reason = reason
        self.message = message


class NotFound(ToolDenied):
    """Fremde, nicht existierende und ausgefilterte IDs - wortgleich dieselbe Antwort."""

    MESSAGE = "Nicht gefunden oder für diese Verbindung nicht freigegeben."

    def __init__(self) -> None:
        super().__init__("not_found", self.MESSAGE)


BUSY_MESSAGE = "hocX ist gerade ausgelastet, bitte gleich nochmals versuchen."


class Busy(ToolDenied):
    """Kein Bildplatz bzw. keine DB-Verbindung frei (1.10.2): vorübergehend, kein Fehler im Werkzeug.
    Der Executor protokolliert ``limited``/``busy`` und bucht die Reservierungen zurück."""

    def __init__(self) -> None:
        super().__init__("busy", BUSY_MESSAGE)


@dataclass
class Output:
    """Ergebnis eines Werkzeugs vor ``emit``: strukturierte Daten, optional Markdown-Inhalt und
    Bilder. ``items`` sind (area, public_id) aller ausgegebenen Objekte für die Nachprüfung."""

    data: dict[str, Any]
    area: str | None = None
    items: list[tuple[str, uuid.UUID]] = field(default_factory=list)
    content_markdown: str | None = None
    images: list[tuple[bytes, str]] = field(default_factory=list)  # (bytes, mime)


@dataclass
class Emitted:
    text: str
    images: list[tuple[bytes, str]]
    bytes_out: int
    object_ids: list[uuid.UUID]


# Nachprüfung je Bereich: liefert die Teilmenge der IDs, die der Filter erlaubt (sources/*)
Verifier = Callable[[Session, ToolContext, list[uuid.UUID]], set[uuid.UUID]]
VERIFIERS: dict[str, Verifier] = {}


def register_verifier(area: str, verifier: Verifier) -> None:
    VERIFIERS[area] = verifier


def outgoing_anonymizer(db: Session, principal: ToolContext):
    """Pseudonymisierer (ANON) für Ergebnisse an einen externen KI-Anbieter: Kanal ``assistant``
    immer; fehlt er oder ist es nicht ``anon.Pseudonymizer``, wird nichts ausgegeben (fail closed).
    Der Connector (Kanal ``connector``) maskiert wie bis 1.16 über seine Verbindung."""
    if principal.channel != "assistant":
        return None
    from app.claude_access.anon import Pseudonymizer

    try:
        anon = principal.masker(db)
    except RuntimeError:
        anon = None
    if not isinstance(anon, Pseudonymizer):
        _logger.error("assistant: Werkzeugergebnis ohne Pseudonymisierung verworfen")
        raise ToolDenied("anon_missing", "Datenfragen sind gerade nicht verfügbar.")
    return anon


def emit(db: Session, principal: ToolContext, output: Output) -> Emitted:
    """Prüft jedes Objekt erneut gegen den Filter seines Bereichs, rahmt Inhalte, kürzt auf das
    Grössenlimit und zählt Text/Bilder gegen die Tageslimits. Wirft NotFound, wenn ein Objekt
    durch die Nachprüfung fällt (Programmfehler in einer Quelle - lieber nichts als zu viel)."""
    from app.claude_access import limits

    by_area: dict[str, list[uuid.UUID]] = {}
    for area, public_id in output.items:
        by_area.setdefault(area, []).append(public_id)
    for area, ids in by_area.items():
        if principal.area_denial(area) is not None:
            raise ToolDenied("area_denied")
        verifier = VERIFIERS.get(area)
        if verifier is None:
            raise ToolDenied("no_verifier")
        allowed = verifier(db, principal, ids)
        if not set(ids) <= allowed:
            _logger.error("claude-connector: Nachprüfung verwirft Objekte (Bereich %s)", area)
            raise NotFound()
        if not set(ids) <= classification_allowed(db, principal, area, ids):
            # Harte Grenze K4: eine Quelle hat etwas über «intern» geliefert - lieber nichts
            _logger.error("claude-connector: Stufe über der Obergrenze (Bereich %s)", area)
            raise NotFound()
    # ANON (1.17): Kanal assistant - jedes Werkzeugergebnis zentral pseudonymisiert, auch was eine
    # Quelle schon maskiert hat (Tokens bleiben) oder vergessen hätte. Fehlt ANON: nichts senden.
    anon = outgoing_anonymizer(db, principal)
    if anon is not None and output.images:
        # Bilder lassen sich nicht pseudonymisieren - der Kanal assistant gibt keine aus
        raise ToolDenied("anon_images", "Bilder sind für Datenfragen nicht verfügbar.")
    data = output.data
    annotate = getattr(principal, "annotate_output", None) if anon is not None else None
    if annotate is not None:
        # A2: Kennungen je Frage für Quellen-Chips und Zahlen-Karte (vor ANON, siehe annotate_output)
        data = annotate(data)
    # Fundstellen-Anker (1.19, Rohtext aus der Datenbank) gehen nie hinaus - in keinem Kanal
    data = strip_anchors(data)
    data = anon.mask_data(data) if anon is not None else data
    content_markdown = output.content_markdown
    if anon is not None and content_markdown is not None:
        content_markdown = anon.mask(content_markdown)
    payload = json.dumps(data, ensure_ascii=False, default=str)
    if anon is not None:
        payload = anon.render(payload)
        content_markdown = anon.render(content_markdown) if content_markdown is not None else None
    parts = [f"[hocX] {DATA_NOTICE}", "Metadaten (JSON):", payload]
    # Zufällige Kennung je Antwort: Text aus den Daten (z. B. Einreichungen Aussenstehender) kann den
    # Ende-Marker nicht vorwegnehmen und danach scheinbare Anweisungen platzieren (Prompt-Injection).
    frame = secrets.token_hex(6)
    end_marker = f"----- ENDE DATEN AUS HOCX [{frame}] -----"
    if content_markdown is not None:
        parts += [f"----- BEGINN DATEN AUS HOCX [{frame}] -----", content_markdown, end_marker]
    text = "\n".join(parts)
    max_chars = principal.budget.response_chars
    if len(text) > max_chars:
        text = text[: max_chars - 200] + "\n[… gekürzt: Antwort zu lang - bitte Abschnitt/offset nutzen]\n" + end_marker
    # Bilder/Originale zählen die Quellen schon vor dem Laden (sources.photos.reserve_images)
    limits.consume(principal.limit_key, text_chars=len(text))
    if anon is not None:
        # Nur was nach dem Kürzen und nach der Limitprüfung wirklich hinausgeht, darf später
        # zurückersetzt werden
        anon.deliver(text)
        record = getattr(principal, "record_emitted", None)
        if record is not None:
            # Verlauf (1630): ausgelieferte Objekte für die erneute Prüfung beim Öffnen
            record(output.items)
    image_bytes = sum(len(data) for data, _ in output.images)
    return Emitted(text=text, images=output.images, bytes_out=len(text.encode("utf-8")) + image_bytes,
                   object_ids=[public_id for _, public_id in output.items])


def classification_allowed(db: Session, principal: ToolContext, area: str, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Teilmenge von ``ids`` höchstens auf der Stufe des Kanals (K4; connector und assistant: «intern»). Unabhängig von den
    Quellen (die schon filtern) - eine zweite Prüfung jedes ausgegebenen Objekts in ``emit``.
    Pendenzen erben die Stufe ihres Protokolls, Abgaben die des Auftrags; Dateien und Fotos tragen
    ihre eigene. Unbekannter Bereich: nichts (fail closed)."""
    from sqlalchemy import literal, or_
    from sqlalchemy.orm import aliased

    from app.models import Event, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, StoredFile, SubmissionAssignment

    from app.services.content_access import INTERNAL as INTERNAL_LEVEL, stored_file_within

    unique = list(dict.fromkeys(ids))
    if not unique:
        return set()
    clearance = principal.clearance
    tenant_id = principal.tenant_id

    def files() -> set[uuid.UUID]:
        # Datei und jeder Kontext (Protokoll, Auftrag) höchstens auf der Stufe der Verbindung
        return set(db.scalars(select(StoredFile.public_id).where(
            StoredFile.public_id.in_(unique), StoredFile.tenant_id == tenant_id, stored_file_within(clearance.max_level),
        )))

    if area in ("photos", "files"):
        return files()
    if area == "protocols":
        return set(db.scalars(select(Protocol.public_id).where(Protocol.public_id.in_(unique), clearance.allows(Protocol))))
    if area == "events":
        return set(db.scalars(select(Event.public_id).where(Event.public_id.in_(unique), clearance.allows(Event))))
    if area == "todos":
        protocol_ok = (
            select(ProtocolElementBlock.id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .where(ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id, clearance.allows(Protocol))
            .exists()
        )
        # Freie Pendenzen sind fest «intern» (F8); aus Protokollen erben sie dessen Stufe
        free_ok = ProtocolTodo.protocol_element_block_id.is_(None) & literal(clearance.can_see(INTERNAL_LEVEL, tenant_id=tenant_id))
        # Pendenzen aus Abgaben erben zusätzlich die Stufe des Auftrags (todo_levels)
        assignment = aliased(SubmissionAssignment)
        submission_ok = or_(ProtocolTodo.submission_assignment_id.is_(None), select(assignment.id).where(
            assignment.id == ProtocolTodo.submission_assignment_id, clearance.allows(assignment)).exists())
        return set(db.scalars(select(ProtocolTodo.public_id).where(
            ProtocolTodo.public_id.in_(unique), ProtocolTodo.tenant_id == tenant_id, or_(free_ok, protocol_ok), submission_ok,
        )))
    if area == "submissions":
        assignments = set(db.scalars(select(SubmissionAssignment.public_id).where(
            SubmissionAssignment.public_id.in_(unique), clearance.allows(SubmissionAssignment))))
        return assignments | files()
    if area == "projects":
        # Projekte (1.19, P9) tragen ihre eigene Stufe (ClassificationMixin), wie Termine
        from app.models.project_entities import Project

        return set(db.scalars(select(Project.public_id).where(Project.public_id.in_(unique), clearance.allows(Project))))
    if area == "access":
        # Personen (Zugriffe anderer, 1.19) haben keine Einstufung; die Nachprüfung (Schutzregel 1) entscheidet
        return set(unique)
    return set()


def elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
