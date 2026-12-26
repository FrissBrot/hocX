from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import BigInteger, any_, bindparam, case, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.models.project_entities import Project
from app.models.entities import (
    AttendanceFine,
    Event,
    FinanceAccount,
    FinanceBook,
    FinanceDecision,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    Protocol,
    TaskPackage,
    Tenant,
    TodoFine,
)
from app.repositories.protocol_repository import ProtocolRepository
from app.services import fiscal_year_service, public_id_service
from app.schemas.finance import (
    FinanceAccountCreate,
    FinanceAccountRead,
    FinanceAccountUpdate,
    FinanceTransactionCreate,
    FinanceTransactionRead,
    FinanceTransactionUpdate,
)


class FinanceConflictError(ValueError):
    """Erwartete, kuratierte Ablehnung einer Finanzmutation (Route: 409).

    ``code`` erlaubt der Oberfläche eine übersetzte Meldung (finances.errors.<code>):
    ``fine_transaction`` (Buchung einer einkassierten Präsenz-Busse), ``todo_fine_transaction``
    (Buchung einer einkassierten Pendenzen-Busse), ``protocol_finalized`` (Buchung eines
    abgeschlossenen Protokolls), ``account_not_empty`` (Konto mit Buchungen/Bussen)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class FinanceAccountGoneError(ValueError):
    """Das Konto wurde von einem gleichzeitigen Request gelöscht (Route: 404 wie unbekannt).
    ValueError = erwartete, kuratierte Ablehnung, landet nicht im Fehlerprotokoll."""


# Gründe, warum eine Buchung nicht direkt geändert oder gelöscht werden darf (locked_reason)
LOCK_FINE = "fine_transaction"
LOCK_TODO_FINE = "todo_fine_transaction"
LOCK_PROTOCOL = "protocol_finalized"
# 1.13: Geschäftsjahr abgeschlossen (Korrektur nur per Storno), storniert bzw. selbst ein Storno
LOCK_FISCAL_YEAR = "fiscal_year_closed"
LOCK_REVERSED = "reversed"
LOCK_REVERSAL = "reversal"
# F2 (1710): einfache Buchung einer Journalbuchung (Geldkonto-Zeile). Im Kassenbuch nur lesbar
# («Journalbuchung Nr. n», Nummer in locked_detail); geändert/storniert wird sie nur über das Journal.
LOCK_JOURNAL = "journal_entry"
# Paket 5 (1910): ein Bein einer buchübergreifenden Umbuchung (transfer_group). Einzeln nicht
# änder-/lösch-/stornierbar - sonst liefe das Paar auseinander; Storno nur über die Umbuchung (beide Beine).
LOCK_TRANSFER = "transfer_leg"
# 1.19 GP6 (2100): Buchung einer Zahlung an eine Lieferantenrechnung (inkl. Rückbuchung und Neuaufteilung). Einzeln nicht
# änder-/lösch-/stornierbar - sonst liefen Rechnung (bezahlt) und Kreditoren/Aufwand auseinander; nur über die Rechnung
# («Zahlung rückgängig») bzw. den Bankabgleich.
LOCK_SUPPLIER_PAYMENT = "supplier_invoice_payment"
# 1.19 Altfehler (2190): Buchung einer Kundenzahlung an eine Rechnung (inkl. Rückbuchung, Neuaufteilung, Altbestand über
# finance_transaction_id). Einzeln nicht änder-/lösch-/stornierbar - sonst liefen Rechnung (bezahlt) und Kasse/Debitoren
# auseinander; rückgängig nur über den Bankabgleich bzw. die Rechnung.
LOCK_INVOICE_PAYMENT = "invoice_payment"
# 1.19 Ü (2330): Eingangs- und Auflösungsbuchungen eines Guthabens (Vorauszahlungen) - nur über das Guthaben bzw. den
# Bankabgleich, sonst liefen «Vorauszahlungen» und offene Guthaben auseinander.
LOCK_CREDIT_BALANCE = "credit_balance"


def to_rappen(amount: Decimal | float | int | None) -> int:
    """Betrag (Numeric(15,2)) → Rappen, kaufmännisch gerundet (Werte haben ohnehin 2 Stellen)."""
    if amount is None:
        return 0
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class FinanceRepository:
    # ── Accounts ──────────────────────────────────────────────────────────────

    @staticmethod
    def _book_of_account(db: Session, account_id: int) -> int | None:
        return db.scalar(select(FinanceAccount.book_id).where(FinanceAccount.id == account_id))

    def list_accounts(self, db: Session, tenant_id: int, book_id: int | None = None) -> list[FinanceAccountRead]:
        tx_agg = (
            select(
                FinanceTransaction.account_id.label("account_id"),
                func.sum(FinanceTransaction.amount).label("balance"),
                func.count(FinanceTransaction.id).label("transaction_count"),
            )
            .group_by(FinanceTransaction.account_id)
            .subquery()
        )
        fine_agg = (
            select(
                AttendanceFine.account_id.label("account_id"),
                func.sum(AttendanceFine.amount).label("provisional"),
            )
            .where(AttendanceFine.status == "pending")
            .group_by(AttendanceFine.account_id)
            .subquery()
        )
        # Offene Pendenzen-Bussen werden beim Einkassieren auf dasselbe Konto gebucht und zählen
        # deshalb ebenfalls zum provisorischen (ausstehenden) Betrag.
        todo_fine_agg = (
            select(
                TodoFine.account_id.label("account_id"),
                func.sum(TodoFine.amount).label("provisional"),
            )
            .where(TodoFine.status == "pending", TodoFine.tenant_id == tenant_id)
            .group_by(TodoFine.account_id)
            .subquery()
        )
        org_currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id))
        account_rows = (
            select(
                FinanceAccount,
                func.coalesce(tx_agg.c.balance, 0).label("balance"),
                func.coalesce(tx_agg.c.transaction_count, 0).label("transaction_count"),
                (func.coalesce(fine_agg.c.provisional, 0) + func.coalesce(todo_fine_agg.c.provisional, 0)).label("provisional"),
            )
            .outerjoin(tx_agg, tx_agg.c.account_id == FinanceAccount.id)
            .outerjoin(fine_agg, fine_agg.c.account_id == FinanceAccount.id)
            .outerjoin(todo_fine_agg, todo_fine_agg.c.account_id == FinanceAccount.id)
            .where(FinanceAccount.tenant_id == tenant_id)
            .order_by(FinanceAccount.name)
        )
        if book_id is not None:
            account_rows = account_rows.where(FinanceAccount.book_id == book_id)
        rows = db.execute(account_rows).all()
        return [
            FinanceAccountRead(
                id=row.FinanceAccount.public_id,
                name=row.FinanceAccount.name,
                currency_label=row.FinanceAccount.currency_label,
                is_foreign_currency=row.FinanceAccount.currency_label != org_currency,
                description=row.FinanceAccount.description,
                balance=row.balance,
                provisional_balance=row.provisional,
                transaction_count=int(row.transaction_count),
                created_at=row.FinanceAccount.created_at,
            )
            for row in rows
        ]

    def get_account(self, db: Session, account_id: int, tenant_id: int) -> FinanceAccountRead | None:
        account = db.scalar(
            select(FinanceAccount).where(
                FinanceAccount.id == account_id,
                FinanceAccount.tenant_id == tenant_id,
            )
        )
        if account is None:
            return None
        return self._account_with_balance(db, account)

    def get_account_by_public_id(self, db: Session, public_id: uuid.UUID, *, tenant_id: int) -> FinanceAccountRead | None:
        account = public_id_service.get_by_public_id(db, FinanceAccount, public_id, tenant_id=tenant_id)
        if account is None:
            return None
        return self._account_with_balance(db, account)

    def create_account(self, db: Session, tenant_id: int, book_id: int, payload: FinanceAccountCreate) -> FinanceAccountRead:
        # Die Währung gilt für den ganzen Verein (tenant.finance_currency, Mandanten-Einstellungen)
        # FOR SHARE: eine gleichzeitige Währungsänderung (finance_settings.py, sperrt dieselbe Zeile)
        # wird abgewartet bzw. wartet bis nach diesem Commit - sonst bliebe das neue Konto auf der
        # alten Währung stehen.
        currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id).with_for_update(read=True)) or "CHF"
        account = FinanceAccount(
            tenant_id=tenant_id,
            book_id=book_id,  # Finanzbuch (FB, 1730): das Geldkonto gehört zum aktiven Buch
            name=payload.name,
            # Fremdwährungskonto (1.13): eigene Währung, läuft in der Auswertung separat (keine Umrechnung)
            currency_label=payload.currency_label or currency,
            description=payload.description,
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        return self._account_with_balance(db, account)

    def update_account(self, db: Session, account_id: int, tenant_id: int, payload: FinanceAccountUpdate) -> FinanceAccountRead | None:
        # Zeilensperre: wird das Konto gerade gelöscht, wartet dieser Request und findet es danach
        # nicht mehr (None → 404) statt mit einem UPDATE ins Leere zu laufen.
        account = db.scalar(
            select(FinanceAccount)
            .where(
                FinanceAccount.id == account_id,
                FinanceAccount.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if account is None:
            return None
        if payload.currency_label is not None and payload.currency_label != account.currency_label:
            # Währung nur ohne Buchungen ändern: sonst änderte sich nachträglich, in welchem Abschnitt
            # (Organisations-/Fremdwährung) frühere, evtl. abgeschlossene Jahre ausgewertet werden
            if db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.account_id == account.id).limit(1)) is not None:
                raise FinanceConflictError("Die Währung eines Kontos mit Buchungen lässt sich nicht ändern.", code="currency_locked")
            org_currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id))
            if payload.currency_label != org_currency and self._used_for_fines(db, account.id):
                # Bussen nur in der Organisationswährung (1.13): Bussen-Konto nicht zur Fremdwährung machen
                raise FinanceConflictError("Das Konto ist ein Bussen-Konto.", code="foreign_currency_account")
            account.currency_label = payload.currency_label
        if payload.name is not None:
            account.name = payload.name
        # Beschreibung: ein ausdrücklich gesendetes null/"" leert sie (nicht gesendet = unverändert)
        if "description" in payload.model_fields_set:
            account.description = (payload.description or "").strip() or None
        db.commit()
        db.refresh(account)
        return self._account_with_balance(db, account)

    def delete_account(self, db: Session, account_id: int, tenant_id: int) -> bool:
        # Zeilensperre: eine gleichzeitige Buchung (FK auf das Konto) wartet bis nach dem Löschen
        # bzw. die Zählung unten sieht sie - sonst nähme das CASCADE sie unbemerkt mit.
        account = db.scalar(
            select(FinanceAccount)
            .where(
                FinanceAccount.id == account_id,
                FinanceAccount.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if account is None:
            return False
        # Audit MAIN-BE-009: Buchungen und Bussen hängen per ON DELETE CASCADE am Konto - ein
        # Löschen hätte die ganze Finanzhistorie (auch abgeschlossener Protokolle) mitgenommen.
        transaction_count = db.scalar(select(func.count()).select_from(FinanceTransaction).where(FinanceTransaction.account_id == account.id)) or 0
        fine_count = db.scalar(select(func.count()).select_from(AttendanceFine).where(AttendanceFine.account_id == account.id)) or 0
        fine_count += db.scalar(select(func.count()).select_from(TodoFine).where(TodoFine.account_id == account.id)) or 0
        if transaction_count or fine_count:
            raise FinanceConflictError(
                f"Das Konto hat noch {transaction_count} Buchung(en) und {fine_count} Busse(n) und kann nicht gelöscht werden.",
                code="account_not_empty",
            )
        db.delete(account)
        db.commit()
        return True

    def balance_as_of(self, db: Session, account_id: int, as_of=None) -> float:
        statement = select(func.coalesce(func.sum(FinanceTransaction.amount), 0)).where(FinanceTransaction.account_id == account_id)
        if as_of is not None:
            statement = statement.where(FinanceTransaction.transaction_date <= as_of)
        return float(db.scalar(statement) or 0)

    def period_summary(
        self, db: Session, account_id: int, year: int | None = None, *, period: tuple[date, date] | None = None,
        event_id: int | None = None,
    ) -> dict:
        """Jahressicht eines Kontos: Einnahmen, Ausgaben, Saldo am Anfang/Ende des Zeitraums, die
        Kalenderjahre mit Buchungen und (1.13) die Geschäftsjahre mit Buchungen dieses Kontos (für
        die Auswahl). ``period`` (Geschäftsjahr) geht vor ``year``; ohne beides die ganze Historie."""
        amount = FinanceTransaction.amount
        conditions = [FinanceTransaction.account_id == account_id]
        # Filter «Termin» (1.16): Summen und Saldi nur über die Buchungen dieses Termins
        if event_id is not None:
            conditions.append(FinanceTransaction.event_id == event_id)
        base = list(conditions)
        opening = Decimal(0)
        if period is None and year is not None:
            period = (date(year, 1, 1), date(year, 12, 31))
        if period is not None:
            start, end = period
            conditions += [FinanceTransaction.transaction_date >= start, FinanceTransaction.transaction_date <= end]
            opening = Decimal(db.scalar(
                select(func.coalesce(func.sum(amount), 0)).where(*base, FinanceTransaction.transaction_date < start)
            ) or 0)
        row = db.execute(
            select(
                func.coalesce(func.sum(case((amount > 0, amount), else_=0)), 0).label("income"),
                func.coalesce(func.sum(case((amount < 0, amount), else_=0)), 0).label("expenses"),
                func.count(FinanceTransaction.id).label("count"),
            ).where(*conditions)
        ).one()
        years = [
            int(value)
            for value in db.scalars(
                select(func.distinct(func.extract("year", FinanceTransaction.transaction_date)))
                .where(FinanceTransaction.account_id == account_id)
            )
            if value is not None
        ]
        income, expenses = Decimal(row.income), Decimal(row.expenses)
        book_id = self._book_of_account(db, account_id)
        fiscal_years = db.execute(
            select(FiscalYear.public_id, FiscalYear.label, FiscalYear.start_date, FiscalYear.end_date, FiscalYear.status)
            .where(
                FiscalYear.book_id == book_id,
                select(FinanceTransaction.id).where(
                    FinanceTransaction.account_id == account_id,
                    FinanceTransaction.transaction_date >= FiscalYear.start_date,
                    FinanceTransaction.transaction_date <= FiscalYear.end_date,
                ).exists(),
            )
            .order_by(FiscalYear.start_date.desc())
        ).all() if book_id is not None else []
        return {
            "fiscal_years": [
                {"id": fy.public_id, "label": fy.label, "start_date": fy.start_date, "end_date": fy.end_date, "status": fy.status}
                for fy in fiscal_years
            ],
            "year": year,
            "income": income,
            "expenses": expenses,
            "net": income + expenses,
            "opening_balance": opening,
            "closing_balance": opening + income + expenses,
            "transaction_count": int(row.count),
            "years": sorted(set(years), reverse=True),
        }

    def _account_with_balance(self, db: Session, account: FinanceAccount) -> FinanceAccountRead:
        result = db.execute(
            select(
                func.coalesce(func.sum(FinanceTransaction.amount), 0).label("balance"),
                func.count(FinanceTransaction.id).label("count"),
            ).where(FinanceTransaction.account_id == account.id)
        ).one()
        prov_result = db.execute(
            select(func.coalesce(func.sum(AttendanceFine.amount), 0).label("provisional"))
            .where(AttendanceFine.account_id == account.id, AttendanceFine.status == "pending")
        ).one()
        todo_provisional = db.scalar(
            select(func.coalesce(func.sum(TodoFine.amount), 0))
            .where(TodoFine.account_id == account.id, TodoFine.status == "pending", TodoFine.tenant_id == account.tenant_id)
        ) or 0
        return FinanceAccountRead(
            id=account.public_id,
            name=account.name,
            currency_label=account.currency_label,
            is_foreign_currency=account.currency_label != db.scalar(select(Tenant.finance_currency).where(Tenant.id == account.tenant_id)),
            description=account.description,
            balance=result.balance,
            provisional_balance=Decimal(prov_result.provisional or 0) + Decimal(todo_provisional),
            transaction_count=result.count,
            created_at=account.created_at,
        )

    # ── Transactions ──────────────────────────────────────────────────────────

    def list_transactions(
        self, db: Session, account_id: int, skip: int = 0, limit: int | None = 50, *, year: int | None = None,
        period: tuple[date, date] | None = None, only_ids: set[int] | None = None, event_id: int | None = None,
        project_id: int | None = None,
    ) -> list[FinanceTransactionRead]:
        """Buchungen eines Kontos, neueste zuerst. ``only_ids``: genau diese Buchungen (Protokoll-
        Finanzblock), ohne Seitenlimit - sonst fehlten bei vielen Buchungen die älteren (F-362).
        ``event_id`` (intern, 1.16): nur Buchungen dieses Termins (Filter «Termin» der Kasse)."""
        # Running balance must reflect the account's full chronological history, not just
        # the current page, so it's computed as a window function over all of the account's
        # transactions before the outer query applies the newest-first pagination (and the
        # optional year filter - the balance stays the real one, not one starting at 0).
        running_balance = func.sum(FinanceTransaction.amount).over(
            order_by=(FinanceTransaction.transaction_date, FinanceTransaction.id)
        )
        ranked = (
            select(FinanceTransaction.id.label("tx_id"), running_balance.label("running_balance"))
            .where(FinanceTransaction.account_id == account_id)
            .subquery()
        )
        statement = (
            select(FinanceTransaction, ranked.c.running_balance)
            .join(ranked, ranked.c.tx_id == FinanceTransaction.id)
        )
        if period is None and year is not None:
            period = (date(year, 1, 1), date(year, 12, 31))
        if period is not None:
            statement = statement.where(FinanceTransaction.transaction_date >= period[0], FinanceTransaction.transaction_date <= period[1])
        if event_id is not None:
            statement = statement.where(FinanceTransaction.event_id == event_id)
        if project_id is not None:
            # Filter «Projekt» (1.19 P3): Kassenbuch-Buchungen mit diesem Projekt (die Projektrechnung liest
            # zusätzlich Journalzeilen, project_finance_service)
            statement = statement.where(FinanceTransaction.project_id == project_id)
        if only_ids is not None:
            # als ein Array-Parameter: auch zehntausende IDs bleiben ein gebundener Wert
            statement = statement.where(FinanceTransaction.id == any_(bindparam("only_ids", sorted(only_ids), type_=ARRAY(BigInteger))))
        statement = statement.order_by(FinanceTransaction.transaction_date.desc(), FinanceTransaction.id.desc()).offset(skip)
        if limit is not None:
            statement = statement.limit(limit)
        rows = db.execute(statement).all()
        # public_ids gesammelt auflösen statt pro Zeile (Audit MAIN-BE-017).
        account_public_ids = public_id_service.resolve_public_ids(db, FinanceAccount, [account_id])
        protocol_public_ids = public_id_service.resolve_public_ids(
            db, Protocol, list({row.FinanceTransaction.protocol_id for row in rows if row.FinanceTransaction.protocol_id is not None})
        )
        event_public_ids = public_id_service.resolve_public_ids(
            db, Event, list({row.FinanceTransaction.event_id for row in rows if row.FinanceTransaction.event_id is not None})
        )
        locks = self._lock_reasons(db, [row.FinanceTransaction for row in rows])
        links = self._links(db, [row.FinanceTransaction for row in rows])
        return [
            self._tx_read(
                db,
                row.FinanceTransaction,
                running_balance=row.running_balance,
                account_public_ids=account_public_ids,
                protocol_public_ids=protocol_public_ids,
                event_public_ids=event_public_ids,
                lock=locks.get(row.FinanceTransaction.id),
                links=links.get(row.FinanceTransaction.id),
            )
            for row in rows
        ]

    def fine_names_by_public_id(self, db: Session, account_id: int, public_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Buchung (public_id) → Name der gebüssten Person, für die Maskierung ohne
        ``reports.personal`` (fine_name_masking). Unabhängig vom Sperrgrund der Buchung."""
        from app.services.fine_name_masking import fine_names_by_transaction

        if not public_ids:
            return {}
        internal = dict(db.execute(
            select(FinanceTransaction.id, FinanceTransaction.public_id).where(
                FinanceTransaction.account_id == account_id, FinanceTransaction.public_id.in_(public_ids)
            )
        ).all())
        names = fine_names_by_transaction(db, list(internal))
        return {internal[tx_id]: name for tx_id, name in names.items()}

    def _lock_reasons(self, db: Session, transactions: list[FinanceTransaction]) -> dict[int, tuple[str, str | None]]:
        """Je gesperrter Buchung (Grund, Hinweis): Busse/Pendenzen-Busse (Name der Person) oder
        abgeschlossenes Protokoll (Protokollnummer). Gesammelt, eine Abfrage je Art."""
        ids = [tx.id for tx in transactions]
        if not ids:
            return {}
        locks: dict[int, tuple[str, str | None]] = {}
        # Abgeschlossenes Geschäftsjahr zuerst: dort hilft nur noch ein Storno. Die Buchungen gehören
        # alle zu einem Konto (list_transactions/einzelne tx) → dessen Buch bestimmt die Jahressperre.
        book_id = self._book_of_account(db, transactions[0].account_id)
        until = fiscal_year_service.closed_until(db, book_id) if book_id is not None else None
        if until is not None:
            for tx in transactions:
                if tx.transaction_date <= until:
                    locks[tx.id] = (LOCK_FISCAL_YEAR, fiscal_year_service.closed_label_for(db, book_id, tx.transaction_date, until))
        protocol_ids = {tx.protocol_id for tx in transactions if tx.protocol_id is not None}
        if protocol_ids:
            finalized = {
                row.id: row.protocol_number
                for row in db.execute(
                    select(Protocol.id, Protocol.protocol_number).where(Protocol.id.in_(protocol_ids), Protocol.status == "abgeschlossen")
                )
            }
            for tx in transactions:
                if tx.protocol_id in finalized:
                    locks.setdefault(tx.id, (LOCK_PROTOCOL, finalized[tx.protocol_id]))
        # Rückerstattung einer Busse (0880): gehört zur Busse, nicht direkt lösch-/änderbar
        for row in db.execute(
            select(AttendanceFine.refund_transaction_id, AttendanceFine.participant_name_snapshot).where(AttendanceFine.refund_transaction_id.in_(ids))
        ):
            locks.setdefault(row.refund_transaction_id, (LOCK_FINE, row.participant_name_snapshot))
        for row in db.execute(
            select(TodoFine.refund_transaction_id, TodoFine.participant_name_snapshot).where(TodoFine.refund_transaction_id.in_(ids))
        ):
            locks.setdefault(row.refund_transaction_id, (LOCK_TODO_FINE, row.participant_name_snapshot))
        for row in db.execute(
            select(AttendanceFine.collected_transaction_id, AttendanceFine.participant_name_snapshot).where(AttendanceFine.collected_transaction_id.in_(ids))
        ):
            locks.setdefault(row.collected_transaction_id, (LOCK_FINE, row.participant_name_snapshot))
        for row in db.execute(
            select(TodoFine.collected_transaction_id, TodoFine.participant_name_snapshot).where(TodoFine.collected_transaction_id.in_(ids))
        ):
            locks.setdefault(row.collected_transaction_id, (LOCK_TODO_FINE, row.participant_name_snapshot))
        # Paket 5: jedes Bein einer buchübergreifenden Umbuchung - inkl. der Storno-Beine - ist einzeln
        # nicht änder-/lösch-/stornierbar, sonst liefe das Paar auseinander (Summe über die Gruppe ≠ 0).
        # Storniert wird nur über die Umbuchung (beide Beine). Vor der LOCK_REVERSAL-Regel, damit ein
        # Storno-Bein der Umbuchung LOCK_TRANSFER trägt (nicht löschbar wie ein gewöhnliches Storno).
        for tx in transactions:
            if tx.transfer_group is not None:
                locks.setdefault(tx.id, (LOCK_TRANSFER, str(tx.transfer_group)))
        for tx_id in self._supplier_payment_tx_ids(db, ids):
            locks.setdefault(tx_id, (LOCK_SUPPLIER_PAYMENT, None))
        for tx_id, number in self._invoice_payment_tx_ids(db, ids).items():
            locks.setdefault(tx_id, (LOCK_INVOICE_PAYMENT, number))
        for tx_id in self._credit_balance_tx_ids(db, ids):
            locks.setdefault(tx_id, (LOCK_CREDIT_BALANCE, None))
        for tx in transactions:
            if tx.reversal_of_id is not None:
                locks.setdefault(tx.id, (LOCK_REVERSAL, None))
        for reversed_id in db.scalars(select(FinanceTransaction.reversal_of_id).where(FinanceTransaction.reversal_of_id.in_(ids))):
            locks.setdefault(reversed_id, (LOCK_REVERSED, None))
        # F2: zu einer Journalbuchung gehörende einfache Buchung (Nummer als Hinweis); nur über das Journal änderbar
        journal_ids = {tx.id: tx.journal_entry_id for tx in transactions if tx.journal_entry_id is not None}
        if journal_ids:
            numbers = dict(
                db.execute(
                    select(LedgerEntry.id, LedgerEntry.entry_number).where(LedgerEntry.id.in_(set(journal_ids.values())))
                ).all()
            )
            for tx_id, entry_id in journal_ids.items():
                number = numbers.get(entry_id)
                locks.setdefault(tx_id, (LOCK_JOURNAL, str(number) if number is not None else None))
        return locks

    @staticmethod
    def _supplier_payment_tx_ids(db: Session, ids: list[int]) -> set[int]:
        """IDs aus ``ids``, die zu einer Zahlung einer Lieferantenrechnung gehören (1.19 GP6)."""
        from app.models.supplier_invoice_entities import SupplierInvoicePayment

        if not ids:
            return set()
        wanted = set(ids)
        found: set[int] = set()
        for tx_ids in db.scalars(select(SupplierInvoicePayment.transaction_ids).where(SupplierInvoicePayment.transaction_ids.overlap(list(wanted)))):
            found |= wanted & set(tx_ids or [])
        return found

    @staticmethod
    def _credit_balance_tx_ids(db: Session, ids: list[int]) -> set[int]:
        """IDs aus ``ids``, die Eingangs- oder Auflösungsbuchung eines Guthabens sind (1.19 Ü)."""
        from app.models.entities import FinanceCreditBalance

        if not ids:
            return set()
        wanted = set(ids)
        found = set(db.scalars(select(FinanceCreditBalance.finance_transaction_id).where(
            FinanceCreditBalance.finance_transaction_id.in_(list(wanted)))))
        for tx_ids in db.scalars(select(FinanceCreditBalance.resolve_transaction_ids).where(
                FinanceCreditBalance.resolve_transaction_ids.overlap(list(wanted)))):
            found |= wanted & set(tx_ids or [])
        return found & wanted

    @staticmethod
    def _invoice_payment_tx_ids(db: Session, ids: list[int]) -> dict[int, str | None]:
        """IDs aus ``ids``, die zu einer Kundenzahlung gehören (2190), mit der Rechnungsnummer als Hinweis."""
        from app.models.entities import Invoice, InvoicePayment

        if not ids:
            return {}
        wanted = set(ids)
        found: dict[int, str | None] = {}
        rows = db.execute(
            select(InvoicePayment.booking_ids, InvoicePayment.finance_transaction_id, Invoice.number)
            .join(Invoice, Invoice.id == InvoicePayment.invoice_id)
            .where(InvoicePayment.booking_ids.overlap(list(wanted)) | InvoicePayment.finance_transaction_id.in_(wanted))
        )
        for booking_ids, first_id, number in rows:
            for tx_id in wanted & (set(booking_ids or []) | ({first_id} if first_id else set())):
                found.setdefault(tx_id, number)
        return found

    def _links(self, db: Session, transactions: list[FinanceTransaction]) -> dict[int, dict[str, uuid.UUID | None]]:
        """public_ids von Kategorie, Storno-Original und Storno-Gegenbuchung je Buchung (gesammelt)."""
        ids = [tx.id for tx in transactions]
        if not ids:
            return {}
        category_ids = {tx.category_id for tx in transactions if tx.category_id is not None}
        categories = public_id_service.resolve_public_ids(db, LedgerAccount, list(category_ids)) if category_ids else {}
        original_ids = {tx.reversal_of_id for tx in transactions if tx.reversal_of_id is not None}
        originals = public_id_service.resolve_public_ids(db, FinanceTransaction, list(original_ids)) if original_ids else {}
        reversed_by = {
            row.reversal_of_id: row.public_id
            for row in db.execute(
                select(FinanceTransaction.reversal_of_id, FinanceTransaction.public_id).where(FinanceTransaction.reversal_of_id.in_(ids))
            )
        }
        counterparts = self._transfer_counterparts(db, transactions)
        return {
            tx.id: {
                "category_id": categories.get(tx.category_id) if tx.category_id is not None else None,
                "reversal_of_id": originals.get(tx.reversal_of_id) if tx.reversal_of_id is not None else None,
                "reversed_by_id": reversed_by.get(tx.id),
                **counterparts.get(tx.id, {}),
            }
            for tx in transactions
        }

    def _transfer_counterparts(self, db: Session, transactions: list[FinanceTransaction]) -> dict[int, dict]:
        """Gegenseite je Umbuchungs-Bein (1.19 C2, gesammelt): das Original-Bein derselben ``transfer_group`` im anderen
        Buch (Buch-ID, Buchname, Buchung). Nur Bücher desselben Mandanten wie die Buchungen (zusätzlich zu RLS)."""
        legs = [tx for tx in transactions if tx.transfer_group is not None]
        if not legs:
            return {}
        tenant_ids = set(db.scalars(select(FinanceBook.tenant_id).where(FinanceBook.id.in_({tx.book_id for tx in legs}))))
        rows = db.execute(
            select(FinanceTransaction.transfer_group, FinanceTransaction.book_id, FinanceTransaction.public_id,
                   FinanceBook.public_id, FinanceBook.name)
            .join(FinanceBook, FinanceBook.id == FinanceTransaction.book_id)
            .where(
                FinanceTransaction.transfer_group.in_({tx.transfer_group for tx in legs}),
                FinanceTransaction.reversal_of_id.is_(None),
                FinanceBook.tenant_id.in_(tenant_ids),
            )
        ).all()
        by_group: dict[uuid.UUID, list] = {}
        for row in rows:
            by_group.setdefault(row[0], []).append(row)
        out: dict[int, dict] = {}
        for tx in legs:
            other = next((r for r in by_group.get(tx.transfer_group, []) if r[1] != tx.book_id), None)
            if other is not None:
                out[tx.id] = {"transfer_counterpart_id": other[2], "transfer_counterpart_book_id": other[3],
                              "transfer_counterpart_book_name": other[4]}
        return out

    def _get_transaction_scoped(self, db: Session, tx_id: int, tenant_id: int, *, for_update: bool = False) -> FinanceTransaction | None:
        statement = (
            select(FinanceTransaction)
            .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
            .where(FinanceTransaction.id == tx_id, FinanceAccount.tenant_id == tenant_id)
        )
        if for_update:
            # Ändern/Löschen: die Buchungszeile sperren. Ein gleichzeitiges Löschen wird abgewartet,
            # danach ist die Buchung weg (None → 404) statt UPDATE/DELETE ins Leere.
            statement = statement.with_for_update(of=FinanceTransaction)
        return db.scalar(statement)

    def _get_transaction_scoped_by_public_id(self, db: Session, public_id: uuid.UUID, tenant_id: int) -> FinanceTransaction | None:
        # FinanceTransaction has no tenant_id column of its own - joined through
        # FinanceAccount, same as _get_transaction_scoped above.
        return db.scalar(
            select(FinanceTransaction)
            .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
            .where(FinanceTransaction.public_id == public_id, FinanceAccount.tenant_id == tenant_id)
        )

    def create_transaction(
        self, db: Session, account_id: int, tenant_id: int, payload: FinanceTransactionCreate, *, category_id: int | None = None,
        event_id: int | None = None, task_package_id: int | None = None, decision_id: int | None = None,
        project_id: int | None = None,
    ) -> FinanceTransactionRead | None:
        """``event_id``/``task_package_id``: intern, von der Route aufgelöst (sichtbarer Termin bzw.
        sichtbares Aufgabenpaket des Mandanten).
        Returns None if protocol_id is set but doesn't belong to tenant_id - the caller
        (route) turns that into a 404, matching FinesRepository.create_fine's convention.
        Raises FinanceAccountGoneError, wenn das Konto inzwischen gelöscht wurde."""
        # FOR KEY SHARE (dieselbe Sperre wie die Fremdschlüssel-Prüfung beim INSERT): wartet auf ein
        # gleichzeitiges Löschen des Kontos und meldet es sauber, statt am Fremdschlüssel zu scheitern.
        account_exists = db.scalar(
            select(FinanceAccount.id)
            .where(FinanceAccount.id == account_id, FinanceAccount.tenant_id == tenant_id)
            .with_for_update(read=True, key_share=True)
        )
        if account_exists is None:
            raise FinanceAccountGoneError("Account not found")
        protocol_id: int | None = None
        if payload.protocol_id is not None:
            protocol = public_id_service.get_by_public_id(db, Protocol, payload.protocol_id, tenant_id=tenant_id)
            if protocol is None:
                return None
            # Sperre vor der Statusprüfung: ein gerade laufender Abschluss wird abgewartet, sonst
            # hinge die Buchung danach unveränderbar an einem abgeschlossenen Protokoll.
            protocol = ProtocolRepository().lock_shared(db, protocol.id)
            if protocol is None:
                return None
            # Freeze-Schutz (audit S8, 2026-08-16) - see FinesRepository.create_fine's
            # identical check: finalized protocols are immutable snapshots elsewhere in this
            # codebase, a new transaction retroactively linked to one would change that.
            if protocol.status == "abgeschlossen":
                raise FinanceConflictError(
                    "Das Protokoll ist abgeschlossen; neue Buchungen können nicht mehr damit verknüpft werden.",
                    code=LOCK_PROTOCOL,
                )
            protocol_id = protocol.id
        book_id = self._book_of_account(db, account_id)
        if book_id is not None:
            self._ensure_year_open(db, book_id, payload.transaction_date)
        tx = FinanceTransaction(
            account_id=account_id,
            amount=payload.amount,
            description=payload.description,
            transaction_date=payload.transaction_date,
            protocol_id=protocol_id,
            category_id=category_id,
            event_id=event_id,
            task_package_id=task_package_id,
            project_id=project_id,
            decision_id=decision_id,
        )
        db.add(tx)
        db.commit()
        db.refresh(tx)
        return self._tx_read(db, tx)

    def update_transaction(
        self, db: Session, tx_id: int, tenant_id: int, payload: FinanceTransactionUpdate, *, category_id: int | None = None,
        event_id: int | None = None, task_package_id: int | None = None, decision_id: int | None = None, decision_set: bool = False,
        project_id: int | None = None,
    ) -> FinanceTransactionRead | None:
        """``category_id``, ``event_id`` bzw. ``task_package_id`` (intern, von der Route aufgelöst)
        zählen nur, wenn das jeweilige Feld gesendet wurde (null = entfernen)."""
        tx = self._get_transaction_scoped(db, tx_id, tenant_id, for_update=True)
        if tx is None:
            return None
        if payload.lock_version is not None and payload.lock_version != tx.lock_version:
            # Unter der Zeilensperre gelesen: jemand anderes hat die Buchung seit dem Laden geändert.
            raise FinanceConflictError(
                "Diese Buchung wurde inzwischen geändert. Bitte neu laden.", code="stale_version"
            )
        self._ensure_editable(db, tx)
        if payload.transaction_date is not None:
            # Auch das Zieldatum darf nicht in einem abgeschlossenen Geschäftsjahr des Buchs liegen
            self._ensure_year_open(db, tx.book_id, payload.transaction_date)
        if payload.amount is not None:
            tx.amount = payload.amount
        if payload.description is not None:
            tx.description = payload.description
        if payload.transaction_date is not None:
            tx.transaction_date = payload.transaction_date
        if "category_id" in payload.model_fields_set:
            tx.category_id = category_id
        if "event_id" in payload.model_fields_set:
            tx.event_id = event_id
        if "task_package_id" in payload.model_fields_set:
            tx.task_package_id = task_package_id
        if "project_id" in payload.model_fields_set:
            tx.project_id = project_id
        if decision_set:
            tx.decision_id = decision_id
        tx.lock_version = (tx.lock_version or 1) + 1
        db.commit()
        db.refresh(tx)
        return self._tx_read(db, tx)

    def reverse_transaction(self, db: Session, tx_id: int, tenant_id: int, *, reason: str, today: date) -> FinanceTransactionRead | None:
        """Storno: Gegenbuchung mit umgekehrtem Betrag auf demselben Konto, heute (bzw. am ersten
        Tag des nächsten offenen Jahres, wenn heute schon vorzeitig abgeschlossen ist), mit Verweis
        und Begründung. Die Original-Buchung bleibt unverändert (auch in einem abgeschlossenen
        Jahr). Bussen-Buchungen laufen über «Busse wiedereröffnen» bzw. «Busse zurückerstatten»."""
        tx = self._get_transaction_scoped(db, tx_id, tenant_id, for_update=True)
        if tx is None:
            return None
        if tx.reversal_of_id is not None:
            raise FinanceConflictError("Ein Storno lässt sich nicht stornieren.", code="reversal_not_reversible")
        if tx.journal_entry_id is not None:
            # F2: eine Journalbuchung storniert man im Journal (dort entsteht die Gegenbuchung mit Zeilen).
            raise FinanceConflictError(
                "Diese Buchung gehört zu einer Journalbuchung und wird im Journal storniert.", code=LOCK_JOURNAL
            )
        if tx.transfer_group is not None:
            # Paket 5: ein Bein einer buchübergreifenden Umbuchung storniert man über die Umbuchung (beide Beine).
            raise FinanceConflictError(
                "Diese Buchung gehört zu einer buchübergreifenden Umbuchung; bitte die Umbuchung stornieren.",
                code=LOCK_TRANSFER,
            )
        if self._supplier_payment_tx_ids(db, [tx.id]):
            # 1.19 GP6: Zahlung einer Lieferantenrechnung nur über die Rechnung bzw. den Bankabgleich rückgängig machen
            raise FinanceConflictError(
                "Diese Buchung gehört zu einer Lieferantenrechnung; bitte dort die Zahlung rückgängig machen.",
                code=LOCK_SUPPLIER_PAYMENT,
            )
        if self._invoice_payment_tx_ids(db, [tx.id]):
            # 1.19 (2190): Kundenzahlung nur über den Bankabgleich bzw. die Rechnung rückgängig machen
            raise FinanceConflictError(
                "Diese Buchung gehört zu einer Rechnungszahlung; bitte dort rückgängig machen.", code=LOCK_INVOICE_PAYMENT,
            )
        if self._credit_balance_tx_ids(db, [tx.id]):
            # 1.19 Ü: Guthaben-Buchungen nur über das Guthaben bzw. den Bankabgleich
            raise FinanceConflictError(
                "Diese Buchung gehört zu einem Guthaben; bitte über den Reiter «Guthaben» bzw. den Bankabgleich ändern.",
                code=LOCK_CREDIT_BALANCE,
            )
        if db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.reversal_of_id == tx.id)) is not None:
            raise FinanceConflictError("Diese Buchung ist schon storniert.", code="already_reversed")
        # Bussen-Buchung (Einzug oder Rückerstattung) direkt prüfen: in einem abgeschlossenen Jahr
        # lautet der erste Sperrgrund «Geschäftsjahr», die Busse muss trotzdem über «Zurückerstatten»
        lock = self._fine_lock(db, tx.id) or self._lock_reasons(db, [tx]).get(tx.id)
        if lock is not None and lock[0] in (LOCK_FINE, LOCK_TODO_FINE):
            raise FinanceConflictError(
                "Diese Buchung gehört zu einer Busse. Bitte die Busse wiedereröffnen oder zurückerstatten.", code=lock[0]
            )
        on = fiscal_year_service.booking_date_in_open_year(db, tenant_id, tx.book_id, today)
        self._ensure_year_open(db, tx.book_id, on)
        reversal = FinanceTransaction(
            account_id=tx.account_id,
            amount=-Decimal(tx.amount),
            description=tx.description,
            transaction_date=on,
            category_id=tx.category_id,
            # Storno zählt zur selben Kostenstelle: Abrechnung des Termins UND des Aufgabenpakets
            # gleichen sich aus
            event_id=tx.event_id,
            task_package_id=tx.task_package_id,
            # ... und des Projekts (eine Quelle: das Storno trägt dasselbe project_id wie das Original)
            project_id=tx.project_id,
            reversal_of_id=tx.id,
            reversal_reason=reason,
        )
        db.add(reversal)
        db.commit()
        db.refresh(reversal)
        return self._tx_read(db, reversal)

    def _used_for_fines(self, db: Session, account_id: int) -> bool:
        """Konto ist Bussen-Standardkonto (Tarif, Vorlage, Pendenzen-Regel) oder hat Bussen."""
        from app.models.entities import FineTariff, Template, TodoFineRule

        for column in (FineTariff.account_id, Template.fine_account_id, TodoFineRule.account_id, AttendanceFine.account_id, TodoFine.account_id):
            if db.scalar(select(column).where(column == account_id).limit(1)) is not None:
                return True
        return False

    def _fine_lock(self, db: Session, tx_id: int) -> tuple[str, str | None] | None:
        for model, reason in ((AttendanceFine, LOCK_FINE), (TodoFine, LOCK_TODO_FINE)):
            name = db.scalar(
                select(model.participant_name_snapshot).where(
                    (model.collected_transaction_id == tx_id) | (model.refund_transaction_id == tx_id)
                ).limit(1)
            )
            if name is not None:
                return reason, name
        return None

    def _ensure_year_open(self, db: Session, book_id: int, on: date) -> None:
        label = fiscal_year_service.closed_year_for(db, book_id, on)
        if label is not None:
            raise FinanceConflictError(
                f"Das Geschäftsjahr {label} ist abgeschlossen; Korrekturen nur noch per Storno.", code=LOCK_FISCAL_YEAR
            )

    def delete_transaction(self, db: Session, tx_id: int, tenant_id: int) -> bool:
        tx = self._get_transaction_scoped(db, tx_id, tenant_id, for_update=True)
        if tx is None:
            return False
        # Ein Storno im offenen Jahr lässt sich löschen (macht das Storno rückgängig), ändern nicht
        self._ensure_editable(db, tx, deleting=True)
        db.delete(tx)
        db.commit()
        return True

    def _ensure_editable(self, db: Session, tx: FinanceTransaction, *, deleting: bool = False) -> None:
        """Gesperrte Buchungen nicht direkt ändern/löschen (409 mit Code statt 404):

        - Freeze-Schutz (audit S8, 2026-08-16): Buchungen abgeschlossener Protokolle.
        - Audit MAIN-BE-008: Die Buchung einer einkassierten Busse - Präsenz- wie Pendenzen-Busse -
          gehört zur Busse; ändern oder löschen nur über «Busse wiedereröffnen», sonst laufen
          Busse und Saldo auseinander (die Busse bliebe «kassiert», der FK würde NULL)."""
        if tx.protocol_id is not None:
            # Laufenden Abschluss abwarten, damit die Statusprüfung unten den Stand danach sieht.
            ProtocolRepository().lock_shared(db, tx.protocol_id)
        lock = self._lock_reasons(db, [tx]).get(tx.id)
        if lock is None or (deleting and lock[0] == LOCK_REVERSAL):
            return
        reason = lock[0]
        if reason == LOCK_FISCAL_YEAR:
            message = f"Das Geschäftsjahr {lock[1]} ist abgeschlossen; Korrekturen nur noch per Storno."
        elif reason == LOCK_REVERSED:
            message = "Diese Buchung ist storniert und kann nicht mehr geändert werden."
        elif reason == LOCK_REVERSAL:
            message = "Ein Storno kann nicht geändert werden (löschen macht es rückgängig)."
        elif reason == LOCK_JOURNAL:
            message = "Diese Buchung gehört zu einer Journalbuchung und wird nur über das Journal geändert (per Storno)."
        elif reason == LOCK_TRANSFER:
            message = "Diese Buchung gehört zu einer buchübergreifenden Umbuchung; bitte die Umbuchung stornieren (beide Beine)."
        elif reason == LOCK_SUPPLIER_PAYMENT:
            message = "Diese Buchung gehört zu einer Lieferantenrechnung; bitte dort die Zahlung rückgängig machen."
        elif reason == LOCK_INVOICE_PAYMENT:
            message = "Diese Buchung gehört zu einer Rechnungszahlung; bitte dort rückgängig machen."
        elif reason == LOCK_CREDIT_BALANCE:
            message = "Diese Buchung gehört zu einem Guthaben; bitte über den Reiter «Guthaben» bzw. den Bankabgleich ändern."
        elif reason == LOCK_PROTOCOL:
            message = "Diese Buchung gehört zu einem abgeschlossenen Protokoll und kann nicht mehr geändert werden."
        elif reason == LOCK_TODO_FINE:
            message = "Diese Buchung gehört zu einer einkassierten Pendenzen-Busse. Bitte die Busse wiedereröffnen statt die Buchung zu ändern."
        else:
            message = "Diese Buchung gehört zu einer einkassierten Busse. Bitte die Busse wiedereröffnen statt die Buchung zu ändern."
        raise FinanceConflictError(message, code=reason)

    def _tx_read(
        self,
        db: Session,
        tx: FinanceTransaction,
        running_balance: Decimal | None = None,
        *,
        account_public_ids: dict[int, uuid.UUID] | None = None,
        protocol_public_ids: dict[int, uuid.UUID] | None = None,
        event_public_ids: dict[int, uuid.UUID] | None = None,
        lock: tuple[str, str | None] | None = None,
        links: dict[str, Any] | None = None,
    ) -> FinanceTransactionRead:
        if links is None:
            links = self._links(db, [tx]).get(tx.id)
        account_public_id = (account_public_ids or {}).get(tx.account_id) or public_id_service.resolve_public_id(db, FinanceAccount, tx.account_id)
        protocol_public_id = None
        if tx.protocol_id is not None:
            protocol_public_id = (protocol_public_ids or {}).get(tx.protocol_id) or public_id_service.resolve_public_id(db, Protocol, tx.protocol_id)
        event_public_id = None
        if tx.event_id is not None:
            event_public_id = (event_public_ids or {}).get(tx.event_id) or public_id_service.resolve_public_id(db, Event, tx.event_id)
        task_package_public_id = None
        if tx.task_package_id is not None:
            task_package_public_id = public_id_service.resolve_public_id(db, TaskPackage, tx.task_package_id)
        project_public_id = None
        if tx.project_id is not None:
            project_public_id = public_id_service.resolve_public_id(db, Project, tx.project_id)
        decision_public_id = None
        if tx.decision_id is not None:
            decision_public_id = public_id_service.resolve_public_id(db, FinanceDecision, tx.decision_id)
        return FinanceTransactionRead(
            id=tx.public_id,
            account_id=account_public_id,
            amount=tx.amount,
            description=tx.description,
            transaction_date=tx.transaction_date,
            protocol_id=protocol_public_id,
            created_at=tx.created_at,
            running_balance=running_balance,
            locked_reason=lock[0] if lock else None,
            locked_detail=lock[1] if lock else None,
            amount_rappen=to_rappen(tx.amount),
            category_id=links.get("category_id") if links else None,
            reversal_of_id=links.get("reversal_of_id") if links else None,
            reversed_by_id=links.get("reversed_by_id") if links else None,
            reversal_reason=tx.reversal_reason,
            fiscal_year_closed=bool(lock and lock[0] == LOCK_FISCAL_YEAR),
            lock_version=tx.lock_version or 1,
            event_id=event_public_id,
            task_package_id=task_package_public_id,
            project_id=project_public_id,
            decision_id=decision_public_id,
            transfer_group=tx.transfer_group,
            transfer_counterpart_id=links.get("transfer_counterpart_id") if links else None,
            transfer_counterpart_book_id=links.get("transfer_counterpart_book_id") if links else None,
            transfer_counterpart_book_name=links.get("transfer_counterpart_book_name") if links else None,
        )
