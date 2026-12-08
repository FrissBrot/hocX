"use client";

import type { Route } from "next";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminEmailSettings } from "@/components/admin/admin-email-settings";
import { AdminNtfySettings, AdminStatusEndpoint, ntfyFailing } from "@/components/admin/admin-notification-settings";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import type { HealthState } from "@/components/ui/health-badge";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { formatDateTime } from "@/lib/utils/format";
import type { EmailSettings, NotificationSettings, SystemHealthEvent, SystemStatus } from "@/types/api";

const TABS = ["ntfy", "status", "email", "log"] as const;
type NotifyTab = (typeof TABS)[number];
const LOG_FILTERS = ["all", "problem", "resolved", "undelivered"] as const;
type LogFilter = (typeof LOG_FILTERS)[number];

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

/** Antwort des Statusendpunkts (GET /api/system-status/summary), abgeleitet aus dem Systemstatus wie
 * im Backend (system_status.py): 503 bei veraltetem Monitoring oder kritischem Problem. */
export function statusResponse(status: SystemStatus | null): { httpStatus: number; body: Record<string, unknown> } | null {
  if (!status) return null;
  const critical = status.problems.filter((problem) => problem.severity === "critical").length;
  const warnings = status.problems.filter((problem) => problem.severity === "warning").length;
  const state = status.stale ? "stale" : critical ? "critical" : warnings ? "warning" : "ok";
  return {
    httpStatus: status.stale || critical ? 503 : 200,
    body: { status: state, critical, warnings, collected_at: status.snapshot?.collected_at ?? null },
  };
}

function matchesLog(event: SystemHealthEvent, filter: LogFilter): boolean {
  if (filter === "problem") return event.kind === "problem";
  if (filter === "resolved") return event.kind === "resolved";
  if (filter === "undelivered") return !event.notified_at;
  return true;
}

