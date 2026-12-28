"""Benachrichtigungen zu Anfragen mit Entscheid (1.20 K12 FU2): Empfänger der Ereignis-Outbox, Lader für den Versand,
Erinnerung nach 7 Tagen (Entscheid E7 a).

* ``approval.requested`` / ``approval.reminder`` an alle, die entscheiden dürfen (zur Laufzeit aufgelöst, nie die
  anfragende Person); ``approval.supplier_invoice`` an die Kasse, wenn eine Lieferantenrechnung mit Vier-Augen auf ihre
  Freigabe wartet (E5 a) - nie an die Person, die sie erfasst oder angelegt hat.
* ``approval.decided`` an die anfragende Person (freigegeben, zurückgewiesen, Rückfrage).
* Inhalt in Mail und Glocke nur Art, Betrag und Datum - nie der Freitext des Antrags, Belege, Kontoangaben oder die
  Begründung (die zeigt die App nach der eigenen Leseprüfung).

Empfänger-Funktionen laufen im Mandantenkontext des Ereignisses (``events/dispatch.py``), ohne Commit, idempotent über
``publish(dedupe=...)``.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.swiss_date import SWISS_TZ
from app.core.tenant_scope import tenant_scope
from app.models import ApprovalRequest, Notification
from app.models.supplier_invoice_entities import SupplierInvoice
from app.notifications import inbox, publish

REQUEST_KINDS = ("approval.requested", "approval.reminder")
REMINDER_FROM_HOUR = 7
REMINDER_UNTIL_HOUR = 20
SUPPLIER_OPEN = ("open", "partially_paid")


def _request(db: Session, tenant_id: int, ref: str) -> ApprovalRequest | None:
    try:
        public_id = uuid.UUID(str(ref))
    except ValueError:
        return None
    return db.scalar(select(ApprovalRequest).where(ApprovalRequest.tenant_id == tenant_id, ApprovalRequest.public_id == public_id))


# ── Empfänger der Outbox ─────────────────────────────────────────────────────────────────────


def on_request_event(db: Session, event, key: str) -> None:
    from app.services import approval_service

    request = _request(db, event.tenant_id, event.resource_id)
    if request is None:
        return  # gelöscht (Organisation): nichts mehr zu melden
    if event.event_type == "approval_request.opened":
        if request.status != "open" or request.revision != event.resource_revision:
            return  # überholt (schon entschieden oder neue Fassung)
        recipients = approval_service.deciders(db, request)
        if recipients:
            publish(db, kind="approval.requested", tenant_id=request.tenant_id, recipient_ids=recipients, subject_id=request.id,
                    payload={"revision": request.revision}, dedupe=f"{request.id}:{request.revision}")
        return
    # entschieden, Rückfrage oder zurückgezogen: Einträge «zu entscheiden» sind erledigt
    inbox.resolve_subject(db, tenant_id=request.tenant_id, subject_type="approval", subject_ref=request.public_id,
                          actor_user_id=event.actor_user_id, kinds=REQUEST_KINDS)
    status = (event.payload or {}).get("status")
    if event.event_type == "approval_request.decided" and request.requested_by is not None and status in (
            "approved", "rejected", "changes_requested"):
        publish(db, kind="approval.decided", tenant_id=request.tenant_id, recipient_ids=[request.requested_by], subject_id=request.id,
                payload={"status": status, "revision": event.resource_revision}, dedupe=f"{request.id}:{event.resource_revision}:{status}")


def supplier_approvers(db: Session, invoice: SupplierInvoice) -> list[int]:
    """Kasse (``finances.manage``) ohne die Personen, die die Rechnung erfasst oder angelegt haben (Vier-Augen)."""
    from app.services import approval_service

    excluded = {invoice.captured_by, invoice.created_by} - {None}
    return [user_id for user_id in approval_service.holders(db, invoice.tenant_id, P.FINANCES_MANAGE) if user_id not in excluded]


def _awaits_approval(db: Session, invoice: SupplierInvoice | None) -> bool:
    from app.models import FinanceBook

    if invoice is None or invoice.status not in SUPPLIER_OPEN or invoice.approved_at is not None:
        return False
    book = db.get(FinanceBook, invoice.book_id)
    return book is not None and bool(book.supplier_four_eyes)


def on_supplier_invoice_event(db: Session, event, key: str) -> None:
    try:
        public_id = uuid.UUID(str(event.resource_id))
    except ValueError:
        return
    invoice = db.scalar(select(SupplierInvoice).where(SupplierInvoice.tenant_id == event.tenant_id, SupplierInvoice.public_id == public_id))
    if invoice is None:
        return
    if event.event_type == "supplier_invoice.approval_requested":
        if not _awaits_approval(db, invoice):
            return
        recipients = supplier_approvers(db, invoice)
        if recipients:
            publish(db, kind="approval.supplier_invoice", tenant_id=invoice.tenant_id, recipient_ids=recipients, subject_id=invoice.id,
                    payload={}, dedupe=str(invoice.id))
        return
    inbox.resolve_subject(db, tenant_id=invoice.tenant_id, subject_type="supplier_invoice", subject_ref=invoice.public_id,
                          actor_user_id=event.actor_user_id, kinds=("approval.supplier_invoice",))


def _claim_paid(db: Session, claim) -> bool:
    """Auslage ausbezahlt = ihre Lieferantenrechnung ist bezahlt (ohne expense_service: Import-Graph der Glocke)."""
    if claim.supplier_invoice_id is None:
        return False
    invoice = db.get(SupplierInvoice, claim.supplier_invoice_id)
    return invoice is not None and invoice.tenant_id == claim.tenant_id and invoice.status == "paid"


def on_expense_event(db: Session, event, key: str) -> None:
    """Auslage ausbezahlt: Meldung an die anfragende Person (Anfrage als Subjekt, Status «paid»)."""
    from app.models.expense_entities import ExpenseClaim

    try:
        public_id = uuid.UUID(str(event.resource_id))
    except ValueError:
        return
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == event.tenant_id, ExpenseClaim.public_id == public_id))
    if claim is None or claim.requested_by is None or not _claim_paid(db, claim):
        return
    request = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.tenant_id == claim.tenant_id, ApprovalRequest.kind == "expense_claim", ApprovalRequest.subject_id == claim.id))
    if request is None:
        return
    publish(db, kind="expense.paid", tenant_id=claim.tenant_id, recipient_ids=[claim.requested_by], subject_id=request.id,
            payload={"status": "paid"}, dedupe=str(claim.id))


# ── Lader für den Versand (dispatch.ITEM_LOADERS) ────────────────────────────────────────────


def _request_item(request: ApprovalRequest) -> dict:
    return {"type": request.kind, "amount_rappen": request.amount_rappen, "currency": request.currency,
            "submitted_at": request.submitted_at, "ref": str(request.public_id), "status": request.status}


def items_for(db: Session, notifications: list[Notification], recipient_id: int, **_) -> dict[int, dict]:
    """Beim Versand neu geprüft: Anfrage noch offen (bzw. Rechnung noch nicht freigegeben) und der Empfänger darf
    entscheiden; Entscheid-Meldungen nur an die anfragende Person und nur, solange der Status stimmt."""
    from app.services import approval_service

    items: dict[int, dict] = {}
    if not notifications:
        return items
    tenant_id = notifications[0].tenant_id
    ids = {n.subject_id for n in notifications if n.subject_id and n.kind != "approval.supplier_invoice"}
    requests = {r.id: r for r in db.scalars(select(ApprovalRequest).where(ApprovalRequest.id.in_(ids), ApprovalRequest.tenant_id == tenant_id))} if ids else {}
    invoice_ids = {n.subject_id for n in notifications if n.subject_id and n.kind == "approval.supplier_invoice"}
    invoices = {i.id: i for i in db.scalars(select(SupplierInvoice).where(SupplierInvoice.id.in_(invoice_ids), SupplierInvoice.tenant_id == tenant_id))} if invoice_ids else {}
    decider_cache: dict[int, list[int]] = {}
    for notification in notifications:
        payload = notification.payload or {}
        if notification.kind == "approval.supplier_invoice":
            invoice = invoices.get(notification.subject_id or 0)
            if not _awaits_approval(db, invoice) or recipient_id not in supplier_approvers(db, invoice):
                continue
            items[notification.id] = {"type": "supplier_invoice", "amount_rappen": int(invoice.total_rappen), "currency": invoice.currency,
                                      "number": invoice.number, "ref": str(invoice.public_id)}
            continue
        request = requests.get(notification.subject_id or 0)
        if request is None:
            continue
        if notification.kind in REQUEST_KINDS:
            if request.status != "open":
                continue
            if notification.kind == "approval.requested" and payload.get("revision") not in (None, request.revision):
                continue
            if request.id not in decider_cache:
                decider_cache[request.id] = approval_service.deciders(db, request)
            if recipient_id not in decider_cache[request.id]:
                continue
            items[notification.id] = {**_request_item(request), "reminder": notification.kind == "approval.reminder"}
        elif notification.kind == "approval.decided":
            if request.requested_by != recipient_id or request.status != payload.get("status"):
                continue
            items[notification.id] = _request_item(request)
        elif notification.kind == "expense.paid":
            from app.models.expense_entities import ExpenseClaim

            claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == request.subject_id, ExpenseClaim.tenant_id == tenant_id))
            if request.requested_by != recipient_id or claim is None or not _claim_paid(db, claim):
                continue
            items[notification.id] = {**_request_item(request), "status": "paid"}
    return items


# ── Glocke beim Lesen (inbox.presented) ──────────────────────────────────────────────────────


def mask_for_reader(db: Session, items: list, shown: dict[int, tuple[str, dict]]) -> dict[int, tuple[str, dict]]:
    """«Zu entscheiden»-Einträge ohne Betrag/Nummer, wenn die Person das Recht zum Entscheiden inzwischen verloren hat
    (Security-Review FU2, Fund 5). Schreibt nichts (GET)."""
    from app.services import approval_service

    cache: dict[tuple[int, str], set[int]] = {}

    def holds(tenant_id: int, permission) -> set[int]:
        key = (tenant_id, str(permission))
        if key not in cache:
            cache[key] = set(approval_service.holders(db, tenant_id, permission))
        return cache[key]

    for item in items:
        if item.kind == "approval.supplier_invoice":
            permission = P.FINANCES_MANAGE
        elif item.kind in REQUEST_KINDS:
            spec = approval_service.KINDS.get(str((item.params or {}).get("type") or ""))
            permission = spec.decide_permission if spec is not None else None
        else:
            continue
        if permission is None or item.user_id not in holds(item.tenant_id, permission):
            shown[item.id] = ("", {"type": (item.params or {}).get("type", "")})
    return shown


# ── Erinnerung (Loop approval_reminders) ─────────────────────────────────────────────────────


def scan_reminders(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Erinnert die Entscheidenden an Anfragen, die seit 7 Tagen warten, danach wöchentlich (E7 a, kein Verfall).
    Nur tagsüber (07-20 Uhr Ortszeit). Idempotent je Anfrage, Fassung und Erinnerung."""
    from app.services import approval_service

    now = now or datetime.now(UTC)
    counts = {"requests": 0, "notifications": 0}
    local = now.astimezone(SWISS_TZ)
    if not REMINDER_FROM_HOUR <= local.hour < REMINDER_UNTIL_HOUR:
        return counts
    ids = [(row.id, row.tenant_id) for row in approval_service.due_reminders(db, now=now)]
    db.commit()  # Kandidaten ohne Sperre; jede Anfrage einzeln (ein Fehler hält die übrigen Mandanten nicht auf)
    for request_id, tenant_id in ids:
        try:
            with tenant_scope(db, tenant_id):
                request = approval_service.lock_due(db, request_id, now=now)
                if request is None:
                    db.commit()
                    continue
                recipients = approval_service.deciders(db, request)
                approval_service.mark_reminded(db, request, now=now)
                counts["requests"] += 1
                if recipients:
                    counts["notifications"] += publish(
                        db, kind="approval.reminder", tenant_id=request.tenant_id, recipient_ids=recipients, subject_id=request.id,
                        payload={"revision": request.revision, "count": request.reminder_count},
                        dedupe=f"{request.id}:{request.revision}:{request.reminder_count}",
                    )
                db.commit()
        except Exception as exc:  # noqa: BLE001 - diese Anfrage beim nächsten Lauf erneut, die übrigen laufen weiter
            db.rollback()
            from app.core.error_log import record_system_error

            record_system_error(db, exc=exc, tenant_id=tenant_id)
            counts["errors"] = counts.get("errors", 0) + 1
    return counts
