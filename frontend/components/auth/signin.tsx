"use client";

import { ChangeEvent, ReactNode, useEffect, useId, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { CopyrightNotice } from "@/components/ui/copyright-notice";
import { DocsLink } from "@/components/ui/help-popover";

/**
 * Bausteine der Anmeldung (Design «hocX Anmeldung», 1.11): Desktop als schmale Karte auf ruhigem
 * Grund, Smartphone als ganzer Bildschirm mit der Hauptaktion unten im Daumenbereich
 * (styles/login.css, `signin-*`). Genutzt von /login, /auth/forgot-password und dem
 * Passwort-Reset unter /auth/set-password. Nur Darstellung - Abläufe und Sicherheitsregeln
 * bleiben in den Seiten bzw. im Backend.
 */

const ICONS = {
  passkey:
    "M9 11a3.3 3.3 0 100-6.6A3.3 3.3 0 009 11zM3.5 19.5c0-3.2 2.5-5.6 5.5-5.6 1.4 0 2.6.4 3.6 1.2M15.5 12.5a2.5 2.5 0 114.6 1.4l-.1.1v1.5l-1 1 1 1-1.2 1.2-1-.6-1 1v-4.2a2.5 2.5 0 01-1.3-2.4z",
  app: "M7 3h10a1 1 0 011 1v16a1 1 0 01-1 1H7a1 1 0 01-1-1V4a1 1 0 011-1zM10 18h4M9.5 9.5h5M9.5 12.5h5",
  mail: "M4 6h16v12H4zM4 7l8 6 8-6",
  inbox: "M4 13l2.5-7h11L20 13v6H4zM4 13h4.5l1.5 2.5h4L15.5 13H20",
  shieldCheck: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6zM9 12l2 2 4-4",
  key: "M8 12a4 4 0 118 0 4 4 0 01-8 0zM14.8 14.8L20 20M17 17l2-2",
  wrench: "M14.5 6.5a4 4 0 015 5L12 19a2.1 2.1 0 01-3-3l7.5-7.5zM14.5 6.5L17 9",
  alert: "M12 8v5M12 16.5h.01M10.3 3.9L2.6 17.5A2 2 0 004.3 20.5h15.4a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z",
  info: "M12 11v5M12 8h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
  ok: "M5 12.5l4.5 4.5L19 7.5",
  chevron: "M9.5 6l6 6-6 6",
  back: "M14.5 6l-6 6 6 6",
  radioOn: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 16a4 4 0 100-8 4 4 0 000 8z",
  radioOff: "M12 21a9 9 0 100-18 9 9 0 000 18z",
  eye: "M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 15a3 3 0 100-6 3 3 0 000 6z",
  eyeOff:
    "M3 3l18 18M10.6 6c.5-.1.9-.1 1.4-.1 6 0 9.5 6.1 9.5 6.1a17 17 0 01-2.6 3.3M6.6 6.7A16.6 16.6 0 002.5 12S6 18.5 12 18.5c1.6 0 3-.4 4.3-1.1M9.9 9.9a3 3 0 004.2 4.2",
  phone: "M8 3h8v18H8zM11 18h2",
} as const;

export type SigninIconName = keyof typeof ICONS;

export function SigninSvg({ name, size = 24, strokeWidth = 1.8 }: { name: SigninIconName; size?: number; strokeWidth?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICONS[name]} />
    </svg>
  );
}

/** Rahmen: Desktop-Karte bzw. Vollbild auf dem Smartphone. `busy` meldet Screenreadern laufende Anfragen. */
export function SigninFrame({ children, busy = false, labelledBy }: { children: ReactNode; busy?: boolean; labelledBy?: string }) {
  return (
    <main className="signin-frame">
      <section className="signin-card" aria-busy={busy || undefined} aria-labelledby={labelledBy}>
        {children}
      </section>
    </main>
  );
}

export type SigninTenant = { name: string; imageUrl: string | null };

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : parts[0]?.[1] ?? "")).toUpperCase();
}

/** Kopf mit Marke: Vereinslogo und -name («mit hocX») oder hocX selbst. */
export function SigninBrand({ tenant }: { tenant: SigninTenant | null }) {
  const t = useTranslations("auth.signin");
  return (
    <div className="signin-brand">
      <span className={tenant ? "signin-brand-mark signin-brand-mark-tenant" : "signin-brand-mark"} aria-hidden="true">
        {tenant?.imageUrl ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={tenant.imageUrl} alt="" />
        ) : tenant ? (
          initials(tenant.name)
        ) : (
          "hX" // i18n-ok: Wortmarke hocX, kein Text
        )}
      </span>
      <span className="signin-brand-text">
        <strong>{tenant ? tenant.name : "hocX" /* i18n-ok: Produktname */}</strong>
        <span>{tenant ? t("brand.withHocx") : t("brand.tagline")}</span>
      </span>
    </div>
  );
}

