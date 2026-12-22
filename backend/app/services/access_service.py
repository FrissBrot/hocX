from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, false, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import (
    PhotoAlbum,
    PhotoAlbumItem,
    PhotoAlbumTenantShare,
    Protocol,
    ProtocolTodo,
    ProtocolTodoAssignee,
    StoredFile,
    Template,
)
from app.repositories.access_repository import AccessRepository, stored_file_protocol_links
from app.services import content_access, context_visibility_service, todo_visibility
from app.services.protocol_read_scope import FINAL_PROTOCOL_STATUS, ProtocolReadScope
from app.services.todo_visibility import TodoReadScope

__all__ = ["FINAL_PROTOCOL_STATUS", "PROTOCOL_CONTEXT_SOURCES", "AccessService", "ProtocolReadScope"]


# Quellen der Dateiübersicht, deren Zeile den Kontext eines bestimmten Protokolls trägt (ref_id =
# Protokoll-ID): Nummer, Titel, Blocktitel - nur sichtbar, wenn genau dieses Protokoll lesbar ist.
PROTOCOL_CONTEXT_SOURCES = ("protocol_image", "protocol_export")


def protocol_file_clause(file_id_column, scope: ProtocolReadScope):
    """SQL-Bedingung für Dateilisten: die Datei hängt an keinem Protokoll oder an mindestens einem
    lesbaren - wie die Einzelprüfung (_ensure_role_can_read_stored_file)."""
    links = stored_file_protocol_links()
    linked = exists(select(links.c.stored_file_id).where(links.c.stored_file_id == file_id_column))
    readable_link = exists(
        select(links.c.stored_file_id).where(links.c.stored_file_id == file_id_column, scope.readable(links.c.protocol_id))
    )
    return or_(~linked, readable_link)


def protocol_unreadable_link_clause(file_id_column, scope: ProtocolReadScope):
    """Die Datei hängt (auch) an einem Protokoll, das das Konto nicht lesen darf."""
    links = stored_file_protocol_links()
    return exists(
        select(links.c.stored_file_id).where(links.c.stored_file_id == file_id_column, ~scope.readable(links.c.protocol_id))
    )


def protocol_context_clause(source_column, ref_id_column, scope: ProtocolReadScope):
    """Zeilen mit Protokollkontext (Bild/Export) nur für lesbare Protokolle: ein übernommenes Bild
    erscheint so nie mit Nummer/Blocktitel eines nicht lesbaren Entwurfs."""
    return or_(source_column.notin_(PROTOCOL_CONTEXT_SOURCES), scope.readable(ref_id_column))


def protocol_overview_clause(union_query, scope: ProtocolReadScope):
    """Beides für eine Zeile der Dateiübersicht (StoredFileRepository._overview_query). Fotos eines
    Partners in einem geteilten Album folgen der Album-Freigabe (wie in der Einzelprüfung) und
    kommen ohnehin ohne Kontext des Besitzers (FileService.list_tenant_files)."""
    if scope.tenant_id is None:
        return false()
    return or_(
        union_query.c.tenant_id != scope.tenant_id,
        and_(
            protocol_file_clause(union_query.c.id, scope),
            protocol_context_clause(union_query.c.source, union_query.c.ref_id, scope),
            # Klassifizierung (K5): eigene Stufe der Datei/ihres Auftrags bis zur Clearance des
            # Scopes (dieselbe Regel wie die Einzelprüfung file_classification.file_allows);
            # Partner-Dateien begrenzt StoredFileRepository._overview_query auf «intern»
            content_access.stored_file_app_clause(union_query.c.id, scope.max_level),
        ),
    )


