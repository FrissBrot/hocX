"use client";

import { ChangeEvent, ClipboardEvent, FormEvent, KeyboardEvent, SVGProps, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { DocsLink } from "@/components/ui/help-popover";
import { apiErrorMessage } from "@/lib/api/error-message";
import { attemptBridgeRedirect } from "@/lib/bridge-redirect";
import { browserApiFetch } from "@/lib/api/client";
import { takeConsentReturn } from "@/lib/claude-access/consent-return";
import { formatDateTime } from "@/lib/utils/format";
import { VersionNotice } from "@/components/ui/version-notice";
import { getRuntimeConfig } from "@/lib/runtime-config";
import { browserSupportsPasskeys, createPasskeyCredential, getPasskeyAssertion } from "@/lib/webauthn";
import { isPasskeyCancellation } from "@/lib/webauthn-errors";
import { LoginResponse, PasskeyAssertionStart, PasskeyRegistrationStart, PendingMfaLogin, SessionInfo, TotpEnrollmentStart } from "@/types/api";
import { CopyrightNotice } from "@/components/ui/copyright-notice";
import { TotpEnrollCard } from "@/components/security/totp-enroll-card";
import { TotpCodeInputs } from "@/components/security/totp-code-inputs";
import { MaintenanceNotice } from "@/components/maintenance/maintenance-notice";
import { useMaintenanceStatus } from "@/lib/maintenance";

type ResolvedTenant = { tenant_id: number; tenant_name: string; profile_image_url: string | null };
const MFA_CODE_LENGTH = 6;

type IconProps = Omit<SVGProps<SVGSVGElement>, "viewBox" | "fill">;

function MfaPasskeyIcon(props: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    >
      <circle cx="11" cy="8" r="3.3" />
      <path d="M5.2 18.4c0-3.2 2.6-5.8 5.8-5.8s5.8 2.6 5.8 5.8" />
      <path d="M16.8 10.6l2.1 2.1" />
      <path d="M18.9 12.7v2.3" />
      <path d="M18.9 12.7h2.3" />
    </svg>
  );
}

function MfaCodeIcon(props: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...props}
    >
      <rect x="4.5" y="10" width="15" height="9.5" rx="2.2" />
      <path d="M8 10V7.8A4 4 0 0112 4a4 4 0 014 3.8V10" />
    </svg>
  );
}

function sanitizeTotpCode(value: string) {
  return value.replace(/\D/g, "").slice(0, MFA_CODE_LENGTH);
}