/** Kopf mit «Zurück» und optional dem Konto, mit dem gerade angemeldet wird. */
export function SigninBack({ onBack, href, label, account }: { onBack?: () => void; href?: string; label?: string; account?: { name: string; email: string } | null }) {
  const t = useTranslations("auth.signin");
  const content = (
    <>
      <SigninSvg name="back" size={22} strokeWidth={2} />
      {label ?? t("back")}
    </>
  );
  return (
    <div className="signin-back-row">
      {href ? (
        <a className="signin-back" href={href}>{content}</a>
      ) : (
        <button type="button" className="signin-back" onClick={onBack}>{content}</button>
      )}
      {account ? (
        <span className="signin-account">
          <span className="signin-account-avatar" aria-hidden="true">{initials(account.name || account.email)}</span>
          <span className="signin-account-email">
            <span className="visually-hidden">{t("accountLabel")} </span>
            {account.email}
          </span>
        </span>
      ) : null}
    </div>
  );
}

/** Symbol über dem Titel eines Schritts. */
export function SigninIcon({ name, tone = "accent" }: { name: SigninIconName; tone?: "accent" | "success" }) {
  return (
    <span className={`signin-icon signin-icon-${tone}`} aria-hidden="true">
      <SigninSvg name={name} size={28} />
    </span>
  );
}

export function SigninHeading({ id, title, lead }: { id?: string; title: string; lead?: ReactNode }) {
  return (
    <div className="signin-heading">
      <h1 id={id} tabIndex={-1}>{title}</h1>
      {lead ? <p>{lead}</p> : null}
    </div>
  );
}

const ALERT_ICON: Record<"error" | "warning" | "info" | "success", SigninIconName> = { error: "alert", warning: "wrench", info: "info", success: "ok" };

/** Meldung im Ablauf. Fehler werden sofort vorgelesen (`alert`), Hinweise höflich (`status`). */
export function SigninAlert({ tone, children, id }: { tone: "error" | "warning" | "info" | "success"; children: ReactNode; id?: string }) {
  return (
    <div id={id} className={`signin-alert signin-alert-${tone}`} role={tone === "error" ? "alert" : "status"}>
      <SigninSvg name={ALERT_ICON[tone]} size={18} strokeWidth={2} />
      <div className="signin-alert-body">{children}</div>
    </div>
  );
}

/** Aktionen: Desktop unter dem Inhalt, Smartphone unten im Daumenbereich. */
export function SigninActions({ children }: { children: ReactNode }) {
  return <div className="signin-actions">{children}</div>;
}

/** Fuss: «Hilfe zur Anmeldung» (Doku, falls konfiguriert) und Copyright mit Version. */
export function SigninFooter() {
  const t = useTranslations("auth.signin");
  return (
    <div className="signin-footer">
      <DocsLink page="konto" anchor="anmelden">{t("help")}</DocsLink>
      <CopyrightNotice className="signin-copyright" />
    </div>
  );
}

/** Hinweis unten in den Schritten des zweiten Faktors. */
export function SigninLostHint({ children }: { children: ReactNode }) {
  return <p className="signin-lost">{children}</p>;
}

/** Ladekreis im Hauptknopf (nur Optik, der Text daneben sagt, was passiert). */
export function SigninSpinner() {
  return <span className="signin-spinner" aria-hidden="true" />;
}

type PasswordInputProps = {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: "current-password" | "new-password";
  /** Link oder Knopf rechts neben dem Label (z. B. «Passwort vergessen?»). */
  side?: ReactNode;
  invalid?: boolean;
  describedBy?: string;
  autoFocus?: boolean;
  required?: boolean;
  children?: ReactNode;
};

/** Passwortfeld mit «Anzeigen»/«Verbergen» statt zweitem Feld zum Wiederholen. */
export function PasswordInput({ id, label, value, onChange, autoComplete, side, invalid = false, describedBy, autoFocus = false, required = true, children }: PasswordInputProps) {
  const t = useTranslations("auth.signin");
  const [shown, setShown] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Beim Absenden wieder verbergen: ein angezeigtes Passwort (type=text) soll nicht im
  // Autofill-Verlauf des Browsers landen.
  useEffect(() => {
    const form = inputRef.current?.form;
    if (!form) return;
    const hide = () => setShown(false);
    form.addEventListener("submit", hide);
    return () => form.removeEventListener("submit", hide);
  }, []);
  return (
    <div className="field-stack signin-field">
      <div className="signin-field-head">
        <label className="field-label" htmlFor={id}>{label}</label>
        {side}
      </div>
      <div className="signin-password">
        <input
          ref={inputRef}
          id={id}
          className="input signin-input signin-input-password"
          type={shown ? "text" : "password"}
          name={autoComplete}
          value={value}
          onChange={(event: ChangeEvent<HTMLInputElement>) => onChange(event.target.value)}
          autoComplete={autoComplete}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          required={required}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          autoFocus={autoFocus}
        />
        <button type="button" className="signin-password-toggle" onClick={() => setShown((current) => !current)} aria-pressed={shown} aria-controls={id}>
          <SigninSvg name={shown ? "eyeOff" : "eye"} size={18} />
          {shown ? t("hidePassword") : t("showPassword")}
        </button>
      </div>
      {children}
    </div>
  );
}

