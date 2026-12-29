"use client";

import "@/app/styles/invoices.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { ProjectPicker } from "@/components/finances/booking-project-select";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { parseAmountInput } from "@/lib/utils/amount";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  FinanceBook,
  FinanceProjectOption,
  InvoiceSettings,
  InvoiceStatus,
  LedgerAccountChart,
  LedgerAccountNode,
  ProjectBillingCandidates,
  ProjectBillingPreview,
  ProjectBillingSummary,
  ProjectCharge,
  ProjectChargeKind,
  ProjectChargeUnit,
} from "@/types/api";

const KINDS: ProjectChargeKind[] = ["material", "expense", "flat"];
const UNITS: ProjectChargeUnit[] = ["piece", "meter", "kilometer", "hour", "day", "flat"];

/** Gerundete Minuten als Stunden mit zwei Nachkommastellen (gleich wie die Rechnungsmenge). */
export function hoursText(minutes: number): string {
  return (Math.round((minutes * 100) / 60) / 100).toFixed(2);
}

/** Rohminuten als «21 h 20 min». */
function durationText(minutes: number, t: (key: string, values?: Record<string, number>) => string): string {
  return t("projectBilling.duration", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

/** Heute als Schweizer Kalendertag (nicht der UTC-Tag, der nach Mitternacht noch der Vortag ist). */
export function todayIso(now: Date = new Date()): string {
  return swissTodayIso(now);
}

function accountLabel(account: LedgerAccountNode): string {
  const name = account.name ?? "";
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

type ChargeDraft = {
  id: string | null;
  lock_version: number | null;
  kind: ProjectChargeKind;
  charge_date: string;
  description: string;
  quantity: string;
  unit: ProjectChargeUnit;
  price: string;
  vat_code: string | null;
  billable: boolean;
};

function emptyCharge(): ChargeDraft {
  return { id: null, lock_version: null, kind: "material", charge_date: todayIso(), description: "", quantity: "1", unit: "piece", price: "", vat_code: null, billable: true };
}

/**
 * Kasse › Projekte verrechnen (1.19 P8): Nachkalkulation eines Projekts (Stunden Soll/Ist, offen, im Entwurf,
 * verrechnet; Beträge vom Server), Positionen von Hand und der Ablauf «Verrechnen» (Leistungen wählen → Vorschau →
 * Entwurf). Der Entwurf entsteht serverseitig über den Weg «Rechnung an Geschäftspartner»; ausstellen kann danach
 * nur die Kasse. Ohne interne Kostensätze (Entscheid 8). Später auch als Reiter «Finanzen» der Projektakte.
 */
export function ProjectBillingView({
  books,
  currency,
  canManage,
  initialProject,
  embedded = false,
}: {
  books: FinanceBook[];
  currency: string;
  canManage: boolean;
  initialProject: FinanceProjectOption | null;
  /** In der Projektakte (Reiter «Finanzen»): Projekt fest, ohne Kassen-Kopf und Projektauswahl */
  embedded?: boolean;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const bookQ = useSearchParams()?.get("book") ?? null;
  const bk = (path: string) => withBook(path, bookQ);
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));

  const [project, setProject] = useState<FinanceProjectOption | null>(initialProject);
  const [summary, setSummary] = useState<ProjectBillingSummary | null>(null);
  const [charges, setCharges] = useState<ProjectCharge[]>([]);
  const [loadError, setLoadError] = useState(false);
  const [settings, setSettings] = useState<InvoiceSettings | null>(null);
  const [incomeAccounts, setIncomeAccounts] = useState<LedgerAccountNode[]>([]);
  const [chargeDraft, setChargeDraft] = useState<ChargeDraft | null>(null);
  const [savingCharge, setSavingCharge] = useState(false);

  // Verrechnen (drei Schritte)
  const [step, setStep] = useState<0 | 1 | 2 | 3>(0);
  const [until, setUntil] = useState(todayIso());
  const [candidates, setCandidates] = useState<ProjectBillingCandidates | null>(null);
  const [selectedEntries, setSelectedEntries] = useState<Set<string>>(new Set());
  const [selectedCharges, setSelectedCharges] = useState<Set<string>>(new Set());
  const [incomeAccount, setIncomeAccount] = useState<string | null>(null);
  const [vatCode, setVatCode] = useState<string | null>(null);
  const [withTimesheet, setWithTimesheet] = useState(true);
  const [preview, setPreview] = useState<ProjectBillingPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [wizardError, setWizardError] = useState<string | null>(null);
  const [created, setCreated] = useState<{ invoice_id: string } | null>(null);

  const vatEnabled = Boolean(settings?.vat?.enabled);
  const vatRates = useMemo(() => settings?.vat?.current_rates ?? [], [settings]);

  const load = useCallback(async (projectId: string) => {
    setLoadError(false);
    try {
      const [nextSummary, nextCharges] = await Promise.all([
        browserApiFetch<ProjectBillingSummary>(`/api/projects/${projectId}/billing/summary`),
        browserApiFetch<ProjectCharge[]>(`/api/projects/${projectId}/charges`),
      ]);
      setSummary(nextSummary ?? null);
      setCharges(nextCharges ?? []);
    } catch {
      setSummary(null);
      setCharges([]);
      setLoadError(true);
    }
  }, []);

  useEffect(() => {
    if (project) void load(project.id);
  }, [project, load]);

  useEffect(() => {
    if (!canManage) return;
    browserApiFetch<InvoiceSettings>(bk("/api/finance/invoices/settings"))
      .then((data) => setSettings(data ?? null))
      .catch(() => setSettings(null));
    browserApiFetch<LedgerAccountChart>(bk("/api/finance/ledger-accounts"))
      .then((chart) => setIncomeAccounts((chart?.accounts ?? []).filter((a) => a.kind === "income" && !a.is_group && !a.is_archived && a.template_key !== "rounding_difference" && a.template_key !== "dunning_fees")))
      .catch(() => setIncomeAccounts([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canManage]);

  // ── Positionen von Hand ─────────────────────────────────────────────

  const chargeQuantity = chargeDraft ? parseAmountInput(chargeDraft.quantity) : null;
  const chargePrice = chargeDraft ? parseAmountInput(chargeDraft.price) : null;
  const chargeQuantityHundredths = chargeQuantity === null ? null : Math.round(chargeQuantity * 100);
  const chargePriceRappen = chargePrice === null ? null : Math.round(chargePrice * 100);
  // Wie der Server (project_billing_math.charge_amount_rappen): Menge in Hundertsteln × Preis, kaufmännisch gerundet
  const chargeAmount = chargeQuantityHundredths !== null && chargePriceRappen !== null ? Math.floor((chargeQuantityHundredths * chargePriceRappen + 50) / 100) : null;
  const chargeValid = Boolean(chargeDraft && chargeDraft.description.trim() && chargeQuantityHundredths && chargeQuantityHundredths > 0 && chargePriceRappen !== null && chargePriceRappen >= 0 && chargeDraft.charge_date);

  function editCharge(charge: ProjectCharge) {
    setChargeDraft({
      id: charge.id, lock_version: charge.lock_version, kind: charge.kind, charge_date: charge.charge_date, description: charge.description,
      quantity: (charge.quantity_hundredths / 100).toString(), unit: charge.unit, price: (charge.unit_rappen / 100).toFixed(2),
      vat_code: charge.vat_code, billable: charge.billable,
    });
  }

  async function saveCharge() {
    if (!project || !chargeDraft || !chargeValid || savingCharge) return;
    setSavingCharge(true);
    const body = {
      kind: chargeDraft.kind, charge_date: chargeDraft.charge_date, description: chargeDraft.description.trim(),
      quantity_hundredths: chargeQuantityHundredths, unit: chargeDraft.unit, unit_rappen: chargePriceRappen,
      vat_code: vatEnabled ? chargeDraft.vat_code : null, billable: chargeDraft.billable,
    };
    try {
      if (chargeDraft.id) {
        await browserApiFetch(`/api/projects/${project.id}/charges/${chargeDraft.id}`, {
          method: "PUT", body: JSON.stringify({ ...body, lock_version: chargeDraft.lock_version }),
        });
      } else {
        await browserApiFetch(`/api/projects/${project.id}/charges`, { method: "POST", body: JSON.stringify(body) });
      }
      setChargeDraft(null);
      showToast(t("projectBilling.chargeSaved"), "success");
      await load(project.id);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "projectBilling.actionFailed"), "error");
    } finally {
      setSavingCharge(false);
    }
  }

  async function deleteCharge(charge: ProjectCharge) {
    if (!project) return;
    const ok = await confirm({ title: t("projectBilling.chargeDeleteTitle"), message: t("projectBilling.chargeDeleteMessage", { text: charge.description }), tone: "danger", confirmLabel: t("projectBilling.chargeDelete") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/projects/${project.id}/charges/${charge.id}`, { method: "DELETE" });
      await load(project.id);
    } catch (error) {
      showToast(financeErrorMessage(error, t, "projectBilling.actionFailed"), "error");
    }
  }

  // ── Verrechnen ──────────────────────────────────────────────────────

  async function loadCandidates(nextUntil: string) {
    if (!project) return;
    setWizardError(null);
    try {
      const data = await browserApiFetch<ProjectBillingCandidates>(`/api/projects/${project.id}/billing/candidates?until=${encodeURIComponent(nextUntil)}`);
      setCandidates(data ?? null);
      setSelectedEntries(new Set((data?.groups ?? []).flatMap((group) => group.entry_ids)));
      setSelectedCharges(new Set((data?.charges ?? []).filter((c) => c.state === "open" && c.billable).map((c) => c.id)));
    } catch (error) {
      setCandidates(null);
      setWizardError(financeErrorMessage(error, t, "projectBilling.actionFailed"));
    }
  }

  function openWizard() {
    setStep(1);
    setPreview(null);
    setCreated(null);
    setIncomeAccount((current) => current ?? incomeAccounts[0]?.id ?? null);
    setVatCode((current) => current ?? (vatEnabled ? vatRates[0]?.code ?? null : null));
    void loadCandidates(until);
  }

  function requestBody() {
    return {
      entry_ids: [...selectedEntries], charge_ids: [...selectedCharges], book_id: bookQ, income_account_id: incomeAccount,
      vat_code: vatEnabled ? vatCode : null, timesheet_mode: withTimesheet ? "no_persons" : null,
    };
  }

  async function runPreview() {
    if (!project || !incomeAccount || busy) return;
    setBusy(true);
    setWizardError(null);
    try {
      const data = await browserApiFetch<ProjectBillingPreview>(`/api/projects/${project.id}/billing/preview`, { method: "POST", body: JSON.stringify(requestBody()) });
      setPreview(data ?? null);
      setStep(2);
    } catch (error) {
      setWizardError(financeErrorMessage(error, t, "projectBilling.actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function createDraft() {
    if (!project || !preview || busy) return;
    setBusy(true);
    setWizardError(null);
    try {
      const data = await browserApiFetch<{ invoice_id: string }>(`/api/projects/${project.id}/billing/drafts`, {
        method: "POST", body: JSON.stringify({ ...requestBody(), preview_hash: preview.preview_hash }),
      });
      setCreated(data ?? null);
      setStep(3);
      await load(project.id);
    } catch (error) {
      setWizardError(financeErrorMessage(error, t, "projectBilling.actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  function toggleEntries(ids: string[], on: boolean) {
    setSelectedEntries((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }

  const blockedText = (candidates?.blocked ?? []).map((b) => t(`projectBilling.blocked.${b.reason}`, { count: b.entries, hours: hoursText(b.minutes) }));
  const nothing = candidates !== null && candidates.groups.length === 0 && !candidates.charges.some((c) => c.state === "open" && c.billable);
  const selectedCount = selectedEntries.size + selectedCharges.size;

  // ── Anzeige ─────────────────────────────────────────────────────────

  const activityColumns = [
    { key: "activity", label: t("projectBilling.colActivity") },
    { key: "recorded", label: t("projectBilling.colRecorded"), numeric: true },
    { key: "waiting", label: t("projectBilling.colWaiting"), numeric: true },
    { key: "open", label: t("projectBilling.colOpen"), numeric: true },
    { key: "draft", label: t("projectBilling.colInDraft"), numeric: true },
    { key: "billed", label: t("projectBilling.colBilled"), numeric: true },
    { key: "openAmount", label: t("projectBilling.colOpenAmount"), numeric: true },
  ];
  const chargeColumns = [
    { key: "date", label: t("projectBilling.colDate") },
    { key: "kind", label: t("projectBilling.colKind") },
    { key: "text", label: t("projectBilling.colText") },
    { key: "qty", label: t("projectBilling.colQuantity"), numeric: true },
    { key: "amount", label: t("projectBilling.colAmount"), numeric: true },
    { key: "state", label: t("projectBilling.colState") },
    ...(canManage ? [{ key: "actions", label: t("projectBilling.colActions") }] : []),
  ];
  const invoiceColumns = [
    { key: "number", label: t("projectBilling.colInvoice") },
    { key: "date", label: t("projectBilling.colDate") },
    { key: "total", label: t("projectBilling.colAmount"), numeric: true },
    { key: "paid", label: t("projectBilling.colPaid"), numeric: true },
    { key: "status", label: t("projectBilling.colState") },
  ];

  return (
    <div className="finance-reports">
      {embedded ? (
        canManage && project ? (
          <div className="finance-report-controls">
            <button type="button" className="button-primary" onClick={openWizard} data-help-id="finances.project_billing.bill">
              {t("projectBilling.bill")}
            </button>
          </div>
        ) : null
      ) : (
        <KasseHeader
          active="/finances/project-billing"
          showAccountsTab
          openCount={null}
          lead={t("projectBilling.lead")}
          books={books}
          actions={
            canManage && project ? (
              <button type="button" className="button-primary" onClick={openWizard} data-help-id="finances.project_billing.bill">
                {t("projectBilling.bill")}
              </button>
            ) : undefined
          }
        />
      )}
      <div className="finance-report-panel">
        {embedded ? null : (
          <div className="finance-report-controls">
            <div className="field">
              <span className="field-label" id="project-billing-project">{t("projectBilling.project")}</span>
              <ProjectPicker
                value={project?.id ?? null}
                selected={project}
                onChange={(option) => setProject(option)}
                nullLabel={t("projectBilling.choose")}
                labelledBy="project-billing-project"
              />
            </div>
          </div>
        )}

        {!project ? (
          <p className="muted">{t("projectBilling.chooseHint")}</p>
        ) : loadError ? (
          <StatusBanner tone="error" message={t("projectBilling.loadFailed")} />
        ) : !summary ? (
          <p className="muted">{t("projectBilling.loading")}</p>
        ) : (
          <>
            <div className="stat-grid">
              <StatTile
                label={t("projectBilling.tileHours")}
                value={summary.budget_minutes ? t("projectBilling.hoursOf", { actual: hoursText(summary.minutes_recorded), target: hoursText(summary.budget_minutes) }) : t("projectBilling.hours", { hours: hoursText(summary.minutes_recorded) })}
                hint={summary.minutes_waiting ? t("projectBilling.waitingHint", { hours: hoursText(summary.minutes_waiting) }) : undefined}
              />
              <StatTile label={t("projectBilling.tileOpen")} value={money(summary.open_time_rappen + summary.charges_open_rappen)}
                hint={t("projectBilling.openHint", { hours: hoursText(summary.minutes_open), count: summary.charges_open })} />
              <StatTile label={t("projectBilling.tileInDraft")} value={money(summary.in_draft_rappen)} hint={t("projectBilling.hours", { hours: hoursText(summary.minutes_in_draft) })} />
              <StatTile label={t("projectBilling.tileBilled")} value={money(summary.billed_rappen)}
                hint={summary.billed_retained_rappen
                  ? t("projectBilling.billedRetainedHint", { hours: hoursText(summary.minutes_billed), amount: money(summary.billed_retained_rappen) })
                  : t("projectBilling.hours", { hours: hoursText(summary.minutes_billed) })} />
            </div>
            <p className="field-help">{t("projectBilling.noCostRates")}</p>

            <h3 className="section-title">{t("projectBilling.servicesTitle")}</h3>
            <DataTable columns={activityColumns} emptyMessage={t("projectBilling.noTime")}>
              {summary.activities.map((row) => (
                <tr key={row.activity_id}>
                  <td>{row.activity_name}</td>
                  <td className="num num-end">{hoursText(row.minutes_recorded)}</td>
                  <td className="num num-end">{hoursText(row.minutes_waiting)}</td>
                  <td className="num num-end">{hoursText(row.minutes_open)}</td>
                  <td className="num num-end">{hoursText(row.minutes_in_draft)}</td>
                  <td className="num num-end">{hoursText(row.minutes_billed)}</td>
                  <td className="num num-end">{money(row.open_rappen)}</td>
                </tr>
              ))}
            </DataTable>

            <div className="finance-report-controls">
              <h3 className="section-title">{t("projectBilling.chargesTitle")}</h3>
              {canManage ? (
                <button type="button" className="button-secondary" onClick={() => setChargeDraft(emptyCharge())} data-help-id="finances.project_billing.add_charge">
                  {t("projectBilling.addCharge")}
                </button>
              ) : null}
            </div>
            <DataTable columns={chargeColumns} emptyMessage={t("projectBilling.noCharges")}>
              {charges.map((charge) => (
                <tr key={charge.id}>
                  <td>{formatDate(charge.charge_date)}</td>
                  <td>{t(`projectBilling.kind.${charge.kind}`)}</td>
                  <td>{charge.description}</td>
                  <td className="num num-end">
                    {t("projectBilling.quantityTimes", { quantity: (charge.quantity_hundredths / 100).toString(), unit: t(`projectBilling.unit.${charge.unit}`), price: money(charge.unit_rappen) })}
                  </td>
                  <td className="num num-end">{money(charge.amount_rappen)}</td>
                  <td>
                    {!charge.billable ? (
                      <Badge variant="neutral">{t("projectBilling.state.not_billable")}</Badge>
                    ) : (
                      <Badge variant={charge.state === "open" ? "warning" : charge.state === "draft" ? "info" : "success"}>{t(`projectBilling.state.${charge.state}`)}</Badge>
                    )}
                  </td>
                  {canManage ? (
                    <td>
                      {charge.state === "open" ? (
                        <span className="finance-row-actions">
                          <button type="button" className="finance-link-button" onClick={() => editCharge(charge)}>{t("projectBilling.chargeEdit")}</button>
                          <button type="button" className="finance-link-button" onClick={() => void deleteCharge(charge)}>{t("projectBilling.chargeDelete")}</button>
                        </span>
                      ) : null}
                    </td>
                  ) : null}
                </tr>
              ))}
            </DataTable>

            <h3 className="section-title">{t("projectBilling.invoicesTitle")}</h3>
            <DataTable columns={invoiceColumns} emptyMessage={t("projectBilling.noInvoices")}>
              {summary.invoices.map((invoice) => (
                <tr key={invoice.id}>
                  <td>
                    <a className="finance-link-button" href={withBook(`/finances/invoices?invoice=${invoice.id}`, bookQ)}>
                      {invoice.number ?? t("projectBilling.draft")}
                    </a>
                    {invoice.from_billing ? <> <Badge variant="neutral">{t("projectBilling.fromBilling")}</Badge></> : null}
                  </td>
                  <td>{invoice.issue_date ? formatDate(invoice.issue_date) : "–"}</td>
                  <td className="num num-end">{money(invoice.total_rappen)}</td>
                  <td className="num num-end">{money(invoice.paid_rappen)}</td>
                  <td><InvoiceStatusBadge status={invoice.status as InvoiceStatus} /></td>
                </tr>
              ))}
              {summary.retained_lines ? (
                <tr>
                  <td>
                    <span className="muted">{t("projectBilling.retainedInvoices")}</span>{" "}
                    <Badge variant="neutral">{t("projectBilling.notAvailable")}</Badge>
                  </td>
                  <td>–</td>
                  <td className="num num-end">{money(summary.billed_retained_rappen ?? 0)}</td>
                  <td className="num num-end">–</td>
                  <td>–</td>
                </tr>
              ) : null}
            </DataTable>
            {summary.retained_lines ? <p className="field-help">{t("projectBilling.retainedHint")}</p> : null}
          </>
        )}
      </div>

      <Modal open={chargeDraft !== null} size="m" title={chargeDraft?.id ? t("projectBilling.chargeEditTitle") : t("projectBilling.chargeAddTitle")} onClose={() => setChargeDraft(null)}
        footer={
          <>
            <button type="button" className="button-ghost" onClick={() => setChargeDraft(null)}>{t("projectBilling.cancel")}</button>
            <button type="button" className="button-primary" onClick={() => void saveCharge()} disabled={!chargeValid || savingCharge}>{t("projectBilling.save")}</button>
          </>
        }>
        {chargeDraft ? (
          <div className="field-stack">
            <SegmentedControl
              aria-label={t("projectBilling.colKind")}
              options={KINDS.map((kind) => ({ value: kind, label: t(`projectBilling.kind.${kind}`) }))}
              value={chargeDraft.kind}
              onChange={(kind) => setChargeDraft({ ...chargeDraft, kind, unit: kind === "flat" ? "flat" : chargeDraft.unit })}
            />
            <label className="field-stack">
              <span className="field-label">{t("projectBilling.colDate")}</span>
              <DateInput value={chargeDraft.charge_date} onChange={(value) => setChargeDraft({ ...chargeDraft, charge_date: value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("projectBilling.colText")}</span>
              <input value={chargeDraft.description} maxLength={200} onChange={(e) => setChargeDraft({ ...chargeDraft, description: e.target.value })} />
            </label>
            <div className="invoice-date-grid">
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.colQuantity")}</span>
                <input inputMode="decimal" value={chargeDraft.quantity} onChange={(e) => setChargeDraft({ ...chargeDraft, quantity: e.target.value })} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.unitLabel")}</span>
                <Select value={chargeDraft.unit} onChange={(e) => setChargeDraft({ ...chargeDraft, unit: e.target.value as ProjectChargeUnit })}>
                  {UNITS.map((unit) => <option key={unit} value={unit}>{t(`projectBilling.unit.${unit}`)}</option>)}
                </Select>
              </label>
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.priceLabel", { currency })}</span>
                <input inputMode="decimal" value={chargeDraft.price} placeholder="0.00" onChange={(e) => setChargeDraft({ ...chargeDraft, price: e.target.value })} />
              </label>
            </div>
            <p className="field-help">{t("projectBilling.amountComputed", { amount: money(chargeAmount) })}</p>
            {vatEnabled ? (
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.vatRate")}</span>
                <Select value={chargeDraft.vat_code ?? ""} onChange={(e) => setChargeDraft({ ...chargeDraft, vat_code: e.target.value || null })}>
                  <option value="">{t("projectBilling.vatFromBilling")}</option>
                  {vatRates.map((rate) => <option key={rate.code} value={rate.code}>{rate.label}</option>)}
                  <option value="none">{t("projectBilling.vatNone")}</option>
                </Select>
              </label>
            ) : null}
            <Switch checked={chargeDraft.billable} onChange={(billable) => setChargeDraft({ ...chargeDraft, billable })} label={t("projectBilling.billable")} />
          </div>
        ) : null}
      </Modal>

      <Modal open={step > 0} size="l" title={t("projectBilling.wizardTitle")} description={t(`projectBilling.step${step || 1}`)} onClose={() => setStep(0)}
        footer={
          step === 1 ? (
            <>
              <button type="button" className="button-ghost" onClick={() => setStep(0)}>{t("projectBilling.cancel")}</button>
              <button type="button" className="button-primary" onClick={() => void runPreview()} disabled={busy || selectedCount === 0 || !incomeAccount || !candidates?.has_partner}>
                {t("projectBilling.toPreview")}
              </button>
            </>
          ) : step === 2 ? (
            <>
              <button type="button" className="button-ghost" onClick={() => setStep(1)}>{t("projectBilling.back")}</button>
              <button type="button" className="button-primary" onClick={() => void createDraft()} disabled={busy || !preview}>{t("projectBilling.createDraft")}</button>
            </>
          ) : (
            <>
              <button type="button" className="button-ghost" onClick={() => setStep(0)}>{t("projectBilling.close")}</button>
              {created ? <a className="button-primary" href={withBook(`/finances/invoices?invoice=${created.invoice_id}`, bookQ)}>{t("projectBilling.openDraft")}</a> : null}
            </>
          )
        }>
        {wizardError ? <StatusBanner tone="error" message={wizardError} /> : null}
        {step === 1 ? (
          <div className="field-stack">
            <label className="field-stack">
              <span className="field-label">{t("projectBilling.until")}</span>
              <DateInput value={until} onChange={(value) => { setUntil(value); if (value) void loadCandidates(value); }} />
            </label>
            {candidates && !candidates.has_partner ? <StatusBanner tone="warning" message={t("projectBilling.noPartner")} /> : null}
            {nothing ? <StatusBanner tone="info" message={[t("projectBilling.nothing"), ...blockedText].join(" ")} /> : null}
            {(candidates?.groups ?? []).map((group) => {
              const all = group.entry_ids.every((id) => selectedEntries.has(id));
              const entries = (candidates?.entries ?? []).filter((e) => group.entry_ids.includes(e.id));
              return (
                <details key={`${group.activity_id}-${group.rate_rappen}`} className="panel">
                  <summary>
                    <label className="checkbox-row">
                      <input type="checkbox" checked={all} onChange={(e) => toggleEntries(group.entry_ids, e.target.checked)} />
                      <span>{t("projectBilling.groupLine", { activity: group.activity_name, hours: hoursText(group.rounded_minutes), rate: money(group.rate_rappen), amount: money(group.amount_rappen) })}</span>
                    </label>
                  </summary>
                  {entries.map((entry) => (
                    <label key={entry.id} className="checkbox-row">
                      <input type="checkbox" checked={selectedEntries.has(entry.id)} onChange={(e) => toggleEntries([entry.id], e.target.checked)} />
                      <span>
                        {t("projectBilling.entryLine", { date: formatDate(entry.work_date), recorded: durationText(entry.minutes, t), billed: hoursText(entry.rounded_minutes) })}
                        {entry.person_name ? ` · ${entry.person_name}` : ""}
                        {entry.description ? ` · ${entry.description}` : ""}
                      </span>
                    </label>
                  ))}
                </details>
              );
            })}
            {(candidates?.charges ?? []).filter((c) => c.state === "open" && c.billable).map((charge) => (
              <label key={charge.id} className="checkbox-row">
                <input type="checkbox" checked={selectedCharges.has(charge.id)} onChange={(e) => setSelectedCharges((cur) => {
                  const next = new Set(cur);
                  if (e.target.checked) next.add(charge.id);
                  else next.delete(charge.id);
                  return next;
                })} />
                <span>{t("projectBilling.chargeLine", { text: charge.description, amount: money(charge.amount_rappen) })}</span>
              </label>
            ))}
            {!nothing && blockedText.length > 0 ? <p className="field-help">{blockedText.join(" ")}</p> : null}
            <label className="field-stack">
              <span className="field-label">{t("projectBilling.incomeAccount")}</span>
              <SearchableSelect options={incomeAccounts} getId={(a) => a.id} getLabel={accountLabel} value={incomeAccount} onChange={(a) => setIncomeAccount(a?.id ?? null)} placeholder={t("projectBilling.incomeAccount")} />
              <span className="field-help">{t("projectBilling.incomeAccountHelp")}</span>
            </label>
            {vatEnabled ? (
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.vatRate")}</span>
                <Select value={vatCode ?? ""} onChange={(e) => setVatCode(e.target.value || null)}>
                  {vatRates.map((rate) => <option key={rate.code} value={rate.code}>{rate.label}</option>)}
                  <option value="">{t("projectBilling.withoutVat")}</option>
                </Select>
              </label>
            ) : null}
            <Switch checked={withTimesheet} onChange={setWithTimesheet} label={t("projectBilling.withTimesheet")} help={t("projectBilling.withTimesheetHelp")} />
          </div>
        ) : step === 2 && preview ? (
          <div className="field-stack">
            <p>{t("projectBilling.recipient", { name: preview.recipient_name })} {preview.recipient_has_address ? t("projectBilling.addressOk") : t("projectBilling.addressMissing")}</p>
            <DataTable columns={[
              { key: "text", label: t("projectBilling.colText") },
              { key: "qty", label: t("projectBilling.colQuantity"), numeric: true },
              { key: "unit", label: t("projectBilling.colRate"), numeric: true },
              { key: "account", label: t("projectBilling.colAccount") },
              { key: "amount", label: t("projectBilling.colAmount"), numeric: true },
            ]}>
              {preview.lines.map((line, index) => (
                <tr key={index}>
                  <td>{line.description}{line.source === "time" ? <> <Badge variant="info">{t("projectBilling.fromTime")}</Badge></> : <> <Badge variant="info">{t("projectBilling.fromCharge")}</Badge></>}</td>
                  <td className="num num-end">{(line.quantity_hundredths / 100).toFixed(2)}</td>
                  <td className="num num-end">{money(line.unit_rappen)}</td>
                  <td>
                    {(() => {
                      const account = incomeAccounts.find((a) => a.id === line.income_account_id);
                      return account ? accountLabel(account) : "–";
                    })()}
                    {line.income_account_source === "activity" ? <> <Badge variant="neutral">{t("projectBilling.accountFromActivity")}</Badge></> : null}
                  </td>
                  <td className="num num-end">{money(line.amount_rappen)}</td>
                </tr>
              ))}
            </DataTable>
            {(() => {
              // Konto der Tätigkeit aus einem anderen Buch: hier gilt das gewählte Konto (Finanz-Review K1)
              const names = [...new Set(preview.lines.filter((line) => line.income_account_source === "other_book").map((line) => line.description))];
              return names.length > 0 ? <StatusBanner tone="info" message={t("projectBilling.accountOtherBook", { activities: names.join(", ") })} /> : null;
            })()}
            <dl className="invoice-vat-summary num">
              <dt>{t("projectBilling.net")}</dt>
              <dd className="num-end">{money(preview.net_rappen)}</dd>
              {preview.vat_rappen !== null ? (<><dt>{t("projectBilling.vat")}</dt><dd className="num-end">{money(preview.vat_rappen)}</dd></>) : null}
              {preview.rounding_rappen ? (<><dt>{t("projectBilling.rounding")}</dt><dd className="num-end">{money(preview.rounding_rappen)}</dd></>) : null}
              <dt className="invoice-vat-summary-total">{t("projectBilling.total")}</dt>
              <dd className="num-end invoice-vat-summary-total">{money(preview.total_rappen)}</dd>
            </dl>
            <p className="field-help">
              {t("projectBilling.roundingLine", { recorded: durationText(preview.minutes_recorded, t), billed: hoursText(preview.minutes_billed), unit: preview.rounding_unit })}
            </p>
          </div>
        ) : step === 3 ? (
          <StatusBanner tone="success" message={t("projectBilling.created")} />
        ) : null}
      </Modal>
    </div>
  );
}
