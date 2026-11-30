"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AccessLogModal } from "@/components/claude-access/access-log-modal";
import { AreaList, ClaudeSwitch, ConfigSummaryList, ConnectionStatusBadge, RestrictionHint } from "@/components/claude-access/shared";
import { CopyField } from "@/components/ui/copy-field";
import { DocsLink } from "@/components/ui/help-popover";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";
import {
  fetchClaudeTenantLog,
  fetchClaudeTenantUsers,
  revokeClaudeTenantConnection,
  saveClaudeTenantSettings,
  setClaudeTenantUserState,
} from "@/lib/claude-access/api";
import { expiryChoices } from "@/lib/claude-access/config";
import {
  CLAUDE_MAX_EXPIRY_DAYS,
  type ClaudeArea,
  type ClaudeTenantConnection,
  type ClaudeTenantSettings,
  type ClaudeTenantSettingsInput,
  type ClaudeTenantUser,
  type ClaudeUserState,
} from "@/lib/claude-access/types";
import { formatDateTime, formatInteger, formatTimestampDate } from "@/lib/utils/format";

type UserFilter = "all" | "can_connect" | "blocked" | "not_allowed";
type Effective = "can_connect" | "blocked" | "not_allowed";

const EFFECTIVE_VARIANT: Record<Effective, BadgeVariant> = { can_connect: "success", blocked: "danger", not_allowed: "neutral" };
const SEARCH_DEBOUNCE_MS = 300;

/** Zustand für Anzeige und Filter: Sperre schlägt immer (Plan Abschnitt 3), sonst `effective` vom Backend. */
export function effectiveUserState(user: Pick<ClaudeTenantUser, "state" | "effective">): Effective {
  if (user.state === "blocked") return "blocked";
  return user.effective ? "can_connect" : "not_allowed";
}

/** Name der Person einer Verbindung; `user` ist laut Backend null, wenn das Konto nicht mehr zum Verein gehört. */
function personName(connection: ClaudeTenantConnection): string {
  return connection.user?.display_name ?? "—";
}

function toInput(settings: ClaudeTenantSettings): ClaudeTenantSettingsInput {
  return {
    enabled: settings.enabled,
    areas: { ...settings.areas },
    allow_photo_originals: settings.allow_photo_originals,
    user_mode: settings.user_mode,
    max_expiry_days: settings.max_expiry_days,
    force_name_masking: settings.force_name_masking,
  };
}

/** Erweitert der Entwurf die Freigabe? (Einschalten, Bereich, Originale, Modus, längere Frist, Maskierung aus) */
export function widensAccess(before: ClaudeTenantSettingsInput, after: ClaudeTenantSettingsInput): boolean {
  if (!before.enabled && after.enabled) return true;
  if ((Object.keys(after.areas) as ClaudeArea[]).some((area) => after.areas[area] && !before.areas[area])) return true;
  if (after.allow_photo_originals && !before.allow_photo_originals) return true;
  if (after.user_mode === "all_allowed" && before.user_mode === "only_listed") return true;
  if (after.max_expiry_days > before.max_expiry_days) return true;
  return before.force_name_masking && !after.force_name_masking;
}

/**
 * Mandant-Einstellungen › Claude-Zugriff (Plan Abschnitt 6, Paket 7): Freigabe, Obergrenze je
 * Bereich, Regeln, Benutzermodus, Benutzer freischalten/sperren und die Verbindungen des Vereins
 * mit Widerruf. Einsicht nach Entscheid 4: Bereiche, Filter in Worten, Zeitpunkte und Anzahlen,
 * keine Objekt-IDs. Step-up verlangt das Backend beim Einschalten und Erweitern.
 */
