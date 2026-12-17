"""Sperrgründe für die Löschfrist der Kontaktdaten Ausgetretener (P7).

Die Löschfrist (``tenant_retention_policy.contact_exit_months``) schlägt vor, Adresse, Telefon und
Geburtsdatum einer vor mehr als X Monaten ausgetretenen Person zu löschen. Manche Module haben einen
Grund, das noch zu verhindern (z. B. offene Rechnungen): sie melden das über diese Registry.

Jedes Modul registriert eine Funktion ``fn(db, tenant_id, user_ids) -> set[int]``, die aus der Menge
der Kandidaten die von ihm gesperrten Personen-IDs zurückgibt, unter einem Grund-Code (``reason``).
Eine Person mit mindestens einem Sperrgrund wird vom Vorschlag und von der automatischen Löschung
ausgenommen (``tenant_retention_service``).

Die Registry ist bewusst schmal: sie liest nur (Ja/Nein je Person), ändert nichts und bindet nichts
Mandantenübergreifendes - der Aufrufer ist bereits auf den Mandanten gescoped.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

from sqlalchemy.orm import Session

# fn(db, tenant_id, user_ids) -> Teilmenge der gesperrten Personen-IDs.
BlockerFn = Callable[[Session, int, set[int]], set[int]]

_REGISTRY: dict[str, BlockerFn] = {}
_bootstrapped = False


def register(reason: str, fn: BlockerFn) -> None:
    """Einen Sperrgrund eintragen (Grund-Code eindeutig; erneutes Registrieren ersetzt)."""
    _REGISTRY[reason] = fn


def _ensure_bootstrapped() -> None:
    """Die fest eingebauten Sperrgründe der Module eintragen (einmalig, beim ersten Zugriff).
    Hält den Import frei von Zyklen (``invoice_service`` erst hier importiert)."""
    global _bootstrapped
    if _bootstrapped:
        return
    _bootstrapped = True

    # F4 (Finanzen): eine Person mit offenen Rechnungen behält ihre Kontaktdaten, solange etwas offen
    # ist. Nutzt den vorhandenen, buchübergreifenden Weg invoice_service.has_open_invoices.
    def _open_invoices(db: Session, tenant_id: int, user_ids: set[int]) -> set[int]:
        from app.services import invoice_service

        return {uid for uid in user_ids if invoice_service.has_open_invoices(db, tenant_id, uid)}

    register("open_invoices", _open_invoices)


def _blockers() -> dict[str, BlockerFn]:
    _ensure_bootstrapped()
    return dict(_REGISTRY)


def blocked_reasons(db: Session, tenant_id: int, user_ids: Iterable[int]) -> dict[int, str]:
    """Je gesperrter Person den (ersten) Sperrgrund. Personen ohne Sperrgrund fehlen in der Karte."""
    ids = set(user_ids)
    reasons: dict[int, str] = {}
    if not ids:
        return reasons
    for reason, fn in _blockers().items():
        for uid in fn(db, tenant_id, ids):
            reasons.setdefault(uid, reason)
    return reasons


def blocked_user_ids(db: Session, tenant_id: int, user_ids: Iterable[int]) -> set[int]:
    """Alle gesperrten Personen-IDs aus der Kandidatenmenge (für den Ausschluss im Vorschlag)."""
    return set(blocked_reasons(db, tenant_id, user_ids))


def blocker_counts(db: Session, tenant_id: int, user_ids: Iterable[int]) -> dict[str, int]:
    """Je Sperrgrund die Anzahl gesperrter Personen (Grund + Anzahl, für Prüfung und Bericht)."""
    ids = set(user_ids)
    counts: dict[str, int] = {}
    if not ids:
        return counts
    for reason, fn in _blockers().items():
        blocked = len(fn(db, tenant_id, ids))
        if blocked:
            counts[reason] = blocked
    return counts
