"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiBaseUrl } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";

/**
 * Sammeldruck eines Beitragslaufs (F5, 1.18): ein PDF mit allen (ausgestellten) Rechnungen des Laufs,
 * wahlweise nur die ohne E-Mail. Nutzt den F4-Endpunkt POST /finance/invoices/print (nur Kasse mit
 * zweitem Faktor; 403 mfa_required wird eigens gemeldet).
 */
export function DuesPrintDialog({ bk, runId, onClose }: { bk: (path: string) => string; runId: string; onClose: () => void }) {
  const t = useTranslations("finances");
  const showToast = useToast();
  const [onlyWithoutEmail, setOnlyWithoutEmail] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"mfa" | "none" | "failed" | null>(null);

  async function print() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${browserApiBaseUrl}${bk("/api/finance/invoices/print")}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: runId, only_without_email: onlyWithoutEmail }),
      });
      if (res.status === 403) {
        setError("mfa"); // i18n-ok: Zustandswert, keine Anzeige
        return;
      }
      if (res.status === 422) {
        setError("none"); // i18n-ok: Zustandswert, keine Anzeige
        return;
      }
      if (!res.ok) {
        setError("failed"); // i18n-ok: Zustandswert, keine Anzeige
        return;
      }
      const blob = await res.blob();
      const disposition = res.headers.get("content-disposition") ?? "";
      const plain = /filename="?([^";]+)"?/i.exec(disposition)?.[1];
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = plain ?? "Beitraege.pdf";
      link.click();
      URL.revokeObjectURL(url);
      showToast(t("dues.printStarted"), "success");
      onClose();
    } catch {
      setError("failed"); // i18n-ok: Zustandswert, keine Anzeige
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("dues.printTitle")} onClose={onClose}>
      <p className="muted">{t("dues.printLead")}</p>
      {error === "mfa" ? <StatusBanner tone="warning" message={t("dues.printMfaRequired")} /> : null}
      {error === "none" ? <StatusBanner tone="info" message={t("dues.printNone")} /> : null}
      {error === "failed" ? <StatusBanner tone="error" message={t("dues.printFailed")} /> : null}
      <label className="dues-include-toggle">
        <input type="checkbox" checked={onlyWithoutEmail} onChange={(e) => setOnlyWithoutEmail(e.target.checked)} />
        <span>{t("dues.printOnlyWithoutEmail")}</span>
      </label>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("dues.cancel")}
        </button>
        <button type="button" className="button-primary" onClick={() => void print()} disabled={busy} data-help-id="finances.dues.print">
          {t("dues.printDownload")}
        </button>
      </div>
    </Modal>
  );
}
