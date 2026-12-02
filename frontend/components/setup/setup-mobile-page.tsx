"use client";

import { useTranslations } from "next-intl";

import { useOpenMore } from "@/components/mobile/mobile-shell";
import { MobileSubHeader } from "@/components/mobile/mobile-ui";
import { SetupOverview } from "@/components/setup/setup-overview";
import type { SetupState } from "@/types/api";

/** Mehr › Einrichtung auf dem Handy: dieselbe Übersicht, ohne Seitenkopf, mit Zurück zu «Mehr». */
export function SetupMobilePage({ initialState, showTeam }: { initialState: SetupState | null; showTeam: boolean }) {
  const t = useTranslations("setupOverview.page");
  const tMobile = useTranslations("mobile");
  const openMore = useOpenMore();
  return (
    <div className="mobile-page">
      <MobileSubHeader title={t("title")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        <SetupOverview initialState={initialState} showTeam={showTeam} embedded />
      </div>
    </div>
  );
}
