// Stammdaten der Organisation (1.15): Kontakt- und Rechnungsangaben für die Fusszeile von Dokumenten
// (später auch QR-Rechnung). Backend: GET/PUT /api/organization-details (settings.manage),
// services/organization_details_service.py. Darstellung wie documents/brand.py::effective_contact.

import { useEffect, useState } from "react";

import { ApiError, browserApiFetch } from "@/lib/api/client";
import { registerSessionCache } from "@/lib/session-caches";

export type OrganizationDetails = {
  street: string;
  house_number: string;
  address_extra: string;
  postal_code: string;
  city: string;
  country: string;
  phone: string;
  email: string;
  website: string;
  bank_name: string;
  iban: string;
  uid: string;
  footer_note: string;
};

export const EMPTY_ORGANIZATION_DETAILS: OrganizationDetails = {
  street: "",
  house_number: "",
  address_extra: "",
  postal_code: "",
  city: "",
  country: "CH",
  phone: "",
  email: "",
  website: "",
  bank_name: "",
  iban: "",
  uid: "",
  footer_note: "",
};

/** Teile der Adresse in Eingabereihenfolge (Strasse, Nr., Zusatz, PLZ, Ort, Land). */
export const ADDRESS_PARTS = ["street", "house_number", "address_extra", "postal_code", "city", "country"] as const;
export type AddressPart = (typeof ADDRESS_PARTS)[number];
export type AddressValues = Record<AddressPart, string>;

/** Längen wie im Backend (Migration 1030; Strasse/PLZ/Ort nach QR-Rechnung). */
export const ORGANIZATION_DETAILS_MAX: Record<Exclude<keyof OrganizationDetails, "country">, number> = {
  street: 70,
  house_number: 16,
  address_extra: 300,
  postal_code: 16,
  city: 35,
  phone: 40,
  email: 200,
  website: 200,
  bank_name: 120,
  iban: 42,
  uid: 120,
  footer_note: 300,
};

/** Länder zur Auswahl (ISO); ein anderer gespeicherter Wert bleibt wählbar. Namen über Intl. */
export const COUNTRY_CHOICES = ["CH", "LI", "DE", "AT", "FR", "IT"] as const;

export function countryName(code: string, locale: string): string {
  try {
    return new Intl.DisplayNames([locale], { type: "region" }).of(code) ?? code;
  } catch {
    return code;
  }
}

// Ein Abruf je Seite für alle Leser (Erscheinungsbild, Kopf-/Fusszeile im Designer); Speichern ersetzt ihn
let cached: Promise<OrganizationDetails> | null = null;
// Abmelden/Kontowechsel leert den Speicher (Adresse, Bank, IBAN; lib/session-caches.ts, PRIV-019)
registerSessionCache(() => {
  cached = null;
});

export async function loadOrganizationDetails({ fresh = false }: { fresh?: boolean } = {}): Promise<OrganizationDetails> {
  if (!cached || fresh) {
    cached = browserApiFetch<OrganizationDetails>("/api/organization-details").then((details) => ({ ...EMPTY_ORGANIZATION_DETAILS, ...details }));
    cached.catch(() => {
      cached = null;
    });
  }
  return cached;
}

export async function saveOrganizationDetails(details: OrganizationDetails): Promise<OrganizationDetails> {
  const saved = await browserApiFetch<OrganizationDetails>("/api/organization-details", { method: "PUT", body: JSON.stringify(details) });
  const next = { ...EMPTY_ORGANIZATION_DETAILS, ...saved };
  cached = Promise.resolve(next);
  return next;
}

/** Stammdaten zum Anzeigen (Erscheinungsbild); null = noch nicht geladen oder ohne Recht
 *  (settings.manage), dann zeigt die Oberfläche keine Organisationswerte. */
export function useOrganizationDetailsValue(enabled = true): OrganizationDetails | null {
  const [details, setDetails] = useState<OrganizationDetails | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    loadOrganizationDetails()
      .then((value) => {
        if (active) setDetails(value);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [enabled]);
  return details;
}

/** Feld und Code eines 422 der Route (z. B. {field: "iban", code: "iban_invalid"}). */
export function organizationDetailsError(error: unknown): { field: string; code: string } | null {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== "object") return null;
  const detail = error.detail as { field?: unknown; code?: unknown };
  return typeof detail.field === "string" && typeof detail.code === "string" ? { field: detail.field, code: detail.code } : null;
}

export function sameDetails(a: OrganizationDetails, b: OrganizationDetails): boolean {
  return (Object.keys(EMPTY_ORGANIZATION_DETAILS) as (keyof OrganizationDetails)[]).every((key) => (a[key] ?? "").trim() === (b[key] ?? "").trim());
}

// ── Darstellung (wie das PDF) ───────────────────────────────────────────────

/** Adresse als Zeilen: Zusatz, «Strasse Nr.», «PLZ Ort» (Ausland «LI-9490 Vaduz»). */
export function addressLines(values: Partial<AddressValues>): string[] {
  const street = [values.street?.trim(), values.house_number?.trim()].filter(Boolean).join(" ");
  let place = [values.postal_code?.trim(), values.city?.trim()].filter(Boolean).join(" ");
  const country = (values.country || "CH").trim().toUpperCase();
  if (place && country !== "CH") place = `${country}-${place}`;
  return [values.address_extra?.trim() ?? "", street, place].filter(Boolean);
}

export function formatIban(value: string): string {
  const compact = value.replace(/\s+/g, "").toUpperCase();
  return compact.replace(/(.{4})/g, "$1 ").trim();
}

/** «Bank · IBAN CH93 …» wie in der Fusszeile. */
export function bankLine(details: Pick<OrganizationDetails, "bank_name" | "iban">): string {
  const iban = details.iban.trim();
  return [details.bank_name.trim(), iban ? `IBAN ${formatIban(iban)}` : ""].filter(Boolean).join(" · ");
}
