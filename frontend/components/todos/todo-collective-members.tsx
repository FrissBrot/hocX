"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { StatTile } from "@/components/ui/stat-tile";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDate, formatTimestampDate, formatDateTime, formatMoney } from "@/lib/utils/format";
import type { TodoCollectiveMember, TodoFineEvaluation, TodoFineListItem, TodoListItem, TodoReminderResult } from "@/types/api";
import { CLOSED, TodoCollectiveProgress } from "./todo-collective-parts";
import { TodoAvatar } from "./todo-overview-parts";

// Detail der Sammelpendenz (1.15, Design «Pendenzen neu» s3, Paket C): Kennzahlen, Personenfilter,
// Personentabelle mit Anlass, Frist und Busse, Aktionen je Person und die Bussen-Zusammenfassung.
// Die Daten je Person (Anlass, «öffnet am», laufende Busse) liefert das Backend in
// collective_members (Paket B). Stile: app/styles/todo-collective.css (lädt mit dem Dialog).

const SOON_DAYS = 14;

export type MemberState = "done" | "cancelled" | "later" | "overdue" | "open" | "in_progress";
export type MemberFilter = "all" | "open" | "overdue" | "later" | "done";

function isoDay(value: string): string {
  return value.slice(0, 10);
}

/** Ganze Tage von `from` bis `to` (ISO-Daten, ohne Zeitzone). */
export function daysBetween(from: string, to: string): number {
  const [fy, fm, fd] = isoDay(from).split("-").map(Number);
  const [ty, tm, td] = isoDay(to).split("-").map(Number);
  return Math.round((Date.UTC(ty, tm - 1, td) - Date.UTC(fy, fm - 1, fd)) / 86_400_000);
}

/** Zustand einer Person: erledigt/abgebrochen, «öffnet später» (Abgabefeld noch zu), überfällig, offen. */
export function memberState(member: TodoCollectiveMember, today: string): MemberState {
  const code = member.todo_status_code ?? "open";
  if (code === "done") return "done";
  if (code === "cancelled") return "cancelled";
  if (member.opens_on && isoDay(member.opens_on) > today) return "later";
  if (member.due && isoDay(member.due) < today) return "overdue";
  return code === "in_progress" ? "in_progress" : "open";
}

/** Zahlen für Filter und Kennzahlen. «Offen» zählt Überfällige mit, nicht aber «öffnet später». */
export function memberCounts(members: TodoCollectiveMember[], today: string) {
  const counts = { all: members.length, open: 0, overdue: 0, later: 0, done: 0, completed: 0 };
  for (const member of members) {
    const state = memberState(member, today);
    if (state === "done" || state === "cancelled") {
      counts.done++;
      if (state === "done") counts.completed++;
    } else if (state === "later") counts.later++;
    else {
      counts.open++;
      if (state === "overdue") counts.overdue++;
    }
  }
  return counts;
}

export function matchesFilter(member: TodoCollectiveMember, filter: MemberFilter, today: string): boolean {
  if (filter === "all") return true;
  const state = memberState(member, today);
  if (filter === "done") return state === "done" || state === "cancelled";
  if (filter === "later") return state === "later";
  if (filter === "overdue") return state === "overdue";
  return state === "open" || state === "in_progress" || state === "overdue";
}

/** Nächste Frist einer offenen Person (heute oder später), für die Kennzahl. */
export function nextMemberDue(members: TodoCollectiveMember[], today: string): TodoCollectiveMember | null {
  let next: TodoCollectiveMember | null = null;
  for (const member of members) {
    const state = memberState(member, today);
    if (!member.due || (state !== "open" && state !== "in_progress")) continue;
    if (isoDay(member.due) < today) continue;
    if (!next || isoDay(member.due) < isoDay(next.due ?? "")) next = member;
  }
  return next;
}

