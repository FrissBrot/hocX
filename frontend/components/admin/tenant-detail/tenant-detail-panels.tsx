"use client";

// Inhalte der Tabs auf /admin/tenants/[id] (Admin-Redesign §5.2). Stammdaten/Abo/Benutzer/Speicher/
// Aufräumen kommen unverändert aus dem bisherigen Einstellungs-Modal (eingebetteter Modus), der Rest
// sind kleine, auf den Mandanten gefilterte Listen.

import Link from "next/link";
import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminTenantSettingsModal, SettingsTab } from "@/components/admin/admin-tenant-settings-modal";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { describeAuditAction } from "@/lib/audit-labels";
import { formatDate, formatDateTime, formatRappen } from "@/lib/utils/format";
import { AdminDomainPage, AdminTenantSummary, AuditLogPage, SystemErrorLogPage, TenantChargePage } from "@/types/api";

const PAGE_SIZE = 25;

/** Ein Tab des bisherigen Einstellungs-Modals, eingebettet in die Seite. */
export function TenantSettingsPanel({ tenant, tab, readOnly }: { tenant: AdminTenantSummary; tab: SettingsTab; readOnly: boolean }) {
  const router = useRouter();
  const [current, setCurrent] = useState(tenant);
  useEffect(() => setCurrent(tenant), [tenant]);
  return (
    <AdminTenantSettingsModal
      open
      onClose={() => undefined}
      tenant={current}
      embeddedTab={tab}
      readOnly={readOnly}
      onSaved={(updated) => {
        setCurrent(updated);
        // Kopfbereich (Name, Plan, Status) neu vom Server holen
        router.refresh();
      }}
    />
  );
}

