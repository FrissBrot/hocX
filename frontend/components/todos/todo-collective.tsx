"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { ActionIcon } from "@/components/ui/action-icons";
import { TagInput } from "@/components/ui/tag-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { RichTextEditor } from "@/components/ui/rich-text-editor";
import { TodoFineSection, type TodoFineDraft } from "@/components/finances/todo-fine-section";
import { TodoDueMenu, type DuePatch } from "./todo-due-menu";
import { TodoAvatar } from "./todo-overview-parts";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useParticipantSelectable } from "@/contexts/participant-date-context";
import { useInboxSubjectSeen } from "@/lib/inbox/inbox-store";
import { formatDate } from "@/lib/utils/format";
import type { Route } from "next";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import type { ParticipantSummary, TodoCollectiveMember, TodoDetails, TodoListItem, TodoSubmissionStatus } from "@/types/api";
import { useTodoSubmission } from "./todo-submission-collect";
import { useCreateSubmissionFromTodo } from "./use-create-submission-from-todo";
import { CLOSED, collectiveCounts, collectiveStatusCode, TodoCollectiveProgress } from "./todo-collective-parts";

export { collectiveCounts, collectiveStatusCode } from "./todo-collective-parts";

// Sammelpendenz (1.14, backend/app/services/todo_collective_service.py): eine Eltern-Pendenz mit
// einer eigenen Pendenz je Person. Aufgabe, Fälligkeit, Tags und Notizen gelten für alle; den Status
// setzt jede Person selbst. Wer nur seine eigene Pendenz sieht, bekommt vom Backend nur Zahlen.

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
export function TodoCollectiveModal({ todo, canEdit, participants, participantsHidden = false, tagSuggestions, onClose, onSaved, onUpdated, onDeleted, showFine = false, canCollectSubmission = false, canReadSubmission = false }: {
  todo: TodoListItem;
  canEdit: boolean;
  /** «Als Abgabe einsammeln» (Abgabefeld je Person): submissions.manage und Pendenzen bearbeiten */
  canCollectSubmission?: boolean;
  /** Stand einer laufenden Abgabe zeigen: submissions.read */
  canReadSubmission?: boolean;
  /** Pendenzen-Bussen gebucht (Feature todo_fines) und Kasse-Recht: Abschnitt «Busse» anzeigen; gilt für alle Personen */
  showFine?: boolean;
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
  const [fineDraft, setFineDraft] = useState<TodoFineDraft | null>(null);
  const [filter, setFilter] = useState<MemberFilter>("all");
  const [busy, setBusy] = useState(false);
  const editable = canEdit && !busy;
  // Sammelpendenz einer Termin-/Listen-Abgabe: Aufgabe, Fälligkeit und Personen kommen aus der Abgabe
  const submissionParent = !!todo.submission_assignment_id;
  const fieldsEditable = editable && !submissionParent;
  const { status: submission, setStatus: setSubmission } = useTodoSubmission(todo.id, "collective", canReadSubmission || canCollectSubmission);
  const createSubmission = useCreateSubmissionFromTodo();
  const [collectWithLink, setCollectWithLink] = useState(false);
  const members = useMemo(() => current.collective_members ?? [], [current.collective_members]);
  const counts = collectiveCounts(members);
  const memberIds = new Set(members.map((member) => member.participant_id).filter(Boolean));
  const addable = participants.filter((person) => !memberIds.has(person.id) && isParticipantSelectable(person));
  const visibleMembers = members.filter((member) => filter === "all" || (filter === "done" ? CLOSED.has(member.todo_status_code ?? "") : !CLOSED.has(member.todo_status_code ?? "")));
  const openCount = members.length - counts.closed;
  // Personen einer laufenden Abgabe entfernt man über ihr Abgabefeld (sonst legte der Abgleich sie neu an)
  const membersRemovable = editable && !submissionParent && !submission;
  // «Als Abgabe einsammeln» (P5): nur eine laufende, noch nicht eingesammelte Sammelpendenz
  const offerCollect = !submissionParent && canCollectSubmission && canEdit && openCount > 0 && !CLOSED.has(current.todo_status_code ?? "");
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

  async function collect() {
    if (!editable) return;
    setBusy(true);
    try {
      const result = await createSubmission(todo.id, { accessMode: collectWithLink ? "link" : "internal" });
      if (result) {
        setSubmission(await browserApiFetch<TodoSubmissionStatus>(`/api/protocol-todos/${todo.id}/submission`).catch(() => null));
        onUpdated({ ...current });
      }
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
      // Die Busse der Sammelpendenz übernimmt das Backend in die Pendenz jeder Person
      if (fineDraft) {
        await browserApiFetch(`/api/protocol-todos/${todo.id}/fine`, { method: "PUT", body: JSON.stringify(fineDraft) });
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
      <input aria-label={t("colTask")} className="todo-edit-title" value={task} disabled={!fieldsEditable} onChange={(event) => setTask(event.target.value)} />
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
        {submission?.collective ? <div className="todo-collect-card">
          <div className="todo-collect-card-head">
            <span className="todo-collect-card-state">
              <Badge variant="info">{tc("submissionRunning")}</Badge>
              <small className="muted">{tc("submissionFields", { total: submission.collective.total, open: submission.collective.open })}</small>
            </span>
            <Link className="todo-collect-open" href={`/submission-assignments?assignment=${encodeURIComponent(submission.assignment_id)}` as Route}>
              {tc("openInSubmissions")} <span aria-hidden="true">↗</span>
            </Link>
          </div>
          <small className="muted">{submission.access_mode === "internal" ? tc("submissionInternalHint") : tc("submissionLinkHint")}</small>
        </div> : null}
        {!submission?.collective && offerCollect ? <div className="todo-collect-offer">
          <span className="todo-collect-offer-icon" aria-hidden="true"><ActionIcon name="upload" /></span>
          <span className="todo-collect-offer-text">
            <strong>{tc("collectTitle")}</strong>
            <small>{tc("collectText", { open: openCount, done: counts.closed })}</small>
            <label className="checkbox-row todo-collect-link-choice">
              <input type="checkbox" checked={collectWithLink} disabled={!editable} onChange={(event) => setCollectWithLink(event.target.checked)} />
              <span>{t("collect.alsoViaLink")}</span>
            </label>
          </span>
          <button type="button" className="button-secondary" disabled={!editable} onClick={() => void collect()}>{tc("collectButton")}</button>
        </div> : null}
        {submissionParent ? <small className="field-help">{tc("fromSubmissionHint")}</small> : null}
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
                <tr><th scope="col">{tc("colPerson")}</th><th scope="col">{tc("colStatus")}</th><th scope="col">{tc("colCompletedAt")}</th>{membersRemovable ? <th scope="col"><span className="visually-hidden">{tCommon("actions")}</span></th> : null}</tr>
              </thead>
              <tbody>
                {visibleMembers.map((member) => {
                  const code = member.todo_status_code ?? "open";
                  return <tr key={member.todo_id} className={CLOSED.has(code) ? "todo-collective-member-closed" : undefined}>
                    <td><span className="todo-collective-member-name"><TodoAvatar person={member.participant_id ? { id: member.participant_id, name: member.name ?? "?" } : null} size="sm" />{member.name ?? "?"}</span></td>
                    <td><span className={`todo-collective-status todo-collective-status-${code}`}>{memberStatusLabel(code, t, tc)}</span></td>
                    <td>{member.completed_at && code === "done" ? formatDate(member.completed_at) : "–"}</td> {/* i18n-ok: Platzhalter-Strich, kein Text */}
                    {membersRemovable ? <td className="todo-collective-member-actions">
                      <button type="button" className="button-icon-soft-sm" aria-label={tc("removePerson", { name: member.name ?? "?" })} title={tc("removePerson", { name: member.name ?? "?" })} onClick={() => void removePerson(member)}><ActionIcon name="close" /></button>
                    </td> : null}
                  </tr>;
                })}
              </tbody>
            </table>
          )}
          {editable && !submissionParent && !participantsHidden && (!submission || canCollectSubmission) ? (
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
          {/* Nutzerentscheid 9.12.2026: die Notizen der Sammelpendenz sieht jede Person im Dialog ihrer Pendenz */}
          <small className="field-help">{tc("notesForAllVisible")}</small>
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
          {fieldsEditable ? <TodoDueMenu todoId={todo.id} label={dueLabel} dueDate={duePatch ? duePatch.due_date ?? null : current.due_date} onApply={(patch, label) => { setDuePatch(patch); setDueLabel(label); }} /> : <span>{dueLabel}</span>}
          {duePatch && <small className="muted">{t("appliedOnSaveHint")}</small>}
        </div>
        <div className="field-stack"><span className="field-label">{t("colTags")}</span>
          <TagInput value={tags.join(",")} onChange={(value) => setTags(value.split(",").map((tag) => tag.trim()).filter(Boolean))} suggestions={tagSuggestions} alwaysShowPlaceholder placeholder={t("addTagPlaceholder")} readOnly={!fieldsEditable} />
        </div>
        {showFine ? <TodoFineSection todoId={todo.id} assigneeCount={members.length} onDraftChange={canEdit ? setFineDraft : undefined} /> : null}
        <p className="field-help">{tc("forAllHint", { count: members.length })}</p>
        {editable && !submissionParent && openCount > 0 ? <button type="button" className="button-secondary todo-collective-close" onClick={() => void closeOpen()}>{tc("closeOpen")}</button> : null}
      </aside>
    </div>
    <footer className="todo-edit-footer">
      {canEdit && !submissionParent && <button type="button" className="todo-edit-delete" disabled={busy} onClick={() => void remove()}>{t("deleteButton")}</button>}
      <div className="todo-edit-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={onClose}>{tCommon("cancel")}</button>
        {canEdit && <button type="button" className="button-primary" disabled={busy || !task.trim()} onClick={() => void save()}>{busy ? t("savingEllipsis") : t("saveButton")}</button>}
      </div>
    </footer>
  </Modal>;
}
