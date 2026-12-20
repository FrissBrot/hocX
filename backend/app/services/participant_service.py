import logging
from datetime import UTC, date, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.services.tenant_locale import default_language_for
from app.schemas.user import LEFT_BEFORE_JOINED
from app.models import ListDefinition, ListEntry, Participant, Template, Tenant
from app.repositories.participant_repository import ParticipantRepository
from app.schemas.participant import (
    ParticipantCreate,
    ParticipantImportPreview,
    ParticipantImportPreviewRow,
    ParticipantImportResult,
    ParticipantUpdate,
)
from app.services import role_service, tabular_import, user_limit_service
from app.services.access_service import AccessService
from app.services.tabular_import import TabularData
from app.notifications import account as account_notifications


_logger = logging.getLogger(__name__)

# Erkannte Spaltenköpfe des Personen-Imports (Vergleich über tabular_import.normalize_header: ohne
# Gross-/Kleinschreibung, Akzente, Leer- und Satzzeichen). Die ersten Namen stammen aus dem Export
# der Vereinssoftware (hitobito/MiData), die übrigen sind gängige Varianten in allen UI-Sprachen.
# Reihenfolge der Felder zählt: eine Spalte gehört zum ersten passenden Feld («Name» → Übername,
# «Nom» → Nachname). Die Vorlage im Frontend (lib/utils/participant-csv.ts) nutzt dieselben Köpfe.
IMPORT_COLUMNS: dict[str, tuple[str, ...]] = {
    "first_name": ("vorname", "first name", "firstname", "given name", "rufname", "prénom", "nome"),
    "last_name": ("nachname", "last name", "lastname", "surname", "family name", "familienname", "nom", "nom de famille", "cognome"),
    "nickname": (
        "übername", "pfadiname", "pfadi-name", "scoutname", "vulgo", "anzeigename", "display name", "nickname", "spitzname",
        "totem", "nom de totem", "nom scout", "nome scout", "soprannome", "name",
    ),
    "company_name": ("firmenname", "firma", "company", "organisation", "organization", "entreprise", "société", "ditta", "azienda"),
    "email": (
        "haupt-e-mail", "e-mail", "email", "e-mail-adresse", "mail", "e-mail address", "email address",
        "courriel", "adresse e-mail", "adresse mail", "indirizzo e-mail", "posta elettronica",
    ),
    "joined_at": (
        "eintritt", "eintrittsdatum", "mitglied seit", "joined", "joined at", "member since", "entry date",
        "date d'entrée", "membre depuis", "data di entrata", "membro dal", "data d'ingresso",
    ),
}
IMPORT_VALUE_MAX_CHARS = 200
_JOINED_AT_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%Y/%m/%d")


def _import_language(db: Session, tenant_id: int) -> str:
    """Sprache neuer Personen: Vereinssprache (tenant.default_language), sonst die Standardsprache."""
    return default_language_for(db, tenant_id)


def _parse_joined_at(value: str) -> date | None:
    try:
        parsed = date.fromisoformat(value[:10]) if len(value) >= 10 and value[4] == "-" else None
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in _JOINED_AT_FORMATS:
            try:
                parsed = datetime.strptime(value, fmt).date()
                if "%y" in fmt:
                    # Zweistellige Jahreszahl: strptime macht 65 zu 2065. Ein Eintritt liegt nie in
                    # der Zukunft, gemeint ist das Jahrhundert davor.
                    from app.services.todo_fine_service import today

                    if parsed > today():
                        parsed = parsed.replace(year=parsed.year - 100)
                break
            except ValueError:
                continue
    if parsed is None or not (1900 <= parsed.year <= 2100):
        raise ValueError("joined_at")
    return parsed


_SAMPLE_MAX_CHARS = 40


