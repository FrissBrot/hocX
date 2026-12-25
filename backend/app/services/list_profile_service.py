"""Profil aus Listen, Zuweisungs-Journal und System-Liste «Funktionen» (hocX 1.17, P3).

Konzept ``personen-listen-KONZEPT-v2`` Abschnitte 2 und 3; Entscheide R1 (Journal automatisch,
Datumsspalte «Seit» zum Rückdatieren), R2 (nur Listen mit «Im Profil zeigen», «Funktionen» immer),
R4 (leere System-Liste, bestehende Liste übernehmbar), R6 (in 1.17 gelten alle Profil-Listen als
«intern»).

**Profil-Liste:** ``list_definition.show_in_profile``. Im Profil steht je zugewiesenem Eintrag nur die
Bezeichnung (Textspalte mit Rolle «Bezeichnung»), nie andere Spalten. Welche Personenspalten zählen,
steht als Spalten-Keys in ``profile_config.person_columns`` (leer = Spalte «Verantwortliche»); die
Rolle «gültig seit» als ``profile_config.since_column`` (Datumsspalte).

**Journal** (``list_assignment``): abgeleitet wie ``circle_member`` mit Quelle. ``sync_definition``
vergleicht Soll (Einträge × zählende Spalten × Personen) und Ist (laufende Zeilen) einer Liste:
neue Zuweisung → Zeile mit ``valid_from`` = «Seit»-Wert, sonst heute (beim Einschalten: leer =
«seit unbekannt»); weggefallene → ``valid_to`` = heute, oder die Zeile entfällt, wenn sie heute
(oder später) begann (kommt und geht am selben Tag = keine Zeile). Geführt im selben Haken wie der
Kreis-Abgleich (``circle_source_service.after_list_change``), nachts korrigiert der Job
``list_assignment_sync``. Ausgeschaltete Listen werden nicht abgeglichen (Journal bleibt stehen).

**System-Liste** (``system_key = 'function'``): je Mandant genau eine, angelegt in Migration 1520
und für neue Organisationen über ``ensure_function_list``. Nicht löschbar, nicht deaktivierbar, nie
aus dem Profil; Kernspalten (Bezeichnung und Verantwortliche) nicht löschbar, Typ und Rolle nicht
änderbar (409). ``set_function_list`` macht eine bestehende Liste zur Funktions-Liste: nur das
Kennzeichen wandert, Einträge, Kreise, Abgaben und Verantwortliche bleiben.

**Sicht** (``visible_rows``): die Person selbst sieht alle eigenen Zeilen; andere angemeldete Personen
bis zu ihrer Höchststufe (in 1.17 alle Profil-Listen «intern»). Wer die Person überhaupt sehen darf
(``participants.read``), prüft die Route.

Mandantentrennung: Listen, Einträge und Personen immer über ``tenant_id``; das Journal trägt eine
eigene ``tenant_id`` mit RLS und Fremdschlüsseln auf Liste und Person desselben Mandanten.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today
from app.models import ListAssignment, ListColumn, ListDefinition, ListEntry, Participant, Tenant
from app.services import field_values, list_columns
from app.services.audit_service import AuditService

_logger = logging.getLogger(__name__)
audit = AuditService()

SYSTEM_FUNCTION = "function"
PROFILE_LABEL_MAX = 60
LABEL_TEXT_MAX = 500
COLUMN_TITLE_MAX = 200
NOTE_MAX = 200

# Texte der System-Liste je Sprache (gleiche Werte wie Migration 1520): Liste, Zusatz bei
# Namensgleichheit, Profil-Bezeichnung, Spalten Funktion/Personen/Gremium/Seit
SYSTEM_TEXTS: dict[str, tuple[str, str, str, str, str, str, str]] = {
    "de": ("Funktionen", "Profil", "Funktion", "Funktion", "Personen", "Gremium", "Seit"),
    "fr": ("Fonctions", "profil", "Fonction", "Fonction", "Personnes", "Organe", "Depuis"),
    "it": ("Funzioni", "profilo", "Funzione", "Funzione", "Persone", "Organo", "Dal"),
    "en": ("Functions", "profile", "Function", "Function", "People", "Body", "Since"),
}


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


class ProfileSettingsError(ValueError):
    """Kuratierter Eingabefehler der Profil-Einstellungen (Route antwortet 422 mit ``code``)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code

    def detail(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


# ── Einstellungen einer Liste lesen ──────────────────────────────────────────────────────────


def is_system(definition: ListDefinition | None) -> bool:
    return definition is not None and definition.system_key == SYSTEM_FUNCTION


def _config(definition: ListDefinition) -> dict[str, Any]:
    config = definition.profile_config
    return config if isinstance(config, dict) else {}


def person_columns(definition: ListDefinition | None) -> list[ListColumn]:
    """Personenspalten, die fürs Profil zählen: gewählte (nur Personen-Typen, unbekannte Keys
    fallen weg), sonst die Spalte «Verantwortliche»."""
    if definition is None:
        return []
    columns = list_columns.columns_of(definition)
    keys = _config(definition).get("person_columns")
    chosen = []
    if isinstance(keys, list):
        wanted = [key for key in keys if isinstance(key, str)]
        chosen = [c for c in columns if c.key in wanted and c.value_type in list_columns.PARTICIPANT_TYPES]
    if chosen:
        return chosen
    # Ohne Wahl: Spalte «Verantwortliche» bzw. erste Personenspalte, auch bei vertraulichen Listen (P5)
    responsible = list_columns.responsible_column(definition, any_level=True)
    return [responsible] if responsible is not None else []


def since_column(definition: ListDefinition | None) -> ListColumn | None:
    if definition is None:
        return None
    key = _config(definition).get("since_column")
    if not isinstance(key, str):
        return None
    return next((c for c in list_columns.columns_of(definition) if c.key == key and c.value_type == field_values.DATE), None)


def label_column(definition: ListDefinition | None) -> ListColumn | None:
    """Bezeichnung im Profil: nur eine Textspalte mit Rolle «Bezeichnung» (Termin-Titel könnten
    Termine verraten, die die lesende Person nicht sieht)."""
    if definition is None or definition.label_column_id is None:
        return None
    column = list_columns.column_by_id(definition, definition.label_column_id)
    return column if column is not None and column.value_type == field_values.TEXT else None


def protected_column_ids(definition: ListDefinition | None) -> set[int]:
    """Kernspalten der Funktions-Liste: Bezeichnung und Verantwortliche."""
    if not is_system(definition):
        return set()
    return {cid for cid in (definition.label_column_id, definition.responsible_column_id) if cid is not None}


def profile_label_of(definition: ListDefinition) -> str:
    return (definition.profile_label or "").strip() or definition.name


def read_fields(definition: ListDefinition) -> dict[str, Any]:
    """Felder für ``ListDefinitionRead`` (Spalten als Keys)."""
    since = since_column(definition)
    by_id = {column.id: column.key for column in list_columns.columns_of(definition)}
    chosen = _config(definition).get("person_columns")
    return {
        "show_in_profile": bool(definition.show_in_profile),
        "profile_label": definition.profile_label,
        "profile_person_columns": [c.key for c in person_columns(definition)] if isinstance(chosen, list) and chosen else [],
        "since_column_id": since.key if since is not None else None,
        "system_key": definition.system_key,
        "protected_column_ids": [by_id[cid] for cid in sorted(protected_column_ids(definition)) if cid in by_id],
    }


# ── Einstellungen ändern (PATCH /lists/{id}) ─────────────────────────────────────────────────


def apply_settings(definition: ListDefinition, values: dict[str, Any]) -> bool:
    """Profil-Einstellungen aus dem PATCH prüfen und setzen (ohne Commit). Liefert True, wenn die
    Liste dadurch ins Profil kommt (danach Erstabgleich mit «seit unbekannt»)."""
    show = values.pop("show_in_profile", None)
    label = values.pop("profile_label", ...)
    person_keys = values.pop("profile_person_columns", None)
    since_key = values.pop("since_column_id", ...)
    if is_system(definition):
        if show is False:
            raise ProfileSettingsError("list_system_profile_required", "Die Funktions-Liste erscheint immer im Profil.")
        if values.get("is_active") is False:
            raise ProfileSettingsError("list_system_active_required", "Die Funktions-Liste lässt sich nicht deaktivieren.")
    by_key = {column.key: column for column in list_columns.columns_of(definition)}
    config = dict(_config(definition))
    if person_keys is not None:
        keys: list[str] = []
        for key in person_keys:
            column = by_key.get(key)
            if column is None or column.value_type not in list_columns.PARTICIPANT_TYPES:
                raise ProfileSettingsError("list_profile_column_invalid", "Fürs Profil zählen nur Personenspalten dieser Liste.")
            if key not in keys:
                keys.append(key)
        config["person_columns"] = keys
    if since_key is not ...:
        if since_key is None:
            config.pop("since_column", None)
        else:
            column = by_key.get(since_key)
            if column is None or column.value_type != field_values.DATE:
                raise ProfileSettingsError("list_profile_since_invalid", "«Gültig seit» braucht eine Datumsspalte dieser Liste.")
            config["since_column"] = since_key
    if config != _config(definition):
        definition.profile_config = config
    if label is not ...:
        cleaned = (label or "").strip()
        definition.profile_label = cleaned[:PROFILE_LABEL_MAX] or None
    enabled = False
    if show is True and not definition.show_in_profile:
        definition.show_in_profile = True
        enabled = True
    elif show is False:
        definition.show_in_profile = False
    return enabled


def check_ready(definition: ListDefinition) -> None:
    """Eine Profil-Liste braucht eine Bezeichnung (Textspalte) und eine zählende Personenspalte."""
    if not definition.show_in_profile:
        return
    if label_column(definition) is None:
        raise ProfileSettingsError("list_profile_label_missing", "Für «Im Profil zeigen» braucht die Liste eine Textspalte als Bezeichnung.")
    if not person_columns(definition):
        raise ProfileSettingsError("list_profile_person_missing", "Für «Im Profil zeigen» braucht die Liste eine Personenspalte.")


def guard_roles(definition: ListDefinition, values: dict[str, Any]) -> None:
    """Funktions-Liste: Rollen «Bezeichnung» und «Verantwortliche» bleiben (409)."""
    if not is_system(definition):
        return
    for role in ("label_column_id", "responsible_column_id"):
        if role in values and values[role] != getattr(definition, role):
            raise _error(status.HTTP_409_CONFLICT, "list_system_column_protected",
                         "Bezeichnung und Personen der Funktions-Liste lassen sich nicht umstellen.")


def guard_delete(definition: ListDefinition) -> None:
    if is_system(definition):
        raise _error(status.HTTP_409_CONFLICT, "list_system_protected",
                     "Die Funktions-Liste lässt sich nicht löschen. In den Einstellungen kann eine andere Liste ihre Rolle übernehmen.")


def guard_column(definition: ListDefinition, column: ListColumn) -> None:
    """Kernspalte der Funktions-Liste löschen oder Typ ändern: 409."""
    if column.id in protected_column_ids(definition):
        raise _error(status.HTTP_409_CONFLICT, "list_system_column_protected",
                     "Diese Spalte gehört zur Funktions-Liste und lässt sich weder löschen noch im Typ ändern.")


# ── System-Liste anlegen und übertragen ──────────────────────────────────────────────────────


def function_list(db: Session, tenant_id: int) -> ListDefinition | None:
    return db.scalar(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.system_key == SYSTEM_FUNCTION))


