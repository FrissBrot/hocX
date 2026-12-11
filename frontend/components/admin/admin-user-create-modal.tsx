"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { getRoleOptions } from "@/components/admin/admin-tenant-settings-modal";
import { TenantPicker } from "@/components/admin/tenant-picker";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { locales, localeConfig } from "@/i18n/locale-config.generated";
import { stepUpFetch } from "@/lib/admin-step-up";
import type { UserSummary } from "@/types/api";
import { emptyUserForm, type UserFormState } from "@/components/users/user-form-shared";

/** Formular ohne Passwort (1.5.1): Logins entstehen nur über einen Einladungs- bzw.
 * Zurücksetzungslink, den die Person selbst einlöst. */
type CreateForm = Omit<UserFormState, "password"> & { send_invite: boolean };

function emptyForm(tenantId: string): CreateForm {
  const { password: _password, ...rest } = emptyUserForm("");
  void _password;
  return { ...rest, tenant_id: tenantId, send_invite: false };
}

/**
 * «Benutzer anlegen» der Plattform-Admin-Konsole: gleicher Dialog und gleicher Endpunkt
 * (`POST /api/admin/users`, Step-up «user-manage») für die Seite «Benutzer» und den Reiter
 * «Benutzer» einer Organisation. Mit `fixedTenant` ist die Organisation vorbelegt und nicht änderbar.
 */
export function AdminUserCreateModal({
  open,
  onClose,
  onCreated,
  fixedTenant,
  defaultTenantId = "",
}: {
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
  fixedTenant?: { id: string; name: string };
  defaultTenantId?: string;
}) {
  const t = useTranslations("admin");
  const tUm = useTranslations("admin.userManagement");
  const showToast = useToast();
  const roleOptions = useMemo(() => getRoleOptions(t), [t]);
  const initialTenantId = fixedTenant?.id ?? defaultTenantId;
  const [form, setForm] = useState<CreateForm>(() => emptyForm(initialTenantId));
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setForm(emptyForm(initialTenantId));
      setFormError(null);
    }
  }, [open, initialTenantId]);

  function update(next: Partial<CreateForm>) {
    setForm((current) => ({ ...current, ...next }));
  }

  const formValid = form.display_name.trim() !== "" && form.tenant_id !== "" && (!form.send_invite || form.email.trim() !== "");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFormError(null);
    const payload = {
      first_name: form.first_name,
      last_name: form.last_name,
      display_name: form.display_name,
      email: form.email.trim() || null,
      preferred_language: form.preferred_language,
      is_active: form.is_active,
      tenant_id: form.tenant_id,
      system_role: form.system_role,
      send_invite: form.send_invite,
    };
    try {
      await stepUpFetch<UserSummary>("user-manage", "/api/admin/users", { method: "POST", body: JSON.stringify(payload) });
      onCreated();
      onClose();
      showToast(form.send_invite ? tUm("toasts.userInvited") : tUm("toasts.userCreated"), "success");
    } catch (error) {
      const msg = error instanceof Error ? error.message : tUm("toasts.userSaveFailed");
      setFormError(msg);
      showToast(msg, "error");
    }
  }

  return (
    <Modal open={open} onClose={onClose} title={tUm("createUserTitle")} description="" size="wide">
      <ModalSaveForm className="grid" onSubmit={submit} id="user-create-form">
        <div className="three-col">
          <label className="field-stack">
            <span className="field-label">{tUm("firstName")}</span>
            <input value={form.first_name} onChange={(event) => update({ first_name: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{tUm("lastName")}</span>
            <input value={form.last_name} onChange={(event) => update({ last_name: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{tUm("displayName")}</span>
            <input value={form.display_name} onChange={(event) => update({ display_name: event.target.value })} />
          </label>
        </div>

        <div className="three-col">
          <label className="field-stack">
            <span className="field-label">{tUm("email")}</span>
            <input value={form.email} onChange={(event) => update({ email: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{tUm("language")}</span>
            <Select value={form.preferred_language} onChange={(event) => update({ preferred_language: event.target.value })}>
              {locales.map((code) => (
                <option key={code} value={code}>
                  {localeConfig[code].nativeLabel}
                </option>
              ))}
            </Select>
          </label>
          <label className="checkbox-line">
            <input type="checkbox" checked={form.is_active} onChange={(event) => update({ is_active: event.target.checked })} />
            {tUm("active")}
          </label>
        </div>

        <div className="two-col">
          <label className="checkbox-line">
            <input type="checkbox" checked={form.send_invite} onChange={(event) => update({ send_invite: event.target.checked })} />
            {tUm("sendInvite")}
          </label>
          <span className="field-help">{tUm("noPasswordHelp")}</span>
        </div>

        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{tUm("tenant")}</span>
            {fixedTenant ? (
              <input value={fixedTenant.name} readOnly />
            ) : (
              <TenantPicker value={form.tenant_id || null} onChange={(tenant) => update({ tenant_id: tenant?.id ?? "" })} />
            )}
          </label>
          <label className="field-stack">
            <span className="field-label">{tUm("role")}</span>
            <Select value={form.system_role} onChange={(event) => update({ system_role: event.target.value as UserFormState["system_role"] })}>
              {roleOptions.map((role) => (
                <option key={role.code} value={role.code}>
                  {role.label}
                </option>
              ))}
            </Select>
          </label>
        </div>

        {formError && <div className="form-error-banner" role="alert">{formError}</div>}

        <div className="table-actions table-actions-start">
          <button data-modal-save type="submit" className="button-secondary" disabled={!formValid}>
            {tUm("save")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
