"use client";

import type { Route } from "next";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MetricHistory, type MetricDef } from "@/components/admin/metric-history";
import { useToast } from "@/contexts/toast-context";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { CHART_COLORS } from "@/lib/constants/chart-colors";
import { formatDate, formatFileSize, formatRappen } from "@/lib/utils/format";
import type { PlatformStorageHint, PlatformStorageOverview, PlatformStorageSettings, PlatformStorageTenants } from "@/types/api";

type Filter = "all" | "over80";
const PAGE_SIZE = 50;

/** Hinweis in der UI-Sprache (ohne Alarm, nur Text). */
export function hintMessage(t: (key: string, values?: Record<string, string | number>) => string, hint: PlatformStorageHint): string {
  switch (hint.code) {
    case "runway_short":
      return t("hints.runway_short", { days: hint.days, threshold: hint.threshold });
    case "oversold":
      return t("hints.oversold", { ratio: hint.ratio, factor: hint.factor });
    default:
      return t(`hints.${hint.code}`);
  }
}

/**
 * Adminportal › Speicher-Übersicht (1.11): verbraucht / Kapazität / verkauft, Reichweite aus der
 * täglichen Messung, Verlauf 12 Monate, Mandanten nach Anteil am Kontingent und die Werte für
 * Preis (externes S3) und Hinweise. Nur Anzeige und Hinweise - Speicher wird hier nicht bestellt.
 */
