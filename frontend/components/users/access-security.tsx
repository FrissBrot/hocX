"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { WhoMissingLink } from "@/components/users/who-missing-link";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { roleName } from "@/lib/permissions";
import { formatDateTime } from "@/lib/utils/format";
import type { RoleRead, TenantMfaPolicy } from "@/types/api";

/** Zugriff › Sicherheit: MFA-Regeln der Organisation. Die Pflicht bei Administrationsrechten ist
 * fest (Katalog), «MFA für alle Logins» schaltet der Admin (tenant.require_mfa, access.manage). */
export function AccessSecurity({ initialPolicy, roles = [], initialFourEyes = null }: {
  initialPolicy: TenantMfaPolicy | null;
  /** Rollen der Organisation für die Passkey-Pflicht je Rolle (1.13) */
  roles?: RoleRead[];
  /** Vier-Augen-Prinzip (Migration 0191); null = keine Berechtigung (settings.manage) */
  initialFourEyes?: boolean | null;
}) {
  const t = useTranslations("users");
  const tNav = useTranslations("nav");
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const confirm = useConfirm();
  const [policy, setPolicy] = useState(initialPolicy);
  const [busy, setBusy] = useState(false);
  const [fourEyes, setFourEyes] = useState(initialFourEyes);
  const locale = useLocale();

  // Notweg (1.15): Einrichtungslink neu senden bzw. geplante Rücksetzung durch den Support abbrechen
  async function resetAction(userId: string, suffix: "passkey-reset-link" | "support-reset/cancel", success: string) {
    setBusy(true);
    try {
      await browserApiFetch(`/api/users/${userId}/mfa/${suffix}`, { method: "POST" });
      setPolicy(await browserApiFetch<TenantMfaPolicy>("/api/users/mfa-policy"));
      showToast(t(success), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function toggleFourEyes(next: boolean) {
    if (fourEyes === null || busy) return;
    setBusy(true);
    try {
      const saved = await browserApiFetch<{ four_eyes_protocols: boolean }>("/api/users/protocol-policy", {
        method: "PUT",
        body: JSON.stringify({ four_eyes_protocols: next }),
      });
      setFourEyes(saved?.four_eyes_protocols ?? next);
      showToast(t(next ? "security.fourEyesOn" : "security.fourEyesOff"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  // Passkey-Pflicht (1.13, Bedrohungsmodell TM-01): für alle Logins und/oder gewählte Rollen. Jede
  // Änderung verlangt eine frische Anmeldung (Step-up-Dialog über browserApiFetch) und wird auditiert.
  async function savePasskeyPolicy(requirePasskey: boolean, roleIds: string[]) {
    if (!policy || busy) return;
    const tightening = (requirePasskey && !policy.require_passkey)
      || roleIds.some((id) => !(policy.passkey_role_ids ?? []).includes(id));
    if (tightening) {
      const ok = await confirm({
        title: t("security.passkeyConfirmTitle"),
        message: t("security.passkeyConfirmMessage"),
        confirmLabel: t("security.passkeyConfirm"),
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const saved = await browserApiFetch<TenantMfaPolicy>("/api/users/passkey-policy", {
        method: "PUT",
        body: JSON.stringify({ require_passkey: requirePasskey, role_ids: roleIds }),
      });
      setPolicy(saved);
      showToast(t("security.passkeySaved"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(next: boolean) {
    if (!policy || busy) return;
    if (next) {
      const ok = await confirm({
        title: t("security.enableConfirmTitle"),
        message: t("security.enableConfirmMessage", { count: policy.logins_without_mfa }),
        confirmLabel: t("security.enableConfirm"),
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const saved = await browserApiFetch<TenantMfaPolicy>("/api/users/mfa-policy", {
        method: "PUT",
        body: JSON.stringify({ require_mfa: next }),
      });
      setPolicy(saved);
      showToast(next ? t("security.enabledToast") : t("security.disabledToast"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("security.title")}</h1>
          <p className="muted">{t("security.description")}</p>
        </div>
      </div>

      <div className="profile-toggle">
        <span className="profile-toggle-text">
          <span>{t("security.adminTitle")}</span>
          <span className="field-help">{t("security.adminHelp")}</span>
        </span>
        <Badge variant="info">{t("security.alwaysRequired")}</Badge>
      </div>

      {policy ? (
        <>
          <label className="profile-toggle">
            <span className="profile-toggle-text">
              <span>{t("security.allTitle")}</span>
              <span className="field-help">{t("security.allHelp")}</span>
            </span>
            <input
              type="checkbox"
              role="switch"
              checked={policy.require_mfa}
              disabled={busy}
              onChange={(event) => void toggle(event.target.checked)}
            />
            <span className="album-picker-switch-track" aria-hidden="true" />
          </label>
          {policy.logins_without_mfa > 0 ? (
            <StatusBanner
              tone={policy.require_mfa ? "warning" : "neutral"}
              message={t(policy.require_mfa ? "security.missingRequired" : "security.missingOptional", {
                count: policy.logins_without_mfa,
                total: policy.logins_total,
              })}
            />
          ) : (
            <span className="field-help">{t("security.allHaveMfa", { total: policy.logins_total })}</span>
          )}
          <WhoMissingLink kind="mfa" count={policy.mfa_missing_user_ids?.length ?? 0} />
        </>
      ) : (
        <StatusBanner tone="error" message={t("security.loadFailed")} />
      )}
      {policy ? (
        <section className="grid" aria-labelledby="access-security-passkey">
          <h2 id="access-security-passkey" className="section-title">{t("security.passkeyTitle")}</h2>
          <p className="field-help">{t("security.passkeyIntro")}</p>
          <label className="profile-toggle">
            <span className="profile-toggle-text">
              <span>{t("security.passkeyAllTitle")}</span>
              <span className="field-help">{t("security.passkeyAllHelp")}</span>
            </span>
            <input
              type="checkbox"
              role="switch"
              checked={Boolean(policy.require_passkey)}
              disabled={busy}
              onChange={(event) => void savePasskeyPolicy(event.target.checked, policy.passkey_role_ids ?? [])}
            />
            <span className="album-picker-switch-track" aria-hidden="true" />
          </label>
          {!policy.require_passkey ? (
            <div className="field-stack">
              <span className="field-label" id="access-security-passkey-roles">{t("security.passkeyRolesLabel")}</span>
              <SearchableMultiSelect
                options={roles}
                getId={(role) => role.id}
                getLabel={(role) => roleName(role, tNav)}
                values={policy.passkey_role_ids ?? []}
                onChange={(ids) => void savePasskeyPolicy(false, ids)}
                placeholder={t("security.passkeyRolesPlaceholder")}
                disabled={busy}
                triggerProps={{ "aria-labelledby": "access-security-passkey-roles" }}
              />
              <span className="field-help">{t("security.passkeyRolesHelp")}</span>
            </div>
          ) : null}
          {policy.capable_admins === 1 ? <StatusBanner tone="warning" message={t("security.singleAdmin")} /> : null}
          {(policy.passkey_resets ?? []).length > 0 ? (
            <div className="field-stack">
              <span className="field-label">{t("security.resetsTitle")}</span>
              <div className="security-factor-list">
                {(policy.passkey_resets ?? []).map((entry) => (
                  <article key={entry.user_id} className="security-factor-card">
                    <div className="security-factor-main">
                      <strong>{entry.display_name}</strong>
                      <span className="field-help">
                        {entry.support_reset_due_at
                          ? t("security.resetSupportDue", { date: formatDateTime(entry.support_reset_due_at, locale) })
                          : t("security.resetLinkPending")}
                      </span>
                    </div>
                    {entry.support_reset_due_at ? (
                      <button type="button" className="button-secondary" disabled={busy}
                        onClick={() => void resetAction(entry.user_id, "support-reset/cancel", "security.resetCancelled")}>
                        {t("security.resetCancel")}
                      </button>
                    ) : (
                      <button type="button" className="button-secondary" disabled={busy}
                        onClick={() => void resetAction(entry.user_id, "passkey-reset-link", "security.resetLinkSent")}>
                        {t("security.resetResend")}
                      </button>
                    )}
                  </article>
                ))}
              </div>
            </div>
          ) : null}
          {(policy.passkey_logins_total ?? 0) > 0 ? (
            <StatusBanner
              tone={(policy.passkey_logins_without ?? 0) > 0 ? "warning" : "neutral"}
              message={t("security.passkeyMissing", {
                count: policy.passkey_logins_without ?? 0,
                total: policy.passkey_logins_total ?? 0,
              })}
            />
          ) : null}
          <WhoMissingLink kind="passkey" count={policy.passkey_missing_user_ids?.length ?? 0} />
        </section>
      ) : null}
      {fourEyes !== null ? (
        <label className="profile-toggle">
          <span className="profile-toggle-text">
            <span>{t("security.fourEyesTitle")}</span>
            <span className="field-help">{t("security.fourEyesHelp")}</span>
          </span>
          <input type="checkbox" role="switch" checked={fourEyes} disabled={busy} onChange={(event) => void toggleFourEyes(event.target.checked)} />
          <span className="album-picker-switch-track" aria-hidden="true" />
        </label>
      ) : null}
      <DocsLink page="konto" anchor="mfa">{t("security.docs")}</DocsLink>
    </div>
  );
}
