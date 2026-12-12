"use client";

import { type ReactNode, useId } from "react";
import { useTranslations } from "next-intl";

import type { TodoCollectiveMember, TodoListItem } from "@/types/api";

// Leichte Bausteine der Sammelpendenz (1.14) für Liste, Board, Mobile und Dialoge - bewusst ohne
// Modal/Editor-Abhängigkeiten, damit die Routen-Bundles klein bleiben (Bundle-Budget). Der Dialog
// selbst liegt in todo-collective.tsx und wird erst beim Öffnen geladen.

export type CompletionMode = "shared" | "individual";

export function isCollectiveParent(todo: Pick<TodoListItem, "completion_mode">): boolean {
  return todo.completion_mode === "individual";
}

export function isCollectiveChild(todo: Pick<TodoListItem, "parent_id">): boolean {
  return !!todo.parent_id;
}

export const CLOSED = new Set(["done", "cancelled"]);

/** Zahlen einer Sammelpendenz aus der Personenliste (nach Hinzufügen/Entfernen ohne Neuladen). */
export function collectiveCounts(members: TodoCollectiveMember[]) {
  const counts = { total: members.length, done: 0, inProgress: 0, open: 0, closed: 0 };
  members.forEach((member) => {
    const code = member.todo_status_code ?? "open";
    if (code === "done") counts.done++;
    else if (code === "in_progress") counts.inProgress++;
    else if (code === "open") counts.open++;
    if (CLOSED.has(code)) counts.closed++;
  });
  return counts;
}

/** Status der Eltern-Pendenz wie der Datenbank-Trigger (Migration 0960), für die Anzeige nach dem
 * Entfernen einer Person (die Antwort enthält die Eltern-Pendenz dann nicht). */
export function collectiveStatusCode(members: TodoCollectiveMember[], current: string | null): string | null {
  if (members.length === 0) return current;
  const counts = collectiveCounts(members);
  if (counts.closed === counts.total) return counts.done > 0 ? "done" : "cancelled";
  return counts.done + counts.inProgress > 0 ? "in_progress" : "open";
}

/** «3 von 8» als kleiner Fortschrittsbalken (Liste, Dialog). */
export function TodoCollectiveProgress({ done, total, size = "row" }: { done: number; total: number; size?: "row" | "large" }) {
  const t = useTranslations("todos.collective");
  const percent = total > 0 ? Math.round((done / total) * 100) : 0;
  return (
    <span className={`todo-collective-progress todo-collective-progress-${size}`} role="img" aria-label={t("progressAria", { done, total })}>
      <span className="todo-collective-progress-text" aria-hidden="true">{t("progress", { done, total })}</span>
      <span className="todo-collective-progress-bar" aria-hidden="true">
        <progress className="todo-collective-progress-meter" max={100} value={percent} />
      </span>
    </span>
  );
}

/** Wahl «Jede Person einzeln» / «Gemeinsam eine Pendenz» (Erstellen und Bearbeiten).
 * `columns`: beide Karten nebeneinander (Dialog «Neue Pendenz», Stil in todos-create.css);
 * `note`: Erklärsatz unter der Wahl, als Beschreibung der Gruppe vorgelesen. */
export function TodoCollectiveModeChoice({ value, onChange, disabled = false, columns = false, note }: {
  value: CompletionMode;
  onChange: (mode: CompletionMode) => void;
  disabled?: boolean;
  columns?: boolean;
  note?: ReactNode;
}) {
  const t = useTranslations("todos.collective");
  const labelId = useId();
  const noteId = useId();
  const name = useId();
  const options: { mode: CompletionMode; label: string; help: string }[] = [
    { mode: "individual", label: t("modeIndividual"), help: t("modeIndividualHelp") },
    { mode: "shared", label: t("modeShared"), help: t("modeSharedHelp") },
  ];
  return (
    <div className="field-stack">
      <span className="field-label" id={labelId}>{t("modeLabel")}</span>
      <div className={`todo-collective-modes${columns ? " todo-collective-modes-columns" : ""}`} role="radiogroup" aria-labelledby={labelId} aria-describedby={note ? noteId : undefined}>
        {options.map((option) => (
          <label key={option.mode} className={`todo-collective-mode${value === option.mode ? " todo-collective-mode-on" : ""}`}>
            <input type="radio" name={name} className="todo-collective-mode-input" checked={value === option.mode} disabled={disabled} onChange={() => onChange(option.mode)} />
            <span className="todo-collective-mode-text">
              <strong>{option.label}</strong>
              <small>{option.help}</small>
            </span>
          </label>
        ))}
      </div>
      {note ? <p className="field-help todo-collective-mode-note" id={noteId}>{note}</p> : null}
    </div>
  );
}
