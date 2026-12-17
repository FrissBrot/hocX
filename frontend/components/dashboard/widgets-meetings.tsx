"use client";

import Link from "next/link";
import type { Route } from "next";
import { Fragment, useState } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { dateParts, daysBetween, todayIso } from "@/components/mobile/mobile-utils";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { protocolStatusLabel } from "@/components/protocol/protocol-status";
import { attendanceRate, percentLabel, sumAttendance } from "@/components/statistics/statistics-model";
import { useYearOverview } from "@/components/statistics/use-statistics-overview";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/contexts/toast-context";
import { RsvpControls } from "@/components/attendance/rsvp-controls";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { MyEventItem } from "@/lib/attendance/api";
import { markInboxSubjectSeen, notifyInboxChanged } from "@/lib/inbox/inbox-store";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { formatDate, toIntlLocale } from "@/lib/utils/format";
import type { NextSessionAttendanceEntry, NextSessionInfo, TodoListItem } from "@/types/api";

import type { AgendaData, AttendData, CountsData, DashboardWidget, DashboardWidgetSize, PackagesData, ProtocolListData, SessionData, TodosData } from "./dashboard-types";
import { AttendanceChip, AttendanceTaskRow, AttendanceUndo, useAttendanceTasks } from "./attendance-tasks";
import { useSessionAttendance } from "./use-session-attendance";
import { WidgetEmpty } from "./widget-frame";
import { AGENDA_ROWS, TODO_ROWS, agendaDay, groupRows, shortDayMonth, todoDue, weekOffset, type DueText } from "./widget-timeline";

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

/** «Ich komme» / «Ich komme nicht» für die eigene Person (1.16, Konzept 6.5); die Namens-Chips
 * zum stellvertretenden Entschuldigen bleiben für Berechtigte. */
function SessionOwnRsvp({ session }: { session: NextSessionInfo }) {
  const tAttendance = useTranslations("events.attendance");
  const showToast = useToast();
  const [rsvp, setRsvp] = useState(session.my_rsvp ?? null);
  const [late, setLate] = useState(Boolean(session.my_rsvp_late));
  if (!session.invited || !session.event_id) return null;
  return (
    <div className="dash-session-rsvp">
      <RsvpControls
        rsvp={rsvp}
        rsvpLate={late}
        canRespond={Boolean(session.can_respond)}
        onSubmit={async (payload) => {
          try {
            const updated = await browserApiFetch<MyEventItem>(`/api/my/events/${session.event_id}/rsvp`, { method: "POST", body: JSON.stringify(payload) });
            setRsvp(updated.rsvp);
            setLate(updated.rsvp_late);
          } catch (error) {
            showToast(apiErrorMessage(error, tAttendance, "apiErrors", tAttendance("saveFailed")), "error");
            throw error;
          }
        }}
      />
    </div>
  );
}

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
          <span className="dash-session-date-day num">{dateParts.day(slot.date)}</span>
          <span className="dash-session-date-weekday">{dateParts.weekdayShort(slot.date, locale)}</span>
        </div>
        <div className="dash-session-text">
          <strong className="dash-session-title">{t("sessionSlotTitle")}</strong>
          <span className="dash-session-meta">
            {slotMeta(slot)}
            {countdown ? <span className="dash-countdown">{countdown}</span> : null}
          </span>
          {own && !first.invited ? (
            <span className="dash-session-meta" data-testid="session-own-status">
              {own.status === "excused" ? t("sessionSlotOwnExcused") : t("sessionSlotOwnExpected")}
            </span>
          ) : null}
        </div>
      </div>
      <SessionOwnRsvp session={first} />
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
            <span className="dash-session-date-day num">{dateParts.day(date)}</span>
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
      <SessionOwnRsvp session={first} />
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

// ── Meine Pendenzen (Design 6accd39c2348) ──

function dueLabel(text: DueText, tl: TFunc): string {
  switch (text.key) {
    case "year":
      return String(text.year);
    case "since":
    case "inDays":
    case "inWeeks":
      return tl(`due.${text.key}`, { count: text.count });
    default:
      return tl(`due.${text.key}`);
  }
}