def ensure_function_list(db: Session, tenant_id: int) -> ListDefinition:
    """Leere Funktions-Liste anlegen, falls die Organisation keine hat (neue Organisation, Import,
    Klon, Nachtlauf). Ohne Commit; nichts wird geraten oder zusammengelegt."""
    existing = function_list(db, tenant_id)
    if existing is not None:
        return existing
    from app.services.tenant_locale import default_language_for

    texts = SYSTEM_TEXTS.get(default_language_for(db, tenant_id)) or SYSTEM_TEXTS["de"]
    list_name, suffix, profile_label, c_label, c_people, c_body, c_since = texts
    taken = set(db.scalars(select(ListDefinition.name).where(ListDefinition.tenant_id == tenant_id)))
    name, number = list_name, 1
    while name in taken:
        name = f"{list_name} ({suffix}{f' {number}' if number > 1 else ''})"
        number += 1
    definition = ListDefinition(tenant_id=tenant_id, name=name, is_active=True, show_in_profile=True, profile_label=profile_label,
                                system_key=SYSTEM_FUNCTION)
    definition.columns = [
        ListColumn(title=c_label, value_type=field_values.TEXT, sort_index=10, config_json={}, is_required=True),
        ListColumn(title=c_people, value_type=field_values.PARTICIPANTS, sort_index=20, config_json={}, is_required=False),
        ListColumn(title=c_body, value_type=field_values.CHOICE, sort_index=30, config_json={"options": []}, is_required=False),
        ListColumn(title=c_since, value_type=field_values.DATE, sort_index=40, config_json={}, is_required=False),
    ]
    db.add(definition)
    db.flush()
    label, people, _body, since = definition.columns
    definition.label_column_id = label.id
    definition.responsible_column_id = people.id
    definition.profile_config = {"person_columns": [people.key], "since_column": since.key}
    db.flush()
    return definition


def candidates(db: Session, tenant_id: int) -> list[ListDefinition]:
    """Listen, die Funktions-Liste werden können: aktiv, Textspalte als Bezeichnung, Personenspalte."""
    rows = db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id).order_by(ListDefinition.name)).all()
    return [d for d in rows if is_system(d) or (d.is_active and label_column(d) is not None and list_columns.responsible_column(d) is not None)]


