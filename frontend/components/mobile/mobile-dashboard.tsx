"use client";

import { useRouter } from "next/navigation";
import type { Route } from "next";
import { useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useParticipants, useProtocolsByEvent } from "@/components/mobile/mobile-data";
import { EventDialog } from "@/components/events/event-dialog";
import { EventDetailSheet } from "@/components/mobile/mobile-event-sheets";
import { MobileEventRow, useMobileEventUpdate } from "@/components/mobile/mobile-event-row";
import { MobileStatsCard } from "@/components/mobile/areas/mobile-stats-card";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useMobileSession } from "@/components/mobile/mobile-shell";
import { TodoDetailSheet } from "@/components/mobile/mobile-todo-sheets";
import { MobileTodoRow, useTodoToggle } from "@/components/mobile/mobile-todos";
import { MobileAvatar, MobileCard, MobileCardHeader, MobileEmpty, MobileSwitch } from "@/components/mobile/mobile-ui";
import { dateParts, daysBetween, relativeDay } from "@/components/mobile/mobile-utils";
import { Modal } from "@/components/ui/modal";
import { fineTypeLabels } from "@/lib/constants/fine-types";
import { useCycleOptions } from "@/lib/hooks/use-cycle-options";
import { useTagConfig } from "@/lib/hooks/use-tag-config";
import type { AttendanceFineListItem, NextSessionInfo, OpenFinesSummary, SetupState, TodoListItem } from "@/types/api";
import { formatMoney } from "@/lib/utils/format";

import { DashboardAccess, dashboardPermissions } from "@/components/dashboard/dashboard-permissions";
import { useDashboardData } from "@/components/dashboard/use-dashboard-data";
import { useSessionAttendance } from "@/components/dashboard/use-session-attendance";
import { SetupCard } from "@/components/setup/setup-card";

const DASHBOARD_TODO_LIMIT = 4;
const DASHBOARD_EVENT_LIMIT = 3;
const DASHBOARD_FINE_LIMIT = 5;
const DASHBOARD_DEADLINE_LIMIT = 3;

