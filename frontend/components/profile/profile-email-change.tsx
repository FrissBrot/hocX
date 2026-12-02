"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileCard } from "@/components/profile/profile-blocks";
import { PmButtonRow, PmGroup } from "@/components/profile/profile-mobile-ui";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDateTime } from "@/lib/utils/format";
import type { UserSummary } from "@/types/api";

type Props = {
  me: UserSummary | null;
  /** Mailversand nicht eingerichtet: ohne Bestätigungslink keine Änderung möglich */
  mailOff: boolean;
  /** Smartphone (1.11): Gruppe mit einer Zeile statt Karte */
  variant?: "card" | "mobile";
};

/**
 * Eigene Login-E-Mail ändern (hocX 1.10, POST/DELETE /api/users/me/email-change): die neue Adresse
 * wartet auf die Bestätigung per Link (24 h), bis dahin gilt die bisherige. Ob die neue Adresse auf
 * hocX schon vergeben ist, zeigt erst die Bestätigungsseite - hier ist die Rückmeldung immer gleich.
 * Das Backend verlangt eine frische Anmeldung (Step-up-Dialog über browserApiFetch).
 */
export function ProfileEmailChange({ me, mailOff, variant = "card" }: Props) {
  const t = useTranslations("settings.profilePage.account.loginEmail");
  const tSecurity = useTranslations("security");
  const locale = useLocale();
  const showToast = useToast();
  const [account, setAccount] = useState<UserSummary | null>(me);
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = account?.pending_email ?? null;
  const valid = /^\S+@\S+$/.test(email.trim()) && email.trim().toLowerCase() !== (account?.email ?? "").toLowerCase();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid || busy) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<UserSummary>("/api/users/me/email-change", { method: "POST", body: JSON.stringify({ email: email.trim() }) });
      setAccount(updated);
      setOpen(false);
      showToast(t("sentToast", { email: email.trim().toLowerCase() }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    try {
      setAccount(await browserApiFetch<UserSummary>("/api/users/me/email-change", { method: "DELETE" }));
      showToast(t("cancelledToast"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const status = pending
    ? account?.pending_email_expires_at
      ? t("pending", { email: pending, expires: formatDateTime(account.pending_email_expires_at, locale) })
      : t("pendingQueued", { email: pending })
    : mailOff
      ? t("mailOff")
      : t("help");
  const modal = (
    <Modal open={open} onClose={() => setOpen(false)} title={t("modalTitle")} description={t("modalDescription", { email: account?.email ?? "" })}>
      <ModalSaveForm className="grid" onSubmit={submit}>
        <label className="field-stack">
          <span className="field-label">{t("newEmail")}</span>
          <input type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required />
          <span className="field-help">{t("modalHelp")}</span>
        </label>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setOpen(false)}>{t("close")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !valid}>{t("submit")}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );

  if (variant === "mobile") {
    return (
      <PmGroup label={t("title")} foot={<span role={pending ? "status" : undefined}>{status}</span>}>
        <PmButtonRow
          icon="mail"
          title={account?.email ?? ""}
          sub={t("description")}
          right={t("change")}
          disabled={busy || mailOff}
          onClick={() => { setEmail(""); setOpen(true); }}
        />
        {pending ? <PmButtonRow icon="remove" title={t("cancel")} chevron={false} disabled={busy} onClick={() => void cancel()} /> : null}
        {modal}
      </PmGroup>
    );
  }

  return (
    <ProfileCard width="full" title={t("title")} description={t("description")}>
      <div className="profile-row">
        <span className="profile-row-text">
          <strong>{account?.email ?? ""}</strong>
          {pending ? (
            <span className="field-help" role="status">
              {account?.pending_email_expires_at
                ? t("pending", { email: pending, expires: formatDateTime(account.pending_email_expires_at, locale) })
                : t("pendingQueued", { email: pending })}
            </span>
          ) : (
            <span className="field-help">{mailOff ? t("mailOff") : t("help")}</span>
          )}
        </span>
        {pending ? (
          <button type="button" className="button-ghost" disabled={busy} onClick={() => void cancel()}>{t("cancel")}</button>
        ) : null}
        <button type="button" className="button-secondary" disabled={busy || mailOff} onClick={() => { setEmail(""); setOpen(true); }}>
          {t("change")}
        </button>
      </div>
      {modal}
    </ProfileCard>
  );
}
