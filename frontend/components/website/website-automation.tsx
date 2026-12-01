import { useTranslations } from "next-intl";

import type { FeatureCode } from "@/lib/features.generated";
import type { FeatureAvailability } from "@/lib/website/facts";

// Abschnitt «Automatisch erledigt»: je Automatik eine Kachel «Wenn … – dann …». Fakten:
// Protokollvorlage (Termine, Pendenzen, Kontostand, Anwesenheit), Aufgabenpakete (task_packages,
// je Zyklus, Verantwortliche aus Listen), Job «Aufgaben-Erinnerungen» (3 Tage vor / nach der Frist),
// Anwesenheitsbussen und Bussenkonto (finance), Pendenzen-Bussen mit «Busse droht» (todo_fines),
// Kalender-Abo/Apple Erinnerungen, Verbindungen «Feiertage & Schulferien» und eCamp, Foto-Zuordnung
// über die Aufnahmezeit (Abgabe erledigt Pendenz steht im Abschnitt Abgabebox). Ist ein Feature laut Katalog nicht
// buchbar, fällt die Kachel weg (Auswertung in page.tsx).

export const AUTOMATION_ITEMS: readonly { key: string; feature?: FeatureCode }[] = [
  { key: "protocol" },
  { key: "packages", feature: "task_packages" },
  { key: "reminders" },
  { key: "attendanceFines", feature: "finance" },
  { key: "todoFines", feature: "todo_fines" },
  { key: "calendar" },
  { key: "holidays" },
  { key: "ecamp" },
  { key: "photos" },
];

export function WebsiteAutomation({ availability }: Readonly<{ availability: Partial<Record<string, FeatureAvailability>> }>) {
  const t = useTranslations("website.automation");
  const items = AUTOMATION_ITEMS.filter((item) => availability[item.key]?.kind !== "unavailable");
  return (
    <ul className="ws-auto-grid">
      {items.map((item) => {
        const available = availability[item.key];
        return (
          <li key={item.key} className="ws-card ws-auto-item">
            <h3 className="ws-auto-title">{t(`items.${item.key}.title`)}</h3>
            <div className="ws-auto-rule">
              <span className="ws-auto-rule-line">
                <span className="ws-chip ws-chip-mute">{t("when")}</span>
                <span>{t(`items.${item.key}.when`)}</span>
              </span>
              <span className="ws-auto-rule-line">
                <span className="ws-chip ws-chip-info">{t("then")}</span>
                <span>{t(`items.${item.key}.then`)}</span>
              </span>
            </div>
            {available?.kind === "plan" ? <span className="ws-chip ws-chip-info">{t("availableFrom", { plan: available.plan })}</span> : null}
            {available?.kind === "addon" ? <span className="ws-chip ws-chip-info">{t("addon")}</span> : null}
          </li>
        );
      })}
    </ul>
  );
}
