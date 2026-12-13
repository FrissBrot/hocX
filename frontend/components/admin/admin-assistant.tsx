"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MetricHistory, type MetricDef } from "@/components/admin/metric-history";
import { TenantPicker } from "@/components/admin/tenant-picker";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, type AdminAssistantOverview, type AssistantStage } from "@/lib/assistant/api";
import { CHART_COLORS } from "@/lib/constants/chart-colors";
import { formatInteger } from "@/lib/utils/format";

const STAGES = ["R", "S"] as const;
const AVAILABILITY = ["none", "pilot", "all"] as const;
const OUTCOMES = ["answered", "no_source", "refused", "greeting", "data_later", "error"] as const;

/**
 * Plattform-Konsole › Betrieb › Assistent (1.16): Übersicht, Konfiguration (dreistufige
 * Freigabe, Notschalter, Grenzen, Modelltabelle), Statistiken. Nur Zahlen, Kosten und
 * Fehlercodes - nie Fragen oder Antworten. Anbieter, Endpunkt und Schlüssel nur zur Ansicht.
 */
export function AdminAssistant({ initialOverview }: { initialOverview: AdminAssistantOverview }) {
  const t = useTranslations("admin.assistant");
  const locale = useLocale();
  const showToast = useToast();
  const [overview, setOverview] = useState(initialOverview);
  const [availability, setAvailability] = useState(initialOverview.availability);
  const [paused, setPaused] = useState(initialOverview.paused);
  const [userPerMinute, setUserPerMinute] = useState(initialOverview.user_per_minute);
  const [maxChars, setMaxChars] = useState(initialOverview.max_question_chars);
  const [models, setModels] = useState(initialOverview.models);
  const [busy, setBusy] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; code: string | null; duration_ms: number } | null>(null);
  const n = (value: number) => formatInteger(value, locale);
  const m = overview.metrics;

  const statusKey = !overview.provider.configured ? "notConfigured" : overview.paused ? "paused" : overview.availability === "none" ? "off" : "ok";

  function updateStage(stage: (typeof STAGES)[number], patch: Partial<AssistantStage>) {
    setModels((current) => ({ ...current, [stage]: { ...current[stage], ...patch } }));
  }

  async function save() {
    setBusy(true);
    try {
      const next = await browserApiFetch<AdminAssistantOverview>(ASSISTANT_API.admin, {
        method: "PUT",
        body: JSON.stringify({ availability, paused, user_per_minute: userPerMinute, max_question_chars: maxChars, models }),
      });
      setOverview(next);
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
      <section className="admin-kpi-row" aria-label={t("kpi.label")}>
        <StatTile label={t("kpi.status")} value={t(`status.${statusKey}`)} status={statusKey === "ok" ? "ok" : statusKey === "paused" ? "warning" : "unknown"} />
        <StatTile label={t("kpi.tenantsEnabled")} value={n(m.tenants_enabled)} />
        <StatTile label={t("kpi.questionsToday")} value={n(m.questions_today)} />
        <StatTile label={t("kpi.questionsMonth")} value={n(m.questions_month)} />
        <StatTile label={t("kpi.creditsMonth")} value={n(m.credits_month)} />
        <StatTile label={t("kpi.p95")} value={t("kpi.ms", { value: m.p95_ms_24h })} />
        <StatTile label={t("kpi.errors")} value={n(m.errors_24h)} status={m.errors_24h > 0 ? "warning" : undefined} />
      </section>
      <section className="card section-stack" aria-labelledby="admin-assistant-daily">
        <h2 id="admin-assistant-daily" className="section-title">{t("stats.daily")}</h2>
        <MetricHistory points={points} defs={defs} bucketLabel={t("stats.day")} />
      </section>
    </div>
  );

  const configTab = (
    <div className="section-stack">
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
        <h2 id="admin-assistant-config" className="section-title">{t("tabs.config")}</h2>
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

        <DataToolbar title={t("config.models")} description={t("config.modelsHelp")} />
        <DataTable
          density="compact"
          columns={[t("config.stage"), t("config.model"), t("config.fallback"), { key: "max", label: t("config.maxTokens"), numeric: true },
            { key: "in", label: t("config.weightIn"), numeric: true }, { key: "out", label: t("config.weightOut"), numeric: true }]}
        >
          {STAGES.map((stage) => (
            <tr key={stage}>
              <td>{t(`config.stages.${stage}`)}</td>
              <td><input aria-label={`${t(`config.stages.${stage}`)} · ${t("config.model")}`} value={models[stage].model} onChange={(event) => updateStage(stage, { model: event.target.value })} /></td>
              <td><input aria-label={`${t(`config.stages.${stage}`)} · ${t("config.fallback")}`} value={models[stage].fallback ?? ""} onChange={(event) => updateStage(stage, { fallback: event.target.value || null })} /></td>
              <td className="num num-end"><input type="number" min={50} max={4000} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.maxTokens")}`} value={models[stage].max_tokens} onChange={(event) => updateStage(stage, { max_tokens: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={100} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.weightIn")}`} value={models[stage].weight_in} onChange={(event) => updateStage(stage, { weight_in: Number(event.target.value) })} /></td>
              <td className="num num-end"><input type="number" min={0} max={100} step={0.01} aria-label={`${t(`config.stages.${stage}`)} · ${t("config.weightOut")}`} value={models[stage].weight_out} onChange={(event) => updateStage(stage, { weight_out: Number(event.target.value) })} /></td>
            </tr>
          ))}
        </DataTable>
        <div>
          <button type="button" className="button-primary" disabled={busy} onClick={() => void save()}>{t("config.save")}</button>
        </div>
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

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
      </div>
      <Tabs
        tabs={[
          { id: "overview", label: t("tabs.overview"), content: overviewTab },
          { id: "config", label: t("tabs.config"), content: configTab },
          { id: "stats", label: t("tabs.stats"), content: statsTab },
        ]}
      />
    </div>
  );
}
