"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { localeConfig, locales } from "@/i18n/locale-config.generated";
import { browserApiFetch } from "@/lib/api/client";

// Vereinssprache und Kanton (Einrichtung 1.11, backend services/tenant_locale.py). Sprachen nur aus
// der generierten Locale-Konfiguration, Kantone übersetzt aus der OpenHolidays-Auswahl des Backends
// (nie fest codiert). Ist die Liste nicht verfügbar, bleibt der gespeicherte Code sichtbar.

type RegionOption = { code: string; short: string; name: string; level: number };
type RegionOptions = { country: string; subdivisions: RegionOption[] };

type Props = {
  language: string;
  region: string;
  onLanguageChange: (value: string) => void;
  onRegionChange: (value: string) => void;
};

export function TenantLocaleRegionFields({ language, region, onLanguageChange, onRegionChange }: Props) {
  const t = useTranslations("tenantSettings.localeRegion");
  const [regions, setRegions] = useState<RegionOption[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const regionCountry = region ? region.slice(0, 2) : "";

  useEffect(() => {
    let cancelled = false;
    const query = regionCountry ? `?country=${encodeURIComponent(regionCountry)}` : "";
    browserApiFetch<RegionOptions>(`/api/integrations/openholidays/options${query}`)
      .then((loaded) => {
        if (cancelled || !loaded) return;
        setRegions(loaded.subdivisions.filter((item) => item.level === 1));
      })
      .catch(() => { if (!cancelled) setLoadFailed(true); });
    return () => { cancelled = true; };
    // Nur einmal laden: die Liste hängt am Land des gespeicherten Kantons
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <>
      <label className="field-stack">
        <span className="field-label">{t("languageLabel")}</span>
        <Select value={language} onChange={(event) => onLanguageChange(event.target.value)}>
          <option value="">{t("languageDefault")}</option>
          {locales.map((code) => (
            <option key={code} value={code}>{localeConfig[code].nativeLabel}</option>
          ))}
        </Select>
        <span className="field-help">{t("languageHelp")}</span>
      </label>
      <div className="field-stack">
        <span className="field-label" id="tenant-region-label">{t("regionLabel")}</span>
        {regions ? (
          <SearchableSelect<RegionOption, string>
            options={regions}
            getId={(option) => option.code}
            getLabel={(option) => option.name}
            value={region || null}
            onChange={(option) => onRegionChange(option?.code ?? "")}
            nullLabel={t("regionNone")}
            placeholder={t("regionNone")}
            searchPlaceholder={t("regionSearch")}
            emptyLabel={t("regionEmpty")}
            triggerProps={{ "aria-labelledby": "tenant-region-label" }}
          />
        ) : (
          <span className="muted">{region || t("regionNone")}</span>
        )}
        <span className="field-help">{loadFailed ? t("regionUnavailable") : t("regionHelp")}</span>
      </div>
    </>
  );
}
