"use client";

import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { useServerTable, type ServerTableConfig } from "@/lib/admin/use-server-table";
import { formatDateTime } from "@/lib/utils/format";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { AdminDomainPage, AdminDomainSummary, TenantDomainPurpose } from "@/types/api";

type Props = {
  initialPage: AdminDomainPage;
};

const PAGE_SIZE = 50;
const PURPOSES: TenantDomainPurpose[] = ["app", "abgabebox", "verify"];
const STATES = ["active", "pending", "unreachable"] as const;
type DomainState = (typeof STATES)[number];

type DomainFilters = { q: string; purpose: string; state: string };

// Zweck und Zustand stehen als Codes in der URL (teilbar, Sprung aus der Übersicht); der Suchbegriff
// bleibt im Zustand der Seite.
export const DOMAIN_TABLE: ServerTableConfig<DomainFilters> = {
  path: "/api/admin/domains",
  pageSize: PAGE_SIZE,
  defaults: { q: "", purpose: "", state: "" },
  textKey: "q",
  syncTextToUrl: false,
  validate: {
    purpose: (value) => (PURPOSES as string[]).includes(value),
    state: (value) => (STATES as readonly string[]).includes(value),
  },
};

const PURPOSE_KEY: Record<TenantDomainPurpose, "purposeApp" | "purposeAbgabebox" | "purposeVerify"> = {
  app: "purposeApp",
  abgabebox: "purposeAbgabebox",
  verify: "purposeVerify",
};

function stateOf(domain: AdminDomainSummary): DomainState {
  if (domain.status === "pending") return "pending";
  return domain.is_healthy ? "active" : "unreachable";
}

const STATE_BADGE: Record<DomainState, { variant: "success" | "neutral" | "danger"; key: "statusActive" | "statusPending" | "statusUnreachable" }> = {
  active: { variant: "success", key: "statusActive" },
  pending: { variant: "neutral", key: "statusPending" },
  unreachable: { variant: "danger", key: "statusUnreachable" },
};

export function AdminDomainOverview({ initialPage }: Props) {
  const t = useTranslations("admin.domains");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const table = useServerTable<DomainFilters, AdminDomainPage>(DOMAIN_TABLE, initialPage);
  const page = table.data ?? initialPage;
  const counts = page.counts;
  const filtered = Boolean(table.filters.q.trim() || table.filters.purpose || table.filters.state);

  async function deleteDomain(domain: AdminDomainSummary) {
    const confirmed = await confirm({
      title: t("deleteConfirmTitle", { domain: domain.domain }),
      message: t("deleteConfirmMessage", { tenant: domain.tenant_name }),
      tone: "danger",
      confirmLabel: t("delete")
    });
    if (!confirmed) return;
    try {
      await browserApiFetch(`/api/admin/domains/${domain.id}`, { method: "DELETE" });
      // Die letzte Zeile einer Seite gelöscht: eine Seite zurück, sonst stünde die Ansicht hinter dem Ende.
      if (page.items.length === 1 && table.offset > 0) {
        table.setOffset(table.offset - PAGE_SIZE);
      } else {
        table.reload();
      }
      showToast(t("deleted"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("deleteFailed"), "error");
    }
  }

  return (
    <div className="grid">
      <DataToolbar
        title={t("title")}
        description={t("description")}
      />

      {counts ? (
        <section className="admin-kpi-row" aria-label={t("kpis.title")}>
          <StatTile label={t("kpis.total")} value={counts.total} />
          <StatTile label={t("statusActive")} value={counts.active} />
          <StatTile label={t("statusPending")} value={counts.pending} hint={counts.pending > 0 ? t("kpis.pendingHint") : undefined} />
          <StatTile label={t("statusUnreachable")} value={counts.unreachable} hint={counts.unreachable > 0 ? t("kpis.unreachableHint") : undefined} />
        </section>
      ) : null}

      <article className="card admin-filter-grid">
        <label className="field-stack">
          <span className="field-label">{t("search")}</span>
          <SearchInput value={table.filters.q} onChange={(value) => table.setFilter("q", value)} placeholder={t("searchPlaceholder")} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("purpose")}</span>
          <Select value={table.filters.purpose} onChange={(event) => table.setFilter("purpose", event.target.value)}>
            <option value="">{t("filterAll")}</option>
            {PURPOSES.map((purpose) => (
              <option key={purpose} value={purpose}>{t(PURPOSE_KEY[purpose])}</option>
            ))}
          </Select>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("status")}</span>
          <Select value={table.filters.state} onChange={(event) => table.setFilter("state", event.target.value)}>
            <option value="">{t("filterAll")}</option>
            {STATES.map((state) => (
              <option key={state} value={state}>{t(STATE_BADGE[state].key)}</option>
            ))}
          </Select>
        </label>
      </article>
      {table.failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}

      <DataTable
        columns={[t("domain"), t("tenant"), t("purpose"), t("status"), t("lastChecked"), t("actions")]}
        emptyMessage={table.loading ? t("loading") : filtered ? t("noDomainsForFilter") : t("noDomainsFound")}
      >
        {page.items.map((d) => {
          const state = STATE_BADGE[stateOf(d)];
          return (
            <tr key={d.id}>
              <td className="domain-row-domain">{d.domain}</td>
              <td><Link href={`/admin/tenants/${d.tenant_id}/domains` as Route}>{d.tenant_name}</Link></td>
              <td>{t(PURPOSE_KEY[d.purpose] ?? "purposeApp")}</td>
              <td>
                <Badge variant={state.variant} dot>{t(state.key)}</Badge>
              </td>
              <td className="muted">
                {d.last_checked_at ? formatDateTime(d.last_checked_at, locale) : "—"}
              </td>
              <td>
                <ActionMenu items={[{ label: t("delete"), onClick: () => deleteDomain(d), danger: true }]} />
              </td>
            </tr>
          );
        })}
      </DataTable>

      <Pagination offset={table.offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={table.setOffset} />
    </div>
  );
}
