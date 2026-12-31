"use client";

import "@/app/styles/invoices.css";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { KasseHeader } from "@/components/finances/kasse-header";
import { ProjectPicker } from "@/components/finances/booking-project-select";
import { financeErrorMessage } from "@/components/finances/finance-errors";
import { InvoiceStatusBadge } from "@/components/finances/invoice-status";
import { ProjectBillingWizard } from "@/components/finances/project-billing-wizard";
import { ProjectChargeDialog } from "@/components/finances/project-charge-dialog";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type {
  FinanceBook,
  FinanceProjectOption,
  InvoiceSettings,
  InvoiceStatus,
  LedgerAccountChart,
  LedgerAccountNode,
  ProjectBillingSummary,
  ProjectCharge,
} from "@/types/api";

/** Abgeschlossene oder abgebrochene Projekte nehmen keine neuen Positionen an (Server: ENDED_STATUSES). */
const ENDED_STATUSES = new Set(["closed", "cancelled"]);

/** Gerundete Minuten als Stunden mit zwei Nachkommastellen (gleich wie die Rechnungsmenge). */
export function hoursText(minutes: number): string {
  return (Math.round((minutes * 100) / 60) / 100).toFixed(2);
}

/** Heute als Schweizer Kalendertag (nicht der UTC-Tag, der nach Mitternacht noch der Vortag ist). */
export function todayIso(now: Date = new Date()): string {
  return swissTodayIso(now);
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
  // Position von Hand: null = zu, "new" = neu, sonst die bearbeitete Position
  const [chargeEdit, setChargeEdit] = useState<ProjectCharge | "new" | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const ended = project ? ENDED_STATUSES.has(project.status) : false;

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

  function openWizard() {
    setWizardOpen(true);
  }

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
    { key: "text", label: t("projectBilling.colText") },
    { key: "date", label: t("projectBilling.colDate") },
    { key: "kind", label: t("projectBilling.colKind") },
    { key: "qty", label: t("projectBilling.colQuantity") },
    { key: "amount", label: t("projectBilling.colAmount"), numeric: true },
    { key: "state", label: t("projectBilling.colState") },
    { key: "actions", label: t("projectBilling.colActions"), header: <span className="visually-hidden">{t("projectBilling.colActions")}</span> },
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
              {canManage && !ended ? (
                <button type="button" className="button-secondary" onClick={() => setChargeEdit("new")} data-help-id="finances.project_billing.add_charge">
                  {t("projectBilling.addCharge")}
                </button>
              ) : null}
            </div>
            {ended ? <StatusBanner tone="info" title={t("projectBilling.endedTitle")} message={t("projectBilling.endedText")} /> : null}
            <DataTable columns={chargeColumns} emptyMessage={t("projectBilling.noCharges")}>
              {charges.map((charge) => (
                <tr key={charge.id}>
                  <td><strong>{charge.description}</strong></td>
                  <td className="num">{formatDate(charge.charge_date)}</td>
                  <td>{t(`projectBilling.kind.${charge.kind}`)}</td>
                  <td className="num">
                    {charge.kind === "flat" && charge.quantity_hundredths === 100
                      ? t("projectBilling.unit.flat")
                      : t("projectBilling.quantityTimes", { quantity: (charge.quantity_hundredths / 100).toString(), unit: t(`projectBilling.unit.${charge.unit}`), price: formatMoney(charge.unit_rappen / 100, currency, locale) })}
                  </td>
                  <td className="num num-end">{money(charge.amount_rappen)}</td>
                  <td>
                    {!charge.billable ? (
                      <Badge variant="neutral">{t("projectBilling.state.not_billable")}</Badge>
                    ) : (
                      <Badge variant={charge.state === "open" ? "info" : charge.state === "draft" ? "warning" : "neutral"}>{t(`projectBilling.state.${charge.state}`)}</Badge>
                    )}
                  </td>
                  <td className="billing-charge-actions">
                    {charge.state === "open" && canManage && !ended ? (
                      <ActionMenu ariaLabel={t("projectBilling.chargeActions", { text: charge.description })} items={[
                        { label: t("projectBilling.chargeEdit"), onClick: () => setChargeEdit(charge) },
                        { label: t("projectBilling.chargeDelete"), onClick: () => void deleteCharge(charge), danger: true, separatorBefore: true },
                      ]} />
                    ) : charge.state === "draft" ? (
                      <span className="billing-charge-lock" role="img" aria-label={t("projectBilling.chargeLocked")} title={t("projectBilling.chargeLocked")}><ActionIcon name="lock" width={16} height={16} aria-hidden="true" /></span>
                    ) : charge.state === "billed" && charge.invoice_id ? (
                      <a className="button-icon-soft" href={withBook(`/finances/invoices?invoice=${charge.invoice_id}`, bookQ)}
                        aria-label={t("projectBilling.chargeOpenInvoice", { number: charge.invoice_number ?? t("projectBilling.draft") })}><ActionIcon name="link" width={16} height={16} aria-hidden="true" /></a>
                    ) : null}
                  </td>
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

      {chargeEdit !== null && project ? (
        <ProjectChargeDialog
          project={project}
          charge={chargeEdit === "new" ? null : chargeEdit}
          currency={currency}
          settings={settings}
          onClose={() => setChargeEdit(null)}
          onSaved={() => {
            setChargeEdit(null);
            showToast(t("projectBilling.chargeSaved"), "success");
            void load(project.id);
          }}
        />
      ) : null}

      {wizardOpen && project ? (
        <ProjectBillingWizard
          project={project}
          bookQ={bookQ}
          currency={currency}
          settings={settings}
          incomeAccounts={incomeAccounts}
          onClose={() => setWizardOpen(false)}
          onCreated={() => void load(project.id)}
        />
      ) : null}
    </div>
  );
}
