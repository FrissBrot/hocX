"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import dynamic from "next/dynamic";
import { ConnectorHowTo } from "@/components/claude-access/connector-how-to";
import { AreaList, ConfigSummaryList, ConnectionStatusBadge, RestrictionHint } from "@/components/claude-access/shared";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { DocsLink } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";
import { fetchClaudeConnections, fetchClaudeLog, prepareClaudeConnection, revokeClaudeConnection } from "@/lib/claude-access/api";
import { canAddConnection, needsPrepare, openConnections } from "@/lib/claude-access/config";
import type { ClaudeAccessMe, ClaudeConnection } from "@/lib/claude-access/types";
import { formatDateTime, formatTime, formatTimestampDate } from "@/lib/utils/format";

// Assistent und Zugriffsprotokoll erst beim Öffnen laden: /profile/connections bleibt im Bundle-Budget
// (die Seite zeigt sonst nur Kalender-Verknüpfungen und die Verbindungsliste).
const ConnectionWizard = dynamic(() => import("@/components/claude-access/connection-wizard").then((m) => m.ConnectionWizard), { ssr: false });
const AccessLogModal = dynamic(() => import("@/components/claude-access/access-log-modal").then((m) => m.AccessLogModal), { ssr: false });

/**
 * Block «Claude» unter «Mein Profil › Verbindungen» (Plan Abschnitt 6, Benutzerkonto): eigene
 * Verbindungen mit Status, Bereichen, Namen, Gültigkeit, Ändern, Neu verbinden, Widerrufen und
 * Zugriffsprotokoll; Assistent zum Anlegen. Ohne Freigabe durch Verein und Person nur ein kurzer
 * Hinweis. `autoStart`: über «Einrichten» geöffnet - Assistent gleich zeigen.
 */
