"""Intelligente Neuzuweisung beim Übernehmen von Pendenzen aus einem früheren Termin (hocX 1.20).

Konzept «Todo-Übernahme bei ähnlichen Terminen» Abschnitt 5, Entscheide Nutzer 16.12.2026 (5, 6):
je frühere verantwortliche Person A

1. **Funktion (Prio 1):** Welche Funktion hatte A *zum Datum des alten Termins*? Über das
   Zuweisungs-Journal der Funktions-Liste (``list_assignment``, Spalte «Verantwortliche»), Stichtag =
   altes Termindatum (``people_block_service._assignments_at``).
   - genau eine Funktion → deren **heutige** Inhaber (Live-Resolver der Aufgabenpakete,
     ``responsible_label_service._resolve_ids_for_assignments(..., live=True)``); mehrfach besetzt →
     alle heutigen Inhaber;
   - mehrere Funktionen → nicht eindeutig, konservativ weiter zu Prio 2;
   - keine Funktion oder Funktion heute unbesetzt → weiter zu Prio 2.
2. **Name (Prio 2):** A selbst, wenn A heute noch aktiv ist.
3. **Offen:** sonst niemand - nie raten.

Datenschutz: Ohne Sicht auf Personen (``participants.read``) schlägt hocX niemanden namentlich vor
(alles offen, neutrale Begründung). Den Namen der Funktion nennt die Begründung nur, wenn die Person die
Funktions-Liste sehen darf (``list_classification.can_see``); eine vertrauliche Funktions-Liste dient nie
als Quelle (``list_columns.responsible_column`` liefert dann keine Spalte). Alles bleibt Vorschlag.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Participant
from app.services import list_classification, list_columns, list_profile_service
from app.services.people_block_service import _assignments_at
from app.services.responsible_label_service import _resolve_ids_for_assignments

# Begründungen (Frontend: events.todoTakeover.reason.<code>)
REASON_FUNCTION = "function"  # weil Funktion ‹X› (eine heutige Inhaberin)
REASON_FUNCTION_MULTI = "function_multi"  # aktuelle ‹X› (mehrere heutige Inhaber)
REASON_SAME_PERSON = "same_person"  # wie beim früheren Termin
REASON_VACANT = "vacant"  # offen - ‹X› zurzeit ohne Inhaber und frühere Person nicht mehr aktiv
REASON_GONE = "gone"  # offen - frühere Person nicht mehr vorhanden
REASON_NONE = "none"  # offen - die frühere Pendenz hatte niemanden
REASON_HIDDEN = "hidden"  # offen - Personen für die handelnde Person nicht sichtbar


@dataclass
class Reason:
    code: str
    function: str | None = None


@dataclass
class Proposal:
    participant_ids: list[int] = field(default_factory=list)
    reasons: list[Reason] = field(default_factory=list)


@dataclass
class _FunctionContext:
    list_id: int
    column_key: str
    label_visible: bool


def _active_ids(db: Session, tenant_id: int, ids: list[int], today: date) -> set[int]:
    """Personen des Mandanten, die heute aktiv sind (nicht deaktiviert, nicht ausgetreten)."""
    if not ids:
        return set()
    rows = db.execute(
        select(Participant.id, Participant.is_active, Participant.left_at).where(
            Participant.id.in_(sorted(set(ids))), Participant.tenant_id == tenant_id,
        )
    ).all()
    return {row.id for row in rows if row.is_active and (row.left_at is None or row.left_at > today)}


def _function_context(db: Session, tenant_id: int, user: Any) -> _FunctionContext | None:
    definition = list_profile_service.function_list(db, tenant_id)
    if definition is None or not definition.is_active:
        return None
    column = list_columns.responsible_column(definition)
    if column is None:
        # Vertrauliche Funktions-Liste oder ohne Personenspalte: keine Quelle für Zuweisungen
        return None
    return _FunctionContext(list_id=definition.id, column_key=column.key, label_visible=list_classification.can_see(user, definition))


def _functions_at(db: Session, tenant_id: int, ctx: _FunctionContext, person_id: int, as_of: date) -> dict[int, str]:
    """Funktionen (Listeneintrag → Bezeichnung zum Stichtag) der Person am Stichtag."""
    rows = _assignments_at(db, tenant_id, {ctx.list_id}, as_of).get(ctx.list_id, [])
    result: dict[int, str] = {}
    for row in rows:
        if row.user_id == person_id and row.column_key == ctx.column_key and row.list_entry_id is not None:
            result.setdefault(row.list_entry_id, (row.label_text or "").strip())
    return result


def propose(
    db: Session, *, tenant_id: int, user: Any, old_person_ids: list[int], old_date: date, today: date, can_see_people: bool,
    function_ctx: _FunctionContext | None | bool = True,
) -> Proposal:
    """Vorschlag für eine Pendenz: neue Verantwortliche (Reihenfolge stabil, ohne Doppel) und je frühere
    Person eine Begründung. ``function_ctx`` True = selbst ermitteln (für Listen einmal vorab holen)."""
    if not old_person_ids:
        return Proposal(reasons=[Reason(REASON_NONE)])
    if not can_see_people:
        return Proposal(reasons=[Reason(REASON_HIDDEN)])
    ctx = _function_context(db, tenant_id, user) if function_ctx is True else function_ctx or None
    proposal = Proposal()
    for person_id in dict.fromkeys(old_person_ids):
        label: str | None = None
        vacant = False
        if ctx is not None:
            functions = _functions_at(db, tenant_id, ctx, person_id, old_date)
            if len(functions) == 1:
                entry_id, label = next(iter(functions.items()))
                holders = _resolve_ids_for_assignments(
                    [{"list_definition_id": ctx.list_id, "list_entry_id": entry_id}], live=True, db=db, tenant_id=tenant_id,
                )
                active = _active_ids(db, tenant_id, holders, today)
                holders = [pid for pid in holders if pid in active]
                shown = (label or None) if ctx.label_visible else None
                if holders:
                    code = REASON_FUNCTION if len(holders) == 1 else REASON_FUNCTION_MULTI
                    proposal.reasons.append(Reason(code, shown))
                    proposal.participant_ids.extend(pid for pid in holders if pid not in proposal.participant_ids)
                    continue
                vacant = True
                label = shown
        if person_id in _active_ids(db, tenant_id, [person_id], today):
            proposal.reasons.append(Reason(REASON_SAME_PERSON))
            if person_id not in proposal.participant_ids:
                proposal.participant_ids.append(person_id)
            continue
        proposal.reasons.append(Reason(REASON_VACANT, label) if vacant else Reason(REASON_GONE))
    return proposal


def function_context(db: Session, tenant_id: int, user: Any) -> _FunctionContext | None:
    """Funktions-Liste einmal je Anfrage ermitteln (für ``propose(function_ctx=...)``)."""
    return _function_context(db, tenant_id, user)
