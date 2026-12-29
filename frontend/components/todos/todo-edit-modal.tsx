"use client";

import "@/app/styles/todos-dialogs.css";

import { useParticipantSelectable } from "@/contexts/participant-date-context";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { Modal } from "@/components/ui/modal";
import { ActionIcon } from "@/components/ui/action-icons";
import { TagInput } from "@/components/ui/tag-input";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { Badge } from "@/components/ui/badge";
import { TodoDueMenu, DuePatch } from "./todo-due-menu";
import { TodoFilePicker } from "./todo-file-picker";
import { RichTextEditor } from "@/components/ui/rich-text-editor";
import { FileTypeIcon } from "@/components/files/file-type-icon";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { formatDate, formatFileSize } from "@/lib/utils/format";
import type { ParticipantSummary, TodoDetails, TodoListItem } from "@/types/api";
import { useConfirm } from "@/contexts/confirm-context";
import { TodoFineSection, type TodoFineDraft } from "@/components/finances/todo-fine-section";
import { TodoAutoCloseHint, TodoCollectPanel, TodoSubmittedFileItems, useTodoSubmission } from "./todo-submission-collect";
import { isSharedTodo } from "@/lib/todo-permissions";
import { TodoFileDropOverlay, TodoPendingUploadItems, useTodoDialogDropzone } from "./todo-file-drop";
import { useTodoFileUpload } from "./use-todo-file-upload";
import { useInboxSubjectSeen } from "@/lib/inbox/inbox-store";
import { useAssignmentVisibility } from "@/lib/participants/assignment-visibility";
import { AssignmentVisibilityWarning } from "@/components/ui/assignment-visibility-warning";
import { TodoCollectiveModeChoice, TodoCollectiveProgress } from "./todo-collective-parts";
import { TodoReminderControl } from "./todo-reminder";

const CLOSED_CODES = new Set(["done", "cancelled"]);
import { TodoOwnFineHint, TodoOwnOnlyCount } from "./todo-own-parts";
import { dueInfo, dueSubLabel } from "./todo-overview-utils";
import { todayIso } from "@/components/mobile/mobile-utils";
import { ProjectLinkField } from "@/components/projects/project-link-field";

