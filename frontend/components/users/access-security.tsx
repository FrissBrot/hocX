"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ClassificationSettings } from "@/components/classification/classification-settings";
import { Badge } from "@/components/ui/badge";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { WhoMissingLink } from "@/components/users/who-missing-link";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, type BrowserApiFetchInit } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { roleName } from "@/lib/permissions";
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
export function AccessSecurity({ initialPolicy, roles = [], initialFourEyes = null, classificationPolicy = null, header, fixedTier }: {
  initialPolicy: TenantMfaPolicy | null;
  /** Kopf und Stufe 1 (fest, ohne Zustand) rendert der Server (page.tsx): weniger Client-JS */
  header?: ReactNode;
  fixedTier?: ReactNode;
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

  // Gemeinsamer Speicherweg: bestehende Endpunkte (Step-up über browserApiFetch), Toast, Fehlertext
  async function send<T>(path: string, init: BrowserApiFetchInit, apply: (saved: T) => unknown, success: string): Promise<boolean> {
    setBusy(true);
    try {
      await apply(await browserApiFetch<T>(path, init));
      showToast(t(success), "success");
      return true;
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("security.saveFailed")), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  // Notweg (1.15): Einrichtungslink neu senden bzw. geplante Rücksetzung durch den Support abbrechen
  function resetAction(userId: string, suffix: "passkey-reset-link" | "support-reset/cancel", success: string) {
    return send(`/api/users/${userId}/mfa/${suffix}`, { method: "POST" },
      async () => setPolicy(await browserApiFetch<TenantMfaPolicy>("/api/users/mfa-policy")), success);
  }

  function toggleFourEyes(next: boolean) {
    if (fourEyes === null || busy) return;
    return send<{ four_eyes_protocols: boolean }>("/api/users/protocol-policy",
      { method: "PUT", body: JSON.stringify({ four_eyes_protocols: next }) },
      (saved) => setFourEyes(saved?.four_eyes_protocols ?? next), next ? "security.fourEyesOn" : "security.fourEyesOff");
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
    const loosen = dropsAll || (confirmLoosening && dropsRoles);
    if ((loosen || tightening) && !(await confirm({
      title: t(loosen ? "security.passkeyLoosenTitle"
        : requirePasskey && !policy.require_passkey ? "security.passkeyConfirmAllTitle" : "security.passkeyConfirmTitle"),
      message: t(loosen ? "security.passkeyLoosenMessage" : "security.passkeyConfirmMessage"),
      confirmLabel: t(loosen ? "security.passkeyLoosenConfirm" : "security.passkeyConfirm"),
    }))) return false;
    return send<TenantMfaPolicy>("/api/users/passkey-policy",
      { method: "PUT", body: JSON.stringify({ require_passkey: requirePasskey, role_ids: roleIds }) },
      setPolicy, "security.passkeySaved");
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
    await send<TenantMfaPolicy>("/api/users/mfa-policy", { method: "PUT", body: JSON.stringify({ require_mfa: next }) },
      setPolicy, next ? "security.enabledToast" : "security.disabledToast");
  }

  const scope = policy ? scopeOverride ?? storedScope(policy) : "admins";
  const passkeyRoleCount = policy?.passkey_role_ids?.length ?? 0;
  const passkeyTotal = policy?.passkey_logins_total ?? 0;
  const passkeyWithout = policy?.passkey_logins_without ?? 0;
  const mfaDone = policy ? Math.max(policy.logins_total - policy.logins_without_mfa, 0) : 0;
  const resets = policy?.passkey_resets ?? [];
  const showProtocols = fourEyes !== null || classificationPolicy !== null;

  return (
    <div className="grid acsec-page">
      {header}

      {policy ? (
        <section className="acsec-tiles" aria-label={t("security.summaryLabel")}>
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
          {(policy.capable_admins ?? 0) > 0 ? (
            <StatTile
              label={t("security.tileAdmins")}
              value={t("security.tileAdminsValue", { count: policy.capable_admins ?? 0 })}
              status={policy.capable_admins === 1 ? "warning" : "ok"}
              statusLabel={t(policy.capable_admins === 1 ? "security.tileAdminsSingle" : "security.tileAdminsOk")}
            />
          ) : null}
        </section>
      ) : null}

      <section className="panel acsec-card" aria-labelledby="acsec-login" data-search-anchor="access-login">
        <header className="acsec-card-head">
          <h2 id="acsec-login" className="section-title">{t("security.loginTitle")}</h2>
          <p className="muted">{t("security.loginIntro")}</p>
        </header>

        {!policy ? <StatusBanner tone="error" message={t("security.loadFailed")} /> : null}

        {policy?.capable_admins === 1 ? (
          <div className="acsec-alert">
            <StatusBanner tone="warning" message={t("security.singleAdmin")} />
            <Link className="button-secondary" href="/users">{t("security.singleAdminAction")}</Link>
          </div>
        ) : null}

        {resets.length > 0 ? (
          <section className="acsec-resets" aria-labelledby="acsec-resets">
            <h3 id="acsec-resets" className="acsec-resets-title">
              {t("security.resetsTitle")} <Badge variant="neutral">{resets.length}</Badge>
            </h3>
            <ul className="acsec-reset-list">
              {resets.map((entry) => (
                <li key={entry.user_id} className="acsec-reset">
                  <span className="acsec-reset-main">
                    <strong>{entry.display_name}</strong>
                    <span className="field-help">
                      {entry.support_reset_due_at
                        ? t("security.resetSupportDue", { date: formatDateTime(entry.support_reset_due_at, locale) })
                        : t("security.resetLinkPending")}
                    </span>
                  </span>
                  <button type="button" className="button-secondary" disabled={busy}
                    onClick={() => void (entry.support_reset_due_at
                      ? resetAction(entry.user_id, "support-reset/cancel", "security.resetCancelled")
                      : resetAction(entry.user_id, "passkey-reset-link", "security.resetLinkSent"))}>
                    {t(entry.support_reset_due_at ? "security.resetCancel" : "security.resetResend")}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        <ol className="acsec-tiers">
          {fixedTier}

          {policy ? (
            <li className="acsec-tier">
              <span className="acsec-tier-num" aria-hidden="true">2</span>
              <div className="acsec-tier-body">
                <Switch
                  searchAnchor="access-require-mfa"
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
                  <div className="acsec-meter">
                    <span className="acsec-meter-text">
                      <span id="acsec-meter-label">{t("security.meterLabel")}</span>
                      <span className="num">{t("security.meterValue", { done: mfaDone, total: policy.logins_total })}</span>
                    </span>
                    <progress
                      className="acsec-meter-bar"
                      max={Math.max(policy.logins_total, 1)}
                      value={mfaDone}
                      aria-labelledby="acsec-meter-label"
                    />
                  </div>
                )}
                <WhoMissingLink kind="mfa" count={policy.mfa_missing_user_ids?.length ?? 0} />
              </div>
            </li>
          ) : null}

          {policy ? (
            <li className="acsec-tier">
              <span className="acsec-tier-num" aria-hidden="true">3</span>
              <section className="acsec-tier-body" aria-labelledby="acsec-passkey" data-search-anchor="access-passkey">
                <h3 id="acsec-passkey" className="acsec-tier-title">{t("security.passkeyTitle")}</h3>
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
                {scope !== "roles" ? (
                  <span className="field-help">{t(scope === "all" ? "security.passkeyAllHelp" : "security.passkeyAdminsHelp")}</span>
                ) : (
                  <div className="field-stack">
                    <span className="field-label" id="acsec-passkey-roles">{t("security.passkeyRolesLabel")}</span>
                    <SearchableMultiSelect
                      options={roles}
                      getId={(role) => role.id}
                      getLabel={(role) => roleName(role, tNav)}
                      values={policy.passkey_role_ids ?? []}
                      onChange={(ids) => void savePasskeyPolicy(false, ids)}
                      placeholder={t("security.passkeyRolesPlaceholder")}
                      disabled={busy}
                      triggerProps={{ "aria-labelledby": "acsec-passkey-roles" }}
                    />
                    <span className="field-help">{t("security.passkeyRolesHelp")}</span>
                  </div>
                )}
                {passkeyTotal > 0 ? (
                  <StatusBanner
                    tone={passkeyWithout > 0 ? "warning" : "neutral"}
                    message={t("security.passkeyMissing", { count: passkeyWithout, total: passkeyTotal })}
                  />
                ) : null}
                <WhoMissingLink kind="passkey" count={policy.passkey_missing_user_ids?.length ?? 0} />
              </section>
            </li>
          ) : null}
        </ol>
      </section>

      {showProtocols ? (
        <section className="panel acsec-card" aria-labelledby="acsec-protocols" data-search-anchor="access-protocols">
          <header className="acsec-card-head">
            <h2 id="acsec-protocols" className="section-title">{t("security.protocolsTitle")}</h2>
            <p className="muted">{t("security.protocolsIntro")}</p>
          </header>
          <div className="acsec-rows">
            {fourEyes !== null ? (
              <Switch
                className="acsec-row"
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
