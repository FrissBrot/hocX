"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { DateInput } from "@/components/ui/date-input";
import { TimeInput } from "@/components/ui/time-input";
import { useToast } from "@/contexts/toast-context";
import type { CloseCheckFinding } from "@/lib/close-check/api";
import { formatDate } from "@/lib/utils/format";
import * as actions from "@/components/protocol/close-check/actions";
import type { CloseCheckController } from "@/components/protocol/close-check/use-close-check";

// Eine Karte des Abschluss-Checks (Dialog und Seitenbereich teilen sie): Art, Textausschnitt, ein Satz
// Begründung, ein Hauptknopf je Art, «Ignorieren» und Menü. Anlegen geschieht in der Karte (kein Dialog
// über dem Dialog); den vollen Dialog gibt es nur über «Zur Stelle springen».

export type CloseCheckHost = {
  protocolId: string;
  /** Zur Stelle springen (Dialog schliesst sich, Block wird hervorgehoben) */
  onJump?: (finding: CloseCheckFinding) => void;
  /** Etwas wurde angelegt oder geändert: Editor lädt Punkte, Pendenzen und Termine neu */
  onChanged?: () => void;
};

type Props = { finding: CloseCheckFinding; check: CloseCheckController; host: CloseCheckHost };

const KNOWN_RULES = new Set([
  "todo_no_due", "todo_no_assignee", "todo_due_past", "todo_assignee_absent", "todo_assignee_left", "todo_duplicate", "todos_not_discussed",
  "event_no_time", "event_overlap", "attendance_missing", "agenda_empty", "series_no_next_event", "reading_circle_empty",
  "person_not_in_circle", "attachment_missing", "placeholder_text", "contacts_in_text", "text_event", "text_todo", "text_confidential",
]);

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function CloseCheckCard({ finding, check, host }: Props) {
  const t = useTranslations("protocols.editor.closeCheck");
  const showToast = useToast();
  const [editing, setEditing] = useState(false);
  const prefill = finding.action.prefill;
  const params = finding.reason.params;
  const busy = check.busy.has(finding.key);
  const known = KNOWN_RULES.has(finding.rule);
  const type = finding.action.type;

  const [task, setTask] = useState(text(prefill.task) || finding.excerpt);
  const [due, setDue] = useState(text(prefill.due_date));
  const [eventTitle, setEventTitle] = useState(text(prefill.title) || finding.excerpt);
  const [eventDate, setEventDate] = useState(text(prefill.event_date));
  const [eventTime, setEventTime] = useState(text(prefill.start_time));

  const canJump = Boolean(host.onJump && (finding.block_id || finding.element_id));
  const aiFields = Array.isArray(prefill.ai_fields) ? (prefill.ai_fields as string[]) : [];
  const aiBoth = finding.source === "both";
  const aiOnly = finding.source === "ai";
  const quiet = finding.level === "hint" || finding.presentation === "collapsed";

  function reason(): string {
    if (!known) return "";
    const kinds = Array.isArray(params.kinds) ? (params.kinds as string[]).map((kind) => (["phone", "email", "address"].includes(kind) ? t(`kinds.${kind}`) : kind)).join(", ") : "";
    const values = {
      person: text(params.person), count: typeof params.count === "number" ? params.count : 0, title: text(params.title),
      other_task: text(params.other_task), other_title: text(params.other_title), kinds,
      due_date: params.due_date ? formatDate(text(params.due_date)) : "", event_date: params.event_date ? formatDate(text(params.event_date)) : "",
    };
    return t(type === "link_event" ? "reason.text_event_link" : `reason.${finding.rule}`, values);
  }

  async function createTodo() {
    if (!task.trim()) return;
    const assignee = text(prefill.assignee_id) || null;
    const done = await check.accept(finding, () => actions.createTodo(host.protocolId, { task, assigneeId: assignee, dueDate: due || null }));
    if (!done) return;
    showToast(t("toast.todoCreated"), "success");
    host.onChanged?.();
  }

  async function createEvent() {
    if (!eventTitle.trim() || !/^\d{4}-\d{2}-\d{2}$/.test(eventDate)) return;
    const created = await check.accept(finding, () => actions.createEvent(finding.element_id, { title: eventTitle, date: eventDate, time: eventTime }));
    if (!created) return;
    host.onChanged?.();
    const blockId = created.blockId;
    showToast(t("toast.eventCreated", { title: eventTitle.trim(), date: formatDate(eventDate) }), "success", blockId ? {
      action: {
        label: t("undo"),
        onClick: () => {
          // Nur ohne Folgen: der Server lehnt ab, wenn der Termin inzwischen verändert wurde
          void actions.removeCreatedEvent(blockId)
            .then(() => check.undo(finding.key))
            .then(() => host.onChanged?.())
            .catch(() => showToast(t("toast.undoRefused"), "error"));
        },
      },
    } : undefined);
  }

  async function linkEvent() {
    const eventId = text(prefill.event_id);
    if (!eventId || !finding.element_id) return;
    const elementId = finding.element_id;
    const done = await check.accept(finding, () => actions.linkEvent(elementId, eventId));
    if (done === null) return;
    showToast(t("toast.eventLinked"), "success");
    host.onChanged?.();
  }

  async function raise() {
    const done = await check.accept(finding, () => actions.raiseClassification(host.protocolId, 2));
    if (done === null) return;
    showToast(t("toast.classified"), "success");
    host.onChanged?.();
  }

  const primary: { label: string; run: () => void; disabled?: boolean } | null =
    type === "create_todo" ? { label: t("action.createTodo"), run: () => void createTodo(), disabled: !task.trim() }
    : type === "create_event" ? { label: t("action.createEvent"), run: () => void createEvent(), disabled: !eventTitle.trim() || !/^\d{4}-\d{2}-\d{2}$/.test(eventDate) }
    : type === "link_event" && finding.element_id && text(prefill.event_id) ? { label: t("action.linkEvent"), run: () => void linkEvent() }
    : type === "raise_classification" ? { label: t("action.raise"), run: () => void raise() }
    : null;
  const jumpIsPrimary = !primary && canJump;
  const editable = type === "create_todo" || type === "create_event";
  const aiMark = (field: string) => (aiFields.includes(field) ? <span className="close-check-ai-mark">{t("ai.suggested")}</span> : null);

  return (
    <li
      className={`close-check-card${quiet ? " close-check-card-quiet" : ""}${aiOnly ? " close-check-card-ai" : ""}`}
      data-rule={finding.rule}
      data-finding-key={finding.key}
      aria-busy={busy || undefined}
    >
      <div className="close-check-card-head">
        <strong className="close-check-card-title">{known ? t(`rule.${finding.rule}`) : t("rule.unknown")}</strong>
        {aiBoth ? <span className="close-check-ai-mark">{t("ai.both")}</span> : null}
        {aiOnly ? <span className="close-check-ai-mark">{t("ai.suggested")}</span> : null}
      </div>

      {finding.excerpt ? <blockquote className="close-check-excerpt">{finding.excerpt}</blockquote> : null}
      <p className="close-check-reason">{reason()}</p>

      {type === "create_todo" ? (
        editing ? (
          <div className="close-check-fields">
            <label className="field">
              <span>{t("field.task")}</span>
              <input className="input" value={task} maxLength={500} onChange={(event) => setTask(event.target.value)} />
            </label>
            <label className="field">
              <span>{t("field.due")}</span>
              <DateInput value={due} onChange={setDue} />
            </label>
          </div>
        ) : (
          <dl className="close-check-dl">
            {text(prefill.assignee_name) ? <div><dt>{t("field.assignee")}</dt><dd>{text(prefill.assignee_name)}{aiMark("assignee")}</dd></div> : null}
            {due ? <div><dt>{t("field.due")}</dt><dd>{formatDate(due)}{aiMark("due_date")}</dd></div> : null}
          </dl>
        )
      ) : null}

      {type === "create_event" ? (
        editing ? (
          <div className="close-check-fields">
            <label className="field">
              <span>{t("field.title")}</span>
              <input className="input" value={eventTitle} maxLength={200} onChange={(event) => setEventTitle(event.target.value)} />
            </label>
            <label className="field">
              <span>{t("field.date")}</span>
              <DateInput value={eventDate} onChange={setEventDate} />
            </label>
            <label className="field">
              <span>{t("field.time")}</span>
              <TimeInput value={eventTime} onChange={setEventTime} />
            </label>
          </div>
        ) : (
          <dl className="close-check-dl">
            <div><dt>{t("field.date")}</dt><dd>{eventDate ? formatDate(eventDate) : "–"}</dd></div>
            <div><dt>{t("field.time")}</dt><dd>{eventTime || t("field.noTime")}</dd></div>
            <div><dt>{t("field.title")}</dt><dd>{eventTitle}</dd></div>
          </dl>
        )
      ) : null}

      <div className="close-check-card-actions">
        {primary ? (
          <button type="button" className="button-secondary" disabled={busy || primary.disabled} onClick={primary.run}>
            {primary.label}
          </button>
        ) : null}
        {jumpIsPrimary ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => host.onJump?.(finding)}>
            {t("action.jump")}
          </button>
        ) : null}
        <button type="button" className="button-ghost" disabled={busy} onClick={() => void check.ignore(finding)}>
          {t("action.ignore")}
        </button>
        {primary && canJump ? (
          <button type="button" className="button-ghost" disabled={busy} onClick={() => host.onJump?.(finding)}>
            {t("action.jump")}
          </button>
        ) : null}
        {editable ? (
          <button type="button" className="button-ghost" aria-pressed={editing} disabled={busy} onClick={() => setEditing((value) => !value)}>
            {editing ? t("action.editDone") : t("action.edit")}
          </button>
        ) : null}
        <span className="close-check-card-spacer" aria-hidden="true" />
        <ActionMenu
          ariaLabel={t("action.menu", { title: known ? t(`rule.${finding.rule}`) : t("rule.unknown") })}
          heading={t("action.muteScope")}
          items={[{ label: t("action.mute"), onClick: () => void check.mute(finding.rule) }]}
        />
      </div>
    </li>
  );
}
