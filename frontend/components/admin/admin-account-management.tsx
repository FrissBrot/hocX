"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { formatDateTime } from "@/lib/utils/format";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { useToast } from "@/contexts/toast-context";
import { useConfirm } from "@/contexts/confirm-context";
import { PlatformAdminSummary } from "@/types/api";
import { Select } from "@/components/ui/select";

type Props = {
  initialAdmins: PlatformAdminSummary[];
  currentAdminId: string;
};

export function AdminAccountManagement({ initialAdmins, currentAdminId }: Props) {
  const t = useTranslations("admin.accountManagement");
  const locale = useLocale();
  // Passwortregel/Leak-Prüfung (password_weak, password_leaked) übersetzt aus security.apiErrors
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const confirm = useConfirm();
  const [admins, setAdmins] = useState(initialAdmins);
  const [modalOpen, setModalOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<"owner" | "support">("support");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const created = await stepUpFetch<PlatformAdminSummary>("admin-manage", "/api/admin/admins", {
        method: "POST",
        body: JSON.stringify({ email, display_name: displayName, password, role }),
      });
      setAdmins((current) => [...current, created].sort((a, b) => a.email.localeCompare(b.email)));
      setModalOpen(false);
      setEmail("");
      setDisplayName("");
      setPassword("");
      setRole("support");
      showToast(t("toasts.created"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.createFailed")), "error");
    }
  }

  async function toggleRole(admin: PlatformAdminSummary) {
    const nextRole = admin.role === "owner" ? "support" : "owner";
    // Downgrading the OWN account had neither a confirmation nor a self-protection guard
    // (unlike the Deaktivieren button right next to it) - a misclick here instantly loses
    // write access to this whole panel, recoverable only by asking another owner to
    // restore it (audit A3, 2026-08-16).
    if (admin.id === currentAdminId && nextRole === "support") {
      const ok = await confirm({
        message: t("toasts.selfDowngradeConfirm"),
        tone: "danger",
        confirmLabel: t("setReadOnly"),
      });
      if (!ok) return;
    }
    try {
      const updated = await stepUpFetch<PlatformAdminSummary>("admin-manage", `/api/admin/admins/${admin.id}`, {
        method: "PATCH",
        body: JSON.stringify({ role: nextRole }),
      });
      setAdmins((current) => current.map((item) => (item.id === updated.id ? { ...updated, passkey_count: item.passkey_count, last_login_at: item.last_login_at } : item)));
      showToast(t("toasts.updated"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.updateFailed")), "error");
    }
  }

  async function toggleActive(admin: PlatformAdminSummary) {
    if (admin.is_active) {
      const ok = await confirm({
        message: t("toasts.deactivateConfirm", { name: admin.display_name }),
        tone: "danger",
        confirmLabel: t("deactivate"),
      });
      if (!ok) return;
    }
    try {
      const updated = await stepUpFetch<PlatformAdminSummary>("admin-manage", `/api/admin/admins/${admin.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !admin.is_active }),
      });
      setAdmins((current) => current.map((item) => (item.id === updated.id ? { ...updated, passkey_count: item.passkey_count, last_login_at: item.last_login_at } : item)));
      showToast(t("toasts.updated"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.updateFailed")), "error");
    }
  }

  return (
    <div className="grid">
      <DataToolbar
        title={t("title")}
        description={t("description")}
        actions={
          <button type="button" className="button-secondary" onClick={() => setModalOpen(true)}>
            {t("newAdmin")}
          </button>
        }
      />

      <DataTable density="compact" columns={[t("columns.name"), t("columns.role"), t("columns.passkeys"), t("columns.lastLogin"), t("columns.status"), t("columns.actions")]} emptyMessage={t("emptyAdmins")}>
        {admins.map((admin) => (
          <tr key={admin.id}>
            <td>
              <strong>{admin.display_name}</strong>
              {admin.id === currentAdminId ? <> <Badge variant="info">{t("you")}</Badge></> : null}
              <div className="muted admin-cell-sub">{admin.email}</div>
            </td>
            <td>
              <Badge variant={admin.role === "owner" ? "info" : "neutral"}>{admin.role === "owner" ? t("fullAccess") : t("readOnlyAccess")}</Badge>
            </td>
            <td>
              {/* Ohne Passkey kann sich ein Admin nicht anmelden (Passkey-Pflicht) - als Warnung zeigen */}
              <Badge variant={(admin.passkey_count ?? 0) > 0 ? "neutral" : "warning"}>{t("passkeyCount", { count: admin.passkey_count ?? 0 })}</Badge>
            </td>
            <td>{admin.last_login_at ? formatDateTime(admin.last_login_at, locale) : <span className="muted">{t("neverLoggedIn")}</span>}</td>
            <td>
              <Badge variant={admin.is_active ? "success" : "neutral"} dot>{admin.is_active ? t("active") : t("deactivated")}</Badge>
            </td>
            <td>
              <div className="table-actions table-actions-start">
                <button type="button" className="button-secondary" onClick={() => void toggleRole(admin)}>
                  {admin.role === "owner" ? t("setReadOnly") : t("setFullAccess")}
                </button>
                <button
                  type="button"
                  className={`button-secondary${admin.is_active ? " button-danger" : ""}`}
                  onClick={() => void toggleActive(admin)}
                  disabled={admin.id === currentAdminId && admin.is_active}
                >
                  {admin.is_active ? t("deactivate") : t("activate")}
                </button>
              </div>
            </td>
          </tr>
        ))}
      </DataTable>

      <Modal open={modalOpen} onClose={() => setModalOpen(false)} title={t("newAdminModalTitle")} description={t("newAdminModalDescription")}>
        <ModalSaveForm className="grid" onSubmit={submit}>
          <label className="field-stack">
            <span className="field-label">{t("name")}</span>
            <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} required />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("email")}</span>
            <input value={email} onChange={(event) => setEmail(event.target.value)} required />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("password")}</span>
            <input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} required minLength={8} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("columns.role")}</span>
            <Select value={role} onChange={(event) => setRole(event.target.value as "owner" | "support")}>
              <option value="owner">{t("fullAccess")}</option>
              <option value="support">{t("readOnlyAccess")}</option>
            </Select>
          </label>
          <div className="table-actions table-actions-start">
            <button data-modal-save type="submit" className="button-secondary">
              {t("create")}
            </button>
          </div>
        </ModalSaveForm>
      </Modal>
    </div>
  );
}
