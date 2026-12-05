from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, false, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare, Protocol, ProtocolTodo, ProtocolTodoAssignee, StoredFile
from app.repositories.access_repository import AccessRepository, stored_file_protocol_links
from app.services import context_visibility_service


# Status eines abgeschlossenen (eingefrorenen) Protokolls (ck_protocol_status).
FINAL_PROTOCOL_STATUS = "abgeschlossen"
# Quellen der Dateiübersicht, deren Zeile den Kontext eines bestimmten Protokolls trägt (ref_id =
# Protokoll-ID): Nummer, Titel, Blocktitel - nur sichtbar, wenn genau dieses Protokoll lesbar ist.
PROTOCOL_CONTEXT_SOURCES = ("protocol_image", "protocol_export")


@dataclass(frozen=True)
class ProtocolReadScope:
    """Welche Protokolle ein Konto lesen darf, als SQL-Bedingung für Listen - dieselbe Regel wie
    AccessService.can_read_protocol (1.5.2, Verdacht 2). ``None`` statt eines Scopes heisst: alle
    Protokolle des Mandanten (meetings.read_drafts)."""

    tenant_id: int | None
    # "none": kein meetings.read; "assigned": eingeschränkter Leser (nur protocol_ids);
    # "final": nur abgeschlossene Protokolle
    mode: Literal["none", "assigned", "final"]
    protocol_ids: frozenset[int] = frozenset()

    def readable(self, protocol_id_column):
        if self.tenant_id is None or self.mode == "none":
            return false()
        if self.mode == "assigned":
            return protocol_id_column.in_(sorted(self.protocol_ids)) if self.protocol_ids else false()
        return protocol_id_column.in_(
            select(Protocol.id).where(Protocol.tenant_id == self.tenant_id, Protocol.status == FINAL_PROTOCOL_STATUS)
        )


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
        Leser nur abgeschlossene. Ohne meetings.read keine."""
        if not user.can(P.MEETINGS_READ):
            return lambda protocol: False
        if self.sees_all_protocols(user):
            return lambda protocol: True
        if self._is_restricted_reader(db, user):
            allowed = set(self.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id))
            return lambda protocol: protocol.id in allowed
        return lambda protocol: protocol.status == FINAL_PROTOCOL_STATUS

    def protocol_read_scope(self, db: Session, user: CurrentUser) -> ProtocolReadScope | None:
        """can_read_protocol als Filter für SQL-Listen (Dateiübersicht, Suche, Zahlen): ``None`` =
        alle Protokolle des eigenen Mandanten lesbar, sonst ein ProtocolReadScope."""
        if not user.can(P.MEETINGS_READ) or user.current_tenant_id is None:
            return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="none")
        if self.sees_all_protocols(user):
            return None
        if self._is_restricted_reader(db, user):
            ids = self.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
            return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="assigned", protocol_ids=frozenset(ids))
        return ProtocolReadScope(tenant_id=user.current_tenant_id, mode="final")

    def agenda_item_scope(self, db: Session, user: CurrentUser) -> ProtocolReadScope | None:
        """Welche Anliegen (agenda_item) ein Konto sieht, zusätzlich zur Vorlagen-Regel
        (readable_template_ids). ``None`` = keine Einschränkung über das Protokoll: mit
        meetings.read_drafts alle, eingeschränkte Leser wie bisher alle ihrer Vorlagen (sie sehen
        auch die offenen Protokolle dieser Vorlagen). Übrige Leser nur Anliegen, die an ein
        lesbares (abgeschlossenes) Protokoll gebunden sind - offene und wartende Anliegen sind
        Inhalt nicht abgeschlossener Sitzungen (1.12.2, dieselbe Regel wie die Protokollliste)."""
        scope = self.protocol_read_scope(db, user)
        if scope is None or scope.mode == "assigned":
            return None
        return scope

    def can_read_agenda_item(self, db: Session, user: CurrentUser, *, template_id: int, protocol_id: int | None) -> bool:
        """Einzelprüfung zu agenda_item_scope + Vorlagen-Regel."""
        if not self.can_read_template(db, user, template_id):
            return False
        scope = self.agenda_item_scope(db, user)
        if scope is None:
            return True
        return protocol_id is not None and self.can_read_protocol(db, user, protocol_id)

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
        if self.sees_all_protocols(user):
            return True
        if self._is_restricted_reader(db, user):
            protocol_ids = self.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
            return protocol_id in protocol_ids
        # Uneingeschränkte Leser sehen wie im Listing nur abgeschlossene Protokolle - vorher prüfte
        # der Einzelabruf den Status nicht, ein Entwurf war mit seiner ID lesbar (RBAC-Analyse S-2).
        return row.status == FINAL_PROTOCOL_STATUS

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

    def ensure_can_read_todo(self, db: Session, user: CurrentUser, todo_id: int) -> None:
        protocol_id = self.repository.protocol_id_for_todo(db, todo_id=todo_id)
        if protocol_id is not None:
            # Pendenzen aus einem Protokoll folgen dem Protokoll (1.12.2, Entscheid B-5; vorher
            # folgten sie der Aufgabenliste und waren auch aus Entwürfen sichtbar): ohne «Entwürfe
            # ansehen» erst nach dem Abschluss, eingeschränkte Leser nur aus zugeordneten
            # Protokollen - auch die eigenen. Gleiche Regel wie GET /todos (protocol_read_scope).
            if self.can_read_protocol(db, user, protocol_id):
                return
            # 404 wie bei einer unbekannten ID (kein Existenz-Orakel für Entwürfe, SECURITY-RULES 1.6)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Todo not found")
        # Standalone-Todo (POST /todos, an keinem Protokollblock): Zugriff ueber den eigenen
        # Mandanten statt ueber ein Protokoll. Vorher endete hier jedes Standalone-Todo in 404,
        # obwohl patch_todo/delete_todo sie ausdruecklich als bearbeitbar behandeln - Abhaken,
        # Bearbeiten und Loeschen schlugen damit sowohl in der Todo-Liste als auch mobil fehl.
        # Eingeschraenkte Leser sehen (wie in list_todos_for_protocols_or_assigned) nur, was
        # ihnen selbst zugewiesen ist.
        todo = db.get(ProtocolTodo, todo_id)
        if todo is None or todo.tenant_id is None or todo.tenant_id != user.current_tenant_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Todo not found")
        if self._is_restricted_reader(db, user) and user.user_id not in self._todo_assignee_user_ids(db, todo):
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
        if not self.protocol_export_view_allows(db, user, stored_file_id) or not self.foreign_export_allows(db, user, stored_file_id):
            # Vor Rollen- und Kontext-Freigaben: ein Protokoll-PDF einer anderen Sicht bzw. ein
            # fremder Export (mit oder ohne Protokollbezug) mit Mitglieder-/Finanzdaten/Bildern
            # enthält Daten, die diese Person nicht sehen darf (404 wie unbekannt, kein
            # Existenz-Orakel)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        try:
            self._ensure_role_can_read_stored_file(db, user, stored_file_id)
        except HTTPException as exc:
            if allow_context_grant and exc.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND) and context_visibility_service.context_grant_allows(
                db, user, stored_file_id
            ):
                return
            raise

    def protocol_export_view_allows(self, db: Session, user: CurrentUser, stored_file_id: int) -> bool:
        """PDF eines Protokolls (DocumentExport mit protocol_id) nur in der Sicht des Exportierenden
        (documents.service.document_view_key): Wer Bussen anderer Personen oder Finanzen nicht
        sehen darf, bekommt ein eigenes, eingeschränktes PDF - nie das gemeinsame «full» (z. B. das
        Auto-PDF beim Abschliessen mit allen Bussen und dem Kontostand) und nie das PDF einer
        anderen Person. Sonst genügte das Leserecht am Protokoll für den Download. Exporte ohne
        gespeicherte Sicht (Altbestand) zählen als «full». Keine Exportdatei: keine Einschränkung."""
        from app.documents.service import FULL_VIEW, document_view_key
        from app.models.entities import DocumentExport

        rows = db.execute(
            select(DocumentExport.options_json["view"].astext, DocumentExport.protocol_id, DocumentExport.document_type, DocumentExport.public_id).where(
                DocumentExport.stored_file_id == stored_file_id, DocumentExport.protocol_id.is_not(None)
            )
        ).all()
        if not rows:
            return True
        # Nutzerentscheid 1.12.2: das finale PDF abgeschlossener Protokolle in jeder Sicht für alle Leser
        open_views = [
            view for view, protocol_id, document_type, public_id in rows
            if not self.closed_protocol_export(db, user, protocol_id, document_type, public_id)
        ]
        if not open_views:
            return True
        key = document_view_key(db, user)
        return key == FULL_VIEW or all(view == key for view in open_views)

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

    def foreign_export_allows(self, db: Session, user: CurrentUser, stored_file_id: int) -> bool:
        """Export, den jemand anderes erzeugt hat: die Engine hat ihn nach den Rechten des
        Exportierenden gefüllt. Eigene Exporte bleiben immer lesbar. Keine Exportdatei: keine
        Einschränkung.

        - Ohne Protokollbezug (Mitgliederliste, Kassenbericht, Bussenliste …): lesbar nur, wenn die
          eigenen Exporte vollständig wären (exports_are_complete: sonst nur eigene Bussen/eigene
          Zeile/eigene Vorlagen) und mit den Datenrechten, die der Inhalt verlangte
          (documents.permissions.may_read_export) - sonst lüde z. B. die Kasse die Mitgliederliste
          mit allen E-Mail-Adressen.
        - Mit Protokollbezug: zusätzlich zur Sicht (protocol_export_view_allows) dieselben
          Datenrechte, denn eine eigene Vorlage für Protokoll/Einladung/Anwesenheit kann eine
          Mitgliederliste oder Finanzdaten enthalten (may_read_protocol_export; Altbestand ohne
          Angabe wie bisher)."""
        from app.documents.permissions import may_read_closed_protocol_export, may_read_export, may_read_protocol_export
        from app.documents.service import exports_are_complete
        from app.models.entities import DocumentExport

        rows = [
            (options or {}, created_by, protocol_id, document_type, public_id)
            for options, created_by, protocol_id, document_type, public_id in db.execute(
                select(
                    DocumentExport.options_json, DocumentExport.created_by, DocumentExport.protocol_id, DocumentExport.document_type, DocumentExport.public_id,
                ).where(DocumentExport.stored_file_id == stored_file_id)
            )
            if created_by != user.user_id
        ]
        for options, created_by, protocol_id, document_type, public_id in rows:
            if protocol_id is None:
                continue
            if self.closed_protocol_export(db, user, protocol_id, document_type, public_id):
                allowed = may_read_closed_protocol_export(user, options, created_by)
            else:
                allowed = may_read_protocol_export(user, options, created_by)
            if not allowed:
                return False
        foreign = [options for options, _created_by, protocol_id, _type, _public_id in rows if protocol_id is None]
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
        # Not linked to a protocol (export/image) or an imported Word-Import document (e.g. a
        # still-queued, not-yet-imported one) - fall back to a plain same-tenant check plus
        # files.manage or meetings.read_drafts (bisher Rollen admin/writer/kassier) instead of
        # allowing any authenticated reader in any tenant to read it.
        tenant_id = self.repository.tenant_id_for_stored_file(db, stored_file_id=stored_file_id)
        if tenant_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
        # Ablage mit files.read, Fotos (Galerie, Abgabe-Fotos) mit photos.read - bisher deckte
        # files.manage beides (Plan «Berechtigungen», Phase 3; Mapping gibt beide Rechte weiter).
        # Symmetrisch: files.read nur für Dokumente, photos.read nur für Bilder.
        # Live-Photo-Clips (video/*) zählen zum Foto (Nachtlauf 2026-11-22).
        is_image = self.repository.stored_file_is_media(db, stored_file_id=stored_file_id)
        if not (
            user.can(P.MEETINGS_READ_DRAFTS)
            or (user.can(P.FILES_READ) and not is_image)
            or (user.can(P.PHOTOS_READ) and is_image)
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
                or_(PhotoAlbum.tenant_id == tenant_id, PhotoAlbumItem.album_id.in_(accepted)),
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
