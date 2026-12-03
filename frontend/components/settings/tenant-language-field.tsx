"use client";

import { useTranslations } from "next-intl";

import { Select } from "@/components/ui/select";
import { localeConfig, locales } from "@/i18n/locale-config.generated";

// Sprache der Organisation (Einrichtung 1.11, backend services/tenant_locale.py). Sprachen nur aus
// der generierten Locale-Konfiguration. Den Kanton der Organisation gibt es seit 1.12 nicht mehr:
// Feiertags- und Schulferienquellen wählen ihre Region selbst.

type Props = {
  language: string;
  onLanguageChange: (value: string) => void;
};

export function TenantLanguageField({ language, onLanguageChange }: Props) {
  const t = useTranslations("tenantSettings.localeRegion");
  return (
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
  );
}
