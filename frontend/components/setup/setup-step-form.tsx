"use client";

import { FormEvent, ReactNode, useState } from "react";
import { useTranslations } from "next-intl";

import type { DpaState } from "@/components/settings/dpa-section";
import { useToast } from "@/contexts/toast-context";
import type { SessionInfo, SetupState, SetupStep, SetupStepKey, TenantSummary } from "@/types/api";

import { apiErrorCode } from "./setup-flow";

/** Was jeder Schritt über den Ablauf wissen und tun kann. */
export type SetupStepContext = {
  step: SetupStep;
  state: SetupState;
  session: SessionInfo;
  tenant: TenantSummary;
  dpa: DpaState | null;
  mobile: boolean;
  /** Schritt setzen (done/skipped) und weiter zum nächsten offenen Schritt */
  complete: (status?: "done" | "skipped") => Promise<void>;
  /** Ohne Schreiben weiter (z. B. aus den Daten erledigt) */
  advance: () => Promise<void>;
  goTo: (key: SetupStepKey) => void;
  back: (() => void) | null;
  refresh: () => Promise<SetupState>;
};

export type SetupStepProps = { ctx: SetupStepContext };

/** Inhalt links, Vorschau rechts (Design «hocX Einrichtung»); unter 900 px untereinander. */
export function SetupStepColumns({ preview, children }: { preview: ReactNode; children?: ReactNode }) {
  return (
    <div className="setup-step-columns">
      <div className="setup-step-body">{children}</div>
      {preview}
    </div>
  );
}

/** Hinweis links in der Fusszeile der Schritt-Karte (Design «hocX Einrichtung»): «Alles lässt sich
 *  später ändern.», bei Pflichtschritten der Hinweis, dass die Organisation ihn vorschreibt. */
export function SetupStepFooterNote({ step }: { step: SetupStep }) {
  const t = useTranslations("setup.wizard.step");
  return (
    <span className={`setup-step-footer-note${step.required ? " setup-step-footer-note-required" : ""}`}>
      {step.required ? t("noteRequired") : t("noteLater")}
    </span>
  );
}

/** Die ID des Schritt-Formulars (Enter in einem Feld = «Speichern und weiter»). */
export const SETUP_STEP_FORM_ID = "setup-step-form";

/**
 * Rahmen jedes Schritts: ein echtes Formular (Enter löst die Hauptaktion aus) mit der Fussleiste
 * «Zurück», Hinweis, «Überspringen» (nicht bei Pflichtschritten) und der Hauptaktion. `onSubmit` erledigt
 * die eigentliche Arbeit; `false` heisst «hier bleiben». Danach setzt der Rahmen den Schritt auf
 * «erledigt» (oder geht bei `mode="advance"` nur weiter, z. B. AVV: nur aus den Daten erledigt).
 */
export function SetupStepForm({
  ctx,
  children,
  onSubmit,
  nextLabel,
  submitDisabled = false,
  mode = "complete",
  preview,
}: {
  ctx: SetupStepContext;
  children?: ReactNode;
  /** Vorschau «So sieht es aus» rechts neben dem Inhalt (am Handy darunter) */
  preview?: ReactNode;
  onSubmit?: () => Promise<boolean | void>;
  nextLabel?: string;
  submitDisabled?: boolean;
  mode?: "complete" | "advance";
}) {
  const t = useTranslations("setup.wizard.step");
  const showToast = useToast();
  const [busy, setBusy] = useState(false);
  const { step } = ctx;
  // Ohne Recht oder vor dem AVV: nur ansehen und weitergehen (Setzen lehnt das Backend ab)
  const readOnly = !step.permitted || step.blocked;

  function failed(error: unknown) {
    if (apiErrorCode(error) === "dpa_required") {
      showToast(t("dpaRequired"), "error");
      ctx.goTo("avv");
      return;
    }
    showToast(error instanceof Error && error.message ? error.message : t("failed"), "error");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || submitDisabled) return;
    setBusy(true);
    try {
      if (readOnly) {
        await ctx.advance();
        return;
      }
      const result = onSubmit ? await onSubmit() : undefined;
      if (result === false) return;
      if (mode === "advance") await ctx.advance();
      else await ctx.complete("done");
    } catch (error) {
      failed(error);
    } finally {
      setBusy(false);
    }
  }

  async function skip() {
    if (busy) return;
    setBusy(true);
    try {
      await ctx.complete("skipped");
    } catch (error) {
      failed(error);
    } finally {
      setBusy(false);
    }
  }

  const canSkip = step.can_skip && !readOnly && step.status !== "done";
  return (
    <form id={SETUP_STEP_FORM_ID} className="setup-step-form" onSubmit={(event) => void submit(event)} noValidate>
      {preview ? (
        <SetupStepColumns preview={preview}>{children}</SetupStepColumns>
      ) : (
        <div className="setup-step-body">{children}</div>
      )}
      <div className="setup-step-footer">
        {ctx.back ? (
          <button type="button" className="button-secondary" onClick={ctx.back} disabled={busy}>
            {t("back")}
          </button>
        ) : null}
        <SetupStepFooterNote step={step} />
        {canSkip ? (
          <button type="button" className="button-ghost" onClick={() => void skip()} disabled={busy}>
            {t("skip")}
          </button>
        ) : null}
        <button type="submit" className="button-primary" disabled={busy || submitDisabled}>
          {busy ? t("saving") : readOnly ? t("continue") : nextLabel ?? (step.status === "done" ? t("continue") : t("next"))}
        </button>
      </div>
    </form>
  );
}
