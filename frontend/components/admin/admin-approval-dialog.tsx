"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { setAdminApprovalHandler } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

type PendingApproval = { id: string; code: string; group: string; expires_at: string; second_owner: boolean };

/** Antrag aus einer Antwort 409 admin_approval_required (backend services/admin_approval_service.py). */
export function approvalFromResponse(text: string): PendingApproval | null {
  try {
    const approval = JSON.parse(text)?.detail?.approval;
    return approval && typeof approval.code === "string" ? (approval as PendingApproval) : null;
  } catch {
    return null;
  }
}

/**
 * Vier-Augen (1.20, RBAC Phase 1 RB3): zeigt nach einer Vier-Augen-Aktion den angelegten Antrag mit Code
 * und dem nächsten Schritt (andere Owner-Person unter «Freigaben» bzw. Betreiber mit admin_cli). In
 * AdminShell eingebunden; der Handler gilt für jede Admin-Anfrage (lib/api/client.ts).
 */
export function AdminApprovalDialog() {
  const t = useTranslations("admin.approvals");
  const locale = useLocale();
  const [approval, setApproval] = useState<PendingApproval | null>(null);

  useEffect(() => setAdminApprovalHandler((body) => setApproval(approvalFromResponse(body))), []);

  if (!approval) return null;
  const action = t(`groups.${approval.group}`);
  return (
    <Modal
      open
      size="s"
      title={t("dialog.title")}
      onClose={() => setApproval(null)}
      footer={(
        <div className="modal-actions">
          <button type="button" className="button-secondary" onClick={() => setApproval(null)}>{t("dialog.close")}</button>
          <Link href="/admin/approvals" className="button-primary" onClick={() => setApproval(null)}>{t("dialog.open")}</Link>
        </div>
      )}
    >
      <div className="grid admin-approval-dialog">
        <p>{t("dialog.body", { code: approval.code, action })}</p>
        <p className="admin-approval-code num" aria-label={t("columns.code")}>{approval.code}</p>
        <p>{approval.second_owner ? t("dialog.otherOwner", { code: approval.code }) : t("dialog.singleOwner", { code: approval.code })}</p>
        <p className="muted">{t("dialog.then", { at: formatDateTime(approval.expires_at, locale) })}</p>
      </div>
    </Modal>
  );
}
