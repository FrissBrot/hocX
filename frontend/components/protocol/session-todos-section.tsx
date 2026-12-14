"use client";

import { useTranslations } from "next-intl";

import { TodoAssigneeMenu } from "@/components/todos/todo-assignee-menu";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { formatDateRange } from "@/lib/utils/format";
import { EventSummary, ParticipantSummary, ProtocolSummary, ProtocolTodo, TodoListItem } from "@/types/api";
import { TODO_STATUS, TodoMenuOption, TodoMenuSearchList, TodoMiniMenu, TrackedTaskText, formatShortDate } from "@/components/protocol/protocol-editor-shared";
import { TodoTaskInput } from "@/components/protocol/todo-task-input";
import { TodoAssigneeAvatar, TodoDeleteButton, TodoDueChip, TodoDueLeading, TodoToggleMark, isLaterAssignee, protocolTodoDue, todoDoneLabel, todoDueBadgeLabel, todoDueTriggerClass, todoLaterPeople } from "@/components/protocol/protocol-todo-display";
import { localDateToday } from "@/lib/utils/participant-membership";
import { AssignmentLaterMark, AssignmentVisibilityBlockNote, AssignmentVisibilityWarning } from "@/components/ui/assignment-visibility-warning";
import { useAssignmentVisibility } from "@/lib/participants/assignment-visibility";

type DueDraft =
  | { type: "none" }
  | { type: "date"; date: string }
  | { type: "next_session" }
  | { type: "event"; eventId: string; eventTitle: string };

