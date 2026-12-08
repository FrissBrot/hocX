"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AccessLogModal } from "@/components/claude-access/access-log-modal";
import { AreaList, ConfigSummaryList, ConnectionStatusBadge, RestrictionHint } from "@/components/claude-access/shared";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";
import { fetchClaudeTenantLog, fetchClaudeTenantUsers, revokeClaudeTenantConnection, setClaudeTenantUserState } from "@/lib/claude-access/api";
import type { ClaudeTenantConnection, ClaudeTenantUser, ClaudeUserMode, ClaudeUserState } from "@/lib/claude-access/types";
import { effectiveUserState, isOpenConnection, type Effective } from "@/lib/claude-access/tenant";
import { formatDateTime, formatTimestampDate } from "@/lib/utils/format";

type UserFilter = "all" | Effective;
type ConnectionFilter = "open" | "closed";

const EFFECTIVE_VARIANT: Record<Effective, BadgeVariant> = { can_connect: "success", blocked: "danger", not_allowed: "neutral" };
const USER_STATES: ClaudeUserState[] = ["default", "allowed", "blocked"];
const SEARCH_DEBOUNCE_MS = 300;

/** Name der Person einer Verbindung; `user` ist laut Backend null, wenn das Konto nicht mehr zum Verein gehört. */
function personName(connection: ClaudeTenantConnection): string {
  return connection.user?.display_name ?? "—";
}

