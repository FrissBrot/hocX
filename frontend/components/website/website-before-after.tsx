import { useTranslations } from "next-intl";

// Abschnitt «Vorher – nachher» der Website: typische Situationen aus dem Vereinsalltag, links wie es
// ohne hocX läuft, rechts mit hocX. Nur Text (keine Mockups), Texte: website.beforeAfter.*.
// Jede Aussage unter «Mit hocX» beschreibt eine bestehende Funktion (Analyse:
// audit-reports/plans/2026-11-30-website-marketing-analyse.md, Abschnitt 2).

export const BEFORE_AFTER_ITEMS = ["protocol", "todos", "fines", "photos", "handover"] as const;

export function WebsiteBeforeAfter() {
  const t = useTranslations("website.beforeAfter");
  return (
    <ul className="ws-ba-list">
      {BEFORE_AFTER_ITEMS.map((key) => (
        <li key={key} className="ws-ba-row">
          <h3 className="ws-h3 ws-ba-title">{t(`items.${key}.title`)}</h3>
          <div className="ws-ba-cell">
            <span className="ws-eyebrow-small">{t("before")}</span>
            <p className="ws-muted">{t(`items.${key}.before`)}</p>
          </div>
          <div className="ws-ba-cell ws-ba-after">
            <span className="ws-eyebrow-small ws-ba-after-label">{t("after")}</span>
            <p>{t(`items.${key}.after`)}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}
