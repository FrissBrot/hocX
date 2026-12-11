"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { formatMfaDate, mfaFactorTypeLabel, useMfaFactorName } from "@/lib/hooks/use-mfa-enrollment";
import { formatDateTime } from "@/lib/utils/format";
import type { Locale } from "@/i18n/locale-config.generated";
import { UserMfaOverview } from "@/types/api";

type Props = {
  open: boolean;
  onClose: () => void;
  title: string;
  loadPath: string | null;
  deletePathBase: string | null;
};

export function MfaAdminModal({ open, onClose, title, loadPath, deletePathBase }: Props) {
  const factorName = useMfaFactorName();
  const t = useTranslations("security.mfaAdminModal");
  const tSecurity = useTranslations("security");
  const locale = useLocale() as Locale;
  const confirm = useConfirm();
  const showToast = useToast();
  const [overview, setOverview] = useState<UserMfaOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  // Rücksetzung durch den hocX-Support (1.15): Grund und Prüfvermerk sind Pflicht
  const [supportReason, setSupportReason] = useState("");
  const [supportNote, setSupportNote] = useState("");
  // Plattform-Admin (Pfad /api/admin/...) bzw. Verwaltung der Organisation
  const isPlatform = Boolean(deletePathBase?.startsWith("/api/admin/"));
  const accountBase = deletePathBase ? deletePathBase.replace(/\/factors$/, "") : null;
  // Passkey-Pflicht: der Support setzt nur mit Wartefrist zurück, nicht je Faktor
  const supportOnly = isPlatform && Boolean(overview?.passkey_required);

  useEffect(() => {
    if (!open || !loadPath) {
      return;
    }
    setLoading(true);
    browserApiFetch<UserMfaOverview>(loadPath)
      .then((result) => setOverview(result))
      .catch((error) => {
        showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("loadFailed")), "error");
      })
      .finally(() => setLoading(false));
  }, [loadPath, open, showToast, t, tSecurity]);

  async function deleteFactor(factorId: string, label: string) {
    if (!deletePathBase) return;
    const ok = await confirm({
      message: t("deleteConfirm", { label }),
      tone: "danger",
      confirmLabel: t("deleteNow"),
    });
    if (!ok) return;
    try {
      const path = `${deletePathBase}/${factorId}`;
      // Im Plattform-Admin: MFA eines Kontos zurücksetzen nur mit Passkey-Bestätigung (Security-Review M2)
      const next = path.startsWith("/api/admin/")
        ? await stepUpFetch<UserMfaOverview>("user-mfa-reset", path, { method: "DELETE" })
        : await browserApiFetch<UserMfaOverview>(path, { method: "DELETE" });
      setOverview(next);
      showToast(t("factorDeleted"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("factorDeleteFailed")), "error");
    }
  }

  async function runAction(action: () => Promise<UserMfaOverview>, success: string, failure: string) {
    setBusy(true);
    try {
      setOverview(await action());
      showToast(success, "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", failure), "error");
    } finally {
      setBusy(false);
    }
  }

  function resendLink() {
    if (!accountBase) return;
    void runAction(
      () => browserApiFetch<UserMfaOverview>(`${accountBase}/passkey-reset-link`, { method: "POST" }),
      t("resetLinkSent"),
      t("actionFailed"),
    );
  }

  function cancelSupportReset() {
    if (!accountBase) return;
    void runAction(
      () => browserApiFetch<UserMfaOverview>(`${accountBase}/support-reset/cancel`, { method: "POST" }),
      t("supportResetCancelled"),
      t("actionFailed"),
    );
  }

  async function scheduleSupportReset() {
    if (!accountBase) return;
    const ok = await confirm({ message: t("supportResetConfirm"), tone: "danger", confirmLabel: t("supportResetSchedule") });
    if (!ok) return;
    const body = JSON.stringify({ reason: supportReason.trim(), verification_note: supportNote.trim() });
    void runAction(
      () => stepUpFetch<UserMfaOverview>("user-mfa-reset", `${accountBase}/support-reset`, { method: "POST", body }),
      t("supportResetScheduled"),
      t("actionFailed"),
    );
  }

  const supportDue = overview?.support_reset_due_at ?? null;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      description={t("description")}
      size="wide"
    >
      <div className="grid">
        <div className="security-summary-card">
          <div>
            <div className="eyebrow">{t("status")}</div>
            <strong>{overview?.required ? t("mandatory") : t("optional")}</strong>
            <div className="muted">
              {loading ? t("loading") : overview?.has_factors ? t("factorCount", { count: overview.factors.length }) : t("noFactorsYet")}
            </div>
            {overview?.preferred_factor_type ? (
              <div className="muted">{t("defaultMethod", { method: mfaFactorTypeLabel(overview.preferred_factor_type) })}</div>
            ) : null}
          </div>
        </div>

        {supportDue ? (
          <div className="grid">
            <StatusBanner tone="warning" message={t("supportResetPending", { date: formatDateTime(supportDue, locale) })} />
            {!isPlatform ? (
              <button type="button" className="button-secondary" disabled={busy} onClick={cancelSupportReset}>
                {t("supportResetCancel")}
              </button>
            ) : null}
          </div>
        ) : null}
        {overview?.passkey_reset_pending ? (
          <div className="grid">
            <StatusBanner tone="info" message={t("resetPending")} />
            {!isPlatform ? (
              <button type="button" className="button-secondary" disabled={busy} onClick={resendLink}>
                {t("resetLinkResend")}
              </button>
            ) : null}
          </div>
        ) : null}
        {supportOnly && !supportDue ? (
          <div className="grid">
            <StatusBanner tone="info" message={t("supportResetIntro")} />
            <label className="field-stack">
              <span className="field-label">{t("supportResetReason")}</span>
              <textarea rows={2} maxLength={1000} value={supportReason} onChange={(event) => setSupportReason(event.target.value)} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("supportResetNote")}</span>
              <textarea rows={2} maxLength={1000} value={supportNote} onChange={(event) => setSupportNote(event.target.value)} />
            </label>
            <button
              type="button"
              className="button-danger"
              disabled={busy || supportReason.trim().length < 10 || supportNote.trim().length < 10}
              onClick={() => void scheduleSupportReset()}
            >
              {t("supportResetSchedule")}
            </button>
          </div>
        ) : null}

        <div className="security-factor-list">
          {!loading && (!overview || overview.factors.length === 0) ? (
            <div className="selection-card muted">{t("noFactors")}</div>
          ) : null}
          {overview?.factors.map((factor) => (
            <article key={factor.id} className="security-factor-card">
              <div className="security-factor-main">
                <div className="security-factor-row">
                  <strong>{factorName(factor)}</strong>
                  <span className="pill">{mfaFactorTypeLabel(factor.factor_type)}</span>
                </div>
                <div className="muted">{t("setUpAt", { date: formatMfaDate(factor.created_at, locale) })}</div>
                <div className="muted">{t("lastUsedAt", { date: formatMfaDate(factor.last_used_at, locale) })}</div>
              </div>
              {!supportOnly ? (
                <button
                  type="button"
                  className="button-secondary button-danger"
                  onClick={() => void deleteFactor(factor.id, factorName(factor))}
                >
                  {t("delete")}
                </button>
              ) : null}
            </article>
          ))}
        </div>
      </div>
    </Modal>
  );
}
