"use client";

import { useParticipantSelectable } from "@/contexts/participant-date-context";
import { useParticipantNameSource } from "@/contexts/participant-directory-context";

import { Dispatch, Fragment, ReactNode, SetStateAction, memo, useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { FinanceTransactionForm } from "@/components/protocol/finance-transaction-form";
import { FinanceDecisionBlock } from "@/components/protocol/finance-decision-block";
import { TodoTaskInput } from "@/components/protocol/todo-task-input";

import { useConfirm } from "@/contexts/confirm-context";
import { restoreFine, useFineDelete } from "@/components/finances/fine-delete";
import { useToast } from "@/contexts/toast-context";
import { Badge } from "@/components/ui/badge";
import { useMatrixCircleBindings } from "@/lib/reading-circles/matrix-bindings";
import { ActionIcon } from "@/components/ui/action-icons";
import { TodoAssigneeMenu } from "@/components/todos/todo-assignee-menu";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { canCollectAsSubmission } from "@/components/todos/use-create-submission-from-todo";
import { StructuredListTable, TrackedEntryInfo } from "@/components/lists/structured-list-table";
import { PeopleBlockView } from "@/components/protocol/people-block-view";
import type { PeopleSnapshot } from "@/lib/protocol/people-block";
import { TODO_DUE_PRESETS, todoDuePresetDate } from "@/lib/utils/todo-due";
import { DateInput } from "@/components/ui/date-input";
import { TimeInput } from "@/components/ui/time-input";
import { LazyRichTextEditor as RichTextEditor } from "@/components/ui/rich-text-editor-lazy";
import { formatTimeValue } from "@/lib/utils/time";
import { eventFieldSelectionPatch } from "@/lib/utils/event-patch";
import { TrackedChangeHideButton } from "@/components/ui/tracked-change-hide-button";
import { Modal } from "@/components/ui/modal";
import { LightboxImage } from "@/components/ui/lightbox-image";
import { StructuredListEditModal } from "@/components/protocol/planning/structured-list-edit-modal";
import { EventOverviewModal } from "@/components/protocol/planning/event-overview-modal";
import { EventCalendarModal } from "@/components/events/event-calendar-modal";
import { fallbackTagColor } from "@/components/events/event-utils";
import { CheckboxCandidateModal, CandidateItem } from "@/components/protocol/planning/checkbox-candidate-modal";
import { EventDialog } from "@/components/events/event-dialog";
import { PlanningIconTrigger } from "@/components/protocol/planning/planning-icon-trigger";
import { AttendanceBoard } from "@/components/protocol/attendance-board";
import { EventRemoveDialog, eventTagWithout, matchingEventTags } from "@/components/protocol/planning/event-remove-dialog";
import { EventSeriesEntry, EventSeriesGroup } from "@/components/protocol/planning/event-series-group";
import { EventBlockPickerModal } from "@/components/protocol/planning/event-block-picker-modal";
import { TrackedWordDiff } from "@/components/protocol/tracked-word-diff";
import { ProtocolTextBlock } from "@/components/protocol/protocol-text-block";
import { ProtocolInlineTitle } from "@/components/protocol/protocol-inline-title";
import { AddBlockMenu, BlockOriginBadge, type EditorBlockType } from "@/components/protocol/protocol-block-actions";
import { blockKind } from "@/lib/protocol/block-kind";
import { reorderKeyDown } from "@/lib/a11y/reorder";
import { ProtocolSectionTitle } from "@/components/protocol/protocol-section-title";
import type { TextDraftStore } from "@/components/protocol/text-drafts";
import { fetchCycleEvents } from "@/lib/api/cycle-events";
import { TagInput } from "@/components/ui/tag-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { bumpStatsCharts } from "@/components/protocol/chart-block";
import { BlockLastChanged, LockBadge } from "@/components/protocol/collaboration-presence";
import { ListSnapshotStatus } from "@/components/protocol/list-snapshot-status";
import dynamic from "next/dynamic";
import { hiddenBlockCount } from "@/components/protocol/hidden-block";
import type { BlockChangesStore } from "@/lib/collab/block-changes-store";
import { storedMatrixCell, withMatrixCell } from "@/lib/collab/matrix-cells";
import { type CollabFieldLocks, useFieldLocksSignature } from "@/lib/hooks/use-protocol-collaboration";
import { TagConfig } from "@/lib/hooks/use-tag-config";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateRange, formatDateTime } from "@/lib/utils/format";
import { getCycleYear } from "@/lib/utils/cycle";
import { filterFines, filterTransactions, useBalancesAsOf, useProtocolPeriod } from "@/lib/element-types/period";
import { applyEventFilter, blockEventFilter, eventFilterTagText, eventMatchesFilter, normalizeEventFilter, splitTags, type EventFilter } from "@/lib/element-types/event-filter";
import {
  AttendanceFine,
  AttendanceFineListItem,
  EventPatch,
  EventSummary,
  FinanceAccount,
  FinanceTransaction,
  LinkedTodo,
  ListValues,
  ParticipantSummary,
  ProtocolElement,
  ProtocolImage,
  ProtocolSummary,
  ProtocolTodo,
  RowListSnapshot,
  StructuredListDefinition,
  StructuredListEntry,
  TemplateSummary,
  TodoListItem,
  WholeListSnapshot,
} from "@/types/api";
import {
  MatrixEmbeddedBlock,
  ProtocolEventDraft,
  TODO_STATUS,
  TodoMenuOption,
  TodoMenuSearchList,
  TodoMiniMenu,
  asObject,
  blockEventPublicId,
  configuredSourceFields,
  protocolAttendanceParticipants,
  canCreateProtocolEventDraft,
  compareIsoDate,
  createInlineProtocolEventDraft,
  createMatrixEmbeddedBlock,
  createProtocolEventDraft,
  embeddedBlockSummary,
  eventRowTintStyle,
  formatFinanceAmount,
  formatShortDate,
  readMatrixEmbeddedBlock,
  trimSectionName,
  visibleBlockTitle,
} from "@/components/protocol/protocol-editor-shared";
import { attendanceFineConfig, runAttendanceChangeSerialized, syncAttendanceFine } from "@/components/protocol/attendance-fines";
import { MatrixEmbeddedBlockEditor } from "@/components/protocol/matrix-embedded-block-editor";
import { listRowFilter, resolveListDisplay } from "@/lib/lists/list-display";
import {
  MatrixAddColumnCard,
  MatrixBoardHeader,
  MatrixEmptyValue,
  MatrixEventChips,
  MatrixEventValue,
  MatrixPeopleChips,
  MatrixRowLabel,
  MatrixTableView,
  MatrixView,
  matrixColumnColorClass,
  readStoredMatrixView,
  storeMatrixView,
} from "@/components/protocol/matrix-board";
import { ChartBlockRenderer } from "@/components/protocol/chart-block-renderer";
import { SessionTodosSection } from "@/components/protocol/session-todos-section";
import { PdfOmittedHint } from "@/components/protocol/pdf-omitted-hint";
import { HelpPopover } from "@/components/ui/help-popover";
import { TodoAssigneeAvatar, TodoDeleteButton, TodoDueChip, TodoDueLeading, TodoProgress, TodoToggleMark, isLaterAssignee, protocolTodoDue, todoDoneLabel, todoDueBadgeLabel, todoDueTriggerClass, todoLaterPeople } from "@/components/protocol/protocol-todo-display";
import { TodoAddRow } from "@/components/protocol/todo-add-row";
import { localDateToday } from "@/lib/utils/participant-membership";
import { EventDateTile, EventListToolbar, EventLocation, EventSessionSeparator, EventTagLine, eventTagColor, eventTimeline } from "@/components/protocol/protocol-event-list-display";
import type { PdfCoverageEntry } from "@/components/protocol/use-pdf-coverage";
import { localIsoDate } from "@/lib/documents/todo-export-filter";
import { AssignmentLaterMark, AssignmentVisibilityBlockNote, AssignmentVisibilityWarning } from "@/components/ui/assignment-visibility-warning";
import { useAssignmentVisibility } from "@/lib/participants/assignment-visibility";

/** Terminfelder im Tabellenblock: Uhrzeiten über TimeInput, Texte als Markdown (wie im Terminformular). */
/** Bausteine mit statischer Darstellung ausserhalb des aktiven Blocks (L4). */
const STATIC_VIEW_TYPES = new Set(["text", "static_text", "bullet_list", "todo"]);

const EVENT_TIME_FIELDS = new Set(["start_time", "end_time", "spezial_time1", "spezial_time2"]);
const EVENT_MARKDOWN_FIELDS = new Set(["description", "program", "spezial_text1", "spezial_text2", "spezial_text3"]);

/** Listendefinition aus dem eingefrorenen Stand eines Blocks (A-4): für Leser ohne meetings.edit,
 * denen GET /api/lists fehlt. Name/Version sind nur Platzhalter; die Anzeige braucht die Spalten. */
export function frozenListDefinition(listId: string, snapshot: WholeListSnapshot): StructuredListDefinition {
  return {
    id: listId,
    tenant_id: "",
    name: "",
    description: null,
    columns: snapshot.columns,
    label_column_id: snapshot.label_column_id,
    responsible_column_id: snapshot.responsible_column_id,
    is_active: true,
    content_version: snapshot.synced_version,
    created_at: "",
    updated_at: "",
  };
}

