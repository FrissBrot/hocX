import { useTranslations } from "next-intl";

// Abschnitt «So sieht Ihr Jahr mit hocX aus»: Zeitleiste eines Arbeitsjahres (Beispiel), jeder
// Schritt nennt nur bestehende Funktionen (Aufgabenpakete je Zyklus, Kalender-Abo, Feiertage,
// Protokoll, Abgabebox, eCamp, Fotos, Freigabelinks, Jahresbericht als PDF, Echtheitsprüfung,
// Rollen). Texte: website.year.*.

export const YEAR_STEPS = ["start", "meetings", "collect", "camp", "closing", "handover"] as const;

export function WebsiteYear() {
  const t = useTranslations("website.year");
  return (
    <ol className="ws-year">
      {YEAR_STEPS.map((key) => (
        <li key={key} className="ws-year-item">
          <span className="ws-eyebrow-small ws-year-when">{t(`steps.${key}.when`)}</span>
          <h3 className="ws-auto-title">{t(`steps.${key}.title`)}</h3>
          <p className="ws-muted">{t(`steps.${key}.text`)}</p>
        </li>
      ))}
    </ol>
  );
}