/** Seitenweise Liste mit Nachladen über die Admin-API; `path` enthält schon den Mandantenfilter. */
function usePagedList<T extends { total: number }>(path: string, initialPage: T) {
  const showToast = useToast();
  const t = useTranslations("adminTenantDetail");
  const [page, setPage] = useState(initialPage);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  // Die Server-Seite liefert nur die erste Seite des ungefilterten Pfads; ein Filter (anderer Pfad)
  // lädt auch Offset 0 nach.
  const initialPath = useRef(path);
  // Meldung über eine Ref: Übersetzer und Toast sollen keinen erneuten Abruf auslösen.
  const notify = useRef<(message: string | null) => void>(() => undefined);
  notify.current = (message) => showToast(message ?? t("loadFailed"), "error");
  useEffect(() => {
    if (offset === 0 && path === initialPath.current) {
      setPage(initialPage);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const separator = path.includes("?") ? "&" : "?";
    browserApiFetch<T>(`${path}${separator}limit=${PAGE_SIZE}&offset=${offset}`)
      .then((result) => {
        if (!cancelled) setPage(result);
      })
      .catch((error: unknown) => notify.current(error instanceof Error ? error.message : null))
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [offset, path, initialPage]);
  return { page, offset, setOffset, loading };
}

export function TenantDomainsPanel({ tenantId, initialPage }: { tenantId: string; initialPage: AdminDomainPage }) {
  const t = useTranslations("adminTenantDetail.domains");
  const tDomains = useTranslations("admin.domains");
  const locale = useLocale();
  const { page, offset, setOffset, loading } = usePagedList(`/api/admin/domains?tenant_id=${tenantId}`, initialPage);
  return (
    <section className="panel admin-tenant-detail-panel">
      <div className="admin-tenant-detail-section-head">
        <div>
          <h2>{t("title")}</h2>
          <p className="muted">{t("description")}</p>
        </div>
        <Link href={"/admin/domains" as Route}>{t("allDomains")}</Link>
      </div>
      <DataTable density="compact"
        columns={[tDomains("domain"), tDomains("purpose"), tDomains("status"), { key: "lastChecked", label: tDomains("lastChecked"), numeric: true }]}
        emptyMessage={loading ? tDomains("loading") : t("empty")}
      >
        {page.items.map((domain) => (
          <tr key={domain.id}>
            <td className="domain-row-domain">{domain.domain}</td>
            <td>{domain.purpose === "app" ? tDomains("purposeApp") : domain.purpose === "verify" ? tDomains("purposeVerify") : tDomains("purposeAbgabebox")}</td>
            <td>
              {domain.status === "pending" ? (
                <Badge variant="neutral" dot>{tDomains("statusPending")}</Badge>
              ) : domain.is_healthy ? (
                <Badge variant="success" dot>{tDomains("statusActive")}</Badge>
              ) : (
                <Badge variant="danger" dot>{tDomains("statusUnreachable")}</Badge>
              )}
            </td>
            <td className="muted num">{domain.last_checked_at ? formatDateTime(domain.last_checked_at, locale) : "—"}</td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
    </section>
  );
}

export function TenantActivityPanel({ tenantId, initialPage }: { tenantId: string; initialPage: AuditLogPage }) {
  const t = useTranslations("adminTenantDetail.activity");
  const tActions = useTranslations("common.auditActions");
  const locale = useLocale();
  const [outcome, setOutcome] = useState<"all" | "failure">("all");
  const { page, offset, setOffset, loading } = usePagedList(
    `/api/admin/audit-log?tenant_id=${tenantId}${outcome === "failure" ? "&outcome=failure" : ""}`,
    initialPage,
  );
  return (
    <section className="panel admin-tenant-detail-panel">
      <div className="admin-tenant-detail-section-head">
        <div>
          <h2>{t("title")}</h2>
          <p className="muted">{t("description")}</p>
        </div>
        <FilterTabs<"all" | "failure">
          options={[
            { value: "all", label: t("filterAll") },
            { value: "failure", label: t("filterFailures") },
          ]}
          value={outcome}
          onChange={(value) => {
            setOutcome(value);
            setOffset(0);
          }}
        />
      </div>
      <DataTable density="compact" columns={[{ key: "time", label: t("time"), numeric: true }, t("action"), t("outcome"), t("actor")]} emptyMessage={loading ? t("loading") : outcome === "failure" ? t("emptyFailures") : t("empty")}>
        {page.items.map((entry) => (
          <tr key={entry.id}>
            <td className="muted num">{formatDateTime(entry.created_at, locale)}</td>
            <td>{describeAuditAction(entry.action, tActions)}</td>
            <td>
              <Badge variant={entry.outcome === "success" ? "success" : "danger"} dot>
                {entry.outcome === "success" ? t("success") : t("failure")}
              </Badge>
            </td>
            <td>{entry.actor_name ?? entry.actor_email ?? <span className="muted">—</span>}</td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
    </section>
  );
}

export function TenantErrorsPanel({ tenantId, initialPage }: { tenantId: string; initialPage: SystemErrorLogPage }) {
  const t = useTranslations("adminTenantDetail.technical");
  const locale = useLocale();
  const { page, offset, setOffset, loading } = usePagedList(`/api/admin/error-logs?tenant_id=${tenantId}`, initialPage);
  return (
    <section className="panel admin-tenant-detail-panel">
      <div className="admin-tenant-detail-section-head">
        <div>
          <h2>{t("errorsTitle")}</h2>
          <p className="muted">{t("errorsDescription")}</p>
        </div>
        <Link href={"/admin/error-logs" as Route}>{t("allErrors")}</Link>
      </div>
      <DataTable density="compact" columns={[{ key: "time", label: t("time"), numeric: true }, t("type"), t("request"), { key: "status", label: t("status"), numeric: true }]} emptyMessage={loading ? t("loading") : t("errorsEmpty")}>
        {page.items.map((entry) => (
          <tr key={entry.id}>
            <td className="muted num">{formatDateTime(entry.created_at, locale)}</td>
            <td>
              <strong>{entry.error_type}</strong>
              <div className="muted admin-cell-sub">{entry.error_message}</div>
            </td>
            <td className="muted">{entry.request_method && entry.request_path ? `${entry.request_method} ${entry.request_path}` : "—"}</td>
            <td className="admin-cell-number num">{entry.status_code ?? "—"}</td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
    </section>
  );
}

export function TenantChargesPanel({ tenantId, initialPage }: { tenantId: string; initialPage: TenantChargePage }) {
  const t = useTranslations("adminTenantDetail.charges");
  const locale = useLocale();
  const { page, offset, setOffset, loading } = usePagedList(`/api/admin/cashflow/charges?tenant_id=${tenantId}`, initialPage);
  return (
    <section className="panel admin-tenant-detail-panel">
      <div className="admin-tenant-detail-section-head">
        <div>
          <h2>{t("title")}</h2>
          <p className="muted">{t("description")}</p>
        </div>
        <Link href={"/admin/cashflow" as Route}>{t("allCharges")}</Link>
      </div>
      <DataTable density="compact" columns={[t("period"), { key: "amount", label: t("amount"), numeric: true }, t("status"), { key: "due", label: t("due"), numeric: true }]} emptyMessage={loading ? t("loading") : t("empty")}>
        {page.items.map((charge) => (
          <tr key={charge.id}>
            <td>
              {formatDate(charge.period_start)} – {formatDate(charge.period_end)}
            </td>
            <td className="num admin-cell-number">{formatRappen(charge.amount_rp, locale)}</td>
            <td>
              {charge.is_overdue ? (
                <Badge variant="danger" dot>{t("overdue")}</Badge>
              ) : (
                <Badge variant={charge.status === "paid" ? "success" : charge.status === "waived" ? "neutral" : "warning"} dot>
                  {t(`status_${charge.status}`)}
                </Badge>
              )}
            </td>
            <td className="muted num">{formatDate(charge.due_on)}</td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
    </section>
  );
}
