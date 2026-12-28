"""Kreise aus Listen (hocX 1.16, Paket L1 «Kreis-Quelle», Konzept vom 12.12.2026, Entscheide 1/3/5/6).

Ein Kreis bekommt höchstens eine **Quelle** (``circle_source``, Migration 1160):

- ``list_column``: ein Kreis ← Personenspalte einer Liste, optional nur Einträge mit «Textspalte =
  Wert» (Vergleich ohne Gross-/Kleinschreibung und Randleerzeichen), «Auswahl-Spalte = Option»
  (über die ID der Option, Umbenennen ändert nichts) oder «Ja/Nein-Spalte = Ja bzw. Nein» (1.17, L3).
  Fällt die gefilterte Option weg, hängt ``options_changed`` die Bindung mit um (Werte umgehängt)
  oder der Kreis gilt als «Quelle fehlt» (``filter_missing``): kein Abgleich, letzte Mitglieder
  bleiben - nie stilles Leeren.
- ``list_entries``: Gruppenliste - je Eintrag ein Kreis, Name aus der Bezeichnungsspalte,
  Mitglieder aus der Personenspalte. Kreise entstehen mit neuen Einträgen, benennen sich mit ihnen
  um und werden archiviert, wenn ihr Eintrag gelöscht wird (Mitglieder bleiben, nichts wird weiter).

**Materialisiert:** Die Personen der Quelle stehen als abgeleitete Zeilen in ``circle_member``
(``source_id`` gesetzt). Leseregel, Connector, Gruppenwahl der Pendenzen und Anwesenheit lesen weiter
nur ``circle_member``. Ein von Hand gesetzter Eintrag hat Vorrang (eindeutiger Index
``(circle_id, user_id)``). Geführt werden aktive, nicht ausgetretene Personen des Mandanten - auch
ohne Login oder ohne «Sitzungen ansehen» (Entscheid 6: sie wirken beim Lesen nicht, zählen aber für
Anwesenheit und Pendenzen; die Oberfläche markiert sie).

**Sicherheit (Rechteausweitung, Entscheide 3 und 5):**

- Binden, Lösen, Kreis-Sätze anlegen: nur ``reading_circles.manage`` (Routen).
- Gebundene Listen bearbeiten weiter Personen mit ``meetings.edit``, aber nur mit MFA-Nachweis
  (``require_bound_list_proof``); Import auf eine gebundene Liste nur mit ``reading_circles.manage``.
- Eine Listenänderung wirkt sofort (``after_list_change``), vorher prüft ``guard_list_change`` die
  geplante Wirkung: **kein Selbsteintrag** (die handelnde Person käme in einen Kreis) und keine
  **Massenänderung** (mehr als ``MASS_LIMIT`` neue Mitgliedschaften) ohne ``reading_circles.manage``.
- Jeder Abgleich mit Wirkung wird auditiert (``circle.members_synced`` mit + / − als public_ids,
  Quelle und Anlass) und den Kreis-Verwaltenden gemeldet (Postfach, je Kreis gebündelt).
- Gebundene Listen und von einer Quelle benutzte Spalten lassen sich nicht löschen und die Spalten
  nicht im Typ ändern (409; zusätzlich Fremdschlüssel ohne ON DELETE in der Datenbank).
- Nachtabgleich (Job ``circle_source_sync``): rechnet alle Quellen neu und meldet Abweichungen
  (Soll: keine - jede Änderung gleicht schon beim Speichern ab).

Mandantentrennung: Listen, Kreise und Personen werden immer mit ``tenant_id`` aufgelöst; Spalten
(ohne eigene ``tenant_id``) nur innerhalb der mandantengebunden geladenen Liste.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.core.permissions import P, effective_permissions
from app.core.security import CurrentUser
from app.models import Circle, CircleMember, ListColumn, ListDefinition, ListEntry, Participant, TenantRole, TenantRolePermission, UserRole
from app.models.entities import CircleSource
from app.schemas.circle_source import (
    CircleHistoryEntry,
    CircleSourceCircleRef,
    CircleSourcePerson,
    CircleSourcePreview,
    CircleSourcePreviewCircle,
    CircleSourceRead,
    CircleSourceSyncResult,
    ListCircleBinding,
)
from app.services import field_values, list_columns, role_service
from app.services.audit_service import AuditService

_logger = logging.getLogger(__name__)
audit = AuditService()

KIND_COLUMN = "list_column"
KIND_ENTRIES = "list_entries"
# Matrix-Quellen (1.17, Paket L4, services/circle_source_matrix.py)
KIND_MATRIX_ROW = "matrix_row"
KIND_MATRIX_COLUMNS = "matrix_columns"
MATRIX_KINDS = (KIND_MATRIX_ROW, KIND_MATRIX_COLUMNS)
# Ein Kreis ← eine Quelle (nicht Kreis-Satz): lässt sich am Kreis binden, lösen und umstellen
SINGLE_KINDS = (KIND_COLUMN, KIND_MATRIX_ROW)
# Mehr neue Mitgliedschaften aus einer einzigen Listenänderung verlangen das Kreis-Recht
MASS_LIMIT = 10
# Absolute Plausibilitätsgrenze (L1-O1, 1.17): kein einzelner Abgleich über die Listen-/Matrixbindung
# darf einem Kreis mehr als so viele neue Mitglieder auf einmal geben - unabhängig vom Akteur und auch
# für automatische Wege ohne handelnde Person (Import, Nachtabgleich, Word-Import). Ein Lesekreis steuert,
# wer vertrauliche Protokolle liest; eine korrupte, zu grosse oder böswillig gefüllte Liste soll ihn
# nicht in einem Schritt weit aufreissen. MASS_LIMIT (Recht) bleibt die feinere Grenze für Personen ohne
# Kreis-Recht; diese Decke greift zusätzlich darüber. Grosszügig gewählt: echte Lesekreise sind klein.
MAX_ADDED_PER_SYNC = 200
# Personen je Audit-Eintrag (public_ids); darüber nur die Zahl
AUDIT_PEOPLE_LIMIT = 200
NOTIFY_KIND = "circle.members_changed"
NAME_MAX = 120
# Filter: Text (Vergleich ohne Gross-/Kleinschreibung), Auswahl (über die ID der Option) und Ja/Nein (1.17, L3)
FILTER_TYPES = ("text", "choice", "boolean")
SET_LABEL_TYPES = ("text",)

_READ = str(P.MEETINGS_READ)


def _error(status_code: int, code: str, message: str, **params: Any) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    if params:
        detail["params"] = params
    return HTTPException(status_code=status_code, detail=detail)


def _now() -> datetime:
    return datetime.now(UTC)


# ── Laden (immer mandantengebunden) ──────────────────────────────────────────────────────────


def get_definition(db: Session, tenant_id: int, list_id: uuid.UUID, actor: Any = None) -> ListDefinition:
    """Liste des Mandanten; mit ``actor`` nur, wenn die Person ihre Stufe sieht (1.18, P5: eine
    vertrauliche Liste ohne Stufe gilt wie unbekannt - auch für Vorschau und Filter)."""
    from app.services import list_classification

    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == list_id, ListDefinition.tenant_id == tenant_id))
    if definition is None or (actor is not None and not list_classification.can_see(actor, definition)):
        raise _error(status.HTTP_404_NOT_FOUND, "circle_source_list_not_found", "Liste nicht gefunden")
    return definition


def get_source(db: Session, tenant_id: int, source_id: uuid.UUID) -> CircleSource:
    source = db.scalar(select(CircleSource).where(CircleSource.public_id == source_id, CircleSource.tenant_id == tenant_id))
    if source is None:
        raise _error(status.HTTP_404_NOT_FOUND, "circle_source_not_found", "Quelle nicht gefunden")
    return source


def _column(definition: ListDefinition, key: str | None, *, allowed: tuple[str, ...], field_name: str) -> ListColumn | None:
    """Spalte über ihren Key - nur innerhalb der (mandantengebunden geladenen) Liste."""
    if key is None:
        return None
    column = next((c for c in definition.columns if c.key == key), None)
    if column is None:
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_column_unknown", "Spalte gehört nicht zu dieser Liste", field=field_name)
    if column.value_type not in allowed:
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_column_type", "Spaltentyp passt nicht", field=field_name)
    return column


def _column_by_id(definition: ListDefinition | None, column_id: int | None) -> ListColumn | None:
    return list_columns.column_by_id(definition, column_id)


def sources_of_list(db: Session, tenant_id: int, list_definition_id: int) -> list[CircleSource]:
    return list(db.scalars(
        select(CircleSource)
        .where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id == list_definition_id)
        .order_by(CircleSource.id)
    ))


def is_list_bound(db: Session, tenant_id: int, list_definition_id: int) -> bool:
    return db.scalar(
        select(CircleSource.id).where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id == list_definition_id).limit(1)
    ) is not None


# ── Wunschzustand aus den Listeneinträgen ────────────────────────────────────────────────────


@dataclass
class _Entry:
    id: int | None  # None = neuer Eintrag (Vorschau einer geplanten Anlage)
    values: dict[str, Any]


@dataclass
class _Plan:
    """Soll eines Kreises: bestehender Kreis oder (Gruppenliste) einer, der neu entsteht."""

    circle: Circle | None
    entry_id: int | None
    name: str | None
    desired: set[int]
    # Matrix «je Spalte ein Kreis»: Spalten-ID (circle.source_key); restore = archivierter Kreis kehrt zurück
    key: str | None = None
    restore: bool = False


@dataclass
class _Diff:
    circle: Circle | None
    plan: _Plan
    added: set[int] = field(default_factory=set)
    removed: set[int] = field(default_factory=set)
    created: bool = False
    renamed: bool = False
    archived: bool = False
    restored: bool = False
    # Gewünschter Name gehört schon einem anderen Kreis (Zusatz «(2)» nötig)
    collides: bool = False

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed or self.created or self.renamed or self.archived or self.restored)


def _entries(db: Session, list_definition_id: int) -> list[_Entry]:
    rows = db.execute(
        select(ListEntry.id, ListEntry.values_json)
        .where(ListEntry.list_definition_id == list_definition_id)
        .order_by(ListEntry.sort_index, ListEntry.id)
    ).all()
    return [_Entry(row.id, dict(row.values_json or {})) for row in rows]


def _value(entry: _Entry, column: ListColumn) -> dict[str, Any]:
    value = (entry.values or {}).get(column.key)
    return dict(value) if isinstance(value, dict) else {}


def _people_of(entry: _Entry, column: ListColumn) -> list[int]:
    return list_columns.participant_ids_of(_value(entry, column), column.value_type)


@dataclass(frozen=True)
class _Filter:
    """Filter einer Quelle: Spalte plus genau einer von Text, Option (ID) oder Ja/Nein."""

    column: ListColumn | None
    value: str | None = None
    option_id: str | None = None
    flag: bool | None = None

    @property
    def missing(self) -> bool:
        """Auswahl-Filter, dessen Option es in der Spalte nicht mehr gibt («Quelle fehlt»)."""
        if self.column is None or self.option_id is None:
            return False
        return self.option_id not in {option["id"] for option in field_values.options_of(self.column.config_json)}


def _source_filter(definition: ListDefinition | None, source: CircleSource) -> _Filter:
    return _Filter(_column_by_id(definition, source.filter_column_id), source.filter_value, source.filter_option_id, source.filter_bool)


def _matches(entry: _Entry, filter_: _Filter) -> bool:
    column = filter_.column
    if column is None:
        return True
    stored = _value(entry, column)
    if column.value_type == field_values.CHOICE:
        return filter_.option_id is not None and stored.get("option_id") == filter_.option_id
    if column.value_type == field_values.BOOLEAN:
        return filter_.flag is not None and field_values.bool_of(stored) is filter_.flag
    actual = list_columns.text_of(stored, column)
    return filter_.value is not None and actual.casefold() == filter_.value.strip().casefold()


def _validated_filter(
    definition: ListDefinition, filter_column: str | None, value: str | None, option_id: str | None, flag: bool | None,
) -> _Filter:
    """Filter aus einer Anfrage: Spalte der Liste, Filterart passend zum Spaltentyp, Option muss in
    der Spalte existieren (400 sonst - ein Kreis wird nie an eine unbekannte Option gebunden)."""
    column = _column(definition, filter_column, allowed=FILTER_TYPES, field_name="filter_column")
    if column is None:
        return _Filter(None)
    if column.value_type == field_values.CHOICE:
        known = {option["id"] for option in field_values.options_of(column.config_json)}
        if option_id is None or value is not None or flag is not None or option_id not in known:
            raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_filter_option", "Option gehört nicht zu dieser Spalte", field="filter_option_id")
        return _Filter(column, option_id=option_id)
    if column.value_type == field_values.BOOLEAN:
        if flag is None or value is not None or option_id is not None:
            raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_filter_value", "Filterwert passt nicht zur Spalte", field="filter_bool")
        return _Filter(column, flag=flag)
    if value is None or option_id is not None or flag is not None:
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_filter_value", "Filterwert passt nicht zur Spalte", field="filter_value")
    return _Filter(column, value=value)


def _set_filter(source: CircleSource, filter_: _Filter) -> None:
    source.filter_column_id = filter_.column.id if filter_.column is not None else None
    source.filter_value = filter_.value
    source.filter_option_id = filter_.option_id
    source.filter_bool = filter_.flag


def _eligible(db: Session, tenant_id: int, ids: Iterable[int]) -> set[int]:
    """Personen, die ein Kreis führt: eigener Mandant, aktiv, nicht ausgetreten (mit oder ohne Login)."""
    from app.services.todo_fine_service import today

    wanted = {int(pid) for pid in ids}
    if not wanted:
        return set()
    return set(db.scalars(
        select(Participant.id).where(
            Participant.tenant_id == tenant_id, Participant.id.in_(wanted), Participant.is_active.is_(True),
            or_(Participant.left_at.is_(None), Participant.left_at >= today()),
        )
    ))


def _label(db: Session, entry: _Entry, column: ListColumn | None) -> str:
    """Name eines Kreises aus der Bezeichnungsspalte (nur Text: ein Termintitel liesse sich ohne
    Listen-Schutz ändern und benennte so den Kreis um)."""
    if column is None:
        return ""
    return list_columns.text_of(_value(entry, column), column)


def _fallback_name(db: Session, entry: _Entry) -> str:
    """Eintrag ohne Bezeichnung: stabiler Name aus der public_id (nicht aus Position oder
    Listenname - beides ändert sich ohne Listen-Schutz)."""
    public_id = db.scalar(select(ListEntry.public_id).where(ListEntry.id == entry.id)) if entry.id is not None else None
    return f"Eintrag {str(public_id)[-8:]}" if public_id else "Eintrag"


def _source_circles(db: Session, source: CircleSource) -> list[Circle]:
    return list(db.scalars(
        select(Circle).where(Circle.tenant_id == source.tenant_id, Circle.source_id == source.id, Circle.frozen_from_id.is_(None)).order_by(Circle.id)
    ))


def _plans(db: Session, source: CircleSource, definition: ListDefinition, entries: list[_Entry]) -> list[_Plan]:
    person = _column_by_id(definition, source.person_column_id)
    if person is None:
        return []
    circles = _source_circles(db, source)
    if source.kind == KIND_COLUMN:
        filter_ = _source_filter(definition, source)
        if filter_.missing:
            # Gefilterte Option fehlt: kein Abgleich, der Kreis behält seine letzten Mitglieder
            return []
        wanted: set[int] = set()
        for entry in entries:
            if _matches(entry, filter_):
                wanted.update(_people_of(entry, person))
        desired = _eligible(db, source.tenant_id, wanted)
        return [_Plan(circle=circle, entry_id=None, name=None, desired=desired) for circle in circles]
    label = _column_by_id(definition, source.label_column_id)
    by_entry = {circle.source_entry_id: circle for circle in circles if circle.source_entry_id is not None}
    plans: list[_Plan] = []
    for entry in entries:
        name = _label(db, entry, label)[:NAME_MAX].strip() or _fallback_name(db, entry)
        plans.append(_Plan(
            circle=by_entry.get(entry.id) if entry.id is not None else None, entry_id=entry.id, name=name,
            desired=_eligible(db, source.tenant_id, _people_of(entry, person)),
        ))
    return plans


def _manual_users(db: Session, circle_ids: list[int]) -> dict[int, set[int]]:
    result: dict[int, set[int]] = {cid: set() for cid in circle_ids}
    if not circle_ids:
        return result
    for circle_id, user_id in db.execute(
        select(CircleMember.circle_id, CircleMember.user_id).where(
            CircleMember.circle_id.in_(circle_ids), CircleMember.kind == "user", CircleMember.source_id.is_(None)
        )
    ).all():
        result[circle_id].add(user_id)
    return result


def _derived_users(db: Session, source: CircleSource, circle_ids: list[int]) -> dict[int, set[int]]:
    result: dict[int, set[int]] = {cid: set() for cid in circle_ids}
    if not circle_ids:
        return result
    for circle_id, user_id in db.execute(
        select(CircleMember.circle_id, CircleMember.user_id).where(
            CircleMember.tenant_id == source.tenant_id, CircleMember.circle_id.in_(circle_ids), CircleMember.source_id == source.id
        )
    ).all():
        result[circle_id].add(user_id)
    return result


def _diffs(db: Session, source: CircleSource, definition: ListDefinition, entries: list[_Entry], *, for_guard: bool = False) -> list[_Diff]:
    """``for_guard``: Prüfung für Personen ohne Kreis-Recht - zählt gegen die abgeleiteten Zeilen,
    ohne die von Hand gesetzten abzuziehen (sonst verriete die Antwort, wer von Hand Mitglied ist)."""
    live = {entry.id for entry in entries if entry.id is not None}
    return diffs_for_plans(db, source, _plans(db, source, definition, entries), for_guard=for_guard, live_entries=live)


def diffs_for_plans(
    db: Session, source: CircleSource, plans: list[_Plan], *, for_guard: bool = False, live_entries: set[int] | None = None,
    live_keys: set[str] | None = None,
) -> list[_Diff]:
    """Soll (Pläne) gegen die abgeleiteten Zeilen der Kreise; Gruppenliste bzw. «je Spalte ein Kreis»:
    Kreise ohne Eintrag/Spalte werden archiviert (``live_entries`` bzw. ``live_keys``)."""
    existing = [plan.circle.id for plan in plans if plan.circle is not None]
    manual = {cid: set() for cid in existing} if for_guard else _manual_users(db, existing)
    derived = _derived_users(db, source, existing)
    diffs: list[_Diff] = []
    for plan in plans:
        if plan.circle is None:
            name = plan.name or ""
            collides = bool(name) and _unique_name(db, source.tenant_id, name) != name.strip()[:NAME_MAX]
            diffs.append(_Diff(circle=None, plan=plan, added=set(plan.desired), created=True, collides=collides))
            continue
        cid = plan.circle.id
        target = plan.desired - manual[cid]
        renamed = collides = False
        if plan.name is not None and plan.name != plan.circle.name:
            # Gleiche Bezeichnung wie ein anderer Kreis: Name mit Zusatz «(2)», der stabil bleibt
            unique = _unique_name(db, source.tenant_id, plan.name, excluding_id=cid)
            collides = unique != plan.name.strip()[:NAME_MAX] and plan.circle.name != unique
            plan.name = unique
            renamed = plan.name != plan.circle.name
        diffs.append(_Diff(circle=plan.circle, plan=plan, added=target - derived[cid], removed=derived[cid] - target, renamed=renamed,
                           collides=collides, restored=plan.restore and plan.circle.archived_at is not None))
    if source.kind == KIND_ENTRIES and live_entries is not None:
        # Kreise, deren Eintrag fehlt (gelöscht oder - in der Vorschau - gleich gelöscht): archivieren
        for circle in _source_circles(db, source):
            if circle.archived_at is None and (circle.source_entry_id is None or circle.source_entry_id not in live_entries):
                diffs.append(_Diff(circle=circle, plan=_Plan(circle, circle.source_entry_id, None, set()), archived=True))
    elif source.kind == KIND_MATRIX_COLUMNS and live_keys is not None:
        # Spalte fehlt im massgebenden Protokoll: Kreis archivieren (Mitglieder bleiben)
        for circle in _source_circles(db, source):
            if circle.archived_at is None and (circle.source_key is None or circle.source_key not in live_keys):
                diffs.append(_Diff(circle=circle, plan=_Plan(circle, None, None, set(), key=circle.source_key), archived=True))
    return diffs


# ── Schutzregeln ──────────────────────────────────────────────────────────────────────────────


def _enforce_sync_add_limit(diffs: list[_Diff]) -> None:
    """L1-O1 (1.17): absolute Decke je Abgleich. Fügte ein Abgleich einem einzigen Kreis mehr als
    ``MAX_ADDED_PER_SYNC`` neue Mitglieder auf einmal hinzu, wird der ganze Abgleich abgelehnt - egal
    wer ihn auslöst und auch ohne handelnde Person (Import, Nachtabgleich). So kann eine korrupte oder
    böswillig befüllte Liste einen Lesekreis nicht in einem Schritt weit über das übliche Mass öffnen;
    Kreis-Verwaltende binden bzw. teilen die Quelle dann bewusst. Keine Schwächung der
    Mandantentrennung: nur eine zusätzliche Obergrenze innerhalb desselben Mandanten."""
    for diff in diffs:
        if len(diff.added) > MAX_ADDED_PER_SYNC:
            raise _error(
                status.HTTP_409_CONFLICT, "circle_sync_limit",
                "Diese Änderung gäbe einem Lesekreis auf einen Schlag sehr vielen Personen Zugang. "
                "Das lässt hocX zum Schutz vertraulicher Inhalte nicht in einem Schritt zu - bitte die "
                "Liste prüfen oder die Bindung in der Kreis-Verwaltung bewusst in Schritten vornehmen.",
                limit=MAX_ADDED_PER_SYNC,
            )


def _check_actor(diffs: list[_Diff], actor: CurrentUser | None) -> None:
    """Kein Selbsteintrag und keine Massenänderung ohne Kreis-Recht (Entscheid 3)."""
    if actor is None or actor.can(P.READING_CIRCLES_MANAGE):
        return
    if any(actor.user_id in diff.added for diff in diffs):
        raise _error(
            status.HTTP_403_FORBIDDEN, "circle_self_enrollment",
            "Diese Änderung brächte dich selbst in einen Lesekreis. Das darf nur, wer Kreise verwaltet.",
        )
    added = sum(len(diff.added) for diff in diffs)
    if added > MASS_LIMIT:
        raise _error(
            status.HTTP_403_FORBIDDEN, "circle_mass_change",
            "Diese Änderung gäbe vielen Personen Zugang zu einem Lesekreis. Das darf nur, wer Kreise verwaltet.",
            limit=MASS_LIMIT,
        )
    # Gruppenliste: ein Eintrag darf nicht den Namen eines anderen Kreises annehmen (sonst trüge der
    # eigene Kreis z. B. den Namen «Vorstand» und würde dafür gewählt)
    if any(diff.collides for diff in diffs):
        raise _error(
            status.HTTP_403_FORBIDDEN, "circle_name_collision",
            "Ein anderer Lesekreis heisst schon so. Einen anderen Namen wählen oder die Kreis-Verwaltung fragen.",
        )


def require_bound_list_proof(db: Session, actor: CurrentUser, definition: ListDefinition) -> None:
    """Schreiben an einer gebundenen Liste: Sitzung mit zweitem Faktor und frische Bestätigung
    (Step-up wie bei Rollen/Rechten - die Liste bestimmt, wer Protokolle lesen darf). Nicht
    gebundene Listen bleiben wie bisher."""
    if not is_list_bound(db, definition.tenant_id, definition.id):
        return
    from app.auth_security.step_up import ADMIN, require_recent_auth

    if not actor.mfa_verified:
        raise _error(
            status.HTTP_403_FORBIDDEN, "list_bound_mfa_required",
            "Diese Liste steuert Lesekreise: Ändern nur in einer Sitzung mit zweitem Faktor.",
        )
    require_recent_auth(actor, kind=ADMIN, action="list.bound_change")


def guard_list_change(
    db: Session, actor: CurrentUser | None, definition: ListDefinition, *, entry_id: int | None = None,
    new_values: dict[str, Any] | None = None, delete: bool = False,
) -> None:
    """Prüft VOR dem Speichern die Wirkung einer Eintragsänderung auf alle gebundenen Kreise:
    ``entry_id`` None + ``new_values`` = neuer Eintrag, mit ``entry_id`` = geänderter, ``delete`` =
    gelöschter Eintrag. Wirft 403 bei Selbsteintrag oder Massenänderung ohne Kreis-Recht."""
    sources = sources_of_list(db, definition.tenant_id, definition.id)
    if not sources or actor is None or actor.can(P.READING_CIRCLES_MANAGE):
        return
    # Ohne Eintrag (entry_id None, new_values None): Stand der laufenden Transaktion prüfen
    entries = _entries(db, definition.id)
    if delete:
        entries = [entry for entry in entries if entry.id != entry_id]
    elif entry_id is None and new_values is not None:
        entries.append(_Entry(None, dict(new_values)))
    elif entry_id is None:
        pass
    else:
        entries = [_Entry(entry.id, dict(new_values or {})) if entry.id == entry_id else entry for entry in entries]
    diffs = [diff for source in sources for diff in _diffs(db, source, definition, entries, for_guard=True)]
    _check_actor(diffs, actor)


def options_changed(
    db: Session, actor: CurrentUser | None, definition: ListDefinition, column: ListColumn, *, removed: set[str],
    moves: dict[str, str | None], new_config: dict[str, Any] | None = None,
) -> None:
    """Auswahl-Spalte verliert Optionen (Spalten-Dialog, Entscheid F6): Kreis-Filter auf diese
    Optionen nachführen, BEVOR die Spalte gespeichert wird (ohne Commit).

    - Werte auf eine andere Option umgehängt: die Bindung zieht mit (``circle.source_filter_moved``).
    - Werte geleert oder Option unbenutzt: die Bindung bleibt auf der weggefallenen Option stehen, der
      Kreis gilt als «Quelle fehlt» (``filter_missing``) - kein Abgleich, letzte Mitglieder bleiben,
      bis Kreis-Verwaltende neu binden (``circle.source_filter_missing``). Nie stilles Leeren.

    Danach prüft ``guard_list_change`` die Wirkung (umgehängte Werte können Kreise erweitern): ohne
    ``reading_circles.manage`` kein Selbsteintrag und keine Massenänderung (403)."""
    if not removed:
        return
    sources = list(db.scalars(
        select(CircleSource).where(
            CircleSource.tenant_id == definition.tenant_id, CircleSource.list_definition_id == definition.id,
            CircleSource.filter_column_id == column.id, CircleSource.filter_option_id.in_(sorted(removed)),
        ).with_for_update()
    ))
    for source in sources:
        previous_option = source.filter_option_id
        target = moves.get(previous_option) if previous_option else None
        if target:
            source.filter_option_id = target
        source.updated_at = _now()
        action = "circle.source_filter_moved" if target else "circle.source_filter_missing"
        for circle in db.scalars(select(Circle).where(Circle.tenant_id == source.tenant_id, Circle.source_id == source.id)):
            audit.log(db, action=action, actor=actor, tenant_id=source.tenant_id, entity_type="circle", entity_id=circle.id, commit=False,
                      details={"source": str(source.public_id), "column": column.key, "option": previous_option, "target": target})
    db.flush()
    # Auch ohne betroffene Bindung: umgehängte Werte können einen Kreis auf der Ziel-Option erweitern.
    # Geprüft gegen die NEUEN Optionen (Security-Review L3): sonst gälte eine im selben Aufruf neu
    # angelegte Ziel-Option als «fehlt», der Schutz sähe keine Wirkung und der Abgleich danach
    # erweiterte den Kreis ungeprüft.
    saved = column.config_json
    if new_config is not None:
        column.config_json = new_config
    try:
        guard_list_change(db, actor, definition)
    finally:
        column.config_json = saved


def ensure_column_unbound(db: Session, definition: ListDefinition, column: ListColumn) -> None:
    """Spalte löschen oder Typ ändern: nicht, solange eine Kreis-Quelle sie benutzt (409)."""
    used = db.scalar(
        select(CircleSource.id).where(
            CircleSource.tenant_id == definition.tenant_id, CircleSource.list_definition_id == definition.id,
            or_(CircleSource.person_column_id == column.id, CircleSource.label_column_id == column.id, CircleSource.filter_column_id == column.id),
        ).limit(1)
    )
    if used is not None:
        raise _error(
            status.HTTP_409_CONFLICT, "list_column_bound_to_circle",
            "Diese Spalte bestimmt Mitglieder eines Lesekreises. Zuerst die Bindung in der Kreis-Verwaltung lösen.",
        )


def ensure_list_unbound(db: Session, definition: ListDefinition) -> None:
    if is_list_bound(db, definition.tenant_id, definition.id):
        raise _error(
            status.HTTP_409_CONFLICT, "list_bound_to_circle",
            "Diese Liste bestimmt Mitglieder von Lesekreisen. Zuerst die Bindung in der Kreis-Verwaltung lösen.",
        )


# ── Abgleich (schreibt) ───────────────────────────────────────────────────────────────────────


def _unique_name(db: Session, tenant_id: int, base: str, *, excluding_id: int | None = None) -> str:
    base = base.strip()[:NAME_MAX] or "Kreis"
    candidate, number = base, 1
    while True:
        # Eingefrorene Kopien (L2) tragen den Namen ihres Ursprungs und zählen nicht (uq_circle_tenant_name, 1210)
        statement = select(Circle.id).where(
            Circle.tenant_id == tenant_id, Circle.frozen_from_id.is_(None), func.lower(func.btrim(Circle.name)) == candidate.strip().lower()
        )
        if excluding_id is not None:
            statement = statement.where(Circle.id != excluding_id)
        if db.scalar(statement.limit(1)) is None:
            return candidate
        number += 1
        suffix = f" ({number})"
        candidate = base[: NAME_MAX - len(suffix)] + suffix


def _public_ids(db: Session, tenant_id: int, ids: Iterable[int]) -> list[str]:
    wanted = sorted(set(ids))
    if not wanted:
        return []
    mapping = dict(db.execute(
        select(Participant.id, Participant.public_id).where(Participant.tenant_id == tenant_id, Participant.id.in_(wanted[:AUDIT_PEOPLE_LIMIT]))
    ).all())
    return [str(mapping[pid]) for pid in wanted[:AUDIT_PEOPLE_LIMIT] if pid in mapping]


def _write(db: Session, source: CircleSource, diff: _Diff, actor: CurrentUser | None) -> Circle:
    tenant_id = source.tenant_id
    circle = diff.circle
    if circle is None:
        circle = Circle(
            tenant_id=tenant_id, name=_unique_name(db, tenant_id, diff.plan.name or "Kreis"), source_id=source.id,
            source_entry_id=diff.plan.entry_id, source_key=diff.plan.key, created_by=actor.user_id if actor else None,
        )
        db.add(circle)
        db.flush()
        diff.circle = circle
    if diff.renamed and diff.plan.name:
        circle.name = _unique_name(db, tenant_id, diff.plan.name, excluding_id=circle.id)
    if diff.archived:
        circle.archived_at = _now()
    elif diff.restored:
        circle.archived_at = None
    if diff.removed:
        db.query(CircleMember).filter(
            CircleMember.tenant_id == tenant_id, CircleMember.circle_id == circle.id, CircleMember.source_id == source.id,
            CircleMember.user_id.in_(sorted(diff.removed)),
        ).delete(synchronize_session=False)
    for user_id in sorted(diff.added):
        db.add(CircleMember(tenant_id=tenant_id, circle_id=circle.id, kind="user", user_id=user_id, source_id=source.id))
    if diff.changed:
        circle.updated_at = _now()
    db.flush()
    return circle


def _audit_diff(
    db: Session, source: CircleSource, diff: _Diff, actor: CurrentUser | None, reason: str, *, actor_user_id: int | None = None,
    protocol_public_id: str | None = None,
) -> None:
    details: dict[str, Any] = {
        "source": str(source.public_id), "list": source.list_definition_id, "reason": reason, "kind": source.kind,
        "added": _public_ids(db, source.tenant_id, diff.added), "removed": _public_ids(db, source.tenant_id, diff.removed),
        "added_count": len(diff.added), "removed_count": len(diff.removed),
    }
    if protocol_public_id is not None:
        details["protocol"] = protocol_public_id
    for flag in ("created", "renamed", "archived", "restored"):
        if getattr(diff, flag):
            details[flag] = True
    audit.log(
        db, action="circle.members_synced", actor=actor, actor_user_id=actor_user_id if actor is None else None, tenant_id=source.tenant_id,
        entity_type="circle", entity_id=diff.circle.id if diff.circle else None, details=details, commit=False,
    )


def circle_managers(db: Session, tenant_id: int) -> list[int]:
    """Aktive Konten mit Login und ``reading_circles.manage`` (über alle Rollen, admin = alles)."""
    from app.services.todo_fine_service import today

    rows = db.execute(
        select(UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, (TenantRole.id == UserRole.role_id) & (TenantRole.tenant_id == UserRole.tenant_id))
        .join(Participant, (Participant.id == UserRole.user_id) & (Participant.tenant_id == UserRole.tenant_id))
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(
            UserRole.tenant_id == tenant_id, Participant.is_active.is_(True), Participant.login_enabled.is_(True),
            or_(UserRole.expires_at.is_(None), UserRole.expires_at > func.now()),  # befristete Zuweisung (1.18)
            or_(Participant.left_at.is_(None), Participant.left_at >= today()),
        )
    ).all()
    keys: dict[int, list[str]] = {}
    systems: dict[int, list[str | None]] = {}
    for user_id, system_key, permission_key in rows:
        keys.setdefault(user_id, [])
        systems.setdefault(user_id, []).append(system_key)
        if permission_key is not None:
            keys[user_id].append(permission_key)
    return [uid for uid, perms in sorted(keys.items()) if P.READING_CIRCLES_MANAGE in effective_permissions(perms, systems[uid])]


def _notify(db: Session, tenant_id: int, diff: _Diff, actor: CurrentUser | None, *, actor_user_id: int | None = None,
            kind: str = NOTIFY_KIND) -> None:
    """Meldung an die Kreis-Verwaltenden (nur in der App, je Kreis gebündelt), ohne die handelnde
    Person. Ein Fehler hier verhindert den Abgleich nie (inbox.add hat einen Savepoint)."""
    from app.notifications import publish

    actor_id = actor.user_id if actor is not None else actor_user_id
    recipients = [uid for uid in circle_managers(db, tenant_id) if actor_id is None or uid != actor_id]
    if not recipients or diff.circle is None:
        return
    publish(
        db, kind=kind, tenant_id=tenant_id, recipient_ids=recipients, subject_id=diff.circle.id,
        payload={"circle_id": str(diff.circle.public_id), "added": len(diff.added), "removed": len(diff.removed), "renamed": int(diff.renamed)},
    )


def apply_source(
    db: Session, source: CircleSource, *, actor: CurrentUser | None, reason: str, audit_changes: bool = True, notify: bool = True,
) -> list[_Diff]:
    """Gleicht die Kreise einer Quelle mit der Liste ab (ohne Commit). Sperrt die Quelle, damit
    zwei gleichzeitige Abgleiche nicht dieselben Zeilen anlegen. Quelle ohne Liste: nichts.
    Matrix-Quelle: Stand des massgebenden Protokolls (``source_protocol_id``, L4)."""
    if source.kind in MATRIX_KINDS:
        from app.services import circle_source_matrix

        return circle_source_matrix.apply_current(db, source, actor=actor, reason=reason, audit_changes=audit_changes, notify=notify)
    db.execute(select(CircleSource.id).where(CircleSource.id == source.id).with_for_update())
    if source.list_definition_id is None:
        return []
    definition = db.scalar(
        select(ListDefinition).where(ListDefinition.id == source.list_definition_id, ListDefinition.tenant_id == source.tenant_id)
    )
    if definition is None:
        return []
    diffs = _diffs(db, source, definition, _entries(db, definition.id))
    return write_diffs(db, source, diffs, actor=actor, reason=reason, audit_changes=audit_changes, notify=notify)


def write_diffs(
    db: Session, source: CircleSource, diffs: list[_Diff], *, actor: CurrentUser | None, reason: str, audit_changes: bool = True,
    notify: bool = True, actor_user_id: int | None = None, protocol_public_id: str | None = None,
) -> list[_Diff]:
    """Geänderte Kreise schreiben, auditieren und melden (ohne Commit)."""
    changed = [diff for diff in diffs if diff.changed]
    _enforce_sync_add_limit(changed)
    for diff in changed:
        _write(db, source, diff, actor)
        if audit_changes:
            _audit_diff(db, source, diff, actor, reason, actor_user_id=actor_user_id, protocol_public_id=protocol_public_id)
        if notify and (diff.added or diff.removed or diff.renamed or diff.created):
            _notify(db, source.tenant_id, diff, actor, actor_user_id=actor_user_id)
    source.last_synced_at = _now()
    db.flush()
    return changed


def _summary(diffs: list[_Diff], circles: int) -> CircleSourceSyncResult:
    return CircleSourceSyncResult(
        circles=circles, added=sum(len(d.added) for d in diffs), removed=sum(len(d.removed) for d in diffs),
        created=sum(1 for d in diffs if d.created), archived=sum(1 for d in diffs if d.archived),
    )


def after_list_change(db: Session, actor: CurrentUser | None, definition: ListDefinition, *, reason: str) -> None:
    """Nach einer gespeicherten Listenänderung alle gebundenen Kreise nachführen und committen.
    Die Wirkung wurde vorher geprüft (guard_list_change); ein unerwarteter Fehler hier landet im
    Fehlerprotokoll, der Nachtabgleich holt nach.

    Im selben Schritt das Zuweisungs-Journal der Profil-Listen (1.17, P3, Entscheid R1; eigener
    Savepoint, eigener Fehlerweg)."""
    from app.services import list_profile_service

    list_profile_service.after_list_change(db, definition)
    sources = sources_of_list(db, definition.tenant_id, definition.id)
    if not sources:
        return
    try:
        for source in sources:
            apply_source(db, source, actor=actor, reason=reason)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - Liste ist gespeichert; Fehler sichtbar machen, Job gleicht nach
        db.rollback()
        from app.core.error_log import record_system_error

        record_system_error(db, exc=exc, tenant_id=definition.tenant_id)


def _audit_held(db: Session, source: CircleSource, diff: _Diff, reason: str) -> None:
    audit.log(
        db, action="circle.sync_held", tenant_id=source.tenant_id, entity_type="circle",
        entity_id=diff.circle.id if diff.circle is not None else None,
        details={"source": source.id, "list": source.list_definition_id, "reason": reason, "added": len(diff.added), "held": True},
        commit=False,
    )


def _recently_held(db: Session, tenant_id: int, circle_id: int) -> bool:
    """Wurde dieser Kreis in den letzten ~20 h schon als zurückgehalten gemeldet? (gegen
    Benachrichtigungs-Flut, wenn ein über der Grenze liegender Kreis Abgleich für Abgleich hält)."""
    from sqlalchemy import text as _sql

    return db.scalar(
        _sql(
            "SELECT 1 FROM audit_log WHERE tenant_id = :t AND action = 'circle.sync_held'"
            " AND entity_type = 'circle' AND entity_id = :c AND created_at > now() - interval '20 hours' LIMIT 1"
        ),
        {"t": tenant_id, "c": circle_id},
    ) is not None


def _notify_held(db: Session, tenant_id: int, diff: _Diff) -> None:
    from app.notifications import publish

    if diff.circle is None:
        return
    recipients = circle_managers(db, tenant_id)
    if not recipients:
        return
    publish(
        db, kind="circle.sync_held", tenant_id=tenant_id, recipient_ids=recipients, subject_id=diff.circle.id,
        payload={"circle_id": str(diff.circle.public_id), "added": len(diff.added)},
    )


def sync_bound_list_held(db: Session, definition: ListDefinition, *, actor: CurrentUser | None = None, reason: str) -> int:
    """P6 (Rollen → Funktion): gebundene Kreise einer Liste aus dem hitobito-Abgleich nachführen.
    Bringt ein einzelner Lauf ohne Kreis-Recht mehr als ``MASS_LIMIT`` neue Mitglieder in einen Kreis,
    wird dieser Kreis **zurückgehalten** (Audit ``circle.sync_held``, Meldung an die Kreis-Verwaltung)
    statt angewendet; die übrigen Kreise laufen normal. Gleicht eine kreisberechtigte Person selbst ab
    (``actor`` mit ``reading_circles.manage``), wird übernommen – das ist zugleich die Übernahme eines
    zurückgehaltenen Abgleichs (Muster #438). Gibt die Zahl zurückgehaltener Kreise zurück. Ohne Commit."""
    sources = sources_of_list(db, definition.tenant_id, definition.id)
    if not sources:
        return 0
    has_right = actor is not None and actor.can(P.READING_CIRCLES_MANAGE)
    held = 0
    for source in sources:
        if source.kind in MATRIX_KINDS or source.list_definition_id is None:
            continue
        db.execute(select(CircleSource.id).where(CircleSource.id == source.id).with_for_update())
        diffs = _diffs(db, source, definition, _entries(db, definition.id))
        over_limit = [diff for diff in diffs if diff.changed and len(diff.added) > MASS_LIMIT]
        if over_limit and not has_right:
            held_ids = {id(diff) for diff in over_limit}
            for diff in over_limit:
                # Nur beim Eintritt in den gehaltenen Zustand melden/auditieren, nicht bei jedem Lauf.
                if diff.circle is not None and not _recently_held(db, source.tenant_id, diff.circle.id):
                    _audit_held(db, source, diff, reason)
                    _notify_held(db, source.tenant_id, diff)
            write_diffs(db, source, [diff for diff in diffs if id(diff) not in held_ids], actor=actor, reason=reason)
            held += len(over_limit)
        else:
            write_diffs(db, source, diffs, actor=actor, reason=reason)
    return held


def archive_entry_circles(db: Session, actor: CurrentUser | None, entry: ListEntry, definition: ListDefinition) -> None:
    """Vor dem Löschen eines Eintrags einer Gruppenliste: seine Kreise archivieren (Mitglieder
    bleiben; der Fremdschlüssel setzt danach source_entry_id auf NULL). Ohne Commit."""
    circles = list(db.scalars(
        select(Circle).where(Circle.tenant_id == definition.tenant_id, Circle.source_entry_id == entry.id, Circle.archived_at.is_(None))
    ))
    for circle in circles:
        circle.archived_at = _now()
        circle.updated_at = _now()
        audit.log(db, action="circle.members_synced", actor=actor, tenant_id=definition.tenant_id, entity_type="circle", entity_id=circle.id,
                  details={"source": None, "list": definition.id, "reason": "entry_deleted", "archived": True, "added": [], "removed": []},
                  commit=False)
    db.flush()


def desired_users(db: Session, circle: Circle) -> set[int]:
    """Personen, die die Quelle dem Kreis heute gibt - ohne den Vorrang von Hand gesetzter Einträge
    (Paket L2: wer beim Abschluss aus der Liste kommt, gehört fest zum eingefrorenen Stand, auch wenn
    er zusätzlich von Hand eingetragen ist). Ohne Quelle oder ohne Liste: leer."""
    if circle.source_id is None:
        return set()
    source = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id))
    if source is not None and source.kind in MATRIX_KINDS:
        from app.services import circle_source_matrix

        return circle_source_matrix.desired_users(db, source, circle)
    if source is None or source.list_definition_id is None:
        return set()
    definition = db.scalar(
        select(ListDefinition).where(ListDefinition.id == source.list_definition_id, ListDefinition.tenant_id == source.tenant_id)
    )
    if definition is None:
        return set()
    for plan in _plans(db, source, definition, _entries(db, definition.id)):
        if plan.circle is not None and plan.circle.id == circle.id:
            return set(plan.desired)
    return set()