def set_function_list(db: Session, actor, tenant_id: int, list_id: uuid.UUID) -> ListDefinition:
    """Eine bestehende Liste zur Funktions-Liste machen (Entscheid R4). Nur das Kennzeichen wandert:
    Einträge, Kreis-Bindungen, Abgaben und Verantwortliche der Liste bleiben, keine Kreis-
    Mitgliedschaft ändert sich. Die bisherige Funktions-Liste wird eine gewöhnliche Liste (bleibt im
    Profil). Rollen fehlen → die erste passende Spalte wird ausdrücklich gesetzt."""
    target = db.scalar(
        select(ListDefinition).where(ListDefinition.public_id == list_id, ListDefinition.tenant_id == tenant_id).with_for_update()
    )
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "list_not_found", "Liste nicht gefunden")
    if is_system(target):
        return target
    label = label_column(target) or next((c for c in list_columns.columns_of(target) if c.value_type == field_values.TEXT), None)
    responsible = list_columns.responsible_column(target)
    if not target.is_active or label is None or responsible is None:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "list_function_unsuitable",
                     "Die Funktions-Liste braucht eine aktive Liste mit Textspalte (Bezeichnung) und Personenspalte.")
    previous = db.scalar(
        select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.system_key == SYSTEM_FUNCTION).with_for_update()
    )
    if previous is not None:
        previous.system_key = None
        db.flush()
    enabled = not target.show_in_profile
    target.label_column_id = label.id
    target.responsible_column_id = responsible.id
    target.system_key = SYSTEM_FUNCTION
    target.show_in_profile = True
    if not (target.profile_label or "").strip():
        texts = SYSTEM_TEXTS.get(_language(db, tenant_id)) or SYSTEM_TEXTS["de"]
        target.profile_label = texts[2]
    db.flush()
    sync_definition(db, target, initial=enabled)
    audit.log(db, action="list.function_list_changed", actor=actor, tenant_id=tenant_id, entity_type="list_definition", entity_id=target.id,
              details={"previous": previous.id if previous is not None else None}, commit=False)
    db.commit()
    return target


def switch_preview(db: Session, tenant_id: int, list_id: uuid.UUID) -> dict[str, Any]:
    """Zahlen für die Rückfrage beim Wechsel der Funktions-Liste (1.18, nur lesend): Einträge der Liste,
    Personen, die danach in ihrem Profil die Einträge dieser Liste sehen, und die Lesekreise, die an
    der Liste hängen (sie bleiben an ihr gebunden, nur das Kennzeichen wandert)."""
    from app.models import Circle
    from app.models.entities import CircleSource

    target = db.scalar(select(ListDefinition).where(ListDefinition.public_id == list_id, ListDefinition.tenant_id == tenant_id))
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "list_not_found", "Liste nicht gefunden")
    entries = db.scalars(select(ListEntry.values_json).where(ListEntry.list_definition_id == target.id)).all()
    columns = person_columns(target)
    people: set[int] = set()
    for values in entries:
        for column in columns:
            people.update(list_columns.participant_ids_of((values or {}).get(column.key), column.value_type))
    known = set(db.scalars(select(Participant.id).where(Participant.tenant_id == tenant_id, Participant.id.in_(people)))) if people else set()
    source_ids = select(CircleSource.id).where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id == target.id)
    circles = db.scalar(select(func.count(Circle.id)).where(Circle.tenant_id == tenant_id, Circle.frozen_from_id.is_(None), Circle.source_id.in_(source_ids))) or 0
    return {"list_id": target.public_id, "name": target.name, "entries": len(entries), "people": len(known), "circles": int(circles)}


def _language(db: Session, tenant_id: int) -> str:
    from app.services.tenant_locale import default_language_for

    return default_language_for(db, tenant_id)


# ── Journal abgleichen ───────────────────────────────────────────────────────────────────────


@dataclass
class SyncResult:
    opened: int = 0
    closed: int = 0
    dropped: int = 0
    updated: int = 0

    @property
    def changed(self) -> int:
        return self.opened + self.closed + self.dropped + self.updated


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value[:limit] or None


def sync_definition(db: Session, definition: ListDefinition, *, today: date | None = None, initial: bool = False) -> SyncResult:
    """Journal einer Liste an ihre Einträge angleichen (ohne Commit). Nur für Profil-Listen."""
    result = SyncResult()
    if not definition.show_in_profile:
        return result
    today = today or swiss_today()
    tenant_id = definition.tenant_id
    columns = person_columns(definition)
    label = label_column(definition)
    since = since_column(definition)
    multiple = len(columns) > 1
    entries = db.execute(
        select(ListEntry.id, ListEntry.values_json, ListEntry.source).where(ListEntry.list_definition_id == definition.id)
    ).all()
    # P6 (1.18): Einträge mit Herkunft hitobito pflegt der hitobito-Abgleich selbst (Journal mit dem
    # «Seit» je Person aus ``start_on``); der allgemeine Abgleich fasst sie nicht an.
    managed_entry_ids = {entry_id for entry_id, _values, source in entries if source == "hitobito"}
    wanted: dict[tuple[int, str, int], dict[str, Any]] = {}
    people: set[int] = set()
    for entry_id, values, source in entries:
        if source == "hitobito":
            continue
        values = values or {}
        label_text = _clip(list_columns.text_of(values.get(label.key), label), LABEL_TEXT_MAX) if label is not None else None
        since_value = field_values.date_of(values.get(since.key)) if since is not None else None
        for column in columns:
            for user_id in list_columns.participant_ids_of(values.get(column.key), column.value_type):
                people.add(user_id)
                wanted[(entry_id, column.key, user_id)] = {
                    "label_text": label_text, "since": since_value,
                    "column_title": _clip(column.title, COLUMN_TITLE_MAX) if multiple else None,
                }
    # Nur Personen dieses Mandanten (Werte sind beim Speichern geprüft; gelöschte Personen fallen weg)
    known = set(db.scalars(select(Participant.id).where(Participant.tenant_id == tenant_id, Participant.id.in_(people)))) if people else set()
    wanted = {key: value for key, value in wanted.items() if key[2] in known}
    # Von Hand nachgetragene Zeilen (``manual``) rührt der Abgleich nie an (P10, Spez §1); sie sind
    # immer beendet und tauchen hier ohnehin nicht auf - der Filter macht die Zusage ausdrücklich.
    running = db.scalars(
        select(ListAssignment).where(
            ListAssignment.tenant_id == tenant_id, ListAssignment.list_definition_id == definition.id,
            ListAssignment.valid_to.is_(None), ListAssignment.origin == "sync",
        ).with_for_update()
    ).all()
    seen: set[tuple[int, str, int]] = set()
    for row in running:
        # Laufende Zeilen eines hitobito-Eintrags gehören dem hitobito-Abgleich; hier nicht schliessen.
        if row.list_entry_id is not None and row.list_entry_id in managed_entry_ids:
            continue
        key = (row.list_entry_id, row.column_key, row.user_id) if row.list_entry_id is not None else None
        want = wanted.get(key) if key is not None else None
        if want is None or key in seen:
            if row.valid_from is not None and row.valid_from >= today:
                db.delete(row)
                result.dropped += 1
            else:
                row.valid_to = today
                row.updated_at = _now()
                result.closed += 1
            continue
        seen.add(key)
        changes: dict[str, Any] = {}
        if want["label_text"] != row.label_text:
            changes["label_text"] = want["label_text"]
        if want["column_title"] != row.column_title:
            changes["column_title"] = want["column_title"]
        if want["since"] is not None and want["since"] != row.valid_from:
            # Rückdatieren über die Spalte «Seit» (R1): der Wert gilt als Beginn der laufenden Zuweisung
            changes["valid_from"] = want["since"]
        if changes:
            for name, value in changes.items():
                setattr(row, name, value)
            row.updated_at = _now()
            result.updated += 1
    for key, want in wanted.items():
        if key in seen:
            continue
        entry_id, column_key, user_id = key
        valid_from = want["since"] if want["since"] is not None else (None if initial else today)
        db.add(ListAssignment(
            tenant_id=tenant_id, list_definition_id=definition.id, list_entry_id=entry_id, column_key=column_key, user_id=user_id,
            valid_from=valid_from, label_text=want["label_text"], column_title=want["column_title"],
        ))
        result.opened += 1
    db.flush()
    return result


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def after_list_change(db: Session, definition: ListDefinition) -> None:
    """Haken nach jeder gespeicherten Listenänderung (gleicher Schritt wie der Kreis-Abgleich).
    Best effort wie der Kreis-Abgleich: die Liste ist schon gespeichert (alle Aufrufer committen
    vorher); ein Fehler landet im Fehlerprotokoll, der Nachtlauf gleicht nach."""
    if not definition.show_in_profile:
        return
    try:
        sync_definition(db, definition)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - Liste ist gespeichert; Fehler sichtbar machen, Job gleicht nach
        db.rollback()
        from app.core.error_log import record_system_error

        record_system_error(db, exc=exc, tenant_id=definition.tenant_id)


