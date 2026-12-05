"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";

/**
 * «Das war ich nicht» (hocX 1.13, Bedrohungsmodell TM-03): Link in der Mail an die bisherige
 * Login-Adresse, wenn eine neue beantragt wurde (backend notifications/account.py::veto_email_change).
 *
 * Das Token kommt im URL-Fragment (`#token=…`, SECURITY-RULES 3.2); die Seite entfernt es sofort aus
 * Adresszeile und Verlauf und sendet es nur im Request-Body. Ausgelöst wird erst mit dem Knopf
 * (POST), nie beim Öffnen - Mail-Scanner, die Links vorab aufrufen, brechen nichts ab.
 */
function readTokenFromFragment(): string {
  const token = new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
  if (window.location.hash) {
    window.history.replaceState(null, "", window.location.pathname);
  }
  return token;
}

type Step = "ready" | "invalid" | "locked" | "cancelled" | "alreadyApplied";

export default function EmailChangeVetoPage() {
  const t = useTranslations("auth.emailChangeVeto");
  const [token, setToken] = useState("");
  const [step, setStep] = useState<Step>("ready");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const fragmentRef = useRef<string | null>(null);

  useEffect(() => {
    fragmentRef.current ??= readTokenFromFragment();
    if (!fragmentRef.current) setStep("invalid");
    else setToken(fragmentRef.current);
  }, []);

  async function veto() {
    setBusy(true);
    setError("");
    try {
      const result = await browserApiFetch<{ result: "cancelled" | "already_applied" }>("/api/auth/email-change/veto", {
        method: "POST",
        body: JSON.stringify({ token }),
      });
      setStep(result.result === "already_applied" ? "alreadyApplied" : "cancelled");
    } catch (caught) {
      const code = apiErrorCode(caught);
      if (code === "link_invalid") setStep("invalid");
      else if (code === "rate_limited") setStep("locked");
      else setError(t("failed"));
    } finally {
      setBusy(false);
    }
  }

  const toLogin = <a className="button-primary invite-submit" href="/login">{t("toLogin")}</a>;
  const toReset = <a className="button-secondary invite-submit" href="/auth/forgot-password">{t("toReset")}</a>;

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
      case "invalid":
        return message(t("invalidTitle"), t("invalid"), toLogin);
      case "locked":
        return message(t("lockedTitle"), t("rateLimited"), toLogin);
      case "cancelled":
        return message(t("cancelledTitle"), t("cancelled"), <>{toReset}{toLogin}</>);
      case "alreadyApplied":
        return message(t("alreadyAppliedTitle"), t("alreadyApplied"), toLogin);
      case "ready":
        return (
          <div className="invite-step">
            <div className="invite-step-heading">
              <h1>{t("title")}</h1>
              <p className="muted">{t("intro")}</p>
            </div>
            {error ? <StatusBanner tone="error" message={error} /> : null}
            <button type="button" className="button-danger invite-submit" disabled={busy || !token} onClick={() => void veto()}>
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
