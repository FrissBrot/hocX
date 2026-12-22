"""Mitgliederbeiträge und Rechnungslauf (F5, 1.18), buch-fähig.

Ablauf (Entscheide Nutzer 15.12.2026, Rappen-Integer, «absolut keine Fehler»):

1. **Lauf anlegen** (``create_run``): aus den gewählten Beitragsarten löst der **Live-Resolver**
   (``resolve_type_users``) die betroffenen Mitglieder auf - über eine **Liste** (``assign_list_id``)
   oder eine **Funktion/Rolle** (``assign_role_id``), nie über Personenfelder. Bei mehreren Treffern
   gewinnt die höchste ``priority``. Daraus entsteht je Mitglied eine ``dues_run_item``-Zeile und eine
   Vorschau (``preview_snapshot``: Anzahl, Summe, Ausnahmen) mit einem ``preview_hash``.
2. **Prüfen**: Personen ausschliessen / Betrag anpassen (``set_item``) - jede Änderung rechnet die
   Vorschau und den Hash neu.
3. **Ausstellen** (``request_issue``): nur mit dem aktuellen ``preview_hash`` (sonst 409). Der Lauf geht
   auf ``issuing``; der Job ``finance_dues_issue`` (``run_issue_job``) stellt die Rechnungen (F4) in
   Portionen zu 50 aus, **idempotent je Zeile** (Abbruch/Fortsetzen ohne Doppelrechnung).

Doppelrechnungs-Schutz je Jahr/Buch: der Teilindex ``uq_dues_run_item_year`` lässt pro
(Geschäftsjahr, Beitragsart, Mitglied) nur eine ausgestellte Rechnung zu - ausser der Lauf ist ein
ausdrücklicher «Nachlauf» (``is_followup``). Der Wächter ``hocx_dues_run_item_guard`` friert eine
einmal gesetzte ``invoice_id`` ein. Jede ausgestellte Rechnung entsteht und wird im **selben**
Transaktionsschritt mit ihrer Zeile verknüpft; ein Abbruch rollt beides zurück (keine verwaiste
Rechnung), die Wiederaufnahme findet die Zeile wieder mit ``invoice_id IS NULL``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.tenant_scope import tenant_scope
from app.documents import invoice_pdf
from app.documents.locking import lock_row
from app.models.entities import (
    AppUser,
    DuesRun,
    DuesRunItem,
    DuesType,
    FinanceBook,
    FiscalYear,
    Invoice,
    InvoiceDelivery,
    LedgerAccount,
    ListDefinition,
    ListEntry,
    PersonContact,
    TenantRole,
    UserRole,
)
from app.services import invoice_service, list_columns, public_id_service

ISSUE_BATCH = 50          # Portionsgrösse des Ausstell-Jobs (Spezifikation F5)
RUNS_PER_TICK = 5         # höchstens so viele Läufe je Tick anstossen


class DuesError(ValueError):
    """Fachlicher, kuratierter Fehler (Route: 409/422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Beitragsart (CRUD) ------------------------------------------------------------------------

def list_types(db: Session, tenant_id: int, book_id: int, *, include_archived: bool = True) -> list[DuesType]:
    query = select(DuesType).where(DuesType.tenant_id == tenant_id, DuesType.book_id == book_id)
    if not include_archived:
        query = query.where(DuesType.is_archived.is_(False))
    return list(db.scalars(query.order_by(DuesType.is_archived, DuesType.priority.desc(), DuesType.id)))


def _resolve_income(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise DuesError("Ertragskonto nicht gefunden (anderes Buch?).", code="income_account_not_found")
    if account.is_group or account.is_archived:
        raise DuesError("Ertragskonto ist eine Gruppe oder archiviert.", code="income_account_invalid")
    if account.kind not in ("income", "clearing"):
        raise DuesError("Für eine Beitragsart ist ein Ertragskonto nötig.", code="income_account_kind")
    return account


def _resolve_assignment(
    db: Session, tenant_id: int, assign_list_public_id: uuid.UUID | None, assign_role_public_id: uuid.UUID | None
) -> tuple[int | None, int | None]:
    if (assign_list_public_id is None) == (assign_role_public_id is None):
        raise DuesError("Genau eine Zuordnung (Liste oder Funktion) ist nötig.", code="assign_required")
    if assign_list_public_id is not None:
        list_id = public_id_service.resolve_internal_id(db, ListDefinition, assign_list_public_id, tenant_id=tenant_id)
        if list_id is None:
            raise DuesError("Liste nicht gefunden.", code="list_not_found")
        return list_id, None
    role_id = public_id_service.resolve_internal_id(db, TenantRole, assign_role_public_id, tenant_id=tenant_id)
    if role_id is None:
        raise DuesError("Funktion nicht gefunden.", code="role_not_found")
    return None, role_id


def create_type(
    db: Session, *, tenant_id: int, book_id: int, actor_user_id: int, name: str, amount_rappen: int,
    income_account_public_id: uuid.UUID, assign_list_public_id: uuid.UUID | None,
    assign_role_public_id: uuid.UUID | None, priority: int,
) -> DuesType:
    _book(db, tenant_id, book_id)
    income = _resolve_income(db, tenant_id, book_id, income_account_public_id)
    list_id, role_id = _resolve_assignment(db, tenant_id, assign_list_public_id, assign_role_public_id)
    dues_type = DuesType(
        tenant_id=tenant_id, book_id=book_id, name=name.strip(), amount_rappen=int(amount_rappen),
        income_account_id=income.id, assign_list_id=list_id, assign_role_id=role_id, priority=int(priority),
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(dues_type)
    db.flush()
    return dues_type


def update_type(
    db: Session, dues_type: DuesType, *, actor_user_id: int, name: str, amount_rappen: int,
    income_account_public_id: uuid.UUID, assign_list_public_id: uuid.UUID | None,
    assign_role_public_id: uuid.UUID | None, priority: int,
) -> DuesType:
    income = _resolve_income(db, dues_type.tenant_id, dues_type.book_id, income_account_public_id)
    list_id, role_id = _resolve_assignment(db, dues_type.tenant_id, assign_list_public_id, assign_role_public_id)
    dues_type.name = name.strip()
    dues_type.amount_rappen = int(amount_rappen)
    dues_type.income_account_id = income.id
    dues_type.assign_list_id = list_id
    dues_type.assign_role_id = role_id
    dues_type.priority = int(priority)
    dues_type.updated_by = actor_user_id
    db.flush()
    return dues_type


def set_type_archived(db: Session, dues_type: DuesType, *, archived: bool, actor_user_id: int) -> DuesType:
    dues_type.is_archived = archived
    dues_type.updated_by = actor_user_id
    db.flush()
    return dues_type


# --- Live-Resolver (Liste ODER Funktion/Rolle, keine Personenfelder) ---------------------------

def _eligible(db: Session, tenant_id: int, user_ids: set[int]) -> set[int]:
    """Aktive Mitglieder des Mandanten, die nicht ausgetreten sind (keine Beiträge an Ex-Mitglieder).
    Spiegelt ``circle_source_service._eligible``."""
    if not user_ids:
        return set()
    today = date.today()
    rows = db.scalars(
        select(AppUser.id).where(
            AppUser.tenant_id == tenant_id,
            AppUser.id.in_(user_ids),
            AppUser.is_active.is_(True),
            or_(AppUser.left_at.is_(None), AppUser.left_at >= today),
        )
    )
    return set(rows)


def resolve_type_users(db: Session, tenant_id: int, dues_type: DuesType) -> set[int]:
    """Mitglieder (app_user-IDs) einer Beitragsart - live über die Liste oder die Funktion/Rolle.

    Liste: alle Personen, die in einer Personen-Spalte (``participant``/``participants``) der Liste
    vorkommen. Rolle: alle Konten mit dieser Funktion. Danach auf aktive, nicht ausgetretene
    Mitglieder gefiltert."""
    found: set[int] = set()
    if dues_type.assign_list_id is not None:
        definition = db.scalar(
            select(ListDefinition).where(
                ListDefinition.id == dues_type.assign_list_id, ListDefinition.tenant_id == tenant_id
            )
        )
        if definition is not None:
            person_columns = [c for c in list_columns.columns_of(definition) if c.value_type in list_columns.PARTICIPANT_TYPES]
            if person_columns:
                for values in db.scalars(select(ListEntry.values_json).where(ListEntry.list_definition_id == definition.id)):
                    for column in person_columns:
                        found.update(list_columns.participant_ids_of((values or {}).get(column.key), column.value_type))
    elif dues_type.assign_role_id is not None:
        role = db.scalar(
            select(TenantRole).where(TenantRole.id == dues_type.assign_role_id, TenantRole.tenant_id == tenant_id)
        )
        if role is not None:
            found.update(
                db.scalars(select(UserRole.user_id).where(UserRole.tenant_id == tenant_id, UserRole.role_id == role.id))
            )
    return _eligible(db, tenant_id, found)


def resolve_run_members(
    db: Session, tenant_id: int, dues_types: list[DuesType]
) -> dict[int, DuesType]:
    """Je Mitglied die Beitragsart mit der höchsten Priorität (bei Gleichstand die zuerst angelegte =
    kleinste ID). Gibt ``user_id -> DuesType`` zurück."""
    chosen: dict[int, DuesType] = {}
    # höchste Priorität zuerst, dann älteste zuerst (stabil, deterministisch)
    for dues_type in sorted(dues_types, key=lambda t: (-int(t.priority), int(t.id))):
        for user_id in resolve_type_users(db, tenant_id, dues_type):
            chosen.setdefault(user_id, dues_type)
    return chosen


# --- Hilfen: Kontaktweg (E-Mail / Adresse) je Mitglied -----------------------------------------

def _contact_info(db: Session, tenant_id: int, user_ids: set[int]) -> dict[int, dict]:
    """``user_id -> {email: bool, address: bool}`` für die Zustellweg-Entscheidung der Vorschau."""
    if not user_ids:
        return {}
    info: dict[int, dict] = {}
    for user in db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(user_ids))):
        info[user.id] = {"email": bool((user.email or "").strip()), "address": False}
    for contact in db.scalars(
        select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(user_ids))
    ):
        if contact.user_id in info:
            info[contact.user_id]["address"] = bool(contact.street and contact.zip and contact.town)
    return info


