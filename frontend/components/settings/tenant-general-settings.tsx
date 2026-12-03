"use client";

import Link from "next/link";
import type { Route } from "next";
import { ChangeEvent, FormEvent, MutableRefObject, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { initials } from "@/components/protocol/collaboration-presence";
import { domainStatus, TenantDomainRowContent } from "@/components/settings/tenant-domain-row";
import { useTenantDomains } from "@/components/settings/tenant-domains-manager";
import { ProfileSection } from "@/components/settings/profile-section";
import { CopyField } from "@/components/ui/copy-field";
import { useConfirm } from "@/contexts/confirm-context";
import { TenantLocaleRegionFields } from "@/components/settings/tenant-locale-region-fields";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { PROFILE_IMAGE_ACCEPT, profileImageErrorMessage, profileImageProblem } from "@/lib/utils/profile-image";
import { TenantSummary } from "@/types/api";

/** Eingebettet im Einrichtungs-Assistenten: ohne eigenen «Speichern»-Knopf. Gespeichert wird über
 *  `saveRef` («Speichern und weiter» des Schritts), Enter in einem Feld löst `onSubmitRequest` aus. */
export type TenantGeneralEmbedding = {
  saveRef: MutableRefObject<(() => Promise<boolean>) | null>;
  onSubmitRequest: () => void;
  /** false, solange der Name leer ist (Hauptaktion des Schritts gesperrt) */
  onValidChange?: (valid: boolean) => void;
};

type Props = {
  initialTenant: TenantSummary;
  embedded?: TenantGeneralEmbedding;
};

type TenantFormState = {
  name: string;
  profileImage: File | null;
  profileImageUrl: string | null;
  /** Vereinssprache ("" = Standard) und Kanton ("" = keiner), Einrichtung 1.11 */
  defaultLanguage: string;
  regionCode: string;
};

const LOCALE_REGION_ERRORS = new Set(["unsupported_language", "invalid_region"]);

/** Formularzustand und Speichern der Stammdaten - geteilt zwischen Desktop und Mobile. */
export function useTenantGeneralForm(initialTenant: TenantSummary) {
  const t = useTranslations("tenantSettings");
  const tCommon = useTranslations("common");
  const router = useRouter();
  const showToast = useToast();
  const confirm = useConfirm();
  const tenantId = initialTenant.id;

  const [tenantForm, setTenantForm] = useState<TenantFormState>({
    name: initialTenant.name,
    profileImage: null,
    profileImageUrl: initialTenant.profile_image_url,
    defaultLanguage: initialTenant.default_language ?? "",
    regionCode: initialTenant.region_code ?? "",
  });
  const [saving, setSaving] = useState(false);
  const { domains } = useTenantDomains(tenantId);

  /** Speichert die Stammdaten; true = gespeichert oder nichts zu speichern, false = abgebrochen
   *  oder fehlgeschlagen (Meldung als Toast). */
  async function saveTenant({ onlyIfChanged = false }: { onlyIfChanged?: boolean } = {}): Promise<boolean> {
    if (saving) return false;
    const dirty = tenantForm.name.trim() !== initialTenant.name || tenantForm.profileImage !== null || localeRegionChanged(initialTenant, tenantForm);
    if (onlyIfChanged && !dirty) return true;
    if (!tenantForm.name.trim()) return false;
    // Namensänderung hebt die Bestätigung durch hocX auf - vorher fragen statt erst im Toast (Audit 08)
    if (initialTenant.identity_verified && tenantForm.name.trim() !== initialTenant.name) {
      const ok = await confirm({
        message: t("renameRevokesVerificationConfirm"),
        confirmLabel: t("renameConfirmLabel"),
      });
      if (!ok) return false;
    }
    setSaving(true);
    try {
      const formData = new FormData();
      formData.append("name", tenantForm.name);
      formData.append("default_language", tenantForm.defaultLanguage);
      formData.append("region_code", tenantForm.regionCode);
      if (tenantForm.profileImage) {
        formData.append("profile_image", tenantForm.profileImage);
      }
      const updated = await browserApiFetch<TenantSummary>(`/api/tenants/${tenantId}`, {
        method: "PATCH",
        body: formData
      });
      setTenantForm((current) => ({ ...current, profileImage: null, profileImageUrl: updated.profile_image_url }));
      router.refresh();
      // Namensänderung hebt eine Verifizierung durch hocX auf (Prüfseite) - darauf hinweisen
      showToast(updated.identity_verification_revoked ? t("saveSuccessVerificationRevoked") : t("saveSuccess"), updated.identity_verification_revoked ? "info" : "success");
      return true;
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" ? (error.detail as { code?: unknown }).code : null;
      if (typeof code === "string" && LOCALE_REGION_ERRORS.has(code)) {
        showToast(t(`localeRegion.errors.${code}`), "error");
        return false;
      }
      showToast(profileImageErrorMessage(error, tCommon) ?? (error instanceof Error ? error.message : t("saveFailed")), "error");
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function submitTenant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await saveTenant();
  }

  const primaryDomain = domains.find((d) => d.purpose === "app") ?? domains[0] ?? null;

  return { tenantForm, setTenantForm, submitTenant, saveTenant, saving, primaryDomain };
}

/** Sprache oder Kanton gegenüber dem gespeicherten Stand geändert? */
export function localeRegionChanged(initialTenant: TenantSummary, form: { defaultLanguage: string; regionCode: string }): boolean {
  return form.defaultLanguage !== (initialTenant.default_language ?? "") || form.regionCode !== (initialTenant.region_code ?? "");
}

export function TenantGeneralSettings({ initialTenant, embedded }: Props) {
  const t = useTranslations("tenantSettings");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const { tenantForm, setTenantForm, submitTenant, saveTenant, saving, primaryDomain } = useTenantGeneralForm(initialTenant);
  const profileImageInputRef = useRef<HTMLInputElement>(null);
  const nameChanged = tenantForm.name.trim() !== initialTenant.name;
  const dirty = nameChanged || tenantForm.profileImage !== null || localeRegionChanged(initialTenant, tenantForm);
  const valid = Boolean(tenantForm.name.trim());
  // Eingebettet: der Assistent ruft das aktuelle Speichern auf («Speichern und weiter»); ohne
  // Änderung wird nichts gesendet. Nach jedem Rendern neu gesetzt, damit es den aktuellen Stand sieht.
  useEffect(() => {
    if (!embedded) return;
    embedded.saveRef.current = () => saveTenant({ onlyIfChanged: true });
  });
  const onValidChange = embedded?.onValidChange;
  useEffect(() => {
    onValidChange?.(valid);
  }, [onValidChange, valid]);

  return (
    <ProfileSection id="stammdaten" title={t("masterDataEyebrow")} description={t("profile.masterDataDescription")}>
      <form
        className="tenant-profile-form"
        onSubmit={(event) => {
          if (!embedded) return void submitTenant(event);
          event.preventDefault();
          embedded.onSubmitRequest();
        }}
      >
        <div className="tenant-profile-image">
          <div className="identity-avatar tenant-avatar-preview">
            {tenantForm.profileImageUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={tenantForm.profileImageUrl} alt={tenantForm.name} />
            ) : (
              <span>{initials(tenantForm.name || initialTenant.name)}</span>
            )}
          </div>
          <button type="button" className="button-secondary" onClick={() => profileImageInputRef.current?.click()}>
            {t("changeProfileImage")}
          </button>
          <span className="field-help">{tenantForm.profileImage ? tenantForm.profileImage.name : t("profile.profileImageHelp")}</span>
          <input
            ref={profileImageInputRef}
            type="file"
            accept={PROFILE_IMAGE_ACCEPT}
            hidden
            onChange={(event: ChangeEvent<HTMLInputElement>) => {
              const file = event.target.files?.[0] ?? null;
              const problem = file ? profileImageProblem(file) : null;
              if (problem) {
                showToast(tCommon(`profileImage.${problem}`), "error");
                event.target.value = "";
                return;
              }
              setTenantForm((current) => ({ ...current, profileImage: file }));
            }}
          />
        </div>
        <div className="tenant-profile-fields">
          <label className="field-stack">
            <span className="field-label">{t("tenantNameLabel")}</span>
            <input value={tenantForm.name} onChange={(event) => setTenantForm((current) => ({ ...current, name: event.target.value }))} required />
          </label>
          <TenantLocaleRegionFields
            language={tenantForm.defaultLanguage}
            region={tenantForm.regionCode}
            onLanguageChange={(value) => setTenantForm((current) => ({ ...current, defaultLanguage: value }))}
            onRegionChange={(value) => setTenantForm((current) => ({ ...current, regionCode: value }))}
          />
          <div className="field-stack">
            <span className="field-label">{t("tenantIdLabel")}</span>
            <CopyField label={t("tenantIdLabel")} value={initialTenant.id} />
            <span className="field-help">{t("tenantIdHelp")}</span>
          </div>
          {primaryDomain ? (
            <div className="tenant-domain-row">
              <TenantDomainRowContent domain={primaryDomain} />
              <div className="tenant-domain-row-trailing">
                <span className={`record-list-row-dot record-list-row-dot-${domainStatus(primaryDomain, t).variant}`} />
                <Link href={"/tenant-settings/domains" as Route} className="button-secondary button-ghost">{t("profile.domainHintManage")}</Link>
              </div>
            </div>
          ) : (
            <div className="tenant-profile-domain-hint">
              <span className="muted">{t("profile.domainHintNone")}</span>
              <Link href={"/tenant-settings/domains" as Route} className="button-secondary button-ghost">{t("profile.domainHintManage")}</Link>
            </div>
          )}
          {embedded ? null : (
            <div className="table-actions table-actions-start">
              <button type="submit" className="button-primary" disabled={saving || !dirty || !valid}>
                {tCommon("save")}
              </button>
            </div>
          )}
        </div>
      </form>
    </ProfileSection>
  );
}
