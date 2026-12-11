"use client";

import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";

export type RemovalTarget = { id: string; displayName: string; email: string | null; tenantName: string };
type RemovalAction = "login" | "erase";

/**
 * Benutzer entfernen (Plattform-Admin): «Login entfernen» (Person bleibt) oder «Person löschen
 * (anonymisieren)» (nicht umkehrbar, Namen eintippen). Beide mit Passkey-Bestätigung «user-manage»;
 * der Schutz des letzten Administrators liegt im Backend (409).
 */
export function AdminUserRemovalModal({ target, onClose, onDone }: { target: RemovalTarget | null; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("admin.userRemoval");
  const showToast = useToast();
  const [action, setAction] = useState<RemovalAction>("login");
  const [typedName, setTypedName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (target) {
      setAction("login");
      setTypedName("");
      setError(null);
      setBusy(false);
    }
  }, [target]);

  if (!target) return null;
  const nameMatches = typedName.trim() === target.displayName.trim();
  const canSubmit = !busy && (action === "login" || nameMatches);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!target || !canSubmit) return;
    setBusy(true);
    setError(null);
    try {
      await stepUpFetch("user-manage", `/api/admin/users/${target.id}/${action === "login" ? "remove-login" : "erase"}`, { method: "POST" });
      showToast(action === "login" ? t("loginRemoved") : t("personErased"), "success");
      onDone();
      onClose();
    } catch (err) {
      const message = err instanceof Error ? err.message : t("failed");
      setError(message);
      showToast(message, "error");
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title={t("title", { name: target.displayName })} description="" size="wide">
      {/* Bewusst kein data-modal-save/ModalSaveForm: Escape schliesst nur, es bestätigt nie eine Löschung */}
      <form className="grid" onSubmit={submit} id="user-removal-form">
        <p>{t("intro", { name: target.displayName, email: target.email ?? t("noEmail"), tenant: target.tenantName })}</p>

        <label className="field-stack">
          <span className="checkbox-line">
            <input type="radio" name="user-removal-action" checked={action === "login"} onChange={() => setAction("login")} />
            <strong>{t("loginTitle")}</strong>
          </span>
          <span className="field-help">{t("loginText")}</span>
        </label>
        <label className="field-stack">
          <span className="checkbox-line">
            <input type="radio" name="user-removal-action" checked={action === "erase"} onChange={() => setAction("erase")} />
            <strong>{t("eraseTitle")}</strong>
          </span>
          <span className="field-help">{t("eraseText")}</span>
        </label>

        {action === "erase" ? (
          <label className="field-stack">
            <span className="field-label">{t("confirmName", { name: target.displayName })}</span>
            <input value={typedName} onChange={(event) => setTypedName(event.target.value)} autoComplete="off" />
          </label>
        ) : null}

        <p className="muted">{t("lastAdmin")}</p>
        {error && <div className="form-error-banner" role="alert">{error}</div>}

        <div className="table-actions table-actions-start">
          <button type="submit" className="button-danger" disabled={!canSubmit}>
            {action === "login" ? t("confirmLogin") : t("confirmErase")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