/** Kennzahlen: Erledigt x von y, Überfällig, Nächste Frist. */
export function CollectiveKpis({ members, today, fallbackDue }: {
  members: TodoCollectiveMember[];
  today: string;
  /** Frist der Sammelpendenz, falls keine Person eine eigene hat */
  fallbackDue: string | null;
}) {
  const t = useTranslations("todosCollective");
  const counts = memberCounts(members, today);
  const overdueDays = members
    .filter((member) => memberState(member, today) === "overdue" && member.due)
    .map((member) => daysBetween(member.due as string, today));
  const longest = overdueDays.length > 0 ? Math.max(...overdueDays) : 0;
  const next = nextMemberDue(members, today);
  const nextDue = next?.due ?? (fallbackDue && isoDay(fallbackDue) >= today && counts.open > 0 ? fallbackDue : null);
  const inDays = nextDue ? daysBetween(today, nextDue) : 0;
  return (
    <div className="todo-coll-kpis">
      <StatTile label={t("kpi.done")} value={<TodoCollectiveProgress done={counts.completed} total={counts.all} size="large" />} />
      <StatTile
        label={t("kpi.overdue")}
        value={<span className={counts.overdue > 0 ? "todo-coll-over" : undefined}>{counts.overdue}</span>}
        hint={counts.overdue > 0 ? t("kpi.overdueSince", { count: longest }) : t("kpi.overdueNone")}
      />
      <StatTile
        label={t("kpi.nextDue")}
        value={nextDue ? formatDate(nextDue) : "–" /* i18n-ok: Platzhalter-Strich */}
        hint={nextDue ? (next?.name ? t("kpi.nextDueWho", { name: next.name, count: inDays }) : t("kpi.nextDueIn", { count: inDays })) : undefined}
      />
    </div>
  );
}

