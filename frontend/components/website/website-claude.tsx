import { useTranslations } from "next-intl";

import type { FeatureAvailability } from "@/lib/website/facts";

// Abschnitt «Vereinsdaten mit Claude nutzen» (Claude-Zugriff, Feature claude_access, seit 1.8).
// Aufbau wie ein Reiter der Produkt-Tour: Text mit Checkliste links, stilisierte Oberfläche rechts
// (dekorativ, aria-hidden). Markenrecht: «Claude» nur als Name im Text, kein Logo - neutrales
// Kürzel wie bei den Cloud-Quellen im Import-Reiter. Ob und ab welchem Abo enthalten, kommt aus dem
// Preiskatalog (DB); ist das Feature (noch) keinem Abo zugeordnet, steht kein Hinweis da.
// Fakten: backend/app/claude_access (nur Leserechte ∩ eigene Rechte, nur abgeschlossene Protokolle,
// Namen standardmässig maskiert, Fotos ohne Ort/Kamera), CHANGELOG [1.8.0].

const POINTS = ["point1", "point2", "point3", "point4"] as const;
const FACTS = ["Areas", "Names", "Expiry"] as const;
const MORE_QUESTIONS = ["question2", "question3"] as const;

export const CLAUDE_FEATURE = "claude_access";

export function WebsiteClaude({ availability }: Readonly<{ availability: FeatureAvailability }>) {
  const t = useTranslations("website.claude");
  return (
    <div className="ws-tour-panel ws-claude-panel">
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
            <div className="ws-ui-head ws-ui-row ws-ui-row-between">
              <span className="ws-ui-row">
                <span className="ws-source-logo ws-claude-logo">Cl</span>{/* i18n-ok: neutrales Kürzel im Mockup, kein Logo */}
                <strong>Claude</strong>{/* i18n-ok: Produktname im Mockup */}
              </span>
              <span className="ws-ui-row">
                <span className="ws-chip ws-chip-ok">{t("mock.connected")}</span>
                <span className="ws-chip ws-chip-mute">{t("mock.readOnly")}</span>
              </span>
            </div>
            <div className="ws-ui-pad ws-claude-chat">
              <span className="ws-claude-question">{t("mock.question1")}</span>
              <span className="ws-claude-answer">
                <span className="ws-ui-text">{t("mock.answer1")}</span>
                <span className="ws-muted ws-small">{t("mock.source1")}</span>
              </span>
            </div>
            <div className="ws-ui-foot ws-ui-stack">
              <span className="ws-eyebrow-small">{t("mock.moreQuestions")}</span>
              {MORE_QUESTIONS.map((key) => (
                <span key={key} className="ws-side-card ws-small">
                  {t(`mock.${key}`)}
                </span>
              ))}
            </div>
          </div>
          <div className="ws-facts">
            {FACTS.map((key) => (
              <div key={key} className="ws-fact">
                <div className="ws-muted ws-small">{t(`mock.fact${key}`)}</div>
                <strong>{t(`mock.fact${key}Value`)}</strong>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
