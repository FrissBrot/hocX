import { redirect } from "next/navigation";

import { MobileSetup } from "@/components/mobile/areas/mobile-setup";
import { ResponsiveView } from "@/components/mobile/responsive-view";
import type { DpaState } from "@/components/settings/dpa-section";
import { SetupWizard, type SetupPageData } from "@/components/setup/setup-wizard";
import { backendFetchWithSession, requireSession } from "@/lib/api/server";
import { can } from "@/lib/permissions";
import type { SetupState, SetupStepKey } from "@/types/api";

/**
 * Einrichtungs-Assistent (hocX 1.11, Plan 2026-11-30 §4): `/setup` und `/setup?step=<key>`.
 * Ausgeblendet (Modus «off») oder ohne Zustand geht es zur Startseite.
 */
export default async function SetupPage({ searchParams }: { searchParams: Promise<{ step?: string }> }) {
  const { step } = await searchParams;
  const session = await requireSession();
  const tenant = session.current_tenant;
  const state = await backendFetchWithSession<SetupState>("/api/setup");
  if (!tenant || !state || state.mode === "off") redirect("/");
  const dpa = can(session, "settings.manage") ? await backendFetchWithSession<DpaState>("/api/dpa") : null;
  const requestedStep = step && /^[a-z]{1,40}$/.test(step) ? (step as SetupStepKey) : null;
  const data: SetupPageData = { initialState: state, session, tenant, dpa, requestedStep };
  return <ResponsiveView mobile={<MobileSetup data={data} />} desktop={<SetupWizard data={data} />} />;
}