class AccessService:
    def __init__(self, repository: AccessRepository | None = None) -> None:
        self.repository = repository or AccessRepository()

    def sees_all_protocols(self, user: CurrentUser) -> bool:
        """Entwürfe und alle Protokolle des eigenen Mandanten (meetings.read_drafts, enthalten in
        meetings.edit) - ohne Einschränkung durch die Teilnehmer-Zuordnung."""
        return user.can(P.MEETINGS_READ_DRAFTS)

    def _is_restricted_reader(self, db: Session, user: CurrentUser) -> bool:
        """Eingeschränkter Leser (Ressourcenregel R3): ohne meetings.read_drafts, aber als
        Teilnehmer bestimmten Vorlagen zugeordnet (user_template_access/user_protocol_access,
        abgeleitet über sync_user_access_from_participants) - sieht nur diese."""
        return bool(
            not self.sees_all_protocols(user)
            and user.current_tenant_id is not None
            and self.repository.has_scoped_access(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
        )

    def is_restricted_reader(self, db: Session, user: CurrentUser) -> bool:
        """Public counterpart to _is_restricted_reader for callers outside this service (e.g.
        routes deciding what to pass down to a listing helper) - avoids reaching across the
        module boundary into a name-mangled internal."""
        return self._is_restricted_reader(db, user)

    def protocol_visibility(self, db: Session, user: CurrentUser) -> Callable[[Any], bool]:
        """Welche Protokolle ein Benutzer sehen darf, als Filter für Listen (Objekte mit ``id`` und
        ``status``) - dieselbe Regel wie can_read_protocol für Einzelabrufe: mit
        meetings.read_drafts alle, eingeschränkte Leser nur zugewiesene (jeden Status), übrige
        Leser nur abgeschlossene. Protokolle mit Lesekreis nur abgeschlossen und nur für Mitglieder des Kreises (K2). Die
        Objekte brauchen dafür ``reading_circle_id``. Ohne meetings.read keine."""
        scope = self.protocol_read_scope(db, user)
        if scope is None:
            return lambda protocol: True
        return scope.allows

    @staticmethod
    def protocol_levels(user: CurrentUser) -> tuple[int, int]:
        """Klassifizierung (K3): (max_level, circle_level) für Protokolle. max_level = Clearance im
        Kanal app (Rollen-Höchststufe, ab «vertraulich» nur mit MFA-Nachweis der Sitzung; der
        Connector baut sein Konto ohne MFA-Nachweis und bleibt so bei «intern»). circle_level:
        «Protokollführung bis vertraulich nur im Lesekreis» - wer Sitzungen bearbeitet und die
        Sitzung mit MFA bestätigt hat, liest in eigenen Lesekreisen bis «vertraulich»."""
        clearance = content_access.clearance_for(user, "app")
        circle_level = content_access.NO_LEVEL
        if user.can(P.MEETINGS_EDIT) and getattr(user, "mfa_verified", False):
            circle_level = content_access.CONFIDENTIAL
        return clearance.max_level, max(circle_level, clearance.max_level)

    def protocol_read_scope(self, db: Session, user: CurrentUser) -> ProtocolReadScope | None:
        """can_read_protocol als Filter für SQL-Listen (Dateiübersicht, Suche, Zahlen): ``None`` =
        alle Protokolle des eigenen Mandanten lesbar, sonst ein ProtocolReadScope."""
        max_level, circle_level = self.protocol_levels(user)
        if not user.can(P.MEETINGS_READ) or user.current_tenant_id is None:
            # Stufe auch ohne Protokoll-Leserecht: die Dateiübersicht begrenzt damit die eigene
            # Stufe der Dateien (K5, protocol_overview_clause)
            return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="none", max_level=max_level)
        if self.sees_all_protocols(user) and max_level >= content_access.MAX_STORED_LEVEL:
            return None
        # Lesekreise (K2): Kreise, in denen das Konto direkt oder über eine Rolle steht - eine
        # Abfrage je Scope; ein Protokoll mit Kreis entscheidet allein über diese Mitgliedschaft
        circle_ids = frozenset(self.repository.circle_ids_for_user(db, user_id=user.user_id, tenant_id=user.current_tenant_id))
        levels = {"max_level": max_level, "circle_level": circle_level}
        if self.sees_all_protocols(user):
            # Entwürfe ansehen, aber nicht jede Stufe (K3): alle Protokolle bis zur Stufe
            return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="drafts", circle_ids=circle_ids, **levels)
        if self._is_restricted_reader(db, user):
            ids = self.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
            return ProtocolReadScope(
                tenant_id=user.current_tenant_id, mode="assigned", protocol_ids=frozenset(ids), circle_ids=circle_ids, **levels,
            )
        return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="final", circle_ids=circle_ids, **levels)

    def agenda_item_scope(self, db: Session, user: CurrentUser) -> ProtocolReadScope | None:
        """Welche Anliegen (agenda_item) ein Konto sieht, zusätzlich zur Vorlagen-Regel
        (readable_template_ids). ``None`` = keine Einschränkung über das Protokoll: mit
        meetings.read_drafts alle, eingeschränkte Leser wie bisher alle ihrer Vorlagen (sie sehen
        auch die offenen Protokolle dieser Vorlagen). Übrige Leser nur Anliegen, die an ein
        lesbares (abgeschlossenes) Protokoll gebunden sind - offene und wartende Anliegen sind
        Inhalt nicht abgeschlossener Sitzungen (1.12.2, dieselbe Regel wie die Protokollliste)."""
        scope = self.protocol_read_scope(db, user)
        if scope is None or scope.mode in ("assigned", "drafts"):
            # Offene Anliegen bleiben sichtbar; gebundene filtert filter_readable_agenda_items nach
            return None
        return scope

    def can_read_agenda_item(self, db: Session, user: CurrentUser, *, template_id: int, protocol_id: int | None) -> bool:
        """Einzelprüfung zu agenda_item_scope + Vorlagen-Regel."""
        if not self.can_read_template(db, user, template_id):
            return False
        scope = self.protocol_read_scope(db, user)
        if scope is None:
            return True
        if scope.mode in ("assigned", "drafts") and protocol_id is None:
            # Offene Anliegen der eigenen Vorlagen; gebundene folgen dem Protokoll (Lesekreis, K2).
            # Vorlage mit Standard-Lesekreis bzw. höherer Stufe (K3): nur für Kreis/Stufe
            return self._open_agenda_template_allows(db, user, scope, template_id)
        return protocol_id is not None and self.can_read_protocol(db, user, protocol_id)

    def _open_agenda_template_allows(self, db: Session, user: CurrentUser, scope: ProtocolReadScope, template_id: int) -> bool:
        """Offenes (noch nicht gebundenes) Anliegen einer Vorlage (K2-Rest, K3): gehört die Vorlage
        zu einem Lesekreis, sieht es ausserhalb des Kreises nur, wer Entwürfe ansieht; die Stufe der
        Vorlage (Standard ihrer Protokolle) muss in der Clearance liegen. Dieselbe Regel wie die
        künftigen Protokolle dieser Vorlage."""
        row = db.execute(
            select(Template.default_reading_circle_id, Template.classification).where(
                Template.id == template_id, Template.tenant_id == user.current_tenant_id,
            )
        ).one_or_none()
        if row is None:
            return False
        circle_id, level = row
        in_circle = circle_id is not None and circle_id in scope.circle_ids
        if scope.max_level is not None and level > scope.max_level and not (in_circle and level <= scope.circle_level):
            return False
        return circle_id is None or in_circle or scope.mode == "drafts"

    def filter_readable_agenda_items(self, db: Session, user: CurrentUser, items: list) -> list:
        """Nachfilter zur Liste (agenda_item_scope lässt eingeschränkten Lesern alle Anliegen ihrer
        Vorlagen): an ein Protokoll gebundene Anliegen nur, wenn das Protokoll lesbar ist - ein
        Protokoll mit Lesekreis ohne Mitgliedschaft öffnet die Zuordnung zur Vorlage nicht (K2)."""
        scope = self.protocol_read_scope(db, user)
        if scope is None:
            return items
        bound = {item.protocol_id for item in items if item.protocol_id is not None}
        readable = set(db.scalars(select(Protocol.id).where(Protocol.id.in_(sorted(bound)), scope.condition(Protocol)))) if bound else set()
        open_templates = {item.template_id for item in items if item.protocol_id is None}
        open_ok = {template_id for template_id in open_templates if self._open_agenda_template_allows(db, user, scope, template_id)}
        return [
            item for item in items
            if (item.protocol_id is None and (item.template_id in open_ok or item.created_by == user.user_id))
            or item.protocol_id in readable
        ]

    def readable_template_ids(self, db: Session, user: CurrentUser) -> set[int] | None:
        """Sitzungsvorlagen, die ein eingeschränkter Leser sehen darf; ``None`` = alle des Mandanten."""
        if not self._is_restricted_reader(db, user):
            return None
        return set(self.repository.list_template_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id))

    def can_read_template(self, db: Session, user: CurrentUser, template_id: int) -> bool:
        if not user.can(P.MEETINGS_READ) or user.current_tenant_id is None:
            return False
        # Immer nur im EIGENEN Mandanten - früher gab es hier ein unbedingtes True, mit dem jede
        # Rolle über eine erratene ID Vorlagen anderer Mandanten lesen konnte.
        if self.repository.tenant_id_for_template(db, template_id=template_id) != user.current_tenant_id:
            return False
        if not self._is_restricted_reader(db, user):
            return True
        template_ids = self.repository.list_template_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
        return template_id in template_ids

    def can_read_protocol(self, db: Session, user: CurrentUser, protocol_id: int) -> bool:
        if not user.can(P.MEETINGS_READ) or user.current_tenant_id is None:
            return False
        row = self.repository.tenant_and_status_for_protocol(db, protocol_id=protocol_id)
        if row is None or row.tenant_id != user.current_tenant_id:
            return False
        # Dieselbe Regel wie die Listen (ProtocolReadScope.allows): eingeschränkte Leser die
        # zugeordneten, übrige Leser nur abgeschlossene (RBAC-Analyse S-2); ein Protokoll mit
        # Lesekreis nur abgeschlossen und nur für Mitglieder des Kreises (K2).
        scope = self.protocol_read_scope(db, user)
        return scope is None or scope.allows(row)

    def reading_circle_membership(self, db: Session, user: CurrentUser, protocol_id: int) -> bool | None:
        """Lesekreis eines Protokolls aus Sicht von ``user``: None = kein Lesekreis (bisherige Regel),
        True/False = Mitglied ja/nein (direkt oder über eine Rolle). Schnittstelle für K3 (PDF,
        Klassifizierung); nur im eigenen Mandanten."""
        row = self.repository.tenant_and_status_for_protocol(db, protocol_id=protocol_id)
        if row is None or row.tenant_id != user.current_tenant_id or row.reading_circle_id is None:
            return None
        circles = self.repository.circle_ids_for_user(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
        return row.reading_circle_id in circles

    def ensure_can_read_template(self, db: Session, user: CurrentUser, template_id: int) -> None:
        if not self.can_read_template(db, user, template_id):
            # 404 wie bei einer unbekannten Vorlage: keine Auskunft, dass es sie gibt (SECURITY-RULES 1.6)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    def ensure_can_read_protocol(self, db: Session, user: CurrentUser, protocol_id: int, *, detail: str = "Protocol not found") -> None:
        """404 statt 403: Wer ein Protokoll (z. B. einen Entwurf oder ein nicht zugeordnetes)
        nicht lesen darf, erfährt auch nicht, dass es existiert (SECURITY-RULES 1.6). ``detail``
        ist dieselbe Meldung wie bei einer unbekannten ID der aufrufenden Route."""
        if not self.can_read_protocol(db, user, protocol_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)

    def ensure_can_read_protocol_element(self, db: Session, user: CurrentUser, protocol_element_id: int) -> None:
        protocol_id = self.repository.protocol_id_for_element(db, protocol_element_id=protocol_element_id)
        if protocol_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol element not found")
        self.ensure_can_read_protocol(db, user, protocol_id, detail="Protocol element not found")

    def ensure_can_read_protocol_block(self, db: Session, user: CurrentUser, protocol_element_block_id: int) -> None:
        protocol_id = self.repository.protocol_id_for_block(db, protocol_element_block_id=protocol_element_block_id)
        if protocol_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol block not found")
        self.ensure_can_read_protocol(db, user, protocol_id, detail="Protocol block not found")

    def todo_read_scope(self, db: Session, user: CurrentUser) -> TodoReadScope:
        """Welche Pendenzen ``user`` sehen darf - die EINE Regel (app/services/todo_visibility.py)
        für Listen, Zählungen, Statistik, Kalender, Suche, Connector und Einzelabrufe (1.14)."""
        return todo_visibility.todo_read_scope(db, user)

    def can_read_todo(self, db: Session, user: CurrentUser, todo_id: int) -> bool:
        return todo_visibility.can_read_todo(db, self.todo_read_scope(db, user), todo_id)

    def ensure_can_read_todo(self, db: Session, user: CurrentUser, todo_id: int) -> None:
        """Einzelabruf mit derselben Regel wie GET /todos (todo_read_scope): Pendenzen aus
        Protokollen folgen dem Protokoll (1.12.2, B-5), Pendenzen ohne Protokoll sieht ohne «Alle
        Pendenzen sehen» nur, wer zugewiesen ist, sie erstellt hat oder ihre Quelle (Abgabe bzw.
        Aufgabenpaket) verwaltet. 404 wie bei einer unbekannten ID (kein Existenz-Orakel,
        SECURITY-RULES 1.6)."""
        if not self.can_read_todo(db, user, todo_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Todo not found")

    def _todo_assignee_user_ids(self, db: Session, todo: ProtocolTodo) -> set[int]:
        """Seit der Identitätsvereinheitlichung (0108) sind Teilnehmende und Konten dieselbe
        ID - zugewiesen ist man als Konto, als Hauptverantwortliche oder als eine von mehreren
        Verantwortlichen (protocol_todo_assignee, z. B. aus einem Aufgabenpaket)."""
        ids = {todo.assigned_user_id, todo.assigned_participant_id}
        ids.update(db.scalars(select(ProtocolTodoAssignee.participant_id).where(ProtocolTodoAssignee.protocol_todo_id == todo.id)))
        ids.discard(None)
        return ids

    def ensure_can_read_stored_file(self, db: Session, user: CurrentUser, stored_file_id: int, *, allow_context_grant: bool = True) -> None:
        """Lesen einer Datei (Inhalt, Vorschau, Download, Metadaten): Rollenrechte je Kontext,
        zusätzlich Kontext-Freigaben (Plan «Berechtigungen», Phase 5) - nur lesend, nur
        additiv: die Freigabe wird erst gefragt, wenn die Rollenprüfung ablehnt.
        ``allow_context_grant=False`` für Schreib- und Weitergabewege (Tags, Aufnahmedatum,
        Einbetten in Dokumente, Live-Clip/ZIP): dort zählen nur Rollenrechte."""
        from app.services import finance_receipt_service

        original_id = _original_of_generated(db, stored_file_id)
        if original_id is not None:
            # Von der Dokumentverarbeitung erzeugte Datei (PDF-Ansicht, Vorschaubild): hat keine
            # Herkunftszeile und folgt deshalb ganz den Regeln ihres Originals (Protokoll, Lesekreis,
            # Abgabe, Stufe) - nie freier über die eigene ID (Security-Review 1.19)
            self.ensure_can_read_stored_file(db, user, original_id, allow_context_grant=allow_context_grant)
            from app.services import file_classification

            if not file_classification.file_allows(db, user, stored_file_id):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
            return
        if finance_receipt_service.is_receipt_file(db, stored_file_id) or finance_receipt_service.has_finance_context(db, stored_file_id):
            # Belege an Buchungen (1.16): nur über die Kasse (finances.read, eigene Routen), nie über
            # die allgemeinen Dateiwege, Links, Alben oder Kontext-Freigaben - 404 wie unbekannt. Auch
            # nach dem Löschen der Verknüpfung (Kontext «finanzen» bleibt, bis FileEraser bzw.
            # Aufräumjob die Datei entfernen) und bei einer unter RLS unsichtbaren Verknüpfung
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        if not self.export_file_allows(db, user, stored_file_id):
            # Vor Rollen- und Kontext-Freigaben: ein Protokoll-PDF aus der Entwurfszeit ohne
            # Bearbeitungsrecht, eine Fassung aus der Zeit vor 1.14 bzw. ein fremder Export mit
            # Mitglieder-/Finanzdaten/Bildern ausserhalb der eigenen Rechte (404 wie unbekannt,
            # kein Existenz-Orakel)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        from app.services import file_classification

        if not file_classification.file_allows(db, user, stored_file_id):
            # Klassifizierung (K5): eigene Stufe der Datei bzw. ihres Abgabe-Auftrags über der
            # Clearance - vor Rollen- und Kontext-Freigaben, 404 wie unbekannt
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        try:
            self._ensure_role_can_read_stored_file(db, user, stored_file_id)
        except HTTPException as exc:
            if allow_context_grant and exc.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND) and context_visibility_service.context_grant_allows(
                db, user, stored_file_id
            ):
                return
            raise

    def closed_readable_protocol(self, db: Session, user: CurrentUser, protocol_id: int | None) -> bool:
        """Abgeschlossenes Protokoll, das ``user`` lesen darf: Bussen- und Finanzblöcke für alle Leser
        (Nutzerentscheid 1.12.2)."""
        if protocol_id is None:
            return False
        row = self.repository.tenant_and_status_for_protocol(db, protocol_id=protocol_id)
        return row is not None and row.status == FINAL_PROTOCOL_STATUS and self.can_read_protocol(db, user, protocol_id)

    def closed_protocol_export(self, db: Session, user: CurrentUser, protocol_id: int | None, document_type: str | None, export_public_id) -> bool:
        """Finales Protokoll-PDF (document_type «protocol», im Register als «abgeschlossen» geführt) eines
        abgeschlossenen, lesbaren Protokolls: für alle Leser (Nutzerentscheid 1.12.2). PDFs aus der
        Entwurfszeit und eingeschränkte/persönliche Fassungen fallen nicht darunter."""
        from app.models.entities import DocumentRegistry

        if document_type != "protocol" or not self.closed_readable_protocol(db, user, protocol_id):
            return False
        return db.scalar(
            select(DocumentRegistry.status_code).where(DocumentRegistry.public_id == export_public_id)
        ) == FINAL_PROTOCOL_STATUS

    def export_file_allows(self, db: Session, user: CurrentUser, stored_file_id: int) -> bool:
        """Datei eines Dokument-Exports (DocumentExport.stored_file_id): darf ``user`` sie laden?
        Keine Exportdatei: keine Einschränkung. Seit 1.14 entsteht ein Export nur mit allen
        Datenrechten seines Inhalts («alles oder nichts»), ein Protokoll-PDF je Stand für alle:

        - Fassungen aus der Zeit vor 1.14 (eingeschränkt, persönlich, eigene Sicht): nie.
        - Protokoll-PDF, final (abgeschlossenes, lesbares Protokoll, Register «abgeschlossen»):
          für alle Leser des Protokolls, ausser es enthält Kontaktdaten, Rollen oder Daten
          ausserhalb des Protokolls ohne das passende Recht (may_read_final_protocol_pdf).
        - Protokoll-PDF sonst (Entwurf): nur wer das Protokoll lesen und bearbeiten darf und die
          Datenrechte des Inhalts hat (may_read_draft_protocol_pdf, Entscheid 10.12.2026).
        - Andere Exporte mit Protokollbezug und Varianten abgeschlossener Protokolle (eigener Titel,
          Sprache, Vorlage): eigene, fremde mit den Datenrechten des Inhalts.
        - Ohne Protokollbezug (Mitgliederliste, Kassenbericht …): eigene; fremde nur, wenn die
          Person alle Personen-, Bussen- und Protokolldaten sieht (exports_are_complete) und die
          Datenrechte des Inhalts hat (may_read_export)."""
        from app.documents.permissions import (
            document_level,
            export_access_tags,
            is_legacy_variant,
            may_read_draft_protocol_pdf,
            may_read_export,
            may_read_final_protocol_pdf,
            may_read_protocol_context_export,
        )
        from app.documents.service import exports_are_complete
        from app.models.entities import DocumentExport

        rows = db.execute(
            select(
                DocumentExport.options_json, DocumentExport.created_by, DocumentExport.protocol_id, DocumentExport.document_type, DocumentExport.public_id,
                DocumentExport.classification, DocumentExport.classification_min,
            ).where(DocumentExport.stored_file_id == stored_file_id)
        ).all()
        foreign: list[dict] = []
        clearance = content_access.clearance_for(user, "app")
        for options, created_by, protocol_id, document_type, public_id, classification, classification_min in rows:
            options = options or {}
            if is_legacy_variant(options, protocol_related=protocol_id is not None):
                return False
            # Klassifizierung (K3): ohne Protokoll gilt die Stufe des Exports; mit Protokoll prüft
            # can_read_protocol dessen Stufe (inkl. Protokollführung im Lesekreis), hier zählen nur
            # die Daten ausserhalb des Protokolls (Datenmarken)
            if protocol_id is None:
                level = content_access.effective_level(classification, classification_min)
            else:
                level = document_level(
                    export_access_tags(options, protocol=True) if "access" in options else set(),
                    protocol_level=content_access.PUBLIC, tenant_wide=bool(options.get("tenant_wide")),
                )
            if not clearance.can_see(level, tenant_id=clearance.tenant_id):
                return False
            if protocol_id is None:
                if created_by != user.user_id:
                    foreign.append(options)
                continue
            if document_type == "protocol" and options.get("variant"):
                # Variante eines abgeschlossenen Protokolls (eigener Titel, Sprache …, nie final):
                # eigene bzw. mit den Datenrechten des Inhalts, wie andere Exporte mit Protokollbezug
                allowed = self.can_read_protocol(db, user, protocol_id) and may_read_protocol_context_export(user, options, created_by)
            elif document_type == "protocol":
                if self.closed_protocol_export(db, user, protocol_id, document_type, public_id):
                    # Lesekreis ersetzt das Leserecht für die Inhalte des Protokolls (K3)
                    allowed = may_read_final_protocol_pdf(user, options, circle_member=self.reading_circle_membership(db, user, protocol_id))
                else:
                    allowed = self.can_read_protocol(db, user, protocol_id) and may_read_draft_protocol_pdf(user, options)
            else:
                allowed = may_read_protocol_context_export(user, options, created_by)
            if not allowed:
                return False
        if not foreign:
            return True
        if not exports_are_complete(db, user):
            return False
        return all(may_read_export(user, options) for options in foreign)

    def _ensure_role_can_read_stored_file(self, db: Session, user: CurrentUser, stored_file_id: int) -> None:
        protocol_ids = self.repository.protocol_ids_for_stored_file(db, stored_file_id=stored_file_id)
        if protocol_ids:
            # Protokollbild, das der Besitzer bewusst in ein geteiltes Album gelegt hat: der Partner
            # sieht es dort wie im öffentlichen Album-Link (Audit Dateien/Fotos) - die Protokoll-
            # prüfung schlug für den fremden Mandanten sonst immer fehl (leere Kacheln).
            file_tenant_id = self.repository.tenant_id_for_stored_file(db, stored_file_id=stored_file_id)
            if (
                file_tenant_id is not None
                and user.current_tenant_id is not None
                and file_tenant_id != user.current_tenant_id
                and user.can(P.PHOTOS_READ)
                and self._can_read_via_shared_album(db, user.current_tenant_id, stored_file_id)
            ):
                return
            # Alle Protokollbezüge zählen, in fester Reihenfolge (1.5.2, Verdacht 3): lesbar, sobald
            # EINES der Protokolle lesbar ist. Ein übernommenes Bild ist über das abgeschlossene
            # Protokoll ohnehin offen - «alle müssen lesbar sein» liesse dessen Bilder für Leser
            # verschwinden, sobald ein neuer Entwurf sie übernimmt. Nie lesbar bleibt ein Bild, das
            # nur in nicht lesbaren Entwürfen hängt; den Entwurfskontext zeigen die Listen nicht
            # (protocol_context_clause).
            if self._any_protocol_readable(db, user, stored_file_id):
                return
            # 404 wie bei einer unbekannten Datei (kein Existenz-Orakel für Entwürfe)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        # Not linked to a protocol (export/image) - fall back to a plain same-tenant check plus
        # files.manage or meetings.read_drafts (bisher Rollen admin/writer/kassier) instead of
        # allowing any authenticated reader in any tenant to read it.
        tenant_id = self.repository.tenant_id_for_stored_file(db, stored_file_id=stored_file_id)
        if tenant_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        # Ablage mit files.read, Fotos (Galerie, Abgabe-Fotos) mit photos.read - bisher deckte
        # files.manage beides (Plan «Berechtigungen», Phase 3; Mapping gibt beide Rechte weiter).
        # Symmetrisch: files.read nur für Dokumente, photos.read nur für Bilder.
        # Live-Photo-Clips (video/*) zählen zum Foto (Nachtlauf 2026-11-22).
        # meetings.read_drafts öffnet nur Dateien mit Protokollbezug (oben) und Dokument-Exporte
        # (deren Inhalt export_file_allows über die Datenmarken prüft), nicht Ablage und Fotos
        # (F-153, Entscheid E3 a; wie Doku E-9) - die Kasse liest Protokollentwürfe, aber nicht
        # die Ablage.
        is_image = self.repository.stored_file_is_media(db, stored_file_id=stored_file_id)
        if not (
            (user.can(P.FILES_READ) and not is_image)
            or (user.can(P.PHOTOS_READ) and is_image)
            or (user.can(P.MEETINGS_READ_DRAFTS) and self.repository.is_document_export_file(db, stored_file_id=stored_file_id, tenant_id=tenant_id))
        ):
            # Leser dürfen PDFs herunterladen, die sie selbst mit der Dokument-Engine erzeugt
            # haben (Statistik, Termine, Todos …): das Rendern ist für sie erlaubt, die Inhalte
            # haben die Blöcke bereits nach ihren Rechten gefiltert.
            if (
                user.current_tenant_id == tenant_id
                and self.repository.is_own_document_export_file(db, stored_file_id=stored_file_id, user_id=user.user_id, tenant_id=tenant_id)
            ):
                return
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        if user.current_tenant_id == tenant_id:
            # Reichweite «nur zugewiesene» (Phase 4): Dateien aus Abgabe-Aufträgen, die das Konto
            # nicht lesen darf, sind auch über files.read/photos.read nicht erreichbar - 404 wie
            # in den Abgabe-Routen (kein Existenz-Orakel).
            if not context_visibility_service.abgabe_scope_allows(db, user, stored_file_id):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
            return
        # Cross-tenant read: allowed if this file is an item of a "manual" album the current
        # tenant can see via an accepted photo_album_tenant_share (see
        # photo_album_share_service.py) - e.g. viewing/downloading a partner tenant's photo in
        # a mandantenuebergreifend geteiltes Album.
        if user.current_tenant_id is not None and self._can_read_via_shared_album(db, user.current_tenant_id, stored_file_id):
            return
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")

    def _any_protocol_readable(self, db: Session, user: CurrentUser, stored_file_id: int) -> bool:
        """Eine Abfrage statt can_read_protocol je verknüpftem Protokoll (Security-Review 1.5.2: ein
        in viele Protokolle übernommenes Bild kostete sonst je Vorschau Hunderte Abfragen) - mit
        derselben Regel wie die Listen (ProtocolReadScope)."""
        if not user.can(P.MEETINGS_READ) or user.current_tenant_id is None:
            return False
        scope = self.protocol_read_scope(db, user)
        links = stored_file_protocol_links()
        readable = (
            scope.readable(links.c.protocol_id)
            if scope is not None
            # meetings.read_drafts: jedes Protokoll, aber nur des eigenen Mandanten
            else links.c.protocol_id.in_(select(Protocol.id).where(Protocol.tenant_id == user.current_tenant_id))
        )
        return bool(db.scalar(select(exists(select(links.c.stored_file_id).where(links.c.stored_file_id == stored_file_id, readable)))))

    def _can_read_via_shared_album(self, db: Session, tenant_id: int, stored_file_id: int) -> bool:
        """Eine Abfrage statt einer pro Album (Audit Dateien/Fotos, N+1 bei jedem Partner-Thumbnail):
        liegt die Datei freigegeben in einem Album, das ``tenant_id`` besitzt oder angenommen hat?"""
        accepted = (
            select(PhotoAlbumTenantShare.album_id)
            .where(PhotoAlbumTenantShare.tenant_id == tenant_id, PhotoAlbumTenantShare.status == "accepted")
        )
        match = db.scalar(
            select(PhotoAlbumItem.album_id)
            .join(StoredFile, StoredFile.public_id == PhotoAlbumItem.file_id)
            .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
            # Noch nicht freigegebene Fotos (share_pending) sind fuer Partner nicht lesbar.
            .where(
                StoredFile.id == stored_file_id,
                PhotoAlbumItem.share_pending.is_(False),
                or_(
                    PhotoAlbum.tenant_id == tenant_id,
                    # Partner-Album höchstens «intern» (K5, photo_album_share_service.partner_level_ok)
                    and_(PhotoAlbumItem.album_id.in_(accepted), content_access.effective_level_expr(PhotoAlbum) <= content_access.INTERNAL),
                ),
            )
            .limit(1)
        )
        return match is not None

    def sync_user_access_from_participants(self, db: Session, *, user_id: int, tenant_id: int) -> None:
        template_ids = self.repository.linked_template_ids_for_user(db, user_id=user_id, tenant_id=tenant_id)
        self.repository.replace_template_access(db, user_id=user_id, tenant_id=tenant_id, template_ids=template_ids)
        protocol_ids = self.repository.linked_protocol_ids_for_user(db, tenant_id=tenant_id, template_ids=template_ids)
        self.repository.replace_protocol_access(db, user_id=user_id, tenant_id=tenant_id, protocol_ids=protocol_ids)

    def add_protocol_access_for_template(self, db: Session, *, tenant_id: int, template_id: int, protocol_id: int) -> None:
        self.repository.add_protocol_access_for_template(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            protocol_id=protocol_id,
        )


def _original_of_generated(db: Session, stored_file_id: int) -> int | None:
    """Original zu einer von der Dokumentverarbeitung erzeugten Datei (document_file.is_generated),
    sonst None. Originale und Export-PDFs selbst sind nie «erzeugt»."""
    from sqlalchemy.orm import aliased

    from app.models.document_entities import FILE_ROLE_ORIGINAL, DocumentFile

    generated, original = aliased(DocumentFile), aliased(DocumentFile)
    return db.scalar(
        select(original.stored_file_id)
        .select_from(generated)
        .join(original, (original.document_version_id == generated.document_version_id) & (original.role == FILE_ROLE_ORIGINAL))
        .where(generated.stored_file_id == stored_file_id, generated.is_generated.is_(True), original.stored_file_id != stored_file_id)
        .limit(1)
    )

