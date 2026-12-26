"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { InvoiceStatus } from "@/types/api";

/** Farbe des Status-Abzeichens einer Rechnung (F4, 1.18). Überfällig überschreibt den Status. */
const STATUS_VARIANT: Record<InvoiceStatus, BadgeVariant> = {
  draft: "neutral",
  issued: "info",
  partially_paid: "warning",
  paid: "success",
  cancelled: "neutral",
  credited: "neutral",
  written_off: "danger",
};

/**
 * Status-Abzeichen einer Rechnung. `overdue` (nur bei offenen Rechnungen) zeigt zusätzlich
 * «überfällig» als eigenes Abzeichen in Rot.
 */
export function InvoiceStatusBadge({ status, overdue = false }: { status: InvoiceStatus; overdue?: boolean }) {
  const t = useTranslations("finances");
  return (
    <span className="invoice-status-cell">
      <Badge variant={STATUS_VARIANT[status]} dot>
        {t(`invoices.status.${status}`)}
      </Badge>
      {overdue && (status === "issued" || status === "partially_paid") ? (
        <Badge variant="danger" dot>
          {t("invoices.overdue")}
        </Badge>
      ) : null}
    </span>
  );
}
