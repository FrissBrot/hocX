"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { DuesMemberStatus, DuesRunStatus } from "@/types/api";

/** Farbe des Beitragsstatus je Mitglied (F5, 1.18). */
const MEMBER_VARIANT: Record<DuesMemberStatus, BadgeVariant> = {
  paid: "success",
  open: "info",
  overdue: "danger",
};

/** Beitragsstatus eines Mitglieds (bezahlt/offen/überfällig) in der Personenliste/-seite. */
export function DuesStatusBadge({ status }: { status: DuesMemberStatus }) {
  const t = useTranslations("finances");
  return (
    <Badge variant={MEMBER_VARIANT[status]} dot>
      {t(`dues.memberStatus.${status}`)}
    </Badge>
  );
}

/** Farbe des Lauf-Status (F5, 1.18). */
const RUN_VARIANT: Record<DuesRunStatus, BadgeVariant> = {
  draft: "neutral",
  ready: "info",
  issuing: "warning",
  issued: "success",
  cancelled: "neutral",
};

/** Status-Abzeichen eines Beitragslaufs. */
export function DuesRunStatusBadge({ status }: { status: DuesRunStatus }) {
  const t = useTranslations("finances");
  return (
    <Badge variant={RUN_VARIANT[status]} dot>
      {t(`dues.runStatus.${status}`)}
    </Badge>
  );
}
