"use client";

import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";
import { useTranslations } from "next-intl";

import { AdminDpa, type AdminDpaAcceptances, type AdminDpaVersion } from "@/components/admin/admin-dpa";
import { AdminSubprocessors, changedSinceNotice, type AdminSubprocessorList } from "@/components/admin/admin-subprocessors";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { DPA_ACCEPTANCE_STATUSES, type AdminDpaAcceptanceStatus } from "@/lib/admin/legal";

export type WebsiteLegalLinks = { privacy: string; terms: string; subprocessors: string };

const TABS = ["avv", "sub"] as const;
type LegalTab = (typeof TABS)[number];

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

// Plattform-Admin › Rechtliches (Design «hocX Admin-Panel» 2026-11-29): Reiter Auftragsbearbeitungsvertrag
// und Unterauftragsbearbeiter. Reiter und Filter der Annahmen stehen in der URL (?tab=, ?acceptance=).
// Der Stand beider Reiter liegt hier, damit ein Reiterwechsel nichts verliert.
export function AdminLegal({
  initialVersions,
  initialAcceptances,
  initialSubprocessors,
  websiteLinks,
}: {
  initialVersions: AdminDpaVersion[] | null;
  initialAcceptances: AdminDpaAcceptances | null;
  initialSubprocessors: AdminSubprocessorList | null;
  websiteLinks: WebsiteLegalLinks | null;
}) {
  const t = useTranslations("admin.legal");
  const tDpa = useTranslations("admin.dpa");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const tab = pick<LegalTab>(searchParams.get("tab"), TABS, "avv");
  const acceptanceStatus = pick<AdminDpaAcceptanceStatus>(searchParams.get("acceptance"), DPA_ACCEPTANCE_STATUSES, "all");
  const [dpa, setDpa] = useState(initialVersions && initialAcceptances ? { versions: initialVersions, acceptances: initialAcceptances } : null);
  const [subprocessors, setSubprocessors] = useState(initialSubprocessors);

  const navigate = useCallback((patch: Record<string, string | null>) => {
    const next = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || (key === "tab" && value === "avv") || (key === "acceptance" && value === "all")) next.delete(key);
      else next.set(key, value);
    }
    const query = next.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }, [pathname, router]);

  const onDpaChange = useCallback((state: { versions: AdminDpaVersion[]; acceptances: AdminDpaAcceptances }) => setDpa(state), []);
  const onSubprocessorsChange = useCallback((list: AdminSubprocessorList) => setSubprocessors(list), []);
  const pendingChanges = subprocessors && subprocessors.items.length > 0 && subprocessors.notice_pending
    ? Math.max(subprocessors.items.filter((item) => changedSinceNotice(item, subprocessors.notified_at)).length, 1)
    : null;
  const noCurrent = dpa !== null && !dpa.versions.some((item) => item.is_current);

  return (
    <div className="grid admin-legal-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted prose">{t("description")}</p>
        </div>
      </div>
      <Tabs
        activeId={tab}
        onChange={(id) => navigate({ tab: id })}
        tabs={[
          {
            id: "avv",
            label: t("tabs.avv"),
            count: noCurrent ? 1 : null,
            content: dpa ? (
              <AdminDpa
                initialVersions={dpa.versions}
                initialAcceptances={dpa.acceptances}
                initialStatus={acceptanceStatus}
                onStatusChange={(status) => navigate({ acceptance: status })}
                onChange={onDpaChange}
              />
            ) : <StatusBanner tone="error" message={tDpa("loadFailed")} />,
          },
          {
            id: "sub",
            label: t("tabs.sub"),
            count: pendingChanges,
            content: subprocessors ? (
              <AdminSubprocessors initialList={subprocessors} publicUrl={websiteLinks?.subprocessors ?? null} onChange={onSubprocessorsChange} />
            ) : <StatusBanner tone="error" message={tDpa("loadFailed")} />,
          },
        ]}
      />
      <p className="muted admin-legal-website">
        {t("website.text")}
        {websiteLinks ? (
          <>
            {" "}
            <a href={websiteLinks.privacy} target="_blank" rel="noopener noreferrer">{t("website.privacy")}</a>
            {" · "}
            <a href={websiteLinks.terms} target="_blank" rel="noopener noreferrer">{t("website.terms")}</a>
            {" · "}
            <a href={websiteLinks.subprocessors} target="_blank" rel="noopener noreferrer">{t("website.subprocessors")}</a>
          </>
        ) : null}
      </p>
    </div>
  );
}