def run_job(db: Session) -> dict[str, int]:
    """Nachtlauf ``list_assignment_sync``: je Mandant die Funktions-Liste sicherstellen und alle
    Profil-Listen neu abgleichen. Soll: keine Abweichung (jede Änderung gleicht beim Speichern ab);
    gezählt werden Abweichungen durch Wege ausserhalb der Listen-Routen oder abgebrochene Abgleiche."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "lists": 0, "deviations": 0, "created_function_lists": 0, "failed": 0}
    tenant_ids = list(db.scalars(select(Tenant.id).order_by(Tenant.id)))
    db.commit()
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                if function_list(db, tenant_id) is None:
                    ensure_function_list(db, tenant_id)
                    stats["created_function_lists"] += 1
                definitions = db.scalars(
                    select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.show_in_profile.is_(True)).order_by(ListDefinition.id)
                ).all()
                for definition in definitions:
                    stats["deviations"] += sync_definition(db, definition).changed
                    stats["lists"] += 1
                db.commit()
                stats["tenants"] += 1
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    if stats["deviations"]:
        _logger.warning("Nachtabgleich Zuweisungs-Journal: %s Abweichungen korrigiert", stats["deviations"])
    return stats


# ── Lesen fürs Profil ────────────────────────────────────────────────────────────────────────


def _viewer_level(viewer) -> int:
    """R6 mit P5 (1.18): Profil-Listen sieht, wer ihre Stufe sieht - «intern» ab Höchststufe «intern»,
    «vertraulich» nur mit Höchststufe 2 UND MFA-Nachweis (``clearance_for``)."""
    from app.services import list_classification

    return list_classification.max_level(viewer)


def visible_lists(db: Session, viewer, *, own: bool) -> list[ListDefinition]:
    """Die eine Stelle, die entscheidet, welche Profil-Listen eine Person sieht (Konzept 2.5). Eine
    Liste über der Stufe der Person fehlt ganz (kein Zähler, kein leerer Titel). Eigene Zuweisungen
    (``own``) sieht die Person immer - wie in der Auskunft."""
    from app.services import list_classification

    query = select(ListDefinition).where(ListDefinition.tenant_id == viewer.current_tenant_id, ListDefinition.show_in_profile.is_(True))
    if not own:
        query = query.where(list_classification.level_clause(_viewer_level(viewer)))
    return list(db.scalars(query))


def visible_rows(db: Session, viewer, person: Participant, *, history: bool) -> list[dict[str, Any]]:
    """Zuweisungen einer Person aus allen für ``viewer`` sichtbaren Profil-Listen: laufende zuerst
    (Funktions-Liste vorne), mit ``history`` auch beendete. Nur Bezeichnung, Spaltentitel (bei
    mehreren zählenden Spalten), Zeitraum und Liste - nie andere Spalten."""
    own = viewer.user_id == person.id
    lists = {d.id: d for d in visible_lists(db, viewer, own=own)}
    if not lists:
        return []
    query = select(ListAssignment).where(
        ListAssignment.tenant_id == viewer.current_tenant_id, ListAssignment.user_id == person.id,
        ListAssignment.list_definition_id.in_(lists),
    )
    if not history:
        query = query.where(ListAssignment.valid_to.is_(None))
    rows = db.scalars(query).all()
    from app.core.permissions import P

    may_edit = viewer.can(P.MEETINGS_EDIT)
    # Welche der zugrunde liegenden Einträge sind fremdverwaltet (hitobito, P6)? Diese Zeilen pflegt
    # der hitobito-Abgleich; in hocX sind sie gesperrt (Read-API sagt es, Frontend zeigt «Verwaltet
    # über …»; die Schreib-Endpunkte lehnen sie ohnehin mit 409 ``entry_managed`` ab).
    entry_ids = {row.list_entry_id for row in rows if row.list_entry_id is not None}
    managed_entry_ids: set[int] = set()
    if entry_ids:
        managed_entry_ids = set(db.scalars(
            select(ListEntry.id).where(ListEntry.id.in_(entry_ids), ListEntry.source == "hitobito")
        ))
    result = []
    for row in rows:
        definition = lists[row.list_definition_id]
        # «Seit»: korrigierter Beginn (``manual_valid_from``) hat Vorrang vor dem abgeglichenen ``valid_from`` (P10).
        effective_from = row.manual_valid_from or row.valid_from
        managed = row.list_entry_id is not None and row.list_entry_id in managed_entry_ids
        result.append({
            "assignment_id": row.public_id if may_edit else None,
            "list_id": definition.public_id if may_edit else None,
            "list_name": definition.name,
            "label": profile_label_of(definition),
            "is_function": is_system(definition),
            "value": row.label_text or "",
            "column_title": row.column_title,
            "valid_from": effective_from,
            "valid_to": row.valid_to,
            "current": row.valid_to is None,
            "origin": row.origin,
            # Herkunft aus der Mitgliederdatenbank (hitobito): Zeile ist gesperrt, auch mit Recht.
            "managed": managed,
            # Pflegbar nur mit Bearbeitungsrecht UND wenn der Eintrag nicht fremdverwaltet ist.
            "can_edit": may_edit and not managed,
        })
    result.sort(key=lambda r: (not r["current"], not r["is_function"], r["label"].casefold(), r["value"].casefold(),
                               -(r["valid_to"] or date.max).toordinal()))
    return result


# ── Export / Import / Klon ───────────────────────────────────────────────────────────────────


def export_rows(db: Session, tenant_id: int, user_reference) -> list[dict[str, Any]]:
    rows = db.scalars(select(ListAssignment).where(ListAssignment.tenant_id == tenant_id).order_by(ListAssignment.id)).all()
    return [{
        "list_definition_id": row.list_definition_id, "list_entry_id": row.list_entry_id, "column_key": row.column_key,
        "user_id": user_reference(row.user_id), "valid_from": row.valid_from.isoformat() if row.valid_from else None,
        "valid_to": row.valid_to.isoformat() if row.valid_to else None, "label_text": row.label_text, "column_title": row.column_title,
        # P10 (1810): von Hand gepflegter Verlauf. ``edited_by`` ist ein Konto und wandert nicht mit
        # (am Ziel unbekannt); Herkunft, korrigierter Beginn und Notiz bleiben erhalten.
        "origin": row.origin,
        "manual_valid_from": row.manual_valid_from.isoformat() if row.manual_valid_from else None,
        "note": row.note,
    } for row in rows]


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def restore_rows(db: Session, tenant_id: int, rows: list[dict[str, Any]], *, list_map: dict[int, int], entry_map: dict[int, int],
                 user_id_for) -> int:
    """Journal am Ziel (Import, Umzug) mit neuen IDs. Fremde oder unbekannte Verweise fallen weg;
    eine laufende Zeile ohne Eintrag wird beendet statt doppelt zu laufen. Ohne Commit."""
    count = 0
    running: set[tuple[int, str, int]] = set()
    # Eintrag und Spalte müssen zur Liste der Zeile gehören (beschädigtes Archiv: Zeile entfällt)
    new_entries = [entry_id for entry_id in entry_map.values() if entry_id is not None]
    entry_list = dict(db.execute(select(ListEntry.id, ListEntry.list_definition_id).where(ListEntry.id.in_(new_entries))).all()) if new_entries else {}
    keys_by_list: dict[int, set[str]] = {}
    for list_id, key in db.execute(select(ListColumn.list_definition_id, ListColumn.key).where(ListColumn.list_definition_id.in_(list(list_map.values())))).all() if list_map else []:
        keys_by_list.setdefault(list_id, set()).add(key)
    for row in rows:
        new_list = list_map.get(row.get("list_definition_id"))
        user_id = user_id_for(row.get("user_id"))
        column_key = row.get("column_key")
        if new_list is None or user_id is None or not isinstance(column_key, str) or not 0 < len(column_key) <= 64:
            continue
        entry_id = entry_map.get(row.get("list_entry_id")) if row.get("list_entry_id") is not None else None
        if entry_id is not None and entry_list.get(entry_id) != new_list:
            continue
        if entry_id is not None and column_key not in keys_by_list.get(new_list, set()):
            continue
        valid_from, valid_to = _date(row.get("valid_from")), _date(row.get("valid_to"))
        if valid_from and valid_to and valid_to < valid_from:
            continue
        # P10 (1810): Herkunft nur sync/manual; manuelle Zeilen sind beendet (manual + laufend wäre
        # ein Widerspruch zum Nachtlauf). Korrigierter Beginn und Notiz über die Allowlist.
        origin = "manual" if row.get("origin") == "manual" and valid_to is not None else "sync"
        manual_valid_from = _date(row.get("manual_valid_from")) if origin == "sync" else None
        note = _clip(row.get("note") if isinstance(row.get("note"), str) else None, NOTE_MAX)
        if valid_to is None:
            key = (entry_id, column_key, user_id) if entry_id is not None else None
            if key is None or key in running:
                continue
            running.add(key)
        db.add(ListAssignment(
            tenant_id=tenant_id, list_definition_id=new_list, list_entry_id=entry_id, column_key=column_key, user_id=user_id,
            valid_from=valid_from, valid_to=valid_to,
            label_text=_clip(row.get("label_text") if isinstance(row.get("label_text"), str) else None, LABEL_TEXT_MAX),
            column_title=_clip(row.get("column_title") if isinstance(row.get("column_title"), str) else None, COLUMN_TITLE_MAX),
            origin=origin, manual_valid_from=manual_valid_from, note=note,
        ))
        count += 1
    db.flush()
    return count


def _clean_config(raw: Any) -> dict[str, Any]:
    """Profil-Einstellungen aus einem Archiv nur über eine Allowlist (Spalten-Keys, Längen, Anzahl)."""
    config: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return config
    columns = raw.get("person_columns")
    if isinstance(columns, list):
        config["person_columns"] = [key for key in columns if isinstance(key, str) and 0 < len(key) <= 64][:20]
    since = raw.get("since_column")
    if isinstance(since, str) and 0 < len(since) <= 64:
        config["since_column"] = since
    return config


def single_system_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Import: höchstens eine Liste mit ``system_key`` (ein beschädigtes Archiv bricht sonst ab);
    unbekannte Kennzeichen fallen weg, Funktions-Liste immer im Profil und aktiv."""
    seen = False
    result = []
    for row in rows:
        row = dict(row)
        if row.get("system_key") == SYSTEM_FUNCTION and not seen:
            seen = True
            row["show_in_profile"] = True
            row["is_active"] = True
        else:
            row["system_key"] = None
        row["profile_config"] = _clean_config(row.get("profile_config"))
        label = row.get("profile_label")
        row["profile_label"] = _clip(label, PROFILE_LABEL_MAX) if isinstance(label, str) else None
        row["show_in_profile"] = row.get("show_in_profile") is True
        # Klassifizierung (1.18, P5, Format 17): nur «intern»/«vertraulich»; ältere Archive «intern»
        row["classification"] = 2 if row.get("classification") == 2 else 1
        minimum = row.get("classification_min")
        row["classification_min"] = minimum if isinstance(minimum, int) and not isinstance(minimum, bool) and 0 <= minimum <= 2 else 0
        result.append(row)
    return result