export function AdminStorageUsage({ initial, isOwner }: { initial: PlatformStorageOverview; isOwner: boolean }) {
  const t = useTranslations("admin.storageUsage");
  const locale = useLocale();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const filter: Filter = searchParams.get("filter") === "over80" ? "over80" : "all";
  const [offset, setOffset] = useState(0);
  const [overview, setOverview] = useState(initial);
  const [tenants, setTenants] = useState<PlatformStorageTenants | null>(null);
  const [tenantsFailed, setTenantsFailed] = useState(false);
  const size = (bytes: number | null | undefined) => (bytes === null || bytes === undefined ? "–" : formatFileSize(bytes, locale));
  const external = overview.mode === "external";

  useEffect(() => {
    const controller = new AbortController();
    setTenantsFailed(false);
    browserApiFetch<PlatformStorageTenants>(`/api/admin/storage/usage-tenants?filter=${filter}&offset=${offset}&limit=${PAGE_SIZE}`, { signal: controller.signal })
      .then(setTenants)
      .catch(() => { if (!controller.signal.aborted) setTenantsFailed(true); });
    return () => controller.abort();
  }, [filter, offset]);

  function setFilter(next: Filter) {
    const params = new URLSearchParams(searchParams.toString());
    if (next === "all") params.delete("filter");
    else params.set("filter", next);
    setOffset(0);
    const query = params.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }

  const defs: MetricDef[] = [
    { key: "used", label: t("seriesUsed"), kind: "line", color: CHART_COLORS.analyticsStorage, format: "bytes" },
    { key: "sold", label: t("seriesSold"), kind: "line", color: "var(--chart-2)", format: "bytes" },
    ...(external ? [] : [{ key: "capacity", label: t("seriesCapacity"), kind: "line" as const, color: "var(--warning)", format: "bytes" as const }]),
  ];
  const points = overview.history.map((point) => ({ bucket: point.month, values: point.values }));

  return (
    <div className="section-stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">
            {overview.measured_on ? t("description", { date: formatDate(overview.measured_on) }) : t("descriptionNoSample")}
          </p>
        </div>
      </div>

      {overview.hints.map((hint) => (
        <StatusBanner key={hint.code} tone={hint.code === "capacity_unknown" || hint.code === "price_missing" ? "info" : "warning"} message={hintMessage(t, hint)} />
      ))}

      <section className="admin-kpi-row" aria-label={t("kpiLabel")}>
        <StatTile label={t("kpiUsed")} value={size(overview.used_bytes)} hint={overview.database_bytes !== null ? t("kpiUsedHint", { size: size(overview.database_bytes) }) : undefined} />
        <StatTile
          label={t("kpiCapacity")}
          value={external ? t("capacityUsageBased") : overview.capacity_bytes !== null ? size(overview.capacity_bytes) : undefined}
          unavailable={!external && overview.capacity_bytes === null ? t("capacityNotConfigured") : undefined}
          hint={external ? t("capacityExternalHint") : overview.free_bytes !== null ? t("kpiFree", { size: size(overview.free_bytes) }) : undefined}
        />
        <StatTile
          label={t("kpiSold")}
          value={size(overview.sold_bytes)}
          hint={overview.oversell_ratio !== null ? t("kpiOversell", { ratio: overview.oversell_ratio }) : external && overview.sold_value_rp !== null ? t("kpiSoldValue", { amount: formatRappen(overview.sold_value_rp, locale) }) : undefined}
        />
        {external ? (
          <StatTile
            label={t("kpiCost")}
            value={overview.monthly_cost_rp !== null ? formatRappen(overview.monthly_cost_rp, locale) : undefined}
            unavailable={overview.monthly_cost_rp === null ? t("priceNotSet") : undefined}
            hint={t("kpiCostHint")}
          />
        ) : (
          <StatTile
            label={t("kpiRunway")}
            value={overview.runway_days !== null ? t("days", { count: overview.runway_days }) : undefined}
            unavailable={overview.runway_days === null ? t("runwayUnknown") : undefined}
            hint={overview.rate_bytes_per_month !== null ? t("kpiRate", { size: size(Math.abs(overview.rate_bytes_per_month)), sign: overview.rate_bytes_per_month < 0 ? "minus" : "plus" }) : undefined}
          />
        )}
      </section>

      <section className="card section-stack" aria-labelledby="admin-storage-usage-history">
        <h2 id="admin-storage-usage-history" className="section-title">{t("historyTitle")}</h2>
        <MetricHistory points={points} defs={defs} bucketLabel={t("month")} />
      </section>

      {Object.keys(overview.namespaces).length > 0 || overview.database_bytes !== null ? (
        <section className="card section-stack" aria-labelledby="admin-storage-usage-parts">
          <h2 id="admin-storage-usage-parts" className="section-title">{t("partsTitle")}</h2>
          <p className="muted">{t("partsDescription")}</p>
          <DataTable density="compact" columns={[t("partsColumnName"), { key: "size", label: t("partsColumnSize"), numeric: true }]}>
            {Object.entries(overview.namespaces).map(([namespace, bytes]) => (
              <tr key={namespace}>
                <td>{t("namespace", { name: namespace })}</td>
                <td className="num num-end">{size(bytes)}</td>
              </tr>
            ))}
            {overview.database_bytes !== null ? (
              <tr>
                <td>{t("database")}</td>
                <td className="num num-end">{size(overview.database_bytes)}</td>
              </tr>
            ) : null}
          </DataTable>
        </section>
      ) : null}

      <section className="card section-stack" aria-labelledby="admin-storage-usage-tenants">
        <h2 id="admin-storage-usage-tenants" className="section-title">{t("tenantsTitle")}</h2>
        <FilterTabs<Filter>
          options={[
            { value: "all", label: t("filterAll") },
            { value: "over80", label: t("filterOver80"), count: tenants?.over_80_count },
          ]}
          value={filter}
          onChange={setFilter}
        />
        {tenantsFailed ? <StatusBanner tone="error" message={t("tenantsLoadFailed")} /> : null}
        <DataTable density="compact"
          columns={[t("columnTenant"), t("columnQuota"), { key: "used", label: t("columnUsed"), numeric: true }, { key: "share", label: t("columnShare"), numeric: true }, { key: "trend", label: t("columnTrend"), numeric: true }]}
          emptyMessage={filter === "over80" ? t("emptyOver80") : t("empty")}
        >
          {(tenants?.items ?? []).map((row) => (
            <tr key={row.tenant_id}>
              <td>
                <Link href={`/admin/tenants/${row.tenant_id}/storage` as Route}>{row.name}</Link>
              </td>
              <td>{row.quota_bytes !== null ? size(row.quota_bytes) : t("noQuota")}</td>
              <td className="num num-end">{size(row.used_bytes)}</td>
              <td className="num num-end">{row.share !== null ? t("share", { value: Math.round(row.share * 100) }) : "–"}</td>
              <td className="num num-end">{row.trend_30d_bytes !== null ? t("trend", { size: size(Math.abs(row.trend_30d_bytes)), sign: row.trend_30d_bytes < 0 ? "minus" : "plus" }) : "–"}</td>
            </tr>
          ))}
        </DataTable>
        {tenants ? <Pagination offset={offset} limit={PAGE_SIZE} total={tenants.total} onOffsetChange={setOffset} /> : null}
      </section>

      <StorageUsageSettingsForm settings={overview.settings} external={external} canEdit={isOwner} onSaved={(next) => setOverview({ ...overview, settings: next })} />
    </div>
  );
}

