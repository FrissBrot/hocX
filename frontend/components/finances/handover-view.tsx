"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { HandoverWizard } from "@/components/finances/handover-wizard";
import { KasseHeader } from "@/components/finances/kasse-header";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { browserApiFetch } from "@/lib/api/client";
import { withBook } from "@/lib/finances/book";
import { formatDate } from "@/lib/utils/format";
import type { CashHandoverSummary, FinanceBook } from "@/types/api";

type Props = {
  books: FinanceBook[];
  initialHandovers: CashHandoverSummary[];
  canManage: boolean;
  currency: string;
};

/** Kasse › Kassenübergabe (Paket 6, 1.18): Liste bisheriger Übergaben + Assistent zum Starten,
 * Prüfen und beidseitigen Bestätigen. */
export function HandoverView({ books, initialHandovers, canManage, currency }: Props) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const bookQ = useSearchParams()?.get("book") ?? null;

  const [handovers, setHandovers] = useState<CashHandoverSummary[]>(initialHandovers);
  // null = geschlossen; "new" = Assistent im Anlegen; sonst die public_id einer bestehenden Übergabe.
  const [wizard, setWizard] = useState<string | null>(null);

  async function reload() {
    try {
      const fresh = await browserApiFetch<CashHandoverSummary[]>(withBook("/api/finance/handovers", bookQ));
      setHandovers(fresh ?? []);
    } catch {
      /* Liste bleibt stehen; Fehler meldet der Assistent selbst */
    }
  }

  const statusBadge = (status: CashHandoverSummary["status"]) => (
    <Badge variant={status === "confirmed" ? "success" : status === "cancelled" ? "neutral" : "info"}>
      {t(`handover.status.${status}`)}
    </Badge>
  );

  const parties = (row: CashHandoverSummary) =>
    `${row.outgoing_name ?? t("handover.unnamed")} → ${row.incoming_name ?? t("handover.unnamed")}`;

  return (
    <div className="finance-reports">
      <KasseHeader
        active="/finances/handover"
        showAccountsTab
        openCount={null}
        books={books}
        lead={t("handover.lead")}
        actions={
          canManage ? (
            <button type="button" className="button-primary" onClick={() => setWizard("new")} data-help-id="finances.handover.start">
              {t("handover.start")}
            </button>
          ) : null
        }
      />

      <DataTable
        columns={[
          { key: "as_of", label: t("handover.colDate") },
          { key: "parties", label: t("handover.colParties") },
          { key: "accounts", label: t("handover.colAccounts"), numeric: true },
          { key: "status", label: t("handover.colStatus") },
        ]}
        emptyMessage={t("handover.listEmpty")}
      >
        {handovers.map((row) => (
          <tr key={row.id}>
            <td>
              <button type="button" className="finance-link-button" onClick={() => setWizard(row.id)}>
                {formatDate(row.as_of_date)}
              </button>
            </td>
            <td>{parties(row)}</td>
            <td className="num num-end">{row.account_count}</td>
            <td>{statusBadge(row.status)}</td>
          </tr>
        ))}
      </DataTable>

      {wizard ? (
        <HandoverWizard
          bookId={bookQ}
          currency={currency}
          existingId={wizard === "new" ? null : wizard}
          canManage={canManage}
          onClose={() => {
            setWizard(null);
            void reload();
          }}
          onChanged={() => void reload()}
        />
      ) : null}
    </div>
  );
}