export function TodosWidgetBody({ widget, size = "M" }: { widget: DashboardWidget; size?: DashboardWidgetSize }) {
  const t = useTranslations("dashboard");
  const tl = useTranslations("dashboard.timeline");
  const locale = useLocale();
  const showToast = useToast();
  const data = widget.data as TodosData;
  const canComplete = widget.actions.includes("complete");
  const [done, setDone] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  // Zuletzt abgehakte Pendenz: Hinweis mit «Rückgängig» unter der Liste statt Toast
  const [lastDone, setLastDone] = useState<TodoListItem | null>(null);
  // Offene Anmelde-Aufgaben als eigene Gruppe «Anmeldung» zuoberst (Design 1.18)
  const attend = useAttendanceTasks(data.attendance ?? []);
  const today = todayIso();
  const intlLocale = toIntlLocale(locale);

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
      if (nextDone) markInboxSubjectSeen("todo", todo.id);
      setLastDone(nextDone ? todo : null);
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
  if (data.items.length === 0 && attend.visible.length === 0) {
    if (restrictedNote) return restrictedNote;
    return data.drafts_hidden ? <p className="muted dash-widget-empty">{t("widgets.todos.emptyAfterClose")}</p> : <WidgetEmpty id="todos" icon="task" />;
  }
  const shown = data.items.slice(0, TODO_ROWS[size]);
  // «open» zählt seit Design 1.18 auch die Anmelde-Aufgaben; «+ weitere» meint nur Pendenzen
  const more = data.open - (data.attendance?.length ?? 0) - shown.length;
  const rows = shown.map((todo) => ({ todo, due: todoDue(todo.resolved_due_date, today) }));
  return (
    <>
      {restrictedNote}
      <ul className="dash-timeline">
        {attend.visible.length > 0 ? (
          <Fragment key="attendance">
            <li className="dash-group" data-help-id="events.attendance.rsvp">{tl("registration.group")}</li>
            {attend.visible.map((item) => (
              <AttendanceTaskRow key={item.event_id} item={item} busy={!!attend.busy[item.event_id]} onSubmit={(payload) => attend.submit(item, payload)} />
            ))}
          </Fragment>
        ) : null}
        {groupRows(rows, (row) => row.due.group).map((group) => (
          <Fragment key={group.key}>
            <li className={`dash-group${group.key === "overdue" ? " dash-group-bad" : ""}`}>
              {tl(`groups.${group.key}`)}
            </li>
            {group.rows.map(({ todo, due }) => {
              const isDone = !!done[todo.id];
              return (
                <li key={todo.id} className={`dash-todo${isDone ? " dash-todo-done" : ""}${canComplete ? "" : " dash-todo-readonly"}`}>
                  {canComplete ? (
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={isDone}
                      aria-label={t("todoCheck", { task: todo.task })}
                      className="dash-todo-check"
                      disabled={busy[todo.id]}
                      onClick={() => void toggle(todo)}
                    >
                      {isDone ? <ActionIcon name="check" width={13} height={13} /> : null}
                    </button>
                  ) : null}
                  <Link href={(todo.protocol_id ? `/protocols/${todo.protocol_id}` : "/todos") as Route} className="dash-row-link dash-todo-main">
                    <span className="dash-todo-title">{todo.task}</span>
                    <span className="dash-todo-sub">
                      <span className="dash-todo-source">
                        <ActionIcon name={todo.protocol_number ? "protocol" : "task"} width={13} height={13} />
                        {todo.protocol_number ? tl("fromProtocol", { number: todo.protocol_number }) : t("withoutProtocol")}
                      </span>
                    </span>
                  </Link>
                  <span className={`dash-due${due.tone === "bad" && !isDone ? " dash-due-bad" : ""}${due.tone === "soon" && !isDone ? " dash-due-soon" : ""}`}>
                    {todo.resolved_due_date ? shortDayMonth(todo.resolved_due_date, intlLocale) : null}
                    <small>{dueLabel(due.text, tl)}</small>
                  </span>
                </li>
              );
            })}
          </Fragment>
        ))}
      </ul>
      {more > 0 ? <p className="dash-more">{t("moreCount", { count: more })}</p> : null}
      {attend.last ? (
        <AttendanceUndo
          last={attend.last}
          busy={!!attend.busy[attend.last.id]}
          onUndo={() => {
            const item = (data.attendance ?? []).find((task) => task.event_id === attend.last!.id);
            if (item) void attend.submit(item, { rsvp: null });
          }}
        />
      ) : null}
      {lastDone ? (
        <div className="dash-undo" role="status">
          <span>{tl("done", { task: lastDone.task })}</span>
          <button type="button" className="dash-undo-button" aria-label={tl("undoAria", { task: lastDone.task })} disabled={busy[lastDone.id]} onClick={() => void toggle(lastDone)}>
            {tl("undo")}
          </button>
        </div>
      ) : null}
    </>
  );
}

/** Kopf von «Meine Pendenzen»: Anzahl offen und überfällige als Badge. */
export function todosBadge(widget: DashboardWidget | undefined, t: TFunc) {
  const data = widget?.data as TodosData | null | undefined;
  if (!data || widget?.state === "step_up" || widget?.state === "error" || data.open === 0) return null;
  return (
    <>
      <span className="dash-count">{t("timeline.openCount", { count: data.open })}</span>
      {data.overdue > 0 ? <Badge variant="danger">{t("overdueCount", { count: data.overdue })}</Badge> : null}
    </>
  );
}

