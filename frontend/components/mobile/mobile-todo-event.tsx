"use client";

import "@/app/styles/todos-own.css";

import { useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { bundleProgress, type TodoEventBundle } from "@/components/todos/todo-event-group";
import { useEventBundleTitle } from "@/components/todos/todo-event-parts";
import { formatDate } from "@/lib/utils/format";

/**
 * Termin-Kopf in der mobilen Pendenzenliste (1.18): wie die Sammelpendenz (Design s7) mit Pfeil zum
 * Auf-/Zuklappen; darunter stehen die Pendenzen des Termins als normale Zeilen.
 */
export function MobileTodoEventHead({ bundle, expanded, onToggle }: { bundle: TodoEventBundle; expanded: boolean; onToggle: () => void }) {
  const t = useTranslations("todos");
  const title = useEventBundleTitle()(bundle);
  const { done, total } = bundleProgress(bundle);
  const label = expanded ? t("eventGroup.hide", { title }) : t("eventGroup.show", { title });
  return (
    <div className="mobile-todo-row todos-own-event-head" data-testid="todo-event-head">
      <button type="button" className={`todos-own-expand${expanded ? " todos-own-expand-open" : ""}`} aria-expanded={expanded} aria-label={label} title={label} onClick={onToggle}>
        <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} />
      </button>
      <div className="mobile-todo-row-main todos-own-event-main">
        <span className="mobile-todo-row-title">{title}</span>
        <span className="mobile-todo-row-meta">
          <span>{t("eventGroup.sourceLine")}</span>
          {bundle.event.visible && bundle.event.event_date ? <span>{formatDate(bundle.event.event_date)}</span> : null}
          <span className="mobile-status-pill">{t("collective.progress", { done, total })}</span>
        </span>
      </div>
    </div>
  );
}
