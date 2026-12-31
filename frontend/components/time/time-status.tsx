"use client";

import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { TimeEntry, TimeStatus } from "@/lib/time/types";

const VARIANT: Record<TimeStatus, BadgeVariant> = {
  draft: "neutral",
  submitted: "info",
  approved: "success",
  rejected: "danger",
  billed: "violet",
};

/** Zustand eines Zeiteintrags als Badge; eingereicht/freigegeben mit Schloss, verrechnet mit Rechnungssymbol. */
export function TimeStatusBadge({ status }: { status: TimeStatus }) {
  const t = useTranslations("time");
  const icon = status === "billed" ? "receipt" : status === "submitted" || status === "approved" ? "lock" : null;
  return (
    <Badge variant={VARIANT[status]}>
      {icon ? <ActionIcon name={icon} className="time-status-icon" aria-hidden="true" /> : null}
      {t(`status.${status}`)}
    </Badge>
  );
}

/** Darf die erfassende Person den Eintrag noch ändern? (Entwurf oder zurückgewiesen, Monat offen) */
export function isEditable(entry: Pick<TimeEntry, "status">): boolean {
  return entry.status === "draft" || entry.status === "rejected";
}

/** Strengster Zustand mehrerer Einträge (für eine Zelle mit mehreren Einträgen). */
export function worstStatus(entries: Pick<TimeEntry, "status">[]): TimeStatus | null {
  const order: TimeStatus[] = ["rejected", "draft", "submitted", "approved", "billed"];
  for (const status of order) if (entries.some((entry) => entry.status === status)) return status;
  return null;
}

/** Zustand einer Woche bzw. eines Tags: Zurückgewiesenes zuerst, dann «teilweise freigegeben», sonst der strengste. */
export type PeriodStatus = TimeStatus | "partial";
export function periodStatus(entries: Pick<TimeEntry, "status">[]): PeriodStatus | null {
  if (entries.length === 0) return null;
  if (entries.some((entry) => entry.status === "rejected")) return "rejected";
  const done = entries.filter((entry) => entry.status === "approved" || entry.status === "billed").length;
  const partial = done > 0 && done !== entries.length;
  if (partial) return "partial";
  return worstStatus(entries);
}

/** Badge für den Zustand einer Woche (mit «Teilweise freigegeben»). */
export function PeriodStatusBadge({ status, label }: { status: PeriodStatus; label?: string }) {
  const t = useTranslations("time");
  if (status !== "partial" && !label) return <TimeStatusBadge status={status} />;
  return <Badge variant={status === "partial" ? "warning" : VARIANT[status]}>{label ?? t("status.partial")}</Badge>;
}
