"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { useFinesEnabled } from "@/lib/fines";
import { finesAwareText } from "@/lib/fines-access";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { roleNeedsMfa } from "@/components/users/access-helpers";
import { emptyForm, formFromRole, RoleEditor, readerDefaultHint, type RoleForm } from "@/components/users/role-editor";
import { expandPermissions, roleName } from "@/lib/permissions";
import { ROLE_TEMPLATES, templateSelection, type RoleTemplate } from "@/lib/role-templates";
import type { RoleRead } from "@/types/api";

type Props = {
  initialRoles: RoleRead[];
  // Eigene effektive Berechtigungen: nur diese lassen sich vergeben (keine Rechteausweitung).
  actorPermissions: string[];
  // Eigene Rechte, die nur für zugewiesene Objekte gelten: diese lassen sich nicht «für alle» vergeben.
  actorAssignedOnly?: string[];
  enabledFeatures: string[];
  // Eigene Rollen anlegen/ändern (Abo-Feature custom_roles); sonst nur ansehen und zuweisen
  canCustomize: boolean;
  // Deep-Link ?role=<id>: diese Rolle beim Laden im Editor öffnen (unbekannte IDs: nichts)
  initialRoleId?: string | null;
};

function RoleBadge({ role }: { role: RoleRead }) {
  const t = useTranslations("roles");
  if (role.locked) return <Badge variant="info">{t("badges.locked")}</Badge>;
  if (role.system_key) return <Badge variant="neutral">{t("badges.standard")}</Badge>;
  return null;
}

export { readerDefaultHint };

/** Rollen des Mandanten: anlegen, benennen, Berechtigungen zuordnen, löschen. Die Bereiche sind
 * nur Anzeige-Kategorien (permissions/catalog.json), keine eigenen Objekte. */
