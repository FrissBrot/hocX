"use client";

import Link from "next/link";
import type { Route } from "next";
import { Fragment, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { billingErrorOf, financeErrorMessage } from "@/components/finances/finance-errors";
import type { ProjectPartnerRef } from "@/components/projects/types";
import { ActionIcon } from "@/components/ui/action-icons";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { EmptyState } from "@/components/ui/empty-state";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { selectionNetRappen } from "@/lib/finances/billing-selection";
import { withBook } from "@/lib/finances/book";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { addDaysIso } from "@/lib/submissions/wizard";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { FinanceProjectOption, InvoiceSettings, LedgerAccountNode, ProjectBillingCandidates, ProjectBillingPreview } from "@/types/api";

/** Projektnummer wie «PR-14» (wie `projectNumber` in components/projects/project-labels.tsx, ohne dessen Namensraum). */
function projectNumberLabel(number: number): string {
  return `PR-${number}`;
}

/** Gerundete Minuten als Stunden mit zwei Nachkommastellen (gleich wie die Rechnungsmenge). */
function hoursText(minutes: number): string {
  return (Math.round((minutes * 100) / 60) / 100).toFixed(2);
}

function accountLabel(account: LedgerAccountNode): string {
  const name = account.name ?? "";
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

function ratePercent(bp: number, locale: string): string {
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(bp / 100);
}

type Step = 1 | 2 | 3;
type Problem = { code: string; count?: number } | null;

/**
 * Ablauf «Verrechnen» (1.19, Brief 79, Mockup «Verrechnen»): Leistungen wählen → Vorschau → Entwurf. Eine Zeile je
 * Tätigkeit, einzelne Stunden in der Beilage. Nicht wählbare Einträge bleiben sichtbar, gedämpft und mit Grund. Beträge
 * der Vorschau und des Entwurfs rechnet der Server; das Zwischentotal in Schritt 1 folgt derselben Rechnung
 * (`lib/finances/billing-selection.ts`). Auf dem Smartphone Vollbild mit Schrittanzeige, Total über den Knöpfen.
 */
export function ProjectBillingWizard({
  project,
  bookQ,
  currency,
  settings,
  incomeAccounts,
  onClose,
  onCreated,
}: {
  project: FinanceProjectOption;
  bookQ: string | null;
  currency: string;
  settings: InvoiceSettings | null;
  incomeAccounts: LedgerAccountNode[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const money = (rp: number | null | undefined) => (rp == null ? "–" : formatMoney(rp / 100, currency, locale, { currencyFirst: true }));
  const plain = (rp: number) => formatMoney(rp / 100, currency, locale);

  const vatEnabled = Boolean(settings?.vat?.enabled);
  const vatRates = useMemo(() => settings?.vat?.current_rates ?? [], [settings]);
  const termsDays = settings?.payment_terms_days ?? 30;

  const [step, setStep] = useState<Step>(1);
  const [until, setUntil] = useState(() => swissTodayIso(new Date()));
  const [candidates, setCandidates] = useState<ProjectBillingCandidates | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [partner, setPartner] = useState<ProjectPartnerRef | null>(null);
  const [selectedEntries, setSelectedEntries] = useState<Set<string>>(new Set());
  const [selectedCharges, setSelectedCharges] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [incomeAccount, setIncomeAccount] = useState<string | null>(incomeAccounts[0]?.id ?? null);
  const [vatCode, setVatCode] = useState<string | null>(vatEnabled ? vatRates[0]?.code ?? null : null);
  const [issueDate, setIssueDate] = useState("");
  const [withTimesheet, setWithTimesheet] = useState(true);
  const [preview, setPreview] = useState<ProjectBillingPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem>(null);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [created, setCreated] = useState<{ invoice_id: string; total_rappen: number } | null>(null);

  useEffect(() => {
    browserApiFetch<{ partner: ProjectPartnerRef | null }>(`/api/projects/${project.id}`)
      .then((data) => setPartner(data?.partner ?? null))
      .catch(() => setPartner(null));
  }, [project.id]);

  useEffect(() => {
    if (incomeAccount === null && incomeAccounts[0]) setIncomeAccount(incomeAccounts[0].id);
  }, [incomeAccounts, incomeAccount]);

  function fail(error: unknown) {
    const billing = billingErrorOf(error);
    const special = ["too_many_lines", "too_many_items", "preview_stale", "selection_taken", "project_without_partner"];
    if (billing && special.includes(billing.code)) {
      setProblem({ code: billing.code, count: typeof billing.params.count === "number" ? billing.params.count : undefined });
      setErrorText(null);
    } else {
      setProblem(null);
      setErrorText(financeErrorMessage(error, t, "projectBilling.actionFailed"));
    }
  }

  async function loadCandidates(nextUntil: string) {
    setProblem(null);
    setErrorText(null);
    setLoadFailed(false);
    try {
      const data = await browserApiFetch<ProjectBillingCandidates>(`/api/projects/${project.id}/billing/candidates?until=${encodeURIComponent(nextUntil)}`);
      setCandidates(data ?? null);
      setSelectedEntries(new Set((data?.groups ?? []).flatMap((group) => group.entry_ids)));
      setSelectedCharges(new Set((data?.charges ?? []).filter((c) => c.state === "open" && c.billable).map((c) => c.id)));
    } catch {
      setCandidates(null);
      setLoadFailed(true);
    }
  }

  useEffect(() => {
    void loadCandidates(until);
    // nur beim Öffnen; ein neuer Stichtag lädt über das Datumsfeld
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function requestBody(overrides: { issue?: string; timesheet?: boolean } = {}) {
    const issue = overrides.issue ?? issueDate;
    const timesheet = overrides.timesheet ?? withTimesheet;
    return {
      entry_ids: [...selectedEntries], charge_ids: [...selectedCharges], book_id: bookQ, income_account_id: incomeAccount,
      vat_code: vatEnabled ? vatCode : null, timesheet_mode: timesheet ? "no_persons" : null, draft_issue_date: issue || null,
    };
  }

  async function runPreview(overrides: { issue?: string; timesheet?: boolean } = {}) {
    if (!incomeAccount || busy) return;
    setBusy(true);
    setProblem(null);
    setErrorText(null);
    try {
      const data = await browserApiFetch<ProjectBillingPreview>(`/api/projects/${project.id}/billing/preview`, { method: "POST", body: JSON.stringify(requestBody(overrides)) });
      setPreview(data ?? null);
      setStep(2);
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }

  async function createDraft() {
    if (!preview || busy) return;
    setBusy(true);
    setProblem(null);
    setErrorText(null);
    try {
      const data = await browserApiFetch<{ invoice_id: string; total_rappen: number }>(`/api/projects/${project.id}/billing/drafts`, {
        method: "POST", body: JSON.stringify({ ...requestBody(), preview_hash: preview.preview_hash }),
      });
      setCreated(data ?? null);
      setStep(3);
      onCreated();
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }

  async function reloadSelection() {
    setStep(1);
    setPreview(null);
    await loadCandidates(until);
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

  function toggleCharge(id: string, on: boolean) {
    setSelectedCharges((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  const groups = candidates?.groups ?? [];
  const entries = candidates?.entries ?? [];
  const openCharges = (candidates?.charges ?? []).filter((c) => c.billable && c.state === "open");
  const draftCharges = (candidates?.charges ?? []).filter((c) => c.billable && c.state === "draft");
  const hasPartner = candidates?.has_partner ?? true;
  const nothing = candidates !== null && groups.length === 0 && openCharges.length === 0;
  const selectedCount = selectedEntries.size + selectedCharges.size;
  const net = candidates ? selectionNetRappen(groups, entries, selectedEntries, openCharges, selectedCharges) : null;
  // Nicht wählbare Einträge erscheinen unter der ersten Gruppe ihrer Tätigkeit
  const firstGroupOf = new Map<string, string>();
  for (const group of groups) if (!firstGroupOf.has(group.activity_id)) firstGroupOf.set(group.activity_id, `${group.activity_id}-${group.rate_rappen}`);
  const blockedText = (candidates?.blocked ?? []).map((b) => t(`projectBilling.blocked.${b.reason}`, { count: b.entries, hours: hoursText(b.minutes) }));
  const waiting = (candidates?.blocked ?? []).some((b) => b.reason === "waiting");

  const partnerName = partner?.display_name ?? preview?.recipient_name ?? "";
  const description = [`${projectNumberLabel(project.number)} · ${project.title}`, partnerName].filter(Boolean).join(" · ");
  const dueIso = issueDate ? addDaysIso(issueDate, termsDays) : null;
  const hasTimeLines = Boolean(preview?.lines.some((line) => line.source === "time"));
  const chargeLines = preview ? preview.lines.filter((line) => line.source === "charge").length : 0;
  const vatRows = (preview?.vat_breakdown ?? []).filter((row) => row.rate_bp !== null && row.rate_bp > 0);
  const steps = [t("projectBilling.stepServices"), t("projectBilling.stepPreview"), t("projectBilling.stepDraft")];

  function problemBanner() {
    if (!problem) return null;
    if (problem.code === "too_many_lines" || problem.code === "too_many_items") {
      return <StatusBanner tone="warning" title={t("projectBilling.tooManyTitle")} message={t("projectBilling.tooManyText")} />;
    }
    if (problem.code === "preview_stale") {
      return (
        <StatusBanner tone="warning" title={t("projectBilling.staleTitle")} message={t("projectBilling.staleText")}
          actions={<button type="button" className="button-secondary" onClick={() => void runPreview()} disabled={busy}>{t("projectBilling.staleReload")}</button>} />
      );
    }
    if (problem.code === "selection_taken") {
      return (
        <StatusBanner tone="error" title={t("projectBilling.takenTitle", { count: problem.count ?? 0 })} message={t("projectBilling.takenText")}
          actions={<button type="button" className="button-secondary" onClick={() => void reloadSelection()}>{t("projectBilling.takenReload")}</button>} />
      );
    }
    return null;
  }

  const noPartnerBanner = (
    <StatusBanner tone="error" title={t("projectBilling.noPartnerTitle")} message={t("projectBilling.noPartnerText")}
      actions={<Link className="button-secondary" href={`/projects/${project.id}` as Route}>{t("projectBilling.noPartnerAction")}</Link>} />
  );

  const footerStart = step === 1 && !nothing && candidates && hasPartner ? (
    <span className="billing-wizard-total">
      <strong className="num">{net === null ? t("projectBilling.totalInPreview") : t("projectBilling.totalAmount", { amount: money(net) })}</strong>
      <span>{t("projectBilling.exclVat")}</span>
    </span>
  ) : undefined;

  const footer = step === 1 ? (
    nothing || !candidates ? (
      <button type="button" className="button-secondary" onClick={onClose}>{t("projectBilling.close")}</button>
    ) : (
      <>
        <button type="button" className="button-ghost" onClick={onClose}>{t("projectBilling.cancel")}</button>
        <button type="button" className="button-primary" onClick={() => void runPreview()} disabled={busy || selectedCount === 0 || !incomeAccount || !hasPartner}>
          {t("projectBilling.toPreview")}
        </button>
      </>
    )
  ) : step === 2 ? (
    <>
      <button type="button" className="button-secondary" onClick={() => setStep(1)}>{t("projectBilling.back")}</button>
      <button type="button" className="button-primary" onClick={() => void createDraft()} disabled={busy || !preview || problem?.code === "preview_stale" || problem?.code === "selection_taken"}>
        {t("projectBilling.createDraft")}
      </button>
    </>
  ) : (
    <button type="button" className="button-secondary" onClick={onClose}>{t("projectBilling.close")}</button>
  );

  return (
    <Modal open size="l" className="billing-wizard" title={t("projectBilling.wizardTitle")} description={description} onClose={onClose}
      footerStart={footerStart} footer={footer}>
      <ol className="wizard-steps billing-wizard-steps" aria-label={t("projectBilling.stepsLabel")}>
        {steps.map((label, index) => {
          const number = index + 1;
          const state = number < step ? " is-done" : number === step ? " is-active" : "";
          return (
            <li className="wizard-step" key={label} aria-current={number === step ? "step" : undefined}>
              <span className={`wizard-step-dot${state}`} aria-hidden="true">{number < step ? "✓" : number}</span>
              <span className={`wizard-step-label${number === step ? " is-active" : ""}`}>{label}</span>
              {number < steps.length ? <span className={`wizard-step-line${number < step ? " is-done" : ""}`} aria-hidden="true" /> : null}
            </li>
          );
        })}
      </ol>
      {problemBanner()}
      {errorText ? <StatusBanner tone="error" message={errorText} /> : null}

      {step === 1 ? (
        loadFailed ? (
          <StatusBanner tone="error" message={t("projectBilling.loadFailed")} />
        ) : !candidates ? (
          <p className="muted">{t("projectBilling.loading")}</p>
        ) : nothing ? (
          <EmptyState
            className="billing-wizard-empty"
            title={t("projectBilling.nothingTitle")}
            description={blockedText.length > 0 ? blockedText.join(" ") : t("projectBilling.nothingText")}
            actions={waiting ? <Link className="button-secondary" href={"/time/approvals" as Route}>{t("projectBilling.toApprovals")}</Link> : undefined}
          />
        ) : (
          <div className="billing-wizard-body">
            {!hasPartner ? noPartnerBanner : null}
            <label className="field-stack billing-wizard-until">
              <span className="field-label">{t("projectBilling.until")}</span>
              <DateInput value={until} onChange={(value) => { setUntil(value); if (value) void loadCandidates(value); }} />
            </label>

            {groups.length > 0 ? (
              <section className="billing-wizard-section" aria-labelledby="billing-wizard-time">
                <h3 className="billing-wizard-section-title" id="billing-wizard-time">{t("projectBilling.sectionTime")}</h3>
                {groups.map((group) => {
                  const key = `${group.activity_id}-${group.rate_rappen}`;
                  const chosen = group.entry_ids.filter((id) => selectedEntries.has(id)).length;
                  const all = chosen === group.entry_ids.length;
                  const open = expanded.has(key);
                  const rows = entries.filter((e) => group.entry_ids.includes(e.id) || (!e.selectable && e.activity_id === group.activity_id && firstGroupOf.get(e.activity_id) === key));
                  const detailsId = `billing-wizard-entries-${key}`;
                  return (
                    <div key={key} className="card billing-wizard-group">
                      <div className="billing-wizard-group-head">
                        <input type="checkbox" aria-label={group.activity_name} checked={all} ref={(el) => { if (el) el.indeterminate = chosen > 0 && !all; }}
                          onChange={(e) => toggleEntries(group.entry_ids, e.target.checked)} />
                        <strong>{group.activity_name}</strong>
                        <span className="muted num billing-wizard-meta">{t("projectBilling.groupMeta", { hours: hoursText(group.rounded_minutes), rate: money(group.rate_rappen) })}</span>
                        <strong className="num billing-wizard-amount">{plain(group.amount_rappen)}</strong>
                        <button type="button" className="button-icon-soft" aria-expanded={open} aria-controls={detailsId}
                          aria-label={open ? t("projectBilling.hideEntries") : t("projectBilling.showEntries")}
                          onClick={() => setExpanded((cur) => { const next = new Set(cur); if (open) next.delete(key); else next.add(key); return next; })}>
                          <ActionIcon name={open ? "chevronDown" : "chevronRight"} width={16} height={16} aria-hidden="true" />
                        </button>
                      </div>
                      {open ? (
                        <div id={detailsId}>
                          <DataTable density="compact" columns={[
                            { key: "check", label: t("projectBilling.selectAll"), header: (
                              <input type="checkbox" aria-label={t("projectBilling.selectAll")} checked={all} onChange={(e) => toggleEntries(group.entry_ids, e.target.checked)} />
                            ) },
                            { key: "date", label: t("projectBilling.colDate") },
                            ...(candidates.details_visible ? [{ key: "person", label: t("projectBilling.colPerson") }] : []),
                            { key: "recorded", label: t("projectBilling.colRecordedShort"), numeric: true },
                            { key: "rounded", label: t("projectBilling.colRounded"), numeric: true },
                            { key: "text", label: t("projectBilling.colText") },
                          ]}>
                            {rows.map((entry) => (
                              <tr key={entry.id} className={entry.selectable ? undefined : "billing-wizard-dim"}>
                                <td>
                                  <input type="checkbox" aria-label={t("projectBilling.selectEntry", { date: formatDate(entry.work_date) })}
                                    checked={entry.selectable && selectedEntries.has(entry.id)} disabled={!entry.selectable}
                                    onChange={(e) => toggleEntries([entry.id], e.target.checked)} />
                                </td>
                                <td className="num">{formatDate(entry.work_date)}</td>
                                {candidates.details_visible ? <td>{entry.person_name ?? ""}</td> : null}
                                <td className="num num-end">{t("projectBilling.duration", { hours: Math.floor(entry.minutes / 60), minutes: entry.minutes % 60 })}</td>
                                <td className="num num-end">{hoursText(entry.rounded_minutes)}</td>
                                <td>
                                  {entry.selectable ? (entry.description ?? "") : (
                                    <span className="billing-wizard-reason">{t(`projectBilling.reason.${entry.reason ?? "not_billable"}`)}</span>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </DataTable>
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </section>
            ) : null}

            {openCharges.length + draftCharges.length > 0 ? (
              <section className="billing-wizard-section" aria-labelledby="billing-wizard-charges">
                <h3 className="billing-wizard-section-title" id="billing-wizard-charges">{t("projectBilling.chargesTitle")}</h3>
                <ul className="billing-wizard-charges">
                  {[...openCharges, ...draftCharges].map((charge) => {
                    const selectable = charge.state === "open";
                    return (
                      <li key={charge.id} className={selectable ? "billing-wizard-charge" : "billing-wizard-charge billing-wizard-dim"}>
                        <input type="checkbox" aria-label={charge.description} checked={selectable && selectedCharges.has(charge.id)} disabled={!selectable}
                          onChange={(e) => toggleCharge(charge.id, e.target.checked)} />
                        <span className="billing-wizard-charge-text">
                          <strong>{charge.description}</strong>
                          <span className="muted">
                            {selectable
                              ? t("projectBilling.quantityTimes", { quantity: (charge.quantity_hundredths / 100).toString(), unit: t(`projectBilling.unit.${charge.unit}`), price: money(charge.unit_rappen) })
                              : charge.invoice_number ? t("projectBilling.chargeInDraft", { number: charge.invoice_number }) : t("projectBilling.chargeInSomeDraft")}
                          </span>
                        </span>
                        {selectable ? <strong className="num billing-wizard-amount">{plain(charge.amount_rappen)}</strong> : <span className="num billing-wizard-amount">{plain(charge.amount_rappen)}</span>}
                      </li>
                    );
                  })}
                </ul>
              </section>
            ) : null}

            <section className="billing-wizard-section" aria-labelledby="billing-wizard-account">
              <h3 className="billing-wizard-section-title" id="billing-wizard-account">{t("projectBilling.sectionAccount")}</h3>
              <div className="two-col">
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
              </div>
            </section>
          </div>
        )
      ) : step === 2 && preview ? (
        <div className="billing-wizard-body">
          {!preview.recipient_has_address ? (
            <StatusBanner tone="warning" title={t("projectBilling.addressTitle", { name: preview.recipient_name })} message={t("projectBilling.addressText")}
              actions={partner ? <Link className="button-secondary" href={`/partners/${partner.id}` as Route}>{t("projectBilling.addressAction")}</Link> : undefined} />
          ) : null}
          <div className="card billing-wizard-recipient">
            <strong>{preview.recipient_name}</strong>
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("projectBilling.issueDate")}</span>
                <DateInput value={issueDate} onChange={(value) => { setIssueDate(value); void runPreview({ issue: value }); }} />
                <span className="field-help">{t("projectBilling.issueDateHelp")}</span>
              </label>
              <div className="field-stack">
                <span className="field-label">{t("projectBilling.dueDate")}</span>
                <output className="invoice-due-output num">{dueIso ? formatDate(dueIso) : "–"}</output>
                <span className="field-help">{t("projectBilling.dueDateHelp", { days: termsDays })}</span>
              </div>
            </div>
          </div>
          <DataTable columns={[
            { key: "text", label: t("projectBilling.colDescription") },
            { key: "qty", label: t("projectBilling.colQuantity"), numeric: true },
            { key: "unit", label: t("projectBilling.colPrice"), numeric: true },
            ...(vatEnabled ? [{ key: "vat", label: t("projectBilling.vat"), numeric: true }] : []),
            { key: "amount", label: t("projectBilling.colAmount"), numeric: true },
          ]}>
            {preview.lines.map((line, index) => (
              <tr key={index}>
                <td>
                  <span className="billing-wizard-charge-text">
                    <strong>{line.description}</strong>
                    {(() => {
                      const account = incomeAccounts.find((a) => a.id === line.income_account_id);
                      if (!account) return null;
                      return (
                        <span className="muted">
                          {t("projectBilling.lineAccount", { account: accountLabel(account) })}
                          {line.income_account_source === "activity" ? ` · ${t("projectBilling.accountFromActivity")}` : ""}
                        </span>
                      );
                    })()}
                  </span>
                </td>
                <td className="num num-end">
                  {line.source === "time" ? t("projectBilling.hours", { hours: (line.quantity_hundredths / 100).toFixed(2) }) : (line.quantity_hundredths / 100).toString()}
                </td>
                <td className="num num-end">{plain(line.unit_rappen)}</td>
                {vatEnabled ? <td className="num num-end">{line.vat_rate_bp === null ? "–" : `${ratePercent(line.vat_rate_bp, locale)} %`}</td> : null}
                <td className="num num-end">{plain(line.amount_rappen)}</td>
              </tr>
            ))}
          </DataTable>
          {(() => {
            // Konto der Tätigkeit aus einem anderen Buch: hier gilt das gewählte Konto (Finanz-Review K1)
            const names = [...new Set(preview.lines.filter((line) => line.income_account_source === "other_book").map((line) => line.description))];
            return names.length > 0 ? <StatusBanner tone="info" message={t("projectBilling.accountOtherBook", { activities: names.join(", ") })} /> : null;
          })()}
          <div className="billing-wizard-summary">
            <div className="field-stack">
              {hasTimeLines ? (
                <Switch checked={withTimesheet} onChange={(value) => { setWithTimesheet(value); void runPreview({ timesheet: value }); }}
                  label={t("projectBilling.withTimesheet")} help={t("projectBilling.withTimesheetHelp")} disabled={busy} />
              ) : null}
              <p className="field-help">
                {t("projectBilling.roundingLine", { recorded: t("projectBilling.duration", { hours: Math.floor(preview.minutes_recorded / 60), minutes: preview.minutes_recorded % 60 }), billed: hoursText(preview.minutes_billed), unit: preview.rounding_unit })}
              </p>
            </div>
            <dl className="invoice-vat-summary num">
              <dt>{t("projectBilling.net")}</dt>
              <dd className="num-end">{money(preview.net_rappen)}</dd>
              {preview.vat_rappen !== null ? (
                vatRows.length > 0 ? (
                  vatRows.map((row) => (
                    <Fragment key={row.rate_bp}>
                      <dt>{t("projectBilling.vatOf", { rate: ratePercent(row.rate_bp ?? 0, locale), net: plain(row.net_rappen) })}</dt>
                      <dd className="num-end">{money(row.vat_rappen)}</dd>
                    </Fragment>
                  ))
                ) : (<><dt>{t("projectBilling.vat")}</dt><dd className="num-end">{money(preview.vat_rappen)}</dd></>)
              ) : null}
              {preview.rounding_rappen ? (<><dt>{t("projectBilling.rounding")}</dt><dd className="num-end">{money(preview.rounding_rappen)}</dd></>) : null}
              <dt className="invoice-vat-summary-total">{t("projectBilling.total")}</dt>
              <dd className="num-end invoice-vat-summary-total">{money(preview.total_rappen)}</dd>
            </dl>
          </div>
        </div>
      ) : step === 3 ? (
        <EmptyState
          className="billing-wizard-empty"
          title={t("projectBilling.createdTitle")}
          description={t("projectBilling.createdText", {
            hours: hoursText(preview?.minutes_billed ?? 0), count: chargeLines, amount: money(created?.total_rappen ?? preview?.total_rappen ?? 0),
          })}
          actions={created ? <a className="button-primary" href={withBook(`/finances/invoices?invoice=${created.invoice_id}`, bookQ)}>{t("projectBilling.openDraft")}</a> : undefined}
        />
      ) : null}
    </Modal>
  );
}
