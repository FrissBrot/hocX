"use client";

import { useMemo, useRef, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { finesAwareText } from "@/lib/fines-access";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { NavIcon } from "@/components/ui/nav-icons";
import { Popover } from "@/components/ui/popover";
import { SearchInput } from "@/components/ui/search-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { buildPermissionGroups, PermissionAreaCards } from "@/components/users/permission-areas";
import { useFinesEnabled } from "@/lib/fines";
import { SCOPED_PERMISSIONS, roleName } from "@/lib/permissions";
import { PERMISSIONS, type PermissionKey } from "@/lib/permissions.generated";
import type { RoleRead } from "@/types/api";

const REQUIRES_MFA = new Set(PERMISSIONS.filter((permission) => permission.requiresMfa).map((permission) => permission.key));

// Ab so vielen Rollen der Organisation: gewählte Rollen als Liste statt Kacheln
export const ROLE_LIST_FROM = 6;

type RoleFilter = "all" | "standard" | "custom";

/** Rechte aller gewählten Rollen mit den Rollen, aus denen sie stammen (Vereinigungsmenge). Eine
 * Rolle trägt bereits ihre impliziten Rechte (RoleRead.permissions), die Herkunft braucht daher
 * keine eigene Berechnung im Backend. */
export function permissionSources(roles: RoleRead[], roleIds: string[], roleLabel: (role: RoleRead) => string): Map<PermissionKey, string[]> {
  const result = new Map<PermissionKey, string[]>();
  for (const role of roles) {
    if (!roleIds.includes(role.id)) continue;
    for (const key of role.permissions as PermissionKey[]) {
      result.set(key, [...(result.get(key) ?? []), roleLabel(role)]);
    }
  }
  return result;
}

function roleMark(allowed: boolean, checked: boolean) {
  if (!allowed) return <NavIcon name="lock" width={14} height={14} />;
  return checked ? <ActionIcon name="check" width={14} height={14} /> : null;
}

function RolePermissionAreas({ role }: { role: RoleRead }) {
  const held = useMemo(() => new Map((role.permissions as PermissionKey[]).map((key) => [key, {}])), [role]);
  // Bussen-System aus (1.15): Bussen-Rechte ausblenden (die Rolle behält sie)
  const showsFines = useFinesEnabled();
  return <PermissionAreaCards groups={buildPermissionGroups(held, undefined, !showsFines)} showMissing={false} />;
}

/** Rollen eines Kontos wählen (mehrere möglich). Rollen mit Berechtigungen, die der Akteur selbst
 * nicht hat, sind gesperrt - das Backend lehnt sie ohnehin ab (keine Rechteausweitung). Bis
 * ROLE_LIST_FROM Rollen als Kacheln, darüber die gewählten Rollen als aufklappbare Liste mit
 * «Rolle hinzufügen» (Suche, Filter Standard/Eigene). */
export function RoleChecklist({
  roles,
  value,
  onChange,
  actorPermissions,
  savedValue,
  onEditRole,
  rolesHref,
}: {
  roles: RoleRead[];
  value: string[];
  onChange: (roleIds: string[]) => void;
  actorPermissions: readonly string[];
  // Gespeicherter Stand: eine gewählte, noch nicht gespeicherte Rolle wird als «neu» markiert
  savedValue?: string[];
  // Rolle selbst bearbeiten (Seitenpanel); ohne diese Funktion kein Knopf
  onEditRole?: (role: RoleRead) => void;
  // Link «Alle Rollen verwalten» im Auswahlfenster
  rolesHref?: string;
}) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tUsers = useTranslations("users");
  // Bussen-System aus (1.15): Rollenbeschreibungen ohne Bussen
  const finesVisible = useFinesEnabled();
  const own = useMemo(() => new Set(actorPermissions), [actorPermissions]);
  const selected = new Set(value);
  const needsMfa = roles.some((role) => selected.has(role.id) && role.permissions.some((key) => REQUIRES_MFA.has(key as PermissionKey)));
  const asList = roles.length >= ROLE_LIST_FROM;
  const [expanded, setExpanded] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<RoleFilter>("all");
  const addRef = useRef<HTMLButtonElement>(null);

  const describe = (role: RoleRead) => role.description ?? (role.system_key ? finesAwareText(tUsers, `roleDescriptions.${role.system_key}`, finesVisible) : null);
  const allowedOf = (role: RoleRead) => role.permissions.every((key) => own.has(key));
  const isNew = (role: RoleRead) => Boolean(savedValue) && selected.has(role.id) && !savedValue!.includes(role.id);
  const add = (role: RoleRead) => onChange([...value, role.id]);
  const remove = (role: RoleRead) => onChange(value.filter((roleId) => roleId !== role.id));

  const unselected = roles.filter((role) => !selected.has(role.id));
  const filtered = unselected.filter((role) => {
    if (filter === "standard" && !role.system_key) return false;
    if (filter === "custom" && role.system_key) return false;
    const needle = query.trim().toLowerCase();
    return !needle || `${roleName(role, tNav)} ${describe(role) ?? ""}`.toLowerCase().includes(needle);
  });
  const countOf = (kind: RoleFilter) => unselected.filter((role) => kind === "all" || (kind === "standard") === Boolean(role.system_key)).length;

  return (
    <div className="field-stack" role="group" aria-label={t("userRoles.label")}>
      {needsMfa ? <StatusBanner tone="warning" message={t("userRoles.mfaWarning")} /> : null}

      {!asList ? (
        <div className="role-tiles">
          {roles.map((role) => {
            const allowed = allowedOf(role);
            const description = describe(role);
            const checked = selected.has(role.id);
            const mark = roleMark(allowed, checked);
            return (
              <label key={role.id} className={`role-tile${selected.has(role.id) ? " role-tile-on" : ""}${allowed ? "" : " role-tile-locked"}`}>
                <input
                  type="checkbox"
                  className="role-tile-input"
                  checked={selected.has(role.id)}
                  disabled={!allowed}
                  onChange={(event) => (event.target.checked ? add(role) : remove(role))}
                />
                <span className="role-tile-check" aria-hidden="true">
                  {mark}
                </span>
                <span className="role-tile-text">
                  <span className="role-tile-name">
                    {roleName(role, tNav)}
                    {isNew(role) ? <span className="role-new">{t("userRoles.new")}</span> : null}
                    <span className="role-tile-count">{t("permissionCount", { count: role.permissions.length })}</span>
                  </span>
                  {description ? <span className="role-tile-desc">{description}</span> : null}
                  {!allowed ? <span className="role-tile-note"><NavIcon name="lock" width={12} height={12} />{t("notOwned")}</span> : null}
                </span>
              </label>
            );
          })}
        </div>
      ) : (
        <>
          <ul className="role-list">
            {roles.filter((role) => selected.has(role.id)).map((role) => {
              const open = expanded === role.id;
              const description = describe(role);
              return (
                <li key={role.id} className={open ? "role-row role-row-open" : "role-row"}>
                  <div className="role-row-head">
                    <button type="button" className="role-row-toggle" aria-expanded={open} aria-label={roleName(role, tNav)} onClick={() => setExpanded(open ? null : role.id)}>
                      <ActionIcon name={open ? "chevronDown" : "chevronRight"} width={14} height={14} />
                    </button>
                    <span className="role-row-name">
                      <strong>{roleName(role, tNav)}</strong>
                      <Badge variant="neutral">{role.system_key ? t("badges.standard") : t("userRoles.custom")}</Badge>
                      {isNew(role) ? <span className="role-new">{t("userRoles.new")}</span> : null}
                      {description ? <small className="muted">{description}</small> : null}
                    </span>
                    <span className="role-row-count">{t("permissionCount", { count: role.permissions.length })}</span>
                    {onEditRole ? (
                      <button type="button" className="button-icon-soft" aria-label={t("userRoles.editRole", { name: roleName(role, tNav) })} title={t("userRoles.editRole", { name: roleName(role, tNav) })} onClick={() => onEditRole(role)}>
                        <ActionIcon name="edit" width={14} height={14} />
                      </button>
                    ) : null}
                    <button type="button" className="button-icon-soft" disabled={!allowedOf(role)} aria-label={t("userRoles.removeRole", { name: roleName(role, tNav) })} title={t("userRoles.removeRole", { name: roleName(role, tNav) })} onClick={() => remove(role)}>
                      <ActionIcon name="close" width={14} height={14} />
                    </button>
                  </div>
                  {open ? (
                    <div className="role-row-body">
                      <span className="muted">{t("userRoles.rolePermissions", { count: role.permissions.length, accounts: role.user_count })}</span>
                      <RolePermissionAreas role={role} />
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
          <button ref={addRef} type="button" className="role-add" aria-haspopup="dialog" aria-expanded={addOpen} onClick={() => setAddOpen(!addOpen)}>
            <ActionIcon name="add" width={16} height={16} />
            {t("userRoles.add")}
            <span className="muted">{t("userRoles.roleCount", { count: roles.length })}</span>
          </button>
          <Popover open={addOpen} onOpenChange={setAddOpen} anchorRef={addRef} role="dialog" label={t("userRoles.add")} initialFocus="first" className="role-add-panel">
            <SearchInput value={query} onChange={setQuery} placeholder={t("userRoles.search")} clearLabel={t("userRoles.clearSearch")} />
            <FilterTabs
              variant="chips"
              ariaLabel={t("userRoles.filter")}
              value={filter}
              onChange={setFilter}
              options={[
                { value: "all", label: t("userRoles.filterAll"), count: countOf("all") },
                { value: "standard", label: t("userRoles.filterStandard"), count: countOf("standard") },
                { value: "custom", label: t("userRoles.filterCustom"), count: countOf("custom") },
              ]}
            />
            {filtered.length === 0 ? <p className="muted role-add-empty">{t("userRoles.noMatch")}</p> : (
              <ul className="role-add-list">
                {filtered.map((role) => {
                  const allowed = allowedOf(role);
                  return (
                    <li key={role.id}>
                      <button type="button" className="role-add-item" disabled={!allowed} onClick={() => { add(role); setAddOpen(false); }}>
                        <span className="role-add-name">
                          <strong>{roleName(role, tNav)}</strong>
                          {describe(role) ? <small className="muted">{describe(role)}</small> : null}
                        </span>
                        {allowed ? (
                          <span className="role-row-count">{t("userRoles.countAndAccounts", { count: role.permissions.length, accounts: role.user_count })}</span>
                        ) : (
                          <span className="role-tile-note"><NavIcon name="lock" width={12} height={12} />{t("notOwned")}</span>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            <div className="role-add-foot">
              {rolesHref ? <Link href={rolesHref as Route} className="access-preview-link">{t("userRoles.manageAll")} ↗</Link> : <span />}
              <span className="muted">{t("userRoles.shown", { shown: filtered.length, total: unselected.length })}</span>
            </div>
          </Popover>
          <span className="role-count-note muted">{t("userRoles.selectedOf", { selected: value.length, total: roles.length })}</span>
        </>
      )}
      <span className="field-help">{t("userRoles.help")}</span>
    </div>
  );
}

/** Effektive Berechtigungen der gewählten Rollen (Vereinigungsmenge), nach Bereich gruppiert, je
 * Berechtigung mit den Rollen, aus denen sie stammt - dieselbe Darstellung wie «Ansehen als …»
 * (PermissionAreaCards). Reine Ableitung aus den geladenen Rollen, keine eigene API. */
export function EffectivePermissions({
  roles,
  roleIds,
  enabledFeatures,
}: {
  roles: RoleRead[];
  roleIds: string[];
  enabledFeatures: readonly string[];
}) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  // Bussen-System aus (1.15): Bussen-Rechte ausblenden (die Rollen behalten sie)
  const showsFines = useFinesEnabled();
  const groups = useMemo(() => {
    const sources = permissionSources(roles, roleIds, (role) => roleName(role, tNav));
    // Reichweite je Konto (wie core/permissions.py::assigned_only_permissions): «nur zugewiesene»,
    // wenn keine gewählte Rolle das Recht für alle gibt
    const assignedOnly = new Set<string>();
    for (const key of SCOPED_PERMISSIONS) {
      const holders = roles.filter((role) => roleIds.includes(role.id) && role.permissions.includes(key));
      if (holders.length > 0 && holders.every((role) => role.scopes?.[key] === "assigned")) assignedOnly.add(key);
    }
    const held = new Map<PermissionKey, { via: string[]; assignedOnly: boolean; off: boolean; feature: "none" | null }>();
    for (const permission of PERMISSIONS) {
      const via = sources.get(permission.key);
      if (!via) continue;
      const missingFeature = Boolean(permission.feature && !enabledFeatures.includes(permission.feature));
      held.set(permission.key, { via, assignedOnly: assignedOnly.has(permission.key), off: missingFeature, feature: missingFeature ? "none" : null });
    }
    return buildPermissionGroups(held, undefined, !showsFines);
  }, [roles, roleIds, enabledFeatures, tNav, showsFines]);

  return (
    <div className="field-stack">
      {groups.length === 0 ? <span className="muted">{t("effective.none")}</span> : <PermissionAreaCards groups={groups} showMissing={false} />}
    </div>
  );
}
