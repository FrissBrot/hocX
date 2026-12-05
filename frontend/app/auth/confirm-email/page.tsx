"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { formatDateTime } from "@/lib/utils/format";
import type { AccountLinkConfirm, AccountLinkPreview } from "@/types/api";

/**
 * Login-Adresse bestätigen (hocX 1.10): neue Login-E-Mail (`email_change`) oder ein von der
 * Verwaltung eingerichteter Login (`login_confirm`), backend/app/notifications/account.py.
 *
 * Das Token kommt im URL-Fragment (`#token=…`, SECURITY-RULES 3.2), die Seite entfernt es sofort
 * aus Adresszeile und Verlauf und sendet es nur im Request-Body. Bestätigt wird erst mit dem Knopf
 * (POST), nicht beim Öffnen - Mail-Scanner, die Links vorab aufrufen, lösen nichts aus.
 * Ob die Adresse auf hocX schon einen Login hat, erfährt nur, wer diesen Link hat
 * (`email_available`); die Verwaltung sieht weiter «ausstehend».
 */
function readTokenFromFragment(): string {
  const token = new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
  if (window.location.hash) {
    window.history.replaceState(null, "", window.location.pathname);
  }
  return token;
}

type Step = "loading" | "invalid" | "locked" | "ready" | "unavailable" | "done" | "held";

export default function ConfirmEmailPage() {
  const t = useTranslations("auth.confirmEmail");
  const locale = useLocale();
  const [effectiveAt, setEffectiveAt] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [preview, setPreview] = useState<AccountLinkPreview | null>(null);
  const [step, setStep] = useState<Step>("loading");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const fragmentRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fragmentRef.current ??= readTokenFromFragment();
    const fragmentToken = fragmentRef.current;
    if (!fragmentToken) {
      setStep("invalid");
      return;
    }
    setToken(fragmentToken);
    browserApiFetch<AccountLinkPreview>("/api/auth/account-link/preview", { method: "POST", body: JSON.stringify({ token: fragmentToken }) })
      .then((loaded) => {
        if (cancelled) return;
        if (loaded.purpose !== "email_change" && loaded.purpose !== "login_confirm") {
          setStep("invalid");
          return;
        }
        setPreview(loaded);
        setStep(loaded.email_available === false ? "unavailable" : "ready");
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setStep(apiErrorCode(caught) === "rate_limited" ? "locked" : "invalid");
      });
    return () => { cancelled = true; };
  }, []);

  const change = preview?.purpose === "email_change";

  async function confirmAddress() {
    setBusy(true);
    setError("");
    try {
      const result = await browserApiFetch<AccountLinkConfirm>("/api/auth/account-link/confirm", { method: "POST", body: JSON.stringify({ token }) });
      if (result?.purpose === "email_change_held") {
        // Konto ohne zweiten Faktor (1.13): erst nach der Haltefrist wirksam
        setEffectiveAt(result.effective_at ?? null);
        setStep("held");
      } else {
        setStep("done");
      }
    } catch (caught) {
      const code = apiErrorCode(caught);
      if (code === "link_invalid") setStep("invalid");
      else if (code === "rate_limited") setStep("locked");
      else if (code === "login_email_unavailable") setStep("unavailable");
      else if (code === "user_limit_reached") setError(t("userLimit"));
      else setError(t("failed"));
    } finally {
      setBusy(false);
    }
  }

  const toLogin = <a className="button-primary invite-submit" href="/login">{t("toLogin")}</a>;

  function message(title: string, text: string, actions: React.ReactNode) {
    return (
      <div className="invite-step">
        <div className="invite-step-heading">
          <h1>{title}</h1>
          <p className="muted" role="alert">{text}</p>
        </div>
        <div className="invite-actions">{actions}</div>
      </div>
    );
  }

  function renderStep() {
    switch (step) {
      case "loading":
        return <p className="muted invite-footnote">{t("loading")}</p>;
      case "invalid":
        return message(t("invalidTitle"), t("invalid"), toLogin);
      case "locked":
        return message(t("lockedTitle"), t("rateLimited"), toLogin);
      case "unavailable":
        return message(t("unavailableTitle"), t("unavailable", { email: preview?.email ?? "", tenant: preview?.tenant_name ?? "" }), toLogin);
      case "held":
        return message(
          t("doneHeldTitle"),
          t("doneHeld", { email: preview?.email ?? "", at: effectiveAt ? formatDateTime(effectiveAt, locale) : "" }),
          toLogin,
        );
      case "done":
        return message(
          change ? t("doneChangeTitle") : t("doneLoginTitle"),
          change ? t("doneChange", { email: preview?.email ?? "" }) : t("doneLogin", { tenant: preview?.tenant_name ?? "" }),
          toLogin,
        );
      case "ready":
        if (!preview) return null;
        return (
          <div className="invite-step">
            <div className="invite-step-heading">
              <h1>{change ? t("changeTitle") : t("loginTitle")}</h1>
              <p className="muted">
                {change
                  ? t("changeIntro", { name: preview.display_name, tenant: preview.tenant_name })
                  : t("loginIntro", { name: preview.display_name, tenant: preview.tenant_name })}
              </p>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("emailLabel")}</span>
              <input className="input" type="email" value={preview.email} readOnly />
            </label>
            {error ? <StatusBanner tone="error" message={error} /> : null}
            <button type="button" className="button-primary invite-submit" disabled={busy} onClick={() => void confirmAddress()}>
              {busy ? t("saving") : t("submit")}
            </button>
          </div>
        );
    }
  }

  return (
    <main className="login-frame">
      <section className="login-panel invite-panel">{renderStep()}</section>
    </main>
  );
}
