"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { errorCodeOf, HOLIDAY_ERRORS, KNOWN_ERRORS, type ExternalConnection } from "@/components/settings/external-sources-shared";
import { HolidayPreview, HolidaySelectionFields, useHolidayForm } from "@/components/settings/holiday-sources";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { can } from "@/lib/permissions";

import { SetupCheckList, SetupLinkCard } from "../setup-parts";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

// Import-Dialog erst beim Öffnen laden
const EventImportDialog = dynamic(() => import("@/components/events/event-import-dialog").then((m) => m.EventImportDialog), {
  ssr: false,
});

type Source = "table" | "holidays";

/**
 * Termine (Design «hocX Einrichtung», Schritt «events»): Jahresprogramm aus Excel/CSV (gemeinsamer
 * Termin-Import mit Spaltenzuordnung) und Feiertage/Schulferien (OpenHolidays, Region wählt die
 * Person selbst, gleiche Bausteine wie unter Externe Quellen). eCamp bleibt ein Link: Anmeldung und
 * Lagerwahl brauchen den eigenen Dialog dort.
 */
export function EventsStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.events");
  const tSources = useTranslations("tenantSettings.externalSources");
  const showToast = useToast();
  const canHolidays = can(ctx.session, "integrations.manage");
  const [sources, setSources] = useState<Source[]>(canHolidays ? ["table", "holidays"] : ["table"]);
  const [importOpen, setImportOpen] = useState(false);
  const [imported, setImported] = useState(0);
  const [holidayConnected, setHolidayConnected] = useState<boolean | null>(canHolidays ? null : false);
  const existing = ctx.step.detail?.count ?? 0;

  function errorText(error: unknown, fallback: string): string {
    const code = errorCodeOf(error);
    if (code && HOLIDAY_ERRORS.has(code)) return tSources(`holidays.errors.${code}`);
    if (code && KNOWN_ERRORS.has(code)) return tSources(`errors.${code}`);
    return fallback;
  }

  const wantsHolidays = canHolidays && holidayConnected === false && sources.includes("holidays");
  const holidays = useHolidayForm(null, { active: wantsHolidays, errorText });

  // Gibt es schon eine Feiertags-Verbindung, nichts doppelt anlegen
  useEffect(() => {
    if (!canHolidays) return;
    let active = true;
    browserApiFetch<ExternalConnection[]>("/api/integrations/connections")
      .then((list) => {
        if (!active) return;
        const found = (list ?? []).some((connection) => connection.provider === "openholidays");
        setHolidayConnected(found);
        if (found) setSources((current) => current.filter((source) => source !== "holidays"));
      })
      .catch(() => active && setHolidayConnected(false));
    return () => {
      active = false;
    };
  }, [canHolidays]);

  const options: { value: Source; title: string; description: string; disabled?: boolean }[] = [
    { value: "table", title: t("importTitle"), description: t("importDesc") },
    {
      value: "holidays",
      title: t("holidaysTitle"),
      description: !canHolidays ? t("holidaysNoPermission") : holidayConnected ? t("holidaysConnected") : t("holidaysDesc"),
      disabled: !canHolidays || holidayConnected === true,
    },
  ];

  return (
    <>
      <SetupStepForm
        ctx={ctx}
        nextLabel={sources.length || imported ? t("next") : t("nextWithout")}
        submitDisabled={wantsHolidays && !holidays.valid}
        onSubmit={async () => {
          if (wantsHolidays) {
            try {
              await holidays.save();
              showToast(t("holidaysSaved"), "success");
            } catch (error) {
              holidays.setError(errorText(error, t("holidaysFailed")));
              return false;
            }
          }
          return true;
        }}
      >
        <p className="muted setup-step-intro">{t("intro")}</p>
        {existing > 0 ? <p className="setup-step-fact">{t("existing", { count: existing })}</p> : null}
        <SetupCheckList<Source>
          legend={t("sources")}
          stacked
          values={sources}
          onChange={setSources}
          options={options.map((option) => ({
            ...option,
            extra:
              option.value === "table" && sources.includes("table") ? (
                <div className="setup-inline-actions">
                  <button type="button" className="button-secondary" onClick={() => setImportOpen(true)}>
                    {t("importChoose")}
                  </button>
                  {imported ? <span className="muted">{t("imported", { count: imported })}</span> : null}
                </div>
              ) : option.value === "holidays" && wantsHolidays ? (
                <div className="setup-embedded setup-holidays">
                  <HolidaySelectionFields form={holidays} busy={false} />
                  <HolidayPreview form={holidays} />
                  {holidays.error ? <StatusBanner tone="error" message={holidays.error} /> : null}
                </div>
              ) : null,
          }))}
        />
        <SetupLinkCard title={t("ecampTitle")} description={t("ecampDesc")} href="/tenant-settings/external-sources" label={t("sourcesOpen")} />
        {/* Spezialfelder der Termine (1.12: eigene Seite Einstellungen › Termine) */}
        {can(ctx.session, "settings.manage") ? (
          <SetupLinkCard title={t("fieldsTitle")} description={t("fieldsDesc")} href="/tenant-settings/events" label={t("fieldsOpen")} />
        ) : null}
      </SetupStepForm>
      {importOpen ? (
        <EventImportDialog
          open
          onClose={() => setImportOpen(false)}
          onImported={(events) => {
            setImported((current) => current + events.length);
            setImportOpen(false);
          }}
        />
      ) : null}
    </>
  );
}
