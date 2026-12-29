"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCloseCheckRules } from "@/components/admin/admin-close-check-rules";
import { MetricHistory, type MetricDef } from "@/components/admin/metric-history";
import { TenantPicker } from "@/components/admin/tenant-picker";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import {
  ASSISTANT_API, ASSISTANT_FEEDBACK_REASONS, ASSISTANT_STAGES, type AdminAssistantOverview, type AdminAssistantTenantPackage, type AssistantCheckState, type AssistantCreditPackage,
  type AssistantStage,
} from "@/lib/assistant/api";
import { CHART_COLORS } from "@/lib/constants/chart-colors";
import { formatDate, formatDateTime, formatInteger, formatRappen } from "@/lib/utils/format";

const STAGES = ASSISTANT_STAGES;
const AVAILABILITY = ["none", "pilot", "all"] as const;
const TABS = ["overview", "config", "billing", "packages", "stats", "closeCheck"] as const;
const CHECK_VARIANT = { ok: "success", attention: "warning", not_configured: "neutral", error: "danger", format_unknown: "neutral" } as const;
const EMPTY_PACKAGE = { code: "", name: "", credits: "", monthly: "", yearly: "", sort: "0", bookable: true };

function chfToRp(value: string): number | null {
  const parsed = Number(value.trim().replace(",", "."));
  return value.trim() === "" || !Number.isFinite(parsed) || parsed < 0 ? null : Math.round(parsed * 100);
}

const OUTCOMES = ["answered", "no_source", "refused", "greeting", "data_later", "data_off", "data_unfinished", "cancelled", "error", "clarify"] as const;

/**
 * Plattform-Konsole › Betrieb › Assistent (1.16): Übersicht, Konfiguration (dreistufige
 * Freigabe, Notschalter, Grenzen, Modelltabelle), Statistiken. Nur Zahlen, Kosten und
 * Fehlercodes - nie Fragen oder Antworten. Anbieter, Endpunkt und Schlüssel nur zur Ansicht.
 */
