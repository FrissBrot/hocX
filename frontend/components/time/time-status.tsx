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
