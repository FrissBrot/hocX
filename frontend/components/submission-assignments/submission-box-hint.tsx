"use client";

import { useTranslations } from "next-intl";

import type { SectionKey } from "@/components/submission-assignments/submission-assignment-form";
import type { BadgeVariant } from "@/components/ui/badge";
import type { BoxHint } from "@/lib/submissions/box-availability";
import { formatDate } from "@/lib/utils/format";
import type { SubmissionAssignment } from "@/types/api";

/** Was der Knopf am Hinweis öffnet: einen Abschnitt des Bearbeiten-Formulars oder die Abgabe-Links. */
export type BoxHintTarget = { kind: "section"; section: SectionKey } | { kind: "links" };

export function boxHintTarget(hint: BoxHint): BoxHintTarget | null {
  switch (hint.kind) {
    case "upcoming":
    case "expired":
      return { kind: "section", section: "window" };
    case "empty":
      return { kind: "section", section: "basics" };
    case "noLink":
      return hint.reason === "unassigned" ? { kind: "section", section: "access" } : { kind: "links" };
    default:
      // «nur noch über den persönlichen Link» ist gewollt (Option der Abgabe), nur ein Hinweis
      return null;
  }
}

/** Dezent (neutral) für den persönlichen Link, sonst Warnung bzw. Info für «öffnet später». */
export function boxHintVariant(hint: BoxHint): BadgeVariant {
  if (hint.kind === "personalOnly") return "neutral";
  return hint.kind === "upcoming" ? "info" : "warning";
}

/** Texte zum Hinweis «Zurzeit nicht in der Abgabebox» (Abgabenliste Desktop und mobil). */
export function useBoxHintText() {
  const t = useTranslations("submissionAssignments.boxHint");
  const text = (hint: BoxHint, assignment: Pick<SubmissionAssignment, "source_type" | "tag_filter" | "cycle_config_id">): string => {
    const source = assignment.source_type === "events" || assignment.source_type === "list" ? assignment.source_type : "manual";
    switch (hint.kind) {
      case "noLink":
        return hint.reason === "unassigned" ? t("noLinkUnassigned") : t("noLinkExpired");
      case "empty":
        if (source === "events") {
          const tag = assignment.tag_filter ?? "";
          return assignment.cycle_config_id ? t("emptyEventsCycle", { tag }) : t("emptyEvents", { tag });
        }
        return source === "list" ? t("emptyList") : t("emptyManual");
      case "upcoming":
        return hint.opensOn ? t("opensOn", { date: formatDate(hint.opensOn) }) : t("opensLater");
      case "expired":
        return hint.lastWindowEnd
          ? t("expiredUntil", { source, count: hint.count, date: formatDate(hint.lastWindowEnd) })
          : t("expired", { source, count: hint.count });
      case "personalOnly":
        return t("personalOnly", { count: hint.count });
    }
  };
  const actionLabel = (hint: BoxHint): string | null => {
    const target = boxHintTarget(hint);
    if (!target) return null;
    if (target.kind === "links") return t("manageLinks");
    return target.section === "window" ? t("editWindow") : target.section === "access" ? t("assignLink") : t("editSource");
  };
  return { text, actionLabel, badge: (hint: BoxHint) => (hint.kind === "personalOnly" ? t("personalOnlyBadge") : t("notInBox")) };
}