export const ONE_TIME_CODE_LENGTH = 6;

export function sanitizeOneTimeCode(value: string): string {
  return value.replace(/\D/g, "").slice(0, ONE_TIME_CODE_LENGTH);
}

type OneTimeCodeInputProps = {
  label: string;
  hint?: ReactNode;
  value: string;
  onChange: (code: string) => void;
  autoFocus?: boolean;
  disabled?: boolean;
  invalid?: boolean;
  describedBy?: string;
};

/**
 * Code-Eingabe: EIN echtes Feld für alle sechs Ziffern (Einfügen, Autofill «one-time-code» aus
 * Mail/SMS/App und Passwort-Manager füllen es mit einem Tipp), die sechs Kästchen sind nur Anzeige.
 * Enter sendet das umgebende Formular ab. Bewusst ohne maxLength: ein eingefügter Code mit
 * Leerzeichen («482 913») würde sonst vor dem Bereinigen abgeschnitten.
 */
export function OneTimeCodeInput({ label, hint, value, onChange, autoFocus = false, disabled = false, invalid = false, describedBy }: OneTimeCodeInputProps) {
  const id = useId();
  const hintId = `${id}-hint`;
  const digits = sanitizeOneTimeCode(value);
  const [focused, setFocused] = useState(false);
  const active = Math.min(digits.length, ONE_TIME_CODE_LENGTH - 1);
  const described = [hint ? hintId : null, describedBy ?? null].filter(Boolean).join(" ") || undefined;
  return (
    <div className="signin-code">
      <label className="signin-code-boxes" htmlFor={id}>
        <span className="visually-hidden">{label}</span>
        {Array.from({ length: ONE_TIME_CODE_LENGTH }, (_, index) => (
          <span
            key={index}
            aria-hidden="true"
            className={[
              "signin-code-box",
              focused && index === active ? "is-active" : "",
              invalid ? "is-invalid" : "",
            ].filter(Boolean).join(" ")}
          >
            {digits[index] ?? ""}
            {focused && index === digits.length && digits.length < ONE_TIME_CODE_LENGTH ? <span className="signin-code-caret" /> : null}
          </span>
        ))}
        <input
          id={id}
          className="signin-code-input"
          value={digits}
          onChange={(event) => onChange(sanitizeOneTimeCode(event.target.value))}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]*"
          autoFocus={autoFocus}
          disabled={disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={described}
        />
      </label>
      {hint ? <span id={hintId} className="signin-code-hint">{hint}</span> : null}
    </div>
  );
}

export type SigninChoice = {
  key: string;
  icon: SigninIconName;
  title: string;
  description: string;
  badge?: string;
  disabled?: boolean;
};

/** Methodenwahl als Liste von Knöpfen (führt direkt weiter). */
export function SigninChoiceList({ choices, onPick, label }: { choices: SigninChoice[]; onPick: (key: string) => void; label: string }) {
  return (
    <ul className="signin-choices" aria-label={label}>
      {choices.map((choice) => (
        <li key={choice.key}>
          <button type="button" className="signin-choice" onClick={() => onPick(choice.key)} disabled={choice.disabled}>
            <span className="signin-choice-icon" aria-hidden="true"><SigninSvg name={choice.icon} /></span>
            <span className="signin-choice-copy">
              <strong>{choice.title}</strong>
              <span>{choice.description}</span>
            </span>
            <span className="signin-choice-end" aria-hidden="true"><SigninSvg name="chevron" size={22} strokeWidth={2} /></span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * Auswahl mit Radioknöpfen (echte `input type=radio`, Pfeiltasten wie nativ). Die ganze Karte ist
 * das Label des Radios.
 */
export function SigninRadioCards({ name, choices, value, onChange, label }: { name: string; choices: SigninChoice[]; value: string; onChange: (key: string) => void; label: string }) {
  return (
    <fieldset className="signin-choices signin-radio-group">
      <legend className="visually-hidden">{label}</legend>
      {choices.map((choice) => {
        const checked = value === choice.key;
        return (
          <label key={choice.key} className={["signin-choice", "signin-radio-card", checked ? "is-checked" : "", choice.disabled ? "is-disabled" : ""].filter(Boolean).join(" ")}>
            <input
              type="radio"
              className="signin-radio-input"
              name={name}
              value={choice.key}
              checked={checked}
              disabled={choice.disabled}
              onChange={() => onChange(choice.key)}
            />
            <span className="signin-choice-icon" aria-hidden="true"><SigninSvg name={choice.icon} /></span>
            <span className="signin-choice-copy">
              <span className="signin-choice-title">
                <strong>{choice.title}</strong>
                {choice.badge ? <Badge variant="success">{choice.badge}</Badge> : null}
              </span>
              <span>{choice.description}</span>
            </span>
            <span className="signin-choice-end" aria-hidden="true"><SigninSvg name={checked ? "radioOn" : "radioOff"} size={22} strokeWidth={2} /></span>
          </label>
        );
      })}
    </fieldset>
  );
}
