"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { localeConfig, locales, type Locale } from "@/i18n/locale-config.generated";
import { browserApiFetch } from "@/lib/api/client";

// Sprache der Organisation (Einrichtung 1.11, backend services/tenant_locale.py). Sprachen nur aus
// der generierten Locale-Konfiguration. Den Kanton der Organisation gibt es seit 1.12 nicht mehr:
// Feiertags- und Schulferienquellen wählen ihre Region selbst.
// Seit 1.16 gilt sie auch für Dokumente. Eine ältere, abweichende Dokumentsprache (Migration 1350)
// erscheint darunter als Ausnahme «Dokumente in …» und lässt sich nur noch zurücksetzen.

type Props = {
  language: string;
  onLanguageChange: (value: string) => void;
  /** Abweichende Dokumentsprache der Organisation (tenant.document_language), null = keine */
  documentLanguage?: string | null;
  /** Sprungmarke der Einstellungssuche (lib/search/setting-entries.ts) */
  searchAnchor?: string;
};

export function TenantLanguageField({ language, onLanguageChange, documentLanguage = null, searchAnchor }: Props) {
  const t = useTranslations("tenantSettings.localeRegion");
  const showToast = useToast();
  const [exception, setException] = useState<string | null>(documentLanguage);
  const [resetting, setResetting] = useState(false);

  async function resetException() {
    setResetting(true);
    try {
      await browserApiFetch("/api/document-settings", { method: "PATCH", body: JSON.stringify({ language: null }) });
      setException(null);
      showToast(t("documentExceptionReset"), "success");
    } catch {
      showToast(t("documentExceptionResetFailed"), "error");
    } finally {
      setResetting(false);
    }
  }

  const exceptionLabel = exception && exception in localeConfig ? localeConfig[exception as Locale].nativeLabel : exception;
  return (
    <>
      <label className="field-stack" data-search-anchor={searchAnchor}>
        <span className="field-label">{t("languageLabel")}</span>
        <Select value={language} onChange={(event) => onLanguageChange(event.target.value)}>
          <option value="">{t("languageDefault")}</option>
          {locales.map((code) => (
            <option key={code} value={code}>{localeConfig[code].nativeLabel}</option>
          ))}
        </Select>
        <span className="field-help">{t("languageHelp")}</span>
      </label>
      {exception && (
        <div className="tenant-language-exception">
          <span className="field-help">{t("documentException", { language: exceptionLabel ?? exception })}</span>
          <button type="button" className="button-ghost" disabled={resetting} onClick={() => void resetException()}>
            {t("documentExceptionResetAction")}
          </button>
        </div>
      )}
    </>
  );
}
