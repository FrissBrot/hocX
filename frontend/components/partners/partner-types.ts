// Typen der Geschäftspartner-Oberfläche (1.19 GP2-UI). Spiegeln backend/app/schemas/business_partner.py.

export type PartnerKind = "person" | "organization";
export type PartnerRole = "debtor" | "creditor" | "customer" | "supplier";
export type PartnerSource = "manual" | "hitobito" | "invoice_history";

export const PARTNER_ROLES: PartnerRole[] = ["debtor", "creditor", "customer", "supplier"];
/** Rollen, die eine IBAN tragen dürfen (CHECK in der Datenbank). */
export const IBAN_ROLES: PartnerRole[] = ["creditor", "supplier"];

export type PartnerListItem = {
  id: string;
  number: number;
  kind: PartnerKind;
  display_name: string;
  is_member: boolean;
  roles: PartnerRole[];
  status: "active" | "archived";
  anonymized: boolean;
  source: PartnerSource;
  /** Nur bei Firmen; Privatpersonen zeigen «Adresse vorhanden» */
  town: string | null;
  has_address: boolean;
  member_id: string | null;
  /** Nur mit Finanzrecht, sonst null */
  open_invoices: number | null;
};

export type PartnerListResponse = {
  items: PartnerListItem[];
  total: number;
  /** Anzahl je Rolle und «all» für die Reiter (gleiche Filter ausser der Rolle) */
  role_counts?: Partial<Record<"all" | PartnerRole, number>>;
};

export type PartnerRead = {
  id: string;
  number: number;
  kind: PartnerKind;
  member_id: string | null;
  display_name: string;
  name: string | null;
  first_name: string | null;
  last_name: string | null;
  address_extra: string | null;
  street: string | null;
  building_number: string | null;
  postal_code: string | null;
  town: string | null;
  country: string | null;
  email: string | null;
  language: string | null;
  iban: string | null;
  note: string | null;
  roles: PartnerRole[];
  source: PartnerSource;
  status: "active" | "archived";
  archived_at: string | null;
  anonymized_at: string | null;
  private_hidden: boolean;
  has_address: boolean;
  lock_version: number;
  created_at: string;
  updated_at: string;
};

export type PartnerSimilar = {
  id: string;
  number: number;
  kind: PartnerKind;
  display_name: string;
  town: string | null;
  status: string;
};

export type PartnerInvoiceRow = {
  id: string;
  number: string | null;
  status: string;
  book_id: string | null;
  book_name: string | null;
  currency: string;
  total_rappen: number;
  open_rappen: number;
  issue_date: string | null;
  due_date: string | null;
};

export type PartnerCreditRow = {
  id: string;
  status: string;
  amount_rappen: number;
  book_id: string | null;
  book_name: string | null;
  created_at: string;
};

export type PartnerSummary = {
  /** Zähler nur mit dem Recht des Bereichs, sonst null */
  invoices: number | null;
  supplier_invoices: number | null;
  projects: number | null;
  payer_links: number | null;
  can_delete: boolean;
  finance: {
    invoices: PartnerInvoiceRow[];
    invoice_total: number;
    open_count: number;
    open_rappen: number;
    currency: string;
    credits: PartnerCreditRow[];
    credit_rappen: number;
    reminder_block_reason: string | null;
    reminder_block_until: string | null;
  } | null;
  suppliers: { open_count: number; total: number } | null;
};

export type PayerLinkStatus = "suggested" | "confirmed" | "rejected" | "ended";

export type PayerLink = {
  id: string;
  member_id: string | null;
  member_name: string;
  partner_id: string;
  partner_number: number;
  partner_name: string;
  status: PayerLinkStatus;
  source: string;
  valid_from: string;
  valid_to: string | null;
  confirmed_at: string | null;
  lock_version: number;
};

export type PayerLinkList = { items: PayerLink[] };

/** Rechte und Features der Partnerseiten (Serverseite berechnet, das Backend prüft je Aufruf selbst). */
export type PartnerAccess = {
  manage: boolean;
  /** participants.contact_details (Privatadressen; zusätzlich MFA, prüft das Backend) */
  contactDetails: boolean;
  /** finances.read + invoicing: Rechnungen, Guthaben, offene Posten */
  financeRead: boolean;
  /** finances.manage + invoicing: Zahler zuordnen, Mahnsperre (mit partners.manage) */
  financeManage: boolean;
  /** finances.read + finance: Lieferantenrechnungen verlinken */
  supplierRead: boolean;
  /** projects.read + Feature projects */
  projects: boolean;
  /** participants.read: Mitglieder wählen/verlinken */
  participants: boolean;
  /** participants.export: Auskunft */
  dataExport: boolean;
};

export type PartnerContact = {
  id: string;
  first_name: string | null;
  last_name: string | null;
  function: string | null;
  email: string | null;
  phone: string | null;
  is_primary: boolean;
  note: string | null;
  archived_at: string | null;
  anonymized_at: string | null;
  lock_version: number;
  created_at: string;
  updated_at: string;
};

export type PartnerNote = { id: string; body: string; created_at: string; author: string | null; own: boolean };

export type InvoiceSuggestion = {
  key: string;
  name: string;
  variants: string[];
  count: number;
  last_issue_date: string | null;
  has_address: boolean;
  address_hidden: boolean;
  street: string | null;
  postal_code: string | null;
  town: string | null;
  similar_id: string | null;
  similar_name: string | null;
};

export type InvoiceSuggestionList = { items: InvoiceSuggestion[]; can_adopt: boolean };
