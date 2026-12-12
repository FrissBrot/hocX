"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { UserMfaOverview } from "@/types/api";

/** Passkey-Pflicht (1.15, Notweg): der hocX-Support setzt ein Pflicht-Konto nie sofort zurück, sondern
 * plant mit Grund und Prüfvermerk; ausgeführt wird nach 24 h (backend passkey_reset_service). Nur im
 * Adminportal, als Inhalt von MfaAdminModal; liest den Stand des Kontos selbst und erscheint nur bei
 * Passkey-Pflicht ohne geplante Rücksetzung. Einzelne Faktoren löscht der Support dort nicht
 * (Backend: support_reset_required). */
export function MfaSupportResetForm({ accountBase }: { accountBase: string | null }) {
  const t = useTranslations("security.mfaAdminModal");
  const tSecurity = useTranslations("security");
  const confirm = useConfirm();
  const showToast = useToast();
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [overview, setOverview] = useState<UserMfaOverview | null>(null);

  useEffect(() => {
    if (!accountBase) return;
    browserApiFetch<UserMfaOverview>(accountBase).then(setOverview).catch(() => setOverview(null));
  }, [accountBase]);

  async function schedule() {
    const ok = await confirm({ message: t("supportResetConfirm"), tone: "danger", confirmLabel: t("supportResetSchedule") });
    if (!ok) return;
    setBusy(true);
    try {
      const body = JSON.stringify({ reason: reason.trim(), verification_note: note.trim() });
      setOverview(await stepUpFetch<UserMfaOverview>("user-mfa-reset", `${accountBase}/support-reset`, { method: "POST", body }));
      showToast(t("supportResetScheduled"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("actionFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  if (!overview?.passkey_required || overview.support_reset_due_at) return null;
  return (
    <div className="grid">
      <StatusBanner tone="info" message={t("supportResetIntro")} />
      <label className="field-stack">
        <span className="field-label">{t("supportResetReason")}</span>
        <textarea rows={2} maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
      <label className="field-stack">
        <span className="field-label">{t("supportResetNote")}</span>
        <textarea rows={2} maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)} />
      </label>
      <button
        type="button"
        className="button-danger"
        disabled={busy || reason.trim().length < 10 || note.trim().length < 10}
        onClick={() => void schedule()}
      >
        {t("supportResetSchedule")}
      </button>
    </div>
  );
}
