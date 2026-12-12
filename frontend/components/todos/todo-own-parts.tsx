"use client";

import "@/app/styles/todos-own.css";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { useTodoFinesEnabled } from "@/lib/fines";
import { formatDate, formatMoney } from "@/lib/utils/format";
import type { TodoFineEvaluation, TodoListItem } from "@/types/api";

// Eigene Pendenz (Design «Pendenzen neu» s4/s7, Paket D 1.15): Bausteine für den Desktop-Dialog und
// das mobile Blatt einer Person - nur die Zahl der Sammelpendenz, die eigene Frist und die eigene Busse.

type TFunc = ReturnType<typeof useTranslations>;

/**
 * Busse der eigenen Pendenz (GET /protocol-todos/{id}/fine). Das Backend liefert Beträge nur für die
 * eigene Person (ohne reports.personal/Kassenrecht); ohne Recht oder bei ausgeschalteten Bussen
 * bleibt der Hinweis still weg - er ist nur eine Information.
 */
export function useOwnTodoFine(todoId: string, enabled: boolean): TodoFineEvaluation | null {
  const finesEnabled = useTodoFinesEnabled();
  const active = enabled && finesEnabled;
  const [evaluation, setEvaluation] = useState<TodoFineEvaluation | null>(null);
  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    browserApiFetch<TodoFineEvaluation>(`/api/protocol-todos/${todoId}/fine`)
      .then((loaded) => { if (!cancelled) setEvaluation(loaded ?? null); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [todoId, active]);
  return active ? evaluation : null;
}

type OwnFineText = { short: string; long: string; running: boolean };

/** Text der eigenen Busse: «CHF 10, falls die Datei nach dem 31.01. fehlt» bzw. laufend/festgehalten.
 *  Ohne Vorschau (keine Busse, keine Frist, keine Regel, nicht sichtbar): null. */
export function ownFineText(
  evaluation: TodoFineEvaluation | null,
  todo: Pick<TodoListItem, "submission_assignment_id">,
  t: TFunc,
  locale: string,
): OwnFineText | null {
  const preview = evaluation?.fine_preview;
  if (!evaluation || !preview || preview.amount <= 0) return null;
  const amount = formatMoney(preview.amount, evaluation.currency ?? "", locale, { currencyFirst: true });
  if (preview.state === "running") {
    const text = t("fineRunning", { amount });
    return { short: text, long: text, running: true };
  }
  if (preview.state === "frozen") {
    const text = t("fineFrozen", { amount });
    return { short: text, long: text, running: false };
  }
  const due = evaluation.due_date ? formatDate(evaluation.due_date).slice(0, 6) : null;
  if (!due) return { short: amount, long: amount, running: false };
  const long = todo.submission_assignment_id ? t("fineUpcomingFile", { amount, date: due }) : t("fineUpcoming", { amount, date: due });
  return { short: amount, long, running: false };
}

/** Kasten «Busse» in der Seitenleiste des Desktop-Dialogs (nur lesend). */
export function TodoOwnFineHint({ todo }: { todo: Pick<TodoListItem, "id" | "submission_assignment_id"> }) {
  const t = useTranslations("todosOwn");
  const locale = useLocale();
  const text = ownFineText(useOwnTodoFine(todo.id, true), todo, t, locale);
  if (!text) return null;
  return (
    <div className={`todos-own-fine${text.running ? " todos-own-fine-running" : ""}`} data-testid="todo-own-fine">
      <span className="field-label">{t("fineLabel")}</span>
      <span className="todos-own-fine-text">{text.long}</span>
    </div>
  );
}

/** «Wer sonst dabei ist, siehst du nicht – nur die Zahl.» (Entscheid 9.12.: keine Namen anderer) */
export function TodoOwnOnlyCount({ short = false }: { short?: boolean }) {
  const t = useTranslations("todosOwn");
  return (
    <span className="todos-own-anon">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" />
        <circle cx="12" cy="12" r="2.5" />
      </svg>
      {short ? t("onlyCountShort") : t("onlyCount")}
    </span>
  );
}
