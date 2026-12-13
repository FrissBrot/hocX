"use client";

import { useTranslations } from "next-intl";

import { dueInfo, type TodoDueInfo, type TodoDueTone } from "@/components/todos/todo-overview-utils";
import { ActionIcon } from "@/components/ui/action-icons";
import { formatDate } from "@/lib/utils/format";
import type { ProtocolTodo, TodoListItem } from "@/types/api";
import type { AssignmentVisibility } from "@/lib/participants/assignment-visibility";

// Darstellung der Pendenzen im Protokoll (Design «Termine, Listen & Pendenzen»): Fälligkeit
// farbig wie in der Pendenzen-Übersicht, Fortschritt, Initialen. Nur Anzeige.

type DueFields = Pick<ProtocolTodo, "due_date" | "due_marker" | "resolved_due_date" | "todo_status_code" | "submission_assignment_id">;

/** Gleiche Regel wie die Übersicht (dueInfo, SOON_DAYS): überfällig gegen heute, bald = 14 Tage. */
export function protocolTodoDue(todo: DueFields, today: string): TodoDueInfo {
  // Frisch gesetzte freie Daten haben lokal noch kein resolved_due_date
  const resolved = todo.resolved_due_date ?? todo.due_date ?? null;
  const item = {
    resolved_due_date: resolved,
    due_marker: todo.due_marker ?? null,
    submission_assignment_id: todo.submission_assignment_id ?? null,
    todo_status_code: todo.todo_status_code,
  } as unknown as TodoListItem;
  return dueInfo(item, today);
}

export function protocolTodoDueTone(todo: DueFields, today: string): TodoDueTone {
  return protocolTodoDue(todo, today).tone;
}

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Text des Fälligkeits-Badges (Entwurf): «Überfällig · TT.MM.», «Heute», «In N Tagen», sonst
 * der bisherige Menütext (Datum, Nächste Sitzung, Termin …). `t` = Namespace protocols.tables. */
export function todoDueBadgeLabel(info: TodoDueInfo, fallback: string, t: TFunc): string {
  if (info.days === null || !info.date) return fallback;
  if (info.tone === "overdue") return t("todoDueOverdueBadge", { date: formatDate(info.date).slice(0, 6) });
  if (info.tone === "soon") return info.days === 0 ? t("todoDueToday") : t("todoDueInDays", { count: info.days });
  return fallback;
}

export function todoDueTriggerClass(tone: TodoDueTone): string {
  if (tone === "overdue") return "todo-due-trigger todo-due-trigger-overdue";
  if (tone === "soon") return "todo-due-trigger todo-due-trigger-soon";
  return "todo-due-trigger";
}

/** Screenreader-Hinweis zur Farbe (Farbe ist nie die einzige Information). */
export function TodoDueToneHint({ tone }: { tone: TodoDueTone }) {
  const t = useTranslations("protocols.tables");
  if (tone !== "overdue" && tone !== "soon") return null;
  return <span className="visually-hidden">{tone === "overdue" ? t("todoOverdue") : t("todoDueSoon")}</span>;
}

export function personInitials(name: string | null | undefined): string {
  return String(name ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
}

export function TodoAssigneeAvatar({ name }: { name: string | null | undefined }) {
  const initials = personInitials(name);
  if (!initials) return null;
  return <span className="todo-assignee-avatar" aria-hidden="true">{initials}</span>;
}

/** Kopf des Pendenzen-Blocks: «X offen · Y erledigt» (Design «Pendenzen im Protokoll»: nur der Satz, kein Balken). */
export function TodoProgress({ done, total }: { done: number; total: number }) {
  const t = useTranslations("protocols.tables");
  if (!total) return null;
  return <p className="todo-progress">{t("todoSummary", { open: total - done, done })}</p>;
}

/** «Erledigt 08.12.» (lokales Datum des Abschlusses) - steht bei erledigten Pendenzen statt der Fälligkeit. */
export function todoDoneLabel(completedAt: string | null | undefined, t: TFunc): string | null {
  if (!completedAt) return null;
  const date = new Date(completedAt);
  if (Number.isNaN(date.getTime())) return null;
  const pad = (value: number) => String(value).padStart(2, "0");
  return t("todoDoneOn", { date: `${pad(date.getDate())}.${pad(date.getMonth() + 1)}.` });
}

/** Häkchen im runden Erledigt-Knopf (offen: leerer Kreis). */
export function TodoToggleMark({ done }: { done: boolean }) {
  return done ? <ActionIcon name="check" width={14} height={14} strokeWidth={2.5} /> : null;
}

/** Fälligkeits-Chip ohne Menü (statische Liste, erledigte Pendenzen): Kalender-Symbol + Text, Farbe nach Fälligkeit. */
export function TodoDueChip({ label, tone }: { label: string; tone: TodoDueTone }) {
  return (
    <span className={`todo-chip ${todoDueTriggerClass(tone)}`}>
      <TodoDueLeading tone={tone} />
      {label}
    </span>
  );
}

/** Vor dem Fälligkeitstext: Kalender-Symbol und Screenreader-Hinweis zur Farbe. */
export function TodoDueLeading({ tone }: { tone: TodoDueTone }) {
  return (
    <>
      <ActionIcon name="calendar" width={14} height={14} />
      <TodoDueToneHint tone={tone} />
    </>
  );
}

/** Papierkorb in der Zeile (Design «Pendenzen im Protokoll»: Löschen ruhiger, statt rotem Knopf «Löschen»). */
export function TodoDeleteButton({ onDelete }: { onDelete: () => void }) {
  const t = useTranslations("protocols.tables");
  return (
    <button type="button" className="button-ghost button-icon" aria-label={t("todoDelete")} title={t("todoDelete")} onClick={onDelete}>
      <ActionIcon name="delete" />
    </button>
  );
}

type LaterTodo = Pick<ProtocolTodo, "assigned_participant_id" | "assigned_participant_name" | "closed_in_protocol_id">;

/** Personen mit Pendenzen dieses Blocks, je Person einmal mit Anzahl - für den Hinweis «sieht …, sobald das
 * Protokoll abgeschlossen ist» (ein Hinweis je Block, AssignmentVisibilityBlockNote). */
export function todoLaterPeople(todos: LaterTodo[]): Array<{ id: string; name: string; count: number }> {
  const byId = new Map<string, { id: string; name: string; count: number }>();
  for (const todo of todos) {
    const id = todo.assigned_participant_id ? String(todo.assigned_participant_id) : "";
    if (!id || (todo.closed_in_protocol_id ?? null) !== null) continue;
    const entry = byId.get(id) ?? { id, name: todo.assigned_participant_name ?? "", count: 0 };
    entry.count += 1;
    byId.set(id, entry);
  }
  return Array.from(byId.values());
}

/** Person sieht die Pendenz erst nach dem Abschluss (Entwurf): kleines Uhr-Symbol im Personen-Chip. */
export function isLaterAssignee(visibility: Record<string, AssignmentVisibility>, id: string | number | null | undefined): boolean {
  if (!id) return false;
  const item = visibility[String(id)];
  return !!item && !item.can_see && item.reason === "draft_later";
}
