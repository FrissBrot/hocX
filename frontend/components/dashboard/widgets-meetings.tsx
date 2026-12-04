"use client";

import Link from "next/link";
import type { Route } from "next";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { dateParts, daysBetween, todayIso } from "@/components/mobile/mobile-utils";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { protocolStatusLabel } from "@/components/protocol/protocol-status";
import { attendanceRate, percentLabel, sumAttendance } from "@/components/statistics/statistics-model";
import { useYearOverview } from "@/components/statistics/use-statistics-overview";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { markInboxSubjectSeen, notifyInboxChanged } from "@/lib/inbox/inbox-store";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { formatDate } from "@/lib/utils/format";
import type { NextSessionAttendanceEntry, NextSessionInfo, TodoListItem } from "@/types/api";

import type { AgendaData, AttendData, CountsData, DashboardWidget, PackagesData, ProtocolListData, SessionData, TodosData } from "./dashboard-types";
import { useSessionAttendance } from "./use-session-attendance";
import { WidgetEmpty } from "./widget-frame";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

export function countdownLabel(dateStr: string, t: TFunc): string {
  if (!dateStr) return "";
  const diffDays = daysBetween(todayIso(), dateStr.slice(0, 10));
  if (diffDays === 0) return t("today");
  if (diffDays === 1) return t("tomorrow");
  if (diffDays > 1) return t("inDays", { count: diffDays });
  return "";
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

// ── Nächste Sitzung ──

function ExcuseChips({
  session,
  busy,
  onToggle,
}: {
  session: NextSessionInfo;
  busy: Record<string, boolean>;
  onToggle: (session: NextSessionInfo, entry: NextSessionAttendanceEntry) => void;
}) {
  const t = useTranslations("dashboard");
  const protocol = session.protocol!;
  const excused = session.entries.filter((entry) => entry.status === "excused").length;
  if (session.entries.length === 0) return <p className="muted dash-hint">{t("noAttendanceList")}</p>;
  return (
    <div className="dash-session-attendance">
      <div className="dashboard-excuse-head">
        <div className="dashboard-eyebrow">{t("attendanceEyebrow")}</div>
        <div className="dashboard-excuse-counts">
          <span>{t("expectedCount", { count: session.entries.length - excused })}</span>
          <span className="dashboard-excuse-count-excused">{t("excusedCount", { count: excused })}</span>
        </div>
      </div>
      <div className="excuse-chip-grid excuse-chip-grid-card">
        {session.entries.map((entry) => {
          const isExcused = entry.status === "excused";
          return (
            <button
              key={entry.participant_id}
              type="button"
              className={`excuse-chip${isExcused ? " excuse-chip-excused" : ""}`}
              aria-pressed={isExcused}
              disabled={busy[`${protocol.id}:${entry.participant_id}`]}
              title={isExcused ? t("unexcuseTitle") : t("excuseTitle")}
              onClick={() => onToggle(session, entry)}
            >
              <span className="excuse-chip-status-icon" aria-hidden="true">{isExcused ? "✓" : initials(entry.participant_name)}</span>
              <span className="excuse-chip-name">{entry.participant_name}</span>
            </button>
          );
        })}
      </div>
      <p className="muted dash-hint">{t("excuseHint")}</p>
    </div>
  );
}

function slotMeta(slot: NonNullable<NextSessionInfo["slot"]>): string {
  const time = [slot.start_time?.slice(0, 5), slot.end_time?.slice(0, 5)].filter(Boolean).join("–");
  return [formatDate(slot.date), time, slot.location].filter(Boolean).join(" · ");
}

/** Ohne «Entwürfe ansehen» (1.12.2): kommende Sitzungen nur als Termin - Datum, Zeit, Ort und die
 * eigene An-/Abmeldung, ohne Titel, Nummer, Status oder Link auf den Entwurf. */
function SessionSlotsBody({ sessions }: { sessions: NextSessionInfo[] }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const [first, ...others] = sessions;
  const slot = first.slot!;
  const own = first.entries[0];
  const countdown = countdownLabel(slot.date, t);
  return (
    <div className="dash-session">
      <div className="dash-session-main">
        <div className="dash-session-date" aria-hidden="true">
          <span className="dash-session-date-month">{dateParts.monthShort(slot.date, locale)}</span>
          <span className="dash-session-date-day">{dateParts.day(slot.date)}</span>
          <span className="dash-session-date-weekday">{dateParts.weekdayShort(slot.date, locale)}</span>
        </div>
        <div className="dash-session-text">
          <strong className="dash-session-title">{t("sessionSlotTitle")}</strong>
          <span className="dash-session-meta">
            {slotMeta(slot)}
            {countdown ? <span className="dash-countdown">{countdown}</span> : null}
          </span>
          {own ? (
            <span className="dash-session-meta" data-testid="session-own-status">
              {own.status === "excused" ? t("sessionSlotOwnExcused") : t("sessionSlotOwnExpected")}
            </span>
          ) : null}
        </div>
      </div>
      {others.length > 0 ? (
        <ul className="dash-list" aria-label={t("moreSessions")}>
          {others.map((session, index) => (
            <li key={`${session.slot!.date}-${index}`} className="dash-row">
              <span className="dash-row-text">
                <span className="dash-row-title">{t("sessionSlotTitle")}</span>
                <span className="dash-row-sub">{slotMeta(session.slot!)}</span>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function SessionWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const router = useRouter();
  const data = widget.data as SessionData;
  const canExcuse = widget.actions.includes("excuse");
  const { sessions, busy, toggleExcused } = useSessionAttendance(data.sessions, canExcuse);
  if (!sessions.some((session) => session.protocol) && sessions.some((session) => session.slot)) {
    return <SessionSlotsBody sessions={sessions.filter((session) => session.slot)} />;
  }
  const [first, ...others] = sessions.filter((session) => session.protocol);
  if (!first?.protocol) return <WidgetEmpty id="session" />;
  const protocol = first.protocol;
  const date = protocol.protocol_date ?? "";
  const countdown = countdownLabel(date, t);
  return (
    <div className="dash-session">
      <div className="dash-session-main">
        {date ? (
          <div className="dash-session-date" aria-hidden="true">
            <span className="dash-session-date-month">{dateParts.monthShort(date, locale)}</span>
            <span className="dash-session-date-day">{dateParts.day(date)}</span>
            <span className="dash-session-date-weekday">{dateParts.weekdayShort(date, locale)}</span>
          </div>
        ) : null}
        <div className="dash-session-text">
          <strong className="dash-session-title">{protocol.title || protocol.protocol_number}</strong>
          <span className="dash-session-meta">
            {formatDate(date)} · {protocol.protocol_number}
            {countdown ? <span className="dash-countdown">{countdown}</span> : null}
          </span>
        </div>
        <button type="button" className="button-secondary dash-session-open" onClick={() => router.push(`/protocols/${protocol.id}` as Route)}>
          {t("openProtocolButton")}
        </button>
      </div>
      {canExcuse ? <ExcuseChips session={first} busy={busy} onToggle={(s, e) => void toggleExcused(s, e)} /> : null}
      {others.length > 0 ? (
        <ul className="dash-list" aria-label={t("moreSessions")}>
          {others.map((session) => (
            <li key={session.protocol!.id} className="dash-row">
              <Link href={`/protocols/${session.protocol!.id}` as Route} className="dash-row-link">
                <span className="dash-row-text">
                  <span className="dash-row-title">{session.protocol!.title || session.protocol!.protocol_number}</span>
                  <span className="dash-row-sub">
                    {formatDate(session.protocol!.protocol_date)} · {session.protocol!.protocol_number}
                  </span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

// ── Meine Pendenzen ──

export function TodosWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const showToast = useToast();
  const data = widget.data as TodosData;
  const canComplete = widget.actions.includes("complete");
  const [done, setDone] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const today = todayIso();

  async function toggle(todo: TodoListItem) {
    const nextDone = !done[todo.id];
    setBusy((current) => ({ ...current, [todo.id]: true }));
    setDone((current) => ({ ...current, [todo.id]: nextDone }));
    try {
      // Gleiche Route wie die Pendenzen-Seite; der Server markiert die Benachrichtigungen zur
      // Pendenz als gelesen (inbox.on_todo_closed, Subjekt-Regel 1.11).
      await browserApiFetch(`/api/protocol-todos/${todo.id}`, {
        method: "PATCH",
        body: JSON.stringify({ todo_status_id: nextDone ? TODO_STATUS.done : TODO_STATUS.open }),
      });
      if (nextDone) {
        markInboxSubjectSeen("todo", todo.id);
        showToast(t("todoDone", { task: todo.task }), "success");
      }
      notifyInboxChanged();
    } catch (error) {
      setDone((current) => ({ ...current, [todo.id]: !nextDone }));
      showToast(error instanceof Error ? error.message : t("statusChangeFailed"), "error");
    } finally {
      setBusy((current) => ({ ...current, [todo.id]: false }));
    }
  }

  // Ohne «Sitzungen ansehen»: eigene Pendenzen ohne Protokoll, dazu der Hinweis auf das Recht
  // (Nutzerentscheid 1.12.2)
  const restrictedNote = data.restricted ? <p className="muted dash-widget-empty">{t("widgets.todos.noPermission")}</p> : null;
  if (data.items.length === 0) {
    if (restrictedNote) return restrictedNote;
    return data.drafts_hidden ? <p className="muted dash-widget-empty">{t("widgets.todos.emptyAfterClose")}</p> : <WidgetEmpty id="todos" />;
  }
  return (
    <>
    {restrictedNote}
    <ul className="dash-list">
      {data.items.map((todo) => {
        const isDone = !!done[todo.id];
        const overdue = !isDone && !!todo.resolved_due_date && todo.resolved_due_date.slice(0, 10) < today;
        const sub = [todo.protocol_number ?? t("withoutProtocol"), todo.resolved_due_date ? t("dueOn", { date: formatDate(todo.resolved_due_date) }) : ""]
          .filter(Boolean)
          .join(" · ");
        return (
          <li key={todo.id} className={`dash-row${isDone ? " dash-row-done" : ""}`}>
            {canComplete ? (
              <button
                type="button"
                role="checkbox"
                aria-checked={isDone}
                aria-label={t("todoCheck", { task: todo.task })}
                className="dash-check"
                disabled={busy[todo.id]}
                onClick={() => void toggle(todo)}
              >
                <span aria-hidden="true">{isDone ? "✓" : ""}</span>
              </button>
            ) : null}
            <Link href={(todo.protocol_id ? `/protocols/${todo.protocol_id}` : "/todos") as Route} className="dash-row-link">
              <span className="dash-row-text">
                <span className="dash-row-title">{todo.task}</span>
                <span className="dash-row-sub">{sub}</span>
              </span>
            </Link>
            {overdue ? <Badge variant="danger">{t("overdue")}</Badge> : null}
          </li>
        );
      })}
    </ul>
    </>
  );
}

export function todosBadge(widget: DashboardWidget | undefined, t: TFunc) {
  const data = widget?.data as TodosData | null | undefined;
  return data && data.overdue > 0 ? <Badge variant="danger">{t("overdueCount", { count: data.overdue })}</Badge> : null;
}

// ── Termine & Fristen ──

export function AgendaWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const data = widget.data as AgendaData;
  if (data.items.length === 0) return <WidgetEmpty id="agenda" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={`${item.kind}:${item.id}`} className="dash-row">
          <span className="dash-row-date" aria-hidden="true">
            <span className="dash-row-date-day">{dateParts.day(item.date)}</span>
            <span className="dash-row-date-weekday">{dateParts.weekdayShort(item.date, locale)}</span>
          </span>
          <span className="dash-row-text">
            <span className="dash-row-title">{item.title}</span>
            <span className="dash-row-sub">
              {[formatDate(item.date), item.time, item.sub].filter(Boolean).join(" · ")}
            </span>
          </span>
          {item.kind === "deadline" ? <Badge variant="warning">{t("kind.deadline")}</Badge> : null}
          <span className="dash-row-meta">{countdownLabel(item.date, t)}</span>
        </li>
      ))}
    </ul>
  );
}

// ── Protokolle in Arbeit / Zur Freigabe ──

export function ProtocolListBody({ widget, id }: { widget: DashboardWidget; id: "drafts" | "approve" }) {
  const t = useTranslations("dashboard");
  const tProtocols = useTranslations("protocols");
  const data = widget.data as ProtocolListData;
  const more = data.count - data.items.length;
  if (data.items.length === 0) return <WidgetEmpty id={id} />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={item.id} className="dash-row">
          <Link href={`/protocols/${item.id}` as Route} className="dash-row-link">
            <span className="dash-row-text">
              <span className="dash-row-title">{item.title}</span>
              <span className="dash-row-sub">{[formatDate(item.protocol_date), item.protocol_number].filter(Boolean).join(" · ")}</span>
            </span>
          </Link>
          <Badge variant={item.status === "durchgeführt" ? "warning" : "neutral"}>{protocolStatusLabel(item.status, tProtocols)}</Badge>
        </li>
      ))}
      {more > 0 ? <li className="dash-row dash-row-more muted">{t("moreCount", { count: more })}</li> : null}
    </ul>
  );
}

// ── Aufgabenpakete ──

export function PackagesWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as PackagesData;
  if (data.items.length === 0) return <WidgetEmpty id="packages" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={item.id} className="dash-row">
          <Link href={"/task-packages" as Route} className="dash-row-link">
            <span className="dash-row-text">
              <span className="dash-row-title">{item.name}</span>
              <span className="dash-row-sub">{t("packageSub", { items: item.item_count, open: item.open_todo_count })}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

// ── Anwesenheit ──

export function AttendWidgetBody({ widget }: { widget: DashboardWidget }) {
  // «Leer» vom Server (ohne Leserecht der Statistik): Kennzahl gar nicht erst abfragen (1.12.2)
  if (widget.state === "empty") return <WidgetEmpty id="attend" />;
  return <AttendKpi year={(widget.data as AttendData).year} />;
}

function AttendKpi({ year }: { year: number }) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  // Kennzahl über die Statistik-Route (gleicher Cache), erst wenn das Widget sichtbar ist
  const { data: overview, failed, retry } = useYearOverview(year);
  if (overview === null && failed) {
    return (
      <div className="dash-widget-notice" role="status">
        <p className="muted">{t("state.error")}</p>
        <button type="button" className="button-secondary" onClick={retry}>
          {t("state.retry")}
        </button>
      </div>
    );
  }
  if (overview === null) return <p className="muted dash-widget-empty">{t("loading")}</p>;
  if (!overview.protocols_total) return <WidgetEmpty id="attend" />;
  const rate = attendanceRate(sumAttendance(overview.attendance_over_time ?? []));
  return (
    <div className="dash-kpi">
      <span className="dash-kpi-value">{percentLabel(rate, locale)}</span>
      <span className="dash-kpi-hint">{t("attendHint", { year, count: overview.protocols_total })}</span>
    </div>
  );
}

const COUNT_FIELDS = ["participant_count", "spezial_count1", "spezial_count2", "spezial_count3"] as const;

/** Anzahlen je Termin: Balken je Zahl (Teilnehmende und Zahlen-Spezialfelder mit dem Alias der
 * Organisation), die Werte stehen als Text daneben (zugleich die Textalternative zum Diagramm). */
export function CountsWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const tEvents = useTranslations("events");
  const fields = useEventFieldConfig();
  const data = widget.data as CountsData;
  if (data.events.length === 0) return <WidgetEmpty id="counts" />;
  const visible = COUNT_FIELDS.filter((field) => !fields.hidden(field) && data.events.some((event) => event.values[field] !== undefined));
  const label = (field: (typeof COUNT_FIELDS)[number]) =>
    field === "participant_count" ? tEvents("form.participantCount") : fields.label(field, tEvents(`detailForm.specialCount${field.slice(-1)}Label`));
  const max = Math.max(1, ...data.events.flatMap((event) => visible.map((field) => event.values[field] ?? 0)));
  return (
    <div className="dash-counts">
      <p className="visually-hidden">{t("countsSummary", { count: data.events.length })}</p>
      <ul className="dash-counts-legend" aria-hidden="true">
        {visible.map((field, index) => (
          <li key={field}><span className={`dash-counts-swatch dash-counts-tone-${index + 1}`} />{label(field)}</li>
        ))}
      </ul>
      <ul className="dash-counts-list">
        {data.events.map((event) => (
          <li key={event.id} className="dash-counts-row">
            <span className="dash-counts-title">
              <strong>{event.title}</strong>
              <span className="muted">{formatDate(event.event_date)}</span>
            </span>
            <span className="dash-counts-bars">
              {visible.map((field, index) => {
                const value = event.values[field];
                if (value === undefined) return null;
                return (
                  <span key={field} className="dash-counts-bar-row">
                    <span className={`dash-counts-bar dash-counts-tone-${index + 1}`} style={{ width: `${Math.max(2, (value / max) * 100)}%` }} aria-hidden="true" />
                    <span className="dash-counts-value">{label(field)}: {value}</span>
                  </span>
                );
              })}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
