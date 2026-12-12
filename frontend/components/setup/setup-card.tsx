"use client";

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { SetupProgressRing } from "@/components/setup/setup-progress-ring";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { SETUP_PROFILE_HREF, SETUP_SETTINGS_HREF, setupStepHref } from "@/lib/setup/setup-links";
import { useSetupState } from "@/lib/setup/use-setup";
import { setupStepDescKey } from "@/components/setup/setup-flow";
import { useFinesEnabled } from "@/lib/fines";
import type { SetupState } from "@/types/api";

type Props = {
  /** Für Tests und das Mobile-Dashboard: Zustand von aussen (sonst lädt die Karte selbst). */
  initialState?: SetupState | null;
  variant?: "desktop" | "mobile";
};

/**
 * Karte «Einrichtung abschliessen» oben auf der Übersicht (Plan §4, Entscheid E9): Ring x/n, die
 * nächsten Schritte (Admin drei, sonst zwei, Reihenfolge vom Backend), «Alle Schritte ansehen» und
 * «Ausblenden». Nach 14 Tagen ausgeblendet erinnert sie einmal (card.reminder_due).
 */
export function SetupCard({ initialState = null, variant = "desktop" }: Props) {
  const t = useTranslations("setupOverview.card");
  const tSetup = useTranslations("setup");
  // Bussen-System aus (1.15): Kurzbeschreibungen ohne Bussen
  const showsFines = useFinesEnabled();
  const confirm = useConfirm();
  const showToast = useToast();
  const { state, setState } = useSetupState(initialState);

  if (!state || !state.card.visible) return null;

  const allHref = (state.can_manage ? SETUP_SETTINGS_HREF : SETUP_PROFILE_HREF) as Route;
  const byKey = new Map(state.steps.map((step) => [step.key, step]));
  const next = state.next.map((key) => byKey.get(key)).filter((step) => step !== undefined);
  const { done, total, open } = state.progress;

  async function postCard(payload: { hidden: boolean; reminder_shown?: boolean }) {
    await browserApiFetch("/api/setup/card", { method: "POST", body: JSON.stringify(payload) });
    setState((current) => (current ? { ...current, card: { ...current.card, visible: false, hidden: payload.hidden, reminder_due: false } } : current));
  }

  async function hide() {
    const ok = await confirm({ title: t("hideTitle"), message: t("hideMessage"), confirmLabel: t("hide") });
    if (!ok) return;
    try {
      await postCard({ hidden: true });
      showToast(t("hidden"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : String(error), "error");
    }
  }

  async function dismissReminder() {
    try {
      await postCard({ hidden: true, reminder_shown: true });
    } catch (error) {
      showToast(error instanceof Error ? error.message : String(error), "error");
    }
  }

  const className = `setup-card${variant === "mobile" ? " setup-card-mobile" : " card"}`;

  if (state.card.reminder_due) {
    return (
      <section className={className} aria-labelledby="setup-card-title">
        <div className="setup-card-head">
          <SetupProgressRing done={done} total={total} label={t("ringLabel", { done, total })} />
          <div className="setup-card-head-text">
            <h2 id="setup-card-title" className="setup-card-title">{t("reminderTitle")}</h2>
            <p className="muted">{t("reminderText", { count: open })}</p>
          </div>
        </div>
        <div className="setup-card-actions">
          <button type="button" className="button-ghost" onClick={() => void dismissReminder()}>
            {t("reminderDismiss")}
          </button>
          <Link href={allHref} className="button-primary">
            {t("showAll", { count: total })}
          </Link>
        </div>
      </section>
    );
  }

  // Kompakt wie im Design (Einrichtung abschliessen, 11-30): links Ring und Titel, rechts die
  // nächsten Schritte und der Link auf alle Schritte, «×» oben rechts blendet aus (mit Rückfrage).
  return (
    <section className={`${className} setup-card-compact`} aria-labelledby="setup-card-title">
      <div className="setup-card-head">
        <SetupProgressRing done={done} total={total} label={t("ringLabel", { done, total })} />
        <div className="setup-card-head-text">
          <h2 id="setup-card-title" className="setup-card-title">
            {state.can_manage ? t("titleAdmin") : t("titleMember", { count: open })}
          </h2>
          <p className="muted">{state.can_manage ? t("subAdmin", { count: open }) : t("subMember")}</p>
        </div>
      </div>
      <div className="setup-card-body">
        {next.length > 0 ? (
          <ul className="setup-card-steps">
            {next.map((step, index) => (
              <li key={step.key} className="setup-card-step">
                <span
                  className={`setup-card-dot${step.feature_state === "new" ? " setup-card-dot-new" : step.key === "avv" ? " setup-card-dot-warn" : ""}`}
                  aria-hidden="true"
                />
                <span className="setup-card-step-text">
                  <span className="setup-card-step-title">
                    {tSetup(`steps.${step.key}.title`)}
                    {step.feature_state === "new" ? <Badge variant="info">{t("newInPlan")}</Badge> : null}
                    {step.status === "skipped" ? <Badge variant="warning">{tSetup("status.skipped")}</Badge> : null}
                  </span>
                  <span className="setup-card-step-sub">{tSetup(setupStepDescKey(step.key, showsFines))}</span>
                </span>
                <Link
                  href={setupStepHref(step.key, state.mode) as Route}
                  className={index === 0 ? "button-primary" : "button-secondary"}
                  aria-label={`${t("doNow")}: ${tSetup(`steps.${step.key}.title`)}`}
                >
                  {t("doNow")}
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
        <Link href={allHref} className="setup-card-more">
          {t("showAll", { count: total })}
        </Link>
      </div>
      <button type="button" className="button-ghost button-icon setup-card-close" onClick={() => void hide()} aria-label={t("hideCard")} title={t("hideCard")}>
        <ActionIcon name="close" />
      </button>
    </section>
  );
}
