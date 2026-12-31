"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { EventPicker } from "@/components/finances/booking-event-select";
import { ProjectPicker } from "@/components/finances/booking-project-select";
import { LockedField } from "@/components/ui/locked-field";
import { IbanMissingBanner } from "@/components/finances/iban-missing-banner";
import { InvoiceSettingsModal } from "@/components/finances/invoice-settings-modal";
import { InvoiceA4Preview, type A4Address, type A4Line } from "@/components/finances/invoice-a4-preview";
import { Badge } from "@/components/ui/badge";
import { ActionIcon } from "@/components/ui/action-icons";
import { StatusBanner } from "@/components/ui/status-banner";
import { DateInput } from "@/components/ui/date-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import Link from "next/link";
import type { Route } from "next";
import { browserApiFetch } from "@/lib/api/client";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatDate, formatMoney } from "@/lib/utils/format";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { payableRounding, rateAt, ratePercent } from "@/components/finances/vat-format";
import { useToast } from "@/contexts/toast-context";
import { useConfirm } from "@/contexts/confirm-context";
import type {
  InvoiceBilling,
  FinanceEventOption,
  FinanceProjectOption,
  InvoiceLineInput,
  InvoiceRead,
  InvoiceRecipientOption,
  InvoiceSettings,
  LedgerAccountChart,
  LedgerAccountNode,
} from "@/types/api";
import { swissDateToday } from "@/lib/utils/participant-membership";

/** Projektnummer wie «PR-14» (wie `projectNumber` in components/projects/project-labels.tsx, ohne dessen Namensraum). */
function projectNumberLabel(number: number): string {
  return `PR-${number}`;
}

// «partner» (1.19 GP3/P8, Design Nr. 54): Rechnung an einen Geschäftspartner - wählbar mit «Geschäftspartner sehen»;
// fest bei Entwürfen aus der Verrechnung (Kunde des Projekts)
type RecipientMode = "member" | "third_party" | "partner";
type PartnerRoleCode = "debtor" | "creditor" | "customer" | "supplier";
/** Auswahl eines Geschäftspartners (Liste /api/partners, ohne Adressen von Privatpersonen) */
type PartnerOption = { id: string; display_name: string; roles: PartnerRoleCode[]; town: string | null; has_address: boolean; status?: string };
type PayerMember = { id: string; name: string };
type Language = "de" | "en" | "fr" | "it";

/** Franken-Eingabe (z. B. «12.50») in ganzzahlige Rappen; null = ungültig/leer. */
function toRappen(input: string): number | null {
  const amount = parseAmountInput(input);
  if (amount === null) return null;
  return Math.round(amount * 100);
}

function todayIso(): string {
  return swissDateToday();
}

