"use client";

import Link from "next/link";
import type { Route } from "next";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { useServerTable, type ServerTableConfig } from "@/lib/admin/use-server-table";
import { formatDateTime } from "@/lib/utils/format";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { AdminDomainDetail, AdminDomainPage, AdminDomainSummary, TenantDomainPurpose } from "@/types/api";

type Props = {
  initialPage: AdminDomainPage;
  /** «Jetzt prüfen» und Löschen nur für Owner (Backend: require_admin_write) */
  canWrite?: boolean;
};

// Zertifikat läuft bald ab: gleiche Schwelle wie der Systemcheck «domain_certs»
const CERT_WARNING_DAYS = 14;
const DAY_MS = 24 * 60 * 60 * 1000;

function certState(domain: AdminDomainSummary, now: number): { variant: "success" | "warning" | "danger"; days: number } | null {
  if (!domain.cert_expires_at) return null;
  const days = Math.floor((new Date(domain.cert_expires_at).getTime() - now) / DAY_MS);
  return { variant: days < 0 ? "danger" : days < CERT_WARNING_DAYS ? "warning" : "success", days };
}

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

export function AdminDomainOverview({ initialPage, canWrite = false }: Props) {
  const t = useTranslations("admin.domains");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const table = useServerTable<DomainFilters, AdminDomainPage>(DOMAIN_TABLE, initialPage);
  const page = table.data ?? initialPage;
  const counts = page.counts;
  const filtered = Boolean(table.filters.q.trim() || table.filters.purpose || table.filters.state);
  const [detail, setDetail] = useState<AdminDomainDetail | null>(null);
  const [checking, setChecking] = useState<string | null>(null);
  const [now] = useState(() => Date.now());

  async function openDetail(domain: AdminDomainSummary) {
    try {
      setDetail(await browserApiFetch<AdminDomainDetail>(`/api/admin/domains/${encodeURIComponent(domain.id)}`));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("detail.loadFailed"), "error");
    }
  }

  // Eine Domain sofort prüfen (DNS + TLS-Handshake im Backend, gedrosselt)
  async function checkNow(domain: AdminDomainSummary) {
    setChecking(domain.id);
    try {
      const result = await browserApiFetch<AdminDomainDetail>(`/api/admin/domains/${encodeURIComponent(domain.id)}/check`, { method: "POST" });
      setDetail(result);
      table.reload();
      showToast(t("check.done", { domain: domain.domain }), result.check_code === "ok" ? "success" : "info");
    } catch (error) {
      showToast(apiErrorCode(error) === "rate_limited" ? t("check.rateLimited") : error instanceof Error ? error.message : t("check.failed"), "error");
    } finally {
      setChecking(null);
    }
  }

  // Alle Domains: stösst den Prüf-Job an, das Ergebnis erscheint nach dessen Lauf
  async function checkAll() {
    const ok = await confirm({ title: t("check.allTitle"), message: t("check.allConfirm"), confirmLabel: t("check.all") });
    if (!ok) return;
    try {
      const result = await browserApiFetch<{ requested: boolean }>("/api/admin/domains/check", { method: "POST" });
      showToast(result.requested ? t("check.allRequested") : t("check.allPending"), "success");
    } catch (error) {
      showToast(apiErrorCode(error) === "rate_limited" ? t("check.rateLimited") : error instanceof Error ? error.message : t("check.failed"), "error");
    }
  }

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
        actions={canWrite ? (
          <button type="button" className="button-secondary" onClick={() => void checkAll()}>
            {t("check.all")}
          </button>
        ) : undefined}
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

      <DataTable density="compact"
        columns={[t("domain"), t("tenant"), t("purpose"), t("status"), t("certificate"), t("lastChecked"), t("actions")]}
        emptyMessage={table.loading ? t("loading") : filtered ? t("noDomainsForFilter") : t("noDomainsFound")}
      >
        {page.items.map((d) => {
          const state = STATE_BADGE[stateOf(d)];
          return (
            <tr key={d.id}>
              <td className="domain-row-domain">
                {/* Details (Zertifikat, DNS-Ziel, Fehlercode) im Dialog */}
                <button type="button" className="table-row-link" onClick={() => void openDetail(d)}>{d.domain}</button>
              </td>
              <td><Link href={`/admin/tenants/${d.tenant_id}/domains` as Route}>{d.tenant_name}</Link></td>
              <td>{t(PURPOSE_KEY[d.purpose] ?? "purposeApp")}</td>
              <td>
                <Badge variant={state.variant} dot>{t(state.key)}</Badge>
              </td>
              <td>
                <CertCell domain={d} now={now} />
              </td>
              <td className="muted">
                {d.last_checked_at ? formatDateTime(d.last_checked_at, locale) : "—"}
                {d.check_code && d.check_code !== "ok" ? <div className="admin-cell-sub">{t(`checkCode.${d.check_code}`)}</div> : null}
              </td>
              <td>
                <ActionMenu
                  items={[
                    { label: t("detail.open"), onClick: () => void openDetail(d) },
                    ...(canWrite
                      ? [
                          { label: checking === d.id ? t("check.running") : t("check.now"), onClick: () => void checkNow(d) },
                          { label: t("delete"), onClick: () => deleteDomain(d), danger: true },
                        ]
                      : []),
                  ]}
                />
              </td>
            </tr>
          );
        })}
      </DataTable>

      <Pagination offset={table.offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={table.setOffset} />

      <Modal open={detail !== null} onClose={() => setDetail(null)} title={detail?.domain ?? t("detail.title")} description={detail?.tenant_name}>
        {detail ? (
          <div className="grid">
            <dl className="admin-domain-detail">
              <dt>{t("status")}</dt>
              <dd><Badge variant={STATE_BADGE[stateOf(detail)].variant} dot>{t(STATE_BADGE[stateOf(detail)].key)}</Badge></dd>
              <dt>{t("detail.result")}</dt>
              <dd>{detail.check_code ? t(`checkCode.${detail.check_code}`) : t("detail.notChecked")}</dd>
              <dt>{t("certificate")}</dt>
              <dd><CertCell domain={detail} now={now} /></dd>
              <dt>{t("detail.expectedHost")}</dt>
              <dd>{detail.expected_host ?? "—"}</dd>
              <dt>{t("detail.expectedIps")}</dt>
              <dd className="admin-domain-ips">{detail.expected_ips.length ? detail.expected_ips.join(", ") : "—"}</dd>
              <dt>{t("detail.foundIps")}</dt>
              <dd className="admin-domain-ips">{detail.found_ips.length ? detail.found_ips.join(", ") : "—"}</dd>
              <dt>{t("lastChecked")}</dt>
              <dd>{detail.detail_checked_at ?? detail.last_checked_at ? formatDateTime((detail.detail_checked_at ?? detail.last_checked_at) as string, locale) : "—"}</dd>
              <dt>{t("detail.verifiedAt")}</dt>
              <dd>{detail.verified_at ? formatDateTime(detail.verified_at, locale) : "—"}</dd>
            </dl>
            <p className="muted">{t("detail.hint")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setDetail(null)}>{t("detail.close")}</button>
              {canWrite ? (
                <button type="button" className="button-primary" disabled={checking === detail.id} onClick={() => void checkNow(detail)}>
                  {checking === detail.id ? t("check.running") : t("check.now")}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}

function CertCell({ domain, now }: { domain: AdminDomainSummary; now: number }) {
  const t = useTranslations("admin.domains");
  const locale = useLocale();
  const state = certState(domain, now);
  if (!state || !domain.cert_expires_at) return <span className="muted">—</span>;
  return (
    <>
      <Badge variant={state.variant} dot>
        {state.days < 0 ? t("cert.expired") : t("cert.daysLeft", { count: state.days })}
      </Badge>
      <div className="muted admin-cell-sub">{t("cert.until", { date: formatDateTime(domain.cert_expires_at, locale) })}</div>
    </>
  );
}
