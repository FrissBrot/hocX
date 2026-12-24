"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { TenantAssistantUsage } from "@/components/assistant/tenant-assistant-usage";
import { PackageRequestPanel } from "@/components/settings/package-request";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, type AssistantTenantSettings } from "@/lib/assistant/api";

/**
 * Reiter «Assistent» von Abo & Nutzung (1.17 B2, PRUEFUNG 4.6): Balken «x von y Fragen»,
 * Zusammensetzung (Abo + Pakete), Aufteilung Hilfe/Daten/Gründlich, Verlauf 6 Monate, gebuchte
 * Pakete, «Paket anfragen» und offene Anfrage. Keine Aufschlüsselung je Person.
 */
export function TenantAssistantTab() {
  const t = useTranslations("tenantSettings.aboAssistant");
  const [settings, setSettings] = useState<AssistantTenantSettings | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<AssistantTenantSettings>(ASSISTANT_API.tenant)
      .then((data) => { if (!cancelled) setSettings(data); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => {
      cancelled = true;
    };
  }, []);

  if (failed) return <StatusBanner tone="error" message={t("loadFailed")} />;
  if (!settings) return <section className="card"><div className="muted">{t("loading")}</div></section>;

  const notBooked = settings.offer_reason === "feature_not_booked";
  return (
    <div className="tenant-abo-stack">
      {notBooked ? <StatusBanner tone="info" message={t("notBooked")} /> : null}
      {!notBooked && !settings.enabled ? (
        <p className="muted">
          {t("disabled")} <Link href="/tenant-settings/assistant">{t("settingsLink")}</Link>
        </p>
      ) : null}
      <section className="card section-stack">
        <TenantAssistantUsage settings={settings} />
      </section>
      {!notBooked ? (
        <section className="card section-stack" aria-labelledby="assistant-packages-title" data-search-anchor="abo-assistant-packages">
          <h2 id="assistant-packages-title" className="section-title">{t("packagesTitle")}</h2>
          <p className="muted">{t("packagesText")}</p>
          <PackageRequestPanel kind="assistant" />
        </section>
      ) : null}
    </div>
  );
}
