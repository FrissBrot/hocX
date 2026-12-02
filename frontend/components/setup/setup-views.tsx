"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useRef } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import type { SetupStep, SetupStepKey } from "@/types/api";

import { SETUP_GROUPS, type SetupFlow } from "./setup-flow";
import type { SetupStepContext } from "./setup-step-form";
import { SETUP_STEP_COMPONENTS } from "./setup-step-registry";

/** Gemeinsame Ansichten für Desktop und Handy: Willkommen, Schritt, Abschluss, Modals. */

export function SetupWelcome({ flow, tenantName, personName, onLater }: { flow: SetupFlow; tenantName: string; personName: string; onLater: () => void }) {
  const t = useTranslations("setup");
  const personal = !flow.state.can_manage;
  const minutes = flow.steps.reduce((sum, step) => sum + step.minutes, 0);
  return (
    <section className="setup-welcome" aria-labelledby="setup-welcome-title">
      <p className="eyebrow">{t("wizard.welcome.eyebrow")}</p>
      <h1 id="setup-welcome-title" className="setup-title">
        {personal ? t("wizard.welcome.titlePersonal", { name: personName }) : t("wizard.welcome.title", { tenant: tenantName })}
      </h1>
      <p className="setup-lead">{personal ? t("wizard.welcome.textPersonal") : t("wizard.welcome.text", { minutes })}</p>
      <ul className="setup-welcome-groups">
        {SETUP_GROUPS.map((group) => {
          const groupSteps = flow.steps.filter((step) => step.group === group);
          if (!groupSteps.length) return null;
          return (
            <li key={group} className="setup-welcome-group">
              <strong>{t(`groups.${group}.title`)}</strong>
              <span className="muted">
                {groupSteps.map((step) => t(`steps.${step.key}.title`)).join(" · ")}
              </span>
              <span className="setup-welcome-meta">
                {t("wizard.welcome.groupMeta", { count: groupSteps.length, minutes: groupSteps.reduce((sum, step) => sum + step.minutes, 0) })}
              </span>
            </li>
          );
        })}
      </ul>
      <div className="setup-welcome-actions">
        <button type="button" className="button-primary" onClick={flow.startWizard} autoFocus>
          {t("wizard.welcome.start")}
        </button>
        <button type="button" className="button-ghost" onClick={onLater}>
          {t("wizard.welcome.later")}
        </button>
      </div>
      <p className="muted setup-hint">{t("wizard.welcome.hint")}</p>
    </section>
  );
}

export function SetupDone({ flow, tenantName }: { flow: SetupFlow; tenantName: string }) {
  const t = useTranslations("setup.done");
  const unfinished = flow.steps.filter((step) => step.status === "open" || step.status === "skipped");
  const first = unfinished[0]?.key ?? null;
  const goRef = useRef<HTMLAnchorElement>(null);
  // Fokus auf die Hauptaktion (autoFocus wirkt bei Links nicht): Tastatur und Screenreader landen
  // nach dem letzten Schritt nicht auf <body>.
  useEffect(() => {
    goRef.current?.focus();
  }, []);
  return (
    <section className="setup-welcome setup-done" aria-labelledby="setup-done-title">
      <span className="setup-done-mark" aria-hidden="true" />
      <h1 id="setup-done-title" className="setup-title">{unfinished.length ? t("titleOpen") : t("title")}</h1>
      <p className="setup-lead">{unfinished.length ? t("textOpen", { count: unfinished.length }) : t("text", { tenant: tenantName })}</p>
      <div className="setup-welcome-actions">
        <Link ref={goRef} className="button-primary" href={"/" as Route}>
          {t("go")}
        </Link>
        {first ? (
          <button type="button" className="button-secondary" onClick={() => flow.goTo(first)}>
            {t("skipped")}
          </button>
        ) : null}
      </div>
    </section>
  );
}

function permissionLabels(step: SetupStep, tRoles: ReturnType<typeof useTranslations>): string {
  return step.missing_permissions
    .map((permission) => {
      const key = `permissions.${permission}.label`;
      return tRoles.has(key) ? tRoles(key) : permission;
    })
    .join(", ");
}