export function MobileDashboard({
  todos: initialTodos,
  fines,
  fineSummary = null,
  upcomingSessions,
  access,
  hasProtocols,
  setupState = null,
}: {
  todos: TodoListItem[];
  fines: AttendanceFineListItem[];
  fineSummary?: OpenFinesSummary | null;
  upcomingSessions: NextSessionInfo[];
  access: DashboardAccess;
  hasProtocols: boolean;
  /** GET /api/setup, serverseitig vorgeladen (Einrichtungskarte) */
  setupState?: SetupState | null;
}) {
  const t = useTranslations("mobile");
  const tDashboard = useTranslations("dashboard");
  const fineTypeLabel = fineTypeLabels(useTranslations("finances"));
  const locale = useLocale();
  const router = useRouter();
  const session = useMobileSession();
  const { tagConfig, updateTagColor, renameTag } = useTagConfig();
  const { options: cycleOptions } = useCycleOptions();
  const permissions = dashboardPermissions(access);
  const { canExcuse, canWrite } = permissions;
  const data = useDashboardData({ todos: initialTodos, fines, fineSummary, permissions });
  const { todos, setTodos, events, setEvents, today, fineTotalLabel, finePeople } = data;
  const participants = useParticipants(canWrite);
  const updateEvent = useMobileEventUpdate(setEvents);
  const protocolsByEvent = useProtocolsByEvent(true);
  const toggleTodo = useTodoToggle(setTodos);
  const { sessions, busy, toggleExcused } = useSessionAttendance(upcomingSessions, canExcuse);
  const [excuseSessionId, setExcuseSessionId] = useState<string | null>(null);
  const [openTodoId, setOpenTodoId] = useState<string | null>(null);
  const [openEventId, setOpenEventId] = useState<string | null>(null);
  const [editEventId, setEditEventId] = useState<string | null>(null);

  const protocol = sessions[0]?.protocol;
  const excuseSession = sessions.find((item) => item.protocol?.id === excuseSessionId);
  const firstName = session?.user?.first_name || session?.user?.display_name || "";
  const tenantName = session?.current_tenant?.name ?? "";

  const myTodos = data.myTodos.slice(0, DASHBOARD_TODO_LIMIT);
  const overdueCount = data.overdueCount;
  const upcoming = data.upcomingEvents.slice(0, DASHBOARD_EVENT_LIMIT);
  const openFines = data.openFines;
  const tagSuggestions = useMemo(() => [...new Set(todos.flatMap((todo) => todo.tags ?? []))], [todos]);

  const openTodo = todos.find((todo) => todo.id === openTodoId) ?? null;
  const openEvent = events.find((event) => event.id === openEventId) ?? null;
  const editEvent = events.find((event) => event.id === editEventId) ?? null;

  return (
    <div className="mobile-page mobile-dashboard">
      <div className="mobile-dashboard-top">
        <div className="mobile-dashboard-tenant">
          {session?.current_tenant?.profile_image_url ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img className="mobile-dashboard-tenant-logo" src={session.current_tenant.profile_image_url} alt="" />
          ) : (
            <span className="mobile-dashboard-tenant-mark">hX</span>
          )}
          <span className="mobile-dashboard-tenant-name">{tenantName}</span>
        </div>
        {session?.user?.display_name ? <MobileAvatar name={session.user.display_name} size="md" /> : null}
      </div>
      <div className="mobile-dashboard-greeting">
        <div className="mobile-muted-sm">{dateParts.weekdayLongDayMonth(today, locale)}</div>
        <h1 className="mobile-page-title">{t("dashboard.greeting", { name: firstName })}</h1>
      </div>

      <SetupCard variant="mobile" initialState={setupState} />

      {!hasProtocols && !protocol ? (
        <MobileEmpty title={tDashboard("emptyTitle")} hint={t("dashboard.emptyHint")} />
      ) : (
        <section className="mobile-hero">
          <div className="mobile-hero-top">
            {protocol ? <span className="mobile-hero-eyebrow">{tDashboard("nextSessionEyebrow")}</span> : null}
            {protocol?.protocol_date && daysBetween(today, protocol.protocol_date) >= 0 ? (
              <span className="mobile-hero-pill">
                {daysBetween(today, protocol.protocol_date) === 0
                  ? t("relative.today")
                  : daysBetween(today, protocol.protocol_date) === 1
                    ? t("relative.tomorrow")
                    : t("relative.inDays", { count: daysBetween(today, protocol.protocol_date) })}
              </span>
            ) : null}
          </div>
          {protocol ? (
            <>
              <div className="mobile-hero-title">{protocol.title || protocol.protocol_number}</div>
              <div className="mobile-hero-meta">
                {protocol.protocol_date ? `${dateParts.long(protocol.protocol_date, locale)} · ` : ""}
                {protocol.protocol_number}
              </div>
              <button type="button" className="mobile-hero-button" onClick={() => router.push(`/protocols/${protocol.id}` as Route)}>
                {t("dashboard.openProtocol")}
              </button>
            </>
          ) : (
            <>
              <div className="mobile-hero-title">{tDashboard("noUpcomingSessionTitle")}</div>
              <div className="mobile-hero-meta">{tDashboard("noUpcomingSessionDescription")}</div>
            </>
          )}
        </section>
      )}

      {sessions.map((item) => {
        const sessionProtocol = item.protocol;
        if (!sessionProtocol) return null;
        const entries = item.entries;
        const excused = entries.filter((entry) => entry.status === "excused");
        return (
          <button key={sessionProtocol.id} type="button" className="mobile-card mobile-excuse-card" onClick={() => setExcuseSessionId(sessionProtocol.id)}>
            <span className="mobile-excuse-card-text">
              <span className="mobile-eyebrow">{tDashboard("excuseParticipantsEyebrow")}</span>
              <span className="mobile-excuse-card-summary">{sessionProtocol.title || sessionProtocol.protocol_number}</span>
              <span className="mobile-muted-sm">{sessionProtocol.protocol_date ? dateParts.long(sessionProtocol.protocol_date, locale) : ""} · {sessionProtocol.protocol_number}</span>
              <span className="mobile-excuse-card-summary">
                {entries.length === 0
                  ? tDashboard("noAttendanceList")
                  : excused.length > 0
                  ? t("dashboard.excuseSummary", { excused: excused.length, expected: entries.length - excused.length })
                  : t("dashboard.allExpected", { count: entries.length })}
              </span>
              {entries.length > 0 ? <span className="mobile-muted-sm mobile-ellipsis">
                {excused.length > 0 ? excused.map((entry) => entry.participant_name).join(", ") : t("dashboard.nobodyExcused")}
              </span> : null}
            </span>
            <span className="mobile-avatar-stack">
              {excused.slice(0, 3).map((entry) => (
                <MobileAvatar key={entry.participant_id} name={entry.participant_name} size="sm" />
              ))}
            </span>
            <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} className="mobile-muted" />
          </button>
        );
      })}

      <MobileCard className="mobile-list-card">
        <MobileCardHeader
          label={t("dashboard.myTodos")}
          badge={overdueCount > 0 ? <span className="mobile-overdue-pill">{t("dashboard.overdue", { count: overdueCount })}</span> : null}
          action={
            <button type="button" className="mobile-text-button" onClick={() => router.push("/todos" as Route)}>
              {tDashboard("allButton")}
            </button>
          }
        />
        {myTodos.length === 0 ? <p className="mobile-card-empty">{t("dashboard.noTodos")}</p> : null}
        {myTodos.map((todo) => (
          <MobileTodoRow
            key={todo.id}
            todo={todo}
            canEdit={canWrite}
            tagConfig={tagConfig}
            showMeta="compact"
            onToggle={() => void toggleTodo(todo)}
            onOpen={() => setOpenTodoId(todo.id)}
          />
        ))}
      </MobileCard>

      <MobileCard className="mobile-list-card">
        <MobileCardHeader
          label={permissions.showSubmissions ? tDashboard("agendaWithDeadlinesTitle") : t("dashboard.upcomingEvents")}
          action={
            canWrite ? (
              <button type="button" className="mobile-text-button" onClick={() => router.push("/events" as Route)}>
                {tDashboard("allButton")}
              </button>
            ) : undefined
          }
        />
        {upcoming.length === 0 && (!permissions.showSubmissions || data.upcomingDeadlines.length === 0) ? <p className="mobile-card-empty">{t("dashboard.noEvents")}</p> : null}
        {upcoming.map((event) => (
          <MobileEventRow key={event.id} event={event} tagConfig={tagConfig} tile="month" onOpen={() => setOpenEventId(event.id)} />
        ))}
        {/* Dashboard v2: Abgabefristen in derselben Karte wie die Termine («Termine & Fristen»). */}
        {permissions.showSubmissions
          ? data.upcomingDeadlines.slice(0, DASHBOARD_DEADLINE_LIMIT).map((assignment) => (
              <button key={assignment.id} type="button" className="mobile-fine-row mobile-deadline-row" onClick={() => router.push("/submission-assignments" as Route)}>
                <span className="mobile-fine-row-name">{assignment.title}</span>
                <span className="mobile-muted-sm">
                  {tDashboard("kind.deadline")} · {assignment.deadline ? relativeDay(assignment.deadline, t) : ""}
                </span>
              </button>
            ))
          : null}
      </MobileCard>

      {permissions.hasFinance ? (
        <MobileCard className="mobile-list-card">
          {data.fineCount === 0 ? (
            <>
              <MobileCardHeader label={permissions.ownFinesOnly ? tDashboard("myOpenFinesEyebrow") : tDashboard("openFinesEyebrow")} />
              <p className="mobile-card-empty">{permissions.ownFinesOnly ? tDashboard("noOwnOpenFines") : tDashboard("noOpenFines")}</p>
            </>
          ) : (
            <div className="mobile-fines-header">
              <div>
                <div className="mobile-eyebrow">{permissions.ownFinesOnly ? tDashboard("myOpenFinesEyebrow") : tDashboard("openFinesEyebrow")}</div>
                <div className="mobile-fines-total">
                  {fineTotalLabel}
                </div>
              </div>
              {permissions.ownFinesOnly ? null : <span className="mobile-muted-sm">{tDashboard("finePeople", { count: finePeople })}</span>}
            </div>
          )}
          {openFines.slice(0, DASHBOARD_FINE_LIMIT).map((fine) => (
            <div key={fine.id} className="mobile-fine-row">
              <span className="mobile-fine-row-name">{fine.participant_name_snapshot}</span>
              <span className="mobile-muted-sm">{fineTypeLabel[fine.fine_type] ?? fine.fine_type}</span>
              <span className="mobile-fine-row-amount">{formatMoney(fine.amount, fine.currency_label ?? "", locale, { currencyFirst: true })}</span>
            </div>
          ))}
        </MobileCard>
      ) : null}

      {permissions.showAccounts ? (
        <MobileCard className="mobile-list-card">
          <MobileCardHeader
            label={tDashboard("accountsEyebrow")}
            action={
              <button type="button" className="mobile-text-button" onClick={() => router.push("/finances" as Route)}>
                {tDashboard("allButton")}
              </button>
            }
          />
          {data.accounts.length === 0 ? <p className="mobile-card-empty">{tDashboard("noAccounts")}</p> : null}
          {data.accounts.map((account) => (
            <div key={account.id} className="mobile-fine-row">
              <span className="mobile-fine-row-name">{account.name}</span>
              <span className={`mobile-fine-row-amount${account.balance < 0 ? " mobile-amount-negative" : ""}`}>
                {formatMoney(account.balance, account.currency_label, locale, { currencyFirst: true })}
              </span>
            </div>
          ))}
        </MobileCard>
      ) : null}

      <MobileStatsCard year={Number(today.slice(0, 4))} />

      {excuseSession?.protocol ? (
        <Modal
          open
          size="sheet"
          title={tDashboard("excuseParticipantsEyebrow")}
          description={`${excuseSession.protocol.title || excuseSession.protocol.protocol_number} · ${excuseSession.protocol.protocol_date ? dateParts.long(excuseSession.protocol.protocol_date, locale) : ""} · ${excuseSession.protocol.protocol_number}`}
          onClose={() => setExcuseSessionId(null)}
          className="mobile-sheet"
        >
          <div className="mobile-sheet-list">
            {excuseSession.entries.length === 0 ? <p className="mobile-card-empty">{tDashboard("noAttendanceList")}</p> : null}
            {excuseSession.entries.map((entry) => {
              const isExcused = entry.status === "excused";
              return (
                <button
                  key={entry.participant_id}
                  type="button"
                  className="mobile-excuse-row"
                  aria-pressed={isExcused}
                  disabled={!canExcuse || busy[`${excuseSession.protocol!.id}:${entry.participant_id}`]}
                  onClick={() => void toggleExcused(excuseSession, entry)}
                >
                  <MobileAvatar name={entry.participant_name} size="md" />
                  <span className="mobile-excuse-row-name">{entry.participant_name}</span>
                  {isExcused ? <span className="mobile-excuse-row-state">{t("dashboard.excused")}</span> : null}
                  <MobileSwitch checked={isExcused} />
                </button>
              );
            })}
          </div>
        </Modal>
      ) : null}

      {openTodo ? (
        <TodoDetailSheet
          todo={openTodo}
          canEdit={canWrite}
          participants={participants}
          tagSuggestions={tagSuggestions}
          tagConfig={tagConfig}
          onClose={() => setOpenTodoId(null)}
          onChange={(next) => setTodos((list) => list.map((item) => (item.id === next.id ? next : item)))}
          onDeleted={(id) => setTodos((list) => list.filter((item) => item.id !== id))}
        />
      ) : null}
      {openEvent && !editEvent ? (
        <EventDetailSheet
          event={openEvent}
          canEdit={canWrite}
          protocol={protocolsByEvent.get(openEvent.id) ?? null}
          participants={participants}
          cycleOptions={cycleOptions}
          tagConfig={tagConfig}
          onClose={() => setOpenEventId(null)}
          onEdit={() => setEditEventId(openEvent.id)}
          onChange={(next) => setEvents((list) => list.map((item) => (item.id === next.id ? next : item)))}
          onDeleted={(id) => setEvents((list) => list.filter((item) => item.id !== id))}
        />
      ) : null}
      {editEvent ? (
        // Bearbeiten im selben Termin-Dialog wie am Desktop (alle Felder, Autosave).
        <EventDialog
          open
          event={editEvent}
          onClose={() => setEditEventId(null)}
          allowEndDate
          availableParticipants={participants}
          knownEventTags={[...new Set(events.map((event) => event.tag).filter((tag): tag is string => !!tag))]}
          tagConfig={tagConfig}
          onTagColorChange={updateTagColor}
          onTagRename={renameTag}
          onUpdate={(patch) => updateEvent(editEvent.id, patch)}
        />
      ) : null}
    </div>
  );
}
