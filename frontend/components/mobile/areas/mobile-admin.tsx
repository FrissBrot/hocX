"use client";

import { usePathname, useRouter } from "next/navigation";
import type { Route } from "next";
import { ReactNode, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useMobileSession, useOpenMore } from "@/components/mobile/mobile-shell";
import {
  MobileActionSheet,
  MobileAvatar,
  MobileEmpty,
  MobileFab,
  MobileListRow,
  MobileSegmented,
  MobileSubHeader,
  MobileSwitch,
} from "@/components/mobile/mobile-ui";
import { dateParts, todayIso } from "@/components/mobile/mobile-utils";
import { LockedField } from "@/components/ui/locked-field";
import { HitobitoManagedNotice, hitobitoManaged, isHitobitoManaged, type HitobitoManagedField } from "@/components/participants/hitobito-managed-notice";
import { MfaAdminModal } from "@/components/security/mfa-admin-modal";
import { EffectivePermissions, RoleChecklist } from "@/components/users/role-fields";
import { defaultRoleIds, emptyUserForm, isUserFormValid, primarySystemRole, userFormToPayload, UserFormState } from "@/components/users/user-form-shared";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatCycleName, getCycleYear } from "@/lib/utils/cycle";
import { can, featureAccess, rolesLabel } from "@/lib/permissions";
import type { CycleConfigSummary, RoleRead, ShareLink, UserSummary } from "@/types/api";
import { Select } from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { CyclePresetPicker, cyclePresetValue, type CyclePresetValue } from "@/components/cycles/cycle-preset-picker";
import { sortCycleConfigs } from "@/components/cycles/cycle-config-manager";

// ── Zyklen ──────────────────────────────────────────────────────────────

export function MobileCycles({ initialConfigs }: { initialConfigs: CycleConfigSummary[] }) {
  const t = useTranslations("cycles");
  const tMobile = useTranslations("mobile");
  const openMore = useOpenMore();
  const [configs, setConfigs] = useState(() => sortCycleConfigs(initialConfigs));
  const [editing, setEditing] = useState<CycleConfigSummary | "new" | null>(null);
  const today = todayIso();

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader title={t("pageTitle")} subtitle={t("pageDescription")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      {configs.length > 0 ? (
        <div className="mobile-section">
          <div className="mobile-card mobile-list-card">
            {configs.map((config) => {
              const year = getCycleYear(today, config.reset_month, config.reset_day);
              return (
                <MobileListRow
                  key={config.id}
                  onClick={() => setEditing(config)}
                  label={
                    <span className="mobile-row-stack">
                      <span className="mobile-row-title">
                        {config.name} {config.is_primary ? <Badge variant="info">{t("primary.badge")}</Badge> : null}
                      </span>
                      <span className="mobile-row-meta">
                        {t("resetLabel", { date: `${config.reset_day}.${config.reset_month}.` })} · {t("currentLabel")} {formatCycleName(config.name_pattern, year)}
                      </span>
                    </span>
                  }
                />
              );
            })}
          </div>
        </div>
      ) : (
        <MobileEmpty title={t("noCycles")} />
      )}
      <MobileFab label={tMobile("cycles.fab")} onClick={() => setEditing("new")} />
      {editing ? (
        <CycleSheet
          config={editing === "new" ? null : editing}
          cycleCount={configs.length}
          onClose={() => setEditing(null)}
          onSaved={(saved, created) => {
            setConfigs((list) => {
              const others = saved.is_primary ? list.map((item) => ({ ...item, is_primary: false })) : list;
              return sortCycleConfigs(created ? [...others, saved] : others.map((item) => (item.id === saved.id ? saved : item)));
            });
            setEditing(null);
          }}
          onDeleted={(id) => {
            setConfigs((list) => list.filter((item) => item.id !== id));
            setEditing(null);
          }}
        />
      ) : null}
    </div>
  );
}

