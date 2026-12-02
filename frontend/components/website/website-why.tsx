import { useTranslations } from "next-intl";

import { WebsiteIcon, type WebsiteIconName } from "./website-icon";

// Landing Page v3: Faktenleiste unter dem Hero und Abschnitt «Warum hocX» (Heute → Mit hocX).
// «Heute» ist eine Illustration (verstreute Karten) mit einer Beschreibung für Screenreader
// (role="img" + aria-label), «Mit hocX» eine echte Liste; die Statuschips daneben sind Beispielwerte
// und deshalb aria-hidden. Jede Zeile unter «Mit hocX» beschreibt eine bestehende Funktion.

export const CHAOS_ITEMS = [
  { key: "word", logo: "W", tone: "info" }, // i18n-ok: Kürzel im Mockup
  { key: "mail", logo: "@", tone: "mute" }, // i18n-ok: Kürzel im Mockup
  { key: "chat", logo: "Ch", tone: "ok" }, // i18n-ok: Kürzel im Mockup
  { key: "excel", logo: "X", tone: "teal" }, // i18n-ok: Kürzel im Mockup
  { key: "photos", logo: "Ft", tone: "warn" }, // i18n-ok: Kürzel im Mockup
] as const;

export const CALM_ITEMS: readonly { key: string; icon: WebsiteIconName; tone: string }[] = [
  { key: "protocol", icon: "doc", tone: "ok" },
  { key: "todos", icon: "todo", tone: "info" },
  { key: "events", icon: "cal", tone: "mute" },
  { key: "finance", icon: "cash", tone: "mute" },
  { key: "photos", icon: "photo", tone: "mute" },
];

export function WebsiteFacts({ days, languageCount, languageNames }: Readonly<{ days: number; languageCount: number; languageNames: string }>) {
  const t = useTranslations("website.facts");
  const facts: { key: string; icon: WebsiteIconName; title: string; text: string }[] = [
    { key: "place", icon: "doc", title: t("placeTitle"), text: t("placeText") },
    { key: "trial", icon: "gift", title: t("trialTitle", { days }), text: t("trialText") },
    { key: "server", icon: "server", title: t("serverTitle"), text: t("serverText") },
    { key: "languages", icon: "lang", title: t("languagesTitle", { count: languageCount }), text: languageNames },
  ];
  return (
    <section className="ws-container ws-facts-strip" aria-label={t("label")}>
      <ul className="ws-facts-list">
        {facts.map((fact) => (
          <li key={fact.key} className="ws-facts-item">
            <span className="ws-icon-tile">
              <WebsiteIcon name={fact.icon} />
            </span>
            <span className="ws-ui-stack ws-facts-text">
              <strong>{fact.title}</strong>
              <span className="ws-muted">{fact.text}</span>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function WebsiteWhy() {
  const t = useTranslations("website.why");
  return (
    <div className="ws-why">
      <div className="ws-card ws-why-chaos" role="img" aria-label={t("todayLabel")}>
        <span className="ws-eyebrow-small">{t("today")}</span>
        {CHAOS_ITEMS.map((item) => (
          <span key={item.key} className={`ws-chaos-card ws-chaos-${item.key}`}>
            <span className={`ws-app-logo ws-app-logo-${item.tone}`}>{item.logo}</span>
            <span className="ws-ui-stack ws-chaos-text">
              <span className="ws-muted ws-small">{t(`chaos.${item.key}.app`)}</span>
              <span>{t(`chaos.${item.key}.text`)}</span>
            </span>
          </span>
        ))}
      </div>
      <span className="ws-why-arrow" aria-hidden="true">
        <WebsiteIcon name="arrow" />
      </span>
      <div className="ws-ui ws-why-calm">
        <div className="ws-ui-row ws-ui-row-between">
          <h3 className="ws-eyebrow-small ws-why-calm-title">{t("withHocx")}</h3>
          <span className="ws-chip ws-chip-ok" aria-hidden="true">
            {t("connected")}
          </span>
        </div>
        <ul className="ws-why-list">
          {CALM_ITEMS.map((item) => (
            <li key={item.key} className="ws-why-row">
              <span className="ws-icon-tile ws-icon-tile-soft">
                <WebsiteIcon name={item.icon} />
              </span>
              <span className="ws-ui-stack ws-why-text">
                <strong>{t(`calm.${item.key}.title`)}</strong>
                <span className="ws-muted ws-small">{t(`calm.${item.key}.text`)}</span>
              </span>
              <span className={`ws-chip ws-chip-${item.tone}`} aria-hidden="true">
                {t(`calm.${item.key}.status`)}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