/** ISO-Datum um Tage verschieben (reine Anzeige, UTC-stabil). */
function addDaysIso(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** Gerundete Minuten als Stunden mit zwei Nachkommastellen (exakt: Vielfache von 3 Minuten). */
function hoursText(minutes: number): string {
  return (Math.round((minutes * 100) / 60) / 100).toFixed(2);
}

/** IBAN in Vierergruppen für die Anzeige. */
function groupIban(iban: string): string {
  const clean = iban.replace(/\s+/g, "");
  return clean.replace(/(.{4})/g, "$1 ").trim();
}

/** Anzeigename eines Ertragskontos aus dem Kontenplan (Nummer + Name), ohne i18n-Abhängigkeit. */
function accountLabel(account: LedgerAccountNode): string {
  const name = account.name ?? "";
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

type LineDraft = {
  key: string;
  description: string;
  quantity: string;
  unit: string;
  income_account_id: string | null;
  event_id: string | null;
  event: FinanceEventOption | null;
  /** MWST-Satz (1.19): Code, null = ohne MWST, undefined = noch nicht gewählt (Vorschlag: höchster gültiger Satz). */
  vat_code?: string | null;
  /** Leistungs-Zeile aus der Verrechnung (1.19 P8): Menge und Satz gesperrt, nur Text/Konto/MWST änderbar. */
  billing_key?: string | null;
  billing_source?: "time" | "charge" | null;
};

function emptyLine(): LineDraft {
  return { key: crypto.randomUUID(), description: "", quantity: "1", unit: "", income_account_id: null, event_id: null, event: null };
}

function lineFrom(line: InvoiceRead["lines"][number]): LineDraft {
  return {
    key: crypto.randomUUID(),
    description: line.description,
    quantity: String(line.quantity),
    unit: (line.unit_rappen / 100).toFixed(2),
    income_account_id: line.income_account_id,
    event_id: line.event_id,
    event: null,
    vat_code: line.vat_code ?? null,
    billing_key: line.billing_key ?? null,
    billing_source: line.billing_source ?? null,
  };
}

/**
 * Editor für eine Rechnung im Entwurf (Rechnungs-Editor v2, F4/Paket 10): Empfänger-Picker
 * (Person oder Dritt-Adresse), Rechnungsdatum, Betreff, Positionen, Zahlungsangaben und eine
 * A4-QR-Live-Vorschau. Der Entwurf wird automatisch gespeichert; «Ausstellen» vergibt Nummer und
 * Referenz serverseitig. Adressinhalte von Personen bleiben hinter dem Kontaktdaten-Recht.
 */
export function InvoiceEditor({
  bk,
  currency,
  invoice,
  canWrite,
  onCancel,
  onSaved,
  showProjects = false,
  showPartners = false,
}: {
  bk: (path: string) => string;
  currency: string;
  canWrite: boolean;
  /** Feld «Projekt» am Kopf (1.19, Brief 67): projects.read + Feature projects. Nur die Zuordnung invoice.project_id */
  showProjects?: boolean;
  /** Empfängerweg «Geschäftspartner» (1.19 Design Nr. 54): partners.read + Feature business_partners */
  showPartners?: boolean;
  invoice: InvoiceRead | null;
  onCancel: () => void;
  onSaved: (invoice: InvoiceRead) => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [recipients, setRecipients] = useState<InvoiceRecipientOption[]>([]);
  const [incomeAccounts, setIncomeAccounts] = useState<LedgerAccountNode[]>([]);
  const [settings, setSettings] = useState<InvoiceSettings | null>(null);
  const [ibanOpen, setIbanOpen] = useState(false);

  // Aktueller serverseitiger Stand (nach dem ersten Autosave gesetzt); liefert id, Nummer, Konto,
  // Referenz und den Empfänger-Snapshot (Adresse nur mit Kontaktdaten-Recht sichtbar).
  const [current, setCurrent] = useState<InvoiceRead | null>(invoice);

  const [mode, setMode] = useState<RecipientMode>(
    invoice?.recipient_kind?.startsWith("partner") ? "partner" : invoice && invoice.recipient_has_address ? "third_party" : "member"
  );
  // Leistungen aus der Verrechnung (1.19 P8): Projekt, Zeilen, Beilage
  const [billing, setBilling] = useState<InvoiceBilling | null>(null);
  const [recipientUserId, setRecipientUserId] = useState<string | null>(null);
  // Geschäftspartner als Empfänger und «Betrifft Mitglied» (1.19 Design Nr. 54)
  const [partnerId, setPartnerId] = useState<string | null>(invoice?.recipient_partner_id ?? null);
  const [partnerOption, setPartnerOption] = useState<PartnerOption | null>(
    invoice?.recipient_partner_id
      ? { id: invoice.recipient_partner_id, display_name: invoice.recipient.name, roles: [], town: invoice.recipient.town || null, has_address: invoice.recipient_has_address }
      : null
  );
  const [subjectId, setSubjectId] = useState<string | null>(invoice?.subject_user_id ?? null);
  const [payerMembers, setPayerMembers] = useState<PayerMember[]>([]);
  const [tp, setTp] = useState({
    name: invoice?.recipient.name ?? "",
    street: invoice?.recipient.street ?? "",
    building_number: invoice?.recipient.building_number ?? "",
    postal_code: invoice?.recipient.postal_code ?? "",
    town: invoice?.recipient.town ?? "",
    country: invoice?.recipient.country ?? "CH",
    email: "",
    language: "de" as Language,
  });
  const [message, setMessage] = useState(invoice?.message ?? "");
  const [issueDate, setIssueDate] = useState(invoice?.draft_issue_date ?? "");
  // Leistungsdatum (1.19): optional, bestimmt bei MWST den Satz; leer = Rechnungsdatum
  const [serviceDate, setServiceDate] = useState(invoice?.service_date ?? "");
  const [invoiceEventId, setInvoiceEventId] = useState<string | null>(invoice?.event_id ?? null);
  // Projekt der Rechnung (1.19, Brief 67). Fest bei Entwürfen aus der Verrechnung und bei einem Projekt, das die
  // Person nicht sieht (Titel fehlt): dann geht das Feld gar nicht mit (das Backend behält den Wert).
  const [invoiceProjectId, setInvoiceProjectId] = useState<string | null>(invoice?.project_id ?? null);
  const invoiceProjectSelected = useMemo<FinanceProjectOption | null>(
    () => (invoice?.project_id && invoice.project_title ? { id: invoice.project_id, number: 0, title: invoice.project_title, status: "" } : null),
    [invoice],
  );
  const projectHidden = Boolean(invoice?.project_id && !invoice.project_title);
  const projectFixed = Boolean(invoice?.lines.some((line) => line.billing_key));
  // Entwurf aus der Verrechnung: Kunde des Projekts als Empfänger fest
  const partnerFixed = projectFixed && mode === "partner";
  const sendProject = showProjects && !projectHidden && !projectFixed;
  const [lines, setLines] = useState<LineDraft[]>(invoice && invoice.lines.length > 0 ? invoice.lines.map(lineFrom) : [emptyLine()]);

  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [issueError, setIssueError] = useState<string | null>(null);
  const [vatBlocked, setVatBlocked] = useState<string | null>(null);

  useEffect(() => {
    browserApiFetch<InvoiceRecipientOption[]>("/api/finance/invoices/recipients")
      .then((data) => setRecipients(data ?? []))
      .catch(() => setRecipients([]));
    browserApiFetch<LedgerAccountChart>(bk("/api/finance/ledger-accounts"))
      .then((chart) => setIncomeAccounts((chart?.accounts ?? []).filter((a) => a.kind === "income" && !a.is_group && !a.is_archived && a.template_key !== "rounding_difference" && a.template_key !== "dunning_fees")))
      .catch(() => setIncomeAccounts([]));
    browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"))
      .then((data) => setSettings(data ?? null))
      .catch(() => setSettings(null));
    if (invoice && invoice.lines.some((line) => line.billing_key)) {
      browserApiFetch<InvoiceBilling>(`/api/finance/invoices/${invoice.id}/billing`)
        .then((data) => setBilling(data ?? null))
        .catch(() => setBilling(null));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // «Betrifft Mitglied»: nur Mitglieder, für die der gewählte Partner bestätigt zahlt (Zahler-Zuordnung)
  useEffect(() => {
    if (mode !== "partner" || partnerFixed || !partnerId || !showPartners) {
      setPayerMembers([]);
      return;
    }
    const controller = new AbortController();
    browserApiFetch<{ items: { member_id: string | null; member_name: string; status: string }[] }>(
      `/api/finance/payers?partner_id=${encodeURIComponent(partnerId)}`, { signal: controller.signal }
    )
      .then((data) => setPayerMembers((data?.items ?? [])
        .filter((link) => link.status === "confirmed" && link.member_id)
        .map((link) => ({ id: link.member_id as string, name: link.member_name }))))
      .catch(() => setPayerMembers([]));
    return () => controller.abort();
  }, [mode, partnerFixed, partnerId, showPartners]);

  useEffect(() => {
    setVatBlocked(null);
  }, [issueDate]);

  const loadPartners = useCallback(async (q: string, signal: AbortSignal): Promise<PartnerOption[]> => {
    const params = new URLSearchParams({ status: "active", limit: "30" });
    if (q) params.set("q", q);
    const result = await browserApiFetch<{ items: PartnerOption[] }>(`/api/partners?${params.toString()}`, { signal });
    return result?.items ?? [];
  }, []);

  const partnerLabel = useCallback((p: PartnerOption) => {
    const roles = p.roles.map((role) => t(`invoices.partnerRole.${role}`)).join(", ");
    const place = p.town ? p.town : p.has_address ? t("invoices.partnerAddressPresent") : t("invoices.partnerAddressMissing");
    return [p.display_name, place, roles].filter(Boolean).join(" · ");
  }, [t]);

  function updateLine(key: string, patch: Partial<LineDraft>) {
    setLines((cur) => cur.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  }

  const lineAmount = useCallback((line: LineDraft): number | null => {
    const unit = toRappen(line.unit);
    const quantity = parseAmountInput(line.quantity);
    if (unit === null || quantity === null) return null;
    // Wie das Backend (invoice_math): Menge auf Hundertstel quantisieren, dann × Einzelpreis und
    // kaufmännisch auf den Rappen runden - sonst weicht die Vorschau bei >2 Nachkommastellen ab.
    const quantityMilli = Math.round(quantity * 100);
    return Math.round((quantityMilli * unit) / 100);
  }, []);

  const total = useMemo(() => lines.reduce((sum, line) => sum + (lineAmount(line) ?? 0), 0), [lines, lineAmount]);

  const selectedRecipient = useMemo(
    () => recipients.find((r) => r.id === recipientUserId) ?? null,
    [recipients, recipientUserId]
  );

  const thirdPartyValid = tp.name.trim() !== "" && tp.postal_code.trim() !== "" && tp.town.trim() !== "";
  const recipientValid = mode === "partner" ? (partnerFixed ? current !== null : partnerId !== null) : mode === "member" ? recipientUserId !== null || current !== null : thirdPartyValid;
  const linesValid =
    lines.length > 0 &&
    lines.every((line) => line.description.trim() !== "" && line.income_account_id !== null && lineAmount(line) !== null && (lineAmount(line) ?? 0) >= 0);
  // Zahlbetrag 0.00 (alle Positionen gratis bzw. auf 0.00 gerundet): keine QR-Rechnung möglich, klare Meldung (1.19)
  const zeroTotal = linesValid && total + payableRounding(total) <= 0;
  const formValid = recipientValid && linesValid && total > 0 && !zeroTotal;

  // Gläubiger/Konto: aus dem gespeicherten Stand (Snapshot), sonst aus den Buch-Einstellungen.
  const creditorIbanRaw = current?.account || settings?.effective_iban || "";
  const hasIban = creditorIbanRaw.trim() !== "";
  const creditorIban = hasIban ? groupIban(creditorIbanRaw) : "";
  const ibanType = current?.account_type ?? (settings?.effective_iban_type === "invalid" ? "none" : settings?.effective_iban_type) ?? settings?.qr_iban_type ?? "none";
  const referenceIsQrr = ibanType === "qr_iban";
  const termsDays = settings?.payment_terms_days ?? 30;
  const dueIso = issueDate ? addDaysIso(issueDate, termsDays) : current?.due_date ?? null;
  // Erinnerungstermine aus der Buch-Konfiguration (Tage nach Fälligkeit), nicht fest verdrahtet.
  const reminderDays = settings?.reminder_after_days ?? [];
  const reminderDates = dueIso ? reminderDays.map((d) => formatDate(addDaysIso(dueIso, d))) : [];

  function recipientPayload(): Record<string, unknown> {
    // Geschäftspartner: aus der Verrechnung fest (Kunde des Projekts), sonst der gewählte Partner samt «Betrifft»
    if (mode === "partner") return partnerFixed || !partnerId ? {} : { recipient_partner_id: partnerId, subject_user_id: subjectId };
    if (mode === "member") return recipientUserId ? { recipient_user_id: recipientUserId } : {};
    return { third_party: { ...tp, email: tp.email.trim() || null } };
  }

  // MWST-Ausweis (1.19): nur bei MWST-pflichtigem Buch; Sätze und Beträge rechnet der Server
  const vatEnabled = Boolean(settings?.vat?.enabled);
  const vatRates = settings?.vat?.current_rates ?? [];
  const defaultVatCode = vatRates[0]?.code ?? null;
  // Satz zum massgebenden Datum sofort zeigen (1.19): Leistungsdatum, sonst geplantes Rechnungsdatum, sonst heute -
  // dieselbe Regel wie der Server; die Beträge rechnet weiterhin der Server beim Speichern.
  const rateDate = serviceDate || issueDate || todayIso();
  const allRates = settings?.vat?.rates ?? [];
  const rateAtDate = (code: string): number | null => rateAt(allRates, code, rateDate);
  const lineVatCode = (line: LineDraft): string | null => (!vatEnabled ? null : line.vat_code === undefined ? defaultVatCode : line.vat_code);

  function buildLines(): InvoiceLineInput[] {
    return lines.map((line) => ({
      description: line.description.trim(),
      quantity: parseAmountInput(line.quantity) ?? 1,
      unit_rappen: toRappen(line.unit) ?? 0,
      income_account_id: line.income_account_id as string,
      event_id: line.event_id ?? null,
      ...(vatEnabled ? { vat_code: lineVatCode(line) } : {}),
      ...(line.billing_key ? { billing_key: line.billing_key } : {}),
    }));
  }

  const billingLines = lines.filter((line) => line.billing_key);
  const hasTimeLines = billingLines.some((line) => line.billing_source === "time");
  const billingMinutes = billing?.lines.filter((l) => l.source === "time" && !l.released).reduce((sum, l) => sum + l.minutes, 0) ?? 0;
  // Positionen von Hand in aktiven Leistungs-Zeilen (Banner und Rückfrage «Entwurf löschen?», Mockup Leistungspositionen)
  const billingChargeCount = billing?.lines.filter((l) => l.source === "charge" && !l.released).reduce((sum, l) => sum + l.charge_ids.length, 0) ?? 0;
  // Alle Zeilen aus dem Projekt entfernt: nur freie Zeilen bleiben (Hinweis mit «Entwurf löschen»)
  const billingEmptied = Boolean(billing && billing.lines.length > 0 && billingLines.length === 0);
  const billingByKey = new Map((billing?.lines ?? []).map((l) => [l.billing_key, l]));

  async function reloadInvoice(id: string) {
    const fresh = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${id}`);
    setCurrent(fresh);
    setLines(fresh.lines.length > 0 ? fresh.lines.map(lineFrom) : [emptyLine()]);
    dirtyRef.current = false;
    const data = await browserApiFetch<InvoiceBilling>(`/api/finance/invoices/${id}/billing`).catch(() => null);
    setBilling(data ?? null);
  }

  async function removeBillingLine(line: LineDraft) {
    const id = idRef.current;
    if (!id || !line.billing_key) return;
    const group = billing?.lines.find((l) => l.billing_key === line.billing_key);
    const ok = await confirm({
      title: t("invoices.billing.removeTitle"),
      message:
        line.billing_source === "time"
          ? t("invoices.billing.removeTimeMessage", { hours: hoursText(group?.minutes ?? 0) })
          : t("invoices.billing.removeChargeMessage"),
      tone: "danger",
      confirmLabel: t("invoices.billing.removeConfirm"),
    });
    if (!ok) return;
    try {
      await pendingRef.current;
      await browserApiFetch(`/api/finance/invoices/${id}/billing/${line.billing_key}/remove`, { method: "POST" });
      await reloadInvoice(id);
      showToast(t("invoices.billing.removed"), "success");
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.actionFailed"), "error");
    }
  }

  async function deleteDraft() {
    const id = idRef.current;
    if (!id) {
      onCancel();
      return;
    }
    const ok = await confirm({
      title: t("invoices.billing.deleteDraftTitle"),
      message: billingLines.length > 0
        ? t("invoices.billing.deleteDraftReleaseMessage", { hours: hoursText(billingMinutes), count: billingChargeCount })
        : t("invoices.billing.deleteDraftMessage"),
      tone: "danger",
      confirmLabel: t("invoices.billing.deleteDraftConfirm"),
    });
    if (!ok) return;
    try {
      await pendingRef.current;
      await browserApiFetch(`/api/finance/invoices/${id}`, { method: "DELETE" });
      showToast(t("invoices.billing.draftDeleted"), "success");
      onCancel();
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.actionFailed"), "error");
    }
  }

  async function setTimesheetMode(value: string) {
    const id = idRef.current;
    if (!id) return;
    try {
      const data = await browserApiFetch<InvoiceBilling>(`/api/finance/invoices/${id}/timesheet-mode`, {
        method: "PUT",
        body: JSON.stringify({ timesheet_mode: value || null }),
      });
      setBilling(data);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "invoices.actionFailed"), "error");
    }
  }

  // Aufstellung des Servers passt nur, solange die Positionen dem gespeicherten Stand entsprechen
  const savedLinesKey = current
    ? JSON.stringify(current.lines.map((l) => [l.description, l.quantity, l.unit_rappen, l.income_account_id, l.vat_code ?? null]))
    : "";
  const draftLinesKey = JSON.stringify(
    buildLines().map((l) => [l.description, l.quantity, l.unit_rappen, l.income_account_id, l.vat_code ?? null])
  );
  // Leistungs- und Rechnungsdatum bestimmen den Satz: auch deren Änderung macht die Aufstellung ungültig
  const dirtyVat =
    savedLinesKey !== draftLinesKey ||
    (current?.service_date ?? "") !== serviceDate ||
    (current?.draft_issue_date ?? "") !== issueDate;

  // --- Autosave ------------------------------------------------------------------------------
  const dirtyRef = useRef(false);
  const idRef = useRef<string | null>(invoice?.id ?? null);
  // Serialisierte Speichervorgänge: ein neuer Lauf wartet auf den vorigen und speichert dann den
  // AKTUELLEN Stand. So gehen keine Änderungen verloren (kein verworfener Folge-Save) und das
  // Ausstellen sieht immer den zuletzt gespeicherten Entwurf (nie ein doppeltes POST).
  const pendingRef = useRef<Promise<InvoiceRead | null> | null>(null);

  const persist = useCallback((): Promise<InvoiceRead | null> => {
    const prior = pendingRef.current;
    const run = (async (): Promise<InvoiceRead | null> => {
      if (prior) {
        try {
          await prior;
        } catch {
          /* Fehler des vorigen Laufs ignoriert - dieser Lauf speichert den aktuellen Stand neu. */
        }
      }
      setSaving(true);
      setSaveError(false);
      try {
        const recipient = recipientPayload();
        const body = {
          ...recipient,
          message: message.trim() || null,
          event_id: invoiceEventId,
          draft_issue_date: issueDate || null,
          set_draft_issue_date: true,
          service_date: serviceDate || null,
          ...(idRef.current ? { set_service_date: true } : {}),
          lines: buildLines(),
          ...(sendProject ? { project_id: invoiceProjectId } : {}),
        };
        let saved: InvoiceRead;
        if (idRef.current) {
          saved = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${idRef.current}`, {
            method: "PATCH",
            body: JSON.stringify({ ...body, clear_event: invoiceEventId === null, ...(sendProject ? { clear_project: invoiceProjectId === null } : {}),
              ...(mode === "partner" && !partnerFixed && partnerId ? { set_subject: true } : {}) }),
          });
        } else {
          saved = await browserApiFetch<InvoiceRead>(bk("/api/finance/invoices"), {
            method: "POST",
            body: JSON.stringify({ ...body, currency: "CHF" }),
          });
        }
        idRef.current = saved.id;
        dirtyRef.current = false;
        setCurrent(saved);
        setSavedAt(new Date().toISOString());
        return saved;
      } catch (error) {
        setSaveError(true);
        showToast(financeErrorMessage(error, t, "invoices.saveFailed"), "error");
        return null;
      } finally {
        setSaving(false);
      }
    })();
    pendingRef.current = run;
    void run.finally(() => {
      if (pendingRef.current === run) pendingRef.current = null;
    });
    return run;
  }, [bk, invoiceEventId, invoiceProjectId, sendProject, issueDate, serviceDate, message, mode, recipientUserId, tp, lines, showToast, t,
    partnerId, subjectId, partnerFixed]);

  // Nur ein gültiger Entwurf wird automatisch gespeichert (ein unvollständiger Entwurf bleibt lokal).
  const snapshot = JSON.stringify({ recipientPayload: recipientPayload(), message, invoiceEventId, invoiceProjectId, issueDate, serviceDate, lines: buildLines() });
  useEffect(() => {
    if (!formValid) return;
    if (!dirtyRef.current) {
      dirtyRef.current = true;
      // beim ersten Rendern keinen Speichervorgang auslösen, wenn nichts geändert wurde
      if (invoice) return;
    }
    const handle = setTimeout(() => {
      void persist();
    }, 1200);
    return () => clearTimeout(handle);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [snapshot, formValid]);

  async function issue() {
    if (!formValid || issuing) {
      setIssueError(t("invoices.issueBlockedHint"));
      return;
    }
    setIssuing(true);
    setIssueError(null);
    try {
      const saved = await persist();
      const id = saved?.id ?? idRef.current;
      if (!id) {
        setIssueError(t("invoices.issueBlockedHint"));
        return;
      }
      const issued = await browserApiFetch<InvoiceRead>(`/api/finance/invoices/${id}/issue`, {
        method: "POST",
        body: JSON.stringify({ issue_date: issueDate || null }),
      });
      showToast(t("invoices.issued"), "success");
      onSaved(issued);
    } catch (error) {
      const detail = (error ?? {}) as { detail?: { code?: string; message?: string } };
      if (detail.detail && typeof detail.detail === "object" && detail.detail.code === "vat_period_settled") {
        // MWST-Periode abgerechnet (1.19 Design Nr. 126): klarer Hinweis oben im Editor
        setVatBlocked(detail.detail.message || t("errors.vat_period_settled"));
      }
      setIssueError(financeErrorMessage(error, t, "invoices.actionFailed"));
    } finally {
      setIssuing(false);
    }
  }

  // Empfänger-Statuszeile (Adresse/E-Mail vorhanden) – nur Ja/Nein, nie Inhalte.
  const recipientStatus = useMemo(() => {
    if (mode !== "member" || !selectedRecipient) return null;
    if (!selectedRecipient.has_address && !selectedRecipient.has_email) {
      return { tone: "danger" as const, label: t("invoices.recipientCannotIssue"), hint: t("invoices.recipientCannotIssueHint") };
    }
    if (!selectedRecipient.has_address) {
      return { tone: "warning" as const, label: t("invoices.recipientEmailOnly"), hint: t("invoices.recipientEmailOnlyHint") };
    }
    return { tone: "neutral" as const, label: t("invoices.recipientHasAddress"), hint: t("invoices.recipientAddressRightHint") };
  }, [mode, selectedRecipient, t]);

  // A4-Vorschau: Empfängerblock. Mitglied ohne sichtbare Adresse → Platzhalter; Dritt-Adresse live.
  const previewDebtor: A4Address | null =
    mode === "partner" && !partnerFixed && partnerId && (!current || current.recipient_partner_id !== partnerId)
      ? { name: partnerOption?.display_name ?? "", line1: "", line2: partnerOption?.town ?? "" }
      : mode === "third_party"
      ? { name: tp.name, line1: [tp.street, tp.building_number].filter(Boolean).join(" "), line2: [tp.postal_code, tp.town].filter(Boolean).join(" ") }
      : current && current.recipient_address_visible && current.recipient.street
        ? {
            name: current.recipient.name,
            line1: [current.recipient.street, current.recipient.building_number].filter(Boolean).join(" "),
            line2: [current.recipient.postal_code, current.recipient.town].filter(Boolean).join(" "),
          }
        : selectedRecipient || current
          ? { name: selectedRecipient?.display_name ?? current?.recipient.name ?? "", line1: "", line2: "" }
          : null;

  const previewLines: A4Line[] = lines.map((line) => ({
    key: line.key,
    description: line.description,
    quantity: parseAmountInput(line.quantity) ?? 1,
    amountRappen: lineAmount(line),
  }));

  const creditorAddress: A4Address = {
    name: current?.creditor.name || "",
    line1: [current?.creditor.street, current?.creditor.building_number].filter(Boolean).join(" "),
    line2: [current?.creditor.postal_code, current?.creditor.town].filter(Boolean).join(" "),
  };

  return (
    <div className="invoice-editor">
      {!hasIban ? (
        <IbanMissingBanner canWrite={canWrite} error={current?.account ? null : settings?.effective_iban_error} capturing={ibanOpen} onCapture={() => setIbanOpen(true)} />
      ) : null}
      <InvoiceSettingsModal
        bk={bk}
        open={ibanOpen}
        canWrite={canWrite}
        focusIban
        onClose={() => setIbanOpen(false)}
        onSaved={(saved) => setSettings(saved)}
      />

      <div className="invoice-editor-grid">
        <section className="panel invoice-editor-form" aria-label={t("invoices.editorFormAria")}>
          <div className="invoice-editor-title">
            <h2 className="section-title">{invoice ? t("invoices.editTitle") : t("invoices.newTitle")}</h2>
            <Badge variant="neutral" dot>
              {t("invoices.status.draft")}
            </Badge>
          </div>
          <p className="muted invoice-editor-number-hint">{t("invoices.editorNumberHint")}</p>
          {vatBlocked ? (
            <StatusBanner tone="error" title={t("invoices.vatBlockedTitle")} message={vatBlocked} />
          ) : null}
          {billingLines.length > 0 ? (
            <StatusBanner
              tone="info"
              title={billing?.project_title && billing.project_number !== null
                ? t("invoices.billing.fromProjectTitle", { number: projectNumberLabel(billing.project_number) })
                : t("invoices.billing.fromProjectHiddenTitle")}
              message={t("invoices.billing.fromProjectText", { hours: hoursText(billingMinutes), count: billingChargeCount })}
              actions={billing?.project_id && billing.project_title ? (
                <a className="button-secondary" href={`/projects/${billing.project_id}`}>{t("invoices.billing.openProject")}</a>
              ) : undefined}
            />
          ) : billingEmptied ? (
            <StatusBanner
              tone="warning"
              title={t("invoices.billing.emptiedTitle")}
              message={t("invoices.billing.emptiedText")}
              actions={<button type="button" className="button-danger" onClick={() => void deleteDraft()}>{t("invoices.billing.deleteDraft")}</button>}
            />
          ) : null}

          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.recipient")}</legend>
            {partnerFixed ? (
              <div className="field-stack">
                <output className="invoice-due-output">{current?.recipient.name ?? ""}</output>
                <span className="field-help">{t("invoices.billing.partnerRecipientHint")}</span>
              </div>
            ) : (
            <SegmentedControl<RecipientMode>
              options={[
                { value: "member", label: t("invoices.recipientMember") },
                ...(showPartners || mode === "partner" ? [{ value: "partner" as const, label: t("invoices.recipientPartner"), disabled: !showPartners }] : []),
                { value: "third_party", label: t("invoices.recipientThirdParty") },
              ]}
              value={mode}
              onChange={(value) => setMode(value)}
              aria-label={t("invoices.recipientWay")}
            />
            )}
            {partnerFixed ? null : mode === "partner" ? (
              <div className="invoice-field-spaced invoice-partner-recipient">
                <label className="field-stack">
                  <span className="field-label">{t("invoices.recipientPartnerSelect")}</span>
                  <SearchableSelect<PartnerOption, string>
                    options={[]}
                    loadOptions={loadPartners}
                    selectedOption={partnerOption}
                    getId={(p) => p.id}
                    getLabel={partnerLabel}
                    value={partnerId}
                    onChange={(p) => { setPartnerId(p?.id ?? null); setPartnerOption(p); setSubjectId(null); }}
                    placeholder={t("invoices.partnerPlaceholder")}
                    disabled={!showPartners}
                  />
                </label>
                {partnerOption ? (
                  <div className="invoice-partner-card">
                    <span className="invoice-partner-card-main">
                      <strong>{partnerOption.display_name}</strong>
                      {partnerOption.roles.map((role) => <Badge key={role} variant="info">{t(`invoices.partnerRole.${role}`)}</Badge>)}
                    </span>
                    <span className="field-help">
                      {partnerOption.town ?? (partnerOption.has_address ? t("invoices.partnerAddressPresent") : t("invoices.partnerAddressMissing"))}
                    </span>
                    <Link className="invoice-partner-link" href={`/partners/${partnerOption.id}` as Route}>{t("invoices.openPartner")}</Link>
                  </div>
                ) : null}
                {partnerOption && !partnerOption.has_address ? (
                  <StatusBanner tone="warning" title={t("invoices.partnerNoAddressTitle")} message={t("invoices.partnerNoAddressHint")}
                    actions={<Link className="button-secondary" href={`/partners/${partnerOption.id}` as Route}>{t("invoices.partnerComplete")}</Link>} />
                ) : null}
                {partnerOption?.status === "archived" ? (
                  <StatusBanner tone="warning" title={t("invoices.partnerArchivedTitle", { name: partnerOption.display_name })} message={t("invoices.partnerArchivedHint")} />
                ) : null}
                {payerMembers.length > 0 ? (
                  <label className="field-stack">
                    <span className="field-label">{t("invoices.subjectLabel")}</span>
                    <SearchableSelect<PayerMember, string>
                      options={payerMembers}
                      getId={(m) => m.id}
                      getLabel={(m) => m.name}
                      value={subjectId}
                      onChange={(m) => setSubjectId(m?.id ?? null)}
                      nullLabel={t("invoices.subjectNone")}
                      placeholder={t("invoices.subjectNone")}
                    />
                    <span className="field-help">{t("invoices.subjectHelp")}</span>
                  </label>
                ) : null}
              </div>
            ) : mode === "member" ? (
              <div className="invoice-field-spaced field-stack">
                <span className="field-label">{t("invoices.recipientSelect")}</span>
                <SearchableSelect
                  options={recipients}
                  getId={(r) => r.id}
                  getLabel={(r) => r.display_name}
                  value={recipientUserId}
                  onChange={(r) => setRecipientUserId(r?.id ?? null)}
                  placeholder={t("invoices.memberPlaceholder")}
                />
                {recipientStatus ? (
                  <p className={`invoice-recipient-status invoice-recipient-status-${recipientStatus.tone}`}>
                    <span className="invoice-recipient-status-label">{recipientStatus.label}</span>
                    <span className="field-help">{recipientStatus.hint}</span>
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="invoice-address-grid invoice-field-spaced">
                <label className="field-stack invoice-address-full">
                  <span className="field-label">{t("invoices.addressName")}</span>
                  <input value={tp.name} onChange={(e) => setTp((v) => ({ ...v, name: e.target.value }))} maxLength={200} />
                </label>
                <label className="field-stack invoice-address-street">
                  <span className="field-label">{t("invoices.addressStreet")}</span>
                  <input value={tp.street} onChange={(e) => setTp((v) => ({ ...v, street: e.target.value }))} maxLength={70} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressBuildingNumber")}</span>
                  <input value={tp.building_number} onChange={(e) => setTp((v) => ({ ...v, building_number: e.target.value }))} maxLength={16} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressPostalCode")}</span>
                  <input value={tp.postal_code} onChange={(e) => setTp((v) => ({ ...v, postal_code: e.target.value }))} maxLength={16} />
                </label>
                <label className="field-stack invoice-address-town">
                  <span className="field-label">{t("invoices.addressTown")}</span>
                  <input value={tp.town} onChange={(e) => setTp((v) => ({ ...v, town: e.target.value }))} maxLength={35} />
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("invoices.addressCountry")}</span>
                  <input value={tp.country} onChange={(e) => setTp((v) => ({ ...v, country: e.target.value.toUpperCase() }))} maxLength={2} />
                </label>
                <label className="field-stack invoice-address-full">
                  <span className="field-label">{t("invoices.addressEmail")}</span>
                  <input type="email" value={tp.email} onChange={(e) => setTp((v) => ({ ...v, email: e.target.value }))} maxLength={200} />
                  <span className="field-help">{t("invoices.addressEmailHelp")}</span>
                </label>
              </div>
            )}
          </fieldset>

          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.dataSection")}</legend>
            <div className="invoice-date-grid">
              <label className="field-stack">
                <span className="field-label">{t("invoices.issueDate")}</span>
                <DateInput value={issueDate} onChange={setIssueDate} />
              </label>
              <div className="field-stack">
                <span className="field-label">{t("invoices.dueDate")}</span>
                <output className="invoice-due-output num">{dueIso ? formatDate(dueIso) : "–"}</output>
                <span className="field-help">{t("invoices.dueDateHint", { days: termsDays })}</span>
              </div>
              <label className="field-stack" data-help-id="finances.invoices.service_date">
                <span className="field-label">{t("invoices.serviceDate")}</span>
                <DateInput value={serviceDate} onChange={setServiceDate} />
                <span className="field-help">{vatEnabled ? t("invoices.serviceDateVatHint") : t("invoices.serviceDateHint")}</span>
              </label>
            </div>
          </fieldset>

          <label className="field-stack">
            <span className="field-label">
              {t("invoices.message")}
              <span className="invoice-char-count num">{t("invoices.messageCounter", { count: message.length })}</span>
            </span>
            <textarea value={message} onChange={(e) => setMessage(e.target.value)} maxLength={140} rows={2} />
            <span className="field-help">{t("invoices.messageHelp")}</span>
          </label>

          <label className="field-stack">
            <span className="field-label">{t("invoices.invoiceEvent")}</span>
            <EventPicker value={invoiceEventId} onChange={(option) => setInvoiceEventId(option?.id ?? null)} nullLabel={t("invoices.noEvent")} ariaLabel={t("invoices.invoiceEvent")} />
          </label>

          {/* Feld «Projekt» (1.19, Brief 67): nach dem Termin, bei den Zuordnungen; nur die Zuordnung, keine Finanzlogik */}
          {showProjects ? (
            <div className="field-stack" data-help-id="finances.invoices.project">
              <span className="field-label" id="invoice-project-label">{t("invoices.invoiceProject")}</span>
              {projectHidden || projectFixed ? (
                <LockedField
                  label={t("invoices.invoiceProject")}
                  value={projectHidden ? t("invoices.projectHidden") : invoice?.project_title ?? t("invoices.noProject")}
                  reasonId="invoice-project-hint"
                />
              ) : (
                <ProjectPicker
                  value={invoiceProjectId}
                  selected={invoiceProjectSelected}
                  onChange={(option) => setInvoiceProjectId(option?.id ?? null)}
                  nullLabel={t("invoices.noProject")}
                  labelledBy="invoice-project-label"
                />
              )}
              <span className="field-help" id="invoice-project-hint">
                {projectHidden ? t("invoices.projectHiddenHint") : projectFixed ? t("invoices.projectFixedHint") : t("invoices.projectHint")}
              </span>
            </div>
          ) : null}

          <fieldset className="invoice-fieldset">
            <legend className="field-label">{t("invoices.positions")}</legend>
            <div className="invoice-lines">
              {lines.map((line, index) => (
                <div key={line.key} className={line.billing_key ? "invoice-line invoice-line-locked" : "invoice-line"}>
                  <div className="invoice-line-head">
                    <span className="invoice-line-index num">{index + 1}</span>
                    {line.billing_key ? (
                      <Badge variant="neutral">
                        <ActionIcon name="lock" width={12} height={12} aria-hidden="true" />{" "}
                        {line.billing_source === "time" ? t("invoices.billing.fromTime") : t("invoices.billing.fromCharge")}
                      </Badge>
                    ) : null}
                    <button
                      type="button"
                      className="button-icon-soft-danger"
                      aria-label={line.billing_key ? t("invoices.billing.removeLineAria") : t("invoices.removeLine")}
                      onClick={() =>
                        line.billing_key
                          ? void removeBillingLine(line)
                          : setLines((cur) => (cur.length > 1 ? cur.filter((l) => l.key !== line.key) : cur))
                      }
                      disabled={line.billing_key ? billingLines.length + (lines.length - billingLines.length) <= 1 : lines.length <= 1}
                    >
                      ✕
                    </button>
                  </div>
                  <label className="field-stack invoice-line-description">
                    <span className="field-label">{t("invoices.lineDescription")}</span>
                    <input value={line.description} onChange={(e) => updateLine(line.key, { description: e.target.value })} maxLength={200} />
                  </label>
                  <label className="field-stack invoice-line-quantity">
                    <span className="field-label">{t("invoices.lineQuantity")}</span>
                    <input inputMode="decimal" value={line.quantity} onChange={(e) => updateLine(line.key, { quantity: e.target.value })} readOnly={Boolean(line.billing_key)} aria-readonly={line.billing_key ? true : undefined} />
                  </label>
                  <label className="field-stack invoice-line-unit">
                    <span className="field-label">{t("invoices.lineUnitPrice", { currency })}</span>
                    <input inputMode="decimal" value={line.unit} onChange={(e) => updateLine(line.key, { unit: e.target.value })} placeholder="0.00" readOnly={Boolean(line.billing_key)} aria-readonly={line.billing_key ? true : undefined} />
                  </label>
                  <label className="field-stack invoice-line-account">
                    <span className="field-label">{t("invoices.lineIncomeAccount")}</span>
                    <SearchableSelect
                      options={incomeAccounts}
                      getId={(account) => account.id}
                      getLabel={accountLabel}
                      value={line.income_account_id}
                      onChange={(account) => updateLine(line.key, { income_account_id: account?.id ?? null })}
                      placeholder={t("invoices.lineIncomeAccountPlaceholder")}
                    />
                  </label>
                  {vatEnabled ? (
                    <label className="field-stack invoice-line-vat">
                      <span className="field-label">{t("invoices.vat.lineRate")}</span>
                      <Select
                        value={lineVatCode(line) ?? ""}
                        onChange={(e) => updateLine(line.key, { vat_code: e.target.value || null })}
                      >
                        {vatRates.map((rate) => (
                          <option key={rate.code} value={rate.code}>
                            {rateAtDate(rate.code) === null
                              ? t("invoices.vat.rateOptionNone", { label: rate.label })
                              : t("invoices.vat.rateOption", { label: rate.label, rate: ratePercent(rateAtDate(rate.code) ?? 0) })}
                          </option>
                        ))}
                        <option value="">{t("invoices.vat.withoutVat")}</option>
                      </Select>
                    </label>
                  ) : null}
                  <label className="field-stack invoice-line-event">
                    <span className="field-label">{t("invoices.lineEvent")}</span>
                    <EventPicker value={line.event_id} onChange={(option) => updateLine(line.key, { event_id: option?.id ?? null })} nullLabel={t("invoices.noEvent")} ariaLabel={t("invoices.lineEvent")} />
                  </label>
                  <div className="invoice-line-amount num num-end">{money(lineAmount(line))}</div>
                  {line.billing_key && (billingByKey.get(line.billing_key)?.entries.length ?? 0) > 0 ? (
                    <ul className="invoice-line-entries" aria-label={t("invoices.billing.entriesLabel")}>
                      {(billingByKey.get(line.billing_key)?.entries ?? []).map((entry) => (
                        <li key={entry.id}>
                          <span className="num">{formatDate(entry.work_date)}</span>
                          {entry.person_name ? <span>{entry.person_name}</span> : null}
                          <span className="invoice-line-entries-text">{entry.description ?? ""}</span>
                          <span className="num num-end">{t("invoices.billing.entryHours", { hours: hoursText(entry.rounded_minutes) })}</span>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              ))}
            </div>
            <button type="button" className="button-secondary button-ghost" onClick={() => setLines((cur) => [...cur, emptyLine()])}>
              {t("invoices.addLine")}
            </button>
            {hasTimeLines && current ? (
              <label className="field-stack invoice-field-spaced" data-help-id="finances.invoices.timesheet">
                <span className="field-label">{t("invoices.billing.timesheet")}</span>
                <Select value={billing?.timesheet_mode ?? current.timesheet_mode ?? ""} onChange={(e) => void setTimesheetMode(e.target.value)}>
                  <option value="full">{t("invoices.billing.timesheetFull")}</option>
                  <option value="no_persons">{t("invoices.billing.timesheetNoPersons")}</option>
                  <option value="">{t("invoices.billing.timesheetNone")}</option>
                </Select>
                <span className="field-help">{t("invoices.billing.timesheetHint")}</span>
              </label>
            ) : null}
            {vatEnabled ? (
              <div className="invoice-field-spaced">
                {current?.vat && !dirtyVat ? (
                  <dl className="invoice-vat-summary num">
                    <dt>{t("invoices.vat.netTotal")}</dt>
                    <dd className="num-end">{money(current.vat.net_rappen)}</dd>
                    {current.vat.groups.map((group) =>
                      group.rate_bp === null ? (
                        <Fragment key="none">
                          <dt>{t("invoices.vat.withoutVatAmount")}</dt>
                          <dd className="num-end">{money(group.net_rappen)}</dd>
                        </Fragment>
                      ) : (
                        <Fragment key={group.rate_bp}>
                          <dt>{t("invoices.vat.groupLine", { rate: ratePercent(group.rate_bp), net: money(group.net_rappen) })}</dt>
                          <dd className="num-end">{money(group.vat_rappen)}</dd>
                        </Fragment>
                      )
                    )}
                    {current.vat.payable_rounding_rappen ? (
                      <>
                        <dt>{t("invoices.vat.payableRounding")}</dt>
                        <dd className="num-end">{money(current.vat.payable_rounding_rappen)}</dd>
                      </>
                    ) : null}
                    <dt className="invoice-vat-summary-total">{t("invoices.vat.grossTotal")}</dt>
                    <dd className="num-end invoice-vat-summary-total">{money(current.total_rappen)}</dd>
                  </dl>
                ) : (
                  <p className="field-help">{t("invoices.vat.computedOnSave")}</p>
                )}
                <p className="field-help">{t("invoices.vat.netPricesHint")}</p>
                <p className="field-help">{t("invoices.vat.rateDateHint", { date: formatDate(rateDate) })}</p>
              </div>
            ) : total > 0 ? (
              // Ohne MWST (1.19): Zahlbetrag auf 5 Rappen, Rundungszeile nur wenn gerundet wird (gleiche Regel wie der Server)
              <div className="invoice-field-spaced">
                <dl className="invoice-vat-summary num">
                  {payableRounding(total) ? (
                    <>
                      <dt>{t("invoices.linesTotal")}</dt>
                      <dd className="num-end">{money(total)}</dd>
                      <dt>{t("invoices.vat.payableRounding")}</dt>
                      <dd className="num-end">{money(payableRounding(total))}</dd>
                    </>
                  ) : null}
                  <dt className="invoice-vat-summary-total">{t("invoices.total")}</dt>
                  <dd className="num-end invoice-vat-summary-total">{money(total + payableRounding(total))}</dd>
                </dl>
              </div>
            ) : zeroTotal ? (
              // Design 1.19 «Zahlbetrag 0.00»: Total sichtbar, darunter was es bewirkt und was zu tun ist
              <div className="invoice-field-spaced">
                <dl className="invoice-vat-summary num">
                  <dt className="invoice-vat-summary-total">{t("invoices.total")}</dt>
                  <dd className="num-end invoice-vat-summary-total">{money(total + payableRounding(total))}</dd>
                </dl>
                <StatusBanner tone="warning" title={t("invoices.zeroTotalTitle", { amount: money(total + payableRounding(total)) })} message={t("invoices.zeroTotalHint")} />
              </div>
            ) : null}
          </fieldset>

          <fieldset className="invoice-fieldset invoice-payment-info">
            <legend className="field-label">{t("invoices.paymentSection")}</legend>
            <dl className="invoice-payment-grid">
              <div>
                <dt>{t("invoices.payInfoAccount")}</dt>
                <dd className="num">
                  {hasIban ? creditorIban : <span className="invoice-payment-missing">{t("invoices.payInfoAccountMissing")}</span>}
                  <span className="field-help">{hasIban ? t("invoices.payInfoAccountFromOrg") : t("invoices.payInfoAccountMissingHint")}</span>
                </dd>
              </div>
              <div>
                <dt>{t("invoices.payInfoReference")}</dt>
                <dd>
                  {referenceIsQrr ? t("invoices.payInfoReferenceQrr") : t("invoices.payInfoReferenceScor")}
                  <span className="field-help">{t("invoices.payInfoReferenceAssigned")}</span>
                </dd>
              </div>
              <div>
                <dt>{t("invoices.payInfoCurrency")}</dt>
                <dd>{currency}</dd>
              </div>
              <div>
                <dt>{t("invoices.payInfoReminders")}</dt>
                <dd className="num">
                  {reminderDates.length > 0 ? reminderDates.join(" · ") : "–"}
                  <span className="field-help">{t("invoices.payInfoRemindersHint")}</span>
                </dd>
              </div>
            </dl>
            <p className="field-help">{t("invoices.payInfoQrIbanHint")}</p>
          </fieldset>
        </section>

        <aside className="panel invoice-preview" aria-label={t("invoices.previewAria")}>
          <div className="invoice-preview-head">
            <h2 className="section-title">{t("invoices.previewA4")}</h2>
          </div>
          <InvoiceA4Preview
            watermark={t("invoices.watermarkDraft")}
            creditor={creditorAddress}
            creditorIban={creditorIban}
            creditorEmail={undefined}
            creditorBank={undefined}
            debtor={previewDebtor}
            debtorPlaceholder={mode === "member" ? t("invoices.a4.addressAssignedOnIssue") : undefined}
            number={current?.number ?? t("invoices.a4.assignedOnIssue")}
            dateIso={issueDate || todayIso()}
            dueIso={dueIso}
            subject={message}
            reference={current?.reference ?? t("invoices.a4.assignedOnIssue")}
            referencePlaceholder={!current?.reference}
            currency={currency}
            totalRappen={vatEnabled ? (current?.vat && !dirtyVat ? current.total_rappen : null) : total + payableRounding(total)}
            roundingRappen={vatEnabled ? (current?.vat && !dirtyVat ? (current.vat.payable_rounding_rappen ?? 0) : 0) : payableRounding(total)}
            lines={previewLines}
            hasIban={hasIban}
          />
        </aside>
      </div>

      <div className="invoice-editor-actions">
        <span className="invoice-autosave muted" aria-live="polite">
          {saving
            ? t("invoices.autosaving")
            : saveError
              ? t("invoices.autosaveFailed")
              : savedAt
                ? t("invoices.autosaved", { time: new Date(savedAt).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }) })
                : ""}
        </span>
        {issueError ? (
          <span className="invoice-issue-error" role="alert">
            {issueError}
          </span>
        ) : zeroTotal && vatEnabled ? (
          <span className="invoice-issue-error" role="status">
            {t("errors.total_not_positive")}
          </span>
        ) : null}
        {current ? (
          <button type="button" className="button-secondary button-danger" onClick={() => void deleteDraft()} data-help-id="finances.invoices.delete_draft">
            {t("invoices.billing.deleteDraft")}
          </button>
        ) : null}
        <button type="button" className="button-ghost" onClick={onCancel}>
          {t("invoices.closeDraft")}
        </button>
        <button type="button" className="button-primary" onClick={issue} disabled={!formValid || issuing || !hasIban} data-help-id="finances.invoices.issue">
          {t("invoices.issue")}
        </button>
      </div>
    </div>
  );
}
