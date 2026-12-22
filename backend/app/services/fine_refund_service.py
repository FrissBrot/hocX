"""Busse zurückerstatten (hocX 1.13, Migration 0880).

Eine einkassierte Busse (Anwesenheit oder Pendenz) lässt sich zurückerstatten, auch wenn ihre
Buchung in einem abgeschlossenen Geschäftsjahr liegt: es entsteht eine Gegenbuchung im offenen Jahr
(heute bzw. erster Tag des nächsten offenen Jahres) auf demselben Konto, Kategorie «Bussen», mit
Verweis auf die Bussen-Buchung (``reversal_of_id``) und Pflicht-Begründung. Die Busse bekommt den
Status ``refunded`` (endgültig: nicht wiedereröffnen, nicht löschen). Doppelt geht nicht: die Busse
ist gesperrt (FOR UPDATE), der Status wird geprüft, und der eindeutige Index auf ``reversal_of_id``
lässt nur eine Gegenbuchung je Buchung zu.

Rechte prüft die Route (``fines.manage`` und ``finances.manage``, Feature ``finance`` voll).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import AttendanceFine, FinanceAccount, FinanceTransaction, LedgerAccount, TodoFine
from app.services import fiscal_year_service, ledger_service


class FineRefundError(ValueError):
    """Erwartete Ablehnung (Route: 409 mit ``code``; Oberfläche übersetzt
    ``finances.fines.refund.errors.<code>`` bzw. ``finances.errors``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _refund_text(db: Session, tenant_id: int, original: str) -> str:
    from app.documents.strings import text
    from app.services.tenant_locale import document_language_for

    language = document_language_for(db, tenant_id)
    return text(language, "fineRefundTransaction", text=original or "")[:500]


def refund(
    db: Session,
    model: type[AttendanceFine] | type[TodoFine],
    fine_id: int,
    tenant_id: int,
    *,
    actor_user_id: int | None,
    reason: str,
    today: date,
) -> AttendanceFine | TodoFine | None:
    """Gibt die Busse zurück (None = nicht gefunden). Flush, kein Commit."""
    reason = reason.strip()
    if not reason:
        raise FineRefundError("Für die Rückerstattung ist eine Begründung nötig.", code="reason_required")
    fine = db.execute(select(model).where(model.id == fine_id).with_for_update()).scalar_one_or_none()
    if fine is None:
        return None
    if isinstance(fine, TodoFine) and fine.tenant_id != tenant_id:
        return None
    if fine.status == "refunded":
        raise FineRefundError("Diese Busse ist schon zurückerstattet.", code="already_refunded")
    if fine.status != "collected" or fine.collected_transaction_id is None:
        raise FineRefundError("Nur einkassierte Bussen lassen sich zurückerstatten.", code="not_collected")
    original = db.execute(
        select(FinanceTransaction)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceTransaction.id == fine.collected_transaction_id, FinanceAccount.tenant_id == tenant_id)
        .with_for_update(of=FinanceTransaction)
    ).scalar_one_or_none()
    if original is None:
        # Buchung fehlt (z. B. Konto gelöscht) oder gehört nicht zur Organisation
        raise FineRefundError("Zur Busse gibt es keine Buchung mehr.", code="no_transaction")
    if db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.reversal_of_id == original.id)) is not None:
        raise FineRefundError("Die Bussen-Buchung ist schon storniert.", code="already_reversed")

    # Rückerstattung läuft im Buch der Original-Buchung (FB/1730).
    book_id = original.book_id
    ledger_service.ensure_chart(db, book_id)
    category_id = db.scalar(
        select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "fines")
    )
    on = fiscal_year_service.booking_date_in_open_year(db, tenant_id, book_id, today)
    if fiscal_year_service.closed_year_for(db, book_id, on) is not None:  # pragma: no cover - Absicherung
        raise FineRefundError("Kein offenes Geschäftsjahr für die Gegenbuchung.", code="fiscal_year_closed")
    reversal = FinanceTransaction(
        account_id=original.account_id,
        book_id=book_id,
        amount=-Decimal(str(original.amount)),
        description=_refund_text(db, tenant_id, original.description),
        transaction_date=on,
        category_id=category_id,
        reversal_of_id=original.id,
        reversal_reason=reason,
        project_id=original.project_id,  # Storno = Projekt des Originals (hocx_finance_tx_project, 1.19 P3)
    )
    db.add(reversal)
    db.flush()
    fine.status = "refunded"
    fine.refunded_at = datetime.now(timezone.utc)
    fine.refunded_by_user_id = actor_user_id
    fine.refund_reason = reason
    fine.refund_transaction_id = reversal.id
    db.flush()
    return fine
