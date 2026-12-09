"use client";

import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { formFromRole, RoleEditor } from "@/components/users/role-editor";
import { useConfirm } from "@/contexts/confirm-context";
import { roleName } from "@/lib/permissions";
import type { RoleRead } from "@/types/api";

type Props = {
  role: RoleRead;
  // Name des Kontos, von dem aus die Rolle geöffnet wurde (für den Hinweis)
  accountName: string;
  // Ungespeicherte Änderungen an der Person: vor dem Wechsel zur Rollenverwaltung nachfragen
  unsavedChanges: boolean;
  actorPermissions: string[];
  actorAssignedOnly: string[];
  enabledFeatures: string[];
  canCustomize: boolean;
  onClose: () => void;
  onSaved: (role: RoleRead) => void;
};

/** Rolle im Seitenpanel bearbeiten (Personenseite, Design «hocX Login und Rollen»): derselbe Editor und
 * dieselben Prüfungen wie in der Rollenverwaltung (RoleEditor), dazu der deutliche Hinweis, dass die
 * Änderung für alle Konten der Rolle gilt. */
export function RoleSidePanel({ role, accountName, unsavedChanges, actorPermissions, actorAssignedOnly, enabledFeatures, canCustomize, onClose, onSaved }: Props) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tPerson = useTranslations("participants.person.access");
  const confirm = useConfirm();
  const router = useRouter();
  const initial = useMemo(() => formFromRole(role, canCustomize), [role, canCustomize]);
  const name = roleName(role, tNav);
  const href = `/users/roles?role=${role.id}` as Route;

  async function openManagement(event: React.MouseEvent) {
    event.preventDefault();
    if (unsavedChanges) {
      const ok = await confirm({ message: tPerson("leaveConfirm"), confirmLabel: tPerson("leaveAction") });
      if (!ok) return;
    }
    router.push(href);
  }

  return (
    <Modal open onClose={onClose} title={tPerson("panelTitle", { name })} description={t("modalDescription")} className="role-side-panel">
      <RoleEditor
        initial={initial}
        actorPermissions={actorPermissions}
        actorAssignedOnly={actorAssignedOnly}
        enabledFeatures={enabledFeatures}
        onCancel={onClose}
        onSaved={(saved) => onSaved(saved)}
        notice={<StatusBanner tone="warning" message={tPerson("panelNotice", { count: role.user_count, name: accountName })} />}
      />
      <Link href={href} className="person-section-link" onClick={(event) => void openManagement(event)}>{tPerson("openManagement")} ↗</Link>
    </Modal>
  );
}