def _delivery_for(contact: dict) -> str:
    """E-Mail wenn vorhanden, sonst Druck (der Sammeldruck deckt alle ohne E-Mail ab)."""
    return "email" if contact.get("email") else "print"


# --- Vorschau + Hash ---------------------------------------------------------------------------

def _items(db: Session, run_id: int) -> list[DuesRunItem]:
    return list(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run_id).order_by(DuesRunItem.id)))


def compute_preview(db: Session, run: DuesRun) -> dict:
    """Vorschau-Kennzahlen aus den aktuellen Lauf-Zeilen (nur nicht ausgeschlossene werden Rechnungen).
    Unabhängig nachrechenbar (Qualitätsregel 3): reine Summe über die Rohzeilen."""
    items = _items(db, run.id)
    contact = _contact_info(db, run.tenant_id, {i.user_id for i in items})
    active = [i for i in items if not i.excluded]
    sum_rappen = sum(int(i.amount_rappen) for i in active)
    email = sum(1 for i in active if i.delivery == "email")
    print_only = sum(1 for i in active if i.delivery == "print")
    without_address_email = sum(
        1 for i in active if not contact.get(i.user_id, {}).get("email") and not contact.get(i.user_id, {}).get("address")
    )
    return {
        "count": len(active),
        "sum_rappen": sum_rappen,
        "email": email,
        "print": print_only,
        "without_address_email": without_address_email,
        "excluded": len(items) - len(active),
        "total_members": len(items),
    }


