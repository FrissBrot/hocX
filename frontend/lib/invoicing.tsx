"use client";

// Rechnungen ein-/ausgeschaltet (F4, 1.18) - eine zentrale Abfrage im Frontend für die
// Benutzerführung (das Backend prüft jeden Weg selbst). Das Backend blendet das Feature
// `invoicing` aus den Features der Session aus, wenn es nicht im Abo oder nicht eingeschaltet ist.
// Darum genügt hier `featureAccess(session, "invoicing")`; der Reiter «Rechnungen» und die Seite
// /finances/invoices erscheinen nur, wenn das Feature verfügbar ist.

import { createContext, type ReactNode, useContext } from "react";

import { type FeatureSession } from "@/lib/fines-access";
import { featureAccess } from "@/lib/permissions";

// Ohne Provider (Einzeltests von Komponenten) sind Rechnungen aus; in der App setzt die App-Shell
// den Wert immer aus der Session.
const InvoicingContext = createContext<boolean>(false);

export function InvoicingProvider({ session, children }: { session: FeatureSession; children: ReactNode }) {
  return <InvoicingContext.Provider value={featureAccess(session, "invoicing") !== "none"}>{children}</InvoicingContext.Provider>;
}

/** Rechnungen sichtbar? Der Reiter «Rechnungen» und die Rechnungsseite prüfen diesen Hook. */
export function useInvoicingEnabled(): boolean {
  return useContext(InvoicingContext);
}
