"use client";

import Link from "next/link";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatInteger } from "@/lib/utils/format";

export type AdminPackageRequest = {
  id: string;
  kind: "assistant" | "storage";
  package_code: string;
  package_name: string;
  quantity: number;
  status: "open" | "booked" | "rejected" | "withdrawn";
  requested_at: string;
  decided_at: string | null;
  tenant_id: string;
  tenant_name: string;
  current_quantity: number;
};

export type AdminPackageRequestList = { items: AdminPackageRequest[]; open: number };

const STATUS_VARIANT = { open: "info", booked: "success", rejected: "danger", withdrawn: "neutral" } as const;
const API = "/api/admin/package-requests";

/**
 * Plattform-Konsole › Paket-Anfragen (1.17 B2): Anfragen der Organisationen nach Assistent- oder
 * Speicherpaketen. «Buchen» weist das Paket mit der angefragten Menge zu (wie die Zuweisung in der
 * Konsole), «Ablehnen» schliesst die Anfrage; die Organisation bekommt jeweils eine Mitteilung.
 */
export function AdminPackageRequests({ initialList, canDecide }: { initialList: AdminPackageRequestList; canDecide: boolean }) {
  const t = useTranslations("admin.packageRequests");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [list, setList] = useState(initialList);
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [busy, setBusy] = useState(false);
  const rows = filter === "open" ? list.items.filter((item) => item.status === "open") : list.items;

  async function decide(item: AdminPackageRequest, action: "book" | "reject") {
    const message = action === "book"
      ? t("bookConfirm", { tenant: item.tenant_name, name: item.package_name, count: item.quantity })
      : t("rejectConfirm", { tenant: item.tenant_name, name: item.package_name });
    if (!(await confirm({ message, confirmLabel: t(action), tone: action === "reject" ? "danger" : "default" }))) return;
    setBusy(true);
    try {
      setList(await browserApiFetch<AdminPackageRequestList>(`${API}/${item.id}/${action}`, { method: "POST" }));
      showToast(t(action === "book" ? "booked" : "rejected"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("intro")}</p>
          <p className="muted">{t("billingHint")}</p>
        </div>
      </div>
      <FilterTabs
        ariaLabel={t("filterLabel")}
        value={filter}
        onChange={setFilter}
        options={[{ value: "open", label: t("filterOpen"), count: list.open }, { value: "all", label: t("filterAll") }]}
      />
      <DataTable
        columns={[t("tenant"), t("kind"), t("package"), { key: "qty", label: t("quantity"), numeric: true },
          { key: "current", label: t("current"), numeric: true }, t("requestedAt"), t("status"), ""]}
        emptyMessage={filter === "open" ? t("emptyOpen") : t("empty")}
      >
        {rows.map((item) => (
          <tr key={item.id}>
            <td><Link href={`/admin/tenants/${item.tenant_id}`}>{item.tenant_name}</Link></td>
            <td>{t(`kinds.${item.kind}`)}</td>
            <td>{item.package_name}</td>
            <td className="num num-end">{formatInteger(item.quantity, locale)}</td>
            <td className="num num-end">{formatInteger(item.current_quantity, locale)}</td>
            <td>{formatDateTime(item.requested_at, locale)}</td>
            <td><Badge variant={STATUS_VARIANT[item.status]} dot>{t(`statuses.${item.status}`)}</Badge></td>
            <td>
              {item.status === "open" && canDecide ? (
                <div className="admin-package-request-actions">
                  <button type="button" className="button-secondary" disabled={busy} onClick={() => void decide(item, "book")}>{t("book")}</button>
                  <button type="button" className="button-danger" disabled={busy} onClick={() => void decide(item, "reject")}>{t("reject")}</button>
                </div>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
