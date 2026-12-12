"use client";

import { FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import {
  OneTimeCodeInput,
  ONE_TIME_CODE_LENGTH,
  PasswordInput,
  SigninActions,
  SigninAlert,
  SigninBack,
  SigninBrand,
  SigninChoiceList,
  SigninFooter,
  SigninFrame,
  SigninHeading,
  SigninIcon,
  SigninLostHint,
  SigninRadioCards,
  SigninSpinner,
  SigninSvg,
  type SigninTenant,
} from "@/components/auth/signin";
import { MaintenanceNotice } from "@/components/maintenance/maintenance-notice";
import { TotpQrCode } from "@/components/security/totp-qr-code";
import { CopyField } from "@/components/ui/copy-field";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { attemptBridgeRedirect } from "@/lib/bridge-redirect";
import { takeConsentReturn } from "@/lib/claude-access/consent-return";
import { useMaintenanceStatus } from "@/lib/maintenance";
import { getRuntimeConfig } from "@/lib/runtime-config";
import { clearSessionCaches, reloadForSession } from "@/lib/session-caches";
import { formatDateTime } from "@/lib/utils/format";
import { browserSupportsPasskeys, createPasskeyCredential, getPasskeyAssertion } from "@/lib/webauthn";
import { isPasskeyCancellation } from "@/lib/webauthn-errors";
import { LoginResponse, PasskeyAssertionStart, PasskeyRegistrationStart, PendingMfaLogin, SessionInfo, TotpEnrollmentStart } from "@/types/api";

type ResolvedTenant = { tenant_id: number; tenant_name: string; profile_image_url: string | null };
type Notice = { tone: "info" | "success"; text: string } | null;
type View = "maintenance" | "login" | "setup" | "setupApp" | "email" | "chooser" | "totp" | "passkey";

const TITLE_ID = "signin-title";
const ERROR_ID = "signin-error";
// Schritte mit Code-Feld fokussieren das Feld selbst (autoFocus), alle anderen den Titel.
const AUTOFOCUS_VIEWS: View[] = ["login", "totp", "email", "setupApp"];
const CODE_ERRORS = new Set(["totp_invalid", "email_code_invalid"]);

/**
 * Anmeldung der App (Design «hocX Anmeldung», 1.11). Abläufe und Sicherheitsregeln sind
 * unverändert: Passwort → je nach Antwort des Backends zweiter Faktor (Passkey zuerst, wenn er
 * bevorzugt ist und der Browser ihn kann), Code per E-Mail bei erhöhtem Risiko oder Einrichtung des
 * zweiten Faktors (mit Aufschub, solange das Backend ihn erlaubt). Fehlermeldungen kommen als Code
 * vom Backend und verraten nie, ob ein Konto existiert.
 */
export default function LoginPage() {
  const t = useTranslations("auth");
  const ts = useTranslations("auth.signin");
  const tSecurity = useTranslations("security");
  const locale = useLocale();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resolvedTenant, setResolvedTenant] = useState<ResolvedTenant | null>(null);
  const [error, setError] = useState("");
  const [errorKind, setErrorKind] = useState<"credentials" | "code" | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [busyLabel, setBusyLabel] = useState("");
  const [loading, setLoading] = useState(false);
  const [pendingMfa, setPendingMfa] = useState<PendingMfaLogin | null>(null);
  const [activeMethod, setActiveMethod] = useState<"totp" | "webauthn">("totp");
  const [totpCode, setTotpCode] = useState("");
  const [emailCode, setEmailCode] = useState("");
  const [totpSetup, setTotpSetup] = useState<TotpEnrollmentStart | null>(null);
  const [showSetupKey, setShowSetupKey] = useState(false);
  const [showMethodChooser, setShowMethodChooser] = useState(false);
  // Hat die Person die Auswahl selbst geöffnet, führt «Zurück» zur vorherigen Methode, sonst zur Anmeldung.
  const [chooserFromMethod, setChooserFromMethod] = useState(false);
  // «Passwort vergessen?» nur, wenn der Plattform-Admin den E-Mail-Versand eingerichtet hat.
  const [passwordResetAvailable, setPasswordResetAvailable] = useState(false);

  // Die Anmeldeseite erscheint nach Abmelden und nach abgelaufener Sitzung ohne Neuladen: was der
  // Tab vom vorherigen Konto zwischengespeichert hat, darf das nächste nicht sehen.
  useEffect(() => {
    clearSessionCaches();
  }, []);

  // Weitergeleitet, weil die Organisation MFA verlangt (lib/api/client.ts): kurz erklären.
  useEffect(() => {
    const reason = new URLSearchParams(window.location.search).get("reason");
    if (reason === "mfa_setup_required") {
      setNotice({ tone: "info", text: t("mfa.setupRequiredRedirect") });
    } else if (reason === "passkey_required") {
      // Passkey-Pflicht der Organisation (1.13): Sitzung ohne Passkey beendet
      setNotice({ tone: "info", text: t("mfa.passkeyRequiredRedirect") });
    } else if (reason === "device_binding_required") {
      // Gerätegebundene Sitzung (DBSC, 1.14): Kurzzeit-Cookie fehlte, Sitzung beendet
      setNotice({ tone: "info", text: t("mfa.deviceBindingRedirect") });
    }
    // Link «Neuen Passkey einrichten» aus der Mail nach dem Zurücksetzen (#passkey-reset=…):
    // Fragment sofort aus Adresszeile und Verlauf entfernen
    const resetToken = new URLSearchParams(window.location.hash.slice(1)).get("passkey-reset");
    if (resetToken) {
      passkeyResetTokenRef.current = resetToken;
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      setNotice({ tone: "info", text: t("mfa.passkeyResetLink") });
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
  // Passkey-Einrichtung im Login gescheitert (1.15): Hinweis auf Handy/Sicherheitsschlüssel statt Sackgasse
  const [passkeySetupFailed, setPasskeySetupFailed] = useState(false);
  // Einrichtungslink nach dem Zurücksetzen der Passkeys (1.15, Notweg): Token aus dem URL-Fragment,
  // nur im Speicher dieser Seite und nur im Request-Body (SECURITY-RULES 3.2)
  const passkeyResetTokenRef = useRef<string | null>(null);
  // Während voller Wartung ist die Anmeldung serverseitig gesperrt (503) - hier nur sichtbar machen.
  const { status: maintenance } = useMaintenanceStatus();
  const maintenanceActive = maintenance?.active === true;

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
          // Volles Laden: der Tab kann noch Seiten eines anderen Kontos im Router-Cache halten
          reloadForSession("/");
        }
      } catch {}
    }
    void init();
  }, []);

  useEffect(() => {
    if (!pendingMfa) {
      setShowMethodChooser(false);
      autoStartedPasskeyTicketRef.current = null;
      return;
    }
    if (pendingMfa.status === "setup_required") {
      setShowMethodChooser(false);
      setActiveMethod((canUsePasskeys && pendingMfa.can_add_passkey) || pendingMfa.can_add_totp === false ? "webauthn" : "totp");
      return;
    }
    setShowMethodChooser(shouldRequireMethodChoice);
    setChooserFromMethod(false);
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

  const view: View = maintenanceActive
    ? "maintenance"
    : !pendingMfa
      ? "login"
      : pendingMfa.status === "setup_required"
        ? totpSetup ? "setupApp" : "setup"
        : pendingMfa.status === "email_verification_required"
          ? "email"
          : showMethodChooser
            ? "chooser"
            : activeMethod === "totp" ? "totp" : "passkey";

  // Schrittwechsel: Fokus auf den neuen Titel (Screenreader hören, wo sie sind), ausser der Schritt
  // fokussiert selbst ein Eingabefeld. Der erste Aufbau der Seite bleibt beim Autofokus des Felds.
  const previousViewRef = useRef<View | null>(null);
  useEffect(() => {
    const previous = previousViewRef.current;
    previousViewRef.current = view;
    if (previous === null || previous === view || AUTOFOCUS_VIEWS.includes(view)) return;
    document.getElementById(TITLE_ID)?.focus();
  }, [view]);

  function clearMessages() {
    setError("");
    setErrorKind(null);
    setNotice(null);
  }

  function showError(caught: unknown, fallback: string) {
    const code = apiErrorCode(caught);
    // Falsche E-Mail und falsches Passwort ergeben im Backend dieselbe Antwort (kein Konto-Orakel);
    // die Seite sagt deshalb nie, welches von beiden nicht stimmt.
    if (code === "invalid_credentials") {
      setError(ts("invalidCredentials"));
      setErrorKind("credentials");
      return;
    }
    setError(apiErrorMessage(caught, tSecurity, "apiErrors", fallback));
    setErrorKind(code && CODE_ERRORS.has(code) ? "code" : null);
  }

  function resetMfaFlow() {
    setPasskeySetupFailed(false);
    setPendingMfa(null);
    setTotpSetup(null);
    setTotpCode("");
    setEmailCode("");
    setShowSetupKey(false);
    setShowMethodChooser(false);
    setChooserFromMethod(false);
    autoStartedPasskeyTicketRef.current = null;
    clearMessages();
  }

  function finishLogin(session: LoginResponse, target: `/${string}` = "/") {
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
    // Volles Laden statt router.replace: «Zurück» darf keine Seite eines vorher angemeldeten
    // Kontos aus dem Router-Cache zeigen (Nachtlauf 2026-12-03, E2E session-switch-history)
    reloadForSession(target);
  }

  async function submitLocal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    clearMessages();
    setBusyLabel(t("status.loggingIn"));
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
        setEmailCode("");
        setShowMethodChooser(false);
        autoStartedPasskeyTicketRef.current = null;
        return;
      }
      setError(t("status.loginIncomplete"));
    } catch (caught) {
      showError(caught, t("status.loginFailed"));
    } finally {
      setLoading(false);
    }
  }

  // Zusätzliche Prüfung per E-Mail-Code (erhöhtes Risiko, Konto ohne zweiten Faktor; Auth-Audit 2026-11-20)
  async function verifyEmailCode() {
    if (!pendingMfa || emailCode.length !== ONE_TIME_CODE_LENGTH) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(t("status.codeChecking"));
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
        return;
      }
      setError(t("status.loginIncomplete"));
    } catch (caught) {
      showError(caught, t("status.codeCheckFailed"));
    } finally {
      setLoading(false);
    }
  }

  async function resendEmailCode() {
    if (!pendingMfa) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(ts("busy"));
    try {
      await browserApiFetch<{ status: string }>("/api/auth/challenge/email/resend", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      setEmailCode("");
      setNotice({ tone: "success", text: t("emailChallenge.resent") });
    } catch (caught) {
      showError(caught, t("emailChallenge.resendFailed"));
    } finally {
      setLoading(false);
    }
  }

  async function verifyTotp() {
    if (!pendingMfa || totpCode.length !== ONE_TIME_CODE_LENGTH) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(t("status.codeChecking"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/totp/verify", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket, code: totpCode }),
      });
      if (session.mfa) {
        // Passkey-Pflicht nach Ablauf der Frist (1.13): erst den Passkey einrichten
        setTotpCode("");
        setPendingMfa(session.mfa);
        return;
      }
      finishLogin(session);
    } catch (caught) {
      showError(caught, t("status.codeCheckFailed"));
    } finally {
      setLoading(false);
    }
  }

  function selectVerificationMethod(method: "totp" | "webauthn") {
    setActiveMethod(method);
    setShowMethodChooser(false);
    setTotpCode("");
    clearMessages();
  }

  function openMethodChooser() {
    setShowMethodChooser(true);
    setChooserFromMethod(true);
    clearMessages();
  }

  function closeMethodChooser() {
    if (chooserFromMethod) {
      setShowMethodChooser(false);
      setChooserFromMethod(false);
      clearMessages();
      return;
    }
    resetMfaFlow();
  }

  async function startTotpSetup() {
    if (!pendingMfa) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(ts("setup.preparing"));
    try {
      const setup = await browserApiFetch<TotpEnrollmentStart>("/api/auth/mfa/totp/setup/start", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      setTotpSetup(setup);
      setTotpCode("");
      setShowSetupKey(false);
    } catch (caught) {
      showError(caught, ts("setup.startFailed"));
    } finally {
      setLoading(false);
    }
  }

  // 3-Tage-Frist (bestehende Konten): Einrichtung kommt bei jedem Login, darf übersprungen werden.
  // Ob das erlaubt ist, entscheidet nur das Backend (mfa_skip_not_allowed).
  async function skipSetup() {
    if (!pendingMfa) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(ts("busy"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/setup/skip", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      finishLogin(session);
    } catch (caught) {
      showError(caught, ts("setup.skipFailed"));
    } finally {
      setLoading(false);
    }
  }

  async function completeTotpSetup() {
    if (!totpSetup || totpCode.length !== ONE_TIME_CODE_LENGTH) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(ts("setup.activating"));
    try {
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/totp/setup/complete", {
        method: "POST",
        body: JSON.stringify({ flow_token: totpSetup.flow_token, code: totpCode, label: null }),
      });
      finishLogin(session);
    } catch (caught) {
      showError(caught, ts("setup.activateFailed"));
    } finally {
      setLoading(false);
    }
  }

  async function runPasskeyFlow(mode: "auto" | "manual" = "manual") {
    if (!pendingMfa) return;
    setLoading(true);
    clearMessages();
    setBusyLabel(
      pendingMfa.status === "setup_required"
        ? t("status.passkeySettingUp")
        : mode === "auto"
          ? t("status.passkeyDialogOpening")
          : t("status.passkeyChecking")
    );
    try {
      if (pendingMfa.status === "setup_required") {
        const resetToken = passkeyResetTokenRef.current;
        const start = await browserApiFetch<PasskeyRegistrationStart>("/api/auth/mfa/passkeys/setup/start", {
          method: "POST",
          body: JSON.stringify({ ticket: pendingMfa.ticket, ...(resetToken ? { reset_token: resetToken } : {}) }),
        });
        let credential: Awaited<ReturnType<typeof createPasskeyCredential>>;
        try {
          credential = await createPasskeyCredential(start.public_key);
        } catch (caught) {
          setPasskeySetupFailed(true);
          throw caught;
        }
        const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/passkeys/setup/complete", {
          method: "POST",
          body: JSON.stringify({ flow_token: start.flow_token, label: null, credential }),
        });
        passkeyResetTokenRef.current = null;
        // Passkey-Pflicht (1.15): danach ins Profil, dort steht der Schritt «Zweiten Passkey hinzufügen»
        finishLogin(session, pendingMfa.passkey_required ? "/profile/security" : "/");
        return;
      }

      const start = await browserApiFetch<PasskeyAssertionStart>("/api/auth/mfa/passkeys/assertion/start", {
        method: "POST",
        body: JSON.stringify({ ticket: pendingMfa.ticket }),
      });
      const credential = await getPasskeyAssertion(start.public_key);
      const session = await browserApiFetch<LoginResponse>("/api/auth/mfa/passkeys/assertion/verify", {
        method: "POST",
        body: JSON.stringify({ flow_token: start.flow_token, credential }),
      });
      finishLogin(session);
    } catch (caught) {
      if (mode === "auto") setRefocusPasskeyButton(true);
      // Automatischer Start abgebrochen oder ohne Nutzergeste abgelehnt (Safari): still auf den Knopf
      if (!(mode === "auto" && isPasskeyCancellation(caught))) {
        showError(caught, t("status.passkeyFailed"));
      }
    } finally {
      setLoading(false);
    }
  }

  const account = pendingMfa ? { name: pendingMfa.user_display_name, email: pendingMfa.user_email } : null;
  const tenant: SigninTenant | null = resolvedTenant ? { name: resolvedTenant.tenant_name, imageUrl: resolvedTenant.profile_image_url } : null;

  function messages() {
    return (
      <>
        {error ? <SigninAlert tone="error" id={ERROR_ID}>{error}</SigninAlert> : null}
        {notice ? <SigninAlert tone={notice.tone}>{notice.text}</SigninAlert> : null}
      </>
    );
  }

  function primaryLabel(label: string): ReactNode {
    return loading ? (
      <>
        <SigninSpinner />
        {busyLabel || ts("busy")}
      </>
    ) : (
      label
    );
  }

  const lostHint = <SigninLostHint>{ts("lostFactor")}</SigninLostHint>;

  function renderLogin() {
    const invalid = errorKind === "credentials";
    return (
      <>
        <SigninBrand tenant={tenant} />
        <form className="signin-form" onSubmit={submitLocal}>
          <div className="signin-body">
            <SigninHeading id={TITLE_ID} title={ts("login.title")} />
            {messages()}
            <div className="field-stack signin-field">
              <label className="field-label" htmlFor="signin-email">{ts("emailLabel")}</label>
              <input
                id="signin-email"
                className="input signin-input"
                type="email"
                inputMode="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                required
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                autoFocus
                aria-invalid={invalid || undefined}
                aria-describedby={invalid ? ERROR_ID : undefined}
              />
            </div>
            <PasswordInput
              id="signin-password"
              label={ts("passwordLabel")}
              value={password}
              onChange={setPassword}
              autoComplete="current-password"
              invalid={invalid}
              describedBy={invalid ? ERROR_ID : undefined}
              side={passwordResetAvailable ? <a className="signin-link" href="/auth/forgot-password">{ts("login.forgot")}</a> : null}
            />
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={loading}>
              {primaryLabel(ts("login.submit"))}
            </button>
          </SigninActions>
        </form>
        <SigninFooter />
      </>
    );
  }

  function renderMaintenance() {
    return (
      <>
        <SigninBrand tenant={tenant} />
        <div className="signin-body">
          <SigninHeading id={TITLE_ID} title={ts("login.title")} />
          {maintenance ? (
            <div className="signin-maintenance">
              <SigninSvg name="wrench" size={18} strokeWidth={2} />
              <MaintenanceNotice status={maintenance} />
            </div>
          ) : null}
        </div>
        <SigninFooter />
      </>
    );
  }

  function renderPasskey() {
    if (!pendingMfa) return null;
    const canSwitch = pendingMfa.available_methods.length > 1;
    return (
      <>
        <SigninBack onBack={resetMfaFlow} account={account} />
        <div className="signin-body">
          <SigninIcon name="passkey" />
          <SigninHeading id={TITLE_ID} title={ts("passkey.title")} lead={ts("passkey.lead")} />
          {messages()}
        </div>
        <SigninActions>
          <button
            ref={passkeyButtonRef}
            type="button"
            className="button-primary signin-primary"
            disabled={loading || !canUsePasskeys}
            onClick={() => void runPasskeyFlow("manual")}
          >
            {canUsePasskeys ? primaryLabel(ts("passkey.submit")) : ts("passkey.unavailable")}
          </button>
          {canSwitch ? (
            <button type="button" className="button-ghost signin-secondary" onClick={openMethodChooser} disabled={loading}>
              {ts("otherMethod")}
            </button>
          ) : null}
        </SigninActions>
        {lostHint}
      </>
    );
  }

  function renderTotp() {
    if (!pendingMfa) return null;
    const canSwitch = pendingMfa.available_methods.length > 1;
    return (
      <>
        <SigninBack onBack={resetMfaFlow} account={account} />
        <form className="signin-form" onSubmit={(event) => { event.preventDefault(); void verifyTotp(); }}>
          <div className="signin-body">
            <SigninHeading id={TITLE_ID} title={ts("totp.title")} lead={ts("totp.lead")} />
            {messages()}
            {pendingMfa.passkey_required && pendingMfa.passkey_grace_until ? (
              <p className="signin-note">{ts("totp.passkeyGraceNote", { until: formatDateTime(pendingMfa.passkey_grace_until, locale) })}</p>
            ) : null}
            <OneTimeCodeInput
              label={ts("totp.codeLabel")}
              hint={ts("totp.codeHint")}
              value={totpCode}
              onChange={(code) => { setTotpCode(code); if (errorKind === "code") setErrorKind(null); }}
              autoFocus
              disabled={loading}
              invalid={errorKind === "code"}
              describedBy={error ? ERROR_ID : undefined}
            />
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={loading || totpCode.length !== ONE_TIME_CODE_LENGTH}>
              {primaryLabel(ts("confirm"))}
            </button>
            {canSwitch ? (
              <button type="button" className="button-ghost signin-secondary" onClick={openMethodChooser} disabled={loading}>
                {ts("otherMethod")}
              </button>
            ) : null}
          </SigninActions>
        </form>
        {lostHint}
      </>
    );
  }

  function renderChooser() {
    return (
      <>
        <SigninBack onBack={closeMethodChooser} account={account} />
        <div className="signin-body">
          <SigninHeading id={TITLE_ID} title={ts("chooser.title")} />
          {messages()}
          <SigninChoiceList
            label={ts("chooser.title")}
            onPick={(key) => selectVerificationMethod(key === "webauthn" ? "webauthn" : "totp")}
            choices={[
              ...(hasPasskey
                ? [{
                    key: "webauthn",
                    icon: "passkey" as const,
                    title: ts("method.passkey"),
                    description: canUsePasskeys ? ts("method.passkeyDescription") : ts("method.passkeyUnavailable"),
                    disabled: !canUsePasskeys,
                  }]
                : []),
              ...(hasTotp ? [{ key: "totp", icon: "app" as const, title: ts("method.totpVerify"), description: ts("method.totpVerifyDescription") }] : []),
            ]}
          />
        </div>
        {lostHint}
      </>
    );
  }

  function renderEmail() {
    return (
      <>
        <SigninBack onBack={resetMfaFlow} account={account} />
        <form className="signin-form" onSubmit={(event) => { event.preventDefault(); void verifyEmailCode(); }}>
          <div className="signin-body">
            <SigninIcon name="mail" />
            <SigninHeading id={TITLE_ID} title={ts("email.title")} lead={ts("email.lead")} />
            {messages()}
            <OneTimeCodeInput
              label={ts("email.codeLabel")}
              hint={ts("email.codeHint")}
              value={emailCode}
              onChange={(code) => { setEmailCode(code); if (errorKind === "code") setErrorKind(null); }}
              autoFocus
              disabled={loading}
              invalid={errorKind === "code"}
              describedBy={error ? ERROR_ID : undefined}
            />
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={loading || emailCode.length !== ONE_TIME_CODE_LENGTH}>
              {primaryLabel(ts("confirm"))}
            </button>
            <button type="button" className="button-ghost signin-secondary" onClick={() => void resendEmailCode()} disabled={loading}>
              {ts("email.resend")}
            </button>
          </SigninActions>
        </form>
      </>
    );
  }

  function renderSetup() {
    if (!pendingMfa) return null;
    const passkeyPossible = canUsePasskeys && pendingMfa.can_add_passkey;
    const lead = pendingMfa.required_by_tenant && pendingMfa.tenant_name
      ? ts("setup.leadTenant", { tenant: pendingMfa.tenant_name })
      : pendingMfa.tenant_name
        ? ts("setup.leadAdmin", { tenant: pendingMfa.tenant_name })
        : ts("setup.leadGeneric");
    const canSkip = pendingMfa.can_skip === true;
    const passkeyOnly = pendingMfa.passkey_required === true && pendingMfa.can_add_totp === false;
    return (
      <>
        <SigninBack onBack={resetMfaFlow} account={account} />
        <form
          className="signin-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (activeMethod === "webauthn") void runPasskeyFlow();
            else void startTotpSetup();
          }}
        >
          <div className="signin-body">
            <SigninIcon name="shieldCheck" tone="success" />
            <SigninHeading id={TITLE_ID} title={ts("setup.title")} lead={passkeyOnly ? ts("setup.leadPasskey") : lead} />
            {messages()}
            {passkeyOnly && !passkeyPossible ? (
              <p className="signin-note">{canUsePasskeys ? ts("setup.passkeyElsewhere") : ts("setup.deviceUnsupported")}</p>
            ) : null}
            {passkeyOnly && passkeyPossible && passkeySetupFailed ? <p className="signin-note">{ts("setup.deviceHelp")}</p> : null}
            <SigninRadioCards
              name="signin-setup-method"
              label={ts("setup.methodLabel")}
              value={activeMethod}
              onChange={(key) => { setActiveMethod(key === "webauthn" ? "webauthn" : "totp"); clearMessages(); }}
              choices={[
                {
                  key: "webauthn",
                  icon: "passkey",
                  title: ts("method.passkey"),
                  description: passkeyPossible ? ts("method.passkeyDescription") : ts("method.passkeyUnavailable"),
                  badge: passkeyPossible ? ts("setup.recommended") : undefined,
                  disabled: !passkeyPossible,
                },
                ...(passkeyOnly ? [] : [{ key: "totp", icon: "app" as const, title: ts("method.totpSetup"), description: ts("method.totpSetupDescription") }]),
              ]}
            />
            {canSkip && pendingMfa.grace_until ? (
              <p className="signin-note">{ts("setup.graceNote", { until: formatDateTime(pendingMfa.grace_until, locale) })}</p>
            ) : null}
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={loading || (activeMethod === "webauthn" && !passkeyPossible)}>
              {primaryLabel(ts("setup.next"))}
            </button>
            {canSkip ? (
              <button type="button" className="button-ghost signin-secondary" onClick={() => void skipSetup()} disabled={loading}>
                {ts("setup.later")}
              </button>
            ) : null}
          </SigninActions>
        </form>
      </>
    );
  }

  function renderSetupApp() {
    if (!totpSetup) return null;
    const keyToggle = (
      <button type="button" className="signin-link" onClick={() => setShowSetupKey((current) => !current)} aria-expanded={showSetupKey} aria-controls="signin-setup-key">
        {showSetupKey ? ts("setupApp.hideKey") : ts("setupApp.showKey")}
      </button>
    );
    return (
      <>
        <SigninBack onBack={() => { setTotpSetup(null); setTotpCode(""); setShowSetupKey(false); clearMessages(); }} account={account} />
        <form className="signin-form" onSubmit={(event) => { event.preventDefault(); void completeTotpSetup(); }}>
          <div className="signin-body">
            <SigninHeading id={TITLE_ID} title={ts("setupApp.title")} />
            {messages()}
            <div className="signin-connect">
              <strong>{ts("setupApp.step1")}</strong>
              {/* Smartphone: die App direkt öffnen; Desktop: QR-Code fürs Handy. Je nur eine Variante sichtbar. */}
              <div className="signin-connect-phone">
                <a className="button-secondary signin-connect-open" href={totpSetup.provisioning_uri}>
                  <SigninSvg name="phone" size={18} />
                  {ts("setupApp.openApp")}
                </a>
                <span className="signin-connect-text">{ts("setupApp.otherDevice")} {keyToggle}</span>
              </div>
              <div className="signin-connect-desk">
                <TotpQrCode value={totpSetup.provisioning_uri} size={112} />
                <span className="signin-connect-text">{ts("setupApp.scan")} {keyToggle}</span>
              </div>
              {showSetupKey ? (
                <div id="signin-setup-key" className="signin-connect-key">
                  <CopyField label={ts("setupApp.keyLabel")} value={totpSetup.manual_entry_key} />
                </div>
              ) : null}
            </div>
            <OneTimeCodeInput
              label={ts("setupApp.codeLabel")}
              hint={ts("setupApp.step2")}
              value={totpCode}
              onChange={(code) => { setTotpCode(code); if (errorKind === "code") setErrorKind(null); }}
              autoFocus
              disabled={loading}
              invalid={errorKind === "code"}
              describedBy={error ? ERROR_ID : undefined}
            />
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={loading || totpCode.length !== ONE_TIME_CODE_LENGTH}>
              {primaryLabel(ts("setupApp.submit"))}
            </button>
          </SigninActions>
        </form>
      </>
    );
  }

  const content = {
    maintenance: renderMaintenance,
    login: renderLogin,
    setup: renderSetup,
    setupApp: renderSetupApp,
    email: renderEmail,
    chooser: renderChooser,
    totp: renderTotp,
    passkey: renderPasskey,
  }[view]();

  return (
    <SigninFrame busy={loading} labelledBy={TITLE_ID}>
      {/* Angekündigte Wartung: Hinweis oben in der Karte (volle Wartung zeigt der eigene Schritt) */}
      {maintenance && !maintenanceActive ? <MaintenanceNotice status={maintenance} /> : null}
      {content}
    </SigninFrame>
  );
}
