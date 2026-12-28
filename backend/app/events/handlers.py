"""Empfänger der Ereignis-Outbox (1.20 K12). Jeder Empfänger hält die Regeln aus ``consumers.py`` ein (idempotent,
kein Commit, aktueller Stand neu geladen). Fachlogik bleibt in den Modulen; hier nur die Zuordnung."""
from __future__ import annotations

from app.events.consumers import Consumer, register


def _approval_notify(db, event, key):
    from app.notifications import approvals

    approvals.on_request_event(db, event, key)


def _supplier_invoice_notify(db, event, key):
    from app.notifications import approvals

    approvals.on_supplier_invoice_event(db, event, key)


register(Consumer(
    "approval.notify",
    frozenset({"approval_request.opened", "approval_request.decided", "approval_request.withdrawn"}),
    _approval_notify,
))
def _expense_notify(db, event, key):
    from app.notifications import approvals

    approvals.on_expense_event(db, event, key)


register(Consumer("expense.notify", frozenset({"expense_claim.paid"}), _expense_notify))
register(Consumer(
    "supplier_invoice.approval_notify",
    frozenset({"supplier_invoice.approval_requested", "supplier_invoice.approved"}),
    _supplier_invoice_notify,
))