/** Kopf und Inhalt eines Schritts (Eyebrow, Titel, Beschreibung, Hinweise zu Recht/Sperre). */
export function SetupStepView({ ctx, index, total }: { ctx: SetupStepContext; index: number; total: number }) {
  const t = useTranslations("setup");
  const tRoles = useTranslations("roles");
  const { step } = ctx;
  const Component = SETUP_STEP_COMPONENTS[step.key];
  return (
    <section className="setup-step" aria-labelledby="setup-step-title">
      <div className="setup-step-head">
        <p className="eyebrow">{t("wizard.step.eyebrow", { group: t(`groups.${step.group}.title`), index, total })}</p>
        <div className="setup-step-badges">
          {step.required ? <Badge variant="warning">{t("wizard.step.required")}</Badge> : null}
          {step.feature_state === "new" ? <Badge variant="info">{t("featureState.new")}</Badge> : null}
          {step.status !== "open" ? <Badge variant={step.status === "done" ? "success" : "neutral"}>{t(`status.${step.status}`)}</Badge> : null}
          <span className="muted setup-step-minutes">{t("wizard.step.minutes", { minutes: step.minutes })}</span>
        </div>
        <h1 id="setup-step-title" className="setup-title" tabIndex={-1}>
          {t(`steps.${step.key}.title`)}
        </h1>
        {step.set_by && step.source === "manual" && step.status === "done" ? <p className="muted">{t("wizard.step.doneBy", { name: step.set_by })}</p> : null}
        {step.status === "done" && step.source === "derived" ? <p className="muted">{t("wizard.step.doneDerived")}</p> : null}
      </div>
      {!step.permitted ? <StatusBanner tone="warning" message={t("wizard.step.needsPermission", { permissions: permissionLabels(step, tRoles) })} /> : null}
      {step.permitted && step.blocked ? (
        <div className="setup-blocked">
          <StatusBanner tone="warning" message={t("wizard.step.blocked")} />
          <button type="button" className="button-secondary" onClick={() => ctx.goTo("avv")}>
            {t("wizard.step.blockedButton")}
          </button>
        </div>
      ) : null}
      {Component && step.permitted && !step.blocked ? <Component key={step.key} ctx={ctx} /> : <BlockedFooter ctx={ctx} />}
    </section>
  );
}

/** Ohne Recht oder vor dem AVV: nur weitergehen. */
function BlockedFooter({ ctx }: { ctx: SetupStepContext }) {
  const t = useTranslations("setup.wizard.step");
  return (
    <div className="setup-step-footer">
      {ctx.back ? (
        <button type="button" className="button-ghost" onClick={ctx.back}>
          {t("back")}
        </button>
      ) : null}
      <span className="setup-step-footer-spacer" />
      <button type="button" className="button-primary" onClick={() => void ctx.advance()}>
        {t("continue")}
      </button>
    </div>
  );
}

export function SetupLaterModal({ open, onClose, done, total }: { open: boolean; onClose: () => void; done: number; total: number }) {
  const t = useTranslations("setup.wizard.laterModal");
  return (
    <Modal open={open} onClose={onClose} title={t("title")}>
      <p>{t("text", { done, total })}</p>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("stay")}
        </button>
        <Link className="button-primary" href={"/" as Route}>
          {t("leave")}
        </Link>
      </div>
    </Modal>
  );
}

export function SetupLockedModal({ step, onClose }: { step: SetupStep | null; onClose: () => void }) {
  const t = useTranslations("setup");
  return (
    <Modal open={step !== null} onClose={onClose} title={step ? t("wizard.lockedModal.title", { step: t(`steps.${step.key}.title`) }) : ""}>
      <p>{step ? t(`steps.${step.key}.desc`) : null}</p>
      <p className="muted">{t("wizard.lockedModal.text")}</p>
      <div className="modal-actions">
        <Link className="button-primary" href={"/tenant-settings/abo" as Route}>
          {t("wizard.lockedModal.open")}
        </Link>
      </div>
    </Modal>
  );
}

export function stepIndex(flow: SetupFlow, key: SetupStepKey): number {
  return flow.steps.findIndex((step) => step.key === key) + 1;
}