export default function LoginPage() {
  const t = useTranslations("auth");
  const tSecurity = useTranslations("security");
  const locale = useLocale();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resolvedTenant, setResolvedTenant] = useState<ResolvedTenant | null>(null);
  const [statusMsg, setStatusMsg] = useState("");
  const [loading, setLoading] = useState(false);
  const [pendingMfa, setPendingMfa] = useState<PendingMfaLogin | null>(null);
  const [activeMethod, setActiveMethod] = useState<"totp" | "webauthn">("totp");
  const [totpCode, setTotpCode] = useState("");
  const [emailCode, setEmailCode] = useState("");
  const [totpLabel, setTotpLabel] = useState("");
  const [totpSetup, setTotpSetup] = useState<TotpEnrollmentStart | null>(null);
  const [passkeyLabel, setPasskeyLabel] = useState("");
  const [showMethodChooser, setShowMethodChooser] = useState(false);
  // «Passwort vergessen?» nur, wenn der Plattform-Admin den E-Mail-Versand eingerichtet hat.
  const [passwordResetAvailable, setPasswordResetAvailable] = useState(false);

  // Weitergeleitet, weil die Organisation MFA verlangt (lib/api/client.ts): kurz erklären.
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("reason") === "mfa_setup_required") {
      setStatusMsg(t("mfa.setupRequiredRedirect"));
    }
  }, [t]);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<{ enabled: boolean }>("/api/auth/password-reset/available")
      .then((result) => { if (!cancelled) setPasswordResetAvailable(Boolean(result?.enabled)); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  const autoStartedPasskeyTicketRef = useRef<string | null>(null);
  // Nach dem automatischen Passkey-Versuch den (während der Abfrage deaktivierten) Knopf wieder fokussieren
  const passkeyButtonRef = useRef<HTMLButtonElement | null>(null);
  const [refocusPasskeyButton, setRefocusPasskeyButton] = useState(false);
  // Während voller Wartung ist die Anmeldung serverseitig gesperrt (503) - hier nur sichtbar machen.
  const { status: maintenance } = useMaintenanceStatus();
  const maintenanceActive = maintenance?.active === true;
  const totpDigitRefs = useRef<Array<HTMLInputElement | null>>([]);

  const canUsePasskeys = browserSupportsPasskeys();
  const hasTotp = useMemo(
    () => pendingMfa?.available_methods.some((method) => method.factor_type === "totp") ?? false,
    [pendingMfa]
  );
  const hasPasskey = useMemo(
    () => pendingMfa?.available_methods.some((method) => method.factor_type === "webauthn") ?? false,
    [pendingMfa]
  );
  const canDirectToTotp = hasTotp;
  const canDirectToPasskey = hasPasskey && (canUsePasskeys || !hasTotp);
  const hasDirectDefaultMethod =
    pendingMfa?.default_factor_type === "totp"
      ? canDirectToTotp
      : pendingMfa?.default_factor_type === "webauthn"
        ? canDirectToPasskey
        : false;
  const directMethodCount = Number(canDirectToTotp) + Number(canDirectToPasskey);
  const shouldRequireMethodChoice = pendingMfa?.status === "verification_required" ? !hasDirectDefaultMethod && directMethodCount > 1 : false;
  const totpDigits = useMemo(
    () => Array.from({ length: MFA_CODE_LENGTH }, (_, index) => totpCode[index] ?? ""),
    [totpCode]
  );

  useEffect(() => {
    const mainDomain = getRuntimeConfig().mainAppDomain;
    if (mainDomain && window.location.hostname !== mainDomain) {
      window.location.replace(`https://${mainDomain}/login?from=${encodeURIComponent(window.location.hostname)}`);
    }
  }, []);

  useEffect(() => {
    const fromDomain = new URLSearchParams(window.location.search).get("from");
    if (!fromDomain) return;
    // Nur fuer das Branding der Login-Seite (Logo/Name des Mandanten der Domain); der Login selbst
    // braucht keinen Mandanten mehr - jedes Konto gehoert genau einem.
    browserApiFetch<ResolvedTenant>(`/api/auth/tenant-by-domain?domain=${encodeURIComponent(fromDomain)}`)
      .then((tenant) => setResolvedTenant(tenant))
      .catch(() => null);
  }, []);

  useEffect(() => {
    async function init() {
      try {
        const session = await browserApiFetch<SessionInfo>("/api/auth/session");
        if (session.authenticated) {
          router.replace("/");
        }
      } catch {}
    }
    void init();
  }, [router]);

  useEffect(() => {
    if (!pendingMfa) {
      setShowMethodChooser(false);
      autoStartedPasskeyTicketRef.current = null;
      return;
    }
    if (pendingMfa.status === "setup_required") {
      setShowMethodChooser(false);
      setActiveMethod(canUsePasskeys && pendingMfa.can_add_passkey ? "webauthn" : "totp");
      return;
    }
    setShowMethodChooser(shouldRequireMethodChoice);
    if (pendingMfa.default_factor_type === "webauthn" && hasPasskey && (canUsePasskeys || !hasTotp)) {
      setActiveMethod("webauthn");
      return;
    }
    if (pendingMfa.default_factor_type === "totp" && hasTotp) {
      setActiveMethod("totp");
      return;
    }
    if (canUsePasskeys && hasPasskey) {
      setActiveMethod("webauthn");
      return;
    }
    if (hasTotp) {
      setActiveMethod("totp");
      return;
    }
    if (hasPasskey) {
      setActiveMethod("webauthn");
      return;
    }
    setActiveMethod("totp");
  }, [canUsePasskeys, hasPasskey, hasTotp, pendingMfa, shouldRequireMethodChoice]);

  useEffect(() => {
    if (pendingMfa?.status !== "verification_required" || activeMethod !== "totp" || showMethodChooser) {
      return;
    }
    const firstEmptyIndex = totpDigits.findIndex((digit) => !digit);
    const focusIndex = firstEmptyIndex === -1 ? MFA_CODE_LENGTH - 1 : firstEmptyIndex;
    totpDigitRefs.current[focusIndex]?.focus();
    totpDigitRefs.current[focusIndex]?.select();
  }, [activeMethod, pendingMfa, showMethodChooser, totpDigits]);

  useEffect(() => {
    if (!pendingMfa || pendingMfa.status !== "verification_required") {
      return;
    }
    if (activeMethod !== "webauthn" || showMethodChooser || !hasPasskey || !canUsePasskeys || loading) {
      return;
    }
    if (autoStartedPasskeyTicketRef.current === pendingMfa.ticket) {
      return;
    }
    autoStartedPasskeyTicketRef.current = pendingMfa.ticket;
    void runPasskeyFlow("auto");
  }, [activeMethod, canUsePasskeys, hasPasskey, loading, pendingMfa, showMethodChooser]);

  useEffect(() => {
    if (!refocusPasskeyButton || loading) return;
    setRefocusPasskeyButton(false);
    passkeyButtonRef.current?.focus();
  }, [loading, refocusPasskeyButton]);

  function resetMfaFlow() {
    setPendingMfa(null);
    setTotpSetup(null);
    setTotpCode("");
    setTotpLabel("");
    setPasskeyLabel("");
    setShowMethodChooser(false);
    autoStartedPasskeyTicketRef.current = null;
    setStatusMsg("");
  }

  function finishLogin(session: LoginResponse) {
    // Zustimmung «Claude verbinden» wartet (zentrale Domain, vor der Domain-Bridge): dorthin zurück.
    // Das Ziel baut consent-return.ts aus fester Route und geprüfter ID (kein offener Redirect).
    const consentTarget = takeConsentReturn();
    if (consentTarget) {
      window.location.assign(consentTarget);
      return;
    }
    if (session.bridge_redirect_url && attemptBridgeRedirect(session.bridge_redirect_url)) {
      return;
    }
    router.replace("/");
  }

  async function submitLocal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setStatusMsg(t("status.loggingIn"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      if (session.authenticated) {
        finishLogin(session);
        return;
      }
      if (session.mfa) {
        setPendingMfa(session.mfa);
        setTotpCode("");
        setShowMethodChooser(false);
        autoStartedPasskeyTicketRef.current = null;
        setStatusMsg("");
        return;
      }
      setStatusMsg(t("status.loginIncomplete"));
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.loginFailed")));
    } finally {
      setLoading(false);
    }
  }

  // Zusätzliche Prüfung per E-Mail-Code (erhöhtes Risiko, Konto ohne zweiten Faktor; Auth-Audit 2026-11-20)
  async function verifyEmailCode() {
    if (!pendingMfa) return;
    setLoading(true);
    setStatusMsg(t("status.codeChecking"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/challenge/email/verify", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket, code: emailCode }),
      });
      setEmailCode("");
      if (session.authenticated) {
        finishLogin(session);
        return;
      }
      if (session.mfa) {
        setPendingMfa(session.mfa);
        setStatusMsg("");
        return;
      }
      setStatusMsg(t("status.loginIncomplete"));
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.codeCheckFailed")));
    } finally {
      setLoading(false);
    }
  }

  async function resendEmailCode() {
    if (!pendingMfa) return;
    setLoading(true);
    try {
      await browserApiFetch<{ status: string }>("/api/auth/challenge/email/resend", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      setStatusMsg(t("emailChallenge.resent"));
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("emailChallenge.resendFailed")));
    } finally {
      setLoading(false);
    }
  }

  function renderEmailStep() {
    return (
      <form
        className="grid"
        onSubmit={(event) => {
          event.preventDefault();
          void verifyEmailCode();
        }}
      >
        <div className="mfa-screen-header mfa-screen-header-left">
          <h2>{t("emailChallenge.title")}</h2>
          <p>{t("emailChallenge.subtitle")}</p>
        </div>
        <TotpCodeInputs code={emailCode} onChange={setEmailCode} digitLabel={(n) => t("emailChallenge.digitLabel", { n })} disabled={loading} autoFocus />
        <button type="submit" className="button-primary" disabled={loading || emailCode.length !== 6}>
          {t("emailChallenge.submit")}
        </button>
        <div className="mfa-footer-stack">
          <button type="button" className="button-secondary button-ghost login-secondary-button" onClick={() => void resendEmailCode()} disabled={loading}>
            {t("emailChallenge.resend")}
          </button>
          <button type="button" className="button-secondary button-ghost login-secondary-button" onClick={resetMfaFlow}>
            {t("mfa.backToLogin")}
          </button>
        </div>
      </form>
    );
  }

  async function verifyTotp() {
    if (!pendingMfa) return;
    setLoading(true);
    setStatusMsg(t("status.codeChecking"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/totp/verify", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket, code: totpCode }),
      });
      finishLogin(session);
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.codeCheckFailed")));
    } finally {
      setLoading(false);
    }
  }

  function setTotpDigitValue(index: number, nextValue: string) {
    const digits = sanitizeTotpCode(nextValue);
    setTotpCode((current) => {
      const nextDigits = Array.from({ length: MFA_CODE_LENGTH }, (_, currentIndex) => current[currentIndex] ?? "");
      if (!digits) {
        nextDigits[index] = "";
        return nextDigits.join("");
      }
      digits.split("").forEach((digit, offset) => {
        const targetIndex = index + offset;
        if (targetIndex < MFA_CODE_LENGTH) {
          nextDigits[targetIndex] = digit;
        }
      });
      return nextDigits.join("");
    });

    if (!digits) {
      return;
    }

    const focusIndex = Math.min(index + digits.length, MFA_CODE_LENGTH - 1);
    requestAnimationFrame(() => {
      totpDigitRefs.current[focusIndex]?.focus();
      totpDigitRefs.current[focusIndex]?.select();
    });
  }

  function handleTotpDigitChange(index: number, event: ChangeEvent<HTMLInputElement>) {
    setTotpDigitValue(index, event.target.value);
  }

  function handleTotpDigitKeyDown(index: number, event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Backspace") {
      event.preventDefault();
      setTotpCode((current) => {
        const nextDigits = Array.from({ length: MFA_CODE_LENGTH }, (_, currentIndex) => current[currentIndex] ?? "");
        if (nextDigits[index]) {
          nextDigits[index] = "";
          return nextDigits.join("");
        }
        if (index > 0) {
          nextDigits[index - 1] = "";
          requestAnimationFrame(() => {
            totpDigitRefs.current[index - 1]?.focus();
            totpDigitRefs.current[index - 1]?.select();
          });
        }
        return nextDigits.join("");
      });
      return;
    }

    if (event.key === "ArrowLeft" && index > 0) {
      event.preventDefault();
      totpDigitRefs.current[index - 1]?.focus();
      totpDigitRefs.current[index - 1]?.select();
      return;
    }

    if (event.key === "ArrowRight" && index < MFA_CODE_LENGTH - 1) {
      event.preventDefault();
      totpDigitRefs.current[index + 1]?.focus();
      totpDigitRefs.current[index + 1]?.select();
      return;
    }

    if (event.key === "Home") {
      event.preventDefault();
      totpDigitRefs.current[0]?.focus();
      totpDigitRefs.current[0]?.select();
      return;
    }

    if (event.key === "End") {
      event.preventDefault();
      totpDigitRefs.current[MFA_CODE_LENGTH - 1]?.focus();
      totpDigitRefs.current[MFA_CODE_LENGTH - 1]?.select();
    }
  }

  function handleTotpPaste(index: number, event: ClipboardEvent<HTMLInputElement>) {
    const pastedDigits = sanitizeTotpCode(event.clipboardData.getData("text"));
    if (!pastedDigits) {
      return;
    }
    event.preventDefault();
    setTotpDigitValue(index, pastedDigits);
  }

  function selectVerificationMethod(method: "totp" | "webauthn") {
    setActiveMethod(method);
    setShowMethodChooser(false);
    setStatusMsg("");
  }

  function openMethodChooser() {
    setShowMethodChooser(true);
    setStatusMsg("");
  }

  async function startTotpSetup() {
    if (!pendingMfa) return;
    setLoading(true);
    setStatusMsg(t("status.totpSetupPreparing"));
    try {
      const setup = await browserApiFetch<TotpEnrollmentStart>("/api/auth/mfa/totp/setup/start", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      setTotpSetup(setup);
      setTotpCode("");
      setTotpLabel("");
      setStatusMsg("");
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.totpSetupStartFailed")));
    } finally {
      setLoading(false);
    }
  }

  // 3-Tage-Frist (bestehende Konten): Einrichtung kommt bei jedem Login, darf übersprungen werden
  async function skipSetup() {
    if (!pendingMfa) return;
    setLoading(true);
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/setup/skip", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      finishLogin(session);
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.totpActivateFailed")));
    } finally {
      setLoading(false);
    }
  }

  async function completeTotpSetup() {
    if (!totpSetup) return;
    setLoading(true);
    setStatusMsg(t("status.totpActivating"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/totp/setup/complete", {
        method: "POST",
        body: JSON.stringify({
          flow_token: totpSetup.flow_token,
          code: totpCode,
          label: totpLabel || null,
        }),
      });
      finishLogin(session);
    } catch (error) {
      setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.totpActivateFailed")));
    } finally {
      setLoading(false);
    }
  }

  async function runPasskeyFlow(mode: "auto" | "manual" = "manual") {
    if (!pendingMfa) return;
    setLoading(true);
    setStatusMsg(
      pendingMfa.status === "setup_required"
        ? t("status.passkeySettingUp")
        : mode === "auto"
          ? t("status.passkeyDialogOpening")
          : t("status.passkeyChecking")
    );
    try {
      if (pendingMfa.status === "setup_required") {
        const start = await browserApiFetch<PasskeyRegistrationStart>("/api/auth/mfa/passkeys/setup/start", {
          method: "POST",
          body: JSON.stringify({ ticket: pendingMfa.ticket }),
        });
        const credential = await createPasskeyCredential(start.public_key);
        const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/passkeys/setup/complete", {
          method: "POST",
          body: JSON.stringify({
            flow_token: start.flow_token,
            label: passkeyLabel || null,
            credential,
          }),
        });
        finishLogin(session);
        return;
      }

      const start = await browserApiFetch<PasskeyAssertionStart>("/api/auth/mfa/passkeys/assertion/start", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      const credential = await getPasskeyAssertion(start.public_key);
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/passkeys/assertion/verify", {
        method: "POST",
        body: JSON.stringify({
          flow_token: start.flow_token,
          credential,
        }),
      });
      finishLogin(session);
    } catch (error) {
      if (mode === "auto") setRefocusPasskeyButton(true);
      // Automatischer Start abgebrochen oder ohne Nutzergeste abgelehnt (Safari): still auf den Knopf
      if (mode === "auto" && isPasskeyCancellation(error)) {
        setStatusMsg("");
      } else {
        setStatusMsg(apiErrorMessage(error, tSecurity, "apiErrors", t("status.passkeyFailed")));
      }
    } finally {
      setLoading(false);
    }
  }

  function renderPasswordStep() {
    return (
      <form className="login-form" onSubmit={submitLocal}>
        <label className="field-stack">
          <span className="field-label">{t("password.emailLabel")}</span>
          <input className="input" type="email" inputMode="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("password.passwordLabel")}</span>
          <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" />
        </label>
        <button type="submit" className="button-secondary login-submit" disabled={loading}>
          {loading ? "…" : t("password.submit")}
        </button>
        {passwordResetAvailable ? (
          <a className="login-forgot-link" href="/auth/forgot-password">{t("password.forgot")}</a>
        ) : null}
        <DocsLink page="konto" anchor="anmelden">{t("password.help")}</DocsLink>
      </form>
    );
  }

  function renderSetupStep() {
    if (!pendingMfa) return null;
    return (
      <div className="grid">
        <div className="security-summary-card">
          <div>
            <div className="eyebrow">{t("mfa.mandatorySetupEyebrow")}</div>
            <strong>{t("mfa.requiredTitle")}</strong>
            <div className="muted">
              {pendingMfa.required_by_tenant && pendingMfa.tenant_name
                ? t("mfa.requiredTenantDescription", { user: pendingMfa.user_display_name, tenant: pendingMfa.tenant_name })
                : pendingMfa.tenant_name
                ? t("mfa.requiredAdminDescription", { user: pendingMfa.user_display_name, tenant: pendingMfa.tenant_name })
                : t("mfa.requiredGenericDescription", { user: pendingMfa.user_display_name })}
            </div>
            {pendingMfa.can_skip && pendingMfa.grace_until ? (
              <div className="muted">{t("mfa.graceDescription", { until: formatDateTime(pendingMfa.grace_until, locale) })}</div>
            ) : null}
          </div>
          {pendingMfa.can_skip && pendingMfa.grace_until ? (
            <button type="button" className="button-secondary" disabled={loading} onClick={() => void skipSetup()}>{t("mfa.graceSkip")}</button>
          ) : null}
        </div>

        <div className="wizard-steps">
          <div className="wizard-step">
            <div className="wizard-step-dot is-done">1</div>
            <div className="wizard-step-label is-active">{t("mfa.stepChooseMethod")}</div>
          </div>
          <div className="wizard-step-line is-done" />
          <div className="wizard-step">
            <div className={`wizard-step-dot${totpSetup || activeMethod === "webauthn" ? " is-active" : ""}`}>2</div>
            <div className="wizard-step-label">{t("mfa.stepConfirm")}</div>
          </div>
          <div className="wizard-step-line" />
          <div className="wizard-step">
            <div className="wizard-step-dot">3</div>
            <div className="wizard-step-label">{t("mfa.stepFinish")}</div>
          </div>
        </div>

        <div className="login-mfa-methods">
          <button
            type="button"
            className={activeMethod === "totp" ? "wizard-purpose-card is-selected" : "wizard-purpose-card"}
            onClick={() => setActiveMethod("totp")}
          >
            <div className="wizard-purpose-title">{t("mfa.methodTotpTitle")}</div>
            <div className="wizard-purpose-desc">{t("mfa.methodTotpDescription")}</div>
          </button>
          <button
            type="button"
            className={activeMethod === "webauthn" ? "wizard-purpose-card is-selected" : "wizard-purpose-card"}
            onClick={() => setActiveMethod("webauthn")}
            disabled={!pendingMfa.can_add_passkey || !canUsePasskeys}
          >
            <div className="wizard-purpose-title">{t("mfa.methodPasskeyTitle")}</div>
            <div className="wizard-purpose-desc">
              {canUsePasskeys && pendingMfa.can_add_passkey ? t("mfa.methodPasskeyDescriptionAvailable") : t("mfa.methodPasskeyDescriptionUnavailable")}
            </div>
          </button>
        </div>

        {activeMethod === "totp" ? (
          <article className="security-method-card">
            <div className="security-method-header">
              <div>
                <div className="eyebrow">{t("mfa.stepByStepEyebrow")}</div>
                <h3>{t("mfa.totpSetupHeading")}</h3>
              </div>
              <span className="pill">{t("mfa.mandatoryPill")}</span>
            </div>
            {!totpSetup ? (
              <button type="button" className="button-secondary" onClick={() => void startTotpSetup()} disabled={loading}>
                {t("mfa.startTotpSetup")}
              </button>
            ) : (
              <TotpEnrollCard
                setup={totpSetup}
                label={totpLabel}
                onLabelChange={setTotpLabel}
                labelPlaceholder={t("mfa.totpLabelPlaceholder")}
                code={totpCode}
                onCodeChange={setTotpCode}
                onSubmit={() => void completeTotpSetup()}
                busy={loading}
                submitLabel={t("mfa.totpActivateAndLogin")}
                submitBusyLabel={t("mfa.totpActivatingShort")}
              />
            )}
          </article>
        ) : (
          <article className="security-method-card">
            <div className="security-method-header">
              <div>
                <div className="eyebrow">{t("mfa.stepByStepEyebrow")}</div>
                <h3>{t("mfa.passkeySetupHeading")}</h3>
              </div>
              <span className="pill">{t("mfa.recommendedPill")}</span>
            </div>
            <p className="muted">
              {t("mfa.passkeySetupDescription")}
            </p>
            <label className="field-stack">
              <span className="field-label">{t("mfa.designationLabel")}</span>
              <input value={passkeyLabel} onChange={(event) => setPasskeyLabel(event.target.value)} placeholder={t("mfa.passkeyLabelPlaceholder")} />
            </label>
            <button type="button" className="button-secondary" disabled={loading || !canUsePasskeys || !pendingMfa.can_add_passkey} onClick={() => void runPasskeyFlow()}>
              {loading ? t("status.passkeySettingUp") : t("mfa.setupPasskeyAndLogin")}
            </button>
          </article>
        )}
      </div>
    );
  }

  function renderVerifyStep() {
    if (!pendingMfa) return null;
    const canSwitchMethods = pendingMfa.available_methods.length > 1;
    if (showMethodChooser) {
      return (
        <div className="mfa-screen mfa-screen-choice">
          <div className="mfa-screen-header mfa-screen-header-left">
            <h1>{t("mfa.chooseMethodTitle")}</h1>
            <p>{t("mfa.chooseMethodSubtitle")}</p>
          </div>

          <div className="mfa-choice-list">
            {hasPasskey ? (
              <button
                type="button"
                className="mfa-choice-card"
                onClick={() => selectVerificationMethod("webauthn")}
                disabled={!canUsePasskeys}
              >
                <span className="mfa-choice-icon mfa-choice-icon-passkey">
                  <MfaPasskeyIcon width={28} height={28} />
                </span>
                <span className="mfa-choice-copy">
                  <strong>{t("mfa.methodPasskeyTitle")}</strong>
                  <span>
                    {canUsePasskeys
                      ? t("mfa.passkeyChoiceAvailable")
                      : t("mfa.methodPasskeyDescriptionUnavailable")}
                  </span>
                </span>
              </button>
            ) : null}
            {hasTotp ? (
              <button type="button" className="mfa-choice-card" onClick={() => selectVerificationMethod("totp")}>
                <span className="mfa-choice-icon">
                  <MfaCodeIcon width={28} height={28} />
                </span>
                <span className="mfa-choice-copy">
                  <strong>{t("mfa.codeChoiceTitle")}</strong>
                  <span>{t("mfa.codeChoiceDescription")}</span>
                </span>
              </button>
            ) : null}
          </div>

          <div className="mfa-footer-stack">
            <button type="button" className="button-secondary button-ghost login-secondary-button login-secondary-button-centered" onClick={resetMfaFlow}>
              {t("mfa.backToLogin")}
            </button>
          </div>
        </div>
      );
    }

    if (activeMethod === "totp") {
      return (
        <div className="mfa-screen mfa-screen-code">
          <div className="mfa-icon-badge mfa-icon-badge-large mfa-icon-badge-left">
            <MfaCodeIcon width={34} height={34} />
          </div>

          <div className="mfa-screen-header mfa-screen-header-left">
            <h1>{t("mfa.confirmCodeTitle")}</h1>
            <p>{t("mfa.confirmCodeSubtitle")}</p>
          </div>

          <form
            className="mfa-code-form"
            onSubmit={(event) => {
              event.preventDefault();
              void verifyTotp();
            }}
          >
            <div className="mfa-code-inputs">
              {totpDigits.map((digit, index) => (
                <input
                  key={index}
                  ref={(node) => {
                    totpDigitRefs.current[index] = node;
                  }}
                  className="mfa-code-input"
                  value={digit}
                  onChange={(event) => handleTotpDigitChange(index, event)}
                  onKeyDown={(event) => handleTotpDigitKeyDown(index, event)}
                  onPaste={(event) => handleTotpPaste(index, event)}
                  onFocus={(event) => event.currentTarget.select()}
                  inputMode="numeric"
                  autoComplete={index === 0 ? "one-time-code" : "off"}
                  aria-label={t("mfa.codeDigitLabel", { n: index + 1 })}
                  maxLength={1}
                />
              ))}
            </div>

            <button type="submit" className="button-secondary login-submit mfa-primary-button" disabled={totpCode.length !== MFA_CODE_LENGTH || loading}>
              {loading ? t("mfa.checking") : t("mfa.confirmButton")}
            </button>
          </form>

          <div className={`mfa-footer-links${canSwitchMethods ? " mfa-footer-links-split" : ""}`}>
            <button type="button" className="button-secondary button-ghost login-secondary-button" onClick={resetMfaFlow}>
              {t("mfa.backToLogin")}
            </button>
            {canSwitchMethods ? (
              <button type="button" className="button-secondary button-ghost login-secondary-button" onClick={openMethodChooser}>
                {t("mfa.chooseOtherOption")}
              </button>
            ) : null}
          </div>
        </div>
      );
    }

    return (
      <div className="mfa-screen mfa-screen-passkey">
        <div className="mfa-icon-badge mfa-icon-badge-xl">
          <MfaPasskeyIcon width={40} height={40} />
        </div>

        <div className="mfa-screen-header mfa-screen-header-center">
          <h1>{t("mfa.confirmPasskeyTitle")}</h1>
          <p>{t("mfa.confirmPasskeySubtitle")}</p>
        </div>

        <button
          ref={passkeyButtonRef}
          type="button"
          className="button-secondary login-submit mfa-primary-button"
          disabled={loading || !canUsePasskeys}
          onClick={() => void runPasskeyFlow("manual")}
        >
          {loading ? t("mfa.opening") : canUsePasskeys ? t("mfa.continueButton") : t("mfa.passkeyUnavailable")}
        </button>

        <div className="mfa-footer-stack">
          {canSwitchMethods ? (
            <button type="button" className="button-secondary button-ghost login-secondary-button login-secondary-button-centered" onClick={openMethodChooser}>
              {t("mfa.chooseOtherOption")}
            </button>
          ) : null}
          <button type="button" className="button-secondary button-ghost login-secondary-button login-secondary-button-centered" onClick={resetMfaFlow}>
            {t("mfa.backToLogin")}
          </button>
        </div>
      </div>
    );
  }

  const isVerifyScreen = pendingMfa?.status === "verification_required";
  const loginPanelClassName = pendingMfa?.status === "setup_required" ? "login-panel login-panel-wide" : "login-panel";
  const loginTitle = pendingMfa?.status === "setup_required" ? t("secureTitle") : t("title");

  return (
    <main className="login-frame">
      <section className={loginPanelClassName}>
        {maintenance ? <MaintenanceNotice status={maintenance} /> : null}
        {!isVerifyScreen ? (
          <>
            <div className="login-brand">
              <div className={`login-avatar${resolvedTenant?.profile_image_url ? "" : " login-avatar-fallback"}`}>
                {resolvedTenant?.profile_image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={resolvedTenant.profile_image_url} alt={resolvedTenant.tenant_name} />
                ) : (
                  <span>hX</span>
                )}
              </div>
              <div className="eyebrow">hocX</div>
            </div>

            <div className="login-heading">
              <h1>{loginTitle}</h1>
              {resolvedTenant && !pendingMfa ? <p className="login-subtitle">{t("forTenant", { tenant: resolvedTenant.tenant_name })}</p> : null}
              {pendingMfa ? <p className="login-subtitle">{pendingMfa.user_email}</p> : null}
            </div>
          </>
        ) : null}

        {maintenanceActive ? null
          : !pendingMfa ? renderPasswordStep()
          : pendingMfa.status === "setup_required" ? renderSetupStep()
          : pendingMfa.status === "email_verification_required" ? renderEmailStep()
          : renderVerifyStep()}

        {pendingMfa?.status === "setup_required" ? (
          <div className="table-actions table-actions-start">
            <button type="button" className="button-secondary button-ghost login-secondary-button" onClick={resetMfaFlow}>
              {t("mfa.backToLoginPanel")}
            </button>
          </div>
        ) : null}

        {statusMsg && <p className={isVerifyScreen ? "login-status login-status-mfa" : "login-status"} role="alert">{statusMsg}</p>}
        {isVerifyScreen ? <p className="field-help">{t("mfa.lostFactorHint")}</p> : null}
        {isVerifyScreen ? <VersionNotice className="login-version login-version-in-panel" /> : null}
      </section>
      {!isVerifyScreen ? <CopyrightNotice className="login-copyright" /> : null}
    </main>
  );
}