// Plattform-Admin › Einstellungen › Benachrichtigungen & E-Mail (Design «hocX Admin-Panel» 2026-11-29):
// Kennzahlen je Kanal, Reiter Alarme (ntfy), Überwachung von aussen, E-Mail (SMTP) und Verlauf.
// Reiter und Verlaufsfilter stehen in der URL (?tab=, ?log=).
export function AdminNotificationCenter({
  initialSettings,
  initialEmail,
  systemStatus,
}: {
  initialSettings: NotificationSettings;
  initialEmail: EmailSettings | null;
  systemStatus: SystemStatus | null;
}) {
  const t = useTranslations("admin.notifications");
  const locale = useLocale();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const tab = pick<NotifyTab>(searchParams.get("tab"), TABS, "ntfy");
  const logFilter = pick<LogFilter>(searchParams.get("log"), LOG_FILTERS, "all");
  const [settings, setSettings] = useState(initialSettings);
  const [email, setEmail] = useState(initialEmail);

  const navigate = useCallback((patch: Record<string, string | null>) => {
    const next = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || (key === "tab" && value === "ntfy") || (key === "log" && value === "all")) next.delete(key);
      else next.set(key, value);
    }
    const query = next.toString();
    router.replace((query ? `${pathname}?${query}` : pathname) as Route, { scroll: false });
  }, [pathname, router]);
  const tabHref = (id: NotifyTab) => (id === "ntfy" ? pathname : `${pathname}?tab=${id}`);

  const failing = ntfyFailing(settings);
  const ntfyState: HealthState = !settings.ntfy_enabled ? "unknown" : failing ? "critical" : "ok";
  const response = statusResponse(systemStatus);
  const statusState: HealthState = !settings.status_token_set || !response ? "unknown" : response.httpStatus === 200 ? "ok" : "critical";
  const emailProblem = !!email && (email.failed_count > 0 || !!email.email_last_error);
  const emailState: HealthState = !email || !email.email_enabled ? "unknown" : emailProblem ? "warning" : "ok";
  const events = systemStatus?.events ?? [];
  const visibleEvents = events.filter((event) => matchesLog(event, logFilter));

  return (
    <div className="grid admin-notify-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageDescription")}</p>
        </div>
      </div>

      <section className="admin-kpi-row" aria-label={t("kpis.title")}>
        <StatTile
          label={t("kpis.ntfy")}
          value={!settings.ntfy_enabled ? t("kpis.off") : failing ? t("kpis.error") : t("kpis.active")}
          status={ntfyState}
          statusLabel={t(`kpis.ntfyState.${!settings.ntfy_enabled ? "off" : failing ? "failing" : "ok"}`)}
          hint={failing && settings.last_send_error_at ? t("kpis.ntfyFailed", { time: formatDateTime(settings.last_send_error_at, locale) })
            : settings.last_sent_at ? t("kpis.ntfySent", { time: formatDateTime(settings.last_sent_at, locale) }) : t("kpis.ntfyNever")}
          href={tabHref("ntfy")}
        />
        <StatTile
          label={t("kpis.status")}
          value={!settings.status_token_set ? t("kpis.noToken") : response ? t("kpis.http", { code: response.httpStatus }) : "–"}
          status={statusState}
          statusLabel={t(`kpis.statusState.${statusState === "unknown" ? "unknown" : statusState === "ok" ? "ok" : "failing"}`)}
          hint={settings.status_token_set
            ? t("kpis.statusHint", {
                hint: settings.status_token_hint ?? "",
                warnings: Number(response?.body.warnings ?? 0),
                critical: Number(response?.body.critical ?? 0),
              })
            : t("noStatusToken")}
          href={tabHref("status")}
        />
        <StatTile
          label={t("kpis.email")}
          value={!email ? "–" : email.email_enabled ? t("kpis.active") : t("kpis.off")}
          status={emailState}
          statusLabel={t(`kpis.emailState.${emailState === "unknown" ? "off" : emailProblem ? "problems" : "ok"}`)}
          hint={email ? t("email.queue", { pending: email.pending_count, failed: email.failed_count }) : undefined}
          href={tabHref("email")}
        />
      </section>

      <Tabs
        activeId={tab}
        onChange={(id) => navigate({ tab: id })}
        tabs={[
          { id: "ntfy", label: t("tabs.ntfy"), count: failing ? 1 : null, countTone: "danger",
            content: <AdminNtfySettings settings={settings} onSettingsChange={setSettings} /> },
          { id: "status", label: t("tabs.status"),
            content: <AdminStatusEndpoint settings={settings} onSettingsChange={setSettings} response={response} /> },
          { id: "email", label: t("tabs.email"), count: email?.failed_count || null,
            content: email ? <AdminEmailSettings initialSettings={email} onChange={setEmail} /> : <StatusBanner tone="error" message={t("email.loadFailed")} /> },
          { id: "log", label: t("tabs.log"),
            content: (
              <div className="grid">
                <DataToolbar title={t("log.title")} description={t("log.description")} />
                {systemStatus ? (
                  <>
                    <FilterTabs
                      value={logFilter}
                      onChange={(value) => navigate({ log: value })}
                      options={LOG_FILTERS.map((value) => ({ value, label: t(`log.filter.${value}`), count: events.filter((event) => matchesLog(event, value)).length }))}
                    />
                    <DataTable density="compact"
                      columns={[{ key: "time", label: t("log.columns.time"), numeric: true }, t("log.columns.kind"), t("log.columns.message"), t("log.columns.channel"), t("log.columns.delivery")]}
                      emptyMessage={logFilter === "all" ? t("log.empty") : t("log.emptyFiltered")}
                    >
                      {visibleEvents.map((event) => (
                        <tr key={event.id}>
                          <td className="muted num">{formatDateTime(event.created_at, locale)}</td>
                          <td>
                            <Badge variant={event.kind === "resolved" ? "success" : event.kind === "container_restart" ? "info" : event.severity === "critical" ? "danger" : "warning"}>
                              {t(`log.kind.${event.kind === "problem" && event.severity === "critical" ? "critical" : event.kind}`)}
                            </Badge>
                          </td>
                          <td>
                            <div>{event.title}</div>
                            {event.message ? <div className="muted admin-notify-log-message">{event.message}</div> : null}
                          </td>
                          <td>{t("log.ntfy")}</td>
                          <td>
                            {event.notified_at
                              ? <Badge variant="success" dot>{t("log.delivered", { time: formatDateTime(event.notified_at, locale) })}</Badge>
                              : <Badge variant="warning" dot>{t("log.undelivered")}</Badge>}
                          </td>
                        </tr>
                      ))}
                    </DataTable>
                  </>
                ) : <StatusBanner tone="error" message={t("log.loadFailed")} />}
              </div>
            ) },
        ]}
      />
    </div>
  );
}