/** Reiter «Mitglieder»: Zustand je Person (Standard, freigeschaltet, gesperrt) mit Suche über das Backend. */
export function TenantUsersPanel({
  users,
  usersTotal,
  mode,
  onUsers,
}: {
  users: ClaudeTenantUser[];
  usersTotal: number;
  /** Modus des Entwurfs: Zustand und Beschreibung folgen ihm sofort */
  mode: ClaudeUserMode;
  onUsers: (users: ClaudeTenantUser[], total?: number) => void;
}) {
  const t = useTranslations("claudeAccess.tenant");
  const tAccess = useTranslations("claudeAccess");
  const confirm = useConfirm();
  const showToast = useToast();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<UserFilter>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [searchFailed, setSearchFailed] = useState(false);
  const usersRef = useRef(users);
  usersRef.current = users;
  const onUsersRef = useRef(onUsers);
  onUsersRef.current = onUsers;

  // Suche über das Backend (Liste ist auf 100 Einträge begrenzt); erster Stand kommt vom Server
  const firstSearch = useRef(true);
  useEffect(() => {
    if (firstSearch.current) {
      firstSearch.current = false;
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchClaudeTenantUsers(query.trim())
        .then((page) => {
          if (cancelled) return;
          onUsersRef.current(page?.items ?? [], page?.total ?? 0);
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
  }, [query]);

  const counts = useMemo(() => {
    const result: Record<UserFilter, number> = { all: users.length, can_connect: 0, blocked: 0, not_allowed: 0 };
    for (const user of users) result[effectiveUserState(user, mode)] += 1;
    return result;
  }, [users, mode]);

  async function changeState(user: ClaudeTenantUser, state: ClaudeUserState) {
    if (state === user.state) return;
    if (state === "blocked" && user.active_connection_count > 0) {
      const ok = await confirm({
        title: t("blockConfirm.title"),
        message: t("blockConfirm.message", { name: user.display_name, count: user.active_connection_count }),
        tone: "danger",
        confirmLabel: t("blockConfirm.confirm"),
      });
      if (!ok) return;
    }
    setBusy(user.id);
    try {
      const updated = await setClaudeTenantUserState(user.id, state);
      onUsersRef.current(usersRef.current.map((item) => (item.id === user.id ? { ...item, ...updated } : item)));
      showToast(t(`toasts.user.${state}`, { name: user.display_name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setBusy(null);
    }
  }

  const visible = filter === "all" ? users : users.filter((user) => effectiveUserState(user, mode) === filter);
  const partial = usersTotal > users.length;

  return (
    <section className="section-card" aria-label={t("users.title")}>
      <DataToolbar title={t("users.title")} description={t(`users.description.${mode}`)} />
      <div className="list-filter-row">
        <FilterTabs<UserFilter>
          options={(["all", "can_connect", "blocked", "not_allowed"] as const).map((value) => ({ value, label: t(`users.filter.${value}`), count: counts[value] }))}
          value={filter}
          onChange={setFilter}
        />
        <SearchInput value={query} onChange={setQuery} placeholder={t("users.search")} clearLabel={t("users.clearSearch")} />
      </div>
      <DataTable
        columns={[
          { key: "name", label: t("users.columns.name") },
          { key: "effective", label: t("users.columns.effective") },
          { key: "connections", label: t("users.columns.connections"), numeric: true },
          { key: "state", label: t("users.columns.state") },
        ]}
        emptyMessage={users.length === 0 ? t("users.empty") : t("users.emptyFilter")}
      >
        {visible.map((user) => {
          const effective = effectiveUserState(user, mode);
          return (
            <tr key={user.id}>
              <td>
                <span className="claude-user-name">{user.display_name}</span>
                {user.email ? <span className="muted claude-user-email">{user.email}</span> : null}
              </td>
              <td>
                <Badge variant={EFFECTIVE_VARIANT[effective]} dot>{t(`users.effective.${effective}`)}</Badge>
              </td>
              <td className="num">{user.active_connection_count}</td>
              <td>
                <div className="claude-user-state" role="group" aria-label={t("users.stateLabel", { name: user.display_name })}>
                  {USER_STATES.map((state) => {
                    const current = user.state === state;
                    return (
                      <button
                        key={state}
                        type="button"
                        aria-pressed={current}
                        disabled={busy === user.id}
                        className={current ? `button-toggle button-toggle-active claude-user-state-${state}` : "button-toggle"}
                        onClick={() => void changeState(user, state)}
                      >
                        {t(`users.actions.${state}`)}
                      </button>
                    );
                  })}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>
      {searchFailed ? <StatusBanner tone="error" message={t("users.searchFailed")} /> : null}
      {partial ? <p className="field-help">{t("users.partial", { shown: users.length, total: usersTotal })}</p> : null}
    </section>
  );
}

type Panel = { kind: "detail" | "log"; connection: ClaudeTenantConnection } | null;

/** Reiter «Verbindungen»: aktive und beendete Verbindungen, Details («Was Claude sieht»), Zugriffe, Widerruf. */
export function TenantConnectionsPanel({
  connections,
  onRevoked,
}: {
  connections: ClaudeTenantConnection[];
  onRevoked: (connection: ClaudeTenantConnection) => void;
}) {
  const t = useTranslations("claudeAccess.tenant");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [filter, setFilter] = useState<ConnectionFilter>("open");
  const [revoking, setRevoking] = useState<string | null>(null);
  const [panel, setPanel] = useState<Panel>(null);

  const openCount = connections.filter(isOpenConnection).length;
  const visible = connections.filter((connection) => (filter === "open") === isOpenConnection(connection));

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
      const merged = { ...connection, ...updated };
      onRevoked(merged);
      setPanel((current) => (current && current.connection.id === connection.id ? { ...current, connection: merged } : current));
      showToast(t("toasts.revoked", { name: connection.name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setRevoking(null);
    }
  }

  const detail = panel?.kind === "detail" ? panel.connection : null;

  return (
    <section className="section-card" aria-label={t("connections.title")}>
      <DataToolbar title={t("connections.title")} description={t("connections.description")} />
      <div className="list-filter-row">
        <FilterTabs<ConnectionFilter>
          options={[
            { value: "open", label: t("connections.filter.open"), count: openCount },
            { value: "closed", label: t("connections.filter.closed"), count: connections.length - openCount },
          ]}
          value={filter}
          onChange={setFilter}
        />
      </div>
      <DataTable
        columns={[
          { key: "connection", label: t("connections.columns.connection") },
          { key: "scope", label: t("connections.columns.scope") },
          { key: "expires", label: t("connections.columns.expires"), numeric: true },
          { key: "lastUsed", label: t("connections.columns.lastUsed") },
          { key: "status", label: t("connections.columns.status") },
          { key: "actions", label: t("connections.columns.actions") },
        ]}
        emptyMessage={connections.length === 0 ? t("connections.empty") : filter === "open" ? t("connections.emptyOpen") : t("connections.emptyClosed")}
      >
        {visible.map((connection) => {
          const open = isOpenConnection(connection);
          return (
            <tr key={connection.id}>
              <td>
                <button type="button" className="table-row-link claude-connection-link" onClick={() => setPanel({ kind: "detail", connection })}>
                  {connection.name}
                </button>
                <span className="muted claude-user-email">{personName(connection)}</span>
              </td>
              <td>
                <AreaList areas={connection.summary.areas} />
              </td>
              <td className={open ? "num" : "num muted"}>{connection.expires_at ? formatTimestampDate(connection.expires_at) : "—"}</td>
              <td className={connection.last_used_at ? undefined : "muted"}>
                {connection.last_used_at ? formatDateTime(connection.last_used_at, locale) : t("connections.neverUsed")}
              </td>
              <td>
                <ConnectionStatusBadge status={connection.effective_status} />
              </td>
              <td>
                <div className="table-actions claude-row-actions">
                  <button
                    type="button"
                    className="button-icon-soft"
                    aria-label={t("connections.logLabel", { name: connection.name })}
                    title={t("connections.log")}
                    onClick={() => setPanel({ kind: "log", connection })}
                  >
                    <ActionIcon name="list" />
                  </button>
                  {open ? (
                    <button
                      type="button"
                      className="button-icon-soft button-icon-soft-danger"
                      aria-label={t("connections.revokeLabel", { name: connection.name })}
                      title={t("connections.revoke")}
                      disabled={revoking === connection.id}
                      onClick={() => void revoke(connection)}
                    >
                      <ActionIcon name="close" />
                    </button>
                  ) : null}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>

      {detail ? (
        <Modal
          open
          title={detail.name}
          className="claude-drawer"
          onClose={() => setPanel(null)}
          header={
            <div className="claude-drawer-head">
              <span className="eyebrow">{t("detail.eyebrow", { person: personName(detail) })}</span>
              <h2>{detail.name}</h2>
            </div>
          }
          footer={
            <div className="modal-actions">
              {isOpenConnection(detail) ? (
                <button type="button" className="button-danger" disabled={revoking === detail.id} onClick={() => void revoke(detail)}>
                  {t("connections.revoke")}
                </button>
              ) : null}
              <button type="button" className="button-primary" onClick={() => setPanel({ kind: "log", connection: detail })}>
                {t("detail.showLog")}
              </button>
            </div>
          }
        >
          <div className="claude-drawer-body">
            {isOpenConnection(detail) ? <RestrictionHint reasons={detail.restriction_reasons} audience="tenant" /> : null}
            <dl className="claude-facts claude-facts-grid">
              <div className="claude-fact">
                <dt>{t("detail.status")}</dt>
                <dd>
                  <ConnectionStatusBadge status={detail.effective_status} />
                </dd>
              </div>
              <div className="claude-fact">
                <dt>{t("connections.columns.expires")}</dt>
                <dd>{detail.expires_at ? formatTimestampDate(detail.expires_at) : "—"}</dd>
              </div>
              <div className="claude-fact">
                <dt>{t("connections.columns.lastUsed")}</dt>
                <dd>{detail.last_used_at ? formatDateTime(detail.last_used_at, locale) : t("connections.neverUsed")}</dd>
              </div>
              <div className="claude-fact">
                <dt>{t("detail.created")}</dt>
                <dd>{formatTimestampDate(detail.created_at)}</dd>
              </div>
              {detail.client_host ? (
                <div className="claude-fact">
                  <dt>{t("detail.client")}</dt>
                  <dd className="claude-fact-break">{detail.client_host}</dd>
                </div>
              ) : null}
            </dl>
            <section className="claude-drawer-section" aria-labelledby="claude-detail-sees">
              <h3 id="claude-detail-sees" className="claude-card-subtitle">{t("detail.sees")}</h3>
              <ConfigSummaryList summary={detail.summary} />
            </section>
          </div>
        </Modal>
      ) : null}

      {panel?.kind === "log" ? (
        <AccessLogModal
          open
          drawer
          eyebrow={personName(panel.connection)}
          connectionName={panel.connection.name}
          load={(before) => fetchClaudeTenantLog(panel.connection.id, before)}
          onClose={() => setPanel(null)}
        />
      ) : null}
    </section>
  );
}
