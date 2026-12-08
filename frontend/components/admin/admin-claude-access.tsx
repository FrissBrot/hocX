"use client";

import Link from "next/link";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MetricHistory, type MetricDef } from "@/components/admin/metric-history";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { setAdminClaudeAccessEnabled } from "@/lib/claude-access/api";
import { CLAUDE_FEATURE_CODE } from "@/lib/claude-access/paths";
import type { AdminClaudeAccessOverview } from "@/lib/claude-access/types";
import type { AdminPlan } from "@/types/api";
import { CHART_COLORS } from "@/lib/constants/chart-colors";
import { formatInteger } from "@/lib/utils/format";

/**
 * Plattform-Admin › Claude-Zugriff: Kennzahlen (Vereine mit Freigabe, aktive Verbindungen, Abrufe,
 * Ablehnungen, Limitüberschreitungen), in welchen Plänen das Feature enthalten ist, und der globale
 * Notschalter. Keine Inhalte, keine Objekt-IDs, keine Personen (Plan Abschnitt 6).
 */
export function AdminClaudeAccess({ initialOverview, plans }: { initialOverview: AdminClaudeAccessOverview; plans: AdminPlan[] }) {
  const t = useTranslations("admin.claudeAccess");
  // Name des Features: eine Quelle für Abo, Plattform-Admin und Vereinseinstellungen
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [overview, setOverview] = useState(initialOverview);
  const [busy, setBusy] = useState(false);

  async function toggle() {
    const next = !overview.enabled;
    const ok = await confirm({
      title: next ? t("switch.enableTitle") : t("switch.disableTitle"),
      message: next ? t("switch.enableMessage") : t("switch.disableMessage"),
      tone: next ? "default" : "danger",
      confirmLabel: next ? t("switch.enable") : t("switch.disable"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      setOverview(await setAdminClaudeAccessEnabled(next));
      showToast(next ? t("switch.enabled") : t("switch.disabled"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("switch.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const n = (value: number) => formatInteger(value, locale);
  const m = overview.metrics;
  const defs: MetricDef[] = [
    { key: "calls", label: t("daily.calls"), kind: "bar", color: CHART_COLORS.analyticsTenants, format: "count" },
    { key: "denied", label: t("daily.denied"), kind: "line", color: CHART_COLORS.analyticsErrors, format: "count" },
    { key: "limited", label: t("daily.limited"), kind: "line", color: CHART_COLORS.analyticsLoad, format: "count" },
  ];
  const points = overview.daily.map((day) => ({ bucket: day.day, values: { calls: day.calls, denied: day.denied, limited: day.limited } }));

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{tCommon("features.claude_access")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
        <button
          type="button"
          className={overview.enabled ? "button-danger" : "button-primary"}
          disabled={busy || (!overview.enabled && !overview.connector_configured)}
          onClick={() => void toggle()}
        >
          {overview.enabled ? t("switch.disable") : t("switch.enable")}
        </button>
      </div>
      {overview.enabled ? null : <StatusBanner tone="warning" message={t("switch.offBanner")} />}
      {overview.connector_configured ? null : <StatusBanner tone="error" message={t("notConfigured")} />}

      <section className="admin-kpi-row" aria-label={t("kpis.title")}>
        <StatTile label={t("kpis.tenants")} value={n(m.tenants_enabled)} hint={t("kpis.withFeature", { count: m.tenants_with_feature, formatted: n(m.tenants_with_feature) })} />
        <StatTile label={t("kpis.connections")} value={n(m.active_connections)} hint={t("kpis.pending", { count: m.pending_connections, formatted: n(m.pending_connections) })} />
        <StatTile label={t("kpis.calls24h")} value={n(m.calls_24h)} hint={t("kpis.calls30d", { count: m.calls_30d, formatted: n(m.calls_30d) })} />
        <StatTile label={t("kpis.denied24h")} value={n(m.denied_24h)} status={m.denied_24h > 0 ? "warning" : undefined} />
        <StatTile label={t("kpis.limited24h")} value={n(m.limited_24h)} status={m.limited_24h > 0 ? "warning" : undefined} />
        <StatTile label={t("kpis.errors24h")} value={n(m.errors_24h)} status={m.errors_24h > 0 ? "warning" : undefined} />
        <StatTile label={t("kpis.tokenReuse30d")} value={n(m.token_reuse_30d)} status={m.token_reuse_30d > 0 ? "critical" : undefined} />
      </section>

      <section className="card section-stack" aria-labelledby="admin-claude-daily-title">
        <h2 id="admin-claude-daily-title" className="section-title">{t("daily.title")}</h2>
        <MetricHistory points={points} defs={defs} bucketLabel={t("daily.bucket")} />
      </section>

      <DataToolbar
        title={t("plans.title")}
        description={t("plans.description")}
        actions={
          <Link className="button-secondary" href="/admin/plans">
            {t("plans.edit")}
          </Link>
        }
      />
      <DataTable density="compact" columns={[t("plans.columns.plan"), tCommon("features.claude_access"), { key: "tenants", label: t("plans.columns.tenants"), numeric: true }]} emptyMessage={t("plans.empty")}>
        {plans.map((plan) => {
          const included = plan.feature_codes.includes(CLAUDE_FEATURE_CODE);
          return (
            <tr key={plan.code}>
              <td>{plan.name}</td>
              <td>
                <Badge variant={included ? "success" : "neutral"} dot>
                  {included ? t("plans.included") : t("plans.notIncluded")}
                </Badge>
              </td>
              <td className="num num-end">{n(plan.tenant_count)}</td>
            </tr>
          );
        })}
      </DataTable>

      <p className="muted">
        {t.rich("systemHint", { link: (chunks) => <Link href="/admin/system">{chunks}</Link> })}
      </p>
    </div>
  );
}
