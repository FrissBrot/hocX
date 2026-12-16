"use client";

import "@/app/styles/todos-dialogs.css";
import "@/app/styles/todos-create.css";

import { useId, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { Modal } from "@/components/ui/modal";
import { ActionIcon } from "@/components/ui/action-icons";
import { TagInput } from "@/components/ui/tag-input";
import { DateInput } from "@/components/ui/date-input";
import { RichTextEditor } from "@/components/ui/rich-text-editor";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Switch } from "@/components/ui/switch";
import { FileTypeIcon } from "@/components/files/file-type-icon";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { useParticipantSelectable } from "@/contexts/participant-date-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatCombo, type KeyNameTranslator } from "@/lib/keyboard/registry";
import { useShortcut } from "@/lib/keyboard/use-shortcut";
import { useIsApple } from "@/lib/search/shortcuts";
import { formatFileSize } from "@/lib/utils/format";
import { smartDateCandidates } from "@/lib/utils/smart-dates";
import type { ParticipantSummary, TodoBlock, TodoDetailFile, TodoListItem } from "@/types/api";
import { TodoFilePicker } from "./todo-file-picker";
import { TodoFileDropOverlay, TodoPendingUploadItems, useTodoDialogDropzone } from "./todo-file-drop";
import { useTodoFileUpload } from "./use-todo-file-upload";
import { useAssignmentVisibility } from "@/lib/participants/assignment-visibility";
import { AssignmentVisibilityWarning } from "@/components/ui/assignment-visibility-warning";
import { TodoCollectiveModeChoice, type CompletionMode } from "./todo-collective-parts";
import { TodoCreatePeople, useTodoAssignGroups } from "./todo-create-people";
import { useCreateSubmissionFromTodo } from "./use-create-submission-from-todo";

type StatusCode = "open" | "in_progress" | "done";
type QuickDue = "nextSession" | "inTwoWeeks" | "endOfNextMonth";

/**
 * «Neue Pendenz» (1.15, Paket E, Design s5): Titel gross oben; links Verantwortliche als Chips
 * (Person oder Gruppe), bei mehreren Personen die Wahl «Jede Person einzeln» / «Gemeinsam», Notizen
 * und «Als Abgabe einsammeln»; rechts Fälligkeit mit Schnellwahl, Tags und - nur mit Kassenrecht -
 * die Busse. Status, Dateien und Protokoll liegen eingeklappt unter «Weitere Angaben» (Entscheid E8).
 *
 * Angelegt wird mit POST samt Zuständigen, danach verkettet: Notizen/Dateien (PUT /details), «keine
 * Busse» (PUT /fine, nur fines.manage) und «Als Abgabe einsammeln» (POST /create-submission, nur
 * submissions.manage). Scheitert ein Folgeschritt, bleibt die Pendenz bestehen und ein Toast sagt,
 * was fehlt. Strg/⌘+Enter erstellt, Alt+A schaltet die Abgabe um (Registry).
 */
