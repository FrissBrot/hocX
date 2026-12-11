"""Namen gebüsster Personen in Buchungen (Fachentscheid 2026-11-25).

Eingezogene Bussen erscheinen im Kassenbuch als Buchung «Busse Verspätet: Max Muster» (bzw. als
Pendenzen-Busse), ``locked_detail`` nennt die Person ebenfalls. Wer Bussen anderer Personen nicht
sehen darf (ohne ``reports.personal``, z. B. die Standardrolle «Leser» mit ``finances.read``),
sieht dort statt des Namens «·····» - in der API, in PDFs und Tabellen-Exporten. Gespeichert wird
nichts anders; Kasse und Administration (mit ``reports.personal``) sehen alles.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

MASK = "·····"


def hides_fine_names(user) -> bool:
    """Ohne Person (Auto-PDF, interne Aufrufe) wird nichts maskiert."""
    from app.core.permissions import P

    return user is not None and not user.can(P.REPORTS_PERSONAL)


def fine_names_by_transaction(db: Session, transaction_ids: list[int]) -> dict[int, str]:
    """Buchung → Name der gebüssten Person (Anwesenheits- und Pendenzen-Bussen, auch Rückerstattung)."""
    from app.models.entities import AttendanceFine, TodoFine

    ids = [tx_id for tx_id in transaction_ids if tx_id is not None]
    if not ids:
        return {}
    names: dict[int, str] = {}
    for model in (AttendanceFine, TodoFine):
        # Einzugs- und Rückerstattungsbuchung (0880) nennen beide die Person
        for column in (model.collected_transaction_id, model.refund_transaction_id):
            for tx_id, name in db.execute(select(column, model.participant_name_snapshot).where(column.in_(ids))):
                names.setdefault(tx_id, name or "")
    return names


def mask_name(text: str | None, name: str | None) -> str:
    """Den Namen im Buchungstext ersetzen. Steht er nicht (mehr) wörtlich darin, wird alles nach dem
    letzten «: » ersetzt - der Text endet bei Bussen immer mit dem Namen."""
    text = text or ""
    if name and name in text:
        return text.replace(name, MASK)
    head, separator, _tail = text.rpartition(": ")
    return f"{head}{separator}{MASK}" if separator else MASK


FINE_LOCK_REASONS = ("fine_transaction", "todo_fine_transaction")


def hide_fine_context(items: list, user) -> list:
    """Bussen aus (Abo oder Organisationsschalter, core/fines_switch.py): die Buchung selbst bleibt
    in der Kasse sichtbar und gesperrt (sie gehört weiter zur Busse), der Bussen-Kontext - die
    gebüsste Person als Sperrhinweis - entfällt. Nach dem Wiedereinschalten ist er wieder da."""
    from app.core.features_generated import F

    if user is None or user.has_feature(F.FINES, write=False):
        return items
    for item in items:
        if item.locked_reason in FINE_LOCK_REASONS:
            item.locked_detail = None
    return items


def mask_transaction_reads(items: list, user, fine_names: dict | None = None) -> list:
    """API (FinanceTransactionRead): Name im Buchungstext und in ``locked_detail`` maskieren.

    ``fine_names``: Buchung (``item.id``, public_id) → Name der gebüssten Person. Massgebend ist
    diese Verknüpfung, nicht der Sperrgrund: die Buchung einer Anwesenheitsbusse hängt immer an
    einem Protokoll, und sobald es abgeschlossen ist, lautet der Sperrgrund «Protokoll» (Hinweis =
    Protokollnummer) - der Name steht aber weiter im Text. ``locked_detail`` ist nur beim
    Sperrgrund «Busse» der Name der Person."""
    if not hides_fine_names(user):
        return items
    fine_names = fine_names or {}
    for item in items:
        is_fine_lock = item.locked_reason in FINE_LOCK_REASONS
        if item.id in fine_names:
            item.description = mask_name(item.description, fine_names[item.id])
            # Begründung einer Rückerstattung nennt oft die Person (1.13)
            if getattr(item, "reversal_reason", None):
                item.reversal_reason = mask_name(item.reversal_reason, fine_names[item.id]) if fine_names[item.id] in item.reversal_reason else item.reversal_reason
        elif is_fine_lock:
            item.description = mask_name(item.description, item.locked_detail)
        if is_fine_lock:
            item.locked_detail = MASK
    return items


# Aufgabe einer Pendenzen-Busse im Buchungstext (1.14, Querreview): neue Buchungen tragen sie nicht
# mehr (todo_fine_service._todo_fine_transaction_text); ältere lauten «Busse Pendenz: <Name> - <Aufgabe>»
# (Rückerstattung mit Präfix davor). Wer die Pendenz nicht sehen darf, sieht dort statt der Aufgabe
# «—» - wie in der Bussenliste (routes/todo_fines.HIDDEN_TASK). Gespeichert wird nichts anders.
HIDDEN_TASK = "—"


def hidden_fine_tasks(db: Session, user, transaction_ids: list[int]) -> dict[int, str]:
    """Buchung → Aufgabe der Pendenzen-Busse, deren Pendenz ``user`` nicht sieht (todo_read_scope).
    Ohne Person (Auto-PDF, interne Aufrufe) nichts. Gelöschte Pendenz: nur wer alle sieht."""
    from app.models.entities import TodoFine
    from app.services.todo_visibility import todo_read_scope, visible_todo_ids

    ids = [tx_id for tx_id in transaction_ids if tx_id is not None]
    if user is None or not ids or user.current_tenant_id is None:
        return {}
    links: dict[int, tuple[int | None, str]] = {}
    for column in (TodoFine.collected_transaction_id, TodoFine.refund_transaction_id):
        for tx_id, todo_id, task in db.execute(
            select(column, TodoFine.protocol_todo_id, TodoFine.task_snapshot).where(column.in_(ids), TodoFine.tenant_id == user.current_tenant_id)
        ):
            if task:
                links.setdefault(tx_id, (todo_id, task))
    if not links:
        return {}
    scope = todo_read_scope(db, user)
    if scope.sees_everything:
        return {}
    visible = visible_todo_ids(db, scope, [todo_id for todo_id, _task in links.values()])
    return {tx_id: task for tx_id, (todo_id, task) in links.items() if todo_id not in visible}


def mask_task(text: str | None, task: str | None) -> str:
    """Die Aufgabe am Ende «… - <Aufgabe>» ersetzen (auch auf 500 Zeichen gekürzt). Nur dieses Muster,
    damit eine kurze Aufgabe nicht Teile des Namens oder Präfixes trifft."""
    text = text or ""
    if not task:
        return text
    marker = f" - {task}"
    if marker in text:
        return text.replace(marker, f" - {HIDDEN_TASK}", 1)
    head, separator, tail = text.rpartition(" - ")
    if separator and tail and task.startswith(tail):
        return f"{head}{separator}{HIDDEN_TASK}"
    return text


def mask_hidden_fine_tasks(db: Session, items: list, user) -> list:
    """API (FinanceTransactionRead, ``item.id`` = public_id): Aufgabe unsichtbarer Pendenzen im
    Buchungstext ersetzen."""
    from app.models.entities import FinanceTransaction

    if user is None or not items:
        return items
    internal = dict(db.execute(
        select(FinanceTransaction.public_id, FinanceTransaction.id).where(FinanceTransaction.public_id.in_([item.id for item in items]))
    ).all())
    hidden = hidden_fine_tasks(db, user, list(internal.values()))
    if not hidden:
        return items
    for item in items:
        task = hidden.get(internal.get(item.id))
        if task:
            item.description = mask_task(item.description, task)
    return items