def _column_samples(table: TabularData) -> dict[str, str]:
    """Je erkanntem Spaltenkopf der erste nicht-leere Wert aus den Datenzeilen (gekürzt), als
    Orientierungshilfe im Zuordnungsschritt. Keine Personendaten-Verarbeitung über die Vorschau hinaus."""
    samples: dict[str, str] = {}
    unique_headers = len(set(table.headers))
    for cells in table.rows:
        for i, header in enumerate(table.headers):
            if header in samples:
                continue
            text = (cells[i].strip() if i < len(cells) else "")
            if text:
                samples[header] = text[:_SAMPLE_MAX_CHARS]
        if len(samples) == unique_headers:
            break
    return samples


def _plan_import_row(
    table: TabularData,
    index: int,
    cells: list[str],
    columns: dict[str, list[str]],
    existing_names: set[str],
    existing_emails: set[str],
) -> ParticipantImportPreviewRow | None:
    """Wertet eine Datenzeile aus. None = leere Zeile (wird nicht gezählt)."""
    if not any(cell.strip() for cell in cells):
        return None
    row_number = table.row_number(index)
    by_header = {header: (cells[i].strip() if i < len(cells) else "") for i, header in enumerate(table.headers)}

    def value(field: str) -> str | None:
        for header in columns.get(field, ()):
            text = by_header.get(header, "")
            if text:
                return text
        return None

    first_name = value("first_name")
    last_name = value("last_name")
    email = value("email")
    joined_raw = value("joined_at")
    display_name = value("nickname") or " ".join(part for part in (first_name, last_name) if part) or value("company_name")
    row = ParticipantImportPreviewRow(
        row_number=row_number, status="new", display_name=display_name or "", first_name=first_name, last_name=last_name, email=email,
    )
    # NUL-Zeichen kann PostgreSQL nicht speichern: kaputte Zeile, kein Systemfehler fürs
    # Fehlerprotokoll (der INSERT wäre sonst als «unerwartet» protokolliert worden).
    if any("\x00" in (text or "") for text in (first_name, last_name, email, joined_raw, display_name)):
        return row.model_copy(update={"status": "error", "error_code": "invalidCharacters"})
    if not display_name:
        return row.model_copy(update={"status": "skipped", "error_code": "nameMissing"})
    if any(len(text) > IMPORT_VALUE_MAX_CHARS for text in (first_name, last_name, email, display_name) if text):
        return row.model_copy(update={"status": "error", "error_code": "valueTooLong"})
    if joined_raw:
        try:
            row = row.model_copy(update={"joined_at": _parse_joined_at(joined_raw)})
        except ValueError:
            return row.model_copy(update={"status": "error", "error_code": "joinedAtInvalid"})
    if display_name.lower() in existing_names or (email and email.lower() in existing_emails):
        return row.model_copy(update={"status": "duplicate"})
    return row