def sync_circle(db: Session, circle: Circle, *, actor: CurrentUser | None, reason: str) -> None:
    """Nach dem Ersetzen der von Hand gesetzten Mitglieder: abgeleitete Zeilen der Quelle neu (ohne Commit)."""
    if circle.source_id is None:
        return
    source = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id))
    if source is not None:
        apply_source(db, source, actor=actor, reason=reason)


# ── Binden / Lösen (nur reading_circles.manage, Routen) ──────────────────────────────────────


def bind_column(
    db: Session, actor: CurrentUser, circle: Circle, *, list_id: uuid.UUID, person_column: str, filter_column: str | None, filter_value: str | None,
    filter_option_id: str | None = None, filter_bool: bool | None = None,
) -> Circle:
    """Ein Kreis ← Personenspalte (neu binden oder Bindung ändern)."""
    _ensure_bindable(circle)
    definition = get_definition(db, actor.current_tenant_id, list_id, actor)
    person = _column(definition, person_column, allowed=list_columns.PARTICIPANT_TYPES, field_name="person_column")
    filter_ = _validated_filter(definition, filter_column, filter_value, filter_option_id, filter_bool)
    filter_col = filter_.column
    previous: CircleSource | None = None
    if circle.source_id is not None:
        previous = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id))
        if previous is not None and previous.kind not in SINGLE_KINDS:
            raise _error(status.HTTP_409_CONFLICT, "circle_source_is_set", "Der Kreis gehört zu einer Gruppenliste.")
    if previous is not None:
        source = previous
        changed_list = source.list_definition_id != definition.id or source.kind != KIND_COLUMN
        if source.kind != KIND_COLUMN:
            # Matrix-Zeile → Liste: Matrix-Felder leeren (ck_circle_source_columns)
            clear_matrix_fields(source)
        source.kind = KIND_COLUMN
        source.list_definition_id = definition.id
        source.person_column_id = person.id
        _set_filter(source, filter_)
        source.updated_at = _now()
        if changed_list:
            # Andere Liste: abgeleitete Zeilen der alten Bindung neu aufbauen
            db.query(CircleMember).filter(CircleMember.source_id == source.id, CircleMember.tenant_id == source.tenant_id).delete(synchronize_session=False)
    else:
        source = CircleSource(
            tenant_id=circle.tenant_id, kind=KIND_COLUMN, list_definition_id=definition.id, person_column_id=person.id, created_by=actor.user_id,
        )
        _set_filter(source, filter_)
        db.add(source)
        db.flush()
        circle.source_id = source.id
    db.flush()
    audit.log(db, action="circle.source_bound", actor=actor, entity_type="circle", entity_id=circle.id, commit=False, details={
        "source": str(source.public_id), "kind": KIND_COLUMN, "list": definition.id, "person_column": person.key,
        "filter": bool(filter_col), "filter_type": filter_col.value_type if filter_col else None, "changed": previous is not None,
    })
    apply_source(db, source, actor=actor, reason="bound")
    circle.updated_at = _now()
    db.commit()
    return circle


