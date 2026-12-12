"use client";

import { reloadForSession } from "@/lib/session-caches";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { PasswordInput, SigninActions, SigninAlert, SigninBack, SigninBrand, SigninFrame, SigninHeading, SigninIcon, SigninSpinner } from "@/components/auth/signin";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { attemptBridgeRedirect } from "@/lib/bridge-redirect";
import { offerPasswordSave } from "@/lib/password-manager";
import { evaluatePassword } from "@/lib/password-strength";
import { browserSupportsPasskeys } from "@/lib/webauthn";
import type { AccountLinkComplete, AccountLinkPreview, PendingMfaLogin, SetupSummary } from "@/types/api";

import { FactorResult, InviteFactorStep } from "./invite-factor-step";
import { PasswordStrengthMeter } from "./password-strength-meter";

/**
 * Neues Passwort über einen Einmal-Link aus der E-Mail: «Passwort vergessen» oder Einladung
 * (Benachrichtigungen Phase 3, backend/app/notifications/account.py).
 *
 * Das Token kommt im URL-Fragment (`#token=…`, SECURITY-RULES 3.2): Der Browser schickt es an
 * keinen Server, die Seite entfernt es sofort aus Adresszeile und Verlauf und sendet es nur im
 * Request-Body.
 *
 * Einladung = Erstlogin in drei Schritten (Design «hocX Erstlogin Einladung»): Passwort → zweiter
 * Faktor → Fertig. Nach dem Passwort liefert das Backend ein Login-Ticket (nur im Body); mit dem
 * bestätigten Faktor bzw. dem erlaubten «Später einrichten» ist die Person direkt angemeldet. Ob
 * der Faktor Pflicht ist, entscheidet das Backend (`mfa.required`, account_requires_mfa).
 * Passwort-Reset im Design «hocX Anmeldung» (1.11, components/auth/signin.tsx); Einladung und
 * Reset haben ein Passwortfeld mit «Anzeigen»/«Verbergen» statt eines Wiederholungsfelds.
 * Passwortstärke: lib/password-strength.ts, dieselbe Regel prüft das Backend. Zusätzlich prüft nur
 * das Backend, ob das Passwort aus einem Datenleck bekannt ist (`password_leaked`, SEC-AUTH-015).
 */
function readTokenFromFragment(): { token: string; invite: boolean } {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get("token") ?? "";
  if (window.location.hash) {
    window.history.replaceState(null, "", window.location.pathname);
  }
  // kind=invite steht seit dem Bereichs-Audit 05 im Link: bei abgelaufener Einladung hilft
  // «Passwort vergessen» nicht (das Konto hat noch keinen Login), nur eine neue Einladung.
  return { token, invite: params.get("kind") === "invite" };
}

const RESET_TITLE_ID = "signin-title";
const BASE_PATH = "/auth/set-password";
// Adresse nach dem Speichern: ein Seitenwechsel lässt Passwort-Manager «Speichern?» anbieten
const FACTOR_PATH = `${BASE_PATH}/faktor`;
const DONE_PATH = `${BASE_PATH}/fertig`;

type Step = "loading" | "invalid" | "locked" | "password" | "factor" | "done" | "resetDone" | "inviteLogin" | "expired" | "unavailable";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : parts[0]?.[1] ?? "")).toUpperCase();
}

