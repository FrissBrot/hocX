"use client";

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Popover } from "@/components/ui/popover";
import { LoadState } from "@/components/ui/load-state";
import { TodoAvatar } from "@/components/todos/todo-overview-parts";
import { useTodoReminder } from "@/components/todos/todo-collective-members";
import { browserApiFetch } from "@/lib/api/client";
import { formatTimestampDate, formatDate, formatTime } from "@/lib/utils/format";
import type { TodoReminderRecipient, TodoReminderStatus } from "@/types/api";

// «Erinnern» im Pendenz-Popup (1.18, Design «Pendenz Erinnern»): Knopf neben dem Stand der Frist,
// darunter die letzte Erinnerung; das Popover «Erinnerung senden» zeigt je Person die Kanäle nach
// ihren Benachrichtigungs-Einstellungen, die feste Nachricht und sendet an die gewählten Personen
// (POST /remind mit participant_ids). Regeln (fester Text, einmal in 24 Stunden je Person, 200 je
// Organisation und Tag, nie an sich selbst) prüft das Backend (todo_reminder_service).

function localDay(iso: string): string {
  const date = new Date(iso);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function dayOffset(iso: string, now: Date): number {
  const start = (value: Date) => new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
  return Math.round((start(new Date(iso)) - start(now)) / 86400000);
}

type Props = {
  todoId: string;
  task: string;
  /** Frist (ISO-Datum) für den Text der Nachricht, sonst null */
  dueDate: string | null;
  overdue: boolean;
  /** Stand der Frist («Überfällig seit …», «Fällig in …»), links neben dem Knopf */
  statusText?: ReactNode;
  /** Dialog beschäftigt (Speichern, Einsammeln) */
  disabled?: boolean;
};

export function TodoReminderControl({ todoId, task, dueDate, overdue, statusText = null, disabled = false }: Props) {
  const t = useTranslations("todosCollective");
  const locale = useLocale();
  const remind = useTodoReminder();
  const [status, setStatus] = useState<TodoReminderStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [sending, setSending] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const load = useCallback(() => {
    setFailed(false);
    return browserApiFetch<TodoReminderStatus>(`/api/protocol-todos/${todoId}/reminder`)
      .then((loaded) => {
        setStatus(loaded);
        return loaded;
      })
      .catch(() => {
        setFailed(true);
        return null;
      });
  }, [todoId]);

  useEffect(() => {
    void load();
  }, [load]);

  const recipients = status?.recipients ?? [];
  const available = recipients.filter((person) => person.available);
  const waiting = recipients.filter((person) => !person.is_self && person.channels.length > 0 && person.retry_at);
  // Alle, die eine Erinnerung erreichen würde, sind in den letzten 24 Stunden schon erinnert
  const blocked = !!status && available.length === 0 && waiting.length > 0;
  const now = new Date();
  const lastAt = status?.last_reminded_at ?? null;
  const lastToday = !!lastAt && localDay(lastAt) === localDay(now.toISOString());
  const nextRetry = waiting.map((person) => person.retry_at as string).sort()[0] ?? null;

  function retryText(iso: string): string {
    const offset = dayOffset(iso, now);
    const time = formatTime(iso, locale);
    if (offset <= 0) return t("reminder.retryToday", { time });
    if (offset === 1) return t("reminder.retryTomorrow", { time });
    return t("reminder.retryOn", { date: formatTimestampDate(iso), time });
  }

  function lastLine(): string | null {
    if (!status || !lastAt) return null;
    const when = lastToday ? t("reminder.whenToday", { time: formatTime(lastAt, locale) }) : formatTimestampDate(lastAt);
    if (blocked && nextRetry) {
      const by = status.last_reminded_by_self ? t("reminder.byYou", { when }) : status.last_reminded_by ? t("reminder.byName", { when, name: status.last_reminded_by }) : when;
      return t("reminder.blockedLine", { by, retry: retryText(nextRetry) });
    }
    if (lastToday) {
      return status.last_reminded_names.length > 0
        ? t("reminder.todayLine", { time: formatTime(lastAt, locale), names: status.last_reminded_names.join(", ") })
        : t("reminder.todayLineNoNames", { time: formatTime(lastAt, locale) });
    }
    return t("reminder.lastLine", { date: formatTimestampDate(lastAt) });
  }

  function openPopover() {
    setSelected(new Set(available.map((person) => person.participant_id)));
    setOpen(true);
    // Stand frisch laden (eine andere Person kann inzwischen erinnert haben)
    void load().then((loaded) => {
      if (loaded) setSelected(new Set(loaded.recipients.filter((person) => person.available).map((person) => person.participant_id)));
    });
  }

  async function send() {
    const chosen = recipients.filter((person) => person.available && selected.has(person.participant_id));
    if (chosen.length === 0) return;
    setSending(true);
    try {
      const result = await remind(todoId, { participantIds: chosen.map((person) => person.participant_id), names: chosen.map((person) => person.name) });
      if (result) setOpen(false);
      await load();
    } finally {
      setSending(false);
    }
  }

  function personNote(person: TodoReminderRecipient): string {
    if (person.is_self) return "";
    if (person.channels.length === 0) return t("reminder.noChannel");
    if (!person.available && person.retry_at) return retryText(person.retry_at);
    return person.channels.map((channel) => t(channel === "email" ? "reminder.channelEmail" : "reminder.channelApp")).join(", ");
  }

  const message = dueDate
    ? t(overdue ? "reminder.messageOverdue" : "reminder.messageDue", { task, date: formatDate(dueDate) })
    : t("reminder.messageNoDue", { task });
  const count = recipients.filter((person) => person.available && selected.has(person.participant_id)).length;
  const line = lastLine();
  const notReleased = status?.released === false;
  const buttonDisabled = disabled || sending || notReleased || (!!status && available.length === 0);

  return (
    <>
      <div className="todo-edit-due-status">
      {statusText}
      <button
        ref={triggerRef}
        type="button"
        className="button-secondary todo-reminder-trigger"
        data-help-id="todos.remind"
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={buttonDisabled}
        title={notReleased ? t("remind.notReleased") : status && available.length === 0 && !blocked ? t("remind.nobody") : undefined}
        onClick={() => (open ? setOpen(false) : openPopover())}
      >
        <BellIcon />
        {blocked ? (lastToday ? t("reminder.doneToday") : t("reminder.done")) : t("action.remind")}
      </button>
      </div>
      {line ? (
        <small className="todo-reminder-last">
          <BellIcon />
          {line}
        </small>
      ) : null}
      <Popover open={open} onOpenChange={setOpen} anchorRef={triggerRef} align="end" role="dialog" label={t("reminder.title")} className="todo-reminder-popover">
        <div className="todo-reminder-panel">
          <h3 className="todo-reminder-title"><BellIcon />{t("reminder.title")}</h3>
          {failed && !status ? (
            <LoadState failed onRetry={() => void load()} />
          ) : (
            <div className="todo-reminder-people" role="group" aria-label={t("reminder.peopleLabel")}>
              {recipients.map((person) => (
                <label key={person.participant_id} className={`checkbox-row todo-reminder-person${person.available ? "" : " todo-reminder-person-off"}`}>
                  <input
                    type="checkbox"
                    checked={person.available && selected.has(person.participant_id)}
                    disabled={!person.available || sending}
                    onChange={(event) =>
                      setSelected((current) => {
                        const next = new Set(current);
                        if (event.target.checked) next.add(person.participant_id);
                        else next.delete(person.participant_id);
                        return next;
                      })
                    }
                  />
                  <TodoAvatar person={{ id: person.participant_id, name: person.name }} size="sm" />
                  <span className="todo-reminder-name">{person.is_self ? t("reminder.you", { name: person.name }) : person.name}</span>
                  <small className="todo-reminder-note">{personNote(person)}</small>
                </label>
              ))}
            </div>
          )}
          <div className="todo-reminder-message">
            <small>{t("reminder.messageLabel")}</small>
            <span>{message}</span>
          </div>
          <p className="todo-reminder-rule"><InfoIcon />{t("remind.hint")}</p>
          <div className="todo-reminder-actions">
            <button type="button" className="button-ghost" onClick={() => setOpen(false)}>{t("reminder.cancel")}</button>
            <button type="button" className="button-primary" disabled={count === 0 || sending} onClick={() => void send()}>
              <SendIcon />
              {t("reminder.send", { count })}
            </button>
          </div>
        </div>
      </Popover>
    </>
  );
}

function BellIcon() {
  return (
    <svg className="todo-reminder-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 16.5V11a6 6 0 0112 0v5.5l1.5 2h-15z" />
      <path d="M10 20.5a2 2 0 004 0" />
    </svg>
  );
}

function InfoIcon() {
  return (
    <svg className="todo-reminder-icon todo-reminder-rule-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5" />
      <circle cx="12" cy="8" r=".6" fill="currentColor" />
    </svg>
  );
}

function SendIcon() {
  return (
    <svg className="todo-reminder-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20.5 3.5L10 14M20.5 3.5l-6.5 17-4-6.5-6.5-4z" />
    </svg>
  );
}