def compute_hash(db: Session, run: DuesRun) -> str:
    """Deterministischer Hash über die exakt auszustellende Menge. Jede für das Ergebnis relevante
    Änderung (Mitglied, Betrag, Ausschluss, Weg, Jahr, Buch, Nachlauf) verändert den Hash - «Ausstellen»
    gilt nur mit dem zuletzt gesehenen Hash (Schutz gegen zwischenzeitlich geänderte Daten)."""
    items = _items(db, run.id)
    payload = {
        "book_id": run.book_id,
        "fiscal_year_id": run.fiscal_year_id,
        "is_followup": run.is_followup,
        "issue_date": run.issue_date.isoformat() if run.issue_date else None,
        "due_date": run.due_date.isoformat() if run.due_date else None,
        "items": sorted(
            [
                [int(i.user_id), int(i.dues_type_id), int(i.amount_rappen), bool(i.excluded), i.delivery or ""]
                for i in items
            ]
        ),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _refresh_preview(db: Session, run: DuesRun, *, actor_user_id: int) -> None:
    run.preview_snapshot = compute_preview(db, run)
    run.total_count = run.preview_snapshot["count"]
    run.preview_hash = compute_hash(db, run)
    if run.status == "draft":
        run.status = "ready"
    run.updated_by = actor_user_id
    db.flush()


# --- Lauf anlegen / ändern ---------------------------------------------------------------------

def _book(db: Session, tenant_id: int, book_id: int) -> FinanceBook:
    book = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book is None:
        raise DuesError("Buch nicht gefunden.", code="book_not_found")
    return book


def _fiscal_year(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> FiscalYear:
    fy = public_id_service.get_by_public_id(db, FiscalYear, public_id, tenant_id=tenant_id)
    if fy is None or fy.book_id != book_id:
        raise DuesError("Geschäftsjahr nicht gefunden (anderes Buch?).", code="fiscal_year_not_found")
    if fy.status != "open":
        raise DuesError("Das Geschäftsjahr ist abgeschlossen.", code="fiscal_year_closed")
    return fy


def _resolve_types(db: Session, tenant_id: int, book_id: int, public_ids: list[uuid.UUID]) -> list[DuesType]:
    if not public_ids:
        raise DuesError("Mindestens eine Beitragsart nötig.", code="no_dues_types")
    types: list[DuesType] = []
    for pid in public_ids:
        dt = public_id_service.get_by_public_id(db, DuesType, pid, tenant_id=tenant_id)
        if dt is None or dt.book_id != book_id:
            raise DuesError("Beitragsart nicht gefunden (anderes Buch?).", code="dues_type_not_found")
        if dt.is_archived:
            raise DuesError("Archivierte Beitragsart kann nicht im Lauf verwendet werden.", code="dues_type_archived")
        types.append(dt)
    return types


def create_run(
    db: Session,
    *,
    tenant_id: int,
    book_id: int,
    actor_user_id: int,
    title: str,
    fiscal_year_public_id: uuid.UUID,
    dues_type_public_ids: list[uuid.UUID],
    is_followup: bool,
    issue_date: date | None,
    due_date: date | None,
) -> DuesRun:
    book = _book(db, tenant_id, book_id)
    fy = _fiscal_year(db, tenant_id, book_id, fiscal_year_public_id)
    types = _resolve_types(db, tenant_id, book_id, dues_type_public_ids)
    issue = issue_date or date.today()
    due = due_date or (issue + timedelta(days=int(book.payment_terms_days or 30)))

    run = DuesRun(
        tenant_id=tenant_id, book_id=book_id, fiscal_year_id=fy.id, title=title.strip(),
        status="draft", issue_date=issue, due_date=due, is_followup=is_followup,
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(run)
    db.flush()
    _materialize(db, run, types, actor_user_id=actor_user_id)
    _refresh_preview(db, run, actor_user_id=actor_user_id)
    return run


def _materialize(db: Session, run: DuesRun, types: list[DuesType], *, actor_user_id: int) -> None:
    """Je Mitglied genau eine Zeile (höchste Priorität). Mitglieder, die im selben Jahr/Buch bereits
    eine Rechnung dieser Beitragsart haben, werden - ausser im Nachlauf - vorab ausgeschlossen
    (``already_invoiced``); der Teilindex ist die harte Absicherung."""
    chosen = resolve_run_members(db, run.tenant_id, types)
    contact = _contact_info(db, run.tenant_id, set(chosen))
    already = set() if run.is_followup else _already_invoiced(db, run.tenant_id, run.fiscal_year_id, chosen)
    for user_id, dues_type in sorted(chosen.items(), key=lambda kv: kv[0]):
        excluded = (user_id, dues_type.id) in already
        db.add(
            DuesRunItem(
                tenant_id=run.tenant_id, run_id=run.id, book_id=run.book_id, fiscal_year_id=run.fiscal_year_id,
                dues_type_id=dues_type.id, user_id=user_id, amount_rappen=int(dues_type.amount_rappen),
                excluded=excluded, exclude_reason=("already_invoiced" if excluded else None),
                is_followup=run.is_followup, delivery=_delivery_for(contact.get(user_id, {})),
            )
        )
    db.flush()


def _already_invoiced(db: Session, tenant_id: int, fiscal_year_id: int, chosen: dict[int, DuesType]) -> set[tuple[int, int]]:
    """(user_id, dues_type_id)-Paare, für die im Jahr schon eine ausgestellte Rechnung existiert
    (aus einem früheren, nicht als Nachlauf markierten Lauf)."""
    if not chosen:
        return set()
    rows = db.execute(
        select(DuesRunItem.user_id, DuesRunItem.dues_type_id).where(
            DuesRunItem.tenant_id == tenant_id,
            DuesRunItem.fiscal_year_id == fiscal_year_id,
            DuesRunItem.invoice_id.is_not(None),
            DuesRunItem.is_followup.is_(False),
            DuesRunItem.user_id.in_(set(chosen)),
        )
    ).all()
    return {(int(u), int(t)) for u, t in rows}


def recompute(db: Session, run: DuesRun, *, actor_user_id: int) -> DuesRun:
    """Vorschau neu auflösen (Daten können sich geändert haben). Nur im Entwurf/ready möglich. Behält
    bewusste Ausschlüsse/Betragsanpassungen NICHT bei - es ist eine frische Auflösung."""
    run = lock_row(db, run)  # parallel freigegeben/geändert: frischen Status prüfen
    if run.status not in ("draft", "ready"):
        raise DuesError("Nur Entwürfe lassen sich neu berechnen.", code="not_draft")
    types_ids = {i.dues_type_id for i in _items(db, run.id)}
    for item in _items(db, run.id):
        db.delete(item)
    db.flush()
    types = list(db.scalars(select(DuesType).where(DuesType.id.in_(types_ids)))) if types_ids else []
    _materialize(db, run, types, actor_user_id=actor_user_id)
    _refresh_preview(db, run, actor_user_id=actor_user_id)
    return run


def set_item(
    db: Session, run: DuesRun, item_public_id: uuid.UUID, *, actor_user_id: int,
    excluded: bool | None = None, amount_rappen: int | None = None, exclude_reason: str | None = None,
) -> DuesRun:
    """Eine Zeile anpassen (ausschliessen / Betrag ändern). Nur im Entwurf/ready."""
    run = lock_row(db, run)
    if run.status not in ("draft", "ready"):
        raise DuesError("Nur Entwürfe lassen sich ändern.", code="not_draft")
    item = public_id_service.get_by_public_id(db, DuesRunItem, item_public_id, tenant_id=run.tenant_id)
    if item is None or item.run_id != run.id:
        raise DuesError("Zeile nicht gefunden.", code="item_not_found")
    if amount_rappen is not None:
        if amount_rappen < 0:
            raise DuesError("Der Betrag darf nicht negativ sein.", code="amount_negative")
        item.amount_rappen = int(amount_rappen)
    if excluded is not None:
        item.excluded = excluded
        item.exclude_reason = (exclude_reason or ("manual" if excluded else None))
    db.flush()
    _refresh_preview(db, run, actor_user_id=actor_user_id)
    return run


def delete_run(db: Session, run: DuesRun) -> None:
    run = lock_row(db, run)
    if run.status not in ("draft", "ready"):
        raise DuesError("Nur Entwürfe lassen sich löschen.", code="not_draft")
    db.delete(run)
    db.flush()


# --- Ausstellen anstossen ----------------------------------------------------------------------

def request_issue(db: Session, run: DuesRun, *, actor_user_id: int, preview_hash: str) -> DuesRun:
    """Setzt den Lauf auf ``issuing`` (der Job stellt dann aus). Nur mit dem aktuellen ``preview_hash``
    (sonst 409: die Daten haben sich seit der Vorschau geändert, neu prüfen)."""
    run = lock_row(db, run)
    if run.status not in ("ready", "draft"):
        raise DuesError("Dieser Lauf wird bereits ausgestellt oder ist abgeschlossen.", code="not_ready")
    current = compute_hash(db, run)
    if run.preview_hash != current:
        # Vorschau war veraltet gespeichert: still aktualisieren, dann 409.
        run.preview_snapshot = compute_preview(db, run)
        run.preview_hash = current
        db.flush()
    if preview_hash != current:
        raise DuesError("Die Vorschau ist veraltet. Bitte erneut prüfen.", code="preview_stale")
    active = [i for i in _items(db, run.id) if not i.excluded]
    if not active:
        raise DuesError("Keine auszustellenden Beiträge im Lauf.", code="nothing_to_issue")
    run.status = "issuing"
    run.issued_count = 0
    run.total_count = len(active)
    run.issued_by = actor_user_id
    run.updated_by = actor_user_id
    db.flush()
    return run


# --- Ausstell-Job (idempotent, 50er-Portionen, je Zeile eine Rechnung F4) ----------------------

def run_issue_job(db: Session) -> dict[str, int]:
    """Ein Durchlauf des Jobs ``finance_dues_issue``: stellt Läufe im Status 'issuing' aus. Der
    Loop hält den Advisory-Lock (ein Worker), je Lauf wird der Mandant gebunden. Je Zeile höchstens
    eine Rechnung (idempotent), Doppelrechnung vom Teilindex verhindert."""
    counts: dict[str, int] = {"issued": 0, "skipped": 0, "completed": 0, "error": 0}
    # Auswahl der auszustellenden Läufe im Systemkontext des Loops (mandantenübergreifend), danach je
    # Lauf im Mandantenkontext arbeiten.
    rows = db.execute(
        select(DuesRun.id, DuesRun.tenant_id).where(DuesRun.status == "issuing").order_by(DuesRun.id).limit(RUNS_PER_TICK)
    ).all()
    for run_id, tenant_id in rows:
        try:
            with tenant_scope(db, tenant_id):
                _process_run(db, run_id, counts)
        except Exception as exc:  # noqa: BLE001 - nächster Lauf; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            counts["error"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    return counts


def _process_run(db: Session, run_id: int, counts: dict[str, int]) -> None:
    run = db.get(DuesRun, run_id)
    if run is None or run.status != "issuing":
        return
    items = list(
        db.scalars(
            select(DuesRunItem).where(
                DuesRunItem.run_id == run_id, DuesRunItem.invoice_id.is_(None), DuesRunItem.excluded.is_(False)
            ).order_by(DuesRunItem.id).limit(ISSUE_BATCH)
        )
    )
    for item in items:
        outcome = _issue_item(db, run, item)
        counts[outcome] = counts.get(outcome, 0) + 1
    # Fortschritt / Abschluss
    remaining = db.scalar(
        select(func.count()).select_from(DuesRunItem).where(
            DuesRunItem.run_id == run_id, DuesRunItem.invoice_id.is_(None), DuesRunItem.excluded.is_(False)
        )
    )
    run = db.get(DuesRun, run_id)
    run.issued_count = int(
        db.scalar(select(func.count()).select_from(DuesRunItem).where(
            DuesRunItem.run_id == run_id, DuesRunItem.invoice_id.is_not(None)
        )) or 0
    )
    if not remaining:
        run.status = "issued"
        run.issued_at = _now()
        counts["completed"] += 1
    db.commit()


def _already_issued(db: Session, tenant_id: int, fiscal_year_id: int, dues_type_id: int, user_id: int) -> bool:
    """Gibt es im Jahr für (Beitragsart, Mitglied) bereits eine ausgestellte Rechnung aus einem nicht
    als Nachlauf markierten Lauf? (entspricht der Bedingung des Teilindex uq_dues_run_item_year)."""
    return bool(
        db.scalar(
            select(DuesRunItem.id).where(
                DuesRunItem.tenant_id == tenant_id,
                DuesRunItem.fiscal_year_id == fiscal_year_id,
                DuesRunItem.dues_type_id == dues_type_id,
                DuesRunItem.user_id == user_id,
                DuesRunItem.invoice_id.is_not(None),
                DuesRunItem.is_followup.is_(False),
            ).limit(1)
        )
    )


def _issue_item(db: Session, run: DuesRun, item: DuesRunItem) -> str:
    """Stellt genau eine Rechnung für eine Zeile aus.

    Doppelrechnung: der Job ist dank Advisory-Lock der **einzige** Schreiber von
    ``dues_run_item.invoice_id``; deshalb genügt vor dem Ausstellen eine Prüfung, ob im Jahr für
    (Beitragsart, Mitglied) schon eine Rechnung existiert (Vorab-Ausschluss) - race-frei. Der Teilindex
    ``uq_dues_run_item_year`` bleibt die harte DB-Garantie, kann unter dieser Vorab-Prüfung aber nicht
    mehr auslösen (würde er es doch, propagiert der Fehler an ``run_issue_job`` -> sauberer Rollback,
    Selbstheilung im nächsten Tick über die Vorab-Prüfung; keine vergiftete Session).

    Rechnung erzeugen + ausstellen + verknüpfen laufen in einem manuellen Savepoint; schlägt das
    Rendern fehl (Python-Fehler VOR einer DB-Constraint-Verletzung, Session bleibt sauber), wird der
    Savepoint zurückgerollt und die Zeile ausgeschlossen, damit der Lauf fertig wird."""
    if not run.is_followup and _already_issued(db, run.tenant_id, item.fiscal_year_id, item.dues_type_id, item.user_id):
        item.excluded = True
        item.exclude_reason = "already_invoiced"
        db.flush()
        return "skipped"
    member = db.get(AppUser, item.user_id)
    dues_type = db.get(DuesType, item.dues_type_id)
    income = db.get(LedgerAccount, dues_type.income_account_id) if dues_type else None
    db.execute(text("SAVEPOINT dues_item"))
    try:
        if member is None or income is None:
            raise DuesError("Mitglied oder Ertragskonto fehlt.", code="member_missing")
        invoice = invoice_service.create_draft(
            db, tenant_id=run.tenant_id, book_id=run.book_id, actor_user_id=run.issued_by or run.created_by,
            recipient_user_public_id=member.public_id, third_party=None, currency="CHF",
            message=run.title[:140], event_public_id=None,
            line_inputs=[{
                "description": dues_type.name, "quantity": 1, "unit_rappen": int(item.amount_rappen),
                "income_account_id": income.public_id, "event_id": None,
            }],
            dues_run_id=run.id,
        )
        invoice_service.issue_invoice(db, invoice, actor_user_id=run.issued_by or run.created_by, issue_date=run.issue_date)
        try:
            _, sha = invoice_pdf.render_invoice_pdf(db, invoice)
            invoice.pdf_sha256 = sha
        except Exception as exc:  # QR/Render-Fehler (z. B. unvollständige Gläubigeradresse)
            raise DuesError("Rechnung konnte nicht erzeugt werden.", code="render_failed") from exc
        item.invoice_id = invoice.id
        db.flush()
        # E-Mail-Zustellung einreihen (Druck sammelt der Sammeldruck ein).
        if item.delivery == "email":
            to_address = (invoice.recipient_snapshot.get("email") or "").strip()
            if to_address:
                db.add(InvoiceDelivery(
                    tenant_id=run.tenant_id, invoice_id=invoice.id, channel="email", to_address=to_address,
                    status="queued", created_by=run.issued_by or run.created_by,
                ))
        db.execute(text("RELEASE SAVEPOINT dues_item"))
        db.flush()
        return "issued"
    except (DuesError, invoice_service.InvoiceError) as exc:
        # Fachlicher Fehler vor einer DB-Constraint-Verletzung (Session sauber): Savepoint zurückrollen,
        # Zeile ausschliessen, damit der Lauf fertig wird; im Fehlerprotokoll sichtbar.
        db.execute(text("ROLLBACK TO SAVEPOINT dues_item"))
        item = db.get(DuesRunItem, item.id)
        item.excluded = True
        item.exclude_reason = "issue_failed"
        db.flush()
        record_system_error(db, exc=exc, tenant_id=run.tenant_id)
        return "error"


# --- Beitragsstatus je Mitglied (Personenliste/-seite, nur finances.read) ----------------------

def member_status(db: Session, tenant_id: int, user_ids: list[int]) -> dict[int, str]:
    """Beitragsstatus je Mitglied aus den Rechnungen: ``paid`` / ``open`` / ``overdue`` / ``none``.
    Überfällig = offene Rechnung mit Fälligkeit in der Vergangenheit. Reine Ableitung aus ``invoice``."""
    if not user_ids:
        return {}
    today = date.today()
    result: dict[int, str] = {}
    rows = db.execute(
        select(Invoice.recipient_user_id, Invoice.status, Invoice.due_date).where(
            Invoice.tenant_id == tenant_id,
            Invoice.recipient_user_id.in_(user_ids),
            Invoice.status.in_(("issued", "partially_paid", "paid")),
        )
    ).all()
    for user_id, status, due in rows:
        current = result.get(user_id)
        if status in ("issued", "partially_paid"):
            level = "overdue" if (due is not None and due < today) else "open"
        else:
            level = "paid"
        # Rang: overdue > open > paid (der schlimmste offene Zustand gewinnt)
        rank = {"overdue": 3, "open": 2, "paid": 1}
        if current is None or rank[level] > rank[current]:
            result[user_id] = level
    return result