def clear_matrix_fields(source: CircleSource) -> None:
    source.template_element_id = None
    source.matrix_block_key = None
    source.matrix_row_id = None
    source.matrix_column_id = None
    source.source_protocol_id = None
    source.pending_protocol_id = None


def clear_list_fields(source: CircleSource) -> None:
    source.list_definition_id = None
    source.person_column_id = None
    source.label_column_id = None
    source.filter_column_id = None
    source.filter_value = None
    source.filter_option_id = None
    source.filter_bool = None


def _ensure_bindable(circle: Circle) -> None:
    if circle.frozen_from_id is not None:
        raise _error(status.HTTP_409_CONFLICT, "circle_frozen", "Eingefrorene Kreise lassen sich nicht binden.")
    if circle.archived_at is not None:
        raise _error(status.HTTP_409_CONFLICT, "circle_archived", "Archivierte Kreise lassen sich nicht binden.")


def _release(db: Session, actor: CurrentUser | None, source: CircleSource, *, keep_members: bool) -> None:
    """Quelle entfernen. ``keep_members``: abgeleitete Personen bleiben als von Hand gesetzte
    Mitglieder, sonst fallen sie weg (der Kreis wird enger, nie weiter)."""
    circles = list(db.scalars(select(Circle).where(Circle.tenant_id == source.tenant_id, Circle.source_id == source.id)))
    if keep_members:
        db.query(CircleMember).filter(CircleMember.source_id == source.id, CircleMember.tenant_id == source.tenant_id).update(
            {CircleMember.source_id: None}, synchronize_session=False
        )
    for circle in circles:
        circle.source_entry_id = None
        circle.source_key = None
        circle.source_id = None
        circle.updated_at = _now()
        audit.log(db, action="circle.source_released", actor=actor, tenant_id=source.tenant_id, entity_type="circle", entity_id=circle.id, commit=False,
                  details={"source": str(source.public_id), "kind": source.kind, "keep_members": keep_members})
    db.flush()
    db.delete(source)  # abgeleitete Zeilen fallen per Fremdschlüssel (ON DELETE CASCADE) weg
    db.flush()
    if keep_members:
        # Behaltene Personen sind jetzt von Hand gesetzt - lebend auch in eingefrorenen Ständen (L2)
        from app.services import circle_freeze

        for circle in circles:
            circle_freeze.mirror_live_members(db, circle)