export function RoleManagement({ initialRoles, actorPermissions, actorAssignedOnly = [], enabledFeatures, canCustomize, initialRoleId = null }: Props) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tUsers = useTranslations("users");
  // Bussen-System aus (1.15): Vorlagen-Beschreibung ohne Bussen (Kassier)
  const finesVisible = useFinesEnabled();
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const confirm = useConfirm();
  const [roles, setRoles] = useState(initialRoles);
  // Ausgangsstand des Editors (bestehende Rolle, leer oder Vorlage); null = Dialog zu
  const [form, setForm] = useState<RoleForm | null>(null);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const own = useMemo(() => new Set(actorPermissions), [actorPermissions]);
  const ownAssignedOnly = useMemo(() => new Set(actorAssignedOnly), [actorAssignedOnly]);

  // Leser-Rolle mit Kassenbuch/allen Einreichungen: dezenter Hinweis, kein Zwang (PBD-001)
  const readerRole = roles.find((role) => role.system_key === "reader"); // rbac-ok: Hinweis zur Standardrolle, keine Rechteprüfung
  const readerListHint = readerRole
    ? readerDefaultHint(readerRole.system_key, new Set(readerRole.permissions), readerRole.scopes?.["submissions.read"])
    : null;

  function openRole(role: RoleRead) {
    setForm(formFromRole(role, canCustomize));
  }

  // «Neue Rolle aus Vorlage»: füllt nur das Formular; nur Rechte, die man selbst vergeben darf
  function openTemplate(template: RoleTemplate) {
    const { selected, scopes: templateScopes, omitted } = templateSelection(template, own, ownAssignedOnly);
    setTemplatesOpen(false);
    setForm({
      ...emptyForm(),
      name: t(`templates.${template.key}.name`),
      description: finesAwareText(t, `templates.${template.key}.description`, finesVisible),
      selected,
      scopes: templateScopes,
      template: { key: template.key, omitted },
    });
  }

  const openedDeepLink = useRef<string | null>(null);
  useEffect(() => {
    if (!initialRoleId || openedDeepLink.current === initialRoleId) return;
    openedDeepLink.current = initialRoleId;
    const role = roles.find((item) => item.id === initialRoleId);
    if (role) openRole(role);
    // Nur beim Laden bzw. bei geändertem Parameter, nicht bei jeder Änderung der Rollenliste
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialRoleId]);

  async function remove(role: RoleRead) {
    const ok = await confirm({ message: t("deleteConfirm", { name: roleName(role, tNav) }), tone: "danger", confirmLabel: t("delete") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/roles/${role.id}`, { method: "DELETE" });
      setRoles((current) => current.filter((item) => item.id !== role.id));
      showToast(t("toasts.deleted"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.deleteFailed")), "error");
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageHint")}</p>
        </div>
        {canCustomize ? (
          <div className="table-actions">
            <button type="button" className="button-secondary" onClick={() => setTemplatesOpen(true)}>
              {t("fromTemplate")}
            </button>
            <button type="button" className="button-primary" onClick={() => setForm(emptyForm())}>
              {t("newRole")}
            </button>
          </div>
        ) : null}
      </div>

      {readerRole && readerListHint ? (
        <div className="roles-reader-hint">
          <StatusBanner tone="info" message={t(`readerHint.${readerListHint}`, { role: roleName(readerRole, tNav) })} />
          {canCustomize ? (
            <button type="button" className="button-secondary" onClick={() => openRole(readerRole)}>
              {t("readerHint.adjust")}
            </button>
          ) : null}
        </div>
      ) : null}

      <DataTable
        className="data-table-lg"
        columns={[t("columns.name"), t("columns.permissions"), { key: "users", label: t("columns.users"), numeric: true }, t("columns.actions")]}
        emptyMessage={t("empty")}
      >
        {roles.map((role) => (
          <tr key={role.id} className="table-row-clickable" onClick={() => openRole(role)}>
            <td className="roles-table-name-cell">
              <span className="roles-table-name">
                <strong>{roleName(role, tNav)}</strong>
                <RoleBadge role={role} />
                {roleNeedsMfa(role) ? <Badge variant="warning">{t("badges.mfa")}</Badge> : null}
              </span>
              <span className="field-help">{role.description ?? (role.system_key ? finesAwareText(tUsers, `roleDescriptions.${role.system_key}`, finesVisible) : "")}</span>
            </td>
            <td>{t("permissionCount", { count: role.permissions.length })}</td>
            <td className="num num-end">{role.user_count}</td>
            <td onClick={(event) => event.stopPropagation()}>
              <ActionMenu
                items={[
                  { label: role.locked || !canCustomize ? t("view") : t("edit"), onClick: () => openRole(role) },
                  ...(role.system_key ? [] : [{ label: t("delete"), onClick: () => void remove(role), danger: true }]),
                ]}
              />
            </td>
          </tr>
        ))}
      </DataTable>

      <Modal open={templatesOpen} onClose={() => setTemplatesOpen(false)} title={t("templatePicker.title")} description={t("templatePicker.description")}>
        <div className="roles-template-list">
          {ROLE_TEMPLATES.map((template) => {
            const { selected, omitted } = templateSelection(template, own, ownAssignedOnly);
            const count = expandPermissions(selected).size;
            return (
              <button key={template.key} type="button" className="roles-template-option" disabled={count === 0} onClick={() => openTemplate(template)}>
                <span className="roles-checklist-name">{t(`templates.${template.key}.name`)}</span>
                <span className="field-help">{finesAwareText(t, `templates.${template.key}.description`, finesVisible)}</span>
                <span className="field-help">{t("permissionCount", { count })}</span>
                {omitted.length > 0 ? <span className="field-help">{t("templatePicker.omitted", { count: omitted.length })}</span> : null}
              </button>
            );
          })}
        </div>
      </Modal>

      <Modal
        open={!!form}
        onClose={() => setForm(null)}
        title={form?.id ? (form.locked ? t("viewTitle") : t("editTitle")) : t("createTitle")}
        description={t("modalDescription")}
        size="wide"
      >
        {form ? (
          <RoleEditor
            key={form.id ?? "new"}
            initial={form}
            actorPermissions={actorPermissions}
            actorAssignedOnly={actorAssignedOnly}
            enabledFeatures={enabledFeatures}
            onCancel={() => setForm(null)}
            onSaved={(saved, created) => {
              setRoles((current) => (created ? [...current, saved] : current.map((role) => (role.id === saved.id ? saved : role))));
              setForm(null);
            }}
          />
        ) : null}
      </Modal>
    </div>
  );
}