// ── Termine & Fristen (Design 6accd39c2348) ──

/** Kategorien mit eigener Farbe; «Andere» (4) bleibt ohne Kategorie-Zeile. */
const AGENDA_CATEGORIES = new Set([1, 2, 3, 5]);

/** Kopf von «Termine & Fristen»: Zeitraum (auf dem Smartphone ausgeblendet). */
export function agendaBadge(widget: DashboardWidget | undefined, t: TFunc) {
  const data = widget?.data as AgendaData | null | undefined;
  if (!data || widget?.state === "step_up" || widget?.state === "error") return null;
  return <span className="dash-count dash-count-range">{t("timeline.range", { count: Math.round((data.days ?? 28) / 7) })}</span>;
}

function agendaGroupLabel(offset: number, tl: TFunc): string {
  if (offset === 0) return tl("groups.thisWeek");
  if (offset === 1) return tl("groups.nextWeek");
  return tl("groups.inWeeks", { count: offset });
}

export function AgendaWidgetBody({ widget, size = "M" }: { widget: DashboardWidget; size?: DashboardWidgetSize }) {
  const t = useTranslations("dashboard");
  const tl = useTranslations("dashboard.timeline");
  const locale = useLocale();
  const data = widget.data as AgendaData;
  const today = todayIso();
  if (data.items.length === 0) return <WidgetEmpty id="agenda" icon="calendar" />;
  const rows = data.items.slice(0, AGENDA_ROWS[size]).map((item) => ({ item, day: agendaDay(item.date, today) }));
  return (
    <ul className="dash-timeline">
      {groupRows(rows, (row) => weekOffset(row.day, today)).map((group) => (
        <Fragment key={group.key}>
          <li className="dash-group">
            {agendaGroupLabel(group.key, tl)}
          </li>
          {group.rows.map(({ item, day }, index) => {
            const sameDay = index > 0 && group.rows[index - 1].day === day;
            const isToday = day === today;
            const isDeadline = item.kind === "deadline";
            const href = isDeadline ? `/submission-assignments?assignment=${encodeURIComponent(item.id)}` : "/events";
            const category = !isDeadline && item.category_id && AGENDA_CATEGORIES.has(item.category_id) ? item.category_id : null;
            const meta = [item.time, item.end_date && item.end_date !== item.date ? tl("until", { date: formatDate(item.end_date) }) : "", item.sub].filter(Boolean).join(" · ");
            const total = item.total ?? 0;
            const percent = total > 0 ? Math.round(((item.submitted ?? 0) / total) * 100) : 0;
            return (
              <li key={`${item.kind}:${item.id}:${item.element_ref ?? ""}`} className={`dash-event${item.quiet ? " dash-event-quiet" : ""}`}>
                <span className={`dash-date-tile${isToday ? " dash-date-tile-today" : ""}${sameDay ? " dash-date-tile-same" : ""}`} aria-hidden="true">
                  <span className="dash-date-tile-month">{isToday ? tl("todayTile") : dateParts.monthShort(day, locale)}</span>
                  <span className="dash-date-tile-day num">{dateParts.day(day)}</span>
                  <span className="dash-date-tile-weekday">{dateParts.weekdayShort(day, locale)}</span>
                </span>
                <Link href={href as Route} className="dash-row-link dash-event-main">
                  <span className="dash-event-title">{isDeadline
                      ? item.element
                        ? tl("deadlineElementTitle", { title: item.title, element: item.element })
                        : tl("deadlineTitle", { title: item.title })
                      : item.title}</span>
                  <span className="visually-hidden">{formatDate(day)}</span>
                  {category || meta || isDeadline ? (
                    <span className="dash-event-sub">
                      {category ? (
                        <span className="dash-event-category">
                          <i className={`dash-event-dot dash-event-dot-${category}`} aria-hidden="true" />
                          {tl(`category.${category}`)}
                        </span>
                      ) : null}
                      {meta ? <span>{meta}</span> : null}
                      {isDeadline && total > 0 ? (
                        <span className="dash-event-progress">
                          {tl("progress", { submitted: item.submitted ?? 0, total })}
                          <span className="dash-meter dash-meter-warning" aria-hidden="true">
                            {/* Breite in % ist ein Laufzeitwert (DESIGN.md 1.5) */}
                            <span className="dash-meter-fill" style={{ width: `${percent}%` }} />
                          </span>
                        </span>
                      ) : null}
                    </span>
                  ) : null}
                </Link>
                {isDeadline ? <Badge variant="warning">{t("kind.deadline")}</Badge> : null}
                {!isDeadline && item.attendance ? <AttendanceChip status={item.attendance} /> : null}
              </li>
            );
          })}
        </Fragment>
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
      <span className="dash-kpi-value num">{percentLabel(rate, locale)}</span>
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