def unbind(db: Session, actor: CurrentUser, circle: Circle, *, keep_members: bool) -> Circle:
    if circle.source_id is None:
        return circle
    source = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id))
    if source is None:
        return circle
    if source.kind not in SINGLE_KINDS:
        raise _error(status.HTTP_409_CONFLICT, "circle_source_is_set", "Der Kreis gehört zu einer Gruppenliste; die Bindung wird dort gelöst.")
    _release(db, actor, source, keep_members=keep_members)
    db.commit()
    db.refresh(circle)
    return circle


def create_set(db: Session, actor: CurrentUser, *, list_id: uuid.UUID, label_column: str, person_column: str) -> CircleSource:
    """Je Eintrag einer Gruppenliste ein Kreis."""
    from app.services import list_classification

    definition = get_definition(db, actor.current_tenant_id, list_id, actor)
    # Kreisnamen kämen aus der Bezeichnung: vertrauliche Liste gesperrt (1.18, P5)
    list_classification.ensure_usable_as_source(definition, "circle_entries", db)
    label = _column(definition, label_column, allowed=SET_LABEL_TYPES, field_name="label_column")
    person = _column(definition, person_column, allowed=list_columns.PARTICIPANT_TYPES, field_name="person_column")
    source = CircleSource(
        tenant_id=definition.tenant_id, kind=KIND_ENTRIES, list_definition_id=definition.id, person_column_id=person.id,
        label_column_id=label.id, created_by=actor.user_id,
    )
    db.add(source)
    db.flush()
    audit.log(db, action="circle.source_bound", actor=actor, entity_type="circle_source", entity_id=source.id, commit=False, details={
        "source": str(source.public_id), "kind": KIND_ENTRIES, "list": definition.id, "person_column": person.key, "label_column": label.key,
    })
    apply_source(db, source, actor=actor, reason="bound")
    db.commit()
    return source