export function AdminAssistant({ initialOverview }: { initialOverview: AdminAssistantOverview }) {
  const t = useTranslations("admin.assistant");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [overview, setOverview] = useState(initialOverview);
  const [availability, setAvailability] = useState(initialOverview.availability);
  const [paused, setPaused] = useState(initialOverview.paused);
  const [userPerMinute, setUserPerMinute] = useState(initialOverview.user_per_minute);
  const [maxChars, setMaxChars] = useState(initialOverview.max_question_chars);
  const [models, setModels] = useState(initialOverview.models);
  const [budget, setBudget] = useState(initialOverview.budget.budget_chf === null ? "" : String(initialOverview.budget.budget_chf));
  const [helpPerDay, setHelpPerDay] = useState(initialOverview.help_per_day);
  // Verlauf (1.17): Obergrenze für alle Organisationen (kein / 7 / 30 Tage)
  const [historyMax, setHistoryMax] = useState(String(initialOverview.history_max_days ?? 30));
  // A2 (1.17): Datenfragen nur mit schriftlicher Bestätigung des Anbieters (Datum + Referenz)
  const [dataAvailability, setDataAvailability] = useState(initialOverview.data_availability ?? "none");
  // 1.19 I5: KI-Deutung von Importdateien (eigene Freigabe, gleiche Bestätigung des Anbieters)
  const [importAiAvailability, setImportAiAvailability] = useState(initialOverview.import_ai_availability ?? "none");
  const [confirmedOn, setConfirmedOn] = useState(initialOverview.provider_confirmed_on ?? "");
  const [confirmedRef, setConfirmedRef] = useState(initialOverview.provider_confirmed_ref ?? "");
  const providerConfirmed = confirmedOn.trim() !== "" && confirmedRef.trim() !== "";
  const [busy, setBusy] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; code: string | null; duration_ms: number } | null>(null);
  // 1605: Kostendeckel je Organisation (Eingabe in CHF, gespeichert in Rappen; leer = kein Deckel)
  const [capTenant, setCapTenant] = useState<string | null>(null);
  const [capValue, setCapValue] = useState("");
  const capParsed = Number(capValue.trim().replace(",", "."));
  const capRp = capValue.trim() === "" || !Number.isFinite(capParsed) || capParsed < 0 ? null : Math.round(capParsed * 100);
  const n = (value: number) => formatInteger(value, locale);
  const chf = (rp: number | null) => (rp === null ? t("cap.none") : t("usage.chf", { value: rp / 100 }));
  const m = overview.metrics;
  // B2 (1.17): Reiter per ?tab= (Link aus «Braucht Aufmerksamkeit»)
  const searchParams = useSearchParams();
  const tabParam = searchParams.get("tab");
  const [tab, setTab] = useState<string>(TABS.find((id) => id === tabParam) ?? "overview");
  const [packageForm, setPackageForm] = useState(EMPTY_PACKAGE);
  const [packageDialog, setPackageDialog] = useState(false);
  const [assignments, setAssignments] = useState<AdminAssistantTenantPackage[] | null>(null);
  const [assignTenant, setAssignTenant] = useState<string | null>(null);
  const [assignCode, setAssignCode] = useState("");
  const [assignQuantity, setAssignQuantity] = useState("1");
  const packageCredits = Number(packageForm.credits);
  const packageValid = /^[a-z0-9][a-z0-9_-]{0,39}$/.test(packageForm.code) && packageForm.name.trim() !== "" && Number.isInteger(packageCredits)
    && packageCredits >= 1 && (packageForm.monthly.trim() === "" || chfToRp(packageForm.monthly) !== null)
    && (packageForm.yearly.trim() === "" || chfToRp(packageForm.yearly) !== null);

  useEffect(() => {
    if (tab !== "packages" || assignments !== null) return;
    browserApiFetch<AdminAssistantTenantPackage[]>(ASSISTANT_API.adminTenantPackages).then(setAssignments).catch(() => setAssignments([]));
  }, [tab, assignments]);

  function errorToast(error: unknown) {
    showToast(error instanceof ApiError && error.message ? error.message : t("config.saveFailed"), "error");
  }

  async function savePackage() {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(`${ASSISTANT_API.adminPackages}/${packageForm.code}`, {
        method: "PUT",
        body: JSON.stringify({
          name: packageForm.name.trim(), credits: packageCredits, price_monthly_rp: chfToRp(packageForm.monthly),
          price_yearly_rp: chfToRp(packageForm.yearly), sort_order: Number(packageForm.sort) || 0, is_bookable: packageForm.bookable,
        }),
      }));
      setPackageForm(EMPTY_PACKAGE);
      setPackageDialog(false);
      showToast(t("config.saved"), "success");
    } catch (error) {
      errorToast(error);
    } finally {
      setBusy(false);
    }
  }

  async function deletePackage(code: string) {
    if (!(await confirm({ message: t("packages.deleteConfirm", { code }), confirmLabel: t("packages.delete"), tone: "danger" }))) return;
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(`${ASSISTANT_API.adminPackages}/${code}`, { method: "DELETE" }));
    } catch (error) {
      errorToast(error);
    } finally {
      setBusy(false);
    }
  }

  function editPackage(item: AssistantCreditPackage) {
    setPackageForm({
      code: item.code, name: item.name, credits: String(item.credits),
      monthly: item.price_monthly_rp === null ? "" : String(item.price_monthly_rp / 100),
      yearly: item.price_yearly_rp === null ? "" : String(item.price_yearly_rp / 100), sort: String(item.sort_order), bookable: item.is_bookable,
    });
    setPackageDialog(true);
  }

  function newPackage() {
    setPackageForm(EMPTY_PACKAGE);
    setPackageDialog(true);
  }

  async function assign(tenantId: string, code: string, quantity: number) {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.adminTenantPackages, {
        method: "PUT",
        body: JSON.stringify({ tenant_id: tenantId, package_code: code, quantity }),
      }));
      setAssignments(await browserApiFetch<AdminAssistantTenantPackage[]>(ASSISTANT_API.adminTenantPackages));
      showToast(t("config.saved"), "success");
    } catch (error) {
      errorToast(error);
    } finally {
      setBusy(false);
    }
  }

  async function runChecks() {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.adminChecksRun, { method: "POST" }));
    } catch (error) {
      errorToast(error);
    } finally {
      setBusy(false);
    }
  }

  async function acknowledge(kind: "consumptions" | "models") {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(`${ASSISTANT_API.adminChecks}/${kind}/acknowledge`, { method: "POST" }));
    } catch (error) {
      errorToast(error);
    } finally {
      setBusy(false);
    }
  }

  function findingText(finding: AssistantCheckState["findings"][number]): string {
    const stages = (finding.stages ?? []).join(", ");
    switch (finding.type) {
      case "deviation":
        return t("checks.findings.deviation", { own: n(finding.own_tokens ?? 0), provider: n(finding.provider_tokens ?? 0), percent: finding.deviation_percent ?? 0 });
      case "missing":
        return t("checks.findings.missing", { model: finding.model ?? "", stages });
      case "beta":
        return t("checks.findings.beta", { model: finding.model ?? "", stages });
      default:
        return t("checks.findings.price", { model: finding.model ?? "", field: finding.field === "price_out" ? t("config.priceOut") : t("config.priceIn"),
          configured: finding.configured ?? 0, provider: finding.provider ?? 0 });
    }
  }

  function checkCard(kind: "consumptions" | "models") {
    const check = overview.checks[kind];
    return (
      <section className="card section-stack" aria-labelledby={`admin-assistant-check-${kind}`}>
        <div className="admin-assistant-check-head">
          <h3 id={`admin-assistant-check-${kind}`} className="section-title">{t(`checks.${kind}.title`)}</h3>
          <Badge variant={CHECK_VARIANT[check.status]} dot>{t(`checks.status.${check.status}`)}</Badge>
        </div>
        <p className="muted">{t(`checks.${kind}.hint`)}</p>
        <p className="muted">
          {check.checked_at ? t("checks.checkedAt", { date: formatDateTime(check.checked_at, locale) }) : t("checks.never")}
          {check.numbers.code ? ` · ${t("checks.code", { code: check.numbers.code })}` : ""}
        </p>
        {kind === "consumptions" && check.numbers.own_tokens !== undefined ? (
          <p className="num">{t("checks.consumptions.numbers", { own: n(check.numbers.own_tokens ?? 0), provider: n(check.numbers.provider_tokens ?? 0),
            percent: check.numbers.deviation_percent ?? 0, from: check.numbers.from ?? "", to: check.numbers.to ?? "" })}</p>
        ) : null}
        {check.findings.length ? (
          <ul className="admin-assistant-findings">
            {check.findings.map((finding, index) => <li key={index}>{findingText(finding)}</li>)}
          </ul>
        ) : null}
        {check.open ? (
          <div>
            <button type="button" className="button-secondary" disabled={busy} onClick={() => void acknowledge(kind)}>{t("checks.acknowledge")}</button>
          </div>
        ) : check.status === "attention" && check.acknowledged_at ? (
          <p className="muted">{t("checks.acknowledgedAt", { date: formatDateTime(check.acknowledged_at, locale) })}</p>
        ) : null}
      </section>
    );
  }

  const statusKey = !overview.provider.configured ? "notConfigured" : overview.paused ? "paused" : overview.availability === "none" ? "off" : "ok";

  function updateStage(stage: (typeof STAGES)[number], patch: Partial<AssistantStage>) {
    setModels((current) => ({ ...current, [stage]: { ...current[stage], ...patch } }));
  }

  async function save() {
    setBusy(true);
    try {
      const next = await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.admin, {
        method: "PUT",
        body: JSON.stringify({
          availability, paused, user_per_minute: userPerMinute, max_question_chars: maxChars, models,
          monthly_budget_chf: budget.trim() === "" ? null : Number(budget), help_per_day: helpPerDay,
          data_availability: providerConfirmed ? dataAvailability : "none",
          import_ai_availability: providerConfirmed ? importAiAvailability : "none",
          provider_confirmed_on: confirmedOn.trim() === "" ? null : confirmedOn,
          provider_confirmed_ref: confirmedRef.trim() === "" ? null : confirmedRef.trim(),
          history_max_days: Number(historyMax),
        }),
      });
      setOverview(next);
      setDataAvailability(next.data_availability ?? "none");
      setImportAiAvailability(next.import_ai_availability ?? "none");
      setConfirmedOn(next.provider_confirmed_on ?? "");
      setConfirmedRef(next.provider_confirmed_ref ?? "");
      setHistoryMax(String(next.history_max_days ?? 30));
      showToast(t("config.saved"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("config.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setPilot(tenantId: string, pilot: boolean) {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.adminPilot, {
        method: "PUT",
        body: JSON.stringify({ tenant_id: tenantId, pilot }),
      }));
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("config.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setCostCap(tenantId: string, override: boolean, capRp: number | null) {
    setBusy(true);
    try {
      setOverview(await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.adminCostCap, {
        method: "PUT",
        body: JSON.stringify({ tenant_id: tenantId, override, cost_cap_rp: override ? capRp : null }),
      }));
      if (override) {
        setCapTenant(null);
        setCapValue("");
      }
      showToast(t("config.saved"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("config.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function testConnection() {
    setBusy(true);
    try {
      setTestResult(await browserApiFetch<{ ok: boolean; code: string | null; duration_ms: number }>(ASSISTANT_API.adminTest, { method: "POST" }));
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("config.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const defs: MetricDef[] = [
    { key: "questions", label: t("stats.questions"), kind: "bar", color: CHART_COLORS.analyticsTenants, format: "count" },
    { key: "no_source", label: t("stats.noSource"), kind: "line", color: CHART_COLORS.analyticsLoad, format: "count" },
    { key: "errors", label: t("stats.errors"), kind: "line", color: CHART_COLORS.analyticsErrors, format: "count" },
  ];
  const points = overview.daily.map((day) => ({ bucket: day.day, values: { questions: day.questions, no_source: day.no_source, errors: day.errors } }));
  const pilots = overview.tenants.filter((tenant) => tenant.pilot);

  const overviewTab = (
    <div className="section-stack">
      {overview.paused && overview.paused_reason === "budget" ? <StatusBanner tone="warning" message={t("budget.paused")} /> : null}
      {overview.models_fallback ? <StatusBanner tone="warning" message={t("config.modelsFallback")} /> : null}
      <section className="admin-kpi-row" aria-label={t("kpi.label")}>
        <StatTile label={t("kpi.status")} value={t(`status.${statusKey}`)} status={statusKey === "ok" ? "ok" : statusKey === "paused" ? "warning" : "unknown"} />
        <StatTile label={t("kpi.tenantsEnabled")} value={n(m.tenants_enabled)} />
        <StatTile label={t("kpi.questionsToday")} value={n(m.questions_today)} />
        <StatTile label={t("kpi.questionsMonth")} value={n(m.questions_month)} />
        <StatTile label={t("kpi.creditsMonth")} value={n(m.credits_month)} />
        <StatTile
          label={t("kpi.budget")}
          value={overview.budget.budget_chf === null ? t("budget.none") : t("budget.value", { cost: overview.budget.cost_chf, budget: overview.budget.budget_chf })}
          status={overview.budget.reached ? "warning" : undefined}
        />
        <StatTile label={t("kpi.p95")} value={t("kpi.ms", { value: m.p95_ms_24h })} />
        <StatTile label={t("kpi.errors")} value={n(m.errors_24h)} status={m.errors_24h > 0 ? "warning" : undefined} />
      </section>
      <section className="card section-stack" aria-labelledby="admin-assistant-daily">
        <h2 id="admin-assistant-daily" className="section-title">{t("stats.daily")}</h2>
        <MetricHistory points={points} defs={defs} bucketLabel={t("stats.day")} />
      </section>
    </div>
  );

  const pledged = Boolean(overview.provider_confirmed_on && overview.provider_confirmed_ref);
  const configTab = (
    <div className="section-stack">
      {overview.paused && overview.paused_reason === "budget" ? <StatusBanner tone="warning" message={t("budget.paused")} /> : null}
      <section className="card section-stack admin-assistant-pledge" aria-labelledby="admin-assistant-data">
        <div className="admin-assistant-check-head">
          <h2 id="admin-assistant-data" className="section-title">{t("data.pledgeTitle")}</h2>
          {pledged ? <Badge variant="success" dot>{t("data.confirmedBadge", { date: formatDate(overview.provider_confirmed_on) })}</Badge> : <Badge variant="neutral" dot>{t("data.notConfirmedBadge")}</Badge>}
        </div>
        <p className="muted">{t("data.hint")}</p>
        <div className="grid">
          <div className="field-stack">
            <label className="field-label" htmlFor="admin-assistant-confirmed-on">{t("data.confirmedOn")}</label>
            <DateInput id="admin-assistant-confirmed-on" value={confirmedOn} onChange={setConfirmedOn} />
          </div>
          <label className="field-stack">
            <span className="field-label">{t("data.confirmedRef")}</span>
            <input value={confirmedRef} maxLength={200} onChange={(event) => setConfirmedRef(event.target.value)} />
            <span className="field-help">{t("data.confirmedRefHelp")}</span>
          </label>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("data.availability")}</span>
          <Select
            value={providerConfirmed ? dataAvailability : "none"}
            disabled={!providerConfirmed}
            aria-describedby="admin-assistant-data-help"
            onChange={(event) => setDataAvailability(event.target.value as typeof dataAvailability)}
          >
            {AVAILABILITY.map((option) => <option key={option} value={option}>{t(`data.availabilityOptions.${option}`)}</option>)}
          </Select>
          <span id="admin-assistant-data-help" className="field-help">
            {providerConfirmed ? t("data.availabilityHelp") : t("data.needsConfirmation")}
          </span>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("data.importAi")}</span>
          <Select
            value={providerConfirmed ? importAiAvailability : "none"}
            disabled={!providerConfirmed}
            aria-describedby="admin-assistant-import-ai-help"
            onChange={(event) => setImportAiAvailability(event.target.value as typeof importAiAvailability)}
          >
            {AVAILABILITY.map((option) => <option key={option} value={option}>{t(`data.availabilityOptions.${option}`)}</option>)}
          </Select>
          <span id="admin-assistant-import-ai-help" className="field-help">
            {providerConfirmed ? t("data.importAiHelp") : t("data.needsConfirmation")}
          </span>
        </label>
      </section>
      <div className="admin-assistant-grid">
      <section className="card section-stack" aria-labelledby="admin-assistant-provider">
        <h2 id="admin-assistant-provider" className="section-title">{t("provider.title")}</h2>
        <dl className="admin-assistant-facts">
          <dt>{t("provider.name")}</dt>
          <dd>{overview.provider.name ?? t("provider.none")}</dd>
          <dt>{t("provider.host")}</dt>
          <dd>{overview.provider.host ?? t("provider.none")}</dd>
          <dt>{t("provider.key")}</dt>
          <dd>{overview.provider.key_set ? t("provider.keySet") : t("provider.keyMissing")}</dd>
        </dl>
        <p className="muted">{t("provider.readonly")}</p>
        <div>
          <button type="button" className="button-secondary" disabled={busy || !overview.provider.configured} onClick={() => void testConnection()}>
            {t("provider.test")}
          </button>
        </div>
        {testResult ? (
          <StatusBanner
            tone={testResult.ok ? "success" : "error"}
            message={testResult.ok ? t("provider.testOk", { ms: testResult.duration_ms }) : t("provider.testFailed", { code: testResult.code ?? "", ms: testResult.duration_ms })}
          />
        ) : null}
      </section>

      <section className="card section-stack" aria-labelledby="admin-assistant-config">
        <h2 id="admin-assistant-config" className="section-title">{t("config.availabilityTitle")}</h2>
        <label className="field-stack">
          <span className="field-label">{t("config.availability")}</span>
          <Select value={availability} onChange={(event) => setAvailability(event.target.value as typeof availability)}>
            {AVAILABILITY.map((option) => <option key={option} value={option}>{t(`config.availabilityOptions.${option}`)}</option>)}
          </Select>
          <span className="field-help">{t("config.availabilityHelp")}</span>
        </label>
        <Switch checked={paused} onChange={setPaused} label={t("config.paused")} />
        <div className="grid">
          <label className="field-stack">
            <span className="field-label">{t("config.userPerMinute")}</span>
            <input type="number" min={1} max={60} value={userPerMinute} onChange={(event) => setUserPerMinute(Number(event.target.value))} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("config.maxChars")}</span>
            <input type="number" min={200} max={4000} step={100} value={maxChars} onChange={(event) => setMaxChars(Number(event.target.value))} />
          </label>
        </div>
        <p className="muted">{t("config.globalPerMinute", { value: overview.global_per_minute })}</p>
      </section>
      </div>
      <section className="card section-stack" aria-labelledby="admin-assistant-models">
        <h2 id="admin-assistant-models" className="visually-hidden">{t("config.models")}</h2>
        <DataToolbar title={t("config.models")} description={t("config.modelsHelp")} />
        <DataTable
          density="compact"
          columns={[t("config.stage"), t("config.model"), t("config.fallback"), { key: "max", label: t("config.maxTokens"), numeric: true },
            { key: "in", label: t("config.weightIn"), numeric: true }, { key: "out", label: t("config.weightOut"), numeric: true },
            { key: "tariff", label: t("config.tariff"), numeric: true }, { key: "pin", label: t("config.priceIn"), numeric: true },
            { key: "pout", label: t("config.priceOut"), numeric: true }]}
        >
          {STAGES.map((stage) => (
            <tr key={stage}>
              <td>{t(`config.stages.${stage}`)}</td>
              <td><input aria-label={`${t(`config.stages.${stage}`)} · ${t("config.model")}`} value={models[stage].model} onChange={(event) => updateStage(stage, { model: event.target.value })} /></td>
              <td><input aria-label={`${t(`config.stages.${stage}`)} · ${t("config.fallback")}`} value={models[stage].fallback ?? ""} onChange={(event) => updateStage(stage, { fallback: event.target.value || null })} /></td>
              <td className="num num-end"><input type="number" min={50} max={4000} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.maxTokens")}`} value={models[stage].max_tokens} onChange={(event) => updateStage(stage, { max_tokens: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={100} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.weightIn")}`} value={models[stage].weight_in} onChange={(event) => updateStage(stage, { weight_in: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={100} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.weightOut")}`} value={models[stage].weight_out} onChange={(event) => updateStage(stage, { weight_out: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={1000} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.tariff")}`} value={models[stage].tariff} onChange={(event) => updateStage(stage, { tariff: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={1000} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.priceIn")}`} value={models[stage].price_in} onChange={(event) => updateStage(stage, { price_in: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={1000} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.priceOut")}`} value={models[stage].price_out} onChange={(event) => updateStage(stage, { price_out: Number(event.target.value) })} /></td>
            </tr>
          ))}
        </DataTable>
      </section>
      <section className="card section-stack" aria-labelledby="admin-assistant-costs">
        <h2 id="admin-assistant-costs" className="section-title">{t("config.costsTitle")}</h2>
        <div className="grid">
          <label className="field-stack">
            <span className="field-label">{t("config.budget")}</span>
            <input type="number" min={0} max={1000000} placeholder={t("budget.none")} value={budget} onChange={(event) => setBudget(event.target.value)} />
            <span className="field-help">{t("config.budgetHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("config.helpPerDay")}</span>
            <input type="number" min={1} max={500} value={helpPerDay} onChange={(event) => setHelpPerDay(Number(event.target.value))} />
            <span className="field-help">{t("config.helpPerDayHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("config.historyMax")}</span>
            <Select value={historyMax} onChange={(event) => setHistoryMax(event.target.value)}>
              {["0", "7", "30"].map((value) => (
                <option key={value} value={value}>{value === "0" ? t("config.historyOff") : t("config.historyDays", { days: Number(value) })}</option>
              ))}
            </Select>
            <span className="field-help">{t("config.historyMaxHelp")}</span>
          </label>
        </div>
      </section>
      <div className="admin-assistant-savebar">
        <button type="button" className="button-primary" disabled={busy} onClick={() => void save()}>{t("config.save")}</button>
      </div>

      <section className="card section-stack" aria-labelledby="admin-assistant-cap">
        <h2 id="admin-assistant-cap" className="section-title">{t("cap.title")}</h2>
        <p className="muted">{t("cap.intro")}</p>
        <div className="grid">
          <label className="field-stack">
            <span className="field-label">{t("cap.tenant")}</span>
            <TenantPicker value={capTenant} onChange={(tenant) => setCapTenant(tenant ? tenant.id : null)} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("cap.amount")}</span>
            <input type="number" min={0} max={100000} step={0.01} placeholder={t("cap.none")} value={capValue} onChange={(event) => setCapValue(event.target.value)} />
            <span className="field-help">{t("cap.amountHelp")}</span>
          </label>
        </div>
        <div>
          <button type="button" className="button-primary" disabled={busy || capTenant === null || (capValue.trim() !== "" && capRp === null)}
            onClick={() => { if (capTenant) void setCostCap(capTenant, true, capRp); }}>
            {t("cap.save")}
          </button>
        </div>
        <DataTable
          density="compact"
          columns={[t("stats.tenant"), { key: "cap", label: t("cap.cap"), numeric: true }, { key: "plan", label: t("cap.planCap"), numeric: true },
            { key: "cost", label: t("usage.cost"), numeric: true }, t("cap.status"), ""]}
          emptyMessage={t("cap.empty")}
        >
          {overview.cost_caps.map((row) => (
            <tr key={row.id}>
              <td>{row.name}</td>
              <td className="num num-end">{chf(row.cap_rp)}</td>
              <td className="num num-end">{chf(row.plan_cap_rp)}</td>
              <td className="num num-end">{t("usage.chf", { value: row.cost_chf })}</td>
              <td><Badge variant={row.reached ? "warning" : "success"} dot>{row.reached ? t("cap.reached") : t("cap.ok")}</Badge></td>
              <td><button type="button" className="button-secondary" disabled={busy} onClick={() => void setCostCap(row.id, false, null)}>{t("cap.reset")}</button></td>
            </tr>
          ))}
        </DataTable>
      </section>

      <section className="card section-stack" aria-labelledby="admin-assistant-pilot">
        <h2 id="admin-assistant-pilot" className="section-title">{t("config.pilotTitle")}</h2>
        <label className="field-stack">
          <span className="field-label">{t("config.pilotAdd")}</span>
          <TenantPicker value={null} onChange={(tenant) => { if (tenant) void setPilot(tenant.id, true); }} />
        </label>
        <DataTable density="compact" columns={[t("stats.tenant"), t("stats.enabled"), ""]} emptyMessage={t("config.pilotEmpty")}>
          {pilots.map((tenant) => (
            <tr key={tenant.id}>
              <td>{tenant.name}</td>
              <td><Badge variant={tenant.enabled ? "success" : "neutral"} dot>{tenant.enabled ? t("stats.yes") : t("stats.no")}</Badge></td>
              <td><button type="button" className="button-secondary" disabled={busy} onClick={() => void setPilot(tenant.id, false)}>{t("config.pilotRemove")}</button></td>
            </tr>
          ))}
        </DataTable>
      </section>
    </div>
  );

  const statsTab = (
    <div className="section-stack">
      <DataToolbar title={t("stats.outcomes")} description={t("stats.feedback", { up: overview.feedback_30d.up, down: overview.feedback_30d.down })} />
      <DataTable density="compact" columns={[t("stats.outcomes"), { key: "count", label: t("stats.count"), numeric: true }]}>
        {OUTCOMES.map((outcome) => (
          <tr key={outcome}>
            <td>{t(`stats.outcome.${outcome}`)}</td>
            <td className="num num-end">{n(overview.outcomes_30d[outcome] ?? 0)}</td>
          </tr>
        ))}
      </DataTable>
      {/* 1.19 (QW6): Rückmeldungen je Pfad, Ergebnis und Stufe mit festen Gründen (nur Zahlen) */}
      <DataToolbar title={t("stats.feedbackBy")} description={t("stats.feedbackByHint")} />
      <DataTable
        density="compact"
        columns={[
          t("stats.feedbackPath"), t("stats.outcomes"), t("stats.feedbackStage"),
          { key: "q", label: t("stats.questions"), numeric: true }, { key: "up", label: t("stats.feedbackUp"), numeric: true },
          { key: "down", label: t("stats.feedbackDown"), numeric: true }, t("stats.feedbackReasons"),
        ]}
        emptyMessage={t("stats.empty")}
      >
        {(overview.feedback_by_30d ?? []).map((row) => (
          <tr key={`${row.path}-${row.outcome}-${row.stage}`}>
            <td><code>{row.path}</code></td>
            <td>{OUTCOMES.some((outcome) => outcome === row.outcome) ? t(`stats.outcome.${row.outcome}`) : <code>{row.outcome}</code>}</td>
            <td>{row.stage === "none" ? "–" : row.stage}</td>
            <td className="num num-end">{n(row.questions)}</td>
            <td className="num num-end">{n(row.up)}</td>
            <td className="num num-end">{n(row.down)}</td>
            <td>
              {ASSISTANT_FEEDBACK_REASONS.filter((reason) => row.reasons[reason] > 0)
                .map((reason) => t("stats.feedbackReasonCount", { reason: t(`stats.feedbackReason.${reason}`), count: row.reasons[reason] }))
                .join(" · ") || "–"}
            </td>
          </tr>
        ))}
      </DataTable>
      {overview.quality_30d ? (
        <>
          <DataToolbar title={t("stats.quality")} />
          <DataTable density="compact" columns={[t("stats.qualityMetric"), { key: "value", label: t("stats.qualityValue"), numeric: true }]}
            emptyMessage={t("stats.empty")}>
            {([
              ["dataQuestions", n(overview.quality_30d.data_questions), false],
              ["noSourcePercent", overview.quality_30d.no_source_percent === null ? "–" : `${n(overview.quality_30d.no_source_percent)} %`, overview.quality_30d.warn_no_source],
              ["deepPercent", overview.quality_30d.deep_percent === null ? "–" : `${n(overview.quality_30d.deep_percent)} %`, overview.quality_30d.warn_deep],
              ["creditsPerAnswer", overview.quality_30d.credits_per_answer === null ? "–" : n(overview.quality_30d.credits_per_answer), false],
              ["avgMs", n(overview.quality_30d.avg_ms), false],
              ["clarify", n(overview.quality_30d.clarify), false],
              ["myWeek", n(overview.quality_30d.my_week), false],
            ] as const).map(([key, value, warn]) => (
              <tr key={key}>
                <td>{t(`stats.qualityKey.${key}`)}{warn ? <> <Badge variant="warning">{t("stats.qualityWarn")}</Badge></> : null}</td>
                <td className="num num-end">{value}</td>
              </tr>
            ))}
          </DataTable>
        </>
      ) : null}
      {overview.topics_30d ? (
        <>
          <DataToolbar title={t("stats.topics")} />
          <DataTable density="compact"
            columns={[t("stats.topic"), { key: "q", label: t("stats.questions"), numeric: true }, { key: "a", label: t("stats.answered"), numeric: true },
              { key: "n", label: t("stats.noSource"), numeric: true }, { key: "d", label: t("stats.feedbackDown"), numeric: true }]}
            emptyMessage={t("stats.empty")}>
            {overview.topics_30d.map((row) => (
              <tr key={row.topic}>
                <td><code>{row.topic}</code></td>
                <td className="num num-end">{n(row.questions)}</td>
                <td className="num num-end">{n(row.answered)}</td>
                <td className="num num-end">{n(row.no_source)}</td>
                <td className="num num-end">{n(row.down)}</td>
              </tr>
            ))}
          </DataTable>
        </>
      ) : null}
      <DataToolbar title={t("stats.areas")} />
      <DataTable density="compact" columns={[t("stats.area"), { key: "count", label: t("stats.questions"), numeric: true }]} emptyMessage={t("stats.empty")}>
        {overview.areas_30d.map((row) => (
          <tr key={row.area}>
            <td>{row.area}</td>
            <td className="num num-end">{n(row.questions)}</td>
          </tr>
        ))}
      </DataTable>
      <DataToolbar title={t("stats.errorCodes")} />
      <DataTable density="compact" columns={[t("stats.code"), { key: "count", label: t("stats.count"), numeric: true }]} emptyMessage={t("stats.empty")}>
        {overview.errors_30d.map((row) => (
          <tr key={row.code}>
            <td><code>{row.code}</code></td>
            <td className="num num-end">{n(row.count)}</td>
          </tr>
        ))}
      </DataTable>
      <DataToolbar title={t("stats.tenants")} />
      <DataTable
        density="compact"
        columns={[t("stats.tenant"), t("stats.enabled"), t("stats.pilot"), { key: "q", label: t("stats.questions"), numeric: true }, { key: "c", label: t("stats.credits"), numeric: true }]}
        emptyMessage={t("stats.empty")}
      >
        {overview.tenants.map((tenant) => (
          <tr key={tenant.id}>
            <td>{tenant.name}</td>
            <td>{tenant.enabled ? t("stats.yes") : t("stats.no")}</td>
            <td>{tenant.pilot ? t("stats.yes") : t("stats.no")}</td>
            <td className="num num-end">{n(tenant.questions)}</td>
            <td className="num num-end">{n(tenant.credits)}</td>
          </tr>
        ))}
      </DataTable>
    </div>
  );


  const breakdown = overview.breakdown_30d;
  const negativeMargin = overview.usage_month.filter((row) => row.margin_chf < 0);
  const billingTab = (
    <div className="section-stack">
      {overview.paused && overview.paused_reason === "budget" ? <StatusBanner tone="warning" message={t("budget.paused")} /> : null}
      {negativeMargin.length > 0 ? (
        <StatusBanner tone="warning" message={t("billing.negativeBanner", { count: negativeMargin.length, names: negativeMargin.map((row) => row.name).join(", ") })} />
      ) : null}
      <section className="admin-kpi-row" aria-label={t("kpi.label")}>
        <StatTile
          label={t("kpi.budget")}
          value={overview.budget.budget_chf === null ? t("budget.none") : t("budget.value", { cost: overview.budget.cost_chf, budget: overview.budget.budget_chf })}
          status={overview.budget.reached ? "warning" : undefined}
        />
        <StatTile label={t("billing.budgetPercent")} value={overview.budget.percent === null ? "–" : t("usage.percentValue", { value: overview.budget.percent })} />
        <StatTile label={t("billing.requestsOpen")} value={n(overview.requests_open)} status={overview.requests_open > 0 ? "warning" : undefined} />
      </section>
      <DataToolbar
        title={t("usage.title")}
        description={t("billing.description")}
        actions={<a className="button-secondary button-ghost" href={ASSISTANT_API.adminExport} download>{t("billing.csv")}</a>}
      />
      <DataTable
        density="compact"
        columns={[t("stats.tenant"), { key: "quota", label: t("usage.quota"), numeric: true }, { key: "used", label: t("usage.used"), numeric: true },
          { key: "pct", label: t("usage.percent"), numeric: true }, { key: "cost", label: t("billing.cost"), numeric: true },
          { key: "rev", label: t("billing.revenue"), numeric: true }, { key: "margin", label: t("billing.margin"), numeric: true },
          { key: "cap", label: t("cap.cap"), numeric: true }]}
        emptyMessage={t("stats.empty")}
      >
        {overview.usage_month.map((row) => (
          <tr key={row.id}>
            <td>{row.name}</td>
            <td className="num num-end" title={t("billing.quotaParts", { plan: row.plan_quota, packages: row.package_quota })}>{n(row.quota)}</td>
            <td className="num num-end">{n(row.used)}</td>
            <td className="num num-end">{row.percent === null ? "–" : t("usage.percentValue", { value: Math.round(row.percent) })}</td>
            <td className="num num-end">{t("usage.chf", { value: row.cost_chf })}</td>
            <td className="num num-end">{t("usage.chf", { value: row.revenue_chf })}</td>
            <td className="num num-end">
              {t("usage.chf", { value: row.margin_chf })}
              {row.margin_chf < 0 ? <> <Badge variant="warning" dot>{t("billing.negative")}</Badge></> : null}
            </td>
            <td className="num num-end">
              {chf(row.cap_rp)}
              {row.cap_reached ? <> <Badge variant="warning" dot>{t("cap.reached")}</Badge></> : null}
            </td>
          </tr>
        ))}
      </DataTable>
      <DataToolbar title={t("billing.stagesTitle")} description={t("billing.stagesHint")} />
      <DataTable
        density="compact"
        columns={[t("config.stage"), { key: "q", label: t("stats.questions"), numeric: true }, { key: "tools", label: t("billing.toolCalls"), numeric: true },
          { key: "avg", label: t("billing.toolCallsAvg"), numeric: true }, { key: "in", label: t("billing.tokensIn"), numeric: true },
          { key: "out", label: t("billing.tokensOut"), numeric: true }, { key: "conf", label: t("billing.confidential"), numeric: true }]}
        emptyMessage={t("stats.empty")}
      >
        {breakdown.stages.map((row) => (
          <tr key={row.stage}>
            <td>{row.stage === "none" ? t("billing.stageNone") : t(`config.stages.${row.stage as "R" | "S" | "M" | "L" | "I"}`)}</td>
            <td className="num num-end">{n(row.questions)}</td>
            <td className="num num-end">{n(row.tool_calls)}</td>
            <td className="num num-end">{row.tool_calls_avg}</td>
            <td className="num num-end">{n(row.tokens_in)}</td>
            <td className="num num-end">{n(row.tokens_out)}</td>
            <td className="num num-end">{n(row.confidential)}</td>
          </tr>
        ))}
      </DataTable>
      <DataToolbar title={t("billing.placeholdersTitle")} description={t("billing.placeholdersHint")} />
      <DataTable density="compact" columns={[t("billing.placeholderType"), { key: "count", label: t("stats.count"), numeric: true }]} emptyMessage={t("stats.empty")}>
        {breakdown.placeholders.map((row) => (
          <tr key={row.type}>
            <td><code>{row.type}</code></td>
            <td className="num num-end">{n(row.count)}</td>
          </tr>
        ))}
      </DataTable>
      <div className="admin-assistant-check-head">
        <h2 className="section-title">{t("checks.title")}</h2>
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void runChecks()}>{t("checks.run")}</button>
      </div>
      {checkCard("consumptions")}
      {checkCard("models")}
    </div>
  );

  function assignedCount(code: string): number {
    return (assignments ?? []).filter((row) => row.package_code === code).length;
  }
  const assignedSum = (assignments ?? []).reduce((sum, row) => sum + row.quantity * row.credits, 0);

  const packagesTab = (
    <div className="admin-assistant-grid admin-assistant-packages-grid">
      <section className="card section-stack" aria-labelledby="admin-assistant-packages">
        <h2 id="admin-assistant-packages" className="section-title">{t("packages.title")}</h2>
        <p className="muted">{t("packages.intro")}</p>
        <div>
          <button type="button" className="button-secondary" onClick={newPackage}>{t("packages.add")}</button>
        </div>
        <DataTable
          density="compact"
          columns={[t("packages.code"), t("packages.name"), { key: "credits", label: t("packages.credits"), numeric: true },
            { key: "m", label: t("packages.monthly"), numeric: true }, { key: "y", label: t("packages.yearly"), numeric: true }, t("packages.bookable"), ""]}
          emptyMessage={t("packages.empty")}
        >
          {overview.packages.map((item) => (
            <tr key={item.code}>
              <td><code>{item.code}</code></td>
              <td>
                {item.name}
                {assignedCount(item.code) > 0 ? <span className="muted admin-assistant-assigned">{t("packages.assignedTo", { count: assignedCount(item.code) })}</span> : null}
              </td>
              <td className="num num-end">{n(item.credits)}</td>
              <td className="num num-end">{item.price_monthly_rp === null ? "–" : formatRappen(item.price_monthly_rp, locale)}</td>
              <td className="num num-end">{item.price_yearly_rp === null ? "–" : formatRappen(item.price_yearly_rp, locale)}</td>
              <td><Badge variant={item.is_bookable ? "success" : "neutral"} dot>{item.is_bookable ? t("stats.yes") : t("stats.no")}</Badge></td>
              <td>
                <ActionMenu items={[
                  { label: t("packages.edit"), onClick: () => editPackage(item) },
                  { label: t("packages.delete"), onClick: () => void deletePackage(item.code), danger: true, disabled: assignedCount(item.code) > 0 },
                ]} />
              </td>
            </tr>
          ))}
        </DataTable>
      </section>
      {packageDialog ? (
        <section className="card section-stack admin-assistant-form" aria-labelledby="admin-assistant-package-form">
          <h2 id="admin-assistant-package-form" className="section-title">{t("packages.save")}</h2>
          <div className="grid">
            <label className="field-stack">
              <span className="field-label">{t("packages.code")}</span>
              <input value={packageForm.code} maxLength={40} onChange={(event) => setPackageForm({ ...packageForm, code: event.target.value.trim().toLowerCase() })} />
              <span className="field-help">{t("packages.codeHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("packages.name")}</span>
              <input value={packageForm.name} maxLength={120} onChange={(event) => setPackageForm({ ...packageForm, name: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("packages.credits")}</span>
              <input type="number" min={1} max={1000000} value={packageForm.credits} onChange={(event) => setPackageForm({ ...packageForm, credits: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("packages.monthly")}</span>
              <input type="number" min={0} step={0.05} value={packageForm.monthly} onChange={(event) => setPackageForm({ ...packageForm, monthly: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("packages.yearly")}</span>
              <input type="number" min={0} step={0.05} value={packageForm.yearly} onChange={(event) => setPackageForm({ ...packageForm, yearly: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("packages.sort")}</span>
              <input type="number" min={0} max={10000} value={packageForm.sort} onChange={(event) => setPackageForm({ ...packageForm, sort: event.target.value })} />
            </label>
          </div>
          <Switch checked={packageForm.bookable} onChange={(value) => setPackageForm({ ...packageForm, bookable: value })} label={t("packages.bookable")} />
          <div className="admin-assistant-savebar">
            <button type="button" className="button-ghost" onClick={() => setPackageDialog(false)}>{t("packages.cancel")}</button>
            <button type="button" className="button-primary" disabled={busy || !packageValid} onClick={() => void savePackage()}>{t("packages.save")}</button>
          </div>
        </section>
      ) : null}
      <section className="card section-stack" aria-labelledby="admin-assistant-assign">
        <h2 id="admin-assistant-assign" className="section-title">{t("packages.assignTitle")}</h2>
        <p className="muted">
          {t("packages.assignIntro")}{" "}
          <Link href="/admin/package-requests">{t("packages.requestsLink", { count: overview.requests_open })}</Link>
        </p>
        <div className="grid">
          <label className="field-stack">
            <span className="field-label">{t("cap.tenant")}</span>
            <TenantPicker value={assignTenant} onChange={(tenant) => setAssignTenant(tenant ? tenant.id : null)} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("packages.package")}</span>
            <Select value={assignCode} onChange={(event) => setAssignCode(event.target.value)}>
              <option value="">{t("packages.choose")}</option>
              {overview.packages.map((item) => <option key={item.code} value={item.code}>{item.name}</option>)}
            </Select>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("packages.quantity")}</span>
            <input type="number" min={0} max={1000} value={assignQuantity} onChange={(event) => setAssignQuantity(event.target.value)} />
            <span className="field-help">{t("packages.quantityHelp")}</span>
          </label>
        </div>
        <div>
          <button type="button" className="button-primary" disabled={busy || !assignTenant || !assignCode || !/^\d{1,4}$/.test(assignQuantity) || Number(assignQuantity) > 1000}
            onClick={() => { if (assignTenant) void assign(assignTenant, assignCode, Number(assignQuantity)); }}>
            {t("packages.assign")}
          </button>
        </div>
        <DataTable
          density="compact"
          columns={[t("stats.tenant"), t("packages.package"), { key: "q", label: t("packages.quantity"), numeric: true },
            { key: "sum", label: t("packages.sum"), numeric: true }, ""]}
          emptyMessage={assignments === null ? t("packages.loading") : t("packages.assignEmpty")}
        >
          {(assignments ?? []).map((row) => (
            <tr key={`${row.tenant_id}-${row.package_code}`}>
              <td>{row.tenant_name}</td>
              <td>{row.package_name}</td>
              <td className="num num-end">{n(row.quantity)}</td>
              <td className="num num-end">{n(row.quantity * row.credits)}</td>
              <td>
                <button type="button" className="button-secondary" disabled={busy} onClick={() => void assign(row.tenant_id, row.package_code, 0)}>
                  {t("packages.remove")}
                </button>
              </td>
            </tr>
          ))}
        </DataTable>
        <p className="muted">{t("packages.summary", { sum: n(assignedSum), count: overview.requests_open })}</p>
      </section>
    </div>
  );

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
      </div>
      <Tabs
        activeId={tab}
        onChange={setTab}
        tabs={[
          { id: "overview", label: t("tabs.overview"), content: overviewTab },
          { id: "config", label: t("tabs.config"), content: configTab },
          { id: "billing", label: t("tabs.billing"), content: billingTab, count: overview.checks.consumptions.open || overview.checks.models.open ? 1 : null },
          { id: "packages", label: t("tabs.packages"), content: packagesTab, count: overview.requests_open || null },
          { id: "stats", label: t("tabs.stats"), content: statsTab },
          { id: "closeCheck", label: t("tabs.closeCheck"), content: <AdminCloseCheckRules /> },
        ]}
      />
    </div>
  );
}
