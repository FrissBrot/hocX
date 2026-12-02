"use client";

import { useTranslations } from "next-intl";

import type { SetupStep, SetupStepKey } from "@/types/api";

import { SETUP_GROUPS } from "./setup-flow";

/** Statuszeichen in der Leiste (dekorativ; der Status steht zusätzlich als Text daneben). */
function StatusMark({ status, current, locked }: { status: SetupStep["status"]; current: boolean; locked?: boolean }) {
  const kind = locked ? "locked" : status === "done" || status === "not_needed" ? "done" : status === "skipped" ? "skipped" : current ? "current" : "open";
  return <span className={`setup-rail-mark setup-rail-mark-${kind}`} aria-hidden="true" />;
}

/**
 * Leiste des Assistenten: Gruppen mit ihren Schritten als echte Buttons (aria-current="step" am
 * aktuellen Schritt), darunter «Nicht in eurem Abo» (öffnet die Erklärung).
 */
export function SetupRail({
  steps,
  locked,
  currentKey,
  onSelect,
  onLocked,
}: {
  steps: SetupStep[];
  locked: SetupStep[];
  currentKey: SetupStepKey | null;
  onSelect: (key: SetupStepKey) => void;
  onLocked: (step: SetupStep) => void;
}) {
  const t = useTranslations("setup");
  function statusText(step: SetupStep): string | null {
    if (step.status === "done") return t("wizard.rail.done");
    if (step.status === "skipped") return t("wizard.rail.skipped");
    if (step.status === "not_needed") return t("wizard.rail.notNeeded");
    if (step.required) return t("wizard.rail.required");
    return null;
  }
  return (
    <nav className="setup-rail" aria-label={t("wizard.rail.label")}>
      {SETUP_GROUPS.map((group) => {
        const groupSteps = steps.filter((step) => step.group === group);
        if (!groupSteps.length) return null;
        const finished = groupSteps.filter((step) => step.status !== "open").length;
        return (
          <section key={group} className="setup-rail-group">
            <h2 className="setup-rail-group-title">
              <span>{t(`groups.${group}.title`)}</span>
              <span className="setup-rail-count">{finished}/{groupSteps.length}</span>
            </h2>
            <ul>
              {groupSteps.map((step) => {
                const current = step.key === currentKey;
                const status = statusText(step);
                return (
                  <li key={step.key}>
                    <button
                      type="button"
                      className={`setup-rail-step${current ? " setup-rail-step-current" : ""}`}
                      aria-current={current ? "step" : undefined}
                      onClick={() => onSelect(step.key)}
                    >
                      <StatusMark status={step.status} current={current} />
                      <span className="setup-rail-step-text">
                        <span>{t(`steps.${step.key}.title`)}</span>
                        {status ? <span className={`setup-rail-step-sub${step.required && step.status === "open" ? " setup-rail-step-required" : ""}`}>{status}</span> : null}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        );
      })}
      {locked.length ? (
        <section className="setup-rail-group setup-rail-locked">
          <h2 className="setup-rail-group-title">
            <span>{t("wizard.rail.locked")}</span>
          </h2>
          <ul>
            {locked.map((step) => (
              <li key={step.key}>
                <button type="button" className="setup-rail-step" onClick={() => onLocked(step)}>
                  <StatusMark status={step.status} current={false} locked />
                  <span className="setup-rail-step-text">
                    <span>{t(`steps.${step.key}.title`)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </nav>
  );
}
