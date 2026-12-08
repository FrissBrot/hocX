"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { dayMonthShort, outstandingChips, type OutstandingChip, type OutstandingKind } from "@/lib/submissions/outstanding";
import type { AssignmentSummary } from "@/types/api";

const VARIANT: Record<OutstandingKind, BadgeVariant> = { open: "info", overdue: "warning", upcoming: "neutral" };

/** Kurz- und Langtext eines Chips («3 offen» / «3 Elemente sind offen und noch nicht eingereicht»). */
export function useOutstandingText() {
  const t = useTranslations("submissionAssignments.outstanding");
  return {
    short(chip: OutstandingChip): string {
      if (chip.kind === "upcoming") {
        return chip.opensOn ? t("upcomingFrom", { count: chip.count, date: dayMonthShort(chip.opensOn) }) : t("upcoming", { count: chip.count });
      }
      return chip.kind === "open" ? t("open", { count: chip.count }) : t("overdue", { count: chip.count });
    },
    long(chip: OutstandingChip): string {
      if (chip.kind === "upcoming") {
        return chip.opensOn ? t("upcomingLongFrom", { count: chip.count, date: dayMonthShort(chip.opensOn) }) : t("upcomingLong", { count: chip.count });
      }
      return chip.kind === "open" ? t("openLong", { count: chip.count }) : t("overdueLong", { count: chip.count });
    },
    groupLabel: t("groupLabel"),
    filterAction: (label: string) => t("filterAction", { label }),
  };
}

/**
 * Offene, überfällige und noch nicht eröffnete Elemente einer Abgabe als kompakte Chips unter dem
 * Fortschritt; nur Zustände mit mindestens einem Element. Mit `onSelect` sind die Chips Knöpfe, die
 * die Elementliste auf den Zustand filtern; ohne (z. B. in einer klickbaren Zeile) reine Anzeige.
 */
export function OutstandingChips({
  summary,
  completed = false,
  onSelect,
}: {
  summary: AssignmentSummary | undefined;
  completed?: boolean;
  onSelect?: (kind: OutstandingKind) => void;
}) {
  const text = useOutstandingText();
  const chips = outstandingChips(summary, completed);
  if (chips.length === 0) return null;
  return (
    // span statt div: steht mobil in einer Zeile, die selbst ein Knopf ist (nur Inhalt ohne Rolle)
    <span
      className="subm-outstanding"
      role={onSelect ? "group" : undefined}
      aria-label={onSelect ? text.groupLabel : undefined}
      data-testid="submission-outstanding"
    >
      {chips.map((chip) => {
        const badge = <Badge variant={VARIANT[chip.kind]} dot={chip.kind === "overdue"}>{text.short(chip)}</Badge>;
        const long = text.long(chip);
        return onSelect ? (
          <button
            key={chip.kind}
            type="button"
            className="subm-outstanding-chip"
            data-kind={chip.kind}
            title={long}
            aria-label={text.filterAction(long)}
            onClick={(event) => { event.stopPropagation(); onSelect(chip.kind); }}
          >
            {badge}
          </button>
        ) : (
          <span key={chip.kind} className="subm-outstanding-chip-static" data-kind={chip.kind} title={long}>
            <span aria-hidden="true">{badge}</span>
            <span className="visually-hidden">{long}</span>
          </span>
        );
      })}
    </span>
  );
}