/** Bussen-Einstellung der Sammelpendenz (GET /protocol-todos/{id}/fine), nur bei sichtbaren Bussen. */
export function useCollectiveFine(todoId: string, enabled: boolean): TodoFineEvaluation | null {
  const [evaluation, setEvaluation] = useState<TodoFineEvaluation | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    browserApiFetch<TodoFineEvaluation>(`/api/protocol-todos/${todoId}/fine`)
      .then((loaded) => { if (!cancelled) setEvaluation(loaded); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [todoId, enabled]);
  return evaluation;
}

/** Eingefrorene Bussen der Personen (offen oder einkassiert) aus GET /api/todo-fines. Ohne
 *  reports.personal liefert das Backend nur die eigenen - die Zahl ist dann eine Untergrenze. */
function useFrozenFineCount(memberIds: string[], enabled: boolean): number | null {
  const [count, setCount] = useState<number | null>(null);
  const key = memberIds.join(",");
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const ids = new Set(key.split(",").filter(Boolean));
    browserApiFetch<TodoFineListItem[]>("/api/todo-fines")
      .then((items) => {
        if (cancelled) return;
        setCount((items ?? []).filter((item) => item.todo_id && ids.has(item.todo_id) && (item.status === "pending" || item.status === "collected")).length);
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [key, enabled]);
  return count;
}

/**
 * Bussen-Zusammenfassung (Nutzerentscheid 2, 12.12.2026): das heutige Modell bleibt (Abschnitt
 * «Busse» mit Regel, Fixbetrag, Tarifen darunter); davor eine Zeile in Klartext und ein Schalter, der
 * nur «automatisch» oder «keine Busse» bedeutet. Der Schalter erscheint nur mit Kassenrecht.
 */
export function CollectiveFineSummary({ evaluation, members, switchOn, onSwitch, canSwitch }: {
  evaluation: TodoFineEvaluation;
  members: TodoCollectiveMember[];
  /** Zustand des Schalters (gespeichert oder im Dialog geändert) */
  switchOn: boolean;
  onSwitch: (on: boolean) => void;
  canSwitch: boolean;
}) {
  const t = useTranslations("todosCollective");
  const locale = useLocale();
  const running = members.filter((member) => member.fine_running).length;
  const frozen = useFrozenFineCount(members.map((member) => member.todo_id), true);
  const currency = evaluation.currency ?? "";
  let mode: string;
  if (!switchOn) mode = t("fine.modeNone");
  else if (evaluation.fine_mode === "fixed" && evaluation.fine_fixed_amount != null) mode = t("fine.modeFixed", { amount: formatMoney(evaluation.fine_fixed_amount, currency, locale, { currencyFirst: true }) });
  else if (evaluation.fine_mode === "rule" && evaluation.rule_name) mode = t("fine.modeRule", { name: evaluation.rule_name });
  else if (evaluation.fine_mode !== "none" && evaluation.rule_name) mode = t("fine.modeAutoRule", { name: evaluation.rule_name });
  else mode = t("fine.modeAuto");
  return (
    <div className="todo-coll-fine">
      <p className="todo-coll-fine-line">
        <strong>{t("fine.lineLabel")}</strong> {mode}
        {switchOn ? <> · {t("fine.running", { count: running })}{frozen !== null ? <> · {t("fine.frozen", { count: frozen })}</> : null}</> : null}
      </p>
      {canSwitch ? (
        <Switch
          checked={switchOn}
          onChange={onSwitch}
          label={t("fine.switchLabel")}
          help={switchOn ? t("fine.switchOnHelp") : t("fine.switchOffHelp")}
        />
      ) : null}
    </div>
  );
}

type Translate = ReturnType<typeof useTranslations>;

/** Offene Person (Status offen/in Arbeit): «Erinnern» und «Frist ändern» nur für sie. */
export function memberIsOpen(member: TodoCollectiveMember): boolean {
  return !CLOSED.has(member.todo_status_code ?? "open");
}

function apiCode(error: unknown): { code?: string; retryAt?: string } {
  if (!(error instanceof ApiError)) return {};
  const detail = error.detail as { code?: unknown; retry_at?: unknown } | undefined;
  return {
    code: typeof detail?.code === "string" ? detail.code : undefined,
    retryAt: typeof detail?.retry_at === "string" ? detail.retry_at : undefined,
  };
}

/**
 * «Erinnern» (1.16 T1, Entscheid 8): POST /api/protocol-todos/{id}/remind mit festem Text. An der
 * Pendenz einer Person erinnert es diese Person, an der Sammelpendenz alle Offenen, an einer
 * gewöhnlichen Pendenz ihre Verantwortlichen. Meldet das Ergebnis als Toast und liefert die Antwort.
 */
export function useTodoReminder() {
  const t = useTranslations("todosCollective");
  const locale = useLocale();
  const showToast = useToast();
  /** `selection` (1.18, Popover «Erinnerung senden»): nur diese Personen; `names` für die Meldung. */
  return async (todoId: string, selection?: { participantIds: string[]; names: string[] }): Promise<TodoReminderResult | null> => {
    try {
      const result = await browserApiFetch<TodoReminderResult>(`/api/protocol-todos/${todoId}/remind`, {
        method: "POST",
        ...(selection ? { body: JSON.stringify({ participant_ids: selection.participantIds }) } : {}),
      });
      const skipped = result.too_soon + result.limited;
      showToast(skipped > 0
        ? t("remind.sentPartly", { count: result.reminded, skipped })
        : selection && selection.names.length > 0 && result.reminded === selection.names.length
          ? t("remind.sentTo", { names: selection.names.join(", ") })
          : t("remind.sent", { count: result.reminded }), "success");
      return result;
    } catch (error) {
      const { code, retryAt } = apiCode(error);
      const at = retryAt ? formatDateTime(retryAt, locale) : "";
      if (code === "todo_reminder_too_soon") showToast(t("remind.tooSoon", { date: at }), "info");
      else if (code === "todo_reminder_limit") showToast(t("remind.limit", { date: at }), "error");
      else if (code === "todo_reminder_nobody") showToast(t("remind.nobody"), "info");
      else if (code === "todo_reminder_not_released") showToast(t("remind.notReleased"), "info");
      else showToast(t("remind.failed"), "error");
      return null;
    }
  };
}

/**
 * «Frist ändern» je Person (1.16 T1, Entscheid 9): nur ein Datum, PUT /api/protocol-todos/{id}/own-due.
 * «Gemeinsame Frist verwenden» setzt die Person zurück (due_date null). Antwort: die Sammelpendenz.
 */
export function CollectiveOwnDueModal({ member, onClose, onSaved }: {
  member: TodoCollectiveMember;
  onClose: () => void;
  onSaved: (todo: TodoListItem) => void;
}) {
  const t = useTranslations("todosCollective");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const [date, setDate] = useState<string | null>(member.due ? member.due.slice(0, 10) : null);
  const [busy, setBusy] = useState(false);
  const name = member.name ?? "?";

  async function submit(dueDate: string | null) {
    setBusy(true);
    try {
      const updated = await browserApiFetch<TodoListItem>(`/api/protocol-todos/${member.todo_id}/own-due`, {
        method: "PUT",
        body: JSON.stringify({ due_date: dueDate }),
      });
      onSaved(updated);
    } catch (error) {
      const { code } = apiCode(error);
      showToast(code && t.has(`ownDue.errors.${code}`) ? t(`ownDue.errors.${code}`) : t("ownDue.failed"), "error");
    } finally { setBusy(false); }
  }

  return <Modal
    open
    size="s"
    icon="calendar"
    title={t("ownDue.title", { name })}
    onClose={() => { if (!busy) onClose(); }}
    footerStart={member.due_is_own ? <button type="button" className="button-ghost" disabled={busy} onClick={() => void submit(null)}>{t("ownDue.reset")}</button> : undefined}
    footer={<div className="modal-footer-actions">
      <button type="button" className="button-secondary" disabled={busy} onClick={onClose}>{tCommon("cancel")}</button>
      <button type="button" className="button-primary" disabled={busy || !date} onClick={() => void submit(date)}>{t("ownDue.save")}</button>
    </div>}
  >
    <label className="field-stack">
      <span className="field-label">{t("ownDue.label")}</span>
      <DateInput value={date ?? ""} onChange={(value) => setDate(value || null)} aria-label={t("ownDue.label")} />
    </label>
    <small className="field-help">{t("ownDue.help")}</small>
  </Modal>;
}

/** Kleine Glocke vor der Zeile «erinnert …» in der Personenspalte (Design «Sammelpendenz Personen»). */
function ReminderBellIcon() {
  return (
    <svg className="todo-coll-rem-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 16.5V11a6 6 0 0112 0v5.5l1.5 2h-15z" />
      <path d="M10 20.5a2 2 0 004 0" />
    </svg>
  );
}

function statusBadge(state: MemberState, t: Translate) {
  if (state === "done") return <Badge variant="success">{t("status.done")}</Badge>;
  if (state === "cancelled") return <Badge variant="neutral">{t("status.cancelled")}</Badge>;
  if (state === "in_progress") return <Badge variant="info" dot>{t("status.inProgress")}</Badge>;
  if (state === "later") return <Badge variant="neutral">{t("status.later")}</Badge>;
  return <Badge variant="neutral">{t("status.open")}</Badge>;
}

function DueCell({ member, state, today, fallbackLabel, submission, t }: {
  member: TodoCollectiveMember;
  state: MemberState;
  today: string;
  fallbackLabel: string;
  submission: boolean;
  t: Translate;
}) {
  if (state === "done" || state === "cancelled") {
    if (state === "done" && member.completed_at) {
      return <span className="muted num">{submission ? t("due.submittedOn", { date: formatTimestampDate(member.completed_at) }) : t("due.doneOn", { date: formatTimestampDate(member.completed_at) })}</span>;
    }
    return <span className="muted">–</span>; /* i18n-ok: Platzhalter-Strich */
  }
  if (!member.due) return <span className="muted">{fallbackLabel}</span>;
  if (state === "later") {
    return <span className="todo-coll-due">
      <span className="muted num">{formatDate(member.due)}</span>
      {member.opens_on ? <span className="todo-coll-due-sub">{t("due.opensOn", { date: formatDate(member.opens_on) })}</span> : null}
    </span>;
  }
  const days = daysBetween(today, member.due);
  const sub = days < 0 ? t("due.overdueSince", { count: -days }) : days === 0 ? t("due.today") : t("due.inDays", { count: days });
  const tone = days < 0 ? "todo-coll-over" : days <= SOON_DAYS ? "todo-coll-soon" : "muted";
  return <span className="todo-coll-due">
    <strong className="num">{formatDate(member.due)}</strong>
    <span className={`todo-coll-due-sub ${tone}`}>{sub}</span>
    {member.due_is_own ? <span className="todo-coll-due-sub muted">{t("due.own")}</span> : null}
  </span>;
}

/**
 * Personentabelle: Person | Anlass | Pendenz | Frist | Busse | Aktionen. «Anlass» nur bei einer
 * Termin-/Listen-Abgabe, «Busse» mit Beträgen nur mit Kassen-/Berichtsrecht (Entscheid 9) - sonst das
 * Badge «Busse läuft» neben dem Status. Bei ausgeschalteten Bussen (fine_running null) keine Spur.
 */
export function CollectiveMembersTable({ members, today, fallbackDueLabel, submission, showAmounts, currency, actionsFor, emptyText }: {
  members: TodoCollectiveMember[];
  today: string;
  fallbackDueLabel: string;
  /** Personen einer Abgabe: «eingereicht» statt «erledigt» */
  submission: boolean;
  /** Spalte «Busse» mit Beträgen (Kassen-/Berichtsrecht) */
  showAmounts: boolean;
  currency: string;
  actionsFor: (member: TodoCollectiveMember) => ActionMenuItem[];
  emptyText: string | null;
}) {
  const t = useTranslations("todosCollective");
  const locale = useLocale();
  const withOccasion = members.some((member) => member.occasion_title);
  const finesTracked = members.some((member) => member.fine_running != null);
  const fineColumn = finesTracked && showAmounts;
  const anyActions = members.some((member) => actionsFor(member).length > 0);
  const columns: DataTableColumn[] = [
    { key: "person", label: t("col.person") },
    ...(withOccasion ? [{ key: "occasion", label: t("col.occasion") }] : []),
    { key: "status", label: t("col.status") },
    { key: "due", label: t("col.due") },
    ...(fineColumn ? [{ key: "fine", label: t("col.fine") }] : []),
    ...(anyActions ? [{ key: "actions", label: t("col.actions"), header: <span className="visually-hidden">{t("col.actions")}</span> }] : []),
  ];
  return (
    <DataTable columns={columns} density="compact" className="todo-coll-table" emptyMessage={emptyText ?? undefined}>
      {emptyText ? null : members.map((member) => {
        const state = memberState(member, today);
        const name = member.name ?? "?";
        const items = anyActions ? actionsFor(member) : [];
        return (
          <tr key={member.todo_id} className={state === "done" || state === "cancelled" ? "todo-coll-row-closed" : undefined}>
            <td><span className="todo-coll-person"><TodoAvatar person={member.participant_id ? { id: member.participant_id, name } : null} size="sm" />
              <span className="todo-coll-person-text">{name}
                {member.element_label ? <span className="todo-coll-due-sub muted">{member.element_label}</span> : null}
                {member.last_reminded_at ? <span className="todo-coll-rem"><ReminderBellIcon />{member.last_reminded_by
                  ? t("lastReminded", { date: formatTimestampDate(member.last_reminded_at), name: member.last_reminded_by })
                  : t("lastRemindedNoName", { date: formatTimestampDate(member.last_reminded_at) })}</span> : null}
              </span>
            </span></td>
            {withOccasion ? <td>
              {member.occasion_title ? <span className="todo-coll-occasion">
                <span>{member.occasion_title}</span>
                {member.occasion_date ? <span className="todo-coll-due-sub muted num">{formatDate(member.occasion_date)}</span> : null}
              </span> : <span className="muted">–</span> /* i18n-ok: Platzhalter-Strich */}
            </td> : null}
            <td><span className="todo-coll-status">
              {statusBadge(state, t)}
              {member.fine_running && !fineColumn && !CLOSED.has(member.todo_status_code ?? "") ? <Badge variant="danger">{t("fine.runningBadge")}</Badge> : null}
            </span></td>
            <td><DueCell member={member} state={state} today={today} fallbackLabel={fallbackDueLabel} submission={submission} t={t} /></td>
            {fineColumn ? <td>
              {member.fine_running
                ? <Badge variant="danger">{member.fine_running_amount != null
                  ? t("fine.runningAmount", { amount: formatMoney(member.fine_running_amount, currency, locale, { currencyFirst: true }) })
                  : t("fine.runningBadge")}</Badge>
                : <span className="muted">–</span> /* i18n-ok: Platzhalter-Strich */}
            </td> : null}
            {anyActions ? <td className="todo-coll-actions">
              {items.length > 0 ? <ActionMenu items={items} ariaLabel={t("actionsFor", { name })} triggerClassName="button-icon-soft-sm" /> : null}
            </td> : null}
          </tr>
        );
      })}
    </DataTable>
  );
}