def delete_set(db: Session, actor: CurrentUser, source: CircleSource, *, keep_members: bool) -> None:
    """Kreis-Satz lösen: die Kreise bleiben als gewöhnliche Kreise bestehen."""
    _release(db, actor, source, keep_members=keep_members)
    db.commit()


def resync(db: Session, actor: CurrentUser, source: CircleSource) -> CircleSourceSyncResult:
    diffs = apply_source(db, source, actor=actor, reason="manual")
    count = len(_source_circles(db, source))
    db.commit()
    return _summary(diffs, count)


# ── Lesen ─────────────────────────────────────────────────────────────────────────────────────


def _read_permissions(db: Session, ids: set[int]) -> dict[int, bool]:
    """Person -> hat «Sitzungen ansehen» (über alle Rollen)."""
    if not ids:
        return {}
    user_roles = role_service.roles_by_user(db, ids)
    perms = role_service.role_permissions(db, {r.id for rs in user_roles.values() for r in rs})
    result: dict[int, bool] = {}
    for pid in ids:
        roles = user_roles.get(pid, [])
        keys = [key for role in roles for key in perms.get(role.id, frozenset())]
        result[pid] = _READ in effective_permissions(keys, [role.system_key for role in roles])
    return result


def people(db: Session, tenant_id: int, ids: Iterable[int]) -> dict[int, CircleSourcePerson]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = db.scalars(select(Participant).where(Participant.tenant_id == tenant_id, Participant.id.in_(wanted)))
    reads = _read_permissions(db, wanted)
    return {
        row.id: CircleSourcePerson(id=row.public_id, display_name=row.display_name, lacks_read=not reads.get(row.id, False),
                                   lacks_login=not row.login_enabled)
        for row in rows
    }


