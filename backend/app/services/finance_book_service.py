"""Finanzbücher je Organisation (FB, hocX 1.18, Migration 1730).

Eine Organisation führt beliebig viele unabhängige Bücher (Kassen). Jedes Buch hat eine eigene
Methode (``cashbook`` = Milchbüchlein oder ``double`` = doppelte Buchhaltung), einen eigenen
Kontenrahmen/Kategorienliste, ein eigenes Geschäftsjahr und einen eigenen Bericht. Genau ein
Standard-Buch «Hauptbuch» je Verein (``is_default``). Die Rechte sind mandantenweit (keine
Buch-Mitgliedschaft); das Buch ist ein fachlicher Filter, keine Sicherheitsgrenze (RLS bleibt
``tenant_isolation``).

Dieser Dienst verwaltet die Bücher (anlegen, umbenennen, Methode wählen, Standard setzen,
archivieren) und löst das aktive Buch einer Anfrage auf (``resolve_book``: ausdrückliches Buch oder
Standard). Buchungen/Kategorien/Geschäftsjahre liegen in den jeweiligen Diensten, jeweils auf
``book_id`` gefiltert.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, Tenant
from app.services import public_id_service
from app.services.ledger_templates import ACCOUNTING_CHARTS

VALID_METHODS = ("cashbook", "double")
NAME_MAX = 120


class BookError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409/422 mit ``code``, Oberfläche übersetzt
    ``finances.books.errors.<code>``). Spiegelt die DB-Guards (HX006) auf Dienstebene."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not (1 <= len(cleaned) <= NAME_MAX):
        raise BookError("Der Buchname ist leer oder zu lang.", code="name_invalid")
    return cleaned


def _validate_method_chart(method: str, chart: str | None) -> str | None:
    if method not in VALID_METHODS:
        raise BookError("Unbekannte Methode.", code="method_invalid")
    if method == "double":
        if chart not in ACCOUNTING_CHARTS:
            raise BookError("Für die doppelte Buchhaltung ist ein Kontenrahmen nötig.", code="chart_required")
        return chart
    # Kassenbuch: kein Kontenrahmen
    if chart is not None and chart not in ACCOUNTING_CHARTS:
        raise BookError("Unbekannter Kontenrahmen.", code="chart_invalid")
    return None


# ── Auflösung des aktiven Buchs ─────────────────────────────────────────────────

def list_books(db: Session, tenant_id: int) -> list[FinanceBook]:
    return list(
        db.scalars(
            select(FinanceBook)
            .where(FinanceBook.tenant_id == tenant_id)
            .order_by(FinanceBook.is_archived, FinanceBook.sort_index, FinanceBook.id)
        )
    )


def get_default(db: Session, tenant_id: int) -> FinanceBook | None:
    return db.scalar(
        select(FinanceBook).where(FinanceBook.tenant_id == tenant_id, FinanceBook.is_default.is_(True)).limit(1)
    )


def ensure_default(db: Session, tenant_id: int) -> FinanceBook:
    """Standard-Buch des Mandanten; legt es bei der ersten Finanznutzung lazy an (Methode/Kontenrahmen/
    Währung aus ``tenant_finance_settings``/``tenant``, DB-Funktion aus 1730). Flush, kein Commit."""
    book = get_default(db, tenant_id)
    if book is not None:
        return book
    book_id = db.scalar(text("SELECT public.hocx_finance_ensure_default_book(:t)"), {"t": tenant_id})
    if book_id is None:
        raise BookError("Standard-Buch konnte nicht angelegt werden.", code="default_missing")
    db.flush()
    book = db.get(FinanceBook, int(book_id))
    if book is None:
        book = get_default(db, tenant_id)
    assert book is not None
    return book


def default_book_id(db: Session, tenant_id: int) -> int:
    return ensure_default(db, tenant_id).id


def resolve_book(
    db: Session, tenant_id: int, public_id: uuid.UUID | str | None, *, create_default: bool = False
) -> FinanceBook | None:
    """Aktives Buch einer Anfrage: ausdrückliches Buch (public_id) oder das Standard-Buch. Ein fremdes
    oder unbekanntes Buch ergibt eine ``BookError`` (die Route antwortet 404). Ohne ``public_id`` und
    ohne vorhandenes Standard-Buch: ``None`` auf Lesewegen; Schreibwege setzen ``create_default`` und
    legen das Standard-Buch bei Bedarf lazy an (kein Schreiben auf GET, SECURITY-RULES 3.1)."""
    if public_id is None:
        book = get_default(db, tenant_id)
        if book is None and create_default:
            book = ensure_default(db, tenant_id)
        return book
    book = public_id_service.get_by_public_id(db, FinanceBook, public_id, tenant_id=tenant_id)
    if book is None:
        raise BookError("Buch nicht gefunden.", code="not_found")
    return book


def resolve_book_id(
    db: Session, tenant_id: int, public_id: uuid.UUID | str | None, *, create_default: bool = False
) -> int:
    """Interne ID des aktiven Buchs; auf Lesewegen ohne vorhandenes Standard-Buch ``0`` (passt zu keiner
    Zeile → leere, korrekte Antwort für eine Organisation ohne Finanzdaten)."""
    book = resolve_book(db, tenant_id, public_id, create_default=create_default)
    return book.id if book is not None else 0


# ── Verwaltung ──────────────────────────────────────────────────────────────────

def create_book(
    db: Session,
    tenant_id: int,
    *,
    name: str,
    method: str,
    chart: str | None,
    currency: str | None,
    actor_user_id: int | None,
) -> FinanceBook:
    """Neues Buch anlegen (nie Standard; das Standard-Buch entsteht nur bei der Migration/ersten
    Nutzung). Danach legt der Aufrufer die Vorlage/Kategorien an (ledger_service)."""
    cleaned = _clean_name(name)
    chart = _validate_method_chart(method, chart)
    # Standard-Buch sicherstellen, damit es immer genau ein Standard-Buch gibt.
    ensure_default(db, tenant_id)
    cur = (currency or "").strip() or db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"
    next_sort = (
        db.scalar(select(FinanceBook.sort_index).where(FinanceBook.tenant_id == tenant_id).order_by(FinanceBook.sort_index.desc()).limit(1))
        or 0
    ) + 1
    book = FinanceBook(
        tenant_id=tenant_id, name=cleaned, method=method, chart=chart, currency=cur,
        is_default=False, sort_index=next_sort, created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(book)
    db.flush()
    return book


def rename_book(db: Session, book: FinanceBook, *, name: str, actor_user_id: int | None) -> FinanceBook:
    book.name = _clean_name(name)
    book.updated_by = actor_user_id
    db.flush()
    return book


def set_default(db: Session, tenant_id: int, book: FinanceBook, *, actor_user_id: int | None) -> FinanceBook:
    """Buch zum Standard machen. Das bisherige Standard-Buch verliert die Markierung (im selben
    Transaktionsschritt; der Teilindex ``uq_finance_book_default`` erlaubt die kurze Lücke)."""
    if book.is_archived:
        raise BookError("Ein archiviertes Buch kann nicht Standard sein.", code="archived")
    if book.is_default:
        return book
    current = get_default(db, tenant_id)
    if current is not None:
        current.is_default = False
        current.updated_by = actor_user_id
        db.flush()
    book.is_default = True
    book.updated_by = actor_user_id
    db.flush()
    return book


def set_archived(db: Session, tenant_id: int, book: FinanceBook, *, archived: bool, actor_user_id: int | None) -> FinanceBook:
    if archived and book.is_default:
        raise BookError("Das Standard-Buch kann nicht archiviert werden.", code="default_archived")
    if not archived and book.is_archived and book.method == "double":
        # Rückweg-Schutz (1.19): ein doppisches Buch nicht wieder aktivieren, während die Buchhaltung der Organisation aus
        # ist - sonst liefe es unsichtbar weiter (Ausschalten zählt nur aktive Bücher).
        from app.core import accounting_switch

        if not accounting_switch.switch_on(db, tenant_id):
            raise BookError("Zuerst die Buchhaltung einschalten.", code="accounting_disabled")
    book.is_archived = archived
    book.updated_by = actor_user_id
    db.flush()
    return book
