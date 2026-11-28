"use client";

import { useTranslations } from "next-intl";

import { WIZARD_STEPS, type WizardStep } from "@/lib/files/file-import";

type Props = {
  step: WizardStep;
  /** Unterzeile je Hauptschritt (Zustand in Worten). */
  subtitles: Record<WizardStep, string>;
  /** Unterschritte der Cloud-Quelle (nur im Schritt «Quelle»), sonst null. */
  subSteps: { labels: string[]; current: number } | null;
};

/** Schritt-Leiste des Import-Assistenten: vier Hauptschritte, bei Cloud-Quellen zusätzlich die
 *  Unterschritte bis zum Auflisten. Der aktuelle Schritt trägt aria-current="step". */
export function ImportStepBar({ step, subtitles, subSteps }: Props) {
  const t = useTranslations("fileImport");
  const current = WIZARD_STEPS.indexOf(step);
  return (
    <nav className="file-import-steps-card" aria-label={t("steps.label")}>
      <ol className="file-import-steps">
        {WIZARD_STEPS.map((entry, index) => {
          const state = index < current ? "done" : index === current ? "current" : "next";
          return (
            <li key={entry} className={`file-import-step file-import-step-${state}`} aria-current={state === "current" ? "step" : undefined}>
              <span className="file-import-step-number" aria-hidden="true">
                {state === "done" ? "✓" /* i18n-ok: Symbol */ : index + 1}
              </span>
              <span className="file-import-step-text">
                <span className="file-import-step-label">
                  {t(`steps.${entry}`)}
                  {state === "done" ? <span className="visually-hidden"> ({t("steps.done")})</span> : null}
                </span>
                <span className="file-import-step-sub">{subtitles[entry]}</span>
              </span>
              <span className="file-import-step-line" aria-hidden="true" />
            </li>
          );
        })}
      </ol>
      {subSteps ? (
        <div className="file-import-substeps">
          <span className="file-import-substeps-label" id="file-import-substeps-label">{t("steps.sourceLabel")}</span>
          <ol className="file-import-substeps-list" aria-labelledby="file-import-substeps-label">
            {subSteps.labels.map((label, index) => {
              const state = index < subSteps.current ? "done" : index === subSteps.current ? "current" : "next";
              return (
                <li key={label} className={`file-import-substep file-import-substep-${state}`} aria-current={state === "current" ? "step" : undefined}>
                  <span aria-hidden="true">{state === "done" ? "✓" /* i18n-ok: Symbol */ : index + 1}</span>
                  {label}
                  {state === "done" ? <span className="visually-hidden"> ({t("steps.done")})</span> : null}
                </li>
              );
            })}
          </ol>
        </div>
      ) : null}
    </nav>
  );
}
