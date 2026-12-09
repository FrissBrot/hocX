"use client";

import { useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { ActionIcon } from "@/components/ui/action-icons";
import { TagInput } from "@/components/ui/tag-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { RichTextEditor } from "@/components/ui/rich-text-editor";
import { TodoDueMenu, type DuePatch } from "./todo-due-menu";
import { TodoAvatar } from "./todo-overview-parts";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useParticipantSelectable } from "@/contexts/participant-date-context";
import { useInboxSubjectSeen } from "@/lib/inbox/inbox-store";
import { formatDate } from "@/lib/utils/format";
import type { ParticipantSummary, TodoCollectiveMember, TodoDetails, TodoListItem } from "@/types/api";

// Sammelpendenz (1.14, backend/app/services/todo_collective_service.py): eine Eltern-Pendenz mit
// einer eigenen Pendenz je Person. Aufgabe, Fälligkeit, Tags und Notizen gelten für alle; den Status
// setzt jede Person selbst. Wer nur seine eigene Pendenz sieht, bekommt vom Backend nur Zahlen.

export type CompletionMode = "shared" | "individual";

export function isCollectiveParent(todo: Pick<TodoListItem, "completion_mode">): boolean {
  return todo.completion_mode === "individual";
}

export function isCollectiveChild(todo: Pick<TodoListItem, "parent_id">): boolean {
  return !!todo.parent_id;
}

const CLOSED = new Set(["done", "cancelled"]);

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

/** Wahl «Jede Person einzeln» / «Gemeinsam eine Pendenz» (Erstellen und Bearbeiten). */
export function TodoCollectiveModeChoice({ value, onChange, disabled = false }: { value: CompletionMode; onChange: (mode: CompletionMode) => void; disabled?: boolean }) {
  const t = useTranslations("todos.collective");
  const labelId = useId();
  const name = useId();
  const options: { mode: CompletionMode; label: string; help: string }[] = [
    { mode: "individual", label: t("modeIndividual"), help: t("modeIndividualHelp") },
    { mode: "shared", label: t("modeShared"), help: t("modeSharedHelp") },
  ];
  return (
    <div className="field-stack">
      <span className="field-label" id={labelId}>{t("modeLabel")}</span>
      <div className="todo-collective-modes" role="radiogroup" aria-labelledby={labelId}>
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
    </div>
  );
}

type Translate = ReturnType<typeof useTranslations>;

function memberStatusLabel(code: string | null, t: Translate, tc: Translate): string {
  if (code === "done") return t("statusDoneLabel");
  if (code === "in_progress") return t("statusInProgressLabel");
  if (code === "cancelled") return tc("statusCancelled");
  return t("statusOpenLabel");
}

function errorMessage(error: unknown, t: Translate, fallback: string): string {
  const code = error instanceof ApiError ? (error.detail as { code?: unknown } | undefined)?.code : undefined;
  if (typeof code === "string" && /^[a-z_]+$/.test(code) && t.has(`errors.${code}`)) return t(`errors.${code}`);
  return error instanceof Error ? error.message : fallback;
}

type MemberFilter = "all" | "open" | "done";

/**
 * Dialog der Sammelpendenz: Personen mit Status, Person hinzufügen/entfernen, Felder «für alle»,
 * Herkunft und «Offene abbrechen und abschliessen». Nur für wer die Eltern-Pendenz sieht.
 */
