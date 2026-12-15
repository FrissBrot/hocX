"""Buchhaltung ein-/ausschaltbar (1.18, F1): die eine zentrale Abfrage für die doppelte Buchhaltung.

Wie die Bussen (``core/fines_switch.py``) an zwei Stellen schaltbar:

- **Abo-Feature** ``accounting`` (permissions/features.json, Plattform-Administration, braucht ``finance``).
- **Organisationsschalter** ``tenant_finance_settings.accounting_enabled`` (Einstellungen › Finanzen,
  ``settings.manage``, auditiert, Route ``PUT /finance/accounting/settings``). Standard aus.

Ist der Schalter aus, verschwindet ``accounting`` für die Anfrage aus den wirksamen Features des Kontos
(``build_current_user`` → :func:`effective_features`). Damit greifen ``require_feature(user, F.ACCOUNTING)``,
``require_permission(user, P.FINANCES_CLOSE)`` (das Recht ist an ``accounting`` gebunden) und im Frontend
``featureAccess``. Das einfache Kassenbuch bleibt in beiden Fällen unverändert; Daten bleiben erhalten.

Die Abfrage des Schalters kostet nur dann eine Datenbankabfrage, wenn ``accounting`` überhaupt gebucht
ist. Wege ohne angemeldetes Konto (Jobs, Dokumente) fragen :func:`accounting_enabled`.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.features_generated import FEATURES, F

ACCOUNTING = F.ACCOUNTING.value
ACCOUNTING_FEATURES: frozenset[str] = frozenset({ACCOUNTING})

# Fehlercode, wenn ein Buchhaltungs-Weg bei ausgeschaltetem Schalter aufgerufen wird
DISABLED_CODE = "accounting_disabled"


def booked(full: frozenset[str], read_only: frozenset[str]) -> bool:
    return ACCOUNTING in full or ACCOUNTING in read_only


def effective_features(
    full: frozenset[str], read_only: frozenset[str], *, switch_on: bool,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Wirksame Features (voll, nur lesend) und die vom Schalter ausgeblendeten gebuchten Codes.

    Setzt ``requires`` durch: ``accounting`` wirkt nie stärker als ``finance`` (sonst öffnete eine
    inkonsistente Buchung - finance nur lesend, accounting voll - Kassen-Schreibwege)."""
    if not switch_on:
        hidden = (full | read_only) & ACCOUNTING_FEATURES
        return full - ACCOUNTING_FEATURES, read_only - ACCOUNTING_FEATURES, hidden
    full_set, read_set = set(full), set(read_only)
    for required in FEATURES[ACCOUNTING].requires:
        if required in full_set:
            continue
        if ACCOUNTING in full_set:
            full_set.discard(ACCOUNTING)
            if required in read_set:
                read_set.add(ACCOUNTING)
        if required not in read_set:
            read_set.discard(ACCOUNTING)
    return frozenset(full_set), frozenset(read_set), frozenset()


def switch_on(db: Session, tenant_id: int) -> bool:
    """Organisationsschalter (tenant_finance_settings.accounting_enabled; keine Zeile = aus)."""
    from app.models import TenantFinanceSettings

    return bool(db.scalar(select(TenantFinanceSettings.accounting_enabled).where(TenantFinanceSettings.tenant_id == tenant_id)))


def booked_access(db: Session, tenant_id: int) -> str | None:
    """Buchungsstand von ``accounting`` ohne Schalter: 'full', 'read_only' oder None."""
    from app.models import TenantFeature

    return db.scalar(
        select(TenantFeature.access).where(TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code == ACCOUNTING)
    )


def accounting_enabled(db: Session, tenant_id: int | None, *, write: bool = False) -> bool:
    """Buchhaltung für die Organisation wirksam: Schalter an, ``accounting`` und ``finance`` gebucht
    (``write=True``: beide voll). Für Wege ohne Konto; in Requests genügt ``user.has_feature``."""
    if tenant_id is None or not switch_on(db, tenant_id):
        return False
    from app.models import TenantFeature

    allowed = ("full",) if write else ("full", "read_only")
    rows = db.execute(
        select(TenantFeature.feature_code, TenantFeature.access).where(
            TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code.in_((ACCOUNTING, F.FINANCE.value))
        )
    ).all()
    found = {row.feature_code: row.access for row in rows}
    return found.get(ACCOUNTING) in allowed and found.get(F.FINANCE.value) in allowed