def list_editor_count(db: Session, tenant_id: int) -> int:
    """Wer gebundene Listen bearbeiten kann (meetings.edit, aktiv, mit Login) - Warnzeile im Dialog."""
    from app.services.todo_fine_service import today

    rows = db.execute(
        select(UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, (TenantRole.id == UserRole.role_id) & (TenantRole.tenant_id == UserRole.tenant_id))
        .join(Participant, (Participant.id == UserRole.user_id) & (Participant.tenant_id == UserRole.tenant_id))
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(UserRole.tenant_id == tenant_id, Participant.is_active.is_(True), Participant.login_enabled.is_(True),
               or_(UserRole.expires_at.is_(None), UserRole.expires_at > func.now()),  # befristete Zuweisung (1.18)
               or_(Participant.left_at.is_(None), Participant.left_at >= today()))
    ).all()
    keys: dict[int, list[str]] = {}
    systems: dict[int, list[str | None]] = {}
    for user_id, system_key, permission_key in rows:
        keys.setdefault(user_id, [])
        systems.setdefault(user_id, []).append(system_key)
        if permission_key is not None:
            keys[user_id].append(permission_key)
    return sum(1 for uid, perms in keys.items() if P.MEETINGS_EDIT in effective_permissions(perms, systems[uid]))


