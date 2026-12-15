"use client";

import { useTranslations } from "next-intl";

import { TodoCollectiveProgress } from "@/components/todos/todo-collective-parts";
import { bundleProgress, type TodoEventBundle } from "@/components/todos/todo-event-group";
import { TodoAvatar } from "@/components/todos/todo-overview-parts";
import { dueInfo, dueMainLabel, dueSubLabel, todoAssignees } from "@/components/todos/todo-overview-utils";
import { formatDate } from "@/lib/utils/format";

// Termin-Kopf der Pendenzenliste (1.18): dieselben Bausteine wie die Sammelpendenz (Pfeil zum
// Auf-/Zuklappen, Avatare, Fortschritt), darunter stehen die Pendenzen als normale Zeilen.

/** Titel des Kopfs: Termin, oder neutral, wenn die Person den Termin nicht sehen darf. */
export function useEventBundleTitle() {
  const t = useTranslations("todos.eventGroup");
  return (bundle: TodoEventBundle) => (bundle.event.visible && bundle.event.title ? bundle.event.title : t("hiddenTitle"));
}

export function TodoEventBundleRow({
  bundle,
  today,
  personal,
  nameById,
  expanded,
  onToggle,
}: {
  bundle: TodoEventBundle;
  today: string;
  /** «Meine Aufgaben»: ohne Spalte «Zugewiesen» */
  personal: boolean;
  nameById: Map<string, string>;
  expanded: boolean;
  onToggle: () => void;
}) {
  const t = useTranslations("todos");
  const titleOf = useEventBundleTitle();
  const title = titleOf(bundle);
  const { done, total } = bundleProgress(bundle);
  const info = dueInfo(bundle.lead, today);
  const sub = dueSubLabel(info, t);
  // Alle Personen der Pendenzen, je einmal
  const people = new Map<string, { id: string; name: string }>();
  bundle.todos.forEach((todo) => todoAssignees(todo, nameById).forEach((person) => people.set(person.id, person)));
  const avatars = [...people.values()];
  const toggleLabel = expanded ? t("eventGroup.hide", { title }) : t("eventGroup.show", { title });
  const progress = <TodoCollectiveProgress done={done} total={total} />;

  return (
    <tr className="todo-v2-row todo-v2-row-collective todo-event-head-row" data-testid="todo-event-head">
      <td className="todo-v2-check-cell">
        <button type="button" className="todo-collective-expand" aria-expanded={expanded} aria-label={toggleLabel} title={toggleLabel} onClick={onToggle}>
          <span className={`todo-collective-chevron${expanded ? " todo-collective-chevron-open" : ""}`} aria-hidden="true">›</span>
        </button>
      </td>
      <td className="todo-v2-task-cell">
        <div className="todo-v2-task-line">
          <span className={`todo-v2-task${bundle.event.visible ? "" : " todo-event-head-neutral"}`}>{title}</span>
        </div>
        <div className="todo-v2-source">
          <span className="todo-collective-source">{t("eventGroup.sourceLine")}</span>
          {bundle.event.visible && bundle.event.event_date ? <> · {formatDate(bundle.event.event_date)}</> : null}
          {" · "}
          {t("eventGroup.count", { count: total })}
          {personal ? <span className="todo-event-head-progress">{progress}</span> : null}
        </div>
      </td>
      {personal ? null : (
        <td className="todo-v2-assigned-cell">
          <span className="todo-collective-assigned">
            <span className="todo-v2-avatar-stack">
              {avatars.slice(0, 5).map((person) => <TodoAvatar key={person.id} person={person} />)}
              {avatars.length > 5 ? <span className="participant-avatar todo-v2-avatar todo-v2-avatar-md todo-collective-more" aria-hidden="true">+{avatars.length - 5}</span> : null} {/* i18n-ok: Zahl */}
            </span>
            {progress}
          </span>
        </td>
      )}
      <td className="todo-v2-due-cell">
        <span className={`todo-v2-due-main todo-v2-tone-${info.tone}`}>{dueMainLabel(info, t)}</span>
        {sub ? <span className={`todo-v2-due-sub todo-v2-tone-${info.tone}`}>{sub}</span> : null}
      </td>
    </tr>
  );
}
