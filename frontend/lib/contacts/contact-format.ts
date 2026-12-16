// Kontaktdaten der Personen (hocX 1.17, P2): Typen, Anzeige und Fehlertexte für die Karte auf der
// Personenseite, «Mein Profil» und die Dialoge (Bearbeiten, Verlauf). Backend: routes/person_contacts.py,
// services/person_contact_service.py (prüft und normalisiert; hier wird nur angezeigt).

import { ApiError } from "@/lib/api/client";
import { apiErrorCode, apiErrorParams } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";

export type PersonContact = {
  nickname: string | null;
  birthdate: string | null;
  phone_mobile: string | null;
  phone_other: string | null;
  address_extra: string | null;
  street: string | null;
  zip: string | null;
  town: string | null;
  country: string | null;
  updated_at: string | null;
};

export type ContactField = "nickname" | "birthdate" | "phone_mobile" | "phone_other" | "address_extra" | "street" | "zip" | "town" | "country";

export type ContactChangeSource = "self" | "manual" | "import" | "hitobito" | "retention";

export type PersonContactChange = {
  field: ContactField;
  old_value: string | null;
  new_value: string | null;
  source: ContactChangeSource;
  changed_at: string;
  actor_name: string | null;
};

export type ContactEraseResult = { field: ContactField; history_removed: number };

/** Reihenfolge in Formular, Verlauf und Auswahl «Wert samt Verlauf entfernen». */
export const CONTACT_FIELDS: ContactField[] = ["nickname", "address_extra", "street", "zip", "town", "country", "phone_mobile", "phone_other", "birthdate"];

/** Höchstlängen wie im Backend (MAX_LENGTH in person_contact_service.py). */
export const CONTACT_MAX_LENGTH: Partial<Record<ContactField, number>> = { nickname: 60, address_extra: 200, street: 200, zip: 20, town: 100, phone_mobile: 40, phone_other: 40 };

export const DEFAULT_COUNTRY = "CH";

export const EMPTY_CONTACT: PersonContact = {
  nickname: null, birthdate: null, phone_mobile: null, phone_other: null, address_extra: null, street: null, zip: null, town: null, country: null, updated_at: null,
};

/** Ob ausser dem Übernamen etwas erfasst ist (Adresse, Telefon, Geburtsdatum). */
export function hasContactDetails(contact: PersonContact): boolean {
  return CONTACT_FIELDS.some((field) => field !== "nickname" && field !== "country" && Boolean(contact[field]));
}

/**
 * Telefonnummer gruppiert anzeigen. Gespeichert ist E.164 (`+41791234567`); Schweiz und Liechtenstein
 * wie gewohnt (`+41 79 123 45 67`, `+423 123 45 67`), sonst Landesvorwahl und Rest in Dreiergruppen.
 * Unbekannte Formen bleiben unverändert.
 */
export function formatPhone(value: string | null | undefined): string {
  const raw = (value ?? "").trim();
  if (!/^\+[1-9]\d{6,14}$/.test(raw)) return raw;
  if (raw.startsWith("+41") && raw.length === 12) {
    const rest = raw.slice(3);
    return `+41 ${rest.slice(0, 2)} ${rest.slice(2, 5)} ${rest.slice(5, 7)} ${rest.slice(7)}`;
  }
  if (raw.startsWith("+423") && raw.length === 11) {
    const rest = raw.slice(4);
    return `+423 ${rest.slice(0, 3)} ${rest.slice(3, 5)} ${rest.slice(5)}`;
  }
  // Landesvorwahl: 1 (Nordamerika), 7 (Russland/Kasachstan), sonst zwei Stellen (DE, AT, FR, IT …)
  const ccLength = /^\+[17]/.test(raw) ? 1 : 2;
  const cc = raw.slice(1, 1 + ccLength);
  const groups = raw.slice(1 + ccLength).match(/.{1,3}/g) ?? [];
  return `+${cc} ${groups.join(" ")}`;
}

/** Landesname in der UI-Sprache (ISO 3166-1 alpha-2); ohne Intl-Unterstützung der Code. */
export function countryName(code: string | null | undefined, locale: string): string {
  if (!code) return "";
  try {
    return new Intl.DisplayNames([locale], { type: "region" }).of(code) ?? code;
  } catch {
    return code;
  }
}

/** Adresse als Zeilen (Zusatz, Strasse, PLZ Ort, Land nur ausserhalb der Schweiz). */
export function addressLines(contact: PersonContact, locale: string): string[] {
  const lines = [contact.address_extra, contact.street, [contact.zip, contact.town].filter(Boolean).join(" ")].filter((line): line is string => Boolean(line));
  if (contact.country && contact.country !== DEFAULT_COUNTRY) {
    lines.push(countryName(contact.country, locale));
  }
  return lines;
}

/** Wert eines Felds für die Anzeige (Verlauf, Bestätigung): Telefon gruppiert, Datum TT.MM.JJJJ, Land als Name. */
export function formatContactValue(field: ContactField, value: string | null | undefined, locale: string): string {
  if (!value) return "";
  if (field === "phone_mobile" || field === "phone_other") return formatPhone(value);
  if (field === "birthdate") return formatDate(value);
  if (field === "country") return countryName(value, locale);
  return value;
}

type Translate = ((key: string, values?: Record<string, string | number>) => string) & { has: (key: string) => boolean };

/** Feld, auf das sich ein Fehler bezieht (`detail.params.field`), falls bekannt. */
export function contactErrorField(error: unknown): ContactField | null {
  const field = apiErrorParams(error).field;
  return typeof field === "string" && (CONTACT_FIELDS as string[]).includes(field) ? (field as ContactField) : null;
}

/**
 * Übersetzte Meldung zu den Fehlercodes `contact_*` (Namespace `contactDetails`, Schlüssel
 * `errors.<code>` mit `{field}` = Feldname in der UI-Sprache). Unbekannte Codes: Meldung des
 * Backends bzw. `fallback`.
 */
export function contactErrorMessage(error: unknown, t: Translate, fallback: string): string {
  const code = apiErrorCode(error);
  if (code && t.has(`errors.${code}`)) {
    const field = contactErrorField(error);
    return t(`errors.${code}`, { field: field ? t(`fields.${field}`) : "" });
  }
  if (error instanceof ApiError && error.status === 422) return t("errors.contact_invalid");
  return error instanceof Error && error.message ? error.message : fallback;
}

/** 403 ohne MFA-Nachweis der Sitzung (Recht vorhanden, Faktor fehlt bzw. nicht bestätigt). */
export function isContactMfaError(error: unknown): boolean {
  return apiErrorCode(error) === "contact_details_mfa_required";
}
