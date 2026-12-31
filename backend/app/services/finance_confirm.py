"""Zusätzliche Bestätigung (Step-up) für Finanzaktionen (P4-O1, 1.17; Entscheid E7/F-160 b).

Buchungen ändern, löschen oder stornieren (auch Journal-Storno, Bankzeile rückgängig, Abschreibung stornieren), ein Konto bzw. einen Beleg löschen, ein abgeschlossenes
Geschäftsjahr wiedereröffnen, kassierte Bussen wieder öffnen und Bussen zurückerstatten verlangen eine frische Anmeldung bzw.
Bestätigung mit dem Faktor (``step_up.require_recent_auth``, Fenster für Verwaltungsaktionen) -
nach dem Muster der bestätigten Finanzaktionen (Herabstufen eines Belegs,
``classification_change.ensure_lowering_allowed``). Ein gestohlenes Session-Cookie genügt damit
nicht, um Buchungen still zu verändern oder Geld zurückzubuchen. Die Route prüft zuerst ihr Recht,
dann diese Bestätigung, erst danach lädt sie das Objekt. Das Frontend fragt den Faktor bei
403 ``step_up_required`` selbst ab und wiederholt die Aktion (``lib/api/client.ts``).
"""
from __future__ import annotations

from app.core.security import CurrentUser

# Feste Kennungen (Ereignis stepup.required); Tests prüfen, dass jede Route ihre nennt
ACTIONS = frozenset({
    "finance.transaction_update",
    "finance.transaction_delete",
    "finance.transaction_reverse",
    # Innentransfer rückgängig (Paket 5): storniert beide Beine, bucht Geld zwischen den Büchern zurück
    "finance.transfer_reverse",
    # Kassenübergabe bestätigen (Paket 6): friert den Stand je Geldkonto fälschungssicher ein
    "finance.handover_confirm",
    # Doppelte Buchhaltung: Storno einer Journalbuchung bzw. einer Abschreibung und Rückgängig einer
    # gebuchten Bankzeile stornieren Buchungen wie ``transaction_reverse``
    "finance.journal_reverse",
    "finance.depreciation_reverse",
    "finance.bank_line_undo",
    "finance.account_delete",
    "finance.receipt_delete",
    "finance.fiscal_year_reopen",
    # Rückweg doppelt -> Kassenbuch (1.19): ändert die Methode des Buchs für alle kommenden Jahre
    "finance.method_back",
    "finance.fine_refund",
    # Kassierte Busse wieder öffnen: entfernt die Einzugsbuchung samt Belegen
    "finance.fine_reopen",
    # Lieferantenrechnungen (1.19 GP6): Zahlung rückgängig (bucht Geld zurück) und Storno einer erfassten Rechnung
    "finance.supplier_payment_reverse",
    "finance.supplier_invoice_cancel",
    # Vier-Augen bei Lieferantenrechnungen ein-/ausschalten: ändert eine Kontrolle über Zahlungen
    "finance.supplier_four_eyes",
    # Restbetrag einer Lieferantenrechnung abschreiben (1.19 GP6b): mindert Aufwand und Vorsteuer ohne Geldfluss
    "finance.supplier_invoice_write_off",
    # Kundenrechnung als Verlust ausbuchen bzw. die Ausbuchung stornieren (1.19 M7): Debitorenverlust und MWST-Minderung
    "finance.invoice_write_off",
    "finance.invoice_write_off_reverse",
    # Guthaben als Einnahme behalten (1.19 Ü1): macht aus einer Verbindlichkeit Ertrag, ohne Geldfluss
    "finance.credit_keep",
    # «MWST abgerechnet bis» früher setzen oder aufheben (2230): lockert die Sperre abgerechneter MWST-Perioden
    "finance.vat_settled_lower",
})


def require_confirmation(user: CurrentUser, action: str) -> None:
    """403 ``step_up_required``, wenn die letzte starke Anmeldung der Sitzung zu alt ist."""
    from app.auth_security.step_up import ADMIN, require_recent_auth

    if action not in ACTIONS:
        raise ValueError(f"Unbekannte Finanzaktion für die Bestätigung: {action}")
    require_recent_auth(user, kind=ADMIN, action=action)
