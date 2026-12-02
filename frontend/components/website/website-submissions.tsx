import { useTranslations } from "next-intl";

import type { FeatureAvailability } from "@/lib/website/facts";

// Abschnitt «Abgabebox» (Feature abgabebox): Text mit Schutzmassnahmen links, stilisierte
// Upload-Seite rechts (dekorativ, aria-hidden), darunter der Ablauf in vier Schritten. Fakten:
// persönlicher Link ohne Konto, kein Name/keine E-Mail verlangt, Virenprüfung mit Quarantäne vor
// der Ablage, Standort aus Fotos entfernt (ausser ausdrücklich mitgeschickt), Spam-Schutz ohne
// Cookies, Link läuft nach der Frist ab, Abgabe erledigt die Pendenz (legal.json submission-box,
// abgabebox-frontend/messages/*/abgabebox.json).

export const SUBMISSIONS_FEATURE = "abgabebox";

const POINTS = ["point1", "point2", "point3", "point4", "point5"] as const;
const STEPS = ["step1", "step2", "step3", "step4"] as const;

export function WebsiteSubmissions({ availability }: Readonly<{ availability: FeatureAvailability }>) {
  const t = useTranslations("website.submissions");
  return (
    <>
      <div className="ws-tour-panel">
        <div className="ws-tour-copy">
          <p className="ws-lead">{t("text")}</p>
          {availability.kind === "plan" ? <span className="ws-chip ws-chip-info">{t("availableFrom", { plan: availability.plan })}</span> : null}
          {availability.kind === "addon" ? <span className="ws-chip ws-chip-info">{t("addon")}</span> : null}
          <ul className="ws-checklist">
            {POINTS.map((point) => (
              <li key={point}>
                <span className="ws-check" aria-hidden="true">
                  ✓
                </span>
                <span>{t(point)}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="ws-tour-visual" aria-hidden="true">
          <div className="ws-tour-stack">
            <div className="ws-ui">
              <div className="ws-ui-head ws-mono ws-muted ws-small">{t("mock.url")}</div>
              <div className="ws-ui-pad ws-ui-stack">
                <span className="ws-eyebrow-small">{t("mock.org")}</span>
                <strong className="ws-serif ws-ui-title">{t("mock.title")}</strong>
                <span className="ws-muted ws-small">{t("mock.meta")}</span>
                <div className="ws-dropzone">{t("mock.drop")}</div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-mono ws-small">{t("mock.file1")}</span>
                  <span className="ws-chip ws-chip-ok">{t("mock.file1Status")}</span>
                </div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-mono ws-small">{t("mock.file2")}</span>
                  <span className="ws-chip ws-chip-info">{t("mock.file2Status")}</span>
                </div>
                <div className="ws-ui-row ws-ui-row-between">
                  <span className="ws-mono ws-small">{t("mock.file3")}</span>
                  <span className="ws-chip ws-chip-ok">{t("mock.file3Status")}</span>
                </div>
              </div>
            </div>
            <div className="ws-facts ws-facts-two">
              <div className="ws-fact">
                <span className="ws-muted ws-small">{t("mock.received")}</span>
                <strong className="ws-fact-big">{t("mock.receivedValue")}</strong>
                <span className="ws-progress">
                  <span className="ws-progress-bar ws-progress-78" />
                </span>
              </div>
              <div className="ws-fact">
                <span className="ws-chip ws-chip-ok">{t("mock.todoDone")}</span>
                <span className="ws-small">{t("mock.todoDoneText")}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <ol className="ws-flow">
        {STEPS.map((step, index) => (
          <li key={step} className="ws-flow-step">
            <span className="ws-num">{String(index + 1).padStart(2, "0")}</span>
            <h3 className="ws-auto-title">{t(`${step}Title`)}</h3>
            <p className="ws-muted">{t(`${step}Text`)}</p>
          </li>
        ))}
      </ol>
    </>
  );
}