function FocusedElementEditorImpl({
  collab,
  blockChanges,
  trackChangesActive,
  element,
  elementIndex,
  textDraftStore,
  activeBlockId = null,
  onActivateBlock,
  canRenameElement = false,
  canToggleElementHidden = false,
  onRenameElement,
  onRenameBlock,
  onAddBlock,
  onDeleteBlock,
  onMoveBlock,
  onReorderBlock,
  canEditEvents = false,
  onOpenBlockSettings,
  onToggleBlockPdf,
  onShowBlock,
  onToggleElementVisible,
  updateImageCaption,
  todosByBlock,
  sessionTodos,
  imagesByBlock,
  newTodoTask,
  browserApiBaseUrl,
  protocol,
  availableParticipants,
  availableEvents,
  availableTemplates,
  availableAccounts,
  financeTransactions,
  financeVersion = 0,
  canManageFinances = false,
  canManageFines = false,
  canReadFinances = true,
  canViewFines = true,
  canReadLists = true,
  closedBalances,
  addFinanceTransaction,
  deleteFinanceTransaction,
  protocolFines,
  setProtocolFines,
  pendingFines,
  setPendingFines,
  newEventDrafts,
  selectedFiles,
  setTodosByBlock,
  setNewEventDrafts,
  setSelectedFiles,
  setNewTodoTask,
  saveBlockConfiguration,
  saveMatrixCell,
  noteMatrixCellEdit,
  saveAttendanceStatus,
  updateBlockInState,
  handleTextChange,
  forceEditable,
  isReadOnly,
  addTodo,
  updateTodo,
  deleteTodo,
  collectTodoAsSubmission,
  acceptTodoTrackedChange,
  acceptTrackedListEntry,
  acceptTrackedRow,
  acceptTextTrackedChanges,
  createEventFromBlock: createEventFromBlockProp,
  updateEventFromBlock: updateEventFromBlockProp,
  deleteEventFromBlock: deleteEventFromBlockProp,
  onEventContextMenu,
  uploadImage,
  deleteImage,
  listDefinitionsById,
  listEntriesByDefinition,
  createListEntryFromBlock,
  updateListEntryFromBlock,
  deleteListEntryFromBlock,
  refreshBlockListSnapshot,
  undoBlockListSnapshot,
  refreshListEntries,
  todoTagFilter,
  setTodoTagFilter,
  newTodoTags,
  setNewTodoTags,
  isPlanningMode,
  unhideEventBlock,
  hideEventBlock,
  removeEventBlock,
  addEventBlockToElement,
  onQuickTodoCreated,
  pendingTodos,
  onPendingUpdate,
  onPendingDone,
  autoFocusToken = 0,
  tagConfig,
  updateTagColor,
  renameTag,
  sessionNotes,
  agendaSlot,
  pdfElementCoverage,
  pdfBlockCoverage,
}: {
  /** Anliegen dieses Abschnitts (AgendaItemsSection), vom Editor gerendert. */
  agendaSlot?: ReactNode;
  /** «Nicht im PDF»: Abdeckung dieses Punkts bzw. aller Bausteine (use-pdf-coverage.ts). */
  pdfElementCoverage?: PdfCoverageEntry;
  pdfBlockCoverage: Record<string, PdfCoverageEntry>;
  /** Stabile Sperr-Schnittstelle (useProtocolCollaboration().fieldLocks): ändert ihre Identität
   * nie, Sperren dieses Punkts kommen über das Abonnement unten. */
  collab: CollabFieldLocks;
  /** «Zuletzt geändert von X» je Block (Collaboration 1.7); ohne Angabe keine Zeile */
  blockChanges?: BlockChangesStore;
  trackChangesActive: boolean;
  element: ProtocolElement;
  elementIndex: number;
  /** Getippter Text je Textblock (T3, text-drafts.ts): stabil, Tasten rendern nur den Textblock */
  textDraftStore: TextDraftStore;
  /** Aktiver Block dieses Punkts (nur dort Editor, L4); null für alle anderen Punkte */
  activeBlockId?: string | null;
  /** Block aktivieren (null: verlassen) */
  onActivateBlock: (blockId: string | null) => void;
  /** Traktandum umbenennen bzw. aus-/einblenden (nur in diesem Protokoll, API PATCH protocol-elements) */
  canRenameElement?: boolean;
  canToggleElementHidden?: boolean;
  onRenameElement: (elementId: string, title: string) => Promise<boolean>;
  /** Blocktitel am Ort ändern (nur in diesem Protokoll, API PATCH protocol-element-blocks); fehlt: nicht bearbeitbar */
  onRenameBlock?: (blockId: string, title: string) => Promise<boolean>;
  /** Blöcke im Editor (1.16): anlegen, löschen (nur Herkunft Protokoll), sortieren, einstellen, im PDF */
  onAddBlock?: (elementId: string, type: EditorBlockType, afterBlockId?: string) => void;
  onDeleteBlock?: (blockId: string, title: string, mode?: "delete" | "unlink") => void;
  onMoveBlock?: (elementId: string, blockId: string, delta: -1 | 1) => void;
  /** Ziehen am Griff (Teil 2): Block vor den Ziel-Block bzw. dahinter (nach unten gezogen) */
  onReorderBlock?: (elementId: string, sourceBlockId: string, targetBlockId: string) => void;
  /** Recht auf Termine (meetings.edit): Felder eines verknüpften Termins ändern */
  canEditEvents?: boolean;
  onOpenBlockSettings?: (blockId: string) => void;
  onToggleBlockPdf?: (blockId: string, exportVisible: boolean) => void;
  /** «Wieder einblenden» (Design 1.19): in der Vorlage ausgeblendeten Block in diesem Protokoll zeigen */
  onShowBlock?: (blockId: string) => void;
  onToggleElementVisible: (elementId: string, visible: boolean) => void;
  /** Bildunterschrift nachträglich ändern (API PATCH protocol-images) */
  updateImageCaption: (blockId: string, imageId: string, caption: string) => Promise<void>;
  todosByBlock: Record<string, ProtocolTodo[]>;
  /** Pendenzen mit dem Tag dieses Punkts (Sitzungsansicht), vom Editor stabil vorberechnet. */
  sessionTodos: ProtocolTodo[];
  imagesByBlock: Record<string, ProtocolImage[]>;
  newTodoTask: Record<string, string>;
  browserApiBaseUrl: string;
  protocol: ProtocolSummary;
  /** Aktueller Stand der Sitzungsnotizen (Sitzungspanel), für den Blocktyp session_notes. */
  sessionNotes?: string;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  availableTemplates: TemplateSummary[];
  availableAccounts: FinanceAccount[];
  financeTransactions: Record<string, FinanceTransaction[]>;
  /** Zählt erfasste/gelöschte Transaktionen hoch: Kontostände am Protokolldatum neu laden */
  financeVersion?: number;
  canManageFinances?: boolean;
  /** Anwesenheitsbussen anlegen/entfernen (fines.manage) */
  canManageFines?: boolean;
  /** finances.read: ohne Recht fehlen die Konten - Hinweis statt «Kein Konto ausgewählt» (A-2) */
  canReadFinances?: boolean;
  /** reports.personal: ohne Recht lädt die Seite keine Bussen - Hinweis statt «Keine Bussen» (A-3) */
  canViewFines?: boolean;
  /** meetings.edit: nur dann sind Listen (GET /api/lists) geladen; Leser sehen den eingefrorenen Stand (A-4) */
  canReadLists?: boolean;
  /** Abgeschlossenes Protokoll ohne finances.read: Stände am Protokolldatum vom Server (1.12.2) */
  closedBalances?: Record<string, number>;
  addFinanceTransaction?: (accountId: string, values: { transaction_date: string; description: string; amount: number; event_id: string | null }) => Promise<boolean>;
  deleteFinanceTransaction?: (accountId: string, transactionId: string) => Promise<void>;
  protocolFines: AttendanceFine[];
  setProtocolFines: Dispatch<SetStateAction<AttendanceFine[]>>;
  pendingFines: AttendanceFineListItem[];
  setPendingFines: Dispatch<SetStateAction<AttendanceFineListItem[]>>;
  newEventDrafts: Record<string, ProtocolEventDraft>;
  selectedFiles: Record<string, File | null>;
  setTodosByBlock: Dispatch<SetStateAction<Record<string, ProtocolTodo[]>>>;
  setNewEventDrafts: Dispatch<SetStateAction<Record<string, ProtocolEventDraft>>>;
  setSelectedFiles: Dispatch<SetStateAction<Record<string, File | null>>>;
  setNewTodoTask: Dispatch<SetStateAction<Record<string, string>>>;
  saveBlockConfiguration: (blockId: string, configurationSnapshotJson: Record<string, unknown>) => Promise<void>;
  /** Eine Matrixzelle speichern (PATCH …/matrix-cells); `before`: gespeicherter Inhalt vor der Änderung */
  saveMatrixCell: (blockId: string, columnId: string, rowId: string, value: Record<string, unknown>, before: Record<string, unknown>) => Promise<void>;  // i18n-ok: TS-Generic-Signatur, kein UI-Text
  /** Erster eigener Tastendruck in einer Zelle: Ausgangswert für die Konfliktprüfung merken */
  noteMatrixCellEdit: (blockId: string, columnId: string, rowId: string, before: Record<string, unknown>) => void;
  saveAttendanceStatus: (blockId: string, participantId: string, participantName: string, status: string) => Promise<void>;
  updateBlockInState: (blockId: string, updater: (current: ProtocolElement["blocks"][number]) => ProtocolElement["blocks"][number]) => void;
  handleTextChange: (protocolElementBlockId: string, content: string) => void;
  forceEditable: boolean;
  isReadOnly: boolean;
  addTodo: (protocolElementBlockId: string) => Promise<void>;
  updateTodo: (protocolElementBlockId: string, todoId: string, patch: Partial<ProtocolTodo>) => Promise<void>;
  deleteTodo: (protocolElementBlockId: string, todoId: string) => Promise<void>;
  /** «Als Abgabe einsammeln» (Menü der Pendenz); undefined = nicht erlaubt */
  collectTodoAsSubmission?: (protocolElementBlockId: string, todoId: string) => Promise<void>;
  acceptTodoTrackedChange: (protocolElementBlockId: string, todoId: string) => Promise<void>;
  acceptTrackedListEntry: (blockId: string, entryId: string) => Promise<void>;
  acceptTrackedRow: (blockId: string, rowId: string) => Promise<void>;
  acceptTextTrackedChanges: (protocolElementBlockId: string) => Promise<void>;
  createEventFromBlock: (protocolElementBlockId: string, blockConfig: Record<string, any>, draftOverride?: ProtocolEventDraft) => Promise<EventSummary | null>;
  updateEventFromBlock: (protocolElementBlockId: string, eventId: string, patch: EventPatch) => Promise<boolean>;
  deleteEventFromBlock: (protocolElementBlockId: string, eventId: string) => Promise<void>;
  onEventContextMenu: (nativeEvent: React.MouseEvent, eventRow: EventSummary, protocolElementBlockId: string) => void;
  uploadImage: (protocolElementBlockId: string, includeGps?: boolean) => Promise<void>;
  deleteImage: (protocolElementBlockId: string, imageId: string) => Promise<void>;
  listDefinitionsById: Map<string, StructuredListDefinition>;
  listEntriesByDefinition: Record<string, StructuredListEntry[]>;
  createListEntryFromBlock: (protocolElementBlockId: string, listDefinitionId: string, payload: { sort_index: number; values: ListValues }) => Promise<boolean>;
  updateListEntryFromBlock: (protocolElementBlockId: string, listDefinitionId: string, entryId: string, payload: Partial<{ sort_index: number; values: ListValues }>) => Promise<boolean>;
  deleteListEntryFromBlock: (protocolElementBlockId: string, listDefinitionId: string, entryId: string) => Promise<void>;
  refreshBlockListSnapshot: (blockId: string) => Promise<void>;
  undoBlockListSnapshot: (blockId: string) => Promise<void>;
  refreshListEntries: (listDefinitionId: string) => Promise<void>;
  todoTagFilter: Record<string, string | null>;
  setTodoTagFilter: Dispatch<SetStateAction<Record<string, string | null>>>;
  newTodoTags: Record<string, string>;
  setNewTodoTags: Dispatch<SetStateAction<Record<string, string>>>;
  isPlanningMode: boolean;
  unhideEventBlock: (blockId: string) => Promise<void>;
  hideEventBlock: (blockId: string) => Promise<void>;
  removeEventBlock: (blockId: string) => Promise<void>;
  addEventBlockToElement: (elementId: string, eventId: string) => Promise<ProtocolElement["blocks"][number] | null>;
  onQuickTodoCreated: (blockId: string, todoId: string, elementId: string) => void | Promise<void>;
  pendingTodos: TodoListItem[];
  onPendingUpdate: (updated: Partial<TodoListItem> & { id: string }) => void;
  onPendingDone: (todoId: string) => void;
  /** Bumped by the parent only on an explicit "jump to this section" action (sidebar click, keyboard nav, restored scroll position) so autofocus never fires just because several sections mount at once. */
  autoFocusToken?: number;
  tagConfig: TagConfig;
  updateTagColor: (tag: string, color: string) => Promise<void>;
  renameTag: (oldTag: string, newTag: string) => Promise<void | boolean>;
}) {
  // Nur fremde Sperren auf Feldern dieses Punkts lassen ihn neu rendern (K1); den Halter liest
  // der Render danach über collab.isLockedByOther.
  const locksSignature = useFieldLocksSignature(collab, element.blocks.map((block) => block.id));

  // «Hier übernehmen» einer Matrixzelle (F-06): die Sperre gehört danach diesem Tab, gelöst wird sie
  // aber erst beim Verlassen der Zelle. Darum nach der Übernahme den Fokus in die Zelle setzen - ohne
  // Fokus bliebe die Sperre hängen, bis jemand die Zelle einmal betritt und wieder verlässt.
  const cellTakeoversRef = useRef(new Map<string, number>());
  function takeOverCell(cellFieldKey: string) {
    cellTakeoversRef.current.set(cellFieldKey, Date.now());
    collab.takeoverField(cellFieldKey);
  }
  useEffect(() => {
    for (const [cellFieldKey, since] of Array.from(cellTakeoversRef.current)) {
      if (collab.isLockedByOther(cellFieldKey)) {
        // Noch nicht bestätigt; nach 10 s gilt die Übernahme als abgelehnt
        if (Date.now() - since > 10_000) cellTakeoversRef.current.delete(cellFieldKey);
        continue;
      }
      cellTakeoversRef.current.delete(cellFieldKey);
      const cell = Array.from(document.querySelectorAll<HTMLElement>("[data-cell-lock-key]")).find((node) => node.dataset.cellLockKey === cellFieldKey);
      const target = cell?.querySelector<HTMLElement>("input:not([disabled]), textarea:not([disabled]), select:not([disabled]), button:not([disabled]), [contenteditable='true'], [tabindex]:not([tabindex='-1'])");
      if (target) target.focus();
      // Nichts Fokussierbares (Zelle nur lesbar): Sperre gleich wieder freigeben
      if (!target || !cell?.contains(document.activeElement)) collab.unlockField(cellFieldKey);
    }
  }, [locksSignature, collab]);
  const isParticipantSelectable = useParticipantSelectable();
  const participantNames = useParticipantNameSource(availableParticipants);
  const t = useTranslations("protocols");
  const locale = useLocale();
  const tBoard = useTranslations("protocols.attendanceBoard");
  const tTodos = useTranslations("todos");
  const tTables = useTranslations("protocols.tables");
  const tTemplates = useTranslations("templates.elementEditor");
  const eventFieldConfig = useEventFieldConfig();
  const confirm = useConfirm();
  const showToast = useToast();
  const sectionRef = useRef<HTMLElement | null>(null);
  const didMountRef = useRef(false);
  // Block, dessen Titel gerade am Ort bearbeitet wird (1.16)
  const [editingBlockTitleId, setEditingBlockTitleId] = useState<string | null>(null);
  // Ausgeblendete Blöcke (Vorbereitung) sind eingeklappt; aufgeklappt nur zum Ansehen (Design 1.19)
  const [expandedHiddenBlocks, setExpandedHiddenBlocks] = useState<ReadonlySet<string>>(() => new Set());
  // Block, dessen Listen-Änderungen gerade geprüft werden (Dialog vor «Daten aktualisieren»)
  const [listDiffBlockId, setListDiffBlockId] = useState<string | null>(null);
  // Blöcke im Editor, Teil 2: Ziehen am Griff und Taste «/» (Menü nach diesem Block)
  const [draggedBlockId, setDraggedBlockId] = useState<string | null>(null);
  const [blockDropTarget, setBlockDropTarget] = useState<string | null>(null);
  const [slashMenuAfter, setSlashMenuAfter] = useState<string | null>(null);
  const canAddBlocks = Boolean(onAddBlock) && !isReadOnly && element.origin !== "session";
  const templateHref = protocol.template_id ? `/templates/${protocol.template_id}` : null;
  // Neueste Bussen auch für eine gerade wartende Anwesenheitsänderung derselben Person (siehe
  // runAttendanceChangeSerialized): wird beim Anlegen/Löschen sofort nachgeführt.
  const protocolFinesRef = useRef(protocolFines);
  useEffect(() => {
    protocolFinesRef.current = protocolFines;
  }, [protocolFines]);

  useEffect(() => {
    if (!didMountRef.current) {
      didMountRef.current = true;
      return;
    }
    window.setTimeout(() => {
      const firstEditable = sectionRef.current?.querySelector<HTMLElement>(
        '[data-form-input], textarea:not([readonly]), input:not([readonly]):not([type="file"])'
      );
      firstEditable?.focus();
    }, 50);
  }, [autoFocusToken]);

  // Block verlassen («Fertig», Escape, Strg+Enter): Sperre sofort freigeben, auch wenn der Fokus
  // im Block bleibt (auf «Bearbeiten»)
  const previousActiveBlockRef = useRef<string | null>(activeBlockId);
  useEffect(() => {
    const previous = previousActiveBlockRef.current;
    previousActiveBlockRef.current = activeBlockId;
    if (previous && previous !== activeBlockId) collab.unlockField(`block-${previous}`);
  }, [activeBlockId, collab]);

  const bulletSkipBlurRef = useRef(false);
  // Planning-mode ("geplant") popups: which block's edit/overview modal is currently open.
  const [listEditModalBlockId, setListEditModalBlockId] = useState<string | null>(null);
  // «GPS-Daten des Bildes mitsenden» je Bild-Block (Datenschutz-Audit Paket 9.3), Standard an
  const [imageGpsOff, setImageGpsOff] = useState<Record<string, boolean>>({});
  const [eventOverviewBlockId, setEventOverviewBlockId] = useState<string | null>(null);
  // Terminliste: «Nur kommende» ist reine Ansicht je Block, nicht in der Vorlage gespeichert
  const [eventUpcomingOnly, setEventUpcomingOnly] = useState<Record<string, boolean>>({});
  const [matrixPickerBlockId, setMatrixPickerBlockId] = useState<string | null>(null);
  // Karten oder Tabelle, gilt für alle Matrizen (pro Browser gemerkt)
  const [matrixView, setMatrixView] = useState<MatrixView>("cards");
  useEffect(() => setMatrixView(readStoredMatrixView()), []);
  function changeMatrixView(view: MatrixView) {
    setMatrixView(view);
    storeMatrixView(view);
  }
  // Planning-mode consolidated checkbox popup for "Termine pro Element".
  const [showEventBlockPicker, setShowEventBlockPicker] = useState(false);
  // «Termin bearbeiten» aus einer Termin-Karte bzw. aus dem Popup «Termine wählen»
  const [editingSeriesEvent, setEditingSeriesEvent] = useState<{ eventId: string; blockId: string } | null>(null);
  // «Entfernen» einer Termin-Serie: Rückfrage mit optionalem Entfernen der passenden Tags
  const [removingSeriesEvent, setRemovingSeriesEvent] = useState<{ title: string; event: EventSummary | null; blockIds: string[]; tags: string[] } | null>(null);
  const [removingSeriesBusy, setRemovingSeriesBusy] = useState(false);
  // „Nächster Hock": Kalenderansicht als Date-Picker (Block-ID + heutiges Datum beim Öffnen).
  const [sessionDatePicker, setSessionDatePicker] = useState<{ blockId: string; todayIso: string } | null>(null);
  const [eventBlockScope, setEventBlockScope] = useState<"current" | "all">("current");
  const [eventBlockCandidates, setEventBlockCandidates] = useState<EventSummary[]>([]);
  const [eventBlockCandidatesLoading, setEventBlockCandidatesLoading] = useState(false);
  const [showEventBlockCreateForm, setShowEventBlockCreateForm] = useState(false);
  const [eventBlockNewDraft, setEventBlockNewDraft] = useState<ProtocolEventDraft>(() =>
    createProtocolEventDraft(protocol.protocol_date)
  );
  const [creatingEventBlockNew, setCreatingEventBlockNew] = useState(false);
  const focusedTemplate = availableTemplates.find((t) => t.id === protocol.template_id) ?? null;
  const [cycleEventPools, setCycleEventPools] = useState<Record<string, EventSummary[]>>({});
  const [cyclePoolVersion, setCyclePoolVersion] = useState(0);
  const reloadCycleEventPools = () => setCyclePoolVersion((version) => version + 1);
  // Finanz-/Bussenblöcke: Vorprotokoll-Datum, Zyklusgrenzen und Saldo zum Protokolldatum.
  const blockCodes = element.blocks.map((entry) => entry.element_type_code);
  const protocolPeriod = useProtocolPeriod(protocol.id, blockCodes.includes("finance_transactions") || blockCodes.includes("fine_list"));
  const balanceAccountIds = element.blocks
    .filter((entry) => entry.element_type_code === "finance_balance" && asObject(entry.configuration_snapshot_json).finance_balance_date === "protocol_date")
    .map((entry) => {
      const stored = asObject(entry.configuration_snapshot_json).finance_account_id;
      return stored ? entry.public_reference_ids?.finance_accounts?.[String(stored)] ?? String(stored) : null;
    })
    .filter((id): id is string => Boolean(id));
  const balancesAtProtocolDate = useBalancesAsOf(balanceAccountIds, protocol.protocol_date ?? null, financeVersion);
  // Warnung, wenn eine zugewiesene Person die Pendenz mit ihren Rollen nicht sieht (Nutzerentscheid
  // 1.12.2): eine Anfrage je Punkt für alle zugewiesenen Personen seiner Pendenzen
  const elementAssigneeIds = element.blocks.flatMap((block) => (todosByBlock[block.id] ?? []).map((todo) => todo.assigned_participant_id));
  const assigneeVisibility = useAssignmentVisibility({ kind: "todo", protocolId: protocol.id }, elementAssigneeIds, !isReadOnly);
  // Lesekreise aus Matrizen (1.17, L4): Kennzeichen an gebundenen Matrix-Zeilen
  const matrixCircleBindings = useMatrixCircleBindings(protocol.id, !isReadOnly && blockCodes.includes("matrix"));
  // Ungefilterte Bussen; die Bussenliste wendet ihre Block-Optionen darauf an.
  const allPendingFines = pendingFines;
  // Löschen mit Begründung wird in diesem Protokoll aufgeführt (MAIN-BE-002).
  const { requestDelete: requestFineDelete, dialog: fineDeleteDialog } = useFineDelete(protocol.id);
  const reloadPendingFines = async () => {
    const latest = await browserApiFetch<AttendanceFineListItem[]>(`/api/protocols/${protocol.id}/pending-fines`);
    setPendingFines(latest ?? []);
  };
  const allProtocolFines = protocolFines;

  const currentCycleYear: number | null = protocol.protocol_date && focusedTemplate?.cycle_config
    ? getCycleYear(protocol.protocol_date, focusedTemplate.cycle_config.reset_month, focusedTemplate.cycle_config.reset_day)
    : null;
  const [multiParticipantPicker, setMultiParticipantPicker] = useState<{
    kind: "form" | "matrix" | "embedded_form" | "event_field" | "list_entry";
    blockId: string;
    rowId: string;
    rowLabel: string;
    selectedIds: string[];
    columnId?: string;
    embeddedRowId?: string;
    singleSelect?: boolean;
    eventId?: string;
    eventFieldName?: string;
    listDefinitionId?: string;
    listEntryId?: string;
    /** Spalten-Key der Liste (undurchsichtig) */
    listColumnKey?: string;
  } | null>(null);
  const [eventFieldDrafts, setEventFieldDrafts] = useState<Record<string, string>>({});
  const [listEntryDrafts, setListEntryDrafts] = useState<Record<string, string>>({});
  const [multiParticipantSearch, setMultiParticipantSearch] = useState("");
  const multiParticipantSearchRef = useRef<HTMLInputElement | null>(null);
  const pickerTriggerRef = useRef<HTMLElement | null>(null);
  const [eventDrafts, setEventDrafts] = useState<Record<string, Partial<EventSummary>>>({});
  const [openNewEventRows, setOpenNewEventRows] = useState<Record<string, boolean>>({});
  const [creatingNewEventRows, setCreatingNewEventRows] = useState<Record<string, boolean>>({});
  const knownEventTags = useMemo(
    () => Array.from(new Set(availableEvents.map((e) => (e.tag ?? "").trim()).filter(Boolean))).sort(),
    [availableEvents]
  );
  const [eventBlockCandidatesRefreshKey, setEventBlockCandidatesRefreshKey] = useState(0);
  function refreshEventBlockCandidates() {
    setEventBlockCandidatesRefreshKey((k) => k + 1);
  }
  useEffect(() => {
    if (!showEventBlockPicker) return;
    let cancelled = false;
    setEventBlockCandidatesLoading(true);
    fetchCycleEvents(protocol.id, { scope: eventBlockScope, limit: 500 })
      .then((result) => {
        if (!cancelled) setEventBlockCandidates(result.items);
      })
      .catch((error) => {
        if (!cancelled) {
          showToast(error instanceof Error ? error.message : t("eventsLoadFailed"), "error");
        }
      })
      .finally(() => {
        if (!cancelled) setEventBlockCandidatesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [showEventBlockPicker, eventBlockScope, protocol.id, eventBlockCandidatesRefreshKey, showToast]);
  const eventAutosaveTimers = useRef<Record<string, number>>({});
  const newEventCreateTimers = useRef<Record<string, number>>({});
  const upcomingEvents = useMemo(
    () => [...availableEvents].sort((left, right) => left.event_date.localeCompare(right.event_date)).slice(0, 8),
    [availableEvents]
  );
  const sortedAvailableEvents = useMemo(
    () => [...availableEvents].sort((left, right) => compareIsoDate(left.event_date, right.event_date)),
    [availableEvents]
  );
  const filteredParticipants = useMemo(() => {
    const query = multiParticipantSearch.trim().toLowerCase();
    if (!query) {
      return availableParticipants.filter(isParticipantSelectable);
    }
    return availableParticipants.filter(isParticipantSelectable).filter((participant) => {
      const haystack = [
        participant.display_name,
        participant.first_name ?? "",
        participant.last_name ?? "",
        participant.email ?? "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(query);
    });
  }, [availableParticipants, multiParticipantSearch, isParticipantSelectable]);

  useEffect(() => {
    return () => {
      Object.values(eventAutosaveTimers.current).forEach((timerId) => window.clearTimeout(timerId));
      Object.values(newEventCreateTimers.current).forEach((timerId) => window.clearTimeout(timerId));
    };
  }, []);

  function dueMenuLabel(todo: ProtocolTodo) {
    if (todo.due_marker === "next_session") {
      return todo.resolved_due_date ? t("nextSessionWithDate", { date: formatShortDate(todo.resolved_due_date) }) : t("nextSession");
    }
    if (todo.due_event_id) {
      const label = todo.resolved_due_label ?? t("eventFallback");
      return todo.resolved_due_date ? `${formatShortDate(todo.resolved_due_date)} (${label})` : label;
    }
    if (todo.due_date) {
      return formatShortDate(todo.due_date);
    }
    return t("noEndDate");
  }

  function autoResizeTodoField(target: HTMLTextAreaElement) {
    // Mit `field-sizing: content` (globals.css, .todo-main-compact) wächst das Feld per CSS,
    // ohne Reflow pro Taste.
    if (FIELD_SIZING_SUPPORTED && target.closest(".todo-main-compact")) return;
    target.style.height = "0px";
    target.style.height = `${Math.max(40, target.scrollHeight)}px`;
  }

  function setBlockConfigLocal(blockId: string, nextConfig: Record<string, unknown>) {
    updateBlockInState(blockId, (current) => ({ ...current, configuration_snapshot_json: nextConfig }));
  }

  function patchBlockConfigValue(blockId: string, key: string, value: unknown, currentConfig: Record<string, unknown>) {
    const nextConfig = { ...currentConfig, [key]: value };
    setBlockConfigLocal(blockId, nextConfig);
    void saveBlockConfiguration(blockId, nextConfig);
  }

  function openMultiParticipantPicker(blockId: string, rowIndex: number, row: Record<string, any>) {
    pickerTriggerRef.current = document.activeElement as HTMLElement;
    setMultiParticipantSearch("");
    setMultiParticipantPicker({
      kind: "form",
      blockId,
      rowId: String(row.id ?? rowIndex),
      rowLabel: String(row.label ?? `Feld ${rowIndex + 1}`),
      selectedIds: Array.isArray(row.participant_ids) ? row.participant_ids.map(String) : [],
    });
  }

  function openMatrixParticipantPicker(
    blockId: string,
    columnId: string,
    row: Record<string, any>
  ) {
    pickerTriggerRef.current = document.activeElement as HTMLElement;
    const selectedIds = Array.isArray(row.participant_ids) ? row.participant_ids.map(String) : [];
    setMultiParticipantSearch("");
    setMultiParticipantPicker({
      kind: "matrix",
      blockId,
      rowId: String(row.row_id ?? row.id ?? ""),
      rowLabel: String(row.label ?? t("participantFallback")),
      selectedIds,
      columnId,
    });
  }

  function openEmbeddedFormParticipantPicker(
    blockId: string,
    columnId: string,
    matrixRowId: string,
    matrixRowLabel: string,
    embeddedRow: Record<string, any>
  ) {
    pickerTriggerRef.current = document.activeElement as HTMLElement;
    setMultiParticipantSearch("");
    setMultiParticipantPicker({
      kind: "embedded_form",
      blockId,
      rowId: matrixRowId,
      rowLabel: `${matrixRowLabel} · ${String(embeddedRow.label ?? t("participantFallback"))}`,
      selectedIds: Array.isArray(embeddedRow.participant_ids) ? embeddedRow.participant_ids.map(String) : [],
      columnId,
      embeddedRowId: String(embeddedRow.id ?? ""),
    });
  }

  function toggleMultiParticipantSelection(participantId: string) {
    setMultiParticipantPicker((current) => {
      if (!current) {
        return current;
      }
      const next = {
        ...current,
        selectedIds: current.selectedIds.includes(participantId)
          ? current.selectedIds.filter((id) => id !== participantId)
          : [...current.selectedIds, participantId],
      };
      const currentBlock = element.blocks.find((b) => b.id === next.blockId);
      if (currentBlock) {
        applyMultiParticipantSelection(currentBlock.id, asObject(currentBlock.configuration_snapshot_json), {
          picker: next,
          closeAfter: false,
          // Auswahl vor diesem Klick = zuletzt gespeicherter Stand (Termin-Rollen: nur die Differenz speichern)
          baseIds: current.selectedIds,
        });
      }
      return next;
    });
  }

  function singleParticipantSummary(participantId: string | null | undefined): string {
    if (!participantId) return t("chooseParticipant");
    const p = participantNames.find((entry) => entry.id === participantId);
    return p?.display_name ?? t("chooseParticipant");
  }

  function formatListEntryColumnValue(value: Record<string, any> | null | undefined, valueType: string): string {
    if (!value) return "";
    if (valueType === "participant") {
      const id = String(value.participant_id ?? "");
      return participantNames.find((p) => p.id === id)?.display_name ?? "";
    }
    if (valueType === "participants") {
      const ids = Array.isArray(value.participant_ids) ? value.participant_ids.map(String) : [];
      return participantNames.filter((p) => ids.includes(p.id)).map((p) => p.display_name).join(", ");
    }
    if (valueType === "event") {
      const id = String(value.event_id ?? "");
      const eventRow = availableEvents.find((e) => e.id === id);
      return eventRow ? `${formatDateRange(eventRow.event_date, eventRow.event_end_date)} · ${eventRow.title}` : "";
    }
    return String(value.text_value ?? "").trim();
  }

  function selectSingleParticipant(participantId: string) {
    if (!multiParticipantPicker?.singleSelect) return;
    const { blockId, kind, rowId, columnId, listDefinitionId, listEntryId, listColumnKey } = multiParticipantPicker;
    if (kind === "list_entry" && listDefinitionId && listEntryId && listColumnKey) {
      void updateListEntryFromBlock(blockId, listDefinitionId, listEntryId, { values: { [listColumnKey]: { participant_id: participantId } } });
      closeParticipantPicker();
      return;
    }
    const currentBlock = element.blocks.find((b) => b.id === blockId);
    if (!currentBlock) return;
    const config = asObject(currentBlock.configuration_snapshot_json);
    if (kind === "form") {
      const nextRows = [...((Array.isArray(config.rows) ? config.rows : []) as Array<Record<string, any>>)];
      const targetIndex = nextRows.findIndex((r) => String(r.id ?? "") === rowId);
      if (targetIndex === -1) return;
      nextRows[targetIndex] = { ...nextRows[targetIndex], participant_id: participantId };
      void saveBlockConfiguration(blockId, { ...config, rows: nextRows });
    } else if (kind === "matrix" && columnId) {
      updateMatrixCell(blockId, config, columnId, rowId, { participant_id: participantId }, true);
    }
    closeParticipantPicker();
  }

  function multiParticipantSummary(row: Record<string, any>) {
    const selectedIds = Array.isArray(row.participant_ids) ? row.participant_ids.map(String) : [];
    if (!selectedIds.length) {
      return t("chooseParticipant");
    }
    const selectedParticipants = participantNames.filter((participant) => selectedIds.includes(participant.id));
    if (!selectedParticipants.length) {
      return t("participantPickerSelected", { count: selectedIds.length });
    }
    // Alle Namen ausschreiben; zu lange Listen kürzt das CSS mit Ellipse (voller Text im Tooltip).
    return selectedParticipants.map((participant) => participant.display_name).join(", ");
  }

  function closeParticipantPicker() {
    setMultiParticipantPicker(null);
    setMultiParticipantSearch("");
    setTimeout(() => pickerTriggerRef.current?.focus(), 0);
  }

  function handleFormInputKeyDown(e: React.KeyboardEvent<HTMLElement>) {
    if (e.key === "Enter" && (e.currentTarget as HTMLElement).tagName === "SELECT") {
      const el = e.currentTarget as HTMLElement;
      setTimeout(() => { if (document.activeElement !== el) el.focus(); }, 10);
    }
  }

  function applyMultiParticipantSelection(
    currentBlockId: string,
    currentConfig: Record<string, unknown>,
    options?: { picker?: NonNullable<typeof multiParticipantPicker>; closeAfter?: boolean; baseIds?: string[] }
  ) {
    const picker = options?.picker ?? multiParticipantPicker;
    const closeAfter = options?.closeAfter ?? true;
    if (!picker || picker.blockId !== currentBlockId) {
      return;
    }
    if (picker.kind === "event_field" && picker.eventId && picker.eventFieldName) {
      void updateEventFromBlock(currentBlockId, picker.eventId, eventFieldSelectionPatch(picker.eventFieldName, picker.selectedIds, options?.baseIds));
      if (closeAfter) closeParticipantPicker();
      return;
    }
    if (picker.kind === "list_entry" && picker.listDefinitionId && picker.listEntryId && picker.listColumnKey) {
      void updateListEntryFromBlock(currentBlockId, picker.listDefinitionId, picker.listEntryId, {
        values: { [picker.listColumnKey]: { participant_ids: [...picker.selectedIds] } },
      });
      if (closeAfter) closeParticipantPicker();
      return;
    }
    if (picker.kind === "form") {
      const nextRows = [...((Array.isArray(currentConfig.rows) ? currentConfig.rows : []) as Array<Record<string, any>>)];
      const targetIndex = nextRows.findIndex((row) => String(row.id ?? "") === picker.rowId);
      if (targetIndex === -1) {
        return;
      }
      nextRows[targetIndex] = {
        ...nextRows[targetIndex],
        participant_ids: [...picker.selectedIds],
      };
      void saveBlockConfiguration(currentBlockId, { ...currentConfig, rows: nextRows });
    } else if (picker.kind === "matrix") {
      const nextColumns = [...((Array.isArray(currentConfig.columns) ? currentConfig.columns : []) as Array<Record<string, any>>)];
      const targetColumnIndex = nextColumns.findIndex((column) => String(column.id ?? "") === String(picker.columnId ?? ""));
      if (targetColumnIndex === -1) {
        return;
      }
      const targetColumn = nextColumns[targetColumnIndex];
      // Zellen stehen in row_values (altes Schema: values) - so liest sie matrixCellValue. Hier
      // stand bis 2026-11-08 nur `values`, die Auswahl wurde gespeichert, aber nie angezeigt.
      const currentValues = asObject(targetColumn.row_values ?? targetColumn.values);
      nextColumns[targetColumnIndex] = {
        ...targetColumn,
        row_values: {
          ...currentValues,
          [picker.rowId]: {
            ...asObject(currentValues[picker.rowId]),
            participant_ids: [...picker.selectedIds],
          },
        },
      };
      void saveBlockConfiguration(currentBlockId, { ...currentConfig, columns: nextColumns });
    } else {
      const nextColumns = [...((Array.isArray(currentConfig.columns) ? currentConfig.columns : []) as Array<Record<string, any>>)];
      const targetColumnIndex = nextColumns.findIndex((column) => String(column.id ?? "") === String(picker.columnId ?? ""));
      if (targetColumnIndex === -1) {
        return;
      }
      const targetColumn = nextColumns[targetColumnIndex];
      const currentValues = asObject(targetColumn.row_values ?? targetColumn.values);
      const targetCell = asObject(currentValues[picker.rowId]);
      const embeddedBlock = readMatrixEmbeddedBlock(targetCell);
      if (!embeddedBlock) {
        return;
      }
      const embeddedConfig = asObject(embeddedBlock.configuration_snapshot_json);
      const embeddedRows = [...((Array.isArray(embeddedConfig.rows) ? embeddedConfig.rows : []) as Array<Record<string, any>>)];
      const targetEmbeddedRowIndex = embeddedRows.findIndex((row) => String(row.id ?? "") === String(picker.embeddedRowId ?? ""));
      if (targetEmbeddedRowIndex === -1) {
        return;
      }
      embeddedRows[targetEmbeddedRowIndex] = {
        ...embeddedRows[targetEmbeddedRowIndex],
        participant_ids: [...picker.selectedIds],
      };
      nextColumns[targetColumnIndex] = {
        ...targetColumn,
        row_values: {
          ...currentValues,
          [picker.rowId]: {
            ...targetCell,
            embedded_block: {
              ...embeddedBlock,
              configuration_snapshot_json: {
                ...embeddedConfig,
                rows: embeddedRows,
              },
            },
          },
        },
      };
      void saveBlockConfiguration(currentBlockId, { ...currentConfig, columns: nextColumns });
    }
    if (closeAfter) closeParticipantPicker();
  }

  // Termin-Pool für einen Filter: mit Zyklus-Filter die vom Backend geladenen Termine dieses
  // Zyklus (availableEvents hält nur die neuesten 100 Termine des Mandanten), sonst availableEvents.
  function cyclePoolKey(filter: EventFilter): string | null {
    if (!filter.cycle) return null;
    const configId = filter.cycle.config_id ?? focusedTemplate?.cycle_config_id ?? null;
    return configId ? `${configId}:${filter.cycle.offset}:${protocol.protocol_date ?? ""}` : null;
  }

  // Zyklus-Pools sind ein einmal geladener Stand. Änderungen an Terminen (auch von anderen
  // Bearbeitenden über availableEvents) müssen dort ankommen, sonst springt z. B. die TN-Zahl
  // einer Matrix-Karte nach der Eingabe auf den geladenen Wert zurück (Bug 2026-11-09).
  const availableEventsById = useMemo(() => new Map(availableEvents.map((event) => [event.id, event])), [availableEvents]);

  function patchCycleEventPools(eventId: string, change: (event: EventSummary) => EventSummary | null) {
    setCycleEventPools((current) => {
      let changed = false;
      const next: Record<string, EventSummary[]> = {};
      for (const [key, pool] of Object.entries(current)) {
        if (!pool.some((event) => event.id === eventId)) {
          next[key] = pool;
          continue;
        }
        changed = true;
        next[key] = pool.flatMap((event) => {
          if (event.id !== eventId) return [event];
          const updated = change(event);
          return updated ? [updated] : [];
        });
      }
      return changed ? next : current;
    });
  }

  function updateEventFromBlock(protocolElementBlockId: string, eventId: string, patch: Partial<EventSummary>): Promise<boolean> { // i18n-ok: TS-Generic-Signatur, kein UI-Text
    patchCycleEventPools(eventId, (event) => ({ ...event, ...patch }));
    return updateEventFromBlockProp(protocolElementBlockId, eventId, patch).then((saved) => {
      // Fehlgeschlagen: der Editor setzt seinen Stand zurück, die Pools werden neu geladen
      if (!saved) reloadCycleEventPools();
      return saved;
    });
  }

  async function deleteEventFromBlock(protocolElementBlockId: string, eventId: string): Promise<void> {
    // Ob das Löschen geklappt hat, meldet der Editor nicht - neu laden statt raten
    await deleteEventFromBlockProp(protocolElementBlockId, eventId);
    reloadCycleEventPools();
  }

  async function createEventFromBlock(
    protocolElementBlockId: string,
    blockConfig: Record<string, any>, // i18n-ok: TS-Generic-Signatur, kein UI-Text
    draftOverride?: ProtocolEventDraft
  ): Promise<EventSummary | null> {
    const created = await createEventFromBlockProp(protocolElementBlockId, blockConfig, draftOverride);
    // Zu welchem Zyklus der neue Termin gehört, entscheidet das Backend
    if (created) reloadCycleEventPools();
    return created;
  }

  function filteredEvents(filter: EventFilter, column?: Record<string, any> | null): EventSummary[] {
    const key = cyclePoolKey(filter);
    const pool = key ? (cycleEventPools[key] ?? []).map((event) => availableEventsById.get(event.id) ?? event) : availableEvents;
    return applyEventFilter(pool, filter, { protocolDate: protocol.protocol_date, column, cycleAlreadyApplied: true });
  }

  function eventRowsForBlock(blockConfig: Record<string, any>) {
    return filteredEvents(blockEventFilter(blockConfig));
  }

  function eventColumnVisibility(blockConfig: Record<string, any>) {
    const columns = {
      showDate: blockConfig.event_show_date !== false,
      showTag: blockConfig.event_show_tag !== false,
      showTitle: blockConfig.event_show_title !== false,
      showDescription: blockConfig.event_show_description !== false,
      showParticipantCount: blockConfig.event_show_participant_count === true,
      showLocation: blockConfig.event_show_location === true,
      showOrganizers: blockConfig.event_show_organizers === true,
      showCancelled: blockConfig.event_show_cancelled === true,
    };
    if (!columns.showDate && !columns.showTag && !columns.showTitle && !columns.showDescription && !columns.showParticipantCount) {
      columns.showTitle = true;
    }
    return columns;
  }

  function eventDraftValue(eventRow: EventSummary) {
    return {
      ...eventRow,
      ...(eventDrafts[eventRow.id] ?? {}),
    };
  }

  function updateEventDraft(eventId: string, patch: Partial<EventSummary>) {
    setEventDrafts((current) => ({
      ...current,
      [eventId]: {
        ...(current[eventId] ?? {}),
        ...patch,
      },
    }));
  }

  function resetEventDraft(eventId: string) {
    setEventDrafts((current) => {
      if (!current[eventId]) {
        return current;
      }
      const next = { ...current };
      delete next[eventId];
      return next;
    });
  }

  function eventPayloadFromDraft(
    eventRow: EventSummary,
    draft: Partial<EventSummary>,
    forcedTag: string,
    allowEndDate: boolean
  ) {
    const nextEventRow = {
      ...eventRow,
      ...draft,
    };
    return {
      event_date: nextEventRow.event_date,
      event_end_date: allowEndDate ? nextEventRow.event_end_date || null : null,
      tag: forcedTag || nextEventRow.tag || null,
      title: nextEventRow.title,
      description: nextEventRow.description || null,
      location: nextEventRow.location || null,
      participant_count: Math.max(0, Number(nextEventRow.participant_count ?? 0)),
    };
  }

  function queueEventRowSave(
    protocolElementBlockId: string,
    eventRow: EventSummary,
    patch: Partial<EventSummary>,
    options: { forcedTag: string; allowEndDate: boolean }
  ) {
    const nextDraft = {
      ...(eventDrafts[eventRow.id] ?? {}),
      ...patch,
    };
    updateEventDraft(eventRow.id, patch);
    if (eventAutosaveTimers.current[eventRow.id]) {
      window.clearTimeout(eventAutosaveTimers.current[eventRow.id]);
    }
    eventAutosaveTimers.current[eventRow.id] = window.setTimeout(async () => {
      const saved = await updateEventFromBlock(
        protocolElementBlockId,
        eventRow.id,
        eventPayloadFromDraft(eventRow, nextDraft, options.forcedTag, options.allowEndDate)
      );
      if (saved) {
        resetEventDraft(eventRow.id);
      }
    }, 500);
  }

  function newEventRowDraft(blockConfig: Record<string, any>) {
    const forcedTag = eventFilterTagText(blockEventFilter(blockConfig));
    const columns = eventColumnVisibility(blockConfig);
    return createInlineProtocolEventDraft(protocol.protocol_date, forcedTag, columns.showTitle);
  }

  function resetNewEventRow(blockId: string) {
    if (newEventCreateTimers.current[blockId]) {
      window.clearTimeout(newEventCreateTimers.current[blockId]);
      delete newEventCreateTimers.current[blockId];
    }
    setCreatingNewEventRows((current) => {
      if (!current[blockId]) {
        return current;
      }
      const next = { ...current };
      delete next[blockId];
      return next;
    });
    setOpenNewEventRows((current) => {
      if (!current[blockId]) {
        return current;
      }
      const next = { ...current };
      delete next[blockId];
      return next;
    });
    setNewEventDrafts((current) => {
      if (!current[blockId]) {
        return current;
      }
      const next = { ...current };
      delete next[blockId];
      return next;
    });
  }

  function scheduleNewEventCreate(blockId: string, blockConfig: Record<string, any>, nextDraft: ProtocolEventDraft) {
    if (newEventCreateTimers.current[blockId]) {
      window.clearTimeout(newEventCreateTimers.current[blockId]);
      delete newEventCreateTimers.current[blockId];
    }
    if (!canCreateProtocolEventDraft(nextDraft)) {
      return;
    }
    newEventCreateTimers.current[blockId] = window.setTimeout(async () => {
      setCreatingNewEventRows((current) => ({ ...current, [blockId]: true }));
      const saved = await createEventFromBlock(blockId, blockConfig, nextDraft);
      setCreatingNewEventRows((current) => {
        if (!current[blockId]) {
          return current;
        }
        const next = { ...current };
        delete next[blockId];
        return next;
      });
      if (saved) {
        resetNewEventRow(blockId);
      }
    }, 500);
  }

  function patchNewEventDraft(blockId: string, blockConfig: Record<string, any>, patch: Partial<ProtocolEventDraft>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    setNewEventDrafts((current) => {
      const base = current[blockId] ?? newEventRowDraft(blockConfig);
      const nextDraft = { ...base, ...patch };
      scheduleNewEventCreate(blockId, blockConfig, nextDraft);
      return {
        ...current,
        [blockId]: nextDraft,
      };
    });
  }

  // Anzeige-Schalter einer Matrixzeile (row_config.event_show_*), ohne Wert die Vorgabe.
  function rowConfigFlag(row: Record<string, any>, key: string, fallback: boolean) {
    const value = asObject(row.row_config)[key];
    return typeof value === "boolean" ? value : fallback;
  }

  function matrixEventsForRow(row: Record<string, any>, column: Record<string, any>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    return filteredEvents(normalizeEventFilter(asObject(row.row_config).event_filter, "future"), column);
  }

  function matrixRows(blockConfig: Record<string, any>) {
    // Kopie sortieren: blockConfig.rows gehört zum State und darf nicht verändert werden.
    return [...((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>)].sort(
      (left, right) => Number(left.sort_index ?? 0) - Number(right.sort_index ?? 0)
    );
  }

  function matrixRowEditable(row: Record<string, any>) {
    // New schema: locked_in_protocol; old schema: protocol_editable
    if ("locked_in_protocol" in row) return !Boolean(row.locked_in_protocol);
    return row.protocol_editable !== false;
  }

  function matrixColumns(blockConfig: Record<string, any>) {
    return (Array.isArray(blockConfig.columns) ? blockConfig.columns : []) as Array<Record<string, any>>;
  }

  function matrixRowType(row: Record<string, any>): string {
    // New schema: row_type; old schema: embedded_element_type_id or value_type
    if (row.row_type) return String(row.row_type);
    if (row.embedded_element_type_id) return String(row.embedded_element_type_id);
    return String(row.value_type ?? "text");
  }

  function matrixDefaultCellValue(row: Record<string, any>) {
    const rowType = matrixRowType(row);
    const _namedTypes = ["text", "participant", "participants", "event", "events"];
    if (!_namedTypes.includes(rowType)) {
      // Embedded block type — no default cell value
      return {};
    }
    if (rowType === "participant") {
      return row.template_participant_id ? { participant_id: String(row.template_participant_id) } : {};
    }
    if (rowType === "participants") {
      return Array.isArray(row.template_participant_ids) && row.template_participant_ids.length
        ? { participant_ids: row.template_participant_ids.map(String).filter(Boolean) }
        : {};
    }
    if (rowType === "event") {
      return row.template_event_id ? { event_id: String(row.template_event_id) } : {};
    }
    return String(row.template_value ?? "").trim() ? { text_value: String(row.template_value) } : {};
  }

  function matrixCellValue(column: Record<string, any>, row: Record<string, any>, rowId: string) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    // New schema: row_values; old schema: values
    const cellMap = asObject(column.row_values ?? column.values);
    return {
      ...matrixDefaultCellValue(row),
      ...asObject(cellMap[rowId]),
    };
  }

  function matrixEmbeddedBlockForRow(row: Record<string, any>, cell: Record<string, any>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const existingEmbeddedBlock = readMatrixEmbeddedBlock(cell);
    if (existingEmbeddedBlock) {
      return existingEmbeddedBlock;
    }
    const rowType = matrixRowType(row);
    const _namedTypes = ["text", "participant", "participants", "event", "events"];
    if (_namedTypes.includes(rowType)) {
      return null;
    }
    const configuredElementTypeId = Number(rowType);
    if (!configuredElementTypeId) {
      return null;
    }
    // row_config contains embedded block config (new schema); embedded_configuration_json is old schema
    const embeddedConfig = asObject(row.row_config ?? row.embedded_configuration_json);
    return createMatrixEmbeddedBlock(
      configuredElementTypeId,
      String(row.label ?? t("matrixEditor.defaultRowLabel")),
      protocol,
      availableParticipants,
      embeddedConfig,
      t
    );
  }

  function setMatrixColumnsLocal(blockId: string, blockConfig: Record<string, any>, nextColumns: Array<Record<string, any>>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    setBlockConfigLocal(blockId, { ...blockConfig, columns: nextColumns });
  }

  function saveMatrixColumns(blockId: string, blockConfig: Record<string, any>, nextColumns: Array<Record<string, any>>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    void saveBlockConfiguration(blockId, { ...blockConfig, columns: nextColumns });
    writeMatrixChangesToList(blockId, blockConfig, nextColumns);
  }

  // Wert einer Listenspalte aus einer Matrixzelle; die Form (Person, Personen, Termin, Text)
  // folgt dem bisherigen Wert des Eintrags, sonst dem Inhalt der Zelle.
  function listValueFromMatrixCell(current: Record<string, unknown>, cell: Record<string, unknown>): Record<string, unknown> {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const ids = Array.isArray(cell.participant_ids) ? (cell.participant_ids as string[]) : cell.participant_id ? [String(cell.participant_id)] : [];
    if (Array.isArray(current.participant_ids)) return { ...current, participant_ids: ids };
    if ("participant_id" in current) return { ...current, participant_id: ids[0] ?? null };
    if ("event_id" in current) return { ...current, event_id: cell.event_id ?? null };
    if (Array.isArray(cell.participant_ids)) return { participant_ids: ids };
    if (cell.participant_id) return { participant_id: String(cell.participant_id) };
    if (cell.event_id) return { event_id: cell.event_id };
    return { ...current, text_value: String(cell.text_value ?? "") };
  }

  // Karten aus einer Liste: Änderungen in Zeilen, die aus der Liste stammen (Spalte 1/2 des
  // Eintrags), in die Liste zurückschreiben - dort gespeichert, in anderen Protokollen und der
  // Listenverwaltung sichtbar. Verglichen wird mit dem Stand der Liste, nicht mit dem vorherigen
  // Blockstand: Texteingaben stehen beim Speichern (onBlur) schon lokal im Block.
  function writeMatrixChangesToList(blockId: string, blockConfig: Record<string, any>, nextColumns: Array<Record<string, any>>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const { source, listId } = matrixAutoSourceInfo(blockConfig);
    if (source !== "list" || !listId) return;
    const publicListId = listDefinitionsById.get(listId)?.id ?? listId;
    const entriesKey = listEntriesByDefinition[publicListId] ? publicListId : listId;
    const entries = new Map(matrixListPool(blockConfig).map((entry) => [`gen-l-${entry.id}`, entry]));
    const rows = matrixRows(blockConfig);
    // Leere Werte ("", null, []) und Leerraum zählen nicht als Änderung
    const meaningful = (value: unknown) => JSON.stringify(Object.entries(asObject(value))
      .map(([key, item]) => [key, typeof item === "string" ? item.trim() : item] as const)
      .filter(([, item]) => !(item == null || item === "" || (Array.isArray(item) && item.length === 0)))
      .sort(([left], [right]) => left.localeCompare(right)));
    const same = (left: unknown, right: unknown) => meaningful(left) === meaningful(right);
    for (const column of nextColumns) {
      const entry = entries.get(matrixColumnKey(blockId, column));
      if (!entry) continue;
      const fromList = buildMatrixColumnForListEntry(rows, entry).row_values;
      const cells = asObject(column.row_values ?? column.values);
      const payload: Record<string, Record<string, unknown>> = {};
      rows.forEach((row, index) => {
        // Quelle der Matrix-Zeile ist ein Spalten-Key der Liste (Migration 0186)
        const key = matrixSourceFieldForRow("list", row);
        if (!key || !listColumnExists(entry, key)) return;
        const rowId = String(row.id ?? row.sort_index ?? index);
        const cell = asObject(cells[rowId]);
        if (same(cell, fromList[rowId])) return;
        const current = asObject(entry.values?.[key]);
        const next = listValueFromMatrixCell(current, cell);
        if (!same(next, current)) payload[key] = next;
      });
      if (Object.keys(payload).length) void updateListEntryFromBlock(blockId, entriesKey, entry.id, { values: payload });
    }
  }

  function updateMatrixColumn(
    blockId: string,
    blockConfig: Record<string, any>,
    columnId: string,
    updater: (column: Record<string, any>) => Record<string, any>,
    persist = false
  ) {
    const nextColumns = matrixColumns(blockConfig).map((column) =>
      String(column.id ?? "") === columnId ? updater(column) : column
    );
    if (persist) {
      saveMatrixColumns(blockId, blockConfig, nextColumns);
    } else {
      setMatrixColumnsLocal(blockId, blockConfig, nextColumns);
    }
  }

  function updateMatrixCell(
    blockId: string,
    blockConfig: Record<string, any>,
    columnId: string,
    rowId: string,
    patch: Record<string, unknown>,
    persist = false
  ) {
    // Zellen einzeln (Collaboration-Audit F-05): lokal anzeigen und nur diese Zelle speichern - mit
    // dem Inhalt, von dem die Eingabe ausging. Vorher ging jedes Mal der ganze Block an den Server.
    const before = storedMatrixCell(blockConfig, columnId, rowId);
    const nextCell = { ...before, ...patch };
    if (Object.keys(patch).length) noteMatrixCellEdit(blockId, columnId, rowId, before);
    const nextConfig = withMatrixCell(blockConfig, columnId, rowId, nextCell);
    if (nextConfig !== blockConfig && Object.keys(patch).length) setBlockConfigLocal(blockId, nextConfig);
    if (!persist) return;
    void saveMatrixCell(blockId, columnId, rowId, nextCell, before);
    writeMatrixChangesToList(blockId, blockConfig, matrixColumns(nextConfig));
  }

  function updateMatrixEmbeddedBlock(
    blockId: string,
    blockConfig: Record<string, any>,
    columnId: string,
    row: Record<string, any>,
    rowId: string,
    updater: (current: MatrixEmbeddedBlock) => MatrixEmbeddedBlock,
    persist = false
  ) {
    const currentColumn = matrixColumns(blockConfig).find((column) => String(column.id ?? "") === columnId);
    const currentCell = currentColumn ? matrixCellValue(currentColumn, row, rowId) : matrixDefaultCellValue(row);
    const currentEmbeddedBlock = matrixEmbeddedBlockForRow(row, currentCell);
    if (!currentEmbeddedBlock) {
      return;
    }
    updateMatrixCell(blockId, blockConfig, columnId, rowId, { embedded_block: updater(currentEmbeddedBlock) }, persist);
  }

  // Kurzfassung einer Zelle für die Tabellenansicht; leer = noch nichts erfasst.
  function matrixCellText(row: Record<string, any>, rowId: string, column: Record<string, any>): string {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const value = matrixCellValue(column, row, rowId);
    const embeddedBlock = matrixEmbeddedBlockForRow(row, value);
    if (embeddedBlock) {
      return String(embeddedBlockSummary(embeddedBlock, participantNames, availableEvents, protocol, t, column, availableTemplates) ?? "");
    }
    const rowType = matrixRowType(row);
    if (rowType === "events") {
      return matrixEventsForRow(row, column)
        .map((eventRow) => `${formatDateRange(eventRow.event_date, eventRow.event_end_date)} ${eventRow.title}`)
        .join(" · ");
    }
    if (rowType === "participants") {
      const ids = Array.isArray(value.participant_ids) ? value.participant_ids.map(String) : [];
      return participantNames.filter((entry) => ids.includes(entry.id)).map((entry) => entry.display_name).join(", ");
    }
    if (rowType === "participant") {
      return participantNames.find((entry) => entry.id === String(value.participant_id ?? ""))?.display_name ?? "";
    }
    if (rowType === "event") {
      const eventRow = sortedAvailableEvents.find((entry) => entry.id === String(value.event_id ?? ""));
      return eventRow ? `${formatDateRange(eventRow.event_date, eventRow.event_end_date)} · ${eventRow.title}` : "";
    }
    return String(value.text_value ?? row.template_value ?? "").trim();
  }

  function nextMatrixColumnId(currentColumns: Array<Record<string, any>>) {
    const maxValue = currentColumns.reduce((highest, column) => {
      const match = String(column.id ?? "").match(/^matrix-column-(\d+)$/);
      const candidate = match ? Number(match[1]) : 0;
      return Math.max(highest, candidate);
    }, 0);
    return `matrix-column-${maxValue + 1}`;
  }

  // auto_source_field: new schema; source_field_*: old schema
  function matrixSourceFieldForRow(source: string, row: Record<string, any>): string {
    if (row.auto_source_field) return String(row.auto_source_field);
    if (source === "participants") return String(row.source_field_participant ?? "");
    if (source === "events") return String(row.source_field_event ?? "");
    if (source === "list") return String(row.source_field_list ?? "");
    return "";
  }

  function matrixRowCellValue(row: Record<string, any>, textValue: string): Record<string, unknown> {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const rowType = matrixRowType(row);
    if (!textValue && rowType === "participant") return {};
    if (!textValue && rowType === "event") return {};
    return textValue ? { text_value: textValue } : {};
  }

  function buildMatrixColumnForParticipant(rows: Array<Record<string, any>>, participant: ParticipantSummary) {
    const row_values: Record<string, Record<string, unknown>> = {};
    rows.forEach((row) => {
      const rowId = String(row.id ?? row.sort_index ?? rows.indexOf(row));
      const sourceField = matrixSourceFieldForRow("participants", row);
      const rowType = matrixRowType(row);
      if (sourceField) {
        let text = "";
        if (sourceField === "display_name") text = participant.display_name;
        else if (sourceField === "first_name") text = String(participant.first_name ?? "");
        else if (sourceField === "last_name") text = String(participant.last_name ?? "");
        else if (sourceField === "email") text = String(participant.email ?? "");
        row_values[rowId] = matrixRowCellValue(row, text);
      } else if (rowType === "participant") {
        row_values[rowId] = { participant_id: participant.id };
      } else if (rowType === "participants") {
        row_values[rowId] = { participant_ids: [participant.id] };
      }
    });
    return { id: `gen-p-${participant.id}`, title: participant.display_name, row_values };
  }

  function buildMatrixColumnForEvent(rows: Array<Record<string, any>>, event: EventSummary) {
    const row_values: Record<string, Record<string, unknown>> = {};
    rows.forEach((row) => {
      const rowId = String(row.id ?? row.sort_index ?? rows.indexOf(row));
      const sourceField = matrixSourceFieldForRow("events", row);
      const rowType = matrixRowType(row);
      if (sourceField) {
        let text = "";
        if (sourceField === "organizers" && (rowType === "participants" || rowType === "participant")) {
          const ids = (event.organizer_ids ?? []).filter(Boolean);
          row_values[rowId] = rowType === "participants" ? { participant_ids: ids } : ids[0] ? { participant_id: ids[0] } : {};
          return;
        }
        if (sourceField === "title") text = event.title;
        else if (sourceField === "event_date") text = formatDate(event.event_date);
        else if (sourceField === "event_end_date") text = formatDate(event.event_end_date || event.event_date);
        else if (sourceField === "tag") text = String(event.tag ?? "");
        else if (sourceField === "location") text = String(event.location ?? "");
        else if (sourceField === "description") text = String(event.description ?? "");
        else if (sourceField === "organizers") {
          text = (event.organizer_ids ?? [])
            .map((id) => participantNames.find((participant) => participant.id === id)?.display_name)
            .filter(Boolean)
            .join(", ");
        }
        else if (sourceField === "participant_count") text = String(event.participant_count ?? "");
        row_values[rowId] = matrixRowCellValue(row, text);
      } else if (rowType === "event") {
        row_values[rowId] = { event_id: event.id };
      }
    });
    return { id: `gen-e-${event.id}`, title: event.title, row_values };
  }

  /** Liste eines Eintrags (für Rollen und Spalten). */
  function definitionOfEntry(entry: StructuredListEntry): StructuredListDefinition | undefined {
    return listDefinitionsById.get(entry.list_definition_id) ?? [...listDefinitionsById.values()].find((definition) => definition.id === entry.list_definition_id);
  }

  function listColumnExists(entry: StructuredListEntry, key: string) {
    const definition = definitionOfEntry(entry);
    return definition ? definition.columns.some((column) => column.id === key) : key in (entry.values ?? {});
  }

  /** Bezeichnung eines Eintrags: Spalte mit der Rolle «Bezeichnung», sonst erste Text-Spalte. */
  function listEntryLabel(entry: StructuredListEntry) {
    const definition = definitionOfEntry(entry);
    const columns = definition ? [...definition.columns].sort((left, right) => left.sort_index - right.sort_index) : [];
    const labelKey = definition?.label_column_id ?? columns.find((column) => column.value_type === "text")?.id;
    const text = labelKey ? String(asObject(entry.values?.[labelKey]).text_value ?? "").trim() : "";
    return text || `Eintrag ${entry.id}`;
  }

  function buildMatrixColumnForListEntry(rows: Array<Record<string, any>>, entry: StructuredListEntry) {
    const titleText = listEntryLabel(entry);
    const row_values: Record<string, Record<string, unknown>> = {};
    rows.forEach((row) => {
      const rowId = String(row.id ?? row.sort_index ?? rows.indexOf(row));
      const sourceField = matrixSourceFieldForRow("list", row);
      if (!sourceField) return;
      const colVal: Record<string, unknown> = asObject(entry.values?.[sourceField]);
      const rowType = matrixRowType(row);
      // Participant(s) values from list entry
      if (Array.isArray(colVal.participant_ids)) {
        const ids = colVal.participant_ids as string[];
        if (rowType === "participants") row_values[rowId] = { participant_ids: ids };
        else if (rowType === "participant") row_values[rowId] = ids.length ? { participant_id: ids[0] } : {};
      } else if (colVal.participant_id != null) {
        const id = colVal.participant_id as string;
        if (rowType === "participants") row_values[rowId] = { participant_ids: [id] };
        else row_values[rowId] = { participant_id: id };
      } else if (colVal.event_id != null) {
        row_values[rowId] = { event_id: colVal.event_id };
      } else {
        // Text value
        row_values[rowId] = matrixRowCellValue(row, String(colVal.text_value ?? "").trim());
      }
    });
    return { id: `gen-l-${entry.id}`, title: titleText, row_values };
  }

  function matrixAutoSourceInfo(blockConfig: Record<string, any>) {
    const autoSrc = asObject(blockConfig.auto_source);
    const source = String(autoSrc.type ?? "");
    const listId = source === "list" && autoSrc.list_id ? String(autoSrc.list_id) : null;
    const eventFilter = normalizeEventFilter(autoSrc.event_filter);
    const sort = String(autoSrc.sort ?? "source");
    return { source, listId, eventFilter, sort };
  }

  // Termine für automatische Termin-Spalten (gemeinsamer Filter, siehe event-filter.ts).
  function matrixEventPool(blockConfig: Record<string, any>): EventSummary[] {
    const { eventFilter, sort } = matrixAutoSourceInfo(blockConfig);
    const events = filteredEvents(eventFilter);
    return sort === "alpha" || sort === "alpha_desc"
      ? sortByLabel(events, (event) => event.title, sort === "alpha_desc")
      : events;
  }

  function sortByLabel<T>(items: T[], label: (item: T) => string, descending = false): T[] {
    const sorted = [...items].sort((left, right) => label(left).localeCompare(label(right), undefined, { sensitivity: "base" }));
    return descending ? sorted.reverse() : sorted;
  }

  // Reihenfolge der automatischen Personen-Spalten (auto_source.sort).
  function matrixParticipantPool(blockConfig: Record<string, any>) {
    const { sort } = matrixAutoSourceInfo(blockConfig);
    const participants = availableParticipants.filter(isParticipantSelectable);
    if (sort === "last_name") {
      return sortByLabel(participants, (p) => `${p.last_name ?? ""} ${p.first_name ?? ""} ${p.display_name}`);
    }
    if (sort === "alpha" || sort === "alpha_desc") {
      return sortByLabel(participants, (p) => p.display_name, sort === "alpha_desc");
    }
    return participants;
  }

  function matrixListEntryTitle(entry: StructuredListEntry) {
    return listEntryLabel(entry);
  }

  function matrixListPool(blockConfig: Record<string, any>) {
    const { listId, sort } = matrixAutoSourceInfo(blockConfig);
    // auto_source.list_id steht aus der Vorlage intern; Einträge sind unter der öffentlichen ID geladen
    const publicListId = listId ? listDefinitionsById.get(listId)?.id ?? listId : null;
    const entries = publicListId ? (listEntriesByDefinition[publicListId] ?? listEntriesByDefinition[listId ?? ""] ?? []) : [];
    return sort === "alpha" || sort === "alpha_desc" ? sortByLabel(entries, matrixListEntryTitle, sort === "alpha_desc") : entries;
  }

  function generateMatrixColumns(blockId: string, blockConfig: Record<string, any>) {
    const { source, listId } = matrixAutoSourceInfo(blockConfig);
    const rows = matrixRows(blockConfig);

    let nextColumns: Array<Record<string, any>> = [];

    if (source === "participants") {
      nextColumns = matrixParticipantPool(blockConfig).map((participant) => buildMatrixColumnForParticipant(rows, participant));
    } else if (source === "events") {
      nextColumns = matrixEventPool(blockConfig).map((event) => buildMatrixColumnForEvent(rows, event));
    } else if (source === "list") {
      nextColumns = matrixListPool(blockConfig).map((entry) => buildMatrixColumnForListEntry(rows, entry));
    }

    if (!nextColumns.length) return;
    saveMatrixColumns(blockId, blockConfig, nextColumns);
  }

  // Karten aus einer Liste («gen-l-<Eintrag>»): beim Anlegen des Protokolls mit interner,
  // im Editor mit öffentlicher Eintrags-ID. Beide auf die öffentliche ID abbilden.
  function matrixColumnKey(blockId: string, column: Record<string, any>): string {
    const id = String(column.id ?? "");
    if (!id.startsWith("gen-l-")) return id;
    const raw = id.slice("gen-l-".length);
    const block = element.blocks.find((entry) => entry.id === blockId);
    return `gen-l-${block?.public_reference_ids?.list_entries?.[raw] ?? raw}`;
  }

  // Karten aus einer Liste stehen immer in der Reihenfolge der Liste (bzw. ihrer Sortierung),
  // egal wann sie hinzugekommen sind; übrige Karten behalten ihre Reihenfolge dahinter.
  function orderMatrixColumns(blockId: string, blockConfig: Record<string, any>, columns: Array<Record<string, any>>) {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    if (matrixAutoSourceInfo(blockConfig).source !== "list") return columns;
    const position = new Map(matrixListPool(blockConfig).map((entry, index) => [`gen-l-${entry.id}`, index]));
    return columns
      .map((column, index) => ({ column, index, rank: position.get(matrixColumnKey(blockId, column)) ?? Number.MAX_SAFE_INTEGER }))
      .sort((left, right) => left.rank - right.rank || left.index - right.index)
      .map(({ column }) => column);
  }

  // Abgleich der Listen-Karten mit dem aktuellen Stand der Liste: neue Einträge kommen als
  // Karte dazu, Titel und Werte der Listenzeilen (auto_source_field) werden übernommen, im
  // Protokoll erfasste Werte der übrigen Zeilen bleiben. Karten gelöschter Einträge fallen
  // weg, ausser sie tragen erfasste Werte – dann bleiben sie als «nicht mehr in der Liste».
  // null, solange die Liste nicht geladen ist oder nichts abzugleichen ist.
  function matrixListSync(blockId: string, blockConfig: Record<string, any>): Array<Record<string, any>> | null {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
    const { source, listId } = matrixAutoSourceInfo(blockConfig);
    if (source !== "list" || !listId) return null;
    const publicListId = listDefinitionsById.get(listId)?.id ?? listId;
    if (!listEntriesByDefinition[publicListId] && !listEntriesByDefinition[listId]) return null;
    const rows = matrixRows(blockConfig);
    const rowKeys = rows.map((row, rowIndex) => String(row.id ?? row.sort_index ?? rowIndex));
    const listRowIds = new Set(rowKeys.filter((_, index) => matrixSourceFieldForRow("list", rows[index])));
    const columns = matrixColumns(blockConfig);
    const columnByKey = new Map(columns.map((column) => [matrixColumnKey(blockId, column), column]));
    const sameValue = (left: unknown, right: unknown) => JSON.stringify(left ?? {}) === JSON.stringify(right ?? {});
    const hasEnteredValue = (column: Record<string, any>) => {
      const cells = asObject(column.row_values ?? column.values);
      return rows.some((row, index) => {
        if (listRowIds.has(rowKeys[index])) return false;
        const cell = asObject(cells[rowKeys[index]]);
        const filled = Object.values(cell).some((value) =>
          Array.isArray(value) ? value.length > 0 : typeof value === "string" ? value.trim() !== "" : value != null
        );
        return filled && !sameValue(cell, matrixDefaultCellValue(row));
      });
    };

    let changed = false;
    const usedKeys = new Set<string>();
    const next: Array<Record<string, any>> = matrixListPool(blockConfig).map((entry) => {
      const fresh = buildMatrixColumnForListEntry(rows, entry);
      const existing = columnByKey.get(fresh.id);
      if (!existing) {
        changed = true;
        return fresh;
      }
      usedKeys.add(fresh.id);
      const cells = { ...asObject(existing.row_values ?? existing.values) };
      for (const rowId of listRowIds) {
        const freshCell = fresh.row_values[rowId] ?? {};
        if (!sameValue(cells[rowId], freshCell)) changed = true;
        cells[rowId] = freshCell;
      }
      if (existing.title !== fresh.title || existing.list_removed) changed = true;
      const { list_removed: _removed, ...rest } = existing;
      return { ...rest, title: fresh.title, row_values: cells };
    });
    for (const column of columns) {
      const key = matrixColumnKey(blockId, column);
      if (usedKeys.has(key)) continue;
      if (!key.startsWith("gen-l-")) {
        next.push(column);
      } else if (hasEnteredValue(column)) {
        if (!column.list_removed) changed = true;
        next.push({ ...column, list_removed: true });
      } else {
        changed = true;
      }
    }
    return changed ? next : null;
  }

  // Non-destructive counterpart to generateMatrixColumns for planning mode: toggling a
  // candidate on/off only adds a column or flips its `hidden` flag, never overwrites or
  // drops existing (possibly manually edited) columns like the bulk "Generieren" button does.
  function matrixCandidateItems(blockId: string, blockConfig: Record<string, any>): CandidateItem[] {
    const { source } = matrixAutoSourceInfo(blockConfig);
    const columns = matrixColumns(blockConfig);
    const columnById = new Map(columns.map((c) => [matrixColumnKey(blockId, c), c]));

    function toItem(id: string, label: string, sublabel?: string): CandidateItem {
      const existing = columnById.get(id);
      return {
        id,
        label,
        sublabel,
        checked: Boolean(existing) && !existing!.hidden,
      };
    }

    if (source === "participants") {
      return matrixParticipantPool(blockConfig).map((p) => toItem(`gen-p-${p.id}`, p.display_name));
    }
    if (source === "events") {
      return matrixEventPool(blockConfig)
        .map((e) => toItem(`gen-e-${e.id}`, e.title, `${formatDate(e.event_date)}${e.tag ? ` · ${e.tag}` : ""}`));
    }
    if (source === "list") {
      return matrixListPool(blockConfig).map((entry) => toItem(`gen-l-${entry.id}`, matrixListEntryTitle(entry)));
    }
    return [];
  }

  function toggleMatrixColumn(blockId: string, blockConfig: Record<string, any>, candidateId: string, nextChecked: boolean) {
    const { source } = matrixAutoSourceInfo(blockConfig);
    const columns = matrixColumns(blockConfig);
    const existing = columns.find((c) => matrixColumnKey(blockId, c) === candidateId);

    if (existing) {
      saveMatrixColumns(
        blockId,
        blockConfig,
        orderMatrixColumns(blockId, blockConfig, columns.map((c) => (c === existing ? { ...c, hidden: !nextChecked } : c)))
      );
      return;
    }
    if (!nextChecked) return; // nothing to hide, no existing column
    const rows = matrixRows(blockConfig);
    let newColumn: Record<string, any> | null = null;
    if (source === "participants") {
      const participant = availableParticipants.find((p) => `gen-p-${p.id}` === candidateId);
      if (participant) newColumn = buildMatrixColumnForParticipant(rows, participant);
    } else if (source === "events") {
      const event = matrixEventPool(blockConfig).find((e) => `gen-e-${e.id}` === candidateId);
      if (event) newColumn = buildMatrixColumnForEvent(rows, event);
    } else if (source === "list") {
      const entry = matrixListPool(blockConfig).find((e) => `gen-l-${e.id}` === candidateId);
      if (entry) newColumn = buildMatrixColumnForListEntry(rows, entry);
    }
    if (!newColumn) return;
    // An ihren Platz in der Liste, nicht ans Ende
    saveMatrixColumns(blockId, blockConfig, orderMatrixColumns(blockId, blockConfig, [...columns, newColumn]));
  }

  // Lädt die Termine aller Filter mit Zyklus in diesem Element (Terminliste, Matrix-Automodus,
  // Matrixzeilen, eingebettete Terminlisten), siehe filteredEvents.
  const cycleFilters: EventFilter[] = element.blocks.flatMap((block) => {
    const config = asObject(block.configuration_snapshot_json);
    const rows = Array.isArray(config.rows) ? (config.rows as Array<Record<string, any>>) : [];
    return [
      blockEventFilter(config),
      matrixAutoSourceInfo(config).eventFilter,
      ...rows.map((row) => normalizeEventFilter(asObject(row.row_config).event_filter, "future")),
    ];
  });
  const cycleRequests = new Map<string, { configId: string; offset: number }>();
  for (const filter of cycleFilters) {
    const key = cyclePoolKey(filter);
    if (key && filter.cycle) {
      cycleRequests.set(key, { configId: (filter.cycle.config_id ?? focusedTemplate?.cycle_config_id) as string, offset: filter.cycle.offset });
    }
  }
  const cycleRequestKeys = [...cycleRequests.keys()].sort().join("|");
  // Neu laden (nach Anlegen/Löschen): alle Pools erneut holen, der alte Stand bleibt bis dahin sichtbar
  const loadedCyclePoolVersion = useRef(new Map<string, number>());
  useEffect(() => {
    let cancelled = false;
    for (const [key, request] of cycleRequests) {
      if (cycleEventPools[key] && loadedCyclePoolVersion.current.get(key) === cyclePoolVersion) continue;
      loadedCyclePoolVersion.current.set(key, cyclePoolVersion);
      fetchCycleEvents(protocol.id, { cycleConfigId: request.configId, cycleOffset: request.offset, limit: 500 })
        .then((result) => { if (!cancelled) setCycleEventPools((current) => ({ ...current, [key]: result.items })); })
        .catch((error) => {
          loadedCyclePoolVersion.current.delete(key);
          if (!cancelled) showToast(error instanceof Error ? error.message : String(error), "error");
        });
    }
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cycleRequestKeys, protocol.id, cyclePoolVersion]);

  // Nur bei Änderungen an den Pendenzen dieses Punkts (todosByBlock gilt für alle Punkte).
  const ownTodoListsRef = useRef<Array<ProtocolTodo[] | undefined>>([]);
  const ownTodoLists = element.blocks.map((block) => todosByBlock[block.id]);
  if (ownTodoLists.length !== ownTodoListsRef.current.length || ownTodoLists.some((list, index) => list !== ownTodoListsRef.current[index])) {
    ownTodoListsRef.current = ownTodoLists;
  }
  const ownTodoListsKey = ownTodoListsRef.current;
  useEffect(() => {
    if (FIELD_SIZING_SUPPORTED) return;
    const fields = sectionRef.current?.querySelectorAll<HTMLTextAreaElement>(".todo-main-compact .todo-input") ?? [];
    fields.forEach((field) => autoResizeTodoField(field));
  }, [element.id, ownTodoListsKey]);

  useEffect(() => {
    const section = sectionRef.current;
    if (!section) return;
    const wraps = section.querySelectorAll<HTMLElement>(".event-table-wrap-scrollable");
    wraps.forEach((wrap) => {
      const upcomingRow = wrap.querySelector<HTMLElement>("tr[data-upcoming]");
      if (!upcomingRow) return;
      // Steht die Trennzeile «Ab Sitzung» direkt davor, bleibt sie sichtbar
      const previous = upcomingRow.previousElementSibling;
      const target = previous instanceof HTMLElement && previous.classList.contains("protocol-event-separator") ? previous : upcomingRow;
      const theadH = wrap.querySelector<HTMLElement>("thead")?.offsetHeight ?? 0;
      wrap.scrollTop = target.offsetTop - theadH;
    });
  }, [element.id]);

  // Entfernen: Blöcke bleiben unsichtbar mit manually_hidden stehen, daran erkennen
  // Folgeprotokolle derselben Vorlage den Termin und erzeugen ihn für diesen Punkt nie mehr
  // (protocol_service._manually_hidden_event_ids). Optional zuerst die Tags vom Termin entfernen.
  async function confirmRemoveSeriesEvent(removeTags: string[]) {
    if (!removingSeriesEvent) return;
    const { title, event, blockIds } = removingSeriesEvent;
    setRemovingSeriesBusy(true);
    try {
      if (event && removeTags.length && blockIds[0]) {
        const saved = await updateEventFromBlock(blockIds[0], event.id, { tag: eventTagWithout(event.tag, removeTags) });
        if (!saved) return;
        refreshEventBlockCandidates();
      }
      for (const blockId of blockIds) await hideEventBlock(blockId);
      setRemovingSeriesEvent(null);
      showToast(t("eventSeries.removed", { title }), "success");
    } finally {
      setRemovingSeriesBusy(false);
    }
  }

  // Automatisch pro Termin erzeugte Blöcke (repeat_source_type=event) laufen als eine Gruppe
  // (EventSeriesGroup): je Termin eine Karte mit den Blöcken dieses Termins. Alle anderen
  // Blöcke rendern unverändert über ``renderBlock``.
  function isAutoEventBlock(block: ProtocolElement["blocks"][number]) {
    const config = asObject(block.configuration_snapshot_json);
    // «Termin verknüpfen» (1.16, Teil 2) ist ein eigener Block, keine Termin-Karte «Pro Termin»
    return config.repeat_source_type === "event" && config.repeat_source_id != null && !(config.event_link === true && block.origin === "protocol");
  }
  function renderBlocksWithSeries(renderBlock: (block: ProtocolElement["blocks"][number], blockIndex: number) => ReactNode): ReactNode[] {
    const out: ReactNode[] = [];
    let index = 0;
    while (index < element.blocks.length) {
      const first = element.blocks[index];
      if (!isAutoEventBlock(first)) {
        out.push(renderBlock(first, index));
        index += 1;
        continue;
      }
      const groups = new Map<string, { blocks: ProtocolElement["blocks"]; nodes: ReactNode[] }>();
      while (index < element.blocks.length && isAutoEventBlock(element.blocks[index])) {
        const block = element.blocks[index];
        const key = blockEventPublicId(block) ?? `block-${block.id}`;
        const group = groups.get(key) ?? { blocks: [], nodes: [] };
        group.blocks.push(block);
        if (block.is_visible_snapshot) group.nodes.push(renderBlock(block, index));
        groups.set(key, group);
        index += 1;
      }
      // Entfernte Termine (alle Blöcke manually_hidden/unsichtbar) erscheinen nicht mehr.
      const entries: EventSeriesEntry[] = [...groups.entries()]
        .filter(([, group]) => group.blocks.some((b) => b.is_visible_snapshot))
        .map(([key, group]) => ({
          key,
          event: availableEvents.find((e) => e.id === key) ?? null,
          label: String(asObject(group.blocks[0].configuration_snapshot_json).repeat_source_label ?? t("unknownEvent")),
          content: group.nodes,
        }));
      const blocksOf = (entry: EventSeriesEntry) => groups.get(entry.key)?.blocks ?? [];
      const seriesFilter = normalizeEventFilter(asObject(first.configuration_snapshot_json).repeat_event_filter);
      const seriesTag = eventFilterTagText(seriesFilter);
      const entryTitle = (entry: EventSeriesEntry) => entry.event?.title || entry.label;
      out.push(
        <EventSeriesGroup
          key={`series-${first.id}`}
          entries={entries}
          tag={seriesTag}
          canChoose={isPlanningMode && !isReadOnly}
          canEdit={!isReadOnly}
          onChoose={() => setShowEventBlockPicker(true)}
          onEditEvent={(entry) => setEditingSeriesEvent({ eventId: entry.key, blockId: blocksOf(entry)[0]?.id ?? "" })}
          // Vertagen: Blöcke löschen - ohne manually_hidden erzeugt das nächste Protokoll sie neu.
          onPostpone={(entry) => {
            void (async () => {
              const title = entryTitle(entry);
              const ok = await confirm({ message: t("eventSeries.postponeConfirm", { title }), tone: "danger", confirmLabel: t("eventSeries.postponeAction") });
              if (!ok) return;
              for (const b of blocksOf(entry)) await removeEventBlock(b.id);
              showToast(t("eventSeries.postponed", { title }), "success");
            })();
          }}
          onRemove={(entry) => {
            setRemovingSeriesEvent({
              title: entryTitle(entry),
              event: entry.event,
              blockIds: blocksOf(entry).map((b) => b.id),
              tags: entry.event ? matchingEventTags(entry.event.tag, seriesFilter.tags) : [],
            });
          }}
        />
      );
    }
    return out;
  }
  const editingEvent = editingSeriesEvent ? availableEvents.find((e) => e.id === editingSeriesEvent.eventId) ?? eventBlockCandidates.find((e) => e.id === editingSeriesEvent.eventId) ?? null : null;
  const editingEventConfig = asObject(element.blocks.find((b) => b.id === editingSeriesEvent?.blockId)?.configuration_snapshot_json);

  return (
    <>
    {fineDeleteDialog}
    <section
      id={`protocol-element-${element.id}`}
      ref={sectionRef}
      className={`protocol-doc-section${element.is_visible_snapshot ? "" : " protocol-doc-section-hidden"}`}
      aria-labelledby={`protocol-element-title-${element.id}`}
    >
      {/* Kopf: Nummer, Titel (Serif) und Hinweise; mit Recht Umbenennen und Aus-/Einblenden */}
      <ProtocolSectionTitle
        elementId={element.id}
        number={elementIndex + 1}
        title={element.section_name_snapshot}
        templateTitle={element.template_title ?? null}
        hidden={!element.is_visible_snapshot}
        canRename={canRenameElement && element.origin !== "session"}
        canToggleHidden={canToggleElementHidden && element.origin !== "session"}
        onRename={onRenameElement}
        onToggleHidden={(elementId, hidden) => onToggleElementVisible(elementId, hidden)}
      >
        <PdfOmittedHint entry={pdfElementCoverage} />
      </ProtocolSectionTitle>
      <div
        className="element-block-stack"
        // Ziehen am Griff (Teil 2): Ziel ist der Block unter dem Zeiger (ein Handler für alle Blöcke)
        onDragOver={draggedBlockId ? (event) => {
          const target = (event.target as HTMLElement).closest<HTMLElement>("[data-block-id]")?.dataset.blockId;
          if (!target || target === draggedBlockId) return;
          event.preventDefault();
          setBlockDropTarget(target);
        } : undefined}
        onDrop={draggedBlockId ? (event) => {
          event.preventDefault();
          if (blockDropTarget && blockDropTarget !== draggedBlockId) onReorderBlock?.(element.id, draggedBlockId, blockDropTarget);
          setDraggedBlockId(null);
          setBlockDropTarget(null);
        } : undefined}
      >
        {element.blocks.length === 0 && element.show_when_empty && (
          isPlanningMode ? (
            <div className="editor-block-empty-placeholder-auto">
              <span>{t("noElementsShown")}</span>
              <PlanningIconTrigger
                title={t("chooseEvents")}
                icon="☑"
                onClick={() => setShowEventBlockPicker(true)}
              />
            </div>
          ) : (
            <div className="element-block-empty-hint">{t("noEventsInRange")}</div>
          )
        )}
        {renderBlocksWithSeries((block, blockIndex) => {
          const blockTitle = visibleBlockTitle(block);
          const elementType = block.element_type_code ?? "unknown";
          const elementTypeLabel: Record<string, string> = {
            text: t("blockTypeText"), static_text: t("blockTypeText"), display: t("blockTypeDisplay"), form: t("blockTypeForm"),
            todo: t("blockTypeTodo"), image: t("blockTypeImage"), bullet_list: t("blockTypeBulletList"),
            event_list: t("eventsLabel"), attendance: t("blockTypeAttendance"), matrix: t("blockTypeMatrix"),
            session_date: t("blockTypeSessionDate"), finance_balance: t("blockTypeFinanceBalance"),
            finance_transactions: t("blockTypeFinanceTransactions"), finance_decision: t("blockTypeFinanceDecision"), fine_list: t("blockTypeFineList"),
            chart: t("blockTypeChart"), entry_exit: t("blockTypeEntryExit"),
            session_notes: t("blockTypeSessionNotes"),
            event_link: t("editor.blocks.type.event_link"), list: t("editor.blocks.type.list"), people: t("editor.blocks.type.people"),
          };
          const blockConfig = asObject(block.configuration_snapshot_json);
          // Art für den Editor (Teil 2): Formular-Blöcke «Termin verknüpfen» bzw. «Liste anzeigen»
          const kind = blockKind(block);
          // Matrix blocks lock per-cell instead (see cellFieldKey below), so the whole-block
          // lock is skipped there to avoid one cell's edit blocking every other cell.
          const blockFieldKey = `block-${block.id}`;
          const blockLockHolder = elementType !== "matrix" ? collab.isLockedByOther(blockFieldKey) : null;
          // Effective editability: forced open in geplant/durchgeführt, locked in abgeschlossen
          const isHidden = !block.is_visible_snapshot;
          // Termine einer Serie («Pro Termin») blenden sich über ihre eigene Karte ein und aus
          const isSeriesEventBlock = blockConfig.repeat_source_type === "event" && blockConfig.repeat_source_id != null && kind !== "event_link";
          // Ausgeblendet, aber in der Vorbereitung sichtbar: eingeklappte Kopfzeile, Inhalt nur zum Ansehen
          const isCollapsibleHidden = isHidden && !isSeriesEventBlock && blockConfig.manually_hidden !== true;
          const hiddenExpanded = isCollapsibleHidden && expandedHiddenBlocks.has(block.id);
          const blockEditable = !isReadOnly && !blockLockHolder && !isCollapsibleHidden && (forceEditable || block.is_editable_snapshot);
          // In planning mode ("geplant"), the Terminliste is read-only inline; adding/
          // editing/deleting Termine moves into the Terminübersicht popup.
          const eventListInlineEditable = blockEditable && !isPlanningMode;
          const editableEventRows = elementType === "event_list" ? eventRowsForBlock(blockConfig) : [];
          const editableEventColumns = elementType === "event_list" ? eventColumnVisibility(blockConfig) : null;
          const forcedEventTag = elementType === "event_list" ? eventFilterTagText(blockEventFilter(blockConfig)) : "";
          const allowEventEndDate = elementType === "event_list" ? blockConfig.event_allow_end_date === true : false;
          // Zusammenfassung/Umschalter beziehen sich auf alle Termine des Blocks, die Tabelle
          // zeigt mit «Kommend» nur die nicht vergangenen (reine Ansicht).
          const blockEventTimeline = eventTimeline(editableEventRows, protocol.protocol_date);
          const eventShowUpcomingOnly = elementType === "event_list" && blockEventTimeline.pastCount > 0 && eventUpcomingOnly[block.id] === true;
          const displayedEventRows = eventShowUpcomingOnly
            ? editableEventRows.filter((_, index) => !blockEventTimeline.past[index])
            : editableEventRows;
          const displayedEventTimeline = eventShowUpcomingOnly ? eventTimeline(displayedEventRows, protocol.protocol_date) : blockEventTimeline;
          const firstUpcomingIndex = displayedEventTimeline.firstUpcomingIndex;
          // Neue Darstellung nur in der Anzeige; die (Inline-)Bearbeitung behält ihre Felder
          const eventDisplayMode = !eventListInlineEditable;
          const eventTagInTitle = eventDisplayMode && !!editableEventColumns?.showTag && !!editableEventColumns?.showTitle;
          const eventColumnCount = Number(editableEventColumns?.showDate) + Number(editableEventColumns?.showTag && !eventTagInTitle) + Number(editableEventColumns?.showTitle) + Number(editableEventColumns?.showDescription) + Number(editableEventColumns?.showLocation) + Number(editableEventColumns?.showOrganizers) + Number(editableEventColumns?.showParticipantCount) + Number(editableEventColumns?.showCancelled) + Number(eventListInlineEditable);
          const newEventDraft =
            elementType === "event_list" ? newEventDrafts[block.id] ?? newEventRowDraft(blockConfig) : null;
          const showNewEventRow = elementType === "event_list" ? openNewEventRows[block.id] === true : false;
          const creatingNewEventRow = elementType === "event_list" ? creatingNewEventRows[block.id] === true : false;
          const allowMatrixColumnManagement =
            elementType === "matrix" ? blockEditable && blockConfig.allow_column_management === true : false;
          const matrixAutoSourceType = elementType === "matrix" ? matrixAutoSourceInfo(blockConfig).source : "";
          // Planning mode ("geplant") replaces the inline column toolbar/"Generieren" for
          // auto-sourced matrices with the checkbox popup; manual matrices and "durchgeführt"
          // keep the existing inline management untouched.
          const matrixPlanningManageable = isPlanningMode && allowMatrixColumnManagement && Boolean(matrixAutoSourceType);
          const matrixInlineColumnManagement = allowMatrixColumnManagement && !matrixPlanningManageable;
          const todoDueTagFilters = elementType === "todo"
            ? String(blockConfig.todo_due_tag_filter ?? "").split(",").map((t) => t.trim().toLowerCase()).filter(Boolean)
            : [];
          const todoDueEvents = elementType === "todo"
            ? [...availableEvents]
                .filter((e) => !todoDueTagFilters.length || todoDueTagFilters.some((f) => (e.tag ?? "").toLowerCase().includes(f)))
                .sort((a, b) => a.event_date.localeCompare(b.event_date))
            : [];
          const isEventLink = kind === "event_link" && blockConfig.repeat_source_id != null;
          const isAutoEventBlock = !isEventLink && blockConfig.repeat_source_type === "event" && blockConfig.repeat_source_id != null;
          // L4: Text, Aufzählung und Pendenzen zeigen ausserhalb des aktiven Blocks nur die statische
          // Darstellung; erst «Bearbeiten» (oder Strg+Enter) hängt den Editor ein.
          const hasStaticView = STATIC_VIEW_TYPES.has(elementType);
          const isBlockActive = activeBlockId === block.id;
          const canActivate = hasStaticView && blockEditable;
          // Textblock mit DB-Speicherziel: schreibt jede Änderung in das Feld des Termins
          const syncsToEvent = isAutoEventBlock && Boolean(String(blockConfig.sync_target_field ?? ""));
          const canEditBlockTitle = Boolean(onRenameBlock) && !isReadOnly && !blockLockHolder && element.origin !== "session";
          // Blöcke einstellen (1.16): nicht in den Sitzungsnotizen und nicht in Termin-Karten «Pro Termin»
          const canManageBlock = Boolean(onOpenBlockSettings) && !isReadOnly && element.origin !== "session" && !isAutoEventBlock && elementType !== "session_notes";
          // Wie im PDF: Blocktitel gleich dem Traktandentitel erscheint nicht doppelt
          const shownBlockTitle = blockTitle && normalizeTitle(blockTitle) !== normalizeTitle(element.section_name_snapshot) ? blockTitle : null;
          const typeLabel = elementTypeLabel[kind] ?? kind;
          const blockLabel = shownBlockTitle || typeLabel;
          // Ganze Liste im Block: Stand der Momentaufnahme im Blockkopf (Design 1.19 «Daten aktualisiert»)
          const wholeListSnapshotHead = elementType === "form" && blockConfig.linked_list_id
            ? (blockConfig.list_snapshot as WholeListSnapshot | undefined)
            : undefined;
          const wholeListLive = wholeListSnapshotHead ? listDefinitionsById.get(String(blockConfig.linked_list_id)) : undefined;
          const wholeListStale = !isReadOnly && !!wholeListSnapshotHead && !!wholeListLive && wholeListLive.content_version > wholeListSnapshotHead.synced_version;
          const wholeListUndo = !isReadOnly && !!wholeListSnapshotHead?.previous;
          // Zähler in der eingeklappten Kopfzeile eines ausgeblendeten Blocks
          const hiddenCountLabel = isCollapsibleHidden ? hiddenBlockCount(t, block, blockConfig, todosByBlock[block.id]?.length ?? 0, listEntriesByDefinition) : null;
          const blockMenuItems: ActionMenuItem[] = canManageBlock ? [
            { label: t("editor.blocks.menu.settings"), onClick: () => onOpenBlockSettings?.(block.id) },
            ...(canEditBlockTitle ? [{ label: shownBlockTitle ? t("editor.blocks.menu.rename") : t("editor.blocks.menu.addTitle"), onClick: () => { setEditingBlockTitleId(block.id); collab.lockField(blockFieldKey); } }] : []),
            ...(blockIndex > 0 ? [{ label: t("editor.blocks.menu.up"), onClick: () => onMoveBlock?.(element.id, block.id, -1) }] : []),
            ...(blockIndex < element.blocks.length - 1 ? [{ label: t("editor.blocks.menu.down"), onClick: () => onMoveBlock?.(element.id, block.id, 1) }] : []),
            {
              label: block.export_visible_snapshot ? t("editor.blocks.menu.pdfOff") : t("editor.blocks.menu.pdfOn"),
              onClick: () => onToggleBlockPdf?.(block.id, !block.export_visible_snapshot),
            },
            // Verknüpfter Termin: «Verknüpfung lösen» (der Termin bleibt im Kalender) statt löschen
            ...(block.origin === "protocol" ? [{
              label: isEventLink ? t("editor.blocks.menu.unlink") : t("editor.blocks.menu.delete"),
              onClick: () => onDeleteBlock?.(block.id, blockLabel, isEventLink ? "unlink" : "delete"),
              danger: true, separatorBefore: true,
            }] : []),
          ] : [];
          return (
            <Fragment key={block.id}>
            <section
              className={`card editor-block-card${blockDropTarget === block.id ? " editor-block-card-drop" : ""}${isBlockActive ? " editor-block-card-active" : ""}${elementType === "event_list" ? " editor-block-card-event-list" : ""}${isHidden ? " editor-block-card-hidden" : ""}${isCollapsibleHidden ? " editor-block-card-hidden-view" : ""}${isCollapsibleHidden && !hiddenExpanded ? " editor-block-card-collapsed" : ""}${blockLockHolder ? " editor-block-card-locked" : ""}${isAutoEventBlock ? " editor-block-card-in-series" : ""}${matrixPlanningManageable ? " editor-block-card-auto-generated" : ""}`}
              key={block.id}
              data-block-id={block.id}
              data-block-type={elementType}
              // Maus-Abkürzung: Klick in einen statischen Block aktiviert ihn (Tastatur: «Bearbeiten», Strg+Enter)
              onClick={canActivate && !isBlockActive ? (event) => { // a11y-ok: Tastatur über den Knopf «Bearbeiten» und Strg+Enter
                if ((event.target as HTMLElement).closest("button, a, input, textarea, select, label, [role='button'], [role='checkbox']")) return;
                onActivateBlock(block.id);
              } : undefined}
              // Escape verlässt den aktiven Block (Fokus zurück auf «Bearbeiten»); Menüs und Dialoge
              // darin behandeln Escape vorher selbst (defaultPrevented)
              // capture: vor dem Editor (Tiptap nimmt Escape sonst selbst); offene Auswahllisten
              // im Block (aria-expanded) behalten ihr Escape
              onKeyDownCapture={isBlockActive ? (event) => {
                // Taste «/» im leeren Text: Block danach einfügen (Design «Block einfügen»)
                const target = event.target as HTMLElement;
                if (event.key === "/" && canAddBlocks && elementType === "text" && target.isContentEditable && !target.textContent?.trim()) {
                  event.preventDefault();
                  onActivateBlock(null);
                  setSlashMenuAfter(block.id);
                  return;
                }
                if (event.key !== "Escape" || event.defaultPrevented) return;
                // Escape im Titelfeld bricht nur das Umbenennen ab
                if ((event.target as HTMLElement).closest("[data-inline-title]")) return;
                if ((event.target as HTMLElement).closest('[aria-expanded="true"]')) return;
                event.preventDefault();
                onActivateBlock(null);
                window.requestAnimationFrame(() => {
                  document.querySelector<HTMLElement>(`[data-block-activate="${block.id}"]`)?.focus();
                });
              } : undefined}
              // Statische Blöcke sperren erst im aktiven Zustand (Tab durch das Dokument sperrt nichts)
              onFocusCapture={elementType === "matrix" || (hasStaticView && !isBlockActive) ? undefined : () => collab.lockField(blockFieldKey)}
              onBlurCapture={
                elementType === "matrix"
                  ? undefined
                  : (event) => {
                      if (!event.currentTarget.contains(event.relatedTarget as Node)) {
                        collab.unlockField(blockFieldKey);
                      }
                    }
              }
            >
              <div className="editor-panel-header">
                <div>
                  {/* In einer Termin-Karte ist der Blocktitel nur noch das Feldlabel: Termin und
                      Typ stehen bereits im Kartenkopf. */}
                  {isAutoEventBlock ? (
                    <div className="field-label">
                      {blockTitle || (elementTypeLabel[elementType] ?? elementType)}
                      <PdfOmittedHint entry={pdfBlockCoverage[block.id]} />
                      {syncsToEvent ? (
                        <span className="event-series-linked" title={t("eventSeries.linkedTitle")}>
                          <ActionIcon name="link" /> {t("eventSeries.linked")}
                        </span>
                      ) : null}
                    </div>
                  ) : isCollapsibleHidden ? (
                    <div className="editor-block-hidden-head">
                      <button
                        type="button"
                        className="editor-block-hidden-toggle"
                        aria-expanded={hiddenExpanded}
                        onClick={() => setExpandedHiddenBlocks((current) => {
                          const next = new Set(current);
                          if (next.has(block.id)) next.delete(block.id);
                          else next.add(block.id);
                          return next;
                        })}
                      >
                        <ActionIcon name={hiddenExpanded ? "chevronDown" : "chevronRight"} aria-hidden="true" />
                        <span className="eyebrow">{typeLabel}</span>
                        {shownBlockTitle ? <strong>{shownBlockTitle}</strong> : null}
                        {hiddenCountLabel ? <span className="muted">{hiddenCountLabel}</span> : null}
                      </button>
                      <Badge variant="neutral" className="editor-block-hidden-chip">
                        <ActionIcon name="hide" aria-hidden="true" /> {t(block.export_visible_snapshot ? "editor.blocks.hidden.chipPdf" : "editor.blocks.hidden.chipNoPdf")}
                      </Badge>
                    </div>
                  ) : (
                    <div className="eyebrow">{typeLabel}{isHidden ? <>{` · ${t("hiddenSuffix")}`}<HelpPopover topic={t("hiddenBlockHelpTopic")} docs={{ page: "vorlagen", anchor: "bausteine" }}>{t("hiddenBlockHelp", { pdf: block.export_visible_snapshot ? "yes" : "no" })}</HelpPopover></> : null}<PdfOmittedHint entry={pdfBlockCoverage[block.id]} />{block.export_visible_snapshot ? null : ` · ${t("editor.blocks.notInPdf")}`} <BlockOriginBadge origin={block.origin} customized={block.config_customized} /></div>
                  )}
                  {(shownBlockTitle || (canEditBlockTitle && editingBlockTitleId === block.id)) && !isAutoEventBlock && !isCollapsibleHidden ? (
                    // Titel am Ort ändern (1.16): wie Traktandum-Titel nur mit Bearbeitungsrecht und offenem
                    // Protokoll, nicht während jemand anderes den Block sperrt; gilt nur in diesem Protokoll
                    <ProtocolInlineTitle
                      title={shownBlockTitle ?? ""}
                      canEdit={canEditBlockTitle}
                      editing={canEditBlockTitle && editingBlockTitleId === block.id}
                      onEditingChange={(next) => {
                        setEditingBlockTitleId(next ? block.id : null);
                        // Statische Blöcke sperren sonst erst aktiv: während des Umbenennens selbst sperren
                        if (next) collab.lockField(blockFieldKey);
                        else if (!isBlockActive) collab.unlockField(blockFieldKey);
                      }}
                      onSave={(next) => onRenameBlock ? onRenameBlock(block.id, next) : Promise.resolve(false)}
                      inputClassName="protocol-doc-block-title-input"
                      inputLabel={t("editor.section.blockTitleLabel")}
                      triggerLabel={t("editor.section.editTitle", { title: shownBlockTitle ?? "" })}
                      wrap={(content) => <h3>{content}</h3>}
                    >
                      {shownBlockTitle}
                    </ProtocolInlineTitle>
                  ) : null}
                  {block.description_snapshot && (!isCollapsibleHidden || hiddenExpanded) ? <p className="muted">{block.description_snapshot}</p> : null}
                  {blockChanges ? <BlockLastChanged store={blockChanges} blockId={block.id} /> : null}
                  {blockLockHolder ? (
                    <LockBadge
                      holder={blockLockHolder}
                      onTakeover={isReadOnly ? undefined : () => {
                        // Sperre hierher holen und den Block gleich aktivieren (er hält und löst sie)
                        collab.takeoverField(blockFieldKey);
                        onActivateBlock(block.id);
                      }}
                    />
                  ) : null}
                </div>
                <div className="protocol-block-head-actions">
                {wholeListSnapshotHead ? (
                  <ListSnapshotStatus
                    stale={wholeListStale}
                    canUndo={wholeListUndo}
                    onRefresh={() => setListDiffBlockId(block.id)}
                    onUndo={() => void undoBlockListSnapshot(block.id)}
                  />
                ) : null}
                {canActivate ? (
                  isBlockActive ? (
                    <button type="button" className="button-secondary editor-block-done" onClick={() => onActivateBlock(null)}>
                      {t("blockDone")}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="button-secondary button-ghost editor-block-edit"
                      data-block-activate={block.id}
                      aria-label={t("blockEditAria", { block: blockTitle || (elementTypeLabel[elementType] ?? elementType) })}
                      onClick={() => onActivateBlock(block.id)}
                    >
                      {t("blockEdit")}
                    </button>
                  )
                ) : null}
                {blockMenuItems.length && element.blocks.length > 1 && onReorderBlock ? (
                  // Ziehen am Griff (1.16, Teil 2); Tastatur: Alt+Pfeil auf dem Griff, sonst «Nach oben/unten» im Menü
                  <button
                    type="button"
                    className="button-icon-soft button-icon-soft-sm protocol-block-grip"
                    draggable
                    aria-label={t("editor.blocks.grip", { block: blockLabel })}
                    aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                    data-reorder-key={`reorder:block:${block.id}`}
                    onDragStart={(event) => {
                      event.dataTransfer.effectAllowed = "move";
                      event.dataTransfer.setData("text/plain", block.id);
                      setDraggedBlockId(block.id);
                    }}
                    onDragEnd={() => { setDraggedBlockId(null); setBlockDropTarget(null); }}
                    onKeyDown={(event) =>
                      reorderKeyDown(event, {
                        index: blockIndex,
                        count: element.blocks.length,
                        focusKey: `reorder:block:${block.id}`,
                        // Fokus bleibt danach auf dem Griff (focusKey)
                        move: (from, to) => onMoveBlock?.(element.id, block.id, to > from ? 1 : -1),
                      })
                    }
                  >
                    <span aria-hidden="true">⋮⋮</span>
                  </button>
                ) : null}
                {blockMenuItems.length ? (
                  <ActionMenu items={blockMenuItems} ariaLabel={t("editor.blocks.menu.label", { block: blockLabel })} heading={shownBlockTitle ? t("editor.blocks.named", { type: typeLabel, title: shownBlockTitle }) : typeLabel} />
                ) : null}
                </div>
              </div>
              {listDiffBlockId === block.id && wholeListSnapshotHead ? (
                <ListSnapshotDiffDialog
                  blockId={block.id}
                  title={blockLabel}
                  current={wholeListSnapshotHead}
                  participantNames={{
                    ...Object.fromEntries(availableParticipants.map((participant) => [participant.id, participant.display_name])),
                    ...(block.participant_names ?? {}),
                  }}
                  onClose={() => setListDiffBlockId(null)}
                  onConfirm={() => { setListDiffBlockId(null); void refreshBlockListSnapshot(block.id); }}
                />
              ) : null}
              {hiddenExpanded ? (
                <p className="editor-block-hidden-note">
                  <span>{t(block.export_visible_snapshot ? "editor.blocks.hidden.notePdf" : "editor.blocks.hidden.noteNoPdf")}</span>
                  {onShowBlock && !isReadOnly ? (
                    <button type="button" className="button-ghost" onClick={() => onShowBlock(block.id)}>
                      {t("editor.blocks.hidden.showAgain")}
                    </button>
                  ) : null}
                </p>
              ) : null}

              {(elementType === "text" || elementType === "static_text") && (
                <ProtocolTextBlock
                  blockId={block.id}
                  store={textDraftStore}
                  serverText={block.text_content ?? ""}
                  editing={isBlockActive && blockEditable}
                  trackedBaseline={trackChangesActive && block.tracked_dirty ? block.tracked_baseline_content : undefined}
                  label={blockTitle || (elementTypeLabel[elementType] ?? elementType)}
                  onChange={handleTextChange}
                  onAcceptTrackedChanges={acceptTextTrackedChanges}
                />
              )}

              {elementType === "todo" && (() => {
                const blockTodos = todosByBlock[block.id] ?? [];
                const allBlockTags = Array.from(new Set(blockTodos.flatMap((t) => t.tags ?? []))).sort();
                const activeTag = todoTagFilter[block.id] ?? null;
                const visibleTodos = activeTag ? blockTodos.filter((t) => (t.tags ?? []).includes(activeTag)) : blockTodos;
                // Fortschritt ohne Pendenzen, die (nachverfolgt) gelöscht werden
                const progressTodos = blockTodos.filter((item) => !(trackChangesActive && item.pending_delete));
                const doneTodoCount = progressTodos.filter((item) => item.todo_status_code === "done").length;
                const todoToday = localDateToday();
                // Beim Anlegen nicht übernommene Vorgänger-Pendenzen (für die anlegende Person nicht sichtbar): neutraler Hinweis
                const predecessorHint = asObject(block.configuration_snapshot_json).predecessor_todos_hidden ? (
                  <p className="muted">{t("todoPredecessorHidden")}</p>
                ) : null;
                if (!isBlockActive) {
                  // Statische Liste (L4): Abhaken bleibt direkt möglich, alles andere nach «Bearbeiten»
                  return (
                    <div className="grid">
                      <TodoProgress done={doneTodoCount} total={progressTodos.length} />
                      {predecessorHint}
                      {blockTodos.length ? (
                        <ul className="protocol-todo-static">
                          {blockTodos.map((todo) => {
                            const isDone = todo.todo_status_code === "done";
                            const isPendingDelete = trackChangesActive && !!todo.pending_delete;
                            const isTracked = trackChangesActive && (todo.tracked_change === "added" || todo.tracked_change === "changed");
                            const due = protocolTodoDue(todo, todoToday);
                            // Sammelpendenz (1.14): Status folgt den Personen, kein Abhaken
                            const toggleable = blockEditable && !isPendingDelete && todo.completion_mode !== "individual";
                            return (
                              <li key={todo.id} className={`protocol-todo-static-row${isDone ? " protocol-todo-static-done" : ""}`}>
                                <button
                                  type="button"
                                  className={`todo-toggle${isDone ? " todo-toggle-done" : ""}`}
                                  disabled={!toggleable}
                                  aria-label={isDone ? t("reopenTodo") : t("markTodoDone")}
                                  onClick={() =>
                                    toggleable && void updateTodo(block.id, todo.id, {
                                      todo_status_id: isDone ? TODO_STATUS.open : TODO_STATUS.done,
                                      completed_at: isDone ? null : new Date().toISOString(),
                                    }).then(bumpStatsCharts)
                                  }
                                >
                                  <TodoToggleMark done={isDone} />
                                </button>
                                <span className="protocol-todo-static-main">
                                  <span className={`protocol-todo-static-task${isPendingDelete ? " tracked-strike" : isTracked ? " tracked-underline" : ""}`}>{todo.task}</span>
                                  {/* Design «Pendenzen im Protokoll»: Person und Fälligkeit als gleich hohe Chips unter der Aufgabe */}
                                  <span className="todo-chips">
                                    <span className="todo-chip">
                                      <TodoAssigneeAvatar name={todo.assigned_participant_name} />
                                      {todo.assigned_participant_name ?? t("nobody")}
                                    </span>
                                    <TodoDueChip
                                      tone={due.tone}
                                      label={(isDone ? todoDoneLabel(todo.completed_at, tTables) : null) ?? todoDueBadgeLabel(due, dueMenuLabel(todo), tTables)}
                                    />
                                    {(todo.tags ?? []).length ? <span className="protocol-todo-static-tags">{(todo.tags ?? []).map((tag) => `#${tag}`).join(" ")}</span> : null}
                                    {todo.submission_assignment_id ? <Badge variant="info">{t("sessionPanel.collect.badge")}</Badge> : null}
                                  </span>
                                </span>
                              </li>
                            );
                          })}
                        </ul>
                      ) : (
                        <p className="muted protocol-static-empty">{t("todosEmptyStatic")}</p>
                      )}
                    </div>
                  );
                }
                return (
                <div className="grid">
                  <TodoProgress done={doneTodoCount} total={progressTodos.length} />
                  {predecessorHint}
                  {allBlockTags.length > 0 && (
                    <div className="tag-filter-bar">
                      <button
                        type="button"
                        className={`tag-filter-chip${activeTag === null ? " tag-filter-chip-active" : ""}`}
                        aria-pressed={activeTag === null}
                        onClick={() => setTodoTagFilter((c) => ({ ...c, [block.id]: null }))}
                      >
                        {t("allLabel")}
                        <span className="tag-filter-chip-count">{blockTodos.length}</span>
                      </button>
                      {allBlockTags.map((tag) => (
                        <button
                          key={tag}
                          type="button"
                          className={`tag-filter-chip${activeTag === tag ? " tag-filter-chip-active" : ""}`}
                          aria-pressed={activeTag === tag}
                          onClick={() => setTodoTagFilter((c) => ({ ...c, [block.id]: c[block.id] === tag ? null : tag }))}
                        >
                          {tag}
                          <span className="tag-filter-chip-count">{blockTodos.filter((item) => (item.tags ?? []).includes(tag)).length}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="todo-list todo-rows">
                    {visibleTodos.map((todo) => {
                      const isDone = todo.todo_status_code === "done";
                      const isPendingDelete = trackChangesActive && !!todo.pending_delete;
                      const todoEditable = blockEditable && !isPendingDelete;
                      // Sammelpendenz (1.14): Status folgt den Personen, Personen im Pendenzen-Dialog
                      const collectiveParent = todo.completion_mode === "individual";
                      const isTrackedAdded = trackChangesActive && todo.tracked_change === "added";
                      const trackedBeforeTask =
                        trackChangesActive && todo.tracked_change === "changed" ? todo.tracked_change_before_json?.task : undefined;
                      const due = protocolTodoDue(todo, todoToday);
                      const dueTone = due.tone;
                      return (
                        <article className={`todo-card todo-card-compact${isDone ? " todo-card-done todo-card-strike" : ""}${isPendingDelete ? " todo-tracked-pending-delete" : ""}`} key={todo.id}>
                          <button
                            type="button"
                            className={`todo-toggle${isDone ? " todo-toggle-done" : ""}`}
                            disabled={!todoEditable || collectiveParent}
                            onClick={() =>
                              todoEditable && !collectiveParent && void updateTodo(block.id, todo.id, {
                                todo_status_id: isDone ? TODO_STATUS.open : TODO_STATUS.done,
                                completed_at: isDone ? null : new Date().toISOString(),
                              }).then(bumpStatsCharts)
                            }
                            aria-label={isDone ? t("reopenTodo") : t("markTodoDone")}
                          >
                            <TodoToggleMark done={isDone} />
                          </button>
                          <div className="todo-main todo-main-compact">
                            {trackedBeforeTask && (
                              <div className="tracked-strike tracked-before-caption">{trackedBeforeTask}</div>
                            )}
                            <TodoTaskInput
                              className={`todo-input${isPendingDelete ? " tracked-strike" : isTrackedAdded || trackedBeforeTask ? " tracked-underline" : ""}`}
                              value={todo.task}
                              readOnly={!todoEditable}
                              onResize={autoResizeTodoField}
                              onSave={(task) => {
                                setTodosByBlock((current) => ({
                                  ...current,
                                  [block.id]: (current[block.id] ?? []).map((item) =>
                                    item.id === todo.id ? { ...item, task } : item
                                  ),
                                }));
                                void updateTodo(block.id, todo.id, { task });
                              }}
                            />
                            {(isPendingDelete || isTrackedAdded || trackedBeforeTask) && (
                              <TrackedChangeHideButton
                                title={t("hideTodoChange")}
                                onAccept={() => void acceptTodoTrackedChange(block.id, todo.id)}
                              />
                            )}
                          {/* Design «Pendenzen im Protokoll»: Person und Fälligkeit als Chips unter der Aufgabe */}
                          {todoEditable && (
                          <div className="todo-inline-meta">
                            {collectiveParent ? (
                              <span className="todo-inline-collective">
                                {tTodos("collective.doneOfTotal", { done: todo.collective_done ?? 0, total: todo.collective_total ?? 0 })}
                                {todo.assigned_participant_name ? ` · ${todo.assigned_participant_name}` : ""}{/* i18n-ok: Trennzeichen */}
                              </span>
                            ) : <TodoAssigneeMenu
                              label={todo.assigned_participant_name ?? t("nobody")}
                              leading={
                                <>
                                  <TodoAssigneeAvatar name={todo.assigned_participant_name} />
                                  {isLaterAssignee(assigneeVisibility, todo.assigned_participant_id) ? <AssignmentLaterMark name={todo.assigned_participant_name} /> : null}
                                </>
                              }
                              participants={availableParticipants}
                              isOptionSelectable={(option) => isParticipantSelectable(availableParticipants.find((p) => p.id === option.id) ?? {})}
                              activeId={todo.assigned_participant_id}
                              onChange={(option) => {
                                setTodosByBlock((current) => ({
                                  ...current,
                                  [block.id]: (current[block.id] ?? []).map((item) =>
                                    item.id === todo.id
                                      ? { ...item, assigned_participant_id: option.id, assigned_participant_name: option.id ? option.display_name : null }
                                      : item
                                  ),
                                }));
                                void updateTodo(block.id, todo.id, { assigned_participant_id: option.id });
                              }}
                            />}
                            {isDone && todoDoneLabel(todo.completed_at, tTables) ? (
                              // Erledigt: «Erledigt 08.12.» statt der Fälligkeit (wieder öffnen über den Kreis)
                              <TodoDueChip tone={dueTone} label={todoDoneLabel(todo.completed_at, tTables) ?? ""} />
                            ) : (
                            <TodoMiniMenu
                              label={todoDueBadgeLabel(due, dueMenuLabel(todo), tTables)}
                              title={dueMenuLabel(todo)}
                              compact
                              align="end"
                              triggerClassName={todoDueTriggerClass(dueTone)}
                              leading={<TodoDueLeading tone={dueTone} />}
                            >
                              {(closeMenu) => (
                              <>
                              <div className="mini-menu-section">
                                <TodoMenuOption
                                  label={t("noEndDate")}
                                  active={!todo.due_date && !todo.due_event_id && !todo.due_marker}
                                  onClick={() => {
                                    void updateTodo(block.id, todo.id, { due_date: null, due_event_id: null, due_marker: null });
                                    closeMenu();
                                  }}
                                />
                                {TODO_DUE_PRESETS.map((preset) => (
                                  <TodoMenuOption key={preset} label={tTodos(preset)}
                                    active={todo.due_date === todoDuePresetDate(preset) && !todo.due_event_id && !todo.due_marker}
                                    onClick={() => {
                                      void updateTodo(block.id, todo.id, { due_date: todoDuePresetDate(preset), due_event_id: null, due_marker: null });
                                      closeMenu();
                                    }} />
                                ))}
                                <TodoMenuOption
                                  label={t("freeDate")}
                                  active={!!todo.due_date && !todo.due_event_id && !todo.due_marker}
                                  onClick={() => {
                                    const nextDate = todo.due_date ?? protocol.protocol_date;
                                    void updateTodo(block.id, todo.id, { due_date: nextDate, due_event_id: null, due_marker: null });
                                    closeMenu();
                                  }}
                                />
                                <TodoMenuOption
                                  label={t("nextSession")}
                                  active={todo.due_marker === "next_session"}
                                  onClick={() => {
                                    void updateTodo(block.id, todo.id, { due_date: null, due_event_id: null, due_marker: "next_session" });
                                    closeMenu();
                                  }}
                                />
                              </div>
                              {/* Freies Datum direkt im Menü (früher als Feld in der Zeile): Eingabe TT.MM.JJJJ oder Kalender */}
                              <div className="mini-menu-section">
                                <label className="field-stack todo-due-menu-date">
                                  <span className="field-label">{t("freeDate")}</span>
                                  <DateInput
                                    value={todo.due_date && !todo.due_event_id && !todo.due_marker ? todo.due_date : ""}
                                    onChange={(value) => {
                                      // Leeren beim Tippen speichert nichts; «Kein Enddatum» entfernt das Datum
                                      if (!value) return;
                                      void updateTodo(block.id, todo.id, { due_date: value, due_event_id: null, due_marker: null });
                                    }}
                                  />
                                </label>
                              </div>
                              {/* Immer mit Suche: smarte Datumsvorschläge auch ohne Termine */}
                              <div className="mini-menu-section">
                                  {todoDueEvents.length ? <div className="mini-menu-section-title">{t("eventsLabel")}</div> : null}
                                  <TodoMenuSearchList
                                    items={todoDueEvents}
                                    searchPlaceholder={tTodos("dueSearchPlaceholder")}
                                    onPickDate={(date) => {
                                      void updateTodo(block.id, todo.id, { due_date: date, due_event_id: null, due_marker: null });
                                      closeMenu();
                                    }}
                                    getKey={(event) => event.id}
                                    getLabel={(event) => event.title}
                                    getSubtle={(event) => formatDateRange(event.event_date, event.event_end_date)}
                                    isActive={(event) => todo.due_event_id === event.id}
                                    onPick={(event) => {
                                      void updateTodo(block.id, todo.id, {
                                        due_date: null,
                                        due_event_id: event.id,
                                        due_marker: null,
                                      });
                                      closeMenu();
                                    }}
                                  />
                              </div>
                              </>
                              )}
                            </TodoMiniMenu>
                            )}
                            {/* Freies Datum nur noch im Fälligkeitsmenü (User-Entscheid), die Zeile bleibt kompakt */}
                          </div>
                          )}
                          {todoEditable && todo.assigned_participant_id ? (
                            <AssignmentVisibilityWarning
                              compact
                              hideLater
                              people={[{ id: String(todo.assigned_participant_id), name: todo.assigned_participant_name ?? "" }]}
                              visibility={assigneeVisibility}
                              kind="todo"
                            />
                          ) : null}
                          {((todo.tags ?? []).length > 0 || todo.submission_assignment_id) && (
                            <div className="todo-tags-row">
                              {(todo.tags ?? []).map((tag) => (
                                <span key={tag} className="tag-chip tag-chip-sm">{tag}</span>
                              ))}
                              {todo.submission_assignment_id ? <Badge variant="info">{t("sessionPanel.collect.badge")}</Badge> : null}
                            </div>
                          )}
                          </div>
                          {/* Löschen ruhiger: Papierkorb-Symbol, sichtbar bei Hover und Tastatur-Fokus; ⋯-Menü bleibt */}
                          {todoEditable && (
                            <span className="todo-row-actions">
                              {collectTodoAsSubmission && canCollectAsSubmission(todo) && (
                                <ActionMenu
                                  ariaLabel={t("todoActions")}
                                  items={[{ label: tTodos("toSubmission.button"), onClick: () => void collectTodoAsSubmission(block.id, todo.id) }]}
                                />
                              )}
                              <TodoDeleteButton onDelete={() => void deleteTodo(block.id, todo.id)} />
                            </span>
                          )}
                        </article>
                      );
                    })}
                  </div>
                  {blockEditable && (
                    <TodoAddRow
                      value={newTodoTask[block.id] ?? ""}
                      onChange={(value) => setNewTodoTask((current) => ({ ...current, [block.id]: value }))}
                      onAdd={() => void addTodo(block.id)}
                      startOpen={blockTodos.length === 0}
                    >
                      <TagInput
                        value={newTodoTags[block.id] ?? ""}
                        onChange={(v) => setNewTodoTags((c) => ({ ...c, [block.id]: v }))}
                        suggestions={allBlockTags}
                        placeholder={t("tagsPlaceholder")}
                      />
                    </TodoAddRow>
                  )}
                  {blockEditable ? <AssignmentVisibilityBlockNote people={todoLaterPeople(blockTodos)} visibility={assigneeVisibility} /> : null}
                </div>
                );
              })()}

              {elementType === "bullet_list" && !isBlockActive && (() => {
                const bulletItems = ((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[]).filter((item) => item.trim());
                return bulletItems.length ? (
                  <ul className="protocol-bullets-static">
                    {bulletItems.map((item, index) => <li key={`${block.id}-bullet-${index}`}>{item}</li>)}
                  </ul>
                ) : (
                  <p className="muted protocol-static-empty">{t("bulletsEmptyStatic")}</p>
                );
              })()}

              {elementType === "bullet_list" && isBlockActive && (
                <div className="grid">
                  <div className="todo-list">
                    {((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[]).map((item, index) => (
                      <article className="todo-card todo-card-compact" key={`${block.id}-bullet-${index}`}>
                        <div className="todo-toggle todo-toggle-done">•</div>
                        <div className="todo-main todo-main-compact">
                          <textarea
                            className="todo-input"
                            rows={1}
                            value={item}
                            onInput={(event) => autoResizeTodoField(event.currentTarget)}
                            onChange={(event) => {
                              const nextItems = [...((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[])];
                              nextItems[index] = event.target.value;
                              setBlockConfigLocal(block.id, { ...blockConfig, bullet_items: nextItems });
                            }}
                            onBlur={() => {
                              if (bulletSkipBlurRef.current) { bulletSkipBlurRef.current = false; return; }
                              void saveBlockConfiguration(block.id, {
                                ...blockConfig,
                                bullet_items: ((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) ?? []) as string[],
                              });
                            }}
                            onKeyDown={(event) => {
                              if (event.key !== "Enter" || event.shiftKey) return;
                              event.preventDefault();
                              bulletSkipBlurRef.current = true;
                              const items = (Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[];
                              if (item === "") {
                                const nextItems = items.filter((_, i) => i !== index);
                                setBlockConfigLocal(block.id, { ...blockConfig, bullet_items: nextItems });
                                void saveBlockConfiguration(block.id, { ...blockConfig, bullet_items: nextItems });
                              } else {
                                const nextItems = [...items.slice(0, index + 1), "", ...items.slice(index + 1)];
                                setBlockConfigLocal(block.id, { ...blockConfig, bullet_items: nextItems });
                                const el = event.currentTarget;
                                window.setTimeout(() => {
                                  const container = el.closest(".todo-list");
                                  const textareas = container?.querySelectorAll<HTMLTextAreaElement>("textarea.todo-input");
                                  textareas?.[index + 1]?.focus();
                                }, 50);
                              }
                            }}
                          />
                        </div>
                        <button
                          type="button"
                          className="button-secondary button-danger todo-delete"
                          onClick={() => {
                            const nextItems = ((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[]).filter((_, itemIndex) => itemIndex !== index);
                            void saveBlockConfiguration(block.id, { ...blockConfig, bullet_items: nextItems });
                          }}
                        >
                          {t("delete")}
                        </button>
                      </article>
                    ))}
                  </div>
                  <div className="todo-create todo-create-inline">
                    <input
                      value=""
                      readOnly
                      placeholder={t("newBulletPlaceholder")}
                    />
                    <button
                      type="button"
                      onClick={() => {
                        const nextItems = [...((Array.isArray(blockConfig.bullet_items) ? blockConfig.bullet_items : []) as string[]), ""];
                        void saveBlockConfiguration(block.id, { ...blockConfig, bullet_items: nextItems });
                      }}
                    >
                      {t("newBulletPlus")}
                    </button>
                  </div>
                </div>
              )}

              {elementType === "form" && (
                (() => {
                  if (blockConfig.people_block === true && !blockConfig.linked_list_id) {
                    // «Personen anzeigen» (1.17, P4): nur aus der Momentaufnahme
                    return (
                      <PeopleBlockView
                        blockId={block.id}
                        snapshot={blockConfig.list_snapshot as PeopleSnapshot | undefined}
                        display={typeof blockConfig.people_display === "string" ? blockConfig.people_display : "table"}
                        canRefresh={!isReadOnly}
                        onRefresh={() => void refreshBlockListSnapshot(block.id)}
                        onUndo={() => void undoBlockListSnapshot(block.id)}
                      />
                    );
                  }
                  const linkedListId = blockConfig.linked_list_id ? String(blockConfig.linked_list_id) : null;
                  const frozenList = blockConfig.list_snapshot as WholeListSnapshot | undefined;
                  // Ohne meetings.edit sind keine Listen geladen: Leser sehen den eingefrorenen Stand
                  // aus dem Snapshot statt leerer Formularzeilen (A-4)
                  const linkedListDefinition = linkedListId
                    ? listDefinitionsById.get(linkedListId) ?? (frozenList?.columns ? frozenListDefinition(linkedListId, frozenList) : undefined)
                    : undefined;
                  if (linkedListId && !linkedListDefinition && !canReadLists) {
                    return <p className="muted" data-testid="list-hidden-no-permission">{t("listHiddenNoPermission")}</p>;
                  }
                  if (linkedListId && linkedListDefinition) {
                    // The list may have changed since this block's snapshot was taken (or
                    // there may be no snapshot yet on an old/abgeschlossen protocol) - the
                    // read-only preview and the directly-editable table below both render
                    // from the frozen snapshot when present, falling back to today's live
                    // lookup otherwise. The management modal further down intentionally
                    // keeps reading/writing the live list, since it's a "manage the list
                    // itself" tool, not part of the protocol's frozen record.
                    const wholeListSnapshot = blockConfig.list_snapshot as WholeListSnapshot | undefined;
                    // Spalten und Rollen aus dem Snapshot (eingefroren), damit eine noch nicht
                    // übernommene Spaltenänderung die Anzeige nicht vorzeitig umdeutet
                    const snapshotDefinition: StructuredListDefinition | null = wholeListSnapshot?.columns
                      ? {
                          ...linkedListDefinition,
                          columns: wholeListSnapshot.columns,
                          label_column_id: wholeListSnapshot.label_column_id,
                          responsible_column_id: wholeListSnapshot.responsible_column_id,
                        }
                      : null;
                    const snapshotEntries: StructuredListEntry[] | null = wholeListSnapshot
                      ? wholeListSnapshot.entries.map((entry) => ({
                          id: entry.id,
                          list_definition_id: linkedListId,
                          sort_index: entry.sort_index,
                          values: entry.values ?? {},
                          created_at: "",
                          updated_at: "",
                        }))
                      : null;
                    const displayDefinition = snapshotDefinition ?? linkedListDefinition;
                    const displayEntries = snapshotEntries ?? (listEntriesByDefinition[linkedListId] ?? []);
                    // Diffing already happened server-side at the last sync (see
                    // list_snapshot_service._merge_tracked_list_entries) - this just reads
                    // the '_tracked'/'_tracked_before' markers already embedded per entry.
                    const entryTrackedStatusById: Record<string, TrackedEntryInfo> | undefined = trackChangesActive && wholeListSnapshot
                      ? Object.fromEntries(
                          wholeListSnapshot.entries
                            .filter((entry) => !!entry._tracked)
                            .map((entry) => [entry.id, { status: entry._tracked!, before: entry._tracked_before }])
                        )
                      : undefined;
                    // Spalten-Keys aus der Block-Konfiguration; unbekannte ignoriert die Tabelle selbst
                    const linkedListGroupBy = typeof blockConfig.linked_list_group_by === "string" ? blockConfig.linked_list_group_by : "";
                    const linkedListSortBy = typeof blockConfig.linked_list_sort_by === "string" ? blockConfig.linked_list_sort_by : "";
                    const linkedListVisibleColumns = Array.isArray(blockConfig.linked_list_visible_columns) ? (blockConfig.linked_list_visible_columns as string[]) : null;
                    const linkedListSortDirection = blockConfig.linked_list_sort_direction === "desc" ? "desc" : "asc";
                    // Darstellung (Tabelle/Zuordnung) und «Offene hervorheben» kommen aus der Vorlage;
                    // Zuordnung nur mit Personen-Spalte der angezeigten Liste (lib/lists/list-display.ts)
                    const linkedListHighlight = Boolean(blockConfig.linked_list_highlight_empty);
                    const linkedListProtocolView = resolveListDisplay(blockConfig.linked_list_display, displayDefinition.columns) === "assignment"
                      ? { highlightEmpty: linkedListHighlight }
                      : undefined;
                    if (isPlanningMode) {
                      return (
                        <div className="grid">
                          <div className="editor-planning-toolbar">
                            <PlanningIconTrigger title={t("editListTitle")} onClick={() => { void refreshListEntries(linkedListId).then(() => setListEditModalBlockId(block.id)); }} />
                          </div>
                          <StructuredListTable
                            definition={displayDefinition}
                            entries={displayEntries}
                            availableParticipants={availableParticipants}
                            availableEvents={availableEvents}
                            editable={false}
                            emptyMessage={t("noListEntriesYet")}
                            groupByColumn={linkedListGroupBy}
                            visibleColumns={linkedListVisibleColumns}
                            sortByColumn={linkedListSortBy}
                            sortDirection={linkedListSortDirection}
                            protocolView={linkedListProtocolView}
                            highlightEmptyCells={!linkedListProtocolView && linkedListHighlight}
                            rowFilter={listRowFilter(blockConfig)}
                            showTotals={blockConfig.linked_list_show_totals === true}
                            entryTrackedStatusById={entryTrackedStatusById}
                            onAcceptTrackedEntry={(entryId) => void acceptTrackedListEntry(block.id, entryId)}
                            onCreateEntry={() => Promise.resolve(false)}
                            onUpdateEntry={() => Promise.resolve(false)}
                            onDeleteEntry={() => Promise.resolve()}
                          />
                          <StructuredListEditModal
                            open={listEditModalBlockId === block.id}
                            onClose={() => setListEditModalBlockId(null)}
                            definition={linkedListDefinition}
                            entries={listEntriesByDefinition[linkedListId] ?? []}
                            availableParticipants={availableParticipants}
                            availableEvents={availableEvents}
                            groupByColumn={linkedListGroupBy}
                            visibleColumns={linkedListVisibleColumns}
                            sortByColumn={linkedListSortBy}
                            sortDirection={linkedListSortDirection}
                            onChangeGroupBy={(value) => void saveBlockConfiguration(block.id, { ...blockConfig, linked_list_group_by: value || null })}
                            onChangeSortBy={(value) => void saveBlockConfiguration(block.id, { ...blockConfig, linked_list_sort_by: value || null, linked_list_sort_direction: value ? linkedListSortDirection : "asc" })}
                            onChangeSortDirection={(value) => void saveBlockConfiguration(block.id, { ...blockConfig, linked_list_sort_direction: value })}
                            onCreateEntry={(payload) => createListEntryFromBlock(block.id, linkedListId, payload)}
                            onUpdateEntry={(entryId, payload) => updateListEntryFromBlock(block.id, linkedListId, entryId, payload)}
                            onDeleteEntry={(entryId) => deleteListEntryFromBlock(block.id, linkedListId, entryId)}
                          />
                        </div>
                      );
                    }
                    return (
                      <div className="grid">
                        <StructuredListTable
                          definition={displayDefinition}
                          entries={displayEntries}
                          availableParticipants={availableParticipants}
                          availableEvents={availableEvents}
                          editable={blockEditable}
                          emptyMessage={t("noListEntriesYet")}
                          groupByColumn={linkedListGroupBy}
                          visibleColumns={linkedListVisibleColumns}
                          sortByColumn={linkedListSortBy}
                          sortDirection={linkedListSortDirection}
                          protocolView={linkedListProtocolView}
                            highlightEmptyCells={!linkedListProtocolView && linkedListHighlight}
                          showTotals={blockConfig.linked_list_show_totals === true}
                          entryTrackedStatusById={entryTrackedStatusById}
                          onAcceptTrackedEntry={(entryId) => void acceptTrackedListEntry(block.id, entryId)}
                          onCreateEntry={(payload) => createListEntryFromBlock(block.id, linkedListId, payload)}
                          onUpdateEntry={(entryId, payload) => updateListEntryFromBlock(block.id, linkedListId, entryId, payload)}
                          onDeleteEntry={(entryId) => deleteListEntryFromBlock(block.id, linkedListId, entryId)}
                        />
                      </div>
                    );
                  }
                  const linkedEventId = isAutoEventBlock || isEventLink ? blockEventPublicId(block) : undefined;
                  const linkedEvent = linkedEventId ? availableEvents.find((e) => e.id === linkedEventId) : undefined;
                  // Ausgeblendete Spezialfelder fehlen; ohne eigenes Label im Block gilt der
                  // Name aus den Mandant-Einstellungen (Alias), sonst der Standardname
                  const configuredEventFields = isAutoEventBlock || isEventLink
                    ? configuredSourceFields(
                        blockConfig.event_fields,
                        (field) => eventFieldConfig.label(field, tTemplates(`eventField.${field}`)),
                        eventFieldConfig.hidden
                      )
                    : [];
                  // «Pro Pendenz»: Felder der Pendenz zuoberst, nur lesend (bearbeitet wird die Pendenz)
                  const linkedTodo = blockConfig.repeat_source_type === "todo" ? block.linked_todo ?? null : null;
                  // Verknüpfter Termin: ändern nur mit dem Recht auf Termine und wenn im Block eingeschaltet
                  // (Schalter «Felder im Protokoll bearbeitbar» gilt auch im geplanten Protokoll)
                  const eventFieldsEditable = isEventLink
                    ? !isReadOnly && !blockLockHolder && block.is_editable_snapshot && canEditEvents
                    : blockEditable;
                  const configuredTodoFields = linkedTodo
                    ? configuredSourceFields(blockConfig.todo_fields, (field) => tTemplates(`todoField.${field}`))
                    : [];
                  const linkedTodoValue = (todo: LinkedTodo, field: string): string => {
                    if (field === "due_date") return todo.due_date ? formatDate(todo.due_date) : todo.due_marker ?? "";
                    if (field === "status") return todo.status_code ? tTemplates(`todoStatus.${todo.status_code}`) : "";
                    if (field === "origin") return todo.origin;
                    if (field === "task" || field === "description" || field === "participant") return todo[field] ?? "";
                    return "";
                  };
                  return (
                    <div className="grid">
                      {String(blockConfig.left_column_heading ?? "").trim() || String(blockConfig.value_column_heading ?? "").trim() ? (
                        <div className="form-block-row form-block-row-head">
                          <div className="field-label-inline">{String(blockConfig.left_column_heading ?? "").trim()}</div>
                          <div className="field-label-inline">{String(blockConfig.value_column_heading ?? "").trim()}</div>
                          <div />
                        </div>
                      ) : null}
                      {linkedTodo && configuredTodoFields.length > 0 && (
                        <div className="form-block-list">
                          {configuredTodoFields.map((tf) => {
                            const value = linkedTodoValue(linkedTodo, tf.field);
                            return (
                              <div className="form-block-row form-block-row-source" key={`${block.id}-tf-${tf.field}`}>
                                <div className="field-label-inline">
                                  {tf.label}
                                  <span className="event-series-linked" title={t("todoSource.linkedTitle")}>
                                    <ActionIcon name="link" /> {t("todoSource.linked")}
                                  </span>
                                </div>
                                <div className={value ? "form-block-source-value" : "form-block-source-value muted"}>{value || t("todoSource.empty")}</div>
                                <div />
                              </div>
                            );
                          })}
                        </div>
                      )}
                      {isEventLink && linkedEvent ? (
                        // «Termin verknüpfen» (Teil 2): Kalender-Hinweis (der Termin-Titel steht als Blocktitel);
                        // Felder schreiben über PATCH /events (normaler Schreibweg samt Verschiebung, Mitteilungen).
                        // Termin unsichtbar oder gelöscht: keine Felder (K6)
                        <p className="protocol-event-link-head muted">
                          {linkedEvent.tag ? t("editor.blocks.eventLink.calendarTag", { tag: linkedEvent.tag }) : t("editor.blocks.eventLink.calendar")}
                          <a href={`/events?event=${linkedEvent.id}`}>{t("editor.blocks.eventLink.openCalendar")}</a>
                        </p>
                      ) : null}
                      {linkedEvent && configuredEventFields.length > 0 && (
                        <div className="form-block-list">
                          {configuredEventFields.map((ef) => {
                            const draftKey = `${block.id}-${ef.field}`;
                            const isParticipantsField = ef.field.endsWith("_ids");
                            const isDateField = ef.field === "event_date" || ef.field === "event_end_date";
                            const isNumberField = ef.field === "participant_count";
                            const currentIds: string[] = isParticipantsField
                              ? ((linkedEvent as unknown as Record<string, unknown>)[ef.field] as string[] | undefined ?? [])
                              : [];
                            const participantSummary = isParticipantsField
                              ? currentIds.length === 0
                                ? t("chooseParticipant")
                                : participantNames
                                    .filter((p) => currentIds.includes(p.id))
                                    .map((p) => p.display_name)
                                    .join(", ") || t("participantPickerSelected", { count: currentIds.length })
                              : "";
                            return (
                              <div className="form-block-row form-block-row-linked" key={`${block.id}-ef-${ef.field}`}>
                                <div className="field-label-inline">
                                  {ef.label}
                                  <span className="event-series-linked" title={t("eventSeries.linkedTitle")}>
                                    <ActionIcon name="link" /> {t("eventSeries.linked")}
                                  </span>
                                </div>
                                {isParticipantsField ? (
                                  <button
                                    type="button"
                                    data-form-input
                                    className="button-ghost form-participant-picker-button"
                                    disabled={!eventFieldsEditable}
                                    onClick={() => {
                                      pickerTriggerRef.current = document.activeElement as HTMLElement;
                                      setMultiParticipantSearch("");
                                      setMultiParticipantPicker({
                                        kind: "event_field",
                                        blockId: block.id,
                                        rowId: ef.field,
                                        rowLabel: ef.label,
                                        selectedIds: currentIds,
                                        eventId: linkedEvent.id,
                                        eventFieldName: ef.field,
                                      });
                                    }}
                                  >
                                    {participantSummary}
                                  </button>
                                ) : EVENT_TIME_FIELDS.has(ef.field) ? (
                                  <TimeInput
                                    data-form-input
                                    disabled={!eventFieldsEditable}
                                    value={formatTimeValue((linkedEvent as unknown as Record<string, unknown>)[ef.field] as string | null)}
                                    onChange={(value) => void updateEventFromBlock(block.id, linkedEvent.id, { [ef.field]: value || null } as Partial<EventSummary>)}
                                  />
                                ) : EVENT_MARKDOWN_FIELDS.has(ef.field) ? (
                                  // Termintexte sind Markdown: formatiert bearbeiten, beim Verlassen speichern
                                  <div
                                    data-form-input
                                    onBlur={() => {
                                      const val = eventFieldDrafts[draftKey];
                                      if (val === undefined) return;
                                      setEventFieldDrafts((d) => { const next = { ...d }; delete next[draftKey]; return next; });
                                      void updateEventFromBlock(block.id, linkedEvent.id, { [ef.field]: val || null } as Partial<EventSummary>);
                                    }}
                                  >
                                    <RichTextEditor
                                      readOnly={!eventFieldsEditable}
                                      value={eventFieldDrafts[draftKey] ?? String((linkedEvent as unknown as Record<string, unknown>)[ef.field] ?? "")}
                                      onChange={(markdown) => setEventFieldDrafts((d) => ({ ...d, [draftKey]: markdown }))}
                                    />
                                  </div>
                                ) : (
                                  <input
                                    data-form-input
                                    type={isDateField ? "date" : isNumberField ? "number" : "text"}
                                    disabled={!eventFieldsEditable}
                                    value={eventFieldDrafts[draftKey] ?? String((linkedEvent as unknown as Record<string, unknown>)[ef.field] ?? "")}
                                    onChange={(e) => setEventFieldDrafts((d) => ({ ...d, [draftKey]: e.target.value }))}
                                    onBlur={(e) => {
                                      const val = e.target.value;
                                      setEventFieldDrafts((d) => { const next = { ...d }; delete next[draftKey]; return next; });
                                      void updateEventFromBlock(block.id, linkedEvent.id, {
                                        [ef.field]: isNumberField ? Number(val) : (val || null),
                                      } as Partial<EventSummary>);
                                    }}
                                    className="u-bg-transparent"
                                  />
                                )}
                                <div />
                              </div>
                            );
                          })}
                        </div>
                      )}
                      {isEventLink && linkedEvent ? (
                        <p className="field-help">{t(eventFieldsEditable ? "editor.blocks.eventLink.writesEvent" : "editor.blocks.eventLink.readOnly")}</p>
                      ) : null}
                      {(() => {
                        // Block-level (not per-row) stale check: this block's "Daten
                        // aktualisieren" refreshes every list_entry row it owns in one call
                        // (see list_snapshot_service.refresh_block_list_snapshot), so one
                        // shared banner for the whole block matches that granularity.
                        const listEntryRows = ((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>)
                          .filter((row) => String(row.value_type ?? row.row_type ?? "text") === "list_entry");
                        const rowsAreStale = !isReadOnly && listEntryRows.some((row) => {
                          const snapshot = row.list_snapshot as RowListSnapshot | undefined;
                          if (!snapshot) return false;
                          const liveDefinition = row.linked_list_id ? listDefinitionsById.get(String(row.linked_list_id)) : undefined;
                          return !!liveDefinition && liveDefinition.content_version > snapshot.synced_version;
                        });
                        const rowsHaveUndo = listEntryRows.some((row) => {
                          const snapshot = row.list_snapshot as RowListSnapshot | undefined;
                          return !!snapshot && "previous" in snapshot && !!snapshot.previous;
                        });
                        if (!rowsAreStale && !rowsHaveUndo) return null;
                        return (
                          <div className="list-snapshot-banner">
                            <ListSnapshotStatus
                              stale={rowsAreStale}
                              canUndo={rowsHaveUndo}
                              onRefresh={() => void refreshBlockListSnapshot(block.id)}
                              onUndo={() => void undoBlockListSnapshot(block.id)}
                            />
                          </div>
                        );
                      })()}
                      <div className="form-block-list" data-form-block-id={block.id}>
                        {((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>).map((row, index) => {
                          const rowType = String(row.value_type ?? row.row_type ?? "text");
                          if (rowType === "list_entry") {
                            const linkedListId = row.linked_list_id ? String(row.linked_list_id) : null;
                            const linkedListEntryId = row.linked_list_entry_id ? String(row.linked_list_entry_id) : null;
                            const rowSnapshot = row.list_snapshot as RowListSnapshot | undefined;
                            const liveListDefinition = linkedListId ? listDefinitionsById.get(linkedListId) : undefined;
                            // Aus der Vorlage stehen Liste und Eintrag mit interner ID; Einträge sind nach
                            // öffentlicher Listen-ID geladen und tragen die öffentliche ID
                            const publicEntryId = linkedListEntryId ? block.public_reference_ids?.list_entries?.[linkedListEntryId] ?? linkedListEntryId : null;
                            const liveListEntry = (liveListDefinition ? listEntriesByDefinition[liveListDefinition.id] ?? listEntriesByDefinition[linkedListId ?? ""] ?? [] : []).find((entry) => entry.id === publicEntryId);
                            const entryExists = rowSnapshot ? rowSnapshot.entry_exists : !!liveListDefinition && !!liveListEntry;
                            // «Gelöscht» nur, wenn der Eintrag wirklich fehlt - ohne Leserecht auf
                            // Listen und ohne eingefrorenen Stand ist er nur nicht sichtbar (A-4)
                            const unavailable = !canReadLists && !(rowSnapshot?.entry_exists && "columns" in rowSnapshot && rowSnapshot.columns);
                            if (unavailable && rowSnapshot?.entry_exists !== false) {
                              return (
                                <div className="form-block-row" key={`${block.id}-form-${index}`}>
                                  <div className="field-label-inline muted">{t("linkedListEntryHiddenNoPermission")}</div>
                                  <div />
                                </div>
                              );
                            }
                            if (!entryExists) {
                              return (
                                <div className="form-block-row" key={`${block.id}-form-${index}`}>
                                  <div className="field-label-inline muted">{t("linkedListEntryDeleted")}</div>
                                  <div />
                                </div>
                              );
                            }
                            // Column titles/types come from the snapshot (frozen at last
                            // sync) rather than the live definition, so a pending column
                            // structure change doesn't get misinterpreted before refresh -
                            // e.g. a column retyped from text to participant must keep being
                            // read as text here until "Daten aktualisieren" is clicked.
                            const listDefinition: StructuredListDefinition | undefined =
                              rowSnapshot && "columns" in rowSnapshot && rowSnapshot.columns
                                ? {
                                    ...(liveListDefinition as StructuredListDefinition),
                                    columns: rowSnapshot.columns,
                                    label_column_id: rowSnapshot.label_column_id,
                                    responsible_column_id: rowSnapshot.responsible_column_id,
                                  }
                                : liveListDefinition;
                            const listEntry: { values: ListValues } | undefined =
                              rowSnapshot && rowSnapshot.entry_exists
                                ? { values: rowSnapshot.values ?? {} }
                                : liveListEntry;
                            if (!listDefinition || !listEntry) {
                              return (
                                <div className="form-block-row" key={`${block.id}-form-${index}`}>
                                  <div className="field-label-inline muted">{t("linkedListEntryDeleted")}</div>
                                  <div />
                                </div>
                              );
                            }
                            // Feste Spalte (Beschriftung) und Wert-Spalte der Zeile: Spalten-Keys aus der
                            // Zeilen-Konfiguration, sonst Rolle «Bezeichnung» bzw. die erste andere Spalte
                            const rowColumns = [...listDefinition.columns].sort((left, right) => left.sort_index - right.sort_index);
                            const findColumn = (key: unknown) => rowColumns.find((column) => column.id === key);
                            const fixedColumn = findColumn(row.list_fixed_column) ?? findColumn(listDefinition.label_column_id) ?? rowColumns[0];
                            const variableColumn = (findColumn(row.list_value_column) && row.list_value_column !== fixedColumn?.id ? findColumn(row.list_value_column) : undefined)
                              ?? rowColumns.find((column) => column.id !== fixedColumn?.id) ?? fixedColumn;
                            const fixedValueType = fixedColumn?.value_type ?? "text";
                            const variableValueType = variableColumn?.value_type ?? "text";
                            const fixedRawValue = (fixedColumn ? listEntry.values?.[fixedColumn.id] ?? {} : {}) as Record<string, any>;
                            const variableRawValue = (variableColumn ? listEntry.values?.[variableColumn.id] ?? {} : {}) as Record<string, any>;
                            const variableColumnKey = variableColumn?.id ?? "";
                            const aliasOrFixedValue = String(row.label ?? "").trim() || formatListEntryColumnValue(fixedRawValue, fixedValueType);
                            const draftKey = `${block.id}-listentry-${row.id ?? index}`;
                            // A removed row is a phantom reconstructed from its last-known
                            // values (entry_exists stays true on purpose so it keeps
                            // rendering here instead of falling into the "wurde gelöscht"
                            // branch above) - always struck through, never editable.
                            if (trackChangesActive && rowSnapshot?._tracked === "removed") {
                              return (
                                <div className="form-block-row" key={`${block.id}-form-${index}`}>
                                  <div className="field-label-inline tracked-strike">{aliasOrFixedValue}</div>
                                  <div className="tracked-strike">
                                    {formatListEntryColumnValue(variableRawValue, variableValueType)}
                                    <TrackedChangeHideButton
                                      title={t("hideRemovedRow")}
                                      onAccept={() => void acceptTrackedRow(block.id, String(row.id ?? index))}
                                    />
                                  </div>
                                </div>
                              );
                            }
                            const trackedBeforeVariableValue =
                              trackChangesActive && rowSnapshot?._tracked === "changed" ? rowSnapshot._tracked_before?.values?.[variableColumnKey] : undefined;
                            const variableTrackedChanged =
                              !!trackedBeforeVariableValue && JSON.stringify(variableRawValue ?? {}) !== JSON.stringify(trackedBeforeVariableValue ?? {});
                            return (
                              <div className="form-block-row" key={`${block.id}-form-${index}`}>
                                <div className="field-label-inline">{aliasOrFixedValue}</div>
                                <div className={variableTrackedChanged ? "tracked-cell" : undefined}>
                                {variableTrackedChanged && (
                                  <div className="tracked-before-caption">
                                    <TrackedWordDiff
                                      before={formatListEntryColumnValue(trackedBeforeVariableValue as Record<string, any>, variableValueType)}
                                      after={formatListEntryColumnValue(variableRawValue, variableValueType)}
                                    />
                                  </div>
                                )}
                                {variableTrackedChanged && (
                                  <TrackedChangeHideButton onAccept={() => void acceptTrackedRow(block.id, String(row.id ?? index))} />
                                )}
                                {variableValueType === "participant" ? (
                                  <button
                                    type="button"
                                    data-form-input
                                    className="button-ghost form-participant-picker-button"
                                    disabled={!blockEditable}
                                    onKeyDown={handleFormInputKeyDown}
                                    onClick={(e) => {
                                      pickerTriggerRef.current = e.currentTarget;
                                      setMultiParticipantSearch("");
                                      setMultiParticipantPicker({
                                        kind: "list_entry",
                                        blockId: block.id,
                                        rowId: String(row.id ?? index),
                                        rowLabel: aliasOrFixedValue || t("valueFallback"),
                                        selectedIds: variableRawValue?.participant_id ? [String(variableRawValue.participant_id)] : [],
                                        singleSelect: true,
                                        listDefinitionId: linkedListId ?? undefined,
                                        listEntryId: linkedListEntryId ?? undefined,
                                        listColumnKey: variableColumnKey,
                                      });
                                    }}
                                  >
                                    {formatListEntryColumnValue(variableRawValue, "participant") || t("chooseParticipant")}
                                  </button>
                                ) : variableValueType === "participants" ? (
                                  <button
                                    type="button"
                                    data-form-input
                                    className="button-ghost form-participant-picker-button"
                                    disabled={!blockEditable}
                                    onKeyDown={handleFormInputKeyDown}
                                    onClick={() => {
                                      pickerTriggerRef.current = document.activeElement as HTMLElement;
                                      setMultiParticipantSearch("");
                                      setMultiParticipantPicker({
                                        kind: "list_entry",
                                        blockId: block.id,
                                        rowId: String(row.id ?? index),
                                        rowLabel: aliasOrFixedValue || t("valueFallback"),
                                        selectedIds: Array.isArray(variableRawValue?.participant_ids) ? variableRawValue.participant_ids.map(String) : [],
                                        listDefinitionId: linkedListId ?? undefined,
                                        listEntryId: linkedListEntryId ?? undefined,
                                        listColumnKey: variableColumnKey,
                                      });
                                    }}
                                  >
                                    {formatListEntryColumnValue(variableRawValue, "participants") || t("chooseParticipant")}
                                  </button>
                                ) : variableValueType === "event" ? (
                                  <SearchableSelect
                                    options={sortedAvailableEvents}
                                    getId={(eventRow) => eventRow.id}
                                    getLabel={(eventRow) => `${formatDateRange(eventRow.event_date, eventRow.event_end_date)} · ${eventRow.title}`}
                                    value={variableRawValue?.event_id ?? null}
                                    disabled={!blockEditable}
                                    onChange={(eventRow) => {
                                      if (!linkedListId || !linkedListEntryId) return;
                                      void updateListEntryFromBlock(block.id, linkedListId, linkedListEntryId, {
                                        values: { [variableColumnKey]: { event_id: eventRow ? eventRow.id : null } },
                                      });
                                    }}
                                    nullLabel={t("chooseEvent")}
                                    triggerProps={{ "data-form-input": true, onKeyDown: handleFormInputKeyDown }}
                                  />
                                ) : (
                                  <textarea
                                    rows={1}
                                    data-form-input
                                    className="todo-input"
                                    disabled={!blockEditable}
                                    value={listEntryDrafts[draftKey] ?? String(variableRawValue?.text_value ?? "")}
                                    onInput={(event) => autoResizeTodoField(event.currentTarget)}
                                    onKeyDown={handleFormInputKeyDown}
                                    onChange={(event) => setListEntryDrafts((current) => ({ ...current, [draftKey]: event.target.value }))}
                                    onBlur={(event) => {
                                      setListEntryDrafts((current) => {
                                        const next = { ...current };
                                        delete next[draftKey];
                                        return next;
                                      });
                                      if (!linkedListId || !linkedListEntryId) return;
                                      void updateListEntryFromBlock(block.id, linkedListId, linkedListEntryId, {
                                        values: { [variableColumnKey]: { text_value: event.target.value } },
                                      });
                                    }}
                                  />
                                )}
                                </div>
                              </div>
                            );
                          }
                          return (
                          <div className="form-block-row" key={`${block.id}-form-${index}`}>
                            <div className="field-label-inline">{row.label ?? `Feld ${index + 1}`}</div>
                            {rowType === "participant" ? (
                              <button
                                type="button"
                                data-form-input
                                className="button-ghost form-participant-picker-button"
                                onKeyDown={handleFormInputKeyDown}
                                onClick={(e) => {
                                  pickerTriggerRef.current = e.currentTarget;
                                  setMultiParticipantSearch("");
                                  setMultiParticipantPicker({
                                    kind: "form",
                                    blockId: block.id,
                                    rowId: String(row.id ?? index),
                                    rowLabel: String(row.label ?? `Feld ${index + 1}`),
                                    selectedIds: row.participant_id ? [String(row.participant_id)] : [],
                                    singleSelect: true,
                                  });
                                }}
                              >
                                {singleParticipantSummary(row.participant_id)}
                              </button>
                            ) : rowType === "participants" ? (
                              <button
                                type="button"
                                data-form-input
                                className="button-ghost form-participant-picker-button"
                                onKeyDown={handleFormInputKeyDown}
                                onClick={() => openMultiParticipantPicker(block.id, index, row)}
                              >
                                <span className="participant-summary-text" title={multiParticipantSummary(row)}>{multiParticipantSummary(row)}</span>
                              </button>
                            ) : rowType === "event" ? (
                              <SearchableSelect
                                options={sortedAvailableEvents}
                                getId={(eventRow) => eventRow.id}
                                getLabel={(eventRow) => `${formatDateRange(eventRow.event_date, eventRow.event_end_date)} · ${eventRow.title}`}
                                value={row.event_id ?? null}
                                onChange={(eventRow) => {
                                  const nextRows = [...((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>)];
                                  nextRows[index] = { ...nextRows[index], event_id: eventRow ? eventRow.id : null };
                                  void saveBlockConfiguration(block.id, { ...blockConfig, rows: nextRows });
                                }}
                                nullLabel={t("chooseEvent")}
                                triggerProps={{ "data-form-input": true, onKeyDown: handleFormInputKeyDown }}
                              />
                            ) : (
                              <textarea
                                rows={1}
                                data-form-input
                                className="todo-input"
                                value={row.text_value ?? ""}
                                onInput={(event) => autoResizeTodoField(event.currentTarget)}
                                onKeyDown={handleFormInputKeyDown}
                                onChange={(event) => {
                                  const nextRows = [...((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>)];
                                  nextRows[index] = { ...nextRows[index], text_value: event.target.value };
                                  setBlockConfigLocal(block.id, { ...blockConfig, rows: nextRows });
                                }}
                                onBlur={() => {
                                  const nextRows = [...((Array.isArray(blockConfig.rows) ? blockConfig.rows : []) as Array<Record<string, any>>)];
                                  void saveBlockConfiguration(block.id, { ...blockConfig, rows: nextRows });
                                }}
                              />
                            )}
                          </div>
                        );})}
                      </div>
                    </div>
                  );
                })()
              )}

              {elementType === "matrix" && (() => {
                const cols = orderMatrixColumns(block.id, blockConfig, matrixColumns(blockConfig)).filter((c) => !c?.hidden);
                const rows = matrixRows(blockConfig);
                const autoSource = matrixAutoSourceInfo(blockConfig);
                const sourceLabel =
                  autoSource.source === "list"
                    ? t("matrixBoard.sourceList", { name: listDefinitionsById.get(autoSource.listId ?? "")?.name ?? t("matrixBoard.sourceListFallback") })
                    : autoSource.source === "participants"
                      ? t("matrixBoard.sourceParticipants")
                      : autoSource.source === "events"
                        ? t("matrixBoard.sourceEvents")
                        : null;
                const columnName = (column: Record<string, any>, columnIndex: number) =>
                  String(column.title ?? "").trim() || t("matrixBoard.columnFallback", { index: columnIndex + 1 });
                const addColumn = () =>
                  saveMatrixColumns(block.id, blockConfig, [
                    ...matrixColumns(blockConfig),
                    {
                      id: nextMatrixColumnId(matrixColumns(blockConfig)),
                      title: "",
                      row_values: Object.fromEntries(
                        rows.map((row, rowIndex) => [String(row.id ?? rowIndex), matrixDefaultCellValue(row)])
                      ),
                    },
                  ]);
                const headerActions = matrixPlanningManageable ? (
                  <PlanningIconTrigger title={t("chooseColumns")} icon="☑" onClick={() => setMatrixPickerBlockId(block.id)} />
                ) : matrixInlineColumnManagement && blockConfig.auto_source?.type ? (
                  <button type="button" className="button-secondary button-ghost" onClick={() => generateMatrixColumns(block.id, blockConfig)}>
                    {t("generateAction")}
                  </button>
                ) : null;
                const listSyncColumns = blockEditable ? matrixListSync(block.id, blockConfig) : null;

                const renderCell = (row: Record<string, any>, rowId: string, column: Record<string, any>, columnId: string, cellEditable: boolean) => {  // i18n-ok: TS-Generic-Signatur, kein UI-Text
                  const value = matrixCellValue(column, row, rowId);
                  const embeddedBlock = matrixEmbeddedBlockForRow(row, value);
                  const rowLabel = String(row.label ?? t("matrixEditor.defaultRowLabel"));
                  if (embeddedBlock) {
                    return (
                      <MatrixEmbeddedBlockEditor
                        embeddedBlock={embeddedBlock}
                        protocol={protocol}
                        availableParticipants={availableParticipants}
                        availableEvents={availableEvents}
                        matrixColumn={column}
                        editable={cellEditable}
                        updateEmbeddedBlock={(updater, persist = false) =>
                          updateMatrixEmbeddedBlock(block.id, blockConfig, columnId, row, rowId, updater, persist)}
                        openMultiParticipantPicker={(embeddedRow) =>
                          openEmbeddedFormParticipantPicker(block.id, columnId, rowId, rowLabel, embeddedRow)}
                        createEvent={(forcedTag, draft) =>
                          createEventFromBlock(block.id, {
                            event_filter: { tags: splitTags(forcedTag) },
                            event_allow_end_date:
                              asObject(embeddedBlock.configuration_snapshot_json).event_allow_end_date === true,
                          }, draft)}
                        updateEvent={(eventId, patch) => updateEventFromBlock(block.id, eventId, patch)}
                        deleteEvent={(eventId) => deleteEventFromBlock(block.id, eventId)}
                        filterEvents={filteredEvents}
                        onEventContextMenu={(nativeEvent, eventRow) => onEventContextMenu(nativeEvent, eventRow, block.id)}
                        isPlanningMode={isPlanningMode}
                        knownEventTags={knownEventTags}
                        tagConfig={tagConfig}
                        onTagColorChange={updateTagColor}
                        onTagRename={renameTag}
                      />
                    );
                  }
                  const rowType = matrixRowType(row);
                  if (rowType === "events") {
                    const autoEvents = matrixEventsForRow(row, column);
                    if (!autoEvents.length) return <span className="matrix-board-dash">{t("noMatchingEvents")}</span>;
                    return (
                      <MatrixEventChips
                        events={autoEvents.map((eventRow) => {
                          const muted = [
                            rowConfigFlag(row, "event_show_location", false) ? eventRow.location : null,
                            rowConfigFlag(row, "event_show_description", true) ? eventRow.description : null,
                          ].filter(Boolean).join(" · ");
                          return {
                            id: eventRow.id,
                            date: rowConfigFlag(row, "event_show_date", true) ? formatDateRange(eventRow.event_date, eventRow.event_end_date) : null,
                            label: rowConfigFlag(row, "event_show_title", false) ? eventRow.title : "",
                            muted: muted || undefined,
                            past: !!protocol.protocol_date && (eventRow.event_end_date || eventRow.event_date) < protocol.protocol_date,
                          };
                        })}
                      />
                    );
                  }
                  if (rowType === "participant") {
                    const participantId = value.participant_id ? String(value.participant_id) : null;
                    const name = participantId ? participantNames.find((entry) => entry.id === participantId)?.display_name : null;
                    const open = () => {
                      pickerTriggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
                      setMultiParticipantSearch("");
                      setMultiParticipantPicker({
                        kind: "matrix",
                        blockId: block.id,
                        rowId,
                        rowLabel: String(row.label ?? t("participantFallback")),
                        selectedIds: participantId ? [participantId] : [],
                        columnId,
                        singleSelect: true,
                      });
                    };
                    if (!name) return <MatrixEmptyValue addLabel={cellEditable ? t("matrixBoard.addPerson") : undefined} onAdd={cellEditable ? open : undefined} />;
                    return <MatrixPeopleChips names={[name]} onEdit={cellEditable ? open : undefined} />;
                  }
                  if (rowType === "participants") {
                    const ids = Array.isArray(value.participant_ids) ? value.participant_ids.map(String) : [];
                    const names = participantNames.filter((entry) => ids.includes(entry.id)).map((entry) => entry.display_name);
                    const open = () => openMatrixParticipantPicker(block.id, columnId, { row_id: rowId, label: row.label, ...value });
                    if (!names.length) return <MatrixEmptyValue addLabel={cellEditable ? t("matrixBoard.addPerson") : undefined} onAdd={cellEditable ? open : undefined} />;
                    return <MatrixPeopleChips names={names} onEdit={cellEditable ? open : undefined} onAdd={cellEditable ? open : undefined} />;
                  }
                  if (rowType === "event") {
                    const eventRow = sortedAvailableEvents.find((entry) => entry.id === String(value.event_id ?? ""));
                    const picker = (close: () => void) => (
                      <SearchableSelect
                        options={sortedAvailableEvents}
                        getId={(ev) => ev.id}
                        getLabel={(ev) => `${formatDateRange(ev.event_date, ev.event_end_date)} · ${ev.title}`}
                        value={value.event_id ?? null}
                        onChange={(ev) => {
                          updateMatrixCell(block.id, blockConfig, columnId, rowId, { event_id: ev ? ev.id : null }, true);
                          close();
                        }}
                        nullLabel={t("chooseEventAlt")}
                      />
                    );
                    if (!eventRow) return cellEditable ? picker(() => undefined) : <MatrixEmptyValue />;
                    return (
                      <MatrixEventValue
                        title={eventRow.title}
                        date={formatDateRange(eventRow.event_date, eventRow.event_end_date)}
                        renderPicker={cellEditable ? picker : undefined}
                      />
                    );
                  }
                  const text = String(value.text_value ?? row.template_value ?? "");
                  if (!cellEditable) {
                    return text.trim() ? <div className="matrix-board-text">{text}</div> : <MatrixEmptyValue />;
                  }
                  return (
                    <textarea
                      rows={1}
                      className="matrix-board-textarea"
                      aria-label={rowLabel}
                      placeholder={t("matrixBoard.notePlaceholder")}
                      value={text}
                      onInput={(e) => autoResizeTodoField(e.currentTarget)}
                      onChange={(e) => updateMatrixCell(block.id, blockConfig, columnId, rowId, { text_value: e.target.value })}
                      onBlur={() => updateMatrixCell(block.id, blockConfig, columnId, rowId, {}, true)}
                    />
                  );
                };

                return (
                  <div className="matrix-board">
                    <MatrixBoardHeader source={sourceLabel} view={matrixView} onViewChange={changeMatrixView} actions={headerActions} />
                    {listSyncColumns ? (
                      <div className="list-snapshot-banner">
                        <ListSnapshotStatus stale onRefresh={() => saveMatrixColumns(block.id, blockConfig, listSyncColumns)} />
                      </div>
                    ) : null}
                    {!rows.length ? (
                      <div className="matrix-board-empty">{t("noRowsConfigured")}</div>
                    ) : !cols.length && !matrixInlineColumnManagement ? (
                      <div className="matrix-board-empty">
                        <span>{t("noElementsShown")}</span>
                        {matrixPlanningManageable ? (
                          <PlanningIconTrigger title={t("chooseColumns")} icon="☑" onClick={() => setMatrixPickerBlockId(block.id)} />
                        ) : null}
                      </div>
                    ) : matrixView === "table" ? (
                      <MatrixTableView
                        columns={cols.map((column, columnIndex) => ({
                          id: String(column.id ?? columnIndex),
                          name: columnName(column, columnIndex),
                          colorIndex: columnIndex,
                        }))}
                        rows={rows.map((row, rowIndex) => {
                          const rowId = String(row.id ?? rowIndex);
                          return {
                            id: rowId,
                            label: String(row.label ?? t("matrixEditor.defaultRowLabel")),
                            locked: !forceEditable && !matrixRowEditable(row),
                            cells: cols.map((column) => matrixCellText(row, rowId, column)),
                          };
                        })}
                      />
                    ) : (
                      <div className="matrix-board-cards">
                        {cols.map((column, columnIndex) => {
                          const columnId = String(column.id ?? columnIndex);
                          return (
                            <article key={columnId} className="matrix-board-card">
                              <header className="matrix-board-card-head">
                                <span className={`matrix-board-swatch ${matrixColumnColorClass(columnIndex)}`} aria-hidden="true" />
                                {matrixInlineColumnManagement ? (
                                  <>
                                    <input
                                      className="matrix-board-card-title-input"
                                      value={String(column.title ?? "")}
                                      aria-label={t("matrixBoard.columnNameLabel")}
                                      onChange={(e) => updateMatrixColumn(block.id, blockConfig, columnId,
                                        (cur) => ({ ...cur, title: e.target.value }))}
                                      onBlur={() => updateMatrixColumn(block.id, blockConfig, columnId, (cur) => cur, true)}
                                      placeholder={String(column.title_placeholder ?? t("matrixBoard.columnFallback", { index: columnIndex + 1 }))}
                                    />
                                    <button type="button" className="button-icon-soft button-icon-soft-sm button-icon-soft-danger" title={t("removeColumn")} aria-label={t("removeColumn")}
                                      onClick={() => saveMatrixColumns(block.id, blockConfig,
                                        matrixColumns(blockConfig).filter((entry) => String(entry.id ?? "") !== columnId))}>
                                      <ActionIcon name="delete" />
                                    </button>
                                  </>
                                ) : (
                                  <span className="matrix-board-card-title">{columnName(column, columnIndex)}</span>
                                )}
                                {column.list_removed ? (
                                  <Badge variant="warning">{t("matrixBoard.listRemoved")}</Badge>
                                ) : null}
                              </header>
                              <div className="matrix-board-card-rows">
                                {rows.map((row, rowIndex) => {
                                  const rowId = String(row.id ?? rowIndex);
                                  const cellFieldKey = `block-${block.id}-cell-${rowId}-${columnId}`;
                                  const cellLockHolder = collab.isLockedByOther(cellFieldKey);
                                  const rowLocked = !forceEditable && !matrixRowEditable(row);
                                  const cellEditable = blockEditable && !cellLockHolder && !rowLocked;
                                  return (
                                    <div
                                      key={rowId}
                                      className="matrix-board-row"
                                      data-cell-lock-key={cellFieldKey}
                                      onFocusCapture={() => collab.lockField(cellFieldKey)}
                                      onBlurCapture={(event) => {
                                        if (!event.currentTarget.contains(event.relatedTarget as Node)) {
                                          collab.unlockField(cellFieldKey);
                                        }
                                      }}
                                    >
                                      <MatrixRowLabel
                                        label={String(row.label ?? t("matrixEditor.defaultRowLabel"))}
                                        locked={rowLocked}
                                        extra={
                                          <>
                                            {(matrixCircleBindings[block.id]?.[rowId] ?? []).length > 0 ? (
                                              <span title={t("matrixBoard.circleRowHint")} data-testid="matrix-circle-row">
                                                <Badge variant="info">
                                                  {t("matrixBoard.circleRow", { names: (matrixCircleBindings[block.id]?.[rowId] ?? []).flatMap((item) => item.circles).join(", ") })}
                                                </Badge>
                                              </span>
                                            ) : null}
                                            {cellLockHolder ? <LockBadge holder={cellLockHolder} onTakeover={isReadOnly ? undefined : () => takeOverCell(cellFieldKey)} /> : null}
                                          </>
                                        }
                                      />
                                      <div className="matrix-board-row-value">
                                        {renderCell(row, rowId, column, columnId, cellEditable)}
                                      </div>
                                    </div>
                                  );
                                })}
                              </div>
                            </article>
                          );
                        })}
                        {matrixInlineColumnManagement ? <MatrixAddColumnCard onClick={addColumn} /> : null}
                      </div>
                    )}
                    {matrixPlanningManageable && (
                      <CheckboxCandidateModal
                        open={matrixPickerBlockId === block.id}
                        onClose={() => setMatrixPickerBlockId(null)}
                        title={t("chooseColumns")}
                        description={t("matrixColumnsToggleDescription")}
                        items={matrixCandidateItems(block.id, blockConfig)}
                        onToggle={(item, nextChecked) => toggleMatrixColumn(block.id, blockConfig, item.id, nextChecked)}
                      />
                    )}
                  </div>
                );
              })()}

              {elementType === "event_list" && (
                <div className="grid event-list-grid">
                  {isPlanningMode && (
                    <div className="editor-planning-toolbar">
                      <PlanningIconTrigger
                        title={t("openEventOverview")}
                        icon="🗓"
                        onClick={() => setEventOverviewBlockId(block.id)}
                      />
                    </div>
                  )}
                  {editableEventRows.length ? (
                    <EventListToolbar
                      timeline={blockEventTimeline}
                      upcomingOnly={eventShowUpcomingOnly}
                      onChangeUpcomingOnly={(value) => setEventUpcomingOnly((current) => ({ ...current, [block.id]: value }))}
                    />
                  ) : null}
                  {/* Kopfzeile immer fixiert: der Rahmen ist immer der Scroll-Container */}
                  <div className="event-table-wrap event-table-wrap-scrollable protocol-event-wrap">
                    <table className={`data-table event-table event-table-compact${eventDisplayMode ? " protocol-event-table" : ""}`}>
                      <thead>
                        <tr>
                          {editableEventColumns?.showDate ? <th className={eventDisplayMode ? "protocol-event-date-col" : undefined}>{t("dateAbbr")}</th> : null}
                          {editableEventColumns?.showTag && !eventTagInTitle ? <th>{t("tagLabel")}</th> : null}
                          {editableEventColumns?.showTitle ? <th>{t("titleLabel")}</th> : null}
                          {editableEventColumns?.showDescription ? <th>{t("descriptionLabel")}</th> : null}
                          {editableEventColumns?.showLocation ? <th>{t("locationLabel")}</th> : null}
                          {editableEventColumns?.showOrganizers ? <th>{t("organizersLabel")}</th> : null}
                          {editableEventColumns?.showParticipantCount ? <th className="event-column-count">TN</th> : null}
                          {editableEventColumns?.showCancelled ? <th>{t("cancelledLabel")}</th> : null}
                          {eventListInlineEditable ? (
                            <th className="event-column-actions" aria-label={t("actionsLabel")}>
                              <button
                                type="button"
                                className="button-ghost button-icon"
                                title={t("addEventRow")}
                                aria-label={t("addEventRow")}
                                disabled={showNewEventRow || creatingNewEventRow}
                                onClick={() => {
                                  setOpenNewEventRows((current) => ({ ...current, [block.id]: true }));
                                  setNewEventDrafts((current) => ({
                                    ...current,
                                    [block.id]: current[block.id] ?? newEventRowDraft(blockConfig),
                                  }));
                                }}
                              >
                                +
                              </button>
                            </th>
                          ) : null}
                        </tr>
                      </thead>
                      <tbody>
                        {eventListInlineEditable && showNewEventRow && newEventDraft ? (
                          <tr className="event-row-new">
                            {editableEventColumns?.showDate ? (
                              <td>
                                <div className={`event-date-fields${allowEventEndDate ? " event-date-fields-range" : ""}`}>
                                  <DateInput
                                    className="event-field-date"
                                    value={newEventDraft.event_date}
                                    disabled={creatingNewEventRow}
                                    onChange={(value) => patchNewEventDraft(block.id, blockConfig, { event_date: value })}
                                  />
                                  {allowEventEndDate ? (
                                    <DateInput
                                      className="event-field-date"
                                      value={newEventDraft.event_end_date}
                                      disabled={creatingNewEventRow}
                                      onChange={(value) => patchNewEventDraft(block.id, blockConfig, { event_end_date: value })}
                                    />
                                  ) : null}
                                </div>
                              </td>
                            ) : null}
                            {editableEventColumns?.showTag ? (
                              <td>
                                <TagInput
                                  value={forcedEventTag || newEventDraft.tag}
                                  onChange={(v) => patchNewEventDraft(block.id, blockConfig, { tag: v })}
                                  suggestions={knownEventTags}
                                  placeholder={t("tagLabel")}
                                  multi={false}
                                  readOnly={Boolean(forcedEventTag) || creatingNewEventRow}
                                  tagConfig={tagConfig}
                                  onTagColorChange={updateTagColor}
                                  onTagRename={renameTag}
                                />
                              </td>
                            ) : null}
                            {editableEventColumns?.showTitle ? (
                              <td>
                                <input
                                  className="event-field-title"
                                  value={newEventDraft.title}
                                  disabled={creatingNewEventRow}
                                  onChange={(event) => patchNewEventDraft(block.id, blockConfig, { title: event.target.value })}
                                  placeholder={t("titleLabel")}
                                />
                              </td>
                            ) : null}
                            {editableEventColumns?.showDescription ? (
                              <td>
                                <input
                                  className="event-field-description"
                                  value={newEventDraft.description}
                                  disabled={creatingNewEventRow}
                                  onChange={(event) => patchNewEventDraft(block.id, blockConfig, { description: event.target.value })}
                                  placeholder={t("descriptionLabel")}
                                />
                              </td>
                            ) : null}
                            {editableEventColumns?.showLocation ? <td /> : null}
                            {editableEventColumns?.showOrganizers ? <td /> : null}
                            {editableEventColumns?.showParticipantCount ? (
                              <td className="event-column-count">
                                <input
                                  type="number"
                                  className="event-field-count"
                                  min="0"
                                  value={newEventDraft.participant_count}
                                  disabled={creatingNewEventRow}
                                  onChange={(event) => patchNewEventDraft(block.id, blockConfig, { participant_count: event.target.value })}
                                  onFocus={(e) => e.target.select()}
                                  placeholder={t("participantCountAbbr")}
                                />
                              </td>
                            ) : null}
                            {editableEventColumns?.showCancelled ? <td /> : null}
                            {eventListInlineEditable ? (
                              <td>
                                <div className="event-row-actions">
                                  <button
                                    type="button"
                                    className="button-ghost button-icon button-icon-danger"
                                    title={t("discardNewEventRow")}
                                    aria-label={t("discardNewEventRow")}
                                    disabled={creatingNewEventRow}
                                    onClick={() => resetNewEventRow(block.id)}
                                  >
                                    x
                                  </button>
                                </div>
                              </td>
                            ) : null}
                          </tr>
                        ) : null}
                        {displayedEventRows.length ? (
                          displayedEventRows.map((eventRow, rowIndex) => {
                            const isPast = displayedEventTimeline.past[rowIndex];
                            const editableEventRow = eventDraftValue(eventRow);
                            const showCancelledStyle = editableEventColumns?.showCancelled && eventRow.is_cancelled;
                            return (
                              <Fragment key={eventRow.id}>
                              {rowIndex === displayedEventTimeline.boundaryIndex ? (
                                <EventSessionSeparator
                                  colSpan={eventColumnCount}
                                  protocolDate={protocol.protocol_date}
                                  startsUpcoming={displayedEventTimeline.boundaryStartsUpcoming}
                                />
                              ) : null}
                              <tr
                                className={`${isPast && blockConfig.event_gray_past !== false ? "event-row-past" : ""}${showCancelledStyle ? " event-row-cancelled" : ""}`}
                                style={eventRowTintStyle(eventRow.tag, tagConfig, blockConfig.event_show_tag_colors === true)}
                                data-upcoming={rowIndex === firstUpcomingIndex ? "true" : undefined}
                                onContextMenu={(nativeEvent) => onEventContextMenu(nativeEvent, eventRow, block.id)}
                              >
                                {editableEventColumns?.showDate ? (
                                  <td>
                                    {eventListInlineEditable ? (
                                      <div className={`event-date-fields${allowEventEndDate ? " event-date-fields-range" : ""}`}>
                                        <DateInput
                                          className="event-field-date"
                                          value={editableEventRow.event_date}
                                          onChange={(value) =>
                                            queueEventRowSave(block.id, eventRow, { event_date: value }, {
                                              forcedTag: forcedEventTag,
                                              allowEndDate: allowEventEndDate,
                                            })
                                          }
                                        />
                                        {allowEventEndDate ? (
                                          <DateInput
                                            className="event-field-date"
                                            value={editableEventRow.event_end_date ?? ""}
                                            onChange={(value) =>
                                              queueEventRowSave(block.id, eventRow, { event_end_date: value || null }, {
                                                forcedTag: forcedEventTag,
                                                allowEndDate: allowEventEndDate,
                                              })
                                            }
                                          />
                                        ) : null}
                                      </div>
                                    ) : (
                                      <EventDateTile
                                        date={eventRow.event_date}
                                        endDate={eventRow.event_end_date}
                                        color={eventTagColor(eventRow.tag, tagConfig)}
                                      />
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showTag && !eventTagInTitle ? (
                                  <td>
                                    {eventListInlineEditable ? (
                                      <TagInput
                                        value={editableEventRow.tag ?? forcedEventTag ?? ""}
                                        onChange={(v) =>
                                          queueEventRowSave(block.id, eventRow, { tag: v || null }, {
                                            forcedTag: forcedEventTag,
                                            allowEndDate: allowEventEndDate,
                                          })
                                        }
                                        suggestions={knownEventTags}
                                        placeholder={t("tagLabel")}
                                        multi={false}
                                        readOnly={Boolean(forcedEventTag)}
                                        tagConfig={tagConfig}
                                        onTagColorChange={updateTagColor}
                                        onTagRename={renameTag}
                                      />
                                    ) : eventRow.tag && tagConfig[eventRow.tag]?.color ? ( // Tags immer in ihrer Farbe
                                      <span
                                        className="tag-color-badge"
                                        style={{
                                          backgroundColor: `${tagConfig[eventRow.tag].color}22`,
                                          color: tagConfig[eventRow.tag].color,
                                          borderColor: `${tagConfig[eventRow.tag].color}55`,
                                        }}
                                      >
                                        {eventRow.tag}
                                      </span>
                                    ) : (
                                      eventRow.tag || "—"
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showTitle ? (
                                  <td>
                                    {eventListInlineEditable ? (
                                      <input
                                        className="event-field-title"
                                        value={editableEventRow.title}
                                        onChange={(event) =>
                                          queueEventRowSave(block.id, eventRow, { title: event.target.value }, {
                                            forcedTag: forcedEventTag,
                                            allowEndDate: allowEventEndDate,
                                          })
                                        }
                                      />
                                    ) : eventDisplayMode ? (
                                      <div className="protocol-event-title-cell">
                                        <span className="protocol-event-title">{eventRow.title}</span>
                                        {eventTagInTitle ? <EventTagLine tag={eventRow.tag} tagConfig={tagConfig} /> : null}
                                      </div>
                                    ) : (
                                      eventRow.title
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showDescription ? (
                                  <td>
                                    {eventListInlineEditable ? (
                                      <input
                                        className="event-field-description"
                                        value={editableEventRow.description ?? ""}
                                        onChange={(event) =>
                                          queueEventRowSave(block.id, eventRow, { description: event.target.value || null }, {
                                            forcedTag: forcedEventTag,
                                            allowEndDate: allowEventEndDate,
                                          })
                                        }
                                      />
                                    ) : (
                                      eventRow.description || "—"
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showLocation ? (
                                  <td>
                                    {eventListInlineEditable ? (
                                      <input
                                        className="event-field-description"
                                        value={editableEventRow.location ?? ""}
                                        onChange={(event) =>
                                          queueEventRowSave(block.id, eventRow, { location: event.target.value || null }, {
                                            forcedTag: forcedEventTag,
                                            allowEndDate: allowEventEndDate,
                                          })
                                        }
                                      />
                                    ) : (
                                      <EventLocation location={eventRow.location} />
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showOrganizers ? (
                                  <td>
                                    {(eventRow.organizer_ids ?? [])
                                      .map((id) => participantNames.find((participant) => participant.id === id)?.display_name)
                                      .filter(Boolean)
                                      .join(", ") || "—"}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showParticipantCount ? (
                                  <td className="event-column-count">
                                    {eventListInlineEditable ? (
                                      <input
                                        type="number"
                                        className="event-field-count"
                                        min="0"
                                        value={editableEventRow.participant_count ?? 0}
                                        onChange={(event) =>
                                          queueEventRowSave(block.id, eventRow, {
                                            participant_count: Math.max(0, Number(event.target.value || "0")),
                                          }, {
                                            forcedTag: forcedEventTag,
                                            allowEndDate: allowEventEndDate,
                                          })
                                        }
                                        onFocus={(e) => e.target.select()}
                                      />
                                    ) : (
                                      eventRow.participant_count ?? 0
                                    )}
                                  </td>
                                ) : null}
                                {editableEventColumns?.showCancelled ? (
                                  <td>
                                    {eventRow.is_cancelled ? <Badge variant="danger">{t("cancelledLabel")}</Badge> : <span className="muted">–</span>}
                                  </td>
                                ) : null}
                                {eventListInlineEditable ? (
                                  <td>
                                    <div className="event-row-actions">
                                      <button
                                        type="button"
                                        className="button-ghost button-icon button-icon-danger"
                                        title={t("deleteEvent")}
                                        aria-label={t("deleteEvent")}
                                        onClick={async () => {
                                          const ok = await confirm({
                                            message: t("deleteEventConfirmNamed", { title: eventRow.title }),
                                            tone: "danger",
                                            confirmLabel: t("delete")
                                          });
                                          if (!ok) return;
                                          await deleteEventFromBlock(block.id, eventRow.id);
                                        }}
                                      >
                                        x
                                      </button>
                                    </div>
                                  </td>
                                ) : null}
                              </tr>
                              </Fragment>
                            );
                          })
                        ) : !showNewEventRow ? (
                          <tr>
                            <td colSpan={eventColumnCount}>
                              <span className="muted">{t("noMatchingEventsPeriod")}</span>
                            </td>
                          </tr>
                        ) : null}
                      </tbody>
                    </table>
                  </div>
                  {isPlanningMode && (
                    <EventOverviewModal
                      open={eventOverviewBlockId === block.id}
                      onClose={() => setEventOverviewBlockId(null)}
                      protocolId={protocol.id}
                      forcedTag={forcedEventTag}
                      allowEndDate={allowEventEndDate}
                      protocolDate={protocol.protocol_date ?? null}
                      visibleEvents={editableEventRows}
                      availableParticipants={availableParticipants}
                      knownEventTags={knownEventTags}
                      tagConfig={tagConfig}
                      onTagColorChange={updateTagColor}
                      onTagRename={renameTag}
                      onCreateEvent={(draft) => createEventFromBlock(block.id, blockConfig, draft)}
                      onUpdateEvent={(eventId, patch) => updateEventFromBlock(block.id, eventId, patch)}
                      onDeleteEvent={(eventId) => deleteEventFromBlock(block.id, eventId)}
                    />
                  )}
                </div>
              )}

              {elementType === "attendance" && (() => {
                const attendanceEntries = Array.isArray(blockConfig.attendance_entries) ? (blockConfig.attendance_entries as Array<Record<string, any>>) : [];
                const eligibleAttendanceParticipants = protocolAttendanceParticipants(availableParticipants, attendanceEntries, protocol);
                const fineConfig = attendanceFineConfig(blockConfig);
                const hasFineConfig = fineConfig.enabled;

                function handleAttendanceChange(participant: ParticipantSummary, newStatus: string) {
                  return runAttendanceChangeSerialized(`${block.id}:${participant.id}`, () => applyAttendanceChange(participant, newStatus));
                }

                async function applyAttendanceChange(participant: ParticipantSummary, newStatus: string) {
                  const previousEntry = attendanceEntries.find((entry) => String(entry.participant_id) === participant.id);
                  const previousStatus = previousEntry ? String(previousEntry.status) : null;
                  // Explicit lock/unlock around the save, rather than relying only on this
                  // section's onFocusCapture/onBlurCapture (bug found 2026-09-27): clicking a
                  // <button> doesn't reliably move DOM focus in every browser (notably Safari,
                  // desktop and iOS, without "Full Keyboard Access"), so onFocusCapture often
                  // never fired for these attendance buttons - the field lock was never
                  // acquired, and the backend then silently rejected the field_update
                  // broadcast (see collaboration_ws.py's "lock_not_held" check), leaving every
                  // other viewer's attendance list stale until they reloaded. Sent over the
                  // same WS connection right before the save, so by the time sendFieldUpdate
                  // follows (inside saveAttendanceStatus), the server has already processed
                  // this lock_request - messages on one connection are handled in order.
                  collab.lockField(blockFieldKey);
                  try {
                    await saveAttendanceStatus(block.id, participant.id, participant.display_name, newStatus);

                    await syncAttendanceFine({
                      canManage: canManageFines,
                      protocolId: protocol.id,
                      participant,
                      status: newStatus,
                      config: fineConfig,
                      fines: () => protocolFinesRef.current,
                      onRemoved: (fineId) => {
                        protocolFinesRef.current = protocolFinesRef.current.filter((f) => f.id !== fineId);
                        setProtocolFines((prev) => prev.filter((f) => f.id !== fineId));
                      },
                      onCreated: (created) => {
                        const withoutPending = (list: AttendanceFine[]) => list.filter((f) => !(f.participant_id === participant.id && f.status === "pending"));
                        protocolFinesRef.current = [...withoutPending(protocolFinesRef.current), created];
                        setProtocolFines((prev) => [...withoutPending(prev), created]);
                      },
                    });

                    bumpStatsCharts();
                  } catch (error) {
                    // The sequence can fail partway through (attendance saved but fine update
                    // failed, or vice versa) - roll the attendance status back to what it was
                    // before this change so the UI doesn't show a state that never fully applied.
                    // Only possible when there was a previous status to restore; if this was the
                    // participant's first entry in this block, saveAttendanceStatus has already
                    // reverted its own failed save and there is nothing further to undo here.
                    if (previousStatus !== null) {
                      await saveAttendanceStatus(block.id, participant.id, participant.display_name, previousStatus).catch(() => {});
                    }
                    showToast(
                      error instanceof Error
                        ? t("attendanceSyncFailed", { message: error.message })
                        : t("attendanceSyncFailedGeneric"),
                      "error"
                    );
                  } finally {
                    collab.unlockField(blockFieldKey);
                  }
                }

                const statusById = new Map(
                  attendanceEntries
                    .filter((entry) => entry.participant_id != null && entry.status)
                    .map((entry) => [String(entry.participant_id), String(entry.status)])
                );
                // Vermerk aus der Rückmeldung (1.16): abgemeldet am … bzw. verspätet abgemeldet
                const rsvpNoteById = new Map<string, string>();
                for (const entry of attendanceEntries) {
                  if (entry.participant_id == null || entry.rsvp !== "declined") continue;
                  rsvpNoteById.set(
                    String(entry.participant_id),
                    entry.rsvp_late
                      ? tBoard("rsvpDeclinedLate")
                      : tBoard("rsvpDeclinedOn", { date: entry.rsvp_at ? formatShortDate(String(entry.rsvp_at).slice(0, 10)) : "" }),
                  );
                }
                const fineAmountById = new Map<string, number>();
                if (hasFineConfig) {
                  for (const fine of protocolFines) {
                    if (fine.status === "pending" && fine.participant_id) fineAmountById.set(fine.participant_id, fine.amount);
                  }
                }
                return (
                  <AttendanceBoard
                    participants={eligibleAttendanceParticipants}
                    statusById={statusById}
                    editable={blockEditable}
                    fineAmountById={fineAmountById}
                    fineCurrency={availableAccounts[0]?.currency_label ?? ""}
                    noteById={rsvpNoteById}
                    onChange={(participant, status) => (blockEditable ? handleAttendanceChange(participant, status) : undefined)}
                    onMarkOpenPresent={async (open) => {
                      if (!blockEditable) return;
                      for (const participant of open) await handleAttendanceChange(participant, "present");
                      showToast(tBoard("markedOpenPresent", { count: open.length }), "success");
                    }}
                  />
                );
              })()}

              {elementType === "entry_exit" && (() => {
                const entries = Array.isArray(blockConfig.entries) ? (blockConfig.entries as Array<Record<string, any>>) : [];
                const joins = entries.filter((entry) => entry.type === "join");
                const leaves = entries.filter((entry) => entry.type === "leave");

                function toggleHidden(entry: Record<string, any>) {
                  if (!blockEditable) return;
                  const nextEntries = entries.map((candidate) => (candidate === entry ? { ...candidate, hidden: !candidate.hidden } : candidate));
                  void saveBlockConfiguration(block.id, { ...blockConfig, entries: nextEntries });
                }

                function renderGroup(label: string, group: Array<Record<string, any>>) {
                  if (group.length === 0) return null;
                  return (
                    <div className="entry-exit-group">
                      <div className="entry-exit-group-title">{label}</div>
                      <div className="attendance-list">
                        {group.map((entry, index) => (
                          <div
                            className={`attendance-row entry-exit-row${entry.hidden ? " entry-exit-row-hidden" : ""}`}
                            key={`${block.id}-${entry.participant_id}-${entry.type}-${index}`}
                          >
                            <span className="attendance-name">
                              {entry.participant_name}
                              <span className="entry-exit-date"> · {formatDate(entry.date)}</span>
                            </span>
                            {blockEditable && (
                              <button type="button" className="entry-exit-toggle" onClick={() => toggleHidden(entry)}>
                                {entry.hidden ? t("showAction") : t("hideAction")}
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                }

                return (
                  <div className="entry-exit-block">
                    {renderGroup(t("joinsLabel"), joins)}
                    {renderGroup(t("leavesLabel"), leaves)}
                    {joins.length === 0 && leaves.length === 0 && (
                      <p className="muted">{t("noEntryExitSinceLastUse")}</p>
                    )}
                  </div>
                );
              })()}

              {elementType === "session_notes" && (() => {
                // Nur der freie Notiztext aus dem Sitzungspanel - die Sitzungs-Todos bleiben aussen vor.
                // Bearbeitet wird im Sitzungspanel, hier ist der Block reine Anzeige.
                const notes = (sessionNotes ?? protocol.session_notes ?? "").trim();
                return notes ? (
                  <div className="session-notes-block">{notes}</div>
                ) : (
                  <p className="muted">{t("noSessionNotes")}</p>
                );
              })()}

              {elementType === "session_date" && (
                <div className="session-date-block">
                  <div className="session-date-main">
                    <span className="session-date-label">{t("dateLabel")}</span>
                    <DateInput
                      value={String(blockConfig.selected_date ?? "")}
                      readOnly={!blockEditable}
                      onChange={(value) => { if (blockEditable) patchBlockConfigValue(block.id, "selected_date", value || null, blockConfig); }}
                      onPickerClick={() => setSessionDatePicker({ blockId: block.id, todayIso: localIsoDate() })}
                    />
                  </div>
                  <label className="session-date-main session-date-time">
                    <span className="session-date-label">{t("timeLabel")}</span>
                    <TimeInput
                      value={String(blockConfig.selected_time ?? "")}
                      readOnly={!blockEditable}
                      onChange={(value) => { if (blockEditable) patchBlockConfigValue(block.id, "selected_time", value || null, blockConfig); }}
                    />
                  </label>
                  {sessionDatePicker?.blockId === block.id && (() => {
                    // Tag-Filter aus der Elementvorlage (gemeinsamer Terminfilter, nur Tags).
                    const sessionFilter = { ...blockEventFilter(blockConfig, "all"), range: { mode: "all" as const, start_days: 0, end_days: 0 }, cycle: null };
                    const calendarEvents = applyEventFilter(availableEvents, sessionFilter);
                    return (
                      <EventCalendarModal
                        open
                        onClose={() => setSessionDatePicker(null)}
                        events={calendarEvents}
                        todayIso={sessionDatePicker.todayIso}
                        tagColor={(tag) => tagConfig[tag]?.color ?? fallbackTagColor(tag)}
                        pick={{
                          value: blockConfig.selected_date ? String(blockConfig.selected_date) : null,
                          title: t("sessionDatePickerTitle"),
                          hint: t("sessionDatePickerHint"),
                          onPick: (iso) => patchBlockConfigValue(block.id, "selected_date", iso, blockConfig),
                        }}
                      />
                    );
                  })()}
                  {availableTemplates.filter((t) => t.status !== "archived").length > 1 && (() => {
                    const activeFollowupId = blockConfig.followup_template_id
                      ? String(blockConfig.followup_template_id)
                      : null;
                    const selectedTemplate = activeFollowupId
                      ? availableTemplates.find((t) => t.id === activeFollowupId)
                      : null;
                    const triggerLabel = selectedTemplate?.name ?? t("sameAsThisProtocol");
                    const otherTemplates = availableTemplates.filter(
                      (t) => t.id !== protocol.template_id && t.status !== "archived",
                    );
                    return (
                      <div className="session-date-template">
                        <span className="session-date-label">{t("followUpTemplate")}</span>
                        <TodoMiniMenu label={triggerLabel} compact>
                          {(close) => (
                            <div className="mini-menu-section">
                              <TodoMenuOption
                                label={t("sameAsThisProtocol")}
                                active={!activeFollowupId}
                                onClick={() => {
                                  patchBlockConfigValue(block.id, "followup_template_id", null, blockConfig);
                                  close();
                                }}
                              />
                              <TodoMenuSearchList
                                items={otherTemplates}
                                getKey={(template) => template.id}
                                getLabel={(template) => template.name}
                                isActive={(template) => activeFollowupId === template.id}
                                onPick={(template) => {
                                  patchBlockConfigValue(block.id, "followup_template_id", template.id, blockConfig);
                                  close();
                                }}
                              />
                            </div>
                          )}
                        </TodoMiniMenu>
                      </div>
                    );
                  })()}
                </div>
              )}

              {(elementType === "finance_balance" || elementType === "finance_transactions") && (() => {
                const storedAccountId = blockConfig.finance_account_id ? String(blockConfig.finance_account_id) : null;
                const accountId = storedAccountId ? block.public_reference_ids?.finance_accounts?.[storedAccountId] ?? storedAccountId : null;
                const account = accountId ? availableAccounts.find((a) => a.id === accountId) ?? null : null;
                const txAll = accountId != null ? (financeTransactions[accountId] ?? []) : [];

                if (!account) {
                  return (
                    <div className="finance-block-empty">
                      <span className="muted">{accountId && !canReadFinances ? t("financeHiddenNoPermission") : t("noAccountSelected")}</span>
                    </div>
                  );
                }

                if (elementType === "finance_balance") {
                  const atProtocolDate = blockConfig.finance_balance_date === "protocol_date";
                  const balance = atProtocolDate ? balancesAtProtocolDate[account.id] ?? closedBalances?.[account.id] ?? account.balance : account.balance;
                  return (
                    <div className="finance-balance-block">
                      <div className={`finance-balance-amount${balance < 0 ? " finance-balance-negative" : ""}`}>
                        {formatFinanceAmount(balance, account.currency_label, locale)}
                      </div>
                      <div className="finance-balance-label">
                        {account.name}
                        {atProtocolDate && protocol.protocol_date ? ` · ${t("balanceAsOf", { date: formatDate(protocol.protocol_date) })}` : ""}
                      </div>
                    </div>
                  );
                }

                // finance_transactions - gleiche Regeln wie Mobile und PDF (lib/element-types/period.ts)
                const filtered = filterTransactions(txAll, blockConfig, protocol.protocol_date ?? null, protocolPeriod);
                const canAddTransactions = canManageFinances && blockEditable && !!addFinanceTransaction;
                const addForm = canAddTransactions ? (
                  <FinanceTransactionForm
                    defaultDate={protocol.protocol_date ?? localIsoDate()}
                    currency={account.currency_label}
                    defaultEventId={protocol.event_id ?? null}
                    onAdd={(values) => addFinanceTransaction!(account.id, values)}
                  />
                ) : null;

                if (filtered.length === 0) {
                  return (
                    <>
                      <p className="muted">{t("noTransactionsInRange")}</p>
                      {addForm}
                    </>
                  );
                }

                let running = 0;
                const withBalance = [...filtered].reverse().map((tx) => { running += tx.amount; return { tx, running }; }).reverse();

                return (
                  <div className="finance-proto-table">
                    <div className={`finance-proto-header${canAddTransactions ? " finance-proto-row-actions" : ""}`}>
                      <span>{t("dateLabel")}</span>
                      <span>{t("descriptionLabel")}</span>
                      <span className="finance-tx-cell-right">{t("amountLabel")}</span>
                      <span className="finance-tx-cell-right">{t("balanceLabel")}</span>
                      {canAddTransactions ? <span /> : null}
                    </div>
                    {withBalance.map(({ tx, running: r }) => (
                      <div key={tx.id} className={`finance-proto-row${canAddTransactions ? " finance-proto-row-actions" : ""}`}>
                        <span>{formatDate(tx.transaction_date)}</span>
                        <span>{tx.description}</span>
                        <span className={`finance-tx-cell-right${tx.amount < 0 ? " finance-amount-neg" : " finance-amount-pos"}`}>
                          {tx.amount > 0 ? "+" : ""}{formatFinanceAmount(tx.amount, account.currency_label, locale)}
                        </span>
                        <span className={`finance-tx-cell-right${r < 0 ? " finance-balance-negative" : ""}`}>
                          {formatFinanceAmount(r, account.currency_label, locale)}
                        </span>
                        {canAddTransactions ? (
                          // Löschen nur für Transaktionen, die in diesem Protokoll erfasst wurden
                          tx.protocol_id === protocol.id && deleteFinanceTransaction ? (
                            <button
                              type="button"
                              className="button-icon-soft button-icon-soft-danger"
                              aria-label={t("transactionDelete")}
                              onClick={async () => {
                                const ok = await confirm({ message: t("transactionDeleteConfirm"), tone: "danger", confirmLabel: t("transactionDelete") });
                                if (ok) await deleteFinanceTransaction(account.id, tx.id);
                              }}
                            >
                              <ActionIcon name="delete" />
                            </button>
                          ) : <span />
                        ) : null}
                      </div>
                    ))}
                    {addForm}
                  </div>
                );
              })()}

              {elementType === "fine_list" && !canViewFines && (
                <p className="muted" data-testid="fine-list-no-permission">{t("finesHiddenNoPermission")}</p>
              )}
              {elementType === "fine_list" && canViewFines && (() => {
                const fineAccount = (accountId: string) => availableAccounts.find((a) => a.id === accountId);
                const storedFineAccount = blockConfig.fine_list_account_id ? String(blockConfig.fine_list_account_id) : null;
                const fineAccountFilter = storedFineAccount ? block.public_reference_ids?.finance_accounts?.[storedFineAccount] ?? storedFineAccount : null;
                const pendingFines = filterFines(allPendingFines, blockConfig, fineAccountFilter, protocolPeriod, "earlier");
                const protocolFines = filterFines(allProtocolFines, blockConfig, fineAccountFilter, protocolPeriod, "own");
                return (
                  <div className="u-flex u-col u-gap-3">
                    {/* Pending fines from earlier protocols */}
                    {pendingFines.length > 0 && (
                      <div className="fine-list-block fine-list-block-pending">
                        <div className="fine-pending-section-header">{t("openFinesFromEarlierProtocols")}</div>
                        {pendingFines.map((fine) => {
                          const account = fineAccount(fine.account_id);
                          const cur = account?.currency_label ?? fine.currency_label ?? "";
                          const isCollected = fine.status === "collected";
                          const isDeleted = fine.status === "deleted";
                          return (
                            <div key={fine.id} id={`fine-row-${fine.id}`} className={`fine-list-row${isCollected || isDeleted ? " fine-collected" : ""}`}>
                              <div>
                                <span className="fine-participant">{fine.participant_name_snapshot}</span>
                                <span className="fine-pending-origin u-block">
                                  {fine.protocol_number ? t("protocolNumbered", { number: fine.protocol_number }) : ""}
                                  {fine.protocol_date ? ` · ${formatShortDate(fine.protocol_date)}` : ""}
                                </span>
                                {/* E5-Nachtrag: Busse aus einem Entwurf steht nicht im PDF - deutlich markieren */}
                                {fine.origin_draft ? <Badge variant="warning">{t("fineNotInPdfDraft")}</Badge> : null}
                              </div>
                              <span className="fine-type-label">{fine.fine_type === "late" ? t("fineTypeLate") : t("fineTypeAbsent")}</span>
                              <span className="fine-amount num">{fine.amount.toFixed(2)} {cur}</span>
                              <span className="fine-status">
                                {isCollected && (
                                  <>
                                    <span className="todo-pending-resolved">{t("collectedLabel")}</span>
                                    {fine.collected_at && (
                                      <span className="fine-collected-note u-block">
                                        {formatDateTime(fine.collected_at, locale)}
                                        {fine.collected_by_display_name ? ` ${t("byName", { name: fine.collected_by_display_name })}` : ""}
                                      </span>
                                    )}
                                  </>
                                )}
                                {isDeleted && (
                                  <>
                                    <span className="todo-pending-resolved">{t("fineDeletedLabel")}</span>
                                    <span className="fine-collected-note u-block">
                                      {fine.deleted_at ? formatDateTime(fine.deleted_at, locale) : ""}
                                      {fine.deleted_by_display_name ? ` ${t("byName", { name: fine.deleted_by_display_name })}` : ""}
                                    </span>
                                    <span className="fine-collected-note u-block">
                                      {t("fineDeletedReason", { reason: fine.delete_comment ?? "" })}
                                    </span>
                                  </>
                                )}
                              </span>
                              {isDeleted && fine.can_restore && !isReadOnly ? (
                                <button
                                  type="button"
                                  className="fine-action-btn"
                                  title={t("restoreFine")}
                                  aria-label={t("restoreFine")}
                                  onClick={async () => {
                                    try {
                                      await restoreFine(fine.id);
                                      await reloadPendingFines();
                                    } catch (error) {
                                      showToast(error instanceof Error ? error.message : t("fineRestoreFailed"), "error");
                                    }
                                  }}
                                >↺</button>
                              ) : null}
                              {!isCollected && !isDeleted && !isReadOnly ? (
                                <button
                                  type="button"
                                  className="fine-action-btn fine-collect-btn"
                                  title={t("collectFine")}
                                  aria-label={t("collectFine")}
                                  onClick={async () => {
                                    try {
                                      const updated = await browserApiFetch<AttendanceFine>(
                                        `/api/fines/${fine.id}/collect`,
                                        { method: "POST", body: JSON.stringify({ collecting_protocol_id: protocol.id }) }
                                      );
                                      if (updated) setPendingFines((prev) => prev.map((f) => f.id === updated.id ? { ...f, ...updated } : f));
                                    } catch (error) {
                                      showToast(error instanceof Error ? error.message : t("fineCollectFailed"), "error");
                                    }
                                  }}
                                >✓</button>
                              ) : <span />}
                              {!isCollected && !isDeleted && !isReadOnly ? (
                                <button
                                  type="button"
                                  className="fine-action-btn fine-delete-btn"
                                  title={t("deleteFine")}
                                  aria-label={t("deleteFine")}
                                  onClick={async () => {
                                    const outcome = await requestFineDelete(fine);
                                    if (outcome === "hard") setPendingFines((prev) => prev.filter((f) => f.id !== fine.id));
                                    else if (outcome === "soft") {
                                      try {
                                        await reloadPendingFines();
                                      } catch (error) {
                                        showToast(error instanceof Error ? error.message : t("fineDeleteFailed"), "error");
                                      }
                                    }
                                  }}
                                ><ActionIcon name="delete" /></button>
                              ) : isDeleted ? null : <span />}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Own fines (created in this protocol) */}
                    {protocolFines.length === 0 && pendingFines.length === 0 && (
                      <p className="muted">{t("noFinesForProtocol")}</p>
                    )}
                    {protocolFines.length > 0 && <div className="fine-list-block">
                    {protocolFines.map((fine) => {
                      const account = fineAccount(fine.account_id);
                      const cur = account?.currency_label ?? "";
                      const isCollected = fine.status === "collected";
                      // Zurückerstattet (1.13): erledigt, keine Aktionen mehr - wie gelöscht behandelt
                      const isRefunded = fine.status === "refunded";
                      const isDeleted = fine.status === "deleted" || isRefunded;
                      const isCollectedElsewhere = isCollected && !!fine.closed_in_protocol_id;
                      return (
                        <div key={fine.id} id={`fine-row-${fine.id}`} className={`fine-list-row${isCollected || isDeleted ? " fine-collected" : ""}`}>
                          <span className="fine-participant">{fine.participant_name_snapshot}</span>
                          <span className="fine-type-label">{fine.fine_type === "late" ? t("fineTypeLate") : t("fineTypeAbsent")}</span>
                          <span className="fine-amount num">{fine.amount.toFixed(2)} {cur}</span>
                          <span className="fine-status">
                            {isRefunded ? (
                              <span className="todo-closed-elsewhere-badge">{t("fineRefundedLater")}</span>
                            ) : isDeleted ? (
                              <span className="todo-closed-elsewhere-badge">{t("fineDeletedLater")}</span>
                            ) : isCollectedElsewhere ? (
                              <span className="todo-closed-elsewhere-badge">{t("settledLater")}</span>
                            ) : isCollected ? t("collectedCheckmark") : t("pendingLabel")}
                            {isDeleted && (
                              <span className="fine-collected-note u-block">
                                {t("fineDeletedReason", { reason: (isRefunded ? fine.refund_reason : fine.delete_comment) ?? "" })}
                              </span>
                            )}
                            {isCollected && fine.collected_at && (
                              <span className="fine-collected-note u-block">
                                {formatDateTime(fine.collected_at, locale)}
                                {fine.collected_by_display_name ? ` ${t("byName", { name: fine.collected_by_display_name })}` : ""}
                              </span>
                            )}
                          </span>
                          {!isCollected && !isDeleted && !isReadOnly ? (
                            <button
                              type="button"
                              className="fine-action-btn fine-collect-btn"
                              title={t("collectFine")}
                              aria-label={t("collectFine")}
                              onClick={async () => {
                                try {
                                  const updated = await browserApiFetch<AttendanceFine>(
                                    `/api/fines/${fine.id}/collect`,
                                    { method: "POST", body: JSON.stringify({ collecting_protocol_id: protocol.id }) }
                                  );
                                  if (updated) setProtocolFines((prev) => prev.map((f) => f.id === updated.id ? updated : f));
                                } catch (error) {
                                  showToast(error instanceof Error ? error.message : t("fineCollectFailed"), "error");
                                }
                              }}
                            >✓</button>
                          ) : <span />}
                          {!isCollected && !isDeleted && !isReadOnly ? (
                            <button
                              type="button"
                              className="fine-action-btn fine-delete-btn"
                              title={t("deleteFine")}
                              aria-label={t("deleteFine")}
                              onClick={async () => {
                                // Eigene Busse im offenen Protokoll: immer hart (delete_requires_reason ist false).
                                const outcome = await requestFineDelete(fine);
                                if (outcome) setProtocolFines((prev) => prev.filter((f) => f.id !== fine.id));
                              }}
                            ><ActionIcon name="delete" /></button>
                          ) : <span />}
                        </div>
                      );
                    })}
                    </div>}

                  </div>
                );
              })()}

              {elementType === "chart" && (
                <ChartBlockRenderer
                  config={blockConfig as { chart_type?: string; cycle_key?: string }}
                  editable={false}
                  onSave={(cfg) => void saveBlockConfiguration(block.id, cfg)}
                />
              )}

              {elementType === "finance_decision" && (
                <FinanceDecisionBlock
                  elementId={element.id}
                  canManage={canManageFinances}
                  canRead={canReadFinances}
                  editable={blockEditable}
                />
              )}

              {elementType === "image" && (
                <div className="grid">
                  <div className="two-col">
                    <input
                      type="file"
                      accept="image/*"
                      onChange={(event) =>
                        setSelectedFiles((current) => ({ ...current, [block.id]: event.target.files?.[0] ?? null }))
                      }
                    />
                    <button type="button" onClick={() => uploadImage(block.id, !imageGpsOff[block.id])} disabled={!selectedFiles[block.id]}>
                      {t("uploadImageAction")}
                    </button>
                  </div>
                  <label className="checkbox-row image-upload-gps">
                    <input
                      type="checkbox"
                      checked={!imageGpsOff[block.id]}
                      onChange={(event) => setImageGpsOff((current) => ({ ...current, [block.id]: !event.target.checked }))}
                    />
                    {t("includeImageGps")}
                  </label>
                  <div className="image-grid">
                    {(imagesByBlock[block.id] ?? []).map((image) => (
                      <div className="card image-card" key={image.id}>
                        {image.mime_type?.startsWith("image/") ? (
                          <LightboxImage
                            alt={image.title ?? image.original_name}
                            src={`${browserApiBaseUrl}${image.content_url}`}
                            // Raster: verkleinerte Vorschau (gleiche Zugriffsprüfung wie das Original), Vollbild: Original
                            previewSrc={`${browserApiBaseUrl}/api/stored-files/${encodeURIComponent(image.stored_file_id)}/thumbnail`}
                          />
                        ) : (
                          // Dokument als Protokollanhang (z. B. Word-Original aus dem früheren Import): Link statt Bild
                          <a href={`${browserApiBaseUrl}${image.content_url}`} target="_blank" rel="noreferrer">
                            {image.title ?? image.original_name}
                          </a>
                        )}
                        <p className="muted">{image.original_name}</p>
                        {blockEditable ? (
                          <label className="field-stack image-caption-field">
                            <span className="visually-hidden">{t("imageCaptionLabel")}</span>
                            <input
                              defaultValue={image.caption ?? ""}
                              key={`${image.id}-${image.caption ?? ""}`}
                              maxLength={500}
                              placeholder={t("imageCaptionLabel")}
                              onBlur={(event) => {
                                const next = event.currentTarget.value.trim();
                                if (next !== (image.caption ?? "")) void updateImageCaption(block.id, image.id, next);
                              }}
                            />
                          </label>
                        ) : image.caption ? (
                          <p className="image-caption">{image.caption}</p>
                        ) : null}
                        <button type="button" onClick={() => deleteImage(block.id, image.id)}>
                          {t("deleteImageAction")}
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </section>
            {/* «+» zwischen Blöcken (1.16, Teil 2); nach dem letzten Block gilt «Block hinzufügen» */}
            {canAddBlocks && blockIndex < element.blocks.length - 1 ? (
              <AddBlockMenu
                between
                elementTitle={element.section_name_snapshot}
                templateHref={templateHref}
                open={slashMenuAfter === block.id ? true : undefined}
                onOpenChange={(open) => { if (!open && slashMenuAfter === block.id) setSlashMenuAfter(null); }}
                onAdd={(type) => onAddBlock?.(element.id, type, block.id)}
              />
            ) : null}
            </Fragment>
          );
        })}
        {/* The "Termine auswählen" trigger lives in the top-right notch of the red border
            itself (see isFirstInAutoGroup above), not as a separate row. */}
        {canAddBlocks ? (
          <AddBlockMenu
            elementTitle={element.section_name_snapshot}
            templateHref={templateHref}
            open={slashMenuAfter && slashMenuAfter === element.blocks[element.blocks.length - 1]?.id ? true : undefined}
            onOpenChange={(open) => { if (!open) setSlashMenuAfter(null); }}
            onAdd={(type) => onAddBlock?.(element.id, type)}
          />
        ) : null}
      </div>
      {/* Anliegen dieses Punkts inline im selben Abschnitt (zählt für den aktiven Punkt mit) */}
      {agendaSlot}
      <SessionTodosSection
        sectionTag={trimSectionName(element.section_name_snapshot)}
        todos={sessionTodos}
        pendingTodos={pendingTodos.filter((t) => (t.tags ?? []).includes(trimSectionName(element.section_name_snapshot).toLowerCase()))}
        isReadOnly={isReadOnly}
        trackChangesActive={trackChangesActive}
        participants={availableParticipants}
        dueEvents={sortedAvailableEvents}
        protocol={protocol}
        onUpdate={updateTodo}
        onDelete={deleteTodo}
        onPendingUpdate={onPendingUpdate}
        onPendingDone={onPendingDone}
        onAcceptTrackedChange={acceptTodoTrackedChange}
        onResizeTask={autoResizeTodoField}
      />
    </section>
    {isPlanningMode && (() => {
      const referenceBlock = element.blocks.find((b) => isAutoEventBlock(b));
      const referenceConfig = referenceBlock ? asObject(referenceBlock.configuration_snapshot_json) : {};
      const repeatFilter = normalizeEventFilter(referenceConfig.repeat_event_filter);
      const eventBlocks = element.blocks.filter((b) => isAutoEventBlock(b));
      const blocksByEvent = new Map<string, typeof eventBlocks>();
      for (const b of eventBlocks) {
        const key = blockEventPublicId(b) ?? `block-${b.id}`;
        blocksByEvent.set(key, [...(blocksByEvent.get(key) ?? []), b]);
      }
      const selectedIds = new Set([...blocksByEvent.entries()].filter(([, blocks]) => blocks.some((b) => b.is_visible_snapshot)).map(([key]) => key));
      // Termine des Popups: geladene Kandidaten plus die Termine bereits vorhandener Blöcke
      const pickerEvents = [...eventBlockCandidates];
      for (const key of blocksByEvent.keys()) {
        if (pickerEvents.some((e) => e.id === key)) continue;
        const known = availableEvents.find((e) => e.id === key);
        if (known) pickerEvents.push(known);
      }
      const unknownSelected = [...blocksByEvent.entries()]
        .filter(([key, blocks]) => selectedIds.has(key) && !pickerEvents.some((e) => e.id === key) && blocks.length > 0)
        .map(([key, blocks]) => ({ key, label: String(asObject(blocks[0].configuration_snapshot_json).repeat_source_label ?? t("unknownEvent")) }));
      // «Passt zum Filter»: Tag/Titel/Beschreibung der Wiederholung, unabhängig vom Zeitraum.
      const candidateFilter: EventFilter = { ...repeatFilter, range: { ...repeatFilter.range, mode: "all" }, cycle: null };
      async function selectEvent(eventId: string) {
        const existing = blocksByEvent.get(eventId);
        if (existing?.length) {
          for (const b of existing) await unhideEventBlock(b.id);
        } else {
          await addEventBlockToElement(element.id, eventId);
        }
      }
      async function removeEventBlocks(key: string) {
        for (const b of blocksByEvent.get(key) ?? []) await removeEventBlock(b.id);
      }
      // Abwählen entfernt die Blöcke des Termins (nicht nur ausblenden): der eingegebene Inhalt
      // geht dabei verloren, deshalb mit Rückfrage. Der Termin selbst bleibt bestehen.
      async function handleToggle(eventId: string, nextChecked: boolean) {
        if (nextChecked) {
          await selectEvent(eventId);
          return;
        }
        const ok = await confirm({ message: t("uncheckEventConfirm"), tone: "danger", confirmLabel: t("uncheckAction") });
        if (ok) await removeEventBlocks(eventId);
      }
      async function handleSelectAllUpcoming() {
        const upcoming = pickerEvents
          .filter((evt) => eventMatchesFilter(evt, candidateFilter))
          .filter((evt) => !protocol.protocol_date || (evt.event_end_date ?? evt.event_date) >= protocol.protocol_date)
          .filter((evt) => !selectedIds.has(evt.id))
          .sort((a, b) => a.event_date.localeCompare(b.event_date));
        for (const evt of upcoming) await selectEvent(evt.id);
      }
      async function handleSelectNone() {
        const ok = await confirm({ message: t("eventSeries.noneConfirm"), tone: "danger", confirmLabel: t("eventSeries.noneConfirmAction") });
        if (!ok) return;
        for (const key of blocksByEvent.keys()) await removeEventBlocks(key);
      }
      async function handleCreateNew() {
        if (!eventBlockNewDraft.event_date.trim() || !eventBlockNewDraft.title.trim()) return;
        setCreatingEventBlockNew(true);
        const created = await createEventFromBlock(referenceBlock?.id ?? "", referenceConfig, eventBlockNewDraft);
        if (created) {
          await addEventBlockToElement(element.id, created.id);
          setEventBlockNewDraft(createProtocolEventDraft(protocol.protocol_date, eventFilterTagText(repeatFilter)));
          setShowEventBlockCreateForm(false);
        }
        setCreatingEventBlockNew(false);
      }
      const forcedTagForNew = eventFilterTagText(repeatFilter);
      return (
        <EventBlockPickerModal
          open={showEventBlockPicker}
          onClose={() => setShowEventBlockPicker(false)}
          tag={forcedTagForNew}
          events={pickerEvents}
          selectedIds={selectedIds}
          unknownSelected={unknownSelected}
          matchesFilter={(evt) => eventMatchesFilter(evt, candidateFilter)}
          protocolDate={protocol.protocol_date ?? null}
          loading={eventBlockCandidatesLoading}
          onToggle={handleToggle}
          onRemoveUnknown={async (key) => {
            const ok = await confirm({ message: t("uncheckEventConfirm"), tone: "danger", confirmLabel: t("uncheckAction") });
            if (ok) await removeEventBlocks(key);
          }}
          onSelectAllUpcoming={handleSelectAllUpcoming}
          onSelectNone={handleSelectNone}
          onEditEvent={(evt) => setEditingSeriesEvent({ eventId: evt.id, blockId: referenceBlock?.id ?? "" })}
          topActions={
            <div className="u-grid u-gap-3 u-w-full">
              <div className="list-block-config-bar">
                <button
                  type="button"
                  className={`button-toggle${eventBlockScope === "current" ? " button-toggle-active" : ""}`}
                  onClick={() => setEventBlockScope("current")}
                >
                  {t("currentCycleLabel")}
                </button>
                <button
                  type="button"
                  className={`button-toggle${eventBlockScope === "all" ? " button-toggle-active" : ""}`}
                  onClick={() => setEventBlockScope("all")}
                >
                  {t("allEventsLabel")}
                </button>
              </div>
              {showEventBlockCreateForm ? (
                <div className="event-row-new grid u-gap-2">
                  <div className="event-date-fields">
                    <DateInput
                      className="event-field-date"
                      value={eventBlockNewDraft.event_date}
                      disabled={creatingEventBlockNew}
                      onChange={(value) => setEventBlockNewDraft((d) => ({ ...d, event_date: value }))}
                    />
                  </div>
                  <TagInput
                    value={forcedTagForNew || eventBlockNewDraft.tag}
                    onChange={(v) => setEventBlockNewDraft((d) => ({ ...d, tag: v }))}
                    suggestions={knownEventTags}
                    placeholder={t("tagLabel")}
                    multi={false}
                    readOnly={Boolean(forcedTagForNew) || creatingEventBlockNew}
                    tagConfig={tagConfig}
                    onTagColorChange={updateTagColor}
                    onTagRename={renameTag}
                  />
                  <input
                    className="input event-field-title"
                    value={eventBlockNewDraft.title}
                    disabled={creatingEventBlockNew}
                    onChange={(e) => setEventBlockNewDraft((d) => ({ ...d, title: e.target.value }))}
                    placeholder={t("titleLabel")}
                  />
                  <div className="modal-actions">
                    <button type="button" className="button-ghost" disabled={creatingEventBlockNew} onClick={() => setShowEventBlockCreateForm(false)}>
                      {t("cancel")}
                    </button>
                    <button type="button" className="button-primary" disabled={creatingEventBlockNew} onClick={() => void handleCreateNew()}>
                      {creatingEventBlockNew ? "…" : t("createEventAction")}
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  className="button-secondary u-justify-self-start"
                  onClick={() => setShowEventBlockCreateForm(true)}
                >
                  {t("newEventPlus")}
                </button>
              )}
            </div>
          }
        />
      );
    })()}
    <EventRemoveDialog
      open={Boolean(removingSeriesEvent)}
      title={removingSeriesEvent?.title ?? ""}
      tags={removingSeriesEvent?.tags ?? []}
      busy={removingSeriesBusy}
      onClose={() => setRemovingSeriesEvent(null)}
      onConfirm={(removeTags) => void confirmRemoveSeriesEvent(removeTags)}
    />
    {editingSeriesEvent && editingEvent ? (
      <EventDialog
        open
        onClose={() => setEditingSeriesEvent(null)}
        event={editingEvent}
        allowEndDate={editingEventConfig.event_allow_end_date === true}
        availableParticipants={availableParticipants}
        knownEventTags={knownEventTags}
        tagConfig={tagConfig}
        onTagColorChange={updateTagColor}
        onTagRename={renameTag}
        onUpdate={(patch) => updateEventFromBlock(editingSeriesEvent.blockId, editingEvent.id, patch).then(refreshEventBlockCandidates)}
      />
    ) : null}
    <Modal
      open={Boolean(multiParticipantPicker)}
      onClose={() => closeParticipantPicker()}
      title={multiParticipantPicker ? t("chooseParticipantNamed", { label: multiParticipantPicker.rowLabel }) : t("chooseParticipant")}
      description={multiParticipantPicker?.singleSelect ? t("chooseParticipantDescriptionSingle") : t("chooseParticipantDescriptionMulti")}
    >
      <div className="grid">
        <label className="field-stack">
          <span className="field-label">{t("searchLabel")}</span>
          <input
            ref={multiParticipantSearchRef}
            value={multiParticipantSearch}
            onChange={(event) => setMultiParticipantSearch(event.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                if (multiParticipantPicker?.singleSelect) {
                  if (filteredParticipants.length === 1) selectSingleParticipant(filteredParticipants[0].id);
                } else if (multiParticipantPicker) {
                  closeParticipantPicker();
                }
              }
            }}
            placeholder={t("searchParticipantsPlaceholder")}
            autoFocus
          />
        </label>
        {!multiParticipantPicker?.singleSelect && (
          <div className="status-row">
            <span className="pill">{t("participantPickerSelected", { count: multiParticipantPicker?.selectedIds.length ?? 0 })}</span>
            <span className="pill">{t("participantPickerVisible", { count: filteredParticipants.length })}</span>
          </div>
        )}
        <div className="selection-list">
          {filteredParticipants.map((participant) => {
            const checked = multiParticipantPicker?.selectedIds.includes(participant.id) ?? false;
            const isSingle = Boolean(multiParticipantPicker?.singleSelect);
            return (
              <label key={participant.id} className={`selection-card selection-card-checkbox${checked ? " selection-card-active" : ""}`}>
                <input
                  type={isSingle ? "radio" : "checkbox"}
                  checked={checked}
                  onChange={() => {
                    if (isSingle) {
                      selectSingleParticipant(participant.id);
                    } else {
                      toggleMultiParticipantSelection(participant.id);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (isSingle) return;
                    if (e.key === " ") {
                      e.preventDefault();
                      toggleMultiParticipantSelection(participant.id);
                      multiParticipantSearchRef.current?.focus();
                      multiParticipantSearchRef.current?.select();
                    } else if (e.key === "Enter") {
                      e.preventDefault();
                      closeParticipantPicker();
                    }
                  }}
                />
                <div>
                  <strong>{participant.display_name}</strong>
                  <div className="muted">
                    {[participant.first_name, participant.last_name].filter(Boolean).join(" ") || participant.email || t("participantFallback")}
                  </div>
                </div>
              </label>
            );
          })}
        </div>
      </div>
    </Modal>
    </>
  );
}

type FocusedElementEditorProps = Parameters<typeof FocusedElementEditorImpl>[0];

// Vorschau «Daten aktualisieren · Änderungen prüfen» (Design 1.19), erst beim Öffnen geladen
const ListSnapshotDiffDialog = dynamic(
  () => import("@/components/protocol/list-snapshot-diff-dialog").then((module) => module.ListSnapshotDiffDialog),
  { ssr: false },
);

/** Titelvergleich wie im PDF (protocol.py _norm_title): ohne Gross/klein und Mehrfach-Leerzeichen. */
function normalizeTitle(value: string | null | undefined): string {
  return String(value ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
}

/** Browser kann Textfelder per CSS an den Inhalt anpassen (Chromium; sonst JS-Fallback). */
const FIELD_SIZING_SUPPORTED = typeof CSS !== "undefined" && CSS.supports?.("field-sizing", "content") === true;

// Nach Block-ID geschlüsselte Zustände des Editors: ein Punkt vergleicht nur die Einträge seiner
// eigenen Blöcke. Getippter Text kommt gar nicht mehr über Props (textDraftStore, T3).
const PER_BLOCK_PROPS = [
  "todosByBlock",
  "imagesByBlock",
  "newTodoTask",
  "newEventDrafts",
  "selectedFiles",
  "todoTagFilter",
  "newTodoTags",
  "pdfBlockCoverage",
] as const satisfies readonly (keyof FocusedElementEditorProps)[];

function focusedElementEditorPropsEqual(prev: FocusedElementEditorProps, next: FocusedElementEditorProps): boolean {
  for (const key of Object.keys(next) as (keyof FocusedElementEditorProps)[]) {
    if ((PER_BLOCK_PROPS as readonly string[]).includes(key)) continue;
    // Die Sitzungsnotiz zeigt nur ein Block «Sitzungsnotizen» an.
    if (key === "sessionNotes" && !next.element.blocks.some((block) => block.element_type_code === "session_notes")) continue;
    if (!Object.is(prev[key], next[key])) return false;
  }
  if (Object.keys(prev).length !== Object.keys(next).length) return false;
  for (const key of PER_BLOCK_PROPS) {
    const before = prev[key] as Record<string, unknown>;
    const after = next[key] as Record<string, unknown>;
    if (before === after) continue;
    if (next.element.blocks.some((block) => !Object.is(before[block.id], after[block.id]))) return false;
  }
  return true;
}

/** Ein Punkt des Protokoll-Editors. Memoisiert: der Editor gibt stabile Handler weiter
 * (useStableCallbacks), daher rendert bei einer Änderung nur der betroffene Punkt neu. */
export const FocusedElementEditor = memo(FocusedElementEditorImpl, focusedElementEditorPropsEqual);