def preview(
    db: Session, tenant_id: int, *, kind: str, list_id: uuid.UUID, person_column: str, label_column: str | None,
    filter_column: str | None, filter_value: str | None, circle: Circle | None,
    filter_option_id: str | None = None, filter_bool: bool | None = None, actor: Any = None,
) -> CircleSourcePreview:
    """Was eine Bindung heute ergäbe - schreibt nichts."""
    from app.services import list_classification

    definition = get_definition(db, tenant_id, list_id, actor)
    if kind != KIND_COLUMN:
        list_classification.ensure_usable_as_source(definition, "circle_entries")
    person = _column(definition, person_column, allowed=list_columns.PARTICIPANT_TYPES, field_name="person_column")
    entries = _entries(db, definition.id)
    plans: list[tuple[str, int | None, set[int]]] = []
    if kind == KIND_COLUMN:
        filter_ = _validated_filter(definition, filter_column, filter_value, filter_option_id, filter_bool)
        wanted: set[int] = set()
        for entry in entries:
            if _matches(entry, filter_):
                wanted.update(_people_of(entry, person))
        plans.append((circle.name if circle else "", None, _eligible(db, tenant_id, wanted)))
    else:
        label = _column(definition, label_column, allowed=SET_LABEL_TYPES, field_name="label_column")
        for entry in entries:
            name = _label(db, entry, label)[:NAME_MAX].strip() or _fallback_name(db, entry)
            plans.append((name, entry.id, _eligible(db, tenant_id, _people_of(entry, person))))
    everyone = set().union(*(plan[2] for plan in plans)) if plans else set()
    info = people(db, tenant_id, everyone)
    entry_public = dict(db.execute(select(ListEntry.id, ListEntry.public_id).where(ListEntry.list_definition_id == definition.id)).all())
    existing = {
        row.source_entry_id: row.public_id
        for row in db.execute(
            select(Circle.source_entry_id, Circle.public_id).join(CircleSource, CircleSource.id == Circle.source_id)
            .where(Circle.tenant_id == tenant_id, CircleSource.list_definition_id == definition.id, Circle.source_entry_id.is_not(None))
        ).all()
    }
    circles = [
        CircleSourcePreviewCircle(
            name=name, entry_id=entry_public.get(entry_id) if entry_id else None,
            existing_circle_id=existing.get(entry_id) if entry_id else (circle.public_id if circle else None),
            people=sorted((info[pid] for pid in ids if pid in info), key=lambda person_: person_.display_name.lower()),
        )
        for name, entry_id, ids in plans
    ]
    persons = [info[pid] for pid in everyone if pid in info]
    return CircleSourcePreview(
        circles=circles, people_count=len(persons), lacks_read_count=sum(1 for p in persons if p.lacks_read),
        lacks_login_count=sum(1 for p in persons if p.lacks_login), list_editor_count=list_editor_count(db, tenant_id),
    )


def _column_key(definition: ListDefinition | None, column_id: int | None) -> str | None:
    column = _column_by_id(definition, column_id)
    return column.key if column else None


def read_sources(db: Session, tenant_id: int, sources: list[CircleSource] | None = None, viewer: Any = None) -> list[CircleSourceRead]:
    """``viewer``: Name einer vertraulichen Liste nur, wenn die Person ihre Stufe sieht (1.18, P5)."""
    if sources is None:
        sources = list(db.scalars(select(CircleSource).where(CircleSource.tenant_id == tenant_id).order_by(CircleSource.id)))
    if not sources:
        return []
    list_ids = {s.list_definition_id for s in sources if s.list_definition_id is not None}
    definitions = {
        d.id: d for d in db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.id.in_(list_ids)))
    } if list_ids else {}
    circles = list(db.scalars(
        select(Circle).where(Circle.tenant_id == tenant_id, Circle.source_id.in_([s.id for s in sources]), Circle.frozen_from_id.is_(None))
        .order_by(func.lower(Circle.name), Circle.id)
    ))
    entry_ids = {c.source_entry_id for c in circles if c.source_entry_id is not None}
    entry_public = dict(db.execute(select(ListEntry.id, ListEntry.public_id).where(ListEntry.id.in_(entry_ids))).all()) if entry_ids else {}
    by_source: dict[int, list[CircleSourceCircleRef]] = {s.id: [] for s in sources}
    for circle in circles:
        by_source[circle.source_id].append(CircleSourceCircleRef(
            id=circle.public_id, name=circle.name, archived=circle.archived_at is not None, entry_id=entry_public.get(circle.source_entry_id),
            column_id=circle.source_key,
        ))
    result = []
    for source in sources:
        if source.kind in MATRIX_KINDS:
            from app.services import circle_source_matrix

            result.append(CircleSourceRead(
                id=source.public_id, kind=source.kind, last_synced_at=source.last_synced_at, circles=by_source[source.id],
                **circle_source_matrix.read_fields(db, source),
            ))
            continue
        definition = definitions.get(source.list_definition_id) if source.list_definition_id else None
        result.append(CircleSourceRead(
            id=source.public_id, kind=source.kind, list_id=definition.public_id if definition else None,
            list_name=definition.name if definition and (viewer is None or _visible(viewer, definition)) else None, person_column=_column_key(definition, source.person_column_id),
            label_column=_column_key(definition, source.label_column_id), filter_column=_column_key(definition, source.filter_column_id),
            filter_value=source.filter_value, filter_option_id=source.filter_option_id, filter_bool=source.filter_bool,
            missing=definition is None, filter_missing=_source_filter(definition, source).missing,
            last_synced_at=source.last_synced_at, circles=by_source[source.id],
        ))
    return result


def sources_by_id(db: Session, tenant_id: int, source_ids: Iterable[int]) -> dict[int, CircleSourceRead]:
    ids = {sid for sid in source_ids if sid is not None}
    if not ids:
        return {}
    sources = list(db.scalars(select(CircleSource).where(CircleSource.tenant_id == tenant_id, CircleSource.id.in_(ids))))
    reads = read_sources(db, tenant_id, sources)
    return {source.id: read for source, read in zip(sources, reads)}


def _visible(viewer: Any, definition: ListDefinition) -> bool:
    from app.services import list_classification

    return list_classification.can_see(viewer, definition)


def list_bindings(db: Session, tenant_id: int, viewer: Any = None) -> list[ListCircleBinding]:
    """Kennzeichen an den Listen: welche Kreise sie steuern und welche Spalten gesperrt sind."""
    sources = list(db.scalars(
        select(CircleSource).where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id.is_not(None)).order_by(CircleSource.id)
    ))
    if not sources:
        return []
    if viewer is not None:
        # Kennzeichen nur an Listen, die die Person sieht (1.18, P5)
        hidden = {d.id for d in db.scalars(select(ListDefinition).where(
            ListDefinition.id.in_({source.list_definition_id for source in sources}))) if not _visible(viewer, d)}
        sources = [source for source in sources if source.list_definition_id not in hidden]
    reads = read_sources(db, tenant_id, sources)
    grouped: dict[uuid.UUID, ListCircleBinding] = {}
    for read in reads:
        if read.list_id is None:
            continue
        binding = grouped.setdefault(read.list_id, ListCircleBinding(list_id=read.list_id))
        binding.circles.extend(circle for circle in read.circles if not circle.archived)
        for key in (read.person_column, read.label_column, read.filter_column):
            if key and key not in binding.columns:
                binding.columns.append(key)
    return list(grouped.values())


def history(db: Session, circle: Circle, *, limit: int = 100) -> list[CircleHistoryEntry]:
    """Reiter «Verlauf»: Audit-Einträge des Kreises (audit_log hat keine RLS - Mandant ausdrücklich)."""
    rows = db.execute(
        text(
            "SELECT l.created_at, l.action, l.details_json, u.display_name "
            "FROM audit_log l LEFT JOIN app_user u ON u.id = l.actor_user_id AND u.tenant_id = l.tenant_id "
            "WHERE l.tenant_id = :tenant_id AND l.entity_type = 'circle' AND l.entity_id = :circle_id "
            "AND l.action LIKE 'circle.%' ORDER BY l.created_at DESC, l.id DESC LIMIT :limit"
        ),
        {"tenant_id": circle.tenant_id, "circle_id": circle.id, "limit": limit},
    ).all()
    entries = []
    for at, action, details, actor_name in rows:
        details = dict(details or {})

        def ids(key: str) -> list[uuid.UUID]:
            values = details.pop(key, None)
            result = []
            for value in values if isinstance(values, list) else []:
                try:
                    result.append(uuid.UUID(str(value)))
                except ValueError:
                    continue
            return result

        added, removed = ids("added"), ids("removed")
        reason = details.pop("reason", None)
        # Interne IDs (Liste, Rollen) nicht nach aussen geben
        details.pop("list", None)
        entries.append(CircleHistoryEntry(at=at, action=action, actor_name=actor_name, added=added, removed=removed,
                                          reason=str(reason) if reason else None, details=details))
    return entries


# ── Nachtabgleich (Job circle_source_sync) ───────────────────────────────────────────────────