export function TenantClaudeSettings({
  initialSettings,
  initialUsers,
  initialUsersTotal,
  initialConnections,
}: {
  initialSettings: ClaudeTenantSettings;
  /** erste Seite (höchstens 100); Suche fragt das Backend */
  initialUsers: ClaudeTenantUser[];
  initialUsersTotal?: number;
  initialConnections: ClaudeTenantConnection[];
}) {
  const t = useTranslations("claudeAccess.tenant");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [settings, setSettings] = useState(initialSettings);
  const [draft, setDraft] = useState<ClaudeTenantSettingsInput>(toInput(initialSettings));
  const [users, setUsers] = useState(initialUsers);
  const [usersTotal, setUsersTotal] = useState(initialUsersTotal ?? initialUsers.length);
  const [searchFailed, setSearchFailed] = useState(false);
  const [connections, setConnections] = useState(initialConnections);
  const [saving, setSaving] = useState(false);
  const [userBusy, setUserBusy] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [userQuery, setUserQuery] = useState("");
  const [userFilter, setUserFilter] = useState<UserFilter>("all");
  const [logFor, setLogFor] = useState<ClaudeTenantConnection | null>(null);

  const saved = toInput(settings);
  const dirty = JSON.stringify(saved) !== JSON.stringify(draft);

  function update(patch: Partial<ClaudeTenantSettingsInput>) {
    setDraft((current) => ({ ...current, ...patch }));
  }

  function setArea(area: ClaudeArea, on: boolean) {
    setDraft((current) => ({
      ...current,
      areas: { ...current.areas, [area]: on },
      // Originale hängen an Fotos
      allow_photo_originals: area === "photos" && !on ? false : current.allow_photo_originals,
    }));
  }

  async function save() {
    if (!saved.enabled && draft.enabled) {
      const ok = await confirm({ title: t("enableConfirm.title"), message: t("enableConfirm.message"), confirmLabel: t("enableConfirm.confirm") });
      if (!ok) return;
    }
    if (draft.areas.photos && !saved.areas.photos) {
      const ok = await confirm({ title: t("photosConfirm.title"), message: t("photosConfirm.message"), confirmLabel: t("photosConfirm.confirm") });
      if (!ok) return;
    }
    setSaving(true);
    try {
      // Einschalten verlangt die Bestätigung des Hinweistexts (eben per Rückfrage gegeben)
      const next = await saveClaudeTenantSettings(!saved.enabled && draft.enabled ? { ...draft, acknowledged: true } : draft);
      setSettings(next);
      setDraft(toInput(next));
      showToast(t("toasts.saved"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setSaving(false);
    }
  }

  async function changeUserState(user: ClaudeTenantUser, state: ClaudeUserState) {
    if (state === "blocked" && user.active_connection_count > 0) {
      const ok = await confirm({
        title: t("blockConfirm.title"),
        message: t("blockConfirm.message", { name: user.display_name, count: user.active_connection_count }),
        tone: "danger",
        confirmLabel: t("blockConfirm.confirm"),
      });
      if (!ok) return;
    }
    setUserBusy(user.id);
    try {
      const updated = await setClaudeTenantUserState(user.id, state);
      setUsers((current) => current.map((item) => (item.id === user.id ? { ...item, ...updated } : item)));
      showToast(t(`toasts.user.${state}`, { name: user.display_name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setUserBusy(null);
    }
  }

  async function revoke(connection: ClaudeTenantConnection) {
    const ok = await confirm({
      title: t("revokeConfirm.title"),
      message: t("revokeConfirm.message", { name: connection.name, person: personName(connection) }),
      tone: "danger",
      confirmLabel: t("revokeConfirm.confirm"),
    });
    if (!ok) return;
    setRevoking(connection.id);
    try {
      const updated = await revokeClaudeTenantConnection(connection.id);
      setConnections((current) => current.map((item) => (item.id === connection.id ? { ...item, ...updated } : item)));
      setUsers((current) =>
        current.map((item) => (item.id === connection.user?.id ? { ...item, active_connection_count: Math.max(0, item.active_connection_count - 1) } : item)),
      );
      showToast(t("toasts.revoked", { name: connection.name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setRevoking(null);
    }
  }

  const effectiveMode = settings.user_mode;

  // Suche über das Backend (Liste ist auf 100 Einträge begrenzt); erster Stand kommt vom Server
  const firstSearch = useRef(true);
  useEffect(() => {
    if (firstSearch.current) {
      firstSearch.current = false;
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchClaudeTenantUsers(userQuery.trim())
        .then((page) => {
          if (cancelled) return;
          setUsers(page?.items ?? []);
          setUsersTotal(page?.total ?? 0);
          setSearchFailed(false);
        })
        .catch(() => {
          if (!cancelled) setSearchFailed(true);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [userQuery]);

  const userCounts = useMemo(() => {
    const counts: Record<UserFilter, number> = { all: users.length, can_connect: 0, blocked: 0, not_allowed: 0 };
    for (const user of users) counts[effectiveUserState(user)] += 1;
    return counts;
  }, [users]);

  const partialUsers = usersTotal > users.length;
  const visibleUsers = userFilter === "all" ? users : users.filter((user) => effectiveUserState(user) === userFilter);

  if (!settings.feature_booked) {
    return <StatusBanner tone="neutral" message={t("featureMissing")} />;
  }

  // Feste Stufen plus der gespeicherte Wert (das Backend erlaubt 1..365)
  const expiryOptions = Array.from(new Set([...expiryChoices(CLAUDE_MAX_EXPIRY_DAYS), draft.max_expiry_days])).sort((a, b) => a - b);
  const activeConnections = connections.filter((connection) => connection.status === "active" || connection.status === "pending");

  return (
    <div className="section-stack claude-tenant">
      {!settings.platform_enabled ? <StatusBanner tone="warning" message={t("platformDisabled")} /> : null}

      <form
        className="section-card claude-tenant-form"
        aria-labelledby="claude-tenant-access-title"
        onSubmit={(event) => {
          event.preventDefault();
          if (dirty && !saving) void save();
        }}
      >
        <h2 id="claude-tenant-access-title" className="claude-tenant-title">{t("access.title")}</h2>
        <p className="muted">
          <DocsLink page="claudeZugriff">{t("docsLink")}</DocsLink>
        </p>
        <ClaudeSwitch checked={draft.enabled} onChange={(enabled) => update({ enabled })} label={t("access.enable")} help={t("access.enableHelp")} />
        {settings.enabled && settings.connector_url ? (
          <div className="field-stack">
            <span className="field-label">{t("access.connectorUrl")}</span>
            <CopyField label={t("access.connectorUrl")} value={settings.connector_url} />
            <span className="field-help">
              {t("access.limits", {
                perMinute: formatInteger(settings.limits.calls_per_minute, locale),
                perDay: formatInteger(settings.limits.calls_per_day, locale),
                images: formatInteger(settings.limits.images_per_day, locale),
                originals: formatInteger(settings.limits.originals_per_day, locale),
              })}
            </span>
          </div>
        ) : null}

        <fieldset className="claude-tenant-fieldset">
          <legend className="field-label">{t("areas.title")}</legend>
          <p className="field-help">{t("areas.help")}</p>
          <div className="claude-area-choices">
            {settings.available_areas.map((area) => (
              <label key={area} className="field-radio-option claude-area-choice">
                <input type="checkbox" checked={Boolean(draft.areas[area])} onChange={(event) => setArea(area, event.target.checked)} />
                <span className="claude-area-choice-text">
                  <strong>{tAccess(`areas.${area}`)}</strong>
                  <span className="field-help">{tAccess(`areaDescriptions.${area}`)}</span>
                </span>
              </label>
            ))}
          </div>
          {draft.areas.photos ? <StatusBanner tone="warning" message={t("areas.photosHint")} /> : null}
          {draft.areas.submissions ? <StatusBanner tone="warning" message={t("areas.submissionsHint")} /> : null}
          {settings.available_areas.includes("photos") ? (
            <ClaudeSwitch
              checked={draft.allow_photo_originals}
              disabled={!draft.areas.photos}
              onChange={(allow_photo_originals) => update({ allow_photo_originals })}
              label={t("areas.originals")}
              help={t("areas.originalsHelp")}
            />
          ) : null}
        </fieldset>

        <fieldset className="claude-tenant-fieldset">
          <legend className="field-label">{t("rules.title")}</legend>
          <label className="field-stack claude-tenant-expiry">
            <span className="field-label">{t("rules.maxExpiry")}</span>
            <Select value={String(draft.max_expiry_days)} onChange={(event) => update({ max_expiry_days: Number(event.target.value) })}>
              {expiryOptions.map((days) => (
                <option key={days} value={String(days)}>
                  {t("rules.days", { count: days })}
                </option>
              ))}
            </Select>
            <span className="field-help">{t("rules.maxExpiryHelp")}</span>
          </label>
          <ClaudeSwitch
            checked={draft.force_name_masking}
            onChange={(force_name_masking) => update({ force_name_masking })}
            label={t("rules.forceMasking")}
            help={t("rules.forceMaskingHelp")}
            note={tAccess("maskingLimits")}
          />
        </fieldset>

        <fieldset className="claude-tenant-fieldset">
          <legend className="field-label">{t("mode.title")}</legend>
          {(["only_listed", "all_allowed"] as const).map((mode) => (
            <label key={mode} className="field-radio-option">
              <input type="radio" name="claude-user-mode" value={mode} checked={draft.user_mode === mode} onChange={() => update({ user_mode: mode })} />
              <span className="claude-area-choice-text">
                <strong>{t(`mode.${mode}`)}</strong>
                <span className="field-help">{t(`mode.${mode}Help`)}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {dirty && widensAccess(saved, draft) ? <p className="field-help">{t("stepUpHint")}</p> : null}
        <div className="modal-actions claude-tenant-actions">
          {dirty ? (
            <button type="button" className="button-ghost" onClick={() => setDraft(saved)} disabled={saving}>
              {t("actions.reset")}
            </button>
          ) : null}
          <button type="submit" className="button-primary" disabled={!dirty || saving}>
            {t("actions.save")}
          </button>
        </div>
      </form>

      <section className="section-card" aria-label={t("users.title")}>
        <DataToolbar title={t("users.title")} description={t(`users.description.${effectiveMode}`)} />
        <div className="list-filter-row">
          <FilterTabs<UserFilter>
            options={(["all", "can_connect", "blocked", "not_allowed"] as const).map((value) => ({ value, label: t(`users.filter.${value}`), count: userCounts[value] }))}
            value={userFilter}
            onChange={setUserFilter}
          />
          <SearchInput value={userQuery} onChange={setUserQuery} placeholder={t("users.search")} clearLabel={t("users.clearSearch")} />
        </div>
        <DataTable
          columns={[
            { key: "name", label: t("users.columns.name") },
            { key: "effective", label: t("users.columns.effective") },
            { key: "connections", label: t("users.columns.connections") },
            { key: "state", label: t("users.columns.state") },
          ]}
          emptyMessage={users.length === 0 ? t("users.empty") : t("users.emptyFilter")}
        >
          {visibleUsers.map((user) => {
            const effective = effectiveUserState(user);
            return (
              <tr key={user.id}>
                <td>
                  <span className="claude-user-name">{user.display_name}</span>
                  {user.email ? <span className="muted claude-user-email">{user.email}</span> : null}
                </td>
                <td>
                  <Badge variant={EFFECTIVE_VARIANT[effective]} dot>{t(`users.effective.${effective}`)}</Badge>
                </td>
                <td>{user.active_connection_count}</td>
                <td>
                  <Select
                    aria-label={t("users.stateLabel", { name: user.display_name })}
                    value={user.state}
                    disabled={userBusy === user.id}
                    onChange={(event) => void changeUserState(user, event.target.value as ClaudeUserState)}
                  >
                    <option value="default">{t(`users.state.default.${effectiveMode}`)}</option>
                    <option value="allowed">{t("users.state.allowed")}</option>
                    <option value="blocked">{t("users.state.blocked")}</option>
                  </Select>
                </td>
              </tr>
            );
          })}
        </DataTable>
        {searchFailed ? <StatusBanner tone="error" message={t("users.searchFailed")} /> : null}
        {partialUsers ? <p className="field-help">{t("users.partial", { shown: users.length, total: usersTotal })}</p> : null}
      </section>

      <section className="section-card" aria-label={t("connections.title")}>
        <DataToolbar title={t("connections.title")} description={t("connections.description", { count: activeConnections.length })} />
        <DataTable
          columns={[
            { key: "person", label: t("connections.columns.person") },
            { key: "name", label: t("connections.columns.name") },
            { key: "scope", label: t("connections.columns.scope") },
            { key: "expires", label: t("connections.columns.expires") },
            { key: "lastUsed", label: t("connections.columns.lastUsed") },
            { key: "status", label: t("connections.columns.status") },
            { key: "actions", label: t("connections.columns.actions") },
          ]}
          emptyMessage={t("connections.empty")}
        >
          {connections.map((connection) => {
            const open = connection.status === "active" || connection.status === "pending";
            return (
              <tr key={connection.id}>
                <td>{personName(connection)}</td>
                <td>{connection.name}</td>
                <td>
                  <AreaList areas={connection.summary.areas} />
                  <details className="claude-connection-details">
                    <summary>{t("connections.showFilters")}</summary>
                    <ConfigSummaryList summary={connection.summary} compact />
                  </details>
                </td>
                <td>{connection.expires_at ? formatTimestampDate(connection.expires_at) : "—"}</td>
                <td>{connection.last_used_at ? formatDateTime(connection.last_used_at, locale) : t("connections.neverUsed")}</td>
                <td>
                  <ConnectionStatusBadge status={connection.effective_status} />
                  {open ? <RestrictionHint reasons={connection.restriction_reasons} audience="tenant" /> : null}
                </td>
                <td>
                  <div className="table-actions">
                    <button type="button" className="button-secondary" onClick={() => setLogFor(connection)}>
                      {t("connections.log")}
                    </button>
                    {open ? (
                      <button type="button" className="button-danger" disabled={revoking === connection.id} onClick={() => void revoke(connection)}>
                        {t("connections.revoke")}
                      </button>
                    ) : null}
                  </div>
                </td>
              </tr>
            );
          })}
        </DataTable>
      </section>

      {logFor ? (
        <AccessLogModal
          open
          connectionName={t("connections.logTitle", { name: logFor.name, person: personName(logFor) })}
          load={(before) => fetchClaudeTenantLog(logFor.id, before)}
          onClose={() => setLogFor(null)}
        />
      ) : null}
    </div>
  );
}
