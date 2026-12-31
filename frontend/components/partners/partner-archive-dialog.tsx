"use client";

import Link from "next/link";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import type { PartnerRead } from "./partner-types";
import { partnerErrorCode, usePartnerError } from "./partner-ui";

/** Dialog S «{Name} archivieren?» (Brief Nr. 53): was bleibt, was endet. Zahlt der Partner bestätigt für
 * Mitglieder, sperrt das Backend (409 partner_payer_links_active): dann der Grund statt des Knopfs. */
export function PartnerArchiveDialog({ partnerId, name, blockedReason, onClose, onArchived }: {
  partnerId: string;
  name: string;
  /** Schon bekannter Grund (z. B. aktive Zahler-Zuordnung auf der Detailseite) */
  blockedReason?: string | null;
  onClose: () => void;
  onArchived: (partner: PartnerRead) => void;
}) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState<string | null>(blockedReason ?? null);

  async function archive() {
    setBusy(true);
    try {
      const saved = await browserApiFetch<PartnerRead>(`/api/partners/${encodeURIComponent(partnerId)}/archive`, { method: "POST" });
      showToast(t("archive.done"), "success");
      onArchived(saved);
    } catch (err) {
      if (partnerErrorCode(err) === "partner_payer_links_active") setBlocked(t("archive.blockedPayer", { name }));
      else showToast(errorText(err), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="s"
      title={t("archive.title", { name })}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("form.cancel")}</button>
          {blocked ? null : (
            <button type="button" className="button-primary" disabled={busy} onClick={() => void archive()} data-testid="partner-archive-confirm">
              {t("archive.confirm")}
            </button>
          )}
        </div>
      }
    >
      {blocked ? (
        <StatusBanner
          tone="warning"
          title={t("archive.blockedTitle")}
          message={blocked}
          actions={<Link href={`/partners/${partnerId}#partner-pays-for`} className="button-secondary" onClick={onClose}>{t("archive.openPayer")}</Link>}
          testId="partner-archive-blocked"
        />
      ) : null}
      <p>{t("archive.keeps", { name })}</p>
      <p className="muted">{t("archive.ends")}</p>
    </Modal>
  );
}
