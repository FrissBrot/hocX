"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { HelpPopover } from "@/components/ui/help-popover";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

const API = "/api/finance-settings";
const MAX_LENGTH = 20;

/**
 * Einstellungen › Finanzen (1.12, vorher im Organisationsprofil): eine Währung für alle Konten und
 * Bussen der Organisation (tenant.finance_currency). Speichern setzt sie bei allen Konten gleich mit;
 * Beträge werden nicht umgerechnet. Nur für den angemeldeten Mandanten (die API kennt keinen
 * Mandanten-Parameter). `readOnly`: Feature finance nur noch lesend (Backend 403 feature_read_only).
 */
export function FinanceCurrencySettings({ initialCurrency, readOnly = false }: { initialCurrency: string; readOnly?: boolean }) {
  const t = useTranslations("tenantSettings.finance");
  const tCommon = useTranslations("common");
  const tTenant = useTranslations("tenantSettings");
  const router = useRouter();
  const showToast = useToast();
  const [saved, setSaved] = useState(initialCurrency);
  const [currency, setCurrency] = useState(initialCurrency);
  const [saving, setSaving] = useState(false);
  const value = currency.trim();
  const valid = value !== "" && value.length <= MAX_LENGTH;
  const dirty = value !== saved;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (readOnly || !valid || saving || !dirty) return;
    setSaving(true);
    try {
      const result = await browserApiFetch<{ currency: string }>(API, { method: "PATCH", body: JSON.stringify({ currency: value }) });
      setSaved(result.currency);
      setCurrency(result.currency);
      showToast(t("saved", { currency: result.currency }), "success");
      router.refresh();
    } catch (error) {
      // Fremdwährungskonto trägt die Währung schon (1.13): eigene Meldung statt Backend-Text
      const detail = (error as { detail?: unknown } | null)?.detail;
      const code = detail && typeof detail === "object" && "code" in detail ? String((detail as { code: unknown }).code) : "";
      showToast(code === "currency_in_use" ? t("currencyInUse") : error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ProfileSection id="currencies" title={t("currencyLabel")} description={tTenant("profile.financeDescription")}>
      <form className="grid tenant-profile-narrow" onSubmit={submit}>
        <label className="field-stack">
          <span className="field-label">
            {t("currencyLabel")}{" "}
            <HelpPopover topic={t("currencyLabel")} docs={{ page: "einstellungen" }}>
              {t("currencyHelpPopover")}
            </HelpPopover>
          </span>
          <input value={currency} maxLength={MAX_LENGTH} onChange={(event) => setCurrency(event.target.value)} readOnly={readOnly} required />
          <span className="field-help">{t("currencyHelp")}</span>
        </label>
        {readOnly ? null : (
          <div className="table-actions table-actions-start">
            <button type="submit" className="button-primary" disabled={saving || !valid || !dirty}>
              {tCommon("save")}
            </button>
            <span className="muted tenant-profile-dirty" role="status">{dirty ? tTenant("profile.unsavedChanges") : ""}</span>
          </div>
        )}
      </form>
    </ProfileSection>
  );
}