# ── Verlauf von Hand pflegen (P10, Spez §1-§3) ───────────────────────────────────────────────


def entry_is_managed(entry: ListEntry | None) -> bool:
    """Ein Eintrag mit Herkunft hitobito (Rollen → Funktion, P6) ist fremdverwaltet: er lässt sich in
    hocX nicht von Hand pflegen (Route, Import, Umwandlung, Verlauf). Geändert wird in hitobito, der
    nächste Abgleich übernimmt den Stand. Wird die Verbindung ausgeschaltet, verliert der Eintrag die
    Herkunft (``source`` NULL) und ist wieder frei pflegbar (P6, Spez «Ausschalten»)."""
    return entry is not None and entry.source == "hitobito"


def _resolve_assignment(db: Session, tenant_id: int, assignment_id: uuid.UUID, *, lock: bool = True) -> ListAssignment:
    query = select(ListAssignment).where(ListAssignment.public_id == assignment_id, ListAssignment.tenant_id == tenant_id)
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        raise _error(status.HTTP_404_NOT_FOUND, "assignment_not_found", "Zuweisung nicht gefunden")
    return row


def _definition_visible(db: Session, viewer, list_definition_id: int) -> ListDefinition:
    from app.services import list_classification

    definition = db.scalar(
        select(ListDefinition).where(ListDefinition.id == list_definition_id, ListDefinition.tenant_id == viewer.current_tenant_id)
    )
    # Vertrauliche Liste ohne Stufe (P5): dieselbe Antwort wie eine unbekannte (kein Orakel)
    if definition is None or not list_classification.can_see(viewer, definition):
        raise _error(status.HTTP_404_NOT_FOUND, "list_not_found", "Liste nicht gefunden")
    return definition