def run_job(db: Session) -> dict[str, int]:
    """Alle Quellen je Mandant neu rechnen. Jede Änderung gleicht schon beim Speichern ab, eine
    Abweichung hier (Personen ausgetreten/deaktiviert, Änderungen an anderen Wegen, abgebrochener
    Abgleich) wird korrigiert, auditiert, gemeldet und gezählt."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"sources": 0, "deviations": 0, "added": 0, "removed": 0, "failed": 0}
    from app.services import circle_source_matrix

    tenant_ids = sorted(set(db.scalars(select(CircleSource.tenant_id).where(CircleSource.list_definition_id.is_not(None))))
                        | circle_source_matrix.job_tenants(db))
    db.commit()
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                list_sources = db.scalars(
                    select(CircleSource).where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id.is_not(None)).order_by(CircleSource.id)
                ).all()
                # Matrix-Quellen (L4): aus dem geltenden, abgeschlossenen Protokoll
                for source in [*list_sources, *circle_source_matrix.job_sources(db, tenant_id)]:
                    diffs = apply_source(db, source, actor=None, reason="nightly")
                    stats["sources"] += 1
                    stats["deviations"] += len(diffs)
                    stats["added"] += sum(len(d.added) for d in diffs)
                    stats["removed"] += sum(len(d.removed) for d in diffs)
                db.commit()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    if stats["deviations"]:
        _logger.warning("Nachtabgleich Kreise: %s Abweichungen korrigiert", stats["deviations"])
    return stats


# ── Export / Import / Klon ────────────────────────────────────────────────────────────────────


def export_rows(db: Session, tenant_id: int) -> list[dict[str, Any]]:
    """Quellen mit Spalten-Keys statt interner Spalten-IDs (Keys bleiben bei Import und Klon gleich)."""
    sources = list(db.scalars(select(CircleSource).where(CircleSource.tenant_id == tenant_id).order_by(CircleSource.id)))
    list_ids = {s.list_definition_id for s in sources if s.list_definition_id is not None}
    definitions = {
        d.id: d for d in db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.id.in_(list_ids)))
    } if list_ids else {}
    rows = []
    for source in sources:
        definition = definitions.get(source.list_definition_id)
        rows.append({
            "id": source.id, "public_id": str(source.public_id), "kind": source.kind, "list_definition_id": source.list_definition_id,
            # Matrix-Quelle (L4): Anker nur als Schlüssel; am Ziel «Quelle fehlt», neu binden
            "matrix_block_key": source.matrix_block_key, "matrix_row_id": source.matrix_row_id, "matrix_column_id": source.matrix_column_id,
            "person_column_key": _column_key(definition, source.person_column_id),
            "label_column_key": _column_key(definition, source.label_column_id),
            "filter_column_key": _column_key(definition, source.filter_column_id),
            "filter_value": source.filter_value,
            "filter_option_id": source.filter_option_id,
            "filter_bool": source.filter_bool,
        })
    return rows


def restore_sources(
    db: Session, tenant_id: int, rows: list[dict[str, Any]], *, list_map: dict[int, int], entry_map: dict[int, int],
    circle_rows: list[dict[str, Any]], circle_map: dict[int, int], derived_members: list[tuple[int, int, int]],
    warnings: list[str] | None = None,
) -> dict[int, int]:
    """Quellen am Ziel wiederherstellen (Import und Klon) und die Mitglieder neu rechnen.

    ``circle_rows``: Kreis-Zeilen der Quelle mit alten IDs (``source_id``, ``source_entry_id``,
    ``frozen_from_id``); die Kreise und Mitglieder selbst sind schon angelegt (``circle_map``), die
    abgeleiteten Mitglieder zunächst ohne ``source_id`` - ``derived_members`` nennt sie als
    (alte Quellen-ID, neue Kreis-ID, neue Personen-ID). Fehlt die Liste oder
    eine Spalte, bleibt die Quelle als «Quelle fehlt» stehen: die Kreise behalten ihre letzten
    Mitglieder, nichts wird erweitert. Ohne Audit und ohne Meldungen (neuer Mandant)."""
    source_map: dict[int, int] = {}
    for row in rows:
        new_list_id = list_map.get(row.get("list_definition_id")) if row.get("list_definition_id") is not None else None
        definition = db.scalar(select(ListDefinition).where(ListDefinition.id == new_list_id, ListDefinition.tenant_id == tenant_id)) if new_list_id else None
        if row.get("kind") in MATRIX_KINDS and row.get("matrix_block_key") and row.get("matrix_row_id"):
            # Matrix-Quelle (L4): Vorlagen entstehen erst nach den Kreisen - am Ziel «Quelle fehlt», die
            # Kreise behalten die letzten Mitglieder (nichts wird weiter); Kreis-Verwaltende binden neu
            source = CircleSource(
                tenant_id=tenant_id, kind=row["kind"], matrix_block_key=str(row["matrix_block_key"])[:64],
                matrix_row_id=str(row["matrix_row_id"])[:128],
                matrix_column_id=str(row["matrix_column_id"])[:128] if row.get("matrix_column_id") and row["kind"] == KIND_MATRIX_ROW
                else str(row["matrix_column_id"])[:8000] if row.get("matrix_column_id") else None,  # je Spalte: Auswahl (1.18)
            )
            db.add(source)
            db.flush()
            if row.get("id") is not None:
                source_map[row["id"]] = source.id
            if warnings is not None:
                warnings.append(f"Kreis-Quelle {row.get('id')}: Matrix-Bindung kommt ohne Vorlage - Kreis behält die letzten Mitglieder (Quelle fehlt).")
            continue
        kind = row.get("kind") if row.get("kind") in (KIND_COLUMN, KIND_ENTRIES) else None
        if kind is None:
            if warnings is not None:
                warnings.append(f"Kreis-Quelle {row.get('id')}: unbekannte Art, übersprungen.")
            continue

        def column_id(key_name: str) -> int | None:
            key = row.get(key_name)
            column = next((c for c in definition.columns if c.key == key), None) if definition is not None and key else None
            return column.id if column is not None else None

        person_id, label_id, filter_id = column_id("person_column_key"), column_id("label_column_key"), column_id("filter_column_key")
        complete = definition is not None and person_id is not None and (kind != KIND_ENTRIES or label_id is not None) \
            and (row.get("filter_column_key") is None or filter_id is not None)
        filter_value = filter_option = filter_flag = None
        if complete and filter_id:
            # Genau eine Filterart passend zur Spalte (Export ist benutzerkontrolliert); passt nichts,
            # bleibt die Quelle als «Quelle fehlt» stehen statt ungefiltert (nie weiter)
            filter_type = next(c.value_type for c in definition.columns if c.id == filter_id)
            raw_option, raw_flag = row.get("filter_option_id"), row.get("filter_bool")
            if filter_type == field_values.CHOICE and isinstance(raw_option, str) and field_values.OPTION_ID_PATTERN.fullmatch(raw_option):
                filter_option = raw_option
            elif filter_type == field_values.BOOLEAN and isinstance(raw_flag, bool):
                filter_flag = raw_flag
            elif filter_type == field_values.TEXT and isinstance(row.get("filter_value"), str) and row["filter_value"].strip():
                filter_value = row["filter_value"].strip()[:200]
            else:
                complete = False
        source = CircleSource(
            tenant_id=tenant_id, kind=kind, list_definition_id=definition.id if complete else None,
            person_column_id=person_id if complete else None, label_column_id=label_id if complete and kind == KIND_ENTRIES else None,
            filter_column_id=filter_id if complete and filter_id else None, filter_value=filter_value if complete else None,
            filter_option_id=filter_option if complete else None, filter_bool=filter_flag if complete else None,
        )
        db.add(source)
        db.flush()
        if row.get("id") is not None:
            source_map[row["id"]] = source.id
        if not complete and warnings is not None:
            warnings.append(f"Kreis-Quelle {row.get('id')}: Liste oder Spalte fehlt im Export - Kreis behält die letzten Mitglieder (Quelle fehlt).")
    for row in circle_rows:
        new_circle_id = circle_map.get(row.get("id"))
        if new_circle_id is None:
            continue
        values: dict[str, Any] = {}
        if row.get("source_id") in source_map:
            values["source_id"] = source_map[row["source_id"]]
            if row.get("source_entry_id") in entry_map:
                values["source_entry_id"] = entry_map[row["source_entry_id"]]
            if row.get("source_key"):
                values["source_key"] = str(row["source_key"])[:128]
        if row.get("frozen_from_id") in circle_map and row.get("frozen_at"):
            values["frozen_from_id"] = circle_map[row["frozen_from_id"]]
            frozen_at = row["frozen_at"]
            values["frozen_at"] = datetime.fromisoformat(frozen_at) if isinstance(frozen_at, str) else frozen_at
            values["member_hash"] = row.get("member_hash")
        if values:
            db.query(Circle).filter(Circle.id == new_circle_id, Circle.tenant_id == tenant_id).update(values, synchronize_session=False)
    # Abgeleitete Mitglieder wieder als abgeleitet markieren (Quelle fehlt: sie bleiben stehen)
    for old_source_id, new_circle_id, new_user_id in derived_members:
        new_source = source_map.get(old_source_id)
        if new_source is None:
            continue
        db.query(CircleMember).filter(
            CircleMember.tenant_id == tenant_id, CircleMember.circle_id == new_circle_id, CircleMember.kind == "user",
            CircleMember.source_id.is_(None), CircleMember.user_id == new_user_id,
        ).update({CircleMember.source_id: new_source}, synchronize_session=False)
    db.flush()
    db.expire_all()
    for new_id in source_map.values():
        source = db.get(CircleSource, new_id)
        if source is not None and source.list_definition_id is not None:
            apply_source(db, source, actor=None, reason="import", audit_changes=False, notify=False)
    db.flush()
    return source_map


def release_all_for_cleanup(db: Session, tenant_id: int) -> int:
    """Organisation aufräumen («Listen ganz löschen»): alle Quellen mit Liste lösen; die Kreise
    behalten ihre Personen als von Hand gesetzte Mitglieder (nichts wird weiter). Ohne Commit."""
    sources = list(db.scalars(
        select(CircleSource).where(CircleSource.tenant_id == tenant_id, CircleSource.list_definition_id.is_not(None))
    ))
    for source in sources:
        _release(db, None, source, keep_members=True)
    return len(sources)
