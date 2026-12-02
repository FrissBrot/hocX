"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { SigninActions, SigninAlert, SigninBack, SigninFrame, SigninHeading, SigninIcon, SigninSpinner } from "@/components/auth/signin";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";

const TITLE_ID = "signin-title";

/**
 * «Passwort vergessen» (Benachrichtigungen Phase 3, Design «hocX Anmeldung» 1.11): fordert einen
 * Einmal-Link per E-Mail an. Die Antwort ist immer dieselbe, ob es das Konto gibt oder nicht -
 * deshalb zeigt die Seite nach dem Absenden immer denselben Hinweis («Falls es ein Konto … gibt»).
 * Ist der E-Mail-Versand gestört (plattformweiter Zustand, unabhängig vom Konto - kein Orakel),
 * steht ein Hinweis darüber.
 */
export default function ForgotPasswordPage() {
  const t = useTranslations("auth.forgotPassword");
  const tSecurity = useTranslations("security");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [mailDisturbed, setMailDisturbed] = useState(false);
  const firstRender = useRef(true);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<{ enabled: boolean; disturbed?: boolean }>("/api/auth/password-reset/available")
      .then((result) => { if (!cancelled) setMailDisturbed(Boolean(result?.disturbed)); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  // Nach dem Absenden: Fokus auf den neuen Titel, damit Screenreader die Bestätigung hören.
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    if (sentTo !== null) document.getElementById(TITLE_ID)?.focus();
  }, [sentTo]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const address = email.trim();
    if (!address) return;
    setBusy(true);
    setError("");
    try {
      await browserApiFetch("/api/auth/password-reset/request", { method: "POST", body: JSON.stringify({ email: address }) });
      setSentTo(address);
    } catch (caught) {
      setError(apiErrorMessage(caught, tSecurity, "apiErrors", t("failed")));
    } finally {
      setBusy(false);
    }
  }

  if (sentTo !== null) {
    return (
      <SigninFrame labelledBy={TITLE_ID}>
        <SigninBack href="/login" />
        <div className="signin-body">
          <SigninIcon name="inbox" tone="success" />
          <SigninHeading id={TITLE_ID} title={t("sentTitle")} lead={t("sentLead", { email: sentTo })} />
          {mailDisturbed ? <SigninAlert tone="warning">{t("mailDisturbed")}</SigninAlert> : null}
          <p className="signin-note">{t("sentNote")}</p>
        </div>
        <SigninActions>
          <a className="button-secondary signin-secondary" href="/login">{t("toLogin")}</a>
        </SigninActions>
      </SigninFrame>
    );
  }

  return (
    <SigninFrame busy={busy} labelledBy={TITLE_ID}>
      <SigninBack href="/login" />
      <form className="signin-form" onSubmit={(event) => void submit(event)}>
        <div className="signin-body">
          <SigninHeading id={TITLE_ID} title={t("title")} lead={t("intro")} />
          {mailDisturbed ? <SigninAlert tone="warning">{t("mailDisturbed")}</SigninAlert> : null}
          {error ? <SigninAlert tone="error" id="forgot-error">{error}</SigninAlert> : null}
          <div className="field-stack signin-field">
            <label className="field-label" htmlFor="forgot-email">{t("emailLabel")}</label>
            <input
              id="forgot-email"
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
              aria-describedby={error ? "forgot-error" : undefined}
            />
          </div>
        </div>
        <SigninActions>
          <button type="submit" className="button-primary signin-primary" disabled={busy || !email.trim()}>
            {busy ? <><SigninSpinner />{t("sending")}</> : t("submit")}
          </button>
        </SigninActions>
      </form>
    </SigninFrame>
  );
}