export function SessionTodosSection({
  sectionTag,
  todos,
  pendingTodos = [],
  isReadOnly,
  trackChangesActive = false,
  participants,
  dueEvents,
  protocol,
  onUpdate,
  onDelete,
  onPendingUpdate,
  onPendingDone,
  onAcceptTrackedChange,
  onResizeTask,
}: {
  sectionTag: string;
  todos: ProtocolTodo[];
  pendingTodos?: TodoListItem[];
  isReadOnly: boolean;
  trackChangesActive?: boolean;
  participants: ParticipantSummary[];
  dueEvents: EventSummary[];
  protocol: ProtocolSummary;
  onUpdate: (blockId: string, todoId: string, patch: Partial<ProtocolTodo>) => Promise<void>;
  onDelete: (blockId: string, todoId: string) => Promise<void>;
  onPendingUpdate: (updated: Partial<TodoListItem> & { id: string }) => void;
  onPendingDone: (todoId: string) => void;
  onAcceptTrackedChange?: (blockId: string, todoId: string) => void;
  /** Höhe des Textfelds nachführen, wo der Browser kein field-sizing kann */
  onResizeTask?: (target: HTMLTextAreaElement) => void;
}) {
  const t = useTranslations("protocols.todos");
  const tTodos = useTranslations("todos");
  const tSession = useTranslations("protocols.sessionPanel");
  const tTables = useTranslations("protocols.tables");
  const tProtocols = useTranslations("protocols");
  const showToast = useToast();
  // Warnung, wenn eine zugewiesene Person die Pendenz mit ihren Rollen nicht sieht (1.12.2)
  const assigneeVisibility = useAssignmentVisibility({ kind: "todo", protocolId: protocol.id }, todos.map((todo) => todo.assigned_participant_id), !isReadOnly);
  // Personen mit Pendenzen, die sie erst nach dem Abschluss sehen: je Person einmal mit Anzahl (ein Hinweis je Block)
  const laterPeople = todoLaterPeople(todos);
  if (todos.length === 0 && pendingTodos.length === 0) return null;
  if (!sectionTag) return null;

  function sessionDueLabel(todo: ProtocolTodo) {
    if (todo.due_marker === "next_session") return todo.resolved_due_date ? `${formatShortDate(todo.resolved_due_date)} (${t("nextSession")})` : t("nextSession");
    if (todo.due_event_id) { const lbl = todo.resolved_due_label ?? t("event"); return todo.resolved_due_date ? `${formatShortDate(todo.resolved_due_date)} (${lbl})` : lbl; }
    if (todo.due_date) return formatShortDate(todo.due_date);
    return t("noDueDate");
  }

  return (
    <section className="card editor-block-card">
      <div className="editor-panel-header">
        <div>
          <div className="eyebrow">{t("eyebrow")}</div>
          <h3>{sectionTag}</h3>
        </div>
      </div>
      {pendingTodos.length > 0 && (
        <div className="todo-list todo-rows todo-list-pending">
          <div className="todo-pending-header">{t("pendingHeader")}</div>
          {pendingTodos.map((todo) => {
            const isClosedElsewhere = !!todo.closed_in_protocol_id;
            const isDirectlyDone = todo.todo_status_code === "done" || todo.todo_status_code === "cancelled";
            const isResolved = isClosedElsewhere || isDirectlyDone;
            return (
              <article className={`todo-card todo-card-compact todo-card-pending${isResolved ? " todo-card-done" : ""}`} key={todo.id}>
                <button
                  type="button"
                  className={`todo-toggle${isResolved ? " todo-toggle-done" : ""}`}
                  disabled={isReadOnly || isResolved}
                  aria-label={tProtocols("markTodoDone")}
                  onClick={async () => {
                    if (isReadOnly || isResolved) return;
                    try {
                      await browserApiFetch(`/api/protocol-todos/${todo.id}`, {
                        method: "PATCH",
                        body: JSON.stringify({ closed_in_protocol_id: protocol.id }),
                      });
                      onPendingUpdate({ id: todo.id, closed_in_protocol_id: protocol.id });
                    } catch (error) {
                      showToast(error instanceof Error ? error.message : t("closeFailed"), "error");
                    }
                  }}
                >
                  <TodoToggleMark done={isResolved} />
                </button>
                <div className="todo-main todo-main-compact">
                  <span className={`todo-task-text${isResolved ? " todo-task-done" : ""}`}>{todo.task}</span>
                  <div className="todo-pending-meta">
                    <span className="todo-pending-origin">
                      {todo.protocol_number ? t("protocolLabel", { number: todo.protocol_number }) : ""}
                      {todo.protocol_date ? ` · ${formatShortDate(todo.protocol_date)}` : ""}
                    </span>
                    {isResolved && <span className="todo-pending-resolved">{t("done")}</span>}
                  </div>
                  {!isReadOnly && !isResolved && (
                    <div className="todo-inline-meta">
                      <TodoAssigneeMenu
                        label={todo.assigned_participant_name ?? t("noAssignee")}
                        leading={<TodoAssigneeAvatar name={todo.assigned_participant_name} />}
                        participants={participants}
                        activeId={todo.assigned_participant_id}
                        onChange={async (option) => {
                          try {
                            await browserApiFetch(`/api/protocol-todos/${todo.id}`, {
                              method: "PATCH",
                              body: JSON.stringify({ assigned_participant_id: option.id }),
                            });
                            onPendingUpdate({ id: todo.id, assigned_participant_id: option.id, assigned_participant_name: option.display_name });
                          } catch (error) {
                            showToast(error instanceof Error ? error.message : t("assigneeChangeFailed"), "error");
                          }
                        }}
                      />
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
      <div className="todo-list todo-rows">
        {todos.map((todo) => {
          const isDone = todo.todo_status_code === "done";
          const isClosedElsewhere = !!todo.closed_in_protocol_id;
          const isPendingDelete = trackChangesActive && !!todo.pending_delete;
          const isLocked = isClosedElsewhere || isPendingDelete;
          const isTrackedAdded = trackChangesActive && todo.tracked_change === "added";
          const trackedBeforeTask = trackChangesActive && todo.tracked_change === "changed" ? todo.tracked_change_before_json?.task : undefined;
          const due = protocolTodoDue(todo, localDateToday());
          const dueTone = due.tone;
          return (
            <article className={`todo-card todo-card-compact${isDone ? " todo-card-done todo-card-strike" : ""}${isLocked ? " todo-card-locked" : ""}${isPendingDelete ? " todo-tracked-pending-delete" : ""}`} key={todo.id}>
              <button
                type="button"
                className={`todo-toggle${isDone || isLocked ? " todo-toggle-done" : ""}`}
                disabled={isReadOnly || isLocked}
                aria-label={isDone ? tProtocols("reopenTodo") : tProtocols("markTodoDone")}
                onClick={() => {
                  if (!isReadOnly && !isLocked) void onUpdate(todo.protocol_element_block_id, todo.id, {
                    todo_status_id: isDone ? TODO_STATUS.open : TODO_STATUS.done,
                    completed_at: isDone ? null : new Date().toISOString(),
                  });
                }}
              >
                <TodoToggleMark done={isDone || isLocked} />
              </button>
              <div className="todo-main todo-main-compact">
                {!isReadOnly && !isLocked ? (
                  // Im Protokoll erstellte Pendenzen: Text direkt hier bearbeiten (wie in Pendenzen-
                  // Blöcken). Im Nachverfolgungsmodus steht der alte Text durchgestrichen darüber.
                  <>
                    {trackedBeforeTask && <div className="tracked-strike tracked-before-caption">{trackedBeforeTask}</div>}
                    <TodoTaskInput
                      className={`todo-input${isTrackedAdded || trackedBeforeTask ? " tracked-underline" : ""}`}
                      value={todo.task}
                      readOnly={false}
                      onResize={(target) => onResizeTask?.(target)}
                      onSave={(task) => void onUpdate(todo.protocol_element_block_id, todo.id, { task })}
                    />
                  </>
                ) : (
                  <div className="u-flex u-center u-gap-2">
                    <span className="todo-task-text">
                      <TrackedTaskText
                        todo={todo}
                        trackChangesActive={trackChangesActive}
                        onAccept={onAcceptTrackedChange ? () => onAcceptTrackedChange(todo.protocol_element_block_id, todo.id) : undefined}
                      />
                    </span>
                    {isLocked && !isPendingDelete && <span className="todo-closed-elsewhere-badge">{t("closedLaterBadge")}</span>}
                  </div>
                )}
                {!isReadOnly && !isLocked && (
                  <div className="todo-inline-meta">
                    <TodoAssigneeMenu
                      label={todo.assigned_participant_name ?? t("noAssignee")}
                      leading={
                        <>
                          <TodoAssigneeAvatar name={todo.assigned_participant_name} />
                          {isLaterAssignee(assigneeVisibility, todo.assigned_participant_id) ? <AssignmentLaterMark name={todo.assigned_participant_name} /> : null}
                        </>
                      }
                      participants={participants}
                      activeId={todo.assigned_participant_id}
                      onChange={(option) => void onUpdate(todo.protocol_element_block_id, todo.id, { assigned_participant_id: option.id })}
                    />
                    {isDone && todoDoneLabel(todo.completed_at, tTables) ? (
                      <TodoDueChip tone={dueTone} label={todoDoneLabel(todo.completed_at, tTables) ?? ""} />
                    ) : (
                    <TodoMiniMenu label={todoDueBadgeLabel(due, sessionDueLabel(todo), tTables)} title={sessionDueLabel(todo)} compact align="end"
                      triggerClassName={todoDueTriggerClass(dueTone)} leading={<TodoDueLeading tone={dueTone} />}>
                      {(closeMenu) => (
                        <>
                          <div className="mini-menu-section">
                            <TodoMenuOption label={t("noDueDate")} active={!todo.due_date && !todo.due_event_id && !todo.due_marker}
                              onClick={() => { void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: null, due_event_id: null, due_marker: null }); closeMenu(); }} />
                            <TodoMenuOption label={t("freeDate")} active={!!todo.due_date && !todo.due_event_id && !todo.due_marker}
                              onClick={() => { void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: todo.due_date ?? protocol.protocol_date, due_event_id: null, due_marker: null }); closeMenu(); }} />
                            <TodoMenuOption label={t("nextSession")} active={todo.due_marker === "next_session"}
                              onClick={() => { void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: null, due_event_id: null, due_marker: "next_session" }); closeMenu(); }} />
                          </div>
                          {/* Freies Datum im Menü statt als zweites Feld in der Zeile (Fälligkeit nur einmal, wie im Pendenzen-Block) */}
                          <div className="mini-menu-section">
                            <label className="field-stack todo-due-menu-date">
                              <span className="field-label">{t("freeDate")}</span>
                              <DateInput
                                value={todo.due_date && !todo.due_event_id && !todo.due_marker ? todo.due_date : ""}
                                onChange={(value) => {
                                  if (!value) return;
                                  void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: value, due_event_id: null, due_marker: null });
                                }}
                              />
                            </label>
                          </div>
                          {/* Immer mit Suche: smarte Datumsvorschläge auch ohne Termine */}
                          {(
                            <div className="mini-menu-section">
                              {dueEvents.length > 0 && <div className="mini-menu-section-title">{t("events")}</div>}
                              <TodoMenuSearchList
                                items={dueEvents}
                                searchPlaceholder={tTodos("dueSearchPlaceholder")}
                                onPickDate={(date) => { void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: date, due_event_id: null, due_marker: null }); closeMenu(); }}
                                getKey={(event) => event.id}
                                getLabel={(event) => event.title}
                                getSubtle={(event) => formatDateRange(event.event_date, event.event_end_date ?? null)}
                                isActive={(event) => todo.due_event_id === event.id}
                                onPick={(event) => { void onUpdate(todo.protocol_element_block_id, todo.id, { due_date: null, due_event_id: event.id, due_marker: null }); closeMenu(); }}
                              />
                            </div>
                          )}
                        </>
                      )}
                    </TodoMiniMenu>
                    )}
                  </div>
                )}
                {!isReadOnly && !isLocked && todo.assigned_participant_id ? (
                  <AssignmentVisibilityWarning
                    compact
                    hideLater
                    people={[{ id: String(todo.assigned_participant_id), name: todo.assigned_participant_name ?? "" }]}
                    visibility={assigneeVisibility}
                    kind="todo"
                  />
                ) : null}
                {todo.submission_assignment_id ? (
                  <div className="todo-tags-row">
                    <Badge variant="info">{tSession("collect.badge")}</Badge>
                  </div>
                ) : null}
              </div>
              {!isReadOnly && !isLocked && (
                <span className="todo-row-actions">
                  <TodoDeleteButton onDelete={() => void onDelete(todo.protocol_element_block_id, todo.id)} />
                </span>
              )}
            </article>
          );
        })}
      </div>
      {!isReadOnly ? <AssignmentVisibilityBlockNote people={laterPeople} visibility={assigneeVisibility} /> : null}
    </section>
  );
}