export function TodoEditModal({ todo, canEdit, ownOnly = false, participants, participantsHidden = false, tagSuggestions, onClose, onSaved, onDeleted, showFine = false, canCollectSubmission = false, canReadSubmission = false, onUpdated, canUploadFiles = false, canUploadImages = false }: {
  todo: TodoListItem;
  /** Dateien hochladen (Ziehen ins Popup, «Datei hochladen …»): files.manage */
  canUploadFiles?: boolean;
  /** Bilder dabei annehmen: photos.manage */
  canUploadImages?: boolean;
  /** «Datei einsammeln» (Dateien) anbieten: submissions.manage (inkl. Modul Abgabebox) und Pendenzen bearbeiten */
  canCollectSubmission?: boolean;
  /** Stand der Abgabe zeigen (Link, eingereichte Dateien): submissions.read (inkl. Modul Abgabebox) */
  canReadSubmission?: boolean;
  /** Pendenz serverseitig geändert, Dialog bleibt offen (z. B. nach «Einsammeln»/«Beenden») */
  onUpdated?: (todo: TodoListItem) => void;
  /** Pendenzen-Bussen gebucht (Feature todo_fines): Abschnitt «Busse» anzeigen */
  showFine?: boolean;
  canEdit: boolean;
  /** Ohne «Pendenzen bearbeiten», aber eigene Pendenz mit «Eigene Pendenzen erledigen»: nur Status und
   *  «Meine Notizen» (Nutzerentscheid 9.12.2026; das Backend prüft PATCH und PUT .../details selbst) */
  ownOnly?: boolean;
  participants: ParticipantSummary[];
  /** Ohne participants.read keine Personenliste: Zuweisung nur anzeigen, mit Hinweis (A-11) */
  participantsHidden?: boolean;
  tagSuggestions: string[];
  onClose: () => void;
  onSaved: (todo: TodoListItem) => void;
  onDeleted: () => void;
}) {
  const isParticipantSelectable = useParticipantSelectable(todo.protocol_date);
  const t = useTranslations("todos");
  // Pendenz geöffnet: eigene Benachrichtigungen dazu gelesen (1.11)
  useInboxSubjectSeen("todo", todo.id);
  const tCommon = useTranslations("common");
  const tOwn = useTranslations("todosOwn");
  const [draft, setDraft] = useState(todo);
  const assignedIds = draft.assigned_participant_ids?.length ? draft.assigned_participant_ids : draft.assigned_participant_id ? [draft.assigned_participant_id] : [];
  const canRemind = canEdit && !todo.pending_delete && assignedIds.length > 0 && !CLOSED_CODES.has(todo.todo_status_code ?? "");
  const assignedLabel = assignedIds.map((id) => participants.find((person) => person.id === id)?.display_name).filter(Boolean).join(", ") || draft.assigned_participant_name || t("nobodyLabel");
  // Warnung, wenn eine zugewiesene Person die Pendenz mit ihren Rollen nicht sieht (1.12.2)
  const assigneeVisibility = useAssignmentVisibility({ kind: "todo", protocolId: todo.protocol_id }, assignedIds, canEdit);
  const assigneePeople = assignedIds.map((id, index) => ({
    id,
    name: participants.find((person) => person.id === id)?.display_name ?? draft.assigned_participant_name?.split(", ")[index] ?? "",
  }));
  const [duePatch, setDuePatch] = useState<DuePatch | null>(null);
  const [busy, setBusy] = useState(false);
  // Busse-Einstellung der Kasse (Busse v2): wird mit «Speichern» gespeichert, null = unverändert
  const [fineDraft, setFineDraft] = useState<TodoFineDraft | null>(null);
  // Notizen und Dateien kommen aus einem eigenen Endpunkt (nicht Teil der Todo-Liste/Exporte).
  const [details, setDetails] = useState<TodoDetails | null>(null);
  const [detailsDraft, setDetailsDraft] = useState<TodoDetails | null>(null);
  const confirm = useConfirm();
  const showToast = useToast();
  const [collecting, setCollecting] = useState(false);
  // Eigene Pendenz (ownOnly): Stand der eigenen Abgabe auch ohne Abgaben lesen (Hochladen in der Pendenz)
  const { status: submission, setStatus: setSubmission } = useTodoSubmission(todo.id, draft.submission_assignment_id, canReadSubmission || canCollectSubmission || ownOnly);
  const editable = canEdit && !busy && !collecting;
  const ownEditable = !canEdit && ownOnly && !busy;
  // Gemeinsame Pendenz mehrerer Verantwortlicher: Notizen nur mit «Pendenzen bearbeiten» (Entscheid 10.12.)
  const notesEditable = canEdit || (ownOnly && !isSharedTodo(todo));
  // Kind einer Sammelpendenz (1.14): Aufgabe, Fälligkeit, Tags und Busse gelten für alle und werden an
  // der Sammelpendenz geändert - hier nur der eigene Status, eigene Notizen und Dateien.
  const isChild = !!todo.parent_id;
  const fieldsEditable = editable && !isChild;
  // Gemeinsame Pendenz mehrerer Personen: «Jede Person einzeln» wandelt sie in eine Sammelpendenz um
  const canConvert = canEdit && !isChild && !todo.submission_assignment_id && !todo.task_package_name && !todo.pending_delete;
  const dueLabel = draft.resolved_due_label || (draft.resolved_due_date ? formatDate(draft.resolved_due_date) : t("noEndDate"));
  // Eigene Frist (Design s4): «in 7 Wochen» unter dem Datum, solange nicht überfällig
  const dueHint = draft.resolved_due_date && !draft.due_marker ? dueSubLabel(dueInfo(draft, todayIso()), t) : "";
  // Eigene Pendenz bzw. Kind einer Sammelpendenz: Bussen-Hinweis statt der Kassen-Einstellung (s4)
  const ownFine = isChild || (ownOnly && !canEdit && !showFine);
  // «Als erledigt markieren» (s4): eigene Pendenz ohne Abgabe (die erledigt sich mit der Datei)
  const canMarkDone = (isChild || (ownOnly && !canEdit)) && (editable || ownEditable) && !draft.submission_assignment_id
    && !["done", "cancelled"].includes(todo.todo_status_code || "");
  const overdueDays = draft.resolved_due_date ? Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(`${draft.resolved_due_date}T00:00:00`).getTime()) / 86400000) : 0;

  const closed = CLOSED_CODES.has(draft.todo_status_code ?? "");
  const dueStatus = duePatch ? null
    : closed ? (todo.completed_at && CLOSED_CODES.has(todo.todo_status_code ?? "") ? <small className="muted">{t("doneOn", { date: formatDate(todo.completed_at) })}</small> : null)
    : overdueDays > 0 ? <small className="todo-edit-overdue">{t("overdueSince", { count: overdueDays })}</small>
    : dueHint ? <small className="muted">{dueHint}</small> : null;

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<TodoDetails>(`/api/protocol-todos/${todo.id}/details`)
      .then((loaded) => { if (!cancelled) { setDetails(loaded); setDetailsDraft(loaded); } })
      .catch((error) => { if (!cancelled) showToast(error instanceof Error ? error.message : t("detailsLoadFailed"), "error"); });
    return () => { cancelled = true; };
    // showToast/t bewusst nicht als Abhängigkeit: nur beim Öffnen eines Todos laden
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [todo.id]);

  const upload = useTodoFileUpload({
    attachedIds: detailsDraft?.files.map((file) => file.id) ?? [],
    onAttach: (file) => setDetailsDraft((current) => current && !current.files.some((item) => item.id === file.id) ? { ...current, files: [...current.files, file] } : current),
    canUploadImages,
  });
  const uploadEnabled = editable && canUploadFiles && !!detailsDraft;
  const dropzone = useTodoDialogDropzone((files) => void upload.uploadFiles(files), uploadEnabled);
  const uploading = upload.pending.length > 0;
  /** Abbrechen/Schliessen: hier hochgeladene, nicht gespeicherte Dateien in den Papierkorb. */
  const cancel = () => { upload.discardUnlinked(); onClose(); };
  const fileCount = (detailsDraft?.files.length ?? 0) + (submission?.files.length ?? 0);
  const showFileList = fileCount > 0 || uploading;
  const notesChanged = !!details && !!detailsDraft && detailsDraft.notes.trim() !== details.notes.trim();
  const filesChanged = !!details && !!detailsDraft && detailsDraft.files.map((file) => file.id).join() !== details.files.map((file) => file.id).join();

  /** Laufende Busse der eigenen Person (409 todo_fine_running) verständlich melden. */
  function todoErrorMessage(error: unknown, fallback: string): string {
    const code = error instanceof ApiError ? (error.detail as { code?: unknown } | undefined)?.code : undefined;
    if (code === "todo_fine_running") return t("fineRunningLocked");
    // Validierungsfehler mit stabilem Code (routes/todos.py::_TODO_VALUE_ERRORS)
    if (typeof code === "string" && /^[a-z_]+$/.test(code) && t.has(`errors.${code}`)) return t(`errors.${code}`);
    return error instanceof Error ? error.message : fallback;
  }

  const originalAssigneeIds = todo.assigned_participant_ids?.length ? todo.assigned_participant_ids : todo.assigned_participant_id ? [todo.assigned_participant_id] : [];
  const dirty = draft.task !== todo.task || draft.tags.join("\u0000") !== todo.tags.join("\u0000")
    || [...assignedIds].sort().join() !== [...originalAssigneeIds].sort().join() || draft.todo_status_id !== todo.todo_status_id
    || !!duePatch || !!fineDraft || notesChanged || filesChanged;

  async function convertToCollective() {
    if (!editable) return;
    if (dirty) {
      showToast(t("collective.convertUnsaved"), "info");
      return;
    }
    if (!await confirm({
      title: t("collective.convertTitle"),
      message: t("collective.convertMessage", { task: todo.task, count: assignedIds.length }),
      confirmLabel: t("collective.convertConfirm"),
    })) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}/collective`, { method: "POST", body: JSON.stringify({}) });
      onSaved({ ...todo, ...updated });
    } catch (error) {
      showToast(todoErrorMessage(error, t("collective.convertFailed")), "error");
    } finally { setBusy(false); }
  }

  /** Nur eigene Pendenz (ownOnly): Status und «Meine Notizen», sonst nichts senden. */
  async function saveOwn(current: TodoListItem = draft) {
    if (!ownEditable) return;
    setBusy(true);
    try {
      let updated: TodoListItem | null = null;
      if (!current.submission_assignment_id && current.todo_status_id !== todo.todo_status_id) {
        updated = await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}`, { method: "PATCH", body: JSON.stringify({ todo_status_id: current.todo_status_id }) });
      }
      if (detailsDraft && notesChanged) {
        await browserApiFetch<TodoDetails>(`/api/protocol-todos/${todo.id}/details`, { method: "PUT", body: JSON.stringify({ notes: detailsDraft.notes }) });
      }
      onSaved({ ...todo, ...(updated ?? {}) });
    } catch (error) {
      showToast(todoErrorMessage(error, t("saveFailed")), "error");
    } finally { setBusy(false); }
  }

  async function save(current: TodoListItem = draft) {
    if (!editable || !current.task.trim() || uploading) return;
    setBusy(true);
    try {
      // Nur Geändertes senden: ein mitgeschickter, unveränderter Status setzte früher das
      // Erledigungsdatum neu (und konnte eine Busse auslösen).
      // Busse zuerst: wird die Pendenz im selben Schritt erledigt, friert sie mit der neuen Einstellung ein
      if (fineDraft) {
        await browserApiFetch(`/api/protocol-todos/${todo.id}/fine`, { method: "PUT", body: JSON.stringify(fineDraft) });
        setFineDraft(null);
      }
      const originalIds = originalAssigneeIds;
      const updated = await browserApiFetch<TodoListItem>(`/api/protocol-todos/${todo.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          task: current.task.trim(),
          ...(current.tags.join("\u0000") !== todo.tags.join("\u0000") ? { tags: current.tags } : {}),
          ...([...assignedIds].sort().join() !== [...originalIds].sort().join() ? { assigned_participant_ids: assignedIds } : {}),
          ...(!current.submission_assignment_id && current.todo_status_id !== todo.todo_status_id ? { todo_status_id: current.todo_status_id } : {}),
          ...duePatch,
        }),
      });
      if (detailsDraft && (notesChanged || filesChanged)) {
        await browserApiFetch<TodoDetails>(`/api/protocol-todos/${todo.id}/details`, {
          method: "PUT",
          body: JSON.stringify({
            ...(notesChanged ? { notes: detailsDraft.notes } : {}),
            ...(filesChanged ? { file_ids: detailsDraft.files.map((file) => file.id) } : {}),
          }),
        });
      }
      // Gespeichert: nur, was hochgeladen und wieder entfernt wurde, geht in den Papierkorb
      upload.discardUnlinked(detailsDraft?.files.map((file) => file.id) ?? []);
      onSaved({ ...current, ...updated });
    } catch (error) {
      showToast(todoErrorMessage(error, t("saveFailed")), "error");
    } finally { setBusy(false); }
  }

  /** «Als erledigt markieren»: Status «Erledigt» setzen und wie «Speichern» sichern. */
  function markDone() {
    const next = { ...draft, todo_status_code: "done", todo_status_id: TODO_STATUS.done };
    setDraft(next);
    if (canEdit) void save(next);
    else void saveOwn(next);
  }

  /** Einsammeln/Beenden: nur die Felder, die die Abgabe führt; ungespeicherte Eingaben bleiben im Entwurf. */
  function applyServerTodo(linked: TodoListItem) {
    setDraft((current) => ({
      ...current,
      submission_assignment_id: linked.submission_assignment_id,
      element_ref: linked.element_ref,
      submission_title: linked.submission_title,
      reference_link: linked.reference_link,
      due_date: linked.due_date,
      due_event_id: linked.due_event_id,
      due_marker: linked.due_marker,
      resolved_due_date: linked.resolved_due_date,
      resolved_due_label: linked.resolved_due_label,
    }));
    onUpdated?.({ ...todo, ...linked });
  }

  async function remove() {
    if (!await confirm({ message: t("deleteConfirm"), tone: "danger", confirmLabel: tCommon("delete") })) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ pending_delete: boolean; todo: TodoListItem | null }>(`/api/protocol-todos/${todo.id}`, { method: "DELETE" });
      if (result.pending_delete && result.todo) onSaved({ ...todo, ...result.todo });
      else { upload.discardUnlinked(); onDeleted(); }
    } catch (error) {
      showToast(todoErrorMessage(error, t("deleteFailed")), "error");
    } finally { setBusy(false); }
  }

  return <Modal open title={todo.task} className="todo-edit-modal" hideCloseButton onEscape={() => { if (!busy) cancel(); }} onClose={() => { if (!busy) cancel(); }}>
    <TodoFileDropOverlay active={dropzone.isDragging} />
    <header className="todo-edit-heading" ref={dropzone.anchorRef}>
      <div className="todo-edit-eyebrow">{isChild ? t("collective.childEyebrow") : t("editEyebrow")} {todo.protocol_number && <><span>·</span><span className="todo-edit-number">{todo.protocol_number}</span></>}</div>
      <input aria-label={t("colTask")} className="todo-edit-title" value={draft.task} disabled={!fieldsEditable} onChange={(e) => setDraft({ ...draft, task: e.target.value })} />
      <button type="button" className="todo-edit-close" title={tCommon("close")} aria-label={tCommon("close")} disabled={busy} onClick={cancel}><ActionIcon name="close" /></button>
    </header>
    <div className="todo-edit-body">
      <div className="todo-edit-main">
        <div className="field-stack"><span className="field-label" id="todo-status-label">{t("statusLabel")}</span>
          <div className="todo-edit-status" role="group" aria-labelledby="todo-status-label">
            {([['open', t("statusOpenLabel")], ['in_progress', t("statusInProgressLabel")], ['done', t("statusDoneLabel")]] as const).map(([code, label]) => <button key={code} type="button" aria-pressed={draft.todo_status_code === code || (code === 'done' && draft.todo_status_code === 'cancelled')} disabled={!(editable || ownEditable) || !!draft.submission_assignment_id} onClick={() => setDraft({ ...draft, todo_status_code: code, todo_status_id: TODO_STATUS[code] })}>{label}</button>)}
          </div>
          <TodoAutoCloseHint todo={draft} />
        </div>
        {isChild ? <div className="todo-collective-part">
          <div className="todo-collective-part-head">
            <span className="field-label">{t("collective.partOf")}</span>
            <TodoCollectiveProgress done={draft.collective_done ?? 0} total={draft.collective_total ?? 0} />
          </div>
          <strong>{details?.collective_task ?? todo.task}</strong>
          <small className="muted">{t("collective.doneOfTotal", { done: draft.collective_done ?? 0, total: draft.collective_total ?? 0 })}</small>
          {!canEdit ? <TodoOwnOnlyCount /> : null}
          {details?.collective_notes?.trim() ? <div className="field-stack">
            <span className="field-label">{t("collective.notesForAll")}</span>
            <RichTextEditor value={details.collective_notes} onChange={() => undefined} readOnly />
          </div> : null}
          {details?.collective_files?.length ? <ul className="todo-edit-files">
            {details.collective_files.map((file) => <li key={file.id}>
              <a className="todo-edit-file" href={file.content_url} target="_blank" rel="noreferrer">
                <FileTypeIcon name={file.original_name} />
                <span className="todo-file-name">{file.original_name}</span>
                {file.file_size_bytes != null && <small className="muted">{formatFileSize(file.file_size_bytes)}</small>}
              </a>
            </li>)}
          </ul> : null}
          <small className="field-help">{t("collective.childLockedHint")}</small>
        </div> : null}
        <div className="field-stack"><span className="field-label">{t("colTags")}</span><TagInput value={draft.tags.join(',')} onChange={(value) => setDraft({ ...draft, tags: value.split(',').map((tag) => tag.trim()).filter(Boolean) })} suggestions={tagSuggestions} alwaysShowPlaceholder placeholder={t("addTagPlaceholder")} readOnly={!fieldsEditable} /></div>
        {/* Plain div, kein <label>: der RichTextEditor hat Toolbar-Buttons vor dem Eingabefeld */}
        <div className="field-stack todo-edit-notes"><span className="field-label">{isChild ? t("collective.myNotes") : t("notesLabel")}</span>
          {detailsDraft ? (notesEditable || detailsDraft.notes.trim()
            ? <RichTextEditor value={detailsDraft.notes} onChange={(notes) => setDetailsDraft((current) => current && { ...current, notes })} readOnly={!notesEditable} placeholder={t("notesPlaceholder")} />
            : <span className="muted">{t("notesEmpty")}</span>)
            : <span className="muted">{t("filesLoading")}</span>}
        </div>
        <div className="field-stack"><span className="todo-collect-files-head"><span className="field-label">{t("filesLabel")}</span>
          {fileCount > 0 && <small className="muted">{t("filesCount", { count: fileCount })}</small>}</span>
          {detailsDraft && <>
            {showFileList ? <ul className="todo-edit-files">
              <TodoSubmittedFileItems todo={draft} status={submission} />
              {detailsDraft.files.map((file) => <li key={file.id}>
                <a className="todo-edit-file" href={file.content_url} target="_blank" rel="noreferrer">
                  <FileTypeIcon name={file.original_name} />
                  <span className="todo-file-name">{file.original_name}</span>
                  {file.file_size_bytes != null && <small className="muted">{formatFileSize(file.file_size_bytes)}</small>}
                </a>
                {editable && <button type="button" className="button-icon-soft-sm" aria-label={t("removeFile", { name: file.original_name })} title={t("removeFile", { name: file.original_name })}
                  onClick={() => setDetailsDraft((current) => current && { ...current, files: current.files.filter((item) => item.id !== file.id) })}><ActionIcon name="close" /></button>}
              </li>)}
              <TodoPendingUploadItems pending={upload.pending} />
            </ul> : !canEdit && <span className="muted">{t("filesEmpty")}</span>} {/* i18n-ok: JS-Ausdruck, kein UI-Text */}
            {editable && <TodoFilePicker excludeIds={detailsDraft.files.map((file) => file.id)} onPick={(file) => setDetailsDraft((current) => current && { ...current, files: [...current.files, file] })} onUploadFiles={uploadEnabled ? (files) => void upload.uploadFiles(files) : undefined} />}
          </>}
          <TodoCollectPanel todo={draft} status={submission} canCollect={canCollectSubmission && canEdit} disabled={busy} onBusyChange={setCollecting} onTodoChange={applyServerTodo}
            onStatusChange={(next) => { setSubmission(next); if (next.files.some((file) => file.scan_status === "clean")) onUpdated?.({ ...todo, todo_status_code: "done", todo_status_id: TODO_STATUS.done }); }} />
        </div>
        <div className="field-stack"><span className="field-label">{t("originLabel")}</span>
          {todo.task_package_name ? (
            <span title={t("fromPackageTitle")}><Badge variant="info">{todo.task_package_name}</Badge></span>
          ) : todo.protocol_id ? <a className="todo-edit-source" href={`/protocols/${todo.protocol_id}`}>
            <span className="todo-edit-source-icon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M6 3h8l4 4v14H6zM14 3v5h4" /></svg></span>
            <span><strong>{todo.protocol_number}{todo.protocol_title ? ` · ${todo.protocol_title}` : ''}</strong>{todo.block_title && <small>{t("agendaItemNamed", { title: todo.block_title })}</small>}</span><span className="todo-edit-source-arrow" aria-hidden="true">↗</span>
          </a> : todo.reference_link && /^https?:\/\//i.test(todo.reference_link) ? <a className="todo-edit-source" href={todo.reference_link} target="_blank" rel="noreferrer">{t("submissionBoxLink")} <span aria-hidden="true">↗</span></a> : <span className="muted">{todo.submission_assignment_id ? t("submissionBoxLink") : t("manuallyCreated")}</span>} {/* i18n-ok: JS-Ausdruck, kein UI-Text */}
          {/* 1.20: aus einem früheren Termin übernommen (Titel nur bei Sicht auf den Termin) */}
          {todo.taken_over_from ? <TakenOverFrom origin={todo.taken_over_from} /> : null}
          {/* Protokoll-Pendenz, die eine Abgabe führt: Abgabe-Link zusätzlich zum Protokoll */}
          {!todo.task_package_name && todo.protocol_id && todo.submission_assignment_id && todo.reference_link && /^https?:\/\//i.test(todo.reference_link) && <a className="todo-edit-source" href={todo.reference_link} target="_blank" rel="noreferrer">{t("submissionBoxLink")} <span aria-hidden="true">↗</span></a>}
        </div>
        {/* Feld «Projekt» (1.19 P2, Brief 67): Kinder einer Sammelpendenz folgen der Eltern-Pendenz */}
        {!isChild ? <ProjectLinkField kind="todo" itemId={todo.id} readOnly={!canEdit} /> : null}
      </div>
      <aside className="todo-edit-sidebar">
        <div className="field-stack">
          <span className="field-label">{t("assignedToLabel")}</span>
          {fieldsEditable && !participantsHidden ? <SearchableMultiSelect
            options={participants}
            getId={(person) => person.id}
            getLabel={(person) => person.display_name}
            isOptionSelectable={(person) => assignedIds.includes(person.id) || isParticipantSelectable(person)}
            values={assignedIds}
            triggerLabel={assignedLabel}
            triggerProps={{ "aria-label": t("assignedToLabel") }}
            onChange={(ids) => setDraft({
              ...draft,
              assigned_participant_ids: ids,
              assigned_participant_id: ids[0] ?? null,
              assigned_participant_name: ids.map((id) => participants.find((person) => person.id === id)?.display_name).filter(Boolean).join(", ") || null,
            })}
          /> : <span>{assignedLabel}</span>}
          {fieldsEditable && participantsHidden ? <span className="field-help">{t("assignNoPermission")}</span> : null}
          {fieldsEditable ? <AssignmentVisibilityWarning people={assigneePeople} visibility={assigneeVisibility} kind="todo" /> : null}
        </div>
        {canConvert && originalAssigneeIds.length > 1 ? <>
          <TodoCollectiveModeChoice value="shared" disabled={!editable} onChange={(mode) => { if (mode === "individual") void convertToCollective(); }} />
          <small className="field-help">{t("collective.editSharedHint")}</small>
        </> : null}
        <div className="field-stack"><span className="field-label">{isChild ? tOwn("yourDue") : t("dueFieldLabel")}</span>{fieldsEditable ? <TodoDueMenu todoId={todo.id} label={dueLabel} dueDate={draft.due_date} onApply={(patch, label) => { setDuePatch(patch); setDraft({ ...draft, ...patch, resolved_due_date: patch.due_date ?? null, resolved_due_label: label }); }} /> : <span>{dueLabel}</span>}
          {duePatch && <small className="muted">{t("appliedOnSaveHint")}</small>}
          {/* Stand der Frist und «Erinnern» (1.18, Design «Pendenz Erinnern»): Knopf neben dem Stand,
              darunter die letzte Erinnerung; erledigt: «Erledigt am …» ohne Erinnern */}
          {canRemind ? <TodoReminderControl todoId={todo.id} task={todo.task} dueDate={todo.resolved_due_date ?? null} overdue={overdueDays > 0} disabled={busy} statusText={dueStatus} /> : dueStatus ? <div className="todo-edit-due-status">{dueStatus}</div> : null} {/* i18n-ok: JS-Ausdruck, kein UI-Text */}
        </div>
        {ownFine ? <TodoOwnFineHint todo={draft} /> : null}
        {showFine && !isChild && <TodoFineSection todoId={todo.id} assigneeCount={assignedIds.length} onDraftChange={canEdit ? setFineDraft : undefined} />}
      </aside>
    </div>
    <footer className="todo-edit-footer">
      {canEdit && <button type="button" className="todo-edit-delete" disabled={busy} onClick={() => void remove()}>{t("deleteButton")}</button>}
      <div className="todo-edit-actions"><button type="button" className="button-secondary" disabled={busy} onClick={cancel}>{tCommon("cancel")}</button>{canEdit && <button type="button" className={canMarkDone ? "button-secondary" : "button-primary"} disabled={busy || uploading || !draft.task.trim()} onClick={() => void save()}>{busy ? t("savingEllipsis") : t("saveButton")}</button>}
        {!canEdit && ownOnly && <button type="button" className={canMarkDone ? "button-secondary" : "button-primary"} disabled={busy} onClick={() => void saveOwn()}>{busy ? t("savingEllipsis") : t("saveButton")}</button>}
        {canMarkDone && <button type="button" className="button-primary" disabled={busy || uploading} onClick={markDone}>{tOwn("markDone")}</button>}</div>
    </footer>
  </Modal>;
}


/** «Übernommen aus ‹Termin› (Datum)» - Pendenz aus einem früheren Termin übernommen (1.20). */
function TakenOverFrom({ origin }: { origin: NonNullable<TodoListItem["taken_over_from"]> }) {
  const t = useTranslations("todoTakeover");
  return (
    <span className="muted">
      {origin.visible && origin.title
        ? t("takenOverFrom", { title: origin.title, date: origin.event_date ? formatDate(origin.event_date) : "" })
        : t("takenOverFromHidden")}
    </span>
  );
}
