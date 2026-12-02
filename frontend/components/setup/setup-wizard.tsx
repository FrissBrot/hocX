"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import type { DpaState } from "@/components/settings/dpa-section";
import type { SessionInfo, SetupState, SetupStep, SetupStepKey, TenantSummary } from "@/types/api";

import { useSetupFlow, type SetupFlow } from "./setup-flow";
import { SetupRail } from "./setup-rail";
import type { SetupStepContext } from "./setup-step-form";
import { SetupDone, SetupLaterModal, SetupLockedModal, SetupStepView, SetupWelcome, stepIndex } from "./setup-views";

export type SetupPageData = {
  initialState: SetupState;
  session: SessionInfo;
  tenant: TenantSummary;
  dpa: DpaState | null;
  requestedStep: SetupStepKey | null;
};

/** Kontext für den aktuellen Schritt (Desktop und Handy). */
export function useStepContext(flow: SetupFlow, data: SetupPageData, mobile: boolean): SetupStepContext | null {
  const { current } = flow;
  return useMemo(
    () =>
      current
        ? {
            step: current,
            state: flow.state,
            session: data.session,
            tenant: data.tenant,
            dpa: data.dpa,
            mobile,
            complete: flow.complete,
            advance: flow.advance,
            goTo: flow.goTo,
            back: flow.back,
            refresh: flow.refresh,
          }
        : null,
    [current, flow.state, flow.complete, flow.advance, flow.goTo, flow.back, flow.refresh, data.session, data.tenant, data.dpa, mobile]
  );
}

/** Nach einem Schrittwechsel den Titel fokussieren (Screenreader hören den neuen Schritt). */
export function useFocusStepTitle(key: SetupStepKey | null) {
  useEffect(() => {
    if (!key) return;
    document.getElementById("setup-step-title")?.focus();
  }, [key]);
}

export function SetupProgress({ done, total }: { done: number; total: number }) {
  const t = useTranslations("setup");
  return (
    <div className="setup-progress">
      <progress value={done} max={Math.max(total, 1)} aria-label={t("progressLabel", { done, total })} />
      <span className="muted">{t("wizard.progress", { done, total })}</span>
    </div>
  );
}

/**
 * Einrichtungs-Assistent am Computer (Plan 2026-11-30 §4, Design «hocX Einrichtung»): Vollbild
 * ohne Seitenleiste. Kopf mit Organisation, Fortschritt und «Später fortsetzen», links die Leiste
 * mit Gruppen und Schritten, rechts der Schritt mit Fussleiste (Zurück, Überspringen, weiter).
 */
export function SetupWizard({ data }: { data: SetupPageData }) {
  const t = useTranslations("setup.wizard");
  const flow = useSetupFlow(data.initialState, data.requestedStep);
  const ctx = useStepContext(flow, data, false);
  const [laterOpen, setLaterOpen] = useState(false);
  const [lockedStep, setLockedStep] = useState<SetupStep | null>(null);
  const { progress } = flow.state;
  useFocusStepTitle(flow.view === "step" ? flow.current?.key ?? null : null);

  function later() {
    void flow.markWelcomeSeen();
    setLaterOpen(true);
  }

  return (
    <div className="setup-shell">
      <header className="setup-header">
        <div className="setup-org">
          {data.tenant.profile_image_url ? (
            // eslint-disable-next-line @next/next/no-img-element -- Logo aus der API (signierte URL)
            <img className="setup-org-logo" src={data.tenant.profile_image_url} alt="" />
          ) : (
            <span className="setup-org-logo setup-org-logo-empty" aria-hidden="true">
              {data.tenant.name.slice(0, 1).toUpperCase()}
            </span>
          )}
          <span className="setup-org-text">
            <strong>{data.tenant.name}</strong>
            <span className="muted">{t("headerSub")}</span>
          </span>
        </div>
        <SetupProgress done={progress.done} total={progress.total} />
        <button type="button" className="button-ghost" onClick={later}>
          {t("later")}
        </button>
      </header>
      <div className={`setup-body${flow.view === "step" ? "" : " setup-body-centered"}`}>
        {flow.view === "step" ? (
          <SetupRail steps={flow.steps} locked={flow.locked} currentKey={flow.current?.key ?? null} onSelect={flow.goTo} onLocked={setLockedStep} />
        ) : null}
        <main className="setup-main" id="main-content">
          {flow.view === "welcome" ? (
            <SetupWelcome flow={flow} tenantName={data.tenant.name} personName={data.session.user?.first_name || data.session.user?.display_name || ""} onLater={later} />
          ) : null}
          {flow.view === "step" && ctx ? <SetupStepView ctx={ctx} index={stepIndex(flow, ctx.step.key)} total={flow.steps.length} /> : null}
          {flow.view === "done" ? <SetupDone flow={flow} tenantName={data.tenant.name} /> : null}
        </main>
      </div>
      <SetupLaterModal open={laterOpen} onClose={() => setLaterOpen(false)} done={progress.done} total={progress.total} />
      <SetupLockedModal step={lockedStep} onClose={() => setLockedStep(null)} />
    </div>
  );
}