class ParticipantService:
    def __init__(self, repository: ParticipantRepository | None = None) -> None:
        self.repository = repository or ParticipantRepository()
        self.access_service = AccessService()

    def list_participants(
        self, db: Session, *, tenant_id: int, active_only: bool = False, include_former: bool = True, skip: int = 0, limit: int = 100,
    ) -> list[Participant]:
        from app.services.todo_fine_service import today

        return self.repository.list(
            db, tenant_id=tenant_id, active_only=active_only, include_former=include_former, today=today(), skip=skip, limit=limit,
        )

    def get_participant(self, db: Session, participant_id: int, *, tenant_id: int) -> Participant | None:
        # Tenant-scoped directly here now (audit D7, 2026-08-16) - defense in depth. Every
        # current caller already re-checks tenant_id on the result too, so this doesn't
        # change any observable behavior, only closes the gap for a future caller that might
        # skip that check.
        participant = self.repository.get(db, participant_id)
        if participant is None or participant.tenant_id != tenant_id:
            return None
        return participant

    def create_participant(self, db: Session, payload: ParticipantCreate, *, tenant_id: int) -> Participant:
        if payload.email and payload.email.strip() and not account_notifications.is_single_address(payload.email):
            # F-292 (E10): Adressformat beim Speichern prüfen
            raise HTTPException(status_code=400, detail=EMAIL_INVALID)
        participant = Participant(
            tenant_id=tenant_id,
            login_enabled=False,
            # Neue Personen sprechen die Vereinssprache, bis sie selbst eine wählen (Einrichtung 1.11)
            preferred_language=default_language_for(db, tenant_id),
            first_name=payload.first_name,
            last_name=payload.last_name,
            display_name=payload.display_name,
            email=payload.email,
            is_active=payload.is_active,
            joined_at=payload.joined_at,
            left_at=payload.left_at,
        )
        try:
            created = self.repository.create(db, participant, commit=False)
            # Neue Personen bekommen die Standardrolle "Mitglied" (reader), wie bisher.
            role_service.assign_default_role(db, created)
        except Exception:
            # Fehlgeschlagene Erstellung darf keinen halbfertigen Datensatz hinterlassen.
            db.rollback()
            raise
        db.commit()
        db.refresh(created)
        return created

    def update_participant(
        self, db: Session, participant_id: int, payload: ParticipantUpdate, *, tenant_id: int, actor=None, commit: bool = True,
        source: str | None = None,
    ) -> Participant | None:
        """``actor`` (CurrentUser der Route): für die Selbstentzug-Regel (Deaktivieren/Austritt am
        eigenen Konto); ohne Akteur nur «letzter Administrator».

        ``commit=False`` (hitobito-Abgleich, services/connections/hitobito/people.py): gleiche Regeln
        und Seiteneffekte, aber nur ``flush`` - der Aufrufer hält einen Savepoint je Person und
        committet am Schluss; bei einem Fehler rollt er nur den Savepoint zurück.

        ``source="hitobito"``: nur der Abgleich selbst darf die von hitobito geführten Felder einer
        verknüpften Person ändern (Datenhoheit 1.12, connections/hitobito/ownership.py); alle
        anderen Wege bekommen 409 ``hitobito_managed``."""
        # Audit D7, 2026-08-16 - see get_participant's identical note above.
        participant = self.repository.get(db, participant_id)
        if participant is None or participant.tenant_id != tenant_id:
            return None
        values = payload.model_dump(exclude_unset=True)
        if "notify_without_login" in values and values["notify_without_login"] is None:
            values.pop("notify_without_login")
        if not values:
            return participant
        if source != "hitobito":
            from app.services.connections.hitobito import ownership

            ownership.ensure_editable(db, participant, values)
            if not values:
                return participant
            _ensure_valid_notify_address(participant, values)
        from app.services.user_service import UserService
        pending_email: str | None = None
        if participant.login_enabled:
            email = values.get("email", participant.email)
            if not email or not email.strip():
                raise ValueError("Eine E-Mail-Adresse ist für einen Login erforderlich")
            values["email"] = email.strip().lower()
            if account_notifications.mail_configured(db):
                # 1.10: neue Login-Adresse erst nach Bestätigung per Link; ob sie auf hocX schon
                # vergeben ist, erfährt die Verwaltung nicht (gleiche Antwort für frei/vergeben).
                pending_email = values.pop("email")
                if pending_email == (participant.email or "").strip().lower():
                    pending_email = None
                if not values and pending_email is None:
                    return participant
            else:
                UserService().ensure_login_email_available(db, values["email"], excluding_user_id=participant.id, actor=actor)
        joined_at = values.get("joined_at", participant.joined_at)
        left_at = values.get("left_at", participant.left_at)
        if joined_at and left_at and left_at < joined_at:
            raise HTTPException(status_code=400, detail=LEFT_BEFORE_JOINED)
        if user_limit_service.counts_towards_limit(
            participant.login_enabled, values.get("is_active", participant.is_active), left_at,
        ) and not user_limit_service.counts_towards_limit(participant.login_enabled, participant.is_active, participant.left_at):
            # Reaktivieren oder Wiedereintritt (Austrittsdatum entfernt/verschoben) eines Kontos mit
            # Login zählt zum Benutzerlimit des Abos
            user_limit_service.ensure_login_capacity(db, tenant_id, for_user_id=participant.id)
        returned = _newly_returned(participant, values)
        newly_left = _newly_left(participant, values) or returned
        if _account_relevant_change(participant, values) or newly_left:
            # Austritt (Datum vor heute) sperrt den Login wie Deaktivieren: offene Einmal-Links
            # dürfen nach einem späteren Wiedereintritt nicht wieder gelten.
            account_notifications.revoke_all_links(db, participant.id)
        old_email = participant.email if participant.login_enabled else None
        if (values.get("is_active") is False and participant.is_active) or (newly_left and participant.login_enabled):
            # Wie _update_user_core: Deaktivieren beendet alle Sessions, damit nach einer späteren
            # Reaktivierung keine alten Cookies wieder gültig werden (SECURITY-RULES 3.3).
            values["session_revoke_at"] = datetime.now(UTC)
        try:
            # Deaktivieren darf den letzten Administrator nicht treffen (role_service.admin_guard).
            with role_service.admin_guard(db, tenant_id, actor, affects_actor=actor is not None and participant.id == actor.user_id):
                updated = self.repository.update(db, participant, values, commit=False)
                self.access_service.sync_user_access_from_participants(db, user_id=updated.id, tenant_id=tenant_id)
                if old_email and "email" in values:
                    # Login-E-Mail geändert: Hinweis an die bisherige Adresse (Audit Bereich 05)
                    account_notifications.notify_email_changed(db, updated, old_email, by_admin=True)
                if pending_email is not None:
                    account_notifications.request_email_change(db, updated, pending_email, actor_user_id=actor.user_id if actor else None)
        except HTTPException:
            raise
        except Exception:
            if commit:
                db.rollback()
            raise
        if returned:
            # Wiedereintritt: offenen/abgelehnten Löschvorschlag für die Kontaktdaten entfernen (P7).
            from app.services import tenant_retention_service

            tenant_retention_service.drop_contact_exit_proposals(db, tenant_id, participant.id)
        if not commit:
            db.flush()
            return updated
        db.commit()
        db.refresh(updated)
        return updated

    def _clear_orphaned_list_references(self, db: Session, tenant_id: int, participant_ids: set[int]) -> None:
        """ListEntry.values_json has no FK to Participant (it's a JSONB
        value, not a real column), so deleting a participant otherwise leaves a dangling
        participant_id/participant_ids reference behind - list_service._normalize_value
        only validates on write, never on the referenced participant's later deletion
        (audit finding, 2026-08-25). Clears the value to {} (the same "empty" convention
        already used for a column-type change in ListRepository.update_definition) rather
        than leaving stale ids that a future entry read/write could stumble over."""
        if not participant_ids:
            return
        from app.services import list_columns

        definitions = {
            definition.id: definition
            for definition in db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id))
        }
        entries = list(db.scalars(select(ListEntry).where(ListEntry.list_definition_id.in_(definitions)))) if definitions else []
        for entry in entries:
            # Alle Spalten: auch eine dritte oder vierte Personen-Spalte darf keine Waise behalten
            values = dict(entry.values_json or {})
            changed = False
            for column in list_columns.columns_of(definitions.get(entry.list_definition_id)):
                value = values.get(column.key) or {}
                pid = value.get("participant_id")
                pids = value.get("participant_ids")
                if pid is not None and int(pid) in participant_ids:
                    values.pop(column.key, None)
                    changed = True
                elif isinstance(pids, list) and any(int(x) in participant_ids for x in pids if x is not None):
                    remaining = [x for x in pids if int(x) not in participant_ids]
                    if remaining:
                        values[column.key] = {**value, "participant_ids": remaining}
                    else:
                        values.pop(column.key, None)
                    changed = True
            if changed:
                entry.values_json = values
                db.add(entry)

    def delete_participant(self, db: Session, participant_id: int, *, tenant_id: int) -> bool:
        # Audit D7, 2026-08-16 - see get_participant's identical note above.
        participant = self.repository.get(db, participant_id)
        if participant is None or participant.tenant_id != tenant_id:
            return False
        role_service.ensure_not_last_admin_removed(db, tenant_id, [participant_id])
        self._before_delete_finance(db, tenant_id, [participant_id])
        self._clear_orphaned_list_references(db, tenant_id, {participant_id})
        from app.services import erasure_journal
        from app.services.audit_service import AuditService

        erasure_journal.record(db, "app_user", participant.public_id, tenant_id=tenant_id)
        self.repository.delete(db, participant)
        db.flush()
        # E-Mail und IP-Hash der Person im Audit-Log: leert beim Löschen der Trigger der Hash-Kette
        # (FK SET NULL, 0950); die DEFINER-Funktion nimmt nur gelöschte Konten an (PRIV-007/013).
        AuditService().forget_actors(db, [participant_id])
        # Anmeldeereignisse erst nach dem Löschen anonymisieren: die DEFINER-Funktion (0370, M18)
        # nimmt nur Konten an, die es nicht mehr gibt (actor_user_id hat keinen Fremdschlüssel).
        from app.auth_security import events as auth_events

        auth_events.forget_user(db, [participant_id])
        db.commit()
        return True

    @staticmethod
    def _before_delete_finance(db: Session, tenant_id: int, user_ids: list[int]) -> None:
        """Rechnungen (1.19 GP3): Personen mit offenen Rechnungen (auch als Geschäftspartner) nicht
        löschen (409, wie bisher faktisch über den Rechnungs-Guard, jetzt mit klarer Antwort); ausgestellte,
        beglichene Rechnungen bleiben mit ihrem Snapshot bestehen. Die Anonymisierung von Mitglieds-
        Partnern mit Rechnungen wird hier protokolliert (der DB-Trigger führt sie aus)."""
        from app.services import business_partner_service, invoice_service

        if any(invoice_service.has_open_invoices(db, tenant_id, user_id) for user_id in user_ids):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "participant_open_invoices", "message": "Person hat offene Rechnungen"},
            )
        business_partner_service.before_members_deleted(db, tenant_id, user_ids)

    def delete_participants(self, db: Session, participant_ids: list[int], *, tenant_id: int) -> int:
        # Gesammelt laden und Listenverweise einmal für alle bereinigen (vorher je Person ein
        # db.get plus ein Durchlauf über alle Listeneinträge des Mandanten, Bereichs-Audit 05).
        participants = self.load_many(db, participant_ids, tenant_id=tenant_id)
        if not participants:
            return 0
        from app.services.audit_service import AuditService
        from app.services import erasure_journal

        ids = [participant.id for participant in participants]
        role_service.ensure_not_last_admin_removed(db, tenant_id, ids)
        self._before_delete_finance(db, tenant_id, ids)
        self._clear_orphaned_list_references(db, tenant_id, set(ids))
        for participant in participants:
            erasure_journal.record(db, "app_user", participant.public_id, tenant_id=tenant_id)
            db.delete(participant)
        db.flush()
        # Nach dem Löschen (0950: nur gelöschte Konten; E-Mail/IP-Hash leert bereits der Trigger)
        AuditService().forget_actors(db, ids)
        # Nach dem Löschen (DEFINER-Funktion 0370 nimmt nur gelöschte Konten an)
        from app.auth_security import events as auth_events

        auth_events.forget_user(db, ids)
        db.commit()
        return len(participants)

    def load_many(self, db: Session, participant_ids: list[int], *, tenant_id: int) -> list[Participant]:
        """Personen des Mandanten in einer Abfrage (fremde/unbekannte IDs fallen weg)."""
        if not participant_ids:
            return []
        return list(
            db.scalars(
                select(Participant)
                .where(Participant.tenant_id == tenant_id, Participant.id.in_(set(participant_ids)))
                .order_by(Participant.id)
            )
        )

    def _existing_import_keys(self, db: Session, tenant_id: int) -> tuple[set[str], set[str]]:
        """Namen und E-Mails ALLER Personen des Mandanten (klein geschrieben). Vorher kam die
        Liste aus repository.list() mit dem Standard-Limit 100: ab der 101. Person wurde ein
        erneuter Import doppelt angelegt (Bereichs-Audit 05)."""
        rows = db.execute(
            select(func.lower(Participant.display_name), func.lower(func.trim(Participant.email))).where(Participant.tenant_id == tenant_id)
        ).all()
        names = {name for name, _ in rows if name}
        emails = {email for _, email in rows if email}
        return names, emails

    def import_csv(self, db: Session, csv_text: str, *, tenant_id: int) -> ParticipantImportResult:
        """Bisheriger CSV-Import (automatische Zuordnung über die Spaltennamen)."""
        table = tabular_import.parse_csv_text(csv_text)
        return self.import_rows(db, table, tenant_id=tenant_id, column_map=None)

    def preview_rows(
        self, db: Session, table: TabularData, *, tenant_id: int, column_map: dict[str, str] | None
    ) -> ParticipantImportPreview:
        """Vorschau ohne Schreiben: dieselbe Auswertung (Zuordnung, Dubletten, Fehler) wie import_rows."""
        columns = tabular_import.resolve_columns(table.headers, IMPORT_COLUMNS, column_map)
        existing_names, existing_emails = self._existing_import_keys(db, tenant_id)
        rows: list[ParticipantImportPreviewRow] = []
        for index, cells in enumerate(table.rows):
            planned = _plan_import_row(table, index, cells, columns, existing_names, existing_emails)
            if planned is None:
                continue
            if planned.status == "new":
                existing_names.add(planned.display_name.lower())
                if planned.email:
                    existing_emails.add(planned.email.lower())
            rows.append(planned)
        return ParticipantImportPreview(
            format=table.format,
            detected_columns=table.headers,
            samples=_column_samples(table),
            resolved_map={field: headers[0] for field, headers in columns.items()},
            rows=rows,
            new_count=sum(1 for row in rows if row.status == "new"),
            duplicate_count=sum(1 for row in rows if row.status == "duplicate"),
            error_count=sum(1 for row in rows if row.status == "error"),
            skipped_count=sum(1 for row in rows if row.status == "skipped"),
        )

    def import_rows(
        self, db: Session, table: TabularData, *, tenant_id: int, column_map: dict[str, str] | None
    ) -> ParticipantImportResult:
        """Legt Personen aus einer Tabelle an (CSV oder XLSX, tabular_import.py).

        Zuordnung: ``column_map`` (Zielfeld → Spaltenkopf) oder ohne sie der Synonym-Vorschlag.
        Dubletten (Anzeigename oder E-Mail, über alle Personen des Mandanten und innerhalb der
        Datei) werden übersprungen. Jede Zeile hat einen eigenen Savepoint: eine kaputte Zeile
        verhindert die übrigen nicht."""
        columns = tabular_import.resolve_columns(table.headers, IMPORT_COLUMNS, column_map)
        # Doppelt abgeschickter Import (F-375, Entscheid E10): Mandantenzeile sperren, bevor die
        # vorhandenen Personen gelesen werden - ein zweiter Import wartet bis zum Commit des ersten
        # und sieht dessen Personen als Dubletten. Gleiche Namen bleiben sonst erlaubt (keine
        # Unique-Regel); das Anlegen einzelner Personen sperrt nichts.
        db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
        existing_names, existing_emails = self._existing_import_keys(db, tenant_id)
        language = _import_language(db, tenant_id)

        imported: list[Participant] = []
        duplicates: list[str] = []
        errors: list[str] = []
        skipped: list[str] = []
        failures: list[Exception] = []

        for index, cells in enumerate(table.rows):
            planned = _plan_import_row(table, index, cells, columns, existing_names, existing_emails)
            if planned is None:
                continue
            row_label = str(planned.row_number)
            if planned.status == "duplicate":
                duplicates.append(planned.display_name)
                continue
            if planned.status == "skipped":
                skipped.append(row_label)
                continue
            if planned.status == "error":
                errors.append(row_label)
                continue
            try:
                participant = Participant(
                    tenant_id=tenant_id,
                    login_enabled=False,
                    preferred_language=language,
                    first_name=planned.first_name,
                    last_name=planned.last_name,
                    display_name=planned.display_name,
                    email=planned.email,
                    joined_at=planned.joined_at,
                    is_active=True,
                )
                # SAVEPOINT per row - a failed flush/constraint leaves the outer session in
                # "pending rollback" without one, which used to fail every subsequent row too
                # and made the final commit discard the entire batch, contradicting the
                # best-effort partial-import contract this function is designed for
                # (imported/duplicates/errors reported separately).
                with db.begin_nested():
                    db.add(participant)
                    db.flush()
                    role_service.assign_default_role(db, participant)
                    db.refresh(participant)
                imported.append(participant)
                existing_names.add(planned.display_name.lower())
                if planned.email:
                    existing_emails.add(planned.email.lower())
            except Exception as exc:  # noqa: BLE001
                # Keine rohen Exception-Texte (SQL-Details) an die Oberfläche (SECURITY-RULES 4.3):
                # nur die Zeilennummer, die das Frontend übersetzt anzeigt. Der Fehler selbst
                # landet im Fehlerprotokoll, da er hier geschluckt wird (CLAUDE.md, Punkt 4).
                # Protokolliert wird erst nach dem Commit, weil record_system_error selbst committet.
                _logger.warning("Personen-Import: Zeile %s nicht importierbar", row_label)
                failures.append(exc)
                errors.append(row_label)

        db.commit()
        for exc in failures:
            record_system_error(db, exc=exc, tenant_id=tenant_id)
        return ParticipantImportResult(imported=imported, duplicates=duplicates, errors=errors, skipped=skipped)

    def list_templates_for_participant(self, db: Session, participant_id: int) -> list[Template]:
        return self.repository.list_templates_for_participant(db, participant_id)

    def replace_templates_for_participant(self, db: Session, participant_id: int, template_ids: list[int]) -> list[Template]:
        templates = self.repository.replace_templates_for_participant(db, participant_id, template_ids)
        participant = self.repository.get(db, participant_id)
        if participant is not None:
            self.access_service.sync_user_access_from_participants(
                db,
                user_id=participant.id,
                tenant_id=participant.tenant_id,
            )
        db.commit()
        return templates