export function TodoCreateModal({
  participants, participantsHidden = false, todoBlocks, tagSuggestions, onClose, onCreated,
  canUploadFiles = false, canUploadImages = false, canCollectSubmission = false, canSetFine = false,
}: {
  /** Ohne participants.read keine Personenliste: Hinweis statt leerer Auswahl (A-11) */
  participantsHidden?: boolean;
  /** Dateien hochladen (Ziehen ins Popup, «Datei hochladen …»): files.manage. Die Datei landet
   * sofort in der Ablage und wird beim «Erstellen» mit der neuen Pendenz verknüpft. */
  canUploadFiles?: boolean;
  /** Bilder dabei annehmen: photos.manage */
  canUploadImages?: boolean;
  /** «Als Abgabe einsammeln» beim Erstellen: submissions.manage (Entscheid E7) */
  canCollectSubmission?: boolean;
  /** Busse beim Erstellen: nur mit Kassenrecht (fines.manage) und aktiven Pendenzen-Bussen (E7) */
  canSetFine?: boolean;
  participants: ParticipantSummary[];
  todoBlocks: TodoBlock[];
  tagSuggestions: string[];
  onClose: () => void;
  onCreated: (todo: TodoListItem) => void;
}) {
  const t = useTranslations("todos");
  const tc = useTranslations("todosCreate");
  const tCommon = useTranslations("common");
  const tKeys = useTranslations("common.keys");
  const locale = useLocale();
  const apple = useIsApple();
  const showToast = useToast();
  const createSubmission = useCreateSubmissionFromTodo();
  const isParticipantSelectable = useParticipantSelectable();
  const groups = useTodoAssignGroups(!participantsHidden);
  const scopeRef = useRef<HTMLDivElement | null>(null);
  const moreId = useId();
  const [task, setTask] = useState("");
  const [status, setStatus] = useState<StatusCode>("open");
  const [tags, setTags] = useState<string[]>([]);
  const [notes, setNotes] = useState("");
  const [files, setFiles] = useState<TodoDetailFile[]>([]);
  const [assignedIds, setAssignedIds] = useState<string[]>([]);
  const [addedGroups, setAddedGroups] = useState<string[]>([]);
  // Mehrere Personen: Standard wie im Design «Jede Person einzeln»
  const [completionMode, setCompletionMode] = useState<CompletionMode>("individual");
  const severalPeople = assignedIds.length > 1;
  const individual = severalPeople && completionMode === "individual";
  const [dueDate, setDueDate] = useState("");
  const [dueNextSession, setDueNextSession] = useState(false);
  const [blockId, setBlockId] = useState("");
  const [collect, setCollect] = useState(false);
  const [collectLink, setCollectLink] = useState(false);
  const [fineOn, setFineOn] = useState(true);
  const [moreOpen, setMoreOpen] = useState(false);
  // Warnung, wenn eine zugewiesene Person die Pendenz mit ihren Rollen nicht sieht (1.12.2)
  const assigneeVisibility = useAssignmentVisibility(
    { kind: "todo", protocolId: todoBlocks.find((block) => String(block.block_id) === blockId)?.protocol_id ?? null },
    assignedIds,
  );
  const [busy, setBusy] = useState(false);
  const upload = useTodoFileUpload({
    attachedIds: files.map((file) => file.id),
    onAttach: (file) => setFiles((current) => current.some((item) => item.id === file.id) ? current : [...current, file]),
    canUploadImages,
  });
  const uploadEnabled = canUploadFiles && !busy;
  const dropzone = useTodoDialogDropzone((dropped) => void upload.uploadFiles(dropped), uploadEnabled);
  const uploading = upload.pending.length > 0;
  /** Abbrechen/Schliessen: hier hochgeladene, nicht gespeicherte Dateien in den Papierkorb. */
  const cancel = () => { upload.discardUnlinked(); onClose(); };
  const showFileList = files.length > 0 || uploading;
  // Hereingezogene Dateien oder ein gewähltes Protokoll halten «Weitere Angaben» offen
  const showMore = moreOpen || showFileList || Boolean(blockId) || status !== "open";

  // «Als Abgabe einsammeln» wie im Design nur für eine Person oder «Jede Person einzeln»
  const collectOffered = canCollectSubmission && !participantsHidden && (!severalPeople || completionMode === "individual");
  const collectReady = collectOffered && assignedIds.length > 0;
  const collectActive = collect && collectReady;

  const quickDue = useMemo(() => {
    const candidates = smartDateCandidates("", new Date());
    const date = (kind: string) => candidates.find((candidate) => candidate.kind === kind)?.date ?? "";
    const endOfNextMonth = date("endOfNextMonth");
    const month = endOfNextMonth ? new Intl.DateTimeFormat(locale, { month: "long" }).format(new Date(`${endOfNextMonth}T12:00:00`)) : "";
    return [
      { kind: "nextSession" as QuickDue, date: "", label: tc("due.nextSession") },
      { kind: "inTwoWeeks" as QuickDue, date: date("inTwoWeeks"), label: tc("due.inTwoWeeks") },
      { kind: "endOfNextMonth" as QuickDue, date: endOfNextMonth, label: tc("due.endOfMonth", { month }) },
    ];
  }, [locale, tc]);

  function pickQuickDue(kind: QuickDue, date: string) {
    if (kind === "nextSession") { setDueNextSession(true); setDueDate(""); return; }
    setDueNextSession(false);
    setDueDate(date);
  }

  async function create() {
    const trimmed = task.trim();
    if (!trimmed || busy || uploading) return;
    setBusy(true);
    try {
      const url = blockId ? `/api/protocol-element-blocks/${blockId}/todos` : `/api/todos`;
      const created = await browserApiFetch<TodoListItem>(url, {
        method: "POST",
        body: JSON.stringify({
          task: trimmed, tags, todo_status_id: TODO_STATUS[status],
          due_date: dueNextSession ? null : dueDate || null,
          ...(dueNextSession ? { due_marker: "next_session" } : {}),
          ...(assignedIds.length > 0 ? { assigned_participant_ids: assignedIds, completion_mode: severalPeople ? completionMode : "shared" } : {}),
        }),
      });
      let result = created;
      if (notes.trim() || files.length > 0) {
        await browserApiFetch(`/api/protocol-todos/${created.id}/details`, {
          method: "PUT",
          body: JSON.stringify({ notes, file_ids: files.map((file) => file.id) }),
        });
      }
      // Gespeichert: nur, was hochgeladen und wieder entfernt wurde, geht in den Papierkorb
      upload.discardUnlinked(files.map((file) => file.id));
      if (canSetFine && !fineOn) {
        // Standard ist «automatisch» (fine_mode auto); nur «keine Busse» muss gesetzt werden
        try {
          await browserApiFetch(`/api/protocol-todos/${created.id}/fine`, { method: "PUT", body: JSON.stringify({ fine_mode: "none" }) });
        } catch {
          showToast(tc("fine.failed"), "error");
        }
      }
      if (collectActive) {
        // Meldet Erfolg (mit «Link kopieren»/«Anpassen») und Fehler selbst; die Pendenz bleibt so oder so
        const submission = await createSubmission(created.id, { accessMode: collectLink ? "link" : "internal" });
        if (submission) result = submission.todo;
      }
      onCreated(result);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("createFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  useShortcut("todos.create", () => { void create(); }, { scopeRef });
  useShortcut("protocol.quickTodoCollect", () => {
    if (!collectReady || busy) return false;
    setCollect((value) => !value);
  }, { scopeRef, enabled: collectOffered });

  const keyName = tKeys as unknown as KeyNameTranslator;
  const submitLabel = individual
    ? (collectActive ? tc("submit.collectiveWithCollect") : tc("submit.collective"))
    : (collectActive ? tc("submit.createWithCollect") : tc("submit.create"));

  return <Modal open title={t("createModalTitle")} className="todo-edit-modal todo-create-modal" hideCloseButton onEscape={() => { if (!busy) cancel(); }} onClose={() => { if (!busy) cancel(); }}>
    <div className="todo-create-scope" ref={scopeRef}>
      <TodoFileDropOverlay active={dropzone.isDragging} />
      <header className="todo-edit-heading" ref={dropzone.anchorRef}>
        <div className="todo-edit-eyebrow">{t("createEyebrow")}</div>
        <input aria-label={t("colTask")} className="todo-edit-title" value={task} placeholder={t("taskPlaceholder")} autoFocus disabled={busy}
          onChange={(event) => setTask(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter" && !event.ctrlKey && !event.metaKey) { event.preventDefault(); void create(); } }} />
        <button type="button" className="todo-edit-close" title={tCommon("close")} aria-label={tCommon("close")} disabled={busy} onClick={cancel}><ActionIcon name="close" /></button>
      </header>
      <div className="todo-edit-body">
        <div className="todo-edit-main">
          {participantsHidden ? <div className="field-stack">
            <span className="field-label">{t("assignedToLabel")}</span>
            <span className="field-help" data-testid="todo-assign-no-permission">{t("assignNoPermission")}</span>
          </div> : <div className="field-stack">
            <TodoCreatePeople
              participants={participants}
              groups={groups}
              values={assignedIds}
              onChange={(ids) => { setAssignedIds(ids); if (ids.length === 0) setAddedGroups([]); }}
              isSelectable={isParticipantSelectable}
              disabled={busy}
              addedGroups={addedGroups}
              onGroupAdded={(name) => setAddedGroups((current) => current.includes(name) ? current : [...current, name])}
            />
            <AssignmentVisibilityWarning
              people={assignedIds.map((id) => ({ id, name: participants.find((person) => person.id === id)?.display_name ?? "" }))}
              visibility={assigneeVisibility}
              kind="todo"
            />
          </div>}
          {severalPeople ? <TodoCollectiveModeChoice value={completionMode} onChange={setCompletionMode} disabled={busy} columns={true}
            note={completionMode === "individual" ? tc("mode.noteIndividual", { count: assignedIds.length }) : tc("mode.noteShared", { count: assignedIds.length })} /> : null}
          {/* Plain div, kein <label>: der RichTextEditor hat Toolbar-Buttons vor dem Eingabefeld */}
          <div className="field-stack todo-edit-notes"><span className="field-label">{individual ? tc("notes.forAll") : t("notesLabel")}</span>
            <RichTextEditor value={notes} onChange={setNotes} placeholder={individual ? tc("notes.placeholderAll") : t("notesPlaceholder")} />
          </div>
          {collectOffered ? <div className="todo-create-collect" data-testid="todo-create-collect">
            <label className="todo-create-option">
              <input type="checkbox" checked={collectActive} disabled={busy || !collectReady} onChange={(event) => setCollect(event.target.checked)}
                aria-keyshortcuts="Alt+A" />
              <span className="todo-create-option-text">
                <strong>{tc("collect.label")} <kbd className="todo-create-kbd">{formatCombo("Alt+A", apple, keyName)}</kbd></strong>
                <small>{!collectReady ? tc("collect.needsPerson") : individual ? tc("collect.helpCollective") : tc("collect.helpSingle")}</small>
              </span>
            </label>
            {collectActive ? <label className="todo-create-option todo-create-option-sub">
              <input type="checkbox" checked={collectLink} disabled={busy} onChange={(event) => setCollectLink(event.target.checked)} />
              <span className="todo-create-option-text">
                <strong>{tc("collect.link")}</strong>
                <small>{tc("collect.linkHelp")}</small>
              </span>
            </label> : null}
          </div> : null}
          <div className="todo-create-more">
            <button type="button" className="button-ghost todo-create-more-toggle" aria-expanded={showMore} aria-controls={moreId} onClick={() => setMoreOpen(!showMore)}>
              <ActionIcon name={showMore ? "chevronDown" : "chevronRight"} />
              <span>{tc("more.toggle")}</span>
              {!showMore ? <small className="muted">{tc("more.summary")}</small> : null}
            </button>
            <div id={moreId} className="todo-create-more-body" hidden={!showMore}>
              <div className="field-stack"><span className="field-label" id="todo-create-status-label">{t("statusLabel")}</span>
                <div className="todo-edit-status" role="group" aria-labelledby="todo-create-status-label">
                  {([["open", t("statusOpenLabel")], ["in_progress", t("statusInProgressLabel")], ["done", t("statusDoneLabel")]] as const).map(([code, label]) => (
                    <button key={code} type="button" aria-pressed={status === code} disabled={busy} onClick={() => setStatus(code)}>{label}</button>
                  ))}
                </div>
              </div>
              <div className="field-stack"><span className="field-label">{t("filesLabel")}</span>
                {showFileList ? <ul className="todo-edit-files">
                  {files.map((file) => <li key={file.id}>
                    <a className="todo-edit-file" href={file.content_url} target="_blank" rel="noreferrer">
                      <FileTypeIcon name={file.original_name} />
                      <span className="todo-file-name">{file.original_name}</span>
                      {file.file_size_bytes != null && <small className="muted">{formatFileSize(file.file_size_bytes)}</small>}
                    </a>
                    <button type="button" className="button-icon-soft-sm" aria-label={t("removeFile", { name: file.original_name })} title={t("removeFile", { name: file.original_name })}
                      onClick={() => setFiles((current) => current.filter((item) => item.id !== file.id))}><ActionIcon name="close" /></button>
                  </li>)}
                  <TodoPendingUploadItems pending={upload.pending} />
                </ul> : null}
                <TodoFilePicker excludeIds={files.map((file) => file.id)} onPick={(file) => setFiles((current) => [...current, file])} onUploadFiles={uploadEnabled ? (dropped) => void upload.uploadFiles(dropped) : undefined} />
              </div>
              <div className="field-stack">
                <span className="field-label">{t("protocolLabel")}</span>
                <SearchableSelect
                  options={todoBlocks}
                  getId={(block) => block.block_id}
                  getLabel={(block) => `${block.protocol_number}${block.protocol_title ? ` · ${block.protocol_title}` : ""}${block.block_title ? ` — ${block.block_title}` : ""}`}
                  value={blockId || null}
                  onChange={(block) => setBlockId(block ? String(block.block_id) : "")}
                  nullLabel={t("noProtocolOption")}
                />
                <small className="muted">{t("protocolHelp")}</small>
              </div>
            </div>
          </div>
        </div>
        <aside className="todo-edit-sidebar">
          <div className="field-stack">
            <span className="field-label">{individual ? tc("due.labelAll") : tc("due.label")}</span>
            <DateInput value={dueDate} onChange={(value) => { setDueDate(value); if (value) setDueNextSession(false); }} />
            <div className="todo-create-due-quick" role="group" aria-label={tc("due.quickLabel")}>
              {quickDue.map((option) => {
                const pressed = option.kind === "nextSession" ? dueNextSession : !dueNextSession && Boolean(option.date) && dueDate === option.date;
                return <button key={option.kind} type="button" className="todo-create-due-chip" aria-pressed={pressed} disabled={busy}
                  onClick={() => pickQuickDue(option.kind, option.date)}>{option.label}</button>;
              })}
            </div>
            {dueNextSession ? <small className="muted" data-testid="todo-create-due-next-session">{tc("due.nextSessionSet")}</small> : null}
          </div>
          <div className="field-stack"><span className="field-label">{t("colTags")}</span>
            <TagInput value={tags.join(",")} onChange={(value) => setTags(value.split(",").map((tag) => tag.trim()).filter(Boolean))} suggestions={tagSuggestions} alwaysShowPlaceholder placeholder={t("addTagPlaceholder")} />
          </div>
          {canSetFine ? <div className="todo-create-fine" data-testid="todo-create-fine">
            <span className="field-label">{tc("fine.title")}</span>
            <Switch checked={fineOn} onChange={setFineOn} disabled={busy} label={tc("fine.switchLabel")} help={fineOn ? tc("fine.on") : tc("fine.off")} />
            {fineOn ? <small className="muted">{individual ? tc("fine.noteIndividual") : tc("fine.noteShared")}</small> : null}
          </div> : null}
        </aside>
      </div>
      <footer className="todo-edit-footer todo-create-footer">
        <span className="muted todo-create-hint">{tc("submit.hint", { shortcut: formatCombo("Mod+Enter", apple, keyName) })}</span>
        <div className="todo-edit-actions">
          <button type="button" className="button-secondary" disabled={busy} onClick={cancel}>{tCommon("cancel")}</button>
          <button type="button" className="button-primary" disabled={busy || uploading || !task.trim()} aria-keyshortcuts="Control+Enter Meta+Enter" onClick={() => void create()}>{busy ? t("creatingEllipsis") : submitLabel}</button>
        </div>
      </footer>
    </div>
  </Modal>;
}
