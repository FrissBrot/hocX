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
import { adminCan, PLATFORM_ROLES, primaryRole, type PlatformRole } from "@/lib/admin/permissions";
import { PLATFORM_ROLE_PERMISSIONS } from "@/lib/admin/platform-roles.generated";

type Props = {
  initialAdmins: PlatformAdminSummary[];
  currentAdminId: string;
  /** Rechte der angemeldeten Person (Sitzung); Vergabe nur nach unten (Backend platform_authz.can_grant) */
  permissions: readonly string[];
};

const ROLE_BADGE: Record<PlatformRole, "info" | "success" | "warning" | "neutral"> = {
  owner: "info", technical: "neutral", customer_support: "neutral", billing: "neutral", readonly: "neutral",
};

/** Rolle eines Kontos; ältere Antworten ohne roles: aus dem Wert bis 1.19. */
function roleOf(admin: PlatformAdminSummary): PlatformRole {
  return primaryRole(admin.roles) ?? (admin.role === "owner" ? "owner" : "readonly");
}

export function AdminAccountManagement({ initialAdmins, currentAdminId, permissions }: Props) {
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
  const [role, setRole] = useState<PlatformRole>("readonly");
  const [roleTarget, setRoleTarget] = useState<PlatformAdminSummary | null>(null);
  const [nextRole, setNextRole] = useState<PlatformRole>("readonly");
  const canManage = adminCan(permissions, "platform.admins.manage");
  // Vergabe nur nach unten: alle Rechte der Rolle muss die Person selbst haben
  const grantable = PLATFORM_ROLES.filter((code) => PLATFORM_ROLE_PERMISSIONS[code].every((permission) => permissions.includes(permission)));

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
      setRole("readonly");
      showToast(t("toasts.created"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.createFailed")), "error");
    }
  }

  function openRole(admin: PlatformAdminSummary) {
    setRoleTarget(admin);
    setNextRole(roleOf(admin));
  }

  async function saveRole(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!roleTarget) return;
    try {
      const updated = await stepUpFetch<PlatformAdminSummary>("admin-manage", `/api/admin/admins/${roleTarget.id}`, {
        method: "PATCH",
        body: JSON.stringify({ role: nextRole }),
      });
      setAdmins((current) => current.map((item) => (item.id === updated.id ? { ...updated, passkey_count: item.passkey_count, last_login_at: item.last_login_at } : item)));
      setRoleTarget(null);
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
          <button type="button" className="button-secondary" onClick={() => setModalOpen(true)} disabled={!canManage}>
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
              <Badge variant={ROLE_BADGE[roleOf(admin)]}>{t(`platformRoles.${roleOf(admin)}.label`)}</Badge>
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
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => openRole(admin)}
                  disabled={!canManage || admin.id === currentAdminId}
                  title={admin.id === currentAdminId ? t("ownRole") : undefined}
                >
                  {t("changeRole")}
                </button>
                <button
                  type="button"
                  className={`button-secondary${admin.is_active ? " button-danger" : ""}`}
                  onClick={() => void toggleActive(admin)}
                  disabled={!canManage || (admin.id === currentAdminId && admin.is_active)}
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
            <Select value={role} onChange={(event) => setRole(event.target.value as PlatformRole)}>
              {grantable.map((code) => <option key={code} value={code}>{t(`platformRoles.${code}.label`)}</option>)}
            </Select>
            <span className="field-hint">{t(`platformRoles.${role}.description`)}</span>
          </label>
          <div className="table-actions table-actions-start">
            <button data-modal-save type="submit" className="button-secondary">
              {t("create")}
            </button>
          </div>
        </ModalSaveForm>
      </Modal>

      <Modal
        open={roleTarget !== null}
        onClose={() => setRoleTarget(null)}
        title={roleTarget ? t("changeRoleTitle", { name: roleTarget.display_name }) : t("changeRole")}
        description={t("changeRoleDescription")}
      >
        <ModalSaveForm className="grid" onSubmit={saveRole}>
          <fieldset className="field-stack admin-role-options">
            <legend className="field-label">{t("roleLabel")}</legend>
            {PLATFORM_ROLES.map((code) => (
              <label key={code} className="admin-role-option">
                <input
                  type="radio"
                  name="platform-role"
                  value={code}
                  checked={nextRole === code}
                  disabled={!grantable.includes(code)}
                  onChange={() => setNextRole(code)}
                />
                <span>
                  <strong>{t(`platformRoles.${code}.label`)}</strong>
                  <span className="muted admin-role-option-text">{t(`platformRoles.${code}.description`)}</span>
                </span>
              </label>
            ))}
            {grantable.length < PLATFORM_ROLES.length ? <span className="field-hint">{t("roleOnlyDownwards")}</span> : null}
          </fieldset>
          <div className="table-actions table-actions-start">
            <button data-modal-save type="submit" className="button-secondary" disabled={!roleTarget || nextRole === roleOf(roleTarget)}>
              {t("saveRole")}
            </button>
          </div>
        </ModalSaveForm>
      </Modal>
    </div>
  );
}