function CycleSheet({
  config,
  cycleCount,
  onClose,
  onSaved,
  onDeleted,
}: {
  config: CycleConfigSummary | null;
  cycleCount: number;
  onClose: () => void;
  onSaved: (config: CycleConfigSummary, created: boolean) => void;
  onDeleted: (id: string) => void;
}) {
  const t = useTranslations("cycles");
  const tMobile = useTranslations("mobile");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [preset, setPreset] = useState<CyclePresetValue | null>(() => (config ? null : cyclePresetValue("calendar", t)));
  const [name, setName] = useState(config?.name ?? preset?.name ?? "");
  const [month, setMonth] = useState(config?.reset_month ?? preset?.resetMonth ?? 12);
  const [day, setDay] = useState(config?.reset_day ?? preset?.resetDay ?? 31);
  const [pattern, setPattern] = useState(config?.name_pattern ?? preset?.namePattern ?? "");
  const [makePrimary, setMakePrimary] = useState(false);
  const [saving, setSaving] = useState(false);
  const blockDelete = Boolean(config?.is_primary) && cycleCount > 1;

  function choosePreset(next: CyclePresetValue) {
    // Vorlage füllt Name, Stichtag und Namensmuster; danach frei anpassbar
    setPreset(next);
    setName(next.name);
    setMonth(next.resetMonth);
    setDay(next.resetDay);
    setPattern(next.namePattern);
  }

  async function makeThisPrimary() {
    if (!config) return;
    try {
      onSaved(await browserApiFetch<CycleConfigSummary>(`/api/cycle-configs/${config.id}/primary`, { method: "POST" }), false);
      showToast(t("primary.changed", { name: config.name }), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    }
  }
  const preview = formatCycleName(pattern || null, getCycleYear(todayIso(), month, day));
  const months = useMemo(
    () => Array.from({ length: 12 }, (_, index) => new Intl.DateTimeFormat(locale, { month: "long" }).format(new Date(2026, index, 1))),
    [locale]
  );

  async function save() {
    if (!name.trim() || saving) return;
    setSaving(true);
    const body = JSON.stringify({
      name: name.trim(), reset_month: month, reset_day: day, name_pattern: pattern.trim() || null,
      ...(!config && makePrimary ? { is_primary: true } : {}),
    });
    try {
      const saved = config
        ? await browserApiFetch<CycleConfigSummary>(`/api/cycle-configs/${config.id}`, { method: "PUT", body })
        : await browserApiFetch<CycleConfigSummary>("/api/cycle-configs", { method: "POST", body });
      onSaved(saved, !config);
    } catch (error) {
      showToast(error instanceof Error ? error.message : config ? t("saveFailed") : t("createFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (blockDelete) {
      showToast(t("primary.deleteBlocked"), "error");
      return;
    }
    if (!config || !(await confirm({ message: t("deleteConfirm"), tone: "danger", confirmLabel: tMobile("common.delete") }))) return;
    try {
      await browserApiFetch(`/api/cycle-configs/${config.id}`, { method: "DELETE" });
      onDeleted(config.id);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("deleteFailedGeneric"), "error");
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={config ? t("editCycleEyebrow") : t("newCycleEyebrow")}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {config ? (
            <button type="button" className="button-danger" onClick={() => void remove()}>
              {tMobile("common.delete")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {tMobile("common.cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={!name.trim() || saving} onClick={() => void save()}>
            {config ? tMobile("common.save") : t("createCycle")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        {preset ? <CyclePresetPicker value={{ ...preset, name, namePattern: pattern, resetMonth: month, resetDay: day }} onChange={choosePreset} showResetFields={false} /> : null}
        {config && !config.is_primary && cycleCount > 1 ? (
          <button type="button" className="button-secondary" onClick={() => void makeThisPrimary()}>
            {t("primary.makePrimary")}
          </button>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input value={name} onChange={(event) => setName(event.target.value)} placeholder={t("namePlaceholder")} />
          <span className="field-help">{t("nameHelp")}</span>
        </label>
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("resetMonthLabel")}</span>
            <Select value={month} onChange={(event) => setMonth(Number(event.target.value))}>
              {months.map((label, index) => (
                <option key={label} value={index + 1}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("resetDayLabel")}</span>
            <input type="number" inputMode="numeric" min={1} max={31} value={day} onChange={(event) => setDay(Math.min(31, Math.max(1, Number(event.target.value) || 1)))} />
          </label>
        </div>
        <span className="field-help">{t("resetHelp")}</span>
        <label className="field-stack">
          <span className="field-label">{t("patternLabel")}</span>
          <input value={pattern} onChange={(event) => setPattern(event.target.value)} placeholder={t("patternPlaceholder")} />
          <span className="field-help">
            [cy] {t("patternHelpCy")} [cy_end] {t("patternHelpCyEnd")} {t("patternHelpPreviewLabel")} <strong>{preview}</strong>
          </span>
        </label>
        {!config ? (
          cycleCount > 0 ? (
            <label className="checkbox-row">
              <input type="checkbox" checked={makePrimary} onChange={(event) => setMakePrimary(event.target.checked)} />
              <span>{t("primary.createOption")}</span>
            </label>
          ) : (
            <p className="field-help">{t("primary.firstIsPrimary")}</p>
          )
        ) : null}
        <p className="mobile-desktop-hint-text">{blockDelete ? t("primary.deleteBlocked") : tMobile("cycles.deleteHint")}</p>
      </div>
    </Modal>
  );
}

// ── Benutzer ────────────────────────────────────────────────────────────

type RoleAccess = {
  roles: RoleRead[];
  actorPermissions: string[];
  enabledFeatures: string[];
};

export function MobileUsers({ initialUsers, roles, actorPermissions, enabledFeatures }: { initialUsers: UserSummary[] } & RoleAccess) {
  const t = useTranslations("users");
  const tNav = useTranslations("nav");
  const tMobile = useTranslations("mobile");
  const openMore = useOpenMore();
  const [users, setUsers] = useState(initialUsers);
  const [tab, setTab] = useState<"active" | "nologin">("active");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<UserSummary | "new" | null>(null);
  const [mfaFor, setMfaFor] = useState<UserSummary | null>(null);
  const active = users.filter((user) => user.login_enabled);
  const withoutLogin = users.filter((user) => !user.login_enabled);
  const needle = search.trim().toLowerCase();
  const visible = (tab === "active" ? active : withoutLogin).filter(
    (user) => !needle || `${user.display_name} ${user.email} ${rolesLabel(user.roles, tNav)}`.toLowerCase().includes(needle)
  );

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader title={t("pageTitle")} subtitle={t("ownAccessOnlyHint")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        <MobileSegmented<"active" | "nologin">
          ariaLabel={t("pageTitle")}
          value={tab}
          onChange={setTab}
          options={[
            { value: "active", label: t("tabs.active", { count: active.length }) },
            { value: "nologin", label: t("tabs.participants", { count: withoutLogin.length }) },
          ]}
        />
        <SearchInput value={search} onChange={setSearch} placeholder={tab === "active" ? t("searchUsers") : t("searchParticipants")} />
      </div>
      {visible.length > 0 ? (
        <div className="mobile-section">
          <div className="mobile-card mobile-list-card">
            {visible.map((user) => (
              <MobileListRow
                key={user.id}
                onClick={() => setEditing(user)}
                leading={<MobileAvatar name={user.display_name} size="md" />}
                label={
                  <span className="mobile-row-stack">
                    <span className="mobile-row-title">{user.display_name}</span>
                    <span className="mobile-row-meta">{user.email}</span>
                  </span>
                }
                trailing={
                  user.login_enabled ? (
                    <span className={`mobile-role-pill mobile-role-pill-${primarySystemRole(user.roles)}`}>{rolesLabel(user.roles, tNav)}</span>
                  ) : (
                    <span className="mobile-text-link">{t("enableLogin")}</span>
                  )
                }
              />
            ))}
          </div>
        </div>
      ) : (
        <MobileEmpty title={t("emptyState.title")} hint={t("emptyState.description")} />
      )}
      <MobileFab label={tMobile("users.fab")} onClick={() => setEditing("new")} />

      {editing ? (
        <UserSheet
          user={editing === "new" ? null : editing}
          roles={roles}
          actorPermissions={actorPermissions}
          enabledFeatures={enabledFeatures}
          onClose={() => setEditing(null)}
          onMfa={(user) => {
            setEditing(null);
            setMfaFor(user);
          }}
          onSaved={(saved, created) => {
            setUsers((list) => (created ? [saved, ...list] : list.map((item) => (item.id === saved.id ? saved : item))));
            setEditing(null);
          }}
        />
      ) : null}
      <MfaAdminModal
        open={!!mfaFor}
        onClose={() => setMfaFor(null)}
        title={mfaFor ? t("mfaTitle", { name: mfaFor.display_name }) : t("mfaTitleFallback")}
        loadPath={mfaFor ? `/api/users/${mfaFor.id}/mfa` : null}
        deletePathBase={mfaFor ? `/api/users/${mfaFor.id}/mfa/factors` : null}
      />
    </div>
  );
}

function UserSheet({
  user,
  roles,
  actorPermissions,
  enabledFeatures,
  onClose,
  onSaved,
  onMfa,
}: RoleAccess & {
  user: UserSummary | null;
  onClose: () => void;
  onSaved: (user: UserSummary, created: boolean) => void;
  onMfa: (user: UserSummary) => void;
}) {
  const t = useTranslations("users");
  const tMobile = useTranslations("mobile");
  const confirm = useConfirm();
  const showToast = useToast();
  const session = useMobileSession();
  const [form, setForm] = useState<UserFormState>(() =>
    user
      ? {
          id: user.id,
          first_name: user.first_name ?? "",
          last_name: user.last_name ?? "",
          display_name: user.display_name,
          email: user.email ?? "",
          password: "",
          preferred_language: user.preferred_language,
          is_active: user.is_active,
          login_enabled: user.login_enabled,

          tenant_id: user.tenant_id,
          role_ids: user.roles.map((role) => role.id),
          system_role: "reader",
        }
      : emptyUserForm("", defaultRoleIds(roles))
  );
  const [saving, setSaving] = useState(false);
  const update = (patch: Partial<UserFormState>) => setForm((current) => ({ ...current, ...patch }));
  const isSelf = !!user && user.id === session?.user?.id;
  const tSecurity = useTranslations("security");
  const [inviting, setInviting] = useState(false);
  // Datenhoheit hitobito (1.12): übernommene Felder nur lesend
  // Gesperrte Felder (1.13.1) als LockedField: nicht antippbar/fokussierbar, Sperrgrund als Beschreibung
  const lockedBy = (field: HitobitoManagedField) => isHitobitoManaged(user, field);
  const MANAGED_REASON = "mobile-admin-hitobito-managed";

  // Einladung per E-Mail auch auf dem Handy (Standardweg statt Passwort, Bereichs-Audit 05).
  async function invite() {
    if (!user || inviting) return;
    setInviting(true);
    try {
      await browserApiFetch(`/api/participants/${user.id}/invite`, { method: "POST" });
      showToast(t("toasts.inviteSent", { email: user.email ?? "" }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.inviteFailed")), "error");
    } finally {
      setInviting(false);
    }
  }

  async function save() {
    if (!isUserFormValid(form) || saving) return;
    setSaving(true);
    try {
      const body = JSON.stringify(userFormToPayload(form));
      const saved = user
        ? await browserApiFetch<UserSummary>(`/api/users/${user.id}`, { method: "PATCH", body })
        : await browserApiFetch<UserSummary>("/api/users", { method: "POST", body });
      showToast(user ? t("toasts.userSaved") : t("toasts.userCreated"), "success");
      onSaved(saved, !user);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.userSaveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  // Nur den Login entziehen, nicht die Person löschen (wie user-management.tsx, Bereichs-Audit 05).
  async function revokeLogin() {
    if (!user || !(await confirm({
      title: t("revokeLogin.confirmTitle", { name: user.display_name }),
      message: t("revokeLogin.confirmMessage", { name: user.display_name }),
      tone: "danger",
      confirmLabel: t("revokeLogin.action"),
    }))) return;
    try {
      const saved = await browserApiFetch<UserSummary>(`/api/users/${user.id}`, { method: "PATCH", body: JSON.stringify({ login_enabled: false }) });
      showToast(t("revokeLogin.done", { name: user.display_name }), "success");
      onSaved(saved, false);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("revokeLogin.failed")), "error");
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={user ? user.display_name : t("createUserTitle")}
      description={t("userModalDescription")}
      onClose={onClose}
      className="mobile-sheet mobile-sheet-tall"
      headerActions={
        user ? (
          <button type="button" className="button-secondary" onClick={() => onMfa(user)}>
            {t("mfaButton")}
          </button>
        ) : null
      }
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {user && !isSelf && user.login_enabled ? (
            <button type="button" className="button-danger" onClick={() => void revokeLogin()}>
              {t("revokeLogin.action")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={!isUserFormValid(form) || saving} onClick={() => void save()}>
            {t("save")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        {user && hitobitoManaged(user) ? <HitobitoManagedNotice person={user} id="mobile-admin-hitobito-managed" /> : null}
        <div className="two-col">
          {lockedBy("first_name") ? (
            <LockedField label={t("firstName")} value={form.first_name} reasonId={MANAGED_REASON} />
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("firstName")}</span>
              <input value={form.first_name} onChange={(event) => update({ first_name: event.target.value })} />
            </label>
          )}
          {lockedBy("last_name") ? (
            <LockedField label={t("lastName")} value={form.last_name} reasonId={MANAGED_REASON} />
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("lastName")}</span>
              <input value={form.last_name} onChange={(event) => update({ last_name: event.target.value })} />
            </label>
          )}
        </div>
        {lockedBy("display_name") ? (
          <LockedField label={t("displayName")} value={form.display_name} reasonId={MANAGED_REASON} />
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("displayName")}</span>
            <input value={form.display_name} onChange={(event) => update({ display_name: event.target.value })} />
          </label>
        )}
        {lockedBy("email") ? (
          <LockedField label={t("email")} value={form.email} reasonId={MANAGED_REASON} />
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("email")}</span>
            <input type="email" inputMode="email" value={form.email} onChange={(event) => update({ email: event.target.value })} />
          </label>
        )}
        <RoleChecklist roles={roles} value={form.role_ids} actorPermissions={actorPermissions} onChange={(roleIds) => update({ role_ids: roleIds })} />
        <EffectivePermissions roles={roles} roleIds={form.role_ids} enabledFeatures={enabledFeatures} />
        <label className="field-stack">
          <span className="field-label">{user ? t("newPassword") : t("password")}</span>
          <input type="password" autoComplete="new-password" value={form.password} onChange={(event) => update({ password: event.target.value })} />
          <span className="field-help">{user ? t("passwordHelpEdit") : t("passwordHelpCreate")}</span>
        </label>
        <div className="mobile-card mobile-group-card">
          <button type="button" className="mobile-list-row" aria-pressed={form.is_active} onClick={() => update({ is_active: !form.is_active })}>
            <span className="mobile-list-row-label">{t("active")}</span>
            <MobileSwitch checked={form.is_active} />
          </button>
          <button type="button" className="mobile-list-row" aria-pressed={form.login_enabled} onClick={() => update({ login_enabled: !form.login_enabled })}>
            <span className="mobile-list-row-label">{t("enableLogin")}</span>
            <MobileSwitch checked={form.login_enabled} />
          </button>
        </div>
        {user && !user.login_enabled && user.is_active && user.email ? (
          <div className="field-stack">
            <button type="button" className="button-secondary mobile-button-block" disabled={inviting} onClick={() => void invite()}>
              {t("loginMode.invite")}
            </button>
            <span className="field-help">{t("loginMode.inviteHelp")}</span>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

export function MobileSharedLinks({ initialLinks }: { initialLinks: ShareLink[] }) {
  const t = useTranslations("sharedLinks");
  const tMobile = useTranslations("mobile");
  const locale = useLocale();
  const openMore = useOpenMore();
  const confirm = useConfirm();
  const showToast = useToast();
  const [links, setLinks] = useState(initialLinks);
  const [filter, setFilter] = useState<"active" | "all">("active");
  const [actionsFor, setActionsFor] = useState<ShareLink | null>(null);
  const visible = links.filter((link) => filter === "all" || link.status === "active");

  async function copy(link: ShareLink) {
    try {
      await navigator.clipboard.writeText(link.url);
      showToast(t("toasts.copied"), "success");
    } catch {
      showToast(t("toasts.copyFailed"), "error");
    }
  }

  async function revoke(link: ShareLink) {
    if (!(await confirm({ message: t("revokeConfirm", { name: link.name }), tone: "danger", confirmLabel: t("revokeConfirmLabel") }))) return;
    try {
      await browserApiFetch(`/api/share-links/${link.id}`, { method: "DELETE" });
      setLinks((list) => list.map((item) => (item.id === link.id ? { ...item, status: "revoked", revoked_at: new Date().toISOString() } : item)));
      showToast(t("toasts.revoked"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toasts.revokeFailed"), "error");
    }
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader title={t("page.title")} subtitle={t("page.description")} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        <MobileSegmented<"active" | "all">
          ariaLabel={t("page.title")}
          value={filter}
          onChange={setFilter}
          options={[
            { value: "active", label: t("filterActive") },
            { value: "all", label: t("filterAll") },
          ]}
        />
      </div>
      {visible.length > 0 ? (
        <div className="mobile-section">
          <div className="mobile-card mobile-list-card">
            {visible.map((link) => (
              <MobileListRow
                key={link.id}
                onClick={() => setActionsFor(link)}
                chevron={false}
                leading={<MobileIcon name={link.album_name ? "people" : "document"} className="mobile-list-row-navicon" />}
                label={
                  <span className="mobile-row-stack">
                    <span className="mobile-row-title">{link.album_name ? t("table.albumScope", { name: link.album_name }) : link.name}</span>
                    <span className="mobile-row-meta">
                      {[
                        t("table.fileScope", { count: link.file_count }),
                        link.expires_at ? dateParts.dayMonth(link.expires_at.slice(0, 10), locale) : t("table.noExpiry"),
                        link.created_by_name,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </span>
                }
                trailing={link.status !== "active" ? <span className="mobile-status-pill">{t(`status.${link.status}`)}</span> : <MobileIcon name="more" />}
              />
            ))}
          </div>
        </div>
      ) : (
        <MobileEmpty title={links.length ? t("table.empty") : t("emptyTitle")} hint={links.length ? undefined : t("emptyDescription")} />
      )}
      {actionsFor ? (
        <MobileActionSheet
          title={actionsFor.album_name ? t("table.albumScope", { name: actionsFor.album_name }) : actionsFor.name}
          onClose={() => setActionsFor(null)}
          actions={[
            { label: t("table.copyLink"), onClick: () => void copy(actionsFor), disabled: actionsFor.status !== "active" },
            { label: t("table.revoke"), onClick: () => void revoke(actionsFor), danger: true, disabled: actionsFor.status !== "active" },
          ]}
        />
      ) : null}
    </div>
  );
}

// ── Mandant-Einstellungen ───────────────────────────────────────────────

const TENANT_TABS = [
  { href: "/tenant-settings", key: "general" },
  // 1.12: Termine (Spezialfelder) und Finanzen (Währung) als eigene Seiten
  { href: "/tenant-settings/events", key: "events" },
  // 1.17: Personen (Funktions-Liste)
  { href: "/tenant-settings/people", key: "people" },
  { href: "/tenant-settings/finance", key: "finance" },
  { href: "/tenant-settings/domains", key: "domains" },
  { href: "/tenant-settings/abo", key: "subscription" },
  { href: "/tenant-settings/verification", key: "verification" },
  { href: "/tenant-settings/privacy", key: "privacy" },
  { href: "/tenant-settings/links", key: "links" },
  { href: "/tenant-settings/claude", key: "claude" },
  { href: "/tenant-settings/activity", key: "activity" },
  { href: "/tenant-settings/search", key: "search" },
  { href: "/tenant-settings/external-sources", key: "externalSources" },
] as const;

/** Rahmen der Mandanten-Seiten: Kopf mit "‹ Mehr" und Segment statt Pill-Tabs. Inhalt sind
 * die bestehenden Formulare - schlank genug fuers Handy, Dialoge erscheinen als Sheets. */
export function MobileTenantSettings({ title, children }: { title: string; children: ReactNode }) {
  const tNav = useTranslations("nav");
  const tMobile = useTranslations("mobile");
  const router = useRouter();
  const pathname = usePathname();
  const openMore = useOpenMore();
  const session = useMobileSession();
  // Finanzen nur mit Feature finance (wie buildSettingsNav); die Seiten prüfen selbst
  const tabs = TENANT_TABS.filter((tab) => tab.key !== "finance" || (can(session, "settings.manage") && featureAccess(session, "finance") !== "none"));
  const active = tabs.find((tab) => tab.href === pathname)?.key ?? "general";
  const labels = { general: tNav("general"), events: tNav("eventSettings"), people: tNav("peopleSettings"), finance: tNav("financeSettings"), domains: tNav("domains"), subscription: tNav("subscriptionAndUsage"), verification: tNav("documentVerification"), privacy: tNav("privacy"), links: tNav("publicLinks"), claude: tNav("claudeAccess"), activity: tNav("activity"), search: tNav("searchSynonyms"), externalSources: tNav("externalSources") };
  return (
    <div className={`mobile-page${active === "domains" ? " mobile-page-list" : ""}`}>
      <MobileSubHeader title={title} backLabel={tMobile("tabs.more")} onBack={openMore} />
      <div className="mobile-section">
        {/* Neun Bereiche passen nicht als Segment in 390 px: Auswahlliste statt Segment */}
        <Select aria-label={title} value={active} onChange={(event) => router.push(tabs.find((tab) => tab.key === event.target.value)!.href as Route)}>
          {tabs.map((tab) => <option key={tab.key} value={tab.key}>{labels[tab.key]}</option>)}
        </Select>
      </div>
      {children}
    </div>
  );
}
