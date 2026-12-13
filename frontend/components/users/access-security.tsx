"use client";

import Link from "next/link";
import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ClassificationSettings } from "@/components/classification/classification-settings";
import { Badge } from "@/components/ui/badge";
import { DocsLink } from "@/components/ui/help-popover";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { roleName } from "@/lib/permissions";
import { avatarTone, participantInitials } from "@/lib/utils/avatar";
import { formatDateTime } from "@/lib/utils/format";
import type { ClassificationPolicy, RoleRead, TenantMfaPolicy } from "@/types/api";

/** Umfang der Passkey-Pflicht als eine Auswahl (1.16). Gespeichert wird weiter
 * `require_passkey` + `passkey_role_ids` (PUT /api/users/passkey-policy). */
type PasskeyScope = "admins" | "roles" | "all";

function storedScope(policy: TenantMfaPolicy): PasskeyScope {
  if (policy.require_passkey) return "all";
  return (policy.passkey_role_ids ?? []).length > 0 ? "roles" : "admins";
}

/** Zugriff › Sicherheit (Design 1.16 «eine Seite, zwei Karten»): Stand oben aus den Feldern von
 * TenantMfaPolicy, Karte «Anmeldung» mit den Stufen 1–3, Karte «Protokolle» (Vier-Augen-Prinzip,
 * Klassifizierung). Die Pflicht bei Administrationsrechten ist fest (Katalog); «MFA für alle Logins»
 * und die Passkey-Pflicht schaltet der Admin (access.manage). Die Darstellung ändert keine Regel:
 * jede Änderung geht über dieselben Endpunkte mit Step-up und Audit wie bisher. */