export function TodoCollectiveModal({ todo, canEdit, participants, participantsHidden = false, tagSuggestions, onClose, onSaved, onUpdated, onDeleted }: {
  todo: TodoListItem;
  canEdit: boolean;
  participants: ParticipantSummary[];
  participantsHidden?: boolean;
  tagSuggestions: string[];
  onClose: () => void;
  /** Gespeichert und Dialog schliessen */
  onSaved: (todo: TodoListItem) => void;
  /** Serverseitig geändert (Person, Abschluss), Dialog bleibt offen */
  onUpdated: (todo: TodoListItem, removedChildId?: string) => void;
  onDeleted: () => void;
}) {
  const t = useTranslations("todos");
  const tc = useTranslations("todos.collective");
  const tCommon = useTranslations("common");
  const confirm = useConfirm();
  const showToast = useToast();
  const isParticipantSelectable = useParticipantSelectable(todo.protocol_date);
  useInboxSubjectSeen("todo", todo.id);
  const [current, setCurrent] = useState(todo);
  const [task, setTask] = useState(todo.task);
  const [tags, setTags] = useState<string[]>(todo.tags ?? []);
  const [duePatch, setDuePatch] = useState<DuePatch | null>(null);
  const [dueLabel, setDueLabel] = useState(todo.resolved_due_label || (todo.resolved_due_date ? formatDate(todo.resolved_due_date) : t("noEndDate")));
  const [details, setDetails] = useState<TodoDetails | null>(null);
  const [notes, setNotes] = useState<string | null>(null);
  const [filter, setFilter] = useState<MemberFilter>("all");
  const [busy, setBusy] = useState(false);
  const editable = canEdit && !busy;
  const members = useMemo(() => current.collective_members ?? [], [current.collective_members]);
  const counts = collectiveCounts(members);
  const memberIds = new Set(members.map((member) => member.participant_id).filter(Boolean));
  const addable = participants.filter((person) => !memberIds.has(person.id) && isParticipantSelectable(person));
  const visibleMembers = members.filter((member) => filter === "all" || (filter === "done" ? CLOSED.has(member.todo_status_code ?? "") : !CLOSED.has(member.todo_status_code ?? "")));
  const openCount = members.length - counts.closed;
  const emptyText = members.length === 0 ? tc("noMembers") : visibleMembers.length === 0 ? tc("noneMatching") : null;

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<TodoDetails>(`/api/protocol-todos/${todo.id}/details`)
      .then((loaded) => { if (!cancelled) { setDetails(loaded); setNotes(loaded.notes); } })
      .catch((error) => { if (!cancelled) showToast(error instanceof Error ? error.message : t("detailsLoadFailed"), "error"); });
    return () => { cancelled = true; };
    // Nur beim Öffnen laden (showToast/t bewusst nicht als Abhängigkeit)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [todo.id]);

  function apply(updated: TodoListItem, removedChildId?: string) {
    setCurrent((prev) => ({ ...prev, ...updated }));
    onUpdated({ ...current, ...updated }, removedChildId);
  }

  async function addPerson(person: ParticipantSummary | null) {
    if (!person || !editable) return;
    setBusy(true);
    try {
      apply(await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}/collective/members`, {
        method: "POST",
        body: JSON.stringify({ participant_ids: [person.id] }),
      }));
    } catch (error) {
      showToast(errorMessage(error, t, tc("addFailed")), "error");
    } finally { setBusy(false); }
  }

  async function removePerson(member: TodoCollectiveMember) {
    const name = member.name ?? "?";
    if (!await confirm({ message: tc("removePersonConfirm", { name }), tone: "danger", confirmLabel: tc("removePerson", { name }) })) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/protocol-todos/${member.todo_id}`, { method: "DELETE" });
      const rest = members.filter((item) => item.todo_id !== member.todo_id);
      const restCounts = collectiveCounts(rest);
      apply({
        ...current,
        collective_members: rest,
        collective_total: rest.length,
        collective_done: restCounts.done,
        todo_status_code: collectiveStatusCode(rest, current.todo_status_code),
      }, member.todo_id);
    } catch (error) {
      showToast(errorMessage(error, t, tc("removeFailed")), "error");
    } finally { setBusy(false); }
  }

  async function closeOpen() {
    if (!await confirm({ message: tc("closeOpenConfirm", { count: openCount }), tone: "danger", confirmLabel: tc("closeOpen") })) return;
    setBusy(true);
    try {
      apply(await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}/collective/close`, { method: "POST" }));
    } catch (error) {
      showToast(errorMessage(error, t, tc("closeFailed")), "error");
    } finally { setBusy(false); }
  }

  async function save() {
    if (!editable || !task.trim()) return;
    setBusy(true);
    try {
      const changes = {
        ...(task.trim() !== current.task ? { task: task.trim() } : {}),
        ...(tags.join("\u0000") !== (current.tags ?? []).join("\u0000") ? { tags } : {}),
        ...duePatch,
      };
      let updated = current;
      if (Object.keys(changes).length > 0) {
        updated = { ...current, ...await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}`, { method: "PATCH", body: JSON.stringify(changes) }) };
      }
      if (details && notes !== null && notes.trim() !== details.notes.trim()) {
        await browserApiFetch<TodoDetails>(`/api/protocol-todos/${todo.id}/details`, { method: "PUT", body: JSON.stringify({ notes }) });
      }
      onSaved(updated);
    } catch (error) {
      showToast(errorMessage(error, t, t("saveFailed")), "error");
    } finally { setBusy(false); }
  }

  async function remove() {
    if (!await confirm({ message: t("deleteConfirm"), tone: "danger", confirmLabel: tCommon("delete") })) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ pending_delete: boolean; todo: TodoListItem | null }>(`/api/protocol-todos/${todo.id}`, { method: "DELETE" });
      if (result.pending_delete && result.todo) onSaved({ ...current, ...result.todo });
      else onDeleted();
    } catch (error) {
      showToast(errorMessage(error, t, t("deleteFailed")), "error");
    } finally { setBusy(false); }
  }

  return <Modal open title={todo.task} className="todo-edit-modal todo-collective-modal" hideCloseButton onEscape={() => { if (!busy) onClose(); }} onClose={() => { if (!busy) onClose(); }}>
    <header className="todo-edit-heading">
      <div className="todo-edit-eyebrow">{tc("modalEyebrow")}{todo.protocol_number && <><span>·</span><span className="todo-edit-number">{todo.protocol_number}</span></>}</div>
      <input aria-label={t("colTask")} className="todo-edit-title" value={task} disabled={!editable} onChange={(event) => setTask(event.target.value)} />
      <button type="button" className="todo-edit-close" title={tCommon("close")} aria-label={tCommon("close")} disabled={busy} onClick={onClose}><ActionIcon name="close" /></button>
    </header>
    <div className="todo-edit-body">
      <div className="todo-edit-main">
        <div className="todo-collective-summary">
          <TodoCollectiveProgress done={counts.done} total={counts.total} size="large" />
          <dl className="todo-collective-counts">
            <div><dt>{t("statusDoneLabel")}</dt><dd>{counts.done}</dd></div>
            <div><dt>{t("statusInProgressLabel")}</dt><dd>{counts.inProgress}</dd></div>
            <div><dt>{t("statusOpenLabel")}</dt><dd>{counts.open}</dd></div>
          </dl>
        </div>
        <div className="field-stack">
          <div className="todo-collective-people-head">
            <span className="field-label">{tc("peopleLabel")}</span>
            <FilterTabs
              ariaLabel={tc("peopleLabel")}
              options={[
                { value: "all", label: t("allOption"), count: members.length },
                { value: "open", label: t("statusOpenLabel"), count: openCount },
                { value: "done", label: t("statusDoneLabel"), count: counts.closed },
              ]}
              value={filter}
              onChange={setFilter}
            />
          </div>
          {emptyText ? <span className="muted">{emptyText}</span> : (
            <table className="todo-collective-members">
              <thead>
                <tr><th scope="col">{tc("colPerson")}</th><th scope="col">{tc("colStatus")}</th><th scope="col">{tc("colCompletedAt")}</th>{editable ? <th scope="col"><span className="visually-hidden">{tCommon("actions")}</span></th> : null}</tr>
              </thead>
              <tbody>
                {visibleMembers.map((member) => {
                  const code = member.todo_status_code ?? "open";
                  return <tr key={member.todo_id} className={CLOSED.has(code) ? "todo-collective-member-closed" : undefined}>
                    <td><span className="todo-collective-member-name"><TodoAvatar person={member.participant_id ? { id: member.participant_id, name: member.name ?? "?" } : null} size="sm" />{member.name ?? "?"}</span></td>
                    <td><span className={`todo-collective-status todo-collective-status-${code}`}>{memberStatusLabel(code, t, tc)}</span></td>
                    <td>{member.completed_at && code === "done" ? formatDate(member.completed_at) : "–"}</td> {/* i18n-ok: Platzhalter-Strich, kein Text */}
                    {editable ? <td className="todo-collective-member-actions">
                      <button type="button" className="button-icon-soft-sm" aria-label={tc("removePerson", { name: member.name ?? "?" })} title={tc("removePerson", { name: member.name ?? "?" })} onClick={() => void removePerson(member)}><ActionIcon name="close" /></button>
                    </td> : null}
                  </tr>;
                })}
              </tbody>
            </table>
          )}
          {editable && !participantsHidden ? (
            <div className="todo-collective-add">
              <SearchableSelect
                options={addable}
                getId={(person) => person.id}
                getLabel={(person) => person.display_name}
                value={null}
                onChange={(person) => void addPerson(person)}
                placeholder={tc("addPersonPlaceholder")}
                triggerProps={{ "aria-label": tc("addPerson") }}
              />
            </div>
          ) : null}
        </div>
        <div className="field-stack todo-edit-notes"><span className="field-label">{tc("notesForAll")}</span>
          {notes !== null ? (canEdit || notes.trim()
            ? <RichTextEditor value={notes} onChange={setNotes} readOnly={!editable} placeholder={t("notesPlaceholder")} />
            : <span className="muted">{t("notesEmpty")}</span>)
            : <span className="muted">{t("filesLoading")}</span>}
        </div>
        <div className="field-stack"><span className="field-label">{t("originLabel")}</span>
          {todo.protocol_id ? <a className="todo-edit-source" href={`/protocols/${todo.protocol_id}`}>
            <span className="todo-edit-source-icon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M6 3h8l4 4v14H6zM14 3v5h4" /></svg></span>
            <span><strong>{todo.protocol_number}{todo.protocol_title ? ` · ${todo.protocol_title}` : ""}</strong>{todo.block_title && <small>{t("agendaItemNamed", { title: todo.block_title })}</small>}</span><span className="todo-edit-source-arrow" aria-hidden="true">↗</span>
          </a> : <span className="muted">{t("manuallyCreated")}</span>}
        </div>
      </div>
      <aside className="todo-edit-sidebar">
        <div className="field-stack"><span className="field-label">{tc("dueForAll")}</span>
          {editable ? <TodoDueMenu todoId={todo.id} label={dueLabel} dueDate={duePatch ? duePatch.due_date ?? null : current.due_date} onApply={(patch, label) => { setDuePatch(patch); setDueLabel(label); }} /> : <span>{dueLabel}</span>}
          {duePatch && <small className="muted">{t("appliedOnSaveHint")}</small>}
        </div>
        <div className="field-stack"><span className="field-label">{t("colTags")}</span>
          <TagInput value={tags.join(",")} onChange={(value) => setTags(value.split(",").map((tag) => tag.trim()).filter(Boolean))} suggestions={tagSuggestions} alwaysShowPlaceholder placeholder={t("addTagPlaceholder")} readOnly={!editable} />
        </div>
        <p className="field-help">{tc("forAllHint", { count: members.length })}</p>
        {editable && openCount > 0 ? <button type="button" className="button-secondary todo-collective-close" onClick={() => void closeOpen()}>{tc("closeOpen")}</button> : null}
      </aside>
    </div>
    <footer className="todo-edit-footer">
      {canEdit && <button type="button" className="todo-edit-delete" disabled={busy} onClick={() => void remove()}>{t("deleteButton")}</button>}
      <div className="todo-edit-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={onClose}>{tCommon("cancel")}</button>
        {canEdit && <button type="button" className="button-primary" disabled={busy || !task.trim()} onClick={() => void save()}>{busy ? t("savingEllipsis") : t("saveButton")}</button>}
      </div>
    </footer>
  </Modal>;
}