function inRange(value: number, min: number, max: number): boolean {
  return Number.isFinite(value) && !(value < min) && !(value > max);
}

/** Preis in Rappen je TB ↔ Eingabe in CHF (Punkt oder Komma). */
export function parseChf(value: string): number | null {
  const trimmed = value.trim().replace(",", ".");
  if (!trimmed) return null;
  const number = Number(trimmed);
  return Number.isFinite(number) && number >= 0 ? Math.round(number * 100) : Number.NaN;
}

function StorageUsageSettingsForm({
  settings,
  external,
  canEdit,
  onSaved,
}: {
  settings: PlatformStorageSettings;
  external: boolean;
  canEdit: boolean;
  onSaved: (next: PlatformStorageSettings) => void;
}) {
  const t = useTranslations("admin.storageUsage");
  const toast = useToast();
  const [price, setPrice] = useState(settings.price_rp_per_tb_month !== null ? (settings.price_rp_per_tb_month / 100).toFixed(2) : "");
  const [factor, setFactor] = useState(String(settings.oversell_factor));
  const [days, setDays] = useState(String(settings.runway_warn_days));
  const [busy, setBusy] = useState(false);
  const priceRp = parseChf(price);
  const factorValue = Number(factor.replace(",", "."));
  const daysValue = Number(days);
  const valid = !Number.isNaN(priceRp) && inRange(factorValue, 0.5, 20) && Number.isInteger(daysValue) && inRange(daysValue, 7, 730);

  async function save() {
    setBusy(true);
    try {
      const next = await browserApiFetch<PlatformStorageSettings>("/api/admin/storage/usage-settings", {
        method: "PUT",
        body: JSON.stringify({ price_rp_per_tb_month: priceRp, oversell_factor: factorValue, runway_warn_days: daysValue }),
      });
      onSaved(next);
      toast(t("settingsSaved"), "success");
    } catch (error) {
      toast(error instanceof Error && error.message ? error.message : t("settingsFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card section-stack" aria-labelledby="admin-storage-usage-settings">
      <div>
        <h2 id="admin-storage-usage-settings" className="section-title">{t("settingsTitle")}</h2>
        <p className="muted">{t("settingsDescription")}</p>
      </div>
      <div className="grid admin-storage-usage-fields">
        <label className="field-stack">
          <span className="field-label">{t("priceLabel")}</span>
          <input inputMode="decimal" value={price} disabled={!canEdit} onChange={(event) => setPrice(event.target.value)} />
          <span className="field-help">{external ? t("priceHelpExternal") : t("priceHelpLocal")}</span>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("factorLabel")}</span>
          <input inputMode="decimal" value={factor} disabled={!canEdit} onChange={(event) => setFactor(event.target.value)} />
          <span className="field-help">{t("factorHelp")}</span>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("runwayLabel")}</span>
          <input inputMode="numeric" value={days} disabled={!canEdit} onChange={(event) => setDays(event.target.value)} />
          <span className="field-help">{t("runwayHelp")}</span>
        </label>
      </div>
      {canEdit ? (
        <div>
          <button type="button" className="button-primary" disabled={!valid || busy} onClick={() => void save()}>
            {t("settingsSave")}
          </button>
        </div>
      ) : (
        <p className="field-help">{t("settingsOwnerOnly")}</p>
      )}
    </section>
  );
}
