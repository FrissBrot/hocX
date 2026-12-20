"use client";

import { useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { TodoCollectiveProgress } from "@/components/todos/todo-collective-parts";
import { bundleProgress, type TodoEventBundle } from "@/components/todos/todo-event-group";
import { dueInfo, dueMainLabel, dueSubLabel } from "@/components/todos/todo-overview-utils";
import { formatDate } from "@/lib/utils/format";
import type { TFunc } from "@/components/mobile/mobile-utils";

// Termin-Kopf der Pendenzenliste (1.18): dieselben Bausteine wie die Sammelpendenz (Pfeil zum
// Auf-/Zuklappen, Fortschritt), darunter stehen die Pendenzen als normale Zeilen.

/** Titel des Kopfs: Termin, oder neutral, wenn die Person den Termin nicht sehen darf. */
export function eventBundleTitle(bundle: TodoEventBundle, t: TFunc): string {
  return bundle.event.visible && bundle.event.title ? bundle.event.title : t("eventGroup.hiddenTitle");
}

export function TodoEventBundleRow({
  bundle,
  today,
  personal,
  expanded,
  onToggle,
}: {
  bundle: TodoEventBundle;
  today: string;
  /** «Meine Aufgaben»: ohne Spalte «Zugewiesen» */
  personal: boolean;
  expanded: boolean;
  onToggle: () => void;
}) {
  const t = useTranslations("todos");
  const title = eventBundleTitle(bundle, t);
  const { done, total } = bundleProgress(bundle);
  const info = dueInfo(bundle.lead, today);
  const sub = dueSubLabel(info, t);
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
          <span className="todo-event-source"><MobileIcon name="calendar" size={13} />{t("eventGroup.sourceLine")}</span>
          {bundle.event.visible && bundle.event.event_date ? <> · {formatDate(bundle.event.event_date)}</> : null}
          {" · "}
          {t("eventGroup.count", { count: total })}
          {personal ? <span className="todo-event-head-progress">{progress}</span> : null}
        </div>
      </td>
      {personal ? null : (
        // Personen stehen in den Zeilen darunter; im Kopf nur der Fortschritt
        <td className="todo-v2-assigned-cell">{progress}</td>
      )}
      <td className="todo-v2-due-cell">
        <span className={`todo-v2-due-main todo-v2-tone-${info.tone}`}>{dueMainLabel(info, t)}</span>
        {sub ? <span className={`todo-v2-due-sub todo-v2-tone-${info.tone}`}>{sub}</span> : null}
      </td>
    </tr>
  );
}
