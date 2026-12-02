"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { useLocalConfirm } from "@/contexts/local-confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { browserSupportsPasskeys, createPasskeyCredential } from "@/lib/webauthn";
import type { Locale } from "@/i18n/locale-config.generated";
import { MfaFactor, PasskeyRegistrationStart, TotpEnrollmentStart, UserMfaOverview } from "@/types/api";

// `never`/`locale` optional (Default "Noch nie"/de-CH), damit noch nicht auf useLocale()
// umgestellte Aufrufstellen unveraendert funktionieren.
export function formatMfaDate(value: string | null, locale?: Locale, never?: string) {
  if (!value) return never ?? "Noch nie";
  const intlLocale = locale ? { de: "de-CH", en: "en-CH", fr: "fr-CH", it: "it-CH" }[locale] : "de-CH";
  return new Intl.DateTimeFormat(intlLocale, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

// Namen der MFA-Methoden ("TOTP", "Passkey") sind in allen vier Sprachen identisch (etablierte
// Fachbegriffe/Produktnamen, siehe design/DESIGN.md-Logik fuer Markennamen) - bewusst kein
// Uebersetzungs-Key noetig.
export function mfaFactorTypeLabel(type: "totp" | "webauthn") {
  return type === "totp" ? "TOTP" : "Passkey";
}

/** Anzeigename eines Faktors: eigener Name, sonst der übersetzte Typ (1.7, Migration 0290 -
 * ohne eigenen Namen speichert das Backend keine Bezeichnung mehr). */
export function useMfaFactorName() {
  const t = useTranslations("security.mfaFactorName");
  return (factor: Pick<MfaFactor, "factor_type" | "label">) => factor.label?.trim() || t(factor.factor_type);
}

/** Shared TOTP/passkey enrollment + factor-deletion state machine behind both MFA
 * surfaces in this app - admin-mfa-settings.tsx (platform admins) and mfa-profile-
 * panel.tsx (tenant users) - parameterized by basePath ("/api/admin/mfa" vs.
 * "/api/users/me/mfa"), since the two REST namespaces are otherwise identical shape.
 *
 * Audit fix, 2026-09-17: this used to be two independently hand-maintained copies of the
 * same start/complete-TOTP, start/complete-passkey, delete-factor flow - including two
 * byte-for-byte identical helper functions (formatDate/factorTypeLabel, now
 * formatMfaDate/mfaFactorTypeLabel above). This is security-relevant code; a safety check
 * added to one copy could easily be forgotten on the other.
 *
 * Callers own their own overview loading strategy (the admin page gets it server-rendered
 * up front, the profile panel fetches it on open) by passing the current value in and
 * getting told what to set it to next, rather than the hook owning that too - the two
 * pages' loading strategies genuinely differ and shouldn't be forced into one shape. Both
 * callers already shared one `busy` flag across every action (not split per action-type),
 * matching the profile panel's original, more conservative behavior (prevents overlapping
 * TOTP/passkey mutations) - the admin page previously had two independent flags
 * (busyTotp/busyPasskey), unified here as part of removing the duplication. */
export function useMfaEnrollment(
  basePath: string,
  overview: UserMfaOverview | null,
  setOverview: (next: UserMfaOverview) => void
) {
  const t = useTranslations("security.mfaEnrollment");
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const confirm = useLocalConfirm();
  const [totpSetup, setTotpSetup] = useState<TotpEnrollmentStart | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [totpLabel, setTotpLabel] = useState("");
  const [passkeyLabel, setPasskeyLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const isAdminPath = basePath.startsWith("/api/admin/");

  async function startTotp() {
    setBusy(true);
    try {
      const result = await browserApiFetch<TotpEnrollmentStart>(`${basePath}/totp/start`, { method: "POST" });
      setTotpSetup(result);
      setTotpCode("");
      setTotpLabel("");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("totpStartFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  /** true, wenn der Faktor angelegt ist (Dialog kann zum Schritt «Fertig»). */
  async function completeTotp(): Promise<boolean> {
    if (!totpSetup) return false;
    setBusy(true);
    try {
      const next = await browserApiFetch<UserMfaOverview>(`${basePath}/totp/complete`, {
        method: "POST",
        body: JSON.stringify({
          flow_token: totpSetup.flow_token,
          code: totpCode,
          label: totpLabel || null,
        }),
      });
      setOverview(next);
      setTotpSetup(null);
      setTotpCode("");
      setTotpLabel("");
      showToast(t("totpSetUp"), "success");
      return true;
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("totpConfirmFailed")), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  /** true, wenn der Passkey angelegt ist. */
  async function startPasskey(): Promise<boolean> {
    if (!browserSupportsPasskeys()) {
      showToast(t("passkeyUnsupportedBrowser"), "error");
      return false;
    }
    setBusy(true);
    try {
      // Plattform-Admins: Passkeys hinzufügen/entfernen nur mit Bestätigung durch einen vorhandenen
      // Passkey (Security-Review M2, backend app/core/admin_step_up.py)
      const start = isAdminPath
        ? await stepUpFetch<PasskeyRegistrationStart>("passkey-manage", `${basePath}/passkeys/start`, { method: "POST" })
        : await browserApiFetch<PasskeyRegistrationStart>(`${basePath}/passkeys/start`, { method: "POST" });
      const credential = await createPasskeyCredential(start.public_key);
      const next = await browserApiFetch<UserMfaOverview>(`${basePath}/passkeys/complete`, {
        method: "POST",
        body: JSON.stringify({
          flow_token: start.flow_token,
          label: passkeyLabel || null,
          credential,
        }),
      });
      setOverview(next);
      setPasskeyLabel("");
      showToast(t("passkeySetUp"), "success");
      return true;
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("passkeySetupFailed")), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function deleteFactor(factorId: string, label: string) {
    const ok = await confirm({
      message: t("deleteFactorConfirm", { label }),
      tone: "danger",
      confirmLabel: t("deleteFactorConfirmLabel"),
    });
    if (!ok) return;
    try {
      const next = isAdminPath
        ? await stepUpFetch<UserMfaOverview>("passkey-manage", `${basePath}/factors/${factorId}`, { method: "DELETE" })
        : await browserApiFetch<UserMfaOverview>(`${basePath}/factors/${factorId}`, { method: "DELETE" });
      setOverview(next);
      showToast(t("factorRemoved"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("factorRemoveFailed")), "error");
    }
  }

  const hasTotpFactor = overview?.factors.some((factor) => factor.factor_type === "totp") ?? false;
  const hasPasskeyFactor = overview?.factors.some((factor) => factor.factor_type === "webauthn") ?? false;

  return {
    totpSetup,
    setTotpSetup,
    totpCode,
    setTotpCode,
    totpLabel,
    setTotpLabel,
    passkeyLabel,
    setPasskeyLabel,
    busy,
    // Exposed (not just used internally) so a caller with its own extra mutating action -
    // mfa-profile-panel.tsx's setPreferredMethod, which has no equivalent on the admin
    // side - can fold into the same shared busy flag instead of needing a second one.
    setBusy,
    startTotp,
    completeTotp,
    startPasskey,
    deleteFactor,
    hasTotpFactor,
    hasPasskeyFactor,
  };
}