export default function SetPasswordPage() {
  const t = useTranslations("auth.setPassword");
  const [token, setToken] = useState("");
  const [preview, setPreview] = useState<AccountLinkPreview | null>(null);
  const [step, setStep] = useState<Step>("loading");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [inviteLink, setInviteLink] = useState(false);
  const [pendingMfa, setPendingMfa] = useState<PendingMfaLogin | null>(null);
  const [result, setResult] = useState<FactorResult | null>(null);
  const [passkeysSupported, setPasskeysSupported] = useState(false);
  // Das Fragment wird beim ersten Lesen entfernt; React StrictMode (Entwicklung) führt den Effekt
  // ein zweites Mal aus - der Ref überlebt das und liefert dann dasselbe Token statt eines leeren.
  const fragmentRef = useRef<{ token: string; invite: boolean } | null>(null);

  useEffect(() => {
    // Erst im Browser: auf dem Server gibt es kein PublicKeyCredential (sonst Hydration-Unterschied)
    setPasskeysSupported(browserSupportsPasskeys());
    let cancelled = false;
    fragmentRef.current ??= readTokenFromFragment();
    const { token: fragmentToken, invite: fragmentInvite } = fragmentRef.current;
    setInviteLink(fragmentInvite);
    if (!fragmentToken) {
      setStep("invalid");
      return;
    }
    setToken(fragmentToken);
    browserApiFetch<AccountLinkPreview>("/api/auth/account-link/preview", { method: "POST", body: JSON.stringify({ token: fragmentToken }) })
      .then((loaded) => {
        if (cancelled) return;
        setPreview(loaded);
        // 1.10: Adresse hat auf hocX schon einen Login - das erfährt nur die eingeladene Person,
        // vor der Passwort-Eingabe; die Einladung bleibt für den Verein offen.
        setStep(loaded.purpose === "invite" && loaded.email_available === false ? "unavailable" : "password");
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setStep(apiErrorCode(caught) === "rate_limited" ? "locked" : "invalid");
      });
    return () => { cancelled = true; };
  }, []);

  // «Zurück» nach dem Speichern führt nicht ins Passwortformular (das Token ist verbraucht):
  // der Schritt bleibt, die Adresse wird wieder gesetzt.
  useEffect(() => {
    if (step === "password" || step === "loading") return;
    const stay = () => {
      if (window.location.pathname === BASE_PATH) window.history.pushState(null, "", step === "factor" ? FACTOR_PATH : DONE_PATH);
    };
    window.addEventListener("popstate", stay);
    return () => window.removeEventListener("popstate", stay);
  }, [step]);

  const invite = preview ? preview.purpose === "invite" : inviteLink;

  // Passwort-Reset: nach einem Schrittwechsel (gespeichert, Link ungültig …) Fokus auf den neuen
  // Titel, damit Screenreader das Ergebnis hören. Der Startschritt fokussiert das Passwortfeld.
  useEffect(() => {
    if (invite || step === "loading" || step === "password") return;
    document.getElementById(RESET_TITLE_ID)?.focus();
  }, [invite, step]);
  const strength = useMemo(
    () => evaluatePassword(password, preview ? [preview.display_name, preview.email, preview.tenant_name] : []),
    [password, preview],
  );
  const canSubmit = strength.acceptable && !busy;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setError("");
    try {
      const completed = await browserApiFetch<AccountLinkComplete>("/api/auth/account-link/complete", { method: "POST", body: JSON.stringify({ token, password }) });
      void offerPasswordSave({ id: preview?.email ?? "", password, name: preview?.display_name });
      setPassword("");
      const toFactor = completed.purpose === "invite" && Boolean(completed.mfa);
      window.history.pushState(null, "", toFactor ? FACTOR_PATH : DONE_PATH);
      if (completed.purpose !== "invite") setStep("resetDone");
      else if (completed.mfa) {
        setPendingMfa(completed.mfa);
        setStep("factor");
      } else setStep("inviteLogin");
    } catch (caught) {
      const code = apiErrorCode(caught);
      if (code === "link_invalid") setStep("invalid");
      else if (code === "rate_limited") setStep("locked");
      else if (code === "login_email_unavailable") setStep("unavailable");
      else if (code === "password_leaked") setError(t("passwordLeaked"));
      else setError(code === "password_weak" ? t("passwordWeak") : t("failed"));
    } finally {
      setBusy(false);
    }
  }

  function factorDone(done: FactorResult) {
    setResult(done);
    window.history.replaceState(null, "", DONE_PATH);
    setStep("done");
  }

  async function goToApp() {
    const bridge = result?.session.bridge_redirect_url;
    if (bridge && attemptBridgeRedirect(bridge)) return;
    // Einrichtung 1.11 (Design «hocX Einrichtung»): neu eingeladene Konten beginnen im Assistenten,
    // solange das Willkommen offen ist. Ohne Antwort (Fehler, kein Mandant) wie bisher zur Startseite.
    let target: "/" | "/setup" = "/";
    try {
      const summary = await browserApiFetch<SetupSummary>("/api/setup/summary");
      if (summary?.welcome_pending && summary.mode !== "off") target = "/setup";
    } catch {
      target = "/";
    }
    // Volles Laden: kein Router-Cache eines vorher im Tab angemeldeten Kontos
    reloadForSession(target);
  }

  const showStepper = invite && ["password", "factor", "done"].includes(step);
  const stepIndex = step === "password" ? 0 : step === "factor" ? 1 : 3;
  const tenantName = preview?.tenant_name ?? "";
  const wide = step === "factor";

  function renderStepper() {
    const labels = [t("steps.password"), t("steps.factor"), t("steps.done")];
    return (
      <ol className="invite-stepper" aria-label={t("steps.label")}>
        {labels.map((label, index) => {
          const done = index < stepIndex;
          const active = index === stepIndex;
          return (
            <li key={label} className={`invite-stepper-item${done ? " is-done" : ""}${active ? " is-active" : ""}`} aria-current={active ? "step" : undefined}>
              <span className="invite-stepper-dot" aria-hidden="true">{done ? "✓" : index + 1}</span>
              <span className="invite-stepper-label">{label}</span>
            </li>
          );
        })}
      </ol>
    );
  }

  function renderPasswordForm() {
    if (!preview) return null;
    // Einladung: wie der Reset ein Passwortfeld mit «Anzeigen» und Stärke, ohne Wiederholen (1.11)
    return (
      <form className="account-link-form" onSubmit={(event) => void submit(event)}>
        <div className="invite-step-heading">
          <h1>{t("inviteTitle")}</h1>
          <p className="muted">{t("inviteIntro", { name: preview.display_name, tenant: preview.tenant_name })}</p>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("emailLabel")}</span>
          <input className="input" type="email" id="set-password-username" name="username" value={preview.email} readOnly aria-readonly="true" autoComplete="username" />
        </label>
        <PasswordInput
          id="set-password-new"
          label={t("passwordLabel")}
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          autoFocus
          describedBy={error ? "invite-error" : undefined}
        >
          <PasswordStrengthMeter strength={strength} />
        </PasswordInput>
        {error ? <SigninAlert tone="error" id="invite-error">{error}</SigninAlert> : null}
        <button type="submit" className="button-primary invite-submit" disabled={!canSubmit}>
          {busy ? <><SigninSpinner />{t("saving")}</> : t("inviteSubmit")}
        </button>
        <p className="muted invite-footnote">{t("nextFactorHint")}</p>
      </form>
    );
  }

  function renderDone() {
    if (!result || !preview) return null;
    const factorText =
      result.factor === "webauthn"
        ? result.label ? t("done.factorPasskeyNamed", { label: result.label }) : t("done.factorPasskey")
        : result.factor === "totp"
          ? result.label ? t("done.factorTotpNamed", { label: result.label }) : t("done.factorTotp")
          : t("done.factorNone");
    return (
      <div className="invite-step">
        <div className="invite-done-icon" aria-hidden="true">✓</div>
        <div className="invite-step-heading">
          <h1>{t("done.title")}</h1>
          <p className="muted">{t.rich("done.signedInAs", { email: preview.email, strong: (chunks) => <strong>{chunks}</strong> })}</p>
        </div>
        <dl className="invite-summary">
          <div className="invite-summary-row">
            <dt>{t("done.password")}</dt>
            <dd><span className="invite-summary-dot is-ok" aria-hidden="true" />{t("done.passwordSet")}</dd>
          </div>
          <div className="invite-summary-row">
            <dt>{t("done.factor")}</dt>
            <dd><span className={result.factor ? "invite-summary-dot is-ok" : "invite-summary-dot is-open"} aria-hidden="true" />{factorText}</dd>
          </div>
        </dl>
        {result.factor ? null : <p className="muted invite-footnote">{t("done.recommendLater")}</p>}
        <button type="button" className="button-primary invite-submit" onClick={() => void goToApp()}>{t("done.toApp")}</button>
      </div>
    );
  }

  function renderMessage(title: string, message: string, actions: React.ReactNode) {
    return (
      <div className="invite-step">
        <div className="invite-step-heading">
          <h1>{title}</h1>
          <p className="muted" role="alert">{message}</p>
        </div>
        <div className="invite-actions">{actions}</div>
      </div>
    );
  }

  // ── Passwort-Reset (Design «hocX Anmeldung») ──
  function renderResetForm() {
    if (!preview) return null;
    return (
      <>
        <SigninBrand tenant={preview.tenant_name ? { name: preview.tenant_name, imageUrl: null } : null} />
        <form className="signin-form" onSubmit={(event) => void submit(event)}>
          <div className="signin-body">
            <SigninHeading id={RESET_TITLE_ID} title={t("resetTitle")} lead={t("resetFor", { name: preview.display_name, email: preview.email })} />
            {/* Für Passwort-Manager: zu welchem Konto das neue Passwort gehört */}
            <input className="visually-hidden" type="email" id="set-password-username" name="username" value={preview.email} readOnly autoComplete="username" tabIndex={-1} aria-hidden="true" />
            {error ? <SigninAlert tone="error" id="reset-error">{error}</SigninAlert> : null}
            <PasswordInput
              id="set-password-new"
              label={t("passwordLabel")}
              value={password}
              onChange={setPassword}
              autoComplete="new-password"
              autoFocus
              describedBy={error ? "reset-error" : undefined}
            >
              <PasswordStrengthMeter strength={strength} />
            </PasswordInput>
          </div>
          <SigninActions>
            <button type="submit" className="button-primary signin-primary" disabled={!canSubmit}>
              {busy ? <><SigninSpinner />{t("saving")}</> : t("resetSubmit")}
            </button>
          </SigninActions>
        </form>
        <p className="signin-note">{t("mfaHint")}</p>
      </>
    );
  }

  function renderResetMessage(title: string, message: string, tone: "error" | "success", secondary?: React.ReactNode) {
    return (
      <>
        <SigninBack href="/login" label={t("toLogin")} />
        <div className="signin-body">
          {tone === "success" ? <SigninIcon name="shieldCheck" tone="success" /> : null}
          <SigninHeading id={RESET_TITLE_ID} title={title} />
          <SigninAlert tone={tone}>{message}</SigninAlert>
        </div>
        <SigninActions>
          <a className="button-primary signin-primary" href="/login">{t("toLogin")}</a>
          {secondary}
        </SigninActions>
      </>
    );
  }

  function renderResetStep() {
    switch (step) {
      case "loading":
        return <p className="signin-note" role="status">{t("loading")}</p>;
      case "password":
        return renderResetForm();
      case "locked":
        return renderResetMessage(t("lockedTitle"), t("rateLimited"), "error");
      case "resetDone":
        return renderResetMessage(t("resetTitle"), t("resetDone"), "success");
      default:
        return renderResetMessage(
          t("invalidTitle"),
          t("invalid"),
          "error",
          <a className="button-ghost signin-secondary" href="/auth/forgot-password">{t("requestNew")}</a>,
        );
    }
  }

  const toLogin = <a className="button-primary invite-submit" href="/login">{t("toLogin")}</a>;

  function renderStep() {
    switch (step) {
      case "loading":
        return <p className="muted invite-footnote">{t("loading")}</p>;
      case "invalid":
        return renderMessage(
          invite ? t("invalidInviteTitle") : t("invalidTitle"),
          invite ? t("inviteInvalid") : t("invalid"),
          <>
            {invite ? null : <a className="button-ghost" href="/auth/forgot-password">{t("requestNew")}</a>}
            {toLogin}
          </>,
        );
      case "locked":
        return renderMessage(t("lockedTitle"), t("rateLimited"), toLogin);
      case "password":
        return renderPasswordForm();
      case "factor":
        return pendingMfa ? (
          <InviteFactorStep
            pending={pendingMfa}
            tenantName={tenantName}
            passkeysSupported={passkeysSupported}
            onDone={factorDone}
            onExpired={() => setStep("expired")}
          />
        ) : null;
      case "done":
        return renderDone();
      case "resetDone":
        return renderMessage(t("resetTitle"), t("resetDone"), toLogin);
      case "inviteLogin":
        return renderMessage(t("inviteTitle"), t("inviteDone"), toLogin);
      case "expired":
        return renderMessage(t("expiredTitle"), t("flowExpired"), toLogin);
      case "unavailable":
        return renderMessage(t("emailUnavailableTitle"), t("emailUnavailable", { email: preview?.email ?? "", tenant: preview?.tenant_name ?? "" }), toLogin);
    }
  }

  if (!invite) {
    return <SigninFrame busy={busy} labelledBy={RESET_TITLE_ID}>{renderResetStep()}</SigninFrame>;
  }

  return (
    <main className="login-frame">
      <section className={wide ? "login-panel invite-panel invite-panel-wide" : "login-panel invite-panel"}>
        {tenantName && ["password", "factor", "invalid", "locked"].includes(step) && invite ? (
          <div className="invite-brand">
            <span className="invite-brand-mark" aria-hidden="true">{initials(tenantName)}</span>
            <span className="invite-brand-name">{tenantName}</span>
          </div>
        ) : null}
        {showStepper ? renderStepper() : null}
        {renderStep()}
      </section>
    </main>
  );
}
