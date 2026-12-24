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

// Lieferantenrechnungen (1.19 GP6): Feature «finance» UND «business_partners» (der Lieferant ist ein Geschäftspartner).
// Derselbe Provider der App-Shell setzt beide Werte aus der Session.
const SupplierInvoicesContext = createContext<boolean>(false);

export function InvoicingProvider({ session, children }: { session: FeatureSession; children: ReactNode }) {
  const suppliers = featureAccess(session, "finance") !== "none" && featureAccess(session, "business_partners") !== "none";
  return (
    <InvoicingContext.Provider value={featureAccess(session, "invoicing") !== "none"}>
      <SupplierInvoicesContext.Provider value={suppliers}>{children}</SupplierInvoicesContext.Provider>
    </InvoicingContext.Provider>
  );
}

/** Lieferantenrechnungen sichtbar? Reiter «Lieferantenrechnungen» und die Seite prüfen diesen Hook. */
export function useSupplierInvoicesEnabled(): boolean {
  return useContext(SupplierInvoicesContext);
}

/** Rechnungen sichtbar? Der Reiter «Rechnungen» und die Rechnungsseite prüfen diesen Hook. */
export function useInvoicingEnabled(): boolean {
  return useContext(InvoicingContext);
}
