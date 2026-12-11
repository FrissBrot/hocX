"""Bussen ein-/ausschaltbar (1.15): die eine zentrale Abfrage für das ganze Bussen-System.

Das Bussen-System ist an zwei Stellen schaltbar:

- **Abo-Feature** ``fines`` (permissions/features.json, Plattform-Administration). ``todo_fines``
  (Pendenzen-Bussen) ist ein Zusatzmodul darauf und braucht ``fines``.
- **Organisationsschalter** ``tenant.fines_enabled`` (Einstellungen › Finanzen, settings.manage,
  auditiert). Standard aus; Bestand mit Bussen-Daten bleibt an (Migration 1030).

Ist der Schalter aus, verschwinden ``fines`` und ``todo_fines`` für die Anfrage aus den wirksamen
Features des Kontos (``build_current_user`` → :func:`effective_features`). Damit greifen alle
vorhandenen Prüfungen ohne eigene Abfrage: ``require_feature(user, F.FINES)``,
``require_permission(user, P.FINES_MANAGE)`` (das Recht ist an ``fines`` gebunden),
``user.can(...)``, das Dashboard (Widget-Feature) und im Frontend ``featureAccess``/``can`` sowie
``useFinesEnabled()``. Daten bleiben unverändert; nach dem Wiedereinschalten ist alles wieder da.

Wege ohne angemeldetes Konto (Hintergrundjobs, Dokument-Rendering, Benachrichtigungen) fragen
:func:`fines_enabled` mit der Datenbank.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.features_generated import FEATURES, F

# Features, die der Organisationsschalter mit ausschaltet
FINE_FEATURES: frozenset[str] = frozenset({F.FINES.value, F.TODO_FINES.value})

# Fehlercode, wenn ein Bussen-Weg bei ausgeschaltetem Schalter aufgerufen wird
DISABLED_CODE = "fines_disabled"


def effective_features(
    full: frozenset[str], read_only: frozenset[str], *, switch_on: bool,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Wirksame Features (voll, nur lesend) und die vom Schalter ausgeblendeten gebuchten Codes.

    Setzt zudem ``requires`` der Bussen-Features durch (Security-Review 1.15): ``fines`` wirkt nie
    stärker als ``finance``, ``todo_fines`` nie stärker als ``finance`` und ``fines`` - sonst hätte
    eine inkonsistente Buchung (finance nur lesend, fines voll) Kassen-Schreibwege über
    ``fines.manage`` geöffnet."""
    if not switch_on:
        hidden = (full | read_only) & FINE_FEATURES
        return full - FINE_FEATURES, read_only - FINE_FEATURES, hidden
    full_set, read_set = set(full), set(read_only)
    for code in (F.FINES.value, F.TODO_FINES.value):  # Reihenfolge: todo_fines hängt an fines
        for required in FEATURES[code].requires:
            if required in full_set:
                continue
            if code in full_set:
                full_set.discard(code)
                if required in read_set:
                    read_set.add(code)
            if required not in read_set:
                read_set.discard(code)
    return frozenset(full_set), frozenset(read_set), frozenset()


def booked_access(db: Session, tenant_id: int, code: str = F.FINES.value) -> str | None:
    """Buchungsstand eines Bussen-Features ohne Schalter: 'full', 'read_only' oder None."""
    from app.models import TenantFeature

    return db.scalar(
        select(TenantFeature.access).where(TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code == code)
    )


def switch_on(db: Session, tenant_id: int) -> bool:
    """Organisationsschalter (tenant.fines_enabled)."""
    from app.models import Tenant

    return bool(db.scalar(select(Tenant.fines_enabled).where(Tenant.id == tenant_id)))


def fines_enabled(db: Session, tenant_id: int | None, *, write: bool = False, code: str = F.FINES.value) -> bool:
    """Bussen für die Organisation wirksam: Schalter an und Feature gebucht (``write=True``: voll,
    sonst auch nur lesend). ``code=F.TODO_FINES`` für Pendenzen-Bussen (braucht zusätzlich fines).
    Für Wege ohne Konto (Jobs, Dokumente, Benachrichtigungen); in Requests genügt
    ``user.has_feature`` bzw. ``require_feature``."""
    if tenant_id is None or not switch_on(db, tenant_id):
        return False
    # wie effective_features: auch die Voraussetzung finance (requires) muss im selben Zustand gebucht sein
    codes = {F.FINANCE.value, F.FINES.value, code}
    allowed = ("full",) if write else ("full", "read_only")
    from app.models import TenantFeature

    rows = db.execute(
        select(TenantFeature.feature_code, TenantFeature.access).where(
            TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code.in_(codes)
        )
    ).all()
    found = {row.feature_code: row.access for row in rows}
    return all(found.get(item) in allowed for item in codes)