def _definition_visible_by_public(db: Session, viewer, list_id: uuid.UUID) -> ListDefinition:
    from app.services import list_classification

    definition = db.scalar(
        select(ListDefinition).where(ListDefinition.public_id == list_id, ListDefinition.tenant_id == viewer.current_tenant_id)
    )
    if definition is None or not list_classification.can_see(viewer, definition):
        raise _error(status.HTTP_404_NOT_FOUND, "list_not_found", "Liste nicht gefunden")
    return definition


def _entry_or_404(db: Session, definition: ListDefinition, entry_id: uuid.UUID) -> ListEntry:
    entry = db.scalar(select(ListEntry).where(ListEntry.public_id == entry_id, ListEntry.list_definition_id == definition.id))
    if entry is None:
        raise _error(status.HTTP_404_NOT_FOUND, "entry_not_found", "Eintrag nicht gefunden")
    return entry


def _ensure_not_managed(entry: ListEntry | None) -> None:
    if entry_is_managed(entry):
        raise _error(status.HTTP_409_CONFLICT, "entry_managed",
                     "Dieser Eintrag kommt aus hitobito und lässt sich hier nicht von Hand pflegen.")


def ensure_entry_not_managed(entry: ListEntry | None) -> None:
    """Öffentlich (P6): ein hitobito-Eintrag ist auch über die Listen-Routen (bearbeiten/löschen)
    gesperrt, nicht nur im Verlauf. 409 ``entry_managed``."""
    _ensure_not_managed(entry)


def _managed_guard_for_row(db: Session, row: ListAssignment) -> None:
    """Fremdverwalteten Eintrag (P6) einer bestehenden Journal-Zeile sperren (freie Bezeichnung: kein Eintrag)."""
    if row.list_entry_id is None:
        return
    _ensure_not_managed(db.scalar(select(ListEntry).where(ListEntry.id == row.list_entry_id)))


def _person_or_404(db: Session, tenant_id: int, person_id: uuid.UUID) -> Participant:
    person = db.scalar(select(Participant).where(Participant.public_id == person_id, Participant.tenant_id == tenant_id))
    if person is None:
        raise _error(status.HTTP_404_NOT_FOUND, "person_not_found", "Person nicht gefunden")
    return person


def _effective_from(row: ListAssignment) -> date | None:
    return row.manual_valid_from or row.valid_from


def _overlap_exists(db: Session, tenant_id: int, list_entry_id: int | None, column_key: str, user_id: int,
                    frm: date | None, to: date | None, *, exclude_id: int = -1) -> bool:
    """Überschneidet sich die Person [frm, to) im selben Eintrag und derselben Spalte mit einem anderen
    Zeitraum? ``valid_to`` ist der erste Tag ohne (halboffenes Intervall). Freie Bezeichnungen (ohne
    Eintrag) haben keinen Slot und kollidieren nicht."""
    if list_entry_id is None:
        return False
    rows = db.scalars(select(ListAssignment).where(
        ListAssignment.tenant_id == tenant_id, ListAssignment.list_entry_id == list_entry_id,
        ListAssignment.column_key == column_key, ListAssignment.user_id == user_id, ListAssignment.id != exclude_id,
    )).all()
    lo, hi = frm or date.min, to or date.max
    for other in rows:
        o_lo, o_hi = _effective_from(other) or date.min, other.valid_to or date.max
        if lo < o_hi and o_lo < hi:
            return True
    return False


def _audit_edit(db: Session, actor, op: str, row: ListAssignment, **counters: Any) -> None:
    """Audit ``list_assignment.edited`` mit Zählern (Spez «Doku/Sicherheit/KI»). Keine Personendaten."""
    audit.log(db, action="list_assignment.edited", actor=actor, tenant_id=row.tenant_id,
              entity_type="list_assignment", entity_id=row.id,
              details={"op": op, "origin": row.origin, "list_definition_id": row.list_definition_id, **counters}, commit=False)


def _stamp(row: ListAssignment, actor, note: str | None) -> None:
    row.edited_by = actor.user_id
    row.edited_at = _now()
    row.note = _clip(note, NOTE_MAX)
    row.updated_at = _now()


