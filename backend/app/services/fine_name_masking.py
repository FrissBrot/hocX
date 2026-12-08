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
