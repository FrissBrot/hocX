"use client";

// Buchhaltung ein-/ausgeschaltet (F3, 1.18) - eine zentrale Abfrage im Frontend für die
// Benutzerführung (das Backend prüft jeden Weg selbst, backend/app/core/accounting_switch.py).
//
// Das Backend blendet das Feature `accounting` aus den Features der Session aus, wenn die
// Organisation die Buchhaltung nicht eingeschaltet hat (Einstellungen › Finanzen) oder es nicht im
// Abo ist. Darum genügt hier `featureAccess(session, "accounting")`; der Reiter «Berichte» und die
// Seite `/finances/reports` erscheinen nur, wenn die doppelte Buchhaltung läuft.

import { createContext, type ReactNode, useContext } from "react";

import { type FeatureSession } from "@/lib/fines-access";
import { featureAccess } from "@/lib/permissions";

// Ohne Provider (Einzeltests von Komponenten) ist die Buchhaltung aus; in der App setzt die
// App-Shell den Wert immer aus der Session.
const AccountingContext = createContext<boolean>(false);

export function AccountingProvider({ session, children }: { session: FeatureSession; children: ReactNode }) {
  return <AccountingContext.Provider value={featureAccess(session, "accounting") !== "none"}>{children}</AccountingContext.Provider>;
}

/** Buchhaltung sichtbar? Der Reiter «Berichte» und die Jahresrechnung prüfen diesen Hook. */
export function useAccountingEnabled(): boolean {
  return useContext(AccountingContext);
}