EMAIL_INVALID = {"code": "email_invalid", "message": "Ungültige E-Mail-Adresse."}


def _ensure_valid_notify_address(person, values: dict) -> None:
    """F-292 (Entscheid E10): Adressformat beim Speichern prüfen - eine neue Adresse und jede Adresse,
    an die als Person ohne Login Mitteilungen gehen. Bisher scheiterte eine Freitext-Adresse erst im
    Versand. Unveränderte Altbestände ohne Mitteilungen bleiben speicherbar (das Formular schickt
    alle Felder mit)."""
    email = values.get("email", person.email)
    if not email or not email.strip():
        return
    changed = "email" in values and email.strip().lower() != (person.email or "").strip().lower()
    notify = values.get("notify_without_login", person.notify_without_login) and not person.login_enabled
    if (changed or notify) and not account_notifications.is_single_address(email):
        raise HTTPException(status_code=400, detail=EMAIL_INVALID)


def _newly_left(person, values: dict) -> bool:
    """Wird die Person mit dieser Änderung zur Ausgetretenen (Austrittsdatum vor heute, has_left)?"""
    if "left_at" not in values or values["left_at"] is None or person.has_left:
        return False
    from app.services.todo_fine_service import today

    return values["left_at"] < today()


def _newly_returned(person, values: dict) -> bool:
    """Wiedereintritt: eine Ausgetretene (has_left) bekommt kein bzw. ein Austrittsdatum ab heute.
    Alte Sitzungen und Einmal-Links aus der Zeit vor dem Austritt gelten dann nicht wieder
    (Security-Review 1.5.2, N1)."""
    if "left_at" not in values or not person.has_left:
        return False
    from app.services.todo_fine_service import today

    return values["left_at"] is None or values["left_at"] >= today()


def _account_relevant_change(person, values: dict) -> bool:
    """Ändert sich E-Mail oder Aktiv-Status, verlieren offene Einmal-Links ihre Gültigkeit."""
    email = values.get("email", person.email)
    if "email" in values and (email or "").strip().lower() != (person.email or "").strip().lower():
        return True
    return values.get("is_active", person.is_active) is False and person.is_active
