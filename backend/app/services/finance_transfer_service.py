"""Buchübergreifende Umbuchung / Innentransfer (Paket 5, hocX 1.18).

Geld von Buch A nach Buch B ist **zwei verknüpfte Buchungen** (Entscheid 16.12.: «buchübergreifende
Umbuchung = zwei verknüpfte Buchungen»): je eine einfache Buchung (``finance_transaction``) pro Buch
über das System-Umbuchungskonto («transfer», ``clearing``) ihres Buchs, beide mit derselben
``transfer_group`` (UUID). Betrag nur in Rappen (Ganzzahl, Qualitätsregel Finanzen): das Bein OUT
bucht ``-Betrag`` auf das Geldkonto in A, das Bein IN ``+Betrag`` auf das Geldkonto in B. Die Summe
über die Gruppe ist damit immer 0 (unabhängig nachgerechnet, ``transfer_consistency``).

Atomar: beide Beine werden zusammen angelegt (``db.flush`` löst beide Spiegel-Trigger aus; schlägt eine
Jahressperre je Buch oder eine Buch-Prüfung an, scheitert die ganze Umbuchung - kein halber Stand).
Die Jahressperre je Buch wird vorher für BEIDE Bücher geprüft. ``reverse_transfer`` storniert beide
Beine (Gegenbuchung je Buch im offenen Jahr), ebenfalls atomar.

Keine Datenbankfunktion/Trigger: die Gruppen-Invariante (Summe = 0 über genau zwei Bücher) ist
zeilen-/tabellenübergreifend und wird - wie die Journal-Geld-Konsistenz (``journal_service``) - vom
Dienst atomar hergestellt und vom Integritätslauf (``ledger_service.verify``) geprüft.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, FinanceBook, FinanceTransaction, LedgerAccount
from app.services import fiscal_year_service, ledger_service, public_id_service

# Obergrenze wie in anderen Finanzwegen (Rappen): schützt vor Überlauf/Tippfehlern, nicht fachlich.
MAX_TRANSFER_RAPPEN = 10**13  # ~ 100 Mrd. in der Anzeigewährung


class TransferError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 404/409/422 mit ``code``, Oberfläche übersetzt
    ``finances.transfer.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class TransferResult:
    transfer_group: uuid.UUID
    out_tx: FinanceTransaction
    in_tx: FinanceTransaction


@dataclass
class TransferReversalResult:
    transfer_group: uuid.UUID
    reversals: list[FinanceTransaction]


def _resolve_money_account(db: Session, tenant_id: int, public_id: uuid.UUID) -> FinanceAccount:
    """Geldkonto (Kasse/Bank) mandanten-scoped auflösen; fremd/unbekannt = dieselbe Ablehnung."""
    account = public_id_service.get_by_public_id(db, FinanceAccount, public_id, tenant_id=tenant_id)
    if account is None:
        raise TransferError("Geldkonto nicht gefunden", code="account_not_found")
    return account


def _require_account_in_book(
    db: Session, tenant_id: int, account: FinanceAccount, book_public_id: uuid.UUID, *, code: str
) -> None:
    """Buch-Konto-Treue (autoritativ): das vom Aufrufer angegebene Buch muss mandanten-scoped
    existieren UND exakt das Buch des Kontos sein. Weil das tatsächlich gebuchte Buch aus dem Konto
    stammt (``account.book_id``), verhindert dieser Abgleich, dass ein veraltetes oder fremdes Konto -
    etwa nach einem Buchwechsel im Formular, während die neue Kontoliste noch lädt - im falschen Buch
    landet. Fremdes/unbekanntes Buch und Nichtübereinstimmung ergeben dieselbe Ablehnung (kein
    Existenz-Orakel); die Oberfläche kann nichts daran vorbei buchen (422)."""
    book = public_id_service.get_by_public_id(db, FinanceBook, book_public_id, tenant_id=tenant_id)
    if book is None or book.id != account.book_id:
        raise TransferError("Das Konto gehört nicht zum angegebenen Buch.", code=code)


def _transfer_category_id(db: Session, book_id: int) -> int:
    """System-Umbuchungskonto («transfer», clearing) des Buchs; legt den Kontenrahmen bei Bedarf an."""
    ledger_service.ensure_chart(db, book_id)
    account_id = db.scalar(
        select(LedgerAccount.id).where(
            LedgerAccount.book_id == book_id, LedgerAccount.template_key == "transfer"
        )
    )
    if account_id is None:
        raise TransferError("Umbuchungskonto fehlt", code="transfer_account_missing")
    return int(account_id)


def create_transfer(
    db: Session, tenant_id: int, *, actor_user_id: int, amount_rappen: int, from_account_id: uuid.UUID,
    to_account_id: uuid.UUID, from_book_id: uuid.UUID, to_book_id: uuid.UUID, on: date, description: str,
) -> TransferResult:
    """Innentransfer anlegen: zwei verknüpfte Buchungen (OUT in A, IN in B), gleicher Betrag in Rappen,
    gleiche ``transfer_group``. Alles erst prüfen, dann schreiben (kein halber Stand).

    ``from_book_id``/``to_book_id`` ist das vom Aufrufer gewählte Buch je Seite. Es MUSS zum Buch des
    jeweiligen Kontos passen (``_require_account_in_book``), sonst wird abgelehnt: das verhindert
    autoritativ, dass ein veraltetes/fremdes Konto im falschen Buch gebucht wird (das tatsächliche Buch
    stammt aus dem Konto)."""
    if amount_rappen <= 0:
        raise TransferError("Der Betrag muss grösser als null sein.", code="amount_not_positive")
    if amount_rappen > MAX_TRANSFER_RAPPEN:
        raise TransferError("Der Betrag ist zu gross.", code="amount_too_large")
    if not description or not description.strip():
        raise TransferError("Ein Text fehlt.", code="description_required")

    from_account = _resolve_money_account(db, tenant_id, from_account_id)
    to_account = _resolve_money_account(db, tenant_id, to_account_id)
    # Buch-Konto-Treue zuerst: ein nach einem Buchwechsel stehengebliebenes Konto wird hier abgefangen,
    # bevor irgendetwas gebucht wird (Von-Konto<->Von-Buch, Nach-Konto<->Nach-Buch).
    _require_account_in_book(db, tenant_id, from_account, from_book_id, code="from_account_book_mismatch")
    _require_account_in_book(db, tenant_id, to_account, to_book_id, code="to_account_book_mismatch")
    return book_transfer(db, from_account=from_account, to_account=to_account, amount_rappen=amount_rappen, on=on,
                         description=description)


def book_transfer(
    db: Session, *, from_account: FinanceAccount, to_account: FinanceAccount, amount_rappen: int, on: date,
    description: str,
) -> TransferResult:
    """Innentransfer zwischen zwei schon mandanten-scoped aufgelösten Geldkonten (Dialog und automatischer Innentransfer
    des Bankabgleichs, 1.19 C2): dieselben Prüfungen und dieselbe Buchung wie ``create_transfer``."""
    check_transfer(db, from_account=from_account, to_account=to_account, amount_rappen=amount_rappen, on=on,
                   description=description)
    transfer_group = uuid.uuid4()
    amount = Decimal(amount_rappen) / Decimal(100)
    text = description.strip()
    out_tx = FinanceTransaction(
        account_id=from_account.id, book_id=from_account.book_id, amount=-amount, description=text,
        transaction_date=on, category_id=_transfer_category_id(db, from_account.book_id), transfer_group=transfer_group,
    )
    in_tx = FinanceTransaction(
        account_id=to_account.id, book_id=to_account.book_id, amount=amount, description=text,
        transaction_date=on, category_id=_transfer_category_id(db, to_account.book_id), transfer_group=transfer_group,
    )
    db.add(out_tx)
    db.add(in_tx)
    db.flush()  # beide Beine; die Spiegel-Trigger buchen ins Hauptbuch und prüfen Buch/Jahr (HX003/HX001)
    return TransferResult(transfer_group, out_tx, in_tx)


def check_transfer(
    db: Session, *, from_account: FinanceAccount, to_account: FinanceAccount, amount_rappen: int, on: date,
    description: str,
) -> None:
    """Alle Prüfungen eines Innentransfers ohne zu schreiben (der Bankabgleich prüft vor der Zahlung, damit nie ein
    halber Stand entsteht). ``TransferError`` mit ``code`` bei Ablehnung."""
    if amount_rappen <= 0:
        raise TransferError("Der Betrag muss grösser als null sein.", code="amount_not_positive")
    if amount_rappen > MAX_TRANSFER_RAPPEN:
        raise TransferError("Der Betrag ist zu gross.", code="amount_too_large")
    if not description or not description.strip():
        raise TransferError("Ein Text fehlt.", code="description_required")
    if from_account.tenant_id != to_account.tenant_id:
        raise TransferError("Geldkonto nicht gefunden", code="account_not_found")
    if from_account.id == to_account.id:
        raise TransferError("Von- und Nach-Konto müssen verschieden sein.", code="same_account")
    if from_account.book_id == to_account.book_id:
        # Umbuchung innerhalb eines Buchs läuft über zwei normale Kassenbuch-Buchungen, nicht hier.
        raise TransferError("Von- und Nach-Buch müssen verschieden sein.", code="same_book")
    if (from_account.currency_label or "CHF") != (to_account.currency_label or "CHF"):
        raise TransferError("Beide Konten müssen dieselbe Währung haben.", code="cross_currency")

    # Kein Transfer in/aus einem archivierten Buch (es fiele aus der Konsolidierung → Geld verliesse
    # unbemerkt den Kreis). Beide Bücher vorab prüfen.
    for book_id in (from_account.book_id, to_account.book_id):
        if db.scalar(select(FinanceBook.is_archived).where(FinanceBook.id == book_id)):
            raise TransferError("Ein archiviertes Buch kann nicht umbuchen.", code="book_archived")

    # Jahressperre je Buch für BEIDE Bücher vorab prüfen (der Trigger HX001 ist der Rückfall).
    for book_id in (from_account.book_id, to_account.book_id):
        label = fiscal_year_service.closed_year_for(db, book_id, on)
        if label is not None:
            raise TransferError(
                f"Das Geschäftsjahr {label} ist abgeschlossen; Umbuchung nicht möglich.", code="fiscal_year_closed"
            )


def _origin_legs(db: Session, tenant_id: int, transfer_group: uuid.UUID) -> list[FinanceTransaction]:
    """Die beiden ursprünglichen Beine einer Gruppe (keine Stornos), mandanten-scoped und gesperrt."""
    return list(
        db.scalars(
            select(FinanceTransaction)
            .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
            .where(
                FinanceTransaction.transfer_group == transfer_group,
                FinanceAccount.tenant_id == tenant_id,
                FinanceTransaction.reversal_of_id.is_(None),
            )
            .with_for_update(of=FinanceTransaction)
            .order_by(FinanceTransaction.id)
        )
    )


def reverse_transfer(
    db: Session, tenant_id: int, *, actor_user_id: int, transfer_group: uuid.UUID, reason: str, today: date,
    from_bank_undo: bool = False,
) -> TransferReversalResult:
    """Beide Beine stornieren (Gegenbuchung je Buch, Verweis + Begründung, im offenen Jahr des Buchs).
    Die Originale bleiben unverändert (auch in einem abgeschlossenen Jahr). Atomar: beide oder keine.
    Eine Umbuchung, die der Kontoauszug-Abgleich automatisch gebucht hat (1.19 C2), storniert nur dessen «Rückgängig»
    (``from_bank_undo``) - sonst stimmte das Bankkonto nicht mehr mit dem Auszug und die Zeile bliebe gebucht."""
    legs = _origin_legs(db, tenant_id, transfer_group)
    if not legs:
        raise TransferError("Umbuchung nicht gefunden", code="transfer_not_found")
    if not from_bank_undo:
        from app.models.entities import BankStatementLine

        leg_ids = [int(leg.id) for leg in legs]
        if db.scalar(select(BankStatementLine.id).where(
            BankStatementLine.tenant_id == tenant_id, BankStatementLine.status == "booked",
            BankStatementLine.booked_transaction_ids.overlap(leg_ids),
        ).limit(1)) is not None:
            raise TransferError("Diese Umbuchung gehört zu einem Kontoauszug; dort «Rückgängig» wählen.",
                                code="bank_line_transfer")
    for leg in legs:
        if db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.reversal_of_id == leg.id)) is not None:
            raise TransferError("Diese Umbuchung ist schon storniert.", code="already_reversed")
    reversals: list[FinanceTransaction] = []
    for leg in legs:
        on = fiscal_year_service.booking_date_in_open_year(db, tenant_id, leg.book_id, today)
        reversal = FinanceTransaction(
            account_id=leg.account_id, book_id=leg.book_id, amount=-Decimal(leg.amount), description=leg.description,
            transaction_date=on, category_id=leg.category_id, reversal_of_id=leg.id, reversal_reason=reason,
            project_id=leg.project_id,  # Storno = Projekt des Originals (hocx_finance_tx_project, 1.19 P3)
            transfer_group=transfer_group,
        )
        db.add(reversal)
        reversals.append(reversal)
    db.flush()
    return TransferReversalResult(transfer_group, reversals)


@dataclass
class TransferGroupMismatch:
    transfer_group: uuid.UUID
    net_rappen: int
    book_count: int
    leg_count: int


def transfer_consistency(db: Session, tenant_id: int) -> list[TransferGroupMismatch]:
    """Qualitätsregel Finanzen (Invariante): je ``transfer_group`` muss die Summe aller Beine (inkl.
    Stornos) in Rappen exakt 0 ergeben und genau zwei Bücher betreffen. Eine Abweichung darf nie
    vorkommen (Integritätslauf ``ledger_service.verify``, Tests)."""
    rows = db.execute(
        select(
            FinanceTransaction.transfer_group,
            func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0),
            func.count(func.distinct(FinanceTransaction.book_id)),
            func.count(),
        )
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceTransaction.transfer_group.is_not(None), FinanceAccount.tenant_id == tenant_id)
        .group_by(FinanceTransaction.transfer_group)
    ).all()
    mismatches: list[TransferGroupMismatch] = []
    for transfer_group, net, books, legs in rows:
        if int(net) != 0 or int(books) != 2:
            mismatches.append(TransferGroupMismatch(transfer_group, int(net), int(books), int(legs)))
    return mismatches