export function AccessSecurity({ initialPolicy, roles = [], initialFourEyes = null, classificationPolicy = null }: {
  initialPolicy: TenantMfaPolicy | null;
  /** Rollen der Organisation für die Passkey-Pflicht je Rolle (1.13) */
  roles?: RoleRead[];
  /** Vier-Augen-Prinzip (Migration 0191); null = keine Berechtigung (settings.manage) */
  initialFourEyes?: boolean | null;
  /** Klassifizierung (1.15, K3); null = keine Berechtigung (settings.manage) */
  classificationPolicy?: ClassificationPolicy | null;
}) {
  const t = useTranslations("users");
  const tNav = useTranslations("nav");
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const confirm = useConfirm();
  const [policy, setPolicy] = useState(initialPolicy);
  const [busy, setBusy] = useState(false);
  const [fourEyes, setFourEyes] = useState(initialFourEyes);
  // «Bestimmte Rollen» ohne gespeicherte Rolle: nur die Ansicht wechselt, gespeichert wird erst mit
  // der ersten Rolle (kein stilles Lockern einer bestehenden Pflicht für alle)
  const [scopeOverride, setScopeOverride] = useState<PasskeyScope | null>(null);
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
  async function savePasskeyPolicy(requirePasskey: boolean, roleIds: string[], confirmLoosening = false): Promise<boolean> {
    if (!policy || busy) return false;
    const tightening = (requirePasskey && !policy.require_passkey)
      || roleIds.some((id) => !(policy.passkey_role_ids ?? []).includes(id));
    // Lockern über die Auswahl (Pfeiltasten wählen sofort) und Wegfall von «alle Logins» nur nach
    // Rückfrage; Entfernen einzelner Rollen in der Rollenauswahl bleibt ohne Rückfrage wie bisher
    const dropsAll = policy.require_passkey && !requirePasskey;
    const dropsRoles = (policy.passkey_role_ids ?? []).some((id) => !roleIds.includes(id));
    if (dropsAll || (confirmLoosening && dropsRoles)) {
      const ok = await confirm({
        title: t("security.passkeyLoosenTitle"),
        message: t("security.passkeyLoosenMessage"),
        confirmLabel: t("security.passkeyLoosenConfirm"),
      });
      if (!ok) return false;
    } else if (tightening) {
      const ok = await confirm({
        title: t(requirePasskey && !policy.require_passkey ? "security.passkeyConfirmAllTitle" : "security.passkeyConfirmTitle"),
        message: t("security.passkeyConfirmMessage"),
        confirmLabel: t("security.passkeyConfirm"),
      });
      if (!ok) return false;
    }
    setBusy(true);
    try {
      const saved = await browserApiFetch<TenantMfaPolicy>("/api/users/passkey-policy", {
        method: "PUT",
        body: JSON.stringify({ require_passkey: requirePasskey, role_ids: roleIds }),
      });
      setPolicy(saved);
      showToast(t("security.passkeySaved"), "success");
      return true;
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function changeScope(next: PasskeyScope) {
    if (!policy || busy) return;
    const current = storedScope(policy);
    const roleIds = policy.passkey_role_ids ?? [];
    if (next === "roles") {
      // Mit gespeicherten Rollen: «alle» ausschalten, Rollen bleiben. Ohne: erst Rolle wählen.
      if (current === "all" && roleIds.length > 0) {
        if (await savePasskeyPolicy(false, roleIds, true)) setScopeOverride(null);
      } else {
        setScopeOverride("roles");
      }
      return;
    }
    setScopeOverride(null);
    if (next === current) return;
    if (next === "all") await savePasskeyPolicy(true, roleIds);
    else await savePasskeyPolicy(false, [], true);
  }

  async function toggle(next: boolean) {
    if (!policy || busy) return;
    if (next) {
      const ok = await confirm({
        title: t("security.enableConfirmTitle"),
        message: t("security.enableConfirmMessage", {
          count: policy.logins_without_mfa,
          have: Math.max(policy.logins_total - policy.logins_without_mfa, 0),
        }),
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

  const scope = policy ? scopeOverride ?? storedScope(policy) : "admins";
  const passkeyRoleCount = policy?.passkey_role_ids?.length ?? 0;
  const passkeyTotal = policy?.passkey_logins_total ?? 0;
  const passkeyWithout = policy?.passkey_logins_without ?? 0;
  const mfaDone = policy ? Math.max(policy.logins_total - policy.logins_without_mfa, 0) : 0;
  const resets = policy?.passkey_resets ?? [];
  const showProtocols = fourEyes !== null || classificationPolicy !== null;

  return (
    <div className="grid access-security-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("security.title")}</h1>
          <p className="muted">{t("security.description")}</p>
          <DocsLink page="konto" anchor="mfa">{t("security.docs")}</DocsLink>
        </div>
      </div>

      {policy ? (
        <section className="access-security-tiles" aria-label={t("security.summaryLabel")}>
          <StatTile
            label={t("security.tileMfa")}
            value={t(policy.require_mfa ? "security.tileScopeAll" : "security.tileScopeAdmins")}
            hint={t("security.tileMfaHint", { done: mfaDone, total: policy.logins_total })}
          />
          <StatTile
            label={t("security.tilePasskey")}
            value={policy.require_passkey
              ? t("security.tileScopeAll")
              : passkeyRoleCount > 0
                ? t("security.tilePasskeyRoles", { count: passkeyRoleCount })
                : t("security.tileScopeAdmins")}
            hint={passkeyTotal > 0
              ? t("security.tilePasskeyHint", { done: passkeyTotal - passkeyWithout, total: passkeyTotal })
              : t("security.tilePasskeyNone")}
          />
          {typeof policy.capable_admins === "number" && policy.capable_admins > 0 ? (
            <StatTile
              label={t("security.tileAdmins")}
              value={t("security.tileAdminsValue", { count: policy.capable_admins })}
              status={policy.capable_admins === 1 ? "warning" : "ok"}
              statusLabel={t(policy.capable_admins === 1 ? "security.tileAdminsSingle" : "security.tileAdminsOk")}
            />
          ) : null}
        </section>
      ) : null}

      <section className="panel access-security-card" aria-labelledby="access-security-login">
        <header className="access-security-card-head">
          <h2 id="access-security-login" className="section-title">{t("security.loginTitle")}</h2>
          <p className="muted">{t("security.loginIntro")}</p>
        </header>

        {!policy ? <StatusBanner tone="error" message={t("security.loadFailed")} /> : null}

        {policy?.capable_admins === 1 ? (
          <div className="access-security-alert">
            <StatusBanner tone="warning" message={t("security.singleAdmin")} />
            <Link className="button-secondary" href="/users">{t("security.singleAdminAction")}</Link>
          </div>
        ) : null}

        {resets.length > 0 ? (
          <section className="access-security-resets" aria-labelledby="access-security-resets">
            <h3 id="access-security-resets" className="access-security-resets-title">
              {t("security.resetsTitle")} <Badge variant="neutral">{resets.length}</Badge>
            </h3>
            <ul className="access-security-reset-list">
              {resets.map((entry) => (
                <li key={entry.user_id} className="access-security-reset">
                  <span className={`participant-avatar participant-avatar-tone-${avatarTone(entry.user_id)}`} aria-hidden="true">
                    {participantInitials({ display_name: entry.display_name })}
                  </span>
                  <span className="access-security-reset-main">
                    <strong>{entry.display_name}</strong>
                    <span className="field-help">
                      {entry.support_reset_due_at
                        ? t("security.resetSupportDue", { date: formatDateTime(entry.support_reset_due_at, locale) })
                        : t("security.resetLinkPending")}
                    </span>
                  </span>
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
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        <ol className="access-security-tiers">
          <li className="access-security-tier access-security-tier-fixed">
            <span className="access-security-tier-num" aria-hidden="true">1</span>
            <div className="access-security-tier-body">
              <div className="access-security-tier-head">
                <strong>{t("security.adminTitle")}</strong>
                <Badge variant="info">{t("security.alwaysRequired")}</Badge>
              </div>
              <p className="field-help">{t("security.adminHelp")}</p>
            </div>
          </li>

          {policy ? (
            <li className="access-security-tier">
              <span className="access-security-tier-num" aria-hidden="true">2</span>
              <div className="access-security-tier-body">
                <Switch
                  checked={policy.require_mfa}
                  disabled={busy}
                  onChange={(next) => void toggle(next)}
                  label={t("security.allTitle")}
                  help={t("security.allHelp")}
                />
                {policy.logins_without_mfa === 0 ? (
                  <span className="field-help">{t("security.allHaveMfa", { total: policy.logins_total })}</span>
                ) : policy.require_mfa ? (
                  <StatusBanner
                    tone="warning"
                    message={t("security.missingRequired", { count: policy.logins_without_mfa, total: policy.logins_total })}
                  />
                ) : (
                  <div className="access-security-meter">
                    <span className="access-security-meter-text">
                      <span id="access-security-meter-label">{t("security.meterLabel")}</span>
                      <span className="num">{t("security.meterValue", { done: mfaDone, total: policy.logins_total })}</span>
                    </span>
                    <progress
                      className="access-security-meter-bar"
                      max={Math.max(policy.logins_total, 1)}
                      value={mfaDone}
                      aria-labelledby="access-security-meter-label"
                    />
                  </div>
                )}
              </div>
            </li>
          ) : null}

          {policy ? (
            <li className="access-security-tier">
              <span className="access-security-tier-num" aria-hidden="true">3</span>
              <section className="access-security-tier-body" aria-labelledby="access-security-passkey">
                <h3 id="access-security-passkey" className="access-security-tier-title">{t("security.passkeyTitle")}</h3>
                <p className="field-help">{t("security.passkeyIntro")}</p>
                <SegmentedControl<PasskeyScope>
                  aria-label={t("security.passkeyScopeLabel")}
                  value={scope}
                  onChange={(next) => void changeScope(next)}
                  options={[
                    { value: "admins", label: t("security.passkeyScopeAdmins"), disabled: busy },
                    { value: "roles", label: t("security.passkeyScopeRoles"), disabled: busy },
                    { value: "all", label: t("security.passkeyScopeAll"), disabled: busy },
                  ]}
                />
                {scope === "admins" ? <span className="field-help">{t("security.passkeyAdminsHelp")}</span> : null}
                {scope === "all" ? <span className="field-help">{t("security.passkeyAllHelp")}</span> : null}
                {scope === "roles" ? (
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
                {passkeyTotal > 0 ? (
                  <StatusBanner
                    tone={passkeyWithout > 0 ? "warning" : "neutral"}
                    message={t("security.passkeyMissing", { count: passkeyWithout, total: passkeyTotal })}
                  />
                ) : null}
              </section>
            </li>
          ) : null}
        </ol>
      </section>

      {showProtocols ? (
        <section className="panel access-security-card" aria-labelledby="access-security-protocols">
          <header className="access-security-card-head">
            <h2 id="access-security-protocols" className="section-title">{t("security.protocolsTitle")}</h2>
            <p className="muted">{t("security.protocolsIntro")}</p>
          </header>
          <div className="access-security-rows">
            {fourEyes !== null ? (
              <Switch
                className="access-security-row"
                checked={fourEyes}
                disabled={busy}
                onChange={(next) => void toggleFourEyes(next)}
                label={t("security.fourEyesTitle")}
                help={t("security.fourEyesHelp")}
              />
            ) : null}
            {classificationPolicy ? <ClassificationSettings initialPolicy={classificationPolicy} /> : null}
          </div>
        </section>
      ) : null}
    </div>
  );
}
