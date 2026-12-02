"use client";

import { useTranslations } from "next-intl";

import type { BoxHint } from "@/lib/submissions/box-availability";
import { formatDate } from "@/lib/utils/format";
import type { SubmissionAssignment } from "@/types/api";

/** Text zum Hinweis «Zurzeit nicht in der Abgabebox» (Abgabenliste Desktop und mobil). */
export function useBoxHintText() {
  const t = useTranslations("submissionAssignments.boxHint");
  return (hint: BoxHint, sourceType: SubmissionAssignment["source_type"]): string => {
    const source = sourceType === "events" || sourceType === "list" ? sourceType : "manual";
    if (hint.kind === "upcoming") {
      return hint.opensOn ? t("opensOn", { date: formatDate(hint.opensOn) }) : t("opensLater");
    }
    return hint.lastWindowEnd
      ? t("expiredUntil", { source, count: hint.count, date: formatDate(hint.lastWindowEnd) })
      : t("expired", { source, count: hint.count });
  };
}
