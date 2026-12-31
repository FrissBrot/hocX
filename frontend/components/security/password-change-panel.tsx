"use client";

import { FormEvent, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { offerPasswordSave } from "@/lib/password-manager";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { passwordLength } from "@/lib/utils/password-length";

// Wie UserPasswordChange.new_password im Backend (backend/app/schemas/user.py).
export const MIN_PASSWORD_LENGTH = 12;

/** Grund, warum «Passwort ändern» gesperrt ist (Schlüssel unter security.passwordChange.reasons), oder null. */
export function passwordChangeBlocker(current: string, next: string, repeat: string): "current" | "tooShort" | "mismatch" | null {
  if (!current) return "current";
  if (passwordLength(next) < MIN_PASSWORD_LENGTH) return "tooShort";
  if (next !== repeat) return "mismatch";
  return null;
}

/**
 * Eigenes Passwort ändern (POST /api/users/me/password). Das Backend beendet dabei alle anderen
 * Sitzungen und stellt der aktuellen ein neues Cookie aus; per E-Mail kommt ein Sicherheitshinweis.
 */
export function PasswordChangePanel({ variant = "card", onDone, email = "", displayName }: { /** «plain»: ohne Karte und Titel (Dialog auf dem Smartphone, 1.11) */ variant?: "card" | "plain"; onDone?: () => void; /** Konto-Adresse und Name für den Passwort-Manager (Benutzername-Feld, «Speichern?») */ email?: string; displayName?: string } = {}) {
  const t = useTranslations("security.passwordChange");
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const blocker = passwordChangeBlocker(current, next, repeat);
  const newHelpId = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (blocker || busy) return;
    setBusy(true);
    try {
      await browserApiFetch("/api/users/me/password", {
        method: "POST",
        body: JSON.stringify({ current_password: current, new_password: next }),
      });
      void offerPasswordSave({ id: email, password: next, name: displayName });
      setCurrent("");
      setNext("");
      setRepeat("");
      showToast(t("success"), "success");
      onDone?.();
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className={variant === "plain" ? "grid" : "profile-card profile-card-full profile-form"} onSubmit={(event) => void submit(event)} data-search-anchor={variant === "plain" ? undefined : "profile-password"}>
      {variant === "plain" ? (
        <p className="muted">{t("description")}</p>
      ) : (
        <div className="profile-card-heading">
          <h3 className="profile-card-title">{t("title")}</h3>
          <p className="profile-card-description">{t("description")}</p>
        </div>
      )}
      {/* Für Passwort-Manager: zu welchem Konto das neue Passwort gehört */}
      {email ? <input className="visually-hidden" type="email" id="profile-username" name="username" value={email} readOnly autoComplete="username" tabIndex={-1} aria-hidden="true" /> : null}
      <label className="field-stack">
        <span className="field-label">{t("current")}</span>
        <input type="password" id="profile-current-password" name="current-password" autoComplete="current-password" value={current} onChange={(event) => setCurrent(event.target.value)} />
      </label>
      <div className="password-pair">
        <label className="field-stack">
          <span className="field-label">{t("new")}</span>
          <input type="password" id="profile-new-password" name="new-password" autoComplete="new-password" value={next} aria-describedby={newHelpId} onChange={(event) => setNext(event.target.value)} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("repeat")}</span>
          <input type="password" id="profile-repeat-password" name="confirm-password" autoComplete="new-password" value={repeat} aria-describedby={newHelpId} onChange={(event) => setRepeat(event.target.value)} />
        </label>
        <span id={newHelpId} className="field-help password-pair-help">{t("newHelp", { count: MIN_PASSWORD_LENGTH })}</span>
      </div>
      <div className="table-actions table-actions-start">
        <button type="submit" className={variant === "plain" ? "button-primary" : "button-secondary"} disabled={Boolean(blocker) || busy}>
          {busy ? t("saving") : t("submit")}
        </button>
        {blocker && (current || next || repeat) ? <span className="field-help">{t(`reasons.${blocker}`, { count: MIN_PASSWORD_LENGTH })}</span> : null}
      </div>
    </form>
  );
}
