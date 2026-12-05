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
import { TenantLanguageField } from "@/components/settings/tenant-language-field";
import { TenantNameField } from "@/components/settings/tenant-name-field";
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
  /** Kontaktadresse des Supports für den verifizierten Namen (Server: WEBSITE_CONTACT_EMAIL) */
  supportEmail?: string | null;
};

type TenantFormState = {
  name: string;
  profileImage: File | null;
  profileImageUrl: string | null;
  /** Sprache der Organisation ("" = Standard), Einrichtung 1.11 */
  defaultLanguage: string;
};

const LOCALE_ERRORS = new Set(["unsupported_language"]);
/** 409 des Backends: verifizierter Name, ändern nur über den Support (1.12) */
const NAME_LOCKED_ERROR = "tenant_name_verified";

/** Formularzustand und Speichern der Stammdaten - geteilt zwischen Desktop und Mobile. */
export function useTenantGeneralForm(initialTenant: TenantSummary) {
  const t = useTranslations("tenantSettings");
  const tCommon = useTranslations("common");
  const router = useRouter();
  const showToast = useToast();
  const tenantId = initialTenant.id;
  const nameLocked = Boolean(initialTenant.identity_verified);

  const [tenantForm, setTenantForm] = useState<TenantFormState>({
    name: initialTenant.name,
    profileImage: null,
    profileImageUrl: initialTenant.profile_image_url,
    defaultLanguage: initialTenant.default_language ?? "",
  });
  const [saving, setSaving] = useState(false);
  const { domains } = useTenantDomains(tenantId);

  /** Speichert die Stammdaten; true = gespeichert oder nichts zu speichern, false = abgebrochen
   *  oder fehlgeschlagen (Meldung als Toast). */
  async function saveTenant({ onlyIfChanged = false }: { onlyIfChanged?: boolean } = {}): Promise<boolean> {
    if (saving) return false;
    if (onlyIfChanged && !tenantFormDirty(initialTenant, tenantForm)) return true;
    if (!tenantForm.name.trim()) return false;
    setSaving(true);
    try {
      const formData = new FormData();
      // Verifizierter Name: nicht mitschicken (das Backend lehnt jede Änderung ab)
      if (!nameLocked) formData.append("name", tenantForm.name.trim());
      formData.append("default_language", tenantForm.defaultLanguage);
      if (tenantForm.profileImage) {
        formData.append("profile_image", tenantForm.profileImage);
      }
      const updated = await browserApiFetch<TenantSummary>(`/api/tenants/${tenantId}`, {
        method: "PATCH",
        body: formData
      });
      setTenantForm((current) => ({ ...current, profileImage: null, profileImageUrl: updated.profile_image_url }));
      router.refresh();
      showToast(t("saveSuccess"), "success");
      return true;
    } catch (error) {
      const code = error instanceof ApiError && error.detail && typeof error.detail === "object" ? (error.detail as { code?: unknown }).code : null;
      if (typeof code === "string" && LOCALE_ERRORS.has(code)) {
        showToast(t(`localeRegion.errors.${code}`), "error");
        return false;
      }
      if (code === NAME_LOCKED_ERROR) {
        showToast(t("profile.verifiedNameLocked"), "error");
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

  /** Logo der Organisation entfernen (DELETE /api/tenants/{id}/profile-image); ein gewähltes,
   *  noch nicht gespeichertes Bild wird nur verworfen. */
  async function removeProfileImage(): Promise<void> {
    if (tenantForm.profileImage) {
      setTenantForm((current) => ({ ...current, profileImage: null }));
      return;
    }
    if (saving) return;
    setSaving(true);
    try {
      const updated = await browserApiFetch<TenantSummary>(`/api/tenants/${tenantId}/profile-image`, { method: "DELETE" });
      setTenantForm((current) => ({ ...current, profileImage: null, profileImageUrl: updated.profile_image_url }));
      router.refresh();
      showToast(t("profile.profileImageRemoved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  const dirty = tenantFormDirty(initialTenant, tenantForm);
  return { tenantForm, setTenantForm, submitTenant, saveTenant, saving, primaryDomain, nameLocked, dirty, removeProfileImage };
}

/** Sprache gegenüber dem gespeicherten Stand geändert? */
export function languageChanged(initialTenant: TenantSummary, form: { defaultLanguage: string }): boolean {
  return form.defaultLanguage !== (initialTenant.default_language ?? "");
}

/** Ungespeicherte Änderungen (Name, Logo, Sprache) - Hinweis neben «Speichern» (Design). */
export function tenantFormDirty(initialTenant: TenantSummary, form: TenantFormState): boolean {
  return form.name.trim() !== initialTenant.name || form.profileImage !== null || languageChanged(initialTenant, form);
}

export function TenantGeneralSettings({ initialTenant, embedded, supportEmail }: Props) {
  const t = useTranslations("tenantSettings");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const { tenantForm, setTenantForm, submitTenant, saveTenant, saving, primaryDomain, nameLocked, dirty, removeProfileImage } = useTenantGeneralForm(initialTenant);
  const profileImageInputRef = useRef<HTMLInputElement>(null);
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
          {tenantForm.profileImageUrl || tenantForm.profileImage ? (
            <button type="button" className="button-ghost" disabled={saving} onClick={() => void removeProfileImage()}>
              {t("profile.removeProfileImage")}
            </button>
          ) : null}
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
          <TenantNameField
            value={tenantForm.name}
            onChange={(value) => setTenantForm((current) => ({ ...current, name: value }))}
            verified={nameLocked}
            supportEmail={supportEmail}
          />
          <TenantLanguageField
            language={tenantForm.defaultLanguage}
            onLanguageChange={(value) => setTenantForm((current) => ({ ...current, defaultLanguage: value }))}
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
              <span className="muted tenant-profile-dirty" role="status">{dirty ? t("profile.unsavedChanges") : ""}</span>
            </div>
          )}
        </div>
      </form>
    </ProfileSection>
  );
}