def correct_dates(db: Session, actor, assignment_id: uuid.UUID, *, changes: dict[str, Any]) -> ListAssignment:
    """``PATCH /list-assignments/{id}``: Datum korrigieren. Beendete Zeile ``valid_from``/``valid_to``,
    laufende nur ``valid_from`` (gespeichert als ``manual_valid_from``, Vorrang in «Seit»)."""
    tenant_id = actor.current_tenant_id
    row = _resolve_assignment(db, tenant_id, assignment_id)
    _definition_visible(db, actor, row.list_definition_id)  # Sicht auf die Liste (P5) oder 404
    _managed_guard_for_row(db, row)
    note = changes.get("note") if "note" in changes else row.note
    if row.valid_to is None:
        if "valid_to" in changes:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "assignment_running_valid_to",
                         "Bei einer laufenden Zuweisung lässt sich nur der Beginn korrigieren.")
        new_from = changes.get("valid_from") if "valid_from" in changes else row.manual_valid_from
        if _overlap_exists(db, tenant_id, row.list_entry_id, row.column_key, row.user_id, new_from, None, exclude_id=row.id):
            raise _error(status.HTTP_409_CONFLICT, "assignment_overlap",
                         "Diese Person überschneidet sich in diesem Eintrag mit einem anderen Zeitraum.")
        row.manual_valid_from = new_from
    else:
        new_from = changes.get("valid_from") if "valid_from" in changes else row.valid_from
        new_to = changes.get("valid_to") if "valid_to" in changes else row.valid_to
        if new_to is None:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "assignment_valid_to_required",
                         "Eine beendete Zuweisung braucht ein Ende.")
        if new_from is not None and new_to < new_from:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "assignment_period_invalid", "Das Ende liegt vor dem Beginn.")
        if _overlap_exists(db, tenant_id, row.list_entry_id, row.column_key, row.user_id, new_from, new_to, exclude_id=row.id):
            raise _error(status.HTTP_409_CONFLICT, "assignment_overlap",
                         "Diese Person überschneidet sich in diesem Eintrag mit einem anderen Zeitraum.")
        # Bei einer beendeten Zeile sind valid_from/valid_to autoritativ; ein alter manual_valid_from
        # (aus der Zeit als laufende sync-Zeile) darf das «Seit» nicht länger überschatten (COALESCE).
        row.valid_from, row.valid_to, row.manual_valid_from = new_from, new_to, None
    _stamp(row, actor, note)
    _audit_edit(db, actor, "correct", row)
    db.flush()
    db.commit()
    return row


def add_history(db: Session, actor, list_id: uuid.UUID, *, person_id: uuid.UUID, entry_id: uuid.UUID | None,
                free_label: str | None, valid_from: date, valid_to: date, note: str | None) -> ListAssignment:
    """``POST /lists/{id}/assignments/history``: frühere Besetzung nachtragen (Eintrag ODER freie
    Bezeichnung, Person, von–bis Pflicht, in der Vergangenheit)."""
    tenant_id = actor.current_tenant_id
    definition = _definition_visible_by_public(db, actor, list_id)
    if not definition.show_in_profile:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "list_not_profile", "Diese Liste erscheint nicht im Profil.")
    columns = person_columns(definition)
    if not columns:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "list_profile_person_missing", "Die Liste hat keine zählende Personenspalte.")
    column = columns[0]
    if valid_from is None or valid_to is None:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "history_dates_required", "Von und bis sind Pflicht.")
    if valid_to < valid_from:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "history_period_invalid", "Das Ende liegt vor dem Beginn.")
    if valid_to >= swiss_today():
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "history_not_past", "Eine frühere Besetzung liegt ganz in der Vergangenheit.")
    person = _person_or_404(db, tenant_id, person_id)
    entry_internal: int | None = None
    if entry_id is not None:
        entry = _entry_or_404(db, definition, entry_id)
        _ensure_not_managed(entry)
        entry_internal = entry.id
        label_text = _clip(list_columns.label_of(entry, definition), LABEL_TEXT_MAX)
    else:
        cleaned = (free_label or "").strip()
        if not cleaned:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "history_label_required", "Eintrag oder Bezeichnung wählen.")
        label_text = _clip(cleaned, LABEL_TEXT_MAX)
    if _overlap_exists(db, tenant_id, entry_internal, column.key, person.id, valid_from, valid_to):
        raise _error(status.HTTP_409_CONFLICT, "assignment_overlap",
                     "Diese Person überschneidet sich in diesem Eintrag mit einem anderen Zeitraum.")
    row = ListAssignment(
        tenant_id=tenant_id, list_definition_id=definition.id, list_entry_id=entry_internal, column_key=column.key,
        user_id=person.id, valid_from=valid_from, valid_to=valid_to, label_text=label_text,
        column_title=_clip(column.title, COLUMN_TITLE_MAX) if len(columns) > 1 else None,
        origin="manual", edited_by=actor.user_id, edited_at=_now(), note=_clip(note, NOTE_MAX),
    )
    db.add(row)
    db.flush()
    _audit_edit(db, actor, "history", row)
    db.commit()
    return row


def delete_assignment(db: Session, actor, assignment_id: uuid.UUID) -> None:
    """``DELETE /list-assignments/{id}``: nur von Hand nachgetragene (``manual``) Zeilen."""
    tenant_id = actor.current_tenant_id
    row = _resolve_assignment(db, tenant_id, assignment_id)
    _definition_visible(db, actor, row.list_definition_id)  # Sicht auf die Liste (P5) oder 404
    if row.origin != "manual":
        raise _error(status.HTTP_409_CONFLICT, "assignment_not_manual",
                     "Nur von Hand nachgetragene Zeilen lassen sich löschen; abgeglichene ändern sich über die Liste.")
    _managed_guard_for_row(db, row)
    _audit_edit(db, actor, "delete", row)
    db.delete(row)
    db.commit()


