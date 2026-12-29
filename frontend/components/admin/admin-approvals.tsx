"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

export type AdminApproval = {
  id: string;
  code: string;
  group: string;
  status: "pending" | "approved" | "rejected" | "expired" | "executed" | "cancelled";
  method: string;
  path: string;
  requested_by: { id: string | null; name: string | null };
  requested_at: string;
  expires_at: string;
  decided_by: { id: string | null; name: string | null } | null;
  decided_via: "panel" | "cli" | null;
  decided_at: string | null;
  approved_until: string | null;
  executed_at: string | null;
  note: string | null;
  /** geheimnisfreie Zusammenfassung der Anfrage (Backend summarize) */
  summary?: { tenant?: string; admin?: string; fields?: Record<string, string | number | boolean | null> };
  second_owner: boolean;
  own: boolean;
};

const STATUS_VARIANT = {
  pending: "info", approved: "success", rejected: "danger", expired: "neutral", executed: "neutral", cancelled: "neutral",
} as const;
const API = "/api/admin/approvals";

/**
 * Plattform-Konsole › Freigaben (1.20, RBAC Phase 1 RB3, Vier-Augen): Anträge unumkehrbarer oder
 * abflussrelevanter Aktionen. Fremde offene Anträge freigeben (mit Passkey) oder ablehnen, eigene
 * zurückziehen. Die Aktion selbst löst die antragstellende Person nach der Freigabe erneut aus.
 */
export function AdminApprovals({ initial }: { initial: AdminApproval[] }) {
  const t = useTranslations("admin.approvals");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [items, setItems] = useState(initial);
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [busy, setBusy] = useState(false);
  const open = items.filter((item) => item.status === "pending" || (item.status === "approved" && item.own));
  const rows = filter === "open" ? open : items;
  const singleOwner = items.length > 0 && !items[0].second_owner;

  async function act(item: AdminApproval, verb: "approve" | "reject" | "cancel") {
    const action = t(`groups.${item.group}`);
    const name = item.requested_by.name ?? t("unknownAdmin");
    const message = verb === "approve" ? t("approveConfirm", { code: item.code, action, name })
      : verb === "reject" ? t("rejectConfirm", { code: item.code }) : t("cancelConfirm", { code: item.code });
    if (!(await confirm({ message, confirmLabel: t(verb), tone: verb === "approve" ? "default" : "danger" }))) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<AdminApproval>(`${API}/${item.id}/${verb}`, { method: "POST", body: JSON.stringify({}) });
      setItems((current) => current.map((row) => (row.id === updated.id ? updated : row)));
      showToast(t(verb === "approve" ? "approved" : verb === "reject" ? "rejected" : "cancelled"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function decision(item: AdminApproval) {
    if (item.status === "approved" && item.own && item.approved_until) return t("executeUntil", { at: formatDateTime(item.approved_until, locale) });
    if (item.status === "pending") return t("expiresAt", { at: formatDateTime(item.expires_at, locale) });
    if (!item.decided_at) return "";
    const who = item.decided_via === "cli" ? t("viaCli") : item.decided_by?.name ?? t("unknownAdmin");
    return `${who} · ${formatDateTime(item.decided_at, locale)}`;
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
        </div>
      </div>
      {singleOwner ? <StatusBanner tone="info" message={t("singleOwner")} /> : null}
      <FilterTabs
        ariaLabel={t("filterLabel")}
        value={filter}
        onChange={setFilter}
        options={[{ value: "open", label: t("filterOpen"), count: open.length }, { value: "all", label: t("filterAll") }]}
      />
      <DataTable
        density="compact"
        columns={[t("columns.code"), t("columns.action"), t("columns.requestedBy"), t("columns.requestedAt"), t("columns.status"), t("columns.decision"), ""]}
        emptyMessage={filter === "open" ? t("emptyOpen") : t("empty")}
      >
        {rows.map((item) => (
          <tr key={item.id}>
            <td className="num">{item.code}</td>
            <td>
              <div>{t(`groups.${item.group}`)}</div>
              <div className="muted admin-approval-path">{item.method} {item.path}</div>
              <ApprovalSummary summary={item.summary} />
            </td>
            <td>{item.own ? t("own") : item.requested_by.name ?? t("unknownAdmin")}</td>
            <td className="num">{formatDateTime(item.requested_at, locale)}</td>
            <td><Badge variant={STATUS_VARIANT[item.status]} dot>{t(`statuses.${item.status}`)}</Badge></td>
            <td>{decision(item)}</td>
            <td>
              <div className="admin-package-request-actions">
                {item.status === "pending" && !item.own && item.second_owner ? (
                  <button type="button" className="button-secondary" disabled={busy} onClick={() => void act(item, "approve")}>{t("approve")}</button>
                ) : null}
                {item.status === "pending" && !item.own ? (
                  <button type="button" className="button-danger" disabled={busy} onClick={() => void act(item, "reject")}>{t("reject")}</button>
                ) : null}
                {(item.status === "pending" || item.status === "approved") && item.own ? (
                  <button type="button" className="button-ghost" disabled={busy} onClick={() => void act(item, "cancel")}>{t("cancel")}</button>
                ) : null}
              </div>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}

/** Was genau freigegeben wird (Organisation, Zielkonto, Felder ohne Geheimnisse) - ohne das wäre die
 * zweite Bestätigung blind (Security-Review RB3). */
function ApprovalSummary({ summary }: { summary?: AdminApproval["summary"] }) {
  const t = useTranslations("admin.approvals");
  const entries = Object.entries(summary?.fields ?? {});
  if (!summary?.tenant && !summary?.admin && entries.length === 0) return null;
  return (
    <dl className="admin-approval-summary">
      {summary?.tenant ? <><dt>{t("summary.tenant")}</dt><dd>{summary.tenant}</dd></> : null}
      {summary?.admin ? <><dt>{t("summary.admin")}</dt><dd>{summary.admin}</dd></> : null}
      {entries.map(([key, value]) => (
        <div key={key} className="admin-approval-summary-row"><dt>{key}</dt><dd>{value === null ? "–" : String(value)}</dd></div>
      ))}
    </dl>
  );
}
