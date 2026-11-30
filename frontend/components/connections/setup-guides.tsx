"use client";

import { useTranslations } from "next-intl";

import { GuideIllustration, type GuideArt } from "@/components/connections/guide-illustration";
import { Tabs } from "@/components/ui/tabs";
import type { CalDavDevice } from "@/lib/caldav";

/**
 * Bebilderte Schritt-für-Schritt-Anleitungen (Plan «Bedienbarkeit»): je Gerät für die Erinnerungen-
 * Liste und je Anbieter für das Kalender-Abo. Gleicher Inhalt wie docs-site/docs/benutzer/erinnerungen.md.
 */

const REMINDER_STEPS: Record<CalDavDevice, GuideArt[]> = {
  iphone: ["phone-download", "phone-allow", "phone-settings", "phone-install", "phone-list"],
  mac: ["laptop-qr", "laptop-settings", "laptop-list"],
  other: ["phone-account", "phone-settings", "phone-list"],
};

const CALENDAR_STEPS: Record<"apple" | "google" | "outlook", GuideArt[]> = {
  apple: ["phone-calendar", "phone-allow", "phone-calendar"],
  google: ["laptop-calendar", "phone-allow", "phone-settings"],
  outlook: ["laptop-calendar", "laptop-settings", "laptop-calendar"],
};

function StepList({ arts, text }: { arts: GuideArt[]; text: (index: number) => string }) {
  return (
    <ol className="connections-guide-steps">
      {arts.map((art, index) => (
        <li key={index} className="connections-guide-step">
          <GuideIllustration art={art} />
          <div className="connections-guide-step-text">
            <span className="connections-guide-step-number" aria-hidden="true">
              {index + 1}
            </span>
            <span>{text(index + 1)}</span>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function RemindersGuide({ device }: { device: CalDavDevice }) {
  const t = useTranslations("connections.guides.reminders");
  return <StepList arts={REMINDER_STEPS[device]} text={(step) => t(`${device}.step${step}`)} />;
}

export function CalendarGuide({ mobile = false }: { mobile?: boolean }) {
  const t = useTranslations("connections.guides.calendar");
  const providers = ["apple", "google", "outlook"] as const;
  return (
    <section className={`${mobile ? "mobile-card" : "section-card"} connections-card connections-guide`} aria-labelledby="connections-calendar-guide-title">
      <h2 id="connections-calendar-guide-title" className="connections-card-title">
        {t("title")}
      </h2>
      <Tabs
        tabs={providers.map((provider) => ({
          id: provider,
          label: t(`${provider}.label`),
          content: (
            <div className="connections-guide-panel">
              <StepList arts={CALENDAR_STEPS[provider]} text={(step) => t(`${provider}.step${step}`)} />
            </div>
          ),
        }))}
      />
      <p className="field-help">{t("readOnly")}</p>
    </section>
  );
}