export function ClaudeConnectionsSection({
  initialMe,
  initialConnections,
  mobile = false,
  autoStart = false,
}: {
  initialMe: ClaudeAccessMe;
  initialConnections: ClaudeConnection[];
  mobile?: boolean;
  autoStart?: boolean;
}) {
  const t = useTranslations("claudeAccess.user");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [connections, setConnections] = useState(initialConnections);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [editing, setEditing] = useState<ClaudeConnection | null>(null);
  const [logFor, setLogFor] = useState<ClaudeConnection | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const me = initialMe;

  const open = openConnections(connections);
  const closed = connections.filter((connection) => !open.includes(connection));
  const canAdd = me.available && canAddConnection(connections, me.max_connections);
  const connectRef = useRef<HTMLButtonElement>(null);

  // Über «Einrichten» geöffnet: Fokus auf «Claude verbinden» (Rückkehrziel des Dialogs), dann Assistent
  useEffect(() => {
    if (!autoStart || !canAdd) return;
    connectRef.current?.focus();
    setEditing(null);
    setWizardOpen(true);
    // nur beim Öffnen des Blocks
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoStart]);

  // Smartphone: die Ansicht «Claude» wird bei jedem Öffnen neu aufgebaut, die Seitendaten können
  // älter sein als die letzte Änderung (Zurück per Browser). Server-Stand nachladen (Bugfix 1.12).
  useEffect(() => {
    if (!mobile) return;
    let cancelled = false;
    fetchClaudeConnections()
      .then((loaded) => {
        if (!cancelled && loaded) setConnections(loaded);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [mobile]);

  function upsert(saved: ClaudeConnection) {
    setConnections((current) =>
      current.some((item) => item.id === saved.id) ? current.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...current],
    );
  }

  // Assistent: gespeichert (mit Verbindung) bzw. «in Claude verbunden» (ohne, Liste neu laden)
  const wizardSaved = useCallback((saved: ClaudeConnection | null) => {
    if (saved) {
      setConnections((current) =>
        current.some((item) => item.id === saved.id) ? current.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...current],
      );
      return;
    }
    fetchClaudeConnections()
      .then((loaded) => {
        if (loaded) setConnections(loaded);
      })
      .catch(() => undefined);
  }, []);

  async function run(connection: ClaudeConnection, action: () => Promise<ClaudeConnection>, success: string) {
    setBusy(connection.id);
    try {
      upsert(await action());
      showToast(success, "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
    } finally {
      setBusy(null);
    }
  }

  async function revoke(connection: ClaudeConnection) {
    const ok = await confirm({
      title: t("revokeConfirm.title"),
      message: t("revokeConfirm.message", { name: connection.name }),
      tone: "danger",
      confirmLabel: t("revokeConfirm.confirm"),
    });
    if (!ok) return;
    await run(connection, () => revokeClaudeConnection(connection.id), t("toasts.revoked", { name: connection.name }));
  }

  function openWizard(connection: ClaudeConnection | null) {
    setEditing(connection);
    setWizardOpen(true);
  }

  function statusLine(connection: ClaudeConnection): string {
    const date = (value: string | null) => (value ? formatTimestampDate(value) : "—");
    switch (connection.effective_status) {
      case "pending":
        return connection.pending_until ? t("meta.pendingUntil", { time: formatTime(connection.pending_until, locale) }) : t("meta.pending");
      case "pending_expired":
        return t("meta.pendingExpired");
      case "revoked":
        return t(`meta.revokedBy.${connection.revoke_reason ?? "user"}`, { date: date(connection.revoked_at) });
      case "expired":
        return t("meta.expired", { date: date(connection.expires_at) });
      default:
        return connection.expires_at ? t("meta.expires", { date: date(connection.expires_at) }) : t("meta.noExpiry");
    }
  }

  function card(connection: ClaudeConnection) {
    const active = connection.status === "pending" || connection.status === "active";
    const items: ActionMenuItem[] = active
      ? [
          // Ändern und Neu verbinden nur, solange die Person freigeschaltet ist; Widerrufen immer
          ...(me.available ? [{ label: t("actions.edit"), onClick: () => openWizard(connection) }] : []),
          ...(me.available && needsPrepare(connection)
            ? [{ label: t("actions.prepare"), onClick: () => void run(connection, () => prepareClaudeConnection(connection.id), t("toasts.prepared", { name: connection.name })) }]
            : []),
          { label: t("actions.log"), onClick: () => setLogFor(connection) },
          { label: t("actions.revoke"), onClick: () => void revoke(connection), danger: true, separatorBefore: true, disabled: busy === connection.id },
        ]
      : [{ label: t("actions.log"), onClick: () => setLogFor(connection) }];
    const titleId = `claude-connection-${connection.id}`;
    // 1.11: «alle …» ausdrücklich freigegeben (auch aus Verbindungen bis 1.10, Migration 0550)
    const wideOpen = connection.summary.wide_open ?? [];
    const usage = connection.last_used_at
      ? t("meta.lastUsed", { date: formatDateTime(connection.last_used_at, locale) })
      : active
        ? t("meta.neverUsed")
        : null;
    return (
      <li key={connection.id} className={active ? "claude-connection" : "claude-connection claude-connection-closed"} aria-labelledby={titleId}>
        <div className="claude-connection-head">
          <div className="claude-connection-heading">
            <span id={titleId} className="claude-connection-name">{connection.name}</span>
            <ConnectionStatusBadge status={connection.effective_status} />
          </div>
          <ActionMenu items={items} ariaLabel={t("actions.menu", { name: connection.name })} />
        </div>
        <AreaList areas={connection.summary.areas} />
        {connection.summary.protocols ? (
          <p className="claude-connection-meta">{tAccess(connection.summary.protocols.mask_names ? "summary.masked" : "summary.unmasked")}</p>
        ) : null}
        <p className="claude-connection-meta">
          <span>{statusLine(connection)}</span>
          {usage ? <span>{usage}</span> : null}
        </p>
        {active ? <RestrictionHint reasons={connection.restriction_reasons} audience="user" /> : null}
        {active && wideOpen.length > 0 ? (
          <div className="claude-wide-open">
            <StatusBanner tone="warning" message={t("wideOpen", { count: wideOpen.length, areas: wideOpen.map((area) => tAccess(`areas.${area}`)).join(", ") })} />
            {me.available ? (
              <div className="table-actions table-actions-start">
                <button type="button" className="button-secondary" onClick={() => openWizard(connection)}>
                  {t("actions.narrow")}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}
        {active && me.available && needsPrepare(connection) ? (
          <div className="table-actions table-actions-start">
            <button
              type="button"
              className="button-secondary"
              disabled={busy === connection.id}
              onClick={() => void run(connection, () => prepareClaudeConnection(connection.id), t("toasts.prepared", { name: connection.name }))}
            >
              {t("actions.prepare")}
            </button>
          </div>
        ) : null}
        {active ? (
          <details className="claude-connection-details">
            <summary>{t("showFilters")}</summary>
            <ConfigSummaryList summary={connection.summary} compact />
          </details>
        ) : null}
      </li>
    );
  }

  const pending = open.some((connection) => connection.effective_status === "pending");

  return (
    <section className={`${mobile ? "mobile-card" : "section-card"} connections-card claude-section`} aria-labelledby="claude-section-title">
      <div className="claude-section-head">
        <div>
          <h3 id="claude-section-title" className="connections-card-title">{t("title")}</h3>
          <p className="connections-card-description">
            {t("description")} <DocsLink page="claudeZugriff">{t("docsLink")}</DocsLink>
          </p>
        </div>
        {me.available ? (
          <button type="button" ref={connectRef} className="button-primary" disabled={!canAdd} onClick={() => openWizard(null)}>
            {t("actions.connect")}
          </button>
        ) : null}
      </div>
      {!me.available ? <StatusBanner tone="warning" message={t(`unavailable.${me.reason ?? "tenant_disabled"}`)} /> : null}
      {me.available && !canAdd ? <p className="field-help" role="status">{t("limitReached", { max: me.max_connections })}</p> : null}
      {open.length > 0 ? <ul className="claude-connection-list">{open.map(card)}</ul> : null}
      {open.length === 0 && me.available ? <p className="muted">{t("empty")}</p> : null}
      {pending ? <ConnectorHowTo connectorUrl={me.connector_url} pending /> : null}
      {me.available && open.length > 0 && !pending ? (
        <details className="claude-connection-details">
          <summary>{t("showHowTo")}</summary>
          <ConnectorHowTo connectorUrl={me.connector_url} />
        </details>
      ) : null}
      {closed.length > 0 ? (
        <details className="claude-connection-details">
          <summary>{t("closed", { count: closed.length })}</summary>
          <ul className="claude-connection-list">{closed.map(card)}</ul>
        </details>
      ) : null}
      {me.available && wizardOpen ? (
        <ConnectionWizard open={wizardOpen} me={me} connection={editing} onClose={() => setWizardOpen(false)} onSaved={wizardSaved} />
      ) : null}
      {logFor ? (
        <AccessLogModal open connectionName={logFor.name} load={(before) => fetchClaudeLog(logFor.id, before)} onClose={() => setLogFor(null)} />
      ) : null}
    </section>
  );
}
