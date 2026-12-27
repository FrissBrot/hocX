"use client";

import { useTranslations } from "next-intl";

import { RouteTabs } from "@/components/ui/route-tabs";

/** Reiter der Zeiterfassung: Meine Zeit, Freigaben (Zeit freigeben), Auswertung. Nur mit mehr als einem Reiter. */
export function TimeTabs({ active, approvals, reports }: { active: string; approvals: boolean; reports: boolean }) {
  const t = useTranslations("time");
  const tabs = [
    { href: "/time", label: t("tabs.mine") },
    ...(approvals ? [{ href: "/time/approvals", label: t("tabs.approvals") }] : []),
    ...(reports ? [{ href: "/time/reports", label: t("tabs.reports") }] : []),
  ];
  if (tabs.length < 2) return null;
  return <RouteTabs tabs={tabs} activeHref={active} />;
}
