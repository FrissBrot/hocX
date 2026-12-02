"use client";

import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { SetupProgress, useFocusStepTitle, useStepContext, type SetupPageData } from "@/components/setup/setup-wizard";
import { useSetupFlow } from "@/components/setup/setup-flow";
import { SetupDone, SetupStepView, SetupWelcome, stepIndex } from "@/components/setup/setup-views";
import { ActionIcon } from "@/components/ui/action-icons";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { SetupStepKey } from "@/types/api";

/**
 * Einrichtungs-Assistent auf dem Handy (Plan §4, Design «hocX Einrichtung Mobile»): Vollbild mit
 * Segment-Fortschritt. Schritte, die am Computer einfacher sind (desktop_preferred), bieten zuerst
 * «Link an meine E-Mail» (POST /api/setup/desktop-link, ohne Token) oder «Ein paar von Hand».
 */
export function MobileSetup({ data }: { data: SetupPageData }) {
  const t = useTranslations("setup");
  const showToast = useToast();
  const router = useRouter();
  const flow = useSetupFlow(data.initialState, data.requestedStep);
  const ctx = useStepContext(flow, data, true);
  const [byHand, setByHand] = useState<SetupStepKey[]>([]);
  const [sending, setSending] = useState(false);
  useFocusStepTitle(flow.view === "step" ? flow.current?.key ?? null : null);

  async function sendLink(step: SetupStepKey) {
    setSending(true);
    try {
      await browserApiFetch("/api/setup/desktop-link", { method: "POST", body: JSON.stringify({ step }) });
      showToast(t("mobile.desktopSent"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("mobile.desktopFailed"), "error");
    } finally {
      setSending(false);
    }
  }

  const step = ctx?.step ?? null;
  const preferDesktop = step !== null && step.desktop_preferred && step.permitted && !step.blocked && step.status !== "done" && !byHand.includes(step.key);

  return (
    <div className="setup-shell setup-shell-mobile">
      <header className="setup-mobile-header">
        <Link className="button-icon" href={"/" as Route} aria-label={t("mobile.close")} title={t("mobile.close")}>
          <ActionIcon name="close" />
        </Link>
        <div className="setup-segments" aria-hidden="true">
          {flow.steps.map((entry) => (
            <span
              key={entry.key}
              className={`setup-segment setup-segment-${entry.status}${entry.key === flow.current?.key ? " setup-segment-current" : ""}`}
            />
          ))}
        </div>
        <SetupProgress done={flow.state.progress.done} total={flow.state.progress.total} />
      </header>
      <main className="setup-main" id="main-content">
        {flow.view === "welcome" ? (
          <SetupWelcome
            flow={flow}
            tenantName={data.tenant.name}
            personName={data.session.user?.first_name || data.session.user?.display_name || ""}
            onLater={() => {
              void flow.markWelcomeSeen();
              router.push("/" as Route);
            }}
          />
        ) : null}
        {flow.view === "step" && ctx && step && preferDesktop ? (
          <section className="setup-step" aria-labelledby="setup-step-title">
            <p className="eyebrow">{t("wizard.step.eyebrow", { group: t(`groups.${step.group}.title`), index: stepIndex(flow, step.key), total: flow.steps.length })}</p>
            <h1 id="setup-step-title" className="setup-title" tabIndex={-1}>
              {t(`steps.${step.key}.title`)}
            </h1>
            <div className="setup-desktop-card">
              <strong>{t("mobile.desktopTitle")}</strong>
              <p className="muted">{t("mobile.desktopText")}</p>
              <button type="button" className="button-primary" disabled={sending} onClick={() => void sendLink(step.key)}>
                {t("mobile.desktopSend")}
              </button>
              <button type="button" className="button-secondary" onClick={() => setByHand([...byHand, step.key])}>
                {t("mobile.byHand")}
              </button>
            </div>
            <div className="setup-step-footer">
              {ctx.back ? (
                <button type="button" className="button-ghost" onClick={ctx.back}>
                  {t("wizard.step.back")}
                </button>
              ) : null}
              <span className="setup-step-footer-spacer" />
              <button type="button" className="button-ghost" onClick={() => void flow.advance()}>
                {t("wizard.step.continue")}
              </button>
            </div>
          </section>
        ) : null}
        {flow.view === "step" && ctx && !preferDesktop ? <SetupStepView ctx={ctx} index={stepIndex(flow, ctx.step.key)} total={flow.steps.length} /> : null}
        {flow.view === "done" ? <SetupDone flow={flow} tenantName={data.tenant.name} /> : null}
      </main>
    </div>
  );
}