def record_succession(db: Session, actor, list_id: uuid.UUID, entry_id: uuid.UUID, *, from_user: uuid.UUID,
                      to_user: uuid.UUID, on_date: date, column_key: str | None, note: str | None) -> dict[str, Any]:
    """``POST /lists/{id}/entries/{entry}/succession``: Person A → Person B per Stichtag D über den
    normalen Schreibweg (Kreis-Abgleich und MFA gebundener Listen gelten). Danach endet A am Vortag
    (``valid_to = D-1``, A3/Entscheid 18.12.) und B beginnt an D (als ``manual_valid_from`` der
    laufenden ``sync``-Zeile) - so entsteht keine scheinbare Ein-Tages-Doppelbesetzung an D."""
    from app.services import circle_source_service
    from app.services.list_service import ListService

    tenant_id = actor.current_tenant_id
    if on_date <= date.min:
        # Der Vorgänger endet am Vortag (D-1): vor dem kleinsten Datum gäbe es OverflowError, und zwar
        # erst nach dem Speichern der Liste. Darum vor jeder Änderung ablehnen.
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_date_invalid", "Das Datum des Wechsels ist ungültig.")
    definition = _definition_visible_by_public(db, actor, list_id)
    if not definition.show_in_profile:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "list_not_profile", "Diese Liste erscheint nicht im Profil.")
    # Nachfolge schreibt die Liste über den normalen Weg: an einer gebundenen Liste wie jede Änderung
    # nur mit MFA-Nachweis. Hier im Service, damit die Invariante für jeden Aufrufer gilt (Security-Review P10).
    circle_source_service.require_bound_list_proof(db, actor, definition)
    entry = _entry_or_404(db, definition, entry_id)
    _ensure_not_managed(entry)
    person_a = _person_or_404(db, tenant_id, from_user)
    person_b = _person_or_404(db, tenant_id, to_user)
    if person_a.id == person_b.id:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_same_person", "Vorgänger und Nachfolge sind dieselbe Person.")
    values = entry.values_json or {}
    columns = person_columns(definition)
    column = None
    if column_key:
        column = next((c for c in columns if c.key == column_key), None)
    if column is None:
        column = next((c for c in columns if person_a.id in list_columns.participant_ids_of(values.get(c.key), c.value_type)), None)
    if column is None:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_person_absent", "Diese Person ist in diesem Eintrag nicht eingetragen.")
    current_ids = list_columns.participant_ids_of(values.get(column.key), column.value_type)
    if person_a.id not in current_ids:
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_person_absent", "Diese Person ist in dieser Spalte nicht eingetragen.")
    running_a = db.scalar(select(ListAssignment).where(
        ListAssignment.tenant_id == tenant_id, ListAssignment.list_entry_id == entry.id,
        ListAssignment.column_key == column.key, ListAssignment.user_id == person_a.id, ListAssignment.valid_to.is_(None),
    ))
    if running_a is not None:
        a_from = _effective_from(running_a)
        if a_from is not None and on_date < a_from:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_date_before_start",
                         "Der Wechsel liegt vor dem Beginn der bisherigen Besetzung.")
        # A3 (Nutzer-Entscheid 18.12.): Der Vorgänger A endet am Vortag des Stichtags (D-1). Fällt der
        # Stichtag genau auf A's Beginn, läge A's Ende vor seinem Beginn (leere Zeitspanne) - A hielte
        # die Besetzung keinen einzigen Tag. Das lehnen wir hier vor jeder Änderung ab (sauberer als
        # eine ungültige Zeile), damit der Aufrufer ein Datum ab Beginn + 1 Tag wählt.
        if a_from is not None and on_date == a_from:
            raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "succession_date_equals_start",
                         "Der Wechsel muss nach dem Beginn der bisherigen Besetzung liegen; die bisherige Person endet am Vortag des Wechsels.")
    # Neue Besetzung der Spalte (intern): A raus, B rein
    new_ids = [pid for pid in current_ids if pid != person_a.id]
    if person_b.id not in new_ids:
        new_ids.append(person_b.id)
    if column.value_type == "participant":
        new_value = {"participant_id": person_b.id}
    else:
        new_value = {"participant_ids": new_ids}
    new_values = dict(values)
    new_values[column.key] = new_value
    # Normaler Schreibweg: Wirkung auf gebundene Kreise prüfen, speichern, Journal + Kreise nachführen
    circle_source_service.guard_list_change(db, actor, definition, entry_id=entry.id, new_values=new_values)
    ListService().repository.update_entry(db, entry, {"values_json": new_values})
    circle_source_service.after_list_change(db, actor, definition, reason="succession")
    # Daten nachziehen: A schliessen, B-Beginn auf D (laufende sync-Zeile behält ihr valid_from).
    # Der Abgleich (after_list_change) hat A soeben auf valid_to = heute (Ereignistag) beendet; wir
    # ziehen dieses Ende auf den Vortag des Stichtags (D-1).
    #
    # BEWUSSTE ABWEICHUNG von der valid_to-Konvention: die «von-bis»-Anzeige liest valid_to inklusiv
    # (letzter gehaltener Tag). Setzte die Nachfolge A's valid_to = D (wie der systemweite Abgleich,
    # der valid_to = Ereignistag schreibt), zeigte die Oberfläche A und B beide am Stichtag D -> eine
    # scheinbare Ein-Tages-Doppelbesetzung. Darum endet A hier am Vortag (D-1), B beginnt an D. Nur
    # dieser manuelle Nachfolge-Pfad weicht ab; sync_definition/after_list_change bleiben unverändert.
    today = swiss_today()
    predecessor_end = on_date - timedelta(days=1)
    counts = {"closed": 0, "opened": 0}
    closed_a = db.scalar(select(ListAssignment).where(
        ListAssignment.tenant_id == tenant_id, ListAssignment.list_entry_id == entry.id, ListAssignment.column_key == column.key,
        ListAssignment.user_id == person_a.id, ListAssignment.valid_to == today,
    ).order_by(ListAssignment.id.desc()))
    if closed_a is not None:
        a_start = _effective_from(closed_a)
        # a_start ist dank der Randfall-Prüfung oben nie > predecessor_end; die Bedingung wehrt eine
        # ungültige Zeile (valid_to < valid_from) dennoch defensiv ab.
        if a_start is None or predecessor_end >= a_start:
            closed_a.valid_to = predecessor_end
            _stamp(closed_a, actor, note)
            counts["closed"] = 1
            _audit_edit(db, actor, "succession", closed_a, role="predecessor")
    opened_b = db.scalar(select(ListAssignment).where(
        ListAssignment.tenant_id == tenant_id, ListAssignment.list_entry_id == entry.id, ListAssignment.column_key == column.key,
        ListAssignment.user_id == person_b.id, ListAssignment.valid_to.is_(None), ListAssignment.origin == "sync",
    ).order_by(ListAssignment.id.desc()))
    if opened_b is not None:
        opened_b.manual_valid_from = on_date
        _stamp(opened_b, actor, note)
        counts["opened"] = 1
        _audit_edit(db, actor, "succession", opened_b, role="successor")
    db.commit()
    return {"entry_id": entry.public_id, "column_key": column.key, **counts}


def entry_history(db: Session, actor, list_id: uuid.UUID, entry_id: uuid.UUID) -> list[dict[str, Any]]:
    """Verlauf eines Listen-Eintrags (Seitenbereich «Verlauf», P10): alle Journal-Zeilen dieses
    Eintrags über alle Personen, laufende zuerst. Nur lesend; Recht und Sicht prüft die Route/der
    Aufrufer (``meetings.edit`` + Sicht auf die Liste, P5)."""
    definition = _definition_visible_by_public(db, actor, list_id)
    entry = _entry_or_404(db, definition, entry_id)
    rows = db.scalars(select(ListAssignment).where(
        ListAssignment.tenant_id == actor.current_tenant_id, ListAssignment.list_entry_id == entry.id,
    )).all()
    ids = {row.user_id for row in rows}
    names = dict(db.execute(
        select(Participant.id, Participant.display_name).where(Participant.tenant_id == actor.current_tenant_id, Participant.id.in_(ids))
    ).all()) if ids else {}
    publics = dict(db.execute(
        select(Participant.id, Participant.public_id).where(Participant.tenant_id == actor.current_tenant_id, Participant.id.in_(ids))
    ).all()) if ids else {}
    result = [{
        "assignment_id": row.public_id,
        "person": names.get(row.user_id) or "",
        "person_id": publics.get(row.user_id),
        "valid_from": row.manual_valid_from or row.valid_from,
        "valid_to": row.valid_to,
        "current": row.valid_to is None,
        "origin": row.origin,
        "note": row.note,
    } for row in rows]
    result.sort(key=lambda r: (not r["current"], -((r["valid_to"] or date.max).toordinal()), (r["valid_from"] or date.min).toordinal()))
    return result
