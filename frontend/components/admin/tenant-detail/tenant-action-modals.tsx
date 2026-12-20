"use client";

// Aktionen zu einem Mandanten (Klonen, Export, Löschen) - gemeinsam genutzt von der Mandantenliste
// und der Detailseite /admin/tenants/[id] (Admin-Redesign §5.2). Herausgelöst aus
// admin-tenant-management.tsx, Verhalten unverändert (Step-up über stepUpFetch/stepUpHeaders).

import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch, stepUpHeaders } from "@/lib/admin-step-up";
import { LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { AdminTenantSummary } from "@/types/api";

// Wie export_crypto.MIN_PASSWORD_LENGTH im Backend.
export const EXPORT_PASSWORD_MIN_LENGTH = 12;

type ExportScope = "structure" | "structure_lists" | "full" | "full_abgabebox";

export function TenantCloneModal({
  tenant,
  onClose,
  onCloned,
}: {
  tenant: AdminTenantSummary | null;
  onClose: () => void;
  onCloned: (clone: AdminTenantSummary) => void | Promise<void>;
}) {
  const t = useTranslations("admin.tenants");
  const showToast = useToast();
  const [cloneName, setCloneName] = useState("");
  const [cloneMode, setCloneMode] = useState<"structure" | "full">("structure");
  const [cloneBusy, setCloneBusy] = useState(false);

  useEffect(() => {
    if (!tenant) return;
    setCloneName(t("cloneDefaultName", { name: tenant.name }));
    setCloneMode("structure");
  }, [tenant, t]);

  async function submitClone(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant) return;
    setCloneBusy(true);
    try {
      const clone = await stepUpFetch<AdminTenantSummary>("tenant-export", `/api/admin/tenants/${tenant.id}/clone`, {
        method: "POST",
        body: JSON.stringify({ new_name: cloneName, mode: cloneMode }),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      await onCloned(clone);
      onClose();
      showToast(t("cloned"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("cloneFailed"), "error");
    } finally {
      setCloneBusy(false);
    }
  }

  return (
    <Modal
      open={tenant !== null}
      onClose={onClose}
      title={tenant ? t("cloneTitleNamed", { name: tenant.name }) : t("cloneTitle")}
      description={t("cloneDescription")}
    >
      <form className="grid" onSubmit={submitClone}>
        <label className="field-stack">
          <span className="field-label">{t("nameOfNewTenant")}</span>
          <input value={cloneName} onChange={(event) => setCloneName(event.target.value)} required />
        </label>
        <div className="field-stack">
          <span className="field-label">{t("scope")}</span>
          <label className="field-radio-option">
            <input type="radio" name="clone-mode" value="structure" checked={cloneMode === "structure"} onChange={() => setCloneMode("structure")} />
            <span>
              <strong>{t("cloneStructureOnlyTitle")}</strong>
              <div className="muted">{t("cloneStructureOnlyDescription")}</div>
            </span>
          </label>
          <label className="field-radio-option">
            <input type="radio" name="clone-mode" value="full" checked={cloneMode === "full"} onChange={() => setCloneMode("full")} />
            <span>
              <strong>{t("cloneFullTitle")}</strong>
              <div className="muted">{t("cloneFullDescription")}</div>
            </span>
          </label>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>
            {t("cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={cloneBusy}>
            {cloneBusy ? t("cloning") : t("clone")}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function TenantExportModal({ tenant, onClose }: { tenant: AdminTenantSummary | null; onClose: () => void }) {
  const t = useTranslations("admin.tenants");
  const showToast = useToast();
  const [exportScope, setExportScope] = useState<ExportScope>("structure");
  const [exportPassword, setExportPassword] = useState("");
  const [exportPasswordConfirm, setExportPasswordConfirm] = useState("");
  const [exportCredentials, setExportCredentials] = useState(false);

  useEffect(() => {
    if (!tenant) return;
    setExportScope("structure");
    setExportPassword("");
    setExportPasswordConfirm("");
  }, [tenant]);

  // Ohne Passwort verschlüsselt das Backend mit dem Server-Schlüssel (export_crypto.py); mit
  // Passwort muss es lang genug und bestätigt sein.
  const exportPasswordTooShort = exportPassword !== "" && exportPassword.length < EXPORT_PASSWORD_MIN_LENGTH;
  const exportPasswordMismatch = exportPassword !== "" && exportPassword !== exportPasswordConfirm;

  async function submitExport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant) return;
    // POST statt GET-Link (Audit 2026-08-25): nur per JS vom eigenen Origin auslösbar, Download als Blob.
    try {
      const { browserApiBaseUrl } = await import("@/lib/api/client");
      // Das optionale Passwort steht nur im Body, nie in einer URL.
      const exportPath = `/api/admin/tenants/${tenant.id}/export`;
      const exportBody = JSON.stringify({ scope: exportScope, password: exportPassword || null, include_credentials: exportCredentials });
      // Export enthält alle Daten des Mandanten: nur mit Passkey-Bestätigung (Security-Review M2)
      const confirmHeaders = await stepUpHeaders("tenant-export", "POST", exportPath, exportBody);
      const res = await fetch(`${browserApiBaseUrl}${exportPath}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", ...confirmHeaders },
        body: exportBody,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const disposition = res.headers.get("content-disposition") ?? "";
      const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
      const filename = filenameMatch?.[1] ?? `${tenant.name}-export.zip.hocxenc`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("exportFailed"), "error");
      return;
    }
    onClose();
  }

  const scopes: { value: ExportScope; title: string; description: string }[] = [
    { value: "structure", title: t("exportStructureOnlyTitle"), description: t("exportStructureOnlyDescription") },
    { value: "structure_lists", title: t("exportStructureListsTitle"), description: t("exportStructureListsDescription") },
    { value: "full", title: t("exportFullTitle"), description: t("exportFullDescription") },
    { value: "full_abgabebox", title: t("exportFullAbgabeboxTitle"), description: t("exportFullAbgabeboxDescription") },
  ];

  return (
    <Modal
      open={tenant !== null}
      onClose={onClose}
      title={tenant ? t("exportTitleNamed", { name: tenant.name }) : t("exportTitle")}
      description={t("exportDescription")}
    >
      <form className="grid" onSubmit={submitExport}>
        <div className="field-stack">
          <span className="field-label">{t("scope")}</span>
          {scopes.map((scope) => (
            <label key={scope.value} className="field-radio-option">
              <input type="radio" name="export-scope" value={scope.value} checked={exportScope === scope.value} onChange={() => setExportScope(scope.value)} />
              <span>
                <strong>{scope.title}</strong>
                <div className="muted">{scope.description}</div>
              </span>
            </label>
          ))}
        </div>
        {/* Datenschutz-Audit Paket 6: Zugangsdaten nur auf ausdrücklichen Wunsch */}
        <label className="checkbox-row"><input type="checkbox" checked={exportCredentials} onChange={(event) => setExportCredentials(event.target.checked)} /><span>{t("exportCredentials")}</span></label>
        <p className="field-help">{t("exportCredentialsHint")}</p>
        <label className="field-stack">
          <span className="field-label">{t("exportPasswordLabel")}</span>
          <input type="password" autoComplete="new-password" value={exportPassword} onChange={(event) => setExportPassword(event.target.value)} />
          <span className="field-help">
            {exportPasswordTooShort ? t("exportPasswordTooShort", { min: EXPORT_PASSWORD_MIN_LENGTH }) : t("exportPasswordHelp")}
          </span>
        </label>
        {exportPassword ? (
          <label className="field-stack">
            <span className="field-label">{t("exportPasswordConfirmLabel")}</span>
            <input type="password" autoComplete="new-password" value={exportPasswordConfirm} onChange={(event) => setExportPasswordConfirm(event.target.value)} />
            {exportPasswordConfirm && exportPasswordMismatch ? <span className="field-help">{t("exportPasswordMismatch")}</span> : null}
          </label>
        ) : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>
            {t("cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={exportPasswordTooShort || exportPasswordMismatch}>
            {t("export")}
          </button>
        </div>
      </form>
    </Modal>
  );
}

type FinanceArchiveJob = {
  id: string;
  status: "queued" | "running" | "done" | "failed" | "expired";
  created_at: string;
  finished_at?: string | null;
  expires_at?: string | null;
  size_bytes?: number | null;
  books: number;
  years: number;
  invoices: number;
  receipts_missing: number;
};

/** Finanzarchiv vor der Löschung (FX/Paket 7, 1.18): verschlüsseltes AES-ZIP mit Buchhaltung,
 *  Rechnungen und Belegen aller Bücher. Passwort ist Pflicht (§4.4). Der Bau läuft asynchron im
 *  Hintergrundjob (POST stösst ihn nur an, Passkey wie beim Löschen); der Dialog verfolgt den
 *  Fortschritt und bietet den Download, sobald das Archiv fertig ist. */
export function TenantFinanceArchiveModal({ tenant, onClose }: { tenant: AdminTenantSummary | null; onClose: () => void }) {
  const t = useTranslations("admin.tenants");
  const showToast = useToast();
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [job, setJob] = useState<FinanceArchiveJob | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!tenant) return;
    setPassword("");
    setPasswordConfirm("");
    setJob(null);
    setBusy(false);
    // Beim Öffnen den Stand eines laufenden/fertigen Auftrags holen (z. B. nach erneutem Öffnen).
    let active = true;
    void (async () => {
      const latest = await loadLatest(tenant.id);
      if (active && latest) setJob(latest);
    })();
    return () => { active = false; };
  }, [tenant]);

  // Fortschritt verfolgen, solange ein Auftrag läuft.
  useEffect(() => {
    if (!tenant || !job || (job.status !== "queued" && job.status !== "running")) return;
    const timer = setInterval(async () => {
      const latest = await loadLatest(tenant.id);
      if (latest) setJob(latest);
    }, 3000);
    return () => clearInterval(timer);
  }, [tenant, job]);

  async function loadLatest(tenantId: string): Promise<FinanceArchiveJob | null> {
    try {
      const { browserApiBaseUrl } = await import("@/lib/api/client");
      const res = await fetch(`${browserApiBaseUrl}/api/admin/tenants/${tenantId}/finance-archives`, { credentials: "include" });
      if (!res.ok) return null;
      const jobs = (await res.json()) as FinanceArchiveJob[];
      return jobs[0] ?? null;
    } catch {
      return null;
    }
  }

  const tooShort = password !== "" && password.length < EXPORT_PASSWORD_MIN_LENGTH;
  const mismatch = passwordConfirm !== "" && password !== passwordConfirm;
  const running = job?.status === "queued" || job?.status === "running";

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tenant) return;
    setBusy(true);
    try {
      const { browserApiBaseUrl } = await import("@/lib/api/client");
      const path = `/api/admin/tenants/${tenant.id}/finance-archive`;
      const body = JSON.stringify({ password });
      const confirmHeaders = await stepUpHeaders("tenant-delete", "POST", path, body);
      const res = await fetch(`${browserApiBaseUrl}${path}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", ...confirmHeaders },
        body,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setJob((await res.json()) as FinanceArchiveJob);
      setPassword("");
      setPasswordConfirm("");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("financeArchiveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    if (!tenant || !job || job.status !== "done") return;
    try {
      const { browserApiBaseUrl } = await import("@/lib/api/client");
      const res = await fetch(`${browserApiBaseUrl}/api/admin/tenants/${tenant.id}/finance-archives/${job.id}/download`, { credentials: "include" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const disposition = res.headers.get("content-disposition") ?? "";
      const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
      const filename = filenameMatch?.[1] ?? `Finanzarchiv-${tenant.name}.zip`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("financeArchiveFailed"), "error");
    }
  }

  return (
    <Modal
      open={tenant !== null}
      onClose={onClose}
      title={tenant ? t("financeArchiveTitleNamed", { name: tenant.name }) : t("financeArchiveTitle")}
      description={t("financeArchiveDescription")}
    >
      {job && job.status !== "failed" ? (
        <div className="grid">
          {running ? (
            <p className="field-help" role="status">{t("financeArchiveBuilding")}</p>
          ) : job.status === "done" ? (
            <>
              <StatusBanner tone="success" message={t("financeArchiveReady", { books: job.books, years: job.years, invoices: job.invoices })} />
              {job.receipts_missing > 0 ? (
                <StatusBanner tone="warning" message={t("financeArchiveReceiptsMissing", { count: job.receipts_missing })} />
              ) : null}
            </>
          ) : (
            <StatusBanner tone="info" message={t("financeArchiveExpired")} />
          )}
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
            {job.status === "done" ? (
              <button type="button" className="button-primary" onClick={() => void download()}>{t("financeArchiveDownload")}</button>
            ) : null}
          </div>
        </div>
      ) : (
        <form className="grid" onSubmit={start}>
          {job?.status === "failed" ? <StatusBanner tone="error" message={t("financeArchiveFailed")} /> : null}
          <label className="field-stack">
            <span className="field-label">{t("financeArchivePasswordLabel")}</span>
            <input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} />
            <span className="field-help">
              {tooShort ? t("exportPasswordTooShort", { min: EXPORT_PASSWORD_MIN_LENGTH }) : t("financeArchivePasswordHelp")}
            </span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("exportPasswordConfirmLabel")}</span>
            <input type="password" autoComplete="new-password" value={passwordConfirm} onChange={(event) => setPasswordConfirm(event.target.value)} />
            {mismatch ? <span className="field-help">{t("exportPasswordMismatch")}</span> : null}
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
            <button type="submit" className="button-primary" disabled={busy || password.length < EXPORT_PASSWORD_MIN_LENGTH || mismatch}>
              {t("financeArchiveStart")}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}

/** Löschen mit Rückfrage und Passkey-Bestätigung (1.13: nur noch vormerken - die Organisation ist
 *  sofort gesperrt, endgültig gelöscht wird nach der Frist). Liefert true, wenn vorgemerkt. */
export function useTenantDelete(): (tenant: AdminTenantSummary) => Promise<boolean> {
  const t = useTranslations("admin.tenants");
  const showToast = useToast();
  const confirm = useConfirm();
  return async (tenant) => {
    const confirmed = await confirm({
      title: t("deleteConfirmTitle", { name: tenant.name }),
      message: t("deleteScheduleMessage", { participants: tenant.participant_count, users: tenant.user_count }),
      tone: "danger",
      confirmLabel: t("deleteSchedule"),
    });
    if (!confirmed) return false;
    try {
      await stepUpFetch("tenant-delete", `/api/admin/tenants/${tenant.id}`, { method: "DELETE" });
      showToast(t("deletionScheduled"), "success");
      return true;
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("deleteFailed"), "error");
      return false;
    }
  };
}

/** Vormerkung zur Löschung aufheben (Passkey-Bestätigung); liefert true, wenn abgebrochen. */
export function useTenantDeletionCancel(): (tenant: AdminTenantSummary) => Promise<boolean> {
  const t = useTranslations("admin.tenants");
  const showToast = useToast();
  const confirm = useConfirm();
  return async (tenant) => {
    const confirmed = await confirm({
      title: t("deletionCancelConfirmTitle", { name: tenant.name }),
      message: t("deletionCancelConfirmMessage"),
      confirmLabel: t("deletionCancel"),
    });
    if (!confirmed) return false;
    try {
      await stepUpFetch("tenant-delete", `/api/admin/tenants/${tenant.id}/deletion/cancel`, { method: "POST" });
      showToast(t("deletionCancelled"), "success");
      return true;
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("deletionCancelFailed"), "error");
      return false;
    }
  };
}
